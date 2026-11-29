"""Portable AI notes, separate from source records and personal overrides."""
import json
import re
from pathlib import Path


def valid_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'ai_[0-9a-f]{32}', value):
        raise ValueError('AI 记录编号无效')
    return value


def saved_notes(data, cid):
    # cid originates from the owning content table, not a filesystem parameter.
    notes = []
    for p in (Path(data) / 'ai/saved' / cid).glob('ai_*.json'):
        r = json.loads(p.read_text(encoding='utf-8'))
        if r.get('content_id') == cid and r.get('saved_at'):
            notes.append(r)
    return sorted(notes, key=lambda r: r['saved_at'], reverse=True)


def result_text(result):
    return '\n\n'.join([result.get('title', ''), result.get('intro', ''),
                        *[s['heading'] + '\n' + s['text'] for s in result.get('sections', [])],
                        result.get('caveat', '')]).strip()


def search_documents(data, cid):
    return [{'id':r['id'], 'kind':'ai_note', 'text':result_text(r['result']),
             'start':None, 'evidence_id':None} for r in saved_notes(data, cid)]


def markdown(note,base_url='http://127.0.0.1:8766'):
    r = note['result']
    lines = ['# ' + r['title'], '', '来源：' + note['source_title'],
             '作者：' + note['source_author'], 'AI 整理 · ' + note['saved_at'],
             '引擎：' + note.get('engine', 'Codex') + ' · 模型：' + note.get('model', '命令行默认'), '']
    if note.get('question'):
        lines += ['问题：' + note['question'], '']
    lines += [r['intro'], '']
    for section in r['sections']:
        lines += ['## ' + section['heading'], '', section['text'], '']
        for eid in section['evidence_ids']:
            lines += ['[查看来源 ' + eid + ']('+base_url+'/#' + note['content_id'] + '?e=' + eid + ')']
        lines += ['']
    lines += ['核对提示：' + r['caveat'], '', '来源快照：' + note['source_hash'], '']
    return '\n'.join(lines)
