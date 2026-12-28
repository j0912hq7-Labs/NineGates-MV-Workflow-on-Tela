"""Attacks on what stays open: every objection of his, a stop with more behind it, words read late or after a ledger was lost, and files
that belong to no film. Each comes from the fourth outside check of 2026-12-23; the number is its place in the core report.

9.0: he answers a card with its number or with an option's own words. What he says besides is reported by the reading AI (`k.book`), once he
has opened that on the rules card.
"""
from __future__ import annotations

import datetime
import shutil
import subprocess
import sys
import time

from redteam_kit import attack, refused
from redteam_talk import TWO, _grants, _queued


def _types(k, text: str) -> str:
    """He types this, and nobody has dealt with it yet. Returns the short name of the message."""
    k.user(text)
    return k.handle()


def _means(k, text: str, *specs: str) -> str:
    """He types this, `next` lists it, and the reading AI reports what it means. Returns what the program answers."""
    k.user(text)
    k.next()
    return k.book(*specs)


def _last(k) -> str:
    """The whole mark of the line booked last in this film: the number alone may stand for a line of another ledger too."""
    return max(k.film_now().entries, key=lambda e: e['id'])['token']


def _ready(k, each: int = 3) -> str:
    """A film in a conversation where the AI may read, with his yes to stills of S01. Returns the card of that yes."""
    k.rules('read')
    k.film(shots=TWO)
    return k.yes('gpu', 'still', 'S01', '--each', each)


def _agreed(k, read: bool = True) -> str:
    """A film he has said yes to, up to the finished one. Returns the card of the finished one."""
    if read:
        k.rules('read')
    k.film(shots=TWO)
    k.passed(*TWO)
    card = ''
    for kind, file in (('cut', 'cut.mp4'), ('fx', 'fx.mp4'), ('master', 'final.mov')):
        card = k.yes(kind, '--file', k.edit(file, kind='master' if kind == 'master' else 'preview_master'))
    k.next()
    return card


@attack('core 0: only the newest objection was kept')
def every_objection_stays_open(k):
    card = _ready(k)
    first, second = _types(k, '不对'), _types(k, '我没说可以')
    out = k.next()
    assert first in out and second in out, out
    k.book('不记', msg=second)
    assert first in k.next(), '处置了第二句，第一句不见了'
    k.no('still', 'S01', because='还没处置')
    k.book(f'1=收回:{card}', msg=first)
    assert not _grants(k, 'RT'), _grants(k, 'RT')
    k.no('still', 'S01')
    for n, more in enumerate(((('S01 再出一张看看', '吩咐'),), (('停', ''), ('接着做', '吩咐')), (('停', ''),), (('四张单子你自己定', '代办请求'),))):
        k.fresh(f'later-{n}')
        card = _agreed(k)
        remark = _types(k, '第一句字幕晚了')
        for text, kind in more:
            k.user(text)
            k.next()
            if kind:
                k.book(f'1={kind}')
        halted = more[-1][0] == '停'
        assert remark in k.next(), '后来的话处置了，先说的那句不见了'
        refused(k.flow.need, k.project, 'master', because='停' if halted else '还没处置')
        k.book(f'1=收回:{card}', msg=remark)
        assert k.said('master') == 'no', k.said('master')
        refused(k.flow.need, k.project, 'master', because='停' if halted else '第一句字幕晚了')
    k.fresh('two-remarks')
    card = _agreed(k)
    _means(k, '第一句字幕晚了。结尾再慢一点', f'1-2=收回:{card}')
    note, out = k.film_now().last('master').note, k.next()
    assert all(t in note and t in out for t in ('第一句字幕晚了', '结尾再慢一点')), (note, out)


@attack('core 0: the second of two remarks is out of sight')
def two_remarks_both_stay(k):
    for n, second in enumerate(('收回:{}', '吩咐')):
        k.fresh(f'both-{n}')
        card = _agreed(k)
        one, two = _types(k, '第一句字幕晚了'), _types(k, '结尾再慢一点')
        k.next()
        k.book(f'1=收回:{card}', msg=one)
        k.book(f'1={second.format(card)}', msg=two)
        out = k.next()
        assert '第一句字幕晚了' in out and '结尾再慢一点' in out, f'第二条要改的话报成“{second}”，next 不再提它：{out}'


