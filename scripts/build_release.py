"""Build and sign a source release; private key is always supplied externally."""
import argparse,base64,hashlib,json,subprocess,zipfile
from pathlib import Path
from cryptography.hazmat.primitives import serialization

def build(repo,destination,key_path):
    repo=Path(repo).resolve();destination=Path(destination).resolve();key_path=Path(key_path).resolve()
    if key_path.is_relative_to(repo) or destination.is_relative_to(repo):raise ValueError('签名密钥和发布包必须位于源码仓库外')
    v=(repo/'VERSION').read_text().strip();destination.mkdir(parents=True,exist_ok=True)
    p=subprocess.run(['git','-C',str(repo),'ls-files','-z'],capture_output=True,check=True)
    names=[n.decode() for n in p.stdout.split(b'\0') if n];files={}
    for n in names:
        path=repo/n
        if not path.is_file() or path.is_symlink():raise ValueError('源码文件缺失或是符号链接：'+n)
        files[n]=hashlib.sha256(path.read_bytes()).hexdigest()
    key=serialization.load_pem_private_key(key_path.read_bytes(),password=None)
    trust=json.loads((repo/'app/update-public-key.json').read_text())
    if base64.b64encode(key.public_key().public_bytes_raw()).decode()!=trust['public_key']:raise ValueError('签名密钥与仓库公钥不一致')
    archive=destination/('local-knowledge-library-'+v+'.zip');top='local-knowledge-library-'+v+'/'
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for n in names:z.write(repo/n,top+n)
        z.writestr(top+'release-files.json',json.dumps({'schema':1,'files':files},sort_keys=True,ensure_ascii=False))
    payload={'schema':'local-kb-update/1','repository':'teeoz/local-knowledge-library','version':v,
        'url':'https://github.com/teeoz/local-knowledge-library/releases/download/v'+v+'/'+archive.name,
        'bytes':archive.stat().st_size,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
        'python_min':[3,12],'index_version':5,'data_migration':False,'launcher_version':1,
        'notes':'稳定版 '+v+'，具体更新说明见 GitHub 发布页。'}
    raw=json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
    envelope={'key_id':trust['key_id'],'payload':payload,'signature':base64.b64encode(key.sign(raw)).decode()}
    (destination/'update-manifest.json').write_text(json.dumps(envelope,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return {'archive':str(archive),'manifest':str(destination/'update-manifest.json'),'files':len(files),'version':v}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--destination',required=True);p.add_argument('--signing-key',required=True);a=p.parse_args()
    print(json.dumps(build(Path(__file__).resolve().parents[1],a.destination,a.signing_key)))
