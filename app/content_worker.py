"""Article, local document and mixed post archives; source first, no cloud inference."""
import json
import re
import shutil
import subprocess
import sys
import urllib.parse as U
from pathlib import Path
import core
from platforms import IMAGES, MEDIA, platform_for
from safe_net import fetch

def parse_article(source,url='',markdown=False,plain=False):
    from bs4 import BeautifulSoup
    if markdown:
        from markdown_it import MarkdownIt
        source=MarkdownIt('commonmark',{'html':False}).render(source)
    if plain:
        import html
        source=''.join('<p>'+html.escape(p)+'</p>' for p in re.split(r'\n\s*\n',source) if p.strip())
    original=source;soup=BeautifulSoup(source,'html.parser')
    if re.search(r'请完成验证|环境异常|访问过于频繁|验证码|captcha|verify you are human|access denied',soup.get_text(' ',strip=True)[:300],re.I) and len(soup.get_text())<1200:
        raise RuntimeError('ACCESS_REQUIRED：读取到了验证页，未保存为正文')
    import trafilatura
    doc=trafilatura.bare_extraction(source,url=url or None,include_comments=False,include_images=True,
                                  include_links=True,include_tables=True,include_formatting=True,with_metadata=True)
    title=(doc.title if doc else None) or (soup.title.get_text(strip=True) if soup.title else None)
    author=doc.author if doc else None;date=doc.date if doc else None
    if not author:
        byline=soup.find('meta',attrs={'name':'author'})
        author=byline.get('content') if byline else None
    if markdown:
        heading=soup.find('h1');title=heading.get_text(strip=True) if heading else None
    blocks=[]
    # The extractor's pruned tree preserves reading order without copying site navigation.
    if doc and doc.body is not None:
        from lxml import etree
        root=doc.body
        candidates=list(root)
        for node in candidates:
            text=''.join(node.itertext()).strip();tag=node.tag
            images=[]
            for image in node.iter('graphic'):
                src=image.get('src') or image.get('url')
                if src:images.append(U.urljoin(url,src) if url else src)
            if text:blocks.append({'type':'heading' if tag=='head' else 'code' if tag=='code' else 'text','text':text})
            for src in images:blocks.append({'type':'images','urls':[src]})
    elif markdown or plain:
        for node in soup.find_all(['h1','h2','h3','p','pre','li','img']):
            if node.name=='img':blocks.append({'type':'images','urls':[node.get('src') or '']});continue
            text=node.get_text('\n',strip=True)
            if text:blocks.append({'type':'heading' if node.name.startswith('h') else 'code' if node.name=='pre' else 'text','text':text})
    # Public embedded HTML5 media is archived as an attachment, not executed.
    body=soup.find('article') or soup.find('main')
    if body:
        for media in body.find_all(['video','audio']):
            src=media.get('src') or (media.find('source').get('src') if media.find('source') else None)
            if src:blocks.append({'type':'video' if media.name=='video' else 'audio','source_url':U.urljoin(url,src) if url else src})
            else:blocks.append({'type':'text','text':'［嵌入媒体未取得直接资源地址］'})
    if not any(b.get('text') for b in blocks):raise RuntimeError('NO_CONTENT：未提取到正文；动态页面可导入本地 HTML 或资料清单')
    summary_meta=soup.find('meta',attrs={'property':'og:description'}) or soup.find('meta',attrs={'name':'description'})
    return {'original_title':title,'original_author':author,'published_at':date,'blocks':blocks,
            'original_summary':summary_meta.get('content') if summary_meta else None,
            'article_source_html':original,'capture_basis':'Trafilatura 本地正文提取；正文结构阅读版'}

def metadata_for_files(source):
    return {'editor_title':source.stem,'source_local_name':source.name,'original_title':None,
            'original_author':None,'original_description':'','capture_basis':'用户提供的本地资料'}

def image_copy(source,folder,n):
    from PIL import Image
    target=folder/f'{n:04d}{source.suffix.lower()}'
    if source.resolve()!=target.resolve():shutil.copy2(source,target)
    try:
        with Image.open(target) as im:
            im.verify()
        return target
    except Exception:raise RuntimeError('INVALID_MEDIA：图片格式无法验证') from None

def attachment(url,folder,n,base=''):
    saved=folder/('asset-'+core.digest(url)[:20]+'.json')
    if saved.is_file():
        prior=json.loads(saved.read_text());p=Path(prior['path'])
        if p.is_file() and core.file_hash(p)==prior['sha256']:return p
    u=U.urlsplit(url)
    if u.scheme in ('http','https'):
        data,ctype,final=fetch(url,limit=100*1024*1024,referer=base or None)
        if not ctype.startswith(('image/','video/','audio/')):raise RuntimeError('INVALID_MEDIA：附件不是图片或媒体')
        import mimetypes
        suffix=mimetypes.guess_extension(ctype.split(';')[0]) or Path(U.urlsplit(final).path).suffix.lower()
        if suffix=='.jpe':suffix='.jpg'
        p=folder/f'{n:04d}{suffix}';p.write_bytes(data);core.atomic_json(saved,{'path':str(p),'sha256':core.file_hash(p)});return p
    raise RuntimeError('INVALID_MEDIA：网页附件必须是 HTTPS 公共资源')

