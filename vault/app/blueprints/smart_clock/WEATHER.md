# 天气地点

日常切换只需修改采集机上 `weather_config.py` 的 `ACTIVE_LOCATION`，例如 `ACTIVE_LOCATION = "beijing"`。下次定时任务会同步所有配置，只采集选中的地点。实时天气入库成功后接口自动切换，预报独立重试。接口沿用最近 30 分钟的查询范围，持续采集失败时室外数据会为空。

新增地点时，在 `CITIES` 里添加一行，例如

```python
"office": {"name": "深圳-公司", "lat": 22.5431, "lon": 114.0579},
```

标识保持稳定，改名只改 `name`，纠正坐标可直接修改经纬度。搬家时使用新标识，以便区分历史。删除配置不会清除数据库记录。

## 首次升级旧库

1. 暂停旧采集任务并备份 home_db。使用与定时任务相同的 Python 环境和数据库环境变量。项目根目录的 `run_weather_getter_crontab.sh` 使用根目录的 `.env` 并将 `DB_HOST` 设为 `localhost`。
2. 进入 `vault/app/blueprints/smart_clock`。采集机的 `weather_config.py` 不随 Git 发布，请参考 `weather_config_example.py` 更新格式，保留自己的密钥和地点。至少配置 `API_KEY`。
3. 执行 `python migrate_weather_locations.py`，核对主机、库名和计划变更。确认后执行 `python migrate_weather_locations.py --apply`。脚本同时检查日出日落联合索引。MariaDB 的表结构变更会隐式提交。旧地点保留原主键和历史，配置地点使用独立的新主键。
4. 执行 `python weather_data_getter.py`，确认下面的查询只有一行且标识正确。然后部署并重新加载新版 Web 服务，恢复定时采集。后续切换地点无需重启 Web 服务。

```sql
SELECT id, location_key, name, forecast_pending
FROM weather_cities WHERE is_active = 1;
```
