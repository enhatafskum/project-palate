import csv
import json
import shutil
import subprocess
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from pqa_orders import reconcile
from pqa_registration import FILES, stock_path

class Orders(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tmp=Path(self.temp.name)
        self.root=Path(__file__).resolve().parents[1]
        self.src=self.tmp/"sources"
        self.src.mkdir()
        for name in FILES:
            shutil.copy(self.root/stock_path(name),self.src/f"Project_PALATE_{name}.csv")
        with (self.root/stock_path("Lager")).open() as stream:
            row=next(csv.DictReader(stream))
        self.order=dict(id="unit-fixture",wine=row["Vin"],vintage=row["Årgang"],
                        before=int(row["Antal"]),after=int(row["Antal"])+1,received="2026-12-02T12:00:00Z")

    def plan(self,orders=None,preview=False):
        return reconcile(self.root,{"pending":orders if orders is not None else [self.order]},
                         self.src,self.tmp/"out",preview)

    def test_empty_without_reading_files(self):
        self.assertEqual(reconcile(None,{"pending":[]},None,None),{"state":"empty"})

    def test_conflicting_stock(self):
        self.order["before"]+=10
        with self.assertRaisesRegex(ValueError,"Stock conflict"):
            self.plan()

    def test_unrelated_history(self):
        p=self.src/"Project_PALATE_Smagninger.csv"
        p.write_bytes(p.read_bytes().replace(b"2026",b"2020",1))
        with self.assertRaisesRegex(ValueError,"Unexpected Smagninger"):
            self.plan()

    def test_partial_source_is_not_written_again(self):
        self.assertEqual(self.plan()["writes"],["Lager"])
        shutil.copy(self.tmp/"out/Project_PALATE_Lager.csv",self.src)
        self.assertEqual(self.plan()["writes"],[])

    def test_projection_in_sequence(self):
        second=dict(self.order,id="unit-fixture-2",before=self.order["after"],after=self.order["after"]+1)
        p=self.plan([self.order,second],True)
        self.assertEqual(len(p["pending"]),2)
        self.assertEqual(int(p["expected_stock"][0]["Antal"]),int(p["library_stock"][0]["Antal"])+2)

    def test_duplicate_queue_id(self):
        with self.assertRaisesRegex(ValueError,"Duplicate"):
            self.plan([self.order,self.order])
