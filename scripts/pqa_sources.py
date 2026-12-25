"""Read-only reconciliation. Supply a fresh PALATE Library directory for a live audit."""

import argparse
import csv
import hashlib
import json
import re
import subprocess
import tempfile
from itertools import zip_longest
from pathlib import Path


def vintage(value):
    return re.sub(r"^([0-9]{4})\.0+$", r"\1", value)


def csv_records(path):
    with path.open(encoding="utf-8-sig", newline=None) as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        if not fields or len(fields) != len(set(fields)):
            raise ValueError(f"{path}: empty or duplicate headers")
        records = []
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"{path}:{reader.line_num}: malformed row")
            if "Årgang" in row:
                row["Årgang"] = vintage(row["Årgang"])
            records.append(row)
        return sorted(fields), records


def stocked_tasted_count(stock, tastings):
    """Count distinct wine/vintage pairs from parsed CSV records, regardless of labels."""
    available = {(r["Vin"], r["Årgang"]) for r in stock if int(r["Antal"]) > 0}
    return len(available.intersection((r["Vin"], r["Årgang"]) for r in tastings))


def compare_csv(source, target):
    headers, expected = csv_records(source)
    actual_headers, actual = csv_records(target)
    if headers != actual_headers:
        return [f"{target}: columns {actual_headers} expected {headers}"]
    errors = []
    for number, (left, right) in enumerate(zip_longest(expected, actual), 1):
        if left is None or right is None:
            errors.append(f"{target}: missing or extra record {number}")
            continue
        for field in headers:
            if left[field] != right[field]:
                errors.append(
                    f"{target} record {number} {field}: {right[field]!r} expected {left[field]!r}"
                )
    return errors


def tables(markdown):
    groups = []
    for block in re.findall(r"(?:^\|[^\n]+\|\s*$\n?)+", markdown, re.M):
        rows = [
            line.strip().strip("|").split("|") for line in block.strip().splitlines()
        ]
        groups.append([[v.strip().replace("**", "") for v in row] for row in rows[2:]])
    if len(groups) != 4:
        raise ValueError("Expected four Sweetspot tables")
    return groups


def source_lists(markdown):
    red, white, rebuy, prices = tables(markdown)
    result = {}
    for key, rows in [("red", red), ("white", white)]:
        result[key] = [
            dict(rank=int(rank), name=name, price=price, rationale=why)
            for rank, name, price, why in rows
        ]
    result["rebuy"] = []
    for row, price_row in zip(rebuy, prices, strict=True):
        rank, name, kind, desire, overall = row
        priority, price_name, price, note = price_row
        if rank != priority or name.removeprefix("Domaine ") != price_name.removeprefix(
            "Domaine "
        ):
            raise ValueError(f"Price row does not identify {name}")
        label, sep, url = note.partition("https://")
        result["rebuy"].append(
            dict(
                rank=int(rank),
                name=name,
                type=kind,
                desire=desire,
                overall=overall,
                priceReference=price,
                priceNote=label.rstrip("; "),
                priceSource=sep + url,
            )
        )
    possible = re.search(
        r"^\*\*Mulige genkøb[^\n]*?:\*\* (.*?)\. Vurder", markdown, re.M
    )
    result["possibleRebuy"] = possible[1].split("; ")
    return result


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def audit(root, library=None, candidates_only=False):
    approved = json.loads((root / "scripts/pqa_snapshot.json").read_text())
    errors = []
    for name in ([] if candidates_only else ["Smagninger", "Lager"]):
        target = root / "data" / f"{name.lower()}.csv"
        source = approved[name]
        if not re.fullmatch(r"[0-9a-f]{40}", source["blob"]):
            raise ValueError(f"{name}: invalid source blob")
        # A receipt identifies the independently read-back Library export.
        # Compare records, including when a checkout uses different line endings.
        raw = subprocess.check_output(["git", "-C", root, "cat-file", "blob", source["blob"]])
        with tempfile.TemporaryDirectory() as tmp:
            original = Path(tmp) / "source.csv"
            original.write_bytes(raw)
            same = csv_records(original) == csv_records(target)
        if not same:
            errors.append(f"{name}: differs from verified snapshot")
        if library:
            errors.extend(compare_csv(library / f"Project_PALATE_{name}.csv", target))
    for file in ["sweetspot.json", "sandbox/sweetspot.json"]:
        data = json.loads((root / file).read_text())
        if digest(data) != approved["export"]:
            errors.append(f"{file}: differs from verified snapshot")
        if library:
            expected = source_lists(
                (library / "Project_PALATE_Sweetspot.md").read_text()
            )
            for key, rows in expected.items():
                actual = data[key]
                if key == "possibleRebuy":
                    if actual != rows:
                        errors.append(f"{file}: possibleRebuy mismatch")
                    continue
                for idx, (row, found) in enumerate(zip_longest(rows, actual), 1):
                    if row is None or found is None:
                        errors.append(f"{file}: {key} row {idx} missing or extra")
                        continue
                    for field, value in row.items():
                        if found.get(field) != value:
                            errors.append(
                                f"{file}: {key} row {idx} field {field} differs"
                            )
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--candidates", action="store_true")
    args = parser.parse_args()
    errors = audit(Path(__file__).resolve().parents[1], args.library, args.candidates)
    for error in errors:
        print("ERROR:", error)
    print(
        f"PQA reconciliation: {len(errors)} differences",
        "(live Library)" if args.library else "(approved snapshot)",
    )
    raise SystemExit(bool(errors))
