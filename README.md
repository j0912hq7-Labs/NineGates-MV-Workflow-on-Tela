<p align="center"><a href="https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/"><picture><source type="image/avif" media="(prefers-color-scheme: dark) and (prefers-reduced-motion: no-preference)" srcset="docs/readme/gates-dark.avif"><source media="(prefers-color-scheme: dark)" srcset="docs/readme/gates-still.webp"><source type="image/avif" media="(prefers-reduced-motion: no-preference)" srcset="docs/readme/gates-light.avif"><img width="100%" src="docs/readme/gates.webp" alt="九道烧红的金属门从水面依次升起，冷却成镜面，最后一道门后亮起一块竖屏"></picture></a></p>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/brow-dark.svg"><img height="22" src="docs/readme/brow-light.svg" alt="九闸 NineGates"></picture><br><a href="https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/title-zh-dark.svg"><img width="846" src="docs/readme/title-zh-light.svg" alt="九道闸门，一支真人 MV"></picture></a></h3>

<p align="center">跑在 Tela 上的真人 MV 工作流。从听歌到交付，九道闸门都等你点头。视频接 MiniMax-H3，定妆接 Qwen-Image 2.1，全程在你自己的显卡上跑。</p>

<p align="center"><a href="https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-site-zh-dark.svg"><img height="40" src="docs/readme/go-site-zh-light.svg" alt="打开官网"></picture></a>&nbsp;&nbsp;<a href="#install"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-install-zh-dark.svg"><img height="40" src="docs/readme/go-install-zh-light.svg" alt="一键安装"></picture></a></p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/lang-zh-on-dark.svg"><img height="30" src="docs/readme/lang-zh-on-light.svg" alt="中文"></picture>&nbsp;<a href="README.en.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/lang-en-off-dark.svg"><img height="30" src="docs/readme/lang-en-off-light.svg" alt="English"></picture></a>&nbsp;<a href="README.ko.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/lang-ko-off-dark.svg"><img height="30" src="docs/readme/lang-ko-off-light.svg" alt="한국어"></picture></a></p>

<p align="center"><a href="ARCHITECTURE.md">架构</a> &nbsp;·&nbsp; <a href="MODELS.md">能接的模型</a> &nbsp;·&nbsp; <a href="system/skills/live-action-mv/SKILL.md">看规则原文</a></p>

<p align="center"><sub>这九道门是为页面做的三维动画，不是工作流拍出来的画面。下面的数字都是实测。</sub></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/speed-zh-dark.svg"><img width="846" src="docs/readme/speed-zh-light.svg" alt="一个镜头，202 秒出母版"></picture></h3>

<p align="center">一个 4.46 秒、107 帧、1920×1088 的对口型镜头，在一张 RTX 5080 16 GB 上，母版档用 202.0 秒，显存峰值 8.33 GiB。预演档 103.7 秒，日产档 119.2 秒。超采档先出 2304×1344 再缩到 1920×1080，用 371.8 秒，显存峰值 11.36 GiB。定妆静图，21 张入选图的中位数是 141 秒一张。</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/tiers-zh-dark.svg"><img width="846" src="docs/readme/tiers-zh-light.svg" alt="四个视频档位出一个 4.46 秒镜头的用时：预演 103.7 秒，日产 119.2 秒，母版 202.0 秒，超采 371.8 秒"></picture></p>

<p align="center">整支片子跑过一次：6 小时 30 分钟，从方案到两版成片。41 张定妆，75 个镜头，8 条抠像，30 秒和 45 秒两版 ProRes 4444 竖屏母版，批准账本里记了 56 条。</p>

> [!IMPORTANT]
> **这些数字说的是时间和数量，不是好不好看**\
> 那次整支试跑没有人守着，定妆、视频、验收三道闸门靠的是一句整体授权，我自己还没看过成片。所以这里只报用时和件数，不报观感。

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/gates-zh-dark.svg"><img width="846" src="docs/readme/gates-zh-light.svg" alt="每过一道闸门，都等你点头"></picture></h3>

