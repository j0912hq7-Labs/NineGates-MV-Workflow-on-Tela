"""The production line: what a booked word brings about, what the GPU may do, what comes next.

book.py reads and books what the user typed; this file holds what follows from it. GPU time is a grant spent shoot by shoot,
checked again inside the GPU lock. Why: agents once signed 17 stills for the user, one "出图" lasted for ever, and rejected work was hidden.
"""
from __future__ import annotations

from argparse import Namespace
from contextlib import closing, contextmanager, suppress, redirect_stdout
from dataclasses import asdict, dataclass, replace
import datetime
import io
import json
import msvcrt
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import time
from typing import Any, Callable, Iterable, Iterator

import film as fm
import job_proc
from film import GATES, NAMES, PICKED, Card, Film, Stop, digest, note, now, put, recipe_sha, rows, sha, stop_unless
import rights
import state_db
import words

STILL_EACH, CLIP_EACH, REPAIR_EACH = 4, 1, 3
PATIENCE = 6  # how often an engine that runs may fail to look whether he has spoken
TELL = '转给他：'  # what `next` puts in front of every line the agent has to pass on word for word
PART_EN = {
    '左耳': ('her left ear', 'jewelry'), '右耳': ('her right ear', 'jewelry'), '左手': ('her left hand', 'jewelry'), '右手': ('her right hand', 'jewelry'),
    '眼睛': ('her eyes', 'makeup'), '嘴': ('her mouth', 'makeup'), '头发': ('her hair', 'hair'), '衣服': ('her clothes', 'garment'),
    '脚': ('her feet and shoes', 'garment'), '背景': ('the background beside her', ''),
}
HEAD = ('左耳', '右耳', '眼睛', '嘴', '头发')


# ---------------------------------------------------------------- the film folder

def open_project(project: Path) -> None:
    """First contact, and every one after it: this folder is the film, and not a copy that would double what the user allowed."""
    if bad := fm.damaged(project):
        raise Stop(f'{project.name} 的账本 state.db {bad}。先别删别重建：告诉他，从备份拿回来。他点过的头都在里面')
    if (project / 'state.db').is_file() and not state_db.has_table(project, 'entries'):
        _upgrade(project)
    if state_db.get_project_meta(project) is None:
        state_db.init_project(project, recorded_by='flow.py')
    if real := next((r for copy, r in fm.census(project)[1].items() if fm.same(copy, project)), None):
        broken = fm.damaged(real)
        raise Stop(f'这是复制出来的项目夹，那部片子本来在 {real}，用户的话和额度只算在那一个上' + (
            f'。那个文件夹现在不在，这里的账本比它旧，少记了他后来的话。告诉他：先找原来的；找不回来，就把这个文件夹改成原来的名字放回那里，再跑 LMV.cmd next' if not real.is_dir() else
            f'。那边的账本{broken}：告诉他，要不要用这里的 state.db 补回去' if broken else f'。到那边去做：--project {real.name}'))
    _at_home(project)


def _at_home(project: Path) -> None:
    """Gives a new film its number, and takes note when its folder got another name or place."""
    here = str(project.resolve())
    keys = {r['key']: r['value'] for r in rows(project, "SELECT key, value FROM policy WHERE key IN ('opened','home','film') ORDER BY id")}
    if 'film' not in keys:
        with state_db.transaction(project):
            note(project, 'film', secrets.token_hex(16))
            if 'opened' not in keys:
                note(project, 'opened', now())
                note(project, 'home', here)
    elif keys.get('home') != here:
        with state_db.transaction(project), fm._db(project, write=True) as conn:
            note(project, 'home', here)
            film = Film(project)
            for r in rows(project, 'SELECT sha256, path FROM artifacts'):
                if (now_at := film.moved(r['path'])) != r['path']:
                    conn.execute('UPDATE artifacts SET path=? WHERE sha256=?', (now_at, r['sha256']))


def _upgrade(project: Path) -> None:
    """A ledger from before 9.0 gets the new tables. The old one stays beside it, byte for byte, and nothing it booked counts any more:
    its reader took words for what they were not. What he agreed to then comes back only through his answer on a card that asks him."""
    kept = project / 'state-before-9.0.db'
    if not kept.is_file():
        if (project / 'state.db-journal').is_file():  # the power went while it was written: SQLite mends it first, or half a change would be kept
            with closing(sqlite3.connect(project / 'state.db')) as conn:
                conn.execute('SELECT COUNT(*) FROM sqlite_master').fetchone()
        half = kept.with_suffix('.tmp')
        shutil.copyfile(project / 'state.db', half)
        os.replace(half, kept)
    state_db.connect(project).close()
    if not rows(project, "SELECT 1 FROM policy WHERE key='era9'"):
        tops = {t: rows(project, f'SELECT COALESCE(MAX(id), 0) AS n FROM {t}')[0]['n'] for t in ('policy', 'cards', 'answers', 'grants', 'user_words', 'heard')}
        note(project, 'era9', tops)


def opened(project: Path) -> datetime.datetime:
    return Film(project).opened


@contextmanager
def alone(name: str, busy: str = '') -> Iterator[None]:
    """One process at a time. Windows drops the lock when a process dies. The next one waits, or is told `busy`."""
    path = fm.ROOT / 'var' / 'cache' / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        while True:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                stop_unless(not busy, busy)
                time.sleep(0.1)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


# ---------------------------------------------------------------- hearing the user

DAY = datetime.timedelta(days=1)
AFTER_REPLY = '发完就停下等他回。他回了以后跑 LMV.cmd next：编号程序自己记；别的话它会列出来，你照 SKILL.md 的读话办法报给它（LMV.cmd book）'


@dataclass(frozen=True)
class Reply:
    """What one booked sentence says about one card, and one shot on it."""
    card: int
    shot: str = ''
    verdict: str = 'yes'  # yes, no, pick, none, fix
    pick: str = ''
    each: int = 0
    note: str = ''
    parts: tuple[str, ...] = ()


def _utc() -> datetime.datetime:
    return words.utc(now())


def hear(project: Path) -> None:
    """Read what he typed since last time, in every conversation. The program itself books two things only: the number of a card and a bare stop.
    Every command starts with this. What was not booked, and why, is kept for `next` to pass on."""
    import book
    import house
    house.open_house() if fm.same(project, fm.HOUSE) else open_project(project)
    with alone('hear.lock'):
        book.scan()


# ---------------------------------------------------------------- what he says after his yes

def _word(project: Path, m: words.Message) -> int:
    old = rows(project, 'SELECT id FROM user_words WHERE client=? AND uuid=? AND said_utc=? AND text=? AND question IS ?', m.client, m.uuid, m.said_utc, m.text, m.question)
    if old:
        return old[0]['id']
    word = put(project, 'user_words', client=m.client, session=m.session, uuid=m.uuid, source=m.path, said_utc=m.said_utc, text=m.text, question=m.question, recorded_utc=now())
    if m.at and m.at != words.utc(m.said_utc):  # the clock was wrong when he typed this: the hour that counts is kept with it
        note(project, 'moved', {word: m.at.isoformat()})
    return word


def _number(card: Card, reply: Reply) -> int:
    """How many a yes to a GPU card allows: the number said with it, never more than the card asked for. 0: he named none."""
    return min(reply.each, card.payload['each'])


def _apply_reply(project: Path, film: Film, reply: Reply, word: int) -> str:
    card = next(c for c in film.cards if c.id == reply.card)
    if reply.pick and card.items and reply.pick not in {i['label'] for i in card.items}:
        raise Stop(f'{card.code} 上没有 {reply.pick} 这一张')
    if reply.verdict in ('yes', 'pick', 'fix'):  # a no needs no proof of what he looked at
        unchanged(card, reply.pick)
    pick = str(_number(card, reply) or '') if card.kind in ('gpu', 'trial') and reply.verdict == 'yes' else reply.pick
    name = f'{card.code} {reply.shot or card.title}'
    last = film.last(card.kind, reply.shot)
    if last and last.id > 0 and (last.card.id, last.verdict, last.pick) == (card.id, reply.verdict, pick) and not reply.note and card.kind in fm.STEPS and film.why(card.kind, reply.shot) is None:
        note(project, 'same', str(last.id), word)
        return f'{name} 照旧' + (f'，还是 {pick}' if pick else '，可以')  # he said the same thing again: nothing changes hands
    if not rows(project, 'SELECT 1 FROM answers WHERE card_id=? AND word_id=? AND shot=?', card.id, word, reply.shot):
        put(project, 'answers', card_id=card.id, word_id=word, shot=reply.shot, verdict=reply.verdict, pick=pick, note=reply.note, recorded_utc=now())
    said = _AFTER.get(card.kind, _after_step)(project, film, card, reply, word)
    named = said.startswith(card.title) and not reply.shot  # “K3 ③动态分镜可以” says its step already
    return f'{card.code if named else name} {said}{_overruled(project, card.kind, reply.shot, word, reply.verdict)}'


LATER = '（你后来又说了别的，照后来的算）'


def _overruled(project: Path, kind: str, shot: str, word: int, verdict: str) -> str:
    """A sentence that was read later than it was said: something he said after it already decides otherwise. A bare yes after a yes with a number does not."""
    last = Film(project).last(kind, shot)
    again = last and kind in ('gpu', 'trial') and verdict == last.verdict == 'yes' and not last.pick
    return LATER if last and last.word != word and not again else ''


def altered(card: Card, pick: str = '') -> list[str]:
    """Files that are no longer what the card showed him: its page or picture, and every file it was about."""
    files = {card.board: card.payload['board_sha'], **{p: s for b in card.payload.get('bind', {}).values() for p, s in b.get('files', {}).items()}}
    files |= {i['path']: i['shas'][-1] for i in card.items if pick in ('', i['label'])}
    return [Path(p).name for p, want in files.items() if not Path(p).is_file() or fm.content(p) != want and sha(p) != want]


