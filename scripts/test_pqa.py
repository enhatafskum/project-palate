import unittest,tempfile,csv,json
from pathlib import Path
from pqa_validate import validate
class PQA(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/'data').mkdir()
        self.header='Smagning_ID,Vin,Type,Spor,Stilakse,Gns_score,Fylde,Sødme,Drikkeglæde,Helhed,Balance,Stilmatch,Genkøb,Anbefaling'
        self.row='1,Test,Rød,Balanceret kraft,7.5,8,5,5,8,8,8,8,8,8'
        self.tasting(self.row)
        self.stock('Test,2024,2')
        self.candidates(1)
    def tasting(self,*rows):
        (self.root/'data/smagninger.csv').write_text(self.header+'\n'+'\n'.join(rows)+'\n',encoding='utf-8')
    def stock(self,*rows):
        (self.root/'data/lager.csv').write_text('Vin,Årgang,Antal\n'+'\n'.join(rows)+'\n',encoding='utf-8')
    def candidates(self,rank):
        (self.root/'sweetspot.json').write_text(json.dumps({'red':[{'rank':rank,'name':'Test'}],'white':[],'rebuy':[]}),encoding='utf-8')
    def test_valid(self): self.assertEqual(validate(self.root),([],[]))
    def test_duplicate_id(self):
        self.tasting(self.row,self.row); self.assertTrue(validate(self.root)[0])
    def test_score(self):
        self.tasting(self.row[:-1]+'11'); self.assertTrue(validate(self.root)[0])
    def test_average(self):
        self.tasting(self.row.replace(',7.5,8,',',7.5,9,')); self.assertTrue(validate(self.root)[0])
    def test_negative_stock(self):
        self.stock('Test,2024,-1'); self.assertTrue(validate(self.root)[0])
    def test_duplicate_stock(self):
        self.stock('Test,2024,2','Test,2024,2'); self.assertTrue(validate(self.root)[0])
    def test_rank(self):
        self.candidates(2); self.assertTrue(validate(self.root)[0])
    def test_malformed(self):
        self.tasting('1,Test'); self.assertRaises(ValueError,validate,self.root)
    def test_missing_historical(self):
        self.tasting(self.row.replace(',7.5,',',,')); e,w=validate(self.root); self.assertFalse(e); self.assertTrue(w)
    def test_missing_average(self):
        self.tasting(self.row.replace(',7.5,8,',',7.5,,'))
        e,w=validate(self.root); self.assertTrue(any('Gns_score' in x for x in e))
    def test_invalid_numeric(self):
        self.tasting(self.row.replace(',7.5,',',bad,'))
        e,w=validate(self.root); self.assertTrue(any('Stilakse' in x for x in e))
    def test_rebuy(self):
        p=self.root/'sweetspot.json'
        d=json.loads(p.read_text()); d['rebuy']=[{'rank':2,'name':'Test','desire':'11','overall':'8,5'}]
        p.write_text(json.dumps(d)); e,w=validate(self.root); self.assertEqual(len(e),2)
    def test_temperature_rebuy(self):
        name='Rudi Rüttger Neuleininger Sonnenberg Spätburgunder Réserve'
        self.tasting(f'23,{name},Rød,Finesse & saftighed,3,7.5,3,3,7.5,7.5,8.5,7.5,7,7',f'24,{name},Rød,Finesse & saftighed,3,9,5,5,9,9,9,9,9,9')
        p=self.root/'sweetspot.json'
        d=json.loads(p.read_text()); d['rebuy']=[{'rank':1,'name':name+' 2022','desire':'9 ved optimal temperatur (~15 °C), ellers 7','overall':'9 ved optimal temperatur'}]
        p.write_text(json.dumps(d)); self.assertEqual(validate(self.root)[0],[])
        self.tasting(self.row)
        self.assertTrue(validate(self.root)[0])
    def test_track(self):
        self.tasting(self.row.replace('Balanceret kraft','Unknown')); self.assertTrue(validate(self.root)[0])
if __name__=='__main__': unittest.main()
