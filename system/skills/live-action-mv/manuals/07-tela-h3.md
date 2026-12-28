# 手册 07 · 原生 Tela + 单颗 H3 视频与真歌口型

## 什么时候读 / 读完产出什么

- **什么时候读**：想知道视频档位要多久、占多少内存；查 Tela 0.5.25 哪些参数不能一起用；切干声、查口型写法；做技术试拍或看 V1–V16 实验时。
- **读完产出什么**：知道单子里该选哪一档、这一镜大概跑多久、哪些参数会报错或悄悄失效，以及试拍要写什么参数。
- **这本只放资料和实测数。** 做视频的步骤见 [6-clips.md](../stages/6-clips.md)。正式出片的命令行和提示词由 `video S02` 照单子写，下面的命令模板只用来看参数和查日志。试拍写 `.\LMV.cmd trial video 作业名 --photo 出图作业 --prompt "英文，她做什么"`；要对口型，再加 `--song 声音作业`，`--prompt` 换成写全六段的 `.txt`（见 [16](16-prompting.md)）。
- **一起读**：表演 [05-performance.md](05-performance.md)，提示词 [16-prompting.md](16-prompting.md)，机器量的数 [14-review-gates.md](14-review-gates.md)。
- **覆盖矩阵行号**：**#15**（视频生成）、**#16**（口型）、**#39**（干声分离、逐镜切音频）。

---

## 1. 引擎、单颗常驻 H3、许可与 V-BO 公平赛（覆盖 #15）

1. 【事实】本机唯一视频引擎：`system\tela\0.5.25\bin\tela.exe`（`cu134`，tag `864dd15`，`RTX 5080 sm_120 15.9 GiB`）。0.5.25 之后上游未发版提交（`#476` 局部音频窗配双采、`--stop-preview`、`:sampler=`、`tela pull`）本机二进制不存在，严禁写入命令行。升级不自编源码，装独立版本目录并过 R-T1（`Duty100`）回归后才改登记表（见 [17-maintenance.md](17-maintenance.md)）。
2. 【硬门禁】许可边界：
   - **Tela BUSL-1.1**（不含第三方权重，4 年转 Apache-2.0）：免费生产限个人非商用，或合并全部关联方后 **Total Finances < 100 万美元**（取近 12 个月/最近财年总营收、累计外部融资、年度运营预算三者最高）。禁替 `≥ 100 万美元` 无商业授权第三方代工托管，禁对外提供通用推理 API；60 天宽限期仅限原本合法免费途中越线者。
   - **MiniMax H3 社区许可**：排除**欧盟、英国、韩国、美国**（排除地本地试跑亦违规，须填官方申请表；非排除地发全球 YouTube 须核豁免口径并标 AI 生成，见 [12-finish-delivery.md](12-finish-delivery.md)）；输出严禁训练或改进其他 AI 模型。
3. 【硬门禁】生产只留一颗常驻底模：`video.h3`（`minimax_h3_ref2va_pruned_int8_convrot.safetensors`，20.97 GB）。禁启动 ComfyUI，禁引入 LatentSync/MuseTalk 等第二视频模型，禁下 NSFW/FL2VA 嫁接或焊死双 Turbo 的社区盘（Sulphur-3、CleanTie、Singularity v1.3/V2 等）。
   - 【事实】BF16 不留；NVFP4 仅作提速档候选（V9，`--quant dit=nvfp4a8` 自动校准或 `tela quantize` 烘焙，PSNR 24.67–25.43 dB，禁 ControlNet，LoRA 用 `:branch`）；唯一复赛挑战者为 **Singularity V3**（DataifyResearch rev `84f681f`，`20,967,647,456` B，sha256 `3aa181e6…`），2026-12-23 查过：盘上没有它，要赛得重新下载。
