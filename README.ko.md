<p align="center"><a href="https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/ko.html"><picture><source type="image/avif" media="(prefers-color-scheme: dark) and (prefers-reduced-motion: no-preference)" srcset="docs/readme/gates-dark.avif"><source media="(prefers-color-scheme: dark)" srcset="docs/readme/gates-still.webp"><source type="image/avif" media="(prefers-reduced-motion: no-preference)" srcset="docs/readme/gates-light.avif"><img width="100%" src="docs/readme/gates.webp" alt="붉게 달아오른 금속 문 아홉 개가 수면에서 차례로 솟아올라 거울처럼 식고, 마지막 문 뒤에서 세로 화면이 켜집니다"></picture></a></p>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/brow-dark.svg"><img height="22" src="docs/readme/brow-light.svg" alt="九闸 NineGates"></picture><br><a href="https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/ko.html"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/title-ko-dark.svg"><img width="846" src="docs/readme/title-ko-light.svg" alt="아홉 관문, 실사 MV 한 편"></picture></a></h3>

<p align="center">Tela 위에서 돌아가는 실사 MV 워크플로입니다. 곡 분석부터 납품까지 아홉 관문이 당신의 승인을 기다립니다. 영상은 MiniMax-H3, 스틸은 Qwen-Image 2.1, 모두 당신의 그래픽카드에서 돌아갑니다.</p>

<p align="center"><a href="https://j0912hq7-labs.github.io/NineGates-MV-Workflow-on-Tela/ko.html"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-site-ko-dark.svg"><img height="40" src="docs/readme/go-site-ko-light.svg" alt="공식 사이트"></picture></a>&nbsp;&nbsp;<a href="#install"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-install-ko-dark.svg"><img height="40" src="docs/readme/go-install-ko-light.svg" alt="원클릭 설치"></picture></a></p>

<p align="center"><a href="README.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/lang-zh-off-dark.svg"><img height="30" src="docs/readme/lang-zh-off-light.svg" alt="中文"></picture></a>&nbsp;<a href="README.en.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/lang-en-off-dark.svg"><img height="30" src="docs/readme/lang-en-off-light.svg" alt="English"></picture></a>&nbsp;<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/lang-ko-on-dark.svg"><img height="30" src="docs/readme/lang-ko-on-light.svg" alt="한국어"></picture></p>

<p align="center"><a href="ARCHITECTURE.md">아키텍처</a> &nbsp;·&nbsp; <a href="MODELS.md">연결할 수 있는 모델</a> &nbsp;·&nbsp; <a href="system/skills/live-action-mv/SKILL.md">규칙 원문 보기</a></p>

<p align="center"><sub>이 아홉 개의 문은 페이지를 위해 만든 3D 애니메이션이며, 워크플로로 찍은 화면이 아닙니다. 아래 숫자는 모두 실측값입니다. 연결된 문서와 매뉴얼, 명령 출력은 중국어로 되어 있습니다.</sub></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/speed-ko-dark.svg"><img width="846" src="docs/readme/speed-ko-light.svg" alt="한 컷, 202초에 마스터"></picture></h3>

<p align="center">4.46초, 107프레임, 1920×1088 립싱크 컷 하나가 RTX 5080 16 GB에서 마스터 등급으로 202.0초 걸리고, VRAM 최대 사용량은 8.33 GiB입니다. 프리비즈 등급은 103.7초, 데일리 등급은 119.2초입니다. 슈퍼샘플 등급은 2304×1344로 뽑은 뒤 1920×1080으로 줄이며, 371.8초가 걸리고 VRAM 최대 사용량은 11.36 GiB입니다. 캐릭터 스틸은 채택된 21장의 중앙값이 장당 141초입니다.</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/tiers-ko-dark.svg"><img width="846" src="docs/readme/tiers-ko-light.svg" alt="4.46초 컷 하나를 네 가지 영상 등급으로 뽑는 데 걸린 시간: 프리비즈 103.7초, 데일리 119.2초, 마스터 202.0초, 슈퍼샘플 371.8초"></picture></p>

