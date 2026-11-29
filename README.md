# 本地卡片知识库

保留喜欢的卡片浏览方式，把链接、视频、文章、图文和自己的理解放到同一处。原件、原作者信息、逐字稿、画面文字、整理笔记与个人补充分开保存。

版本 0.4.0。公开仓库：https://github.com/teeoz/local-knowledge-library 。源码可共同维护，每个人的资料独立保存在仓库之外。发布源码不等于共享知识库，也不会自动同步个人内容。

## 发给 AI 的安装提示词

见 [可直接转发的短提示词](docs/安装提示词.md)。需要有本机文件和终端权限的 Agent。仓库内包含 [通用 Skill](.agents/skills/local-knowledge-library/SKILL.md)，其他 Agent 也可读它并调用相同 CLI。

## 安装与打开

需要 Python 3.12+。旧 Python 会尝试查找已安装的 python3.12 / 3.13 / 3.14。下载 ZIP 或克隆后，在仓库目录运行（Windows 通常使用 `python` 或 `py -3.12` 替换 `python3`）：

```sh
git clone https://github.com/teeoz/local-knowledge-library.git
cd local-knowledge-library
python3 install.py --analysis
python3 kb.py doctor
python3 kb.py start
```

默认个人资料目录为 `~/LocalKnowledgeLibrary`。自定义：`python3 install.py --home /绝对路径/我的知识库 --analysis`。安装不会搬动已有知识库。

打开 start 实际打印的地址，通常是 `http://127.0.0.1:8766/`；端口占用时自动选择附近端口。服务仅绑定本机。Mac 可双击 `运行.command`，Windows/Linux 使用上面命令。

视频下载、校验和截图需要独立 FFmpeg/FFprobe。已安装时可让 AI 检查并配置：

```sh
python3 install.py --analysis --ffmpeg /绝对路径/ffmpeg --ffprobe /绝对路径/ffprobe
```

Mac 使用 swiftc 编译 Apple Vision OCR。Linux/Windows 尚未提供 OCR 引擎，缺失时显示部分完成。视频优先读取原平台可取得的字幕，注明人工上传或自动字幕及语言。没有可用字幕时，逐字稿使用本地 faster-whisper 与已准备好的模型；`python3 install.py --asr --asr-model /模型绝对路径` 安装引擎并指定离线模型，`--asr-python` 可复用已有环境。安装不会自动下载大模型或启用收费模型。doctor 将显示每项能力是否可用。

FFmpeg 安装方法和新手演示见 [朋友上手指南](docs/朋友上手指南.md)。

## 日常使用

网页添加单条链接、平台分享文本或上传本地文件；检索知识卡片，阅读资料，修改标签、学习状态和个人笔记。视频详情保留来源链接、原作者信息与可取得的作者主页，点击作者查看已经保存的相关内容。

```sh
python3 kb.py import "链接或本地文件" --run
python3 kb.py search "关键词" --limit 8
python3 kb.py read v_内容ID --budget 4000
python3 kb.py locate v_内容ID
python3 kb.py author v_内容ID
python3 kb.py edit v_内容ID --notes "我的理解"
python3 kb.py jobs
```

多图加视频可用 `local-content/1` 清单，清单与附件放同一目录。附件不得越出目录；示例见 [功能与技术复核](docs/功能与技术复核.md)。

详情页「交给 AI」提供本机提示词、文字/媒体资料包和原视频下载。普通网页聊天能否读 ZIP、视频和大附件，取决于接收方自身能力。

## 收藏视频片段

视频详情左侧展开「收藏片段」，可取播放器当前时间作为开始，填写结束时间、标题和收藏理由。点击收藏项回放指定范围，复制分析提示词让 Agent 继续。收藏不重新剪辑或转码视频，单独保存并纳入备份。

```sh
python3 kb.py save-clip v_内容ID --start 12 --end 24 --label "转场设计" --note "这里的节奏如何处理？"
python3 kb.py clips v_内容ID
```

## 逐镜头分析

已接入 PySceneDetect 0.7.3，安装 `--analysis` 后，在视频的「交给 AI」中点击「准备逐镜头分析」，复制提示词给有文件读取和视觉能力的 Agent。也可使用：

```sh
python3 kb.py analyze-video v_内容ID --start 0 --end 120 --max-shots 120
```

在个人目录 `exports/shots/` 生成镜头目录、关键帧、逐镜头文件和已有 ASR/OCR 证据。默认单次最多分析 600 秒、120 个镜头；长片按范围继续。结果缓存复用，输出表明实际覆盖范围和截断情况。

