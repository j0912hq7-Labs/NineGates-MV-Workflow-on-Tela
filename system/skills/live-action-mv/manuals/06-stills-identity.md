# 手册 06 · 四趟定妆与 CHR-A01 身份系统

## 什么时候读 / 读完产出什么

- **什么时候读**：路由表进入“出定妆”、制作骨架/深度/白模首帧控制图、核验静图或视频身份、复现历史配方（I14/I15）、审计或重训角色 LoRA 时必读。写词同读 `16-prompting.md`；审图前读 `14-review-gates.md`。
- **读完产出什么**：① 过 `lint` 的四趟定妆计划（`LOOK-xx`、灯光单、P6 PPM 控制图、准许变化域）；② 全尺寸原图与等比预裁 Lanczos `960×544`（竖 `544×960`）小图及双 SHA-256 批准记录；③ 按 5.3 表的身份结论与八处放大记录；④ LoRA `lora_B` 全零检查或合规训练单。
- **覆盖矩阵行号**：**#12**（人物身份）、**#13**（姿态、骨架、深度控制）、**#14**（生图美学）、**#38**（控制图：骨架、深度、白模截图）、**#40**（角色 LoRA 训练和检查）。

---

## 1. CHR-A01 唯一身份源与固定特征（覆盖 #12）

