<p align="center"><a href="https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/en.html"><picture><source type="image/avif" media="(prefers-color-scheme: dark) and (prefers-reduced-motion: no-preference)" srcset="docs/readme/gates-dark.avif"><source media="(prefers-color-scheme: dark)" srcset="docs/readme/gates-still.webp"><source type="image/avif" media="(prefers-reduced-motion: no-preference)" srcset="docs/readme/gates-light.avif"><img width="100%" src="docs/readme/gates.webp" alt="Nine red-hot metal gates rise one by one out of the water and cool to mirror chrome; a vertical screen lights up behind the last one"></picture></a></p>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/brow-dark.svg"><img height="22" src="docs/readme/brow-light.svg" alt="九闸 NineGates"></picture><br><a href="https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/en.html"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/title-en-dark.svg"><img width="846" src="docs/readme/title-en-light.svg" alt="Nine gates, one live-action MV"></picture></a></h3>

<p align="center">A live-action MV workflow on Tela. From the song to the final master, nine gates wait for your yes. MiniMax-H3 for video, Qwen-Image 2.1 for stills, all on your own GPU.</p>

<p align="center"><a href="https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/en.html"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-site-en-dark.svg"><img height="40" src="docs/readme/go-site-en-light.svg" alt="Visit the website"></picture></a>&nbsp;&nbsp;<a href="#install"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-install-en-dark.svg"><img height="40" src="docs/readme/go-install-en-light.svg" alt="One-click install"></picture></a></p>

<p align="center"><a href="README.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/lang-zh-off-dark.svg"><img height="30" src="docs/readme/lang-zh-off-light.svg" alt="中文"></picture></a>&nbsp;<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/lang-en-on-dark.svg"><img height="30" src="docs/readme/lang-en-on-light.svg" alt="English"></picture>&nbsp;<a href="README.ko.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/lang-ko-off-dark.svg"><img height="30" src="docs/readme/lang-ko-off-light.svg" alt="한국어"></picture></a></p>

<p align="center"><a href="ARCHITECTURE.md">Architecture</a> &nbsp;·&nbsp; <a href="MODELS.md">Models</a> &nbsp;·&nbsp; <a href="system/skills/live-action-mv/SKILL.md">Read the rules</a></p>

<p align="center"><sub>The nine gates are a 3D animation made for this page, not footage from the workflow. Every number below was measured. The linked documents, the manuals and the command output are in Chinese.</sub></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/speed-en-dark.svg"><img width="846" src="docs/readme/speed-en-light.svg" alt="One shot, master tier in 202 seconds"></picture></h3>

<p align="center">One lip-synced shot of 4.46 seconds, 107 frames at 1920×1088, takes 202.0 seconds at the master tier on an RTX 5080 16 GB, with a VRAM peak of 8.33 GiB. The previz tier takes 103.7 seconds and the daily tier 119.2. The supersampled tier renders at 2304×1344 and scales down to 1920×1080 in 371.8 seconds, with a VRAM peak of 11.36 GiB. Identity stills have a median of 141 seconds each across the 21 that were picked.</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/tiers-en-dark.svg"><img width="846" src="docs/readme/tiers-en-light.svg" alt="Time to render one 4.46-second shot at four video tiers: previz 103.7 s, daily 119.2 s, master 202.0 s, supersampled 371.8 s"></picture></p>

<p align="center">A full MV has been run end to end once: 6 hours 30 minutes from plan to two finished cuts. 41 stills, 75 shots, 8 mattes, 30-second and 45-second vertical ProRes 4444 masters, and 56 entries in the approval ledger.</p>

> [!IMPORTANT]
> **These numbers are time and counts, not quality**\
> That full run was unattended. The stills, video and acceptance gates were passed on one blanket instruction, and I have not watched the finished film myself. So this page reports how long and how many, not how it looks.

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/gates-en-dark.svg"><img width="846" src="docs/readme/gates-en-light.svg" alt="Every gate waits for your yes"></picture></h3>

