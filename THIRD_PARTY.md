上游来源与许可证见 README.md。微信视频号复用部分的原始 MIT 声明保留于 adapters/wechat/scripts/licenses。XHS-Downloader 未包含在此包中，单独安装。Python dependencies 应从各发行包获得相应许可证文本。


# 第三方来源

抖音临时访客扩展 `app/douyin_ytdlp.py` 参考 viking1304/yt-dlp 的 douyin-fix 分支（commit `728fe46fbaa97d6f03efcaf9e766d4db63338b8d`，上游 PR #17826，2026-11-29 核对）。上游代码采用 Unlicense，完整许可在 app/licenses/yt-dlp-Unlicense.txt。只集成请求初始化与签名方法，安装的 yt-dlp 包保持原样。增加作品 ID 校验、缺失标识错误、临时 CSRF 和原作者字段保存。

来源：https://github.com/yt-dlp/yt-dlp/pull/17826

Evil0ctal/Douyin_TikTok_Download_API（本次查看 commit ed4ec42534b1194f8d8c18be7b4ba493334f5321、5.1.13）与 aiaoxd/douyinDownloader 用于方案调研，未运行或捆绑其完整服务。公开移动端分享页仍作为有界备用，主路径为临时匿名请求。


镜头分析实际依赖 Breakthrough/PySceneDetect（scenedetect-headless==0.7.3，BSD-3-Clause）及 OpenCV（opencv-python-headless==4.12.0.88）。从 Python 发行包安装，不捆绑其二进制。项目：https://github.com/Breakthrough/PySceneDetect 。
REA-Video（Apache-2.0）只参考分层镜头阅读与观察/推断分离的设计，未复制代码、未执行其在线模型或自动下载音频分离权重。本库 exports/shots 的 VIDEO.md 不是其官方格式兼容声明。项目：https://github.com/JuneYaooo/rea-video 。
watch-video 仅用于字幕优先的方案参考，本轮未集成其实现：https://github.com/TomGranot/watch-video 。

本库原创代码采用 LICENSE 中的 MIT；第三方代码及安装依赖继续遵守各自许可证。gallery-dl GPL-2.0、XHS-Downloader GPL-3.0；未来捆绑产品时需要按对应许可处理，当前源码包不包含上游运行环境、模型或二进制。

## 本地语音识别

- faster-whisper 1.2.1，https://github.com/SYSTRAN/faster-whisper ，MIT；可选安装，仅运行使用者已准备的离线 CTranslate2 模型，安装器不下载模型。

主动更新使用 cryptography 50.0.2 的 Ed25519 签名/验签（Apache-2.0 OR BSD-3-Clause），通过 PyPI 安装；代码实现参考官方文档 https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/ 。Vercel skills、Sparkle、Tauri updater 仅参考方案，没有复制其源码。
