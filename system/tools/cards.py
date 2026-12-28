"""Cards: what the user is shown before he decides, and what is filed once he has chosen.

A card shows everything its yes will bind, carries every result he has not seen, and is only made when a yes can really be booked.
"""
from __future__ import annotations

from argparse import Namespace
from dataclasses import replace
import difflib
import json
from pathlib import Path
import re
import secrets
import subprocess as sp
import sys
from typing import Any, Callable

import film as fm
from film import GATES, NAMES, PICKED, Card, Film, Stop, digest, note, now, put, recipe_sha, rows, sha, stop_unless
import flow
import rights
import state_db
import words

POSE = {'正脸': 'frontal', '左三分': 'turn', '右三分': 'turn', '左侧脸': 'profile', '右侧脸': 'profile', '背面': 'back', '不入画': 'back'}
CHECKS = {
    'face_size': '脸太小，认不出是不是她', 'tone': '颜色或亮度中途变了', 'multi_person': '画面里多出一个人', 'audio_xcorr': '嘴和歌对不上',
    'mouth_motion': '嘴没怎么动', 'flash': '闪得太快', 'identity': '机器觉得不像她', 'still_identity': '机器觉得不像她',
}
CANDIDATE = ('still', 'clip')


# ---------------------------------------------------------------- one way to make a card

def _make(film: Film, kind: str, shots: list[str], payload: dict, question: str, draw: Callable[[str, Path, str], Path]) -> str:
    """Print a card. The same content twice gives the same card; a new one takes the place of what it replaces.

    A step he left to the AI is shown, not asked: such a card waits for nothing, and gives way only to a newer one of the same step.
    """
    project, handed = film.project, all(film.handed(kind, s) for s in shots or [''])
    payload = dict(payload, options=flow.options(kind, payload))  # what he may answer with a number is part of the card, and so of what his answer is bound to
    if handed:
        question = f'{shots[0]} 的{NAMES[kind][1:]}出了 {len(payload["items"])} 个，我来选。' if kind in CANDIDATE else f'{NAMES[kind]}我来定。'
        payload = dict(payload, handed=True)
    key = digest(kind, shots, payload['key'], *(['handed'] if handed else []))
    waiting, head = film.waiting(), ''
    if same := next((c for c in [*waiting, *flow._handed(film)] if c.payload['same'] == key), None):
        if not (broken := flow.altered(same)):
            return _sheet_of(film, same, '这一步的卡做过了，内容没变' if handed else '这张卡还等着他回，内容没变，原样再发一次')
        head = f'{same.code} 的文件坏了或者被改过（{"、".join(broken[:3])}），换成这张。'
    folder = project / 'cards'
    folder.mkdir(exist_ok=True)
    n = 1 + max([c.id for c in film.cards], default=0)
    token = f'K{n}-{secrets.token_hex(3)}'
    board = draw(token, folder, question)
    payload = dict(payload, same=key, board_sha=sha(board))
    if handed:
        old = [c for c in film.cards if c.kind == kind and c.id not in film.void and set(c.slots) <= set(shots or ['']) and not any(film.on(c, s) for s in c.slots)]
    elif kind in CANDIDATE:
        old = [c for c in waiting if c.kind == kind and c.shots == tuple(shots)]
    else:
        old = [c for c in waiting if (c.kind not in CANDIDATE or kind == 'sheets' and set(c.shots) & set(shots)) and (kind == 'hand' or not film.asked_again(c))]
    with state_db.transaction(project):
        stop_unless(max([r['id'] for r in rows(project, 'SELECT id FROM cards')], default=0) == n - 1, '另一个窗口刚做了一张卡，再跑一次这条命令')
        for c in old:
            note(project, 'void-card', str(c.id))
        put(project, 'cards', id=n, token=token, kind=kind, shots_json=fm.dumps(shots), payload_json=fm.dumps(payload), question=question, board=str(board), made_utc=now())
    film = Film(project)
    said = f'（{"、".join(c.code for c in old)} 作废，由这张代替）' if old else ''
    return _sheet_of(film, film.cards[-1], f'{head}卡做好了：K{n}{said}')


def _sheet_of(film: Film, card: Card, head: str) -> str:
    after = '这一步他交给你定了：发给他看，不用等他回，发完接着跑 LMV.cmd next' if card.payload.get('handed') else flow.AFTER_REPLY
    return '\n'.join([
        head, '把两条线中间的几行放在你这条消息的最后，一字不改发给他，连同下面的文件；毛病一条不瞒，写在前面；这几行后面什么都不要再写：', '---', flow.card_text(film, card), '---',
        *([f'视频一起发：{"、".join(i["path"] for i in card.items)}'] if card.kind == 'clip' else []),
        f'文件：{card.board}', after])


def _page(kind: str, lines: list[str]) -> Callable[[str, Path, str], Path]:
    def draw(token: str, folder: Path, _: str) -> Path:
        out = folder / f'{token}_{kind}.md'
        out.write_text('\n'.join([f'# {token} ｜ {NAMES[kind]}', '', *lines, '']), 'utf-8', newline='\n')
        return out
    return draw


def _not_again(film: Film, kind: str, shot: str, key: str, again: bool = False) -> None:
    """Never ask twice about the same content. What he refused may be asked about once more, unchanged, when he himself came back to it (`again`)."""
    last = film.last(kind, shot)
    name = f'{shot} {NAMES[kind]}'.strip()
    if last and last.card.bind(shot)['key'] == key and not (shot and film.dropped(shot)) and (kind != 'song' or [last.card.bind().get(k) for k in ('tier', 'rights')] == [film.tier, film.song_rights]):
        stop_unless(film.why(kind, shot) is not None or not last.yes, f'{name}他点过头了，内容没变，不用再问')
        if again and not last.yes:
            import book
            stop_unless(book.spoke_since(film.project, last.at), f'{name}他说了不行，那以后还没有再开口。他自己说还要这一版，才能再问')
            return
        stop_unless(last.yes, f'{name}{"你自己定过不行" if last.id < 0 else "他说了不行"}{f"：“{last.note}”" if last.note else ""}，内容还和那次一样。照他说的改了再给他看。他自己又说还要这一版的，加 --again')


# ---------------------------------------------------------------- files: ① ② ③, sample, cut, effects, master

ASK = {
    'song': '段落这样分，对吗？', 'idea': '就照这个创意往下做，可以吗？', 'animatic': '镜头的顺序和长短，可以吗？', 'sample': '30 秒样片，照这样接着做，可以吗？',
    'cut': '整支粗剪，可以吗？', 'fx': '字、图形和特效，可以吗？', 'master': '用正常速度从头看到尾，这一版可以交付吗？',
}


WHO = ('这部片子只给你自己看，还是会给别人看（发到网上、给朋友、给客户，不收钱也算）？只给自己看的，做出来以后不能改成给别人看的，要公开得另开一部从头做；'
       '会给别人看的，每个模型、每张参考图、这首歌的词曲和录音都要有写明能公开用的许可，差一样就出不了图。')


