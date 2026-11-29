"""Signed, side-by-side releases with a stable launcher and personal data home."""
import argparse,base64,hashlib,json,os,re,shutil,subprocess,sys,threading,time,urllib.parse,urllib.request,uuid,venv,zipfile
from contextlib import contextmanager
from pathlib import Path,PurePosixPath
import core

REPOSITORY='teeoz/local-knowledge-library'
MAX_PACKAGE=32*1024*1024
LOCAL_MUTEX=threading.Lock()

def manager_root():
    return Path(os.environ.get('LOCAL_KB_INSTALL_ROOT') or core.APP_ROOT).resolve()

def read_json(path,default=None):
    try:return json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:return {} if default is None else default

def version(value):
    match=re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)',str(value))
    if not match:raise ValueError('版本号无效')
    return tuple(int(n) for n in match.groups())

def current_version():
    try:return (core.APP_ROOT/'VERSION').read_text(encoding='utf-8').strip()
    except OSError:return '0.0.0'

def settings():return read_json(manager_root()/'.local-install.json')

def state():return read_json(manager_root()/'.updates/state.json')

def write_state(**fields):
    value=state();value.update(fields);core.atomic_json(manager_root()/'.updates/state.json',value);return value

def configured():
    cfg=settings()
    return bool(cfg.get('home')) and Path(cfg['home']).resolve()!=manager_root() and not Path(cfg['home']).resolve().is_relative_to(manager_root())

def configure(mode):
    if mode not in ('off','check','auto'):raise ValueError('更新模式无效')
    if not configured():raise ValueError('请先通过独立安装器配置源码仓库之外的资料目录')
    cfg=settings();cfg['update_mode']=mode;core.atomic_json(manager_root()/'.local-install.json',cfg)
    return status()

def safe_url(url,kind='asset'):
    parsed=urllib.parse.urlsplit(url)
    prefix='/'+REPOSITORY+'/releases/download/'
    valid=parsed.scheme=='https' and not parsed.username and not parsed.password and parsed.port in (None,443)
    if kind=='api':valid=valid and parsed.hostname=='api.github.com' and parsed.path=='/repos/'+REPOSITORY+'/releases/latest'
    else:valid=valid and parsed.hostname=='github.com' and (parsed.path.startswith(prefix) or parsed.path=='/'+REPOSITORY+'/releases/latest/download/update-manifest.json')
    if not valid:raise ValueError('更新来源无效')
    return url

def fetch(url,limit,kind='asset'):
    safe_url(url,kind)
    # No ambient cookies, credential stores, proxies or account tokens.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request=urllib.request.Request(url,headers={'User-Agent':'local-knowledge-library-updater','Accept':'application/vnd.github+json' if kind=='api' else 'application/octet-stream'})
    with opener.open(request,timeout=30) as response:
        final=urllib.parse.urlsplit(response.url)
        if final.scheme!='https' or final.hostname not in ('api.github.com','github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'):
            raise ValueError('更新下载重定向无效')
        body=response.read(limit+1)
        if len(body)>limit:raise ValueError('更新包超过大小限制')
        return body

def verify_manifest(envelope,trust=None):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    trust=trust or read_json(core.APP_ROOT/'app/update-public-key.json')
    if envelope.get('key_id')!=trust.get('key_id'):raise ValueError('更新签名密钥不匹配')
    payload=envelope.get('payload')
    raw=json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
    try:Ed25519PublicKey.from_public_bytes(base64.b64decode(trust['public_key'],validate=True)).verify(base64.b64decode(envelope['signature'],validate=True),raw)
    except Exception:raise ValueError('更新签名校验失败') from None
    if payload.get('schema')!='local-kb-update/1' or payload.get('repository')!=REPOSITORY:raise ValueError('更新清单不兼容')
    version(payload['version']);safe_url(payload['url'])
    if not re.fullmatch(r'[0-9a-f]{64}',payload.get('sha256','')) or not 0<int(payload['bytes'])<=MAX_PACKAGE:raise ValueError('更新包清单无效')
    return payload

