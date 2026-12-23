# MariaDB 初始化

在项目根目录执行 `docker compose up -d`。只启动数据库并检查账号可用 `docker compose up -d db-init`。通过 `docker compose logs db-init` 和 `docker compose ps -a db-init` 检查结果，退出码 0 表示成功。单独重启 mariadb 不触发该任务。

- 在根目录 .env 设置 DB_ROOT_PASSWORD、DB_USER、DB_PASSWORD、DB_DATABASE、DB_DATABASE_IMAGE、DB_DATABASE_HOME_CLIMATE。兼容旧版 MARIADB_ROOT_PASSWORD，同时存在时优先使用它。已有库须使用现有密码。容器内部固定通过 mariadb:3306 连接，DATABASE_URL 自动处理。使用 Hub 旧镜像时注意密码保留字符限制，详见[部署手册](../Deployment%20Manual.md)。
- db-init 使用本地 socket 管理 MariaDB。缺少 DB_USER 对应的 '%' 账号时创建它，已有同名的其他 Host 账号保留。随后通过容器网络验证密码，创建缺少的库并为该账号授予三个库的全部库级权限，不授予全局权限。保留原有数据、密码与已有授权。账号或库名变更后旧账号、旧库和旧授权仍在。
- 若登录失败，请核对实际密码和 Host，修正配置后重新执行 `docker compose up -d db-init`。授权与建库可能部分完成，可重复执行。请勿删除 mariadb/data。
- db-init 只负责数据库和账号。空库在完整服务启动后可用 ./deploy.py local init-tables 补齐业务表。已有表的结构变更仍需执行各模块的迁移。升级已有部署前请先备份数据并确认 MariaDB 版本兼容，避免同时升级数据库主版本。
- 主 Compose 只使用所选模式的根目录环境文件。MQTT 客户端的 DB_USERNAME 和 DB_DATABASE 分别从 DB_USER 和 DB_DATABASE_HOME_CLIMATE 获取。

## 业务库备份和本地同步

两个入口都需要同版本的 `mariadb/backup-common.sh`，按仓库相对路径一起部署。两端均需安装 Bash、gzip 和 mariadb-dump（或 mysqldump），本地另需 mariadb、ssh 和 scp。参考根目录 db_password_example，在各自的 `$HOME/passwords/db_password` 中只填写本端需要的配置，权限设为 600。可通过环境变量 DB_PASSWORD_FILE 指定文件。

1. 先在服务器运行 `bash run_mariadb_backup_crontab.sh`。只备份 vault_db、image_db、home_db，压缩校验通过后发布 vault_business_时间戳.sql.gz。旧 all_databases 文件不参与下载或自动清理，可能含系统账号，请单独保管。
2. 暂停本地应用写入，确认本地账号有完整备份、导入和重建这三个库的权限，并留足空间。运行 `bash run_mariadb_sync_to_local.sh`。SSH 查询使用 SERVER_SSH_PORT，scp 和本地数据库客户端保留原有端口行为。
3. 正常导入会替换同名表及其数据，保留本地独有表。仅使用可信服务器生成的备份，格式校验不能审计任意 SQL。同步不是原子操作，导入出错或收到 INT、TERM、HUP 时，自动尝试删除并按快照重建三个业务库。回滚会覆盖同步期间的写入。
4. 快照保存在 LOCAL_BACKUP_DIR，默认 `$HOME/mariadb_sync_backups`，不自动删除。若数据库离线、断电或强制结束导致回滚未完成，确认目标实例和对应快照后执行 `mariadb -h 127.0.0.1 -u root -p < /实际路径/before_时间戳_进程号.sql`。恢复后检查数据，确认没有同步任务运行再清理遗留的 .lock 目录及临时文件。快照含业务数据，请妥善保管并定期清理。
