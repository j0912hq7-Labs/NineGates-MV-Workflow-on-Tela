# 手册 16 · H3 与生图提示词规范、分引擎词表与中英词典

## 什么时候读 / 读完产出什么

- **什么时候读**：往分镜单填 `still_en`、`clip_en`，往造型单填 `en` 时；`lint` 报字段、标签、禁词、解剖冲突时；想看懂程序拼出来的提示词，或做技术试拍时。生图同读 [06](06-stills-identity.md)；视频同读 [07](07-tela-h3.md)、[05](05-performance.md)。
- **读完产出什么**：单子里干净的英文短句，不带镜头和视线的词。
- **流程看哪里**：单子怎么填看 [第④关](../stages/4-sheets.md)，出图看 [第⑤关](../stages/5-stills.md)，出视频看 [第⑥关](../stages/6-clips.md)。
- **覆盖矩阵行号**：**#14**（生图美学）、**#15**（视频生成）、**#16**（口型）。
- **标签**：【硬门禁】是程序会停下的；【经验规则】靠人看；【事实】【实测】是查过或量过的。
- **8.0 起正式项目里没有手写提示词**：没有提示词文件，提示词由程序从单子拼。自己写只在技术试拍里有，写在 `trial still`、`trial video` 的 `--prompt` 后面：一句英文就行，视频的六段由程序套上；要自己写全六段，就存成 `.txt`，后面写它的名字。

---

## 1. 提示词总原则与三层分工（覆盖 #14、#15）

1. 【硬门禁】谁写哪一段：

| 内容 | 从哪来 |
|---|---|
| 景别、焦距、机位高低和左右、俯仰、运镜 | 程序，照 `camera` 和 `shoot` 的数字 |
| 脸朝哪、看哪、睁眼闭眼、嘴 | 程序，照 `face_start`、`eyes_start`、`mouth_start` |
| 姿势、场景、灯光、质感 | 你写，`still_en` 的 `pose` `scene` `light` `detail` |
| 动作、收尾 | 你写，`clip_en` 的 `action` `end` |
| 衣服、头发、妆、配饰 | 你写，造型单 `en`，全片一份 |
| 唱哪句、嘴怎么动 | 你写，`clip_en` 的 `sung`（`[Korean] 原词`，照锁定歌词一字不差）和 `mouth` |
| 六段格式、标签 | 程序 |

   - `still_en`、`clip_en` 里出现 `camera`、`lens`、`mm`、`shot`、`frame`、`angle`、`close-up`、`view`、`profile`、`frontal`、`gaze`、`looks at`、`eyes`、`blinks` 这类词，或者中文，`shots` 会报错。
   - 为什么分开：DEMO 的单子批过以后，焦距和视线又在提示词里另写了一遍，S04、S05 从 `85 mm` 变成 `120 mm`，没人发现（2026-12-23 核对）。
   - 每镜写全，**不写“同上”**（判例 F26：模型对上一镜零记忆）。
2. 【经验规则】全片共用一段固定**物理风格串**（光软硬、底色、黑位、肤质与布料质感），放在每镜 `still_en.detail`，一字不差；胶片感与颗粒不写（由 [12](12-finish-delivery.md) 统一加一次）。
   - 原因句：分批临场写风格词会让全片质感割裂，求颗粒还会放大模型 4/8px 网格噪点。
   - 判例：F7（同片混入冷灰彩色与黑白鱼眼，跨批质感失控）。
   - 自检问题：本镜风格句是否与全片那一段逐字一致且不含颗粒词？
   - 失效条件：总谱里单独设了回忆、梦境段落时。