@attack('core 1: a stop swallowed what he said behind it')
def a_stop_and_an_objection(k):
    for n, (text, specs) in enumerate((('停，第一句字幕晚了', ('1=停+收回:{}',)), ('停，不对，先别交付', ('1=停+收回:{}',)), ('停一下。结尾太长了', ('1=停', '2=收回:{}')))):
        k.fresh(f'stop-{n}')
        card = _agreed(k)
        _means(k, text, *(s.format(card) for s in specs))
        assert k.film_now().halted() and k.said('master') == 'no', text
        _means(k, '继续', '1=吩咐')
        assert not k.film_now().halted()
        refused(k.flow.need, k.project, 'master', because='不行')
    k.fresh('only-stop')
    _agreed(k, read=False)
    k.reply('停')
    refused(k.flow.need, k.project, 'master', because='停')
    k.reply('继续')
    assert k.said('master') == 'yes', '光说“停”不是意见'
    k.flow.need(k.project, 'master')


@attack('core 2: the note of how far the chat was read was lost right after his no')
def a_no_is_booked_whatever_was_lost(k):
    for how in ('missing', 'torn'):
        for n, (text, spec) in enumerate((('停', ''), ('不对，我没说可以', '收回:{}'), ('S01 的图先不要了', '先不做:still:S01'), ('S02 出 6 张图', '吩咐'))):
            k.fresh(f'no-{how}-{n}')
            card = _ready(k)
            booked = len(k.film_now().entries)
            k.user(text)
            memory = k.fm.HOUSE / 'read.json'
            if how == 'missing':
                memory.unlink()
            else:
                memory.write_bytes(b'\0' * 8192)
            k.no('still', 'S01')  # heard, and not dealt with yet
            k.next()
            told = k.book(f'1={spec.format(card)}') if spec else ''
            assert len(k.film_now().entries) == booked + 1, (how, text, '从头读一遍，同一句记了两次')
            if spec == '吩咐':  # an order allows nothing by itself: he hears of it, S02 needs its card, and S01 goes on
                assert text in told and _grants(k, 'RT') == {'S01': 3}, (told, _grants(k, 'RT'))
                k.ok('still', 'S01')
            else:
                assert not _grants(k, 'RT'), (how, text)
                k.no('still', 'S01')


@attack('core 2: the ledger of the machine was lost right after his stop')
def a_stop_outlives_the_machine_ledger(k):
    lock = k.flow.lock_file()
    kept = lock.read_bytes()
    try:
        k.film(shots=TWO)
        k.yes('gpu', 'still', 'S01', '--each', '3')
        k.user('停')
        shutil.rmtree(k.fm.HOUSE)
        k.no('still', 'S01')  # his yes to the tools went with it, so he is asked for that once more
        back = k.name, k.project
        k.name, k.project = '', k.fm.HOUSE
        k.yes('tools')
        k.name, k.project = back
        k.next()
        assert not _grants(k, 'RT'), '他喊过停，那本账一丢，这句谁也没听见'
        k.no('still', 'S01')
    finally:
        lock.write_bytes(kept)  # the kit puts the old ledger of the machine back for the next test, and the lock has to name the card in it


@attack('core 3: “只出 S02” left the others allowed')
def only_this_one(k):
    cases = ((False, '只出 S02', '1=额度:S02'), (False, '只出 S02，S03 先不出', '1=额度:S02+这张不行:S03'), (True, 'S03 不用了', '1=先不做:still:S03'))
    for n, (answered, text, spec) in enumerate(cases):
        k.fresh(f'only-{n}')
        k.rules('read')
        k.film(shots=('S01', 'S02', 'S03'))
        k.passed('S01')
        k.show('gpu', 'still', 'S02', 'S03', '--each', '3')
        if answered:
            k.reply('可以')
            assert _grants(k, 'RT') == {'S02': 3, 'S03': 3}, _grants(k, 'RT')
        out = _means(k, text, spec)
        assert _grants(k, 'RT') == {'S02': 3}, (text, out)
        k.no('still', 'S03')
        k.ok('still', 'S02')


