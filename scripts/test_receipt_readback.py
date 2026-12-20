import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import os
import journal as j


class FakeLibrary:
    def __init__(self, path, visibility=0, read_failure=None):
        self.path=path
        self.visibility=visibility
        self.read_failure=read_failure
        self.created=False
        self.writes=0
        self.name="TEST.json"
        self.raw=j.payload({"registration_id":"TEST","source_sha256":"abc"})
        self.id="receipt-id"
        self.indexes=0
        self.saves=0
        self.fences=0

    def index(self, folder):
        assert folder==j.DONE
        self.indexes+=1
        if not self.created or self.visibility>0:
            if self.created: self.visibility-=1
            return {}
        return {self.name:{"library_file_id":self.id,"version_id":0}}

    def read(self,folder,ids):
        assert folder==j.DONE and ids==[self.id]
        if self.read_failure:
            failure=self.read_failure
            self.read_failure=None
            raise failure
        p=self.path/self.name
        p.write_bytes(self.raw)
        os.setxattr(p,'user.library-file-id',self.id.encode())
        os.setxattr(p,'user.library-file-version',b'0')
        return {self.id:p}

    def write(self,folder,name,raw):
        assert not self.created
        self.created=True
        self.writes+=1
        self.raw=raw
        return j.verify_receipt(self,name,raw,expected_id=self.id)

    def save(self):
        self.saves+=1

    def fence(self):
        self.fences+=1


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib=FakeLibrary(Path(self.tmp.name))
        self.attempts={}
        self.sleep=patch.object(j.time,"sleep")
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    def finish(self):
        return j.finish_receipt(self.lib,self.lib.name,self.lib.raw,
                                self.attempts,self.lib.save,self.lib.fence)

    def test_delayed_visibility_single_create(self):
        self.lib.visibility=3
        self.finish()
        self.assertEqual(self.lib.writes,1)
        self.assertEqual(self.lib.saves,1)
        self.assertEqual(self.attempts[self.lib.name],j.sha(self.lib.raw))

    def test_missing_after_limit_resume_without_second_create(self):
        self.lib.visibility=20
        with self.assertRaises(j.ReceiptPending): self.finish()
        self.assertEqual(self.lib.writes,1)
        self.lib.visibility=0
        self.finish()
        self.assertEqual(self.lib.writes,1)

    def test_transfer_failure_not_retried(self):
        self.lib.read_failure=OSError("transfer warning")
        with self.assertRaisesRegex(OSError,"transfer warning"): self.finish()
        self.assertEqual(self.lib.writes,1)
        self.finish()
        self.assertEqual(self.lib.writes,1)

    def test_transient_missing_listing_only(self):
        self.lib.read_failure=j.MissingSource("Missing source")
        self.finish()
        self.assertEqual(self.lib.writes,1)

    def test_wrong_identity(self):
        self.lib.created=True
        with self.assertRaisesRegex(ValueError,"identity conflict"):
            j.verify_receipt(self.lib,self.lib.name,self.lib.raw,expected_id="other")

    def test_wrong_content(self):
        self.lib.created=True
        with self.assertRaisesRegex(ValueError,"Final receipt conflict"):
            j.verify_receipt(self.lib,self.lib.name,b'{"wrong": true}')

    def test_uncertain_create_never_repeated(self):
        with patch.object(self.lib,"write",side_effect=OSError("uncertain upload")) as w:
            with self.assertRaises(OSError): self.finish()
            with self.assertRaises(j.ReceiptPending): self.finish()
            self.assertEqual(w.call_count,1)

    def test_pending_payload_changed(self):
        self.attempts[self.lib.name]="different"
        with self.assertRaisesRegex(ValueError,"payload changed"): self.finish()
        self.assertEqual(self.lib.writes,0)

    def test_existing_receipt_never_created(self):
        self.lib.created=True
        self.finish()
        self.assertEqual(self.lib.writes,0)

    def test_duplicate_listing_is_not_retried(self):
        with patch.object(self.lib,"index",side_effect=ValueError("Invalid or duplicate journal filename")) as index:
            with self.assertRaisesRegex(ValueError,"duplicate"): self.finish()
            self.assertEqual(index.call_count,1)
        self.assertEqual(self.lib.writes,0)


if __name__=="__main__":
    unittest.main()
