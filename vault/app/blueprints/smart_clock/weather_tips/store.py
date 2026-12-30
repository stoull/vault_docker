"""提示缓存的读写逻辑。读取接口不调用大模型。"""
from datetime import datetime, timedelta, timezone

from .context import active_city, latest_batch, version
from .models import Snapshot


def save_snapshot(session, room, ctx, items):
    generated = int(ctx.now.timestamp())
    midnight = (ctx.now + timedelta(days=1)).replace(hour=0, minute=0, second=0)
    expires = min(generated + 35 * 60, int(midnight.timestamp()))
    city = active_city(session)
    if version(city) != ctx.city_version or latest_batch(session, city, generated) != ctx.batch:
        return False
    row = session.get(Snapshot, room, with_for_update=True)
    if row and row.generated_at > generated:
        return False
    if row is None:
        row = Snapshot(location_id=room)
        session.add(row)
    row.generated_at, row.expires_at = generated, expires
    row.city_version, row.forecast_dt = ctx.city_version, ctx.batch
    row.payload = dict(items=items, sources=ctx.sources, deadlines=ctx.deadlines)
    return True


def read_snapshot(session, room, limit, now):
    row = session.get(Snapshot, room)
    city = active_city(session)
    offset = city.timezone if city and city.timezone is not None else 28800
    tz = timezone(timedelta(seconds=offset))

    def iso(ts):
        return datetime.fromtimestamp(ts, tz).isoformat()

    result = dict(location_id=room, timezone="Asia/Shanghai" if offset == 28800 else str(tz),
                  status="unavailable", sources=dict(indoor="missing", realtime="missing", forecast="missing"),
                  generated_at=None, expires_at=None, items=[])
    if not row or not row.generated_at <= now < row.expires_at or row.city_version != version(city):
        return result

    sources = dict(row.payload["sources"])
    for key, deadline in row.payload["deadlines"].items():
        if deadline is not None and deadline <= now:
            sources[key] = "stale"
    if city and city.forecast_pending:
        sources["forecast"] = "pending"
    elif row.forecast_dt != latest_batch(session, city, now):
        sources["forecast"] = "stale"

    available = {k for k, status in sources.items() if status in ("fresh", "partial")}
    if available:
        result["status"] = "ok" if set(sources.values()) == {"fresh"} else "partial"
    result.update(sources=sources, generated_at=iso(row.generated_at), expires_at=iso(row.expires_at))
    for stored in row.payload["items"]:
        item = dict(stored)
        expires = min(row.expires_at, item.pop("deadline"))
        if item.pop("origin") in available and expires > now:
            result["items"].append(dict(item, expires_at=iso(expires)))
            if len(result["items"]) == limit:
                break
    return result
