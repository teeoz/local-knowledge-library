import json,os,signal,urllib.request
from start import health
import core

def main():
    p=core.DATA/'server.json'
    if not p.exists():print('知识库服务未运行。');return
    r=json.loads(p.read_text())
    if r.get('library_id')!=core.LIBRARY_ID or health(r['port']).get('library_id')!=core.LIBRARY_ID:
        raise SystemExit('没有找到属于此知识库的服务，请检查启动状态。')
    control=core.DATA/'server-control.json'
    if control.is_file():
        token=json.loads(control.read_text(encoding='utf-8')).get('token')
        req=urllib.request.Request(f"http://127.0.0.1:{r['port']}/api/update/shutdown",data=b'{}',headers={'X-KB-Token':token})
        with urllib.request.urlopen(req,timeout=10) as response:response.read()
    else:os.kill(int(r['pid']),signal.SIGTERM)
    print('知识库服务已停止。')

if __name__=='__main__':main()
