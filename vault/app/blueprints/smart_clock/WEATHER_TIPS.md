# Smart Clock 重要天气提示

`weather_tips` 和 `app` 使用同一个 Vault 镜像。前者负责后台分析和记账，后者只读提示。两者都从 `home_db` 取数。天气采集仍由 [weather_getter](WEATHER.md) 或现有采集任务负责，提示任务不会请求 OpenWeather。

## 本地启用

在仓库根目录的 `.env` 选择模型平台。位置号来自 `environment_readings.location_id`，示例使用位置 3。

```dotenv
WEATHER_TIPS_LOCATION_IDS=3
WEATHER_TIPS_AI_PROVIDER=deepseek
DEEPSEEK_API_KEY=
NEWAPI_BASE_URL=https://ai.joinet-energy.com/v1
NEWAPI_MODEL=deepseek-flash
NEWAPI_API_KEY=
```

| `WEATHER_TIPS_AI_PROVIDER` | 密钥 | 请求 |
| --- | --- | --- |
| `deepseek`（默认） | `DEEPSEEK_API_KEY` | DeepSeek 官方接口，模型 `deepseek-flash` |
| `newapi` | `NEWAPI_API_KEY` | OpenAI 兼容的 `POST {NEWAPI_BASE_URL}/chat/completions` |

切换到 New API 时，将 `WEATHER_TIPS_AI_PROVIDER` 改成 `newapi` 并填写 `NEWAPI_API_KEY`。基础地址保留 `/v1`。OpenCode 的 `newapi/deepseek-flash` 对应请求中的 `model=deepseek-flash`，也可在 `NEWAPI_MODEL` 中填写带 `newapi/` 前缀的模型名。切换后仍按房间和半小时窗口去重。已发起过分析的窗口会等到下一轮。若当前窗口原平台只有一次网络失败且没有响应或用量，切换平台后可显式运行一次 `docker compose exec -T weather_tips python -m app.blueprints.smart_clock.weather_tips --retry-on-switch`。它保留失败记录，按手动触发时刻单独登记一次，普通重启不会触发补测。

- 密钥只注入 `weather_tips`，选中平台没有密钥时使用本地规则，不会借用另一平台的密钥，也不会发起模型请求。请求只包含所配置位置的温湿度摘要、近期有效采样和天气数据，不含房间名、设备或位置 ID、经纬度、数据库凭据。
- 多个位置用英文逗号分隔，每个位置每天最多 48 次定时请求，手动补测单独记账。只填写需要分析的房间。室外数据来自唯一的活动地点，各位置共用这一个地点。
- 首次部署请先按仓库部署手册初始化家庭库和天气采集。已运行的本地环境可以只更新以下两个服务，避免触碰原采集进程。

```sh
docker compose build app
docker compose --profile weather-tips up -d --no-build --no-deps app weather_tips
docker compose logs --tail 30 weather_tips
curl -fsS 'http://127.0.0.1:9090/smart-clock/weather/tips?location_id=3&limit=3'
```

仅切换平台、模型、单价或密钥时，执行 `docker compose --profile weather-tips up -d --no-build --no-deps weather_tips` 重新载入环境。调整房间列表时也更新 `app`。仅重启进程不会重新注入环境变量。

`./deploy.py local up` 和 `./deploy.py production up` 会根据位置列表是否为空启停分析服务。全量部署也会按 `WEATHER_ENABLED` 启停天气采集，部署前核对现有采集方式。生产环境使用对应的 `.env.production.local`，需发布并选用包含本模块的 Vault 新镜像。

## 分析与缓存