4. 【经验规则】底模公平赛（`V-BO`）怎么比才公平（全程走技术试拍）：
   - **前置**：① 特写、中景、全身各有一张用户选过的定妆，两颗底模用同一张图；② V1（编码器）、V2（步数/shift/起算尺寸）、V3（Spark）已有结论；③ V3 权重重新下载、登记到竞标隔离区。
   - **赛制**：同首真歌 3 段各 `107` 帧（V16 测过后可用 `141`）：`S1` 主歌特写口型、`S2` 副歌中景动作、`S3` 全身/舞蹈。**正赛**：16 步 euler、cfg 1、`12/3`、`12+4` 双采 `1920×1088`、`--lora none`、缓存全关、`--gpu-limit 100%`、每段 3 种子 = `18` 条（配对命令仅 `--checkpoint` 与 `-o` 不同）。**复赛**：若 P5 赢家非 16 步 12+4（如 25 步 `6/3` 20+5），各加跑每段 1 种子 = `6` 条。批次按 `A-B-B-A` 排，每批首条热身丢弃，速度比稳定中位数（≥3 条）。
   - **记什么**：双人脸模型分景别中位/p10/最差帧/最长连续低分段、逐字唇开合与跳变、闪烁与关键点抖动、皮肤过曝与 2/4/8px FFT、DiT 秒数与 `nvidia-smi` 1s 峰值显存。
   - **怎么定**：打乱编号，用户按“像不像 CHR-A01、口型、动作自然、皮肤与光、总体”五项盲评，记进 `review.csv`，按总分定；打平就留官方底模。机器分只提醒：正脸 `eye_px ≥ 80` 段 3 种子有 2 个低于 `0.45`，或两模型都低 `≥ 0.03`，标出来给他看。

---

## 2. T0–T6 档位矩阵与 A1–A9 命令模板（覆盖 #15）

1. 【硬门禁】档位硬规则（T5 独立二趟除外）：① 一镜一档，T0 只给试拍看机位和节奏；② 显式 `--checkpoint`，`--lora none` 或最多 **1 颗**加速 LoRA（必 `--cfg 1`，禁叠两颗）；③ 双采必满足 `--steps == S1+S2`（16 步 `12+4`、8 步 `6+2`、6 步 `4+2`，4 步档禁双采）；④ 宽高必整除 `32`（`1920×1088` 居中裁上下各 4 行得 `1920×1080`），母版锁 `--crf 12 --pix-fmt yuv444p`，`--prompt @文件`，`plan.json` 写全显式参数。
   - 没过 `V6/V7/V8/V16` 的能力（`T1` 当默认、`T5` 补脸、`T6` 长镜、`124/141/192` 帧双采）都没有本机实测，别对用户保证效果，要直说缺哪项实测。

| 档位 | 用途 / 交付 | 参数组合 | 107 帧实测 / 状态 |
|---|---|---|---|
| **T0 预演** | 试机位节奏（只做试拍） | `pika6`：LCM 6 步 + 7 节点 knots（`1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0`）+ `4+2` 双采；或 `any4`：euler 4 步 + 5 节点 knots（`1.0,0.968944,0.905660,0.705882,0.0`）`960×544` 直出（`lite4`/`speed.r4` 已拦截隔离） | `103.7 s` / `40.3 s` |
| **T1 日产** | 中景、过场（可交付） | `light8`：euler 8 步 + 9 节点 knots（`1.0,0.976744,0.947368,0.909091,0.857143,0.782609,0.666667,0.461538,0.0`）+ `--shift 6/3` + `6+2` 双采；或 `turbo8`（`speed.hd8`）：euler 8 步 + `--shift 12/3` + `6+2` 双采 | `119.2 s` / `121.5 s`；V6 验证前不当默认 |
| **T2 母版** | 主唱特写、关键镜（**默认**） | `base16`：euler 16 步、`--cfg 1`、`--shift 12/3`、`12+4` 双采 `1920×1088` | `202.0 s`，`8.33 GiB` |
| **T2′ 候选** | 母版升级候选 | `base25`：euler 25 步、`--cfg 1`、`--shift 6/3`（比 `12/3`）、`20+5` 双采 | ~`280–300 s`（V2） |
| **T3 英雄镜** | 单段直出禁分窗 | `base25` 单段直出，先比纯 `cfg 4.5` vs `cfg 1`；赢再逐项加负面词、`--guidance zero-star,tcfg,norm=1.0`、`--slg` | H3 已 CFG 蒸馏，V5 盲评不赢即删此档 |
| **T4 超采** | 全身、远景增眼距 | `base16` 起算 `1152×672` → `12+4` 双采 `2304×1344` → 裁 `2304×1296` → Lanczos `1920×1080` | `371.8 s`，`11.36 GiB`（见手册 13） |
| **T5 补脸** | 远景小脸/下半脸返工 | 独立二趟：`--canvas` + `--mask face.mp4:grow=8:feather=12` + `--facefix` + `--denoise 0.55–0.65`（并集外框 `≤ 35%`） | 待 V7（见 A5 与手册 13） |
| **T6 长镜** | `> 107` 帧连续长镜 | ① `960×544` 直出 + `relayvsr:x2`（注意 Windows #485）；② Refine `:x2:denoise=0.4–0.5` + 分窗（`cfg 1`，多步用 `--window-blend pin`）；③ TaoMate-RefVSR（待下） | 待 V8（见手册 13） |

