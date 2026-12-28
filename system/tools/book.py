"""Reading what he typed and booking it: whose words count, which card they answer, which ledger they land in, what he is told.

The program itself books two things and nothing else: a whole message that is the number of a card or the text of one of its options,
and a whole message that is one stop word. Everything else is read by the AI of the conversation, which says with `book` which sentence
means what; the program then checks where the sentence comes from and does the arithmetic. No phrase of his is booked from a list,
save the few stop words (`words.bare_stop`): a stop must not wait for anybody's reading.
Every sentence of his is either booked and told back to him, or he is told that it was not, why, and how to say it so that it is.

Why: 8.0 read his words with lists of phrases. Its tests were green and not one still was ever released through it.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import datetime
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
from typing import Any, Iterator

import film as fm
from film import NAMES, Card, Film, Stop, digest, note, now, put, rows, stop_unless
import state_db
import words

TELL = '转给他：'
ON_CARD = ('同意', '这张不行', '额度', '代办同意')
OFF_CARD = ('停', '先不做', '代办请求', '收回', '吩咐', '意见')
KINDS = (*ON_CARD, *OFF_CARD)
SKIP = '不记'
NUMBER_ONLY = ('rules',)  # the card that takes a number and nothing else, whoever reads: no AI reports a sentence as his leave to loosen the AI's own rules
NO_WAY_BACK = ('master', 'list')  # delivery, and downloads, moves and deletions: an AI that passed no reading test reports no yes to these, he answers with the number
RESULTS = ('still', 'clip')
LOOSE = datetime.timedelta(hours=24)  # how long a word said in nobody's conversation may wait for that conversation to become a film's
SHOT = r'S\d{2,3}[A-Z]?'
QUOTED = 5  # so many of his words one line about unbooked ones holds; of the others it says how many they are
ENDS_HAND = re.compile('代办|收回|交给你')  # in a conversation that takes numbers only these words book nothing: they put the hand card before him once more, and until he has answered it nothing goes on under it
A_WAIT = r'^(?:先|你|请)*等(?:等|一等|一下|会儿?|一会儿?)?[吧啊呀]?$|^(?:慢着|且慢|wait|holdon)$|잠깐|기다려'
LIKE_A_STOP = re.compile(  # no understanding in it, and nothing is booked by it: it ends what is running, and where no AI may read, nothing starts until he has said one word more
    r'(?<![别不])(?<!不要)停(?!顿|留|靠|车|在|不|半)|(?:别|不要)(?:再|先)?(?:出|跑|做|动|弄|画|生成|渲染?|继续|交|发|删|搬|下载?|传)(?:了|图|视频|片|吧|啊|呀|$)|(?:先不|不)(?:出|跑|做|继续)(?:了|图|视频|吧|$)|打住|住手|stop|멈춰|그만|중지|' + A_WAIT)
ABOUT_IT = re.compile(r'什么|怎么|意思|谁|干[嘛吗]|(?:不是|没|不用|不需要|无需).{0,4}停(?!.{0,3}[吗么])|^(?!.*不是).{0,6}停.{0,3}(?:吗|没|么)$')  # he asks about a stop, or says that he meant none
BESIDES = re.compile('[先快都全就那你请再了吧啊呀嘛图视频片这张条个]')  # with nothing but these around it, a clause says a stop and nothing else
VERSE = 5  # lines: more than that he has pasted, and the words of a song say “wait” often enough; a stop in them still counts
SHORT = 14  # letters, without blanks: longer than that he is describing something, and a pause on the dance floor is no stop
HOW = 'LMV.cmd book --msg 号 1=种类 2=种类 …（种类：同意 这张不行 额度 代办同意 停 先不做 代办请求 收回 吩咐 意见；这句不用记就写 不记）。不知道收回的是哪张卡，写 收回:同意，程序把算数的列出来'
ONLY_NUMBERS = '这个对话只收编号（卡上的编号，或者选项原文）'


# ---------------------------------------------------------------- who may read

STAMP = re.compile(r'(<!--[^\n]*?sha256 前 16 位 )(?:<[^>\n]*>|[0-9a-fA-F]{16})')


def fingerprint() -> str:
    """What a reader was tested on: the skill, its pages and the programs that read and book. Change one, and the test has to be passed again.
    The stamp that sync-skills writes into the skill is left out: it follows from the text, and putting it on changes nothing that is read."""
    skill = fm.SYS / 'skills' / 'live-action-mv'
    head = skill / 'SKILL.md'
    text = STAMP.sub(r'\1', head.read_text('utf-8')) if head.is_file() else '-'
    files = [*sorted((skill / 'stages').glob('*.md')), *(fm.SYS / 'tools' / n for n in ('book.py', 'words.py', 'house.py', 'hand.py'))]
    return digest(f'{head.name}:{text}', *[f'{p.name}:{state_db.sha256_file(p) if p.is_file() else "-"}' for p in files])


def on_file() -> list[dict]:
    """Whom the file names as readers now, whether he has agreed to it or not."""
    got = fm.recall(fm.SYS / 'config' / 'readers.json').get('readers')
    return [r for r in got if isinstance(r, dict)] if isinstance(got, list) else []


def readers() -> list[dict]:
    """Which client and model passed the reading test, and on which fingerprint. The file is part of the tools he agreed to, and counts only as it was then:
    a model that writes itself into it is no reader."""
    import flow
    return on_file() if flow.agreed('system/config/readers.json') else []


def closed(m: words.Message) -> str:
    """Why the AI may not read in this conversation; '' when it may. Closed means: numbers and option texts only."""
    if not fm.rule('read'):
        return f'读话那一行他还没认（LMV.cmd show rules read），{ONLY_NUMBERS}'
    return '' if fm.rule('untested') else unproven(m)


def unproven(m: words.Message) -> str:
    """Why the model in this conversation is no reader that passed the test; '' when it is one."""
    model = words.model_of(m)
    known = readers()
    mine = [r for r in known if r.get('client') == m.client and r.get('model') == model]
    if not mine:
        return f'这一端的这个模型（{m.client}/{model or "认不出"}）{"没过读话测试" if known else "没过读话测试，或者读话名单不是他点过头的那一版"}，{ONLY_NUMBERS}'
    if not any(r.get('fingerprint') == fingerprint() for r in mine):
        return f'这个模型过的读话测试是改动以前的技能和程序的，现在不算；重新过读话测试以前，{ONLY_NUMBERS}'
    return ''


# ---------------------------------------------------------------- ledgers, marks, conversations

def label(project: Path) -> str:
    return '全机' if fm.same(project, fm.HOUSE) else project.name


def _house() -> Path:
    import house
    return house.open_house()


def _ledgers() -> list[Path]:
    return [*fm.films(), _house()]


def _index() -> dict[str, tuple[Path, str, int] | None]:
    """Every mark the program ever printed: {mark: (ledger, K E or F, row)}. A mark two ledgers know says nothing."""
    out: dict[str, tuple[Path, str, int] | None] = {}
    for home in _ledgers():
        marks = [(r['token'], 'K', r['id']) for r in rows(home, 'SELECT id, token FROM cards')]
        marks += [(r['token'], 'E', r['id']) for r in rows(home, 'SELECT id, token FROM entries')]
        marks += [(r['value'], 'F', 0) for r in rows(home, "SELECT value FROM policy WHERE key='line'")]
        for mark, letter, n in marks:
            out[mark] = None if mark in out and (out[mark] is None or not fm.same(out[mark][0], home)) else (home, letter, n)
    return out


def _bound(m: words.Message, idx: dict) -> tuple[list[Path], Path | None]:
    """(the films this conversation was about before he typed this, oldest first; the first film it turned to afterwards).
    A conversation is a film's from the moment the AI passed on something the program printed for that film."""
    before, after = words.tokens(m)
    film = lambda t: idx[t][0] if idx.get(t) and not fm.same(idx[t][0], fm.HOUSE) else None
    return [f for f in map(film, before) if f], next((f for f in map(film, after) if f), None)


@dataclass(frozen=True)
class Faced:
    """A card that stands at the very end of what the AI last said to him."""
    project: Path
    card: Card
    dead: str = ''  # why an answer to it cannot count; '' while it can

    @property
    def live(self) -> bool:
        return not self.dead

    @property
    def asks(self) -> bool:
        """It waits for his answer. A card of a step he left to the AI does not: what he says to it counts, and nobody presses him for it."""
        return self.live and not self.card.payload.get('handed')


def _faced(m: words.Message, idx: dict) -> tuple[list[Faced], str]:
    """The cards at the end of the AI's last text before his message, in the order they stand there; and the mark of a card whose lines
    stand there changed. A card counts only word for word as the program printed it, with nothing behind it."""
    import flow
    texts = words.facing(m)
    if not texts:
        return [], ''
    rest, found = words.squash(texts[-1]), []
    known: dict[str, tuple[Path, Film, Card, str]] = {}
    films: dict[str, Film] = {}
    for mark in dict.fromkeys(t[0] for t in words.TOKEN.finditer(texts[-1])):
        hit = idx.get(mark)
        if hit is None or hit[1] != 'K':
            continue
        film = films.setdefault(str(hit[0]), Film(hit[0]))
        card = next((c for c in film.cards if c.id == hit[2]), None)
        if card and card.payload.get('options'):
            known[mark] = (hit[0], film, card, words.squash(flow.card_text(film, card)))
    while hit := next((v for v in known.values() if v[3] and rest.endswith(v[3])), None):
        home, film, card, block = hit
        rest = rest[:-len(block)]
        if any(f.card.token == card.token for f in found):  # the same card pasted twice is one card
            continue
        dead = '' if any(c.id == card.id for c in film.answerable()) else '已经作废或者被新卡代替了'
        found.append(Faced(home, card, dead))
    odd = '' if found else next((mark for mark in known if rest.endswith(words.squash(f'〔{mark} 完〕'))), '')
    return found[::-1], odd


def _flat(text: str) -> str:
    """His message as the number reading compares it: no blanks, no full stop or exclamation mark at its end, no quotation marks around it."""
    flat = re.sub(r'\s+', '', words.typed(text))
    return flat.rstrip('。.！!"“”\'‘’「」『』').lstrip('"“”\'‘’「」『』').casefold()


def _option(card: Card, flat: str, numbers: bool = True) -> dict | None:
    """The option of this card that his whole message names: by its number, by its own text, or by the letter the candidate has on the board."""
    options = card.payload.get('options') or []
    if numbers and (hit := re.fullmatch(r'回?(\d{1,2})', flat)):  # of a card that needs no answer only the “no” has its number printed
        return next((o for o in options if o['n'] == int(hit[1]) and (o['verdict'] in ('no', 'none') or not card.payload.get('handed'))), None)
    return next((o for o in options if flat in (_flat(o['text']), _flat(f'选 {o["pick"]}') if o['verdict'] == 'pick' else None)), None)


# ---------------------------------------------------------------- writing one line of the books

