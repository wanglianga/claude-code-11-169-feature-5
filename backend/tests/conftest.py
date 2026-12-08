"""pytest 全局配置：在导入 app 之前把数据库指向独立测试文件并初始化种子。"""
import os
import tempfile
from pathlib import Path

_TEST_DIR = Path(tempfile.mkdtemp(prefix="aftersales_pytest_"))
os.environ["AFTERSALES_DB"] = str(_TEST_DIR / "test_aftersales.db")
os.environ["AFTERSALES_SECRET"] = "test-secret"

from app import db  # noqa: E402

db.init_db()