目录借鉴 REA-Video 的分层阅读方式，当前是本库 `local-kb-shots/1` 格式，尚未实现官方 VIDEO.md 规范兼容。切点和截图已自动生成，语义观察、完整运动、音效与复刻建议由 Agent 按需分析。推测与观察分别记录；不能据视频唯一还原原提示词、原模型或制作来源。

## 接入 Codex 和其他 Agent

Codex 在仓库及上级目录发现 `.agents/skills`；在项目目录使用时可直接调用 `$local-knowledge-library`。仓库 Skill 与 CLI 是主要入口，不要求安装全局 Skill。官方说明：[Skills](https://developers.openai.com/codex/skills/)。

安装生成 `.mcp.local.json`，是支持 stdio MCP 的 Agent 可参考的本机配置，未自动修改全局设置。Codex 可配置：

```sh
codex mcp add knowledge-library --env LOCAL_KB_HOME=/个人资料绝对路径 -- /源码绝对路径/runtime/bin/python /源码绝对路径/app/mcp_server.py
```

Windows 的运行环境路径是 `runtime/Scripts/python.exe`。默认提供 search/read/locate/author/jobs/clips 六个工具。需要让 MCP 保存资料和修改笔记时，启动参数增加 `--allow-write`，开放 import_content/edit_notes/analyze_video/save_clip；修改必须携带 read 返回的 revision。官方说明：[MCP](https://developers.openai.com/codex/mcp/)。

网页内的「AI 学习」目前使用使用者自行启用并登录的官方 Codex CLI；其他 Agent 通过 Skill/CLI/MCP 使用本库，不表示网页已接入所有模型。缺额时保留草稿，不自动转收费 API。具体流程见 [AI 学习说明](AI学习使用说明.md)。

## 主动更新

网页右上角「版本与更新」可选择自动检查、空闲时自动安装或关闭。默认只检查，使用者开启自动安装后，联网运行期间约每 6 小时检查最新稳定 Release；也可手动检查。首次从旧版升级需要按 [主动更新说明](docs/主动更新.md) 安装一次。

```sh
python3 kb.py update check
python3 kb.py update configure --mode auto
python3 kb.py update apply
python3 kb.py update rollback
python3 kb.py skill
```

签名与哈希验证通过后，在独立版本目录准备运行环境与自检，再切换根入口指向的程序。正在导入、AI 处理、连接 MCP 或网页未保存文字时推迟切换。检测到自定义源码、fork 来源或资料格式迁移时改为手动处理；启动检查失败退回原程序。源码、个人资料和运行配置分开保存。

配套 Skill 与程序同一版本，通过 `python3 kb.py skill` 读取当前说明。Agent 全局副本可用 `update link-skill --directory /Agent技能目录/local-knowledge-library` 显式登记新目录，更新后同步未修改的副本；已有副本和自定义内容由 Agent 检查。

当前检查器随知识库服务运行，没有安装系统后台常驻任务；关闭服务或离线期间在下次运行联网后检查。

## 备份与更新

```sh
python3 kb.py backup /仓库外路径/knowledge-backup.zip
python3 kb.py restore /路径/knowledge-backup.zip --to /不存在的新资料目录
python3 kb.py --home /新资料目录 reindex
```

备份包含个人目录中的原件、记录、手写修订、历史与已保存 AI 笔记；带逐文件 SHA256。恢复先验证全部文件，再创建新目录并调整本机路径，拒绝覆盖已有库。运行配置、依赖、索引、分析缓存和未完成任务不打包；恢复后重新安装配置依赖。引用库外文件时会拒绝完整备份，需先归档附件。备份含个人内容，不要当源码提交。

程序使用签名稳定发布更新；自行开发的 Git/fork 仓库通过 Git 合并代码，个人资料目录保持独立。不同习惯先用标签、个人笔记和配置；改产品逻辑可 fork，通用修复可提交 PR。新增平台通过独立适配器接入。

## 当前支持与限制

yt-dlp 负责视频，gallery-dl 负责多平台图文，Trafilatura 负责正文；抖音加入临时访客修复和分享页备用。B站、抖音、TikTok、视频号的公开样本已有实测。上游支持列表与样本成功不保证任何链接都成功；失效、登录、地区及平台风控等限制仍会出现。

部分视频平台没有独立标题、摘要或公开作者主页，缺失字段明确表示，不用 AI 摘要冒充原摘要。小红书独立适配器需另装 XHS-Downloader。详细来源和许可见 [THIRD_PARTY](THIRD_PARTY.md)，项目取舍见 [GitHub 项目复核](docs/GitHub项目复核.md)。

macOS 已验证本机安装与运行，GitHub Actions 对 macOS/Linux/Windows 执行集成测试；CI 不替代各平台实际账号和视频链接验收。后续优先项为跨平台 OCR、选定资料分享和同步冲突处理，见 [复核与路线](docs/功能与技术复核.md)。
