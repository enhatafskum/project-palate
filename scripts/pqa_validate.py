import csv,json,sys
from pqa_sources import vintage
from pathlib import Path
from decimal import Decimal, InvalidOperation
# Approved historical exceptions; exact record, field and value only.
HISTORICAL_EXCEPTIONS = ["1: missing Fylde","1: missing Sødme","2: missing Fylde","2: missing Sødme","3: missing Sødme","4: missing Fylde","4: missing Sødme","7: missing Sødme","8: missing Sødme","22: non-half-point Drikkeglæde=8.8; review historical scale","22: non-half-point Helhed=8.8; review historical scale","22: non-half-point Balance=8.8; review historical scale","22: non-half-point Stilmatch=8.8; review historical scale","26: missing Anbefaling"]
HISTORICAL_WINES = {1: ('Charles Roux Blanc de Blancs Demi-Sec', ''),
 2: ("Araldica Brachetto d'Acqui Dolce", ''),
 3: ('Tagaro Fortello Syrah Appassimento', ''),
 4: ('Maori Moana Sauvignon Blanc', '2025'),
 7: ('Vidal-Fleury Ventoux Rouge', '2024'),
 8: ('Jean Gagnerot Bourgogne Chardonnay', '2024'),
 22: ('Beyra Reserva', '2019'),
 26: ('Cantine Paradiso 1954 Primitivo', '2023')}

def tasting_label(row):
    year = vintage(row.get('Årgang', ''))
    return row['Vin'] + ' ' + (year or '(årgang ikke registreret)')


def is_known(message, records):
    if message not in HISTORICAL_EXCEPTIONS:
        return False
    number = int(message.split(':')[0])
    row = records[number]
    return (row['Vin'], vintage(row.get('Årgang', ''))) == HISTORICAL_WINES[number]


