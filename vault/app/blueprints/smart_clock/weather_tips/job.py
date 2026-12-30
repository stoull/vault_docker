"""半小时一个窗口。网络请求前后使用独立的短事务。"""
import time

from sqlalchemy.exc import IntegrityError

from . import deepseek
from .context import load_context
from .events import fallback, render
from .models import Call
from .store import save_snapshot


def reserve(db, room, timestamp, model, period, rates, retry_on_switch=False):
    window = timestamp // 1800 * 1800
    try:
        with db.session_scope() as session:
            if retry_on_switch:
                # 显式切换平台后可单独补测一次，保留原始失败行。对本窗口加锁，
                # 防止并发手动任务为同一失败记录重复补测。
                attempts = session.query(Call).filter(
                    Call.location_id == room, Call.window_start >= window,
                    Call.window_start < window + 1800
                ).with_for_update().all()
                if len(attempts) != 1:
                    return None
                previous = attempts[0]
                if (previous.status != "network_error" or previous.http_status is not None
                        or previous.request_id or previous.total_tokens is not None
                        or previous.model.startswith("newapi/") == model.startswith("newapi/")):
                    return None
                # 手动窗口从本次实际发起时刻开始，原定时窗口的唯一键仍然有效。
                window = timestamp
            call = Call(location_id=room, window_start=window, started_at=timestamp, model=model,
                        price_period=period, rates_cny_per_million=rates, status="pending")
            session.add(call)
            session.flush()
            return call.id
    except IntegrityError:
        with db.session_scope() as session:
            if session.query(Call.id).filter_by(location_id=room, window_start=window).first():
                return None
        raise


def run_room(db, room, provider, forecast_hours=3, now=None, *, retry_on_switch=False):
    now = int(time.time()) if now is None else now
    with db.session_scope() as session:
        ctx = load_context(session, room, now, forecast_hours)

    if retry_on_switch and (not provider.api_key or not any(ctx.deadlines.values())):
        return "not_eligible"
    items = None
    if provider.api_key and any(ctx.deadlines.values()):
        if provider.model == "deepseek-flash" and not provider.rates:
            period, rates = deepseek.pricing(now)
        else:
            period, rates = "custom", provider.rates
        call_id = reserve(db, room, now, provider.billing_model, period, rates, retry_on_switch)
        if call_id is None:
            return "not_eligible" if retry_on_switch else "already_called"
        metrics = {"status": "internal_error"}
        try:
            proposed, metrics = deepseek.analyze(provider, ctx.data, rates)
            if proposed is not None:
                items = render(ctx, room, proposed, "ai")
                if len(items) != len(proposed):
                    metrics["status"] = "partial" if items else "invalid_evidence"
                    if not items:
                        items = None
        finally:
            print(f"{provider.billing_model} call={call_id} status={metrics['status']} "
                  f"tokens={metrics.get('total_tokens')} cost_cny={metrics.get('estimated_cost_cny')}")
            with db.session_scope() as session:
                session.query(Call).filter_by(id=call_id).update(metrics)
    if items is None:
        items = fallback(ctx, room)
    with db.session_scope() as session:
        if not save_snapshot(session, room, ctx, items):
            return "superseded"
    return "saved"
