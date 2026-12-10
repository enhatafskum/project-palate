"""Read-only GitHub checks for the production data branch. No credentials required."""
import argparse
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://api.github.com/repos/enhatafskum/project-palate/"
TARGET = "main"


def get(path, **query):
    url = BASE + path + ("?" + urlencode(query) if query else "")
    with urlopen(Request(url, headers={"User-Agent": "PALATE-order-test"}), timeout=20) as response:
        return json.load(response)


def validated_run(pr, head, base, read=get):
    """Match the PR independently of optional workflow associations."""
    if (pr["base"]["ref"], pr["base"]["sha"], pr["head"]["sha"]) != (TARGET, base, head):
        raise ValueError("PR head or base changed")
    runs = read("actions/workflows/pqa.yml/runs", event="pull_request", head_sha=head, per_page=100)
    for run in runs["workflow_runs"]:
        if (run["event"], run["head_sha"], run["head_branch"], run["path"]) != (
            "pull_request", head, pr["head"]["ref"], ".github/workflows/pqa.yml"
        ):
            continue
        links = run.get("pull_requests")
        if links and not any(p["number"] == pr["number"] and p["base"]["sha"] == base
                             and p["head"]["sha"] == head for p in links):
            raise ValueError("Conflicting workflow PR")
        if run["status"] != "completed":
            return None
        jobs = read(f"actions/runs/{run['id']}/jobs")["jobs"]
        checks = [j for j in jobs if j["name"] == "validate"]
        if run["conclusion"] != "success" or len(checks) != 1 or (
            checks[0]["run_id"], checks[0]["head_sha"], checks[0]["conclusion"]
        ) != (run["id"], head, "success"):
            raise ValueError("PQA failed or validate evidence missing")
        return run["id"]
    return None


def status(head, base, number, read=get):
    pr = read(f"pulls/{number}")
    return "success" if validated_run(pr, head, base, read) else "pending"


def green_run(head, base, read=get):
    matches = [p for p in read(f"commits/{head}/pulls")
               if p["merged_at"] and p["head"]["sha"] == head and
               p["base"]["sha"] == base and p["base"]["ref"] == TARGET]
    if len(matches) != 1:
        raise ValueError("Expected one merged data PR")
    run_id = validated_run(matches[0], head, base, read)
    if not run_id:
        raise ValueError("PR validation pending")
    return matches[0]["number"], run_id


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--target", choices=[TARGET], default=TARGET)
    p.add_argument("action",choices=["find","status"]);p.add_argument("ref")
    p.add_argument("base",nargs="?");p.add_argument("number",nargs="?",type=int)
    args=p.parse_args()
    TARGET=args.target
    if args.action=="find":
        prs=get("pulls",state="open",head="enhatafskum:"+args.ref,base=TARGET)
        print(prs[0]["number"] if prs else 0)
    else:
        print(status(args.ref,args.base,args.number))
