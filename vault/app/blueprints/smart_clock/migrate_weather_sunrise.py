"""在天气采集程序的环境中运行。默认只检查，传入 --apply 才修改旧库。"""
import argparse

from sqlalchemy import inspect, text


def unique_indexes(connection):
    return {
        index["name"]: index["column_names"]
        for index in inspect(connection).get_indexes("weather_sunrise_sunset")
        if index["unique"]
    }


def migrate(connection, apply=False):
    indexes = unique_indexes(connection)
    print("当前唯一索引", indexes)
    if ["city_id", "dt"] in indexes.values() and ["dt"] not in indexes.values():
        print("已存在城市和日期联合唯一索引，无需修改。")
        return
    if indexes != {"city_id": ["dt"]}:
        raise RuntimeError("索引与预期不符，未修改。请检查 SHOW CREATE TABLE weather_sunrise_sunset")
    if not apply:
        print("检测到旧索引。确认数据库并备份后，加 --apply 执行迁移。")
        return
    connection.execute(text(
        "ALTER TABLE weather_sunrise_sunset "
        "DROP INDEX city_id, ADD UNIQUE INDEX uq_city_id_dt (city_id, dt)"
    ))
    updated = unique_indexes(connection)
    if updated != {"uq_city_id_dt": ["city_id", "dt"]}:
        raise RuntimeError(f"迁移后请人工核对索引 {updated}")
    print("迁移成功", updated)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="执行 ALTER TABLE")
    args = parser.parse_args()
    from home_db import db_manager

    with db_manager.engine.begin() as connection:
        print("目标主机、端口和库名", connection.execute(
            text("SELECT @@hostname, @@port, DATABASE()")
        ).one())
        migrate(connection, args.apply)