2. 【事实】`--knots` 会覆盖 `--shift` 斜杠前的视频噪点表（`light8` 现用 9 节点表即 shift 6 的 8 步表，`6/3` 借自 FL2V v1.0）；故 V6 测 `light8` 的 `12/3` 必须**删 `--knots` 改 `--steps 8 --shift 12/3`**。

```text
# A1 现行母版 T2 基准命令（带 knots 档用 --knots 代 --steps；INT8 加速 LoRA 写 --lora <文件>:1.0:fold）：
tela render --models <LMV>\assets\models\tela --offline --preview off --preload-codecs off
  --gpu-limit 100% --vram-budget 8gb --ram-budget 28gb --spill-dir <LMV>\var\spill
  --checkpoint minimax_h3_ref2va_pruned_int8_convrot.safetensors --quant dit=int8 --quant text=int8
  --text-encoder qwen3vl_8b_int8_convrot.safetensors --plato-key qwen3vl_8b_to_h3_32b_ridge.safetensors
  --quant vae-video-dec=int8 --video-vae <视频VAE> --video-vae-decode <视频VAE> --audio-vae <音频VAE>
  --metadata sidecar --seed 138021 --ref look.png:match --first-frame look.png --audio drive.wav
  --size 960x544 --frames 107 --prompt @hook.txt --crf 12 --pix-fmt yuv444p
  --spectral off --spark off --ref-cache off --step-cache off --lora none --sampler euler --cfg 1 --shift 12/3 --steps 16
  --latent-upscaler minimax_h3_latent_upscaler_3d_conv_v1_fp16.safetensors:12+4:size=1920x1088 -o raw.mp4

# A5（T5 / V7 远景补脸独立第二趟，公共参数同 A1；禁首尾帧/pins/双采/spectral/ControlNet/remake，默认不写 --size/--frames，仍糊才加 --size 0.50mp）：
tela render --checkpoint minimax_h3_ref2va_pruned_int8_convrot.safetensors --quant dit=int8 --quant text=int8
  --canvas shot.mp4 --mask face_track.mp4:grow=8:feather=12 --facefix --denoise 0.65
  --ref CANON-HEAD-FLAT.png:max --audio drive.wav --prompt @face.txt -o shot_facefix.mp4
```

- 【事实】**A2–A9 相对 A1 变更**：**A2（V1）** 换 `--text-encoder qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors --quant text=nvfp4a8` 去 `--plato-key`；**A3（V2）** 先比 `--shift 6/3`，再用胜者改 `--steps 25` + `:20+5:size=1920x1088`；**A4（V3）** `--spark on`；**A5（V7）** 见上；**A6（V9）** `--quant dit=nvfp4a8`（或 `tela quantize --format nvfp4 --in <INT8> -o <出>`），禁 ControlNet，LoRA 用 `:branch`；**A7（V12）** 先 `tela refmod --models <目录> --ref CANON-HEAD-FLAT.png:1mp --concept character --retention fully_preserved --description "<描述>" -o chr_a01_canon`，渲染删 `--ref` 改 `--refmod chr_a01_canon:1.0`；**A8（V13 乙/丙）** `--audio drive.wav` 改 `--ref drive.wav --audio forced`；**A9（V16）** `--frames` 取 `124 / 141 / 192` 并重切 `drive.wav` 查日志是否自动分窗。

