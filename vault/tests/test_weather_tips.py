"""离线覆盖 smart_clock 的数据、DeepSeek 协议、费用、幂等和 Flask 读取。"""
from contextlib import redirect_stdout
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
import json
import os
import unittest
from unittest.mock import Mock, patch

from flask import Flask
import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.blueprints.smart_clock import api
from app.blueprints.smart_clock.home_model import EnvironmentReadings
from app.blueprints.smart_clock.weather_models import (
    Base, City, WeatherForecast, WeatherRealtime, WeatherType, SunriseSunset,
)
from app.blueprints.smart_clock.weather_tips import __main__ as worker
from app.blueprints.smart_clock.weather_tips import context, deepseek, job, models
from app.blueprints.smart_clock.weather_tips.provider import from_env
from app.blueprints.smart_clock.weather_tips.store import read_snapshot


def ts(when):
    return int(datetime.fromisoformat(when + "+08:00").timestamp())


NOW = ts("2026-12-30T16:30:45")
FIRST = ts("2026-12-30T17:00:00")
USAGE = dict(prompt_tokens=7000, prompt_cache_hit_tokens=5000, prompt_cache_miss_tokens=2000,
             completion_tokens=100, total_tokens=7100)
TIP = dict(type="temperature_drop", level="normal", target_date="2027-01-01",
           text="{fact}，记得添衣", evidence_refs=["d1", "d2"])


def response(items=None, content=None):
    r = Mock(status_code=200)
    if content is None:
        content = json.dumps({"items": items})
    r.json.return_value = dict(id="request-123", usage=USAGE,
                               choices=[dict(finish_reason="stop", message=dict(content=content))])
    return r


