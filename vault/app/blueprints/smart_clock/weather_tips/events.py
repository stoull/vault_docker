"""用本轮数据核对模型证据，日期、数值、有效期均由服务端写入。"""
from datetime import datetime, timedelta

ADVICE = {
    "rain_now": ("出门记得带伞", "记得带伞", "路上注意防滑"),
    "rain_expected": ("出门记得带伞", "记得带伞", "记得收衣服", "出门带伞"),
    "temperature_drop": ("记得添衣", "出门带件外套", "注意保暖", "出门记得添衣"),
    "indoor_humid": ("可以开会儿除湿", "可以考虑除湿", "注意防潮"),
}


def stamp(p):
    return datetime.fromisoformat(p["at"])


def rain(point, *, observed=False):
    code = point.get("weather_id") or 0
    return (300 <= code < 600 or 200 <= code <= 202 or 230 <= code <= 232
            or not observed and (point.get("rain_3h_mm") or 0) > 0 and not 600 <= code < 700)


def humidity_period(points):
    period = []
    for p in reversed(points):
        if (p["humidity_pct"] is None or p["humidity_pct"] < 70 or
                period and stamp(period[-1]) - stamp(p) > timedelta(minutes=8)):
            break
        period.append(p)
    if len(period) >= 4 and stamp(period[0]) - stamp(period[-1]) >= timedelta(minutes=15):
        return period[::-1]
    return []


