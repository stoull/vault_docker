"""定时采集任务负责同步配置，Web 端只读取已成功启用的地点。"""
from math import isclose

from weather_models import City
from weather_settings import validate_locations


def coordinates_changed(city, item):
    # MariaDB FLOAT 读回时可能有舍入误差。
    return any(old is None or not isclose(old, new, rel_tol=1e-7, abs_tol=1e-7)
               for old, new in ((city.latitude, item["lat"]), (city.longitude, item["lon"])))


def sync_locations(session, cities, active):
    validate_locations(cities, active)
    stored = {c.location_key: c for c in session.query(City).filter(City.location_key.in_(cities.keys()))}
    for key, item in cities.items():
        city = stored.get(key)
        if city is None:
            city = stored[key] = City(location_key=key)
            session.add(city)
        city.name = item["name"]
        # 当前使用中的坐标等实时天气写入成功后再更新。
        if not city.is_active and coordinates_changed(city, item):
            city.latitude, city.longitude = item["lat"], item["lon"]
            city.owm_city_id = city.owm_city_name = None
            city.country = city.timezone = city.population = None
    session.flush()
    return stored[active].id


def activate_location(session, city, item, weather):
    if not city.is_active or coordinates_changed(city, item):
        session.query(City).filter(City.is_active.is_(True), City.id != city.id).update(
            {City.is_active: False}, synchronize_session=False
        )
        city.is_active = True
        city.forecast_pending = True
        city.population = None
        city.latitude, city.longitude = item["lat"], item["lon"]
    city.owm_city_id = weather.get("id")
    city.owm_city_name = weather.get("name")
    city.country = weather["sys"].get("country")
    city.timezone = weather["timezone"]
