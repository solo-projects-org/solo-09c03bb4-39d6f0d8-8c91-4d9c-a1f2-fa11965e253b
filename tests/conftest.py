import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from app import services  # noqa: E402

MAPPING = (
    "A,011,耕地\nA,012,园地\nA,021,林地\nA,031,建设用地\nA,041,水域\n"
    "B,0101,耕地\nB,0201,园地\nB,0301,林地\nB,0401,建设用地\nB,0501,水域\n"
)


@pytest.fixture()
def app(tmp_path):
    db_path = str(tmp_path / "ledger.sqlite3")
    application = create_app(
        {"LEDGER_DB": db_path, "TESTING": True, "SAMPLE_DIR": str(tmp_path)}
    )
    yield application


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def loaded(app):
    with app.app_context():
        services.apply_mapping(MAPPING)
    return app


def grid_bytes(rows):
    return ("\n".join(",".join("" if c is None else c for c in row) for row in rows) + "\n").encode("utf-8")
