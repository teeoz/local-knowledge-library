"""Restartable, incremental imports. No browser cookies, WeChat client or cloud ASR."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
import core

WORKER_LOCK=threading.Lock()
THREAD=None
CONFIG=core.ROOT/'config.json'
from platforms import SUPPORTED, MEDIA, detect, strategy, identity



def default_config():
    snapshots=Path.home()/'.cache/huggingface/hub/models--Systran--faster-whisper-small/snapshots'
    models=list(snapshots.iterdir()) if snapshots.exists() else []
    bundled=core.APP_ROOT/'adapters/wechat/scripts/download.py'
    installed=Path.home()/'.tcodex/skills/wechat-channels-download/scripts/download.py'
    return {'ffmpeg':find_fftool('ffmpeg'),
            'ffprobe':find_fftool('ffprobe'),
            'asr_python':sys.executable,'asr_model':str(models[0]) if models else '',
            'downloader_skill':str(bundled if bundled.is_file() else installed),
            'network_python':sys.executable,
            'ocr_binary':str(core.APP_ROOT/'app/ocr'),
            'processing_version':1,'ocr_interval_seconds':2,'max_ocr_frames':180,
            'offline_asr':True,'cloud_asr':False,'dense_ocr_max_seconds':45,'dense_ocr_interval_seconds':1}


def find_fftool(name):
    candidates=[shutil.which(name),str(core.APP_ROOT/'runtime/bin'/name),
        '/opt/homebrew/bin/'+name,
        '/Applications/ChatCut.app/Contents/Frameworks/Electron Framework.framework/Helpers/'+name,
        '/Applications/ChatCut.app/Contents/Resources/app.asar.unpacked/node_modules/ffmpeg-ffprobe-static/'+name]
    return next((p for p in candidates if p and Path(p).is_file()),name)



def config():
    if not CONFIG.exists():core.atomic_json(CONFIG,default_config())
    cfg=json.loads(CONFIG.read_text())
    # Managed helpers follow the active release; external tools/models stay put.
    if os.environ.get('LOCAL_KB_INSTALL_ROOT'):
        bases=[core.ROOT,Path(os.environ['LOCAL_KB_INSTALL_ROOT']).resolve()]
        bases+=list((bases[1]/'.updates/releases').glob('*'))
        def managed(value,parts):
            if not value:return False
            path=Path(value).absolute()
            return any(path==base.joinpath(*suffix).absolute() for base in bases for suffix in parts)
        runtimes=[('runtime','bin','python'),('runtime','Scripts','python.exe')]
        for name in ('network_python','asr_python'):
            if managed(cfg.get(name),runtimes):cfg[name]=sys.executable
        if managed(cfg.get('downloader_skill'),[('adapters','wechat','scripts','download.py')]):
            cfg['downloader_skill']=str(core.APP_ROOT/'adapters/wechat/scripts/download.py')
    for name in ('ffmpeg','ffprobe'):
        if not Path(cfg.get(name,'')).is_file():cfg[name]=find_fftool(name)
    return cfg



def enqueue(inputs):
    results=[]
    with core.LOCK,core.connection() as c:
        for raw in inputs:
            try:
                platform,norm=detect(raw)
                origin=c.execute('SELECT content_id FROM origins WHERE url=?',(norm,)).fetchone()
                if not origin and platform in ('xiaohongshu','twitter'):
                    origin=next((x for x in c.execute('SELECT url,content_id FROM origins') if identity(x['url'])==identity(norm)),None)
                if origin:
                    results.append({'input':raw,'status':'duplicate','content_id':origin['content_id']});continue
                old=c.execute('SELECT * FROM jobs WHERE normalized=?',(norm,)).fetchone()
                if not old and platform in ('xiaohongshu','twitter'):
                    old=next((x for x in c.execute('SELECT * FROM jobs WHERE platform=?',(platform,)) if identity(x['normalized'])==identity(norm)),None)
                if old:
                    if old['status'] in ('failed','partial','interrupted') and old['normalized']!=norm:
                        c.execute("UPDATE jobs SET input=?,normalized=?,status='queued',error=NULL,updated=? WHERE id=?",(raw,norm,core.now(),old['id']))
                        results.append({'input':raw,'status':'queued','job_id':old['id']});continue
                    results.append({'input':raw,'status':old['status'],'job_id':old['id'],'content_id':old['content_id']});continue
                jid='j_'+uuid.uuid4().hex[:20]
                c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
                          (jid,raw,norm,platform,'queued','waiting',None,None,core.now(),core.now()))
                results.append({'input':raw,'status':'queued','job_id':jid})
            except (ValueError,OSError) as e:results.append({'input':raw,'status':'rejected','error':str(e)})
    return results


def jobs():
    with core.connection() as c:
        rows=[dict(x) for x in c.execute('SELECT * FROM jobs ORDER BY created DESC LIMIT 200')]
    for row in rows:
        p=core.ROOT/'media'/row['id']/'metadata.json'
        if p.is_file():
            try:
                meta=json.loads(p.read_text())
                row['captured_metadata']={k:meta.get(k) for k in ['original_author','original_title','original_description','original_summary','author_profile_url','public_metadata_status']}
            except (ValueError,OSError):pass
    return rows


def update(jid,**fields):
    with core.LOCK,core.connection() as c:
        fields['updated']=core.now()
        c.execute('UPDATE jobs SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',list(fields.values())+[jid])


def retry(jid):
    with core.LOCK,core.connection() as c:
        row=c.execute('SELECT status FROM jobs WHERE id=?',(jid,)).fetchone()
        if not row:raise KeyError('任务不存在')
        if row['status'] not in ('failed','interrupted','partial'):raise ValueError('此任务无需重试')
        c.execute("UPDATE jobs SET status='queued',error=NULL,updated=? WHERE id=?",(core.now(),jid))
    return {'ok':True}


def run_json(command,timeout=1200):
    proc=subprocess.run(command,capture_output=True,text=True,timeout=timeout)
    if proc.returncode:
        try:error=json.loads(proc.stdout).get('error','')
        except ValueError:error=''
        if error:raise RuntimeError(error[:600])
        raise RuntimeError('TOOL_FAILED：子程序未完成（退出码 '+str(proc.returncode)+'）')
    try:return json.loads(proc.stdout)
    except ValueError:raise RuntimeError('子程序未返回有效结果') from None


def probe(path,cfg):
    result=run_json([cfg['ffprobe'],'-v','error','-show_format','-show_streams','-of','json',str(path)],120)
    video=next((s for s in result.get('streams',[]) if s.get('codec_type')=='video'),{})
    subprocess.run([cfg['ffmpeg'],'-nostdin','-v','error','-xerror','-i',str(path),'-f','null','-'],
                   capture_output=True,check=True,timeout=3600)
    return {'duration_seconds':float(result.get('format',{}).get('duration') or 0),
            'width':video.get('width'),'height':video.get('height'),
            'has_audio':any(s.get('codec_type')=='audio' for s in result.get('streams',[])),
            'has_video':bool(video),'verification':'full-decode'}


def cache_author_avatar(record,folder):
    url=record.get('author_avatar_source_url') or ''
    parsed=urllib.parse.urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname not in {'wx.qlogo.cn','wx.qpic.cn','i0.hdslb.com','i1.hdslb.com','i2.hdslb.com'}:return record
    target=folder/'author-avatar.jpg'
    try:
        if not target.exists():
            request=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'})
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request,timeout=10) as response:
                if not response.headers.get('Content-Type','').startswith('image/'):return record
                image=response.read(2*1024*1024+1)
            if len(image)>2*1024*1024 or not image.startswith((b'\xff\xd8',b'\x89PNG',b'RIFF')):return record
            target.write_bytes(image)
        record['author_avatar_file']=str(target.resolve())
    except Exception:pass
    return record


def wx_meta(url,folder,refresh=False):
    saved=folder/'metadata.json'
    if saved.exists() and not refresh:return cache_author_avatar(json.loads(saved.read_text()),folder)
    ident=url.rsplit('/',1)[-1]
    body=json.dumps({'baseReq':{'generalToken':''},'shortUri':ident}).encode()
    req=urllib.request.Request('https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info',data=body,
        headers={'Content-Type':'application/json','User-Agent':'Mozilla/5.0',
                 'Origin':'https://channels.weixin.qq.com','Referer':'https://channels.weixin.qq.com/finder-preview/pages/sph?id='+ident})
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req,timeout=30) as resp:
            raw=json.loads(resp.read(2*1024*1024))
        value=raw.get('data') or {};feed=value.get('feedInfo') or {};author=value.get('authorInfo') or {}
        if raw.get('errCode')!=0 or not feed:raise ValueError()
        from source_metadata import from_wechat
        r=from_wechat(value)
    except Exception:
        r={'original_title':None,'original_author':None,'original_description':'',
           'public_metadata_status':'failed','metadata_note':'公开接口未提供信息，后续可补充'}
    if isinstance(r.get('published_timestamp'),(int,float)):
        from datetime import datetime
        r['published_at']=datetime.fromtimestamp(r['published_timestamp'],core.TZ).isoformat(timespec='seconds')
    r.update({'share_id':ident,'share_url':url,'platform':'wechat_channels','collected_at':core.now(),
              'title_field_note':'原标题只记录公开接口的独立字段，整理标题另存'})
    cache_author_avatar(r,folder)
    core.atomic_json(saved,r);return r


def source_cover(meta,folder):
    """Prefer the platform cover, validate it, and retain an uncropped local copy."""
    from source_metadata import public_url
    url=public_url(meta.get('cover_source_url') or (meta.get('bilibili_public_metadata') or {}).get('cover_source_url'))
    target=folder/'source-cover.img'
    if not url:return None
    try:
        from safe_net import fetch
        from PIL import Image
        import io
        existing=next((p for p in folder.glob('source-cover.*') if p.suffix in ('.jpg','.png','.webp','.gif')),None)
        if existing:
            with Image.open(existing) as im:meta['cover_width'],meta['cover_height']=im.size
            meta['cover_basis']='原平台封面'
            return existing
        if not target.is_file():
            data,ctype,_=fetch(url,limit=8*1024*1024,referer=meta.get('share_url'))
            if not ctype.startswith('image/'):return None
            with Image.open(io.BytesIO(data)) as im:im.verify()
            target.write_bytes(data)
        with Image.open(target) as im:
            meta['cover_width'],meta['cover_height']=im.size
            ext=Image.registered_extensions()
            suffix=next((k for k,v in ext.items() if v==im.format and k in ('.jpg','.png','.webp','.gif')),'.png')
        final=folder/('source-cover'+suffix)
        if not final.exists():target.replace(final)
        elif target.exists():target.unlink()
        meta['cover_basis']='原平台封面'
        return final
    except Exception:
        return None


def download(job,folder,cfg):
    saved=folder/'download.json'
    if saved.exists():
        r=json.loads(saved.read_text());p=Path(r['path'])
        if p.exists() and core.file_hash(p)==r.get('sha256'):return r
    url=job['normalized']
    if job['platform']=='local':
        original=Path(url);h=core.file_hash(original)
        with core.connection() as c:
            found=c.execute('SELECT id FROM contents WHERE sha256=?',(h,)).fetchone()
        if found:return {'duplicate_id':found[0]}
        target=folder/('source'+original.suffix.lower())
        if not target.exists():shutil.copy2(original,target)
        meta={'original_title':None,'original_author':None,'original_description':'',
              'editor_title':original.stem,'source_local_name':original.name,'platform':'local',
              'collected_at':core.now(),'original_title_note':'本地文件名不等于作者原标题'}
    elif job['platform']=='wechat_channels':
        meta=wx_meta(url,folder)
        with core.connection() as c:
            found=c.execute('SELECT id FROM contents WHERE platform=? AND platform_id=?',
                            ('wechat_channels',str(meta.get('platform_video_id') or ''))).fetchone() if meta.get('platform_video_id') else None
        if found:return {'duplicate_id':found[0],'metadata':meta}
        proc=subprocess.run([cfg['asr_python'],cfg['downloader_skill'],url,'--output-dir',str(folder)],
                            capture_output=True,text=True,timeout=1500)
        if proc.returncode:
            try:error=json.loads(proc.stdout).get('error','下载失败')
            except ValueError:error='视频号解析未完成'
            raise RuntimeError(error)
        value=json.loads(proc.stdout);target=Path(value['path'])
        if not meta.get('original_author') and value.get('author'):
            meta['original_author']=value['author'];meta['author_basis']='下载解析服务返回'
        if value.get('title'):meta['download_caption']=value['title']
        meta['editor_title']=meta.get('original_title') or re.split('#',meta.get('original_description') or '')[0][:80] or target.stem
    else:
        # yt-dlp runs ignoring all user/global configs, with no cookie or credential flags.
        from safe_net import validate
        validate(url,ipv4_only=True)
        result=run_json([cfg['network_python'],str(core.APP_ROOT/'app/ytdlp_adapter.py'),url,str(folder),cfg['ffmpeg']],1500)
        target=Path(result['path']);meta=result['metadata']
        meta.update({'platform':job['platform'],'share_url':url,'collected_at':core.now()})
        cache_author_avatar(meta,folder)
    checks=probe(target,cfg)
    from source_metadata import public_url,normalize
    import re as source_re
    match=source_re.search(r'https://[^\s<>"\\]+',job.get('input') or '')
    submitted=public_url(match.group().rstrip('，。；！）)')) if match else None
    if submitted:meta['submitted_source_url']=submitted
    meta=normalize(meta)
    h=core.file_hash(target)
    result={'path':str(target),'sha256':h,'bytes':target.stat().st_size,'metadata':meta,**checks}
    core.atomic_json(saved,result);return result


def transcribe(path,folder,cfg,checks):
    target=folder/'transcript.json'
    from captions import load
    captions=load(folder,checks.get('duration_seconds'))
    cachekey=core.digest([checks['sha256'],cfg['asr_model'],cfg['processing_version']])
    if captions:cachekey=core.digest([cachekey,captions['fingerprint']])
    if target.exists():
        r=json.loads(target.read_text())
        if r.get('cache_key')==cachekey:return r
    if captions:
        rows=captions['segments']
        r={'status':'complete','segments':rows,'text':'\n'.join(s['text'] for s in rows),
           'engine':'platform-captions','language':captions.get('language'),
           'basis':'原平台'+('人工上传字幕' if captions['kind']=='manual' else '自动字幕')+'；未逐字人工核验',
           'precision':'原平台字幕时间'}
    elif not checks.get('has_audio'):
        r={'status':'no-audio','segments':[],'text':'','basis':'无音轨','engine':'local'}
    else:
        r=run_json([cfg['asr_python'],str(core.APP_ROOT/'app/asr_worker.py'),str(path),cfg['asr_model']],3600)
    r['cache_key']=cachekey;core.atomic_json(target,r)
    (folder/'transcript.txt').write_text(r.get('text','')+'\n')
    def stamp(t):
        ms=round(t*1000);h,ms=divmod(ms,3600000);m,ms=divmod(ms,60000);s,ms=divmod(ms,1000)
        return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'
    srt='\n\n'.join(f"{i}\n{stamp(s['start'])} --> {stamp(s['end'])}\n{s['text']}" for i,s in enumerate(r.get('segments',[]),1))
    (folder/'transcript.srt').write_text(srt+'\n');return r


def ocr(path,folder,cfg,checks):
    key=core.digest([checks['sha256'],cfg['processing_version'],cfg['ocr_interval_seconds'],cfg['max_ocr_frames'],cfg.get('dense_ocr_max_seconds',45),cfg.get('dense_ocr_interval_seconds',1)])
    target=folder/'ocr.json'
    if target.exists():
        r=json.loads(target.read_text())
        if r.get('cache_key')==key:return r
    if not checks.get('has_video'):
        return {'screenshots':[],'text':'','basis':'音频资料，无画面'}
    interval=max(float(cfg['ocr_interval_seconds']),checks['duration_seconds']/int(cfg['max_ocr_frames']))
    frames=folder/('frames_'+core.digest([interval,cfg['max_ocr_frames']])[:8]);frames.mkdir(exist_ok=True)
    # Timestamp each sampled frame at an actual source seek time; samples can still miss changes between frames.
    samples=[]
    count=min(int(cfg['max_ocr_frames']),max(1,int(checks['duration_seconds']/interval)+1))
    for i in range(count):
        t=min(i*interval,max(0,checks['duration_seconds']-.08));dest=frames/f'{i:05d}.jpg'
        if not dest.exists():
            subprocess.run([cfg['ffmpeg'],'-nostdin','-v','error','-ss',str(t),'-i',str(path),'-frames:v','1','-vf','scale=960:-2','-q:v','3',str(dest)],capture_output=True,check=True,timeout=90)
        if dest.exists():samples.append((t,dest))
    raw=folder/'ocr_raw.json'
    subprocess.run([cfg['ocr_binary'],str(frames),str(raw)],check=True,capture_output=True,timeout=600)
    rows={r['filename']:r for r in json.loads(raw.read_text())}
    # If ASR found little speech, short clips receive denser OCR sampling.
    trpath=folder/'transcript.json'
    tr=json.loads(trpath.read_text()) if trpath.exists() else {}
    sparse=len(re.sub(r'\s+','',tr.get('text','')))<max(20,checks['duration_seconds']*.8)
    if sparse and checks['duration_seconds']<=cfg.get('dense_ocr_max_seconds',45) and interval>cfg.get('dense_ocr_interval_seconds',1):
        denser={**cfg,'ocr_interval_seconds':cfg.get('dense_ocr_interval_seconds',1),'max_ocr_frames':180,'dense_ocr_max_seconds':0}
        result=ocr(path,folder,denser,checks)
        result['cache_key']=key
        result['basis']+='；口述不足，已加密画面采样'
        core.atomic_json(target,result)
        return result
    screenshots=[];unique=[];seen=set()
    for t,p in samples:
        lines=[x['text'] for x in rows.get(p.name,{}).get('observations',[]) if x.get('confidence',0)>=.3]
        screenshots.append({'approx_seconds':round(t,3),'text':lines,'screenshot':str(p)})
        for line in lines:
            if core.normalize(line) not in seen:unique.append(line);seen.add(core.normalize(line))
    r={'cache_key':key,'screenshots':screenshots,'text':'\n'.join(unique),
       'basis':f'Apple Vision 本地 OCR；间隔约 {interval:.1f} 秒抽帧，可能漏字或误识别；原截图保留'}
    core.atomic_json(target,r);(folder/'ocr.txt').write_text(r['text']+'\n');return r


def process(job):
    cfg=config();folder=core.ROOT/'media'/job['id'];folder.mkdir(parents=True,exist_ok=True)
    update(job['id'],status='processing',stage='metadata_download')
    route=strategy(job['platform'])
    if route in ('article','gallery','xhs') or (job['platform']=='local' and Path(job['normalized']).suffix.lower() not in MEDIA):
        payload=folder/'worker-input.json'
        core.atomic_json(payload,{'job':job,'folder':str(folder),'config':cfg})
        result=run_json([cfg['network_python'],str(core.APP_ROOT/'app/content_worker.py'),str(payload)],3600)
        r=json.loads(Path(result['record_file']).read_text())
        if job.get('content_id'):
            prior=core.get_content(job['content_id'])
            for key in ['learning_note','points','practice','summary','topic','related_contents']:
                if key in prior:r[key]=prior[key]
        from article_archive import ensure_exports
        ensure_exports(r)
        result=core.ingest_record(r)
        errors=r.get('processing_errors',[])
        update(job['id'],status='partial' if errors else 'complete',stage='done',content_id=result['content_id'],error='；'.join(errors) or None)
        return
    if route=='unavailable':raise RuntimeError('UNSUPPORTED：此平台暂无可靠适配器；可导入本地文件或资料清单')
    if job['platform']=='wechat_article':
        from articles import archive,fetch_capture
        capture_path=folder/'capture.json'
        capture=json.loads(capture_path.read_text()) if capture_path.exists() else fetch_capture(job['normalized'],folder)
        r=archive(capture,job['normalized'],folder,cfg)
        if job.get('content_id'):
            prior=core.get_content(job['content_id'])
            for key in ['learning_note','points','practice','summary','topic','related_contents']:
                if key in prior:r[key]=prior[key]
        from article_archive import ensure_exports
        ensure_exports(r)
        result=core.ingest_record(r)
        update(job['id'],status='partial' if r['processing_errors'] else 'complete',stage='done',content_id=result['content_id'],error='部分附件未下载' if r['processing_errors'] else None)
        return
    dl=download(job,folder,cfg)
    if dl.get('duplicate_id'):
        cid=dl['duplicate_id'];r=core.get_content(cid)
        r['origins'].append({'url':job['normalized'],'imported_at':core.now()})
        core.ingest_record(r)
        update(job['id'],status='duplicate',stage='done',content_id=cid,error=None);return
    path=Path(dl['path']);h=dl['sha256']
    with core.connection() as c:
        dup=c.execute('SELECT id FROM contents WHERE sha256=?',(h,)).fetchone()
    if dup and dup[0] != job.get('content_id'):
        r=core.get_content(dup[0]);r['origins'].append({'url':job['normalized']})
        core.ingest_record(r);update(job['id'],status='duplicate',stage='done',content_id=dup[0],error=None);return
    # Each stage commits durable results, allowing retry without another download.
    errors=[]
    update(job['id'],stage='transcription')
    try:tr=transcribe(path,folder,cfg,dl)
    except Exception as e:
        tr={'status':'failed','text':'','segments':[],'basis':'本地转写未完成'};errors.append('转写：'+type(e).__name__)
    update(job['id'],stage='ocr')
    try:oc=ocr(path,folder,cfg,dl)
    except Exception as e:
        oc={'text':'','screenshots':[],'basis':'本地画面文字提取未完成'};errors.append('画面文字：'+type(e).__name__)
    update(job['id'],stage='index')
    meta=dl['metadata']
    if isinstance(meta.get('published_timestamp'),(int,float)):
        from datetime import datetime
        meta['published_at']=datetime.fromtimestamp(meta['published_timestamp'],core.TZ).isoformat(timespec='seconds')
    if dl.get('has_video'):
        cover=source_cover(meta,folder) or folder/'cover.jpg'
        if not cover.exists():
            subprocess.run([cfg['ffmpeg'],'-nostdin','-v','error','-i',str(path),'-frames:v','1','-vf','scale=720:-2','-q:v','3',str(cover)],capture_output=True,check=True,timeout=90)
            meta['cover_basis']='原视频首帧'
    else:cover=None
    desc=meta.get('original_description') or ''
    summary=desc[:300] or tr.get('text','')[:300] or oc['text'][:300] or '暂无文字，可回看原媒体并补充笔记。'
    r={**meta,'content_id':core.stable_id({'sha256':h}),'sha256':h,'bytes':dl['bytes'],
       'media_file':str(path),'cover_file':str(cover) if cover and cover.exists() else None,
       'duration_seconds':dl['duration_seconds'],'width':dl.get('width'),'height':dl.get('height'),
       'verification':dl['verification'],'platform':job['platform'],'content_type':'video' if dl.get('has_video') else 'audio',
       'editor_title':meta.get('editor_title') or meta.get('original_title') or path.stem,
       'topic':'待整理','kind':'新增资料','summary':summary,'summary_basis':'原文案或自动识别文字的截取，尚未进行知识提炼',
       'points':[],'practice':[],'caveat':'新增资料尚未人工核对；可自行添加知识卡片或交给 AI 按需提炼。',
       'origins':[{'url':job['normalized']}], 'transcript_status':tr['status'],'transcript_text':tr.get('text',''),
       'transcript_engine':tr.get('engine','faster-whisper local'),'transcript_basis':tr.get('basis'),
       'transcript_precision':tr.get('precision','ASR估计边界'),
       'segments':tr.get('segments',[]),'ocr_text':oc['text'],'ocr_basis':oc['basis'],'screenshots':oc['screenshots'],
       'processing_errors':errors,'collected_at':meta.get('collected_at') or core.now()}
    if job.get('content_id'):
        prior=core.get_content(job['content_id'])
        for key in ['points','practice','topic','summary','summary_basis','editor_title','caveat','origins','learning_note','note_file','screen_caption_segments','screen_caption_basis','transcript_note']:
            if key in prior:r[key]=prior[key]
    result=core.ingest_record(r,force=True)
    update(job['id'],status='partial' if errors else 'complete',stage='done',content_id=result['content_id'],error='；'.join(errors) or None)


def recover():
    with core.file_lock('import-worker',blocking=False) as acquired:
        if not acquired:return
        with core.LOCK,core.connection() as c:
            c.execute("UPDATE jobs SET status='interrupted',error='上次程序中断，可从已保存步骤继续',updated=? WHERE status='processing'",(core.now(),))


def work_loop():
    try:
        with core.operation('导入资料'):return guarded_work_loop()
    except RuntimeError:return

def guarded_work_loop():
    with core.file_lock('import-worker',blocking=False) as acquired:
        if acquired:_work_loop()

def _work_loop():
    if not WORKER_LOCK.acquire(False):return
    try:
        while True:
            with core.connection() as c:
                row=c.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
            if not row:return
            job=dict(row)
            try:process(job)
            except Exception as e:
                error=str(e) if isinstance(e,(ValueError,RuntimeError)) else type(e).__name__
                update(job['id'],status='failed',error=error[:600])
    finally:WORKER_LOCK.release()


def kick():
    global THREAD
    if THREAD and THREAD.is_alive():return
    THREAD=threading.Thread(target=work_loop,daemon=True,name='local-import-worker');THREAD.start()
