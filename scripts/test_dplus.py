import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dplus
import pqa_weekly
from journal import table


class Registration(unittest.TestCase):
    def test_purchase_tasting_retry_and_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'copy'
            subprocess.run(['git', 'clone', '-q', str(dplus.ROOT), str(root)], check=True)
            with patch.object(dplus, 'ROOT', root):
                self.exercise(root)

    def exercise(self, root):
        def commit():
            dplus.git(root, 'add', '.')
            dplus.git(root, '-c', 'user.name=Test', '-c', 'user.email=test@localhost',
                      'commit', '-qm', 'Isolated D+')
            return dplus.git(root, 'rev-parse', 'HEAD').decode().strip()

        base = dplus.git(root, 'rev-parse', 'HEAD').decode().strip()
        fields, _ = table((root / 'data/lager.csv').read_bytes())
        row = dict.fromkeys(fields, '')
        row.update(Vin='Synthetic D+', Antal=2, Type='Hvid', Spor='Fylde & fad')
        order = dict(schema_version=1, approved=True, approved_at='2026-12-23T12:00:00+01:00',
                     registration_id='ISOLATED-PURCHASE', environment='production',
                     type='purchase', wine=dict(name=row['Vin'], vintage=None),
                     stock=dict(before=0, delta=2, after=2, new_row=row))

        def register(parent):
            changes = dplus.prepare(parent, order)
            for path, raw in changes.items():
                dest = root / path
                dest.parent.mkdir(exist_ok=True)
                dest.write_bytes(raw)
            head = commit()
            dplus.verify(parent, head)
            self.assertEqual(dplus.prepare(head, order), {})
            return head

        with self.assertRaises(ValueError):
            dplus.prepare(base, dict(order, registration_id='ROUX-NV-20261206-01'))
        bought = register(base)
        order.update(type='tasting_and_stock', registration_id='ISOLATED-TASTING',
                     stock=dict(before=2, delta=-1, after=1),
                     tasting=dict(Drikkeglæde=8, Helhed=8, Balance=8, Stilmatch=8,
                                  Genkøb=8, Anbefaling=8, Type='Hvid', Spor='Fylde & fad',
                                  Stilakse=5, Fylde=5, Sødme=5, Situation='Test', Note='Test'))
        tasted = register(bought)
        report = pqa_weekly.evaluate(base, tasted)
        self.assertEqual(report["history"], dict(ok=True, evidence=[bought, tasted]))
        self.assertTrue(all(c["ok"] for c in report.values()), report)
        self.assertEqual(table((root / 'data/lager.csv').read_bytes())[1][-1]['Antal'], '1')
        with self.assertRaises(ValueError):
            dplus.verify(base, tasted)
        with self.assertRaises(ValueError):
            dplus.prepare(tasted, dict(order, approved=False))
        with self.assertRaises(ValueError):
            dplus.prepare(tasted, dict(order, registration_id='ISOLATED-STALE'))
        path = root / 'data/smagninger.csv'
        path.write_bytes(path.read_bytes().replace(b'Vin,', b'Changed,', 1))
        with self.assertRaises(ValueError):
            dplus.verify(tasted, commit())
