"""独立的天气调度进程。每次采集都使用新进程，避免长时间持有数据库连接。"""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import signal
import subprocess
import sys

from apscheduler.schedulers.blocking import BlockingScheduler

from weather_settings import Settings, api_keys, read_locations

GETTER = Path(__file__).with_name("weather_data_getter.py")


def run_once(timeout):
    print(f"{datetime.now(timezone.utc).isoformat()} 开始采集天气")
    try:
        job = subprocess.run([sys.executable, "-u", str(GETTER)], timeout=timeout)
    except subprocess.TimeoutExpired:
        print(f"采集超过 {timeout} 秒，已终止本轮任务")
        return 124
    if job.returncode:
        print(f"天气任务未完成，退出码 {job.returncode}")
    return job.returncode


def health(session, settings, cities, active):
    from weather_data_getter import forecast_due, realtime_age
    from weather_location_manager import coordinates_changed
    from weather_models import City

    city = session.query(City).filter_by(location_key=active, is_active=True).one_or_none()
    if city is None or coordinates_changed(city, cities[active]):
        print("等待当前配置地点的实时天气入库")
        return 1
    # 和 Smart Clock 一致，使用 UTC 入库时间。预报单独报告，不影响实时天气健康状态。
    age = realtime_age(session, city.id)
    if age is None:
        print("当前地点还没有实时天气")
        return 1
    print(f"{active} 实时天气距今 {age:.0f} 秒，限值 {settings.health_max_age} 秒")
    if forecast_due(session, city, settings.forecast_hours):
        print("本窗口预报待采集")
    return 0 if 0 <= age <= settings.health_max_age else 1


def schedule(settings):
    scheduler = BlockingScheduler(timezone=timezone.utc)
    minutes = settings.interval_minutes
    scheduler.add_job(
        run_once, "cron", minute="0" if minutes == 60 else f"*/{minutes}",
        args=[settings.job_timeout], next_run_time=datetime.now(timezone.utc),
        max_instances=1, coalesce=True, misfire_grace_time=60,
    )
    print(f"启动天气采集，每 {minutes} 分钟一次，预报窗口 {settings.forecast_hours} 小时")
    signal.signal(signal.SIGTERM, lambda *_: scheduler.shutdown(wait=False))
    scheduler.start()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--health", action="store_true")
    actions.add_argument("--check", action="store_true")
    actions.add_argument("--once", action="store_true")
    args = parser.parse_args()
    settings = Settings.from_env(os.environ)
    api_keys(os.environ)
    if args.check or args.health:
        cities, active = read_locations(os.environ["WEATHER_LOCATIONS_FILE"])
        if args.check:
            print("天气镜像、环境变量、地点配置及容器读权限检查通过")
            return 0
        from home_db import db_manager
        with db_manager.session_scope() as session:
            return health(session, settings, cities, active)
    if args.once:
        return run_once(settings.job_timeout)
    schedule(settings)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ValueError as error:
        raise SystemExit(str(error))
    except Exception as error:
        raise SystemExit(f"天气服务异常 {type(error).__name__}，请检查配置、数据库及采集日志")
