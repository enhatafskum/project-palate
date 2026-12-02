"""Compute the next verified action. File transfers use the scheduled chat's native connectors."""
import argparse
import base64
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from urllib.parse import urlencode
from order_check_pr import TARGET, BASE, get, status
from pqa_orders import apply_order, fingerprint
from pqa_registration import FILES, SNAPSHOT, stock_path
from pqa_validate import HISTORICAL_EXCEPTIONS, validate

QUEUE = "libfile_25134bc8454c8191a6dc33a95228acd1"
ORIGIN = "51e01721e9f64e04f8e2057225f501cb21b5c91c"


def blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def read_remote(head, path, read):
    item = read("contents/" + path, ref=head)
    raw = base64.b64decode(item["content"])
    if blob(raw) != item["sha"]:
        raise ValueError("GitHub blob readback mismatch: " + path)
    return raw


def prior_commit(head, oid, digest, read):
    matches = []
    page = 1
    prefix = f"PALATE order {oid} "
    while True:
        commits = read("commits", sha=head, per_page=100, page=page)
        for commit in commits:
            if commit["sha"] == ORIGIN:
                if len(matches) > 1:
                    raise ValueError("Duplicate order commits")
                return next(iter(matches), None)
            message = commit["commit"]["message"]
            if message.startswith(prefix):
                if message != prefix + digest:
                    raise ValueError("Order ID conflict in branch history")
                matches.append(commit["sha"])
        if len(commits) < 100:
            raise ValueError("Test branch ancestry is incomplete")
        page += 1


def read_input(folder, name, expected_id, meta):
    raw = (folder / name).read_bytes()
    item = meta[name]
    if (item["file_id"] != expected_id or type(item["version"]) is not int or item["version"] < 0
            or hashlib.sha256(raw).hexdigest() != item["sha256"]):
        raise ValueError("Invalid Library readback: " + name)
    return raw, item["version"]


def acknowledge(queue, order, commit):
    finished = datetime.now(timezone.utc)
    delay = round((finished - datetime.fromisoformat(order["received"])).total_seconds())
    receipt = dict(id=order["id"], digest=fingerprint(order), commit=commit,
                   received=order["received"], finished=finished.isoformat(), wait_seconds=delay)
    if any(r["id"] == order["id"] for r in queue["recent"]):
        raise ValueError("Order already receipted and pending")
    queue["pending"].pop(0)
    queue["recent"] = (queue["recent"] + [receipt])[-32:]
    queue["processed"] = queue.get("processed", 0) + 1
    day = finished.astimezone(ZoneInfo("Europe/Copenhagen")).date().isoformat()
    days = queue.setdefault("days", {})
    stat = days.setdefault(day, dict(orders=0, waitSeconds=0, longestWait=0))
    stat["orders"] += 1
    stat["waitSeconds"] += delay
    stat["longestWait"] = max(stat["longestWait"], delay)
    for old in sorted(days)[:-35]:
        del days[old]
    queue.pop("lastFailure", None)


