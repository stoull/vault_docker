# 由两个 Bash 入口加载。配置文件只能来自可信来源。
umask 077
fail() { echo "错误: $*" >&2; exit 1; }

config_file=${DB_PASSWORD_FILE:-"$HOME/passwords/db_password"}
[[ -r "$config_file" ]] || fail "无法读取 $config_file"
source "$config_file"

databases=(vault_db image_db home_db)
if command -v mariadb-dump >/dev/null; then
    dump_tool=mariadb-dump
elif command -v mysqldump >/dev/null; then
    dump_tool=mysqldump
else
    fail "请安装 mariadb-dump 或 mysqldump"
fi

# 客户端配置采用双引号，保留密码中的空格、#、引号和反斜线。
client_option() {
    local value=$2
    [[ -n "$value" && "$value" != *$'\n'* && "$value" != *$'\r'* ]] || fail "无效配置项: $1"
    value=${value//\\/\\\\}
    value=${value//\"/\\\"}
    printf '%s="%s"\n' "$1" "$value"
}

write_client_config() {
    {
        echo '[client]'
        client_option host "$1"
        client_option user "$2"
        client_option password "$3"
        if [[ $# -eq 4 ]]; then client_option port "$4"; fi
    } > "$work/client.cnf"
}

dump_databases() {
    "$dump_tool" --defaults-file="$work/client.cnf" --single-transaction --quick \
        --skip-lock-tables --routines --triggers --events --hex-blob --dump-date \
        --databases "$@"
}

# 只识别本项目生成的标准 dump，防止误用旧全库备份或截断文件。
validate_dump() {
    LC_ALL=C awk -v expected="$2" '
        BEGIN {
            n = split(expected, db, " ")
            for (i=1; i<=n; i++) {
                headers["-- Current Database: `" db[i] "`"] = 1
                uses["USE `" db[i] "`;"] = 1
            }
        }
        /^-- Current Database: / { if (!($0 in headers)) exit 1 }
        /^USE / {
            if (!($0 in uses)) exit 1
            seen[$0] = 1
        }
        /^DROP DATABASE / { exit 1 }
        /^CREATE DATABASE / {
            if (++creates > n || !index($0, "`" db[creates] "`")) exit 1
        }
        NF { complete = ($0 ~ /^-- Dump completed on /) }
        END {
            if (!complete || creates != n) exit 1
            for (statement in uses) if (!(statement in seen)) exit 1
        }
    ' "$1"
}
