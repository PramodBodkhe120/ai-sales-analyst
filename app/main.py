from fastapi import FastAPI

app = FastAPI(title="AI Sales Analyst")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
