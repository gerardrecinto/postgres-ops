"""pg_stat_statements: the query that costs the most is often not the slowest one."""
from .common import connect, PRIMARY


def run():
    with connect(PRIMARY) as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
        c.execute("DROP TABLE IF EXISTS events")
        c.execute("CREATE TABLE events(id serial primary key, device int, body text)")
        c.execute("INSERT INTO events(device, body) SELECT g % 5000, repeat('x', 80) FROM generate_series(1, 100000) g")
        c.execute("ANALYZE events")
        c.execute("SELECT pg_stat_statements_reset()")

        def workload():
            for device in range(300):
                c.execute("SELECT count(body) FROM events WHERE device = %s", (device,), prepare=False)
            c.execute("SELECT count(DISTINCT device) FROM events")

        def top():
            rows = c.execute("""
                SELECT query, calls, mean_exec_time, total_exec_time, shared_blks_hit + shared_blks_read
                FROM pg_stat_statements WHERE query LIKE '%FROM events%' ORDER BY total_exec_time DESC""").fetchall()
            return [{"query": q[:48], "calls": n, "mean_ms": round(m, 2), "total_ms": round(t), "blocks": b} for q, n, m, t, b in rows]

        workload()
        before = top()
        c.execute("CREATE INDEX CONCURRENTLY events_device ON events(device)")
        c.execute("SELECT pg_stat_statements_reset()")
        workload()
        return {"before_index": before, "after_index": top()}
