import pymysql
from pymysql.cursors import DictCursor
from flask import current_app


def get_conn():
    c = current_app.config
    return pymysql.connect(
        host=c["DB_HOST"], port=c["DB_PORT"],
        user=c["DB_USER"], password=c["DB_PASSWORD"],
        database=c["DB_NAME"], charset="utf8mb4",
        cursorclass=DictCursor, autocommit=True,
    )


def query(sql, params=None):
    """Run a SELECT and return a list of dict rows."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return cur.fetchall()
    finally:
        conn.close()


def execute(sql, params=None):
    """Run an INSERT/UPDATE/DELETE and return the last inserted id."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return cur.lastrowid
    finally:
        conn.close()