def _tops(ledger: Path) -> dict[str, int]:
    return {t: rows(ledger, f'SELECT COALESCE(MAX(id), 0) AS n FROM {t}')[0]['n'] for t in ('answers', 'grants', 'policy')}


def _made(ledger: Path, tops: dict[str, int]) -> dict[str, list[int]]:
    """The rows a booking brought about: what goes when he says that it was booked wrongly."""
    return {t: ids for t, top in tops.items() if (ids := [r['id'] for r in rows(ledger, f'SELECT id FROM {t} WHERE id > ? ORDER BY id', top)])}


def _enter(ledger: Path, m: words.Message, word: int, kind: str, span: tuple[int, int], quote: str, text: str, *, card: Card | None = None, shot: str = '',
           detail: dict | None = None, by: str = '程序', reader: str = '', silent: bool = False) -> str:
    """One booked line, with the sentence it rests on and the fingerprint of the log line that sentence stands in. Returns what he is to be told."""
    n = 1 + rows(ledger, 'SELECT COALESCE(MAX(id), 0) AS n FROM entries')[0]['n']
    mark = f'E{n}-{secrets.token_hex(3)}'
    if by == '模型' and (said := _short(quote, 240)) not in text:  # an AI read it: he sees which words of his it took for that
        text += f'（你说的是“{said}”）'
    receipt = '' if silent else f'我记成（{label(ledger)}）：{" ".join(text.split())}〔{mark}〕'
    put(ledger, 'entries', id=n, kind=kind, word_id=word, first=span[0], last=span[1], quote=quote, card_id=card.id if card else None,
        card_sha=digest(card.payload.get('same', ''), card.payload.get('board_sha', '')) if card else '', shot=shot,
        detail_json=fm.dumps({**(detail or {}), **({'receipt': receipt} if receipt else {})}), by=by, reader=reader,
        row_sha256=m.row or digest(m.client, m.session, m.uuid, m.said_utc), token=mark, recorded_utc=now())
    return receipt


def _heard(ledger: Path, word: int, result: str, detail: dict | None = None) -> None:
    """One message is dealt with once. What was dealt with by not booking it may still be booked later, by a reader that is allowed to."""
    if not rows(ledger, 'SELECT 1 FROM heard WHERE word_id=?', word):
        put(ledger, 'heard', word_id=word, result=result, detail_json=fm.dumps(detail or {}), recorded_utc=now())


def _word(ledger: Path, m: words.Message) -> int:
    import flow
    with state_db.transaction(ledger):
        return flow._word(ledger, m)


def _entries(home: Path, m: words.Message) -> list[dict]:
    """What this ledger has booked of this message."""
    return rows(home, 'SELECT e.* FROM entries e JOIN user_words w ON w.id=e.word_id WHERE w.client=? AND w.uuid=? AND w.said_utc=? AND w.question IS ?',
                m.client, m.uuid, m.said_utc, m.question)


def _booked(m: words.Message) -> str:
    """The marks of what this message was booked as already, in any ledger; '' when nothing was."""
    return '、'.join(e['token'].split('-')[0] for home in _ledgers() for e in _entries(home, m))


@dataclass
class Item:
    """One meaning of one stretch of his message: the number reading makes these, and so does `book` from what the AI reports."""
    first: int
    last: int
    kind: str
    args: list[str] = field(default_factory=list)
    target: str = ''
    quote: str = ''
    # filled in while it is checked
    ledger: Path | None = None
    card: Card | None = None
    verdict: str = ''
    pick: str = ''
    each: int = 0
    shots: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)
    plan: dict = field(default_factory=dict)


def _kind_on(card: Card, verdict: str) -> str:
    """What an answer to a card is booked as: the card decides, not the word that was used for it."""
    if verdict in ('no', 'none'):
        return '这张不行'
    if verdict == 'fix':  # he keeps one and wants a spot of it painted again: with that reserve it is no yes
        return '吩咐'
    return '额度' if card.kind in ('gpu', 'trial', 'fix') else '代办同意' if card.kind == 'hand' else '同意'


def _answer(ledger: Path, m: words.Message, word: int, it: Item, by: str, reader: str) -> str:
    """His answer to one card, for the shots it is about. Inside the ledger's transaction: all of it or nothing."""
    import flow
    card, tops, said = it.card, _tops(ledger), {}
    stood = set() if fm.same(ledger, fm.HOUSE) else flow.stands(ledger)
    for s in [s for s in card.slots if not it.shots or s in it.shots]:
        said[s] = flow._apply_reply(ledger, Film(ledger), flow.Reply(card.id, s, it.verdict, it.pick, it.each, it.quote[:200] if it.verdict in ('no', 'none', 'fix') and by == '模型' else '', tuple(it.parts)), word)
    text = next(iter(said.values())) if len(said) == 1 else f'{card.code} {flow._together({s: t.removeprefix(f"{card.code} {s} ") for s, t in said.items()})}'
    if card.kind == 'fix' and it.verdict == 'yes':  # the number-only way to ask for one spot to be painted again: it lands on the still card it is about
        about = next(c for c in Film(ledger).cards if c.id == card.payload['card'])
        text = flow._apply_reply(ledger, Film(ledger), flow.Reply(about.id, about.shots[0], 'fix', card.payload['label'], 0, f'修{card.payload["part"]}', (card.payload['part'],)), word)
    if not fm.same(ledger, fm.HOUSE):
        flow.mirror(ledger)
        text += flow.fell(ledger, stood, {(card.kind, s) for s in said})
    detail = {'made': _made(ledger, tops), 'verdict': it.verdict, 'pick': it.pick, **({'each': it.each} if it.each else {}), **({'parts': it.parts} if it.parts else {})}
    return _enter(ledger, m, word, _kind_on(card, it.verdict), (it.first, it.last), it.quote, text, card=card, shot=','.join(it.shots), detail=detail, by=by, reader=reader)


# ---------------------------------------------------------------- what the program reads by itself

def scan() -> None:
    """Read what he typed since last time, in every conversation that works in this folder. Booked here: a card's number or option text, and a bare stop.
    What must reach him is kept in the ledger until it has; what the AI has to know about messages that were not booked, until `next` has printed it."""
    import flow
    house, cache = _house(), _cache()
    older, held = _put_back(cache), []
    before = dict(cache['seen'])
    new = _clocked(words.messages(Film(house).opened, root=fm.ROOT, seen=cache['seen'], missed=held))
    idx = _index()
    mark()
    if lost := [(home, r) for home in _ledgers() for r in _waiting_words(home) if not Path(r['source']).is_file()]:
        _lost(cache, lost)
    for m in new:
        if m.path in held:
            continue
        cache['torn'] = [t for t in cache['torn'] if not t.get('told') or m.broken or m.at <= words.utc(t['told'])]  # he was asked, and has spoken again
        try:
            home, lines = _take(m, idx, cache)
        except (words.Held, FileNotFoundError) as exc:  # the log was read, and then somebody took hold of it: this message and those after it are read again next time
            if not _about(exc, Path(m.path)):  # another file is missing, and that is no reason to say that a log cannot be read
                raise
            held.append(m.path)
            cache['seen'].pop(m.path, None)
            cache['seen'].update({m.path: before[m.path]} if m.path in before else {})
            continue
        _tell(cache, home, lines)
    for home, lost in older.items():
        if not fm.same(home, fm.HOUSE):
            with state_db.transaction(home):
                note(home, 'older', f'比上次少记了 {lost}' + flow.adopt(home))
    cache['films'] = {**cache['films'], **{fm.number(p): {'home': str(p.resolve()), **fm.tops(p)} for p in _ledgers() if fm.number(p)}}
    for r in _waiting_words(house, late=True):  # said in nobody's conversation, and a day later still nobody has read it
        with state_db.transaction(house):
            _heard(house, r['id'], 'asked', {'quote': _short(r['text']), 'why': '说这句的对话不是哪部片子的，过了一天也没有 AI 读它。还要办，到那部片子的对话里再说一句'})
    if new:
        mark()
    mode = digest(str(fm.rule('read')), fingerprint(), readers())
    if cache.get('mode') != mode:  # reading was opened or closed: what waited for a reader that is gone is dealt with by the program
        try:
            for home, lines in _settle(idx):
                _tell(cache, home, lines)
            cache['mode'] = mode
        except words.Held as exc:
            held.append(str(exc.filename))
    cache['shut'] = list(dict.fromkeys(held))
    fm.save_json(_cache_file(), cache)


def _about(exc: OSError, *files: Path) -> bool:
    """Whether this error is about one of these files. One that names no file may be about any of them."""
    return not exc.filename or any(os.path.normcase(os.path.abspath(str(exc.filename))).startswith(os.path.normcase(os.path.abspath(f))) for f in files)


def _like_a_stop(text: str) -> bool:
    """A short line with such words in it; or, however much he says besides, a clause at its head or its end that is a stop and nothing else."""
    typed = words.typed(text)
    flat, parts, song = _flat(text), [p for p in re.split(r'[\s，,。.！!？?；;、~～…]+', typed) if p], sum(bool(x.strip()) for x in typed.splitlines()) > VERSE
    alone = any(words.bare_stop(p) or LIKE_A_STOP.search(p) and not BESIDES.sub('', LIKE_A_STOP.sub('', p)) and not (song and re.search(A_WAIT, p)) for p in parts[:1] + parts[-1:])
    return alone or len(flat) <= SHORT and bool(LIKE_A_STOP.search(flat)) and not ABOUT_IT.search(flat)


def _gone(exc: OSError) -> str:
    return f'要用的一个文件{"不在了" if isinstance(exc, FileNotFoundError) else "现在读不了"}：{exc.filename}'


def shut() -> list[str]:
    """Logs that could not be read just now. He may have typed something there, a stop too: the GPU stays shut until they can be read again."""
    return [Path(p).name for p in _cache()['shut'] if os.path.lexists(p)]


def _short(text: str, most: int = 40) -> str:
    """His words as a line to him names them: whole, or their beginning and end when they are long. What he said last must not be what is left out."""
    flat = words.clean(text)
    return flat if len(flat) <= most else f'{flat[:most * 6 // 10]}…{flat[-most * 3 // 10:]}'


def _lost(cache: dict, gone: list[tuple[Path, dict]]) -> None:
    """Messages that wait to be read and that no log holds any more: nobody can vouch for them now. They are dealt with like a line that was torn:
    he is asked what he said, and the GPU waits until he has spoken again. Remembered first, so that a power cut loses nothing."""
    known = {t['uuid'] for t in cache['torn']}
    cache['torn'] = [*cache['torn'], *({'uuid': r['uuid'], 'at': r['said_utc'], 'gone': True} for _, r in gone if r['uuid'] not in known)][-20:]
    fm.save_json(_cache_file(), cache)
    for home, r in gone:
        with state_db.transaction(home):
            _heard(home, r['id'], 'failed', {'why': '对话记录里找不到这条了'})


def _tell(cache: dict, home: Path | None, lines: list[str]) -> None:
    cache['news'] = [*cache['news'], *({'home': str(home.resolve()) if home else '', 'line': line} for line in lines)][-60:]


