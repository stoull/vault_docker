# Swift MQTT Server Application

一个使用 Swift 编写的服务器端应用，用于订阅 MQTT broker 的消息并将其存储到 MariaDB 数据库。

## 功能特性

- ✅ 连接到 MQTT Broker 并订阅主题
- ✅ 接收和处理 MQTT 消息
- ✅ 将消息持久化到 MariaDB 数据库
- ✅ 异步处理，高性能
- ✅ 完整的日志记录

## 环境要求

- Swift 5.9+
- macOS 13+ 或 Linux
- MariaDB 10.5+ 或 MySQL 8.0+
- MQTT Broker (例如: Mosquitto, EMQX)

## Compose 部署

在仓库根目录按 [部署手册](../Vault部署与调试手册.md) 准备根目录环境文件，执行 `./deploy.py local up` 或 `./deploy.py production up`。主 Compose 不读取此目录的 .env。客户端使用家庭数据库和内置 Broker，等待数据库、日志卷及 Broker 就绪后启动。

本地镜像提供 `GET /health`，默认宿主机地址为 `http://127.0.0.1:8044/health`。订阅成功且数据库健康时返回 200。Hub 0.1 镜像使用单独的兼容探针，查看 `./deploy.py production ps`。

## 环境数据

Compose 在已有 `MQTT_TOPICS` 后追加 `MQTT_ENV_TOPICS`。独立运行时，Swift 也会在旧主题列表后追加以下两个默认主题并去重。独立运行可用 `MQTT_ENV_TOPICS` 替换默认列表，设为空字符串时仅订阅 `MQTT_TOPICS`。

| 主题 | 处理 |
| --- | --- |
| `home/+/env/+/state` | 从主题取地点编码，用 JSON 的 `sensor_id` 和登记类型解析传感器，将带有效采集时间的环境读数写入 `environment_readings`。同一设备可在相同时间上报多个传感器。 |
| `home/+/env/+/metrics` | 按地点和完整 `unique_id` 查找设备，缺少标识时仅接受数字设备编号。将带 `created_at` 和 `reset_reason` 的设备运行指标写入 `edge_device_metric`。 |

沿用 0.3 的家庭库结构和登记数据。部署到空库时先恢复包含 `location`、`sensor`、`sensor_type`、`edge_device` 和以上两张目标表的备份。客户端不会猜测外键或自动补登记信息。

例如同一设备在 `2026-12-30T14:59:33+08:00` 上报 DHT22 和 SHT30 时，两个 `sensor_id` 各生成一行。采集时间按 UTC 写入 `created_at` 或 `timestamp`，即 `2026-12-30 06:59:33`，原始时间保存在 `created_at_iso`。指标中的空 `cpu_temperature` 存为 SQL `NULL`，字符串 `"-50"` 存为整数 RSSI，`reset_reason=0` 也是有效值。

### 核对订阅和写入

本机已有数据库和 Broker 时，在仓库根目录运行以下命令。修改源码或订阅配置后需重建客户端容器，单独重启会继续使用原镜像和环境变量。

```bash
docker compose up -d --build --no-deps --wait mqtt_client
docker compose logs --tail 50 -f mqtt_client
```

先核对「已订阅主题」包含两个环境主题，再看每次上报的结果。

| 日志 | 含义 |
| --- | --- |
| 环境数据已写入 | 日志列出实际写入的表、位置、传感器或设备编号以及 UTC 时间。 |
| 跳过重复采样 | 单个客户端按地点、传感器和采集时间对读数去重，按设备和采集时间对指标去重。 |
| 原文已保存到 mqtt_messages | 对环境主题，检查前面的格式、登记映射或 SQL 错误。此条未写入目标表。 |

生产环境的原版 0.4 不支持这两种消息。离线包 0.4.1 已支持写入，以上分项日志需要从更新后的源码构建镜像。生产镜像配置见[镜像版本管理](../Vault部署与调试手册.md#镜像版本管理)。

在服务器项目根目录执行 `sudo python3 deploy/mqtt-samples.py` 可分别等待一条实时消息，默认超时 420 秒。加 `--include-retained` 允许查看历史保留消息。脚本隐藏设备和网络标识。收到消息只能证明 Broker 可以转发，仍需核对入库结果。

## 独立运行 Swift

脱离 Compose 时，复制 [独立运行示例](.env.example) 为本目录的 `.env`，填写可访问的连接地址、账号和密码，再运行 `./run.sh`。也可用 `MQTT_ENV_FILE=/path/to/client.env ./run.sh` 指定配置。每行填写一个 `KEY=value`，不会展开变量或执行 shell 命令，已有进程变量优先。直接用 `swift run` 时请自行导出进程变量。

## 数据库结构

```sql
CREATE TABLE mqtt_messages (
    id INT AUTO_INCREMENT PRIMARY KEY,
    topic VARCHAR(255) NOT NULL,
    payload TEXT NOT NULL,
    received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_topic (topic),
    INDEX idx_received_at (received_at)
);
```

## 测试

在仓库根目录执行[环境消息集成测试](../deploy/test-mqtt-ingest.sh)。测试使用独立的 Docker 内网、临时 MariaDB 和带认证的 Mosquitto，验证两路读数、设备指标、重发去重及无效消息回退。不会向已部署的 Broker 发布消息。需本机已有 `mariadb:13.1.2` 和 `eclipse-mosquitto:2.0.22-openssl` 镜像。

```bash
docker compose build mqtt_client
bash deploy/test-mqtt-ingest.sh vault_docker-mqtt-client:local
```

## 生产部署

### 使用 systemd (Linux)

创建服务文件 `/etc/systemd/system/mqtt-server.service`:

```ini
[Unit]
Description=Swift MQTT Server
After=network. target mariadb.service

[Service]
Type=simple
User=your-user
WorkingDirectory=/path/to/MQTTServerApp
ExecStart=/path/to/MQTTServerApp/. build/release/MQTTServerApp
Restart=always

[Install]
WantedBy=multi-user.target
```

启动服务：

```bash
sudo systemctl enable mqtt-server
sudo systemctl start mqtt-server
sudo systemctl status mqtt-server
```

## 许可证

MIT License


Swift Command Line

```
# 清理之前的构建
swift package clean

# 更新依赖
swift package update

# 构建
swift build

# 运行
swift run
```
