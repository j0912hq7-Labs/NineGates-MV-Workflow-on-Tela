"""LMV / one local reference studio. Python 3.12+, Windows, stdlib. No server."""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


from contextlib import contextmanager
import argparse
import datetime
import errno
from fractions import Fraction
import hashlib
import importlib
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess as sp
import sys
import time
import traceback
import wave

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

ROOT = TOOLS.parents[1]
SYS = ROOT / 'system'
MODELS = ROOT / 'assets/models/tela'
JOBS = ROOT / 'var/jobs'

import flow  # noqa: E402
import job_proc  # noqa: E402
import line  # noqa: E402
import rights  # noqa: E402
import shots  # noqa: E402
import state_db  # noqa: E402
import identity_eval  # noqa: E402
import words  # noqa: E402

os.environ.update(job_proc.temp_env(ROOT))

AUDIO_STYLES = ('auto', 'a', 'b', 'c', 'legacy')

EIGHT_PARTS_ALIASES = {
    '腰和接缝': '腰和衣服接缝',
    '膝': '膝盖',
    '脚与地面': '脚与地面接触处',
}

FORBIDDEN_PROJECT_DRIVES = frozenset(site_policy.DRIVES)
PROTECTED_P_DIR_RELPATHS = (
    *site_policy.ROOT_DIRS,
    'assets/music',
    'assets/previz',
    'archive/audit',
    '.planning',
)
PROTECTED_PART_SUBSTRINGS = (
    *site_policy.PART_SUBSTRINGS_LOW,
)

ANATOMY_DEFECT_TERMS = (
    '脱出鞋',
    '脚鞋分离',
    '腿鞋融合',
    '多指',
    '六指',
    '断指',
    '少指',
    '多肢',
    '断肢',
    '穿模',
    '扭曲',
    '畸形',
    '不合格',
    '缺陷',
    '废片',
)

ACCESSORY_DEFECT_TERMS = (
    '戴反',
    '左右反',
    '镜像翻转',
    '耳垂耳钉',
    '耳垂有耳钉',
    '耳垂有钉',
    '新增耳钉',
    '多出耳钉',
    '多一颗耳钉',
    '缺银球',
    '银球缺失',
    '漏了耳',
    '漏掉耳',
    '漏耳',
    '缺耳',
    '缺银链',
    '银链缺失',
    '缺素圈',
    '素圈缺失',
    '配饰缺失',
    '配饰戴反',
    '配饰错误',
    '配饰不对',
    '配饰不符',
    '配饰错',
    '戒指跑位',
    '戒指错',
    '没戴',
    '漏戴',
)

ACCESSORY_DEFECT_RE = re.compile(
    r'(?:(?<!无)(?<!未见)(?:漏了|漏掉|漏戴|缺失|丢了|少了|没戴).{0,8}(?:耳|银球|银链|素圈|戒指|配饰))'
    r'|(?:(?:耳骨|耳钉|银球|银链|素圈|戒指|配饰).{0,6}(?:缺失|漏了|丢了|不对|不符|错误|戴反|跑位|消失))'
)

ACCESSORY_UNCHECKED_TERMS = (
    '配饰未检查',
    '配饰未查',
    '未核配饰',
    '没看配饰',
)

CLIP_APPROVAL_GATE_NAMES = set(state_db._CLIP_SELECTION_GATES)
MASTER_APPROVAL_GATE_NAMES = set(state_db._MASTER_DELIVER_GATES) | {'终版'}
_MACHINE_ONLY_CLIP_CHECKS = frozenset({'flash', 'tone', 'audio_xcorr', 'mouth_motion', 'multi_person'})

# command: (module, arguments it always gets, what it is for)
FORWARDED_TOOLS: dict[str, tuple[str, list[str], str]] = {
    'review': ('review', [], '量一张图或一条视频里的脸像不像她'),
    'cuts': ('cuts', [], '查剪辑表'),
    'lint': ('lint', [], '查提示词和参数'),
    'gates': ('gates', [], '查一条视频的闪光、明暗、嘴和声音'),
    'shots': ('shots', [], '查分镜单'),
    'clean': ('clean', [], '列出能清理的文件；删之前要用户点头'),
    'learn': ('learn', [], '查以前的教训，记一条新的'),
    'doctor': ('doctor', [], '给技能、手册和工具做体检'),
    'sync-skills': ('sync_skills', [], '把技能更新到几个客户端'),
    'beats': ('beats', [], '量歌、分段、做时间表'),
    'piece': ('piece', [], '片子只用歌的一段：切出这一段，逐采样核对'),
    'readtest': ('readtest', [], '读话测试：发题、收卷、打分。过了线的一端才开模型读法'),
    'align': ('align', [], '对一句词每个字的时间'),
    'subs': ('subs', [], '出字幕文件，查字幕文件'),
    'mg': ('mg', [], '渲歌词和标题的动画层，查动画层'),
    'previz': ('render_shot', ['--mode', 'previz'], '渲三维白模'),
    'render3d': ('render_shot', ['--mode', 'render3d'], '渲三维物件和光'),
    'matte': ('matte', [], '抠人'),
    'track': ('track', [], '跟踪画面里的点、屏幕和脸'),
    'post': ('post', [], '合成、调色、出整片'),
    'deliver': ('deliver', [], '压交付文件，查交付文件'),
}
NO_FILM = ('gates', 'clean', 'learn', 'sync-skills', 'align', 'subs', 'readtest')
LINE_HELP = '''做片子走这几条，先跑 next：
  next   读他的新回话，说做到哪、下一条命令是什么
  book   读话的 AI 报：他那条话的第几句是什么意思（程序核出处）
  show   做一张卡，给他看、等他回编号
  decide 代办：他在代办卡上交给你的那一步，由你定
  halt   你自己叫停正在跑的显卡活
  still  照他点过头的单子出定妆图
  video  照他点过头的单子出视频
  audit  把账上的原话和选过的文件重新核一遍
  evals  跑全部测试

技术试拍：LMV.cmd trial still|video 作业名 --prompt …，要先 show trial。出来的东西进不了片子。'''


def require(value, message):
    if not value:
        raise ValueError(message)


def read(path):
    try:
        return json.loads(Path(path).read_text('utf-8-sig'))
    except ValueError as exc:  # cut off or not JSON: without the name nobody knows which file to look at
        raise ValueError(f'{path} 读不出来，内容不完整或者写错了：{exc}') from exc


