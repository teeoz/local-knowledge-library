"""Use a separately installed upstream XHS-Downloader, with empty cookie and proxy."""
import asyncio
import contextlib
import io
import json
import os
import sys
from pathlib import Path

async def main(url,dest,repo):
    folder=Path(dest).resolve();folder.mkdir(exist_ok=True)
    sys.path.insert(0,str(Path(repo).resolve()))
    for key in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy'):os.environ.pop(key,None)
    os.chdir(folder)  # Upstream's Volume is confined to this job, never the user's settings.
    with contextlib.redirect_stdout(io.StringIO()):
        from source import XHS
        # Upstream derives VOLUME from its package, so explicitly isolate it.
        import source.application.app as upstream
        upstream.VOLUME=folder/'xhs-state';upstream.VOLUME.mkdir(exist_ok=True)
        async with XHS(work_path=str(folder),folder_name='assets',cookie='',proxy=None,proxy_download=False,
                       timeout=20,max_retry=1,avg_delay=2,record_data=False,image_format='WEBP',
                       download_record=False,author_archive=False,cover_download=False,live_download=True,
                       name_format='作品ID',script_server=False,note_format='') as xhs:
            xhs.manager.request_client.verify=True
            xhs.manager.download_client.verify=True
            rows=await xhs.extract(url,download=True,check_record=False)
    rows=[r for r in rows if isinstance(r,dict) and r.get('作品ID')]
    if not rows:raise RuntimeError('ACCESS_REQUIRED：小红书未返回内容；请保留含 xsec_token 的分享链接或导入本地资料')
    raw=rows[0];files=sorted(str(p.resolve()) for p in (folder/'assets').rglob('*') if p.is_file() and p.suffix.lower() in {'.webp','.png','.jpg','.jpeg','.gif','.mp4','.mov','.m4v','.heic','.avif'})
    meta={'original_title':raw.get('作品标题'),'editor_title':raw.get('作品标题') or raw.get('作品描述','')[:80],
          'original_description':raw.get('作品描述') or '', 'original_author':raw.get('作者昵称'),
          'author_profile_url':raw.get('作者链接'),'platform_video_id':raw['作品ID'],'published_timestamp':raw.get('时间戳'),
          'metrics':{dst:raw.get(src) for dst,src in [('favorite_count','收藏数量'),('like_count','点赞数量'),('share_count','分享数量'),('comment_count','评论数量')]},
          'hashtags':raw.get('作品标签','').split(),'extractor':'XHS-Downloader','public_metadata_status':'ok'}
    (folder/'metadata.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2))
    if not files:raise RuntimeError('DOWNLOAD_FAILED：已取得小红书文案，附件未下载')
    print(json.dumps({'files':files,'metadata':meta,'processing_errors':[]},ensure_ascii=False))

if __name__=='__main__':
    try:asyncio.run(main(*sys.argv[1:4]))
    except Exception as e:
        print(json.dumps({'error':str(e) if isinstance(e,RuntimeError) else 'DOWNLOAD_FAILED：小红书适配器未完成（'+type(e).__name__+'）'},ensure_ascii=False));sys.exit(1)
