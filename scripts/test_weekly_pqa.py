import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dplus
import pqa_weekly as p


class OfflinePQA(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'copy'
        subprocess.run(['git', 'clone', '-q', str(dplus.ROOT), str(self.root)], check=True)
        self.enterContext(patch.object(dplus, 'ROOT', self.root))
        self.base = self.head()

    def head(self):
        return p.git(self.root, 'rev-parse', 'HEAD').decode().strip()

    def commit(self):
        p.git(self.root, 'add', '.')
        p.git(self.root, '-c', 'user.name=Test', '-c', 'user.email=test@localhost',
              'commit', '-qm', 'Isolated change')

    def audit(self):
        return p.evaluate(self.base, self.head())

    def test_pinned_sources_and_rules(self):
        for check in self.audit().values():
            self.assertTrue(check['ok'], check)

    def test_missing_source_preserves_independent_checks(self):
        (self.root/'data/smagninger.csv').unlink()
        r = self.audit()
        self.assertFalse(r['smagninger']['ok'])
        self.assertFalse(r['rules']['ok'])
        self.assertTrue(r['lager']['ok'])
        self.assertTrue(r['lists']['ok'])

    def test_modified_checkout(self):
        path = self.root/'data/lager.csv'
        path.write_bytes(path.read_bytes() + b'\n')
        self.assertFalse(self.audit()['lager']['ok'])

    def test_unreceipted_edit_even_if_later_reverted(self):
        path = self.root/'data/smagninger.csv'
        raw = path.read_bytes()
        path.write_bytes(raw + b'\n')
        self.commit()
        path.write_bytes(raw)
        self.commit()
        self.assertFalse(self.audit()['history']['ok'])
        self.assertFalse(p.evaluate(self.base, self.base)['end']['ok'])

    def test_missing_sweetspot_never_green(self):
        (self.root/'sweetspot.json').unlink()
        self.assertFalse(self.audit()['lists']['ok'])

    def test_changed_sandbox(self):
        (self.root/'sandbox/sweetspot.json').write_text('{}')
        self.commit()
        self.assertFalse(self.audit()['lists']['ok'])