def show_who(project: Path) -> str:
    """The first question of a film, before any work on it: who will see it, with what each answer brings, and what this computer still lacks for the second.
    He hears it now and not at the delivery."""
    film = Film(project)
    made, lacks = rights.stuck(project), rights.gaps(project, tier='release')
    never = [g.him for g in lacks if g.never]
    question = WHO + (f'现在要给别人看，这台电脑上还差 {len(lacks)} 样{"，其中" + "、".join(never[:2]) + "，补不了" if never else ""}；全的写在下面的文件里。' if lacks else '')
    lines = [question, '', '只给你自己看：登记过的模型和素材都能用。', f'会给别人看，现在还差 {len(lacks)} 样，补齐以前出不了图：' if lacks else '会给别人看：现在要的许可都齐了。', *[f'- {g.him}' for g in lacks],
             *(['', f'这部片子已经照“只给你自己看”做了 {len(made)} 样东西（{"、".join(made[:3])}），现在改不成给别人看的了。'] if made else [])]
    return _make(film, 'who', [], {'key': ['who', len(made), question]}, question, _page('who', lines))


def asked_who(film: Film) -> None:
    """No first card, and no hand card, before he has said who will see the film: the answer decides which models and pictures may be used at all."""
    last = film.last('who')
    stop_unless(last is not None and last.yes, '先问他这部片子给谁看，连后果一起说：LMV.cmd show who。他回了编号，再做别的卡')


def show_fix(project: Path, shot: str, label: str, part: str) -> str:
    """For a conversation that takes numbers only: he wants one spot of a candidate painted again. Where the AI may read, he just says so."""
    film = Film(project)
    stop_unless(part in flow.PART_EN, f'部位写：{"|".join(flow.PART_EN)}')
    card = next((c for c in reversed(film.cards) if c.kind == 'still' and c.shots == (shot,) and c.id not in film.void), None)
    stop_unless(card and any(i['label'] == label for i in card.items), f'{shot} 没有带着 {label} 的定妆卡。先 LMV.cmd show still {shot} --notes 笔记.json')
    stop_unless(not flow.altered(card, label), f'{card.code} 的文件变过了，先重新做定妆卡')
    question = f'{shot} 的定妆用 {label} 这张，只把{part}重画一次（最多 {flow.REPAIR_EACH} 张，别处不动），可以吗？'
    payload = {'key': ['fix', card.id, label, part], 'what': 'still', 'card': card.id, 'label': label, 'part': part}
    return _make(film, 'fix', [shot], payload, question, _page('fix', [question, '', f'原图在 {card.code} 上：{card.board}', '修一处最多重画 3 次；同一张修过两处还不行，就改单子重出。']))


def show_file(project: Path, kind: str, file: Path, again: bool = False) -> str:
    film = Film(project)
    if kind == 'song':
        asked_who(film)
    file = next((p.resolve() for p in (file if file.is_absolute() else fm.ROOT / file, project / file) if p.is_file()), None)
    stop_unless(file is not None, '找不到这个文件')
    stop_unless(file.is_relative_to(project.resolve()), '文件要在项目目录里')
    up = fm.RESTS.get(kind) or {'fx': 'cut', 'master': 'fx'}.get(kind)
    if up and (block := film.why(up)):
        raise Stop(f'{block.text}。{NAMES[up]}先过，再做{NAMES[kind]}')
    lines, payload = [f'文件：{file}'], {'file': str(file)}
    files = {str(file): fm.content(file)}
    payload['shas'] = [sha(file)]
    more: dict[str, str] = {}
    if kind == 'song':
        facts, more = _song_facts(film)
        lines += facts
        payload['tier'] = film.tier
        files |= {str(p): s for p, s in film.recordings.values()}
    rests = film.key(up) if up in ('song', 'idea', 'animatic') else ''
    if kind in ('sample', 'cut', 'fx', 'master'):
        facts, payload['clips'], payload['codes'] = _film_facts(film, kind, file)
        lines += facts
        rests = film._standing(up)[0].bind()['key'] if up else ''
    said = {str(Path(p).resolve().relative_to(project.resolve())) if Path(p).resolve().is_relative_to(project.resolve()) else p: s for p, s in files.items()}  # the folder may get another name
    payload['bind'] = {'': {'key': digest(said, more) if more else digest(said), 'files': files, 'rests': rests, **more}}
    payload['shas'].append(payload['bind']['']['key'])
    payload['key'] = digest(payload['bind']['']['key'], rests)
    _not_again(film, kind, '', payload['bind']['']['key'], again)
    if file.suffix.lower() in ('.md', '.txt', '.json'):
        try:
            payload['text'] = words.scrub(file.read_text('utf-8-sig'))
        except ValueError:
            raise Stop(f'{file.name} 不是 UTF-8 的文字，读不了。另存一份再做卡') from None
        lines += _changes(film, kind, payload['text']) + ['', payload['text']]
    if kind == 'song':  # a change of these two is shown to him once more, but it takes nothing back of what rests on the parts of the song
        payload['bind'][''] |= {'tier': film.tier, 'rights': film.song_rights}
        payload['key'] = digest(payload['key'], film.tier, film.song_rights, [g.him for g in rights.gaps(project)])  # once a gap is closed he gets the card as it is now
    if kind == 'song' and film.handed(kind):
        state_db.init_project(project, license_tier=payload['tier'], recorded_by='flow.py')
    video = file.suffix.lower() in ('.mov', '.mkv', '.mxf')
    question = (_public(film) if kind == 'song' else '') + ASK[kind]
    return _make(film, kind, [], payload, question, _playable(kind, lines, file) if video else _page(kind, lines))


def _piece_facts(film: Film) -> list[str]:
    """A film cut to a stretch of its song: the card of ① says which stretch, and only while the recordings the film is registered with are those very pieces."""
    import piece
    lines = piece.facts(film.project)  # stops the card when a piece is no longer that stretch of its source
    if not lines:
        return []
    record = piece._record(film.project / 'audio' / 'piece')
    for key, name in piece.PARTS.items():
        cut, used = record['pieces'].get(key), film.recordings.get(key)
        stop_unless(cut is None or used is not None and used[1] == cut['piece']['sha256'],
                    f'这部片子登记的{name}不是切出来的那一段。重跑：LMV.cmd beats files --project {film.project.name} --vocals 片段干声 --master 片段母带（两份都在 audio\\piece 里）')
    return lines


