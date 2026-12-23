"""离线检查渲染结果，不启动服务。需要 Python 3 和 envsubst。"""
from pathlib import Path
from functools import lru_cache
import json
import os
import re
import shutil
import subprocess
import tempfile

root = Path(__file__).resolve().parent


@lru_cache(maxsize=2)
def nginx_environment(mode):
    # 使用主项目的实际容器配置。只读公开模板，测试不依赖个人 .env 或 Docker daemon。
    env = {k: os.environ[k] for k in ("HOME", "PATH", "DOCKER_CONFIG") if k in os.environ}
    for key in ("SECRET_KEY", "DB_ROOT_PASSWORD", "DB_PASSWORD", "MOSQUITTO_PASSWORD"):
        env[key] = "offline"
    if mode == "production":
        env["NGINX_HOST"] = "ahut.site"
    overlay = "production" if mode == "production" else "override"
    raw = subprocess.check_output(
        ["docker", "compose", "--env-file", ".env.example", "-f", "docker-compose.yml",
         "-f", f"docker-compose.{overlay}.yml", "config", "--format", "json"],
        cwd=root.parent, env=env, text=True)
    return json.loads(raw)["services"]["nginx"]["environment"]


def render(mode, out, src=root, **overrides):
    settings = {**nginx_environment(mode), **overrides}
    return subprocess.run(["sh", root / "render.sh", src, out],
                          env=dict(settings, PATH=os.environ["PATH"]),
                          capture_output=True, text=True)


def directives(path, out):
    values = []
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("include /etc/nginx/conf.d/parts/"):
            values.extend(directives(out / "parts" / Path(line[:-1]).name, out))
        elif line == "include /etc/nginx/snippets/security.conf;":
            values.extend(line.replace("${NGINX_HOST}", "ahut.site") for line in
                          directives(root / "environments/production/security.conf", out))
        else:
            values.append(line)
    return values


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    prod, local = base / "production", base / "local"
    reference = root / "reference/production"
    # 使用占位文件测试路径渲染，绝不读取真实证书。
    files = {}
    for key, name in [("SSL_CERT_PATH", "server.pem"), ("SSL_KEY_PATH", "server.key")]:
        path = base / name
        path.write_text("placeholder")
        files[key] = str(path)
    result = render("production", prod, **files)
    assert result.returncode == 0, result.stderr
    expected = {p.name for p in reference.glob("*.conf")}
    assert len(expected) == 6 and {p.name for p in prod.glob("*.conf")} == expected
    for name in sorted(expected):
        actual = [line.replace(str(base), "/etc/nginx/certs") for line in directives(prod / name, prod)]
        original = directives(reference / name, prod)
        if name == "smart_clock.conf":
            # 服务器快照保留旧的 404 规则，只允许这一段有差异。
            start = actual.index(r"location ~ ^/(index\.html)?$ {")
            end = actual.index(r"location ~ /\. {")
            assert "error_page 404 /smart-clock-404.html;" in actual[start:end]
            assert "try_files /index.html /index.htm =404;" in actual[start:end]
            assert actual[:start] == original[:original.index("error_page 404 /404.html;")]
            assert actual[end:] == original[original.index(r"location ~ /\. {"):]
            for suffix in ("html", "css"):
                assert (root / "snippets" / f"smart-clock-404.{suffix}").stat().st_size
        else:
            assert actual == original, name
    result = render("production", prod, NGINX_HOST="test.example.org", **files)
    assert result.returncode == 0, result.stderr
    assert r"test\.example\.org" in (prod / "parts/cors.conf").read_text()
    assert "test.example.org:*" in (prod / "parts/security.conf").read_text()
    assert render("production", prod, NGINX_HOST="invalid host", **files).returncode != 0
    result = render("local", local)
    assert result.returncode == 0, result.stderr
    assert {p.name for p in local.glob("*.conf")} == expected - {"ssl.conf"}
    text = "\n".join(line for p in local.glob("*.conf") for line in directives(p, local))
    assert not re.search(r"\bssl\b|ssl_|Strict-Transport-Security|\$\{|ahut\.site", text)
    assert set(re.findall(r"listen (\d+);", text)) == {"80", "8000", "8010", "8050", "9000"}
    assert "proxy_set_header X-Forwarded-Proto $scheme;" in text
    assert render("local", local, SSL_ENABLED="true").returncode != 0
    assert render("production", prod, SSL_ENABLED="false").returncode != 0
    assert render("production", prod, SSL_CERT_PATH=str(base / "missing")).returncode != 0
    # 模拟干净的构建上下文，完全不复制服务器 conf.d。
    src = base / "image"
    for folder in ("templates", "environments"):
        shutil.copytree(root / folder, src / folder)
    out = base / "empty" / "conf.d"
    result = render("local", out, src)
    assert result.returncode == 0, result.stderr
    assert {p.name for p in out.glob("*.conf")} == expected - {"ssl.conf"}
    for mode, relpath in [("production", "environments/production/ssl.conf.template"),
                          ("local", "templates/vault.conf.template")]:
        template = src / relpath
        template.unlink()
        result = render(mode, out, src, **files)
        assert result.returncode != 0 and str(template) in result.stderr
    print("OK: 6 production sites checked, 5 HTTP sites, invalid settings rejected")
