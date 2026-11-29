#!/usr/bin/env python3
"""Install into a repository venv; personal content always has its own home."""
import argparse,json,os,shutil,subprocess,sys,venv
from pathlib import Path

REPO=Path(__file__).resolve().parent

def main():
    if sys.version_info<(3,12):
        for name in ['python3.12','python3.13','python3.14']:
            candidate=shutil.which(name)
            if candidate:raise SystemExit(subprocess.call([candidate,str(REPO/'install.py'),*sys.argv[1:]]))
        raise SystemExit('需要 Python 3.12 或更新版本；请安装后使用相应 Python 命令运行。')
    p=argparse.ArgumentParser()
    p.add_argument('--home',help='个人资料目录；更新时沿用上次安装的目录')
    p.add_argument('--analysis',action='store_true',help='安装本机镜头检测与关键帧导出')
    p.add_argument('--asr',action='store_true',help='安装本地语音转写引擎，不下载模型')
    p.add_argument('--updates',choices=['off','check','auto'],help='自动更新：关闭、检查或空闲时安装；默认只检查')
    p.add_argument('--ffmpeg');p.add_argument('--ffprobe');p.add_argument('--asr-model');p.add_argument('--asr-python')
    a=p.parse_args()
    settings=REPO/'.local-install.json'
    previous=json.loads(settings.read_text(encoding='utf-8')) if settings.is_file() else {}
    if previous.get('active_release'):
        raise SystemExit('此安装已使用自动更新版本。请用 python3 kb.py update apply 更新；配置更新模式用 update configure --mode auto。')
    home=Path(a.home or os.environ.get('LOCAL_KB_HOME') or previous.get('home') or Path.home()/'LocalKnowledgeLibrary').expanduser().resolve()
    if home==REPO or home.is_relative_to(REPO):raise SystemExit('个人资料目录必须在源码仓库之外。')
    runtime=REPO/'runtime'
    python=runtime/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    valid=python.is_file() and subprocess.run([str(python),'-m','pip','--version'],capture_output=True).returncode==0
    if not valid:venv.EnvBuilder(with_pip=True,symlinks=os.name!='nt',clear=True).create(runtime)
    subprocess.run([str(python),'-m','pip','install','-r',str(REPO/'app/requirements.txt')],check=True)
    if a.analysis:subprocess.run([str(python),'-m','pip','install','-r',str(REPO/'app/requirements-analysis.txt')],check=True)
    if a.asr:subprocess.run([str(python),'-m','pip','install','-r',str(REPO/'app/requirements-asr.txt')],check=True)
    env={**os.environ,'LOCAL_KB_HOME':str(home),'PYTHONUTF8':'1'}
    args=[str(python),str(REPO/'app/bootstrap.py')]
    for option in ['ffmpeg','ffprobe','asr_model','asr_python']:
        value=getattr(a,option)
        if value:args += ['--'+option.replace('_','-'),value]
    subprocess.run(args,env=env,check=True)
    settings=REPO/'.local-install.json'
    features={**previous.get('features',{}),'analysis':a.analysis or previous.get('features',{}).get('analysis',False),'asr':a.asr or previous.get('features',{}).get('asr',False)}
    settings.write_text(json.dumps({**previous,'schema':2,'home':str(home),'update_mode':a.updates or previous.get('update_mode','check'),'features':features},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    subprocess.run([str(python),'-c','import updater;updater.register_install(updater.manager_root())'],cwd=REPO/'app',env={**env,'LOCAL_KB_INSTALL_ROOT':str(REPO)},check=True)
    command=[str(Path(getattr(sys,'_base_executable',sys.executable)).resolve()),str(REPO/'kb.py'),'mcp']
    (REPO/'.mcp.local.json').write_text(json.dumps({'mcpServers':{'knowledge-library':{
        'command':command[0],'args':command[1:],'env':{'LOCAL_KB_HOME':str(home)}}}},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('安装完成。个人资料目录：'+str(home))
    print('下一步：python3 kb.py doctor；python3 kb.py start')
    print('只读 MCP 配置已生成 .mcp.local.json；不会自动修改任何 Agent 的全局配置。')

if __name__=='__main__':main()