def check(force=False):
    if not configured():return status()
    prior=state()
    if not force and time.time()-prior.get('checked_at',0)<6*3600:return status()
    fallback=None
    try:release=json.loads(fetch('https://api.github.com/repos/'+REPOSITORY+'/releases/latest',256*1024,'api'))
    except Exception:
        # Release assets also work when anonymous API quota is exhausted.
        fallback=json.loads(fetch('https://github.com/'+REPOSITORY+'/releases/latest/download/update-manifest.json',128*1024))
        verified=verify_manifest(fallback)
        release={'tag_name':'v'+verified['version'],'body':verified.get('notes',''),'assets':[{'name':'update-manifest.json','browser_download_url':'https://github.com/'+REPOSITORY+'/releases/latest/download/update-manifest.json'}]}
    if release.get('draft') or release.get('prerelease'):raise ValueError('只检查稳定发布版本')
    tag=release['tag_name'];remote=version(tag);local=version(current_version())
    seen=version(prior.get('highest_version') or current_version())
    if remote<seen:raise ValueError('远端版本低于已见版本，已忽略')
    asset=next((a for a in release.get('assets',[]) if a['name']=='update-manifest.json'),None)
    if remote>local and not asset:
        write_state(checked_at=time.time(),latest_version=tag.lstrip('v'),phase='manual',message='这个版本没有签名更新包，请查看发布说明手动升级',release_url='https://github.com/'+REPOSITORY+'/releases/tag/'+tag)
        return status()
    payload=None;envelope=None
    if asset:
        envelope=fallback or json.loads(fetch(asset['browser_download_url'],128*1024));payload=verify_manifest(envelope)
        if version(payload['version'])!=remote:raise ValueError('版本与签名清单不一致')
    write_state(checked_at=time.time(),latest_version=tag.lstrip('v'),highest_version=tag.lstrip('v'),
        envelope=envelope,phase='available' if remote>local else 'current',message='发现新版' if remote>local else '当前已是最新稳定版',
        release_url='https://github.com/'+REPOSITORY+'/releases/tag/'+tag,notes=str(release.get('body') or '')[:4000])
    return status()

def source_files(root):
    root=Path(root);listing=root/'release-files.json'
    if listing.is_file():return read_json(listing)['files']
    if (root/'.git').is_dir():
        result=subprocess.run(['git','-C',str(root),'ls-files','-z'],capture_output=True,check=True)
        names=[n.decode('utf-8') for n in result.stdout.split(b'\0') if n]
    else:
        ignored={'runtime','.updates','.git','__pycache__','data','media','inbox','exports','文章档案','学习笔记','知识卡片'}
        names=[p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and not any(n in ignored for n in p.relative_to(root).parts) and not p.name.startswith('.') and p.name not in ('config.json','ocr')]
    return {name:core.file_hash(root/name) for name in names if (root/name).is_file() and name!='release-files.json'}

def register_install(root):
    files=source_files(root);core.atomic_json(Path(root)/'.updates/baseline.json',{'files':files})

def link_skill(directory):
    """Explicitly register a dedicated Agent skill folder, preserving custom copies."""
    target=Path(directory).expanduser().resolve()
    if target.name!='local-knowledge-library' or target.is_relative_to(manager_root()):raise ValueError('请指定 Agent 技能目录下专用的 local-knowledge-library 文件夹')
    file=target/'SKILL.md'
    if file.exists():raise ValueError('技能目录已有内容，请先让 Agent 检查原有副本；不会覆盖')
    source=(core.APP_ROOT/'.agents/skills/local-knowledge-library/SKILL.md').read_text(encoding='utf-8')
    source+='\n本机安装根目录：`'+str(manager_root())+'`。每次开始使用先运行 `python3 "'+str(manager_root()/'kb.py')+'" skill`，读取当前启用版本的 Skill。\n'
    target.mkdir(parents=True,exist_ok=True);file.write_text(source,encoding='utf-8')
    cfg=settings();links=cfg.get('skill_links',[]);links.append({'directory':str(target),'sha256':core.file_hash(file)})
    cfg['skill_links']=links;core.atomic_json(manager_root()/'.local-install.json',cfg)
    return {'ok':True,'path':str(file)}

