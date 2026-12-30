#!/usr/bin/env bash
# 供 run.sh 或 source 加载。只接受 Swift 实际读取的字段，保留进程环境中的覆盖值。
load_mqtt_environment() {
    local file="${MQTT_ENV_FILE:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/.env}"
    local line key value
    if [[ ! -f "$file" ]]; then
        [[ -z ${MQTT_ENV_FILE:-} ]] && return 0
        echo "找不到 MQTT_ENV_FILE 指定的文件" >&2
        return 1
    fi
    while IFS= read -r line || [[ -n "$line" ]]; do
        line=${line%$'\r'}
        [[ "$line" =~ ^[[:space:]]*(#|$) ]] && continue
        key=${line%%=*}
        case "$key" in
            MQTT_HOST|MQTT_PORT|MQTT_USERNAME|MQTT_PASSWORD|MQTT_CLIENT_ID|MQTT_TOPIC|MQTT_TOPICS|MQTT_ENV_TOPICS|MQTT_USE_SSL|MQTT_KEEP_ALIVE|DB_HOST|DB_PORT|DB_USERNAME|DB_PASSWORD|DB_DATABASE|LOG_STDOUT) ;;
            *) echo "请检查 MQTT 环境文件中的变量名" >&2; return 1 ;;
        esac
        [[ "$line" == *=* ]] || { echo "请使用 KEY=value 格式" >&2; return 1; }
        [[ -z ${!key+x} ]] || continue
        value=${line#*=}
        if [[ "$value" == \'*\' || "$value" == \"*\" ]]; then
            value=${value:1:${#value}-2}
        elif [[ "$value" == '${'*'}' ]]; then
            echo "$key 不能直接使用 Compose 占位符，请填入实际值或导出同名环境变量" >&2
            return 1
        fi
        export "$key=$value"
    done < "$file"
}

load_mqtt_environment
