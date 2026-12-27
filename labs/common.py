import os
import psycopg

PRIMARY = os.environ.get("PRIMARY_DSN", "host=localhost port=55432 dbname=lab user=postgres password=lab")
REPLICA = os.environ.get("REPLICA_DSN", "host=localhost port=55433 dbname=lab user=postgres password=lab")
POOLER = os.environ.get("POOLER_DSN", "host=localhost port=56432 dbname=lab user=postgres password=lab")
POOLER_SHARED = POOLER.replace("dbname=lab", "dbname=lab_shared")


def connect(dsn=PRIMARY, autocommit=True):
    return psycopg.connect(dsn, autocommit=autocommit)


def scalar(conn, sql, params=None):
    return conn.execute(sql, params).fetchone()[0]
