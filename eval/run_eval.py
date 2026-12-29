from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.ai import OllamaError, generate_sql
from app.sql_safety import UnsafeSQLError, execute_safe_sql


def _normalize_cell(value: Any) -> tuple[str, Any]:
    if value is None:
        return ("none", "")
    if isinstance(value, bool):
        return ("bool", int(value))
    if isinstance(value, (int, float)):
        return ("num", round(float(value), 2))
    return ("str", str(value))


def _normalize_row(row: list[Any]) -> tuple[tuple[str, Any], ...]:
    return tuple(sorted(_normalize_cell(cell) for cell in row))


def results_match(
    expected_rows: list[list[Any]],
    actual_rows: list[list[Any]],
    *,
    ordered: bool = False,
) -> bool:
    norm_expected = [_normalize_row(row) for row in expected_rows]
    norm_actual = [_normalize_row(row) for row in actual_rows]
    if ordered:
        return norm_expected == norm_actual
    return sorted(norm_expected) == sorted(norm_actual)


def run_evaluation(
    questions_path: Path,
    db_path: Path,
    split: str = "all",
) -> dict[str, Any]:
    with questions_path.open("r", encoding="utf-8") as f:
        items = json.load(f)

    if split != "all":
        items = [item for item in items if item["split"] == split]

    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    times_ms: list[int] = []
    split_counts: dict[str, list[int]] = {}

    for item in items:
        qid = item["id"]
        item_split = item["split"]
        question = item["question"]
        reference_sql = item["reference_sql"]
        ordered = "order by" in reference_sql.lower()

        expected = execute_safe_sql(reference_sql, db_path=db_path)

        start = time.perf_counter()
        generated_sql: str | None = None
        actual_rows: list[list[Any]] | None = None
        error: str | None = None
        passed = False

        try:
            generated_sql = generate_sql(question)
            actual = execute_safe_sql(generated_sql, db_path=db_path)
            actual_rows = actual.rows
            passed = results_match(expected.rows, actual.rows, ordered=ordered)
            if not passed:
                error = "Result mismatch"
        except (OllamaError, UnsafeSQLError) as exc:
            error = str(exc)

        elapsed_ms = int((time.perf_counter() - start) * 1000)
        times_ms.append(elapsed_ms)

        bucket = split_counts.setdefault(item_split, [0, 0])
        bucket[1] += 1
        if passed:
            bucket[0] += 1

        record = {
            "id": qid,
            "split": item_split,
            "question": question,
            "passed": passed,
            "reference_sql": reference_sql,
            "generated_sql": generated_sql,
            "expected_rows": expected.rows,
            "actual_rows": actual_rows,
            "error": error,
            "response_time_ms": elapsed_ms,
        }
        results.append(record)
        status_label = "PASS" if passed else "FAIL"
        print(f"[{status_label}] #{qid:02d} ({item_split}) {elapsed_ms}ms - {question}")
        if not passed:
            failures.append(record)

    total = len(results)
    passed_count = sum(1 for r in results if r["passed"])
    accuracy = (passed_count / total * 100.0) if total else 0.0
    avg_time_ms = (sum(times_ms) / total) if total else 0.0

    print("\n=== SUMMARY ===")
    print(f"Total: {passed_count}/{total} passed ({accuracy:.1f}% accuracy)")
    for s_name in sorted(split_counts):
        s_pass, s_total = split_counts[s_name]
        s_acc = (s_pass / s_total * 100.0) if s_total else 0.0
        print(f"  {s_name}: {s_pass}/{s_total} ({s_acc:.1f}%)")
    print(f"Failures: {len(failures)}")
    print(f"Average response time (SQL gen + exec): {avg_time_ms:.1f} ms")

    if failures:
        print("\n=== FAILURES ===")
        for fail in failures:
            print(f"- #{fail['id']:02d} ({fail['split']}): {fail['question']}")
            print(f"  Error:    {fail['error']}")
            print(f"  Expected: {fail['expected_rows']}")
            print(f"  Actual:   {fail['actual_rows']}")
            print(f"  Gen SQL:  {fail['generated_sql']}")
            print(f"  Ref SQL:  {fail['reference_sql']}")

    return {
        "total": total,
        "passed": passed_count,
        "accuracy_pct": round(accuracy, 1),
        "failures": len(failures),
        "avg_response_time_ms": round(avg_time_ms, 1),
        "splits": split_counts,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate AI Sales Analyst SQL generation.")
    parser.add_argument(
        "--questions",
        type=Path,
        default=PROJECT_ROOT / "eval" / "questions.json",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=PROJECT_ROOT / "sales.db",
    )
    parser.add_argument(
        "--split",
        choices=("all", "tune", "test"),
        default="all",
    )
    args = parser.parse_args()
    run_evaluation(questions_path=args.questions, db_path=args.db, split=args.split)


if __name__ == "__main__":
    main()
