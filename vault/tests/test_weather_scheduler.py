"""所有请求均使用模拟响应，不需要密钥、网络或运行中的数据库。"""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/blueprints/smart_clock"))
from weather_api import WeatherAPI
import weather_scheduler
from weather_settings import Settings
sys.path.pop(0)


class WeatherSchedulerTest(unittest.TestCase):
    @patch("weather_api.time.sleep")
    @patch("weather_api.urllib.request.urlopen")
    def test_request_retries_and_redaction(self, request, sleep):
        key = "offline-secret"
        request.side_effect = [URLError(key), HTTPError(key, 503, key, {}, None), BytesIO(b'{"ok":1}')]
        output = StringIO()
        with redirect_stdout(output):
            data = WeatherAPI(key).get_current_weather(1, 2)
        self.assertEqual(data, {"ok": 1})
        self.assertNotIn(key, output.getvalue())
        self.assertEqual(request.call_count, 3)
        self.assertEqual(request.call_args.kwargs["timeout"], 20)
        self.assertEqual(sleep.call_count, 2)

    @patch("weather_api.time.sleep")
    @patch("weather_api.urllib.request.urlopen")
    def test_no_retry_for_invalid_key(self, request, sleep):
        request.side_effect = HTTPError("example", 401, "Unauthorized", {}, None)
        self.assertIsNone(WeatherAPI("invalid").get_forecast(1, 2))
        request.assert_called_once()
        sleep.assert_not_called()

    @patch("weather_scheduler.subprocess.run")
    def test_hard_timeout_and_return_code(self, run):
        run.side_effect = subprocess.TimeoutExpired("getter", 180)
        self.assertEqual(weather_scheduler.run_once(180), 124)
        self.assertEqual(run.call_args.kwargs["timeout"], 180)
        run.side_effect = None
        run.return_value.returncode = 2
        self.assertEqual(weather_scheduler.run_once(180), 2)

    @patch("weather_scheduler.signal.signal", lambda *_: None)
    @patch("weather_scheduler.BlockingScheduler")
    def test_no_parallel_or_catch_up_runs(self, scheduler):
        weather_scheduler.schedule(Settings.from_env({}))
        options = scheduler.return_value.add_job.call_args.kwargs
        self.assertEqual(options["minute"], "*/5")
        self.assertEqual(options["max_instances"], 1)
        self.assertTrue(options["coalesce"])
        self.assertEqual(options["misfire_grace_time"], 60)
        scheduler.return_value.start.assert_called_once()

    def test_invalid_timing(self):
        for key, bad in (("WEATHER_MAX_RETRIES", "-1"), ("WEATHER_JOB_TIMEOUT", "0"),
                         ("WEATHER_FORECAST_INTERVAL_HOURS", "5"), ("WEATHER_HEALTH_MAX_AGE", "300")):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                Settings.from_env({key: bad})


if __name__ == "__main__":
    unittest.main()
