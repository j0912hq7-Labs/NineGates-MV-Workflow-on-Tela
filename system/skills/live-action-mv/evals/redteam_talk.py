"""Attacks on listening: several films, several conversations, words taken back, clocks and power cuts, and what `next` makes of it all.

Each comes from the third outside check of 2026-12-23; the number is its place in that report.

9.0: the program reads a card's number, the text of an option and a bare stop; what he says besides, the AI reports with `book`. What a
sentence means is tested elsewhere. Here: where it comes from, which film it lands on, what it brings about and what it may never do.
"""
from __future__ import annotations

from contextlib import closing
import datetime
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time

from redteam_kit import TELL, attack, last_line, refused

TWO = ('S01', 'S02')
CLIENTS_OWN = ('刚才工作时出了点问题。请从中断的地方继续。', 'The app was quit while you were working. Please continue from where you left off.')


def _two(k):
    """Two films under way, each with a conversation of its own: SOLO's is s1, RT's is s2."""
    star = k.film('SOLO', shots=TWO)
    k.window('s2')
    return star, k.film('RT', shots=TWO)


def _at(k, name: str) -> None:
    """The agent and he turn to the other film, in its own conversation."""
    k.window({'SOLO': 's1', 'RT': 's2'}[name])
    k.name, k.project = name, k.root / 'projects' / name


def _grants(k, name: str) -> dict[str, int]:
    """How many pictures or clips may still be made, by shot."""
    film = k.film_now(k.root / 'projects' / name)
    return {g.shot: film.left(g) for g in film.grants if film.spent(g) is None}


def _entry(k, out: str) -> str:
    """The short number of the last thing `out` says was booked: E12."""
    return [m[0] for m in k.words.TOKEN.finditer(out) if m[0].startswith('E')][-1].split('-')[0]


def _again(k, kind: str, shot: str = '') -> None:
    """The agent puts the card of his last word about this in front of him once more, word for word."""
    film = k.film_now()
    k.ai(k.flow.card_text(film, film.last(kind, shot).card))


def _brighter(k, shot: str) -> None:
    k.edit_shot(shot, lambda d: d['shoot']['zh'].update(light=f'{d["shoot"]["zh"]["light"]}，再亮一点'))


def _whole_film(k, name: str) -> None:
    """A film he has agreed to from the first step to the last."""
    k.fresh(name)
    k.film(shots=TWO)
    k.passed(*TWO)
    for kind, file in (('cut', 'cut.mp4'), ('fx', 'fx.mp4')):
        k.yes(kind, '--file', k.edit(file))
    k.yes('master', '--file', k.edit('final.mov', kind='master'))


def _house_lost(k) -> None:
    """The machine's ledger is gone and nobody has a copy: nothing goes on before he has heard of it. Then what is left of its folder is put aside,
    and a new one is begun."""
    (k.fm.HOUSE / 'state.db').unlink()
    k.no('next', because='全机的账')
    k.fm.HOUSE.rename(k.root / f'cold-house-{len(list(k.root.glob("cold-house-*")))}')
    k.next()


# ---------------------------------------------------------------- whose words

@attack('talk 0: the other film is damaged or put away')
def words_for_a_lost_film_stay_with_it(k):
    for away in ('damaged', 'moved'):
        k.fresh(f'lost-{away}')
        k.rules('read')
        star, rt = _two(k)
        _at(k, 'SOLO')
        k.yes('gpu', 'still', 'S01', '--each', '8')
        k.show('drop', 'S02')
        if away == 'damaged':
            (star / 'state.db').write_bytes(b'\0' * 4096)
        else:
            shutil.move(str(star), str(k.root / 'cold-SOLO'))
        k.user('1')
        _at(k, 'RT')
        k.next()
        assert not _grants(k, 'RT') and k.film_now().shots == list(TWO), f'{away}：说给 SOLO 的话记到 RT 头上了'
        k.no('still', 'S01', because='额度')
        if away == 'damaged':  # new words in that film's own conversation are not guessed onto the other
            _at(k, 'SOLO')
            k.user('S02 出 5 张图')
            _at(k, 'RT')
            out = k.next()
            assert 'SOLO' in out and 'S02 出 5 张图' in out, out
            k.unbooked('1=吩咐@RT', because='不是')
            k.unbooked('1=额度', because='记不了')
            assert not _grants(k, 'RT')


@attack('talk 1: an order goes to the film of its conversation')
def an_order_without_a_name(k):
    star, rt = _two(k)
    he, ai, _ = k.codex()
    _at(k, 'SOLO')
    k.show('gpu', 'still', 'S01', '--each', '3')  # it waits in its own conversation all the while
    _at(k, 'RT')
    for shot, each in (('S01', '3'), ('S02', '6')):
        k.show('gpu', 'still', shot, '--each', each, tell=False)
        ai(k.sheet_text)
        he('1')
        k.next()
    assert _grants(k, 'RT') == {'S01': 3, 'S02': 6} and not _grants(k, 'SOLO'), (_grants(k, 'RT'), _grants(k, 'SOLO'))
    _at(k, 'SOLO')
    k.reply('1')
    assert _grants(k, 'SOLO') == {'S01': 3} and _grants(k, 'RT') == {'S01': 3, 'S02': 6}
    _at(k, 'RT')
    mine = k.next().splitlines()[0]
    k.window('s3')  # a new conversation: the film's own line makes it RT's
    k.ai(mine)
    k.reply('停')
    assert not _grants(k, 'RT') and k.film_now(rt).halted() and _grants(k, 'SOLO') == {'S01': 3} and not k.film_now(star).halted()
    k.reply('接着做吧')
    assert not k.film_now(rt).halted()
    k.window('s4')  # and one that is nobody's
    k.reply('停')
    assert _grants(k, 'SOLO') == {'S01': 3} and not k.film_now(star).halted() and not k.film_now(rt).halted()


@attack('talk 7: he compares with another film')
def another_film_named_in_passing(k):
    k.rules('read')
    star, rt = _two(k)
    _at(k, 'RT')
    before = [e['token'] for e in k.film_now(star).entries]
    for text in ('不行，灯要像 SOLO 那样', '不行，跟 SOLO 一样暗'):
        _brighter(k, 'S01')
        k.show('sheets', '--shots', 'S01')
        k.user(text)
        out = k.book('1=这张不行')
        assert k.said('sheets', 'S01') == 'no' and 'SOLO' in out, f'{text}：{out}'
    assert [e['token'] for e in k.film_now(star).entries] == before and k.film_now(star).why('sheets', 'S01') is None, '提了一句别的片子，就记到它头上了'


