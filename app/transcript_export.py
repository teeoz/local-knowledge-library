"""Mixed-media transcript export retains attachment identity and local time."""
import core

def export_transcript(r,folder,mapping):
    rows=[{**{k:v for k,v in s.items() if k!='media_file'},'media_file':mapping.get(s.get('media_file'))} for s in r.get('segments',[])]
    core.atomic_json(folder/'transcript.json',rows)
    text=[]
    for s in rows:
        t=float(s.get('start') or 0)
        text.append(f"[媒体 {int(s.get('media_index',0))+1} · {int(t//60):02d}:{int(t%60):02d}] {s.get('text','')}")
    (folder/'transcript.txt').write_text('\n'.join(text)+'\n',encoding='utf-8')
    return {'transcript.json','transcript.txt'}
