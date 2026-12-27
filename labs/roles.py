"""Least privilege: one role owns the schema, one writes rows, one reads. Logins get a role and nothing else."""
import psycopg

from .common import connect, PRIMARY

SETUP = """
DROP SCHEMA IF EXISTS shop CASCADE;
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'shop_owner') THEN
    DROP OWNED BY shop_owner, shop_write, shop_read, app_login, report_login;
    DROP ROLE app_login, report_login, shop_write, shop_read, shop_owner;
  END IF;
END $$;
CREATE ROLE shop_owner NOLOGIN;
CREATE ROLE shop_read NOLOGIN;
CREATE ROLE shop_write NOLOGIN;
CREATE ROLE app_login LOGIN PASSWORD 'lab' IN ROLE shop_write;
CREATE ROLE report_login LOGIN PASSWORD 'lab' IN ROLE shop_read;
ALTER ROLE report_login SET statement_timeout = '30s';
CREATE SCHEMA shop AUTHORIZATION shop_owner;
GRANT USAGE ON SCHEMA shop TO shop_read, shop_write;
-- Tables the owner makes later get the same grants. Forgetting this is why a new table is "permission denied".
ALTER DEFAULT PRIVILEGES FOR ROLE shop_owner IN SCHEMA shop GRANT SELECT ON TABLES TO shop_read;
ALTER DEFAULT PRIVILEGES FOR ROLE shop_owner IN SCHEMA shop GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO shop_write;
SET ROLE shop_owner;
CREATE TABLE shop.items(id int primary key, name text);
RESET ROLE;
"""


def _try(user, sql):
    dsn = PRIMARY.replace("user=postgres", f"user={user}")
    try:
        with connect(dsn) as c:
            c.execute(sql)
        return "allowed"
    except psycopg.errors.InsufficientPrivilege:
        return "denied"


def run():
    with connect(PRIMARY) as c:
        c.execute(SETUP)
    return {
        "app inserts a row": _try("app_login", "INSERT INTO shop.items VALUES (1, 'a')"),
        "app drops the table": _try("app_login", "DROP TABLE shop.items"),
        "report reads": _try("report_login", "SELECT * FROM shop.items"),
        "report deletes": _try("report_login", "DELETE FROM shop.items"),
        "report creates in public": _try("report_login", "CREATE TABLE public.mine(id int)"),
    }
