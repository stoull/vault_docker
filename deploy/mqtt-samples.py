#!/usr/bin/env python3
"""在服务器上并行监听两个环境主题。只输出允许的采样字段，其余值做脱敏处理。"""
import argparse
import concurrent.futures
import json
import re
import subprocess
import sys

VISIBLE_NUMBERS = {
    "sensor_id", "sensor_type", "temperature", "humidity", "illuminance", "pm25",
    "co2", "hcho", "tvoc", "pressure", "smoke_gas", "cpu_frequency_mhz",
    "cpu_temperature", "total_storage_bytes", "used_storage_bytes", "free_storage_bytes",
    "storage_usage_percent", "total_memory_bytes", "used_memory_bytes", "free_memory_bytes",
    "memory_usage_percent", "uptime_seconds", "reset_reason", "battery_level_percent", "rssi",
}


def redact(message):
    data = json.loads(message["payload"])
    if not isinstance(data, dict):
        raise ValueError("需要 JSON 对象")
    sample = {}
    for key, value in data.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", key):
            continue
        if key in VISIBLE_NUMBERS and type(value) in (float, int):
            sample[key] = value
        elif key == "sensor_type" and isinstance(value, str) and re.fullmatch(r"[\w.-]{1,24}", value):
            sample[key] = value
        elif key == "created_at" and isinstance(value, str) and re.fullmatch(r"[0-9:.+ TZ-]{1,33}", value):
            sample[key] = value
        else:
            sample[key] = "***"
    return sample


def listen(kind, args):
    topic = f"home/+/env/+/{kind}"
    # 密码在容器内部展开。两个单独的客户端防止连续两条 state 占用 metrics 的名额。
    command = [
        "docker", "exec", args.container, "sh", "-ec",
        'exec mosquitto_sub -h 127.0.0.1 -p 1883 -u "$MOSQUITTO_USERNAME" '
        '-P "$MOSQUITTO_PASSWORD" -C 1 -F "%j" "$@"',
        "sample", "-t", topic, "-W", str(args.timeout),
    ]
    if not args.include_retained:
        command.append("-R")
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        print(f"{topic} 未收到消息，{result.stderr.strip() or '请检查连接、订阅权限及设备上报'}", file=sys.stderr)
        return False
    try:
        message = json.loads(result.stdout)
        source = "历史保留" if message["retain"] else "实时"
        safe = json.dumps(redact(message), ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError, KeyError):
        print(f"{topic} 收到消息，但格式不符合预期。为保护隐私未显示原文。", file=sys.stderr)
        return False
    print(f"{topic} [{source}] {safe}", flush=True)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", default="vault_docker-mosquitto-1")
    parser.add_argument("--timeout", type=int, default=420, help="等待秒数，默认 420")
    parser.add_argument("--include-retained", action="store_true", help="允许读取上次的保留消息")
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("等待秒数必须大于零")
    print(f"正在等待 state 和 metrics 各一条，最多 {args.timeout} 秒。", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(listen, kind, args) for kind in ("state", "metrics")]
        return 0 if all(task.result() for task in results) else 1


if __name__ == "__main__":
    sys.exit(main())