def _put(path, data, move):
    """The whole file or none of it: written beside its place, on the disk, and only then given its name."""
    target = Path(path)
    tmp = target.with_name(f'{target.name}.tmp.{os.getpid()}')
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    try:
        with tmp.open('wb') as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        move(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def save(path, data):
    """A new file. One that exists is never overwritten: on Windows os.rename refuses it."""
    _put(path, data, os.rename)


def write_json_atomic(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    _put(path, data, os.replace)


def sha(p):
    with Path(p).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def checked(row, full=True):
    raw = Path(row['path'])
    p = raw if raw.is_absolute() else (ROOT / raw)
    require(p.is_file() and p.stat().st_size == row['bytes'], f'缺失或尺寸不符 {p}')
    if full:
        require(sha(p) == row['sha256'], f'文件校验失败 {p}')
    return p


def asset(k, full=False):
    return checked(DB['assets'][k], full)


# 可以没有的两样：自己训练的角色 LoRA，自己编译的带结构控制的出图引擎
OPTIONAL_ASSETS = {
    'image.id3250': '角色 LoRA',
    'sd.q21fun': '带结构控制的出图引擎（要自己编译，见 patches\\README.md）',
}


def unregistered(k):
    """登记表里的占位行：没有这一行，或字节数是 0（还没登记的角色母图、角色 LoRA）。"""
    row = DB['assets'].get(k)
    return row is None or int(row.get('bytes') or 0) == 0


def on_disk(k):
    raw = Path(DB['assets'][k]['path'])
    return (raw if raw.is_absolute() else (ROOT / raw)).is_file()


def first_run_report(character=True):
    """这个工作区还缺什么才能开工；不缺就返回空表。只看文件在不在，大小和哈希由 check、doctor 核。"""
    core = ('ffmpeg', 'ffprobe', 'tela', 'sd')
    engines = [k for k in core if k in DB['assets'] and not on_disk(k)]
    models = [
        k
        for k in DB['assets']
        if k not in core and k not in OPTIONAL_ASSETS and not k.startswith('anchor.') and not on_disk(k)
    ]
    lines = []
    if engines:
        lines.append(f'引擎和媒体工具缺 {len(engines)} 个（{"、".join(engines)}）：跑 install.cmd')
    if models:
        lines.append(f'模型缺 {len(models)} 个（{"、".join(models)}）：跑 install.cmd -Models')
    if character and unregistered('anchor.head-flat'):
        lines.append('还没登记角色母图：照 INSTALL.md 第 5 节跑 install.cmd -Character')
    return lines


class NotInstalled(Exception):
    """这个工作区还没装齐。lines 写着缺什么、该跑哪条命令。"""

    def __init__(self, lines):
        super().__init__('这个工作区还没装齐：' + '；'.join(lines))
        self.lines = list(lines)


def stop_if_not_installed(character=True):
    lack = first_run_report(character)
    if lack:
        raise NotInstalled(lack)


def inspect_media(p):
    return json.loads(
        sp.check_output(
            [asset('ffprobe'), '-v', 'error', '-show_streams', '-show_format', '-of', 'json', p]
        )
    )


def duration(p) -> float:
    """Seconds of a media file. Some containers write it for the file and not for the picture track."""
    return float(inspect_media(p)['format']['duration'])


def stream(p, kind):
    streams = [s for s in inspect_media(p)['streams'] if s['codec_type'] == kind]
    require(len(streams) == 1, f'{p} 必须有且仅有一个 {kind} 流')
    return streams[0]


def validate_clip(p, w, h, n):
    data = json.loads(
        sp.check_output(
            [
                asset('ffprobe'),
                '-v',
                'error',
                '-count_frames',
                '-select_streams',
                'v',
                '-show_streams',
                '-of',
                'json',
                p,
            ]
        )
    )
    require(len(data['streams']) == 1, '需单视频轨')
    s = data['streams'][0]
    require(
        (s['width'], s['height'], int(s.get('nb_read_frames', -1))) == (w, h, n)
        and Fraction(s['avg_frame_rate']) == Fraction(24, 1)
        and abs(float(s.get('duration', -1)) - n / 24) < 1 / 240,
        f'视频不匹配 {p}',
    )
    pts = json.loads(
        sp.check_output(
            [
                asset('ffprobe'),
                '-v',
                'error',
                '-select_streams',
                'v',
                '-show_entries',
                'frame=best_effort_timestamp_time',
                '-of',
                'json',
                p,
            ]
        )
    )['frames']
    require(
        len(pts) == n
        and all(abs(float(row['best_effort_timestamp_time']) - idx / 24) < 0.0002 for idx, row in enumerate(pts)),
        '逐帧 PTS 断裂或不在 24 fps 时钟上',
    )
    return {
        k: s.get(k)
        for k in (
            'width',
            'height',
            'nb_frames',
            'nb_read_frames',
            'pix_fmt',
            'avg_frame_rate',
            'duration',
            'start_time',
            'color_space',
            'color_range',
        )
    }


def path_id(name):
    require(
        re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]{0,47}', name) and not Path(name).is_reserved(),
        '任务名需为安全英文短名',
    )
    p = JOBS / name
    require(p.resolve().parent == JOBS.resolve() and p.resolve() == p, '拒绝重解析路径')
    return p


def _reject_raw_forbidden_drive(raw_path: str | os.PathLike[str], label: str = '路径') -> None:
    """Reject `C:`, `E:`, `F:` prefixes in-memory BEFORE `Path.resolve()` touches any volume."""
    s = str(raw_path).strip().lstrip('\\\\?\\')
    if len(s) >= 2 and s[1] == ':' and s[0].isalpha():
        raw_drv = s[:2].upper()
        require(raw_drv not in FORBIDDEN_PROJECT_DRIVES, f'严禁在受限盘符 {raw_drv} 访问或写入{label} (Hard Rule 19): {raw_path}')
    drv_prop = Path(str(raw_path)).drive.upper()
    if drv_prop:
        require(drv_prop not in FORBIDDEN_PROJECT_DRIVES, f'严禁在受限盘符 {drv_prop} 访问或写入{label} (Hard Rule 19): {raw_path}')


def assert_safe_project_dir(p: Path) -> Path:
    """Block `C:`/`E:`/`F:` (pre- and post-resolve), `..` traversal, and protected P-class directories."""
    _reject_raw_forbidden_drive(p, '项目状态')
    resolved = p.resolve()
    drv = resolved.drive.upper()
    require(drv not in FORBIDDEN_PROJECT_DRIVES, f'严禁在受限盘符 {drv} 读写项目状态 (Hard Rule 19): {resolved}')
    require(drv == ROOT.resolve().drive.upper(), f'项目目录必须位于工作区盘符 {ROOT.drive}: {resolved}')

    for part in resolved.parts:
        low_part = part.lower()
        for sub in PROTECTED_PART_SUBSTRINGS:
            require(sub not in low_part, f'受保护资产目录 ({sub}) 只读，严禁作为项目目录: {resolved}')
        require(not site_policy.has_protected_prefix(part), f'受保护歌曲作品目录只读，严禁作为项目目录: {resolved}')

    root_res = ROOT.resolve()
    for rel in PROTECTED_P_DIR_RELPATHS:
        prot = (root_res / rel).resolve()
        require(
            resolved != prot and not resolved.is_relative_to(prot),
            f'受保护目录 ({rel}) 只读，严禁作为项目写状态目录: {resolved}',
        )

    projects_root = (root_res / 'projects').resolve()
    scratch_root = (root_res / 'var' / 'cache').resolve()
    allowed = (
        (resolved.is_relative_to(projects_root) and resolved != projects_root)
        or (resolved.is_relative_to(scratch_root) and resolved != scratch_root)
    )
    require(
        allowed,
        f'项目目录必须位于 <LMV>\\projects\\<项目ID>（或测试区 var\\cache\\...）: {resolved}',
    )
    return resolved


def resolve_project_dir(project_arg) -> Path:
    """The folder of a named film. Without a name there is no film: a built-in one took the work of another film for its own."""
    raw = str(project_arg or '').strip()
    require(raw, '没写是哪部片子，加上 --project 名字（projects 里的文件夹名）')
    _reject_raw_forbidden_drive(raw, '项目状态')
    raw_parts = Path(raw).parts
    require('..' not in raw_parts, f'拒绝含 .. 的项目路径遍历: {raw!r}')
    cand = Path(raw)
    if cand.is_absolute():
        return assert_safe_project_dir(cand)
    if '/' in raw or '\\' in raw:
        return assert_safe_project_dir(ROOT / cand)
    require(
        not any(ch in raw for ch in '<>:"/\\|?*')
        and not any(ord(ch) < 32 for ch in raw)
        and raw not in ('.', '..')
        and not Path(raw).is_reserved(),
        f'非法项目 ID: {raw!r}',
    )
    if (ROOT / raw).exists() and not (ROOT / 'projects' / raw).exists():
        assert_safe_project_dir(ROOT / raw)
    return assert_safe_project_dir(ROOT / 'projects' / raw)


def project_file(name, project_dir):
    require(re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', name), '提示词文件名无效')
    p = Path(project_dir) / 'prompts' / (name + '.txt')
    require(p.is_file(), f'缺少提示文件 {p}')
    return p


def cmdstrings(a):
    return [str(t) for t in a]


def ffmpeg(args):
    cmd = cmdstrings([asset('ffmpeg'), '-nostdin', '-v', 'error', '-n', *args])
    sp.run(cmd, check=True)
    return cmd


def res():
    """Return free MiB for `ram`, `commit`, `workspace` (D:), and `system` (C:).

    Enforces `system >= 4096` MiB (4 GiB C: floor, Hard Rule 18 / Defect #1).
    """
    return job_proc.system_resources(ROOT, enforce=True, min_system_mib=job_proc.MIN_SYSTEM_DRIVE_MIB)


@contextmanager
def single_gpu(job_name='lmv', *, wait: bool = True, poll_s: float = 0.5):
    lock_path = ROOT / 'var/gpu.lock'
    host = os.environ.get('LMV_HOST', 'lmv')
    init_params = inspect.signature(job_proc.GpuLock.__init__).parameters
    if 'wait' in init_params:
        kwargs = {'host': host, 'job': job_name, 'wait': wait}
        if 'poll_s' in init_params:
            kwargs['poll_s'] = poll_s
        with job_proc.GpuLock(lock_path, **kwargs) as lk:
            yield lk
        return

    while True:
        lk = job_proc.GpuLock(lock_path, host=host, job=job_name)
        try:
            lk.acquire()
            break
        except job_proc.GpuLockBusyError:
            if not wait:
                raise
            time.sleep(poll_s)
    try:
        yield lk
    finally:
        lk.release()


def environment(dest):
    base_env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(('TELA_', 'H3_', 'COMFYUI_', 'SDCPP_', 'LMV_Q21_'))
    }
    env = job_proc.temp_env(ROOT, base_env)
    cache = ROOT / 'var/cache'
    for p in (cache / 'tela', cache / 'cuda', ROOT / 'var/spill'):
        p.mkdir(exist_ok=True, parents=True)
    env.update(
        TELA_MODELS=str(MODELS),
        TELA_OFFLINE='1',
        COMFYUI_MODELS='off',
        HF_HUB_CACHE='off',
        HF_HUB_OFFLINE='1',
        TRANSFORMERS_OFFLINE='1',
        TELA_FFMPEG=str(asset('ffmpeg')),
        TELA_FFPROBE=str(asset('ffprobe')),
        TELA_SPILL_DIR=str(ROOT / 'var/spill'),
        TELA_OUTPUT_DIR=str(dest),
        TELA_CACHE=str(cache / 'tela'),
        CUDA_CACHE_PATH=str(cache / 'cuda'),
        OMP_NUM_THREADS='4',
        GGML_CUDA_DISABLE_GRAPHS='1',
    )
    return env


def _verify_balanced_d_tags(txt: str) -> int:
    """Verify exact balanced, non-nested `<d>...</d>` tag pairs and non-empty dialogue spans."""
    tokens = list(re.finditer(r'<(/?)d>', txt))
    if not tokens:
        require('<d' not in txt and '</d' not in txt, '提示词存在残缺的 <d> 或 </d> 标签')
        return 0
    depth = 0
    open_end = 0
    pairs = 0
    for m in tokens:
        is_close = m.group(1) == '/'
        if not is_close:
            require(depth == 0, '提示词 <d>...</d> 标签禁止嵌套或漏写闭合 </d>')
            depth = 1
            open_end = m.end()
        else:
            require(depth == 1, '提示词出现未配对的闭合 </d> 标签')
            inner = txt[open_end : m.start()].strip()
            require(bool(inner), '提示词 <d>...</d> 内部歌词不能为空')
            depth = 0
            pairs += 1
    require(depth == 0, '提示词 <d>...</d> 标签未闭合')
    return pairs


def validate_audio_prompt_style(txt: str, audio_style: str = 'auto', pictures: int = 1) -> tuple[str, list[str]]:
    """Validate prompt audio tags per Section 3.6 styles `a`/`b`/`c`/`legacy`/`auto` (Defect #3)."""
    require(audio_style in AUDIO_STYLES, f'未知音频提示写法 {audio_style}')
    require(not txt.startswith('\ufeff'), '视频提示请用 UTF-8 无 BOM')
    require(
        {int(n) for n in re.findall(r'<Picture (\d+)>', txt)} == set(range(1, pictures + 1)) and '<Audio 2>' not in txt,
        f'提示词里写的参考图和真的传进去的 {pictures} 张对不上，或者写了第二路人声',
    )
    d_pair_count = _verify_balanced_d_tags(txt)

    has_audio1 = '<Audio 1>' in txt
    has_s1 = '(S1)' in txt
    has_d = d_pair_count > 0
    warnings: list[str] = []

    if audio_style == 'a':
        require(
            not has_audio1 and not has_s1 and not has_d,
            '写法 a (--audio drive.wav) 禁止包含 <Audio 1>、(S1) 或 <d>',
        )
        return 'a', warnings

    if audio_style == 'b':
        require(
            has_audio1 and not has_s1 and not has_d,
            '写法 b (--ref drive.wav --audio forced) 必须包含 <Audio 1> 且禁止包含 (S1) 或 <d>',
        )
        return 'b', warnings

    if audio_style == 'c':
        require(
            has_audio1 and has_s1 and has_d,
            '写法 c (--ref drive.wav --audio forced) 必须同时包含 <Audio 1>、(S1) 与 <d>...</d>',
        )
        return 'c', warnings

    if audio_style == 'legacy':
        require(has_audio1, 'legacy 模式提示词缺少 <Audio 1>')
        warnings.append(
            'legacy 提示词包含 <Audio 1> 但走 --audio drive.wav（Tela 0.5.25 该传法不创建 <Audio 1> 标签，V13 对照后迁移）'
        )
        return 'legacy', warnings

    # audio_style == 'auto'
    if not has_audio1:
        require(
            not has_s1 and not has_d,
            '未写 <Audio 1> 的写法 a 提示词不能混入 (S1) 或 <d>',
        )
        return 'a', warnings
    if has_s1 and has_d:
        return 'c', warnings
    if not has_s1 and not has_d:
        warnings.append(
            'auto 检测到旧版提示词含 <Audio 1> 且无 (S1)/<d>，按兼容 legacy (--audio drive.wav) 处理；如需写法乙请显式传 --audio-style b'
        )
        return 'legacy', warnings
    raise ValueError('提示词同时使用 <Audio 1> 时，(S1) 与 <d>...</d> 必须成对出现（写法 c）或同时省略（写法 b/legacy）')


def film_tier(project_dir: Path) -> str:
    """Who will see the film, by his own answer: internal is for him alone, release for anybody else."""
    return line.fm.audience(project_dir)


def tier_of(file: Path) -> str:
    """The tier of the film a file was made for. The programs that measure ask here, so that nobody has to tell them."""
    here, films = file.resolve(), ROOT / 'projects'
    name = here.relative_to(films).parts[0] if here.is_relative_to(films) else line.fm.recall(here.parent / 'plan.json').get('project')
    return film_tier(films / name) if name else 'internal'


def licence(project_dir: Path, sha256: str, kind: str = 'reference') -> tuple[str, str]:
    """(licence tier, release_ok) of a picture or recording the film is made from, as registry.json, credits.json or song.json has it."""
    import reel
    tier, about = reel._source(project_dir, sha256.lower(), kind)
    return ('internal', '待核') if about.get('unknown_lineage') else (tier, about['release_ok'])


def _lookup_asset_or_challenger(key: str) -> dict:
    if key in DB['assets']:
        return DB['assets'][key]
    if key == 'video.v3' and (SYS / 'config/challenger.json').is_file():
        chal = dict(read(SYS / 'config/challenger.json'))
        chal.setdefault('release_ok', '待核')
        chal.setdefault('role', 'candidate')
        chal.setdefault('license', 'MiniMax H3 Community License (excludes EU/UK/KR/US)')
        return chal
    raise ValueError(f'模型或组件键未在 registry.json 登记 (Hard Rule 20): {key!r}')


def _closed(keys) -> list[str]:
    """Those of these models that may not be used in a film for others."""
    rows = {k: _lookup_asset_or_challenger(k) for k in keys}
    return [k for k, row in rows.items() if row.get('release_ok') != '可' or row.get('role', 'production') != 'production']


STILL_ROLES = ('sd', 'image.qwen21', 'image.texture', 'text.shared8', 'image.id3250')
CONTROL_ROLES = ('sd.q21fun', 'image.control.qwen21fun')
CLIP_ROLES = ('tela', 'ffmpeg', 'ffprobe', 'video.vae', 'sound.vae', 'text.shared8', 'text.plato')


def roles_of(what: str) -> tuple[str, ...]:
    """The models every still, or every clip, is made with."""
    if what == 'still':
        return tuple(k for k in STILL_ROLES if k != 'image.id3250' or not unregistered(k))  # the character's own LoRA is optional
    return (*CLIP_ROLES, DB['video'][DB['default']])


def _boosters(profile: str, mode: str) -> list[str]:
    """The speed-up and upscaling models a clip of this kind needs on top."""
    return [k for k in (PROFILES[profile][3], 'up.3d' if mode != 'direct' else '') if k]


def models_ahead(project_dir: Path) -> list[str]:
    """Every model the film will be made with, as far as its sheets say. A cover is one picture and needs no clip."""
    import sheet
    film, need = line.fm.Film(project_dir), [*roles_of('still'), *roles_of('video')]
    for spec in (film.bundle(s).shot for s in film.shots if film.why('sheets', s) is None):
        need += [*(CONTROL_ROLES if spec['shoot'].get('control') else ()), *(() if shots.is_cover(spec) else _boosters(*sheet.TIERS.get(spec['recipe'], ('base16', 'direct'))))]
    return need


def need_open(project_dir: Path, keys) -> None:
    """One picture or clip of a film for others: the models it is made with have to be free for that."""
    closed = _closed(keys) if film_tier(project_dir) == 'release' else []
    require(not closed, f'这部片子会给别人看，{"、".join(closed)} 不准公开用，或者还没查清，这一步不能做。把这句告诉用户')


# portrait() picks the decoding in blocks itself, so what helps is where to look, not that it was picked.
SEAM_NOTE = '提醒：图是分块解码的。放大看脸中间有没有一条发紫的竖缝，有就在笔记里写 "问题": ["脸中间发紫"]'
_noted: set[str] = set()


def _remark(texts) -> None:
    """Each remark once: one command makes several pictures from one recipe."""
    for text in filter(None, texts):
        if text not in _noted:
            _noted.add(text)
            print(text, file=sys.stderr)


def _run_pre_gpu_lint(
    kind: str,
    cmd: list,
    roles: list[str],
    *,
    trial: bool,
    proj_tier: str,
    audio_style: str | None = None,
    engine_env: dict | None = None,
):
    """Run `lint.py` programmatic checks fail-closed before launching any GPU render (BLOCKING-6)."""
    import lint as lint_mod

    compat = read(SYS / 'skills/live-action-mv/data/compat.json')
    # Build disambiguated registry view so `da36a8e\sd-cli.exe` (`sd`) never collides with `q21fun\sd-cli.exe` (`sd.q21fun`)
    reg_assets = dict(DB['assets'])
    if 'sd' in roles and 'sd.q21fun' not in roles and 'sd.q21fun' in reg_assets:
        reg_assets.pop('sd.q21fun', None)
    reg_view = dict(DB, assets=reg_assets)
    pins = {k: _lookup_asset_or_challenger(k)['sha256'] for k in roles}
    plan_obj = {'argv': cmdstrings(cmd), 'asset_pins': pins, 'trial': bool(trial)}
    if engine_env:
        plan_obj['env'] = dict(engine_env)

    if kind == 'still':
        rep = lint_mod.lint_still_plan(plan_obj, compat=compat, registry=reg_view)
    else:
        rep = lint_mod.lint_video_plan(
            plan_obj,
            compat=compat,
            registry=reg_view,
            audio_style=audio_style,
        )
    lic_errs, _lic_warns = lint_mod.check_license_tier(
        project_tier=proj_tier,
        model_keys=roles,
        registry=reg_view,
        licenses_db=read(SYS / 'skills/live-action-mv/data/licenses.json'),
        is_trial=bool(trial),
    )
    # The words of a shot come from its sheet and were checked with it; a remark about them helps only somebody who wrote them himself, for a trial.
    _remark(SEAM_NOTE if w.get('code') == 'W_VAE_TILE_512' else f"提醒：{w.get('message')}" if trial else '' for w in rep.get('warnings') or [])
    all_errs = list(rep.get('errors') or []) + list(lic_errs or [])
    if all_errs:
        formatted = '; '.join(f"{e.get('code')}: {e.get('message')}" for e in all_errs)
        raise ValueError(f'送显卡前 lint 检查未通过: {formatted}')


def launch(
    cmd,
    dest,
    inputs,
    used,
    timeout,
    *,
    ticket: flow.Ticket,
    recipe: dict,
    project: str | None = None,
    engine_env: dict | None = None,
    dll_dir: Path | None = None,
    control: dict | None = None,
):
    cmd = cmdstrings(cmd)
    dest = Path(dest)
    require(not dest.exists(), f'作业名已存在 {dest.name}')
    print('SHA-256', ', '.join(used), flush=True)
    pins = {}
    for k in used:
        f = asset(k)
        pins[k] = sha(f)
        require(pins[k] == DB['assets'][k]['sha256'], f'权重或程序指纹不符 {f}')
        if DB['assets'][k]['path'].startswith('assets/models/tela/'):
            require(
                f.resolve().is_relative_to(MODELS.resolve()) and not f.is_symlink(),
                f'模型越出共享库 {f}',
            )
    free = res()
    require(
        free['ram'] >= 16500
        and free['commit'] >= 30000
        and free['workspace'] >= 6500
        and free['system'] >= job_proc.MIN_SYSTEM_DRIVE_MIB,
        f'资源不足 {free}',
    )
    require(not dest.exists(), f'目标已存在，请换任务名 {dest}')
    env = environment(dest)
    env.update(engine_env or {})
    if dll_dir is not None:
        env['PATH'] = str(dll_dir) + os.pathsep + env.get('PATH', '')
    with single_gpu(dest.name, wait=True):
        vram_info = job_proc.query_gpu_vram_mib(
            ROOT / 'var/gpu.lock',
            threshold_mib=job_proc.UNOWNED_VRAM_THRESHOLD_MIB,
            force_unlocked_check=True,
        )
        if vram_info.get('unowned_vram_alert'):
            raise RuntimeError(vram_info['warning'])

        flow.spend(ticket, dest.name, recipe)
        dest.mkdir(parents=True, exist_ok=False)
        plan = dict(
            argv=cmd,
            **flow.receipt(ticket, dest.name),
            source_sha256={str(p): sha(p) for p in inputs},
            asset_pins=pins,
            measurement='full sha256 before rendering',
            initial_mib=free,
            started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        if project and str(project).strip():
            plan['project'] = str(project).strip()
        if engine_env:
            plan['engine_env'] = dict(engine_env)
        if dll_dir is not None:
            plan['dll_dir'] = str(dll_dir)
        if control:
            plan['control'] = dict(control)
        save(dest / 'plan.json', plan)
        print(f'渲染 {dest.name}  可用资源 MiB {free}', flush=True)
        low = free.copy()
        listen = flow.stop_heard(ticket)

        def _poll_resources():
            nonlocal low
            x = job_proc.system_resources(ROOT, enforce=False)
            low = {k: min(v, x[k]) for k, v in low.items()}
            if (
                x['workspace'] < 4300
                or x['commit'] < 6400
                or x['ram'] < 2850
                or x['system'] < job_proc.MIN_SYSTEM_DRIVE_MIB
            ):
                return f'电脑内存或磁盘见底，LMV 自己停的（不是显卡报错）{x}'
            return listen()

        jr = job_proc.run_in_job(
            cmd,
            cwd=dest,
            env=env,
            log_file=dest / 'engine.log',
            timeout=timeout,
            poll_fn=_poll_resources,
            poll_interval_s=0.3,
        )
        halt = jr['stop_reason'] or ''
        summary = dict(
            returncode=jr['returncode'],
            minimum_mib=low,
            elapsed_s=round(float(jr['elapsed_s']), 2),
            stop=halt,
        )
        save(dest / 'run.json', summary)
        print(summary, flush=True)
        require(jr['returncode'] == 0 and not halt, f'渲染未完成{"：" + halt if halt else ""}，经过在 {dest}/engine.log')
        require(all(sha(Path(p)) == h for p, h in plan['source_sha256'].items()), '输入在渲染时被改动')


CONTROL_KEYS = {'kind', 'file', 'sha256', 'source_sha256', 'gain', 'full_until', 'fade_until', 'vae_tile', 'mmap', 'max_ram'}


def _still_control(spec, proj_dir: Path, w: int, h: int) -> dict:
    """Validate the optional `control` block of a recipe (one depth OR pose map for `sd.q21fun`)."""
    require(isinstance(spec, dict), 'control 必须是对象')
    unknown = set(spec) - CONTROL_KEYS
    require(not unknown, f'control 含未知字段: {sorted(unknown)}')
    kind = str(spec.get('kind', ''))
    require(kind in ('depth', 'pose'), 'control.kind 只能是 depth 或 pose，两路不能同开 (F40)')
    rel = Path(str(spec['file']))
    require(not rel.is_absolute() and '..' not in rel.parts and rel.suffix.lower() == '.ppm', 'control.file 须为项目内相对路径的 .ppm')
    ppm = (proj_dir / rel).resolve(strict=True)
    require(ppm.is_relative_to(proj_dir.resolve()) and str(ppm).isascii(), f'控制图须在项目目录内且路径为纯英文: {ppm}')
    want = str(spec['sha256']).strip().lower()
    source = str(spec['source_sha256']).strip().lower()
    require(all(re.fullmatch(r'[0-9a-f]{64}', x) for x in (want, source)), 'control.sha256 与 source_sha256 须为 64 位十六进制')
    require(sha(ppm) == want, f'控制图和 control 里写的指纹对不上: {ppm}')
    data = ppm.read_bytes()
    head = f'P6\n{w} {h}\n255\n'.encode('ascii')
    require(data.startswith(head) and len(data) == len(head) + w * h * 3, f'控制图须为 {w}x{h} 的 8 位 P6 PPM，与画布逐像素同尺寸')
    px = data[len(head) :]
    require(max(px) - min(px) >= 32, '控制图几乎是纯色，拒绝送显卡')
    if kind == 'depth':
        require(px[0::3] == px[1::3] == px[2::3], '深度图三个通道必须相同')
    # Without a point where it lets go, a depth map paints its own grey blocks into the picture. The sheet has to say it, nothing is filled in here.
    require(not (missing := [k for k in ('gain', 'full_until', 'fade_until') if k not in spec]), f'控制图没写 {"、".join(missing)}：强度多大、什么时候放手，要写明')
    gain, full, fade = (float(spec[k]) for k in ('gain', 'full_until', 'fade_until'))
    require(0 < gain <= 1 and 0 <= fade < full <= 1, 'control 强度或衰减区间无效')
    tile = str(spec.get('vae_tile', '768x768'))
    require(tile in ('none', '512x512', '768x768', '1024x1024'), 'control.vae_tile 无效')
    # F52: mapped weights stay in the working set (about 28 GB) and the memory guard stopped the run after 22 seconds.
    # Unmapped inside 10 GiB it finished, so that is what a sheet gets without having to know about it.
    mmap = spec.get('mmap', False)
    require(isinstance(mmap, bool), 'control.mmap 只能是 true 或 false')
    max_ram = spec.get('max_ram', 10)
    require(type(max_ram) is int and 8 <= max_ram <= 14, 'control.max_ram 只能是 8 到 14 的整数 (GiB)')
    return dict(
        kind=kind, path=str(ppm), sha256=want, source_sha256=source, width=w, height=h,
        gain=gain, full_until=full, fade_until=fade, vae_tile=tile, mmap=mmap, max_ram=max_ram,
        official_baseline=(gain, full, fade) == (1.0, 0.001, 0.0),
    )


def _control_engine_env(ctl: dict) -> dict[str, str]:
    key = 'LMV_Q21_' + ctl['kind'].upper()
    return {
        'LMV_Q21_FUN': str(asset('image.control.qwen21fun')),
        'LMV_Q21_LIB_DIR': str(asset('sd').parent),
        key: ctl['path'],
        key + '_GAIN': f"{ctl['gain']:g}",
        'LMV_Q21_FULL_UNTIL': f"{ctl['full_until']:g}",
        'LMV_Q21_FADE_UNTIL': f"{ctl['fade_until']:g}",
        # LookR5StageA02/A03 ran out of VRAM or crawled at 165 s/step without these two; A04-A06 finished with them.
        'LMV_Q21_REF_PIXELS': '983040',
        'GGML_CUDA_NO_PINNED': '1',
    }


def _register_control_map(proj_dir: Path, ctl: dict, proj_tier: str) -> None:
    """Chain the PPM to its registered white-model render so `select` never sees an unknown source."""
    parent = state_db.get_artifact(proj_dir, ctl['source_sha256'])
    require(parent is not None, '控制图的白模来源未登记: 先用 LMV.cmd previz --job ... --project <项目> 渲出并登记')
    meta = json.loads(parent.get('metadata_json') or '{}')
    require(not meta.get('unknown_lineage'), '控制图的白模来源不明，拒绝使用')
    state_db.register_artifact(
        proj_dir,
        path=ctl['path'],
        kind='control_map',
        sha256=ctl['sha256'],
        is_trial=bool(parent.get('is_trial')),
        license_tier=proj_tier,
        parent_sha256s=[ctl['source_sha256']],
        metadata={'release_ok': '可', 'role': 'production', 'control': ctl['kind'], 'size': [ctl['width'], ctl['height']]},
        recorded_by='system',
    )


def _verify_control_log(log: str, ctl: dict, steps: int) -> None:
    """Prove from engine.log that the one requested map was encoded and used on every step."""
    maps = re.findall(r'\[LMV21\] VAE (\w+) (\d+) x (\d+) x 129 gain=([\d.]+)', log)
    want = (ctl['kind'], str(ctl['width'] // 16), str(ctl['height'] // 16), f"{ctl['gain']:.3f}")
    require(maps == [want], f'引擎日志里的控制图与配方不符: {maps} != {[want]}')
    hits = re.findall(r'\[LMV21\] joint residuals per layer=(\d+), layers=16, timestep=[\d.]+, gain_factor=([\d.]+)', log)
    require(len(hits) == steps, f'结构控制只在 {len(hits)}/{steps} 步出现')
    if ctl['official_baseline']:
        require(all(n == '1' and float(g) > 0.9999 for n, g in hits), '结构控制没有全程满强度生效')


def _still_init(init: dict | None, proj_dir: Path, w: int, h: int, proj_tier: str) -> dict | None:
    """Second pass on a finished still of the same film: the whole frame, or a crop of which only the marked box is pasted back.

    None when the recipe asks for no second pass. The start image is cut and scaled from the base picture and chained to it in state.db.
    """
    if not init:
        return None
    base_dir = path_id(init['job'])
    base_res = read(base_dir / 'result.json')
    base = base_dir / 'portrait.png'
    require(sha(base) == str(base_res['sha256']).lower(), f'底图和它的 result.json 对不上: {base}')
    row = state_db.get_artifact(proj_dir, base_res['sha256'])
    require(row is not None, f'底图没在本项目登记: {init["job"]}')
    strength = float(init['strength'])
    require(0.1 <= strength <= 0.8, '重绘强度须在 0.1 到 0.8 之间')
    bw, bh = int(base_res['width']), int(base_res['height'])
    crop = init.get('crop')
    mark = init.get('mark') or crop
    x, y, cw, ch = crop or (0, 0, bw, bh)
    require(x >= 0 and y >= 0 and x + cw <= bw and y + ch <= bh, f'裁切框超出底图 {bw}x{bh}')
    require(abs(cw / ch - w / h) < 0.01, f'裁切 {cw}x{ch} 和画布 {w}x{h} 长宽比不同')
    if mark:
        mx, my, mw, mh = mark
        require(mw >= 32 and mh >= 32 and x <= mx and y <= my and mx + mw <= x + cw and my + mh <= y + ch, '要改的那一处不在裁切框里')
    tag = hashlib.sha256(f'{base_res["sha256"]}|{x},{y},{cw},{ch}|{w}x{h}'.encode()).hexdigest()[:12]
    start = base_dir / f'init_{tag}.png'
    if not start.is_file():
        ffmpeg(['-i', base, '-vf', f'crop={cw}:{ch}:{x}:{y},scale={w}:{h}:flags=lanczos', '-pix_fmt', 'rgb24', '-frames:v', '1', start])
    start_sha = sha(start)
    base_trial = bool(base_res.get('trial') or row.get('is_trial'))
    if state_db.get_artifact(proj_dir, start_sha) is None:
        state_db.register_artifact(  # what may be done with it is what may be done with the picture it was cut from
            proj_dir, path=str(start), kind='init_image', sha256=start_sha, is_trial=base_trial, license_tier=proj_tier, parent_sha256s=[base_res['sha256']],
            metadata={'role': 'production', 'base_job': init['job'], 'crop': crop, 'size': [w, h]}, recorded_by='system')
    return dict(base=str(base), base_job=init['job'], base_sha256=base_res['sha256'], base_size=[bw, bh], trial=base_trial,
                start=str(start), start_sha256=start_sha, strength=strength, crop=crop and list(crop), mark=mark and list(mark))


def _paste_back(base: str, patch: Path, out: Path, crop, mark, size) -> None:
    """Only the marked box may change. The engine drew the whole crop to see what is around it; the rest of its drawing is thrown away.

    The new part fades in along the inside of the box, except where the box ends at the edge of the picture: there the old picture would show as a line.
    """
    (x, y, w, h), (mx, my, mw, mh), (wide, high) = crop, mark, size
    near = 'max(W,H)'
    for side, open_ in (('X', mx > 0), ('W-1-X', mx + mw < wide), ('Y', my > 0), ('H-1-Y', my + mh < high)):
        near = f'min({near},{side})' if open_ else near
    fade = f'clip({near}/{max(8, round(0.12 * min(mw, mh)))},0,1)'
    ffmpeg(['-i', base, '-i', patch, '-filter_complex',
            f"[1:v]scale={w}:{h}:flags=lanczos,crop={mw}:{mh}:{mx - x}:{my - y},format=gbrap,geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='255*{fade}*{fade}*(3-2*{fade})'[p];"
            f"[0:v]format=gbrp[b];[b][p]overlay={mx}:{my}:format=gbrp,format=rgb24", '-frames:v', '1', out])


def _sheet_prompt(proj_dir: Path, shot: str, what: str, text: str) -> Path:
    out = proj_dir / 'prompts' / 'sheet' / f'{shot}_{what}_{hashlib.sha256(text.encode()).hexdigest()[:12]}.txt'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, 'utf-8', newline='\n')
    return out


# ---------------------------------------------------------------- technical trials: made before there is a sheet, never part of a film

def _trial_file(text: str, proj_dir: Path) -> Path | None:
    """The file meant, when a trial names one instead of writing its words on the command line."""
    if not text.lower().endswith(('.txt', '.json')):
        return None
    found = next((p for p in (Path(text), proj_dir / text) if p.is_file()), None)
    require(found, f'没有这个文件：{text}')
    return found


def _trial_words(text: str, proj_dir: Path) -> str:
    path = _trial_file(text, proj_dir)
    require(not path or path.suffix.lower() == '.txt', f'这里只收一句英文，或者一个 .txt：{text}')
    said = (path.read_text('utf-8-sig') if path else text).strip()
    require(said and not re.search('[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7a3]', re.sub('<d>.*?</d>', '', said, flags=re.S)),
            '--prompt 后面要写英文：画面里有什么、她在做什么。中文写的话先译成英文')
    return said


def _trial_still(given: str, proj_dir: Path) -> dict:
    """What a trial picture is made from. As in production, unless a .json file names other numbers: only then does it tell something about production."""
    import sheet
    path = _trial_file(given, proj_dir)
    said = read(path) if path and path.suffix.lower() == '.json' else {'prompt': given}
    usual = {'refs': ['anchor.head-flat'], 'width': 2048, 'height': 1152, 'steps': sheet.STILL_STEPS, 'weight': sheet.LORA_WEIGHT, 'control': None, 'init': None}
    require(not (odd := said.keys() - usual.keys() - {'prompt'}), f'{path} 里有不认识的项：{"、".join(sorted(odd))}。能写的是 prompt {" ".join(usual)}')
    c = {**usual, **said, 'prompt': _trial_words(said['prompt'], proj_dir)}
    c['init'] = c['init'] and {'strength': 0.45, **c['init']}
    c['refs'] = [{'path': str(asset(r, True) if r in DB['assets'] else Path(r).resolve(strict=True))} for r in c['refs']]
    lead = sheet.trigger()
    if not lead or lead not in c['prompt']:
        c['prompt'] = lead + ('exactly the same woman as in image 1, ' if c['refs'] and 'image 1' not in c['prompt'] else '') + c['prompt']
    return c


def _trial_clip_words(given: str, proj_dir: Path) -> str:
    """Words in the engine's own form pass as they are; a plain sentence is put into that form, without any sound to follow."""
    said = _trial_words(given, proj_dir)
    if '<Picture 1>' in said:
        return said + '\n'
    return f"""subject_definitions:
<Subject 1> is the adult woman in <Picture 1>.
<Picture 1> is the first frame of [Shot 1].

summary:
[keyframe completion + reference generation] Starting from <Picture 1>, <Subject 1> moves in one continuous shot.

retention_analysis:
<Subject 1> (appears in [Shot 1]): fully_preserved - her face, its left-right asymmetry, skin tone, hair, costume and jewelry stay exactly as defined.
<Picture 1> ([Shot 1] first frame): fully_preserved - the opening composition, pose and lighting are retained.

detailed_description:
The target video is a live-action shot with clean neutral colour and realistic skin texture.
[Shot 1] The shot begins from <Picture 1>. {said}

overall_soundscape:
A quiet room.

non_diegetic_music:
N/A
"""


def _quiet_sound() -> str:
    """The sound of an empty room, for a trial clip without a song: the engine wants a track. Made once; the same for every trial."""
    import random
    frames, folder = 107, path_id('trial_quiet_107')
    if not (folder / 'song.json').is_file():
        folder.mkdir(parents=True, exist_ok=True)
        for name, rate in (('drive', 32000), ('mix', 48000)):
            count, dice = round(frames * rate / 24), random.Random(1)
            with wave.open(str(folder / f'{name}.wav'), 'wb') as f:
                f.setparams((2, 2, rate, 0, 'NONE', ''))
                f.writeframes(b''.join(dice.randint(-24, 24).to_bytes(2, 'little', signed=True) * 2 for _ in range(count)))
        save(folder / 'song.json', dict(segment='quiet', start_frame=0, frames=frames, fps=24, inputs={}, drive=sha(folder / 'drive.wav'), mix=sha(folder / 'mix.wav')))
    return folder.name


def trial_command(project_dir: Path, what: str) -> str:
    """The line to print while a trial he agreed to has not been made. It runs as it stands once the words in the last quotes are replaced by English ones."""
    stem = flow._stem(project_dir)
    name = next(n for n in (f'{stem}_try{i:02d}' for i in range(1, 1000)) if not (JOBS / n).exists() and not (JOBS / '.live' / n).exists())
    if what == 'still':
        return f'LMV.cmd trial still {name} --project {project_dir.name} --prompt "用英文写要拍的画面"'
    made = [s.job for s in line.fm.Film(project_dir).shoots if s.what.endswith('still') and s.ok and (JOBS / s.job / 'result.json').is_file()]
    if not made:
        return f'试视频要从一张图开始，这部片子还没有图。先问他要一张：LMV.cmd show trial still --project {project_dir.name} --each 1 --why "先要一张图，视频从它开始"'
    return f'LMV.cmd trial video {name} --project {project_dir.name} --photo {made[-1]} --prompt "用英文写她做什么"'


def _asset_keys(paths: list[Path]) -> list[str]:
    """Registry names of the files that are registered; the others are pinned as inputs."""
    known = {str(row['sha256']).lower(): key for key, row in DB['assets'].items()}
    return [known[h] for h in map(sha, paths) if h in known]


def _still_ram_gib() -> int:
    """Room for the weights that keeps clear of the 2,850 MiB floor in launch(); a fixed 23 ran into it six times in DEMO."""
    return max(10, min(23, int((res()['ram'] - 2850 - 1024) / 1024)))


def portrait(a):
    """A picture from the approved sheet (a.recipe, by way of line.py), or a technical trial."""
    proj_dir, is_trial = resolve_project_dir(getattr(a, 'project', None)), bool(getattr(a, 'trial', False))
    c = getattr(a, 'recipe', None)
    require(c is not None or is_trial, '正式出图只能照单子：LMV.cmd still 镜号')
    require(a.vae == 'texture' or is_trial, '正式出图只用 texture 这颗解码器，stock 只给试拍对照')
    ticket = getattr(a, 'ticket', None) or flow.authorize(proj_dir, 'trial-still', '试拍')
    if c is None:
        c = _trial_still(a.prompt, proj_dir)
    promptfile = _sheet_prompt(proj_dir, a.job if is_trial else ticket.shot, 'still', c['prompt'])
    refs = [Path(r['path']) for r in c['refs']]
    prompt = c['prompt'].strip()
    require('<lora:' not in prompt.lower(), '提示词里不写 LoRA，权重写在 weight')
    require(c['width'] % 32 == 0 and c['height'] % 32 == 0, '宽和高都应为 32 的倍数')
    factor = float(c['weight'])
    require(0 <= factor <= 1.2 and 1 <= int(c['steps']) <= 80, '检查图片参数')
    # 角色 LoRA 登记了就带上并核对它是否整份生效；没登记（占位行，0 字节）就只靠母图参考
    use_lora = not unregistered('image.id3250')
    lora_args = []
    if use_lora:
        prompt += f"\n <lora:{asset('image.id3250').stem}:{factor:g}>"
        lora_args = ['--lora-model-dir', asset('image.id3250').parent, '--lora-apply-mode', 'auto']
    target = path_id(a.job)
    vae = 'image.' + a.vae
    output = target / 'portrait.png'
    roles = [*(vae if k == 'image.texture' else k for k in roles_of('still')), *_asset_keys(refs)]
    ctl = _still_control(c['control'], proj_dir, c['width'], c['height']) if c.get('control') is not None else None
    require(not (ctl and c.get('init')), '重绘这一趟不带控制图：control 写 null')
    engine_env = _control_engine_env(ctl) if ctl else None
    if ctl:
        roles += CONTROL_ROLES
    proj_tier = film_tier(proj_dir)
    (need_open if is_trial else rights.need)(proj_dir, roles)
    init = _still_init(c.get('init'), proj_dir, c['width'], c['height'], proj_tier)
    if init:
        is_trial = bool(is_trial or init['trial'])
        output = target / ('patch.png' if init['crop'] else 'portrait.png')
    cmd = [
        asset('sd'),
        '--diffusion-model',
        asset('image.qwen21'),
        '--vae',
        asset(vae),
        '--llm',
        asset('text.shared8'),
        *lora_args,
        '--cfg-scale',
        '1',
        '--sampling-method',
        'euler',
        '--offload-to-cpu',
        '--max-vram',
        '8',
        '--max-ram',
        str(_still_ram_gib()),
        '--steps',
        c['steps'],
        '--seed',
        a.seed,
        '-W',
        c['width'],
        '-H',
        c['height'],
        '-v',
        '-p',
        prompt,
        '-o',
        output,
        *(x for r in refs for x in ('-r', r)),
        '--vae-tiling',
        '--vae-tile-size',
        '512x512',
    ]
    if ctl:
        cmd[0] = asset('sd.q21fun')
        cmd[cmd.index('--max-vram') + 1] = '7.85'
        cmd[cmd.index('--max-ram') + 1] = str(ctl['max_ram'])
        cut = cmd.index('--vae-tiling')
        cmd[cut:] = [] if ctl['vae_tile'] == 'none' else ['--vae-tiling', '--vae-tile-size', ctl['vae_tile']]
        cmd += (['--mmap'] if ctl['mmap'] else []) + ['--model-args', 'qwen_image_2_1_prefix_cache=false']
    if init:
        cmd[cmd.index('--max-ram') + 1] = '10'
        cmd[cmd.index('--vae-tile-size') + 1] = '768x768'
        cmd += ['-i', init['start'], '--strength', f"{init['strength']:g}"]
    _run_pre_gpu_lint('still', cmd, roles, trial=is_trial, proj_tier=proj_tier, engine_env=engine_env)
    if ctl:
        _register_control_map(proj_dir, ctl, proj_tier)

    launch(
        cmd,
        target,
        [*refs, promptfile] + ([Path(ctl['path'])] if ctl else []) + ([Path(init['start'])] if init else []),
        roles,
        1350,
        ticket=ticket,
        recipe=c,
        project=proj_dir.name,
        engine_env=engine_env,
        dll_dir=asset('sd').parent if ctl else None,
        control=ctl,
    )
    log = (target / 'engine.log').read_text('utf8', errors='replace')
    seen = {int(n) for n in re.findall(r'<image(\d+)><\|vision_start\|>', log)}
    require(seen == set(range(1, len(refs) + 1)), f'传了 {len(refs)} 张参考图，引擎日志里只有 {len(seen)} 张')
    if ctl:
        _verify_control_log(log, ctl, int(c['steps']))
    if use_lora:
        # 引擎每载入一份 LoRA 报一行 "(已套用 / 总数)"；两个数相等才算整份生效
        applied = re.findall(r'\((\d+) / (\d+)\) LoRA tensors have been applied, lora_file_path = ' + re.escape(str(asset('image.id3250'))), log)
        require(any(n == total and int(total) > 0 for n, total in applied), '校验未发现完整角色 LoRA')
    s = stream(output, 'video')
    require([s['width'], s['height']] == [c['width'], c['height']], '定妆图尺寸异常')
    if init and init['crop']:
        patch, output = output, target / 'portrait.png'
        _paste_back(init['base'], patch, output, init['crop'], init['mark'], init['base_size'])
        s = stream(output, 'video')
        require([s['width'], s['height']] == init['base_size'], '贴回后的尺寸和底图不同')
    out_sha = sha(output)
    res_payload = dict(file=output.name, sha256=out_sha, width=s['width'], height=s['height'])
    if is_trial:
        res_payload['trial'] = True
    if ctl:
        res_payload['control'] = {k: ctl[k] for k in ('kind', 'sha256', 'source_sha256', 'gain')}
    if init:
        res_payload['init'] = {k: init[k] for k in ('base_job', 'base_sha256', 'start_sha256', 'strength', 'crop', 'mark')}
    save(target / 'result.json', res_payload)
    if is_trial:
        save(target / 'purpose.json', dict(trial=True, approved=False, vae=a.vae))

    if state_db.get_project_meta(proj_dir) is None:
        state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by='system')
    _register_job_lineage(
        proj_dir,
        target,
        output,
        out_sha,
        kind='still',
        is_trial=is_trial,
        recorded_by='system',
    )


def song(a):
    res()
    proj_dir = resolve_project_dir(getattr(a, 'project', None))
    spec = read(proj_dir / 'song.json')
    seg = {'start': a.start, 'frames': a.frames} if getattr(a, 'frames', None) else spec['segments'][a.segment]
    n = int(seg['frames'])
    start = int(seg['start'])
    require(0 <= start and 39 <= n <= 226 and (n - 5) % 17 == 0 and spec['fps'] == 24, '时钟错误')
    dest = path_id(a.job)
    audio = dest / 'drive.wav'
    mix = dest / 'mix.wav'
    original = {k: checked(v) for k, v in spec['inputs'].items()}
    for k in ('vocals', 'master'):
        s = stream(original[k], 'audio')
        require(
            int(s['sample_rate']) == 48000
            and s['channels'] == 2
            and line.fm.song_frames(s['duration_ts']) >= start + n,
            '音源需为同步的 48kHz 立体声 WAV，且覆盖全片',
        )
    dest.mkdir(exist_ok=False, parents=True)
    cmds = []
    for key, rate, out, codec in [
        ('vocals', 32000, audio, 'pcm_s16le'),
        ('master', 48000, mix, 'pcm_s24le'),
    ]:
        af = f'atrim=start_sample={start*2000}:end_sample={(start+n)*2000},asetpts=PTS-STARTPTS,apad=whole_len={n*2000},aresample={rate}'  # the song may end inside its last frame
        cmds.append(
            ffmpeg(['-i', original[key], '-map', '0:a:0', '-af', af, '-c:a', codec, '-ar', rate, '-ac', 2, out])
        )
        require(abs(int(stream(out, 'audio')['duration_ts']) - n * rate / 24) <= 1, '裁切采样数异常')
    rec = dict(
        segment=a.segment,
        start_frame=start,
        frames=n,
        fps=24,
        inputs=spec['inputs'],
        ffmpeg=cmds,
        drive=sha(audio),
        mix=sha(mix),
        drive_samples=int(stream(audio, 'audio')['duration_ts']),
        mix_samples=int(stream(mix, 'audio')['duration_ts']),
    )
    save(dest / 'song.json', rec)
    print(a.segment, start, n, rec['drive'], rec['mix'])


PROFILES = {
    'base16': (16, 'euler', '12/3', '', '', 12),
    'base25': (25, 'euler', '12/3', '', '', 20),
    'pika6': (6, 'lcm', '12/3', 'speed.pika6', '1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0', 4),
    'any4': (4, 'euler', '12/3', 'speed.any4', '1.0,0.968944,0.905660,0.705882,0.0', 0),
    'light8': (
        8,
        'euler',
        '6/3',
        'speed.light8',
        '1.0,0.976744,0.947368,0.909091,0.857143,0.782609,0.666667,0.461538,0.0',
        6,
    ),
    'turbo8': (8, 'euler', '12/3', 'speed.hd8', '', 6),
    'lite4': (4, 'euler', '12/3', 'speed.r4', '', 0),
}


def recipe(profile, mode, cache, control=False):
    n, sampler, shift, lora, knots, s1 = PROFILES[profile]
    require(mode in ('split', 'super', 'x2', 'direct'), '未知放大方式')
    require(cache in ('off', 'liteca', 'spectral', 'dna', 'spark'), '未知加速模式')
    require(
        not control or mode in ('direct', 'x2') and cache == 'off' and profile == 'base16',
        '控制片先单独测试',
    )
    require(not knots or len(knots.split(',')) == n + 1, '采样表长度错误')
    require(
        cache == 'off' or (mode == 'direct' and profile in ('base16', 'base25')),
        '缓存加速只在基础单采中隔离测试',
    )
    if mode in ('split', 'super'):
        require(0 < s1 < n, '4 步只做单采或纯放大')
    if mode == 'super':
        require(profile == 'base16', '超采请用 16 步')
    w, h = (1152, 672) if mode == 'super' else (960, 544) if mode != 'direct' else (960, 544)
    W, H = (w, h) if mode == 'direct' else (w * 2, h * 2)
    return n, sampler, shift, lora, knots, s1, w, h, W, H


def activate_challenger():
    pin = read(SYS / 'config/challenger.json')
    require(
        pin['sha256'] == '3aa181e678330a715906865a68e6189fcc1202498092e9b98fe2e7eec095230c'
        and pin['bytes'] == 20967647456,
        'V3 复赛记录错误',
    )
    require((ROOT / pin['path']).parent == MODELS / 'diffusion_models', 'V3 复赛位置无效')
    checked(pin, False)
    DB['assets']['video.v3'] = pin
    DB['video']['v3'] = 'video.v3'


def check_db():
    require(DB['default'] in DB['video'], '默认视频模型无效')
    registered = {asset(k).resolve() for k in DB['video'].values()}
    found = {
        p.resolve()
        for p in (MODELS / 'diffusion_models').iterdir()
        if p.is_file() and p.suffix.lower() in ('.safetensors', '.gguf', '.pt', '.bin', '.ckpt')
    }
    require(registered == found, '视频主权重目录与登记表不一致')
    require(len(set(DB['video'].values())) == len(DB['video']), '同一权重重复登记')


def qa_gate(job, *, license_tier=None, accepted=()):
    """Verify job media + qa.json + metrics.csv integrity and evaluate Section 5.3 3-tier table (Defect #7)."""
    d = path_id(job)
    result = read(d / 'result.json')
    proof = read(d / 'qa.json')
    still = 'sha256' in result
    p = d / ('portrait.png' if still else 'master.mp4')
    h = sha(p)
    require(
        proof.get('job') == job and proof.get('input_sha256') == h == result['sha256' if still else 'final_sha256'],
        '审核和文件不一致',
    )
    if not still and 'raw_sha256' in proof:
        require(
            proof['raw_sha256'] == result['raw_sha256'] == sha(d / 'candidate.mp4'),
            'candidate.mp4 哈希与审核记录不一致',
        )
    require(proof['csv_sha256'] == sha(d / 'metrics.csv'), '指标被改动')
    refs = proof.get('refs') or {}
    require('anchor.head-flat' in refs, '缺少正脸母图 HEAD-FLAT 哈希记录')
    require(
        all(k in DB['assets'] and DB['assets'][k]['sha256'] == v for k, v in refs.items()),
        '母图记录有变化',
    )
    require(proof.get('approval') is False, '机器审核记录的 approval 必须恒为 False')
    verdict = identity_eval.evaluate_qa_payload(
        proof,
        license_tier=license_tier,
        metrics_csv_path=d / 'metrics.csv',
        is_still=still,
        db=DB,
        root=ROOT,
    )
    if not {'identity', 'still_identity'} & set(accepted):
        require(
            verdict['machine_screen'] != 'uninspected',
            f"身份未检查 ({verdict.get('decision')}): {verdict.get('reason')}",
        )
        require(
            verdict['machine_screen'] == 'review',
            f"该作业被 5.3 身份门禁拦下 ({verdict.get('tier')} / {verdict.get('fault_code')}): {verdict.get('reason')}",
        )
    return dict(job=job, sha256=h, qa_sha256=sha(d / 'qa.json'), type='still' if still else 'clip')


def identity_screen(folder: Path, *, still: bool) -> dict:
    return identity_eval.evaluate_qa_payload(
        read(folder / 'qa.json'), metrics_csv_path=folder / 'metrics.csv', is_still=still, db=DB, root=ROOT)


def inspect_selection(d, proof):
    decision = read(d / 'selection.json')
    require(
        decision['evidence'] == proof
        and decision['decision'] == 'selected'
        and decision['by'].strip()
        and decision['note'].strip(),
        '定妆选择无效或已过期',
    )


def _load_and_normalize_eight_parts(arg_val, job_dir: Path) -> dict[str, str]:
    raw_obj = None
    if arg_val is not None and str(arg_val).strip():
        s = str(arg_val).strip()
        cand_path = Path(s)
        if not s.startswith('{') and cand_path.is_file():
            raw_obj = read(cand_path)
        else:
            raw_obj = json.loads(s)
    elif (job_dir / 'eight_parts.json').is_file():
        raw_obj = read(job_dir / 'eight_parts.json')
    else:
        raise ValueError(
            f'缺少八处放大检查记录 (Hard Rule 10): 请传 --eight-parts <json文件或JSON串> 或先生成 {job_dir / "eight_parts.json"}'
        )
    require(isinstance(raw_obj, dict), '八处放大记录必须为 JSON 对象')
    mapped = {}
    for k, v in raw_obj.items():
        canon_k = EIGHT_PARTS_ALIASES.get(str(k).strip(), str(k).strip())
        mapped[canon_k] = v
    return state_db.validate_eight_parts(mapped)


_CLAUSE_SPLIT_RE = re.compile(r'[，,。；;！!？?|\n]+|(?:但是|不过|只是|但|却)')
_CLAUSE_NEGATION_RE = re.compile(r'(?:无|未见|未发现|没有|并无|绝无|不存在|不|非|零)')


def _has_unnegated_term(text: str, term: str) -> bool:
    """Return True only if `term` appears in a clause without preceding negation (e.g. `无穿模` / `未见多指` -> False)."""
    for clause in _CLAUSE_SPLIT_RE.split(text):
        c = clause.strip()
        if not c or term not in c:
            continue
        start = 0
        while True:
            idx = c.find(term, start)
            if idx < 0:
                break
            prefix = c[:idx]
            if not _CLAUSE_NEGATION_RE.search(prefix):
                return True
            start = idx + len(term)
    return False


_OFF_FRAME_TERMS = ('画外', '不在画内', '未入画', '画面外', '未露出', '不入镜')
_ACCESSORY_INSPECTED_TERMS = (
    '银球',
    '耳骨',
    '耳钉',
    '耳垂',
    '银链',
    '手链',
    '素圈',
    '戒指',
    '细戒',
    '无名指',
    '配饰',
    '饰品',
    '无首饰',
    '无配饰',
    '在位',
)


def _derive_still_hard_checks_from_eight_parts(
    eight_norm: dict[str, str],
    note: str,
    *,
    accessories_flag: str = 'auto',
    accessories_ok: bool = False,
) -> dict[str, str]:
    """Derive `still_geometry` and `accessories` statuses from `eight_parts` instead of hardcoding `'通过'`."""
    all_text = ' | '.join(eight_norm.values())
    for bad_anat in ANATOMY_DEFECT_TERMS:
        if _has_unnegated_term(all_text, bad_anat):
            raise ValueError(f'八处放大记录包含解剖/穿模硬缺陷 ({bad_anat!r})，严禁放行入选 (Hard Rule 11)')

    ear_hand_text = f"{eight_norm.get('左右耳', '')} | {eight_norm.get('左右手', '')} | {note}"
    for bad_acc in ACCESSORY_DEFECT_TERMS:
        if _has_unnegated_term(ear_hand_text, bad_acc):
            raise ValueError(f'八处放大记录或意见包含配饰缺陷 ({bad_acc!r})，严禁直接放行 (Hard Rule 2 & 12)')
    for clause in _CLAUSE_SPLIT_RE.split(ear_hand_text):
        m_acc = ACCESSORY_DEFECT_RE.search(clause)
        if m_acc and not _CLAUSE_NEGATION_RE.search(clause[: m_acc.start()]):
            raise ValueError(f'八处放大记录或意见包含配饰缺陷 ({m_acc.group(0)!r})，严禁直接放行 (Hard Rule 2 & 12)')

    if accessories_flag in ('失败', '拦截'):
        return {'still_identity': '通过', 'still_geometry': '通过', 'accessories': '失败'}
    if accessories_flag == '未检查' or any(u in ear_hand_text for u in ACCESSORY_UNCHECKED_TERMS):
        return {'still_identity': '通过', 'still_geometry': '通过', 'accessories': '未检查'}
    if accessories_ok or accessories_flag == '通过':
        return {'still_identity': '通过', 'still_geometry': '通过', 'accessories': '通过'}

    ear_txt = str(eight_norm.get('左右耳', '')).strip()
    hand_txt = str(eight_norm.get('左右手', '')).strip()
    ear_off = any(t in ear_txt for t in _OFF_FRAME_TERMS)
    hand_off = any(t in hand_txt for t in _OFF_FRAME_TERMS)
    if ear_off and hand_off:
        acc_status = '不适用'
    else:
        ear_checked = ear_off or any(t in ear_txt for t in _ACCESSORY_INSPECTED_TERMS)
        hand_checked = hand_off or any(t in hand_txt for t in _ACCESSORY_INSPECTED_TERMS)
        acc_status = '通过' if (ear_checked and hand_checked) else '未检查'
    return {'still_identity': '通过', 'still_geometry': '通过', 'accessories': acc_status}


def _model_meta_for_pins(pins: dict) -> dict[str, dict[str, str]]:
    """Validate every key in `plan.json` `asset_pins` against `registry.json` (`challenger.json` for `video.v3`)."""
    require(isinstance(pins, dict) and len(pins) > 0, 'plan.json asset_pins 为空，拒绝溯源不明产物')
    out = {}
    for k, pin_sha in pins.items():
        row = _lookup_asset_or_challenger(k)
        require(
            str(pin_sha).strip().lower() == str(row['sha256']).strip().lower(),
            f'plan.json 模型指纹与登记表不符: {k}',
        )
        out[k] = {
            'sha256': row['sha256'],
            'release_ok': row.get('release_ok', '待核'),
            'role': row.get('role', 'production'),
            'license': row.get('license', '待核'),
        }
    return out


def _classify_source_input(proj_dir: Path, src_path_str: str, s_norm: str) -> tuple[str, str, dict]:
    """Classify a `plan.json` `source_sha256` entry without laundering unknown files as `release_ok='可'`."""
    for asset_key, asset_row in DB['assets'].items():
        if str(asset_row.get('sha256', '')).lower() == s_norm:
            rel_ok = asset_row.get('release_ok', '待核')
            role = asset_row.get('role', 'production')
            tier = 'release' if (rel_ok == '可' and role == 'production') else 'internal'
            return 'registered_asset', tier, {'asset_key': asset_key, 'release_ok': rel_ok, 'role': role}

    sp_cand = Path(src_path_str)
    if sp_cand.is_file() and sha(sp_cand) == s_norm:
        res_p = sp_cand.resolve()
        # Verified project prompt text file
        if res_p.is_relative_to(proj_dir.resolve() / 'prompts') and res_p.suffix.lower() == '.txt':
            return 'prompt_text', 'release', {'release_ok': '可', 'unknown_lineage': False}
        # Verified song job stem (drive.wav / mix.wav backed by song.json)
        if res_p.is_relative_to(JOBS.resolve()) and (res_p.parent / 'song.json').is_file():
            s_rec = read(res_p.parent / 'song.json')
            if s_norm in (str(s_rec.get('drive', '')).lower(), str(s_rec.get('mix', '')).lower()):
                songs = s_rec.get('inputs')  # none at all: the empty room of a trial, made here
                fine = isinstance(songs, dict) and all(licence(proj_dir, row['sha256'], 'audio_master')[1] == '可' for key, row in songs.items() if key in ('vocals', 'master'))
                return 'audio_stem', 'release' if fine else 'internal', {'release_ok': '可' if fine else '待核', 'unknown_lineage': False}

    # Unknown external source: NEVER mark release_ok='可' or license_tier='release' (BLOCKING-3)!
    return 'unknown_source', 'internal', {'release_ok': '不可', 'unknown_lineage': True}


def _register_job_lineage(
    proj_dir: Path,
    job_dir: Path,
    artifact_path: Path,
    artifact_sha: str,
    *,
    kind: str,
    is_trial: bool,
    extra_parent_shas: list[str] | None = None,
    require_known_sources: bool = False,
    recorded_by: str = 'system',
) -> list[str]:
    """Register a rendered job artifact in `state.db` failing closed on missing/unregistered `plan.json`."""
    plan_file = job_dir / 'plan.json'
    require(plan_file.is_file(), f'缺少渲染溯源记录 {plan_file}，拒绝登记来源不明的产物 (BLOCKING-3)')
    plan = read(plan_file)
    require(isinstance(plan, dict) and bool(plan), f'plan.json 为空或损坏: {plan_file}')
    pins = plan.get('asset_pins')
    src_map = plan.get('source_sha256')
    require(
        isinstance(pins, dict) and len(pins) > 0 and isinstance(src_map, dict) and len(src_map) > 0,
        f'plan.json 缺少完整的 asset_pins 或 source_sha256: {plan_file}',
    )
    models_meta = _model_meta_for_pins(pins)
    proj_tier = film_tier(proj_dir)

    parent_shas: list[str] = []
    unknown_inputs: list[str] = []
    for src_path_str, src_sha in src_map.items():
        s_norm = str(src_sha).strip().lower()
        if s_norm == artifact_sha:
            continue
        existing_parent = state_db.get_artifact(proj_dir, s_norm)
        if existing_parent is None:
            p_kind, p_tier, p_meta = _classify_source_input(proj_dir, src_path_str, s_norm)
            if p_meta.get('unknown_lineage'):
                unknown_inputs.append(f'{src_path_str}({s_norm[:12]})')
            state_db.register_artifact(
                proj_dir,
                path=src_path_str,
                kind=p_kind,
                sha256=s_norm,
                is_trial=False,
                license_tier=p_tier,
                parent_sha256s=[],
                metadata=p_meta,
                recorded_by=recorded_by,
            )
        else:
            try:
                ex_meta = json.loads(existing_parent.get('metadata_json') or '{}')
            except ValueError:
                ex_meta = {}
            if ex_meta.get('unknown_lineage'):
                unknown_inputs.append(f'{src_path_str}({s_norm[:12]})')
        if s_norm not in parent_shas:
            parent_shas.append(s_norm)

    if (require_known_sources or proj_tier == 'release') and unknown_inputs:
        raise ValueError(f'来源链包含未登记外部输入 (unknown_lineage): {", ".join(unknown_inputs)}')

    for extra_sha in extra_parent_shas or ():
        s_norm = str(extra_sha).strip().lower()
        if s_norm and s_norm != artifact_sha and s_norm not in parent_shas:
            if state_db.get_artifact(proj_dir, s_norm) is not None:
                parent_shas.append(s_norm)

    art_meta: dict = {'job': job_dir.name, 'models': models_meta}
    if unknown_inputs:
        art_meta['unknown_lineage'] = True

    state_db.register_artifact(
        proj_dir,
        path=str(artifact_path),
        kind=kind,
        sha256=artifact_sha,
        is_trial=is_trial,
        license_tier='internal' if unknown_inputs else proj_tier,
        parent_sha256s=parent_shas,
        metadata=art_meta,
        recorded_by=recorded_by,
    )
    return parent_shas


def _proof(a, proj_dir: Path, instead: str) -> dict:
    """The user's words and card behind a decision. In a real project only the program that read them can supply them."""
    proof = dict(getattr(a, 'proof', None) or {})
    require(proof or not state_db.is_strict(proj_dir), f'这条旧命令在真项目里停用了：{instead}')
    return proof


def select(a):
    reviewer = a.reviewer.strip()
    require(reviewer, '记录实际复核人')
    proj_dir = resolve_project_dir(getattr(a, 'project', None))
    proj_tier = film_tier(proj_dir)
    link = _proof(a, proj_dir, 'LMV.cmd show still 镜号，把卡发给用户；他回话以后跑 LMV.cmd next，程序自己记')
    quote = state_db.validate_quote(a.note, require_human_substance=not link)
    accepted = link.pop('codes', ())

    custom_golden = getattr(a, 'golden_out', None)
    if custom_golden is not None and str(custom_golden).strip():
        raw_g = str(custom_golden).strip()
        _reject_raw_forbidden_drive(raw_g, '--golden-out')
        require('..' not in Path(raw_g).parts, f'拒绝含 .. 的 --golden-out 路径遍历: {raw_g!r}')
        cand_g = Path(raw_g)
        assert_safe_golden = (cand_g if cand_g.is_absolute() else (proj_dir / cand_g)).resolve()
        if hasattr(state_db, '_assert_safe_write_dir'):
            state_db._assert_safe_write_dir(assert_safe_golden.parent, target_file=assert_safe_golden)
        require(
            assert_safe_golden.drive.upper() not in FORBIDDEN_PROJECT_DRIVES
            and assert_safe_golden.is_relative_to(ROOT.resolve()),
            f'--golden-out 必须位于工作区 {ROOT} 内: {assert_safe_golden}',
        )
        require(
            not assert_safe_golden.is_relative_to(SYS.resolve()),
            f'--golden-out 严禁覆写 system 目录: {assert_safe_golden}',
        )
        for rel in PROTECTED_P_DIR_RELPATHS:
            prot = (ROOT / rel).resolve()
            require(
                assert_safe_golden != prot and not assert_safe_golden.is_relative_to(prot),
                f'--golden-out 严禁写入受保护目录 ({rel}): {assert_safe_golden}',
            )
        require(
            not any(
                site_policy.has_protected_prefix(part) or any(sub in part.lower() for sub in PROTECTED_PART_SUBSTRINGS)
                for part in assert_safe_golden.parts
            ),
            f'--golden-out 严禁写入受保护资产目录: {assert_safe_golden}',
        )
        golden_path = assert_safe_golden
    else:
        golden_path = (SYS / 'skills/live-action-mv/data/golden.jsonl').resolve()

    d = path_id(a.job)
    result = read(d / 'result.json')
    purpose = read(d / 'purpose.json') if (d / 'purpose.json').is_file() else {}
    require(not result.get('trial') and not purpose.get('trial'), '试拍的东西不能选进片子')

    # MAJOR-10 & BLOCKING-3: Validate plan.json lineage and release model compliance BEFORE
    # writing eight_parts.json, copying portrait.png, or committing any state.db / golden.jsonl rows!
    require((d / 'plan.json').is_file(), f'缺少渲染溯源记录 {d / "plan.json"}，拒绝入选来源不明产物')
    plan = read(d / 'plan.json')
    pins = plan.get('asset_pins')
    src_map = plan.get('source_sha256')
    require(
        isinstance(pins, dict) and len(pins) > 0 and isinstance(src_map, dict) and len(src_map) > 0,
        f'plan.json 缺少完整的 asset_pins 或 source_sha256: {d / "plan.json"}',
    )
    _model_meta_for_pins(pins)
    need_open(proj_dir, pins)

    if (proj_dir / 'state.db').is_file() and 'sha256' in result:
        existing_art = state_db.get_artifact(proj_dir, result['sha256'])
        if existing_art is not None:
            require(int(existing_art.get('is_trial', 0)) == 0, '该文件在 state.db 中已标记为试拍产物，严禁入选')

    evidence = qa_gate(a.job, license_tier=proj_tier, accepted=accepted)
    require(evidence['type'] == 'still', '选择操作仅用于定妆图')
    eight_norm = _load_and_normalize_eight_parts(getattr(a, 'eight_parts', None), d)
    if link:
        # The card showed every fault in words; what the user accepted is booked as an exception on exactly that check.
        hard_checks_map = {k: '失败' if k in accepted else '通过' for k in state_db.STILL_HARD_CHECKS_16_4}
    else:
        hard_checks_map = _derive_still_hard_checks_from_eight_parts(
            eight_norm,
            quote,
            accessories_flag=getattr(a, 'accessories', 'auto'),
            accessories_ok=bool(getattr(a, 'accessories_ok', False)),
        )
    require(
        link or
        hard_checks_map['accessories'] in ('通过', '不适用'),
        f"配饰检查未通过或未核对 (accessories={hard_checks_map['accessories']!r})，拒绝直接入选",
    )

    # Pre-check unknown source inputs before touching disk!
    for src_path_str, src_sha in src_map.items():
        s_norm = str(src_sha).strip().lower()
        if s_norm == evidence['sha256']:
            continue
        existing_p = state_db.get_artifact(proj_dir, s_norm) if (proj_dir / 'state.db').is_file() else None
        if existing_p is None:
            _, _, p_meta = _classify_source_input(proj_dir, src_path_str, s_norm)
            require(not p_meta.get('unknown_lineage'), f'定妆来源包含未登记外部输入: {src_path_str}')

    if state_db.get_project_meta(proj_dir) is None:
        state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by=reviewer)

    write_json_atomic(d / 'eight_parts.json', eight_norm)

    shot_id = (getattr(a, 'shot', None) or a.job).strip()
    ver_id = (getattr(a, 'version', None) or 'v001').strip()
    src_photo = d / 'portrait.png'

    copied_path = None
    if not getattr(a, 'no_copy', False):
        dst_dir = proj_dir / 'shots' / shot_id / ver_id
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst_photo = dst_dir / 'portrait.png'
        shutil.copy2(src_photo, dst_photo)
        require(sha(dst_photo) == evidence['sha256'], f'项目目录定妆副本哈希不一致 {dst_photo}')
        copied_path = dst_photo

    downscaled_sha = None
    for ds_cand in (d / 'portrait_960x544.png', d / 'downscaled.png'):
        if ds_cand.is_file():
            downscaled_sha = sha(ds_cand)
            if copied_path is not None:
                dst_ds = copied_path.with_name(ds_cand.name)
                shutil.copy2(ds_cand, dst_ds)
                require(sha(dst_ds) == downscaled_sha, '缩小版定妆副本哈希不一致')
            break

    parent_shas = _register_job_lineage(
        proj_dir,
        d,
        copied_path or src_photo,
        evidence['sha256'],
        kind='still',
        is_trial=False,
        require_known_sources=True,
        recorded_by=reviewer,
    )
    app_inputs = list(parent_shas)
    if downscaled_sha:
        app_inputs.append({'downscaled_960x544_sha256': downscaled_sha})

    app_row = state_db.record_approval(
        proj_dir,
        gate='5',
        scope=f'still:{shot_id}/{ver_id} ({a.job})',
        quote=quote,
        recorded_by=reviewer,
        kind='approval',
        shot=shot_id,
        version=ver_id,
        inputs=app_inputs,
        output_sha256=evidence['sha256'],
        **link,
    )
    state_db.record_version_state(
        proj_dir,
        shot=shot_id,
        version=ver_id,
        file_sha256=evidence['sha256'],
        file_path=copied_path or src_photo,
        execution='成功',
        identity='待你看' if reviewer==state_db.AI_REVIEWER else '你确认',
        geometry='待你看' if reviewer==state_db.AI_REVIEWER else '你确认',
        art='通过',
        selection='入选',
        eight_parts=eight_norm,
        p0_open_count=0,
        hard_checks=hard_checks_map,
        recorded_by=reviewer,
    )
    ok, reasons, _ = state_db.gate(
        'still_to_video',
        proj_dir,
        shot=shot_id,
        version=ver_id,
        file_path=copied_path or src_photo,
        file_sha256=evidence['sha256'],
    )
    require(ok, '这张定妆登记以后还不能拿去出视频：' + '; '.join(reasons))

    now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    sel_payload = dict(
        evidence=evidence,
        decision='selected',
        by=reviewer,
        note=quote,
        utc=now_utc,
        project=str(proj_dir),
        shot=shot_id,
        version=ver_id,
        approval_id=app_row['id'],
        accepted=list(accepted),
        eight_parts=eight_norm,
        copied_to=str(copied_path) if copied_path else None,
        downscaled_sha256=downscaled_sha,
    )
    write_json_atomic(d / 'selection.json', sel_payload)

    run_info = read(d / 'run.json') if (d / 'run.json').is_file() else {}
    argv = plan.get('argv') or []
    seed_val = None
    prompt_val = None
    for flag in ('--seed', '-s'):
        if flag in argv:
            try:
                seed_val = int(argv[argv.index(flag) + 1])
            except (ValueError, IndexError):
                pass
    if '-p' in argv:
        try:
            prompt_val = argv[argv.index('-p') + 1]
        except IndexError:
            pass
    elif '--prompt-file' in argv:
        try:
            pf = Path(argv[argv.index('--prompt-file') + 1])
            prompt_val = pf.read_text('utf-8-sig').strip() if pf.is_file() else str(pf)
        except (OSError, IndexError):
            pass

    golden_path.parent.mkdir(parents=True, exist_ok=True)
    golden_entry = {
        'recorded_utc': now_utc,
        'project': proj_dir.name,
        'job': a.job,
        'shot': shot_id,
        'version': ver_id,
        'sha256': evidence['sha256'],
        'downscaled_sha256': downscaled_sha,
        'qa_sha256': evidence['qa_sha256'],
        'approval_id': app_row['id'],
        'prompt': prompt_val,
        'reference_sha256s': parent_shas,
        'seed': seed_val,
        'recipe': {
            'width': result.get('width'),
            'height': result.get('height'),
            'asset_pins': pins,
        },
        'elapsed_s': run_info.get('elapsed_s'),
        'reviewer': reviewer,
        'quote': quote,
    }
    with golden_path.open('a', encoding='utf-8', newline='\n') as gf:
        gf.write(json.dumps(golden_entry, ensure_ascii=False) + '\n')

    print(f"已登记本张定妆的人工选择 (approval #{app_row['id']})，视频仍需独立复核")


def _verify_clip_qa_record(meta_dir: Path, resolved_file: Path, proj_tier: str, accepted=()) -> tuple[dict, dict]:
    """Validate full `qa.json` + `metrics.csv` + `result.json` integrity and evaluate 5.3 under `proj_tier`."""
    qa_path = meta_dir / 'qa.json'
    csv_path = meta_dir / 'metrics.csv'
    require(qa_path.is_file(), f'缺少机器复核记录 {qa_path}，请先运行 LMV.cmd review')
    require(csv_path.is_file(), f'缺少逐帧指标文件 {csv_path}')
    q = read(qa_path)
    require(q.get('approval') is False, '机器审核记录的 approval 必须恒为 False')
    require(q.get('csv_sha256') == sha(csv_path), 'metrics.csv 指标被改动，与 qa.json 不一致')
    refs = q.get('refs') or {}
    require('anchor.head-flat' in refs, 'qa.json 缺少正脸母图 anchor.head-flat 哈希记录')
    require(
        all(k in DB['assets'] and DB['assets'][k]['sha256'] == v for k, v in refs.items()),
        'qa.json 母图记录与登记表不符',
    )
    cand_sha = sha(resolved_file)
    require(bool(cand_sha) and len(cand_sha) == 64, 'candidate.mp4 SHA-256 计算异常')
    raw_q_sha = str(q.get('raw_sha256') or '').strip().lower()
    in_q_sha = str(q.get('input_sha256') or '').strip().lower()
    if (meta_dir / 'result.json').is_file():
        res_doc = read(meta_dir / 'result.json')
        res_raw = str(res_doc.get('raw_sha256') or '').strip().lower()
        res_fin = str(res_doc.get('final_sha256') or '').strip().lower()
        require(bool(res_raw) and res_raw == cand_sha, 'candidate.mp4 与 result.json raw_sha256 不一致')
        if (meta_dir / 'master.mp4').is_file():
            m_sha = sha(meta_dir / 'master.mp4')
            require(
                bool(in_q_sha) and in_q_sha == m_sha == res_fin,
                'qa.json input_sha256 与 master.mp4 / result.json 不一致',
            )
        else:
            require(
                (bool(raw_q_sha) and raw_q_sha == cand_sha) or (bool(in_q_sha) and in_q_sha == cand_sha),
                'qa.json 缺少与 candidate.mp4 匹配的 raw_sha256 / input_sha256',
            )
    else:
        if (meta_dir / 'master.mp4').is_file():
            m_sha = sha(meta_dir / 'master.mp4')
            require(bool(raw_q_sha) and raw_q_sha == cand_sha, '无 result.json 时 qa.json 必须含匹配 candidate.mp4 的 raw_sha256')
            require(bool(in_q_sha) and in_q_sha == m_sha, 'qa.json input_sha256 与 master.mp4 不一致')
        else:
            require(
                bool(raw_q_sha) or bool(in_q_sha),
                'qa.json 缺少非空的 raw_sha256 或 input_sha256 视频绑定指纹',
            )
            if raw_q_sha:
                require(raw_q_sha == cand_sha, 'qa.json raw_sha256 与 candidate.mp4 哈希不一致')
            if in_q_sha:
                require(in_q_sha == cand_sha, 'qa.json input_sha256 与 candidate.mp4 哈希不一致')
    if 'raw_sha256' in q:
        require(bool(raw_q_sha) and raw_q_sha == cand_sha, 'qa.json raw_sha256 与 candidate.mp4 哈希不一致')

    verdict = identity_eval.evaluate_qa_payload(
        q,
        license_tier=proj_tier,
        metrics_csv_path=csv_path,
        is_still=False,
        db=DB,
        root=ROOT,
    )
    if 'identity' not in accepted:
        require(
            verdict['machine_screen'] != 'uninspected',
            f"视频身份未检查 ({verdict.get('decision')}): {verdict.get('reason')}",
        )
        require(
            verdict['machine_screen'] == 'review',
            f"该视频被 5.3 身份门禁拦下 ({verdict.get('tier')}): {verdict.get('reason')}",
        )
    return q, verdict


def _is_fail_status(val) -> bool:
    return str(val).strip().lower() in ('失败', '拦截', '不通过', 'fail', 'failed', 'hold', 'block', 'blocked', 'false')


def _derive_clip_hard_checks_for_approval(
    meta_dir: Path | None,
    resolved_file: Path,
    hard_checks_arg: str | None,
    *,
    proj_tier: str,
    require_qa_file: bool,
    sync_na: bool = False,
    active_exc_items: set[str] | None = None,
) -> dict[str, str]:
    """Derive 16.4 clip hard checks defaulting missing checks to `'未检查'` (NEVER fabricating `'通过'`)."""
    exc_items = active_exc_items or set()
    checks = {code: '未检查' for code in state_db.CLIP_HARD_CHECKS_16_4}

    cand_sha = sha(resolved_file)
    if meta_dir is not None and (require_qa_file or (meta_dir / 'qa.json').is_file()):
        q, verdict = _verify_clip_qa_record(meta_dir, resolved_file, proj_tier, exc_items)
        checks['multi_person'] = '失败' if verdict.get('multi_protagonist_frames') else '通过'
        checks['face_size'] = '待你看' if verdict.get('decision') == 'not_identity_shot' else '通过'
        au_eng = q.get('audio_in_engine')
        if isinstance(au_eng, dict) and au_eng.get('lag_ms') is not None:
            au_lag = float(au_eng['lag_ms'])
            au_corr = au_eng.get('correlation')
            checks['audio_xcorr'] = (
                '失败' if (abs(au_lag) > 42.0 or (au_corr is not None and float(au_corr) < 0.5)) else '通过'
            )

    if meta_dir is not None and (meta_dir / 'gates.json').is_file():
        g_doc = read(meta_dir / 'gates.json')
        require(isinstance(g_doc, dict), f'gates.json 格式无效: {meta_dir / "gates.json"}')
        g_vsha = str(g_doc.get('video_sha256') or '').strip().lower()
        require(
            bool(g_vsha) and g_vsha == cand_sha,
            f'gates.json 缺少或错配 video_sha256 ({g_vsha[:16] if g_vsha else "missing"} != {cand_sha[:16]})',
        )

        fl = g_doc.get('flash_safety')
        if isinstance(fl, dict):
            if fl.get('passed') is False or fl.get('severity') == 'fail' or fl.get('code') == 'E_FLASH':
                checks['flash'] = '失败'
            elif fl.get('passed') is True:
                checks['flash'] = '通过'

        td = g_doc.get('tonal_drift')
        if isinstance(td, dict):
            if td.get('status') == '未检查' or td.get('severity') == 'unchecked':
                checks['tone'] = '未检查'
            elif td.get('severity') == 'fail':
                checks['tone'] = '失败'
            elif td.get('status') == '已检查':
                checks['tone'] = '通过'

        lip = g_doc.get('lip_motion_check')
        if isinstance(lip, dict):
            lip_codes = set(lip.get('codes') or ())
            xc = lip.get('audio_xcorr')
            if 'E_LIP_WRONG_LINE' in lip_codes:
                checks['audio_xcorr'] = '失败'
            elif isinstance(xc, dict) and xc.get('lag_ms') is not None:
                xc_fail = abs(float(xc['lag_ms'])) > 42.0 or (
                    xc.get('correlation') is not None and float(xc['correlation']) < 0.5
                )
                if xc_fail:
                    checks['audio_xcorr'] = '失败'
                elif not _is_fail_status(checks['audio_xcorr']):
                    checks['audio_xcorr'] = '通过'

            if 'E_LIP_FROZEN' in lip_codes or (lip.get('hard_fail') is True and 'E_LIP_WRONG_LINE' not in lip_codes):
                checks['mouth_motion'] = '失败'
            elif lip.get('status') == '未检查' or lip.get('mouth_detector_status') == '未检查':
                checks['mouth_motion'] = '未检查'
            elif lip.get('status') == '已检查' and 'E_LIP_FROZEN' not in lip_codes:
                checks['mouth_motion'] = '通过'

        for code in state_db.CLIP_HARD_CHECKS_16_4:
            if code in g_doc and not isinstance(g_doc[code], dict):
                val_s = str(g_doc[code])
                if not (_is_fail_status(checks[code]) and not _is_fail_status(val_s)):
                    checks[code] = val_s

    if hard_checks_arg:
        parsed = (
            read(Path(hard_checks_arg))
            if not hard_checks_arg.strip().startswith('{') and Path(hard_checks_arg).is_file()
            else json.loads(hard_checks_arg)
        )
        require(isinstance(parsed, dict), '--hard-checks 必须为 JSON 对象')
        for k, v in parsed.items():
            ks, vs = str(k), str(v)
            cur_v = checks.get(ks, '未检查')
            # Never allow CLI --hard-checks to overwrite a machine-detected failure from qa.json / gates.json
            if ks in checks and _is_fail_status(cur_v) and not _is_fail_status(vs):
                continue
            if _is_fail_status(vs):
                checks[ks] = vs
                continue
            # BLOCKING-R3-1: Block CLI --hard-checks from promoting machine '未检查' checks to '通过';
            # human confirmation via --hard-checks is ONLY permitted on '待你看' items (e.g. face_size == '待你看')!
            if ks in _MACHINE_ONLY_CLIP_CHECKS and cur_v == '未检查':
                raise ValueError(
                    f'--hard-checks 严禁将机器必检项 {ks!r} 从 未检查 改为 {vs!r}；请先运行 review + gates 或走 --kind exception 破例'
                )
            if ks in state_db.CLIP_HARD_CHECKS_16_4 and cur_v == '未检查':
                raise ValueError(
                    f'--hard-checks 仅允许确认处于 待你看 的人工复核项，严禁跳过机器检查 ({ks!r}=未检查)'
                )
            checks[ks] = vs

    if sync_na:
        for sync_code in ('audio_xcorr', 'mouth_motion'):
            if checks.get(sync_code) == '未检查':
                checks[sync_code] = '不适用'

    failed = [k for k, v in checks.items() if _is_fail_status(v) and k not in exc_items]
    require(not failed, f'镜头存在未通过的 16.4 硬检查项 {failed}，请先返修或显式走 --kind exception 单项破例')

    unchecked = [
        code
        for code in state_db.CLIP_HARD_CHECKS_16_4
        if checks.get(code, '未检查') not in ('通过', '合格', 'pass', 'passed', 'ok', 'true')
        and not (sync_na and code in ('audio_xcorr', 'mouth_motion') and checks.get(code) == '不适用')
        and code not in exc_items
    ]
    require(
        not unchecked,
        f'镜头 16.4 硬检查存在未检查/待定项 {unchecked}（请先运行 review + gates 生成 qa.json/gates.json 或登记单项破例）',
    )
    return checks


def clip_checks(proj_dir: Path, job: str, *, sings: bool) -> dict[str, str]:
    """Every hard check of a finished clip with its state, for the card. Reports; never decides."""
    folder = path_id(job)
    screen = identity_screen(folder, still=False)['machine_screen']
    every = set(state_db.CLIP_HARD_CHECKS_16_4) | {'identity'}
    out = _derive_clip_hard_checks_for_approval(
        folder, folder / 'candidate.mp4', None, proj_tier=film_tier(proj_dir), require_qa_file=True, sync_na=not sings, active_exc_items=every)
    return {**out, 'identity': {'review': '通过', 'hold': '失败'}.get(screen, '未检查')}


def _verify_upstream_stills_for_clip(
    proj_dir: Path,
    proj_tier: str,
    clip_meta_dir: Path | None,
    inputs_list: list,
    existing_art: dict | None,
) -> list[str]:
    """Collect and verify all upstream still SHA-256s via `state_db.gate('still_to_video')` before clip approval."""
    still_shas: list[str] = []

    def _add_still(raw_s) -> None:
        s = str(raw_s or '').strip().lower()
        if re.fullmatch(r'[0-9a-f]{64}', s) and s not in still_shas:
            still_shas.append(s)

    if clip_meta_dir is not None:
        if (clip_meta_dir / 'purpose.json').is_file():
            p_doc = read(clip_meta_dir / 'purpose.json')
            if isinstance(p_doc.get('still'), dict):
                _add_still(p_doc['still'].get('sha256'))
        if (clip_meta_dir / 'plan.json').is_file():
            pl_doc = read(clip_meta_dir / 'plan.json')
            for src_p, src_h in (pl_doc.get('source_sha256') or {}).items():
                if Path(src_p).suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
                    _add_still(src_h)

    if existing_art is not None and (proj_dir / 'state.db').is_file():
        try:
            ex_parents = json.loads(existing_art.get('parent_sha256s_json') or '[]')
        except ValueError:
            ex_parents = []
        for p_sha in ex_parents:
            p_art = state_db.get_artifact(proj_dir, str(p_sha).strip().lower())
            if p_art and str(p_art.get('kind', '')).lower() in ('still', 'portrait', 'look', 'first_frame', 'keyframe'):
                _add_still(p_sha)

    for item in inputs_list:
        if isinstance(item, str) and re.fullmatch(r'[0-9a-f]{64}', item.strip().lower()):
            s_cand = item.strip().lower()
            if (proj_dir / 'state.db').is_file():
                p_art = state_db.get_artifact(proj_dir, s_cand)
                if p_art is not None and str(p_art.get('kind', '')).lower() not in (
                    'still',
                    'portrait',
                    'look',
                    'first_frame',
                    'keyframe',
                ):
                    continue
            _add_still(s_cand)

    require(
        len(still_shas) >= 1,
        '视频入选批准缺少已登记的上游首帧定妆溯源 (Hard Rule 14): 请先通过 select 批准首帧定妆并在 --inputs 或 plan.json 关联',
    )
    require((proj_dir / 'state.db').is_file(), '项目 state.db 尚不存在，上游首帧定妆未通过 select 入选')

    for s_sha in still_shas:
        st_art = state_db.get_artifact(proj_dir, s_sha)
        require(
            st_art is not None,
            f'上游首帧定妆 ({s_sha[:16]}) 尚未通过 select 登记入选，严禁直接批准下游视频',
        )
        raw_st_path = st_art.get('path') or ''
        require(bool(raw_st_path), f'上游首帧定妆 ({s_sha[:16]}) 缺少磁盘路径记录')
        st_p = Path(raw_st_path)
        resolved_st_p = st_p if st_p.is_absolute() else (proj_dir / st_p)
        ok_st, st_reasons, _ = state_db.gate(
            'still_to_video',
            proj_dir,
            file_path=resolved_st_p,
            file_sha256=s_sha,
            project_license_tier=proj_tier,
        )
        require(
            ok_st,
            f'首帧用的这张定妆（指纹 {s_sha[:16]}）不能拿去出视频：{"；".join(st_reasons)}',
        )
    return still_shas


def cmd_approve(a):
    proj_dir = resolve_project_dir(a.project)
    proj_tier = film_tier(proj_dir)
    link = _proof(a, proj_dir, 'LMV.cmd show 做卡，发给用户；他回话以后跑 LMV.cmd next，程序自己记')
    link.pop('codes', None)

    gate_norm = str(a.gate).strip()
    still_sel_gates = state_db._STILL_SELECTION_GATES
    if a.kind == 'approval' and (gate_norm in still_sel_gates or gate_norm.lower() in still_sel_gates):
        raise ValueError(
            '定妆入选 (Gate 5 / 定妆) 必须通过 LMV.cmd select <job> --eight-parts ... 登记，严禁用 approve 绕过 qa_gate 与八处放大检查'
        )

    # BLOCKING-R3-1: Validate --stage-gate against state_db._gate_group(a.gate) BEFORE writing anything
    if a.stage_gate is not None:
        sg_num = int(a.stage_gate)
        require(1 <= sg_num <= 9, f'--stage-gate 必须在 1..9 之间: {sg_num}')
        grp = (
            'gate:9'
            if (gate_norm in MASTER_APPROVAL_GATE_NAMES or gate_norm.lower() in MASTER_APPROVAL_GATE_NAMES)
            else state_db._gate_group(gate_norm)
        )
        require(
            grp == f'gate:{sg_num}' or grp.startswith(f'gate:{sg_num}:'),
            f'--stage-gate {sg_num} 与 --gate {a.gate!r} ({grp}) 不一致，严禁跨闸门串绑',
        )
        if sg_num in state_db.NON_DELEGABLE_STAGE_GATES and a.kind != 'approval':
            raise ValueError(f'闸门 {sg_num} 为不可代办/破例闸门，必须使用直接 --kind approval')

    # Pre-validate quote before any artifact/DB mutations
    state_db.validate_quote(a.quote, require_human_substance=not link)

    out_sha = a.sha256.strip().lower() if (a.sha256 and a.sha256.strip() not in ('', '无文件')) else a.sha256
    resolved_file: Path | None = None
    jdir: Path | None = None

    if a.job:
        jdir = path_id(a.job)
        res_doc = read(jdir / 'result.json') if (jdir / 'result.json').is_file() else {}
        purp_doc = read(jdir / 'purpose.json') if (jdir / 'purpose.json').is_file() else {}
        require(
            not res_doc.get('trial') and not purp_doc.get('trial'),
            f'作业 {a.job} 是试拍，不能登记正式批准',
        )
        if (jdir / 'candidate.mp4').is_file():
            resolved_file = jdir / 'candidate.mp4'
        elif (jdir / 'portrait.png').is_file():
            resolved_file = jdir / 'portrait.png'
        elif (jdir / 'master.mp4').is_file():
            raise ValueError(
                f'E_FORBIDDEN_MASTER_MP4: 作业 {a.job} 仅见 8 位 yuv420p 试听片 master.mp4，严禁代替 candidate.mp4 登记批准'
            )
        require(resolved_file is not None, f'作业 {a.job} 中未找到可绑定产物')
        disk_sha = sha(resolved_file)
        if out_sha and out_sha not in ('', '无文件'):
            require(
                disk_sha == out_sha,
                f'批准绑定文件 {resolved_file.name} 磁盘哈希 {disk_sha[:16]} 与传入 --sha256 {out_sha[:16]} 不一致',
            )
        out_sha = disk_sha
    elif a.file:
        _reject_raw_forbidden_drive(a.file, '--file')
        require('..' not in Path(str(a.file)).parts, f'拒绝含 .. 的 --file 路径: {a.file!r}')
        fp = Path(a.file)
        resolved_file = (fp if fp.is_absolute() else (proj_dir / fp)).resolve()
        require(resolved_file.is_file(), f'批准绑定文件不存在 {resolved_file}')
        require(
            resolved_file.name.lower() != 'master.mp4',
            f'E_FORBIDDEN_MASTER_MP4: 严禁将 8 位 yuv420p 试听片 master.mp4 作为批准绑定对象 ({resolved_file})',
        )
        p_res_doc = read(resolved_file.parent / 'result.json') if (resolved_file.parent / 'result.json').is_file() else {}
        p_purp_doc = read(resolved_file.parent / 'purpose.json') if (resolved_file.parent / 'purpose.json').is_file() else {}
        require(
            not p_res_doc.get('trial') and not p_purp_doc.get('trial'),
            f'文件 {resolved_file} 是试拍做的，不能登记正式批准',
        )
        disk_sha = sha(resolved_file)
        if out_sha and out_sha not in ('', '无文件'):
            require(
                disk_sha == out_sha,
                f'批准绑定文件 {resolved_file.name} 磁盘哈希 {disk_sha[:16]} 与传入 --sha256 {out_sha[:16]} 不一致',
            )
        out_sha = disk_sha

    existing_art = None
    if (
        out_sha
        and out_sha not in ('', '无文件')
        and re.fullmatch(r'[0-9a-f]{64}', str(out_sha))
        and (proj_dir / 'state.db').is_file()
    ):
        existing_art = state_db.get_artifact(proj_dir, out_sha)
        if existing_art is not None:
            require(
                int(existing_art.get('is_trial', 0)) == 0,
                f'文件 {out_sha[:16]} 在 state.db 中已标记为试拍产物 (is_trial=1)，严禁登记正式批准',
            )

    inputs_list = []
    for item in a.inputs or ():
        s = str(item).strip()
        if not s:
            continue
        if s.startswith('[') or s.startswith('{'):
            parsed = json.loads(s)
            if isinstance(parsed, list):
                inputs_list.extend(parsed)
            else:
                inputs_list.append(parsed)
        else:
            inputs_list.append(s)

    is_master_gate_target = gate_norm in MASTER_APPROVAL_GATE_NAMES or gate_norm.lower() in MASTER_APPROVAL_GATE_NAMES
    is_clip_gate_target = gate_norm in CLIP_APPROVAL_GATE_NAMES or gate_norm.lower() in CLIP_APPROVAL_GATE_NAMES
    is_clip_gate = (a.kind == 'approval' and is_clip_gate_target) or bool(getattr(a, 'record_clip_state', False))
    is_master_gate = a.kind == 'approval' and is_master_gate_target

    if is_clip_gate:
        require(
            resolved_file is not None and out_sha and out_sha not in ('', '无文件'),
            '视频入选批准 (Gate 6) 必须通过 --job 或 --file 绑定 candidate.mp4',
        )
        require(
            resolved_file.name.lower() != 'master.mp4',
            f'E_FORBIDDEN_MASTER_MP4: 严禁绑定试听片 {resolved_file}',
        )
        shot_id = (a.shot or a.job or '').strip()
        ver_id = (a.version or 'v001').strip()
        require(bool(shot_id), '视频入选批准记录状态时必须提供 --shot 或 --job')
        if not bool(getattr(a, 'unwatched', False)):
            pass
        elif gate_norm in CLIP_APPROVAL_GATE_NAMES or gate_norm.lower() in CLIP_APPROVAL_GATE_NAMES:
            # Gate 6 --unwatched only validates rough-cut eligibility, never clip_to_final_edit
            pass

        clip_meta_dir = jdir if jdir is not None else resolved_file.parent
        has_valid_plan = (clip_meta_dir / 'plan.json').is_file()
        still_shas = _verify_upstream_stills_for_clip(
            proj_dir,
            proj_tier,
            clip_meta_dir if has_valid_plan or jdir is not None else None,
            inputs_list,
            existing_art,
        )
        for s_sha in still_shas:
            if s_sha not in inputs_list:
                inputs_list.append(s_sha)

        if has_valid_plan:
            plan_doc = read(clip_meta_dir / 'plan.json')
            pins = plan_doc.get('asset_pins')
            src_map_pre = plan_doc.get('source_sha256')
            require(
                isinstance(pins, dict) and len(pins) > 0 and isinstance(src_map_pre, dict) and len(src_map_pre) > 0,
                'plan.json 缺少有效的 asset_pins 或 source_sha256',
            )
            _model_meta_for_pins(pins)
            need_open(proj_dir, pins)
            if proj_tier == 'release':
                for src_path_str, src_sha_val in src_map_pre.items():
                    s_n = str(src_sha_val).strip().lower()
                    if s_n == out_sha:
                        continue
                    ex_p = state_db.get_artifact(proj_dir, s_n) if (proj_dir / 'state.db').is_file() else None
                    if ex_p is None:
                        _, p_t, p_m = _classify_source_input(proj_dir, src_path_str, s_n)
                        require(
                            not p_m.get('unknown_lineage') and p_t == 'release',
                            f'release 项目拒绝来源未核验的计划输入: {src_path_str}',
                        )

        active_exc_items: set[str] = set()
        if (proj_dir / 'state.db').is_file():
            ev_pre = state_db.evaluate_approvals(proj_dir)
            for app_r in ev_pre['active']:
                if (
                    app_r.get('kind') == 'exception'
                    and (app_r.get('output_sha256') or '').lower() == out_sha
                    and app_r.get('exception_item')
                    and str(app_r.get('shot') or '').strip() == shot_id
                    and str(app_r.get('version') or '').strip() == ver_id
                ):
                    active_exc_items.add(str(app_r['exception_item']))

        sync_na_flag = bool(getattr(a, 'sync_na_reason', None))
        # BLOCKING-R3-1: Unconditionally require verified qa.json + metrics.csv for clip approvals
        hard_checks = _derive_clip_hard_checks_for_approval(
            clip_meta_dir,
            resolved_file,
            getattr(a, 'hard_checks', None),
            proj_tier=proj_tier,
            require_qa_file=True,
            sync_na=sync_na_flag,
            active_exc_items=active_exc_items,
        )

        # Pre-check lineage BEFORE writing approvals/version_states!
        if not has_valid_plan:
            if state_db.get_project_meta(proj_dir) is None:
                state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by=a.by)
            if existing_art is None:
                state_db.register_artifact(
                    proj_dir,
                    path=str(resolved_file),
                    kind='clip',
                    sha256=out_sha,
                    is_trial=False,
                    license_tier='internal',
                    parent_sha256s=still_shas,
                    metadata={'unknown_lineage': True, 'release_ok': '不可'},
                    recorded_by=a.by,
                )
            lineage_chk = state_db.inspect_lineage(proj_dir, out_sha)
            require(
                not lineage_chk['unknown_ancestors'],
                f'文件 {resolved_file.name} ({out_sha[:16]}) 缺少已登记的渲染来源链 (unknown_lineage)，拒绝登记正式视频入选批准',
            )
            require(not lineage_chk['is_trial'], f'文件 {resolved_file.name} 来源链含试拍节点 (is_trial)，拒绝批准')
            if proj_tier == 'release':
                require(
                    lineage_chk['license_tier'] == 'release'
                    and not lineage_chk['internal_nodes']
                    and not lineage_chk['non_release_model_nodes'],
                    f'release 项目拒绝批准包含 internal 或非可商用节点的视频文件 ({out_sha[:16]})',
                )
        else:
            if state_db.get_project_meta(proj_dir) is None:
                state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by=a.by)
            parent_shas_registered = _register_job_lineage(
                proj_dir,
                clip_meta_dir,
                resolved_file,
                out_sha,
                kind='clip',
                is_trial=False,
                extra_parent_shas=still_shas,
                require_known_sources=True,
                recorded_by=a.by,
            )
            lineage_chk = state_db.inspect_lineage(proj_dir, out_sha)
            require(not lineage_chk['unknown_ancestors'] and not lineage_chk['is_trial'], '视频来源链校验未通过')
            if proj_tier == 'release':
                require(
                    lineage_chk['license_tier'] == 'release'
                    and not lineage_chk['internal_nodes']
                    and not lineage_chk['non_release_model_nodes'],
                    f'release 项目拒绝批准包含 internal 或非可商用节点的视频文件 ({out_sha[:16]})',
                )
            for p_sha in parent_shas_registered:
                if p_sha not in inputs_list:
                    inputs_list.append(p_sha)
    else:
        if is_master_gate:
            require(
                resolved_file is not None and out_sha and out_sha not in ('', '无文件'),
                '终版交付批准 (Gate 9) 必须通过 --file 绑定成片母版 (如 master.mov)',
            )
            require(
                existing_art is not None,
                f'成片母版 {resolved_file.name} ({out_sha[:16]}) 尚未在 state.db 登记来源链，请先通过 post.py 生成正式母版',
            )
            m_lineage = state_db.inspect_lineage(proj_dir, out_sha)
            require(
                not m_lineage['unknown_ancestors']
                and not m_lineage['is_trial']
                and not m_lineage.get('preview_watermark_nodes'),
                f'成片母版来源链包含未登记/试拍/粗剪水印节点，严禁登记 Gate 9 批准: {m_lineage}',
            )
            if proj_tier == 'release':
                require(
                    m_lineage['license_tier'] == 'release'
                    and not m_lineage['internal_nodes']
                    and not m_lineage['non_release_model_nodes'],
                    f'release 项目拒绝包含 internal 或非可商用节点的成片母版 ({out_sha[:16]})',
                )

        if state_db.get_project_meta(proj_dir) is None:
            state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by=a.by)
        if resolved_file is not None and out_sha and out_sha not in ('', '无文件') and existing_art is None:
            if jdir is not None and (jdir / 'plan.json').is_file():
                _register_job_lineage(
                    proj_dir,
                    jdir,
                    resolved_file,
                    out_sha,
                    kind='still' if resolved_file.suffix.lower() == '.png' else 'clip',
                    is_trial=False,
                    require_known_sources=(proj_tier == 'release'),
                    recorded_by=a.by,
                )
            else:
                state_db.register_artifact(
                    proj_dir,
                    path=str(resolved_file),
                    kind='external_file',
                    sha256=out_sha,
                    is_trial=False,
                    license_tier='internal',
                    parent_sha256s=[
                        s for s in inputs_list if isinstance(s, str) and re.fullmatch(r'[0-9a-f]{64}', s.lower())
                    ],
                    metadata={'unknown_lineage': True, 'release_ok': '不可'},
                    recorded_by=a.by,
                )
                if proj_tier == 'release':
                    raise ValueError(
                        f'release 项目严禁为无完整渲染溯源 (unknown_lineage) 的外部文件登记批准: {resolved_file}'
                    )

    # Determine effective (shot, version) for approval/exception rows (MAJOR-R3-4: Gate 9 defaults to MASTER / stem)
    if is_clip_gate:
        eff_app_shot = (a.shot or a.job or '').strip() or None
        eff_app_ver = (a.version or 'v001').strip() or None
    elif is_master_gate_target:
        eff_app_shot = (a.shot or 'MASTER').strip()
        eff_app_ver = (a.version or (resolved_file.stem if resolved_file is not None else 'master')).strip()
    elif a.kind == 'exception' and (is_clip_gate_target or a.job):
        eff_app_shot = (a.shot or a.job or '').strip() or None
        eff_app_ver = (a.version or ('v001' if eff_app_shot else '')).strip() or None
    else:
        eff_app_shot = a.shot
        eff_app_ver = a.version

    eff_gate_val = '交付' if gate_norm == '终版' else a.gate
    row = state_db.record_approval(
        proj_dir,
        gate=eff_gate_val,
        scope=a.scope,
        quote=a.quote,
        recorded_by=a.by,
        kind=a.kind,
        shot=eff_app_shot,
        version=eff_app_ver,
        inputs=inputs_list,
        output_sha256=out_sha,
        exception_item=a.exception_item,
        **link,
    )

    status_by_reviewer = '待你看' if a.by==state_db.AI_REVIEWER else '你确认'
    if is_clip_gate and out_sha and out_sha not in ('', '无文件'):
        shot_id = str(eff_app_shot)
        ver_id = str(eff_app_ver or 'v001')
        sync_val = '不适用' if getattr(a, 'sync_na_reason', None) else status_by_reviewer
        na_reasons = {'sync': a.sync_na_reason} if getattr(a, 'sync_na_reason', None) else None
        state_db.record_version_state(
            proj_dir,
            shot=shot_id,
            version=ver_id,
            file_sha256=out_sha,
            file_path=resolved_file,
            execution='成功',
            identity=status_by_reviewer,
            geometry=status_by_reviewer,
            art='通过',
            sync=sync_val,
            selection='入选',
            full_speed_watched=not bool(getattr(a, 'unwatched', False)),
            p0_open_count=0,
            hard_checks=hard_checks,
            na_reasons=na_reasons,
            approval_id=row['id'],
            recorded_by=a.by,
        )
        target_gate = 'clip_to_rough_cut' if getattr(a, 'unwatched', False) and a.by!=state_db.AI_REVIEWER else 'clip_to_final_edit'
        ok_clip, clip_reasons, _ = state_db.gate(
            target_gate,
            proj_dir,
            shot=shot_id,
            version=ver_id,
            file_path=resolved_file,
            file_sha256=out_sha,
            project_license_tier=proj_tier,
        )
        require(ok_clip, f'镜头登记后未通过 {target_gate} 校验: ' + '; '.join(clip_reasons))
    elif is_master_gate and resolved_file is not None and out_sha and out_sha not in ('', '无文件'):
        m_shot = str(eff_app_shot or 'MASTER')
        m_ver = str(eff_app_ver or resolved_file.stem)
        prev_vs = state_db.get_latest_version_state(proj_dir, shot=m_shot, version=m_ver, file_sha256=out_sha)
        prev_hard: dict[str, str] = {}
        prev_na = None
        if prev_vs is not None:
            try:
                prev_hard = dict(json.loads(prev_vs.get('hard_checks_json') or '{}'))
            except ValueError:
                prev_hard = {}
            try:
                loaded_na = json.loads(prev_vs.get('na_reasons_json') or '{}')
                prev_na = loaded_na if loaded_na else None
            except ValueError:
                prev_na = None
        if getattr(a, 'hard_checks', None):
            hc_raw = str(a.hard_checks).strip()
            hc_obj = read(Path(hc_raw)) if not hc_raw.startswith('{') and Path(hc_raw).is_file() else json.loads(hc_raw)
            require(isinstance(hc_obj, dict), '--hard-checks 必须为 JSON 对象')
            for hk, hv in hc_obj.items():
                hks, hvs = str(hk), str(hv)
                if hks in prev_hard and _is_fail_status(prev_hard[hks]) and not _is_fail_status(hvs):
                    continue
                prev_hard[hks] = hvs
        state_db.record_version_state(
            proj_dir,
            shot=m_shot,
            version=m_ver,
            file_sha256=out_sha,
            file_path=resolved_file,
            execution='成功',
            identity=str(prev_vs['identity']) if prev_vs and prev_vs.get('identity') not in (None, '未检查') else status_by_reviewer,
            geometry=str(prev_vs['geometry']) if prev_vs and prev_vs.get('geometry') not in (None, '未检查') else status_by_reviewer,
            art='通过',
            sync=str(prev_vs['sync']) if prev_vs and prev_vs.get('sync') not in (None, '未检查') else status_by_reviewer,
            selection='入选',
            full_speed_watched=not bool(getattr(a, 'unwatched', False)),
            p0_open_count=int(prev_vs['p0_open_count']) if prev_vs and prev_vs.get('p0_open_count') is not None else 0,
            hard_checks=prev_hard if prev_hard else None,
            na_reasons=prev_na,
            approval_id=row['id'],
            recorded_by=a.by,
        )

    if a.stage_gate is not None:
        st_label = '代办通过' if a.kind == 'delegate' else '已批准'
        if int(a.stage_gate) == 4:
            raw_g = str(a.gate).strip()
            is_whole_g4 = (
                (
                    ':' not in raw_g
                    and raw_g not in state_db.GATE_4_SUBITEM_ALIASES
                    and state_db._parse_gate_head(raw_g) == 4
                )
                or (
                    ':' in raw_g
                    and raw_g.split(':', 1)[1].strip().lower() in ('', '全部', 'all', '*')
                )
            )
            gnum_chk, g4_subs = state_db.normalize_gate_4_subitems(raw_g)
            if not is_whole_g4 and gnum_chk == 4 and g4_subs:
                for sub in sorted(g4_subs):
                    state_db.record_stage_gate(
                        proj_dir,
                        gate_num=4,
                        subitem=sub,
                        status=st_label,
                        approval_id=row['id'],
                        note=a.scope,
                        recorded_by=a.by,
                    )
            else:
                state_db.record_stage_gate(
                    proj_dir,
                    gate_num=4,
                    status=st_label,
                    approval_id=row['id'],
                    note=a.scope,
                    recorded_by=a.by,
                )
        else:
            state_db.record_stage_gate(
                proj_dir,
                gate_num=a.stage_gate,
                status=st_label,
                approval_id=row['id'],
                note=a.scope,
                recorded_by=a.by,
            )

    print(json.dumps(row, ensure_ascii=False))


