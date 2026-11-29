"""Caption provenance, fallback, range favorites and portable personal data."""
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import core,pipeline,captions,clips,backup,mcp_server

class CaptionTests(unittest.TestCase):
    def test_manual_original_language_before_automatic_and_translated(self):
        track=lambda ext:{'ext':ext,'url':'https://example.com/caption'}
        info={'language':'zh-CN','subtitles':{'en':[track('vtt')],'zh-Hans':[track('srt')]},'automatic_captions':{'zh-CN':[track('json3')]}}
        kind,lang,entry=captions.select(info);self.assertEqual((kind,lang,entry['ext']),('manual','zh-Hans','srt'))
    def test_vtt_and_json3_rolling_caption_dedup(self):
        raw=b'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<b>hello</b> &amp; world\n'
        self.assertEqual(captions.segments(raw,'vtt')[0]['text'],'hello & world')
        events={'events':[{'tStartMs':1000,'dDurationMs':2000,'segs':[{'utf8':'Hello'}]},
            {'tStartMs':1500,'dDurationMs':2000,'segs':[{'utf8':'Hello world'}]}]}
        self.assertEqual(captions.segments(json.dumps(events).encode(),'json3'),[{'start':1.,'end':3.5,'text':'Hello world'}])
    def test_capture_failure_is_bounded_and_has_no_signed_url(self):
        info={'subtitles':{'zh':[{'ext':'json','url':'https://example.com/captions?secret=temporary'}]}}
        with tempfile.TemporaryDirectory() as tmp,patch('safe_net.fetch',side_effect=RuntimeError('403 secret')):
            result=captions.capture(info,Path(tmp))
        self.assertEqual(result['status'],'failed');self.assertNotIn('secret',json.dumps(result))
    def test_caption_cache_change_then_corruption_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);cfg={'asr_model':'missing','processing_version':1,'asr_python':'no-python'}
            checks={'sha256':'x','has_audio':True,'duration_seconds':10}
            value={'schema':'local-kb-captions/1','kind':'manual','language':'zh','segments':[{'start':1,'end':2,'text':'原始字幕'}]}
            core.atomic_json(folder/'platform-captions.json',value)
            with patch.object(pipeline,'run_json',side_effect=AssertionError('should not transcribe')):
                first=pipeline.transcribe(folder/'video.mp4',folder,cfg,checks)
                self.assertEqual(first['engine'],'platform-captions')
                value['segments'][0]['text']='修订字幕';core.atomic_json(folder/'platform-captions.json',value)
                second=pipeline.transcribe(folder/'video.mp4',folder,cfg,checks)
                self.assertNotEqual(first['cache_key'],second['cache_key']);self.assertEqual(second['text'],'修订字幕')
            (folder/'platform-captions.json').write_text('invalid')
            with patch.object(pipeline,'run_json',return_value={'status':'complete','text':'备用识别','segments':[]} ) as asr:
                self.assertEqual(pipeline.transcribe(folder/'video.mp4',folder,cfg,checks)['text'],'备用识别');asr.assert_called_once()

class ClipTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.home=Path(self.tmp.name)/'home';self.home.mkdir()
        self.patches=[patch.object(core,'ROOT',self.home),patch.object(core,'DATA',self.home/'data'),patch.object(core,'DB',self.home/'data/library.sqlite')]
        for p in self.patches:p.start()
        core.init();self.cid='v_'+'c'*20
        core.ingest_record({'content_id':self.cid,'editor_title':'测试片段','platform':'local','content_type':'video','duration_seconds':30})
        self.original=(core.DATA/'records'/(self.cid+'.json')).read_bytes()
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()
    def test_range_validation_and_source_preservation(self):
        for start,end in [(float('nan'),5),(-1,5),(5,5),(4,31)]:
            with self.assertRaises(ValueError):clips.save(self.cid,start,end)
        saved=clips.save(self.cid,2,8,'转场','我的理解');self.assertEqual(clips.list_for(self.cid)['items'][0]['note'],'我的理解')
        again=clips.save(self.cid,2,8,'转场','我的理解');self.assertEqual(saved['clip']['id'],again['clip']['id'])
        self.assertEqual((core.DATA/'records'/(self.cid+'.json')).read_bytes(),self.original)
        with self.assertRaises(KeyError):clips.list_for('../../private')
    def test_backup_contains_favorites_and_mcp_guard(self):
        with patch.object(mcp_server,'ALLOW_WRITE',False):
            with self.assertRaises(ValueError):mcp_server.dispatch('save_clip',{'id':self.cid,'start':1,'end':4})
        with patch.object(mcp_server,'ALLOW_WRITE',True):mcp_server.dispatch('save_clip',{'id':self.cid,'start':1,'end':4,'note':'需保留'})
        self.assertEqual(mcp_server.dispatch('clips',{'id':self.cid})['total'],1)
        archive=Path(self.tmp.name)/'backup.zip';backup.create(archive);dest=Path(self.tmp.name)/'restored';backup.restore(archive,dest)
        self.assertEqual(json.loads((dest/'data/clips'/(self.cid+'.json')).read_text())[0]['note'],'需保留')

if __name__=='__main__':unittest.main()
