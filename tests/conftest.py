import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))
name = "regression_" + uuid4().hex
os.environ.update(MONGODB_DATABASE=name, MONGODB_URI="mongodb://127.0.0.1:27017",
                  VECTOR_DATABASE_PATH=tempfile.mkdtemp(), HF_HUB_OFFLINE="1")


def pytest_sessionfinish(session, exitstatus):
    if "config.database" in sys.modules:
        from config.database import database
        if database.name == name:
            database.client.drop_database(name)
