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
