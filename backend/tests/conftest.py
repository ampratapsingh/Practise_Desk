import tempfile
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import _make_engine, get_db, init_db
from app.main import app
from app.seed import seed_demo_data


@pytest.fixture()
def test_env():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        db_path = tmp / "test.db"
        storage_path = tmp / "storage"
        storage_path.mkdir(parents=True, exist_ok=True)

        orig_storage = settings.storage_dir
        orig_worker = settings.enable_background_worker
        settings.storage_dir = storage_path
        settings.enable_background_worker = False

        test_engine = _make_engine(f"sqlite:///{db_path}")
        init_db(test_engine)
        TestingSessionLocal = sessionmaker(bind=test_engine, autocommit=False, autoflush=False, future=True)

        db = TestingSessionLocal()
        try:
            seed_demo_data(db)
        finally:
            db.close()

        def override_get_db():
            session = TestingSessionLocal()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        with TestClient(app) as tc:
            yield tc, TestingSessionLocal
        app.dependency_overrides.clear()
        test_engine.dispose()
        settings.storage_dir = orig_storage
        settings.enable_background_worker = orig_worker


@pytest.fixture()
def client(test_env):
    tc, _ = test_env
    return tc
