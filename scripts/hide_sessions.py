"""Hide saved sessions from the page list without deleting anything."""
from __future__ import annotations

import argparse

from app.sessions import SessionStore

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*", help="session IDs")
    ap.add_argument("--all", action="store_true", help="every session saved so far")
    ap.add_argument("--show", action="store_true", help="show instead of hide")
    a = ap.parse_args()
    if not a.all and not a.ids:
        ap.error("give session IDs or --all")
    n = SessionStore().set_hidden(None if a.all else a.ids, hidden=not a.show)
    print(f"{'shown' if a.show else 'hidden'}: {n} session(s)")
