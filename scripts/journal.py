"""PALATE journal: plan a batch once, reconcile its CSV projections, and verify receipts."""
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

from order_check_pr import green_run
from pqa_registration import FILES, git, stock_path
from pqa_sources import vintage
from pqa_validate import validate, HISTORICAL_EXCEPTIONS

ROOT = Path(__file__).resolve().parents[1]
HOME_DIR = '/Project PALATE'
JOURNAL = HOME_DIR + '/Journal'
INBOX = JOURNAL + '/Registreringer'
DONE = JOURNAL + '/Kvitteringer'
CONTROL = 'libfile_32921d314adc8191924e7cb5c3a79c30'
MARKER = 'libfile_91c608b44aa08191bbbe4441d5e1cae9'
DONE_ID = '6b13aaccb73c8191b673e7c1c5aca2a0'
SCORES = ['Drikkeglæde','Helhed','Balance','Stilmatch','Genkøb','Anbefaling']
SYSTEM_FIELDS = {'Smagning_ID','Vin','Årgang','Gns_score','Registreringsdato'}
STAMP = ZoneInfo('Europe/Copenhagen')

def check(condition, message):
    if not condition:
        raise ValueError(message)

def payload(value):
    return (json.dumps(value,ensure_ascii=False,indent=2)+'\n').encode()

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def blob(raw):
    return hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()

def meta(path):
    return {'file_id':os.getxattr(path,'user.library-file-id').decode(),
            'version':int(os.getxattr(path,'user.library-file-version')), 'blob':blob(path.read_bytes())}

def table(raw):
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig'),newline=''),strict=True)
    return reader.fieldnames,list(reader)

def encode(fields,rows,original):
    buf=io.StringIO(newline='')
    w=csv.DictWriter(buf,fields,lineterminator='\r\n' if b'\r\n' in original else '\n')
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode('utf-8-sig' if original.startswith(b'\xef\xbb\xbf') else 'utf-8')

def journal_year(value):
    if value is None:
        return ''
    check(type(value) in (int, float, str), 'Invalid vintage')
    return vintage(str(value))

def project(data, order, day, *, environment='production'):
    kind=order['type']; wine=order['wine']; key=(wine['name'],journal_year(wine['vintage']))
    check(set(wine)=={'name','vintage'} and key[0].strip(),'Wine identity')
    check(set(order)<=set('schema_version registration_id environment approved approved_at type wine stock tasting'.split()),'Unknown journal field')
    check(type(order['schema_version']) is int and order['schema_version']==1 and order['environment']==environment and order['approved'] is True,'Invalid production approval')
    check(re.fullmatch(r'[A-Za-z0-9_-]{1,80}',order['registration_id']) and datetime.fromisoformat(order['approved_at']).utcoffset() is not None,'Invalid ID/time')
    check(kind in ('purchase','stock_correction','tasting','tasting_and_stock') and ('stock' in order)==(kind!='tasting') and ('tasting' in order)==kind.startswith('tasting'),'Operation/payload mismatch')
    result={'wine':wine}
    if 'stock' in order:
        s=order['stock']; before,delta,after=(s[k] for k in ('before','delta','after'))
        check(set(s)<={'before','delta','after','new_row'} and all(type(x) is int for x in (before,delta,after)) and before+delta==after and min(before,after)>=0 and delta!=0,'Invalid quantities')
        check((kind!='purchase' or delta>0) and (kind!='tasting_and_stock' or delta==-1),'Invalid stock movement')
        fields,rows=table(data['Lager'])
        match=[r for r in rows if (r['Vin'],vintage(r['Årgang']))==key]
        check(len(match)<=1 and int(match[0]['Antal'] if match else 0)==before,'Stock starting quantity conflicts')
        if match:
            check('new_row' not in s,'Duplicate stock row')
            if after: match[0]['Antal']=str(after)
            else: rows.remove(match[0])
        else:
            check(isinstance(s['new_row'],dict),'Expected new stock row object')
            row=s['new_row'].copy()
            if 'index' in row and 'index' not in fields:
                index=row.pop('index')
                check(type(index) is int and index>=0,'Invalid export index')
            row['Årgang']=journal_year(row['Årgang'])
            check(set(row)==set(fields) and (row['Vin'],vintage(str(row['Årgang'])))==key and str(row['Antal'])==str(after) and after>0,'Invalid new stock row')
            rows.append(row)
        data['Lager']=encode(fields,rows,data['Lager'])
        result.update(before=before,after=after)
    if 'tasting' in order:
        fields,rows=table(data['Smagninger'])
        t=order['tasting']
        check(set(t)<=set(fields)-SYSTEM_FIELDS and set(SCORES+['Type','Spor','Stilakse','Fylde','Sødme','Situation','Note'])<=set(t),'Missing/unknown tasting fields')
        for k in SCORES+['Stilakse','Fylde','Sødme']:
            v=Decimal(str(t[k]))
            check(v.is_finite() and (0 if k=='Stilakse' else 1)<=v<=10 and v*2==int(v*2),'Invalid '+k)
        number=max((int(r['Smagning_ID']) for r in rows),default=0)+1
        mean=sum(Decimal(str(t[k])) for k in SCORES)/6
        row=dict(t,Smagning_ID=number,Vin=key[0],Årgang=key[1],Registreringsdato=day,Gns_score=str(mean.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)))
        rows.append(row)
        data['Smagninger']=encode(fields,rows,data['Smagninger'])
        result['tasting_id']=number
    return result

