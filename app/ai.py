from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"
DEFAULT_MODEL = "llama3.2:3b"
DEFAULT_TIMEOUT_SECONDS = 60.0

SQL_SYSTEM_PROMPT = """You are a SQLite query generator for a sales database.
Only this table is accessible:
CREATE TABLE sales (
    id INTEGER PRIMARY KEY,
    sale_date TEXT NOT NULL,      -- ISO date 'YYYY-MM-DD'
    product TEXT NOT NULL,        -- e.g. 'Laptop', 'Smartphone', 'Headphones', 'Standing Desk', 'Ergonomic Chair', 'Monitor Arm', 'Mechanical Keyboard', 'Wireless Mouse', 'Desk Lamp', 'Air Purifier'
    category TEXT NOT NULL,       -- one of: 'Accessories', 'Electronics', 'Home', 'Office'
    region TEXT NOT NULL,         -- one of: 'North', 'South', 'East', 'West'
    quantity INTEGER NOT NULL,
    unit_price REAL NOT NULL
);

Rules:
- Output EXACTLY ONE SQLite SELECT query and nothing else.
- Do not include explanations, markdown fences, or SQL comments.
- Do not use WITH CTEs or multiple statements.
- Revenue is NOT a stored column; calculate it as (quantity * unit_price).
- Use only the sales table; never reference any other table.
- Use SQLite date functions like strftime('%Y-%m', sale_date) when filtering or grouping by month or date.
- Round monetary totals to 2 decimal places with ROUND(..., 2) when helpful.
"""

ANSWER_SYSTEM_PROMPT = """You are a concise sales analyst.
Answer the user's question in EXACTLY ONE clear sentence using ONLY the provided SQL result columns and rows.
Do not mention SQL or queries, do not invent any numbers or facts not present in the rows, and if there are no rows, state that no matching sales records were found.
"""

_FENCE_RE = re.compile(r"^```(?:sql)?\s*(.*?)\s*```$", re.IGNORECASE | re.DOTALL)


class OllamaError(RuntimeError):
    """Raised when communicating with the local Ollama server fails."""


class OllamaTimeoutError(OllamaError):
    """Raised when a request to the local Ollama server times out."""


def get_ollama_model() -> str:
    return os.getenv("OLLAMA_MODEL", DEFAULT_MODEL)


def get_ollama_timeout() -> float:
    raw = os.getenv("OLLAMA_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS))
    return float(raw)


def _extract_sql(raw: str) -> str:
    cleaned = raw.strip()
    match = _FENCE_RE.match(cleaned)
    if match:
        cleaned = match.group(1).strip()
    return cleaned


def _chat(messages: list[dict[str, str]]) -> str:
    model = get_ollama_model()
    timeout = get_ollama_timeout()
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0},
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(OLLAMA_CHAT_URL, json=payload)
            response.raise_for_status()
            data = response.json()
    except httpx.TimeoutException as exc:
        raise OllamaTimeoutError(
            f"Ollama request timed out after {timeout:g} seconds."
        ) from exc
    except httpx.HTTPError as exc:
        raise OllamaError(f"Ollama request failed: {exc}") from exc
    except ValueError as exc:
        raise OllamaError("Ollama returned invalid JSON.") from exc

    content = data.get("message", {}).get("content")
    if not isinstance(content, str) or not content.strip():
        raise OllamaError("Ollama returned an empty response.")
    return content


def generate_sql(question: str) -> str:
    raw = _chat(
        [
            {"role": "system", "content": SQL_SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ]
    )
    return _extract_sql(raw)


def generate_answer(
    question: str,
    columns: list[str],
    rows: list[list[Any]],
) -> str:
    result_payload = json.dumps({"columns": columns, "rows": rows}, ensure_ascii=False)
    user_prompt = (
        f"Question: {question}\n"
        f"Query result (JSON): {result_payload}\n"
        "Write exactly one sentence answering the question using only these rows."
    )
    raw = _chat(
        [
            {"role": "system", "content": ANSWER_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]
    )
    return " ".join(raw.split())
