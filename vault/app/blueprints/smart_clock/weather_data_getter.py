import random
from datetime import datetime, timezone

from weather_api import WeatherAPI
from weather_location_manager import activate_location, coordinates_changed, sync_locations
from weather_models import WeatherType, WeatherForecast, WeatherRealtime, City, SunriseSunset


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


def forecast_due(session, city):
    if city.forecast_pending:
        return True
    # 每个 UTC 三小时窗口采集一次，错过窗口开头或请求失败时下轮补采。
    now = int(datetime.now(timezone.utc).timestamp())
    return session.query(WeatherForecast.id).filter(
        WeatherForecast.city_id == city.id,
        WeatherForecast.forecast_dt >= now - now % 10800,
    ).first() is None


def collect(db, cities, active, current_api, forecast_api):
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
        if switching or not session.query(WeatherRealtime.id).filter(
            WeatherRealtime.city_id == city_id,
            WeatherRealtime.dt >= int(datetime.now(timezone.utc).timestamp()) - 180,
        ).first():
            insert_current_weather_data(session, city, weather)
            activate_location(session, city, item, weather)
        due = forecast_due(session, city)

    if due:
        forecast = forecast_api.get_forecast(lat, lon, cnt=40)
        if not forecast or not forecast.get("list"):
            print(f"{active} 预报获取失败，下次重试")
            return 1
        with db.session_scope() as session:
            city = session.query(City).filter_by(id=city_id).with_for_update().one()
            if city.is_active and not coordinates_changed(city, item) and forecast_due(session, city):
                insert_weather_forecast_data(session, city, forecast)
    return 0


def main():
    import weather_config as config
    from home_db import db_manager

    extra_keys = [key for key in (getattr(config, "API_KEY2", None),
                                  getattr(config, "API_KEY3", None)) if key]
    current_api = WeatherAPI(random.choice(extra_keys or [config.API_KEY]))
    forecast_api = WeatherAPI(random.choice([config.API_KEY, *extra_keys]))
    return collect(db_manager, config.CITIES, config.ACTIVE_LOCATION, current_api, forecast_api)


if __name__ == "__main__":
    raise SystemExit(main())
