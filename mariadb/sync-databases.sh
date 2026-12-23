#!/usr/bin/env bash
# Compose 一次性任务。通过共享的本地 socket 管理数据库，无需开放远程 root。
set -euo pipefail
: "${MARIADB_ROOT_PASSWORD:?}" "${DB_PASSWORD:?}" "${DB_USER:?}"
databases=("${DB_DATABASE:?}" "${DB_DATABASE_IMAGE:?}" "${DB_DATABASE_HOME_CLIMATE:?}")
export LC_ALL=C
if [[ ! $DB_USER =~ ^[a-zA-Z0-9_-]{1,80}$ || ${DB_USER,,} == root ]]; then
    echo "请指定普通 DB_USER，仅支持英文、数字、下划线和短横线" >&2
    exit 1
fi
for db in "${databases[@]}"; do
    [[ $db =~ ^[a-zA-Z0-9_-]{1,64}$ ]] || { echo "数据库名不合法" >&2; exit 1; }
    case ${db,,} in
        mysql|sys|performance_schema|information_schema) echo "不能使用系统库" >&2; exit 1 ;;
    esac
done

admin() {
    MYSQL_PWD="$MARIADB_ROOT_PASSWORD" mariadb --protocol=socket --user=root --batch --skip-column-names
}
as_app() {
    MYSQL_PWD="$DB_PASSWORD" mariadb --protocol=tcp --host=mariadb --user="$DB_USER" "$@" -e 'SELECT 1' >/dev/null
}

account_count=$(admin <<<"SELECT COUNT(*) FROM mysql.user WHERE User='$DB_USER' AND Host='%'")
if [[ $account_count == 0 ]]; then
    # 禁用反斜线转义，单引号加倍。禁止客户端解析密码中的反斜线命令。
    password=${DB_PASSWORD//\'/\'\'}
    MYSQL_PWD="$MARIADB_ROOT_PASSWORD" mariadb --protocol=socket --user=root --binary-mode <<SQL
SET SESSION sql_mode='NO_BACKSLASH_ESCAPES';
CREATE USER IF NOT EXISTS '$DB_USER'@'%' IDENTIFIED BY '$password';
SQL
fi
# 先检查应用实际登录，避免在密码不符时给旧账号追加授权。
as_app || { echo "应用登录失败，请核对已有账号的密码及 Host。未重置密码。" >&2; exit 1; }

for db in "${databases[@]}"; do
    # GRANT 中下划线是通配符，需要转义以精确限定到指定库。
    grant_db=${db//_/\\_}
    admin <<SQL
CREATE DATABASE IF NOT EXISTS \`$db\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
GRANT ALL PRIVILEGES ON \`$grant_db\`.* TO '$DB_USER'@'%';
SQL
    as_app --database="$db"
done
echo "MariaDB 应用账号和三个数据库已就绪"
