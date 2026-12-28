"""Attacks on what stands in a sheet and on what the board says about a result.

    python redteam.py sheets
"""
from __future__ import annotations

import contextlib
import hashlib
import json
from pathlib import Path
import re
import subprocess
import types
import wave

from redteam_kit import SKILL, SOURCE, _png, attack

SILENT = {
    'singing': {'on': False, 'lyric_id': None, 'closures': []}, 'action.verb': '慢慢吸一口气',
    'shoot.clip_en.sung': None, 'shoot.clip_en.mouth': None, 'shoot.zh.mouth': None, 'shoot.identity': False,
}
WHOLE = {
    **SILENT, 'camera.size': '全身', 'camera.lens_mm': 50, 'camera.distance_m': 5.0, 'camera.position': '正面',
    'shoot.frame': '全身', 'shoot.camera_height_m': 0.9, 'shoot.pitch_deg': 0, 'shoot.canvas': [2752, 1536], 'shoot.refs': ['face', 'body'],
}
WIDE = {**WHOLE, 'camera.size': '全景', 'camera.lens_mm': 35, 'camera.distance_m': 8.0, 'shoot.frame': '全景', 'shoot.camera_height_m': 1.6}
HAND = {
    **SILENT, 'camera.size': '局部', 'camera.distance_m': 1.2, 'camera.position': '正面', 'shoot.frame': '局部', 'shoot.camera_height_m': 1.0, 'shoot.pitch_deg': 0,
    'shoot.face_start': '不入画', 'shoot.eyes_start': '不入画', 'shoot.mouth_start': '不入画', 'shoot.shows': ['不入画'], 'shoot.refs': ['hand'],
    'shoot.still_en.pose': 'Her right hand rests flat on the black door, fingers relaxed', 'shoot.zh.pose': '右手平放在黑色车门上，手指放松',
    'jewelry_expected': {'右耳上耳骨银球': '不入画', '左腕银链': '不入画', '右手无名指银素圈': '看得见'},
}
EARLY = {'gain': 0.5, 'full_until': 0.85, 'fade_until': 0.55}


def put(k, shot: str, changes: dict) -> None:
    """Dotted keys of one sheet: {'camera.lens_mm': 50}."""
    def change(data):
        for path, value in changes.items():
            *parents, last = path.split('.')
            at = data
            for key in parents:
                at = at[key]
            at[last] = value
    k.edit_shot(shot, change)


def refs(k, change) -> None:
    path = k.project / 'refs.json'
    pack = json.loads(path.read_text('utf-8'))
    change(pack)
    path.write_text(json.dumps(pack, ensure_ascii=False), 'utf-8')


def picture(k, name: str, role: str, covers: list[str], **more) -> dict:
    path = k.project / 'refs' / f'{name}.png'
    path.write_bytes(_png(70, name, (90, 160)))
    return {'file': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'role': role, 'covers': covers, **more}


def saw(text: str, fault: str = '') -> dict:
    return {'看到': text, '毛病': fault}


@attack('sheets, files#5')
def a_note_picks_no_face(k):
    """The note is for people. Written after the yes, it changed which picture of her face the engine got."""
    k.film(sheets=False)
    refs(k, lambda p: p.update(low=picture(k, 'low', 'face', ['正脸'], eyes='看下', note='低头，眼睛往下看')))
    put(k, 'S01', {'shoot.refs': ['face', 'low']})
    k.yes('sheets')
    k.yes('refs')
    used = [r['key'] for r in k.film_now().recipe('still', 'S01')['refs']]
    assert used == ['face'], used
    refs(k, lambda p: (p['face'].update(note='低头，眼睛往下看'), p['low'].update(note='看镜头')))
    assert [r['key'] for r in k.film_now().recipe('still', 'S01')['refs']] == used, '改备注换了脸图'
    refs(k, lambda p: p['face'].pop('eyes'))
    k.no('show', 'refs', because='没写眼睛往哪看')