<p align="center">九道闸门依次是段落、创意、动态分镜、分镜灯光、定妆、视频、粗剪、图形特效、验收。定妆、视频、验收必须你亲自看。其余六道可以交代一句，由它代办，选了什么、依据是什么，都写进交接记录。</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/flow-zh-dark.svg"><img width="846" src="docs/readme/flow-zh-light.svg" alt="九道闸门：段落、创意、动态分镜、分镜灯光、定妆、视频、粗剪、图形特效、验收。定妆、视频、验收必须你亲自看，其余可以交代一句由它代办"></picture></p>

<p align="center">批准只认你在对话里亲口说的话。每一条都记下原话、范围和文件的 SHA-256。文件一改，批准作废；你反悔，靠它放行的后面几步一起作废。</p>

<p align="center">好不好看由你定，客观的错由程序拦。换脸、多肢、多指、断指、腿鞋融合、脚脱出鞋、穿模，见到就不放行，也不拿给你挑。每张候选图放大看八处：双眼、嘴、两耳、两手、腰和接缝、膝、脚和鞋、脚与地面。没有记录，就等于没检查。</p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/solved-zh-dark.svg"><img width="846" src="docs/readme/solved-zh-light.svg" alt="它解决了什么"></picture></h3>

| 以前常出的事 | 现在怎么做 |
| :--- | :--- |
| AI 自己说一句“已批准”，就接着往下做 | 批准只认你的原话，逐字入账，带范围和文件哈希。“收到”“知道了”不算 |
| 图改着改着，脸就不像了 | 长相只认一张母图，分数永远对母图算。定妆分结构、服装、身份、局部四趟，每趟只改一件事 |
| 嘴和歌对不上 | 歌是唯一的时钟：24 fps，48 kHz，每帧 2,000 个采样。干声驱动嘴，混音最后只铺一次，母带一个采样都不改 |
| 两个任务抢同一张显卡 | 用显卡的活都走 `LMV.cmd`，守同一把锁。锁被占就排队，别人的进程不杀 |
| 模型从哪来、能不能给别人看，说不清 | 每个模型登记来源、字节数、SHA-256 和许可。来源链里有一环“不可”或“待核”，对外的片子就不送显卡 |
| 换一个 AI 客户端，就要从头讲一遍 | Claude Code、Codex、Antigravity 读同一份规则。交接记录只追加，不覆盖 |
| 退出码是 0，就被当成“做好了” | 跑通、机器没拦、AI 看过、你批准，是四件事，汇报里分开写 |

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/fixed-zh-dark.svg"><img width="846" src="docs/readme/fixed-zh-light.svg" alt="50 次失败，都写成了规则和拦截"></picture></h3>

<p align="center">失败库里有 50 条记录，48 条的原因已经证实。每条都写着现象、原因和现在的拦法。动手之前，<code>lint</code> 会先把相关的 3 条旧教训列出来。</p>

<div align="center">

| 出图和工具 | 身份、姿态、手、配饰 | 动作和画面 | 剪辑和思路 | 流程 | 口型、音频、测量 |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 15 | 11 | 8 | 7 | 5 | 4 |

</div>

| 编号 | 出过什么事 | 现在怎么拦 |
| :---: | :--- | :--- |
| F9 | 三条口型片带的都是歌头那段音频，没人听就进了片子 | 生成后先用波形互相关核对唱段位置，再由人耳听过是哪一句 |
| F10 | 用起音包络对齐，把 22.9 秒的偏移测成了 0.18 秒 | 音轨定位一律用原始波形互相关，跳过片头静音 |
| F13 | 一张接一张地改图，相似度 0.88 → 0.86 → 0.78 | 每次出新定妆都回到母图，不拿成品定妆再改 |
| F27 | 用户的原话被改写成总结，“收到”被当成批准 | 批准表只逐字记原话，空话一律拒收 |
| F36 | 母图、姿势照、服装照一起喂，腿和靴子融在一起 | 拆成四趟，每趟只改一件事，各自过闸 |
| F38 | 身份分数 0.856 过了线，后脚却脱出了鞋 | 身份分数和八处放大检查分开判，两边都过才给你挑 |
| F42 | 透明图形层用 2 个进程渲 288 帧，漏了 44 帧 | 透明层一律单进程渲染，渲完逐帧校验 |
| F45 | 预乘图层当直通图层叠，边缘发黑 | 每一层必须写明 alpha 类型和色彩域 |
| F46 | VAE 按 512 像素分块解码，一条紫色竖缝穿过脸 | 默认整张一次解码 |
| F50 | 把 0.72 当成身份死线，会拦下 14 张已认可旧图里的 13 张 | 改成过线、复核、拦下三档。机器只拦明显不像的，不替你放行 |

