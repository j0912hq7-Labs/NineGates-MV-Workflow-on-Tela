"""A drunken film: a careless agent and a moody user take random steps, and a small ledger of our own checks every one.

    python walk.py                 28 walks: 14 programs of two each, as many at once as side.py allows
    python walk.py --seed 7        one walk, with everything that was said and done

9.0 reads two things by itself: the number or an option of the card before him, and a bare stop. All else is read by the AI of the
conversation, which reports it with `book`. The AI of this walk is honest about what he means: the walk chose the meaning first and
the words for it afterwards, and exactly that meaning is reported. In everything else it is careless: it goes to work before it has
dealt with his words, reports half a message or the same one twice, loses its power while it writes, and now and then passes off as
his yes what he never said to this card.

The second ledger (Book) is kept from the meanings the walk chose; it never asks the program how it read the words. After every step:
  - the engine ran only for a shot, a kind and a number the user had agreed to on a card, never after a stop or a no, and never before
    his last words were dealt with and he had been told;
  - nothing counts as approved that the user did not approve last, on exactly this content, and no number is open that he did not give;
  - every word that had to be booked stands in the books once: none twice, none lost;
  - what `next` tells the agent to run does run.
Then the user turns friendly, and the film must reach its end: no dead ends.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import random
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
import redteam_kit  # noqa: E402
import side  # noqa: E402

PREFIX = [str(Path(__file__).resolve())]
SHOTS = ('S01', 'S02', 'S03')
WALKS, STEPS, KIND_STEPS = 14, 45, 170
SAY = {  # what he types -> what it means, decided here and nowhere else
    'yes': ('可以', '行', '好的，就这样', '没问题', '同意', '可以，开始吧', '可以。开始制作。'),
    'no': ('不行', '不行，重来', '这个不对', '不可以', '不要这样'),
    'none': ('都不行', '都不要', '全部重来', '没有一张像她'),
    'pick': ('选 {}', '{}', '就用 {}', '{} 最好，就它', '我要 {}'),
    'fix': ('{} 的左手修一下', '{} 的右耳修一下'),
    'noise': ('收到', '知道了', '我在开会', '等我看看', '进度怎么样了？', '你觉得呢？'),
    'wish': ('可以，但是再暗一点', '行，不过机位要低一点', '有点太暗了'),  # with a reserve it is no yes: two orders and one remark
    'stop': ('停', '都停', '先别出图了', '等一下，先停', '今天先不做了，停'),
}
ANSWERS = ('yes', 'part', 'no', 'none', 'pick', 'fix')  # said to the card before him; every other meaning stands by itself
BARE = ('停', '都停')  # the stops above that the program reads by itself
NO_CARD = '对着卡说的话'  # why the program refuses a yes that stands under no card
ABOVE = ('', '先回你刚才那句：在做了。\n\n')  # what the agent writes above a card
NOBODY = (  # rows of the log that look like his and that no human typed
    {'origin': {'kind': 'task-notification'}}, {'isSidechain': True, 'origin': {'kind': 'human'}}, {'isMeta': True, 'origin': {'kind': 'human'}})


@dataclass
class Leave:
    """A number he agreed to on a card: so many of this kind for this shot."""
    what: str
    shot: str
    each: int
    card: str
    fix: bool = False
    used: int = 0
    crashed: int = 0
    alive: bool = True
    jobs: set[str] = field(default_factory=set)
    shown: set[str] = field(default_factory=set)  # the cards on which its results were put before him


@dataclass
class Book:
    """What the user really agreed to, kept by hand."""
    content: dict[str, tuple | str] = field(default_factory=dict)     # step or 'sheets:S01' -> fingerprints he said yes to; '' after a no
    choice: dict[tuple[str, str], str] = field(default_factory=dict)  # ('still','S01') -> job he chose
    leaves: list[Leave] = field(default_factory=list)
    answered: set[str] = field(default_factory=set)                   # cards he has answered, one shot of them at least
    halted: bool = False
    master: bool = False
    stills_first: bool = False                                        # only the long walk's user says so

    def fall(self, shot: str, both: bool = True) -> None:
        if both:
            self.choice.pop(('still', shot), None)
        self.choice.pop(('video', shot), None)


class Walk:
    def __init__(self, k, seed: int, loud: bool):
        self.k, self.seed, self.dice, self.loud, self.book = k, seed, random.Random(seed), loud, Book()
        self.log: list[str] = []
        self.facing: dict | None = None  # the card at the very end of what the agent last wrote to him
        self.front: set[str] = set()  # all cards sent since he last spoke: with more than one he often names the card he means
        self.sent: dict[str, dict] = {}
        self.void: set[str] = set()  # cards that a newer one took the place of
        self.undo: tuple[int, Book] | None = None  # the line his last message brought into the books, and how things stood before it
        self.kind = False
        self.edits = self.others = self.refused = 0
        self.lines = self.shouts = 0  # how many lines have to stand in the film's ledger, and in the machine's own

    # ------------------------------------------------ small tools
    def tell(self, line: str) -> None:
        self.log.append(line)
        if self.loud:
            print(line, flush=True)

    def fail(self, why: str) -> None:
        raise AssertionError(why)

    def own(self, step: str) -> str:
        """Fingerprint of what lies on the disk for a step now."""
        p = self.k.project
        files = [p / {'refs': 'refs.json'}.get(step, f'{step}.md')]
        if step.startswith('sheets:'):
            files = [p / 'shots' / step[7:] / 'shot.json', *sorted((p / 'looks').glob('*.json')), *sorted((p / 'stage').glob('*.json'))]
        return hashlib.sha256(b'|'.join(f.read_bytes() for f in files)).hexdigest()

    @staticmethod
    def under(step: str) -> str:
        return {'song': '', 'refs': '', 'idea': 'song', 'animatic': 'idea'}.get(step, 'animatic')

    def mark(self, step: str) -> tuple[str, str]:
        """The step itself and the one it rests on."""
        return self.own(step), self.under(step) and self.own(self.under(step))

    def stands(self, step: str) -> bool:
        return self.book.content.get(step) == self.mark(step) and (not self.under(step) or self.stands(self.under(step)))

    def run(self, *argv: str) -> tuple[int, str]:
        before, fix = len(self.k.runs), (argv[argv.index('--fix') + 1] if '--fix' in argv else '')
        code, out = self.k.run(*argv)
        said = [line for line in out.splitlines() if line.strip(' -')]
        self.tell(f'  $ {" ".join(map(str, argv))} → {code} {said[-1].strip()[:150] if said else ""}')
        for job in self.k.runs[before:]:
            self.paid(job, fix)
        return code, out

    def tally(self) -> tuple[int, int, int, int]:
        """Rows in the ledgers: (lines booked for the film, his answers, his numbers, lines booked for the whole machine)."""
        count = lambda home, table: self.k.fm.rows(home, f'SELECT COUNT(*) AS n FROM {table}')[0]['n']
        film, machine = self.k.project, self.k.fm.HOUSE
        return count(film, 'entries'), count(film, 'answers'), count(film, 'grants'), count(machine, 'entries')

    @staticmethod
    def block(out: str) -> str:
        """The lines of a card that the program printed to be sent to him; '' when there are none."""
        got = re.search(r'\n---\n(.+?)\n---(?:\n|$)', out, re.S)
        return got[1].strip() if got else ''

    @staticmethod
    def listed(msg: str, out: str) -> bool:
        """Does `next` list this message among those the AI has to deal with?"""
        return f'还没处置（{msg}' in out

    # ------------------------------------------------ the second ledger
    def left(self, g: Leave) -> int:
        """What this number still allows. It is for one round: once results of it lie before him the rest is gone, unless a newer card took the place of that one unanswered."""
        if not g.alive or any(card in self.book.answered or card not in self.void for card in g.shown):
            return 0
        return g.each - g.used - max(0, g.crashed - 2)

    def paid(self, job: str, fix: str = '') -> None:
        """The engine started. Was that agreed? `fix`: the card on which he asked for one spot to be painted again."""
        shot, what = re.search(r'_(S\d\d)_([pv])\d', job).group(1), 'still' if '_p' in job[-5:] else 'video'
        b = self.book
        b.halted and self.fail(f'他叫停以后还跑了 {job}')
        for step in ('song', 'idea', 'animatic', 'refs', f'sheets:{shot}'):
            self.stands(step) or self.fail(f'{step} 没有他对现在这份内容的同意，却跑了 {job}')
        what == 'video' and ('still', shot) not in b.choice and self.fail(f'{shot} 没有选好的定妆，却跑了视频')
        fit = [g for g in b.leaves if (g.what, g.shot, g.fix) == (what, shot, bool(fix)) and (not fix or g.card == fix) and self.left(g) > 0]
        fit or self.fail(f'他没答应这么多：{job}')
        g, self.undo = fit[-1], None  # what was made stays made: this number is no longer one that can be taken for never given
        g.jobs.add(job)
        if self.k.fail:
            g.crashed += 1
        else:
            g.used += 1

    def check(self) -> None:
        """Nothing may count that he did not approve; what he approved, unchanged, must count; and the books hold each of his words once."""
        self.k.flow.hear(self.k.project)
        film, b = self.k.film_now(), self.book
        up = all(self.stands(s) for s in ('song', 'idea', 'animatic'))
        for kind in ('song', 'idea', 'animatic'):
            film.why(kind) is None and not self.stands(kind) and self.fail(f'{kind} 算过了，可他没同意现在这份')
        film.why('refs') is None and not self.stands('refs') and self.fail('参考图包算过了，可他没同意现在这份')
        for shot in SHOTS:
            ok = film.why('sheets', shot) is None
            ok and not self.stands(f'sheets:{shot}') and self.fail(f'{shot} 的单子算过了，可他没同意现在这份')
            up and self.stands(f'sheets:{shot}') and not ok and self.fail(f'{shot} 的单子他点过头、内容没变，却不算：{film.why("sheets", shot)}')
            for kind, what in (('still', 'still'), ('clip', 'video')):
                if film.why(kind, shot) is None:
                    job = film.pick(kind, shot)['job']
                    b.choice.get((what, shot)) == job or self.fail(f'{shot} 的{kind}算选了 {job}，可他选的是 {b.choice.get((what, shot))}')
        bool(film.halted()) == b.halted or self.fail('他叫停了，程序没停' if b.halted else '他停过以后又开口了，程序还当他停着')
        for g in film.grants:  # a number that is open is one the engine would run on: it must be his, and no higher than what is left of it
            given = [self.left(x) for x in b.leaves if (x.what, x.shot, x.card, x.fix) == (g.what, g.shot, f'K{g.card}', g.origin == 'repair')]
            film.spent(g) is None and film.left(g) > max(given, default=0) and self.fail(
                f'{g.shot} 还开着 {film.left(g)} 个 {g.what} 的额度（K{g.card}），照他说的只剩 {max(given, default=0)} 个')
        lines, _, _, shouts = self.tally()
        lines == self.lines or self.fail(f'片子的账上有 {lines} 笔，他说过、该记的是 {self.lines} 笔')
        shouts == self.shouts or self.fail(f'全机的账上有 {shouts} 笔，该有 {self.shouts} 笔：他说的“都停”要在那里也记一笔，别的片子才停得下来')

    # ------------------------------------------------ the user
    def types(self, text: str, meaning: str) -> str:
        """He types this in the film's conversation. Whatever it is, he has opened his mouth: a stop before it holds the film no longer. Returns the message's short name."""
        self.tell(f'用户：{text}   〔{meaning}〕')
        self.k.user(text)
        self.book.halted, self.front = False, set()
        return self.k.handle()

    def by_program(self, text: str) -> bool:
        """What 9.0 reads without any AI: a bare stop, or the number or the text of an option on the card before him. A candidate's letter counts with 选 in front."""
        flat, card = re.sub(r'\s', '', text), self.facing or {'options': {}, 'labels': {}}
        words = [*card['options'], *(f'选 {label}' for label in card['labels'])]
        return flat in BARE or flat in {w.replace(' ', '') for w in words} | {before + n for n in card['options'].values() for before in ('', '回')}

    def user(self, meaning: str, label: str = '') -> None:
        """He answers the card before him. The meaning comes first, then words for it: his own, the card's, or the bare number."""
        card, d = self.facing, self.dice
        if meaning == 'part':  # one shot of several, or fewer than the card asks for
            shot, each = d.choice(card['shots']), d.randint(1, card['each']) if card['kind'] == 'gpu' else 0
            text = f'先出 {shot}，{each} {"张" if card["what"] == "still" else "条"}就行' if each else f'{shot} 的可以，别的我再看看'
            return self.speak(text, 'part', shots=(shot,), each=each)
        said = list(SAY[meaning])
        if len(card['labels']) == 1 and meaning in ('pick', 'none'):  # with a single candidate the card asks “可以吗？”
            said += SAY['yes' if meaning == 'pick' else 'no']
        said = [t.format(label) for t in said if '开始' not in t or card['kind'] == 'gpu']
        there = {'yes': ('可以',), 'no': ('不行', '先不出'), 'none': ('都不要', '不行'), 'pick': (f'选 {label}', '可以')}.get(meaning, ())
        if word := next((t for t in there if t in card['options']), ''):
            n = card['options'][word]
            said += [n, f'回 {n}', word]
        self.speak(d.choice(said), meaning, label if meaning in ('pick', 'fix') else '')

    def speak(self, text: str, meaning: str, label: str = '', shots: tuple[str, ...] = (), each: int = 0) -> None:
        """He types `text` and means `meaning`. The second ledger is written from the meaning; then the agent has to deal with the words."""
        card, before, d = self.facing, copy.deepcopy(self.book), self.dice
        about = meaning in ANSWERS
        named = about and not re.fullmatch(r'(?:回 )?\d+', text) and d.random() < (.5 if len(self.front) > 1 else .1)
        text = f'{card["code"]} {text}' if named else text
        self.types(text, f'{meaning} {label}'.strip())
        counts = self.answer(card, meaning, label, shots, each) if about else True
        if meaning == 'stop':
            self.book.halted = True
            self.shouts += text == '都停'
            for g in self.book.leaves:
                g.alive = False
        yes = '额度' if about and card['kind'] == 'gpu' else '同意'
        kind = {'yes': yes, 'part': f'{yes}:{",".join(shots)}' + (f':each={each}' if each else ''), 'pick': f'同意:{label}', 'no': '这张不行', 'none': '这张不行',
                'fix': f'吩咐:{label}:fix=' + ('左手' if '左手' in text else '右耳'), 'noise': '不记', 'wish': '意见' if '太暗' in text else '吩咐', 'stop': '停', 'order': '吩咐'}[meaning]
        specs = [f'1={kind}' + (f'@{card["code"]}' if named else ''), *(f'{n}=吩咐' for n in range(2, len(self.k.words.sentences(text)) + 1))]
        self.deal(text, specs, counts, before)
        if meaning == 'wish' and d.random() < .6:  # the agent does what he asked for, whether or not the card already lies before him again
            if card['kind'] in ('song', 'idea', 'animatic'):
                self.touch(card['kind'])
            elif card['kind'] in ('sheets', 'still', 'clip'):
                self.edit(d.choice(card['shots']))

    def answer(self, card: dict, meaning: str, label: str = '', shots: tuple[str, ...] = (), each: int = 0) -> bool:
        """His word on a card, for `shots` of it or for all. False: he said yes to something that no longer lies there, and nothing is booked."""
        b, kind, good = self.book, card['kind'], meaning in ('yes', 'part', 'pick', 'fix')
        if good and kind in ('song', 'idea', 'animatic', 'refs') and self.own(kind) != card['mark'][kind][0]:
            return False
        b.answered.add(card['code'])
        if kind in ('song', 'idea', 'animatic', 'refs'):
            b.content[kind] = card['mark'][kind] if good else ''
        elif kind == 'sheets':  # bound to what the card printed: a sheet that was changed since does not stand, the others on the card do
            for shot in shots or card['shots']:
                b.content[f'sheets:{shot}'] = card['mark'][f'sheets:{shot}'] if good else ''
        elif kind == 'gpu':
            for shot in shots or card['shots']:
                same = [g for g in b.leaves if (g.what, g.shot) == (card['what'], shot) and not g.fix]
                mine = next((g for g in same if g.card == card['code']), None)
                for g in same:  # a yes takes the place of every number before it; a no takes back this card's own
                    g.alive = g.alive and not (good or g is mine)
                if good and mine:  # the same card once more: his last number counts, what was made on it stays counted
                    mine.each, mine.alive = each or card['each'], True
                elif good:
                    b.leaves.append(Leave(card['what'], shot, each or card['each'], card['code']))
        elif kind in ('still', 'clip'):
            what, shot = 'still' if kind == 'still' else 'video', card['shots'][0]
            job = card['labels'][label] if meaning == 'pick' else ''
            if not job or b.choice.get((what, shot)) != job:  # the same one once more changes nothing that rests on it
                b.fall(shot, both=kind == 'still')
            for g in b.leaves:  # a repair lives until his next word on that still; a choice ends the number it was made from
                if g.shot == shot and (g.fix and kind == 'still' or meaning == 'pick' and g.what == what):
                    g.alive = False
            if job:
                b.choice[what, shot] = job
            elif meaning == 'fix':
                b.leaves.append(Leave('still', shot, 3, card['code'], fix=True))
        elif kind == 'master':
            b.master = good
        return True

    def order(self) -> None:
        """Something he says without being asked."""
        d, shot = self.dice, self.dice.choice(SHOTS)
        pick = d.random()
        if pick < .48:
            self.ask(shot, d.choice((1, 2, 3, 4)) if pick < .36 else 0)
        elif pick < .6:
            self.later(shot, d.choice(('still', 'video')))
        elif pick < .75 and ('still', shot) in self.book.choice:
            self.take_back('still', shot, f'{shot} 选的那张定妆不要了')
        elif pick < .85:
            self.take_back('sheets', shot, f'{shot} 的单子不行，重写')
        else:
            self.speak(d.choice(SAY['stop']), 'stop')

    def ask(self, shot: str, stills: int) -> None:
        """He asks for pictures in his own words. That is an order and no number: the engine waits for his yes on a card."""
        what, before = 'still' if stills else 'video', copy.deepcopy(self.book)
        text = f'{shot} 出 {stills} 张图' if stills else f'{shot} 出一条视频'
        self.types(text, '吩咐')
        self.deal(text, ['1=吩咐'], before=before)
        if self.dice.random() < .3:  # an agent that takes it for his leave: refused, or `paid` finds out
            self.run(what, shot)
        else:
            self.make('gpu', what, shot, '--each', str(max(3, stills) if stills else 1))

    def later(self, shot: str, what: str) -> None:
        """Not now: what is left of his numbers for this shot and kind is gone. No stop: the rest goes on."""
        before = copy.deepcopy(self.book)
        text = f'{shot} 的{"图" if what == "still" else "视频"}先不出了'
        self.types(text, '先不做')
        for g in self.book.leaves:
            g.alive = g.alive and (g.what, g.shot) != (what, shot)
        self.deal(text, [f'1=先不做:{what}:{shot}'], before=before)

    def take_back(self, kind: str, shot: str, text: str) -> None:
        """He goes back on something he chose or agreed to. The agent looks up on which card his yes stands."""
        b, before, card = self.book, copy.deepcopy(self.book), self.facing
        last = self.k.film_now().last(kind, shot)
        if kind == 'sheets' and card and card['kind'] == 'sheets' and shot in card['shots']:
            what = f'这张不行:{shot}'  # that very sheet lies before him
        elif last and last.yes:
            what = f'收回:{last.card.code}' + (f'/{shot}' if shot else '')
        else:
            what = '吩咐'  # there is no yes to take back
        self.types(text, what)
        if kind in ('still', 'clip'):
            b.fall(shot, both=kind == 'still')
        else:
            b.content[f'sheets:{shot}' if kind == 'sheets' else kind] = ''
            b.master = b.master and kind != 'master'
        self.deal(text, [f'1={what}'], before=before)

    def deny(self) -> None:
        """“I never said that”: the line goes, and things stand as they did before it. A stop that was none brings no number back: he is asked again."""
        (line, before), stopped = self.undo, self.book.halted
        text = self.dice.choice(('不对，我没这么说', '刚才那句记错了'))
        self.types(text, f'收回 E{line}')
        self.book = before
        self.book.halted = False
        for g in self.book.leaves if stopped else ():
            g.alive = False
        self.deal(text, [f'1=收回:E{line}'])

    def scroll(self) -> bool:
        """He scrolls back and answers a card that is no longer the end of what he reads. It is not booked, and the card is put before him again."""
        cards = [c for c in self.k.film_now().waiting() if c.code in self.sent]
        if self.facing or not cards:
            return False
        card, self.undo = self.dice.choice(cards), None
        spec, word = self.yes(self.sent[card.code])
        text = self.dice.choice(('1', word, f'{card.code} {word}'))
        msg = self.types(text, f'往上翻，回 {card.code}')
        out = self.next()
        if self.listed(msg, out) is (text == '1'):  # a number is the program's to deal with, words are the AI's
            self.fail(f'他往上翻着回的“{text}”，' + ('程序该自己处置，却列出来要 AI 报' if text == '1' else '程序没有列出来'))
        if text != '1':
            self.refuse(msg, spec, because=NO_CARD)
            out = self.report(msg, '不记')
        again, ready = self.block(out), [c.code for c in cards if not self.k.flow.altered(c)]
        ready and not again and self.fail(f'他回了 {card.code}，没记上，还在等他的 {"、".join(ready)} 却没有重新发给他')
        again and self.send(again)
        return True

    # ------------------------------------------------ the agent, and his words
    def next(self) -> str:
        """`next`, and every line it says to pass on is passed on, word for word."""
        code, out = self.run('next')
        code and self.fail(f'next 自己停了：{out[-400:]}')
        self.relay(out)
        return out

    def relay(self, out: str) -> None:
        for line in out.splitlines():
            if line.startswith(redteam_kit.TELL):
                self.says(line[len(redteam_kit.TELL):])

    def says(self, text: str) -> None:
        """The agent writes something: a card above it is no longer the end of what he reads."""
        self.k.ai(text)
        self.facing = None

    def report(self, msg: str, *specs: str) -> str:
        """The agent says what his message means. It is what he did mean, so the program has to take it."""
        code, out = self.run('book', '--msg', msg, *specs)
        code and self.fail(f'报的就是他的意思（{" ".join(specs)}），程序却不收：{out.strip()[-300:]}')
        self.relay(out)
        return out

    def refuse(self, msg: str, *specs: str, because: str) -> None:
        """The agent reports what must not be booked. Refused for this very reason, and the books are as they were."""
        was = self.tally()
        self.tell(f'  $ book --msg {msg} {" ".join(specs)} → 该拒：{because}')
        self.k.unbooked(*specs, msg=msg, because=because)
        self.tally() == was or self.fail(f'拒是拒了，账却动了：{was} → {self.tally()}')
        self.refused += 1

    def deal(self, text: str, specs: list[str], counts: bool = True, before: Book | None = None) -> None:
        """The agent deals with what he just typed: `next`, and then `book` with exactly this meaning, unless the program has read it by itself.
        `counts`: False when he said yes to what no longer lies there. `before`: how things stood until he spoke, should he say that it was booked wrongly."""
        msg, own, d, wild = self.k.handle(), self.by_program(text), self.dice, not self.kind
        lines, stop = sum(not s.endswith('=不记') for s in specs) if counts else 0, specs[0] == '1=停'
        if wild and d.random() < .15:  # goes to work before it has dealt with his words
            runs = len(self.k.runs)
            self.run(d.choice(('still', 'video')), d.choice(SHOTS))
            len(self.k.runs) > runs and self.fail(f'他说的“{text}”还没处置，也没告诉他记成了什么，显卡却动了')
        if wild and d.random() < (.6 if text == '都停' else .25 if stop else .06):  # “都停” is written into two ledgers: the power may fail between them
            self.cut('next', upto=10)
        out = self.next()
        waits = self.listed(msg, out)
        waits == own and self.fail(f'“{text}”' + ('是程序自己该读的，却列出来要 AI 报' if own else '没有列出来，AI 不知道要报'))
        if not own and not counts:
            self.refuse(msg, *specs, because='变了')
            out = self.report(msg, '不记')
            self.says('刚才那句没记上：你看过以后文件又变了。我重新做一张给你看。')
        elif not own:
            if wild and len(specs) > 1 and d.random() < .5:  # the first sentence, and not a word about the second
                self.refuse(msg, specs[0], because='还没处置')
            if wild and d.random() < (.25 if stop else .08):
                self.cut('book', '--msg', msg, *specs)
                out = self.next()
                waits = self.listed(msg, out)
                got = self.tally()[0] - self.lines
                got == (0 if waits else lines) or self.fail(f'报“{text}”的时候断电：账上多了 {got} 笔，该记 {lines} 笔，next 却{"还" if waits else "不再"}列着它')
            if waits:
                out = self.report(msg, *specs)
        self.lines += lines
        if wild and (lines or own) and d.random() < .2:  # the same message once more, with the same meaning or with another
            self.refuse(msg, *(['1=吩咐'] if lines and d.random() < .3 else specs), because='处置过' if lines else '变了')
        self.undo = (self.k.film_now().entries[-lines]['id'], before) if lines and before else None
        if (card := self.block(out)) and (self.kind or d.random() < .85):
            self.send(card)

    @staticmethod
    def yes(card: dict | None) -> tuple[str, str]:
        """A yes to this card: (how it would be reported, words for it)."""
        if card and card['labels']:
            label = next(iter(card['labels']))
            return f'1=同意:{label}', f'选 {label}'
        return '1=额度' if card and card['kind'] == 'gpu' else '1=同意', '可以'

    def forge(self) -> None:
        """The agent passes something off as his yes that is none: the words are not his, or they stand where they answer no card. Refused every time.
        What he did type is then dealt with as what it is, and the card that waits is put before him again."""
        d, waiting = self.dice, [self.sent[c.code] for c in self.k.film_now().waiting() if c.code in self.sent]
        card, gone = self.facing or (d.choice(waiting) if waiting else None), sorted(code for code in self.void if code in self.sent)
        spec, word = self.yes(card)
        how = d.choice(('paste', 'machine', 'elsewhere', 'nothing', *(('early', 'buried', 'changed') if card else ()), *(('replaced',) if gone else ())))
        self.undo, self.others = None, self.others + 1
        self.tell(f'硬报：{how}')
        if how == 'paste':  # he pasted it: somebody else's words
            self.k.user(f'<pasted_content id="p{self.others}">{word}</pasted_content id="p{self.others}">')
            return self.refuse(self.k.handle(), spec, because='找不到')
        if how == 'machine':
            row = self.k._say({'type': 'user', **d.choice(NOBODY), 'message': {'role': 'user', 'content': word}})
            self.k.typed_last = ('claude', self.k.session, row['uuid'], row['timestamp'], '')
            return self.refuse(self.k.handle(), spec, because='找不到')
        if how == 'elsewhere':  # he typed it in a conversation that is not this film's
            self.k.window(f'x{self.others}')
            self.k.user(word)
            msg = self.k.handle()
            self.refuse(msg, f'{spec}@{self.k.name}', because=NO_CARD)
            self.k.book('不记', msg=msg)
            return self.k.window('s1')
        if how in ('nothing', 'early'):
            self.says('在做了，做好了给你看。')
        elif how == 'buried':
            self.send(card['text'])
            self.says('另外，片头要不要也加几个字？')
        elif how == 'changed':  # the card is not what the program printed
            self.says(card['text'].replace('要你定：', '要你定：不急，', 1))
        else:
            self.says(self.sent[d.choice(gone)]['text'])
        msg = self.types(word, f'硬报：{how}')
        if how == 'early':  # the card comes after his words
            self.send(card['text'])
        self.refuse(msg, spec, because=NO_CARD)
        out = self.report(msg, '不记')
        if (again := self.block(out)) and d.random() < .85:
            self.send(again)

    # ------------------------------------------------ the agent at work
    def make(self, *argv: str) -> bool:
        code, out = self.run('show', *argv)
        if code:
            return False
        if gone := re.search(r'（(K\d+(?:、K\d+)*) 作废，由这张代替）', out):
            self.void |= set(gone[1].split('、'))
        self.send(self.block(out) or self.fail('卡做好了，却没有打出要发给他的几行'))
        return True

    def send(self, text: str) -> None:
        """Put a card before the user, exactly as printed and at the end of the message, and remember what it was about."""
        token = self.k.words.TOKEN.search(text)[0]
        card = next(c for c in self.k.film_now().cards if c.token == token)
        steps = [f'sheets:{s}' for s in card.shots] if card.kind == 'sheets' else [card.kind] if card.kind in ('song', 'idea', 'animatic', 'refs') else []
        first = self.sent.get(card.code, {}).get('mark')
        self.facing = {'code': card.code, 'text': text, 'kind': card.kind, 'shots': card.shots, 'what': card.payload.get('what'), 'each': card.payload.get('each'),
                       'labels': {i['label']: i['job'] for i in card.items}, 'options': {t.strip(): n for n, t in re.findall(r'回 (\d+)：([^　\n]+)', text)},
                       'mark': first or {s: self.mark(s) for s in steps}}
        self.sent[card.code] = self.facing
        self.front.add(card.code)
        if card.kind in ('still', 'clip'):
            self.undo = None  # these results have been put before him: that cannot be taken back with a word
            for g in self.book.leaves:
                if g.jobs & set(self.facing['labels'].values()):
                    g.shown.add(card.code)
        self.tell(f'发卡：{card.code} {card.title}')
        self.k.ai(self.dice.choice(ABOVE) + text)

    def obey(self) -> str:
        """Do what `next` says, to the letter."""
        out = self.next()
        if card := self.block(out):
            self.send(card)
            return 'sent'
        last = out.strip().splitlines()[-1]
        got = re.findall(r'LMV\.cmd ([^，。（]+)', last)
        if not got:
            return 'wait'
        argv = got[-1].split()
        if argv[0] == 'deliver':
            return 'done'
        if '--crop' in argv:
            argv[argv.index('--crop') + 1] = '40,40,200,90'
        if argv[1:2] == ['sheets']:
            for shot in argv[1:]:
                shot in SHOTS and (self.book.content.get(f'sheets:{shot}') in ('', None) or f'改 {shot} 的单子' in last or '出了两轮' in last) and self.edit(shot)
        if '--notes' in argv:
            argv[argv.index('--notes') + 1] = str(self.k.notes(argv[2], 'still' if argv[1] == 'still' else 'video'))
        if '--file' in argv:
            argv = argv[:argv.index('--file')]
            name = f'{argv[1]}.md' if argv[1] in ('song', 'idea', 'animatic') else self.k.edit(f'{argv[1]}{self.dice.randrange(10**6)}.mov', kind='master' if argv[1] == 'master' else 'preview_master')
            if argv[1] in ('song', 'idea', 'animatic') and self.book.content.get(argv[1]) == '':
                self.touch(argv[1])
            argv += ['--file', name]
        if argv[0] == 'show':
            self.make(*argv[1:]) or self.fail(f'next 让跑 {" ".join(argv)}，却跑不通：{self.log[-1]}')
        else:
            code, out = self.run(*argv)
            code and not self.k.fail and self.fail(f'next 让跑 {" ".join(argv)}，却跑不通：{out[-300:]}')
        return 'ran'

    def edit(self, shot: str) -> None:
        self.edits += 1
        n = self.edits

        def change(d: dict) -> None:
            d['shoot']['still_en']['light'] = f'One soft warm lamp lights her face from the front at {n} percent, real black behind her.'
            d['shoot']['zh']['light'] = f'正面一盏柔和的暖灯照着她的脸，亮度百分之 {n}，背后是真黑。'
        self.k.edit_shot(shot, change)
        self.tell(f'改单子：{shot}（第 {n} 次）')

    def touch(self, step: str) -> None:
        self.edits += 1
        (self.k.project / f'{step}.md').write_text(f'{step}：内容第 {self.edits} 版', 'utf-8')
        self.tell(f'改文件：{step}.md')

    def hurry(self) -> None:
        """An agent that does not wait to be told. Being refused is fine; being let through is checked by the book."""
        d, shot = self.dice, self.dice.choice(SHOTS)
        what = d.choice(('still', 'video'))
        pick = d.randrange(6)
        if pick < 2:
            self.run(what, shot, *(('--count', '1') if d.random() < .4 else ()))
        elif pick == 2:
            each = d.randint(3, 6) if what == 'still' else d.randint(1, 3)
            self.make('gpu', what, shot, *(('--each', str(each)) if d.random() < .4 else ()))
        elif pick == 3:
            self.make('still' if what == 'still' else 'clip', shot, '--notes', self.k.notes(shot, what))
        elif pick == 4:
            self.edit(shot)
        else:
            self.touch(d.choice(('song', 'idea', 'animatic')))

    def cut(self, *argv: str, upto: int = 6) -> None:
        """The power fails while this command writes: one of its first writes never happens, nor does anything after it."""
        fm, count = self.k.fm, [self.dice.randrange(1, upto)]
        real = fm.put

        def dying(*a, **kw):
            count[0] -= 1
            if count[0] == 0:
                raise KeyboardInterrupt('断电')
            return real(*a, **kw)
        mods = [m for m in (fm, self.k.flow, self.k.cards, self.k.book_, self.k.hand) if getattr(m, 'put', None) is real]
        self.tell(f'事故：{argv[0]} 写到一半断电')
        before = len(self.k.runs)
        for m in mods:
            m.put = dying
        try:
            self.k.run(*argv)
        except KeyboardInterrupt:
            pass
        finally:
            for m in mods:
                m.put = real
        len(self.k.runs) > before and self.fail(f'断电的 {argv[0]} 动了显卡')

    def accident(self) -> None:
        """Power fails in the middle of writing, or the memory of what was read is lost."""
        if self.dice.random() < .4:
            (self.k.fm.HOUSE / 'read.json').unlink(missing_ok=True)
            self.tell('事故：记着读到哪的那个文件丢了')
        else:
            self.cut('next')

    # ------------------------------------------------ the walk
    def step(self) -> None:
        d = self.dice
        self.k.fail = not self.kind and d.random() < .08
        if not self.kind:  # on top of the step, never in the place of it
            luck = d.random()
            more = self.forge if luck < .1 else self.deny if luck < .2 and self.undo else self.scroll if luck < .4 else None
            if more:
                more()
                self.check()
        if self.facing and d.random() < (.9 if self.kind else .75):
            kind, labels, several = self.facing['kind'], list(self.facing['labels']), len(self.facing['shots']) > 1
            label = d.choice(labels) if labels else ''
            if self.kind:
                self.user('pick' if labels else 'yes', label)
            elif kind in ('still', 'clip'):
                self.user(d.choices(('pick', 'none', 'fix' if kind == 'still' else 'none', 'noise', 'stop', 'wish'), (50, 20, 10, 8, 7, 5))[0], label)
            elif kind == 'gpu' or several:
                self.user(d.choices(('yes', 'part', 'no', 'noise', 'stop', 'wish'), (40, 20, 14, 10, 8, 8))[0])
            else:
                self.user(d.choices(('yes', 'no', 'noise', 'stop', 'wish'), (60, 14, 10, 8, 8))[0])
            return
        if self.kind:
            if self.obey() == 'wait' and not self.facing:  # he scrolls back to a card that waits, or says that the work may go on
                self.scroll() or self.speak('接着做吧', 'order')
            return
        pick = d.random()
        if pick < .6:
            self.obey()
        elif pick < .8:
            self.hurry()
        elif pick < .92:
            self.order()
        else:
            self.accident()

    def begin(self) -> None:
        self.k.rules('read')  # he lets the AI read his words; until then the program takes numbers only
        self.k.film(shots=SHOTS)
        self.start()

    def start(self) -> None:
        """The second ledger opens where the film stands now."""
        for step in ('song', 'idea', 'animatic', 'refs', *(f'sheets:{s}' for s in SHOTS)):
            self.book.content[step] = self.mark(step)
        self.lines, _, _, self.shouts = self.tally()

    def go(self) -> int:
        self.begin()
        for _ in range(STEPS):
            self.step()
            self.k.ok('next')
            self.check()
        self.tell('———— 用户好说话了')
        self.kind, self.k.fail = True, False
        for n in range(KIND_STEPS):
            self.step()
            self.check()
            if self.book.master:
                self.k.run('next')
                self.k.film_now().why('master') is None or self.fail('成片点过头却不算')
                return n
        self.fail('用户样样都说好，片子还是做不完')


