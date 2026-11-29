"""Local Douyin extension; no browser profiles or saved login credentials.

Anonymous request initialization and signing adapted from viking1304/yt-dlp,
douyin-fix (upstream PR #17826, Unlicense), reviewed 2026-11-29.
Changes: exact item validation, missing-token errors, original author fields,
per-instance temporary CSRF value. The installed yt-dlp package is unchanged.
"""
import hashlib
import json
import time
import urllib.parse
import uuid
from yt_dlp.extractor.tiktok import DouyinIE as InstalledDouyinIE
from yt_dlp.utils import ExtractorError
from yt_dlp.utils.traversal import traverse_obj
from douyin_adapter import item_metadata


class DouyinIE(InstalledDouyinIE):
    _SEC_SALT = 'A96D855A08C0A9707F8BEF0D9A527E4E'
    _AID = 6383

    def _initialize_guest(self):
        # These are newly issued anonymous cookies held in yt-dlp's memory only.
        self._set_cookie('.douyin.com', 'passport_csrf_token', uuid.uuid4().hex)
        self._request_webpage(self._WEBPAGE_HOST + 'ttwid/register', None,
            data=json.dumps({'aid': self._AID, 'service': 'www.douyin.com'}).encode(),
            headers={'content-type': 'application/json'})
        if not self._get_cookies(self._WEBPAGE_HOST).get('ttwid'):
            raise ExtractorError('ACCESS_REQUIRED：抖音未签发临时访客标识', expected=True)

    def _get_uifid(self):
        names = ('uifid', 'uifid_temp', 'uifidtemp', 'UIFID', 'UIFID_TEMP', 'UIFIDTEMP')
        value = traverse_obj(self._get_cookies(self._WEBPAGE_HOST), (names, 'value'), get_all=False)
        if not value:
            response = self._request_webpage(self._WEBPAGE_HOST, None)
            value = response.headers.get('x-tt-trace-host')
        if not value:
            raise ExtractorError('ACCESS_REQUIRED：抖音未返回可用访客请求标识', expected=True)
        return value

    def _sign_query(self, query):
        value, timestamp = self._get_uifid(), str(int(time.time()))
        query = {**query, 'uifid': value, 'timestamp': timestamp}
        encoded = urllib.parse.urlencode(query)
        signature = hashlib.md5(f'{value}_{timestamp}_{self._SEC_SALT}_{encoded}'.encode()).hexdigest()
        return {**query, 'x-secsdk-web-signature': signature}

    def _real_extract(self, url):
        ident = self._match_id(url)
        self._initialize_guest()
        detail = traverse_obj(self._download_json(
            self._WEBPAGE_HOST + 'aweme/v1/web/aweme/detail/', ident,
            'Reading public Douyin detail', query=self._sign_query({'aweme_id': ident, 'aid': self._AID}),
            fatal=False), ('aweme_detail', {dict}))
        if not detail:
            raise ExtractorError('ACCESS_REQUIRED：抖音未返回此作品详情', expected=True)
        if str(detail.get('aweme_id') or '') != ident:
            raise ExtractorError('METADATA_FAILED：抖音返回的作品 ID 与输入不一致', expected=True)
        meta = item_metadata(detail, ident)
        meta['extractor'] = 'DouyinGuestPR17826'
        info = self._parse_aweme_video_app(detail)
        return {**info, '_kb_source_metadata': meta,
                'http_headers': {'Referer': self._WEBPAGE_HOST}}
