"""仅新增快照和逐次调用记录，时间戳统一使用 Unix 秒。"""
from sqlalchemy import BigInteger, Column, Integer, JSON, Numeric, String, UniqueConstraint
from sqlalchemy.orm import declarative_base

Base = declarative_base()


class Snapshot(Base):
    __tablename__ = "smart_clock_weather_tips"

    location_id = Column(BigInteger, primary_key=True, autoincrement=False)
    generated_at = Column(BigInteger, nullable=False)
    expires_at = Column(BigInteger, nullable=False)
    city_version = Column(String(128))
    forecast_dt = Column(BigInteger)
    payload = Column(JSON, nullable=False)


class Call(Base):
    __tablename__ = "smart_clock_weather_tip_calls"
    # 先提交名额，再请求模型。并发调度、进程重启都不会为同一时间窗口重复付费。
    __table_args__ = (UniqueConstraint("location_id", "window_start", name="uq_tip_call_window"),)

    id = Column(Integer, primary_key=True)
    location_id = Column(BigInteger, nullable=False)
    window_start = Column(BigInteger, nullable=False)
    started_at = Column(BigInteger, nullable=False, index=True)
    model = Column(String(64), nullable=False)
    request_id = Column(String(128))
    status = Column(String(32), nullable=False)
    http_status = Column(Integer)
    latency_ms = Column(Integer)
    prompt_tokens = Column(Integer)
    prompt_cache_hit_tokens = Column(Integer)
    prompt_cache_miss_tokens = Column(Integer)
    completion_tokens = Column(Integer)
    total_tokens = Column(Integer)
    price_period = Column(String(16), nullable=False)
    rates_cny_per_million = Column(JSON, nullable=False)
    estimated_cost_cny = Column(Numeric(18, 8))
