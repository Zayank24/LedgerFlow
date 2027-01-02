"""Application entry point and FastAPI composition root.

Main use: configure CORS, create database tables, register API routers, and expose
health checks. It composes backend/auth.py, backend/accounts.py, and
backend/history.py and is the backend target used by the Next.js frontend.
"""

from fastapi.middleware.cors import CORSMiddleware
from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from backend.db import get_engine
from backend.models import Base
from backend.accounts import router as accounts_router
from backend.history import router as history_router 
from backend.auth import router as auth_router
from backend.transactions import router as transactions_router
from backend.verification import router as verification_router
from backend.admin import router as admin_router
from backend.routes.reconciliation import router as reconciliation_router
from backend.operations import router as operations_router
from backend.reporting import router as reporting_router

engine = get_engine()

# configure the FastAPI application and browser origins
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

# Create missing model tables at startup; existing schemas still require migrations.
Base.metadata.create_all(bind=engine)

# register authentication, account, and transaction routes
app.include_router(auth_router)
app.include_router(accounts_router)
app.include_router(history_router)
app.include_router(transactions_router)
app.include_router(verification_router)
app.include_router(admin_router)
app.include_router(reconciliation_router)
app.include_router(operations_router)
app.include_router(reporting_router)

# confirm that the API process is running
@app.get("/health")
def health_check():
    return {
        "service": "LedgerFlow",
        "status": "healthy"
    }


# verify that the API can reach PostgreSQL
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
