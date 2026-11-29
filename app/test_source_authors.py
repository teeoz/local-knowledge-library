import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import authors
import source_metadata as sm
from douyin_adapter import parse_page, canonical_video_url


class SourceAuthorTests(unittest.TestCase):
    def test_source_summary_is_never_editor_summary(self):
        r=sm.normalize({'summary':'AI 整理摘要','editor_title':'整理标题','transcript_text':'口述',
                        'original_description':'原发布文案'})
        self.assertIsNone(r['original_title']);self.assertIsNone(r['original_summary'])
        self.assertEqual(r['original_body'],'原发布文案')
        self.assertEqual(r['source_field_status']['original_summary'],'not_provided')

    def test_original_and_resolved_links_are_both_retained(self):
        r=sm.normalize({'share_url':'https://b23.tv/ABC','resolved_source_url':'https://www.bilibili.com/video/BV123/',
                        'submitted_source_url':'https://b23.tv/ABC?share_source=copy',
                        'author_profile_url':'javascript:alert(1)'})
        self.assertEqual(len(r['origins']),3);self.assertIsNone(r['author_profile_url'])

    def test_archive_refresh_tracks_original_source_changes(self):
        from article_archive import archive_fingerprint
        r={'original_title':'原文','original_summary':'摘要一','author_profile_url':'https://example.com/author/1'}
        for changes in [{'original_summary':'摘要二'},{'author_profile_url':'https://example.com/author/2'},
                        {'origins':[{'url':'https://example.com/new'}]}]:
            self.assertNotEqual(archive_fingerprint(r,{}),archive_fingerprint({**r,**changes},{}))

    def test_wechat_missing_independent_fields_are_explicit(self):
        r=sm.from_wechat({'feedInfo':{'description':'发布文案','coverUrl':'https://wx.qpic.cn/a.jpg'},
                          'authorInfo':{'nickname':'作者','headImgUrl':'https://wx.qlogo.cn/a.jpg'}})
        for key in ['original_title','original_summary','author_profile_url','author_platform_id']:
            self.assertIsNone(r[key])
        self.assertEqual(r['original_body'],'发布文案')

    def test_ytdlp_author_and_cover_are_saved(self):
        r=sm.from_ytdlp({'id':'1','title':'原标题','uploader':'作者','uploader_id':'123',
                        'uploader_url':'https://space.bilibili.com/123','thumbnail':'https://i0.hdslb.com/a.jpg',
                        'description':'原文','webpage_url':'https://www.bilibili.com/video/BV123/'},'bilibili')
        self.assertEqual(r['author_platform_id'],'123');self.assertEqual(r['original_body'],'原文')
        self.assertTrue(r['cover_source_url'])

    def test_author_identity_does_not_merge_names_or_platforms(self):
        base={'original_author':'同名','platform':'bilibili'}
        self.assertNotEqual(authors.identity({**base,'author_platform_id':'1'})['key'],
                            authors.identity({**base,'author_platform_id':'2'})['key'])
        self.assertNotEqual(authors.identity({**base,'author_platform_id':'1'})['key'],
                            authors.identity({**base,'platform':'douyin','author_platform_id':'1'})['key'])
        self.assertNotEqual(authors.identity({**base,'content_id':'v_'+'1'*20})['key'],
                            authors.identity({**base,'content_id':'v_'+'2'*20})['key'])
        wx={'original_author':'同名','platform':'wechat_channels','author_avatar_source_url':'https://wx.qlogo.cn/a'}
        self.assertEqual(authors.identity(wx)['basis'],'name_and_avatar')
        self.assertNotEqual(authors.identity(wx)['key'],authors.identity({**wx,'author_avatar_source_url':'https://wx.qlogo.cn/b'})['key'])

    def test_douyin_matching_item_and_caption(self):
        item={'aweme_id':'123','desc':'原文案 {括号}','author':{'nickname':'原作者','sec_uid':'ABC'},
              'video':{'play_addr':{'url_list':['https://cdn.example.com/a.mp4']},'cover':{'url_list':['https://cdn.example.com/cover.jpg']}}}
        src='window._ROUTER_DATA = '+json.dumps({'loaderData':{'item_list':[{'aweme_id':'9','video':{}},item]}})+';</script>'
        r,urls=parse_page(src,'123')
        self.assertEqual(r['original_author'],'原作者');self.assertEqual(r['original_description'],'原文案 {括号}')
        self.assertIsNone(r['original_title']);self.assertEqual(r['author_profile_url'],'https://www.douyin.com/user/ABC')
        with self.assertRaises(RuntimeError):parse_page(src,'456')

    def test_douyin_links_resolve_single_items(self):
        from platforms import detect
        self.assertEqual(detect('https://www.iesdouyin.com/share/video/123/')[0],'douyin')
        url='https://www.douyin.com/user/ABC?modal_id=123'
        self.assertEqual(detect(url)[0],'douyin')
        self.assertEqual(canonical_video_url(url),'https://www.douyin.com/video/123')
        with patch('douyin_adapter.fetch',return_value=(b'', '', 'https://www.iesdouyin.com/share/video/456/?share_sign=abc')):
            self.assertEqual(canonical_video_url('https://v.douyin.com/ABC/'),'https://www.douyin.com/video/456')
        with self.assertRaises(ValueError):detect('https://www.douyin.com/user/ABC')

    def test_douyin_guest_extract_uses_original_author_and_checks_item(self):
        from douyin_ytdlp import DouyinIE
        ie=DouyinIE()
        item={'aweme_id':'123','desc':'原文案','author':{'nickname':'昵称','unique_id':'handle','sec_uid':'SEC'},'video':{}}
        with patch.object(ie,'_initialize_guest'),patch.object(ie,'_sign_query',return_value={}),patch.object(ie,'_download_json',return_value={'aweme_detail':item}),patch.object(ie,'_parse_aweme_video_app',return_value={'uploader':'handle','title':'提取器标题'}):
            r=ie._real_extract('https://www.douyin.com/video/123')
            meta=r['_kb_source_metadata'];self.assertEqual(meta['original_author'],'昵称')
            self.assertEqual(meta['author_profile_url'],'https://www.douyin.com/user/SEC')
            self.assertIsNone(meta['original_title']);self.assertEqual(meta['original_description'],'原文案')
            with self.assertRaises(Exception):ie._real_extract('https://www.douyin.com/video/456')

    def test_guest_signature_does_not_use_missing_identity(self):
        from douyin_ytdlp import DouyinIE
        ie=DouyinIE()
        with patch.object(ie,'_get_uifid',return_value='public-guest'),patch('douyin_ytdlp.time.time',return_value=10):
            q=ie._sign_query({'aweme_id':'123','aid':6383})
            self.assertEqual(q['timestamp'],'10');self.assertEqual(len(q['x-secsdk-web-signature']),32)
        with patch.object(ie,'_get_cookies',return_value={}),patch.object(ie,'_request_webpage') as response:
            response.return_value.headers={}
            with self.assertRaises(Exception):ie._get_uifid()

    def test_partial_refresh_preserves_sources_notes_cards_and_author_paging(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);shutil.copytree(Path(__file__).parent,root/'app',ignore=shutil.ignore_patterns('__pycache__'))
            script="""
import core,authors,json
core.init()
for n in range(3):
 r={'content_id':'v_'+str(n+1)*20,'platform':'bilibili','original_author':'作者','author_platform_id':'123',
    'author_profile_url':'https://space.bilibili.com/123','original_title':'原标题','original_description':'原文案',
    'original_summary':'原摘要','editor_title':'整理标题'+str(n),'points':['学习知识点'],'share_url':'https://example.com/video/'+str(n)}
 core.ingest_record(r)
cid='v_'+'1'*20
core.save_edit(cid,{'personal_notes':'手写笔记','tags':['我的标签']},0)
before=(core.DATA/'overrides'/(cid+'.json')).read_bytes()
core.ingest_record({'content_id':cid,'platform':'bilibili','original_author':None,'editor_title':'整理标题0','points':['学习知识点']},force=True)
after=(core.DATA/'overrides'/(cid+'.json')).read_bytes()
r=core.get_content(cid)
assert before==after
assert r['original_title']=='原标题' and r['original_summary']=='原摘要' and r['original_description']=='原文案'
assert len(r['cards'])==1 and r['personal_notes']=='手写笔记'
key=authors.identity(r)['key'];a=authors.group(core,key,0,2);b=authors.group(core,key,2,2)
assert a['total']==3 and len(a['items'])==2 and len(b['items'])==1
assert not set(i['id'] for i in a['items']) & set(i['id'] for i in b['items'])
print('passed')
"""
            p=subprocess.run([sys.executable,'-c',script],cwd=root/'app',capture_output=True,text=True,timeout=30)
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)

    def test_bilibili_metadata_outage_does_not_block_download(self):
        import ytdlp_adapter as y
        class Fake:
            def __init__(self,opts):self.opts=opts
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def extract_info(self,*args,**kwargs):return {'id':'1','title':'标题','uploader':'作者','webpage_url':'https://www.bilibili.com/video/BV123/'}
            def process_ie_result(self,info,download=True):Path(self.opts['outtmpl'].replace('%(ext)s','mp4')).write_bytes(b'fixture')
        with tempfile.TemporaryDirectory() as d,patch('ytdlp_adapter.public_metadata',side_effect=RuntimeError('outage')),patch('ytdlp_adapter.yt_dlp.YoutubeDL',Fake):
            y.main('https://www.bilibili.com/video/BV123/',d,'/tmp/ffmpeg')
            self.assertTrue((Path(d)/'source.mp4').exists())


if __name__=='__main__':unittest.main()
