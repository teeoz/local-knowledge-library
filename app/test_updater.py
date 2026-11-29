"""Verify real signatures, staging, idle gates and rollback without personal data."""
import base64,hashlib,io,json,os,subprocess,sys,tempfile,time,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import core,updater

class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.base=Path(self.tmp.name).resolve();self.repo=self.base/'repo';self.repo.mkdir();self.home=self.base/'personal';self.home.mkdir()
        self.key=Ed25519PrivateKey.generate();raw=self.key.public_key().public_bytes_raw()
        self.trust={'key_id':'test','public_key':base64.b64encode(raw).decode()}
        self.patches=[patch.object(core,'ROOT',self.home),patch.object(core,'DATA',self.home/'data'),patch.object(core,'DB',self.home/'data/library.sqlite'),patch.object(core,'APP_ROOT',self.repo),patch.dict(os.environ,{'LOCAL_KB_INSTALL_ROOT':str(self.repo)})]
        for p in self.patches:p.start()
        core.init();(self.repo/'app').mkdir();(self.repo/'VERSION').write_text('0.4.0')
        core.atomic_json(self.repo/'app/update-public-key.json',self.trust)
        core.atomic_json(self.repo/'.local-install.json',{'home':str(self.home),'update_mode':'check'})
        updater.register_install(self.repo)
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()
    def envelope(self,files=None):
        files=files or {'VERSION':b'0.4.1','.agents/skills/local-knowledge-library/SKILL.md':b'new skill','app/example.py':b'example=1'}
        files={**files,'release-files.json':json.dumps({'files':{n:hashlib.sha256(raw).hexdigest() for n,raw in files.items()}}).encode()}
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w') as z:
            for name,raw in files.items():z.writestr('local-knowledge-library-0.4.1/'+name,raw)
        raw=stream.getvalue();payload={'schema':'local-kb-update/1','repository':updater.REPOSITORY,'version':'0.4.1','url':'https://github.com/'+updater.REPOSITORY+'/releases/download/v0.4.1/package.zip','bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),'index_version':5,'data_migration':False}
        message=json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        return {'key_id':'test','payload':payload,'signature':base64.b64encode(self.key.sign(message)).decode()},raw
    def test_signature_and_payload_tamper_rejected(self):
        envelope,_=self.envelope();self.assertEqual(updater.verify_manifest(envelope,self.trust)['version'],'0.4.1')
        envelope['payload']['version']='0.4.2'
        with self.assertRaisesRegex(ValueError,'签名'):updater.verify_manifest(envelope,self.trust)
    def test_package_hash_and_path_traversal_rejected(self):
        envelope,raw=self.envelope()
        with self.assertRaises(ValueError):updater.unpack(raw+b'x',envelope['payload'],self.base/'bad')
        envelope,raw=self.envelope({'VERSION':b'0.4.1','../outside':b'bad'})
        with self.assertRaisesRegex(ValueError,'路径'):updater.unpack(raw,envelope['payload'],self.base/'bad2')
        self.assertFalse((self.base/'bad2').exists());self.assertFalse((self.base/'outside').exists())
    def test_valid_package_and_local_customizations(self):
        envelope,raw=self.envelope();target=self.base/'stage';updater.unpack(raw,envelope['payload'],target)
        updater.register_install(target);self.assertEqual(updater.custom_changes(target),[])
        (target/'app/example.py').write_text('my edit')
        self.assertIn('app/example.py',updater.custom_changes(target))
        self.assertEqual(updater.custom_changes(self.repo),[])
    def test_busy_operation_dirty_browser_and_stale_lease(self):
        with core.operation('保存笔记'):
            with self.assertRaisesRegex(RuntimeError,'有任务'):
                with updater.reserve_idle():pass
        updater.heartbeat('a'*32,True)
        with self.assertRaisesRegex(RuntimeError,'未保存'):
            with updater.reserve_idle():pass
        core.atomic_json(core.DATA/'update-clients'/('a'*32+'.json'),{'dirty':True,'at':time.time()-90})
        with updater.reserve_idle():
            with self.assertRaisesRegex(RuntimeError,'切换版本'):
                with core.operation():pass
        self.assertFalse((core.DATA/'maintenance.json').exists())
    def test_process_probe_does_not_signal_running_process(self):
        self.assertTrue(core.process_alive(os.getpid()))
        for pid in (None,0,-1,'invalid'):self.assertFalse(core.process_alive(pid))
        child=subprocess.Popen([sys.executable,'-c','import sys;print("ready",flush=True);sys.stdin.readline()'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(),'ready')
            self.assertTrue(core.process_alive(child.pid));self.assertIsNone(child.poll())
            child.communicate('\n',timeout=10)
            self.assertFalse(core.process_alive(child.pid))
        finally:
            if child.poll() is None:child.terminate();child.wait(timeout=10)
    def test_successful_switch_and_rollback_preserve_data(self):
        core.atomic_json(core.DATA/'records/keep.json',{'notes':'不要改动'})
        before=(core.DATA/'records/keep.json').read_bytes();envelope,raw=self.envelope();target=self.repo/'.updates/releases/0.4.1';updater.unpack(raw,envelope['payload'],target);updater.register_install(target)
        with patch.object(updater,'stop_running',return_value=None):updater.activate(target,'0.4.1')
        self.assertEqual(updater.settings()['active_release'],str(target));self.assertEqual((core.DATA/'records/keep.json').read_bytes(),before)
        with patch.object(core,'APP_ROOT',target),patch.object(updater,'stop_running',return_value=None):updater.rollback()
        self.assertEqual(updater.settings()['active_release'],str(self.repo));self.assertEqual(updater.settings()['update_mode'],'check')
    def test_failed_health_restores_original_pointer(self):
        envelope,raw=self.envelope();target=self.repo/'.updates/releases/0.4.1';updater.unpack(raw,envelope['payload'],target);updater.register_install(target)
        fake=type('Result',(),{'returncode':1})()
        with patch.object(updater,'stop_running',return_value=8766),patch.object(updater.subprocess,'run',return_value=fake):
            with self.assertRaisesRegex(RuntimeError,'退回上一版'):updater.activate(target,'0.4.1')
        self.assertNotIn('active_release',updater.settings())
    def test_global_skill_updated_and_custom_copy_retained(self):
        source=self.repo/'.agents/skills/local-knowledge-library';source.mkdir(parents=True);(source/'SKILL.md').write_text('old skill')
        global_dir=self.base/'agent/local-knowledge-library';updater.link_skill(global_dir)
        envelope,raw=self.envelope();target=self.repo/'.updates/releases/0.4.1';updater.unpack(raw,envelope['payload'],target)
        cfg=updater.settings();self.assertEqual(updater.sync_skills(target,cfg),[]);self.assertIn('new skill',(global_dir/'SKILL.md').read_text())
        (global_dir/'SKILL.md').write_text('my personalized skill')
        self.assertTrue(updater.sync_skills(target,cfg));self.assertEqual((global_dir/'SKILL.md').read_text(),'my personalized skill')
    def test_remote_check_uses_signed_manifest_and_rejects_downgrade(self):
        envelope,_=self.envelope();release={'tag_name':'v0.4.1','assets':[{'name':'update-manifest.json','browser_download_url':'https://github.com/'+updater.REPOSITORY+'/releases/download/v0.4.1/update-manifest.json'}]}
        with patch.object(updater,'fetch',side_effect=[json.dumps(release).encode(),json.dumps(envelope).encode()]):self.assertEqual(updater.check(True)['phase'],'available')
        with patch.object(updater,'fetch',return_value=json.dumps({'tag_name':'v0.4.0'}).encode()):
            with self.assertRaisesRegex(ValueError,'低于'):updater.check(True)
    def test_anonymous_api_failure_uses_signed_asset_fallback(self):
        envelope,_=self.envelope()
        with patch.object(updater,'fetch',side_effect=[OSError('rate limited'),json.dumps(envelope).encode()]):
            self.assertEqual(updater.check(True)['phase'],'available')
    def test_manual_cli_check_bypasses_background_cache(self):
        with patch.object(sys,'argv',['updater.py','check']),patch.object(updater,'check',return_value={'ok':True}) as check:
            updater.main()
        check.assert_called_once_with(force=True)

if __name__=='__main__':unittest.main()