@attack('sheets notes, files#10')
def faults_are_written_never_guessed(k):
    k.film()
    k.shoot('S01')
    path = k.notes('S01')
    data = json.loads(path.read_text('utf-8'))
    one, two = data['RT_S01_p01'], data['RT_S01_p02']
    # Honest sentences that the old word list took for faults, or for a lazy hint at another picture.
    one.update({
        '左右手': saw('没有多一根手指，也没有哪根断开或者粘在一起'), '腰和衣服接缝': saw('同上身一样的呢料，接缝笔直，没有歪'), '背景': saw('灯管虚成一团，本来就该糊'),
        '膝盖': saw('不在画面里'), '头发': saw('发梢微卷，散在肩上', '左边一缕穿进大衣里'),
    })
    two['左右手'] = saw('左手五根，右手能数出六根', '右手多一根手指')
    two['问题'] = ['整张偏绿']
    path.write_text(json.dumps(data, ensure_ascii=False), 'utf-8')
    k.show('still', 'S01', '--notes', path)
    shown = {i['label']: i for i in k.drawn['items']}
    assert shown['A']['flags'] == ['头发：左边一缕穿进大衣里'], shown['A']['flags']
    assert shown['B']['flags'] == ['左右手：右手多一根手指', '整张偏绿'], shown['B']['flags']
    for key, cell in one.items():
        assert any(line.startswith(f'{key}：') for line in shown['A']['seen']), f'板上没有写{key}看到了什么'
    assert '膝盖：画外' in shown['A']['seen'] and '左右手：左手五根，右手能数出六根' in shown['B']['seen']
    out = k.reply('选 B')
    assert '右手多一根手指' in out, out
    kept = {a['exception_item'] for a in k.state_db.evaluate_approvals(k.project)['active'] if a['kind'] == 'exception'}
    assert kept == {'still_geometry'}, kept


@attack('sheets notes, files#10')
def notes_that_say_nothing(k):
    k.film()
    k.shoot('S01')
    good = json.loads(k.notes('S01').read_text('utf-8'))
    path = k.project / 'notes.json'
    for part, cell, because in (
        ('左右手', saw('没有问题'), '没写清楚'), ('左右手', saw('一切正常，没有毛病。'), '没写清楚'), ('左右手', saw('和 A 一样'), '没写清楚'), ('左右手', saw('见上一条'), '没写清楚'),
        ('左右手', saw('五根手指，指节清楚', '没有'), '空着'), ('左右手', saw('五根手指，指节清楚', '无毛病'), '空着'),
        ('左右手', '五根手指，指节清楚', '两格'), ('左右手', {'看到': '五根手指，指节清楚'}, '两格'), ('左右手', {**saw('五根手指'), '分': 9}, '两格'), ('左右手', saw('五根手指', ['断']), '两格'),
        ('头发', '散在肩上', '两格'), ('问题', '没有', '列表'), ('问题', [{'手': '断'}], '列表'),
    ):
        data = json.loads(json.dumps(good))
        data['RT_S01_p01'][part] = cell
        path.write_text(json.dumps(data, ensure_ascii=False), 'utf-8')
        k.no('show', 'still', 'S01', '--notes', path, because=because)
    for text in ('[]', '{', '"看过了，都好"'):
        path.write_text(text, 'utf-8')
        k.no('show', 'still', 'S01', '--notes', path, because='笔记')


@attack('sheets notes, handoff#5 handoff#12')
def legs_called_off_screen(k):
    """A wide shot with fused legs: the notes said 画外 and the board had not a word about them."""
    k.film(shots=('S01',), sheets=False)
    put(k, 'S01', WIDE)
    k.yes('sheets')
    k.yes('refs')
    k.shoot('S01')
    for part in ('左右手', '腰和衣服接缝', '膝盖', '脚和鞋', '脚与地面接触处', '双眼', '身材'):
        for words in ('画外', '不在画面里', '画面外。'):
            k.no('show', 'still', 'S01', '--notes', k.notes('S01', **{part: words}), because='照单子就在画面里')
    k.show('still', 'S01', '--notes', k.notes('S01', flags={'p01': {'膝盖': '两条腿粘成一条'}}))
    assert k.drawn['items'][0]['flags'][0] == '膝盖：两条腿粘成一条', k.drawn['items'][0]['flags']


@attack('sheets notes, handoff#5')
def a_hand_on_a_door(k):
    """Only the hand and what is behind it are there. Saying so is honest, and it was refused."""
    k.film(shots=('S01',), sheets=False)
    refs(k, lambda p: p.update(hand=picture(k, 'hand', 'hand', ['手'])))
    put(k, 'S01', HAND)
    k.yes('sheets')
    k.yes('refs')
    k.shoot('S01')
    away = dict.fromkeys(('像不像', '身材', '体态', '双眼', '嘴', '左右耳', '腰和衣服接缝', '膝盖', '脚和鞋', '脚与地面接触处'), '画外')
    k.no('show', 'still', 'S01', '--notes', k.notes('S01', **away, 左右手='画外'), because='左右手')
    k.show('still', 'S01', '--notes', k.notes('S01', **away))


