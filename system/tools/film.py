"""Where a film stands. One class reads the ledger and the files; one question answers every caller: `film.why(step, shot)`.

A step stands when three things hold: the user's LAST word on it is a yes; what that yes was about has not changed by one
character; the step it rests on stands. Making cards, the GPU, the cut, the master, the delivery and `next` all ask here.
Why one place: when each of them kept its own idea of "approved", a refused still could still become a clip (red team, 2026-12-23).
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import datetime
from functools import cached_property
import hashlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

import state_db
import words

ROOT = Path(__file__).resolve().parents[2]
SYS = ROOT / 'system'
JOBS = ROOT / 'var' / 'jobs'

STEPS = ('song', 'idea', 'animatic', 'sheets', 'refs', 'still', 'clip', 'sample', 'cut', 'fx', 'master')
GATES = {'song': 1, 'idea': 2, 'animatic': 3, 'sheets': 4, 'still': 5, 'clip': 6, 'cut': 7, 'fx': 8, 'master': 9}
NAMES = {
    'song': '①段落', 'idea': '②创意', 'animatic': '③动态分镜', 'sheets': '④单子', 'refs': '参考图包', 'still': '⑤定妆', 'clip': '⑥视频',
    'sample': '30 秒样片', 'cut': '⑦粗剪', 'fx': '⑧图形和特效', 'master': '⑨成片', 'gpu': '用显卡', 'trial': '技术试拍', 'drop': '不拍了',
    'tools': '工具更新', 'hand': '代办', 'rules': '规矩', 'carry': '以前点过的头', 'who': '给谁看', 'list': '清单', 'fix': '修一处',
}
RESTS = {'idea': 'song', 'animatic': 'idea', 'sheets': 'animatic'}
PARTS = {'分镜': 'shot', '造型': 'look', '舞台': 'stage', '灯光': 'lights'}
PICKED = {'still': 'still', 'video': 'clip'}
GRANT_DAYS = 7
SAMPLE_S = 30.0


class Stop(ValueError):
    """The line stops here; the text says why and what comes next."""


def stop_unless(value: Any, message: str) -> None:
    if not value:
        raise Stop(message)


# ---------------------------------------------------------------- ledger

def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def digest(*parts: Any) -> str:
    return hashlib.sha256('\n'.join(p if isinstance(p, str) else dumps(p) for p in parts).encode()).hexdigest()


_SHAS: dict[tuple, str] = {}


def sha(path: str | Path) -> str:
    """Fingerprint of a file. Only a big file that has lain still is remembered: this disk's clock is too coarse to tell two quick edits apart."""
    stat = Path(path).stat()
    if stat.st_size < 4 << 20 or time.time() - stat.st_mtime < 5:
        return state_db.sha256_file(path)
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _SHAS:
        _SHAS[key] = state_db.sha256_file(path)
    return _SHAS[key]


