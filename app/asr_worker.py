import json,sys,time
from pathlib import Path
from faster_whisper import WhisperModel
path,model_path=sys.argv[1:3]
if not Path(model_path).is_dir():raise RuntimeError('Offline model not found')
model=WhisperModel(model_path,device='cpu',compute_type='int8',cpu_threads=6,local_files_only=True)
segments,info=model.transcribe(path,beam_size=3,vad_filter=True,vad_parameters={'min_silence_duration_ms':600},condition_on_previous_text=False)
rows=[{'start':round(s.start,3),'end':round(s.end,3),'text':s.text.strip(),'no_speech_prob':round(s.no_speech_prob,4)} for s in segments if s.text.strip()]
print(json.dumps({'status':'complete' if rows else 'no-speech-recognized','segments':rows,
    'text':'\n'.join(s['text'] for s in rows),'language':info.language,'engine':'faster-whisper small / CPU int8 / offline',
    'basis':'本地自动语音识别；未经逐字人工核对，专有名词和数字可能误识别','cloud_upload':False},ensure_ascii=False))
