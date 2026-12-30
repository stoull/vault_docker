# Vault 部署与调试手册

在项目根目录操作。需要 Docker Engine 或 Docker Desktop、Docker Compose 2.24.4 及以上版本、Python 3.9 及以上版本。部署脚本只使用 Python 标准库。先用 `docker version` 和 `docker compose version` 检查环境。

| 模式 | 默认配置 | 应用镜像 | 对外访问 |
| --- | --- | --- | --- |
| `local` | `.env` | 构建 `vault/`、`mqtt_client/`、`nginx/` 中的 Dockerfile | 默认全部绑定 127.0.0.1，Nginx 提供 HTTP |
| `production` | `.env.production.local` | 从 Docker Hub 拉取，禁止本地构建 | Nginx 和 MQTT TLS/WSS 默认[双栈发布](#生产入口双栈) |

**已有部署先看[升级与切换](#升级与切换)**。两种模式默认沿用当前目录的 Compose 项目名和宿主机数据目录。切换环境文件不会隔离数据库。

从本地构建到生产升级的完整步骤见[镜像构建与服务器升级手册](镜像构建与服务器升级手册.md)，包括多地点天气迁移判断、停写备份和版本回退。

## 环境文件

Docker 部署只需根目录的一份环境文件。两种模式共用 [.env.example](.env.example)，`init` 会生成独立凭据，生产模式还会清空 `NGINX_HOST` 提醒填写域名。已有实例沿用原凭据，不要把示例文件直接覆盖到已有配置。

| 场景 | 读取位置 | 如何准备 |
| --- | --- | --- |
| 本地 Compose | 根目录 `.env` | `./deploy.py local init` |
| 生产 Compose | 根目录 `.env.production.local` | `./deploy.py production init` |
| 脱离容器运行 Flask 或 Vault 迁移 | `vault/.env` | 仅需要时复制 [vault/.env.example](vault/.env.example)，设置应用密钥、数据库账号和本机可访问的主机及端口 |
| 脱离容器运行 Swift | `mqtt_client/.env` | 仅需要时复制 [mqtt_client/.env.example](mqtt_client/.env.example)，填写实际值，运行 `./mqtt_client/run.sh` |

- `./deploy.py --env-file /path/to/vault.env production check` 可以指定其他文件。已导出的同名进程变量优先。环境文件含密码时请设为仅本人可读写。不要分享完整的 `docker compose config` 输出。
- 各子目录的 `.env` 不参与主 Compose。Nginx 的域名、端口、证书和 Mosquitto 账号都在根目录配置。Nginx 离线测试直接解析主 Compose 和公开模板，不加载本机凭据。
- Vault 直接运行时，`APP_ENV=production` 选择生产配置，显式指定的 `CONFIG_CLASS` 优先。Swift 独立入口接受 `MQTT_ENV_FILE` 指定路径，按字面量读取每行的 `KEY=value`，不执行命令或展开变量。直接用 `swift run` 则只读取进程环境。
- 保留的宿主机天气 cron 默认从根目录 `.env` 读取采集参数及应用数据库凭据，可用 `DEPLOY_ENV_FILE` 指定其他路径。MariaDB 备份和跨机器同步继续使用独立的 `DB_PASSWORD_FILE`，其中包含备份与 SSH 专用配置。

## 图片分类授权码

`IMAGE_SERVICE_AUTH_CODE` 只在运行时传给 `app`。本地和生产请使用不同的随机值，勿复用 `SECRET_KEY`、数据库密码或旧版源码中的值。新实例执行 `./deploy.py local init` 或 `./deploy.py production init` 时会自动生成。生产预检和新版 Flask 生产启动会拒绝空值。本地缺少配置时会提示，四个受保护的接口拒绝请求，健康检查不受影响。

**从旧版本升级时，先在服务器生成新码。** 下例只向现有文件追加一项，保留原有数据库和 MQTT 密码，不打印新码。本机操作时把文件名改为 `.env`。若已有同名配置，脚本会退出。需要轮换或补空值时，先在私有编辑器中移除旧的这一行，再执行。

```bash
chmod 600 .env.production.local
python3 - <<'PY'
import re, secrets
with open(".env.production.local", "r+", encoding="utf-8") as f:
    if re.search(r"(?m)^\s*(?:export\s+)?IMAGE_SERVICE_AUTH_CODE\s*=", f.read()):
        raise SystemExit("已存在 IMAGE_SERVICE_AUTH_CODE，未修改。")
    f.write("\nIMAGE_SERVICE_AUTH_CODE=" + secrets.token_hex(32) + "\n")
PY
```

1. 通过安全渠道把新码交给可信客户端，安排与服务器同时切换。不要嵌入公开网页、浏览器脚本、镜像或 Git。具有 Docker 管理权限的人可以读取运行时配置，请勿分享完整的 `docker inspect` 或 `docker compose config` 输出。
2. 首次修复必须更新 Vault 镜像。旧镜像（包括 `stoull/vault-app:0.3`）不会读取这个变量。按[发布与升级步骤](镜像构建与服务器升级手册.md)切换镜像。后续仅换码时，更新环境文件后执行 `./deploy.py production check` 和 `./deploy.py production up`，让 Compose 重建应用容器。单独 `restart` 不会刷新容器环境变量。
3. 客户端通过 HTTPS 发送 `Authorization: Bearer <新授权码>`。适用于 `GET /image/types`、`POST /image/types`、`PUT /image/types/<id>` 和 `DELETE /image/types/<id>`。仍兼容旧版 `AuthenticationCode` 参数，传入 Authorization 请求头时优先验证该请求头。避免把新码放进 URL，浏览器历史和其他代理可能保留它。
4. 用新码请求分类列表，预期 HTTP 200。省略或使用错误授权码，预期 HTTP 400 和原有的 `E3000`。确认所有实例和客户端均完成切换。旧码已存在于早期提交和镜像中，应永久停用。

## 镜像版本管理

**在当前模式的根目录环境文件中设置镜像仓库和版本。** 构建脚本和生产部署都通过 [docker-compose.images.yml](docker-compose.images.yml) 解析镜像。这个文件由主配置引用，部署时需要一起同步。本地 `up` 使用带项目名前缀的 `:local` 标签，不会覆盖发布镜像。

| 镜像 | 仓库和版本 | 说明 |
| --- | --- | --- |
| Vault、天气采集 | `VAULT_APP_REPOSITORY`、`VAULT_APP_TAG` | 两个服务共用一个版本 |
| MQTT 客户端 | `MQTT_CLIENT_REPOSITORY`、`MQTT_CLIENT_TAG` | 同时控制构建和生产拉取 |
| Python 和 Swift 基础镜像 | `VAULT_PYTHON_IMAGE`、`MQTT_SWIFT_IMAGE`、`MQTT_RUNTIME_IMAGE` | 本地与多架构发布共用。直接执行 docker build 时沿用 Dockerfile 默认值，或用 --build-arg 显式指定 |
| Nginx | `NGINX_BASE_IMAGE` | 默认生产镜像，也是本地和多架构构建的基础镜像 |
| 自建 Nginx | `VAULT_NGINX_REPOSITORY`、`VAULT_NGINX_TAG` | 推送目标独立于官方基础镜像。要部署自建版本，在定义这两个变量后启用模板中的 `NGINX_IMAGE=${VAULT_NGINX_REPOSITORY}:${VAULT_NGINX_TAG}` |
| MariaDB、Mosquitto | `MARIADB_IMAGE`、`MOSQUITTO_IMAGE` | 填写完整镜像引用 |

**旧配置迁移。** `APP_IMAGE`、`MQTT_CLIENT_IMAGE`、`NGINX_IMAGE` 非空时分别覆盖组合结果，可继续使用完整的 `仓库:版本` 或 `仓库@sha256:摘要`。摘要只用于拉取。若原文件有 `APP_IMAGE=stoull/vault-app:0.3`，请移除这行并改成下方两行，再通过 `VAULT_APP_TAG` 升级。也要排除 shell 中同名的旧覆盖值。

```dotenv
VAULT_APP_REPOSITORY=stoull/vault-app
VAULT_APP_TAG=0.3
```

### 预览与发布

**一起发布三个镜像。** 在构建机执行 [`./release.sh 0.4 --dry-run`](release.sh)，把 `0.4` 换成本次版本。脚本从 `.env.example` 读取仓库和基础镜像，忽略终端中已有的镜像设置，不修改部署配置。核对[发布目标与标签](镜像构建与服务器升级手册.md)后，用 `./release.sh 0.4 --push` 推送三个镜像。MQTT 客户端还会更新远端 `latest`。

**单独发布或使用自定义仓库。** 下面的命令可分别核对部署镜像和各个构建脚本的发布目标。

```sh
./deploy.py local images
./deploy.py production images
./vault/build-multiarch.sh --env-file .env.production.local --dry-run
./mqtt_client/build-multiarch.sh --env-file .env.production.local --dry-run
./nginx/build-multiarch.sh --env-file .env.production.local --dry-run
```

`images` 显示该模式解析出的服务与目标镜像。查看实际运行版本用 `./deploy.py production ps`。三个发布脚本不带参数时只预览，按 `--env-file`、`DEPLOY_ENV_FILE`、根目录 `.env.production.local`、`.env`、`.env.example` 的顺序选取一份配置。显式路径相对于执行命令的目录。构建机也可以用只含镜像变量的文件，无需复制服务器密钥。

只想临时试一个标签时，可用 `VAULT_APP_TAG=0.4 ./vault/build-multiarch.sh`。如果旧文件保留了完整引用，使用 `./vault/build-multiarch.sh --tag 0.4` 可以单次覆盖标签。这两种写法都不会回写配置文件。

**实际发布会推送到镜像仓库。** 先在构建机选择新标签，核对预览目标和推送权限，确认后加 `--push`。下面以配置文件已改为新版本的 Vault 为例。脚本构建 linux/amd64 和 linux/arm64 两个平台。MQTT 还会推送 `latest`，Vault 和自建 Nginx 会额外加载本地 arm64 镜像。

```sh
./vault/build-multiarch.sh --env-file .env.production.local --push
```

如果构建机和服务器分开，确保服务器使用刚发布的仓库和标签，再运行 `./deploy.py production images`、`./deploy.py production check` 和 `./deploy.py production up`。回滚时改回旧标签并重新部署。不要覆盖需要保留的旧版本。

## 本地启动

```sh
./deploy.py local init           # 仅新环境执行，已有 .env 请跳过
./deploy.py local check
./deploy.py local up
./deploy.py local init-tables    # 仅新库按需执行，已有业务库先看下文
./deploy.py local ps
```

`init` 按 [.env.example](.env.example) 创建权限为 600 的文件，分别生成应用密钥、数据库管理员密码、应用密码和 MQTT 密码。已有文件不会被覆盖。缺少配置时，`up` 会提示并退出。也可手动复制模板并填写空值。

`check` 在本机解析最终的 Compose 配置，检查路径、端口冲突、证书和必要文件。`up` 会先运行相同的检查，再构建并等待服务就绪。首次构建需访问 Docker Hub、PyPI 和 GitHub。Swift 首次编译耗时较长。修改代码后再次执行 `./deploy.py local up`，构建结果使用项目独立的本地标签。

```sh
curl -fsS http://127.0.0.1/health
curl -fsS http://127.0.0.1/api/health
curl -fsS http://127.0.0.1:9000/image/health
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8050/health
```

最后一条应显示 200。改过宿主机端口时替换对应端口。Smart Clock 首页还需要自行放置 `nginx/www/dist/smart_clock/index.html` 及前端资源。缺少时会提示，8010 首页显示 404。

## 本地调试

首次启动或依赖服务已停止时，先按[本地启动](#本地启动)配置环境，再执行 `./deploy.py local up`。如果本地环境已经在运行，修改代码后只需重建对应服务。

在项目根目录使用默认 `.env` 时，`docker compose` 会自动合并 [docker-compose.override.yml](docker-compose.override.yml)。三个应用镜像使用项目独立的 `:local` 标签，无需修改 Compose 文件或推送到 Docker Hub。MariaDB 和 Mosquitto 继续使用官方镜像。[生产部署](#生产部署)使用 `./deploy.py production up` 拉取已发布的镜像。

### 只重建修改过的服务

按修改的文件选择一条命令。以下命令从本地源码构建镜像（`--build`），在后台运行服务（`-d`），并跳过依赖服务的启动（`--no-deps`）。

| 修改内容 | 构建文件 | 构建并运行 |
| --- | --- | --- |
| Vault 的 Python 代码 | [vault/Dockerfile](vault/Dockerfile) | `docker compose up -d --build --no-deps app` |
| 天气采集代码，已配置并启用 | 与 Vault 共用镜像 | `docker compose build app && docker compose up -d --no-deps --no-build --pull never weather_getter` |
| MQTT 客户端的 Swift 代码 | [mqtt_client/Dockerfile](mqtt_client/Dockerfile) | `docker compose up -d --build --no-deps mqtt_client` |
| Nginx 主配置、入口脚本或 Dockerfile | [nginx/Dockerfile](nginx/Dockerfile) | `docker compose up -d --build --no-deps nginx` |

**Python 和 Swift 源码修改后需要重新构建镜像。** 单独执行 `docker compose restart app` 只会重启原容器，无法加载新源码。若只改了挂载的 `nginx/templates/` 或 `nginx/environments/`，执行 `docker compose restart nginx` 即可重新渲染配置。

### 先构建，再运行本地镜像

以 `app` 为例。第一条命令只构建镜像，当前容器继续运行。构建成功后执行第二条命令，直接使用本地镜像，跳过构建和拉取。

```sh
docker compose build app
docker compose up -d --no-build --pull never --no-deps app
```

如果怀疑构建缓存影响结果，将第一条命令换成 `docker compose build --no-cache app`。调试其他服务时，把两条命令中的 `app` 都换成 `mqtt_client` 或 `nginx`。

### 确认运行的镜像和服务状态

```sh
docker compose images       # 确认目标服务使用 local 标签
docker compose ps -a        # 查看健康状态和初始化任务的退出码
```

按需选择一条命令跟踪日志。按 Ctrl+C 退出日志查看，后台服务继续运行。

```sh
docker compose logs -f app
docker compose logs -f mqtt_client
docker compose logs -f nginx
```

### 单独调试天气采集

按[天气采集](#天气采集)准备密钥和地点。本地数据库和 `db-init` 已就绪后，定时开关保持关闭也可以执行单次测试。该操作会请求真实天气接口并写入当前环境的家庭库，请先核对数据路径。

```sh
docker compose build app
./deploy.py local weather-once
```

单次任务使用刚构建的镜像，执行后删除临时容器。只想离线测试时，在项目根目录执行以下命令，无需密钥或运行中的数据库。

```sh
docker compose build app
docker compose run --rm --no-deps -T -v "$PWD/vault/tests:/app/tests:ro" app \
  python -m unittest discover -s tests -p 'test_weather*.py' -v
```

## 生产部署

1. 将项目文件放到服务器，包括根目录的 Compose 文件（含 `docker-compose.images.yml`）以及 `deploy/`、`mariadb/`、`mosquitto/` 和 `nginx/` 下的脚本、模板及站点资源。不要复制开发数据库、真实密码或私钥到镜像。
2. 新实例执行 `./deploy.py production init`。编辑生成的 `.env.production.local`，设置 `NGINX_HOST` 为证书覆盖的域名，不带协议、路径或端口。已有实例沿用现有密码和数据路径。
3. 准备下列文件。证书目录以只读方式挂载。保留私钥的最小读取权限，部署用户需要能读取证书与私钥。CA 签发私钥不要放入服务挂载目录。

| 服务 | 默认位置 | 用途 |
| --- | --- | --- |
| Nginx | `nginx/certs/server.pem`、`nginx/certs/server.key` | 站点证书链和匹配的 PEM 私钥 |
| Mosquitto | `mosquitto/certs/ca.crt`、`server.crt`、`server.key`，三个文件同目录 | MQTT 的 CA 证书、服务端证书和匹配的私钥 |

```sh
./deploy.py production check
./deploy.py production up
./deploy.py production init-tables    # 仅新库按需执行
./deploy.py production ps
./deploy.py production compose exec nginx nginx -t
```

生产启动先执行 `pull`，全部成功后运行 `up --no-build --pull never --wait`。需要授权时先在服务器执行 `docker login`。拉取失败时先核对镜像名、标签和平台。可用 `./deploy.py production compose config --images` 检查最终镜像列表。生产预检拒绝缺失、空文件、无法加载或不匹配的证书私钥。仍须用实际域名验证证书链、有效期和 DNS。续期后执行 `./deploy.py production compose restart mosquitto nginx`，再检查服务状态。

| 服务 | 默认 Docker Hub 镜像 | 兼容性 |
| --- | --- | --- |
| Vault | `stoull/vault-app:0.3` | 使用生产配置，关闭 Flask 调试。旧镜像直接拼接数据库 URL，密码含 @ 或百分号编码时需使用支持该密码的新版镜像 |
| MQTT 客户端 | `stoull/mqtt_client:0.1` | 该版本包含 MQTTServerApp。Hub 上的 0.3 使用另一个入口，不能按本地同名镜像替换 |
| Nginx | `nginx:1.28-alpine` | 使用项目中的配置、入口脚本和模板，替换镜像需要包含 curl、envsubst 及官方入口 |
| MariaDB 与两个初始化任务 | `mariadb:13.1.2` | 与本次检查的已有数据版本一致。升级其他服务器时先设置与原实例兼容的版本 |
| Mosquitto | `eclipse-mosquitto:2.0.22-openssl` | 需要 mosquitto_sub、mosquitto_passwd 和 TLS 支持 |

镜像可在根目录环境文件中改为已发布的标签或 `仓库@sha256:摘要`。本地构建不会推送镜像。生产所用的应用程序取决于所选镜像，仓库内新改动需要另行发布才会进入生产镜像。发布步骤见[镜像版本管理](#镜像版本管理)。

## 生产入口双栈

**升级前先核对 IPv6 安全组和防火墙。** 旧版未指定绑定地址时只发布 IPv4。新版在同样配置下会向 Docker 请求默认的 IPv4 和 IPv6 端口映射。即使尚未添加 AAAA 记录，也可能有人直接通过 IPv6 地址访问。仅放行实际使用的[宿主机端口](#宿主机端口)。

宿主机需要公网 IPv6 地址、可用路由和入站策略。Docker 通过默认开启的 `userland-proxy` 将 IPv6 连接转给 IPv4 容器，详见 [Docker 端口发布](https://docs.docker.com/engine/network/port-publishing/)。`app-network` 保持 IPv4，应用、数据库、容器间的 MQTT 和健康检查仍用原地址。代理转发时容器日志中的来源可能是网桥地址，依赖客户端 IP 的访问控制或限流需实测。

### 设置和部署

在 `.env.production.local` 中分别配置两组入口。已导出的同名环境变量优先。原本只允许指定地址访问的实例，请保留其绑定限制。

| 绑定值 | 生产环境行为 |
| --- | --- |
| 不设置或留空 | 使用 Docker 默认绑定，通常同时发布在 `0.0.0.0` 和 `[::]` |
| `0.0.0.0` | 仅全部 IPv4 接口 |
| `127.0.0.1` 或指定的 IPv4 地址 | 仅该地址 |

```dotenv
# 使用 Docker 默认双栈，两个变量也可以直接省略
NGINX_BIND_IP=
MQTTS_BIND_IP=
```

首次安装按[生产部署](#生产部署)执行。已有实例若只更新入口映射且当前镜像已在本机，可在维护窗口执行以下命令。重建入口会短暂中断连接，确认 MQTT 设备和订阅端已重连。

```sh
./deploy.py production check &&
./deploy.py production compose up -d --no-deps --no-build --pull never --wait nginx mosquitto &&
./deploy.py production ps
```

`check` 只展示预期配置。检查 `ps` 中双栈端口是否同时出现 `0.0.0.0` 和 `[::]`，单独检查 1883 的 IPv4 入口及来源限制，9010 默认仍只绑定本机。只有 IPv4 时，核对绑定变量、宿主机 IPv6、Docker 的默认绑定地址和 `userland-proxy` 设置。修改端口后需用 `up` 应用，单独 `restart` 不会更新映射。

### 从外网验证

先保留原有 A 记录。以下示例使用默认端口，请替换证书域名和服务器 IPv6 地址。在具备 IPv6 连通性的外部设备上用 `--resolve` 指定地址，保留域名、SNI 和证书校验。

```sh
HOST=example.com
V6=2001:db8::10
curl --noproxy '*' -6fsS --max-time 10 --resolve "${HOST}:80:[$V6]" "http://$HOST/health"
for endpoint in 443/api/health 8000/health-nginx 8010/health 8050/health-nginx 9000/image/health; do
  curl --noproxy '*' -6fsS --max-time 10 --resolve "${HOST}:${endpoint%%/*}:[$V6]" "https://${HOST}:$endpoint" || break
done
curl --noproxy '*' -4fsS --max-time 10 "https://$HOST/api/health"
```

MQTT 使用证书覆盖的 Broker 域名和相应 CA 文件。以下命令仅验证两个 TLS 入口。再用测试设备或客户端分别通过 MQTT TLS 和 WSS 登录、订阅并收发测试消息。发布 AAAA 前可在测试设备上临时把 Broker 域名解析到目标 IPv6。

```sh
BROKER=mqtt.example.com
for port in 8883 9011; do
  openssl s_client -brief -connect "[$V6]:$port" -servername "$BROKER" \
    -verify_hostname "$BROKER" -verify_return_error -CAfile ./ca.crt </dev/null || break
done
```

同一域名下所有在用端口验证通过后再添加对应 AAAA 记录。去掉临时解析后用 `curl -4`、`curl -6` 和 MQTT 客户端复测。回退时先撤销新增的 AAAA 记录，等待 DNS 缓存过期后恢复原来的指定绑定地址。旧版未配置地址的入口需显式填 `0.0.0.0`，再重新执行上面的部署命令。

## 天气采集

`weather_getter` 由独立的 APScheduler 进程调度，和 Vault 共用镜像，不发布宿主机端口。默认关闭，本地和已有生产部署都不会自动接管服务器 cron。启用后直接连接 `mariadb:3306`，不需要宿主机的 Python 虚拟环境、cron 或额外开放数据库端口。

### 从服务器 cron 迁移

**发布镜像仅由镜像维护者执行。** 在有推送权限的构建机上，可从项目根目录执行以下命令。示例使用新标签 `0.4`，请先确认标签可用。命令会推送到 Docker Hub，本地调试和服务器拉取镜像时都无需执行。

```sh
./vault/build-multiarch.sh --tag 0.4 --dry-run
./vault/build-multiarch.sh --tag 0.4 --push
```

1. **先准备镜像和数据库。** 保持 `WEATHER_ENABLED=false`。生产环境的旧 `stoull/vault-app:0.3` 不含调度器。用本次代码从 `vault/` 构建并发布一个新的 Docker Hub 标签，把 `.env.production.local` 中的 `VAULT_APP_TAG` 指向该标签，移除旧的 `APP_IMAGE` 覆盖值。部署目录需包含 `vault/app/blueprints/smart_clock/weather_settings.py` 供预检使用。先执行 `./deploy.py production up` 更新核心服务，核对数据路径和现有业务。空库首次采集自动创建缺少的天气表，旧表不会自动改列或索引。早期未使用地点标识的数据库请先备份，按[旧库迁移说明](vault/app/blueprints/smart_clock/WEATHER.md)处理。
2. **迁移地点。** 执行 `cp -n weather/locations.example.json weather/locations.json`，把原 `weather_config.py` 的 `ACTIVE_LOCATION` 和 `CITIES` 填入 JSON，保留原地点标识和经纬度。仅放地点信息，使用双引号，末项后不加逗号。默认目录 `./weather` 整体只读挂载，容器用户 UID 1000 需要目录的遍历权限和文件的读权限。需要分别配置两套地点时，通过 `WEATHER_CONFIG_DIR` 指定独立的专用目录，文件名仍为 `locations.json`。
3. **迁移密钥。** 将原来的 `API_KEY`、`API_KEY2`、`API_KEY3` 分别填入当前环境文件的 `WEATHER_API_KEY`、`WEATHER_API_KEY2`、`WEATHER_API_KEY3`。第一项必填，未使用的备用密钥留空。密钥不要放入 JSON 或提交到 Git。已有环境文件可从 [.env.example](.env.example) 补齐天气配置。
4. **切换调度。** 用原任务所属账号执行 `crontab -e`，只注释 `*/5 * * * * /home/hut/vault_docker/run_weather_getter_crontab.sh`，等当前任务结束。然后执行 `./deploy.py production weather-once` 验证采集和写入。成功后设置 `WEATHER_ENABLED=true` 并运行下列命令。本地使用 `.env`，命令中的 `production` 换成 `local` 即可。

```sh
./deploy.py production check
./deploy.py production up
./deploy.py production ps
./deploy.py production logs -f weather_getter
```

**回退到原 cron** 时先设置 `WEATHER_ENABLED=false`，执行 `./deploy.py production up`，用 `ps` 确认采集容器已停止。核对保留的宿主机 `.env`、`weather_config.py` 和虚拟环境后再恢复原 cron。临时紧急停采可直接执行 `./deploy.py production compose stop weather_getter`。

### 运行与排查

| 环境变量 | 默认值 | 作用 |
| --- | --- | --- |
| `WEATHER_INTERVAL_MINUTES` | 5 | 启动后立即执行一次，此后按整分钟触发，如 00、05、10 分。间隔须能整除 60 |
| `WEATHER_FORECAST_INTERVAL_HOURS` | 3 | 按 UTC 对齐的预报窗口，须能整除 24。首次启用或切换地点后立即补采 |
| `WEATHER_REQUEST_TIMEOUT`、`WEATHER_JOB_TIMEOUT` | 20、180 | 单次网络请求超时及整轮采集硬超时，单位为秒 |
| `WEATHER_MAX_RETRIES`、`WEATHER_RETRY_DELAY` | 2、10 | 网络异常、HTTP 408、429 或 5xx 最多额外重试两次，间隔 10 秒。认证失败当轮不重试 |
| `WEATHER_HEALTH_MAX_AGE` | 900 | 允许的实时数据入库年龄，单位为秒，须大于采集间隔。建议小于 Smart Clock 的 30 分钟查询窗口 |

- 日常切换只需修改 `locations.json` 的 `ACTIVE_LOCATION`。每轮重新读取，实时天气入库成功后才切换，失败时保留原地点。修改密钥、间隔或挂载目录需重新执行 `up`。
- 调度器限制单实例并合并错过的触发。采集脚本还使用 MariaDB 会话锁防止并发执行。单次命令退出码 0 为成功，1 为采集失败，2 为已有任务进行中，124 为超时。互斥锁不能替代停用旧 cron，两次错开执行仍会消耗 API 配额。
- `check` 会报告已启用的天气配置错误。`up` 先等待核心服务就绪，再验证采集镜像和容器读权限。未启用或配置错误时跳过并停止已有采集容器。天气 API 故障不会阻塞核心服务。首次就绪需等待健康探测，后续每分钟检查目标地点的实时入库时间，过期或无数据时连续两次探测失败显示 `unhealthy`，采集会按原计划继续。预报失败单独记入日志并在下一轮补采，不影响已提交的实时天气。
- 要立即查看数据年龄和预报是否待采集，可执行 `./deploy.py production compose exec weather_getter python app/blueprints/smart_clock/weather_scheduler.py --health`。原生 Compose 将天气服务放在 `weather` profile，`WEATHER_ENABLED` 由 `deploy.py` 处理。直接点名启动 `weather_getter` 会显式启用该服务，普通 `docker compose up` 不管理此开关。

## 升级与切换

- **先备份**数据库、共享文件、Mosquitto 的 `config/passwd`、数据及证书。查看 [MariaDB 备份说明](mariadb/README.md)。默认备份脚本使用固定的三个库名，更名时需同步核对。核实原实例的 MariaDB 版本，避免在切换 Compose 时意外更换数据库版本。
- 只维护当前模式选定的一份根目录环境文件。原 `.env` 仍能用于本地。要在原服务器使用生产模式，可用 `cp -n .env .env.production.local`，再按模板补齐域名和配置。原 `.env.development`、`.env.production`、`nginx/.env`、`mqtt_client/.env` 和 `vault/.env*` 不参与主 Compose 部署。
- MQTT 原 `DB_USERNAME`、`DB_PASSWORD`、`DB_DATABASE` 取自根目录 `DB_USER`、`DB_PASSWORD`、`DB_DATABASE_HOME_CLIMATE`。迁移自定义的 `MQTT_CLIENT_ID`、`MQTT_TOPICS`、`MQTT_KEEP_ALIVE`。多个主题用逗号分隔，清空 `MQTT_TOPICS` 后使用 `MQTT_TOPIC`。Compose 追加 `MQTT_ENV_TOPICS`，默认订阅 `home/+/env/+/state` 和 `home/+/env/+/metrics`。详见 [MQTT 环境数据](mqtt_client/ReadMe.md#环境数据)。单独的订阅账号可设置 `MQTT_USERNAME` 与 `MQTT_PASSWORD`，需事先创建并授权。
- 旧 `MQTT_WebSocket_PORT`、`MQTTS_WebSocket_PORT` 分别迁移为 `MQTT_WS_PORT`、`MQTTS_WS_PORT`。两种写法同时存在时优先使用新名称。
- 从旧 Nginx 配置迁移 `NGINX_HOST`、端口及证书位置。证书目录和文件名分别使用 `NGINX_CERTS_PATH`、`SSL_CERT_FILE`、`SSL_KEY_FILE`。模式自动选择 `APP_ENV`、`CONFIG_CLASS`、`NGINX_ENV`、`SSL_ENABLED` 和 Broker 证书要求。旧 `DATABASE_URL` 不必复制，Compose 按数据库配置生成。旧 `MARIADB_ROOT_PASSWORD` 优先于 `DB_ROOT_PASSWORD`，保留一种即可。
- 同一台机器复用数据时，先用原模式 `down`，核对目标环境的凭据和路径后再 `up`。保留原项目名，避免两个数据库实例打开同一目录。需要同时运行两套实例时，建议使用两个项目副本，分别配置 `COMPOSE_PROJECT_NAME`、全部发布端口及独立的数据库、共享目录和 Mosquitto 配置、数据与日志路径。自定义 Broker 配置目录需包含 `mosquitto.conf` 和 `acl.conf`。
- 其他配置文件用 `./deploy.py --env-file /path/to/vault.env production check`，后续所有命令保持相同参数。宿主机已导出的同名环境变量优先，排查配置不生效时先检查 shell。带美元符号或井号的密码建议用单引号包裹。不要将完整的 `docker compose config` 输出贴到工单，它可能包含凭据。
- 取消了全局固定容器名。原先使用 `docker exec mariadb ...` 的脚本请换成 `./deploy.py production compose exec mariadb ...`。旧客户端匿名日志卷不会自动迁入新卷，如需留存请在升级前导出日志。

### 宿主机端口

| 端口变量与默认值 | 功能 | 生产默认绑定 |
| --- | --- | --- |
| `NGINX_PORT=80`、`NGINX_HTTPS_PORT=443` | 首页及 API，443 仅生产 | IPv4 + IPv6 |
| `NGINX_VAULT_PORT=8000`、`NGINX_VAULT_SMART_CLOCK_PORT=8010` | Vault 和 Smart Clock | IPv4 + IPv6，HTTPS |
| `NGINX_VAULT_SWIFT_PORT=8050`、`NGINX_VAULT_IMAGE_PORT=9000` | Swift 备用代理和图片站点 | IPv4 + IPv6，HTTPS |
| `MQTTS_PORT=8883`、`MQTTS_WS_PORT=9011` | MQTT TLS 和 WSS | IPv4 + IPv6 |
| `MQTT_PORT=1883` | 明文 MQTT | 0.0.0.0（所有 IPv4 网卡） |
| `MQTT_WS_PORT=9010` | 明文 WebSocket | 127.0.0.1 |
| `DB_PORT=3306`、`APP_PORT=9090`、`MQTT_CLIENT_PORT=8044` | 直连数据库、Vault、Swift | 127.0.0.1 |

**生产升级前请先在云安全组限制 TCP 1883 的来源为设备公网出口 IP。** 旧环境文件中的 `MQTT_BIND_IP` 仅控制本地开发。生产使用 `MQTT_PRODUCTION_BIND_IP` 控制 1883，使用 `MQTT_WS_BIND_IP` 单独控制 9010。需要关闭公网明文入口时，将前者设为 `127.0.0.1` 后重新创建 Mosquitto。1883 的账号密码与消息明文传输，设备支持时优先迁移到验证证书的 8883。

本地默认均为 127.0.0.1。调整 `NGINX_BIND_IP`、`MQTTS_BIND_IP` 可限制生产入口。修改宿主机端口不影响容器内 `mariadb:3306`、`mosquitto:1883`、`app:9090` 和 `mqtt_client:8044`。内置 MQTT 订阅走 Docker 网络明文连接。本地无证书时 8883、9011 虽有端口映射，Broker 不监听。只提供部分证书会阻止启动。

## 初始化、权限与健康检查

`./deploy.py local ps` 或 `./deploy.py production ps` 会列出包括一次性任务在内的全部状态。正常结果为五个核心服务 `healthy` 和两个初始化任务 `Exited (0)`。启用天气采集后另有一个 `healthy`。

| 服务 | 就绪条件 | 失败时先查 |
| --- | --- | --- |
| mariadb | TCP 和 InnoDB 均就绪 | `MARIADB_DATA_PATH` 的权限、空间和版本。配置和初始 SQL 只读挂载 |
| db-init | MariaDB 健康后，通过共享 socket 检查应用账号、授权和三个数据库，成功退出 | 已有密码、账号 Host 和库名。不会重置已有密码 |
| weather_getter（可选） | MariaDB 健康、db-init 成功，目标地点有近期实时数据 | 环境变量、地点文件权限、数据库结构、API 授权和网络 |
| storage-init | 建立图片目录和 MQTT 日志卷，验证写权限后退出 | UID 1000 能否进入及写入 `SHARED_DATA_PATH/image`，UID 1100 能否写日志卷 |
| mosquitto | 使用配置账号通过 MQTT 认证并收到订阅应答 | `passwd`、ACL、证书和 UID 1883 对数据与日志的权限 |
| app | 两个初始化任务成功，四个 HTTP 健康路由、三个库和图片目录可用 | Flask 蓝图、数据库授权及挂载权限 |
| mqtt_client | 初始化完成，Broker 健康，订阅与数据库连接可用 | 订阅权限、账号、重复客户端 ID 和 `/app/logs/server.log` |
| nginx | app 与 mqtt_client 健康后启动，渲染配置、执行 `nginx -t`，探测首页健康路由和 API 代理 | 入口脚本可执行性、证书、模板和上游服务 |

首次空库运行 `init-tables` 会调用当前镜像中的 SQLAlchemy 模型，补齐 Vault、图片、家庭、设备及天气表。图片类型表为空时生成默认分类。三个 MQTT 表由 Swift 建立。已有业务表不会自动修改列或索引，升级旧库时仍应运行相应迁移。恢复备份的实例先恢复数据再核对结构，最后启用[天气采集](#天气采集)。

Vault 写入 `SHARED_DATA_PATH/image`，Nginx 只读共享目录，旧的静态图片路径 `uploads/image` 保留。初始化只设置新目录和专用日志卷的权限。已有图片目录不可写时，按日志核对宿主机实际目录、容器 UID 映射、ACL、SELinux 或 Docker Desktop 文件共享设置。仅授权必要路径，避免全目录递归改权限。MariaDB 数据默认在 `mariadb/data`，Mosquitto 持久化数据和文件日志在 `mosquitto/data`、`mosquitto/log`。Nginx 和 Swift 日志使用命名卷。Docker 标准输出按每个容器 10 MB × 3 个文件轮转，Broker 文件日志仍需宿主机轮转。

默认 Hub MQTT 0.1 不提供 HTTP 8044。兼容脚本检查本次启动的订阅日志及两条已建立的 TCP 连接，持续异常约 30 秒后退出，由 Docker 重启。生产 8050 的 `/health-nginx` 只检查代理，转发给旧客户端的 HTTP 请求可能返回 502。本地新镜像在收到全部订阅确认后提供 `/health`，根据 MQTT 连接与数据库定期查询结果响应，断线后退出重订阅。希望生产也使用该接口时，需将新版客户端发布到新的 Hub 标签并更新 `MQTT_CLIENT_TAG`，并检查旧 `MQTT_CLIENT_IMAGE` 覆盖值。

## 排查与日常维护

以下命令中的 `local` 可换成 `production`。

```sh
./deploy.py local logs -f app nginx
./deploy.py local logs db-init storage-init mosquitto
./deploy.py local compose exec mqtt_client tail -n 40 /app/logs/server.log
./deploy.py local compose exec nginx nginx -t
./deploy.py local compose exec mariadb mariadb -u root -p
docker inspect --format '{{json .State.Health}}' "$(./deploy.py local compose ps -q app)"
./deploy.py local down
```

- 预检通过后仍提示端口占用，检查宿主机其他项目并修改端口。预检只能发现当前配置内的端口冲突。
- 更新密码文件用 `./mosquitto/manage-users.sh create admin` 交互输入。生产模式在前面加 `DEPLOY_MODE=production`。随后同步根目录密码并重新执行 `up`。调整 ACL 后执行 `./mosquitto/manage-users.sh reload`。实际业务主题授权仍需用测试消息确认。
- 修改环境变量后重新 `up`。只改了模板或挂载脚本时可用 `./deploy.py local compose up -d --force-recreate --no-deps nginx` 重新渲染。单纯的 `restart` 不更新容器环境变量。容器进程仍存活时，Docker 的 unhealthy 状态本身不会触发自动重启。
- `down` 保留宿主机数据与命名卷。不要用 `down -v` 或删除数据目录来处理认证故障。启动超时或初始化失败时查看对应任务日志，修复后再次执行 `up`。

### 不使用包装脚本

原生 Compose 仍会校验必填变量和容器依赖。宿主机文件预检、密钥生成和业务表初始化由部署脚本提供。

```sh
# 本地自动合并 docker-compose.override.yml
docker compose config -q
docker compose up -d --build --wait --wait-timeout 240

# 生产显式列出两个文件，避免加载本地构建
docker compose --env-file .env.production.local -f docker-compose.yml -f docker-compose.production.yml pull
docker compose --env-file .env.production.local -f docker-compose.yml -f docker-compose.production.yml up -d --no-build --pull never --wait --wait-timeout 240
```

本机可执行 `python3 deploy/test_compose.py -v` 检查配置和失败路径。安装 Docker Compose 和 envsubst 后可执行 `python3 nginx/check-config.py` 检查两套站点模板。更多细节见 Docker 的 [配置合并说明](https://docs.docker.com/compose/how-tos/multiple-compose-files/merge/) 和 [依赖启动条件](https://docs.docker.com/compose/how-tos/startup-order/)。
