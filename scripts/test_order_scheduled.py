import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from order_scheduled import FILES, ORIGIN, QUEUE, SNAPSHOT, TARGET, blob, next_action
from pqa_orders import table

class Scheduled(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = Path(self.tmp.name)
        self.out = self.src / "out"
        root = Path(__file__).resolve().parents[1]
        self.meta = {}
        self.files = {path:(root/path).read_bytes() for path in
                      (SNAPSHOT,"data/lager.csv","data/smagninger.csv","sweetspot.json")}
        snapshot = json.loads(self.files[SNAPSHOT])
        for n, fid in FILES.items():
            self.save(f"Project_PALATE_{n}.csv",self.files[f"data/{n.lower()}.csv"],fid,snapshot[n]["version"])
        row = table(self.files["data/lager.csv"])[1][0]
        order = dict(id="UNIT-SCHEDULE", wine=row["Vin"],vintage=row["Årgang"],before=int(row["Antal"]),
                     after=int(row["Antal"])+1,received="2026-12-01T12:00:00+00:00")
        self.q = dict(pending=[order], recent=[],processed=0)
        self.queue()
        self.base = "a"*40
        self.sha = "b"*40
        self.history = []
        self.result = "success"

    def save(self, name, raw, fid, version):
        (self.src/name).write_bytes(raw)
        self.meta[name] = dict(file_id=fid,version=version,sha256=hashlib.sha256(raw).hexdigest())
        (self.src/"readback.json").write_text(json.dumps(self.meta))

    def queue(self):
        self.save("ordrer.json",json.dumps(self.q).encode(),QUEUE,8)

    def read(self,path,**params):
        import base64
        if path.startswith("git/ref/"): return {"object":{"sha":self.base}}
        if path.startswith("contents/"):
            raw = self.files[path.removeprefix("contents/")]
            return dict(content=base64.b64encode(raw).decode(),sha=blob(raw))
        if path=="commits":return self.history+[dict(sha=ORIGIN)]
        if path=="commits/"+self.sha:return self.commit
        if path=="pulls/7":return dict(base=dict(ref=TARGET,sha=self.base),head=dict(ref="candidate",sha=self.sha))
        if path=="actions/workflows/pqa.yml/runs":
            return dict(workflow_runs=[dict(id=1,status="completed",conclusion=self.result,
                        head_branch="candidate",pull_requests=[dict(number=7,base=dict(sha=self.base),head=dict(sha=self.sha))],html_url="test")])
        if path=="actions/runs/1/jobs":return dict(jobs=[dict(name="validate",conclusion=self.result)])
        raise AssertionError(path)

    def step(self,*args):
        return next_action(self.src,self.out,*args,read=self.read)

    def test_empty_queue_without_github(self):
        self.q["pending"]=[];self.queue()
        self.assertEqual(next_action(self.src,self.out,read=lambda *a:self.fail()),{"action":"empty"})

    def test_identity_mismatch(self):
        self.meta["ordrer.json"]["file_id"]="wrong"
        (self.src/"readback.json").write_text(json.dumps(self.meta))
        with self.assertRaisesRegex(ValueError,"readback"):self.step()

    def test_unrelated_change(self):
        f="Project_PALATE_Smagninger.csv"
        self.save(f,(self.src/f).read_bytes()+b"\n",FILES["Smagninger"],42)
        with self.assertRaisesRegex(ValueError,"Unexpected"):self.step()

    def test_bytes_must_match_source_readback(self):
        f=self.src/"Project_PALATE_Lager.csv"
        f.write_bytes(f.read_bytes()+b"\n")
        with self.assertRaisesRegex(ValueError,"Invalid Library readback"):self.step()

    def test_no_receipt_for_another_order_with_same_id(self):
        self.history=[dict(sha=self.sha,commit=dict(message="PALATE order UNIT-SCHEDULE wrong"))]
        with self.assertRaisesRegex(ValueError,"Order ID conflict"):self.step()

    def test_resume_validate_publish_and_receipt(self):
        action=self.step()
        self.assertEqual(action["action"],"replace_source")
        name=action["file"]
        self.save(name,(self.out/name).read_bytes(),action["file_id"],action["expected_version"]+1)
        package=self.step()
        self.assertEqual(set(package["paths"]),{"data/lager.csv",SNAPSHOT})
        self.commit=dict(commit=dict(message=package["message"]),parents=[dict(sha=self.base)],
                         files=[dict(filename=k,status="modified",sha=v) for k,v in package["paths"].items()])
        self.result="failure"
        with self.assertRaisesRegex(ValueError,"PQA failed"):self.step(self.sha,7)
        self.result="success"
        self.assertEqual(self.step(self.sha,7)["action"],"advance")
        for path in package["paths"]:self.files[path]=(self.out/path).read_bytes()
        self.history=[dict(sha=self.sha,commit=self.commit["commit"])]
        self.base=self.sha
        self.assertEqual(self.step()["action"],"save_receipt")
        raw=(self.out/"ordrer.json").read_bytes()
        self.assertEqual(json.loads(raw)["recent"][0]["commit"],self.sha)
        self.save("ordrer.json",raw,QUEUE,9)
        self.assertEqual(self.step()["action"],"empty")
