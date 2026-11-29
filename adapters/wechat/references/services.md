# 解析路线与维护

仅在解析失效、签名库变化、媒体域名变化或用户询问来源时读取。最后实际验证：2026-11-25，输入 `https://weixin.qq.com/sph/AKoYmirSAp`。

## 主路线

- 来源：https://github.com/codersjj/sph-downloader ，基准 commit `7f288f5`，MIT 许可证保存在 `scripts/licenses/codersjj-MIT.txt`。
- `scripts/sign.cjs` 精简自上游 `app.js` 的浏览器桩、AlgoSign 初始化和签名部分；删掉 GUI、下载逻辑和消息解析，只输出签名 JSON。Node 权限进程禁止任意文件读写、子进程和本机插件；没有全面审计签名 JS，不能视为彻底的安全隔离。
- 分享 ID → `ID##1`；用 `new AlgoSign({appId:'sph'})` 为 `{id,path:'/sph/public/quick'}` 生成 `_sign`。Python GET `https://sph.miuistore.com/sph/public/quick`，参数 `id`、`sign`、`_from`、`title`。
- 成功 JSON：`error:0,url,_data,media:{title,file_size,...}`。`_data` 是 base64 XOR 密钥，仅 XOR 前 `len(key)` 字节，后续字节原样保留。不要循环密钥对整个文件 XOR。
- 签名资源：https://sph.miuistore.com/plugins/sph/enc.js 。原仓库不分发该资源，本技能便携 ZIP 同样排除它。首次使用从源站获取，随后复用 `cache/sph_enc.js`；本机已放入经过验证的缓存。
- 固定 SHA256：`b6dfb379740a26c4371b48d2010f1c7059e4c0f477fc23e13d55ac625b6a18e5`。资源变化时主路线停止执行，先尝试备用路线。确需更新时核查最新上游与资源，更新哈希后再真实测试，不关闭完整性检查。
- 已验证媒体：`wxapp.tc.qq.com`，头部密钥 131072 字节，下载 2991719 字节；实际 720×1280、30fps、约28.91秒，H.264/AAC，完整解码通过。

## 备用路线

- 来源：https://github.com/shuzibaba/wechat-channels-share-link-downloader ，基准 commit `5ab7e0e`，MIT 许可证保存在 `scripts/licenses/shuzibaba-MIT.txt`。Python 适配其接口和数据格式，未捆绑 npm 或 GUI。
- 顺序：`https://api.bugpk.com/api/wxsph` → `https://api.bugpk.com/api/short_videos`；GET `url=<公开分享链接>`，Referer `https://www.baidu.com/`。
- 成功：`code:200,data:{url,title,author:{name}|string,quality}`。无需 XOR，已验证媒体域名 `finder.video.qq.com`。
- 首个端点已验证，返回1832066字节，实际720×1280、24fps、约28.92秒；服务标注1080p与实际不符。第二端点保留自上游作为末级备用，未单独验证这条视频。

## 有界排查

1. 区分解析HTTP失败、签名失败、返回域名不允许、下载不完整、视频解码失败。脚本不会输出含令牌的媒体地址或密钥；需要调试时临时文件只存任务 `work/`，不交付。
2. Node 不支持权限参数时使用已安装的 Node 24+ 或直接 `--route bugpk`，不要去掉权限限制运行陌生签名代码。FFmpeg/ffprobe 缺失时找到现成工具或报告验证条件缺失。
3. 域名白名单只含实测 `finder.video.qq.com`、`wxapp.tc.qq.com`。遇到新 CDN，先确认属于腾讯且确为返回视频源，再针对性更新；每次重定向同样检查，不允许任意域名或 HTTP。
4. 仅在已保存路线失效时检查上述 GitHub 仓库及其当前文档。`sph.litao.workers.dev` 在2026-11-25的多个请求环境均出现TLS失败；引用同一后端的其他GUI不构成独立备用。Yuanbao登录方案、微信代理/抓包方案均不属于当前授权范围。

两条路线依赖外部服务，可用性会变化；已验证仅证明该公开链接在验证日期可用。重复调用的默认复用功能检查现有文件SHA256和视频流，不再次请求服务，也不重复完整解码已通过且字节未变的文件。