def build_record(meta,blocks,files,job,folder,cfg,source_hash=None):
    from pipeline import probe,transcribe,ocr
    errors=list(meta.pop('processing_errors',[]));segments=[];screens=[];videos=[];images=[];duration=0
    files=list(dict.fromkeys(str(Path(p).resolve()) for p in files))
    # Preserve source order, then verify media and use cached local ASR/OCR per attachment.
    for i,p in enumerate(files):
        p=Path(p)
        if p.suffix.lower() in IMAGES:
            from PIL import Image
            try:
                with Image.open(p) as im:im.verify()
                images.append(str(p.resolve()))
            except Exception:errors.append('图片 '+str(i+1)+' 无法验证')
            continue
        if p.suffix.lower() not in MEDIA:continue
        sub=folder/('media-'+str(i));sub.mkdir(exist_ok=True)
        try:checks=probe(p,cfg)
        except Exception:errors.append('媒体 '+str(i+1)+' 完整解码未通过');continue
        idx=len(videos);videos.append(str(p.resolve()));duration+=checks['duration_seconds']
        checks['sha256']=core.file_hash(p)
        try:
            tr=transcribe(p,sub,cfg,checks)
            segments.extend({**s,'media_index':idx,'media_file':str(p.resolve())} for s in tr.get('segments',[]))
        except Exception:errors.append('媒体 '+str(i+1)+' 本地转写未完成')
        try:
            oc=ocr(p,sub,cfg,checks)
            screens.extend({**s,'media_index':idx,'media_file':str(p.resolve())} for s in oc.get('screenshots',[]))
        except Exception:errors.append('媒体 '+str(i+1)+' 画面文字未完成')
    image_blocks=[{'block_id':'image_'+str(i),'files':[p]} for i,p in enumerate(images)]
    if image_blocks:
        try:
            if not Path(cfg.get('ocr_binary','')).is_file():raise RuntimeError('OCR unavailable')
            from articles import image_ocr
            screens.extend(image_ocr(image_blocks,folder,cfg)['screenshots'])
        except Exception:errors.append('配图 OCR 未完成；原图已保留')
    description=meta.get('original_description') or ''
    text='\n\n'.join(b['text'] for b in blocks if b.get('text'))
    fingerprint=core.digest([text,description,[core.file_hash(p) for p in files]])
    cid=core.stable_id({'sha256':source_hash or fingerprint})
    r={**meta,'content_id':cid,'sha256':source_hash or fingerprint,'source_sha256':source_hash,
       'platform':job['platform'],'share_url':meta.get('share_url') or (job['normalized'] if job['platform']!='local' and job['normalized'].startswith('https://') else None),
       'content_type':'gallery' if images or videos else 'article','kind':'图文' if images or videos else '文章',
       'editor_title':meta.get('original_title') or meta.get('editor_title') or text[:70] or '未命名资料',
       'gallery_files':images,'media_file':videos[0] if videos else None,'cover_file':images[0] if images else None,
       'article_blocks':[{**b,'block_id':b.get('block_id') or 'b_'+str(i).zfill(4)} for i,b in enumerate(blocks)],
       'article_text':text,'original_description':description,'duration_seconds':duration,
       'origins':[{'url':job['normalized']}],'topic':'待整理','points':[],'practice':[],
       'summary':'','summary_basis':'待整理','segments':segments,'transcript_text':'\n'.join(s['text'] for s in segments),
       'transcript_status':'complete' if segments else 'not-applicable' if not videos else 'no-speech-recognized',
       'transcript_basis':'本地自动转写；专有名词与数字需核对','screenshots':screens,
       'ocr_text':'\n'.join(t for s in screens for t in s.get('text',[])),
       'ocr_basis':'本地 OCR；静态图片及媒体抽帧，以原件为准','processing_errors':errors,'collected_at':core.now(),
       'verification':'附件逐个校验；视频完整解码' if files else '正文已提取'}
    if meta.get('published_timestamp'):
        from datetime import datetime
        r['published_at']=datetime.fromtimestamp(meta['published_timestamp'],core.TZ).isoformat(timespec='seconds')
    invalid=set(str(Path(p).resolve()) for p in files)-set(images+videos)
    if invalid:
        for b in r['article_blocks']:
            if b.get('files'):b['files']=[None if p and str(Path(p).resolve()) in invalid else p for p in b['files']]
            if b.get('file') and str(Path(b['file']).resolve()) in invalid:b['file']=None
    (folder/'original.md').write_text('# '+r['editor_title']+'\n\n'+text+'\n',encoding='utf-8')
    r['original_file']=str(folder/'original.md')
    core.atomic_json(folder/'capture.json',{'metadata':meta,'blocks':r['article_blocks']})
    r['article_snapshot_file']=str(folder/'capture.json')
    return r

