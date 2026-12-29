# 版权、许可和致谢

这一页讲三件事：这个仓库里有什么、没有什么；用到的别人的东西各是什么许可；名字和人物的边界。它是工程上的说明，不是法律意见。

## 一、仓库里有什么，没有什么

**有：**

- 工作流的规则、九页关口、17 本手册、结构化数据、模板和测试（`system/skills/live-action-mv/`）；
- 40 个 Python 工具和 `LMV.cmd`（`system/tools/`）；
- 安装器、下载清单和安装器自测（`install/`、`install.cmd`）；
- 定妆结构控制的补丁和构建记录（`patches/`）；
- 官网和说明页用的图、动画、字体子集（`docs/`）。

**没有：**

- 任何模型权重。安装器从公开仓库下载，其中几项是第三方的转存或量化版，见第五节；
- 任何引擎的二进制文件、Python 运行库、wheel；
- 任何人物的图像、歌曲、歌词、项目文件和成片；
- 读话测试的题库和打分脚本，8.0 留下的样片账本：里面有我的真话和本机的内容；
- Tela 和 MiniMax-H3 官方文档的原文。`upstream/MANIFEST.json` 只记网址、字节数和 SHA-256。

## 二、这个仓库本身的许可

j0912hq7-Labs 仅将自己享有版权且可单独授权的原创部分按 [MIT 许可证](LICENSE) 发布，涵盖工作流规则、手册、数据、模板、工具、安装器、补丁、官网和动画中的原创内容。按 MIT 条款复用、修改、再分发或商用这些内容，无需另行征得我的同意。所有副本或实质性部分均须保留版权声明和许可声明。

第三方代码、模型及权重、字体及其子集和其他第三方材料仍按各自的许可和声明使用。MIT 授权不改变模型使用或输出发布的条件。

The [MIT licence](LICENSE) covers only original work owned and separately licensable by j0912hq7-Labs. Third-party materials retain their own terms and notices, including any conditions on model use and publication of outputs.

[MIT 라이선스](LICENSE)는 j0912hq7-Labs가 저작권을 보유하고 별도로 허가할 수 있는 창작물에만 적용됩니다. 모델 사용과 결과물 공개 조건을 포함한 제3자 자료의 기존 라이선스와 고지는 그대로 유지됩니다.

`patches/` 里有别人的代码和许可证原文，它们各有各的许可，见第四节。

## 三、我自己做的内容

- **规则、手册、数据和工具。** 由我和 AI 助手一起写成。失败库 `failures.jsonl` 和入选记录 `golden.jsonl` 里的“用户原话”是我本人的话，有几条只留大意，标着“公开版省略”。人名、歌名、项目名都换成了代号。
- **页面上的图。** SVG 里的文字是轮廓路径，不带字体文件。字形来自 Geist（Vercel，SIL Open Font License 1.1）和 Noto Sans SC、Noto Sans KR（SIL Open Font License 1.1）。官网的 `docs/fonts/` 带着这三种字体的子集，版权声明和许可全文在 [docs/fonts/OFL.txt](docs/fonts/OFL.txt)。
- **主视觉动画。** 九道金属门升起、官网里穿过九道门，这两段都是我为页面做的三维动画，用 Blender 渲染，不是工作流拍出来的画面，也没有用到任何生成模型。

## 四、`patches/` 里的第三方代码

`patches/qwen21-union.patch` 是一份补丁：它改 stable-diffusion.cpp 的 8 个文件，另加 1 个新文件。补丁里带着被改文件的上下文行，那些行是 stable-diffusion.cpp 的代码。

| 部分 | 权利人 | 许可 | 原文 |
| :--- | :--- | :--- | :--- |
| 被改的 stable-diffusion.cpp 源文件 | leejet | MIT | `patches/stable-diffusion.cpp-LICENSE` |
| 构建时链接的 ggml | The ggml authors | MIT | `patches/ggml-LICENSE` |
| 补丁让引擎读的那份权重：Qwen-Image 2.1 Fun-ControlNet Union | Hangzhou Tongyi Laboratory Technology Co., Ltd. | Qwen Research License Agreement，只许研究和评估 | `patches/PAI-Fun-LICENSE` |
| 补丁里我原创且可单独授权的改动 | j0912hq7-Labs | MIT | [LICENSE](LICENSE) |

