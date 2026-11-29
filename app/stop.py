import json,os,signal
from start import health
import core

def main():
    p=core.DATA/'server.json'
    if not p.exists():print('知识库服务未运行。');return
    r=json.loads(p.read_text())
    if r.get('library_id')!=core.LIBRARY_ID or health(r['port']).get('library_id')!=core.LIBRARY_ID:
        raise SystemExit('没有找到属于此知识库的服务，请检查启动状态。')
    os.kill(int(r['pid']),signal.SIGTERM);print('知识库服务已停止。')

if __name__=='__main__':main()