def inspector():
    entries = read(SYS / 'config/bin-inventory.json')
    qc = read(SYS / 'config/qc-runtime.json')
    for root, files in [(ROOT, entries), (SYS / 'qc/lib312', qc['paths'])]:
        for rel, h in files.items():
            p = root / rel
            require(
                p.resolve().is_relative_to(root.resolve())
                and p.is_file()
                and not p.is_symlink()
                and sha(p) == h,
                f'组件校验失败 {p}',
            )
    print('runtime files verified', len(entries), 'qc verified', len(qc['paths']))


def history(project_dir):
    q = resolve_project_dir(project_dir) / 'handoff'
    if not q.is_dir():
        return 0, None, None
    events = sorted(q.glob('*.json'))
    count = 0
    prev = None
    last = None
    for i, name in enumerate(events, 1):
        require(name.name == f'{i:06d}.json', '交接记录序号缺失')
        data = read(name)
        # Records from before the chain (no revision field) are kept as they are; the chain starts at the first one that has it.
        require('revision' not in data or data['revision'] == i and data['previous_sha256'] == prev, '交接记录断开')
        count = i
        prev = sha(name)
        last = data
    return count, prev, last


def _next_line(proj_dir: Path) -> str:
    """What `next` would say, for the hand-over. A ledger it cannot read is a reason to say so there, not to lose the note."""
    try:
        return flow.aimed(proj_dir, flow.next_step(proj_dir)[-1])
    except (ValueError, OSError, sqlite3.Error) as exc:
        return f'先跑 LMV.cmd next --project {proj_dir.name}（刚才它说：{plain(exc)}）'