几点说清楚：

- 这个仓库不带那份权重，也不带 Qwen 或 PAI 的任何文件。`PAI-Fun-LICENSE` 放在这里，是因为补丁的用处就是读那份权重，用它的人需要先看到协议。
- 构建记录 `build-info.json` 里记了一个 DiffSynth 的提交号，那是写补丁时对照的参考实现。
- 补丁中的上游代码和上下文行保留原许可及版权声明。使用补丁读取模型权重时，仍须遵守权重的许可。

Qwen Research License Agreement 第 3 条要求的声明：

> Qwen is licensed under the Qwen RESEARCH LICENSE AGREEMENT, Copyright (c) 2026 Hangzhou Tongyi Laboratory Technology Co., Ltd. All Rights Reserved.

## 五、安装器替你下载的东西

这些都不在仓库里。安装器从下面的公开地址取，每个文件核对哈希。完整的地址、字节数和哈希在 [install/manifest.json](install/manifest.json)。

地址是公开的，但不都是权利人自己发布的包。下面几项是第三方的转存、重新打包或构建，用之前请知道：

- **Qwen-Image 2.1 主模型**取自 `chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized`。这是第三方做的量化版，仓库名里带“Uncensored”，不是 Qwen 官方发布的文件。
- **buffalo_l 的两颗模型**取自 `immich-app/buffalo_l`，是 InsightFace 模型的转存。
- **MiniMax-H3 的主模型、控制、两颗 VAE 和 Pika 6 步 LoRA**取自 `Comfy-Org/MiniMax-H3`；**Qwen 的原版 VAE 和 8B 文字编码器**取自 `Comfy-Org/Qwen-Image-2.1`。两处都是 Comfy-Org 重新打包、量化过的文件。
- **质感修正 VAE**（`madebyollin`）、**8 步加速 LoRA**（`lightx2v`）、**H3 潜空间放大模型**（`LBH-123-AI`）是各自作者的作品，不是 MiniMax 或 Qwen 官方的。
- **FFmpeg** 取自 `GyanD/codexffmpeg` 的 Windows 构建，不是 FFmpeg 项目自己发布的二进制。
- **CUDA 运行库**取自 stable-diffusion.cpp 的发布页。

想换成你信得过的来源，改 [install/manifest.json](install/manifest.json) 里那一项的地址；字节数和 SHA-256 对不上，安装器不会装。

**运行环境和引擎**

| 组件 | 版本 | 来源 | 许可 |
| :--- | :--- | :--- | :--- |
| Python | 3.12.10 | nuget.org 上的官方包 | PSF-2.0 |
| Tela | 0.5.25 | sfumato-ai/tela 的 Release | BUSL-1.1，条件见表下 |
| stable-diffusion.cpp | `da36a8e` | leejet/stable-diffusion.cpp 的 Release | MIT |
| CUDA 运行库 | 随 stable-diffusion.cpp 发布包 | 同上 | NVIDIA 的再分发条款 |
| FFmpeg | 9.0.2，完整版构建 | GyanD/codexffmpeg 的 Release | GPL-3.0 |

Tela 的 BUSL-1.1，登记表里记的条件是：免费的生产使用只限个人非商业用途，或者个人、法人连同关联方合并计算的 Total Finances 低于 100 万美元。Total Finances 取三个数里最高的一个：近 12 个月营收、累计外部融资、年度运营预算。不许替达到门槛又没有商业许可的第三方做生产或托管，不许把它当通用推理接口对外提供。4 年后转 Apache-2.0。以它的许可原文为准。

**质检库，20 个 wheel，都来自 PyPI**

19 个解到 `system/qc/lib312`，`cffi` 解到 Python 自己的 `site-packages`。许可一栏照各包自带的元数据写。