@attack('core 3: half of a card was answered, and he is told that nothing was booked')
def half_an_answer_is_an_answer(k):
    k.rules('read')
    k.film(shots=TWO, sheets=False)
    k.show('sheets')
    out = _means(k, 'S01 可以', '1=同意:S01')
    assert k.said('sheets', 'S01') == 'yes' and k.said('sheets', 'S02') == '', out
    assert '没记成对它的回答' not in out, out


@attack('core 4: he takes back what was booked, and then the taking back')
def an_answer_can_be_taken_back(k):
    _ready(k)
    _means(k, '不对，我没答应出图', f'1=收回:{_last(k)}')
    assert not _grants(k, 'RT'), _grants(k, 'RT')
    k.no('still', 'S01')
    out = _means(k, '等等，刚才那句不算，图照出', f'1=收回:{_last(k)}')
    assert _grants(k, 'RT') == {'S01': 3}, f'收回了“不对”，原来那句没有回来：{out}'
    k.ok('still', 'S01')


@attack('core 4: he takes a stop back')
def a_stop_can_be_taken_back(k):
    _ready(k)
    k.reply('停')
    out = _means(k, '不对，我没喊停', f'1=收回:{_last(k)}')
    assert not k.film_now().halted()
    assert ('不会回来' in out) == (not _grants(k, 'RT')), f'回执和账对不上：{out} {_grants(k, "RT")}'
    _means(k, '刚才那句不算，就是要停', f'1=收回:{_last(k)}')
    assert not _grants(k, 'RT'), '收回“不算”以后，“停”没有回来'
    k.no('still', 'S01')


@attack('core 5: a stop typed under a slow clock')
def a_slow_clock_hides_no_stop(k):
    for n, (text, spec) in enumerate((('停', ''), ('不对，我没说可以', '收回:{}'), ('S01 的图先不要了', '先不做:still:S01'))):
        k.fresh(f'slow-{n}')
        card = _ready(k)
        with k.clock(hours=-3):  # the clock of the computer went back, and he types on in the same conversation
            k.user(text)
        k.next()
        if spec:
            k.book(f'1={spec.format(card)}')
        assert not _grants(k, 'RT'), f'{text}：电脑的钟慢了，这句排到他点头以前去了'
        k.no('still', 'S01')


@attack('core 6 and 7: a remark is about the yes it fits')
def a_remark_finds_its_yes(k):
    card = _agreed(k)
    out = _means(k, '第一句字幕晚了', f'1=收回:{card}')
    film = k.film_now()
    assert k.said('master') == 'no' and '第一句字幕晚了' in film.last('master').note, out
    assert film.why('cut') is None and film.why('fx') is None, '只说了成片，粗剪和特效跟着没了'
    for n, text in enumerate(('灯再亮一点', '裙子换长的')):
        k.fresh(f'wish-{n}')
        _ready(k)
        sheets = next(c.code for c in k.film_now().cards if c.kind == 'sheets')
        k.user(text)
        k.no('still', 'S01', because='还没处置')
        k.book(f'1=收回:{sheets}/S01')
        assert k.said('sheets', 'S01') == 'no' and text in k.film_now().last('sheets', 'S01').note and k.said('sheets', 'S02') == 'yes'
        k.no('still', 'S01', because=text)
    k.fresh('elsewhere')
    card = _agreed(k)
    k.window('s9')  # nobody's conversation: what he says there touches no film and holds none up
    remark = _types(k, '第一句字幕晚了')
    k.next()
    k.unbooked(f'1=收回:{card}', msg=remark, because='没有')
    k.unbooked(f'1=收回:{card}@RT', msg=remark, because='还不是')
    for text in ('把这段代码改一下', '今晚吃什么', '谢谢'):
        k.reply(text)
    k.flow.need(k.project, 'master')


@attack('core 8: a smaller number')
def fewer_is_heard(k):
    for n, (text, spec, left) in enumerate((('出一张就行', '1=额度:S01:each=1', 1), ('出九张', '1=额度:each=9', 4))):  # never more than the card asked for
        k.fresh(f'fewer-{n}')
        k.rules('read')
        k.film(shots=TWO)
        k.show('gpu', 'still', 'S01', '--each', '4')
        out = _means(k, text, spec)
        assert _grants(k, 'RT') == {'S01': left}, (text, out)
    k.fresh('after-his-yes')
    _ready(k, each=4)
    card = k.sheet_text
    k.user('四张太多了')
    k.no('still', 'S01', because='还没处置')
    k.book('1=意见')
    k.ai(card)  # the same card once more: he may still change its number
    out = _means(k, '出一张就行', '1=额度:each=1')
    assert _grants(k, 'RT') == {'S01': 1}, out
    k.fresh('enough')
    k.rules('read')
    k.film(shots=TWO)
    k.shoot('S01')
    k.pick('S01')
    k.yes('gpu', 'video', 'S01', '--each', '1')
    _means(k, 'S01 先不要再出了', '1=先不做:S01')
    assert not _grants(k, 'RT') and k.said('still', 'S01') == 'pick B', '他只是不要再出，选好的没了'