def unchanged(card: Card, pick: str = '') -> None:
    changed = altered(card, pick)
    stop_unless(not changed, f'给他看过以后文件又变了：{"、".join(changed)}。重新做卡给他看')


def _after_step(project: Path, film: Film, card: Card, reply: Reply, word: int, *, actor: str = 'user') -> str:
    import lmv
    name = NAMES[card.kind]
    if reply.verdict != 'yes':
        return f'{name}不行' + (f'，要改：{reply.note}' if reply.note else '')
    if card.kind in GATES and card.kind != 'master':
        state_db.record_approval(project, gate=str(GATES[card.kind]), scope=f'{card.code} {reply.shot or name}', quote=film_text(project, word), shot=reply.shot or None,
                                 recorded_by=actor, output_sha256=card.bind(reply.shot)['key'], word_id=word, card_id=card.id)
    if card.kind == 'refs':
        for ref in card.payload['refs'].values():
            if state_db.get_artifact(project, ref['sha256']) is None:
                tier, open_ = lmv.licence(project, ref['sha256'])
                state_db.register_artifact(project, path=ref['file'], kind='reference', sha256=ref['sha256'], license_tier=tier,
                                           metadata={'release_ok': open_, 'role': 'production', 'card': card.code}, recorded_by='flow.py')
    if card.kind == 'song':
        state_db.init_project(project, license_tier=card.payload['tier'], recorded_by='flow.py')
    return f'{name}可以'


def film_text(project: Path, word: int) -> str:
    return words.clean(rows(project, 'SELECT text FROM user_words WHERE id=?', word)[0]['text'])[:500]