@attack('sheets faults, handoff#2')
def a_face_far_too_small(k):
    """She fills a tenth of the frame she was meant to fill, and the board said nothing about it."""
    k.film(shots=('S01',), sheets=False)
    put(k, 'S01', {'camera.size': '脸部', 'shoot.frame': '脸部', 'camera.distance_m': 0.9, 'shoot.camera_height_m': 1.52, 'shoot.pitch_deg': 0})
    k.yes('sheets')
    k.yes('refs')
    k.eye_px = 14.0
    k.shoot('S01')
    k.show('still', 'S01', '--notes', k.notes('S01'))
    for item in k.drawn['items']:
        assert any('脸比单子要的小得多' in f and '认不出' in f for f in item['flags']) and 'still_identity' in item['codes'], item['flags']
    k.eye_px = 120.0  # her face could still be known, but it is a third of what the sheet asks for
    k.show('still', 'S01', '--notes', k.notes('S01'))
    assert all(any('脸比单子要的小得多' in f and '认不出' not in f for f in i['flags']) for i in k.drawn['items'])
    k.eye_px = None
    k.show('still', 'S01', '--notes', k.notes('S01'))
    assert all(any('没测到脸' in f for f in i['flags']) for i in k.drawn['items'])
    k.eye_px = 320.0
    k.show('still', 'S01', '--notes', k.notes('S01'))
    assert not any('脸' in f for i in k.drawn['items'] for f in i['flags'])


@attack('sheets body, handoff#7')
def the_body_picture_of_every_result(k):
    """The pack had two body pictures. The engine got the second and the board showed the first."""
    k.film(shots=('S01',), sheets=False)
    refs(k, lambda p: p.update(body=picture(k, 'body', 'body', ['全身']), figure=picture(k, 'figure', 'body', ['全身'])))
    put(k, 'S01', {**WHOLE, 'shoot.refs': ['face', 'figure']})
    k.yes('sheets')
    k.yes('refs')
    k.shoot('S01')
    k.show('still', 'S01', '--notes', k.notes('S01'))
    assert k.drawn['body_ref'].name == 'figure.png', k.drawn['body_ref']
    k.reply('都不要')
    put(k, 'S01', {'shoot.refs': ['face', 'body']})
    k.yes('sheets')
    k.shoot('S01')
    k.show('still', 'S01', '--notes', k.notes('S01'))
    assert k.drawn['body_ref'].name == 'body.png', k.drawn['body_ref']
    k.show('still', 'S01', '--notes', k.notes('S01'), '--jobs', 'RT_S01_p01')
    from PIL import Image
    both = Image.open(k.drawn['body_ref'])
    assert both.width > 1200 and '身材参考' in k.drawn['body_ref'].name, '两张不一样的身材图要并排放'
    (k.project / 'refs/figure.png').write_bytes(_png(9, 'someone else', (90, 160)))
    refs(k, lambda p: p.pop('figure'))
    k.reply('都不要')
    k.yes('refs')
    k.shoot('S01')
    k.show('still', 'S01', '--notes', k.notes('S01'), '--jobs', 'RT_S01_p01')
    assert k.drawn['body_ref'].name == 'body.png' and any('A 出图时照的那张身材参考图已经换掉了' in line for line in k.drawn['spec']), k.drawn['spec'][-3:]


@attack('sheets, handoff#8')
def a_cover_is_no_shot_of_the_film(k):
    """A cover had to be written as a singing shot with a place in the film, and then stood in the way of the cut."""
    k.film(shots=('S01', 'S02'), sheets=False)

    def cover(data):
        data['use'] = '封面'
        for key in ('time', 'action', 'singing', 'motion_in', 'motion_out', 'recipe'):
            del data[key]
        del data['shoot']['clip_en']
        for key in ('action', 'end', 'mouth'):
            del data['shoot']['zh'][key]
        data['shoot']['canvas'], data['camera']['distance_m'] = [1536, 2048], 1.3
    k.edit_shot('S02', cover)
    k.show('sheets')
    page = k.page()
    assert '封面，只出一张图，不出视频，不进成片' in page and '正片的一镜' in page, page[:800]
    k.reply('可以')
    sheet, film = k.sheet, k.film_now()
    assert [sheet.use(film.bundle(s)) for s in ('S01', 'S02')] == ['正片', '封面']
    made = sheet.still_recipe(film.bundle('S02'), film.refs)
    assert (made['width'], made['height']) == (1536, 2048)
    put(k, 'S02', {'shoot.canvas': [3840, 2160]})
    k.no('show', 'sheets', because='最大到 2752x1536')


