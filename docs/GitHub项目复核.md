# GitHub 项目复核 · 2026-11-29

以能融入本库、可维护、依赖成本和许可证为准。库的交互保持现有卡片形式，按需采用底层能力。

|项目|作用|本库采取方式|
|---|---|---|
|[yt-dlp](https://github.com/yt-dlp/yt-dlp)|多站单视频下载与元信息|已有直接依赖；保留独立适配器、下载后解码校验与原字段|
|[yt-dlp 抖音修复 PR #17826](https://github.com/yt-dlp/yt-dlp/pull/17826)|临时匿名访客请求与签名修复|之前已集成经过样本验证的方法到自有扩展；不整包替换。公开短链接及作品 ID 校验保留|
|[PySceneDetect](https://github.com/Breakthrough/PySceneDetect)|镜头切换检测|本轮实际接入 scenedetect-headless==0.7.3，独立可选依赖；新鲜安装、合成镜头和真实短视频测试|
|[REA-Video](https://github.com/JuneYaooo/rea-video)|逐镜头逆向与分层 VIDEO.md 输出|参考分层目录及观察/推测分离；未安装完整服务、未复制代码、未自动使用在线模型。当前本库格式未声称兼容 videomd|
|[watch-video](https://github.com/TomGranot/watch-video)|平台字幕与带时间帧分析 Skill|参考字幕优先思路；本轮未集成实现|
|[gallery-dl](https://github.com/mikf/gallery-dl)|多平台图文采集|已有依赖；统一为本库内容清单，受各站访问限制|
|[XHS-Downloader](https://github.com/JoeanAmier/XHS-Downloader)|小红书内容解析与下载|已有外部适配器；需要使用者独立安装和配置，源码包未捆绑|
|[Trafilatura](https://github.com/adbar/trafilatura)|网页正文和元信息|已有直接依赖；输出原文/离线包，不冒充原网页全布局|
|[SingleFile](https://github.com/gildas-lormeau/SingleFile)|浏览器页面保存|适合后续浏览器收集入口；当前可导入保存的 HTML，扩展尚未接入|

## 不默认整套安装的原因

REA-Video 等完整逆向工具可能配置视觉模型、音频分离权重及制作模型。本库此次优先本机镜头证据，再由使用者已有 Agent 按问题分析，避免把新的账户、模型和服务变成日常检索的硬依赖。

Evil0ctal/Douyin_TikTok_Download_API 等可作为复杂平台的额外适配方案，但本库已有工作路线，不增加长期运行的服务与登录态管理作为默认要求。

PySceneDetect 0.7 时间 API 有变化；实现按本机安装版本核对，浮点时间为秒，切点输出与关键帧范围均测试。单次限制 600 秒和镜头数量，表明实际覆盖范围。

## 第三方许可

原创代码 MIT。yt-dlp 自有扩展参考 Unlicense；微信下载片段的 MIT 文本保留。PySceneDetect BSD-3-Clause，REA-Video Apache-2.0 仅设计参考，gallery-dl GPL-2.0，XHS-Downloader GPL-3.0。完整声明见 THIRD_PARTY.md；源包不含第三方运行环境、媒体、权重或二进制。
