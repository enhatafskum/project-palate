"""Plan and reconcile the oldest approved order against the last published Git data."""
import argparse
import csv
import hashlib
import io
import json
import re
import shutil
import tempfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from pqa_registration import FILES, git, stock_path
from pqa_sources import vintage
from pqa_validate import validate, HISTORICAL_EXCEPTIONS


def fingerprint(order):
    encoded = json.dumps(order, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def table(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    return reader.fieldnames, list(reader)


def encode(fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fields)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def apply_order(data, order):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", order["id"]):
        raise ValueError("Invalid order ID")
    before, after = order["before"], order["after"]
    if any(type(value) is not int or value < 0 for value in (before, after)):
        raise ValueError("Invalid quantity")
    key = order["wine"], vintage(order["vintage"])
    def matches(row):
        return (row["Vin"], vintage(row["Årgang"])) == key
    fields, stock = table(data["Lager"])
    found = [row for row in stock if matches(row)]
    if len(found) > 1 or int(found[0]["Antal"] if found else 0) != before:
        raise ValueError("Stock conflict")
    if found:
        if "stock_row" in order:
            raise ValueError("New wine already exists")
        if after:
            found[0]["Antal"] = str(after)
        else:
            stock.remove(found[0])
    else:
        row = order["stock_row"]
        if set(row) != set(fields) or not matches(row) or row["Antal"] != str(after) or after == 0:
            raise ValueError("Invalid new stock row")
        stock.append(row)
    if before != after:
        data["Lager"] = encode(fields, stock)
    if "tasting" in order:
        fields, history = table(data["Smagninger"])
        row = order["tasting"]
        if (set(row) != set(fields) or not matches(row) or after != before - 1
                or any(int(r["Smagning_ID"]) == int(row["Smagning_ID"]) for r in history)):
            raise ValueError("Tasting identity or stock deduction conflict")
        data["Smagninger"] = encode(fields, history + [row])


def reconcile(root, queue, source, out, preview=False):
    pending = queue["pending"]
    if not pending:
        return {"state": "empty"}
    if len({o["id"] for o in pending}) != len(pending):
        raise ValueError("Duplicate pending ID")
    before = {n: (root / stock_path(n)).read_bytes() for n in FILES}
    current = {n: (source / f"Project_PALATE_{n}.csv").read_bytes() for n in FILES}
    data = before.copy()
    results = []
    for i, order in enumerate(pending if preview else pending[:1]):
        oid = order["id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", oid):
            raise ValueError("Invalid order ID")
        tag = f"PALATE order {oid} "
        hits = git(root, "log", "--format=%H %s", "--fixed-strings", "--grep="+tag).decode().splitlines()
        if hits:
            if len(hits) != 1 or hits[0].partition(" ")[2] != tag + fingerprint(order):
                raise ValueError("Order ID already used for different content")
            if not preview:
                if current != before:
                    raise ValueError("Sources differ from published data during receipt recovery")
                return {"state":"published","commit":hits[0].split()[0],"id":oid,"digest":fingerprint(order)}
            continue
        apply_order(data, order)
        if not results:
            for n in FILES:
                if current[n] not in (before[n], data[n]):
                    raise ValueError(f"Unexpected {n} change outside approved order")
        results.append({"id":oid,"wine":order["wine"],"vintage":order["vintage"],
                        "before":order["before"],"after":order["after"],"tasting":order.get("tasting")})
    if preview:
        return {"published_stock":table(before["Lager"])[1],"library_stock":table(current["Lager"])[1],
                "pending":results,"expected_stock":table(data["Lager"])[1],
                "expected_tastings":table(data["Smagninger"])[1]}
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        shutil.copytree(root/"data",stage/"data")
        for rel in ["sweetspot.json","sandbox/sweetspot.json"]:
            (stage/rel).parent.mkdir(exist_ok=True)
            shutil.copyfile(root/rel,stage/rel)
        for n in FILES:
            (stage/stock_path(n)).write_bytes(data[n])
        errors,warnings=validate(stage)
        if errors or set(warnings)-set(HISTORICAL_EXCEPTIONS):
            raise ValueError(str(errors + list(set(warnings)-set(HISTORICAL_EXCEPTIONS))))
    out.mkdir(parents=True,exist_ok=True)
    writes=[]
    for n in ("Smagninger","Lager"):
        if current[n] != data[n]:
            (out/f"Project_PALATE_{n}.csv").write_bytes(data[n])
            writes.append(n)
    return {"state":"ready","writes":writes,"id":oid,"digest":fingerprint(order),"received":order["received"]}


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    for name in ("queue","source","out"):
        parser.add_argument(name,type=Path)
    parser.add_argument("--preview",action="store_true")
    args=parser.parse_args()
    print(json.dumps(reconcile(Path(__file__).resolve().parents[1],json.loads(args.queue.read_text()),
                               args.source,args.out,args.preview),ensure_ascii=False))