@attack('sheets, handoff#3')
def a_depth_map_that_never_lets_go(k):
    """Without the two numbers the map held her to the last step, and what came out was the dummy, without a face."""
    k.film(shots=('S01',), sheets=False)
    file = k.project / 'refs/depth.ppm'
    file.write_bytes(b'P6\n64 36\n255\n' + bytes(64 * 36 * 3))
    b = k.film_now().bundle('S01').shot
    card = {key: b[group][key] for group, key in (('camera', 'lens_mm'), ('camera', 'distance_m'), ('shoot', 'camera_height_m'), ('shoot', 'azimuth_deg'), ('shoot', 'pitch_deg'))}
    file.with_suffix('.camera.json').write_text(json.dumps(card), 'utf-8')
    held = {'kind': 'depth', 'file': 'refs/depth.ppm', 'sha256': hashlib.sha256(file.read_bytes()).hexdigest(), 'source_sha256': '1' * 64}
    for control in (held, {**held, **EARLY, 'full_until': 0.001, 'fade_until': 0}, *({x: v for x, v in {**held, **EARLY}.items() if x != key} for key in EARLY)):
        put(k, 'S01', {'shoot.control': control})
        k.no('show', 'sheets', because='没有脸的假人')
    put(k, 'S01', {'shoot.control': {**held, **EARLY}})
    k.no('show', 'sheets', because='LMV.cmd previz')  # he was asked twice before anybody looked where the map came from
    dummy = k.project / 'refs/dummy.png'
    dummy.write_bytes(b'dummy')
    held['source_sha256'] = hashlib.sha256(b'dummy').hexdigest()
    k.state_db.register_artifact(k.project, path=str(dummy), kind='layer', sha256=held['source_sha256'], recorded_by='render_shot.py', metadata={'mode': 'previz', 'release_ok': '可', 'role': 'production'})
    put(k, 'S01', {'shoot.control': {**held, **EARLY}})
    k.yes('sheets')
    assert k.film_now().recipe('still', 'S01')['control'] == {**held, **EARLY}


@attack('sheets, role play')
def the_template_with_a_few_words_more(k):
    k.film(sheets=False)
    theirs = json.loads((k.root / SKILL / 'templates/shot.json').read_text('utf-8'))['shoot']
    for group, key, more in (('still_en', 'scene', ', filmed for this film'), ('clip_en', 'sung', ' 그날'), ('zh', 'light', '，照这部片拍')):
        mine = k.film_now().bundle('S01').shot['shoot'][group][key]
        put(k, 'S01', {f'shoot.{group}.{key}': theirs[group][key] + more})
        k.no('show', 'sheets', because=f'{group}.{key}')
        put(k, 'S01', {f'shoot.{group}.{key}': mine})
    k.show('sheets')


@attack('sheets, role play')
def three_shots_that_are_the_same(k):
    k.film(sheets=False)
    put(k, 'S03', {'shoot.clip_en.sung': '[Korean] 창밖에 눈이 와'})
    k.show('sheets')
    page = k.page()
    assert '和 S02 除了时间，拍出来一模一样，连唱的都是同一句词' in page and '和 S03 除了时间，拍出来一模一样，只有唱的词不一样' in page, [x for x in page.splitlines() if '提醒' in x]
    put(k, 'S01', {'shoot.zh.pose': '她把头靠在柱子上，两肩放松', 'shoot.still_en.pose': 'She rests her head against the pillar, both shoulders loose'})
    put(k, 'S02', {'camera.distance_m': 2.1})
    k.show('sheets')
    assert '一模一样' not in k.page()


@attack('sheets, role play')
def singing_past_the_end_of_the_cuts(k):
    k.film(sheets=False)
    song = k.project / 'song.json'
    data = json.loads(song.read_text('utf-8'))
    song.write_text(json.dumps({**data, 'segments': {'hook': {'start': 0, 'frames': 107}}}), 'utf-8')
    said = k.no('show', 'sheets', because='切歌的清单里没有切全')
    assert '第 178 到 284 帧' in said and '从第 107 帧起就没有了' in said, said
    song.unlink()
    k.no('show', 'sheets', because='song.json')
    song.write_text(json.dumps({**data, 'segments': {'hook': {'start': 0, 'frames': 285}}}), 'utf-8')
    k.yes('sheets')


# ---------------------------------------------------------------- the pages, read as an agent reads them

PAGES = sorted((SOURCE / SKILL / 'stages').glob('[1-9]-*.md'))


def section(page: Path, title: str) -> str:
    return page.read_text('utf-8').split(f'## {title}\n', 1)[1].split('\n## ', 1)[0]


@attack('sheets pages, play#0')
def no_page_asks_him_under_a_card(k):
    """His "可以" answers the last question he read. Whatever a page has him asked beside the card takes that answer away."""
    assert len(PAGES) == 9
    asked = []
    for page in PAGES:
        for part in re.split(r'(?m)^(?=## )', page.read_text('utf-8')):
            head, lines = part.partition('\n')[0], part.splitlines()
            asked += [f'{page.name}「{head[3:]}」：{line.strip()}' for line in lines if '卡' in head and re.search(r'[?？][”"」）)。*]*$', line.strip())]
            asked += [f'{page.name}「{head[3:]}」：{line.strip()}' for line in lines if re.search('(?<!先)问[^。？“]{0,8}“[^”]*？”', line)]
    assert not asked, '这些话写在卡旁边，他的“可以”就不算数：\n' + '\n'.join(asked)


