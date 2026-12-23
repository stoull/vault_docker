#!/bin/bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/mariadb/backup-common.sh"

: "${SERVER_USER:?}" "${SERVER_IP:?}" "${SERVER_SSH_PORT:?}" "${SERVER_BACKUP_PATH:?}"
[[ $SERVER_BACKUP_PATH =~ ^/[a-zA-Z0-9_./-]+$ ]] || fail "请使用不含空格的绝对备份目录"
remote="$SERVER_USER@$SERVER_IP"
latest=$(ssh -p "$SERVER_SSH_PORT" "$remote" \
    "cd '$SERVER_BACKUP_PATH' && ls -1t vault_business_*.sql.gz 2>/dev/null | head -1")
[[ $latest =~ ^vault_business_[0-9]{8}_[0-9]{6}\.sql\.gz$ ]] || fail "未找到业务库备份，请先运行新版服务器备份脚本"

snapshot_dir=${LOCAL_BACKUP_DIR:-"$HOME/mariadb_sync_backups"}
mkdir -p "$snapshot_dir"
work=$(mktemp -d "$snapshot_dir/.sync.XXXXXXXX")
lock="$snapshot_dir/.lock"
locked=0
restoring=0
client() { mariadb --defaults-file="$work/client.cnf" --binary-mode "$@"; }

cleanup() {
    local status=$?
    trap - EXIT
    trap '' INT TERM HUP
    if [[ $restoring == 1 ]]; then
        echo "导入中断，正在从本地快照恢复..." >&2
        if client < "$snapshot"; then
            echo "已回滚本地业务库" >&2
        else
            echo "自动回滚失败，请停止写入并手动恢复: $snapshot" >&2
        fi
        status=1
    fi
    rm -rf -- "$work"
    if [[ $locked == 1 ]]; then rmdir "$lock"; fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
mkdir "$lock" || fail "同步任务正在运行或存在遗留锁: $lock"
locked=1
write_client_config "${LOCAL_DB_HOST:?}" "${LOCAL_DB_USER:?}" "${LOCAL_DB_PASS:?}"

echo "下载 $latest"
scp "$remote:${SERVER_BACKUP_PATH%/}/$latest" "$work/remote.sql.gz"
gzip -dc "$work/remote.sql.gz" > "$work/remote.sql"
validate_dump "$work/remote.sql" "${databases[*]}" || fail "备份格式错误、包含其他库或文件不完整"

# MariaDB DDL 不能整体回滚。保存可独立执行的快照，包括原来不存在的库。
present=$(client -N -B -e "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA
    WHERE SCHEMA_NAME IN ('vault_db','image_db','home_db') ORDER BY SCHEMA_NAME")
existing=()
while IFS= read -r db; do
    if [[ -n $db ]]; then existing+=("$db"); fi
done <<< "$present"
{
    echo 'SET FOREIGN_KEY_CHECKS=0;'
    for db in "${databases[@]}"; do printf 'DROP DATABASE IF EXISTS `%s`;\n' "$db"; done
    echo 'SET FOREIGN_KEY_CHECKS=1;'
} > "$work/rollback.sql"
if [[ -n $present ]]; then
    dump_databases "${existing[@]}" > "$work/local.sql"
    validate_dump "$work/local.sql" "${existing[*]}" || fail "本地快照校验失败，取消同步"
    cat "$work/local.sql" >> "$work/rollback.sql"
fi
snapshot="$snapshot_dir/before_$(date +%Y%m%d_%H%M%S)_$$.sql"
mv "$work/rollback.sql" "$snapshot"
echo "本地恢复快照: $snapshot"

# 常规导入只替换 dump 中的对象。仅在失败回滚时才按快照重建业务库。
restoring=1
client < "$work/remote.sql"
restoring=0
echo "业务库同步完成"
