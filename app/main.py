from fastapi import FastAPI

app = FastAPI(title="AI customer support")


@app.get("/")
def root() -> dict:
    return {
        "name": "AI customer support",
        "status": "ok",
        "health": "/health",
        "docs": "/docs",
    }


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