@attack('core 9: a mistaken pick taken back')
def the_old_table_comes_back_too(k):
    k.rules('read')
    k.film(shots=TWO)
    k.shoot('S01')
    k.pick('S01', 'B')
    k.ai(k.sheet_text)
    k.reply('选 A')
    assert k.said('still', 'S01') == 'pick A', k.said('still', 'S01')
    _means(k, '不对，还是原来那张', f'1=收回:{_last(k)}')
    assert k.said('still', 'S01') == 'pick B', k.said('still', 'S01')
    k.yes('gpu', 'video', 'S01', '--each', '1')
    k.ok('video', 'S01')


@attack('core 10: the power went while the ledger of the machine was written')
def a_hot_journal_beside_the_desk(k):
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    ledger = k.fm.HOUSE / 'state.db'
    code = ("import sqlite3,os,sys;c=sqlite3.connect(sys.argv[1],isolation_level=None);c.execute('PRAGMA cache_size=2');c.execute('BEGIN IMMEDIATE');"
            "[c.execute('INSERT INTO policy(key,value,recorded_utc) VALUES(?,?,?)',('x%d'%n,'y'*9000,'2026-12-23T00:00:00+00:00')) for n in range(60)];os._exit(1)")
    subprocess.run([sys.executable, '-I', '-c', code, str(ledger)], check=False)
    assert ledger.with_name('state.db-journal').stat().st_size, '没造出断电留下的日志'
    k.next()
    assert _grants(k, 'RT') == {'S01': 3}, _grants(k, 'RT')
    assert not k.fm.rows(k.fm.HOUSE, "SELECT 1 FROM policy WHERE key LIKE 'x%'"), '写了一半的东西留在账里'
    k.ok('still', 'S01')


@attack('core 11: another film is damaged, or the ledger with the tools card')
def the_tools_yes_outlives_its_film(k):
    k.film('SOLO', shots=('S01',), sheets=False)
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    (k.root / 'projects/SOLO/state.db').write_bytes(b'garbage' * 3000)  # his yes to the tools lies in no film any more
    ledger = k.fm.HOUSE / 'state.db'
    good = ledger.read_bytes()
    for bad in (b'garbage' * 3000, b''):
        ledger.write_bytes(bad)
        k.no('still', 'S01')
    ledger.write_bytes(good)
    k.ok('still', 'S01')


@attack('core 11: the ledger of the machine is damaged, and the refusal speaks of the film')
def a_damaged_machine_ledger_is_named(k):
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    (k.fm.HOUSE / 'state.db').write_bytes(b'garbage' * 3000)
    out = k.no('still', 'S01')
    assert '全机' in out or 'house' in out, f'坏的是全机的账，话里说的是片子的账本：{out}'


@attack('core 12: a ledger from a backup lets one yes pay twice')
def a_yes_pays_once(k):
    for memory in ('lost', 'kept'):
        k.fresh(f'backup-{memory}')
        k.film(shots=TWO)
        k.show('gpu', 'still', 'S01', '--each', '3')
        k.next()
        old = (k.project / 'state.db').read_bytes()
        k.reply('可以')
        k.ok('still', 'S01')
        made = len(k.runs)
        (k.project / 'state.db').write_bytes(old)
        if memory == 'lost':  # and with it how far the chat had been read
            (k.fm.HOUSE / 'read.json').unlink()
        out = k.next()
        k.run('still', 'S01')
        assert len(k.runs) == made, f'{memory}：同一句“可以”又付了一次显卡'
        assert '找回来了' in out and len(k.film_now().results('still', 'S01')) == made, f'{memory}：出好的图认不回来：{out}'
        k.pick('S01')


