from fastapi.middleware.cors import CORSMiddleware
from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from backend.db import get_engine
from backend.models import Base
from backend.accounts import router as accounts_router
from backend.history import router as history_router 
from backend.auth import router as auth_router

engine = get_engine()

app = FastAPI(
    title="LedgerFlow API",
    description="Financial transaction infrastructure",
    version="0.1.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)

Base.metadata.create_all(bind=engine)

app.include_router(auth_router)
app.include_router(accounts_router)
app.include_router(history_router)

@app.get("/health")
def health_check():
    return {
        "service": "LedgerFlow",
        "status": "healthy"
    }


@app.get("/health/db")
def database_health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

        return {
            "database": "PostgreSQL",
            "status": "connected"
        }

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Database connection failed"
        )