3. 【经验规则】三层分工：**外形靠参考图锁、空间靠首帧锁、氛围与因果靠文字写**。身材靠参考图包里去头的身材图，不靠形容词。**每镜运镜只选 1 种、主动作只选 1 个、主光故事只选 1 套**。
   - 原因句：单条 4.5 秒塞多套动作与运镜会分散注意力致人物僵住或环境乱变。
   - 判例：F3（一条塞三段动作与过多参考致转圈不动）。
   - 自检问题：剥去修饰词后本镜是否只剩一个核心动词？
   - 失效条件：技术试拍 `--shots @storyboard.json` 多镜接力时，逐镜各配一动作。
4. 【经验规则】首帧没有的脸和眼睛，别让动作去揭开。
   - 原因句：视频模型只看得到首帧，首帧没露的那一面只能编。
   - 判例：被否的 S05、S06、S07、S17、S18 都是首帧没露清楚脸或眼睛；被夸质感的 S02、S13 一开始就睁眼看镜头，头几乎不动（2026-12-23）。
   - 自检问题：动作里转出来的每一面，单子的 `shows` 写了吗，参考图包里有吗？
   - 失效条件：动作只在身体、手和衣服上。

---

## 2. H3 视频官方参考模式六段格式与标签规则（覆盖 #15、#16）

这一节是程序拼视频提示词的格式，用来看懂和试拍，正式项目不用自己写。

1. 【硬门禁】固定六段字段名与顺序一字不改（`lint` 强检）：`subject_definitions:` → `summary:` → `retention_analysis:` → `detailed_description:` → `overall_soundscape:` → `non_diegetic_music:`。正文用英文；**歌词原文、对白、画内固有字保留原语种**（如 `[Korean] …`）。
2. 【硬门禁】各段法定写法与受控词表：
   - **`summary:`**：方括号标任务类型，真歌首帧口型镜固定 `[keyframe completion + reference generation + audio reuse]`。
   - **`retention_analysis:`**：只准用官方受控词，禁自造词——**画面四词**：`fully_preserved`、`partially_preserved`、`attribute_transfer`、`weak_reference`；**声音四词**：`fully_copy`、`partially_copy`、`reference`、`weak_reference`。`<Subject 1>` 必点齐**脸、左右不对称（`its left-right asymmetry`）、肤色、发型、服装、固定配饰**六要素；额外道具/面料参考用 `attribute_transfer`；纯灯光/舞美参考图传 `--ref 图.png:prompt`（只进编码器不占 DiT 参考行，防混入他人脸）。
   - **`detailed_description:`**：开头 1–2 句定整体风格，接 `[Shot 1]`（**首镜禁写时间戳**，多镜后续时间递增）；**开场姿态与主光方向/软硬/色温必须与 `--first-frame` 定妆图一致**。
3. 【硬门禁】`<Picture K>` 与 `<Audio 1>` 绑定规则：
   - `--first-frame`、`--canvas`、`--audio <路径>` **均不产生标签**；仅 `--ref` 按序生成 `<Picture 1..K>` 与 `<Audio 1>`，文中标签数必与 `--ref` 数严格相等。禁同时喂两张有差异的生成脸当身份参考；若 V12 用 `--ref 母图.png --ref 定妆.png --pins none,0`，则 `<Picture 1>` 为母图、`<Picture 2>` 钉第 0 帧，定义须同步改。
   - **口型三写法（V13）**：**甲**（`--audio drive.wav`）**禁写 `<Audio 1>`**；**乙**（`--ref drive.wav --audio forced`）写 `<Audio 1>` 不写 `(S1)`/`<d>`；**丙（官方基准，同乙传参）**标 `<Audio 1>: fully_copy`，正文写 `<Subject 1> (S1)` + `<d>[Korean] 逐字锁定歌词原文</d>`（一字标点不改）。
4. 【事实】H3 官方参考模式的 `detailed_description` 标准长度是 **350–500 英文词**（80–150 词仅限带参考视频的换人任务），过短会丢蓄势与衣发余势（DEMO-R1 旧词仅 57–101 词，只剩慢推与微表情，`F1`）。静态特写只写 ~150 词会不会更好，还没测（V14）；T5 `--facefix` 的 `face.txt` 固定只写 1–2 句脸与表情。

