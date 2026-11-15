#!/usr/bin/env python3
"""Copy the sample health insurer's claims warehouse into PostgreSQL for NVIDIA Auto Ontology.

It loads into the PostgreSQL that Auto Ontology's Docker Compose already runs (the
container called "postgres"), as a separate database called "claims", the same way
NVIDIA's Quickstart loads its own sample. It also makes a read-only login,
claims_reader, which is the one you give Auto Ontology.

The tables keep their short warehouse names and only the keys the source declares
(pa_req and rx_clm have none, on purpose), so Auto Ontology has to work out the
business names and joins itself.

Usage, from the context-studio folder, after `python3 run.py setup` and after
Auto Ontology's `docker compose up`:

    python3 auto-ontology/load_claims.py

It asks for a password for the new read-only login (nothing is shown as you type).
Options: --container NAME (default postgres), --admin-user NAME (default postgres),
--source PATH (default sources/warehouse/claims_warehouse.sqlite).
It refuses to run if the claims database already has the tables. Standard library only.
"""
import argparse, csv, getpass, io, os, sqlite3, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SRC = os.path.join(HERE, "..", "sources", "warehouse", "claims_warehouse.sqlite")
ORDER = ["pln", "mbr", "prv", "enrl_spn", "clm_hdr", "clm_ln", "pa_req", "rx_clm", "prem_bil"]


def psql(a, db, sql=None, stdin=None):
    cmd = ["docker", "exec", "-i", a.container, "psql", "-U", a.admin_user, "-d", db,
           "-v", "ON_ERROR_STOP=1", "-Atq"]
    if sql is not None:
        cmd += ["-c", sql]
    r = subprocess.run(cmd, input=stdin if stdin is not None else "", capture_output=True, text=True)
    if r.returncode:
        sys.exit("psql failed: " + r.stderr.strip())
    return r.stdout.strip()


def pg_type(col, decl):
    decl = (decl or "").upper()
    if decl == "INTEGER":
        return "bigint"
    if decl == "REAL":
        return "numeric(14,2)"
    if col.endswith("_dt") or col == "dob":
        return "date"
    if col.endswith("_ts"):
        return "timestamp"
    return "text"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--container", default="postgres")
    ap.add_argument("--admin-user", default="postgres")
    ap.add_argument("--source", default=DEFAULT_SRC)
    a = ap.parse_args()
    if not os.path.exists(a.source):
        sys.exit("No claims warehouse at %s. Run `python3 run.py setup` first." % a.source)
    lite = sqlite3.connect(f"file:{a.source}?mode=ro", uri=True)

    if psql(a, "postgres", "select count(*) from pg_database where datname='claims'") == "0":
        psql(a, "postgres", "create database claims")
    if psql(a, "claims", "select count(*) from information_schema.schemata where schema_name='claims'") != "0":
        sys.exit("The claims database already has its tables; not overwriting. Inspect it instead.")
    pw = os.environ.get("CLAIMS_READER_PASSWORD") or (
        getpass.getpass("Password for the new read-only login claims_reader: ")
        if sys.stdin.isatty() else sys.stdin.readline().strip())
    if len(pw) < 8:
        sys.exit("Use at least 8 characters.")

    ddl, fks = ["create schema claims;"], []
    for t in ORDER:
        cols = lite.execute(f'pragma table_info("{t}")').fetchall()
        pk = [c[1] for c in sorted(cols, key=lambda c: c[5]) if c[5]]
        body = [f"  {c[1]} {pg_type(c[1], c[2])}" for c in cols]
        if pk:
            body.append(f"  primary key ({', '.join(pk)})")
        ddl.append(f"create table claims.{t} (\n" + ",\n".join(body) + "\n);")
        for fk in lite.execute(f'pragma foreign_key_list("{t}")'):
            fks.append(f"alter table claims.{t} add foreign key ({fk[3]}) references claims.{fk[2]} ({fk[4]});")
    psql(a, "claims", "\n".join(ddl))
    for t in ORDER:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        for row in lite.execute(f'select * from "{t}"'):
            w.writerow(["" if v is None else v for v in row])
        psql(a, "claims", stdin=f"\\copy claims.{t} from stdin with (format csv, null '')\n" + buf.getvalue() + "\\.\n")
        print(f"{t:10} {psql(a, 'claims', f'select count(*) from claims.{t}'):>8} rows")
    psql(a, "claims", "\n".join(fks))
    for (sql,) in lite.execute("select sql from sqlite_master where type='index' and sql is not null"):
        psql(a, "claims", sql.replace(" ON ", " ON claims.", 1) + ";")
    q = pw.replace("'", "''")
    exists = psql(a, "claims", "select count(*) from pg_roles where rolname='claims_reader'") != "0"
    psql(a, "claims", ("alter" if exists else "create") + f" role claims_reader login password '{q}';"
         "grant connect on database claims to claims_reader;"
         "grant usage on schema claims to claims_reader;"
         "grant select on all tables in schema claims to claims_reader;"
         "alter role claims_reader set default_transaction_read_only = on;"
         "analyze;")
    print("Loaded. In Auto Ontology add a PostgreSQL connection: host postgres, port 5432, "
          "database claims, user claims_reader.")


if __name__ == "__main__":
    main()