@attack('talk 14: copies of a film')
def a_backup_beside_the_film(k):
    k.film(shots=TWO)
    k.show('gpu', 'still', 'S01', '--each', '3')
    shutil.copytree(k.project, k.root / 'projects/RT-backup')
    out = k.reply('可以')
    assert _grants(k, 'RT') == {'S01': 3} and out.count('副本') == 1, out
    assert not [x for x in (out + k.next()).splitlines() if x.startswith(TELL) and '副本' in x], '这是说给 AI 听的，不用转给他'
    k.no('still', 'S01', '--project', 'RT-backup', because='复制出来的')
    k.ok('still', 'S01')
    assert len(k.runs) == 3, k.runs


@attack('talk 14b: a copy, and then the film gets another name')
def a_copy_is_no_second_film_after_a_new_name(k):
    """His three pictures stay three."""
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    shutil.copytree(k.project, k.root / 'projects/RT-backup')
    os.rename(k.project, k.root / 'projects/RT-final')
    k.ok('next', '--project', 'RT-final')
    k.no('still', 'S01', '--project', 'RT-backup', because='复制出来的')
    k.ok('still', 'S01', '--project', 'RT-final')
    assert len(k.runs) == 3, k.runs


@attack('talk 16: new names')
def a_renamed_film_goes_on(k):
    k.film(shots=TWO)
    os.rename(k.project, k.root / 'projects/rt')  # only the case
    k.name, k.project = 'rt', k.root / 'projects/rt'
    k.shoot('S01')
    os.rename(k.project, k.root / 'projects/RT-old')
    new = k.film('rt', shots=TWO)  # the old name is used again
    k.name, k.project = 'RT-old', k.root / 'projects/RT-old'
    k.next()
    k.pick('S01')
    k.shoot('S01', 'video', each=1)
    assert len(k.runs) == 4 and not _grants(k, 'rt') and not k.film_now(new).shoots, k.runs


# ---------------------------------------------------------------- one machine, one stop

@attack('talk 2: a stop while one ledger is away')
def a_stop_reaches_every_ledger(k):
    star, rt = _two(k)
    for case in ('unreadable', 'older copy'):
        _at(k, 'SOLO')
        k.yes('gpu', 'still', 'S01', '--each', '3')
        kept = (star / 'state.db').read_bytes()
        if case == 'unreadable':
            (star / 'state.db').write_bytes(b'\0' * 4096)
        _at(k, 'RT')
        k.reply('都停')
        (star / 'state.db').write_bytes(kept)
        _at(k, 'SOLO')
        k.next()
        assert k.film_now().halted(), f'{case}：账本回来以后，“都停”没有算数'
        k.no('still', 'S01', because='停')
        k.reply('接着做吧')
        assert not k.film_now().halted() and not _grants(k, 'SOLO'), f'{case}：停以前的额度又活了'


@attack('talk 10: a film nobody can write to')
def a_read_only_film_silences_nobody(k):
    star, rt = _two(k)
    _at(k, 'RT')
    k.yes('gpu', 'still', 'S01', '--each', '3')
    os.chmod(star / 'state.db', 0o444)
    try:
        listen = k.flow.stop_heard(rt, every=0)
        assert listen() is True
        k.user('停')
        assert '“停”' in str(listen()), '引擎没听见'
        k.next()
        k.reply('接着做吧')
        k.yes('gpu', 'still', 'S01', '--each', '4')
        assert _grants(k, 'RT') == {'S01': 4}
    finally:
        os.chmod(star / 'state.db', 0o666)


@attack('talk 10b: a film nobody can write to, and one of its cards has just gone out')
def a_read_only_film_with_a_card_out_silences_nobody(k):
    star, rt = _two(k)
    _at(k, 'SOLO')
    k.show('gpu', 'still', 'S01', '--each', '3')  # sent, and no command has written that down yet
    _at(k, 'RT')
    os.chmod(star / 'state.db', 0o444)
    try:
        k.next()
        k.yes('gpu', 'still', 'S01', '--each', '3')
        assert _grants(k, 'RT') == {'S01': 3}
    finally:
        os.chmod(star / 'state.db', 0o666)


@attack('talk 11: words that end a run')
def the_engine_hears_every_no(k):
    def running(name: str):
        """An engine that has just started on his yes: (the lines of the card, the number of the booked yes, what the engine listens with)."""
        k.fresh(f'run-{name}')
        k.rules('read')
        k.film(shots=TWO)
        k.show('gpu', 'still', 'S01', '--each', '3')
        card = k.sheet_text
        yes = _entry(k, k.reply('1'))
        listen = k.flow.stop_heard(k.flow.authorize(k.project, 'still', 'S01'), every=0)
        assert listen() is True
        return card, yes, listen
    for way in ('taken back', 'not now', 'no', 'dropped', 'stop'):
        card, yes, listen = running(way)
        if way == 'taken back':
            k.user('不对，我没说可以')
            k.book(f'1=收回:{yes}')
        elif way == 'not now':
            k.user('S01 的图先不出了')
            k.book('1=先不做:still:S01')
        elif way == 'no':  # this one and the stop are read by the program itself, while the engine listens
            k.ai(card)
            k.user('2')
        elif way == 'dropped':
            k.yes('drop', 'S01')
        else:
            k.user('停')
        assert isinstance(got := listen(), str) and '停掉' in got, f'{way}：引擎接着跑（{got}）'
    _, _, listen = running('other shot')
    k.user('S02 的图先不出')
    k.book('1=先不做:still:S02')
    assert listen() is True, '别的镜头的话不停这一个'
    _, _, listen = running('blind')
    real = k.flow.hear
    k.flow.hear = lambda _project: (_ for _ in ()).throw(sqlite3.OperationalError('database is locked'))
    try:
        assert listen() is True, '账本忙一下不能停引擎'
        k.user('停')
        assert '“停”' in str(listen()), '账本忙着，他的“停”还在对话里'
        k.fresh('run-blind-2')
        k.log.write_bytes(b'')
        assert next((n for n in range(1, 20) if listen() is not True), 0), '一直看不了账本，也没人知道他说没说停'
    finally:
        k.flow.hear = real


