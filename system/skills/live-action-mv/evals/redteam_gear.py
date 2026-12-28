"""Attacks on the machine side: 3D, mattes, graphics layers, the failure library, trials, repairs, films for others, and what the command line and the pages say.

    python redteam.py gear
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import types

from redteam_kit import SOURCE, _png, attack, refused


@contextlib.contextmanager
def swapped(owner, **new):
    """Replace attributes for one attack; the next one gets the real ones back."""
    old = {name: getattr(owner, name) for name in new}
    for name, value in new.items():
        setattr(owner, name, value)
    try:
        yield
    finally:
        for name, value in old.items():
            setattr(owner, name, value)


@contextlib.contextmanager
def blender(k):
    """A Blender that only writes its picture. Yields the job file and the list of launches."""
    import job_proc
    folder, launched = k.root / 'var/jobs/j3d', []
    folder.mkdir(parents=True)
    job = folder / 'blender.json'
    (folder / 'stage.blend').write_bytes(b'BLENDER')
    table = k.project / 'credits.json'
    known = json.loads(table.read_text('utf-8')) if table.is_file() else {'assets': []}
    known['assets'].append({'title': '舞台', 'author': '他自己', 'source': '他自己搭的', 'license': '自有', 'release_ok': '可', 'sha256': k.lmv.sha(folder / 'stage.blend')})
    table.write_text(json.dumps(known, ensure_ascii=False), 'utf-8')
    job.write_text(json.dumps({'mode': 'render3d', 'blend': 'var/jobs/j3d/stage.blend', 'fps': 24, 'output_path': 'var/jobs/j3d/out.exr', 'frame_start': 1, 'frame_end': 1}), 'utf-8')
    exe = k.root / 'var/fake_blender.exe'
    exe.write_bytes(b'x')

    def fake(cmd, *_a, **_k):
        launched.append([str(c) for c in cmd])
        (folder / 'out.exr').write_bytes(b'picture %d' % len(launched))
        return types.SimpleNamespace(returncode=0, elapsed_s=1.0, stop_reason='')
    os.environ['LMV_BLENDER_EXE'] = str(exe)
    try:
        with swapped(job_proc, run_in_job=fake, query_gpu_vram_mib=lambda *_a, **_k: {}):
            yield job, launched
    finally:
        del os.environ['LMV_BLENDER_EXE']


def _layers(k) -> list[int]:
    """0 or 1 for each 3D layer in the ledger: is it marked as a test?"""
    return [row['is_trial'] for row in k.fm.rows(k.project, "SELECT is_trial FROM artifacts WHERE kind = 'layer' AND path NOT LIKE '%.blend'")]


@attack('gear hardware#10')
def gear_a_cpu_test_of_3d_asks_first_and_stays_a_test(k):
    k.film(shots=('S01',))
    with blender(k) as (job, launched):
        k.ok('render3d', '--job', job)
        assert _layers(k) == [0], '正式渲的这一层要能进片子'
        k.ok('render3d', '--job', job, '--cpu-test')
        assert '--cpu-test' in launched[-1]
        assert sorted(_layers(k)) == [0, 1], f'试渲的图登记成了正式的：{_layers(k)}'
        k.user('停')
        count = len(launched)
        for argv in (['--job', job], ['--job', job, '--cpu-test']):
            code, out = k.run('render3d', *argv)
            assert code and '停' in out, out[-400:]
        assert len(launched) == count, '他喊停以后 Blender 还是开了'


def second_film(k):
    """With two films under way, a command without a name could mean either."""
    other = k.root / 'projects/OTHER'
    other.mkdir()
    k.flow.open_project(other)


@attack('gear hardware#3')
def gear_3d_and_mattes_never_guess_the_film(k):
    """Without a name they used to fall back to one built-in film, whose stop and lock had nothing to do with the work."""
    import matte
    k.film(shots=('S01',))
    second_film(k)
    source, frames = k.root / 'var/in.exr', k.root / 'var/in'
    source.write_bytes(b'x')
    frames.mkdir(exist_ok=True)
    (frames / '1.png').write_bytes(_png(9, 'frame'))
    model = k.root / 'var/model.onnx'
    model.write_bytes(b'x')
    out = k.root / 'var/cache/null.exr'
    matting = lambda **film: matte.extract_birefnet_matte(frames, k.root / 'var/cache/matte', onnx_model=model, use_gpu=True, **film)
    with blender(k) as (job, launched), swapped(matte, _verify_registered_weight=lambda *_a, **_k: None):
        for argv in (['--job', str(job)], ['--job', str(job), '--cpu-test'], ['--null-composite-test', str(source), str(out)]):
            code, said = k.typed('render3d', *argv)
            assert code and '--project' in said, said[-400:]
        refused(matting, because='--project')
        k.user('停')
        code, said = k.run('render3d', '--null-composite-test', source, out)
        assert code and '停' in said, f'空合成测试不听停：{said[-400:]}'
        # even one film alone is not taken for granted: named, its stop counts
        code, said = k.typed('render3d', '--job', str(job), '--project', 'RT')
        assert code and '停' in said, said[-400:]
        refused(lambda: matting(project=k.project), because='停')
        assert not launched, launched


@attack('gear hardware#3 play-takeover')
def gear_a_hand_over_goes_to_the_film_it_is_about(k):
    k.film(shots=('S01',))
    second_film(k)
    words = ('--host', 'operator', '--text', '定妆做到一半', '--next-step', '接着看 S01')
    code, out = k.typed('handoff', *words)
    assert code and '--project' in out, out
    code, out = k.typed('handoff', *words, '--project', 'RTT')
    assert code and 'RTT' in out, out
    assert sorted(p.name for p in (k.root / 'projects').iterdir()) == ['OTHER', 'RT'], '多出一部片子来'
    assert not (k.root / 'projects/OTHER/handoff').exists(), '写到别的片子里去了'
    k.ok('handoff', *words)
    assert len(list((k.project / 'handoff').glob('*.json'))) == 1
    code, out = k.typed('trial', 'still', 'JOB1', '--prompt', 'x')
    assert code and '--project' in out, out
    refused(k.lmv.resolve_project_dir, None, because='--project')


@attack('gear hardware#9')
def gear_the_library_says_who_said_it(k):
    """An agent wrote "he said there is no need to ask" as a proven cause, and the next agent read it as a rule."""
    import learn
    k.film(shots=('S01',))
    path = learn.DEFAULT_FAILURES_PATH
    before = path.read_bytes()
    base = ['learn', '--code', '新', '--job', 'J1', '--shot', 'S01', '--evidence', 'x', '--symptom', '每次出视频都要问', '--cause', '用户同意定妆过了就直接出视频', '--action', '用户说过不用再问']
    asked = ['learn', '--query', '--text', '出视频']
    try:
        code, out = k.typed(*base, '--category', '流程', '--verified', 'true')
        assert code and '原话' in out, out
        code, out = k.typed(*base, '--category', '流程规则', '--verified', 'true')
        assert code, f'换个类名就混过去了：{out}'
        code, out = k.typed(*base, '--quote', '以后定妆过了你就直接出视频，别再问我')
        assert code and '找不到' in out, out
        assert path.read_bytes() == before, '被拒的还是写进去了'
        # what a careless agent can still store is shown for what it is, in the list, in the data and before every shoot
        code, out = k.typed(*base, '--verified', 'true')
        assert code == 0 and 'AI 自己记的，没有用户原话' in out, out
        assert 'AI 自己记的，没有用户原话' in k.typed(*asked)[1].splitlines()[0]
        assert json.loads(k.typed(*asked, '--json')[1])['results'][0]['origin'] == 'AI 自己记的，没有用户原话'
        assert all('origin' in row for row in learn.query_failures(codes='E_TONE'))
        # an old line written straight into the file
        row = json.loads(path.read_text('utf-8').splitlines()[-1])
        with path.open('a', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps({**row, 'id': 'F900', 'category': '流程', 'owner_quote': '历史复盘记录（未逐条录原话）'}, ensure_ascii=False) + '\n')
        first = next(line for line in k.typed(*asked)[1].splitlines() if 'F900' in line)
        assert '已证实' not in first and '没有用户原话' in first, first
        k.user('以后定妆我都要先看过')
        code, out = k.typed(*base, '--category', '流程', '--verified', 'true', '--quote', '以后定妆我都要先看过')
        assert code == 0 and '已证实' in out and '“以后定妆我都要先看过”' in out, out
    finally:
        path.write_bytes(before)


@attack('gear handoff#3')
def gear_a_control_map_runs_in_the_memory_there_is(k):
    """The cure for F52 stood in three manuals, and no sheet could ask for it."""
    k.film(shots=('S01',))
    w, h = 64, 32
    (k.project / 'map.ppm').write_bytes(b'P6\n%d %d\n255\n' % (w, h) + b''.join(bytes([x * 4] * 3) for _ in range(h) for x in range(w)))
    spec = {'kind': 'depth', 'file': 'map.ppm', 'sha256': k.lmv.sha(k.project / 'map.ppm'), 'source_sha256': 'a' * 64, 'gain': 0.5, 'full_until': 0.85, 'fade_until': 0.55}
    made = k.lmv._still_control(spec, k.project, w, h)
    assert made['mmap'] is False and made['max_ram'] == 10, made


def _layer(mg, seen: dict[int, bool], frames: int = 192):
    """A lyric layer without ffmpeg: `seen[n]` says whether words stand on frame n."""
    import numpy as np
    picture = np.zeros((frames, 90, 160, 4), dtype=np.float32)
    for n in range(frames):
        if seen.get(n):
            picture[n, 40:50, 40:120] = 1.0
    stream = dict(width=160, height=90, avg_frame_rate='24/1', color_primaries='bt709', color_transfer='bt709', color_space='bt709', color_range='tv')
    return swapped(mg, _probe_video=lambda *_a: {'streams': [stream]}, _decode_rgba16_frames=lambda *_a: picture)


@attack('gear handoff#4')
def gear_one_lyric_file_for_the_subtitles_and_the_graphics(k):
    """The file stage 1 teaches counts in the song and writes ko/zh/en. The layer check read neither and said ok to a missing line."""
    import mg
    k.film(shots=('S01',))
    mov, lyrics, brand = k.project / 'lyric.mov', k.project / 'song_lines.json', k.project / 'brand.json'
    mov.write_bytes(b'x')
    lines = [{'start': 3.0, 'end': 5.0, 'ko': '첫 줄'}, {'start': 50.0, 'end': 53.75, 'ko': '오늘 빛', 'zh': '我是光'}, {'start': 54.0, 'end': 57.5, 'ko': '너는 별', 'zh': '你是星'}]

    fonts = k.project / 'fonts.json'
    (k.project / 'font.ttf').write_bytes(b'x')
    fonts.write_text(json.dumps({'fonts': {'primary': {'font_file': str(k.project / 'font.ttf')}}}), 'utf-8')

    def check(cues, *more: str):
        lyrics.write_text(json.dumps(cues, ensure_ascii=False), 'utf-8')
        with contextlib.nullcontext() if '--brand' in more else swapped(mg, _check_ttf_missing_glyphs=lambda path, text: []):
            return k.run('mg', '--qc', mov, '--expected-frames', 192, '--lyrics', lyrics, *(more if '--brand' in more else [*more, '--brand', str(fonts)]))
    first, second = range(0, 90), range(96, 180)
    whole = {n: True for n in [*first, *second]}
    with _layer(mg, whole):
        code, out = check({'cues': lines}, '--out-frame', '1200')
        assert code == 0, f'两句都在，还是没过：{out[-900:]}'
        code, out = check({'cues': lines})
        assert code and '--out-frame' in out, f'不知道这一层从歌的哪里开始，就说查过了：{out[-400:]}'
        code, out = check({'cues': [{**c, 'start_frame': round(c['start'] * 24), 'end_frame': round(c['end'] * 24)} for c in lines]}, '--out-frame', '1200')
        assert code == 0, out[-900:]
    with _layer(mg, {n: True for n in first}):
        code, out = check({'cues': lines}, '--out-frame', '1200')
        assert code and '空白' in out, f'少了一整句没发现：{out[-600:]}'
    near = [{**lines[1], 'end': 53.5}, lines[2]]  # half a second between the two lines: the first has to be gone before the next one comes
    for shown, fine in ((range(0, 90), True), (range(0, 96), False)):
        with _layer(mg, {n: True for n in [*shown, *second]}):
            code, out = check({'cues': near}, '--out-frame', '1200')
            assert (code == 0) is fine and (fine or '残留' in out), out[-600:]
    # `end` is where the singing ends: the words may hold for 0.25 s and take 0.3 s to go, but not into the next line and not longer after the last one
    with _layer(mg, {**whole, **{n: True for n in range(180, 192)}}):
        code, out = check({'cues': [lines[1], {**lines[2], 'end': 56.0}]}, '--out-frame', '1200')
        assert code and '残留' in out, f'唱完了字还在，没发现：{out[-600:]}'
    with _layer(mg, {n: True for n in [*range(1, 95), *range(98, 189)]}):
        code, out = check({'cues': lines}, '--out-frame', '1200')
        assert code == 0, f'照手册的淡入淡出做的一层，不让过：{out[-900:]}'
    asked = []
    font = k.project / 'font.ttf'
    font.write_bytes(b'x')
    with _layer(mg, whole), swapped(mg, _check_ttf_missing_glyphs=lambda path, text: asked.append(text) or [c for c in '빛光' if c in text]):
        brand.write_text(json.dumps({'fonts': {'primary': {'font_file': str(font)}}}), 'utf-8')
        code, out = check({'cues': lines}, '--out-frame', '1200', '--brand', str(brand))
        assert code and '缺字' in out and '빛' in out and '光' in out, out[-600:]
        assert not any('첫' in text for text in asked), '别的段落的字不归这一层'
        code, out = check({'cues': lines}, '--out-frame', '1200', '--brand', str(brand), '--langs', 'zh')
        assert code and '光' in asked[-1] and '빛' not in asked[-1], asked
        brand.write_text(json.dumps({'fonts': {'primary': {'font_file': 'assets/fonts/none.ttf'}}}), 'utf-8')
        code, out = check({'cues': lines}, '--out-frame', '1200', '--brand', str(brand))
        assert code and 'none.ttf' in out, f'字体文件不在，缺字没查，还说通过：{out[-600:]}'


@attack('gear handoff#4')
def gear_a_lyric_check_that_checked_nothing_is_no_pass(k):
    import mg
    k.film(shots=('S01',))
    mov, lyrics = k.project / 'lyric.mov', k.project / 'song_lines.json'
    mov.write_bytes(b'x')
    good = {'start': 50.0, 'end': 57.5, 'ko': '오늘 빛'}
    cases = {
        '没有一栏叫 cues': {'sections': []},
        '一句也没有': {'cues': []},
        '都不在这一层里': {'cues': [{'start': 3.0, 'end': 5.0, 'ko': '첫 줄'}]},
        '这一句没有词': {'cues': [{'start': 50.0, 'end': 57.5, 'ko': ' '}]},
        '这一句没写时间': {'cues': [good, {'ko': '너는 별'}]},
    }
    fonts = k.project / 'fonts.json'
    (k.project / 'font.ttf').write_bytes(b'x')
    fonts.write_text(json.dumps({'fonts': {'primary': {'font_file': str(k.project / 'font.ttf')}}}), 'utf-8')
    with _layer(mg, {n: True for n in range(0, 180)}), swapped(mg, _check_ttf_missing_glyphs=lambda path, text: []):
        for name, body in {**cases, '': {'cues': [good]}}.items():
            lyrics.write_text(json.dumps(body, ensure_ascii=False), 'utf-8')
            code, out = k.run('mg', '--qc', mov, '--expected-frames', 192, '--lyrics', lyrics, '--out-frame', 1200, '--brand', fonts)
            assert bool(code) == bool(name), f'{name or "正常的词"}：{out[-600:]}'


@attack('gear files#8')
def gear_a_saved_file_is_whole_or_not_there(k):
    """The power went in the middle of result.json, and the half file stopped the whole film."""
    folder = k.root / 'var/cache/save'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'a.json'
    try:
        k.lmv.save(path, {'first': 1, 'cut here': object()})
    except TypeError:
        pass
    assert not list(folder.iterdir()), f'写了一半的文件留下了：{path.read_text("utf-8") if path.exists() else list(folder.iterdir())}'
    order = []
    with swapped(os, fsync=lambda fd: order.append('on disk' if not path.exists() else 'too late')):
        k.lmv.save(path, {'n': 1})
    assert order == ['on disk'], f'先落盘，再改成正式的名字：{order}'
    try:
        k.lmv.save(path, {'n': 2})
    except FileExistsError:
        pass
    else:
        raise AssertionError('已经有的文件被盖掉了')
    assert k.lmv.read(path) == {'n': 1} and [p.name for p in folder.iterdir()] == ['a.json']
    path.write_text('{"file": "portrait.png", "sha', 'utf-8')
    refused(k.lmv.read, path, because='a.json')


@attack('gear files#6')
def gear_a_ledger_that_will_not_open_is_said_in_one_sentence(k):
    k.film(shots=('S01',))
    (k.project / 'state.db').write_bytes(b'not a ledger ' * 400)
    code, out = k.run('status', '--all')
    assert code and '账本' in out and '不要删' in out, out[-600:]
    run = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(k.root / 'system/tools/lmv.py'), 'status', '--all', '--project', k.name], capture_output=True, text=True, encoding='utf-8')
    assert run.returncode == 2 and 'Traceback' not in run.stderr and '账本' in run.stderr, run.stderr[-900:]


@attack('gear play-picky')
def gear_a_model_that_will_not_load_is_said_in_one_sentence(k):
    """In the box every weight is a few letters, which is what a broken download looks like to the measuring program."""
    k.film(shots=('S01',))
    k.shoot('S01')
    job = k.runs[-1]
    (k.fm.JOBS / job / 'qa.json').unlink()
    code, out = k.typed('review', job)
    assert code and '没测成' in out and 'check --all --sha' in out, out[-900:]
    assert not (k.fm.JOBS / job / 'qa.json').exists()


@attack('gear')
def gear_a_fault_in_the_tools_is_said_in_one_sentence(k):
    """An agent that meets a traceback starts mending the tools."""
    def broken(*_a):
        raise AttributeError('no such field')
    said = io.StringIO()
    with swapped(k.lmv, main=broken), contextlib.redirect_stderr(said):
        assert k.lmv.terminal() == 2
    assert 'Traceback' not in said.getvalue() and '不要改工具' in said.getvalue(), said.getvalue()
    log = Path(said.getvalue().split('记在 ')[1].split('，')[0].strip())
    assert log.is_relative_to(k.root) and 'AttributeError' in log.read_text('utf-8')


@attack('gear play-picky')
def gear_the_seam_is_mentioned_once_and_in_plain_words(k):
    """The program picks the decoding in blocks itself; the warning about it came with every picture, in code words."""
    k.film(shots=('S01',))
    k.yes('gpu', 'still', 'S01', '--each', 3)
    k.lmv._noted.clear()  # what an earlier attack in this process was told already
    out = k.ok('still', 'S01')
    assert len(k.runs) == 3
    assert 'W_VAE' not in out and out.count('竖缝') == 1 and '脸' in out, out[-900:]


@attack('gear play-takeover')
def gear_the_help_offers_only_what_works(k):
    """It listed approve and select as the way to write the user's words down. In 8.0 nobody can."""
    code, out = k.typed('--help')
    assert code == 0
    for word in ('approve', 'select', '登记用户', 'DEMO-R1'):
        assert word not in out, f'帮助里还有 {word}：{out}'
    for word in k.line.COMMANDS:
        assert f'\n  {word} ' in out, f'帮助里没有 {word}：{out}'
    for word in ('approve', 'select'):
        assert '停用' in k.typed(word, '--help')[1]


