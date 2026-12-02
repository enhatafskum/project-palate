"""Read-only GitHub checks for the isolated order branch. No credentials required."""
import argparse
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://api.github.com/repos/enhatafskum/project-palate/"
TARGET = "palate-order-test-20261202"


def get(path, **query):
    url = BASE + path + ("?" + urlencode(query) if query else "")
    with urlopen(Request(url, headers={"User-Agent": "PALATE-order-test"}), timeout=20) as response:
        return json.load(response)


def status(head, base, number, read=get):
    pr = read(f"pulls/{number}")
    if (pr["base"]["ref"],pr["base"]["sha"],pr["head"]["sha"]) != (TARGET,base,head):
        raise ValueError("PR head or base changed")
    runs = read("actions/workflows/pqa.yml/runs", event="pull_request",head_sha=head,per_page=30)
    for run in runs["workflow_runs"]:
        if run["head_branch"] != pr["head"]["ref"]:
            continue
        if not any(p["number"] == number and p["base"]["sha"] == base and p["head"]["sha"] == head
                   for p in run["pull_requests"]):
            continue
        jobs = read(f"actions/runs/{run['id']}/jobs")["jobs"]
        matched = [j for j in jobs if j["name"]=="validate"]
        if run["status"] != "completed":
            return "pending"
        if run["conclusion"] != "success" or not matched or matched[0]["conclusion"] != "success":
            raise ValueError(f"PQA failed: {run['html_url']}")
        return "success"
    return "pending"


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--target", choices=[TARGET, "palate-bc-manuel", "palate-bc-planlagt"], default=TARGET)
    p.add_argument("action",choices=["find","status"]);p.add_argument("ref")
    p.add_argument("base",nargs="?");p.add_argument("number",nargs="?",type=int)
    args=p.parse_args()
    TARGET=args.target
    if args.action=="find":
        prs=get("pulls",state="open",head="enhatafskum:"+args.ref,base=TARGET)
        print(prs[0]["number"] if prs else 0)
    else:
        print(status(args.ref,args.base,args.number))
