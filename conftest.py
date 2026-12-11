import json
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

REPORT = Path(__file__).resolve().parent.parent / "var" / "test_report.json"


def make_client(snapshot_dir: str, **overrides) -> TestClient:
    s = Settings()
    s.snapshot_dir = snapshot_dir
    s.redis_url = None
    for k, v in overrides.items():
        setattr(s, k, v)
    return TestClient(create_app(s))


@pytest.fixture(scope="session")
def snapshot_dir(tmp_path_factory):
    return str(tmp_path_factory.mktemp("snapshots"))


@pytest.fixture(scope="session")
def client(snapshot_dir):
    with make_client(snapshot_dir) as c:
        yield c


@pytest.fixture(scope="session")
def report():
    """Collects real numbers seen during the live run into var/test_report.json."""
    data: dict = {}
    yield data
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(data, indent=1, default=str))


def assert_envelope(j: dict):
    for k in ("source", "fetched_at", "freshness"):
        assert k in j, f"missing {k}"
    assert j["freshness"] in ("real-time", "delayed", "historical", "unavailable")
    assert j["fetched_at"].endswith("Z")