def news(project: Path, take: bool = False) -> list[str]:
    """What the AI has not seen yet: words of his that were not booked, and why. Said once, by `next` (`take`); until then the GPU of that film stays shut.
    A line of his that nobody can read holds every film up until he was asked and has spoken again: it may have been a stop."""
    import flow
    with flow.alone('hear.lock'):
        cache = _cache()
        mine = [n for n in cache['news'] if n['home'] in ('', str(fm.HOUSE.resolve()), str(project.resolve()))]
        out = [n['line'] for n in mine]
        out += [f'对话记录里有一句他打的话读不出来（{words.utc(t["at"]).astimezone():%m-%d %H:%M}，{"那一段记录没了" if t.get("gone") else "写到一半断了"}），可能是喊停。问他刚才说了什么；他再打一句，显卡才开' for t in cache['torn']]
        if take and out:
            cache['news'] = [n for n in cache['news'] if n not in mine]
            cache['torn'] = [{**t, 'told': t.get('told') or now()} for t in cache['torn']]
            fm.save_json(_cache_file(), cache)
    return out


def _put_back(cache: dict) -> dict[Path, str]:
    """Ledgers that know less than they did when they were read last: an older copy was put in their place. Then every log is read once more from the
    beginning. What the ledgers have is passed over, what they lost is heard again. {ledger: how much it lacks}"""
    out = {}
    for home in _ledgers():
        was, has = cache['films'].get(fm.number(home)) or {}, fm.tops(home)
        less = [f'{was[t] - has[t]} {name}' for t, name in (('user_words', '句他的话'), ('cards', '张卡'), ('shoots', '次出图出视频')) if was.get(t, 0) > has[t]]
        if less:
            out[home] = '、'.join(less)
    if out:
        cache['seen'] = {}
    return out


def _clocked(new: list[words.Message]) -> list[words.Message]:
    """The clock of the computer was wrong for a while. What was written down meanwhile keeps its order, and everything he says now comes after it:
    or a stop would lie before the very yes it takes back."""
    at = words.utc(now())
    stamps = {home: Film(home).stamps for home in _ledgers()}
    late = sorted({s for mine in stamps.values() for s in mine if words.utc(s) > at + datetime.timedelta(seconds=2)}, key=words.utc)  # another command may be writing just now
    if late:
        limit = min([at, *(m.at for m in new)])
        right = {s: (limit - datetime.timedelta(microseconds=10 * (len(late) - n))).isoformat() for n, s in enumerate(late)}
        for home, mine in stamps.items():
            if mine := {s: right[s] for s in mine if s in right}:
                note(home, 'clock', mine)
        stamps = {home: Film(home).stamps for home in stamps}
    top, out = max((words.utc(s) for mine in stamps.values() for s in mine), default=at), []
    for m in new:
        if m.resumed and not m.broken and m.written < top - datetime.timedelta(minutes=1):  # it stands below lines that were read before, with an earlier hour
            top += datetime.timedelta(microseconds=1)
            m = replace(m, at=top)
        out.append(m)
    return out


def _cache_file() -> Path:
    return fm.HOUSE / 'read.json'


def _cache() -> dict:
    """How far each log was read and how far each ledger had come. Only a memory: without it everything is read once more, and the ledgers know what they have."""
    got = fm.recall(_cache_file())
    return {'seen': dict(got.get('seen') or {}), 'torn': list(got.get('torn') or []), 'mode': got.get('mode', ''),
            'films': dict(got.get('films') or {}), 'news': list(got.get('news') or []), 'shut': list(got.get('shut') or [])}


def _begun(house: Path) -> datetime.datetime:
    """When the machine's ledger was really made. It looks for his stops from where the films do; idle talk in nobody's conversation from before it stays where it is."""
    first = rows(house, 'SELECT recorded_utc FROM policy ORDER BY id LIMIT 1')
    return words.utc(Film(house).true(first[0]['recorded_utc']))


def _take(m: words.Message, idx: dict, cache: dict) -> tuple[Path | None, list[str]]:
    """(the ledger this message belongs to, what the AI has to know about it)."""
    if m.broken:
        if not any(t['uuid'] == m.uuid for t in cache['torn']):
            cache['torn'] = [*cache['torn'][-20:], {'uuid': m.uuid, 'at': m.said_utc}]
        return None, []
    films, _ = _bound(m, idx)
    faced, odd = _faced(m, idx)
    home = films[-1] if films else faced[-1].project if faced else None
    if home is None:  # nobody's conversation: his words stay out of every film's ledger, also when the conversation becomes a film's later
        house = _house()
        if scope := words.bare_stop(m.text):
            return None, _stop(house, m, scope if scope == '全部' else '')
        if words.by_client(m.text) or m.at <= _begun(house):
            return None, []
        return house, _handle(house, m, faced, odd, idx)
    return home, _handle(home, m, faced, odd, idx)


def _handle(home: Path, m: words.Message, faced: list[Faced], odd: str, idx: dict) -> list[str]:
    """One message, in the ledger it belongs to: booked, left for the AI of this conversation to read, or not booked and he is told so."""
    word = _word(home, m)
    if rows(home, 'SELECT 1 FROM heard WHERE word_id=?', word):
        return []
    if words.by_client(m.text):  # the client typed this line for him: “carry on where you stopped”
        with state_db.transaction(home):
            _heard(home, word, 'nothing', {'by': '客户端'})
        return []
    if scope := words.bare_stop(m.text):
        return _stop(home, m, scope)
    if any(e['by'] == '程序' for ledger in _ledgers() for e in _entries(ledger, m)):  # the power failed between two ledgers, and the other one has it
        with state_db.transaction(home):
            _heard(home, word, 'booked', {'by': '程序'})
        return []
    live, flat = [f for f in faced if f.live], _flat(m.text)
    numberish = bool(re.fullmatch(r'回?\d{1,2}', flat))
    if m.question is not None:
        return _button(home, m, word, live, flat)
    asks = [f for f in live if f.asks]
    hits = [(f, o) for f in live if (o := _option(f.card, flat, numbers=len(asks) <= 1))]
    hits = [h for h in hits if h[0].asks and h[1]['verdict'] in ('yes', 'pick')] or hits  # a yes goes to the card that asked for one
    if len(hits) == 1:
        return _numbered(home, m, word, *hits[0])
    if len(live) > 1 and (numberish or hits):
        names = '、'.join(f'{f.card.code}（{label(f.project)} {f.card.title}）' for f in live)
        return _unbooked(home, m, word, asks, f'我一次发了 {len(live)} 张卡，分不清回的是哪张。{"我一张一张发给你" if asks else "说一下是哪张"}',
                         [f'{m.handle}：他回的编号分不清是哪张卡的（一条消息的结尾并排着 {names}），没记。一次只发一张卡，等他回了再发下一张'], number=True)
    if numberish:
        return _no_such_number(home, m, word, faced, odd, idx)
    if why := closed(m):
        return _only_numbers(home, m, word, asks, why, idx)
    return []  # for the AI to read: it stays in the list of `next` until `book` has dealt with it


def _shown_here(home: Path, m: words.Message, idx: dict, cards: list[Card]) -> list[Card]:
    """Those of these cards that stand in this conversation above what he typed, the latest first."""
    marks = {idx[t][2] for t in words.tokens(m)[0] if idx.get(t) and idx[t][1] == 'K' and fm.same(idx[t][0], home)}
    return [c for c in reversed(cards) if c.id in marks]


def _no_such_number(home: Path, m: words.Message, word: int, faced: list[Faced], odd: str, idx: dict) -> list[str]:
    """He typed a number and it answers nothing. He hears why, and the card he most likely meant comes once more, so that the next number lands."""
    import flow
    film, last = Film(home), faced[-1] if faced else None
    if last and last.live:
        no = next((o['n'] for o in last.card.payload['options'] if o['verdict'] in ('no', 'none')), 2)
        tell = f'{last.card.code} 上没有这个编号，照卡上写的回' if last.asks else f'{last.card.code} 是给你看的，不用回；觉得不对，回 {no}'
        return _unbooked(home, m, word, [last], tell, [f'{m.handle}：他回了编号，没记：{last.card.code} 上没有这个编号{"" if last.asks else "，也不用他回"}'], number=True)
    waiting, theirs = film.waiting(), _shown_here(home, m, idx, flow._handed(film))[:1]
    old = lambda hit: hit is not None and not next((c.payload.get('options') for c in Film(hit[0]).cards if c.id == hit[2]), None)  # a card of 8.0 has no options in it
    stray = next((t[0].split('-')[0] for t in words.TOKEN.finditer((words.facing(m) or [''])[-1]) if t[0][0] == 'K' and (t[0] not in idx or old(idx[t[0]]))), '')
    what = f'{last.card.code} {last.dead}' if last else f'{odd.split("-")[0]} 我发得不完整' if odd else f'前面那张 {stray} 不是现在算数的卡（升级以前发的，或者别处的）' if stray else '它前面不是一张卡，被别的话隔开了'
    tell = f'{what}。{"卡我重发一次，你再回" if waiting else f"{theirs[0].code} 我再发一次，觉得不对就回上面的编号" if theirs else "那时没有等着你回的卡"}'
    return _unbooked(home, m, word, [] if waiting else [Faced(home, c) for c in theirs], tell,
                     [f'{m.handle}：他回了编号，没记：{what}。' + ('把等着的卡原样发给他，放在消息的最后' if waiting else '那时没有等着他回的卡')], again=True, number=True)


def _only_numbers(home: Path, m: words.Message, word: int, asks: list[Faced], why: str, idx: dict) -> list[str]:
    """He said something, and here nobody may read it for the books. He is told so, and how to be booked: the number of a card, or one stop word.
    Words about the hand-over do one thing more: they put the hand card before him again, and it holds nothing until he has answered."""
    import flow
    film, house = Film(home), fm.same(home, fm.HOUSE)
    known = not house or bool(asks or _shown_here(home, m, idx, film.cards))  # else nobody's conversation, where no card of ours has ever stood
    waiting, push, like_a_stop, more = film.waiting() if known else [], list(asks), _like_a_stop(m.text), []
    if fixable := next((f for f in asks if f.card.kind == 'still'), None):
        more.append(f'他要是点名修一处，做成卡给他回编号：LMV.cmd show fix {fixable.card.shots[0]} --take 哪张 --part 哪里')
    if film.agreed_hand and ENDS_HAND.search(m.text):
        card = film.agreed_hand['card']
        with state_db.transaction(home):
            note(home, 'again', str(card.id), word)
        push.append(Faced(home, card))
        tell = f'这里只认卡上的编号。代办先停着，代办卡（{card.code}）我再发一次：回 1 接着做，回 2 到此为止'
        tell += '。显卡和交付也先不动；要整个停下，单打一个“停”字' if like_a_stop else ''
    else:
        if not waiting and not house:
            push += [Faced(home, c) for c in _shown_here(home, m, idx, flow._handed(film))[:1]]  # what was decided for him: his only way to say no to it is its number
        tell = ('这里只认卡上的编号，要改的、要办的我做成卡给你回。' if known else '这个对话还不是哪部片子的，只认卡上的编号；说的是哪部片子，到它的对话里说。') + '要停，单打一个“停”字'
        tell += ('；卡还在等你，回编号就行' if waiting else '') + ('；代办照旧在做，要收回就打“代办收回”' if film.hand and not like_a_stop else '')
    if like_a_stop:
        if not tell.startswith('这里只认卡上的编号。代办'):
            tell = '听着像要停，显卡和交付先不动。这里只认卡上的编号：要停，单打一个“停”字；不是要停，随便再说一句，我接着做' + ('；卡还在等你，回编号就行' if waiting else '')
        more.append('正在跑的已经停下，没用完的额度还在。等他再说一句')
    if agreed := _lists_before(m):
        tell += f'。你点过头的清单（{"、".join(a.card.code for a in agreed)}）先不照做，我再发一次卡'
        more += [f'清单要重新给他看：LMV.cmd show list --file "{a.card.payload["file"]}"' for a in agreed]
    return _unbooked(home, m, word, push, tell, [f'{m.handle}：他说了别的，程序没记（{why}）。照常回答他' + ('；他面前那张卡要重发' if push else ''), *more], again=known, hold=like_a_stop)


