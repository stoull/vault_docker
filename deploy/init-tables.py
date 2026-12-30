"""由 deploy.py 在 app 容器中显式执行。只补缺表，不做存量表的版本迁移。"""
from sqlalchemy import inspect
from app.blueprints.api import auth_models, vault_db_helper
from app.blueprints.image_service import image_db_initializer as images
from app.blueprints.smart_clock import home_db, home_model, device_models, weather_models
from app.blueprints.smart_clock.weather_tips import models as weather_tips
from wsgi import app

home = home_db.db_manager.engine
# Swift 对三个同名表有自己的列和默认值，必须以它实际创建的表为准。
mqtt_tables = {"mqtt_messages", "sensor_dht22", "note"}
if not mqtt_tables.issubset(inspect(home).get_table_names()):
    raise SystemExit("请先确认 mqtt_client 已健康并在家庭库中创建消息表。")

for model in (vault_db_helper, auth_models):
    model.Base.metadata.create_all(vault_db_helper.db_manager.engine)
for model in (home_model, device_models, weather_models, weather_tips):
    model.Base.metadata.create_all(home)
with app.app_context():
    images.init_db()
    with images.db_manager.session_scope() as session:
        empty = session.query(images.ImageType).first() is None
    if empty:
        images.add_image_types()
print("已检查业务表，已有表结构和数据未覆盖。")