<p align="center">작품 한 편을 통째로 돌려 본 적이 한 번 있습니다. 기획부터 완성본 두 가지까지 6시간 30분이 걸렸습니다. 스틸 41장, 컷 75개, 매트 8개, 30초와 45초 세로 ProRes 4444 마스터 두 편, 승인 기록 56건입니다.</p>

> [!IMPORTANT]
> **이 숫자는 시간과 개수이지, 품질이 아닙니다**\
> 그 전체 실행은 지켜보는 사람 없이 진행됐습니다. 스틸, 영상, 최종 검수 세 관문은 포괄적인 지시 한마디로 통과했고, 저는 아직 완성본을 직접 보지 못했습니다. 그래서 여기에는 걸린 시간과 개수만 적고, 보기에 어떤지는 적지 않습니다.

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/gates-ko-dark.svg"><img width="846" src="docs/readme/gates-ko-light.svg" alt="관문마다, 당신의 승인을 기다립니다"></picture></h3>

<p align="center">아홉 관문은 구간, 콘셉트, 애니매틱, 콘티와 조명, 스틸, 영상, 가편집, 그래픽과 효과, 최종 검수 순입니다. 스틸, 영상, 최종 검수는 반드시 직접 보셔야 합니다. 나머지 여섯 개는 한마디로 맡길 수 있고, 무엇을 골랐는지와 그 근거는 인수인계 기록에 남습니다.</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/flow-ko-dark.svg"><img width="846" src="docs/readme/flow-ko-light.svg" alt="아홉 관문: 구간, 콘셉트, 애니매틱, 콘티와 조명, 스틸, 영상, 가편집, 그래픽과 효과, 최종 검수. 스틸, 영상, 최종 검수는 직접 봐야 하고 나머지는 한마디로 맡길 수 있습니다"></picture></p>

<p align="center">승인은 대화에서 직접 하신 말만 인정합니다. 승인마다 원문, 범위, 파일의 SHA-256을 기록합니다. 파일이 바뀌면 승인은 무효가 됩니다. 승인을 철회하면 그 승인에 기대어 통과한 뒤 단계도 함께 무효가 됩니다.</p>

<p align="center">보기 좋은지는 당신이 정하고, 객관적인 오류는 프로그램이 막습니다. 얼굴이 바뀐 것, 팔다리가 더 생긴 것, 손가락이 많거나 끊어진 것, 다리와 신발이 녹아 붙은 것, 발이 신발에서 빠진 것, 서로 뚫고 들어간 것(클리핑)은 보이는 즉시 통과시키지 않으며, 고르라고 내놓지도 않습니다. 후보 스틸은 장마다 여덟 군데를 확대해 봅니다. 두 눈, 입, 양쪽 귀, 양손, 허리와 이음매, 무릎, 발과 신발, 발과 바닥입니다. 기록이 없으면 확인하지 않은 것으로 봅니다.</p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/solved-ko-dark.svg"><img width="846" src="docs/readme/solved-ko-light.svg" alt="무엇을 해결하나"></picture></h3>