def sync_skills(target,cfg):
    # Global instructions retain a stable launcher path as releases change.
    warnings=[];links=[]
    for entry in cfg.get('skill_links',[]):
        file=Path(entry['directory'])/'SKILL.md'
        if not file.is_file() or core.file_hash(file)!=entry['sha256']:
            warnings.append('已保留自定义 Skill：'+str(file));links.append(entry);continue
        text=(target/'.agents/skills/local-knowledge-library/SKILL.md').read_text(encoding='utf-8')
        text+='\n本机安装根目录：`'+str(manager_root())+'`。每次开始使用先运行 `python3 "'+str(manager_root()/'kb.py')+'" skill`，读取当前启用版本的 Skill。\n'
        backup=file.with_name('SKILL.previous.md');backup.write_bytes(file.read_bytes())
        temp=file.with_name('SKILL.md.tmp');temp.write_text(text,encoding='utf-8');temp.replace(file)
        links.append({**entry,'sha256':core.file_hash(file)})
    cfg['skill_links']=links;return warnings

def custom_changes(root,baseline=None):
    root=Path(root);files=(baseline or read_json(root/'.updates/baseline.json')).get('files')
    if files is None:files=source_files(root)
    changed=[name for name,h in files.items() if not (root/name).is_file() or (root/name).is_symlink() or core.file_hash(root/name)!=h]
    if (root/'.git').is_dir():
        p=subprocess.run(['git','-C',str(root),'status','--porcelain','--untracked-files=normal'],capture_output=True,text=True,check=True)
        if p.stdout.strip():changed.extend(p.stdout.strip().splitlines())
        origin=subprocess.run(['git','-C',str(root),'remote','get-url','origin'],capture_output=True,text=True)
        if origin.returncode or not re.fullmatch(r'(?:https://github.com/|git@github.com:)'+re.escape(REPOSITORY)+r'(?:\.git)?',origin.stdout.strip()):changed.append('使用自定义仓库来源')
    # New files inside application/skills may be personal extensions.
    for folder in ('app','.agents/skills'):
        for p in (root/folder).rglob('*'):
            name=p.relative_to(root).as_posix()
            if p.is_file() and name not in files and p.name!='ocr' and '__pycache__' not in p.parts and not p.name.endswith(('.pyc','.pyo')):changed.append(name)
    return list(dict.fromkeys(changed))[:30]

def status():
    cfg=settings();value=state();active=Path(cfg.get('active_release') or manager_root())
    return {'installed_version':current_version(),'latest_version':value.get('latest_version'),
        'mode':cfg.get('update_mode','check'),'supported':configured(),'phase':value.get('phase','unchecked'),
        'message':value.get('message','尚未检查更新' if configured() else '此库还未接入独立更新安装'),
        'release_url':value.get('release_url'),'notes':value.get('notes',''),'checked_at':value.get('checked_at'),
        'active_release':str(active),'previous_version':cfg.get('previous_version'),'skill_notice':'更新后让 Agent 重新读取新版 Skill；全局副本需登记同步'}

