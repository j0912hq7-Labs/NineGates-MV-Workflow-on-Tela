# 架构

九闸 NineGates 不是一个模型，也不是一个节点图。它是一份规则，加一个命令行入口，加三样约束，下面接着五个可以换的位置。这份文档按从上到下的顺序讲。

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/layers-zh-dark.svg"><img width="846" src="docs/readme/layers-zh-light.svg" alt="架构图：三家客户端经由 LMV.cmd 的 30 个命令，受批准账本、显卡锁、登记表约束，接到视频、定妆、文字编码、质检、后期五个位置"></picture></p>

## 目录

1. [四层](#1-四层)
2. [规则层：一份核心，十七本手册](#2-规则层一份核心十七本手册)
3. [入口层：`LMV.cmd` 的 30 个命令](#3-入口层lmvcmd-的-30-个命令)
4. [约束层：账本、锁、登记表](#4-约束层账本锁登记表)
5. [位置层：五个可以换的位置](#5-位置层五个可以换的位置)
6. [九道闸门](#6-九道闸门)
7. [一支片子怎么流过去](#7-一支片子怎么流过去)
8. [目录](#8-目录)
9. [自测](#9-自测)

## 1. 四层

| 层 | 是什么 | 在哪 |
| :--- | :--- | :--- |
| 规则 | 一份技能核心，三家客户端读到的正文逐字节相同 | `system/skills/live-action-mv/` |
| 入口 | 一个命令 `LMV.cmd`，30 个子命令 | `LMV.cmd`、`system/tools/` |
| 约束 | 批准账本、显卡锁、资产登记表 | `projects/<片名>/state.db`、`var/gpu.lock`、`system/config/registry.json` |
| 位置 | 视频、定妆、文字编码、质检、后期 | `system/tela`、`system/still`、`system/qc`、`system/media`、`assets/models` |

AI 客户端只做两件事：读规则，调 `LMV.cmd`。它不直接启动引擎，不直接写账本。能不能往下走，由约束层的程序判断，不由 AI 判断。

## 2. 规则层：一份核心，十七本手册

- **核心** [SKILL.md](system/skills/live-action-mv/SKILL.md)：23 条硬规则、流程、路由表、出错后的重试规则。上限 12,288 字节、500 行，严格 LF。
- **三个入口**：`sync-skills` 把核心逐字节同步到 `.claude/skills/lmv-tela/` 和 `.agents/skills/lmv-tela/`。入口里放的是整份正文，不是几行指路的话，这样上下文被压缩以后硬规则不会丢。手改入口副本会被 `lint` 查出来。
- **手册** [manuals/01–17](system/skills/live-action-mv/manuals)：每本不超过 24,000 字节，按路由表只读当前这一步要用的。

| 手册 | 管什么 |
| :--- | :--- |
| 01 歌曲时间线 | 母带检查、分轨、段落、24 fps 时钟 |
| 02 导演 | 创意、动态分镜、参考片只学手法 |
| 03 灯光和机位 | 灯位、镜头、运镜 |
| 04 舞台和造型 | 舞台图、造型单 |
| 05 表演 | 动作、口型、一镜一主动作 |
| 06 定妆和身份 | 四趟定妆、身份分数三档、八处放大 |
| 07 Tela 和 H3 | 视频档位、命令模板、参数兼容 |
| 08 剪辑 | 粗剪、转场、卡点 |
| 09 图形动效 | 歌词动效、标题、OpenFilm、After Effects 签名检查 |
| 10 Blender 舞台 | 白模预演、3D 渲染 |
| 11 特效合成 | 抠像、跟踪、图层合成 |
| 12 精修和交付 | 调色、编码、交付自检 |
| 13 大场面 | 全身、远景、超采 |
| 14 看片闸门 | 哪些是硬拦，哪些只写建议 |
| 15 返修 | 故障码、三次失败规则 |
| 16 提示词 | 提示词写法和互斥 |
| 17 维护 | 升级、登记、搬移、清理 |

- **结构化数据** [data/](system/skills/live-action-mv/data)：程序直接读，不靠 AI 记。

| 文件 | 内容 |
| :--- | :--- |
| `recipes.json` | 视频档位和定妆四趟的配方 |
| `compat.json` | 9 条硬互斥、5 条会静默失效的参数组合、帧数和尺寸规则 |
| `atoms.jsonl` | 90 条提示词和拍法的原子规则 |
| `failures.jsonl` | 50 条失败记录：现象、原因、拦法 |
| `golden.jsonl` | 21 条入选定妆的配方记录 |
| `licenses.json` | 许可分级和各资产的许可记录 |

- **模板** [templates/](system/skills/live-action-mv/templates)：分镜、造型、舞台、灯光、剪辑、跟踪、音效、批准、交接的 JSON 模板和 Schema。
- **上游文档指纹** [upstream/MANIFEST.json](system/skills/live-action-mv/upstream/MANIFEST.json)：Tela 0.5.25 和 MiniMax-H3 官方文档只记网址、字节数和 SHA-256，原文不转载。

## 3. 入口层：`LMV.cmd` 的 30 个命令

`LMV.cmd` 做三件事：把临时目录和缓存都指到工作区的 `var\cache`，固定用工作区里的 Python，然后把参数交给 `system\tools\lmv.py`。

| 阶段 | 命令 | 做什么 |
| :--- | :--- | :--- |
| 开工 | `status` | 这支片子做到哪一步、有哪些有效批准、作业状态 |
| | `check` | 核对登记表里的权重、引擎和系统资源 |
| | `profiles` | 列出视频档位和双采组合 |
| 歌 | `song` | 按 24 fps、48 kHz 的时钟切出干声和混音 |
| | `beats` | 母带检查、工作母带转换、七轨和八频段分析 |
| | `align` | 波形互相关、双唇音检查点、卡点报告 |
| 方案 | `shots` | 校验分镜、造型单、舞台图、灯光表 |
| | `lint` | 送显卡之前查提示词、Schema、参数兼容，列出 3 条旧教训 |
| 出图 | `still` | 跑定妆生图 |
| | `review` | 离线看图看片，只留测量值 |
| | `select` | 核验八处放大记录，登记你选定的定妆 |
| | `compare` | 校验同条件的 A/B 对照记录 |
| 视频 | `video` | 跑 Tela 加 H3 的对口型视频 |
| | `gates` | 客观画面质量闸门和检查板 |
| 剪辑 | `cuts` | 逐帧核对剪辑方案 |
| | `post` | 线性光 float32 的剪辑和精修 |
| | `subs` | 多语言字幕生成和校验 |
| 图形和 3D | `mg` | 歌词动效和标题，透明图层质检 |
| | `previz` | Blender 白模预演 |
| | `render3d` | Blender 3D 渲染 |
| | `matte` | 人物抠像和 alpha 校验 |
| | `track` | 点跟踪、脸部包络、平面跟踪 |
| 交付 | `deliver` | 交付编码和 10 项只读自检 |
| 批准 | `approve` | 记下你的原话、范围和文件哈希 |
| | `revoke` | 撤销一条批准，连带作废后面靠它放行的步骤 |
| | `handoff` | 追加一条交接记录 |
| 维护 | `doctor` | 工作区体检和合规审计 |
| | `clean` | 只出清理计划，不直接删 |
| | `learn` | 往失败库里加一条 |
| | `sync-skills` | 把核心同步到三家客户端入口 |

退出码是 0，只说明程序跑通，不说明画面过关。

## 4. 约束层：账本、锁、登记表

**批准账本。** 每支片子一个 SQLite 文件 `projects/<片名>/state.db`，只追加。一条批准有三样东西：你的原话、范围、文件的 SHA-256。

- 原话里只有“收到”“知道了”“ok”这类空话，`approve` 拒收。
- 文件的哈希变了，这条批准自动失效。
- `revoke` 撤销一条批准时，后面靠它放行的步骤一起作废。
- 方案、出图、出视频是三种授权，互不代替。
- 技术试拍必须写 `--trial`，试拍的产物永远进不了成片。

**显卡锁。** `var\gpu.lock`。用显卡的活都走 `LMV.cmd`，一次只跑一个。锁被占就排队。没人拿锁、显存却已经用了 2 GB 以上，程序会告诉你是哪个进程，等你决定。它不杀别人的进程。九道闸门停下来等你的时候，锁是放开的。

**登记表。** [registry.json](system/config/registry.json) 里每个模型、引擎、母图都有路径、字节数、SHA-256、来源、许可、能否对外（可、不可、待核）、角色（生产、候选、隔离）。

- 没登记的权重，`doctor` 报错。
- 要给别人看的项目是 `release`，收不收钱都算。它的来源链里有一环“不可”或“待核”，就不送显卡。只许“研究或评估”的，没有书面许可就算“不可”。
- 候选模型放在 `var\bench\`，只能在 `internal` 项目里带 `--trial` 试拍。你看过、点头，才改成生产。
- [models.lock.json](system/config/models.lock.json) 把生产模型的路径、字节数和哈希锁住。

**站点策略。** [site.json](system/config/site.json) 列出这台机器上不许写的盘和目录。公开版默认是空的。工作区以外，工具本来就不写。

## 5. 位置层：五个可以换的位置

| 位置 | 引擎 | 现在接的模型 |
| :--- | :--- | :--- |
| 视频 | [Tela](https://github.com/sfumato-ai/tela) 0.5.25 | MiniMax-H3 主模型、结构控制、视频和音频 VAE、五颗加速 LoRA、潜空间放大 |
| 定妆 | [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) `da36a8e` | Qwen-Image 2.1 主模型、结构控制、质感修正 VAE |
| 文字编码 | 两个引擎共用 | Qwen3-VL 8B，加一份让它驱动 H3 的 Plato 密钥 |
| 质检 | ONNX Runtime、MediaPipe、OpenCV | AuraFace、buffalo_l、人脸关键点 |
| 后期 | FFmpeg 9.0.2、Blender、OpenFilm | 不用生成模型 |

两边都不启动 ComfyUI。视频出来以后，不让别的生成模型重画人。每个位置换模型的办法见 [MODELS.md](MODELS.md)。

## 6. 九道闸门

| 闸门 | 你看什么 | 谁能定 | 相关命令 |
| :---: | :--- | :--- | :--- |
| ① | 歌的段落 | 你，或者交代一句由它代办 | `song` `beats` |
| ② | 创意 | 你，或者代办 | `shots` |
| ③ | 动态分镜，静图或白模铺满全曲 | 你，或者代办 | `shots` `previz` |
| ④ | 分镜、灯光、造型单、舞台图 | 你，或者代办，四项分开算 | `shots` `lint` |
| ⑤ | 定妆 | 只能是你 | `still` `review` `select` |
| ⑥ | 视频 | 只能是你 | `video` `review` `gates` |
| ⑦ | 粗剪 | 你，或者代办 | `cuts` `post` |
| ⑧ | 图形、3D、特效 | 你，或者代办 | `mg` `render3d` `matte` `track` |
| ⑨ | 验收 | 只能是你 | `deliver` |

代办的意思是你说一句“这一步你自己定”。它做完接着往下走，但要在交接记录里写明选了什么、依据是什么。代办不等于出图或出视频的授权。

先小后大：一张过关的定妆，一条 4.5 秒的口型镜头，30 秒样片，然后才是整支。前一步没过，不做下一步。

## 7. 一支片子怎么流过去

```text
歌（只读）
 └─ song / beats ──→ 干声 drive.wav、混音 mix.wav、段落、节拍          ①
      └─ shots ──→ 创意、动态分镜、分镜、灯光、造型单、舞台图            ②③④
           └─ still ──→ 四趟定妆：结构 → 服装 → 身份 → 局部
                └─ review / select ──→ 身份三档 + 八处放大 → 你选定      ⑤
                     └─ video ──→ Tela + H3，干声驱动嘴
                          └─ review / gates ──→ 逐帧检查 → 你看片        ⑥
                               └─ cuts / post ──→ 粗剪                   ⑦
                                    └─ mg / render3d / matte / track     ⑧
                                         └─ deliver ──→ 母版 + 自检      ⑨
```

三条贯穿全程的规矩：

- **歌是唯一的时钟。** 24 fps，48 kHz，每帧 2,000 个采样。干声驱动嘴，混音最后只铺一次，母带一个采样都不改。
- **长相只认一张母图。** 每次出新定妆都回到母图，分数永远对母图算。姿势、衣服、发型、脸只要动过，旧的检查全部作废。
- **全片只走一遍成像链。** 图形层只出透明的字和图形，每一层写明 alpha 类型和色彩域。

出了错按 [手册 15](system/skills/live-action-mv/manuals/15-repair.md) 办：先定故障码。第一次失败可以只换种子重跑一次，第二次必须改输入，第三次停手，把三次的现象和原因报给你。

## 8. 目录

```text
LMV.cmd  install.cmd          入口和安装
install/                      安装器、安装清单、安装器自测
patches/                      定妆结构控制的补丁和构建说明
docs/readme/                  这些页面用的图
system/
  tools/                      26 个 Python 工具
  config/                     登记表、配方、模型锁、站点策略
  skills/live-action-mv/      核心、手册、数据、模板、自测
.claude/  .agents/  .codex/   三家客户端的入口
```

下面这些由安装器或你自己生成，不进仓库：

```text
system/python312  system/qc  system/media  system/tela  system/still
assets/           模型权重和你的角色母图
projects/         每支片子一个目录
var/              作业、候选区、缓存、显卡锁
archive/          实测记录和旧版本
```

## 9. 自测

```powershell
.\LMV.cmd doctor
```

```powershell
system\python312\python.exe -I -B -X utf8 system\skills\live-action-mv\evals\run_evals.py --deterministic-only --sandbox
```

```powershell
system\python312\python.exe -I -B -X utf8 install\selfcheck.py
```

- 工作区没装齐的时候，先看 `.\LMV.cmd status`：它只说缺什么、该跑哪条命令。`doctor` 在还没装模型的工作区里会逐个报“登记资产缺失”，这是对的。角色 LoRA、正脸以外的七张母图、带结构控制的出图引擎是可选项，没有不算错。
- 14 组确定性自测里，9 组在刚克隆的仓库上通过。另外 5 组会跳过：3 组要等质检模型装好，1 组要等角色母图登记，1 组要用作者本机录下的作业回放，公开版不带。
- 要靠多家 AI 客户端作答的情景测试，在公开版上没有重跑。
- 安装器自测一共 132 项：Windows PowerShell 5.1 和 PowerShell 7 各跑两遍，一遍在普通路径，一遍在带空格和中文的路径，每遍 33 项。用本地假包，不联网，不用显卡。它查不了真实的下载。

---

<sub>独立开发的工作流，与 Tela（sfumato-ai）、MiniMax、Qwen、Pika 没有隶属或合作关系。 <a href="NOTICE.md">版权与许可</a></sub>