| 예전에 자주 생기던 일 | 지금은 이렇게 합니다 |
| :--- | :--- |
| AI가 스스로 “승인됨”이라고 하고 다음으로 넘어갑니다 | 당신이 직접 한 말만 인정하고, 범위와 파일 해시와 함께 원문 그대로 기록합니다. “알겠습니다” 같은 말은 승인이 아닙니다 |
| 이미지를 고치다 보면 얼굴이 달라집니다 | 얼굴의 기준은 원본 이미지 한 장이고, 얼굴 유사도는 항상 그 원본과 비교합니다. 스틸은 구조, 의상, 얼굴, 부분 수정 네 번에 나눠 만들고, 한 번에 한 가지만 바꿉니다 |
| 입 모양이 노래와 맞지 않습니다 | 노래가 유일한 시계입니다. 24 fps, 48 kHz, 프레임당 2,000 샘플입니다. 보컬 스템이 입을 움직이고, 믹스는 마지막에 한 번만 깔며, 마스터 음원은 한 샘플도 바꾸지 않습니다 |
| 작업 두 개가 그래픽카드 하나를 두고 다툽니다 | GPU를 쓰는 작업은 모두 `LMV.cmd`와 하나의 잠금을 거칩니다. 잠금이 잡혀 있으면 기다리고, 남의 프로세스는 끄지 않습니다 |
| 모델이 어디서 왔는지, 남에게 보여 줘도 되는지 알 수 없습니다 | 모델마다 출처, 크기, SHA-256, 라이선스를 등록합니다. 출처 사슬의 고리 하나라도 “불가”나 “미확인”이면, 남에게 보여 줄 작품은 GPU로 보내지 않습니다 |
| AI 클라이언트를 바꾸면 처음부터 다시 설명해야 합니다 | Claude Code, Codex, Antigravity가 같은 규칙을 읽습니다. 인수인계 기록은 덧붙이기만 하고 덮어쓰지 않습니다 |
| 종료 코드가 0이면 “완성”이라고 보고합니다 | 실행됨, 기계 검사 통과, AI 확인, 당신의 승인은 서로 다른 네 가지이며, 보고할 때 따로 적습니다 |

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/fixed-ko-dark.svg"><img width="846" src="docs/readme/fixed-ko-light.svg" alt="50번의 실패, 모두 규칙과 차단으로"></picture></h3>

<p align="center">실패 기록은 50건이고, 그중 48건은 원인이 확인됐습니다. 기록마다 증상, 원인, 지금의 차단 방법이 적혀 있습니다. 작업을 시작하기 전에 <code>lint</code>가 관련된 예전 교훈 3건을 먼저 보여 줍니다.</p>

<div align="center">

| 스틸과 도구 | 얼굴, 포즈, 손, 액세서리 | 동작과 화면 | 편집과 접근 방식 | 절차 | 립싱크, 오디오, 측정 |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 15 | 11 | 8 | 7 | 5 | 4 |

</div>

| 번호 | 있었던 일 | 지금의 차단 방법 |
| :---: | :--- | :--- |
| F9 | 립싱크 클립 세 개에 모두 곡 첫머리의 오디오가 들어갔고, 아무도 듣지 않은 채 편집에 들어갔습니다 | 생성 후 파형 상호상관으로 구간 위치를 확인하고, 사람이 어느 소절인지 직접 듣습니다 |
| F10 | 온셋 엔벨로프(onset envelope)로 정렬했더니 22.9초 어긋난 것을 0.18초로 측정했습니다 | 오디오 위치는 원본 파형 상호상관으로만 찾고, 앞부분 무음은 건너뜁니다 |
| F13 | 앞 이미지를 이어서 고치다 보니 유사도가 0.88 → 0.86 → 0.78로 떨어졌습니다 | 새 스틸은 매번 원본 이미지에서 다시 시작하고, 완성된 스틸을 다시 고치지 않습니다 |
| F27 | 사용자의 말을 요약으로 바꿔 적었고, “알겠습니다”를 승인으로 처리했습니다 | 승인 기록에는 원문만 그대로 적고, “알겠습니다” 같은 단순 응답은 받지 않습니다 |
| F36 | 원본, 포즈 사진, 의상 사진을 한꺼번에 넣었더니 다리와 부츠가 붙었습니다 | 네 단계로 나누어 한 번에 한 가지만 바꾸고, 단계마다 따로 검사합니다 |
| F38 | 얼굴 유사도는 0.856으로 통과했는데 뒷발이 신발에서 빠져 있었습니다 | 얼굴 유사도와 여덟 군데 확대 검사를 따로 판정하고, 둘 다 통과해야 보여 드립니다 |
| F42 | 투명 그래픽 레이어를 프로세스 2개로 렌더링했더니 288프레임 중 44프레임이 빠졌습니다 | 투명 레이어는 프로세스 하나로만 렌더링하고, 끝나면 프레임마다 검증합니다 |
| F45 | 프리멀티플라이드 레이어를 스트레이트 알파로 합성해 가장자리가 검게 나왔습니다 | 레이어마다 알파 종류와 색 영역을 반드시 적습니다 |
| F46 | VAE를 512픽셀 타일로 디코딩했더니 보라색 세로줄이 얼굴을 지나갔습니다 | 기본값은 이미지 전체를 한 번에 디코딩하는 것입니다 |
| F50 | 0.72를 얼굴 유사도의 절대 기준으로 삼으면, 이미 승인된 14장 중 13장이 걸러집니다 | 통과, 재확인, 차단 세 구간으로 바꿨습니다. 기계는 분명히 다른 것만 막고, 대신 통과시키지 않습니다 |

