"""Configure a clean local installation; preserve a configured existing library."""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
import core

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--ffmpeg');parser.add_argument('--ffprobe');parser.add_argument('--asr-model');parser.add_argument('--asr-python');a=parser.parse_args()
    cfgpath=core.ROOT/'config.json';cfg=json.loads(cfgpath.read_text()) if cfgpath.exists() else {}
    defaults={'network_python':sys.executable,'asr_python':a.asr_python or sys.executable,
              'ffmpeg':a.ffmpeg or shutil.which('ffmpeg') or '', 'ffprobe':a.ffprobe or shutil.which('ffprobe') or '',
              'asr_model':a.asr_model or '', 'ocr_binary':str(core.ROOT/'runtime/ocr'),
              'downloader_skill':str(core.APP_ROOT/'adapters/wechat/scripts/download.py'),
              'processing_version':1,'ocr_interval_seconds':2,'max_ocr_frames':180,'offline_asr':True,'cloud_asr':False}
    for k,v in defaults.items():cfg.setdefault(k,v)
    for k,v in [('ffmpeg',a.ffmpeg),('ffprobe',a.ffprobe),('asr_model',a.asr_model),('asr_python',a.asr_python)]:
        if v:cfg[k]=v
    for name in ['data','media','inbox','文章档案','runtime']:(core.ROOT/name).mkdir(parents=True,exist_ok=True)
    core.atomic_json(cfgpath,cfg)
    if sys.platform=='darwin' and shutil.which('swiftc') and not Path(cfg['ocr_binary']).is_file():
        result=subprocess.run(['swiftc',str(core.APP_ROOT/'app/ocr.swift'),'-o',cfg['ocr_binary']],capture_output=True)
        if result.returncode:print('Apple Vision OCR 未能编译；其他功能可使用，画面文字识别暂不可用。')
    core.init()
    print('配置已保存；运行 python app/doctor.py 查看可用能力。')

if __name__=='__main__':main()