def unpack(raw,payload,target):
    import io
    if len(raw)!=int(payload['bytes']) or hashlib.sha256(raw).hexdigest()!=payload['sha256']:raise ValueError('更新包校验失败')
    target=Path(target);target.mkdir(parents=True,exist_ok=False)
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names=z.namelist();top='local-knowledge-library-'+payload['version']+'/'
            if len(names)>2000 or len(names)!=len(set(names)):raise ValueError('更新包文件列表无效')
            total=0
            for info in z.infolist():
                name=info.filename
                if not name.startswith(top):raise ValueError('更新包根目录无效')
                relative=name[len(top):];parts=PurePosixPath(relative).parts
                if not relative:continue
                if PurePosixPath(relative).is_absolute() or '..' in parts or '\\' in relative or ':' in relative:raise ValueError('更新包路径无效')
                if parts[0] in ('runtime','.git','.updates','data','media','config.json','.local-install.json'):raise ValueError('更新包含本机文件')
                if (info.external_attr>>16)&0o170000==0o120000:raise ValueError('更新包不允许符号链接')
                total+=info.file_size
                if total>64*1024*1024:raise ValueError('更新包解压大小无效')
                p=target.joinpath(*parts)
                if info.is_dir():p.mkdir(parents=True,exist_ok=True)
                else:p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(z.read(info))
        files=read_json(target/'release-files.json')['files']
        actual={p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()}
        if actual!=set(files)|{'release-files.json'}:raise ValueError('源码文件清单不一致')
        if any(core.file_hash(target/n)!=h for n,h in files.items()):raise ValueError('源码文件哈希不一致')
        if (target/'VERSION').read_text().strip()!=payload['version']:raise ValueError('更新包版本不一致')
    except Exception:shutil.rmtree(target,ignore_errors=True);raise
    return target

def prepare():
    envelope=state().get('envelope')
    if not envelope:raise ValueError('请先检查可用的签名稳定版本')
    payload=verify_manifest(envelope)
    if version(payload['version'])<=version(current_version()):return None
    if payload.get('index_version')!=core.INDEX_VERSION or payload.get('data_migration',True):raise ValueError('新版涉及资料迁移，请交给 Agent 手动升级')
    if payload.get('launcher_version',1)!=1:raise ValueError('新版需要升级安装入口，请交给 Agent 手动升级')
    if sys.version_info[:2]<tuple(payload.get('python_min',[3,12])):raise ValueError('新版需要更新 Python，请手动升级')
    cfg=settings();active=Path(cfg.get('active_release') or manager_root())
    changes=custom_changes(active)
    if changes:raise ValueError('发现自定义源码，已保留：'+', '.join(changes[:8]))
    releases=manager_root()/'.updates/releases';releases.mkdir(parents=True,exist_ok=True)
    prepared=state().get('prepared_path')
    final=Path(prepared) if prepared else releases/payload['version']
    if not final.resolve().is_relative_to(releases.resolve()):raise ValueError('准备版本路径无效')
    marker=final/'.ready.json'
    if marker.is_file() and read_json(marker).get('sha256')==payload['sha256']:
        if custom_changes(final):raise ValueError('已准备版本的源码发生变化')
        return final
    stage=releases/(payload['version']+'-'+uuid.uuid4().hex[:8])
    write_state(phase='downloading',message='正在下载并校验新版')
    unpack(fetch(payload['url'],MAX_PACKAGE),payload,stage)
    try:
        write_state(phase='preparing',message='正在准备新版运行环境，当前版本继续可用')
        # Resolve the real base executable so uv/Python framework relocations work.
        base=Path(getattr(sys,'_base_executable',sys.executable)).resolve()
        result=subprocess.run([str(base),'-m','venv','--symlinks' if os.name!='nt' else '--copies',str(stage/'runtime')],capture_output=True,timeout=120)
        if result.returncode:raise RuntimeError('新版运行环境创建失败，当前版本保留')
        python=stage/'runtime'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
        requirements=['requirements.txt']
        for flag,name in [('analysis','requirements-analysis.txt'),('asr','requirements-asr.txt')]:
            if cfg.get('features',{}).get(flag):requirements.append(name)
        command=[str(python),'-m','pip','install']
        for name in requirements:command+=['-r',str(stage/'app'/name)]
        result=subprocess.run(command,capture_output=True,timeout=1200)
        if result.returncode:raise RuntimeError('新版依赖准备失败，当前版本保留，可稍后重试')
        # Smoke check in a disposable home: do not migrate or write personal data.
        probe_home=stage/'.probe-home';env={**os.environ,'LOCAL_KB_HOME':str(probe_home),'PYTHONUTF8':'1'}
        result=subprocess.run([str(python),str(stage/'app/kb.py'),'stats'],env=env,capture_output=True,timeout=60)
        if result.returncode:raise RuntimeError('新版自检失败，当前版本保留')
        shutil.rmtree(probe_home,ignore_errors=True)
        register_install(stage);core.atomic_json(stage/'.ready.json',{'sha256':payload['sha256'],'version':payload['version']})
        write_state(prepared_path=str(stage),phase='ready',message='新版已准备，等待空闲时切换')
        # venv executable scripts embed their absolute stage path; keep it stable.
        return stage
    except Exception:shutil.rmtree(stage,ignore_errors=True);raise