def select_orders(before, documents, day, verify):
    """Project each order atomically. Only independent changes may pass a conflict."""
    data=before.copy()
    deferred={}
    blocked_names=set()
    queue=[]
    for filename,raw in documents.items():
        name=None
        try:
            order=json.loads(raw)
            name=order['wine']['name'].strip().casefold()
            check(name,'Missing wine name')
            stamp=datetime.fromisoformat(order['approved_at'])
            check(stamp.utcoffset() is not None,'Missing timezone')
            queue.append((stamp,filename,order))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            deferred[filename]=str(exc)
            blocked_names.add(name or None)
    accepted=[]
    for stamp,filename,order in sorted(queue):
        name=order['wine']['name'].strip().casefold()
        if None in blocked_names or name in blocked_names:
            deferred[filename]='Unresolved predecessor'
            continue
        candidate=data.copy()
        try:
            check(filename==order['registration_id']+'.json','ID differs from filename')
            result=project(candidate,order,day)
            verify(candidate)
        except (ValueError, KeyError, TypeError, AttributeError, InvalidOperation) as exc:
            deferred[filename]=str(exc)
            blocked_names.add(name)
            continue
        data=candidate
        accepted.append((stamp,filename,order,result))
    return data,accepted,deferred

class MissingSource(ValueError):
    """The requested file was absent from a complete listing, not a transfer error."""


class ReceiptPending(ValueError):
    """Receipt creation may have happened. Never create it again automatically."""


RECEIPT_DELAYS = (0, 2, 5, 10, 20)


def verify_receipt(lib, name, raw, expected_id=None, delays=RECEIPT_DELAYS):
    """Wait only for visibility; do not retry failed/warned transfers or conflicts."""
    for delay in delays:
        if delay:
            time.sleep(delay)
        item = lib.index(DONE).get(name)
        if item is None:
            continue
        ident = item['library_file_id']
        check(expected_id is None or ident == expected_id, 'Receipt identity conflict')
        check(item['version_id'] in (None, 0, '0'), 'Receipt version conflict')
        try:
            fresh = lib.read(DONE, [ident])[ident]
        except MissingSource:
            # Complete listing omitted the file again; no transfer was attempted.
            continue
        check(meta(fresh)['file_id'] == ident and meta(fresh)['version'] == 0,
              'Receipt identity/version conflict')
        check(fresh.read_bytes() == raw, 'Final receipt conflict')
        return fresh
    raise ReceiptPending('Receipt readback pending: '+name)


def finish_receipt(lib, name, raw, attempts, save, fence):
    """Record intent durably before any create; resume by readback only."""
    if name in attempts:
        check(attempts[name] == sha(raw), 'Pending receipt payload changed')
        return verify_receipt(lib, name, raw)
    # A receipt can become visible between the initial listing and this point.
    if name in lib.index(DONE):
        return verify_receipt(lib, name, raw)
    fence()
    attempts[name] = sha(raw)
    save()
    fence()
    return lib.write(DONE, name, raw)


