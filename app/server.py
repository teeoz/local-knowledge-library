import argparse
import hashlib
import json
import mimetypes
import os
import re
import secrets
import signal
import socket
import sys
import threading
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import core,pipeline,ai_handoff,ai_learning,authors,source_metadata
import updater

TOKEN=secrets.token_urlsafe(32)
ASSETS={}
ASSET_LOCK=threading.RLock()
PORT=8766
UPDATE_STOP=threading.Event()
SERVER=None


def refresh_assets():
    global ASSETS
    with ASSET_LOCK:
        ASSETS={hashlib.sha256(p.encode()).hexdigest()[:32]:p for p in core.asset_paths()}


def asset_url(path):
    if not path:return None
    key=hashlib.sha256(str(Path(path).resolve()).encode()).hexdigest()[:32]
    return '/asset/'+key


def decorate(r):
    r=source_metadata.normalize(r)
    r['creator']=authors.identity(r)
    r['creator']['avatar_url']=asset_url(r['creator'].pop('avatar_file',None))
    r['media_url']=asset_url(r.get('media_file'))
    r['source_document_url']=asset_url(r.get('source_document_file'))
    r['segments']=[{**s,'media_url':asset_url(s.get('media_file') or r.get('media_file'))} for s in r.get('segments',[])]
    r['cover_url']=asset_url(r.get('cover_file'))
    r['author_avatar_url']=asset_url(r.get('author_avatar_file'))
    r['gallery_urls']=[asset_url(p) for p in r.get('gallery_files',[])]
    r['screenshots']=[{**s,'url':asset_url(s.get('screenshot')),'media_url':asset_url(s.get('media_file'))} for s in r.get('screenshots',[])]
    r['evidence']=[{**e,'asset_url':asset_url(e.get('asset')),'media_url':asset_url(e.get('asset') if e.get('kind')=='speech' else next((x.get('media_file') for x in r.get('screenshots',[]) if x.get('screenshot')==e.get('asset')),None))} for e in r.get('evidence',[])]
    r['note_url']=asset_url(r.get('note_file'))
    r['original_url']=asset_url(r.get('original_file'))
    r['offline_url']='/article/'+r['id']+'/article.html' if r.get('offline_html_file') else None
    r['archive_url']=asset_url(r.get('archive_zip_file'))
    r['article_blocks']=[{**b,'image_urls':[asset_url(p) for p in b.get('files',[])],
                         'media_url':asset_url(b.get('file')),'poster_url':asset_url(b.get('poster_file'))} for b in r.get('article_blocks',[])]
    return r