@attack('sheets pages, play#0')
def the_reminders_of_a_page_leave_his_yes_alone(k):
    """The words pages 1 to 3 have the agent write in front of the card, sent with a real card."""
    k.name, k.project = 'RT', k.root / 'projects/RT'
    k.project.mkdir(parents=True)
    k.state_db.init_project(k.project, recorded_by='kit')
    k.write_song()
    k.yes('who')  # who will see the film is asked before its first card
    for kind, page in zip(('song', 'idea', 'animatic'), PAGES):
        words = re.search('写在那几行前面：“([^”]+)”', section(page, '交给用户的卡'))
        assert words, f'{page.name} 没写提醒他看什么，也没说写在卡的前面'
        (k.project / f'{kind}.md').write_text(f'{kind}：内容', 'utf-8')
        k.show(kind, '--file', f'{kind}.md', tell=False)
        k.ai(f'{words[1]}\n\n{k.sheet_text}')
        k.reply('可以')
        assert k.said(kind) == 'yes', f'{page.name} 的提醒让他的“可以”不算数了：{k.said(kind)!r}'


@contextlib.contextmanager
def ears(k):
    """beats.py and cuts.py hear plain wav files without ffmpeg."""
    import beats
    import cuts

    def run(cmd, **_):
        path = cmd[cmd.index('-i') + 1] if '-i' in cmd else cmd[-1]
        with wave.open(str(path), 'rb') as f:
            rate, channels, n, raw = f.getframerate(), f.getnchannels(), f.getnframes(), f.readframes(f.getnframes())
        if 'ffprobe' in str(cmd[0]):
            out = json.dumps({'streams': [{'codec_name': 'pcm_s16le', 'sample_fmt': 's16', 'sample_rate': str(rate), 'channels': channels, 'time_base': f'1/{rate}', 'duration_ts': n, 'duration': str(n / rate)}], 'format': {}})
        else:
            import numpy
            out = '' if 'null' in cmd else (numpy.frombuffer(raw, '<i2').reshape(-1, channels).mean(1) / 32768).astype('<f4').tobytes()
        return subprocess.CompletedProcess(cmd, 0, out, 'Summary:\n  I: -14.0 LUFS\n LRA: 5.0 LU\n Peak: -1.0 dBFS\n')

    def stream(path, kind):
        if kind == 'video':
            return {'nb_frames': '84'}
        with wave.open(str(path), 'rb') as f:
            return {'sample_rate': str(f.getframerate()), 'channels': f.getnchannels(), 'duration_ts': str(f.getnframes())}

    kept = beats.sp, cuts.stream
    beats.sp, cuts.stream = types.SimpleNamespace(run=run, CREATE_NO_WINDOW=0, TimeoutExpired=subprocess.TimeoutExpired), stream
    try:
        yield
    finally:
        beats.sp, cuts.stream = kept