class Library:
    def __init__(self,helpers,work):
        self.helpers,self.work=helpers,work
        sys.path.insert(0,str(helpers))
        from library_hosted_apps import HostedAppsClient
        self.client=HostedAppsClient()

    def pages(self,folder):
        args={'library_path':folder,'recursive':False,'limit':200}
        while True:
            p=self.client.call_tool('connector_openai_library','list',args)['structuredContent']
            check(not p.get('warnings'),'Incomplete listing')
            yield p
            if not p.get('next_cursor'):break
            args['cursor']=p['next_cursor']

    def index(self,folder):
        result={}
        for p in self.pages(folder):
            for x in p['items']:
                name=x['name']
                check(x['kind']=='file' and re.fullmatch(r'[A-Za-z0-9_-]{1,80}\.json',name) and name not in result,'Invalid or duplicate journal filename')
                result[name]=x
        return result

    def helper(self,name,req):
        r=subprocess.run([sys.executable,str(self.helpers/name)],cwd=self.work,input=json.dumps(req),text=True,capture_output=True)
        check(r.returncode==0,r.stderr[-1200:] or 'Library transfer failed')
        return json.loads(r.stdout.strip().splitlines()[-1])

    def read(self,folder,ids):
        files={}
        for page in self.pages(folder):
            wanted=[(i,x) for i,x in enumerate(page['items']) if x.get('library_file_id') in ids]
            for n in range(0,len(wanted),20):
                chunk=wanted[n:n+20]; d=Path(tempfile.mkdtemp(dir=self.work))
                req=dict(result=page,selection=''.join(f'{i:03d}' for i,x in chunk),destination=d.name)
                self.helper('library_download.py',req)
                for _,x in chunk:
                    f=d/x['path'].lstrip('/'); ident=meta(f)['file_id']
                    check(ident==x['library_file_id'] and ident not in files,'Unexpected Library identity')
                    files[ident]=f
        if set(files)!=set(ids):
            raise MissingSource('Missing source')
        return files

    def write(self,folder,name,raw,old=None):
        f=Path(tempfile.mkdtemp(dir=self.work))/name;f.write_bytes(raw)
        req={'local_path':str(f)}
        if old is None:
            check(folder==DONE,'Only receipts may be created')
            req.update(purpose='create_library_file',directory_id=DONE_ID)
        else:
            m=meta(old);req.update(purpose='replace_library_file',library_file_id=m['file_id'],expected_current_version=m['version'])
        res=self.helper('library_upload.py',{'uploads':[req]})['results'][0]
        check(res['status']=='succeeded',str(res.get('message',res['status'])))
        i=res['library_file_id']
        check(old is None or i==req['library_file_id'],'Changed identity')
        if old is None:
            return verify_receipt(self, name, raw, expected_id=i)
        fresh=self.read(folder,[i])[i];check(fresh.read_bytes()==raw,'Readback mismatch')
        return fresh

