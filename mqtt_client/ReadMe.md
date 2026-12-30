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

Compose 在已有 `MQTT_TOPICS` 后追加 `MQTT_ENV_TOPICS`，客户端去除重复项。生产服务器需要加载从本次源码构建的镜像（本次离线包使用 `stoull/mqtt_client:0.4.1`），并在 `.env.production.local` 中设置 `MQTT_CLIENT_IMAGE`。原版 0.4 缺少以下处理逻辑。离线更新时使用 `sudo ./deploy.py production compose up -d --no-deps --no-build --pull never --wait mosquitto mqtt_client`。

| 主题 | 处理 |
| --- | --- |
| `home/+/env/+/state` | 从主题取地点编码，用 JSON 的 `sensor_id` 和登记类型解析传感器，将带有效采集时间的环境读数写入 `environment_readings`。同一设备可在相同时间上报多个传感器。 |
| `home/+/env/+/metrics` | 按地点和完整 `unique_id` 查找设备，缺少标识时仅接受数字设备编号。将带 `created_at` 和 `reset_reason` 的设备运行指标写入 `edge_device_metric`。 |

沿用 0.3 的家庭库结构和登记数据。部署到空库时先恢复包含 `location`、`sensor`、`sensor_type`、`edge_device` 和以上两张目标表的备份。客户端不会猜测外键或自动补登记信息。缺失映射、格式错误和写入异常会记录日志并尝试在 `mqtt_messages` 保留原文。数据时间按 UTC 写入，保留原始 ISO 时间。单个客户端重复收到同一地点、传感器、采集时间的读数时只写一条。

在服务器项目根目录执行 `sudo python3 deploy/mqtt-samples.py` 可分别等待一条实时消息，默认超时 420 秒。加 `--include-retained` 允许查看历史保留消息。脚本隐藏设备和网络标识。收到消息只能证明 Broker 可以转发，仍需核对入库结果。

## 独立运行 Swift

脱离 Compose 时，复制 [独立运行示例](.env.example) 为本目录的 `.env`，填写可访问的连接地址、账号和密码，再运行 `./run.sh`。也可用 `MQTT_ENV_FILE=/path/to/client.env ./run.sh` 指定配置。每行填写一个 `KEY=value`，不会展开变量或执行 shell 命令，已有进程变量优先。直接用 `swift run` 时请自行导出进程变量。

镜像发布配置见[镜像版本管理](../Vault部署与调试手册.md#镜像版本管理)。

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

使用 MQTT 客户端发送测试消息：

```bash
# 使用 mosquitto_pub 发送消息
mosquitto_pub -h localhost -t "sensor/data" -m '{"temperature": 25.5, "humidity": 60}'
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
