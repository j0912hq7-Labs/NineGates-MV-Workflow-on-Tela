"""A piece of a song, for a film that uses only part of it: cut out by copying bytes, then proven sample for sample.

Every tool after this one takes frame 0 of a film for sample 0 of its master, so a film on part of a song needs that part as a
file of its own. Nothing here decodes sound. Where samples lie plainly one after another, so many frames are so many bytes and
the same bytes are the same sound: the piece is copied out of the whole, read back from the disk and compared with it, and
`piece.json` says which stretch of which file it is, so that the proof can be given again on any later day.

    piece cut --project F --master M.wav [--vocals V.wav] [--lrc L.lrc] [--timetable song.json]
              (--start-frame N --frames M | --start-sample A --samples B)
    piece check --project F

`facts(project)` gives the card of step ① its lines; `verify(project)` tells any caller whether the piece still holds.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Iterator, Sequence

import film

FPS, RATE, PER_FRAME = 24, 48000, 2000  # the song is the only clock: 24 pictures a second, 2,000 samples to each
SCHEMA = 'lmv-piece/1'
PARTS = {'master': '母带', 'vocals': '干声'}
NOTES = {'lrc': '歌词', 'timetable': '时间表'}
AWAY = '拿走是删除，要用户点头'
USAGE = '''写成这样：
  LMV.cmd piece cut --project 片子 --master 母带.wav [--vocals 干声.wav] [--lrc 歌词.lrc] [--timetable 整首歌的song.json] --start-frame 起帧 --frames 帧数
  （起止也可以写成 --start-sample 起采样 --samples 采样数，两个数都要是 2000 的整数倍）
  LMV.cmd piece check --project 片子'''


def need(value: Any, message: str) -> None:
    """Stop the line with the reason and the way on, unless the thing holds."""
    if not value:
        raise film.Stop(message)


@dataclass(frozen=True)
class Stretch:
    """The frames a film takes from its song: `start` is the first, `end` the first one after the last."""
    start: int
    frames: int

    @property
    def end(self) -> int:
        return self.start + self.frames

    @property
    def begin(self) -> int:
        """Its first sample."""
        return self.start * PER_FRAME

    @property
    def count(self) -> int:
        """How many samples it holds."""
        return self.frames * PER_FRAME

    @property
    def tag(self) -> str:
        """How it is written into the names of its files."""
        return f'f{self.start}-{self.end}'


def _clock(frame: int) -> str:
    """A frame as the time a person reads off a player, to a tenth of a second."""
    tenths = (frame * 20 + FPS) // (FPS * 2)
    return f'{tenths / 10:.1f} 秒' if tenths < 600 else f'{tenths // 600} 分 {tenths % 600 / 10:04.1f} 秒'


def _span(stretch: Stretch) -> str:
    return f'第 {stretch.start} 到 {stretch.end} 帧（{_clock(stretch.start)}到 {_clock(stretch.end)}）'


# ---------------------------------------------------------------- reading a recording

_PLAIN = bytes.fromhex('000000001000800000aa00389b71')  # how the long form of a format ends when it wraps PCM or float


def _frame(form: bytes) -> int:
    """Bytes to a sample frame where samples lie plainly one after another, as PCM or float; 0 for every format that packs them.

    Only there are so many frames so many bytes, and the same bytes the same sound."""
    if len(form) not in (16, 18, 40):
        return 0
    kind, channels, frame, bits = (int.from_bytes(form[at:at + 2], 'little') for at in (0, 2, 12, 14))
    if kind == 0xFFFE:
        kind = int.from_bytes(form[24:26], 'little') if form[26:] == _PLAIN else 0
    return frame if kind in (1, 3) and frame == channels * ((bits + 7) // 8) else 0


def _sound(path: Path) -> tuple[bytes, int, int] | None:
    """(how the samples are written, where they begin, how many bytes of them) in a WAV file that is exactly what it says it is:
    one body as long as the file, one format, then one run of samples, every chunk inside it.

    None for anything else: a file two readers could take two ways proves nothing about what a film would be cut to."""
    size = path.stat().st_size
    with path.open('rb') as f:
        head = f.read(12)
        if len(head) != 12 or head[:4] != b'RIFF' or head[8:] != b'WAVE' or int.from_bytes(head[4:8], 'little') + 8 != size:
            return None
        form = data = None
        at = 12
        while at < size:
            tag = f.read(8)
            name, length = tag[:4], int.from_bytes(tag[4:], 'little')
            at += 8
            if at + length > size:  # also keeps a made-up length from being read into memory
                return None
            if name == b'fmt ':
                if form is not None or data is not None or length > 40:
                    return None
                form = f.read(length)
            elif name == b'data':
                if form is None or data is not None:
                    return None
                data = at, length
            elif name == b'LIST' and f.read(4) == b'wavl':  # samples kept a second way
                return None
            at += length + (length & 1)
            f.seek(at)
    return (form, *data) if data is not None else None


def _compare(piece: Path, whole: Path, begin: int, count: int) -> bool:
    """The piece holds `count` sample frames, written the way the whole writes them, and they are the ones the whole has from
    `begin` on, byte for byte. Both are read from the disk."""
    a, b = _sound(piece), _sound(whole)
    if not a or not b or a[0] != b[0]:
        return False
    frame = _frame(a[0])
    if not frame or a[2] != count * frame or (begin + count) * frame > b[2]:
        return False
    with piece.open('rb') as f, whole.open('rb') as g:
        f.seek(a[1])
        g.seek(b[1] + begin * frame)
        left = a[2]
        while left:
            step = min(left, 1 << 20)
            mine = f.read(step)
            if len(mine) != step or mine != g.read(step):
                return False
            left -= step
    return True


def _floats(form: bytes) -> bool:
    """Whether the samples are floating point. Only then must a file say in a `fact` chunk how many sample frames it holds."""
    kind = int.from_bytes(form[:2], 'little')
    return (int.from_bytes(form[24:26], 'little') if kind == 0xFFFE else kind) == 3


def _head(form: bytes, frame: int, count: int) -> bytes:
    """All of the new file that comes before its samples: the format as the source has it, byte for byte, and nothing the source
    merely carried along. Two channels make every length even, so no chunk needs a filling byte."""
    length = count * frame
    fact = b'fact' + (4).to_bytes(4, 'little') + count.to_bytes(4, 'little') if _floats(form) else b''
    body = b'WAVE' + b'fmt ' + len(form).to_bytes(4, 'little') + form + fact + b'data' + length.to_bytes(4, 'little')
    return b'RIFF' + (len(body) + length).to_bytes(4, 'little') + body


@dataclass(frozen=True)
class Whole:
    """A recording a piece is cut from, as far as copying needs to know it."""
    what: str     # 'master' or 'vocals'
    path: Path
    form: bytes   # its `fmt ` chunk; the piece carries the very same bytes
    at: int       # where its samples begin
    frame: int    # bytes to one sample frame
    samples: int  # sample frames it holds


def _whole(what: str, given: str, home: Path) -> Whole:
    """A recording that can be cut by copying: plain samples, 48 kHz, two channels, in a file that can be read in one way only.

    Anything else is sent to be converted first. Decoding it here would make a second sound that nobody has listened to."""
    name, path = PARTS[what], Path(given).resolve()
    need(path.is_file(), f'找不到{name}：{path}')
    turn = f'先转一份再切：LMV.cmd beats work-master "{path}" --out "{home / "audio" / (path.stem + "_48k.wav")}" --copy-if-48k，后面都用转出来的那份'
    got = _sound(path)
    need(got, f'{name} {path.name} 不是一份规矩的 WAV：也许根本不是 WAV，也许被截断过，也许里面有两段声音，读法不止一种。{turn}')
    form, at, length = got
    frame = _frame(form)
    need(frame, f'{name} {path.name} 里的声音不是一个采样挨着一个采样存的（格式号 {int.from_bytes(form[:2], "little"):#06x}：压缩过，或者格式头写得不合常规），没法照原样切。{turn}')
    rate, channels = int.from_bytes(form[4:8], 'little'), int.from_bytes(form[2:4], 'little')
    need((rate, channels) == (RATE, 2), f'{name} {path.name} 是 {rate} Hz、{channels} 声道，要 {RATE} Hz、2 声道。{turn}')
    need(length % frame == 0, f'{name} {path.name} 的最后一个采样不完整。{turn}')
    return Whole(what, path, form, at, frame, length // frame)


def _covers(whole: Whole, stretch: Stretch) -> None:
    """The stretch must lie inside the recording. What is left after its last whole frame is no frame: a film cannot end on it."""
    full, rest = divmod(whole.samples, PER_FRAME)
    if stretch.end > full:
        tail = f'，最后还剩不满一帧的 {rest} 个采样，不算' if rest else ''
        most = f'从第 {stretch.start} 帧起最多能切 {full - stretch.start} 帧' if stretch.start < full else f'第 {stretch.start} 帧已经在它外面了'
        raise film.Stop(f'{PARTS[whole.what]} {whole.path.name} 只有 {full} 个整帧（{_clock(full)}）{tail}。这一段要到第 {stretch.end} 帧，盖不住：{most}')


# ---------------------------------------------------------------- where things go

def _home(given: str) -> Path:
    """The film's folder. A piece is written only into a film, and a film is a folder directly in `projects`: the real one, whatever a link says."""
    yard, asked = (film.ROOT / 'projects').resolve(), Path(given)
    path = (asked if asked.is_absolute() else film.ROOT / asked if len(asked.parts) > 1 else yard / asked).resolve()
    need(path.parent == yard, f'片子的文件夹要直接放在 {yard} 里面，{path} 不是。--project 写 projects 里的文件夹名')
    need(path.is_dir(), f'没有 {path.name} 这部片子的文件夹（{path}）。名字写对了吗？')
    return path


