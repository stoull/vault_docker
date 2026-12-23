"""用本地内存库验证定时采集逻辑，不依赖天气密钥或 home_db。"""
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/blueprints/smart_clock"))
from weather_data_getter import collect
from weather_models import Base, City, WeatherForecast, WeatherRealtime, SunriseSunset
from weather_scheduler import health
from weather_settings import Settings
sys.path.pop(0)


class WeatherLocationsTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, autoflush=False)
        self.session_scope = self.sessions.begin
        self.cities = {
            "home": dict(name="家", lat=22.1, lon=114),
            "work": dict(name="公司", lat=22.2, lon=114),
        }
        self.api = Mock()
        self.weather = dict(
            id=123, name="深圳", dt=int(time.time()), timezone=28800,
            main=dict(temp=20, feels_like=20, temp_min=19, temp_max=21,
                      pressure=1000, humidity=60, sea_level=1010, grnd_level=1000, temp_kf=0),
            sys=dict(country="CN", sunrise=1, sunset=2, pod="d"),
            wind=dict(speed=1, deg=90), clouds=dict(all=10),
            visibility=10000, base="stations", cod=200, dt_txt="12:00", pop=0,
        )
        self.api.get_current_weather.return_value = self.weather
        self.api.get_forecast.return_value = dict(city=dict(id=123), list=[self.weather])

    def fetch(self, key):
        return collect(self, self.cities, key, self.api, self.api)

    def active(self):
        with self.sessions() as session:
            return session.query(City).filter_by(is_active=True).one().location_key

    def test_same_provider_id_and_switch_back(self):
        self.assertEqual(self.fetch("home"), 0)
        self.fetch("home")
        with self.sessions() as session:
            self.assertEqual(session.query(City).count(), 2)
            self.assertEqual(session.query(WeatherRealtime).count(), 1)
        self.fetch("work")
        self.api.get_current_weather.assert_called_with(22.2, 114)
        self.assertEqual(self.active(), "work")
        with self.sessions() as session:
            for model in (WeatherRealtime, WeatherForecast, SunriseSunset):
                self.assertEqual(session.query(model.city_id).distinct().count(), 2)
        self.fetch("home")
        self.assertEqual(self.active(), "home")
        self.assertEqual(self.api.get_forecast.call_count, 3)

    def test_failure_and_retry(self):
        self.fetch("home")
        self.api.get_current_weather.return_value = None
        self.assertEqual(self.fetch("work"), 1)
        self.assertEqual(self.active(), "home")
        self.api.get_current_weather.return_value = self.weather
        self.api.get_forecast.return_value = None
        self.assertEqual(self.fetch("work"), 1)
        self.assertEqual(self.active(), "work")
        self.api.get_forecast.return_value = dict(list=[self.weather])
        self.assertEqual(self.fetch("work"), 0)
        self.assertEqual(self.api.get_forecast.call_count, 3)

    def test_health_uses_active_location_and_committed_realtime(self):
        settings = Settings.from_env({})
        self.api.get_forecast.return_value = None
        self.assertEqual(self.fetch("home"), 1)
        with self.session_scope() as session:
            self.assertEqual(health(session, settings, self.cities, "home"), 0)
            self.assertEqual(health(session, settings, self.cities, "work"), 1)
            self.cities["home"]["lat"] += 1
            self.assertEqual(health(session, settings, self.cities, "home"), 1)
            self.cities["home"]["lat"] -= 1
            session.query(WeatherRealtime).one().created_at = datetime.now(timezone.utc) - timedelta(minutes=16)
        with self.sessions() as session:
            self.assertEqual(health(session, settings, self.cities, "home"), 1)

    def test_duplicate_run_with_old_provider_timestamp(self):
        self.weather["dt"] -= 600
        self.fetch("home")
        self.fetch("home")
        with self.sessions() as session:
            self.assertEqual(session.query(WeatherRealtime).count(), 1)

    def test_coordinates_and_config_removal(self):
        self.fetch("home")
        self.cities["home"].update(name="新名称", lat=23)
        self.fetch("home")
        del self.cities["home"]
        self.fetch("work")
        with self.sessions() as session:
            old = session.query(City).filter_by(location_key="home").one()
            self.assertEqual((old.name, old.latitude), ("新名称", 23))
            self.assertEqual(session.query(WeatherRealtime).filter_by(city_id=old.id).count(), 2)
        self.assertEqual(self.api.get_forecast.call_count, 3)

    def test_invalid_config(self):
        self.fetch("home")
        with self.assertRaises(ValueError):
            self.fetch("unknown")
        self.cities["work"]["lat"] = 91
        with self.assertRaises(ValueError):
            self.fetch("work")
        self.assertEqual(self.active(), "home")

    def test_database_failure_rolls_back_activation(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        self.fetch("home")
        with self.session_scope() as session:
            session.execute(text("""
                CREATE TRIGGER fail_insert BEFORE INSERT ON weather_realtime
                BEGIN SELECT RAISE(ABORT, 'insert failed'); END
            """))
        with self.assertRaises(IntegrityError):
            self.fetch("work")
        self.assertEqual(self.active(), "home")
        with self.sessions() as session:
            self.assertEqual(session.query(SunriseSunset).count(), 1)

    def test_legacy_city_is_preserved(self):
        with self.session_scope() as session:
            session.add(City(id=123, name="原地点", owm_city_id=123, is_active=True))
        self.fetch("home")
        with self.sessions() as session:
            self.assertFalse(session.get(City, 123).is_active)
            self.assertNotEqual(session.query(WeatherRealtime).one().city_id, 123)
