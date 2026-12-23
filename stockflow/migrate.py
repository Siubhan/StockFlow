from pathlib import Path
import hashlib
import os
import psycopg

MIGRATIONS=Path(__file__).resolve().parents[1]/"db"/"migrations"
def migrate(url):
    with psycopg.connect(url) as conn:
        with conn.transaction():
            conn.execute("select pg_advisory_xact_lock(6010731)")
            conn.execute("create table if not exists schema_migration (version text primary key, digest text not null, applied_at timestamptz not null default now())")
            for p in sorted(MIGRATIONS.glob("*.sql")):
                data=p.read_bytes()
                digest=hashlib.sha256(data).hexdigest()
                row=conn.execute("select digest from schema_migration where version=%s",(p.name,)).fetchone()
                if row:
                    if row[0]!=digest:raise RuntimeError("Applied migration changed: "+p.name)
                    continue
                conn.execute(data.decode("utf-8"))
                conn.execute("insert into schema_migration(version,digest) values(%s,%s)",(p.name,digest))
if __name__=="__main__":
    migrate(os.environ["STOCKFLOW_DATABASE_URL"])