def _after_gpu(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    if reply.verdict != 'yes':
        return '先不动显卡'
    trial = card.kind == 'trial'
    what, shot = ('trial-' if trial else '') + card.payload['what'], '试拍' if trial else reply.shot
    if not any(g.card == card.id and g.shot == shot and not g.struck for g in film.grants):
        put(project, 'grants', what=what, origin='card', shot=shot, each_max=_number(card, reply) or card.payload['each'], word_id=word, card_id=card.id, recorded_utc=now())
    now_film = Film(project)
    each = now_film.each(next(g for g in reversed(now_film.grants) if g.card == card.id and g.shot == shot))
    unit = '张' if card.payload['what'] == 'still' else '条'
    return f'可以，{shot if trial else ""}{"出视频" if unit == "条" else "出图"}，最多 {each} {unit}' + adopt(project, what, shot) + (_dead(project, what, shot) or _not_yet(project))


def adopt(project: Path, what: str = '', shot: str = '') -> str:
    """The ledger was put back from an older copy, and what a yes has paid for since lies in the job folders, unknown to it. Each of those is written
    down again under that yes, or the same yes would pay twice. Nothing to do otherwise: no job is older than its own grant."""
    film, found, number = Film(project), [], fm.number(project)
    known, mine = {s.job for s in film.shoots}, [g for g in film.grants if (what in ('', g.what)) and (shot in ('', g.shot))]
    for path in sorted(fm.JOBS.glob('*/plan.json')) if mine else ():
        plan, job = fm.recall(path), path.parent.name
        if job in known or not number or plan.get('film') != number or not plan.get('started_utc'):
            continue
        paid = [g for g in mine if (g.what, g.shot) == (plan.get('what'), plan.get('shot')) and g.at <= words.utc(plan['started_utc'])]
        if paid:
            put(project, 'shoots', grant_id=paid[-1].id, what=plan['what'], shot=plan['shot'], job=job, kind_class=plan.get('klass', ''), sheet_sha256=plan.get('sheet_sha256', ''),
                recipe_json=fm.dumps(plan.get('recipe', {})), started_utc=plan['started_utc'])
            settle(project, job, bool(_made(job)), _made(job), '' if _made(job) else '中途断了')
            found.append(job)
    return f'（账本换回过旧的：以前按这些额度做出来的 {len(found)} 个找回来了，算在里面）' if found else ''


def _dead(project: Path, what: str, shot: str) -> str:
    """A yes to the GPU that he has overruled since: he must not wait for pictures that will not come."""
    film = Film(project)
    newest = next((g for g in sorted(film.grants, key=lambda g: -g.id) if (g.what, g.shot) == (what, shot)), None)
    why = newest and film.withdrawn(newest)
    return f'（不过{why.replace("他", "你")}，那句在后面，所以这次不算）' if why else ''


def _not_yet(project: Path) -> str:
    """He may order what a film for others is not allowed yet. The number stands, and he hears at once that nothing will come."""
    found = rights.gaps(project)
    return f'（这支会给别人看，许可还没齐，现在出不了：{rights.for_him(found)}）' if found else ''


def _after_result(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    import cards
    shot, still = card.shots[0], card.kind == 'still'
    if reply.verdict in ('none', 'no'):
        return ('定妆' if still else '视频') + '都不要' + (f'：{reply.note}' if reply.note else '')
    item = card.item(reply.pick)
    if reply.verdict == 'fix':
        mended = _mended(film, item)
        left = [p for p in reply.parts if p not in mended]
        local = still and left and len(mended) < 2
        if local:
            put(project, 'grants', what='still', origin='repair', shot=shot, each_max=REPAIR_EACH, word_id=word, card_id=card.id,
                detail_json=fm.dumps({'parts': left, 'label': reply.pick}), recorded_utc=now())
        if not local:
            return f'{reply.pick} 要改：{reply.note}。' + ('这张已经修过了，越修越偏，不再修。先改单子，重出' if mended else '先改单子')
        one = f'一次只修得了一处：先修{left[0]}，最多 {REPAIR_EACH} 张。修好你挑一张，说“{"、".join(left[1:])}也修一下”，再修那处' if len(left) > 1 else f'只修{left[0]}，最多 {REPAIR_EACH} 张'
        return f'{reply.pick} 要改：{reply.note}。{one}'
    still or cards.rests(film, shot, item)
    cards.adopt(project, card, item, shot, film_text(project, word), word)
    return f'{"定妆" if still else "视频"}选 {reply.pick}' + (f'，带着写明的问题：{"；".join(item["flags"])}' if item['flags'] else '')


def _mended(film: Film, item: dict) -> list[str]:
    """The spots that were painted anew on the way to this picture."""
    out, init = [], item['base']
    while init:
        out.append(init['part'])
        init = next((s.recipe.get('init') for s in film.shoots if s.job == init['job']), None)
    return out


def _after_master(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    import cards
    if reply.verdict != 'yes':
        return '成片不行' + (f'，要改：{reply.note}' if reply.note else '')
    cards.adopt_master(project, card, film_text(project, word), word)
    return '成片可以交了'


def _after_drop(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    note(project, 'drop' if reply.verdict == 'yes' else 'keep', reply.shot, word)
    return '不拍了' if reply.verdict == 'yes' else '还要拍'


def _after_tools(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    everything = bool(fm.opens(card))
    if reply.verdict != 'yes':
        return '不放开：显卡关着，只收编号，定妆和视频照旧每次问你' if everything else '工具先不换'
    if card.payload['files'] != tool_files():
        raise Stop(f'做卡以后工具又变了，这张卡不算。重新 {"LMV.cmd show tools --open" if everything else retest()}')
    write_lock(project, card)
    return '9.0 全放开了：显卡能用，照平常那样说话就行，想整部交给我做就说一声。成片能不能交，下载、搬、删，还是等你回编号' if everything else '工具就用这一版'


def _after_who(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    """Who will see the film is his to say. Every program goes by this answer in the ledger; no file has a say in it."""
    import cards
    if reply.pick == 'release' and (no := cards.no_way_back(project)):
        raise Stop(no)
    return '这部片子只给你自己看' if reply.pick == 'internal' else '这部片子会给别人看'


def _after_hand(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    """His no on any hand card ends the hand-over that is in force: he has just been told that every step will be put to him."""
    import hand
    if reply.verdict == 'yes':
        return hand.agreed(project, card, word)
    if not film.agreed_hand:
        return '不代办，照旧每一步问你'
    note(project, 'unhand', '', word)
    return hand.OVER


def _after_rules(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    import house
    name, yes = card.payload['rule'], reply.verdict == 'yes'
    before = _costly() if name == 'hand' and not yes else []
    return house.RULES[name]['yes' if yes else 'no'] + (f'。{"、".join(before)} 的代办到此为止' if before else '')


def _costly() -> list[str]:
    """The films that are in the AI's hands with steps or a GPU budget that only the hand rule allows."""
    return [p.name for p in fm.films() if (h := Film(p).agreed_hand) and fm.spends(h['steps'], h['budget'])]


def _after_list(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    return f'清单上的 {len(card.payload["lines"])} 项可以动' if reply.verdict == 'yes' else '清单上的一样都不动'


def _after_carry(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    import hand
    return hand.carried(project, card, reply, word)


def _after_fix(project: Path, film: Film, card: Card, reply: Reply, word: int) -> str:
    """The yes itself brings nothing: book.py turns it into his word on the still card it is about, the same way a reading AI would report it."""
    return f'{card.payload["label"]} 修{card.payload["part"]}，可以' if reply.verdict == 'yes' else f'{card.payload["label"]} 不修'


_AFTER = {'gpu': _after_gpu, 'trial': _after_gpu, 'still': _after_result, 'clip': _after_result, 'master': _after_master, 'drop': _after_drop, 'tools': _after_tools,
          'who': _after_who, 'hand': _after_hand, 'rules': _after_rules, 'list': _after_list, 'carry': _after_carry, 'fix': _after_fix}


def take_back(project: Path, entry: dict, word: int) -> str:
    """He says one booked line was wrong: it and everything it brought are struck. Returns how things stand now."""
    made = {k: list(v) for k, v in (entry['detail'].get('made') or {}).items() if v}
    made['entries'] = [entry['id']]
    before, house = Film(project), fm.same(project, fm.HOUSE)
    stood, costly = set() if house else stands(project), _costly() if house else []
    twice = {int(p['value']) for p in rows(project, "SELECT id, value FROM policy WHERE key='same'") if p['id'] in made.get('policy', ())}
    for e in before.entries:  # he had said the very same thing before: what he takes back goes as often as he said it
        if twice & set((e['detail'].get('made') or {}).get('answers', ())):
            made['entries'].append(e['id'])
            for table, ids in e['detail']['made'].items():
                made.setdefault(table, []).extend(ids)
    note(project, 'struck', made, word)
    so, out = Film(project), []
    for a in (a for a in so.answers if a.id not in {b.id for b in before.answers}):  # he takes back the taking back
        out.append(f'{a.shot} {NAMES[a.card.kind]}又照你原来说的：'.strip() + ('选 ' + a.pick if a.verdict == 'pick' else '可以' if a.yes else '不行'))
    if again := sorted({g.shot for g in so.grants if so.spent(g) is None} - {g.shot for g in before.grants if before.spent(g) is None}):
        out.append(f'{"、".join(again)} 的额度又有了')
    for a in (a for a in before.answers if a.id in made.get('answers', ())):
        name, last = f'{a.shot} {NAMES[a.card.kind]}'.strip(), so.last(a.card.kind, a.shot)
        if a.card.kind == 'tools':  # an older version he agreed to says nothing about the files that lie there now
            out.append(f'{name}现在没有定：新文件已经换上，显卡先关着，要用再点一次头' + ('；一起放开的规矩也关了，只收编号' if fm.opens(a.card) and not fm.rule('read') else ''))
            continue
        if a.card.kind == 'rules':
            import house as rules
            out.append(rules.RULES[a.card.payload['rule']]['yes' if fm.rule(a.card.payload['rule']) else 'no'])
            out += [f'{"、".join(ended)} 的代办到此为止'] if (ended := [p for p in costly if p not in _costly()]) else []
            continue
        out.append(f'{name}还是{"你原来选的 " + last.pick if last.pick else "原来那版"}' if last and last.yes and last.id not in so.fallen else f'{name}现在没有定')
    shots = sorted({g.shot for g in before.grants if g.id in made.get('grants', ())})
    if shots:
        out.append(f'{"、".join(shots)} 的额度没有了')
    if entry['kind'] == '停':
        handed = so.agreed_hand is None and any(e['kind'] == '代办同意' and e['at'] < entry['at'] for e in so.entries)
        out.append(f'那次停不算，可是当时作废的额度{"和代办" if handed else ""}不会回来，要出图出视频我再问你' if entry['detail'].get('scope') else '那次停不算，哪部片子的额度都没动过')
    if entry['kind'] == '代办同意':
        out.append('代办不算了，照旧每一步问你')
    itself = {(a.card.kind, s) for a in before.answers if a.id in made.get('answers', ()) for s in ([a.shot] if a.shot else a.card.slots)}
    return f'那一笔不算了（“{entry["quote"][:40]}”）' + (f'。现在是：{"，".join(dict.fromkeys(out))}' if out else '') + ('' if house else fell(project, stood, itself))


def stands(project: Path) -> set[tuple[str, str]]:
    """Every step that has been agreed to and still holds: (kind, shot)."""
    film = Film(project)
    return {(k, s) for k in fm.STEPS for s in (film.shots if k in ('sheets', 'still', 'clip') else ('',)) if film.why(k, s) is None}


def fell(project: Path, before: set[tuple[str, str]], but: set[tuple[str, str]]) -> str:
    """What no longer holds because of what he has just said, `but` for the thing itself: he hears it with the receipt, not when the work is already going on."""
    gone, there, out = before - stands(project) - but, ('', *Film(project).shots), []
    for kind in fm.STEPS:
        shots = sorted(s for k, s in gone if k == kind and s in there)  # of a shot he has just given up nothing is owed to him
        if shots:
            out.append(NAMES[kind] if shots == [''] else f'{f"{len(shots)} 镜" if len(shots) > 3 else "、".join(shots)} 的{NAMES[kind][1:]}')
    return f'。跟着不算数、要重新给你看的：{"、".join(out)}' if out else ''


def mirror(project: Path) -> None:
    """Write down which earlier yeses fell with his new word, and keep the old approvals table telling the same story."""
    with state_db.transaction(project):
        newest = (rows(project, 'SELECT id FROM user_words ORDER BY said_utc DESC, id DESC LIMIT 1') or [{'id': None}])[0]['id']
        if newest is None:
            return
        while falls := Film(project).falls():
            for said, why in falls:
                note(project, 'fell', {'answer': said.id, 'why': why, 'word': newest})
        film = Film(project)
        # What stands is a file on a card. Saying the same yes twice is not taking it back.
        standing: dict[tuple[int, str], set[str]] = {}
        for c in film.cards:
            for s in c.slots:
                if (a := film.last(c.kind, s)) and a.card.id == c.id and a.yes and a.id not in film.fallen:
                    standing[c.id, s] = set(c.item(a.pick)['shas']) if a.pick and c.items else {*c.payload.get('shas', []), c.payload.get('bind', {}).get(s, {}).get('key')}
        every = state_db.evaluate_approvals(project)['by_id']
        latest: dict[tuple[int, str], str] = {}
        for link in rows(project, 'SELECT * FROM approval_words ORDER BY approval_id'):
            old = every.get(link['approval_id'])
            if old is None or old['kind'] == 'revoke':
                continue
            slot = (link['card_id'], '' if old['shot'] in (None, 'MASTER') else old['shot'])
            there = standing.get(slot, set())
            ends = link['word_id'] in film.unsaid or link['card_id'] is not None and old['output_sha256'] not in there
            if ends and old['effective_status'] in ('active', 'unverified'):
                state_db.revoke(project, old['id'], film_text(project, newest), state_db.AI_REVIEWER if old.get('recorded_by') == state_db.AI_REVIEWER else 'user', word_id=newest)
            if link['card_id'] is not None and old['kind'] == 'approval':
                latest[slot] = 'revoked' if ends else old['effective_status']
        for (card, shot), state in latest.items():
            if state == 'revoked' and (card, shot) in standing:  # he took his no back: the yes before it counts again, here too
                _approve_again(project, film, next(c for c in film.cards if c.id == card), shot)


def _approve_again(project: Path, film: Film, card: Card, shot: str) -> None:
    import cards
    said = film.last(card.kind, shot)
    if said.id < 0:
        # An old delegated choice never comes back as a human approval.
        return
    quote = film_text(project, said.word)
    if card.kind in ('still', 'clip'):
        cards.adopt(project, card, card.item(said.pick), shot, quote, said.word)
    elif card.kind == 'master':
        cards.adopt_master(project, card, quote, said.word)
    else:
        state_db.record_approval(project, gate=str(GATES[card.kind]), scope=f'{card.code} {shot or NAMES[card.kind]}', quote=quote, shot=shot or None,
                                 recorded_by='user', output_sha256=card.bind(shot)['key'], word_id=said.word, card_id=card.id)


# ---------------------------------------------------------------- GPU time

@dataclass(frozen=True)
class Repair:
    """One spot of a chosen candidate, drawn again inside a box."""
    card: int
    part: str
    crop: tuple[int, int, int, int]  # what the engine works on, in the shape of the picture
    strength: float = 0.45
    mark: tuple[int, int, int, int] | None = None  # the box somebody drew; nothing outside it may change


@dataclass(frozen=True)
class Ticket:
    project: Path
    grant: int
    what: str
    shot: str
    klass: str
    sheet: str
    left: int
    recipe: dict
    repair: Repair | None = None


def house_rules(project: Path) -> None:
    """What everything that touches the GPU must pass, with or without a grant: stills, clips, trials, 3D, mattes, previews."""
    stop_unless(state_db.is_strict(project), '测试区的项目永远拿不到显卡')
    hear(project)
    check_lock()
    _going(project)


def _going(project: Path) -> None:
    """He has not called a stop, he has been told what was booked, and no word of his waits to be dealt with."""
    import book
    film = Film(project)
    stop_unless(not (said := film.halted()), f'他说了“{said}”，先停着。等他自己开口')
    if owed := book.untold(project):
        raise Stop(f'有话还没转给他：{owed[0]}。先跑 LMV.cmd next，把它说要转的几句原样发给他')
    if shut := book.shut():
        raise Stop(_shut(shut))
    if said := book.unclear():
        raise Stop(f'{_unclear(said)}。等他再说一句，再跑同一条命令')
    if left := book.pending(project):
        raise Stop(f'他有 {len(left)} 条话还没处置（{left[0]["handle"]}）。先跑 LMV.cmd next，照它说的记')
    if missed := book.news(project):
        raise Stop(f'{missed[0]}（先跑 LMV.cmd next，看完、回了他，再来）')


def _unclear(said: str) -> str:
    return f'他那句“{said}”听着像要停，没记成停：正在跑的已经停下，显卡和交付等他再说一句才动'


def _shut(logs: list[str]) -> str:
    return f'有 {len(logs)} 份对话记录现在读不了（{"、".join(logs[:3])}），别的程序占着。他可能在里面喊过停，读到以前显卡不开。等几秒，再跑同一条命令'


def stop_heard(job: Path | Ticket, every: float = 5) -> Callable[[], bool | str]:
    """For an engine that runs for minutes: listens all the while. True goes on; a sentence is why it has to end now."""
    project, ticket = (job.project, job) if isinstance(job, Ticket) else (job, None)
    first, start = _utc(), time.monotonic()
    last, failed = start, 0

    def listen() -> bool | str:
        import book
        nonlocal last, failed
        if time.monotonic() - last < every:
            return True
        last = time.monotonic()
        begun = min(first, _utc() - datetime.timedelta(seconds=last - start))  # the clock may have been put back meanwhile, and his stop carries its hour
        try:
            hear(project)
            why, shut = _over(project, ticket, begun), book.shut()
            failed = failed + 1 if shut else 0  # what can be read has been heard; the log that somebody else holds is waited for, not for ever
            why = why or (f'有对话记录连着 {failed} 次读不了（{"、".join(shut[:3])}），不知道他有没有喊停' if failed >= PATIENCE else '')
        except Exception as exc:  # noqa: BLE001 - a log is being written or the ledger is busy: his word itself can still be read
            failed += 1
            why = _shouted(begun - datetime.timedelta(minutes=1)) or (f'账本连着 {failed} 次用不了（{exc}），不知道他有没有喊停' if failed >= PATIENCE else '')
        return f'{why}，正在跑的这一个已经停掉' if why else True
    return listen


def _over(project: Path, ticket: Ticket | None, begun: datetime.datetime | None = None) -> str:
    """Why a run that has begun must not go on; '' while it may. A stop said anywhere ends the run that is going, whichever film it is for."""
    import book
    import house
    film = Film(project)
    if said := film.halted():
        return f'他说了“{said}”'
    if begun is not None and (said := book.stopped_since(begun, unread=True)):
        return f'他说了“{said}”'
    if begun is not None and (why := house.halted_since(begun)):
        return f'你自己叫停了（{why}）'
    if ticket is None:
        return ''
    if why := next((film.withdrawn(g) for g in film.grants if g.id == ticket.grant), None):
        return why
    if ticket.what in PICKED and ticket.shot not in film.shots:
        return f'他说 {ticket.shot} 不拍了'
    if ticket.what == 'video' and ((still := film.pick('still', ticket.shot)) is None or still['shas'][0] != ticket.recipe.get('photo')):
        return f'{ticket.shot} 的定妆他改选了，这条做出来也不能用'
    return ''


def _shouted(since: datetime.datetime) -> str:
    """A stop he has typed while the ledger could not be written. No understanding in it: the whole message is one stop word."""
    try:
        said = [m.text for m in words.messages(since, root=fm.ROOT, missed=[]) if m.broken or words.bare_stop(m.text)]
    except (OSError, ValueError):
        return ''
    return f'他说了“{said[-1][:30]}”' if said else ''


def authorize(project: Path, what: str, shot: str, *, repair: Repair | None = None) -> Ticket:
    """Every check between an idea and the GPU. `what`: still, video, trial-still, trial-video."""
    import hand
    house_rules(project)
    sweep(project)
    hand.fund(project, what, shot, repair)
    return _clear(Film(project), what, shot, repair)


def _clear(film: Film, what: str, shot: str, repair: Repair | None) -> Ticket:
    grant = film.usable(what, shot, repair.card if repair else None)
    if what.startswith('trial-'):
        stop_unless(grant, f'试拍也要他先说可以：LMV.cmd show trial {what[6:]} --why "想弄清什么"')
        return Ticket(film.project, grant.id, what, shot, 'trial', '', film.left(grant), {})
    kind = PICKED[what]
    if repair:
        last = film.last('still', shot)
        stop_unless(what == 'still' and last and last.verdict == 'fix' and last.card.id == repair.card, f'{shot} 他最后一句不是要修 K{repair.card} 上的图')
    reason = film.may(what, shot, named=bool(repair))
    stop_unless(not reason, reason or '')
    unseen = [s for s in film.unseen(what, shot) if grant is None or s.grant != grant.id]
    stop_unless(not unseen, f'{shot} 有 {len(unseen)} 个结果他还没看过，先给他看：LMV.cmd show {kind} {shot} --notes 笔记.json')
    if grant is None:
        spent = next((r for g in reversed(film.grants) if g.what == what and g.shot == shot and (r := film.spent(g))), '')
        raise Stop(f'{shot} 没有可用的额度' + (f'（上一份{spent}）' if spent else '') + (f'。先问他：LMV.cmd show gpu {what} {shot}' if not repair else ''))
    sheet, b = fm._sheet(), film.bundle(shot)
    recipe = _repair_recipe(film, grant, shot, repair) if repair else film.recipe(what, shot)
    return Ticket(film.project, grant.id, what, shot, (sheet.still_class if what == 'still' else sheet.clip_class)(b), digest(b.shas), film.left(grant), recipe, repair)


def _repair_recipe(film: Film, grant: fm.Grant, shot: str, repair: Repair) -> dict:
    card = next(c for c in film.cards if c.id == repair.card)
    item = card.item(grant.detail['label'])
    stop_unless(repair.part in grant.detail['parts'], f'他说的是修{"、".join(grant.detail["parts"])}，不是{repair.part}')
    stop_unless(0.1 <= repair.strength <= 0.5, '修补强度在 0.1 到 0.5 之间，再高就是重画')
    made = fm.read_json(fm.JOBS / item['job'] / 'result.json', '那张图的出图记录')
    x, y, w, h = repair.mark or repair.crop  # the crop around it is wider: the engine has to see where it paints
    stop_unless(w * h <= made['width'] * made['height'] / 4, '框最多占画面四分之一，不能拿修补当整张重画')
    part, group = PART_EN[repair.part]
    look = (film.bundle(shot).look.get('en') or {}).get(group, '') if group else ''
    recipe = film.recipe('still', shot)
    lead = fm._sheet().trigger()
    recipe['prompt'] = (f'{lead}a tight crop of {part} from the same photograph, same viewpoint, same light, same colour. '
                        f'{look} Natural anatomy, real skin and fabric texture, sharp focus.').replace('  ', ' ')
    recipe['control'] = None
    # Only pictures that show this very part: the face for the head, none for the rest. The prompt speaks of exactly those.
    faces = {r['sha256'] for r in film.refs.values() if r['role'] == 'face'} if repair.part in HEAD else set()
    recipe['refs'] = [r for r in recipe['refs'] if r['sha256'] in faces][:1]
    if recipe['refs']:
        recipe['prompt'] = lead + 'exactly the same woman as in image 1, ' + recipe['prompt'].removeprefix(lead)
    recipe['init'] = {'job': item['job'], 'sha256': item['shas'][0], 'crop': list(repair.crop), 'mark': list(repair.mark or repair.crop), 'strength': repair.strength, 'part': repair.part}
    return recipe


def real_work(shas: Iterable[str]) -> list[str]:
    """Jobs these files came from. The test area may play with made-up files only: production clips there would dodge every question."""
    want = set(shas)
    out = []
    for path in fm.JOBS.glob('*/result.json'):
        done = fm.recall(path)
        if want & {done.get(k) for k in ('sha256', 'raw_sha256', 'final_sha256')}:
            out.append(path.parent.name)
    return out


def spend(ticket: Ticket, job: str, recipe: dict) -> None:
    """Called by lmv.launch with the GPU lock held, right before the engine starts. The queue may have been long, so all of it is checked again."""
    stop_unless(isinstance(ticket, Ticket), '没有额度，不能动显卡')
    house_rules(ticket.project)
    with state_db.transaction(ticket.project):
        fresh = _clear(Film(ticket.project), ticket.what, ticket.shot, ticket.repair)
        trial = ticket.what.startswith('trial-')
        stop_unless(trial or digest(fresh.recipe) == digest(recipe), f'{ticket.shot} 要跑的内容和他点过头的单子对不上')
        film = Film(ticket.project)
        put(ticket.project, 'shoots', grant_id=fresh.grant, what=ticket.what, shot=ticket.shot, job=job, kind_class=fresh.klass,
            sheet_sha256=fresh.sheet, recipe_json=fm.dumps(dict(recipe, recipe_sha='' if trial else _made_to(film, ticket, recipe))), started_utc=now())


def receipt(ticket: Ticket, job: str) -> dict:
    """What the job folder keeps of all this: with it the ledger can be written again, should an older copy of it be put back."""
    return {'film': fm.number(ticket.project), 'what': ticket.what, 'shot': ticket.shot, 'klass': ticket.klass, 'sheet_sha256': ticket.sheet, 'grant': ticket.grant,
            'recipe': next(s.recipe for s in Film(ticket.project).shoots if s.job == job)}


def _made_to(film: Film, ticket: Ticket, recipe: dict) -> str:
    """The sheet a result answers to, as a fingerprint. Mending one spot does not bring the rest of a picture up to a newer sheet."""
    if first := recipe.get('init'):
        return next((s.recipe.get('recipe_sha', '') for s in film.shoots if s.job == first['job']), '')
    return recipe_sha(film.recipe(ticket.what, ticket.shot))


def _stem(project: Path) -> str:
    """Job names are plain letters. A name that lost letters gets a number of its own, so that two films never share one."""
    plain = re.sub(r'[^A-Za-z0-9-]', '', project.name)[:24]
    if plain != project.name:
        plain = f'{plain[:16]}{digest(project.name)[:6]}'
    return plain if plain[:1].isalpha() else 'P' + plain


@contextmanager
def reserve(project: Path, shot: str, what: str) -> Iterator[str]:
    """A job name nobody else has, locked by this process for as long as it lives. The lock is how others know the job is running."""
    stop_unless(state_db.is_strict(project), '测试区的项目不能占用正式作业名')
    folder = fm.JOBS / '.live'
    folder.mkdir(parents=True, exist_ok=True)
    for n in range(1, 10000):
        job = f'{_stem(project)}_{shot}_{"p" if what == "still" else "v"}{n:02d}'
        if (fm.JOBS / job).exists():
            continue
        try:
            fd = os.open(folder / job, os.O_CREAT | os.O_EXCL | os.O_RDWR)
        except FileExistsError:
            continue
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            yield job
        finally:
            _let_go(project, job, fd)
        return


@contextmanager
def claimed(project: Path, job: str) -> Iterator[None]:
    """The same lock and book-keeping for a technical trial, whose name the caller chose."""
    stop_unless(state_db.is_strict(project), '测试区的项目不能占用正式作业名')
    folder = fm.JOBS / '.live'
    folder.mkdir(parents=True, exist_ok=True)
    stop_unless(re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', job) and not re.search(r'_[pv]\d\d+$', job), f'试拍的作业名用英文字母和数字，别用 _p01、_v01 结尾：{job}')
    try:
        fd = os.open(folder / job, os.O_CREAT | os.O_EXCL | os.O_RDWR)
    except FileExistsError:
        raise Stop(f'作业名用过了：{job}') from None
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        with booked(project, job):
            yield
    finally:
        _let_go(project, job, fd)


def _let_go(project: Path, job: str, fd: int) -> None:
    """A name that never reached the engine is free again: a refusal costs nothing."""
    os.close(fd)
    if not (fm.JOBS / job).exists() and not rows(project, 'SELECT 1 FROM shoots WHERE job=?', job):
        with suppress(PermissionError):
            (fm.JOBS / '.live' / job).unlink(missing_ok=True)


def alive(job: str) -> bool:
    try:
        fd = os.open(fm.JOBS / '.live' / job, os.O_RDWR)
    except FileNotFoundError:
        return False
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def settle(project: Path, job: str, ok: bool, made: str | None = None, why: str = '') -> None:
    with state_db.transaction(project):
        row = rows(project, 'SELECT s.id FROM shoots s LEFT JOIN shoot_ends e ON e.shoot_id=s.id WHERE s.job=? AND e.shoot_id IS NULL', job)
        if row:
            put(project, 'shoot_ends', shoot_id=row[0]['id'], ok=int(ok), sha256=made, note=why[:300], ended_utc=now())


def _made(job: str) -> str | None:
    """The fingerprint of what a job made, when all of it is really there: a power cut can leave a record without its picture."""
    folder = fm.JOBS / job
    done = fm.recall(folder / 'result.json')
    want = {'portrait.png': done.get('sha256')} if done.get('sha256') else {'candidate.mp4': done.get('raw_sha256'), 'master.mp4': done.get('final_sha256')}
    whole = all(s and (folder / f).is_file() and sha(folder / f) == s for f, s in want.items())
    return next(iter(want.values())) if whole else None


@contextmanager
def booked(project: Path, job: str) -> Iterator[None]:
    """Close the shoot whatever happens to it. A run that never reached the engine leaves no row and costs nothing."""
    try:
        yield
    except BaseException as exc:
        settle(project, job, False, why=str(exc))
        raise
    settle(project, job, True, _made(job))


def sweep(project: Path) -> None:
    """Put right what a crash or a power cut left behind. The files tell how far each job got."""
    film = Film(project)
    for s in film.shoots:
        if s.ok is None and not alive(s.job):
            settle(project, s.job, bool(_made(s.job)), _made(s.job), '' if _made(s.job) else '中途断了')
    film = Film(project)
    shown = {i['job'] for c in film.cards for i in c.items} - {i['job'] for c in film.waiting() for i in c.items}
    for s in film.shoots:  # those he has still to choose from; what he chose is looked after by _mend
        if s.job in film.broken and _made(s.job) == s.sha:
            note(project, 'whole', s.job)  # the very same file is back
        elif s.ok and s.job not in shown:
            if _made(s.job) is None:
                note(project, 'broken', s.job)
            elif state_db.get_artifact(project, _made(s.job)) is None:
                _file(project, s)
    film = Film(project)
    for c in film.waiting():
        if c.items and all(i['job'] in film.broken for i in c.items):
            note(project, 'void-card', str(c.id))
    _mend(film)


def _file(project: Path, shoot: fm.Shoot) -> None:
    """Put a finished picture or clip on record once more: the power went between making it and filing it."""
    import lmv
    folder, trial = fm.JOBS / shoot.job, shoot.what.startswith('trial-')
    done, still = fm.recall(folder / 'result.json'), shoot.what.endswith('still')
    for name, digest_ in ((('portrait.png', done['sha256']),) if still else (('candidate.mp4', done['raw_sha256']), ('master.mp4', done['final_sha256']))):
        lmv._register_job_lineage(project, folder, folder / name, digest_, kind='still' if still else 'clip', is_trial=trial)


def _mend(film: Film) -> None:
    """A chosen file that broke in the job folder comes back from the copy kept in the film, when that is still the very same file."""
    for kind in ('still', 'clip'):
        for shot in film.shots:
            item = film.pick(kind, shot)
            for file, digest_ in fm.files_of(item) if item else ():
                if file.is_file() and sha(file) == digest_:
                    continue
                kept = next((p for p in (film.project / 'shots' / shot).glob(f'*/*{file.suffix}') if sha(p) == digest_), None)
                if kept:
                    file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(kept, file)
                    print(f'{shot} 选定的{file.name}变过或者不见了，已经用留底放回他选的那一份（指纹一样）')


def need(project: Path, step: str) -> Film:
    """For the cut, the master and the delivery: go on only when the step stands."""
    stop_unless(state_db.is_strict(project), '测试区的东西不能当正片')
    hear(project)
    _going(project)
    film = Film(project)
    block = film.why(step)
    stop_unless(block is None, block.text if block else '')
    return film


# ---------------------------------------------------------------- what now

IDLE = {
    'gpu': '不出。别的活照常做。', 'trial': '不试拍。', 'still': '这一镜停在这里，别的镜照常做。', 'clip': '这一镜停在这里，别的镜照常做。', 'master': '不交付，片子放着。',
    'hand': '不代办，照旧每一步问你。', 'rules': '照现在的规矩办。', 'tools': '显卡不开，不用显卡的活照常。', 'list': '清单上的一样都不动。', 'who': '片子不开工。',
    'carry': '以前点过的头都不算，从头一步一步问你。', 'drop': '照旧拍。', 'fix': '不修，这张图照原样留着。',
}


def card_text(film: Film, card: Card) -> str:
    """The lines of a card that go to the user word for word, as the very end of a message: which card of which film, what he decides,
    which number to answer with, what happens without an answer, where to look. A step he left to the AI is shown to him, not asked."""
    where = '全机' if fm.same(film.project, fm.HOUSE) else film.project.name
    head = ' · '.join(x for x in (card.token, where, card.title) if x)
    if card.payload.get('handed'):
        no = next(o for o in card.payload['options'] if o['verdict'] in ('no', 'none'))
        return '\n'.join([f'〔{head}〕', f'给你看：{card.question}', f'不用回。觉得不对随时说，或者回 {no["n"]}：{no["text"]}。', f'看这里：{card.board}', f'〔{card.token} 完〕'])
    options = '　'.join(f'回 {o["n"]}：{o["text"]}' for o in card.payload['options'])
    return '\n'.join([f'〔{head}〕', f'要你定：{card.question}', options, f'不回：{IDLE.get(card.kind, "这一步停着，后面的先不做。")}', f'看这里：{card.board}', f'〔{card.token} 完〕'])


def options(kind: str, payload: dict) -> list[dict]:
    """What he may answer with a number: [{n, text, verdict, pick}]. The text is what counts when he types it instead of the number."""
    if kind in ('still', 'clip'):
        one = len(payload['items']) == 1  # then the card asks “可以吗？”
        picks = [{'text': '可以' if one else f'选 {i["label"]}', 'verdict': 'pick', 'pick': i['label']} for i in payload['items']]
        out = picks + [{'text': '不行' if one else '都不要', 'verdict': 'none', 'pick': ''}]
    elif kind in ('gpu', 'trial'):
        out = [{'text': '可以', 'verdict': 'yes', 'pick': ''}, {'text': '先不出' if kind == 'gpu' else '不试', 'verdict': 'no', 'pick': ''}]
    elif kind == 'who':
        out = [{'text': '只给我自己看', 'verdict': 'yes', 'pick': 'internal'}, {'text': '会给别人看', 'verdict': 'yes', 'pick': 'release'}]
    elif kind == 'drop':
        out = [{'text': '不拍了', 'verdict': 'yes', 'pick': ''}, {'text': '还要拍', 'verdict': 'no', 'pick': ''}]
    elif kind == 'fix':
        out = [{'text': '可以', 'verdict': 'yes', 'pick': ''}, {'text': '不修', 'verdict': 'no', 'pick': ''}]
    elif kind == 'rules':
        out = [{'text': '认', 'verdict': 'yes', 'pick': ''}, {'text': '不认', 'verdict': 'no', 'pick': ''}]
    else:
        out = [{'text': '可以', 'verdict': 'yes', 'pick': ''}, {'text': '不行', 'verdict': 'no', 'pick': ''}]
    return [dict(o, n=n) for n, o in enumerate(out, 1)]


def _relayed(pairs: list[tuple[datetime.datetime, str | tuple[str, ...]]]) -> list[datetime.datetime | None]:
    """For every (since when, line): when was the user shown this line? None: not yet. A line given in pieces has been shown when one text of the AI holds all of them."""
    if not pairs:
        return []
    pieces = [(at, (line,) if isinstance(line, str) else line) for at, line in pairs]
    texts = [(stamp, words.squash(text)) for stamp, _, text in words.shown(min(at for at, _ in pieces), root=fm.ROOT, wanted=[line[-1] for _, line in pieces])]
    return [next((stamp for stamp, text in texts if stamp >= at and all(words.squash(p) in text for p in line)), None) for at, line in pieces]


def _news(project: Path) -> list[str]:
    """What the agent has to know about the films as a whole: copies, and films that cannot be read."""
    out = [f'{copy.name} 是 {real.name} 的副本，不当另一部片子。要做就到 {real.name} 里做' for copy, real in fm.census()[1].items()]
    return out + [f'另一部 {p.name} 的账本{bad}，这次没读它。告诉他' for p, bad in fm.unreadable().items() if not fm.same(p, project)]


def next_step(project: Path) -> list[str]:
    """Where the film stands, in words, and as the last line the one thing to do now."""
    import book
    import house as rules
    hear(project)
    missed, house = book.news(project, take=True), fm.same(project, fm.HOUSE)
    if not house:
        sweep(project)
        mirror(project)
    film = Film(project)
    out = ['全机的账：规矩、工具、清单，和不属于哪部片子的话'] if house else [book.line(project), f'过了的：{"、".join(_done(film)) or "还没有"}']
    out += [f'项目夹改过名或者搬过（原来在 {h}），账跟着走' for h in film.homes[-1:]] + _news(project)
    if not house:
        import piece
        out += [f'片子用的那一段歌对不上了：{why}' for why in [piece.verify(project)] if why]
    told = [f'{TELL}{line}' for line in book.untold(project)]
    out += told + missed + ([_shut(shut)] if (shut := book.shut()) else []) + book.pending_lines(project) + _asked_hand(film, house)
    if said := film.halted():
        out.append(f'先停着：他说过“{said}”。等他自己开口。这时候只能写单子、做卡，不能动显卡，不剪不交')
    if not house:
        out += _put_back(film) + _owed(film) + _remarks(film) + _holes(film) + _lacks(film) + _left_behind(film) + _two_answers(film)
    if offer := rules.offer():
        out.append(offer)
    waiting = [c for c in film.waiting() if not altered(c)]
    behind = waiting[:1] if told and all(c.id in film.sent for c in waiting) else []  # what he is told now stands after the card he was sent: the card goes out once more, behind it
    for c in waiting:
        out.append(f'{"这张卡还在等他回，要再发一次：" if c.id in film.resend or c in behind else "还没发给他，先发" if c.id not in film.sent else "等他回"} {c.code}（{c.title}）：{c.question}')
    shown = [c for c in _handed(film) if not altered(c)]
    if unsent := [c for c in [*waiting, *shown] if c.id not in film.sent] or behind:
        first = unsent[0]
        how = '，不用等他回，发完再跑 next' if first in shown else '。他刚才说的话你照常回答，写在卡的前面' if first.id in film.resend else '。要转给他的那几句写在卡的前面' if told else ''
        return out + [f'把两条线中间的几行放在你这条消息的最后，一字不改发给他{how}：\n---\n{card_text(film, first)}\n---']
    if said := book.unclear():
        return out + [f'{_unclear(said)}。把“没记上”那句转给他，停下来等他']
    busy = [c for c in waiting if c.kind not in ('still', 'clip')]
    job = None if house else next((text for makes, text in _work(film) if not (makes and busy)), None)
    if job:
        return out + [job]
    if house:
        going = [p.name for p in at_work()]
        films = f'在做的片子：{"、".join(going)}。做哪部，命令后面写 --project 名字' if going else '还没有在做的片子。开一部：LMV.cmd next --project 新名字'
        return out + ([f'等他回 {"、".join(c.code for c in waiting)}。{films}'] if waiting else [f'全机的账上没有等着的事。{films}'])
    return out + ([f'没有别的可做，停下来等他回 {"、".join(c.code for c in waiting)}'] if waiting else [_stuck(film)])


def _asked_hand(film: Film, house: bool) -> list[str]:
    """He said he wants to leave the film to the AI, and no hand card has been made since. The wish alone hands nothing over: said at every `next` until the card exists."""
    asked = next((e for e in reversed(film.entries) if e['kind'] == '代办请求'), None)
    if asked is None or any(e['kind'] in ('停', '收回') and e['at'] > asked['at'] for e in film.entries) or not house and (film.agreed_hand or film.delivered):
        return []
    books = [Film(p) for p in fm.films()] if house else [film]
    if any(c.kind == 'hand' and words.utc(c.made) > asked['at'] for b in books for c in b.cards):
        return []
    import hand
    budget = hand.how_much()
    where = '先弄清他说的是哪部片子（说不清就问他），再做代办卡：LMV.cmd show hand --project 片子名' if house else f'做代办卡给他点头：LMV.cmd show hand --project {film.project.name}'
    return [f'他说过想交给你做（{asked["token"]}），代办卡还没做，现在每一步照旧问他。{where} --steps 交给你的几步{budget}']


def leftovers(film: Film) -> tuple[list[Path], dict[Path, str]]:
    """What a power cut left behind: (delivery files of the film he agreed to, whole and only not written down yet; {files that are of no use: why}).
    Each file is judged by the film it was made from, which its own note names."""
    begun = [Path(json.loads(p['value'])['half']) for p in film.policy if p['key'] == 'delivering']
    if not begun:
        return [], {}
    import deliver
    agreed = film.last('master').card.payload['shas'][0] if film.last('master') and film.why('master') is None else ''
    whole = deliver.unbooked(film.project)
    useless = {Path(n['out']): '断电前压好的，可是那一版他没点头' for n in whole if n['master'] != agreed}
    useless |= {p: '出到一半断电，放不了' for p in begun if p.is_file() and not job_proc.is_pid_alive(int(p.stem.rsplit('.', 1)[-1]))}
    return [Path(n['out']) for n in whole if n['master'] == agreed], useless


def _left_behind(film: Film) -> list[str]:
    """No question to him here: it would come back at every `next`. What goes is decided on the list of `clean`, like everything else."""
    owed, useless = leftovers(film)
    out = [f'断电前已经放进交付文件夹、还没记账：{p}。同一条 deliver 命令再跑一次就记上' for p in owed]
    return out + ([f'断电留下的，没用了，不算交付：{"、".join(map(str, useless))}。先放着，不用问他；要清理的时候 LMV.cmd clean --plan 会列出来'] if useless else [])


def _two_answers(film: Film) -> list[str]:
    """The film's own page still says who will see it, as in 8.0, and says it differently: what he answered counts, and he is not asked again for a line in a file."""
    told = fm.recall(film.project / 'plan' / 'intent.json').get('license_tier')
    says = {'internal': '只给自己看', 'release': '会给别人看'}
    return [f'plan\\intent.json 里的 license_tier 写着{says.get(told, told)}，和他回的不一样：以他回的“{says[film.who]}”为准。那一行没有用了，删掉它'] if film.who and told and told != film.who else []


def _lacks(film: Film) -> list[str]:
    """What a film for others still lacks, repeated for as long as it is so: the work goes on for days before it stops there."""
    if film.delivered or film.tier != 'release' or film.why('song'):
        return []
    found = rights.gaps(film.project, () if not film.shots or any(film.why('clip', s) for s in film.reel) else None)
    if not found:
        rights.open_up(film.project)
    return [f'这支会给别人看，许可还没齐，补齐以前不动显卡、不交付：{"。".join(filter(None, (rights.for_you(found), rights.way_out(found))))}。他还没听过就告诉他'] if found else []


HOLES = '歌里还有'


def _holes(film: Film) -> list[str]:
    """Stretches of the song without a shot, as soon as the sheets are agreed: a spare can still be shot with the rest."""
    if film.delivered or film.why('cut') is None or not film.shots or any(film.why('sheets', s) for s in film.shots):
        return []
    sheet = fm._sheet()
    gaps = sheet.gaps(film.project, film.reel, [s for s in sheet.shot_ids(film.project) if film.dropped(s)])
    more = f'；还有 {len(gaps) - 3} 处' if len(gaps) > 3 else ''
    return [f'{HOLES} {len(gaps)} 处没有镜头，剪之前要补上：{"；".join(gaps[:3])}{more}'] if gaps else []


def _handed(film: Film) -> list[Card]:
    """Cards of steps he left to the AI: the newest of each is sent to him, and nobody waits for an answer."""
    newest = {(c.kind, s): c for c in film.cards if c.payload.get('handed') and c.id not in film.void for s in c.slots}
    return list({c.id: c for (kind, s), c in newest.items() if film.handed(kind, s)}.values())


def _owed(film: Film) -> list[str]:
    """What he wants changed and has not been shown again since. Other work may come first, but his wish stays in sight."""
    out = []
    for kind in fm.STEPS:
        for s in film.shots if kind in ('sheets', 'still', 'clip') else ('',):
            last = film.last(kind, s)
            if last and not last.yes and last.note and not any(c.kind == kind and s in c.slots and c.id > last.card.id for c in film.cards):
                out.append(f'{f"{s} 的" if s else ""}{NAMES[kind][1:] if kind in GATES else NAMES[kind]}，他说“{last.note}”')
    return [f'还欠他 {len(out)} 处：{"；".join(dict.fromkeys(out))}'] if out else []


def _remarks(film: Film, count: int = 5) -> list[str]:
    """His orders and remarks of late. The program does nothing about them, and whoever takes the film over would not know of them."""
    if film.delivered:
        return []
    ended = max((e['at'] for e in film.entries if e['kind'] == '收回' and e['detail'].get('back') == '吩咐'), default=None)
    idle = lambda e: e['kind'] in ('吩咐', '意见') or e['kind'] == '收回' and 'card' in e['detail'] and not e['detail'].get('shots')  # that one had nothing to take back
    said = [e for e in film.entries if idle(e) and (ended is None or e['at'] > ended)][-count:]
    return [f'他最近的吩咐和意见（新的在后，办完的不用再提）：{"；".join(dict.fromkeys(f"“{words.clean(e["quote"])[:60]}”" for e in said))}'] if said else []


def _put_back(film: Film) -> list[str]:
    """The ledger was replaced by an older one. Said until the work has gone on: what the older one does not know has to be asked again."""
    last = film.last_policy('older')
    if last is None or any(words.utc(c.made) > last['at'] for c in film.cards):
        return []
    return [f'这部片子的账本换回过旧的，{last["value"]}。告诉他：那以后点过的头，账上没有的要重新问；他说过的停和不要，对话记录里还有的已经重新读过，读不到的请他再说一遍']


def aimed(project: Path, text: str) -> str:
    """With several films under way a command must say which one it is for."""
    if len(at_work()) < 2 or fm.same(project, fm.HOUSE):
        return text
    return re.sub(r'(LMV\.cmd (?:next|show|decide|still|video|trial \w+|song|piece|audit|deliver|post|handoff))\b(?![^\n]*--project)', rf'\1 --project {project.name}', text)


def at_work() -> list[Path]:
    """Films not finished yet: after his yes to the master the delivery is still to be made."""
    return [f.project for f in map(Film, fm.films()) if not f.delivered]


def where(project: Path) -> dict:
    """The film's state as the ledger has it, for the hand-over: free text of an agent is never proof of what the user said."""
    if not (project / 'state.db').is_file() or not state_db.has_table(project, 'entries'):
        return {'passed': [], 'waiting': []}
    film = Film(project)
    return {'passed': _done(film), 'waiting': [f'{c.code} {c.title}' for c in film.waiting()], 'halted': film.halted() or ''}


def _done(film: Film) -> list[str]:
    out = [NAMES[k] for k in ('song', 'idea', 'animatic') if film.why(k) is None]
    for kind in ('sheets', 'still', 'clip'):
        shots = film.reel if kind == 'clip' else film.shots
        n = sum(film.why(kind, s) is None for s in shots)
        out += [f'{NAMES[kind]} {n}/{len(shots)} 镜'] if n else []
    return out + [NAMES[k] for k in ('sample', 'cut', 'fx', 'master') if film.last(k) and film.why(k) is None]


def _stuck(film: Film) -> str:
    if said := film.halted():
        return f'停下来，等他自己开口（他说过“{said}”）'
    covers = [s for s in film.shots if s not in film.reel and film.why('still', s) is None and fm._sheet().use(film.bundle(s)) == '封面']
    along = f'。封面 {"、".join(covers)} 他选过了，一起交' if covers else ''
    if film.delivered:
        there = '交付文件出好了' if Path(film.delivered).is_file() else '交付文件出好过，现在不在原来的地方了'
        return f'{there}：{film.delivered}{along}。收尾归档看 stages\\9-deliver.md'
    if film.why('master') is None:
        return f'成片他点过头了。出交付文件：LMV.cmd deliver（看 stages\\9-deliver.md）{along}'
    todo = [(w, s, film.may(w, s)) for w in ('still', 'video') for s in film.due(w) if film.why(PICKED[w], s)]
    if free := [(w, s) for w, s, r in todo if r is None]:
        w, s = free[0]
        return f'问过他 {s} {"出图" if w == "still" else "出视频"}，他说先不出。等他开口；他要出了，再做额度卡问他一次'
    return next((r for _, _, r in todo if r), '等他开口')


def _together(said: dict[str, str]) -> str:
    """Shots with the same trouble in one phrase."""
    same: dict[str, list[str]] = {}
    for shot, text in said.items():
        same.setdefault(text.removeprefix(f'{shot} '), []).append(shot)
    return '；'.join(f'{"、".join(shots)} {text}' for text, shots in same.items())


def _work(film: Film) -> Iterator[tuple[str, str]]:
    """What could be done, most urgent first: (kind of card it leads to, what to run). '' leads to a choice of candidates or to no card at all.

    Nothing is named here that the command itself would refuse.
    """
    import cards
    import hand
    import lmv
    if film.delivered:
        return
    for c in film.waiting():
        if altered(c):
            yield '', f'{c.code} 的文件坏了或者被改过（{"、".join(altered(c)[:3])}），他回了也记不成。重新做一张：{_remake(c)}'
    for c, s in film.undecided():
        if altered(c):
            yield '', f'{c.code} 的文件坏了或者被改过（{"、".join(altered(c)[:3])}）。重新做一张：{_remake(c)}'
        elif not c.payload.get('handed') and c.id not in film.seen:
            yield '', f'{c.code}（{c.title}）是交给你以前做的，还没给他看过。重做一张给他看：{_remake(c)}'
        else:
            which = f' --shot {s}' if len(c.slots) > 1 else ''
            yield '', (f'{c.code}（{c.title}）交给你定了，还没定。{"逐个放大看完" if c.items else "看完整张卡"}再定：'
                       f'LMV.cmd decide --card {c.code}{which} --take {"选哪个，都不行写 none" if c.items else "yes 或者 no"} --why "你看到了什么"')
    if not film.halted() and not lock_trouble() and (trial := next((g for g in reversed(film.grants) if g.what.startswith('trial-') and film.spent(g) is None), None)):
        yield '', f'他准了试拍，还能出 {film.left(trial)} {"张" if trial.what.endswith("still") else "条"}。{lmv.trial_command(film.project, trial.what[6:])}'
    if not any(c.kind == 'carry' for c in film.cards):  # asked once: his answer, whichever it is, settles it
        if (before := hand.earlier(film.project)) and before[0]:
            yield 'carry', f'这部片子是升级以前开的，那时他点过头的 {len(before[0])} 步现在都不算数。先用一张卡问他还算不算：LMV.cmd show carry --project {film.project.name}'
            return
    if not (film.project / 'song.json').is_file():
        yield 'song', f'先把歌放好：看 stages\\1-song.md，再 LMV.cmd beats files --project {film.project.name} …，写出 song.json'
        return
    if not film.who:
        yield 'who', '先问他这部片子给谁看，连后果一起说：LMV.cmd show who。他回了编号，程序自己记，别的都不用写'
        return
    for kind in ('song', 'idea', 'animatic'):
        if block := film.why(kind):
            yield kind, f'{block.text}。看 stages\\{GATES[kind]}-{kind}.md，做好以后 LMV.cmd show {kind} --file …'
            return
    if not film.shots:
        yield 'sheets', '写四张单子，看 stages\\4-sheets.md，写好以后 LMV.cmd show sheets'
        return
    bad = {s: b for s in film.shots if (b := film.why('sheets', s))}
    fine = [s for s in film.shots if s not in bad]
    if missing := [b for s in fine if (b := film.why('refs', s))]:
        yield 'refs', f'{missing[0].text}。LMV.cmd show refs'
    closed = '' if film.halted() else lock_trouble()
    if closed and fine:
        yield 'tools', closed
    lacks = rights.gaps(film.project, () if any(film.why('clip', s) for s in film.reel) else None) if fine and not film.halted() else []
    for what in ('still', 'video'):
        kind = PICKED[what]
        for s in [s for s in fine if s in film.due(what) and film.why('refs', s) is None]:
            grant, unseen = film.usable(what, s), film.unseen(what, s)
            if grant and not closed and not lacks and not film.halted() and film.may(what, s) is None and all(u.grant == grant.id for u in unseen):
                yield '', f'LMV.cmd {what} {s}'
            elif unseen and not film.waiting(kind, s) and not (what == 'video' and film.waiting('still', s)):
                yield '', f'{s} 有结果他没看过。逐个放大看，照 stages\\{GATES[kind]}-{kind}s.md 写笔记，再 LMV.cmd show {kind} {s} --notes 笔记.json'
            if (job := cards.again(film, what, s)) and not unseen:
                yield '', f'{s} 他以前选过的还合现在的单子，再给他看一眼就行，不用重出：LMV.cmd show {kind} {s} --jobs {job} --notes 笔记.json'
            last = film.last(kind, s)
            if last and last.verdict == 'fix' and not film.waiting(kind, s) and not unseen:
                repair = film.usable('still', s, last.card.id) if kind == 'still' else None
                if repair and not closed and not lacks and not film.halted():
                    part = repair.detail['parts'][0]
                    yield '', f'LMV.cmd still {s} --fix {last.card.code} --part {part} --crop x,y,宽,高（框住{part}，看 stages\\5-stills.md）'
                elif not repair and last.id == max(a.id for a in film.answers if a.shot == s):
                    yield 'sheets', f'{s} 他要改：“{last.note}”。改 {s} 的单子，再 LMV.cmd show sheets --shots {s}'
    if not lacks and film.longest_run() >= fm.SAMPLE_S and film.why('sample') and any(film.why('clip', s) for s in film.reel):
        yield 'sample', '选好的视频连起来够 30 秒了。剪样片，看 stages\\7-cut.md，再 LMV.cmd show sample --file …'
    for s in fine:
        if any(s in film.due(w) and film.why(PICKED[w], s) and film.rounds_refused(w, s) >= 2 and not film.waiting(PICKED[w], s) for w in ('still', 'video')):
            yield 'sheets', f'{s} 出了两轮他都没要。照他说的改单子，再 LMV.cmd show sheets --shots {s}'
    if not film.halted() and not closed and not lacks:
        for what in ('still', 'video'):
            if shots := batch(film, what):
                paid = next((s for s in shots if hand.pays(film, what, s)), None)
                yield ('', f'LMV.cmd {what} {paid}') if paid else ('gpu', f'LMV.cmd show gpu {what} {" ".join(shots)}')
    if bad:
        yield 'sheets', f'{_together({s: b.text for s, b in bad.items()})}。看 stages\\4-sheets.md，改好以后 LMV.cmd show sheets --shots {" ".join(bad)}'
    if lacks:
        yield '', '许可没齐，先不动显卡，也不往下交。把上面差的告诉他，等他定'
        return
    if film.halted() or any(film.why('clip', s) for s in film.reel):
        return
    for kind, page in (('cut', '7-cut'), ('fx', '8-fx'), ('master', '9-deliver')):
        if block := film.why(kind):
            first = '先补上面说的空处。' if kind == 'cut' and _holes(film) else ''
            yield kind, f'{first}{block.text}。看 stages\\{page}.md，做好以后 LMV.cmd show {kind} --file …'
            return


def _remake(card: Card) -> str:
    """The command that prints a waiting card once more."""
    shots = ' '.join(card.shots)
    if card.kind in ('still', 'clip'):
        return f'LMV.cmd show {card.kind} {shots} --notes 笔记.json'
    if card.kind == 'gpu':
        return f'LMV.cmd show gpu {card.payload["what"]} {shots} --each {card.payload["each"]}'
    if card.kind == 'trial':
        return f'LMV.cmd show trial {card.payload["what"]} --each {card.payload["each"]} --why "{card.payload["key"][1]}"'
    if card.kind == 'sheets':
        return f'LMV.cmd show sheets --shots {",".join(card.shots)}'
    if card.kind == 'hand':
        b = card.payload['budget']
        gpu = f' --shots {b["shots"]} --stills-each {b["stills_each"]} --clips-each {b["clips_each"]} --hours {b["hours"]:g}' if b['shots'] else ''
        return f'LMV.cmd show hand --steps {",".join(k for k in card.payload["steps"] if k not in ("refs", "sample"))}{gpu}'
    if card.kind == 'rules':
        return f'LMV.cmd show rules {card.payload["rule"]}'
    if card.kind == 'fix':
        return f'LMV.cmd show fix {shots} --take {card.payload["label"]} --part {card.payload["part"]}'
    return f'LMV.cmd show {card.kind}' + (' --open' if fm.opens(card) else '') + (f' {shots}' if shots else '') + (f' --file "{card.payload["file"]}"' if 'file' in card.payload else '')


def batch(film: Film, what: str) -> list[str]:
    """Shots one GPU card may ask for: whatever may be shot now, but only one of each kind until that kind has pleased him once."""
    import cards
    sheet, kind, out, begun = fm._sheet(), PICKED[what], [], set()
    classed = sheet.still_class if what == 'still' else sheet.clip_class
    done = {classed(film.bundle(s)) for s in film.live(kind)}
    last = max((a for a in film.answers if a.card.kind == 'gpu' and a.card.payload['what'] == what), key=lambda a: a.at, default=None)
    spoke = lambda at: any(e['at'] > at and e['kind'] != '意见' for e in film.entries)
    if last and last.verdict == 'no' and not spoke(last.at):
        return []  # “先不出”, said of one shot: nobody presses him with the next one. Once he has answered or asked for something again he may be asked; a remark is neither
    quiet = {s for p in film.policy if p['key'] == 'enough' and not spoke(p['at'])
             and (said := json.loads(p['value']))['what'] == what and not said['only'] for s in said['shots']}  # “先不做”: the same, for the shots he named
    for s in film.due(what):
        if s in quiet or film.why(kind, s) is None or cards.again(film, what, s) or film.usable(what, s) or film.unseen(what, s) or film.may(what, s):
            continue
        mine = classed(film.bundle(s))
        if mine in done or not begun or done and mine not in begun:
            out.append(s)
            begun.add(mine)
    return out


# ---------------------------------------------------------------- audit, old projects, tools lock

def audit(project: Path) -> list[str]:
    """Look every recorded word up again in the chat logs, and every file the user chose. 9.0 checked each word once, when it was booked;
    a log that has been cleared since takes nothing away."""
    hear(project)
    out, state = [f'项目 {project.name}'], {'在': 0, '不在': 0, '记录已清理': 0}
    for w in rows(project, 'SELECT * FROM user_words'):
        found = words.verify(w['client'], w['source'], w['uuid'], w['text'], w['said_utc'])
        state[found] += 1
        if found != '在':
            out.append(f'{found}：{w["said_utc"][:16]} {w["text"][:40]!r}')
    film = Film(project)
    for c in film.cards:
        if c.id not in film.void and any(film.on(c, s) for s in c.slots):
            try:
                unchanged(c)
            except Stop as exc:
                out.append(f'{c.code}：{exc}')
    got = state_db.evaluate_approvals(project)
    out.append('原话：' + '，'.join(f'{k} {v}' for k, v in state.items()))
    out.append(f'记的账：{len(film.entries)} 笔，其中程序读的 {sum(e["by"] == "程序" for e in film.entries)} 笔')
    out.append(f'批准：有效 {len(got["active"])} 条，未核实 {len(got["unverified"])} 条，已撤销 {len(got["revoked"])} 条')
    return out


def tool_files() -> dict[str, str]:
    """Everything that decides how the line behaves: the tools and what they draw from, their settings, the skill with its pages and manuals,
    the copies of it that a client loads, the entry pages an agent reads before the skill, the tests.

    Left out on purpose: the lock itself; the lessons and golden records that grow while a film is made (`data/failures.jsonl`, `golden.jsonl`);
    `atoms.jsonl` and the list of other people's documents in `upstream`, which no program reads; the settings of
    the clients themselves (`.claude/settings.json`, `.codex/config.toml`): what a client may do is his to set there, and no rule of the line rests on it."""
    skill, tools = fm.SYS / 'skills' / 'live-action-mv', fm.SYS / 'tools'
    found = [*tools.glob('*.py'), *tools.glob('*.ps1'), *tools.glob('*.html'), *(tools / 'openfilm').glob('*.html'), *(fm.SYS / 'config').glob('*.json'), *(skill / 'templates').glob('*'),
             *(skill / 'evals').glob('*.py'), *(skill / 'stages').glob('*.md'), *(skill / 'manuals').glob('*.md'), *(skill / 'agents').glob('*'), skill / 'entry' / 'README.md',
             *(skill / 'data' / n for n in ('compat.json', 'licenses.json', 'recipes.json')), skill / 'SKILL.md',
             *(fm.ROOT / n for n in ('LMV.cmd', 'AGENTS.md', 'CLAUDE.md', 'LMV.md', '.agents/skills/lmv-tela/SKILL.md', '.claude/skills/lmv-tela/SKILL.md'))]
    return {p.relative_to(fm.ROOT).as_posix(): state_db.sha256_file(p) for p in sorted(found) if p.is_file() and p != lock_file()}


def lock_file() -> Path:
    return fm.SYS / 'config' / 'tools-lock.json'


def lock_trouble() -> str:
    try:
        check_lock()
    except Stop as exc:
        return str(exc)
    return ''


def retest() -> str:
    """What has to be done before he is asked about changed tools."""
    return 'LMV.cmd show tools（他认过不先测，卡上会写明没测）' if fm.rule('untested') else 'LMV.cmd evals，再 LMV.cmd show tools'


def check_lock() -> None:
    """The tools must be the very ones that the user agreed to."""
    agreed_to, have = _locked(), tool_files()
    changed = sorted(k for k in agreed_to.keys() | have.keys() if agreed_to.get(k) != have.get(k))
    if changed:
        raise Stop(f'这些工具在他点头以后被改过：{"、".join(changed[:6])}。片子做到一半不改工具；真要改，改完 {retest()}')


def agreed(name: str) -> bool:
    """This one file is as it was when he said yes to the tools."""
    try:
        return _locked().get(name) == state_db.sha256_file(fm.ROOT / name)
    except (Stop, OSError):
        return False


def _locked() -> dict[str, str]:
    """The files he agreed to, on a card in the machine's ledger, with their fingerprints. A torn lock, or one that no card of his is behind, is no lock."""
    lock = fm.recall(lock_file())
    if not {'files', 'card'} <= lock.keys() or lock.get('rules_version') != state_db.RULES_VERSION:
        raise Stop(f'这一版工具他还没点过头，不能动显卡：先 {retest()}')
    stop_unless((fm.HOUSE / 'state.db').is_file() and not fm.damaged(fm.HOUSE), '他点头换工具的那张卡记在全机的账上（var\\house），那本账不见了或者坏了。重新 LMV.cmd evals，再 LMV.cmd show tools')
    house = Film(fm.HOUSE)
    card = next((c for c in house.cards if c.id == lock['card'] and c.kind == 'tools'), None)
    last = house.last('tools')
    if not (card and last and last.yes and last.card.id == card.id and card.payload['files'] == lock['files']):
        raise Stop(f'工具锁和他点过头的那张卡对不上。重新 {retest()}')
    return lock['files']


def write_lock(project: Path, card: Card) -> None:
    lock = {'rules_version': state_db.RULES_VERSION, 'project': str(project), 'film': fm.number(project), 'card': card.id, 'files': card.payload['files'], 'tests': card.payload['tests'], 'locked_utc': now()}
    fm.save_json(lock_file(), lock)


def quietly(call: Any, args: Namespace) -> None:
    """Run an older registering command without its own chatter."""
    with redirect_stdout(io.StringIO()):
        call(args)
