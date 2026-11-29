"""Local, rebuildable SQLite index over normal JSON/Markdown/media files."""
import hashlib
import os
import json
import re
import sqlite3
import threading
import unicodedata
import uuid
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from difflib import SequenceMatcher
from contextlib import contextmanager
from study import learning_note, note_text, note_markdown
import ai_store
import source_metadata

APP_ROOT = Path(__file__).resolve().parents[1]
ROOT = Path(os.environ.get('LOCAL_KB_HOME') or APP_ROOT).expanduser().resolve()
LIBRARY_ID = hashlib.sha256(str(ROOT).encode()).hexdigest()[:24]
DATA = ROOT / 'data'
DB = DATA / 'library.sqlite'
LOCK = threading.RLock()
INDEX_VERSION = 5
STUDY_STATUSES = {'': '未标记', 'to_learn': '待学习', 'learning': '正在学', 'learned': '已学完'}
TZ = timezone(timedelta(hours=8))

def now():
    return datetime.now(TZ).isoformat(timespec='seconds')

def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))

def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)

def digest(value):
    return hashlib.sha256(dump(value).encode()).hexdigest()

def process_alive(pid):
    try:pid=int(pid)
    except (ValueError,TypeError):return False
    if not 0<pid<=0xffffffff:return False
    if os.name=='nt':
        # Windows os.kill(pid, 0) sends a console event; never probe with it.
        import ctypes
        from ctypes import wintypes
        api=ctypes.WinDLL('kernel32',use_last_error=True)
        api.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];api.OpenProcess.restype=wintypes.HANDLE
        api.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];api.WaitForSingleObject.restype=wintypes.DWORD
        api.CloseHandle.argtypes=[wintypes.HANDLE];api.CloseHandle.restype=wintypes.BOOL
        handle=api.OpenProcess(0x00100000,False,pid) # SYNCHRONIZE, no mutation rights.
        if not handle:return ctypes.get_last_error()==5 # Access denied: conservatively busy.
        try:return api.WaitForSingleObject(handle,0)!=0 # A running process is not signaled.
        finally:api.CloseHandle(handle)
    try:os.kill(pid,0);return True
    except PermissionError:return True
    except OSError:return False

def active_operations():
    result=[]
    for path in (DATA/'operations').glob('*.json'):
        try:
            item=json.loads(path.read_text(encoding='utf-8'))
            if process_alive(item['pid']):result.append(item)
            else:path.unlink(missing_ok=True)
        except (OSError,ValueError,KeyError):pass
    return result

@contextmanager
def operation(kind='操作'):
    """An updater can reserve an idle library before switching code."""
    ident=uuid.uuid4().hex;path=DATA/'operations'/(ident+'.json')
    with file_lock('activity'):
        gate=DATA/'maintenance.json'
        if gate.is_file():
            try:owner=json.loads(gate.read_text(encoding='utf-8')).get('pid')
            except (OSError,ValueError):owner=None
            if process_alive(owner):raise RuntimeError('程序正在切换版本，请稍后重试')
            gate.unlink(missing_ok=True)
        atomic_json(path,{'id':ident,'pid':os.getpid(),'kind':kind,'started':time.time()})
    try:yield
    finally:path.unlink(missing_ok=True)

def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()

def normalize(text):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', str(text or ''))).strip()

def grams(text):
    t = re.sub(r'\W', '', normalize(text).lower())
    return {t[i:i+2] for i in range(max(0, len(t)-1))}

@contextmanager
def connection():
    DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB), timeout=30)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('PRAGMA busy_timeout=30000')
    try:
        with c:
            yield c
    finally:
        c.close()

def base_url():
    state=DATA/'server.json'
    try:
        s=json.loads(state.read_text())
        if s.get('library_id')==LIBRARY_ID:return f"http://127.0.0.1:{int(s['port'])}"
    except (OSError,ValueError,KeyError):pass
    return 'http://127.0.0.1:8766'