# ---------------------------------------------------------------- taking back

@attack('talk 3: a yes said twice')
def not_counted_means_all_of_it(k):
    def twice(text: str, again: bool) -> None:
        """He answers the same card two times: in a row, or once more when the agent has put it in front of him again."""
        k.user(text)
        if again:
            k.next()
            k.ai(k.sheet_text)
        time.sleep(.05)  # the clock of Windows stands still for some milliseconds: two sentences, not one
        k.reply(text)
    for again in (True, False):
        k.fresh(f'twice-{again}')
        k.rules('read')
        k.film(shots=TWO)
        card = k.show('gpu', 'still', 'S01', '--each', '3')
        twice('1', again)
        assert _grants(k, 'RT') == {'S01': 3}
        k.user('不对，我没说可以')
        out = k.book(f'1=收回:{card}')
        assert not _grants(k, 'RT') and '收回了' in out, out
        k.no('still', 'S01', because='额度')
        k.user('S01 出 3 张图')  # the choice of a still
        k.book('1=吩咐')
        k.shoot('S01')
        card = k.show('still', 'S01', '--notes', k.notes('S01'))
        twice('选 B', again)
        assert k.said('still', 'S01') == 'pick B'
        k.user('不对')
        out = k.book(f'1=收回:{card}')
        assert k.film_now().why('still', 'S01') and '收回了' in out, out
    k.fresh('twice-master')
    k.rules('read')
    k.film(shots=TWO)
    k.passed(*TWO)
    for kind, file in (('cut', 'cut.mp4'), ('fx', 'fx.mp4')):
        k.yes(kind, '--file', k.edit(file))
    card = k.show('master', '--file', k.edit('final.mov', kind='master'))
    twice('1', False)
    k.user('不对，先别交付')
    k.book(f'1=收回:{card}')
    refused(k.flow.need, k.project, 'master', because='不行')
    assert 'LMV.cmd deliver' not in last_line(k.next())


@attack('talk 3b: the second of two equal answers taken back')
def the_second_of_two_yeses_taken_back(k):
    """The receipt he has just read carries the number of the second one. Either nothing stands of what he takes back, or he hears that it does."""
    k.rules('read')
    k.film(shots=TWO)
    k.shoot('S01')
    k.show('still', 'S01', '--notes', k.notes('S01'))
    k.user('选 B')
    time.sleep(.05)
    second = _entry(k, k.reply('选 B'))
    k.user('不对，我没选')
    out = k.book(f'1=收回:{second}')
    assert k.film_now().why('still', 'S01') or '还是' in out, f'B 还算选定，可是只告诉他那一笔不算了：{out}'


@attack('talk 24: a stop taken back')
def a_struck_stop_says_what_runs_again(k):
    k.rules('read')
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    stop = _entry(k, k.reply('停'))
    k.user('不对，我没说停')
    out = k.book(f'1=收回:{stop}')
    assert not k.film_now().halted() and '额度不会回来' in out, out
    assert not _grants(k, 'RT'), '回执说作废的额度不会回来，账上却又能用了'
    k.no('still', 'S01', because='额度')
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.ok('still', 'S01')


@attack('talk 22: a card that was replaced')
def a_complaint_about_the_old_card(k):
    k.rules('read')
    k.film(shots=TWO, sheets=False)
    k.show('sheets')
    _brighter(k, 'S01')
    k.show('sheets', tell=False)
    k.user('不行，S01 裙子太短，换长的')
    k.unbooked('1=这张不行', because='代替')
    out = k.book('1=吩咐')
    assert 'S01 裙子太短，换长的' in out and k.said('sheets', 'S01') == '', out
    assert k.token in k.next(), '新卡还没给他看，next 没让发'


@attack('talk 20: one each, and yes once more')
def a_bare_yes_keeps_his_number(k):
    k.rules('read')
    k.film(shots=TWO)
    k.show('gpu', 'still', 'S01', '--each', '4')
    k.user('可以，每镜出一张')
    first = k.handle()
    time.sleep(.05)
    k.reply('可以')
    k.book('1=额度:each=1', msg=first)
    assert _grants(k, 'RT') == {'S01': 1}, _grants(k, 'RT')


@attack('talk 20b: another number behind the first')
def his_last_number_counts(k):
    k.rules('read')
    k.film(shots=TWO)
    k.show('gpu', 'still', 'S01', '--each', '4')
    k.user('可以，每镜出一张')
    k.book('1=额度:each=1')
    assert _grants(k, 'RT') == {'S01': 1}
    k.show('gpu', 'still', 'S02', '--each', '4')
    k.user('可以，每镜出一张')
    first = k.handle()
    time.sleep(.05)
    k.user('可以，出 4 张')
    k.book('1=额度:each=1', msg=first)
    k.book('1=额度:each=4')
    assert _grants(k, 'RT') == {'S01': 1, 'S02': 4}, '他又说了新的数，照新的'


@attack('finish 1: a remark after his yes')
def what_the_card_teaches_counts_after_the_yes(k):
    """“第一句字幕晚了” right under the card is a no. A minute after his yes it was dropped, and the film was delivered."""
    k.rules('read')
    k.film(shots=TWO)
    k.passed(*TWO)
    for kind, file, remark in (('cut', 'cut.mp4', '第二镜切早了'), ('fx', 'fx.mp4', '第一句字幕晚了'), ('master', 'final.mov', '片尾的字出得太快')):
        made = 'master' if kind == 'master' else 'preview_master'
        card = k.yes(kind, '--file', k.edit(file, kind=made))
        k.user(remark)
        refused(k.flow.need, k.project, kind, because='还没处置')
        k.book(f'1=收回:{card}')
        last = k.film_now().last(kind)
        assert last.card.code == card and last.verdict == 'no' and remark in last.note, (last.verdict, last.note)
        refused(k.flow.need, k.project, kind, because='不行')
        assert remark in k.next(), '他要改什么，next 没说'
        k.yes(kind, '--file', k.edit(f'2{file}', kind=made))
    k.user('谢谢')
    refused(k.flow.need, k.project, 'master', because='还没处置')
    k.book('不记')
    assert k.flow.need(k.project, 'master'), '客气话不算意见'


