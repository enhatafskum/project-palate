"""Prepare a data-only change in a disposable checkout from verified Library readbacks."""

import argparse
import json
from pathlib import Path
import re
import os
import shutil
import subprocess
import tempfile

from pqa_sources import csv_records, audit, compare_csv
from pqa_validate import validate, HISTORICAL_EXCEPTIONS

FILES = {
    "Lager": "libfile_8e580f0562d48191b0dddf028f181be8",
    "Smagninger": "libfile_fb515a057ef081919fac6833afc915ab",
}
SNAPSHOT = "scripts/pqa_snapshot.json"


def git(root, *args, data=None):
    return subprocess.check_output(["git", "-C", root, *args], input=data)


def stock_path(name):
    return f"data/{name.lower()}.csv"


def check_transition(root, base):
    """Reject mixed changes, stale receipts, and modification of prior tasting events."""
    if not re.fullmatch("[0-9a-f]{40}", base):
        raise ValueError("Expected an exact base commit")
    paths = git(root, "diff", "--name-only", base).decode().splitlines()
    if set(paths) - {SNAPSHOT, *map(stock_path, FILES)}:
        raise ValueError(
            "Daily registration may change only the two CSVs and their receipt"
        )
    previous = json.loads(git(root, "show", f"{base}:{SNAPSHOT}"))
    current = json.loads((root / SNAPSHOT).read_text())
    if set(current) != set(previous) or current["export"] != previous["export"]:
        raise ValueError("Unrelated change in snapshot")
    for name, file_id in FILES.items():
        old, new = previous[name], current[name]
        if new["file_id"] != file_id or type(new["version"]) is not int:
            raise ValueError(f"{name}: invalid Library receipt")
        path = stock_path(name)
        if path not in paths and old == new:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            before = Path(tmp) / "previous.csv"
            before.write_bytes(git(root, "show", f"{base}:{path}"))
            old_fields, old_rows = csv_records(before)
        fields, rows = csv_records(root / path)
        if old == new and (fields, rows) == (old_fields, old_rows):
            continue
        if new["version"] <= old["version"]:
            raise ValueError(
                f"{name}: changed data require a newer verified Library version"
            )
        if new["blob"] != git(root, "hash-object", root / path).decode().strip():
            raise ValueError(f"{name}: published file differs from Library receipt")
        if fields != old_fields:
            raise ValueError(f"{name}: unexpected schema change")
        if name == "Smagninger" and rows[: len(old_rows)] != old_rows:
            raise ValueError("Historical tastings changed")


def prepare(root, library, output):
    if output.exists():
        raise ValueError("Output must be a new directory")
    if git(root, "status", "--porcelain", "--untracked-files=no").strip():
        raise ValueError("Use a clean checkout")
    baseline_errors = audit(root)
    if baseline_errors:
        raise ValueError("Existing baseline mismatch: " + "; ".join(baseline_errors))
    base = git(root, "rev-parse", "HEAD").decode().strip()
    snapshot = json.loads((root / SNAPSHOT).read_text())
    # Assemble and validate both sources together. No changes to the source checkout.
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "stage"
        subprocess.run(
            ["git", "clone", "-q", "--no-hardlinks", str(root), str(stage)], check=True
        )
        if git(stage, "rev-parse", "HEAD").decode().strip() != base:
            raise ValueError("Base moved during preparation")
        for name, file_id in FILES.items():
            source = library / f"Project_PALATE_{name}.csv"
            if os.getxattr(source, "user.library-file-id").decode() != file_id:
                raise ValueError(f"{name}: wrong authoritative file")
            version = int(os.getxattr(source, "user.library-file-version"))
            raw = source.read_bytes()
            blob = git(stage, "hash-object", "-w", "--stdin", data=raw).decode().strip()
            receipt = {"file_id": file_id, "version": version, "blob": blob}
            if receipt != snapshot[name]:
                (stage / stock_path(name)).write_bytes(raw)
                snapshot[name] = receipt
        (stage / SNAPSHOT).write_text(json.dumps(snapshot, indent=2) + "\n")
        check_transition(stage, base)
        errors = audit(stage)
        for name in FILES:
            errors.extend(
                compare_csv(
                    library / f"Project_PALATE_{name}.csv", stage / stock_path(name)
                )
            )
        invalid, warnings = validate(stage)
        errors.extend(invalid)
        errors.extend(x for x in warnings if x not in HISTORICAL_EXCEPTIONS)
        if errors:
            raise ValueError("\n".join(errors))
        changed = git(stage, "diff", "--name-only", base).decode().splitlines()
        output.mkdir(parents=True)
        for path in changed:
            (output / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(stage / path, output / path)
        return base, changed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check-base")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.check_base:
        check_transition(root, args.check_base)
    else:
        if not all([args.library, args.output]):
            parser.error("Expected materialized Library directory and output directory")
        base, paths = prepare(root, args.library, args.output)
        print(json.dumps({"base": base, "files": paths}))
