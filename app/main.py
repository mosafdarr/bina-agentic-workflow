"""Application entry point. Wires routers into the FastAPI app."""

from fastapi import FastAPI

from app.routers import scheduling

app = FastAPI(title="bina")

app.include_router(scheduling.router)


@app.get("/health", tags=["health"])
def health() -> dict:
    return {"status": "ok"}
