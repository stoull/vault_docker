#!/usr/bin/env python3
"""Vault Compose 入口。交给 Compose 解析环境文件，不 source 密码或输出完整配置。"""
import argparse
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


def init_file(path, production):
    template = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in ("SECRET_KEY", "DB_ROOT_PASSWORD", "DB_PASSWORD", "MOSQUITTO_PASSWORD"):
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
    if production:
        print("请填写 NGINX_HOST，准备 Nginx 和 Mosquitto 证书后执行 production check。")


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
            host = port.get("host_ip", "0.0.0.0")
            for other_host, other_service in published.get(number, []):
                if host == other_host or "0.0.0.0" in (host, other_host):
                    errors.append(f"{name} 与 {other_service} 重复发布宿主机端口 {number}")
            published.setdefault(number, []).append((host, name))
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
            warn("新库将创建账号和三个数据库。Vault、图片和天气等业务表请在启动成功后执行 init-tables 或导入备份。")
    except PermissionError:
        warn("宿主机用户无权查看 MariaDB 数据目录，请确认镜像与原数据库版本兼容。")
    for legacy in ("nginx/.env", "mqtt_client/.env"):
        if (ROOT / legacy).is_file():
            warn(f"不再加载 {legacy}，有自定义配置时请迁移到本次使用的根目录环境文件。")

    app = services["app"]["environment"]
    db = services["db-init"]["environment"]
    broker = services["mosquitto"]["environment"]
    client = services["mqtt_client"]["environment"]
    nginx = services["nginx"]["environment"]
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
        if services["app"]["image"].startswith("stoull/vault-app:0.3"):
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
    parser.add_argument("action", choices=["init", "check", "up", "init-tables", "ps", "logs", "down", "compose"])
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
    check(model["services"], production)
    if args.action == "up":
        if production:
            run("pull")
        try:
            options = ["--no-build", "--pull", "never"] if production else ["--build"]
            run("up", "-d", "--wait", "--wait-timeout", "240", *options)
        except subprocess.CalledProcessError:
            print(f"启动未完成，请运行 ./deploy.py {args.mode} logs 检查失败的服务。"
                  "storage-init 失败时，请检查图片目录 UID 1000 和日志卷 UID 1100 的写入权限。"
                  "db-init 失败时，请核对已有数据库密码与授权。", file=sys.stderr)
            raise
        finally:
            run("ps", "-a")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except OSError as error:
        sys.exit(f"无法访问文件或执行命令，请检查 Docker、路径和权限：{error}")
