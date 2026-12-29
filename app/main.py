from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db, init_db
from app.models import QueryHistory, Sale
from app.schemas import HistoryRead, SaleCreate, SaleRead, SaleUpdate


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="AI Sales Analyst", lifespan=lifespan)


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
