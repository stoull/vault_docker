"""同时检查 Gunicorn、蓝图、数据库授权和上传目录。错误信息不输出连接串。"""
import os
import sys
from urllib.request import urlopen

import pymysql

step = "HTTP"
try:
    for route in ("/health", "/api/health", "/image/health", "/smart-clock/health"):
        step = route
        with urlopen("http://127.0.0.1:9090" + route, timeout=2) as response:
            if response.status != 200:
                sys.exit(f"{route} HTTP {response.status}")
    step = "SHARED_DATA_PATH/image"
    if not os.access("/app/shared_data/image", os.W_OK | os.X_OK):
        sys.exit(f"请检查 {step} 权限")
    env = os.environ
    step = "MariaDB"
    with pymysql.connect(host=env["DB_HOST"], port=int(env["DB_PORT"]), user=env["DB_USER"],
                         password=env["DB_PASSWORD"], connect_timeout=2, read_timeout=2) as db:
        for step in ("DB_DATABASE", "DB_DATABASE_IMAGE", "DB_DATABASE_HOME_CLIMATE"):
            db.select_db(env[step])
except Exception as error:
    sys.exit(f"{step} 检查失败 ({type(error).__name__})")