@contextmanager
def file_lock(name,blocking=True):
    """Coordinate UI, CLI and MCP processes that share a personal library."""
    folder=DATA/'locks';folder.mkdir(parents=True,exist_ok=True)
    with (folder/(name+'.lock')).open('a+b') as f:
        if __import__('os').name=='nt':
            import msvcrt
            if f.tell()==0:f.write(b'0');f.flush()
            f.seek(0)
            try:msvcrt.locking(f.fileno(),msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK,1)
            except OSError:
                if blocking:raise
                yield False;return
            try:yield True
            finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            try:fcntl.flock(f,fcntl.LOCK_EX|(0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:yield False;return
            try:yield True
            finally:fcntl.flock(f,fcntl.LOCK_UN)

def init():
    with LOCK, connection() as c:
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='settings'").fetchone():
            version=c.execute("SELECT value FROM settings WHERE key='index_version'").fetchone()
            if version and int(version[0])>INDEX_VERSION:
                raise RuntimeError('此资料库由更新版本创建，请先更新程序，避免降级修改索引')
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''
        CREATE TABLE IF NOT EXISTS contents (
          id TEXT PRIMARY KEY, platform TEXT, platform_id TEXT, share_id TEXT,
          title TEXT, author TEXT, topic TEXT, kind TEXT, sha256 TEXT,
          duration REAL, fingerprint TEXT, record TEXT NOT NULL, updated TEXT);
        CREATE INDEX IF NOT EXISTS contents_sha ON contents(sha256);
        CREATE INDEX IF NOT EXISTS contents_platform ON contents(platform,platform_id);
        CREATE TABLE IF NOT EXISTS origins (
          url TEXT PRIMARY KEY, content_id TEXT REFERENCES contents(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS evidence (
          id TEXT PRIMARY KEY, content_id TEXT REFERENCES contents(id) ON DELETE CASCADE,
          kind TEXT, start REAL, end REAL, text TEXT, precision TEXT, asset TEXT, provenance TEXT);
        CREATE INDEX IF NOT EXISTS evidence_content ON evidence(content_id,start);
        CREATE TABLE IF NOT EXISTS cards (
          id TEXT PRIMARY KEY, content_id TEXT REFERENCES contents(id) ON DELETE CASCADE,
          ordinal INTEGER, text TEXT, context TEXT, caveat TEXT, evidence TEXT);
        CREATE TABLE IF NOT EXISTS search_docs (
          id TEXT PRIMARY KEY, content_id TEXT REFERENCES contents(id) ON DELETE CASCADE,
          kind TEXT, title TEXT, text TEXT, start REAL, evidence_id TEXT);
        CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
          id UNINDEXED, content_id UNINDEXED, kind UNINDEXED, title, text,
          tokenize='trigram');
        CREATE TABLE IF NOT EXISTS jobs (
          id TEXT PRIMARY KEY, input TEXT, normalized TEXT UNIQUE, platform TEXT,
          status TEXT, stage TEXT, content_id TEXT, error TEXT, created TEXT, updated TEXT);
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS annotations (
          content_id TEXT PRIMARY KEY REFERENCES contents(id) ON DELETE CASCADE,
          study_status TEXT NOT NULL, tags TEXT NOT NULL, has_notes INTEGER NOT NULL);
        ''')
    for p in ['records', 'overrides', 'history', 'cache']:
        (DATA / p).mkdir(exist_ok=True)
    with LOCK, connection() as c:
        for row in c.execute('SELECT id FROM contents WHERE id NOT IN (SELECT content_id FROM annotations)').fetchall():
            index_annotations(c, row['id'], overrides(row['id']))
        c.execute("INSERT OR REPLACE INTO settings VALUES('index_version',?)", (str(INDEX_VERSION),))


def stable_id(record):
    ident = record.get('content_id')
    if ident:
        return ident
    identity = record.get('sha256') or record.get('platform_video_id') or record.get('share_url') or record.get('media_file') or digest(record)
    return 'v_' + uuid.uuid5(uuid.NAMESPACE_URL, str(identity)).hex[:20]


def normalize_record(record, base):
    r = dict(record)
    for field in ['id','author','cards','personal_notes','revision','evidence','media_url','cover_url','note_url','gallery_urls','author_avatar_url']:
        r.pop(field, None)
    r['content_id'] = stable_id(r)
    if not re.fullmatch(r'v_[a-f0-9]{20}',r['content_id']):raise ValueError('无效内容 ID')
    r.setdefault('platform', 'wechat_channels' if r.get('share_id') else 'local')
    r.setdefault('editor_title', r.get('display_title') or r.get('original_title') or r.get('title') or '未命名资料')
    r.setdefault('topic', '待整理')
    r.setdefault('content_type', 'video')
    for field in ['media_file', 'cover_file', 'note_file', 'contact_sheet', 'author_avatar_file', 'original_file', 'article_snapshot_file', 'offline_html_file', 'archive_zip_file', 'source_document_file']:
        if r.get(field):
            r[field] = str((Path(base) / r[field]).resolve())
    r['gallery_files'] = [str((Path(base) / p).resolve()) for p in r.get('gallery_files', [])]
    r['article_blocks'] = [{**b, 'files':[str((Path(base)/p).resolve()) if p else None for p in b.get('files',[])],
                            **{k:str((Path(base)/b[k]).resolve()) for k in ['file','poster_file'] if b.get(k)}} for b in r.get('article_blocks',[])]
    r['screenshots'] = [{**s, 'screenshot': str((Path(base) / s['screenshot']).resolve()) if s.get('screenshot') else None} for s in r.get('screenshots', [])]
    r.setdefault('origins', [{'url': r['share_url']}] if r.get('share_url') else [])
    return source_metadata.normalize(r)


def override_path(cid):
    if not re.fullmatch(r'v_[a-f0-9]{20}', cid):
        raise ValueError('无效内容 ID')
    return DATA / 'overrides' / (cid + '.json')

def overrides(cid):
    p = override_path(cid)
    return json.loads(p.read_text()) if p.exists() else {'revision': 0, 'personal_notes': '', 'cards': {}}


def annotation(ov):
    return {'study_status': ov.get('study_status', ''), 'tags': ov.get('tags', []),
            'has_notes': bool(str(ov.get('personal_notes') or '').strip())}


def index_annotations(c, cid, ov):
    a = annotation(ov)
    c.execute('INSERT OR REPLACE INTO annotations VALUES(?,?,?,?)',
              (cid, a['study_status'], dump(a['tags']), int(a['has_notes'])))


def clean_tags(tags):
    if not isinstance(tags, list) or len(tags) > 20:
        raise ValueError('每条资料最多 20 个标签')
    result = []; seen = set()
    for tag in tags:
        if not isinstance(tag, str): raise ValueError('标签需为文字')
        value = normalize(tag).lstrip('#').strip()
        if len(value) > 30: raise ValueError('单个标签最多 30 个字')
        if value and value.casefold() not in seen:
            seen.add(value.casefold()); result.append(value)
    return result


def evidence_rows(r):
    cid = r['content_id']
    rows = []
    def add(kind, text, start=None, end=None, asset=None, precision='none', provenance='', key=None):
        text = str(text or '').strip()
        if not text:
            return
        eid = 'e_' + digest([cid, kind, key if key is not None else [start, text]])[:24]
        rows.append({'id': eid, 'content_id': cid, 'kind': kind, 'start': start, 'end': end,
                     'text': text, 'asset': asset, 'precision': precision, 'provenance': provenance})
    for index, s in enumerate(r.get('segments', [])):
        add('speech', s.get('text'), s.get('start'), s.get('end'), s.get('media_file') or r.get('media_file'),
            r.get('transcript_precision') or 'ASR估计边界', r.get('transcript_basis') or '自动识别，未经逐字人工核验', index)
    for index, b in enumerate(r.get('article_blocks', [])):
        add('article', b.get('text'), asset=r.get('original_file'), precision='原文段落',
            provenance='原作者正文，采集时快照', key=b.get('block_id') or index)
    # Merge repeated neighboring OCR observations; original OCR remains in record.
    last = set()
    for index, s in enumerate(r.get('screenshots', [])):
        lines = list(dict.fromkeys(normalize(t) for t in s.get('text', []) if normalize(t)))
        current = set(lines)
        fresh = [t for t in lines if t not in last]
        if fresh:
            add('screen', '\n'.join(fresh), s.get('approx_seconds'), asset=s.get('screenshot'),
                precision='抽帧近似时间', provenance=r.get('ocr_basis') or '本地 OCR，可能漏字或误识别', key=index)
        last = current
    if not r.get('screenshots') and r.get('ocr_text'):
        lines = list(dict.fromkeys(normalize(t) for t in r['ocr_text'].splitlines() if normalize(t)))
        for i in range(0, len(lines), 14):
            add('screen', '\n'.join(lines[i:i+14]), provenance=r.get('ocr_basis') or '自动 OCR；没有可靠时间点', key=i)
    for index, s in enumerate(r.get('visual_script', [])):
        add('visual_note', s.get('text'), s.get('start'), precision='整理者近似回看点',
            asset=next((x.get('screenshot') for x in r.get('screenshots', []) if x.get('approx_seconds') == s.get('start')), None),
            provenance='整理者归纳，非画面逐字原文', key=index)
    if r.get('original_description'):
        add('description', r['original_description'], provenance='原作者文案，采集时快照')
    return rows


def match_evidence(point, rows):
    g = grams(point)
    matches = []
    for e in rows:
        if e['kind'] not in ('speech', 'screen', 'visual_note', 'article'):
            continue
        eg = grams(e['text'])
        score = len(g & eg) / max(1, len(g))
        if normalize(point) in e['text']:
            score += 1
        if score >= .12:
            matches.append((score, e))
    matches.sort(key=lambda x: (-x[0], x[1]['start'] or 0))
    return [{'evidence_id': e['id'], 'association': '自动词面关联，需核对', 'score': round(score, 3)} for score, e in matches[:2]]


def card_rows(r, rows, ov):
    cards = []
    points = r.get('points', [])
    for i, point in enumerate(points):
        kid = 'k_' + digest([r['content_id'], normalize(point)])[:24]
        edit = ov.get('cards', {}).get(kid, {})
        cards.append({'id': kid, 'content_id': r['content_id'], 'ordinal': i,
                      'text': edit.get('text', point), 'context': edit.get('context', r.get('topic', '')),
                      'caveat': edit.get('caveat', r.get('caveat', '')), 'evidence': match_evidence(point, rows),
                      'basis': '用户修订' if edit else '已有整理笔记', 'review_status': '整理者提炼，证据关联待核对'})
    for kid, edit in ov.get('cards', {}).items():
        if not any(x['id'] == kid for x in cards):
            cards.append({'id':kid, 'content_id':r['content_id'], 'ordinal':len(cards),
                          'text':edit.get('text',''), 'context':edit.get('context',''),
                          'caveat':edit.get('caveat',''), 'evidence':[], 'basis':'用户笔记', 'review_status':'用户填写；原卡片变更时仍保留修订'})
    return cards


def ingest_record(record, base=None, force=False):
    r = normalize_record(record, base or ROOT)
    cid = r['content_id']
    with LOCK:
        with connection() as c:
            urls = [o.get('url') for o in r.get('origins', []) if o.get('url')]
            existing = c.execute('SELECT id FROM contents WHERE id=?', (cid,)).fetchone()
            if not existing and r.get('sha256'):
                existing = c.execute('SELECT id FROM contents WHERE sha256=?', (r['sha256'],)).fetchone()
            if not existing and r.get('platform_video_id'):
                existing = c.execute('SELECT id FROM contents WHERE platform=? AND platform_id=?',
                                     (r['platform'], str(r['platform_video_id']))).fetchone()
            if not existing:
                for url in urls:
                    existing = c.execute('SELECT content_id AS id FROM origins WHERE url=?', (url,)).fetchone()
                    if existing:
                        break
            if existing:
                cid = existing['id']
                r['content_id'] = cid
                old = c.execute('SELECT record FROM contents WHERE id=?', (cid,)).fetchone()
                oldr = json.loads(old['record'])
                oldurls = {o.get('url') for o in oldr.get('origins', [])}
                for o in r.get('origins', []):
                    if o.get('url') and o['url'] not in oldurls:
                        oldr.setdefault('origins', []).append(o)
                # Existing source updates retain the stable ID; alias imports only add origins.
                same_source = bool(r.get('share_id') and r.get('share_id') == oldr.get('share_id'))
                same_platform = bool(r.get('platform_video_id') and r.get('platform_video_id') == oldr.get('platform_video_id'))
                if r.get('sha256') and oldr.get('sha256') and r['sha256'] != oldr['sha256'] and (same_source or same_platform or force):
                    r['media_versions'] = oldr.get('media_versions',[]) + [{'sha256':oldr['sha256'],'media_file':oldr.get('media_file'),'archived_at':now()}]
                if stable_id(record) != cid and not force and not same_source and not same_platform:
                    r = oldr
                else:
                    r['origins'] = oldr.get('origins', [])
                    # A partial refresh must not erase previously captured author/source fields.
                    for field in ['original_title','original_author','original_description','original_body','original_summary',
                                  'author_platform_id','author_profile_url','author_avatar_source_url','author_avatar_file']:
                        if not r.get(field) and oldr.get(field):r[field]=oldr[field]
                    if oldr.get('sha256') == r.get('sha256'):
                        if oldr.get('screenshots_origin') == 'archived_legacy_ocr' and not r.get('screenshots'):
                            r['screenshots']=oldr.get('screenshots',[])
                            r['screenshots_origin']='archived_legacy_ocr'
                            r['ocr_basis']=oldr.get('ocr_basis',r.get('ocr_basis'))
                        if oldr.get('media_versions') and not r.get('media_versions'):
                            r['media_versions']=oldr['media_versions']
        r=source_metadata.normalize(r)
        atomic_json(DATA / 'records' / (cid + '.json'), r)
        result = index_record(r, force=force)
        return {**result, 'content_id': cid}


def index_record(r, force=False):
    cid = r['content_id']
    ov = overrides(cid)
    ai_docs = ai_store.search_documents(DATA, cid)
    fp = digest([INDEX_VERSION, r, ov, ai_docs])
    with LOCK, connection() as c:
        old = c.execute('SELECT fingerprint FROM contents WHERE id=?', (cid,)).fetchone()
        if old and old['fingerprint'] == fp and not force:
            return {'status': 'unchanged'}
        rows = evidence_rows(r)
        cards = card_rows(r, rows, ov)
        c.execute('DELETE FROM docs_fts WHERE content_id=?', (cid,))
        for table in ['search_docs', 'evidence', 'cards', 'origins']:
            c.execute('DELETE FROM ' + table + ' WHERE content_id=?', (cid,))
        c.execute('''INSERT OR REPLACE INTO contents VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (cid, r['platform'], str(r.get('platform_video_id') or ''), r.get('share_id'),
                   r['editor_title'], r.get('original_author') or '作者未知', r.get('topic'), r.get('content_type'),
                   r.get('sha256'), r.get('duration_seconds'), fp, dump(r), now()))
        index_annotations(c, cid, ov)
        for o in r.get('origins', []):
            if o.get('url'):
                c.execute('INSERT OR REPLACE INTO origins VALUES(?,?)', (o['url'], cid))
        for e in rows:
            c.execute('INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?)', tuple(e[k] for k in
                      ['id','content_id','kind','start','end','text','precision','asset','provenance']))
        for k in cards:
            c.execute('INSERT INTO cards VALUES(?,?,?,?,?,?,?)',
                      (k['id'], cid, k['ordinal'], k['text'], k['context'], k['caveat'], dump(k['evidence'])))
        docs = [{'id':cid, 'kind':'overview', 'text':' '.join(str(r.get(x) or '') for x in ['summary','original_description','original_author','topic','original_title']), 'start':None, 'evidence_id':None}]
        docs += [{'id':e['id'],'kind':e['kind'],'text':e['text'],'start':e['start'],'evidence_id':e['id']} for e in rows]
        docs += [{'id':k['id'],'kind':'card','text':' '.join([k['text'],k['context'],k['caveat']]),'start':None,'evidence_id':k['evidence'][0]['evidence_id'] if k['evidence'] else None} for k in cards]
        # Fallback notes reuse already indexed summaries and points.
        if r.get('learning_note'):
            docs.append({'id':'study_'+cid,'kind':'study','text':note_text(learning_note(r,cards)),'start':None,'evidence_id':None})
        if ov.get('personal_notes'):
            docs.append({'id':'n_'+cid,'kind':'personal','text':ov['personal_notes'],'start':None,'evidence_id':None})
        if ov.get('tags'):
            docs.append({'id':'tags_'+cid,'kind':'tags','text':' '.join(ov['tags']),'start':None,'evidence_id':None})
        docs += ai_docs
        for d in docs:
            c.execute('INSERT INTO search_docs VALUES(?,?,?,?,?,?,?)', (d['id'],cid,d['kind'],r['editor_title'],d['text'],d['start'],d['evidence_id']))
            c.execute('INSERT INTO docs_fts VALUES(?,?,?,?,?)', (d['id'],cid,d['kind'],r['editor_title'],d['text']))
    export_cards(r, cards, ov)
    return {'status':'indexed', 'evidence':len(rows), 'cards':len(cards)}


def export_cards(r, cards, ov):
    def stamp(s):
        return str(int(s)//60).zfill(2) + ':' + str(int(s)%60).zfill(2) if s is not None else '时间未标定'
    def mdpath(p):
        return '<'+str(p).replace('>', '%3E')+'>'
    ev={e['id']:e for e in evidence_rows(r)}
    parts=['# '+r['editor_title'],'','作者：'+str(r.get('original_author') or '未知'),
           '内容 ID：'+r['content_id'],'','原标题：'+str(r.get('original_title') or '来源未提供独立标题'),
           '',r.get('summary') or '','', '## 知识卡片','']
    for k in cards:
        parts+=['### '+k['text'],'','场景：'+k['context'],'','限制：'+k['caveat'],'','卡片 ID：'+k['id'],'']
        for assoc in k['evidence']:
            e=ev.get(assoc['evidence_id'])
            if not e:continue
            parts+=['证据 '+e['id']+' · '+e['kind']+' · '+stamp(e['start'])+' · '+e['precision'],
                    '', '> '+e['text'].replace('\n','\n> '),'']
            if e['asset']:parts+=['[原媒体或截图]('+mdpath(e['asset'])+')','']
        parts+=['证据关联为自动词面匹配，引用前请回看核对。','']
    parts+=['## 我的笔记','',ov.get('personal_notes',''),'','## 来源','']
    parts+=[o['url'] for o in r.get('origins',[]) if o.get('url')]
    if r.get('media_file'):parts+=['','[原媒体]('+mdpath(r['media_file'])+')']
    parts+=['','转写与 OCR 为自动识别，知识卡片为整理者提炼。','']
    folder=ROOT/'知识卡片';folder.mkdir(exist_ok=True)
    (folder/(r['content_id']+'.md')).write_text('\n'.join(parts),encoding='utf-8')
    notes=ROOT/'学习笔记';notes.mkdir(exist_ok=True)
    (notes/(r['content_id']+'.md')).write_text(note_markdown({**r,**annotation(ov),'personal_notes':ov.get('personal_notes','')},learning_note(r,cards)),encoding='utf-8')


def migrate(catalog):
    init()
    path = Path(catalog).resolve()
    items = json.loads(path.read_text())
    if isinstance(items, dict):
        items = items.get('items') or items.get('sources') or []
    counts = {'indexed':0, 'unchanged':0}
    for r in items:
        result = ingest_record(r, path.parent)
        counts[result['status']] = counts.get(result['status'],0)+1
    return counts


def rebuild():
    init()
    counts = {'indexed':0,'unchanged':0}
    for p in sorted((DATA/'records').glob('*.json')):
        r=json.loads(p.read_text()); result=index_record(r)
        counts[result['status']]+=1
    return counts


def brief(row):
    return {k:row[k] for k in ['id','platform','title','author','topic','kind','duration']}


def stats():
    with connection() as c:
        count=lambda t:c.execute('SELECT COUNT(*) FROM '+t).fetchone()[0]
        return {'contents':count('contents'), 'cards':count('cards'), 'evidence':count('evidence'),
                'origins':count('origins'),'minutes':round(c.execute('SELECT COALESCE(SUM(duration),0)/60 FROM contents').fetchone()[0],1),
                'index_bytes':DB.stat().st_size if DB.exists() else 0,
                'topics':[r[0] for r in c.execute('SELECT DISTINCT topic FROM contents ORDER BY topic')],
                'authors':[r[0] for r in c.execute('SELECT DISTINCT author FROM contents ORDER BY author')],
                'platforms':[r[0] for r in c.execute('SELECT DISTINCT platform FROM contents ORDER BY platform')],
                'tags':sorted({tag for row in c.execute('SELECT tags FROM annotations') for tag in json.loads(row[0])}, key=str.casefold),
                'jobs':dict(c.execute('SELECT status,COUNT(*) FROM jobs GROUP BY status').fetchall())}

# Expansion is explicit and inspectable; it is not semantic retrieval or an LLM call.
SYNONYMS = {'字幕':['字体','排版'], '口播':['人声'], '拆片':['三遍','剪辑思维'],
            '看不清':['清晰','字幕'], '工作流':['流程','skill'], '动效':['关键帧'],
            '阴影':['描边'], '提词':['口播'], '节奏':['剪辑']}

def terms_for(query):
    q = normalize(query).lower()[:240]
    terms = [q] if q else []
    terms += re.findall(r'[a-z0-9][a-z0-9_.-]{1,}|[\u4e00-\u9fff]+',q)
    for key, vals in SYNONYMS.items():
        if key in q:
            terms += [key] + vals
    # Long questions: deterministic short phrases from a small editable vocabulary.
    vocab=['口播','字幕','字体','排版','剪辑','关键帧','阴影','不透明度','思源粗宋','模糊','三遍','流程','转场','镜头','构图','音效','配乐','AI','提示词','录屏','动画','摄影','运镜','标题','封面','产品','设计','效率','节奏','训练','高级','清晰']
    terms += [v.lower() for v in vocab if v.lower() in q]
    return list(dict.fromkeys(t for t in terms if t))[:20]


def search(query='', limit=8, topic='', platform='', author='', mode='content', offset=0, study_status='', tag='', notes='', content_type=''):
    limit=max(1,min(int(limit),60));offset=max(0,min(int(offset),100000))
    terms=terms_for(query)
    clauses=[]; args=[]
    if content_type and content_type not in ('video','article','gallery','audio'):raise ValueError('资料类型无效')
    for key,value in [('topic',topic),('platform',platform),('author',author),('kind',content_type)]:
        if value:
            clauses.append('c.'+key+'=?');args.append(value)
    if study_status:
        if study_status not in {*STUDY_STATUSES, 'unmarked'}: raise ValueError('学习状态无效')
        clauses.append('a.study_status=?');args.append('' if study_status=='unmarked' else study_status)
    if notes:
        if notes not in ('with', 'without'): raise ValueError('笔记筛选无效')
        clauses.append('a.has_notes=?');args.append(int(notes=='with'))
    if tag:
        clauses.append('EXISTS (SELECT 1 FROM json_each(a.tags) WHERE value=?)');args.append(tag)
    filt=(' AND '+' AND '.join(clauses)) if clauses else ''
    join=' JOIN annotations a ON a.content_id=c.id '
    annotation_columns=',a.study_status,a.tags,a.has_notes'
    def with_annotations(hit, row):
        return {**hit, 'study_status':row['study_status'], 'tags':json.loads(row['tags']), 'has_notes':bool(row['has_notes'])}
    with connection() as c:
        if not terms:
            if mode=='cards':
                sql='SELECT k.*,c.title,c.author,c.platform,c.topic,c.kind,c.duration'+annotation_columns+' FROM cards k JOIN contents c ON c.id=k.content_id'+join+' WHERE 1=1'+filt
                allrows=c.execute(sql+' ORDER BY c.title,k.ordinal',args).fetchall()
                hits=[{'id':r['content_id'],'match_id':r['id'],'match_kind':'card','title':r['title'],'author':r['author'],'platform':r['platform'],'topic':r['topic'],'kind':r['kind'],'duration':r['duration'],'excerpt':r['text'][:140],'start':None,'evidence_id':json.loads(r['evidence'])[0]['evidence_id'] if json.loads(r['evidence']) else None} for r in allrows]
            else:
                rows=c.execute('SELECT c.*'+annotation_columns+' FROM contents c'+join+' WHERE 1=1'+filt+' ORDER BY c.rowid',args).fetchall()
                hits=[{**brief(r),'match_id':r['id'],'match_kind':'overview','excerpt':(json.loads(r['record']).get('summary') or '')[:140],'start':None,'evidence_id':None} for r in rows]
            hits=[with_annotations(hit,row) for hit,row in zip(hits,allrows if mode=='cards' else rows)]
            return {'query':query,'total':len(hits),'items':hits[offset:offset+limit],'mode':mode,'terms':[], 'retrieval':'local_keyword'}
        candidate_ids=set()
        long=[t for t in terms if len(t)>=3]
        if long:
            expression=' OR '.join('"'+t.replace('"','""')+'"' for t in long)
            candidate_ids.update(r[0] for r in c.execute('SELECT id FROM docs_fts WHERE docs_fts MATCH ? LIMIT 10000',(expression,)))
        short=[t for t in terms if len(t)<3]
        for term in short:
            pattern='%'+term.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
            candidate_ids.update(r[0] for r in c.execute("SELECT id FROM search_docs WHERE text LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' LIMIT 10000",(pattern,pattern)))
        if not candidate_ids:
            return {'query':query,'total':0,'items':[],'mode':mode,'terms':terms,'retrieval':'local_keyword'}
        rows=c.execute('''SELECT d.*,c.author,c.platform,c.topic,c.kind AS content_kind,c.duration'''+annotation_columns+'''
            FROM search_docs d JOIN contents c ON c.id=d.content_id'''+join+' WHERE 1=1'+filt,args).fetchall()
        ranked=[]
        q=normalize(query).lower()
        for r in rows:
            if r['id'] not in candidate_ids or (mode=='cards' and r['kind']!='card'):
                continue
            text=r['text'].lower();title=r['title'].lower()
            score=sum((4 if t==q else 1)*min(3,text.count(t)) for t in terms)
            score+=sum(1.2 for t in terms if t in title)
            score+= {'card':1.2,'speech':.3,'visual_note':.5,'overview':.2,'screen':0,'personal':1}.get(r['kind'],0)
            # Prefer actual text matches over a shared title repeated on every document.
            if not any(t in text for t in terms):score-=1.5
            ranked.append((score,r))
        ranked.sort(key=lambda pair:(-pair[0],pair[1]['content_id'],pair[1]['start'] or 0))
        hits=[]; seen=set()
        for score,r in ranked:
            key=r['id'] if mode=='cards' else r['content_id']
            if key in seen:continue
            seen.add(key)
            match_start=r['start']
            if match_start is None and r['evidence_id']:
                ep=c.execute('SELECT start FROM evidence WHERE id=?',(r['evidence_id'],)).fetchone()
                if ep:match_start=ep['start']
            text=r['text'];best=next((t for t in terms if t in text.lower()),None)
            pos=text.lower().find(best) if best else 0;beg=max(0,pos-35)
            excerpt=('…' if beg else '')+text[beg:beg+140]+('…' if beg+140<len(text) else '')
            hits.append(with_annotations({'id':r['content_id'],'match_id':r['id'],'match_kind':r['kind'],'title':r['title'],
                         'author':r['author'],'platform':r['platform'],'topic':r['topic'],'kind':r['content_kind'],
                         'duration':r['duration'],'excerpt':excerpt,'start':match_start,'evidence_id':r['evidence_id'],'score':round(score,2)},r))
        return {'query':query,'total':len(hits),'items':hits[offset:offset+limit],'terms':terms,'mode':mode,'retrieval':'local_keyword_with_explicit_expansion'}


def get_content(ident):
    with connection() as c:
        row=c.execute('SELECT * FROM contents WHERE id=? OR share_id=?',(ident,ident)).fetchone()
        if not row:
            row=c.execute('SELECT c.* FROM contents c JOIN origins o ON c.id=o.content_id WHERE o.url=?',(ident,)).fetchone()
        if not row:raise KeyError('内容不存在')
        r=json.loads(row['record']);ov=overrides(row['id'])
        ev=[dict(x) for x in c.execute('SELECT * FROM evidence WHERE content_id=? ORDER BY CASE WHEN start IS NULL THEN 1 ELSE 0 END,start,id',(row['id'],))]
        article_order={b.get('block_id'):i for i,b in enumerate(r.get('article_blocks',[]))}
        for b in r.get('article_blocks',[]):
            eid='e_'+digest([r['content_id'],'article',b.get('block_id')])[:24]
            for e in ev:
                if e['id']==eid:e['block_id']=b['block_id']
        for index,s in enumerate(r.get('screenshots',[])):
            eid='e_'+digest([r['content_id'],'screen',index])[:24]
            for e in ev:
                if e['id']==eid and s.get('block_id'):e['block_id']=s['block_id']
        if article_order:ev.sort(key=lambda e:(e['kind']!='article',article_order.get(e.get('block_id'),9999)))
        cards=card_rows(r,ev,ov)
        return {**r,'id':row['id'],'author':row['author'],'title':row['title'], 'cards':cards,
                **annotation(ov),'learning_note':learning_note(r,cards),'personal_notes':ov.get('personal_notes',''),'revision':ov.get('revision',0),'evidence':ev}


def bounded_read(ident, start=None, end=None, budget=4000, evidence_id=None):
    """Bound the serialized response, including metadata, so tool outputs stay small."""
    budget=max(600,min(int(budget),12000))
    if start is not None and end is not None and end < start:
        raise ValueError('结束时间必须不早于开始时间')
    original=ident
    if ident.startswith('ai_'):
        ai_store.valid_id(ident)
        with connection() as c:
            row=c.execute("SELECT content_id,text FROM search_docs WHERE id=? AND kind='ai_note'",(ident,)).fetchone()
        if not row:raise KeyError('已保存的 AI 笔记不存在')
        note=next(n for n in ai_store.saved_notes(DATA,row['content_id']) if n['id']==ident)
        result={'id':ident,'content_id':row['content_id'],'basis':'AI 整理，需核对原文',
                'saved_at':note['saved_at'],'evidence_ids':list(dict.fromkeys(e for s in note['result']['sections'] for e in s['evidence_ids'])),
                'text':row['text'],'truncated':False}
        result['evidence_ids']=result['evidence_ids'][:12]
        result['text']=result['text'][:max(0,budget-len(dump({**result,'text':''}))-60)]
        result['truncated']=len(result['text'])<len(row['text'])
        return result
    if ident.startswith(('e_','k_')):
        with connection() as c:
            table='evidence' if ident.startswith('e_') else 'cards'
            row=c.execute('SELECT content_id FROM '+table+' WHERE id=?',(ident,)).fetchone()
            if not row:raise KeyError('片段不存在')
            if ident.startswith('e_'):evidence_id=ident
            ident=row['content_id']
    r=get_content(ident)
    result={'id':r['id'],'title':r['title'][:100],'author':r['author'][:60],'revision':r['revision'],
            'study_status':r['study_status'],'has_notes':r['has_notes'],
            'summary':(r.get('summary') or '')[:180], 'knowledge':[], 'evidence':[],
            'truncated':False, 'budget_chars':budget}
    result['tags']=[]
    for tag in r['tags']:
        result['tags'].append(tag)
        if len(dump(result))>budget-150:
            result['tags'].pop();result['truncated']=True;break
    if len(dump(result))<budget-150:
        result['source_url']=next((o['url'] for o in r.get('origins',[]) if o.get('url','').startswith('https://')),None)
    def add(section, obj):
        result[section].append(obj)
        if len(dump(result))<=budget-35:return True
        result[section].pop()
        if 'text' in obj:
            available=budget-len(dump(result))-len(dump({k:v for k,v in obj.items() if k!='text'}))-60
            if available>40:
                obj={**obj,'text':obj['text'][:available]}
                result[section].append(obj)
                while len(dump(result))>budget-35 and len(obj['text'])>0:
                    obj['text']=obj['text'][:-20]
                result['truncated']=True
                return False
        result['truncated']=True
        return False
    ev=r['evidence']
    if evidence_id:
        ev=[x for x in ev if x['id']==evidence_id]
        if not ev:raise KeyError('此内容中没有这个证据 ID')
    elif start is not None or end is not None:
        ev=[x for x in ev if x['start'] is not None and (end is None or x['start']<=end) and (start is None or (x['end'] if x['end'] is not None else x['start'])>=start)]
    else:
        ks=[k for k in r['cards'] if not original.startswith('k_') or k['id']==original]
        if not original.startswith('k_'):
            add('knowledge',{'id':'study_'+r['id'],'text':note_text(r['learning_note'])[:1400],'basis':r['learning_note'].get('basis','整理笔记')})
        for k in ks[:4]:
            if not add('knowledge',{'id':k['id'],'text':k['text'],'caveat':k['caveat'][:100],'evidence_ids':[e['evidence_id'] for e in k['evidence']]}):break
        if r.get('personal_notes'):
            add('knowledge',{'id':'personal_notes','text':r['personal_notes'],'basis':'用户笔记'})
        if original.startswith('k_'):
            chosen={e['evidence_id'] for k in ks for e in k['evidence']}
            ev=[e for e in ev if e['id'] in chosen]
    for e in ev:
        if not add('evidence',{'id':e['id'],'kind':e['kind'],'start':e['start'],'end':e['end'],
                              'text':e['text'],'precision':e['precision'],'basis':e['provenance'][:100],
                              **({'block_id':e['block_id']} if e.get('block_id') else {})}):break
    result['response_chars']=len(dump(result))+24
    # Exact serialized char bound; token count depends on the consuming model.
    while len(dump(result))>budget:
        if result['evidence']:result['evidence'].pop()
        elif result['knowledge']:result['knowledge'].pop()
        elif result['summary']:result['summary']=result['summary'][:-20]
        elif result['tags']:result['tags'].pop()
        elif result['title']:result['title']=result['title'][:-20]
        else:result['author']=result['author'][:-20]
        result['truncated']=True
    result['response_chars']=len(dump(result))
    return result


def locate(ident, evidence_id=None, start=None):
    if ident.startswith('e_'):
        evidence_id=ident
        with connection() as c:
            row=c.execute('SELECT content_id FROM evidence WHERE id=?',(ident,)).fetchone()
            if not row:raise KeyError('片段不存在')
            ident=row['content_id']
    r=get_content(ident)
    evidence=next((e for e in r['evidence'] if e['id']==evidence_id),None)
    if evidence_id and not evidence:raise KeyError('此内容中没有这个证据 ID')
    if evidence and evidence['start'] is not None:start=evidence['start']
    return {'id':r['id'],'title':r['title'],'media_path':evidence.get('asset') if evidence and evidence['kind']=='speech' else next((x.get('media_file') for x in r.get('screenshots',[]) if evidence and x.get('screenshot')==evidence.get('asset')),None) or r.get('media_file'),
            'start_seconds':start,'screenshot_path':evidence['asset'] if evidence and evidence['kind'] in ('screen','visual_note') else None,
            'precision':evidence['precision'] if evidence else '请求的回看点',
            'note_path':str(ROOT/'知识卡片'/(r['id']+'.md')),
            'original_path':r.get('original_file'), 'block_id':evidence.get('block_id') if evidence else None,
            'ui_url':base_url()+'/#'+r['id']+(('?e='+evidence['id']) if evidence else ('?t='+str(start)) if start is not None else '')}


def save_edit(cid, edit, expected_revision):
    with LOCK,file_lock('edit'):
        r=get_content(cid);ov=overrides(r['id'])
        if ov.get('revision',0)!=int(expected_revision):
            raise RuntimeError('笔记已在其他窗口更新，请重新打开后再保存')
        if not isinstance(edit,dict):raise ValueError('修改格式错误')
        if set(edit)-{'personal_notes','cards','study_status','tags'}:raise ValueError('不支持的修改字段')
        if 'personal_notes' in edit and (not isinstance(edit['personal_notes'],str) or len(edit['personal_notes'])>100000):raise ValueError('笔记需为文字且不超过 100000 字')
        status=edit.get('study_status',ov.get('study_status',''))
        if not isinstance(status,str) or status not in STUDY_STATUSES:raise ValueError('学习状态无效')
        tags=clean_tags(edit.get('tags',ov.get('tags',[])))
        valid={k['id'] for k in r['cards']}
        cards=edit.get('cards',ov.get('cards',{}))
        if not isinstance(cards,dict):raise ValueError('卡片格式错误')
        for kid,value in cards.items():
            if kid not in valid and not re.fullmatch(r'k_user_[a-f0-9]{12,32}',kid):raise ValueError('卡片 ID 不属于本内容')
            if not isinstance(value,dict) or any(len(str(v))>10000 for v in value.values()):raise ValueError('卡片格式错误')
        atomic_json(DATA/'history'/(r['id']+'_'+str(ov.get('revision',0))+'_'+uuid.uuid4().hex[:8]+'.json'),ov)
        new={**ov,'revision':ov.get('revision',0)+1,'updated':now(),
             'personal_notes':edit.get('personal_notes',ov.get('personal_notes','')),'cards':cards,
             'study_status':status,'tags':tags}
        atomic_json(override_path(r['id']),new)
        raw=json.loads((DATA/'records'/(r['id']+'.json')).read_text());index_record(raw)
        return {'ok':True,'revision':new['revision'],**annotation(new)}


def asset_paths():
    allowed=set()
    with connection() as c:
        for row in c.execute('SELECT record FROM contents'):
            r=json.loads(row[0])
            for key in ['media_file','cover_file','note_file','contact_sheet','author_avatar_file','original_file','article_snapshot_file','offline_html_file','archive_zip_file', 'source_document_file']:
                if r.get(key):allowed.add(str(Path(r[key]).resolve()))
            allowed.update(str(Path(v['media_file']).resolve()) for v in r.get('media_versions',[]) if v.get('media_file'))
            allowed.update(str(Path(x).resolve()) for x in r.get('gallery_files',[]))
            allowed.update(str(Path(x['screenshot']).resolve()) for x in r.get('screenshots',[]) if x.get('screenshot'))
            for b in r.get('article_blocks',[]):
                allowed.update(str(Path(p).resolve()) for p in b.get('files',[]) if p)
                allowed.update(str(Path(b[k]).resolve()) for k in ['file','poster_file'] if b.get(k))
            # Offline article paths are only exposed from its dedicated portable folder.
            if r.get('offline_html_file'):
                folder=Path(r['offline_html_file']).parent
                if folder.is_relative_to(ROOT/'文章档案') and (folder/'manifest.json').is_file():
                    manifest=json.loads((folder/'manifest.json').read_text())
                    allowed.update(str((folder/f['path']).resolve()) for f in manifest['files'] if (folder/f['path']).resolve().is_relative_to(folder))
    return allowed
