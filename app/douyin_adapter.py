"""Bounded public mobile-share fallback. No browser sessions or challenge execution."""
import json
import re
import urllib.parse as U
from safe_net import fetch
from source_metadata import normalize, public_url

MOBILE_UA = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) '
             'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1')


def find_item(value, ident):
    # SSR schemas vary; accept only the requested video, never the first recommendation.
    if isinstance(value, dict):
        if str(value.get('aweme_id') or '') == ident and isinstance(value.get('video'), dict):
            return value
        for item in value.values():
            found = find_item(item, ident)
            if found: return found
    elif isinstance(value, list):
        for item in value:
            found = find_item(item, ident)
            if found: return found
    return None


def parse_page(source, ident):
    match = re.search(r'(?:window\.)?_ROUTER_DATA\s*=\s*', source)
    if not match:
        raise RuntimeError('ACCESS_REQUIRED：抖音分享页未提供公开视频数据')
    try:
        value, _ = json.JSONDecoder().raw_decode(source[match.end():])
    except (ValueError, RecursionError):
        raise RuntimeError('METADATA_FAILED：抖音分享页数据格式已变化') from None
    item = find_item(value, ident)
    if not item:
        raise RuntimeError('ACCESS_REQUIRED：抖音分享页未返回此作品的媒体信息')
    return item_metadata(item, ident), media_urls(item)


def item_metadata(item, ident):
    author, video = item.get('author') or {}, item.get('video') or {}
    author_id = author.get('sec_uid')
    profile = 'https://www.douyin.com/user/' + author_id if isinstance(author_id, str) and re.fullmatch(r'[A-Za-z0-9_-]+', author_id) else None
    description = item.get('desc') or ''
    # desc is the publishing caption, not an independent title.
    meta = normalize({'original_title': item.get('title') or None,
        'editor_title': item.get('title') or description[:100] or '抖音视频',
        'original_author': author.get('nickname'), 'original_description': description,
        'original_summary': item.get('summary') or None,
        'author_platform_id': author_id or str(author.get('uid') or '') or None,
        'author_profile_url': profile, 'published_timestamp': item.get('create_time'),
        'platform_video_id': ident, 'resolved_source_url': 'https://www.douyin.com/video/' + ident,
        'public_metadata_status': 'ok', 'extractor': 'DouyinPublicShare',
        'metrics': {k: (item.get('statistics') or {}).get(v) for k,v in {
            'view_count':'play_count','like_count':'digg_count','comment_count':'comment_count','share_count':'share_count'}.items()},
        'original_title_basis': '分享页独立标题字段；未提供时仅以发布文案生成整理标题'})
    for obj, key in [(video.get('origin_cover') or video.get('cover'), 'cover_source_url'),
                     (author.get('avatar_larger') or author.get('avatar_thumb'), 'author_avatar_source_url')]:
        if isinstance(obj, dict):
            meta[key] = next((public_url(u) for u in obj.get('url_list', []) if public_url(u)), None)
    return meta


def media_urls(item):
    video = item.get('video') or {}
    formats = []
    for variant in video.get('bit_rate') or []:
        address = variant.get('play_addr') or {}
        urls = address.get('url_list') or []
        if urls:
            formats.append({'urls': urls, 'width': address.get('width'), 'height': address.get('height')})
    address = video.get('play_addr') or {}
    if address.get('url_list'):
        formats.append({'urls': address['url_list'], 'width': video.get('width'), 'height': video.get('height')})
    urls = list(dict.fromkeys(public_url(u) for f in sorted(formats, key=lambda x:x.get('height') or 0, reverse=True)
                             for u in f['urls'] if public_url(u)))[:3]
    if not urls:
        raise RuntimeError('UNSUPPORTED：抖音作品没有公开可下载视频地址')
    return urls


def canonical_video_url(url):
    parsed = U.urlsplit(url)
    match = re.search(r'/(?:video|note)/(\d+)', parsed.path)
    modal = U.parse_qs(parsed.query).get('modal_id', [''])[0]
    if not match and re.fullmatch(r'\d+', modal):
        return 'https://www.douyin.com/video/' + modal
    if not match:
        _, _, resolved = fetch(url, limit=8*1024*1024, user_agent=MOBILE_UA)
        match = re.search(r'/(?:video|note)/(\d+)', U.urlsplit(resolved).path)
    if not match:
        raise RuntimeError('UNSUPPORTED：未解析出抖音单条作品 ID')
    return 'https://www.douyin.com/video/' + match[1]


def extract(url):
    ident = canonical_video_url(url).rsplit('/', 1)[1]
    last = None
    for host in ('www.douyin.com', 'www.iesdouyin.com'):
        try:
            body, _, _ = fetch('https://' + host + '/share/video/' + ident + '/',
                                limit=8*1024*1024, user_agent=MOBILE_UA)
            return parse_page(body.decode('utf-8', 'replace'), ident)
        except (RuntimeError, ValueError) as error:
            last = error
    raise last


def download(url, folder, ffmpeg):
    meta, urls = extract(url)
    meta['submitted_source_url'] = url
    (folder/'metadata.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    # Feed the public HTTPS media to the existing downloader; do not persist signed URLs.
    import yt_dlp
    from ytdlp_adapter import options
    from safe_net import validate
    for media_url in urls:
        try:
            validate(media_url)
            with yt_dlp.YoutubeDL(options(folder, ffmpeg)) as downloader:
                downloader.process_ie_result({'id':meta['platform_video_id'], 'title':meta['editor_title'],
                    'url':media_url, 'ext':'mp4', 'http_headers':{'User-Agent':MOBILE_UA}}, download=True)
            paths = [p for p in folder.glob('source.*') if p.suffix in ('.mp4','.mkv','.webm') and p.stat().st_size]
            if paths: return {'path':str(max(paths,key=lambda p:p.stat().st_size).resolve()), 'metadata':meta}
        except Exception:
            continue
    raise RuntimeError('DOWNLOAD_FAILED：抖音公开媒体下载失败；原始信息已保存')
