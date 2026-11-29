"""Sharing changes verified without touching the real knowledge library."""
import asyncio,json,os,shutil,subprocess,sys,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
import core,pipeline,backup,shot_analysis,mcp_server

class SharingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.base=Path(self.tmp.name).resolve();self.home=self.base/'library';self.home.mkdir()
        self.patches=[patch.object(core,'ROOT',self.home),patch.object(core,'DATA',self.home/'data'),
            patch.object(core,'DB',self.home/'data/library.sqlite'),patch.object(pipeline,'CONFIG',self.home/'config.json')]
        for p in self.patches:p.start()
        core.init();self.cid='v_'+'a'*20
        core.ingest_record({'content_id':self.cid,'platform':'local','original_title':'测试资料','editor_title':'测试资料',
            'content_type':'article','original_body':'测试原文','points':['保存证据']})
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()
    def test_environment_separates_source_and_data(self):
        home=self.base/'other-library'
        code='import core,json;core.init();print(json.dumps([str(core.APP_ROOT),str(core.ROOT),str(core.DB)]))'
        p=subprocess.run([sys.executable,'-c',code],cwd=core.APP_ROOT/'app',env={**os.environ,'LOCAL_KB_HOME':str(home)},capture_output=True,text=True,check=True)
        app,root,db=json.loads(p.stdout);self.assertEqual(Path(root),home);self.assertNotEqual(app,root);self.assertTrue(Path(db).is_file())
    def test_updated_helpers_follow_release_preserving_external_asr(self):
        install=self.base/'install';old=install/'.updates/releases/old';old.mkdir(parents=True)
        saved={'network_python':str(old/'runtime/bin/python'),'asr_python':'/custom/python',
               'asr_model':'/personal/model','downloader_skill':str(install/'adapters/wechat/scripts/download.py')}
        core.atomic_json(pipeline.CONFIG,saved)
        before=pipeline.CONFIG.read_bytes()
        with patch.dict(os.environ,{'LOCAL_KB_INSTALL_ROOT':str(install)}):cfg=pipeline.config()
        self.assertEqual(cfg['network_python'],sys.executable)
        self.assertEqual(cfg['downloader_skill'],str(core.APP_ROOT/'adapters/wechat/scripts/download.py'))
        self.assertEqual(cfg['asr_python'],'/custom/python');self.assertEqual(cfg['asr_model'],'/personal/model')
        self.assertEqual(pipeline.CONFIG.read_bytes(),before)
    def test_read_returns_revision_and_conflicts_preserve_note(self):
        self.assertEqual(core.bounded_read(self.cid)['revision'],0)
        core.save_edit(self.cid,{'personal_notes':'先保存的笔记'},0)
        with self.assertRaises(RuntimeError):core.save_edit(self.cid,{'personal_notes':'过期修改'},0)
        self.assertEqual(core.get_content(self.cid)['personal_notes'],'先保存的笔记')
    def test_write_mcp_disabled_and_revision_guard(self):
        with patch.object(mcp_server,'ALLOW_WRITE',False):
            result=asyncio.run(mcp_server.list_tools(None,None));self.assertNotIn('edit_notes',[t.name for t in result.tools])
            with self.assertRaises(ValueError):mcp_server.dispatch('edit_notes',{'id':self.cid,'revision':0,'edit':{}})
        with patch.object(mcp_server,'ALLOW_WRITE',True):
            mcp_server.dispatch('edit_notes',{'id':self.cid,'revision':0,'edit':{'personal_notes':'MCP 笔记'}})
        self.assertEqual(core.bounded_read(self.cid)['revision'],1)
    def test_backup_restore_preserves_notes_and_relocates(self):
        core.save_edit(self.cid,{'personal_notes':'必须保留的手写笔记'},0)
        media=self.home/'media/a';media.mkdir(parents=True);(media/'data.txt').write_text('原件')
        core.atomic_json(media/'metadata.json',{'path':str(media/'data.txt')})
        core.atomic_json(self.home/'config.json',{'private_account':'excluded'})
        archive=self.base/'backup.zip';backup.create(archive);dest=self.base/'restored';backup.restore(archive,dest)
        ov=json.loads((dest/'data/overrides'/(self.cid+'.json')).read_text());self.assertEqual(ov['personal_notes'],'必须保留的手写笔记')
        self.assertEqual(json.loads((dest/'media/a/metadata.json').read_text())['path'],str(dest/'media/a/data.txt'))
        self.assertFalse((dest/'config.json').exists())
        with self.assertRaises(ValueError):backup.restore(archive,dest)
    def test_corrupt_backup_never_creates_target(self):
        source=self.base/'backup.zip';backup.create(source);bad=self.base/'bad.zip'
        with zipfile.ZipFile(source) as z,zipfile.ZipFile(bad,'w') as out:
            for name in z.namelist():out.writestr(name,z.read(name)+b'x' if name.endswith(self.cid+'.json') else z.read(name))
        dest=self.base/'bad-target'
        with self.assertRaises(ValueError):backup.restore(bad,dest)
        self.assertFalse(dest.exists())
    def test_windows_and_posix_paths_relocate_without_sibling_match(self):
        dest=str(self.base/'restored')
        self.assertEqual(backup.relocate(r'C:\Users\friend\library\media\source.mp4',r'C:\Users\friend\library',dest),str(Path(dest)/'media/source.mp4'))
        self.assertEqual(backup.relocate('/home/friend/library/media/source.mp4','/home/friend/library',dest),str(Path(dest)/'media/source.mp4'))
        self.assertEqual(backup.relocate(r'C:\Users\friend\library-other\video.mp4',r'C:\Users\friend\library',dest),r'C:\Users\friend\library-other\video.mp4')
    def test_worker_lock_coordinates_processes(self):
        env={**os.environ,'LOCAL_KB_HOME':str(self.home)}
        code="import core;\nwith core.file_lock('import-worker',False) as locked:print(locked)"
        with core.file_lock('import-worker'):
            p=subprocess.run([sys.executable,'-c',code],cwd=core.APP_ROOT/'app',env=env,capture_output=True,text=True,check=True)
        self.assertEqual(p.stdout.strip(),'False')
    def test_connection_closes(self):
        with core.connection() as c:c.execute('SELECT 1')
        import sqlite3
        with self.assertRaises(sqlite3.ProgrammingError):c.execute('SELECT 1')
    def test_future_index_version_is_not_downgraded(self):
        with core.connection() as c:c.execute("UPDATE settings SET value='999' WHERE key='index_version'")
        with self.assertRaises(RuntimeError):core.init()
        with core.connection() as c:self.assertEqual(c.execute("SELECT value FROM settings WHERE key='index_version'").fetchone()[0],'999')
    def test_real_scene_detection_bounded_range_and_cache(self):
        try:import scenedetect,cv2
        except ImportError:self.skipTest('optional analysis dependency not installed')
        ff=pipeline.find_fftool('ffmpeg')
        if not shutil.which(ff) and not Path(ff).is_file():self.skipTest('ffmpeg missing')
        media=self.home/'media';media.mkdir();video=media/'cuts.mp4'
        subprocess.run([ff,'-v','error','-y','-f','lavfi','-i','color=c=red:s=160x90:r=10:d=1',
            '-f','lavfi','-i','color=c=green:s=160x90:r=10:d=1','-f','lavfi','-i','color=c=blue:s=160x90:r=10:d=1',
            '-filter_complex','[0:v][1:v][2:v]concat=n=3:v=1:a=0[out]','-map','[out]','-c:v','mpeg4',str(video)],check=True)
        core.ingest_record({'content_id':self.cid,'platform':'local','original_title':'三镜头','editor_title':'三镜头',
            'media_file':str(video),'duration_seconds':3,'content_type':'video','segments':[{'start':1.1,'end':1.8,'text':'绿色证据'}]},force=True)
        result=shot_analysis.prepare(self.cid,.5,2.5,2);self.assertEqual(result['detected_shots'],3)
        self.assertEqual(result['exported_shots'],2);self.assertTrue(result['truncated'])
        data=json.loads((Path(result['directory'])/'shots.json').read_text())
        self.assertGreaterEqual(data['shots'][0]['start'],.5);self.assertLessEqual(data['shots'][-1]['end'],2.5)
        self.assertTrue(all(s['frames'] for s in data['shots']));self.assertTrue(data['shots'][1]['evidence'])
        self.assertTrue(shot_analysis.prepare(self.cid,.5,2.5,2)['cached'])
        with self.assertRaises(ValueError):shot_analysis.prepare(self.cid,float('nan'))

if __name__=='__main__':unittest.main()