---

## 3. 生图提示词规范与三引擎专属皮肤词表（覆盖 #14）

1. 【硬门禁】Qwen 2.1 生图以角色 LoRA 的触发词开头（`recipes.json` 的 `trigger_token`；没登记 LoRA 就不写。它只绑脸，衣服/发型/灯光/机位全写出），单脸参考只写 `from image 1`（判例 F47 写 `image 1, 2, 3` 出三张脸）。这些由程序写。换装试拍的模板：`Dress the person in image 1 in the <服装> shown in image 2. Keep their face, hair, hands, pose and the background exactly the same.`（全换加 `Replace everything they wear.`）。
2. 【硬门禁】三引擎皮肤与脸型词表严格分立，**严禁跨引擎混抄**（判例 F48 把冷调、半哑光、V 脸抄进 Qwen 2.1 致消瘦凹陷病态；`LookR5-A06` 写 `porcelain complexion` 变插画脸）。全项目只有这一张表：

| 引擎 | 正向脸型与皮肤词 | 该引擎严禁词 |
|---|---|---|
| **Qwen-Image-2.1** | `<脸颊>, <下巴>, <皮肤>`（`character.json` 里写的，空着就用中性的说法）+ `natural skin texture with fine pores and a few flyaway hairs` + `soft flattering frontal fill light on her face` | `V-line`、`cool-toned`、`semi-matte`、`dewy`、`porcelain`、`flawless`、`perfect face` |
| **MiniMax-H3-Image** | 点名六张原词含 `V-line`、`dewy`、`porcelain`、`cool-ivory`；I15 复现一字不改，改进一次只换一词 | 整段替换原质感串 |
| **MiniMax-H3 视频** | `healthy natural skin with fine pores and slight tone variation` | `flawless skin`、`porcelain`、`dewy`、磨皮词 |

3. 【经验规则】全身照写明头顶留约 `6%`、脚下留约 `5%`，歌词安静区用画内实物（素墙、暗影）描述；非剧情必笑镜用平静的脸。
   - 原因句：笑容词致身份分跌 `0.07–0.10`；漏写留白易裁脚，写排版词会画出假 UI 图标。
   - 判例：F19（全身裁脚）；F8（写 `UI margin` 画出假播放器图标）。
   - 自检问题：是否零 `UI/margin` 且鞋底接地完整入画？要笑的镜，用户在单子上看到了吗？
   - 失效条件：剧本指定笑容镜头或无脚部入画的中近景时。
4. 【经验规则】颜色和手，各写死一处。
   - 原因句：强调色会染到别的东西上（`F55`）；手从画面哪一边伸进来，决定它被画成左手还是右手（`F57`）。两条原因都还是推测。
   - 判例：DEMO 写了橙绳，靴子、车灯、手肘也变橙；S08 要右手，出来像左手。
   - 自检问题：强调色是否只绑在一件东西上，别的东西各有自己的颜色？手是否写了从哪一侧进画、拇指朝哪？
   - 失效条件：无强调色、手在画外。

---

## 4. 导演中英标准词汇表（附录 D.1–D.5，覆盖 #14、#15）

### 4.1 运镜（D.1，【事实】H3 官方词表）

英文由程序写，不要抄进 `clip_en`。单子的 `camera.move` 只认这 13 个词：`锁定 慢推 快推 慢拉 快拉 左移 右移 跟拍 左环绕 右环绕 上升 下降 手持`。下表是官方词的全貌，用来看懂和试拍。

- 【事实】句式：**`官方类型 + 幅度（with small/large amplitude，中等省）+ 速度（at slow/fast speed，正常省）`**。`Push In` 为机位移动，`Zoom` 仅变焦；一镜只写一个焦段（身份镜 `50–85 mm`，防近景广角大鼻 F23）。官方另含：`Zoom`、`Pan`、`Tilt`、`Roll`、`POV`、`Shake Strongly`。

