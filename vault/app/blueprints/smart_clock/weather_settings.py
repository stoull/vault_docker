"""部署预检和采集进程共用的配置解析。仅依赖 Python 标准库。"""
from dataclasses import dataclass
import json
from pathlib import Path
import re


@dataclass(frozen=True)
class Settings:
    interval_minutes: int
    forecast_hours: int
    request_timeout: int
    job_timeout: int
    max_retries: int
    retry_delay: int
    health_max_age: int

    @classmethod
    def from_env(cls, env):
        def number(key, default, minimum=1):
            value = str(env.get(key, default))
            if not value.isdecimal() or int(value) < minimum:
                raise ValueError(f"{key} 应为不小于 {minimum} 的整数")
            return int(value)

        settings = cls(
            number("WEATHER_INTERVAL_MINUTES", 5),
            number("WEATHER_FORECAST_INTERVAL_HOURS", 3),
            number("WEATHER_REQUEST_TIMEOUT", 20),
            number("WEATHER_JOB_TIMEOUT", 180),
            number("WEATHER_MAX_RETRIES", 2, 0),
            number("WEATHER_RETRY_DELAY", 10, 0),
            number("WEATHER_HEALTH_MAX_AGE", 900),
        )
        if 60 % settings.interval_minutes:
            raise ValueError("WEATHER_INTERVAL_MINUTES 必须能整除 60")
        if 24 % settings.forecast_hours:
            raise ValueError("WEATHER_FORECAST_INTERVAL_HOURS 必须能整除 24")
        if settings.health_max_age <= 60 * settings.interval_minutes:
            raise ValueError("WEATHER_HEALTH_MAX_AGE（秒）应大于采集间隔")
        return settings


def api_keys(env):
    keys = [env.get(name, "").strip() for name in
            ("WEATHER_API_KEY", "WEATHER_API_KEY2", "WEATHER_API_KEY3")]
    if not keys[0] or any("..." in key or key.lower() in {"your_api_key_here", "changeme"} for key in keys):
        raise ValueError("请填写 WEATHER_API_KEY，未使用的备用密钥留空")
    return [key for key in keys if key]


def validate_locations(cities, active):
    if not isinstance(cities, dict) or not isinstance(active, str) or active not in cities:
        raise ValueError("ACTIVE_LOCATION 必须是 CITIES 中的地点标识")
    for key, item in cities.items():
        if not re.fullmatch(r"[a-z0-9_-]{1,100}", key) or not isinstance(item, dict):
            raise ValueError("请检查 CITIES 地点标识及内容")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError(f"{key} 的 name 无效")
        for field, limit in (("lat", 90), ("lon", 180)):
            value = item.get(field)
            if type(value) not in (int, float) or not -limit <= value <= limit:
                raise ValueError(f"{key} 的 {field} 无效")


def read_locations(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"无法读取 {path}，请从 weather/locations.example.json 复制并检查读权限") from error
    except ValueError as error:
        raise ValueError(f"{path} 必须为有效的 UTF-8 JSON 文件") from error
    if not isinstance(data, dict):
        raise ValueError("地点配置应为含 CITIES 和 ACTIVE_LOCATION 的 JSON 对象")
    cities, active = data.get("CITIES"), data.get("ACTIVE_LOCATION")
    validate_locations(cities, active)
    return cities, active
