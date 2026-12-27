# postgres-ops

Break a real PostgreSQL primary and replica on your laptop, then see how to diagnose and fix it: failover, restore, connection limits, deadlocks, slow queries, migrations and bloat. An OpenTofu/Terraform module for RDS is included and validated.

[Site](https://gerardrecinto.github.io/postgres-ops/) | [Recorded output](docs/DEMO_OUTPUT.txt)

## Run it

```bash
git clone https://github.com/gerardrecinto/postgres-ops && cd postgres-ops
./scripts/demo.sh          # every lab, about a minute, cleans up after itself
```

Needs Docker running and Python 3.10 or newer. Uses host ports 55432 (primary), 55433 (replica) and 56432 (PgBouncer).

To poke at it yourself, keep it up:

```bash
docker compose up -d --wait
docker compose exec primary psql -U postgres lab
docker compose down -v     # when you are done
```

To run the 17 tests: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`, start the stack, then `.venv/bin/pytest -q`.

## Observed

| Scenario | What happened |
|---|---|
| Replica after 1,000 rows on primary | Same 1,000 rows, `pg_is_in_recovery()` true, a write fails with `ReadOnlySqlTransaction` |
| Replay paused, 5,000 rows written | Replica still serves 1,000 rows, primary shows 1.68 MB behind in `pg_stat_replication`, caught up in 0.2 s after resume |
| Long reader, then `ALTER TABLE ... ADD COLUMN`, then a plain `INSERT` | The ALTER waited 3.0 s for the reader and the INSERT behind it waited 2.3 s |
| Same with `lock_timeout = '300ms'` | ALTER gave up after 0.3 s, the INSERT took 0 s, retry succeeded once the reader finished |
| `CREATE INDEX CONCURRENTLY` cancelled | An INVALID index stays behind (`indisvalid = false`). Drop it and run again |
| `CHECK ... NOT VALID`, then `VALIDATE CONSTRAINT` | Added unvalidated, validated in a separate step |
| 1M rows, customer 1 owns 90% | Rare customer: Index Scan 0.05 ms. Customer 1: Seq Scan 61 ms, because an index would not help |
| Full vs partial index for `status = 'pending'` (1% of rows) | 6.96 MB vs 0.24 MB |
| 600k rows flipped to pending, no `ANALYZE` | Planner estimated 17,107 rows, 603,877 came back. After `ANALYZE`: 607,633 |
| 3 full-table updates with a REPEATABLE READ transaction open | 300,000 dead tuples, `VACUUM` removed none. After the transaction ended: 0 dead, file still 53 MB. `VACUUM FULL`: 13 MB |
| Replica stopped, 100k rows written, replication slot kept | Primary retained 63.9 MB of WAL, back to 0 after the replica caught up |
| Primary killed while a client writes, replica promoted | First write on the new primary after 0.43 s. Of 5,998 rows the client was told were saved, 1 was gone |
| 150 clients, `max_connections` 100 | Direct: 52 refused. Through PgBouncer: 0 refused, on 5 server connections |
| `SET` through a transaction-mode pooler | Another client saw the value. `SET LOCAL` in a transaction did not leak |
| Two transfers lock the same rows in opposite order | One rolls back as a deadlock. Same lock order: both commit |
| One session leaves a transaction open | 2 sessions wait. `pg_blocking_pids()` finds the one to end, and both finish |
| 300 lookups at 2.7 ms, one report at 10 ms | The lookups cost 821 ms in total, the report 10. An index took all 300 lookups to 4 ms |
| App, report and owner roles | The app cannot drop its table, the report login cannot delete |
| Base backup, 500 more rows, `DELETE FROM orders`, restore to the second before | 0 rows after the delete, 1,500 rows after recovery |

Measured on a laptop. Full output in [docs/DEMO_OUTPUT.txt](docs/DEMO_OUTPUT.txt).

## Trade-offs

| Choice | Alternative | What it costs | When I would switch |
|---|---|---|---|
| Physical streaming replication | Logical replication | Replica is the whole cluster, same major version, no partial tables | Upgrading majors with little downtime, or replicating a subset of tables |
| Replication slot for the replica | No slot, WAL archive only | A dead replica makes the primary keep WAL (63.9 MB here after 100k rows), which fills disk if nobody notices | A replica that can be rebuilt cheaply, with `max_slot_wal_keep_size` as the backstop |
| `lock_timeout` plus retry for DDL | Run DDL and wait | A migration can fail and has to be retried | Never for tables under write load |
| Batched `UPDATE` backfill | One statement | Slower overall, more WAL churn, needs a way to resume | Tables small enough that one statement finishes in seconds |
| PgBouncer in transaction mode | Session mode | Session state breaks: `SET`, advisory locks, `LISTEN` | The app depends on session features |
| `VACUUM`, `VACUUM FULL` only on a window | `pg_repack` | `VACUUM FULL` takes ACCESS EXCLUSIVE and rewrites the table | Large hot tables where a lock is not acceptable (needs the extension, not run here) |
| Base backup plus WAL archive | Snapshot-only backups | More moving parts to monitor, archive gaps break recovery | RDS, where `backup_retention_period` gives the same window managed |

## RDS module

[`infra/rds/main.tf`](infra/rds/main.tf): Multi-AZ PostgreSQL 16, encrypted gp3, master password in Secrets Manager (`manage_master_user_password`), 14-day PITR window, parameter group that logs slow statements and lock waits and forces TLS, read replicas, and alarms for replica lag, free storage and transaction ID age. `terraform validate` passes. It has not been applied and no AWS resources were created.

Multi-AZ and read replicas do different jobs. Multi-AZ keeps a synchronous standby for failover, and on an instance deployment you cannot read from it. A read replica is asynchronous and is for reads. A replica is not a backup: a bad `DELETE` copies over too.

## Limits

One laptop, small tables, one replica. The times show the shape of a problem, not what your hardware will do. Promotion here is a script calling `pg_promote()`: detecting the failure, moving clients over and fencing the old primary are not covered, and they take most of the time in a real failover. Traffic to PgBouncer and PostgreSQL has no TLS here. The RDS module forces it.
