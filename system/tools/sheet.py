"""分镜单是提示词的唯一来源：读单子、查单子、把单子说成人话写上卡、列出改动，再照数字拼出静图和视频的提示词。

数字、词表和单镜规矩在 shots.py，这里只把四张单和参考图包接到一起。提示词没有别的入口。
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import shots  # noqa: E402
import state_db  # noqa: E402
from shots import HIDDEN, TEMPLATES_DIR, layout  # noqa: E402

STILL_STEPS, LORA_WEIGHT = 40, 0.92
# One recipe tier, one pass. T5 (face repair) and T6 (long take) are separate runs and have no sheet recipe.
TIERS = {
    'T0': ('pika6', 'split'),
    'T1': ('light8', 'split'),
    'T2': ('base16', 'split'),
    "T2'": ('base25', 'split'),
    'T3': ('base25', 'direct'),
    'T4': ('base16', 'super'),
}
CLASSES = {'脸部': '近', '胸上': '近', '腰上': '中', '膝上': '中', '全身': '全', '全景': '全', '局部': '物'}
FACE_ROLES = ('face', 'side')
CONTROL_CARD = (
    ('camera', 'lens_mm', '焦距', '毫米', 0.5),
    ('camera', 'distance_m', '距离', '米', 0.02),
    ('shoot', 'camera_height_m', '机高', '米', 0.02),
    ('shoot', 'azimuth_deg', '方位', '度', 1.0),
    ('shoot', 'pitch_deg', '俯仰', '度', 1.0),
)


# ---------- 角色 ----------

CONFIG = BASE.parent / 'config'


@lru_cache(None)
def character() -> dict[str, str]:
    """How the prompts speak of the registered character (`system\\config\\character.json`). An empty field gets neutral words: what she looks like comes from her picture."""
    said = json.loads((CONFIG / 'character.json').read_text('utf-8-sig'))
    usual = {'who': 'adult female singer', 'cheeks': 'face shape', 'chin': 'chin', 'eyes': 'eye shape and eye colour', 'skin': 'natural healthy skin'}
    return {k: str(said.get(k) or '').strip() or v for k, v in usual.items()}


@lru_cache(None)
def trigger() -> str:
    """The word the character's LoRA answers to, with a comma, for the head of a still prompt. Without a registered LoRA it means nothing to the engine, so it stays out."""
    row = json.loads((CONFIG / 'registry.json').read_text('utf-8-sig'))['assets'].get('image.id3250') or {}
    if not int(row.get('bytes') or 0):
        return ''
    word = str(json.loads((CONFIG / 'recipes.json').read_text('utf-8-sig')).get('still', {}).get('trigger_token') or '').strip()
    return f'{word}, ' if word else ''


# ---------- 读 ----------

