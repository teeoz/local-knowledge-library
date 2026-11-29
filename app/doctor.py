"""Compact local dependency report; never downloads models or reads credentials."""
import importlib.util
import json
import platform
import shutil
import subprocess
from pathlib import Path
import pipeline

def report():
    cfg=pipeline.config();checks={}
    for name in ['ffmpeg','ffprobe','network_python','asr_python','ocr_binary']:
        value=cfg.get(name,'');checks[name]={'available':bool(value and (Path(value).is_file() or shutil.which(value))),
                                           'required_for':{'ffmpeg':'音视频校验与截图','ffprobe':'媒体参数','ocr_binary':'画面及配图 OCR','asr_python':'本地逐字稿','network_python':'下载与正文提取'}[name]}
    for module in ['yt_dlp','gallery_dl','trafilatura','bs4','markdownify','markdown_it','PIL','pypdf','scenedetect','cv2']:
        checks[module]={'available':importlib.util.find_spec(module) is not None}
    checks['node']={'available':bool(shutil.which('node'))}
    checks['asr_model']={'available':bool(cfg.get('asr_model') and Path(cfg['asr_model']).is_dir())}
    try:
        p=subprocess.run([cfg['asr_python'],'-c','import importlib.util;print(bool(importlib.util.find_spec("faster_whisper")))'],capture_output=True,text=True,timeout=10)
        available=p.returncode==0 and p.stdout.strip()=='True'
    except (OSError,subprocess.TimeoutExpired):available=False
    checks['asr_engine']={'available':available,'required_for':'无平台字幕时的本地逐字稿'}
    checks['wechat_downloader']={'available':bool(cfg.get('downloader_skill') and Path(cfg['downloader_skill']).is_file()),'third_party_resolution':True}
    checks['xhs']={'available':all(cfg.get(k) and Path(cfg[k]).exists() for k in ['xhs_python','xhs_repo'])}
    return {'os':platform.system(),'local_only':True,'cloud_asr':False,'checks':checks,
            'ready_for_articles':all(checks[k]['available'] for k in ['trafilatura','bs4','markdownify']),
            'ready_for_video':all(checks[k]['available'] for k in ['ffmpeg','ffprobe','yt_dlp'])}

if __name__=='__main__':print(json.dumps(report(),ensure_ascii=False))
