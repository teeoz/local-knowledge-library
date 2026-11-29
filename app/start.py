"""Launch only this library; independent installations may coexist."""
import argparse,json,socket,subprocess,sys,time,urllib.request
import core

def health(port):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health',timeout=1) as r:return json.loads(r.read())
    except Exception:return {}

def main():
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8766);a=p.parse_args()
    if not 1024<=a.port<=65535:raise SystemExit('端口需为 1024–65535')
    state=core.DATA/'server.json'
    if state.exists():
        prior=json.loads(state.read_text());port=prior.get('port',a.port)
        if health(port).get('library_id')==core.LIBRARY_ID:
            print(f'http://127.0.0.1:{port}/');return
    for port in range(a.port,min(a.port+20,65536)):
        if health(port).get('library_id')==core.LIBRARY_ID:
            print(f'http://127.0.0.1:{port}/');return
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            try:sock.bind(('127.0.0.1',port));break
            except OSError:continue
    else:raise SystemExit('附近端口均已占用，请使用 --port 指定其他端口')
    core.DATA.mkdir(parents=True,exist_ok=True)
    with (core.DATA/'server.log').open('ab') as log:
        process=subprocess.Popen([sys.executable,str(core.APP_ROOT/'app/server.py'),'--port',str(port)],
            stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
    for _ in range(50):
        if health(port).get('library_id')==core.LIBRARY_ID:
            print(f'http://127.0.0.1:{port}/');return
        if process.poll() is not None:break
        time.sleep(.2)
    raise SystemExit('启动未完成，请检查个人资料目录的 data/server.log')

if __name__=='__main__':main()
