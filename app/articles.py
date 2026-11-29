"""Local public-article archive; rendered DOM captures are an explicit fallback."""
import concurrent.futures
import hashlib
import json
import re
import subprocess
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
import core

VERSION = 3

def native_video_urls(raw):
    """Read public native-video transcodes; never execute page scripts."""
    import html
    out={}
    pattern=r"video_id:\s*['\"](wxv_\d+)['\"].*?mp_video_trans_info:\s*\[(.*?)\]\s*,"
    for match in re.finditer(pattern,raw,re.S):
        candidates=[]
        for obj in re.findall(r'\{([^{}]+)\}',match[2],re.S):
            url=re.search(r"\burl:\s*(?:JsDecode\()?['\"](https?://[^'\"]+)['\"]",obj)
            width=re.search(r"\bwidth:\s*['\"](\d+)['\"]",obj)
            height=re.search(r"\bheight:\s*['\"](\d+)['\"]",obj)
            if not url:continue
            value=html.unescape(url[1].replace(r'\x26','&')).replace('http://','https://',1)
            if urllib.parse.urlsplit(value).hostname!='mpvideo.qpic.cn':continue
            candidates.append((int(width[1] if width else 0)*int(height[1] if height else 0),value))
        if candidates:out[match[1]]=max(candidates)[1]
    return out

def canonical_url(raw):
    u = urllib.parse.urlsplit(raw)
    if u.scheme != 'https' or u.hostname != 'mp.weixin.qq.com' or u.username or u.password or u.port not in (None, 443):
        raise ValueError('需要微信公众号文章的 HTTPS 链接')
    if re.fullmatch(r'/s/[A-Za-z0-9_-]+/?', u.path):
        return 'https://mp.weixin.qq.com' + u.path.rstrip('/')
    if u.path == '/s':
        q = urllib.parse.parse_qs(u.query)
        keys = ['__biz', 'mid', 'idx', 'sn']
        if all(q.get(k) for k in keys):
            return 'https://mp.weixin.qq.com/s?' + urllib.parse.urlencode({k:q[k][0] for k in keys})
    raise ValueError('需要单篇公众号文章链接')

class Node:
    def __init__(self, tag='', attrs=None):
        self.tag = tag; self.attrs = dict(attrs or []); self.children = []
    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node): yield from child.walk()
    def text(self):
        if self.tag in ('script', 'style'): return ''
        return ''.join(c.text() if isinstance(c, Node) else c for c in self.children)

class DOM(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.root=Node(); self.stack=[self.root]
    def handle_starttag(self, tag, attrs):
        n=Node(tag,attrs);self.stack[-1].children.append(n)
        if tag not in ('img','br','meta','link','hr','input','source','wbr'):self.stack.append(n)
        if tag == 'br':self.stack[-1].children.append('\n')
    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1,0,-1):
            if self.stack[i].tag==tag:self.stack=self.stack[:i];break
    def handle_data(self, data):self.stack[-1].children.append(data)