class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def handle(self):
        try:super().handle()
        except (BrokenPipeError,ConnectionResetError):pass
    def log_message(self,fmt,*args):
        # Avoid logging media paths or request bodies.
        if args and str(args[1] if len(args)>1 else '').startswith('5'):
            print(fmt%args,file=sys.stderr)
    def common(self,ctype,length):
        self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(length))
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
    def response(self,status,value):
        data=core.dump(value).encode();self.send_response(status);self.common('application/json; charset=utf-8',len(data));self.end_headers();self.wfile.write(data)
    def check_host(self):
        return self.headers.get('Host') in [f'127.0.0.1:{PORT}',f'localhost:{PORT}']
    def do_GET(self):
        if not self.check_host():return self.response(403,{'error':'仅允许本机访问'})
        try:
            if self.path.startswith('/api/update') or self.path.startswith('/api/health'):self.get()
            else:
                with core.operation('网页读取'):self.get()
        except (KeyError,ValueError) as e:self.response(404 if isinstance(e,KeyError) else 400,{'error':str(e)})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.response(500,{'error':'请求未完成：'+type(e).__name__})
    def get(self):
        u=urllib.parse.urlsplit(self.path);q=urllib.parse.parse_qs(u.query)
        val=lambda k,d='':q.get(k,[d])[0]
        if u.path=='/':
            html=(core.APP_ROOT/'app/index.html').read_text().replace('__TOKEN__',TOKEN).encode()
            self.send_response(200);self.common('text/html; charset=utf-8',len(html))
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers();self.wfile.write(html)
        elif u.path=='/api/stats':self.response(200,core.stats())
        elif u.path in ['/app/ai_learning_ui.js','/app/ai_learning.css']:
            data=(core.APP_ROOT/'app'/Path(u.path).name).read_bytes()
            self.send_response(200);self.common('text/javascript; charset=utf-8' if u.path.endswith('.js') else 'text/css; charset=utf-8',len(data));self.end_headers();self.wfile.write(data)
        elif u.path=='/api/search':
            result=core.search(val('q'),val('limit',24),val('topic'),val('platform'),val('author'),val('mode','content'),val('offset',0),
                               study_status=val('study_status'),tag=val('tag'),notes=val('notes'),content_type=val('content_type'))
            for item in result['items']:
                with core.connection() as c:
                    r=c.execute('SELECT record FROM contents WHERE id=?',(item['id'],)).fetchone()
                item['cover_url']=asset_url(json.loads(r[0]).get('cover_file'))
            self.response(200,result)
        elif u.path=='/api/content':self.response(200,decorate(core.get_content(val('id'))))
        elif u.path=='/api/clips':
            import clips
            self.response(200,clips.list_for(val('id'),val('offset',0),val('limit',50)))
        elif u.path=='/api/author':
            result=authors.group(core,val('key'),val('offset',0),val('limit',24))
            result['author']['avatar_url']=asset_url(result['author'].pop('avatar_file',None))
            for item in result['items']:item['cover_url']=asset_url(item.pop('cover_file',None))
            self.response(200,result)
        elif u.path=='/api/ai/status':self.response(200,ai_learning.manager().status(val('refresh')=='1'))
        elif u.path=='/api/ai/history':self.response(200,ai_learning.manager().history(val('id')))
        elif u.path=='/api/ai/task':self.response(200,ai_learning.manager().get(val('id')))
        elif u.path=='/api/jobs':self.response(200,{'jobs':pipeline.jobs()})
        elif u.path=='/api/capabilities':
            from platforms import capabilities
            self.response(200,{'platforms':capabilities(pipeline.config())})
        elif u.path=='/api/health':self.response(200,{'ok':True,'service':'local-video-kb','version':3,'library_id':core.LIBRARY_ID,'app_version':updater.current_version()})
        elif u.path=='/api/update/status':self.response(200,updater.status())
        elif u.path=='/api/ai-handoff/file':
            name=val('name')
            path=ai_handoff.exported_file(val('id'),val('version'),name)
            self.send_file(path,download_name=('AI资料包.zip' if name=='bundle.zip' else 'AI完整资料.md'))
        elif u.path=='/api/ai-handoff/media':
            path=ai_handoff.exported_media(val('id'),val('version'),val('asset'))
            self.send_file(path,download_name=path.name)
        elif u.path.startswith('/asset/'):
            key=u.path.split('/')[-1]
            if key not in ASSETS:refresh_assets()
            p=ASSETS.get(key)
            if not p or not Path(p).is_file():raise KeyError('文件不存在')
            self.send_file(Path(p))
        elif u.path.startswith('/article/'):
            parts=u.path.split('/',3)
            if len(parts)!=4:raise KeyError('文章档案不存在')
            r=core.get_content(parts[2]);folder=Path(r.get('offline_html_file') or '').parent.resolve()
            path=(folder/urllib.parse.unquote(parts[3])).resolve()
            if not folder.is_relative_to(core.ROOT/'文章档案') or not path.is_relative_to(folder) or str(path) not in core.asset_paths():raise KeyError('文章附件不存在')
            self.send_file(path)
        elif u.path=='/favicon.ico':self.send_response(204);self.common('image/x-icon',0);self.end_headers()
        else:self.response(404,{'error':'页面不存在'})
    def send_file(self,path,download_name=None):
        size=path.stat().st_size;start=0;end=max(0,size-1);partial=False
        header=self.headers.get('Range')
        if header:
            m=re.fullmatch(r'bytes=(\d*)-(\d*)',header)
            if not m or not any(m.groups()):
                self.send_response(416);self.send_header('Content-Range',f'bytes */{size}');self.common('text/plain',0);self.end_headers();return
            if not m.group(1):
                n=int(m.group(2));start=max(0,size-n)
            else:
                start=int(m.group(1));end=min(size-1,int(m.group(2))) if m.group(2) else size-1
            if start>=size or end<start:
                self.send_response(416);self.send_header('Content-Range',f'bytes */{size}');self.common('text/plain',0);self.end_headers();return
            partial=True
        length=end-start+1 if size else 0
        self.send_response(206 if partial else 200)
        ctype=mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
        if path.suffix=='.md':ctype='text/plain; charset=utf-8'
        self.common(ctype,length);self.send_header('Accept-Ranges','bytes')
        if download_name:self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+urllib.parse.quote(download_name))
        if path.suffix=='.html':
            self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if partial:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        self.end_headers()
        with path.open('rb') as f:
            f.seek(start)
            while length:
                b=f.read(min(256*1024,length))
                if not b:break
                self.wfile.write(b);length-=len(b)
    def do_POST(self):
        if not self.check_host() or self.headers.get('X-KB-Token')!=TOKEN:
            return self.response(403,{'error':'请从本地知识库页面执行操作'})
        origin=self.headers.get('Origin')
        if origin and origin not in [f'http://127.0.0.1:{PORT}',f'http://localhost:{PORT}']:
            return self.response(403,{'error':'来源不匹配'})
        try:
            if self.path.startswith('/api/update/'):self.post()
            else:
                with core.operation('网页操作'):self.post()
        except (ValueError,KeyError) as e:self.response(400,{'error':str(e)})
        except RuntimeError as e:self.response(409,{'error':str(e)})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.response(500,{'error':'操作未完成：'+type(e).__name__})
    def post(self):
        path=urllib.parse.urlsplit(self.path).path
        length=int(self.headers.get('Content-Length','0'))
        if path=='/api/upload':
            if length<=0 or length>2*1024**3:raise ValueError('单个文件需小于 2 GB')
            name=Path(urllib.parse.unquote(self.headers.get('X-Filename','video.mp4'))).name
            if Path(name).suffix.lower() not in pipeline.SUPPORTED:raise ValueError('文件格式不支持')
            folder=core.ROOT/'inbox';target=folder/(uuid.uuid4().hex[:10]+'_'+name)
            tmp=target.with_suffix(target.suffix+'.upload')
            remaining=length
            try:
                with tmp.open('wb') as f:
                    while remaining:
                        chunk=self.rfile.read(min(1024*1024,remaining))
                        if not chunk:raise ValueError('文件上传中断')
                        f.write(chunk);remaining-=len(chunk)
                tmp.replace(target)
            finally:tmp.unlink(missing_ok=True)
            result=pipeline.enqueue([str(target)]);pipeline.kick();return self.response(200,{'results':result})
        if length>2*1024*1024:raise ValueError('请求过大')
        data=json.loads(self.rfile.read(length) or b'{}')
        if path=='/api/update/heartbeat':
            updater.heartbeat(data['client'],data['dirty']);self.response(200,{'ok':True})
        elif path=='/api/update/configure':self.response(200,updater.configure(data['mode']))
        elif path=='/api/update/request':self.response(200,updater.request(data['action']))
        elif path=='/api/update/shutdown':
            self.response(200,{'ok':True});threading.Thread(target=SERVER.shutdown,daemon=True).start()
        elif path=='/api/edit':self.response(200,core.save_edit(data['id'],data['edit'],data['revision']))
        elif path=='/api/clips':
            import clips
            self.response(200,clips.save(data['id'],data['start'],data['end'],data.get('label',''),data.get('note','')))
        elif path=='/api/ai/settings':self.response(200,ai_learning.manager().configure(data.get('enabled')))
        elif path=='/api/ai/start':self.response(200,ai_learning.manager().start(data['id'],data.get('kind','notes'),data.get('question','')))
        elif path=='/api/ai/cancel':self.response(200,ai_learning.manager().cancel(data['id']))
        elif path=='/api/ai/save':self.response(200,ai_learning.manager().save(data['id']))
        elif path=='/api/ai-handoff':
            r=core.get_content(data['id'])
            if 'draft' in data and data.get('revision')!=r.get('revision',0):
                raise RuntimeError('笔记已在另一窗口更新，请刷新资料后再导出草稿')
            include_media=data.get('include_media',False)
            if not isinstance(include_media,bool):raise ValueError('原媒体选项无效')
            result=ai_handoff.materialize(r,draft=data.get('draft'),include_media=include_media,base_url=f'http://127.0.0.1:{PORT}')
            if data.get('zip'):ai_handoff.make_zip(result)
            result=ai_handoff.public_result(result)
            query=urllib.parse.urlencode({'id':r['id'],'version':result['version']})
            result['markdown_url']='/api/ai-handoff/file?'+query+'&name=content.md'
            result['zip_url']='/api/ai-handoff/file?'+query+'&name=bundle.zip' if data.get('zip') else None
            result['media_downloads']=[{'label':a.get('label','原媒体'),'filename':a['filename'],
                                       'bytes':a['bytes'],'url':'/api/ai-handoff/media?'+query+'&'+urllib.parse.urlencode({'asset':a['path']})}
                                      for a in result['manifest']['assets'] if a['role']=='original_media' and a['available']]
            self.response(200,result)
        elif path=='/api/analyze-video':
            from shot_analysis import prepare
            result=prepare(data['id'],data.get('start',0),data.get('end'),data.get('max_shots',120))
            result['prompt']='请分析这份已归档视频，先读 '+result['index']+'，再按问题查看少量镜头文件与关键帧，结合已有文字证据。画面观察、制作假设与复刻建议分开；不要声称恢复了原提示词或原模型。需要观察运动或音效时回看相应原片。'
            self.response(200,result)
        elif path=='/api/import':
            inputs=data.get('inputs',[])
            if not isinstance(inputs,list) or len(inputs)>200:raise ValueError('每次最多 200 个输入')
            result=pipeline.enqueue(inputs);pipeline.kick();self.response(200,{'results':result})
        elif path=='/api/retry':pipeline.retry(data['id']);pipeline.kick();self.response(200,{'ok':True})
        elif path=='/api/reindex':
            result=core.rebuild();refresh_assets();self.response(200,result)
        else:self.response(404,{'error':'操作不存在'})


def main():
    global PORT,SERVER
    parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=8766)
    args=parser.parse_args();PORT=args.port
    core.init();pipeline.config();pipeline.recover();ai_learning.manager().recover();refresh_assets()
    srv=ThreadingHTTPServer(('127.0.0.1',PORT),Handler)
    SERVER=srv
    core.atomic_json(core.DATA/'server-control.json',{'token':TOKEN})
    if os.name!='nt':(core.DATA/'server-control.json').chmod(0o600)
    core.atomic_json(core.DATA/'server.json',{'pid':os.getpid(),'port':PORT,'library_id':core.LIBRARY_ID,'app_root':str(core.APP_ROOT),'url':f'http://127.0.0.1:{PORT}/'})
    print(f'Local knowledge library: http://127.0.0.1:{PORT}/',flush=True)
    pipeline.kick()
    updater.background(UPDATE_STOP)
    def stop(signum, frame):
        ai_learning.manager().shutdown()
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,stop)
    try:srv.serve_forever()
    except KeyboardInterrupt:pass
    finally:UPDATE_STOP.set();ai_learning.manager().shutdown();srv.server_close()

if __name__=='__main__':main()
