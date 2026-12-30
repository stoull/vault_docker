#!/usr/bin/env bash
# 仅使用临时容器、独立内网和测试标识。无需生产凭据或本地数据库。
set -euo pipefail
cd "$(dirname "$0")"
image=${1:-vault_docker-mqtt-client:local}
network="mqtt-ingest-$$-$RANDOM"
password=$(openssl rand -hex 16)
containers=()

cleanup() {
    if [[ $? != 0 && -n ${client:-} ]]; then docker logs --tail 30 "$client" >&2 || true; fi
    for id in "${containers[@]}"; do docker rm -fv "$id" >/dev/null || true; done
    docker network rm "$network" >/dev/null
}
docker network create --internal "$network" >/dev/null
trap cleanup EXIT
start() {
    id=$(docker run -d --network "$network" --pull never "$@")
    containers+=("$id")
}
wait_for() {
    for ((i=0; i<60; i++)); do
        if "$@" 2>/dev/null; then return 0; fi
        sleep 0.5
    done
    echo "等待 $1 超时" >&2
    return 1
}

start --network-alias mariadb --tmpfs /var/lib/mysql -e MARIADB_DATABASE=home_db \
    -e MARIADB_USER=demo -e MARIADB_PASSWORD="$password" -e MARIADB_RANDOM_ROOT_PASSWORD=1 \
    mariadb:13.1.2 --default-time-zone=+08:00
db=$id
start --network-alias mosquitto --user 1883:1883 --entrypoint sh -e PW="$password" \
    eclipse-mosquitto:2.0.22-openssl -ec '
    mosquitto_passwd -b -c /tmp/pass demo "$PW"
    printf "listener 1883\npassword_file /tmp/pass\nallow_anonymous false\n" >/tmp/test.conf
    exec mosquitto -c /tmp/test.conf'
broker=$id

sql() {
    docker exec -i "$db" sh -ec 'MYSQL_PWD="$MARIADB_PASSWORD" mariadb -h127.0.0.1 -udemo -NB home_db'
}
db_ready() { [[ $(echo 'SELECT 1' | sql) == 1 ]]; }
wait_for db_ready
# 最小登记数据和目标表，沿用家庭库的 bigint、double 和 UTC datetime(6)。
sql <<'SQL'
CREATE TABLE location (id BIGINT PRIMARY KEY, parent_id BIGINT, code VARCHAR(128) UNIQUE);
CREATE TABLE sensor_type (id BIGINT PRIMARY KEY, code VARCHAR(128), name VARCHAR(255));
CREATE TABLE sensor (id BIGINT PRIMARY KEY, type BIGINT);
CREATE TABLE edge_device (id BIGINT PRIMARY KEY, location_id BIGINT, unique_id VARCHAR(255));
INSERT INTO location VALUES (2,NULL,'home'), (3,2,'livingroom');
INSERT INTO sensor_type VALUES (3,'dht22','DHT22'), (5,'sht30','SHT30');
INSERT INTO sensor VALUES (3,3), (8,5);
INSERT INTO edge_device VALUES (4,3,'020000ABCDEF'), (7,3,'020001ABCDEF');
CREATE TABLE environment_readings (
    id BIGINT AUTO_INCREMENT PRIMARY KEY, location_root_id BIGINT, location_id BIGINT,
    sensor_id BIGINT, sensor_type BIGINT, temperature DOUBLE, humidity DOUBLE,
    illuminance DOUBLE, pm25 DOUBLE, co2 DOUBLE, hcho DOUBLE, tvoc DOUBLE, pressure DOUBLE,
    smoke_gas DOUBLE, created_at DATETIME(6) NOT NULL, created_at_iso VARCHAR(255) NOT NULL,
    received_at DATETIME(6) NOT NULL
);
CREATE TABLE edge_device_metric (
    id BIGINT AUTO_INCREMENT PRIMARY KEY, location_root_id BIGINT, location_id BIGINT,
    device_id BIGINT, created_at_iso VARCHAR(255), `timestamp` DATETIME(6) NOT NULL,
    platform VARCHAR(255), os_version VARCHAR(255), cpu_frequency_mhz BIGINT, cpu_temperature DOUBLE,
    total_storage_bytes BIGINT, used_storage_bytes BIGINT, free_storage_bytes BIGINT, storage_usage_percent DOUBLE,
    total_memory_bytes BIGINT, used_memory_bytes BIGINT, free_memory_bytes BIGINT, memory_usage_percent DOUBLE,
    uptime_seconds BIGINT, reset_reason BIGINT NOT NULL, battery_level_percent DOUBLE,
    ip VARCHAR(255), mac VARCHAR(255), subnet VARCHAR(255), dns VARCHAR(255), gateway VARCHAR(255), rssi BIGINT
);
SQL