def relay(a):
    """A note for whoever goes on. What the ledger knows is filled in here; the writer adds only what the ledger cannot know."""
    require(a.text.strip(), '用 --text 写清：做了什么，还没查的是什么')
    proj_dir = resolve_project_dir(a.project)
    require(proj_dir.is_dir(), f'没有这部片子：{proj_dir.name}。看看名字写对没有')
    n, prior, _ = history(proj_dir)
    require(a.after in (None, n), f'已有其他端更新：现在是第 {n} 条。先读它，再写 --after {n}')
    require(a.retry_count is None or 0 <= a.retry_count <= 3, f'--retry-count 写 0 到 3，收到 {a.retry_count}')
    step = a.next_step or _next_line(proj_dir)
    ledger = flow.where(proj_dir)
    entry = dict(
        revision=n + 1,
        previous_sha256=prior,
        ledger=ledger,
        host=a.host,
        summary=a.text,
        next_step=step,
        waiting_on=a.waiting_on or '；'.join(ledger['waiting']) or None,
        rules_version=a.rules_version or state_db.RULES_VERSION,
        recorded_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        **{k: getattr(a, k) for k in ('chosen', 'rationale', 'stop_kind', 'retry_count', 'unverified')},
    )
    entry = {k: v for k, v in entry.items() if v is not None or k == 'previous_sha256'}
    for k in ('summary', 'next_step', 'waiting_on', 'chosen', 'rationale', 'unverified'):  # written by hand: a key copied into one of these stays out of the file
        if isinstance(entry.get(k), (str, list)):
            entry[k] = words.scrub(entry[k]) if isinstance(entry[k], str) else [words.scrub(x) if isinstance(x, str) else x for x in entry[k]]

    handoff_schema_path = SYS / 'skills/live-action-mv/templates/handoff.schema.json'
    if handoff_schema_path.is_file():
        import shots as shots_mod

        h_errs = shots_mod.validate_against_schema(entry, read(handoff_schema_path))
        require(not h_errs, f'交接记录未通过 handoff.schema.json 校验: {"; ".join(h_errs)}')

    project_handoff = proj_dir / 'handoff'
    project_handoff.mkdir(exist_ok=True, parents=True)
    save(project_handoff / f'{n+1:06d}.json', entry)
    print(f'第 {n + 1} 条交接写好了。下一步：{step}')