def process(job,folder,cfg):
    from pipeline import run_json
    platform=job['platform'];url=job['normalized'];source_hash=None;meta={};blocks=[];files=[];errors=[]
    assets=folder/'assets';assets.mkdir(exist_ok=True)
    if platform=='local':
        p=Path(url);source_hash=core.file_hash(p);meta=metadata_for_files(p)
        if p.suffix.lower() in IMAGES:
            files=[str(image_copy(p,assets,0))];blocks=[{'type':'images','files':files}]
        elif p.suffix.lower()=='.json':
            manifest=json.loads(p.read_text())
            if manifest.get('schema')!='local-content/1':raise ValueError('JSON 需为 local-content/1 资料清单')
            for key in ['original_title','original_author','original_description','original_body','original_summary','published_at','share_url','author_profile_url','author_platform_id']:
                if key in manifest:
                    if not isinstance(manifest[key],(str,type(None))):raise ValueError('资料清单字段格式错误')
                    meta[key]=manifest[key]
            if meta.get('share_url'):job={**job,'platform':platform_for(meta['share_url'])}
            if manifest.get('text'):blocks.append({'type':'text','text':str(manifest['text'])})
            if not isinstance(manifest.get('files',[]),list) or len(manifest.get('files',[]))>100:raise ValueError('单条资料最多 100 个附件')
            for i,f in enumerate(manifest.get('files',[])):
                src=(p.parent/str(f)).resolve()
                if not src.is_relative_to(p.parent.resolve()) or not src.is_file() or src.suffix.lower() not in MEDIA|IMAGES:raise ValueError('清单附件需在清单目录内，且为音视频或图片')
                target=assets/(str(i).zfill(4)+src.suffix.lower());shutil.copy2(src,target);files.append(str(target))
                blocks.append({'type':'images','files':[str(target)]} if src.suffix.lower() in IMAGES else {'type':'video','file':str(target)})
            if not files and not blocks:raise ValueError('资料清单没有正文或附件')
        elif p.suffix.lower()=='.pdf':
            from pypdf import PdfReader
            reader=PdfReader(p)
            if reader.is_encrypted:raise RuntimeError('ACCESS_REQUIRED：PDF 有密码，需提供可读取的本地副本')
            for i,page in enumerate(reader.pages):
                text=page.extract_text() or ''
                if text.strip():blocks.append({'type':'text','text':text,'page':i+1})
            shutil.copy2(p,folder/'source.pdf');meta['source_document_file']=str(folder/'source.pdf')
            if not blocks:errors.append('扫描版 PDF 尚未完成逐页 OCR；原 PDF 已保存')
        else:
            shutil.copy2(p,folder/'source-input.txt');meta['source_response_file']=str(folder/'source-input.txt')
            capture=parse_article(p.read_text(encoding='utf-8-sig'),markdown=p.suffix.lower()=='.md',plain=p.suffix.lower()=='.txt')
            meta.update({k:v for k,v in capture.items() if k!='blocks'});blocks=capture['blocks']
            for b in blocks:
                if b.get('source_url'):
                    src=(p.parent/U.unquote(b['source_url'])).resolve()
                    if not src.is_relative_to(p.parent.resolve()) or not src.is_file() or src.suffix.lower() not in MEDIA:errors.append('本地嵌入媒体未归档')
                    else:
                        target=assets/(str(len(files)).zfill(4)+src.suffix.lower());shutil.copy2(src,target);files.append(str(target));b['file']=str(target)
                if b.get('urls'):
                    b['files']=[]
                    for rel in b['urls']:
                        if rel.startswith('data:image/'):
                            try:
                                import base64
                                header,encoded=rel.split(',',1);data=base64.b64decode(encoded,validate=True)
                                if len(data)>25*1024*1024:raise ValueError('large image')
                                import mimetypes
                                suffix=mimetypes.guess_extension(header[5:].split(';')[0]) or '.png'
                                src=assets/(str(len(files)).zfill(4)+suffix);src.write_bytes(data)
                                target=image_copy(src,assets,len(files));files.append(str(target));b['files'].append(str(target));continue
                            except Exception:errors.append('内嵌配图未保存');b['files'].append(None);continue
                        src=(p.parent/U.unquote(rel)).resolve()
                        if not src.is_relative_to(p.parent.resolve()) or not src.is_file() or src.suffix.lower() not in IMAGES:
                            errors.append('本地配图未保存');b['files'].append(None);continue
                        target=image_copy(src,assets,len(files));files.append(str(target));b['files'].append(str(target))
    elif platform=='web':
        saved=folder/'web-capture.json'
        if saved.is_file():
            value=json.loads(saved.read_text());capture=value['capture'];final=value['url'];source_hash=value['source_hash']
        else:
            body,ctype,final=fetch(url)
            if not ('html' in ctype or ctype.startswith('text/')):raise RuntimeError('UNSUPPORTED：该链接不是 HTML 正文，可下载文件后本地导入')
            (folder/'source-response.html.txt').write_bytes(body)
            from bs4 import UnicodeDammit
            source=UnicodeDammit(body).unicode_markup or body.decode('utf-8','replace')
            source_hash=core.digest([final,source]);capture=parse_article(source,final)
            core.atomic_json(saved,{'capture':capture,'url':final,'source_hash':source_hash})
        meta={k:v for k,v in capture.items() if k!='blocks'};blocks=capture['blocks']
        meta['source_response_file']=str(folder/'source-response.html.txt')
        for b in blocks:
            if b.get('source_url'):
                try:
                    p=attachment(b['source_url'],assets,len(files),final);files.append(str(p));b['file']=str(p)
                except Exception:errors.append('嵌入媒体未归档')
            if b.get('urls'):
                b['files']=[]
                for src in b['urls']:
                    try:
                        p=attachment(src,assets,len(files),final);files.append(str(p));b['files'].append(str(p))
                    except Exception:errors.append('正文配图未归档');b['files'].append(None)
    else:
        saved=folder/'attachments.json'
        if saved.is_file():
            prior=json.loads(saved.read_text())
            if all(Path(f['path']).is_file() and core.file_hash(f['path'])==f['sha256'] for f in prior.get('inventory',[])) and prior.get('inventory'):
                result=prior['result']
            else:result=None
        else:result=None
        if result is None:
            result=download_post(platform,url,folder,cfg)
            core.atomic_json(saved,{'result':result,'inventory':[{'path':p,'sha256':core.file_hash(p)} for p in result['files']]})
        meta=result['metadata'];files=result['files'];errors+=result.get('processing_errors',[])
        if meta.get('original_description'):blocks.append({'type':'text','text':meta['original_description']})
        for p in files:blocks.append({'type':'images','files':[p]} if Path(p).suffix.lower() in IMAGES else {'type':'video','file':p})
    meta['processing_errors']=errors
    r=build_record(meta,blocks,files,job,folder,cfg,source_hash)
    if platform not in ('web','local') and not r['gallery_files'] and not r.get('media_file'):
        r['content_type']='article';r['kind']='文字帖'
    if not r['gallery_files'] and r.get('media_file') and len([b for b in r['article_blocks'] if b.get('file')])==1 and platform not in ('web','local'):
        r['content_type']='video';r['kind']='视频'
    if platform in ('web','local') and (platform=='web' or Path(url).suffix.lower() in {'.md','.txt','.html','.htm','.pdf'}):
        r['content_type']='article';r['kind']='文章'
    from article_archive import ensure_exports
    ensure_exports(r)
    return r


