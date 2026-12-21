"""Shows PostGIS, its index and the safety rules on your own database. Everything is undone at the end.

Double-click postgis_demo.bat, or run:  .venv\\Scripts\\python postgis_demo.py
"""
import sys

from psycopg import errors
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.database import DEMO, OWNER_URL


def title(words: str) -> None:
    print(f"\n{words}\n" + "-" * 70)


def main() -> None:
    if DEMO:
        sys.exit("This demo needs the database on your own laptop.")
    print("PashuSetu PostGIS demo. Everything is undone at the end.")
    with create_engine(OWNER_URL).connect() as db:
        run = lambda sql, **values: db.execute(text(sql), values)

        title("1. Real distances on the globe")
        for a, b, km in run("SELECT a.name, b.name, round((ST_Distance(a.location, b.location) / 1000)::numeric, 1) "
                            "FROM (SELECT * FROM villages ORDER BY village_id LIMIT 4) a "
                            "JOIN (SELECT * FROM villages ORDER BY village_id LIMIT 4) b ON a.village_id < b.village_id ORDER BY 3"):
            print(f"   {a} to {b}: {km} km")

        title("2. Why we need a GiST index (100,000 made-up villages)")
        run("CREATE TEMP TABLE many ON COMMIT DROP AS SELECT n AS id, ST_Point(74 + random() * 4.5, 11.6 + random() * 6.8)::geography "
            "AS location FROM generate_series(1, 100000) n")
        search = ("EXPLAIN (ANALYZE, FORMAT JSON) SELECT id FROM many "
                  "WHERE ST_DWithin(location, ST_Point(75.57, 13.93)::geography, 10000)")
        times = []
        for label in ("Without the index", "With the index   "):
            run("ANALYZE many")
            run(search)  # warm up
            plan = run(search).scalar()[0]
            times.append(plan["Execution Time"])
            print(f"   {label}: {times[-1]:7.1f} ms, found {plan['Plan']['Actual Rows']:.0f} villages within 10 km")
            run("CREATE INDEX IF NOT EXISTS many_gix ON many USING GIST (location)")
        print(f"   About {times[0] / times[1]:.0f} times faster. It looks only at nearby boxes, not at every village.")

        title("3. Row Level Security: the same query, different people")
        run("SET LOCAL ROLE pashusetu_app")
        for who, role, i in (("Farmer 1", "farmer", "1"), ("Farmer 2", "farmer", "2"), ("Admin", "admin", "1"), ("Nobody", "", "")):
            run("SELECT set_config('app.role', :r, true), set_config('app.user_id', :i, true)", r=role, i=i)
            print(f"   {who:9} SELECT animal_id FROM animals  ->  {[r[0] for r in run('SELECT animal_id FROM animals ORDER BY 1 LIMIT 10')]}")

        title("4. The app's account can't break the rules")
        for what, sql in (("Delete the audit log", "DELETE FROM audit_log"), ("Drop a table", "DROP TABLE treatments"),
                          ("Switch RLS off", "ALTER TABLE animals DISABLE ROW LEVEL SECURITY")):
            print(f"   {what:22} -> {attempt(db, sql)}")

        title("5. SQL injection and slow queries")
        typed = "x' OR 1=1 --"
        found = run("SELECT count(*) FROM villages WHERE name = :typed", typed=typed).scalar()
        print(f"   Someone types  {typed}  as a village name -> {found} villages found. It was only text.")
        run("SET LOCAL statement_timeout = '500ms'")
        print(f"   A query that takes too long -> {attempt(db, 'SELECT pg_sleep(5)')}")
        db.rollback()
    print("\nDone. The database is exactly as it was before.")


def attempt(db, sql: str) -> str:
    try:
        with db.begin_nested():
            db.execute(text(sql))
        return "ALLOWED (this should not happen!)"
    except DBAPIError as e:
        return "stopped" if isinstance(e.orig, errors.QueryCanceled) else f"refused ({e.orig.diag.message_primary})"


if __name__ == "__main__":
    main()
