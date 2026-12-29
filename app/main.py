import json
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import OllamaError, OllamaTimeoutError, generate_answer, generate_sql
from app.database import get_db, init_db
from app.models import QueryHistory, Sale
from app.schemas import AskRequest, AskResponse, HistoryRead, SaleCreate, SaleRead, SaleUpdate
from app.sql_safety import SQLTimeoutError, UnsafeSQLError, execute_safe_sql


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="AI Sales Analyst", lifespan=lifespan)


def _save_history(
    db: Session,
    *,
    question: str,
    generated_sql: str | None,
    result_json: str | None,
    answer: str | None,
    status_value: str,
    error: str | None,
    response_time_ms: int,
) -> None:
    db.add(
        QueryHistory(
            question=question,
            generated_sql=generated_sql,
            result_json=result_json,
            answer=answer,
            status=status_value,
            error=error,
            response_time_ms=response_time_ms,
        )
    )
    db.commit()


def _session_db_path(db: Session) -> Path | None:
    bind = db.get_bind()
    database = getattr(getattr(bind, "url", None), "database", None)
    if database and database != ":memory:":
        return Path(database)
    return None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/sales", response_model=SaleRead, status_code=status.HTTP_201_CREATED)
def create_sale(payload: SaleCreate, db: Session = Depends(get_db)) -> Sale:
    sale = Sale(
        sale_date=payload.sale_date.isoformat(),
        product=payload.product,
        category=payload.category,
        region=payload.region,
        quantity=payload.quantity,
        unit_price=payload.unit_price,
    )
    db.add(sale)
    db.commit()
    db.refresh(sale)
    return sale


@app.get("/sales", response_model=list[SaleRead])
def list_sales(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[Sale]:
    stmt = select(Sale).order_by(Sale.id).offset(offset).limit(limit)
    return list(db.scalars(stmt).all())


@app.get("/sales/{sale_id}", response_model=SaleRead)
def get_sale(sale_id: int, db: Session = Depends(get_db)) -> Sale:
    sale = db.get(Sale, sale_id)
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sale not found")
    return sale


@app.put("/sales/{sale_id}", response_model=SaleRead)
def update_sale(
    sale_id: int,
    payload: SaleUpdate,
    db: Session = Depends(get_db),
) -> Sale:
    sale = db.get(Sale, sale_id)
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sale not found")

    sale.sale_date = payload.sale_date.isoformat()
    sale.product = payload.product
    sale.category = payload.category
    sale.region = payload.region
    sale.quantity = payload.quantity
    sale.unit_price = payload.unit_price
    db.commit()
    db.refresh(sale)
    return sale


@app.delete("/sales/{sale_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_sale(sale_id: int, db: Session = Depends(get_db)) -> Response:
    sale = db.get(Sale, sale_id)
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sale not found")

    db.delete(sale)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/ai/ask", response_model=AskResponse)
def ask_ai(payload: AskRequest, db: Session = Depends(get_db)) -> AskResponse:
    start = time.perf_counter()
    generated_sql: str | None = None
    result_json: str | None = None

    try:
        generated_sql = generate_sql(payload.question)
    except OllamaTimeoutError as exc:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        _save_history(
            db,
            question=payload.question,
            generated_sql=None,
            result_json=None,
            answer=None,
            status_value="error",
            error=str(exc),
            response_time_ms=elapsed_ms,
        )
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except OllamaError as exc:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        _save_history(
            db,
            question=payload.question,
            generated_sql=None,
            result_json=None,
            answer=None,
            status_value="error",
            error=str(exc),
            response_time_ms=elapsed_ms,
        )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    try:
        query_result = execute_safe_sql(generated_sql, db_path=_session_db_path(db))
    except SQLTimeoutError as exc:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        _save_history(
            db,
            question=payload.question,
            generated_sql=generated_sql,
            result_json=None,
            answer=None,
            status_value="error",
            error=str(exc),
            response_time_ms=elapsed_ms,
        )
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except UnsafeSQLError as exc:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        _save_history(
            db,
            question=payload.question,
            generated_sql=generated_sql,
            result_json=None,
            answer=None,
            status_value="error",
            error=str(exc),
            response_time_ms=elapsed_ms,
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    result_json = json.dumps(
        {"columns": query_result.columns, "rows": query_result.rows},
        ensure_ascii=False,
    )

    try:
        answer = generate_answer(payload.question, query_result.columns, query_result.rows)
    except OllamaTimeoutError as exc:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        _save_history(
            db,
            question=payload.question,
            generated_sql=query_result.sql,
            result_json=result_json,
            answer=None,
            status_value="error",
            error=str(exc),
            response_time_ms=elapsed_ms,
        )
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except OllamaError as exc:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        _save_history(
            db,
            question=payload.question,
            generated_sql=query_result.sql,
            result_json=result_json,
            answer=None,
            status_value="error",
            error=str(exc),
            response_time_ms=elapsed_ms,
        )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    elapsed_ms = int((time.perf_counter() - start) * 1000)
    _save_history(
        db,
        question=payload.question,
        generated_sql=query_result.sql,
        result_json=result_json,
        answer=answer,
        status_value="success",
        error=None,
        response_time_ms=elapsed_ms,
    )
    return AskResponse(
        answer=answer,
        sql=query_result.sql,
        columns=query_result.columns,
        rows=query_result.rows,
        response_time_ms=elapsed_ms,
    )


@app.get("/history", response_model=list[HistoryRead])
def list_history(db: Session = Depends(get_db)) -> list[QueryHistory]:
    stmt = select(QueryHistory).order_by(QueryHistory.id.desc())
    return list(db.scalars(stmt).all())


@app.delete("/history/{history_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_history(history_id: int, db: Session = Depends(get_db)) -> Response:
    entry = db.get(QueryHistory, history_id)
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="History entry not found",
        )

    db.delete(entry)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