def _song_facts(film: Film) -> tuple[list[str], dict[str, str]]:
    """The rest of what ① decides: which recordings the film is cut from, and who will see it."""
    import lmv
    import reel
    names, lines = {'vocals': '干声', 'master': '母带', 'timing': '逐字时间'}, []
    for key, (path, digest_) in film.recordings.items():
        sounds = path.suffix.lower() not in ('.lrc', '.srt', '.txt', '.json')
        seconds = float(lmv.stream(path, 'audio').get('duration') or 0) if sounds else 0
        lines.append(f'{names.get(key, key)}：{path.name}' + (f'，长 {int(seconds // 60)} 分 {seconds % 60:.1f} 秒' if seconds else '') + f'（指纹 {digest_[:8]}）')
    lines += _piece_facts(film)
    if film.tier == 'internal':
        lines.append('这部片子只给你自己看。要给别人看（不收钱也算），现在就说')
    else:
        stop_unless(not rights.stuck(film.project), no_way_back(film.project))
        rights.open_up(film.project)
        found = rights.gaps(film.project)
        lines += ['这部片子会给别人看（不收钱也算）', f'歌：{rights.song_text(film.project)}。记得不对就直接说', *([f'还差 {len(found)} 样许可，补齐以前能写单子，出不了图：', *[f'- {g.him}' for g in found]] if found else [])]
    return lines, {'songs': film.song_sha}


def no_way_back(project: Path) -> str:
    made = rights.stuck(project)
    return (f'这部片子一直是只给自己看的，已经照那样做了 {len(made)} 样东西（{"、".join(made[:3])}{"等" if len(made) > 3 else ""}），不能改成给别人看的。'
            '照旧只给自己看，接着往下做；要公开，另开一个项目从头做') if made else ''


def _public(film: Film) -> str:
    """Said before he agrees to the first step, in the lines he reads, not only on the page: all the work after it may be for nothing. How many and what
    cannot be had, no more: the whole list stood on the card before this one and stands on this page, and what he is asked here is about the song."""
    found = rights.gaps(film.project) if film.tier == 'release' else []
    never = [g.him for g in found if g.never]
    return (f'这支会给别人看，还差 {len(found)} 样许可（全的在下面的文件里）' + (f'，其中{"、".join(never[:2])}，补不了，除非换掉它或者只给自己看' if never else '') + '；补齐以前出不了图。') if found else ''


def _changes(film: Film, kind: str, text: str) -> list[str]:
    old, which, said = _seen_last(film, kind)
    if old is None or 'text' not in old.payload:
        return []
    lines = [f'- {"加" if d[0] == "+" else "删"}：{d[2:]}' for d in difflib.ndiff(old.payload['text'].splitlines(), text.splitlines()) if d[0] in '+-' and d[2:].strip()]
    return ['', *said, *([f'和{which}比，改了 {len(lines)} 行：', *lines] if lines else [f'字和{which}一样。'])]


def _seen_last(film: Film, kind: str, shot: str = '') -> tuple[Card | None, str, list[str]]:
    """(the version he saw last, what to call it, what he said about it). Compared with that one he finds what changed; with an older one he would not."""
    old = next((c for c in reversed(film.cards) if c.kind == kind and shot in c.slots and (c.id in film.seen or film.on(c, shot))), None)
    said = film.on(old, shot) if old else None
    return old, '你上次点头的那版' if said and said.yes else '你上次看的那版', [f'你上次说：“{said.note}”'] if said and said.note else []


