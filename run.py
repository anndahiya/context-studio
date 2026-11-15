#!/usr/bin/env python3
"""Context Studio command line.  python3 run.py setup | serve [--port N] | reset | test | connect-model | mcp"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="run.py", description="Context Studio")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup", help="generate the sample sources if missing and create the knowledge store (inventory only)")
    s = sub.add_parser("serve", help="start the app on 127.0.0.1")
    s.add_argument("--port", type=int, default=None)
    sub.add_parser("reset", help="return the knowledge store to inventory only")
    sub.add_parser("test", help="run all tests")
    sub.add_parser("connect-model", help="save a model key (hidden) and test it")
    sub.add_parser("mcp", help="run the MCP server on stdio")
    a = ap.parse_args(argv)
    if a.cmd == "connect-model":
        import connect_model
        return connect_model.main()
    if a.cmd == "test":
        import unittest
        suite = unittest.defaultTestLoader.discover(os.path.join(HERE, "tests"), top_level_dir=HERE)
        return 0 if unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful() else 1
    from studio import boot, coverage, store
    if a.cmd == "mcp":
        from studio import mcp_server
        mcp_server.serve()
        return 0
    if a.cmd == "serve":
        from studio import server
        server.serve(a.port)
        return 0
    made = boot.ensure_sources()
    conn = store.connect()
    if a.cmd == "setup":
        n = boot.setup(conn)
        print("%s%d systems in the inventory. Stage: %s." % ("Sample sources generated. " if made else "", n, coverage.ensure_stage(conn)))
    elif a.cmd == "reset":
        n = boot.reset(conn)
        print("Reset. %d systems in the inventory. Stage: %s." % (n, coverage.ensure_stage(conn)))
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
