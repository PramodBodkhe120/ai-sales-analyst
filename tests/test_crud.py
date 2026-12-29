from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db, make_engine
from app.main import app
from app.models import QueryHistory


@pytest.fixture()
def client_and_session(tmp_path: Path):
    db_path = tmp_path / "crud_test.db"
    engine = make_engine(db_path)
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            yield client, session_factory
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


SAMPLE_SALE = {
    "sale_date": "2026-03-15",
    "product": "Laptop",
    "category": "Electronics",
    "region": "North",
    "quantity": 2,
    "unit_price": 999.99,
}


def test_sales_crud_lifecycle(client_and_session) -> None:
    client, _ = client_and_session

    create_resp = client.post("/sales", json=SAMPLE_SALE)
    assert create_resp.status_code == 201
    created = create_resp.json()
    sale_id = created["id"]
    assert created["sale_date"] == "2026-03-15"
    assert created["revenue"] == 1999.98

    get_resp = client.get(f"/sales/{sale_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["product"] == "Laptop"

    updated_payload = {**SAMPLE_SALE, "region": "West", "quantity": 3}
    put_resp = client.put(f"/sales/{sale_id}", json=updated_payload)
    assert put_resp.status_code == 200
    assert put_resp.json()["region"] == "West"
    assert put_resp.json()["quantity"] == 3
    assert put_resp.json()["revenue"] == 2999.97

    del_resp = client.delete(f"/sales/{sale_id}")
    assert del_resp.status_code == 204

    assert client.get(f"/sales/{sale_id}").status_code == 404
    assert client.put(f"/sales/{sale_id}", json=updated_payload).status_code == 404
    assert client.delete(f"/sales/{sale_id}").status_code == 404


def test_sales_pagination(client_and_session) -> None:
    client, _ = client_and_session
    for i in range(5):
        resp = client.post("/sales", json={**SAMPLE_SALE, "quantity": i + 1})
        assert resp.status_code == 201

    page = client.get("/sales", params={"limit": 2, "offset": 2})
    assert page.status_code == 200
    quantities = [item["quantity"] for item in page.json()]
    assert quantities == [3, 4]

    assert client.get("/sales", params={"limit": 0}).status_code == 422
    assert client.get("/sales", params={"offset": -1}).status_code == 422


@pytest.mark.parametrize(
    "bad_payload",
    [
        {**SAMPLE_SALE, "sale_date": "2026-02-30"},
        {**SAMPLE_SALE, "region": "Central"},
        {**SAMPLE_SALE, "quantity": 0},
        {**SAMPLE_SALE, "unit_price": -5.0},
        {**SAMPLE_SALE, "product": "   "},
    ],
)
def test_sales_validation_errors(client_and_session, bad_payload: dict) -> None:
    client, _ = client_and_session
    assert client.post("/sales", json=bad_payload).status_code == 422


def test_history_list_and_delete(client_and_session) -> None:
    client, session_factory = client_and_session
    with session_factory() as db:
        e1 = QueryHistory(
            question="First question",
            generated_sql="SELECT COUNT(*) FROM sales",
            result_json="[[1]]",
            answer="There is 1 sale.",
            status="success",
            error=None,
            response_time_ms=100,
        )
        e2 = QueryHistory(
            question="Second question",
            generated_sql=None,
            result_json=None,
            answer=None,
            status="error",
            error="Ollama unavailable",
            response_time_ms=50,
        )
        db.add_all([e1, e2])
        db.commit()
        first_id = e1.id
        second_id = e2.id

    list_resp = client.get("/history")
    assert list_resp.status_code == 200
    items = list_resp.json()
    assert [item["id"] for item in items] == [second_id, first_id]

    assert client.delete(f"/history/{second_id}").status_code == 204
    assert client.delete(f"/history/{second_id}").status_code == 404
    remaining = client.get("/history").json()
    assert [item["id"] for item in remaining] == [first_id]