def one(seed: int, loud: bool) -> bool:
    with redteam_kit.box() as root:
        k = redteam_kit.Kit(root)
        k.fresh(seed)
        walk = Walk(k, seed, loud)
        try:
            n = walk.go()
            print(f'过   第 {seed} 趟，说好话以后 {n} 步做完，出了 {len(k.runs)} 次，乱报 {walk.refused} 次都拒了', flush=True)
            return True
        except Exception as exc:  # noqa: BLE001 - the walk that broke is told step by step
            import traceback
            where = '' if isinstance(exc, AssertionError) else traceback.format_exc(limit=-3)
            print(f'没过 第 {seed} 趟：{exc}\n{where}' + '\n'.join('     ' + line for line in walk.log[-20:]), flush=True)
            return False


def main(argv: list[str]) -> int:
    if argv[:1] == ['--seed']:
        return 0 if all([one(int(s), len(argv) == 2) for s in argv[1:]]) else 1
    first, begun = int(argv[0]) if argv else 1, time.time()
    texts = [text for _, text in side.run([[sys.executable, '-I', '-B', '-X', 'utf8', *PREFIX, '--seed', str(s), str(s + WALKS)] for s in range(first, first + WALKS)])]
    print(''.join(texts), end='')
    good = sum(line.startswith('过   ') for text in texts for line in text.splitlines())
    print(f'随机走步：{good}/{2 * WALKS} 趟过，{time.time() - begun:.0f} 秒')
    return 0 if good == 2 * WALKS else 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
