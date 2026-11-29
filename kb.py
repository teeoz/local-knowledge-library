#!/usr/bin/env python3
"""Portable entry point; choose one personal library for every subprocess."""
import argparse,json,os,subprocess,sys
from pathlib import Path

REPO=Path(__file__).resolve().parent

def main():
    p=argparse.ArgumentParser(description='本地知识库',add_help=False)
    p.add_argument('--home');p.add_argument('command',nargs='?',default='help')
    a,rest=p.parse_known_args()
    if a.command in ('help','-h','--help'):
        print('python3 kb.py [--home 个人资料目录] start|stop|mcp|doctor|search|read|locate|author|import|jobs|edit|clips|save-clip|analyze-video|backup|restore|stats')
        print('命令参数：python3 kb.py search --help；安装：python3 install.py --analysis');return
    python=REPO/'runtime'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not python.is_file():raise SystemExit('尚未安装，请先运行 python3 install.py')
    config=REPO/'.local-install.json'
    settings=json.loads(config.read_text(encoding='utf-8')) if config.exists() else {}
    home=a.home or os.environ.get('LOCAL_KB_HOME') or settings.get('home')
    if not home:raise SystemExit('请先安装，或用 --home 指定个人资料目录')
    env={**os.environ,'LOCAL_KB_HOME':str(Path(home).expanduser().resolve()),'PYTHONUTF8':'1'}
    script={'start':'start.py','stop':'stop.py','mcp':'mcp_server.py'}.get(a.command,'kb.py')
    args=rest if a.command in ('start','stop','mcp') else [a.command,*rest]
    raise SystemExit(subprocess.call([str(python),str(REPO/'app'/script),*args],env=env))

if __name__=='__main__':main()