def validate(root):
    errors=[]; warnings=[]
    def rows(path,required):
        with (root/path).open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f,strict=True)
            if not set(required)<=set(reader.fieldnames or []): raise ValueError(f'{path}: missing columns')
            for r in reader:
                if None in r or None in r.values(): raise ValueError(f'{path}: malformed row')
                yield r
    scores=['Drikkeglæde','Helhed','Balance','Stilmatch','Genkøb','Anbefaling']
    seen=set()
    tasting_records={}
    for r in rows('data/smagninger.csv',['Smagning_ID','Vin','Type','Spor','Stilakse','Gns_score','Fylde','Sødme']+scores):
        i=int(r['Smagning_ID'])
        if i<=0 or i in seen: errors.append(f'Invalid or duplicate tasting ID {i}')
        seen.add(i)
        tasting_records[i]=r
        if not r['Vin'].strip() or not r['Spor'].strip(): errors.append(f'{i}: missing wine or track')
        tracks={'Rød':{'Finesse & saftighed','Dybde & balance','Balanceret kraft'},'Hvid':{'Tekstur & mineralitet','Friskhed & mineralitet','Fylde & fad','Frugt & rundhed'}}
        if r['Type'] in tracks and r['Spor'] not in tracks[r['Type']]: errors.append(f'{i}: invalid track')
        vals=[]
        for k in scores+['Fylde','Sødme','Stilakse']:
            if not r[k].strip():
                warnings.append(f'{i}: missing {k}'); continue
            try: v=Decimal(r[k])
            except InvalidOperation:
                errors.append(f'{i}: invalid {k}={r[k]!r}'); continue
            if not v.is_finite() or not (0 if k=='Stilakse' else 1)<=v<=10: errors.append(f'{i}: invalid {k}')
            if v.is_finite() and v*2%1: warnings.append(f'{i}: non-half-point {k}={v}; review historical scale')
            if k in scores and v.is_finite(): vals.append(v)
        if len(vals)==6:
            try:
                avg=Decimal(r['Gns_score'])
                if not avg.is_finite() or abs(avg-sum(vals)/6)>Decimal('0.005'): errors.append(f'{i}: incorrect Gns_score={r["Gns_score"]!r}; expected {sum(vals)/6:.2f}')
            except InvalidOperation: errors.append(f'{i}: missing or invalid Gns_score={r["Gns_score"]!r}; expected {sum(vals)/6:.2f}')
    for i in seen:
        if i > 1 and i-1 not in seen:
            errors.append(f'Missing tasting ID before {i}')
    warnings = [('Different wine: '+w if w in HISTORICAL_EXCEPTIONS and not is_known(w,tasting_records) else w) for w in warnings]
    seen=set()
    for r in rows('data/lager.csv',['Vin','Årgang','Antal']):
        key=(r['Vin'].strip().casefold(),vintage(r['Årgang']))
        if not key[0] or key in seen: errors.append(f'Duplicate or empty stock wine {key}')
        seen.add(key)
        if int(r['Antal'])<0: errors.append(f'Negative stock {key}')
    d=json.loads((root/'sweetspot.json').read_text(encoding='utf-8'))
    for k in ['red','white']:
        a=d[k]
        if len(a)>20 or [x['rank'] for x in a]!=list(range(1,len(a)+1)): errors.append(f'{k}: invalid ranks')
        names=[x['name'].strip().casefold() for x in a]
        if not all(names) or len(set(names))!=len(names): errors.append(f'{k}: duplicate or empty candidate')
    if 'rebuy' in d:
        a=d['rebuy']
        if [x['rank'] for x in a]!=list(range(1,len(a)+1)): errors.append('rebuy: invalid ranks')
        names=[x['name'].strip().casefold() for x in a]
        if not all(names) or len(set(names))!=len(names): errors.append('rebuy: duplicate or empty wine')
        for x in a:
            for k in ['desire','overall']:
                try:
                    raw=str(x[k])
                    special={'desire':'9 ved optimal temperatur (~15 °C), ellers 7','overall':'9 ved optimal temperatur'}
                    field={'desire':'Genkøb','overall':'Helhed'}[k]
                    if x['name']=='Rudi Rüttger Neuleininger Sonnenberg Spätburgunder Réserve 2022':
                        a23=tasting_records.get(23,{})
                        a24=tasting_records.get(24,{})
                        if (raw != special[k] or not all(a and tasting_label(a)==x['name'] and a['Type']==x['type'] for a in (a23,a24))
                            or a23.get('Temperatur')!='ca. 18 °C' or a24.get('Temperatur')!='ca. 15 °C'
                            or Decimal(a24[field])!=9 or (k=='desire' and Decimal(a23[field])!=7)):
                            errors.append(f'rebuy: conditional score not supported by tastings 23/24: {k}')
                        continue
                    v=Decimal(raw.replace(',','.'))
                    if not v.is_finite() or not 1<=v<=10:
                        errors.append(f'rebuy: invalid {k} for {x["name"]}')
                    elif not any(tasting_label(r)==x['name'] and r['Type']==x.get('type')
                                 and r[field] and Decimal(r[field])==v for r in tasting_records.values()):
                        errors.append(f'rebuy: {k} differs from tasting for {x["name"]}')
                except (InvalidOperation,KeyError): errors.append(f'rebuy: missing or invalid {k} for {x["name"]}')
    else: warnings.append('rebuy: missing list')
    return errors,warnings
if __name__=='__main__':
    try:
        e,w=validate(Path(sys.argv[1] if len(sys.argv)>1 else '.'))
        for x in w: print('KNOWN HISTORICAL EXCEPTION:' if x in HISTORICAL_EXCEPTIONS else 'WARNING:',x)
        for x in e: print('ERROR:',x)
        unknown=[x for x in w if x not in HISTORICAL_EXCEPTIONS]
        print(f'{len(e)} errors, {len(unknown)} new warnings, {len(w)-len(unknown)} historical exceptions')
        sys.exit(bool(e or unknown))
    except Exception as exc:
        print('ERROR:',exc); sys.exit(1)