---

## 3. Tela 0.5.25 完整兼容矩阵（覆盖 #15）

### 3.1 九条硬互斥（直接报错，`lint` 必拦）

1. 【硬门禁】**潜空间放大器任何模式**（双采 `:S1+S2`、Refine `:denoise`、纯 `:x2`、TaoMate）：禁配像素 `--upscaler`、`--stop-after-step`、`--resume-step`、`--remake`、`--audio START-END`（0.5.25 `upscale.cpp:279` 报错，双采只能喂整段等长 `drive.wav`）、`--facefix`；`--extend` 仅限 `:soft`。
2. 【硬门禁】**双采额外互斥**：禁 `--denoise < 1`、`--window-frames > 0`（含自动分窗）、`--steps != S1+S2`、TaoMate。
3. 【硬门禁】**ControlNet**：禁双采与 Refine（仅能纯 `:x2` 但实测 `r50` 跌至 `0.639`，56 帧自动分窗报错）；禁分窗、`--step-cache`、`--reuse`、`--ref-cache`、`--ref-tokens pcrg`、CodecOPSD `:ref`、`--canvas`/`--mask`/`--facefix`、`--capture-hessians`；只认 INT8/BF16。
4. 【硬门禁】**分窗**：禁 `--cfg > 1`、有关键帧时 `--keyframe-until > 0`、codec/pcrg、`--ref-mask`、`--dwd-adapter`、`--guidance`、`--slg`；多步采样器（`res_multistep/er_sde/dpmpp_2m/dpmpp_2m_sde/dpmpp_3m_sde`）禁 `average`/`warmup`，必改 `--window-blend pin`。
5. 【硬门禁】**Spectral**：与分窗/remake/dub/extend/guidance/slg/diff-diffusion/canvas/mask/facefix/ControlNet/潜空间放大器/`keyframe-until>0`/`denoise<1`/stop-resume 全互斥，限 5 种采样器且有 `#468` 条纹重影并更慢，**生产禁用**。
6. 【硬门禁】**`--facefix`**：必带 `--canvas` + `--mask`，禁 `--remake`、首尾帧、`--pins`。
7. 【硬门禁】**`--audio forced`**：无声输入或 `≥ 2` 条独立音频参考报错。
8. 【硬门禁】**NVFP4 / INT4**：禁 ControlNet；LoRA 必 `:branch`（`:fold` 仅 INT8/BF16）。
9. 【硬门禁】**尺寸**：宽高必为 `32` 倍数。

### 3.2 五类静默失效（不报错但自动关闭）

1. 【事实】**LiteCa**：步数 `< 10`、开 spectral/slg、生效 `keyframe-until`、`res_2s`/随机采样、`dwd-adapter`、`stop-after-step`、ControlNet、局部遮罩时自动关；**双采两段均失效**（首段内部 `stop_after_step=S1`，次段 4–5 步 `< 10`）；生效时反关 `ref-cache` 与 `reuse`。
2. 【事实】**分窗**：自动关 `--ref-cache` 与 `--step-cache`。
3. 【硬门禁】**非 `17k+5` 帧数**：Tela 静默向上取整（如 `20 → 22` 帧），送卡前必须由 `lint` 硬拦非 `17k+5` 帧数。
4. 【事实】**Spark**：`< 12,288` 行退回稠密；配 TaoMate 自动 `--spark-warmup 0`。
5. 【事实】**`res_2s`**：自动关整步跳过式 `--step-cache tea/taylor`。

