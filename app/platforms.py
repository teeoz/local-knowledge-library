"""Routing is separate from the upstream downloaders and their changing support."""
import re
import urllib.parse as U
from pathlib import Path

MEDIA={'.mp4','.mov','.mkv','.webm','.m4v','.avi','.mp3','.wav','.m4a','.flac','.aac','.ogg','.opus'}
DOCUMENTS={'.html','.htm','.md','.txt','.pdf','.kb.json'}
IMAGES={'.jpg','.jpeg','.png','.webp','.gif','.heic','.avif','.tif','.tiff'}
SUPPORTED=MEDIA|DOCUMENTS|IMAGES|{'.json'}
PLATFORMS=[
 ('wechat_channels','微信视频号',['weixin.qq.com','channels.weixin.qq.com'],'wechat','video','已实测'),
 ('wechat_article','微信公众号',['mp.weixin.qq.com'],'wechat_article','article','已实测'),
 ('bilibili','B站',['bilibili.com','b23.tv'],'ytdlp','video','已实测'),
 ('youtube','YouTube',['youtube.com','youtu.be'],'ytdlp','video','已接入，需逐链接验证'),
 ('vimeo','Vimeo',['vimeo.com'],'ytdlp','video','已接入，需逐链接验证'),
 ('dailymotion','Dailymotion',['dailymotion.com','dai.ly'],'ytdlp','video','已接入，需逐链接验证'),
 ('tiktok','TikTok',['tiktok.com'],'ytdlp','video','公开视频样本已实测；需逐链接验证'),
 ('instagram','Instagram',['instagram.com'],'gallery','gallery','已接入，可能需要登录'),
 ('twitter','X / Twitter',['x.com','twitter.com','t.co'],'gallery','gallery','已接入，可能需要登录'),
 ('facebook','Facebook',['facebook.com','fb.watch'],'ytdlp','video','已接入，可能需要登录'),
 ('twitch','Twitch',['twitch.tv'],'ytdlp','video','已接入，需逐链接验证'),
 ('reddit','Reddit',['reddit.com','redd.it'],'gallery','gallery','已接入，需逐链接验证'),
 ('weibo','微博',['weibo.com','weibo.cn'],'gallery','gallery','已接入，可能需要登录'),
 ('xiaohongshu','小红书',['xiaohongshu.com','rednote.com','xhslink.com','xhslink.cn'],'xhs','gallery','独立适配器，需逐链接验证'),
 ('douyin','抖音',['douyin.com','iesdouyin.com'],'ytdlp','video','临时访客解析与分享页备用；需逐链接验证'),
 ('acfun','AcFun',['acfun.cn'],'ytdlp','video','已接入，需逐链接验证'),
 ('youku','优酷',['youku.com'],'ytdlp','video','已接入，仅公开非 DRM 内容'),
 ('iqiyi','爱奇艺',['iqiyi.com'],'ytdlp','video','已接入，仅公开非 DRM 内容'),
 ('kuaishou','快手',['kuaishou.com','gifshow.com'],'unavailable','video','暂无可靠免登录适配器；支持本地导入'),
 ('wikimedia','Wikimedia Commons',['commons.wikimedia.org'],'gallery','gallery','已接入，需逐链接验证'),
 ('imgur','Imgur',['imgur.com'],'gallery','gallery','已接入，需逐链接验证'),
 ('flickr','Flickr',['flickr.com'],'gallery','gallery','已接入，需逐链接验证'),
 ('web_video','其他公开视频',[],'ytdlp','video','通用提取器；需逐链接验证'),
 ('web','网页文章',[],'article','article','正文提取与附件归档'),
 ('local','本地文件',[],'local','auto','音视频、图片、HTML、Markdown、PDF、资料清单'),
]
TRACKING={'spm_id_from','vd_source','trackid','fbclid','gclid','igsh','igshid','si','feature','scene','share_source','share_medium','share_plat','share_session_id'}

def match_host(host,domains):
    return any(host==d or host.endswith('.'+d) for d in domains)

def platform_for(url):
    host=(U.urlsplit(url).hostname or '').lower()
    return next((p[0] for p in PLATFORMS if match_host(host,p[2])),'web')

def strategy(platform):
    return next((p[3] for p in PLATFORMS if p[0]==platform),'article')