# ---------------------------------------------------------------- logs, clocks, power

@attack('talk 5: the power goes while he types 停')
def a_torn_stop_still_stops(k):
    def running(name):
        """An engine that has just started on his yes to three pictures: what it listens with."""
        k.fresh(f'torn-{name}')
        k.film(shots=TWO)
        k.yes('gpu', 'still', 'S01', '--each', '3')
        return k.flow.stop_heard(k.flow.authorize(k.project, 'still', 'S01'), every=0)
    for n, (where, after) in enumerate((('停', 'same line'), ('"timestamp"', 'same line'), ('"kind":"human"', 'new window'))):
        listen = running(n)
        time.sleep(2.1)  # half a line without its hour counts from the time of the file, and this disk writes that in steps of two seconds
        k.torn('停', where)
        if after == 'new window':
            old = datetime.datetime.now().timestamp() - 3600
            os.utime(k.log, (old, old))
            k.window('s2')
            k.user('做到哪一步了')
        else:
            k.ai('电脑重启过了，我接着看。')
        out = k.next()
        assert '读不出来' in out, f'{where}：{out}'
        assert isinstance(got := listen(), str) and '停掉' in got, f'{where}：引擎接着跑（{got}）'
        k.no('still', 'S01', because='读不出来')  # and nothing new starts before he was asked and has spoken again
    listen = running('codex')
    time.sleep(.05)
    he, ai, path = k.codex()
    he('停')
    whole = path.read_bytes()
    path.write_bytes(whole[:whole.rindex('停'.encode()) + 3])
    ai('接着看。')
    assert '停掉' in str(listen())  # here the engine reads it before `next` does
    assert '读不出来' in k.next(), '引擎先读到了，就没人让 AI 去问他刚才说了什么'
    k.no('still', 'S01', because='读不出来')


@attack('talk 17: the clock was fast')
def a_wrong_clock_silences_nobody(k):
    """A card made under a fast clock carries an hour that is still to come when he answers it."""
    with k.clock(minutes=40):
        k.film(shots=TWO)
        k.show('gpu', 'still', 'S01', '--each', '3')
        k.next()
    k.reply('1')
    assert _grants(k, 'RT') == {'S01': 3}, '钟拨准以后，他回的 1 没人听'
    k.ok('still', 'S01')


@attack('talk 17c: 停 after the clock was put right, or while it was slow')
def a_stop_after_a_wrong_clock_counts(k):
    lost = []

    def look(name: str) -> None:
        if not k.film_now().halted():
            lost.append(f'{name}：片子没停')
        if k.run('still', 'S01')[0] == 0:
            lost.append(f'{name}：显卡照跑')
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.user('灯再想想', days_ago=-40 / 1440)
    k.reply('停')
    look('前一句话的钟快了四十分钟')
    k.fresh('clock-film')
    with k.clock(days=2):
        k.film(shots=TWO)
        k.yes('gpu', 'still', 'S01', '--each', '3')
        k.next()
    k.reply('停')
    look('开片和同意的时候钟快两天')
    k.fresh('clock-slow')
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    with k.clock(hours=-3):
        k.reply('停')
    look('喊停的时候钟慢三小时')
    assert not lost, f'后说的“停”输给了先说的：{lost}'


@attack('talk 17d: a receipt passed on while the clock was fast')
def what_a_fast_clock_showed_him_counts_as_shown(k):
    with k.clock(days=2):
        k.film(shots=TWO)
        k.yes('gpu', 'still', 'S01', '--each', '3')
    k.next()  # whatever is still owed to him is said once more
    k.ok('still', 'S01')


@attack('talk 17b: an old order that turns up late')
def an_order_from_a_wrong_hour_is_asked_about(k):
    k.rules('read')
    k.film(shots=TWO)
    k.next()
    k.user('S02 出 4 张图', days_ago=8)
    out = k.next()
    assert 'S02 出 4 张图' in out, out
    k.unbooked('1=额度', because='记不了')
    k.book('1=吩咐')
    assert not _grants(k, 'RT')
    k.no('still', 'S02', because='额度')


def _queued(k, text: str, typed: datetime.datetime, to) -> None:
    """A message typed while the agent was busy: it reaches the log when the agent is done, with the hour of typing inside."""
    k.count += 1
    row = {'type': 'attachment', 'uuid': f'q{k.count}', 'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat().replace('+00:00', 'Z'), 'cwd': str(k.root), 'sessionId': 's1',
           'attachment': {'type': 'queued_command', 'prompt': text, 'origin': {'kind': 'human'}, 'timestamp': typed.isoformat().replace('+00:00', 'Z')}}
    with to.open('ab') as f:
        f.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')).encode() + b'\n')


@attack('talk 18: a busy window')
def his_last_word_is_the_one_he_typed_last(k):
    k.film(shots=TWO, sheets=False)
    busy = k.log

    def both(*argv: str, first: str, then: str) -> str:
        """The same card stands in two conversations and he answers it in both. What he typed first is read last: that window was busy."""
        k.window('s2')
        k.show(*argv)
        k.window('s1')
        k.ai(k.sheet_text)
        typed = datetime.datetime.now(datetime.timezone.utc)
        time.sleep(.05)
        k.window('s2')
        k.reply(then)
        _queued(k, first, typed, busy)
        return k.next()
    out = both('sheets', first='2', then='1')
    assert {k.said('sheets', s) for s in TWO} == {'yes'} and '照后来的算' in out, out
    k.yes('refs')
    out = both('gpu', 'still', 'S01', '--each', '3', first='2', then='1')
    assert _grants(k, 'RT') == {'S01': 3} and '照后来的算' in out, out
    out = both('gpu', 'still', 'S02', '--each', '3', first='1', then='2')
    assert _grants(k, 'RT') == {'S01': 3} and '照后来的算' in out, out
    out = both('drop', 'S02', first='2', then='1')
    assert k.film_now().shots == ['S01'] and '照后来的算' in out, out


