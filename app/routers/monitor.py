"""Is the database healthy, safe and big enough? Admins only. Shows numbers, never anybody's data."""
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import security as sec
from ..database import get_db

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(sec.needs_database), Depends(sec.admin_only)])


@router.get("/database")
def database(db: Session = Depends(get_db)):
    """Safety settings, size and load, with a list of what needs attention."""
    s = db.execute(text("""
        SELECT current_setting('server_version') AS postgresql, postgis_lib_version() AS postgis, current_user AS account,
               r.rolsuper OR r.rolbypassrls AS skips_rls,
               (SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relrowsecurity) AS tables_with_rls,
               COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()), false) AS tls,
               inet_server_addr() IS NULL OR inet_server_addr() <<= '127.0.0.0/8' OR inet_server_addr() = '::1' AS same_computer,
               current_setting('listen_addresses') AS listens_on, current_setting('statement_timeout') AS statement_timeout,
               current_setting('lock_timeout') AS lock_timeout, pg_database_size(current_database()) / 1048576 AS size_mb,
               (SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend') AS connections,
               current_setting('max_connections')::int AS max_connections,
               (SELECT round(100.0 * blks_hit / NULLIF(blks_hit + blks_read, 0), 1)::float FROM pg_stat_database
                WHERE datname = current_database()) AS found_in_memory_percent
        FROM pg_roles r WHERE r.rolname = current_user""")).one()._mapping
    tables = db.execute(text("""
        SELECT relname AS table, n_live_tup AS rows, pg_total_relation_size(relid) / 1024 AS size_kb,
               seq_tup_read AS rows_read_without_index, idx_scan AS index_lookups
        FROM pg_stat_user_tables WHERE schemaname = 'public' ORDER BY pg_total_relation_size(relid) DESC LIMIT 15"""))
    problems = [message for bad, message in (
        (s["skips_rls"], "The app's account skips Row Level Security. Run setup_db.py."),
        (not s["tls"] and not s["same_computer"], "The link to the database is not encrypted."),
        (not {a.strip() for a in s["listens_on"].split(",")} <= {"localhost", "127.0.0.1", "::1"}, "PostgreSQL listens to other computers too. Run lock_database.bat as administrator."),
        (s["statement_timeout"] == "0", "Slow queries are never stopped."),
        (s["connections"] > 0.8 * s["max_connections"], "Over 80% of the connections are in use."),
    ) if bad]
    return {**s, "problems": problems, "tables": [dict(t._mapping) for t in tables]}
