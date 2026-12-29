from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.database import get_db_path

MAX_ROWS = 100
TIMEOUT_SECONDS = 5.0
ALLOWED_TABLE = "sales"

FORBIDDEN_KEYWORDS = frozenset(
    {
        "ALTER",
        "ANALYZE",
        "ATTACH",
        "BEGIN",
        "COMMIT",
        "CREATE",
        "DELETE",
        "DETACH",
        "DROP",
        "EXPLAIN",
        "INSERT",
        "PRAGMA",
        "REINDEX",
        "RELEASE",
        "REPLACE",
        "ROLLBACK",
        "SAVEPOINT",
        "TRIGGER",
        "UPDATE",
        "VACUUM",
        "VIEW",
    }
)

ALLOWED_FUNCTIONS = frozenset(
    {
        # Aggregates
        "avg",
        "count",
        "group_concat",
        "max",
        "min",
        "sum",
        "total",
        # Date / time
        "date",
        "datetime",
        "julianday",
        "strftime",
        "time",
        "unixepoch",
        # Math / numeric
        "abs",
        "round",
        # Conditional / null handling
        "coalesce",
        "ifnull",
        "iif",
        "nullif",
        # String / matching / misc safe built-ins
        "concat",
        "concat_ws",
        "glob",
        "instr",
        "length",
        "like",
        "lower",
        "ltrim",
        "printf",
        "replace",
        "rtrim",
        "substr",
        "substring",
        "trim",
        "typeof",
        "upper",
    }
)

_WORD_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


class UnsafeSQLError(ValueError):
    """Raised when generated SQL fails validation or safety checks."""


class SQLTimeoutError(UnsafeSQLError):
    """Raised when a SQL query exceeds the allowed execution time."""


@dataclass(frozen=True)
class QueryResult:
    sql: str
    columns: list[str]
    rows: list[list[Any]]


def _strip_literals_and_check_comments(sql: str) -> str:
    """Scan SQL outside string literals, rejecting comments and multiple statements."""
    out: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_double = False
    saw_semicolon = False

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if in_single:
            if ch == "'" and nxt == "'":
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue

        if in_double:
            if ch == '"' and nxt == '"':
                i += 2
                continue
            if ch == '"':
                in_double = False
            else:
                out.append(ch)
            i += 1
            continue

        if ch == "-" and nxt == "-":
            raise UnsafeSQLError("SQL comments are not allowed.")
        if ch == "/" and nxt == "*":
            raise UnsafeSQLError("SQL comments are not allowed.")

        if saw_semicolon and not ch.isspace():
            raise UnsafeSQLError("Only a single SQL statement is allowed.")

        if ch == ";":
            saw_semicolon = True
            i += 1
            continue

        if ch == "'":
            in_single = True
            out.append(" '' ")
            i += 1
            continue

        if ch == '"':
            in_double = True
            out.append(" ")
            i += 1
            continue

        out.append(ch)
        i += 1

    if in_single or in_double:
        raise UnsafeSQLError("Unterminated string or identifier literal.")

    return "".join(out)


def validate_sql(sql: str) -> str:
    """Validate that sql is a single read-only SELECT statement."""
    if not isinstance(sql, str) or not sql.strip():
        raise UnsafeSQLError("SQL query must not be empty.")

    stripped = sql.strip()
    skeleton = _strip_literals_and_check_comments(stripped)

    if stripped.endswith(";"):
        stripped = stripped[:-1].strip()
    if not stripped:
        raise UnsafeSQLError("SQL query must not be empty.")

    tokens = [tok.upper() for tok in _WORD_RE.findall(skeleton)]
    if not tokens or tokens[0] != "SELECT":
        raise UnsafeSQLError("Only SELECT queries are allowed.")

    for tok in tokens:
        if tok in FORBIDDEN_KEYWORDS:
            raise UnsafeSQLError(f"Forbidden SQL keyword: {tok}")

    return stripped


def _sales_authorizer(
    action: int,
    arg1: str | None,
    arg2: str | None,
    db_name: str | None,
    trigger_name: str | None,
) -> int:
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK

    if action == sqlite3.SQLITE_READ:
        if arg1 is not None and arg1.lower() == ALLOWED_TABLE:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    if action == sqlite3.SQLITE_FUNCTION:
        if arg2 is not None and arg2.lower() in ALLOWED_FUNCTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    return sqlite3.SQLITE_DENY


def _open_readonly_connection(
    db_path: Path,
    timeout_seconds: float,
) -> sqlite3.Connection:
    resolved = db_path.resolve()
    encoded = quote(resolved.as_posix(), safe="/:")
    uri = f"file:{encoded}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=timeout_seconds)
    conn.execute("PRAGMA query_only = ON")
    conn.set_authorizer(_sales_authorizer)
    return conn


def _to_json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def execute_safe_sql(
    sql: str,
    db_path: Path | None = None,
    max_rows: int = MAX_ROWS,
    timeout_seconds: float = TIMEOUT_SECONDS,
) -> QueryResult:
    """Validate and execute a single SELECT query safely against the sales table."""
    clean_sql = validate_sql(sql)
    target_path = db_path.resolve() if db_path is not None else get_db_path()

    conn = _open_readonly_connection(target_path, timeout_seconds=timeout_seconds)
    deadline = time.monotonic() + timeout_seconds

    def _progress_handler() -> int:
        return 1 if time.monotonic() >= deadline else 0

    conn.set_progress_handler(_progress_handler, 10_000)
    try:
        cursor = conn.execute(clean_sql)
        columns = [desc[0] for desc in (cursor.description or ())]
        fetched = cursor.fetchmany(max_rows)
        rows = [[_to_json_safe(cell) for cell in row] for row in fetched]
        return QueryResult(sql=clean_sql, columns=columns, rows=rows)
    except sqlite3.DatabaseError as exc:
        message = str(exc)
        if "interrupted" in message.lower():
            raise SQLTimeoutError(
                f"Query timed out after {timeout_seconds:g} seconds."
            ) from exc
        raise UnsafeSQLError(f"SQL execution rejected: {message}") from exc
    finally:
        conn.set_progress_handler(None, 0)
        conn.close()
