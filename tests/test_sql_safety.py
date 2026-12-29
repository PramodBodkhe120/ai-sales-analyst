import sqlite3
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from app.database import init_db, make_engine
from app.models import QueryHistory
from app.sql_safety import (
    MAX_ROWS,
    TIMEOUT_SECONDS,
    SQLTimeoutError,
    UnsafeSQLError,
    _open_readonly_connection,
    execute_safe_sql,
)
from seed import seed_database


@pytest.fixture()
def populated_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "safety_test.db"
    seed_database(db_path, count=150, seed=42)
    engine = make_engine(db_path)
    try:
        init_db(engine)
        with sessionmaker(bind=engine)() as db:
            db.add(
                QueryHistory(
                    question="secret question",
                    generated_sql="SELECT 1",
                    result_json="[[1]]",
                    answer="secret",
                    status="success",
                    error=None,
                    response_time_ms=10,
                )
            )
            db.commit()
    finally:
        engine.dispose()
    return db_path


def test_defaults_match_requirements() -> None:
    assert MAX_ROWS == 100
    assert TIMEOUT_SECONDS == 5.0


@pytest.mark.parametrize(
    "bad_sql",
    [
        "DELETE FROM sales",
        "DELETE FROM sales WHERE id = 1",
        "DROP TABLE sales",
        "DROP TABLE query_history",
        "UPDATE sales SET quantity = 999 WHERE id = 1",
        "INSERT INTO sales (sale_date, product, category, region, quantity, unit_price) VALUES ('2026-01-01', 'X', 'Y', 'North', 1, 1.0)",
        "SELECT * FROM sales; DELETE FROM sales",
        "SELECT * FROM sales; SELECT * FROM sales",
        "SELECT * FROM query_history",
        "SELECT question FROM query_history LIMIT 1",
        "SELECT * FROM sqlite_master",
        "PRAGMA table_info(sales)",
        "ATTACH DATABASE 'other.db' AS other",
        "SELECT * FROM sales -- comment",
        "SELECT /* comment */ * FROM sales",
        "WITH cte AS (SELECT * FROM sales) SELECT * FROM cte",
        "",
        "   ",
    ],
)
def test_unsafe_sql_rejected(populated_db: Path, bad_sql: str) -> None:
    with pytest.raises(UnsafeSQLError):
        execute_safe_sql(bad_sql, db_path=populated_db)


@pytest.mark.parametrize(
    "direct_sql",
    [
        "DELETE FROM sales",
        "DROP TABLE sales",
        "UPDATE sales SET quantity = 5",
        "SELECT * FROM query_history",
        "SELECT name FROM sqlite_master",
        "SELECT hex(zeroblob(1000)) FROM sales LIMIT 1",
    ],
)
def test_authorizer_blocks_bypass(populated_db: Path, direct_sql: str) -> None:
    conn = _open_readonly_connection(populated_db, timeout_seconds=5.0)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(direct_sql).fetchall()
    finally:
        conn.close()


def test_aggregate_and_date_functions_work(populated_db: Path) -> None:
    result = execute_safe_sql(
        """
        SELECT
            strftime('%Y-%m', sale_date) AS month,
            COUNT(*) AS num_sales,
            ROUND(SUM(quantity * unit_price), 2) AS revenue,
            ROUND(AVG(unit_price), 2) AS avg_price,
            MIN(sale_date) AS first_date,
            MAX(sale_date) AS last_date
        FROM sales
        WHERE date(sale_date) >= date('2026-01-01')
        GROUP BY month
        ORDER BY month
        """,
        db_path=populated_db,
    )
    assert result.columns == [
        "month",
        "num_sales",
        "revenue",
        "avg_price",
        "first_date",
        "last_date",
    ]
    assert len(result.rows) > 0
    assert sum(row[1] for row in result.rows) == 150


def test_safe_select_with_trailing_semicolon_and_string_literal(populated_db: Path) -> None:
    result = execute_safe_sql(
        "SELECT COUNT(*) AS cnt FROM sales WHERE product != 'DROP TABLE sales';",
        db_path=populated_db,
    )
    assert result.columns == ["cnt"]
    assert result.rows == [[150]]


def test_like_and_case_work(populated_db: Path) -> None:
    result = execute_safe_sql(
        """
        SELECT
            region,
            SUM(CASE WHEN product LIKE '%Desk%' THEN quantity ELSE 0 END) AS desk_units
        FROM sales
        GROUP BY region
        ORDER BY region
        """,
        db_path=populated_db,
    )
    assert len(result.rows) == 4


def test_max_100_rows_enforced(populated_db: Path) -> None:
    result = execute_safe_sql("SELECT * FROM sales ORDER BY id", db_path=populated_db)
    assert len(result.rows) == 100


def test_query_timeout_enforced(populated_db: Path) -> None:
    with pytest.raises(SQLTimeoutError):
        execute_safe_sql(
            "SELECT COUNT(*) FROM sales a, sales b, sales c",
            db_path=populated_db,
            timeout_seconds=0.02,
        )
