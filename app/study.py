"""Build a readable note from preserved summaries and learning points."""
def learning_note(record, cards=None):
    saved=record.get('learning_note')
    if isinstance(saved,dict) and saved.get('sections'):
        return saved
    points=[k.get('text','') for k in cards] if cards is not None else record.get('points',[])
    points=list(dict.fromkeys(str(p).strip() for p in points if str(p).strip()))
    sections=[]
    if points:sections.append({'heading':'核心理解','paragraphs':[''.join(points)]})
    practice=record.get('practice') or []
    if practice:sections.append({'heading':'动手练习','steps':practice})
    return {'intro':record.get('summary') or '', 'sections':sections,
            'basis':'已有内容摘要、学习要点与练习建议的整理'}


def note_text(note):
    parts=[note.get('intro') or '']
    for section in note.get('sections',[]):
        parts.append(section.get('heading') or '')
        parts.extend(section.get('paragraphs') or [])
        parts.extend(section.get('steps') or [])
    return '\n\n'.join(str(p) for p in parts if p)


def note_markdown(record, note):
    parts=['# '+record.get('editor_title','学习笔记'),'',note.get('intro') or '','']
    status=record.get('study_status','')
    if status:parts+=['学习状态：'+{'to_learn':'待学习','learning':'正在学','learned':'已学完'}.get(status,status),'']
    if record.get('tags'):parts+=['标签：'+'、'.join(record['tags']),'']
    for section in note.get('sections',[]):
        parts+=['## '+section.get('heading','笔记'),'']
        for p in section.get('paragraphs',[]):parts+=[str(p),'']
        parts += [str(n)+'. '+str(p) for n,p in enumerate(section.get('steps',[]),1)]
        parts.append('')
    parts+=['## 我的补充','',record.get('personal_notes') or '','', '## 来源','']
    parts += [o['url'] for o in record.get('origins',[]) if o.get('url')]
    return '\n'.join(parts)+'\n'
