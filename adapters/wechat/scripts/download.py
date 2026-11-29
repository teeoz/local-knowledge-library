#!/usr/bin/env python3
"""Download a public Channels link without a WeChat client or browser session.

Python standard library; Node >=22 for the preferred signer; ffprobe/ffmpeg for
verification. Resolver conventions from the MIT projects listed in references.
Stdout is a sanitized JSON result. Signed URLs and XOR keys stay in memory.
"""
import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIGN_URL = 'https://sph.miuistore.com/plugins/sph/enc.js'
SIGN_SHA256 = 'b6dfb379740a26c4371b48d2010f1c7059e4c0f477fc23e13d55ac625b6a18e5'
MEDIA_HOSTS = {'finder.video.qq.com', 'wxapp.tc.qq.com'}
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36'
FFTOOLS = Path('/Applications/ChatCut.app/Contents/Resources/app.asar.unpacked/node_modules/ffmpeg-ffprobe-static')


class DownloadError(Exception):
    pass


def normalize_share(raw):
    candidates = re.findall(r'https://[^\s<>"\u3000]+', raw.strip())
    if len(candidates) != 1:
        raise DownloadError('请提供一个 https://weixin.qq.com/sph/<ID> 分享链接')
    try:
        u = urllib.parse.urlsplit(candidates[0].rstrip('。，,；;）)]'))
        if u.username or u.password or u.port not in (None, 443):
            raise ValueError()
        if u.scheme != 'https':
            raise ValueError()
        if u.hostname == 'weixin.qq.com':
            match = re.fullmatch(r'/sph/([A-Za-z0-9]+)/?', u.path)
            ident = match.group(1) if match else None
        elif u.hostname == 'channels.weixin.qq.com' and u.path.startswith('/finder-preview/pages/sph'):
            ident = urllib.parse.parse_qs(u.query).get('id', [''])[0]
        else:
            ident = None
        if not ident or not re.fullmatch(r'[A-Za-z0-9]{1,200}', ident):
            raise ValueError()
    except (ValueError, TypeError):
        raise DownloadError('链接不是支持的微信视频号公开分享链接') from None
    return ident, 'https://weixin.qq.com/sph/' + ident


def check_url(url, hosts):
    try:
        u = urllib.parse.urlsplit(url)
        valid = (u.scheme == 'https' and u.hostname in hosts
                 and not u.username and not u.password and u.port in (None, 443))
    except ValueError:
        valid = False
    if not valid:
        raise DownloadError('解析地址或重定向使用了未允许的域名/协议')


class CheckedRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request(url, hosts, timeout=30, referer=''):
    check_url(url, hosts)
    # No cookies, saved credentials or system/browser proxy configuration.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), CheckedRedirect(hosts))
    headers = {'User-Agent': UA, 'Accept-Encoding': 'identity'}
    if referer:
        headers['Referer'] = referer
    req = urllib.request.Request(url, headers=headers)
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        raise DownloadError('HTTP ' + str(exc.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise DownloadError('网络连接失败或超时') from None


def json_request(url, hosts, timeout, referer):
    with request(url, hosts, timeout, referer) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise DownloadError('解析响应过大')
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeError):
        raise DownloadError('解析服务没有返回 JSON') from None
    if not isinstance(result, dict):
        raise DownloadError('解析响应格式错误')
    return result


def file_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def signature_file(timeout):
    cache = ROOT / 'cache'
    cache.mkdir(mode=0o700, exist_ok=True)
    target = cache / 'sph_enc.js'
    if target.is_file():
        if file_hash(target) != SIGN_SHA256:
            raise DownloadError('签名库校验不匹配；需按 references/services.md 核查更新')
        return target
    with request(SIGN_URL, {'sph.miuistore.com'}, timeout) as response:
        code = response.read(1024 * 1024 + 1)
    if len(code) > 1024 * 1024 or hashlib.sha256(code).hexdigest() != SIGN_SHA256:
        raise DownloadError('服务端签名库已变化；暂停执行该代码并尝试备用路线')
    fd, name = tempfile.mkstemp(prefix='.sign-', dir=cache)
    temp = Path(name)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(code)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target


def make_sign(ident, timeout):
    node = shutil.which('node')
    if not node:
        raise DownloadError('主路线需要 Node.js 22 或以上；尝试备用路线')
    sigfile = signature_file(timeout).resolve()
    helper = (ROOT / 'scripts/sign.cjs').resolve()
    command = [node, '--permission', '--allow-fs-read=' + str(helper),
               '--allow-fs-read=' + str(sigfile), str(helper), ident + '##1', str(sigfile)]
    try:
        run = subprocess.run(command, cwd=sigfile.parent, env={'PATH': os.environ.get('PATH', '')},
                             capture_output=True, timeout=timeout, check=False)
        data = json.loads(run.stdout) if run.returncode == 0 else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise DownloadError('主路线签名生成失败或超时') from None
    sign = data.get('sign')
    if not isinstance(sign, str) or not sign or len(sign) > 65536:
        raise DownloadError('主路线签名不可用；Node 须支持 --permission')
    return sign


def resolve_miuistore(ident, share, timeout):
    query = urllib.parse.urlencode({'id': ident + '##1', 'sign': make_sign(ident, timeout), '_from': '', 'title': ''})
    data = json_request('https://sph.miuistore.com/sph/public/quick?' + query,
                        {'sph.miuistore.com'}, timeout, 'https://sph.miuistore.com/')
    if data.get('error') != 0 or not isinstance(data.get('url'), str):
        raise DownloadError('主路线解析失败，error=' + str(data.get('error'))[:20])
    check_url(data['url'], MEDIA_HOSTS)
    try:
        key = base64.b64decode(data.get('_data') or '', validate=True)
    except (ValueError, TypeError):
        raise DownloadError('解密信息格式错误') from None
    if len(key) > 1024 * 1024:
        raise DownloadError('解密信息超出上限')
    media = data.get('media') if isinstance(data.get('media'), dict) else {}
    return {'url': data['url'], 'key': key, 'title': str(media.get('title') or ''), 'author': '', 'route': 'miuistore'}


def resolve_bugpk(ident, share, timeout, endpoint):
    data = json_request('https://api.bugpk.com/api/' + endpoint + '?' + urllib.parse.urlencode({'url': share}),
                        {'api.bugpk.com'}, timeout, 'https://www.baidu.com/')
    media = data.get('data')
    if data.get('code') != 200 or not isinstance(media, dict) or not isinstance(media.get('url'), str):
        raise DownloadError('备用路线解析失败，code=' + str(data.get('code'))[:20])
    check_url(media['url'], MEDIA_HOSTS)
    author = media.get('author') or ''
    if isinstance(author, dict):
        author = author.get('name') or ''
    return {'url': media['url'], 'key': b'', 'title': str(media.get('title') or media.get('desc') or ''),
            'author': str(author), 'route': 'bugpk-' + endpoint}


def download_to(info, target, timeout, max_bytes, deadline):
    count = 0
    key = info['key']
    with request(info['url'], MEDIA_HOSTS, timeout, 'https://channels.weixin.qq.com/') as response:
        if response.status != 200:
            raise DownloadError('媒体响应不是完整文件')
        try:
            expected = int(response.headers.get('Content-Length', '0'))
        except ValueError:
            raise DownloadError('媒体文件长度格式错误') from None
        if expected < 0 or expected > max_bytes:
            raise DownloadError('媒体文件超过下载大小上限')
        with target.open('wb') as handle:
            while True:
                if time.monotonic() > deadline:
                    raise DownloadError('下载超过时间上限')
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                if count + len(chunk) > max_bytes:
                    raise DownloadError('媒体文件超过下载大小上限')
                if count < len(key):
                    n = min(len(chunk), len(key) - count)
                    chunk = bytes(a ^ b for a, b in zip(chunk[:n], key[count:count + n])) + chunk[n:]
                handle.write(chunk)
                count += len(chunk)
    if count < 12 or (expected and count != expected) or count < len(key):
        raise DownloadError('媒体下载不完整')
    with target.open('rb') as handle:
        if handle.read(12)[4:8] != b'ftyp':
            raise DownloadError('文件头不是可播放的 MP4')
    return count


def find_tool(name, explicit):
    if explicit:
        candidate = Path(explicit).expanduser()
        if not candidate.is_file() or not os.access(candidate, os.X_OK):
            raise DownloadError(name + ' 路径不可执行')
        return str(candidate.resolve())
    return shutil.which(name) or (str(FFTOOLS / name) if (FFTOOLS / name).is_file() else None)


def verify(path, probe, decoder, allow_limited, full=True):
    if not probe:
        if allow_limited:
            return {'verification': 'header-and-length-only', 'streams': [], 'duration_seconds': None}
        raise DownloadError('未找到 ffprobe')
    cmd = [probe, '-v', 'error', '-show_entries',
           'format=duration,size:stream=index,codec_name,codec_type,width,height,avg_frame_rate', '-of', 'json', str(path)]
    try:
        run = subprocess.run(cmd, capture_output=True, timeout=60)
        data = json.loads(run.stdout) if run.returncode == 0 else {}
        streams = data.get('streams') or []
        video = next((s for s in streams if s.get('codec_type') == 'video'), None)
        duration = float(data.get('format', {}).get('duration', 0))
        if not video or duration <= 0 or not video.get('width') or not video.get('height'):
            raise DownloadError('文件没有有效的视频流/时长')
        if full and decoder:
            run = subprocess.run([decoder, '-nostdin', '-v', 'error', '-xerror', '-i', str(path), '-f', 'null', '-'],
                                 capture_output=True, timeout=max(120, min(1800, duration * 2 + 60)))
            if run.returncode != 0:
                raise DownloadError('FFmpeg 完整解码校验失败')
        elif full and not allow_limited:
            raise DownloadError('未找到 ffmpeg，无法完成解码校验')
        return {'duration_seconds': duration, 'width': video['width'], 'height': video['height'],
                'frame_rate': video.get('avg_frame_rate'), 'streams': streams,
                'verification': 'full-decode' if decoder and full else 'probe-only'}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise DownloadError('视频校验失败或超时') from None


def filename(title, ident):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', '_', title).strip(' .')[:60]
    return (name or '视频号') + '_' + ident + '.mp4'


def commit_without_overwrite(temp, desired):
    # Hard-link creation is atomic and fails if another file already owns the name.
    for index in range(1000):
        dest = desired if index == 0 else desired.with_name(desired.stem + '_' + str(index) + desired.suffix)
        try:
            os.link(temp, dest)
            temp.unlink()
            return dest
        except FileExistsError:
            continue
    raise DownloadError('无法分配未使用的输出文件名')


def reusable(output, ident, share, probe, decoder, allow_limited):
    for metadata in sorted(output.glob(ident + '.download*.json')):
        try:
            item = json.loads(metadata.read_text())
            name = item.get('filename', '')
            if item.get('schema') != 1 or item.get('share_url') != share or not name or Path(name).name != name:
                continue
            target = output / name
            if not target.is_file() or target.is_symlink() or target.stat().st_size != item['bytes']:
                continue
            if file_hash(target) != item['sha256']:
                continue
            if item.get('verification') != 'full-decode' and not allow_limited:
                continue
            verify(target, probe, decoder, allow_limited, full=False)
            return {**item, 'path': str(target.resolve()), 'metadata_path': str(metadata.resolve()), 'reused': True}
        except (KeyError, ValueError, OSError, DownloadError):
            continue
    return None


def run(args):
    ident, share = normalize_share(args.share)
    probe = find_tool('ffprobe', args.ffprobe)
    decoder = find_tool('ffmpeg', args.ffmpeg)
    if (not probe or not decoder) and not args.allow_limited_verification:
        raise DownloadError('需要 ffprobe 和 ffmpeg 才能完成校验；可用 --ffprobe/--ffmpeg 指定路径')
    output = Path(args.output_dir).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    if not args.force:
        existing = reusable(output, ident, share, probe, decoder, args.allow_limited_verification)
        if existing:
            return existing
    routes = [('miuistore', lambda: resolve_miuistore(ident, share, args.timeout))]
    backups = [(endpoint, lambda ep=endpoint: resolve_bugpk(ident, share, args.timeout, ep))
               for endpoint in ('wxsph', 'short_videos')]
    if args.route == 'auto':
        routes += backups
    elif args.route == 'bugpk':
        routes = backups
    failures = []
    for label, resolve in routes:
        temp = None
        try:
            print('尝试解析路线：' + label, file=sys.stderr, flush=True)
            info = resolve()
            fd, temporary = tempfile.mkstemp(prefix='.' + ident + '-', suffix='.part', dir=output)
            os.close(fd)
            temp = Path(temporary)
            print('下载并校验视频…', file=sys.stderr, flush=True)
            size = download_to(info, temp, args.timeout, args.max_bytes, time.monotonic() + args.download_timeout)
            checks = verify(temp, probe, decoder, args.allow_limited_verification)
            digest = file_hash(temp)
            dest = commit_without_overwrite(temp, output / filename(args.name or info['title'], ident))
            result = {'schema': 1, 'share_url': share, 'id': ident, 'filename': dest.name,
                      'title': info['title'][:500], 'author': info['author'][:100], 'route': info['route'],
                      'bytes': size, 'sha256': digest, **checks}
            try:
                fd, temporary = tempfile.mkstemp(prefix='.' + ident + '-meta-', suffix='.part', dir=output)
                temp = Path(temporary)
                with os.fdopen(fd, 'w') as handle:
                    json.dump(result, handle, ensure_ascii=False, indent=2)
                    handle.write('\n')
                metadata = commit_without_overwrite(temp, output / (ident + '.download.json'))
            except (OSError, DownloadError):
                # The verified video is already durable: never redownload it for a metadata failure.
                return {**result, 'path': str(dest), 'reused': False, 'metadata_warning': '校验记录未能保存'}
            return {**result, 'path': str(dest), 'metadata_path': str(metadata), 'reused': False}
        except (DownloadError, OSError, ValueError, http.client.HTTPException) as exc:
            # Do not print raw HTTP URLs or response bodies, which may contain media tokens.
            message = str(exc) if isinstance(exc, DownloadError) else '下载或本地文件操作失败'
            failures.append(label + ': ' + message)
            print(failures[-1], file=sys.stderr, flush=True)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
    raise DownloadError('；'.join(failures) + '。停止重试；查看 references/services.md')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('share', help='公开视频号分享链接或含单个链接的分享文本')
    parser.add_argument('--output-dir', required=True, help='视频和校验记录的输出目录')
    parser.add_argument('--name', help='可选文件名主体')
    parser.add_argument('--route', choices=('auto', 'miuistore', 'bugpk'), default='auto')
    parser.add_argument('--timeout', type=int, default=30, help='网络请求/签名超时秒数')
    parser.add_argument('--download-timeout', type=int, default=600, help='单路线下载总时限秒数')
    parser.add_argument('--max-bytes', type=int, default=2 * 1024 * 1024 * 1024)
    parser.add_argument('--force', action='store_true', help='跳过已校验文件的复用；仍不覆盖原文件')
    parser.add_argument('--ffprobe')
    parser.add_argument('--ffmpeg')
    parser.add_argument('--allow-limited-verification', action='store_true', help='仅在用户接受时允许缺少解码校验')
    args = parser.parse_args()
    if not 1 <= args.timeout <= 120 or args.download_timeout < 1 or args.max_bytes < 12:
        parser.error('超时或文件上限参数无效')
    try:
        print(json.dumps(run(args), ensure_ascii=False))
    except DownloadError as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False))
        return 1
    except KeyboardInterrupt:
        print(json.dumps({'ok': False, 'error': '用户中止下载'}, ensure_ascii=False))
        return 130
    return 0


if __name__ == '__main__':
    sys.exit(main())