1. 【硬门禁】不像 CHR-A01 即失败。角色编号 `CHR-A01`，成年人物（你自创的虚拟人物，或本人书面同意的成年人）；提示词只写 `adult`，严禁写任何年龄数字或 `youthful`（判例：`LookR5-A06` 误写 24 岁致脸龄偏移）。
2. 【硬门禁】唯一只读母图共 8 张，位于 `<母图目录> = assets\characters\CHR-A01\canon\`，职责严格隔离：
   - **唯一脸参考**：`CANON-HEAD-FLAT.png`（`anchor.head-flat`），同时为身份分唯一正面基准。
   - **仅给体态比例（严禁当脸参考）**：正面 `CANON-BODY-FRONT.png`（`anchor.body-front`）、半身 `CANON-BODY-UPPER.png`（`anchor.body-upper`，仅 I15 组③裁头肩对照例外）；3/4 侧 `CANON-BODY-3Q-LEFT.png`（`anchor.body-3q-left`）、`CANON-BODY-3Q-RIGHT.png`（`anchor.body-3q-right`）；转头 `> 55°` 侧面 `CANON-BODY-LEFT90.png`（`anchor.body-left90`）、`CANON-BODY-RIGHT90.png`（`anchor.body-right90`，全身小脸，侧脸分仅作参考）；背面 `CANON-BODY-BACK.png`（`anchor.body-back`，不算脸分）。
3. 【事实】8 张母图的来源和许可照你登记的写（`registry.json` 的 `anchor.*`）。母图若出自在线生图平台，先读它的条款：常见写法是输出可商用、可当参考图，但**未经书面同意不许拿输出训练模型**。本机实测仅喂身体/3Q 图的 5 次全不过 0.72，双过 0.72 的 3 张全为单喂 `HEAD-FLAT` 且正脸朝镜头。
4. 【硬门禁】禁作身份参考或训练源：`98_rejected_v3`、`99_deprecated_from_v2`、任何未批准生成图、被否图、他人照片（RuiC 1,407 服装 / 1,439 姿势仅选款与提骨架）。
5. 【硬门禁】三种图片用途分离与**一跳参考链**（`母图 → 定妆 → 视频首帧`）：
   - **身份参考**：只用 `HEAD-FLAT`（仅 H3-Image 实验 I15 可测双头像）。
   - **编辑底图**：仅限同一作业承接上一趟，身份分永远对母图算，禁跨作业。
   - **禁成品衍生**：换大衣、换发型或换造型必须从母图+骨架重走四趟，严禁拿成品定妆改新定妆（判例 F13 连续衍生致分数 `0.88 → 0.86 → 0.78`）。姿势、服装、发型、脸或局部一动，旧身份与手脚检查立刻作废，须重验重选。
6. 【硬门禁】三件左右不对称固定配饰（按**她自身左右**写，兼作镜像翻转识破器）：**右耳上耳骨 `2 mm` 银球钉**（**两侧耳垂均无耳钉**）；**左腕 `1.5 mm` 细银链**；**右手无名指 `2 mm` 银素圈**。特写/半身缺件或左右反即返工；遮挡侧提示词禁写（判例 F18 背身写耳钉致左耳长钉），检查单记“不可见”；远景记“看不清”。
7. 【事实】`assets\characters\CHR-A01\identity.json` 记五官不对称点、默认发型、头身比 `7.5`、中性体型词（自然、饱满、挺拔，禁身体部位强调词）。同级 `id_gallery\` 按 **4 种光**（柔光棚/侧逆冷霓虹/户外阴天/室内暖灯）× **4 种表情**（闭口直视/嘴唇微张/浅笑/低眉）仅收母图、素材图与已批准图，缺项留空，**只供人审与程序对照，不喂生图模型**。

---

## 2. 引擎许可与两套历史认可配方（覆盖 #12、#14）

1. 【事实】生图引擎矩阵：
   - **A. Qwen-Image-2.1**（`system\still\da36a8e\sd-cli.exe` 及结构控制改版 `system\still\q21fun\sd-cli.exe`）：现盘为 chatrlabs 合并版 `qwen-image-2.1-step90000-INT8-ConvRot-comfy`（官方版待批准下载作 I1/I9b），配 `Qwen-Image-2.1-Fun-Controlnet-Union`（7.03 GiB）与换装适配器（待下，I10）。**Qwen 研究许可**（仅研究/评估，`release_ok="不可"`）。
   - **B. MiniMax-H3-Image**（同一 `sd-cli` 直跑 W4A8 主模型 + FP16 VAE + 8B 编码器 + 42 MB `mmh3-8b-ClipProj-v3.1.safetensors`，6 步 euler，原生 ~16 MP，不经 Tela）：无结构控制，适合特写/胸上；小脸弱（短边 1024 下脸宽 88–212 px 曾五官错位拼贴），全身亦须裁头重画。受 H3 地域（排除欧/英/韩/美）、100 万美元营收及全球平台豁免约束。
   - **C. Qwen-Image-Edit-2511**（Apache-2.0，公开备选，须重验四趟）；**D. Qwen-Image-2512 / Z-Image**（Apache-2.0，无参考图，仅空镜道具）。Krea-2 / FLUX.3 Klein / Ideogram 4.6 dev 不下。
2. 【硬门禁】`release` 项目（凡公开展示，不论收费与否）未获 Qwen 书面许可（`model-business@notice.qwencloud.com`）禁出 A 线图及衍生视频；挂自训角色 LoRA 另须训练图来源方书面同意。H3 / H3-Image 输出严禁训练或改进任何模型。
3. 【事实】显卡首步是复现用户认可过的两套旧配方（A11.5，均【待验证】）：

### 2.1 甲套复现：Qwen 2.1（实验 I14）

```powershell
& <LMV>\system\still\da36a8e\sd-cli.exe --diffusion-model <qwen主模型> --vae <qwen_image_2.1_vae_bf16> --llm <qwen3vl_8b_int8_convrot> `
  --lora-model-dir <loras> --lora-apply-mode auto `
  --steps 28 --cfg-scale 3.5 --sampling-method er_sde --scheduler beta --flow-shift 2.4 --rng cpu --sampler-rng cuda `
  --offload-to-cpu -r <母图目录>\CANON-HEAD-FLAT.png --prompt-file p.txt --negative-prompt-file n.txt `
  -W 1216 -H 1632 -s 42 -o <LMV>\var\jobs\X\i14.png
