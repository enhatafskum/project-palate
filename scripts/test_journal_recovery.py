import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import journal as j


def stock_order(number, name, before, after):
    return dict(schema_version=1, registration_id=number, approved=True, environment='production',
                approved_at='2026-12-06T20:00:00+01:00', wine=dict(name=name,vintage=None),
                type='stock_correction', stock=dict(before=before,after=after,delta=after-before))


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.data={k:(j.ROOT/j.stock_path(k)).read_bytes() for k in j.FILES}
        fields,rows=j.table(self.data['Lager'])
        self.a=stock_order('A','Synthetic NV',0,1)
        row=dict.fromkeys(fields,'')
        row.update(Vin='Synthetic NV',Antal=1,index=20)
        self.a['stock']['new_row']=row
        self.b=stock_order('B','Synthetic NV',1,2)
        self.c=stock_order('C',rows[0]['Vin'],int(rows[0]['Antal']),int(rows[0]['Antal'])+1)
        self.c['wine']['vintage']=rows[0]['Årgang']

    def select(self):
        docs={o['registration_id']+'.json':j.payload(o) for o in (self.a,self.b,self.c)}
        return j.select_orders(self.data,docs,'2026-12-07',lambda data:None)

    def test_technical_fields_and_chain(self):
        data,accepted,blocked=self.select()
        self.assertFalse(blocked)
        self.assertEqual(len(accepted),3)
        row=j.table(data['Lager'])[1][-1]
        self.assertEqual((row['Årgang'],row['Antal']),('', '2'))
        self.assertIn('index',self.a['stock']['new_row'])
        self.assertEqual(data['Smagninger'],self.data['Smagninger'])

    def test_real_conflicts_only_hold_dependent_orders(self):
        for field,value in [('index','substantive text'),('unknown','value'),('Årgang','2024'),('Antal',1.5)]:
            with self.subTest(field=field):
                self.setUp()
                self.a['stock']['new_row'][field]=value
                data,accepted,blocked=self.select()
                self.assertEqual([n for _,n,_,_ in accepted],['C.json'])
                self.assertEqual(set(blocked),{'A.json','B.json'})
                self.assertFalse(any(r['Vin']=='Synthetic NV' for r in j.table(data['Lager'])[1]))


class DiskLibrary:
    """Versioned test store with independent downloads and write checks."""
    def __init__(self,root):
        self.root=root
        self.paths={}
        self.versions={}
        self.writes=[]
        self.fail=None

    def put(self,folder,name,ident,version,raw):
        p=self.root/folder.strip('/')/name
        p.parent.mkdir(exist_ok=True,parents=True)
        p.write_bytes(raw)
        self.paths[ident]=p
        self.versions[ident]=version

    def read(self,folder,ids):
        found={}
        for i in ids:
            f=self.paths[i]
            assert f.parent==self.root/folder.strip('/')
            p=Path(tempfile.mkdtemp(dir=self.work))/f.name
            p.write_bytes(f.read_bytes())
            for k,v in [('id',i),('version',str(self.versions[i]))]:
                os.setxattr(p,'user.library-file-'+k,v.encode())
            found[i]=p
        return found

    def index(self,folder):
        return {p.name:dict(library_file_id=i,version_id=self.versions[i],created_at='0')
                for i,p in self.paths.items() if p.parent==self.root/folder.strip('/')}

    def write(self,folder,name,raw,old=None):
        if name==self.fail:
            self.fail=None
            raise OSError('simulated transfer interruption')
        i=j.meta(old)['file_id'] if old else 'receipt-'+name
        if old:
            assert self.versions[i]==j.meta(old)['version']
        else:
            assert i not in self.paths
        self.put(folder,name,i,self.versions.get(i,-1)+1,raw)
        self.writes.append(name)
        return self.read(folder,[i])[i]


def rehearse(raw):
    """Use the normal prepare/finish entry points against disposable stores."""
    order=json.loads(raw);name=order['registration_id']+'.json'
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp);repo=d/'repo';lib=DiskLibrary(d/'library')
        subprocess.run(['git','clone','-q',str(j.ROOT),str(repo)],check=True)
        base=j.git(repo,'rev-parse','HEAD').decode().strip()
        snap=json.loads((repo/'scripts/pqa_snapshot.json').read_bytes())
        for k,i in j.FILES.items():
            snap[k]['blob']=j.blob((repo/j.stock_path(k)).read_bytes())
            lib.put(j.HOME_DIR,'Project_PALATE_'+k+'.csv',i,snap[k]['version'],(repo/j.stock_path(k)).read_bytes())
        (repo/'scripts/pqa_snapshot.json').write_bytes(j.payload(snap))
        j.git(repo,'-c','user.name=Test','-c','user.email=test@localhost','commit','-qam','Synthetic baseline','--allow-empty')
        lib.put(j.HOME_DIR,'bogfoert.json',j.MARKER,2,j.payload(dict(sources={k:snap[k] for k in j.FILES})))
        lib.put(j.JOURNAL,'behandling.json',j.CONTROL,0,j.payload(dict(owner=None,expires=0,batch=None)))
        lib.put(j.INBOX,name,'original',0,raw)
        def run(mode,reply=None):
            lib.work=Path(tempfile.mkdtemp(dir=d))
            return j.run(lib,mode,'test',reply or {})
        with patch.object(j,'ROOT',repo):
            lib.fail='bogfoert.json'
            try: run('prepare')
            except OSError as exc: assert 'simulated' in str(exc)
            else: raise AssertionError('Missing interruption')
            assert run('prepare')['state']=='prepared'
            for k,i in j.FILES.items():
                (repo/j.stock_path(k)).write_bytes(lib.paths[i].read_bytes())
                snap[k].update(version=lib.versions[i],blob=j.blob(lib.paths[i].read_bytes()))
            (repo/'scripts/pqa_snapshot.json').write_bytes(j.payload(snap))
            j.git(repo,'-c','user.name=Test','-c','user.email=test@localhost','commit','-qam','Isolated data')
            published=j.git(repo,'rev-parse','HEAD').decode().strip()
            j.git(repo,'init','-q','--bare',str(d/'remote'))
            j.git(repo,'remote','set-url','origin',str(d/'remote'))
            j.git(repo,'push','-q','origin','HEAD:refs/heads/main')
            with patch.object(j,'green_run',return_value=(1,1)):
                result=run('finish',dict(state='verified',sha=published))
            assert result['registrations']==[order['registration_id']]
            receipt=json.loads(lib.paths['receipt-'+name].read_bytes())
            assert receipt['source_sha256']==j.sha(raw)
            writes=lib.writes.copy()
            assert run('prepare')['state']=='idle' and lib.writes==writes
            assert writes.count('Project_PALATE_Lager.csv')==1 and writes.count(name)==1
            assert lib.paths['original'].read_bytes()==raw
            assert j.git(repo,'show',base+':data/smagninger.csv')==(repo/'data/smagninger.csv').read_bytes()
            previous=j.table(j.git(repo,'show',base+':data/lager.csv'))[1]
            current=j.table((repo/'data/lager.csv').read_bytes())[1]
            assert current[:-1]==previous and current[-1]['Antal']=='1'
            return receipt['result']


class RecoveryTest(unittest.TestCase):
    def test_abort_resume_repeat(self):
        fixture=QueueTests()
        fixture.setUp()
        self.assertEqual(rehearse(j.payload(fixture.a))['after'],1)
