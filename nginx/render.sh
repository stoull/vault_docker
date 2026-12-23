#!/bin/sh
set -eu
src=${1:-/opt/vault-nginx}
out=${2:-/etc/nginx/conf.d}
: "${NGINX_HOST:?}" "${WEB_ROOT:?}" "${BACKEND_HOST:?}" "${BACKEND_PORT:?}"
: "${NGINX_PORT:?}" "${NGINX_VAULT_PORT:?}" "${NGINX_VAULT_IMAGE_PORT:?}" "${NGINX_VAULT_SMART_CLOCK_PORT:?}"
export NGINX_VAULT_SWIFT_PORT="${NGINX_VAULT_SWIFT_PORT:-8050}"
export MQTT_CLIENT_HOST="${MQTT_CLIENT_HOST:-mqtt_client}" MQTT_CLIENT_PORT="${MQTT_CLIENT_PORT:-8044}"

case "$NGINX_HOST" in
    *[!A-Za-z0-9.-]*) echo "Invalid NGINX_HOST" >&2; exit 1 ;;
esac
NGINX_HOST_REGEX=$(printf '%s' "$NGINX_HOST" | sed 's/\./\\./g')
export NGINX_HOST_REGEX

case "${NGINX_ENV:?}:${SSL_ENABLED:?}" in
    local:false)
        export SSL_LISTEN="" DEFAULT_NAMES="localhost 127.0.0.1"
        ;;
    production:true)
        : "${SSL_CERT_PATH:?}" "${SSL_KEY_PATH:?}"
        for file in "$SSL_CERT_PATH" "$SSL_KEY_PATH"; do
            if [ ! -f "$file" ] || [ ! -s "$file" ] || [ ! -r "$file" ]; then
                echo "Missing or unreadable TLS file: $file" >&2
                exit 1
            fi
        done
        export SSL_LISTEN=" ssl" DEFAULT_NAMES="$NGINX_HOST www.$NGINX_HOST localhost"
        ;;
    *)
        echo "Expected local with SSL_ENABLED=false or production with SSL_ENABLED=true" >&2
        exit 1 ;;
esac

# 只替换明确列出的模板变量，保留 Nginx 的 $host、$scheme 等运行时变量。
vars='$NGINX_HOST $DEFAULT_NAMES $WEB_ROOT $BACKEND_HOST $BACKEND_PORT $NGINX_PORT $NGINX_VAULT_PORT $NGINX_VAULT_IMAGE_PORT $NGINX_VAULT_SMART_CLOCK_PORT $NGINX_VAULT_SWIFT_PORT $MQTT_CLIENT_HOST $MQTT_CLIENT_PORT $SSL_LISTEN $SSL_CERT_PATH $SSL_KEY_PATH'
envdir="$src/environments/$NGINX_ENV"
# 先检查源模板，避免模板挂载为空时误用镜像默认站点或残留的旧配置。
require_template() {
    if [ ! -f "$1" ] || [ ! -r "$1" ] || [ ! -s "$1" ]; then
        echo "Missing or empty Nginx template: $1" >&2
        exit 1
    fi
}
for site in default vault smart_clock smart_clock_swift_backup vault.image; do
    require_template "$src/templates/$site.conf.template"
done
if [ "$NGINX_ENV" = production ]; then
    require_template "$envdir/ssl.conf.template"
fi
mkdir -p "$out/parts"
# 切换环境时清理上次由本脚本生成的 443 站点。
if [ "$NGINX_ENV" = local ]; then
    rm -f "$out/ssl.conf"
fi
for part in cors security proxy-cors; do
    envsubst '$NGINX_HOST $NGINX_HOST_REGEX' < "$envdir/$part.conf" > "$out/parts/$part.conf"
done
envsubst "$vars" < "$envdir/transport.conf.template" > "$out/parts/transport.conf"
for template in "$src"/templates/*.conf.template "$envdir"/ssl.conf.template; do
    [ -f "$template" ] || continue
    name=${template##*/}
    target="$out/${name%.template}"
    envsubst "$vars" < "$template" > "$target"
    if [ ! -s "$target" ]; then
        echo "Empty Nginx configuration: $target" >&2
        exit 1
    fi
done
echo "Rendered Nginx configuration ($NGINX_ENV)"
