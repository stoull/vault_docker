from http.client import HTTPException
import json
import time
import urllib.error
from urllib.parse import urlencode
import urllib.request


class WeatherAPI:
    """请求 OpenWeather。日志不包含 URL、密钥或带请求内容的异常信息。"""

    def __init__(self, api_key, timeout=20, max_retries=2, retry_delay=10):
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.base_url = "https://api.openweathermap.org/data/2.5"

    def _request(self, endpoint, params):
        query = urlencode({**params, "appid": self.api_key})
        url = f"{self.base_url}/{endpoint}?{query}"
        for attempt in range(self.max_retries + 1):
            try:
                with urllib.request.urlopen(url, timeout=self.timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                error.close()
                print(f"{endpoint} 请求失败 HTTP {error.code}")
                if error.code not in (408, 429) and not 500 <= error.code < 600:
                    return None
            except (OSError, HTTPException, ValueError) as error:
                print(f"{endpoint} 请求失败 {type(error).__name__}")
            if attempt < self.max_retries:
                print(f"{self.retry_delay} 秒后重试 {attempt + 1}/{self.max_retries}")
                time.sleep(self.retry_delay)
        return None

    def get_current_weather(self, lat, lon, lang='zh', units='metric'):
        """
        获取当前天气
        :param lat: 纬度
        :param lon: 经度
        :param lang:  语言
        :param units:  计量单位
        :return: 天气数据
        """
        params = {
            'lat': lat,
            'lon': lon,
            'lang': lang,
            'units': units
        }
        return self._request('weather', params)

    def get_forecast(self, lat, lon, cnt=40, lang='zh', units='metric'):
        """
        获取天气预报
        :param lat:  纬度
        :param lon: 经度
        :param cnt: 预报数量
        :param lang: 语言
        :param units:  计量单位
        :return: 预报数据
        """
        params = {
            'lat': lat,
            'lon': lon,
            'cnt': cnt,
            'lang': lang,
            'units': units
        }
        return self._request('forecast', params)


# 使用示例
if __name__ == "__main__":
    # 从配置或环境变量读取API密钥
    API_KEY = "your_api_key_here"  # 替换为你的真实密钥

    # 创建API实例
    weather_api = WeatherAPI(API_KEY)

    # 深圳坐标
    latitude = 22.63404
    longitude = 113.81842

    # 获取当前天气
    print("正在获取当前天气...")
    current = weather_api.get_current_weather(latitude, longitude)
    if current:
        print(json.dumps(current, indent=2, ensure_ascii=False))

    print("\n" + "=" * 60 + "\n")

    # 获取天气预报
    print("正在获取天气预报...")
    forecast = weather_api.get_forecast(latitude, longitude, cnt=40)
    if forecast:
        print(json.dumps(forecast, indent=2, ensure_ascii=False))