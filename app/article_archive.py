"""Portable offline article files, independent of the localhost knowledge-base UI."""
import hashlib
import html
import json
import mimetypes
import re
import shutil
import urllib.parse
import zipfile
from pathlib import Path
import core

EXPORT_VERSION = 2

BLOCK_TAGS = {'p','div','section','span','h1','h2','h3','h4','h5','h6','strong','b','em','i','u','s','del',
              'a','ul','ol','li','blockquote','br','hr','table','thead','tbody','tr','th','td','pre','code','img','figure','figcaption'}

def safe_href(value):
    u=urllib.parse.urlsplit(str(value or '').strip())
    return u.geturl() if u.scheme in ('http','https') and not u.username and not u.password else ''

def sanitized_fragment(source):
    """Preserve article semantics; never preserve executable source or remote resources."""
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(source or '', 'html.parser')
    for tag in soup.select('script,style,iframe,form,input,button,object,embed,svg,mp-common-profile,video,audio,source,link,meta,.code-snippet__line-index'):
        tag.decompose()
    for tag in list(soup.find_all(True)):
        if not tag.name:continue
        if tag.name not in BLOCK_TAGS:tag.unwrap();continue
        attrs={}
        if tag.name=='a':
            href=safe_href(tag.get('href'))
            if href:attrs={'href':href,'rel':'noopener noreferrer'}
        elif tag.name=='img':
            src=tag.get('data-src') or tag.get('src') or ''
            attrs={'data-original-src':src,'alt':str(tag.get('alt') or '')}
        elif tag.name in ('td','th'):
            attrs={k:str(tag[k]) for k in ('rowspan','colspan') if str(tag.get(k,'')).isdigit()}
        elif tag.name=='code':
            language=tag.get('data-lang') or ''
            if re.fullmatch(r'[\w+-]{1,30}',language):attrs={'class':'language-'+language}
        tag.attrs=attrs
    return str(soup)

def markdown_fragment(source):
    from markdownify import markdownify
    return markdownify(source,heading_style='ATX',bullets='-',keep_inline_images_in=['td','th']).strip()

def block_fragment(b):
    source=b.get('html')
    if source:return sanitized_fragment(source)
    text=html.escape(str(b.get('text') or ''))
    if b.get('type')=='code':return '<pre><code>'+text+'</code></pre>'
    if b.get('type')=='heading':return '<h3>'+text+'</h3>'
    return '<p>'+text.replace('\n','<br>')+'</p>' if text else ''

def archive_fingerprint(r,ov):
    return core.digest([EXPORT_VERSION,r.get('article_blocks'),r.get('source_sha256'),r.get('learning_note'),r.get('points'),r.get('summary'),
                        r.get('original_title'),r.get('original_author'),r.get('original_body'),r.get('original_summary'),
                        r.get('author_profile_url'),r.get('author_platform_id'),r.get('origins'),
                        r.get('published_at'),r.get('article_source_html'),r.get('source_response_file'),r.get('article_prompts'),r.get('processing_errors'),ov])

def verify_package(folder):
    folder=Path(folder);manifest=json.loads((folder/'manifest.json').read_text())
    missing=[];changed=[]
    for item in manifest['files']:
        path=(folder/item['path']).resolve()
        if not path.is_relative_to(folder.resolve()):raise ValueError('归档清单路径越界')
        if not path.is_file():missing.append(item['path'])
        elif core.file_hash(path)!=item['sha256']:changed.append(item['path'])
    return {'ok':not missing and not changed,'files':len(manifest['files']),'missing':missing,'changed':changed}