- 进程启动后补一次当前窗口，此后每小时第 0、30 分钟的第 45 秒运行，给天气采集留出写库时间。按位置和 UTC 半小时窗口先在数据库登记调用，避免重启和并发任务重复计费。中断后留下的 `pending` 记录不会在本窗口自动重试。
- 读取最近 30 分钟室内数据，同一采样时刻对齐多路传感器并取中位数。最新数据超过 10 分钟或湿度相差超过 10 个百分点时跳过室内分析。实况按观测时间去重，超过 30 分钟失效。切换城市后等待新批次，绝不拼接其他城市的预报。
- 同批次整组传输 40 个预报点。供应商缺报时按实际条数发送、标记 `partial`，不补造。保留原有三小时粒度，计算当地日期的温度极值及其时间、相邻完整日最高温差、同一钟点温差。今天有充分历史观测时，用已观测最高温及剩余预报估计全天最高温。
- 两个平台都要求返回 JSON，输出上限 350 tokens。直连 DeepSeek 时关闭思考，New API 的 `deepseek-flash` 使用 `reasoning_effort=none` 请求关闭思考，实际行为取决于网关。字段名仅写一次，40 行按相同列顺序组织为 `columns` 和 `rows`。系统提示和整批预报在前，实况、室内数据和当前时间在后。实际缓存命中以接口返回的 `usage` 为准。
- 模型自主选择值得提醒的变化和顺序，可以返回空列表。服务端根据 `evidence_refs` 验证对应数据，生成准确的时间、温差和降水表述，限制建议内容和长度。支持当前有雨、即将下雨、降温、室内潮湿。空列表会清除上一次提醒。超时、无效响应和全部证据错误时改用本地模板。
- 快照最长 35 分钟，遇到当地午夜、地点变化、数据源失效或预报批次改变会提前撤下相应内容。时钟每 5 分钟刷新即可。只有一行显示空间时使用 `limit=1`。

## 查询接口

客户端接入请看[重要天气提示接口接入指南](WEATHER_TIPS_API.md)，包含完整响应、错误处理和单行时钟示例。可直接导入 [OpenAPI 3.0 文件](weather_tips.openapi.yaml)。

`GET /smart-clock/weather/tips?location_id=3&limit=3` 只读取已配置位置的快照，不触发模型调用。部署时应限制家庭数据的访问范围。

## 查询每次调用和费用

以下命令分别查询今天和指定日期，按北京时间分日，不调用模型。

```sh
docker compose exec -T weather_tips python -m app.blueprints.smart_clock.weather_tips --usage
docker compose exec -T weather_tips python -m app.blueprints.smart_clock.weather_tips --usage 2026-12-30
```

分析服务首次启动时用 SQLAlchemy 补建两张表，也可通过原有 `init-tables` 初始化。不会修改六张源表。

| 表 | 内容 |
| --- | --- |
| `smart_clock_weather_tips` | 每个房间一行，保存当前结果、证据、数据源状态及有效期 |
| `smart_clock_weather_tip_calls` | 每次调用一行，记录 UTC 秒、模型、请求 ID、状态、HTTP 状态、耗时、输入、缓存命中和未命中、输出、总 Token、价格档位、单价以及人民币估算费用 |

### New API 计量

调用记录中的模型名为 `newapi/deepseek-flash` 或其他选定模型。读取 `usage.prompt_tokens`、`completion_tokens` 和 `total_tokens`，兼容 `prompt_tokens_details.cached_tokens` 及 DeepSeek 的缓存拆分字段。此网关的 `deepseek-flash` 与直连同价，以下三项全部留空时自动按下文的官方分时价格计量。其他模型留空时仅记录用量，费用显示为未知。如需覆盖默认价格，填写以下单价，单位为元/百万 Token。

```dotenv
NEWAPI_INPUT_CNY_PER_MILLION=
NEWAPI_CACHED_INPUT_CNY_PER_MILLION=
NEWAPI_OUTPUT_CNY_PER_MILLION=
```

输入和输出单价一起填写。缓存输入单价留空时沿用输入单价。若命中和未命中价格不同，网关未返回缓存明细时费用保留为空。更换模型后要重新核对价格。

### DeepSeek Flash 官方分时计量

按 [DeepSeek Flash 价格表](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 计算。费用为各类 Token 数乘以各自每百万单价之和，再除以一百万。输入合计已包含命中和未命中，不能重复计入。2026 年 12 月核对的空闲时段单价依次为 0.02、1、4 元，高峰为 0.04、2、8 元。北京时间周一至周五 09:00～12:00、14:00～18:00 为高峰。周末及节假日按空闲计。

[计量模块](weather_tips/deepseek.py) 内置 [2026 年](https://www.beijing.gov.cn/zhengce/zhengcefagui/202511/t20251104_4258873.html) 和 [2027 年](https://www.forestry.gov.cn/lyj/1/szxx/20261105/695102.html) 放假区间。到期后要维护 `HOLIDAYS`，未配置年份只排除周末。服务商调价时更新 `pricing()`，历史记录保留调用时的单价。超时或缺少完整计量数据时未知费用留空，响应格式错误但有用量时仍计费。费用是按请求发起时间计算的估算值，最终以服务商账单为准。
