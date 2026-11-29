"""Public Bilibili metadata only. No session, cookies or signed media URLs."""
import json
import re
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo


def public_metadata(url):
    match = re.search(r'/video/(BV[A-Za-z0-9]+|av\d+)', url)
    if not match:
        return {}
    ident = match.group(1)
    query = 'bvid=' + ident if ident.startswith('BV') else 'aid=' + ident[2:]
    req = urllib.request.Request('https://api.bilibili.com/x/web-interface/view?' + query,
        headers={'User-Agent': 'Mozilla/5.0', 'Referer': url})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=25) as response:
        value = json.loads(response.read(2 * 1024 * 1024))
    if value.get('code') != 0 or not value.get('data'):
        raise RuntimeError('B站公开信息接口未返回视频')
    data = value['data']
    owner, stats = data.get('owner', {}), data.get('stat', {})
    page_match = re.search(r'[?&]p=(\d+)', url)
    page = int(page_match.group(1)) if page_match else 1
    pages = data.get('pages', [])
    selected = next((p for p in pages if p.get('page') == page), {})
    timestamp = data.get('pubdate')
    meta = {
        'original_title': data.get('title'), 'editor_title': data.get('title'),
        'original_author': owner.get('name'), 'original_description': data.get('desc') or '',
        'author_platform_id': str(owner.get('mid') or ''),
        'author_profile_url': 'https://space.bilibili.com/' + str(owner['mid']) if owner.get('mid') else None,
        'author_avatar_source_url': (owner.get('face') or '').replace('http://', 'https://', 1),
        'platform_video_id': data.get('bvid', ident) + ':p=' + str(page),
        'published_timestamp': timestamp,
        'published_date': datetime.fromtimestamp(timestamp, ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d') if timestamp else None,
        'metrics': {name: stats.get(key) for name, key in {
            'view_count': 'view', 'like_count': 'like', 'favorite_count': 'favorite',
            'share_count': 'share', 'comment_count': 'reply', 'coin_count': 'coin',
            'danmaku_count': 'danmaku'}.items()},
        'public_metadata_status': 'ok', 'bilibili_public_metadata': {
            'bvid': data.get('bvid'), 'aid': data.get('aid'), 'cid': selected.get('cid'),
            'page': page, 'pages': pages, 'copyright': data.get('copyright'),
            'cover_source_url': (data.get('pic') or '').replace('http://', 'https://', 1),
            'category_id': data.get('tid'), 'category_name': data.get('tname'),
            'public_stats': stats},
    }
    return meta