def evidence(ctx, kind, target, refs):
    """返回事实、可展示依据、受影响的数据源和事件截止时间。"""
    today = ctx.now.date()
    labels = {(today + timedelta(days=i)).isoformat(): day
              for i, day in enumerate(("今天", "明天", "后天"))}
    if target not in labels:
        return None
    label = labels[target]
    forecast = ctx.data["forecast"]
    slots = {p["ref"]: p for p in forecast.get("slots", [])}
    days = {d["ref"]: d for d in forecast.get("daily", [])}
    if ctx.data.get("today_high"):
        days["today"] = ctx.data["today_high"]
    if kind == "temperature_drop" and len(refs) == 2 and label != "今天":
        first, second = refs
        previous = "明天" if label == "后天" else "今天"
        if first in days and second in days:
            a, b = days[first], days[second]
            if not (a["complete"] and b["complete"] and b["date"] == target and
                    (datetime.fromisoformat(target) - timedelta(days=1)).date().isoformat() == a["date"]):
                return None
            drop = round(a["slot_high_c"] - b["slot_high_c"], 2)
            info = dict(baseline_date=a["date"], baseline_high_c=a["slot_high_c"],
                        target_high_c=b["slot_high_c"], drop_c=drop)
            fact = f"{label}最高温预计比{previous}低约{round(drop)}℃"
        elif first in slots and second in slots:
            a, b = slots[first], slots[second]
            if (stamp(b) - stamp(a) != timedelta(days=1) or b["at"][:10] != target
                    or b["change_vs_previous_day_same_time_c"] is None):
                return None
            drop = -b["change_vs_previous_day_same_time_c"]
            info = dict(baseline_at=a["at"], target_at=b["at"], drop_c=drop)
            fact = f"{label}{stamp(b).hour}点预计比{previous}同期低约{round(drop)}℃"
        else:
            return None
        if drop >= 1:
            return fact, info, "forecast", None
    if kind == "rain_expected" and all(r in slots for r in refs):
        group = [slots[r] for r in refs]
        if any(stamp(p) <= ctx.now or p["at"][:10] != target or not rain(p) or
               (p["pop"] or 0) < 0.3 for p in group):
            return None
        if any(stamp(y) - stamp(x) != timedelta(hours=3) for x, y in zip(group, group[1:])):
            return None
        start, end = stamp(group[0]) - timedelta(hours=3), stamp(group[-1])
        hour = (start + (end - start) / 2).hour
        period = ("凌晨", "上午", "下午", "晚上")[hour // 6]
        if end - start > timedelta(hours=6):
            period = ""
        if start.date() != end.date():
            label = {1: "今晚到明晨", 2: "明晚到后天清晨"}.get((end.date()-today).days, "今天凌晨")
            period = ""
        info = dict(start_at=start.isoformat(), end_at=end.isoformat(),
                    peak_slot_pop=max(p["pop"] for p in group))
        return f"{label}{period}可能有雨", info, "forecast", int(end.timestamp())
    if kind == "rain_now" and label == "今天" and refs == ["now"]:
        p = ctx.data["outdoor"].get("current")
        if p and rain(p, observed=True):
            return "现在有雨", dict(observed_at=p["at"], weather_id=p["weather_id"]), "realtime", None
    if kind == "indoor_humid" and label == "今天":
        period = humidity_period(ctx.data["indoor"]["series_30m"])
        if period and refs[-1] == period[-1]["ref"] and set(refs) <= {p["ref"] for p in period}:
            minutes = int((stamp(period[-1]) - stamp(period[0])).total_seconds() / 60)
            info = dict(humidity_pct=period[-1]["humidity_pct"], duration_minutes=minutes,
                        observed_at=period[-1]["at"])
            return "房间里有点潮", info, "indoor", None
    return None


def render(ctx, room, items, source):
    result = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kind, level = item.get("type"), item.get("level")
        target, refs = item.get("target_date"), item.get("evidence_refs")
        if (not isinstance(kind, str) or kind not in ADVICE or level not in ("high", "normal")
                or not isinstance(target, str) or not isinstance(refs, list) or not refs
                or not all(isinstance(r, str) for r in refs)):
            continue
        checked = evidence(ctx, kind, target, refs)
        if not checked:
            continue
        fact, info, origin, end = checked
        expiry = ctx.deadlines[origin]
        if not expiry:
            continue
        if end:
            expiry = min(end, expiry)
        text = item.get("text", "")
        if not isinstance(text, str) or not text.startswith("{fact}"):
            continue
        advice = text[6:].strip("，。 ")
        if advice not in ADVICE[kind]:
            advice = ADVICE[kind][0]
        message = f"{fact}，{advice}"
        place = ctx.city_version.split(":")[0] if ctx.city_version else "home"
        result.append(dict(id=f"{room}:{place}:{kind}:{target}", type=kind, level=level,
                           text=message if len(message) <= 28 else fact, text_source=source,
                           target_date=target, evidence=info, evidence_refs=refs, origin=origin,
                           deadline=expiry))
    result.sort(key=lambda item: item["level"] != "high")
    unique = {}
    for item in result:
        unique.setdefault(item["type"], item)
    return list(unique.values())[:3]


def fallback(ctx, room):
    """没有密钥或本轮调用异常才执行。模型判断没有事件时不追加模板。"""
    candidates = []
    today = ctx.now.date().isoformat()

    def add(kind, level, refs, date=today):
        candidates.append(dict(type=kind, level=level, target_date=date, text="{fact}", evidence_refs=refs))

    fc = ctx.data["forecast"]
    current = ctx.data["outdoor"].get("current")
    if current and rain(current, observed=True):
        add("rain_now", "high", ["now"])
    else:
        for p in fc.get("slots", []):
            if p["at"][:10] == today and stamp(p) > ctx.now and (p["pop"] or 0) >= 0.6 and rain(p):
                level = "high" if stamp(p) - ctx.now <= timedelta(hours=6) else "normal"
                add("rain_expected", level, [p["ref"]])
                break
    days = [p for p in fc.get("daily", []) if p["date"] >= today]
    if ctx.data.get("today_high"):
        days = [ctx.data["today_high"]] + [p for p in days if p["date"] > today]
    for a, b in zip(days, days[1:]):
        if not a["complete"] or not b["complete"]:
            continue
        change = b["slot_high_c"] - a["slot_high_c"]
        if change <= -5 and b["date"] > today:
            add("temperature_drop", "high" if change <= -8 else "normal", [a["ref"], b["ref"]], b["date"])
            break
    period = humidity_period(ctx.data["indoor"]["series_30m"])
    if period:
        level = "high" if min(p["humidity_pct"] for p in period) >= 80 else "normal"
        add("indoor_humid", level, [p["ref"] for p in period])
    return render(ctx, room, candidates, "template")
