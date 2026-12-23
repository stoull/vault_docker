#!/usr/bin/env bash
set -euo pipefail
directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$directory/load_env.sh"
: "${MQTT_PASSWORD:?请配置 mqtt_client/.env 或导出 MQTT_PASSWORD}"
: "${DB_PASSWORD:?请配置 mqtt_client/.env 或导出 DB_PASSWORD}"
cd "$directory"
exec swift run "$@"
