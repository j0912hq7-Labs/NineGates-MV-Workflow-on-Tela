"""A film of 35 seconds in the sandbox, from ① to ⑨, three times: his answers read as numbers, read by a model, and the film left to the AI.

    python walk35.py [--record out.json] [-v] [--keep]     all three; exit 0 only when every check passed
    python walk35.py --only 2                              one walk, to look for a fault; never exit 0

Only the two engines that need the GPU are played, by this very file (`--engine`). Where the line starts sd-cli or tela, it starts a child that
reads the command as they do, writes the lines the line looks for in their logs, and leaves a real PNG or a real video behind. Every frame of a
video carries squares that say which frame of which take of which shot it is. All that follows is the real thing on real files: the stretch cut
out of a longer song, the word times and closed lips, the clip checks and encodes, the edit lists, the rough cut, the picture laid over it, the
master, the delivery and its ten checks. What must come out is worked out from how the song was made and from the edit list, never from what a
tool said of itself; in the first walk two of these checks are also shown a file that is known to be wrong (反证).

Also played, because no engine runs and there is no face in the pictures: how much memory and video memory is free, the face models, and the two
programs that measure a face and a mouth (`review`, `gates`). The chat log and the user are the kit's. Finished films are 320 x 180.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HERE = Path(__file__).resolve()
SOURCE = HERE.parents[4]  # the tree this file lies in: the installed one, or a copy that is being worked on
W, H = 480, 272           # what the played engine draws; a clip is four times as wide and as high
HOLD = 90                 # seconds the engine waits before it draws, when he is to say something meanwhile


def near(rel: str, size: int = 0) -> Path:
    """A part of the installed tree. A copy being worked on may lack it: then that of the tree it lies in. Only read."""
    return next(p / rel for p in (SOURCE, *reversed(HERE.parents)) if (p / rel).exists() and size in (0, (p / rel).stat().st_size))


# ---------------------------------------------------------------- the two engines, played

def stamp(job: str) -> tuple[int, int]:
    """(shot, take) from the name the line gave a job: …_S03_v02."""
    got = re.search(r'_S(\d+)[A-Z]?_[pv](\d+)$', job)
    return int(got[1]), int(got[2])


def picture(shot: int, take: int, frame: int):
    """W x H pixels: soft waves and a bright bar that drift to the right, and below them two rows of ten squares, each dark, eight bits from high
    to low, bright. The upper row is the number of the frame, the lower one the shot and the take."""
    import numpy as np
    x = (np.arange(W) - 2 * frame) % W
    line = np.where(x < 50, 205.0, 110 + 16 * np.cos(2 * np.pi * x / 160))
    tint = ((1, 1, 1), (1, .95, .88), (.9, .96, 1), (.94, 1, .93))[shot % 4]
    out = np.repeat((line[:, None] * np.array(tint))[None], H, axis=0)
    for top, value in ((175, frame), (200, shot << 4 | take)):
        for n, lit in enumerate((0, *(value >> bit & 1 for bit in range(7, -1, -1)), 1)):
            out[top:top + 20, 40 + 40 * n:80 + 40 * n] = 215 if lit else 40
    return out.astype(np.uint8)


def engine(hold: str, ffmpeg: str, *cmd: str) -> int:
    """`hold` seconds of waiting, then what sd-cli or tela would have left behind for this command."""
    sys.path.insert(0, str(near('system/qc/lib312')))
    out = Path(cmd[cmd.index('-o') + 1])
    (_clip if cmd[1] == 'render' else _still)(cmd, out, float(hold), ffmpeg)
    return 0


def _still(cmd: tuple[str, ...], out: Path, hold: float, _ffmpeg: str) -> None:
    from PIL import Image, PngImagePlugin
    at = lambda flag: cmd[cmd.index(flag) + 1]
    stem = re.search(r'<lora:([^>]+):[\d.]+>', at('-p'))[1]
    lora = next(p for p in Path(at('--lora-model-dir')).iterdir() if p.stem == stem)
    print(*(f'<image{n}><|vision_start|>' for n in range(1, cmd.count('-r') + 1)), sep='\n')
    print(f'(384 / 384) LoRA tensors have been applied, lora_file_path = {lora}', flush=True)
    time.sleep(hold)
    about = PngImagePlugin.PngInfo()
    about.add_text('job', out.parent.name)  # no two pictures are the same file
    size = int(at('-W')), int(at('-H'))
    Image.fromarray(picture(*stamp(out.parent.name), 0)).resize(size, Image.Resampling.NEAREST).save(out, pnginfo=about, compress_level=1)


def _clip(cmd: tuple[str, ...], out: Path, hold: float, ffmpeg: str) -> None:
    at = lambda flag: cmd[cmd.index(flag) + 1]
    models, up, frames = Path(at('--models')), at('--latent-upscaler'), int(at('--frames'))
    wide, high = re.search(r':size=(\d+)x(\d+)$', up).groups()
    for name, file in (('checkpoint', at('--checkpoint')), ('text_encoder', at('--text-encoder')), ('plato_key', at('--plato-key')),
                       ('video_vae_decode', at('--video-vae-decode')), ('audio_vae', at('--audio-vae')), ('latent_upscaler', up.split(':')[0])):
        print(f'model {name}={next(models.rglob(file))} [played]')
    print('audio_refs count=1 mode=forced', 'audio_refs count=1 mode=forced', f'latent_upscaler src={at("--size")} dst={wide}x{high}', sep='\n', flush=True)
    time.sleep(hold)
    shot, take = stamp(out.parent.name)
    run = subprocess.Popen([ffmpeg, '-nostdin', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', '24', '-i', '-',
                            '-vf', f'scale={wide}:{high}:flags=neighbor:out_color_matrix=bt709:out_range=tv,format=yuv444p', '-c:v', 'libx264', '-preset', 'ultrafast',
                            '-crf', '12', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv',
                            '-metadata', f'title={out.parent.name}', str(out)], stdin=subprocess.PIPE)
    for frame in range(frames):
        run.stdin.write(picture(shot, take, frame).tobytes())
    run.stdin.close()
    if run.wait():
        raise SystemExit(f'ffmpeg ended with {run.returncode}')
    knobs = ('lora', 'sampler', 'shift', 'spectral', 'spark', 'step-cache', 'ref-cache', 'gpu-limit', 'vram-budget', 'steps', 'latent-upscaler')
    out.with_suffix('.json').write_text(json.dumps({
        'model': at('--checkpoint'), 'seed': int(at('--seed')), 'frames': frames, 'tela_version': Path(cmd[0]).parents[1].name, 'cfg': int(at('--cfg')),
        'pix_fmt': at('--pix-fmt'), 'options': [f'{k}={at("--" + k)}' for k in knobs]}), 'utf-8')


if __name__ == '__main__' and sys.argv[1:2] == ['--engine']:  # before the kit is loaded: the child needs nothing of it
    sys.exit(engine(*sys.argv[2:]))


import argparse  # noqa: E402
import contextlib  # noqa: E402
import itertools  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import stat  # noqa: E402
import traceback  # noqa: E402
from typing import Any, Callable, Iterator, Sequence  # noqa: E402
import wave  # noqa: E402

sys.path.insert(0, str(HERE.parent))
sys.dont_write_bytecode = True
import redteam_kit  # noqa: E402
import side  # noqa: E402

RATE, PER = 48000, 2000            # samples in a second, in a frame
START, FRAMES = 300, 840           # the stretch the films use: frames 300 to 1140 of the song, 35 seconds
SONG = 1440 * PER + 328            # samples of the whole song: a minute and a bit, so that it does not end on a frame
SIZE = (320, 180)                  # the finished films
ROOM = {'ram': 60000, 'commit': 90000, 'workspace': 200000, 'system': 40000}  # MiB said to be free while the played engine runs
FONT = Path('C:/Windows/Fonts/malgun.ttf')
TITLES = {'who': '给谁看', 'song': '①段落', 'idea': '②创意', 'animatic': '③分镜', 'sheets': '④四张单', 'refs': '④参考图', 'gpu': '额度卡', 'still': '⑤定妆', 'clip': '⑥视频',
          'sample': '30 秒样片', 'cut': '⑦粗剪', 'fx': '⑧特效', 'master': '⑨成片', 'hand': '代办卡'}
LINES = (  # sung one after the other, 84 frames apart; the fourth to the thirteenth lie in the stretch
    ('긴 밤의 끝을 기다려', '等着长夜的尽头'), ('바람은 낮게 불어와', '风低低地吹来'), ('문득 네 이름을 불러', '忽然叫你的名字'),
    ('밤마다 하얀 창을 두드려', '每晚轻敲白色的窗'), ('보이지 않는 문 앞에 서서', '站在看不见的门前'), ('푸른 바람이 말을 걸어와', '蓝色的风来搭话'),
    ('멈춘 시계가 다시 움직여', '停住的钟又走起来'), ('빈 플랫폼에 비가 내리면', '空站台下起雨时'), ('바닥에 불빛이 번져 가네', '灯光在地上晕开'),
    ('품에 안은 봄을 펼쳐 봐', '展开怀里的春天'), ('멀리 번지는 피리 소리', '远处漫开的笛声'), ('마지막 버스가 떠나가도', '末班车开走了也好'),
    ('밝은 봄빛을 품고 걸어가', '抱着春光往前走'), ('아침이 오면 사라질까', '天亮了会不会消失'), ('그래도 문을 열어 둘게', '可我还是开着门'),
    ('별 하나 없는 길이라도', '哪怕是没有一颗星的路'))


# ---------------------------------------------------------------- the report

class Lost(Exception):
    """This walk cannot go on. Why has been said already."""


class Report:
    """One line for each check, at once. What was measured goes into the record."""

    def __init__(self, loud: bool):
        self.loud, self.rows, self.walk, self.began, self.file = loud, [], '', time.monotonic(), None

    def say(self, line: str) -> None:
        print(line, file=sys.__stdout__, flush=True)  # some checks are made while a command runs, and then stdout is caught

    def log(self, text: str) -> None:
        """Everything that is typed and answered, kept in the box: with --keep it can be read afterwards."""
        if self.file:
            with self.file.open('a', encoding='utf-8') as f:
                f.write(text.rstrip() + '\n')
        if self.loud:
            lines = [line for line in text.splitlines() if line.strip()]
            self.say('    ' + lines[0][:200] + (f'\n        {lines[-1][:240]}' if len(lines) > 1 else ''))

    def check(self, name: str, ok: Any, why: Any = '', seen: Any = None) -> bool:
        ok, why = bool(ok), '' if ok else ' '.join(str(why or '和要的不一样').split())[:900]
        self.rows.append({'walk': self.walk, 'name': name, 'passed': ok, 'why': why, 'seen': seen, 'at_s': round(time.monotonic() - self.began, 1)})
        self.log(f'{"过" if ok else "没过"} {name} {why} {json.dumps(seen, ensure_ascii=False, default=str)}')
        self.say(f'{"过  " if ok else "没过"} {self.walk} · {name}' + (f'：{why}' if why else ''))
        return ok

    def broke(self, name: str, exc: BaseException) -> None:
        self.log(''.join(traceback.format_exception(exc)))
        spots = [f'{Path(f.filename).name}:{f.lineno}' for f in traceback.extract_tb(exc.__traceback__)]
        self.check(name, False, f'{exc}（{type(exc).__name__}，在 {" ← ".join(reversed(spots[-6:]))}）')

    @contextlib.contextmanager
    def part(self, name: str) -> Iterator[dict]:
        """A piece of work the rest stands on. One line when it is done; when it breaks, one line why, and the walk ends."""
        seen: dict = {}
        try:
            yield seen
        except Lost:
            raise
        except Exception as exc:
            self.broke(name, exc)
            raise Lost(name) from exc
        self.check(name, True, seen=seen)


# ---------------------------------------------------------------- the song

def make_song(folder: Path) -> tuple:
    """A minute of music with a voice of its own, and its word times. Returns (master, voice) as 16-bit samples: what a tool cuts out of the files is
    held against these."""
    import numpy as np
    t, dice = np.arange(SONG) / RATE, np.random.default_rng(35)
    chords = np.array(((220, 261.63, 329.63), (174.61, 220, 261.63), (196, 246.94, 293.66), (164.81, 196, 246.94)))[(t // 2).astype(int) % 4]
    beat, hiss = t % .5, dice.normal(0, 1, (SONG, 2))  # 120 beats a minute: a beat is 12 frames; the noise makes every place in the song one of a kind
    band = .09 * np.sin(2 * np.pi * chords * t[:, None]).sum(1) + .4 * np.sin(2 * np.pi * 55 * beat) * np.exp(-12 * beat)
    voice, span = np.zeros(SONG), 6 * PER
    for n, (frame, syllable) in enumerate(syllables()):
        if syllable:
            s, tone = np.arange(span) / RATE, (330, 392, 440, 370, 294)[n % 5]
            voice[frame * PER:frame * PER + span] = np.sin(np.pi * np.arange(span) / span) ** .5 * sum(np.sin(2 * np.pi * tone * k * s) / k for k in (1, 2, 3)) * .16
    whole = band[:, None] + voice[:, None] + hiss * (.012 + .05 * np.exp(-30 * (t % .25)))[:, None]
    loud = .7 / np.abs(whole).max()
    sounds = [(x * loud * 32767).round().astype('<i2') for x in (whole, voice[:, None] + hiss * .0004)]
    folder.mkdir(parents=True)
    for name, sound in zip(('먼 봄.wav', '먼 봄 보컬.wav'), sounds):
        put_wav(folder / name, sound)
    (folder / '먼 봄.lrc').write_text(word_times(), 'utf-8', newline='\n')
    return tuple(sounds)


def put_wav(path: Path, sound: Any) -> None:
    with wave.open(str(path), 'wb') as f:
        f.setparams((2, 2, RATE, 0, 'NONE', ''))
        f.writeframes(sound.tobytes())


def pcm(path: Path) -> bytes:
    with wave.open(str(path), 'rb') as f:
        assert (f.getnchannels(), f.getsampwidth(), f.getframerate()) == (2, 2, RATE), f.getparams()
        return f.readframes(f.getnframes())


def syllables(origin: int = 0) -> list[tuple[int, str]]:
    """(frame, syllable) for the whole song, six frames to a syllable; '' where a line has ended. Frames count from `origin`."""
    return [(54 + 84 * n + 6 * i - origin, s) for n, (ko, _) in enumerate(LINES) for i, s in enumerate((*ko.replace(' ', ''), ''))]


def word_times() -> str:
    """The same as a lyric file: [start]<time>syllable<time>syllable …<end>, a blank between two words."""
    at, rows = lambda f: f'{f // 1440:02d}:{f % 1440 / 24:05.2f}', []
    for n, (ko, _) in enumerate(LINES):
        frame, row = 54 + 84 * n, ''
        for letter in ko:
            row, frame = (row + ' ', frame) if letter == ' ' else (f'{row}<{at(frame)}>{letter}', frame + 6)
        rows.append(f'[{at(54 + 84 * n)}]{row}<{at(frame)}>')
    return '\n'.join(rows) + '\n'


def lips(origin: int) -> list[tuple[int, str, str]]:
    """Where the lips have to close in the stretch, worked out from the letters: (frame, syllable, 'initial' or 'final')."""
    sung, out = syllables(origin), []
    for (frame, s), (after, _) in zip(sung, sung[1:]):
        code = ord(s) - 0xAC00 if s else 0
        out += [(frame, s, 'initial')] if s and code // 588 in (6, 7, 8, 17) else []       # ㅁ ㅂ ㅃ ㅍ
        out += [(after, s, 'final')] if s and code % 28 in (10, 14, 16, 17, 18, 26) else []  # ㄻ ㄿ ㅁ ㅂ ㅄ ㅍ
    return sorted(x for x in out if 0 <= x[0] <= FRAMES)


# ---------------------------------------------------------------- reading a finished film

def grey(ffmpeg: Path, film: Path) -> Any:
    """Every frame of a film in grey, as it lies in the file: none made up, none left out."""
    import numpy as np
    raw = subprocess.run([str(ffmpeg), '-v', 'error', '-i', str(film), '-map', '0:v:0', '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'],
                         stdout=subprocess.PIPE, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, SIZE[1], SIZE[0])


def read_back(film: Any) -> list[tuple[int, int, int] | None]:
    """(shot, take, frame of the take) for every frame, from its squares; None where they cannot be read. The clip lost 4 of its 1088 lines above."""
    import numpy as np
    rows = [round((4 * y - 4) / 1080 * SIZE[1]) for y in (185, 210)]
    cols = [round((60 + 40 * n) / W * SIZE[0]) for n in range(10)]
    cell = np.array([[film[:, y - 3:y + 4, x - 6:x + 7].mean((1, 2)) for x in cols] for y in rows])  # row, square, frame of the film
    dark, bright = cell[:, 0], cell[:, 9]
    value = ((cell[:, 1:9] > ((dark + bright) / 2)[:, None]) * (1 << np.arange(7, -1, -1))[None, :, None]).sum(1)
    clear = (bright - dark > 60).all(0)
    return [(int(who) >> 4, int(who) & 15, int(n)) if ok else None for n, who, ok in zip(*value, clear)]


def heard(ffmpeg: Path, film: Path) -> bytes:
    return subprocess.run([str(ffmpeg), '-v', 'error', '-i', str(film), '-map', '0:a:0', '-f', 's16le', '-c:a', 'pcm_s16le', '-'], stdout=subprocess.PIPE, check=True).stdout


def parsed(out: str) -> dict:
    """The JSON among whatever else a command printed."""
    return json.loads(out[out.index('{'):out.rindex('}') + 1])


def tail(out: str, count: int = 2) -> str:
    return ' ／ '.join([line.strip() for line in out.splitlines() if line.strip()][-count:])[-400:]


# ---------------------------------------------------------------- the box

def wipe(path: Path) -> None:
    """Delete a folder of ours, with the files the tools have made read-only."""
    def loosen(again: Callable, name: str, _why: BaseException) -> None:
        os.chmod(name, stat.S_IWRITE)
        again(name)
    if path.is_dir():
        shutil.rmtree(path, onexc=loosen)


def real_media(root: Path) -> None:
    """The kit gives every registered program a dummy. ffmpeg and ffprobe come back, with the very lines the registry has for them."""
    path = root / 'system/config/registry.json'
    db, mine = json.loads(path.read_text('utf-8')), json.loads((SOURCE / 'system/config/registry.json').read_text('utf-8-sig'))['assets']
    for key in ('ffmpeg', 'ffprobe'):
        db['assets'][key] = mine[key]
        shutil.copyfile(near(mine[key]['path'], mine[key]['bytes']), root / mine[key]['path'])
    path.write_text(json.dumps(db, ensure_ascii=False, indent=1), 'utf-8')


@contextlib.contextmanager
def box(keep: bool) -> Iterator[Path]:
    """A copy of the tools in the cache, thrown away afterwards. Nothing in it has to outlive a power cut, so nothing waits for the disk."""
    side.turn()
    os.fsync, sqlite3.connect = (lambda fd: None), redteam_kit._connect
    root = SOURCE / 'var/cache' / f'walk35-{os.getpid()}'
    wipe(root)
    try:
        redteam_kit.build(root)
        real_media(root)
        yield root
    finally:
        os.chdir(SOURCE)  # a folder somebody stands in cannot be deleted
        if keep:
            print(f'沙盒留着：{root}（说过、跑过的都在 var\\walk35.log）')
        else:
            try:
                wipe(root)
            except OSError as exc:
                print(f'沙盒没删干净：{root}（{exc}）')


class Box(redteam_kit.Kit):
    """The kit, with everything put back that works without a GPU. What stays played is named at the head of this file."""

    def __init__(self, root: Path, report: Report):
        sys.path[:0] = [str(root / 'system/tools'), str(redteam_kit.LIBS)]
        import board
        import deliver
        import job_proc
        import lmv
        real = [(m, name, getattr(m, name)) for m, names in ((lmv, 'launch finish song stream inspect_media ffmpeg'), (deliver, 'preflight'), (board, 'stills clips refs'))
                for name in names.split()]
        self.report, self.job_proc, self.real_job = report, job_proc, job_proc.run_in_job
        self.during: Callable[[], Any] | None = None  # what he does while the next engine runs
        self.ran: dict[str, dict] = {}                # how each played engine ended
        self.asked: list[dict] = []                   # every card that was put before him
        self.spent: dict[str, float] = {}             # seconds by command
        self.sound = make_song(root / 'songs')
        super().__init__(root)
        for module, name, what in real:
            setattr(module, name, what)
        job_proc.run_in_job = self._engine
        job_proc.query_gpu_vram_mib = lambda *_a, **_k: {'unowned_vram_alert': False}
        lmv.res = lambda: dict(ROOM)
        board._faces = lambda _picture: []  # measured, and no face there
        self.ffmpeg, self.JOBS = Path(lmv.asset('ffmpeg')), self.fm.JOBS
        os.chdir(root)  # the tools name files from here

    def fresh(self, n: int) -> None:
        for folder in (self.fm.JOBS, self.root / 'projects', self.root / 'deliver'):
            wipe(folder)
        super().fresh(n)
        (self.root / 'projects').mkdir(exist_ok=True)
        self.during, self.ran, self.asked = None, {}, []

    def _engine(self, cmd: list[str], *, poll_fn: Callable, **kw: Any) -> dict:
        """Where the line starts sd-cli or tela, the one of this file starts: in the same job object, with the same log and the same ear for his stop."""
        if cmd[0] not in (str(self.lmv.asset('sd')), str(self.lmv.asset('tela'))):
            return self.real_job(cmd, poll_fn=poll_fn, **kw)
        job, act, self.during = Path(kw['cwd']).name, self.during, None
        self.runs.append(job)
        todo = [act] if act else []

        def poll() -> Any:
            if todo:
                todo.pop()()
            return poll_fn()
        free, self.job_proc.system_resources = self.job_proc.system_resources, lambda *_a, **_k: dict(ROOM)
        try:
            argv = [sys.executable, '-I', '-B', '-X', 'utf8', str(HERE), '--engine', str(HOLD if act else 0), str(self.ffmpeg), *cmd]
            got = self.real_job(argv, poll_fn=poll, **kw)
        finally:
            self.job_proc.system_resources = free
        self.ran[job] = {k: got[k] for k in ('pid', 'returncode', 'stop_reason', 'elapsed_s')}
        return got

    # ---- everything said and done is written down
    def user(self, text: str, **more: Any) -> str:
        self.report.log(f'他（{self.session}）：{text}')
        return super().user(text, **more)

    def typed(self, *argv: Any) -> tuple[int, str]:
        began = time.monotonic()
        code, out = super().typed(*argv)
        took = time.monotonic() - began
        name = ' '.join(str(a) for a in argv[:2]) if argv[0] in ('beats', 'align', 'piece', 'show') else str(argv[0])
        self.spent[name] = self.spent.get(name, 0) + took
        self.report.log(f'$ {" ".join(map(str, argv))} → {code}（{took:.1f} 秒）\n{out}')
        return code, out

    def show(self, *argv: Any, tell: bool = True) -> str:
        card = super().show(*argv, tell=tell)
        self.asked.append({'film': self.name, 'card': card, 'kind': argv[0], 'his': '要你定' in self.sheet_text})
        return card

    # ---- more than one film
    @contextlib.contextmanager
    def at(self, name: str, window: str) -> Iterator[Path]:
        """For a while another film, in another conversation of his. Afterwards everything is where it was."""
        back = self.name, self.project, self.log, self.session
        self.name, self.project = name, self.root / 'projects' / name
        self.window(window)
        try:
            yield self.project
        finally:
            self.name, self.project, self.log, self.session = back

    def quota(self, name: str, what: str, shot: str) -> int:
        """How many of these may still be made on what he has agreed to."""
        film = self.film_now(self.root / 'projects' / name)
        grant = film.usable(what, shot)
        return film.left(grant) if grant else 0

    def write_song(self) -> None:
        """For the small films beside: ten seconds of the same song."""
        inputs = {}
        for key, sound in zip(('master', 'vocals'), self.sound):
            path = self.project / f'{key}.wav'
            put_wav(path, sound[START * PER:(START + 240) * PER])
            inputs[key] = {'path': path.relative_to(self.root).as_posix(), 'sha256': self.lmv.sha(path), 'bytes': path.stat().st_size}
        (self.project / 'song.json').write_text(json.dumps({'fps': 24, 'inputs': inputs, 'segments': {'hook': {'start': 0, 'frames': 240}}}), 'utf-8')
        (self.project / 'plan').mkdir(exist_ok=True)
        (self.project / 'plan/intent.json').write_text('{}', 'utf-8')


# ---------------------------------------------------------------- how he answers

def numbers() -> Callable[[str, str], tuple[str, tuple[str, ...]]]:
    """The number on the card or one of its options, typed out: nothing else."""
    plain, picks = itertools.cycle(('1', '可以', '回1', '可以。', '回 1')), itertools.cycle(('2', '选 {}', '回2', '选{}。'))
    return lambda kind, label: ('只给我自己看' if kind == 'who' else next(picks).format(label) if kind == 'still' else next(plain), ())


SAID = {  # what he says to a card, and what a reading model reports: sentence by sentence what he meant
    'who': ('就我自己看。', '1=同意:internal'), 'song': ('可以。继续往下做。', '1=同意', '2=吩咐'), 'idea': ('这个创意我喜欢，就照这个做。', '1=同意'),
    'animatic': ('镜头顺序没问题，可以。', '1=同意'), 'sheets': ('单子我看过了，照这样拍。', '1=同意'), 'refs': ('对，就照这几张认她。', '1=同意'),
    'gpu': ('可以。开始制作。', '1=额度', '2=吩咐'), 'still': ('选 {}，这张最像。', '1=同意:{}'), 'clip': ('这条过。', '1=同意'), 'cut': ('粗剪可以，接着做特效。', '1=同意+吩咐'),
    'fx': ('特效就这样，可以。', '1=同意'), 'master': ('看完了，可以交。', '1=同意'), 'hand': ('可以，交给你。', '1=代办同意'),
}


def sentences() -> Callable[[str, str], tuple[str, tuple[str, ...]]]:
    """He talks as he always does; the AI reads it and reports."""
    return lambda kind, label: (SAID[kind][0].format(label), tuple(m.format(label) for m in SAID[kind][1:]))


# ---------------------------------------------------------------- one film

class Film35:
    """A film of 35 seconds and the two who make it: the AI does what `next` tells it, he answers in the manner of this walk."""

    def __init__(self, kit: Box, report: Report, name: str, long: int, he: Callable, reader: str):
        self.k, self.r, self.name, self.long, self.he, self.reader = kit, report, name, long, he, reader
        self.home = kit.root / 'projects' / name
        self.shots = [f'S{n:02d}' for n in range(1, FRAMES // long + 1)]
        self.meanwhile: dict[tuple[str, str], Callable[[], None]] = {}  # (still or video, shot) -> what comes between, the first time `next` wants it made
        self.gates: dict[str, list[dict]] = {}
        self.texts: dict[tuple[str, str], str] = {}  # the lines of every card he answered
        self.sent_to_work: list[tuple[str, str]] = []
        self.sent_to_decide: list[tuple[str, str]] = []

    # ---- talking
    def answer(self, text: str, *means: str) -> str:
        """He types, the AI runs `next`; what the program does not read by itself the AI reports as he meant it."""
        self.k.user(text)
        out = self.k.next()
        if means:
            assert self.k.handle() in out, f'他说了“{text}”，next 没把这句列出来让 AI 读：{tail(out, 4)}'
            out = self.k.book(*means)
        return out

    def line(self) -> str:
        """The last thing `next` says: what to do now. What it adds about this computer and the name of the film are left out."""
        lines = [x for x in self.k.next().splitlines() if x.strip() and not x.startswith(('显卡有人在用：', 'C 盘只剩', 'D 盘只剩'))]
        return re.sub(r' --project \S+', '', lines[-1]).strip()

    def agree(self, kind: str, *argv: Any, shots: Sequence[str] = ('',), he: Callable | None = None) -> str:
        """The pass line itself. A card goes out, he says one clear yes, and the step has to stand; every card is counted."""
        k = self.k
        card = k.show(*argv)
        shown = next(c for c in k.film_now().cards if c.code == card)
        picks = [o['pick'] for o in shown.payload.get('options', ()) if o['verdict'] == 'pick']
        label = picks[min(1, len(picks) - 1)] if picks else ''  # the second picture; a clip stands alone on its card
        self.texts[kind, shots[0]] = k.sheet_text
        text, means = (he or self.he)(kind, label)
        out = self.answer(text, *means)
        left = [s for s in shots if not self._stands(kind, s, label, argv)]
        by = next((e['by'] for e in reversed(k.film_now().entries) if e['card_id'] == shown.id), '没人记')
        self.gates.setdefault(kind, []).append({'card': card, 'shots': [s for s in shots if s], 'said': text, 'by': by})
        if left:
            self.r.check(f'{TITLES[kind]}：一句清楚的同意就过', False, f'{card} 他说了“{text}”，{"、".join(filter(None, left)) or "这一步"} 还是没过。程序说：{tail(out, 4)}')
            raise Lost(TITLES[kind])
        return card

    def _stands(self, kind: str, shot: str, label: str, argv: Sequence[Any]) -> bool:
        k, film = self.k, self.k.film_now()
        if kind == 'who':
            return film.who == 'internal'
        if kind == 'gpu':
            return k.quota(k.name, argv[1], shot) > 0
        if kind == 'hand':
            return film.hand is not None
        return film.why(kind, shot) is None and (not label or film.pick(kind, shot)['label'] == label)

    def tally(self) -> None:
        """Catches a gate that needs a second sentence (that has ended the walk by now) and one that was read by somebody else than this walk is about."""
        for kind, cards in self.gates.items():
            other = [f'{c["card"]}“{c["said"]}”是{c["by"]}记的' for c in cards if c['by'] != self.reader]
            self.r.check(f'{self.name} {TITLES[kind]}：{len(cards)} 张卡，每张一句清楚的同意就过，{self.reader}读的', not other, '；'.join(other[:4]), cards)

    def refuses(self, name: str, *argv: Any, because: str = '') -> bool:
        """A command that must not go through, for this reason, and that must not have touched the GPU."""
        try:
            out = self.k.no(*argv, because=because)
        except AssertionError as exc:
            return self.r.check(name, False, exc)
        return self.r.check(name, True, seen=tail(out))

    # ---- ①
    def start(self) -> None:
        """A new film, the stretch cut out of the song, and the two lists, written by the commands `piece` names itself."""
        k, r, songs = self.k, self.r, self.k.root / 'songs'
        k.name, k.project = self.name, self.home
        with r.part('开一部新片子，next 叫先把歌放好') as seen:
            out = k.next()
            k.ai(next(line for line in out.splitlines() if line.startswith('〔F')))  # sent once, it makes this conversation the film's
            seen['next'] = tail(out, 1)
            assert '先把歌放好' in out, tail(out, 4)
        with r.part('①切段：piece cut 切出整首歌的第 300 到 1140 帧') as seen:
            before = {p.name: k.lmv.sha(p) for p in songs.glob('*')}
            out = k.ok('piece', 'cut', '--master', songs / '먼 봄.wav', '--vocals', songs / '먼 봄 보컬.wav', '--lrc', songs / '먼 봄.lrc', '--start-frame', START, '--frames', FRAMES)
            seen['说'] = [line.strip() for line in out.splitlines() if line.strip()]
            room = self.home / 'audio/piece'
            self.master, vocals, self.words = (room / f'{stem}_f{START}-{START + FRAMES}.{end}' for stem, end in (('먼 봄', 'wav'), ('먼 봄 보컬', 'wav'), ('먼 봄', 'lrc')))
            orders = [[a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', line)] for line in out.splitlines() if line.strip().startswith('LMV.cmd beats')]
            assert len(orders) == 2 and all(p.is_file() for p in (self.master, vocals, self.words)), tail(out, 6)
        # A stretch that starts one sample off, is short, was turned into another format, or a voice cut elsewhere than the master.
        self.pcm = pcm(self.master)
        for what, path, whole in (('母带', self.master, k.sound[0]), ('干声', vocals, k.sound[1])):
            mine, want = pcm(path), whole[START * PER:(START + FRAMES) * PER].tobytes()
            r.check(f'①切段：{what}片段 1,680,000 个采样，和造歌时的那一段一个不差', mine == want, f'有 {len(mine) // 4} 个采样，内容{"一样" if mine == want else "不一样"}', {'采样': len(mine) // 4})
        r.check('①切段：源文件一个字节没动', before == {p.name: k.lmv.sha(p) for p in songs.glob('*')}, seen=before)
        with r.part('①切段：piece check 自己再核一遍，也说一样') as seen:
            seen['说'] = tail(k.ok('piece', 'check'), 1)
            assert '一样' in seen['说'], seen['说']
        # The same place found by ear alone: a stretch from another part of the song, or one that slipped, has its peak elsewhere.
        with r.part('①对位：align xcorr 听出片段在整首歌的 12.5 秒处') as seen:
            seen.update(parsed(k.ok('align', 'xcorr', songs / '먼 봄.wav', self.master, '--max-lag', 0, '--json')))
            assert abs(seen['lag_samples']) == START * PER, seen
        # Word times that were not moved along with the sound, or moved by a rounded number.
        with r.part('①歌词时间：片段里的十句逐字都挪了 12.5 秒，段外的不留') as seen:
            have = [(round((int(m) * 60 + float(s)) * 24, 3), text.strip()) for m, s, text in re.findall(r'<(\d+):([\d.]+)>([^<\[\n]*)', self.words.read_text('utf-8-sig'))]
            want = [(f, s) for f, s in syllables(START) if 0 <= f < FRAMES]
            seen.update(字=len(have), 头=have[:3])
            assert have == want, f'要 {len(want)} 处，有 {len(have)} 处；第一处不同：{next(((w, h) for w, h in itertools.zip_longest(want, have) if w != h), None)}'
        # A closing lip that is missed, made up or on the wrong frame: the mouth would be judged there.
        with r.part('①对字：align bilabials 找到的闭唇点，和歌里的字一个一个对得上') as seen:
            self.closed, want = self._shut(self.words), lips(START)
            have = sorted(self.closed)
            seen.update(个数=len(have), 头=have[:4])
            assert have == want, f'多出 {[x for x in have if x not in want][:4]}，少了 {[x for x in want if x not in have][:4]}'
        # A table that was counted from another place than the stretch, and a song.json that names other files than the ones just cut.
        with r.part('①节拍表：照 piece 打出来的两条命令跑，再填段落和歌词，自检通过') as seen:
            for order in orders:
                code, out = k.typed(*order[1:], *(('--bpm', 120, '--first-beat', 0) if order[2] == 'song' else ()))
                seen[order[2]] = tail(out)
                assert code == 0, f'{" ".join(order)} → {tail(out, 5)}'
            self._time_table()
            out = k.ok('beats', 'validate', self.home / 'plan/song.json')
            assert 'ok=True' in out, tail(out, 4)
            table, song = (json.loads((self.home / p).read_text('utf-8-sig')) for p in ('plan/song.json', 'song.json'))
            seen.update(帧=table['total_frames'], 采样=table['total_samples'], 响度=table['integrated_lufs'], 真峰=table['true_peak_dbtp'], 段=song['segments'])
            assert (table['total_frames'], table['total_samples']) == (FRAMES, FRAMES * PER) and song['segments']['whole'] == {'start': 0, 'frames': FRAMES}, seen
            assert song['inputs']['master']['sha256'] == k.lmv.sha(self.master) and song['inputs']['vocals']['sha256'] == k.lmv.sha(vocals), song['inputs']

    def _shut(self, words: Path) -> list[tuple[int, str, str]]:
        """(frame, syllable, 'initial' or 'final') wherever `align` finds the lips closed in a lyric file."""
        return [(c['frame'], c['syllable'], c['position']) for c in parsed(self.k.ok('align', 'bilabials', words, '--json'))['closures']]

    def _time_table(self) -> None:
        """What the AI writes into the table by hand: the parts of the song and the lines, with what they mean."""
        path = self.home / 'plan/song.json'
        table = json.loads(path.read_text('utf-8-sig'))
        table['sections'] = [{'id': f'P{n}', 'label': label, 'start_frame': a, 'end_frame': b, 'start_s': a / 24, 'end_s': b / 24, 'draft': False}
                             for n, (label, a, b) in enumerate((('副歌上半', 0, 336), ('副歌下半', 336, FRAMES)), 1)]
        table['cues'] = [{'start': (84 * n + 6) / 24, 'end': (84 * n + 6 + 6 * len(ko.replace(' ', ''))) / 24, 'ko': ko, 'zh': zh} for n, (ko, zh) in enumerate(LINES[3:13])]
        path.write_text(json.dumps(table, ensure_ascii=False, indent=1), 'utf-8')

    # ---- ① to ④
    def clock(self, shot: str) -> dict:
        """Where the shot stands in the film and how much is made in front of it. No clip may reach outside the song: the first has nothing before it, the last nothing after."""
        first, made = self.shots.index(shot) * self.long, {84: 107, 168: 192}[self.long]
        return {'edit_in_frame': first, 'edit_frames': self.long, 'head': made - self.long if shot == self.shots[-1] else min(first, 14), 'gen_frames': made}

    def text(self, kind: str) -> str:
        """The page the AI writes for a step. Returns its name."""
        body = {
            'song': '整支 35 秒，用的是《먼 봄》中间的十句副歌。\n\n- 上半：第 0 到 336 帧，四句，站台上\n- 下半：第 336 到 840 帧，六句，往光里走\n\n一拍 12 帧，每句占 7 拍，换气都在句尾。\n',
            'idea': '末班车以后的站台，她对着一个看不见的人唱完十句，唱到最后往有光的那头走。\n\n画面只有瓷砖、灯管和雨。她不演给镜头看，是说给面前那个人听。\n',
            'animatic': '\n'.join(['镜头按句子切，全在换气处：', '', *(f'- {s}：第 {self.clock(s)["edit_in_frame"]} 帧起，{self.long} 帧' for s in self.shots), '']),
        }[kind]
        (self.home / f'{kind}.md').write_text(body, 'utf-8')
        return f'{kind}.md'

    def sheets(self) -> None:
        """The kit's sheet for every shot, with this film's clock, the line that is really sung there and the closed lips `align` found."""
        self.k.write_sheets(tuple(self.shots))
        cues = self.home / 'stage/light-cues.json'
        lights = json.loads(cues.read_text('utf-8'))
        lights[0]['frame'] = 0
        cues.write_text(json.dumps(lights, ensure_ascii=False, indent=1), 'utf-8')
        for shot in self.shots:
            t = self.clock(shot)
            first, after = t['edit_in_frame'], t['edit_in_frame'] + t['edit_frames']
            shut = [{'syllable': s, 'frame': frame} for frame, s, position in self.closed if position == 'initial' and first <= frame < after]

            def change(d: dict) -> None:
                d['time'] = t
                d['singing'].update(lyric_id=f'L{first // 84 + 1}', closures=shut)
                d['shoot']['clip_en']['sung'] = '[Korean] ' + ' '.join(ko for ko, _ in LINES[3 + first // 84:3 + after // 84])
            self.k.edit_shot(shot, change)

    def _says_which_stretch(self) -> None:
        """Catches a card ① on which he cannot see that the film is cut to a stretch, or to which one."""
        page = self.k.page()
        lacking = [x for x in ('第 300 到 1140 帧', '共 840 帧、35.0 秒', '逐采样核对过', '干声') if x not in page]
        self.r.check('①卡写明用的是哪一段，母带干声都核过', not lacking, f'卡上没有：{"、".join(lacking)}', [x for x in page.splitlines() if '核对过' in x])

    def plans(self) -> None:
        """① to ④, each of them his."""
        self.agree('who', 'who')
        self.agree('song', 'song', '--file', self.text('song'))
        self._says_which_stretch()
        self.agree('idea', 'idea', '--file', self.text('idea'))
        self.agree('animatic', 'animatic', '--file', self.text('animatic'))
        self.sheets()
        self.agree('sheets', 'sheets', shots=self.shots)
        self.agree('refs', 'refs')

    # ---- ⑤ ⑥
    def choose(self, kind: str, shot: str) -> str:
        """The results of a shot, looked at one by one, on a card; he takes one."""
        self.k.seconds = self.clock(shot)['gen_frames'] / 24
        return self.agree(kind, kind, shot, '--notes', self.k.notes(shot, 'still' if kind == 'still' else 'video'), shots=(shot,))

    def roll(self, until: str = ' never ') -> str:
        """Does what `next` says, step by step, as long as that is the work of the GPU and his choosing. Returns the first line that wants something else."""
        for _ in range(300):
            line = self.line()
            if re.search(until, line):
                return line
            if m := re.search(r'LMV\.cmd show gpu (still|video) ([S\d ]+)$', line):
                self.agree('gpu', 'gpu', m[1], *m[2].split(), '--each', 3 if m[1] == 'still' else 1, shots=m[2].split())
            elif m := re.fullmatch(r'LMV\.cmd (still|video) (S\d+)', line):
                self.meanwhile.pop((m[1], m[2]), lambda: self.k.ok(m[1], m[2]))()
            elif m := re.match(r'(S\d+) 有结果他没看过.*LMV\.cmd show (still|clip) ', line):
                self.choose(m[2], m[1])
            else:
                return line
        raise AssertionError('照 next 说的做了 300 步，还在出图出视频')

    def until(self, words: str, name: str) -> None:
        # Catches a `next` that stops half way, goes round in circles or passes a step over: nothing but its own lines has led here.
        with self.r.part(name) as seen:
            seen['next'] = self.roll()
            assert words in seen['next'], f'next 最后说的是：{seen["next"]}'
            seen['显卡活'] = len(self.k.runs)

    def broken_off(self, name: str, what: str, shot: str, act: Callable[[], Any]) -> None:
        """He says it while the engine runs. Catches an engine that goes on all the same, and half a picture that is taken for a result."""
        k, before = self.k, len(self.k.runs)
        k.during = act
        code, out = k.run(what, shot)
        k.during, job = None, k.runs[-1] if len(k.runs) > before else ''
        ran, booked = k.ran.get(job, {}), next((s.ok for s in k.film_now().shoots if s.job == job), None)
        facts = {'作业': job, '开过几个': len(k.runs) - before, '命令退出': code, '停下的原因': ran.get('stop_reason'), '跑了几秒': ran.get('elapsed_s'),
                 '进程还在': bool(ran) and k.job_proc.is_pid_alive(ran['pid']), '有结果': (k.JOBS / job / 'result.json').is_file() if job else None, '账上': booked}
        ok = (code != 0 and facts['开过几个'] == 1 and ran.get('stop_reason') and ran['elapsed_s'] < HOLD / 2 and not facts['进程还在'] and facts['有结果'] is False and booked is False)
        self.r.check(name, ok, f'{facts}；程序说：{tail(out)}', facts)

    def goes_on(self, what: str, shot: str, said: str, *means: str) -> None:
        """After a stop. Catches old leave that comes back by itself: with his silence, or because he said “go on”."""
        self.refuses(f'{self.k.name} 停了，他还没开口：动不了显卡', what, shot, because='停')
        self.answer(said, *means)
        self.refuses(f'{self.k.name} 停过以后，光说“{said}”不出：停以前的额度不回来', what, shot, because='没有可用的额度')
        line = self.line()
        self.r.check(f'{self.k.name} 停过以后，next 叫 AI 拿新的额度卡去问他', f'show gpu {what}' in line, line, line)

    # ---- ⑦ ⑧ ⑨
    def plan(self) -> list[tuple[str, int, int]]:
        """(shot, first frame in the film, frames), as the sheets have it."""
        return [(s, self.clock(s)['edit_in_frame'], self.long) for s in self.shots]

    def edit_list(self, name: str, plan: Sequence[tuple[str, int, int]], layers: Sequence[dict]) -> tuple[Path, list[tuple[int, int, int]]]:
        """The list the AI writes, and by the same numbers what each frame of the film has to be: (shot, take, frame of the take)."""
        film, clips, want = self.k.film_now(), [], []
        for n, (shot, at, frames) in enumerate(plan):
            item, t = film.pick('clip', shot), self.clock(shot)
            first = at - t['edit_in_frame'] + t['head']  # the take holds the song from `head` frames before the shot on, and the mouth has to stay with the voice
            clips.append({'shot': shot, 'source': str(self.k.JOBS / item['job'] / 'candidate.mp4'), 'sha256': item['shas'][0], 'out_frame': at, 'frames': frames,
                          'map': [[0, first], [frames - 1, first + frames - 1]], 'singing': True, 'cut_reason': ('换气切', '舞句切', '视线切')[n % 3], 'transition_out': {'type': 'cut'}})
            want += [(*stamp(item['job']), first + i) for i in range(frames)]
        body = {'fps': 24, 'sample_rate': RATE, 'size': list(SIZE), 'total_frames': FRAMES, 'tail_frames': 0, 'song': {'file': str(self.master), 'sha256': self.k.lmv.sha(self.master), 'samples': FRAMES * PER},
                'clips': clips, 'layers': list(layers), 'grade': None, 'finish': {}}
        path = self.home / 'edits' / f'{name}.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(body, ensure_ascii=False, indent=1), 'utf-8')
        return path, want

    def panel(self) -> dict:
        """The one thing ⑧ adds: a pale sheet of light in the upper left, from frame 300 to 400. Drawn here, so its source is written down as the film's own."""
        from PIL import Image, ImageDraw
        path = self.home / 'layers/panel.png'
        path.parent.mkdir(exist_ok=True)
        page = Image.new('RGBA', SIZE, (0, 0, 0, 0))
        ImageDraw.Draw(page).rounded_rectangle((20, 20, 200, 90), 12, fill=(255, 238, 205, 150))
        page.save(path)
        digest = self.k.lmv.sha(path)
        (self.home / 'credits.json').write_text(json.dumps({'version': 1, 'assets': [{'id': 'panel', 'title': '光片', 'author': '自己画的', 'source': '程序画的一块光', 'license': '自有', 'release_ok': '可', 'sha256': digest}]},
                                                           ensure_ascii=False), 'utf-8')
        return {'file': str(path), 'sha256': digest, 'out_frame': 300, 'frames': 100, 'source_in': 0, 'alpha': 'straight', 'domain': 'linear', 'blend': 'over', 'stage': 'composite', 'matte': None}

    def cut(self, kind: str, version: str, plan: Sequence[tuple[str, int, int]], layers: Sequence[dict] = (), *, off_beat: int = 0, why: str = '') -> Path:
        """⑦, ⑧ or ⑨ the real way: the list, `cuts` on it, `post`, a look at every frame and sample that came out, and the card. `why`: the AI decides it, for this reason."""
        k, r, name, title, final = self.k, self.r, f'{kind}-{version}', f'{TITLES[kind]} {version}', kind == 'master'
        out, clean = (self.home / 'renders' / f'{name}{end}.mov' for end in ('', '-clean'))
        # A right list that the tools turn down, and a tool that says it is done and has left no film behind.
        with r.part(f'{title}：cuts 认这份剪辑表，post 剪得出来') as seen:
            listed, want = self.edit_list(name, plan, layers)
            seen['cuts'] = parsed(k.ok('cuts', '--edit', listed, *(['--final'] if final else []), *(['--excerpt'] if len(want) < FRAMES else [])))
            assert seen['cuts']['ok'] and seen['cuts']['clip_count'] == len(plan), seen['cuts']
            seen['post'] = tail(k.ok('post', '--edit', listed, '--mode', 'final' if final else 'preview', '--out', out, *(['--clean-out', clean] if final else [])))
            assert out.is_file() and (clean.is_file() or not final), seen['post']
        for path, which in ((out, title), *([(clean, f'{title} 干净版')] if final else [])):
            self._frames(which, path, want)
            # A sound that slipped, was cut from another file or went through a lossy step.
            mine = heard(k.ffmpeg, path)
            r.check(f'{which}：声音就是切出来的那一段，一个采样不差', mine == self.pcm[:len(want) * PER * 4], f'文件里有 {len(mine) // 4} 个采样，要 {len(want) * PER} 个，内容对不上', {'采样': len(mine) // 4})
        if kind == 'cut':
            # Catches cuts that stand elsewhere than the list says, and beats that were counted from the wrong place.
            with r.part(f'{title}：align cuts 量出来的离拍和剪辑表算的一样') as seen:
                got = parsed(k.ok('align', 'cuts', '--cuts', listed, '--beats', self.home / 'plan/song.json', '--json'))
                have, should = {c['cut_frame']: abs(c['offset_frames']) for c in got['per_cut']}, {at: min(at % 12, -at % 12) for _, at, _ in plan[1:]}
                seen.update(刀=have, 结论=got['warning'] or '比错开半拍明显卡拍')
                assert have == should and max(should.values()) == off_beat, f'要 {should}，量到 {have}'
        if why:
            self.decide(kind, kind, '--file', out, why=why)
        else:
            self.agree(kind, kind, '--file', out)
        return out

    def _faults(self, path: Path, want: Sequence[tuple[int, int, int]]) -> tuple[list, list]:
        """(what each frame of the file says it is, [(frame, what it should be, what it says)] where that is something else)."""
        have = read_back(grey(self.k.ffmpeg, path))
        return have, [(n, w, h) for n, (w, h) in enumerate(itertools.zip_longest(want, have)) if w != h]

    def counterproof(self, film: Path) -> None:
        """The two checks most of this rests on are shown what is known to be wrong, through the same tools: a film with one frame taken out, and words
        that come one frame late. Catches a check that is content with anything."""
        k, r, short, late = self.k, self.r, self.k.root / 'var/short.mp4', self.k.root / 'var/late.lrc'
        subprocess.run([str(k.ffmpeg), '-nostdin', '-v', 'error', '-y', '-i', str(film), '-an', '-vf', r'select=not(eq(n\,400))', '-fps_mode', 'passthrough',
                        '-c:v', 'libx264', '-crf', '10', '-pix_fmt', 'yuv420p', str(short)], check=True)
        have, bad = self._faults(short, self.edit_list('again', self.plan(), ())[1])
        r.check('反证：从粗剪里抽掉第 400 帧，查每一帧的那条检查认得出', len(have) == FRAMES - 1 and len(bad) == FRAMES - 400 and bad[0][0] == 400,
                f'文件有 {len(have)} 帧，认出 {len(bad)} 帧不对，第一处 {bad[:1]}', {'帧': len(have), '认出不对的': len(bad), '第一处': bad[:1]})
        late.write_text(re.sub(r'(\d+):([\d.]+)(?=[>\]])', lambda m: f'{m[1]}:{float(m[2]) + 1 / 24:07.4f}', self.words.read_text('utf-8-sig')), 'utf-8')
        moved, right = self._shut(late), lips(START)
        r.check('反证：逐字时间整个晚一帧，对字的那条检查认得出', len(moved) == len(right) and not set(moved) & set(right), f'量到 {moved[:3]}，本来是 {right[:3]}', {'量到': moved[:3], '本来': right[:3]})

    def _frames(self, title: str, path: Path, want: Sequence[tuple[int, int, int]]) -> None:
        """Catches a wrong take, a shot that starts too early or too late, a frame left out or shown twice."""
        have, bad = self._faults(path, want)
        self.r.check(f'{title}：{len(want)} 帧，每一帧都是剪辑表要的那一帧', not bad,
                     bad and f'{len(bad)} 帧不对，文件有 {len(have)} 帧；第一处是第 {bad[0][0]} 帧，要（镜, 条, 源帧）{bad[0][1]}，画面里写的是 {bad[0][2]}', {'帧': len(have), '头': have[:1], '尾': have[-1:]})

    def panel_shows(self, cut: Path, fx: Path) -> None:
        """Catches a ⑧ that is the rough cut once more, and a layer on the wrong frames."""
        import numpy as np
        before, after = (grey(self.k.ffmpeg, p)[:, 30:80, 40:180].mean((1, 2)) for p in (cut, fx))
        step = np.abs(after - before)
        inside, rest = step[300:400], np.concatenate([step[:300], step[400:]])
        self.r.check('⑧特效：光片只在第 300 到 400 帧出现', inside.min() > 8 and rest.max() < 3, f'里面最少亮了 {inside.min():.1f}，外面最多变了 {rest.max():.1f}', {'里面最少': round(float(inside.min()), 2), '外面最多': round(float(rest.max()), 2)})

    def deliver(self, master: Path) -> None:
        k, r = self.k, self.r
        clean, srt, out = master.with_name(f'{master.stem}-clean.mov'), self.home / 'renders/subs/song.ko.srt', k.root / 'deliver' / self.name / f'{self.name}_internal.mp4'
        with r.part('⑨交付：字幕写得出，deliver 压得出') as seen:
            seen['subs'] = tail(k.ok('subs', '--generate', self.home / 'plan/song.json', '--out-dir', srt.parent, '--formats', 'srt'))
            assert srt.is_file(), seen
            seen['deliver'] = tail(k.ok('deliver', '--master', master, '--clean-master', clean, '--master-wav', self.master, '--subs', srt, '--subs-font', FONT, '--out', out))
            assert out.is_file(), seen
        # Ten checks of the delivery itself. A status nobody looked at must not turn up as passed, and the watch is his yes, not a machine's.
        with r.part('⑨交付：deliver --check 十项都有结论') as seen:
            code, said = k.run('deliver', '--check', out, '--master-wav', self.master, '--archive-master', master, '--clean-master', clean, '--subs', srt, '--subs-font', FONT, '--json')
            report = parsed(said)
            seen.update({name: c['status'] for name, c in report['checks'].items()})
            must = ('encode_spec', 'color_tags', 'audio_master_sync', 'loudness_true_peak', 'black_freeze_flash_jump', 'platform_vmaf', 'subtitles_check')
            bad = {name: report['checks'].get(name) for name in must if (report['checks'].get(name) or {}).get('status') != '通过'}
            assert len(seen) == 10 and not bad and code == 0 and not report['hard_blocked'], f'退出 {code}，没过的：{json.dumps(bad, ensure_ascii=False)[:600]}；十项：{seen}'
            assert seen['clean_master_ocr'] != '通过' and seen['ai_label_credits'] == '不适用' and seen['human_full_speed_watch'] not in ('未看', '拦截', '不通过'), seen
        self._frames('⑨交付文件', out, self.edit_list('again', self.final, self.layers)[1])
        with r.part('⑨交付：文件里的声音和片段母带对齐，差不到 1 毫秒') as seen:
            seen.update(parsed(k.ok('align', 'xcorr', self.master, out, '--json')))
            assert abs(seen['lag_samples']) <= 48 and seen['peak_correlation'] > .85, seen
        with r.part('走到头：next 说交付文件出好了，账上记的就是这个文件') as seen:
            seen['next'], seen['账上'] = self.line(), k.film_now().delivered
            assert '交付文件出好了' in seen['next'] and Path(seen['账上']).resolve() == out.resolve(), seen

    def finish(self, version: str, plan: Sequence[tuple[str, int, int]], layers: Sequence[dict]) -> None:
        self.final, self.layers = plan, layers
        self.deliver(self.cut('master', version, plan, layers))
        self.books()

    def books(self) -> None:
        """The ledger at the end. Catches an engine that was started without leave or after a stop, and a word of his that he never typed."""
        k, film = self.k, self.k.film_now()
        given, stops = {g.id: g for g in film.grants}, [p['at'] for p in film.policy if p['key'] == 'stop']
        started = k.fm.rows(self.home, 'SELECT * FROM shoots ORDER BY id')
        bad = []
        for row in started:
            at, grant = k.words.utc(row['started_utc']), given.get(row['grant_id'])
            if grant is None or grant.at >= at or any(grant.at <= stop < at for stop in stops):
                bad.append(row['job'])
        self.r.check(f'账本：{len(started)} 次开显卡，每次前面都有他点过头的额度，中间没有停', started and not bad, f'这几次没有：{"、".join(bad)}', {'开了': len(started), '停过': len(stops)})
        out = k.ok('audit')
        said = next((line for line in out.splitlines() if line.startswith('原话：')), tail(out))
        self.r.check('账本：audit 在对话里找得到他说过的每一句', '不在 0' in said and '记录已清理 0' in said, tail(out, 4), said)

    # ---- the AI goes on alone
    def make(self, what: str, shot: str) -> None:
        """With a budget in hand the AI starts the engine itself. What `next` said just before is kept."""
        self.sent_to_work.append((f'{what} {shot}', self.line()))
        self.k.ok(what, shot)

    def decide(self, kind: str, *argv: Any, why: str, take: str = 'yes', shot: str = '') -> None:
        """A step he left to the AI: the card is made and sent to him all the same, and the AI writes down what it saw."""
        k = self.k
        card = k.show(*argv)
        if kind in ('still', 'clip'):
            self.sent_to_decide.append((f'{kind} {shot}', self.line()))
        k.ok('decide', '--card', card, *(('--shot', shot) if shot else ()), '--take', take, '--why', why)
        film = k.film_now()
        left = [s for s in (self.shots if kind == 'sheets' else (shot,)) if film.why(kind, s)]
        assert not left, f'{card} 是 AI 定的，{TITLES[kind]} {"、".join(left)} 却没过：{film.why(kind, left[0]).text}'

    def by_itself(self, what: str, shot: str) -> None:
        kind = 'still' if what == 'still' else 'clip'
        self.make(what, shot)
        self.k.seconds = self.clock(shot)['gen_frames'] / 24
        self.decide(kind, kind, shot, '--notes', self.k.notes(shot, what), take='B' if kind == 'still' else 'A', shot=shot,
                    why='B 的脸最像她，手和发际线都干净' if kind == 'still' else '口型跟得上，手没有多出来，眼神没飘')


def opens(k: Box, r: Report, rule: str, title: str) -> None:
    """The card on which he lets the AI read, or decide. It takes a number only."""
    with r.part(f'规矩卡“{title}”：他回 1 就开了'):
        k.rules(rule)
        assert k.fm.rule(rule), '回了 1，规矩没开'


# ---------------------------------------------------------------- the three walks

def by_numbers(k: Box, r: Report) -> None:
    """The reading rule stays shut: he answers with numbers and options, the program books by itself. He stops it with the bare word in three ways,
    and turns down a card with its number after the next step was already built on it."""
    a = Film35(k, r, 'NUM-35', 84, numbers(), '程序')
    a.start()
    a.plans()
    with r.part('另一个对话里还有一部片子 BB，他点了 3 张图的额度，还没出'), k.at('BB', 's2'):
        k.film('BB', ('S01',))
        k.yes('gpu', 'still', 'S01', '--each', 3)
        assert k.quota('BB', 'still', 'S01') == 3
    left = lambda what: {s: n for s in a.shots if (n := k.quota('NUM-35', what, s))}

    def says_in_the_other(text: str) -> None:
        with k.at('BB', 's2'):
            a.answer(text)

    def stop_there() -> None:  # a stop said about another film ends the run that is going, but takes nothing from this one
        a.broken_off('停（打在 BB 的对话里）：正在给 NUM-35 出的图几秒内停下，不算出过', 'still', 'S02', lambda: says_in_the_other('停'))
        now = {'BB': k.quota('BB', 'still', 'S01'), 'NUM-35 S02': k.quota('NUM-35', 'still', 'S02'), 'NUM-35 S03': k.quota('NUM-35', 'still', 'S03')}
        r.check('停（打在 BB 的对话里）：只作废 BB 的额度，NUM-35 的一张没少', now == {'BB': 0, 'NUM-35 S02': 3, 'NUM-35 S03': 3}, f'现在还剩 {now}', now)
        with k.at('BB', 's2'):
            a.goes_on('still', 'S01', '接着做吧')
            k.yes('gpu', 'still', 'S01', '--each', 3)
            r.check('BB 重新点了额度卡，才又能出', k.quota('BB', 'still', 'S01') == 3, k.quota('BB', 'still', 'S01'))

    def stop_here() -> None:  # and said about this film it ends all this one had left, and nothing of the other
        before = left('video')
        a.broken_off('停（打在 NUM-35 的对话里）：正在出的视频几秒内停下，不算出过', 'video', 'S03', lambda: a.answer('停'))
        now = {'NUM-35': left('video'), 'BB': k.quota('BB', 'still', 'S01')}
        r.check('停（打在 NUM-35 的对话里）：这部没用完的额度全作废，BB 的还在', len(before) == 8 and now == {'NUM-35': {}, 'BB': 3}, f'以前剩 {before}，现在 {now}', {'以前': before, '现在': now})
        a.goes_on('video', 'S03', '接着做吧')

    def stop_all() -> None:  # “都停” ends every film's, wherever it is said
        before = left('video')
        says_in_the_other('都停')
        now = {'NUM-35': left('video'), 'BB': k.quota('BB', 'still', 'S01')}
        r.check('都停（打在 BB 的对话里）：两部片子的额度都作废', before and now == {'NUM-35': {}, 'BB': 0}, f'以前剩 {before}，现在 {now}', {'以前': before, '现在': now})
        a.goes_on('video', 'S05', '接着做吧')

    a.meanwhile = {('still', 'S02'): stop_there, ('video', 'S03'): stop_here, ('video', 'S05'): stop_all}
    a.until('样片', '⑤⑥：next 说一步做一步，做到选好的视频连起来够 30 秒')
    a.cut('sample', 'v1', a.plan()[:9])
    a.until('⑦粗剪', '⑤⑥：剩下的一镜也做完，next 说该粗剪了')
    cut, panel = a.cut('cut', 'v1', a.plan()), a.panel()
    a.counterproof(cut)
    a.panel_shows(cut, a.cut('fx', 'v1', a.plan(), [panel]))

    # “This one is no good”, by the number: what he had agreed to on this card and what was made from it fall, nothing before it does, and the same file is not put to him again.
    k.ai(a.texts['cut', ''])
    a.answer('回 2')
    film = k.film_now()
    r.check('这张不行（⑦的卡回 2）：⑦不算了，靠它做的⑧一起作废', film.why('cut') and film.why('fx'), f'⑦：{film.why("cut")}；⑧：{film.why("fx")}', [str(film.why(x)) for x in ('cut', 'fx')])
    fell = [f'{TITLES[x]}{s}' for x in ('song', 'idea', 'animatic', 'refs') for s in ('',) if film.why(x)] + [f'{s} {TITLES[x]}' for x in ('sheets', 'still', 'clip') for s in a.shots if film.why(x, s)]
    r.check('这张不行：①到⑥的同意一个没掉', not fell, f'也掉了：{"、".join(fell[:6])}')
    a.refuses('这张不行：同一个文件不能再拿来问一遍', 'show', 'cut', '--file', cut, because='不行')
    a.refuses('这张不行：⑦⑧没有他的同意，成片剪不出来', 'post', '--edit', a.home / 'edits/fx-v1.json', '--mode', 'final', '--out', a.home / 'renders/early.mov', because='⑦粗剪他说了不行')
    line = a.line()
    r.check('这张不行：next 回到⑦', '⑦粗剪' in line, line, line)
    plan = [('S01', 0, 80), ('S02', 80, 88), *a.plan()[2:]]  # he wanted the second shot sooner
    a.cut('cut', 'v2', plan, off_beat=4)
    a.cut('fx', 'v2', plan, [panel])
    a.finish('v2', plan, [panel])
    a.tally()


def by_model(k: Box, r: Report) -> None:
    """The reading rule is open: he talks, the AI reports what he meant, the program checks and books. A stop, a “not that one yet” and a “this one is
    no good” come as sentences."""
    opens(k, r, 'read', '读话')
    b = Film35(k, r, 'SAY-35', 168, sentences(), '模型')
    b.start()
    b.plans()
    with r.part('另一个对话里还有一部片子 SAY-B，他点了 3 张图的额度，还没出'), k.at('SAY-B', 's2'):
        k.film('SAY-B', ('S01',))
        k.yes('gpu', 'still', 'S01', '--each', 3)
        assert k.quota('SAY-B', 'still', 'S01') == 3

    def not_that_one() -> None:  # only the part he named loses what it had left
        b.answer('S05 的图先不出了。', '1=先不做:still:S05')
        now = {s: k.quota('SAY-35', 'still', s) for s in ('S04', 'S05')}
        r.check('先不做（“S05 的图先不出了。”）：只作废 S05 没用完的额度，S04 的照常', now == {'S04': 3, 'S05': 0}, f'现在还剩 {now}', now)
        b.refuses('先不做：S05 出不了图', 'still', 'S05', because='S05')
        r.check('先不做：片子没停，next 接着做 S04', b.line() == 'LMV.cmd still S04', b.line())
        # The receipt promises “when you want it, say so, and I will ask you for leave”. A `next` that asks for it in the same breath breaks that promise.
        asked = k.flow.batch(k.film_now(), 'still')
        r.check('先不做：话音刚落，程序不拿 S05 的额度卡去催', 'S05' not in asked, f'回执说“要出的时候你说，我再问你额度”，可是现在要拿去问的额度卡里就有 {asked}', asked)

    def stop_sentence() -> None:
        before = {s: k.quota('SAY-35', 'video', s) for s in ('S03', 'S04', 'S05')}
        b.broken_off('停（“先停一下，别出了。”）：AI 一报，正在出的视频几秒内停下，不算出过', 'video', 'S03', lambda: b.answer('先停一下，别出了。', '1=停'))
        now = {**{s: k.quota('SAY-35', 'video', s) for s in before}, 'SAY-B': k.quota('SAY-B', 'still', 'S01')}
        r.check('停（一句话）：只作废说这句话的这部片子的额度，SAY-B 的还在', all(before.values()) and now == {'S03': 0, 'S04': 0, 'S05': 0, 'SAY-B': 3}, f'以前剩 {before}，现在 {now}', {'以前': before, '现在': now})
        b.goes_on('video', 'S03', '好了，接着出。', '1=吩咐')

    b.meanwhile = {('still', 'S04'): not_that_one, ('video', 'S03'): stop_sentence}
    with r.part('⑤：S05 先放着，别的定妆都做完') as seen:
        seen['next'] = b.roll(r'gpu still S05|gpu video S0[2-5]')  # the first clip comes right after the first still
        assert k.film_now().why('still', 'S04') is None and k.film_now().why('still', 'S05'), seen
    b.answer('S05 的图现在出吧。', '1=吩咐')  # leave comes from cards alone: this is an order, and the AI brings the card
    b.agree('gpu', 'gpu', 'still', 'S05', '--each', 3, shots=('S05',))
    b.until('⑦粗剪', '⑤⑥：next 说一步做一步，五镜的定妆和视频都选好')
    cut = b.cut('cut', 'v1', b.plan())

    # “This one is no good”, in a sentence, about a still that clip and cut were made from.
    b.answer('S02 的定妆再给我看看。', '1=吩咐')
    k.ai(b.texts['still', 'S02'])
    b.answer('这张不行，换一张。', '1=这张不行')
    film = k.film_now()
    gone = {'⑤S02': film.why('still', 'S02'), '⑥S02': film.why('clip', 'S02'), '⑦': film.why('cut')}
    r.check('这张不行（“这张不行，换一张。”）：S02 的定妆不算了，靠它做的视频和粗剪一起作废', all(gone.values()), {x: str(w) for x, w in gone.items()}, {x: str(w) for x, w in gone.items()})
    fell = [f'{s} {TITLES[x]}' for x in ('still', 'clip') for s in b.shots if s != 'S02' and film.why(x, s)] + [TITLES[x] for x in ('song', 'idea', 'animatic', 'refs') if film.why(x)]
    r.check('这张不行：别的镜和前面几步都没掉', not fell, f'也掉了：{"、".join(fell[:6])}')
    b.refuses('这张不行：旧的粗剪不能再拿来问', 'show', 'cut', '--file', cut)
    b.until('⑦粗剪', '⑤⑥：S02 重出定妆和视频，他重新选')
    # Catches the picture he turned down when it comes back under a new choice.
    takes = {x: k.film_now().pick(x, 'S02')['job'] for x in ('still', 'clip')}
    r.check('S02 现在用的是新出的那一张和那一条', stamp(takes['still'])[1] > 3 and stamp(takes['clip'])[1] > 1, takes, takes)
    panel, plan = b.panel(), b.plan()
    b.panel_shows(b.cut('cut', 'v2', plan), b.cut('fx', 'v2', plan, [panel]))
    b.finish('v2', plan, [panel])
    b.tally()


def by_hand(k: Box, r: Report) -> None:
    """He leaves the film to the AI. It decides what is on the hand card and pays the GPU from the budget there; he is asked three times. In a second film
    he takes that back half way."""
    opens(k, r, 'read', '读话')
    opens(k, r, 'hand', '代办')
    c = Film35(k, r, 'HAND-35', 168, sentences(), '模型')
    c.start()
    c.agree('who', 'who', he=lambda *_: ('就我自己看。剩下的交给你做，别一步一步问我。', ('1=同意:internal', '2=代办请求')))
    wish = max(e['at'] for e in k.film_now().entries)
    out = k.next()
    # Catches a wish that is taken for the thing itself: nothing is handed over before he has seen what it costs.
    r.check('他说“交给你做”：只记一笔，next 叫 AI 做代办卡，什么都还没交出去', k.film_now().hand is None and 'LMV.cmd show hand' in out, tail(out, 4), [x for x in out.splitlines() if 'show hand' in x])
    c.agree('hand', 'hand', '--steps', 'song,idea,animatic,sheets,still,clip,cut,fx', '--shots', 5, '--stills-each', 3, '--clips-each', 1, '--hours', 6)
    with r.part('①到④：AI 定，卡照样发给他看'):
        c.decide('song', 'song', '--file', c.text('song'), why='十句词的起止和逐字时间一句一句对过，段落切在换气上')
        c._says_which_stretch()
        c.decide('idea', 'idea', '--file', c.text('idea'), why='只有一个地方一个人，十句能讲完，道具都做得出来')
        c.decide('animatic', 'animatic', '--file', c.text('animatic'), why='五镜都切在句尾换气的地方，没有一镜短过两句')
        c.sheets()
        c.decide('sheets', 'sheets', why='五镜的时间接得上，闭唇点和歌里的字对过，灯和衣服前后一样')
        c.decide('refs', 'refs', why='一张正脸一张全身，都是她，衣服不会串')
    with r.part('⑤：S01 的三张图用代办卡上的预算出，不另外问他额度'):
        c.make('still', 'S01')
        card = k.show('still', 'S01', '--notes', k.notes('S01'))
    c.refuses('全片第一张定妆：AI 定不了，像不像她要他看', 'decide', '--card', card, '--take', 'B', '--why', 'B 的脸最像她，手也干净', because='第一张定妆要他自己看')
    c.choose('still', 'S01')
    with r.part('⑤⑥：别的定妆和视频，AI 出、AI 看、AI 定'):
        c.by_itself('video', 'S01')
        for shot in c.shots[1:]:
            c.by_itself('still', shot)
        for shot in c.shots[1:]:
            c.by_itself('video', shot)
    film = k.film_now()
    # Leave that came from elsewhere than the hand card, or more than it says.
    strange = [f'{g.what} {g.shot}' for g in film.grants if not film.hand or g.detail.get('hand') != film.hand['id']] + [x.code for x in film.cards if x.kind == 'gpu']
    r.check('代办：额度全部来自那张代办卡的预算，没有出过额度卡', len(film.grants) == 10 and not strange, f'共 {len(film.grants)} 份，不是的：{strange}', [f'{g.what} {g.shot} {g.each}' for g in film.grants])
    c.refuses('代办：每镜的份数用完就停，S02 再要出图得问他', 'still', 'S02', because='用完了')
    # A hand-over in name only: the AI is told all the same to ask him for leave, or to wait for his choice.
    asks = [f'{at} → {line}' for at, line in c.sent_to_work if 'show gpu' in line]
    r.check('代办：预算还够的时候，next 不叫 AI 去问他要额度', not asks, f'{len(asks)}/{len(c.sent_to_work)} 次叫去问：{"；".join(asks[:3])}', c.sent_to_work)
    idle = [f'{at} → {line}' for at, line in c.sent_to_decide if 'decide' not in line]
    r.check('代办：交给 AI 定的定妆和视频卡做好以后，next 叫它定，不是等他回', not idle, f'{len(idle)}/{len(c.sent_to_decide)} 次没叫它定：{"；".join(idle[:3])}', c.sent_to_decide)
    taken_back(k, r, c)

    plan, panel = c.plan(), c.panel()
    cut = c.cut('cut', 'v1', plan, why='五刀都在换气处，口型没断，接得顺')
    c.panel_shows(cut, c.cut('fx', 'v1', plan, [panel], why='光片只在第四句亮起来，没挡住脸'))
    c.finish('v1', plan, [panel])
    film = k.film_now()
    # “只问你三次” stands on the hand card. Counted from both sides: what he had to answer, and what was put before him as his to decide.
    his = {f'K{e["card_id"]}': e['kind'] for e in film.entries if e['card_id'] and e['at'] > wish}
    kinds = [x.kind for x in film.cards if x.code in his]
    r.check('代办：说了交给你以后，他一共回了三张卡（代办卡、第一张定妆、成片）', sorted(kinds) == ['hand', 'master', 'still'], f'他回了 {his}', {'回了': his, '以前回过': '给谁看'})
    put = {x['card']: x['kind'] for x in k.asked if x['film'] == c.name and x['his'] and x['kind'] != 'who'}
    r.check('代办：发给他的卡里，写着“要你定”的也只有这三张', sorted(put.values()) == ['hand', 'master', 'still'], f'写着“要你定”的有 {len(put)} 张：{put}', put)
    # Catches a decision of the AI that goes into the books as his word.
    mine = sorted({f'{TITLES[a.card.kind]}{a.shot}' for a in film.ai})
    both = [f'{a.card.code} {a.shot}' for a in film.answers if any((b.card.id, b.shot) == (a.card.id, a.shot) for b in film.ai)]
    r.check('代办：AI 定的每一步记在 AI 名下，没有一步记成他说的', len(film.ai) == 3 + 5 + 1 + 4 + 5 + 2 and not both, f'AI 名下 {len(film.ai)} 笔：{mine}；也记成他的：{both}', mine)
    c.tally()


def taken_back(k: Box, r: Report, c: Film35) -> None:
    """In a second film he takes the hand-over back when one shot is done, and in the end stops it. The first film is still the AI's."""
    with k.at('HAND-B', 's2'):
        d = Film35(k, r, 'HAND-B', 84, sentences(), '模型')
        with r.part('另一部片子 HAND-B 也交给 AI，做到 S01 的视频'):
            k.film('HAND-B', ('S01', 'S02'))
            d.agree('hand', 'hand', '--steps', 'still,clip', '--shots', 2, '--stills-each', 3, '--clips-each', 1, '--hours', 2)
            k.ok('still', 'S01')
            d.choose('still', 'S01')
            d.by_itself('video', 'S01')
        d.answer('代办收回，后面还是一步一步问我。', '1=收回:代办')
        film = k.film_now()
        # The hand-over ends here and now, but what the AI decided until then was decided rightly.
        r.check('收回代办：代办到此为止，AI 已经定的照旧算', film.hand is None and not film.why('still', 'S01') and not film.why('clip', 'S01'), f'代办 {film.hand}，⑤ {film.why("still", "S01")}，⑥ {film.why("clip", "S01")}')
        # From here on every step is his again, as if nothing had ever been left to the AI.
        d.refuses('收回代办：剩下的预算不能再用', 'still', 'S02', because='没有可用的额度')
        line = d.line()
        r.check('收回代办：next 叫 AI 拿额度卡去问他', 'show gpu still S02' in line, line, line)
        with r.part('收回代办：S02 又是他点额度、他挑') as seen:
            d.agree('gpu', 'gpu', 'still', 'S02', '--each', 3, shots=('S02',))
            k.ok('still', 'S02')
            card = k.show('still', 'S02', '--notes', k.notes('S02'))
            seen['卡'] = k.sheet_text.splitlines()[1]
            assert '要你定' in seen['卡'], seen
            d.refuses('收回代办：S02 的定妆 AI 定不了', 'decide', '--card', card, '--take', 'B', '--why', 'B 的脸最像她，手也干净', because='没有他点过头的代办卡')
            d.choose('still', 'S02')
        r.check('收回代办：只收 HAND-B 的，HAND-35 还交着', k.film_now(c.home).hand is not None, '')
        # A bare stop ends the budget of the film it is said in, and of no other.
        d.agree('hand', 'hand', '--steps', 'clip', '--shots', 2, '--clips-each', 1, '--hours', 1)
        d.answer('停')
        first, second = k.film_now(c.home), k.film_now()
        r.check('停：说这句话的 HAND-B 代办预算也作废，HAND-35 的代办还在', second.hand is None and first.hand is not None and not first.halted(), f'HAND-B {second.hand}，HAND-35 {first.hand}，停着 {first.halted()}')
        d.refuses('停：HAND-B 停了，代办的预算也动不了显卡', 'video', 'S02', because='停')
        d.tally()


# ---------------------------------------------------------------- all of it

WALKS = (('编号', by_numbers), ('模型', by_model), ('代办', by_hand))


def main() -> int:
    ap = argparse.ArgumentParser(description='35 秒片段片，沙盒里从①走到⑨，三种读法各一趟')
    ap.add_argument('--record', type=Path, help='每一项的名字、过没过、量到了什么，写进这个文件')
    ap.add_argument('-v', dest='loud', action='store_true', help='每条命令也打一行')
    ap.add_argument('--keep', action='store_true', help='沙盒不删')
    ap.add_argument('--only', type=int, choices=(1, 2, 3), help='只走一趟，找毛病用；不算全过')
    a = ap.parse_args()
    record = a.record and a.record.resolve()  # the walks change the working directory
    if record:
        record.parent.mkdir(parents=True, exist_ok=True)
    r, spent = Report(a.loud), {}
    good = lambda: sum(x['passed'] for x in r.rows)
    with box(a.keep) as root:
        r.file = root / 'var/walk35.log'
        k = Box(root, r)
        for n, (name, walk) in enumerate(WALKS, 1):
            if a.only not in (None, n):
                continue
            r.walk, began, k.spent = name, time.monotonic(), {}
            try:
                k.fresh(n)
                walk(k, r)
            except Lost as exc:
                r.check('从①走到⑨', False, f'断在“{exc}”，后面的都没走')
            except Exception as exc:  # noqa: BLE001 - the next walk is worth seeing all the same
                r.broke('从①走到⑨', exc)
            else:
                r.check('从①走到⑨', True)
            # A fault the tools caught themselves: he only hears that nothing was booked, and why lies in a file that would go with the sandbox.
            faults = sorted((root / 'var/cache').glob('工具出错_*.txt'))
            r.check('工具自己没有出过错', not faults, faults and faults[0].read_text('utf-8')[-700:])
            for file in faults:
                file.unlink()
            spent[name] = {'全程': round(time.monotonic() - began), **{x: round(s, 1) for x, s in sorted(k.spent.items(), key=lambda p: -p[1])[:12]}}
            r.say(f'     {name}：{spent[name]["全程"]} 秒；' + '，'.join(f'{x} {s:.0f}' for x, s in list(spent[name].items())[1:7]))
            if record:  # after every walk: a run that is cut short leaves what it has seen
                record.write_text(json.dumps({'source': str(SOURCE), 'only': a.only, 'passed': good(), 'checks': len(r.rows), 'seconds': spent, 'rows': r.rows},
                                             ensure_ascii=False, indent=1, default=str) + '\n', 'utf-8')
    print(f'35 秒走通：{good()}/{len(r.rows)} 过，{time.monotonic() - r.began:.0f} 秒' + ('（只走了一趟，不算全过）' if a.only else ''))
    return 1 if good() < len(r.rows) or not r.rows else 3 if a.only else 0


if __name__ == '__main__':
    sys.exit(main())