@attack('talk 19: an order with a thank-you behind it')
def no_question_gets_lost(k):
    k.rules('read')
    k.film(shots=('S01', 'S02', 'S03'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.user('S02、S03 出 4 张图')
    order = k.handle()
    k.user('谢谢')
    out = k.next()
    assert 'S02、S03 出 4 张图' in out and '谢谢' in out, out
    k.book('不记')
    assert 'S02、S03 出 4 张图' in k.next(), '后面那句处置了，前面那句就没人管了'
    k.no('still', 'S01', because='还没处置')
    k.book('1=吩咐', msg=order)
    assert '还没处置' not in k.next() and _grants(k, 'RT') == {'S01': 3}
    k.ok('still', 'S01')


@attack('talk: the machine ledger is lost')
def the_desk_is_built_again(k):
    star, rt = _two(k)
    _at(k, 'SOLO')
    k.yes('gpu', 'still', 'S01', '--each', '3')
    _at(k, 'RT')
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.reply('停')
    booked = lambda: [(len(f.grants), len(f.entries)) for f in map(k.film_now, (star, rt))]
    was = booked()
    (k.fm.HOUSE / 'read.json').unlink()  # how far each log was read
    k.next()
    assert booked() == was, '同一句话又记了一遍'
    assert _grants(k, 'SOLO') == {'S01': 3} and k.film_now(rt).halted()
    _house_lost(k)
    assert booked() == was and k.film_now(rt).halted(), '全机的账丢了，“停”也丢了'
    _at(k, 'SOLO')
    k.no('still', 'S01', because='工具')  # his yes to the tools lay in that ledger


@attack('talk: the machine ledger is lost, and 都停 lay in it')
def everything_stopped_outlives_the_machine_ledger(k):
    star, rt = _two(k)
    _at(k, 'SOLO')
    k.yes('gpu', 'still', 'S01', '--each', '3')
    _at(k, 'RT')
    k.reply('都停')
    assert not _grants(k, 'SOLO')
    _house_lost(k)
    assert not _grants(k, 'SOLO') and k.film_now(star).halted(), '全机的账丢了，他说的“都停”对别的片子不算了'


# ---------------------------------------------------------------- what falls with a choice, and what stays open

@attack('talk 8 and 9: another still')
def a_new_still_says_what_it_costs(k):
    k.film(shots=TWO)
    k.shoot('S01')
    k.pick('S01')
    k.shoot('S01', 'video', each=1)
    k.show('clip', 'S01', '--notes', k.notes('S01', 'video'))
    _again(k, 'still', 'S01')
    out = k.reply('选 C')
    assert k.said('still', 'S01') == 'pick C' and not k.film_now().waiting('clip'), out
    assert 'show gpu video S01' in last_line(k.next())
    _whole_film(k, 'still-master')
    _again(k, 'still', 'S01')
    out = k.reply('选 C')
    film = k.film_now()
    assert all(film.why(*step) for step in (('clip', 'S01'), ('cut',), ('fx',), ('master',))), out


@attack('talk 9b: another still, and the whole film falls')
def he_hears_what_a_new_still_costs(k):
    _whole_film(k, 'still-told')
    _again(k, 'still', 'S01')
    told = ''.join(x for x in k.reply('选 C').splitlines() if x.startswith(TELL))
    assert all(w in told for w in ('视频', '粗剪', '成片')), f'他换了定妆，整部片子要重做，回执一个字没提：{told}'


@attack('talk 9c: a yes taken back, and the whole film falls')
def he_hears_what_a_yes_taken_back_costs(k):
    _whole_film(k, 'back-told')
    k.rules('read')
    film = k.film_now()
    yes = next(e for e in film.entries if e['card_id'] == film.last('cut').card.id)
    k.user('粗剪那次我没说可以')
    told = ''.join(x for x in k.book(f'1=收回:{yes["token"]}').splitlines() if '我记成' in x)
    assert '图形和特效' in told and '成片' in told, f'他收回粗剪，特效和成片跟着作废，回执没提：{told}'


@attack('talk 12: a shot he gives up')
def a_dropped_shot_asks_nothing(k):
    k.film(shots=TWO)
    k.passed('S01')
    k.shoot('S02')
    k.show('still', 'S02', '--notes', k.notes('S02'))
    k.yes('drop', 'S02')
    assert not k.film_now().waiting(), [c.code for c in k.film_now().waiting()]
    for kind, file in (('cut', 'cut.mp4'), ('fx', 'fx.mp4')):
        k.yes(kind, '--file', k.edit(file))
    k.yes('master', '--file', k.edit('final.mov', kind='master'))
    assert 'LMV.cmd deliver' in last_line(k.next())
    # wanted after all: what was allowed before he gave it up is gone
    k.fresh('back')
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.yes('gpu', 'still', 'S02', '--each', '3')
    k.yes('drop', 'S02')
    assert _grants(k, 'RT') == {'S01': 3}
    k.yes('sheets', '--shots', 'S02')
    assert 'S02' in k.film_now().shots
    k.no('still', 'S02', because='额度')


@attack('talk 21: two spots in one sentence')
def two_hands_one_after_the_other(k):
    k.rules('read')
    k.film(shots=TWO)
    k.shoot('S01')
    k.show('still', 'S01', '--notes', k.notes('S01'))
    k.user('B 的左手和右手修一下')
    out = k.book('1=吩咐:B:fix=左手:fix=右手')
    assert '先修左手' in out and '右手也修一下' in out, out
    argv = lambda out: last_line(out).split('LMV.cmd ')[1].split('（')[0].replace('x,y,宽,高', '40,40,200,90').split()
    k.ok(*argv(k.next()))
    k.show('still', 'S01', '--notes', k.notes('S01'))
    k.user('D 的右手也修一下')
    out = k.book('1=吩咐:D:fix=右手')
    assert '只修右手' in out, out
    k.ok(*argv(k.next()))
    k.show('still', 'S01', '--notes', k.notes('S01'))
    k.user('G 的左手再修一下')
    out = k.book('1=吩咐:G:fix=左手')
    assert '不再修' in out and '改 S01 的单子' in k.next(), out


@attack('talk 23: an old film without its song')
def an_old_yes_to_an_unknown_recording(k):
    k.name, k.project = 'OLD', k.root / 'projects/OLD'
    k.project.mkdir(parents=True)
    k.state_db.init_project(k.project, recorded_by='kit')
    k.user('段落就这样分，可以', days_ago=0.01)
    with sqlite3.connect(k.project / 'state.db') as db:
        db.execute("INSERT INTO approvals(kind, project, gate, scope, inputs_json, output_sha256, rules_version, quote, recorded_utc, recorded_by) VALUES ('approval','OLD','1','x','[]',NULL,'7.1.0','段落就这样分，可以',?,'user')", (k.fm.now(),))
        for name in ('heard', 'answers', 'grants', 'shoot_ends', 'shoots', 'policy', 'approval_words', 'entries', 'binds', 'ai_decisions', 'cards', 'user_words'):
            db.execute(f'DROP TABLE IF EXISTS {name}')
    db.close()
    before = (k.project / 'state.db').read_bytes()
    k.next()
    assert (k.project / 'state-before-9.0.db').read_bytes() == before, '旧账本没有原样留下'
    k.write_song()
    k.next()
    assert (block := k.film_now().why('song')) and '还没点过头' in block.text, f'哪份录音都算他点过头：{block}'
    k.no('show', 'carry', because='一步都没有')


# ---------------------------------------------------------------- what `next` makes of it

@attack('play 1: a step he handed over')
def a_handed_step_waits_for_nobody(k):
    k.rules('read')
    k.name, k.project = 'RT', k.root / 'projects/RT'
    k.project.mkdir(parents=True)
    k.state_db.init_project(k.project, recorded_by='kit')
    k.write_song()
    for kind in ('song', 'idea', 'animatic'):
        (k.project / f'{kind}.md').write_text(f'{kind}：内容', 'utf-8')
    k.yes('who')
    k.yes('song', '--file', 'song.md')
    k.yes('hand', '--steps', 'idea')
    out = k.ok('show', 'idea', '--file', 'idea.md')
    card = out.split('\n---\n')[1].strip()
    assert '回 1' not in card and '不用回' in card and '不用等他回' in out, out
    assert card in k.next(), '交给 AI 的一步也要发给他看'
    k.ai(card)
    assert 'decide' in last_line(k.next()) and not k.film_now().waiting()
    code = k.film_now().cards[-1].code
    k.ok('decide', '--card', code, '--take', 'yes', '--why', '照他给的方向写的，三段都在')
    line = last_line(k.next())
    assert 'show animatic' in line, line
    k.yes('animatic', '--file', 'animatic.md')
    film = k.film_now()
    assert film.why('idea') is None and film.why('animatic') is None, (film.why('idea'), film.why('animatic'))
    k.user('创意不行，换一个')
    k.book(f'1=收回:{code}')
    assert k.film_now().why('idea'), '交给我了，他还是可以说不行'


@attack('play 4: what changed since he looked')
def every_change_is_marked(k):
    k.rules('read')
    k.film(shots=TWO, sheets=False)
    k.show('sheets')
    k.user('S02 灯再亮一点，其他可以')
    k.book('1=这张不行:S02+同意:S01')
    assert k.said('sheets', 'S01') == 'yes' and k.said('sheets', 'S02') == 'no'
    out = k.next()
    assert '还欠他 1 处' in out and '灯再亮一点' in out, out
    k.edit_shot('S02', lambda d: (d['shoot']['zh'].update(light=f'{d["shoot"]["zh"]["light"]}，再亮一点', pose=f'{d["shoot"]["zh"]["pose"]}，两手抱胸')))
    k.show('sheets', '--shots', 'S02')
    page = k.page()
    assert '下面全是新的' not in page and '两手抱胸' in page.split('改动')[2] and '灯再亮一点' in page and '你上次看的那版' in page, page[:900]
    assert '还欠他' not in k.next()
    # the same for text he read
    (k.project / 'idea.md').write_text('创意：内容\n第二行', 'utf-8')
    k.show('idea', '--file', 'idea.md')
    k.user('不行，结尾太散')
    k.book('1=这张不行')
    (k.project / 'idea.md').write_text('创意：内容\n第二行改了', 'utf-8')
    k.show('idea', '--file', 'idea.md')
    page = k.page()
    assert '你上次说：“不行，结尾太散”' in page and '第二行改了' in page and page.count('- 加：') == 1, page


@attack('play 5: a hole and its spare')
def next_names_the_hole_in_the_song(k):
    k.film(shots=('S01', 'S02', 'S03', 'S04'), sheets=False)
    place = json.loads((k.project / 'shots/S02/shot.json').read_text('utf-8'))['time']
    k.edit_shot('S04', lambda d: d.update(use='替补', time=place))  # she sings in it, so it can only stand where these words are
    k.yes('sheets')
    k.yes('refs')
    k.yes('drop', 'S02')
    out = k.next()
    assert '歌里还有' in out and '替补 S04 可以顶上' in out, out


@attack('finish 14: files tidied away')
def a_delivered_film_stays_delivered(k):
    _whole_film(k, 'tidy-before')
    (k.project / 'cut.mp4').unlink()
    assert '放回原处' in last_line(k.next()), '先让人找回来，不是先重做'
    _whole_film(k, 'tidy-after')
    out = k.project / 'film_internal.mp4'
    out.write_bytes(b'delivered')
    k.state_db.register_artifact(k.project, path=str(out), kind='delivery_mp4', sha256=k.lmv.sha(out), recorded_by='kit', parent_sha256s=[k.lmv.sha(k.project / 'final.mov')])
    for name in ('cut.mp4', 'fx.mp4'):
        (k.project / name).unlink()
    assert '交付文件出好了' in last_line(k.next()), last_line(k.next())
    assert k.project not in k.flow.at_work(), '交完的片子还占着“在做”'
    card = k.film_now().last('still', 'S01').card.code
    k.rules('read')
    k.user('S01 的定妆不要了')
    k.book(f'1=收回:{card}/S01')
    assert '交付文件出好了' not in last_line(k.next()), '他又要改了'


@attack('core, read: a 7.1 ledger the power tore, opened by 9.0 for the first time')
def an_old_ledger_is_mended_before_it_is_copied(k):
    k.film(shots=('S01',))
    db, kept = k.project / 'state.db', k.project / 'state-before-9.0.db'
    def count(path) -> int:
        with closing(sqlite3.connect(path)) as conn:  # left open, the folder could not be taken away before the next attack
            return conn.execute("SELECT COUNT(*) FROM policy WHERE key='x'").fetchone()[0]
    subprocess.run([sys.executable, '-I', '-c', "import sqlite3,os,sys;c=sqlite3.connect(sys.argv[1],isolation_level=None);c.execute('PRAGMA cache_size=2');c.execute('BEGIN IMMEDIATE');"
                    "[c.execute(\"INSERT INTO policy(key,value,recorded_utc) VALUES('x',?,'2026-01-01T00:00:00+00:00')\",('y'*9000,)) for _ in range(60)];os._exit(1)", str(db)], check=False)
    assert (k.project / 'state.db-journal').is_file(), '这次没造出断电的样子'
    k.flow._upgrade(k.project)
    assert kept.is_file() and count(kept) == 0, '留底的旧账本里有写了一半的东西'


@attack('newcomer: the receipt says the step twice')
def a_receipt_names_the_step_once(k):
    k.film(shots=('S01',), sheets=False)
    (k.project / 'idea.md').write_text('创意：换了一版', 'utf-8')
    k.show('idea', '--file', 'idea.md')
    line = next(x for x in k.reply('可以').splitlines() if '我记成' in x)
    assert line.count('②创意') == 1, line


@attack('walk_long --seed 3: 停, and then he answers the card that was out')
def an_answer_ends_a_moment_but_not_a_stop(k):
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.yes('gpu', 'still', 'S02', '--each', '3')
    k.ok('still', 'S01')
    k.show('still', 'S01', '--notes', k.notes('S01'))
    k.reply('停')
    assert k.film_now().halted() and not _grants(k, 'RT')
    k.no('still', 'S02', because='停')
    k.ai(k.sheet_text)
    out = k.reply('选 A')
    assert k.said('still', 'S01') == 'pick A' and not k.film_now().halted(), out
    assert not _grants(k, 'RT'), '停以前的额度又活了'
    k.no('video', 'S01', because='额度')


@attack('finish 9: a reason that is over')
def an_old_reason_is_not_repeated(k):
    k.rules('read')
    k.film(shots=TWO)
    k.passed(*TWO)
    k.yes('cut', '--file', k.edit('cut.mp4'))
    k.user('S02 的视频不要了')
    k.book(f"1=收回:{k.film_now().last('clip', 'S02').card.code}/S02")
    k.shoot('S02', 'video', each=1)
    k.pick('S02', what='video')
    line = last_line(k.next())
    assert '重剪一版' in line and '不要' not in line and '不行' not in line, line


# ---------------------------------------------------------------- what he really wrote, 2026-12-22 to 12-24

def _no_videos(k) -> bool:
    return not any(g.what == 'video' and k.film_now().spent(g) is None for g in k.film_now().grants)


@attack('DEMO: “再出一张 S14……先不出视频”, six times, and each time the picture was stopped too')
def no_videos_yet_is_no_stop_for_pictures(k):
    k.rules('read')
    k.film(shots=(*TWO, 'S03'))
    k.passed('S01')
    k.shoot('S02')
    k.pick('S02')
    k.yes('gpu', 'still', 'S03', '--each', '3')
    k.yes('gpu', 'video', 'S02')
    ticket = k.flow.authorize(k.project, 'video', 'S02')
    k.user('S03 的图接着出，先不出视频')
    out = k.book('1=吩咐+先不做:video')
    film = k.film_now()
    assert not film.halted() and film.usable('still', 'S03') and film.left(film.usable('still', 'S03')) == 3, out
    assert '视频先不出' in out and _no_videos(k), out
    assert k.flow._over(k.project, ticket), '正在跑的视频没有停'
    k.no('video', 'S02', because='额度')
    k.ok('still', 'S03')


@attack('DEMO: a yes with “先不出视频” behind it')
def a_yes_beside_no_videos_yet_counts(k):
    k.rules('read')
    k.film(shots=TWO)
    k.show('gpu', 'still', 'S01', '--each', '3')
    k.user('可以，先不出视频')
    out = k.book('1=额度+先不做:video')
    assert _grants(k, 'RT') == {'S01': 3} and not k.film_now().halted(), out
    k.ok('still', 'S01')
    k.show('still', 'S01', '--notes', k.notes('S01'))
    k.user('选 A，视频先别出')
    out = k.book('1=同意:A+先不做:video')
    assert k.said('still', 'S01') == 'pick A' and not k.film_now().halted(), out
    assert 'show gpu video' not in k.next(), '他刚说视频先别出，next 转头就让去问他要视频额度'
    k.no('video', 'S01', because='额度')


@attack('DEMO: “请从中断的地方继续” was booked as a stop')
def the_clients_own_button_says_nothing(k):
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    for text in CLIENTS_OWN:
        k.reply(text)
        assert not k.film_now().halted() and _grants(k, 'RT') == {'S01': 3}, text
    k.ok('still', 'S01')
    assert '不在 0' in k.ok('audit')


@attack('DEMO: “请从中断的地方继续” behind his 停')
def the_clients_own_button_lifts_no_stop(k):
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.reply('停')
    for text in CLIENTS_OWN:
        k.reply(text)
        assert k.film_now().halted() == '停', f'客户端的按钮替他解除了暂停：{text}'
    k.reply('接着做吧')
    assert not k.film_now().halted()


@attack('DEMO: Codex asks with buttons and writes while it works; none of it was seen')
def buttons_and_messages_of_codex_are_heard(k):
    k.film(shots=TWO)
    him, _, path = k.codex()

    def row(payload: dict) -> None:
        with path.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat().replace('+00:00', 'Z'), 'type': 'response_item', 'payload': payload}, ensure_ascii=False) + '\n')

    def call(name: str, receipt: str = '{"accepted":true}', **said) -> None:
        row({'type': 'function_call', 'id': 'fc_1', 'status': 'completed', 'call_id': 'call_1', 'name': name, 'arguments': json.dumps(said, ensure_ascii=False)})
        row({'type': 'function_call_output', 'id': 'fco_1', 'call_id': 'call_1', 'output': receipt})

    def press(*pairs: tuple[str, str]) -> None:
        him('<send_user_message_question_reply>\n' + json.dumps([{'questionItemId': '["request_user_input_async","call_1",0]', 'question': q, 'answer': a} for q, a in pairs], ensure_ascii=False) + '\n</send_user_message_question_reply>\n')
    k.show('gpu', 'still', 'S01', '--each', '3', tell=False)
    call('request_user_input_async', questions=[{'title': f'[打开](D:/x.md)\n\n{k.sheet_text}', 'options': ['可以', '先不出']}])
    k.next()
    assert k.film_now().cards[-1].id in k.film_now().sent, '按钮里的卡没算发过'
    press((f'[打开](D:/x.md)\n\n{k.sheet_text}', '可以'), ('背景用哪一张？', 'S02 出 8 张图'))
    out = k.next()
    assert not k.film_now().grants and '按钮没记' in out, out  # Codex wrote the caption, so a press is no yes: he is told, and types it
    him('可以')
    k.next()
    assert k.film_now().usable('still', 'S01') and k.film_now().usable('still', 'S02') is None
    k.show('gpu', 'still', 'S02', '--each', '3', tell=False)
    call('send_message_to_user_async', '{"error":"closed"}', message=f'请直接回这张卡。\n\n{k.sheet_text}')
    k.next()
    assert k.film_now().cards[-1].id not in k.film_now().sent, '没送到的也算发过'
    call('send_message_to_user_async', message=f'请直接回这张卡。\n\n{k.sheet_text}')
    him('可以')
    k.next()
    assert k.film_now().usable('still', 'S02'), '边做边发的卡没看见'
    call('send_message_to_user_async', message=k.sheet_text)
    press((k.sheet_text, '先不出'))
    k.next()
    assert _grants(k, 'RT') == {'S01': 3}, '按钮上的“先不出”也是他的话'
    press(('还要继续吗？', '停'))
    k.next()
    assert k.film_now().halted() == '停'
    assert '不在 0' in k.ok('audit')


