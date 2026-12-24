import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, URL

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

database_url = URL.create(
    drivername="postgresql+psycopg",
    username="ledgerflow",
    password=os.environ["POSTGRES_PASSWORD"],
    host="localhost",
    port=5432,
    database="ledgerflow"
)

engine = create_engine(
    database_url,
    pool_pre_ping=True
)