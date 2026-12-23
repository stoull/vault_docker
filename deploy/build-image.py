#!/usr/bin/env python3
"""预览或发布项目镜像。只使用 Compose 解析镜像配置，不执行环境文件。"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ("app", "mqtt_client", "nginx")


def image_config(path, service):
    if not path.is_file():
        sys.exit(f"找不到环境文件 {path}")
    result = subprocess.run(
        ["docker", "compose", "--env-file", str(path), "-f", "docker-compose.images.yml",
         "config", "--format", "json"], cwd=ROOT, text=True, capture_output=True)
    if result.returncode:
        sys.exit(f"无法解析 {path} 中的镜像配置，请检查 Compose 和环境文件格式")
    return json.loads(result.stdout)["services"][f"vault_{service}"]


def publish(service, config, tag, push):
    image = config["image"]
    if "@" in image:
        sys.exit("摘要仅用于部署。请在发布配置中指定带标签的镜像。")
    # 只拆分最后一级名称中的冒号，保留私有仓库的端口。
    repo, sep, version = image.rpartition(":")
    if not sep or "/" in version:
        repo, version = image, ""
    if tag is not None:
        version = tag
    if not re.fullmatch(r"[\w][\w.-]{0,127}", version, re.ASCII) or not repo or repo.startswith("-"):
        sys.exit("发布镜像需要有效仓库名和显式标签，请检查环境文件或 --tag")
    target = f"{repo}:{version}"
    context = config["build"]["context"]
    build_args = config["build"].get("args", {})
    print(f"构建目录 {context}\n多架构发布目标 {target}", flush=True)
    if service == "mqtt_client" and version != "latest":
        print(f"同时推送 {repo}:latest", flush=True)
    for key, value in build_args.items():
        print(f"基础镜像 {key}={value}", flush=True)
    if target == "stoull/vault-app:0.3":
        print("提示：0.3 是旧版部署标签。发布天气调度器请先设置新的 VAULT_APP_TAG 或 --tag。", file=sys.stderr)
    if not push:
        print("仅预览。确认仓库和版本后加 --push 构建并推送。")
        return

    def buildx(*args):
        subprocess.run(["docker", "buildx", *args], cwd=ROOT, check=True)

    if subprocess.run(["docker", "buildx", "inspect", "multiarch"], cwd=ROOT,
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        buildx("create", "--name", "multiarch", "--driver", "docker-container")
    build = ["build", "--builder", "multiarch"]
    for key, value in build_args.items():
        build.extend(["--build-arg", f"{key}={value}"])
    multi = [*build, "--platform", "linux/amd64,linux/arm64", "-t", target]
    if service == "mqtt_client":
        # 保留 Swift 客户端原有的 latest 发布方式。
        if version != "latest":
            multi.extend(["-t", f"{repo}:latest"])
    else:
        cache = Path.home() / "buildx-cache" / repo.rsplit("/", 1)[-1]
        cache.mkdir(parents=True, exist_ok=True)
        multi.extend(["--cache-to", f"type=local,dest={cache},mode=max",
                      "--cache-from", f"type=local,src={cache}",
                      "--cache-from", f"type=registry,ref={repo}:buildcache"])
    buildx(*multi, "--push", str(context))
    if service != "mqtt_client":
        buildx(*build, "--platform", "linux/arm64", "-t", f"{target}-arm64",
               "-t", f"{repo}:latest", "--load", str(context))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=SERVICES)
    parser.add_argument("--env-file", type=Path, default=os.getenv("DEPLOY_ENV_FILE"),
                        help="指定根目录环境文件，显式相对路径从当前目录计算")
    parser.add_argument("--tag", help="仅覆盖本次发布的标签，不改环境文件")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--push", action="store_true", help="构建并推送多架构镜像")
    mode.add_argument("--dry-run", action="store_true", help="仅预览目标（默认）")
    args = parser.parse_args()
    path = args.env_file or next((ROOT / name for name in (".env.production.local", ".env")
                                if (ROOT / name).is_file()), ROOT / ".env.example")
    path = path.resolve()
    print(f"环境文件 {path}", flush=True)
    config = image_config(path, args.service)
    publish(args.service, config, args.tag, args.push)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except OSError as error:
        sys.exit(f"无法执行构建，请检查 Docker、路径和权限。{error}")