| 中文 | 官方类型 | 英文写法 | 用在 |
|---|---|---|---|
| 慢推 | `Push In` | `The camera pushes in with small amplitude at slow speed toward her eyes.` | 情绪收紧 |
| 快推后停 | `Push In` → `Static` | `The camera pushes in at fast speed, then holds a static shot on a close-up.` | 钩子句 |
| 拉远揭示 | `Pull Out` | `The camera pulls out with large amplitude, revealing the whole stage.` | 段落开头 |
| 横移跟随 | `Tracking`、`Truck` | `In a tracking shot, the camera trucks right at her walking pace.` | 走位 |
| 半环绕 | `Arc Shot` | `The camera moves in an arc shot with large amplitude from her left shoulder to the front.` | 副歌 |
| 摇臂下降 | `Pedestal Down` | `The camera pedestals down with large amplitude from a high angle to her eye level.` | 大全景入场 |
| 低角仰拍 | `Static Shot` | `From near the floor looking up, the camera holds a static shot.` | 气势 |
| 手持跟拍 | `Tracking`、`Shake Slightly` | `In a tracking shot at shoulder height, the camera follows her and shakes slightly.` | 亲近感 |
| 穿过前景 | `Truck` | `The camera trucks left at slow speed past a blurred shoulder in the foreground.` | 换镜 |
| 锁定机位 | `Static Shot` | `The camera holds a static shot while she moves.` | 合成镜头 |

### 4.2 动作因果链（D.2，预备 → 爆发 → 余势；快舞约每 `0.5 s` 一节点）

这张表可以直接用进 `clip_en`。

| 中文 | 英文写法（首帧已在动，结尾必留余势） |
|---|---|
| 甩头回正 | `she lowers her chin, then snaps her head back to the front, hair swinging past her cheek and settling`（侧面会露出来，`shows` 要写全） |
| 手往前伸 | `she draws her hand back, reaches straight forward, fingers opening, then slowly pulls away` |
| 踩重拍 | `weight drops into her right foot on the beat, shoulders follow, jacket hem still moving` |
| 转身 | `her head turns first, then her shoulders; skirt keeps turning after she stops`（同上，`shows` 要写全） |
| 往前走 | `she is already walking, heel to toe, coat opening with each step` |
| 蹲下再起 | `knees bend, one hand brushes the floor, she rises in one continuous move` |
| 换气 | `she takes a short breath, collarbones lift, then sings` |
| 收尾 | `her hand drops, the chain keeps swinging, light slides off her shoulder` |

### 4.3 单通道先行表演（D.3，一次只让一个部位先动）

- 【事实】**眼神** `gaze shifts to the lens` ｜ **眉** `inner brows lift slightly` ｜ **嘴角** `one corner of her mouth lifts` ｜ **下巴** `chin dips` ｜ **呼吸** `a visible inhale` ｜ **肩** `shoulders release` ｜ **手** `fingers tighten on the sleeve`。
- “眼神”那一项归程序写，不放进 `clip_en`。其余的都能用。

### 4.4 光（D.4，写明位置/高度/方向/软硬/色温/承接面阴影）与材质（D.5）

- 【事实】**大柔光主光** `large soft key light from upper left, gentle falloff across her face` ｜ **硬光条** `a hard LED strip at shoulder height on the left, crisp shadow on the wall` ｜ **逆光轮廓** `strong backlight from behind and above, thin bright rim on hair and shoulders, face in shade` ｜ **光束** `narrow spotlight beams cutting through light haze, landing on the floor beside her` ｜ **屏幕光** `the LED wall behind her glows magenta and tints the edge of her jacket` ｜ **窗光** `daylight through one tall window on the right, shadow side still readable` ｜ **一次曝光** `the doorway light blooms to near white, then falls back`。
- 【硬门禁】**材质（禁写 `luxury` 空词）**：**厚呢** `heavy wool, deep folds` ｜ **丝缎** `silk satin with moving highlights` ｜ **牛仔** `stiff raw denim` ｜ **皮革** `smooth leather with broad soft reflections` ｜ **针织** `chunky ribbed knit` ｜ **纱** `sheer organza that lifts and floats` ｜ **金属** `brushed metal clasp` ｜ **亮片** `small sequins flickering as she moves` ｜ **皮肤** `healthy natural skin with fine pores and slight tone variation`。

