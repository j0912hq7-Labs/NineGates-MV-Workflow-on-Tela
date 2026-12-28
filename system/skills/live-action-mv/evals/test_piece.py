"""piece.py against sound made here: is the piece cut the very samples of the whole, and is everything else refused?

    python -I -B -X utf8 test_piece.py        one line per check, 过 or 没过; exit code 0 only when every check passed
    python -I -B -X utf8 test_piece.py -v     also every refusal, word for word

It works in a small root of its own under var\\cache of the draft, puts film.ROOT there for the run, and takes that folder
away afterwards. No real song is read: the sound is two sines with noise, made by this file.
"""
from __future__ import annotations

import array
import contextlib
import dataclasses
import hashlib
import io
import json
import math
import os
from pathlib import Path
import random
import shutil
import struct
import sys
import traceback
from types import SimpleNamespace
from typing import Any, Callable, Iterator
from unittest import mock
import wave

sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parents[3] / 'tools'), str(Path(__file__).resolve().parent)]

import film  # noqa: E402
import piece  # noqa: E402

VERBOSE = '-v' in sys.argv[1:]
CACHE = film.ROOT / 'var' / 'cache'
HERE = CACHE / f'piece-test-{os.getpid()}'  # under the root of the tools being tested, before film.ROOT is pointed elsewhere
ROOT, AWAY = HERE / 'root', HERE / 'away'  # the small root, and a place outside it for recordings
PER, FPS = 2000, 24
LONG = 850 * PER + 328  # like a real song: whole frames, then a rest that is no frame
SHORT = 30 * PER + 328
S = SimpleNamespace()
DONE: list[tuple[str, bool]] = []
UNPROVEN: list[str] = []


def ok(name: str, good: Any, why: Any = '') -> bool:
    DONE.append((name, bool(good)))
    print(f'{name}：{"过" if good else "没过"}' + (f'（{why}）' if why and not good else ''), flush=True)
    return bool(good)


def unproven(name: str, why: str) -> None:
    UNPROVEN.append(name)
    print(f'{name}：没验证（{why}）', flush=True)


def mine(path: Path) -> bool:
    """Only the folder of this very run, right under var\\cache of the tools being tested, is ever made or taken away."""
    return path.parent == CACHE and path.name == f'piece-test-{os.getpid()}'


# ---------------------------------------------------------------- sound and files made here

def sound(samples: int, seed: int) -> bytes:
    """16-bit sound, left and right in turn: a sine each, and noise on top so that no stretch equals another."""
    noise = random.Random(seed).randbytes(samples * 2)
    waves = [[int(9000 * math.sin(2 * math.pi * hz * n / 48000)) for n in range(48000)] for hz in (440, 660)]
    return array.array('h', (waves[n & 1][(n >> 1) % 48000] + noise[n] - 128 for n in range(samples * 2))).tobytes()


def form(kind: int = 1, channels: int = 2, rate: int = 48000, bits: int = 16, long: int = 16, inner: int = 1) -> bytes:
    """The body of a `fmt ` chunk: 16 bytes, 18, or the 40 of the long form that wraps another format."""
    width = channels * bits // 8
    short = struct.pack('<HHIIHH', kind, channels, rate, rate * width, width, bits)
    if long == 40:
        return short + struct.pack('<HHIH', 22, bits, 3, inner) + bytes.fromhex('000000001000800000aa00389b71')
    return short + b'\0\0' * (long == 18)


def chunk(name: bytes, body: bytes) -> bytes:
    return name + struct.pack('<I', len(body)) + body + b'\0' * (len(body) & 1)


def riff(*chunks: bytes) -> bytes:
    body = b'WAVE' + b''.join(chunks)
    return b'RIFF' + struct.pack('<I', len(body)) + body


