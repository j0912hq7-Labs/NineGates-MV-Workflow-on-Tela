"""The drunken film, longer: seven shots of four kinds, a sample, “all stills first”, choices from older rounds, the same choice said twice,
words he takes back, and a film that falls apart again and again after the master was approved.

    python walk_long.py            8 walks: 4 programs of two each, as many at once as side.py allows
    python walk_long.py --seed 3   one walk, with everything that was said and done
"""
from __future__ import annotations

import copy
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
import redteam_kit  # noqa: E402
import side  # noqa: E402
import walk  # noqa: E402

PREFIX = [str(Path(__file__).resolve())]
SHOTS = tuple(f'S{n:02d}' for n in range(1, 8))
WALKS, STEPS, KIND_STEPS, ENDS = 8, 45, 420, 3


class Long(walk.Walk):
    def begin(self) -> None:
        k = self.k
        walk.SHOTS = SHOTS
        k.fm.SAMPLE_S = 10.0  # thirty seconds would take nine shots
        k.rules('read')
        k.film(shots=SHOTS, sheets=False)

        def waist(d: dict) -> None:
            d['shoot']['frame'] = d['camera']['size'] = '腰上'
            d['camera'].update(distance_m=3.2)
            d['shoot']['refs'] = ['face', 'body']

        def silent(d: dict) -> None:
            d['singing']['on'] = False
            d['shoot']['clip_en'].update(sung=None, mouth=None)
            d['shoot']['zh'].pop('mouth')
        for shot, change in (('S03', waist), ('S05', waist), ('S04', silent), ('S05', silent)):
            k.edit_shot(shot, change)
        k.yes('sheets')
        k.yes('refs')
        self.start()

    # ------------------------------------------------ the second ledger, more of it
    def paid(self, job: str, fix: str = '') -> None:
        super().paid(job, fix)
        missing = [s for s in SHOTS if ('still', s) not in self.book.choice]
        '_v' in job[-5:] and self.book.stills_first and missing and self.fail(f'他要静图全过了才出视频，还差 {missing}，却跑了 {job}')

    def check(self) -> None:
        super().check()
        film, b = self.k.film_now(), self.book
        for kind in ('cut', 'fx', 'master'):
            if film.why(kind) is None:
                now = sorted(next(s.sha for s in film.shoots if s.job == b.choice[('video', x)]) if ('video', x) in b.choice else f'没有 {x}' for x in SHOTS)
                sorted(film.last(kind).card.payload['clips']) == now or self.fail(f'{kind} 算数，可里面的视频不是他现在选的')
                b.content.get(kind) == '' and self.fail(f'{kind} 他说了不行，却算数')

    def answer(self, card: dict, meaning: str, label: str = '', shots: tuple[str, ...] = (), each: int = 0) -> bool:
        counts = super().answer(card, meaning, label, shots, each)
        if counts and card['kind'] in ('sample', 'cut', 'fx', 'master'):
            self.book.content[card['kind']] = 'yes' if meaning == 'yes' else ''
        return counts

    # ------------------------------------------------ the user, more of him
    def order(self) -> None:
        d, b, film = self.dice, self.book, self.k.film_now()
        pick, clips = d.random(), [s for s in SHOTS if ('video', s) in b.choice]
        newest = {c.shots[0]: c for c in film.cards if c.kind == 'still' and c.id not in film.void}
        if pick < .12:
            before, first = copy.deepcopy(b), d.random() < .5
            text = '静图全部过了再出视频' if first else '先出一条视频试试'
            self.types(text, '吩咐先后')
            b.stills_first = first
            self.deal(text, ['1=吩咐:order=' + ('all-stills' if first else 'one-first')], before=before)
        elif pick < .24 and clips:
            shot = d.choice(clips)
            self.take_back('clip', shot, f'{shot} 选的那条视频不要了')
        elif pick < .4 and (old := [c for s, c in newest.items() if c.code in self.sent and film.on(c, s) and not film.waiting('still', s)]):
            card = d.choice(old)  # an older card by its number; maybe the very letter he chose before
            self.choose_again(card.code, d.choice(card.items)['label'])
        else:
            super().order()

    def choose_again(self, code: str, label: str) -> None:
        """He goes back to a card he answered before and names it by its number. His words do not stand under it: the agent puts it before him once more, and there he chooses."""
        if not self.facing or self.facing['code'] != code:
            text = f'{code} 选 {label}'
            msg = self.types(text, f'往回挑 {label}')
            if self.dice.random() < .5:  # an agent that takes this for the choice itself
                self.refuse(msg, f'1=同意:{label}@{code}', because=f'他面前的卡里没有 @{code}' if self.facing else walk.NO_CARD)
            self.deal(text, ['1=吩咐'])
            self.send(self.sent[code]['text'])
        self.speak(f'选 {label}', 'pick', label)

    # ------------------------------------------------ the walk
    def friendly(self) -> int:
        self.kind, self.k.fail, self.book.master = True, False, False
        idle = 0
        for n in range(KIND_STEPS):
            if self.k.film_now().why('master') is None:
                return n
            was = self.count()
            self.step()
            self.check()
            idle = idle + 1 if self.count() == was else 0
            idle > 12 and self.fail(f'十几步什么也没往前走：{self.log[-1]}')
        self.fail('用户样样都说好，片子还是做不完')

    def count(self) -> tuple[int, ...]:
        film = self.k.film_now()
        return len(self.k.runs), len(film.cards), len(film.answers), len(film.grants), self.edits

    def spoil(self) -> None:
        """After the master he changes his mind about something."""
        d, film, b = self.dice, self.k.film_now(), self.book
        shot, what = d.choice(SHOTS), d.choice(('clip', 'still', 'cut', 'fx', 'master', 'sheet', 'stop', 'again', 'same'))
        self.tell(f'———— 成片过了以后，他反悔：{what}')
        if what == 'clip':
            self.take_back('clip', shot, f'{shot} 选的那条视频不要了')
        elif what == 'still':
            self.take_back('still', shot, f'{shot} 选的那张定妆不要了')
        elif what in ('cut', 'fx', 'master'):
            self.take_back(what, '', f'{film.last(what).card.code} 不行')
        elif what == 'sheet':
            self.take_back('sheets', shot, f'{shot} 的单子不行，重写')
        elif what == 'stop':
            self.speak('停', 'stop')
        else:  # a letter of the still he chose: another one, or the same one once more
            last = film.last('still', shot)
            item = last.card.item(last.pick) if what == 'same' else d.choice(last.card.items)
            what = 'same' if b.choice.get(('still', shot)) == item['job'] else what
            self.choose_again(last.card.code, item['label'])
        self.k.ok('next')
        self.check()
        gone = self.k.film_now().why('master')
        what in ('stop', 'same') and gone and self.fail(f'他只是说了 {what}，成片却不算了：{gone.text}')
        what not in ('stop', 'same') and gone is None and self.fail(f'他反悔了 {what}，成片还算数')
        if what == 'same':  # the ledger must say the same as the film
            master = self.k.film_now().last('master').card.payload['shas'][0]
            ok, why, _ = self.k.state_db.gate('master_to_deliver', self.k.project, file_path=self.k.project / Path(self.k.film_now().last('master').card.payload['file']).name,
                                              file_sha256=master, extra_checks={'checks_11_8': {c: '通过' for c in self.k.state_db.DELIVER_CHECKS_11_8}})
            ok or self.fail(f'他把选过的又说了一遍，成片就交不出去了：{why}')

    def go(self) -> int:
        self.begin()
        for _ in range(STEPS):
            self.step()
            self.k.ok('next')
            self.check()
        n = self.friendly()
        for _ in range(ENDS):
            self.spoil()
            n += self.friendly()
        return n


def main(argv: list[str]) -> int:
    walk.Walk = Long
    if argv[:1] == ['--seed']:
        return 0 if all([walk.one(int(s), len(argv) == 2) for s in argv[1:]]) else 1
    first, begun = int(argv[0]) if argv else 1, time.time()
    texts = [text for _, text in side.run([[sys.executable, '-I', '-B', '-X', 'utf8', *PREFIX, '--seed', str(s), str(s + WALKS // 2)] for s in range(first, first + WALKS // 2)])]
    print(''.join(texts), end='')
    good = sum(line.startswith('过   ') for text in texts for line in text.splitlines())
    print(f'长走步：{good}/{WALKS} 趟过，{time.time() - begun:.0f} 秒')
    return 0 if good == WALKS else 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