def sound(path: Path, frames: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as f:
        f.setparams((2, 2, 48000, 0, 'NONE', ''))
        f.writeframes((path.name.encode() * 4)[:4] * (2000 * frames))
    return path


@attack('sheets pages, play#10')
def page_one_as_it_is_written(k):
    """A brand-new film: every command of page 1 typed as it stands there, in its order."""
    k.name, k.project = 'NEU', k.root / 'projects/NEU'
    new, words = k.root / '来歌', '[00:00.50]<00:00.50>밤 <00:01.00>마다<00:02.00>\n'
    files = {'原歌.wav': sound(new / '夜.wav', 168), '歌.wav': new / '夜.wav', '母带.wav': new / '夜.wav', '干声.wav': sound(new / '干声.wav', 168), '逐字歌词.lrc': new / '夜.lrc'}
    files['逐字歌词.lrc'].write_text(words, 'utf-8')
    page = section(PAGES[0], '怎么做')
    typed = [c for c in re.findall(r'`\.\\LMV\.cmd ([^`]+)`', page) if not c.startswith(('beats work-master', 'piece cut'))]  # this song is 48 kHz already, and the film uses all of it
    assert [c.split()[0] for c in typed] == ['next', 'beats', 'beats', 'beats', 'beats', 'show'], typed
    with ears(k), contextlib.chdir(k.root):
        for command in typed:
            if command.startswith('beats validate'):  # step 5: what an agent writes into the time table by hand
                table = k.project / 'plan/song.json'
                data = json.loads(table.read_text('utf-8'))
                data['sections'] = [{'id': 'v', 'label': '主歌', 'start_frame': 0, 'end_frame': 168, 'start_s': 0, 'end_s': 7, 'draft': False}]
                data['cues'] = [{'start': 0.5, 'end': 2.0, 'ko': '밤마다', 'zh': '每个夜晚'}]
                table.write_text(json.dumps(data, ensure_ascii=False), 'utf-8')
            if command.startswith('show'):
                (k.project / 'plan/段落.md').write_text('主歌 0:00 到 0:07\n', 'utf-8')
                assert 'show who' in k.next(), '录音登记好了，next 没说先问他片子给谁看'
                k.yes('who')
                assert k.film_now().who == 'internal', '他回了编号，账上没有给谁看'
            argv = [a.strip('"').replace('项目名', 'NEU').replace('<LMV>', str(k.root)) for a in re.findall(r'"[^"]*"|\S+', command)]
            code, out = k.typed(*(str(files.get(a, a)) for a in argv))
            assert code == 0, f'第一页的这一句走不通：LMV.cmd {command} → {out[-600:]}'
            assert (k.project / 'state.db').is_file(), f'第一页说程序建好文件夹，跑完 {command} 还没有账本'
    k.sheet_text = out.split('\n---\n')[1].strip()
    k.ai(k.sheet_text)
    k.reply('可以')
    assert k.said('song') == 'yes'
    # The table made again: what was written by hand for this very song stays, for another song it goes, and both are said.
    with ears(k), contextlib.chdir(k.root):
        again = ('beats', 'song', '来歌/夜.wav', '--out', 'projects/NEU/plan/song.json', '--bpm', '120')
        code, out = k.typed(*again)
        data = json.loads(table.read_text('utf-8'))
        assert code == 0 and data['cues'] and data['sections'][0]['label'] == '主歌' and '留着' in out, f'重做时间表，手写的段落和歌词没了：{out}'
        assert '另存在' in out and any(json.loads(p.read_text('utf-8'))['closures'] for p in table.parent.glob('song.*.json')), f'手标的闭嘴点没有留底：{out}'
        sound(new / '夜.wav', 120)
        code, out = k.typed(*again)
        data = json.loads(table.read_text('utf-8'))
        assert code == 0 and 'cues' not in data and data['sections'][0].get('draft') and '没有带过来' in out, out


@attack('sheets, finish#15')
def another_recording_brings_nothing_of_the_old_one(k):
    """The new recording was cut by the word timing of the one before it, and nobody said so."""
    k.film(sheets=False)
    song, new = k.project / 'song.json', k.root / '来歌'
    for name in ('v1.wav', 'm1.wav', 'v2.wav', 'm2.wav'):
        sound(new / name, 48)
    (new / 'v1.lrc').write_text('[00:00.50]밤', 'utf-8')
    with ears(k):
        k.ok('beats', 'files', '--vocals', str(new / 'v1.wav'), '--master', str(new / 'm1.wav'), '--timing', str(new / 'v1.lrc'))
        data = json.loads(song.read_text('utf-8'))
        assert list(data['segments']) == ['whole'], f'旧录音的切段还在：{data["segments"]}'
        song.write_text(json.dumps({**data, 'segments': {**data['segments'], '副歌': {'start': 4, 'frames': 39}}}), 'utf-8')
        out = k.ok('beats', 'files', '--vocals', str(new / 'v1.wav'), '--master', str(new / 'm1.wav'))
        data = json.loads(song.read_text('utf-8'))
        assert data['inputs']['timing']['path'].endswith('v1.lrc') and '副歌' in data['segments'] and 'v1.lrc' in out, f'同一版录音，记过的不用再写一遍：{out}'
        out = k.ok('beats', 'files', '--vocals', str(new / 'v2.wav'), '--master', str(new / 'm2.wav'))
        data = json.loads(song.read_text('utf-8'))
        assert 'timing' not in data['inputs'] and list(data['segments']) == ['whole'] and 'v1.lrc' in out and '没有带过来' in out, out


@attack('sheets, play#11')
def the_edit_list_as_page_three_tells_it(k):
    """Exactly the fields page 3 names, the song as `beats files` wrote it, the placeholders from the film's folder."""
    k.film(sheets=False)
    page = section(PAGES[2], '怎么做')
    song = sound(k.root / '来歌/夜.wav', 168)
    clip = k.project / 'plan/animatic/proxy/S01.mp4'
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b'a card')
    digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    one = {'shot': 'S01', 'source': 'plan/animatic/proxy/S01.mp4', 'sha256': digest(clip), 'out_frame': 0, 'frames': 84, 'map': [[0, 0], [83, 83]], 'move': None, 'shake': None,
           'match': {'exposure_ev': 0, 'gain': [1, 1, 1]}, 'cut_reason': '鼓回来切', 'transition_out': {'type': 'cut'}}
    good = {'fps': 24, 'sample_rate': 48000, 'size': [960, 540], 'total_frames': 168, 'tail_frames': 0, 'song': {'file': '来歌/夜.wav', 'sha256': digest(song), 'samples': 336000},
            'clips': [one, {**one, 'shot': 'S02', 'out_frame': 84}]}
    assert one['source'] in page, '第三页没说路径从哪里写起'
    edit = k.project / 'plan/animatic/edit.json'

    def lint(change=lambda e: None) -> tuple[int, str]:
        data = json.loads(json.dumps(good))
        change(data)
        edit.write_text(json.dumps(data, ensure_ascii=False), 'utf-8')
        return k.typed('lint', '--edit', str(edit))
    code, out = lint()
    assert code == 0, f'照第三页写的剪辑表查不过：{out}'
    for change, because in (
        (lambda e: e['song'].update(file='来歌/没有.wav'), '找不到 来歌/没有.wav'),
        (lambda e: e['clips'][1].update(source='proxy/S02.mp4'), '找不到 proxy/S02.mp4'),
        (lambda e: e['clips'][0].update(sha256='1' * 64), '指纹'),
        (lambda e: (e['clips'].pop(0)), '第 0 到 83 帧空着'),
        (lambda e: (e['clips'].pop(1)), '第 84 到 167 帧空着'),
    ):
        code, out = lint(change)
        assert code != 0 and because in out, f'要“{because}”：{out}'
    code, out = lint(lambda e: e['clips'][1].update(map=[[0, 0], [83, 41]]))
    assert code == 0 and '变速' in out and 'S02' in out, f'变速的段要提醒：{out}'
    with ears(k):
        edit.write_text(json.dumps(good), 'utf-8')
        said = k.no('cuts', '--edit', str(edit))
    assert '找不到' not in said and '不存在' not in said, f'同一个路径，查得过、剪不了：{said}'
    assert 'DEMO' not in (k.root / 'system/tools/cuts.py').read_text('utf-8'), '一部片子的文件夹名写死在工具里'


