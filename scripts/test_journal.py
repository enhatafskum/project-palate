import copy
import unittest
from pathlib import Path
from journal import project,table,encode,stock_path

class JournalProjection(unittest.TestCase):
    def setUp(self):
        self.data={}
        for n in ('Smagninger','Lager'):
            raw=(Path(__file__).resolve().parents[1]/stock_path(n)).read_bytes()
            fields,_=table(raw)
            rows=[dict(Vin='Test',Årgang='2024',Antal='6')] if n=='Lager' else []
            self.data[n]=encode(fields,rows,raw)
        self.order=dict(registration_id='T-1',schema_version=1,environment='production',approved=True,
                        approved_at='2026-12-06T12:00:00+01:00',wine={'name':'Test','vintage':2024},
                        type='tasting_and_stock',stock=dict(before=6,delta=-1,after=5),
                        tasting=dict(Drikkeglæde=9,Helhed=9,Balance=8.5,Stilmatch=9,Genkøb=9,Anbefaling=9,
                                     Fylde=5,Sødme=5,Type='Hvid',Spor='Fylde & fad',Stilakse=5,Situation='test',Note='ordret'))
    def apply(self):
        return project(self.data,self.order,'2026-12-06')
    def test_tasting_and_stock(self):
        self.assertEqual(self.apply()['after'],5)
        self.assertEqual(table(self.data['Smagninger'])[1][0]['Gns_score'],'8.92')
        with self.assertRaisesRegex(ValueError,'starting quantity'):self.apply()
    def test_tasting_only(self):
        self.order.pop('stock');self.order['type']='tasting';before=self.data['Lager']
        self.assertEqual(self.apply()['tasting_id'],1)
        self.assertEqual(before,self.data['Lager'])
    def test_remove_and_repurchase(self):
        self.order.pop('tasting');self.order.update(type='stock_correction',stock=dict(before=6,after=0,delta=-6))
        fields,rows=table(self.data['Lager']);self.apply()
        self.assertEqual(table(self.data['Lager'])[1],[])
        self.order.update(type='purchase',stock=dict(before=0,after=6,delta=6,new_row=rows[0]))
        self.apply();self.assertEqual(table(self.data['Lager'])[1],rows)
    def test_conflict(self):
        self.order['stock']['before']=7;before=copy.deepcopy(self.data)
        with self.assertRaises(ValueError):self.apply()
        self.assertEqual(self.data,before)
