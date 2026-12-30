"""一次性选择平台和凭据。缺少所选平台密钥时只使用本地模板。"""
from dataclasses import dataclass, field
import re
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Provider:
    name: str
    url: str
    model: str
    api_key: str = field(repr=False)
    rates: dict = field(default_factory=dict)

    @property
    def billing_model(self):
        # 沿用已有 model 列和旧直连记录；网关记录保留 OpenCode 的平台前缀。
        return self.model if self.name == "deepseek" else f"{self.name}/{self.model}"


def from_env(env):
    name = env.get("WEATHER_TIPS_AI_PROVIDER", "deepseek").strip().lower()
    if name == "deepseek":
        return Provider(name, "https://api.deepseek.com/chat/completions", "deepseek-flash",
                        env.get("DEEPSEEK_API_KEY", "").strip())
    if name != "newapi":
        raise ValueError("WEATHER_TIPS_AI_PROVIDER 只支持 deepseek 和 newapi")

    base = env.get("NEWAPI_BASE_URL", "https://ai.joinet-energy.com/v1").strip().rstrip("/")
    try:
        parsed = urlsplit(base)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.port == 0 or "?" in base or "#" in base or "\\" in base
                or any(c.isspace() for c in base) or parsed.path.endswith("/chat/completions")):
            raise ValueError
    except ValueError:
        raise ValueError("NEWAPI_BASE_URL 应为 HTTPS 基础地址，不含凭据、查询参数或 /chat/completions") from None
    model = env.get("NEWAPI_MODEL", "deepseek-flash").strip().removeprefix("newapi/")
    if not model or len(model) > 57 or not model.isprintable() or any(c.isspace() for c in model):
        raise ValueError("NEWAPI_MODEL 应为 1～57 个非空白字符")

    rates = {}
    for kind, key in (("miss", "NEWAPI_INPUT_CNY_PER_MILLION"),
                      ("hit", "NEWAPI_CACHED_INPUT_CNY_PER_MILLION"),
                      ("output", "NEWAPI_OUTPUT_CNY_PER_MILLION")):
        value = env.get(key, "").strip()
        if value:
            if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,8})?", value):
                raise ValueError(f"{key} 应为非负的人民币单价")
            rates[kind] = value
    if rates and not {"miss", "output"} <= rates.keys():
        raise ValueError("请同时配置 New API 的输入和输出单价，或全部留空")
    if rates:
        rates.setdefault("hit", rates["miss"])
    return Provider(name, base + "/chat/completions", model, env.get("NEWAPI_API_KEY", "").strip(), rates)
