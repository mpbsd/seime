"""Command line entry point.

``seime`` alone opens the TUI; sub-commands allow scripting.
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .db import Database, default_db_path


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="seime",
        description="Employees and meeting attendance from SEI/SIGRH PDF files.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--db", default=None,
                   help="database file (default: $SEIME_DB, else "
                        "$XDG_DATA_HOME/seime/seime.db = ~/.local/share/seime/seime.db)")
    p.add_argument("--theme", default=None,
                   help="colour scheme (default: $SEIME_THEME, else textual-dark)")
    p.add_argument("--list-themes", action="store_true", help="list colour schemes and exit")
    sub = p.add_subparsers(dest="command")

    imp = sub.add_parser("import", help="import PDF files without opening the TUI")
    imp.add_argument("paths", nargs="+", help="PDF files, directories or globs")
    imp.add_argument("--kind", choices=["auto", "employees", "attendance"], default="auto")
    imp.add_argument("--keep-missing", action="store_true",
                     help="do not mark employees absent from the report as inactive")

    exp = sub.add_parser("export", help="export to .csv or .ods")
    exp.add_argument("path", help="output file (.csv or .ods); a bare name goes to $SEIME_EXPORT "
                     "(default: the Downloads folder)")
    exp.add_argument("--what", default="all",
                     choices=["all", "employees", "attendance", "records", "signatures", "quorum", "codes"])
    exp.add_argument("--year", type=int, default=None)

    cfg = sub.add_parser("config", help="show or change settings stored in the database")
    cfg.add_argument("key", nargs="?", choices=["grace", "quorum"],
                     help="grace: how long after the meeting day a signature is on time; "
                          "quorum: signatures needed for a valid meeting")
    cfg.add_argument("value", nargs="?", help="grace: 0 (default), 12h, 1d · quorum: 50%%+1 (default), 60%%, 2/3, 40")

    sub.add_parser("tui", help="open the user interface (default)")
    return p


def cmd_import(db: Database, args) -> int:
    from .app import expand_paths
    from .parsers import DocKind, ParseError, detect_kind, parse_attendance, parse_employees

    jobs = []
    for spec in args.paths:
        found = expand_paths(spec)
        if not found:
            print(f"seime: no PDF found at {spec}", file=sys.stderr)
        for p in found:
            k = detect_kind(p)
            if args.kind != "auto" and k.value != args.kind:
                print(f"{p.name}: looks like {k.value}, skipped", file=sys.stderr)
                continue
            jobs.append((k, p))
    jobs.sort(key=lambda j: j[0] != DocKind.EMPLOYEES)
    status = 0
    for k, p in jobs:
        try:
            if k == DocKind.EMPLOYEES:
                res = db.import_employees(parse_employees(p), not args.keep_missing)
            elif k == DocKind.ATTENDANCE:
                res = db.import_attendance(parse_attendance(p), str(p))
            else:
                print(f"{p.name}: unknown document, skipped", file=sys.stderr)
                status = 1
                continue
        except ParseError as exc:
            print(f"{p.name}: {exc}", file=sys.stderr)
            status = 1
            continue
        print(f"{p.name}: {res.summary()}")
        for w in res.warnings or []:
            print(f"{p.name}: warning: {w}", file=sys.stderr)
    return status


def cmd_export(db: Database, args) -> int:
    from .exporting import export

    try:
        files = export(db, args.path, args.what, args.year)
    except ValueError as exc:
        print(f"seime: {exc}", file=sys.stderr)
        return 1
    for f in files:
        print(f)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.list_themes:
        from textual.app import App

        print("\n".join(sorted(App().available_themes)))
        return 0
    db = Database(args.db or default_db_path())
    try:
        if args.command == "import":
            return cmd_import(db, args)
        if args.command == "export":
            return cmd_export(db, args)
        if args.command == "config":
            from .db import format_grace, parse_grace

            if args.value is not None:
                if args.key is None:
                    print("seime: give the setting name: grace or quorum", file=sys.stderr)
                    return 1
                try:
                    if args.key == "grace":
                        db.set_grace_hours(parse_grace(args.value))
                    else:
                        db.set_quorum_rule(args.value)
                except ValueError as exc:
                    print(f"seime: {exc}", file=sys.stderr)
                    return 1
            if args.key in (None, "grace"):
                print(f"grace = {format_grace(db.grace_hours)}")
            if args.key in (None, "quorum"):
                print(f"quorum = {db.quorum_rule}")
            return 0
        from .app import SeimeApp

        SeimeApp(db, theme=args.theme).run()
        return 0
    finally:
        db.close()