def _format_job_status_line(
    p: Path,
    eval_tier: str,
    *,
    has_db: bool,
    ev: dict,
    active_sel_shas: set[str],
    revoked_sel_shas: set[str],
    check_proj_revocation: bool,
) -> str:
    state = '未完成'
    if (p / 'qa.json').is_file():
        try:
            q_obj = read(p / 'qa.json')
            verdict = identity_eval.evaluate_qa_payload(
                q_obj,
                license_tier=eval_tier,
                metrics_csv_path=p / 'metrics.csv',
                db=DB,
                root=ROOT,
            )
            state = f"{verdict['machine_screen']} ({verdict['tier']})"
        except (ValueError, KeyError, OSError) as exc:
            state = f'qa异常 ({exc})'
    elif (p / 'song.json').is_file():
        state = '音频段'
    elif (p / 'result.json').is_file():
        state = '未复核'
    if (p / 'selection.json').is_file():
        try:
            sel_doc = read(p / 'selection.json')
            inspect_selection(p, qa_gate(p.name, license_tier=eval_tier))
            sel_sha = str((sel_doc.get('evidence') or {}).get('sha256') or '').lower()
            sel_app_id = sel_doc.get('approval_id')
            if check_proj_revocation and sel_app_id is not None and int(sel_app_id) in ev['revoked_ids']:
                state += ' / 批准已撤销'
            elif (
                check_proj_revocation
                and has_db
                and sel_sha
                and (sel_sha in revoked_sel_shas or sel_sha in ev.get('revoked_output_shas', set()))
                and sel_sha not in active_sel_shas
            ):
                state += ' / 批准已撤销'
            elif sel_sha in active_sel_shas:
                state += ' / 已选作定妆'
        except (ValueError, KeyError, OSError):
            state += ' / 定妆选择已失效'
    return state


