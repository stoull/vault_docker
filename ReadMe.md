# Vault Docker

完整流程见 [Vault 部署与调试手册](Vault部署与调试手册.md)。Compose 配置集中在项目根目录，参考 [.env.example](.env.example)。已有实例先核对凭据、数据库版本和端口绑定。

发布新版请看[镜像构建与服务器升级手册](镜像构建与服务器升级手册.md)，其中包括 Docker Hub 推送、旧库迁移、服务验收与回滚步骤。

旧版升级前请[生成新的图片分类授权码](Vault部署与调试手册.md#图片分类授权码)并同步客户端。新实例的 `./deploy.py production init` 会自动生成 `IMAGE_SERVICE_AUTH_CODE`。

可选服务 `weather_getter` 复用 Vault 镜像，默认关闭。启用前请按[天气采集](Vault部署与调试手册.md#天气采集)迁移密钥和地点，停用原有宿主机 cron。

智能时钟客户端可参考[重要天气提示接口接入指南](vault/app/blueprints/smart_clock/WEATHER_TIPS_API.md)，或导入 [OpenAPI 文件](vault/app/blueprints/smart_clock/weather_tips.openapi.yaml)。服务端配置见[天气提示服务](vault/app/blueprints/smart_clock/WEATHER_TIPS.md)。

在构建机用 [`./release.sh 0.4 --dry-run`](release.sh) 预览三个自建镜像。将 `0.4` 换成本次版本，确认后用 `./release.sh 0.4 --push` 构建并推送。MQTT 客户端还会更新远端 `latest`。服务器按[镜像版本管理](Vault部署与调试手册.md#镜像版本管理)单独设置版本，用 `./deploy.py production images` 核对。

## 本地调试

```sh
./deploy.py local init     # 已有 .env 时跳过
./deploy.py local up
./deploy.py local ps
```

本地构建三个项目镜像，不推送。新库可在启动成功后运行 `./deploy.py local init-tables`。

## 生产部署

```sh
./deploy.py production init   # 仅新实例执行
# 填写 .env.production.local 的域名和凭据，准备 Nginx 和 MQTT 证书
./deploy.py production check
./deploy.py production up
./deploy.py production ps
```

生产拉取 Docker Hub 镜像。切换模式时不要让两套数据库容器共用同一个数据目录。详见 [Nginx 模板维护](nginx/ReadMe.md)、[数据库初始化与备份](mariadb/README.md) 和 [MQTT 账号](mosquitto/README.md)。

**生产入口默认双栈，容器间继续走 IPv4。** 未设置 `NGINX_BIND_IP`、`MQTTS_BIND_IP` 时，Docker 默认同时发布 Nginx 和 MQTT TLS/WSS 的 IPv4、IPv6 端口。显式设置 `0.0.0.0` 则该组仅发布 IPv4。升级前核对 IPv6 防火墙，外网验证通过后再加 AAAA 记录。详见[生产入口双栈](Vault部署与调试手册.md#生产入口双栈)。

---

## 历史笔记

以下为单独运行 MariaDB 的背景资料，完整项目请以上面的 Compose 部署流程为准。

在使用Docker部署MariaDB时，通过挂载这三个文件夹是业界最佳实践，可以实现数据持久化、配置自定义和初始化自动化。下面详细解释这三个文件夹的作用：

## 1. `~/mariadb/data` - 数据目录

**作用：存储数据库的实际数据文件**

这是**最重要**的挂载目录，用于数据持久化。

- **包含内容：**
  - 数据库表结构和数据文件（.frm, .ibd文件）
  - 系统表（mysql、information_schema等）
  - 二进制日志（binlog）
  - 事务日志（redo/undo logs）
  - 用户账户和权限信息

- **为什么需要挂载：**
  - 如果容器被删除，这个目录中的数据会保留
  - 方便备份和恢复（直接备份这个文件夹）
  - 支持容器迁移（在新容器中挂载相同的数据目录）

- **如果没有挂载：**
  - 数据将存储在容器内部，容器删除后所有数据丢失
  - 无法进行有效的数据管理

## 2. `~/mariadb/config` - 配置目录

**作用：存放MariaDB的自定义配置文件**

- **包含内容：**
  - `my.cnf` 或 `*.cnf` 配置文件
  - 自定义字符集、时区、缓冲池大小等设置
  - 性能调优参数
  - 安全相关配置

- **典型配置文件示例：**

```ini
# ~/mariadb/config/my.cnf
[mysqld]
character-set-server = utf8mb4
collation-server = utf8mb4_unicode_ci
default-time-zone = '+08:00'
innodb_buffer_pool_size = 1G
max_connections = 200

[client]
default-character-set = utf8mb4
```

- **为什么需要挂载：**
  - 覆盖默认配置，适应特定需求
  - 便于版本控制和配置管理
  - 无需重新构建镜像即可修改配置

## 3. `~/mariadb/initdb` - 初始化脚本目录

**作用：存放数据库首次启动时执行的初始化脚本**

- **包含内容：**
  - `.sql` 文件：SQL脚本
  - `.sh` 文件：Shell脚本
  - 按文件名顺序执行（字母顺序）

- **典型用途：**
  - 创建业务数据库和用户
  - 初始化表结构和基础数据
  - 设置存储过程、函数、触发器
  - 导入初始数据

- **示例初始化脚本：**

```sql
-- ~/mariadb/initdb/01-create-databases.sql
CREATE DATABASE IF NOT EXISTS myapp;
CREATE USER 'appuser'@'%' IDENTIFIED BY 'securepassword';
GRANT ALL PRIVILEGES ON myapp.* TO 'appuser'@'%';

-- ~/mariadb/initdb/02-create-tables.sql
USE myapp;
CREATE TABLE users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(50) NOT NULL,
    email VARCHAR(100) NOT NULL
);
```

## 完整的Docker运行示例

```bash
# 创建目录结构
mkdir -p ~/mariadb/{data,config,initdb}

# 创建自定义配置文件
cat > ~/mariadb/config/my.cnf << EOF
[mysqld]
character-set-server = utf8mb4
collation-server = utf8mb4_unicode_ci
default-time-zone = '+08:00'

[client]
default-character-set = utf8mb4
EOF

# 创建初始化脚本
cat > ~/mariadb/initdb/01-init.sql << EOF
CREATE DATABASE IF NOT EXISTS myapp;
CREATE USER 'appuser'@'%' IDENTIFIED BY 'mypassword';
GRANT ALL PRIVILEGES ON myapp.* TO 'appuser'@'%';
FLUSH PRIVILEGES;
EOF

# 运行容器
docker run -d \
  --name mariadb \
  -p 3306:3306 \
  -v ~/mariadb/data:/var/lib/mysql \
  -v ~/mariadb/config:/etc/mysql/conf.d \
  -v ~/mariadb/initdb:/docker-entrypoint-initdb.d \
  -e MYSQL_ROOT_PASSWORD=myrootpassword \
  mariadb:latest
```

## 工作流程总结

1. **首次启动时：**
   - 检查 `/var/lib/mysql` 是否为空
   - 如果为空，初始化系统数据库
   - 执行 `/docker-entrypoint-initdb.d/` 下的所有脚本
   - 启动MariaDB服务

2. **后续启动时：**
   - 检测到数据目录已有数据，跳过初始化
   - 直接启动服务，保留所有数据

3. **配置加载：**
   - 容器启动时自动加载 `/etc/mysql/conf.d/` 下的配置文件

这种三目录分离的设计确保了数据安全、配置灵活和部署自动化，是生产环境部署的推荐做法。
