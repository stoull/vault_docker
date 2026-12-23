#!/bin/sh
set -eu
base=/mosquitto
passwd="$base/config/passwd"
conf="$base/config/mosquitto.conf"

fail() { echo "Mosquitto: $*" >&2; exit 1; }

# 主项目覆盖镜像会递归 chown /mosquitto 的入口，只修正明确的写入位置。
for path in "$base/data" "$base/log" "$base/data/mosquitto.db" "$base/log/mosquitto.log"; do
    [ ! -L "$path" ] || fail "请检查符号链接: $path"
    if [ -e "$path" ]; then
        chown mosquitto:mosquitto "$path" || fail "请授予 UID 1883 写入权限: $path"
    fi
done

# 曾经使用单文件挂载时，Docker 可能在缺少文件时创建同名空目录。
[ ! -L "$passwd" ] || fail "passwd 不能是符号链接"
if [ -d "$passwd" ]; then
    rmdir "$passwd" || fail "passwd 目录非空或不可移除，已保留原内容"
fi
if [ -e "$passwd" ] && [ ! -f "$passwd" ]; then
    fail "passwd 必须是普通文件"
fi

if [ ! -s "$passwd" ]; then
    : "${MOSQUITTO_USERNAME:?缺少 MQTT 用户名}" "${MOSQUITTO_PASSWORD:?缺少 MQTT 密码}"
    case "$MOSQUITTO_USERNAME" in *:*) fail "用户名不能包含冒号" ;; esac
    for field in "$MOSQUITTO_USERNAME" "$MOSQUITTO_PASSWORD"; do
        case "$field" in
            [[:space:]]*|*[[:space:]]|*'
'*|*"$(printf '\r')"*) fail "凭据不能包含换行或首尾空白" ;;
        esac
    done
    # 仅转换内存中的新文件。-U 不能用于已有哈希文件。
    (
        umask 077
        work=$(mktemp -d /dev/shm/mqtt.XXXXXX)
        stage=
        trap 'rm -rf "$work"; if [ -n "$stage" ]; then rm -f "$stage"; fi' EXIT
        printf '%s:%s\n' "$MOSQUITTO_USERNAME" "$MOSQUITTO_PASSWORD" > "$work/passwd"
        mosquitto_passwd -U "$work/passwd"
        grep -q '^[^:]*:\$[67]\$' "$work/passwd" || fail "密码文件生成失败"
        stage=$(mktemp "$base/config/.passwd.XXXXXX")
        cat "$work/passwd" > "$stage"
        chmod 600 "$stage"
        chown mosquitto:mosquitto "$stage"
        mv "$stage" "$passwd"
    )
    echo "Mosquitto: 已生成密码文件"
else
    chown mosquitto:mosquitto "$passwd" || fail "请允许 UID 1883 读取 $passwd"
    chmod 600 "$passwd"
    echo "Mosquitto: 保留已有密码文件"
fi
unset MOSQUITTO_USERNAME MOSQUITTO_PASSWORD field

# 证书不全时禁止静默降级。仅允许本地全无证书时跳过两个 TLS 监听器。
# 只读宿主机证书。复制到内存目录以兼容仅 root 可读的 server.key。
certs=$base/certs
if [ -d /run/broker-certs ]; then
    certs=/run/broker-certs
fi
count=0
for file in ca.crt server.crt server.key; do
    if [ -e "$certs/$file" ]; then
        [ -f "$certs/$file" ] && [ -s "$certs/$file" ] || fail "证书文件无效: $file"
        if [ "$certs" != "$base/certs" ]; then
            cp "$certs/$file" "$base/certs/$file"
            chown mosquitto:mosquitto "$base/certs/$file"
            chmod 600 "$base/certs/$file"
        fi
        count=$((count+1))
    fi
done
if [ "$count" -eq 0 ] && [ "${MOSQUITTO_REQUIRE_TLS:-true}" = false ]; then
    local_conf=$(mktemp /tmp/mosquitto.XXXXXX)
    awk '$1=="listener" {skip=($2==8883 || $2==9011)} !skip' "$conf" > "$local_conf"
    chown mosquitto:mosquitto "$local_conf"
    conf=$local_conf
    echo "Mosquitto: 本地无证书，仅启用 MQTT 1883 和 WebSocket 9010"
elif [ "$count" -ne 3 ]; then
    fail "请提供 ca.crt、server.crt 和 server.key"
fi
# 初始化后 broker 会切换为 mosquitto 用户。
[ -s "$base/config/acl.conf" ] && [ -s "$conf" ] || fail "请检查 mosquitto.conf 与 acl.conf 挂载"
exec /usr/sbin/mosquitto -c "$conf"
