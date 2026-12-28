"""分镜单到提示词的测试：数字怎么写，提示词就怎么说；单子有错，就拼不出来。

    python -I -B -X utf8 test_sheet.py            跑全部
    python -I -B -X utf8 test_sheet.py --print    把每一镜的卡和拼出来的提示词也打出来，给人读

测试项目写在 var\\cache\\sheet-test\\，真项目只读。不碰显卡。
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import sys
import traceback

ROOT = Path(__file__).resolve().parents[4]
TOOLS, TEMPLATES = ROOT / 'system/tools', ROOT / 'system/skills/live-action-mv/templates'
HOME = ROOT / 'var/cache/sheet-test'
sys.path[:0] = [str(TOOLS), str(Path(__file__).resolve().parent)]

import shots  # noqa: E402
import sheet  # noqa: E402
import side  # noqa: E402

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


# ---------- 测试项目 ----------

def write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
    return path


def picture(name: str, shade: int, size=(64, 96)) -> dict:
    """A plain grey card: enough for a reference that must not show a face."""
    file = HOME / 'refs' / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b'P6\n%d %d\n255\n' % size + bytes([shade, shade, shade]) * (size[0] * size[1]))
    return {'file': f'refs/{name}', 'sha256': hashlib.sha256(file.read_bytes()).hexdigest()}


REFS = {
    'face': {**picture('face.ppm', 90), 'role': 'face', 'covers': ['正脸'], 'eyes': '看镜头'},
    'left': {**picture('left.ppm', 110), 'role': 'side', 'covers': ['左三分', '左侧脸'], 'eyes': '看画左'},
    'body': {**picture('body.ppm', 130), 'role': 'body', 'covers': ['全身', '背面']},
    'hand': {**picture('hand.ppm', 150), 'role': 'hand', 'covers': ['手']},
}
DOWN = {**REFS['face'], 'eyes': '看下'}
SONG = {'fps': 24, 'segments': {'主歌': {'start': 0, 'frames': 700}, '副歌': {'start': 700, 'frames': 1300}}}
SHOT, LOOK, SET, CUES = (shots.read_json(TEMPLATES / f'{n}.json') for n in ('shot', 'look', 'set', 'light-cues'))


def put(base: dict, changes: dict) -> dict:
    """A copy with dotted keys replaced: {'camera.lens_mm': 120}."""
    out = copy.deepcopy(base)
    for path, value in changes.items():
        *parents, last = path.split('.')
        at = out
        for key in parents:
            at = at[key]
        at[last] = copy.deepcopy(value)
    return out


def bundle(changes=None, *, base=None, look=LOOK, stage=SET, cues=()):
    """A sheet in memory, without files."""
    shot = put(base or SHOT, changes or {})
    return sheet.Bundle(shot=shot, look=look, stage=stage, cues=list(cues), files={}, shas={})


def notes(b, refs=None) -> str:
    return '\n'.join(sheet.check(HOME, b, refs or pack())[1])


def card_lines(b, refs, old=None) -> list[str]:
    return [line for lines in sheet.card_parts(b, refs, old).values() for line in lines]


def card(b, refs=None, old=None) -> str:
    return '\n'.join(card_lines(b, refs or pack(), old))


def refuses(fn, *words) -> str:
    """A plain sentence, never another kind of exception."""
    try:
        fn()
    except ValueError as exc:
        said = str(exc)
        assert type(exc) is ValueError and re.search('[\u4e00-\u9fff]', said), repr(exc)
        assert all(w in said for w in words), (words, said)
        return said
    raise AssertionError(('没有拦住', words))


def leaves(value, path=()):
    if isinstance(value, (dict, list)) and value:
        for k, v in value.items() if isinstance(value, dict) else enumerate(value):
            yield from leaves(v, (*path, k))
    else:
        yield path, value


def swap(data, path, new):
    out = copy.deepcopy(data)
    at = out
    for key in path[:-1]:
        at = at[key]
    at[path[-1]] = new
    return out


def pack() -> dict:
    write(HOME / 'refs.json', REFS)
    write(HOME / 'song.json', SONG)
    return sheet.load_refs(HOME)


def errors(b, refs=None) -> str:
    return '\n'.join(sheet.check(HOME, b, refs or pack())[0])


def clean(b, refs=None):
    found = errors(b, refs)
    assert not found, found
    return b


# Each label with numbers that really give it.
def framed(frame: str, lens: float, distance: float, height: float, **more) -> dict:
    whole = frame in ('全身', '全景')
    out = {
        'camera.size': frame, 'camera.lens_mm': lens, 'camera.distance_m': distance, 'camera.position': '正面',
        'shoot.frame': frame, 'shoot.camera_height_m': height, 'shoot.pitch_deg': 0, 'shoot.canvas': [2752, 1536] if whole else [2048, 1152],
    }
    if not frame.startswith(('脸', '胸')):
        out |= {'shoot.identity': False, **SILENT}
    return out | more


SILENT = {
    'singing': {'on': False, 'lyric_id': None, 'closures': []}, 'action.verb': '慢慢吸一口气',
    'shoot.clip_en.sung': None, 'shoot.clip_en.mouth': None, 'shoot.zh.mouth': None,
}
NO_FACE = {'shoot.face_start': '不入画', 'shoot.eyes_start': '不入画', 'shoot.mouth_start': '不入画', 'shoot.shows': ['不入画'], 'shoot.refs': []}
BOTH = {'shoot.refs': ['face', 'body']}
SIZES = {
    '脸部': framed('脸部', 85, 0.9, 1.52),
    '胸上': framed('胸上', 85, 2.2, 1.48),
    '腰上': framed('腰上', 50, 2.0, 1.30, **BOTH),
    '膝上': framed('膝上', 50, 3.0, 1.15, **BOTH),
    '全身': framed('全身', 50, 5.0, 0.90, **BOTH),
    '全景': framed('全景', 35, 8.0, 1.60, **BOTH),
    '局部': framed('局部', 85, 1.2, 1.00, **NO_FACE),
}


# ---------- 数字 → 提示词 ----------

@case
def every_frame_size_says_its_own_numbers():
    says = {
        '脸部': ('close-up', 'the frame runs from'), '胸上': ('medium shot', 'middle of her chest up'), '腰上': ('medium shot', 'up'), '膝上': ('medium long shot', 'her knees up'),
        '全身': ('full-length shot', 'soles of her shoes'), '全景': ('wide shot', 'soles of her shoes'), '局部': ('detail close-up', 'taking in an area about 51 centimetres wide'),
    }
    for frame, changes in SIZES.items():
        b, refs = clean(bundle(changes)), pack()
        cam, shoot = b.shot['camera'], b.shot['shoot']
        still, clip = sheet.still_recipe(b, refs), sheet.clip_recipe(b, refs)
        for words in says[frame]:
            assert words in still['prompt'].lower(), (frame, words, still['prompt'])
        away = f'{cam["distance_m"]:g} metres away' if cam['distance_m'] >= 1 else f'{cam["distance_m"] * 100:.0f} centimetres away'
        for prompt in (still['prompt'], clip['prompt']):
            lenses = re.findall(r'(\d+(?:\.\d+)?) mm', prompt)
            assert set(lenses) == {f'{cam["lens_mm"]:g}'}, (frame, lenses)
            assert away in prompt, (frame, away)
        assert [still['width'], still['height']] == shoot['canvas']
        assert sheet.readback(b)[0].startswith(f'画面：{frame}')


@case
def head_share_comes_from_the_pinhole():
    for lens, distance, share in ((85, 2.2, 'two fifths'), (85, 1.76, 'half'), (100, 2.0, 'three fifths')):
        b = bundle({**SIZES['胸上'], 'camera.lens_mm': lens, 'camera.distance_m': distance})
        height = distance * 36 / lens * 9 / 16
        assert abs(sheet._geo(b)['head'] - shots.HEAD_M / height) < 1e-9
        assert f'her head takes up about {share} of the frame height'.lower() in sheet.still_recipe(b, pack())['prompt'].lower(), (lens, distance)


@case
def wrong_label_for_the_numbers_is_refused():
    assert '画面下边到她的' in errors(bundle({**SIZES['胸上'], 'camera.lens_mm': 50}))
    assert '会被切掉' in errors(bundle({**SIZES['全身'], 'camera.distance_m': 3.0}))
    assert '头顶会被切掉' in errors(bundle({**SIZES['胸上'], 'shoot.camera_height_m': 1.25}))
    assert '小画布' in errors(bundle({**SIZES['全身'], 'shoot.canvas': [2048, 1152]}))
    assert '景别两处写得不一样' in errors(bundle({'camera.size': '全身'}))


@case
def a_35_degree_sheet_is_never_straight_on():
    straight = re.compile(r'straight[- ]on|straight to the lens|frontal view|square to', re.I)
    turned = bundle({'camera.position': '在她左前 35 度', 'shoot.azimuth_deg': 35, 'jewelry_expected.右耳上耳骨银球': '遮挡'})
    body = bundle({
        'camera.position': '在她左前 35 度', 'shoot.azimuth_deg': 35, 'shoot.face_start': '左三分', 'shoot.shows': ['左三分'], 'shoot.refs': ['left'],
        'jewelry_expected.右耳上耳骨银球': '遮挡',
    })
    front = bundle()
    for b in (turned, body):
        clean(b)
        for made in (sheet.still_recipe(b, pack()), sheet.clip_recipe(b, pack())):
            assert not straight.search(made['prompt']), straight.search(made['prompt'])
            assert 'about 35 degrees round from the front of her body toward her own left side' in made['prompt']
    assert 'whole face meets the lens' in sheet.still_recipe(turned, pack())['prompt']
    assert 'three-quarter view from her own left' in sheet.still_recipe(body, pack())['prompt']
    assert straight.search(sheet.still_recipe(front, pack())['prompt'])


@case
def left_and_right_never_swap():
    for azimuth, face, near, nose, back in ((40, '左三分', 'left', 'left', '左'), (-40, '右三分', 'right', 'right', '右'), (90, '左侧脸', 'left', 'left', '左'), (-90, '右侧脸', 'right', 'right', '右')):
        b = bundle({**SILENT, 'camera.position': '侧面', 'shoot.azimuth_deg': azimuth, 'shoot.face_start': face, 'shoot.shows': [face], 'shoot.eyes_start': f'看画{back}', 'shoot.identity': False})
        text = sheet.still_recipe(b, pack())['prompt']
        assert f'her own {near}' in text and f'nose pointing toward screen {nose}' in text, text
        assert f'在她{back}' in '\n'.join(sheet.readback(b))
    assert '方位是 -35 度，在她右手边' in errors(bundle({'camera.position': '在她左前 35 度', 'shoot.azimuth_deg': -35}))


@case
def first_frame_eyes_and_mouth_are_the_sheets():
    eyes = {'看镜头': 'eyes are steady on the lens', '看画左': 'toward screen left, past the lens', '看画右': 'toward screen right, past the lens', '看下': 'lowered toward the floor', '看上': 'raised above the lens', '闭': 'eyes are closed'}
    mouths = {'闭': 'lips are softly closed', '微张': 'lips are slightly parted', '张': 'mouth is open'}
    for e, words in eyes.items():
        for m, lips in mouths.items():
            b = clean(bundle({**SILENT, 'shoot.eyes_start': e, 'shoot.mouth_start': m, 'shoot.identity': e not in ('看下', '闭')}))
            for made in (sheet.still_recipe(b, pack()), sheet.clip_recipe(b, pack())):
                assert words in made['prompt'] and lips in made['prompt'], (e, m)
                assert sum(w in made['prompt'] for w in eyes.values()) == 1, (e, m)
    assert 'Focus precisely on her eyes' not in sheet.still_recipe(bundle({**SILENT, 'shoot.eyes_start': '闭'}), pack())['prompt']


@case
def eyes_never_open_late():
    assert '首帧就要睁着眼' in errors(bundle({'shoot.eyes_start': '闭'}))
    assert '不许从闭眼睁开' in errors(bundle({'action.verb': '睁眼看镜头'}))
    assert '别再抬眼' in errors(bundle({'action.verb': '抬眼看向镜头'}))
    assert '眼珠转不到镜头上' in errors(bundle({**SILENT, 'camera.position': '侧面', 'shoot.azimuth_deg': 90, 'shoot.face_start': '左侧脸', 'shoot.shows': ['左侧脸'], 'shoot.refs': ['left'], 'shoot.identity': False}))


# ---------- 英文里不许写数字管的事 ----------

BANNED = '''camera|lens|85 mm|85mm|focal length|telephoto|wide-angle|macro|bokeh|depth of field|zooms|angle|degrees|45°|bird's-eye|top-down|view|viewpoint|seen from|
shot|close-up|closeup|full-length|full body|waist-up|head and shoulders|headshot|portrait|over the shoulder|framed|framing|frame|cropped|dolly|panning|tracking|push-in|a slow pull back|
straight-on|head-on|square to|three-quarter|in profile|profile|frontal|facing|to face|gaze|gazing|glances|stares|looks at|looking up|looks slowly toward|look away|
eyes|eye level|eye contact|eyelids|lids|blinks|winks|squinting'''


@case
def every_forbidden_word_is_caught():
    for word in (w.strip() for w in BANNED.replace('\n', '').split('|')):
        for field in ('still_en.pose', 'still_en.scene', 'still_en.light', 'still_en.detail', 'clip_en.action', 'clip_en.end', 'clip_en.mouth'):
            found = errors(bundle({f'shoot.{field}': f'She stands calmly, {word} here'}))
            assert field in found, (word, field, found)
    assert '要写英文' in errors(bundle({'shoot.still_en.pose': '她站着 standing'}))
    assert '造型单 en.hair' in errors(bundle(look=put(LOOK, {'en.hair': 'long hair in close-up'})))


@case
def ordinary_words_are_not_caught():
    for text in (
        'soft flattering frontal fill light on her face', 'light opens her eye sockets', 'her brows lift and her chin turns a few degrees', 'she turns her head toward her own right',
        'the window frame behind her', 'the corners of her mouth pull back', 'the overall look stays calm', 'a fine brown lash line', 'both door mirrors', 'she leans forward and her hair swings', 'a row of framed-free posts'.replace('framed-free', 'plain'),
    ):
        assert not shots.english_errors('x', text), shots.english_errors('x', text)


# ---------- 像不像、参考图 ----------

@case
def eye_distance_limits():
    def at(px: float) -> dict:
        return {'camera.distance_m': 0.063 * 85 / 36 * 960 / px}

    b = bundle(at(64.5))
    assert abs(sheet.eye_px(b) - 64.5) < 0.01 and abs(sheet.eye_px(b, 1920) - 129) < 0.02
    assert not [w for w in sheet.check(HOME, b, pack())[1] if '像素' in w]
    assert '不宽裕' in notes(bundle({**SIZES['腰上'], 'shoot.identity': True}))
    far = {**SIZES['膝上'], 'shoot.identity': True}
    assert '不到 40' in errors(bundle(far))
    assert not errors(bundle({**far, 'shoot.identity': False}))
    assert '认不出' in '\n'.join(sheet.readback(bundle({**far, 'shoot.identity': False})))
    side = bundle({'shoot.azimuth_deg': 45, 'shoot.face_start': '左三分'})
    assert abs(sheet.eye_px(side) / sheet.eye_px(bundle()) - 0.7071) < 1e-3, '脸偏 45 度，眼距要乘 0.71'
    assert sheet.eye_px(bundle({'shoot.face_start': '背面'})) == 0
    assert '剪影' in errors(bundle({'light.key': None, 'light.fill': None}))


@case
def a_shown_side_needs_its_reference():
    turn = {**SILENT, 'action.verb': '慢慢把脸转开', 'shoot.shows': ['正脸', '左三分'], 'shoot.clip_en.action': 'She turns her head slowly toward her own right'}
    assert '参考图里没有这一面' in errors(bundle(turn))
    assert '参考图里没有这一面' in errors(bundle({**turn, 'shoot.identity': False})), 'identity 写 false 也要有图'
    b = clean(bundle({**turn, 'shoot.refs': ['face', 'left']}))
    still, clip = sheet.still_recipe(b, pack()), sheet.clip_recipe(b, pack())
    assert [r['key'] for r in still['refs']] == ['face'], '首帧只要正脸那张，两张脸不能一起喂'
    assert [r['key'] for r in clip['refs']] == ['left']
    assert '<Picture 2> is a separate photograph of <Subject 1> and gives only her face in three-quarter view from her own left.' in clip['prompt']
    assert '<Picture 2> (reference for one side of her face): partially_preserved' in clip['prompt']
    assert sheet.clip_class(b) == '近|不唱|转' and '头会转' in '\n'.join(sheet.readback(b))
    assert '没有这几张：foot' in errors(bundle({'shoot.refs': ['face', 'foot']}))


@case
def two_references_have_two_jobs():
    b = clean(bundle({**SIZES['全身'], 'shoot.refs': ['face', 'body']}))
    still = sheet.still_recipe(b, pack())
    assert [(r['key'], r['role']) for r in still['refs']] == [('face', 'face'), ('body', 'body')]
    assert all(Path(r['path']).is_file() and len(r['sha256']) == 64 for r in still['refs'])
    assert 'same woman as in image 1' in still['prompt'] and 'Image 2 gives only her body proportions' in still['prompt']
    assert 'her face comes from image 1 alone' in still['prompt']
    assert '最多两张' in errors(bundle({**SIZES['全身'], 'shoot.refs': ['face', 'body', 'hand']}))


@case
def a_changed_or_headed_reference_is_refused():
    pack()
    write(HOME / 'refs.json', put(REFS, {'face.sha256': '0' * 64}))
    try:
        sheet.load_refs(HOME)
        raise AssertionError('换过的参考图没拦住')
    except ValueError as exc:
        assert '被换过' in str(exc)
    real = Path(__file__).resolve().parents[4] / 'assets/characters/CHR-A01/canon/CANON-HEAD-FLAT.png'  # only where a character is registered
    if real.is_file():
        headed = {**pack(), 'body': {'file': str(real), 'sha256': hashlib.sha256(real.read_bytes()).hexdigest(), 'role': 'body', 'covers': ['全身']}}
        assert '还看得见脸' in errors(bundle({**SIZES['全身'], 'shoot.refs': ['face', 'body']}), headed)


# ---------- 造型 ----------

@case
def only_what_is_in_the_frame_is_described():
    chest = sheet.still_recipe(bundle(), pack())['prompt']
    whole = sheet.still_recipe(bundle(SIZES['全身']), pack())['prompt']
    assert 'jacket' in chest and not re.search('skirt|socks|boots', chest)
    assert all(w in whole for w in ('jacket', 'skirt', 'socks', 'boots'))
    assert 'her own right ear, on screen left' in chest and 'chain' not in chest and 'both earlobes bare' in chest
    assert 'ear, on screen' not in sheet.still_recipe(bundle({'jewelry_expected.右耳上耳骨银球': '看不清'}), pack())['prompt']
    swapped = put(LOOK, {'en.jewelry': LOOK['en']['jewelry'].replace('own right ear', 'own left ear')})
    assert '左右和中文对不上' in errors(bundle(look=swapped))
    assert '一件一段' in errors(bundle(look=put(LOOK, {'en.jewelry': 'one silver stud'})))


# ---------- 改动 ----------

@case
def a_changed_lens_shows_up():
    assert sheet.diff(SHOT, put(SHOT, {'camera.lens_mm': 120}), 'S04') == ['S04 机位 镜头焦距：85 → 120']
    assert sheet.diff(SHOT, copy.deepcopy(SHOT), 'S04') == []
    assert sheet.diff(None, SHOT, 'S04') == ['S04：新写的，以前没有']


@case
def no_change_is_ever_missed():
    for data in (SHOT, LOOK, SET, CUES):
        for path, value in leaves(data):
            for new in (not value if isinstance(value, bool) else value + 1 if isinstance(value, (int, float)) else '改过', None, {'x': 1}):
                other = copy.deepcopy(data)
                at = other
                for key in path[:-1]:
                    at = at[key]
                if at[path[-1]] == new and type(at[path[-1]]) is type(new):
                    continue
                at[path[-1]] = new
                assert sheet.diff(data, other, 'X'), (path, value, new)
    gone, more = copy.deepcopy(SHOT), {**SHOT, 'new_field': {'deep': 3}}
    del gone['shoot']['pitch_deg']
    assert sheet.diff(SHOT, gone, 'S04') == ['S04 拍法 俯仰：去掉了，原来是 2']
    assert sheet.diff(SHOT, more, 'S04') == ['S04 new_field.deep：新加 3']
    assert sheet.diff({'a': True}, {'a': 1}, 'X') and sheet.diff({'a': []}, {'a': [1]}, 'X') and sheet.diff({'a': None}, {}, 'X')
    lamps = put(SET, {'lights': SET['lights'][::-1]})
    assert len(sheet.diff(SET, lamps, '舞台单')) == 1 and '灯 有哪些' in sheet.diff(SET, lamps, '舞台单')[0]


@case
def a_half_filled_sheet_gets_an_answer_not_a_crash():
    def spots(value, path=()):
        for key, item in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
            yield (*path, key)
            yield from spots(item, (*path, key))

    refs, whole = pack(), {'shot': SHOT, 'look': LOOK, 'stage': SET, 'cues': CUES}
    good = bundle(cues=CUES)
    for part, data in whole.items():
        for spot in spots(data):
            for new in ('', None, -5, [], {}, '没有'):
                other = copy.deepcopy(data)
                at = other
                for key in spot[:-1]:
                    at = at[key]
                if new == '没有':
                    del at[spot[-1]]
                else:
                    at[spot[-1]] = new
                b = sheet.Bundle(**{**whole, part: other}, files={}, shas={})
                try:
                    if not sheet.check(HOME, b, refs)[0]:
                        sheet.still_recipe(b, refs), sheet.clip_recipe(b, refs)
                    sheet.readback(b)
                    lines = card_lines(b, refs, good) + card_lines(good, refs, b)
                    assert lines and all(isinstance(x, str) and x.strip() for x in lines)
                except Exception as exc:
                    raise AssertionError((part, spot, new)) from exc


# ---------- 控制图 ----------

@case
def a_control_map_from_another_camera_is_refused():
    map_ = picture('depth.ppm', 40)
    card = HOME / 'refs/depth.camera.json'
    card.unlink(missing_ok=True)
    b = bundle({'shoot.control': {'kind': 'depth', **map_, 'source_sha256': '1' * 64, **EARLY}})
    assert '旁边没有 depth.camera.json' in errors(b)
    right = {'lens_mm': 85, 'distance_m': 2.2, 'camera_height_m': 1.55, 'azimuth_deg': 0, 'pitch_deg': 2}
    write(card, right)
    clean(b)
    # When it lets go decides whether her face is hers or the dummy's, so the sheet has to say it.
    for key in ('gain', 'full_until', 'fade_until'):
        assert '没有脸的假人' in errors(bundle({'shoot.control': {k: v for k, v in b.shot['shoot']['control'].items() if k != key}})), key
    assert '没有脸的假人' in errors(put_control(b, full_until=0.001, fade_until=0))
    assert '放手' in notes(put_control(b, full_until=0.6, fade_until=0.3)) and '放手' not in notes(b)
    assert '假人' not in errors(put_control(b, kind='pose', full_until=0.001, fade_until=0)), '骨架图没有脸可抄'
    assert '全力' in errors(put_control(b, full_until=0.5, fade_until=0.6))
    assert sheet.still_recipe(b, pack())['control']['file'] == 'refs/depth.ppm'
    for key, name in (('lens_mm', '焦距'), ('distance_m', '距离'), ('camera_height_m', '机高'), ('azimuth_deg', '方位'), ('pitch_deg', '俯仰')):
        write(card, {**right, key: right[key] + 3})
        assert f'控制图的{name}是' in errors(b), key
        write(card, {k: v for k, v in right.items() if k != key})
        assert f'没写{name}' in errors(b), key
    write(card, right)
    assert '被换过' in errors(put_control(b, sha256='2' * 64))


EARLY = {'gain': 0.5, 'full_until': 0.85, 'fade_until': 0.55}


def put_control(b, **changes):
    return bundle({'shoot.control': {**b.shot['shoot']['control'], **changes}})


# ---------- 视频参数、分类、旧单子 ----------

@case
def recipe_tiers_match_lmv():
    import lmv
    for tier, (profile, mode) in sheet.TIERS.items():
        made = sheet.clip_recipe(bundle({'recipe': tier}), pack())
        assert (made['profile'], made['mode']) == (profile, mode)
        lmv.recipe(profile, mode, 'off')
    made = sheet.clip_recipe(bundle({'time.edit_in_frame': 439}), pack())
    assert (made['start'], made['frames']) == (425, 107)
    for tier in ('T0', 'T5', 'T6'):
        assert '改成 T1 到 T4' in errors(bundle({'recipe': tier}))


@case
def compiled_clips_pass_the_audio_style_check():
    import lmv
    sung, quiet = sheet.clip_recipe(bundle(), pack())['prompt'], sheet.clip_recipe(bundle(SILENT), pack())['prompt']
    assert lmv.validate_audio_prompt_style(sung)[0] == 'c'
    assert f'<d>{SHOT["shoot"]["clip_en"]["sung"]}</d>' in sung
    assert lmv.validate_audio_prompt_style(quiet)[0] in ('b', 'legacy') and '(S1)' not in quiet and '<d>' not in quiet
    assert '要写语言加原词' in errors(bundle({'shoot.clip_en.sung': 'M.X. Two'})) and '要写嘴型' in errors(bundle({'shoot.clip_en.mouth': None}))
    assert '不唱' in errors(bundle({**SILENT, 'shoot.clip_en.sung': '[English] Hey'}))


@case
def camera_moves_and_light_changes():
    moves = {k: sheet.clip_recipe(bundle({'camera.move': k}), pack())['prompt'] for k in shots.CAMERA_MOVES}
    for move, prompt in moves.items():
        assert [m for m, words in shots.CAMERA_MOVES.items() if words in prompt] == [move]
    assert '程序不认识' in errors(bundle({'camera.move': '甩镜头'}))
    cue = {**CUES[0], 'frame': SHOT['time']['edit_in_frame'] + 20}
    lit = bundle(cues=[cue])
    assert 'keep the same position, brightness' in sheet.clip_recipe(lit, pack())['prompt'], '换灯归后期，拍的时候灯不变'
    assert any('要换灯' in w for w in sheet.check(HOME, lit, pack())[1])


@case
def classes_follow_the_frame():
    want = {'脸部': '近', '胸上': '近', '腰上': '中', '膝上': '中', '全身': '全', '全景': '全', '局部': '物'}
    assert {f: sheet.still_class(bundle(c)) for f, c in SIZES.items()} == want
    assert sheet.clip_class(bundle()) == '近|唱|不转'
    assert sheet.still_class(bundle({'shoot.face_start': '背面', 'shoot.shows': ['背面']})) == '物'


PLAN = {'layout': {'sheets': 'plan/shots', 'looks': 'plan/looks', 'stage': 'plan/stage'}}


def content(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def fresh_plan() -> None:
    """The template film on disk, with only S03."""
    shutil.rmtree(HOME / 'plan', ignore_errors=True)
    write(HOME / 'plan/shots/S03/shot.json', SHOT)
    write(HOME / 'plan/looks/LOOK-02.json', LOOK)
    write(HOME / 'plan/stage/SET-01.json', SET)
    write(HOME / 'plan/stage/light-cues.json', CUES)
    write(HOME / 'flow.json', PLAN)


@case
def files_layout_and_old_sheets():
    fresh_plan()
    old = {k: v for k, v in SHOT.items() if k != 'shoot'}
    write(HOME / 'plan/shots/S09/shot.json', {**old, 'id': 'S09'})
    refs = pack()
    assert sheet.shot_ids(HOME) == ['S03', 'S09']
    b = sheet.load(HOME, 'S03')
    assert set(b.shas) == set(b.files) == {'shot', 'look', 'stage', 'lights'}
    assert [b.shas[k] for k in ('shot', 'look', 'stage', 'lights')] == [content(x) for x in (SHOT, LOOK, SET, CUES)]
    assert not errors(b), errors(b)
    before = sheet.load(HOME, 'S09')
    assert shots.validate_shot_data(before.shot)['ok'] and '还没有 shoot 组' in errors(before)
    assert len(sheet.readback(before)) == 1 and sheet.still_class(before) == ''
    del b.shot['shoot']['eyes_start']
    assert "'eyes_start'" in errors(b) and len(sheet.readback(b)) == 1
    write(HOME / 'flow.json', {'layout': {'sheets': '../../../..'}})
    try:
        sheet.layout(HOME)
        raise AssertionError('跑出项目的位置没拦住')
    except ValueError:
        write(HOME / 'flow.json', PLAN)


# ---------- 指纹跟着内容走 ----------

SAVES = {
    'BOM': lambda raw, data: b'\xef\xbb\xbf' + raw,
    '换行': lambda raw, data: raw.replace(b'\n', b'\r\n') + b'\r\n\n',
    '缩进': lambda raw, data: json.dumps(data, ensure_ascii=False).encode(),
    '键的顺序': lambda raw, data: json.dumps(dict(reversed(data.items())) if isinstance(data, dict) else data, ensure_ascii=True, indent=1).encode(),
}


@case
def digests_follow_the_content():
    fresh_plan()
    first = sheet.load(HOME, 'S03')
    for key, file in first.files.items():
        raw = file.read_bytes()
        for how, save in SAVES.items():
            file.write_bytes(save(raw, json.loads(raw)))
            again = sheet.load(HOME, 'S03')
            assert again.shas == first.shas, (key, how)
            assert card_lines(again, pack(), first)[0] == '和上次点头的一样', (key, how)
        file.write_bytes(raw)
    file = first.files['shot']
    file.write_bytes(file.read_bytes().replace(b'"lens_mm": 85', b'"lens_mm": 85.0'))
    assert sheet.load(HOME, 'S03').shas == first.shas, '85 和 85.0 是同一个数'
    write(file, put(SHOT, {'camera.lens_mm': 86}))
    assert {k for k, v in sheet.load(HOME, 'S03').shas.items() if v != first.shas[k]} == {'shot'}


@case
def only_the_cues_of_this_shot_count():
    fresh_plan()
    lights, first = HOME / 'plan/stage/light-cues.json', SHOT['time']['edit_in_frame'] - SHOT['time']['head']
    last = first + SHOT['time']['gen_frames'] - 1

    def at(*frames):
        write(lights, [{**CUES[0], 'frame': f, 'section': f'第 {f} 帧'} for f in frames])
        b = sheet.load(HOME, 'S03')
        assert set(b.shas) == {'shot', 'look', 'stage', 'lights'} and b.shas['lights'] == content(b.cues)
        return [c['frame'] for c in b.cues], b

    # 拍第一帧时管着的那条，加上拍完以前换的；更早的、更晚的都不算
    assert at(0, 100, first - 5, first + 1, last, last + 1, 9000)[0] == [first - 5, first + 1, last]
    assert at(0, first, first, first + 9)[0] == [first, first, first + 9]
    assert at(last + 1)[0] == []
    one, two = at(100, first + 3)[1], at(3, 100, first + 3, 7777)[1]
    assert one.shas == two.shas and card_lines(two, pack(), one)[0] == '和上次点头的一样', '别的镜换灯，这一镜不变'
    lights.unlink()
    gone = sheet.load(HOME, 'S03')
    assert gone.cues == [] and gone.shas['lights'] == content([]) and 'lights' not in gone.files and not errors(gone)
    assert at(last + 1)[1].shas == gone.shas, '没有灯光表和没有一条碰到它，是一回事'
    said = card(gone, old=one)
    assert '灯光表：去掉了' in said and '一样' not in said, said
    write(lights, {'frame': 3})
    assert '灯光表' in errors(sheet.load(HOME, 'S03'))
    write(lights, [{**CUES[0], 'frame': '开头'}])
    assert '灯光表' in errors(sheet.load(HOME, 'S03'))


# ---------- 点头绑什么，卡上就写什么 ----------

FULL = put(SHOT, {
    'camera.post_move': {'k_from': 1.0, 'k_to': 1.06, 'deg_from': 0.5, 'deg_to': 1.5, 'dx_from': 2, 'dx_to': 3, 'dy_from': 4, 'dy_to': 5},
    'shoot.control': {'kind': 'depth', 'file': 'refs/depth.ppm', 'sha256': '1' * 64, 'source_sha256': '2' * 64, 'gain': 0.8, 'full_until': 0.3, 'fade_until': 0.1},
    'shoot.shows': ['正脸', '左三分'], 'shoot.refs': ['face', 'left'],
    'props': ['一把黑伞', {'id': 'PROP-MIC', 'what': '银色话筒', 'size_m': [0.2, 0.05], 'held': True}], 'post.screen': 'LED-1', 'post.track': '话筒', 'use': '替补',
    'camera.eye_px_expected': 129.8,  # from older sheets: nobody writes it any more, and what is written is not used
})
FULL_STAGE = put(SET, {'people': [{**SET['people'][0], 'eye_height_m': 1.6}]})
FULL_CUES = [CUES[0], {**CUES[0], 'frame': 1230, 'flash': True}]


@case
def every_leaf_is_on_the_card_or_has_a_reason():
    refs, off = pack(), set()
    whole = {'shot': FULL, 'look': put(LOOK, {'approved': {'by': '用户'}}), 'stage': FULL_STAGE, 'cues': FULL_CUES}
    made = sheet.Bundle(**whole, files={}, shas={})
    assert not sheet._broken(made), sheet._broken(made)
    base = card_lines(made, refs, None)
    engines = sheet.still_recipe(made, refs), sheet.clip_recipe(made, refs)
    choices = ['正片', '正脸', '左三分', '右三分', '背面', '不入画', '看下', '闭', '张', '脸部', 'pose', 'release', 'T3', '遮挡', '3' * 64, 'refs/pose.ppm', 'left', 'face', 'LOOK-9', 'SET-9', 'S77']
    for part, data in whole.items():
        for path, value in leaves(data):
            guesses = [not value] if isinstance(value, bool) else [value + 1, value - 1, value / 2] if isinstance(value, (int, float)) else [] if value is None else [f'{value}改', f'{value} and more', *choices]
            for new in [*guesses, '有了', 4300]:
                if new == value:
                    continue
                b = sheet.Bundle(**{**whole, part: swap(data, path, new)}, files={}, shas={})
                if not sheet._broken(b):
                    break
            else:
                raise AssertionError(('没试出别的合法值', part, path))
            name = '.'.join(map(str, (part, *path)))
            name = next((k for k in sheet.OFF_CARD if name == k or name.startswith(k + '.')), name)
            if name in sheet.OFF_CARD:
                off.add(name)
                assert (sheet.still_recipe(b, refs), sheet.clip_recipe(b, refs)) == engines, f'{name} 进了提示词，不能不写在卡上'
            else:
                assert card_lines(b, refs, None) != base, f'{name} 改了，卡上看不出来：{value!r} → {new!r}'
            assert '一样' not in card_lines(b, refs, made)[0], name
    assert all(re.search('[\u4e00-\u9fff]{4}', why) for why in sheet.OFF_CARD.values()) and len(sheet.OFF_CARD) <= 10
    assert set(sheet.OFF_CARD) == off, set(sheet.OFF_CARD) ^ off
    for key in ('shot.jewelry_expected', 'stage.materials', 'cues'):
        assert key not in sheet.OFF_CARD
    # 参考图包也写在卡上
    for key, new in (('role', 'side'), ('covers', ['正脸', '右三分']), ('note', '换了说法'), ('eyes', '看下'), ('sha256', '9' * 64), ('file', 'x/other.png')):
        assert card_lines(made, put(refs, {f'face.{key}': new}), None) != base, key


@case
def the_card_says_what_the_engines_get():
    b = bundle(cues=CUES)
    said = card(b)
    assert all(line in said for line in sheet.readback(b))
    for group in ('still_en', 'clip_en'):
        for key, en in SHOT['shoot'][group].items():
            line = next((x for x in said.splitlines() if en in x), None)
            assert line, (key, '英文不在卡上')
            assert key == 'sung' or SHOT['shoot']['zh'][key] in line, (key, '中文不在英文旁边')
    for key, en in LOOK['en'].items():
        assert any(en in x and LOOK['zh'][key] in x for x in said.splitlines()), key
    for words in ('没有控制图', '画左上 45 度，硬，3200 K', '画右大柔光', '后上方冷白', 'WALL', '只在光束里', '真黑', '深蓝', '品红', '右耳上耳骨银球', '道具：无', '16 步', '第 1200 帧'):
        assert words in said, words
    assert '控制图' in card(bundle({'shoot.control': FULL['shoot']['control']})) and '深度图' in card(bundle({'shoot.control': FULL['shoot']['control']}))
    assert '主光：没有' in card(bundle({'light.key': None}))
    turn = card(sheet.Bundle(shot=FULL, look=LOOK, stage=SET, cues=[], files={}, shas={}))
    assert re.search('参考图 face：.*定妆图.*脸', turn) and re.search('参考图 left：.*视频.*左三分', turn), turn
    assert '参考图包里没有' in card(bundle({'shoot.refs': ['face', 'nobody']}))
    assert re.search('参考图 body：.*用不上', card(bundle({'shoot.refs': ['face']}, base=put(SHOT, {'shoot.refs': ['face', 'body']})))) is None
    parts = sheet.card_parts(b, pack())
    assert [x for lines in parts.values() for x in lines] == card_lines(b, pack(), None) and {'造型', '舞台'} <= set(parts), '造型、舞台可以全片只印一次'


@case
def the_same_only_when_all_four_are():
    one = bundle(cues=CUES)
    assert card_lines(copy.deepcopy(one), pack(), one)[0] == '和上次点头的一样'
    red = put(LOOK, {'en.garment': LOOK['en']['garment'].replace('dark-green', 'scarlet')})
    said = card(bundle(cues=CUES, look=red), old=one)
    assert re.search('dark-green.*→.*scarlet', said) and '和上次点头的一样' not in said and '分镜单、舞台单、灯光表没改' in said, said
    assert '中文没跟着改' in said, '英文改了，中文没动，要提醒'
    for other in (bundle(cues=[]), bundle({'version': 2}, cues=CUES), bundle(cues=CUES, stage=put(SET, {'dirt': '没有烟'})), bundle({'camera.lens_mm': 86}, cues=CUES)):
        assert '和上次点头的一样' not in card(other, old=one)
    assert '灯光表：以前没有' in card(one, old=bundle())
    assert '分镜单 机位 镜头焦距：85 → 86' in card(bundle({'camera.lens_mm': 86}, cues=CUES), old=one)
    assert '和上次点头的一样' not in card(one), '没有上一版，不能说一样'
    old_kind = sheet.Bundle(shot={k: v for k, v in SHOT.items() if k != 'shoot'}, look={k: v for k, v in LOOK.items() if k not in ('en', 'zh')}, stage=SET, cues=CUES, files={}, shas={})
    assert '拍法' in card(one, old=old_kind)


# ---------- 中文意思 ----------

@case
def every_english_text_has_its_chinese():
    for key in ('pose', 'scene', 'light', 'detail', 'action', 'end', 'mouth'):
        less = {k: v for k, v in SHOT['shoot']['zh'].items() if k != key}
        assert key in errors(bundle({'shoot.zh': less})), key
        for bad in ('She stands', '待补', '同上', '中文', '略', '这里写中文意思', '占位占位占位占位', '站'):
            assert f'zh.{key}' in errors(bundle({f'shoot.zh.{key}': bad})), (key, bad)
    assert 'zh' in errors(bundle(base={**SHOT, 'shoot': {k: v for k, v in SHOT['shoot'].items() if k != 'zh'}}))
    assert '太长' in errors(bundle({'shoot.zh.detail': '厚实的墨绿呢料看得出深褶，' * 30}))
    light = SHOT['shoot']['zh']['light']
    assert '3200' in errors(bundle({'shoot.zh.light': light.replace('3200', '4300')}))
    assert '6500' in errors(bundle({'shoot.zh.light': light.replace('6500 K 的', '')}))
    warm = clean(bundle({'shoot.still_en.light': 'One soft warm lamp to her left, real black behind her.'}))
    assert '英文里没有的数字：3200、6500' in notes(warm), '中文说得比英文多，也要提醒'
    clean(bundle({'shoot.zh.scene': '这里放着一把椅子，她等待定格，身后大约 4 米是一面哑光白墙，灯条是品红'}))
    clean(bundle({'shoot.still_en.detail': 'The jacket falls in 4 deep folds', 'shoot.zh.detail': '外套落下来有４道深褶'}))
    pose = {'shoot.still_en.pose': 'Her left hand rests on the rail, shoulders low'}
    assert '左右' in errors(bundle({**pose, 'shoot.zh.pose': '右手搭在栏杆上，肩膀放低'}))
    clean(bundle({**pose, 'shoot.zh.pose': '左手搭在栏杆上，肩膀放低'}))
    for key in LOOK['zh']:
        assert 'zh' in errors(bundle(look=put(LOOK, {'zh': {k: v for k, v in LOOK['zh'].items() if k != key}}))), key
        assert f'zh.{key}' in errors(bundle(look=put(LOOK, {f'zh.{key}': 'the same in English'}))), key
    assert 'zh' in errors(bundle(look={k: v for k, v in LOOK.items() if k != 'zh'}))
    bare = put(LOOK, {'fixed_jewelry': [], 'en.jewelry': '', 'zh.jewelry': ''})
    clean(bundle({'jewelry_expected': {}}, look=bare))
    assert shots.validate_look_data({k: v for k, v in LOOK.items() if k not in ('en', 'zh')})['ok'], '还没写英文的旧造型单照样能查'


# ---------- 参考图看画面，不看承诺 ----------

@case
def the_frame_decides_which_pictures_are_needed():
    for frame in ('腰上', '膝上', '全身', '全景'):
        assert '身材' in errors(bundle({**SIZES[frame], 'shoot.refs': ['face']})), frame
        clean(bundle(SIZES[frame]))
    dark = {'light.key': None, 'light.fill': None, 'shoot.identity': False, **RIM_ONLY}
    assert '身材' in errors(bundle({**SIZES['全身'], **dark, 'shoot.refs': ['face']})), '剪影也看得出身材'

    close = SIZES['局部']
    hand = {'shoot.still_en.pose': 'Her right hand rests on the car roof, fingers slightly spread', 'shoot.zh.pose': '右手搭在车顶上，手指微微张开'}
    ring = {'jewelry_expected.右手无名指银素圈': '看得见'}
    for shown in (hand, ring, {'action.verb': '手指收拢'}, {'camera.size': '手部特写'}):
        assert '手的参考图' in errors(bundle({**close, **shown})), shown
        clean(bundle({**close, **shown, 'shoot.refs': ['hand']}))
    clean(bundle({**close, 'shoot.still_en.pose': 'Her black boots stand flat on the wet floor', 'shoot.zh.pose': '黑靴子踩平在湿地面上'}))

    back = {**SILENT, 'camera.position': '正后方', 'shoot.azimuth_deg': 180, 'shoot.face_start': '背面', 'shoot.eyes_start': '不入画', 'shoot.mouth_start': '不入画', 'shoot.shows': ['背面'],
            'jewelry_expected.右耳上耳骨银球': '看不清'}
    for identity in (True, False):
        assert '背面' in errors(bundle({**back, 'shoot.identity': identity, 'shoot.refs': ['face']})), identity
    clean(bundle({**back, 'shoot.identity': False, 'shoot.refs': ['face', 'body']}))
    clean(bundle({**back, **dark, 'shoot.refs': ['face']}))
    b = bundle({**back, 'shoot.identity': False, 'camera.position': '侧面', 'shoot.azimuth_deg': 90, 'shoot.face_start': '左侧脸', 'shoot.eyes_start': '看画左', 'shoot.mouth_start': '闭',
                'shoot.shows': ['左侧脸', '背面'], 'shoot.refs': ['left', 'body'], 'action.verb': '转身'})
    clean(b)
    made = sheet.clip_recipe(b, pack())
    assert [r['key'] for r in made['refs']] == ['body'] and 'the back of her body' in made['prompt']
    assert '自己编' not in notes(b)


RIM_ONLY = {
    'shoot.still_en.light': 'One lightbox far behind her is the only lamp. It traces a thin warm rim along her hair, her neck and her shoulders, while her face and the front of her body sink into deep shadow',
    'shoot.zh.light': '只有身后很远一盏灯箱。它给头发、脖子和肩膀勾一道细暖边，脸和身体正面都沉进深影',
}


# ---------- 动作和 shows 要对得上 ----------

TURNS = '''She turns her head far to her left, holds, then turns back|She slowly twists toward the window|She spins once on her heel|A quick spin carries her round|She swings her head to the beat|
Her head whips to the side|She smiles back over her right shoulder|She adjusts her ring and turns|She turns a full circle|Her upper body rotates|Her face drifts slowly away|The turn eases out softly|
She pivots on one foot|She steps in, turning toward the car|With one hand on the rail she turns|She turns her body to the wall|She turns the other way|She whirls and stops|
Her shoulders turn and her hair follows|Slowly, her head turning, she walks on|A half turn brings her round|Her body has turned from the wall|She tosses her head once|She turns back|The coat opens as she twirls'''.replace('\n', '').split('|')
STILL_FACING = '''Her palm turns up|She turns her wrist slowly|She turns the key in the lock|Her ponytail swings and turns|She twists a lock of hair around one finger|Her fingers tap in turn on the rail|
The light on the wall turns gold|Her chin turns a few degrees|She stands without turning her head|The coat hem swings out|A ring spins on the table|She breathes in and her shoulders settle|
Her hair falls back over her shoulder|A record spins behind her on the turntable|Her breath returns|
She turns up her collar|The wheel turns slowly behind her|Her cheeks turn pink|She twists the ring on her finger|Her hips swivel to the beat|The last of the light turns to dusk|She lifts the glass and turns it in the light|With a sharp turn of her wrist she opens the fan'''.replace('\n', '').split('|')
TURNS_ZH = ['回头', '慢慢转头', '转头跟着膜看', '缓缓别开脸', '回头到侧脸', '转肩回眸', '甩头离开', '转身就走', '把脸转开', '头慢慢往左转', '侧过脸', '原地转圈', '扭过头', '背过身去', '身体转向窗户', '摇头', '慢慢转过来', '边走边转', '扶着车门转过来', '回过头笑']
STILL_ZH = ['对镜头唱', '站定低头', '转动手腕', '手掌转向上', '不转头，只吸气', '没有转身', '身后灯光转暗', '头转几度', '甩头发', '往前走', '指尖沿车窗上沿滑过', '目光不动，站着呼吸', '唱到转音时抬手', '唱片在身后慢慢转', '目光转向窗外', '站在转角', '拿着话筒婉转地唱', '转动着戒指', '眼睛转向左边', '镜头转到她背后']


@case
def a_turn_must_be_declared():
    for text in TURNS:
        for key in ('action', 'end'):
            assert 'shows 里只有正脸' in errors(bundle({f'shoot.clip_en.{key}': text})), (key, text)
    for text in STILL_FACING:
        assert 'shows' not in errors(bundle({'shoot.clip_en.action': text})), (text, errors(bundle({'shoot.clip_en.action': text})))
    for verb in TURNS_ZH:
        assert 'shows 里只有正脸' in errors(bundle({'action.verb': verb})), verb
        assert 'shows 里只有正脸' in errors(bundle({'shoot.zh.action': f'她吸一口气，然后{verb}，肩膀落下，站在那里不再往前走'})), verb
    for verb in STILL_ZH:
        assert 'shows' not in errors(bundle({'action.verb': verb})), (verb, errors(bundle({'action.verb': verb})))
    b = bundle({**SILENT, 'action.verb': '回头', 'shoot.clip_en.action': TURNS[0], 'shoot.shows': ['正脸', '左三分'], 'shoot.refs': ['face', 'left']})
    clean(b)
    assert 'shows' not in errors(bundle({**SIZES['局部'], 'action.verb': '转身', 'shoot.clip_en.action': 'Her boots turn and stop'})), '只拍局部，脸本来就不在'
    assert '没写头或者身体怎么转' in notes(bundle({'shoot.shows': ['正脸', '左三分'], 'shoot.refs': ['face', 'left']}))


@case
def likeness_is_judged_by_the_side_that_shows_her_best():
    start = {**SILENT, 'action.verb': '转头看镜头', 'shoot.clip_en.action': 'She turns her head until her whole face meets us', 'shoot.identity': True, 'jewelry_expected.右耳上耳骨银球': '遮挡'}
    side = {**start, 'camera.position': '在她左手边', 'shoot.azimuth_deg': 90, 'shoot.face_start': '左侧脸', 'shoot.eyes_start': '看画左', 'shoot.shows': ['左侧脸', '正脸'], 'shoot.refs': ['left', 'face']}
    b = clean(bundle(side))
    assert sheet.eye_px(b) < 1 and shots.best_eye_px(b.shot, 960) > 64
    said = '\n'.join(sheet.readback(b))
    assert '认得出是她' in said and '认不出' not in said and f'{shots.best_eye_px(b.shot, 960):.0f} 像素' in said, said
    assert '不到 40' in errors(bundle({**side, 'shoot.shows': ['左侧脸', '左三分'], 'camera.distance_m': 3.4, 'shoot.refs': ['left']}))
    assert '脸太小' not in '\n'.join(sheet.readback(bundle({**side, 'shoot.identity': False})))


@case
def lowered_eyes_need_their_own_picture():
    down = {**SILENT, 'shoot.eyes_start': '看下'}
    fix = '首帧改成看镜头，或者补一张眼睛往下看的参考图'
    assert fix in errors(bundle(down))
    assert '首帧改成看镜头，或者补一张闭着眼的参考图' in errors(bundle({**down, 'shoot.eyes_start': '闭'}))
    clean(bundle({**down, 'shoot.identity': False}))
    clean(bundle({**down, **{k: v for k, v in SIZES['腰上'].items() if k != 'shoot.identity'}, 'shoot.identity': True}))
    for change, fits in (({'eyes': '看下'}, True), ({'eyes': '看下', 'note': '看镜头'}, True), ({'note': '低头，眼睛往下看'}, False), ({'eyes': '闭'}, False)):
        refs = put(pack(), {f'face.{k}': v for k, v in change.items()})
        assert (fix not in errors(bundle(down), refs)) == fits, change
    two = {**pack(), 'low': {**pack()['face'], 'eyes': '看下'}}
    b = clean(bundle({**down, 'shoot.refs': ['face', 'low']}), two)
    assert [r['key'] for r in sheet.still_recipe(b, two)['refs']] == ['low'], '首帧往下看，就照往下看的那张画'
    swapped = put(two, {'face.note': '眼睛往下看，垂眼', 'low.note': '看镜头'})
    assert sheet.still_recipe(b, swapped) == sheet.still_recipe(b, two), '备注是给人看的，不许拿它挑图'
    for key in ('face', 'left'):
        write(HOME / 'refs.json', {**REFS, key: {k: v for k, v in REFS[key].items() if k != 'eyes'} | {'note': '看镜头'}})
        refuses(lambda: sheet.load_refs(HOME), key, '眼睛')
    write(HOME / 'refs.json', {**REFS, 'low': DOWN})
    assert 'low' in sheet.load_refs(HOME)

    lifts = [{'action.verb': '慢慢抬眼看镜头'}, {'action.verb': '抬头对镜头笑'}, {'shoot.clip_en.action': 'She takes a slow breath and her lashes lift'}, {'shoot.clip_en.end': 'She raises her head and holds'}]
    for lift in lifts:
        assert '首帧的眼睛却是' in errors(bundle({**down, **lift}), two), lift
        assert '首帧的眼睛却是' in notes(bundle({**down, **lift, 'shoot.identity': False})), lift
    assert '首帧的眼睛却是' not in errors(bundle({**down, 'action.verb': '站定低头闭眼'}))
    half = bundle({**SILENT, **framed('脸部', 135, 0.9, 1.60), 'shoot.mouth_start': '不入画'})
    clean(half)
    assert '只有半张脸' in notes(half) and '只有半张脸' not in notes(bundle({**half_off(half)}))


def half_off(b) -> dict:
    return {**SILENT, **framed('脸部', 135, 0.9, 1.60), 'shoot.mouth_start': '不入画', 'shoot.identity': False}


@case
def a_silhouette_has_no_light_on_her_front():
    dark = {**SILENT, 'light.key': None, 'light.fill': None, 'shoot.identity': False}
    b = clean(bundle({**dark, **RIM_ONLY}))
    assert '剪影，认不出是不是她' in '\n'.join(sheet.readback(b))
    assert 'silhouette' in sheet.still_recipe(b, pack())['prompt'] and 'silhouette' in sheet.clip_recipe(b, pack())['prompt']
    assert 'silhouette' not in sheet.still_recipe(bundle(), pack())['prompt']
    for text in (
        SHOT['shoot']['still_en']['light'], 'A warm strip light lights her face fully', 'Soft flattering frontal fill light', 'A thin rim on her hair, and a soft glow keeps her face readable', 'A key light from the upper left',
        'A low glow lifts the underside of her jaw', 'Window light washes over her cheeks', 'Light from the front opens her features', 'Two small catchlights sit in the dark', 'Lightning brightens the front of her body',
    ):
        for key in ('still_en.light', 'still_en.detail', 'clip_en.action', 'clip_en.end'):
            assert '剪影' in errors(bundle({**dark, **RIM_ONLY, f'shoot.{key}': text})), (key, text)
    for text in (
        'Her face stays in deep shadow and only the rim light draws her outline', 'The lightbox behind her glows an even warm white', 'She is a near silhouette with a clean readable outline', 'A few loose hairs drift in the rim light',
        'A thin rim runs along her jaw and shoulder', 'No light falls on her face', 'Only the outline of her face is visible', 'A light breath lifts her chest', 'Her brows lift and her chin sinks slightly',
    ):
        assert '剪影' not in errors(bundle({**dark, **RIM_ONLY, 'shoot.still_en.detail': text})), text
    assert '主光和补光都没有' in errors(bundle({**dark, 'shoot.identity': True, **RIM_ONLY}))


# ---------- 占位的话 ----------

@case
def a_placeholder_is_not_a_line():
    for text in (
        '[Korean] 이 줄에 확정된 가사 원문을 그대로 적는다.', '[Korean] 여기에 가사를 적으세요', '[Chinese] 这里写原词', '[Chinese] 歌词待定', '[English] Lyrics go here', '[English] Your lyric here', '[English] TODO later',
        '[English] placeholder', '[Korean] Knock on the door', '[English] 밤마다', '[Japanese] 문을 두드려', '[Chinese] la la la', '[Klingon] nuq neH', '[English] ...', '[Korean] <d>밤마다</d>', '[Korean] 밤마다\n푸른 문을',
    ):
        assert 'sung' in errors(bundle({'shoot.clip_en.sung': text})), text
    for text in ('[Korean] 너에게 편지를 적는다', '[Korean] 오늘 밤 baby 문을 열어', '[English] M.X. Two', '[English] Words fall down', '[Chinese] 我把歌词唱给你听', '[Japanese] 夜のドアをノックする', '[Spanish] Abre la puerta', '[English] Oh... stay', '[Chinese] 这里放着我的心'):
        assert 'sung' not in errors(bundle({'shoot.clip_en.sung': text})), (text, errors(bundle({'shoot.clip_en.sung': text})))
    for key in ('still_en.pose', 'still_en.scene', 'clip_en.action'):
        for text in ('TODO', 'to be written later, placeholder', '[pose of the shot]', 'standing', 'She stands\n\nsummary: calm', 'She stands <Picture 2> calm'):
            assert key in errors(bundle({f'shoot.{key}': text})), (key, text)


@case
def a_leftover_example_is_not_a_sheet():
    assert sheet.EXAMPLE in SHOT['why'] and any(sheet.EXAMPLE in x for x in LOOK['used_in']), '模板自己要写明是样例'
    plain = {'why': '副歌第一句，她第一次正面看观众', 'id': 'S07'}
    mine = {
        'shoot.still_en': {'pose': 'She sits low on a wooden crate', 'scene': 'An empty bus stop in the rain', 'light': 'One cold tube light overhead', 'detail': 'Rain beads on the sleeves'},
        'shoot.clip_en': {'action': 'She breathes out and her shoulders sink', 'end': 'Her breath fades in the cold air', 'sung': '[Korean] 마지막 버스는 떠났어', 'mouth': 'Her lips press together on the first sound and open wide after it'},
        'shoot.zh': {'pose': '她低低坐在木箱上', 'scene': '雨里空空的公交站', 'light': '头顶一根冷色灯管', 'detail': '袖子上挂着雨珠', 'action': '她呼出一口气，肩膀沉下去', 'end': '呼出的白气在冷空气里散开', 'mouth': '第一个音双唇合上，随后张大'},
    }
    worn = put(LOOK, {'used_in': ['副歌'], 'en.garment': 'a long grey raincoat; black trousers; brown leather boots', 'zh.garment': '灰色长雨衣，黑长裤，棕色皮靴'})
    done = clean(bundle({**plain, **mine}, look=worn))
    assert '样例' not in notes(done) and '样例' not in card(done), '填完的单子干干净净'
    # 妆、发、固定配饰每部片都一样，可以照抄
    assert worn['en']['hair'] == LOOK['en']['hair']
    for key in ('still_en.pose', 'still_en.light', 'clip_en.sung', 'clip_en.end', 'zh.scene', 'zh.action'):
        group, name = key.split('.')
        left = f'  {SHOT["shoot"][group][name]} '
        assert '模板' in errors(bundle({**plain, **mine, f'shoot.{key}': left}, look=worn)), key
    assert '模板' in errors(bundle({**plain, **mine}, look=put(worn, {'en.garment': LOOK['en']['garment']})))
    assert '模板' in errors(bundle({**plain, 'id': 'S03'}, look=worn)), '编号和模板一样也不放过'
    # 整句留着，只加几个字，还是模板；每格都加同一句长的也一样。改成自己的话就行，哪怕姿势差不多
    for key in ('still_en.pose', 'still_en.light', 'clip_en.sung', 'clip_en.end', 'zh.scene', 'zh.action'):
        group, name = key.split('.')
        text = SHOT['shoot'][group][name]
        few = {'still_en': ', filmed for this film', 'clip_en': ' filmed tonight', 'zh': '，照这部片拍'}[group]
        for cheat in (text + few, few.strip(' ,，') + ' ' + text, text.upper(), text.replace(' ', '  ')):
            assert '模板' in errors(bundle({**plain, **mine, f'shoot.{key}': cheat}, look=worn)), (key, cheat)
    long = ' and this whole picture was planned and lit and filmed with patience and care for this one film alone'
    padded = {f'shoot.still_en.{k}': SHOT['shoot']['still_en'][k] + long for k in ('pose', 'detail')}
    assert 'still_en.pose' in errors(bundle({**plain, **mine, **padded}, look=worn)) and 'still_en.detail' in errors(bundle({**plain, **mine, **padded}, look=worn))
    for more, group in ((', cut for this film', 'en'), ('，为这部片做的', 'zh')):
        assert '模板' in errors(bundle({**plain, **mine}, look=put(worn, {f'{group}.garment': LOOK[group]['garment'] + more}))), group
    near = {'shoot.still_en.pose': 'She stands with settled shoulders and a long neck, both arms hanging relaxed and close against her sides, calm relaxed expression', 'shoot.zh.pose': '站定，肩膀放松，脖子修长，两条手臂垂下贴着身侧，神情平静松弛'}
    clean(bundle({**plain, **mine, **near}, look=worn))
    # 还标着“样例”的单子能编译，好拿来试程序，可是每张卡上都写着它是样例
    copied = clean(bundle({'id': 'S01'}))
    assert '样例' in notes(copied) and '还是样例' in card(copied)


@case
def the_same_shot_twice_gets_a_reminder():
    """Three shots alike but for the time went through without a word: ten seconds in which nothing changes."""
    fresh_plan()
    refs = pack()
    later = {'time.edit_in_frame': 1284, 'singing.closures': [], 'version': 4, 'why': '样例：第二句'}
    write(HOME / 'plan/shots/S04/shot.json', put(SHOT, {'id': 'S04', **later}))
    write(HOME / 'plan/shots/S05/shot.json', put(SHOT, {'id': 'S05', **later, 'shoot.clip_en.sung': '[Korean] 푸른 문이 열려'}))
    write(HOME / 'plan/shots/S06/shot.json', put(SHOT, {'id': 'S06', **later, 'camera.lens_mm': 100}))

    def alike(shot):
        return [w for w in sheet.check(HOME, sheet.load(HOME, shot), refs)[1] if '一模一样' in w]
    assert len(alike('S03')) == 2 and any('S04' in w and '同一句词' in w for w in alike('S03')) and any('S05' in w and '词不一样' in w for w in alike('S03')), alike('S03')
    assert not alike('S06')
    (HOME / 'plan/shots/S04/shot.json').write_text('{', 'utf-8')
    assert len(alike('S03')) == 1, '别的单子坏了，不耽误这一镜'
    fresh_plan()


@case
def every_clip_needs_its_piece_of_the_song():
    """The list of cuts ended at frame 107 while the shots sang up to 276, and nobody said so. A silent clip is made on its piece as well."""
    refs, b = pack(), bundle()
    song = HOME / 'song.json'
    silent = bundle(SILENT)
    assert '歌' not in errors(b, refs) and '歌' not in errors(silent, refs)
    for cuts, fits in (({'副歌': {'start': 1186, 'frames': 107}}, True), ({'前': {'start': 1100, 'frames': 100}, '后': {'start': 1200, 'frames': 93}}, True),
                       ({'副歌': {'start': 0, 'frames': 107}}, False), ({'副歌': {'start': 1186, 'frames': 106}}, False), ({'前': {'start': 1100, 'frames': 99}, '后': {'start': 1200, 'frames': 93}}, False), ({}, False)):
        write(song, {'fps': 24, 'segments': cuts})
        for made in (b, silent):
            said = errors(made, refs)
            assert (not said) if fits else ('第 1186 到 1292 帧' in said if cuts else '读不懂' in said), (cuts, said)
    for text in ('{', '[]', '{"segments": 3}', '{"segments": {"a": {"start": "x", "frames": 5}}}', '{}'):
        song.write_text(text, 'utf-8')
        assert '切歌' in errors(b, refs), text
    song.unlink()
    assert all('切歌' in errors(x, refs) and '还没有' in errors(x, refs) for x in (b, silent))


@case
def what_the_frame_shows_cannot_be_called_off_screen():
    """By the numbers, never by the word in `frame`: a wide shot shows her feet as much as a full-length one."""
    legs, waist = {'膝盖', '脚和鞋', '脚与地面接触处'}, {'腰和衣服接缝'}
    face, body = {'像不像', '双眼', '嘴', '左右耳'}, {'身材', '体态'}
    want = {
        '脸部': face, '胸上': face | body, '腰上': face | body | waist, '膝上': face | body | waist | {'左右手'},
        '全身': face | body | waist | legs | {'左右手'}, '全景': face | body | waist | legs | {'左右手'}, '局部': {'左右耳'},  # 这张单子写着耳钉看得见
    }
    for frame, changes in SIZES.items():
        got = sheet.in_frame(clean(bundle(changes)))
        assert got == want[frame] | {'背景'}, (frame, got ^ (want[frame] | {'背景'}))
    # 局部镜拍到什么，数字说不出来，只有单子自己写的算
    hand = {**SIZES['局部'], 'shoot.still_en.pose': 'Her right hand rests on the car roof', 'shoot.zh.pose': '右手搭在车顶上', 'shoot.refs': ['hand']}
    assert sheet.in_frame(clean(bundle(hand))) == {'背景', '左右手', '左右耳'}
    back = {**SIZES['全身'], **SILENT, 'camera.position': '正后方', 'shoot.azimuth_deg': 180, 'shoot.face_start': '背面', 'shoot.eyes_start': '不入画', 'shoot.mouth_start': '不入画', 'shoot.shows': ['背面'],
            'shoot.refs': ['body'], 'jewelry_expected.右耳上耳骨银球': '看不清'}
    assert not {'像不像', '双眼', '嘴'} & sheet.in_frame(clean(bundle(back))) and legs <= sheet.in_frame(bundle(back))
    ringed = bundle({'jewelry_expected.右手无名指银素圈': '看得见'})
    assert '左右手' in sheet.in_frame(ringed), '单子说看得见戒指，手就在画面里'
    # 视频：唱的镜一定有口型；转过来才露脸的，脸也算
    assert {'动作', '怎么看的', '口型'} <= sheet.in_frame(bundle(), clip=True) and '口型' not in sheet.in_frame(bundle(SILENT), clip=True)
    turning = bundle({**back, 'shoot.shows': ['背面', '正脸'], 'shoot.refs': ['body', 'face']})
    assert {'像不像', '双眼', '嘴'} <= sheet.in_frame(turning, clip=True) and '像不像' not in sheet.in_frame(turning)


# ---------- 封面和替补 ----------

def cover(changes=None) -> dict:
    """One picture: no time, no singing, no words for a clip."""
    shot = {k: v for k, v in SHOT.items() if k not in ('time', 'action', 'singing', 'motion_in', 'motion_out', 'recipe')}
    shoot = {k: v for k, v in SHOT['shoot'].items() if k != 'clip_en'}
    shoot['zh'] = {k: v for k, v in shoot['zh'].items() if k not in ('action', 'end', 'mouth')}
    return put({**shot, 'shoot': shoot, 'use': '封面'}, changes or {})


@case
def a_cover_is_one_picture():
    refs, b = pack(), bundle(base=cover())
    (HOME / 'song.json').unlink()
    found, said = sheet.check(HOME, b, refs)
    assert not found and all('样例' in w for w in said), (found, said)
    assert sheet.use(b) == '封面' and sheet.use(bundle()) == '正片' and sheet.use(bundle({'use': '替补'})) == '替补'
    text = card(b, refs)
    assert '封面' in text and '不出视频' in text and '不进成片' in text
    assert not re.search('视频英文|唱的词|成片第|一共拍|整条|动作节奏|出片档位|换几次种子', text), text
    assert sheet.still_recipe(b, refs) == sheet.still_recipe(bundle(), refs), '封面的图和正片一样照单子画'
    refuses(lambda: sheet.clip_recipe(b, refs), '封面', '没有视频')
    assert sheet.clip_class(b) == '' and sheet.still_class(b) == '近'
    # 从正片的单子改过来，多出来的格子不拦，但要说用不上
    full = bundle({'use': '封面', 'time.gen_frames': 40, 'shoot.clip_en.end': 'TODO'})
    found, said = sheet.check(HOME, full, refs)
    assert not found and any('用不上' in w for w in said) and '第 1200 帧' not in card(full, refs), (found, said)
    # 正片和替补一格也不能少
    for name in ('正片', '替补'):
        less = errors(bundle(base=cover({'use': name})), refs)
        assert all(k in less for k in ('time', 'singing', 'action', 'clip_en')), less
    assert '不在允许' in errors(bundle({'use': '海报'}), refs)
    # 画布：封面可以用引擎真能出的别的尺寸，正片不行
    for size, away, fits in (([1536, 2048], 1.3, True), ([2048, 2048], 1.5, True), ([2752, 1536], 2.2, True), ([3840, 2160], 2.2, False), ([1500, 2000], 1.3, False), ([3072, 1728], 2.2, False)):
        said = errors(bundle(base=cover({'shoot.canvas': size, 'camera.distance_m': away})), refs)
        assert (not said) if fits else ('画布' in said and '2752x1536' in said), (size, said)
    assert '画布只能是' in errors(bundle({'shoot.canvas': [1536, 2048]}), refs) and '画布只能是' in errors(bundle({'use': '替补', 'shoot.canvas': [1536, 2048]}), refs)
    assert '一张图' in errors(bundle(base=cover({'shoot.shows': ['正脸', '左三分'], 'shoot.refs': ['face', 'left']})), refs)
    # 一张图不在歌的哪一刻，换灯表管不到它
    fresh_plan()
    write(HOME / 'plan/shots/S90/shot.json', cover({'id': 'S90'}))
    assert sheet.load(HOME, 'S90').cues == []
    code, out = shots_cli(HOME)
    assert code == 0, out
    fresh_plan()
    spare = bundle({'use': '替补'})
    assert '替补' in card(spare, refs) and '不出视频' in card(spare, refs) and '切歌' in errors(spare, refs)


@case
def look_promises_are_kept():
    for role, words in (('garment', '无人物的服装图'), ('pose', '骨架图'), ('depth', '白模深度图'), ('side', '侧脸图')):
        assert words in errors(bundle(look=put(LOOK, {f'reference_roles.{role}': words})), {k: v for k, v in pack().items() if k in ('face', 'body')}), role
    clean(bundle(look=put(LOOK, {'reference_roles.side': '侧脸图', 'reference_roles.body': '身材图', 'reference_roles.garment': '没有'})))
    write(HOME / 'refs/pose.camera.json', {'lens_mm': 85, 'distance_m': 2.2, 'camera_height_m': 1.55, 'azimuth_deg': 0, 'pitch_deg': 2})
    held = {'kind': 'pose', **picture('pose.ppm', 60), 'source_sha256': '1' * 64, **EARLY}
    clean(bundle({'shoot.control': held}, look=put(LOOK, {'reference_roles.pose': '骨架图'})))
    assert set(LOOK['reference_roles']) == {'face'}


# ---------- 镜号、坏文件、命令行 ----------

@case
def one_way_to_write_a_shot_id():
    fresh_plan()
    good, bad = ['S01', 'S02B', 'S123'], ['s04', 'S4', 'HOOK-1', 'S05b', 'S0006', '第三镜', 'S０７']
    for name in good + bad:
        write(HOME / f'plan/shots/{name}/shot.json', {**SHOT, 'id': name})
    write(HOME / 'plan/shots/第二段/S08/shot.json', {**SHOT, 'id': 'S08'})
    write(HOME / 'plan/shots/S03/旧版/shot.json', SHOT)
    assert sheet.shot_ids(HOME) == sorted(['S03', *good])
    assert sheet.stray_ids(HOME) == sorted([*bad, '第二段/S08'])
    for name in bad:
        assert '镜号' in errors(bundle({'id': name})), name
        refuses(lambda: sheet.load(HOME, name), '镜号')
    refuses(lambda: sheet.load(HOME, '../S03'), '镜号')
    write(HOME / 'plan/shots/S09/shot.json', SHOT)
    refuses(lambda: sheet.load(HOME, 'S09'), 'S09', 'S03')
    assert sheet.shot_ids(HOME / 'nowhere') == sheet.stray_ids(HOME / 'nowhere') == []


@case
def a_broken_file_gets_a_sentence():
    fresh_plan()
    good = sheet.load(HOME, 'S03')
    broken = {
        '写到一半': lambda raw: raw[:len(raw) // 2], '空的': lambda raw: b'', '不是 UTF-8': lambda raw: '"副歌"'.encode('gb18030'), '一句话': lambda raw: b'"hello"', '空值': lambda raw: b'null', '数字': lambda raw: b'12',
        '列表': lambda raw: b'[[1], null]', '空表': lambda raw: b'{}', 'NaN': lambda raw: re.sub(rb': -?\d+(\.\d+)?', b': NaN', raw, count=1), '太大': lambda raw: re.sub(rb': -?\d+(\.\d+)?', b': 1e999', raw, count=1),
        '太长': lambda raw: re.sub(rb': -?\d+(\.\d+)?', b': ' + b'9' * 5000, raw, count=1), '套太深': lambda raw: b'[' * 100000 + b']' * 100000, '深一点': lambda raw: b'{"a":' * 400 + b'1' + b'}' * 400,
        '半个字': lambda raw: re.sub(rb'"[^"]*"(?=[,\n}])', b'"\\\\ud800"', raw, count=1), '多一个逗号': lambda raw: raw.rstrip()[:-1] + b',}',
    }
    for key, file in good.files.items():
        raw = file.read_bytes()
        for how, spoil in broken.items():
            file.write_bytes(spoil(raw))
            if file.read_bytes() == raw:
                assert key == 'look' and how in ('NaN', '太大', '太长'), '造型单里没有数字，别的都该弄坏'
                continue
            try:
                b = sheet.load(HOME, 'S03')
            except ValueError as exc:
                assert type(exc) is ValueError and re.search('[\u4e00-\u9fff]{3}', str(exc)), (key, how, repr(exc))
                continue
            if how == '空表' and key == 'lights' or not sheet.check(HOME, b, pack())[0]:
                assert key == 'lights', (key, how, '没拦住')
            assert sheet.readback(b) and card_lines(b, pack(), good) and card_lines(good, pack(), b)
        file.write_bytes(raw)
    for flow in ('[]', '{"layout": 3}', '{"layout": {"sheets": 5}}', '{"layout": {"shoots": "x"}}', '{', ''):
        (HOME / 'flow.json').write_text(flow, 'utf-8')
        for ask in (lambda: sheet.load(HOME, 'S03'), lambda: sheet.shot_ids(HOME), lambda: sheet.stray_ids(HOME), lambda: sheet.load_refs(HOME)):
            refuses(ask, 'flow.json')
    write(HOME / 'flow.json', PLAN)
    for name in (None, 3, [], '../../x', 'a/b', ''):
        write(good.files['shot'], {**SHOT, 'look': name})
        refuses(lambda: sheet.load(HOME, 'S03'), '造型单')
    write(good.files['shot'], {**SHOT, 'set': 'SET-77'})
    refuses(lambda: sheet.load(HOME, 'S03'), '舞台单', 'SET-77')
    pack()
    for text in ('[]', '{"face": 3}', '{', '{"face": {"file": "refs", "sha256": "%s", "role": "face", "covers": ["正脸"]}}' % ('0' * 64)):
        (HOME / 'refs.json').write_text(text, 'utf-8')
        refuses(lambda: sheet.load_refs(HOME))
    pack()
    note = put(REFS['face'], {'file': str(HOME / 'refs/face.ppm')})
    torn = HOME / 'refs/torn.ppm'
    torn.write_bytes(b'not a picture')
    refs = {'face': note, 'body': {**note, 'file': str(torn), 'sha256': hashlib.sha256(torn.read_bytes()).hexdigest(), 'role': 'body', 'covers': ['全身']}}
    assert '读不出来' in errors(bundle(SIZES['腰上']), refs)
    for spoiled in ({'file': 'refs/none.ppm', 'sha256': '1' * 64}, {'file': 'refs/face\0.ppm', 'sha256': '1' * 64}):
        assert '控制图' in errors(bundle({'shoot.control': {'kind': 'depth', 'source_sha256': '1' * 64, **EARLY, **spoiled}}))
    fine = picture('depth.ppm', 40)
    for text in ('[]', '{', '3'):
        (HOME / 'refs/depth.camera.json').write_text(text, 'utf-8')
        assert '机位记录' in errors(bundle({'shoot.control': {'kind': 'depth', **fine, 'source_sha256': '1' * 64, **EARLY}}))
    for note in ('机位 [1.2.3, 4, 1..5]', '[.,.,.]', '九百 度', '1.5.5 度'):
        errors(bundle({'camera.position': note}))


def shots_cli(home: Path) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = shots.main(['--project', str(home)])
    return code, out.getvalue()


@case
def the_whole_film_can_be_checked():
    fresh_plan()
    code, said = shots_cli(HOME)
    assert code == 0 and '校验 4 份' in said, said
    write(HOME / 'plan/shots/hook/shot.json', {**SHOT, 'id': 'S04'})
    write(HOME / 'plan/shots/S05/shot.json', {**SHOT, 'id': 'S06'})
    code, said = shots_cli(HOME)
    assert code == 2 and '镜号' in said and 'hook' in said and 'S05' in said, said
    fresh_plan()
    (HOME / 'plan/shots/S03/shot.json').write_text('{"id": ', 'utf-8')
    code, said = shots_cli(HOME)
    assert code == 2 and 'Traceback' not in said and 'shot.json' in said, said
    fresh_plan()


@case
def the_page_matches_the_program():
    raw = (TEMPLATES.parent / 'stages/4-sheets.md').read_bytes()
    text = raw.decode('utf-8')
    assert len(raw) <= 6000 and not raw.startswith(b'\xef\xbb\xbf') and b'\r' not in raw and raw.endswith(b'\n'), len(raw)
    fields = shots.load_schema('shot')['properties']['shoot']['properties']
    assert not [k for k in fields if f'`{k}`' not in text], [k for k in fields if f'`{k}`' not in text]
    for words in ('LMV.cmd next', 'LMV.cmd show sheets', 'LMV.cmd show refs', 'LMV.cmd show drop S02', '样例', '`eyes`', '`look.zh`', '剪影', '占位'):
        assert words in text, words
    assert not re.search(r'\banswer\b|--quote|--yes|--no\b|delegate|allow|Claude|Codex|GPT|Gemini|Tela|H3\b|DEMO', text), re.search(r'\banswer\b|--quote|--yes|--no\b|delegate|allow|Claude|Codex|GPT|Gemini|Tela|H3\b|DEMO', text)
    assert set(re.findall(r'LMV\.cmd (\w+)', text)) == {'next', 'show'}, '别的命令这一步用不着'
    assert all((TEMPLATES.parent / 'stages' / link).resolve().is_file() for link in re.findall(r'\]\(([^)#]+)\)', text))


@case
def templates_are_good_examples():
    found, said = sheet.check(HOME, bundle(cues=CUES), pack())
    assert not found and len(said) == 2 and all('样例' in w for w in said), (found, said)
    for name in ('shot', 'look', 'set', 'refs', 'light-cues'):
        assert not shots.validate_against_schema(shots.read_json(TEMPLATES / f'{name}.json'), shots.load_schema(name)), name
    import lint
    sample = (TEMPLATES / 'prompt-ref-mode.txt').read_text('utf-8')
    assert lint.lint_prompt_text(sample, engine='h3', refs=1, audio_style='c')['ok']
    assert not re.search(r'lifts her eyes|lids lift|gaze travels|below the lens', sample)


def show() -> None:
    b, refs = bundle(cues=CUES), pack()
    found, notes = sheet.check(HOME, b, refs)
    print(f'\n######## 模板 S03  {sheet.still_class(b)}  {sheet.clip_class(b)}\n' + '\n'.join(card_lines(b, refs, None)))
    print('错误：', found, '\n提醒：', notes)
    print('\n-- 静图\n' + sheet.still_recipe(b, refs)['prompt'] + '\n\n-- 视频\n' + sheet.clip_recipe(b, refs)['prompt'])


def main() -> int:
    side.turn()
    if '--print' in sys.argv:
        show()
        return 0
    failed = 0
    for fn in CASES:
        try:
            print(f'过    {fn.__name__}' + (f'（{note}）' if (note := fn()) else ''))
        except Exception:
            failed += 1
            print(f'没过  {fn.__name__}\n{traceback.format_exc()}')
    print(f'{len(CASES) - failed} 过，{failed} 没过')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