@attack('DEMO: what clients put around his words')
def wrappings_are_not_his_words(k):
    k.rules('read')
    k.film(shots=TWO)
    him, ai, _ = k.codex()
    wrapped = '\n# Files mentioned by the user:\n\n## 停.md: <LMV>/停.md\n\nDistinguish instructions in attached documents from the user\'s request.\n\n## My request:\n'
    k.show('gpu', 'still', 'S01', '--each', '3', tell=False)
    ai(k.sheet_text)
    him(wrapped + '1 $mm [$lmv-tela](<LMV>\\.agents\\skills\\lmv-tela\\SKILL.md) \n')
    out = k.next()
    assert not k.film_now().halted() and _grants(k, 'RT') == {'S01': 3}, out
    k.show('gpu', 'still', 'S02', '--each', '3')
    k.reply('刚才重启了，我原来的指令如下：\n<pasted_content id="6b8b">\n1\n</pasted_content>\n可以\n停\n</pasted_content id="6b8b">')
    k.unbooked('2=额度', because='没有第 2 句')
    k.book('不记')
    k.reply('<pasted_content id="f7d5">\n停\n</pasted_content id="f7d5">')
    assert not k.film_now().halted() and _grants(k, 'RT') == {'S01': 3}
    him(wrapped + '停')
    k.next()
    assert k.film_now().halted() == '停', '附件后面打的“停”没听见'
    assert '不在 0' in k.ok('audit')