def _playable(kind: str, lines: list[str], file: Path) -> Callable[[str, Path, str], Path]:
    """The yes binds the master; the user watches a copy that every player opens."""
    def draw(token: str, folder: Path, asked: str) -> Path:
        import lmv
        copy = folder / f'{token}_{kind}.mp4'
        lmv.ffmpeg(['-i', file, '-c:v', 'libx264', '-crf', '16', '-preset', 'medium', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', '-c:a', 'aac', '-b:a', '320k', copy])
        _page(kind, [f'看这个：{copy}', '（和原文件是同一条片子，只是压小了，方便播放。你点头的是原文件。）', *lines])(token, folder, asked)
        return copy
    return draw


def _film_facts(film: Film, kind: str, file: Path) -> tuple[list[str], list[str], list[str]]:
    """What a finished film is made of, all of it by name. Refuses before the card what would be refused after his yes."""
    import lmv
    import reel
    art = state_db.get_artifact(film.project, sha(file))
    stop_unless(art, f'{file.name} 不是 LMV.cmd post 出的，查不到它用了哪些视频')
    if kind != 'sample':
        rights.need(film.project, None)
        reel.allowed(film.project, [sha(file)])
    made, parents, chosen = reel.meta(art), json.loads(art['parent_sha256s_json']), film.clip_shas()
    laid_over, clips = reel.contents(film, art), sorted(set(parents) & set(chosen))
    seconds = float(lmv.stream(file, 'video').get('duration') or lmv.duration(file))
    lines = [f'长 {seconds:.1f} 秒，用了 {len(clips)} 条你选过的视频', *laid_over]
    at = lambda run: f'第 {run[0] / 24:.1f} 到 {run[1] / 24:.1f} 秒'
    if black := made.get('black'):
        raise Stop(f'画面全黑：{"、".join(f"{shot}（{at(run)}）" for shot, *run in black[:5])}。交付那一关不收。把这几帧剪掉，或者换一条；要的就是黑，就用转场 dip_to_black，片尾用 tail_frames')
    if stands := made.get('stands'):
        raise Stop(f'画面停住不动：{"、".join(f"{shot}（{at(run)}）" for shot, *run in stands[:5])}。交付那一关不收。用会动的那几帧，或者换一条')
    if kind == 'sample':
        stop_unless(seconds >= fm.SAMPLE_S - 0.1, f'样片只有 {seconds:.1f} 秒，要满 30 秒。选好的视频最长连得起 {film.longest_run():.1f} 秒')
        return [*lines, f'这是样片，不是整支：一共 {len(film.reel)} 镜，过了 {len(chosen)} 镜'], clips, []
    if block := next((b for s in film.reel if (b := film.why('clip', s))), None):
        raise Stop(f'还不能做{NAMES[kind]}：{block.text}')
    if bare := made.get('bare'):
        raise Stop(f'这一版没铺满整首歌，空着{"、".join(map(at, bare))}。补齐了再出一版，他只用看一遍')
    stop_unless(clips == chosen, f'片子里少了 {len(chosen) - len(clips)} 条他选过的视频')
    lines += reel.compare(film, kind, made)
    if kind == 'fx':
        _, bad, unread = reel.unchecked_words(film.project, made.get('layers') or [])
        lines += [f'机器没查有没有缺字、变成方框的字：{"、".join(unread)}。上面有字的话，你看片的时候留意'] if unread else []
        stop_unless(not bad, f'{"、".join(bad)} 上的字和图形还没查过，或者没查过关。先跑 LMV.cmd mg --qc，改好再出一版')
    more, codes = _master_facts(film, file) if kind == 'master' else ([], [])
    return lines + more, clips, codes


UNSEEN = {'clean_master_ocr': '没有字的干净版里有没有残留的字', 'subtitles_check': '字幕文件'}


def _master_facts(film: Film, file: Path) -> tuple[list[str], list[str]]:
    """The delivery's own gate, asked before he watches the whole film. What no machine looked at is named; his yes covers that and nothing else."""
    import deliver
    project, song = film.project, json.loads((film.project / 'song.json').read_text('utf-8-sig'))
    stop_unless(file.name.lower() != 'master.mp4', 'master.mp4 是试听用的，不能当成片')
    deliver._reject_if_preview_watermarked(project, file, sha(file))
    tier = state_db.get_project_meta(project)['license_tier']
    got = deliver.start_gate(project, file, fm.ROOT / song['inputs']['master']['path'], eff_tier=tier)
    blank = [k for k in UNSEEN if got['checks'].get(k) not in ('通过', '不适用', '拦截')]
    settled = (*deliver.HIS_YES, *(f'check_11_8_failed:{k}=' for k in blank))
    left = [r for r in got['reasons'] if not r.startswith(settled)]
    stop_unless(not left, deliver.plain(project, sha(file), left, got['details']))
    return deliver.card_lines(project, file, tier) + ([f'机器没查：{UNSEEN[k]}。你看片的时候留意，点头就算你看过了' for k in blank] or ['机器能查的都查过了']), blank


# ---------------------------------------------------------------- sheets, references, dropped shots

def show_sheets(project: Path, shots: list[str] | None, again: bool = False) -> str:
    film, sheet = Film(project), fm._sheet()
    if block := film.why('animatic'):
        raise Stop(f'{block.text}。③先过，再定单子')
    unknown = sorted(set(shots or ()) - set(film.shots) - set(sheet.shot_ids(project)))  # one he dropped may be put before him again
    stop_unless(not unknown, f'没有这几镜的单子：{"、".join(unknown)}')
    asked = shots or [s for s in film.shots if film.why('sheets', s)]
    stop_unless(asked, '每一镜的单子他都点过头了')
    lines, shared, bind, texts = [], {}, {}, {}
    wrong = [f'{name} 不是镜号，程序看不见它。镜号写成 S01、S02B 这样，或者把这个文件夹挪出去' for name in sheet.stray_ids(project)]
    for s in asked:
        b = film.bundle(s)
        errors, warnings = sheet.check(project, b, film.refs)
        errors += sheet.example_lines(b)
        wrong += [f'{s}：{e}' for e in errors]
        bind[s] = {'key': digest(b.shas), 'parts': dict(b.shas), 'rests': film.key('animatic'), 'files': {}}
        _not_again(film, 'sheets', s, bind[s]['key'], again)
        if errors:
            continue
        old, which, said = _seen_last(film, 'sheets', s)
        body = {'shot': b.shot, 'look': b.look, 'stage': b.stage, 'lights': b.cues}
        texts |= {b.shas[k]: v for k, v in body.items()}
        was = None
        if old:
            then = {k: old.payload['texts'][v] for k, v in old.bind(s)['parts'].items()}
            was = replace(b, shot=then['shot'], look=then['look'], stage=then['stage'], cues=then['lights'], shas=old.bind(s)['parts'])
        parts = sheet.card_parts(b, film.refs, was)
        for name in ('造型', '舞台'):  # the same sheet serves many shots: print it once
            shared.setdefault((name, *parts.pop(name)), []).append(s)
        lines += [f'## {s}', *([*said, f'下面“改动”是和{which}比的。', ''] if old else [])]
        for name, body in parts.items():
            lines += [f'**{name}**', *[f'- {line}' for line in body], ''] if body else []
        lines += [*[f'- 提醒：{w}' for w in warnings], *_kept(film, s), '']
    stop_unless(not wrong, '单子有错，先改：\n' + '\n'.join(wrong))
    for (name, *body), users in shared.items():
        lines += [f'## {name}（{"、".join(users)}）', *[f'- {line}' for line in body], '']
    payload = {'key': {s: [bind[s]['key'], bind[s]['rests']] for s in asked}, 'bind': bind, 'texts': texts, 'shas': [b['key'] for b in bind.values()]}
    return _make(film, 'sheets', asked, payload, f'{"、".join(asked)} 照单子拍，可以吗？', _page('sheets', lines))


def _kept(film: Film, shot: str) -> list[str]:
    """What a yes to a changed sheet does to work he already chose."""
    out = []
    for what, kind in PICKED.items():
        item = film.pick(kind, shot)
        if item and film.last(kind, shot).id not in film.fallen:
            same = film.fits(item, what, shot)
            out.append(f'- 已经选好的{NAMES[kind][1:]} {item["label"]}：' + ('不受影响' if same else '点头以后作废，要照新单子重出'))
    return out


def show_refs(project: Path, again: bool = False) -> str:
    import board
    film = Film(project)
    refs = film.refs
    stop_unless(refs, '还没有 refs.json。照 stages\\4-sheets.md 写')
    changed = [Path(v['file']).name for v in refs.values() if not Path(v['file']).is_file() or sha(v['file']) != v['sha256']]
    stop_unless(not changed, f'参考图和 refs.json 里写的指纹对不上：{"、".join(changed)}')
    whose = {}
    if film.tier == 'release':  # what he agrees to here is written down for good, with its licence, so he sees whose it is
        import reel
        found = rights.gaps(project)
        stop_unless(not any(g.him.startswith('参考图') for g in found), f'这部片子会给别人看，现在差这些：{rights.for_you(found)}。别的缺口也现在就告诉他')
        for k, v in refs.items():
            about = reel._source(project, v['sha256'].lower(), 'reference')[1]
            whose[k] = f'来源：{about["title"]}，{about.get("author") or "登记表里的"}，许可 {about["license"]}，写着能公开用'
    pack = digest({k: fm.ref_sha(v) for k, v in refs.items()})
    _not_again(film, 'refs', '', pack, again)
    items = [{'key': k, 'path': Path(v['file']), 'role': v['role'], 'covers': v.get('covers', []), 'note': '　'.join(filter(None, (v.get('note', ''), whose.get(k))))} for k, v in refs.items()]
    payload = {'key': pack, 'bind': {'': {'key': pack, 'files': {v['file']: v['sha256'] for v in refs.values()}}}, 'refs': refs}
    question = '以后出图、出视频只照这几张认她，对吗？'
    return _make(film, 'refs', [], payload, question, lambda token, folder, asked: board.refs(folder / f'{token}_refs.jpg', token=token, items=items, question=asked))


def show_drop(project: Path, shots: list[str]) -> str:
    film = Film(project)
    unknown = sorted(set(shots) - set(film.shots))
    stop_unless(shots and not unknown, f'片子里没有 {"、".join(unknown)}' if unknown else '写镜号：LMV.cmd show drop S02')
    question = f'{"、".join(shots)} 不拍了，对吗？'
    return _make(film, 'drop', shots, {'key': 'drop'}, question, _page('drop', [question, '选过的定妆和视频留在硬盘上，不进片子；没用完的出图额度作废。']))


# ---------------------------------------------------------------- permission for the GPU

def show_gpu(project: Path, what: str, shots: list[str], each: int | None) -> str:
    import hand
    film, kind = Film(project), PICKED[what]
    stop_unless(not (said := film.halted()), f'他说过“{said}”。等他自己开口，不拿卡去催')
    flow.check_lock()
    each = each or (flow.STILL_EACH if what == 'still' else flow.CLIP_EACH)
    stop_unless((3 if what == 'still' else 1) <= each <= 12, '定妆每镜至少要 3 张，他才有得挑；最多 12')
    for s in shots:
        reason = film.may(what, s)
        stop_unless(not reason, reason or '')
        stop_unless(film.why(kind, s) is not None, f'{s} 的{NAMES[kind]}他已经选好了')
        stop_unless(not film.unseen(what, s), f'{s} 还有结果他没看过，先给他看：LMV.cmd show {kind} {s} --notes 笔记.json')
        stop_unless(film.usable(what, s) is None, f'{s} 的额度还没用完，直接 LMV.cmd {what} {s}')
        stop_unless(not hand.pays(film, what, s), f'代办卡上的预算够出 {s}，不用再问他，直接 LMV.cmd {what} {s}')
    extra = [s for s in shots if s not in flow.batch(film, what)]
    stop_unless(not extra, f'这一次只能先问 {"、".join(flow.batch(film, what)) or "不了"}：每一类先出一镜，过了再出同类的' + ('。他上次说了先不动显卡，等他自己开口' if len(extra) == len(shots) else ''))
    unit, total = ('张定妆图' if what == 'still' else '条视频'), each * len(shots)
    question = f'用这台电脑的显卡，给 {"、".join(shots)} 每镜最多出 {each} {unit}，一共最多 {total} {unit[0]}，可以吗？'
    recipes = {s: recipe_sha(film.recipe(what, s)) for s in shots}
    return _make(film, 'gpu', shots, {'key': [what, each, recipes], 'what': what, 'each': each, 'recipes': recipes}, question, _page('gpu', [question]))


def show_trial(project: Path, what: str, why: str, each: int | None) -> str:
    film, each, why = Film(project), each or 2, words.scrub(why)
    stop_unless(len(why.strip()) >= 6 and 1 <= each <= 12, '用 --why 写清楚想弄清什么，最多 12 个')
    question = f'做 {each} {"张图" if what == "still" else "条视频"}的技术试拍，要用显卡，想弄清：{why.strip().rstrip("。？?")}。试拍的东西不会进成片，可以吗？'
    last = film.last('trial')
    stop_unless(not (last and last.verdict == 'no' and last.card.payload['key'] == [what, why.strip()]), '这个试拍他说过不做')
    return _make(film, 'trial', [], {'key': [what, why.strip()], 'what': what, 'each': each}, question, _page('trial', [question]))


# ---------------------------------------------------------------- stills and clips to choose from

SEEN = ('像不像', '身材', '体态', '背景')
MOVES = ('动作', '口型', '怎么看的')
# Whole answers that say nothing. A word inside a sentence never counts against it: only the writer knows what is a fault.
_POINTS = re.compile(r'(?:同上|如上|见上|同前)(?=$|[\s，。；、,.;]|一[张条个]).*|(?:和|跟|与|同)\s*[A-Z]{1,2}\s*(?:$|一样|相同|差不多).*', re.S)
_NOTHING = re.compile(r'(?:(?:一切|都|很|完全)?(?:正常|没有?(?:什么)?(?:问题|毛病)|无(?:问题|毛病|异常)?|没有?|可以|清楚|自然|好)[\s，。；、,.;]*)+')
_AWAY = re.compile(r'(?:(?:在|是)?画面?外面?|(?:不|没有?|未)(?:在|入|进)(?:画面?|镜头?)(?:里面?|内|中)?)[。.]?')


def _notes(path: Path, what: str, jobs: list[str], film: Film, shot: str) -> dict[str, dict]:
    """The AI's own looking, written down per candidate and part: what it saw, and beside it what is wrong. Every fault goes on the card by itself.

    Lazy notes are refused: a card is only as good as the look behind it.
    """
    data = fm.read_json(path, '笔记')
    stop_unless(isinstance(data, dict), f'笔记要写成一组，每个候选的名字后面跟它的那几处：{path}')
    missing = [j for j in jobs if not isinstance(data.get(j), dict)]
    stop_unless(not missing, f'笔记里缺 {"、".join(missing)}。每一个都要放大看过再写，不能少')
    must = (*state_db.EIGHT_PARTS, *SEEN, *(MOVES if what == 'video' else ()))
    there = fm._sheet().in_frame(film.bundle(shot), clip=what == 'video')
    out: dict[str, dict] = {}
    old = [dict(i['parts'], **i['look']) for c in film.cards if c.kind == PICKED[what] and c.shots == (shot,) for i in c.items if i['job'] not in jobs]
    for job in jobs:
        cells, loose = {k: v for k, v in data[job].items() if k != '问题'}, data[job].get('问题', [])
        stop_unless(isinstance(loose, list) and all(isinstance(f, str) for f in loose), f'{job} 的“问题”要写成一个列表。它只收不属于哪一处的毛病，别的写进那一处的“毛病”')
        lacking = [k for k in must if k not in cells]
        stop_unless(not lacking, f'{job} 没写这几处：{"、".join(lacking)}。每一处都要放大看过再写')
        odd = [k for k, v in cells.items() if not (isinstance(v, dict) and v.keys() == {'看到', '毛病'} and all(isinstance(x, str) for x in v.values()))]
        stop_unless(not odd, f'{job} 的{"、".join(odd)}要写成两格：{{"看到": "你看到的样子", "毛病": ""}}。有毛病写进第二格，没有就空着')
        every, wrong = ({k: words.scrub(v[side]).strip() for k, v in cells.items()} for side in ('看到', '毛病'))
        for k, v in every.items():
            if _AWAY.fullmatch(v):
                every[k] = '画外'
                continue
            stop_unless(len(v) >= 4 and not _POINTS.fullmatch(v) and not _NOTHING.fullmatch(v), f'{job} 的“{k}”没写清楚：{v or "空的"}。写你看到的样子')
        gone = [k for k, v in every.items() if v == '画外' and k in there]
        stop_unless(not gone, f'{job} 的{"、".join(gone)}照单子就在画面里，不能写“画外”。真没拍到，就写看到的是什么，再写进它的“毛病”')
        none = [k for k, v in wrong.items() if _NOTHING.fullmatch(v)]
        stop_unless(not none, f'{job} 的{"、".join(none)}：没有毛病就把“毛病”空着，写进去的都会当成毛病给他看')
        for other in [*(v['every'] for v in out.values()), *old]:
            copied = [k for k, v in every.items() if v != '画外' and other.get(k) == v]
            stop_unless(len(copied) < 4, f'{job} 的{"、".join(copied[:4])}和别的候选一字不差，说明没有逐个看')
        out[job] = {
            'parts': {k: every[k] for k in state_db.EIGHT_PARTS}, 'look': {k: v for k, v in every.items() if k not in state_db.EIGHT_PARTS}, 'every': every,
            'flags': [f'{k}：{v}' for k, v in wrong.items() if v] + [words.scrub(f).strip() for f in loose if f.strip()],
        }
    return out


def _bodies(film: Film, pool: list[tuple[str, fm.Shoot | None]], label: dict[str, str]) -> tuple[list[tuple[str, Path]], list[str]]:
    """([(letters, picture)], what cannot be shown): the body picture the engine really got for each result, which may be older than today's pack."""
    used, lost = {}, []
    for job, shoot in pool:
        if shoot:
            rows = [(r['path'], r['sha256']) for r in shoot.recipe.get('refs', []) if r['role'] == 'body']
        else:
            seen = {str(s).lower() for s in (fm.recall(fm.JOBS / job / 'plan.json').get('source_sha256') or {}).values()}
            rows = [(r['file'], r['sha256']) for r in film.refs.values() if r['role'] == 'body' and r['sha256'] in seen]
        for path, digest_ in rows[:1]:
            if not Path(path).is_file() or sha(Path(path)) != digest_:
                lost.append(f'{label[job]} 出图时照的那张身材参考图已经换掉了，放不上来')
            else:
                used.setdefault(digest_, (Path(path), []))[1].append(label[job])
    return [('、'.join(letters), path) for path, letters in used.values()], lost


def _one_picture(bodies: list[tuple[str, Path]], out: Path) -> Path | None:
    """The board has one place for the body picture. Several go side by side into it, each under the letters it belongs to."""
    if len(bodies) < 2:
        return bodies[0][1] if bodies else None
    import board
    from PIL import Image, ImageDraw
    high, band, font = 1200, 130, board._font(90, True)
    views = [im.resize((max(1, round(im.width * high / im.height)), high)) for im in (Image.open(path).convert('RGB') for _, path in bodies)]
    wide = [max(view.width, round(font.getlength(letters))) + 40 for (letters, _), view in zip(bodies, views)]
    page = Image.new('RGB', (sum(wide), high + band), 'white')
    for n, ((letters, _), view) in enumerate(zip(bodies, views)):
        ImageDraw.Draw(page).text((sum(wide[:n]), 10), letters, fill='black', font=font)
        page.paste(view, (sum(wide[:n]), band))
    page.save(out)
    return out


def _pool(film: Film, what: str, shot: str, extra: list[str]) -> list[tuple[str, fm.Shoot | None]]:
    """Every result of the shot he has not seen, those on a card he has not answered, and older ones named by hand. Nothing is left out quietly."""
    known = {s.job: s for s in film.shoots}
    jobs = [i['job'] for c in film.waiting(PICKED[what], shot) for i in c.items if i['job'] not in film.broken] + [s.job for s in film.unseen(what, shot)]
    for job in extra:
        if job in jobs:
            continue
        if job in known:
            s = known[job]
            stop_unless(s.shot == shot and s.what == what and s.ok, f'{job} 不是 {shot} 的{"图" if what == "still" else "视频"}')
            stop_unless(what == 'still' or not film.stale(s), f'{job} 用的是旧定妆或者旧歌，不能选了')
        else:
            result = fm.recall(fm.JOBS / job / 'result.json')
            art = state_db.get_artifact(film.project, result.get('sha256' if what == 'still' else 'raw_sha256') or '0' * 64)
            stop_unless(art and words.utc(art['created_utc']) < flow.opened(film.project), f'{job} 不是照流程出的，不能给他选')
        jobs.append(job)
    if what == 'video':
        for job in jobs:
            if job not in known:
                _old_clip(film, job, shot)
    stop_unless(jobs, f'{shot} 没有他还没看过的结果')
    refused = {i['job'] for c in film.cards if (a := film.on(c, c.slots[0])) and a.verdict == 'none' for i in c.items} - {i['job'] for i in [_fell(film, PICKED[what], shot)] if i}
    stop_unless(set(jobs) - refused, '这几个他都否过了，不再问同样的')
    return [(j, known.get(j)) for j in jobs]


def _old_clip(film: Film, job: str, shot: str) -> None:
    """A clip from before 8.0 may be chosen on the same terms as a new one: made from the still he chose, sung to the recordings he agreed to."""
    used ={str(s).lower(): Path(p) for p, s in (fm.recall(fm.JOBS / job / 'plan.json').get('source_sha256') or {}).items()}
    stop_unless(film.pick('still', shot)['shas'][0] in used, f'{job} 用的不是他现在选的定妆，不能选')
    if film.sings(shot):
        drive = next((p for p in used.values() if p.name == 'drive.wav'), None)
        cut_from = {v.get('sha256') for k, v in ((fm.recall(drive.with_name('song.json')) if drive else {}).get('inputs') or {}).items() if k in ('vocals', 'master')}
        stop_unless(cut_from == {film.recordings[k][1] for k in ('vocals', 'master')}, f'{job} 对的不是现在这版歌，或者查不到对的是哪版，不能选')


def _fell(film: Film, kind: str, shot: str) -> dict | None:
    """What he had chosen before the sheet under it changed. It may come back, but only through his eyes."""
    last = film.last(kind, shot)
    return last.card.item(last.pick) if last and last.id in film.fallen else None


def again(film: Film, what: str, shot: str) -> str | None:
    """The job of a fallen choice that still fits today's sheet: showing it again costs no GPU time."""
    item = _fell(film, PICKED[what], shot)
    if item is None or film.waiting(PICKED[what], shot) or item['job'] in film.broken or not film.fits(item, what, shot):
        return None
    return item['job'] if what == 'still' or item['photo'] == film.recipe('video', shot)['photo'] else None


def _label(n: int) -> str:
    return chr(65 + n) if n < 26 else chr(64 + n // 26) + chr(65 + n % 26)


_ACCESSORY = re.compile('耳环|耳钉|银球|手链|银链|项链|戒指|素圈|配饰|首饰')


def _codes(what: str, flags: list[str]) -> list[str]:
    """Which hard check each written fault belongs to, so that his pick is filed as an exception on exactly those."""
    if what == 'video':
        return []
    return sorted({'accessories' if _ACCESSORY.search(f) else 'still_identity' if re.search('不像|脸型|脸变|五官|身份', f) else 'still_geometry' for f in flags})


def show_results(project: Path, what: str, shot: str, notes: Path | None, extra: list[str]) -> str:
    import board
    import lmv
    film, sheet, kind = Film(project), fm._sheet(), PICKED[what]
    for lower in ('sheets', 'refs'):
        if block := film.why(lower, shot):
            raise Stop(f'{block.text}。先把单子定下来，再给他挑')
    if what == 'video' and (block := film.why('still', shot)):
        raise Stop(block.text)
    if what == 'video' and (card := next(iter(film.waiting('still', shot)), None)):
        raise Stop(f'{card.code}（{card.title}）他还没回。定妆换了，这些视频就都不能用，等他先选定妆')
    pool = _pool(film, what, shot, extra)
    fresh = [s for _, s in pool if s]
    if fresh and (grant := next(g for g in film.grants if g.id == fresh[-1].grant)).origin != 'repair':
        need = min(3, film.each(grant)) if what == 'still' else 1
        stop_unless(len(pool) >= need or film.usable(what, shot) != grant or film.may(what, shot), f'{shot} 只出了 {len(pool)} 张，额度还有剩。先出满 {need} 张再给他挑：LMV.cmd still {shot}')
    stop_unless(notes, f'先逐个放大看完，写好笔记：LMV.cmd show {kind} {shot} --notes 笔记.json')
    seen = _notes(notes if notes.is_absolute() else next((p for p in (project / notes, fm.ROOT / notes) if p.is_file()), project / notes), what, [j for j, _ in pool], film, shot)
    known = {i['job']: i['label'] for c in film.cards if c.kind == kind and c.shots == (shot,) for i in c.items}
    recipe = film.recipe(what, shot)
    current, items = recipe_sha(recipe), []
    for job, shoot in pool:
        folder = fm.JOBS / job
        result = fm.read_json(folder / 'result.json', f'{job} 的出图记录')
        path = folder / ('portrait.png' if what == 'still' else 'master.mp4')
        shas = [result['sha256']] if what == 'still' else [result['raw_sha256'], result['final_sha256']]
        stop_unless(path.is_file() and sha(path) == shas[-1], f'{job} 的文件被改过或者坏了，和出图时的记录对不上')
        art = state_db.get_artifact(project, shas[0])
        stop_unless(art is not None and not art['is_trial'] and not result.get('trial'), f'{job} 是试拍，或者没登记，不能给他选')
        facts, machine, codes = machine_read(project, job, what, film.bundle(shot))
        flags = seen[job]['flags'] + machine
        if (made := shoot.recipe.get('recipe_sha') if shoot else None) != current:
            flags.append('不是照现在这份单子出的' if shoot else '8.0 以前出的旧图，没有记下当时的单子')
        if any(film.on(c, shot) for c in film.cards if any(i['job'] == job for i in c.items)):
            fell = _fell(film, kind, shot)
            flags.append('你以前选过，后来单子换了，再看一眼' if fell and fell['job'] == job else '以前给你看过，那次没有选它')
        init = shoot.recipe.get('init') if shoot else None
        if init:
            x, y, w, h = init.get('mark') or init['crop']
            facts.append(f'只重画了{init["part"]}这一块（从左 {x}、上 {y} 起，宽 {w} 高 {h}），框外没动')
        label = known.setdefault(job, _label(len(known)))
        items.append({
            'label': label, 'job': job, 'path': str(path), 'shas': shas, 'facts': facts, 'seen': [f'{k}：{v}' for k, v in {**seen[job]['look'], **seen[job]['parts']}.items()],
            'parts': seen[job]['parts'], 'look': seen[job]['look'], 'flags': flags, 'codes': sorted(set(codes + _codes(what, seen[job]['flags']))), 'recipe': current,
            'wish': film.wish(what, shot), 'made': made, 'base': init, 'photo': recipe.get('photo'), 'song': recipe.get('song'),
            'seconds': round(int(result.get('frames') or fm.read_json(folder / 'candidate.json', f'{job} 的视频记录')['frames']) / 24, 2) if what == 'video' else None,
        })
    gone = sum(s.ok is False and s.shot == shot and s.what == what for s in film.shoots)
    old = sum(film.stale(s) for s in film.results(what, shot)) if what == 'video' else 0
    spec = sheet.readback(film.bundle(shot)) + ([f'另有 {gone} 次没出成，没有画面。'] if gone else []) + ([f'另有 {old} 条是用旧定妆做的，不能选，没放上来。'] if old else [])
    noun, unit = ('定妆', '张') if what == 'still' else ('视频', '条')
    seen_first = '' if what == 'still' else '用正常速度看完，'
    question = f'{shot} {noun}，{seen_first}选哪一{unit}？' if len(items) > 1 else f'{shot} 这一{unit}{noun}，{seen_first}可以吗？'
    if what == 'still':
        question += f'只想修其中一处的，说哪张、哪一处（一处最多重画 {flow.REPAIR_EACH} 次）。'
    drawn, anchor = [dict(i, path=Path(i['path'])) for i in items], lmv.asset('anchor.head-flat')
    bodies, lost = _bodies(film, pool, known) if what == 'still' else ([], [])
    spec += lost

    def draw(token: str, folder: Path, asked: str) -> Path:
        common = dict(token=token, shot=shot, anchor=anchor, items=drawn, question=asked, spec=spec)
        out = folder / f'{token}_{shot}_{kind}.jpg'
        return board.stills(out, body_ref=_one_picture(bodies, folder / f'{token}_{shot}_身材参考.png'), **common) if what == 'still' else board.clips(out, **common)

    key = digest([[i['job'], i['parts'], i['look'], i['flags']] for i in items], current)
    return _make(film, kind, [shot], {'key': key, 'items': items, 'recipe': current, 'shas': [s for i in items for s in i['shas']]}, question, draw)


# ---------------------------------------------------------------- what the machine measures

def _tool(*argv: str) -> sp.CompletedProcess:
    return sp.run([sys.executable, '-I', '-B', '-X', 'utf8', str(Path(__file__).with_name('lmv.py')), *argv], capture_output=True, text=True, encoding='utf-8')


def machine_check(project: Path, job: str, what: str, bundle: Any) -> None:
    """Measure once, right after the shoot, so that no card can be made without the numbers. CPU only."""
    folder, s = fm.JOBS / job, bundle.shot['shoot']
    if not fm.recall(folder / 'qa.json'):
        turns = what == 'video' and set(s['shows']) != {'正脸'}
        got = _tool('review', job, '--pose', 'turn' if turns else POSE[s['face_start']], *(['--closeup'] if s['frame'] == '脸部' else []))
        stop_unless(fm.recall(folder / 'qa.json'), f'{job} 没量成：{got.stderr[-400:]}')
    if what == 'video' and not fm.recall(folder / 'gates.json'):
        plan = fm.read_json(folder / 'plan.json', f'{job} 的出片记录')
        paths = [Path(p) for p in plan['source_sha256']]
        drive, photo = next(p for p in paths if p.name == 'drive.wav'), next(p for p in paths if p.name == 'portrait.png')
        sings = ['--vocals', str(drive)] if (bundle.shot.get('singing') or {}).get('on') else []
        got = _tool('gates', '--video', str(folder / 'candidate.mp4'), '--first-frame', str(photo), *sings, '--json')
        stop_unless(got.stdout.strip().startswith('{'), f'{job} 没量成：{(got.stderr or got.stdout)[-400:]}')
        fm.save_json(folder / 'gates.json', json.loads(got.stdout))


def machine_read(project: Path, job: str, what: str, bundle: Any) -> tuple[list[str], list[str], list[str]]:
    """What the machine measured, what it finds wrong, and the check codes behind that. Never a verdict."""
    import board
    import lmv
    machine_check(project, job, what, bundle)
    folder = fm.JOBS / job
    qa = json.loads((folder / 'qa.json').read_text('utf-8'))
    score = {k: (qa.get('summary', {}).get(k) or {}).get('median') for k in ('r50_head', 'r100_head')}
    facts, flags, codes = [], [], []
    if what == 'still':
        m = board.measure_still(folder / 'portrait.png')
        facts.append(f'眼距 {m["eye_px"]:.0f} 像素，脸高占画面 {m["face_h"]:.0%}' if m.get('eye_px') else '没测到脸')
        if not m['measured']:
            flags, codes = ['人脸模型不在，几张脸、眼距多少都没量成'], ['still_identity']
        elif m['faces'] > 1:
            flags, codes = [f'画面里测到 {m["faces"]} 张脸'], ['still_geometry']
        # Both on the scale of the sheet's own check, so a big picture does not make a small face look large enough.
        sheet, s = fm._sheet(), bundle.shot['shoot']
        base, least = sheet.shots.base_width(bundle.shot), sheet.shots.IDENTITY_MIN_PX
        want, got = sheet.eye_px(bundle, base), (m.get('eye_px') or 0) * base / (m.get('width') or s['canvas'][0])
        if want >= least and got < max(least, 0.6 * want):
            flags.append(f'脸比单子要的小得多：两眼相距 {got:.0f} 像素，单子算出来该有 {want:.0f} 像素（都按 {base} 宽算）' + ('，认不出是不是她' if got < least else '') if got else '照单子该看得清她的脸，图里没测到脸')
            codes.append('still_identity' if s['identity'] or (bundle.shot.get('singing') or {}).get('on') else 'still_geometry')
        screen = lmv.identity_screen(folder, still=True)
        if screen['machine_screen'] != 'review':
            flags.append(CHECKS['still_identity'] if screen['machine_screen'] == 'hold' else '像不像没量成')
            codes.append('still_identity')
    else:
        m = board.measure_clip(folder / 'master.mp4')
        facts.append(f'{m["seconds"]:.1f} 秒，眼距中位 {m["eye_px_median"]:.0f} 像素' if m.get('eye_px_median') else f'{m["seconds"]:.1f} 秒，没测到脸')
        checks = lmv.clip_checks(project, job, sings=bool((bundle.shot.get('singing') or {}).get('on')))
        for code, value in checks.items():
            if value in ('通过', '不适用'):
                continue
            codes.append(code)
            if code != 'face_size' or bundle.shot['shoot'].get('identity'):
                flags.append(CHECKS[code] if value in ('失败', '待你看') else f'没量成：{CHECKS[code]}')
    if any(v is not None for v in score.values()):
        facts.append('和正脸母图比的分数 ' + ' / '.join('—' if v is None else f'{v:.2f}' for v in score.values()) + '，只当资料')
    return facts, flags, codes


# ---------------------------------------------------------------- filing what he chose

def _version(project: Path, shot: str, file_sha: str) -> str:
    """The same file keeps its version when he comes back to it; a new file gets the next number."""
    if old := rows(project, 'SELECT version FROM version_states WHERE shot=? AND file_sha256=? ORDER BY id LIMIT 1', shot, file_sha):
        return old[0]['version']
    used = {r['version'] for r in rows(project, 'SELECT version FROM version_states WHERE shot=?', shot)}
    folder = project / 'shots' / shot
    used |= {p.name for p in folder.iterdir()} if folder.is_dir() else set()
    return next(v for v in (f'v{n:03d}' for n in range(1, 10000)) if v not in used)


def rests(film: Film, shot: str, item: dict) -> None:
    """A clip is chosen for the still it was made from. With another still chosen since, or none, that choice could not stand for a moment."""
    still = film.pick('still', shot)
    stop_unless(still, f'{shot} 现在没有选着的定妆，照旧定妆做的这条视频也就没有底子了。先把定妆定下来')
    stop_unless(item['photo'] == still['shas'][0], f'{shot} 的这条视频是用另一张定妆做的，选了也不算。照现在的定妆重出，或者把定妆选回去')


def adopt(project: Path, card: Card, item: dict, shot: str, quote: str, word: int, *, actor: str = 'user', reason: str = '') -> None:
    """Copy the chosen still or clip into the film and file it with the faults he accepted."""
    import lmv
    still = card.kind == 'still'
    version, gate = _version(project, shot, item['shas'][0]), str(GATES[card.kind])
    link = dict(word_id=word, card_id=card.id)
    for check in item['codes']:
        state_db.record_approval(project, gate=gate, scope=(f'{card.code} 上写明了“{check}”有问题，AI 代办选了它：{reason}' if actor != 'user' else f'{card.code} 上写明了“{check}”有问题，用户还是选了它'), quote=quote, recorded_by=actor, kind='exception',
                                 shot=shot, version=version, output_sha256=item['shas'][0], exception_item=check, **link)
    common = dict(project=str(project), shot=shot, version=version, job=item['job'], proof=dict(link, codes=item['codes']))
    if still:
        flow.quietly(lmv.select, Namespace(reviewer=actor, note=quote, eight_parts=json.dumps(item['parts'], ensure_ascii=False), **common))
        return
    film = Film(project)
    flow.quietly(lmv.cmd_approve, Namespace(
        kind='approval', gate=gate, scope=f'{card.code} {shot}', quote=quote, by=actor, file=None, sha256=None, inputs=[item['photo']],
        exception_item=None, stage_gate=None, record_clip_state=True, unwatched=actor != 'user', sync_na_reason=None if film.sings(shot) else '这一镜不唱', hard_checks=None, **common))


def adopt_master(project: Path, card: Card, quote: str, word: int, *, actor: str = 'user', reason: str = '') -> None:
    import lmv
    file = Path(card.payload['file'])
    for check in card.payload['codes']:
        state_db.record_approval(project, gate='9', scope=f'{card.code} 上写明了没查“{UNSEEN[check]}”，用户看完点了头', quote=quote, recorded_by=actor, kind='exception',
                                 shot='MASTER', version=file.stem, output_sha256=sha(file), exception_item=check, word_id=word, card_id=card.id)
    flow.quietly(lmv.cmd_approve, Namespace(
        project=str(project), kind='approval', gate='9', scope=card.code, quote=quote, by=actor, shot='MASTER', version=None, job=None, file=card.payload['file'], sha256=None,
        inputs=[], exception_item=None, stage_gate=9, record_clip_state=False, unwatched=actor != 'user', sync_na_reason=None, hard_checks=None, proof=dict(word_id=word, card_id=card.id, codes=[])))