<p align="center">The nine gates are sections, concept, animatic, storyboard and lighting, stills, video, rough cut, graphics and effects, and acceptance. Stills, video and acceptance have to be reviewed by you. The other six can be delegated in one sentence, and what was chosen, and why, goes into the handoff record.</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/flow-en-dark.svg"><img width="846" src="docs/readme/flow-en-light.svg" alt="Nine gates: sections, concept, animatic, storyboard and lighting, stills, video, rough cut, graphics and effects, acceptance. Stills, video and acceptance must be reviewed by you; the rest can be delegated in one sentence"></picture></p>

<p align="center">Only what you say yourself in the conversation counts as an approval. Each one is stored with your exact words, its scope and the SHA-256 of the file. Change the file and the approval is void. Take it back, and every later step that relied on it is void too.</p>

<p align="center">You decide what looks good. The program stops what is plainly wrong: a swapped face, extra limbs, extra or broken fingers, a leg fused into a boot, a foot slipping out of its shoe, clipping. Those are never passed, and never handed to you as options. Every candidate still is checked at eight spots: eyes, mouth, both ears, both hands, waist and seams, knees, feet and shoes, feet on the ground. No record means no check.</p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/solved-en-dark.svg"><img width="846" src="docs/readme/solved-en-light.svg" alt="What it solves"></picture></h3>

| What used to happen | What happens now |
| :--- | :--- |
| The AI says “approved” on its own and carries on | Only your own words count. They are logged verbatim with scope and file hash. “Got it” and “noted” are not approvals |
| The face drifts as the image is edited | One reference image defines the face, and every score is measured against it. Stills are made in four passes: structure, wardrobe, identity, details. One change per pass |
| The mouth does not match the song | The song is the only clock: 24 fps, 48 kHz, 2,000 samples per frame. The dry vocal drives the mouth, the mix is laid once at the end, and not a single sample of the master audio is altered |
| Two jobs fight over one GPU | Every GPU job goes through `LMV.cmd` and one lock. A taken lock means a queue. Nobody else’s process gets killed |
| Nobody can say where a model came from or whether its output may be shown to others | Each model is registered with source, size, SHA-256 and licence. One “no” or “unverified” link in the chain, and a film meant for others does not reach the GPU |
| A new AI client means explaining everything again | Claude Code, Codex and Antigravity read the same rules. The handoff record is append-only |
| Exit code 0 gets reported as “done” | “Ran”, “passed the machine checks”, “reviewed by the AI” and “approved by you” are four separate facts, and they are reported separately |

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/fixed-en-dark.svg"><img width="846" src="docs/readme/fixed-en-light.svg" alt="50 failures, each now a rule or a guard"></picture></h3>

<p align="center">The failure library holds 50 records, 48 with a confirmed cause. Each one names the symptom, the cause and the guard that now stops it. Before any work starts, <code>lint</code> lists the three most relevant past lessons.</p>

<div align="center">

| Stills and tools | Identity, pose, hands, accessories | Motion and picture | Editing and approach | Process | Lip-sync, audio, measurement |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 15 | 11 | 8 | 7 | 5 | 4 |

</div>

| No. | What went wrong | The guard now |
| :---: | :--- | :--- |
| F9 | Three lip-sync clips all carried the audio from the top of the song, and went into the cut unheard | After rendering, waveform cross-correlation confirms the passage, then a person listens to confirm which line it is |
| F10 | Aligning on the onset envelope measured a 22.9-second offset as 0.18 seconds | Audio is located by raw waveform cross-correlation only, skipping the silent intro |
| F13 | Chaining edits from one still to the next dropped similarity 0.88 → 0.86 → 0.78 | Every new still starts again from the reference image, never from a finished still |
| F27 | The user’s words were rewritten into a summary, and “got it” was taken as approval | The ledger stores exact words only, and bare acknowledgements like “got it” or “ok” are refused |
| F36 | Reference image, pose photo and wardrobe photo fed together fused a leg into a boot | Four passes, one change each, each with its own gate |
| F38 | The identity score passed at 0.856 while the back foot had slipped out of its shoe | Identity score and the eight-spot check are judged separately, and both must pass before you see it |
| F42 | A transparent graphics layer rendered by 2 processes dropped 44 of 288 frames | Transparent layers render in one process and every frame is verified afterwards |
| F45 | A premultiplied layer composited as straight alpha left black edges | Every layer must declare its alpha type and colour domain |
| F46 | Decoding the VAE in 512-pixel tiles left a purple vertical seam across the face | The whole image is decoded in one go by default |
| F50 | Treating 0.72 as a hard identity limit would have rejected 13 of 14 stills already accepted | Three bands instead: pass, review, block. The machine blocks only clear mismatches, and never approves a still for you |