```

- 【事实】要点：不写 `--vae-tiling` 整张解码（防 512 分块穿脸竖缝 F46）；8B 内含视觉张量免 `--llm_vision`；若默认双线性参考缩放与旧 Lanczos `1024×1024` 差大，用 `--script` 带改过 `fit_reference_area(..., 1024*1024, 32, mode="lanczos")` 的 `qwen-image-2-1-edit.dgl`。
- 【事实】`p.txt`：`chr_a01_woman, photoreal live-action music video still, exact same adult Korean woman from image 1 preserving her original soft smooth oval cheeks, gentle rounded chin, healthy natural arms and shoulders, long almond dark brown eyes with clean inner double eyelids, fair luminous healthy skin, healthy natural proportions, <镜头描述>, soft flattering frontal fill light on her face, calm relaxed expression, eyes steady on the lens, lips softly closed, natural skin texture with fine pores and a few flyaway hairs, real fabric folds, she is the only person in this shot <lora:chr_a01_run2_000002500:1.0>`
- 【事实】四镜 `<镜头描述>`：① 特写 `1344×1344`：`close chest-up editorial studio portrait facing the camera, plain charcoal crewneck top, sleek low bun, soft diffused 5200K lighting, 85mm lens`；② 半身 `1216×1632`：`half-body candid street photograph walking in Seongsu Seoul, open charcoal blazer over ivory ribbed tank top, wide-leg black trousers, natural afternoon daylight, 50mm lens`；③ 全身 `1088×1920`：`full-body editorial fashion photo, front view facing the camera, ivory square-neck summer midi dress, white sneakers, sunlit cafe terrace, 35mm lens`；④ 舞台 `1920×1088`：`medium shot singing on a K-pop concert stage holding a microphone, black satin top, volumetric cyan spotlights, 35mm cinema lens`（表情改 `singing with a calm relaxed expression, eyes steady on the lens`）。
- 【事实】`n.txt`（CFG>1 生效）：`different person, changed face, plastic skin, waxy skin, airbrushed, oversharpened skin, painterly, cartoon, deformed hands, extra fingers, malformed microphone, blurry eyes, collage, two faces, text, watermark, duplicated people, a second copy of her in the background, extra people in the background, split screen, multiple panels, gaunt face, hollow cheeks, sunken cheeks, sharp bony V-chin, aged face, cross-eyed, sad expression, tired eyes, dark under-eye circles, pale sickly skin`

### 2.2 乙套近似复现：MiniMax-H3-Image（实验 I15，需 42 MB ClipProj）

```powershell
& <LMV>\system\still\da36a8e\sd-cli.exe --diffusion-model <minimax_h3_image_pruned_w4a8.safetensors> --vae <minimax_h3_image_vae_fp16.safetensors> `
  --llm <qwen3vl_8b_int8_convrot.safetensors> --embeddings-connectors <mmh3-8b-ClipProj-v3.1.safetensors> `
  --lora-model-dir <loras> --lora-apply-mode forward --steps 6 --cfg-scale 1 --sampling-method euler --sigmas minimax-h3-image `
  --rng cpu --attn-type off,diffusion=flash --offload-to-cpu `
  -r <母图目录>\CANON-HEAD-FLAT.png -r <造型参考图.png> `
  --prompt-file gd0876.txt -W 1536 -H 1536 -s 920012 -o <LMV>\var\jobs\X\i15.png
```

