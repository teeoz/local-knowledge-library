"""Personal video ranges stored apart from source records and notes."""
import json,math,uuid
import core

def record(ident):
    r=core.get_content(ident)
    if r.get('content_type')!='video':raise ValueError('只支持收藏已保存的视频片段')
    return r

def path(cid):
    if not cid.startswith('v_') or not cid[2:].isalnum():raise ValueError('内容 ID 无效')
    return core.DATA/'clips'/(cid+'.json')

def read(cid):
    file=path(cid)
    return json.loads(file.read_text(encoding='utf-8')) if file.is_file() else []

def list_for(ident,offset=0,limit=20):
    r=record(ident);items=read(r['id']);offset=max(0,int(offset));limit=max(1,min(50,int(limit)))
    return {'content_id':r['id'],'total':len(items),'items':items[offset:offset+limit]}

def save(ident,start,end,label='',note=''):
    r=record(ident);start,end=float(start),float(end);duration=float(r.get('duration_seconds') or 0)
    if not all(math.isfinite(x) for x in (start,end,duration)) or not 0<=start<end<=duration:
        raise ValueError('片段时间应在原视频范围内，且结束时间晚于开始时间')
    if not isinstance(label,str) or not isinstance(note,str) or len(label)>120 or len(note)>4000:
        raise ValueError('片段标题最多 120 字，笔记最多 4000 字')
    value={'id':'clip_'+uuid.uuid4().hex[:20],'start':start,'end':end,
        'label':label.strip() or '收藏片段','note':note.strip(),'saved_at':core.now()}
    with core.LOCK,core.file_lock('edit'):
        items=read(r['id'])
        if len(items)>=500:raise ValueError('单条视频最多收藏 500 个片段')
        duplicate=next((x for x in items if all(x.get(k)==value[k] for k in ('start','end','label','note'))),None)
        if duplicate:return {'ok':True,'duplicate':True,'content_id':r['id'],'clip':duplicate}
        items.append(value);core.atomic_json(path(r['id']),items)
    return {'ok':True,'content_id':r['id'],'clip':value}
