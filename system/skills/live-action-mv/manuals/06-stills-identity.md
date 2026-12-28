# 手册 06 · 定妆出图与 CHR-A01 身份系统

## 什么时候读 / 读完产出什么

- **什么时候读**：组参考图包、定画幅、看懂机器分数、查控制图实测强度、复现旧配方（I14/I15）、审计或重训人物模型时。写词同读 [16](16-prompting.md)；看图细节读 [14](14-review-gates.md)。
- **读完产出什么**：① `refs.json` 每张图的文件、分工、露出的面；② 每镜的 `canvas`；③ 候选卡上的身份资料；④ LoRA 全零检查或合规训练单。
- **流程看哪里**：参考图包看 [第④关](../stages/4-sheets.md)，定妆看 [第⑤关](../stages/5-stills.md)。本册只放资料。
- **覆盖矩阵行号**：**#12**（人物身份）、**#13**（姿态、骨架、深度控制）、**#14**（生图美学）、**#38**（控制图：骨架、深度、白模截图）、**#40**（角色 LoRA 训练和检查）。
- **标签**：【硬门禁】是程序会停下的；【经验规则】靠人看；【事实】【实测】是查过或量过的。
- **8.0 起正式项目里没有的入口**：手写提示词、拿旧图重画、手工涂了再重画、整张放大重画、四趟连改。提示词只由程序从单子生成。试新办法用 `.\LMV.cmd trial still 作业名 --prompt "英文描述"`：参考图、画幅、步数、权重和正式出图一样。要改这些数，就写一个 `.json`，只写 `prompt` 和要改的项（`refs width height steps weight control init`），`--prompt` 后面写它的名字。产物不进成片。

---

## 1. CHR-A01 唯一身份源与固定特征（覆盖 #12）

