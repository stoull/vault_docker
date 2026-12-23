"""离线回归测试。只调用 compose config，不连接 Docker daemon 或读取真实环境文件。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ComposeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.env_file = self.base / ".env"
        self.env = {k: os.environ[k] for k in ("HOME", "PATH", "DOCKER_CONFIG") if k in os.environ}
        self.run_cli("local", "init")
        config = self.base / "config"
        config.mkdir()
        for file in ("acl.conf", "mosquitto.conf"):
            (config / file).write_bytes((ROOT / "mosquitto/config" / file).read_bytes())
        self.update(MOSQUITTO_CONFIG_PATH=config, MOSQUITTO_CERTS_PATH=self.base / "mqtt-certs",
                    NGINX_CERTS_PATH=self.base / "nginx-certs", MARIADB_DATA_PATH=self.base / "db",
                    SHARED_DATA_PATH=self.base / "shared", NGINX_HOST="example.org")

    def update(self, **values):
        lines = self.env_file.read_text().splitlines()
        for index, line in enumerate(lines):
            key = line.partition("=")[0]
            if key in values:
                lines[index] = f"{key}={values[key]}"
        self.env_file.write_text("\n".join(lines) + "\n")

    def run_cli(self, *args, success=True):
        result = subprocess.run([sys.executable, str(ROOT / "deploy.py"), "--env-file",
                                 str(self.env_file), *args], env=self.env, cwd=self.base,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result

    def model(self, mode):
        return json.loads(self.run_cli(mode, "compose", "config", "--format", "json").stdout)["services"]

    def test_init_and_errors(self):
        before = self.env_file.read_bytes()
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)
        self.run_cli("production", "init", success=False)
        self.assertEqual(before, self.env_file.read_bytes())
        self.update(DB_PASSWORD="")
        self.assertIn("DB_PASSWORD", self.run_cli("local", "check", success=False).stderr)
        self.env_file.unlink()
        self.assertIn("init", self.run_cli("local", "up", success=False).stderr)

    def test_modes_and_dependencies(self):
        self.update(DB_PORT=23306, MQTT_PORT=31883, NGINX_PORT=18080)
        local = self.model("local")
        prod = self.model("production")
        self.assertEqual({k for k, s in local.items() if "build" in s}, {"app", "nginx", "mqtt_client"})
        self.assertFalse(any("build" in s for s in prod.values()))
        for services in (local, prod):
            for name in ("app", "nginx", "mqtt_client", "mosquitto", "mariadb"):
                self.assertTrue(services[name]["healthcheck"]["test"])
            client = services["mqtt_client"]
            self.assertEqual(client["environment"]["DB_PORT"], "3306")
            self.assertEqual(client["environment"]["MQTT_PORT"], "1883")
            self.assertEqual(client["environment"]["DB_DATABASE"], services["app"]["environment"]["DB_DATABASE_HOME_CLIMATE"])
            self.assertEqual(client["depends_on"]["mosquitto"]["condition"], "service_healthy")
            self.assertEqual(services["db-init"]["depends_on"]["mariadb"]["condition"], "service_healthy")
            for name in ("app", "mqtt_client"):
                for init in ("db-init", "storage-init"):
                    self.assertEqual(services[name]["depends_on"][init]["condition"], "service_completed_successfully")
                self.assertEqual(services["nginx"]["depends_on"][name]["condition"], "service_healthy")
                self.assertFalse({"DB_ROOT_PASSWORD", "MARIADB_ROOT_PASSWORD"} & services[name]["environment"].keys())
            self.assertEqual(services["nginx"]["environment"]["NGINX_PORT"], "80")
            self.assertTrue(next(v["read_only"] for v in services["nginx"]["volumes"] if v["target"].endswith("/shared_data")))
        self.assertTrue(all(p["host_ip"] == "127.0.0.1" for s in local.values() for p in s.get("ports", [])))
        self.assertEqual(len(prod["nginx"]["ports"]), 6)
        self.assertEqual(prod["app"]["environment"]["CONFIG_CLASS"], "config.ProductionConfig")
        self.assertEqual(prod["mosquitto"]["environment"]["MOSQUITTO_REQUIRE_TLS"], "true")

    def test_preflight(self):
        self.run_cli("local", "check")
        result = self.run_cli("production", "check", success=False)
        self.assertIn("server.pem", result.stderr)
        self.assertIn("ca.crt", result.stderr)
        (self.base / "mqtt-certs").mkdir()
        (self.base / "mqtt-certs/server.key").write_text("not a key")
        self.assertIn("server.crt", self.run_cli("local", "check", success=False).stderr)
        self.update(DB_PORT=9090)
        self.assertIn("重复发布", self.run_cli("local", "check", success=False).stderr)

    def test_weather_profile_and_preflight(self):
        self.assertNotIn("weather_getter", self.model("local"))
        for mode in ("local", "production"):
            rendered = self.run_cli(mode, "compose", "--profile", "weather", "config", "--format", "json")
            services = json.loads(rendered.stdout)["services"]
            weather = services["weather_getter"]
            self.assertEqual(weather["image"], services["app"]["image"])
            self.assertNotIn("build", weather)
            self.assertFalse(weather.get("ports"))
            self.assertEqual(weather["environment"]["DB_PORT"], "3306")
            self.assertNotIn("MARIADB_ROOT_PASSWORD", weather["environment"])
            self.assertNotIn("WEATHER_API_KEY", services["app"]["environment"])
            self.assertEqual(weather["depends_on"]["db-init"]["condition"], "service_completed_successfully")
            self.assertEqual(weather["depends_on"]["mariadb"]["condition"], "service_healthy")
            self.assertEqual(len(weather["depends_on"]), 2)
            self.assertIn("--health", weather["healthcheck"]["test"])
            self.assertTrue(weather["volumes"][0]["read_only"])
            self.assertFalse(weather["volumes"][0]["bind"]["create_host_path"])

        self.update(WEATHER_ENABLED="true", WEATHER_CONFIG_DIR=self.base / "weather")
        self.assertIn("WEATHER_API_KEY", self.run_cli("local", "check", success=False).stderr)
        self.update(WEATHER_API_KEY="offline-test-key")
        self.assertIn("locations.json", self.run_cli("local", "check", success=False).stderr)
        (self.base / "weather").mkdir()
        path = self.base / "weather/locations.json"
        path.write_text('{"ACTIVE_LOCATION":"test","CITIES":{}}')
        self.assertIn("ACTIVE_LOCATION", self.run_cli("local", "check", success=False).stderr)
        path.write_bytes((ROOT / "weather/locations.example.json").read_bytes())
        result = self.run_cli("local", "check")
        self.assertNotIn("offline-test-key", result.stdout + result.stderr)
        self.assertIn("APP_IMAGE", self.run_cli("production", "weather-once", success=False).stderr)
        self.update(WEATHER_INTERVAL_MINUTES=7)
        self.assertIn("WEATHER_INTERVAL_MINUTES", self.run_cli("local", "check", success=False).stderr)


if __name__ == "__main__":
    unittest.main()
