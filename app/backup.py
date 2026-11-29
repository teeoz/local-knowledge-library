"""Portable backup with verified restore into a new personal directory."""
import hashlib,json,os,shutil,tempfile,zipfile
from pathlib import Path,PurePosixPath,PureWindowsPath
import core

DIRECTORIES=['data/records','data/overrides','data/history','data/ai/saved','data/clips','media','文章档案','学习笔记','知识卡片']

def create(destination):
    target=Path(destination).expanduser().resolve()
    if target.exists():raise ValueError('备份文件已存在，请换一个文件名')
    if target.is_relative_to(core.ROOT):raise ValueError('备份应存到个人资料目录之外')
    with core.file_lock('import-worker',blocking=False) as acquired:
        if not acquired:raise RuntimeError('导入正在进行，请完成后再备份')
        with core.LOCK,core.file_lock('edit'):
            external=[p for p in core.asset_paths() if Path(p).is_file() and not Path(p).resolve().is_relative_to(core.ROOT)]
            if external:raise ValueError('存在仓库外引用的附件，完整备份前请先归档到个人资料目录：'+str(len(external))+' 个文件')
            files=[]
            for name in DIRECTORIES:
                for path in sorted((core.ROOT/name).rglob('*')):
                    if path.is_symlink():raise ValueError('备份目录包含符号链接，请先检查 '+str(path))
                    if path.is_file() and path.name!='worker-input.json':files.append(path)
            target.parent.mkdir(parents=True,exist_ok=True)
            temp=target.with_name(target.name+'.tmp')
            try:
                manifest={'schema':'local-kb-backup/1','source_home':str(core.ROOT),'created':core.now(),'files':[]}
                with zipfile.ZipFile(temp,'w',compression=zipfile.ZIP_DEFLATED) as z:
                    for path in files:
                        name=path.relative_to(core.ROOT).as_posix();z.write(path,name)
                        manifest['files'].append({'path':name,'bytes':path.stat().st_size,'sha256':core.file_hash(path)})
                    z.writestr('backup-manifest.json',core.dump(manifest))
                temp.replace(target)
            finally:temp.unlink(missing_ok=True)
    return {'ok':True,'path':str(target),'files':len(files),'bytes':target.stat().st_size,
            'excluded':['config.json','runtime','database index','exports/cache','unfinished tasks']}

def relocate(value,old,new):
    if isinstance(value,str):
        if value==old:return new
        if value.startswith((old+'/',old+'\\')):
            relative=value[len(old)+1:]
            parts=PureWindowsPath(relative).parts if '\\' in old else PurePosixPath(relative).parts
            return str(Path(new).joinpath(*parts))
        return value
    if isinstance(value,list):return [relocate(v,old,new) for v in value]
    if isinstance(value,dict):return {k:relocate(v,old,new) for k,v in value.items()}
    return value

def restore(archive,home):
    target=Path(home).expanduser().resolve();source=Path(archive).expanduser().resolve()
    if target.exists():raise ValueError('恢复目标必须是不存在的新目录，避免覆盖现有知识库')
    target.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix='.kb-restore-',dir=target.parent))
    try:
        with zipfile.ZipFile(source) as z:
            m=json.loads(z.read('backup-manifest.json'))
            if m.get('schema')!='local-kb-backup/1':raise ValueError('不支持的备份格式')
            names=[f['path'] for f in m['files']]
            if len(set(names))!=len(names) or len(z.namelist())!=len(set(z.namelist())):raise ValueError('备份含重复路径')
            if set(z.namelist())!=set(names)|{'backup-manifest.json'}:raise ValueError('备份清单与实际文件不一致')
            old=m['source_home']
            if not isinstance(old,str) or not (PurePosixPath(old).is_absolute() or PureWindowsPath(old).is_absolute()):raise ValueError('备份来源路径无效')
            for item in m['files']:
                name=item['path'];parts=PurePosixPath(name).parts
                if not parts or PurePosixPath(name).is_absolute() or '..' in parts or '\\' in name or ':' in name:
                    raise ValueError('备份路径无效')
                if not any(name.startswith(d+'/') for d in DIRECTORIES):raise ValueError('备份含不支持的目录')
                info=z.getinfo(name)
                if (info.external_attr>>16)&0o170000==0o120000:raise ValueError('备份不允许符号链接')
                path=stage/name;path.parent.mkdir(parents=True,exist_ok=True)
                h=hashlib.sha256();count=0
                with z.open(name) as src,path.open('wb') as dst:
                    for chunk in iter(lambda:src.read(1024*1024),b''):dst.write(chunk);h.update(chunk);count+=len(chunk)
                if h.hexdigest()!=item['sha256'] or count!=item['bytes']:raise ValueError('备份文件校验失败：'+name)
                # Offline article packages are already portable; preserve their own hashes.
                if name.startswith('文章档案/'):
                    continue
                if path.suffix=='.json':
                    try:value=json.loads(path.read_text());core.atomic_json(path,relocate(value,old,str(target)))
                    except (UnicodeError,json.JSONDecodeError):pass
                elif path.suffix in ('.md','.html','.txt'):
                    try:path.write_text(path.read_text().replace(old,str(target)),encoding='utf-8')
                    except UnicodeError:pass
        stage.rename(target)
    except Exception:
        shutil.rmtree(stage,ignore_errors=True);raise
    return {'ok':True,'home':str(target),'files':len(names),'next':'使用 --home 指向恢复目录，重新配置运行依赖，再运行 reindex'}
