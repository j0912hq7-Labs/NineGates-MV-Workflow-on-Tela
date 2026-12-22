# LMV 技能 7.1 · 三家客户端入口说明

三家客户端（Codex、Claude Code、Antigravity）共用同一份技能核心，不分别维护副本：

- **唯一权威源头**：`system/skills/live-action-mv/SKILL.md`
- **同步生成的入口**：
  - `.agents/skills/lmv-tela/SKILL.md`（Codex 与 Antigravity 工作区技能入口）
  - `.claude/skills/lmv-tela/SKILL.md`（Claude Code 工作区技能入口）

三家读到的正文逐字节相同，但各家客户端的技能功能深浅不一，这里不承诺三家表现一样。

## 同步与校验机制

1. 入口内写入**整份核心正文**（而非几行指路短文），防止上下文压缩后丢失硬规则。
2. `system/tools/sync_skills.py`（对应 `.\LMV.cmd sync-skills`）读取源头 `SKILL.md`，统一为无 BOM 的 UTF-8 与严格 LF（`\n`）换行，先把头部的 16 位指纹槽位归一为 `<16 位>` 计算确定性 SHA-256，再把前 16 位十六进制写入 HTML 注释行，并校验 `bytes <= 12288`、`lines <= 500`、无 `\r`，最后把**逐字节完全一致**的内容写回上述三处文件。
3. 要修改规则时只改 `system/skills/live-action-mv/SKILL.md`，随后在工作区根目录运行：

```powershell
.\LMV.cmd sync-skills
```

仅校验不改写时加 `--check`。手改 `.agents` 或 `.claude` 下的副本会被 `verify_sync` / `lint` 检出。
