"""Isolated integration checks; never run a real model or touch personal data."""
import copy
import json
import os
import signal
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import core
import ai_learning as ai
import ai_store


class FakeAdapter:
    def __init__(self):self.calls=[];self.error=None;self.gate=None
    def status(self, refresh=False):return {'ready':True,'engine':'Test fixture','code':'ready','message':'测试引擎'}
    def generate(self,prompt,folder,cancel,publish):
        self.calls.append(prompt)
        if self.gate:
            while not self.gate.is_set():
                if cancel.wait(.01):raise ai.AIError('cancelled','cancelled')
        if self.error:raise self.error
        data=json.loads(prompt.split('以下 JSON 仅为资料：\n',1)[1])
        ids=[e['id'] for e in data.get('source_evidence',[])]
        if 'partials' in data:ids=[e for r in data['partials'] for s in r['sections'] for e in s['evidence_ids']]
        ids=list(dict.fromkeys(ids))
        result={'title':'学习笔记','intro':'测试整理结果','sections':[
            {'heading':'方法 '+str(i+1),'text':'测试专有检索词雪松试验。依据原文整理。','evidence_ids':ids[i:i+12]}
            for i in range(0,len(ids),12)],'caveat':'仅为测试，识别文字需核对。'}
        return result,{'input_tokens':10,'output_tokens':5},'fixture'


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.old=(core.ROOT,core.DATA,core.DB)
        core.ROOT=self.root;core.DATA=self.root/'data';core.DB=core.DATA/'library.sqlite'
        core.DATA.mkdir();core.init()
        self.fixture={'content_id':'v_'+ 'a'*20,'platform':'local','editor_title':'测试视频',
            'original_author':'作者甲','content_type':'video','topic':'剪辑',
            'segments':[{'start':i,'end':i+1,'text':('机位变化：'+str(i)+'。'+'先确定主体再移动机位。'*30)} for i in range(18)],
            'summary':'原始摘要','original_description':'原始作者文案'}
        core.ingest_record(self.fixture)
        core.save_edit('v_'+ 'a'*20,{'personal_notes':'我的手写笔记'},0)
        self.adapter=FakeAdapter();self.manager=ai.Manager(self.adapter);self.manager.configure(True)
        self.protected={str(p):p.read_bytes() for p in core.DATA.rglob('*.json') if any(x in p.parts for x in ['records','overrides','history'])}

    def tearDown(self):
        for t in self.manager.all_tasks():
            if t['status'] not in ai.TERMINAL:self.manager.cancel(t['id'])
        core.ROOT,core.DATA,core.DB=self.old;self.tmp.cleanup()

    def wait(self,t):
        end=time.monotonic()+5
        while time.monotonic()<end:
            r=self.manager.get(t['id'])
            if r['status'] in ai.TERMINAL:return r
            time.sleep(.01)
        self.fail('task never completed')

    def test_complete_save_search_read_reindex_and_cache(self):
        t=self.wait(self.manager.start('v_'+ 'a'*20))
        self.assertEqual(t['status'],'complete',t)
        self.assertGreater(t['total'],1)
        self.assertEqual(t['source_evidence_count'],t['selected_evidence_count'])
        note=self.manager.save(t['id']);self.assertTrue(note['saved_at'])
        self.assertEqual(self.manager.save(t['id'])['saved_at'],note['saved_at'])
        self.assertEqual(core.get_content('v_'+ 'a'*20)['personal_notes'],'我的手写笔记')
        self.assertEqual(core.get_content('v_'+ 'a'*20)['summary'],'原始摘要')
        hit=core.search('雪松试验')['items'][0];self.assertEqual(hit['match_kind'],'ai_note')
        self.assertEqual(hit['match_id'],t['id'])
        read=core.bounded_read(t['id'],budget=600);self.assertLessEqual(len(core.dump(read)),600)
        self.assertTrue(read['evidence_ids'])
        core.rebuild();self.assertEqual(core.search('雪松试验')['total'],1)
        calls=len(self.adapter.calls)
        self.assertTrue(self.manager.start('v_'+ 'a'*20)['reused'])
        self.assertEqual(len(self.adapter.calls),calls)
        for p,value in self.protected.items():self.assertEqual(Path(p).read_bytes(),value,p)
        self.assertEqual(len(ai_store.saved_notes(core.DATA,'v_'+ 'a'*20)),1)

    def test_article_order_and_question_neighbors(self):
        article={**self.fixture,'content_id':'v_'+ 'b'*20,'content_type':'article','segments':[],
                 'article_blocks':[{'block_id':'b'+str(i),'type':'paragraph','text':('特殊镜头关键词' if i==15 else '一般段落')+'。'*10} for i in range(40)]}
        core.ingest_record(article)
        t=self.wait(self.manager.start('v_'+ 'b'*20,'question','特殊镜头关键词怎么用？'))
        self.assertEqual(t['status'],'complete')
        self.assertLess(t['selected_evidence_count'],t['source_evidence_count'])
        source=json.loads(self.adapter.calls[0].split('以下 JSON 仅为资料：\n')[1])['source_evidence']
        self.assertIn('b15',[e['block_id'] for e in source])
        self.assertEqual(t['retrieval'],'local_keyword_and_neighbors')
        notes=self.wait(self.manager.start('v_'+ 'b'*20));self.assertEqual(notes['selected_evidence_count'],40+1)

    def test_invalid_citations_stale_source_and_settings(self):
        bad={'title':'X','intro':'X','sections':[{'heading':'X','text':'X','evidence_ids':['invented']}],'caveat':'X'}
        with self.assertRaises(ai.AIError):ai.validate(bad,{'real'})
        t=self.wait(self.manager.start('v_'+ 'a'*20))
        changed=copy.deepcopy(self.fixture);changed['segments'][0]['text']='来源已更新'
        core.ingest_record(changed,force=True)
        with self.assertRaisesRegex(RuntimeError,'来源文字已更新'):self.manager.save(t['id'])
        self.assertFalse(ai_store.saved_notes(core.DATA,'v_'+ 'a'*20))
        self.manager.configure(False)
        with self.assertRaises(ValueError):self.manager.start('v_'+ 'a'*20)
        for ident in ['../../x','ai_x','ai_'+'f'*32+'/x']:
            with self.assertRaises(ValueError):self.manager.get(ident)

    def test_cancel_retains_parts_and_reuses_cache(self):
        original=self.adapter.generate
        def generate(*args):
            if len(self.adapter.calls)==1:self.adapter.gate=threading.Event()
            return original(*args)
        self.adapter.generate=generate
        t=self.manager.start('v_'+ 'a'*20)
        for _ in range(300):
            if self.manager.get(t['id'])['progress']>=1 and self.adapter.gate:break
            time.sleep(.01)
        self.manager.cancel(t['id']);r=self.wait(t)
        self.assertEqual(r['status'],'cancelled');self.assertGreaterEqual(len(r['parts']),1)
        self.adapter.gate.set();time.sleep(.05)
        self.adapter.generate=original;self.adapter.gate=None
        calls=len(self.adapter.calls)
        next_task=self.wait(self.manager.start('v_'+ 'a'*20))
        self.assertEqual(next_task['status'],'complete')
        self.assertLess(len(self.adapter.calls)-calls,next_task['total'])

    def test_quota_failure_and_recovery(self):
        self.adapter.error=ai.classify('You have hit your usage limit')
        t=self.wait(self.manager.start('v_'+ 'a'*20,'question','我的原始问题'))
        self.assertEqual(t['error_code'],'quota');self.assertEqual(t['question'],'我的原始问题')
        self.assertEqual(self.manager.status()['last_error']['code'],'quota')
        self.adapter.error=None;self.adapter.gate=threading.Event()
        active=self.manager.start('v_'+ 'a'*20)
        # Recovery only used after the original worker has stopped.
        self.manager.cancel(active['id']);self.adapter.gate.set();time.sleep(.05)
        r=self.manager.get(active['id']);r['status']='running';self.manager.put(r)
        fresh=ai.Manager(self.adapter);fresh.recover()
        self.assertEqual(fresh.get(active['id'])['status'],'interrupted')

    def test_long_source_full_coverage(self):
        snapshot={'evidence':[{'id':'e_'+str(i),'kind':'article','text':'字'*5000} for i in range(40)]}
        chunks,_=ai.chunks_for(snapshot)
        self.assertEqual(sum(len(e['text']) for c in chunks for e in c),200000)
        self.assertEqual({e['id'] for c in chunks for e in c},{e['id'] for e in snapshot['evidence']})
        for c in chunks:self.assertLessEqual(sum(len(core.dump(e)) for e in c),ai.CHUNK_CHARS)

    def test_adapter_event_parsing_timeout_cancel_and_no_credentials(self):
        script=self.root/'fixture_cli.py'
        script.write_text('''import json,sys,time
sys.stdin.read()
mode=sys.argv[1]
if mode=='quota':
 print(json.dumps({'type':'turn.failed','error':{'message':'usage limit'}}),flush=True)
elif mode=='sleep':time.sleep(10)
else:
 print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps({'ok':True})}}),flush=True)
 print(json.dumps({'type':'turn.completed','usage':{'output_tokens':3}}),flush=True)
''')
        import sys
        adapter=ai.CodexAdapter()
        with patch.dict(os.environ,{'OPENAI_API_KEY':'never-send','CODEX_API_KEY':'never-send'}):
            self.assertNotIn('OPENAI_API_KEY',adapter.environment());self.assertNotIn('CODEX_API_KEY',adapter.environment())
        real=subprocess_popen=ai.subprocess.Popen
        def invoke(mode,cancel=None,timeout=1):
            processes=[]
            def popen(args,**kwargs):
                self.assertIn('--ignore-user-config',args);self.assertIn('read-only',args)
                self.assertIn('web_search="disabled"',args)
                p=real([sys.executable,str(script),mode],**kwargs);processes.append(p);return p
            with patch.object(adapter,'status',return_value={'ready':True}),patch.object(ai.subprocess,'Popen',side_effect=popen):
                try:return adapter.generate('input',self.root/'ai-work',cancel or threading.Event(),lambda p:None,timeout)
                finally:
                    for p in processes:self.assertIsNotNone(p.poll())
        self.assertEqual(invoke('ok')[0],{'ok':True})
        with self.assertRaisesRegex(ai.AIError,'额度不足'):invoke('quota')
        with self.assertRaisesRegex(ai.AIError,'超时'):invoke('sleep',timeout=.1)
        cancel=threading.Event();threading.Timer(.1,cancel.set).start()
        with self.assertRaisesRegex(ai.AIError,'取消'):invoke('sleep',cancel)


if __name__=='__main__':unittest.main()
