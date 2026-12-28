# 8 · 歌词、图形和特效（第⑧关）

## 这一步要什么

在用户点过头的粗剪上加歌词字、标题、3D 和特效，切点一帧不动，再给他看一遍整片。

## 开始前要有什么

1. 整首粗剪⑦的卡，用户点过头。30 秒样片那张卡不算整首。
2. 先跑 `.\LMV.cmd next`。能不能开始听它的，不要自己判断。

## 怎么做

命令里的 `项目名` 换成这部片子的，`show` 后面也加 `--project 项目名`。

1. **先定少数几样**。全片特效 3 到 5 种，其中一种做到最好。照 `templates\vfx.json` 写 `vfx.json`，每一层记来源、许可、哈希和参数。不是在这里做出来的层、颜色表，还有页面和 3D 里用到的图、字体、模型、`.blend`，照 [credits.json](../templates/credits.json) 在项目的 `credits.json` 里写一条；自己画的写自己，许可写“自有”。他没选过的定妆和视频，藏在层里面也不收。
2. **能让视频模型直接拍出来的，不后期贴**。碰到人、有遮挡的，贴得最假。人的脸和身体不许再用别的模型改。
3. **要下载就先停**。字体、素材、抠人模型本机没有的，列出大小、来源、许可问用户，不自己下。
4. **歌词和标题**（字一律在这里排，不让图片或视频模型画字）：
   - 页面放 `projects\项目名\graphics\lyric_ch1\`，一段歌词一个文件夹。程序自己登记；改一版换一个文件名，他点过头的程序不让盖掉。
   - 渲染：`.\LMV.cmd mg --render projects\项目名\graphics\lyric_ch1 --out projects\项目名\graphics\lyric_ch1.mov`。字移动得快才加 `--motion-blur`。
   - 检查：`.\LMV.cmd mg --qc projects\项目名\graphics\lyric_ch1.mov --expected-frames 192 --lyrics projects\项目名\plan\song.json --out-frame 1200 --face-track projects\项目名\track.json --brand projects\项目名\brand.json --project 项目名`。`--out-frame` 是这一层从歌的第几帧开始，和 `edit.json` 里一样；只有一种文字就加 `--langs ko`。照 [brand.json](../templates/brand.json) 写 `fonts`，每种字体写真的 `font_file`，没有它不算查过缺字。
   - 歌名、标题没人唱：不写 `--lyrics` `--out-frame`，写 `--words "层上的字"`。
   - 漏帧、残影、缺字、出安全区、压脸，有一样就重做。每个字的文件都查过，⑧的卡才做得出来；歌词改了、这一层挪了位置，重查一遍。
5. **3D**：任务照 [blender.json](../templates/blender.json) 写进 `var\jobs\作业名\blender.json`。
   - 先查：`.\LMV.cmd render3d --job var\jobs\作业名\blender.json --project 项目名 --plan`
   - 没报错再去掉 `--plan` 正式渲。Blender 不做人。`--cpu-test` 是试渲，不用显卡，出来的东西进不了片子。
6. **抠人**：先跑 `.\LMV.cmd matte --probe` 看本机能用哪种。纯色背景用 `--method chromakey`。没装的会写“未检查”，换做法。
   - 看三底色图：`.\LMV.cmd matte --contact-sheet projects\项目名\检查.png --fg 源片.mp4 --matte 遮罩文件夹`
7. **跟踪**：`.\LMV.cmd track --input 源片.mp4 --out projects\项目名\track.json --tracker pyrlk --id screen --points "0.4,0.3;0.6,0.3"`。要避开脸就加 `--face`。
8. **把层写进 `edit.json` 的 `layers`**。每层都要有 `file sha256 out_frame frames source_in alpha domain blend stage matte`：
   - 歌词：`straight` `display` `over` `graphics`；
   - Blender 的 EXR：`premultiplied` `linear`，光束用 `light`，实物用 `over`，`stage` 写 `composite`。
9. 查时间线，再出一版：
   - `.\LMV.cmd cuts --edit projects\项目名\edit.json --project 项目名`
   - `.\LMV.cmd post --project projects\项目名 --mode preview --out projects\项目名\renders\特效版_v1.mov`
10. 自己先查：每个有特效的镜头放大 200% 看边缘、脖子、头发、手；数手数人；和没加特效时比，脸有没有变。
11. 做卡：`.\LMV.cmd show fx --file projects\项目名\renders\特效版_v1.mov`

## 交给用户的卡

先写毛病，写明在第几秒；再写下面这句；最后原样放带标记的几行和片子，后面什么都不加，也不另外问他：多一个问题，他回的“可以”就不算数。

写在那几行前面：“请从头看到尾，留意四样：字看不看得清、挡没挡脸、唱完走得干不干净；贴上去的东西像不像本来就在那里；她的脸和身体有没有变样；哪一个多余，想拿掉。”

发完就停。他回了就跑 `.\LMV.cmd next`，照技能第二节处置他的话。“可以，但是……”不算同意：照他说的改好，重新做卡。

## 过不了怎么办

|毛病|怎么改|
|---|---|
|黑边、白边|先查透明写法对不对，再把遮罩往里收 2 到 4 像素|
|脖子、肩膀被切一刀|遮罩沿着人的轮廓走，不用一条横线封口|
|白天压成夜，人发灰|补一层侧后方的亮边，不要只压暗|
|字挡脸、看不清|挪位置或换小一号，不加发光|
|加了还是假|拿掉。少一样比假一样好|
|（程序说）切点和⑦不一样|照它说的那一镜改回去再出一版；真要这样剪，先把新的粗剪给他看|
|（程序说）有来路不明的文件|自己渲的，重新渲一次；别处来的，在 `credits.json` 里写一条，再跑同一条命令|
|画面本身不行|特效盖不住。告诉用户要重选或重出那一镜|

- 动了切点，就回第⑦关重新给用户看粗剪。
- 改过的片子是新文件，要重新做卡。
- 他说“特效你来定”：记成代办请求，代办卡（`show hand --steps fx`）点了头，照样做卡再 `decide`。

## 要查数字时看哪本

- 歌词、标题、字幕：[09](../manuals/09-motion-graphics.md)
- 3D、灯光、光束：[10](../manuals/10-blender-stage.md)
- 叠层、抠人、跟踪：[11](../manuals/11-vfx-composite.md)
