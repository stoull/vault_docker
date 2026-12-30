"""读取一次家庭库快照，构造模型和本地规则共用的可核对数据。"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import isfinite
from statistics import median

from sqlalchemy import func

from ..home_model import EnvironmentReadings
from ..weather_models import City, SunriseSunset, WeatherForecast, WeatherRealtime


def active_city(session):
    cities = session.query(City).filter(City.is_active.is_(True)).limit(2).all()
    return cities[0] if len(cities) == 1 else None


def version(city):
    if city:
        return f"{city.id}:{city.latitude}:{city.longitude}:{city.timezone}"
    return None


def latest_batch(session, city, now):
    if city and not city.forecast_pending:
        return session.query(func.max(WeatherForecast.forecast_dt)).filter(
            WeatherForecast.city_id == city.id, WeatherForecast.forecast_dt <= now
        ).scalar()
    return None


def utc_naive(ts):
    return datetime.fromtimestamp(ts, timezone.utc).replace(tzinfo=None)


def valid(value, minimum=None, maximum=None):
    if value is None:
        return None
    v = float(value)
    if not isfinite(v) or (minimum is not None and v < minimum) or (maximum is not None and v > maximum):
        return None
    return round(v, 2)


def indoor_data(session, room, now, local):
    r = EnvironmentReadings
    rows = session.query(r.sensor_id, r.created_at, r.temperature, r.humidity).filter(
        r.location_id == room, r.created_at.between(utc_naive(now - 1800), utc_naive(now)),
        r.received_at <= utc_naive(now)
    ).order_by(r.created_at.desc(), r.id.desc()).all()
    # 从最新时刻开始对齐，允许一分钟时钟偏差。每个探头在一个时点只占一票。
    groups = []
    for row in rows:
        ts = int(row.created_at.replace(tzinfo=timezone.utc).timestamp())
        if not groups or groups[-1][0] - ts > 60:
            groups.append((ts, {}))
        groups[-1][1].setdefault(row.sensor_id, row)
    series = []
    conflict = False
    for ts, readings in reversed(groups):
        temps = [v for r in readings.values() if (v := valid(r.temperature, -50, 80)) is not None]
        humid = [v for r in readings.values() if (v := valid(r.humidity, 0, 100)) is not None]
        conflict = bool(humid and max(humid) - min(humid) > 10)
        if conflict:
            humid = []
        series.append(dict(ref=f"i{len(series)+1}", at=local(ts), sensor_count=len(readings),
                           temperature_c=round(median(temps), 2) if temps else None,
                           humidity_pct=round(median(humid), 2) if humid else None))
    if not series:
        last = session.query(r.created_at).filter(
            r.location_id == room, r.created_at <= utc_naive(now),
            r.received_at <= utc_naive(now)
        ).order_by(r.id.desc()).limit(1).scalar()
        if last is None:
            return {"status": "missing", "series_30m": []}, None
        return dict(status="stale", last_observed_at=local(last.replace(tzinfo=timezone.utc).timestamp()),
                    series_30m=[]), None
    last = groups[0][0]
    if now - last > 600 or conflict:
        return {"status": "stale" if now - last > 600 else "conflict",
                "last_observed_at": local(last), "series_30m": []}, None
    stats = {}
    for key in ("temperature_c", "humidity_pct"):
        pairs = [(datetime.fromisoformat(p["at"]), p[key]) for p in series if p[key] is not None]
        if not pairs:
            continue
        dates, values = zip(*pairs)
        gap = max(((b - a).total_seconds() for a, b in zip(dates, dates[1:])), default=0)
        stats[key] = dict(count=len(values), min=min(values), max=max(values), median=round(median(values), 2),
                          span_seconds=int((dates[-1] - dates[0]).total_seconds()), max_gap_seconds=int(gap),
                          change=round(values[-1] - values[0], 2) if gap <= 480 and len(values) > 1 else None)
    if not stats or all(series[-1][key] is None for key in stats):
        return {"status": "missing", "series_30m": []}, None
    return dict(status="fresh", summary_30m=stats, series_30m=series), last + 1800


def weather_point(row, ref, local):
    return dict(ref=ref, at=local(row.dt), temperature_c=valid(row.temp),
                feels_like_c=valid(row.feels_like), humidity_pct=valid(row.humidity, 0, 100),
                weather_id=row.weather_type.weather_id if row.weather_type else None,
                rain_3h_mm=valid(row.rain_3h, 0), snow_3h_mm=valid(row.snow_3h, 0),
                wind_m_s=valid(row.wind_speed, 0), gust_m_s=valid(row.wind_gust, 0),
                cloud_pct=row.clouds_all, visibility_m=row.visibility, pressure_hpa=row.pressure)


def realtime_data(session, city, now, local):
    r = WeatherRealtime
    rows = session.query(r).filter(
        r.city_id == city.id, r.dt.between(now - 5400, now), r.created_at <= utc_naive(now)
    ).order_by(r.dt, r.created_at, r.id).all()
    distinct = list({row.dt: row for row in rows}.values())
    if not distinct:
        return {"status": "missing"}, None
    last = distinct[-1]
    if now - last.dt >= 1800 or last.created_at <= utc_naive(now - 1800):
        return {"status": "stale"}, None
    points = []
    for row in distinct:
        p = weather_point(row, f"o{len(points)+1}", local)
        p.update(rain_1h_mm=valid(row.rain_1h, 0), snow_1h_mm=valid(row.snow_1h, 0))
        points.append(p)
    current = points.pop()
    current["ref"] = "now"
    return dict(status="fresh", current=current, prior_observations=points), last.dt + 1800


def daily_summary(slots):
    days = defaultdict(list)
    for p in slots:
        days[p["at"][:10]].append(p)
    result = []
    for date, group in days.items():
        measured = [p for p in group if p["temperature_c"] is not None]
        temps = [p["temperature_c"] for p in measured]
        times = [datetime.fromisoformat(p["at"]) for p in group]
        complete = len(temps) == len(group) == 8 and all(
            b - a == timedelta(hours=3) for a, b in zip(times, times[1:]))
        previous = result[-1] if result else None
        change = None
        if complete and previous and previous["complete"] and (
                times[0].date() - timedelta(days=1)).isoformat() == previous["date"]:
            change = round(max(temps) - previous["slot_high_c"], 2)
        result.append(dict(ref=f"d{len(result)}", date=date, complete=complete, slot_count=len(group),
                           slot_high_c=max(temps, default=None), slot_low_c=min(temps, default=None),
                           high_at=measured[temps.index(max(temps))]["at"][11:16] if temps else None,
                           low_at=measured[temps.index(min(temps))]["at"][11:16] if temps else None,
                           high_change_vs_previous_day_c=change,
                           peak_slot_pop=max((p["pop"] for p in group if p["pop"] is not None), default=None),
                           peak_gust_m_s=max((p["gust_m_s"] for p in group if p["gust_m_s"] is not None), default=None)))
    return result


def today_high(session, city, now, forecast):
    """补足今天已经过去的观测区间，避免下午只拿剩余几个时点与明天比较。"""
    slots = forecast.get("slots", [])
    if not slots or not city:
        return None
    midnight = int(now.replace(hour=0, minute=0, second=0).timestamp())
    current = int(now.timestamp())
    today = now.date().isoformat()
    points = {int(datetime.fromisoformat(p["at"]).timestamp()): p["temperature_c"]
              for p in slots if p["at"].startswith(today)}
    # 以供应商的三小时网格为准，已经过去的格点须在一小时内有实测。
    first = midnight + (int(datetime.fromisoformat(slots[0]["at"]).timestamp()) - midnight) % 10800
    past = list(range(first, current + 1, 10800))
    if not past:
        return None
    r = WeatherRealtime
    observations = session.query(r.dt, r.temp).filter(
        r.city_id == city.id, r.dt.between(midnight, current), r.created_at <= utc_naive(current),
        r.temp.isnot(None)
    ).order_by(r.dt, r.created_at, r.id).all()
    seen = dict(observations)
    if not seen or any(not any(abs(ts - at) <= 3600 for ts in seen) for at in past):
        return None
    remaining = [points.get(at) for at in range(first, midnight + 86400, 10800) if at > current]
    if None in remaining:
        return None
    return dict(ref="today", date=today, complete=True,
                slot_high_c=max([float(max(seen.values())), *remaining]))


def forecast_data(session, city, batch, now, local, max_age):
    if not batch:
        return {"status": "pending" if city.forecast_pending else "missing"}, None
    if now - batch >= max_age:
        return {"status": "stale"}, None
    f = WeatherForecast
    rows = session.query(f).filter_by(city_id=city.id, forecast_dt=batch).order_by(f.dt, f.id).all()
    # 整批保留，包括刚过去的时点。as_of 放在输入末尾，半小时内的时间变化不改写预报前缀。
    slots, temperatures = [], {}
    for row in {r.dt: r for r in rows}.values():
        p = weather_point(row, f"f{len(slots)+1}", local)
        p["pop"] = valid(row.pop, 0, 1)
        value = temperatures[row.dt] = p["temperature_c"]
        previous = temperatures.get(row.dt - 86400)
        p["change_vs_previous_day_same_time_c"] = (
            round(value - previous, 2) if value is not None and previous is not None else None)
        slots.append(p)
    if not slots:
        return {"status": "missing"}, None
    timestamps = list(temperatures)
    regular = len(slots) == 40 and all(b - a == 10800 for a, b in zip(timestamps, timestamps[1:]))
    return dict(status="fresh" if regular else "partial", collected_at=local(batch),
                interval_hours=3, slots=slots, daily=daily_summary(slots)), batch + max_age


@dataclass
class Context:
    now: datetime
    city_version: str
    batch: int
    data: dict
    deadlines: dict

    @property
    def sources(self):
        return {k: self.data[name]["status"] for k, name in (
            ("indoor", "indoor"), ("realtime", "outdoor"), ("forecast", "forecast"))}


def load_context(session, room, timestamp, forecast_hours=3):
    city = active_city(session)
    offset = city.timezone if city and city.timezone is not None else 28800
    tz = timezone(timedelta(seconds=offset))
    now = datetime.fromtimestamp(timestamp, tz)

    def local(ts):
        return datetime.fromtimestamp(ts, tz).isoformat()

    batch = latest_batch(session, city, timestamp)
    indoor, indoor_end = indoor_data(session, room, timestamp, local)
    outdoor, rt_end = {"status": "missing"}, None
    forecast, fc_end = {"status": "missing"}, None
    sun = {}
    if city:
        outdoor, rt_end = realtime_data(session, city, timestamp, local)
        forecast, fc_end = forecast_data(session, city, batch, timestamp, local, 7200 * forecast_hours)
        start = int(now.replace(hour=0, minute=0, second=0).timestamp())
        record = session.query(SunriseSunset).filter(
            SunriseSunset.city_id == city.id, SunriseSunset.sunrise.between(start, start+86399)
        ).order_by(SunriseSunset.id.desc()).first()
        if record:
            sun = dict(sunrise=local(record.sunrise), sunset=local(record.sunset) if record.sunset else None)
    data = dict(forecast=forecast, sun=sun, today_high=today_high(session, city, now, forecast),
                outdoor=outdoor, indoor=indoor, as_of=now.isoformat())
    return Context(now, version(city), batch, data,
                   {"forecast": fc_end, "realtime": rt_end, "indoor": indoor_end})