def next_action(folder, out, candidate=None, number=None, read=get):
    meta = json.loads((folder / "readback.json").read_text())
    raw, qversion = read_input(folder, "ordrer.json", QUEUE, meta)
    queue = json.loads(raw)
    if not queue["pending"]:
        return {"action": "empty"}
    order = queue["pending"][0]
    oid = order["id"]
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", oid)
            or len({o["id"] for o in queue["pending"]}) != len(queue["pending"])):
        raise ValueError("Invalid or duplicate pending order ID")
    digest = fingerprint(order)
    head = read("git/ref/heads/" + TARGET)["object"]["sha"]
    snapshot = json.loads(read_remote(head, SNAPSHOT, read))
    sources, baseline, versions = {}, {}, {}
    for name, fid in FILES.items():
        sources[name], versions[name] = read_input(folder, f"Project_PALATE_{name}.csv", fid, meta)
        baseline[name] = read_remote(head, stock_path(name), read)
        receipt = snapshot[name]
        if (receipt["file_id"] != fid or receipt["blob"] != blob(baseline[name])
                or versions[name] < receipt["version"]):
            raise ValueError("Baseline or version conflict: " + name)
    existing = prior_commit(head, oid, digest, read)
    out.mkdir(parents=True, exist_ok=True)
    if existing:
        if sources != baseline or any(versions[n] != snapshot[n]["version"] for n in FILES):
            raise ValueError("Source differs from published receipt")
        acknowledge(queue, order, existing)
        (out / "ordrer.json").write_text(json.dumps(queue, ensure_ascii=False, indent=2))
        return {"action":"save_receipt","commit":existing,"file_id":QUEUE,"expected_version":qversion}
    expected = baseline.copy()
    apply_order(expected, order)
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        (stage / "data").mkdir()
        for name in FILES:
            (stage / stock_path(name)).write_bytes(expected[name])
        (stage / "sweetspot.json").write_bytes(read_remote(head, "sweetspot.json", read))
        errors, warnings = validate(stage)
        if errors or set(warnings) - set(HISTORICAL_EXCEPTIONS):
            raise ValueError(str(errors + sorted(set(warnings) - set(HISTORICAL_EXCEPTIONS))))
    for name in FILES:
        if sources[name] not in (baseline[name], expected[name]):
            raise ValueError("Unexpected source change: " + name)
    for name in ("Smagninger","Lager"):
        if sources[name] != expected[name]:
            filename = f"Project_PALATE_{name}.csv"
            (out / filename).write_bytes(expected[name])
            return {"action":"replace_source","file":filename,"file_id":FILES[name],"expected_version":versions[name]}
    paths = {}
    for name in FILES:
        if expected[name] != baseline[name]:
            if versions[name] <= snapshot[name]["version"]:
                raise ValueError("Changed CSV requires a newer source version")
            path = stock_path(name)
            (out / "data").mkdir(exist_ok=True)
            (out / path).write_bytes(expected[name])
            paths[path] = blob(expected[name])
            snapshot[name].update(version=versions[name], blob=paths[path])
        elif versions[name] != snapshot[name]["version"]:
            raise ValueError("Unrelated version change: " + name)
    if not paths:
        raise ValueError("No data change and no matching order commit")
    (out / "scripts").mkdir(exist_ok=True)
    snapraw = (json.dumps(snapshot, indent=2) + "\n").encode()
    (out / SNAPSHOT).write_bytes(snapraw)
    paths[SNAPSHOT] = blob(snapraw)
    message = f"PALATE order {oid} {digest}"
    branch = f"palate-record/test-{head[:12]}-{digest[:16]}"
    if candidate:
        commit = read("commits/" + candidate)
        actual = {f["filename"]:f["sha"] for f in commit["files"] if f["status"] == "modified"}
        if (commit["commit"]["message"] != message or [p["sha"] for p in commit["parents"]] != [head]
                or len(commit["files"]) != len(paths) or actual != paths):
            raise ValueError("Candidate does not match verified source package")
        outcome = status(candidate, head, number, read)
        return {"action":"advance" if outcome=="success" else "wait","target":TARGET,"expected_head":head,"sha":candidate}
    return {"action":"prepare_pr","branch":branch,"target":TARGET,"base":head,"message":message,"paths":paths}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--candidate"); p.add_argument("--pr",type=int)
    p.add_argument("--responses", type=Path, help="Use fresh native GitHub replies keyed by exact GET URL")
    a=p.parse_args()
    if bool(a.candidate) != bool(a.pr):
        p.error("--candidate and --pr must be supplied together")
    if a.responses:
        replies = json.loads(a.responses.read_text())
        def read(path, **params):
            url = BASE + path + ("?" + urlencode(params) if params else "")
            if url not in replies:
                print(json.dumps({"action":"read_github","url":url}))
                raise SystemExit(0)
            return replies[url]
    else:
        read = get
    print(json.dumps(next_action(a.folder,a.out,a.candidate,a.pr,read),ensure_ascii=False))