1. 【经验规则】不像 CHR-A01 就是失败，像不像只有用户能判。角色编号 `CHR-A01`，成年人物（你自创的虚拟人物，或本人书面同意的成年人）；提示词只写 `adult`，不写年龄数字或 `youthful`（`LookR5-A06` 误写 24 岁致脸龄偏移）。提示词里怎么称呼、五官怎么说，从 `system\config\character.json` 来，登记角色时写。
2. 【事实】母图共 8 张，只读，在 `<母图目录> = assets\characters\CHR-A01\canon\`：
   - **唯一的脸标准**：`CANON-HEAD-FLAT.png`（`anchor.head-flat`），也是正脸分数的唯一基准。
   - **其余 7 张**：正面 `CANON-BODY-FRONT.png`、半身 `CANON-BODY-UPPER.png`、3/4 `CANON-BODY-3Q-LEFT.png` 和 `CANON-BODY-3Q-RIGHT.png`、侧面 `CANON-BODY-LEFT90.png` 和 `CANON-BODY-RIGHT90.png`（全身小脸）、背面 `CANON-BODY-BACK.png`。都不当脸参考，也不单独当身材参考：衣服宽松，看不出身材（`F76`；12-20 有四张相反的例子）。
3. 【事实】8 张母图的来源和许可照你登记的写（`registry.json` 的 `anchor.*`）。母图若出自在线生图平台，先读它的条款：常见写法是输出可商用、可当参考图，但**未经书面同意不许拿输出训练模型**。本机实测仅喂身体/3Q 图的 5 次全不过 0.72，双过 0.72 的 3 张全为单喂 `HEAD-FLAT` 且正脸朝镜头。
4. 【硬门禁】参考图包 `refs.json`：静图一次最多 2 张，一张只管一件事（`face body side hand garment`）。身材图从脖子裁断，两张里不能有两张看得清的脸。
   - 【实测】三张参考（脸+姿势+服装）混喂，身份跌至 `0.465–0.550` 且腿靴融合（`F36`）；三张头像混喂，画出三张脸（`F47`）。
   - 【事实】外部测试：Qwen-Image-Edit-2511 给 1–3 张参考 `8.27` 分，4–5 张 `4.55`（arXiv 2603.25319，AI 当裁判）。
   - 【实测】DEMO 的 137 个静图作业每次只给一张脸，身材、侧脸、后脑都靠模型编（2026-12-23）。“脸加去头的身材图”在现在的引擎上**还没试过**，第一张露身材的图要当试验看。
5. 【硬门禁】参考图包先列清楚哪一面有图、哪一面是空的（左右是角色自己的）。空着的那一面，整条片子都不许露出来：

| 面 | 放什么 | 登记前查什么 |
|---|---|---|
| 正脸 | `CANON-HEAD-FLAT`（必有） | 就是登记的那一张 |
| 右三分、左三分 | 同一个人的三分侧，各一张 | 近的那边脸是不是写的那一边 |
| 右侧脸、左侧脸 | 真侧脸 | 只看得见一只眼；露两只眼的不算侧脸 |
| 抬头、低头 | 各一张 | 眼睛看镜头的不能当“看下” |
| 闭眼 | 一张 | 眼皮全合上 |
| 背面 | `CANON-BODY-BACK`，或同发型的背面 | 发型和这部片子一致 |
| 身材 | 去头的全身或半身，从脖子裁断 | 衣服贴身，看得出腰和腿的比例 |
| 手 | 手背、手心、戴戒指的手 | 文件名写的左右和图里是不是一只手 |

   - 偏侧的机位先放在有图、用户也看过的那一边。
   - 登记前每张放大看，文件名不可信。判例：作者核自己那一批，查出写左耳画的是右耳、右耳没钉、左臂多一条链、耳垂多一颗钉。衣着不完整的图不当参考。
6. 【硬门禁】不当参考、不进训练：用户否掉的图、他人照片（RuiC 1,407 服装 / 1,439 姿势仅选款与看姿势）。
7. 【经验规则】**一跳参考链**（`参考图包 → 定妆 → 视频首帧`）：换大衣、换发型、换造型都从参考图包重出，不拿成品改成品。连续衍生实测 `0.88 → 0.86 → 0.78`（`F13`）；外部商用模型连改 4 次，`0.71 → 0.53`（arXiv 2609.04151）。
8. 【事实】三件左右不对称固定配饰（按**她自身左右**写，兼作镜像翻转识破器）：**右耳上耳骨 `2 mm` 银球钉**（**两侧耳垂均无耳钉**）；**左腕 `1.5 mm` 细银链**；**右手无名指 `2 mm` 银素圈**。遮挡侧不写进英文（判例 F18 背身写耳钉致左耳长钉），检查单记“不可见”；远景记“看不清”。缺件或戴反写进“问题”，不拿它藏图。
9. 【事实】身份记录要写：五官不对称点、默认发型、头身比 `7.5`、中性体型词（自然、饱满、挺拔，禁身体部位强调词）；图库按 **4 种光**（柔光棚/侧逆冷霓虹/户外阴天/室内暖灯）× **4 种表情**（闭口直视/嘴唇微张/浅笑/低眉）收，只收母图、素材图和用户选中的图，缺项留空，**只供人看和程序对照，不喂生图模型**。

---

## 2. 引擎许可与两套历史认可配方（覆盖 #12、#14）

1. 【事实】生图引擎矩阵：
   - **A. Qwen-Image-2.1**（正式出图用它；`system\still\da36a8e\`，结构控制改版 `system\still\q21fun\`）：盘上是 chatrlabs 合并版 `qwen-image-2.1-step90000-INT8-ConvRot-comfy`（官方版没下载），配 `Qwen-Image-2.1-Fun-Controlnet-Union`（7.03 GiB）。换装适配器在 `var\bench\still\loras\`，没登记。**Qwen 研究许可**（仅研究/评估，`release_ok="不可"`）。
   - **B. MiniMax-H3-Image**（同一 `sd-cli` 直跑 W4A8 主模型 + FP16 VAE + 8B 编码器 + 42 MB `mmh3-8b-ClipProj-v3.1.safetensors`，6 步 euler，原生 ~16 MP，不经 Tela）：无结构控制，适合特写/胸上；小脸弱（短边 1024 下脸宽 88–212 px 曾五官错位拼贴）。没登记，要自己下载，只能试拍。受 H3 地域（排除欧/英/韩/美）、100 万美元营收及全球平台豁免约束。
   - **C. Qwen-Image-Edit-2511**（Apache-2.0，公开备选）；**D. Qwen-Image-2512 / Z-Image**（Apache-2.0，无参考图，仅空镜道具）。Krea-2 / FLUX.3 Klein / Ideogram 4.6 dev 不下。
2. 【硬门禁】`release` 项目（凡公开展示，不论收费与否）未获 Qwen 书面许可（`model-business@notice.qwencloud.com`）禁出 A 线图及衍生视频；挂自训角色 LoRA 另须训练图来源方书面同意。H3 / H3-Image 输出严禁训练或改进任何模型。
3. 【实测】现在引擎上有好评的只有三张首帧：DemoS05（用户说好看）、DEMO 的 S02、S13（夸视频质感，没说像不像）。做法相同：`chr_a01_id3250` 权重 `0.92`、只给 `HEAD-FLAT`、40 步 euler CFG 1、种子 `138021`、一次出成、不用控制图、不补画；画面也相同：正脸、胸上、睁眼看镜头、唇闭或微张，原图眼距 `208 / 186 / 131 px`。它只证明这一种拍法。
   - 换种子差很多：S02 同一段提示词，三颗种子的分数是 `.848 / .765 / .653`。
4. 【事实】用户认可过的两套旧配方（A11.5，均【待验证】）。下面的命令只用来看参数。`trial still` 能照搬的是画幅、步数、权重、参考图；采样器和 CFG 程序定死，换不了：

### 2.1 甲套复现：Qwen 2.1（实验 I14）

```powershell
& <LMV>\system\still\da36a8e\sd-cli.exe --diffusion-model <qwen主模型> --vae <qwen_image_2.1_vae_bf16> --llm <qwen3vl_8b_int8_convrot> `
  --lora-model-dir <loras> --lora-apply-mode auto `
  --steps 28 --cfg-scale 3.5 --sampling-method er_sde --scheduler beta --flow-shift 2.4 --rng cpu --sampler-rng cuda `
  --offload-to-cpu -r <母图目录>\CANON-HEAD-FLAT.png --prompt-file p.txt --negative-prompt-file n.txt `
  -W 1216 -H 1632 -s 42 -o <LMV>\var\jobs\X\i14.png