class WeatherTipsTest(unittest.TestCase):
    def setUp(self):
        self.direct = from_env({"DEEPSEEK_API_KEY": "mock-key"})
        self.no_key = from_env({})
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        models.Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine)
        self.session_scope = self.sessions.begin
        with self.engine.begin() as conn:
            conn.exec_driver_sql("""CREATE TABLE environment_readings (
                id INTEGER PRIMARY KEY, sensor_id INTEGER, location_id INTEGER,
                created_at DATETIME, received_at DATETIME, temperature REAL, humidity REAL)""")
        with self.session_scope() as s:
            s.add_all([City(id=42, location_key="private-house", name="私密地名", is_active=True,
                            latitude=22.12345, longitude=114, timezone=28800),
                       City(id=43, name="别处", is_active=False), WeatherType(id=1, weather_id=804, main="Clouds"),
                       WeatherType(id=2, weather_id=500, main="Rain"),
                       SunriseSunset(city_id=42, dt=739980, sunrise=ts("2026-12-30T07:00:00"),
                                     sunset=ts("2026-12-30T18:00:00"))])
            for k in (10, 5, 0):
                s.add(WeatherRealtime(city_id=42, dt=NOW-600, created_at=context.utc_naive(NOW-60*k),
                                      temp=21-k, humidity=80, weather_type_id=1))
            for j in range(40):
                temp = 23.11 if j < 11 else 17.41 if j == 11 else 16.96
                s.add(WeatherForecast(city_id=42, forecast_dt=NOW-3600, dt=FIRST+10800*j,
                                      temp=temp, pop=0, weather_type_id=1))
            # 旧批次、其他地点和重复 dt 不得污染本次 40 条时点。
            s.add_all([WeatherForecast(city_id=42, forecast_dt=NOW-7200, dt=FIRST, temp=99),
                       WeatherForecast(city_id=43, forecast_dt=NOW-1, dt=FIRST, temp=99),
                       WeatherForecast(city_id=42, forecast_dt=NOW-3600, dt=FIRST, temp=21, pop=0)])
            for minute in (15, 10, 5, 0):
                for sensor, humidity in [(3, 77), (8, 75)]:
                    date = context.utc_naive(NOW-60*minute)
                    s.execute(EnvironmentReadings.__table__.insert().values(
                        sensor_id=sensor, location_id=3, created_at=date, received_at=date,
                        temperature=23.5, humidity=humidity))
        env = patch.dict(os.environ, WEATHER_TIPS_LOCATION_IDS="3")
        env.start()
        self.addCleanup(env.stop)

    def context(self, now=NOW):
        with self.session_scope() as s:
            return context.load_context(s, 3, now)

    def read(self, now=NOW):
        with self.session_scope() as s:
            return read_snapshot(s, 3, 3, now)

    def test_stable_compact_json_and_aggregation(self):
        c = self.context()
        fc = c.data["forecast"]
        self.assertEqual(len(fc["slots"]), 40)
        self.assertEqual(fc["daily"][2]["high_change_vs_previous_day_c"], -5.7)
        self.assertEqual(fc["slots"][15]["change_vs_previous_day_same_time_c"], -6.15)
        self.assertFalse(fc["daily"][0]["complete"])
        self.assertIsNone(fc["daily"][1]["high_change_vs_previous_day_c"])
        self.assertEqual(c.data["indoor"]["summary_30m"]["humidity_pct"]["count"], 4)
        self.assertEqual(c.data["indoor"]["series_30m"][-1]["humidity_pct"], 76)
        self.assertEqual(c.data["outdoor"]["current"]["temperature_c"], 21)
        self.assertEqual(c.data["outdoor"]["prior_observations"], [])
        self.assertIn("T07:00", c.data["sun"]["sunrise"])
        first = deepseek.compact_input(c.data)
        next_call = deepseek.compact_input(self.context(NOW+1800).data)
        self.assertEqual(first.partition(',"outdoor":')[0], next_call.partition(',"outdoor":')[0])
        self.assertNotEqual(first, next_call)
        self.assertLess(len(first), len(json.dumps(c.data, separators=(",", ":"))))
        for secret in ("private-house", "22.12345", "私密地名", "sensor_id", "location_id"):
            self.assertNotIn(secret, first)
        matrix = json.loads(first)["forecast"]["slots"]
        self.assertEqual([dict(zip(matrix["columns"], row)) for row in matrix["rows"]], fc["slots"])

    @patch.object(deepseek.requests, "post")
    def test_model_usage_and_restart(self, post):
        post.return_value = response([TIP])
        self.assertEqual(job.run_room(self, 3, self.direct, now=NOW), "saved")
        body = post.call_args.kwargs["json"]
        self.assertEqual(post.call_args.args[0], "https://api.deepseek.com/chat/completions")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer mock-key")
        self.assertEqual(body["model"], "deepseek-flash")
        self.assertEqual(body["thinking"]["type"], "disabled")
        self.assertEqual(body["response_format"]["type"], "json_object")
        self.assertNotIn("events", json.loads(body["messages"][1]["content"]))
        self.assertEqual(job.run_room(self, 3, self.direct, now=NOW+600), "already_called")
        self.assertEqual(post.call_count, 1)
        item = self.read()["items"][0]
        self.assertEqual(item["text_source"], "ai")
        self.assertIn("低约6℃", item["text"])
        with self.session_scope() as s:
            call = s.query(models.Call).one()
            self.assertEqual(call.status, "ok")
            self.assertEqual(call.estimated_cost_cny, Decimal("0.005"))
            self.assertEqual(call.prompt_cache_hit_tokens, 5000)
            self.assertEqual(call.total_tokens, 7100)
        post.return_value = response([])
        job.run_room(self, 3, self.direct, now=NOW+1800)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(self.read(NOW+1800)["items"], [])

    @patch.object(deepseek.requests, "post")
    def test_newapi_compatible_request_and_usage(self, post):
        gateway = from_env({"WEATHER_TIPS_AI_PROVIDER": "NewAPI", "NEWAPI_API_KEY": "gateway-key",
                            "DEEPSEEK_API_KEY": "must-not-send", "NEWAPI_MODEL": "newapi/deepseek-flash",
                            "NEWAPI_BASE_URL": "https://ai.joinet-energy.com/v1/"})
        self.assertNotIn("gateway-key", repr(gateway))
        post.return_value = response([TIP])
        post.return_value.json.return_value["usage"] = dict(
            prompt_tokens=1700, completion_tokens=95, prompt_tokens_details={"cached_tokens": 1300})
        self.assertEqual(job.run_room(self, 3, gateway, now=NOW), "saved")
        self.assertEqual(post.call_args.args[0], "https://ai.joinet-energy.com/v1/chat/completions")
        options = post.call_args.kwargs
        self.assertEqual(options["headers"]["Authorization"], "Bearer gateway-key")
        self.assertNotIn("must-not-send", str(options))
        self.assertFalse(options["allow_redirects"])
        self.assertEqual(options["json"]["model"], "deepseek-flash")
        self.assertNotIn("thinking", options["json"])
        self.assertEqual(options["json"]["reasoning_effort"], "none")
        payload = json.loads(options["json"]["messages"][1]["content"])
        self.assertEqual(len(payload["forecast"]["slots"]["rows"]), 40)
        self.assertEqual(self.read()["items"][0]["text_source"], "ai")
        self.assertEqual(job.run_room(self, 3, self.direct, now=NOW+10), "already_called")
        post.assert_called_once()
        with self.session_scope() as s:
            record = s.query(models.Call).one()
            self.assertEqual(record.model, "newapi/deepseek-flash")
            self.assertEqual(record.total_tokens, 1795)
            self.assertEqual(record.prompt_cache_hit_tokens, 1300)
            self.assertEqual(record.prompt_cache_miss_tokens, 400)
            self.assertEqual(record.price_period, "peak")
            self.assertEqual(record.estimated_cost_cny, Decimal("0.001612"))

    @patch.object(deepseek.requests, "post")
    def test_one_explicit_provider_switch_after_network_failure(self, post):
        gateway = from_env({"WEATHER_TIPS_AI_PROVIDER": "newapi", "NEWAPI_API_KEY": "gateway-key"})
        t = ts("2026-12-30T18:04:24")
        post.side_effect = [requests.ConnectionError(), response([TIP])]
        self.assertEqual(job.run_room(self, 3, gateway, now=t, retry_on_switch=True), "not_eligible")
        self.assertEqual(job.run_room(self, 3, self.direct, now=t), "saved")
        self.assertEqual(job.run_room(self, 3, self.direct, now=t+1, retry_on_switch=True), "not_eligible")
        self.assertEqual(job.run_room(self, 3, gateway, now=t+2), "already_called")
        self.assertEqual(job.run_room(self, 3, gateway, now=t+3, retry_on_switch=True), "saved")
        self.assertEqual(job.run_room(self, 3, gateway, now=t+4, retry_on_switch=True), "not_eligible")
        self.assertEqual(job.run_room(self, 3, gateway, now=t+5), "already_called")
        self.assertEqual(post.call_count, 2)
        with self.session_scope() as s:
            first, last = s.query(models.Call).order_by(models.Call.id).all()
            self.assertEqual(first.status, "network_error")
            self.assertEqual(last.status, "ok")
            self.assertEqual(last.price_period, "off_peak")
            self.assertEqual(last.estimated_cost_cny, Decimal("0.0025"))

    @patch.object(deepseek.requests, "post")
    def test_custom_rate_has_priority_and_no_retry_after_success(self, post):
        gateway = from_env({"WEATHER_TIPS_AI_PROVIDER": "newapi", "NEWAPI_API_KEY": "gateway-key",
                            "NEWAPI_INPUT_CNY_PER_MILLION": "1.5", "NEWAPI_OUTPUT_CNY_PER_MILLION": "5"})
        post.return_value = response([])
        self.assertEqual(job.run_room(self, 3, gateway, now=NOW), "saved")
        self.assertEqual(job.run_room(self, 3, self.direct, now=NOW+3, retry_on_switch=True), "not_eligible")
        post.assert_called_once()
        with self.session_scope() as s:
            record = s.query(models.Call).one()
            self.assertEqual(record.price_period, "custom")
            self.assertEqual(record.estimated_cost_cny, Decimal("0.011"))

    @patch.object(deepseek.requests, "post")
    def test_missing_gateway_key_never_reuses_direct_key(self, post):
        gateway = from_env({"WEATHER_TIPS_AI_PROVIDER": "newapi", "DEEPSEEK_API_KEY": "private"})
        self.assertEqual(job.run_room(self, 3, gateway, now=NOW), "saved")
        post.assert_not_called()
        self.assertEqual(self.read()["items"][0]["text_source"], "template")
        self.assertFalse(from_env({"NEWAPI_API_KEY": "private"}).api_key)
        with self.session_scope() as s:
            self.assertEqual(s.query(models.Call).count(), 0)

    def test_gateway_pricing_and_validation(self):
        env = {"WEATHER_TIPS_AI_PROVIDER": "newapi", "NEWAPI_INPUT_CNY_PER_MILLION": "2",
               "NEWAPI_OUTPUT_CNY_PER_MILLION": "6", "NEWAPI_MODEL": "another-model"}
        gateway = from_env(env)
        self.assertEqual(gateway.model, "another-model")
        usage = {"prompt_tokens": 1000, "completion_tokens": 200}
        self.assertEqual(deepseek.meter(usage, gateway.rates)["estimated_cost_cny"], Decimal("0.0032"))
        env["NEWAPI_CACHED_INPUT_CNY_PER_MILLION"] = "0.5"
        rates = from_env(env).rates
        self.assertNotIn("estimated_cost_cny", deepseek.meter(usage, rates))
        self.assertEqual(deepseek.meter(USAGE, rates)["estimated_cost_cny"], Decimal("0.0071"))
        for name, value in (("WEATHER_TIPS_AI_PROVIDER", "unknown"), ("NEWAPI_MODEL", "newapi/"),
                            ("NEWAPI_BASE_URL", "http://example.com/v1"),
                            ("NEWAPI_BASE_URL", "https://secret@example.com/v1"),
                            ("NEWAPI_BASE_URL", "https://example.com/v1?token=abc"),
                            ("NEWAPI_INPUT_CNY_PER_MILLION", "NaN")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                from_env({**env, name: value})

    @patch.object(deepseek.requests, "post")
    def test_missing_key_and_read_only_api(self, post):
        app = Flask(__name__)
        app.register_blueprint(api.clock_bp)
        client = app.test_client()
        path = "/smart-clock/weather/tips"
        with patch.object(api, "db_manager", self), patch.object(api.time, "time", return_value=NOW):
            for query in ("", "?location_id=x", "?location_id=3&limit=4", "?location_id=3&limit=a"):
                self.assertEqual(client.get(path+query).status_code, 400)
            self.assertEqual(client.get(path+"?location_id=4").status_code, 404)
            url = path+"?location_id=3&limit=1"
            self.assertEqual(client.get(url).json["data"]["status"], "unavailable")
            job.run_room(self, 3, self.no_key, now=NOW)
            for _ in range(3):
                data = client.get(url).json["data"]
                self.assertEqual(data["status"], "ok")
                self.assertEqual(len(data["items"]), 1)
                self.assertEqual(data["items"][0]["text_source"], "template")
            self.assertEqual({p["type"] for p in self.read()["items"]}, {"indoor_humid", "temperature_drop"})
            self.assertEqual(self.read(NOW+2100)["status"], "unavailable")
        post.assert_not_called()
        with self.session_scope() as s:
            self.assertEqual(s.query(models.Call).count(), 0)

    @patch.object(deepseek.requests, "post")
    def test_bad_evidence_and_malformed_still_charge_usage(self, post):
        post.side_effect = [response([dict(TIP, evidence_refs=["bad", "d2"])]), response(content=" ")]
        for i in range(2):
            job.run_room(self, 3, self.direct, now=NOW+1800*i)
            self.assertEqual(self.read(NOW+1800*i)["items"][0]["text_source"], "template")
        with self.session_scope() as s:
            calls = s.query(models.Call).order_by(models.Call.id).all()
            self.assertEqual([c.status for c in calls], ["invalid_evidence", "invalid_response"])
            self.assertTrue(all(c.estimated_cost_cny == Decimal("0.005") for c in calls))

    @patch.object(deepseek.requests, "post", side_effect=requests.Timeout())
    def test_timeout_unknown_cost_and_template(self, post):
        job.run_room(self, 3, self.direct, now=NOW)
        self.assertTrue(self.read()["items"])
        with self.session_scope() as s:
            call = s.query(models.Call).one()
            self.assertEqual(call.status, "timeout")
            self.assertIsNone(call.estimated_cost_cny)
            self.assertIsNone(call.total_tokens)

    def test_stale_conflict_and_city_change(self):
        with self.session_scope() as s:
            s.query(EnvironmentReadings).filter_by(sensor_id=3).update({"humidity": 95})
        self.assertEqual(self.context().sources["indoor"], "conflict")
        self.assertEqual(self.context(NOW+650).sources["indoor"], "stale")
        job.run_room(self, 3, self.no_key, now=NOW)
        with self.session_scope() as s:
            s.get(City, 42).forecast_pending = True
        self.assertEqual(self.read()["items"], [])
        self.assertEqual(self.context().sources["forecast"], "pending")
        with self.session_scope() as s:
            s.get(City, 42).latitude = 25
        self.assertEqual(self.read()["status"], "unavailable")

    def test_tomorrow_needs_observed_baseline(self):
        self.assertIsNone(self.context().data["today_high"])
        with self.session_scope() as s:
            for hour in (2, 5, 8, 11, 14):
                at = ts(f"2026-12-30T{hour:02d}:00:00")
                s.add(WeatherRealtime(city_id=42, dt=at, created_at=context.utc_naive(at),
                                      temp=30 if hour == 14 else 24, weather_type_id=1))
        self.assertEqual(self.context().data["today_high"]["slot_high_c"], 30)
        job.run_room(self, 3, self.no_key, now=NOW)
        tip = self.read()["items"][0]
        self.assertEqual(tip["target_date"], "2026-12-31")
        self.assertEqual(tip["evidence_refs"], ["today", "d1"])
        self.assertIn("低约7℃", tip["text"])

    @patch.object(deepseek.requests, "post")
    def test_http_failure_and_report(self, post):
        denied = Mock(status_code=429)
        denied.json.return_value = {"error": {"message": "secret text"}}
        post.side_effect = [denied, response([])]
        output = StringIO()
        with redirect_stdout(output):
            for now in (NOW, NOW+1800):
                job.run_room(self, 3, self.direct, now=now)
            with self.session_scope() as s:
                worker.usage_report(s, date(2026, 12, 30))
        self.assertIn("费用未知 1 次", output.getvalue())
        self.assertIn("0.00500000 元", output.getvalue())
        self.assertIn("http_error", output.getvalue())
        self.assertNotIn("secret text", output.getvalue())
        self.assertNotIn("mock-key", output.getvalue())

    @patch.object(deepseek.requests, "post")
    def test_change_while_call_in_flight(self, post):
        def switching(*args, **kwargs):
            with self.session_scope() as s:
                s.get(City, 42).is_active = False
                s.get(City, 43).is_active = True
            return response([TIP])
        post.side_effect = switching
        self.assertEqual(job.run_room(self, 3, self.direct, now=NOW), "superseded")
        self.assertEqual(self.read()["status"], "unavailable")
        with self.session_scope() as s:
            self.assertEqual(s.query(models.Call).one().total_tokens, 7100)

    @patch.object(worker, "BlockingScheduler")
    def test_schedule(self, scheduler):
        with patch.object(worker, "db_manager", self), patch("sys.argv", ["weather_tips"]), \
                patch.object(worker.signal, "signal"):
            self.assertEqual(worker.main(), 0)
        opts = scheduler.return_value.add_job.call_args.kwargs
        self.assertEqual(opts["minute"], "0,30")
        self.assertEqual(opts["max_instances"], 1)
        self.assertTrue(opts["coalesce"])

    def test_rain_and_midnight(self):
        with self.session_scope() as s:
            s.query(WeatherForecast).filter_by(city_id=42, forecast_dt=NOW-3600, dt=FIRST).update(
                dict(pop=0.8, weather_type_id=2))
        job.run_room(self, 3, self.no_key, now=NOW)
        self.assertEqual(self.read()["items"][0]["type"], "rain_expected")
        self.assertNotIn("rain_expected", [i["type"] for i in self.read(FIRST)["items"]])
        midnight = ts("2026-12-31T00:00:00")
        job.run_room(self, 3, self.no_key, forecast_hours=6, now=midnight-600)
        self.assertTrue(self.read(midnight-600)["items"])
        self.assertEqual(self.read(midnight)["items"], [])

    def test_price_boundaries_and_usage(self):
        for hour in (8, 9, 11, 12, 13, 14, 17, 18):
            period, _ = deepseek.pricing(ts(f"2026-12-30T{hour:02d}:00:00"))
            self.assertEqual(period, "peak" if hour in (9, 11, 14, 17) else "off_peak")
        for day in ("2027-01-01", "2027-01-09", "2027-10-01"):
            period, rates = deepseek.pricing(ts(day+"T10:00:00"))
            self.assertEqual(period, "off_peak")
            self.assertEqual(deepseek.meter(USAGE, rates)["estimated_cost_cny"], Decimal("0.0025"))
        self.assertNotIn("estimated_cost_cny", deepseek.meter({}, rates))
        self.assertNotIn("estimated_cost_cny", deepseek.meter(dict(USAGE, prompt_tokens=1), rates))