<p align="center"><a href="system/skills/live-action-mv/data/failures.jsonl"><b>50건 전문</b></a> &nbsp;·&nbsp; <a href="system/skills/live-action-mv/manuals/15-repair.md">오류 코드와 재시도 규칙</a></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/arch-ko-dark.svg"><img width="846" src="docs/readme/arch-ko-light.svg" alt="입구 하나, 명령 30개"></picture></h3>

<p align="center">세 가지 AI 클라이언트가 같은 규칙을 읽고, 모든 작업을 <code>LMV.cmd</code>로 합니다. 그 뒤에는 승인 기록, GPU 잠금, 자산 등록부 세 가지가 있습니다. 그 아래에 자리 다섯 개가 있고, 자리마다 모델과 도구를 바꿀 수 있습니다.</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/layers-ko-dark.svg"><img width="846" src="docs/readme/layers-ko-light.svg" alt="아키텍처: Claude Code, Codex, Antigravity가 LMV.cmd의 명령 30개를 거치고, 승인 기록과 GPU 잠금과 등록부의 통제를 받아 영상, 스틸, 텍스트 인코더, 검수, 후반 다섯 자리로 이어집니다"></picture></p>

<p align="center"><a href="ARCHITECTURE.md"><b>아키텍처 전문</b></a></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/models-ko-dark.svg"><img width="846" src="docs/readme/models-ko-light.svg" alt="연결할 수 있는 모델"></picture></h3>

| 자리 | 지금 연결된 것 | 라이선스(등록부 기준) |
| :--- | :--- | :--- |
| 영상 | Tela 0.5.25와 MiniMax-H3: 메인 모델, 구조 제어, 영상·오디오 VAE | Tela는 BUSL-1.1, 모델은 MiniMax H3 Community License(미확인) |
| 가속과 업스케일 | 4, 6, 8스텝 가속 LoRA 5개, 잠재 공간 업스케일러 1개 | 2개는 배포 페이지에 Apache-2.0으로 표시되어 있지만 H3와 함께 쓰면 H3 라이선스가 적용됩니다. 나머지는 미확인 |
| 스틸 | stable-diffusion.cpp와 Qwen-Image 2.1: 메인 모델(제3자 양자화본), 구조 제어, 질감 보정 VAE | 엔진은 MIT, 모델은 Qwen Research License(연구와 평가 전용) |
| 텍스트 인코더 | Qwen3-VL 8B, 스틸과 영상이 하나를 같이 씁니다. Plato 키가 이를 H3에 연결합니다 | 미확인 |
| 검수 | AuraFace, buffalo_l, MediaPipe | Apache-2.0; 비상업 연구용; 미확인 |
| 후반 | FFmpeg 9.0.2(설치 프로그램에 포함), Blender와 OpenFilm(선택, 별도 설치) | 각자의 라이선스 |