def parse_html(html):
    from bs4 import BeautifulSoup,NavigableString
    from article_archive import sanitized_fragment
    soup=BeautifulSoup(html,'html.parser');root=soup.select_one('#js_content')
    if root is None or len(root.get_text().strip())<40:
        raise ValueError('未取得文章正文，可能需要验证；请用可正常阅读页面的原文快照导入')
    def value(ident):
        n=soup.select_one('#'+ident);return n.get_text(strip=True) if n else ''
    title=value('activity-name')
    if not title:raise ValueError('未取得文章标题')
    blocks=[];native=native_video_urls(html)
    def collect(n):
        if isinstance(n,NavigableString):
            if str(n).strip():blocks.append({'type':'paragraph','text':str(n).strip()})
            return
        if not n.name or n.name in ('script','style','mp-common-profile'):return
        if n.name=='img':
            url=n.get('data-src') or n.get('src')
            if url:blocks.append({'type':'images','urls':[url]})
            return
        if n.name in ('iframe','mp-video','mpvideo','video'):
            vid=n.get('data-mpvid') or n.get('vid')
            source=n.get('data-src') or n.get('src')
            poster=n.get('poster') or urllib.parse.unquote(n.get('data-cover','')) or None
            blocks.append({'type':'video','id':vid,'url':native.get(vid) or source,'source_url':source,'poster':poster});return
        # Tables, lists, blockquotes and code are atomic semantic blocks. Containers
        # holding multiple paragraphs are traversed so paragraph references stay precise.
        atomic=n.name in ('table','ul','ol','blockquote','pre','h1','h2','h3','h4','h5','h6')
        nested=n.find(['p','div','section','table','ul','ol','blockquote','pre','h1','h2','h3'])
        media=n.find(['img','iframe','mp-video','mpvideo','video','mp-common-profile'])
        if n.get_text().strip() and (atomic or (not nested and not media)):
            frag=sanitized_fragment(str(n));plain_soup=BeautifulSoup(frag,'html.parser')
            for br in plain_soup.find_all('br'):br.replace_with('\n')
            plain=plain_soup.get_text('\n' if atomic else '',strip=atomic).strip()
            b={'type':'code' if n.name=='pre' or n.find('pre') else 'heading' if n.name in ('h1','h2','h3','h4','h5','h6') else 'paragraph','text':plain,'html':frag}
            urls=[i.get('data-src') or i.get('src') for i in n.find_all('img') if i.get('data-src') or i.get('src')]
            if urls:b['urls']=urls
            blocks.append(b);return
        for c in n.children:collect(c)
    for child in root.children:collect(child)
    cover=soup.select_one('meta[property="og:image"]');published=value('publish_time')
    if not published:
        match=re.search(r'\bct\s*=\s*["\']?(\d{10})',html)
        if match:
            from datetime import datetime
            published=datetime.fromtimestamp(int(match[1]),core.TZ).strftime('%Y-%m-%d')
    return {'title':title,'account':value('js_name'),'author':value('js_author_name'),'published':published,
            'cover':cover.get('content') if cover else None,'blocks':blocks}


def parse_saved_html(path):
    from bs4 import BeautifulSoup
    raw=Path(path).read_text(encoding='utf-8')
    capture=parse_html(raw);soup=BeautifulSoup(raw,'html.parser');root=soup.select_one('#js_content')
    capture['source_html']=str(root);capture['capture_basis']='浏览器或本地保存页面的正文 HTML'
    return capture

def fetch_capture(url, folder):
    from wechat_article_parser import parse
    result=parse(canonical_url(url),include_raw_html=True,timeout=35)
    html=result.raw_html
    if not result.is_valid or not html:
        raise ValueError('公众号解析结果缺少有效正文，需要可正常阅读页面的原文快照')
    capture=parse_html(html)
    from bs4 import BeautifulSoup
    capture['source_html']=str(BeautifulSoup(html,'html.parser').select_one('#js_content'))
    capture['cover']=result.article_cover_image or capture.get('cover')
    capture['capture_basis']='公开网页 HTTP 正文，wechat-article-parser 0.0.18'
    # Full response is inert text for provenance, not a page with executable scripts.
    Path(folder).mkdir(parents=True,exist_ok=True)
    (Path(folder)/'source-response.html.txt').write_text(html,encoding='utf-8')
    core.atomic_json(Path(folder)/'capture.json',capture)
    return capture

def checked_asset(url, folder, name, video=False):
    if not url:return None
    url=url.replace('http://','https://',1)
    u=urllib.parse.urlsplit(url)
    if u.scheme!='https' or u.hostname not in ('mmbiz.qpic.cn','mpvideo.qpic.cn') or u.username or u.password:
        raise ValueError('不支持的文章媒体来源')
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    name=name+'-'+core.digest(url)[:10]
    cached=list(folder.glob(name+'.*'))
    cached=[p for p in cached if p.suffix!='.part']
    if cached:return str(cached[0])
    req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Referer':'https://mp.weixin.qq.com/'})
    tmp=folder/(name+'.part')
    with urllib.request.urlopen(req,timeout=45) as response,tmp.open('wb') as out:
        total=0
        while True:
            chunk=response.read(256*1024)
            if not chunk:break
            total+=len(chunk)
            if total>600*1024*1024:raise ValueError('文章附件超过单文件归档上限')
            out.write(chunk)
    with tmp.open('rb') as f:head=f.read(32)
    if head.startswith(b'GIF8'):ext='.gif'
    elif head.startswith(b'\x89PNG'):ext='.png'
    elif head.startswith(b'\xff\xd8\xff'):ext='.jpg'
    elif head.startswith(b'RIFF') and head[8:12]==b'WEBP':ext='.webp'
    elif b'ftyp' in head and video:ext='.mp4'
    else:raise ValueError('附件不是可识别的图片或视频')
    dest=folder/(name+ext);tmp.replace(dest);return str(dest)

