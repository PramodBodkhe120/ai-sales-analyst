from pathlib import Path

from sqlalchemy import inspect, select
from sqlalchemy.orm import sessionmaker

from app.database import init_db, make_engine
from app.models import QueryHistory, Sale
from seed import REGIONS, seed_database


def test_tables_and_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    engine = make_engine(db_path)
    try:
        init_db(engine)
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert {"sales", "query_history"}.issubset(tables)

        sales_cols = [c["name"] for c in inspector.get_columns("sales")]
        assert sales_cols == [
            "id",
            "sale_date",
            "product",
            "category",
            "region",
            "quantity",
            "unit_price",
        ]
        assert "revenue" not in sales_cols

        history_cols = [c["name"] for c in inspector.get_columns("query_history")]
        assert history_cols == [
            "id",
            "question",
            "generated_sql",
            "result_json",
            "answer",
            "status",
            "error",
            "response_time_ms",
            "created_at",
        ]
    finally:
        engine.dispose()


def test_seed_data_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "seed_test.db"
    assert seed_database(db_path) == 500
    assert seed_database(db_path) == 0

    engine = make_engine(db_path)
    try:
        session_factory = sessionmaker(bind=engine)
        with session_factory() as db:
            rows = db.scalars(select(Sale).order_by(Sale.id)).all()
            assert len(rows) == 500
            assert all(r.sale_date.startswith("2026-") for r in rows)
            assert len({r.product for r in rows}) == 10
            assert len({r.category for r in rows}) == 4
            assert {r.region for r in rows} == set(REGIONS)
            assert all(r.quantity > 0 and r.unit_price > 0 for r in rows)
    finally:
        engine.dispose()


def test_seed_is_deterministic(tmp_path: Path) -> None:
    db_a = tmp_path / "a.db"
    db_b = tmp_path / "b.db"
    seed_database(db_a)
    seed_database(db_b)

    def fetch_rows(path: Path):
        engine = make_engine(path)
        try:
            with sessionmaker(bind=engine)() as db:
                return [
                    (r.sale_date, r.product, r.category, r.region, r.quantity, r.unit_price)
                    for r in db.scalars(select(Sale).order_by(Sale.id)).all()
                ]
        finally:
            engine.dispose()

    assert fetch_rows(db_a) == fetch_rows(db_b)


def test_query_history_insert(tmp_path: Path) -> None:
    db_path = tmp_path / "history.db"
    engine = make_engine(db_path)
    try:
        init_db(engine)
        with sessionmaker(bind=engine)() as db:
            entry = QueryHistory(
                question="Total sales?",
                generated_sql="SELECT COUNT(*) FROM sales",
                result_json="[[500]]",
                answer="There are 500 sales.",
                status="success",
                error=None,
                response_time_ms=120,
            )
            db.add(entry)
            db.commit()
            saved = db.get(QueryHistory, entry.id)
            assert saved is not None
            assert saved.status == "success"
            assert saved.created_at
    finally:
        engine.dispose()
