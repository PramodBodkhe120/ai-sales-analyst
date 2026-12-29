import random
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.database import init_db, make_engine
from app.models import Sale

SEED = 42
ROW_COUNT = 500
REGIONS = ("North", "South", "East", "West")

PRODUCTS: tuple[tuple[str, str, float], ...] = (
    ("Laptop", "Electronics", 999.99),
    ("Smartphone", "Electronics", 699.99),
    ("Headphones", "Electronics", 149.99),
    ("Standing Desk", "Office", 449.50),
    ("Ergonomic Chair", "Office", 329.00),
    ("Monitor Arm", "Office", 89.99),
    ("Mechanical Keyboard", "Accessories", 129.99),
    ("Wireless Mouse", "Accessories", 49.99),
    ("Desk Lamp", "Home", 59.99),
    ("Air Purifier", "Home", 199.99),
)


def generate_sales_rows(count: int = ROW_COUNT, seed: int = SEED) -> list[Sale]:
    rng = random.Random(seed)
    start_date = date(2026, 1, 1)
    rows: list[Sale] = []
    for _ in range(count):
        sale_date = (start_date + timedelta(days=rng.randint(0, 364))).isoformat()
        product, category, unit_price = rng.choice(PRODUCTS)
        region = rng.choice(REGIONS)
        quantity = rng.randint(1, 20)
        rows.append(
            Sale(
                sale_date=sale_date,
                product=product,
                category=category,
                region=region,
                quantity=quantity,
                unit_price=unit_price,
            )
        )
    return rows


def seed_database(db_path: Path | None = None, count: int = ROW_COUNT, seed: int = SEED) -> int:
    target_engine = make_engine(db_path)
    init_db(target_engine)
    session_factory = sessionmaker(bind=target_engine, autoflush=False, autocommit=False)
    try:
        with session_factory() as db:
            existing = db.scalar(select(func.count(Sale.id))) or 0
            if existing > 0:
                print(f"Database already has {existing} sales rows; skipping seed.")
                return 0

            rows = generate_sales_rows(count=count, seed=seed)
            db.add_all(rows)
            db.commit()
            print(f"Inserted {len(rows)} sales rows.")
            return len(rows)
    finally:
        target_engine.dispose()


if __name__ == "__main__":
    seed_database()
