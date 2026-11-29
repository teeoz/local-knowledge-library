#!/usr/bin/env python3
import argparse,json,sys
from pathlib import Path
import core,pipeline

def main():
    p=argparse.ArgumentParser(description='本地视频知识库：默认返回精简 JSON')
    sub=p.add_subparsers(dest='command',required=True)
    q=sub.add_parser('search');q.add_argument('query',nargs='?',default='');q.add_argument('--limit',type=int,default=8)
    q.add_argument('--topic',default='');q.add_argument('--platform',default='');q.add_argument('--author',default='');q.add_argument('--cards',action='store_true')
    q.add_argument('--status',default='',choices=['','unmarked','to_learn','learning','learned']);q.add_argument('--tag',default='');q.add_argument('--notes',default='',choices=['','with','without'])
    q.add_argument('--type',default='',choices=['','video','article','gallery','audio'])
    r=sub.add_parser('read');r.add_argument('id');r.add_argument('--start',type=float);r.add_argument('--end',type=float);r.add_argument('--budget',type=int,default=4000);r.add_argument('--evidence')
    l=sub.add_parser('locate');l.add_argument('id');l.add_argument('--evidence');l.add_argument('--start',type=float)
    s=sub.add_parser('stats');s.add_argument('--full',action='store_true')
    m=sub.add_parser('migrate');m.add_argument('catalog')
    sub.add_parser('capabilities');sub.add_parser('doctor');sub.add_parser('reindex');sub.add_parser('jobs');sub.add_parser('work')
    i=sub.add_parser('import');i.add_argument('inputs',nargs='+');i.add_argument('--run',action='store_true')
    ac=sub.add_parser('import-article');ac.add_argument('url');source=ac.add_mutually_exclusive_group(required=True);source.add_argument('--capture');source.add_argument('--html')
    ae=sub.add_parser('export-article');ae.add_argument('id');ae.add_argument('--refresh',action='store_true')
    e=sub.add_parser('edit');e.add_argument('id');e.add_argument('--notes');e.add_argument('--notes-file');e.add_argument('--card');e.add_argument('--text');e.add_argument('--context',default='');e.add_argument('--caveat',default='')
    e.add_argument('--status',choices=['','to_learn','learning','learned']);e.add_argument('--tag',action='append');e.add_argument('--clear-tags',action='store_true')
    rt=sub.add_parser('retry');rt.add_argument('id')
    sub.add_parser('ai-status')
    au=sub.add_parser('author');au.add_argument('id');au.add_argument('--offset',type=int,default=0);au.add_argument('--limit',type=int,default=24)
    sh=sub.add_parser('analyze-video');sh.add_argument('id');sh.add_argument('--start',type=float,default=0);sh.add_argument('--end',type=float);sh.add_argument('--max-shots',type=int,default=120)
    ba=sub.add_parser('backup');ba.add_argument('destination')
    br=sub.add_parser('restore');br.add_argument('archive');br.add_argument('--to',required=True)
    ah=sub.add_parser('ai-history');ah.add_argument('id')
    cl=sub.add_parser('clips');cl.add_argument('id');cl.add_argument('--offset',type=int,default=0);cl.add_argument('--limit',type=int,default=20)
    cs=sub.add_parser('save-clip');cs.add_argument('id');cs.add_argument('--start',type=float,required=True);cs.add_argument('--end',type=float,required=True);cs.add_argument('--label',default='');cs.add_argument('--note',default='')
    a=p.parse_args();core.init()
    if a.command=='search':out=core.search(a.query,a.limit,a.topic,a.platform,a.author,'cards' if a.cards else 'content',study_status=a.status,tag=a.tag,notes=a.notes,content_type=a.type)
    elif a.command=='export-article':
        from article_archive import ensure_exports,export_package
        current=core.get_content(a.id);raw=json.loads((core.DATA/'records'/(current['id']+'.json')).read_text())
        out=export_package(raw,refresh=a.refresh);raw['offline_html_file']=out['html'];raw['archive_zip_file']=out['zip'];core.ingest_record(raw)
    elif a.command=='import-article':
        from articles import archive,canonical_url
        url=canonical_url(a.url);folder=core.ROOT/'media'/('article_'+core.digest(url)[:16])
        from articles import parse_saved_html
        capture=json.loads(Path(a.capture).read_text()) if a.capture else parse_saved_html(a.html);record=archive(capture,url,folder,pipeline.config())
        try:prior=core.get_content(url)
        except KeyError:prior={}
        for key in ['learning_note','points','practice','summary','topic','related_contents']:
            if key in prior:record[key]=prior[key]
        from article_archive import ensure_exports
        ensure_exports(record)
        out=core.ingest_record(record)
    elif a.command=='read':out=core.bounded_read(a.id,a.start,a.end,a.budget,a.evidence)
    elif a.command in ['ai-status','ai-history']:
        import ai_learning
        out=ai_learning.manager().status() if a.command=='ai-status' else ai_learning.manager().history(a.id)
    elif a.command=='locate':out=core.locate(a.id,a.evidence,a.start)
    elif a.command=='author':
        import authors
        key=a.id if a.id.startswith('a_') else authors.identity(core.get_content(a.id))['key']
        out=authors.group(core,key,a.offset,a.limit)
    elif a.command=='analyze-video':
        from shot_analysis import prepare
        out=prepare(a.id,a.start,a.end,a.max_shots)
    elif a.command=='backup':
        import backup
        out=backup.create(a.destination)
    elif a.command in ('clips','save-clip'):
        import clips
        out=clips.list_for(a.id,a.offset,a.limit) if a.command=='clips' else clips.save(a.id,a.start,a.end,a.label,a.note)
    elif a.command=='restore':
        import backup
        out=backup.restore(a.archive,a.to)
    elif a.command=='stats':
        out=core.stats()
        if not a.full:out={k:v for k,v in out.items() if k not in ['authors','topics','platforms']}
    elif a.command=='migrate':out=core.migrate(a.catalog)
    elif a.command=='reindex':out=core.rebuild()
    elif a.command=='capabilities':
        from platforms import capabilities
        out=capabilities(pipeline.config())
    elif a.command=='doctor':
        from doctor import report
        out=report()
    elif a.command=='jobs':out=pipeline.jobs()
    elif a.command=='import':
        out=pipeline.enqueue(a.inputs)
        if a.run:pipeline.work_loop()
    elif a.command=='work':pipeline.work_loop();out={'ok':True}
    elif a.command=='retry':out=pipeline.retry(a.id)
    elif a.command=='edit':
        r=core.get_content(a.id);ov=core.overrides(r['id']);edit={'cards':dict(ov.get('cards',{})),'personal_notes':ov.get('personal_notes','')}
        if a.notes is not None:edit['personal_notes']=a.notes
        if a.notes_file:edit['personal_notes']=Path(a.notes_file).read_text()
        if a.status is not None:edit['study_status']=a.status
        if a.clear_tags:edit['tags']=[]
        elif a.tag is not None:edit['tags']=a.tag
        if a.card and a.text:edit['cards'][a.card]={'text':a.text,'context':a.context,'caveat':a.caveat}
        out=core.save_edit(r['id'],edit,r['revision'])
    print(core.dump(out))

if __name__=='__main__':
    try:
        with core.operation('命令行任务'):main()
    except Exception as e:
        print(core.dump({'ok':False,'error':str(e) if isinstance(e,(ValueError,KeyError,RuntimeError)) else type(e).__name__}));sys.exit(1)
