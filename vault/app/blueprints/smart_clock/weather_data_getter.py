import os
import random
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from weather_api import WeatherAPI
from weather_location_manager import activate_location, coordinates_changed, sync_locations
from weather_models import Base, WeatherType, WeatherForecast, WeatherRealtime, City, SunriseSunset
from weather_settings import Settings, api_keys, read_locations


def weather_type_id_for(session, data):
    if not data.get("weather"):
        return None
    item = data["weather"][0]
    fields = dict(weather_id=item["id"], main=item["main"], icon=item["icon"])
    weather_type = session.query(WeatherType).filter_by(**fields).first()
    if weather_type is None:
        weather_type = WeatherType(**fields, description=item["description"])
        session.add(weather_type)
        session.flush()
    return weather_type.id


def insert_weather_forecast_data(session, city, weather_json):
    city.population = weather_json.get("city", {}).get("population")
    now = datetime.now(timezone.utc)
    forecast_dt = int(now.timestamp())
    forecast_dt_txt = now.strftime("%Y-%m-%d %H:%M:%S")
    for forecast_item in weather_json["list"]:
        weather_type_id = weather_type_id_for(session, forecast_item)
        # 创建预报记录
        forecast = WeatherForecast(
            city_id=city.id,
            forecast_dt = forecast_dt,
            forecast_dt_txt = forecast_dt_txt,
            dt=forecast_item['dt'],
            dt_txt=forecast_item['dt_txt'],
            temp=forecast_item['main']['temp'],
            feels_like=forecast_item['main']['feels_like'],
            temp_min=forecast_item['main']['temp_min'],
            temp_max=forecast_item['main']['temp_max'],
            pressure=forecast_item['main']['pressure'],
            sea_level=forecast_item['main']['sea_level'],
            grnd_level=forecast_item['main']['grnd_level'],
            humidity=forecast_item['main']['humidity'],
            temp_kf=forecast_item['main']['temp_kf'],
            clouds_all=forecast_item['clouds']['all'],
            wind_speed=forecast_item['wind']['speed'],
            wind_deg=forecast_item['wind']['deg'],
            wind_gust=forecast_item['wind'].get('gust'),
            visibility=forecast_item['visibility'],
            pop=forecast_item['pop'],
            sys_pod=forecast_item['sys']['pod'],
            rain_3h=forecast_item.get('rain', {}).get('3h'),
            snow_3h=forecast_item.get('snow', {}).get('3h'),
            weather_type_id=weather_type_id
        )
        session.add(forecast)

    city.forecast_pending = False


def insert_current_weather_data(session, city, current_weather_json):
    sunrise = current_weather_json["sys"].get("sunrise")
    sunset = current_weather_json["sys"].get("sunset")
    if sunrise is not None and sunset is not None:
        day = datetime.now(timezone.utc).date().toordinal()
        record = session.query(SunriseSunset).filter_by(city_id=city.id, dt=day).first()
        if record is None:
            record = SunriseSunset(city_id=city.id, dt=day)
            session.add(record)
        record.sunrise, record.sunset = sunrise, sunset

    weather_type_id = weather_type_id_for(session, current_weather_json)
    # 2. 插入实时天气数据
    current_weather = WeatherRealtime(
        city_id=city.id,
        dt=current_weather_json['dt'],
        temp=current_weather_json['main']['temp'],
        feels_like=current_weather_json['main']['feels_like'],
        temp_min=current_weather_json['main']['temp_min'],
        temp_max=current_weather_json['main']['temp_max'],
        pressure=current_weather_json['main']['pressure'],
        sea_level=current_weather_json['main'].get('sea_level'),
        grnd_level=current_weather_json['main'].get('grnd_level'),
        humidity=current_weather_json['main']['humidity'],
        clouds_all=current_weather_json['clouds']['all'],
        wind_speed=current_weather_json['wind']['speed'],
        wind_deg=current_weather_json['wind']['deg'],
        wind_gust=current_weather_json['wind'].get('gust'),
        visibility=current_weather_json['visibility'],
        base=current_weather_json['base'],
        rain_1h=current_weather_json.get('rain', {}).get('1h'),
        rain_3h=current_weather_json.get('rain', {}).get('3h'),
        snow_1h=current_weather_json.get('snow', {}).get('1h'),
        snow_3h=current_weather_json.get('snow', {}).get('3h'),
        sys_type=current_weather_json['sys'].get('type'),
        sys_id=current_weather_json['sys'].get('id'),
        sys_country=current_weather_json['sys'].get('country'),
        sys_sunrise=sunrise,
        sys_sunset=sunset,
        timezone=current_weather_json['timezone'],
        cod=current_weather_json['cod'],
        weather_type_id=weather_type_id
    )
    session.add(current_weather)


