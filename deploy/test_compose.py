"""离线回归测试。只调用 compose config，不连接 Docker daemon 或读取真实环境文件。"""
import json
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="vault release ")
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.log = self.base / "buildx.log"
        # 只允许真实的 Compose 配置解析。所有 Buildx 调用都在临时目录记录。
        docker = self.base / "docker"
        docker.write_text("""#!/bin/sh
case "$*" in
    "compose --env-file "*"-f docker-compose.images.yml config --format json") exec "$REAL_DOCKER" "$@" ;;
esac
[ "$1" = buildx ] || exit 1
echo "$@" >> "$HOME/buildx.log"
if [ -n "$FAIL_SERVICE" ]; then
    case "$*" in *"--push "*/"$FAIL_SERVICE") exit 23 ;; esac
fi
exit 0
""")
        docker.chmod(0o755)
        self.env = dict(HOME=str(self.base), REAL_DOCKER=shutil.which("docker"),
                        PATH=f"{self.base}{os.pathsep}{os.environ['PATH']}",
                        DOCKER_CONFIG=os.getenv("DOCKER_CONFIG", str(Path.home() / ".docker")))

    def release(self, *args, status=0):
        result = subprocess.run([str(ROOT / "release.sh"), *args], env=self.env,
                                cwd=self.base, capture_output=True, text=True)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout

    def test_preview_isolated_from_deployment(self):
        self.env.update(DEPLOY_ENV_FILE="missing.env", APP_IMAGE="wrong/app:v1",
                        MQTT_CLIENT_IMAGE="wrong/client:v1", VAULT_NGINX_REPOSITORY="wrong/nginx",
                        VAULT_PYTHON_IMAGE="wrong/python:v1")
        for args in ((), ("--dry-run",)):
            output = self.release("v1.0-rc.1", *args)
            for repo in ("vault-app", "mqtt_client", "vault-nginx"):
                self.assertIn(f"多架构发布目标 stoull/{repo}:v1.0-rc.1", output)
            self.assertNotIn("wrong/", output)
            self.assertFalse(self.log.exists())

    def test_reject_invalid_arguments(self):
        for args in ((), ("--push",), ("",), ("bad:tag", "--push"), ("x" * 123,),
                     ("0.4", "--pu"), ("0.4", "--push", "--dry-run")):
            with self.subTest(args=args):
                self.release(*args, status=2)
        self.assertFalse(self.log.exists())

    def test_push_and_stop_on_failure(self):
        self.release("0.4", "--push")
        pushes = [line for line in self.log.read_text().splitlines() if "--push" in line]
        self.assertEqual(len(pushes), 3)
        for command, repo in zip(pushes, ("vault-app", "mqtt_client", "vault-nginx")):
            self.assertIn(f"-t stoull/{repo}:0.4 ", command)
            self.assertIn("--platform linux/amd64,linux/arm64", command)
        self.assertIn("-t stoull/mqtt_client:latest ", pushes[1])
        self.log.write_text("")
        self.env["FAIL_SERVICE"] = "mqtt_client"
        self.release("0.4", "--push", status=23)
        self.assertNotIn("vault-nginx", self.log.read_text())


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

    def preview(self, folder, *args, success=True):
        result = subprocess.run([str(ROOT / folder / "build-multiarch.sh"), "--env-file",
                                 str(self.env_file), "--dry-run", *args], env=self.env,
                                cwd=self.base, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout

    def test_release_and_deployment_share_images(self):
        self.update(VAULT_APP_REPOSITORY="registry.example.org:5001/team/web", VAULT_APP_TAG="v2",
                    MQTT_CLIENT_REPOSITORY="test/client", MQTT_CLIENT_TAG="v3",
                    VAULT_NGINX_REPOSITORY="test/gateway", VAULT_NGINX_TAG="v4",
                    NGINX_BASE_IMAGE="nginx:custom", MOSQUITTO_IMAGE="test/broker:4",
                    VAULT_PYTHON_IMAGE="test/python:3", MQTT_SWIFT_IMAGE="test/swift:6",
                    MQTT_RUNTIME_IMAGE="test/debian:12")
        prod = self.model("production")
        for service, folder, expected in [("app", "vault", "registry.example.org:5001/team/web:v2"),
                                           ("mqtt_client", "mqtt_client", "test/client:v3")]:
            self.assertEqual(prod[service]["image"], expected)
            self.assertIn(expected, self.preview(folder))
        self.assertEqual(prod["nginx"]["image"], "nginx:custom")
        self.assertIn("test/gateway:v4", self.preview("nginx"))
        self.assertNotIn("发布目标 nginx:custom", self.preview("nginx"))
        self.assertIn("NGINX_BASE_IMAGE=nginx:custom", self.preview("nginx"))
        self.assertIn("VAULT_PYTHON_IMAGE=test/python:3", self.preview("vault"))
        self.assertIn("MQTT_SWIFT_IMAGE=test/swift:6", self.preview("mqtt_client"))
        report = self.run_cli("production", "images").stdout
        self.assertIn("registry.example.org:5001/team/web:v2", report)
        self.assertNotIn(prod["app"]["environment"]["DB_PASSWORD"], report)
        local = self.model("local")
        self.assertEqual(local["app"]["build"]["args"]["VAULT_PYTHON_IMAGE"], "test/python:3")
        self.assertEqual(local["mqtt_client"]["build"]["args"]["MQTT_RUNTIME_IMAGE"], "test/debian:12")
        self.assertEqual(local["nginx"]["build"]["args"]["NGINX_BASE_IMAGE"], "nginx:custom")
        self.assertTrue(all(local[k]["image"].endswith(":local") for k in ("app", "nginx", "mqtt_client")))
        self.env["VAULT_APP_TAG"] = "temporary"
        self.assertIn("team/web:temporary", self.preview("vault"))
        self.assertTrue(self.model("production")["app"]["image"].endswith(":temporary"))
        self.assertIn("registry.example.org:5001/team/web:v5", self.preview("vault", "--tag", "v5"))
        self.preview("vault", "--tag", "bad:tag", success=False)
        with self.env_file.open("a") as f:
            f.write("NGINX_IMAGE=${VAULT_NGINX_REPOSITORY}:${VAULT_NGINX_TAG}\n")
        self.assertEqual(self.model("production")["nginx"]["image"], "test/gateway:v4")
        standalone = subprocess.check_output(
            ["docker", "compose", "--env-file", str(self.env_file), "-f", "mosquitto/docker-compose.yml",
             "config", "--images"], env=self.env, cwd=ROOT, text=True)
        self.assertEqual(standalone.strip(), prod["mosquitto"]["image"])

    def test_legacy_images_and_digest(self):
        with self.env_file.open("a") as f:
            f.write("APP_IMAGE=team/old:v1\nMQTT_CLIENT_IMAGE=team/oldmqtt:v2\nNGINX_IMAGE=custom/web:3\n")
        prod = self.model("production")
        self.assertEqual(prod["app"]["image"], "team/old:v1")
        self.assertEqual(prod["mqtt_client"]["image"], "team/oldmqtt:v2")
        self.assertEqual(prod["nginx"]["image"], "custom/web:3")
        self.assertIn("team/old:v1", self.preview("vault"))
        digest = "team/app@sha256:" + "a" * 64
        self.update(APP_IMAGE=digest)
        self.assertEqual(self.model("production")["app"]["image"], digest)
        self.preview("vault", success=False)

    def test_publish_commands_without_pushing(self):
        spec = importlib.util.spec_from_file_location("build_image", ROOT / "deploy/build-image.py")
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        for service, folder, variable in (("app", "vault", "VAULT_PYTHON_IMAGE"),
                                          ("mqtt_client", "mqtt_client", "MQTT_SWIFT_IMAGE"),
                                          ("nginx", "nginx", "NGINX_BASE_IMAGE")):
            with self.subTest(service=service), patch.dict(os.environ, self.env, clear=True):
                config = builder.image_config(self.env_file, service)
                # 实际解析 Compose，只模拟 buildx，避免触碰镜像仓库和本机缓存。
                with patch.object(builder.subprocess, "run") as run, patch.object(Path, "home", return_value=self.base), \
                        patch("builtins.print"):
                    run.return_value.returncode = 0
                    builder.publish(service, config, "test-build", True)
                pushes = [call.args[0] for call in run.call_args_list if "--push" in call.args[0]]
                self.assertEqual(len(pushes), 1)
                command = pushes[0]
                self.assertEqual(command[-1], str(ROOT / folder))
                self.assertIn(config["image"].rsplit(":", 1)[0] + ":test-build", command)
                self.assertIn(f"{variable}={config['build']['args'][variable]}", command)
                self.assertFalse(any("PASSWORD" in arg for arg in command))

    def test_mqtt_standalone_env(self):
        subprocess.run(["bash", "-ec", 'source "$1"; test "$MQTT_ENV_TOPICS" = "home/+/env/+/state,home/+/env/+/metrics"',
                        "bash", str(ROOT / "mqtt_client/load_env.sh")],
                       env=dict(self.env, MQTT_ENV_FILE=str(ROOT / "mqtt_client/.env.example")), check=True)
        path = self.base / "mqtt.env"
        path.write_text("MQTT_PASSWORD='value with $ and # and ='\r\nDB_PASSWORD=ignored\nMQTT_TOPIC=last")
        command = 'set -eu; source "$1"; test "$MQTT_PASSWORD" = \'value with $ and # and =\'; ' \
                  'test "$DB_PASSWORD" = external; test "$MQTT_TOPIC" = last'
        subprocess.run(["bash", "-c", command, "bash", str(ROOT / "mqtt_client/load_env.sh")],
                       env=dict(self.env, MQTT_ENV_FILE=str(path), DB_PASSWORD="external"),
                       cwd=self.base, check=True)

    def test_init_and_errors(self):
        before = self.env_file.read_bytes()
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)
        self.run_cli("production", "init", success=False)
        self.assertEqual(before, self.env_file.read_bytes())
        self.update(DB_PASSWORD="")
        self.assertIn("DB_PASSWORD", self.run_cli("local", "check", success=False).stderr)
        self.env_file.unlink()
        self.assertIn("init", self.run_cli("local", "up", success=False).stderr)

    def test_image_auth_is_runtime_only(self):
        key = "IMAGE_SERVICE_AUTH_CODE"
        local = self.model("local")["app"]["environment"]
        code = local[key]
        self.assertRegex(code, r"^[0-9a-f]{64}$")
        self.assertNotEqual(code, local["SECRET_KEY"])
        for mode in ("local", "production"):
            model = json.loads(self.run_cli(mode, "compose", "--profile", "weather",
                                            "config", "--format", "json").stdout)
            self.assertEqual(model["services"]["app"]["environment"].pop(key), code)
            self.assertNotIn(code, json.dumps(model))
            self.assertNotIn(code, self.run_cli(mode, "images").stdout)
        self.assertNotIn(code, self.preview("vault"))
        self.update(IMAGE_SERVICE_AUTH_CODE="")
        self.assertIn(key, self.run_cli("local", "check").stderr)
        self.assertIn(key, self.run_cli("production", "check", success=False).stderr)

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
        self.assertEqual(prod["app"]["environment"]["CONFIG_CLASS"], "config.ProductionConfig")
        self.assertEqual(prod["mosquitto"]["environment"]["MOSQUITTO_REQUIRE_TLS"], "true")

    def test_production_dual_stack_ingress(self):
        self.update(NGINX_HTTPS_PORT=10443, MQTTS_PORT=18883, MQTTS_WS_PORT=19011)
        model = json.loads(self.run_cli("production", "compose", "--profile", "weather",
                                       "config", "--format", "json").stdout)
        network = model["networks"]["app-network"]
        self.assertEqual(network["driver"], "bridge")
        self.assertFalse(network.get("enable_ipv6", False))
        # 只有公网入口省略 host_ip，保留 Docker 对 IPv4 容器的双栈转发。
        bindings = {name: sorted((p["target"], int(p["published"]), p.get("host_ip")) for p in s["ports"])
                    for name, s in model["services"].items() if s.get("ports")}
        self.assertEqual(bindings, {
            "nginx": [(80, 80, None), (443, 10443, None), (8000, 8000, None), (8010, 8010, None),
                      (8050, 8050, None), (9000, 9000, None)],
            "mosquitto": [(1883, 1883, "0.0.0.0"), (8883, 18883, None),
                          (9010, 9010, "127.0.0.1"), (9011, 19011, None)],
            "app": [(9090, 9090, "127.0.0.1")],
            "mariadb": [(3306, 3306, "127.0.0.1")],
            "mqtt_client": [(8044, 8044, "127.0.0.1")],
        })

    def test_production_explicit_binds(self):
        for nginx, mqtt in (("127.0.0.1", "192.0.2.1"), ("0.0.0.0", ""), ("", "0.0.0.0")):
            with self.subTest(nginx=nginx, mqtt=mqtt):
                self.env.update(NGINX_BIND_IP=nginx, MQTTS_BIND_IP=mqtt)
                model = self.model("production")
                self.assertEqual({p.get("host_ip") for p in model["nginx"]["ports"]}, {nginx or None})
                self.assertEqual({p["target"]: p.get("host_ip") for p in model["mosquitto"]["ports"]},
                                 {1883: "0.0.0.0", 9010: "127.0.0.1", 8883: mqtt or None, 9011: mqtt or None})

    def test_mqtt_upgrade_with_old_environment(self):
        previous = ["test/updates", "sensor/dht22/+/data", "note/+/home"]
        self.update(MQTT_TOPICS=",".join(previous), MQTT_BIND_IP="127.0.0.1")
        # 已部署的环境文件不包含新增变量。
        self.env_file.write_text("\n".join(line for line in self.env_file.read_text().splitlines()
                                          if not line.startswith(("MQTT_PRODUCTION_BIND_IP=", "MQTT_WS_BIND_IP=",
                                                                  "MQTT_ENV_TOPICS="))) + "\n")
        for mode in ("local", "production"):
            model = self.model(mode)
            ports = {p["target"]: p.get("host_ip") for p in model["mosquitto"]["ports"]}
            self.assertEqual(ports[1883], "0.0.0.0" if mode == "production" else "127.0.0.1")
            self.assertEqual(ports[9010], "127.0.0.1")
            self.assertEqual(model["mqtt_client"]["environment"]["MQTT_TOPICS"].split(","),
                             previous + ["home/+/env/+/state", "home/+/env/+/metrics"])
        self.assertIn("云安全组", self.run_cli("production", "check", success=False).stderr)
        self.env.update(MQTT_PRODUCTION_BIND_IP="127.0.0.1")
        ports = {p["target"]: p.get("host_ip") for p in self.model("production")["mosquitto"]["ports"]}
        self.assertEqual(ports[1883], "127.0.0.1")
        self.assertNotIn("云安全组", self.run_cli("production", "check", success=False).stderr)

    def test_production_bind_conflicts(self):
        self.update(MQTTS_PORT=443)
        # 测试环境无证书，预检还会报告缺少证书。这里只检查端口诊断。
        for nginx, mqtt, conflict in (("", "127.0.0.1", True), ("", "[::1]", True),
                                      ("0.0.0.0", "[::1]", False), ("[::]", "[::1]", True),
                                      ("[::]", "127.0.0.1", False), ("0.0.0.0", "127.0.0.1", True)):
            with self.subTest(nginx=nginx, mqtt=mqtt):
                self.env.update(NGINX_BIND_IP=nginx, MQTTS_BIND_IP=mqtt)
                result = self.run_cli("production", "check", success=False)
                self.assertIn("server.pem", result.stderr)
                self.assertEqual("重复发布宿主机端口 443" in result.stderr, conflict)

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

    def test_weather_tips_key_is_only_in_analysis_service(self):
        self.update(DEEPSEEK_API_KEY="mock-only", WEATHER_TIPS_LOCATION_IDS="3,4",
                    WEATHER_TIPS_AI_PROVIDER="newapi", NEWAPI_API_KEY="gateway-only",
                    NEWAPI_MODEL="deepseek-flash", NEWAPI_BASE_URL="https://ai.joinet-energy.com/v1")
        for mode in ("local", "production"):
            services = json.loads(self.run_cli(
                mode, "compose", "--profile", "weather", "--profile", "weather-tips",
                "config", "--format", "json").stdout)["services"]
            tips = services["weather_tips"]
            self.assertEqual(tips["image"], services["app"]["image"])
            self.assertEqual(tips["environment"]["DEEPSEEK_API_KEY"], "mock-only")
            self.assertEqual(tips["environment"]["WEATHER_TIPS_AI_PROVIDER"], "newapi")
            self.assertEqual(tips["environment"]["NEWAPI_API_KEY"], "gateway-only")
            self.assertEqual(tips["environment"]["NEWAPI_MODEL"], "deepseek-flash")
            self.assertEqual(tips["environment"]["NEWAPI_BASE_URL"], "https://ai.joinet-energy.com/v1")
            self.assertFalse(tips.get("ports"))
            self.assertEqual(services["app"]["environment"]["WEATHER_TIPS_LOCATION_IDS"], "3,4")
            for name, service in services.items():
                if name != "weather_tips":
                    self.assertNotIn("DEEPSEEK_API_KEY", service.get("environment", {}))
                    self.assertNotIn("NEWAPI_API_KEY", service.get("environment", {}))
        check = self.run_cli("local", "check")
        self.assertNotIn("mock-only", check.stdout + check.stderr)
        self.assertNotIn("gateway-only", check.stdout + check.stderr)
        self.update(WEATHER_TIPS_AI_PROVIDER="unknown")
        self.assertIn("WEATHER_TIPS_AI_PROVIDER", self.run_cli("local", "check", success=False).stderr)
        self.update(WEATHER_TIPS_LOCATION_IDS="-3")
        self.assertIn("WEATHER_TIPS_LOCATION_IDS", self.run_cli("local", "check", success=False).stderr)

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