def _room(home: Path) -> Path:
    """Where the pieces of a film go. Asked before anything is made: a folder linked to somewhere else would take the files out of the film."""
    room = home / 'audio' / 'piece'
    need(room.resolve() == room, f'{room} 被接到别的地方去了（{room.resolve()}）。片段只写进片子自己的文件夹，先把那个链接去掉')
    return room


def _kept(path: Path) -> str:
    """How a path is written into a record: from the root when it lies inside, so that the tree can move as a whole."""
    return path.relative_to(film.ROOT).as_posix() if path.is_relative_to(film.ROOT) else str(path)


def _shown(path: Path) -> str:
    """How a path is shown to the user: as he would type it standing in the root."""
    return str(path.relative_to(film.ROOT)) if path.is_relative_to(film.ROOT) else str(path)


def _one(a: Path, b: Path) -> bool:
    """Whether two names lead to one file, by whatever road."""
    return os.path.normcase(a.resolve()) == os.path.normcase(b.resolve()) or a.exists() and os.path.samefile(a, b)


# ---------------------------------------------------------------- writing

def _sha(path: Path) -> str:
    """Fingerprint of a file as it is on the disk this moment. `film.sha` may answer from memory; a cut and a check may not."""
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def _blocks(whole: Whole, stretch: Stretch) -> Iterator[bytes]:
    """The bytes of the stretch, a mebibyte at a time, straight from the source."""
    left = stretch.count * whole.frame
    with whole.path.open('rb') as f:
        f.seek(whole.at + stretch.begin * whole.frame)
        while left:
            block = f.read(min(left, 1 << 20))
            need(block, f'{whole.path.name} 读到一半就没有了，是不是别的程序正在写它？等它写完再来')
            left -= len(block)
            yield block


@dataclass(frozen=True)
class Job:
    """One piece, known in full before a byte of it is written: where it goes, how it begins, what `piece.json` will say of it."""
    whole: Whole
    target: Path
    head: bytes
    entry: dict


@dataclass(frozen=True)
class Note:
    """Lyrics or a time table of the piece: small enough to be worked out whole before it is written."""
    target: Path
    data: bytes
    entry: dict


def _job(whole: Whole, stretch: Stretch, room: Path) -> Job:
    """The piece of one recording, worked out by reading only: its name, its first bytes, the fingerprint the finished file must have."""
    target = room / f'{whole.path.stem}_{stretch.tag}.wav'
    need(not _one(target, whole.path), f'{target} 和源文件是同一个文件（多半是个链接）。片段不能写在源文件上，先把这个链接去掉')
    head, before = _head(whole.form, whole.frame, stretch.count), _sha(whole.path)
    want = hashlib.sha256(head)
    for block in _blocks(whole, stretch):
        want.update(block)
    source = {'path': _kept(whole.path), 'sha256': before, 'bytes': whole.path.stat().st_size, 'samples': whole.samples}
    made = {'path': _kept(target), 'sha256': want.hexdigest(), 'bytes': len(head) + stretch.count * whole.frame}
    return Job(whole, target, head, {'source': source, 'piece': made, 'verified': 'sample-exact'})


