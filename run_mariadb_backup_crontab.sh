#!/bin/bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/mariadb/backup-common.sh"

backup_dir=${SERVER_BACKUP_PATH:-"$HOME/mariadb_backups"}
mkdir -p "$backup_dir"
work=$(mktemp -d "$backup_dir/.backup.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
trap 'exit 1' INT TERM HUP
write_client_config "${DB_HOST:?}" "${DB_USER:?}" "${DB_PASSWORD:?}" "${DB_PORT:?}"

# 在同一文件系统完成压缩和校验后再发布，避免同步脚本下载尚未完成的文件。
target="$backup_dir/vault_business_$(date +%Y%m%d_%H%M%S).sql.gz"
dump_databases "${databases[@]}" > "$work/business.sql"
validate_dump "$work/business.sql" "${databases[*]}" || fail "备份缺少业务库或未正常结束"
gzip "$work/business.sql"
gzip -t "$work/business.sql.gz"
mv "$work/business.sql.gz" "$target"
find "$backup_dir" -type f -name 'vault_business_*.sql.gz' -mtime +4 -delete
echo "备份完成: $target"
