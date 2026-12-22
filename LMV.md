# LMV · 工作区导航（技能 7.1）

对外的名字是九闸 NineGates，工作区里的短名仍是 LMV：命令叫 `LMV.cmd`，技能叫 `lmv-tela`。先读 [工作区入口规则](AGENTS.md) 与 [技能核心](system/skills/live-action-mv/SKILL.md)；安装见 [INSTALL.md](INSTALL.md)，架构见 [ARCHITECTURE.md](ARCHITECTURE.md)，能接的模型见 [MODELS.md](MODELS.md)。

本工作区唯一生效的技能是 `lmv-tela`（`7.1.0`），Codex、Claude Code、Antigravity 三家客户端共用同一份核心正文。新视频只用原生 Tela 0.5.25 加已登记的 H3，生图用独立的 `sd-cli` 加 Qwen-Image-2.1，按四趟流程定妆。ComfyUI 不参与。

## 开工前

刚克隆下来的工作区先照 [INSTALL.md](INSTALL.md) 装好。没装齐的时候，`status` 和 `check` 不往下走，只列出缺什么、该跑哪条命令。

```powershell
.\LMV.cmd status
.\LMV.cmd profiles
.\LMV.cmd cuts
.\LMV.cmd check --all --sha
```

开工第一步先报当前阶段、待用户拍板项和本次授权类型（方案、出图、出视频三者分开授权）。用显卡的任务一律经由 [LMV.cmd](LMV.cmd) 并遵守 `var\gpu.lock`，系统盘剩余空间低于 4 GiB 时停机报告。

## 技能的结构

统一技能位于 [system/skills/live-action-mv](system/skills/live-action-mv)：

- **核心与入口**：[SKILL.md](system/skills/live-action-mv/SKILL.md)（严格 LF，≤12,288 字节、≤500 行），由 [sync_skills.py](system/tools/sync_skills.py) 逐字节同步到 [.agents/skills/lmv-tela/SKILL.md](.agents/skills/lmv-tela/SKILL.md) 与 [.claude/skills/lmv-tela/SKILL.md](.claude/skills/lmv-tela/SKILL.md)，说明见 [entry/README.md](system/skills/live-action-mv/entry/README.md)。
- **分阶段手册 `manuals/01..17`**：按 `SKILL.md` 第三节的路由表按需读取，每本不超过 24,000 字节。
- **结构化数据**：`system/skills/live-action-mv/data/` 保存 `recipes.json`、`compat.json`、`atoms.jsonl`、`failures.jsonl`、`golden.jsonl` 与 `licenses.json`。
- **数据模板与 Schema**：[templates](system/skills/live-action-mv/templates) 保存分镜、造型、舞台、灯光、剪辑、跟踪、音效、批准记录的模板和对应 JSON Schema，以及审片表与参考模式提示词模板。
- **上游文档指纹**：[upstream/MANIFEST.json](system/skills/live-action-mv/upstream/MANIFEST.json) 只记 Tela 0.5.25 与 MiniMax-H3 官方文档的网址、字节数和 SHA-256，不带原文。

## `LMV.cmd` 子命令

一共 30 个，每个的用途见 [ARCHITECTURE.md](ARCHITECTURE.md)。

- **生产**：`status`、`check`、`profiles`、`song`、`beats`、`align`、`still`、`video`、`review`、`select`、`compare`、`cuts`、`handoff`
- **闸门、后期与维护**：`approve`、`revoke`、`lint`、`shots`、`subs`、`mg`、`previz`、`render3d`、`matte`、`track`、`post`、`deliver`、`gates`、`clean`、`learn`、`doctor`、`sync-skills`

## 工作区目录

- **[system](system)**：[工具程序](system/tools)、[资产登记表](system/config/registry.json)、[配方配置](system/config/recipes.json)、[模型锁](system/config/models.lock.json)、[站点策略](system/config/site.json) 和统一技能。安装脚本把 Python 3.12、离线质检库、FFmpeg、Tela 与 `sd-cli` 装到 `system\python312`、`system\qc`、`system\media`、`system\tela`、`system\still`，这些目录不进仓库。
- **assets**：登记过的模型权重和你自己的角色母图，按登记路径和 SHA-256 只读引用。不进仓库。
- **projects**：每支片子一个目录，放分镜、造型、提示词、项目级 `state.db` 和跨客户端 `handoff` 记录。不进仓库。
- **var**：渲染作业（`var\jobs`）、候选评测区（`var\bench`）、临时缓存（`var\cache`）与显卡锁（`var\gpu.lock`）。技术试拍必须显式传 `--trial`，试拍产物不进成片。不进仓库。
- **archive**：实测记录、审计记录和旧版本快照。不进仓库。

退出码为 0 只代表程序跑通，不代表定妆或镜头通过验收。
