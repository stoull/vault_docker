"""Smart Clock 天气提示。Web 仅读取快照，分析进程单独启动。"""
import os
import re


def location_ids():
    value = os.getenv("WEATHER_TIPS_LOCATION_IDS", "").strip()
    if not value:
        return ()
    ids = [item.strip() for item in value.split(",")]
    if any(not re.fullmatch(r"[1-9][0-9]{0,17}", item) for item in ids):
        raise ValueError("WEATHER_TIPS_LOCATION_IDS 应为逗号分隔的室内位置正整数 ID")
    return tuple(dict.fromkeys(map(int, ids)))
