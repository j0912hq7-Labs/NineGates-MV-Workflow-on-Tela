<a href="https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/en.html"><picture><source type="image/avif" media="(prefers-reduced-motion: no-preference)" srcset="docs/media/readme.avif"><img width="100%" src="docs/media/readme.webp" alt="Nine lit rooms in a row, from deep blue to warm white, with a microphone standing at the far end"></picture></a>

# NineGates

**Nine gates to a live-action MV**. Nine steps from the song to delivery. After each one it stops and waits for your yes.

**[Website](https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/en.html)** · [Install](#install) · [Architecture](ARCHITECTURE.md) · [Models](MODELS.md) · [中文](README.md) · English · [한국어](README.ko.md)

<sub>The picture is a 3D animation made for this page, not workflow footage. Every number below was measured. The linked documents, the manuals and the command output are in Chinese.</sub>

<sub><a href="LICENSE">MIT (author’s work only)</a> · <a href="NOTICE.md">Scope and third-party notices</a></sub>

## 9.0: talk the way you talk

It used to take set phrases or the numbers on a card. Now the AI in the conversation reads what you mean, and the program checks the chat log to make sure you typed that sentence yourself before it books anything. Every entry is read back to you (translated here):

> You say: **Fine, shoot it like this.**\
> It answers: Booked (DEMO): K5 S01, S02, step 4 sheet: yes

> You say: **OK, but make the light darker.**\
> It answers: Booked (DEMO): instruction: “OK, but make the light darker.”

> You say: **Stop, that is it for today.**\
> It answers: Booked (DEMO): stop. GPU work for DEMO halts and unused budget is void. Say so to carry on, and I will ask again before stills or video

If it read you wrong, say so. That entry is void, and every later step that relied on it goes back too.

On the same 99 things I really said while making films, 8.0 read 31 correctly and 9.0 read 85. Stops I had not asked for went from 10 to 0. My own bar is 95% and this run scored 85.9%, so it did not pass, and 3 lines were booked with a yes I had not given. That is why every entry is read back. Only Claude Opus 5.6 has been tested so far.

> [!IMPORTANT]
> **Off until you turn it on**\
> The public edition ships accepting only the numbers on its cards. To talk freely, run `.\LMV.cmd show rules read` and answer 1 on the card. To hand over stills, video and GPU time as well, run `.\LMV.cmd show rules hand`. You can take either back at any time.

- **Hand over the whole film, and it asks you three times**. Before it starts, one card lists the steps and the GPU budget. Then whether the first still looks like her, and whether the finished film can go out. Those three are always yours.
- **One part of a song**. Short films of 30 or 35 seconds can go from start to delivery without using the whole song.
- **A yes is kept**. It is checked once and stored in the ledger. Delete the chat and it still counts.
- **Keys are masked first**. A key pasted into the chat is masked before anything is booked. A few shapes slip through, so please do not paste them.
- **Load only what is needed**. Compositing loads each clip as it is used, not all of them at once. This has not been measured on a full film yet.

## The nine gates

| Gate | What happens | Who says yes |
| :--- | :--- | :--- |
| **1 Song** | Count the beats and sections, then choose the whole song or one part | You can hand this over |
| **2 Idea** | Say what the film is about in one sentence | You can hand this over |
| **3 Animatic** | Stills or grey models over the whole song, to feel the rhythm first | You can hand this over |
| **4 Four sheets** | Shots, wardrobe, stage and light, fixed before anything is shot | You can hand this over |
| **5 Stills** | Candidates next to the reference face, and you pick one | Waits for your eyes first |
| **6 Video** | The dry vocal drives the mouth, and you watch before the edit | Waits for your eyes first |
| **7 Rough cut** | Cut points, transitions, rhythm | You can hand this over |
| **8 Graphics** | Lyrics, 3D, compositing | You can hand this over |
| **9 Delivery** | Finished once you have watched it | Always waits for your eyes |

Your exact words, their scope and the SHA-256 of the file are booked together. Change the file and the approval is void. Take it back, and every later step that relied on it is void too. The program stops what is plainly wrong: a swapped face, extra limbs, broken fingers, a leg fused into a boot, clipping. What looks good is up to you.

### What it guards for you

| What used to happen | What happens now |
| :--- | :--- |
| The AI says “approved” on its own and carries on | Only your own words count. They are logged verbatim with scope and file hash. “Got it” and “noted” are not approvals |
| The face drifts as the image is edited | One reference image defines the face, and every score is measured against it. Stills are made in four passes: structure, wardrobe, identity, details. One change per pass |
| The mouth does not match the song | The song is the only clock: 24 fps, 48 kHz, 2,000 samples per frame. The dry vocal drives the mouth, the mix is laid once at the end, and not a single sample of the master audio is altered |
| Two jobs fight over one GPU | Every GPU job goes through `LMV.cmd` and one lock. A taken lock means a queue. Nobody else’s process gets killed |
| Nobody can say where a model came from or whether its output may be shown to others | Each model is registered with source, size, SHA-256 and licence. One “no” or “unverified” link in the chain, and a film meant for others does not reach the GPU |
| A new AI client means explaining everything again | Claude Code, Codex and Antigravity read the same rules. The handoff record is append-only |
| Exit code 0 gets reported as “done” | “Ran”, “passed the machine checks”, “reviewed by the AI” and “approved by you” are four separate facts, and they are reported separately |

## Speed

One lip-synced shot of 4.46 seconds, 107 frames at 1920×1088, on one RTX 5080 16 GB. Stills have a median of 141 seconds each across the 21 that were picked.

| Tier | Time | VRAM peak |
| :--- | ---: | ---: |
| Previz | 103.7 s |  |
| Daily | 119.2 s |  |
| **Master** | **202.0 s** | **8.33 GiB** |
| Supersampled, 2304×1344 down to 1920×1080 | 371.8 s | 11.36 GiB |

A full MV has been run end to end once: 6 hours 30 minutes, 41 stills, 75 shots, 8 mattes, and two vertical masters of 30 and 45 seconds.

> [!IMPORTANT]
> **These numbers are time, not quality**\
> They were measured on version 7.1. Version 9.0 leaves the engine, models, recipes and prompts untouched, and it has not produced a single image or clip yet. That full run was unattended, and I have not watched the finished film myself.

## 78 failures, each now a rule

Every record names the symptom, the cause and the guard that now stops it, and 64 have a confirmed cause. Before any work starts, `lint` lists the past lessons that apply.

| No. | What went wrong | The guard now |
| :---: | :--- | :--- |
| F9 | Three lip-sync clips carried the opening of the song, and nobody listened before the edit | Check the waveform, then have a person listen |
| F13 | Editing one still from the next made her look less like herself each time | Every new still starts from the sheet, never from an old picture |
| F27 | My words were rewritten into a summary, and “got it” counted as a yes | Only what you typed counts, and “got it” does not |
| F72 | Props were judged first, and the pictures that looked most like her were dropped | Face first, then body, posture, hands and feet, props last |
| F73 | The score passed while her eyes were crossed | A score is a warning, never a pass |
| F75 | The AI chose the stills itself, and a whole batch of clips was rejected | One first, then one kind, then the rest |

[Every record](system/skills/live-action-mv/data/failures.jsonl) · [Failure codes and retry rules](system/skills/live-action-mv/manuals/15-repair.md)

## One entry point

Three AI clients read the same rules and work through `LMV.cmd`, 37 subcommands in all. The model or tool in each slot can be replaced: register its source, hash and licence, shoot a test with `--trial`, and once you have watched it and said yes it goes into production.

```mermaid
flowchart TB
  A["Claude Code"] --> L["LMV.cmd"]
  B["Codex"] --> L
  C["Antigravity"] --> L
  L --> D["Approval ledger"] & E["GPU lock"] & R["Asset registry"]
  D & E & R --> V["Video<br>Tela · MiniMax-H3"] & I["Stills<br>stable-diffusion.cpp · Qwen-Image 2.1"] & X["Text encoder<br>Qwen3-VL 8B"] & Q["QC<br>AuraFace · buffalo_l · MediaPipe"] & P["Post<br>FFmpeg · Blender · OpenFilm"]
```

[Full architecture](ARCHITECTURE.md)

## Models it works with

| Slot | Plugged in today | Licence, as registered |
| :--- | :--- | :--- |
| Video | Tela 0.5.25 with MiniMax-H3: main model, structure control, video and audio VAE | Tela is BUSL-1.1; the models are under the MiniMax H3 Community License, unverified |
| Speed-up and upscale | Five speed-up LoRAs for 4, 6 and 8 steps, one latent upscaler | Two are marked Apache-2.0 upstream and are still bound by the H3 licence when used with H3; the rest unverified |
| Stills | stable-diffusion.cpp with Qwen-Image 2.1: main model (a third-party quantised build), structure control, texture-fix VAE | The engine is MIT; the models are under the Qwen Research License, research and evaluation only |
| Text encoder | Qwen3-VL 8B, one copy shared by stills and video; a Plato key maps it to H3 | Unverified |
| QC | AuraFace, buffalo_l, MediaPipe | Apache-2.0; non-commercial research; unverified |
| Post | FFmpeg 9.0.2 (installed for you); Blender and OpenFilm (optional, installed separately) | Their own licences |

> [!IMPORTANT]
> **The models are not in this repository, and the licences are yours to read**\
> The installer downloads from public repositories and asks you licence by licence. Some of the files are third-party re-hosts or quantised builds. The registry records that the MiniMax-H3 community licence excludes the EU, the UK, Korea and the US, local use included, carries revenue conditions and requires published work to be labelled as AI-generated, and that Qwen-Image 2.1 is for research and evaluation only. As registered today, a film made with only the default models cannot pass the gate for showing it to others, and a film you keep to yourself is bound by the same licences.
>
> The [MIT licence](LICENSE) applies only to original work that j0912hq7-Labs owns and can license separately. Third-party code, models, weights and fonts retain their own terms. See [licence scope and third-party notices](NOTICE.md).

[Repository, size and licence of every model](MODELS.md)

<a id="install"></a>

## Three steps to install

1. **Put the repository on a local drive**\
   Download the ZIP and unpack it, or `git clone`. You need 64-bit Windows 10 or 11 and an NVIDIA GPU. Leave at least 75 GiB free, plus room for your jobs.
2. **Double-click `install.cmd`**\
   It lists every file it will fetch, with size and source, and starts only after you agree. The runtime and engines are a 1.80 GiB download and all go inside this folder, with nothing installed system-wide. It then asks about the models: 20 of them, 62.00 GiB, confirmed licence by licence. Every file is hash-checked, and a mismatch is deleted and stops the run.
3. **Register your character and start**\
   Prepare eight reference images of your own character. The file names are in [INSTALL.md](INSTALL.md#5-登记角色). Then register them:

   ```powershell
   .\install.cmd -Character <folder> -CharacterSource "<where the images come from>" -CharacterLicense "<licence>" -ConfirmRights
   ```

   Open Claude Code, Codex or Antigravity in this folder and say “make a music video”. It runs `.\LMV.cmd next` first and tells you where things stand and what is waiting for you.

   Before the first GPU job you answer a tool card. Run `.\LMV.cmd evals` (eight test suites, about 5 hours on my PC), then `.\LMV.cmd show tools`. To skip the tests, run `.\LMV.cmd show tools --open`: the card says they were not run, and the same card turns on free speech and hand-over.

No separate Python, no administrator rights, and no macOS or Linux version. The character must be an adult virtual person you created, or an adult who has agreed in writing. Pose and depth control need a patched stills engine that you build yourself; the patch is in [patches](patches).

### What has been tested and what has not

Every self-test of the public edition ran on a copy without engines or models, and none is left failing. The installer has 140 checks and the audio cutter 162. I tried 333 ways around the rules: 23 failed the first run, and all passed after the fix. The ledger passed 121 of 128, and the other 7 were skipped because they need my own old records. The main suite skipped 5 of its 14 groups for want of reference images, models or my old jobs. A pretend 35-second film went from the song to delivery with stand-in engines for stills and video, and real editing, compositing and delivery. Version 9.0 has not made a real still or a real clip yet, and the real downloads and installation have not been run. Prompts always say “she”, so male characters are not supported yet.

## Stuck? Come and ask

Open an [issue](https://github.com/j0912hq7-Labs/NineGates-MV-Workflow-on-Tela/issues/new/choose), or find my WeChat on [my home page](https://j0912hq7-labs.github.io/j0912hq7-Labs/en.html#contact). Chinese, English and Korean are all fine.

---

<sub>An independent workflow, not affiliated with or endorsed by Tela (sfumato-ai), MiniMax, Qwen or Pika. [Copyright and licences](NOTICE.md)</sub>