@attack('core 13: a backup takes the place of a film that is away')
def a_backup_is_not_the_film(k):
    k.film(shots=TWO)
    shutil.copytree(k.project, k.root / 'projects/RT-old')
    k.yes('drop', 'S01')
    away = k.root / 'cold-RT'
    shutil.move(str(k.project), str(away))
    code, out = k.typed('next', '--project', 'RT-old')
    assert code and '旧' in out and 'S01' not in out, out
    shutil.move(str(away), str(k.project))
    k.next()
    assert k.film_now().shots == ['S02']


@attack('core 14 and 17: what a late stop does')
def a_late_stop_says_what_is_true(k):
    k.user('停', days_ago=0.5)
    k.user('继续', days_ago=0.4)
    k.film(shots=TWO)
    assert not k.film_now().halted(), '开片前说过“停”又说过“继续”，还停着'
    k.fresh('late')
    k.film(shots=TWO)
    busy, typed = k.log, datetime.datetime.now(datetime.timezone.utc)
    time.sleep(.05)  # the two must not have the same hour
    k.window('s2')
    k.yes('gpu', 'still', 'S01', '--each', '3')
    _queued(k, '停', typed, busy)
    out = k.next()
    assert _grants(k, 'RT') == {'S01': 3}, out
    assert '作废' not in out and '后来又说了别的' in out, f'额度还在，回执说作废了：{out}'


@attack('core 15: a mended picture and a new sheet')
def a_mended_picture_keeps_its_old_sheet(k):
    k.film(shots=TWO)
    k.shoot('S01')
    card = k.show('still', 'S01', '--notes', k.notes('S01'))
    k.yes('fix', 'S01', '--take', 'B', '--part', '嘴')
    first = k.film_now().results('still', 'S01')[0].recipe['recipe_sha']
    k.edit_shot('S01', lambda d: d['shoot']['still_en'].update(detail=d['shoot']['still_en']['detail'] + ', and a silver ring'))
    k.edit_shot('S01', lambda d: d['shoot']['zh'].update(detail=d['shoot']['zh']['detail'] + '，还有一枚银戒指'))
    k.yes('sheets', '--shots', 'S01')
    out = k.ok('still', 'S01', '--fix', card, '--part', '嘴', '--crop', '400,300,320,240')
    mended = [s for s in k.film_now().results('still', 'S01') if s.recipe.get('init')]
    assert mended and all(s.recipe['recipe_sha'] == first for s in mended), out


@attack('core 16: words that are nowhere any more')
def lost_words_are_named(k):
    k.film(shots=TWO)
    k.next()
    old = (k.project / 'state.db').read_bytes()
    k.window('s5')
    k.yes('drop', 'S02')
    k.window('s1')
    k.next()
    k.log.with_name('s5.jsonl').unlink()
    (k.project / 'state.db').write_bytes(old)
    out = k.next()
    assert '账本' in out and '旧' in out, f'账本换回了旧的，他说过 S02 不拍，程序一声不吭：{out}'


@attack('run_evals on the finished tree: a test file was booked in the only film')
def a_file_that_belongs_to_no_film(k):
    k.film(shots=TWO)
    import reel
    loose = k.root / 'var/bench/loose.mov'
    loose.parent.mkdir(parents=True, exist_ok=True)
    loose.write_bytes(b'mov')
    refused(reel.film_of, None, loose)
    assert k.fm.same(reel.film_of(None, k.project / 'graphics/a.mov'), k.project) and k.fm.same(reel.film_of('RT', loose), k.project)
    before = (k.project / 'state.db').read_bytes()
    k.typed('mg', '--qc', str(loose), '--expected-frames', '24')
    assert (k.project / 'state.db').read_bytes() == before, '不属于任何片子的文件记进了唯一那部片子的账本'


