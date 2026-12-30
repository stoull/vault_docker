# Smart Clock 重要天气提示接口

`GET /smart-clock/weather/tips` 返回指定室内位置当前可展示的 0～3 条中文提示。查询只读取已有结果，不触发模型调用。接入方可以直接展示 `data.items[].text`。

[本机试用](http://127.0.0.1:9090/smart-clock/weather/tips?location_id=3&limit=3) · [下载 OpenAPI 3.0 文件](weather_tips.openapi.yaml)（可导入 Apifox、Postman 或 Swagger Editor）

## 快速接入

```sh
curl -i 'http://127.0.0.1:9090/smart-clock/weather/tips?location_id=3&limit=3'
```

| Query 参数 | 类型 | 必填 | 取值 |
| --- | --- | --- | --- |
| `location_id` | 整数 | 是 | 服务端已启用的室内位置 ID，必须大于 0。示例用 `3`，请向部署方确认实际值 |
| `limit` | 整数 | 否 | 最多返回几条，可取 `1`、`2`、`3`，默认 `3`。单行时钟用 `1` |

请求无正文。当前本机直连接口无需鉴权，客户端无需配置大模型密钥。响应为 `application/json`，成功时带 `Cache-Control: private, no-store`。

`127.0.0.1` 指发起请求的设备。手机、时钟或其他电脑接入时，把协议、主机和端口换成部署方提供的可访问地址，保留路径和参数。网页优先使用同源路径，跨域时需确认服务端允许网页所在的来源。网关如有鉴权，按部署方要求接入。

## 成功响应

以下为位置 `3` 的实际响应，已将 JSON 转义字符还原为中文。室内数据过期，但天气预报有效，因此仍有一条降温提示。

```json
{
  "success": true,
  "code": 200,
  "message": "操作成功",
  "timestamp": "2026-12-30T10:21:56.870542+00:00",
  "data": {
    "location_id": 3,
    "timezone": "Asia/Shanghai",
    "status": "partial",
    "sources": {
      "indoor": "stale",
      "realtime": "fresh",
      "forecast": "fresh"
    },
    "generated_at": "2026-12-30T18:19:12+08:00",
    "expires_at": "2026-12-30T18:54:12+08:00",
    "items": [
      {
        "id": "3:6958813:temperature_drop:2027-01-01",
        "type": "temperature_drop",
        "level": "high",
        "text": "后天最高温预计比明天低约6℃，记得添衣",
        "text_source": "ai",
        "target_date": "2027-01-01",
        "expires_at": "2026-12-30T18:54:12+08:00",
        "evidence_refs": ["d1", "d2"],
        "evidence": {
          "baseline_date": "2026-12-31",
          "baseline_high_c": 23.11,
          "target_high_c": 17.41,
          "drop_c": 5.7
        }
      }
    ]
  }
}
```

### 什么时候显示或清空

先检查 HTTP 状态和 `success`，请求成功后再看 `data.status` 与 `data.items`。

| HTTP 200 下的 `data.status` | 含义 | 客户端处理 |
| --- | --- | --- |
| `ok` | 三个来源均为 `fresh` | 按顺序展示有效提示 |
| `partial` | 至少一个来源可用，部分数据缺失、不完整或已失效 | 照常展示返回的有效提示 |
| `unavailable` | 当前位置暂无有效分析结果或所有来源均不可用 | 清空提示，等待下次刷新 |

- **成功返回 `items: []` 时立即清空旧提示。** 即使 `status` 为 `ok`，也可能没有重要事件。每次用完整的新列表替换旧列表。
- 后台每 30 分钟分析一次，建议页面打开时请求一次，之后每 5 分钟刷新。结果最长有效 35 分钟，最晚在当地午夜失效。来源过期、预报更新或地点切换都可能使提示提前撤下。
- 每条提示按自己的 `expires_at` 到期隐藏，即使设备断网也应执行。`target_date` 仅表示事件发生日期。比较时间时按带偏移量的时间戳计算，避免直接比较字符串。
- 列表已按优先级排序。使用 `id` 去重，同一 `id` 的文案和有效期可能变化，刷新时一并更新。

### 浏览器单行展示示例

将下列片段放入与接口同源的页面。示例在请求失败时清空显示，网络异常和服务暂不可用时按原周期重试，参数或位置错误时停止轮询。

```html
<span id="weather-tip" role="status"></span>
<script>
  const output = document.getElementById("weather-tip")
  const url = "/smart-clock/weather/tips?location_id=3&limit=1"
  let hideTimer

  function clearTip() {
    clearTimeout(hideTimer)
    output.textContent = ""
  }

  async function refreshTip() {
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(5000) })
      if (response.status === 400 || response.status === 404) {
        clearTip()
        console.warn("请检查天气提示位置和参数", response.status)
        return
      }
      if (!response.ok) throw new Error("HTTP " + response.status)
      const { success, data } = await response.json()
      clearTip()
      const tip = success && data?.status !== "unavailable" && data?.items?.[0]
      if (tip) {
        const remaining = Date.parse(tip.expires_at) - Date.now()
        if (remaining > 0) {
          output.textContent = tip.text
          hideTimer = setTimeout(clearTip, remaining)
        }
      }
    } catch (error) {
      clearTip()
      console.warn("天气提示读取失败", error)
    }
    setTimeout(refreshTip, 5 * 60 * 1000)
  }

  refreshTip()
</script>
```

## 字段速查

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `success` / `code` / `message` | 布尔值 / 整数 / 字符串 | 请求是否成功、HTTP 状态码、说明文字。使用状态码判断错误 |
| `timestamp` | 日期时间 | 服务端响应时间，UTC，可带小数秒 |
| `data` | 对象或 `null` | 成功时为下述结果，错误时为 `null` |
| `data.location_id` | 整数 | 请求的室内位置 ID，各室内位置共用当前启用的室外天气地点 |
| `data.timezone` | 字符串 | 当地时区，例如 `Asia/Shanghai`，也可能为 `UTC+09:00` 等固定偏移 |
| `data.status` | 字符串 | 整体可用性，见上表 |
| `data.sources` | 对象 | `indoor` 为室内环境，`realtime` 为室外实况，`forecast` 为天气预报 |
| `data.generated_at` / `data.expires_at` | 日期时间或 `null` | 本轮结果生成和整体失效时间。无有效快照时两项均可为 `null` |
| `data.items` | 对象数组 | 0～`limit` 条提示，最多 3 条 |

`sources` 中的 `fresh` 表示数据有效，`partial` 表示预报不完整但仍可用。`missing` 表示无数据，`stale` 表示已失效，`conflict` 表示室内传感器读数冲突，`pending` 表示正在等待预报。服务端已过滤不可用来源的提示。

### 单条提示 `data.items[]`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | 字符串 | 提示标识，按原字符串使用，无需拆分 |
| `type` | 字符串 | 事件类别，见下表 |
| `level` | 字符串 | `high` 为高优先级，`normal` 为普通 |
| `text` | 字符串 | 可直接展示的中文纯文本 |
| `text_source` | 字符串 | `ai` 为模型判断并经服务端校验，`template` 为本地规则生成，两者都可展示 |
| `target_date` | 日期 | 事件在当地的日期，格式为 `YYYY-MM-DD` |
| `expires_at` | 日期时间 | 本条展示截止时间，可能早于 `data.expires_at` |
| `evidence_refs` | 字符串数组 | 本轮分析中的依据编号，仅供溯源 |
| `evidence` | 对象 | 对应事件的观测值或预报值，按需读取 |

### 事件类型与 `evidence`

只展示提示时读取 `text` 即可。需要绘制详情时，先看 `type`。降温有两种比较方式，可按是否存在 `baseline_date` 区分。

| `type` | 含义 | `evidence` 字段及单位 |
| --- | --- | --- |
| `temperature_drop` | 相邻两日最高温下降 | `baseline_date` 为基准日期，`baseline_high_c` 和 `target_high_c` 为两天最高温，`drop_c` 为降幅，单位均为 ℃ |
| `temperature_drop` | 相邻两日同一时刻降温 | `baseline_at`、`target_at` 为比较时刻，`drop_c` 为降幅（℃） |
| `rain_now` | 当前有雨 | `observed_at` 为观测时间，`weather_id` 为 OpenWeather 天气代码（整数） |
| `rain_expected` | 预计有雨 | `start_at`、`end_at` 为预报区间，`peak_slot_pop` 为区间内单时段最高降水概率（0～1，`0.8` 表示 80%） |
| `indoor_humid` | 室内持续潮湿 | `observed_at` 为最新观测时间，`humidity_pct` 为相对湿度（0～100），`duration_minutes` 为持续分钟数 |

所有日期时间字段均为带时区偏移的 ISO 8601 字符串，日期字段按地点当地日历解释。温度、温差、降水概率和湿度都可能带小数。

## 错误处理

| HTTP / `code` | `message` | 建议处理 |
| --- | --- | --- |
| 400 | `location_id 必须是正整数，limit 取 1～3` | 检查位置 ID 是否缺失、参数是否为整数且在范围内 |
| 404 | `该位置未配置天气提示` | 与部署方核对已启用的位置 |
| 503 | `暂时无法读取天气提示` | 稍后重试，持续失败时联系服务维护方 |

例如 `GET /smart-clock/weather/tips?location_id=3&limit=4` 返回 HTTP 400。当前这些错误的 `error_code` 均为 `null`。

```json
{
  "success": false,
  "code": 400,
  "message": "location_id 必须是正整数，limit 取 1～3",
  "timestamp": "2026-12-30T10:21:56.880919+00:00",
  "data": null,
  "error_code": null
}
```
