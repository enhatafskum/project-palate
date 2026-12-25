"""Read-only Git checks for Master 3.0. Run in a clean, pinned main checkout.

Supply the previous independently verified main SHA and the current main SHA.
PR/job evidence, approval, public app, Master and Status remain separate checks.
"""
import json
import re
import sys

import dplus
from pqa_registration import git
from pqa_sources import audit, csv_records
from pqa_validate import validate, HISTORICAL_EXCEPTIONS


def history(base, head):
    # Check every first-parent movement, including a change later reverted.
    commits = git(dplus.ROOT, 'rev-list', '--first-parent', '--reverse',
                  base + '..' + head).decode().splitlines()
    parent = base
    verified = []
    for sha in commits:
        if git(dplus.ROOT, 'rev-parse', sha + '^1').decode().strip() != parent:
            raise ValueError('Baseline is not on first-parent history')
        paths = git(dplus.ROOT, 'diff', '--name-only', parent, sha, '--',
                    'data/lager.csv', 'data/smagninger.csv', 'registrations')
        if paths:
            dplus.verify(parent, sha)
            verified.append(sha)
        parent = sha
    if parent != head:
        raise ValueError('Unrelated or newer baseline')
    return verified


def evaluate(base, head):
    root = dplus.ROOT
    if not all(re.fullmatch('[0-9a-f]{40}', s) for s in (base, head)):
        raise ValueError('Expected two pinned commits')
    checks = {}

    def record(name, fn):
        try:
            checks[name] = dict(ok=True, evidence=fn())
        except Exception as exc:
            checks[name] = dict(ok=False, error=str(exc))

    def pinned():
        if git(root, 'rev-parse', 'HEAD').decode().strip() != head:
            raise ValueError('Checkout changed')
        return head

    def csv(name):
        path = 'data/' + name + '.csv'
        if (root/path).read_bytes() != git(root, 'show', head + ':' + path):
            raise ValueError('CSV differs from pinned commit')
        _, rows = csv_records(root/path)
        info = dict(rows=len(rows))
        if name == 'lager':
            counts = [int(r['Antal']) for r in rows]
            if any(n < 0 for n in counts):
                raise ValueError('Negative stock')
            info['bottles'] = sum(counts)
        return info

    def rules():
        errors, warnings = validate(root)
        errors.extend(w for w in warnings if w not in HISTORICAL_EXCEPTIONS)
        if errors:
            raise ValueError(errors)
        return warnings

    def lists():
        for path in ('scripts/pqa_snapshot.json', 'sweetspot.json', 'sandbox/sweetspot.json'):
            if (root/path).read_bytes() != git(root, 'show', head + ':' + path):
                raise ValueError('Unpinned ' + path)
        errors = audit(root, candidates_only=True)
        if errors:
            raise ValueError(errors)
        return 'Approved export and sandbox'

    record('start', pinned)
    record('history', lambda: history(base, head))
    for name in ('smagninger', 'lager'):
        record(name, lambda: csv(name))
    record('rules', rules)
    record('lists', lists)
    record('end', pinned)
    return checks


if __name__ == '__main__':
    checks = evaluate(*sys.argv[1:])
    print(json.dumps(checks, ensure_ascii=False))
    sys.exit(any(not c['ok'] for c in checks.values()))