def busy_reason():
    operations=core.active_operations()
    if operations:return '有任务正在进行：'+operations[0]['kind']
    with core.connection() as c:
        if c.execute("SELECT 1 FROM jobs WHERE status IN ('queued','processing') LIMIT 1").fetchone():return '资料导入尚未完成'
    for p in (core.DATA/'ai/tasks').glob('*.json'):
        t=read_json(p)
        if t.get('status') in ('queued','running','pending'):return 'AI 学习尚未完成'
    now=time.time()
    for p in (core.DATA/'update-clients').glob('*.json'):
        value=read_json(p)
        if now-value.get('at',0)<75 and value.get('dirty'):return '网页中有尚未保存的笔记'
    return ''

@contextmanager
def reserve_idle():
    gate=core.DATA/'maintenance.json'
    with core.file_lock('activity'):
        reason=busy_reason()
        if reason:raise RuntimeError(reason+'，稍后更新')
        core.atomic_json(gate,{'pid':os.getpid(),'started':time.time()})
    try:yield
    finally:gate.unlink(missing_ok=True)

def stop_running():
    from start import health
    prior=read_json(core.DATA/'server.json');port=prior.get('port')
    if not port or health(port).get('library_id')!=core.LIBRARY_ID:return None
    # Authenticated shutdown works on Windows and waits for requests to finish.
    secret=read_json(core.DATA/'server-control.json').get('token')
    if not secret:raise RuntimeError('旧服务需先手动停止，再启用新版')
    request=urllib.request.Request(f'http://127.0.0.1:{port}/api/update/shutdown',data=b'{}',headers={'X-KB-Token':secret})
    with urllib.request.urlopen(request,timeout=10) as r:r.read()
    for _ in range(100):
        if not health(port).get('ok'):return port
        time.sleep(.1)
    raise RuntimeError('旧服务仍在结束，请稍后重试')

def activate(target,target_version,rollback=False):
    cfg=settings();old=cfg.get('active_release') or str(manager_root());oldversion=current_version()
    if custom_changes(Path(old)):raise RuntimeError('发现自定义源码，暂停自动切换')
    with reserve_idle():
        port=stop_running()
        updated={**cfg,'active_release':str(target),'previous_release':old,'previous_version':oldversion}
        if rollback:updated['update_mode']='check'
        core.atomic_json(manager_root()/'.local-install.json',updated)
    if port:
        try:
            env={**os.environ,'LOCAL_KB_HOME':str(core.ROOT),'LOCAL_KB_INSTALL_ROOT':str(manager_root()),'PYTHONUTF8':'1'}
            result=subprocess.run([sys.executable,str(manager_root()/'kb.py'),'start','--port',str(port)],env=env,capture_output=True,timeout=45)
            from start import health
            if result.returncode or health(port).get('app_version')!=target_version:raise RuntimeError('新版服务健康检查失败')
        except Exception:
            try:stop_running()
            except Exception:pass
            core.atomic_json(manager_root()/'.local-install.json',cfg)
            subprocess.run([sys.executable,str(manager_root()/'kb.py'),'start','--port',str(port)],capture_output=True,timeout=45)
            raise RuntimeError('新版启动失败，已退回上一版程序') from None
    updated=settings()
    try:warnings=sync_skills(target,updated)
    except OSError:warnings=['部分全局 Skill 无法写入，请让 Agent 重新读取当前 Skill']
    core.atomic_json(manager_root()/'.local-install.json',updated)
    write_state(phase='rolled_back' if rollback else 'updated',message=('已退回上一版，自动安装已暂停' if rollback else '新版已启用，请让 Agent 重新读取 Skill')+('；'+warnings[0] if warnings else ''),active_version=target_version)
    return {'ok':True,'version':target_version,'restart':port is not None,'skill_path':str(target/'.agents/skills/local-knowledge-library/SKILL.md')}