def realtime_age(session, city_id):
    # 先按主键取该地点最后一条记录，避免按未建索引的 created_at 扫描全部历史。
    latest = session.query(WeatherRealtime.created_at).filter_by(city_id=city_id).order_by(
        WeatherRealtime.id.desc()).limit(1).scalar()
    if latest is None:
        return None
    return (datetime.now(timezone.utc) - latest.replace(tzinfo=timezone.utc)).total_seconds()


def forecast_due(session, city, forecast_hours=3):
    if city.forecast_pending:
        return True
    # 每个 UTC 窗口采集一次，错过窗口开头或请求失败时下轮补采。
    now = int(datetime.now(timezone.utc).timestamp())
    window = forecast_hours * 3600
    return session.query(WeatherForecast.id).filter(
        WeatherForecast.city_id == city.id,
        WeatherForecast.forecast_dt >= now - now % window,
    ).first() is None


def collect(db, cities, active, current_api, forecast_api, forecast_hours=3, interval_minutes=5):
    with db.session_scope() as session:
        city_id = sync_locations(session, cities, active)

    item = cities[active]
    lat, lon = item["lat"], item["lon"]
    weather = current_api.get_current_weather(lat, lon)
    if not weather:
        print(f"{active} 实时天气获取失败，保留原地点")
        return 1

    with db.session_scope() as session:
        # 串行处理地点切换，同一事务提交实时天气和启用状态。
        locations = session.query(City).order_by(City.id).with_for_update().all()
        city = next(c for c in locations if c.id == city_id)
        switching = not city.is_active or coordinates_changed(city, item)
        # 供应商的 dt 可能滞后，按实际入库时间避免重启或手动触发时重复写入。
        age = None if switching else realtime_age(session, city_id)
        if age is None or not 0 <= age < min(180, interval_minutes * 60 - 10):
            insert_current_weather_data(session, city, weather)
            activate_location(session, city, item, weather)
        due = forecast_due(session, city, forecast_hours)

    print(f"{active} 实时天气已就绪")
    if due:
        forecast = forecast_api.get_forecast(lat, lon, cnt=40)
        if not forecast or not forecast.get("list"):
            print(f"{active} 预报获取失败，下次重试")
            return 1
        with db.session_scope() as session:
            city = session.query(City).filter_by(id=city_id).with_for_update().one()
            if city.is_active and not coordinates_changed(city, item) and forecast_due(session, city, forecast_hours):
                insert_weather_forecast_data(session, city, forecast)
        print(f"{active} 预报已就绪")
    return 0


def main():
    if os.getenv("WEATHER_ENV_FILE"):
        from dotenv import dotenv_values
        from pathlib import Path
        path = Path(os.environ["WEATHER_ENV_FILE"])
        if not path.is_file():
            raise SystemExit(f"宿主机采集缺少环境文件 {path}")
        for key, value in dotenv_values(path).items():
            if value is not None and (key in {"DB_PORT", "DB_USER", "DB_PASSWORD", "DB_DATABASE_HOME_CLIMATE"}
                                      or key.startswith("WEATHER_")):
                os.environ.setdefault(key, value)
    from home_db import db_manager

    settings = Settings.from_env(os.environ)
    if os.getenv("WEATHER_LOCATIONS_FILE"):
        cities, active = read_locations(os.environ["WEATHER_LOCATIONS_FILE"])
        keys = api_keys(os.environ)
    else:
        # 保留宿主机单次执行及旧 cron 回退入口。
        import weather_config as config
        cities, active = config.CITIES, config.ACTIVE_LOCATION
        keys = [config.API_KEY]
        keys.extend(key for key in (getattr(config, "API_KEY2", None), getattr(config, "API_KEY3", None)) if key)

    def client(candidates):
        return WeatherAPI(random.choice(candidates), settings.request_timeout,
                          settings.max_retries, settings.retry_delay)

    # 专用连接持有会话锁。API 调用期间不占用业务事务，进程退出时由 MariaDB 释放。
    with db_manager.engine.connect() as conn:
        if conn.scalar(text("SELECT GET_LOCK(CONCAT('vault.weather.', DATABASE()), 0)")) != 1:
            print("已有天气任务正在运行，跳过本轮")
            return 2
        try:
            Base.metadata.create_all(db_manager.engine)
            return collect(db_manager, cities, active, client(keys[1:] or keys), client(keys),
                           settings.forecast_hours, settings.interval_minutes)
        finally:
            conn.execute(text("SELECT RELEASE_LOCK(CONCAT('vault.weather.', DATABASE()))"))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SQLAlchemyError as error:
        raise SystemExit(f"天气数据库操作失败 {type(error).__name__}，请检查连接、授权和旧库地点迁移")
    except (KeyError, TypeError, ValueError) as error:
        raise SystemExit(f"天气配置或接口返回数据无效 {type(error).__name__}，请检查地点配置和 API 响应")
