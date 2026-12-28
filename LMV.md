# LMV · 工作区导航（技能 9.0）

对外的名字是九闸 NineGates，工作区里的短名仍是 LMV：命令叫 `LMV.cmd`，技能叫 `lmv-tela`。先读 [工作区入口规则](AGENTS.md) 与 [技能核心](system/skills/live-action-mv/SKILL.md)；安装见 [INSTALL.md](INSTALL.md)，架构见 [ARCHITECTURE.md](ARCHITECTURE.md)，能接的模型见 [MODELS.md](MODELS.md)。

本工作区唯一生效的技能是 `lmv-tela`（`9.0.0`），Codex、Claude Code、Antigravity 三家客户端共用同一份核心正文。新视频只用原生 Tela 0.5.25 加已登记的 H3，生图用独立的 `sd-cli` 加 Qwen-Image-2.1。ComfyUI 不参与。

## 开工

```powershell
.\LMV.cmd next
```

`next` 说做到哪一步、等用户什么、下一条命令是什么。工作区还没装齐的时候，它另外列出缺什么、该跑哪条命令，照 [INSTALL.md](INSTALL.md) 补上。有两部以上片子在做，每条命令都加 `--project 片子名`。

每一步都一样：程序做卡（`show`），AI 把卡原样放在消息最后发给用户，等他回话，再跑 `next`。他回的是卡上的编号或选项原文，程序自己记。别的话，由对话里的 AI 读懂以后用 `book` 指给程序看是哪一句、是什么意思；程序到对话记录里核实这句是他自己打的，记下来，给出一句“我记成：……”，原样转给他，他说不对就作废。没有用户亲口说的话，程序拿不到显卡，也进不了下一步。

刚克隆下来，三条规矩都是关着的：

| 规矩 | 认了以后 | 没认的时候 |
| :--- | :--- | :--- |
| 读话（`show rules read`） | AI 可以用 `book` 报他说的句子。还要这一端的模型过了读话测试（`readtest`） | 只收卡上的编号和选项原文 |
| 代办（`show rules hand`） | 定妆、视频和显卡预算可以写进代办卡 | 这三样每次都等他自己点头 |
| 不先测（`show rules untested`） | 改过工具不用先跑全套测试，没考过的模型也能读话，卡上写明没测 | 先 `evals` 全过，才能 `show tools`；先过 `readtest`，才能 `book` |

三条都由用户在规矩卡上自己打编号才开，记在这台机器的账上（`var\house\state.db`），不跟着仓库走。

## 技能

在 [system/skills/live-action-mv](system/skills/live-action-mv)：

- **[SKILL.md](system/skills/live-action-mv/SKILL.md)**：硬规则和路由（严格 LF，≤12,288 字节、≤500 行），由 [sync_skills.py](system/tools/sync_skills.py) 逐字节同步到 [.agents](.agents/skills/lmv-tela/SKILL.md) 和 [.claude](.claude/skills/lmv-tela/SKILL.md)，说明见 [entry/README.md](system/skills/live-action-mv/entry/README.md)。
- **[stages](system/skills/live-action-mv/stages) 1 到 9**：每个关口一页，只讲怎么做到能给用户看卡。
- **[manuals](system/skills/live-action-mv/manuals) 01 到 17**：实测数据和参数，要查数字才翻，每本不超过 24,000 字节。
- **[data](system/skills/live-action-mv/data)**：配方、兼容表、经验原子、故障库、样例、许可。
- **[templates](system/skills/live-action-mv/templates)**：分镜单、造型单、舞台单、灯光表、参考图包、时间线的样子和 Schema。
- **[evals](system/skills/live-action-mv/evals)**：全套测试。`redteam*.py` 专门攻击流程，`walk.py` 和 `walk_long.py` 让一个乱说话、会反悔的假用户把整部片子走到交付。都不用显卡，不用模型。
- **[upstream/MANIFEST.json](system/skills/live-action-mv/upstream/MANIFEST.json)**：只记 Tela 0.5.25 与 MiniMax-H3 官方文档的网址、字节数和 SHA-256，不带原文。

## `LMV.cmd` 子命令

一共 37 个，每个的用途见 [ARCHITECTURE.md](ARCHITECTURE.md)。

- **流程**：`next`、`book`、`show`、`decide`（代办的那几步由 AI 定）、`halt`、`still`、`video`、`audit`
- **试拍**：`trial still`、`trial video`（要先 `show trial`；没有歌、没有单子也能试；产物不进成片）
- **歌和单子**：`beats`、`piece`（片子只用歌的一段）、`align`、`song`、`shots`、`lint`
- **剪辑和后期**：`cuts`、`post`、`mg`、`previz`、`render3d`、`matte`、`track`、`subs`、`deliver`
- **检查**：`review`、`gates`、`compare`、`check`、`doctor`、`profiles`、`status --all`
- **维护**：`evals`（全套测试）、`readtest`（读话测试）、`learn`、`clean`、`handoff`、`sync-skills`

## 工作区目录

- **[system](system)**：[工具程序](system/tools)、[资产登记表](system/config/registry.json)、[角色怎么说](system/config/character.json)、[配方配置](system/config/recipes.json)、[模型锁](system/config/models.lock.json)、[站点策略](system/config/site.json) 和统一技能。工具锁 `tools-lock.json` 不在仓库里：装齐以后跑 `evals`，用户在工具卡上点了头才写。安装脚本把 Python 3.12、离线质检库、FFmpeg、Tela 与 `sd-cli` 装到 `system\python312`、`system\qc`、`system\media`、`system\tela`、`system\still`，这些目录不进仓库。
- **assets**：登记过的模型权重和你自己的角色母图，按登记路径和 SHA-256 只读引用。不进仓库。
- **projects**：每支片子一个目录，有自己的账本 `state.db`、给人看的 `STATE.md`、卡 `cards`、交接 `handoff`。不进仓库。
- **var**：渲染作业（`var\jobs`）、候选评测区（`var\bench`）、临时缓存（`var\cache`）、全机的账（`var\house\state.db`，不手改不删）与显卡锁（`var\gpu.lock`）。不进仓库。
- **archive**：实测记录、审计记录和旧版本快照。不进仓库。

退出码为 0 只代表程序跑通，不代表定妆或镜头通过验收。