def _note(source: Path, raw: bytes, target: Path, data: bytes, counts: dict[str, int]) -> Note:
    whence = {'path': _kept(source), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}
    return Note(target, data, {'source': whence, 'piece': {'path': _kept(target), 'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}, **counts})


def _free(target: Path, want: str) -> None:
    """A name is free, or holds the very file that would be written. Anything else stays as it is: nothing here writes over a file."""
    need(not target.exists() or target.is_file() and _sha(target) == want,
         f'{target} 已经有了，里面和这次要切出来的不一样，没有覆盖它。要换，先把它拿走（{AWAY}）')


def _name(half: Path, target: Path, over: bool = False) -> None:
    """Give a finished file its name. Unless told to, this never takes the place of a file that is already there."""
    move = os.replace if over else os.rename
    for _ in range(40):
        try:
            return move(half, target)
        except PermissionError:  # a scanner is still reading what was just written
            time.sleep(0.05)
    move(half, target)


def _put(target: Path, data: bytes, over: bool = False) -> None:
    """A small file, the whole of it or nothing: under another name first, forced onto the disk, then its own name."""
    half = target.with_name(f'{target.name}.{os.getpid()}.tmp')
    try:
        with half.open('wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _name(half, target, over)
    finally:
        half.unlink(missing_ok=True)


def _proven(made: Path, job: Job, stretch: Stretch, half: bool) -> None:
    """Read both files again from the disk and compare them. What was in memory while copying proves nothing about what a film will be cut to."""
    whole, gone = job.whole, '，半成品已经删掉' if half else ''
    same = _sha(made) == job.entry['piece']['sha256'] and _compare(made, whole.path, stretch.begin, stretch.count)
    need(same, f'{PARTS[whole.what]}的片段和 {whole.path.name} 的这一段逐字节比不上{gone}，什么都没登记。再跑一遍；还是这样，先查盘和源文件')
    was, now = job.entry['source']['sha256'], _sha(whole.path)
    need(now == was, f'{whole.path.name} 在切的时候变了（切之前指纹 {was[:8]}，切完 {now[:8]}）{gone}，什么都没登记。等别的程序放开它，再跑一遍')


def _write(job: Job, stretch: Stretch) -> bool:
    """Put one piece on the disk; True when it was written now, False when the very same file was already there.

    Under another name first, forced onto the disk, proven there, and only then given its name: a name a film reads never holds half a file."""
    if job.target.exists():
        _proven(job.target, job, stretch, half=False)
        return False
    half = job.target.with_name(f'{job.target.name}.{os.getpid()}.tmp')
    try:
        with half.open('wb') as f:
            f.write(job.head)
            for block in _blocks(job.whole, stretch):
                f.write(block)
            f.flush()
            os.fsync(f.fileno())
        _proven(half, job, stretch, half=True)
        _name(half, job.target)
    finally:
        half.unlink(missing_ok=True)
    return True


def _lay(note: Note) -> bool:
    if note.target.exists():
        return False
    _put(note.target, note.data)
    return True


def _litter(room: Path) -> list[str]:
    """Half-made files that a power cut left behind: named, never removed. Taking a file away is the user's to allow."""
    names = sorted(p.name for p in room.glob('*.tmp'))
    return [f'提醒：{room} 里有没写完就断掉留下的临时文件：{"、".join(names)}。没有工具会读它们；要清掉，{AWAY}'] if names else []


# ---------------------------------------------------------------- lyrics

_META = re.compile(r'^\s*\[([A-Za-z_][A-Za-z0-9_-]*):(.*)\]\s*$')  # these three are how beats reads an LRC (align.py): a file is cut the way it will be read
_LINE = re.compile(r'\[(\d{1,3}):(\d{2}(?:\.\d{1,4})?)\]')
_WORD = re.compile(r'<(\d{1,3}):(\d{2}(?:\.\d{1,4})?)>')
COUNTS = ('kept', 'dropped', 'past_end', 'from_before', 'early')


def _at(tag: re.Match) -> Fraction:
    """The moment a tag names, exactly: no float comes between the file and the cut."""
    return int(tag[1]) * 60 + Fraction(tag[2])


def _frame_of(tag: re.Match) -> int:
    """The frame beats gives this moment, by its own arithmetic: floats, four decimals, the nearest frame."""
    return int(round(round(int(tag[1]) * 60.0 + float(tag[2]), 4) * FPS))


def _stamp(tag: re.Match, begin: Fraction) -> str:
    """The same tag, counted from the first frame of the piece.

    It keeps its decimals when that is exact and takes thousandths when it is not: frames fall on thirds of a second. A moment
    less than half a frame before the piece belongs to its first frame and is written as zero; a tag cannot say less."""
    moved = max(_at(tag) - begin, Fraction(0))
    had = len(tag[2]) - 3 if '.' in tag[2] else 0
    places = had if (moved * 10 ** had).denominator == 1 else max(had, 3)
    whole, part = divmod(int(moved * 10 ** places + Fraction(1, 2)), 10 ** places)
    clock = f'{whole // 60:0{len(tag[1])}d}:{whole % 60:02d}' + (f'.{part:0{places}d}' if places else '')
    return tag[0][0] + clock + tag[0][-1]


def _lyric(line: str, where: str, stretch: Stretch) -> tuple[str, tuple[int, ...]]:
    """What is left of one line, and how its times count: kept, dropped, sung on past the end, sung in from before, set to the very start.

    Read as beats reads it. A line beats would read otherwise than it looks is refused: a guess would put her mouth on other words."""
    core = line.splitlines()[0]
    bare, nothing = core.strip(), ('', (0, 0, 0, 0, 0))
    if not bare:
        return nothing
    if meta := _META.match(bare):
        need(meta[1].lower() != 'offset' or not meta[2].strip().lstrip('+-').strip('0.'),
             f'{where}写着 [offset:{meta[2].strip()}]。播放器会照它把整份歌词挪一下，这条线上的工具不理它，两种读法不一样，不知道该信哪个。'
             '把这一行去掉（真要挪，先把每一行的时间改好），再来')
        return nothing
    begin, end = Fraction(stretch.start, FPS), Fraction(stretch.end, FPS)
    at = len(core) - len(core.lstrip())
    lead, heads = core[:at], []
    while tag := _LINE.match(core, at):
        heads.append(tag)
        at = tag.end()
    rest = core[at:]
    need(heads, f'{where}不是用时间开头的（要 [分:秒.百分秒] 这样）：{bare[:30]}。补上时间，或者把这一行删掉，再来')
    need(not _LINE.search(rest), f'{where}的歌词中间夹着一个方括号的时间，这条线上的工具会把它前面的字丢掉。把这一行拆成两行再来')
    words = list(_WORD.finditer(rest))
    need(len(heads) == 1 or not words, f'{where}开头有几个时间，后面又带着逐字时间：逐字时间只能属于其中一遍。把每一遍单独写成一行再来')
    inside = [tag for tag in heads if stretch.start <= _frame_of(tag) < stretch.end]
    if not inside:
        return '', (0, len(heads), 0, int(_frame_of(heads[0]) < stretch.start and any(_at(word) > begin for word in words)), 0)
    need(all(_frame_of(word) >= stretch.start for word in words), f'{where}是在这一段里开头的，可里面有逐字时间比这一段的开头还早。先把这一行的时间改对再来')
    left = lead + ''.join(_stamp(tag, begin) for tag in inside) + _WORD.sub(lambda word: _stamp(word, begin), rest) + line[len(core):]
    return left, (len(inside), len(heads) - len(inside), int(any(_at(word) > end for word in words)), 0, sum(_at(tag) < begin for tag in inside))


def _lyrics(raw: bytes, name: str, stretch: Stretch) -> tuple[bytes, dict[str, int]]:
    """The lines that begin inside the stretch, timed from its first frame, not a character of their words changed.

    Only timed lines go over. Title and length would no longer be true of the piece, and beats reads neither."""
    need(not name.lower().endswith('.json'), f'--lrc 只认 .lrc 文件，{name} 是 .json 的逐字时间，这里不会换算。可以先不带 --lrc 切；要带歌词，先把它另存成 .lrc')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise film.Stop(f'{name} 不是 UTF-8 编码，读不出字。另存一份 UTF-8 的再来（原件不要动）') from None
    lines, sums = [], [0] * len(COUNTS)
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        left, counted = _lyric(line, f'{name} 第 {number} 行', stretch)
        lines.append(left)
        sums = [a + b for a, b in zip(sums, counted)]
    bom = b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b''
    return bom + ''.join(lines).encode('utf-8'), dict(zip(COUNTS, sums))


# ---------------------------------------------------------------- time table

TRACKS = ('beats', 'bars', 'phrases', 'drum_events', 'words', 'breaths', 'action_peaks')  # the seven lists beats asks of a time table
UNMEASURED = ('integrated_lufs', 'lra_lu', 'true_peak_dbtp')
MOVES = {**dict.fromkeys(('frame', 'start_frame', 'end_frame', 'frame_window'), 'frame'), 'sample': 'sample',
         **dict.fromkeys(('time_s', 'start_s', 'end_s', 'start', 'end', 'onset', 'onset_s', 'tail', 'tail_s', 'window_s'), 'second')}
STAY = ('id', 'index', 'line_index', 'word_index', 'beat_index', 'bar_index', 'phrase_index', 'strength', 'low_energy', 'onset_strength', 'loudness', 'gap_s',
        'tolerance_ms', 'tolerance_frames', 'whole_line', 'whole_start_frame', 'whole_end_frame')  # numbers that count or weigh, and say nothing of when
REDO = '不带 --timetable 也能切：切好以后用 LMV.cmd beats song 给片段重做一份'
EDGE = 'cut_at_edge'  # written into an entry whose times reached out of the piece and were cut there


def _seconds(value: Any) -> bool:
    """Whether a value can be a time in a song: a number, and not one of the three that JSON lets through and no clock can show."""
    return type(value) in (int, float) and abs(value) < 1e9


def _shift(value: Any, kind: str, stretch: Stretch) -> Any:
    """A frame, a sample or a second of the whole song as the piece counts it; None when the value is no such thing."""
    if isinstance(value, list):
        moved = [_shift(one, kind, stretch) for one in value]
        return None if None in moved else moved
    if kind == 'second':
        return round(value - stretch.start / FPS, 4) + 0.0 if _seconds(value) else None
    return value - (stretch.begin if kind == 'sample' else stretch.start) if type(value) is int else None


def _fit(value: Any, kind: str, stretch: Stretch) -> Any:
    """A place held inside the piece the way beats holds a word inside a song: frames and samples at both ends, seconds at zero only.

    So a table made here has the shape of one beats would measure: no reader meets a frame outside the film or a time before it.
    A last word may still end, in seconds, after its song; beats lets it, and so does this."""
    if isinstance(value, list):
        return [_fit(one, kind, stretch) for one in value]
    if kind == 'second':
        return max(value, 0.0) + 0.0
    return min(max(value, 0), stretch.count if kind == 'sample' else stretch.frames)


def _wordy(value: Any) -> bool:
    """Whether nothing in a value counts anything: words, yes or no, nothing, and lists and tables of those."""
    if isinstance(value, (list, dict)):
        return all(_wordy(one) for one in (value.values() if isinstance(value, dict) else value))
    return value is None or isinstance(value, (str, bool))


def _moved(entry: dict, stretch: Stretch, where: str) -> dict:
    """One entry of a time table, counted from the first frame of the piece. Where it reaches out of the piece it is cut at the edge, and says so.

    A number whose meaning is not known stops the conversion: moved wrongly or kept wrongly, it would put a cut on the wrong frame."""
    out, cut = {}, False
    for key, value in entry.items():
        if kind := MOVES.get(key):
            moved = _shift(value, kind, stretch)
            need(moved is not None, f'{where}的 {key} 不是{"秒数" if kind == "second" else "整数"}。{REDO}')
            out[key] = _fit(moved, kind, stretch)
            cut = cut or out[key] != moved
        elif key == 'words' and isinstance(value, list) and all(isinstance(word, dict) for word in value):
            out[key] = [_moved(word, stretch, where) for word in value]
        else:
            need(key in STAY or _wordy(value), f'{where}有一栏 {key} 是数字，认不出它算不算时间，不敢挪也不敢照抄。{REDO}')
            out[key] = value
    return out | {EDGE: True} if cut else out


def _inside(name: str, events: Any, stretch: Stretch, ordered: bool = False) -> list[dict]:
    """The entries of one list that fall on a frame of the stretch."""
    need(isinstance(events, list), f'时间表的 {name} 不是一列记号。{REDO}')
    out, last = [], None
    for number, event in enumerate(events, 1):
        where = f'时间表 {name} 的第 {number} 条'
        need(isinstance(event, dict) and type(event.get('frame')) is int, f'{where}没有帧号（frame）。{REDO}')
        need(not ordered or last is None or event['frame'] >= last, f'{where}的帧号比前一条还小，这份时间表自己就过不了检查。{REDO}')
        last = event['frame']
        if stretch.start <= event['frame'] < stretch.end:
            out.append(_moved(event, stretch, where))
    return out


def _sections(sections: list, stretch: Stretch) -> list[dict]:
    """The sections that touch the stretch, each cut down to it; where it lay in the whole song stays written beside it."""
    out = []
    for number, section in enumerate(sections, 1):
        where = f'时间表 sections 的第 {number} 段'
        need(isinstance(section, dict) and all(type(section.get(key)) is int for key in ('start_frame', 'end_frame')), f'{where}没写起止帧。{REDO}')
        a, b = max(section['start_frame'], stretch.start), min(section['end_frame'], stretch.end)
        if a < b:
            ends = {key: frame / FPS for key, frame in (('start_s', a), ('end_s', b)) if key in section}
            part = _moved({**section, 'start_frame': a, 'end_frame': b, **ends}, stretch, where)
            out.append(part | {'whole_start_frame': section['start_frame'], 'whole_end_frame': section['end_frame']})
    return out


def _lines(cues: list, stretch: Stretch) -> list[dict]:
    """The lyric lines of a time table that begin inside the stretch. A line belongs to the frame nearest its first moment, as everywhere on this line."""
    out = []
    for number, cue in enumerate(cues, 1):
        where = f'时间表 cues 的第 {number} 行'
        need(isinstance(cue, dict), f'{where}不是一行歌词的样子。{REDO}')
        first = next((cue[key] for key in ('start', 'start_s') if key in cue), None)
        frame = cue.get('start_frame') if first is None else int(round(first * FPS)) if _seconds(first) else None
        need(type(frame) is int, f'{where}没写从什么时候开始（start）。{REDO}')
        if stretch.start <= frame < stretch.end:
            out.append(_moved(cue, stretch, where) | {'whole_line': number})
    return out


def _measured(raw: bytes, name: str, master: Job) -> dict:
    """A time table this conversion can read, measured on the very recording the piece is cut from. One measured on another
    recording would put every cut of the film where that other one has its beats."""
    try:
        doc = json.loads(raw.decode('utf-8-sig'))
    except ValueError:
        doc = None
    need(isinstance(doc, dict), f'时间表 {name} 读不出来。{REDO}')
    need((doc.get('fps'), doc.get('sample_rate')) == (FPS, RATE),
         f'时间表 {name} 不是照 {FPS} 帧、{RATE} Hz 做的（写的是 {doc.get("fps")} 帧、{doc.get("sample_rate")} Hz）。{REDO}')
    whole, was, work = master.whole, master.entry['source']['sha256'], doc.get('working_master')
    marks = [mark for mark in (doc.get('master_sha256'), work.get('sha256') if isinstance(work, dict) else None) if isinstance(mark, str)]
    need(doc.get('total_samples') == whole.samples and was in marks,
         f'时间表 {name} 量的不是这份母带：它写的是 {doc.get("total_samples")} 个采样、指纹 {"、".join(mark[:8] for mark in marks) or "没写"}，'
         f'{whole.path.name} 是 {whole.samples} 个采样、指纹 {was[:8]}。拿量这份母带的那一份来；{REDO}')
    tracks, cues = doc.get('tracks'), doc.get('cues')
    lacking = [key for key in ('sections', 'closures') if not isinstance(doc.get(key), list)] + ([] if cues is None or isinstance(cues, list) else ['cues']) + (
        [f'tracks.{track}' for track in TRACKS if track not in tracks and (track, 'drums_in_out' in tracks) != ('drum_events', True)]
        if isinstance(tracks, dict) else ['tracks'])
    need(not lacking, f'时间表 {name} 缺这几栏，或者写得不对：{"、".join(lacking)}。{REDO}')
    other = [key for key in ('lines', 'languages') if key in doc]
    need(not other, f'时间表 {name} 的歌词写在 {"、".join(other)} 里，这里只会换算 cues 这一种写法，换算出来的那份会没有歌词。{REDO}')
    return doc


def _table(raw: bytes, name: str, stretch: Stretch, master: Job) -> tuple[bytes, dict[str, int]]:
    """The whole song's time table, counted anew from the first frame of the piece.

    Places move; counts and strengths stay, and so do the numbers of beats, bars and lines: they still say which of the song's it is.
    What was measured on the whole song and is not true of a part of it, the loudness, is left empty and named, and the user's yes
    to the old table does not pass to this one. It is never written over `plan\\song.json`."""
    doc = _measured(raw, name, master)
    tracks, cues, was = doc['tracks'], doc.get('cues'), master.entry['source']['sha256']
    lines = _lines(cues or [], stretch)
    made = {key: doc[key] for key in ('schema_version',) if key in doc} | {
        'master_path': str(master.target), 'master_sha256': master.entry['piece']['sha256'], 'master_bytes': master.entry['piece']['bytes'],
        'sample_rate': RATE, 'channels': 2, 'total_samples': stretch.count, 'duration_s': round(stretch.count / RATE, 6), 'fps': FPS,
        'samples_per_frame': PER_FRAME, 'total_frames': stretch.frames, **dict.fromkeys(UNMEASURED), 'needs_work_master': False,
        'confirmed_by_owner': False, 'owner_quote': None, 'sections': _sections(doc['sections'], stretch),
        'closures': _inside('closures', doc['closures'], stretch)}
    if 'bilabial_closures' in doc:
        made['bilabial_closures'] = _inside('bilabial_closures', doc['bilabial_closures'], stretch)
    made['tracks'] = {track: _inside(f'tracks.{track}', events, stretch, ordered=track != 'words') for track, events in tracks.items()}
    if cues is not None:
        made['cues'] = lines
    events = [event for group in (*made['tracks'].values(), made['closures']) for event in group]
    counts = {'kept': len(lines), 'dropped': len(cues or []) - len(lines), 'sections': len(made['sections']), 'events': len(events),
              EDGE: sum(bool(entry.get(EDGE)) for entry in (*events, *lines))}
    made['cut_from'] = {'timetable_sha256': hashlib.sha256(raw).hexdigest(), 'master_sha256': was, 'start_frame': stretch.start, 'frames': stretch.frames,
                        'end_frame': stretch.end, 'start_sample': stretch.begin, 'samples': stretch.count, 'not_measured': list(UNMEASURED),
                        'left_out': sorted(set(doc) - set(made) - {'cut_from'}), EDGE: counts[EDGE]}
    return (json.dumps(made, ensure_ascii=False, indent=2) + '\n').encode('utf-8'), counts


def _notes(a: argparse.Namespace, stretch: Stretch, room: Path, master: Job) -> dict[str, Note]:
    """The lyrics and the time table of the piece, when asked for: worked out in full here, written later."""
    notes = {}
    for key in NOTES:
        if given := getattr(a, key):
            source = Path(given).resolve()
            need(source.is_file(), f'找不到{NOTES[key]}：{source}')
            raw = source.read_bytes()
            if key == 'lrc':
                notes[key] = _note(source, raw, room / f'{source.stem}_{stretch.tag}.lrc', *_lyrics(raw, source.name, stretch))
            else:
                notes[key] = _note(source, raw, room / f'song_{stretch.tag}.json', *_table(raw, source.name, stretch, master))
    return notes


# ---------------------------------------------------------------- the record

def _numbers(stretch: Stretch) -> dict:
    """Every number of a record. Each follows from the first frame and the count, so a record changed in one place no longer agrees with itself."""
    return {'schema': SCHEMA, 'fps': FPS, 'sample_rate': RATE, 'samples_per_frame': PER_FRAME, 'start_frame': stretch.start, 'frames': stretch.frames,
            'end_frame': stretch.end, 'start_sample': stretch.begin, 'samples': stretch.count, 'start_s': round(stretch.start / FPS, 6),
            'end_s': round(stretch.end / FPS, 6)}


def _entire(entry: Any) -> bool:
    """Whether an entry of a record names both of its files and their fingerprints. Asked once at the door; all that follows relies on it."""
    return isinstance(entry, dict) and all(
        isinstance(entry.get(side), dict) and all(isinstance(entry[side].get(key), str) for key in ('path', 'sha256')) for side in ('source', 'piece'))


def _record(room: Path) -> dict | None:
    """What a film has registered; None when nothing. A record that cannot be read is not taken for none: a second stretch would slip in beside the first."""
    path = room / 'piece.json'
    if not path.is_file():
        return None
    try:
        record = json.loads(path.read_text('utf-8-sig'))
    except ValueError:
        record = None
    fine = (isinstance(record, dict) and record.get('schema') == SCHEMA and isinstance(record.get('pieces'), dict) and 'master' in record['pieces']
            and isinstance(record.get('timing', {}), dict) and all(map(_entire, (*record['pieces'].values(), *record.get('timing', {}).values()))))
    need(fine, f'{path} 读不出来，或者缺了该有的项，不敢当它没有。先看看它是被改坏了，还是写到一半断了电；确实没用了，把 {room} 拿走重切（{AWAY}）')
    return record


def _stated(record: dict, room: Path) -> Stretch:
    """The stretch a record names, once every number in it agrees with every other."""
    start, frames = record.get('start_frame'), record.get('frames')
    fine = type(start) is int and type(frames) is int and start >= 0 and frames >= 1
    off = [key for key, value in _numbers(Stretch(start, frames)).items() if record.get(key) != value] if fine else ['start_frame', 'frames']
    need(not off, f'{room / "piece.json"} 里的数互相对不上（{"、".join(off)}），多半被人改过。把 {room} 拿走重切（{AWAY}）')
    return Stretch(start, frames)


_TAG = re.compile(r'_f(\d+)-(\d+)\.[^.]+$')  # how a stretch stands in the name of every file made for it


def _alone(room: Path, old: dict | None, stretch: Stretch) -> None:
    """A film has one stretch. Neither a record of another one nor files left over from another one may lie where this one goes."""
    if old is not None:
        had = _stated(old, room)
        need(had == stretch, f'{room.parents[1].name} 已经登记了一段：{_span(had)}。一部片子只登记一段，这次要的是{_span(stretch)}。'
                             f'要换段，先把 {room} 里旧的拿走（{AWAY}），再切')
    others = sorted(p.name for p in room.glob('*') if (tag := _TAG.search(p.name)) and (int(tag[1]), int(tag[2])) != (stretch.start, stretch.end))
    need(not others, f'{room} 里还有另一段留下的文件：{"、".join(others)}。一部片子只放一段；先把它们拿走（{AWAY}），再切')


def _mark(entry: dict) -> tuple[str, str]:
    """What makes a registered file the one it is: the fingerprint of what it was made from, and its own name."""
    return entry['source']['sha256'], Path(entry['piece']['path']).name


def _joined(old: dict | None, new: dict, room: Path) -> dict:
    """What the record says after this run. What a film has registered is added to, never swapped and never dropped: a run that names less keeps the rest."""
    if old is None:
        return new
    out = {key: value for key, value in new.items() if key not in ('pieces', 'timing', 'made_utc')}
    for group in ('pieces', 'timing'):
        had, now = old.get(group) or {}, new.get(group) or {}
        for key in had.keys() & now.keys():
            was, mine = _mark(had[key]), _mark(now[key])
            told = '，'.join(f'{who} {mark[1]}、源文件指纹 {mark[0][:8]}' for who, mark in (('登记的是', was), ('这次是', mine)))
            need(was == mine, f'{room.parents[1].name} 登记的{(PARTS | NOTES).get(key, key)}不是这次给的这一份（{told}）。'
                              f'登记过的不换也不丢；要换，先把 {room} 里旧的拿走（{AWAY}），再切')
        if had or now:
            out[group] = {**had, **now}
    return {**out, 'made_utc': new['made_utc']}


# ---------------------------------------------------------------- cut

def _number(name: str, text: str) -> int:
    try:
        return int(text)
    except ValueError:
        raise film.Stop(f'{name} 要写整数，写的是 {text}') from None


def _stretch(a: argparse.Namespace) -> Stretch:
    """The frames asked for. A film cannot begin or end inside a picture, so a stretch given in samples must fall on frames."""
    frames, samples = (a.start_frame, a.frames), (a.start_sample, a.samples)
    need(None not in frames and samples == (None, None) or None not in samples and frames == (None, None),
         '写清切哪一段：--start-frame 起帧 --frames 帧数，或者 --start-sample 起采样 --samples 采样数。两种写法只用一种，两个数都要有')
    if frames == (None, None):
        given = {name: _number(name, text) for name, text in zip(('--start-sample', '--samples'), samples)}
        off = [f'{name} {n} 不是 {PER_FRAME} 的整数倍（挨着的整帧是 {n // PER_FRAME * PER_FRAME} 和 {n // PER_FRAME * PER_FRAME + PER_FRAME}）'
               for name, n in given.items() if n % PER_FRAME]
        need(not off, f'起点和长度都要落在整帧上，一帧是 {PER_FRAME} 个采样。{"；".join(off)}')
        start, count = (n // PER_FRAME for n in given.values())
    else:
        start, count = _number('--start-frame', a.start_frame), _number('--frames', a.frames)
    need(count >= 1, f'这一段是空的：至少要 1 帧，写的是 {count} 帧')
    need(start >= 0, f'起点不能在歌开始之前：写的是第 {start} 帧')
    return Stretch(start, count)


def _cut(a: argparse.Namespace) -> int:
    """Everything is settled and every refusal given before the first byte is written; then the pieces, and the record last of all."""
    need(a.project, '没写是哪部片子，加上 --project 名字（projects 里的文件夹名）')
    need(a.master, '没写从哪份母带切，加上 --master 母带.wav')
    home = _home(a.project)
    room, stretch = _room(home), _stretch(a)
    old = _record(room)
    _alone(room, old, stretch)
    wholes = [_whole(what, given, home) for what in PARTS if (given := getattr(a, what))]
    for whole in wholes:
        _covers(whole, stretch)
    need(len({whole.path.stem.lower() for whole in wholes}) == len(wholes),
         f'母带和干声的文件名都叫 {wholes[0].path.stem}，切出来的两个片段会撞名。原件不要动：给其中一份另存一个不同名字的副本，用副本来切')
    jobs = {whole.what: _job(whole, stretch, room) for whole in wholes}
    notes = _notes(a, stretch, room, jobs['master'])
    record = {**_numbers(stretch), 'pieces': {key: job.entry for key, job in jobs.items()}, **({'timing': {key: note.entry for key, note in notes.items()}} if notes else {}),
              'made_utc': film.now()}
    record = _joined(old, record, room)
    for made in (*jobs.values(), *notes.values()):
        _free(made.target, made.entry['piece']['sha256'])
    room.mkdir(parents=True, exist_ok=True)
    new = {key: _write(job, stretch) for key, job in jobs.items()} | {key: _lay(note) for key, note in notes.items()}
    if old is None or {**old, 'made_utc': None} != {**record, 'made_utc': None}:
        _put(room / 'piece.json', (json.dumps(record, ensure_ascii=False, indent=1) + '\n').encode('utf-8'), over=True)
    _tell(home, room, stretch, record, new)
    return 0


def _counted(key: str, entry: dict) -> str:
    """What a converted file kept and what it left behind, for the user to read once."""
    if key == 'lrc':
        more = [f'{entry[count]} 行{text}' for count, text in (('from_before', '是从这一段前面唱进来的'), ('past_end', '唱到这一段后面去了'),
                                                              ('early', '比开头早不到半帧、时间记成了 0')) if entry.get(count)]
        return f'；留 {entry.get("kept")} 行，丢 {entry.get("dropped")} 行' + (f'（{"，".join(more)}）' if more else '')
    if key == 'timetable':
        edge = f'，其中 {entry[EDGE]} 条的时间伸到这一段外面、截在了边上' if entry.get(EDGE) else ''
        return (f'；歌词留 {entry.get("kept")} 行、丢 {entry.get("dropped")} 行，段落 {entry.get("sections")} 个，节拍一类的记号 {entry.get("events")} 个{edge}；'
                '响度是整首歌的，没有带过来；没有写进 plan\\song.json')
    return ''


def _tell(home: Path, room: Path, stretch: Stretch, record: dict, new: dict[str, bool]) -> None:
    """Say what there is now, and the two commands that come next."""
    made = {**record['pieces'], **record.get('timing', {})}
    at = {key: _shown(room / Path(entry['piece']['path']).name) for key, entry in made.items()}
    print(f'切好了：{_span(stretch)}，共 {stretch.frames} 帧、{stretch.frames / FPS:.1f} 秒，{len(made)} 个文件')
    for key, entry in made.items():
        state = '这次切的' if new.get(key) else '早就在了，没有重写'
        print(f'  {(PARTS | NOTES).get(key, key)}：{at[key]}（指纹 {entry["piece"]["sha256"][:8]}，{state}{_counted(key, entry)}）')
    print('逐采样核对：一样')
    print(f'登记在：{_shown(room / "piece.json")}')
    print('接下来：')
    print(f'  LMV.cmd beats song "{at["master"]}" --out projects\\{home.name}\\plan\\song.json' + (f' --lrc "{at["lrc"]}"' if 'lrc' in at else ''))
    if 'vocals' in at:
        print(f'  LMV.cmd beats files --project {home.name} --vocals "{at["vocals"]}" --master "{at["master"]}"' + (f' --timing "{at["lrc"]}"' if 'lrc' in at else ''))
    else:
        print(f'  LMV.cmd beats files --project {home.name} --vocals "<片段干声>" --master "{at["master"]}"（干声还没切：带上 --vocals 再跑一遍这条 piece cut）')
    for line in _litter(room):
        print(line)


# ---------------------------------------------------------------- check

_SAME: set[tuple] = set()  # (piece fingerprint, whole fingerprint, first sample, samples) found the same once in this run


def _same(piece: Path, whole: Path, stretch: Stretch, prints: tuple[str, str], quick: bool) -> bool:
    """The comparison itself. Asked on every step of a film, it need not read again two files whose fingerprints it has already compared."""
    key = (*prints, stretch.begin, stretch.count)
    if not (quick and key in _SAME):
        if not _compare(piece, whole, stretch.begin, stretch.count):
            return False
        _SAME.add(key)
    return True


def _wrong(room: Path, record: dict, quick: bool) -> str:
    """Why the registered pieces are no longer that stretch of those files; '' when they still are.

    `quick` lets `film.sha` and this run's memory answer for files nobody has touched; a check asked for by name reads everything again."""
    stretch, sha = _stated(record, room), film.sha if quick else _sha
    for key, entry in record['pieces'].items():
        name = PARTS.get(key, key)
        whole, piece = film.ROOT / entry['source']['path'], room / Path(entry['piece']['path']).name
        was, want = entry['source']['sha256'], entry['piece']['sha256']
        if not whole.is_file():
            return f'{name}的源文件不在了：{whole}。放回原处再核；挪了地方，就用新位置再跑一遍当初那条 piece cut，登记会跟着改'
        if (now := sha(whole)) != was:
            return (f'{name}的源文件变了：{whole}（登记时指纹 {was[:8]}，现在 {now[:8]}）。'
                    f'片段是照登记时那一份切的：找回那一份，或者把 {room} 拿走、照现在这份重切（{AWAY}）')
        if not piece.is_file():
            return f'{name}的片段不在了：{piece}。再跑一遍当初那条 piece cut，就切回来了'
        if (mine := sha(piece)) != want:
            return f'{name}的片段变了：{piece}（登记时指纹 {want[:8]}，现在 {mine[:8]}）。把它拿走，再跑一遍当初那条 piece cut（{AWAY}）'
        if not _same(piece, whole, stretch, (mine, now), quick):
            return f'{name}的片段不是源文件{_span(stretch)}那一段：{piece}。把 {room} 拿走重切（{AWAY}）'
    return ''


def _aged(room: Path, record: dict) -> list[str]:
    """Lyrics and a time table are not sound and cannot be proven sample for sample; a check only says when one is no longer the file it was."""
    out = []
    for key, entry in record.get('timing', {}).items():
        name = NOTES.get(key, key)
        source, made = film.ROOT / entry['source']['path'], room / Path(entry['piece']['path']).name
        if not source.is_file() or _sha(source) != entry['source']['sha256']:
            out.append(f'提醒：{name}的源文件变了或者不在了（{source}），片段里的{name}还是照原来那份换算的')
        if not made.is_file() or _sha(made) != entry['piece']['sha256']:
            out.append(f'提醒：片段里的{name}被改过或者不在了（{made}）')
    return out


def _check(a: argparse.Namespace) -> int:
    need(a.project, '没写是哪部片子，加上 --project 名字（projects 里的文件夹名）')
    home = _home(a.project)
    room = home / 'audio' / 'piece'
    record = _record(room)
    need(record is not None, f'{home.name} 没有登记过片段（没有 {room / "piece.json"}）。用整首歌的片子不用核；要用一段，跑 LMV.cmd piece cut')
    why = _wrong(room, record, quick=False)
    need(not why, why)
    names = [PARTS.get(key, key) for key in record['pieces']]
    print(f'还是那一段：{_span(_stated(record, room))}，{"、".join(names)}{"都" * (len(names) > 1)}和源文件逐采样比过，一样')
    for line in (*_aged(room, record), *_litter(room)):
        print(line)
    return 0


def verify(project: Path) -> str:
    """'' when the film has no piece, or its piece is still the stretch it was cut as; else one sentence that says what is not.

    Never raises: it is asked on every step, and a step must get an answer, not a traceback."""
    room = Path(project) / 'audio' / 'piece'
    try:
        record = _record(room)
        return _wrong(room, record, quick=True) if record is not None else ''
    except film.Stop as stop:
        return str(stop)
    except Exception as exc:
        return f'片段核不了（{type(exc).__name__}：{exc}）'


def facts(project: Path) -> list[str]:
    """The lines for the card of step ①: which stretch of which recording this film is cut to. None for a film on a whole song.

    A piece that no longer holds stops the card: the user would say yes to a sentence that is not true."""
    room = Path(project) / 'audio' / 'piece'
    record = _record(room)
    if record is None:
        return []
    need(not (why := verify(project)), why)
    stretch, pieces = _stated(record, room), record['pieces']
    names = {key: Path(entry['source']['path']).name for key, entry in pieces.items()}
    lines = [f'这部片子用的是《{names["master"]}》的{_span(stretch)}，共 {stretch.frames} 帧、{stretch.frames / FPS:.1f} 秒；逐采样核对过']
    return lines + ([f'干声《{names["vocals"]}》切的是同一段，也逐采样核对过'] if 'vocals' in names else [])


# ---------------------------------------------------------------- command line

class _Args(argparse.ArgumentParser):
    """A command written wrongly is answered like every other stop of the line: in the user's words, with the way to write it."""

    def error(self, message: str) -> None:
        raise film.Stop(f'命令没写对（{message}）。{USAGE}')


def _args(argv: Sequence[str]) -> argparse.Namespace:
    need(argv[0] in ('cut', 'check'), f'piece 只有 cut 和 check 两条命令，没有 {argv[0]}。{USAGE}')
    parser = _Args(prog='piece', add_help=False, allow_abbrev=False)
    sub = parser.add_subparsers(dest='cmd', required=True)
    cut = sub.add_parser('cut', add_help=False, allow_abbrev=False)
    for name in ('project', 'master', 'vocals', 'lrc', 'timetable', 'start-frame', 'frames', 'start-sample', 'samples'):
        cut.add_argument(f'--{name}')
    sub.add_parser('check', add_help=False, allow_abbrev=False).add_argument('--project')
    a, rest = parser.parse_known_args(list(argv))
    need(not rest, f'命令里有不认识的写法：{" ".join(rest)}。{USAGE}')
    return a


def main(argv: Sequence[str]) -> int:
    """`LMV.cmd piece …` ends here: 0 when done, and a `film.Stop` that says why not and what to do when not."""
    if not argv or argv[0] in ('-h', '--help'):
        print(USAGE)
        return 0
    a = _args(argv)
    try:
        return _cut(a) if a.cmd == 'cut' else _check(a)
    except OSError as exc:
        raise film.Stop(f'读写文件出了问题：{exc}。看看是不是别的程序开着它、盘是不是满了，再跑一遍同样的命令；已经切好的不会重切') from exc