### 3.3 四模式兼容网格（`✅` 支持 ｜ `❌` 报错 ｜ `⚠️` 静默失效 ｜ `？` 没测过）

| 功能 | 单段直出 | 双采 `:S1+S2` | Refine `:x2:denoise` | 分窗 | 备注 |
|---|---|---|---|---|---|
| 底模 25–32 步 euler cfg 1 | ✅ | ✅ | ✅ | ✅ | shift `12/3` vs `6/3`（V2） |
| 加速 LoRA（4/6/8 步） | ✅ | 6/8 步 ✅；4 步 ❌ | ✅ | ✅（≤4 步加 `--spark-reblock-reuse off`） | 必 `cfg 1`，禁叠两颗 |
| `--first-frame` | ✅ | ✅【实测】 | ？ | ✅（`--keyframe-until 0`） | `--facefix` 禁带 |
| `cfg>1` + `--prompt-neg` + `--guidance` | ✅ | ？ | ？ | ❌ | 耗时翻倍（V5） |
| `--slg` | ✅（cfg 1 亦可） | ？ | ？ | ❌ | 关 LiteCa，禁配 Spectral |
| `LiteCa` | ✅（≥10 步确定性） | ⚠️ 两段均失效 | ？（首段 ≥10 步未测） | ⚠️ | 仅单段 ≥10 步生效 |
| `ControlNet` | ✅（缓存全关） | ❌ | ❌（纯 `:x2` 掉脸） | ❌ | 实测 `r50=0.639` |
| `Spark` | ✅ | ✅ | ✅ | ✅ | 生产尺寸待 V3 |
| `Spectral` | ✅（限 5 采样器） | ❌ | ❌ | ❌ | 禁用 |
| DnA `--ref-cache` | ✅ | ？ | ？ | ⚠️ 自动关 | **人物镜禁用**（`r50=0.605`） |
| `--audio START-END` | ✅ | ❌ | ❌ | ✅ | 0.5.25 潜空间放大全拒 |
| `--facefix` | 独立二趟 ✅ | ❌ | ❌ | ？ | 必配 `canvas+mask` |

- 【经验规则】`？` 格没人测过，先走技术试拍，测完把结果写进 `compat.json` 再说能用；未来若训 H3 视频角色 LoRA（3.5.4），禁叠 4–6 步蒸馏 LoRA，仅在 T2/T2′ 从权重 `0.5` 起测。

---

## 4. 真歌干声口型、剪辑时钟与参考传法（覆盖 #16、#39）

1. 【事实】H3 音频为单路立体声 `32 kHz` 潜变量，每 `800` 采样（`25 ms`）一步（`40 Hz`），无口型滑块；`音频步数 = 帧数 × 5 / 3`（`90/141/192` 为整数，`107/124` 非整数，每条必跑波形互相关核音画）。单镜上限 `226` 帧。
2. 【硬门禁】剪辑时钟与 `drive.wav` 切分（#39）：
   - 分镜按 `48 kHz` 母带采样点（每帧 `2,000` 采样）定剪辑入出点；生成向外加片头 `12–24` 帧、片尾 `6–12` 帧把手，取下一个 `17k+5` 帧数（合法 `39–226`：`39` 仅冒烟，短镜 `56/73/90`，**默认 `107`**，`124/141/192` 待 V16 解冻）。
   - 用无串音干声（本机 `kimmel_unwa_ft2_bleedless` 分离，**必人工听间奏**防鼓点/和声串音致嘴乱动；间奏填 `0` 值数字采样静音，禁填零潜变量），按 `起点采样 = 入点采样 - 片头把手帧 × 2000` 切出后转 `drive.wav`（`32 kHz` 立体声 `PCM16`，**采样数 `= round(帧数 × 32000 / 24)`，误差 `≤ 1` 采样**）；另切 `48 kHz PCM24` `mix.wav` 仅单条试听，成片裁把手后只回铺一次母带。
   - 日志 `audio_refs count=1 mode=forced` 出现次数必须等于采样阶段数（单段 `1`，双采 `2`），否则判失败。
