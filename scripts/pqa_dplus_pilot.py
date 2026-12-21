"""Isolated D+ pilot: verify direct GitHub data against the pinned baseline."""
import csv, json, subprocess
from pathlib import Path
from pqa_sources import csv_records, vintage
from pqa_validate import validate, HISTORICAL_EXCEPTIONS
ROOT=Path(__file__).resolve().parents[1]
BASE="23e2f37b643271176c7e84b833cb76902180120a"
def old(path):
    raw=subprocess.check_output(["git","show",f"{BASE}:{path}"]).decode("utf-8-sig")
    rows=list(csv.DictReader(raw.splitlines(keepends=True),strict=True))
    for row in rows:
        if "Årgang" in row: row["Årgang"]=vintage(row["Årgang"])
    return rows
def current(path):
    return csv_records(ROOT/path)[1]
def check(ok,msg):
    if not ok: raise ValueError(msg)
a=old("data/smagninger.csv")
b=current("data/smagninger.csv")
check(b[:len(a)]==a,"Historical tastings changed")
original=subprocess.check_output(["git","show",f"{BASE}:data/smagninger.csv"])
check((ROOT/"data/smagninger.csv").read_bytes().startswith(original),"Historical tasting bytes changed")
check(len(b)==len(a)+2,"Unexpected tasting count")
check([r["Smagning_ID"] for r in b[-2:]]==["40","41"],"Unexpected IDs")
check(b[-2]["Vin"]=="FIKTIV DPLUS TESTVIN 002" and b[-1]["Vin"]=="Tony Bish Heartwood Chardonnay","Unexpected test wines")
s=old("data/lager.csv")
t=current("data/lager.csv")
matches=[r for r in s if r["Vin"]=="Tony Bish Heartwood Chardonnay" and r["Årgang"]=="2024"]
check(len(matches)==1 and matches[0]["Antal"]=="3","Unexpected baseline stock")
matches[0]["Antal"]="2"
check(s==t,"Unexpected stock changes")
receipt=json.loads((ROOT/"pilots/dplus/TEST-DPLUS-003-receipt.json").read_text())
check(receipt["test_only"] is True and receipt["registration_id"]=="TEST-DPLUS-003" and receipt["tasting_id"]==41 and receipt["stock_before"]==3 and receipt["stock_after"]==2 and receipt["delta"]==-1,"Receipt mismatch")
for path in ["sweetspot.json","sandbox/sweetspot.json"]:
    check((ROOT/path).read_bytes()==subprocess.check_output(["git","show",f"{BASE}:{path}"]),"Ranking changed")
errors,warnings=validate(ROOT)
check(not errors and not [w for w in warnings if w not in HISTORICAL_EXCEPTIONS],str((errors,warnings)))
print("D+ pilot: history, two tastings, stock movement, receipt, rankings and existing validator passed")