<p align="center"><a href="system/skills/live-action-mv/data/failures.jsonl"><b>50 条全文</b></a> &nbsp;·&nbsp; <a href="system/skills/live-action-mv/manuals/15-repair.md">故障码和重试规则</a></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/arch-zh-dark.svg"><img width="846" src="docs/readme/arch-zh-light.svg" alt="一个入口，30 个命令"></picture></h3>

<p align="center">三家 AI 客户端读同一份规则，都通过 <code>LMV.cmd</code> 干活。它后面是三样东西：批准账本、显卡锁、资产登记表。再往下是五个位置，每个位置上的模型和工具都能换。</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/layers-zh-dark.svg"><img width="846" src="docs/readme/layers-zh-light.svg" alt="架构图：Claude Code、Codex、Antigravity 三家客户端经由 LMV.cmd 的 30 个命令，受批准账本、显卡锁、登记表约束，接到视频、定妆、文字编码、质检、后期五个位置"></picture></p>

<p align="center"><a href="ARCHITECTURE.md"><b>架构全文</b></a></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/models-zh-dark.svg"><img width="846" src="docs/readme/models-zh-light.svg" alt="能接哪些模型"></picture></h3>

| 位置 | 现在接的 | 许可，按登记表 |
| :--- | :--- | :--- |
| 视频 | Tela 0.5.25 加 MiniMax-H3：主模型、结构控制、视频和音频 VAE | Tela 是 BUSL-1.1；模型是 MiniMax H3 Community License，待核 |
| 加速和放大 | 4、6、8 步加速 LoRA 共五颗，潜空间放大一颗 | 两颗的上游标 Apache-2.0，配 H3 用时仍受 H3 许可约束；其余待核 |
| 定妆 | stable-diffusion.cpp 加 Qwen-Image 2.1：主模型（第三方量化版）、结构控制、质感修正 VAE | 引擎是 MIT；模型是 Qwen Research License，只许研究和评估 |
| 文字编码 | Qwen3-VL 8B，出图和视频共用一份；Plato 密钥把它接到 H3 | 待核 |
| 质检 | AuraFace、buffalo_l、MediaPipe | Apache-2.0；非商用研究；待核 |
| 后期 | FFmpeg 9.0.2（安装器带）；Blender、OpenFilm（可选，另装） | 各自的许可 |

<p align="center">换一个模型分三步。先在登记表里写清来源、字节数、SHA-256、许可和用途。再用 <code>--trial</code> 试拍，试拍的东西不进成片。你看过、点了头，它才转成生产。</p>

> [!IMPORTANT]
> **模型不在这个仓库里，许可要你自己读**\
> 安装器从公开仓库下载，按许可一组一组问你。其中几项是第三方的转存或量化版，定妆主模型就是。登记表里记着：MiniMax-H3 的社区许可不含欧盟、英国、韩国、美国，本地运行也算，另有营收条件，公开发布要标明是 AI 生成；Qwen-Image 2.1 只许研究和评估。按现在的登记，只用默认模型的片子过不了给别人看的那道闸门；只给自己看的片子同样受这些许可约束。你所在的地区和用途能不能用，请读许可原文。
>
> 这个仓库本身还没有选定开源许可，根目录现在没有 `LICENSE` 文件，见 [NOTICE.md](NOTICE.md)。

<p align="center"><a href="MODELS.md"><b>每个模型的仓库、大小和许可</b></a></p>

<br>

