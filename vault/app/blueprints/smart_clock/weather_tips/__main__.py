"""python -m app.blueprints.smart_clock.weather_tips [--once]"""
import argparse
from datetime import date, datetime, timezone
import os
import signal

from apscheduler.schedulers.blocking import BlockingScheduler

from ..home_db import db_manager
from . import location_ids
from .deepseek import BEIJING
from .job import run_room
from .models import Base, Call
from .provider import from_env


def usage_report(session, day):
    start = int(datetime.combine(day, datetime.min.time(), tzinfo=BEIJING).timestamp())
    calls = session.query(Call).filter(
        Call.started_at >= start, Call.started_at < start + 86400
    ).order_by(Call.started_at, Call.id).all()
    print(f"{day} 北京时间   位置  模型  状态  计费档  输入  命中  未命中  输出  总计  估算费用(元)")
    for call in calls:
        at = datetime.fromtimestamp(call.started_at, BEIJING).strftime("%H:%M:%S")
        fields = (call.prompt_tokens, call.prompt_cache_hit_tokens, call.prompt_cache_miss_tokens,
                  call.completion_tokens, call.total_tokens, call.estimated_cost_cny)
        print(at, call.location_id, call.model, call.status, call.price_period,
              *(v if v is not None else "-" for v in fields))
    known = [c.estimated_cost_cny for c in calls if c.estimated_cost_cny is not None]
    tokens = sum(c.total_tokens for c in calls if c.total_tokens is not None)
    print(f"共 {len(calls)} 次，已知 {tokens} tokens，已估算 {sum(known):.8f} 元，"
          f"费用未知 {len(calls) - len(known)} 次")


def run(provider, retry_on_switch=False):
    failed = False
    hours = int(os.getenv("WEATHER_FORECAST_INTERVAL_HOURS", "3"))
    for room in location_ids():
        try:
            status = run_room(db_manager, room, provider, hours, retry_on_switch=retry_on_switch)
            print(f"天气提示 location_id={room} {status}")
        except Exception as error:
            # 只输出异常类型，避免请求头、传感器数据或 SQL 参数进入容器日志。
            print(f"天气提示 location_id={room} 失败 {type(error).__name__}")
            failed = True
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--once", action="store_true")
    actions.add_argument("--retry-on-switch", action="store_true",
                         help="仅在本窗口原平台连接失败且未收到响应时，换平台后手动补测一次")
    actions.add_argument("--usage", nargs="?", type=date.fromisoformat, const=datetime.now(BEIJING).date(),
                         help="按北京时间查看 YYYY-MM-DD 逐次用量，默认今天")
    args = parser.parse_args()
    if args.usage:
        with db_manager.session_scope() as session:
            usage_report(session, args.usage)
        return 0
    if not location_ids():
        raise SystemExit("请设置 WEATHER_TIPS_LOCATION_IDS")
    try:
        provider = from_env(os.environ)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    Base.metadata.create_all(db_manager.engine)
    print(f"天气提示平台 {provider.name}，模型 {provider.model}")
    if not provider.api_key:
        print(f"未配置 {provider.name.upper()}_API_KEY，使用本地模板")
    if args.once or args.retry_on_switch:
        return run(provider, retry_on_switch=args.retry_on_switch)
    scheduler = BlockingScheduler(timezone=timezone.utc)
    # 略晚于整点的天气采集。启动时补本窗口，数据库唯一键防止重复扣费。
    scheduler.add_job(run, "cron", args=[provider], minute="0,30", second=45, max_instances=1,
                      coalesce=True, misfire_grace_time=120, next_run_time=datetime.now(timezone.utc))
    signal.signal(signal.SIGTERM, lambda *_: scheduler.shutdown(wait=True))
    scheduler.start()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
