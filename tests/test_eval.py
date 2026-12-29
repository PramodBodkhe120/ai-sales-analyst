import json
from pathlib import Path

from app.ai import SQL_SYSTEM_PROMPT
from app.sql_safety import execute_safe_sql
from eval.run_eval import results_match
from seed import seed_database

QUESTIONS_PATH = Path(__file__).resolve().parent.parent / "eval" / "questions.json"


def test_questions_file_structure_and_no_leakage() -> None:
    items = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    assert len(items) == 30
    assert len({item["id"] for item in items}) == 30
    assert len({item["question"] for item in items}) == 30

    tune = [item for item in items if item["split"] == "tune"]
    test = [item for item in items if item["split"] == "test"]
    assert len(tune) == 20
    assert len(test) == 10

    prompt_lower = SQL_SYSTEM_PROMPT.lower()
    for item in test:
        assert item["question"].lower() not in prompt_lower


def test_all_reference_sql_execute_safely(tmp_path: Path) -> None:
    db_path = tmp_path / "eval_ref.db"
    seed_database(db_path)
    items = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))

    for item in items:
        res = execute_safe_sql(item["reference_sql"], db_path=db_path)
        assert isinstance(res.columns, list) and len(res.columns) >= 1
        assert isinstance(res.rows, list)


def test_results_match_logic() -> None:
    assert results_match([["East", 100.0]], [[100, "East"]], ordered=False)
    assert results_match([[12.344]], [[12.34]], ordered=False)
    assert not results_match([[12.34]], [[12.35]], ordered=False)
    assert not results_match([["East", 10], ["West", 5]], [["West", 5], ["East", 10]], ordered=True)
    assert results_match([["East", 10], ["West", 5]], [["West", 5], ["East", 10]], ordered=False)