| 包 | 版本 | 许可 |
| :--- | :--- | :--- |
| numpy | 2.5.5 | BSD-3-Clause 等 |
| opencv-contrib-python-headless | 5.1.0.95 | Apache-2.0 |
| onnxruntime | 1.32.0 | MIT |
| mediapipe | 1.5.0 | Apache-2.0 |
| pillow | 13.0.0 | MIT-CMU |
| matplotlib | 3.11.2 | Matplotlib 许可（基于 PSF） |
| av | 19.1.0 | BSD-3-Clause |
| sounddevice | 0.5.6 | MIT |
| fonttools | 4.69.1 | MIT |
| absl-py | 2.5.1 | Apache-2.0 |
| contourpy | 1.4.0 | BSD-3-Clause |
| cycler | 0.12.1 | BSD-3-Clause |
| flatbuffers | 26.12.11 | Apache-2.0 |
| kiwisolver | 1.5.1 | BSD-3-Clause |
| packaging | 26.4 | Apache-2.0 或 BSD-2-Clause |
| protobuf | 7.37.1 | BSD-3-Clause |
| pyparsing | 3.3.4 | MIT |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| six | 1.17.0 | MIT |
| cffi | 2.1.1 | MIT-0 |

FFmpeg 的完整版构建是 GPL-3.0。工作流只把它当独立程序调用，不和它链接。

**模型**

20 个模型分六个许可组，逐个列在 [MODELS.md](MODELS.md)。其中：

- **MiniMax-H3 相关的 8 个模型**受 MiniMax H3 Community License 约束，状态“待核”。登记表里记的条件是：
  - 正文第 I.5、V.4 条把欧盟、英国、韩国、美国排除在外，本地运行和展示输出也算；
  - 商用产品或服务年营收超过 2,000 万美元，要事先拿到书面授权（IV.1）；
  - 输出不许拿去训练或改进别的 AI 模型（V.3）；
  - 公开发布要清晰、显著地标明是 AI 生成（附件 A.12）。
- **Qwen-Image 2.1 相关的模型**受 Qwen Research License Agreement 约束，只许研究和评估。公开发布一支片子，不收钱也不在写明的授权范围里。
- **buffalo_l 的两颗模型**受 InsightFace 预训练模型许可约束，只许非商用研究。
- **AuraFace、AnyFlow2-H3、H3 潜空间放大模型**的上游页面标的是 Apache-2.0，登记为“可”。后两个是给 MiniMax-H3 用的附属权重：它们和 H3 底模一起跑出来的画面，仍然受 H3 底模的许可约束。
- **其余几项**的许可我还没逐字核完，状态“待核”。8B 文字编码器在安装器里归在 Qwen Research License 那一组问你，登记表里它的状态是“待核”。

`release` 闸门只管一件事：片子要给别人看的时候，来源链里有“待核”或“不可”就不送显卡。它不替你判断别的。只给自己看的 `internal` 项目同样受上面每一份许可约束：地域限制、只许研究或评估、只许非商用，都照样算数，程序不拦，也不代表许可允许。能不能用、能用在哪，以各自的许可原文为准。

## 六、不由安装器装、你自己决定装不装的

| 软件 | 用在哪 | 说明 |
| :--- | :--- | :--- |
| Blender | 白模预演、3D 渲染 | GPL。工作流只把它当独立程序调用 |
| OpenFilm | 歌词动效和标题 | 只出透明的字和图形 |
| After Effects | 可选的图形制作 | Adobe 的商业软件。工作流要求先过正版和数字签名检查，没过不用 |

## 七、名字

九闸 NineGates 是我独立开发的工作流，与下面这些名字的权利人没有隶属、合作或背书关系。提到它们只是为了说明这套工作流接的是什么。

Tela（sfumato-ai）、MiniMax 和 MiniMax-H3、Qwen 和 Qwen-Image、Pika、AuraFace（fal）、InsightFace、MediaPipe（Google）、NVIDIA 和 CUDA、FFmpeg、Blender、OpenFilm、Adobe After Effects、Claude 和 Claude Code（Anthropic）、Codex（OpenAI）、Antigravity（Google）、Hugging Face、GitHub。

## 八、人物

- 仓库里不带任何人的肖像，也不带角色母图。示例编号 `CHR-A01` 只是一个空位。
- 角色只能是你自己创作的成年虚拟人物，或者本人书面同意的成年人。登记角色的时候，程序会要你明确确认这一点。
- 不要用它去模仿不同意的真人。做出来的片子怎么用、发到哪里，由你负责，也要守你所在地区关于合成内容标识的规定。

---

<sub>有哪里写得不对，或者你是权利人、希望我改动，来 <a href="https://github.com/j0912hq7-Labs/NineGates-MV-Workflow-on-Tela/issues/new/choose">Issues</a> 告诉我。</sub>