<p align="center">모델을 바꾸는 일은 세 단계입니다. 먼저 등록부에 출처, 크기, SHA-256, 라이선스, 용도를 적습니다. 다음으로 <code>--trial</code>로 시험 촬영을 하며, 시험 촬영 결과물은 작품에 넣지 않습니다. 직접 보고 승인하시면 그때 정식 모델이 됩니다.</p>

> [!IMPORTANT]
> **모델은 이 저장소에 없으며, 라이선스는 직접 읽으셔야 합니다**\
> 설치 프로그램은 공개 저장소에서 내려받고, 라이선스 묶음마다 동의를 묻습니다. 그중 몇 개는 제3자가 다시 올리거나 양자화한 파일이며, 스틸 메인 모델이 그렇습니다. 등록부에는 MiniMax-H3 커뮤니티 라이선스가 EU, 영국, 한국, 미국을 제외하고(로컬 실행 포함) 매출 조건이 있으며 공개할 때 AI 생성물임을 표시해야 한다고 적혀 있고, Qwen-Image 2.1은 연구와 평가 전용이라고 적혀 있습니다. 지금 등록된 대로라면 기본 모델만 쓴 작품은 남에게 보여 주기 위한 관문을 통과하지 못하며, 혼자 보는 작품에도 같은 라이선스가 적용됩니다. 계신 지역과 용도에서 쓸 수 있는지는 라이선스 원문으로 확인해 주십시오.
>
> 이 저장소 자체는 아직 오픈소스 라이선스를 정하지 않았고 `LICENSE` 파일이 없습니다. [NOTICE.md](NOTICE.md)를 봐 주십시오.

<p align="center"><a href="MODELS.md"><b>모델별 저장소, 크기, 라이선스</b></a></p>

<br>

<a id="install"></a>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/install-ko-dark.svg"><img width="846" src="docs/readme/install-ko-light.svg" alt="설치는 세 단계"></picture></h3>

1. **저장소를 로컬 디스크에 둡니다**\
   ZIP을 내려받아 압축을 풀거나 `git clone` 합니다. 64비트 Windows 10 또는 11과 NVIDIA 그래픽카드가 필요합니다. 디스크는 75 GiB 이상 비워 두고, 작업 공간은 따로 남겨 두셔야 합니다.
2. **`install.cmd`를 더블클릭합니다**\
   먼저 받아 올 파일을 크기, 출처와 함께 모두 보여 주고, 동의하신 뒤에 시작합니다. Python 3.12, 검수 라이브러리, FFmpeg, Tela 0.5.25, 스틸 엔진은 내려받는 크기가 1.80 GiB이며, 모두 이 폴더 안에 설치되고 시스템은 건드리지 않습니다. 이어서 모델도 설치할지 묻습니다. 모델은 20개, 62.00 GiB이고 라이선스 묶음마다 확인하며, 확인하지 않은 묶음은 내려받지 않습니다. 파일마다 해시를 확인하고, 해시가 다른 파일은 지우고 멈춥니다.