def put(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def chunks_of(data: bytes) -> list[tuple[bytes, bytes]]:
    """Every chunk of a WAV file, read here and not by piece.py. The file must end exactly where its last chunk does."""
    assert data[:4] == b'RIFF' and data[8:12] == b'WAVE' and struct.unpack('<I', data[4:8])[0] == len(data) - 8, 'RIFF 头不对'
    out, at = [], 12
    while at < len(data):
        name, size = data[at:at + 4], struct.unpack('<I', data[at + 4:at + 8])[0]
        out.append((name, data[at + 8:at + 8 + size]))
        at += 8 + size + (size & 1)
    assert at == len(data), '文件比它的块长'
    return out


def tree() -> dict[str, tuple[int, int]]:
    """Every file and folder made so far, files with size and time: a refusal must leave all of it as it was."""
    return {str(p.relative_to(HERE)): (p.stat().st_size, p.stat().st_mtime_ns) if p.is_file() else (-1, 0) for p in sorted(HERE.rglob('*'))}


def aged(*paths: Path) -> dict[Path, int]:
    """Give files an old date and say which: a file written again would get a new one."""
    for path in paths:
        os.utime(path, (1_700_000_000, 1_700_000_000))
    return {path: path.stat().st_mtime_ns for path in paths}


@contextlib.contextmanager
def flipped(path: Path, at: int) -> Iterator[None]:
    """One byte of a file turned over, and put back when the block ends."""
    with path.open('r+b') as f:
        f.seek(at)
        was = f.read(1)
        f.seek(at)
        f.write(bytes([was[0] ^ 1]))
    try:
        yield
    finally:
        with path.open('r+b') as f:
            f.seek(at)
            f.write(was)


# ---------------------------------------------------------------- running piece.py

def run(*argv: Any) -> str:
    """What a command printed. It must end with 0; a refusal comes out as the exception it is."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = piece.main([str(word) for word in argv])
    assert code == 0, f'返回了 {code}'
    return out.getvalue()


def stopped(act: Callable[[], Any]) -> str:
    """What a refusal said; '' when there was none."""
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            act()
    except film.Stop as stop:
        return str(stop) or '（拒绝了，可是没有话）'
    return ''


def refused(name: str, argv: list, *needles: str) -> None:
    """A command must be refused with a `film.Stop` that says these things, and must leave every file as it was."""
    before = tree()
    said = stopped(lambda: piece.main([str(word) for word in argv]))
    lacking = [needle for needle in needles if needle not in said]
    why = '没有被拒绝' if not said else f'话里没有 {lacking}：{said}' if lacking else '拒绝了，可是动了文件' if tree() != before else ''
    ok(f'拒绝·{name}', not why, why)
    if VERBOSE and said:
        print(f'    ↳ {said}', flush=True)


def cut(project: str, master: Path, *more: Any, start: int = 0, frames: int = 10) -> list:
    return ['cut', '--project', project, '--master', master, *more, '--start-frame', start, '--frames', frames]


# ---------------------------------------------------------------- the checks

def setup() -> None:
    S.pcm, S.voice = sound(LONG, 1), sound(LONG, 2)
    S.floats = array.array('f', (value / 32768 for value in array.array('h', S.pcm))).tobytes()
    S.song = put(ROOT / 'songs' / 'song.wav', riff(chunk(b'fmt ', form()), chunk(b'data', S.pcm)))  # inside the small root
    S.vox = put(AWAY / 'vox.wav', riff(chunk(b'fmt ', form()), chunk(b'data', S.voice)))  # outside it
    S.info = chunk(b'LIST', b'INFOISFT' + struct.pack('<I', 5) + b'odd!\0')  # 17 bytes: an odd length, so a filling byte follows
    S.mix = put(AWAY / 'mix_f32.wav', riff(chunk(b'fmt ', form(3, bits=32, long=18)), chunk(b'fact', struct.pack('<I', LONG)), S.info, chunk(b'data', S.floats)))
    S.tiny = put(AWAY / 'tiny.wav', riff(chunk(b'fmt ', form()), chunk(b'data', S.pcm[:SHORT * 4])))
    for name in ('P16', 'F32', 'WRAP', 'REF', 'EDGE', 'CLASH', 'LEFT', 'BROKEN', 'RACE'):
        (ROOT / 'projects' / name).mkdir(parents=True)
    (AWAY / 'NOTFILM').mkdir()
    ok('准备：film.ROOT 指到了小目录，合成的源文件带着不满一帧的 328 个采样', film.ROOT == ROOT and len(S.info) == 26 and LONG % PER == 328)


def part_pcm() -> None:
    home = ROOT / 'projects' / 'P16'
    room = home / 'audio' / 'piece'
    said = run(*cut('P16', S.song, start=3, frames=840))
    made = room / 'song_f3-843.wav'
    with wave.open(str(made), 'rb') as w:
        shape, heard = (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()), w.readframes(w.getnframes())
    want = S.pcm[3 * PER * 4:843 * PER * 4]
    whole = b'RIFF' + struct.pack('<I', 36 + len(want)) + b'WAVE' + b'fmt ' + struct.pack('<I', 16) + form() + b'data' + struct.pack('<I', len(want)) + want
    ok('16位：片段正好是 840 帧 × 2000 个采样，48000 Hz、2 声道（wave 模块读的）', shape == (2, 2, 48000, 840 * PER), shape)
    ok('16位：片段逐采样等于源文件第 3 到 843 帧（wave 模块读出来，和合成时的数比）', heard == want)
    ok('16位：整个文件逐字节等于这里独立拼出来的，只有 RIFF、fmt、data 三块', made.read_bytes() == whole and [name for name, _ in chunks_of(whole)] == [b'fmt ', b'data'])
    ok('16位：没有留下临时文件', sorted(p.name for p in room.iterdir()) == ['piece.json', 'song_f3-843.wav'], [p.name for p in room.iterdir()])
    ok('比较这一步自己不是永远过：对的那一段是一样；起点差一个采样、长度差一个采样、换一份源文件，都是不一样',
       piece._compare(made, S.song, 6000, 1680000) and not piece._compare(made, S.song, 6001, 1680000) and not piece._compare(made, S.song, 6000, 1679999)
       and not piece._compare(made, S.vox, 6000, 1680000))
    record = json.loads((room / 'piece.json').read_text('utf-8'))
    numbers = {'schema': 'lmv-piece/1', 'fps': 24, 'sample_rate': 48000, 'samples_per_frame': 2000, 'start_frame': 3, 'frames': 840, 'end_frame': 843,
               'start_sample': 6000, 'samples': 1680000, 'start_s': 0.125, 'end_s': 35.125}
    ok('piece.json：帧、采样、秒都对', all(record.get(key) == value for key, value in numbers.items()), record)
    master = {'source': {'path': 'songs/song.wav', 'sha256': sha(S.song), 'bytes': S.song.stat().st_size, 'samples': LONG},
              'piece': {'path': 'projects/P16/audio/piece/song_f3-843.wav', 'sha256': hashlib.sha256(whole).hexdigest(), 'bytes': len(whole)}, 'verified': 'sample-exact'}
    ok('piece.json：母带的路径、指纹、字节数、采样数和这里另算的一样', record['pieces'] == {'master': master} and 'timing' not in record and 'made_utc' in record, record['pieces'])
    words = ('第 3 到 843 帧（0.1 秒到 35.1 秒）', '共 840 帧、35.0 秒，1 个文件', hashlib.sha256(whole).hexdigest()[:8], '逐采样核对：一样',
             'LMV.cmd beats song "projects\\P16\\audio\\piece\\song_f3-843.wav" --out projects\\P16\\plan\\song.json', 'LMV.cmd beats files --project P16 --vocals')
    ok('打印：帧段、几分几秒、几个文件、指纹前 8 位、“逐采样核对：一样”、接下来两条命令', all(word in said for word in words), said)

    dates = aged(made, room / 'piece.json')
    said = run('cut', '--project', 'P16', '--master', S.song, '--vocals', S.vox, '--start-sample', 6000, '--samples', 1680000)
    voice = room / 'vox_f3-843.wav'
    with wave.open(str(voice), 'rb') as w:
        heard = w.readframes(w.getnframes())
    ok('加干声：同一段改用采样数来写，母带片段没有重写，干声逐采样等于它的源文件那一段',
       made.stat().st_mtime_ns == dates[made] and heard == S.voice[3 * PER * 4:843 * PER * 4] and '早就在了，没有重写' in said and '这次切的' in said, said)
    record = json.loads((room / 'piece.json').read_text('utf-8'))
    ok('加干声：piece.json 里母带那一项没变，多了干声；根目录外面的源文件记的是绝对路径',
       record['pieces']['master'] == master and record['pieces']['vocals']['source'] == {'path': str(S.vox), 'sha256': sha(S.vox), 'bytes': S.vox.stat().st_size, 'samples': LONG}
       and record['pieces']['vocals']['piece']['sha256'] == sha(voice), record['pieces'])
    ok('加干声：下一步的 beats files 命令两个片段都写上了',
       'LMV.cmd beats files --project P16 --vocals "projects\\P16\\audio\\piece\\vox_f3-843.wav" --master "projects\\P16\\audio\\piece\\song_f3-843.wav"' in said, said)

    dates, kept = aged(made, voice, room / 'piece.json'), (room / 'piece.json').read_bytes()
    run('cut', '--project', 'P16', '--master', S.song, '--vocals', S.vox, '--start-frame', 3, '--frames', 840)
    ok('同样的命令跑第二次：两个片段和 piece.json 都没有重写', all(path.stat().st_mtime_ns == date for path, date in dates.items()) and (room / 'piece.json').read_bytes() == kept)
    run(*cut('P16', S.song, start=3, frames=840))
    ok('后来的命令少写了干声：登记过的干声还在，什么都没有重写', all(path.stat().st_mtime_ns == date for path, date in dates.items()) and (room / 'piece.json').read_bytes() == kept)


def part_facts() -> None:
    home = ROOT / 'projects' / 'P16'
    lines = ['这部片子用的是《song.wav》的第 3 到 843 帧（0.1 秒到 35.1 秒），共 840 帧、35.0 秒；逐采样核对过', '干声《vox.wav》切的是同一段，也逐采样核对过']
    ok('facts：两行，字是这样的', piece.facts(home) == lines, piece.facts(home))
    ok('facts 里时间的写法：第 2149 到 2989 帧是“1 分 29.5 秒到 2 分 04.5 秒”', piece._span(piece.Stretch(2149, 840)) == '第 2149 到 2989 帧（1 分 29.5 秒到 2 分 04.5 秒）')
    ok('verify：对得上，是空串', piece.verify(home) == '', piece.verify(home))
    said = run('check', '--project', 'P16')
    ok('check：全对，只打印一行“还是那一段”', said == '还是那一段：第 3 到 843 帧（0.1 秒到 35.1 秒），母带、干声都和源文件逐采样比过，一样\n', said)
    ok('没切过片段的片子：facts 是 []，verify 是空串', piece.facts(ROOT / 'projects' / 'REF') == [] and piece.verify(ROOT / 'projects' / 'REF') == '')
    ok('不带参数或者 -h：打印写法，返回 0', '写成这样' in run() and '写成这样' in run('-h'))


def part_float() -> None:
    room = ROOT / 'projects' / 'F32' / 'audio' / 'piece'
    S.lrc = put(AWAY / 'words.lrc', LRC.encode('utf-8-sig'))
    S.full = full_table(sha(S.mix))
    S.table = put(ROOT / 'projects' / 'WHOLE' / 'plan' / 'song.json', json.dumps(S.full, ensure_ascii=False, indent=2).encode('utf-8'))
    S.said = run(*cut('F32', S.mix, '--lrc', S.lrc, '--timetable', S.table, start=10, frames=840))
    made = room / 'mix_f32_f10-850.wav'
    data = made.read_bytes()
    parts, shape, want = chunks_of(data), form(3, bits=32, long=18), S.floats[10 * PER * 8:850 * PER * 8]
    whole = (b'RIFF' + struct.pack('<I', 4 + 26 + 12 + 8 + len(want)) + b'WAVE' + b'fmt ' + struct.pack('<I', 18) + shape + b'fact' + struct.pack('<II', 4, 840 * PER)
             + b'data' + struct.pack('<I', len(want)) + want)
    ok('浮点：带 fact 和奇数长 LIST 的源，能切到最后一个整帧（第 10 到 850 帧）', made.is_file())
    ok('浮点：片段里只有 fmt、fact、data，源文件的 LIST 没带；fmt 和源文件逐字节相同', [name for name, _ in parts] == [b'fmt ', b'fact', b'data'] and parts[0][1] == shape)
    ok('浮点：补的 fact 写的是 1680000（每声道的采样数）', parts[1][1] == struct.pack('<I', 840 * PER))
    ok('浮点：片段正好是 840 帧 × 2000 个采样，逐采样等于源文件那一段（这里自己解析，和合成时的数比）', len(parts[2][1]) == 840 * PER * 8 and parts[2][1] == want)
    ok('浮点：整个文件逐字节等于这里独立拼出来的', data == whole)
    said = run('check', '--project', 'F32')
    ok('浮点：verify 对得上，check 说还是那一段', piece.verify(ROOT / 'projects' / 'F32') == '' and said == '还是那一段：第 10 到 850 帧（0.4 秒到 35.4 秒），母带和源文件逐采样比过，一样\n', said)


LRC = '\r\n'.join((
    '[ti:测试]', '[ar:某人]', '[length:00:35.74]', '',
    '[00:00.10]前面的一行',
    '[00:00.20]<00:00.20>从<00:00.30>前<00:00.50>面<00:00.90>',
    '[00:00.40]贴着开头的一行',
    '[00:01.00]第一行',
    '[00:10.50]<00:10.50>가<00:11.00>나<00:11.75>',
    '[01:05.00][00:20.00]重复的一行',
    '[00:35.00]<00:35.00>last <00:35.30>word<00:36.20>',
    '[00:35.41]快到结尾',
    '[00:40.00]后面的一行', ''))
LRC_PIECE = '\r\n'.join((
    '[00:00.00]贴着开头的一行',
    '[00:00.583]第一行',
    '[00:10.083]<00:10.083>가<00:10.583>나<00:11.333>',
    '[00:19.583]重复的一行',
    '[00:34.583]<00:34.583>last <00:34.883>word<00:35.783>', ''))


def part_lyrics() -> None:
    room = ROOT / 'projects' / 'F32' / 'audio' / 'piece'
    made = room / 'words_f10-850.lrc'
    ok('歌词：留下的行、换算后的时间、文字都和手算的一样，BOM 和换行照旧', made.read_bytes() == LRC_PIECE.encode('utf-8-sig'), made.read_bytes().decode('utf-8-sig'))
    note = json.loads((room / 'piece.json').read_text('utf-8'))['timing']['lrc']
    counts = {key: note.get(key) for key in ('kept', 'dropped', 'past_end', 'from_before', 'early')}
    ok('歌词：piece.json 记着留 5 行、丢 5 行，1 行唱到后面、1 行从前面唱进来、1 行贴着开头', counts == {'kept': 5, 'dropped': 5, 'past_end': 1, 'from_before': 1, 'early': 1}, counts)
    ok('歌词：piece.json 记着源和结果的路径、指纹', note['source'] == {'path': str(S.lrc), 'sha256': sha(S.lrc), 'bytes': S.lrc.stat().st_size}
       and note['piece'] == {'path': 'projects/F32/audio/piece/words_f10-850.lrc', 'sha256': sha(made), 'bytes': made.stat().st_size}, note)
    ok('歌词：打印里说了留几行丢几行，下一步的 beats song 带上了 --lrc', '留 5 行，丢 5 行' in S.said and '--lrc "projects\\F32\\audio\\piece\\words_f10-850.lrc"' in S.said, S.said)
    data, counts = piece._lyrics('[00:12.34]하나\n[00:01.00]둘\n[01:00.5]<01:00.5>셋<01:01>\n'.encode(), 'x.lrc', piece.Stretch(48, 2400))
    ok('歌词：起点落在整秒上，时间的写法一位都不变', data.decode() == '[00:10.34]하나\n[00:58.5]<00:58.5>셋<00:59>\n' and (counts['kept'], counts['dropped']) == (2, 1), data.decode())
    with flipped(made, 12):
        said = run('check', '--project', 'F32')
        ok('歌词：片段歌词被人改了，check 照样说声音还是那一段，另外提醒一句', said.startswith('还是那一段') and '提醒：片段里的歌词被改过' in said, said)
    tools, why = line_tools()
    if not tools:
        return unproven('歌词：用这条线自己的读法（align.parse_word_lrc）再读一遍', why)
    words = [(word['raw_text'], word['start']) for word in tools[1].parse_word_lrc(made)]
    want = [('贴着开头的一行', 0.0), ('第一行', 0.583), ('가', 10.083), ('나', 10.583), ('重复的一行', 19.583), ('last ', 34.583), ('word', 34.883)]
    ok('歌词：用这条线自己的读法（align.parse_word_lrc）读出来，字和时间也是这几个', words == want, words)
    whole = {(word['raw_text'], word['start']) for word in tools[1].parse_word_lrc(S.lrc)}
    ok('歌词：片段里每个字，整首歌的歌词里都有，时间正好差 10 帧', all(any(text == had and abs(max(at - 10 / 24, 0) - start) < 0.00051 for had, at in whole) for text, start in words))


def full_table(mark: str) -> dict:
    """A time table of the whole made-up song, in the shapes beats writes and people add to."""
    def at(frame: int, **more: Any) -> dict:
        return {'frame': frame, 'time_s': round(frame / 24, 4), 'sample': frame * PER, **more}
    beats = [at(frame, beat_index=n, is_downbeat=n % 4 == 0, strength=0.5) for n, frame in enumerate([4, *range(10, 851, 12)])]
    beats[1]['time_s'] = 0.4127  # the beat itself falls a little before the frame it is counted to
    closure = {'word_index': 0, 'word': '봄', 'syllable': '봄', 'lang': 'KO', 'position': 'initial', 'consonant': 'ㅂ', 'time_s': 5.0, 'frame': 120,
               'tolerance_ms': 42, 'tolerance_frames': 1, 'window_s': [4.9583, 5.0417], 'frame_window': [119, 121]}
    return {
        'schema_version': '7.0', 'master_path': 'D:\\somewhere\\song.mp3', 'master_sha256': 'f' * 64, 'master_bytes': 123, 'sample_rate': 48000, 'channels': 2,
        'total_samples': LONG, 'duration_s': round(LONG / 48000, 6), 'fps': 24, 'samples_per_frame': 2000, 'total_frames': 851, 'integrated_lufs': -9.8, 'lra_lu': 5.1,
        'true_peak_dbtp': -0.3, 'needs_work_master': True, 'confirmed_by_owner': True, 'owner_quote': '行',
        'sections': [{'id': 'SEC-01', 'label': 'intro', 'start_frame': 0, 'end_frame': 300, 'start_s': 0.0, 'end_s': 12.5, 'draft': False, 'note_ko': '도입'},
                     {'id': 'SEC-02', 'label': 'chorus', 'start_frame': 300, 'end_frame': 700, 'start_s': 12.5, 'end_s': 29.1667, 'draft': False},
                     {'id': 'SEC-03', 'label': 'outro', 'start_frame': 700, 'end_frame': 851, 'start_s': 29.1667, 'end_s': 35.4583, 'draft': True}],
        'closures': [closure], 'bilabial_closures': [closure],
        'tracks': {
            'beats': beats, 'bars': [at(beat['frame'], bar_index=n) for n, beat in enumerate(beats[::4])],
            'phrases': [at(beat['frame'], phrase_index=n) for n, beat in enumerate(beats[::16])],
            'drum_events': [at(100, kind='drums_in', low_energy=0.4), at(850, kind='drums_out', low_energy=0.1)],
            'words': [{'index': 0, 'line_index': 0, 'raw_text': '봄', 'text': '봄', 'start': 5.0, 'end': 5.4, 'frame': 120, 'end_frame': 130, 'sample': 240000, 'lang': 'KO'},
                      {'index': 1, 'line_index': 1, 'raw_text': '끝', 'text': '끝', 'start': 35.3333, 'end': 35.45, 'frame': 848, 'end_frame': 851, 'sample': 1696000}],
            'breaths': [{'frame': 12, 'start_frame': 6, 'end_frame': 18, 'start_s': 0.25, 'end_s': 0.75, 'gap_s': 0.5},  # begins before the piece, is counted inside it
                        {'frame': 300, 'start_frame': 296, 'end_frame': 304, 'start_s': 12.3333, 'end_s': 12.6667, 'gap_s': 0.3333, 'time_s': 12.5, 'sample': 600000}],
            'action_peaks': [at(5, onset_strength=0.2, loudness=0.3), at(400, onset_strength=0.9, loudness=0.7)]},
        'cues': [{'start': 0.2, 'end': 0.38, 'ko': '앞'}, {'start': 0.41, 'end': 3.0, 'ko': '첫 줄'}, {'start': 20.0, 'end': 22.5, 'ko': '가운데', 'zh': '中间'},
                 {'start': 35.2, 'end': 36.0, 'ko': '끝'}, {'start': 35.41, 'end': 35.45, 'ko': '밖'}],
        'working_master': {'path': 'mix_f32.wav', 'sha256': mark, 'sample_rate': 48000, 'channels': 2, 'total_samples': LONG},
        'tempo_estimate': {'bpm': 120.0, 'first_beat_s': 0.4167, 'source': 'test'}, 'lyric_source': {'path': 'words.lrc'}, 'energy_summary': {'mean_loudness': 0.5, 'accent_count': 9}}


def moved(event: dict) -> dict:
    """The rule, written a second time here: frames less 10, samples less 20,000, seconds less 10/24. Then held inside the piece as
    beats holds a word inside a song (frames in 0..840, no second below zero), and an entry held that way says so."""
    plain = {key: event[key] - 10 for key in ('frame', 'start_frame', 'end_frame') if key in event}
    plain |= {key: round(event[key] - 10 / 24, 4) for key in ('time_s', 'start_s', 'end_s', 'start', 'end') if key in event}
    held = {key: max(value, 0.0) if isinstance(value, float) else min(max(value, 0), 840) for key, value in plain.items()}
    return event | held | ({'sample': event['sample'] - 10 * PER} if 'sample' in event else {}) | ({'cut_at_edge': True} if held != plain else {})


def part_table() -> None:
    room = ROOT / 'projects' / 'F32' / 'audio' / 'piece'
    made, master = room / 'song_f10-850.json', room / 'mix_f32_f10-850.wav'
    doc = json.loads(made.read_text('utf-8'))
    head = {'master_path': str(master), 'master_sha256': sha(master), 'master_bytes': master.stat().st_size, 'sample_rate': 48000, 'channels': 2, 'total_samples': 840 * PER,
            'duration_s': 35.0, 'fps': 24, 'samples_per_frame': 2000, 'total_frames': 840, 'needs_work_master': False, 'schema_version': '7.0'}
    ok('时间表：写在 audio\\piece\\song_f10-850.json，没有碰 plan\\song.json', made.is_file() and not (ROOT / 'projects' / 'F32' / 'plan').exists())
    ok('时间表：母带、长度、帧数换成了片段的', all(doc.get(key) == value for key, value in head.items()), {key: doc.get(key) for key in head})
    ok('时间表：confirmed_by_owner 是 false，owner_quote 是 null，响度三项是 null',
       doc['confirmed_by_owner'] is False and doc['owner_quote'] is None and all(doc[key] is None for key in ('integrated_lufs', 'lra_lu', 'true_peak_dbtp')))
    want = {name: [moved(event) for event in events if 10 <= event['frame'] < 850] for name, events in S.full['tracks'].items()}
    ok('时间表：七条轨道里落在这一段的记号都在，帧、采样、秒都减掉了起点', doc['tracks'] == want, {name: len(events) for name, events in doc['tracks'].items()})
    beats = doc['tracks']['beats']
    ok('时间表：节拍从第 0 帧起每 12 帧一个，第 4 帧和第 850 帧的没带；编号还是整首歌里的',
       [beat['frame'] for beat in beats] == list(range(0, 829, 12)) and [beat['beat_index'] for beat in beats] == list(range(1, 71))
       and beats[1] == {'frame': 12, 'time_s': 0.5, 'sample': 24000, 'beat_index': 2, 'is_downbeat': False, 'strength': 0.5}, beats[:2])
    word, breath = doc['tracks']['words'][1], doc['tracks']['breaths'][0]
    ok('时间表：伸到片段外面的时间截在边上，并且记了一笔（比开头早一点的拍子记成 0 秒；唱过结尾的字帧数截到 840，秒数照实；从前面开始的换气起点记成 0）',
       (beats[0]['time_s'], beats[0]['cut_at_edge']) == (0.0, True) and 'cut_at_edge' not in beats[1]
       and (word['frame'], word['end_frame'], word['end'], word['cut_at_edge']) == (838, 840, 35.0333, True)
       and breath == {'frame': 2, 'start_frame': 0, 'end_frame': 8, 'start_s': 0.0, 'end_s': 0.3333, 'gap_s': 0.5, 'cut_at_edge': True}, (beats[0], word, breath))
    sections = [(s['start_frame'], s['end_frame'], s['start_s'], s['end_s'], s['whole_start_frame'], s['whole_end_frame'], s['draft']) for s in doc['sections']]
    ok('时间表：三个段落都截到了这一段里，原来在整首歌的位置记在旁边',
       sections == [(0, 290, 0.0, 12.0833, 0, 300, False), (290, 690, 12.0833, 28.75, 300, 700, False), (690, 840, 28.75, 35.0, 700, 851, True)]
       and doc['sections'][0]['note_ko'] == '도입', sections)
    closure = {**S.full['closures'][0], 'time_s': 4.5833, 'frame': 110, 'window_s': [4.5416, 4.625], 'frame_window': [109, 111]}
    ok('时间表：闭嘴点连同它的前后窗口一起挪了', doc['closures'] == [closure] and doc['bilabial_closures'] == [closure], doc['closures'])
    cues = [{'start': 0.0, 'end': 2.5833, 'ko': '첫 줄', 'whole_line': 2, 'cut_at_edge': True}, {'start': 19.5833, 'end': 22.0833, 'ko': '가운데', 'zh': '中间', 'whole_line': 3},
            {'start': 34.7833, 'end': 35.5833, 'ko': '끝', 'whole_line': 4}]
    ok('时间表：歌词行留下 3 行（照最近的帧算在这一段里的），丢 2 行，文字没动；比开头早不到半帧的那行记成 0 秒', doc['cues'] == cues, doc['cues'])
    origin = {'timetable_sha256': sha(S.table), 'master_sha256': sha(S.mix), 'start_frame': 10, 'frames': 840, 'end_frame': 850, 'start_sample': 20000, 'samples': 1680000,
              'not_measured': ['integrated_lufs', 'lra_lu', 'true_peak_dbtp'], 'left_out': ['energy_summary', 'lyric_source', 'tempo_estimate', 'working_master'],
              'cut_at_edge': 4}  # one beat, one word, one breath, one line
    ok('时间表：写明是从哪份时间表、哪份母带的哪一段换算的，哪几栏没量、哪几栏没带', doc['cut_from'] == origin, doc['cut_from'])
    note = json.loads((room / 'piece.json').read_text('utf-8'))['timing']['timetable']
    events = sum(len(events) for events in want.values()) + 1
    ok('时间表：piece.json 记着源和结果的路径、指纹，留 3 行丢 2 行',
       note == {'source': {'path': 'projects/WHOLE/plan/song.json', 'sha256': sha(S.table), 'bytes': S.table.stat().st_size},
                'piece': {'path': 'projects/F32/audio/piece/song_f10-850.json', 'sha256': sha(made), 'bytes': made.stat().st_size},
                'kept': 3, 'dropped': 2, 'sections': 3, 'events': events, 'cut_at_edge': 4}, note)
    ok('时间表：打印里说了有 4 条截在了边上', '其中 4 条的时间伸到这一段外面、截在了边上' in S.said, S.said)
    tools, why = line_tools()
    if not tools:
        return unproven('时间表：换算出来的那份过 beats 的 validate_song_json', why)
    ok('时间表：这里造的整首歌时间表，beats 的 validate_song_json 认', tools[0].validate_song_json(S.full) == (True, []), tools[0].validate_song_json(S.full))
    ok('时间表：换算出来的那份，beats 的 validate_song_json 也认', tools[0].validate_song_json(doc) == (True, []), tools[0].validate_song_json(doc))


def line_tools() -> tuple[tuple | None, str]:
    """beats and align of the same draft, to read what piece.py wrote the way the line will read it; (None, why) when they cannot be loaded here."""
    if 'tools' not in vars(S):
        numbers = Path(sys.executable).resolve().parents[1] / 'qc' / 'lib312'  # numpy lives with the installed line, not in the draft
        if numbers.is_dir() and str(numbers) not in sys.path:
            sys.path.append(str(numbers))
        try:
            import align
            import beats
            S.tools = (beats, align), ''
        except Exception as exc:
            S.tools = None, f'这里导入不了 beats：{type(exc).__name__}: {exc}'
    return S.tools


def part_wrapped() -> None:
    room = ROOT / 'projects' / 'WRAP' / 'audio' / 'piece'
    body = random.Random(3).randbytes(SHORT * 6)
    shape = form(0xFFFE, bits=24, long=40, inner=1)
    source = put(AWAY / 'wrapped24.wav', riff(chunk(b'fmt ', shape), S.info, chunk(b'data', body)))
    run(*cut('WRAP', source, start=5, frames=20))
    parts = chunks_of((room / 'wrapped24_f5-25.wav').read_bytes())
    ok('长格式包着 24 位 PCM：能切，只有 fmt、data，不补 fact，逐采样相同', [name for name, _ in parts] == [b'fmt ', b'data'] and parts[0][1] == shape
       and parts[1][1] == body[5 * PER * 6:25 * PER * 6])
    shape = form(0xFFFE, bits=32, long=40, inner=3)
    put(AWAY / 'f' / 'wrapped32f.wav', riff(chunk(b'fmt ', shape), chunk(b'data', S.floats[:SHORT * 8])))
    (ROOT / 'projects' / 'WRAPF').mkdir()
    run(*cut('WRAPF', AWAY / 'f' / 'wrapped32f.wav', start=5, frames=20))
    parts = chunks_of((ROOT / 'projects' / 'WRAPF' / 'audio' / 'piece' / 'wrapped32f_f5-25.wav').read_bytes())
    ok('长格式包着浮点：补了 fact（40000），逐采样相同', [name for name, _ in parts] == [b'fmt ', b'fact', b'data'] and parts[1][1] == struct.pack('<I', 20 * PER)
       and parts[2][1] == S.floats[5 * PER * 8:25 * PER * 8])


def part_refused_stretch() -> None:
    tiny = ['cut', '--project', 'REF', '--master', S.tiny]
    refused('空段（0 帧）', [*tiny, '--start-frame', 0, '--frames', 0], '空的', '至少要 1 帧')
    refused('空段（0 个采样）', [*tiny, '--start-sample', 0, '--samples', 0], '空的')
    refused('空段（帧数是负的）', [*tiny, '--start-frame', 5, '--frames', -3], '空的')
    refused('起点为负（帧）', [*tiny, '--start-frame', -1, '--frames', 10], '起点不能在歌开始之前')
    refused('起点为负（采样）', [*tiny, '--start-sample', -2000, '--samples', 20000], '起点不能在歌开始之前')
    refused('超出歌长（起点就在歌外面）', [*tiny, '--start-frame', 100, '--frames', 10], '只有 30 个整帧', '已经在它外面了')
    refused('超出歌长（只超出最后不满一帧的那一点）', [*tiny, '--start-frame', 0, '--frames', 31], '只有 30 个整帧', '不满一帧的 328 个采样，不算', '最多能切 30 帧')
    refused('超出歌长（用采样数写，只多一帧）', [*tiny, '--start-sample', 2000, '--samples', 60000], '盖不住', '最多能切 29 帧')
    refused('起点不在帧上', [*tiny, '--start-sample', 2001, '--samples', 20000], '--start-sample 2001', '2000 的整数倍', '2000 和 4000')
    refused('长度不在帧上', [*tiny, '--start-sample', 2000, '--samples', 19999], '--samples 19999', '2000 的整数倍')
    refused('两种写法都写了', [*tiny, '--start-frame', 0, '--frames', 5, '--start-sample', 0, '--samples', 10000], '两种写法只用一种')
    refused('只写了起点没写长度', [*tiny, '--start-frame', 0], '两个数都要有')
    refused('没写切哪一段', tiny, '写清切哪一段')
    refused('帧数不是整数', [*tiny, '--start-frame', 0, '--frames', '3.5'], '--frames 要写整数')
    refused('没写母带', ['cut', '--project', 'REF', '--start-frame', 0, '--frames', 5], '--master')
    refused('没写片子', ['cut', '--master', S.tiny, '--start-frame', 0, '--frames', 5], '--project')
    refused('不认识的写法', [*tiny, '--start-frame', 0, '--frames', 5, '--overwrite'], '不认识的写法：--overwrite', '写成这样')
    refused('不认识的命令', ['trim', '--project', 'REF'], '只有 cut 和 check 两条命令，没有 trim', '写成这样')
    refused('选项后面没跟值', [*tiny, '--frames', 5, '--start-frame'], '命令没写对', '写成这样')
    run(*cut('EDGE', S.tiny, start=0, frames=30))
    ok('正好切到最后一个整帧不算超出（30 帧的源切满 30 帧）', (ROOT / 'projects' / 'EDGE' / 'audio' / 'piece' / 'tiny_f0-30.wav').stat().st_size == 44 + 30 * PER * 4)


def part_refused_sound() -> None:
    body, fmt = S.pcm[:SHORT * 4], chunk(b'fmt ', form())
    cases = {
        '44.1 kHz': (riff(chunk(b'fmt ', form(rate=44100)), chunk(b'data', body)), ('44100 Hz、2 声道', '要 48000 Hz、2 声道')),
        '单声道': (riff(chunk(b'fmt ', form(channels=1)), chunk(b'data', body)), ('48000 Hz、1 声道',)),
        '压缩格式标签（0x0055）': (riff(chunk(b'fmt ', form(kind=0x55)), chunk(b'data', body)), ('压缩过', '0x0055')),
        '长格式里包的是压缩格式': (riff(chunk(b'fmt ', form(0xFFFE, long=40, inner=0x55)), chunk(b'data', body)), ('压缩过', '0xfffe')),
        '格式头不合常规（fmt 长 20 字节）': (riff(chunk(b'fmt ', form() + bytes(4)), chunk(b'data', body)), ('格式头写得不合常规', '0x0001')),
        '格式头不合常规（24 位装在 4 字节里）': (riff(chunk(b'fmt ', struct.pack('<HHIIHH', 1, 2, 48000, 384000, 8, 24)), chunk(b'data', body)), ('格式头写得不合常规',)),
        '两个 fmt': (riff(fmt, fmt, chunk(b'data', body)), ('不是一份规矩的 WAV',)),
        '两个 data': (riff(fmt, chunk(b'data', body), chunk(b'data', body)), ('不是一份规矩的 WAV',)),
        'data 在 fmt 前面': (riff(chunk(b'data', body), fmt), ('不是一份规矩的 WAV',)),
        'data 长度超过文件': (riff(fmt, b'data' + struct.pack('<I', len(body) + 4000) + body), ('不是一份规矩的 WAV',)),
        'RIFF 大小和文件大小不符（后面多了东西）': (riff(fmt, chunk(b'data', body)) + b'tail', ('不是一份规矩的 WAV',)),
        'RIFF 大小和文件大小不符（文件被截短）': (riff(fmt, chunk(b'data', body))[:-4000], ('不是一份规矩的 WAV',)),
        'RIFF 大小和文件大小不符（块都好好的，只有头上那个数不对）': (b'RIFF' + struct.pack('<I', 34 + len(body)) + riff(fmt, chunk(b'data', body))[8:], ('不是一份规矩的 WAV',)),
        'LIST/wavl': (riff(fmt, chunk(b'LIST', b'wavl' + chunk(b'data', body[:400])), chunk(b'data', body)), ('不是一份规矩的 WAV',)),
        '没有 data': (riff(fmt, S.info), ('不是一份规矩的 WAV',)),
        '最后一个采样不完整': (riff(fmt, chunk(b'data', body[:-2])), ('最后一个采样不完整',)),
        '不是 WAV（一段文字）': ('这不是声音'.encode() * 50, ('不是一份规矩的 WAV',)),
        '不是 WAV（空文件）': (b'', ('不是一份规矩的 WAV',)),
    }
    for n, (name, (data, needles)) in enumerate(cases.items()):
        refused(name, cut('REF', put(AWAY / 'bad' / f'bad{n}.wav', data), frames=5), '母带', 'LMV.cmd beats work-master', '--copy-if-48k', *needles)
    refused('母带不存在', cut('REF', AWAY / 'nothing.wav'), '找不到母带')
    brief = put(AWAY / 'brief_vox.wav', riff(fmt, chunk(b'data', S.voice[:800 * PER * 4])))
    refused('干声比母带短，盖不住这一段（母带也不切）', cut('REF', S.song, '--vocals', brief, start=3, frames=840), '干声 brief_vox.wav 只有 800 个整帧', '盖不住')
    refused('干声不是 48 kHz（母带也不切）', cut('REF', S.tiny, '--vocals', AWAY / 'bad' / 'bad0.wav', frames=5), '干声', '44100 Hz')
    twin = put(AWAY / 'twin' / 'tiny.wav', riff(fmt, chunk(b'data', S.voice[:SHORT * 4])))
    refused('母带和干声同名，片段会撞名', cut('REF', S.tiny, '--vocals', twin, frames=5), '都叫 tiny', '撞名')
    real = piece._whole
    with mock.patch.object(piece, '_whole', lambda what, given, home: dataclasses.replace(real(what, given, home), samples=10 ** 6)):
        refused('源文件比它自己说的短，读到一半就没有了', cut('REF', S.tiny, start=100, frames=10), 'tiny.wav 读到一半就没有了')


def part_refused_place() -> None:
    refused('片子不在 projects 下面（绝对路径）', cut(str(AWAY / 'NOTFILM'), S.tiny), '要直接放在', 'projects')
    refused('片子不在 projects 下面（用 .. 绕出去）', cut('..\\away\\NOTFILM', S.tiny), '要直接放在')
    refused('片子的文件夹不是直接放在 projects 里的（给的是片子里面的子文件夹）', cut('projects\\P16\\audio', S.tiny), '要直接放在')
    refused('没有这部片子', cut('NOPE', S.tiny), '没有 NOPE 这部片子的文件夹')
    refused('check：没有这部片子', ['check', '--project', 'NOPE'], '没有 NOPE 这部片子的文件夹')
    refused('check：这部片子没登记过片段', ['check', '--project', 'REF'], '没有登记过片段')
    old = put(ROOT / 'projects' / 'CLASH' / 'audio' / 'piece' / 'tiny_f0-10.wav', b'another file under the same name')
    refused('目标已存在但内容不同（不覆盖）', cut('CLASH', S.tiny), '已经有了', '没有覆盖', piece.AWAY)
    ok('目标已存在但内容不同：原来那个文件一个字节没动，也没有登记', old.read_bytes() == b'another file under the same name' and not (old.parent / 'piece.json').exists())
    refused('同一部片子再切另一段', cut('P16', S.song, start=4, frames=840), 'P16 已经登记了一段', '第 3 到 843 帧', '一部片子只登记一段', piece.AWAY)
    refused('同一部片子再切另一段（长度不同）', cut('P16', S.song, start=3, frames=600), '已经登记了一段')
    other = put(AWAY / 'remix.wav', riff(chunk(b'fmt ', form()), chunk(b'data', S.voice)))
    refused('同一段换一份母带', cut('P16', other, start=3, frames=840), '登记的母带不是这次给的这一份', piece.AWAY)
    put(ROOT / 'projects' / 'LEFT' / 'audio' / 'piece' / 'old_f1-5.wav', b'left over')
    refused('文件夹里有另一段留下的文件', cut('LEFT', S.tiny), '另一段留下的文件：old_f1-5.wav', piece.AWAY)
    put(ROOT / 'projects' / 'BROKEN' / 'audio' / 'piece' / 'piece.json', b'{"schema": "lmv-piece/1", "pieces": ')
    refused('piece.json 读不出来（不当它没有）', cut('BROKEN', S.tiny), '读不出来', '不敢当它没有')
    refused('check：piece.json 读不出来', ['check', '--project', 'BROKEN'], '读不出来')
    said = piece.verify(ROOT / 'projects' / 'BROKEN')
    ok('piece.json 读不出来：verify 不抛异常，给一句原因；facts 不给卡写字', '读不出来' in said and '读不出来' in stopped(lambda: piece.facts(ROOT / 'projects' / 'BROKEN')), said)
    half = json.loads((ROOT / 'projects' / 'P16' / 'audio' / 'piece' / 'piece.json').read_text('utf-8'))
    for name, pieces in (('少了母带这一项', {'vocals': half['pieces']['vocals']}), ('有一项不全', {'master': {'source': {'path': 'x'}}})):
        put(ROOT / 'projects' / 'BROKEN' / 'audio' / 'piece' / 'piece.json', json.dumps(half | {'pieces': pieces}).encode())
        said = piece.verify(ROOT / 'projects' / 'BROKEN'), stopped(lambda: piece.main(['check', '--project', 'BROKEN'])), stopped(lambda: piece.main([str(w) for w in cut('BROKEN', S.tiny)]))
        ok(f'piece.json {name}：verify、check、cut 都当它读不出来，不往下走', all('缺了该有的项' in text for text in said), said)
    said = stopped(lambda: piece._room(ROOT / 'projects' / 'REF' / '..' / 'REF'))
    ok('拒绝·片段文件夹的真实路径和写的不一样（这块盘做不出链接，用一条绕路的路径代替）', '被接到别的地方去了' in said, said)
    ok('输出和源文件是同一个文件：认得出来（这块盘做不出链接，只测了判断这一步）', piece._one(S.tiny, AWAY / 'TINY.WAV') and not piece._one(S.tiny, S.song))
    with mock.patch.object(piece, '_one', lambda a, b: True):
        refused('输出和源文件是同一个文件', cut('REF', S.tiny), '和源文件是同一个文件')


def part_refused_notes() -> None:
    def lrc(name: str, text: str | bytes, *needles: str, start: int = 0, frames: int = 10, file: str = 'bad.lrc') -> None:
        source = put(AWAY / 'lrc' / file, text if isinstance(text, bytes) else text.encode())
        refused(f'歌词·{name}', cut('REF', S.tiny, '--lrc', source, start=start, frames=frames), *needles)
    lrc('.json 的逐字时间', '[]', '只认 .lrc', file='words.json')
    lrc('写着 offset', '[offset:500]\n[00:00.10]가\n', '第 1 行', '[offset:500]')
    lrc('有一行没有时间', '[00:00.10]가\n作词：某某\n', '第 2 行', '不是用时间开头的', '作词：某某')
    lrc('时间写得不合规（秒只有一位）', '[00:5.20]가\n', '第 1 行', '不是用时间开头的')
    lrc('方括号时间夹在歌词中间', '[00:00.10]가[00:00.20]나\n', '第 1 行', '夹着一个方括号的时间')
    lrc('几个行时间又带逐字时间', '[00:00.10][00:00.30]<00:00.10>가<00:00.20>\n', '第 1 行', '开头有几个时间')
    lrc('逐字时间比这一段的开头还早', '[00:01.10]<00:00.20>早<00:01.20>\n', '第 1 行', '比这一段的开头还早', start=24, frames=5)
    lrc('不是 UTF-8', '[00:00.10]가\n'.encode('utf-16'), '不是 UTF-8')
    refused('歌词·文件不存在', cut('REF', S.tiny, '--lrc', AWAY / 'lrc' / 'none.lrc'), '找不到歌词')
    ok('歌词：[offset:0] 和 [offset:+0.0] 不拦', all(piece._lyrics(f'[offset:{zero}]\n[00:00.10]가\n'.encode(), 'x.lrc', piece.Stretch(0, 10))[0] == '[00:00.10]가\n'.encode()
                                              for zero in ('0', '+0.0', ' 0 ')))

    base = {'fps': 24, 'sample_rate': 48000, 'total_samples': SHORT, 'total_frames': 31, 'integrated_lufs': -14.0, 'true_peak_dbtp': -1.0, 'confirmed_by_owner': False,
            'sections': [], 'closures': [], 'tracks': {name: [] for name in piece.TRACKS}, 'master_sha256': sha(S.tiny)}
    beat = {'frame': 2, 'time_s': 0.0833, 'sample': 4000}

    def table(name: str, changes: dict | bytes, *needles: str) -> None:
        data = changes if isinstance(changes, bytes) else json.dumps({**base, **changes}, ensure_ascii=False).encode()
        refused(f'时间表·{name}', cut('REF', S.tiny, '--timetable', put(AWAY / 'table' / 'song.json', data)), *needles, 'LMV.cmd beats song')
    table('量的是另一份母带', {'master_sha256': '0' * 64}, '量的不是这份母带', '00000000')
    table('采样数和母带不一样', {'total_samples': SHORT + 1}, '量的不是这份母带')
    table('不是 24 帧', {'fps': 25}, '不是照 24 帧、48000 Hz 做的')
    table('缺一条轨道', {'tracks': {name: [] for name in piece.TRACKS if name != 'breaths'}}, '缺这几栏', 'tracks.breaths')
    table('记号里有认不出的数字', {'tracks': {**base['tracks'], 'beats': [{**beat, 'offset_ms': 12}]}}, 'tracks.beats 的第 1 条', 'offset_ms', '认不出')
    table('帧号不是整数', {'tracks': {**base['tracks'], 'beats': [{**beat, 'frame': 2.0}]}}, '没有帧号')
    table('一条轨道不是一列记号', {'tracks': {**base['tracks'], 'beats': {}}}, 'tracks.beats 不是一列记号')
    table('记号的秒数不是数（NaN）', {'tracks': {**base['tracks'], 'beats': [{**beat, 'time_s': float('nan')}]}}, 'tracks.beats 的第 1 条', 'time_s 不是秒数')
    table('记号的采样不是整数', {'tracks': {**base['tracks'], 'beats': [{**beat, 'sample': 4000.5}]}}, 'sample 不是整数')
    table('歌词行不是一行歌词的样子', {'cues': ['가']}, 'cues 的第 1 行', '不是一行歌词的样子')
    table('帧号倒着走', {'tracks': {**base['tracks'], 'beats': [beat, {**beat, 'frame': 1}]}}, '比前一条还小')
    table('歌词行没写起点', {'cues': [{'ko': '가'}]}, 'cues 的第 1 行', '没写从什么时候开始')
    table('歌词写在 lines 里（只会换算 cues）', {'lines': [{'start': 0.1, 'end': 0.3, 'ko': '가'}]}, '写在 lines 里', '只会换算 cues')
    table('段落没写起止帧', {'sections': [{'id': 'SEC-01', 'start_s': 0.0}]}, 'sections 的第 1 段', '没写起止帧')
    table('不是 JSON', b'not json', '读不出来')
    refused('时间表·文件不存在', cut('REF', S.tiny, '--timetable', AWAY / 'table' / 'none.json'), '找不到时间表')
    ok('这一组拒绝过后，REF 这部片子里什么都没有', not (ROOT / 'projects' / 'REF' / 'audio').exists())


def part_mutations() -> None:
    home = ROOT / 'projects' / 'P16'
    room = home / 'audio' / 'piece'
    made, voice, record = room / 'song_f3-843.wav', room / 'vox_f3-843.wav', room / 'piece.json'

    def both(name: str, *needles: str) -> None:
        said = piece.verify(home), stopped(lambda: piece.main(['check', '--project', 'P16']))
        ok(f'变异·{name}：verify 和 check 都说不对', all(needle in text for text in said for needle in needles), said)
        if VERBOSE:
            print(f'    ↳ {said[1]}', flush=True)
    with flipped(made, 44 + 123457):
        both('片段的声音改一个字节', '母带的片段变了')
        ok('变异·片段改了以后，facts 不给卡写“核对过”', '母带的片段变了' in stopped(lambda: piece.facts(home)))
    with flipped(made, 30):
        both('片段的文件头改一个字节', '母带的片段变了')
    with flipped(voice, 44 + 99):
        both('干声的片段改一个字节', '干声的片段变了')
    with flipped(S.song, 44 + (3 * PER + 777) * 4):
        both('源文件在这一段里面改一个字节', '母带的源文件变了')
    with flipped(S.song, 44 + 5):
        both('源文件在这一段外面改一个字节', '母带的源文件变了')
    with flipped(S.vox, 44 + (500 * PER) * 4 + 1):
        both('干声的源文件改一个字节', '干声的源文件变了')
    kept = record.read_bytes()
    try:
        record.write_text(json.dumps(json.loads(kept) | {'start_frame': 4}, ensure_ascii=False), 'utf-8')
        both('piece.json 的 start_frame 改 1', '互相对不上')
        shifted = {'start_frame': 4, 'end_frame': 844, 'start_sample': 8000, 'start_s': round(4 / 24, 6), 'end_s': round(844 / 24, 6)}
        record.write_text(json.dumps(json.loads(kept) | shifted, ensure_ascii=False), 'utf-8')
        both('piece.json 整段挪一帧（每个数都改得自洽）', '不是源文件第 4 到 844 帧')
        record.write_text(json.dumps(json.loads(kept) | {'frames': 839}, ensure_ascii=False), 'utf-8')
        both('piece.json 的 frames 改 1', '互相对不上')
    finally:
        record.write_bytes(kept)
    aside = HERE / 'aside.wav'
    made.rename(aside)
    both('片段文件不见了', '母带的片段不在了')
    run('cut', '--project', 'P16', '--master', S.song, '--vocals', S.vox, '--start-frame', 3, '--frames', 840)
    ok('片段不见了：再跑当初那条命令就切回来，和原来一个字节不差，piece.json 没动', made.read_bytes() == aside.read_bytes() and record.read_bytes() == kept)
    aside.unlink()
    elsewhere = HERE / 'elsewhere' / 'song.wav'
    elsewhere.parent.mkdir()
    S.song.rename(elsewhere)
    both('源文件不见了', '母带的源文件不在了')
    dates = aged(made, voice)
    run(*cut('P16', elsewhere, start=3, frames=840))
    now = json.loads(record.read_text('utf-8'))['pieces']
    ok('源文件挪了地方：用新位置再跑当初那条命令，登记跟着改，片段没有重写，干声那一项还在',
       now['master']['source']['path'] == str(elsewhere) and now['vocals'] == json.loads(kept)['pieces']['vocals'] and piece.verify(home) == ''
       and all(path.stat().st_mtime_ns == date for path, date in dates.items()), now)
    elsewhere.rename(S.song)
    run(*cut('P16', S.song, start=3, frames=840))
    ok('变异：都改回去以后又对得上', piece.verify(home) == '' and run('check', '--project', 'P16').startswith('还是那一段') and len(piece.facts(home)) == 2
       and json.loads(record.read_text('utf-8'))['pieces'] == json.loads(kept)['pieces'], piece.verify(home))
    with mock.patch.object(piece, '_record', mock.Mock(side_effect=RuntimeError('boom'))):
        said = piece.verify(home)
    ok('verify 碰上想不到的错也不抛异常，说成一句话', said == '片段核不了（RuntimeError：boom）', said)


def part_half_way() -> None:
    room = ROOT / 'projects' / 'RACE' / 'audio' / 'piece'
    real, seen = piece._sha, []

    def moving(path: Path) -> str:
        seen.append(path)
        return 'e' * 64 if path == S.tiny and seen.count(S.tiny) > 1 else real(path)
    with mock.patch.object(piece, '_sha', moving):
        said = stopped(lambda: piece.main([str(word) for word in cut('RACE', S.tiny)]))
    ok('切到一半源文件变了：拒绝，半成品删掉，不登记', '在切的时候变了' in said and '半成品已经删掉' in said and list(room.iterdir()) == [], (said, list(room.iterdir())))
    if VERBOSE:
        print(f'    ↳ {said}', flush=True)
    with mock.patch.object(piece, '_compare', lambda *a: False):
        said = stopped(lambda: piece.main([str(word) for word in cut('RACE', S.tiny)]))
    ok('写出来的和源文件比不上：拒绝，半成品删掉，不登记', '逐字节比不上' in said and '半成品已经删掉' in said and list(room.iterdir()) == [], (said, list(room.iterdir())))
    if VERBOSE:
        print(f'    ↳ {said}', flush=True)
    with mock.patch.object(piece.os, 'fsync', mock.Mock(side_effect=OSError(28, 'No space left on device'))):
        said = stopped(lambda: piece.main([str(word) for word in cut('RACE', S.tiny)]))
    ok('盘写不进去：说成一句人话，半成品删掉，不登记', '读写文件出了问题' in said and list(room.iterdir()) == [], (said, list(room.iterdir())))
    if VERBOSE:
        print(f'    ↳ {said}', flush=True)
    run(*cut('RACE', S.tiny))
    ok('上面三次都没留下东西挡路：正常再切一次就成了', sorted(p.name for p in room.iterdir()) == ['piece.json', 'tiny_f0-10.wav'])
    left = put(room / 'tiny_f0-10.wav.999.tmp', b'half a file from before a power cut')
    said = run(*cut('RACE', S.tiny)), run('check', '--project', 'RACE')
    ok('断电留下的临时文件：切和核都提醒一句，不删它，也不拦路', all('提醒' in text and left.name in text and piece.AWAY in text for text in said) and left.is_file()
       and said[1].startswith('还是那一段') and piece.verify(ROOT / 'projects' / 'RACE') == '', said)


CHECKS = (setup, part_pcm, part_facts, part_float, part_lyrics, part_table, part_wrapped, part_refused_stretch, part_refused_sound, part_refused_place,
          part_refused_notes, part_mutations, part_half_way)


def main() -> int:
    try:
        import side
        side.turn()  # one test program at a time on this computer
    except Exception as exc:
        print(f'没排上队（{type(exc).__name__}: {exc}），照样跑', flush=True)
    assert mine(HERE) and not HERE.exists(), f'不敢在这里建临时目录：{HERE}'
    HERE.mkdir(parents=True)
    try:
        with mock.patch.object(film, 'ROOT', ROOT):
            for check in CHECKS:
                try:
                    check()
                except Exception as exc:
                    ok(f'{check.__name__} 跑到一半出错了', False, f'{type(exc).__name__}: {exc}')
                    if VERBOSE:
                        traceback.print_exc(file=sys.stdout)
    finally:
        assert mine(HERE), f'不敢删：{HERE}'
        shutil.rmtree(HERE)
    ok('收尾：film.ROOT 还回去了，自己建的临时目录删掉了', film.ROOT != ROOT and not HERE.exists())
    bad = [name for name, good in DONE if not good]
    print(f'共 {len(DONE)} 条：过 {len(DONE) - len(bad)}，没过 {len(bad)}，没验证 {len(UNPROVEN)}', flush=True)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
