import psycopg
import pytest
from fastapi.testclient import TestClient

from yasuki_core.database import close_pool
from yasuki_core.paths import DATABASE_DIR
from yasuki_web.main import app


@pytest.mark.db
def test_ready_once_the_card_database_answers():
    response = TestClient(app).get("/ready")

    assert response.status_code == 200


@pytest.mark.db
def test_not_ready_until_the_card_tables_exist_and_hold_a_card(empty_database, monkeypatch):
    monkeypatch.setenv("YASUKI_DATABASE_URL", empty_database)
    close_pool()
    client = TestClient(app)
    try:
        without_tables = client.get("/ready").status_code
        with psycopg.connect(empty_database, autocommit=True) as conn:
            conn.execute((DATABASE_DIR / "schema.sql").read_text())
        without_cards = client.get("/ready").status_code
    finally:
        close_pool()

    assert (without_tables, without_cards) == (503, 503)