def _lists_before(m: words.Message) -> list:
    """The lists he had agreed to when he said this, and that this ends."""
    import house
    return [a for a in house.agreed_lists() if a.at < m.at]


def _waiting(home: Path) -> list[Card]:
    """Cards of this ledger he has been shown and has not answered."""
    film = Film(home)
    return [c for c in film.waiting() if c.id in film.seen]


def _unbooked(home: Path, m: words.Message, word: int, live: list[Faced], why: str, lines: list[str], again: bool = False, number: bool = False, hold: bool = False) -> list[str]:
    """A message the program dealt with by not booking it. `why`, with how to say it so that it is booked, is kept until he has been told; `lines` are for the AI.
    The cards he was looking at, and with `again` every card of this ledger that waits, go out to him once more: after the AI's answer they are no longer
    the end of what he reads. `number`: it was meant for a card, and once he has answered that card there is nothing left to tell."""
    cards = {(str(f.project), f.card.id) for f in live} | ({(str(home), c.id) for c in _waiting(home)} if again else set())
    with state_db.transaction(home):
        _heard(home, word, 'asked', {'quote': _short(m.text), 'why': why, 'cards': sorted(cards), **({'number': True} if number else {}), **({'hold': True} if hold else {})})
    _pushed(cards, m)
    return lines


def _pushed(cards: set[tuple[str, int]], m: words.Message) -> None:
    """These cards are no longer the end of what he reads: he has said something, and the AI will answer. Each goes out to him once more."""
    for ledger, card in sorted(cards):
        home = Path(ledger)
        if card in Film(home).resend:
            continue
        with state_db.transaction(home):
            note(home, 'asked', str(card), _word(home, m) if not fm.same(home, fm.HOUSE) or rows(home, 'SELECT 1 FROM user_words WHERE uuid=? AND said_utc=?', m.uuid, m.said_utc) else None)


def _others(project: Path, but: Card | None = None) -> set[tuple[str, int]]:
    return {(str(project), c.id) for c in _waiting(project) if but is None or c.id != but.id}


def _numbered(home: Path, m: words.Message, word: int, f: Faced, option: dict) -> list[str]:
    """His whole message is the number of this card, or the text of one of its options."""
    import flow
    sents = words.sentences(m.text) or [words.clean(m.text)]
    it = Item(1, len(sents), '', quote=' '.join(sents), ledger=f.project, card=f.card, verdict=option['verdict'], pick=option['pick'])
    if it.verdict in ('yes', 'pick') and (changed := flow.altered(f.card, it.pick if f.card.items else '')):
        return _unbooked(home, m, word, [], f'卡上的文件在你看过以后变了（{"、".join(changed[:3])}），我重新做卡给你看',
                         [f'{m.handle}：他回了 {f.card.code}，没记：给他看过以后文件又变了（{"、".join(changed[:3])}）。重新做卡给他看'])
    try:
        with state_db.transaction(f.project):
            there = flow._word(f.project, m)
            if not rows(f.project, 'SELECT 1 FROM entries WHERE word_id=?', there):
                _answer(f.project, m, there, it, '程序', '')
            _heard(f.project, there, 'booked', {'by': '程序', 'card': f.card.id})
    except Stop as exc:
        return _unbooked(home, m, word, [], str(exc), [f'{m.handle}：他回了 {f.card.code}，没记：{exc}'])
    except sqlite3.Error:  # nothing can be written now, so nothing is passed over either: the same words are read again next time
        raise
    except OSError as exc:
        if _about(exc, Path(m.path), f.project / 'state.db', home / 'state.db', fm.HOUSE):
            raise
        what = _gone(exc)  # it costs this one answer, not every command that comes after it, and not his next stop
        return _unbooked(home, m, word, [], f'{what}。{f.card.code} 还没有定', [f'{m.handle}：他回了 {f.card.code}，没记：{what}。找回那个文件，或者不带它重新做卡'])
    except Exception as exc:  # a fault of ours costs this one answer, not every command that comes after it
        import lmv
        return _unbooked(home, m, word, [], f'程序自己出错了，{f.card.code} 还没有定。等我说修好了，你再回一次',
                         [f'{m.handle}：他回了 {f.card.code}，没记：工具自己出错了（{type(exc).__name__}）。经过记在 {lmv.fault(exc)}，告诉用户，不要改工具'])
    if not fm.same(home, f.project):
        with state_db.transaction(home):
            _heard(home, word, 'booked', {'by': '程序', 'in': label(f.project)})
    _pushed(_others(f.project, f.card) | _others(home, f.card), m)
    return []


def _button(home: Path, m: words.Message, word: int, live: list[Faced], flat: str) -> list[str]:
    """He pressed a button under a question of the AI. A button can say no to the card in front of him, and it can say stop; it never says yes."""
    hits = [(f, o) for f in live if (o := _option(f.card, flat, numbers=False)) and o['verdict'] in ('no', 'none')]
    if len(hits) == 1:
        return _numbered(home, m, word, *hits[0])
    asks = [f for f in live if f.asks]
    if _like_a_stop(m.text):
        return _unbooked(home, m, word, asks, '听着像要停，显卡和交付先不动。按钮没记：要停，打一个“停”字；不是要停，随便打一句，我接着做',
                         [f'{m.handle}：他按的是按钮，听着像要停：正在跑的已经停下，没用完的额度还在。等他打一句'], again=True, hold=True)
    return _unbooked(home, m, word, asks, '按钮没记，打一句就行', [f'{m.handle}：他按的是按钮，程序不拿按钮当同意。让他打一句'], again=True)


def _stop(home: Path, m: words.Message, scope: str, span: tuple[int, int] | None = None, quote: str = '', by: str = '程序', reader: str = '') -> list[str]:
    """Stop. In a film's conversation: that film's unused grants and its hand card end, and “都停” ends those of every film. In nobody's conversation
    only “都停” ends grants. The job that is running ends in any case, whichever film it is for: the engine asks `stopped_since` every few seconds."""
    sents = words.sentences(m.text) or [words.clean(m.text)]
    how = span or (1, len(sents)), quote or ' '.join(sents), by, reader
    if scope == '全部' and not fm.same(home, fm.HOUSE):
        _stop_all(home, m, *how)
    _stop_here(home, m, scope, *how)
    return []


def _stop_all(home: Path, m: words.Message, span: tuple[int, int], quote: str, by: str, reader: str) -> None:
    """“都停”, in the machine's ledger, where every other film looks for it. Written before the film's own line: should the power fail in between,
    his words still wait in the film, and the rest is made up for."""
    house = _house()
    with state_db.transaction(house):
        there = _word(house, m)
        if not rows(house, "SELECT 1 FROM entries WHERE word_id=? AND kind='停'", there):
            _enter(house, m, there, '停', span, quote, '都停', detail={'scope': '全部', 'from': home.name}, by=by, reader=reader, silent=True)
        _heard(house, there, 'booked', {'by': by})


def _stop_here(home: Path, m: words.Message, scope: str, span: tuple[int, int], quote: str, by: str, reader: str) -> None:
    """The line of a stop in the ledger it was said in, and what it ends there."""
    said, everywhere, film_ledger, agreed = words.clean(quote)[:40], scope == '全部', not fm.same(home, fm.HOUSE), _lists_before(m)
    with state_db.transaction(home):
        word = _word(home, m)
        if rows(home, "SELECT 1 FROM entries WHERE word_id=? AND kind='停'", word):
            return
        tops = _tops(home)
        if film_ledger:
            could, handed = _running(home)
            note(home, 'stop', said, word)
            still, kept = _running(home)
            handed = handed and not kept
        if film_ledger and (still or kept) and not everywhere:  # typed before a yes that was read first: what he said last holds
            text = '停。' + (f'{"、".join(could - still)} 没用完的额度作废。' if could - still else '') + ('代办到此为止。' if handed else '')
            text += f'你后来又说了别的，照后来的算：{"、".join([*(f"{s} 的额度" for s in sorted(still)), *(["代办"] if kept else [])])}还在'
        elif film_ledger:
            text = ('都停。所有片子的显卡活都停下，这句以前的额度都不能用了' if everywhere else f'停。{home.name} 的显卡活停下，没用完的额度作废') + ('，代办也到此为止' if handed else '')
            text += '。要接着做，你开口就行，出图出视频我会再问你'
        else:
            text = '都停。所有片子的显卡活都停下，这句以前的额度都不能用了。要接着做，你开口就行' if everywhere else '停。正在跑的显卡活停下（这个对话还不是哪部片子的，额度没动）。要它别再开，打“都停”'
        text += f'。你点过头的清单（{"、".join(a.card.code for a in agreed)}）也先不照做，要做我再发卡' if agreed else ''
        _enter(home, m, word, '停', span, quote, text, detail={'scope': '全部' if everywhere else '这部' if film_ledger else '', 'made': _made(home, tops)}, by=by, reader=reader)
        _heard(home, word, 'booked', {'by': by})


def _running(home: Path) -> tuple[set[str], bool]:
    """What a stop would end in this film: (shots with a grant that can still be used, whether a hand card is in force)."""
    film = Film(home)
    return {g.shot for g in film.grants if film.spent(g) is None}, film.agreed_hand is not None


