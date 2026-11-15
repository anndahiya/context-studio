"""Read-only SQL runner: single SELECT/WITH statement, mode=ro, 5 s timeout, 200 row cap."""
import re
import sqlite3
import time

MAX_ROWS = 200
TIMEOUT_S = 5.0


class SqlRejected(Exception):
    pass


def _strip_comments(sql):
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return sql.strip()


def _single_statement(sql):
    s = _strip_comments(sql)
    # remove string literals before looking for semicolons
    bare = re.sub(r"'(?:[^']|'')*'", "''", s)
    bare = bare.rstrip().rstrip(";").rstrip()
    if ";" in bare:
        raise SqlRejected("Only one statement is allowed.")
    if not re.match(r"(?is)^\s*(select|with)\b", bare):
        raise SqlRejected("Only SELECT queries are allowed.")
    return s.rstrip().rstrip(";")


_ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


def _authorizer(action, a1, a2, db, trigger):
    return sqlite3.SQLITE_OK if action in _ALLOWED else sqlite3.SQLITE_DENY


def run_readonly(db_path, sql, max_rows=MAX_ROWS, timeout=TIMEOUT_S):
    """Returns {columns, rows, truncated, elapsed_ms}. Raises SqlRejected / sqlite3.Error."""
    stmt = _single_statement(sql)
    conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True, timeout=timeout)
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.set_authorizer(_authorizer)
        t0 = time.time()
        deadline = t0 + timeout

        def _progress():
            return 1 if time.time() > deadline else 0
        conn.set_progress_handler(_progress, 20000)
        cur = conn.execute(stmt)
        cols = [d[0] for d in cur.description] if cur.description else []
        data = cur.fetchmany(max_rows + 1)
        truncated = len(data) > max_rows
        data = [list(r) for r in data[:max_rows]]
        return {"columns": cols, "rows": data, "truncated": truncated, "elapsed_ms": int((time.time() - t0) * 1000)}
    except sqlite3.OperationalError as e:
        if "interrupted" in str(e):
            raise SqlRejected("The query took longer than 5 seconds and was stopped.")
        raise
    finally:
        conn.close()
