"""Setup and reset: generate sources if missing, create the knowledge store with the inventory loaded."""
import os
from pathlib import Path

from . import coverage, scanners, store


def ensure_sources():
    inv = os.path.join(store.SOURCES_DIR, "inventory", "application_inventory.csv")
    if os.path.exists(inv):
        from . import wave2  # an existing project gets the second wave of sources added, nothing else touched
        wave2.write(Path(store.SOURCES_DIR).parent)
        return False
    from . import generate
    generate.build(root=Path(store.SOURCES_DIR).parent)
    return True


def setup(conn):
    store.init_schema(conn)
    inv = os.path.join(store.SOURCES_DIR, "inventory", "application_inventory.csv")
    with store.WRITE_LOCK:
        n = scanners.load_inventory(conn, inv) if os.path.exists(inv) else 0
        scanners.sync_sources(conn)
        store.load_questions(conn)
        conn.commit()
        coverage.ensure_stage(conn)
    from . import overlaps
    overlaps.on_start(conn)
    try:  # an approved measure whose calculation changed while the studio was off goes back to needing approval; expected figures kept with the sources are recorded
        from . import measurecheck
        measurecheck.sync_and_reopen(conn, "system")
        measurecheck.load_reference_figures(conn, store.SOURCES_DIR)
    except Exception:
        conn.rollback()
    return n


def restore_sources():
    try:
        from . import generate
        generate.apply_upstream_change(root=Path(store.SOURCES_DIR).parent, kind="restore")
    except Exception:
        pass


def reset(conn):
    with store.WRITE_LOCK:
        restore_sources()
        conn.execute("DELETE FROM sources")
        conn.execute("DELETE FROM assets")
        conn.execute("DELETE FROM systems")
        conn.execute("DELETE FROM coverage_history")
        conn.execute("DELETE FROM releases")
        conn.commit()
        store.reset_all(conn)
        return setup(conn)
