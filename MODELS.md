# 能接的模型

九闸 NineGates 有五个位置：视频、定妆、文字编码、质检、后期。每个位置现在接的是什么、从哪来、多大、什么许可，都在这一页。

表里的数字不是手抄的：大小、能否对外、角色取自 [registry.json](system/config/registry.json)，下载地址和许可组取自 [install/manifest.json](install/manifest.json)。两份文件里同一个键的字节数、SHA-256 和落盘路径一致，这一页生成的时候核过。安装器用安装清单，放行闸门用登记表。

模型不在这个仓库里。安装器从下面列的公开仓库下载，按许可一组一组问你，每个文件核对 SHA-256。其中几项是第三方的转存、量化或重新打包，不是权利人自己发布的文件，各节里标了出来。

## 目录

1. [先读许可](#1-先读许可)
2. [视频](#2-视频)
3. [定妆](#3-定妆)
4. [文字编码](#4-文字编码)
5. [质检](#5-质检)
6. [引擎和工具](#6-引擎和工具)
7. [换一个模型](#7-换一个模型)
8. [登记过的候选](#8-登记过的候选)

## 1. 先读许可

登记表给每个资产记一个“能否对外”：**可**、**不可**、**待核**。“待核”的意思是许可原文我还没逐字核完，或者上游页面没有写清楚。要给别人看的项目（`release`，收不收钱都算），来源链里有一环“不可”或“待核”，程序就不送显卡。

| 许可组 | 模型数 | 大小 | 登记状态和说明 |
| :--- | ---: | ---: | :--- |
| `minimax-h3`<br><sub>MiniMax H3 Community License</sub> | 8 | 34.51 GiB | 登记为“待核”：许可写明不含欧盟、英国、韩国、美国（本地运行也算），另有营收条件，公开发布要标明是 AI 生成。你所在地区和用途能不能用，请自己读许可原文。 |
| `qwen-research`<br><sub>Qwen Research License</sub> | 5 | 23.76 GiB | 只许研究和评估；没有书面许可不能用于给别人看的片子（release 项目会被拦）。主模型取自第三方量化版 chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized，不是 Qwen 官方发布的文件。 |
| `apache-2.0`<br><sub>Apache-2.0</sub> | 3 | 3.48 GiB | 可商用，保留许可和署名。其中两项是 MiniMax-H3 的附属权重，和 H3 一起跑出来的画面仍受 H3 许可约束。 |
| `cc-by-4.0`<br><sub>CC-BY-4.0（数据集页面标注）</sub> | 1 | 80.1 MiB | 登记为“待核”：页面标注 CC-BY-4.0，作者未逐字核完。 |
| `insightface`<br><sub>InsightFace 预训练模型许可</sub> | 2 | 182.4 MiB | 只许非商用研究；release 项目禁用，改用 AuraFace（Apache-2.0）加 YuNet。文件取自 immich-app/buffalo_l 的转存。 |
| `mediapipe`<br><sub>MediaPipe 模型（代码 Apache-2.0）</sub> | 1 | 3.6 MiB | 登记为“待核”：模型卡没有单列权重许可。 |
| **合计** | **20** | **62.00 GiB** | |

许可组是安装器问你的单位，一组问一次。组里每个模型各自的状态以登记表为准，下面各节的“能否对外”一栏就是它。

> [!IMPORTANT]
> **这一页不是法律意见**\
> 上面写的是我登记时的理解。你所在的地区、你的用途、你的营收能不能用某个模型，以许可原文为准。
>
> `release` 闸门只管片子要给别人看的时候。只给自己看的 `internal` 项目同样受每一份许可约束：地域限制、只许研究或评估、只许非商用，都照样算数。程序不拦，不代表许可允许。
>
> 按现在的登记，一支只用默认模型的片子过不了 `release` 闸门：视频主模型是“待核”，定妆主模型是“不可”。要对外发布，得先拿到书面许可，或者把那个位置换成许可允许的模型。

MiniMax H3 Community License 在登记表里记了四条：正文第 I.5、V.4 条把欧盟、英国、韩国、美国排除在外，本地运行和展示输出也算；商用产品或服务年营收超过 2,000 万美元要事先拿到书面授权（IV.1）；输出不许拿去训练或改进别的 AI 模型（V.3）；公开发布要清晰、显著地标明是 AI 生成（附件 A.12）。

## 2. 视频

Tela 0.5.25 加 MiniMax-H3。一颗主模型常驻，加速 LoRA 一次最多挂一颗。

| 键 | 用途 | 下载自 | 大小 | 许可组 | 能否对外 | 角色 |
| :--- | :--- | :--- | ---: | :--- | :---: | :---: |
| `video.h3` | 视频主模型 | [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3) | 19.53 GiB | `minimax-h3` | 待核 | 生产 |
| `video.control` | 视频结构控制 | [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3) | 4.22 GiB | `minimax-h3` | 待核 | 生产 |
| `video.vae` | 视频 VAE | [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3) | 2.62 GiB | `minimax-h3` | 待核 | 生产 |
| `sound.vae` | 音频 VAE | [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3) | 577.2 MiB | `minimax-h3` | 待核 | 生产 |
| `speed.pika6` | 加速 LoRA：6 步 | [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3) | 1.82 GiB | `minimax-h3` | 待核 | 生产 |
| `speed.light8` | 加速 LoRA：8 步 | [lightx2v/Minimax-h3-Turbo](https://huggingface.co/lightx2v/Minimax-h3-Turbo) | 1.82 GiB | `minimax-h3` | 待核 | 生产 |
| `speed.hd8` | 加速 LoRA：8 步高清 | [Pika-Labs/Pika-H3-Flex-Turbo-LoRA](https://huggingface.co/Pika-Labs/Pika-H3-Flex-Turbo-LoRA) | 3.64 GiB | `minimax-h3` | 待核 | 生产 |
| `speed.any4` | 加速 LoRA：4 步预览 | [sfumato-ai/AnyFlow2-H3-safetensors](https://huggingface.co/sfumato-ai/AnyFlow2-H3-safetensors) | 2.59 GiB | `apache-2.0` | 可 | 生产 |
| `speed.r4` | 加速 LoRA：4 步（隔离，只做对照） | [Pika-Labs/Pika-H3-Flex-Turbo-LoRA](https://huggingface.co/Pika-Labs/Pika-H3-Flex-Turbo-LoRA) | 295.8 MiB | `minimax-h3` | 待核 | 隔离 |
| `up.3d` | 潜空间放大 | [LBH-123-AI/Minimax_h3_latent_Upscaler](https://huggingface.co/LBH-123-AI/Minimax_h3_latent_Upscaler) | 658.6 MiB | `apache-2.0` | 可 | 生产 |

`Comfy-Org/MiniMax-H3` 是 Comfy-Org 重新打包、量化过的文件，不是 MiniMax 自己发布的包。其中的控制模型上游是 alibaba-pai，6 步 LoRA 上游是 Pika-Labs/Pika-H3-Flex。`lightx2v`、`LBH-123-AI` 的两项是各自作者的作品。

`speed.any4` 和 `up.3d` 的上游页面标的是 Apache-2.0，登记为“可”。它们是给 MiniMax-H3 用的附属权重：和 H3 底模一起跑出来的画面，仍然受 H3 底模的许可约束。

视频档位和它们用的加速 LoRA（一个 4.46 秒、107 帧、1920×1088 的镜头，RTX 5080 16 GB）。这些数是在 7.1 上量的；9.0 没改引擎、模型和配方，也还没有出过片，所以没有重量：

| 档位 | 用在哪 | 配方 | 用时 |
| :--- | :--- | :--- | ---: |
| T0 预演 | 试机位和节奏，不许进成片 | `pika6`，6 步，`4+2` 双采 | 103.7 秒 |
| T0 预演 | 同上，更小的画幅 | `any4`，4 步，960×544 直出 | 40.3 秒 |
| T1 日产 | 中景、过场 | `light8`，8 步，`6+2` 双采 | 119.2 秒 |
| T1 日产 | 同上 | `turbo8`，8 步，`6+2` 双采 | 121.5 秒 |
| **T2 母版，默认** | 主唱特写、关键镜头 | `base16`，16 步，`12+4` 双采，不挂加速 LoRA | **202.0 秒**，显存 8.33 GiB |
| T4 超采 | 全身、远景 | 1152×672 起算，双采到 2304×1344，再缩到 1920×1080 | 371.8 秒，显存 11.36 GiB |

T1 还没有通过验证实验，不当默认。`speed.r4` 是隔离状态，只留着做对照，生产命令里用不了。完整的档位矩阵和命令模板在 [手册 07](system/skills/live-action-mv/manuals/07-tela-h3.md)。

## 3. 定妆

stable-diffusion.cpp 加 Qwen-Image 2.1。生产固定用质感修正 VAE，原版 VAE 只在试拍对照时用。

| 键 | 用途 | 下载自 | 大小 | 许可组 | 能否对外 | 角色 |
| :--- | :--- | :--- | ---: | :--- | :---: | :---: |
| `image.qwen21` | 定妆主模型 | [chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized](https://huggingface.co/chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized) | 6.76 GiB | `qwen-research` | 不可 | 生产 |
| `image.control.qwen21fun` | 定妆结构控制（骨架、深度） | [alibaba-pai/Qwen-Image-2.1-Fun-Controlnet-Union](https://huggingface.co/alibaba-pai/Qwen-Image-2.1-Fun-Controlnet-Union) | 7.03 GiB | `qwen-research` | 不可 | 生产 |
| `image.texture` | 定妆 VAE（质感修正） | [madebyollin/texture-fix-vae-for-qwen-image-2.1](https://huggingface.co/madebyollin/texture-fix-vae-for-qwen-image-2.1) | 644.2 MiB | `qwen-research` | 待核 | 生产 |
| `image.stock` | 定妆 VAE（原版） | [Comfy-Org/Qwen-Image-2.1](https://huggingface.co/Comfy-Org/Qwen-Image-2.1) | 644.2 MiB | `qwen-research` | 不可 | 生产 |

> [!NOTE]
> **主模型取自第三方的量化版**\
> `image.qwen21` 下载自 `chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized`。这是第三方做的量化版，仓库名里带“Uncensored”，不是 Qwen 官方发布的文件。登记的字节数和 SHA-256 就是这一份的。想换成别的来源，照第 7 节登记一颗候选，试拍过了再转正。

`Comfy-Org/Qwen-Image-2.1` 里的原版 VAE 是 Comfy-Org 重新打包的文件，登记表把它的出处记作 Qwen 官方的 VAE。质感修正 VAE 是 `madebyollin` 的作品，它的许可我还没核完。

定妆一次出成，一张参考图只管一件事：脸、身材、衣服分开给。不对就改单子重出，不拿旧图重画。要用骨架或深度图定姿势，得有带补丁的 `sd-cli`，补丁和构建说明在 [patches](patches)。没有它，别的照样能跑，只是不能用骨架和深度控制。

你自己训练的角色 LoRA 是可选的（登记键 `image.id3250`）。它能不能对外，取决于底模的许可和训练图的来源。没登记 LoRA 的时候，出图命令不挂它，只靠母图做身份参考。这条不挂 LoRA 的路是为公开版新写的，我自己的片子是挂着 LoRA 跑的，它还没有在显卡上实际跑过。

## 4. 文字编码

出图和视频共用一份 8B 编码器。Plato 密钥把它的输出映射到 H3 原本要的 32B 编码空间。

| 键 | 用途 | 下载自 | 大小 | 许可组 | 能否对外 | 角色 |
| :--- | :--- | :--- | ---: | :--- | :---: | :---: |
| `text.shared8` | 文字编码器（出图和视频共用） | [Comfy-Org/Qwen-Image-2.1](https://huggingface.co/Comfy-Org/Qwen-Image-2.1) | 8.71 GiB | `qwen-research` | 待核 | 生产 |
| `text.plato` | Plato 密钥（让 8B 编码器驱动 H3） | [sfumato-ai/tela-showcase](https://huggingface.co/datasets/sfumato-ai/tela-showcase) | 80.1 MiB | `cc-by-4.0` | 待核 | 生产 |

`text.shared8` 下载自 `Comfy-Org/Qwen-Image-2.1`，登记表把它的出处记作 `sfumato-ai/tela (Qwen3-VL 8B INT8 ConvRot)`；两边的字节数和 SHA-256 相同。安装器把它归在 Qwen Research License 那一组问你，登记表里它自己的状态是“待核”。Plato 密钥的页面标的是 CC-BY-4.0，同样“待核”。

## 5. 质检

只测量，不生成。要给别人看的项目用 AuraFace，buffalo_l 只在内部项目里做第二个分数。

| 键 | 用途 | 下载自 | 大小 | 许可组 | 能否对外 | 角色 |
| :--- | :--- | :--- | ---: | :--- | :---: | :---: |
| `r100` | 身份比对（可商用） | [fal/AuraFace-v1](https://huggingface.co/fal/AuraFace-v1) | 248.6 MiB | `apache-2.0` | 可 | 生产 |
| `r50` | 身份比对（内部项目） | [immich-app/buffalo_l](https://huggingface.co/immich-app/buffalo_l) | 166.3 MiB | `insightface` | 不可 | 生产 |
| `det` | 人脸检测（内部项目） | [immich-app/buffalo_l](https://huggingface.co/immich-app/buffalo_l) | 16.1 MiB | `insightface` | 不可 | 生产 |
| `mp` | 人脸关键点 | Google MediaPipe | 3.6 MiB | `mediapipe` | 待核 | 生产 |

`r50` 和 `det` 下载自 `immich-app/buffalo_l`，是 InsightFace buffalo_l 模型的转存，许可仍是 InsightFace 的。

身份分数分三档：过线、复核、拦下。分数永远对你的母图算。机器只拦明显不像的，“过线”也不等于批准。

`release` 项目不许用 `r50` 和 `det`，人脸检测要换成 YuNet（MIT）。YuNet 不在默认安装清单里：要用就自己登记一颗，登记键写 `det.yunet`，能否对外写“可”，角色写生产。没登记的时候，`release` 项目的人脸和口型检查项会如实写“未检查”，不会假装查过。

## 6. 引擎和工具

这些由 `install.cmd` 的第一步装好，全部放在工作区里。

| 组件 | 文件 | 大小 | 许可 | 装到 |
| :--- | :--- | ---: | :--- | :--- |
| Python 3.12.10 | `python.3.12.10.nupkg`<br><sub>nuget.org</sub> | 13.8 MiB | PSF-2.0 | `system/python312` |
| 质检库，19 个 wheel<br><sub>PyPI</sub> | numpy、OpenCV、ONNX Runtime、MediaPipe、Pillow、PyAV 等 | 166.1 MiB | 各自的开源许可，见 [NOTICE.md](NOTICE.md) | `system/qc/lib312` |
| cffi，1 个 wheel<br><sub>PyPI</sub> | `cffi-2.1.1-cp312-cp312-win_amd64.whl` | 0.2 MiB | MIT-0 | `system/python312/Lib/site-packages` |
| FFmpeg 9.0.2 | `ffmpeg-9.0.2-full_build.zip`<br><sub>GyanD/codexffmpeg</sub> | 245.8 MiB | GPL-3.0（完整版构建） | `system/media/bin` |
| Tela 0.5.25 | `tela-windows-x86_64-cu134.zip`<br><sub>sfumato-ai/tela</sub> | 460.2 MiB | BUSL-1.1 | `system/tela/0.5.25` |
| stable-diffusion.cpp `da36a8e` | `sd-master-da36a8e-bin-win-cuda12-x64.zip`<br><sub>leejet/stable-diffusion.cpp</sub> | 423.4 MiB | MIT | `system/still/da36a8e` |
| CUDA 运行库 | `cudart-sd-bin-win-cu12-x64.zip`<br><sub>leejet/stable-diffusion.cpp</sub> | 537.3 MiB | NVIDIA CUDA 运行库（随 stable-diffusion.cpp 发布包分发） | `system/still/da36a8e` |
| **合计** | | **1.80 GiB** | | |

FFmpeg 取自 `GyanD/codexffmpeg` 的 Windows 构建，不是 FFmpeg 项目自己发布的二进制；安装器只留 `ffmpeg.exe` 和 `ffprobe.exe`。

Tela 的许可是 BUSL-1.1。登记表里记的条件是：免费的生产使用只限个人非商业用途，或者个人、法人连同关联方合并计算的 Total Finances 低于 100 万美元。Total Finances 取三个数里最高的一个：近 12 个月营收、累计外部融资、年度运营预算。不许替达到门槛又没有商业许可的第三方做生产或托管，不许把它当通用推理接口对外提供。4 年后转 Apache-2.0。以它的许可原文为准。

Blender 和 OpenFilm 不由安装器装。用到 3D 预演、3D 渲染和歌词动效的时候，照 [手册 10](system/skills/live-action-mv/manuals/10-blender-stage.md) 和 [手册 09](system/skills/live-action-mv/manuals/09-motion-graphics.md) 自己装到工作区里。

## 7. 换一个模型

每个位置都能换。规矩只有一条：先登记，再试拍，你点头了才转正。

1. **先列清单，等你点头再下载。** 文件名、来源、大小、许可，一样不少。
2. **放进候选区。** 候选权重放在 `var\bench\`，不放进生产目录。
3. **登记。** 在 [registry.json](system/config/registry.json) 里加一行，角色写 `candidate`：

   ```text
   "video.mycandidate": {
     "path": "var/bench/tela/diffusion_models/<文件名>.safetensors",
     "sha256": "<64 位十六进制>",
     "bytes": <字节数>,
     "source": "<仓库名>@<提交号>",
     "license": "<许可名>",
     "release_ok": "待核",
     "role": "candidate"
   }
   ```

4. **过兼容检查。** `.\LMV.cmd lint` 会对照 [compat.json](system/skills/live-action-mv/data/compat.json) 里的 9 条硬互斥和 5 条会静默失效的组合。
5. **试拍。** 候选只能在 `internal` 项目里技术试拍：先 `.\LMV.cmd show trial`，你在卡上点头以后才跑。试拍的产物永久标记为试拍，进不了成片。
6. **同条件对照。** 同一张定妆、同一段歌、同一个种子，新旧各跑一条，用 `.\LMV.cmd compare` 校验对照记录，然后并排给你看。
7. **你点头，才转正。** 把角色改成 `production`，更新 [models.lock.json](system/config/models.lock.json)。登记表在工具锁里，所以接着跑 `.\LMV.cmd evals` 和 `.\LMV.cmd show tools`，你在卡上点头以后，再把要用的镜头重出一遍。试拍的片子不转正。

被换下来的模型先改成 `isolated`，不直接删。删除要另列清单，等你点头。

**想让安装器也能装它**，在 [install/manifest.json](install/manifest.json) 的 `models` 里加一项。八个字段都要有：

| 字段 | 写什么 |
| :--- | :--- |
| `key` | 登记键，和 registry.json 里的那一行同名 |
| `use` | 一句话用途，安装时显示 |
| `group` | 许可组的 `id`，必须是 `license_groups` 里已有的；新许可就先在那里加一组 |
| `repo` | 来源仓库名，只用来显示 |
| `url` | `https://` 开头的下载地址，最好带提交号 |
| `bytes` | 字节数，正整数 |
| `sha256` | 64 位十六进制 |
| `path` | 落盘路径，相对工作区，不许出工作区 |

`key`、`bytes`、`sha256`、`path` 要和 registry.json 里那一行一致；对不上，安装器在下载那一项之前就停下。安装清单写得不合规矩（地址不是 https、路径想出工作区、许可组不存在、文件名重复），安装器在动手之前就停下，退出码 2。

加完跑一次 `install.cmd -CheckUrls`。它对每个地址只取 1 个字节，核对服务器报的大小，不核对内容；内容的 SHA-256 要到真下载的时候才核。

## 8. 登记过的候选

[models.lock.json](system/config/models.lock.json) 里留着试过和打算试的候选，方便看一个候选的记录长什么样。它们都不在安装清单里。

| 键 | 来源 | 大小 | 状态 | 用途 |
| :--- | :--- | ---: | :--- | :--- |
| `video.v3` | DataifyResearch/Minimax-h3_Singularity_V3 | 19.53 GiB | 试过，已退役 | 实验 V-BO |
| `text.qwen3vl32b_nvfp4` | Comfy-Org/MiniMax-H3 | 14.61 GiB | 没装 | 实验 V1：官方 32B 文本编码器对现用 8B 加 Plato Key |
| `video.vae_fp16` | 待核 | 4.85 GiB | 没装 | 实验 V4：视频 VAE FP16 对现用视频 VAE |
| `up.relayvsr_x2` | Comfy-Org/RelayVSR | 4.81 GiB | 没装 | 实验 V8：长镜头 RelayVSR ×2 放大主模型 |
| `image.h3_w4a8` | Comfy-Org/MiniMax-H3-Image | 11.69 GiB | 没装 | 实验 I15：H3-Image 主模型，重出用户喜欢的旧图 |
| `text.clipproj_8b` | NicoLab28/ClipProj-MiniMax-H3 | 40.0 MiB | 没装 | 实验 I15：8B 文本编码器转换文件 |
| `image.outfit_swap` | ausboss/Qwen-Image-2.1-Outfit-Swap-Consistency-LoRA | 152.1 MiB | 没装 | 实验 I10：换装适配器 |
| `image.ostris_vae` | ostris/ostris_h3_image_vae | 1.09 GiB | 没装 | 实验 I6：Ostris VAE 对官方 VAE |
| `up.relayvsr_x2.vae` | Comfy-Org/RelayVSR | 121.8 MiB | 没装 | 实验 V8：RelayVSR ×2 配套 VAE |
| `image.h3_vae_fp16` | Comfy-Org/MiniMax-H3-Image | 1.09 GiB | 没装 | 实验 I15：H3-Image 配套 VAE |

---

<sub>独立开发的工作流，与 Tela（sfumato-ai）、MiniMax、Qwen、Pika 没有隶属或合作关系。模型和引擎的名字属于各自的权利人。 <a href="NOTICE.md">版权与许可</a></sub>
