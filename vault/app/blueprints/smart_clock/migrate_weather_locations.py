"""在采集任务环境中运行。默认只检查，备份旧库后用 --apply 迁移。"""
import argparse

from sqlalchemy import inspect, text

from migrate_weather_sunrise import migrate as migrate_sunrise


NEW_COLUMNS = {
    "location_key": "VARCHAR(100) NULL UNIQUE",
    "owm_city_id": "INT NULL",
    "owm_city_name": "VARCHAR(100) NULL",
    "is_active": "BOOLEAN NOT NULL DEFAULT 0",
    "forecast_pending": "BOOLEAN NOT NULL DEFAULT 0",
    "updated_at": "DATETIME NULL",
}


def migrate(connection, apply=False):
    inspector = inspect(connection)
    columns = {c["name"]: c for c in inspector.get_columns("weather_cities")}
    existing = NEW_COLUMNS.keys() & columns.keys()
    if existing and existing != NEW_COLUMNS.keys():
        raise RuntimeError("地点字段只存在一部分，请检查 SHOW CREATE TABLE weather_cities")
    if inspector.get_pk_constraint("weather_cities")["constrained_columns"] != ["id"]:
        raise RuntimeError("weather_cities 主键与预期不符")
    changes = []
    if not columns["id"].get("autoincrement"):
        id_type = columns["id"]["type"].compile(dialect=connection.dialect)
        changes.append(f"MODIFY COLUMN id {id_type} NOT NULL AUTO_INCREMENT")
    if not existing:
        changes.extend(f"ADD COLUMN {key} {sql}" for key, sql in NEW_COLUMNS.items())
    elif not any(idx["unique"] and idx["column_names"] == ["location_key"]
                 for idx in inspector.get_indexes("weather_cities")):
        raise RuntimeError("缺少 location_key 唯一索引，请核对表结构")

    migrate_sunrise(connection, apply)
    if changes:
        ddl = "ALTER TABLE weather_cities " + ", ".join(changes)
        print(ddl)
        if apply:
            connection.execute(text(ddl))
    if not apply:
        print("只读检查完成。旧城市保留原主键，配置地点由采集任务创建。")
        return

    # MariaDB DDL 隐式提交。重复运行可补全旧行，不改动已启用的配置地点。
    connection.execute(text("""
        UPDATE weather_cities SET owm_city_id = id, owm_city_name = name
        WHERE location_key IS NULL AND owm_city_id IS NULL
    """))
    if not connection.scalar(text("SELECT COUNT(*) FROM weather_cities WHERE is_active = 1")):
        # 迁移前接口固定读取这条记录，首次采集成功前继续使用。
        connection.execute(text("""
            UPDATE weather_cities SET is_active = 1
            WHERE location_key IS NULL AND id = 1798715
        """))
    print("地点迁移完成，请运行 weather_data_getter.py 同步配置。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="执行迁移")
    args = parser.parse_args()
    from home_db import db_manager

    with db_manager.engine.begin() as connection:
        print("目标主机、端口和库名", connection.execute(
            text("SELECT @@hostname, @@port, DATABASE()")
        ).one())
        migrate(connection, args.apply)