@dataclass(frozen=True)
class Bundle:
    """One shot, the look and stage it stands on, and the cues that touch it. `shas` always has shot, look, stage and lights."""

    shot: dict
    look: dict
    stage: dict
    cues: list
    files: dict[str, Path]
    shas: dict[str, str]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canon(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def digest(data: Any) -> str:
    """sha256 of what a sheet says. Indents, line ends and the order of keys are not part of it."""
    return hashlib.sha256(_canon(data).encode('utf-8')).hexdigest()


def _read(path: Path, what: str) -> tuple[Any, str]:
    try:
        if not path.is_file():
            raise ValueError(f'找不到{what}：{path}')
        data = shots.parse_json(path.read_bytes())
    except OSError as exc:
        raise ValueError(f'{what}打不开：{path}（{exc.strerror or exc}）') from None
    except ValueError as exc:
        raise exc if str(exc).startswith('找不到') else ValueError(f'{what}读不懂：{path}（{exc}）') from None
    return data, digest(data)


def shot_ids(project_dir: Path) -> list[str]:
    return shots.shot_folders(layout(project_dir)['sheets'])[0]


def stray_ids(project_dir: Path) -> list[str]:
    """Folders with a shot sheet whose name is no shot id. No command can take them, so they are an error, not a shot."""
    return shots.shot_folders(layout(project_dir)['sheets'])[1]


def load(project_dir: Path, shot_id: str) -> Bundle:
    if not isinstance(shot_id, str) or not shots.SHOT_ID.fullmatch(shot_id):
        raise ValueError(f'没有 {shot_id} 这样的镜号。{shots.SHOT_ID_ZH}')
    at = layout(project_dir)
    files = {'shot': at['sheets'] / shot_id / 'shot.json'}
    shot, sha = _read(files['shot'], f'{shot_id} 的分镜单')
    if not isinstance(shot, dict):
        raise ValueError(f'{shot_id} 的分镜单要写成一组名字和内容，用大括号包起来：{files["shot"]}')
    data, shas = {}, {'shot': sha}
    if shot.get('id') != shot_id:
        raise ValueError(f'文件夹叫 {shot_id}，单子里写的是 {shot.get("id")}')
    for key, name, what in (('look', shot.get('look'), '造型单'), ('stage', shot.get('set'), '舞台单')):
        if not isinstance(name, str) or not re.fullmatch(r'[\w-]+', name):
            raise ValueError(f'{shot_id} 的分镜单没写清楚用哪张{what}（{"look" if key == "look" else "set"}）：{name!r}')
        files[key] = at['looks' if key == 'look' else 'stage'] / f'{name}.json'
        data[key], shas[key] = _read(files[key], f'{shot_id} 用的{what}')
    lights, cues = at['stage'] / 'light-cues.json', []
    if lights.exists():
        files['lights'] = lights
        cues = _cues_here(_read(lights, '灯光表')[0], shot)
    return Bundle(shot=shot, files=files, shas={**shas, 'lights': digest(cues)}, cues=cues, **data)


def _cues_here(cues: Any, shot: Mapping[str, Any]) -> Any:
    """The cue in force at the first frame that is shot, and those up to the last. A list that cannot be read stays whole, so `check` names it."""
    if shots.is_cover(shot):
        return []
    try:
        t = shot['time']
        first = t['edit_in_frame'] - t['head']
        last, frames = first + t['gen_frames'] - 1, [c['frame'] for c in cues]
        if not isinstance(cues, list) or any(type(n) is not int for n in (first, last, *frames)):
            return cues
    except (KeyError, TypeError, IndexError):
        return cues
    since = max((f for f in frames if f <= first), default=first)
    return [c for c in cues if since <= c['frame'] <= last]


def load_refs(project_dir: Path, moved: Callable[[str], str] = str) -> dict:
    """The reference pack with absolute file paths. A changed or missing picture raises. `moved` finds files again after the folder was renamed."""
    path = layout(project_dir)['refs']
    if not path.is_file():
        return {}
    pack, _ = _read(path, '参考图包')
    wrong = shots.validate_against_schema(pack, shots.load_schema('refs'))
    if wrong:
        raise ValueError('refs.json 写错了：' + '；'.join(wrong))
    if blind := [k for k, ref in pack.items() if ref['role'] in FACE_ROLES and 'eyes' not in ref]:
        raise ValueError(f'参考图包里这几张脸没写眼睛往哪看：{"、".join(blind)}。打开图看一眼，在 "eyes" 里写 看镜头、看画左、看画右、看下、看上 或 闭。程序只照这一格挑脸图，备注是给人看的')
    out = {}
    for key, ref in pack.items():
        try:
            file = (Path(project_dir) / moved(ref['file'])).resolve()
            found = _sha(file) if file.is_file() else ''
        except (OSError, ValueError) as exc:
            raise ValueError(f'参考图 {key} 打不开：{ref["file"]!r}（{exc}）') from None
        if not found:
            raise ValueError(f'参考图 {key} 找不到：{file}')
        if found != ref['sha256'].lower():
            raise ValueError(f'参考图 {key} 和登记的指纹对不上，文件被换过：{file}')
        out[key] = {**ref, 'sha256': ref['sha256'].lower(), 'file': str(file)}
    return out


# ---------- 这一镜拿来做什么 ----------

USES = {
    '正片': '正片的一镜，先出定妆图，再出视频',
    shots.COVER: '封面，只出一张图，不出视频，不进成片',
    '替补': '替补，先只出定妆图，不出视频；要用它顶上哪一镜，再把它的 use 改成正片',
}


def use(bundle: Bundle) -> str:
    return bundle.shot.get('use', '正片')


def _used(bundle: Bundle) -> Bundle:
    return replace(bundle, shot=shots.as_used(bundle.shot))


# ---------- 数字 ----------

def _eyes_m(bundle: Bundle) -> float:
    return shots.eye_height(bundle.look, bundle.stage)


def _geo(bundle: Bundle) -> dict[str, float]:
    return shots.frame_geometry(bundle.shot, _eyes_m(bundle))


def eye_px(bundle: Bundle, width: int = 960) -> float:
    """Pixels between her pupils at the first frame, `width` pixels wide; 0 when the frame shows no face."""
    return shots.shoot_eye_px(bundle.shot, width)


def still_class(bundle: Bundle) -> str:
    """近 中 全 物. Empty for an old sheet without `shoot`."""
    shoot = bundle.shot.get('shoot')
    if not shoot:
        return ''
    return '物' if shoot['face_start'] in shots.FACELESS else CLASSES[shoot['frame']]


def _turns(shoot: Mapping[str, Any]) -> bool:
    return set(shoot['shows']) != {shoot['face_start']}


def clip_class(bundle: Bundle) -> str:
    shoot = bundle.shot.get('shoot')
    if not shoot or shots.is_cover(bundle.shot):
        return ''
    return '|'.join((still_class(bundle), '唱' if bundle.shot['singing']['on'] else '不唱', '转' if _turns(shoot) else '不转'))


def _lit(bundle: Bundle) -> bool:
    return bool(bundle.shot['light']['key'] or bundle.shot['light']['fill'])


def _sees(geo: Mapping[str, float], top: float, bottom: float, least: float = 0.0) -> bool:
    """Is a stretch of her body, given in metres from her eyes, inside the frame?"""
    return min(top, geo['top']) - max(bottom, geo['bottom']) > least


def in_frame(bundle: Bundle, clip: bool = False) -> set[str]:
    """What the picture has to show by the numbers of the sheet. Nobody may note any of these as 画外.

    A detail shot points at a thing, so there her body follows from what the sheet says, not from the height of the camera.
    """
    shot, shoot = bundle.shot, bundle.shot['shoot']
    geo, floor, detail = _geo(bundle), -_eyes_m(bundle), shoot['frame'] == '局部'
    face = bool({*shoot['shows'], shoot['face_start']} - set(shots.FACELESS)) if clip else shoot['face_start'] not in shots.FACELESS
    seen = {name for name, state in shot['jewelry_expected'].items() if state == '看得见'}

    def height(top: float, bottom: float, least: float = 0.0) -> bool:
        return not detail and _sees(geo, top, bottom, least)

    waist = height(-0.46, -0.60, 0.05)
    parts = {
        '背景': True, '动作': clip, '怎么看的': clip, '口型': clip and shot['singing']['on'],
        '像不像': face and _lit(bundle),
        '双眼': shoot['eyes_start'] != HIDDEN or clip and face and height(0.02, -0.02),
        '嘴': shoot['mouth_start'] != HIDDEN or clip and face and height(shots.MOUTH_M + 0.02, shots.MOUTH_M - 0.02),
        '左右耳': height(0.02, -0.05) and geo['width'] > 0.2 or any('耳' in name for name in seen),
        '身材': height(-0.24, -0.35, 0.03), '体态': height(-0.24, -0.35, 0.03),
        '左右手': height(-0.72, -0.92, 0.05) or (detail or waist) and _shows_hand(shot) or any(re.search('戒|指|腕|手', name) for name in seen),
        '腰和衣服接缝': waist,
        '膝盖': height(floor + 0.50, floor + 0.38, 0.05),
        '脚和鞋': height(floor + 0.10, floor, 0.03) or detail and bool(re.search('脚|鞋|靴', shoot['zh']['pose'])),
        '脚与地面接触处': height(floor + 0.02, floor - 0.01, 0.01),
    }
    return {name for name, there in parts.items() if there}


# ---------- 参考图各管什么 ----------

def _still_refs(bundle: Bundle, refs: Mapping[str, Any]) -> list[str]:
    """One picture of her face, the one with the side and the eyes of the first frame, then the pictures with another job."""
    shoot = bundle.shot['shoot']
    faces = [k for k in shoot['refs'] if refs[k]['role'] in FACE_ROLES]
    faces.sort(key=lambda k: (shoot['face_start'] not in refs[k]['covers'], refs[k].get('eyes') != shoot['eyes_start']))
    return faces[:1] + [k for k in shoot['refs'] if refs[k]['role'] not in FACE_ROLES]


def _clip_refs(bundle: Bundle, refs: Mapping[str, Any]) -> dict[str, str]:
    """Pictures beside the first frame: one for each side the first frame does not show. {key: side}"""
    shoot, out = bundle.shot['shoot'], {}
    for side in shoot['shows']:
        if side in (shoot['face_start'], HIDDEN):
            continue
        key = next((k for k in shoot['refs'] if (refs[k]['role'] in FACE_ROLES or side == '背面') and side in refs[k]['covers']), None)
        if key:
            out.setdefault(key, side)
    return out


def _ref_rows(keys: Iterable[str], refs: Mapping[str, Any]) -> list[dict]:
    return [{'key': k, 'path': refs[k]['file'], 'sha256': refs[k]['sha256'], 'role': refs[k]['role']} for k in keys]


# ---------- 造型单的英文：一段一件，画面里有才写 ----------

# Where a garment sits, metres from her eyes. The first of these nouns in a piece decides.
WEAR = (
    (r'boots?|shoes?|heels?|sneakers?|sandals?|loafers?|pumps', -1.05, -2.2),
    (r'socks?|stockings?|tights|leggings', -0.95, -1.5),
    (r'skirt|trousers|pants|jeans|shorts|belt|sash|bracelets?|wristbands?|cuffs?', -0.54, -0.95),
    (r'(?<!-)top|dress|gown|jacket|coat|shirt|blouse|sweater|turtleneck|bodysuit|vest|hoodie|cardigan|corset|necklace|scarf', -0.12, -0.54),
)


def _pieces(text: str) -> list[str]:
    return [p.strip().rstrip('.') for p in text.split(';') if p.strip()]


def _span(piece: str) -> tuple[float, float]:
    found = [(m.start(), top, bottom) for words, top, bottom in WEAR if (m := re.search(rf'\b(?:{words})\b', piece, re.I))]
    return min(found)[1:] if found else (-0.12, -0.54)


def _garments(bundle: Bundle, geo: Mapping[str, float]) -> list[str]:
    return [p for p in _pieces(bundle.look['en']['garment']) if _sees(geo, *_span(p), 0.06)]


def _jewelry(bundle: Bundle) -> list[str]:
    """Pieces the sheet marks 看得见, with the screen side of an ear. Pieces past `fixed_jewelry` are notes, such as bare earlobes."""
    pieces, fixed = _pieces(bundle.look['en']['jewelry']), bundle.look['fixed_jewelry']
    yaw, out = shots.face_yaw(bundle.shot['shoot']), []
    for name, piece in zip(fixed, pieces):
        if bundle.shot['jewelry_expected'].get(name) != '看得见':
            continue
        if '耳' in name and yaw is not None and abs(yaw) <= 65:
            piece += f', on screen {"left" if "右" in name else "right"}'
        out.append(piece)
    return [*out[:-1], '; '.join([out[-1], *pieces[len(fixed):]])] if out else []


# ---------- 查 ----------

@lru_cache(None)
def _faces_in(path: str, digest: str) -> int | None:
    """How many faces the picture shows; None when there is no model to look with."""
    import board
    seen = board.measure_still(Path(path))
    return seen['faces'] if seen['measured'] else None


def _ref_rules(bundle: Bundle, refs: Mapping[str, Any]) -> list[str]:
    """What the frame shows decides which pictures are needed. There is no field to wave this through."""
    shoot = bundle.shot['shoot']
    missing = [k for k in shoot['refs'] if k not in refs]
    if missing:
        return [f'参考图包里没有这几张：{"、".join(missing)}']
    errors, roles = [], {refs[k]['role'] for k in shoot['refs']}
    still = _still_refs(bundle, refs)
    if len(still) > 2:
        errors.append('静图一次最多两张参考图，一张只管一件事')
    # By the frame, not by still_class: a body without a head in the frame still shows her figure.
    if CLASSES[shoot['frame']] in ('中', '全') and 'body' not in roles:
        errors.append(f'{shoot["frame"]}的画面里看得见她的身材，却没有身材的参考图（role 写 body），身材会是模型编的。把身材图加进 shoot.refs')
    if shoot['frame'] == '局部' and _shows_hand(bundle.shot) and 'hand' not in roles:
        errors.append('这一镜拍手，却没有手的参考图（role 写 hand）。补一张加进 shoot.refs，或者换一个不拍手的画面')
    covered = {s for k in shoot['refs'] for s in refs[k]['covers'] if refs[k]['role'] in FACE_ROLES or s == '背面'}
    bare = [s for s in dict.fromkeys(shoot['shows']) if s not in covered and s != HIDDEN]
    if bare and _lit(bundle):
        errors.append(f'会露出{"、".join(bare)}，可是参考图里没有这一面，模型会自己编。补一张参考图，或者改动作不露这一面')
    eyes = shoot['eyes_start']
    if shoot['identity'] and shoot['frame'] in shots.CLOSE and eyes in ('看下', '闭') and not any(refs[k].get('eyes') == eyes for k in still[:1] if refs[k]['role'] in FACE_ROLES):
        errors.append(f'首帧她{"眼睛往下看" if eyes == "看下" else "闭着眼"}，参考图里没有这样的眼睛。首帧改成看镜头，或者补一张{"眼睛往下看" if eyes == "看下" else "闭着眼"}的参考图（refs.json 里写 "eyes": "{eyes}"）')
    for key in shoot['refs']:
        if refs[key]['role'] in FACE_ROLES:
            continue
        try:
            faces = _faces_in(refs[key]['file'], refs[key]['sha256'])
        except (OSError, ValueError) as exc:
            errors.append(f'参考图 {key} 读不出来，不是能用的图片：{refs[key]["file"]}（{exc}）')
            continue
        if faces is None:
            errors.append(f'参考图 {key} 里有没有脸，没量成：人脸模型不在。先跑 LMV.cmd doctor，把模型补上')
        elif faces:
            errors.append(f'参考图 {key} 里还看得见脸。它只管别的，要把头裁掉，免得模型学两张脸')
    return errors


_HAND_ZH = re.compile('(?<![把扶歌新对])手(?![机表提电柄])|指尖|手指|掌|拳')
_HAND_EN = re.compile(r'\b(?:hands?|palms?|fingers?|fingertips?|thumbs?|wrists?|knuckles?|fists?|fingernails?)\b', re.I)


def _shows_hand(shot: Mapping[str, Any]) -> bool:
    shoot = shot['shoot']
    worn = any(re.search('戒|指|腕|手', name) and state != HIDDEN for name, state in shot['jewelry_expected'].items())
    zh, en = [shot['camera']['size'], shoot['zh']['pose']], [shoot['still_en']['pose']]
    if not shots.is_cover(shot):
        zh += [shot['action']['verb'], shoot['zh']['action'], shoot['zh']['end']]
        en += [shoot['clip_en']['action'], shoot['clip_en']['end']]
    return worn or any(map(_HAND_ZH.search, zh)) or any(map(_HAND_EN.search, en))


ROLES = {'face': '脸', 'side': '侧脸', 'body': '身材', 'hand': '手', 'garment': '衣服', 'pose': '骨架', 'depth': '深度'}


def _promise_rules(bundle: Bundle, refs: Mapping[str, Any]) -> list[str]:
    control = bundle.shot['shoot']['control']
    have = {r['role'] for r in refs.values()} | ({control['kind']} if control else set())
    return [
        f'造型单的 reference_roles 说{ROLES[role]}照“{text}”，可是{"这一镜没有这种控制图" if role in ("pose", "depth") else "参考图包里没有这种图"}。补上，或者从造型单里删掉这一行'
        for role, text in bundle.look['reference_roles'].items() if role not in have and text not in ('无', '没有', '不用')
    ]


# The templates are whole, valid sheets, so the program can be tried on them. This word marks them, in fields no engine reads.
EXAMPLE = '样例'


@lru_cache(None)
def _template(name: str) -> dict:
    return shots.read_json(TEMPLATES_DIR / f'{name}.json')


def _example_rules(bundle: Bundle) -> tuple[list[str], list[str]]:
    """Marked: still the example, said on every card. Mark taken away: then no text of the template may be left."""
    shoot, theirs = bundle.shot['shoot'], _template('shot')['shoot']
    left = [f'{g}.{k}' for g in ('still_en', 'clip_en', 'zh') for k, text in shoot.get(g, {}).items() if _copied(text, theirs[g].get(k))]
    # Hair, make-up and fixed jewellery are hers in every film; only the clothes must be new.
    worn = [f'{g}.garment' for g in ('en', 'zh') if g in bundle.look and _copied(bundle.look[g]['garment'], _template('look')[g]['garment'])]
    errors, warnings = [], []
    for name, marked, same in (('分镜单', EXAMPLE in bundle.shot['why'], left), ('造型单', any(EXAMPLE in x for x in bundle.look['used_in']), worn)):
        if marked:
            warnings.append(f'{name}还是{EXAMPLE}，从模板抄来的，这几格没换：{"、".join(same)}' if same else f'{name}已经换过内容，可是还标着“{EXAMPLE}”，把这两个字删掉')
        elif same:
            errors.append(f'{name}这几格还是模板的话，只加减几个字不算改，要写成这一镜自己的：{"、".join(same)}')
    return errors, warnings


def _copied(text: str | None, theirs: str | None) -> bool:
    """Is it still the template once the words of the template are taken away? The whole sentence of it is, with anything tacked on; so is most of it with little else."""
    mine, base = _words(text), _words(theirs)
    if not mine or not base:
        return False
    if f' {" ".join(base)} ' in f' {" ".join(mine)} ':
        return True
    kept = sum(m.size for m in SequenceMatcher(None, mine, base, autojunk=False).get_matching_blocks())
    return kept >= 0.85 * len(base) and len(mine) - kept < 0.25 * len(mine)


def _words(text: str | None) -> list[str]:
    """Words, or single characters where the language has no spaces."""
    return re.findall(r'[㐀-鿿]|[^\W_㐀-鿿]+', (text or '').casefold())


def _look_rules(bundle: Bundle) -> list[str]:
    look, expected = bundle.look, bundle.shot['jewelry_expected']
    if 'en' not in look:
        return ['造型单还没有 en 组（garment hair makeup jewelry 的英文），不能出图']
    errors = [e for key, text in look['en'].items() if text or key != 'jewelry' for e in shots.english_errors(f'造型单 en.{key}', text)]
    fixed, pieces = look['fixed_jewelry'], _pieces(look['en']['jewelry'])
    if len(pieces) < len(fixed):
        return [*errors, f'造型单 en.jewelry 要一件一段，用分号隔开，顺序和 fixed_jewelry 一样：现在 {len(pieces)} 段，要 {len(fixed)} 段']
    for name, piece in zip(fixed, pieces):
        side = {'左': 'left', '右': 'right'}.get(name[0])
        if side and (not re.search(rf'\b{side}\b', piece) or re.search(rf'\b{"left" if side == "right" else "right"}\b', piece)):
            errors.append(f'造型单 en.jewelry 的左右和中文对不上：{name} / {piece}')
    unknown, silent = [k for k in expected if k not in fixed], [k for k in fixed if k not in expected]
    if unknown:
        errors.append(f'分镜单写了造型单里没有的配饰：{"、".join(unknown)}')
    if silent:
        errors.append(f'分镜单没写这几件配饰看不看得见：{"、".join(silent)}')
    return errors


def _control_rules(project_dir: Path, bundle: Bundle) -> list[str]:
    control = bundle.shot['shoot']['control']
    if control is None:
        return []
    try:
        file = (Path(project_dir) / control['file']).resolve()
        card = file.with_suffix('.camera.json')
        if not file.is_file():
            return [f'控制图找不到：{file}']
        if _sha(file) != control['sha256'].lower():
            return [f'控制图和单子登记的指纹对不上，文件被换过：{file}']
        if not card.is_file():
            return [f'控制图旁边没有 {card.name}，不知道它是哪个机位渲的，不能用']
        made, errors = _read(card, '控制图的机位记录')[0], []
    except (OSError, ValueError) as exc:
        return [f'控制图用不了：{exc}']
    if not isinstance(made, dict):
        return [f'控制图的机位记录写错了，要写成一组名字和数字：{card}']
    if (Path(project_dir) / 'state.db').is_file():
        source = state_db.get_artifact(project_dir, control['source_sha256'])
        if not source or json.loads(source['metadata_json'] or '{}').get('unknown_lineage'):
            errors.append('控制图是从哪个白模来的，账本里没有。先渲白模：LMV.cmd previz --job 白模.json --project 片子名，再把它报的指纹写进 control 的 source_sha256')
    for group, key, name, unit, slack in CONTROL_CARD:
        want, got = bundle.shot[group][key], made.get(key)
        if type(got) not in (int, float):
            errors.append(f'控制图的机位记录没写{name}（{key}）')
        elif abs(shots.wrap_deg(got - want) if key == 'azimuth_deg' else got - want) > slack:
            errors.append(f'控制图的{name}是 {got:g} {unit}，单子是 {want:g} {unit}，对不上')
    full, fade = control['full_until'], control['fade_until']
    if full < fade:
        errors.append(f'控制图降到 {full:g} 以前全力，可是降到 {fade:g} 就放手了，两个数反了')
    # Held to the end, a depth map gives the dummy itself; her face and the cloth are painted in the steps after it lets go.
    elif control['kind'] == 'depth' and fade < 0.1:
        errors.append(f'深度图要到 {fade:g} 才放手，等于从头管到尾，会照抄白模，出来是没有脸的假人。放手的那个数写大一些，真出过好图的都在 0.55 以上')
    return errors


def _late_release(control: Mapping[str, Any] | None) -> list[str]:
    late = control and control['kind'] == 'depth' and 0.1 <= control['fade_until'] < 0.5
    return [f'深度图降到 {control["fade_until"]:g} 才放手，偏晚，脸和衣服可能像白模。真出过好图的都在 0.55 以上'] if late else []


def _song_cuts(project_dir: Path) -> tuple[list[tuple[int, int]], int | None]:
    """The stretches of the song the film may use, as (first frame, frame after the last), and where the song ends.

    `beats files` writes the whole song as one stretch. A list from before has only pieces, and nobody can tell from those where the song ends."""
    path = Path(project_dir) / 'song.json'
    if not path.is_file():
        raise ValueError(f'这部片还没有切歌的清单，不知道声音从哪里切。先跑 LMV.cmd beats files：{path}')
    try:
        named = _read(path, '切歌的清单')[0]['segments']
        cuts = {name: (cut['start'], cut['start'] + cut['frames']) for name, cut in named.items()}
        if not cuts or any(type(n) is not int for cut in cuts.values() for n in cut):
            raise TypeError
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError(f'切歌的清单读不懂，每一段都要写从第几帧开始、一共几帧：{path}') from None
    return sorted(cuts.values()), cuts['whole'][1] if 'whole' in cuts else None


def _song_rules(project_dir: Path, shot: Mapping[str, Any]) -> list[str]:
    """Every clip is made on its own piece of the song, sung or not, and the song has to hold all of it. Found out here, before any picture is paid for."""
    if shots.is_cover(shot):
        return []
    try:
        cuts, end = _song_cuts(project_dir)
    except ValueError as exc:
        return [str(exc)]
    first, frames, head, gen = (shot['time'][k] for k in shots.CLOCK)
    start, stop = first - head, first - head + gen
    if start < 0 or gen < head + frames:
        return []  # the clock rules have said it
    if end is not None and first + frames > end:
        return [f'成片用到歌的第 {first + frames - 1} 帧，可是歌到第 {end - 1} 帧就完了。这一镜改短，或者往前挪']
    if end is not None and stop > end:
        more = stop - end
        return [f'歌到第 {end - 1} 帧就完了，这一镜要拍到第 {stop - 1} 帧，后面没有歌可以多拍。' + (
            f'多的 {more} 帧挪到前面：head 写 {head + more}' if head + more <= first else f'整首歌只有 {end} 帧，这一镜拍不了 {gen} 帧，gen_frames 写小')]
    at = start
    for begin, after in cuts:
        at = max(at, after) if begin <= at else at
    have = '、'.join(f'第 {begin} 到 {after - 1} 帧' for begin, after in cuts)
    return [] if at >= stop else [f'这一镜用的是歌的第 {start} 到 {stop - 1} 帧，切歌的清单里没有切全，从第 {at} 帧起就没有了。清单里现在有：{have}。跑一次 LMV.cmd beats files，整首歌就都在里面；还不行，就是这一镜的时间写错了']


def _twins(project_dir: Path, bundle: Bundle) -> list[str]:
    """Other shots that would come out as the same picture. It may be meant, so this only reminds."""
    (made, sung), same = _pictured(bundle.shot), {}
    for shot_id in shot_ids(project_dir):
        try:
            other = shots.as_used(shots.read_json(layout(project_dir)['sheets'] / shot_id / 'shot.json'))
        except (OSError, ValueError):
            continue
        if shot_id != bundle.shot['id'] and isinstance(other, dict) and _pictured(other)[0] == made:
            same.setdefault(_pictured(other)[1] == sung, []).append(shot_id)
    words = {True: '，连唱的都是同一句词' if sung else '', False: '，只有唱的词不一样'}
    return [f'这一镜和 {"、".join(ids)} 除了时间，拍出来一模一样{words[alike]}。想让画面有变化，就改掉几镜' for alike, ids in same.items()]


# ---------- 歌里哪一段还没有镜头 ----------

def gaps(project_dir: Path, shot_ids_used: Iterable[str], gone: Iterable[str] = ()) -> list[str]:
    """One plain sentence for each stretch of the song that none of these shots fills: which frames, and which spare can take over, with what to write.

    `gone` are the shots he does not want any more; a spare among them is not offered. The ledger knows them, the sheets do not."""
    used, at, holes = set(shot_ids_used), 0, []
    try:
        cuts, end = _song_cuts(project_dir)
        end = end or max(after for _, after in cuts)
        taken = sorted(_stretch(load(project_dir, s).shot) for s in used)
        spares = {s: b for s in shot_ids(project_dir) if s not in used | set(gone) and use(b := load(project_dir, s)) == '替补' and not _broken(b)}
    except ValueError as exc:
        return [f'还说不出歌里哪一段没有镜头，先改好这个：{exc}']
    for first, after in [*taken, (end, end)]:
        if first > at:
            holes.append((at, min(first, end)))
        at = max(at, after)
    return [_fill(first, after, end, spares) for first, after in holes if after > first]


def _stretch(shot: Mapping[str, Any]) -> tuple[int, int]:
    first, frames = ((shot.get('time') or {}).get(k) for k in ('edit_in_frame', 'edit_frames'))
    if type(first) is not int or type(frames) is not int:
        raise ValueError(f'{shot.get("id")} 的单子没写成片从第几帧开始、用几帧')
    return first, first + frames


def _fill(first: int, after: int, end: int, spares: dict[str, Bundle]) -> str:
    """The sentence for one hole. A spare that it offers is taken out of `spares`: it can stand in one place only."""
    where, frames = f'歌的第 {first} 到 {after - 1} 帧（{first / 24:.1f} 到 {after / 24:.1f} 秒）没有镜头。', after - first
    most = 226 - min(first, 12) - min(end - after, 6)  # the longest clip, less what is shot in front and behind
    if frames > most:
        return f'{where}一镜拍不了这么长，至少要 {math.ceil(frames / most)} 镜'

    def far(shot_id: str) -> tuple[bool, int]:
        """The same stretch comes first, then the nearest."""
        a, b = _stretch(spares[shot_id].shot)
        return (a, b) != (first, after), abs(a - first) + abs(b - after)

    # What she sings belongs to its place in the song. A spare in which she is silent can go anywhere.
    fits = [s for s, b in spares.items() if not b.shot['singing']['on'] or max(_stretch(b.shot)[0], first) < min(_stretch(b.shot)[1], after)]
    if not fits:
        return f'{where}没有能顶上的替补：另写一镜，或者把前后的镜拉长'
    best = min(fits, key=far)
    spare, change = spares.pop(best), ''
    shot = spare.shot
    if _stretch(shot) != (first, after):
        head = min(max(shot['time']['head'], 12), first)
        gen = shots.next_valid_17k_plus_5(head + frames + min(end - after, 6))
        head += max(0, first - head + gen - end)
        change = f'，`time` 里 `edit_in_frame` 写 {first}、`edit_frames` 写 {frames}、`head` 写 {head}、`gen_frames` 写 {gen}' + ('，唱的词换成这一段的' if shot['singing']['on'] else '')
    return f'{where}替补 {best} 可以顶上：把 {spare.files["shot"]} 里的 `use` 改成 `正片`{change}，再跑 LMV.cmd show sheets --shots {best}'


def _pictured(shot: Mapping[str, Any]) -> tuple[str, str | None]:
    """(everything that reaches the picture or the clip, the line she sings)"""
    keys = ('camera', 'look', 'set', 'props', 'light', 'action', 'jewelry_expected', 'shoot')
    made = json.loads(_canon({k: shot.get(k) for k in keys}))
    clip = made['shoot'].get('clip_en') if isinstance(made['shoot'], dict) else None
    sung = clip.pop('sung', None) if isinstance(clip, dict) else None
    return _canon(made), sung


def _light_changes(bundle: Bundle) -> list[int]:
    t = bundle.shot['time']
    return [c['frame'] for c in bundle.cues if t['edit_in_frame'] < c['frame'] < t['edit_in_frame'] + t['edit_frames']]


def _prompt_rules(bundle: Bundle, refs: Mapping[str, Any]) -> list[str]:
    """The compiled prompts go through the same lint as hand-written trial prompts."""
    import lint
    still = still_recipe(bundle, refs)
    found = lint.lint_prompt_text(still['prompt'], engine='qwen21', refs=len(still['refs']), is_closeup_or_look=True)['errors']
    if not shots.is_cover(bundle.shot):
        clip = clip_recipe(bundle, refs)
        found += lint.lint_prompt_text(clip['prompt'], engine='h3', refs=1 + len(clip['refs']))['errors']
    return [f'拼出来的提示词有不能用的话，改单子里的英文：{_bare(e["message"])}' for e in found]


def _bare(message: str) -> str:
    return re.sub(r'^\[[^\]]*\]\s*', '', message)


def _broken(bundle: Bundle) -> list[str]:
    """Missing fields and wrong types. Nothing else can be read until these are right."""
    rows = [(shots.shot_schema(bundle.shot), '分镜单', shots.as_used(bundle.shot)), (shots.load_schema('look'), '造型单', bundle.look), (shots.load_schema('set'), '舞台单', bundle.stage)]
    rows += [(shots.load_schema('light-cues'), '灯光表', bundle.cues)] if bundle.cues != [] else []
    return [f'{what}：{e}' for schema, what, data in rows for e in shots.validate_against_schema(data, schema)]


def check(project_dir: Path, bundle: Bundle, refs: dict) -> tuple[list[str], list[str]]:
    """(errors, warnings) in plain Chinese. No errors means the prompts can be compiled from this sheet."""
    if wrong := _broken(bundle):
        return wrong, []
    written, bundle = bundle.shot, _used(bundle)
    shot, look, stage = bundle.shot, bundle.look, bundle.stage
    sets, errors, warnings = {stage['id']: stage}, [], []
    if written != shot:
        warnings.append('这一镜是封面，只出一张图。时间、动作、唱和视频的那几格用不上，程序不看')
    for name, result in (
        ('', shots.validate_shot_data(shot, set_map=sets, look_ids={look['id']}, eye_height_m=_eyes_m(bundle))),
        ('造型单：', shots.validate_look_data(look)),
        ('舞台单：', shots.validate_set_data(stage)),
        ('灯光表：', shots.validate_light_cues_data(bundle.cues, set_map=sets) if bundle.cues else {}),
    ):
        errors += [name + _bare(e['message']) for e in result.get('errors', ())]
        warnings += [name + _bare(w['message']) for w in result.get('warnings', ())]
    if 'shoot' not in shot:
        return [*errors, '分镜单还没有 shoot 组，不能出图'], warnings

    if len({p.get('eye_height_m') for p in stage['people']}) > 1:
        errors.append('舞台单里她有坐有站（eye_height_m 不一样），程序不知道这一镜她在哪个位置。坐着的镜另写一张舞台单')
    if not shots.is_cover(shot):
        if shot['recipe'] not in TIERS or shot['recipe'] == 'T0':
            errors.append(f'档位 {shot["recipe"]} 不能照单子直接出正片，改成 T1 到 T4')
        if changes := _light_changes(bundle):
            warnings.append(f'这一镜拍到第 {"、".join(map(str, changes))} 帧要换灯。视频里灯一直不变，换灯要后期做')
    errors += _look_rules(bundle) + _control_rules(project_dir, bundle) + _ref_rules(bundle, refs) + _promise_rules(bundle, refs) + _song_rules(project_dir, shot)
    warnings += _late_release(shot['shoot']['control']) + _twins(project_dir, bundle)
    more, notes = _example_rules(bundle)
    errors, warnings = errors + more, warnings + notes
    return errors or _prompt_rules(bundle, refs), warnings


# ---------- 数字说成人话 ----------

def _cm(metres: float) -> str:
    return f'{abs(metres) * 100:.0f} 厘米'


def _side_zh(shoot: Mapping[str, Any]) -> str:
    a = shots.wrap_deg(shoot['azimuth_deg'])
    size, hand = abs(a), '左' if a > 0 else '右'
    if size <= 8:
        return '在她正前方' + (f'，偏{hand} {size:g} 度' if a else '')
    where = f'前方偏{hand}' if size <= 20 else f'{hand}前方' if size <= 65 else f'{hand}边' if size <= 115 else f'{hand}后方' if size <= 165 else '背后'
    return f'在她{where}，离正前方 {size:g} 度'


def _likeness_zh(bundle: Bundle, px: float) -> str:
    """`px` is her face at its largest in the whole clip."""
    shoot = bundle.shot['shoot']
    if not _lit(bundle):
        return '这一镜是剪影，认不出是不是她' + ('，可是单子写着要认得出' if shoot['identity'] else '')
    if shoot['identity']:
        return '这一镜要认得出是她，脸够大' if px >= shots.IDENTITY_GOOD_PX else '这一镜要认得出是她，脸刚够大，不宽裕' if px >= shots.IDENTITY_MIN_PX else '这一镜要认得出是她，可是脸太小'
    if not px:
        return '看不到脸，认不出是不是她'
    return '脸太小，只能看身材和体态，认不出是不是她' if px < shots.IDENTITY_MIN_PX else '单子没要求这一镜认得出是她'


def readback(bundle: Bundle) -> list[str]:
    """What the numbers mean, for a person who does not read numbers."""
    if _broken(bundle):
        return ['单子还有填错的地方，改好才说得出这一镜会拍成什么样']
    if 'shoot' not in bundle.shot:
        return ['分镜单还没有 shoot 组，说不出这一镜会拍成什么样']
    bundle, cover = _used(bundle), shots.is_cover(bundle.shot)
    shot, shoot, cam = bundle.shot, bundle.shot['shoot'], bundle.shot['camera']
    geo, floor = _geo(bundle), -_eyes_m(bundle)
    if shoot['frame'] == '局部':
        frame = f'只拍局部，画面宽 {geo["width"] * 100:.0f} 厘米、高 {geo["height"] * 100:.0f} 厘米'
    elif shoot['frame'] in shots.WHOLE_FIGURE:
        frame = f'头到脚都在，头顶上留 {_cm(geo["top"] - shots.HAIR_TOP_M)}，脚下留 {_cm(geo["floor"] - geo["bottom"])}，她占画面高的 {(shots.HAIR_TOP_M - floor) / geo["height"]:.0%}'
    else:
        room = geo['top'] - shots.HAIR_TOP_M
        top = f'头顶上留 {_cm(room)}' if room >= 0 else f'上边切在她的{shots.landmark(geo["top"], floor)[1]}'
        low = '嘴上面' if shoot['mouth_start'] == HIDDEN else shots.landmark(geo['bottom'], floor)[1]
        frame = f'{top}，下边切在她的{low}，' + (f'头占画面高的 {geo["head"]:.0%}' if geo['head'] < 1 else '头比画面还大')
    level = '和她的眼睛一样高' if abs(geo['camera']) < 0.005 else f'比她的眼睛{"高" if geo["camera"] > 0 else "低"} {_cm(geo["camera"])}'
    tilt = shoot['pitch_deg']
    lines = [
        f'画面：{shoot["frame"]}。{frame}',
        f'镜头：{cam["lens_mm"]:g} 毫米，离她 {cam["distance_m"]:g} 米，画布 {shoot["canvas"][0]}x{shoot["canvas"][1]}',
        f'机位：{_side_zh(shoot)}。镜头离地 {shoot["camera_height_m"]:g} 米，{level}（她的眼睛离地 {-floor:.2f} 米）',
        '角度：' + ('水平拍' if not tilt else f'从{"上往下" if tilt > 0 else "下往上"}拍，{abs(tilt):g} 度'),
        f'{"图里的她" if cover else "第一帧"}：{_first_zh(shoot)}',
        *([] if cover else [f'整条会露出：{"、".join(dict.fromkeys(shoot["shows"]))}{"，头会转" if _turns(shoot) else "，头不转到别的面"}']),
    ]
    base, px = shots.base_width(shot), eye_px(bundle, shots.base_width(shot))
    wide = shoot['canvas'][0] if cover else 1920 if base == 960 else 1080
    best, side = shots.best_eye_px(shot, base), shots.best_side(shot)
    seen = [f'两眼相距 {px:.0f} 像素（{base} 宽），放到 {wide} 宽是 {eye_px(bundle, wide):.0f} 像素'] if px >= 1 else ['首帧看不到两只眼睛'] if best else []
    seen += [f'转到{side}时最大，{best:.0f} 像素'] if side != shoot['face_start'] and best else []
    lines.append('脸有多大：' + '。'.join([*seen, _likeness_zh(bundle, best)]))
    lines.append(f'参考图：{"、".join(shoot["refs"]) or "不用"}')
    if cover:
        return lines
    sung = f'唱 {shoot["clip_en"].get("sung") or "什么还没写"}' if shot['singing']['on'] else '不唱'
    return [*lines, f'动作：{shot["action"]["verb"]}，{sung}', f'运镜：{cam["move"]}']


def _first_zh(shoot: Mapping[str, Any]) -> str:
    if shoot['face_start'] in shots.FACELESS and (shoot['eyes_start'], shoot['mouth_start']) == (HIDDEN, HIDDEN):
        return '背对镜头，看不到脸' if shoot['face_start'] == '背面' else '脸不在画面里'
    eyes = {
        '看镜头': '眼睛看镜头', '看画左': '眼睛看画面左边', '看画右': '眼睛看画面右边', '看下': '眼睛往下看', '看上': '眼睛往上看',
        '闭': '闭着眼', HIDDEN: '眼睛不在画面里',
    }
    mouth = {'闭': '嘴闭着', '微张': '嘴微微张开', '张': '嘴张开', HIDDEN: '嘴不在画面里'}
    return f'{shoot["face_start"]}，{eyes[shoot["eyes_start"]]}，{mouth[shoot["mouth_start"]]}'


# ---------- 改了哪里 ----------

LABELS = {
    'id': '编号', 'version': '版本', 'license_tier': '用途', 'use': '拿来做什么', 'why': '为什么要这一镜', 'look': '造型', 'set': '舞台', 'props': '道具',
    'motion_in': '开头怎么动', 'motion_out': '结尾怎么动', 'recipe': '出片档位', 'reseed_max': '最多换几次种子', 'risk': '风险', 'fallback': '备用办法',
    'time': '时间', 'edit_in_frame': '成片第几帧开始', 'edit_in_sample': '成片开始采样', 'edit_out_sample': '成片结束采样', 'edit_frames': '成片用几帧',
    'head': '前面多拍几帧', 'tail': '后面多拍几帧', 'gen_frames': '一共拍几帧', 'drive_start_sample': '从歌的哪个采样开始',
    'camera': '机位', 'size': '景别', 'lens_mm': '镜头焦距', 'sensor_mm': '传感器宽', 'distance_m': '离她几米', 'aperture_f': '光圈', 'position': '说明',
    'move': '运镜', 'post_move': '后期推拉', 'eye_px_expected': '预计眼距', 'k_from': '开始放大', 'k_to': '结束放大',
    'dx_from': '开始左右移', 'dx_to': '结束左右移', 'dy_from': '开始上下移', 'dy_to': '结束上下移', 'deg_from': '开始转几度', 'deg_to': '结束转几度',
    'shoot': '拍法', 'frame': '画面', 'identity': '要认得出是她', 'camera_height_m': '机高', 'azimuth_deg': '从她哪边拍', 'pitch_deg': '俯仰',
    'face_start': '首帧的脸', 'eyes_start': '首帧的眼睛', 'mouth_start': '首帧的嘴', 'shows': '会露出哪几面', 'refs': '参考图', 'canvas': '画布',
    'still_en': '静图英文', 'clip_en': '视频英文', 'pose': '姿势', 'scene': '场景', 'detail': '质感', 'end': '收尾', 'sung': '唱的词', 'mouth': '嘴型',
    'control': '控制图', 'kind': '种类', 'file': '文件', 'sha256': '指纹', 'source_sha256': '来源指纹', 'gain': '强度', 'full_until': '全力管到', 'fade_until': '退完在',
    'action': '动作', 'verb': '做什么', 'to': '对谁', 'prepare_s': '准备几秒', 'burst_s': '发力几秒', 'release_s': '收几秒',
    'singing': '唱', 'on': '唱不唱', 'lyric_id': '哪一句', 'closures': '闭唇点', 'syllable': '音节',
    'light': '灯光', 'key': '主光', 'fill': '补光', 'rim': '轮廓光', 'practicals': '画里的灯', 'haze': '烟雾', 'black': '黑位', 'colors': '颜色',
    'jewelry_expected': '配饰', 'continuity': '连戏', 'time_and_key': '时间和主光', 'order': '几个人', 'axis': '轴线', 'action_from_previous': '接上一镜', 'hands': '手',
    'post': '后期', 'clean_plate': '空场底片', 'matte': '抠像', 'screen': '屏幕', 'track': '跟踪', 'text_behind': '字在人后',
    'used_in': '用在哪几段', 'garment': '衣服', 'fabric': '面料', 'structure': '结构', 'color': '颜色', 'legs_and_shoes': '腿和鞋', 'hair': '头发', 'makeup': '妆',
    'nails': '指甲', 'fixed_jewelry': '固定配饰', 'forbidden': '不许出现', 'reference_roles': '参考图分工', 'approved': '批准记录', 'en': '英文', 'zh': '中文意思', 'jewelry': '配饰', 'side': '侧脸', 'body': '身材', 'hand': '手', 'depth': '深度',
    'type': '种类', 'silhouette': '廓形', 'length': '长短', 'collar': '领子', 'sleeve': '袖子', 'closure': '扣子拉链', 'seams': '接缝', 'main': '主色', 'pattern': '花纹',
    'socks': '袜子', 'shoes': '鞋', 'part': '分缝', 'ends': '发梢', 'tie': '扎法', 'eyes': '眼妆', 'lips': '唇', 'skin': '皮肤', 'sweat': '汗',
    'name': '名字', 'size_m': '大小', 'coords': '坐标', 'objects': '东西', 'people': '站位', 'camera_zone': '机位范围', 'lights': '灯', 'screens': '屏幕',
    'materials': '材质', 'dirt': '脏旧和烟', 'what': '是什么', 'pos_m': '位置', 'height_m': '高', 'facing': '朝哪', 'eye_height_m': '眼睛离地', 'soft': '柔光',
    'kelvin': '色温', 'content': '内容', 'floor': '地面', 'wall': '墙',
    'section': '段落', 'cues': '灯怎么变', 'ramp_in_frames': '几帧亮起', 'ramp_out_frames': '几帧暗下', 'flash': '闪光', 'face': '脸',
    # The same word means something else under these parents; # is a position in a list.
    'reference_roles.pose': '骨架', 'control.sha256': '图的指纹', 'fabric.look': '样子', 'fabric.motion': '动起来', 'key.look': '样子', 'fill.look': '样子', 'rim.look': '样子', '#.frame': '第几帧',
}
NONE = object()


def _flat(value: Any, path: tuple[str, ...] = ()) -> dict[tuple[str, ...], Any]:
    """Every leaf with its path. Named list items keep their name, so a new light does not look like ten changes."""
    if isinstance(value, dict) and value:
        return {p: v for k, item in value.items() for p, v in _flat(item, (*path, str(k))).items()}
    if isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value):
        ids = [str(v['id']) for v in value if isinstance(v, dict) and 'id' in v]
        named = len(set(ids)) == len(value)
        names = ids if named else [str(i) for i in range(1, len(value) + 1)]
        out = {p: v for name, item in zip(names, value) for p, v in _flat(item, (*path, name)).items()}
        return out | ({(*path, '有哪些'): ids} if named else {})
    return {path: value}