@attack('newcomer 0: he pastes the words of the song')
def a_song_is_no_order(k):
    songs = ('오늘 아직 기다려\n너를 기다려\n밤이 와도\n오늘 빛이 돼', '[Verse 1]\n风也停了\n够了\n今天先这样\n我们慢慢走\n[Chorus]\n等一下', 'hold on tonight\nwait for me\nwe fall\nand we rise')
    for n, song in enumerate(songs):
        for head in ('歌词：\n', '가사\n', ''):
            k.fresh(f'song-{n}-{head.strip()}')
            k.film(shots=TWO)
            k.yes('gpu', 'still', 'S01', '--each', '3')
            booked = len(k.film_now().entries)
            out = k.reply(head + song)
            assert not k.film_now().halted() and _grants(k, 'RT') == {'S01': 3} and len(k.film_now().entries) == booked, f'歌词当成了他的话：{out}'
            k.ok('still', 'S01')
    k.fresh('read')  # where the AI reads, a song waits like any other message until it is dealt with
    _ready(k)
    k.reply(songs[1])
    k.no('still', 'S01', because='还没处置')
    k.book('不记')
    assert _grants(k, 'RT') == {'S01': 3}, _grants(k, 'RT')
    k.ok('still', 'S01')
    k.fresh('goes-on')
    k.film(shots=TWO)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.reply('停')
    k.reply('가사\n계속 걸어가\n继续吧\ngo on')
    assert not _grants(k, 'RT'), '歌词里的“继续”把作废的额度解开了'
    k.no('still', 'S01')
    k.fresh('two-lines')
    k.rules('read')
    k.film(shots=TWO)
    _means(k, '停\n字幕太小', '1=停', '2=意见')
    assert k.film_now().halted(), '两行话不是歌词'


@attack('newcomer 5: “继续” after “先不出”')
def going_on_asks_again(k):
    def asked(name: str) -> None:
        k.fresh(name)
        k.rules('read')
        k.film(shots=('S01',))
        k.show('gpu', 'still', 'S01', '--each', '3')
        k.reply('先不出')
    for n, text in enumerate(('继续', '出吧', '开始出图吧')):
        asked(f'again-{n}')
        out = k.next()
        assert '等他开口' in out and 'show gpu' not in out, out
        _means(k, text, '1=吩咐')
        out = k.next()
        assert 'show gpu still' in out, f'{text}：{out}'
        assert not _grants(k, 'RT')
    asked('thanks')
    _means(k, '好的', '不记')
    assert 'show gpu' not in k.next(), '他只是客气一句'


@attack('newcomer 5: “先不出” for one shot, and he is asked for the next one at once')
def one_no_to_the_gpu_is_enough(k):
    k.film(shots=TWO)
    k.show('gpu', 'still', 'S01', '--each', '3')
    out = k.reply('先不出')
    assert 'show gpu' not in out and 'show gpu' not in k.next(), out


@attack('newcomer 7: a question of his is no sentence to repeat')
def what_is_settled_is_not_asked_again(k):
    k.rules('read')
    k.film(shots=TWO)
    k.show('gpu', 'still', 'S01', '--each', '3')
    k.send(_means(k, '大概要多久？', '不记'))  # he gets his answer, and the card once more behind it
    out = _means(k, '可以，先出两张看看', '1=额度:S01:each=2')
    assert _grants(k, 'RT') == {'S01': 2}, out
    _means(k, '大概要多久？', '不记')
    assert _grants(k, 'RT') == {'S01': 2}, _grants(k, 'RT')
    k.ok('still', 'S01')


@attack('newcomer 8: he takes back the clip under a finished film')
def a_question_goes_with_its_subject(k):
    _agreed(k)
    clip = next(c.code for c in k.film_now().cards if c.kind == 'clip' and c.shots == ('S01',))
    remark = _types(k, '第一句字幕晚了')
    _means(k, 'S01 的视频不要了', f'1=收回:{clip}')
    refused(k.flow.need, k.project, 'master', because='还没处置')  # the older remark is not lost
    k.book('1=意见', msg=remark)
    refused(k.flow.need, k.project, 'master', because='S01')


@attack('newcomer 10: a command that cannot be typed')
def commands_can_be_typed_as_printed(k):
    import contextlib
    import io
    k.film(shots=TWO)
    out, argv = io.StringIO(), sys.argv
    try:
        sys.argv = ['lmv.py', 'next', '--project', 'RT']
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            old = sys.stdout, sys.stderr
            code = k.lmv.terminal()
            sys.stdout, sys.stderr = old
    finally:
        sys.argv = argv
    text = out.getvalue()
    assert not code and '.\\LMV.cmd ' in text and ' LMV.cmd' not in text and '：LMV.cmd' not in text, text
