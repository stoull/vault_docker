#!/usr/bin/env bash
set -euo pipefail

# 只调整新建目录和专用日志卷的顶层，绝不递归修改宿主机文件。
prepare() {
    local path=$1 uid=$2
    if [[ -L "$path" || ( -e "$path" && ! -d "$path" ) ]]; then
        echo "请检查挂载，要求普通目录且不能是符号链接: $path" >&2
        exit 1
    fi
    if [[ ! -d "$path" ]]; then
        install -d -m 0755 -o "$uid" -g "$uid" "$path"
    elif [[ "$path" == /app/logs ]]; then
        chown "$uid:$uid" "$path"
    fi
    if ! gosu "$uid:$uid" test -w "$path" || ! gosu "$uid:$uid" test -x "$path"; then
        echo "请授予 UID $uid 对 $path 的写入和进入权限，检查 SHARED_DATA_PATH、ACL 和只读挂载。" >&2
        exit 1
    fi
}

prepare /app/shared_data/image 1000
if [[ -L /app/shared_data/uploads || -L /app/shared_data/uploads/image ]]; then
    echo "请检查 SHARED_DATA_PATH，uploads 不能是符号链接" >&2
    exit 1
fi
# 兼容 Nginx 的旧静态图片目录，无需给它写权限。
mkdir -p /app/shared_data/uploads/image
prepare /app/logs 1100
echo "Vault 图片目录和 MQTT 日志卷已就绪"