def apply():
    if not configured():raise ValueError('尚未配置独立安装')
    with core.file_lock('update-install',False) as acquired:
        if not acquired:raise RuntimeError('已有更新正在处理')
        try:
            check(force=True);target=prepare()
            if not target:return {'ok':True,'message':'当前已是最新稳定版'}
            return activate(target,(target/'VERSION').read_text().strip())
        except Exception as e:
            write_state(phase='deferred' if isinstance(e,RuntimeError) and '稍后更新' in str(e) else 'error',message=str(e))
            raise

def rollback():
    with core.file_lock('update-install',False) as acquired:
        if not acquired:raise RuntimeError('已有更新正在处理')
        cfg=settings();target=Path(cfg.get('previous_release') or '')
        if not cfg.get('previous_release') or not (target/'VERSION').is_file():raise ValueError('尚无可用的上一版程序')
        if custom_changes(target):raise ValueError('上一版源码已修改，不能自动回退')
        return activate(target,(target/'VERSION').read_text().strip(),True)

def heartbeat(client,dirty):
    if not re.fullmatch(r'[0-9a-f]{32}',client) or not isinstance(dirty,bool):raise ValueError('网页状态无效')
    core.atomic_json(core.DATA/'update-clients'/(client+'.json'),{'at':time.time(),'dirty':dirty})

def request(action):
    if action not in ('check','apply','rollback'):raise ValueError('更新操作无效')
    if not LOCAL_MUTEX.acquire(False):return {'ok':True,'message':'正在处理更新请求'}
    def run():
        try:
            if action=='check':check(force=True)
            else:
                python=Path(sys.executable)
                log=manager_root()/'.updates/worker.log';log.parent.mkdir(parents=True,exist_ok=True)
                env={**os.environ,'LOCAL_KB_HOME':str(core.ROOT),'LOCAL_KB_INSTALL_ROOT':str(manager_root()),'PYTHONUTF8':'1'}
                with log.open('ab') as output:
                    subprocess.Popen([str(python),str(core.APP_ROOT/'app/updater.py'),action],env=env,stdin=subprocess.DEVNULL,stdout=output,stderr=output,start_new_session=True)
        except Exception as e:write_state(phase='error',message='更新检查未完成：'+type(e).__name__)
        finally:LOCAL_MUTEX.release()
    threading.Thread(target=run,daemon=True).start();return {'ok':True,'message':'已开始检查' if action=='check' else '已安排更新任务'}

def background(stop_event):
    def loop():
        while not stop_event.wait(3 if not state().get('checked_at') else 30):
            if not configured() or settings().get('update_mode','check')=='off':continue
            try:
                with core.file_lock('update-install',False) as acquired:
                    if not acquired:continue
                check()
                if settings().get('update_mode')=='auto' and state().get('phase') in ('available','deferred','ready'):
                    if not busy_reason():request('apply')
            except Exception as e:
                write_state(checked_at=time.time(),phase='error',message='连接更新源失败，可稍后再检查：'+type(e).__name__)
    threading.Thread(target=loop,daemon=True).start()

def main():
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['status','check','apply','rollback','configure','link-skill']);parser.add_argument('--mode',choices=['off','check','auto']);parser.add_argument('--directory')
    args=parser.parse_args();core.init()
    try:
        result=configure(args.mode) if args.action=='configure' else link_skill(args.directory) if args.action=='link-skill' else check(force=True) if args.action=='check' else globals()[args.action]()
        print(core.dump(result))
    except Exception as e:print(core.dump({'ok':False,'error':str(e)}));raise SystemExit(1)

if __name__=='__main__':main()