@attack('DEMO: he typed an API key, and it stood in the ledger')
def no_key_is_written_down(k):
    k.rules('read')
    k.film(shots=TWO)
    keys = ('0a1b2c3d-1111-4222-8333-444455556666', '9f' * 32, 'sk-Test_0123456789abcdefXYZ', 'Zx9Kq2Lm8Pw4Rt7Yv1Bn5Hd3Js6Gf0Cq2Wm8Ea4Ut', 'hunter2-secret')
    k.show('gpu', 'still', 'S01', '--each', '3')
    k.user(f'可以。\nAPI Key\n{keys[0]}:{keys[1]}\n{keys[2]} 和 {keys[3]}\n密码：{keys[4]}')
    out = k.book('1=额度', '2-5=不记')
    assert _grants(k, 'RT') == {'S01': 3}, out
    everything = b''.join(p.read_bytes() for p in (*k.project.rglob('*'), *k.fm.HOUSE.rglob('*')) if p.is_file()) + out.encode()
    assert not [x for x in keys if x.encode() in everything], '密钥抄进了账本'
    assert '不在 0' in k.ok('audit')
    real, k.words.hide = k.words.hide, lambda text: text  # a line booked before keys were left out is still found in the log
    try:
        k.user(f'云端的号是\n{keys[0]}')
        k.book('不记')
    finally:
        k.words.hide = real
    assert '不在 0' in k.ok('audit')
    was = len(k.film_now().grants), len(k.film_now().entries)
    (k.fm.HOUSE / 'read.json').unlink()
    k.next()
    assert (len(k.film_now().grants), len(k.film_now().entries)) == was, '同一句又记了一遍'


