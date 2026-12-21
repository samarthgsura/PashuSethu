"""The admin diary. Rows can only be added: audit_schema.sql blocks UPDATE, DELETE and TRUNCATE."""
from sqlalchemy import text
from sqlalchemy.orm import Session


def write(db: Session, admin_id: int, action: str, table: str | None = None,
          record: object = None, details: str | None = None) -> None:
    """Adds one row but does NOT commit, so the action and its diary entry are saved together or not at all."""
    db.execute(text("INSERT INTO audit_log (admin_id, action, table_name, record_id, details) "
                    "VALUES (:a, :c, :t, :r, :d)"),
               {"a": admin_id, "c": action, "t": table, "r": None if record is None else str(record), "d": details})


def verify(db: Session) -> dict:
    """Re-computes every seal. first_bad_row is where the diary stops matching."""
    row = db.execute(text("""
        SELECT count(*) AS n, min(log_id) FILTER (WHERE entry_hash <> again OR prev_hash <> before) AS bad
        FROM (SELECT log_id, entry_hash, prev_hash, audit_log_hash(a) AS again,
                     lag(entry_hash, 1, repeat('0', 64)::char(64)) OVER (ORDER BY log_id) AS before
              FROM audit_log a) AS checked""")).one()
    return {"ok": row.bad is None, "rows_checked": row.n, "first_bad_row": row.bad}