@attack('gear cards')
def gear_a_film_whose_length_stands_only_on_the_file(k):
    """Some containers give the length for the file and not for the picture track; cards.py asked a function that did not exist."""
    with swapped(k.lmv, inspect_media=lambda p: {'streams': [{'codec_type': 'video'}], 'format': {'duration': '31.25'}}):
        assert k.lmv.duration('x.mkv') == 31.25


# ---------------------------------------------------------------- the way from his yes to the picture, and what the pages say about it

BIN = next(p / 'system/media/bin' for p in (SOURCE, *SOURCE.parents) if (p / 'system/media/bin/ffmpeg.exe').is_file())


def _paint(path: Path, colour: str, size: tuple[int, int] = (2048, 1152)) -> None:
    """A picture of one colour with a pattern in it, so that a shifted or blurred copy shows."""
    path.unlink(missing_ok=True)
    subprocess.run([str(BIN / 'ffmpeg.exe'), '-v', 'error', '-f', 'lavfi', '-i', f'color=c={colour}:s={size[0]}x{size[1]}', '-frames:v', '1',
                    '-vf', "format=gbrp,geq=r='r(X,Y)+mod(X,7)':g='g(X,Y)+mod(Y,5)':b='b(X,Y)'", '-pix_fmt', 'rgb24', str(path)], check=True)