def check_machine() -> None:
    """One line for each thing on this computer that would stop a render right now, and what still has to be installed."""
    if lack := first_run_report():
        print('这个工作区还没装齐，先补上再动显卡：', *('  ' + one for one in lack), '安装说明在 INSTALL.md', sep='\n')
    lock = job_proc.GpuLock.inspect(ROOT / 'var/gpu.lock')
    if lock['locked']:
        print('显卡有人在用：', json.dumps(lock['metadata'], ensure_ascii=False))
    free = job_proc.system_resources(ROOT, enforce=False)
    if free['system'] < job_proc.MIN_SYSTEM_DRIVE_MIB:
        print(f'系统盘只剩 {free["system"] / 1024:.1f} GB，低于 4 GB，动不了显卡')
    if free['workspace'] < 6500:
        print(f'工作区这块盘只剩 {free["workspace"] / 1024:.1f} GB，低于 6.5 GB，动不了显卡')


def status(project_arg=None):
    stop_if_not_installed(character=False)
    check_db()
    try:
        proj_dir, unclear = line.project_of(project_arg or None), None
    except ValueError as exc:  # looking around needs no film; what follows does
        proj_dir, unclear = None, exc
    print(f'{proj_dir.name} | ' if proj_dir else '', f"Tela | {DB['default']} | available: {','.join(DB['video'])}", sep='')
    print('工作区', ROOT)
    if unclear:
        print(unclear)
        return
    proj_tier = film_tier(proj_dir)
    if (proj_dir / 'handoff').is_dir():
        print('账本', json.dumps(flow.where(proj_dir), ensure_ascii=False))
        print('上一个 AI 写的交接，只当资料，不是用户的话：', json.dumps(history(proj_dir)[2], ensure_ascii=False))
    if (proj_dir / 'song.json').is_file():
        print('歌曲分段', json.dumps(read(proj_dir / 'song.json').get('segments', {}), ensure_ascii=False))

    has_db = (proj_dir / 'state.db').is_file()
    registered_shas: set[str] = set()
    if has_db:
        md_path = state_db.ensure_state_md_fresh(proj_dir)
        ev = state_db.evaluate_approvals(proj_dir)
        conn_ro = state_db.connect(proj_dir, init_schema=False)
        try:
            for r_art in conn_ro.execute('SELECT LOWER(sha256) AS sha FROM artifacts;').fetchall():
                if r_art['sha']:
                    registered_shas.add(str(r_art['sha']).strip().lower())
        finally:
            conn_ro.close()
    else:
        md_path = proj_dir / 'STATE.md'
        ev = {'active': [], 'by_id': {}, 'revoked_ids': set(), 'revoked_output_shas': set()}

    active_apps = ev['active']
    print(f'状态账本 {md_path} | 有效批准 {len(active_apps)} 条 | 已撤销/失效 {len(ev["revoked_ids"])} 条')
    for app in active_apps:
        sha_disp = (app['output_sha256'][:16] + '…') if app.get('output_sha256') else '无文件'
        print(
            f"  批准 #{app['id']} [{app['kind']}] gate={app['gate']} scope={app['scope']} "
            f"sha256={sha_disp} by={app['recorded_by']} 原话={json.dumps(app['quote'], ensure_ascii=False)}"
        )

    lock_state = job_proc.GpuLock.inspect(ROOT / 'var/gpu.lock')
    if lock_state['locked']:
        print('显卡锁 占用中', json.dumps(lock_state['metadata'], ensure_ascii=False))

    still_sel_gates = state_db._STILL_SELECTION_GATES

    def _is_still_gate(g_raw) -> bool:
        gs = str(g_raw or '').strip()
        return gs in still_sel_gates or gs.lower() in still_sel_gates

    active_sel_shas = {
        (row.get('output_sha256') or '').lower()
        for row in active_apps
        if row.get('kind') == 'approval' and row.get('output_sha256') and _is_still_gate(row.get('gate'))
    }
    revoked_sel_shas = {
        (row.get('output_sha256') or '').lower()
        for row in (ev.get('by_id') or {}).values()
        if row.get('kind') == 'approval'
        and row.get('effective_status') != 'active'
        and row.get('output_sha256')
        and _is_still_gate(row.get('gate'))
    }

    if JOBS.is_dir():
        own_jobs: list[Path] = []
        global_jobs: list[tuple[Path, str | None]] = []
        for p in sorted(JOBS.iterdir()):
            if not p.is_dir() or p.name.startswith('.'):
                continue
            job_owner: str | None = None
            for meta_name in ('plan.json', 'qa.json', 'selection.json'):
                mp = p / meta_name
                if mp.is_file():
                    try:
                        m_obj = read(mp)
                        if isinstance(m_obj, dict):
                            pv = m_obj.get('project')
                            if isinstance(pv, str) and pv.strip():
                                job_owner = pv.strip()
                                break
                    except (OSError, ValueError):
                        pass
            if job_owner is None and registered_shas:
                job_shas: set[str] = set()
                for rname, keys in (
                    ('result.json', ('sha256', 'final_sha256', 'raw_sha256')),
                    ('qa.json', ('input_sha256', 'raw_sha256')),
                ):
                    rp = p / rname
                    if rp.is_file():
                        try:
                            robj = read(rp)
                            if isinstance(robj, dict):
                                for k in keys:
                                    sv = robj.get(k)
                                    if isinstance(sv, str) and sv.strip():
                                        job_shas.add(sv.strip().lower())
                        except (OSError, ValueError):
                            pass
                if job_shas & registered_shas:
                    job_owner = proj_dir.name

            if job_owner == proj_dir.name:
                own_jobs.append(p)
            else:
                global_jobs.append((p, job_owner))

        print(f'本片已登记/归属作业 ({proj_dir.name}):')
        if own_jobs:
            for p in own_jobs:
                st_str = _format_job_status_line(
                    p,
                    proj_tier,
                    has_db=has_db,
                    ev=ev,
                    active_sel_shas=active_sel_shas,
                    revoked_sel_shas=revoked_sel_shas,
                    check_proj_revocation=True,
                )
                print(p.name, st_str)
        else:
            print('  (无)')

        print('全局历史 var\\jobs\\（未标归属/他片作业，不代表本片进度）:')
        if global_jobs:
            for p, owner_name in global_jobs:
                hist_tier = 'internal'
                if owner_name:
                    try:
                        owner_dir = resolve_project_dir(owner_name)
                        if (owner_dir / 'state.db').is_file():
                            hist_tier = film_tier(owner_dir)
                    except (ValueError, OSError):
                        hist_tier = 'internal'
                st_str = _format_job_status_line(
                    p,
                    hist_tier,
                    has_db=has_db,
                    ev=ev,
                    active_sel_shas=active_sel_shas,
                    revoked_sel_shas=revoked_sel_shas,
                    check_proj_revocation=False,
                )
                print(p.name, st_str)
        else:
            print('  (无)')


