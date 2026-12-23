# Nginx 本地与生产部署

以下命令在项目根目录运行。先准备项目根目录的 `.env` 和 `mqtt_client/.env`。本地和生产分别保留自己的 `nginx/.env`，不要将证书、密钥或真实环境文件提交到 Git。

## 本地 HTTP

首次在新机器上复制配置。已有文件请确认 `SSL_ENABLED=false` 和 `NGINX_HOST=localhost`。

```sh
cp -n nginx/.env.local.example nginx/.env
docker compose config -q
docker compose up -d --build
docker compose exec nginx nginx -t
curl -f http://127.0.0.1/health
```

Nginx 只在 127.0.0.1 发布 80（主页）、8000（Vault）、8010（Smart Clock）、8050（Swift）和 9000（图片），不需要证书。其他服务原有端口映射保持不变。Smart Clock 页面需要把前端产物放在 `nginx/www/dist/smart_clock/`，包含 index.html。健康检查通过不代表静态文件齐全。

## 生产 HTTPS

生产覆盖文件用到 `!override`，请使用 Docker Compose 2.24.4 或更新版本。已有配置请核对 `NGINX_HOST=ahut.site`、`SSL_ENABLED=true`、端口和证书路径。保留原证书 `nginx/certs/server.pem` 与 `nginx/certs/server.key`。生产环境缺少证书时停止启动，不会签发替代证书。

```sh
cp -n nginx/.env.production.example nginx/.env
docker compose -f docker-compose.yml -f docker-compose.production.yml config -q
docker compose -f docker-compose.yml -f docker-compose.production.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.production.yml exec nginx nginx -t
```

服务器每次部署都要使用两个 Compose 文件。80 保留 HTTP，443、8000、8010、8050、9000 使用 HTTPS。若在同一机器切换模式，先备份现有 nginx/.env，再把它改成目标环境的配置。Compose 决定 NGINX_ENV，和 SSL_ENABLED 不匹配时启动会报错。

## 配置维护与检查

- 编辑 `templates/` 维护共用站点，`environments/` 维护 TLS、安全头、跨域及生产专用 443 站点。容器启动时 `render.sh` 将模板输出到容器内 `/etc/nginx/conf.d/`。模板修改后需重启 nginx 重新渲染，启动脚本或 Dockerfile 改动后需重新构建镜像。
- `reference/production/` 是六份服务器配置的迁移快照，仅供对比，不能直接挂载。宿主机原 `conf.d/` 不进入镜像或版本库。下方旧笔记中的挂载方式仅作背景参考。
- 本机具备 Python 3 和 envsubst 时，执行 `python3 nginx/check-config.py` 可离线检查两套模板。该检查使用占位文件验证证书路径，不验证证书内容和 Nginx 语法。部署后使用 `nginx -t` 检查实际配置。

---

## nginx自动处理环境变量的限制

### 1. 只处理特定目录的模板文件

nginx官方镜像(1.19+)只会自动处理 `/etc/nginx/templates/` 目录下以 `.template` 结尾的文件：

```bash
# nginx自动处理（有限制）
/etc/nginx/templates/nginx.conf.template  ✅ 会被自动处理
/etc/nginx/templates/default.conf.template  ✅ 会被自动处理

# 这些不会被自动处理
/etc/nginx/nginx.conf.template  ❌ 不会被处理
/tmp/custom.conf.template  ❌ 不会被处理
/app/config/app.conf.template  ❌ 不会被处理
```

### 2. 输出路径固定

nginx自动处理时，输出文件路径是固定的：
- `/etc/nginx/templates/nginx.conf.template` → `/etc/nginx/nginx.conf`
- `/etc/nginx/templates/conf.d/default.conf.template` → `/etc/nginx/conf.d/default.conf`

如果你需要自定义输出路径，就必须手动使用`envsubst`。

### 3. 无法控制处理时机

nginx的自动处理在容器启动的特定阶段进行，如果你需要在其他时机处理模板（比如在其他初始化步骤之后），就需要手动控制。

## 实际应用场景对比

让我用具体例子说明什么时候需要手动使用`envsubst`：

### 场景1：nginx自动处理就够了

```yaml name=docker-compose.yaml
services:
  nginx:
    image: nginx:1.25
    volumes:
      # 放在templates目录，nginx会自动处理
      - ./nginx/default.conf.template:/etc/nginx/templates/default.conf.template
    environment:
      - API_HOST=backend
      - API_PORT=3000
```

```nginx name=nginx/default.conf.template
server {
    listen 80;
    location /api/ {
        proxy_pass http://${API_HOST}:${API_PORT}/;
    }
}
```

这种情况下，nginx启动时会自动将模板处理成 `/etc/nginx/conf.d/default.conf`。

### 场景2：需要手动使用envsubst