# 复现独立客户端仍配置旧主题的升级场景。
start -e DB_USERNAME=demo -e DB_PASSWORD="$password" -e MQTT_USERNAME=demo -e MQTT_PASSWORD="$password" \
    -e MQTT_TOPICS='test/updates,sensor/dht22/+/data,note/+/home' "$image"
client=$id
ready() { docker exec -i "$client" bash -s < mqtt-health.sh; }
wait_for ready
publish() {
    docker exec "$broker" sh -ec 'mosquitto_pub -h 127.0.0.1 -u demo -P "$PW" -q 1 -t "$1" -m "$2"' \
        publish "home/livingroom/env/esp32c3_ABCDEF/$1" "$2"
}
for attempt in 1 2; do
    publish state '{"sensor_type":"dht22","sensor_id":3,"temperature":17.70,"humidity":69.40,"created_at":"2026-12-30T14:59:33+08:00"}'
    publish state '{"sensor_type":"sht30","sensor_id":8,"temperature":17.59,"humidity":68.49,"created_at":"2026-12-30T14:59:33+08:00"}'
    publish metrics '{"unique_id":"020000ABCDEF","platform":"esp32c3","os_version":"5.5.3","cpu_frequency_mhz":160,"cpu_temperature":"","total_storage_bytes":4194304,"used_storage_bytes":152484,"free_storage_bytes":4041820,"storage_usage_percent":3.6355018615722656,"total_memory_bytes":247256,"used_memory_bytes":152484,"free_memory_bytes":94772,"memory_usage_percent":61.670494079589844,"uptime_seconds":595093,"reset_reason":0,"ip":"192.0.2.15","subnet":"255.255.255.0","gateway":"192.0.2.1","dns":"192.0.2.1","rssi":"-50","mac":"02:00:00:AB:CD:EF","created_at":"2026-12-30T14:59:33+08:00"}'
done
publish state '{"sensor_type":"sht30","sensor_id":3,"temperature":10,"created_at":"2026-12-30T15:00:00+08:00"}'
publish metrics '{"unique_id":"ABCDEF","reset_reason":0,"created_at":"2026-12-30T15:00:00+08:00"}'
publish state 'bad-json'
processed() { [[ $(docker logs "$client" | grep -Ec '环境数据已写入|跳过重复采样|原文已保存到') -ge 9 ]]; }
wait_for processed

result=$(sql <<'SQL'
SET @iso='2026-12-30T14:59:33+08:00', @utc='2026-12-30 06:59:33';
SELECT COUNT(*) FROM environment_readings;
SELECT COUNT(DISTINCT sensor_id) FROM environment_readings WHERE location_root_id=2 AND location_id=3
    AND created_at=@utc AND created_at_iso=@iso AND received_at IS NOT NULL AND co2 IS NULL
    AND ((sensor_id=3 AND sensor_type=3 AND temperature=17.7 AND humidity=69.4)
      OR (sensor_id=8 AND sensor_type=5 AND temperature=17.59 AND humidity=68.49));
SELECT COUNT(*) FROM edge_device_metric;
SELECT COUNT(*) FROM edge_device_metric WHERE location_root_id=2 AND location_id=3 AND device_id=4
    AND `timestamp`=@utc AND created_at_iso=@iso AND platform='esp32c3' AND os_version='5.5.3'
    AND cpu_frequency_mhz=160 AND cpu_temperature IS NULL AND battery_level_percent IS NULL
    AND total_storage_bytes=4194304 AND used_storage_bytes=152484 AND free_storage_bytes=4041820
    AND total_memory_bytes=247256 AND used_memory_bytes=152484 AND free_memory_bytes=94772
    AND ABS(storage_usage_percent-3.6355018615722656)<1e-10 AND ABS(memory_usage_percent-61.670494079589844)<1e-10
    AND uptime_seconds=595093 AND reset_reason=0 AND rssi=-50 AND mac='02:00:00:AB:CD:EF'
    AND ip='192.0.2.15' AND gateway='192.0.2.1' AND dns='192.0.2.1' AND subnet='255.255.255.0';
SELECT COUNT(*) FROM mqtt_messages;
SELECT COUNT(*) FROM mqtt_messages WHERE topic='home/livingroom/env/esp32c3_ABCDEF/state' AND payload='bad-json';
SQL
)
[[ $result == $'2\n2\n1\n1\n3\n1' ]] || { echo "行数与预期不符：$result" >&2; exit 1; }
[[ $(docker logs "$client" | grep -c '跳过重复采样') == 3 ]]
echo '通过：两条传感器读数、一条设备指标、三条重复跳过、三条异常原文回退。'
