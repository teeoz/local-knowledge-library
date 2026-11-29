// Signature adapter derived from codersjj/sph-downloader app.js, commit 7f288f5.
// MIT license: see licenses/codersjj-MIT.txt.
'use strict';
const fs = require('node:fs');
const vm = require('node:vm');
const crypto = require('node:crypto');
const API_BASE = 'https://sph.miuistore.com';
const QUICK_PATH = '/sph/public/quick';
const ENC_JS = process.argv[3];
const ENC_JS_URL = `${API_BASE}/plugins/sph/enc.js`;
const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36';
function buildSandbox() {
  const elStub = () => ({
    style: {}, appendChild() {}, removeChild() {}, getAttribute() { return null; }, setAttribute() {},
    querySelector() { return null; }, querySelectorAll() { return []; },
    addEventListener() {}, removeEventListener() {}, parentNode: null, childNodes: []
  });
  // canvas stub：指纹计算用，toDataURL 返回固定值保证指纹稳定
  const canvasStub = () => {
    const ctx = {
      fillStyle: '', font: '', textBaseline: '',
      fillRect() {}, strokeRect() {}, fillText() {}, strokeText() {},
      arc() {}, beginPath() {}, closePath() {}, fill() {}, stroke() {},
      getImageData(x, y, w, h) { return { data: new Uint8ClampedArray(w * h * 4), width: w, height: h }; },
      quadraticCurveTo() {}, bezierCurveTo() {}, lineTo() {}, moveTo() {},
      ellipse() {}, rect() {}, clip() {}, rotate() {}, translate() {}, scale() {}, transform() {}, setTransform() {},
      measureText() { return { width: 100 }; },
      createLinearGradient() { return { addColorStop() {} }; },
      createRadialGradient() { return { addColorStop() {} }; },
      drawImage() {}, putImageData() {}, clearRect() {}, save() {}, restore() {}
    };
    return {
      width: 200, height: 40,
      getContext() { return ctx; },
      toDataURL() { return 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='; }
    };
  };
  const storage = () => {
    const s = {};
    return {
      getItem(k) { return k in s ? s[k] : null; },
      setItem(k, v) { s[k] = String(v); },
      removeItem(k) { delete s[k]; },
      clear() { for (const k in s) delete s[k]; },
      key(i) { return Object.keys(s)[i] || null; },
      get length() { return Object.keys(s).length; }
    };
  };
  return {
    console: { log() {}, error() {}, warn() {}, info() {}, debug() {} },
    setTimeout, setInterval, clearTimeout, clearInterval,
    Date,
    crypto: {
      getRandomValues(arr) { const b = crypto.randomBytes(arr.length); arr.set(b); return arr; },
      subtle: crypto.webcrypto.subtle,
      randomUUID() { return crypto.randomUUID(); }
    },
    performance: require('perf_hooks').performance,
    TextEncoder: require('util').TextEncoder,
    TextDecoder: require('util').TextDecoder,
    atob: (s) => Buffer.from(s, 'base64').toString('binary'),
    btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
    document: {
      querySelector() { return null; }, querySelectorAll() { return []; },
      createElement(tag) { return tag === 'canvas' ? canvasStub() : elStub(); },
      createEvent() { return { initEvent() {} }; },
      documentElement: elStub(), body: elStub(), head: elStub(),
      addEventListener() {}, removeEventListener() {}, cookie: ''
    },
    location: {
      href: `${API_BASE}/`, protocol: 'https:', hostname: 'sph.miuistore.com',
      host: 'sph.miuistore.com', port: '', origin: API_BASE,
      pathname: '/', search: '', hash: '', replace() {}
    },
    navigator: {
      userAgent: UA, platform: 'MacIntel', language: 'zh-CN', languages: ['zh-CN'],
      cookieEnabled: true, hardwareConcurrency: 8, deviceMemory: 8, maxTouchPoints: 0
    },
    localStorage: storage(),
    sessionStorage: storage()
  };
}

let _signer = null;
function getSigner() {
  if (_signer) return _signer;
  if (!fs.existsSync(ENC_JS)) {
    // 首次运行：从源站拉取签名库到本地 vendor/
    throw new Error('签名库未就绪：请先运行 node setup.js（会从 ' + ENC_JS_URL + ' 下载 vendor/sph_enc.js）');
  }
  const code = fs.readFileSync(ENC_JS, 'utf8');
  const sandbox = buildSandbox();
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  sandbox.self = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(code, sandbox, { filename: 'enc.js', timeout: 10000 });
  if (typeof sandbox.AlgoSign !== 'function') throw new Error('enc.js 加载失败：未找到 AlgoSign');
  _signer = new sandbox.AlgoSign({ appId: 'sph' });
  return _signer;
}

async function makeSign(id) {
  const algo = getSigner();
  const r = await algo.sign({ id, path: QUICK_PATH });
  if (!r || !r._sign) throw new Error('签名生成失败');
  return r._sign;
}


if (!/^[A-Za-z0-9]+##1$/.test(process.argv[2] || '') || !ENC_JS) {
  process.stderr.write('Invalid signing input\n'); process.exit(1);
}
makeSign(process.argv[2]).then(sign => {
  process.stdout.write(JSON.stringify({ sign })); process.exit(0);
}).catch(() => { process.stderr.write('Signature generation failed\n'); process.exit(1); });