def _lately(home: Path) -> list[dict]:
    """The last things he typed in this ledger's conversations: when, what, whether it was booked or waits to be read, whether it sounded like a stop that nobody
    could book (`hold`), and when he was told so."""
    got = rows(home, '''SELECT w.id, w.text, h.id AS heard, h.result, h.detail_json, EXISTS(SELECT 1 FROM entries e WHERE e.word_id=w.id) AS entered
                        FROM user_words w LEFT JOIN heard h ON h.word_id=w.id WHERE w.id > ? ORDER BY w.id DESC LIMIT 20''', _era(home))
    if not got:
        return []
    film, out = Film(home), []
    told = {p['value']: p['at'] for p in film.policy if p['key'] == 'hold-told'}
    for r in got:
        if not words.by_client(r['text']):
            booked = bool(r['entered']) or r['result'] == 'booked'
            out.append({'at': film.said[r['id']], 'text': words.hide(words.clean(r['text']))[:40], 'booked': booked, 'told': told.get(f'H{r["heard"]}'),
                        'hold': not booked and bool(json.loads(r['detail_json'] or '{}').get('hold')), 'unread': r['heard'] is None and _like_a_stop(r['text'])})
    return out


def stopped_since(begun: datetime.datetime, unread: bool = False) -> str:
    """A stop he typed after `begun`, in any conversation and for any film, or what sounded like one and could not be booked: what he said. A line of his that a power
    cut tore counts as one. `unread`: also what sounds like a stop and still waits for an AI to read it; that AI may be the very one that waits for the engine."""
    for home in _ledgers():
        for r in rows(home, "SELECT e.quote, w.said_utc FROM entries e JOIN user_words w ON w.id=e.word_id WHERE e.kind='停' ORDER BY e.id DESC LIMIT 20"):
            if words.utc(r['said_utc']) > begun:
                return words.clean(r['quote'])[:40]
        for w in _lately(home):
            if w['at'] > begun and (w['hold'] or unread and w['unread']):
                return w['text']
    return '（有一句读不出来）' if any(words.utc(t['at']) > begun for t in _cache()['torn']) else ''


def _hold() -> tuple[Path | None, str]:
    """(ledger, his words): the last of them that sounded like a stop and that nobody could book, while he has not cleared it up: with something that was booked, or
    with any word typed after he was told of it. No grant ends by it; but nothing starts either."""
    late = [dict(w, home=home) for home in _ledgers() for w in _lately(home)]
    held = max((w for w in late if w['hold']), key=lambda w: w['at'], default=None)
    if held is None or any(w['at'] > held['at'] and (w['booked'] or held['told'] and w['at'] > held['told']) for w in late):
        return None, ''
    return held['home'], held['text']


def unclear() -> str:
    return _hold()[1]


def unbooked_since(at: datetime.datetime) -> str:
    """What he typed after `at`, in any conversation, that the program could not book: his words. What an AI has read, or what the client typed for him, is not among it."""
    for home in _ledgers():
        said = Film(home).said
        for r in rows(home, "SELECT w.id, w.text FROM user_words w JOIN heard h ON h.word_id=w.id WHERE h.result='asked' AND w.id > ? ORDER BY w.id DESC LIMIT 20", _era(home)):
            if said[r['id']] > at:
                return words.hide(words.clean(r['text']))[:40]
    return ''


def spoke_since(project: Path, at: datetime.datetime) -> bool:
    """Has he typed anything but a stop in this film's conversations since then? After a stop a GPU card may go out to him only then."""
    said = Film(project).said
    return any(said[r['id']] > at and not words.bare_stop(r['text']) and not words.by_client(r['text']) for r in rows(project, 'SELECT id, text FROM user_words'))


def unread_since(project: Path, at: datetime.datetime) -> str:
    """What he typed in this film's conversations since then that was not booked and that no AI has read for the books either: it may well be a no."""
    got, said = rows(project, "SELECT w.id, w.text, h.detail_json FROM user_words w JOIN heard h ON h.word_id=w.id WHERE h.result != 'booked' ORDER BY w.id DESC LIMIT 20"), Film(project).said
    return next((words.hide(words.clean(r['text']))[:40] for r in got if said[r['id']] > at and json.loads(r['detail_json']).get('by') not in ('模型', '客户端')), '')


def _era(ledger: Path) -> int:
    got = rows(ledger, "SELECT value FROM policy WHERE key='era9' ORDER BY id LIMIT 1")
    return int(json.loads(got[0]['value']).get('user_words', 0)) if got else 0


def _waiting_words(ledger: Path, late: bool = False) -> list[dict]:
    """What waits in this ledger for an AI to read it. In the machine's ledger it waits a day; `late`: what has waited longer."""
    got = rows(ledger, 'SELECT w.* FROM user_words w LEFT JOIN heard h ON h.word_id=w.id WHERE h.id IS NULL AND w.id > ? ORDER BY w.id', _era(ledger))
    if fm.same(ledger, fm.HOUSE):
        got = [r for r in got if (words.utc(now()) - words.utc(r['said_utc']) > LOOSE) == late]
    return got


def _message(row: dict) -> words.Message | None:
    return words.again(row['client'], row['source'], row['uuid'], row['said_utc'], row['question'])


def _settle(idx: dict) -> Iterator[tuple[Path, list[str]]]:
    """Messages that waited for a reading AI in a conversation where none may read any more."""
    for home in _ledgers():
        for row in _waiting_words(home):
            if (m := _message(row)) and closed(m):
                yield home, _handle(home, m, *_faced(m, idx), idx)


# ---------------------------------------------------------------- what has to reach him

def pending(project: Path) -> list[dict]:
    """His messages in this ledger that wait for the AI to read them: [{handle, at, sentences}]. While a film has some, its GPU stays shut."""
    if not (project / 'state.db').is_file() or not state_db.has_table(project, 'heard'):
        return []
    return [{'handle': words.Message(r['client'], r['session'], r['uuid'], r['said_utc'], '', r['question']).handle, 'at': words.utc(r['said_utc']),
             'sentences': words.sentences(r['text']) or [words.clean(r['text'])], 'button': r['question'] is not None} for r in _waiting_words(project)]


def pending_lines(project: Path) -> list[str]:
    out = []
    for home in dict.fromkeys([project, fm.HOUSE]):
        for p in pending(home):
            out.append(f'他说了话，还没处置（{p["handle"]}，{p["at"].astimezone():%m-%d %H:%M}' + ('，全机的账：说在没归片子的对话里，或者全机的卡前面' if fm.same(home, fm.HOUSE) else '') + '）：')
            out += [f'　{n} {s}' for n, s in enumerate(p['sentences'], 1)]
    return out + ([f'是你这个对话里他说的，读懂了就报给程序，一条消息报一次：{HOW}'] if out else [])


def line(project: Path) -> str:
    """The film's own mark. Sent once in a conversation, it makes that conversation the film's, card or no card."""
    got = rows(project, "SELECT value FROM policy WHERE key='line' ORDER BY id LIMIT 1")
    mark = got[0]['value'] if got else f'F{0 if fm.same(project, fm.HOUSE) else 1}-{secrets.token_hex(3)}'
    if not got:
        note(project, 'line', mark)
    return f'〔{mark} · {label(project)}〕'


def mark() -> None:
    """Write down which cards have really been put in front of him: the card's lines, whole, in something the AI said after the card was made,
    or after his last word that left it unanswered. For every ledger: a card of one film may be answered while another film's command runs."""
    import flow
    for home in _ledgers():
        film = Film(home)
        try:
            want = [c for c in [*film.waiting(), *flow._handed(film)] if c.id not in film.sent and (c.payload.get('options') or c.payload.get('handed')) and not flow.altered(c)]
        except OSError:  # another program holds a file of one of these cards: no reason to pass over what he typed
            continue
        since = {int(p['value']): p['at'] for p in sorted(film.policy, key=lambda p: p['id']) if p['key'] == 'asked'}
        seen = flow._relayed([(since.get(c.id) or words.utc(c.made), flow.card_text(film, c)) for c in want])
        try:
            for c, ok in zip(want, seen):
                if ok:
                    note(home, 'sent', str(c.id))
        except (sqlite3.Error, OSError):  # a film that cannot be written now is no reason to hold up the others: this is looked at again every time
            continue


def untold(project: Path | None = None) -> list[str]:
    """What the program said he must be told and that no AI has passed on yet: receipts of what was booked, and which words of his were not booked, why, and
    how to say them so that they are. Until it stands in a conversation, `next` repeats it and the GPU stays shut."""
    import flow
    owed: list[tuple[Path, str, datetime.datetime, str]] = []  # (ledger, key, since when, line)
    lost: list[tuple[Path, str, datetime.datetime, str, str]] = []  # (ledger, key, since when, his words, why they were not booked)
    holds: set[tuple[Path, str]] = set()  # of these: what sounded like a stop. What he types once he has read the line about it clears it up
    mine = [*([project] if project else []), fm.HOUSE]
    for home in dict.fromkeys([*mine, *filter(None, _hold()[:1])]):  # he may have gone on in the conversation of another film before anybody told him of the hold
        if not (home / 'state.db').is_file() or not state_db.has_table(home, 'entries'):
            continue
        film, all_of_it = Film(home), any(fm.same(home, x) for x in mine)
        told = {p['value'] for p in film.policy if p['key'] == 'told'}
        booked = {e['word_id']: words.utc(film.true(e['recorded_utc'])) for e in sorted(film.entries, key=lambda e: e['id'])}
        owed += [(home, f'E{e["id"]}', words.utc(film.true(e['recorded_utc'])), e['detail']['receipt']) for e in film.entries if all_of_it and f'E{e["id"]}' not in told and e['detail'].get('receipt')]
        for r in rows(home, "SELECT * FROM heard WHERE result='asked' AND id > ? ORDER BY id", _era_heard(home)):
            key, detail = f'H{r["id"]}', json.loads(r['detail_json'])
            if key in told or not detail.get('why') or r['word_id'] in film.unsaid or not (all_of_it or detail.get('hold')):
                continue
            if r['word_id'] in booked or detail.get('number') and _answered_since(film, r['word_id'], detail['cards']):
                note(home, 'told', key)  # nothing is left to tell
                continue
            lost.append((home, key, words.utc(film.true(r['recorded_utc'])), detail['quote'], detail['why']))
            holds |= {(home, key)} if detail.get('hold') else set()
        for p in film.policy:
            if all_of_it and p['key'] == 'skip' and (key := f'T{p["id"]}') not in told:
                detail, at = json.loads(p['value']), words.utc(film.true(p['recorded_utc']))
                if booked.get(p['word_id'], at) > at:  # read once more, and booked then
                    note(home, 'told', key)
                else:
                    lost.append((home, key, at, detail['quote'], detail['why']))
    if not owed and not lost:
        return []
    seen = flow._relayed([*((at, text) for _, _, at, text in owed), *((at, (f'“{quote}”', f'没记上：{why}')) for _, _, at, quote, why in lost)])
    for (home, key, *_), at in zip([*owed, *lost], seen):
        if at:
            note(home, 'told', key)
            if (home, key) in holds:
                fm.put(home, 'policy', key='hold-told', value=key, word_id=None, recorded_utc=at.isoformat())
    out = [text for (_, _, _, text), ok in zip(owed, seen) if not ok]
    for ledger, why in dict.fromkeys((str(r[0]), r[4]) for r in lost):  # several words with the same reason share one line
        left, later = [], 0
        for (home, key, _, quote, _), ok in reversed([(r, ok) for r, ok in zip(lost, seen[len(owed):]) if (str(r[0]), r[4]) == (ledger, why)]):
            if not ok and later >= QUOTED:
                note(home, 'told', key)  # the line had no room left for it, and said how many there were
            elif not ok:
                left.insert(0, quote)
            later += bool(ok)
        if left:
            out.append(''.join(f'“{q}”' for q in left[-QUOTED:]) + (f'等 {len(left)} 句' if len(left) > QUOTED else '') + f'没记上：{why}')
    return out


