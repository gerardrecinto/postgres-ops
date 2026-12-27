"""Connections: running out of them, pooling with PgBouncer, and the bug pooling can add."""
import threading
import time

import psycopg

from .common import connect, scalar, PRIMARY, POOLER, POOLER_SHARED


def _clients(dsn, count, label, queries=5):
    """Open `count` connections at once. Like a web app, each one is mostly idle between short queries."""
    start, lock = threading.Barrier(count), threading.Lock()
    out = {"ok": 0, "refused": 0}

    def client():
        start.wait()
        try:
            # prepare_threshold=None: a prepared statement lives on one server connection, and the pooler moves you around.
            with psycopg.connect(dsn, application_name=label, autocommit=True, prepare_threshold=None, connect_timeout=15) as c:
                for _ in range(queries):
                    c.execute("SELECT pg_sleep(0.005)")
                    time.sleep(0.3)
            result = "ok"
        except psycopg.OperationalError:
            result = "refused"
        with lock:
            out[result] += 1

    threads = [threading.Thread(target=client) for _ in range(count)]
    peak, t0 = 0, time.time()
    with connect(PRIMARY) as watcher:
        for t in threads:
            t.start()
        while any(t.is_alive() for t in threads):
            peak = max(peak, scalar(watcher, "SELECT count(*) FROM pg_stat_activity WHERE application_name = %s", (label,)))
            time.sleep(0.02)
    return {**out, "peak_server_connections": peak, "seconds": round(time.time() - t0, 2)}


def exhaustion(clients=150):
    with connect(PRIMARY) as c:
        limit = int(scalar(c, "SHOW max_connections"))
    return {"max_connections": limit, "clients": clients,
            "direct": _clients(PRIMARY, clients, "direct"), "through_pgbouncer": _clients(POOLER, clients, "pooled")}


def session_state_leak():
    """In transaction mode a plain SET stays on the server connection, so the next client inherits it."""
    with connect(POOLER_SHARED) as a, connect(POOLER_SHARED) as b:
        a.execute("SET app.tenant = 'acme'")
        leaked = scalar(b, "SELECT current_setting('app.tenant', true)")
        a.execute("RESET app.tenant")
        with a.transaction():
            a.execute("SET LOCAL app.tenant = 'acme'")
            inside = scalar(a, "SELECT current_setting('app.tenant', true)")
        after = scalar(b, "SELECT current_setting('app.tenant', true)")
    return {"other_client_sees_after_SET": leaked, "inside_own_transaction": inside,
            "other_client_sees_after_SET_LOCAL": after or None}