<p align="center"><a href="system/skills/live-action-mv/data/failures.jsonl"><b>All 50 records</b></a> &nbsp;·&nbsp; <a href="system/skills/live-action-mv/manuals/15-repair.md">Failure codes and retry rules</a></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/arch-en-dark.svg"><img width="846" src="docs/readme/arch-en-light.svg" alt="One entry point, 30 commands"></picture></h3>

<p align="center">Three AI clients read the same rules and do all their work through <code>LMV.cmd</code>. Behind it sit three safeguards: the approval ledger, the GPU lock and the asset registry. Below them are five slots, and the model or tool in each slot can be replaced.</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/layers-en-dark.svg"><img width="846" src="docs/readme/layers-en-light.svg" alt="Architecture: Claude Code, Codex and Antigravity go through the 30 commands of LMV.cmd, governed by the approval ledger, the GPU lock and the registry, down to five slots: video, stills, text encoder, QC and post"></picture></p>

<p align="center"><a href="ARCHITECTURE.md"><b>Full architecture</b></a></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/models-en-dark.svg"><img width="846" src="docs/readme/models-en-light.svg" alt="Models you can plug in"></picture></h3>

| Slot | Plugged in today | Licence, as registered |
| :--- | :--- | :--- |
| Video | Tela 0.5.25 with MiniMax-H3: main model, structure control, video and audio VAE | Tela is BUSL-1.1; the models are under the MiniMax H3 Community License, unverified |
| Speed-up and upscale | Five speed-up LoRAs for 4, 6 and 8 steps, one latent upscaler | Two are marked Apache-2.0 upstream and are still bound by the H3 licence when used with H3; the rest unverified |
| Stills | stable-diffusion.cpp with Qwen-Image 2.1: main model (a third-party quantised build), structure control, texture-fix VAE | The engine is MIT; the models are under the Qwen Research License, research and evaluation only |
| Text encoder | Qwen3-VL 8B, one copy shared by stills and video; a Plato key maps it to H3 | Unverified |
| QC | AuraFace, buffalo_l, MediaPipe | Apache-2.0; non-commercial research; unverified |
| Post | FFmpeg 9.0.2 (installed for you); Blender and OpenFilm (optional, installed separately) | Their own licences |

<p align="center">Replacing a model takes three steps. Register its source, size, SHA-256, licence and purpose. Shoot a test with <code>--trial</code>, and nothing from a test goes into a film. Once you have watched it and said yes, it becomes the production model.</p>

> [!IMPORTANT]
> **The models are not in this repository, and the licences are yours to read**\
> The installer downloads from public repositories and asks you licence by licence. Some of the files are third-party re-hosts or quantised builds, and the main stills model is one of them. The registry records that the MiniMax-H3 community licence excludes the EU, the UK, Korea and the US, local use included, carries revenue conditions and requires published work to be labelled as AI-generated, and that Qwen-Image 2.1 is for research and evaluation only. As registered today, a film made with the default models cannot pass the gate for showing it to others, and a film you keep to yourself is bound by the same licences. Whether your region and your use are covered is in the licence text, so please read it.
>
> This repository itself has no open-source licence yet and no `LICENSE` file. See [NOTICE.md](NOTICE.md).

<p align="center"><a href="MODELS.md"><b>Repository, size and licence of every model</b></a></p>