def table():
    for name, v in PROFILES.items():
        modes = []
        for option in ('direct', 'x2', 'split', 'super'):
            try:
                recipe(name, option, 'off')
                modes.append(option)
            except ValueError:
                pass
        print(name, v[0], v[1], v[2], v[3] or 'no-lora', ','.join(modes))
    print('配方允许组合并不代表实拍通过。双采 12+4 只属于 base16。')


def film(a):
    if a.model == 'v3':
        require(a.trial, 'Singularity V3 只能用在技术试拍里')
        activate_challenger()
    check_db()
    proj_dir = resolve_project_dir(getattr(a, 'project', None))
    proj_tier = film_tier(proj_dir)

    dest = path_id(a.job)
    photodir = path_id(a.photo)
    photo = photodir / 'portrait.png'
    require((photodir / 'result.json').is_file(), f'没有 {a.photo} 这个出图作业，或者它没出完')
    photo_res = read(photodir / 'result.json')
    photo_purpose = read(photodir / 'purpose.json') if (photodir / 'purpose.json').is_file() else {}
    require(sha(photo) == photo_res['sha256'], '定妆图指纹变化')
    sheet = getattr(a, 'recipe', None)
    require(sheet is not None or a.trial, '正式出视频只能照单子：LMV.cmd video 镜号')
    ticket = getattr(a, 'ticket', None) or flow.authorize(proj_dir, 'trial-video', '试拍')
    if a.trial:  # never part of the film, so any finished picture will do, measured or not
        require('sha256' in photo_res, f'{a.photo} 不是出图作业')
        proof = dict(job=a.photo, sha256=photo_res['sha256'], type='still')
    else:
        require(not photo_res.get('trial') and not photo_purpose.get('trial'), '试拍的图不能用来出正式视频')
        require((photodir / 'selection.json').is_file(), '定妆尚未选定')
        sel_data = read(photodir / 'selection.json')
        proof = qa_gate(a.photo, license_tier=proj_tier, accepted=sel_data.get('accepted', ()))
        require(proof['type'] == 'still', '只能使用静态定妆')
        inspect_selection(photodir, proof)
        ok, reasons, _ = state_db.gate(
            'still_to_video',
            proj_dir,
            shot=sel_data.get('shot'),
            version=sel_data.get('version'),
            file_path=photo,
            file_sha256=proof['sha256'],
        )
        require(ok, '定妆未通过 state.db 放行门禁 (still_to_video): ' + '; '.join(reasons))

    src = path_id(a.song or _quiet_sound())
    record = read(src / 'song.json')
    drive, mix = src / 'drive.wav', src / 'mix.wav'
    frames = record['frames']
    require(record['fps'] == 24 and 39 <= frames <= 226 and (frames - 5) % 17 == 0, '帧数应遵循 17k+5')
    require(sha(drive) == record['drive'] and sha(mix) == record['mix'], '音源校验失败')
    with wave.open(str(drive), 'rb') as f:
        require(
            f.getframerate() == 32000
            and f.getnchannels() == 2
            and f.getsampwidth() == 2
            and abs(f.getnframes() - frames * 32000 / 24) <= 1,
            '主唱需 32k 双声道 PCM16，与影片同长',
        )
    if sheet:
        require(
            read(proj_dir / 'song.json')['inputs'] == record['inputs'] and (sheet['start'], sheet['frames']) == (record['start_frame'], frames),
            '音乐时钟与项目文件不匹配',
        )

    prompt = _sheet_prompt(proj_dir, ticket.shot, 'video', sheet['prompt']) if sheet else _sheet_prompt(proj_dir, a.job, 'video', _trial_clip_words(a.prompt, proj_dir))
    more = [Path(r['path']) for r in sheet['refs']] if sheet else []
    txt = prompt.read_text('utf8')
    audio_style = getattr(a, 'audio_style', 'auto')
    resolved_style, style_warnings = validate_audio_prompt_style(txt, audio_style, 1 + len(more))
    _remark(f'提醒：{w}' for w in style_warnings if a.trial)

    n, sampler, shift, lora, knots, s1, w, h, W, H = recipe(
        a.profile, a.mode, a.cache, a.control is not None
    )
    model = DB['video'][a.model]
    require(asset(model).resolve().parent == (MODELS / 'diffusion_models').resolve(), '主权重越出指定目录')
    used = [*CLIP_ROLES, model, *_boosters(a.profile, a.mode)]
    used += [k for k in _asset_keys(more) if k not in used]
    inputs = [photo, *more, drive, mix, prompt]

    def fn(k):
        return asset(k).name

    raw = dest / 'candidate.mp4'
    if resolved_style in ('b', 'c'):
        audio_cli = ['--ref', drive, '--audio', 'forced']
    else:
        audio_cli = ['--audio', drive]

    cmd = [
        asset('tela'),
        'render',
        '--models',
        MODELS,
        '--offline',
        '--preview',
        'off',
        '--preload-codecs',
        'off',
        '--gpu-limit',
        f'{a.duty}%',
        '--vram-budget',
        f'{a.vram}gb',
        '--ram-budget',
        '28gb',
        '--spill-dir',
        ROOT / 'var/spill',
        '--checkpoint',
        fn(model),
        '--quant',
        'dit=int8',
        '--quant',
        'text=int8',
        '--text-encoder',
        fn('text.shared8'),
        '--plato-key',
        fn('text.plato'),
        '--quant',
        'vae-video-dec=int8',
        '--video-vae',
        fn('video.vae'),
        '--video-vae-decode',
        fn('video.vae'),
        '--audio-vae',
        fn('sound.vae'),
        '--metadata',
        'sidecar',
        '--seed',
        a.seed,
        '--ref',
        os.path.relpath(photo, dest) + ':' + a.ref_size,
        *(x for r in more for x in ('--ref', os.path.relpath(r, dest) + ':match')),
        *audio_cli,
        '--size',
        f'{w}x{h}',
        '--frames',
        frames,
        '--prompt',
        '@' + str(prompt),
        '--crf',
        '12',
        '--pix-fmt',
        'yuv444p',
        '--spectral',
        'on' if a.cache == 'spectral' else 'off',
        '--spark',
        'on' if a.cache == 'spark' else 'off',
        '--ref-cache',
        'dna' if a.cache == 'dna' else 'off',
        '--step-cache',
        'liteca' if a.cache == 'liteca' else 'off',
        '-o',
        raw,
        '--lora',
        fn(lora) + ':1.0:fold' if lora else 'none',
        '--sampler',
        sampler,
        '--cfg',
        '1',
        '--shift',
        shift,
    ]
    if not a.loose:
        cmd += ['--first-frame', photo]
    cmd += ['--knots', knots] if knots else ['--steps', n]
    if a.mode != 'direct':
        up = fn('up.3d') + (f':{s1}+{n-s1}:size={W}x{H}' if a.mode != 'x2' else ':x2')
        cmd += ['--latent-upscaler', up]
    if a.control:
        guide = a.control.resolve(strict=True)
        validate_clip(guide, w, h, frames)
        require(len(inspect_media(guide)['streams']) == 1, '请用无声控制片')
        used.append('video.control')
        inputs.append(guide)
        cmd += ['--controlnet', fn('video.control') + ':0.5:0.0:0.7', '--control', guide]
    for k in used:
        asset(k)
    (need_open if a.trial else rights.need)(proj_dir, used)
    _run_pre_gpu_lint('video', cmd, used, trial=bool(a.trial), proj_tier=proj_tier, audio_style=resolved_style)
    launch(cmd, dest, inputs, used, 3600, ticket=ticket, recipe=sheet or {'trial': a.prompt}, project=proj_dir.name)
    finish(dest, frames, mix, fn(model), a.seed, w, h, W, H, a.mode, n, s1)
    meta_opts = read(dest / 'candidate.json')['options']
    require(
        f'gpu-limit={a.duty}%' in meta_opts and f'vram-budget={a.vram}gb' in meta_opts,
        '运行预算与计划不符',
    )
    save(
        dest / 'purpose.json',
        dict(
            still=proof,
            trial=a.trial,
            approved=False,
            profile=a.profile,
            mode=a.mode,
            cache=a.cache,
            duty=a.duty,
            vram=a.vram,
            audio_style=resolved_style,
        ),
    )
    res_rec = read(dest / 'result.json')
    is_trial_clip = bool(a.trial or photo_res.get('trial') or photo_purpose.get('trial'))
    if state_db.get_project_meta(proj_dir) is None:
        state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by='system')
    for clip_file, clip_sha in ((dest / 'candidate.mp4', res_rec['raw_sha256']), (dest / 'master.mp4', res_rec['final_sha256'])):
        _register_job_lineage(
            proj_dir,
            dest,
            clip_file,
            clip_sha,
            kind='clip',
            is_trial=is_trial_clip,
            extra_parent_shas=[proof['sha256'], *map(sha, more)],
            recorded_by='system',
        )


def finish(dest, frames, mix, model, seed, w, h, W, H, mode, n, s1):
    raw = dest / 'candidate.mp4'
    out = dest / 'master.mp4'
    meta = read(dest / 'candidate.json')
    log = (dest / 'engine.log').read_text('utf8', errors='replace')
    require(
        meta.get('model') == model
        and meta.get('seed') == seed
        and meta.get('frames') == frames
        and meta['tela_version'] == '0.5.25',
        '检查引擎返回的模型、种子、长度和版本',
    )
    loads = dict(re.findall(r'^model (\w+)=(.*?) \[.*?\]\s*$', log, re.M))
    wanted = {
        'checkpoint': MODELS / 'diffusion_models' / model,
        'text_encoder': asset('text.shared8'),
        'plato_key': asset('text.plato'),
        'video_vae_decode': asset('video.vae'),
        'audio_vae': asset('sound.vae'),
    }
    if mode != 'direct':
        wanted['latent_upscaler'] = asset('up.3d')
    actual = read(dest / 'plan.json')
    choices = [k for k in actual['asset_pins'] if k.startswith('speed.')]
    require(len(choices) <= 1, '多支加速权重')
    if choices:
        wanted['lora'] = asset(choices[0])
    else:
        require('lora' not in loads, '非预期 LoRA')
    for k, p in wanted.items():
        require(k in loads and Path(loads[k]).resolve() == p.resolve(), f'实际加载文件不符 {k} {loads.get(k)}')
    require(
        log.count('audio_refs count=1 mode=forced') == (2 if mode in ('split', 'super') else 1),
        '检查双采的人声条件和窗口',
    )
    require(meta['cfg'] == 1 and meta['pix_fmt'] == 'yuv444p', '渲染配置不符')
    raw_info = validate_clip(raw, W, H, frames)
    require(raw_info['pix_fmt'] == 'yuv444p', '母片像素格式不符')
    opts = meta['options']
    args0 = actual['argv']
    for k in (
        'lora',
        'sampler',
        'shift',
        'spectral',
        'spark',
        'step-cache',
        'ref-cache',
        'knots',
        'gpu-limit',
        'vram-budget',
    ):
        if '--' + k in args0:
            require(k + '=' + args0[args0.index('--' + k) + 1] in opts, f'实跑选项不符 {k}')
    require(
        f'steps={n}' in opts or any(x.startswith('knots=') and len(x[6:].split(',')) == n + 1 for x in opts),
        '采样步数不符',
    )
    if mode in ('split', 'super'):
        require(any(x.endswith(f':{s1}+{n-s1}:size={W}x{H}') for x in opts), '双采比例不符')
        require(f'latent_upscaler src={w}x{h} dst={W}x{H}' in log, '没有在日志中识别到放大')
    vf = (
        'crop=1920:1080:0:4'
        if W == 1920
        else 'crop=2304:1296:0:24,scale=1920:1080:flags=lanczos'
        if W == 2304
        else 'crop=960:540:0:2'
    )
    args = ffmpeg(
        [
            '-i',
            raw,
            '-i',
            mix,
            '-map',
            '0:v:0',
            '-map',
            '1:a:0',
            '-map_metadata',
            '-1',
            '-vf',
            vf + ',setsar=1,format=yuv420p',
            '-c:v',
            'libx264',
            '-preset',
            'medium',
            '-threads',
            '5',
            '-crf',
            '12',
            '-c:a',
            'aac',
            '-b:a',
            '256k',
            '-ar',
            '48000',
            '-movflags',
            '+faststart',
            out,
        ]
    )
    vi = validate_clip(out, 1920 if W >= 1920 else 960, 1080 if W >= 1920 else 540, frames)
    au = stream(out, 'audio')
    require(
        int(au['sample_rate']) == 48000
        and abs(float(au['duration']) - frames / 24) < 0.024
        and abs(float(au['start_time']) - float(vi['start_time'])) < 0.002,
        '检查 AAC 轨和起点',
    )
    save(
        dest / 'result.json',
        dict(
            model=model,
            seed=seed,
            steps=n,
            mode=mode,
            split=[s1, n - s1] if mode in ('split', 'super') else None,
            raw=raw_info,
            final=vi,
            raw_sha256=sha(raw),
            final_sha256=sha(out),
            audio_s=au['duration'],
            audio_pts=au['start_time'],
            ffmpeg=args,
            forced_passes=log.count('audio_refs count=1 mode=forced'),
            engine_log_sha256=sha(dest / 'engine.log'),
        ),
    )
    print('完成', out)


