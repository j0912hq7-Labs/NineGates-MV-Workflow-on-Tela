"""The commands of the production line. flow.py decides what is allowed, cards.py asks the user, lmv.py runs the engines, this file joins them."""
from __future__ import annotations

import argparse
from argparse import Namespace
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess as sp
import sys

import cards
import film as fm
from film import Film, Stop, stop_unless
import flow
import rights

COMMANDS = ('next', 'book', 'show', 'decide', 'halt', 'still', 'video', 'audit', 'evals')
GONE = ('answer', 'allow', 'stop', 'delegate', 'revoke', 'order', 'demo')
KINDS = ('who', 'song', 'idea', 'animatic', 'sheets', 'refs', 'gpu', 'still', 'clip', 'fix', 'sample', 'cut', 'fx', 'master', 'trial', 'drop', 'hand', 'carry', 'rules', 'tools', 'list')
HOUSE_KINDS = ('rules', 'tools', 'list')  # cards of the machine's own ledger: they are about every film
EVALS = fm.SYS / 'skills' / 'live-action-mv' / 'evals'
SUITES = {
    '主测试': ['run_evals.py', '--deterministic-only', '--sandbox'], '单子': ['test_sheet.py'], '读话': ['test_book.py'], '红队': ['redteam.py'], '随机走步': ['walk.py'],
    '长走步': ['walk_long.py'], '片段': ['test_piece.py'], '走通': ['walk35.py'],
}
ALONE = ('红队', '随机走步', '长走步', '走通')  # these start several programs of their own, or keep the machine busy for minutes


def _shots(texts: list[str]) -> list[str]:
    return [s.strip().upper() for s in re.split(r'[,，、\s]+', ' '.join(texts)) if s.strip()]


def project_of(name: str | None, op: str = '', kind: str = '') -> Path:
    """The ledger meant: a film's, or the machine's own. With several films under way the caller must say which: a guess would put work on the wrong one.
    `next` and `book` need no film: his words find their own ledger, and without a name they show what belongs to no film."""
    import house
    import lmv
    if op == 'show' and kind in HOUSE_KINDS or name in ('全机', 'house'):
        return house.open_house()
    if name is not None:
        return lmv.resolve_project_dir(name)
    going = flow.at_work() or [p for p in fm.films() if fm.Film(p).last('master')]
    if len(going) == 1:
        return going[0]
    if op in ('next', 'book'):
        return house.open_house()
    stop_unless(going, '没有用这一版流程在做的片子。新片子或者以前的片子，写明 --project 名字')
    raise Stop(f'有几部片子在做：{"、".join(p.name for p in going)}。写明 --project 名字')


def _seed(job: str) -> int:
    return int(hashlib.sha256(job.encode()).hexdigest()[:8], 16) % 2**31


# ---------------------------------------------------------------- shooting