```

- 【事实】要点：不写 `--vae-tiling` 整张解码（防 512 分块穿脸竖缝 F46）；8B 内含视觉张量免 `--llm_vision`；若默认双线性参考缩放与旧 Lanczos `1024×1024` 差大，用 `--script` 带改过 `fit_reference_area(..., 1024*1024, 32, mode="lanczos")` 的 `qwen-image-2-1-edit.dgl`。
- 【事实】`p.txt`（尖括号里换成你的角色）：`<触发词>, photoreal live-action music video still, exact same adult woman from image 1 preserving her original <脸颊>, <下巴>, healthy natural arms and shoulders, <眼睛>, <皮肤>, healthy natural proportions, <镜头描述>, soft flattering frontal fill light on her face, calm relaxed expression, eyes steady on the lens, lips softly closed, natural skin texture with fine pores and a few flyaway hairs, real fabric folds, she is the only person in this shot <lora:chr_a01_run2_000002500:1.0>`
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

- 【事实】原词取用户认可过的那几张旧图的提示词，头尾加 `<lora:chr_a01_h3img_5000:0.9>`；种子 `0876=920012`、`0878=920286`、`0888=921656`；`-r` 依次对应 `<Picture 1>`、`<Picture 2>`；单参考组④必删 `<Picture 2>` 句。
- 【事实】更正（2026-12-23 读图内记录）：六张原图用的是另一颗模型 `chr_a01_stage1_gold_h3img_r24:0.9`，所以只能“近似”；`0879`、`0883` 的参考图是 SD01 加右耳图。

---

## 3. 一次成图、控制图与画幅（覆盖 #13、#14、#38）

1. 【实测】一次成图，别靠修：手工涂过的纹理重画也救不回（`F28`、`F74`）；DEMO 的 S07 重画 5 次越修越偏，S01 补画后两条腿并成一根（2026-12-23）。脸、身材、体态、手不对就重出。
2. 【硬门禁】控制图（`shoot.control`）默认 `null`。要用，旁边必须有和单子一致的 `*.camera.json`。骨架和深度只能用一路（`F40`）。先核对解剖与接地，再转同画布尺寸（32 倍数）**8 位 P6 PPM**，**等比缩放补黑边，不拉伸**。
3. 【实测】深度图强度（DEMO，2026-12-22 至 12-23，共 40 步）。旧文“单路 `1.0`、全程不衰减”已被推翻：

| 强度与时段 | 结果 |
|---|---|
| `1.0` 全程 | 没有脸的假人（`F51`，已证实）；`0.7` 仍是假人脸 |
| `0.8` 以上 | 头、肩、车都压在图上，越久越照抄白模的脸和衣服 |
| `0.5` | 早撤时像真人，但人大 `1.37` 倍，车头方向会反，领口照抄成一道缝 |
| `0.9` 早撤 | 全身第 4 步起撤、第 16 步撤完；半身、侧脸第 2 到 9 步；车窗、手、靴第 3 到 11–13 步 |

   - 大画布上同一个 sigma 多压 2 到 6 步，小图的数不能直接搬；带深度图直接出大画布，脸照抄白模（`F53`，已证实）。
   - S13 同词同种子：开深度 `.541/.590`，不开 `.839/.872`。用了深度图的 S01、S07、S12、S14 全被用户否，但画布和重画也同时变了（`F71`）。
   - 骨架加深度一起控，背侧身长出两张叠着的脸（`F54`，原因是推测）。
   - 结论：控制图只管车、道具、站位，她的身体不进深度图。
4. 【事实】四趟做法（结构 → 服装 → 身份 → 局部）正式项目里没跑通过。试拍也只能做一种：在出过的图上重画，`.json` 里写 `"init": {"job": "作业名", "crop": [x, y, 宽, 高], "strength": 0.5}`，不写 `crop` 就是整张。留档的数：
   - 服装：图 1 人物 + 图 2 **无人物**服装图，`qwen-image-2.1-outfit-swap` 强度 `1.0`、25 步 euler CFG 1（~2 MP），模板见 [16](16-prompting.md) 第 3 节；适配器会重画全图。
   - 身份：脸宽 `< 260 px` 时裁头连颈放大至**约 `450 px`**（~1 MP），`--strength` 0.5/0.6/0.75 重绘贴回；原尺寸重画不涨分（`F49`）。新脸中心移位 `> 脸宽 10%`、脸宽变化 `> 12%` 或有接缝就作废。
   - 局部：`-i 原图 --mask 掩码 --strength 0.6`，掩码外零改动。
5. 【事实】内存与分块：2K+ 画布建议 `--max-ram 14`（曾设 23 跌破 2.6 GB 中止），禁与 Tela 并跑；`2752×1536` 整张解码若爆显存才加 `--vae-tiling --vae-tile-size 768x768` 并避开脸部接缝。无适配器采样对照（A11.4 / I2）：`--lora-apply-mode forward --cfg-scale 5 --steps 35 --sampling-method er_sde --scheduler simple -n " "`。
   - 更正（2026-12-23）：控制图加 `--mmap` 要映射约 28 GB，22 秒就被停下（`F52`，已证实），要不加它、用 `--max-ram 10`；程序现在默认这样，单子里不用写。DemoS05、S02、S13 用 `--max-ram 23` 加 `512x512` 分块都跑完了，不是必坏；分块的图要看脸上有没有竖缝（`F46`）。
6. 【硬门禁】画幅只有四种：
   - **全身、全景**：横 `2752×1536` / 竖 `1536×2752`（**严禁用 `2048×1152` 出全身**，实测眼距仅 `39 px`）；预裁长边 `42 px`（`2710×1536` 或 `1536×2710`）后 Lanczos 缩至 `960×544` / `544×960`。
   - **脸部到膝上**：横 `2048×1152` / 竖 `1152×2048`；预裁长边 `16 px`（`2032×1152` 或 `1152×2032`）后 Lanczos 缩至 `960×544` / `544×960`。

---

## 4. 5.3 身份门禁与完整判定表（覆盖 #12）

1. 【硬门禁】模型许可隔离：`internal` 用 `w600k_r50` + `glintr100`（AuraFace）+ `det_10g`；`release` 禁用非商用 `w600k_r50` 与 `det_10g`（AuraFace 自带检测器与 `det_10g` 同哈希不可混充），**只准用 `YuNet`（MIT）+ `AuraFace`（Apache-2.0）**。
2. 【事实】**分数只当资料，不放行，不淘汰，也不拿来排名。** 证据：
   - 用户否掉的 S11 `.761/.845`、S17 `.811/.777`、S18 `.746/.734` 都过 `0.72`（2026-12-23）；用户最喜欢的六张旧图只有 `.593–.777`。旧线会误杀 14 张认可图中的 13 张，补边本身就有 `±0.04` 波动（`F50`）。
   - 示例角色自己的侧面母图对正脸母图也只有：LEFT90 `.450`、RIGHT90 `.470`、3Q-LEFT `.681`，侧脸不能拿正脸线去判。
   - 外部测试：分数和人工排名的相关只有 `0.325`，同一个人的真照片平均 `0.521`（arXiv 2510.14975）。
3. 【经验规则】候选卡上怎么写（眼距静图量原图，视频量 1080p；贴脸特写没测到脸，先四周补 25% 黑边重测），用户决定：

| 画面条件 | 卡上怎么写 |
|---|---|
| **正脸，`eye_px ≥ 80`** | 写分数；任一模型 `< 0.45` 写进“问题：可能是另一个人”。`release` 只有单 AuraFace，标定前只写数 |
| **正脸，`40 ≤ eye_px < 80`** | 写分数，注明“脸小，分数不可靠”，附脸部放大 |
| **`eye_px < 40`** | 写“这一镜认不出脸”，看身材、体态、轮廓 |
| **补边后仍测不到脸** | 写“测不到脸，请看图” |
| **侧脸、回头、仰头** | 注明“不能和正脸比”，放同一面的参考图 |
| **背面** | 写“不适用”，看发型、体型、配饰 |

4. 【事实】八处放大：`双眼 / 嘴 / 左右耳 / 左右手 / 腰和衣服接缝 / 膝盖 / 脚和鞋 / 脚与地面接触处`，每处写 `看到` 和 `毛病` 两格，照单子不在画内的写 `画外`（判例 F38 `LookR3Light07` 身份 0.856 过线但后脚脱鞋）。垂眼、半睁眼时另看两只眼珠是不是都往鼻子靠（`F73` 斗鸡眼）。
   - 视频另报：中位、`p10`、**最差 6 帧拼图**、未检出帧数、最长连续低分段；`< 0.45` 或丢脸哪怕 `1` 帧也列帧号，同帧两张主角脸也列。
5. 【事实】I7 标定：正样本取批准图（首轮经用户确认可用已评 22 张旧图做标定与比质感，禁当参考/训练；正式攒 ~50 张），负样本取判不像图+相近他人+困难侧脸；分三景别×正侧脸，同批同镜不跨集，报误放率、误拒率及与相近他人的分差。

---

## 5. 角色 LoRA 审计与重训规范（覆盖 #40）

1. 【事实】作者自己三颗角色 LoRA 的审计，不随仓库发，当判例看（未获书面同意前 `release_ok` 全为 **`不可`**）：
   - `chr_a01_id3250`（`image.id3250`，3250 步 rank 32，**现在用的这颗**）：续训 750 步混入 H3-Image 图且**全身图全遮脸**，仅机器分选，没有用户亲眼选它的记录；多一道 H3-Image V.3 禁改进其他模型条款。
   - `chr_a01_run2_000002500`（Qwen 2.1，2500 步）：仅用自身 205 张素材（190 张出自在线生图平台），用户看图通过；阻断：Qwen 研究许可 + 来源平台禁训条款。
   - `chr_a01_h3img_5000`（H3-Image，5000 步）：`adaln_proj` 含 50 个全零 `lora_B`，用户看图选定；阻断：H3-Image 地域/营收 + 来源平台禁训。
   - 换哪颗由用户定，都不删。
2. 【硬门禁】新旧 LoRA 必先过 `doctor` 全零 `lora_B` 检查，选颗只认用户看图不认机器分。重训（I8）硬红线：① 先跑完 `I14/I9/I12/I3` 仍全身不稳才训；② **无论公不公开，开训前必拿训练图来源方书面同意**（衍生图亦受管）；③ 只用母图+原素材+批准图（禁他人照/被否图/H3及H3-Image图）；④ **严禁左右翻转（No H-Flip）**；⑤ 特写 `40–50%` / 半身 `30%` / 全身 `20–30%`，**全身严禁遮脸**，补舞台与转头样本并留独立验证集。
3. 【经验规则】5080 训练锁 `1280` 分桶，限正面 `≤ 20%`、灰底 `≤ 18%`、同衣 `≤ 12%`，可变项全标使触发词只绑脸，rank 32、`1e-4 → 1e-5` 余弦每 250 步存档，**约 `3,000` 步停**。
   - 原因句：`1280` 占 `13.8 GB`（8–9 s/步），1344/1536 溢出；4,000 步起过拟合变丑穿帮。
   - 判例：旧训 4,000 步用户看图批有穿帮、脸也变丑。
   - 自检问题：标注是否写全衣服/发型/灯光/机位，且未混入任何翻转或遮脸全身图？
   - 失效条件：换大显存卡或新底座模型最佳步数改变时重测。

---

## 6. 静图机器初值与实验序列 I1–I15（覆盖 #13、#14）

1. 【经验规则】每轮至少 3 个候选，只换种子，才分得清是随机坏手还是单子写错：几个都坏在同一处就改单子。DEMO 的 S05、S11、S17 各只出 1 张，没得挑，三镜全被否（2026-12-23）。
2. 【事实】静图机器筛图初值（G2a 标定前**仅警告不拦截**）：2px 相位残差 `< 0.50`；脸部过曝 `≤ 0.05%`；拉普拉斯清晰度 `≥ 140`；暗部 p5 `≤ 16/255`；2/4/8px 频谱尖峰 `≤ G2a 95 分位基线`；分块接缝亮度比 `≤ 1.15`。
3. 【事实】实验 `I1–I15` 是技术试拍清单（每组默认 3 景别 × 3 种子 = 9 张，盲评），一项都没做完，先后由用户定：
   - **对照项**：`I14` 甲套复现（①旧采样+2500 vs ②旧采样+3250 vs ③现行+3250，差大补④现行+2500）；`I15` 乙套复现（①HEAD-FLAT+SH01 vs ②无LoRA vs ③HEAD-FLAT+BODY-UPPER裁头肩 vs ④单HEAD-FLAT）；`I1` 合并版 vs 官方底模；`I9` 无控制 vs 单骨架1.0 vs 单深度1.0 vs 双路衰减；`I12` 脸参考 HEAD-FLAT vs BODY-FRONT vs 3Q vs 无参考；`I2` CFG1 euler vs CFG5 er_sde+simple vs CFG6 euler；`I3` 整张解码 vs 512分块 / LoRA auto vs forward / 官方VAE vs texture-fix；`I4` 1536/2048/2752 画幅缩回抗格纹；`I5` 裁头放大~450px（去噪 0.5/0.6/0.75）vs 全图低去噪；`I10` 换装加载与鞋部；`I11` sd-cli `--mask` vs 补丁掩码通道；`I13` 结构→服装→身份 vs 结构→身份→服装；`I6` A vs B vs C 盲选；`I7` 阈值标定；`I8` LoRA v4 重训。
