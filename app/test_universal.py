"""Integration tests use a temporary library, never the user's records."""
import base64
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import core,pipeline,platforms

class UniversalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.root=Path(cls.tmp.name)
        shutil.copytree(core.APP_ROOT/'app',cls.root/'app',ignore=shutil.ignore_patterns('__pycache__'))
        cls.cfg=pipeline.config();core.atomic_json(cls.root/'config.json',cls.cfg)
        for n in ['data','media','inbox','文章档案']:(cls.root/n).mkdir(exist_ok=True)
        cls.fixture=cls.root/'fixtures';cls.fixture.mkdir()
        from PIL import Image,ImageDraw
        im=Image.new('RGB',(500,220),'white');ImageDraw.Draw(im).text((20,50),'LOCAL KNOWLEDGE SOURCE',(0,0,0));im.save(cls.fixture/'image.png')
        cls.doc=cls.fixture/'note.md';cls.doc.write_text('# 保存和引用\n\n保留原文，再按需阅读证据。\n\n![原图](image.png)\n\n## 学习方法\n\n使用去重和增量处理提高效率。\n')
        cls.run_kb('import',str(cls.doc),'--run')
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    @classmethod
    def run_kb(cls,*args):
        p=subprocess.run([sys.executable,str(cls.root/'app/kb.py'),*args],capture_output=True,text=True,timeout=120)
        if p.returncode:raise RuntimeError(p.stdout)
        return json.loads(p.stdout)
    def test_normalization_and_secret_preservation(self):
        self.assertEqual(platforms.detect('https://youtu.be/BaW_jenozKc?si=abc')[1],'https://www.youtube.com/watch?v=BaW_jenozKc')
        _,url=platforms.detect('https://www.xiaohongshu.com/discovery/item/674051740000000007027a15?xsec_token=ABC%3D&utm_source=test')
        self.assertIn('xsec_token=ABC%3D',url);self.assertNotIn('utm_',url)
        self.assertEqual(platforms.identity(url),platforms.identity('https://www.xiaohongshu.com/explore/674051740000000007027a15'))
        self.assertEqual(platforms.detect('https://www.bilibili.com/video/BV149tB6ZESn/?p=2&vd_source=x')[1],'https://www.bilibili.com/video/BV149tB6ZESn/?p=2')
    def test_refuses_author_feeds_and_credentials(self):
        for url in ['https://www.instagram.com/person/','https://x.com/person','https://www.youtube.com/playlist?list=abc','https://secret:password@example.com/a','http://example.com/a']:
            with self.assertRaises(ValueError):platforms.detect(url)
    def test_article_import_assets_and_archive(self):
        jobs=self.run_kb('jobs');self.assertIn(jobs[0]['status'],('complete','partial'))
        r=json.loads(next((self.root/'data/records').glob('*.json')).read_text())
        self.assertEqual(r['content_type'],'article');self.assertEqual(r['editor_title'],'保存和引用')
        self.assertEqual(len(r['gallery_files']),1)
        if Path(self.cfg['ocr_binary']).is_file():self.assertTrue(r['screenshots'])
        else:self.assertTrue(any('OCR' in error for error in r['processing_errors']))
        from article_archive import verify_package
        self.assertTrue(verify_package(Path(r['offline_html_file']).parent)['ok'])
        html=Path(r['offline_html_file']).read_text();self.assertIn('assets/',html);self.assertNotIn('src="image.png"',html)
    def test_dedup_preserves_notes(self):
        cid=json.loads(next((self.root/'data/records').glob('*.json')).read_text())['content_id']
        self.run_kb('edit',cid,'--notes','用户自己的笔记','--tag','正在学')
        self.assertEqual(self.run_kb('import',str(self.doc),'--run')[0]['status'],'duplicate')
        ov=json.loads((self.root/'data/overrides'/(cid+'.json')).read_text());self.assertEqual(ov['personal_notes'],'用户自己的笔记')
    def test_manifest_prevents_path_traversal(self):
        bad=self.fixture/'bad.json';bad.write_text(json.dumps({'schema':'local-content/1','files':['../config.json']}))
        self.run_kb('import',str(bad),'--run');job=next(x for x in self.run_kb('jobs') if x['input']==str(bad))
        self.assertEqual(job['status'],'failed');self.assertIn('目录内',job['error'])
    def test_public_network_rejects_private_address(self):
        from safe_net import validate
        with patch('safe_net.socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            with self.assertRaises(ValueError):validate('https://example.com/article')
    def test_downloader_never_inherits_auth(self):
        from ytdlp_adapter import options,classify_error
        opts=options(Path('/tmp/test'),'ffmpeg')
        for k in ['cookiefile','cookiesfrombrowser','username','password']:self.assertNotIn(k,opts)
        self.assertFalse(opts['cachedir']);self.assertEqual(opts['proxy'],'')
        self.assertTrue(classify_error('Please login with cookies').startswith('ACCESS_REQUIRED'))
    def test_verification_page_is_not_article(self):
        from content_worker import parse_article
        with self.assertRaises(RuntimeError):parse_article('<html><title>Access denied</title><p>Please complete captcha</p></html>')
    def test_mixed_post_export(self):
        clip=self.fixture/'clip.mp4'
        subprocess.run([self.cfg['ffmpeg'],'-nostdin','-v','error','-f','lavfi','-i','color=c=blue:s=320x180:d=1','-an','-c:v','mpeg4','-y',str(clip)],check=True)
        p=self.fixture/'mixed.json';p.write_text(json.dumps({'schema':'local-content/1','original_title':'混合资料','original_description':'原作者文案','text':'原正文','files':['image.png','clip.mp4']}))
        self.run_kb('import',str(p),'--run');j=next(x for x in self.run_kb('jobs') if x['input']==str(p));self.assertIn(j['status'],('complete','partial'))
        r=json.loads((self.root/'data/records'/(j['content_id']+'.json')).read_text())
        self.assertEqual(r['content_type'],'gallery');self.assertEqual(r['duration_seconds'],1)
        self.assertEqual(len([b for b in r['article_blocks'] if b.get('file')]),1)
        folder=Path(r['offline_html_file']).parent;self.assertTrue((folder/'transcript.json').is_file())
        self.assertIn('<video controls',Path(r['offline_html_file']).read_text())

if __name__=='__main__':unittest.main()
