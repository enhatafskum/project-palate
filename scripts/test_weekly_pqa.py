import json
import tempfile
import unittest
from pathlib import Path
import pqa_weekly as p


class OfflinePQA(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib=Path(self.tmp.name)
        self.root=Path(__file__).resolve().parents[1]
        snapshot=json.loads((self.root/"scripts/pqa_snapshot.json").read_text())
        self.versions={}
        self.paths={}
        for name in ("Smagninger","Lager"):
            source=self.root/"data"/(name.lower()+".csv")
            target=self.lib/p.NAMES[name]
            target.write_bytes(source.read_bytes())
            self.paths[name]=target
            self.versions[name]={"id":snapshot[name]["file_id"],"version":str(snapshot[name]["version"])}
        for name,s in (("Master","**Version:** 2.15"),("Status","**Master:** file version 2.13")):
            target=self.lib/p.NAMES[name]
            target.write_text(s,encoding="utf-8")
            self.paths[name]=target

    def audit(self):
        return p.evaluate(self.root,self.paths,self.versions,{},True)["checks"]

    def test_equal_csv_and_score_tests_pass(self):
        r=self.audit()
        for i in ("01","02","03","04","06"):
            self.assertEqual(r["PQA-"+i]["status"],"verificeret")

    def test_missing_source_preserves_independent_checks(self):
        self.paths.pop("Smagninger")
        r=self.audit()
        self.assertEqual(r["PQA-01"]["status"],"ikke verificeret")
        self.assertEqual(r["PQA-06"]["status"],"verificeret")
        self.assertEqual(r["PQA-10"]["status"],"ikke verificeret")

    def test_source_version_mismatch_is_not_green(self):
        self.versions["Lager"]["version"]="99999"
        r=self.audit()
        self.assertEqual(r["PQA-06"]["status"],"afvigelse")

    def test_historical_and_master_checks_not_falsely_green(self):
        r=self.audit()
        for i in ("05","07","13"):
            self.assertEqual(r["PQA-"+i]["status"],"ikke verificeret")
        self.assertEqual(r["PQA-14"]["status"],"afvigelse")

    def test_missing_sweetspot_never_green(self):
        r=self.audit()
        self.assertEqual(r["PQA-08"]["status"],"ikke verificeret")
        self.assertEqual(r["PQA-09"]["status"],"ikke verificeret")


if __name__=="__main__":
    unittest.main()