def _answered_since(film: Film, word: int, cards: list) -> bool:
    """He has answered one of these cards after he typed that."""
    return any(e['card_id'] == n and e['at'] > film.said[word] for p, n in cards for e in Film(Path(p)).entries)


def _era_heard(ledger: Path) -> int:
    got = rows(ledger, "SELECT value FROM policy WHERE key='era9' ORDER BY id LIMIT 1")
    return int(json.loads(got[0]['value']).get('heard', 0)) if got else 0


def resend(project: Path) -> list[str]:
    """The card that has to be put in front of him again, with the lines to send: one that waits, or else one he was only shown. One card ends one message: the first of them."""
    import flow
    film = Film(project)
    waiting = film.waiting()
    again = [c for c in [*waiting, *flow._handed(film)] if c.id in film.resend and not flow.altered(c)]
    if not again:
        return []
    c = again[0]
    head = f'这张卡还在等他回（{c.code} {c.title}）' if c in waiting else f'这张卡再给他看一次，不用等他回（{c.code} {c.title}）'
    return [f'{head}。把两条线中间的几行放在你这条消息的最后，一字不改发给他：\n---\n{flow.card_text(film, c)}\n---']


# ---------------------------------------------------------------- what the AI reports

def _find(handle: str) -> tuple[Path, dict] | None:
    """The message with this short name: (the ledger it lies in, its row). A ledger where it still waits comes first: a power cut may have let one book
    its part and another not."""
    hits = [(home, r) for home in _ledgers() for r in rows(home, 'SELECT * FROM user_words WHERE id > ? ORDER BY id DESC LIMIT 2000', _era(home))
            if words.Message(r['client'], r['session'], r['uuid'], r['said_utc'], '', r['question']).handle == handle]
    return next((h for h in hits if _waits(*h)), hits[0] if hits else None)


def _waits(home: Path, row: dict) -> bool:
    return not rows(home, 'SELECT 1 FROM heard WHERE word_id=?', row['id'])


def _parse(specs: list[str], count: int) -> list[Item]:
    """`1=同意`, `1-2=额度:S01,S02:each=3`, `3=吩咐+意见@全机`. Nothing in it is free text: what the AI thinks he meant cannot get into the books."""
    out: list[Item] = []
    for raw in specs:
        spec = raw.strip().replace('：', ':').replace('＝', '=').replace('＋', '+').replace('＠', '@')
        if spec == SKIP:
            out.append(Item(1, count, SKIP))
            continue
        hit = re.fullmatch(r'(\d+)(?:-(\d+))?=(.+)', spec)
        stop_unless(hit, f'“{raw}”看不懂。写成：{HOW}')
        first, last = int(hit[1]), int(hit[2] or hit[1])
        stop_unless(1 <= first <= last, f'“{raw}”的句号不对')
        stop_unless(last <= count, f'这条话没有第 {last} 句，一共 {count} 句。句号照 LMV.cmd next 打出来的写')
        body, _, target = hit[3].partition('@')
        for part in body.split('+'):
            kind, *args = [x.strip() for x in part.split(':')]
            args = [a for a in args if a]
            stop_unless(kind in (*KINDS, SKIP), f'不认识的种类“{kind}”。种类只有：{"、".join(KINDS)}，不用记的写 {SKIP}')
            if twin := next((o for o in out if kind == '先不做' == o.kind and (o.first, o.last, o.target) == (first, last, target.strip())), None):  # one line in the books for one sentence
                both = {'still', 'video'}
                stop_unless(set(twin.args) - both == set(args) - both, '一句里的 先不做 只记得下一笔，镜号要一样：先不做:still:video:S01,S02。两样的镜号不一样，写全镜号，回执上他看得见，不对会说')
                stop_unless(both & set(twin.args) and both & set(args) and not both & set(twin.args) & set(args), f'第 {first} 句同一个意思报了两次')
                twin.args += [a for a in args if a in both]
                continue
            out.append(Item(first, last, kind, args, target.strip()))
    return out


def _shots_in(arg: str) -> list[str] | None:
    flat = arg.upper().replace('，', ',').replace('、', ',')
    return flat.split(',') if re.fullmatch(rf'{SHOT}(,{SHOT})*', flat) else None


def _film_named(name: str) -> Path | None:
    return next((p for p in fm.films() if p.name.casefold() == name.casefold()), None)


def _marked(it: Item, m: words.Message, idx: dict) -> Path | None:
    """The ledger of the K or E number in a take-back. The whole mark says it; a bare number means the one of that number he was shown in this conversation.
    None: he was shown none, and the number is one of the film that is being talked about."""
    hit = next((h for a in it.args if (h := re.fullmatch(r'(?i)([KE]\d+)(-[0-9a-f]{6})?(?:/.*)?', a))), None) if it.kind == '收回' and not it.target else None
    if hit is None:
        return None
    name = hit[1].upper()
    if hit[2]:
        stop_unless(got := idx.get(name + hit[2].lower()), f'没有 {name}{hit[2]} 这个标记。照“我记成”那句最后的标记抄')
        return got[0]
    shown = {t: idx[t][0] for t in words.tokens(m)[0] if t.split('-')[0] == name and idx.get(t)}
    stop_unless(all(fm.same(p, q) for p in shown.values() for q in shown.values()),
                f'这个对话里有 {len(shown)} 个 {name}：{"、".join(f"{t}（{label(p)}）" for t, p in shown.items())}。弄清他说的是哪一个，写整个标记')
    return next(iter(shown.values()), None)


def _where(it: Item, m: words.Message, films: list[Path], idx: dict) -> Path:
    """The ledger a sentence that answers no card lands in: the film this conversation was about when he typed it, the machine's while it was no film's.
    Never a film the conversation was not about then, whatever it turned to afterwards."""
    if it.target == '全机':
        return _house()
    marked = _marked(it, m, idx)
    if not it.target and marked is None:
        return films[-1] if films else _house()
    card = re.fullmatch(r'(?i)K\d+(-[0-9a-f]{6})?', it.target)
    named = marked if marked is not None else next((idx[t][0] for t in idx if idx[t] and idx[t][1] == 'K' and (t == it.target or t.split('-')[0] == it.target.upper()) and any(fm.same(idx[t][0], f) for f in films)), None) if card else _film_named(it.target)
    stop_unless(named, f'@{it.target} 不是这个对话里的卡，也不是一部片子的名字。写 @片子名、@全机 或 @K号')
    stop_unless(fm.same(named, fm.HOUSE) or any(fm.same(named, f) for f in films),
                f'他打这句话的时候，这个对话还不是 {label(named)} 的（那以前对话里没发过它的卡、回执或接手行），不能把这句记到它上面。照字面记在全机账上（@全机）；要动 {label(named)}，到它的对话里让他说')
    return named


def _which(it: Item, live: list[Faced], faced: list[Faced], odd: str) -> Faced:
    """The card a sentence answers: it must stand at the end of what the AI said just before he typed, alive and unchanged."""
    if not live:
        why = f'{faced[-1].card.code} {faced[-1].dead}' if faced else f'对话里那张 {odd.split("-")[0]} 和程序打的不一样' if odd else '他这句话前面，你那段话的结尾不是一张卡（卡后面又说了别的，或者没发过卡）'
        raise Stop(f'{"修一处" if it.kind == "吩咐" else it.kind}是对着卡说的话，记不了：{why}。把卡原样发给他，放在消息的最后，等他再说。这一句现在写 {SKIP}，或者照它别的意思记')
    pool = [f for f in live if f.asks and it.kind != '这张不行'] or live  # a yes goes to the card that asked for one
    if it.target:
        t = it.target
        pool = [f for f in live if t == '全机' and fm.same(f.project, fm.HOUSE) or f.card.token == t or f.card.code == t.upper() or f.project.name.casefold() == t.casefold()]
        stop_unless(pool, f'他面前的卡里没有 @{t}：{"、".join(f"{f.card.code}（{label(f.project)}）" for f in live)}')
    stop_unless(len(pool) == 1, f'他面前并排着 {len(pool)} 张卡（{"、".join(f"{f.card.code} {label(f.project)}" for f in pool)}），写明这一句回的是哪张：@片子名 或 @K号')
    return pool[0]


def _check_on_card(it: Item, f: Faced, button: bool) -> None:
    """Turn what the AI reported about a card into an answer, or say why it cannot be one."""
    import flow
    card = f.card
    it.ledger, it.card = f.project, card
    stop_unless(not fm.opens(card), f'{NAMES[card.kind]}这张卡只收编号：让他回 1 或 2。这句写 {SKIP}')
    stop_unless(not button or it.kind == '这张不行', '按钮回答只能记成“这张不行”或者“停”。按钮没记，让他打一句')
    yes, fix = it.kind != '这张不行', it.kind == '吩咐'
    stop_unless(it.kind != '额度' or card.kind in ('gpu', 'trial', 'fix'), f'种类不对：额度只能记在额度卡上，他面前是 {card.code}（{NAMES[card.kind]}）。他点名要出图，就记 吩咐，再做额度卡：LMV.cmd show gpu still|video 镜号')
    stop_unless(not fix or card.kind == 'still', f'修一处只能对着定妆卡说，他面前是 {card.code}（{NAMES[card.kind]}）。这句照别的意思记，吩咐 后面不写 fix=')
    stop_unless(it.kind != '代办同意' or card.kind == 'hand', f'种类不对：代办同意只能记在代办卡上，他面前是 {card.code}（{NAMES[card.kind]}）。他说要交给你，就记 代办请求')
    options = card.payload.get('options') or []
    chosen = None
    for a in it.args:
        if (shots := _shots_in(a)) is not None:
            bad = [s for s in shots if s not in card.shots]
            stop_unless(not bad, f'{card.code} 上没有 {"、".join(bad)}')
            it.shots += shots
        elif hit := re.fullmatch(r'each=(\d{1,2})', a):
            stop_unless(yes and card.kind in ('gpu', 'trial') and 1 <= int(hit[1]) <= 12, 'each= 只能写在额度后面，1 到 12；不能比卡上的多')
            it.each = int(hit[1])
        elif hit := re.fullmatch(r'fix=(.+)', a):
            stop_unless(fix, f'fix= 不能跟在{it.kind}后面：他要修一处，就是这张还没过，不算同意。写成 吩咐:选哪张:fix=部位')
            stop_unless(hit[1] in flow.PART_EN, f'部位写：{"|".join(flow.PART_EN)}')
            it.parts.append(hit[1])
        elif re.fullmatch(r'\d{1,2}', a):
            chosen = next((o for o in options if o['n'] == int(a)), None)
            stop_unless(chosen, f'{card.code} 上没有第 {a} 个选项')
        else:
            chosen = next((o for o in options if a.casefold() in (o['pick'].casefold(), re.sub(r'\s+', '', o['text']).casefold()) and o['pick']), None)
            stop_unless(chosen, f'“{a}”看不懂。{it.kind} 后面能写：镜号（S01,S02）、选哪个（{"、".join(o["pick"] for o in options if o["pick"]) or "卡上的编号"}）、each=3')
    if not yes:
        stop_unless(not chosen or chosen['verdict'] in ('no', 'none'), '这张不行 后面不能跟一个同意的选项')
        it.verdict = 'none' if card.kind in RESULTS else 'no'
        return
    if fix:
        stop_unless(it.parts and chosen is not None and chosen['verdict'] == 'pick', '修一处要写明修哪张的哪里：吩咐:B:fix=左手')
        it.verdict, it.pick = 'fix', chosen['pick']
        flow.unchanged(card, it.pick)
        return
    if chosen is None:
        picks = [o for o in options if o['verdict'] in ('yes', 'pick')]
        stop_unless(len(picks) == 1, f'写明他选的是哪一个：{it.kind}:' + '|'.join(o['pick'] or str(o['n']) for o in picks))
        chosen = picks[0]
    stop_unless(chosen['verdict'] in ('yes', 'pick'), f'{chosen["text"]} 不是同意。记成 这张不行')
    it.verdict, it.pick = chosen['verdict'], chosen['pick']
    flow.unchanged(card, it.pick if card.items else '')