def _box(text: str, project: Path, card: int, shot: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """(what the engine works on, what was marked). The engine draws a full canvas, so it gets a box in the shape of the picture with the mark in its middle; only the mark is pasted back."""
    film = Film(project)
    c = next((c for c in film.cards if c.id == card and c.kind == 'still' and c.shots == (shot,)), None)
    last = c and film.on(c, shot)
    stop_unless(last and last.verdict == 'fix', f'K{card} 上他没有说要修哪一处')
    made = fm.read_json(fm.JOBS / c.item(last.pick)['job'] / 'result.json', '那张图的出图记录')
    numbers = [int(n) for n in re.findall(r'\d+', text)]
    stop_unless(len(numbers) == 4, '--crop 写成 x,y,宽,高（原图像素）')
    x, y, w, h = numbers
    wide, high = made['width'], made['height']
    stop_unless(w >= 32 and h >= 32 and x + w <= wide and y + h <= high, f'框要在图里面，每边至少 32 像素，图是 {wide}x{high}')
    steps = math.gcd(wide, high)  # whole steps of the picture's own shape: a box rounded to pixels would be bent by a hair
    one_w, one_h = wide // steps, high // steps
    n = min(steps, math.ceil(max(w / one_w, h / one_h, 64 / min(one_w, one_h))))
    cw, ch = n * one_w, n * one_h
    around = lambda start, size, whole, room: min(max(0, start + size // 2 - whole // 2), room - whole)
    return (around(x, w, cw, wide), around(y, h, ch, high), cw, ch), (x, y, w, h)


def _song_job(project: Path, shot: str, recipe: dict) -> str:
    """One sound cut per recording, start and length; a changed song makes a new one."""
    import lmv
    plain = f'{flow._stem(project)}_{shot}_a{recipe["start"]}_{recipe["frames"]}_{Film(project).song_sha[:8]}'
    for name in (plain, *(f'{plain}_{n}' for n in range(2, 100))):
        folder = fm.JOBS / name
        if not folder.exists():
            lmv.song(Namespace(job=name, segment=shot, start=recipe['start'], frames=recipe['frames'], project=str(project)))
            return name
        done = fm.recall(folder / 'song.json')
        if done and all((folder / f'{k}.wav').is_file() and fm.sha(folder / f'{k}.wav') == done.get(k) for k in ('drive', 'mix')):
            return name  # one that broke off half way is left alone, the next name takes its place
    raise Stop(f'{shot} 的声音切了很多次都没切完，看 var\\jobs\\{plain}')


def shoot(project: Path, a: argparse.Namespace, what: str) -> str:
    import lmv
    shot, told = a.shot.strip().upper(), []
    if not re.fullmatch(r'S\d{2,3}[A-Z]?', shot):
        raise Stop(f'写镜号，比如 LMV.cmd {what} S02。技术试拍用 LMV.cmd trial {what} …')
    repair = crop = None
    if getattr(a, 'fix', None):
        card = int(re.sub(r'\D.*', '', a.fix.upper().lstrip('K')) or 0)
        stop_unless(a.part in flow.PART_EN and a.crop, f'写明修哪里和框：--part {"|".join(flow.PART_EN)} --crop x,y,宽,高')
        crop, mark = _box(a.crop, project, card, shot)
        repair = flow.Repair(card, a.part, crop, a.strength, mark)
    kind, made = fm.PICKED[what], []
    ticket = flow.authorize(project, what, shot, repair=repair)
    for n in range(min(a.count or ticket.left, ticket.left)):
        if n:
            try:
                ticket = flow.authorize(project, what, shot, repair=repair)
            except Stop as exc:  # he spoke meanwhile, or another window used up what was left
                told.append(f'没有接着出：{exc}')
                break
        film = Film(project)
        with flow.reserve(project, shot, what) as job:
            common = dict(job=job, seed=_seed(job), recipe=ticket.recipe, ticket=ticket, project=str(project), trial=False)
            with flow.booked(project, job):
                if what == 'still':
                    lmv.portrait(Namespace(vae='texture', **common))
                else:
                    recipe = ticket.recipe
                    lmv.film(Namespace(photo=film.pick('still', shot)['job'], song=_song_job(project, shot, recipe), prompt=None, audio_style='auto', profile=recipe['profile'],
                                       mode=recipe['mode'], cache='off', control=None, model=lmv.DB['default'], duty=100, vram=8, ref_size='match', loose=False, **common))
            made.append(job)
            cards.machine_check(project, job, what, film.bundle(shot))
    told.append(f'{shot} 出了 {len(made)} 个：{"、".join(made)}')
    if crop and made:
        told.append(f'引擎要看着周围才接得上，画的是从左 {crop[0]}、上 {crop[1]} 起，宽 {crop[2]} 高 {crop[3]} 的一块；贴回去的只有你框的那一处，框外没动')
    told.append(f'下一步：每个都放大看完，照 stages\\{"5-stills" if what == "still" else "6-clips"}.md 写笔记，再 LMV.cmd show {kind} {shot} --notes 笔记.json')
    return '\n'.join(told)


# ---------------------------------------------------------------- tests

def evals() -> int:
    """Run every suite and write down which files they ran on. `show tools` asks the user about exactly those."""
    with flow.alone('evals.lock', '另一个窗口正在跑全套测试。结果记在 var/evals/last.json，两边通用，等它跑完就行；这时候不要改工具'):
        return _evals()


def _evals() -> int:
    files, results = flow.tool_files(), {}

    def start(name: str) -> sp.Popen:
        argv = SUITES[name]
        return sp.Popen([sys.executable, '-I', '-B', '-X', 'utf8', str(EVALS / argv[0]), *argv[1:]], stdout=sp.PIPE, stderr=sp.STDOUT, text=True, encoding='utf-8')

    for group in ([n for n in SUITES if n not in ALONE], *([n] for n in ALONE)):
        runs = [(n, start(n)) for n in group]
        for name, run in runs:
            said = run.communicate()[0]
            results[name] = '过' if run.returncode == 0 else '没过'
            print(f'{name}：{results[name]}', flush=True)
            if run.returncode:
                print(said[-3000:])
            if files != flow.tool_files():
                for _, other in runs:
                    other.kill()
                raise Stop('测试的时候工具又变了，这一轮不算，重跑')
    report = fm.ROOT / 'var' / 'evals' / 'last.json'
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps({'utc': fm.now(), 'tests': results, 'files': files}, ensure_ascii=False, indent=1) + '\n', 'utf-8', newline='\n')
    fine = set(results.values()) == {'过'}
    if fine:
        print('全过。工具有改动的话，下一步 LMV.cmd show tools')
    return 0 if fine else 2


# ---------------------------------------------------------------- command line

def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog='LMV.cmd', description='LMV 9.0 生产线。他回卡上的编号，程序自己记；别的话由读话的 AI 用 book 报是哪一句，程序核出处')
    sub = ap.add_subparsers(dest='op', required=True)

    def add(name: str, text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=text)
        p.add_argument('--project', default=None, help='项目夹的名字，默认是正在做的那部')
        return p

    add('next', '读他刚说的话，说做到哪步、等什么、下一条命令')
    p = add('book', '读话的 AI 报：他那条话的第几句是什么意思。程序核这句是不是他打的、回的是不是这张卡')
    p.add_argument('--msg', required=True, help='next 列出来的那条话的号，比如 m3fa9c1e')
    p.add_argument('specs', nargs='+', help='句号=种类，比如 1=同意 2=意见；不用记的写 不记')
    p = add('show', '做一张给他看的卡')
    p.add_argument('kind', choices=KINDS)
    p.add_argument('target', nargs='*', help='镜号；gpu 和 trial 先写 still 或 video；rules 写 read、hand 或 untested')
    p.add_argument('--file', type=Path)
    p.add_argument('--shots', default='', help='镜号；代办卡上是预算里的镜数')
    p.add_argument('--each', type=int)
    p.add_argument('--notes', type=Path)
    p.add_argument('--jobs', nargs='+', default=[], help='把以前的结果也放上来')
    p.add_argument('--why', default='')
    p.add_argument('--steps', default='', help='代办卡：交给 AI 的几步，逗号分开')
    p.add_argument('--stills-each', type=int, default=0, help='代办卡：每镜最多几张定妆')
    p.add_argument('--clips-each', type=int, default=0, help='代办卡：每镜最多几条视频')
    p.add_argument('--hours', type=float, default=0, help='代办卡：显卡大约用几小时')
    p.add_argument('--take', default='', help='修一处的卡：哪一张，比如 B')
    p.add_argument('--part', default='', help='修一处的卡：哪一处')
    p.add_argument('--done', action='store_true', help='清单：上面的都做完了，记一声')
    p.add_argument('--open', action='store_true', help='工具卡：他说了全放开。显卡、照平常话读、代办、不先测，一张卡一起问他')
    p.add_argument('--again', action='store_true', help='一个字没改，他上次说了不行，后来自己又说还要这一版')
    p = add('decide', '代办：他在代办卡上交给你的那一步，由你定，记成“AI 定的”')
    p.add_argument('--card', required=True, help='哪张卡，比如 K12')
    p.add_argument('--shot', default='')
    p.add_argument('--take', required=True, help='yes、no，或者选哪一个（A、B…），都不要写 none')
    p.add_argument('--why', required=True, help='你看到了什么，为什么这样定')
    p = add('halt', '你自己叫停正在跑的显卡活（不是他说的停，额度不动）')
    p.add_argument('--why', required=True)
    p = add('still', '照点过头的单子出定妆')
    p.add_argument('shot')
    p.add_argument('--count', type=int)
    p.add_argument('--fix', help='用户说要修一处的那张卡，比如 K12')
    p.add_argument('--part')
    p.add_argument('--crop')
    p.add_argument('--strength', type=float, default=0.45)
    p = add('video', '照点过头的单子出视频')
    p.add_argument('shot')
    p.add_argument('--count', type=int)
    add('audit', '把账上的原话和选过的文件重新核一遍')
    add('evals', '跑全套测试')
    return ap


def main(argv: list[str]) -> int:
    import lmv
    if argv[:1] and argv[0] in GONE:
        raise Stop(f'9.0 没有 {argv[0]} 了：他在对话里说完，跑 LMV.cmd next。他回的是卡上的编号，程序自己记；别的话 next 会列出来，照它给的句号用 LMV.cmd book 报')
    a = parser().parse_args(argv)
    if a.op == 'evals':
        return evals()
    if a.op == 'halt':
        import house
        print(house.halt(a.why))
        return 0
    project = project_of(a.project, a.op, getattr(a, 'kind', ''))
    home = fm.same(project, fm.HOUSE)

    def tell(text: str) -> None:
        print(flow.aimed(project, text))

    try:
        if a.op in ('still', 'video'):
            tell(shoot(project, a, a.op))
        elif a.op == 'next':
            tell('\n'.join(flow.next_step(project)))
            lmv.check_machine()
        elif a.op == 'book':
            import book
            flow.hear(project)
            tell('\n'.join(book.book(a.msg.strip(), a.specs)))
        elif a.op == 'decide':
            import hand
            tell(hand.decide(project, a.card, a.shot, a.take, a.why))
        elif a.op == 'show':
            flow.hear(project)
            if not home:
                flow.sweep(project)
            tell(_show(project, a))
        elif a.op == 'audit':
            tell('\n'.join(flow.audit(project)))
    except Stop as exc:
        raise Stop(flow.aimed(project, str(exc))) from exc
    return 0


def _show(project: Path, a: argparse.Namespace) -> str:
    import hand
    import house
    import lmv
    if a.kind == 'rules':
        stop_unless(len(a.target) == 1, f'写成 LMV.cmd show rules {"|".join(house.RULES)}')
        return house.show_rules(a.target[0])
    if a.kind == 'tools':
        return house.show_tools(a.open)
    if a.kind == 'list':
        stop_unless(a.file, '写成 LMV.cmd show list --file 清单.md')
        return house.done(a.file) if a.done else house.show_list(a.file)
    if a.kind == 'who':
        return cards.show_who(project)
    if a.kind == 'hand':
        stop_unless(a.steps and re.fullmatch(r'\d*', a.shots), '写成 LMV.cmd show hand --steps 交给你的几步 [--shots 几镜 --stills-each 每镜几张 --clips-each 每镜几条 --hours 大约几小时]')
        return hand.show(project, a.steps, int(a.shots or 0), a.stills_each, a.clips_each, a.hours)
    if a.kind == 'carry':
        return hand.show_carry(project)
    if a.kind == 'fix':
        shots = _shots([a.shots, *a.target])
        stop_unless(len(shots) == 1 and a.take and a.part, f'写成 LMV.cmd show fix S02 --take B --part {"|".join(flow.PART_EN)}')
        return cards.show_fix(project, shots[0], a.take.strip().upper(), a.part.strip())
    stop_unless(not a.file or a.kind in ('song', 'idea', 'animatic', 'sample', 'cut', 'fx', 'master'),
                f'show {a.kind} 不读 --file，卡上放的是程序记下的那一份。选过的视频不要自己剪：坏帧写进“问题”，剪片子的时候在 edit.json 里用 map 跳过去')
    shots = _shots([a.shots, *a.target])
    if a.kind in ('gpu', 'trial'):
        stop_unless(a.target[:1] in (['still'], ['video']), f'写成 LMV.cmd show {a.kind} still|video …')
        if a.kind == 'trial':
            cards.asked_who(Film(project))  # a trial of a film for others takes no model either that may not be shown
            lmv.need_open(project, lmv.roles_of(a.target[0]))
            return cards.show_trial(project, a.target[0], a.why, a.each)
        shots = _shots([a.shots, *a.target[1:]])
        stop_unless(shots, '写镜号')
        rights.need(project)
        return cards.show_gpu(project, a.target[0], shots, a.each)
    if a.kind in ('still', 'clip'):
        stop_unless(len(shots) == 1, f'写成 LMV.cmd show {a.kind} S02 --notes 笔记.json')
        return cards.show_results(project, 'still' if a.kind == 'still' else 'video', shots[0], a.notes, a.jobs)
    if a.kind == 'sheets':
        return cards.show_sheets(project, shots or None, a.again)
    if a.kind == 'refs':
        return cards.show_refs(project, a.again)
    if a.kind == 'drop':
        return cards.show_drop(project, shots)
    stop_unless(a.file, f'写成 LMV.cmd show {a.kind} --file 文件')
    return cards.show_file(project, a.kind, a.file, a.again)
