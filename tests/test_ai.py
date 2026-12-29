import json
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import ai
from app.database import get_db, init_db, make_engine
from app.main import app
from seed import seed_database


@pytest.fixture()
def client(tmp_path: Path):
    db_path = tmp_path / "ai_test.db"
    seed_database(db_path, count=20, seed=42)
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
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_ollama_request_parameters_and_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "custom-model:1b")
    monkeypatch.setenv("OLLAMA_TIMEOUT_SECONDS", "12.5")

    captured: dict = {}

    class FakeClient:
        def __init__(self, timeout: float):
            captured["timeout"] = timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url: str, json: dict):
            captured["url"] = url
            captured["json"] = json
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            resp.json.return_value = {"message": {"content": "SELECT COUNT(*) FROM sales"}}
            return resp

    monkeypatch.setattr(ai.httpx, "Client", FakeClient)

    sql = ai.generate_sql("How many sales are there?")
    assert sql == "SELECT COUNT(*) FROM sales"
    assert captured["url"] == "http://localhost:11434/api/chat"
    assert captured["timeout"] == 12.5
    assert captured["json"]["model"] == "custom-model:1b"
    assert captured["json"]["stream"] is False
    assert captured["json"]["options"] == {"temperature": 0}


def test_ask_success_saves_history(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.main.generate_sql",
        lambda _q: "```sql\nSELECT COUNT(*) AS total_sales FROM sales;\n```".replace("```sql\n", "").replace("\n```", ""),
    )
    monkeypatch.setattr(
        "app.main.generate_answer",
        lambda _q, _cols, rows: f"There are {rows[0][0]} sales records.",
    )

    resp = client.post("/ai/ask", json={"question": "How many sales records exist?"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["answer"] == "There are 20 sales records."
    assert body["sql"] == "SELECT COUNT(*) AS total_sales FROM sales"
    assert body["columns"] == ["total_sales"]
    assert body["rows"] == [[20]]
    assert isinstance(body["response_time_ms"], int)
    assert body["response_time_ms"] >= 0

    history = client.get("/history").json()
    assert len(history) == 1
    assert history[0]["status"] == "success"
    assert history[0]["error"] is None
    assert json.loads(history[0]["result_json"]) == {
        "columns": ["total_sales"],
        "rows": [[20]],
    }


def test_ask_unsafe_sql_rejected_and_saved(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.main.generate_sql", lambda _q: "DELETE FROM sales")

    resp = client.post("/ai/ask", json={"question": "Delete everything"})
    assert resp.status_code == 400

    history = client.get("/history").json()
    assert len(history) == 1
    assert history[0]["status"] == "error"
    assert history[0]["generated_sql"] == "DELETE FROM sales"
    assert history[0]["error"]


def test_ask_query_history_read_rejected_and_saved(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.main.generate_sql", lambda _q: "SELECT * FROM query_history")

    resp = client.post("/ai/ask", json={"question": "Show previous questions"})
    assert resp.status_code == 400

    history = client.get("/history").json()
    assert len(history) == 1
    assert history[0]["status"] == "error"
    assert history[0]["generated_sql"] == "SELECT * FROM query_history"


def test_ask_ollama_failure_saved(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_q: str) -> str:
        raise ai.OllamaError("Connection refused")

    monkeypatch.setattr("app.main.generate_sql", fail)

    resp = client.post("/ai/ask", json={"question": "Total revenue?"})
    assert resp.status_code == 502

    history = client.get("/history").json()
    assert len(history) == 1
    assert history[0]["status"] == "error"
    assert "Connection refused" in history[0]["error"]


def test_ask_ollama_timeout_saved(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def timeout(_q: str) -> str:
        raise ai.OllamaTimeoutError("Ollama request timed out after 60 seconds.")

    monkeypatch.setattr("app.main.generate_sql", timeout)

    resp = client.post("/ai/ask", json={"question": "Total revenue?"})
    assert resp.status_code == 504

    history = client.get("/history").json()
    assert len(history) == 1
    assert history[0]["status"] == "error"


def test_ask_validates_blank_question(client: TestClient) -> None:
    assert client.post("/ai/ask", json={"question": "   "}).status_code == 422


def test_extract_sql_strips_markdown_fences() -> None:
    raw = "```sql\nSELECT COUNT(*) FROM sales;\n```"
    assert ai._extract_sql(raw) == "SELECT COUNT(*) FROM sales;"
    assert httpx.URL(ai.OLLAMA_CHAT_URL).host == "localhost"