def witness(path):
    plan = read(path / 'plan.json')
    result = read(path / 'result.json')
    cmd = plan['argv'].copy()
    require(cmd[1] == 'render' and cmd.count('--checkpoint') == cmd.count('-o') == 1, '渲染命令不完整')
    ck = cmd.index('--checkpoint') + 1
    require(cmd[ck] == result['model'] and Path(cmd[cmd.index('-o') + 1]).parent == path, '模型或目标被改写')
    for flag in ['--checkpoint', '-o']:
        cmd[cmd.index(flag) + 1] = '*'
    common = {k: v for k, v in plan['asset_pins'].items() if k not in ('video.h3', 'video.v3')}
    main = [v for k, v in plan['asset_pins'].items() if k in ('video.h3', 'video.v3')]
    require(len(main) == 1 and plan.get('measurement') == 'full sha256 before rendering', '需要实际验过每一份权重的指纹')
    require(
        sha(path / 'master.mp4') == result['final_sha256']
        and sha(path / 'candidate.mp4') == result['raw_sha256']
        and sha(path / 'engine.log') == result['engine_log_sha256'],
        '媒体或日志已改变',
    )
    data = read(path / 'candidate.json')
    return main[0], dict(
        argv=cmd,
        inputs=plan['source_sha256'],
        other_assets=common,
        retained_prompt=data['prompt'],
        seed=data['seed'],
        refs=data['refs'],
        mode=result['mode'],
        steps=result['steps'],
        calls=result['forced_passes'],
        split=result['split'],
        raw=result['raw'],
        final=result['final'],
    )


def compare(a):
    left, right = path_id(a.left), path_id(a.right)
    h1, replay1 = witness(left)
    h2, replay2 = witness(right)
    require(h1 != h2, '两份主权重内容相同')
    require(
        replay1 == replay2,
        '对照组差异超限 ' + ','.join(k for k in replay1 if replay1[k] != replay2.get(k)),
    )
    require(replay1['steps'] == 16 and replay1['split'] == [12, 4] and replay1['calls'] == 2, '不是 12+4 真歌双采')
    path = left / ('paired-' + a.right + '.json')
    obj = dict(left=a.left, right=a.right, checkpoints=[h1, h2], only_changed=['--checkpoint', '-o'], context=replay1)
    if path.exists():
        require(read(path) == obj, '此前的对照记录不同')
    else:
        save(path, obj)
    print('同条件对照通过', a.left, a.right)


def _without_film(argv: list[str]) -> list[str]:
    """“Every command takes --project”: for some it changes nothing."""
    for n, word in enumerate(argv):
        if word == '--project' or word.startswith('--project='):
            return argv[:n] + argv[n + (1 if '=' in word else 2):]
    return argv


def _with_film(op: str, argv: list[str]) -> list[str]:
    """The name of the film turned into its folder, once, by the same rule as everywhere."""
    given = next((argv[n + 1] if word == '--project' else word.split('=', 1)[1] for n, word in enumerate(argv)
                  if word.startswith('--project=') or word == '--project' and n + 1 < len(argv)), None)
    if given is None and (op == 'deliver' or '-h' in argv or '--help' in argv):
        return argv
    home = line.project_of(given)
    require((home / 'state.db').is_file(), f'没有 {home.name} 这部片子的账本，--project 写的是不是片子的文件夹名？')
    return [*_without_film(argv), '--project', str(home)]


def _dispatch_forwarded(op: str, rest_argv: list[str]) -> int:
    mod_name, prefix, _ = FORWARDED_TOOLS[op]
    if op in NO_FILM or op == 'beats' and rest_argv[:1] != ['files']:
        rest_argv = _without_film(rest_argv)
    if op in ('post', 'deliver'):  # the others ask reel.film_of; these two read the name as a folder of where the agent stands
        rest_argv = _with_film(op, rest_argv)
    call_argv = [*prefix, *rest_argv]
    try:
        mod = importlib.import_module(mod_name)
    except ModuleNotFoundError as exc:
        if exc.name == mod_name:
            raise RuntimeError(f'子命令 {op} 对应的模块 system\\tools\\{mod_name}.py 尚未安装') from exc
        raise
    fn = getattr(mod, 'main', None)
    require(callable(fn), f'{mod_name}.py 缺少可调用的 main(argv)')
    try:
        rc = fn(call_argv)
    except Exception as exc:
        if not type(exc).__module__.startswith('onnxruntime'):  # its errors share no base class but Exception
            raise
        broken = re.search(r'from (\S+?\.onnx)', str(exc))
        raise RuntimeError(f'看脸和抠人用的模型{"（" + Path(broken[1]).name + "）" if broken else ""}没跑起来，这次什么都没测成，不算通过。'
                           '先跑 LMV.cmd check --all --sha，看是不是文件坏了，再把结果告诉用户') from exc
    return int(rc) if isinstance(rc, int) else 0


DB = read(SYS / 'config/registry.json')


def parser() -> argparse.ArgumentParser:
    film_help = '片子的文件夹名；只有一部在做时可以不写'
    ap = argparse.ArgumentParser(prog='LMV.cmd', description='LMV | 九闸 NineGates：真人 MV', epilog=LINE_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='op', required=True, title='单项工具', metavar='命令')

    p = sub.add_parser('status', help='账本和全部作业的清单；想知道下一步做什么，用 next')
    p.add_argument('--project', default=None, help=film_help)
    p.add_argument('--all', action='store_true', help='连同全部作业一起列；不写就等于 LMV.cmd next')

    sub.add_parser('profiles', help='列出视频的档位和模式')

    p = sub.add_parser('handoff', help='给下一个 AI 留一条交接')
    p.add_argument('--text', required=True, help='做了什么，还没查的是什么')
    p.add_argument('--next-step', default=None, help='不写就填 next 说的那一步')
    p.add_argument('--project', default=None, help=film_help)
    p.add_argument('--host', default='没写', choices=['codex', 'claude', 'agy', 'operator', '没写'], help='可选：你是哪个客户端')
    p.add_argument('--after', type=int, default=None, help='可选：你读到的最后一条交接的序号')
    p.add_argument('--chosen', default=None, help='可选：已选方案名称')
    p.add_argument('--rationale', default=None, help='可选：选案理由或依据')
    p.add_argument('--unverified', nargs='*', default=None, help='可选：尚未验证事项列表')
    p.add_argument('--stop-kind', choices=['none', 'strike_3', 'tool_limit_verified', 'blocker'], default=None, help='可选：停步类型')
    p.add_argument('--retry-count', type=int, default=None, help='可选：当前重试计次 (0..3)')
    p.add_argument('--rules-version', default=None, help='可选：不写就填现在的')
    p.add_argument('--waiting-on', default=None, help='可选：不写就填在等他回的卡')

    # No help line for these two: `next` reads the user's words by itself, nobody writes them down for him.
    closed = '旧命令，在真片子里停用，只给测试用。用户的话由 LMV.cmd next 自己去读，不用登记'
    p = sub.add_parser('approve', description=closed)
    p.add_argument('--project', default=None, help=film_help)
    p.add_argument('--kind', choices=['approval', 'delegate', 'exception'], default='approval')
    p.add_argument('--gate', required=True, help='闸门或授权类型（如 方案/出图/出视频/1..9/定妆/视频/交付）')
    p.add_argument('--scope', required=True, help='授权范围（哪几镜、几张、哪一项）')
    p.add_argument('--quote', required=True, help='用户对话原话（严禁敷衍词）')
    p.add_argument('--by', default='operator', help='记录端（operator/claude/codex/agy）')
    p.add_argument('--shot', default=None)
    p.add_argument('--version', default=None)
    p.add_argument('--job', default=None, help='可选：从 var\\jobs\\<job> 自动绑定产物哈希 (视频默认绑 candidate.mp4)')
    p.add_argument('--file', default=None, help='可选：从磁盘文件自动计算绑定 SHA-256')
    p.add_argument('--sha256', default=None, help='输出文件 64 位 SHA-256 或 无文件')
    p.add_argument('--inputs', nargs='*', default=None, help='上游输入 SHA-256 或依赖批准编号')
    p.add_argument('--exception-item', default=None, help='破例放行项（仅 --kind exception 时必填）')
    p.add_argument('--stage-gate', type=int, choices=range(1, 10), default=None, help='同步写入流程闸门 1..9')
    p.add_argument('--record-clip-state', action='store_true', help='显式登记视频镜头 candidate.mp4 的入选七维状态')
    p.add_argument('--unwatched', action='store_true', help='标记尚未完成原速完整看片 (full_speed_watched=0)')
    p.add_argument('--sync-na-reason', default=None, help='非演唱镜头口型不适用原因（绑定本条用户批准）')
    p.add_argument('--hard-checks', default=None, help='可选：16.4 硬检查项 JSON 对象或路径')

    p = sub.add_parser('select', description=closed)
    p.add_argument('job')
    p.add_argument('--reviewer', required=True)
    p.add_argument('--note', required=True, help='用户选图原话与理由')
    p.add_argument('--eight-parts', default=None, help='八处放大 JSON 文件路径或 JSON 字符串')
    p.add_argument('--accessories-ok', action='store_true', help='显式确认固定配饰件数与人物自身左右无误')
    p.add_argument('--accessories', choices=['auto', '通过', '未检查', '失败'], default='auto')
    p.add_argument('--project', default=None, help=film_help)
    p.add_argument('--shot', default=None, help='镜头或造型编号（默认同 job 名）')
    p.add_argument('--version', default='v001', help='版本号（默认 v001）')
    p.add_argument('--no-copy', action='store_true', help='不复制定妆副本到项目目录')
    p.add_argument('--golden-out', default=None, help=argparse.SUPPRESS)

    p = sub.add_parser('compare', help='核对两个视频模型的对照记录')
    p.add_argument('left')
    p.add_argument('right')

    p = sub.add_parser('check', help='核对模型文件和程序文件有没有缺、有没有坏')
    p.add_argument('--sha', action='store_true')
    p.add_argument('--all', action='store_true')

    p = sub.add_parser('song', help='从歌里切一段声音；量歌、分段用 beats')
    p.add_argument('job')
    p.add_argument('--segment', default='hook')
    p.add_argument('--project', default=None, help=film_help)

    p = sub.add_parser('trial', help='技术试拍，要先 show trial；出来的东西进不了片子')
    what = p.add_subparsers(dest='what', required=True, metavar='still|video')

    p = what.add_parser('still', help='试一张图')
    p.add_argument('job', help='给它起个英文名')
    p.add_argument('--prompt', required=True, help='英文描述；或者一个 .txt；或者一个 .json，写 prompt 和要改的数：refs width height steps weight control init')
    p.add_argument('--seed', type=int, default=138021)
    p.add_argument('--vae', choices=['texture', 'stock'], default='texture')
    p.add_argument('--project', default=None, help=film_help)
    p.set_defaults(trial=True)

    p = what.add_parser('video', help='试一条视频')
    p.add_argument('job', help='给它起个英文名')
    p.add_argument('--photo', required=True, help='从哪张图开始：出过图的作业名')
    p.add_argument('--prompt', required=True, help='英文，写她做什么；或者一个 .txt，照手册 16 写全六段')
    p.add_argument('--song', default=None, help='对口型才要：song 切出来的声音作业名')
    p.add_argument('--audio-style', choices=list(AUDIO_STYLES), default='auto', help='口型写法，看手册 07')
    p.add_argument('--model', choices=['standard', 'v3'], default=DB['default'])
    p.add_argument('--seed', type=int, default=138021)
    p.add_argument('--profile', choices=sorted(PROFILES), default='base16')
    p.add_argument('--duty', type=int, choices=[65, 100], default=100)
    p.add_argument('--vram', type=int, choices=[8, 10], default=8)
    p.add_argument('--mode', choices=['split', 'super', 'direct', 'x2'], default='split')
    p.add_argument('--ref-size', choices=['match', 'max'], default='match')
    p.add_argument('--loose', action='store_true', help='不把同一张图再作首帧约束')
    p.add_argument('--control', type=Path)
    p.add_argument('--cache', choices=['off', 'liteca', 'dna', 'spark', 'spectral'], default='off')
    p.add_argument('--project', default=None, help=film_help)
    p.set_defaults(trial=True)

    for fwd_name in FORWARDED_TOOLS:
        fp = sub.add_parser(fwd_name, help=FORWARDED_TOOLS[fwd_name][2])
        fp.add_argument('rest', nargs=argparse.REMAINDER)
    return ap


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] in FORWARDED_TOOLS:
        return _dispatch_forwarded(raw_argv[0], raw_argv[1:])
    if raw_argv and raw_argv[0] in (*line.COMMANDS, *line.GONE):
        return line.main(raw_argv)
    if raw_argv and raw_argv[0] == 'status' and '--all' not in raw_argv:
        return line.main(['next', *raw_argv[1:]])
    if raw_argv and raw_argv[0] in ('check', 'profiles', 'compare'):
        raw_argv = _without_film(raw_argv)
    a = parser().parse_args(raw_argv)
    require(0 <= getattr(a, 'seed', 0) < 2**32, '种子必须在 uint32 范围')
    if hasattr(a, 'project') and a.op != 'status':
        a.project = str(line.project_of(a.project or None))  # chosen once, by the same rule as the line; nothing below may guess
    if a.op == 'check':
        stop_if_not_installed()
        check_db()
        if a.all and a.sha:
            inspector()
        required = {
            'ffmpeg',
            'ffprobe',
            'sd',
            'tela',
            'image.qwen21',
            'image.texture',
            'text.shared8',
            'up.3d',
            'text.plato',
            'anchor.head-flat',
            'video.vae',
            'sound.vae',
            DB['video'][DB['default']],
        }
        # 角色 LoRA 和正面全身母图：登记了才查
        required |= {k for k in ('image.id3250', 'anchor.body-front') if not unregistered(k)}
        roles = set(DB['assets']) if a.all else required
        skipped = 0
        for k in sorted(roles):
            if unregistered(k) or (k in OPTIONAL_ASSETS and not on_disk(k)):
                skipped += 1
                print(k, '没登记或没装（可选），跳过', flush=True)
                continue
            p_asset = asset(k, a.sha)
            print(k, p_asset.name, flush=True)
        for song_file in (p / 'song.json' for p in line.fm.films()):
            for v in read(song_file)['inputs'].values() if song_file.is_file() else ():
                checked(v, True)
        print('active', DB['default'], 'verified', len(roles) - skipped, 'sha256' if a.sha else 'sizes', res())
    elif a.op == 'select':
        select(a)
    elif a.op == 'approve':
        cmd_approve(a)
    elif a.op == 'profiles':
        table()
    elif a.op == 'status':
        status(a.project)
    elif a.op == 'handoff':
        relay(a)
    elif a.op == 'compare':
        compare(a)
    elif a.op == 'song':
        song(a)
    elif a.op == 'trial':
        with flow.claimed(resolve_project_dir(a.project), a.job):
            (portrait if a.what == 'still' else film)(a)
        made = JOBS / a.job / ('portrait.png' if a.what == 'still' else 'master.mp4')
        print(f'试拍出好了：{made}。把它发给用户，写清试的是什么、看到了什么。它进不了片子，不用做卡')
    return 0


ERRORS = (NotInstalled, OSError, RuntimeError, ValueError, KeyError, sqlite3.Error, sp.CalledProcessError)


def plain(err: Exception) -> str:
    """One sentence somebody can act on."""
    if isinstance(err, NotInstalled):
        return '\n'.join(('这个工作区还没装齐，先补上再开工：', *('  ' + one for one in err.lines), '安装说明在 INSTALL.md'))
    if isinstance(err, sqlite3.Error):
        return (f'这部片子的账本现在打不开（{err}）。先关掉别的正在跑的 LMV 命令，再试一次。'
                '还不行就告诉用户，不要删也不要改 state.db 和它旁边的 state.db-journal：断电以后账本要靠它们恢复')
    if isinstance(err, KeyError):
        at = traceback.extract_tb(err.__traceback__)[-1:]
        return (f'少了一项：{err.args[0] if err.args else "没写是哪一项"}' + (f'（{Path(at[0].filename).name} 第 {at[0].lineno} 行要用它）' if at else '')
                + '。多半是刚写的单子或者清单里漏了这一格，对着 templates 里的样子补上；都不缺，就是程序的错，告诉用户')
    if isinstance(err, sp.CalledProcessError):
        return f'{Path(str(err.cmd[0])).name} 没跑成，它自己报的错在上面'
    if isinstance(err, FileNotFoundError) and err.filename:
        return f'要用的一个文件不在了：{err.filename}'
    if isinstance(err, PermissionError) and err.errno:  # one without a number is ours and says itself what is not allowed
        return f'有个文件现在打不开{"：" + str(err.filename) if err.filename else ""}。多半是别的程序占着它，等几秒再跑同一条命令'
    return str(err)


class _Typable:
    """PowerShell does not find `LMV.cmd` in the folder it stands in: every command is printed the way both shells take it."""

    def __init__(self, stream: Any):
        self._stream = stream

    def write(self, text: str) -> int:
        with self._reader_gone():
            self._stream.write(re.sub(r'(?<![\\/\w.])LMV\.cmd', r'.\\LMV.cmd', text))
        return len(text)

    def flush(self) -> None:
        with self._reader_gone():
            self._stream.flush()

    @contextmanager
    def _reader_gone(self) -> Any:
        """`… | Select-Object -First 8` closes the pipe after eight lines. The command itself is all right and goes on; nobody reads the rest."""
        try:
            yield
        except OSError as exc:
            if exc.errno not in (errno.EPIPE, errno.EINVAL):
                raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def fault(err: Exception) -> Path:
    """Where the traceback of a fault of ours was put."""
    log = ROOT / 'var/cache' / f'工具出错_{time.strftime("%m%d_%H%M%S")}.txt'
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(words.scrub(''.join(traceback.format_exception(err))), 'utf-8')
    return log


def terminal() -> int:
    """`main` for the command line: whatever goes wrong comes out as one sentence.

    Somebody who meets a traceback starts mending the tools or the ledger, so a fault of ours goes to a file instead."""
    sys.stdout, sys.stderr = _Typable(sys.stdout), _Typable(sys.stderr)
    try:
        return main()
    except ERRORS as err:
        print(f'LMV stopped | {words.scrub(plain(err))}', file=sys.stderr)
    except Exception as err:
        print(f'LMV stopped | 工具自己出错了（{type(err).__name__}：{words.scrub(str(err))}）。经过记在 {fault(err)}，告诉用户，不要改工具', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(terminal())