3. **캐릭터를 등록하고 시작합니다**\
   직접 만든 캐릭터의 원본 이미지 여덟 장을 준비합니다. 파일 이름은 정해져 있으며 [INSTALL.md](INSTALL.md#5-登记角色)에 있습니다. 그런 다음 등록합니다.

   ```powershell
   .\install.cmd -Character <폴더> -CharacterSource "<이미지 출처>" -CharacterLicense "<라이선스>" -ConfirmRights
   ```

   이 폴더에서 Claude Code, Codex 또는 Antigravity를 열고 “MV 하나 만들어 줘”라고 말하면 됩니다. 먼저 `.\LMV.cmd status`를 실행해 어디까지 왔는지, 무엇을 정하셔야 하는지 알려 줍니다. 아직 설치되지 않은 것이 있으면 무엇이 없는지, 어떤 명령을 실행해야 하는지 알려 줍니다.

더블클릭 한 번으로 실행 환경, 엔진, 모델까지 설치할 수 있습니다. 두 가지는 여기에 들어 있지 않습니다. 캐릭터 등록에는 직접 준비한 이미지와 권리 확인이 필요하고, 포즈와 깊이 제어에는 패치를 적용한 스틸 엔진을 직접 빌드하셔야 합니다.

Python을 따로 설치할 필요가 없고, 관리자 권한도 필요 없습니다. macOS와 Linux 버전은 없습니다. 캐릭터는 직접 만든 성인 가상 인물이거나, 본인이 서면으로 동의한 성인이어야 합니다.

> [!IMPORTANT]
> **테스트한 것과 하지 않은 것**\
> Windows 11과 NVIDIA RTX 5080 16 GB에서만 실행해 봤습니다. 설치 프로그램은 오프라인 검사 132개를 통과했습니다. Windows PowerShell 5.1과 PowerShell 7에서 각각 두 번씩, 일반 경로와 공백·중국어가 들어간 경로에서 33개씩 돌린 결과입니다. 다운로드 주소 45개의 크기를 하나씩 확인했지만, 전체 다운로드를 처음부터 끝까지 돌려 보지는 않았습니다. 캐릭터 LoRA 없이 스틸을 만드는 경로는 이 공개판을 위해 새로 쓴 것이며, 아직 GPU에서 돌려 보지 않았습니다. 포즈와 깊이 제어에는 패치를 적용한 `sd-cli`가 필요하며 직접 빌드하셔야 합니다. 한 번에 빌드해 주는 스크립트는 없고, 패치는 [patches](patches)에 있습니다. 매뉴얼, 이 저장소의 다른 문서, 명령 출력은 중국어로만 되어 있습니다. 결정적 자체 테스트 14개 중 9개는 방금 복제한 저장소에서 바로 돌아가고, 나머지 5개는 모델, 캐릭터, 또는 제 컴퓨터의 작업 기록이 있어야 합니다. 여러 AI 클라이언트를 대상으로 한 시나리오 테스트는 이 공개판에서 다시 돌리지 않았습니다. 써 보셨다면 Issues에 결과를 알려 주십시오.

<p align="center"><a href="INSTALL.md">설치가 안 되거나 일부만 설치하고 싶을 때</a> &nbsp;·&nbsp; <a href="ARCHITECTURE.md">아키텍처</a> &nbsp;·&nbsp; <a href="MODELS.md">모델</a> &nbsp;·&nbsp; <a href="SHA256SUMS.txt">체크섬 목록</a></p>

<br>

<h3 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/chat-ko-dark.svg"><img width="846" src="docs/readme/chat-ko-light.svg" alt="MV 만들다 막히면, 연락 주세요"></picture></h3>

<p align="center">Issues에 글을 남기시거나, 제 프로필 페이지에서 WeChat을 찾아 주십시오. 중국어, 영어, 한국어 모두 괜찮습니다.</p>

<p align="center"><a href="https://github.com/j0912hq7-Labs/NineGates-MV-Workflow-on-Tela/issues/new/choose"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-issue-ko-dark.svg"><img height="40" src="docs/readme/go-issue-ko-light.svg" alt="Issues에 글 남기기"></picture></a>&nbsp;&nbsp;<a href="https://j0912hq7-labs.github.io/j0912hq7-Labs/ko.html#contact"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/go-me-ko-dark.svg"><img height="40" src="docs/readme/go-me-ko-light.svg" alt="제 프로필 페이지"></picture></a></p>

---

<sub>독립적으로 개발한 워크플로이며, Tela(sfumato-ai), MiniMax, Qwen, Pika와 소속이나 제휴 관계가 없습니다. <a href="NOTICE.md">저작권과 라이선스</a></sub>