def black_on_purpose(edit: Mapping) -> set[int]:
    """The frames that are black because the edit list says so: a dip to black between two shots, and the tail after the song. All programs ask here."""
    total = int(edit.get('total_frames') or 0)
    out = set(range(total - int(edit.get('tail_frames') or 0), total))
    for clip in edit.get('clips') or []:
        way = clip.get('transition_out') or {}
        if way.get('type') == 'dip_to_black':
            cut, n = int(clip['out_frame']) + int(clip['frames']), int(way.get('frames') or 0)
            out |= set(range(cut - n // 2, cut - n // 2 + n))
    return out


def content(path: str | Path) -> str:
    """Fingerprint of what a file says: a JSON file may be laid out anew without counting as changed."""
    path = Path(path)
    if path.suffix.lower() != '.json':
        return sha(path)
    try:
        return digest(json.loads(path.read_text('utf-8-sig')))
    except ValueError:
        return sha(path)


def read_json(path: str | Path, what: str) -> Any:
    """A file somebody wrote by hand or that the film cannot do without: when it cannot be read, say which one and where."""
    path = Path(path)
    stop_unless(path.is_file(), f'{what}不见了：{path}')
    try:
        return json.loads(path.read_text('utf-8-sig'))
    except ValueError as exc:
        where = f'第 {exc.lineno} 行' if isinstance(exc, json.JSONDecodeError) else '里面不是文字'
        raise Stop(f'{what}读不出来（{where}）：{path}') from exc


def recall(path: str | Path) -> dict:
    """A file the program wrote for itself and can write again. One that a power cut tore counts as not written."""
    try:
        got = json.loads(Path(path).read_text('utf-8'))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def save_json(path: str | Path, value: Any) -> None:
    """The whole new file or the old one, never half of it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    half = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    with half.open('w', encoding='utf-8', newline='\n') as handle:
        handle.write(json.dumps(value, ensure_ascii=False, indent=1) + '\n')
        handle.flush()
        os.fsync(handle.fileno())
    for wait in range(40):
        try:
            os.replace(half, path)
            return
        except PermissionError:  # another program is reading it this very moment
            time.sleep(0.05)
    os.replace(half, path)


@contextmanager
def _db(project: Path, write: bool = False):
    conn = state_db.connect(project, init_schema=write)
    try:
        yield conn
    finally:
        conn.close()


def song_frames(samples: int) -> int:
    """How many frames a song of that many samples (48 kHz) fills; the last one may hold a piece of sound only. This is the only place that counts them:
    rounded down in one program and up in another, a film was one frame short, and only the last step said so (2026-12-23)."""
    return -(-int(samples) // 2000)


def turned(clip: Sequence[int], size: Sequence[int]) -> bool:
    """A tall clip in a wide film, or the other way round: two thirds of the picture would be cut off."""
    return (clip[0] - clip[1]) * (size[0] - size[1]) < 0


def rows(project: Path, sql: str, *args: Any) -> list[dict]:
    with _db(project) as conn:
        return [dict(r) for r in conn.execute(sql, args)]


def put(project: Path, table: str, **values: Any) -> int:
    names = ', '.join(values)
    with state_db.transaction(project), _db(project, write=True) as conn:
        cur = conn.execute(f'INSERT INTO {table}({names}) VALUES ({", ".join("?" * len(values))});', tuple(values.values()))
        state_db._append_event(conn, table, str(cur.lastrowid), now(), 'flow.py')
        return int(cur.lastrowid)


def note(project: Path, key: str, value: Any = '', word: int | None = None) -> None:
    put(project, 'policy', key=key, value=value if isinstance(value, str) else dumps(value), word_id=word, recorded_utc=now())


# ---------------------------------------------------------------- what the ledger holds

@dataclass(frozen=True)
class Card:
    id: int
    token: str
    kind: str
    shots: tuple[str, ...]
    payload: dict = field(hash=False)
    question: str
    board: str
    made: str

    @property
    def code(self) -> str:
        return f'K{self.id}'

    @property
    def title(self) -> str:
        return ' '.join(x for x in ('、'.join(self.shots) if len(self.shots) < 4 else f'{len(self.shots)} 镜', NAMES[self.kind]) if x)

    @property
    def slots(self) -> tuple[str, ...]:
        """What the user answers separately: every shot, or the card as a whole."""
        return self.shots or ('',)

    @property
    def items(self) -> list[dict]:
        return self.payload.get('items', [])

    def item(self, label: str) -> dict:
        return next(i for i in self.items if i['label'] == label)

    def bind(self, shot: str = '') -> dict:
        return self.payload['bind'][shot]


@dataclass(frozen=True)
class Said:
    """One thing the user said about one card (and one shot on it)."""
    id: int
    card: Card
    shot: str
    verdict: str
    pick: str
    note: str
    word: int
    at: datetime.datetime

    @property
    def yes(self) -> bool:
        return self.verdict in ('yes', 'pick')


@dataclass(frozen=True)
class Grant:
    id: int
    what: str
    origin: str
    shot: str
    each: int
    card: int | None
    word: int
    at: datetime.datetime
    detail: dict = field(hash=False)
    struck: bool = False  # he said that this was booked wrongly


@dataclass(frozen=True)
class Shoot:
    id: int
    grant: int
    what: str
    shot: str
    job: str
    klass: str
    recipe: dict = field(hash=False)
    ok: bool | None
    sha: str | None


@dataclass(frozen=True)
class Block:
    """Why a step does not stand. `hard`: the user's own word changed, so nothing that rested on it returns by itself."""
    text: str
    hard: bool = False


def _sheet():
    import sheet
    return sheet


def recipe_sha(recipe: dict) -> str:
    """What the picture or the clip depends on, and nothing else on the sheet."""
    keep = ('prompt', 'width', 'height', 'steps', 'weight', 'control', 'start', 'frames', 'profile', 'mode')
    return digest({k: recipe[k] for k in keep if k in recipe}, [r['sha256'] for r in recipe.get('refs', [])])


def ref_sha(ref: dict) -> str:
    """A reference picture is approved with its job: the same file in another role is another reference."""
    return digest([ref['sha256'], ref['role'], ref.get('covers'), ref.get('eyes'), ref.get('note')])


def gone_bad(what: str, path: Path, otherwise: str) -> str:
    """A file that is lost or is no longer what it was: which one, and both ways out."""
    return f'{what}{"被改过了" if path.is_file() else "不见了"}：{path}。把原来的文件放回去；找不回来，就{otherwise}'


def files_of(item: dict) -> list[tuple[Path, str]]:
    """Every file behind a result, with its fingerprint. A clip is two: the edit cuts candidate.mp4, the user watched master.mp4."""
    path = Path(item['path'])
    return [*([(path.with_name('candidate.mp4'), item['shas'][0])] if path.name == 'master.mp4' else []), (path, item['shas'][-1])]


class Film:
    """A snapshot. Make a new one after anything was written."""

    def __init__(self, project: Path, *, old: bool = False):
        """`old`: count what 8.0 booked as well. Only the card that asks him whether those steps still stand looks at the film that way."""
        self.project, self.old = project, old
        with _db(project) as conn:
            self._read(conn)
        self.fallen = {p['answer']: p['why'] for p in (json.loads(p['value']) for p in self.policy if p['key'] == 'fell') if p.get('word') not in self.unsaid}
        self._why: dict[tuple[str, str], Block | None] = {}
        self._recipes: dict[tuple[str, str], str] = {}

    def _read(self, conn: Any) -> None:
        """Everything from one moment: a second session may write while we read."""
        if not conn.in_transaction:
            conn.execute('BEGIN')

        def get(sql: str) -> list[dict]:
            return [dict(r) for r in conn.execute(sql)]

        policy = get('SELECT * FROM policy ORDER BY id')
        self.true, mine = true, _ = _hours(policy)
        spoken = get('SELECT id, client, said_utc, text, question FROM user_words')
        self.said = said = {r['id']: words.utc(mine.get(r['id']) or true(r['said_utc'])) for r in spoken}
        # What 8.0 booked does not count in 9.0: its reader took words for what they were not. Those rows stay where they are, unread.
        marks = [json.loads(p['value']) for p in policy if p['key'] == 'era9']
        era = {} if self.old or not marks else marks[0]
        new = lambda table, row: row['id'] > era.get(table, 0)
        policy = [p for p in policy if new('policy', p) or p['key'] in KEPT]
        for p in policy:
            p['at'] = said.get(p['word_id']) or words.utc(true(p['recorded_utc']))
        begun = next((true(p['value']) for p in policy if p['key'] == 'opened'), None)
        self.opened = words.utc(begun) if begun else None
        self.stamps = {*([begun] if begun else []), *(true(p['recorded_utc']) for p in policy), *(true(r['made_utc']) for r in get('SELECT made_utc FROM cards')),
                       *(true(r['said_utc']) for r in spoken if r['id'] not in mine),
                       *(true(r['recorded_utc']) for t in ('entries', 'heard', 'ai_decisions') if self._has(conn, t) for r in get(f'SELECT recorded_utc FROM {t}'))}
        # What he said was booked wrongly. None of it counts, and what fell because of it stands again.
        self.unsaid, struck = state_db.taken_back(policy)
        self.void = {int(p['value']) for p in policy if p['key'] == 'void-card'}
        # When he typed something in this film's conversations that is no stop. After a stop the film waits for exactly that: for him to open his mouth.
        self.spoke = sorted(said[r['id']] for r in spoken if r['id'] > era.get('user_words', 0) and r['question'] is None and r['id'] not in self.unsaid
                            and not words.bare_stop(r['text']) and not words.by_client(r['text']))
        # A stop holds for the film it was said in. “都停”, said anywhere, holds for every film: those are kept in the machine's own ledger.
        # All of it in the order he said it, not the order it was read in.
        # A stop he takes back holds the film up no longer. What it ended stays ended: he was told so, and nothing runs on the GPU without a new yes.
        for p in policy:
            p['back'] = p['id'] in struck.get('policy', ())
        self.policy = sorted([*(p for p in policy if p['word_id'] not in self.unsaid and (p['key'] == 'stop' or not p['back'])),
                              *_all_stops(self.project)], key=lambda p: (p['at'], p['id']))
        state = {p['value']: p['key'] for p in policy if p['key'] in ('broken', 'whole')}
        self.broken = {job for job, key in state.items() if key == 'broken'}  # finished results whose files a power cut destroyed later
        here = str(self.project.resolve())
        self.homes = homes = [p['value'] for p in policy if p['key'] == 'home' and p['value'] != here]

        def named(text: str, mark: str) -> str:
            """The folder was renamed: cards written under the old name mean the same files under the new one."""
            for home in homes:
                text = text.replace(home.replace('\\', mark) + mark, here.replace('\\', mark) + mark)
            return text

        self.cards = [
            Card(r['id'], r['token'], r['kind'], tuple(json.loads(r['shots_json'])), json.loads(named(r['payload_json'], '\\\\')), r['question'], named(r['board'], '\\'), true(r['made_utc']))
            for r in get('SELECT * FROM cards ORDER BY id')
        ]
        by_id = {c.id: c for c in self.cards}
        self.void |= {c.id for c in self.cards if c.id <= era.get('cards', 0)}  # a card of 8.0 asks nothing any more; his yes on it may be carried over
        self.answers = sorted(
            (Said(r['id'], by_id[r['card_id']], r['shot'], r['verdict'], r['pick'], r['note'], r['word_id'], said[r['word_id']])
             for r in get('SELECT * FROM answers') if new('answers', r) and r['word_id'] not in self.unsaid and r['id'] not in struck.get('answers', ())), key=lambda a: (a.at, a.id))
        self.entries = sorted((dict(r, at=said[r['word_id']], detail=json.loads(r['detail_json'])) for r in get('SELECT * FROM entries')
                               if r['word_id'] not in self.unsaid and r['id'] not in struck.get('entries', ())), key=lambda e: (e['at'], e['id'])) if self._has(conn, 'entries') else []
        # What the AI decided for him on a hand card: kept apart from his answers, with a negative number, and never turned into one.
        made = [] if not self._has(conn, 'ai_decisions') else get('SELECT * FROM ai_decisions ORDER BY id')
        hands = {e['id']: e for e in self.entries if e['kind'] == '代办同意'}
        self.ai = [Said(-r['id'], by_id[r['card_id']], r['shot'], r['verdict'], r['pick'], r['why'], hands[r['hand_id']]['word_id'], words.utc(true(r['recorded_utc'])))
                   for r in made if r['hand_id'] in hands and r['card_id'] in by_id]
        self.decisions = sorted([*self.answers, *self.ai], key=lambda a: (a.at, a.id))
        self.grants = sorted(
            (Grant(r['id'], r['what'], r['origin'], r['shot'], r['each_max'], r['card_id'], r['word_id'], said[r['word_id']], json.loads(r['detail_json']),
                   r['word_id'] in self.unsaid or r['id'] in struck.get('grants', ())) for r in get('SELECT * FROM grants')
             if new('grants', r) and r['origin'] in ('card', 'repair')), key=lambda g: (g.at, g.id))  # leave comes from cards alone
        self.shoots = [
            Shoot(r['id'], r['grant_id'], r['what'], r['shot'], r['job'], r['kind_class'], json.loads(r['recipe_json']),
                  None if r['ok'] is None else bool(r['ok']) and r['job'] not in self.broken, r['sha256'])
            for r in get('SELECT s.*, e.ok, e.sha256 FROM shoots s LEFT JOIN shoot_ends e ON e.shoot_id=s.id ORDER BY s.id')
        ]

    @staticmethod
    def _has(conn: Any, table: str) -> bool:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None

    # ------------------------------------------------ small questions

    def last_policy(self, *keys: str) -> dict | None:
        return max((p for p in self.policy if p['key'] in keys), key=lambda p: (p['at'], p['id']), default=None)

    @cached_property
    def agreed_hand(self) -> dict | None:
        """The hand card he said yes to, while it holds: {'id', 'card', 'steps', 'budget', 'at', 'since', 'word'}. It ends with his stop, with his word that he
        takes it back, with his no on a hand card, and with his no to the rule that let ⑤ ⑥ and the GPU be handed over. What the AI had decided until then
        stays decided."""
        got = next((e for e in reversed(self.entries) if e['kind'] == '代办同意'), None)
        card = next((c for c in self.cards if got and c.id == got['card_id'] and c.kind == 'hand'), None)
        if card is None or any(p['key'] in ('stop', 'unhand') and p['at'] >= got['at'] for p in self.policy):
            return None
        steps, budget = tuple(card.payload['steps']), dict(card.payload['budget'])
        if spends(steps, budget) and ((since := rule_since('hand')) is None or got['at'] < since):  # opened again later, the rule brings no older hand-over back
            return None
        first = min(e['at'] for e in self.entries if e['kind'] == '代办同意' and e['card_id'] == card.id)
        return {'id': got['id'], 'card': card, 'steps': steps, 'budget': budget, 'at': got['at'], 'since': first, 'word': got['word_id']}

    @cached_property
    def hand(self) -> dict | None:
        """The hand-over that work goes on under. None as well while its card is before him once more: he spoke of it where only numbers are taken, and
        until he has answered nothing is decided for him and no budget is spent."""
        return None if self.agreed_hand is None or self.asked_again(self.agreed_hand['card']) else self.agreed_hand

    def asked_again(self, card: Card) -> bool:
        """He spoke of handing over after his yes to this hand card, in a conversation that takes numbers only: his answer to it is wanted once more."""
        if card.kind != 'hand' or self.agreed_hand is None or self.agreed_hand['card'].id != card.id:
            return False
        last = self.on(card)
        return any(p['key'] == 'again' and p['value'] == str(card.id) and (last is None or p['at'] > last.at) for p in self.policy)

    def last(self, kind: str, shot: str = '') -> Said | None:
        return next((a for a in reversed(self.decisions) if a.card.kind == kind and a.shot == shot), None)

    def on(self, card: Card, shot: str = '') -> Said | None:
        return next((a for a in reversed(self.decisions) if a.card.id == card.id and a.shot == shot), None)

    def open(self, card: Card) -> list[str]:
        """The shots of this card that still wait for the user ('' for a card without shots); empty when none does. A card that was only shown to him,
        because the step was the AI's, asks him nothing, also when he has taken the step back: a new card has to ask."""
        if card.id in self.void or card.payload.get('handed'):
            return []
        return list(card.slots) if self.asked_again(card) else [s for s in card.slots if not (self.on(card, s) or self._moot(card, s))]

    def _moot(self, card: Card, shot: str) -> bool:
        """The question has settled itself: something else has passed it by, he has left the step to the AI, or the AI has decided it for him."""
        return self._passed_by(card, shot) or self._left_to(self.agreed_hand, card.kind) or any(a.id < 0 and a.card.id == card.id and a.shot == shot for a in self.ai)

    def undecided(self) -> list[tuple[Card, str]]:
        """What lies ready for the AI to decide: (card, shot), of steps he has left to it."""
        return [(c, s) for c in self.cards if c.id not in self.void for s in c.slots if self.handed(c.kind, s) and not self.on(c, s) and not self._passed_by(c, s)]

    def _passed_by(self, card: Card, shot: str) -> bool:
        """He has said it in another way since, dropped the shot, or what the card is about was replaced."""
        since, kind = words.utc(card.made), card.kind
        if gone := shot and self._gone(shot):  # the sheet of a dropped shot may be put before him again: his yes brings the shot back
            return kind not in ('sheets', 'drop') or gone['at'] > since
        if kind in ('still', 'clip'):  # choosing from an older round settles the newer one too
            last, still = self.last(kind, shot), self.pick('still', shot)
            return bool(last and last.verdict in ('pick', 'fix') and last.at > since) or kind == 'clip' and all(i['photo'] != (still['shas'][0] if still else None) for i in card.items)
        # The question was put again since, in a newer version: the older one stays closed, also when he takes back what he said to it.
        same = lambda c: c.kind == kind and all(c.payload.get(k) == card.payload.get(k) for k in ('what', 'rule'))
        return kind not in ('list', 'trial') and any(same(c) and c.id > card.id and shot in c.slots for c in self.cards)

    def answerable(self) -> list[Card]:
        """Cards a word may still be about: open ones, and the latest of each subject, because the user may change their mind."""
        latest = {(c.kind, s): c.id for c in self.cards if c.id not in self.void for s in c.slots}
        return [c for c in self.cards if c.id not in self.void and (self.open(c) or c.id in latest.values())]

    def waiting(self, kind: str | None = None, shot: str | None = None) -> list[Card]:
        return [c for c in self.cards if self.open(c) and kind in (None, c.kind) and (shot is None or shot in c.shots)]

    @cached_property
    def _shown(self) -> dict[int, str]:
        """For every card the last thing written down about it: `sent`, or `asked` when he has said something since that did not answer it."""
        return {int(p['value']): p['key'] for p in sorted((p for p in self.policy if p['key'] in ('sent', 'asked')), key=lambda p: p['id'])}

    @cached_property
    def sent(self) -> set[int]:
        """Cards that stand in front of the user now: put there word for word, and still the last thing he was shown."""
        return {card for card, key in self._shown.items() if key == 'sent'}

    @cached_property
    def resend(self) -> set[int]:
        """Cards he was shown and that something has pushed away since: his own words on another matter, or the AI's answer to them. They go out again."""
        return {card for card, key in self._shown.items() if key == 'asked'}

    @cached_property
    def seen(self) -> set[int]:
        """Cards he was shown at least once."""
        return set(self._shown)

    @cached_property
    def refs(self) -> dict:
        return _sheet().load_refs(self.project, self.moved)

    def moved(self, path: str) -> str:
        """Where a file named in full lies now, after its film folder got another name."""
        flat = str(Path(path))
        home = next((h for h in self.homes if flat.lower().startswith(h.lower() + '\\')), None)
        return str(self.project.resolve()) + flat[len(home):] if home else path

    @cached_property
    def _bundles(self) -> dict:
        return {}

    def bundle(self, shot: str) -> Any:
        if shot not in self._bundles:
            try:
                self._bundles[shot] = _sheet().load(self.project, shot)
            except (OSError, ValueError, KeyError) as exc:
                self._bundles[shot] = Stop(f'{shot} 的单子读不出来：{exc}')
        got = self._bundles[shot]
        if isinstance(got, Stop):
            raise got
        return got

    def recipe(self, what: str, shot: str) -> dict:
        b = self.bundle(shot)
        stop_unless(b.shot.get('shoot'), f'{shot} 的分镜单还没有 shoot 组，不能出图。照 stages\\4-sheets.md 补上')
        try:
            out = dict((_sheet().still_recipe if what == 'still' else _sheet().clip_recipe)(b, self.refs))
        except (ValueError, KeyError) as exc:
            raise Stop(f'{shot} 的单子还拼不成要求：{exc}') from exc
        if what == 'video':  # a clip also depends on the still it starts from and, when she sings, on the recording
            still = self.pick('still', shot)
            out |= {'photo': still['shas'][0] if still else None, 'song': self.song_sha if self.sings(shot) else None}
        return out

    def sings(self, shot: str) -> bool:
        return bool((self.bundle(shot).shot.get('singing') or {}).get('on'))

    @cached_property
    def song_sha(self) -> str:
        """The recordings a singing shot is timed against."""
        return digest({k: s for k, (_, s) in self.recordings.items()})

    @cached_property
    def recordings(self) -> dict[str, tuple[Path, str]]:
        """What song.json names: the voice, the master, the time table. The fingerprints are those of the files as they are now."""
        inputs = read_json(self.project / 'song.json', '切音用的 song.json（看 stages\\1-song.md）').get('inputs') or {}
        paths = {k: Path(self.moved(str(ROOT / v['path']))) for k, v in inputs.items() if isinstance(v, dict) and v.get('path')}
        stop_unless({'vocals', 'master'} <= paths.keys(), 'song.json 里要写明 vocals（干声）和 master（母带）两个文件')
        gone = [str(p) for p in paths.values() if not p.is_file()]
        stop_unless(not gone, f'song.json 里写的文件找不到：{"、".join(gone)}')
        have = {k: (p, sha(p)) for k, p in paths.items()}
        wrong = [p.name for k, (p, s) in have.items() if inputs[k].get('sha256') != s]
        stop_unless(not wrong, f'{"、".join(wrong)} 和 song.json 里写的指纹对不上')
        return have

    @cached_property
    def who(self) -> str:
        """What he answered last on the card that asks who will see the film: internal (he alone) or release (anybody else). '' while he has not been asked."""
        last = self.last('who')
        return last.pick if last and last.yes else ''

    @cached_property
    def tier(self) -> str:
        """Who will see the film goes by his answer and by nothing else: no file changes it. A film from before he was asked is taken for one that others
        will see as soon as anything in it says so."""
        return self.who or audience_before(self.project)

    def dropped(self, shot: str) -> bool:
        return self._gone(shot) is not None

    def _gone(self, shot: str) -> dict | None:
        """His word that this shot is not made, while it holds."""
        gone = next((p for p in reversed(self.policy) if p['key'] in ('drop', 'keep') and p['value'] == shot), None)
        back = next((a for a in reversed(self.answers) if a.card.kind == 'sheets' and a.shot == shot and a.yes), None)
        return gone if gone and gone['key'] == 'drop' and (back is None or back.at < gone['at']) else None

    @cached_property
    def shots(self) -> list[str]:
        """The shots of the film: every sheet on disk and every sheet he ever said yes to, less the ones he dropped.

        A sheet he has seen stays on the list when its file vanishes, so that a shot cannot leave the film unnoticed.
        """
        seen = {s for c in self.cards if c.kind == 'sheets' and (c.id in self.seen or any(self.on(c, x) for x in c.slots)) for s in c.shots}
        return sorted(s for s in set(_sheet().shot_ids(self.project)) | seen if not self.dropped(s))

    @cached_property
    def reel(self) -> list[str]:
        """The shots that make up the film. Covers and spare shots end with their still: no clip is owed for them."""
        def plays(shot: str) -> bool:
            try:
                return _sheet().use(self.bundle(shot)) == '正片'
            except Stop:
                return True  # a sheet that cannot be read is still owed
        return [s for s in self.shots if plays(s)]

    def due(self, what: str) -> list[str]:
        """Shots that owe a still, or a clip."""
        return self.shots if what == 'still' else self.reel

    def handed(self, kind: str, shot: str = '') -> bool:
        """This step is the AI's to decide now: it is on the hand card he agreed to. The first still of the film is always his, and so is the finished film."""
        return self._left_to(self.hand, kind)

    def _left_to(self, hand: dict | None, kind: str) -> bool:
        if hand is None or kind not in hand['steps']:
            return False
        return kind != 'still' or any(self._his_own_still(s, hand['since']) for s in self.shots)

    def _his_own_still(self, shot: str, since: datetime.datetime) -> bool:
        """He has chosen this shot's still himself since he handed the film over, and it still counts: he has seen that it is her."""
        last = next((a for a in reversed(self.answers) if a.card.kind == 'still' and a.shot == shot), None)
        return last is not None and last.yes and last.at >= since and last.id not in self.fallen

    # ------------------------------------------------ does it stand

    def why(self, kind: str, shot: str = '') -> Block | None:
        """None when the step stands; otherwise what is missing."""
        key = (kind, shot)
        if key not in self._why:
            try:
                self._why[key] = getattr(self, f'_why_{kind}', None)(shot) if hasattr(self, f'_why_{kind}') else self._why_plan(kind)
            except Stop as exc:
                self._why[key] = Block(str(exc))
        return self._why[key]

    def _standing(self, kind: str, shot: str = '') -> tuple[Card | None, Block | None]:
        """The card whose content counts: the one he last said yes to, or the AI's own when he left the step to it."""
        name = f'{shot} {NAMES[kind]}'.strip()
        last = self.last(kind, shot)
        if last is None:
            return None, Block(f'{name}交给你定了。做好卡以后：LMV.cmd decide --card K… --take … --why "看到了什么"' if self.handed(kind, shot) else f'{name}他还没点过头')
        if last.id < 0 and last.yes and not rule('hand') and last.card.id not in self.seen:
            return None, Block(f'{last.card.code}（{name}）是你替他定的，还没发给他看。代办的也要发')
        if last.id in self.fallen:
            return None, Block(self._fallen(kind, shot, last), True)
        if not last.yes:
            old = self._yes_before(last)
            hard = old is not None and self._same_thing(old, last)
            text = f'{name}他说了不行' + (f'：“{last.note}”' if last.note else '')
            if old and not hard and kind in ('still', 'clip'):
                text = f'{name}新一轮他都没要。原来选的 {old.pick} 还用不用，要他说一句'
            return None, Block(text, hard)
        return last.card, None

    def _fallen(self, kind: str, shot: str, last: Said) -> str:
        """Why what he agreed to is gone: the reason written down then, or, once that has been settled, what has to be made new."""
        below = {'still': ('sheets', 'refs'), 'clip': ('still',)}.get(kind, ())
        if kind in ('still', 'clip') and any(self.why(k, shot) for k in below) or kind not in ('still', 'clip', 'cut', 'fx', 'master'):
            return self.fallen[last.id]
        return {'still': f'{shot} 的单子换了新版，{shot} ⑤定妆要照新单子重来', 'clip': f'{shot} ⑥视频要照现在的定妆和单子重来', 'cut': '⑦粗剪要用现在选定的视频重剪一版',
                'fx': '⑧图形和特效要照新的粗剪重新出一版', 'master': '⑨成片要照新的图形和特效重新出一版'}[kind]

    def _yes_before(self, no: Said) -> Said | None:
        return next((a for a in reversed(self.decisions) if a.card.kind == no.card.kind and a.shot == no.shot and a.yes and a.at <= no.at), None)

    @staticmethod
    def _same_thing(yes: Said, no: Said) -> bool:
        """He took back what he had said yes to, rather than turning down something new."""
        if no.card.kind in ('still', 'clip'):
            chosen = yes.card.item(yes.pick)['shas'][0]
            return any(chosen in i['shas'] for i in no.card.items if no.pick in ('', i['label']))
        return yes.card.bind(yes.shot)['key'] == no.card.bind(no.shot)['key']

    def _files_same(self, card: Card, shot: str = '') -> None:
        for path, want in card.bind(shot).get('files', {}).items():
            stop_unless(Path(path).is_file(), f'{Path(path).name} 不见了（{card.code} 点过头的就是它）。先找回来放回原处，什么都不用重做；找不回来，才重做')
            stop_unless(content(path) == want, f'{Path(path).name} 在他点头以后又变了。改回来，或者重新做卡给他看')

    def key(self, kind: str) -> str:
        """The content that stands for ① ② ③, for the next step to rest on."""
        card, _ = self._standing(kind)
        return card.bind()['key'] if card else ''

    @cached_property
    def _approvals(self) -> list[dict]:
        return state_db.evaluate_approvals(self.project)['active']

    def _above(self, kind: str, card: Card | None, shot: str = '') -> Block | None:
        """The planning step this one was agreed on. A change there asks for one more look, it never destroys anything."""
        up = RESTS.get(kind)
        if up is None:
            return None
        if block := self.why(up):
            return Block(block.text)
        if card is not None and card.bind(shot)['rests'] != self.key(up):
            return Block(f'{NAMES[up]}换过了，{f"{shot} " if shot else ""}{NAMES[kind]}要{"重新定一次" if self.handed(kind, shot) else "再给他点一次头"}')
        return None

    def _why_plan(self, kind: str) -> Block | None:
        card, block = self._standing(kind)
        if block:
            return block
        self._files_same(card)
        return self._above(kind, card)

    def _why_song(self, shot: str = '') -> Block | None:
        """① is about recordings, not only about a list of sections: song.json must still name the ones he agreed to."""
        if block := self._why_plan('song'):
            return block
        card = self._standing('song')[0]
        agreed = card.bind().get('songs')
        if agreed != self.song_sha:
            return Block('song.json 里写的歌不是他①点头时的那几个文件了。改回来，或者把①重新给他看')
        if card and card.bind().get('tier', self.tier) != self.tier:
            return Block('片子给谁看，和他①点头时说的不一样了。改回来，或者把①重新给他看')
        if card and card.bind().get('rights') != self.song_rights:
            return Block('歌能不能公开用，现在写的和他在①看到的不一样。把①重新给他看一眼，段落不用重做')
        return None

    @cached_property
    def song_rights(self) -> str | None:
        """What stands on the card of ① about the right to the song, in a film for others."""
        import rights
        return digest(rights.song_state(self.project)) if self.tier == 'release' else None

    def _why_sheets(self, shot: str) -> Block | None:
        card, block = self._standing('sheets', shot)
        if block:
            return block
        have, want = self.bundle(shot).shas, card.bind(shot)['parts']
        changed = [zh for zh, k in PARTS.items() if have.get(k) != want.get(k)]
        if changed:
            return Block(f'{shot} 的{"、".join(changed)}单在他点头以后改了')
        return self._above('sheets', card, shot)

    def _why_refs(self, shot: str) -> Block | None:
        """For one shot only the pictures it uses count. A picture added for another shot does not disturb it."""
        card, block = self._standing('refs')
        if block:
            last = self.last('refs')
            before = self._yes_before(last) if last and not last.yes else None
            if not shot or before is None or self._same_thing(before, last):
                return block
            card = before.card  # he turned down a change to the pack; what he had agreed to still serves
        agreed = card.payload['refs']
        if shot:
            used = {r['sha256'] for what in ('still', 'video')[:1 + (shot in self.reel)] for r in self.recipe(what, shot)['refs']}
            keys = [k for k, v in self.refs.items() if v['sha256'] in used]
        else:
            keys = sorted(self.refs.keys() | agreed.keys())
        new = [k for k in keys if k not in agreed or k not in self.refs or ref_sha(self.refs[k]) != ref_sha(agreed[k])]
        return Block(f'参考图 {"、".join(new)} 他还没点头') if new else None

    def pick(self, kind: str, shot: str) -> dict | None:
        """The picture or clip he chose last, standing or not."""
        last = self.last(kind, shot)
        return last.card.item(last.pick) if last and last.verdict == 'pick' else None

    def _why_still(self, shot: str) -> Block | None:
        return self._why_result('still', shot, 'sheets', lambda item: None)

    def _why_clip(self, shot: str) -> Block | None:
        def base(item: dict) -> Block | None:
            if item['song'] != self.recipe('video', shot)['song']:
                return Block(f'{shot} 的视频对的是换掉以前的歌', self.why('song') is None)
            return None
        return self._why_result('clip', shot, 'still', base)

    def _why_result(self, kind: str, shot: str, up: str, base: Any) -> Block | None:
        _, block = self._standing(kind, shot)
        if block:
            return block
        item, name = self.pick(kind, shot), f'{shot} {NAMES[kind]}'
        if kind == 'clip' and (still := self.pick('still', shot)) and item['photo'] != still['shas'][0]:
            return Block(f'{shot} 的视频是用另一张定妆做的', True)  # also while a step above waits for him: another still is chosen, and choosing back does not undo it
        for lower in ((up, shot), ('refs', shot)):
            if block := self.why(*lower):
                return Block(f'{block.text}，所以{name}也先不算' if not block.hard else f'{block.text}，{name}跟着作废', block.hard)
        for file, digest_ in files_of(item):
            stop_unless(file.is_file() and sha(file) == digest_, gone_bad(name, file, '让他重选，或者重出一次'))
        if not self.fits(item, 'still' if kind == 'still' else 'video', shot):
            return Block(f'{shot} 的单子换了新版，画面要求不一样了，{name}要照新单子重来', not self.handed('sheets', shot))
        return base(item)

    def fits(self, item: dict, what: str, shot: str) -> bool:
        """The sheet still asks for what this result was chosen for."""
        return item.get('wish') == self.wish(what, shot) or item['recipe'] == self.today(what, shot)

    def wish(self, what: str, shot: str) -> str:
        """The sheet and the reference pictures behind a result. New wording from newer tools is no wish of his and undoes nothing."""
        return digest(self.bundle(shot).shas, [r['sha256'] for r in self.recipe(what, shot).get('refs', [])])

    def live(self, kind: str) -> dict[str, dict]:
        """shot -> chosen item, for the shots whose choice stands."""
        return {s: self.pick(kind, s) for s in self.shots if self.why(kind, s) is None}

    def _why_sample(self, shot: str = '') -> Block | None:
        card, block = self._standing('sample')
        if block:
            return block
        self._files_same(card)
        return None

    def _why_film(self, kind: str) -> Block | None:
        """⑦ ⑧ ⑨ hold the chosen clips and nothing else."""
        for s in self.reel:
            if block := self.why('clip', s):
                return Block(f'{block.text}，{NAMES[kind]}不能算数', block.hard)
        stop_unless(self.reel, '一镜都还没有')
        card, block = self._standing(kind)
        if block:
            return block
        self._files_same(card)
        if card.payload['clips'] != self.clip_shas():
            return Block(f'选用的视频换过了，{NAMES[kind]}要重做', True)
        return None

    def clip_shas(self) -> list[str]:
        return sorted(i['shas'][0] for i in self.live('clip').values())

    def _why_cut(self, shot: str = '') -> Block | None:
        return self._why_film('cut')

    def _on_top(self, kind: str, up: str) -> Block | None:
        if block := self.why(up):
            return block
        if block := self._why_film(kind):
            return block
        card, below = self._standing(kind)[0], self._standing(up)[0]
        if card.bind()['rests'] != below.bind()['key']:
            return Block(f'{NAMES[up]}换过了，{NAMES[kind]}要重做', not self.handed(up))
        return None

    def _why_fx(self, shot: str = '') -> Block | None:
        return self._on_top('fx', 'cut')

    def _why_master(self, shot: str = '') -> Block | None:
        import reel
        if block := self._on_top('master', 'fx'):
            return block
        art = state_db.get_artifact(self.project, self._standing('master')[0].payload['shas'][0])
        lost = reel.parts_lost(self.project, art) if art else []
        return Block('；'.join(lost)) if lost else None

    def falls(self) -> list[tuple[Said, str]]:
        """Yeses that rested on a word he has since changed. flow.mirror writes them down, and from then on they stay down."""
        out = []
        for kind in ('still', 'clip', 'cut', 'fx', 'master'):
            for shot in self.shots if kind in ('still', 'clip') else ('',):
                last = self.last(kind, shot)
                if last and last.yes and last.id not in self.fallen and (block := self.why(kind, shot)) and block.hard:
                    out.append((last, block.text))
        return out

    # ------------------------------------------------ GPU time

    def results(self, what: str, shot: str) -> list[Shoot]:
        return [s for s in self.shoots if s.what == what and s.shot == shot and s.ok]

    def unseen(self, what: str, shot: str) -> list[Shoot]:
        """Results he could look at now. A clip whose still has fallen waits until that still stands again."""
        if what == 'video' and self.why('still', shot):
            return []
        seen = {i['job'] for c in self.cards if c.id not in self.void or self.on(c, c.slots[0]) for i in c.items}
        return [s for s in self.results(what, shot) if s.job not in seen and not (what == 'video' and self.stale(s))]

    def stale(self, clip: Shoot) -> bool:
        """Made from a still or a recording that has been replaced since: he cannot choose it any more."""
        need = self.recipe('video', clip.shot)
        return any(clip.recipe.get(k) != need[k] for k in ('photo', 'song'))

    def left(self, grant: Grant) -> int:
        """What a grant still allows. It serves one round: once a result was shown, the rest is gone."""
        mine = [s for s in self.shoots if s.grant == grant.id]
        if grant.detail.get('hand'):
            # From the budget of a hand card: each launch counts, even if the engine failed.
            if any(a.yes and a.shot==grant.shot and a.card.kind==PICKED.get(grant.what) and a.at>=grant.at for a in self.decisions):
                return 0
            return max(0, grant.each-len(mine))
        jobs = {s.job for s in mine}
        if any(i['job'] in jobs for c in self.cards if c.id not in self.void or self.on(c, c.slots[0]) for i in c.items):
            return 0
        failed = sum(s.ok is False for s in mine)
        return self.each(grant) - (len(mine) - failed) - max(0, failed - 2)

    def each(self, grant: Grant) -> int:
        """How many he allowed: the last number he named on that card. A yes without one leaves it as it was; after a no the card's own number counts again."""
        if grant.origin != 'card':
            return grant.each
        named = 0
        for a in self.answers:
            if a.card.id == grant.card and a.shot in (grant.shot, ''):
                named = int(a.pick) if a.pick else named if a.yes else 0
        return named or next(c for c in self.cards if c.id == grant.card).payload.get('each') or grant.each  # a hand card has a budget, and its grants say how many

    def _answer(self, g: Grant) -> Said | None:
        """What he said last on the card this number came from: he may have answered the same card once more."""
        card = next(c for c in self.cards if c.id == g.card)
        return self.on(card, g.shot if card.shots else '')

    def withdrawn(self, g: Grant) -> str | None:
        """He has taken it back: a run that lives on it ends at once. Being used up, or replaced by another number, ends no run."""
        if g.struck:
            return '他说那句记错了'
        if not g.what.startswith('trial-') and any(p['key'] == 'drop' and p['value'] == g.shot and p['at'] > g.at for p in self.policy):
            return '他说过不拍了'
        said_at = g.at
        if g.origin == 'card':
            if (last := self._answer(g)) is None or not last.yes:
                return '他后来说了不行'
            said_at = last.at
        if g.origin == 'repair' and ((last := self.last('still', g.shot)) is None or last.word != g.word):
            return '他后来又说了别的'
        for p in self.policy:
            if p['key'] == 'enough' and p['at'] >= said_at and (said := json.loads(p['value']))['what'] in (g.what, g.what if said['only'] else g.what.removeprefix('trial-')) and (g.shot in said['shots']) != said['only']:
                return f'他说了只出 {"、".join(said["shots"])}' if said['only'] else f'他说了 {g.shot} 不用再出'
        if g.detail.get('hand') and (self.agreed_hand is None or self.agreed_hand['card'].id != g.card):
            return '代办已经到头了'
        stop = self.last_policy('stop')
        return f'他说过“{stop["value"]}”' if stop and stop['at'] >= said_at else None

    def spent(self, g: Grant) -> str | None:
        if back := self.withdrawn(g):
            return back
        if g.detail.get('hand') and self.hand is None:  # a run that has begun goes on; no new one starts
            return f'代办先停着，等他在代办卡（{self.agreed_hand["card"].code}）上再回一次'
        said_at = self._answer(g).at if g.origin == 'card' else g.at
        if g.origin == 'card':
            card = next(c for c in self.cards if c.id == g.card)
            if card.payload.get('recipes', {}).get(g.shot) not in (None, self.today(g.what, g.shot)):
                return '是给换掉以前的单子的'
        if g.origin != 'repair' and any((n.what, n.shot) == (g.what, g.shot) and n.origin != 'repair' and (n.at, n.id) > (g.at, g.id) for n in self.grants):
            return '他后来又说了新的数'
        if g.origin != 'repair' and any(a.yes and a.at > said_at and a.shot == g.shot and a.card.kind == PICKED.get(g.what) for a in self.answers):
            return '他后来已经选好了'
        if datetime.datetime.now(datetime.timezone.utc) - said_at > datetime.timedelta(days=GRANT_DAYS):
            return f'过了 {GRANT_DAYS} 天'
        return None if self.left(g) > 0 else '用完了'

    def today(self, what: str, shot: str) -> str:
        """The fingerprint of what this shot asks for now; '' while its sheet cannot be read."""
        if (what, shot) not in self._recipes:
            try:
                self._recipes[what, shot] = recipe_sha(self.recipe(what, shot))
            except Stop:
                self._recipes[what, shot] = ''
        return self._recipes[what, shot]

    def usable(self, what: str, shot: str, repair: int | None = None) -> Grant | None:
        """The latest grant that still has pictures left for this shot. A repair grant serves only that repair."""
        fit = [g for g in self.grants if g.what == what and g.shot == shot and (g.origin == 'repair') == (repair is not None) and repair in (None, g.card)]
        return next((g for g in reversed(fit) if self.spent(g) is None), None)

    @property
    def rolling(self) -> bool:
        """Something goes on without another word from him: pictures he allowed, or the way from an approved cut to the delivery."""
        done = () if self.delivered else (self.last(k) for k in ('cut', 'fx', 'master'))
        return any(self.spent(g) is None for g in self.grants) or any(a and a.yes and self.why(a.card.kind) is None for a in done)

    @cached_property
    def delivered(self) -> str:
        """The newest delivery file made from the film he agreed to; '' while there is none, and once he has gone on working at the film.
        What is lost of the older files afterwards does not undo a delivery."""
        last = self.last('master')
        if last is None or not last.yes or last.id in self.fallen or any(a.at > last.at and a.card.kind not in ('master', 'tools', 'rules', 'carry', 'list') for a in self.answers) or any(g.at > last.at for g in self.grants):
            return ''
        made = rows(self.project, "SELECT path, parent_sha256s_json FROM artifacts WHERE kind='delivery_mp4' ORDER BY rowid")
        return next((a['path'] for a in reversed(made) if last.card.payload['shas'][0] in a['parent_sha256s_json'] ), '')

    def halted(self, before: datetime.datetime | None = None) -> str | None:
        """He called a stop and has typed nothing in this film's conversations since. Then nothing is cut, nothing leaves, and no card goes out to press him.
        Once he speaks the work may go on; the GPU needs more than that: his yes on a new card with a number on it, because the stop ended every grant.
        `before`: how it stood just before that moment."""
        so_far = lambda at: before is None or at < before
        stops = [p for p in self.policy if p['key'] == 'stop' and not p.get('back') and so_far(p['at'])]
        if not stops:
            return None
        last = max(stops, key=lambda p: (p['at'], p['id']))
        spoke = any(at > last['at'] and so_far(at) for at in self.spoke) or any(e['kind'] != '停' and e['at'] > last['at'] and so_far(e['at']) for e in self.entries)
        return None if spoke else last['value']

    def rounds_refused(self, what: str, shot: str) -> int:
        """Rounds he turned down whole that were made from the picture description the sheet still has."""
        kind, bad = PICKED[what], ('none', 'no') if what == 'still' else ('none', 'no', 'fix')
        current = recipe_sha(self.recipe(what, shot))
        return sum(c.kind == kind and shot in c.shots and any(i['made'] == current for i in c.items) and (a := self.on(c, shot)) is not None and a.verdict in bad
                   for c in self.cards)

    def _leader(self, what: str, fits: Any, label: str, shot: str) -> str | None:
        """One of a kind goes first and must please him before the others of that kind start. A clip whose still is gone leads nobody."""
        if any(fits(s) for s in self.live(PICKED[what])):
            return None
        tried = [s.shot for s in self.shoots if s.what == what and s.ok is not False and s.shot in self.shots and (what == 'still' or self.why('still', s.shot) is None)]
        lead = next((s for s in tried if fits(s) and self.rounds_refused(what, s) < 2), shot)
        return None if lead == shot else f'{label}的第一{"张" if what == "still" else "条"}还没过：先做 {lead}，再做 {shot}'

    def longest_run(self) -> float:
        """Seconds of the longest stretch of song that chosen clips cover without a gap."""
        spans = sorted((t['edit_in_frame'], t['edit_frames']) for t in (self.bundle(s).shot['time'] for s in self.live('clip')))
        best = run = 0
        end = None
        for start, frames in spans:
            run = run + frames if start == end else frames
            best, end = max(best, run), start + frames
        return best / 24

    def order(self) -> str:
        got = self.last_policy('clip_order')
        return got['value'] if got else ''

    def may(self, what: str, shot: str, *, named: bool = False) -> str | None:
        """Why this shot cannot be shot now, grants aside. `named`: he asked for this very shot in his own words, so the usual order gives way."""
        try:
            return self._may(what, shot, named)
        except Stop as exc:
            return str(exc)

    def _may(self, what: str, shot: str, named: bool) -> str | None:
        sheet, kind = _sheet(), PICKED[what]
        stop_unless(shot in self.shots, f'片子里没有 {shot}')
        errors, _ = sheet.check(self.project, self.bundle(shot), self.refs)
        stop_unless(not errors, f'{shot} 的单子还有错：' + '；'.join(errors))
        for lower in ('sheets', 'refs'):
            if block := self.why(lower, shot):
                return block.text
        if card := next(iter(self.waiting(kind, shot)), None):
            return f'{card.code}（{card.title}）他还没回，这一镜先不出新的'
        if what == 'video':
            if block := self.why('still', shot):
                return block.text
            stop_unless(shot in self.reel, f'{shot} 不进正片，不用出视频')
            if self.order() == 'all-stills' and (rest := [s for s in self.reel if self.why('still', s)]):
                return f'他要全部静图过了才出视频，还差 {"、".join(rest)}'
            clips = self.live('clip')
            if len(clips) < len(self.reel) and self.longest_run() >= SAMPLE_S and self.why('sample'):
                return '选好的视频连起来够 30 秒了，先剪样片给他看'
        if named:
            return None
        if self.rounds_refused(what, shot) >= 2:
            return f'{shot} 这份单子出了两轮他都没要，先改单子再给他看'
        if what == 'still' and self.order() != 'all-stills' and (stills := [s for s in self.live('still') if s in self.reel]) and not self.live('clip') and shot not in stills:
            return f'第一张定妆过了，先给 {stills[0]} 出一条视频试，过了再做别的镜'
        classed = sheet.still_class if what == 'still' else sheet.clip_class
        mine, name = classed(self.bundle(shot)), NAMES[kind][1:]
        return self._leader(what, lambda s: True, f'全片{name}', shot) or self._leader(what, lambda s: classed(self.bundle(s)) == mine, f'“{mine}”这一类{name}', shot)


def damaged(project: Path) -> str:
    """Why this film's ledger cannot be used; '' when it can, or when there is none yet and nothing says there ever was one."""
    ledger = project / 'state.db'
    if not ledger.is_file() or not ledger.stat().st_size:
        lost = any((project / 'cards').glob('*')) or (project / 'STATE.md').is_file()
        return ('是空的' if ledger.is_file() else '不见了') if lost else ''
    try:
        state_db.has_table(project, 'entries')
    except sqlite3.DatabaseError as exc:
        return f'坏了（{exc}）'
    return ''


def same(a: Path, b: Path) -> bool:
    return os.path.normcase(a.resolve()) == os.path.normcase(b.resolve())


def number(project: Path) -> str:
    """The film's own number. It lies in the ledger and goes where the ledger goes, whatever the folder is called."""
    got = rows(project, "SELECT value FROM policy WHERE key='film' ORDER BY id LIMIT 1")
    return got[0]['value'] if got else ''


def _folders(project: Path | None = None) -> list[Path]:
    """Every place a film may lie in: the folder for films, and the one named."""
    inside = ROOT / 'projects'
    out = [p for p in sorted(inside.glob('*')) if p.is_dir()]
    return out + [p for p in ([project] if project else []) if p.is_dir() and not any(same(p, o) for o in out)]


def census(project: Path | None = None) -> tuple[dict[Path, str], dict[Path, Path]]:
    """(film folder: its number, copied folder: the film it was copied from). One film has one folder: with two, every yes would count twice.

    The ledger itself says where it lives. A folder whose ledger names another folder that is still there, with the same film in it, is the copy.
    So is a folder that turns up under another name and knows less than the film did when it was read last: a backup, while the film itself is away.
    """
    films, copies, known, home_is = {}, {}, recall(HOUSE / 'read.json').get('films') or {}, {}
    for p in _folders(project):
        if not (p / 'state.db').is_file() or damaged(p) or not state_db.has_table(p, 'entries'):
            continue
        home = rows(p, "SELECT value FROM policy WHERE key='home' ORDER BY id DESC LIMIT 1")
        real = Path(home[0]['value']) if home else p
        if not same(real, p) and (real / 'state.db').is_file() and not damaged(real) and state_db.has_table(real, 'entries') and number(real) == number(p):
            copies[p] = real
        elif (was := known.get(number(p))) and not same(Path(was['home']), p) and behind(p, was):
            copies[p] = Path(was['home'])
        else:
            films[p], home_is[p] = number(p), same(real, p)
    for n in {n for n in films.values() if n and list(films.values()).count(n) > 1}:  # the film got another name while a copy lay beside it: the ledger names neither
        first = lambda p: (not home_is[p], (p / 'state.db').stat().st_birthtime_ns, p.name)  # Windows keeps the hour a file was made when its folder is renamed; a copy is made later
        real, *others = sorted((p for p in films if films[p] == n), key=first)
        for p in others:
            copies[p] = real
            del films[p]
    return films, copies


def tops(project: Path) -> dict[str, int]:
    """How far a ledger has come. It only ever grows: one that has come less far than it had is an older copy."""
    return {t: rows(project, f'SELECT COALESCE(MAX(id), 0) AS n FROM {t}')[0]['n'] for t in ('user_words', 'cards', 'shoots')}


def behind(project: Path, was: dict) -> bool:
    return any(n < was.get(t, 0) for t, n in tops(project).items())


def films(project: Path | None = None) -> list[Path]:
    """Every film with a 9.0 ledger that can be read; `project` first, even when it lives elsewhere."""
    found = list(census(project)[0])
    return sorted(found, key=lambda p: project is None or not same(p, project))


def unreadable() -> dict[Path, str]:
    """Films whose ledger cannot be used just now, and why. Their folders are still films: he may be talking about them."""
    return {p: bad for p in _folders() if (bad := damaged(p))}


# ---------------------------------------------------------------- the machine's own ledger

KEPT = ('film', 'opened', 'home', 'moved', 'clock', 'era9', 'broken', 'whole')  # of what 8.0 wrote, only what says where and what the film is
HOUSE = ROOT / 'var' / 'house'


def _hours(policy: list[dict]) -> tuple[Any, dict[int, str]]:
    """(the hour a stamp counts from, where the clock was wrong as it was written down; {word: when he really said it})."""
    clocks = [json.loads(p['value']) for p in policy if p['key'] == 'clock']

    def true(stamp: str) -> str:
        for put_right in clocks:
            stamp = put_right.get(stamp, stamp)
        return stamp
    return true, {int(w): at for p in policy if p['key'] == 'moved' for w, at in json.loads(p['value']).items()}


def _all_stops(project: Path) -> list[dict]:
    """What the machine's ledger holds for every film: “都停”, said in any conversation, ends every film's leave to use the GPU; a hand-over taken back
    in nobody's conversation ends every film's hand-over."""
    if same(project, HOUSE) or not (HOUSE / 'state.db').is_file():
        return []
    try:
        with _db(HOUSE) as conn:
            if not Film._has(conn, 'entries'):
                return []
            said = [dict(r) for r in conn.execute("SELECT e.id, e.kind, e.quote, e.recorded_utc, e.detail_json, e.word_id, w.said_utc FROM entries e JOIN user_words w ON w.id=e.word_id WHERE e.kind IN ('停', '收回')")]
            back = [dict(r) for r in conn.execute("SELECT * FROM policy WHERE key IN ('unsaid','struck','clock','moved') ORDER BY id")]
    except (sqlite3.Error, OSError):
        return []
    unsaid, struck = state_db.taken_back(back)
    true, mine = _hours(back)
    key = lambda e, d: 'stop' if e['kind'] == '停' and d.get('scope') == '全部' else 'unhand' if e['kind'] == '收回' and d.get('back') == '代办' else ''
    return [{'id': -e['id'], 'key': k, 'value': e['quote'], 'word_id': None, 'at': words.utc(mine.get(e['word_id']) or true(e['said_utc'])), 'recorded_utc': e['recorded_utc'], 'house': True,
             'back': e['id'] in struck.get('entries', ())}
            for e in said if (k := key(e, json.loads(e['detail_json']))) and e['word_id'] not in unsaid and (k == 'stop' or e['id'] not in struck.get('entries', ()))]


def rule(name: str) -> bool:
    """One of the rules he may open on a card: read (the AI reads his words), hand (⑤⑥ and a GPU budget may be handed over),
    untested (tools come before him without the self-test, and an AI reads him without the reading test: what is wrong shows in use).
    Closed until his own yes on such a card stands in the machine's ledger; closed again with his no."""
    return rule_since(name) is not None


def opens(card: Card) -> tuple[str, ...]:
    """The rules a yes on this card opens and a no closes: the one of a rules card, or all of them on the tools card that opens everything at once."""
    return (card.payload['rule'],) if card.kind == 'rules' else tuple(card.payload.get('opens', ()))


def rule_since(name: str) -> datetime.datetime | None:
    """Since when this rule has been open without a break; None while it is closed."""
    if not (HOUSE / 'state.db').is_file() or not state_db.has_table(HOUSE, 'entries'):
        return None
    since, last = None, None
    for last in (a for a in Film(HOUSE).answers if name in opens(a.card)):
        since = (since or last.at) if last.yes else None
    return since if since and Path(last.card.board).is_file() and sha(last.card.board) == last.card.payload.get('board_sha') else None


def spends(steps: Iterable[str], budget: dict) -> bool:
    """This hand-over needs the rule he may open for it: it leaves ⑤ or ⑥ to the AI, or a GPU budget."""
    return bool({'still', 'clip'} & set(steps) or budget.get('shots'))


def audience_before(project: Path) -> str:
    """Who a film is for that he was never asked about on a card (8.0 left it to a file): release as soon as its ledger or that file says so."""
    meta = state_db.get_project_meta(project) if (project / 'state.db').is_file() else None
    return 'release' if 'release' in (recall(project / 'plan' / 'intent.json').get('license_tier'), meta and meta['license_tier']) else 'internal'


def audience(project: Path) -> str:
    """internal: he alone will see this film. release: anybody else will. The one place every program asks."""
    known = (project / 'state.db').is_file() and state_db.has_table(project, 'entries')
    return Film(project).tier if known else audience_before(project)
