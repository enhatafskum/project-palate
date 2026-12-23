"""Reproduce a single registration from its exact parent and verify the whole change."""
import json
import re
import sys
from datetime import datetime


from journal import ROOT, STAMP, check, project
from pqa_registration import FILES, git, stock_path


def prepare(base, order):
    check(re.fullmatch('[0-9a-f]{40}', base), 'Invalid base')
    ident = order['registration_id']
    check(re.fullmatch('[A-Za-z0-9_-]{1,80}', ident), 'Invalid ID')
    path = f'registrations/{ident}.json'
    if git(ROOT, 'ls-tree', base, '--', path):
        saved = json.loads(git(ROOT, 'show', f'{base}:{path}'))
        check(saved['order'] == order, 'Registration ID conflict')
        return {}
    check(order['environment'] == 'production' and not ident.upper().startswith('TEST-'), 'Production only')
    legacy = json.loads(git(ROOT, 'show', base + ':scripts/dplus_legacy.json'))
    check(ident not in legacy, 'Already booked before D+')
    check(datetime.fromisoformat(order['approved_at']).utcoffset() is not None, 'Missing timezone')
    previous = {key: git(ROOT, 'show', f'{base}:{stock_path(key)}') for key in FILES}
    data = previous.copy()
    day = datetime.fromisoformat(order['approved_at']).astimezone(STAMP).date()
    result = project(data, order, day.isoformat())
    check(data['Smagninger'].startswith(previous['Smagninger']), 'Historical bytes changed')
    changes = {stock_path(k): raw for k, raw in data.items() if raw != previous[k]}
    receipt = dict(base=base, order=order, result=result)
    changes[path] = (json.dumps(receipt, ensure_ascii=False, indent=2) + '\n').encode()
    return changes


def verify(base, head):
    check(re.fullmatch('[0-9a-f]{40}', head), 'Invalid candidate')
    check(git(ROOT, 'show', '-s', '--format=%P', head).decode().strip() == base,
          'Stale or non-linear registration')
    paths = git(ROOT, 'diff', '--name-only', '--no-renames', '-z', base, head).decode().split('\0')[:-1]
    receipts = [p for p in paths if re.fullmatch(r'registrations/[A-Za-z0-9_-]{1,80}\.json', p)]
    check(len(receipts) == 1, 'Expected one receipt')
    receipt = json.loads(git(ROOT, 'show', f'{head}:{receipts[0]}'))
    expected = prepare(base, receipt['order'])
    check(set(paths) == set(expected), 'Unexpected or missing files')
    for path, raw in expected.items():
        check(git(ROOT, 'ls-tree', head, '--', path).startswith(b'100644 blob '), 'Invalid mode')
        check(git(ROOT, 'show', f'{head}:{path}') == raw, 'Unexpected change: ' + path)


if __name__ == '__main__':
    if len(sys.argv) == 2 and sys.argv[1] == '--prepare':
        base = git(ROOT, 'rev-parse', 'HEAD').decode().strip()
        changes = prepare(base, json.loads(sys.stdin.buffer.read()))
        for path, raw in changes.items():
            destination = ROOT / path
            destination.parent.mkdir(exist_ok=True)
            destination.write_bytes(raw)
        print(json.dumps({'base': base, 'files': sorted(changes)}))
    else:
        verify(*sys.argv[1:])