def _same(a: Any, b: Any) -> bool:
    if type(a) in (int, float) and type(b) in (int, float):
        return a == b
    return _canon(a) == _canon(b)


def _say(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return {None: '无', True: '是', False: '否'}[value]
    if isinstance(value, list) and value:
        return '、'.join(map(_say, value))
    return str(value) if value or value == 0 else '空'


def _label(path: tuple[str, ...]) -> str:
    """Chinese only when every word is known and stands where the sheets put it; an unknown field keeps its path."""
    parents = ['#' if p.isdigit() else p for p in ('', *path)]
    words = [
        LABELS.get(f'{parent}.{p}') or LABELS.get(p) or (p if p.isupper() or re.search(r'[^A-Za-z_]', p) else None)
        for parent, p in zip(parents, path)
    ]
    return ' '.join(words) if all(words) else '.'.join(path)


def diff(old: Any, new: Any, name: str) -> list[str]:
    """Every field that differs, one plain line each. `old` None means there was no earlier version."""
    if old is None:
        return [f'{name}：新写的，以前没有']
    before, after = _flat(old), _flat(new)
    lines = []
    for path in dict.fromkeys([*before, *after]):
        a, b, label = before.get(path, NONE), after.get(path, NONE), _label(path)
        if a is NONE:
            lines.append(f'{name} {label}：新加 {_say(b)}')
        elif b is NONE:
            lines.append(f'{name} {label}：去掉了，原来是 {_say(a)}')
        elif not _same(a, b):
            lines.append(f'{name} {label}：{_say(a)} → {_say(b)}')
    return lines


# ---------- 卡上写什么 ----------

# The only fields a card leaves out: they reach neither the picture nor the sound. A change in them is still listed as a change.
OFF_CARD = {
    'shot.id': '镜号，就是卡上这一段的标题',
    'shot.version': '只数改过几次，改了什么另外逐条列',
    'shot.fallback': '备用办法，现在不拍，真要用时另写一张单子',
    'shot.camera.aperture_f': '程序不用光圈，虚不虚写在英文里',
    'shot.camera.eye_px_expected': '不用写，写了也不看，卡上写照焦距和距离算出来的',
    'look.id': '就是分镜单里写的造型编号，卡上已经有',
    'look.approved': '老版本的批准记录，现在只认账本',
    'stage.id': '就是分镜单里写的舞台编号，卡上已经有',
}
TIER_ZH = {
    'T0': '试拍档：6 步，只看个大概', 'T1': '快档：8 步，画面放大一次', 'T2': '标准档：16 步，画面放大一次', "T2'": '细档：25 步，画面放大一次，更慢',
    'T3': '直出档：25 步，不放大', 'T4': '大画面档：16 步，底子更大再放大一次，给全身和远景', 'T5': '补脸档，不能照单子直接出', 'T6': '长镜档，不能照单子直接出',
}
SHEETS = (('shot', '分镜单'), ('look', '造型单'), ('stage', '舞台单'), ('cues', '灯光表'))
TEXTS = (('still_en', 'pose'), ('still_en', 'scene'), ('still_en', 'light'), ('still_en', 'detail'), ('clip_en', 'action'), ('clip_en', 'mouth'), ('clip_en', 'end'))


def card_parts(bundle: Bundle, refs: Mapping[str, Any], old: Bundle | None = None) -> dict[str, list[str]]:
    """All that a yes to this shot binds, in plain lines by heading. `old` is the version he said yes to, None when there is none.

    造型 and 舞台 are alike for every shot on the same sheets, so a card of many shots can print them once."""
    parts = {'改动': _changes(old, bundle)}
    if wrong := _broken(bundle):
        return parts | {'单子': ['单子还有填错的地方，改好才说得出这一镜会拍成什么样', *wrong]}
    if 'shoot' not in bundle.shot:
        return parts | {'单子': readback(bundle)}
    bundle = _used(bundle)
    shot, light = bundle.shot, bundle.shot['light']
    texts = [(group, key) for group, key in TEXTS if group in shot['shoot']]
    lamps = [f'{name}：{lamp["id"]}，{lamp["look"]}' if lamp else f'{name}：没有' for name, lamp in (('主光', light['key']), ('补光', light['fill']), ('轮廓光', light['rim']))]
    return parts | {
        '拍成什么样': [*example_lines(bundle), f'拿来做什么：{USES[use(bundle)]}', f'为什么要这一镜：{shot["why"]}', *readback(bundle), *_shot_lines(shot)],
        '灯光': [*lamps, f'画里的灯：{_say(light["practicals"] or "没有")}；烟雾：{light["haze"]}；黑位：{light["black"]}；颜色：{_say(light["colors"])}', *map(_cue_zh, bundle.cues or [None])],
        '参考图': [*_ref_lines(bundle, refs), _control_zh(shot['shoot']['control'])],
        '给模型的话': [_text_zh(LABELS[key], shot['shoot'][group].get(key), shot['shoot']['zh'].get(key)) for group, key in texts] + ([] if shots.is_cover(shot) else [_sung_zh(shot)]),
        '造型': [f'造型：{shot["look"]}', *_rows(bundle.look, ('id', 'approved', 'en', 'zh')), *(
            _text_zh(f'{LABELS[key]}（写给模型）', text, bundle.look['zh'][key]) for key, text in bundle.look.get('en', {}).items() if 'zh' in bundle.look)],
        '舞台': [f'舞台：{shot["set"]}', *_rows(bundle.stage, ('id',))],
    }


def example_lines(bundle: Bundle) -> list[str]:
    marks = (('分镜单', bundle.shot['why']), ('造型单', _say(bundle.look['used_in'])))
    return [f'注意：{name}还是{EXAMPLE}，从模板抄来的，没写成这部片自己的' for name, text in marks if EXAMPLE in text]


def _shot_lines(shot: Mapping[str, Any]) -> list[str]:
    cam = shot['camera']
    lines = [
        f'机位说明：{cam["size"]}，{cam["position"]}。画面按 {cam["sensor_mm"]} 毫米宽的感光面算',
        '后期推拉：' + (_fields(cam['post_move'], ('camera', 'post_move')) if cam['post_move'] else '没有'),
        f'连戏：{_fields(shot["continuity"], ("continuity",))}',
        '配饰：' + ('，'.join(f'{name} {state}' for name, state in shot['jewelry_expected'].items()) or '没有'),
        '道具：' + ('；'.join(p if isinstance(p, str) else _fields(p, ('props',)) for p in shot['props']) or '无'),
        f'后期：{_fields(shot["post"], ("post",))}',
        f'风险：{shot["risk"]}；不满意最多换 {shot["reseed_max"]} 次种子',
    ]
    if shots.is_cover(shot):
        return lines
    act, t, made = shot['action'], shot['time'], shots.clock(shot['time'])
    return [
        *lines,
        f'动作节奏：对{act["to"]}；准备 {act["prepare_s"]} 秒，发力 {act["burst_s"]} 秒，收 {act["release_s"]} 秒',
        f'开头怎么动：{shot["motion_in"]}；结尾怎么动：{shot["motion_out"]}',
        f'时间：成片第 {t["edit_in_frame"]} 帧开始，用 {t["edit_frames"]} 帧（{t["edit_frames"] / 24:.2f} 秒）；前面多拍 {t["head"]} 帧，后面多拍 {made["tail"]} 帧，一共拍 {t["gen_frames"]} 帧。歌从第 {t["edit_in_frame"] - t["head"]} 帧放起',
        f'出片档位：{shot["recipe"]}，{TIER_ZH[shot["recipe"]]}',
    ]


def _fields(data: Mapping[str, Any], at: tuple[str, ...]) -> str:
    """One group on one line: 时间和主光 夜，主光画左；几个人 单人"""
    out = []
    for path, value in _flat(data).items():
        label, head = _label((*at, *path)), _label(at)
        out.append(f'{label.removeprefix(head + " ")} {_say(value)}'.strip())
    return '；'.join(out)


def _rows(sheet: Mapping[str, Any], skip: Iterable[str]) -> list[str]:
    """A whole sheet, one line for each group or item. Nothing is left out but `skip`."""
    out = []
    for key, value in sheet.items():
        if key in skip:
            continue
        name = _label((key,))
        if isinstance(value, list) and any(isinstance(v, dict) for v in value):
            out += [f'{name} {v.get("id", n)}：{_fields({k: x for k, x in v.items() if k != "id"}, (key, "#"))}' for n, v in enumerate(value, 1)]
        else:
            out.append(f'{name}：{_fields(value, (key,)) if isinstance(value, dict) else _say(value or "没有")}')
    return out


def _text_zh(name: str, english: str | None, chinese: str | None) -> str:
    return f'{name}：{chinese}（给模型的英文：{english}）' if english or chinese else f'{name}：不写'


def _sung_zh(shot: Mapping[str, Any]) -> str:
    s, sung = shot['singing'], shot['shoot']['clip_en'].get('sung')
    line = f'唱的词：{sung or "还没写"}' if s['on'] else '这一镜不唱' + (f'，却写着词：{sung}' if sung else '')
    shut = '，'.join(f'“{c["syllable"]}”在第 {c["frame"]} 帧' for c in s['closures'])
    return f'{line}；歌词编号：{s["lyric_id"] or "没有"}；要闭嘴的字：{shut or "没有"}'


def _cue_zh(cue: Mapping[str, Any] | None) -> str:
    if not cue:
        return '灯光表：这一镜没有换灯'
    lamps = '；'.join(f'{lamp} {how}' for lamp, how in cue['cues'].items())
    return f'灯光表：第 {cue["frame"]} 帧（{cue["section"]}）{lamps}。{cue["ramp_in_frames"]} 帧亮起，{cue["ramp_out_frames"]} 帧暗下{"，闪光" if cue["flash"] else ""}'


def _ref_lines(bundle: Bundle, refs: Mapping[str, Any]) -> list[str]:
    names = list(dict.fromkeys(bundle.shot['shoot']['refs']))
    if missing := [k for k in names if k not in refs]:
        return [f'参考图包里没有这几张：{"、".join(missing)}']
    still, clip, out = _still_refs(bundle, refs), _clip_refs(bundle, refs), []
    for key in names:
        ref = refs[key]
        jobs = [f'定妆图第 {still.index(key) + 1} 张，只管{ROLES[ref["role"]]}'] if key in still else []
        jobs += [f'视频里露出{clip[key]}时照它'] if key in clip else []
        shows = f'{ROLES[ref["role"]]}，{_say(ref["covers"])}' + (f'，眼睛{ref["eyes"]}' if 'eyes' in ref else '') + (f'，{ref["note"]}' if ref.get('note') else '')
        out.append(f'参考图 {key}：{"；".join(jobs) or "这一镜用不上"}。图里是{shows}（{Path(ref["file"]).name}，指纹 {ref["sha256"][:12]}）')
    first = [] if shots.is_cover(bundle.shot) else ['视频的第一帧就是你选中的那张定妆图']
    return [*out, *first] if out else ['参考图：一张也不放，画面全凭文字']


def _control_zh(control: Mapping[str, Any] | None) -> str:
    if not control:
        return '没有控制图'
    return (
        f'控制图：{"深度图" if control["kind"] == "depth" else "骨架图"} {control["file"]}，定妆图的形状照它。强度 {control["gain"]}，噪声降到 {control["full_until"]} 以前全力，降到 {control["fade_until"]} 放手'
        f'（指纹 {control["sha256"][:12]}，来源 {control["source_sha256"][:12]}）'
    )


def _changes(old: Bundle | None, new: Bundle) -> list[str]:
    """Every one of the four sheets against the version the user agreed to."""
    if old is None:
        return ['这一镜还没有你点过头的版本，下面全是新的']
    lines, same = [], []
    for part, name in SHEETS:
        a, b = getattr(old, part), getattr(new, part)
        if _canon(a) == _canon(b):
            same.append(name)
        elif part == 'cues' and not (a and b):
            kept = '；'.join(_cue_say(c) for c in a or b) if isinstance(a or b, list) else _say(a or b)
            lines.append(f'{name}：{"以前没有，现在有" if b else "去掉了，原来是"} {kept}')
        else:
            a, b = (_by_frame(x) if part == 'cues' else x for x in (a, b))
            lines += diff(a, b, name) or [f'{name}：内容变了，逐条比不出来，请整张重新看一遍']
    if not lines:
        return ['和上次点头的一样']
    lines += [f'注意：{what}只改了英文，中文没跟着改，两边可能对不上'] if (what := '、'.join(_stale(old, new))) else []
    return lines + ([f'{"、".join(same)}没改'] if same else [])


def _cue_say(cue: Any) -> str:
    try:
        return _cue_zh(cue).removeprefix('灯光表：')
    except (KeyError, TypeError, AttributeError):
        return _say(cue)


def _by_frame(cues: Any) -> Any:
    """Cues named by their frame, so that a new one does not make all later ones look changed."""
    if not isinstance(cues, list) or not all(isinstance(c, dict) and 'frame' in c for c in cues):
        return {'灯光表': cues}
    out = {}
    for c in cues:
        name = f'第 {c["frame"]} 帧'
        while name in out:
            name += '（又一条）'
        out[name] = {k: v for k, v in c.items() if k != 'frame'}
    return out


def _stale(old: Bundle, new: Bundle) -> list[str]:
    def pairs(b: Bundle) -> dict[str, tuple[Any, Any]]:
        out = {}
        for data, groups, name in ((b.shot.get('shoot'), ('still_en', 'clip_en'), ''), (b.look, ('en',), '造型的')):
            zh = data.get('zh') if isinstance(data, dict) else None
            for group in groups if isinstance(zh, dict) else ():
                texts = data.get(group)
                out |= {name + LABELS.get(k, k): (text, zh[k]) for k, text in (texts.items() if isinstance(texts, dict) else ()) if k in zh}
        return out

    a, b = pairs(old), pairs(new)
    return [k for k in b if k in a and a[k][0] != b[k][0] and a[k][1] == b[k][1]]


# ---------- 照数字写英文 ----------

SHARES = (
    (0.10, 'a tenth'), (0.167, 'a sixth'), (0.20, 'a fifth'), (0.25, 'a quarter'), (0.333, 'a third'), (0.40, 'two fifths'),
    (0.50, 'half'), (0.60, 'three fifths'), (0.667, 'two thirds'), (0.75, 'three quarters'), (0.80, 'four fifths'), (0.90, 'nine tenths'),
)
STILL_SIZE = {
    '脸部': 'close-up', '胸上': 'medium shot', '腰上': 'medium shot', '膝上': 'medium long shot',
    '全身': 'full-length shot', '全景': 'wide shot', '局部': 'detail close-up',
}
CLIP_SIZE = {
    '脸部': 'close-up', '胸上': 'chest-up', '腰上': 'waist-up', '膝上': 'knee-up',
    '全身': 'full-length', '全景': 'wide full-length', '局部': 'detail close-up',
}
EYES = {
    '看镜头': 'her eyes are steady on the lens',
    '看画左': 'her eyes are turned toward screen left, past the lens',
    '看画右': 'her eyes are turned toward screen right, past the lens',
    '看下': 'her eyes are open and lowered toward the floor',
    '看上': 'her eyes are open and raised above the lens',
    '闭': 'her eyes are closed',
}
EYES_KEEP = {
    '看镜头': 'Her eyes stay on the lens and she blinks once',
    '看画左': 'Her eyes stay turned toward screen left and she blinks once',
    '看画右': 'Her eyes stay turned toward screen right and she blinks once',
    '看下': 'Her eyes stay lowered and she blinks once',
    '看上': 'Her eyes stay raised and she blinks once',
    '闭': 'Her eyes stay closed',
}
MOUTH = {'闭': 'her lips are softly closed', '微张': 'her lips are slightly parted', '张': 'her mouth is open'}
MOUTH_KEEP = {
    '闭': 'Her lips stay softly closed for the whole shot and she breathes quietly through her nose',
    '微张': 'Her lips stay slightly parted for the whole shot',
    '张': 'Her mouth stays relaxed and open for the whole shot',
    HIDDEN: 'Whenever her mouth is in view, her lips are softly closed',
}
OTHER_REFS = {
    'body': 'gives only her body proportions: the width of her shoulders, her bust, waist and hips and the length of her legs',
    'hand': 'gives only the shape of her hands',
    'garment': 'gives only the cut, colour and fabric of her clothes',
}


def _sentences(parts: Iterable[str]) -> str:
    clean = (p.strip() for p in parts if p and p.strip())
    return ' '.join(p[0].upper() + p[1:] + ('' if p[-1] in '.!?>' else '.') for p in clean)


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ', and ' + items[-1]


def _an(words: str) -> str:
    return f'{"an" if re.match(r"[aeiou8]|1[18](?!\d)", words) else "a"} {words}'


def _share(x: float) -> str:
    return min(SHARES, key=lambda s: abs(s[0] - x))[1]


def _metres(x: float) -> str:
    return f'{x * 100:.0f} centimetres' if x < 1 else f'{x:g} metres'


def _hand(deg: float) -> str:
    """The camera on her own left sees her pointing toward screen left, so one word serves both."""
    return 'left' if deg > 0 else 'right'


def _height_en(bundle: Bundle, geo: Mapping[str, float]) -> str:
    off = geo['camera']
    if abs(math.degrees(math.atan(off / bundle.shot['camera']['distance_m']))) <= 3.5:
        return 'from her own eye height'
    if abs(off) <= 0.1:
        return f'from just {"above" if off > 0 else "below"} her own eye height'
    if off > 0:
        return f'from above her eye height, about {bundle.shot["shoot"]["camera_height_m"]:.2g} metres off the floor'
    mark = shots.landmark(off, geo['floor'])[2]
    return f'from the height of {mark}' if mark != 'the soles of her shoes' else 'from just above the floor'


def _straight_on(shoot: Mapping[str, Any]) -> bool:
    return shoot['face_start'] == '正脸' and abs(shoot['azimuth_deg']) <= 8 and abs(shoot['pitch_deg']) < 5


def _camera_en(bundle: Bundle, geo: Mapping[str, float]) -> list[str]:
    """Lens, distance, height, side and tilt."""
    cam, shoot = bundle.shot['camera'], bundle.shot['shoot']
    size = STILL_SIZE[shoot['frame']]
    if shoot['frame'] == '脸部' and geo['height'] < 0.2:
        size = 'extreme close-up'
    lens = f'{cam["lens_mm"]:g} mm lens'
    first = f'it is {_an(size)}{" straight on" if _straight_on(shoot) else ""} through {_an(lens)} {_height_en(bundle, geo)}, {_metres(cam["distance_m"])} away'
    return [first + _crop_en(shoot, geo), *_side_en(shoot), *_framing_en(bundle, geo)]


def _crop_en(shoot: Mapping[str, Any], geo: Mapping[str, float]) -> str:
    if shoot['frame'] in ('胸上', '腰上', '膝上'):
        return f', framed from {shots.landmark(geo["bottom"], geo["floor"])[2]} up'
    if shoot['frame'] == '局部':
        return f', taking in an area about {_metres(round(geo["width"], 2))} wide'
    return ''


def _side_en(shoot: Mapping[str, Any]) -> list[str]:
    a, out = shots.wrap_deg(shoot['azimuth_deg']), []
    size, hand = abs(a), _hand(a)
    if 8 < size <= 20:
        out.append(f'the camera stands a little toward her own {hand} side, about {size:g} degrees off the front of her body')
    elif 20 < size <= 65:
        out.append(f'the camera stands at her front {hand}, about {size:g} degrees round from the front of her body toward her own {hand} side')
    elif 65 < size <= 115:
        out.append(f'the camera stands at her own {hand} side, about {size:g} degrees round from the front of her body')
    elif 115 < size <= 165:
        out.append(f'the camera stands behind her toward her own {hand} side, about {size:g} degrees round from the front of her body')
    elif size > 165:
        out.append('the camera stands directly behind her')
    tilt = shoot['pitch_deg']
    if abs(tilt) >= 5:
        out.append(f'the camera is tilted {"down at her from above" if tilt > 0 else "up at her from below"} by about {abs(tilt):g} degrees')
    return out


def _framing_en(bundle: Bundle, geo: Mapping[str, float]) -> list[str]:
    """What is inside the frame and how large she is in it, worked out from lens, distance, sensor and height."""
    shoot, floor = bundle.shot['shoot'], geo['floor']
    frame, room = shoot['frame'], geo['top'] - shots.HAIR_TOP_M
    if frame == '局部':
        return []
    if frame in shots.WHOLE_FIGURE:
        return [
            'her whole figure is inside the frame, from the top of her hair to the soles of her shoes, with clear space above her hair and clear floor below her shoes',
            f'she takes up about {_share((shots.HAIR_TOP_M - floor) / geo["height"])} of the frame height, and her head about {_share(geo["head"])}',
        ]
    out = []
    if frame == '脸部':
        top = shots.landmark(geo['top'], floor)[2] if room < 0 else 'just above her hair'
        low = 'just above her lips' if shoot['mouth_start'] == HIDDEN else shots.landmark(geo['bottom'], floor)[2]
        out.append(f'the frame runs from {top} at the top edge to {low} at the bottom edge')
    elif room < 0:
        out.append('the top edge of the frame just trims the top of her hair')
    else:
        gap = 'only a narrow strip' if room < 0.03 else 'a small clear strip' if room < 0.07 else "a full hand's width" if room < 0.14 else 'a wide band'
        out.append(f'{gap} of space lies between the top of her hair and the top edge of the frame')
    size = 'her head is larger than the frame' if geo['head'] > 1 else f'her head takes up about {_share(geo["head"])} of the frame height'
    if shoot['eyes_start'] != HIDDEN:
        down = geo['top'] / geo['height']
        size += ', and her eyes sit ' + ('close to the top edge' if down < 0.13 else f'about {_share(down)} of the way down the frame'.replace('half of the way', 'half way'))
    out.append(size)
    if geo['bottom'] < -0.3 and geo['width'] > 0.45 and abs(shoot['azimuth_deg']) <= 65:
        out.append('both shoulders are inside the frame' + (', with open space on the left and on the right of her' if geo['width'] > 0.8 else ''))
    return out


def _face_en(bundle: Bundle) -> list[str]:
    """Where her body and face point at the first frame, then her eyes and mouth."""
    shoot = bundle.shot['shoot']
    a, face = shots.wrap_deg(shoot['azimuth_deg']), shoot['face_start']
    size, point = abs(a), _hand(a)
    if face == HIDDEN:
        return []
    out = []
    if 20 < size <= 65:
        out.append(f'her body is turned about {size:g} degrees toward screen {point}')
    elif 65 < size <= 115:
        out.append(f'her body is side on, turned toward screen {point}')
    elif size > 115:
        out.append('her back is toward the camera')
    if face == '背面':
        return [*out, 'the back of her head is toward the lens and her face stays out of view']

    yaw = shots.face_yaw(shoot)
    turn = shots.wrap_deg(a - yaw)
    near, turned = _hand(yaw), f'her head is turned toward her own {_hand(turn)}' if abs(turn) > 12 else ''
    if face == '正脸' and turned:
        line = f'{turned} until her whole face meets the lens evenly, both cheeks equally wide'
    elif face == '正脸':
        line = f'her face is {"" if abs(yaw) <= 8 else "almost "}straight to the lens'
    else:
        side = f'in three-quarter view from her own {near}, her {near} cheek nearer to the lens and' if face.endswith('三分') else f'in clean {near} profile,'
        line = f'{turned + ", and " if turned else ""}her face is {side} her nose pointing toward screen {near}'
    now = [words for words in (EYES.get(shoot['eyes_start']), MOUTH.get(shoot['mouth_start'])) if words]
    return [*out, line, ' and '.join(now)]


def _likeness_en(bundle: Bundle, geo: Mapping[str, float]) -> str:
    """Only the features the frame shows; a silhouette or a closed eye gets no words that would pull them back."""
    shoot = bundle.shot['shoot']
    if not _lit(bundle) or shoot['face_start'] in shots.FACELESS:
        return ''
    she = character()
    parts = [she['cheeks']]
    if geo['bottom'] < -0.12:
        parts.append(she['chin'])
    if shoot['eyes_start'] not in (HIDDEN, '闭'):
        parts.append(she['eyes'])
    return f'preserve her original {", ".join(parts)} and {she["skin"]}'


def _dark_en(bundle: Bundle) -> str:
    """No key and no fill: said outright, or the engine lights her face by habit."""
    if _lit(bundle) or bundle.shot['shoot']['frame'] == '局部':
        return ''
    return 'she is a dark silhouette against what is behind her, her features lost in deep shadow'


def still_recipe(bundle: Bundle, refs: dict) -> dict:
    shot, shoot, en = bundle.shot, bundle.shot['shoot'], bundle.look['en']
    geo, keys, still = _geo(bundle), _still_refs(bundle, refs), shoot['still_en']
    width, height = shoot['canvas']
    faced = shoot['face_start'] not in shots.FACELESS
    face = next((n for n, k in enumerate(keys, 1) if refs[k]['role'] in FACE_ROLES), None)
    others = [
        f'image {n} {OTHER_REFS[refs[k]["role"]]}' + (f'; her face comes from image {face} alone' if face else '')
        for n, k in enumerate(keys, 1) if refs[k]['role'] in OTHER_REFS
    ]
    garments, jewelry, hair = _garments(bundle, geo), _jewelry(bundle), ''
    if shoot['frame'] != '局部':
        hair = (f'her hairstyle is different from image {face}: ' if face else 'she has ') + en['hair']
        if geo['top'] < 0.085:
            hair = f'only the sides of her hair are inside the frame: {en["hair"]}'
    near = faced and _lit(bundle) and shoot['frame'] not in (*shots.WHOLE_FIGURE, '局部')
    alone = any(w in shot['continuity']['order'] for w in shots.SINGLE_PERSON_TERMS)
    prompt = trigger() + _sentences([
        f'{_an("horizontal" if width > height else "vertical")} live-action music video frame of {_an(character()["who"]).lower()}' + (f', exactly the same woman as in image {face}' if face else ''),
        *_camera_en(bundle, geo),
        still['pose'],
        *_face_en(bundle),
        still['scene'],
        still['light'],
        _dark_en(bundle),
        _likeness_en(bundle, geo),
        *others,
        hair,
        f'she wears {_list(jewelry)}' if jewelry else '',
        f'she wears {_list(garments)}' if garments else '',
        still['detail'],
        f'natural skin texture with fine pores and a few flyaway hairs, {en["makeup"]}' if near else '',
        'focus precisely on her eyes' if near and shoot['eyes_start'] not in (HIDDEN, '闭') else '',
        'clean single exposure, neutral white balance, restrained saturation, true deep blacks that keep detail' + (', she is the only person in this shot' if alone else ''),
    ])
    return {
        'prompt': prompt, 'refs': _ref_rows(keys, refs), 'width': width, 'height': height,
        'steps': STILL_STEPS, 'weight': LORA_WEIGHT, 'control': shoot['control'],
    }


def _view_en(shoot: Mapping[str, Any]) -> tuple[str, str]:
    """('frontal ', '') or ('', ' from her front left …'), for "a chest-up frontal view of <Subject 1> from …"."""
    a, face = abs(shots.wrap_deg(shoot['azimuth_deg'])), shoot['face_start']
    hand = _hand(shots.wrap_deg(shoot['azimuth_deg']))
    if face == HIDDEN:
        return '', ''
    if face == '背面':
        return '', ' from behind'
    if face != '正脸':
        near = 'left' if face.startswith('左') else 'right'
        return ('three-quarter ', f' from her own {near}') if face.endswith('三分') else (f'{near}-profile ', '')
    return ('frontal ', '') if a <= 8 else ('almost frontal ', '') if a <= 20 else ('', f' from her front {hand} with her face turned to the lens')


def _eyes_move(bundle: Bundle) -> tuple[str, str]:
    """(during the move, afterwards). The sheet has no field for the last frame, so its Chinese verb decides."""
    shoot, verb = bundle.shot['shoot'], bundle.shot['action']['verb']
    if '闭眼' in verb:
        return 'her eyelids close softly with this move and stay closed to the last frame', ''
    if re.search('抬眼|抬起眼', verb):
        return 'her eyelids lift and her eyes rise to the lens', 'her eyes stay on the lens'
    if _turns(shoot):
        meet = ' until her eyes meet the lens' if re.search('看.{0,2}镜头|对.{0,1}镜头', verb) else ''
        return f'her eyes lead the turn and her head follows{meet}', ''
    return '', EYES_KEEP.get(shoot['eyes_start'], '')


def clip_recipe(bundle: Bundle, refs: dict) -> dict:
    """`refs` are the pictures after the approved still, which is always <Picture 1> and the first frame."""
    if shots.is_cover(bundle.shot):
        raise ValueError('这一镜是封面，只有一张图，没有视频')
    shot, shoot, en, geo = bundle.shot, bundle.shot['shoot'], bundle.look['en'], _geo(bundle)
    if shot['recipe'] not in TIERS:
        raise ValueError(f'档位 {shot["recipe"]} 没有一遍出片的参数')
    clip, still, extra = shoot['clip_en'], shoot['still_en'], _clip_refs(bundle, refs)
    sung, size = shot['singing']['on'], CLIP_SIZE[shoot['frame']]
    adjective, tail = _view_en(shoot)
    view = f'{_an(f"{size} {adjective}view")} of <Subject 1>'
    lens = _an(f'{shot["camera"]["lens_mm"]:g} mm lens')
    wears = [en['hair']] if shoot['frame'] != '局部' else []
    wears += ['healthy natural skin with fine pores and slight tone variation', *_garments(bundle, geo), *_jewelry(bundle)]
    moving, keeping = _eyes_move(bundle)
    voice = (
        '<Audio 1> is the voice of <Subject 1> (S1) and is reused as the complete audio track.' if sung
        else '<Audio 1> is the quiet production sound of the scene and is reused as the complete audio track.'
    )
    pictures = [(n, refs[key], side) for n, (key, side) in enumerate(extra.items(), 2)]
    lines = [
        'subject_definitions:',
        f'<Subject 1> is the adult woman in <Picture 1>, with {_list(wears)}.',
        f'<Picture 1> is the first frame of [Shot 1], {view}{tail}.',
        *(f'<Picture {n}> is a separate photograph of <Subject 1> and gives only {_picture_job(ref, side)}.' for n, ref, side in pictures),
        voice,
        '',
        'summary:',
        '[keyframe completion + reference generation + audio reuse] Starting from <Picture 1>, <Subject 1> '
        + ('sings one line of <Audio 1>' if sung else 'makes one move while <Audio 1> plays')
        + f' in one continuous {size} shot. ' + _sentences([clip['action']]),
        '',
        'retention_analysis:',
        '<Subject 1> (appears in [Shot 1]): fully_preserved - her face, its left-right asymmetry, skin tone, hair, costume and jewelry stay exactly as defined.',
        '<Picture 1> ([Shot 1] first frame): fully_preserved - the opening composition, pose and lighting are retained.',
        *(f'<Picture {n}> (reference for {"the back of her" if side == "背面" else "one side of her face"}): partially_preserved - only {_picture_job(ref, side)} is used; the pose, clothes, light and background come from <Picture 1>.' for n, ref, side in pictures),
        "<Audio 1>: fully_copy - <Audio 1> is reused 1:1 as the target video's complete final audio track.",
        '',
        'detailed_description:',
        'The target video is a live-action music-video shot with clean neutral colour, true deep blacks that keep detail and realistic skin texture.',
        '[Shot 1] ' + _sentences([
            f'the shot begins from <Picture 1>, {view} through {lens} {_height_en(bundle, geo)}, {_metres(shot["camera"]["distance_m"])} away' + (f', seen{tail}' if tail else ''),
            *_side_en(shoot), *_framing_en(bundle, geo)[:1], still['pose'], *_face_en(bundle), still['scene'], still['light'], _dark_en(bundle),
        ]),
        _sentences([clip['action'], moving]),
    ]
    if sung:
        lines.append(
            f'<Subject 1> (S1) then sings the line reused from <Audio 1>, <d>{clip["sung"].strip()}</d> '
            + _sentences(['her mouth follows the voice syllable by syllable', clip['mouth'], 'her upper teeth show naturally when her mouth opens, and the line of her jaw tightens and releases with the voice'])
        )
    lips = 'as the line ends, her lips close softly' if sung else MOUTH_KEEP[shoot['mouth_start']] if shoot['face_start'] not in shots.FACELESS or _turns(shoot) else ''
    lines += [
        _sentences([
            lips, clip['end'], keeping,
            'the lights and everything behind her keep the same position, brightness and colour from the first moment to the last',
            shots.CAMERA_MOVES[shot['camera']['move']],
        ]),
        '',
        'overall_soundscape:',
        'The copied ambience layer from <Audio 1> continues throughout the target video: ' + ('only the short breaths between the sung phrases.' if sung else 'a quiet studio.'),
        '',
        'non_diegetic_music:',
        'N/A',
    ]
    profile, mode = TIERS[shot['recipe']]
    return {
        'prompt': '\n'.join(lines) + '\n', 'refs': _ref_rows(extra, refs), 'profile': profile, 'mode': mode,
        'start': shot['time']['edit_in_frame'] - shot['time']['head'], 'frames': shot['time']['gen_frames'],
    }


def _picture_job(ref: Mapping[str, Any], side: str) -> str:
    return {
        '正脸': 'the front of her face',
        '左三分': 'her face in three-quarter view from her own left',
        '右三分': 'her face in three-quarter view from her own right',
        '左侧脸': 'the left profile of her face',
        '右侧脸': 'the right profile of her face',
        '背面': 'the back of her head' if ref['role'] in FACE_ROLES else 'the back of her body',
    }[side]
