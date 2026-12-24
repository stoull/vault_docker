import os
from urllib.parse import quote

def env_bool(name: str, default: bool = False):
    val = os.getenv(name)
    if val is None:
        return default
    return val.lower() in ("1", "true", "yes", "on")


class BaseConfig:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-insecure-key")
    JSON_SORT_KEYS = False
    # 数据库 / 其他外部服务（默认 None 或开发兜底）
    REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    ENABLE_FEATURE_X = env_bool("ENABLE_FEATURE_X", default=False)

    # 数据库配置
    DB_USER = os.getenv("DB_USER", "root")  # 生产必须提供
    DB_PASSWORD = os.getenv("DB_PASSWORD", "")
    DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
    DB_PORT = os.getenv("DB_PORT", 3306)
    DB_DATABASE = os.getenv("DB_DATABASE", "vault_db")

    DATABASE_URL = (
        f"mysql+pymysql://{DB_USER}:{quote(DB_PASSWORD, safe='')}"
        f"@{DB_HOST}:{DB_PORT}/{DB_DATABASE}"
    )

    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL") or DATABASE_URL
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # 目录相关
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    UPLOAD_FOLDER = "/app/shared_data"

    # 上传配置
    IMAGE_UPLOAD_FOLDER = os.path.join(BASE_DIR, 'shared_data/image')
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 限制上传文件大小为 16MB
    ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'}

    # 只在运行时注入，未配置时图片分类接口拒绝鉴权。
    IMAGE_SERVICE_AUTH_CODE = os.getenv("IMAGE_SERVICE_AUTH_CODE", "")
    # 图片服务配置
    IMAGE_URL_PREFIX = '/image'
    THUMBNAIL_SIZE = (300, 300)

class DevelopmentConfig(BaseConfig):
    DEBUG = True
    ENV = "development"
    # 开发专用默认（如使用本地 sqlite）
    DATABASE_URL = os.getenv("DATABASE_URL", BaseConfig.DATABASE_URL if os.getenv("DB_HOST") else "sqlite:///dev.db")

class TestingConfig(BaseConfig):
    TESTING = True
    DEBUG = True
    ENV = "testing"
    # 测试数据库可单独用独立库 v
    DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///test.db")


class ProductionConfig(BaseConfig):
    DEBUG = False
    ENV = "production"
    # 仅在选中生产配置时校验，导入配置模块不应阻止本地调试。
    @staticmethod
    def validate_environment():
        if not os.getenv("DATABASE_URL") and not all(os.getenv(k) for k in ("DB_HOST", "DB_USER", "DB_PASSWORD", "DB_DATABASE")):
            raise RuntimeError("DATABASE_URL or DB_* is required in production")
        if not os.getenv("SECRET_KEY") or os.getenv("SECRET_KEY") == "dev-insecure-key":
            raise RuntimeError("SECRET_KEY must be set securely in production")
        if not os.getenv("IMAGE_SERVICE_AUTH_CODE", "").strip():
            raise RuntimeError("IMAGE_SERVICE_AUTH_CODE must be set in production")