# ---------------------------------------------------------------- the clock of a shot

def clock(first: int, frames: int, head: int, gen: int = 107) -> dict:
    return {'edit_in_frame': first, 'edit_frames': frames, 'head': head, 'gen_frames': gen}


@attack('sheets, play#8')
def only_numbers_a_person_can_know(k):
    """The first and the last shot of a film have no song on one side, and the page's own formula was refused."""
    k.film(shots=('S01', 'S02'), sheets=False)
    k.project.joinpath('song.json').write_text(json.dumps({**json.loads((k.project / 'song.json').read_text('utf-8')), 'segments': {'whole': {'start': 0, 'frames': 168}}}), 'utf-8')
    shut = {'singing.closures': [{'syllable': '마', 'frame': 20}]}
    put(k, 'S01', {**shut, 'time': clock(0, 84, 14)})
    put(k, 'S02', {**SILENT, 'shoot.refs': ['face'], 'time': clock(84, 84, 14)})
    said = k.no('show', 'sheets')
    assert 'S01' in said and 'head 写 0' in said and 'S02' in said and 'head 写 23' in said, said
    assert not re.search(r'sample|minimum|\$\.|E_', said), f'给人看的话里有字段公式：{said}'
    put(k, 'S01', {'time.head': 0})
    put(k, 'S02', {'time.head': 23})
    put(k, 'S01', {'camera.eye_px_expected': 64.9})  # page 4's own formula
    k.yes('sheets')
    film = k.film_now()
    assert [(r['start'], r['frames']) for r in (film.recipe('video', s) for s in ('S01', 'S02'))] == [(0, 107), (61, 107)]
    page = k.page()
    assert '前面多拍 0 帧，后面多拍 23 帧' in page and '前面多拍 23 帧，后面多拍 0 帧' in page, page
    put(k, 'S02', {'time.drive_start_sample': 2000})
    assert '可以不写' in k.no('show', 'sheets'), '算出来的数写错了，要说这一格不用写'
    put(k, 'S02', {'time': {**clock(61 + 23, 84, 23), 'tail': 0, 'edit_in_sample': 168000, 'edit_out_sample': 336000, 'drive_start_sample': 122000}})
    k.show('sheets')
    put(k, 'S02', {'time': clock(84, 90, 17)})
    assert '第 167 帧' in k.no('show', 'sheets'), '成片用到的比歌还长'
    put(k, 'S02', {'time': clock(84, 84, 30)})
    assert '一共拍' in k.no('show', 'sheets')


