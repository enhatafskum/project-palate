"""Read-only live PQA collector and deterministic source checks.

GitHub inputs are fetched at one pinned main revision by pqa_weekly_runner.js.
This script reads Library through the official downloader; no remote writes.
Unverified cross-run/historical/fachliche checks remain explicitly open.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from itertools import zip_longest
from pathlib import Path

from pqa_sources import compare_csv, csv_records, source_lists, digest
from pqa_validate import validate, HISTORICAL_EXCEPTIONS

NAMES = {
    "Master": "Project_PALATE_Master.md",
    "Status": "Project_PALATE_Status.md",
    "Smagninger": "Project_PALATE_Smagninger.csv",
    "Lager": "Project_PALATE_Lager.csv",
    "Sweetspot": "Project_PALATE_Sweetspot.md",
}
FOLDER = "/Project PALATE"
DELAYS = (0, 2, 5)


def indexed(client):
    """Only complete listings are accepted; retry listing failures, not transfers."""
    last = None
    for delay in DELAYS:
        if delay:
            time.sleep(delay)
        try:
            pages, cursor, seen = [], None, set()
            while True:
                args = dict(library_path=FOLDER, recursive=False, limit=200)
                if cursor is not None:
                    args["cursor"] = cursor
                p = client.call_tool("connector_openai_library", "list", args)["structuredContent"]
                if p.get("warnings"):
                    raise ValueError("Incomplete Library listing")
                pages.append(p)
                cursor = p.get("next_cursor")
                if not cursor:
                    break
                if cursor in seen:
                    raise ValueError("Repeated Library cursor")
                seen.add(cursor)
            items = {}
            for page in pages:
                for i, item in enumerate(page["items"]):
                    if item["name"] in NAMES.values():
                        if item["kind"] != "file" or item["name"] in items:
                            raise ValueError("Duplicate or invalid active source")
                        items[item["name"]] = (page, i, item)
            return items
        except Exception as exc:
            last = exc
    raise RuntimeError(f"Library listing failed: {type(last).__name__}: {last}")


def identity(item):
    return item["library_file_id"], str(item["version_id"])


def collect(client, helpers, work):
    """Select one file from the unmodified listing per downloader call."""
    paths, versions, failures = {}, {}, {}
    try:
        index = indexed(client)
    except Exception as exc:
        return paths, versions, {name: str(exc) for name in NAMES}, False
    for name, filename in NAMES.items():
        try:
            page, i, item = index[filename]
            ident, version = identity(item)
            # Work directory is private and distinct for every file.
            dest = Path(tempfile.mkdtemp(dir=work))
            req = dict(result=page, selection=f"{i:03d}", destination=dest.name)
            p = subprocess.run([sys.executable, str(helpers/"library_download.py")],
                               input=json.dumps(req), text=True, capture_output=True,
                               cwd=work, timeout=120)
            if p.returncode:
                raise RuntimeError("Download failed (no automatic retry): "+p.stderr[-350:])
            reply = json.loads(p.stdout.strip().splitlines()[-1])
            target = dest/item["path"].lstrip("/")
            if reply.get("warnings") or reply.get("errors") or not target.is_file():
                raise RuntimeError("Incomplete/warned download; no retry")
            if (os.getxattr(target, "user.library-file-id").decode(),
                os.getxattr(target, "user.library-file-version").decode()) != (ident, version):
                raise ValueError("Source identity/version changed during download")
            paths[name] = target
            versions[name] = {"id":ident,"version":version,"size":target.stat().st_size}
        except Exception as exc:
            failures[name] = f"{type(exc).__name__}: {exc}"
    try:
        final = indexed(client)
        changed = [name for name,filename in NAMES.items()
                   if filename not in index or filename not in final
                   or identity(index[filename][2]) != identity(final[filename][2])]
        for name in changed:
            failures[name] = "Library source changed during audit; rerun affected checks"
            paths.pop(name, None)
        stable = not changed
    except Exception as exc:
        stable = False
        for name in NAMES:
            failures[name] = "Final version check incomplete: "+str(exc)
        paths.clear()
    return paths, versions, failures, stable


def result(status, evidence):
    return {"status":status,"evidence":evidence}


def guarded(fn):
    try:
        return fn()
    except Exception as exc:
        return result("ikke verificeret", f"{type(exc).__name__}: {exc}")


def blob(path):
    import hashlib
    raw=path.read_bytes()
    return hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()


def differences(expected, actual, keys):
    diffs=[]
    for key in keys:
        left, right=expected[key], actual[key]
        if key=="possibleRebuy":
            if left!=right: diffs.append("possibleRebuy mismatch")
            continue
        for i,(l,r) in enumerate(zip_longest(left,right),1):
            if l is None or r is None:
                diffs.append(f"{key} row {i}: missing/extra")
                continue
            for field,value in l.items():
                if r.get(field)!=value:
                    diffs.append(f"{key} row {i} {field}: expected {value!r}, found {r.get(field)!r}")
    return diffs


def evaluate(root, paths, versions, failures, stable):
    checks={f"PQA-{i:02}":result("ikke verificeret","Kræver særskilt kildekontrol") for i in range(1,15)}
    snapshot=guarded(lambda: json.loads((root/"scripts/pqa_snapshot.json").read_text()))
    if "status" in snapshot:
        snapshot={}
    comparisons={}
    for name,number in [("Smagninger","01"),("Lager","06")]:
        def check_csv(name=name):
            src=paths[name]
            target=root/"data"/(name.lower()+".csv")
            headers, rows=csv_records(src)
            diffs=compare_csv(src,target)
            expected=snapshot.get(name,{})
            receipt=(expected.get("file_id")==versions[name]["id"]
                     and str(expected.get("version"))==versions[name]["version"]
                     and expected.get("blob")==blob(src)==blob(target))
            info={"rows":len(rows),"fields":len(headers),"differences":diffs,
                  "snapshot_matches_current_library":receipt}
            if name=="Lager":
                q=[int(row["Antal"]) for row in rows]
                info.update(total=sum(q),negative=sum(x<0 for x in q))
            comparisons[name]=info
            return result("afvigelse" if diffs or not receipt or info.get("negative",0) else "verificeret",info)
        checks["PQA-"+number]=guarded(check_csv)
    # Validate current Library scores/IDs against the established validator.
    # No substitute GitHub data for a missing Library source.
    def rules():
        with tempfile.TemporaryDirectory() as d:
            import shutil
            p=Path(d); (p/"data").mkdir()
            for n in ("Smagninger","Lager"):
                shutil.copyfile(paths[n], p/"data"/(n.lower()+".csv"))
            # Reuse the established validation logic with the published, separately
            # reconciled rebuy export. This does not substitute for PQA-08/09.
            shutil.copyfile(root/"sweetspot.json",p/"sweetspot.json")
            errors,warnings=validate(p)
            new=[w for w in warnings if w not in HISTORICAL_EXCEPTIONS]
            return result("afvigelse" if errors or new else "verificeret",
                          {"errors":errors,"new_warnings":new,
                           "known_historical_exceptions":[w for w in warnings if w in HISTORICAL_EXCEPTIONS]})
    r=guarded(rules)
    for n in ("02","03","04"):
        checks["PQA-"+n]=r
    def list_check(keys):
        expected=source_lists(paths["Sweetspot"].read_text(encoding="utf-8-sig"))
        d=[]
        for file in ("sweetspot.json","sandbox/sweetspot.json"):
            actual=json.loads((root/file).read_text())
            d.extend(f"{file}: {x}" for x in differences(expected,actual,keys))
            if digest(actual)!=snapshot.get("export"):
                d.append(f"{file}: approved snapshot digest mismatch")
        return result("afvigelse" if d else "verificeret", d or "Alle relevante felter stemmer.")
    checks["PQA-08"]=guarded(lambda:list_check(("red","white")))
    checks["PQA-09"]=guarded(lambda:list_check(("rebuy","possibleRebuy")))
    if checks["PQA-09"]["status"]=="verificeret" and r["status"]!="verificeret":
        checks["PQA-09"]=result("ikke verificeret",{"export":"matches","score_validation":r})
    # Versions/bytes and curated exports together; pending releases must be
    # classified by the final report with the actual approval evidence.
    relevant=[checks[k]["status"] for k in ("PQA-01","PQA-06","PQA-08","PQA-09")]
    checks["PQA-10"]=result("afvigelse" if "afvigelse" in relevant else
                            "verificeret" if stable and all(x=="verificeret" for x in relevant)
                            else "ikke verificeret", comparisons)
    def status_check():
        master=paths["Master"].read_text(encoding="utf-8-sig")
        status=paths["Status"].read_text(encoding="utf-8-sig")
        mv=re.search(r"\*\*Version:\*\*\s*(\S+)",master)
        sv=re.search(r"\*\*Master:\*\*[^\n]*version\s+([\d.]+)",status)
        if not mv or not sv:
            return result("ikke verificeret","Kunne ikke aflæse Master-version")
        return result("afvigelse" if mv[1]!=sv[1] else "ikke verificeret",
                      {"master":mv[1],"status_reference":sv[1],
                       "remaining":"Kontrollér også Status' aktualitet og åbne opgaver."})
    checks["PQA-14"]=guarded(status_check)
    checks["PQA-05"]=result("ikke verificeret","Historisk sammenligning kræver verificeret tidligere version og data-PR.")
    checks["PQA-07"]=result("ikke verificeret","Journaler, lagertræk og slutkvitteringer skal afstemmes særskilt.")
    checks["PQA-13"]=result("ikke verificeret","Gældende Master og faglig efterlevelse skal vurderes særskilt.")
    return {"sources":versions,"source_failures":failures,"stable_library":stable,"checks":checks,"comparisons":comparisons}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--helpers",type=Path,required=True)
    args=p.parse_args()
    sys.path.insert(0,str(args.helpers.resolve()))
    from library_hosted_apps import HostedAppsClient
    with tempfile.TemporaryDirectory() as d:
        collected=collect(HostedAppsClient(),args.helpers.resolve(),Path(d))
        print(json.dumps(evaluate(args.repo.resolve(),*collected),ensure_ascii=False))


if __name__=="__main__":
    main()
