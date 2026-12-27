"""Deadlocks, and finding the one session that holds everybody up."""
import threading
import time

import psycopg

from .common import connect, PRIMARY

BLOCKERS = """
SELECT blocked.pid AS blocked_pid, left(blocked.query, 60) AS blocked_query,
       blocker.pid AS blocker_pid, blocker.state AS blocker_state, left(blocker.query, 60) AS blocker_last_query
FROM pg_stat_activity blocked
CROSS JOIN LATERAL unnest(pg_blocking_pids(blocked.pid)) AS b(pid)
JOIN pg_stat_activity blocker ON blocker.pid = b.pid
WHERE cardinality(pg_blocking_pids(blocker.pid)) = 0  -- only the head of the queue
ORDER BY blocked.query_start
"""


def setup():
    with connect(PRIMARY) as c:
        c.execute("DROP TABLE IF EXISTS accounts")
        c.execute("CREATE TABLE accounts(id int primary key, balance int not null check (balance >= 0))")
        c.execute("INSERT INTO accounts VALUES (1, 100), (2, 100)")


def _transfer(src, dst, in_order, meet, out, name):
    """Move 10 from src to dst. in_order takes the row locks lowest id first."""
    steps = [(src, -10), (dst, 10)]
    if in_order:
        steps.sort()
    try:
        with connect(PRIMARY, autocommit=False) as c:
            c.execute("UPDATE accounts SET balance = balance + %s WHERE id = %s", steps[0][::-1])
            if not in_order:
                meet.wait()  # both sides now hold one row and want the other
            c.execute("UPDATE accounts SET balance = balance + %s WHERE id = %s", steps[1][::-1])
        out[name] = "committed"
    except psycopg.errors.DeadlockDetected:
        out[name] = "deadlock"


def deadlock(in_order=False):
    setup()
    meet, out = threading.Barrier(2), {}
    threads = [threading.Thread(target=_transfer, args=(1, 2, in_order, meet, out, "a")),
               threading.Thread(target=_transfer, args=(2, 1, in_order, meet, out, "b"))]
    t0 = time.time()
    for t in threads: t.start()
    for t in threads: t.join()
    with connect(PRIMARY) as c:
        total = c.execute("SELECT sum(balance) FROM accounts").fetchone()[0]
    return {"results": sorted(out.values()), "seconds": round(time.time() - t0, 2), "total_balance": total}


def find_and_end_blocker():
    """A session leaves a transaction open. Two others pile up behind it. Find it, end it, watch the queue drain."""
    setup()
    done = []
    holder = connect(PRIMARY, autocommit=False)
    holder.execute("UPDATE accounts SET balance = 50 WHERE id = 1")  # and then goes for lunch

    def waiter(n):
        with connect(PRIMARY) as c:
            c.execute("UPDATE accounts SET balance = balance + 1 WHERE id = 1")
            done.append(n)

    threads = [threading.Thread(target=waiter, args=(n,)) for n in range(2)]
    for t in threads: t.start()
    with connect(PRIMARY) as ops:
        for _ in range(50):
            rows = ops.execute(BLOCKERS).fetchall()
            waiting = ops.execute("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'").fetchone()[0]
            if waiting == 2 and rows:
                break
            time.sleep(0.1)
        head = {r[2]: r[3] for r in rows}
        finished_before = len(done)
        ops.execute("SELECT pg_terminate_backend(%s)", (next(iter(head)),))
        for t in threads: t.join(10)
        balance = ops.execute("SELECT balance FROM accounts WHERE id = 1").fetchone()[0]
    holder.close()
    return {"sessions_waiting": waiting, "head_blockers": len(head), "head_state": next(iter(head.values())),
            "finished_before": finished_before, "finished_after": len(done), "balance": balance}
