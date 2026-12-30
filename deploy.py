#!/usr/bin/env python3
"""Vault Compose 入口。交给 Compose 解析环境文件，不 source 密码或输出完整配置。"""
import argparse
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
DEFAULT_ENV = {"local": ".env", "production": ".env.production.local"}
WEATHER_SCRIPT = "app/blueprints/smart_clock/weather_scheduler.py"
LEGACY_APP_IMAGE = "stoull/vault-app:0.3"


def init_file(path, production):
    template = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in ("SECRET_KEY", "IMAGE_SERVICE_AUTH_CODE", "DB_ROOT_PASSWORD", "DB_PASSWORD", "MOSQUITTO_PASSWORD"):
        template = template.replace(f"\n{key}=\n", f"\n{key}={secrets.token_hex(32)}\n")
    if production:
        template = template.replace("NGINX_HOST=localhost", "NGINX_HOST=")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        sys.exit(f"{path} 已存在，未覆盖。请对照 .env.example 补齐配置。")
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(template)
    print(f"已生成 {path}。已有数据库或 passwd 时请改用原密码，随机密码仅适用于新实例。")
    print("已生成独立的 IMAGE_SERVICE_AUTH_CODE，请通过安全渠道同步给图片分类客户端。")
    if production:
        print("请填写 NGINX_HOST，准备 Nginx 和 Mosquitto 证书后执行 production check。")
    print("天气采集默认关闭。启用前请先停旧 cron，配置 WEATHER_API_KEY 和 weather/locations.json。")


def check_weather(service, production, once=False):
    env = service["environment"]
    enabled = env["WEATHER_ENABLED"].strip().lower()
    if enabled not in ("true", "false"):
        raise ValueError("WEATHER_ENABLED 应为 true 或 false")
    if enabled == "false" and not once:
        print("天气定时采集已关闭。启用前请停旧 cron，并配置 WEATHER_ENABLED、WEATHER_API_KEY 和 locations.json。")
        return False

    # 与容器共用不依赖第三方包的校验逻辑，密钥不进入命令行。
    sys.path.insert(0, str(ROOT / "vault/app/blueprints/smart_clock"))
    try:
        from weather_settings import Settings, api_keys, read_locations
    except ImportError as error:
        raise ValueError("请同步 vault/app/blueprints/smart_clock/weather_settings.py 到部署目录") from error
    finally:
        sys.path.pop(0)
    config = next(m for m in service["volumes"] if m["target"] == "/etc/vault-weather")
    Settings.from_env(env)
    api_keys(env)
    read_locations(Path(config["source"]) / "locations.json")
    if production and service["image"].split("@")[0] == LEGACY_APP_IMAGE:
        raise ValueError("请将 VAULT_APP_TAG 更新为已发布且含天气调度器的版本，并检查旧 APP_IMAGE 覆盖值。0.3 不支持")
    print("天气配置预检通过。请确认已停用宿主机天气 cron。", flush=True)
    return True


def bindings_overlap(host, other):
    # 省略 host_ip 表示 Docker 默认的双栈发布。显式通配地址只覆盖同一地址族。
    if not host or not other:
        return True
    left, right = ip_address(host), ip_address(other)
    return left.version == right.version and (left == right or left.is_unspecified or right.is_unspecified)