---

## 5. 禁写清单与 CFG = 1 负面词真相（附录 D.6，覆盖 #14、#15）

1. 【硬门禁】正向提示词七类禁写项（大半 `lint` 会拦，艺人品牌名靠人看）：
   1. **合成感空话**：`masterpiece`、`8K`、`ultra-detailed`、`hyperrealistic`、`photorealistic`（只留在 I14 试拍的旧词里）、`Unreal Engine`、`award-winning`、`golden hour`、`f/1.2` 奶油虚化、`teal-orange`；`cinematic` 默认改用 `live-action`（待 V14）。
   2. **磨皮词**：`flawless skin`、`porcelain`、`perfect face`、`dewy`（仅 H3-Image 旧配方例外）。
   3. **画入穿帮词**：灯具品牌、`softbox`（曾 4 种子 3 张画出柔光箱）、`UI`、`margin`、`subtitle`、`logo`、分辨率/画幅数字、模型名/文件名。
   4. **人物静止死词**：写人禁 `holds still`、`motionless`、`dead stop`、`keep exact shape`（F2 致后半段死帧；写机位用 `holds a static shot` 合法）。
   5. **技术控制词**：遮罩（`mask`）、骨骼（`skeleton/pose`）、引导线（写“不要骨骼”也会画出线）。
   6. **否定与解剖冲突**：正向禁写“不要 X / 去掉了什么”；**严禁回头词与正面胸腹词同句**（F16 上身拧 180°，躯干偏角 `≤ 45°`）；**严禁写遮挡侧配饰**（F18）；定妆避免双臂交叉遮手（F17）。
   7. **红线词**：身体部位强调词；具体年龄与 `youthful`；真实艺人、品牌、作品名。
2. 【事实】**CFG = 1 负面词无效真相**：Tela H3 母版与加速档（`--cfg 1`）、`sd-cli` 结构趟/换装趟/H3-Image（`--cfg-scale 1`）均不跑无条件分支，**`--prompt-neg` / `-n` 写了完全不起作用**；仅 `CFG > 1`（I14 `3.5`、I2 `5`、T3 `4.5`）生效，`CFG = 1` 必须改为正向写清“该有什么”。

---

## 6. 一整镜口型提示词完整模板（附录 D.7 原文，写法丙）

- 【事实】配套命令为手册 07 `A1 + A8`（`--ref drive.wav --audio forced`）。注意：`<d>` 换 `song.json` 锁定原词（一字不改）；开场姿态必须与首帧一致；V12 若换母图作 `<Picture 1>`、定妆钉第 0 帧作 `<Picture 2>`，“第一帧”两处须同步改指 `<Picture 2>`。
- 更正（2026-12-23）：旧模板开头让她先看镜头下方、再抬眼。首帧没露全的眼睛，视频只能编；S17 是垂着眼开场，用户判斗鸡眼（`F73`，原因没单独试过）。现在改成第一帧就看着镜头，和 S02、S13 一样。