<br>

<a id="install"></a>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/install-en-dark.svg"><img width="846" src="docs/readme/install-en-light.svg" alt="Three steps to install"></picture></h3>

1. **Put the repository on a local drive**\
   Download the ZIP and unpack it, or `git clone`. You need 64-bit Windows 10 or 11 and an NVIDIA GPU. Leave at least 75 GiB free, plus room for your jobs.
2. **Double-click `install.cmd`**\
   It first lists every file it will fetch, with size and source, and starts only after you agree. Python 3.12, the QC libraries, FFmpeg, Tela 0.5.25 and the stills engine are a 1.80 GiB download and all go inside this folder, with nothing installed system-wide. It then asks whether to go on to the models: 20 of them, 62.00 GiB, confirmed licence by licence, and a group you do not confirm is not downloaded. Every file is hash-checked, and any file whose hash does not match is deleted and stops the run.
3. **Register your character and start**\
   Prepare eight reference images of your own character. The file names are fixed and are listed in [INSTALL.md](INSTALL.md#5-登记角色). Then register them:

   ```powershell
   .\install.cmd -Character <folder> -CharacterSource "<where the images come from>" -CharacterLicense "<licence>" -ConfirmRights
   ```

   Open Claude Code, Codex or Antigravity in this folder and say “make a music video”. It runs `.\LMV.cmd status` first and tells you where things stand and what is waiting for you. If something is not installed yet, it says what is missing and which command to run.

One double-click installs the runtime, the engines and the models. Two things are outside it: registering a character needs your own images and your confirmation of rights, and pose and depth control need a patched stills engine that you build yourself.

No separate Python and no administrator rights are needed. There is no macOS or Linux version. The character must be an adult virtual person you created, or an adult who has agreed in writing.

> [!IMPORTANT]
> **What has been tested and what has not**\
> It has only run on Windows 11 with an NVIDIA RTX 5080 16 GB. The installer passes 132 offline checks: Windows PowerShell 5.1 and PowerShell 7 each run 33 checks twice, once in a plain path and once in a path with a space and Chinese characters. All 45 download addresses were checked for size, but the full download has not been run end to end. The stills path without a character LoRA was written for this public edition and has not been run on a GPU yet. Pose and depth control need a patched `sd-cli` that you build yourself, with no one-step build script, and the patch is in [patches](patches). The manuals, the other documents in this repository and the command output are in Chinese only. Of 14 deterministic self-test suites, 9 run on a fresh clone, and the other 5 need the models, a character, or job recordings from my own machine. The multi-client scenario tests were not re-run on this public edition. If you try it, tell me how it went in Issues.

<p align="center"><a href="INSTALL.md">Install problems, or a partial install</a> &nbsp;·&nbsp; <a href="ARCHITECTURE.md">Architecture</a> &nbsp;·&nbsp; <a href="MODELS.md">Models</a> &nbsp;·&nbsp; <a href="SHA256SUMS.txt">Checksums</a></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/chat-en-dark.svg"><img width="846" src="docs/readme/chat-en-light.svg" alt="Stuck on an MV? Talk to me"></picture></h3>

<p align="center">Open an issue, or find my WeChat on my profile page. Chinese, English and Korean are all fine.</p>

<p align="center"><a href="https://github.com/j0912hq7-Labs/NineGates-MV-Workflow-on-Tela/issues/new/choose"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-issue-en-dark.svg"><img height="40" src="docs/readme/go-issue-en-light.svg" alt="Open an issue"></picture></a>&nbsp;&nbsp;<a href="https://j0912hq7-labs.github.io/j0912hq7-Labs/en.html#contact"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-me-en-dark.svg"><img height="40" src="docs/readme/go-me-en-light.svg" alt="My profile page"></picture></a></p>

---

<sub>An independent workflow, not affiliated with or endorsed by Tela (sfumato-ai), MiniMax, Qwen or Pika. <a href="NOTICE.md">Copyright and licences</a></sub>