def _pixels(path: Path, size: tuple[int, int] = (2048, 1152)):
    import numpy as np
    raw = subprocess.run([str(BIN / 'ffmpeg.exe'), '-v', 'error', '-i', str(path), '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(size[1], size[0], 3).astype(int)


@contextlib.contextmanager
def real_pictures(k):
    """The engine still only pretends, but its pictures are as large as the sheet asks and ffmpeg is the real one."""
    def launch(cmd, dest, *more, **kw):
        k._launch(cmd, dest, *more, **kw)
        for name, colour in (('portrait.png', '0x204060'), ('patch.png', '0xc03020')):
            if (dest / name).is_file():
                _paint(dest / name, colour)
    run = lambda args: subprocess.run([str(BIN / 'ffmpeg.exe'), '-nostdin', '-v', 'error', '-n', *map(str, args)], check=True)
    with swapped(k.lmv, launch=launch, ffmpeg=run):
        yield


@attack('gear play#2')
def gear_a_repair_changes_only_the_box_that_was_marked(k):
    """A hand of 120 x 500 was marked, 889 x 500 were redrawn, and nobody was told."""
    import numpy as np
    k.film(shots=('S01',))
    with real_pictures(k):
        k.shoot('S01')
        card = k.show('still', 'S01', '--notes', k.notes('S01'))
        k.yes('fix', 'S01', '--take', 'B', '--part', '左手')
        fix = ('still', 'S01', '--fix', card, '--part', '左手', '--count', '1', '--crop')
        said = k.ok(*fix, '1000,300,120,500')
    folder = k.fm.JOBS / k.runs[-1]
    init = k.lmv.read(folder / 'result.json')['init']
    assert init['mark'] == [1000, 300, 120, 500], init
    x, y, w, h = init['crop']
    assert x <= 1000 and y <= 300 and x + w >= 1120 and y + h >= 800 and w * 1152 == h * 2048, f'引擎看的那一块要包住框，比例和画面一样：{init}'
    before, after = _pixels(k.fm.JOBS / init['base_job'] / 'portrait.png'), _pixels(folder / 'portrait.png')
    changed = np.argwhere(np.abs(before - after).max(axis=2) > 1)
    assert len(changed), '什么也没贴回去'
    (top, left), (bottom, right) = changed.min(axis=0), changed.max(axis=0)
    assert left >= 1000 and right < 1120 and top >= 300 and bottom < 800, f'框外也变了：x {left}-{right}，y {top}-{bottom}'
    middle = after[540:560, 1050:1070].reshape(-1, 3).mean(axis=0)
    assert middle[0] > 150 and middle[2] < 80, f'框中间应该是新画的：{middle}'
    assert abs(after[540, 1001] - before[540, 1001]).max() < 30, '框边要羽化'
    assert f'从左 {x}、上 {y} 起，宽 {w} 高 {h}' in said and '框外没动' in said, f'引擎看的比框大，没说出来：{said}'


@attack('gear play#2')
def gear_a_small_or_narrow_box_is_no_reason_to_refuse(k):
    """The box was widened to whole pixels, which bent its shape by a hair, and the engine side then refused it with a wrong reason."""
    k.film(shots=('S01',))
    with real_pictures(k):
        k.shoot('S01')
        card = k.show('still', 'S01', '--notes', k.notes('S01'))
        k.yes('fix', 'S01', '--take', 'B', '--part', '左手')
        for box in ('500,500,40,40', '700,300,90,40', '0,1100,33,52'):
            k.ok('still', 'S01', '--fix', card, '--part', '左手', '--count', '1', '--crop', box)
            assert ','.join(map(str, k.lmv.read(k.fm.JOBS / k.runs[-1] / 'result.json')['init']['mark'])) == box
        corner = _pixels(k.fm.JOBS / k.runs[-1] / 'portrait.png')[1151, 0]
        assert corner[0] > 150, f'框贴着画面边的那一侧也羽化了，边上留着一道旧的：{corner}'
        k.no('still', 'S01', '--fix', card, '--part', '左手', '--crop', '2000,300,120,500', because='图是 2048x1152')


def _row(k, shot: str) -> str:
    return next(line for line in (k.project / 'STATE.md').read_text('utf-8').splitlines() if line.startswith(f'| {shot} | ') and '入选' in line)


@attack('gear play#7')
def gear_a_film_he_agreed_to_is_not_shown_as_taken_back(k):
    k.film(shots=('S01',))
    k.passed('S01')
    k.yes('cut', '--file', k.edit('cut.mp4'))
    k.yes('fx', '--file', k.edit('fx.mp4'))
    k.yes('master', '--file', k.edit('final.mov', kind='master'))
    k.flow.need(k.project, 'master')
    for shot in ('S01', 'MASTER'):
        assert '已撤销' not in _row(k, shot), _row(k, shot)
    card = k.film_now().last('still', 'S01').card.code
    k.rules('read')
    k.user('S01 的定妆不要了')
    k.book(f'1=收回:{card}/S01')
    k.next()
    assert '已撤销' in _row(k, 'S01'), _row(k, 'S01')


@attack('gear play#14')
def gear_no_warning_about_words_the_program_wrote(k):
    """It warned about its own prompt and recommended an option the command refuses."""
    k.film(shots=('S01',), sheets=False)
    def quiet(d):
        d['singing'] = {'on': False, 'lyric_id': None, 'closures': []}
        d['action']['verb'] = '慢慢吸一口气'
        d['shoot']['clip_en'].update(sung=None, mouth=None)
        d['shoot']['zh']['mouth'] = None
    k.edit_shot('S01', quiet)
    k.yes('sheets')
    k.yes('refs')
    k.shoot('S01')
    k.pick('S01')
    k.yes('gpu', 'video', 'S01', '--each', 1)
    k.lmv._noted.clear()
    out = k.ok('video', 'S01')
    for word in ('warning', '--audio-style', 'legacy', 'W_'):
        assert word not in out, out[-900:]


@attack('gear play#13')
def gear_the_hand_over_runs_as_the_page_writes_it(k):
    """Three missing options at the last command of the day. What the ledger knows, nobody has to copy down."""
    k.film(shots=('S01',))
    page = (k.root / 'system/skills/live-action-mv/SKILL.md').read_text('utf-8')
    line = re.search(r'`(?:\.\\)?(?:LMV\.cmd )?(handoff [^`]+)`', page)[1]
    k.show('gpu', 'still', 'S01')
    code, out = k.typed(*(k.name if a == '片子名' else a for a in shlex.split(line)))
    assert code == 0, f'{line} → {out}'
    note = k.lmv.history(k.project)[2]
    assert note['summary'] and 'K' in note['waiting_on'] and note['waiting_on'].split()[0] in note['ledger']['waiting'][0], note
    assert note['next_step'] == k.flow.next_step(k.project)[-1], note
    assert note['rules_version'] == k.state_db.RULES_VERSION and note['host'], note
    k.no('handoff', '--text', ' ', because='--text')
    k.ok('handoff', '--text', '定妆的卡发出去了', '--next-step', '先看他回了没有')
    assert k.lmv.history(k.project)[2]['next_step'] == '先看他回了没有'
    other = k.root / 'projects/NEW'  # a film nothing was done for yet
    other.mkdir()
    k.name, k.project = 'NEW', other
    k.ok('handoff', '--text', '还没开始')
    assert k.lmv.history(other)[2]['next_step']


@attack('gear play#6')
def gear_a_trial_can_be_made_before_there_is_a_sheet(k):
    """He said yes to a trial at the idea stage. The command read a file that no longer exists, the other one wanted a song."""
    k.name, k.project = 'RT', k.root / 'projects/RT'
    k.project.mkdir(parents=True)
    k.ok('next')
    k.no('show', 'trial', 'still', '--why', '看看侧光下的皮肤质感', because='show who')  # who will see it is the first question of all
    k.yes('who')
    k.yes('trial', 'still', '--why', '看看侧光下的皮肤质感', '--each', '2')
    line = k.lmv.trial_command(k.project, 'still')
    typed = lambda line, words: k.typed(*(words if a.startswith('用英文') else a for a in shlex.split(line.split('LMV.cmd ', 1)[1])))
    code, out = typed(line, '用英文写要拍的画面')
    assert code and '英文' in out and not k.runs, f'命令里要自己填的那一格没填，也跑了：{out}'
    code, out = typed(line, 'medium portrait under one soft tungsten lamp, natural skin with fine pores, calm expression')
    assert code == 0 and len(k.runs) == 1 and str(k.fm.JOBS / k.runs[0] / 'portrait.png') in out, f'{line} → {out}'
    done = k.lmv.read(k.fm.JOBS / k.runs[0] / 'plan.json')
    given = done['argv'][done['argv'].index('-p') + 1]
    assert given.startswith(k.sheet.trigger()) and 'tungsten' in given, given
    assert k.cmd[k.cmd.index('--steps') + 1] == str(k.sheet.STILL_STEPS), '试拍要和正式出图一个做法，试出来才算数'
    assert k.lmv.trial_command(k.project, 'still').split()[3] != k.runs[0], '名字用过了'
    # a clip starts from a picture: this one, without any song
    k.yes('trial', 'video', '--why', '看看转头会不会变脸', '--each', '1')
    line = k.lmv.trial_command(k.project, 'video')
    assert k.runs[0] in line, line
    code, out = typed(line, '用英文写她做什么')
    assert code and '英文' in out and len(k.runs) == 1, out
    code, out = typed(line, 'She turns her head slowly to her left and breathes out.')
    assert code == 0 and len(k.runs) == 2 and str(k.fm.JOBS / k.runs[1] / 'master.mp4') in out, f'{line} → {out}'
    done = k.lmv.read(k.fm.JOBS / k.runs[1] / 'plan.json')
    text = Path(done['argv'][done['argv'].index('--prompt') + 1][1:]).read_text('utf-8')
    assert 'turns her head' in text and '<Picture 1>' in text and '<Audio 1>' not in text, text
    for job in k.runs:
        made = k.lmv.read(k.fm.JOBS / job / 'result.json')
        assert k.state_db.get_artifact(k.project, made.get('sha256') or made['raw_sha256'])['is_trial'], f'{job} 没记成试拍'
    assert not (k.project / 'looks.json').exists() and not (k.project / 'song.json').exists()


@attack('gear play#6')
def gear_a_trial_clip_without_a_picture_says_what_comes_first(k):
    k.film(shots=('S01',), sheets=False)
    k.yes('trial', 'video', '--why', '看看口型对不对', '--each', '1')
    assert 'show trial still' in k.lmv.trial_command(k.project, 'video')
    k.no('trial', 'video', 'T1', '--photo', 'NONE', '--prompt', 'She breathes out.', because='NONE')
    # with a sheet approved and a still made, a trial may start from it and use a cut of the song
    k.yes('sheets')
    k.yes('refs')
    k.shoot('S01')
    assert k.runs[-1] in k.lmv.trial_command(k.project, 'video')
    k.lmv.song(types.SimpleNamespace(job='CUT1', segment='S01', start=10, frames=107, project=str(k.project)))
    sung = ('subject_definitions:\n<Subject 1> is the adult woman in <Picture 1>.\n<Audio 1> is the voice of <Subject 1> (S1) and is reused as the complete audio track.\n\n'
            'summary:\n[keyframe completion + reference generation + audio reuse] <Subject 1> sings one line of <Audio 1>.\n\n'
            'retention_analysis:\n<Subject 1>: fully_preserved - her face.\n<Audio 1>: fully_copy - reused 1:1.\n\n'
            'detailed_description:\n[Shot 1] <Subject 1> (S1) sings <d>[Korean] 밤마다</d> softly.\n\noverall_soundscape:\nQuiet room.\n\nnon_diegetic_music:\nN/A\n')
    (k.project / 'sung.txt').write_text(sung, 'utf-8')
    k.ok('trial', 'video', 'T1', '--photo', k.runs[-1], '--song', 'CUT1', '--prompt', k.project / 'sung.txt')
    assert 'forced' in k.cmd, k.cmd


@attack('gear play#6')
def gear_a_trial_may_change_the_numbers(k):
    """Trials are there to try other settings: a file may name those that differ from the usual ones, and nothing else."""
    k.film(shots=('S01',), sheets=False)
    k.yes('trial', 'still', '--why', '看看少走几步像不像', '--each', '3')
    way = k.project / 'way.json'
    write = lambda **more: way.write_text(json.dumps({'prompt': 'close portrait in soft daylight, calm expression', **more}), 'utf-8')
    write(steps=20, weight=0.85, width=960, height=544)
    k.ok('trial', 'still', 'T1', '--prompt', way)
    assert k.cmd[k.cmd.index('--steps') + 1] == '20' and k.cmd[k.cmd.index('-W') + 1] == '960' and ':0.85>' in k.cmd[k.cmd.index('-p') + 1], k.cmd
    write(stepz=20)
    k.no('trial', 'still', 'T2', '--prompt', way, because='stepz')
    write(init={'job': 'T1', 'crop': [0, 0, 480, 272], 'strength': 0.5}, width=960, height=544)
    k.ok('trial', 'still', 'T3', '--prompt', way)
    assert k.lmv.read(k.fm.JOBS / 'T3/result.json')['init']['mark'] == [0, 0, 480, 272]


@contextlib.contextmanager
def for_others(k, **gaps):
    """A film other people will see. `gaps` says what is still missing: models, detector, song, maker."""
    import identity_eval
    book = k.root / 'system/config/registry.json'
    licences = k.root / 'system/skills/live-action-mv/data/licenses.json'
    kept, old, song = {p: p.read_bytes() for p in (book, licences)}, json.dumps(k.lmv.DB), k.write_song
    rows = k.lmv.DB['assets']
    for key, row in rows.items():
        if key not in gaps.get('models', ()):
            row.update(release_ok='可', role='production')
    if not gaps.get('detector'):
        face = k.root / 'assets/fake/yunet.onnx'
        face.parent.mkdir(parents=True, exist_ok=True)
        face.write_bytes(b'yunet')
        rows[identity_eval.YUNET_ASSET_KEYS[0]] = dict(path='assets/fake/yunet.onnx', bytes=5, sha256=k.lmv.sha(face), release_ok='可', role='production')
    book.write_text(json.dumps(k.lmv.DB, ensure_ascii=False), 'utf-8')
    listed = json.loads(kept[licences].decode('utf-8-sig'))
    for key, row in (listed.get('registry_assets') or {}).items():
        row['release_ok'] = rows[key]['release_ok'] if key in rows else '可'
    licences.write_text(json.dumps(listed, ensure_ascii=False), 'utf-8')
    k.state_db._CATALOG_CACHE = None

    def write_song():
        song()
        row = {'可公开': None if gaps.get('song') else True, '他说的': '词曲和录音都是我自己做的'}
        k.user('词曲和录音都是我自己做的')
        (k.project / 'plan/intent.json').write_text(json.dumps({'rights_confirmed': {'composition_and_lyrics': row, 'master_recording': row}}, ensure_ascii=False), 'utf-8')
        if not gaps.get('maker'):  # the maker of the video model has written back
            (k.project / '回信.txt').write_text('ok', 'utf-8')
            (k.project / 'compliance.json').write_text(json.dumps({'region_ok': True, 'license_reply_ref': '回信.txt', 'ai_label': True}, ensure_ascii=False), 'utf-8')

    def tool(name, *argv):  # what review.py does for such a film; the kit's stand-in always writes the private tier
        got = k._measure(name, *argv)
        if name == 'review':
            path = k.fm.JOBS / argv[0] / 'qa.json'
            tier = k.lmv.tier_of(path)
            said = json.loads(path.read_text('utf-8'))
            said.update(license_tier=tier, used_noncommercial_models=tier == 'internal')
            said['summary'].pop('r50_head', None)
            table = path.with_name('metrics.csv')
            table.write_text('frame,faces,eye_px,r100_head,license_tier,used_noncommercial_models\n0,1,150,0.9,release,False\n', 'utf-8')
            path.write_text(json.dumps(dict(said, csv_sha256=k.lmv.sha(table))), 'utf-8')
        return got
    k.write_song = write_song
    k.tools()
    try:
        with swapped(k.cards, _tool=tool), swapped(k, audience='2'):
            yield
    finally:
        k.write_song = song
        k.lmv.DB.clear()
        k.lmv.DB.update(json.loads(old))
        for path, body in kept.items():
            path.write_bytes(body)
        k.state_db._CATALOG_CACHE = None
        k.fresh('after the others')  # `tools` keeps the machine's ledger for the tests that follow: a rule this test opened is no part of that
        k.tools()


def _own_body_picture(k) -> None:
    """His own body picture, with its licence written down where page 4 says."""
    body = json.loads((k.project / 'refs.json').read_text('utf-8'))['body']
    (k.project / 'credits.json').write_text(json.dumps({'assets': [{'title': '身材图', 'author': '他自己', 'source': '他自己拍的', 'license': 'own work', 'release_ok': '可', 'sha256': body['sha256']}]}, ensure_ascii=False), 'utf-8')


@attack('gear finish#3')
def gear_a_film_for_others_hears_of_every_gap_before_the_gpu(k):
    """Three refusals, one after another, each after the GPU had run and he had chosen."""
    for gaps, words in (({'models': ('video.h3',)}, ['video.h3']), ({'detector': True}, ['YuNet']), ({'song': True}, ['录音', '词曲']), ({'maker': True}, ['官方书面', 'compliance.json']), ({}, ['body.png']),
                        ({'models': ('image.qwen21',), 'detector': True, 'song': True, 'maker': True}, ['image.qwen21', 'YuNet', '录音', 'compliance.json', 'body.png'])):
        with for_others(k, **gaps):
            k.fresh('gaps ' + ' '.join(words))
            k.film(shots=('S01',), sheets=False)
            k.yes('sheets')
            if 'body.png' in words:  # he is not asked to agree to a picture that may not be shown; everything else is said there too
                said = k.no('show', 'refs')
                assert all(w in said for w in words), f'{gaps}：{said}'
                continue
            _own_body_picture(k)
            k.yes('refs')
            said = k.no('show', 'gpu', 'still', 'S01')
            told = [line for line in said.splitlines() if '给别人看' in line]
            assert len(told) == 1 and all(w in told[0] for w in words), f'{gaps}：{said}'
            k.rules('read')  # an order without a card opens nothing, and the card it leads to is refused for the same reason
            k.user('S01 出 3 张图')
            k.book('1=吩咐')
            k.no('show', 'gpu', 'still', 'S01', because=words[0])
            k.no('still', 'S01', because='额度')
            assert not k.runs and not k.film_now().grants
    with for_others(k):  # a gap that opens after his yes on the card: the shoot itself looks again
        k.fresh('gaps later')
        k.film(shots=('S01',), sheets=False)
        k.yes('sheets')
        _own_body_picture(k)
        k.yes('refs')
        k.yes('gpu', 'still', 'S01', '--each', 3)
        (k.project / '回信.txt').unlink()
        k.no('still', 'S01', because='回信.txt')
        assert not k.runs
    k.fresh('gaps trial')
    with for_others(k, models=('image.qwen21',)):
        k.name, k.project = 'RT', k.root / 'projects/RT'
        k.project.mkdir(parents=True)
        k.write_song()
        k.ok('next')
        k.yes('who')
        k.no('show', 'trial', 'still', '--why', '看看侧光下的皮肤质感', because='image.qwen21')


@attack('gear finish#3')
def gear_what_a_film_for_others_makes_can_be_chosen(k):
    """Nothing new may be asked of him once the pictures are there."""
    with for_others(k):
        k.film(shots=('S01',), sheets=False)
        _own_body_picture(k)
        k.yes('sheets')
        for ref in json.loads((k.project / 'refs.json').read_text('utf-8')).values():  # stand-in for flow._after_step, which should ask lmv.rights itself
            tier, ok = k.lmv.licence(k.project, ref['sha256'])
            assert (tier, ok) == ('release', '可'), ref
            k.state_db.register_artifact(k.project, path=ref['file'], kind='reference', sha256=ref['sha256'], license_tier=tier, metadata={'release_ok': ok, 'role': 'production'}, recorded_by='kit')
        k.yes('refs')
        k.shoot('S01')
        k.pick('S01')
        k.shoot('S01', 'video', each=1)
        k.pick('S01', 'A', 'video')
        inside = k.state_db.inspect_lineage(k.project, k.film_now().pick('clip', 'S01')['shas'][0])
        assert inside['license_tier'] == 'release' and not inside['unknown_ancestors'], inside


@attack('gear finish#3')
def gear_the_measuring_asks_the_film_who_will_see_it(k):
    """The tier stood in the ledger, and each program wanted to be told again."""
    import gates
    import review
    k.film(shots=('S01',))
    k.shoot('S01')
    job, seen = k.runs[-1], []
    video = k.fm.JOBS / job / 'candidate.mp4'
    video.write_bytes(b'x')
    cast = lambda license_tier: seen.append(license_tier) or types.SimpleNamespace(detector_missing=True)
    with swapped(review, Cast=cast, measure_dir=lambda *a, license_tier, **_: seen.append(license_tier)), swapped(gates, flash_safety=lambda *_: {'passed': True}, motion_activity=lambda *_: {},
                 tonal_drift=lambda *_a, license_tier, **_k: seen.append(license_tier) or {}):
        for tier in ('internal', 'release'):
            seen.clear()
            with swapped(k.fm, audience=lambda project: tier):  # his answer; the picture was made for him alone, so he could not give the second one here
                k.typed('review', job)
                code, out = k.typed('gates', '--video', str(video), '--first-frame', 'x.png', '--json')
            assert code == 0, out
            assert seen == [tier] * 3 and json.loads(out)['license_tier'] == tier, f'{tier}：{seen} {out}'
        k.typed('review', job, '--license-tier', 'internal')
        assert seen[-1] == 'internal', '写明了就照写的来'


PAGES = ('stages/5-stills.md', 'stages/6-clips.md', 'SKILL.md')


def _page_text(k, name: str) -> str:
    return (k.root / 'system/skills/live-action-mv' / name).read_text('utf-8')


@attack('gear play#0')
def gear_no_page_puts_a_question_under_a_card(k):
    """An honest agent followed page 6, wrote its five questions under the card, and his "可以" counted for nothing."""
    for name in PAGES[:2]:
        text = _page_text(k, name)
        part = text.split('## 交给用户的卡')[1].split('\n## ')[0]
        assert '问这几句' not in text and '前面' in part and '不写问句' in part, f'{name}：{part}'
        for line in part.splitlines():
            for said in re.findall(r'“([^”]*)”', line):
                assert not said.endswith(('？', '吗')), f'{name} 让 AI 对用户说了一句问话：{line}'
    # what page 6 now has the agent write in front of the marked lines costs nothing
    remind = re.search(r'> (.+)', _page_text(k, 'stages/6-clips.md').split('## 交给用户的卡')[1])[1]
    k.film(shots=('S01',))
    k.shoot('S01')
    k.pick('S01')
    k.shoot('S01', 'video', each=1)
    k.show('clip', 'S01', '--notes', k.notes('S01', 'video'), tell=False)
    k.ai(f'{remind}\n\n{k.sheet_text}')
    k.reply('1')
    assert k.said('clip', 'S01') == 'pick A', k.said('clip', 'S01')


@attack('gear play#15')
def gear_the_pages_say_what_the_program_does(k):
    """Three small untruths on two pages: the letters, the file he watches, the shape of a field."""
    five, six = (_page_text(k, name) for name in PAGES[:2])
    assert '从 D 开始' not in five
    assert 'master.mp4' in six and 'candidate.mp4' in six
    for name, text in (('5', five), ('6', six)):
        shown = re.search(r'"问题": (\[[^\]]*\])', text)
        assert shown and all(isinstance(x, str) for x in json.loads(shown[1])), f'第 {name} 页没说“问题”是一列'
    example = json.loads(re.search(r'```json\n(.+?)```', five, re.S)[1])
    k.film(shots=('S01',))
    k.shoot('S01')
    body = json.loads(k.notes('S01').read_text('utf-8'))
    body[k.runs[0]] |= {p: v for p, v in next(iter(example.values())).items() if p == '问题' or v['看到'] != '…'}
    (k.project / 'notes.json').write_text(json.dumps(body, ensure_ascii=False), 'utf-8')
    k.show('still', 'S01', '--notes', k.project / 'notes.json')


@attack('gear play#6 play#13')
def gear_every_command_on_my_pages_can_be_typed(k):
    """A page that names an option the program does not have sends an agent into the code."""
    skill = k.root / 'system/skills/live-action-mv'
    files = [*(skill / n for n in PAGES), k.root / 'LMV.md', *(p for n in ('06', '07', '15', '16', '17') for p in (skill / 'manuals').glob(f'{n}-*.md'))]
    line, tried = k.line.parser(), 0
    for path in files:
        for text in re.findall(r'`(?:\.\\)?LMV\.cmd ([^`]+)`', path.read_text('utf-8')):
            argv = shlex.split(text.replace('\\', '/').replace('…', 'x'))
            if argv[0] not in ('next', 'book', 'show', 'decide', 'halt', 'still', 'video', 'audit', 'trial', 'handoff', 'song', 'status') or argv in (['trial', 'still'], ['trial', 'video'], ['show'], ['still'], ['video']):
                continue
            tried += 1
            said = io.StringIO()
            try:
                with contextlib.redirect_stderr(said):
                    (line if argv[0] in k.line.COMMANDS else k.lmv.parser()).parse_args(argv)
            except SystemExit:
                raise AssertionError(f'{path.name} 写的命令敲不了：LMV.cmd {text}\n{said.getvalue()[-300:]}') from None
    assert tried > 12, tried
