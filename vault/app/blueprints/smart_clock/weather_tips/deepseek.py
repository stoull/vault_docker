"""DeepSeek 直连和 New API 的 Chat Completions 请求及计量，不重试或跟随重定向。"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import time

import requests

BEIJING = timezone(timedelta(hours=8))

# https://api-docs.deepseek.com/zh-cn/quick_start/pricing/
# 国务院公布的放假区间，按北京时间 MMDD。周末调休上班仍按周末计。
HOLIDAYS = {
    2026: ((101, 103), (215, 223), (404, 406), (501, 505), (619, 621), (925, 927), (1001, 1007)),
    2027: ((101, 103), (205, 213), (403, 405), (501, 505), (609, 609), (915, 915), (1001, 1007)),
}

SYSTEM = """你是家庭时钟的天气助手。阅读数据，自主判断值得提醒的变化。仅输出 JSON。
as_of 是当地时间。带 columns 和 rows 的表格按列名解释，at 是时点。温度单位℃，湿度%，风速m/s。
预报每三小时一条，pop 是单时段降水概率(0到1)，rain_3h_mm 是截至该时点的三小时雨量。
weather_id 为 OpenWeather 代码。室内 series_30m 按时间升序。null 是缺失，过期来源不可用。
只考虑现在和未来两天，忽略已经结束的雨段。关注穿衣、出门、除湿，避免重复或无关提醒。
自主决定重要程度和排序，最多三条，每种至多一条。无重要事件返回 {"items":[]}。
有提示时按以下格式输出：
{"items":[{"type":"temperature_drop","level":"normal","target_date":"YYYY-MM-DD","text":"{fact}，记得添衣","evidence_refs":["d1","d2"]}]}
level 只允许 high 或 normal。text 必须以字面量 {fact} 开头，由服务器填入事实，可追加一句简短中文建议，不添加数字、时间或其他天气事实。
只引用本次输入真实的 ref。type 与依据对应如下：
temperature_drop：相邻两个完整日的 d 引用，或相邻两天同一时刻的两个 f 引用，按先后顺序。target_date 是降温日。对比明天与今天时可用 today_high 的 today 引用，这是今天实况和剩余预报的综合最高温估计。
rain_expected：预计降雨的未来 f 时段，注意低概率和降雪。rain_now：当前确实有雨，引用 now。
indoor_humid：房间湿度持续偏高，引用连续的 i 采样点，必须包含最新点。
rain_now 和 indoor_humid 的 target_date 是今天。不要编造依据。"""


def compact_input(data):
    # 只写一次列名，保持列和记录顺序。预报整批稳定，时变字段放在最后。
    forecast = dict(data["forecast"])
    slots = forecast.get("slots")
    if slots:
        columns = list(slots[0])
        forecast["slots"] = {"columns": columns, "rows": [[p[k] for k in columns] for p in slots]}
    return json.dumps({**data, "forecast": forecast}, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def pricing(timestamp):
    local = datetime.fromtimestamp(timestamp, BEIJING)
    day = local.month * 100 + local.day
    holiday = any(a <= day <= b for a, b in HOLIDAYS.get(local.year, ()))
    peak = local.weekday() < 5 and not holiday and (9 <= local.hour < 12 or 14 <= local.hour < 18)
    if peak:
        return "peak", {"hit": "0.04", "miss": "2", "output": "8"}
    return "off_peak", {"hit": "0.02", "miss": "1", "output": "4"}


def meter(usage, rates):
    """仅在单价和用量足以计价时估算费用。没有缓存明细时不推测命中量。"""
    if not isinstance(usage, dict):
        return {}
    keys = ("prompt_tokens", "completion_tokens", "total_tokens",
            "prompt_cache_hit_tokens", "prompt_cache_miss_tokens")
    counts = {k: usage[k] for k in keys if type(usage.get(k)) is int and 0 <= usage[k] < 2**31}
    prompt = counts.get("prompt_tokens")
    out = counts.get("completion_tokens")
    hit = counts.get("prompt_cache_hit_tokens")
    miss = counts.get("prompt_cache_miss_tokens")
    details = usage.get("prompt_tokens_details")
    if hit is None and isinstance(details, dict) and type(details.get("cached_tokens")) is int:
        hit = details["cached_tokens"]
    if prompt is None or out is None:
        return counts
    counts.setdefault("total_tokens", prompt + out)
    if hit is None and miss is not None:
        hit = prompt - miss
    if hit is None:
        if rates and rates["hit"] == rates["miss"]:
            counts["estimated_cost_cny"] = (prompt * Decimal(rates["miss"])
                                           + out * Decimal(rates["output"])) / 1_000_000
        return counts
    if not 0 <= hit <= prompt or (miss is not None and hit + miss != prompt):
        return counts
    miss = prompt - hit
    counts.update(prompt_cache_hit_tokens=hit, prompt_cache_miss_tokens=miss)
    if rates:
        counts["estimated_cost_cny"] = (hit * Decimal(rates["hit"]) + miss * Decimal(rates["miss"])
                                       + out * Decimal(rates["output"])) / 1_000_000
    return counts


def analyze(provider, data, rates):
    body = dict(model=provider.model, messages=[{"role": "system", "content": SYSTEM},
                                               {"role": "user", "content": compact_input(data)}],
                stream=False, response_format={"type": "json_object"}, max_tokens=350)
    if provider.name == "deepseek":
        body["thinking"] = {"type": "disabled"}
    elif provider.model == "deepseek-flash":
        body["reasoning_effort"] = "none"
    started = time.monotonic()
    metrics = {"status": "invalid_response"}
    try:
        response = requests.post(provider.url, headers={"Authorization": "Bearer " + provider.api_key},
                                 json=body, timeout=(5, 30), allow_redirects=False)
        metrics["http_status"] = response.status_code
        if response.status_code != 200:
            metrics["status"] = "http_error"
        result = response.json()
        # 即使生成失败、被截断或建议校验失败，已经消耗的 token 仍需记录。
        metrics.update(meter(result.get("usage"), rates))
        if isinstance(result.get("id"), str):
            metrics["request_id"] = result["id"][:128]
        if response.status_code == 200:
            choice = result["choices"][0]
            if choice["finish_reason"] == "stop":
                items = json.loads(choice["message"]["content"])["items"]
                if isinstance(items, list) and len(items) <= 3:
                    metrics["status"] = "ok"
                    return items, metrics
    except requests.Timeout:
        metrics["status"] = "timeout"
    except (ValueError, AttributeError, KeyError, IndexError, TypeError):
        pass
    except requests.RequestException:
        metrics["status"] = "network_error"
    finally:
        metrics["latency_ms"] = round((time.monotonic() - started) * 1000)
    return None, metrics