def _check_off_card(it: Item, ledger: Path) -> None:
    """The few things that may stand behind a sentence that answers no card; everything else is refused, so that no paraphrase gets into the books.
    In the machine's ledger a sentence is booked as it was said and touches no film: only a stop and the taking back of a hand-over reach the films from there."""
    kind, args, plan = it.kind, list(it.args), it.plan
    house, film = fm.same(ledger, fm.HOUSE), Film(ledger)
    nowhere = '他打这句话的时候这个对话还不是哪部片子的（或者你写了 @全机）：后面什么都不写，照字面记一笔，哪部片子的账都不动'
    if kind == '停':
        stop_unless(args in ([], ['全部']), '停 后面只能写 :全部')
        plan['scope'] = '全部' if args else '这部'
    elif kind == '先不做' or kind == '收回' and args[:1] == ['额度']:
        if kind == '先不做' and not args:  # said without “stills” or “videos” it would mean both; where he has agreed to a list or a master it may just as well be that
            import house as house_
            firm = [*(c for c in film.cards if c.kind == 'master' and (s := film.on(c, '')) and s.id > 0 and s.yes and not film.delivered), *(a.card for a in house_.agreed_lists())]
            stop_unless(not firm, '他说先别做的是哪一样？图或者视频，写 先不做:still、先不做:video（两样都是写 先不做:still:video）；是他点过头的这一张，写 ' + '、'.join(f'收回:{c.code}（{c.title}）' for c in firm))
        args = args[1:] if kind == '收回' else args
        plan['back'] = '额度' if kind == '收回' else ''
        if house:
            stop_unless(not args, f'{kind} 后面不能写镜号和 still、video。{nowhere}')
            plan['loose'] = True
            return
        whats = [a for a in args if a in ('still', 'video')]
        shots = [s for a in args if a not in ('still', 'video') for s in (_shots_in(a) or [None])]
        stop_unless(None not in shots and len(set(whats)) == len(whats), f'{kind} 后面写 :still 或 :video（两样都是写 :still:video），再跟镜号（:S01,S02）；都不写就是图和视频都先不出')
        bad = [s for s in shots if s not in film.shots]
        stop_unless(not bad, f'片子里没有 {"、".join(bad)}')
        plan.update(enough=[w for w in ('still', 'video') if w in whats or not whats], shots=shots or list(film.shots))
    elif kind == '代办请求':
        stop_unless(not args, '代办请求 后面什么都不写：范围和预算写在代办卡上，由他点头')
    elif kind == '收回':
        stop_unless(len(args) == 1, '收回 后面写清收回什么：:代办、:K7（他对那张卡的同意）、:K7/S02、:E12（记错的那一笔）、:同意（账上没有他点过头的卡时）、:额度、:吩咐')
        a = args[0]
        standing = [c for c in film.cards if c.kind not in NUMBER_ONLY and any((s := film.on(c, x)) and s.id > 0 and s.yes for x in c.slots)]
        if a == '代办':
            plan['had'] = [p.name for p in fm.films() if Film(p).agreed_hand] if house else [film.project.name] if film.agreed_hand else []
        elif a == '吩咐':
            pass
        elif hit := re.fullmatch(rf'(?i)K(\d+)(?:-[0-9a-f]{{6}})?(?:/({SHOT}(?:,{SHOT})*))?', a):
            card = next((c for c in film.cards if c.id == int(hit[1]) and (c.id not in film.void or any(film.on(c, s) for s in c.slots))), None)  # replaced: his yeses on it still count
            stop_unless(card, f'{label(ledger)} 没有 K{hit[1]} 这张卡。别的账上的卡，写 @片子名 或 @全机')
            stop_unless('-' not in a or a.split('/')[0].casefold() == card.token.casefold(), f'{label(ledger)} 的 K{hit[1]} 是 {card.token}，不是 {a.split("/")[0]}')
            shots = hit[2].upper().split(',') if hit[2] else list(card.slots)
            stop_unless(all(s in card.slots for s in shots), f'K{hit[1]} 上没有 {hit[2]}')
            stop_unless(card.kind not in NUMBER_ONLY, f'{NAMES[card.kind]}的同意要他在卡上回编号才能改')
            plan.update(card=card.id, shots=[s for s in shots if (last := film.on(card, s)) and last.yes])  # his yes, or what the AI decided for him. None: booked as said, nothing to undo
        elif hit := re.fullmatch(r'(?i)E(\d+)(?:-[0-9a-f]{6})?', a):
            entry = next((e for e in film.entries if e['id'] == int(hit[1])), None)
            stop_unless(entry, f'{label(ledger)} 的账上没有 E{hit[1]} 这一笔，或者它已经收回了。别的账上的，写 @片子名 或 @全机')
            stop_unless('-' not in a or a.casefold() == entry['token'].casefold(), f'{label(ledger)} 的 E{hit[1]} 是 {entry["token"]}，不是 {a}')
            # A rule is opened by a number on its card and by nothing else: neither his no nor his taking back of a yes can be undone from here.
            before = next((e for e in rows(ledger, 'SELECT * FROM entries') if e['id'] == entry['detail'].get('entry')), entry)
            closes = next((c for c in film.cards if c.id == before['card_id'] and fm.opens(c)), None)
            anew = '' if not closes else f'show rules {closes.payload["rule"]}' if closes.kind == 'rules' else 'show tools --open'
            stop_unless(not closes or before is entry and entry['kind'] == '同意', f'{closes and NAMES[closes.kind]}上改成认，要他在卡上回编号。再给他那张卡：LMV.cmd {anew}')
            plan['entry'] = entry['id']
        elif a == '同意':
            stop_unless(house or not standing, '收回哪张卡上的同意，要点明：收回:K号。现在算数的有：' + '、'.join(f'{c.code}（{c.title}）' for c in standing[-8:]) + '。他说的那一步不在里面，写 收回:不在账上')
            plan['loose'] = True  # booked as said: no film's conversation, or nothing he agreed to stands in this film (a card of the machine's is taken back by its number)
        elif a == '不在账上':
            stop_unless(not house, f'这个对话还不是哪部片子的，没有哪部的账可以查：写 收回:同意')
            plan.update(loose=True, back='同意', stands=[f'{c.code}（{c.title}）' for c in standing[-8:]])  # what he takes back never stood: said so, with what does stand
        else:
            raise Stop(f'“收回:{a}”看不懂。能写：:代办、:K7、:K7/S02、:E12、:同意、:额度、:吩咐')
        plan['back'] = plan.get('back') or a
    elif kind == '吩咐':
        stop_unless(len(args) <= 1 and all(re.fullmatch(r'order=(all-stills|one-first)', a) for a in args), '吩咐 后面最多写一样：order=all-stills（定妆全过了再出视频）或 order=one-first（先一张一条地试）；修一处写 吩咐:选哪张:fix=部位')
        if args:
            stop_unless(not house, f'order= 要落在一部片子上。{nowhere}')
            plan['order'] = args[0].split('=')[1]
    else:
        stop_unless(not args, f'{kind} 后面什么都不写')


