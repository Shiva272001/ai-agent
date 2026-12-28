import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import Config  # noqa: E402

SAMPLE_CSV = ROOT / "sample_data" / "sales_data.csv"


@pytest.fixture(autouse=True)
def no_gemini(monkeypatch):
    """Tests never call the real Gemini API."""
    monkeypatch.setattr(Config, "GEMINI_API_KEY", "")


@pytest.fixture()
def app(tmp_path):
    from app import create_app
    cfg = type("TestConfig", (Config,), {
        "TESTING": True, "WTF_CSRF_ENABLED": False, "STORAGE": str(tmp_path / "storage"),
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
    })
    return create_app(cfg)


class NullLogger:
    def start(self, agent): pass
    def finish(self, agent, status, message, duration): pass


@pytest.fixture()
def client(app):
    return app.test_client()
