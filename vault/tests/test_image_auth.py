"""使用临时图片目录和内存数据库，不读取真实授权码或连接 MariaDB。"""
import os
from pathlib import Path
import runpy
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.blueprints.image_service import api
from app.blueprints.image_service.image_db import Base
from app.response import ErrorCodes
sys.path.pop(0)


class ImageAuthTest(unittest.TestCase):
    def setUp(self):
        self.code = secrets.token_hex(32)
        self.headers = {"Authorization": "Bearer " + self.code}
        images = tempfile.TemporaryDirectory()
        self.addCleanup(images.cleanup)
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = scoped_session(sessionmaker(engine, expire_on_commit=False))
        replace = patch.object(api.db_manager, "ScopedSession", sessions)
        replace.start()
        self.addCleanup(replace.stop)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, IMAGE_SERVICE_AUTH_CODE=self.code, IMAGE_UPLOAD_FOLDER=images.name)
        self.app.register_blueprint(api.image_bp)
        self.client = self.app.test_client()

    def assert_denied(self, response):
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], ErrorCodes.PERMISSION_DENIED)
        self.assertNotIn(self.code, response.get_data(as_text=True))

    def test_runtime_configuration(self):
        env = {"SECRET_KEY": secrets.token_hex(32), "DATABASE_URL": "sqlite://"}
        with patch.dict(os.environ, env, clear=True):
            config = runpy.run_path(str(ROOT / "config.py"))["ProductionConfig"]
            self.assertFalse(config.IMAGE_SERVICE_AUTH_CODE)
            with self.assertRaisesRegex(RuntimeError, "IMAGE_SERVICE_AUTH_CODE"):
                config.validate_environment()
            os.environ["IMAGE_SERVICE_AUTH_CODE"] = self.code
            config = runpy.run_path(str(ROOT / "config.py"))["ProductionConfig"]
            config.validate_environment()
            self.assertEqual(config.IMAGE_SERVICE_AUTH_CODE, self.code)

    def test_missing_wrong_or_malformed_codes_do_not_reach_database(self):
        with patch.object(api.db_manager, "session_scope") as sessions:
            for method, suffix in (("GET", ""), ("POST", ""), ("PUT", "/1"), ("DELETE", "/1")):
                path = "/image/types" + suffix
                with self.subTest(method=method):
                    self.assert_denied(self.client.open(path, method=method))
                    self.assert_denied(self.client.open(path, method=method, json={"AuthenticationCode": "wrong"}))
            for value in (None, "", 123, ["invalid"], {"bad": True}):
                self.assert_denied(self.client.post("/image/types", json={"AuthenticationCode": value}))
            with patch("app.response.error_handlers.logger.warning") as warning:
                self.assert_denied(self.client.get("/image/types", headers={"Authorization": "Bearer wrong"},
                                                   query_string={"AuthenticationCode": self.code}))
                warning.assert_called_once()
                self.assertNotIn(self.code, str(warning.call_args))
            for missing in (None, "", "  "):
                self.app.config["IMAGE_SERVICE_AUTH_CODE"] = missing
                self.assert_denied(self.client.get("/image/types", headers=self.headers))
            sessions.assert_not_called()
        self.assertEqual(self.client.get("/image/health").status_code, 200)

    def test_header_legacy_clients_and_rotation(self):
        path = "/image/types"
        params = {"AuthenticationCode": self.code}
        data = {"type_id": 1, "type_name": "trip", "description": "test"}
        self.assertEqual(self.client.post(path, json={**data, **params}).status_code, 200)
        self.assertEqual(self.client.get(path, query_string=params).get_json()["data"], [data])
        update = self.client.put(path + "/1", data={**params, "type_name": "travel"})
        self.assertEqual(update.status_code, 200)
        response = self.client.get(path, headers=self.headers)
        self.assertEqual(response.get_json()["data"][0]["type_name"], "travel")
        self.assertNotIn(self.code, response.get_data(as_text=True))
        self.app.config["IMAGE_SERVICE_AUTH_CODE"] = secrets.token_hex(32)
        self.assert_denied(self.client.get(path, headers=self.headers))
        headers = {"Authorization": "Bearer " + self.app.config["IMAGE_SERVICE_AUTH_CODE"]}
        self.assertEqual(self.client.delete(path + "/1", headers=headers).status_code, 200)
        self.assertEqual(self.client.get(path, headers=headers).get_json()["data"], [])


if __name__ == "__main__":
    unittest.main()