def export_package(r, folder=None, refresh=False):
    if r.get('content_type') not in ('article','gallery','video','audio'):raise ValueError('此导出入口只处理文章')
    folder=Path(folder or (core.ROOT/'文章档案'/r['content_id'])).resolve();folder.mkdir(parents=True,exist_ok=True)
    ov=core.overrides(r['content_id']);fp=archive_fingerprint(r,ov)
    manifest=folder/'manifest.json'
    if manifest.exists() and not refresh:
        prior=json.loads(manifest.read_text())
        if prior.get('fingerprint')==fp and verify_package(folder)['ok']:
            z=folder.parent/(folder.name+'.zip')
            if z.is_file() and core.file_hash(z)==prior.get('zip_sha256'):
                return {'reused':True,'folder':str(folder),'html':str(folder/'article.html'),'zip':str(z),'fingerprint':fp}
    # Content addressed local copies permit the folder to move to another machine.
    assets=folder/'assets';assets.mkdir(exist_ok=True);files=set();mapping={};missing=[]
    def keep(path):
        if not path:return None
        p=Path(path)
        if not p.is_file():missing.append(str(p.name));return None
        sha=core.file_hash(p);relative='assets/'+sha[:24]+p.suffix.lower();dest=folder/relative
        if not dest.exists():shutil.copy2(p,dest)
        files.add(relative);mapping[str(p.resolve())]=relative;return relative
    from bs4 import BeautifulSoup
    cover=keep(r.get('cover_file'));avatar=keep(r.get('author_avatar_file'));source_document=keep(r.get('source_document_file'))
    blocks=[];md=['# '+(r.get('original_title') or r.get('editor_title') or '资料'),'',(r.get('original_author') or ''),'','发布：'+str(r.get('published_at') or '未知'),'','来源：'+(r.get('share_url') or ''),'']
    for b in r.get('article_blocks',[]):
        bid=b['block_id'];local_images=[keep(p) for p in b.get('files',[])];frag=block_fragment(b)
        soup=BeautifulSoup(frag,'html.parser');image_tags=soup.find_all('img')
        for i,img in enumerate(image_tags):
            if i<len(local_images) and local_images[i]:
                img.attrs={'src':local_images[i],'alt':img.get('alt') or '原配图'}
            else:img.replace_with('［配图未归档］')
        frag=str(soup)
        # Captures can include images inside a text/table block or as a separate block.
        for i,p in enumerate(local_images):
            if i>=len(image_tags) and p:frag+='<figure><img src="'+p+'" alt="原配图"></figure>'
        if b.get('type') in ('video','audio'):
            video=keep(b.get('file'));poster=keep(b.get('poster_file'));media_tag='audio' if Path(b.get('file') or '').suffix.lower() in {'.mp3','.m4a','.wav','.flac','.ogg','.opus','.aac'} else 'video'
            frag='<'+media_tag+' controls preload="metadata" src="'+video+'"'+(' poster="'+poster+'"' if poster and media_tag=='video' else '')+'></'+media_tag+'>' if video else '<p>演示视频未归档，可查看原文来源。</p>'
            if video:md+=['<a id="'+bid+'"></a>','','[演示视频](<'+video+'>)','']
        else:md+=['<a id="'+bid+'"></a>','',markdown_fragment(frag),'']
        blocks.append('<section id="'+bid+'">'+frag+'</section>')
    title=html.escape(r.get('original_title') or r.get('editor_title') or '文章');author=html.escape(r.get('original_author') or '')
    href=safe_href(r.get('share_url'));source='<a href="'+html.escape(href,quote=True)+'" rel="noopener noreferrer">原文来源</a>' if href else ''
    css='body{max-width:760px;margin:40px auto;padding:0 24px;color:#27312c;font:17px/1.9 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}h1{font-size:29px;line-height:1.5}header{border-bottom:1px solid #ddd;margin-bottom:28px;padding-bottom:20px}header p{color:#707970;font-size:14px}img{display:block;max-width:100%;height:auto;margin:20px auto}video{display:block;width:100%;max-height:640px;margin:24px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f3f5ef;padding:16px;border-radius:8px;font-size:14px}table{border-collapse:collapse;width:100%;font-size:15px}td,th{border:1px solid #ddd;padding:8px}blockquote{border-left:3px solid #8d9c82;padding-left:18px;color:#626e60}a{color:#315a43}section{scroll-margin:24px}p{white-space:pre-wrap}:target{background:#f1f4e9}@media print{video{display:none}body{margin:0;max-width:none}}'
    csp="default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'"
    page='<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="'+csp+'"><title>'+title+'</title><style>'+css+'</style></head><body><header><h1>'+title+'</h1><p>'+author+' · '+html.escape(str(r.get('published_at') or ''))+'</p>'+source+'</header><main>'+('<p><a href="'+source_document+'">原始 PDF</a></p>' if source_document else '')+''.join(blocks)+'</main></body></html>'
    (folder/'article.html').write_text(page,encoding='utf-8');(folder/'article.md').write_text('\n'.join(md),encoding='utf-8')
    for prompt in r.get('article_prompts',[]):
        block=next((b for b in r.get('article_blocks',[]) if b['block_id']==prompt['block_id']),None)
        if not block:continue
        name=re.sub(r'[/\\\x00-\x1f]','_',str(prompt['title']))[:80]
        relative='prompts/'+f"{int(prompt['number']):02}-"+name+'.md'
        target=folder/relative;target.parent.mkdir(exist_ok=True)
        target.write_text('# '+str(prompt['title'])+'\n\n来源：'+(r.get('share_url') or '')+'\n原文段落：'+block['block_id']+'\n\n'+markdown_fragment(block_fragment(block))+'\n',encoding='utf-8')
        files.add(relative)
    from transcript_export import export_transcript
    transcript=export_transcript(r,folder,mapping)
    files.update(transcript)
    raw_blocks=[{key:b[key] for key in ['block_id','type','text','html','urls','url','source_url','id','poster'] if key in b} for b in r.get('article_blocks',[])]
    from source_metadata import normalize, FIELDS
    source_fields=normalize(r)
    source_doc={**{key:source_fields.get(key) for key in FIELDS},'byline':r.get('byline'),
                'source_field_status':source_fields['source_field_status'],'author_platform_id':r.get('author_platform_id'),
                'origins':source_fields.get('origins',[]),
                'published_at':r.get('published_at'),'collected_at':r.get('collected_at'),'source_url':r.get('share_url'),'blocks':raw_blocks}
    core.atomic_json(folder/'source.json',source_doc)
    # Keep captured original markup as inert text, separate from the safe reading copy.
    source_html=r.get('article_source_html')
    if source_html:
        (folder/'source-html.txt').write_text(source_html,encoding='utf-8');files.add('source-html.txt')
    response_path=Path(r['source_response_file']) if r.get('source_response_file') else None
    if response_path and response_path.is_file():
        shutil.copy2(response_path,folder/'source-response.html.txt');files.add('source-response.html.txt')
    metadata={**{key:source_fields.get(key) for key in FIELDS},
              'source_field_status':source_fields['source_field_status'],'author_platform_id':r.get('author_platform_id'),
              'origins':source_fields.get('origins',[]),
              'content_id':r['content_id'],'platform':r.get('platform'),'title':r.get('original_title'),'account':r.get('original_author'),
              'byline':r.get('byline'),'source_url':r.get('share_url'),'published_at':r.get('published_at'),'collected_at':r.get('collected_at'),
              'source_sha256':r.get('source_sha256'),'original_appearance':'正文结构阅读版；不声称还原公众号原排版',
              'source_html_retained':bool(source_html),'capture_basis':r.get('capture_basis'),
              'cover_file':cover,'author_avatar_file':avatar,
              'missing_assets':missing,'processing_errors':r.get('processing_errors',[]),'ocr_basis':r.get('ocr_basis'),
              'asset_map':mapping,'export_version':EXPORT_VERSION}
    core.atomic_json(folder/'metadata.json',metadata)
    ocr=[]
    for s in r.get('screenshots',[]):
        p=keep(s.get('screenshot'));ocr.append({**{k:v for k,v in s.items() if k!='screenshot'},'screenshot':p})
    core.atomic_json(folder/'ocr.json',ocr)
    from study import learning_note,note_markdown
    note_record={**r,**core.annotation(ov),'personal_notes':ov.get('personal_notes','')}
    (folder/'learning-note.md').write_text(note_markdown(note_record,learning_note(r)),encoding='utf-8')
    core.atomic_json(folder/'user-notes.json',ov)
    files.update(['article.html','article.md','source.json','metadata.json','ocr.json','learning-note.md','user-notes.json'])
    inventory=[{'path':p,'bytes':(folder/p).stat().st_size,'sha256':core.file_hash(folder/p)} for p in sorted(files)]
    report={'fingerprint':fp,'exported_at':core.now(),'content_id':r['content_id'],'files':inventory,'missing_assets':missing,'errors':r.get('processing_errors',[])}
    core.atomic_json(manifest,report)
    z=folder.parent/(folder.name+'.zip');tmp=z.with_suffix('.zip.tmp')
    with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED,compresslevel=3) as bundle:
        for name in sorted(files|{'manifest.json'}):bundle.write(folder/name,folder.name+'/'+name)
    tmp.replace(z);report['zip_sha256']=core.file_hash(z);core.atomic_json(manifest,report)
    return {'reused':False,'folder':str(folder),'html':str(folder/'article.html'),'zip':str(z),'fingerprint':fp,
            'files':len(files),'missing_assets':missing,'bytes':z.stat().st_size}

def ensure_exports(r, refresh=False):
    result=export_package(r,refresh=refresh);r['offline_html_file']=result['html'];r['archive_zip_file']=result['zip'];return result