- 【事实】原词取 `owner_six\` 文件头尾加 `<lora:chr_a01_h3img_5000:0.9>`；种子 `0876=920012`、`0878=920286`、`0888=921656`；`-r` 依次对应 `<Picture 1>`、`<Picture 2>`，【硬门禁】单参考组④必删 `<Picture 2>` 句。

---

## 3. 四趟定妆流程、控制图与双哈希画幅（覆盖 #13、#14、#38）

1. 【硬门禁】严禁三张参考图（脸+姿势+服装）混喂（判例 F36 身份跌至 0.465–0.550 且腿靴融合；F47 三头像混喂出三张脸）。出图前备齐 `LOOK-xx`、6.7 灯光单、控制图并通过 `lint`（参考图引用数必等于 `-r` 张数）。省掉画外用不上的趟须在记录中写明。
2. 【硬门禁】控制图规范（#38）：骨架图或 Blender 白模首帧深度图先人工核对解剖与接地，再转同画布尺寸（32 倍数）**8 位 P6 PPM**；**必须等比缩放补黑边（`force_original_aspect_ratio=decrease,pad=...:black`），严禁拉伸**。
3. 【硬门禁】四趟分工、准许变化域与回退闸门（每趟锁种子记哈希，越界区域必与上一趟逐块比对）：
   - **第一趟 结构（I9 / A10）**：单路骨架或深度 PPM + `HEAD-FLAT` + LoRA，`sd.q21fun` 单路强度 `1.0` 全程不衰减，40 步 euler CFG 1，整张解码。**准许变**：整张新图。**闸门**：单人、四肢、五指、鞋脚接地全对，错则换骨架图，禁进下趟。
   - **第二趟 服装（I10 / A11.1）**：图 1 人物 + 图 2 **无人物**平铺/人台服装图；`qwen-image-2.1-outfit-swap` 强度 `1.0`、25 步 euler CFG 1（~2 MP）；模板 `Dress the person in image 1 in the <服装> shown in image 2. Keep their face, hair, hands, pose and the background exactly the same.`（全换加 `Replace everything they wear.`）。**准许变**：仅衣服与鞋（适配器重画全图，脸/手/背景必逐块比对，鞋放大单验）。ComfyUI 键名若直读失败按序退路：脚本改键名 → 文字写进第一趟 → 衣服掩码重绘（如实告知未达独立换装）。
   - **第三趟 身份（I5 / A11.2）**：脸宽 `< 260 px` 时裁头连颈放大至**脸宽约 `450 px`**（~1 MP），喂 `HEAD-FLAT` + LoRA，`--strength` 0.5/0.6/0.75 重绘羽化贴回。**准许变**：仅头颈。**回退线**：落入拦下、**新脸中心移位 > 脸宽 10%**、**脸宽变化 > 12%**、发际/耳/颈有接缝、皮肤变糊或用户判不像 → 退回上趟。
   - **第四趟 局部（I11 / A11.3）**：黑白掩码圈单指/鞋边/配饰小瑕疵（大畸形直接淘汰）；现补丁未接适配器掩码通道前用 `sd-cli` `-i 原图 --mask 掩码 --strength 0.6` 保骨架控制。**准许变**：仅掩码内（掩码外像素零改动）；修后重验身份与八处放大，用户重选。
4. 【经验规则】结构控制用官方“单路条件、增益 `1.0`、全程不衰减”且首趟即喂 `HEAD-FLAT`，身份趟排在换装趟之后。
   - 原因句：双路半途衰减会令结构与人脸互搏，换装重绘全图会覆盖先修好的脸。
   - 判例：F40（`LookR5 A01–A06` 六次双路衰减崩溃或丢脸/扭曲）；F49（原尺寸重画小脸零提分，放大到 450 px 脸宽才涨分）。
   - 自检问题：是否只设了 `LMV_Q21_POSE` 或 `LMV_Q21_DEPTH` 之一，且 `LMV_Q21_FULL_UNTIL (0.001) > LMV_Q21_FADE_UNTIL (0)`？
   - 失效条件：I9 实测某景别单路 1.0 过僵，或 I13 证实特定局部换装路线先修脸合格率更高时。

```powershell
# A10 第一趟结构控制标准命令：
ffmpeg -v error -i <LMV>\var\jobs\X\pose.png -vf "scale=1536:2752:force_original_aspect_ratio=decrease,pad=1536:2752:-1:-1:black" -pix_fmt rgb24 <LMV>\var\jobs\X\pose.ppm
$env:LMV_Q21_LIB_DIR='<LMV>\system\still\da36a8e'; $env:LMV_Q21_FUN='<LMV>\assets\models\still\controlnet\Qwen-Image-2.1-Fun-Controlnet-Union.safetensors'
$env:LMV_Q21_POSE='<LMV>\var\jobs\X\pose.ppm'; $env:LMV_Q21_POSE_GAIN='1.0'; $env:LMV_Q21_FULL_UNTIL='0.001'; $env:LMV_Q21_FADE_UNTIL='0'
Remove-Item Env:LMV_Q21_DEPTH -ErrorAction SilentlyContinue
& '<LMV>\system\still\q21fun\sd-cli.exe' --diffusion-model <qwen主模型> --vae <texture_fix_VAE> --llm <qwen3vl_8b_int8_convrot> `
  --lora-model-dir <loras> --lora-apply-mode auto --cfg-scale 1 --sampling-method euler --steps 40 --seed 138021 -W 1536 -H 2752 `
  --offload-to-cpu --mmap --max-vram 7.85 --max-ram 14 --model-args qwen_image_2_1_prefix_cache=false `
  -r <母图目录>\CANON-HEAD-FLAT.png -p "chr_a01_woman, <整幅目标描述> <lora:I14胜出颗:1.0>" -o <LMV>\var\jobs\X\body.png
```

- 【事实】内存与分块：2K+ 画布必须 `--max-ram 14`（曾设 23 跌破 2.6 GB 中止），禁与 Tela 并跑；`2752×1536` 整张解码若爆显存才加 `--vae-tiling --vae-tile-size 768x768` 并避开脸部接缝。无适配器采样对照（A11.4 / I2）：`--lora-apply-mode forward --cfg-scale 5 --steps 35 --sampling-method er_sde --scheduler simple -n " "`。
5. 【硬门禁】标准画幅与送视频前双哈希：
   - **全身**：横 `2752×1536` / 竖 `1536×2752`（**严禁用 `2048×1152` 出全身**，实测眼距仅 `39 px`）；预裁长边 `42 px`（`2710×1536` 或 `1536×2710`）后 Lanczos 缩至 `960×544` / `544×960`。
   - **半身、特写**：横 `2048×1152` / 竖 `1152×2048`；预裁长边 `16 px`（`2032×1152` 或 `1152×2032`）后 Lanczos 缩至 `960×544` / `544×960`。
   - 缩后重验脸与鞋脚；**大图与 `960×544` 小图并排交用户选定，双 SHA-256 同记入批准表**。