def archive(capture, url, folder, cfg=None):
    url=canonical_url(url);folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    title=str(capture.get('title') or '').strip();blocks=capture.get('blocks')
    if not title or not isinstance(blocks,list) or not any(b.get('text') for b in blocks):
        raise ValueError('快照需要文章标题和完整正文块')
    raw_hash=core.digest(capture)
    core.atomic_json(folder/'source-versions'/(raw_hash+'.json'),capture)
    core.atomic_json(folder/'capture.json',capture)
    if capture.get('source_html'):
        (folder/'source-versions'/(raw_hash+'.html.txt')).write_text(capture['source_html'],encoding='utf-8')
    saved=[];tasks=[]
    for i,b in enumerate(blocks):
        b={**b,'block_id':f'b{i+1:03}'};saved.append(b)
        if b.get('type')=='images' or b.get('urls'):
            b['files']=[None]*len(b.get('urls',[]))
            for j,u in enumerate(b.get('urls',[])):tasks.append((b,'files',j,u,f'block-{i+1:03}-{j+1}',False))
        elif b.get('type')=='video':
            tasks.append((b,'file',None,b.get('url'),f'block-{i+1:03}-video',True))
            tasks.append((b,'poster_file',None,b.get('poster'),f'block-{i+1:03}-poster',False))
    extra={}
    tasks += [(extra,'cover_file',None,capture.get('cover'),'cover',False),(extra,'author_avatar_file',None,capture.get('avatar'),'author-avatar',False)]
    errors=[]
    def run(t):
        obj,key,j,u,name,video=t
        return t,checked_asset(u,folder/'assets',name,video)
    groups={}
    for t in tasks:groups.setdefault((t[3],t[5]),[]).append(t)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures={pool.submit(run,group[0]):group for group in groups.values()}
        for f in concurrent.futures.as_completed(futures):
            try:
                _,p=f.result()
                for obj,key,j,u,name,video in futures[f]:
                    if j is None:obj[key]=p
                    else:obj[key][j]=p
            except Exception as e:
                errors.append({'asset':futures[f][0][4],'error':type(e).__name__+': '+str(e)[:120]})
    text='\n\n'.join(str(b['text']) for b in saved if b.get('text'))
    from datetime import datetime
    published=str(capture.get('published') or '')
    m=re.search(r'(\d{4})[年-](\d{1,2})[月-](\d{1,2})',published)
    date=datetime(*map(int,m.groups())).strftime('%Y-%m-%d') if m else None
    identity=core.stable_id({'share_url':url})
    r={'content_id':identity,'platform':'wechat_article','content_type':'article','kind':'文章',
       'original_title':title,'editor_title':title,'original_author':capture.get('account') or capture.get('author') or '作者未知',
       'byline':capture.get('author'),'published_at':date,'collected_at':core.now(),'share_url':url,
       'article_source_html':capture.get('source_html'),'capture_basis':capture.get('capture_basis') or '结构化正文快照',
       'source_response_file':str(folder/'source-response.html.txt') if (folder/'source-response.html.txt').is_file() else None,
       'origins':[{'url':url}],'article_text':text,'article_blocks':saved,'topic':'待整理',
       'summary':next((b['text'] for b in saved if b.get('text')),''),'summary_basis':'原文首段，尚未提炼',
       'points':[],'practice':[],'segments':[],'screenshots':[],**extra,
       'original_file':str(folder/'original.md'),'article_snapshot_file':str(folder/'original.json'),
       'note_file':str(core.ROOT/'学习笔记'/(identity+'.md')),
       'source_sha256':hashlib.sha256(text.encode()).hexdigest(),'processing_errors':errors,'capture_version':VERSION}
    md=['# '+title,'',r['original_author'],'','发布：'+(date or '未知'),'','来源：'+url,'']
    for b in saved:
        md+=['<a id="'+b['block_id']+'"></a>','']
        if b.get('text'):md += [('## ' if b['type']=='heading' else '')+b['text'],'']
        for p in b.get('files',[]):
            if p:md += ['![原配图](<'+str(Path(p).relative_to(folder))+'>)','']
        if b.get('file'):md += ['[内嵌演示视频](<'+str(Path(b['file']).relative_to(folder))+'>)','']
    (folder/'original.md').write_text('\n'.join(md),encoding='utf-8')
    core.atomic_json(folder/'original.json',r)
    assets=[{'file':str(p.relative_to(folder)),'bytes':p.stat().st_size,'sha256':core.file_hash(p)} for p in (folder/'assets').glob('*') if p.suffix!='.part']
    core.atomic_json(folder/'manifest.json',{'source_url':url,'collected_at':r['collected_at'],'assets':assets,'errors':errors})
    if cfg:
        for b in saved:
            b['image_sizes']=[]
            for p in b.get('files',[]):
                if not p:b['image_sizes'].append({});continue
                probe=subprocess.run([cfg['ffprobe'],'-v','error','-show_entries','stream=width,height','-of','json',p],capture_output=True,text=True,timeout=30)
                stream=next(iter(json.loads(probe.stdout).get('streams',[])),{})
                b['image_sizes'].append({key:stream[key] for key in ['width','height'] if key in stream})
        r.update(image_ocr(saved,folder,cfg))
    from article_archive import ensure_exports
    ensure_exports(r)
    return r