3. 【硬门禁】`<Audio 1>` 标签规则与甲/乙/丙口型写法（`--audio <path>` 与 `--canvas` **不生成**标签，仅 `--ref` 生成标签；词参必须自洽）：
   - **甲**：`--audio drive.wav` → 提示词**严禁写 `<Audio 1>`**，直写唇与歌声同步及闭唇/开口/换气动作。
   - **乙**：`--ref drive.wav --audio forced` → 写跟 `<Audio 1>` 对口型，不写 `(S1)` 与 `<d>`。
   - **丙（官方基准）**：`--ref drive.wav --audio forced` → 标 `<Audio 1>: fully_copy`，正文写 `<Subject 1> (S1)` + `<d>[Korean] 逐字锁定原词</d>`（V13 胜负未定前不动旧工程提示词）。
4. 【经验规则】单句成镜、正脸起唱、间奏嘴边不放麦，口型镜 `eye_px ≥ 80`。
   - 原因句：`107` 帧去把手净剩 `71–89` 帧（`3.0–3.7 s`），长句在换气处拆两镜最稳；整镜侧脸唱无实测且身份分失效。
   - 判例：F9（错带歌头音频无人听入片）；F10（起音包络把 22.9 s 误判 0.18 s）；F11（盲信 SyncNet 阈值）。
   - 自检问题：是否已用**波形互相关**验准唱句，并原速人审了全部闭唇音（韩 `ㅁ/ㅂ/ㅍ/ㅃ`，中英 `b/p/m`，`±42 ms` 即 1 帧）？
   - 失效条件：V16 解冻长帧且实测稳定，或侧脸唱已经技术试拍、用户看过说行时。
5. 【经验规则】口型返修与参考分离：整体错，换种子；唱错句，重切 `drive.wav`。只补下半脸这条路（同段 `drive.wav` + `--canvas 成片 --mask 下半脸.mp4 --denoise 0.65`，位移小加 `--facefix`；`--dub` 与 canvas/mask/facefix/放大器全互斥）V7 没测过，只能技术试拍。交付转码后重测音画偏移。
   - `--first-frame` 不产生 `<Picture K>`。V12 要对比：① 定妆兼 `--ref`；② `--ref HEAD-FLAT` + `--first-frame 定妆`（或 `--ref HEAD-FLAT --ref 定妆 --pins none,0` 分占 `<Picture 1/2>`）；③ 面积归一化 `RefMod`（A7）。
6. 【实测】DEMO 用过、质感被夸的那套（2026-12-23 读 `plan.json`）：S02 两条、S13 三条全是 `base16` + `12+4` 双采、不挂 LoRA、`:match`、口型**丙**写法、种子 `138021/138022`、`56` 或 `107` 帧。乙和丙没有做过配对比较，不能说丙更好。
7. 【事实】Tela 0.5.25 支持首帧之外再给几张图片参考：`--ref` 可以重复，能和 `--first-frame` 同用，上游没写图片张数上限；同一个 `<Subject 1>` 可以由几张 `<Picture K>` 一起定义，要写清每张管什么（`upstream\cli_v0525.md`、`upstream\h3_ref_prompt.md`）。
   - 【实测】到 2026-12-23，本机没有一条视频用过两张以上图片参考。加正脸、侧脸到底有没有用、会不会让动作变僵，都没测过。
   - 外部论文（测的不是 H3）：给 1、2、3 张不同角度的参考，身份分是 `0.444 / 0.502 / 0.504`，也提醒加图会让姿势粘在参考上（Mv²ID，arXiv 2603.21299，2026-03）。所以转头镜先加那一侧的一张，别一次塞满。

---

## 5. RTX 5080 16GB 性能边界与 V1–V16 实验表（覆盖 #15）