---

## 4. 5.3 身份门禁与完整判定表（覆盖 #12）

1. 【硬门禁】模型许可隔离与旧死线废除：`internal` 用 `w600k_r50` + `glintr100`（AuraFace）+ `det_10g`；`release` 禁用非商用 `w600k_r50` 与 `det_10g`（AuraFace 自带检测器与 `det_10g` 同哈希不可混充），**只准用 `YuNet`（MIT）+ `AuraFace`（Apache-2.0）**。`review.py` 与 `lmv.py` 同步废除旧 `0.72` 与四母图 `0.65` 死线（判例 F50：旧线误杀 14 张认可图中的 13 张；补边本身有 `±0.04` 波动；旧系统 0.58/0.68 禁混用）。
2. 【硬门禁】严格按五步次序判（眼距静图量原图，视频量 1080p）：**`① 许可档 → ② 测没测到脸（贴脸特写未检出先四周补 25% 黑边重测） → ③ 朝向 → ④ 眼距 eye_px → ⑤ 三档分数`**。机器只能拦不能放行；过线与复核在 `state.db` 均写 `待你看`，拦下写 `拦截`：

| 画面条件 | 机器动作 | 谁放行 |
|---|---|---|
| **正脸，`eye_px ≥ 80`** | `internal`：双模型均 `≥ 0.72` 过线；任一 `< 0.45` 拦下；其余标复核并排母图。`release`：单 AuraFace 独立标定前不自动放也不拦，一律并排看 | 用户 |
| **贴脸特写，未检出脸** | 补 `25%` 黑边重测一次；仍无标复核，不因无脸拦截 | 用户并排母图 |
| **正脸，`40 ≤ eye_px < 80`** | 照算照记，不论高低一律标复核，不拦 | 用户看脸放大图 |
| **侧脸、回头、仰头** | 分数仅参考不拦（转 `> 55°` 对照 `LEFT90/RIGHT90`，高清侧脸母图补齐前均如此） | 用户并排侧面母图 |
| **`eye_px < 40`** | 不当身份镜，不拿分数放行 | 用户按氛围镜审 |
| **背面** | 记 `不适用`（需批准），改查发型、体型、配饰 | 用户 |

3. 【硬门禁】八处放大与视频逐帧规则：
   - 静图与视频进下一关前必留**八处放大文字记录**：`双眼 / 嘴 / 左右耳 / 左右手 / 腰和衣服接缝 / 膝盖 / 脚和鞋 / 脚与地面接触处`（不在画内写 `画外`；判例 F38 `LookR3Light07` 身份 0.856 过线但后脚脱鞋）。
   - 视频先裁头尾坏帧（余量够剪辑+转场），报中位、`p10`、**最差 6 帧拼图**、未检出帧数、最长连续低分段。**硬拦截**：① 身份镜应见正脸且 `eye_px ≥ 80` 处连续 `≥ 6` 帧（初值，G2b 重标）`< 0.45` 或连续 `≥ 6` 帧丢脸（侧脸/回头/仰头/背身/有意遮挡/分镜写明贴脸特写除外）；② 同帧 `2` 张主角脸。**标出给用户看**：`< 0.45` 或丢脸哪怕零散 `1` 帧（`< 6` 帧）必列帧号；`0.45–0.72` 连续 `≥ 6` 帧才标。
4. 【事实】I7 标定：正样本取批准图（首轮经用户确认可用已评 22 张旧图做标定与比质感，禁当参考/训练；正式攒 ~50 张），负样本取判不像图+相近他人+困难侧脸；分三景别×正侧脸，同批同镜不跨集，报误放率、误拒率及与相近他人的分差。

---

## 5. 角色 LoRA 审计与重训规范（覆盖 #40）

1. 【事实】盘上三颗受保护 LoRA 审计（未获书面同意前 `release_ok` 全为 **`不可`**）：
   - `chr_a01_run2_000002500`（Qwen 2.1，2500 步）：仅用自身 205 张素材（190 张出自在线生图平台），**用户看图通过**；阻断：Qwen 研究许可 + 来源平台禁训条款。I14 若不输 `chr_a01_id3250` 即切回此颗。
   - `chr_a01_id3250`（`image.id3250`，3250 步 rank 32）：续训 750 步混入 H3-Image 图且**全身图全遮脸**，仅机器分选无用户看图记录；多一道 H3-Image V.3 禁改进其他模型条款。
   - `chr_a01_h3img_5000`（H3-Image，5000 步）：`adaln_proj` 含 50 个全零 `lora_B`，**用户点名选定**；阻断：H3-Image 地域/营收 + 来源平台禁训。