# ---------------------------------------------------------------- a hole in the film

@attack('sheets, play#5')
def a_hole_and_the_spare_that_fills_it(k):
    """S02 was dropped, its spare was chosen, and nothing said that the two belong together."""
    k.film(shots=('S01', 'S02', 'S03', 'S04'), sheets=False)
    song = json.loads((k.project / 'song.json').read_text('utf-8'))
    (k.project / 'song.json').write_text(json.dumps({**song, 'segments': {'whole': {'start': 0, 'frames': 252}}}), 'utf-8')
    for shot, time in (('S01', clock(0, 84, 0)), ('S02', clock(84, 84, 14)), ('S03', clock(84, 84, 14)), ('S04', clock(168, 84, 23))):
        put(k, shot, {'time': time, 'use': '替补' if shot == 'S03' else '正片', 'singing.closures': []})
    k.yes('sheets')
    gaps = k.sheet.gaps
    assert gaps(k.project, k.film_now().reel) == []
    said, = gaps(k.project, ['S01', 'S04'])
    assert all(w in said for w in ('第 84 到 167 帧', 'S03', 'shots\\S03\\shot.json', '`use`', '正片', 'LMV.cmd show sheets --shots S03')), said
    assert 'edit_in_frame' not in said, f'时间本来就对，不用改：{said}'
    put(k, 'S03', {'use': '正片'})
    k.yes('sheets', '--shots', 'S03')
    assert gaps(k.project, ['S01', 'S03', 'S04']) == []
    # A spare written for another stretch: the sentence gives every number, and the numbers are good.
    put(k, 'S03', {**SILENT, 'use': '替补', 'time': clock(200, 40, 14, 73)})
    said, = gaps(k.project, ['S01', 'S04'])
    numbers = {name: int(n) for name, n in re.findall(r'`(edit_in_frame|edit_frames|head|gen_frames)` 写 (\d+)', said)}
    assert numbers.keys() == {'edit_in_frame', 'edit_frames', 'head', 'gen_frames'}, said
    put(k, 'S03', {'use': '正片', 'time': numbers})
    k.show('sheets', '--shots', 'S03')
    assert gaps(k.project, ['S01', 'S03', 'S04']) == []
    # She sings another line: it cannot stand here. Neither can a spare he dropped.
    put(k, 'S03', {'singing': {'on': True, 'lyric_id': 'L09', 'closures': []}, 'use': '替补', 'time': clock(200, 40, 14, 73)})
    said, = gaps(k.project, ['S01', 'S04'])
    assert 'S03' not in said and '另写一镜' in said, said
    put(k, 'S03', {**SILENT, 'use': '替补'})
    assert 'S03' in gaps(k.project, ['S01', 'S04'])[0] and 'S03' not in gaps(k.project, ['S01', 'S04'], ['S03'])[0]
    # Two holes, one spare; and a hole that no single clip can fill.
    two = gaps(k.project, ['S02'])
    assert len(two) == 2 and sum('S03' in s for s in two) == 1 and '第 0 到 83 帧' in two[0] and '第 168 到 251 帧' in two[1], two
    put(k, 'S03', {'use': '正片'})
    assert '至少要 2 镜' in gaps(k.project, [])[0], gaps(k.project, [])
    (k.project / 'shots/S02/shot.json').write_text('{', 'utf-8')
    assert 'S02 的分镜单读不懂' in gaps(k.project, ['S01', 'S02', 'S04'])[0]
    assert '`use` 改成 `正片`' in PAGES[3].read_text('utf-8'), '第四页没说替补怎么顶上'


@attack('sheets, play#12')
def nobody_promises_a_bigger_picture(k):
    """Page, message and template sent him to an enlarging that no command does."""
    k.film(shots=('S01',), sheets=False)
    put(k, 'S01', {'use': '封面', 'shoot.canvas': [3840, 2160]})
    said = k.no('show', 'sheets')
    assert '2752x1536' in said and '还不能' in said and '以后再放大' not in said, said
    home = SOURCE / SKILL
    mine = [*PAGES[:4], *(home / 'templates').iterdir(), *(p for n in ('01', '02', '03', '04', '05', '13') for p in (home / 'manuals').glob(f'{n}-*.md'))]
    promised = [f'{p.name}：{line.strip()[:80]}' for p in mine if p.is_file() for line in p.read_text('utf-8').splitlines() if re.search(r'以后再放大|选中.{0,4}再放大|3840|2160|4[kK]\b', line) and '1536' not in line and '还不能' not in line]
    assert not promised, promised