<a id="install"></a>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/install-zh-dark.svg"><img width="846" src="docs/readme/install-zh-light.svg" alt="装好它，三步"></picture></h3>

1. **把仓库放到本地**\
   下载 ZIP 解压，或者 `git clone`。要 64 位 Windows 10 或 11 和一张 NVIDIA 显卡。磁盘留出 75 GiB 以上，另外给作业留些空间。
2. **双击 `install.cmd`**\
   它先列出要取的每个文件、大小和来源，你答应了才动手。Python 3.12、质检库、FFmpeg、Tela 0.5.25 和出图引擎，下载 1.80 GiB，都装在这个文件夹里，不动系统。装完它接着问要不要装模型：20 个，62.00 GiB，按许可一组一组确认，没确认的那组不下载。每个文件核对哈希，不符就删掉并停下。
3. **登记你的角色，然后开工**\
   准备八张你自己的角色母图，文件名是固定的，见 [INSTALL.md](INSTALL.md#5-登记角色)。然后登记：

   ```powershell
   .\install.cmd -Character <目录> -CharacterSource "<来源>" -CharacterLicense "<许可>" -ConfirmRights
   ```

   在这个文件夹里打开 Claude Code、Codex 或 Antigravity，说“做一支 MV”。它会先跑 `.\LMV.cmd status`，告诉你做到哪一步、等你定什么。东西没装齐的话，它会说缺什么、该跑哪条命令。

双击一次能装完运行环境、引擎和模型。有两件事不在这一次里：登记角色要你自己的图和一句权利确认；骨架和深度控制要自己编译一个带补丁的出图引擎。

不用另装 Python，也不用管理员权限。没有 macOS 和 Linux 版。角色得是你自己创作的成年虚拟人物，或者本人书面同意的成年人。

> [!IMPORTANT]
> **哪些测过，哪些没有**\
> 只在 Windows 11 加 NVIDIA RTX 5080 16 GB 上跑过。安装器过了 132 项离线自测：Windows PowerShell 5.1 和 PowerShell 7 各跑两遍，一遍在普通路径，一遍在带空格和中文的路径，每遍 33 项。45 个下载地址逐个核对过大小，但整套下载没有从头到尾跑过一遍。不挂角色 LoRA 的出图路径是为公开版新写的，还没有在显卡上跑过。骨架和深度控制要用带补丁的 `sd-cli`，得自己编译，没有一键脚本，补丁在 [patches](patches)。手册目前只有中文。14 组确定性自测里，9 组在刚克隆的仓库上就能跑，另外 5 组要等模型、角色和作者本机的作业回放。要靠多家 AI 客户端作答的情景测试，在公开版上没有重跑。愿意帮忙试的话，来 Issues 告诉我结果。

<p align="center"><a href="INSTALL.md">装不上，或者想只装一部分</a> &nbsp;·&nbsp; <a href="ARCHITECTURE.md">架构</a> &nbsp;·&nbsp; <a href="MODELS.md">模型</a> &nbsp;·&nbsp; <a href="SHA256SUMS.txt">校验清单</a></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/chat-zh-dark.svg"><img width="846" src="docs/readme/chat-zh-light.svg" alt="做 MV 时遇到问题，找我"></picture></h3>

<p align="center">去 Issues 留言，或者到我的主页上找微信。中文、英文、韩文都行。</p>

<p align="center"><a href="https://github.com/j0912hq7-Labs/NineGates-MV-Workflow-on-Tela/issues/new/choose"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-issue-zh-dark.svg"><img height="40" src="docs/readme/go-issue-zh-light.svg" alt="去 Issues 留言"></picture></a>&nbsp;&nbsp;<a href="https://j0912hq7-labs.github.io/j0912hq7-Labs/#contact"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-me-zh-dark.svg"><img height="40" src="docs/readme/go-me-zh-light.svg" alt="我的主页"></picture></a></p>

---

<sub>独立开发的工作流，与 Tela（sfumato-ai）、MiniMax、Qwen、Pika 没有隶属或合作关系。 <a href="NOTICE.md">版权与许可</a></sub>