def image_ocr(blocks, folder, cfg):
    """Bounded GIF sampling; retain originals and state OCR coverage explicitly."""
    cache_key=core.digest([VERSION,[(b.get('block_id'),[core.file_hash(p) for p in b.get('files',[]) if p]) for b in blocks]])[:16]
    samples=[];frames=folder/('ocr-frames-'+cache_key);frames.mkdir(exist_ok=True)
    for b in blocks:
        for j,path in enumerate(b.get('files',[])):
            if not path:continue
            if Path(path).suffix=='.gif':
                probe=subprocess.run([cfg['ffprobe'],'-v','error','-show_entries','format=duration','-of','json',path],capture_output=True,text=True,timeout=30)
                duration=float(json.loads(probe.stdout).get('format',{}).get('duration') or 0)
                times=sorted(set([0,round(duration/2,2),round(max(0,duration-.1),2)]))
            else:times=[0]
            for n,t in enumerate(times):
                dest=frames/f'{b["block_id"]}-{j+1}-{n}.jpg'
                if not dest.exists():
                    subprocess.run([cfg['ffmpeg'],'-nostdin','-v','error','-ss',str(t),'-i',path,'-frames:v','1','-vf','scale=1280:-2','-q:v','3',str(dest)],capture_output=True,check=True,timeout=60)
                if dest.exists():samples.append((b['block_id'],j,dest,t))
    target=folder/('ocr-'+cache_key+'.json')
    if not target.exists():subprocess.run([cfg['ocr_binary'],str(frames),str(target)],capture_output=True,check=True,timeout=600)
    rows={x['filename']:x for x in json.loads(target.read_text())};screens=[]
    for bid,j,p,t in samples:
        lines=[x['text'] for x in rows.get(p.name,{}).get('observations',[]) if x.get('confidence',0)>=.3]
        if lines:screens.append({'block_id':bid,'image_index':j+1,'gif_sample_seconds':t,'text':lines,'screenshot':str(p)})
    return {'screenshots':screens,'ocr_basis':'Apple Vision 本地识别；静态图整图、GIF 首/中/末三帧抽样，未覆盖所有动画帧；以原配图为准'}