def check(services, production):
    errors = []

    def warn(message):
        print(f"提示：{message}", file=sys.stderr)

    def required(path):
        if not path.is_file() or not path.stat().st_size or not os.access(path, os.R_OK):
            errors.append(f"请提供可读、非空文件 {path}")
            return False
        return True

    def tls_pair(cert, key):
        if all([required(cert), required(key)]):
            try:
                ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(str(cert), str(key), password="")
            except (ValueError, OSError):
                errors.append(f"请检查 PEM 证书和未加密私钥是否匹配：{cert}、{key}")

    # 按渲染后的实际映射检查，同一容器内部端口不会与宿主机端口冲突。
    published = {}
    mounts = {}
    for name, service in services.items():
        for port in service.get("ports", []):
            number = port["published"]
            host = port.get("host_ip")
            bindings = published.setdefault((port.get("protocol", "tcp"), number), [])
            for other_host, other_service in bindings:
                if bindings_overlap(host, other_host):
                    errors.append(f"{name} 与 {other_service} 重复发布宿主机端口 {number}")
            bindings.append((host, name))
        for mount in service.get("volumes", []):
            if mount["type"] != "bind":
                continue
            path = Path(mount["source"])
            target = mount["target"]
            mounts[target] = path
            if target.endswith((".sh", ".py", ".conf")):
                if required(path) and "/docker-entrypoint.d/" in target and not os.access(path, os.X_OK):
                    errors.append(f"请执行 chmod +x {path}")
            elif path.exists() and not path.is_dir():
                errors.append(f"{name} 需要目录，实际为文件：{path}")
    for rel in ("mariadb/config/my.cnf", "mariadb/config/50-server.cnf", "nginx/www/index.html",
                "nginx/snippets/cors_headers.conf", "nginx/render.sh", "nginx/nginx.conf"):
        required(ROOT / rel)
    for site in ("default", "vault", "vault.image", "smart_clock", "smart_clock_swift_backup"):
        required(ROOT / "nginx/templates" / f"{site}.conf.template")
    mode = "production" if production else "local"
    for part in ("cors.conf", "security.conf", "proxy-cors.conf", "transport.conf.template"):
        required(ROOT / "nginx/environments" / mode / part)
    if production:
        required(ROOT / "nginx/environments/production/ssl.conf.template")
    else:
        for service in ("app", "mqtt_client", "nginx"):
            required(Path(services[service]["build"]["context"]) / "Dockerfile")
    if not any((ROOT / "nginx/www/dist/smart_clock" / f).is_file() for f in ("index.html", "index.htm")):
        warn("缺少 nginx/www/dist/smart_clock/index.html，8010 首页将显示 404，API 仍可用。")

    data = mounts["/var/lib/mysql"]
    try:
        version_file = data / "mariadb_upgrade_info"
        if version_file.is_file():
            old = re.match(r"\d+\.\d+\.\d+", version_file.read_text())
            new = re.search(r":(\d+\.\d+\.\d+)", services["mariadb"]["image"])
            if old and new and old[0] != new[1]:
                warn(f"已有数据版本 {old[0]}，目标版本 {new[1]}。请先备份并确认版本兼容性。")
        elif not (data / "mysql").is_dir():
            warn("新库将创建账号和三个数据库。启用天气采集会自动补齐天气表，其他业务表请执行 init-tables 或导入备份。")
    except PermissionError:
        warn("宿主机用户无权查看 MariaDB 数据目录，请确认镜像与原数据库版本兼容。")
    for legacy in (".env.development", ".env.production", "nginx/.env", "vault/.env.development", "vault/.env.local_dev"):
        if (ROOT / legacy).is_file():
            warn(f"主 Compose 不自动加载 {legacy}，请核对本次使用的环境文件。")

    app = services["app"]["environment"]
    db = services["db-init"]["environment"]
    broker = services["mosquitto"]["environment"]
    client = services["mqtt_client"]["environment"]
    nginx = services["nginx"]["environment"]
    if not app.get("IMAGE_SERVICE_AUTH_CODE", "").strip():
        message = "请在环境文件中设置独立的 IMAGE_SERVICE_AUTH_CODE，并同步更新图片分类客户端。"
        if production:
            errors.append(message)
        else:
            warn(message + "未配置时，受保护的图片分类接口将拒绝请求。")
    if production and services["app"]["image"].split("@")[0] == LEGACY_APP_IMAGE:
        warn("Vault 0.3 不读取 IMAGE_SERVICE_AUTH_CODE。请发布并切换到支持运行时授权码的新镜像。")
    for key, value in {**db, **broker, "SECRET_KEY": app["SECRET_KEY"],
                       "MQTT_PASSWORD": client["MQTT_PASSWORD"]}.items():
        if key.endswith(("PASSWORD", "SECRET_KEY")) and (
                not value.strip() or value.lower() in {"change_me", "changeme", "your_password",
                                                       "dev-insecure-key", "xxxxxxx"}):
            errors.append(f"请替换 {key} 的示例值")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", db["DB_USER"]) or db["DB_USER"].lower() == "root":
        errors.append("请使用普通 DB_USER，限英文、数字、下划线和短横线")
    for key in ("DB_DATABASE", "DB_DATABASE_HOME_CLIMATE", "DB_DATABASE_IMAGE"):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", db[key]) or db[key].lower() in {
                "mysql", "sys", "information_schema", "performance_schema"}:
            errors.append(f"请检查 {key}，应为普通数据库名")
    if production and ("@" in db["DB_PASSWORD"] or re.search(r"%[A-Fa-f0-9]{2}", db["DB_PASSWORD"])):
        if services["app"]["image"].split("@")[0] == LEGACY_APP_IMAGE:
            errors.append("Vault 0.3 直接拼接数据库 URL，密码含 @ 或百分号转义。请使用支持 URL 编码的新版镜像。")
    if not client["MQTT_KEEP_ALIVE"].isdigit() or not 1 <= int(client["MQTT_KEEP_ALIVE"]) <= 65535:
        errors.append("MQTT_KEEP_ALIVE 应为 1 到 65535 的整数")
    if not client["MQTT_USERNAME"].strip() or ":" in client["MQTT_USERNAME"]:
        errors.append("MQTT 用户名不能为空或包含冒号")
    if not any(topic.strip() for topic in client["MQTT_TOPICS"].split(",")):
        errors.append("请填写 MQTT_TOPICS 或 MQTT_TOPIC")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", nginx["NGINX_HOST"]):
        errors.append("NGINX_HOST 只能填写主机名，不含协议、端口或路径")
    if production:
        mqtt_port = next(p for p in services["mosquitto"]["ports"] if p["target"] == 1883)
        mqtt_ip = mqtt_port.get("host_ip")
        print(f"MQTT_PRODUCTION_BIND_IP → {mqtt_ip}，TCP 端口 {mqtt_port['published']}")
        if not mqtt_ip or not ip_address(mqtt_ip).is_loopback:
            warn("MQTT 1883 使用明文。请在云安全组仅放行设备出口 IP，并检查设备账号 ACL。")
        for service, setting in (("nginx", "NGINX_BIND_IP"), ("mosquitto", "MQTTS_BIND_IP")):
            ports = [p for p in services[service]["ports"] if service == "nginx" or p["target"] in (8883, 9011)]
            address = ports[0].get("host_ip") or "Docker 默认双栈（请确认 IPv6 防火墙和端口映射）"
            print(f"{setting} → {address}，TCP 端口 {', '.join(p['published'] for p in ports)}")
        if nginx["NGINX_HOST"] in ("localhost", "127.0.0.1"):
            errors.append("请设置生产域名 NGINX_HOST")
        certs = mounts["/etc/nginx/certs"]
        cert, key = (Path(nginx[k]) for k in ("SSL_CERT_PATH", "SSL_KEY_PATH"))
        if cert.parent != Path("/etc/nginx/certs") or key.parent != cert.parent:
            errors.append("SSL_CERT_FILE 和 SSL_KEY_FILE 只填写文件名")
        else:
            tls_pair(certs / cert.name, certs / key.name)
    config = mounts["/mosquitto/config"]
    required(config / "mosquitto.conf")
    acl = config / "acl.conf"
    if required(acl):
        users = re.findall(r"^\s*user\s+(\S+)", acl.read_text(), re.M)
        if client["MQTT_USERNAME"] not in users:
            warn("请确认 acl.conf 允许客户端读取 MQTT_TOPICS，否则可能连接成功但收不到消息。")
    passwd = config / "passwd"
    if passwd.is_symlink() or (passwd.is_dir() and any(passwd.iterdir())):
        errors.append(f"请检查 {passwd}，不能是符号链接或非空目录")
    if passwd.is_file() and passwd.stat().st_size:
        warn("保留已有 Mosquitto passwd。若认证失败，请核对实际密码，修改环境文件不会重置账号。")
    elif client["MQTT_USERNAME"] != broker["MOSQUITTO_USERNAME"]:
        errors.append("首次启动只创建 MOSQUITTO_USERNAME，请先配置独立客户端账号或移除 MQTT_USERNAME。")
    if client["MQTT_USERNAME"] == broker["MOSQUITTO_USERNAME"] and client["MQTT_PASSWORD"] != broker["MOSQUITTO_PASSWORD"]:
        errors.append("同一 MQTT 账号的密码不一致，请核对 MQTT_PASSWORD 或移除覆盖值。")
    certs = mounts["/run/broker-certs"]
    if production or any((certs / f).exists() for f in ("ca.crt", "server.crt", "server.key")):
        required(certs / "ca.crt")
        tls_pair(certs / "server.crt", certs / "server.key")
    else:
        warn("本地未提供 MQTT 证书，仅启用 1883、9010 两个内部监听端口。")
    if errors:
        sys.exit("\n".join(f"错误：{message}" for message in errors))
    print("Compose、环境变量和挂载源预检通过。容器内权限和实际连接将在启动时检查。", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, help="替换当前模式的环境文件")
    parser.add_argument("mode", choices=DEFAULT_ENV)
    parser.add_argument("action", choices=["init", "images", "check", "up", "init-tables", "weather-once",
                                           "ps", "logs", "down", "compose"])
    parser.add_argument("args", nargs=argparse.REMAINDER, help="logs 或 compose 的额外参数")
    args = parser.parse_args()
    if args.args and args.action not in ("logs", "compose"):
        parser.error("只有 logs 和 compose 支持附加参数，--env-file 请放在模式前")
    production = args.mode == "production"
    path = args.env_file.resolve() if args.env_file else ROOT / DEFAULT_ENV[args.mode]
    if args.action == "init":
        return init_file(path, production)
    if not path.is_file():
        sys.exit(f"缺少 {path}，请先使用 {args.mode} init 或按 .env.example 配置该文件。")
    override = "production" if production else "override"
    compose = ["docker", "compose", "--env-file", str(path), "-f", "docker-compose.yml",
               "-f", f"docker-compose.{override}.yml"]

    def run(*command, capture=False):
        return subprocess.run(compose + list(command), cwd=ROOT, check=True, text=True,
                              stdout=subprocess.PIPE if capture else None)

    if args.action == "compose":
        return run(*args.args)
    # 管理命令也应看到已停用或独立启动的采集容器。
    compose.extend(["--profile", "weather", "--profile", "weather-tips"])
    if args.action == "init-tables":
        script = (ROOT / "deploy/init-tables.py").read_text(encoding="utf-8")
        return subprocess.run(compose + ["exec", "-T", "app", "python", "-"],
                              cwd=ROOT, input=script, text=True, check=True)
    if args.action == "logs":
        return run("logs", "--tail", "100", *args.args)
    if args.action == "ps":
        return run("ps", "-a")
    if args.action == "down":
        return run("down")
    if path.stat().st_mode & 0o077:
        print(f"提示：建议 chmod 600 {path}，避免其他用户读取密码。", file=sys.stderr)
    model = json.loads(run("config", "--format", "json", capture=True).stdout)
    print(f"模式 {args.mode}，项目 {model['name']}，环境文件 {path}", flush=True)
    if args.action == "images":
        for name, service in sorted(model["services"].items()):
            note = "（可选）" if name in ("weather_getter", "weather_tips") else ""
            print(f"{name:16} {service['image']}{note}")
        return
    core = model["services"]
    weather = core.pop("weather_getter")
    tips = core.pop("weather_tips")
    rooms = tips["environment"]["WEATHER_TIPS_LOCATION_IDS"].strip()
    if args.action != "weather-once":
        if rooms and not re.fullmatch(r"[1-9][0-9]{0,17}(?:\s*,\s*[1-9][0-9]{0,17})*", rooms):
            sys.exit("WEATHER_TIPS_LOCATION_IDS 应为逗号分隔的室内位置正整数 ID")
        if rooms and tips["environment"]["WEATHER_TIPS_AI_PROVIDER"].strip().lower() not in ("deepseek", "newapi"):
            sys.exit("WEATHER_TIPS_AI_PROVIDER 只支持 deepseek 和 newapi")
        if rooms and production and tips["image"].split("@")[0] == LEGACY_APP_IMAGE:
            sys.exit("天气提示需要包含 weather_tips 的新 Vault 镜像，请检查 VAULT_APP_TAG 与 APP_IMAGE。")
        check(core, production)
    try:
        enabled = check_weather(weather, production, once=args.action == "weather-once")
    except ValueError as error:
        if args.action != "up":
            sys.exit(f"天气配置错误：{error}")
        print(f"提示：跳过天气采集，其他服务继续启动。{error}", file=sys.stderr)
        enabled = False

    single = ["run", "--rm", "-T", "--no-deps", "--pull", "never",
              "weather_getter", "python", "-u", WEATHER_SCRIPT]
    if args.action == "weather-once":
        return run(*single, "--once")
    if args.action == "up":
        if production:
            run("pull", *core)
        try:
            options = ["--no-build", "--pull", "never"] if production else ["--build"]
            run("up", "-d", "--wait", "--wait-timeout", "240", *options, *core)
        except subprocess.CalledProcessError:
            print(f"启动未完成，请运行 ./deploy.py {args.mode} logs 检查失败的服务。"
                  "storage-init 失败时，请检查图片目录 UID 1000 和日志卷 UID 1100 的写入权限。"
                  "db-init 失败时，请核对已有数据库密码与授权。", file=sys.stderr)
            raise
        else:
            # 天气接口不可用时，核心服务仍可完成部署。复用刚构建或拉取的 app 镜像。
            if enabled:
                try:
                    run(*single, "--check")
                    run("up", "-d", "--no-build", "--pull", "never", "--no-deps", "weather_getter")
                except subprocess.CalledProcessError:
                    print("提示：天气服务未能启动，请核对 APP_IMAGE、地点文件的容器读权限和日志。", file=sys.stderr)
                    enabled = False
            if not enabled:
                run("stop", "weather_getter")
            if rooms:
                run("up", "-d", "--no-build", "--pull", "never", "--no-deps", "weather_tips")
            else:
                run("stop", "weather_tips")
        finally:
            run("ps", "-a")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except OSError as error:
        sys.exit(f"无法访问文件或执行命令，请检查 Docker、路径和权限：{error}")