1. 【经验规则】独占卡锁 `--gpu-limit 100% --vram-budget 8gb --ram-budget 28gb`，母版锁 `libx264 crf 12 yuv444p` 并禁用 `attn=fp4` 与 `h264_nvenc`。
   - 原因句：`100%` 较 `65%` 位级相同快 100 s（302→202 s）；`10gb` 仅快 1.8 s 却使峰值涨至 `13.32 GiB` 且改哈希；`attn=fp4`（PSNR 23.10 dB）与 `nvenc` 仅限预演/日产候选。
   - 判例：`HookV3` 期间可用 RAM 曾跌至 `4.5 GB`；50 块中 8 块常驻 42 块流式（`cuda_graph=OFF`）伴 `cudaHostRegister_fallback`。
   - 自检问题：实验期是否用 `nvidia-smi` 1s 采样核峰值显存与温度，并确认系统盘 `≥ 4 GB`？
   - 失效条件：V11 实测 `12gb` 或调高 `H3_HOST_PIN_LIMIT_MB`（默认 ~32 GB）安全提速，或盲评证实提速量化无退化时。
2. 【实测】一条要多久（DEMO 正式作业，`base16`，2026-12-23 读 `run.json`，中位数）：

| 帧数 | 双采 `1920×1088` | 超采 T4 `2304×1344` |
|---|---|---|
| 56 | `109 s`（26 条，99–134） | `170 s`（1 条） |
| 73 | `140 s`（6 条） | `222 s`（2 条） |
| 107 | `203 s`（7 条，199–212） | `369 s`（2 条） |

3. 【实测】中途停掉多半是电脑内存不够，不是显存：程序在可用内存低于 `2,850 MiB` 时会停掉作业。DEMO 有 8 条这样停的（开工 `33–169` 秒），停下时剩 `2,093–2,831 MiB`，原样重跑就过。跑完的 44 条里，最低剩 `2,964 MiB`。T4 超采开工前等可用内存到 `25.5 GB`（`F59`）。
4. 【事实】脸在画面里占多高，决定模型有没有地方画脸：H3 一个画面单元等于 `32` 像素（VAE 16 倍，再 2×2 合并；官方仓库 README）。按 DEMO 成片实测脸高换算第一段：

| 镜 | 脸高占画面 | 第一段约几格高 | 用户怎么说 |
|---|---|---|---|
| S01 / S12 | `6%–7%` | `1.0–1.4` | 否 |
| S14（T4 起算） | `9%` | `1.9` | 否 |
| S13 | `35%` | `5.9` | 夸过质感 |
| S02 | `50%` | `8.5` | 夸过质感 |

   S17、S18 也有 `33%–35%`，照样被否，所以脸够大只是前提。全身站姿的脸高几乎都在 `10%` 以下：全身镜不要指望认脸，要认脸就把机位推近。
5. 【事实】V1 要用的官方 32B 编码器 2026-12-23 不在 `assets\models\tela\text_encoders`，做 V1 前先找到它。
6. 【事实】视频实验 `V1–V16`（单因素配对、≥3 种子、盲评）：**V1** 8B+Plato vs 32B NVFP4-AWQ（先冒烟防黑帧）；**V2** ①`12/3` vs `6/3` → ②16步12+4 vs 25步20+5 → ③短边544/672/768；**V3** Spark 开关；**V4** 视频 VAE 解码 int8 vs fp16 及 `--swiglu-quant off`；**V5** `1280×704` 直出 cfg 4.5 vs 1（赢再加负面词/guidance/slg/双采）；**V6** `light8` `6/3` vs 去 knots `12/3` 及 T0/T1 vs T2；**V7** `--facefix` 补脸与补嘴；**V8** 长镜 RelayVSR vs Refine vs TaoMate；**V9** `dit=nvfp4a8` vs INT8；**V10** `--shots` 接力；**V11** 12GB 预算/锁页上限/`attn=fp4`；**V12** 定妆兼 ref vs 母图 ref/pins vs RefMod；**V13** 口型甲/乙/丙；**V14** 150 词 vs 350–500 词 / `cinematic` / 中文；**V15** 灯光四要素保持率；**V16** 双采 `124/141/192` 帧解冻；**R-T1** `Duty100` 升级回归。