def run(lib,mode,owner,sync):
    inbox,done=lib.index(INBOX),lib.index(DONE)
    check(set(done)<=set(inbox),'Missing previously processed journal')
    for n in done:
        check(inbox[n]['version_id'] in (None,0,'0') and done[n]['version_id'] in (None,0,'0') and inbox[n]['created_at']<=done[n]['created_at'],'Immutable journal/receipt changed')
    control=lib.read(JOURNAL,[CONTROL])[CONTROL];state=json.loads(control.read_bytes());batch=state['batch']
    pending=sorted(set(inbox)-set(done))
    if not pending and not batch:return {'state':'idle'}
    check(state['owner'] in (None,owner) or state['expires']<time.time(),'Concurrent worker active')
    def save():
        nonlocal control
        control=lib.write(JOURNAL,'behandling.json',payload(state),control)
    def fence():
        check(state['expires']>time.time()+30 and meta(lib.read(JOURNAL,[CONTROL])[CONTROL])==meta(control),'Worker lease expired or superseded')
    state.update(owner=owner,expires=int(time.time())+3600);save()
    try:
        head=git(ROOT,'rev-parse','HEAD').decode().strip()
        new=batch is None
        if new:
            check(mode=='prepare','Missing batch')
            batch=dict(base=head,day=datetime.now(STAMP).date().isoformat(),orders={n:{'id':inbox[n]['library_file_id']} for n in pending})
        inputs=lib.read(INBOX,[e['id'] for e in batch['orders'].values()])
        before={n:git(ROOT,'show',batch['base']+':'+stock_path(n)) for n in FILES}
        stage=lib.work/'check';(stage/'data').mkdir(parents=True)
        shutil.copyfile(ROOT/'sweetspot.json',stage/'sweetspot.json')
        def verify(data):
            for key,raw in data.items():
                (stage/stock_path(key)).write_bytes(raw)
            errors,warnings=validate(stage)
            check(not errors and not(set(warnings)-set(HISTORICAL_EXCEPTIONS)),str(errors+warnings))
        verify(before)
        documents={}
        for n,e in batch['orders'].items():
            f=inputs[e['id']];raw=f.read_bytes()
            check(inbox[n]['library_file_id']==e['id'] and meta(f)['version']==0 and e.get('hash',sha(raw))==sha(raw),'Input order changed')
            e['hash']=sha(raw)
            documents[n]=raw
        after,ordered,deferred=select_orders(before,documents,batch['day'],verify)
        if not new:
            check(not deferred,'Saved batch no longer validates')
        if not ordered:
            state.update(owner=None,expires=0)
            save()
            return {'state':'blocked','deferred':deferred}
        for _,n,_,result in ordered:
            batch['orders'][n]['result']=result
        if new:
            batch['orders']={n:batch['orders'][n] for _,n,_,_ in ordered}
            batch['deferred']=deferred
        snapshot=json.loads(git(ROOT,'show',batch['base']+':scripts/pqa_snapshot.json'))
        files=lib.read(HOME_DIR,[*FILES.values(),MARKER]);marker=files[MARKER]
        if new:
            check(all(meta(files[i])==snapshot[n] and files[i].read_bytes()==before[n] for n,i in FILES.items()),'Unreconciled baseline')
            check(json.loads(marker.read_bytes())['sources']=={n:snapshot[n] for n in FILES},'Previous marker pending')
            batch['marker_before']=sha(marker.read_bytes());batch['outputs']={n:blob(b) for n,b in after.items()}
            state['batch']=batch;save()
        check(batch['outputs']=={n:blob(b) for n,b in after.items()},'Saved plan mismatch')
        ids=[o['registration_id'] for _,_,o,_ in ordered]
        touched={'Lager' for _,_,o,_ in ordered if 'stock' in o} | {'Smagninger' for _,_,o,_ in ordered if 'tasting' in o}
        sources={n:dict(file_id=i,version=snapshot[n]['version']+int(n in touched),blob=blob(after[n])) for n,i in FILES.items()}
        final=dict(state='verified',registrations=ids,sources=sources)
        for n,i in FILES.items():
            raw=files[i].read_bytes()
            check((raw==before[n] and meta(files[i])==snapshot[n]) or (raw==after[n] and meta(files[i])==sources[n]),'CSV conflict: '+n)
        check(json.loads(marker.read_bytes())==final or sha(marker.read_bytes())==batch['marker_before'],'Marker conflict')
        if mode=='prepare':
            if head!=batch['base']:
                check(json.loads(marker.read_bytes())==final and all(git(ROOT,'show',head+':'+stock_path(n))==after[n] for n in FILES),'Main advanced')
            for n in ('Smagninger','Lager'):
                i=FILES[n]
                if meta(files[i])!=sources[n]:
                    fence();files[i]=lib.write(HOME_DIR,files[i].name,after[n],files[i])
            if json.loads(marker.read_bytes())!=final:
                fence();lib.write(HOME_DIR,marker.name,payload(final),marker)
            return {'state':'prepared','ids':ids}
        published=sync['sha'];git(ROOT,'fetch','-q','origin','refs/heads/main')
        check(sync['state'] in ('verified','idle') and json.loads(marker.read_bytes())==final and git(ROOT,'rev-parse','FETCH_HEAD').decode().strip()==published,'Unverified publication')
        snap=json.loads(git(ROOT,'show',published+':scripts/pqa_snapshot.json'))
        check(all(snap[n]==sources[n] and git(ROOT,'show',published+':'+stock_path(n))==files[i].read_bytes()==after[n] for n,i in FILES.items()),'Published data mismatch')
        published=publication_commit(ROOT,batch['base'],published)
        pr,run_id=green_run(published,batch['base'])
        for _,n,o,_ in ordered:
            e=batch['orders'][n]
            receipt=dict(status='synkroniseret',registration_id=o['registration_id'],approved_at=o['approved_at'],source_sha256=e['hash'],source_id=e['id'],result=e['result'],sources=sources,commit=published,data_pr=pr,pqa_run=run_id)
            if n in done:
                i=done[n]['library_file_id'];check(json.loads(lib.read(DONE,[i])[i].read_bytes())==receipt,'Final receipt conflict')
            else:
                finish_receipt(lib,n,payload(receipt),batch.setdefault('receipt_attempts',{}),save,fence)
        state['batch']=None
        return {'state':'verified','registrations':ids,'sha':published,'pr':pr,'pqa_run':run_id,'deferred':batch.get('deferred',{})}
    finally:
        if mode=='finish' or sys.exc_info()[0] is not None:
            state.update(owner=None,expires=0);save()

def publication_commit(root, base, head):
    # A later code release can precede a receipt retry. Bind the receipt to
    # the original data commit and reject any intervening data changes.
    chain = git(root, 'rev-list', '--first-parent', '--reverse', base+'..'+head).decode().splitlines()
    check(chain and git(root, 'show', '-s', '--format=%P', chain[0]).decode().strip() == base,
          'Unexpected publication ancestry')
    paths = [stock_path(k) for k in FILES] + ['scripts/pqa_snapshot.json']
    check(not git(root, 'rev-list', chain[0]+'..'+head, '--', *paths), 'Later data changes')
    return chain[0]

if __name__=='__main__':
    mode,helpers,owner,*result=sys.argv[1:];check(mode in ('prepare','finish'),'Unknown mode')
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(run(Library(Path(helpers).resolve(),Path(work)),mode,owner,json.loads(result[0]) if result else {})))