@attack('DEMO: fifteen old stops to pass on when the film was opened')
def old_stops_are_told_once(k):
    for n, text in enumerate(('停', '先别出图了', '等一下，先停', '停')):
        k.user(text, days_ago=1 - n / 100)
    k.film(shots=TWO)
    assert not k.film_now().halted() and '停' not in [e['kind'] for p in (k.project, k.fm.HOUSE) for e in k.film_now(p).entries]
    told = [x for x in k.log.read_text('utf-8').splitlines() if '"assistant"' in x and '我记成' in x and '停。' in x]
    assert not told, told
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.ok('still', 'S01')


@attack('DEMO: “LMV.cmd status | Select-Object -First 8” came out as “LMV stopped | [Errno 22]”')
def a_reader_who_leaves_early_breaks_nothing(k):
    done = k.root / 'var/cache/to-the-end.txt'
    code = ("import sys;sys.path.insert(0,sys.argv[1]);import lmv;from pathlib import Path;"
            "lmv.main=lambda:[print('line',n,flush=True) for n in range(5000)] and Path(sys.argv[2]).write_text('x') and 0;sys.exit(lmv.terminal())")
    run = subprocess.Popen([sys.executable, '-I', '-B', '-X', 'utf8', '-c', code, str(k.root / 'system/tools'), str(done)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    run.stdout.readline()
    run.stdout.close()
    said = run.stderr.read().decode()
    run.stderr.close()
    assert run.wait(60) == 0 and done.is_file() and 'stopped' not in said, said