```bash name=docker-entrypoint.d/01-init-config.sh
#!/bin/bash
set -e

echo "Processing custom configuration templates..."

# 场景2.1: 处理非标准路径的模板
envsubst '${API_HOST} ${API_PORT} ${DB_HOST}' < /tmp/app.conf.template > /etc/nginx/conf.d/app.conf

# 场景2.2: 处理主配置文件（nginx.conf）
envsubst '${WORKER_PROCESSES} ${WORKER_CONNECTIONS}' < /tmp/nginx.conf.template > /etc/nginx/nginx.conf

# 场景2.3: 根据条件生成不同配置
if [ "${SSL_ENABLED}" = "true" ]; then
    envsubst '${SSL_CERT_PATH} ${SSL_KEY_PATH}' < /tmp/ssl.conf.template > /etc/nginx/conf.d/ssl.conf
else
    envsubst '${HTTP_PORT}' < /tmp/http.conf.template > /etc/nginx/conf.d/default.conf
fi

# 场景2.4: 处理应用配置文件（非nginx）
envsubst '${DB_HOST} ${DB_PORT} ${REDIS_HOST}' < /app/config/app.yml.template > /app/config/app.yml

# 场景2.5: 动态生成配置
BACKEND_LIST=""
IFS=',' read -ra BACKENDS <<< "${BACKEND_SERVERS}"
for backend in "${BACKENDS[@]}"; do
    BACKEND_LIST="${BACKEND_LIST}    server ${backend};\n"
done

# 将动态生成的内容注入模板
export BACKEND_LIST
envsubst '${BACKEND_LIST}' < /tmp/upstream.conf.template > /etc/nginx/conf.d/upstream.conf
```

### 场景3：混合使用

```yaml name=docker-compose.yaml
services:
  nginx:
    image: nginx:1.25
    volumes:
      # nginx自动处理的模板
      - ./nginx/templates/:/etc/nginx/templates/
      # 手动处理的模板
      - ./templates/nginx.conf.template:/tmp/nginx.conf.template:ro
      - ./templates/ssl.conf.template:/tmp/ssl.conf.template:ro
      - ./docker-entrypoint.d/:/docker-entrypoint.d/:ro
    environment:
      - API_HOST=backend
      - API_PORT=3000
      - WORKER_PROCESSES=auto
      - WORKER_CONNECTIONS=1024
      - SSL_ENABLED=true
      - SSL_CERT_PATH=/etc/ssl/certs/server.crt
```

## 为什么选择手动envsubst的原因

### 1. 更大的灵活性
```bash
# 可以控制哪些变量被替换
envsubst '${API_HOST} ${API_PORT}' < template.conf > output.conf

# 而不是替换所有${}变量
envsubst < template.conf > output.conf
```

### 2. 复杂的逻辑处理
```bash name=docker-entrypoint.d/02-complex-config.sh
#!/bin/bash
set -e

# 根据环境动态选择模板
if [ "${ENVIRONMENT}" = "production" ]; then
    TEMPLATE_FILE="/tmp/nginx-prod.conf.template"
elif [ "${ENVIRONMENT}" = "staging" ]; then
    TEMPLATE_FILE="/tmp/nginx-staging.conf.template"
else
    TEMPLATE_FILE="/tmp/nginx-dev.conf.template"
fi

# 处理选定的模板
envsubst '${API_HOST} ${API_PORT}' < "${TEMPLATE_FILE}" > /etc/nginx/conf.d/default.conf
```

### 3. 处理主配置文件
nginx自动处理不会覆盖主配置文件 `/etc/nginx/nginx.conf`，如果需要模板化主配置，必须手动处理：

```bash
# 必须手动处理nginx.conf
envsubst '${WORKER_PROCESSES} ${WORKER_CONNECTIONS}' < /tmp/nginx.conf.template > /etc/nginx/nginx.conf
```

### 4. 配置验证
```bash name=docker-entrypoint.d/03-validate-config.sh
#!/bin/bash
set -e

# 处理配置
envsubst < /tmp/nginx.conf.template > /etc/nginx/nginx.conf

# 立即验证配置
if nginx -t; then
    echo "Nginx configuration is valid"
else
    echo "Nginx configuration is invalid, using fallback"
    cp /etc/nginx/nginx.conf.backup /etc/nginx/nginx.conf
    exit 1
fi
```

## 总结

**使用nginx自动处理的情况：**
- 简单的虚拟主机配置
- 模板文件可以放在 `/etc/nginx/templates/` 目录
- 不需要复杂的条件逻辑
- 输出路径符合nginx默认规则

**使用手动envsubst的情况：**
- 需要处理主配置文件 (`nginx.conf`)
- 模板文件在非标准路径
- 需要条件逻辑或复杂的生成规则
- 需要处理非nginx配置文件
- 需要在特定时机处理模板
- 需要配置验证和错误处理

在实际项目中，经常是两种方式结合使用，简单的配置让nginx自动处理，复杂的配置用`docker-entrypoint.d/`脚本手动处理。