2. 【硬门禁】新旧 LoRA 必先过 `doctor` 全零 `lora_B` 检查，选颗只认用户看图不认机器分。重训（I8）硬红线：① 先跑完 `I14/I9/I12/I3` 仍全身不稳才训；② **无论公不公开，开训前必拿训练图来源方书面同意**（衍生图亦受管）；③ 只用母图+原素材+批准图（禁他人照/被否图/H3及H3-Image图）；④ **严禁左右翻转（No H-Flip）**；⑤ 特写 `40–50%` / 半身 `30%` / 全身 `20–30%`，**全身严禁遮脸**，补舞台与转头样本并留独立验证集。
3. 【经验规则】5080 训练锁 `1280` 分桶，限正面 `≤ 20%`、灰底 `≤ 18%`、同衣 `≤ 12%`，可变项全标使 `chr_a01_woman` 只绑脸，rank 32、`1e-4 → 1e-5` 余弦每 250 步存档，**约 `3,000` 步停**。
   - 原因句：`1280` 占 `13.8 GB`（8–9 s/步），1344/1536 溢出；4,000 步起过拟合变丑穿帮。
   - 判例：旧训 4,000 步用户看图批有穿帮、脸也变丑。
   - 自检问题：标注是否写全衣服/发型/灯光/机位，且未混入任何翻转或遮脸全身图？
   - 失效条件：换大显存卡或新底座模型最佳步数改变时重测。

---

## 6. 静图机器初值与实验序列 I1–I15（覆盖 #13、#14）

1. 【经验规则】每批出 `6–9` 张，机器先筛硬伤与警告，用户挑入选图并原话写入 `golden.jsonl`。
   - 原因句：多种子可区分随机坏手与系统错参，记原话积累真实审美而非假指标。
   - 判例：F41（0 张合格却先讲技术）；F19（未留足头顶 6% / 脚下 5% 裁脚）。
   - 自检问题：构图是否留足头顶 `6%`、脚下 `5%`、视线留空、至少两层景深且单主光明确？
   - 失效条件：用户指定单张冒烟或特殊贴边构图时。
2. 【事实】静图机器筛图初值（G2a 标定前**仅警告不拦截**）：2px 相位残差 `< 0.50`；脸部过曝 `≤ 0.05%`；拉普拉斯清晰度 `≥ 140`；暗部 p5 `≤ 16/255`；2/4/8px 频谱尖峰 `≤ G2a 95 分位基线`；分块接缝亮度比 `≤ 1.15`。
3. 【事实】实验 `I1–I15` 锁定顺序（每组默认 3 景别 × 3 种子 = 9 张，盲评）：
   - **顺序**：`I14、I15 → 定是否下官方底模（下则 I1 与 I9 同跑）→ I9 → I12 → I2 → I3 → I4 → I5 → I11`；`I10 → I13` 等换装权重；`I6` 等双引擎调完；`I7` 即刻做首轮；`I8` 等前序调完+训练图来源方书面同意。
   - **对照项**：`I14` 甲套复现（①旧采样+2500 vs ②旧采样+3250 vs ③现行+3250，差大补④现行+2500）；`I15` 乙套复现（①HEAD-FLAT+SH01 vs ②无LoRA vs ③HEAD-FLAT+BODY-UPPER裁头肩 vs ④单HEAD-FLAT）；`I1` 合并版 vs 官方底模；`I9` 无控制 vs 单骨架1.0 vs 单深度1.0 vs 双路衰减；`I12` 脸参考 HEAD-FLAT vs BODY-FRONT vs 3Q vs 无参考；`I2` CFG1 euler vs CFG5 er_sde+simple vs CFG6 euler；`I3` 整张解码 vs 512分块 / LoRA auto vs forward / 官方VAE vs texture-fix；`I4` 1536/2048/2752 画幅缩回抗格纹；`I5` 裁头放大~450px（去噪 0.5/0.6/0.75）vs 全图低去噪；`I10` 换装加载与鞋部；`I11` sd-cli `--mask` vs 补丁掩码通道；`I13` 结构→服装→身份 vs 结构→身份→服装；`I6` A vs B vs C 盲选；`I7` 阈值标定；`I8` LoRA v4 重训。