def download_post(platform,url,folder,cfg):
    from pipeline import run_json
    from safe_net import validate
    validate(url)
    try:
        if platform=='xiaohongshu':
            if not cfg.get('xhs_python') or not cfg.get('xhs_repo'):raise RuntimeError('DEPENDENCY_MISSING：请安装独立 XHS-Downloader 适配器；也可导入本地图文资料')
            result=run_json([cfg['xhs_python'],str(core.APP_ROOT/'app/xhs_adapter.py'),url,str(folder),cfg['xhs_repo']],1500)
        else:result=run_json([cfg['network_python'],str(core.APP_ROOT/'app/gallery_adapter.py'),url,str(folder)],1500)
        return result
    except RuntimeError as primary:
        if platform not in {'instagram','twitter','reddit','weibo','xiaohongshu'}:raise
        try:
            video=run_json([cfg['network_python'],str(core.APP_ROOT/'app/ytdlp_adapter.py'),url,str(folder),cfg['ffmpeg']],1500)
            return {'files':[video['path']],'metadata':video['metadata'],'processing_errors':[]}
        except RuntimeError:raise primary from None


if __name__=='__main__':
    try:
        payload=json.loads(Path(sys.argv[1]).read_text());r=process(payload['job'],Path(payload['folder']),payload['config'])
        core.atomic_json(Path(payload['folder'])/'content-result.json',r)
        print(json.dumps({'record_file':str(Path(payload['folder'])/'content-result.json')},ensure_ascii=False))
    except Exception as e:
        print(json.dumps({'error':str(e) if isinstance(e,(ValueError,RuntimeError)) else 'IMPORT_FAILED：'+type(e).__name__},ensure_ascii=False));sys.exit(1)
