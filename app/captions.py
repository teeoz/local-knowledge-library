"""Capture one platform caption track; failure never blocks the media download."""
import hashlib,html,json,math,re
from pathlib import Path

LIMIT=4*1024*1024
EXTENSIONS=('json3','vtt','srt','json')

def select(info):
    language=str(info.get('language') or '').lower().replace('_','-')
    family=language.split('-')[0]
    candidates=[]
    for kind,field in [('manual','subtitles'),('automatic','automatic_captions')]:
        for lang,entries in (info.get(field) or {}).items():
            normalized=lang.lower().replace('_','-')
            # Avoid translated tracks when the original language is known.
            if family and normalized.split('-')[0]!=family:continue
            if 'orig' not in normalized and info.get('language') and all(e.get('name','').endswith('(translated)') for e in entries):continue
            for entry in entries:
                ext=entry.get('ext')
                if ext not in EXTENSIONS or not entry.get('url'):continue
                pref=0 if normalized==language else 1 if normalized.startswith('zh') else 2 if normalized.startswith('en') else 3
                candidates.append(((kind!='manual',pref,'orig' not in normalized,EXTENSIONS.index(ext),lang),kind,lang,entry))
    if not candidates:return None
    _,kind,lang,entry=min(candidates,key=lambda x:x[0])
    return kind,lang,entry

def timestamp(value):
    parts=value.replace(',','.').split(':');total=0
    for part in parts:total=total*60+float(part)
    return total

def segments(raw,ext):
    text=raw.decode('utf-8-sig');rows=[]
    if ext in ('json3','json'):
        value=json.loads(text)
        if 'events' in value:
            for event in value['events']:
                rows.append({'start':float(event.get('tStartMs',0))/1000,
                    'end':(float(event.get('tStartMs',0))+float(event.get('dDurationMs',0)))/1000,
                    'text':''.join(s.get('utf8','') for s in event.get('segs',[]))})
        else:
            rows=[{'start':b['from'],'end':b['to'],'text':b['content']} for b in value.get('body',[])]
    else:
        for block in re.split(r'\n\s*\n',text.replace('\r','')):
            lines=block.splitlines()
            for index,line in enumerate(lines):
                match=re.match(r'\s*([\d:.,]+)\s*-->\s*([\d:.,]+)',line)
                if match:
                    rows.append({'start':timestamp(match[1]),'end':timestamp(match[2]),'text':'\n'.join(lines[index+1:])});break
    return validate(rows)

def validate(rows):
    if not isinstance(rows,list) or len(rows)>20000:raise ValueError('字幕条数无效')
    cleaned=[]
    for row in rows:
        start,end=float(row['start']),float(row['end'])
        if not math.isfinite(start) or not math.isfinite(end) or start<0 or end<=start:continue
        text=html.unescape(re.sub(r'<[^>]*>','',str(row.get('text',''))))
        text=re.sub(r'\s+',' ',text).strip()
        if not text:continue
        cleaned.append({'start':start,'end':end,'text':text})
    cleaned.sort(key=lambda r:r['start']);result=[]
    for row in cleaned:
        prior=result[-1] if result else None
        if prior and row['start']<prior['end']:
            if row['text']==prior['text']:
                prior['end']=max(prior['end'],row['end']);continue
            if row['text'].startswith(prior['text']):
                prior.update(end=max(prior['end'],row['end']),text=row['text']);continue
        result.append(row)
    if not result or sum(len(r['text']) for r in result)>2*1024*1024:raise ValueError('字幕为空或过大')
    return result

def capture(info,folder):
    kind,language='unknown','unknown'
    try:
        chosen=select(info)
        if not chosen:return {'status':'unavailable'}
        kind,language,entry=chosen
        from safe_net import fetch
        raw,_,_=fetch(entry['url'],limit=LIMIT,referer=info.get('webpage_url'))
        value={'schema':'local-kb-captions/1','language':language,'kind':kind,
            'sha256':hashlib.sha256(raw).hexdigest(),'segments':segments(raw,entry['ext'])}
        target=Path(folder)/'platform-captions.json'
        target.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
        # Persist text, provenance and a digest, never the temporary signed URL.
        return {'status':'captured','language':language,'kind':kind,'sha256':value['sha256']}
    except Exception:
        return {'status':'failed','language':language,'kind':kind,'note':'平台字幕未取得，使用本地语音识别备用'}

def load(folder,duration=None):
    try:
        value=json.loads((Path(folder)/'platform-captions.json').read_text(encoding='utf-8'))
        if value.get('schema')!='local-kb-captions/1' or value.get('kind') not in ('manual','automatic'):return None
        rows=validate(value['segments'])
        if duration and any(s['end']>float(duration)+3 for s in rows):return None
        value['segments']=rows
        value['fingerprint']=hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        return value
    except (OSError,ValueError,KeyError,TypeError):return None
