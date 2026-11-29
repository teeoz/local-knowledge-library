"""Single-item yt-dlp worker; explicit config, no inherited sessions or secrets."""
import json,sys
from pathlib import Path
import yt_dlp
from bilibili_metadata import public_metadata
from source_metadata import from_ytdlp, normalize
from platforms import platform_for

class Quiet:
    def debug(self,msg):pass
    def info(self,msg):pass
    def warning(self,msg):pass
    def error(self,msg):pass

def options(folder,ffmpeg):
    return {'outtmpl':str(folder/'source.%(ext)s'),'noplaylist':True,'quiet':True,'no_warnings':True,
            'format':'bv*[height<=1080][vcodec^=avc]+ba[acodec^=mp4a]/b[height<=1080][vcodec^=avc]/bv*[height<=1080]+ba/b[height<=1080]/b',
            'merge_output_format':'mp4',
            'ffmpeg_location':str(Path(ffmpeg).parent),'retries':1,'fragment_retries':1,'socket_timeout':25,
            'proxy':'','cachedir':False,'source_address':'0.0.0.0','js_runtimes':{'node':{}},'remote_components':[],
            'logger':Quiet(),'writedescription':False,'writeinfojson':False}

def classify_error(error):
    text=str(error).lower()
    for code,terms,message in [
      ('ACCESS_REQUIRED',['login','log in','sign in','cookies','captcha','403','429','verify','private','age-restricted'],'网站要求登录、验证或限制访问；可导入本地副本'),
      ('UNSUPPORTED',['unsupported url','no video formats','no video found'],'未找到可下载媒体或网址暂不支持'),
      ('UNAVAILABLE',['404','removed','not available','unavailable','deleted'],'原内容已删除、不可用或有地区限制'),
      ('NETWORK',['timed out','timeout','connection','resolve','network','ssl'],'连接原网站失败，可稍后重试'),
      ('DEPENDENCY_MISSING',['ffmpeg','javascript','js runtime'],'下载所需的本地依赖不可用')]:
        if any(t in text for t in terms):return code+'：'+message
    return 'DOWNLOAD_FAILED：下载未完成；已保留取得的原始信息'

def main(url,dest,ffmpeg):
    folder=Path(dest);folder.mkdir(exist_ok=True)
    from urllib.parse import urlsplit,parse_qs
    host=(urlsplit(url).hostname or '').lower()
    # Metadata failure must not block a working video extractor.
    public={}
    if host.endswith('bilibili.com'):
        try:public=public_metadata(url)
        except Exception:pass
    if public:(folder/'metadata.json').write_text(json.dumps(public,ensure_ascii=False,indent=2))
    platform=platform_for(url)
    extract_url=url
    if platform=='douyin':
        from douyin_adapter import canonical_video_url
        extract_url=canonical_video_url(url)
    with yt_dlp.YoutubeDL(options(folder,ffmpeg)) as y:
        if platform=='douyin':
            from douyin_ytdlp import DouyinIE
            y.add_info_extractor(DouyinIE(y))
        info=y.extract_info(extract_url,download=False)
        if not info:raise RuntimeError('UNAVAILABLE：未取得媒体信息')
        if info.get('_type') in ('playlist','multi_video') or info.get('entries') is not None:raise RuntimeError('UNSUPPORTED：仅接受单条内容，不下载主页或合集')
        if info.get('is_live'):raise RuntimeError('UNSUPPORTED：当前只归档已结束的视频和片段')
        if info.get('has_drm'):raise RuntimeError('UNSUPPORTED：此媒体含 DRM，不能归档')
        resolved=info.get('webpage_url') or ''
        if not public and platform_for(resolved)=='bilibili':
            try:public=public_metadata(resolved)
            except Exception:pass
        ident=str(info.get('id') or '')
        if info.get('extractor_key')=='Generic':
            import hashlib
            ident='url:'+hashlib.sha256(url.encode()).hexdigest()
        if host.endswith('bilibili.com') and 'p' in parse_qs(urlsplit(url).query):ident+=':p='+parse_qs(urlsplit(url).query)['p'][0]
        meta=from_ytdlp(info,platform)
        meta.update(info.pop('_kb_source_metadata',{}) or {})
        meta.update({'platform_video_id':ident,'submitted_source_url':url})
        if info.get('extractor_key')=='Generic':
            meta['original_title']=None;meta['published_timestamp']=None;meta['published_date']=None
            meta['title_basis']='仅提取到资源文件名，独立原标题未知'
        from captions import capture
        meta['platform_captions']=capture(info,folder)
        meta.update(public);meta=normalize(meta);(folder/'metadata.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2))
        y.process_ie_result(info,download=True)
    media={'.mp4','.mkv','.webm','.mov','.m4v','.mp3','.m4a','.opus','.ogg','.wav','.flac'}
    paths=[p for p in folder.glob('source.*') if p.suffix.lower() in media and p.stat().st_size>0]
    if not paths:raise RuntimeError('DOWNLOAD_FAILED：未取得媒体文件')
    path=max(paths,key=lambda p:p.stat().st_size)
    print(json.dumps({'path':str(path.resolve()),'metadata':meta},ensure_ascii=False))

if __name__=='__main__':
    try:main(*sys.argv[1:4])
    except Exception as e:
        if platform_for(sys.argv[1])=='douyin':
            try:
                from douyin_adapter import download
                print(json.dumps(download(sys.argv[1],Path(sys.argv[2]),sys.argv[3]),ensure_ascii=False))
                sys.exit(0)
            except Exception as fallback:
                e=fallback
        error=str(e) if isinstance(e,RuntimeError) else classify_error(e)
        print(json.dumps({'error':error},ensure_ascii=False));sys.exit(1)
