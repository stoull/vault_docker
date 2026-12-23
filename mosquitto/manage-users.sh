#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
compose=(./deploy.py "${DEPLOY_MODE:-local}" compose)
if [[ ${DEPLOY_MODE:-} == standalone ]]; then
    compose=(docker compose --env-file "${DEPLOY_ENV_FILE:-.env}" -f mosquitto/docker-compose.yml)
elif [[ -n ${DEPLOY_ENV_FILE:-} ]]; then
    compose=(./deploy.py --env-file "$DEPLOY_ENV_FILE" "${DEPLOY_MODE:-local}" compose)
fi
passwd=/mosquitto/config/passwd
case "${1:-}" in
    create)
        : "${2:?请指定用户名}"
        if [[ $# == 2 ]]; then
            "${compose[@]}" exec mosquitto mosquitto_passwd "$passwd" "$2"
        else
            # 兼容旧命令，推荐省略密码，改为交互输入。
            "${compose[@]}" exec -T mosquitto mosquitto_passwd -b "$passwd" "$2" "$3"
        fi
        ;;
    delete)
        "${compose[@]}" exec -T mosquitto mosquitto_passwd -D "$passwd" "${2:?请指定用户名}"
        ;;
    list)
        "${compose[@]}" exec -T mosquitto cut -d: -f1 "$passwd"
        exit
        ;;
    reload) ;;
    *) echo "用法: $0 create 用户名 | delete 用户名 | list | reload" >&2; exit 1 ;;
esac
"${compose[@]}" exec -T mosquitto chown mosquitto:mosquitto "$passwd"
"${compose[@]}" kill -s HUP mosquitto
