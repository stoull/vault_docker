import os
import re
from importlib import import_module
from pathlib import Path
from flask import Flask
from flask_cors import CORS
from dotenv import load_dotenv
from loguru import logger

from .blueprints import register_blueprints
from .response import register_global_error_handlers

def load_env():
    """仅供独立运行时加载 vault/.env，显式传入的环境变量始终优先。"""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


def _resolve_config(config_path: str):
    module_path, class_name = config_path.rsplit(".", 1)
    module = import_module(module_path)
    return getattr(module, class_name)


# def register_blueprints(flask_app: Flask):
#     from .blueprints.image_service.api import image_bp
#     flask_app.register_blueprint(image_bp)
#
#     from .blueprints.api import api_bp
#     flask_app.register_blueprint(api_bp, url_prefix="/api/v1")

def create_app(config_class=None) -> Flask:
    load_env()

    flask_app = Flask(__name__)

    # 加载App配置信息
    # 允许两种方式：
    # 1) 直接传 config_class
    # 2) 通过环境变量 CONFIG_CLASS（优先级更低）
    if config_class is None:
        production = os.getenv("APP_ENV", "").lower() == "production"
        default = "config.ProductionConfig" if production else "config.DevelopmentConfig"
        config_path = os.getenv("CONFIG_CLASS") or default
        logger.info(f"===== 环境变量 config_path : {config_path}")
        config_obj = _resolve_config(config_path)
    else:
        logger.info(f"===== 环境变量 config_class : {config_class} ")
        config_obj = config_class

    if hasattr(config_obj, "validate_environment"):
        config_obj.validate_environment()
    flask_app.config.from_object(config_obj)

    # 配置 跨域资源共享（Cross-origin resource sharing)
    # 仅允许指定前端源，生产环境不要用 '*'
    CORS(flask_app,
         resources={r"*": {"origins": re.compile(r"^https?://(ahut\.site|localhost)(:\d+)?$")}},
         supports_credentials=True,  # 如果前端需要带 cookie/token
         methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
         allow_headers=["Content-Type", "Authorization", "X-Requested-With", "X-Requested-With, X-Request-ID"],
         expose_headers=["X-Total-Count"],  # 可选：让前端可读这些自定义响应头
         max_age=86400)  # 预检结果缓存

    # 全局错误处理，对所有blueprint都生效
    register_global_error_handlers(flask_app)

    register_blueprints(flask_app)

    @flask_app.get("/health")
    def healthz():
        return {"status": "ok", "env": flask_app.config.get("ENV")}, 200

    return flask_app

if __name__ == '__main__':
    app = create_app()
    app.run(host='0.0.0.0', port=9090, debug=True)