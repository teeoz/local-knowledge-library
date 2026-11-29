"""Isolated gallery-dl worker. Never loads user config, auth or shared caches."""
import datetime
import json
import logging
import sys
from pathlib import Path
from gallery_dl import config, job

def plain(value):
    if isinstance(value,(datetime.datetime,datetime.date)):return value.isoformat()
    if isinstance(value,dict):return {k:plain(v) for k,v in value.items() if not k.startswith('_') and k not in ('cookies','cookie','password','token')}
    if isinstance(value,(list,tuple)):return [plain(v) for v in value]
    return value if isinstance(value,(str,int,float,bool,type(None))) else str(value)

def main(url,dest):
    folder=Path(dest).resolve();folder.mkdir(exist_ok=True)
    config.clear()
    config.set(('cache',),'file',str(folder/'gallery-cache.sqlite'))
    for key,value in {'base-directory':str(folder),'directory':['assets'],
                      'filename':'{num:>04}_{filename}.{extension}','cookies':None,'username':None,
                      'password':None,'proxy-env':False,'proxy':None,'retries':1,'timeout':25,
                      'videos':True,'text':True,'skip':True,'write-pages':False,'postprocessors':[]}.items():
        config.set(('extractor',),key,value)
    logging.disable(logging.CRITICAL)
    rows=[];directories=[];failures=[];messages=[]
    class ErrorLog(logging.Handler):
        def emit(self,record):messages.append(record.getMessage())
    logging.disable(logging.NOTSET);handler=ErrorLog(level=logging.ERROR);logging.getLogger().handlers=[handler];logging.getLogger().setLevel(logging.ERROR)
    class Capture(job.DownloadJob):
        def handle_directory(self,data):
            directories.append(plain(data));super().handle_directory(data)
        def handle_url(self,url,data):
            original=plain(data)
            super().handle_url(url,data)
            p=Path(self.pathfmt.path)
            if p.is_file():rows.append({'path':str(p.resolve()),'metadata':original})
            else:failures.append('附件下载失败')
        def handle_queue(self,url,data):
            # A single post may enqueue an unrelated author feed; do not follow it.
            from gallery_dl import extractor
            child=extractor.find(url)
            if child and child.subcategory not in {'user','following','followers','timeline','search','favorite','favorites','bookmarks','tag','hashtag'}:
                super().handle_queue(url,data)
            else:failures.append('附件需要其他适配器，未跟随主页或搜索')
    import contextlib,io
    with contextlib.redirect_stdout(io.StringIO()):
        task=Capture(url);status=task.run()
    if not rows and not any(str(d.get('text') or (d.get('status') or {}).get('text') or d.get('content') or d.get('description') or d.get('caption') or '').strip() for d in directories):
        from ytdlp_adapter import classify_error
        message=' '.join(messages)
        if message:raise RuntimeError(classify_error(message))
        raise RuntimeError('NO_CONTENT：未取得图文附件；网址可能失效或需要验证')
    raw=rows[0]['metadata'] if rows else directories[0];post=raw.get('status') or raw.get('post') or raw
    user=raw.get('user') or post.get('user') or {}
    if not isinstance(user,dict):user={}
    from bs4 import BeautifulSoup
    desc=post.get('text') or raw.get('description') or raw.get('caption') or raw.get('content') or ''
    if isinstance(desc,dict):desc=desc.get('text') or ''
    desc=BeautifulSoup(str(desc),'html.parser').get_text('\n',strip=True)
    meta={'original_title':post.get('title') or raw.get('title'),'editor_title':post.get('title') or desc[:80] or '图文资料',
          'original_author':user.get('screen_name') or user.get('name') or user.get('username') or raw.get('author'),
          'author_profile_url':user.get('url'),'original_description':desc,
          'platform_video_id':str(post.get('id') or raw.get('tweet_id') or raw.get('post_id') or raw.get('id') or ''),
          'published_at':plain(post.get('date') or post.get('created_at') or raw.get('date')),
          'metrics':{'like_count':post.get('attitudes_count') or raw.get('favorite_count'),
                     'share_count':post.get('reposts_count') or raw.get('retweet_count'),
                     'comment_count':post.get('comments_count') or raw.get('reply_count')},
          'extractor':'gallery-dl','public_metadata_status':'ok'}
    # Original JSON is local evidence. Signed attachment URLs never enter task errors.
    (folder/'gallery-source.json').write_text(json.dumps({'files':rows,'posts':directories},ensure_ascii=False,indent=2))
    print(json.dumps({'files':[x['path'] for x in rows],'metadata':meta,'processing_errors':failures+(['平台返回部分错误'] if status else [])},ensure_ascii=False))

if __name__=='__main__':
    try:main(*sys.argv[1:3])
    except Exception as e:
        print(json.dumps({'error':str(e) if isinstance(e,RuntimeError) else 'DOWNLOAD_FAILED：图文提取未完成'},ensure_ascii=False));sys.exit(1)