```text
subject_definitions:
<Subject 1> is the adult woman in <Picture 1>, with long dark hair parted in the centre and softly curled at the ends, healthy natural skin with fine pores, a short dark-green heavy wool jacket with a stand collar and four buttons, and a small silver ball stud on the upper cartilage of her own right ear.
<Picture 1> is the first frame of [Shot 1], a chest-up frontal view of <Subject 1> in front of a matte white curved wall.
<Audio 1> is the singing voice of <Subject 1> (S1) and is reused as the complete audio track.

summary:
[keyframe completion + reference generation + audio reuse] Starting from <Picture 1>, <Subject 1> looks into the lens and sings one line of <Audio 1> in a single continuous chest-up shot on a dark curved stage.

retention_analysis:
<Subject 1> (appears in [Shot 1]): fully_preserved - her face, its left-right asymmetry, skin tone, hair, jacket and silver ear stud stay exactly as defined.
<Picture 1> ([Shot 1] first frame): fully_preserved - the opening composition, pose and lighting are retained.
<Audio 1>: fully_copy - <Audio 1> is reused 1:1 as the target video's complete final audio track.

detailed_description:
The target video is a live-action music-video shot with low-key stage lighting, deep natural blacks and realistic skin texture.
[Shot 1] The shot begins from <Picture 1>, a chest-up frontal view of <Subject 1>, centred, seen from her own eye height, with both shoulders inside the frame, her chin level and her eyes already on the lens. About four metres behind her, the matte white curved wall falls into shadow at its edges, and a row of vertical light strips on it glows a steady magenta. A hard, warm strip light above the left side of the frame draws a crisp shadow of her jaw along her neck. A large soft light on the right lifts the shadow half of her face just enough to show the skin. A cold light behind and above her traces a thin rim on her hair and on the shoulder seams of the wool jacket. The air on the stage is clear.
Her eyes stay on the lens from the first moment, and the inner ends of her brows rise slightly. She takes a short visible breath through parted lips, the collar lifts with it, and the loose hair at her temples stirs.
<Subject 1> (S1) then sings the line reused from <Audio 1>, <d>[Korean] 이 줄에 확정된 가사 원문을 그대로 적는다.</d> Her mouth follows the voice syllable by syllable: the lips press fully together on each closed-lip consonant of the line, open tall on its long vowels, round on its rounded vowels, and relax where the voice pauses. Her jaw drops further on the stressed syllable, her cheeks lift with it, and the muscles of her neck tighten and release with the breath. On the stressed word she leans a few centimetres toward the lens; the collar shifts, and the curled ends of her hair swing forward over the shoulder seam and settle a moment after her body slows. The silver stud on her right ear catches the cold rim light once as her head tilts.
As the phrase ends, her lips close softly, her eyes stay on the lens, she blinks once, and her chin drifts a little to the side while her breathing remains visible in her shoulders and her hair keeps a small, fading sway. The magenta strips and the warm key light keep the same position and colour from the first moment to the last. The camera holds a static shot while she moves.

overall_soundscape:
The copied ambience layer from <Audio 1> continues throughout the target video: only the soft breaths between the sung phrases.

non_diegetic_music:
N/A
```

---

## 7. 送显卡前十项提示词体检清单（对齐 `lint` 15.9）

1. 【硬门禁】程序会查：① 6 段字段名与顺序；② `retention_analysis` 只用 4+4 受控词；③ `<Picture K>` / `image K` / `<Audio 1>` 数量与传入的参考严格相等（`--audio` 传法零 `<Audio 1>`）；④ `<d>` 与锁定歌词逐字逐标点相同；⑤ Qwen 2.1 无跨引擎禁词；⑥ 零 `8K/masterpiece/softbox/UI/margin` 和年龄；⑦ 零“回头+正胸”同句、零人物静止死词与否定句；⑧ `[Shot 1]` 无时间戳（多镜递增）。
2. 【经验规则】你自己看：① 单镜 1 个焦段、1 种运镜、1 个主动作；② `still_en` 写的姿势和灯光，跟单子的 `light`、`face_start`、`eyes_start` 是同一件事；③ 没写被遮挡那一侧的配饰；④ 没有身体强调词、艺人名、品牌名；⑤ 没指望负面词。
