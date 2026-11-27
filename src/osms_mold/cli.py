"""Command line: ``mold-data build|dq|export|all --brand <name>``."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from .config import Workspace, available_brands, load_brand


def _workspace(args) -> Workspace:
    kwargs = {}
    if args.root:
        kwargs["root"] = Path(args.root)
    template = getattr(args, "template", None)
    return Workspace(
        data_root=Path(args.data_root) if args.data_root else None,
        template_path=Path(template) if template else None,
        **kwargs,
    )


def cmd_build(brand, ws, args) -> int:
    from .build import build_json, write_json, write_quarantine

    if ws.data_root is None:
        print("error: set DATA_ROOT (env/.env) or pass --data-root", file=sys.stderr)
        return 2
    res = build_json(brand, ws.data_root)
    out = write_json(res.data, ws.json_path(brand))
    print(f"Exported {len(res.data['families'])} mold families to {out} "
          f"(schemaVersion {res.data['schemaVersion']}); {res.asset_count} assets")
    if len(res.quarantine):
        qpath = write_quarantine(res.quarantine, ws.quarantine_path(brand))
        print(f"Quarantined {len(res.quarantine)} entries -> {qpath}")
        print(res.quarantine["reason"].value_counts().to_string())
    else:
        print("No quarantined entries.")
    return 0


def cmd_dq(brand, ws, args) -> int:
    from .dq import load_data, run_checks, write_report

    data = load_data(ws.json_path(brand))
    result = run_checks(data, brand)
    out = write_report(result, ws.dq_path(brand))
    df = result.df
    print(f"Families with at least one issue: {(df['total_issues'] > 0).sum()} / {len(df)}")
    print(f"Exported: {out}")
    return 0


def cmd_export(brand, ws, args) -> int:
    from .export import export_all_families

    t0 = time.time()
    out_dir = Path(args.output) if getattr(args, "output", None) else ws.export_dir(brand)
    files, skipped, warns = export_all_families(
        ws.json_path(brand), ws.template_path, out_dir,
        max_families=getattr(args, "max_families", None),
        skip_existing=getattr(args, "skip_existing", False))
    print(f"Exported {len(files)} workbook(s) in {time.time() - t0:.1f}s | "
          f"Skipped {len(skipped)} | Warnings {len(warns)}")
    print(f"Output: {out_dir}")
    for w in warns[:30]:
        print(" !", w)
    return 0


def cmd_all(brand, ws, args) -> int:
    for fn in (cmd_build, cmd_dq, cmd_export):
        rc = fn(brand, ws, args)
        if rc:
            return rc
    return 0


COMMANDS = {"build": cmd_build, "dq": cmd_dq, "export": cmd_export, "all": cmd_all}


def make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mold-data", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    for name, helptext in (("build", "raw Excel -> mold_data JSON"),
                           ("dq", "JSON -> data-quality Excel report"),
                           ("export", "JSON + template -> one workbook per family (Windows + Excel)"),
                           ("all", "build, dq and export")):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("--brand", required=True,
                        help=f"brand name or YAML path (built-in: {', '.join(available_brands())})")
        sp.add_argument("--root", help="project root holding data/ and docs/ (default: cwd)")
        sp.add_argument("--data-root", help="folder with raw source workbooks (default: $DATA_ROOT)")
        if name in ("export", "all"):
            sp.add_argument("--template", help="template workbook (default: docs/templates/...)")
            sp.add_argument("--output", help="export folder (default: data/output<suffix>)")
            sp.add_argument("--max-families", type=int, default=None, help="limit for smoke tests")
            sp.add_argument("--skip-existing", action="store_true")
    return p


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = make_parser().parse_args(argv)
    brand = load_brand(args.brand)
    return COMMANDS[args.command](brand, _workspace(args), args)


if __name__ == "__main__":
    raise SystemExit(main())