def detect(raw):
    if not isinstance(raw,str):raise ValueError('输入需为链接或文件路径')
    raw=raw.strip().strip('"').strip("'")
    # Accept pasted social share copy without inventing an ID.
    if not raw.startswith(('https://','http://','file://')) and 'https://' in raw:
        raw=re.search(r'https://[^\s<>"\\]+',raw).group().rstrip('，。；！）)')
    if raw.startswith('file://'):raw=U.unquote(U.urlsplit(raw).path)
    if not raw.startswith(('https://','http://')):
        p=Path(raw).expanduser().resolve()
        if not p.is_file() or p.suffix.lower() not in SUPPORTED:raise ValueError('本地文件不存在或格式不支持')
        return 'local',str(p)
    u=U.urlsplit(raw)
    if u.scheme!='https' or u.username or u.password or u.port not in (None,443):raise ValueError('请使用 HTTPS 公开内容链接')
    platform=platform_for(raw);host=(u.hostname or '').lower()
    if platform=='web' and Path(u.path).suffix.lower() in MEDIA:platform='web_video'
    if platform=='wechat_article':
        from articles import canonical_url
        return platform,canonical_url(raw)
    if platform=='wechat_channels':
        ident=u.path.strip('/').split('/')[-1] if host=='weixin.qq.com' and re.fullmatch('/sph/[A-Za-z0-9]+/?',u.path) else U.parse_qs(u.query).get('id',[''])[0]
        if not re.fullmatch('[A-Za-z0-9]{1,200}',ident):raise ValueError('请提供视频号单条分享链接')
        return platform,'https://weixin.qq.com/sph/'+ident
    if platform=='youtube':
        ident=u.path.strip('/').split('/')[0] if host=='youtu.be' else U.parse_qs(u.query).get('v',[''])[0] or (u.path.split('/')[2] if u.path.startswith(('/shorts/','/live/')) else '')
        if not re.fullmatch('[A-Za-z0-9_-]{11}',ident):raise ValueError('请提供单个 YouTube 视频链接')
        return platform,'https://www.youtube.com/watch?v='+ident
    if platform=='bilibili' and host!='b23.tv':
        m=re.search(r'/video/(BV[A-Za-z0-9]+|av\d+)',u.path)
        if not m:raise ValueError('请提供单个 B站视频链接')
        page=int(U.parse_qs(u.query).get('p',['1'])[0])
        if page<1:raise ValueError('分 P 编号无效')
        return platform,'https://www.bilibili.com/video/'+m[1]+'/?p='+str(page)
    # Refuse author feeds and collections: an import represents one source item.
    if platform=='instagram' and not re.match(r'^/(p|reel|reels|tv)/[^/]+',u.path):raise ValueError('请提供单条 Instagram 帖子或 Reel')
    if platform=='twitter' and host!='t.co' and not re.search(r'/status/\d+',u.path):raise ValueError('请提供单条 X 帖子')
    if platform=='reddit' and host!='redd.it' and '/comments/' not in u.path:raise ValueError('请提供单条 Reddit 帖子')
    if platform=='xiaohongshu' and 'xhslink' not in host and not re.search(r'/(explore|discovery/item)/[a-f0-9]+',u.path):raise ValueError('请提供单条小红书笔记链接')
    if platform=='weibo' and not (re.search(r'/(\d+/[A-Za-z0-9]+|detail/\d+|status/[A-Za-z0-9]+)',u.path) or '/tv/show/' in u.path):raise ValueError('请提供单条微博链接')
    if platform=='weibo' and '/tv/show/' in u.path:platform='web_video'
    if platform=='tiktok' and host not in ('vm.tiktok.com','vt.tiktok.com') and '/video/' not in u.path and '/photo/' not in u.path and not u.path.startswith('/t/'):raise ValueError('请提供单条 TikTok 内容链接')
    if platform=='twitch' and not ('/videos/' in u.path or '/clip/' in u.path or host=='clips.twitch.tv'):raise ValueError('请提供 Twitch 回放或片段链接')
    if platform=='facebook' and not (any(x in u.path for x in ('/videos/','/watch','/reel/','/story.php')) or host=='fb.watch' or U.parse_qs(u.query).get('v')):raise ValueError('请提供单个 Facebook 视频链接')
    if platform=='douyin' and host not in ('v.douyin.com',) and not re.search(r'/(video|note)/\d+',u.path) and not re.fullmatch(r'\d+',U.parse_qs(u.query).get('modal_id',[''])[0]):raise ValueError('请提供单条抖音作品链接')
    if platform=='dailymotion' and host!='dai.ly' and '/video/' not in u.path and not U.parse_qs(u.query).get('video'):raise ValueError('请提供单个 Dailymotion 视频链接')
    if platform=='acfun' and '/v/ac' not in u.path:raise ValueError('请提供单个 AcFun 视频链接')
    if platform=='wikimedia' and not u.path.startswith('/wiki/File:'):raise ValueError('请提供 Wikimedia 单个文件页面')
    if platform=='flickr' and not re.search(r'/photos/[^/]+/\d+',u.path):raise ValueError('请提供单张 Flickr 图片页面')
    if platform=='imgur' and not re.search(r'^/(?:a/|gallery/)?[A-Za-z0-9]+/?$',u.path):raise ValueError('请提供单条 Imgur 作品或图集')
    if platform=='vimeo' and not re.search(r'/\d+',u.path):raise ValueError('请提供单个 Vimeo 视频链接')
    if platform=='web':
        try:
            from yt_dlp.extractor import gen_extractor_classes
            extractor=next((c for c in gen_extractor_classes() if c.IE_NAME!='generic' and c.suitable(raw)),None)
            if extractor:platform='web_video'
        except ImportError:pass
    q=[(k,v) for k,v in U.parse_qsl(u.query,keep_blank_values=True) if k.lower() not in TRACKING and not k.lower().startswith('utm_')]
    # Retain xsec_token and share parameters needed to retrieve the actual source.
    return platform,U.urlunsplit(('https',host,u.path,U.urlencode(q),''))

def identity(url):
    platform=platform_for(url)
    if platform=='xiaohongshu':
        m=re.search(r'/(?:explore|discovery/item)/([a-f0-9]+)',U.urlsplit(url).path)
        if m:return 'xiaohongshu:'+m[1]
    if platform=='twitter':
        m=re.search(r'/status/(\d+)',U.urlsplit(url).path)
        if m:return 'twitter:'+m[1]
    return url

def capabilities(cfg):
    return [{'id':p[0],'name':p[1],'engine':p[3],'type':p[4],'status':p[5],
             'configured':bool(cfg.get('xhs_python') and cfg.get('xhs_repo')) if p[3]=='xhs' else p[3]!='unavailable'} for p in PLATFORMS]