def _off_card(ledger: Path, m: words.Message, word: int, it: Item, by: str, reader: str) -> tuple[str, list[str]]:
    """Book one sentence that answers no card. Returns (what he is told, what the agent does next)."""
    import flow
    import hand
    kind, plan, tops, hints = it.kind, it.plan, _tops(ledger), []
    said = f'“{_short(it.quote, 240)}”'  # whole, as good as always: what he said behind a “but” must not be what is left out
    house = fm.same(ledger, fm.HOUSE)
    untouched = '你说这句的时候这个对话还不是哪部片子的，所以哪部片子的账都没动；要动，到那部片子的对话里说' if house else '账上没有你点过头的卡，什么都没改'
    if 'stands' in plan:
        text = f'收回：{said}。我没在账上找到你说的那一步，没有什么可收回的，账没改。现在算数的：{"、".join(plan["stands"]) or "一张也没有"}'
    elif plan.get('loose'):
        text = f'{"先不做" if kind == "先不做" else "收回" + plan["back"]}：{said}。{untouched}'
    elif kind == '先不做' or plan.get('back') == '额度':
        for what in plan['enough']:
            note(ledger, 'enough', {'what': what, 'shots': plan['shots'], 'only': False}, word)
        every = plan['shots'] == list(Film(ledger).shots)
        names = '和'.join({'still': '定妆图', 'video': '视频'}[w] for w in plan['enough'])
        text = f'{"" if every else "、".join(plan["shots"]) + " 的"}{names}先不出：没用完的额度作废，别的照常。要出的时候你说，我再问你额度'
    elif kind == '代办请求':
        text = ('你想把片子交给我做' if house else '你想把这部片子交给我做') + '。要你在代办卡上点头才算：交哪几步、显卡预算多少，卡上写明'
        hints.append(('他打这句话的时候这个对话还不是哪部片子的：先弄清他说的是哪部（说不清就问他），再' if house else '') + '做代办卡给他点头：LMV.cmd show hand ' + ('--project 片子名 ' if house else '')
                     + '--steps 交给你的几步' + hand.how_much())
        if not house and (now_ := Film(ledger).agreed_hand):
            hints[-1] = f'他现在已经有一张在用的代办（{now_["card"].code}），照它接着做。他是要改范围或者预算：请他说一句收回代办，你报 收回:代办，再做新卡'
            text = f'你想把这部片子交给我做：已经有一张在用的代办（{now_["card"].code}），我照它接着做。要改范围或者预算，说“代办收回”，我重新做卡'
    elif kind == '收回' and plan['back'] == '代办':
        if not house:
            note(ledger, 'unhand', '', word)
        had = plan.get('had') or []
        text = (f'代办收回了：{"、".join(had)} 的' if house else '') + hand.OVER if had else '不代办：记下了。现在本来就没有在代办，每一步照常问你'
    elif kind == '收回' and 'card' in plan and not plan['shots']:
        card = next(c for c in Film(ledger).cards if c.id == plan['card'])
        text = f'{card.code}（{card.title}）上你没有点过头，没有什么可收回的，账没改'
    elif kind == '收回' and 'card' in plan:
        card = next(c for c in Film(ledger).cards if c.id == plan['card'])
        his, stood = any(Film(ledger).on(card, s).id > 0 for s in plan['shots']), set() if house else flow.stands(ledger)
        got = {s: flow._apply_reply(ledger, Film(ledger), flow.Reply(card.id, s, 'none' if card.kind in RESULTS else 'no', note=words.clean(it.quote)[:200]), word) for s in plan['shots']}
        if not house:
            flow.mirror(ledger)
        text = ('你对它的同意收回了：' if his else '我替你定的那一步不算了：') + (next(iter(got.values())) if len(got) == 1 else f'{card.code} {flow._together({s: t.removeprefix(f"{card.code} {s} ") for s, t in got.items()})}') + ('' if house else flow.fell(ledger, stood, {(card.kind, s) for s in plan['shots']}))
    elif kind == '收回' and 'entry' in plan:
        entry = next(e for e in Film(ledger).entries if e['id'] == plan['entry'])
        text = flow.take_back(ledger, entry, word)
        if not fm.same(ledger, fm.HOUSE):
            flow.mirror(ledger)
    elif kind == '收回':
        if not house:
            note(ledger, 'clip_order', '', word)
        text = f'以前的吩咐不算了：{said}'
    elif kind == '吩咐':
        if plan.get('order'):
            note(ledger, 'clip_order', 'all-stills' if plan['order'] == 'all-stills' else '', word)
        text = f'吩咐：{said}' + ({'all-stills': '。定妆全部过了再出视频', 'one-first': '。先一张定妆、一条视频地试，过了再做别的'}.get(plan.get('order'), ''))
    else:
        text = f'意见：{said}。记下了，不改已经定的'
    text += plan.get('lists', '')
    detail = {'made': _made(ledger, tops), **{k: v for k, v in plan.items() if k in ('back', 'order', 'enough', 'shots', 'card', 'entry', 'scope', 'loose', 'had')}}
    return _enter(ledger, m, word, kind, (it.first, it.last), it.quote, text, detail=detail, by=by, reader=reader), hints


def book(handle: str, specs: list[str]) -> list[str]:
    """The reading AI reports what one message of his means, sentence by sentence. The program checks: that he typed it, that it is this film's
    conversation, that the card it answers stood right before it, alive and unchanged; then it books, and prints what he is to be told."""
    try:
        return _book(handle, specs)
    except words.Held as exc:  # the log is only read before anything is booked
        raise Stop(f'对话记录 {Path(str(exc.filename)).name} 现在读不了（别的程序占着它），核不了这句话的出处，什么都没记。等几秒，再跑同一条命令') from exc
    except OSError as exc:
        if not exc.filename:
            raise
        raise Stop(f'没记上：{_gone(exc)}。告诉他是哪个文件。找回来了，再跑同一条命令；找不回来，这一句写 不记，再不带它重新做卡给他') from exc


PASSED_OVER = '当成问话或者闲聊，账上什么都没动。是要办的事，再说一句要办什么'


def _book(handle: str, specs: list[str]) -> list[str]:
    import flow
    found = _find(handle)
    stop_unless(found, f'找不到 {handle} 这条话。号照 LMV.cmd next 打出来的写')
    home, row = found
    m = _message(row)
    if m is None or m.text != row['text']:
        if _waits(home, row):
            with flow.alone('hear.lock'):
                _lost(_cache(), [(home, row)])
        raise Stop(f'{handle} 这条话在对话记录里读不到了，记不了。再跑一次 LMV.cmd next，照它说的问他')
    m = replace(m, at=Film(home).said[row['id']])  # the hour that counts, should the clock have been wrong
    if why := closed(m):
        raise Stop(f'{why}。让他回卡上的编号；程序自己会记')
    if (had := _booked(m)) and not _waits(home, row):
        raise Stop(f'{handle} 这条话处置过了，已经记成 {had}。记错了由他说，再报 收回:E号')
    sents = words.sentences(m.text) or [words.clean(m.text)]
    items = _parse(specs, len(sents))
    stop_unless(items, f'写明每一句是什么：{HOW}')
    idx = _index()
    films, _ = _bound(m, idx)
    faced, odd = _faced(m, idx)
    live, button = [f for f in faced if f.live], m.question is not None
    for it in items:
        it.quote = ' '.join(sents[it.first - 1:it.last])
        if it.kind == SKIP:
            continue
        if it.kind in ON_CARD or it.kind == '吩咐' and any(a.startswith('fix=') for a in it.args):
            _check_on_card(it, _which(it, live, faced, odd), button)
            if it.card.kind in NO_WAY_BACK and it.verdict in ('yes', 'pick') and unproven(m):
                raise Stop(f'{NAMES[it.card.kind]}这张卡，点头只收编号：做了收不回来，读他话的 AI 又没考过。让他回 1；这句写 {SKIP}')
        else:
            stop_unless(not button or it.kind == '停', '按钮回答只能记成“这张不行”或者“停”。按钮没记，让他打一句')
            it.ledger = _where(it, m, films, idx)
            _check_off_card(it, it.ledger)
    covered = {n for it in items for n in range(it.first, it.last + 1)}  # no sentence is left out in silence: neither the second half of “可以，但是……” nor a “先别出” behind a remark
    missing = [n for n in range(1, len(sents) + 1) if n not in covered]
    stop_unless(not missing, f'第 {"、".join(map(str, missing))} 句还没处置（{"；".join(sents[n - 1][:20] for n in missing)}）。整条每一句都要报：记成什么，或者写 {SKIP}')
    seen = set()
    for it in items:
        key = (it.first, it.last, _kind_on(it.card, it.verdict) if it.card else it.kind, ','.join(it.shots), str(it.ledger))
        stop_unless(it.kind == SKIP or key not in seen, f'第 {it.first} 句同一个意思报了两次')
        seen.add(key)
    if (agreed := _lists_before(m)) and (it := next((it for it in items if it.card is None and it.kind in ('吩咐', '意见', '先不做', SKIP)), None)) and not any(it.kind in ('停', '收回') for it in items):
        it.plan['lists'] = f'。你点过头的清单（{"、".join(a.card.code for a in agreed)}）照旧要做，不做了就说一声'  # he may have meant that, and what is deleted does not come back
    reader = f'{m.client}/{words.model_of(m)}'
    how = lambda it: ((it.first, it.last), it.quote, '模型', reader)
    out, hints, ledgers = [], [], list(dict.fromkeys(str(it.ledger) for it in items if it.ledger))
    done = [p for p in ledgers if had and any('from' not in json.loads(e['detail_json']) for e in _entries(Path(p), m))]  # had its part when the power failed
    for it in items:
        if it.kind == '停' and it.plan['scope'] == '全部' and not fm.same(it.ledger, fm.HOUSE):
            _stop_all(it.ledger, m, *how(it))
    for ledger in map(Path, sorted((p for p in ledgers if p not in done), key=lambda p: fm.same(Path(p), home))):  # the ledger the message lies in comes last: until then it still waits
        with state_db.transaction(ledger):
            word = flow._word(ledger, m)
            for it in sorted((it for it in items if it.ledger and fm.same(it.ledger, ledger)), key=lambda it: it.kind == '停'):  # what a stop ends has to be there first
                if it.card is not None:
                    out.append(_answer(ledger, m, word, it, '模型', reader))
                elif it.kind == '停':
                    _stop_here(ledger, m, it.plan['scope'] if not fm.same(ledger, fm.HOUSE) or it.plan['scope'] == '全部' else '', *how(it))
                else:
                    receipt, more = _off_card(ledger, m, word, it, '模型', reader)
                    out.append(receipt)
                    hints += more
            _heard(ledger, word, 'booked', {'by': '模型', 'reader': reader})
    known = {json.loads(p['value'])['quote'] for p in rows(home, "SELECT value FROM policy WHERE key='skip' AND word_id=?", row['id'])}
    if rows(home, "SELECT 1 FROM heard WHERE word_id=? AND result='asked'", row['id']):  # he was told of the whole message already
        known |= {_short(it.quote) for it in items}
    with state_db.transaction(home):
        _heard(home, row['id'], 'booked' if any(it.kind != SKIP for it in items) else 'nothing', {'by': '模型', 'reader': reader})
        for it in items:
            if it.kind == SKIP and (quote := _short(it.quote)) not in known:
                known.add(quote)
                note(home, 'skip', {'quote': quote, 'why': PASSED_OVER + it.plan.get('lists', '')}, row['id'])
    pushed = {(str(f.project), f.card.id) for f in live if any(c.id == f.card.id for c in Film(f.project).waiting())}  # what he has not answered with this is no longer the end of what he reads
    for ledger in dict.fromkeys([str(home), *ledgers]):
        if not fm.same(Path(ledger), fm.HOUSE):
            pushed |= _others(Path(ledger))
    _pushed(pushed, m)
    told = untold(home if not fm.same(home, fm.HOUSE) else None)
    lines = [f'{TELL}{t}' for t in dict.fromkeys([*[o for o in out if o], *told])]
    lines += hints or ([] if lines else ['没有要记的，他也已经知道：这条话处置完了'])
    left = [f for f in live if any(c.id == f.card.id for c in Film(f.project).waiting())]
    half = [f for f in left if any(it.card is not None and it.card.id == f.card.id and fm.same(it.ledger, f.project) for it in items)]
    for f in half:
        lines.append(f'{f.card.code} 记了一部分，{"、".join(Film(f.project).open(f.card))} 他还没说。问他这几镜，再把卡放在消息最后重发')
    if len(half) < len(left):  # he spoke in front of a card and it still waits: he has to hear at once that it was not booked, why, and how to answer
        lines.append(f'{"、".join(f.card.code for f in left if f not in half)} 还在等他回：他这句话没记成对它的回答。回他的时候先说清为什么没记（带着保留的、没答卡上问的那件事的、答的是别的，都不算同意）和怎么回就能记上，再把卡放在消息最后重发')
    again = [line for ledger in dict.fromkeys([str(home), *ledgers, *(str(f.project) for f in left)]) for line in resend(Path(ledger))[:1]]
    return lines + again[:1]  # one card ends one message
