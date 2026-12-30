# 天气地点

智能时钟的[重要天气提示、DeepSeek 配置和用量查询](WEATHER_TIPS.md)独立于天气采集。

Docker 部署使用独立的 `weather_getter` 服务。配置和 cron 切换步骤见[部署手册](../../../../Vault部署与调试手册.md#天气采集)。日常切换只需修改 `weather/locations.json` 中的 `"ACTIVE_LOCATION": "beijing"`。仅旧宿主机入口继续使用 `weather_config.py`。

下次定时任务会同步所有配置，只采集选中的地点。实时天气入库成功后接口自动切换，预报独立重试。接口沿用最近 30 分钟的查询范围，持续采集失败时室外数据会为空。

新增地点时，在 `CITIES` 里添加一行，例如

```json
{"office": {"name": "深圳-公司", "lat": 22.5431, "lon": 114.0579}}
```

标识保持稳定，改名只改 `name`，纠正坐标可直接修改经纬度。搬家时使用新标识，以便区分历史。删除配置不会清除数据库记录。

## 首次升级旧库

仅已有旧版天气表且尚未迁移的数据库需要本节操作。先暂停所有采集任务并备份家庭库。Docker 方式在项目根目录使用已更新的 `app` 容器。先核对目标主机、库名与计划变更，确认备份后才执行带 `--apply` 的命令。

```sh
./deploy.py production compose exec app python app/blueprints/smart_clock/migrate_weather_locations.py
./deploy.py production compose exec app python app/blueprints/smart_clock/migrate_weather_locations.py --apply
./deploy.py production weather-once
```

沿用宿主机环境时，在 `vault/app/blueprints/smart_clock` 目录下使用原虚拟环境、数据库环境变量及 `weather_config.py`，依次执行 `python migrate_weather_locations.py`、确认后执行 `python migrate_weather_locations.py --apply`，最后用 `python weather_data_getter.py` 采集一次。

脚本同时检查日出日落联合索引。MariaDB 的表结构变更会隐式提交。旧地点保留原主键和历史，配置地点使用独立的新主键。采集成功后确认下面的查询只有一行且标识正确，再恢复一套定时采集。后续切换地点无需重启 Web 服务。

```sql
SELECT id, location_key, name, forecast_pending
FROM weather_cities WHERE is_active = 1;
```
