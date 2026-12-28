#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
用法  ./release.sh <版本> [--dry-run | --push]
示例  ./release.sh 0.4 --dry-run
      ./release.sh 0.4 --push

默认只预览 Vault、MQTT 客户端和 Nginx 的发布目标。
--push 会构建并推送三个双架构镜像，同时更新 MQTT 客户端的远端 latest。
EOF
}

if [[ $# == 1 && ( $1 == -h || $1 == --help ) ]]; then
    usage
    exit 0
fi
if (( $# < 1 || $# > 2 )); then
    usage >&2
    exit 2
fi

version=$1
# Vault 和 Nginx 还会生成带 -arm64 后缀的本地标签，预留 6 个字符。
if [[ ! $version =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,121}$ ]]; then
    echo '请提供有效的镜像标签（最长 122 个字符），例如 0.4 或 v1.0-rc.1。' >&2
    exit 2
fi
mode=--dry-run
if (( $# == 2 )); then
    case "$2" in
        --dry-run|--push) mode=$2 ;;
        *) usage >&2; exit 2 ;;
    esac
fi

root=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# Compose 优先读取进程变量。隔离部署时导出的镜像设置，避免推送到旧仓库。
unset APP_IMAGE MQTT_CLIENT_IMAGE NGINX_IMAGE MARIADB_IMAGE MOSQUITTO_IMAGE
unset VAULT_APP_REPOSITORY MQTT_CLIENT_REPOSITORY VAULT_NGINX_REPOSITORY
unset VAULT_APP_TAG MQTT_CLIENT_TAG VAULT_NGINX_TAG
unset VAULT_PYTHON_IMAGE MQTT_SWIFT_IMAGE MQTT_RUNTIME_IMAGE NGINX_BASE_IMAGE

for dir in vault mqtt_client nginx; do
    printf '\n[%s] %s %s\n' "$dir" "$version" "$mode"
    "$root/$dir/build-multiarch.sh" --env-file "$root/.env.example" --tag "$version" "$mode" || {
        status=$?
        printf '%s 执行失败，已停止。\n' "$dir" >&2
        exit "$status"
    }
done
