"""Source fields remain separate from editor titles, ASR and learning summaries."""
import re
import urllib.parse as U

FIELDS = ('original_author', 'original_title', 'original_description', 'original_body',
          'original_summary', 'author_profile_url')


def public_url(value):
    try:
        u = U.urlsplit(str(value or ''))
        if u.scheme == 'https' and u.hostname and not u.username and not u.password and u.port in (None, 443):
            return U.urlunsplit((u.scheme, u.netloc, u.path, u.query, ''))
    except ValueError:
        pass
    return None


def normalize(record):
    r = dict(record)
    r['author_profile_url'] = public_url(r.get('author_profile_url'))
    for field in FIELDS:
        r.setdefault(field, None)
    if r.get('original_body') is None:
        if r.get('article_text'):
            r['original_body'] = r['article_text']
            r.setdefault('original_body_basis', '采集时原文正文')
        elif r.get('original_description'):
            r['original_body'] = r['original_description']
            r.setdefault('original_body_basis', '原发布文案；视频口述另存逐字稿')
    # An author summary must come from a source field, never from our summary.
    availability = dict(r.get('source_field_status') or {})
    for field in FIELDS:
        if r.get(field):
            availability[field] = 'captured'
        elif availability.get(field) not in ('unavailable', 'not_provided', 'not_applicable'):
            availability[field] = 'unavailable' if r.get('public_metadata_status') == 'failed' else 'not_provided'
    r['source_field_status'] = availability
    urls = [r.get('share_url'), r.get('submitted_source_url'), r.get('resolved_source_url')]
    origins = list(r.get('origins') or [])
    seen = {o.get('url') for o in origins}
    for value in urls:
        url = public_url(value)
        if url and url not in seen:
            origins.append({'url': url}); seen.add(url)
    r['origins'] = origins
    return r


def from_ytdlp(info, platform):
    author_id = info.get('uploader_id') or info.get('channel_id')
    profile = public_url(info.get('uploader_url') or info.get('channel_url'))
    # A stable public handle from a canonical TikTok URL can identify the author.
    if platform == 'tiktok' and not profile:
        match = re.search(r'^/@([^/]+)/video/', U.urlsplit(info.get('webpage_url') or '').path)
        if match:
            profile = 'https://www.tiktok.com/@' + match[1]
    return normalize({
        'original_title': info.get('title'), 'editor_title': info.get('title'),
        'original_author': info.get('uploader') or info.get('channel'),
        'original_description': info.get('description') or '',
        'original_summary': info.get('summary') or info.get('synopsis'),
        'author_platform_id': str(author_id) if author_id is not None else None,
        'author_profile_url': profile,
        'published_timestamp': info.get('timestamp'), 'published_date': info.get('upload_date'),
        'platform_video_id': str(info.get('id') or ''),
        'metrics': {k: info.get(k) for k in ('view_count', 'like_count', 'comment_count')},
        'hashtags': info.get('tags') or [], 'extractor': info.get('extractor_key'),
        'resolved_source_url': public_url(info.get('webpage_url')),
        'cover_source_url': public_url(info.get('thumbnail')),
        'public_metadata_status': 'ok',
        'original_title_basis': '平台提取器返回的标题；短视频平台可能由发布文案生成',
    })


def from_wechat(data):
    feed, author = data.get('feedInfo') or {}, data.get('authorInfo') or {}
    profile = next((public_url(author.get(k)) for k in ('profileUrl', 'homepageUrl', 'authorUrl') if public_url(author.get(k))), None)
    author_id = author.get('finderUserName') or author.get('username') or author.get('userName')
    return normalize({
        'original_title': feed.get('title') or None,
        'original_author': author.get('nickname'),
        'original_description': feed.get('description') or '',
        'original_summary': feed.get('summary') or None,
        'author_platform_id': str(author_id) if author_id else None,
        'author_profile_url': profile,
        'author_avatar_source_url': public_url(author.get('headImgUrl')),
        'cover_source_url': public_url(feed.get('coverUrl')),
        'platform_video_id': feed.get('id') or feed.get('objectId'),
        'published_timestamp': feed.get('createtime'),
        'metrics': {k: feed[k] for k in ('favCountFmt','likeCountFmt','forwardCountFmt','commentCountFmt') if k in feed},
        'public_metadata_status': 'ok',
        'original_title_basis': '公开接口独立标题字段；未提供时保持空值',
    })
