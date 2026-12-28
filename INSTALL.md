# 安装、升级和排障

安装分三步：把仓库放到本地，双击 `install.cmd`，登记你的角色。这一页把每一步的细节、所有开关和常见问题写全。

双击 `install.cmd` 能做完的：装运行环境、质检库、引擎，生成三家客户端的入口，接着问你要不要装模型，按许可一组一组下载。它做不了的有两件：登记角色（要你自己的图，还要你确认权利），编译带结构控制的出图引擎（见第 6 节）。

## 目录

1. [要什么](#1-要什么)
2. [三步](#2-三步)
3. [`install.cmd` 的全部开关](#3-installcmd-的全部开关)
4. [装模型](#4-装模型)
5. [登记角色](#5-登记角色)
6. [骨架和深度控制](#6-骨架和深度控制)
7. [离线安装和镜像目录](#7-离线安装和镜像目录)
8. [装完以后查什么](#8-装完以后查什么)
9. [这台机器上不许碰的地方](#9-这台机器上不许碰的地方)
10. [升级和卸载](#10-升级和卸载)
11. [常见问题](#11-常见问题)

## 1. 要什么

| | 要求 | 说明 |
| :--- | :--- | :--- |
| 系统 | 64 位 Windows 10 或 11 | 只在 Windows 11 上跑过。没有 macOS 和 Linux 版 |
| 显卡 | NVIDIA，新驱动 | 只在 RTX 5080 16 GB 上测过。母版档显存峰值 8.33 GiB，超采档 11.36 GiB。视频命令默认给 Tela 的预算是显存 8 GB、内存 28 GB |
| 磁盘 | 留出 75 GiB 以上，另加作业空间 | 见表下的算法 |
| 权限 | 普通用户 | 不用管理员，不写注册表，不改系统 PATH |
| 网络 | 能访问下面列的主机 | 也可以用镜像目录离线装，见第 7 节 |
| 终端 | Windows PowerShell 5.1 或 PowerShell 7 | 系统自带的就行 |
| 客户端 | Claude Code、Codex、Antigravity 里的一个 | 工作流是给它们读的规则和工具，自己不带对话界面 |

**磁盘怎么算。** 模型 62.00 GiB。运行环境和引擎下载 1.80 GiB，装好以后约 2.9 GiB（我的机器上量的：Python 0.03，质检库 0.44，FFmpeg 0.42，Tela 0.73，出图引擎和 CUDA 运行库 1.29）。安装包装完就删。每一组模型下载之前，安装器要求剩余空间不少于这一组的大小再加 5 GiB。这些加起来大约 70 GiB，所以建议留出 75 GiB 以上。片子的作业文件另算。

**要访问的主机。** 下载地址在这五个主机上：`api.nuget.org`、`files.pythonhosted.org`、`github.com`、`huggingface.co`、`storage.googleapis.com`。其中两个会转到别的主机取文件，我这里看到的是 `release-assets.githubusercontent.com` 和 `us.aws.cdn.hf.co`，你那里的 CDN 主机名可能不同。安装器只跟 https 的转向，转到哪里会打印出来。

**放在哪。** 放在本地硬盘上。路径里有空格或中文也能装：安装器的自测、拍摄单、剪辑、合成和交付的测试都在这种路径下跑过。Tela 和出图引擎没有在这种路径下跑过，所以安装器会提醒一句；想省心，就放在没有空格、只有英文的路径里。

## 2. 三步

**第一步：把仓库放到本地。**

```powershell
git clone https://github.com/j0912hq7-Labs/NineGates-MV-Workflow-on-Tela.git
```

没装 git 的话，在仓库页面点 Code → Download ZIP，解压就行。

**第二步：双击 `install.cmd`。** 它先列出要取的每个文件、大小、来源和许可，问你一句，答 `y` 才动手：

1. 从 NuGet 取 Python 3.12.10，解到 `system\python312`。
2. 取 20 个 wheel：19 个解到 `system\qc\lib312`，`cffi` 解到 Python 自己的 `site-packages`。
3. 取 FFmpeg 9.0.2、Tela 0.5.25、stable-diffusion.cpp 和它的 CUDA 运行库。
4. 核对组件清单，生成三家客户端的技能入口。
5. 报告现在的状态：引擎几个在位，模型几个在位、其中几个核过哈希，角色母图几张已登记。

然后它问第二句：“接着装模型吗？”答 `y`，就进到第 4 节的流程，按许可一组一组问你。答别的就到此为止，以后随时跑 `install.cmd -Models`。

每个文件下载后都核对哈希，对上了才放到位。不符就删掉并停下，不会带着坏文件往下走。同一个命令可以重复跑：已经装好的组件会把每个文件的哈希重新核一遍，对得上就跳过，对不上就重装那一个组件。

**第三步：登记你的角色。** 见第 5 节。

**然后开工。** 在这个文件夹里打开 Claude Code、Codex 或 Antigravity，说“做一支 MV”。它会先跑：

```powershell
.\LMV.cmd next
```

模型、角色没装齐的时候，`next` 照样能跑，它在最后列出缺什么、该跑哪条命令。听歌、创意、分镜这几关不用显卡，可以先做；到出图那一步才非要装齐不可。

**第一次用显卡以前**，这一版工具要你点一次头，见第 8 节的“工具卡”。

## 3. `install.cmd` 的全部开关

| 开关 | 做什么 |
| :--- | :--- |
| 不带参数 | 装运行环境、引擎和客户端入口，报告状态，再问要不要接着装模型 |
| `-DryRun` | 只列要取的东西和“文件名 ← 下载地址”对照表。不联网，不下载，不写入 |
| `-CheckUrls` | 逐个核对下载地址还在不在、大小对不对。每个地址只取 1 个字节，不下载文件。要先装好 Python |
| `-Models` | 装模型，按许可一组一组确认 |
| `-Only <键,键>` | 配合 `-Models`，只装这几个模型 |
| `-AcceptLicense <组,组>` | 配合 `-Models`，声明你已经读过并接受这几组许可。写 `all` 表示全部 |
| `-Mirror <目录>` | 安装包从本地目录取，不联网，照样核对哈希 |
| `-KeepCache` | 装完保留下载的安装包，默认会删 |
| `-Yes` | 跳过开头那句“要不要装”，装完也不问模型 |
| `-Character <目录>` | 登记角色母图，要和下面三个一起用 |
| `-CharacterSource <文字>` | 母图从哪来 |
| `-CharacterLicense <文字>` | 许可说明 |
| `-ConfirmRights` | 确认角色是你自创的成年虚拟人物，或本人书面同意的成年人 |
| `-Manifest <文件>` | 换一份安装清单，给自测和自定义安装用 |

这几种写法会被直接拒绝，什么都不做：

- `-DryRun` 和 `-CheckUrls` 一起用。一个不联网，一个要联网。
- `-Only`、`-AcceptLicense` 没和 `-Models` 一起用。
- `-Only` 里有安装清单没有的键，或者 `-AcceptLicense` 里有清单没有的许可组。它会把能用的列出来。
- `-Character` 没同时给 `-CharacterSource` 和 `-CharacterLicense`，或者只给了后面几个、没给 `-Character`。

**退出码。**

| 退出码 | 意思 |
| :---: | :--- |
| 0 | 做完了，或者你答了“不装” |
| 1 | 中途停下：下载失败、哈希不符、磁盘不够、文件对不上 |
| 2 | 参数写错了，或者安装清单本身不合规矩。什么都没动 |
| 3 | 模型这一步跑完了，但有许可组没确认，那几组没下载 |

## 4. 装模型

模型不在仓库里，一共 20 个，62.00 GiB，分六个许可组。每个模型从哪下、多大、什么许可，见 [MODELS.md](MODELS.md)。其中几项是第三方的转存或量化版，那一页标了出来。

先看一眼要取什么：

```powershell
.\install.cmd -Models -DryRun
```

一组一组确认着装：

```powershell
.\install.cmd -Models
```

每到一组，它会列出这一组的模型和许可说明，问你“我读过这份许可并接受它的条件，下载这一组？”。答 `y` 才下载这一组，别的回答都跳过。有组被跳过的话，最后它会说还有几组没下载，退出码是 3。

读过许可以后，也可以直接写明：

```powershell
.\install.cmd -Models -AcceptLicense minimax-h3,apache-2.0
```

只装其中几个：

```powershell
.\install.cmd -Models -Only video.h3,video.vae -AcceptLicense minimax-h3
```

几件事：

- 下载会断点续传。中断了再跑一遍同样的命令就行。
- 每一组下载前检查磁盘，要求这一组的大小再加 5 GiB 余量。
- 每个文件下完核对 SHA-256，不符就删掉并停下。
- 你自己事先放好的模型文件，大小对的话，安装器会把它的 SHA-256 算一遍再认。对得上就记一笔，以后不重算；对不上就停下，不动那个文件，请你删掉它再跑。
- 安装清单和登记表对不上时，安装器直接停，不下载。

> [!IMPORTANT]
> **许可要你自己读**\
> 登记表里记着：MiniMax-H3 的社区许可不含欧盟、英国、韩国、美国，本地运行也算，另有营收条件，公开发布要标明是 AI 生成；Qwen-Image 2.1 只许研究和评估；buffalo_l 只许非商用研究。这些是我登记时的理解，不是法律意见。安装器的确认只是让你有机会停下来读一读，不能替你判断你能不能用。只给自己看的片子同样受这些许可约束。

## 5. 登记角色

工作流要一个角色。角色只能是你自己创作的成年虚拟人物，或者本人书面同意的成年人。仓库里不带任何人的图。

准备一个文件夹，放八张 PNG，文件名固定：

| 文件名 | 内容 |
| :--- | :--- |
| `CANON-HEAD-FLAT.png` | 正脸，平光。**必须有**，长相只认这一张 |
| `CANON-BODY-FRONT.png` | 全身正面 |
| `CANON-BODY-UPPER.png` | 上半身 |
| `CANON-BODY-3Q-LEFT.png` | 四分之三侧，左 |
| `CANON-BODY-3Q-RIGHT.png` | 四分之三侧，右 |
| `CANON-BODY-LEFT90.png` | 正侧，左 |
| `CANON-BODY-RIGHT90.png` | 正侧，右 |
| `CANON-BODY-BACK.png` | 背面 |

先预演，看它要做什么：

```powershell
.\install.cmd -Character D:\my-character -CharacterSource "自己拍摄" -CharacterLicense "本人创作，保留全部权利" -ConfirmRights -DryRun
```

去掉 `-DryRun` 就是真登记。它把图复制到 `assets\characters\CHR-A01\canon\`，把字节数、SHA-256、来源和许可写进三处：登记表、模型锁、许可表。没有 `-ConfirmRights`，它什么都不写。

几件事：

- 除了正脸那张，别的缺了会跳过，但对应的机位和检查就用不了。
- 程序只认 PNG 文件头，不看图里是谁、拍得好不好。图合不合用，要你自己看。
- 工作区里已经有同名、内容不同的文件时，它会停下。确认要换，直接调工具并加 `--replace`，见下面。
- 角色能否对外默认记“待核”。你确认过权利以后，可以自己改。
- `CHR-A01` 是示例编号。
- 登记角色会改 `system\config\` 里的文件，这些文件在工具锁里。所以先登记角色，再做第 8 节的工具卡；以后换角色，工具卡要重做一次。

**写清她长什么样。** 提示词里描述长相的几个词，从 [character.json](system/config/character.json) 来，刚装好时是空的，程序就写“成年女歌手、脸型、下巴”这种中性的话，长相全靠母图。想写得具体，用英文写，跟着登记工具一起给：

```powershell
system\python312\python.exe -I -B -X utf8 system\tools\character.py --dir D:\my-character --source "自己拍摄" --license "本人创作，保留全部权利" --confirm-rights --who "adult female singer in her twenties" --cheeks "softly rounded cheeks" --chin "small rounded chin" --eyes "almond-shaped dark brown eyes"
```

另有 `--skin`，写肤质。程序写提示词时，人一律用 she、her；男性角色现在还不支持，要自己改 `system\tools\sheet.py`。

**角色 LoRA 是可选的。** 你自己训练过的话，用工具直接登记：

```powershell
system\python312\python.exe -I -B -X utf8 system\tools\character.py --dir D:\my-character --source "自己拍摄" --license "本人创作，保留全部权利" --confirm-rights --lora D:\my-character\my_id.safetensors --lora-source "自己训练" --lora-license "取决于底模许可" --trigger my_token
```

`--trigger` 是你训练时用的触发词，会写进 [recipes.json](system/config/recipes.json) 的 `trigger_token`，每张图的提示词都以它开头。没登记 LoRA 就不写触发词。

没登记 LoRA 的时候，出图命令不挂它，只靠母图做身份参考，`check` 和 `doctor` 把它当可选项跳过。这条不挂 LoRA 的路是为公开版新写的。我自己的片子是挂着 LoRA 跑的，所以这条路还没有在显卡上实际跑过；出了问题请来 Issues 说。

## 6. 骨架和深度控制

定妆可以用骨架或深度图定姿势。这要一个带补丁的 `sd-cli`，登记键是 `sd.q21fun`，放在 `system\still\q21fun\`。它不在安装清单里，要自己编译，没有一键脚本。补丁、三份许可证原文和构建说明都在 [patches](patches)。

没有它，安装器会在最后提醒一句，`check` 和 `doctor` 把它当可选项跳过。不用骨架和深度图的出图、视频照样能跑。

## 7. 离线安装和镜像目录

在哪台机器上都行，先看要取哪些文件：

```powershell
.\install.cmd -DryRun
```

输出的最后是一张对照表，一行一个文件：左边是要存成的文件名，右边是下载地址。一共 45 行：Python 包 1 个、wheel 20 个、引擎和运行库 4 个、模型 20 个。`-DryRun` 自己不联网。

把这些文件下到同一个目录，**存成左边的文件名**，不建子目录。大多数文件名和地址末尾一样，有两个不一样，要改名：

| 存成 | 地址末尾是 |
| :--- | :--- |
| `w600k_r50.onnx` | `recognition/model.onnx` |
| `det_10g.onnx` | `detection/model.onnx` |

然后：

```powershell
.\install.cmd -Mirror D:\pkgs
```

```powershell
.\install.cmd -Models -Mirror D:\pkgs -AcceptLicense all
```

镜像目录里的文件照样核对哈希：先边复制边算，对上了才放到位，不符就不用，也不留半截文件。许可照样要确认，`-AcceptLicense all` 的意思是每一组你都读过并接受。

## 8. 装完以后查什么

先看缺不缺东西：

```powershell
.\LMV.cmd next
```

再做体检：

```powershell
.\LMV.cmd doctor
```

```powershell
.\LMV.cmd check --all --sha
```

- `next` 没装齐的时候也能跑，退出码 0，最后列出缺什么、该跑哪条命令。`status --all` 和 `check` 没装齐就停下，说同样的话，退出码 2。
- `doctor` 做整套体检：登记表、哈希、许可、磁盘、显存、临时目录。模型还没装的时候它会逐个报“登记资产缺失”，这是对的，先照 `next` 说的补齐。可选项没装不算错，它会单列一行“可选项没登记或没装”：角色 LoRA、正脸以外的七张母图、带结构控制的出图引擎。它的汇总行会写清这次是“SHA-256 核过 N 项”还是“只比了大小”。
- `check --all --sha` 把登记表里每个文件的哈希重算一遍，模型多的时候要几分钟。可选项没装就跳过，会写明跳过了哪几个。仓库里没有示例项目，所以歌曲输入那一项会写“没有核对”。

**工具卡：第一次用显卡以前，你要点一次头。** 工具、登记表、角色文件里任何一个变了，显卡就不开，直到你在工具卡上点头。刚克隆下来还没有这个头。两种办法，选一种：

| | 怎么做 | 换来什么 |
| :--- | :--- | :--- |
| 先测再点头 | `.\LMV.cmd evals`，全过以后 `.\LMV.cmd show tools` | 测试在你的机器上真的跑过。八套测试一套接一套，作者的电脑上加起来约 5 小时，不用显卡；放着过夜最省事 |
| 不测直接点头 | `.\LMV.cmd show tools --open` | 马上能用，卡上写明没测。同一张卡把读话、代办、不先测三条规矩一起打开，以后每一条都能单独关 |

两条命令都只是做卡。AI 把卡发给你，你回编号，才算数。三条规矩各是什么，见 [ARCHITECTURE.md 第 4 节](ARCHITECTURE.md#4-一步一个循环卡回话回执)。

想核对仓库文件有没有下坏或被改过，任何 Python 3.8 以上都行，装完以后也可以用文件夹里的这一份：

```powershell
system\python312\python.exe -I -B verify.py
```

它对着 [SHA256SUMS.txt](SHA256SUMS.txt) 逐个文件核对。安装和登记角色会改几个登记文件，它会标成“已改动”，这是正常的。刚克隆下来、还没安装的时候，加 `--strict` 可以得到“逐字节一致”的结论。

想跑自测：

```powershell
system\python312\python.exe -I -B -X utf8 system\skills\live-action-mv\evals\run_evals.py --deterministic-only --sandbox
```

```powershell
system\python312\python.exe -I -B -X utf8 install\selfcheck.py
```

第一条是工作流的 14 组确定性自测，刚克隆的仓库上有 9 组能跑，另外 5 组会写明为什么跳过。

第二条是安装器的离线自测。它用假的安装包，在临时目录里把整个流程走一遍，不联网，不用显卡：两种 PowerShell 各跑两遍，一遍在普通路径，一遍在带空格和中文的路径，每遍 35 项，一共 140 项。除了文件落在哪，它还查这些：重复跑不重装；装好的文件被改了会重装；模型不确认许可不下载；被改过的安装包、想写到工作区外面的压缩包和安装清单会被拦下；参数写错退出码是 2；`next`、`status --all` 和 `check` 在没装齐的时候说得清缺什么，装齐以后能跑通。它查不了真实的下载，也查不了要用显卡的部分。

## 9. 这台机器上不许碰的地方

工具本来就不往工作区以外写。如果你的机器上还有别的盘或目录不想让它读、不想让它清理，写进 [system/config/site.json](system/config/site.json)：

```json
{
  "protected_drives": ["E:"],
  "no_read_drives": [],
  "protected_dirs": ["finished"],
  "protected_substrings": [],
  "protected_prefixes": []
}
```

| 键 | 意思 |
| :--- | :--- |
| `protected_drives` | 这些盘不写、不扫描 |
| `no_read_drives` | 这些盘不读源素材 |
| `protected_dirs` | 这些名字的文件夹只读 |
| `protected_substrings` | 名字里含这些字的文件夹只读 |
| `protected_prefixes` | 名字以这些字开头的文件夹只读 |

工作区所在的盘不会被当成保护盘。

## 10. 升级和卸载

**升级。** 新版本装到新目录，旧的不动。用同样的参数重跑一遍回归，过了才改登记表。细则在 [手册 17](system/skills/live-action-mv/manuals/17-maintenance.md)，没读之前不要动。更新这个仓库本身：安装和登记角色会改 `system\config\` 里的几个文件和许可表，所以先 `git stash`，再 `git pull`、`git stash pop`，然后重跑一次 `install.cmd`。

**卸载。** 所有东西都在这个文件夹里。删掉文件夹就卸干净了，系统里不留东西。删之前，先把 `projects\` 里你自己的片子和 `assets\characters\` 里的母图另存。

**清缓存。** 安装包默认装完就删。安装记录在 `var\install\`，别的缓存在 `var\cache\`。清理用：

```powershell
.\LMV.cmd clean --plan
```

它只出清单，不直接删。

## 11. 常见问题

| 现象 | 原因和办法 |
| :--- | :--- |
| “NineGates: the runtime is not installed yet” | 还没装运行环境。先跑 `install.cmd` |
| “这个工作区还没装齐，先补上再动显卡” | 照它列的做：缺引擎跑 `install.cmd`，缺模型跑 `install.cmd -Models`，缺母图照第 5 节登记 |
| “… 的 SHA-256 不符，已删除” | 下载坏了，或者上游换了文件。重跑一次。还不行就跑 `install.cmd -CheckUrls`，把结果发到 Issues |
| “大小对，SHA-256 不对，没有动它” | 你事先放的那个模型文件内容不对。删掉它，再跑一次，安装器会重新下载 |
| “还有 N 组没下载…没有确认许可”，退出码 3 | 有许可组被跳过了。读过许可以后，用 `-AcceptLicense` 写明，或者再跑一次逐组回答 |
| “下载失败 …: HTTP 401”或 403 | 上游仓库改成了要登录或要先同意条款。在浏览器里登录、同意以后手动下载，放进一个目录，用 `-Mirror` |
| “连不上 …” | 网络问题。换网络或代理，或者用 `-Mirror` |
| “没找到 nvidia-smi” | 没装 NVIDIA 驱动，或者不是 NVIDIA 显卡。运行环境可以先装，出图和出视频跑不了 |
| “磁盘剩余 …，这一组要 …” | 腾出空间，或者用 `-Only` 分几次装 |
| “安装清单和登记表不一致，停” | 清单或登记表被改过。用 `git status` 看看改了什么 |
| “还有文件和清单对不上…没有替你认下来” | 工作区里有组件和记录的哈希不同，又不是安装器装的。是你自己换的，跑 `system\python312\python.exe -I -B -X utf8 system\tools\inventory.py --write`；不是你换的，删掉那个目录，再跑 `install.cmd` |
| `doctor` 一片红 | 模型还没到位时是正常的。先看 `.\LMV.cmd next` 说缺什么 |
| “这一版工具他还没点过头，不能动显卡” | 还没做工具卡，或者工具、登记文件变过。照第 8 节跑 `evals`，再 `show tools` |
| “没过读话测试，只认编号” | 公开版刚装好就是这样。照卡回编号就行；想照平常那样说话，见 [ARCHITECTURE.md 第 4 节](ARCHITECTURE.md#4-一步一个循环卡回话回执) |
| 命令输出是乱码 | 用 Windows Terminal，或者先执行 `chcp 65001` |

还解决不了，去 [Issues](https://github.com/j0912hq7-Labs/NineGates-MV-Workflow-on-Tela/issues/new/choose) 留言，带上命令和完整输出。别贴角色图、歌曲和项目文件。

---

<sub>独立开发的工作流，与 Tela（sfumato-ai）、MiniMax、Qwen、Pika 没有隶属或合作关系。 <a href="NOTICE.md">版权与许可</a></sub>
