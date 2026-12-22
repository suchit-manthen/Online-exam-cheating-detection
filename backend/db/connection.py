import psycopg2
from config import DATABASE_URL

def get_db():
    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL is not configured. Set it in backend/.env or environment variables."
        )
    conn = psycopg2.connect(DATABASE_URL)
    return conn, conn.cursor()
