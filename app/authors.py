"""Local author navigation, scoped by platform and supported identity evidence."""
import hashlib
import re
import urllib.parse as U
from source_metadata import public_url


def identity(r):
    platform = r.get('platform') or 'local'
    ident = str(r.get('author_platform_id') or '').strip()
    profile = public_url(r.get('author_profile_url'))
    if ident:
        basis, value = 'platform_id', ident
    elif profile:
        basis, value = 'profile_url', U.urlsplit(profile)._replace(query='', fragment='').geturl().rstrip('/')
    elif platform == 'wechat_channels' and r.get('original_author') and r.get('author_avatar_source_url'):
        # Public preview often omits account ID; nickname + same avatar is a limited association.
        basis = 'name_and_avatar'
        value = r['original_author'].strip() + '\n' + str(r['author_avatar_source_url'])
    else:
        basis, value = 'unresolved', r.get('content_id') or r.get('id') or ''
    key = 'a_' + hashlib.sha256((platform + '\n' + basis + '\n' + value).encode()).hexdigest()[:24]
    return {'key': key, 'basis': basis, 'platform': platform,
            'name': r.get('original_author') or '作者未提供', 'profile_url': profile,
            'avatar_file': r.get('author_avatar_file')}


def group(core, key, offset=0, limit=24):
    if not re.fullmatch(r'a_[a-f0-9]{24}', key or ''):
        raise ValueError('作者 ID 无效')
    offset = max(0, min(int(offset), 100000)); limit = max(1, min(int(limit), 60))
    import json
    with core.connection() as c:
        records = [json.loads(row[0]) for row in c.execute('SELECT record FROM contents ORDER BY rowid DESC')]
    matches = [r for r in records if identity(r)['key'] == key]
    if not matches:
        raise KeyError('作者资料不存在')
    author = identity(matches[0])
    author['profile_url'] = next((identity(r)['profile_url'] for r in matches if identity(r)['profile_url']), None)
    items = [{'id': r['content_id'], 'title': r.get('editor_title'), 'original_title': r.get('original_title'),
              'summary': (r.get('summary') or '')[:180], 'cover_file': r.get('cover_file'),
              'kind': r.get('content_type'), 'duration': r.get('duration_seconds'),
              'published_at': r.get('published_at') or r.get('published_date'),
              'topic': r.get('topic')} for r in matches[offset:offset + limit]]
    return {'author': author, 'total': len(matches), 'items': items,
            'offset': offset, 'next_offset': offset + len(items) if offset + len(items) < len(matches) else None}
