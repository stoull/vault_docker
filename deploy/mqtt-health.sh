#!/usr/bin/env bash
set -euo pipefail

# 新镜像在所有 SUBACK 成功后才开放 HTTP，并持续检查数据库和 MQTT 连接。
if [[ -f /app/.http-health ]]; then
    if [[ ${1:-} == run ]]; then exec ./MQTTServerApp; fi
    exec 3<>/dev/tcp/127.0.0.1/8044
    printf 'GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n' >&3
    read -r -t 3 protocol code message <&3
    [[ "$code" == 200 ]]
    exit
fi

# Docker Hub 0.1 没有 HTTP 服务，且断线后进程可能一直存活。
connected() {
    awk -v db="$DB_PORT" -v broker="$MQTT_PORT" '
        $4 == "01" {split($3, remote, ":"); ports[remote[2]] = 1}
        END {exit !(ports[sprintf("%04X", db)] && ports[sprintf("%04X", broker)])}
    ' /proc/net/tcp /proc/net/tcp6
}
if [[ ${1:-} != run ]]; then
    [[ -f /tmp/subscribed ]] && connected || {
        echo "未完成订阅或连接已断开，请核对账号、主题与 /app/logs/server.log"
        exit 1
    }
    exit
fi

# 只检查本次启动新增的日志，避免沿用旧订阅记录。
log=/app/logs/server.log
rm -f /tmp/subscribed
touch "$log"
first=$(( $(wc -c < "$log") + 1 ))
./MQTTServerApp &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null || true; wait "$pid" || true; exit 0' TERM INT
failures=0
while kill -0 "$pid" 2>/dev/null; do
    sleep 5
    if [[ ! -f /tmp/subscribed ]] && tail -c "+$first" "$log" | grep -F '已订阅主题' >/dev/null; then
        touch /tmp/subscribed
        echo "MQTT 订阅已就绪"
    fi
    if [[ -f /tmp/subscribed ]] && connected; then
        failures=0
    else
        failures=$((failures+1))
        if (( failures >= 6 )); then
            echo "MQTT 订阅或连接持续异常，退出以重新连接。请检查 /app/logs/server.log" >&2
            kill -TERM "$pid" 2>/dev/null || true
            exit 1
        fi
    fi
done
wait "$pid"
