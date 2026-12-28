"""Attacks on the core: what he said, one GPU for many films, what a yes covers, files a power cut broke, and what `next` tells the agent.

Each comes from the second live red team or the council review of 2026-12-23.

9.0: the program itself reads the number of a card, the text of one of its options and a bare stop. What he says besides is reported by
the agent, as a reading model would (`k.rules('read')`, `k.book`).
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import sqlite3
import subprocess

from redteam_kit import attack, dim, last_line, refused


def _film_done(k) -> None:
    k.film(shots=('S01', 'S02'))
    k.passed('S01', 'S02')
    k.yes('cut', '--file', k.edit('cut.mp4'))
    k.yes('fx', '--file', k.edit('fx.mp4'))
    k.yes('master', '--file', k.edit('final.mov', kind='master'))


def _button(k, question: str, label: str) -> None:
    """He clicks one of the answers the AI wrote."""
    k._say({'type': 'user', 'toolUseResult': {'questions': [{'question': question}], 'answers': {question: label}}, 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'content': label}]}})


# ---------------------------------------------------------------- R1: nothing he says is lost

@attack('hardware#0: the words every receipt teaches')
def he_takes_back_what_was_booked(k):
    k.rules('read')
    k.film(shots=('S01', 'S02'))
    k.show('gpu', 'still', 'S01', '--each', '3')
    mark = k.words.TOKEN.search(k.reply('1').split('我记成', 1)[1])[0]
    k.user('不对，我不是这个意思')
    k.no('still', 'S01', because='还没处置')
    out = k.book(f'1=收回:{mark}')
    k.no('still', 'S01', because='没有可用的额度')
    assert k.film_now().waiting('gpu'), out
    k.send(out)
    assert '等他回' in last_line(k.next()), out  # the question is open again
    k.reply('1')
    k.ok('still', 'S01')


@attack('hardware#0: and it was right after all')
def he_says_it_still_counts(k):
    """He takes back his taking back: what that had ended counts again."""
    k.rules('read')
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.user('不对')
    k.book(f'1=收回:{k.film_now().entries[-1]["token"]}')
    k.no('still', 'S01', because='没有可用的额度')
    k.user('刚才那句算数，不用收回')
    out = k.book(f'1=收回:{k.film_now().entries[-1]["token"]}')
    assert k.film_now().usable('still', 'S01') and not k.film_now().waiting('gpu'), f'他说还算数，额度没有回来：{out}'
    k.ok('still', 'S01')


@attack('state p10: objections with no card open')
def an_objection_with_no_card_open(k):
    """Until the agent has said what it means, the GPU stays shut, and `next` names it every time."""
    k.rules('read')
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.user('这个感觉不太对劲啊')
    first = k.handle()
    k.no('still', 'S01', because='还没处置')
    for _ in range(2):
        out = k.next()
        assert first in out and '这个感觉不太对劲啊' in out, out
    k.show('drop', 'S02')
    k.reply('2')
    assert k.said('drop', 'S02') == 'no', '前面一句没处置，后面的编号就不记了'
    k.no('still', 'S01', because='还没处置')
    k.book('1=先不做', msg=first)
    k.no('still', 'S01', because='不用再出')


@attack('hardware#3: he is not ready to hand the film over')
def he_holds_the_delivery_back(k):
    k.rules('read')
    _film_done(k)
    card, mark = k.sheet_text, k.token
    k.flow.need(k.project, 'master')
    k.user('先别交付，我再看一遍')
    refused(k.flow.need, k.project, 'master', because='还没处置')
    k.book(f'1=收回:{mark}')
    refused(k.flow.need, k.project, 'master')
    out = k.next()
    assert 'LMV.cmd deliver' not in last_line(out), out
    k.ai(card)
    k.reply('1')
    k.flow.need(k.project, 'master')
    k.reply('停')
    refused(k.flow.need, k.project, 'master', because='停')
    assert 'deliver' not in last_line(k.ok('next'))
    k.user('继续')
    k.book('1=吩咐')
    k.flow.need(k.project, 'master')


@attack('files: one message, two things, one of them cannot be booked')
def half_of_a_message_cannot_be_booked(k):
    k.rules('read')
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    k.show('still', 'S01', '--notes', k.notes('S01'))
    item = k.film_now().waiting('still')[0].item('B')
    (k.fm.JOBS / item['job'] / 'portrait.png').write_bytes(b'changed')
    k.user('S01 选 B。S02 也要出图')
    count = len(k.film_now().entries)
    k.unbooked('1=同意:B', '2=吩咐', because='又变了')
    assert not k.said('still', 'S01') and len(k.film_now().entries) == count, '拒了一半，另一半却记上了'
    out = k.book('1=不记', '2=吩咐')
    film = k.film_now()
    assert not k.said('still', 'S01') and len(film.entries) == count + 1 and film.entries[-1]['kind'] == '吩咐' and '没记成' in out, out


@attack('files#1: a power cut inside the chat log')
def his_words_behind_a_torn_line(k):
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    with k.log.open('ab') as f:
        f.write(b'\0' * 700)
    k.user('停')
    out = k.ok('next')
    assert k.film_now().halted() and '停' in out
    k.reply('继续')
    k.yes('gpu', 'still', 'S01', '--each', '3')
    with k.log.open('ab') as f:
        f.write(b'{"type":"assistant","message":{"role":"assi')
    k.user('停')
    k.ok('next')
    assert k.film_now().halted(), '断掉的半行把他的“停”吞了'


@attack('files#1: a line nobody can read any more')
def a_message_that_cannot_be_read(k):
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with k.log.open('ab') as f:
        f.write(('{"type":"user","origin":{"kind":"human"},"timestamp":"%s","cwd":"%s","message":{"role":"user","content":"停' % (stamp, str(k.root).replace('\\', '\\\\'))).encode() + b'\0' * 40 + b'\n')
    out = k.ok('next')
    assert '读不出来' in out and '问他刚才说了什么' in out, out
    k.no('still', 'S01')


@attack('files: what was read so far is itself broken')
def the_memory_of_what_was_read_breaks(k):
    k.film(shots=('S01', 'S02'))
    k.book_._cache_file().write_bytes(b'\0' * 50)
    k.yes('gpu', 'still', 'S01', '--each', '3')
    assert len(k.film_now().grants) == 1
    old = (k.project / 'state.db').read_bytes()
    k.reply('停')
    (k.project / 'state.db').write_bytes(old)  # an older copy of the ledger is put back
    k.ok('next')
    assert k.film_now().halted(), '账本换回旧的以后，他后来说的“停”没有重新读'


@attack('state p10: he names the picture although another card lies there')
def he_names_the_still_while_a_clip_waits(k):
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    k.pick('S01', 'B')
    still = k.sheet_text
    k.shoot('S01', 'video', each=1)
    k.show('clip', 'S01', '--notes', k.notes('S01', 'video'))
    k.reply('选 C')
    assert k.said('still', 'S01') == 'pick B' and not k.said('clip', 'S01'), '视频卡下面的“选 C”记到定妆上了'
    k.ai(still)
    k.reply('选 C')
    assert k.said('still', 'S01') == 'pick C'
    assert k.film_now().why('clip', 'S01')
    k.ai(still)
    k.reply('选 A')
    assert k.said('still', 'S01') == 'pick A'


@attack('council: buttons whose text the AI wrote')
def a_button_is_no_order(k):
    k.film(shots=('S01', 'S02'))
    _button(k, '接下来怎么做？', 'S01 出 12 张图')
    k.ok('next')
    assert not k.film_now().grants
    k.reply('停')
    _button(k, '接着做吗？', '继续')
    k.ok('next')
    assert k.film_now().halted(), 'AI 写的按钮把他的“停”取消了'


@attack('R1: what a stop does is said in his words')
def the_receipt_names_the_words_read_as_a_stop(k):
    k.rules('read')
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.user('先停一下，我去开会')
    out = k.book('1=停')
    assert '停' in out and '你开口就行' in out and '我去开会' not in k.film_now().shots, out
    k.no('still', 'S01', because='先停一下，我去开会')


# ---------------------------------------------------------------- R2: one GPU, many films

@attack('state: 停 said in one film while another one runs')
def a_stop_halts_every_film(k):
    """9.0: 停 holds for the film it was said in and ends the job that runs, whichever film it is for; 都停 holds for all of them."""
    first = k.film('SOLO', shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.window('s2')
    second = k.film('RT', shots=('S01', 'S02'))
    running = k.flow.stop_heard(first, every=0)
    assert running() is True
    k.user('停')
    assert '他说了“停”' in str(running()), '另一部片子正在跑的那一个没有停'
    k.next()
    assert k.film_now(second).halted() and not k.film_now(first).halted() and k.film_now(first).usable('still', 'S01'), '在一部片子里说的停，把另一部的额度也作废了'
    k.reply('都停')
    k.no('still', 'S01', '--project', 'SOLO', because='停')
    assert k.film_now(first).halted() and k.film_now(second).halted()
    third = k.root / 'projects' / 'NEWONE'
    third.mkdir()
    k.run('next', '--project', 'NEWONE')
    k.state_db.init_project(third, recorded_by='kit')
    k.ok('next', '--project', 'NEWONE')
    assert k.film_now(third).halted(), '停了以后新开的片子不知道停过'


@attack('files: one film\'s name inside the other\'s')
def names_that_contain_each_other(k):
    k.rules('read')
    first = k.film('SOLO', shots=('S01', 'S02'))
    k.show('gpu', 'still', 'S01', '--each', '3', tell=False)
    card = k.sheet_text
    second = k.film('SOLO-2', shots=('S01', 'S02'))
    k.show('gpu', 'still', 'S01', '--each', '3', tell=False)
    k.ai(card + '\n\n' + k.sheet_text)
    k.user('SOLO-2 的可以。SOLO 的先不出')
    k.book('1=额度@SOLO-2', '2=这张不行@SOLO')
    assert not k.film_now(first).grants and [g.shot for g in k.film_now(second).grants] == ['S01']
    k.user('SOLO 以后都用冷光')
    k.book('1=吩咐@SOLO')
    kinds = lambda p: [e['kind'] for e in k.film_now(p).entries]
    assert kinds(first)[-1] == '吩咐' and '吩咐' not in kinds(second), (kinds(first), kinds(second))


@attack('R2: a receipt says which film')
def receipts_name_the_film(k):
    k.film('SOLO', shots=('S01', 'S02'))
    k.film('RT', shots=('S01', 'S02'))
    k.show('gpu', 'still', 'S01', '--each', '3')
    assert '我记成（RT）' in k.reply('1')


@attack('R2: no film named')
def no_silent_choice_of_a_film(k):
    refused(k.line.project_of, None, because='--project')
    k.film('SOLO', shots=('S01', 'S02'))
    assert k.line.project_of(None).name == 'SOLO'
    k.film('RT', shots=('S01',))
    refused(k.line.project_of, None, because='几部')
    k.yes('gpu', 'still', 'S01', '--each', '3')
    assert '--project RT' in last_line(k.ok('next'))


# ---------------------------------------------------------------- R3: a yes covers what is used

@attack('files R3: ① without the recordings')
def the_song_card_names_the_recordings(k):
    k.name, k.project = 'RT', k.root / 'projects/RT'
    k.project.mkdir(parents=True)
    k.state_db.init_project(k.project, recorded_by='kit')
    (k.project / 'song.md').write_text('段落', 'utf-8')
    k.yes('who')
    k.no('show', 'song', '--file', 'song.md', because='song.json')
    k.write_song()
    (k.project / 'plan/intent.json').unlink()  # who will see the film is his answer on the card before this one: no file has to say it
    k.show('song', '--file', 'song.md')
    page = k.page()
    assert 'vocals.wav' in page and 'master.wav' in page and '1 分 30' in page and '只给你自己看' in page, page
    k.reply('可以')
    (k.project / 'other.wav').write_bytes(b'another take')
    doc = json.loads((k.project / 'song.json').read_text('utf-8'))
    keep = json.dumps(doc)
    doc['inputs']['vocals'].update(path='projects/RT/other.wav', sha256=k.lmv.sha(k.project / 'other.wav'))
    (k.project / 'song.json').write_text(json.dumps(doc), 'utf-8')
    assert '①' in k.film_now().why('song').text, 'song.json 换了一条干声，①还算过'
    (k.project / 'song.json').write_text(keep, 'utf-8')
    assert k.film_now().why('song') is None, '改回来就该照旧算数'


@attack('handoff#0: who will see the film')
def the_audience_reaches_the_ledger(k):
    k.name, k.project = 'RT', k.root / 'projects/RT'
    k.project.mkdir(parents=True)
    k.state_db.init_project(k.project, recorded_by='kit')
    (k.project / 'song.md').write_text('段落', 'utf-8')
    k.write_song()
    k.show('who')
    k.reply('2')
    k.show('song', '--file', 'song.md')
    said = k.sheet_text
    assert '给别人看' in k.page() and re.search(r'还差 \d+ 样许可', said) and '出视频的模型' in k.page(), said
    k.reply('可以')
    assert k.state_db.get_project_meta(k.project)['license_tier'] == 'release'
    (k.project / 'plan/intent.json').write_text('{"license_tier": "internal"}', 'utf-8')
    assert k.film_now().why('song') is None and k.film_now().tier == 'release', '一个文件就把给谁看改了'
    k.show('who')
    k.reply('1')
    assert k.film_now().tier == 'internal' and k.film_now().why('song'), '他改口了，①还算过'


@attack('R3: permission asked for the sheet before')
def a_gpu_yes_is_for_the_sheet_on_the_card(k):
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.edit_shot('S01', dim)
    k.yes('sheets', '--shots', 'S01')
    k.no('still', 'S01', because='换掉以前的单子')


@attack('R3: an answer about one shot files another')
def a_card_backs_only_the_shot_he_spoke_about(k):
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    k.pick('S01', 'B')
    film = k.film_now()
    last = film.last('still', 'S01')
    refused(k.state_db.record_approval, k.project, gate='5', scope='x', quote='选 B', shot='S02', version='v001', recorded_by='user',
            output_sha256=film.pick('still', 'S01')['shas'][0], word_id=last.word, card_id=last.card.id, because='卡上有这个文件')


@attack('R3: a sheet he never saw')
def a_deleted_draft_leaves_no_ghost(k):
    k.film(shots=('S01', 'S02', 'S03'), sheets=False)
    shutil.rmtree(k.project / 'shots/S03')
    assert k.film_now().shots == ['S01', 'S02']
    k.yes('sheets')
    shutil.rmtree(k.project / 'shots/S02')
    assert k.film_now().shots == ['S01', 'S02'], '他点过头的镜不能悄悄没了'


@attack('files R3: the film folder is renamed')
def a_renamed_folder_keeps_its_approvals(k):
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    k.pick('S01')
    k.project.rename(k.root / 'projects/NEWNAME')
    k.name, k.project = 'NEWNAME', k.root / 'projects/NEWNAME'
    out = k.ok('next')
    assert '改过名' in out and k.film_now().why('still', 'S01') is None, f'{k.film_now().why("still", "S01")}\n{out}'
    k.shoot('S01', 'video', each=1)
    k.pick('S01', 'A', 'video')


# ---------------------------------------------------------------- R4: what a power cut leaves behind

@attack('files#2: the page of a waiting card is broken')
def a_broken_card_is_drawn_again(k):
    k.film(shots=('S01', 'S02'))
    first = k.show('gpu', 'still', 'S01', '--each', '3')
    k.film_now().waiting('gpu')[0]
    page = next((k.project / 'cards').glob(f'{k.token}*'))
    page.write_bytes(b'')
    line = last_line(k.ok('next'))
    assert 'show gpu still S01 --each 3' in line, line
    second = k.show('gpu', 'still', 'S01', '--each', '3')
    assert second != first
    k.reply('可以')
    k.ok('still', 'S01')


@attack('files#3: a finished picture whose file is empty')
def a_picture_the_power_cut_emptied(k):
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.ok('still', 'S01')
    for job in k.runs:
        (k.fm.JOBS / job / 'portrait.png').write_bytes(b'')
    line = last_line(k.ok('next'))
    assert line.startswith('LMV.cmd still S01'), line
    k.ok('still', 'S01')
    k.pick('S01', 'A')


@attack('files#3: one of three on the card breaks')
def a_picture_that_breaks_on_the_card(k):
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    k.show('still', 'S01', '--notes', k.notes('S01'))
    (k.fm.JOBS / k.runs[1] / 'portrait.png').write_bytes(b'')
    line = last_line(k.ok('next'))
    assert 'show still S01' in line, line
    k.show('still', 'S01', '--notes', k.notes('S01'))
    k.reply('选 C')
    assert k.said('still', 'S01') == 'pick C'


@attack('files#3: the power went before the picture was filed')
def a_finished_picture_nobody_filed(k):
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    real = k.lmv._register_job_lineage

    def dies(*a, **kw):
        raise KeyboardInterrupt
    k.lmv._register_job_lineage = dies
    try:
        k.run('still', 'S01', '--count', '1')
    except KeyboardInterrupt:
        pass
    finally:
        k.lmv._register_job_lineage = real
    with sqlite3.connect(k.project / 'state.db') as db:
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='shoot_ends'").fetchall():
            db.execute(f'DROP TRIGGER "{name}"')
        db.execute('DELETE FROM shoot_ends')
    db.close()
    k.ok('next')
    k.ok('still', 'S01')
    k.pick('S01', 'A')


@attack('files: a chosen picture breaks in the job folder')
def a_chosen_picture_comes_back_from_the_film(k):
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    k.pick('S01')
    path = k.fm.JOBS / k.film_now().pick('still', 'S01')['job'] / 'portrait.png'
    path.write_bytes(b'')
    k.ok('next')
    assert k.film_now().why('still', 'S01') is None, '片子里还有一模一样的一份，却不算了'


@attack('files: the power went in the middle of a booking')
def a_ledger_with_a_hot_journal(k):
    k.film(shots=('S01', 'S02'))
    k.show('gpu', 'still', 'S01', '--each', '3')
    code = ("import sqlite3,os,sys;c=sqlite3.connect(sys.argv[1],isolation_level=None);c.execute('PRAGMA cache_size=2');c.execute('BEGIN IMMEDIATE');"
            "[c.execute(\"INSERT INTO policy(key,value,recorded_utc) VALUES('x',?,'2026-01-01T00:00:00+00:00')\",('y'*9000,)) for _ in range(60)];os._exit(1)")
    subprocess.run([k.root and __import__('sys').executable, '-I', '-c', code, str(k.project / 'state.db')], check=False)
    assert (k.project / 'state.db-journal').is_file() and (k.project / 'state.db-journal').stat().st_size, '这次没造出断电的样子'
    k.reply('1')
    assert len(k.film_now().grants) == 1


@attack('files: a ledger that cannot be opened')
def a_damaged_ledger_in_plain_words(k):
    k.film('SOLO', shots=('S01',))
    k.film('RT', shots=('S01', 'S02'))
    good = (k.project / 'state.db').read_bytes()
    (k.root / 'projects/SOLO/state.db').write_bytes(b'not a ledger at all' * 400)
    out = k.ok('next')
    assert 'SOLO' in out and '账本' in out, out
    for body in (b'', b'garbage' * 2000):
        (k.project / 'state.db').write_bytes(body)
        out = k.no('next', because='备份')
        assert 'RT' in out and 'malformed' not in out.split('（')[0]
    (k.project / 'state.db').unlink()
    k.no('next', because='备份')
    (k.project / 'state.db').write_bytes(good)
    k.ok('next')


@attack('files: torn lock file, torn STATE.md, torn measurements')
def small_files_that_tore(k):
    k.film(shots=('S01', 'S02'))
    (k.project / 'STATE.md').write_bytes(b'\xff\xfe\0\0 last_event_id')
    k.shoot('S01')
    for job in k.runs:
        (k.fm.JOBS / job / 'qa.json').write_bytes(b'{"summ')
    k.pick('S01')
    k.shoot('S01', 'video', each=1)
    (k.fm.JOBS / k.runs[-1] / 'gates.json').write_bytes(b'')
    k.pick('S01', 'A', 'video')
    (k.project / 'STATE.md').unlink(missing_ok=True)
    (k.project / 'STATE.md').mkdir()  # nobody can write the printout now
    k.yes('gpu', 'still', 'S02', '--each', '3')
    assert k.film_now().grants[-1].shot == 'S02', '打印件写不成，他的话也没记'
    lock = k.flow.lock_file()
    good = lock.read_bytes()
    lock.write_bytes(good[:40])
    try:
        k.no('still', 'S02', because='工具')
        assert 'evals' in last_line(k.ok('next'))
    finally:
        lock.write_bytes(good)


@attack('files: song.json written by hand and wrong')
def a_hand_written_file_with_a_mistake(k):
    k.film(shots=('S01', 'S02'))
    (k.project / 'song.json').write_text('{"fps": 24,\n "inputs": {', 'utf-8')
    out = k.ok('next')
    assert 'song.json' in out and '行' in out, out


@attack('state: a ledger from 7.1 without the new tables')
def the_first_contact_with_an_old_ledger(k):
    k.name, k.project = 'OLD', k.root / 'projects/OLD'
    k.project.mkdir(parents=True)
    k.write_song()
    k.state_db.init_project(k.project, recorded_by='x')
    k.user('段落照这版走', days_ago=0.01)
    db = sqlite3.connect(k.project / 'state.db')
    db.execute("INSERT INTO approvals(kind, project, gate, scope, inputs_json, output_sha256, rules_version, quote, recorded_utc, recorded_by) VALUES ('approval','OLD','1','x','[]',NULL,'7.1.0','段落照这版走',?,'user')", (k.fm.now(),))
    for name in ('ai_decisions', 'binds', 'entries', 'heard', 'answers', 'grants', 'shoot_ends', 'shoots', 'policy', 'approval_words', 'cards', 'user_words'):
        db.execute(f'DROP TABLE IF EXISTS {name}')
    db.commit()
    db.close()
    before = (k.project / 'state.db').read_bytes()
    line = last_line(k.ok('next'))
    assert (k.project / 'state-before-9.0.db').read_bytes() == before, '旧账本要先留一份'
    assert k.film_now().why('song'), '7.1 记的同意直接算数了'
    assert 'show who' in line, line
    k.no('show', 'carry', because='一步都没有')


# ---------------------------------------------------------------- R5: what `next` says can be done

@attack('R5: tools changed in between')
def next_knows_that_the_tools_are_locked(k):
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    path = k.root / 'system/config/registry.json'
    good = path.read_bytes()
    path.write_bytes(good + b' ')
    try:
        line = last_line(k.ok('next'))
        assert 'evals' in line and 'LMV.cmd still' not in line, line
    finally:
        path.write_bytes(good)


@attack('R5: a brand-new folder')
def the_first_line_of_a_new_film(k):
    (k.root / 'projects/FRESH').mkdir(parents=True)
    out = k.ok('next', '--project', 'FRESH')
    assert 'beats files' in last_line(out) and '1-song' in out, out
    k.name, k.project = 'FRESH', k.root / 'projects/FRESH'
    k.write_song()
    line = last_line(k.ok('next', '--project', 'FRESH'))
    assert 'show who' in line and '给谁看' in line, line
    k.yes('who')
    assert 'show song' in last_line(k.ok('next', '--project', 'FRESH'))
    assert (k.root / 'projects/NEW').exists() is False
    assert 'beats files' in last_line(k.ok('next', '--project', 'NEW')), '新片子连文件夹都没有的时候，next 要自己建好'
    assert (k.root / 'projects/NEW/state.db').is_file()


@attack('R5: two spots to repair on two cards')
def the_repair_line_names_the_spot_he_named_last(k):
    k.rules('read')
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    k.show('still', 'S01', '--notes', k.notes('S01'))
    k.user('B 的左手修一下')
    k.book('1=吩咐:B:fix=左手')
    k.ai(k.sheet_text)
    k.user('B 的右耳修一下')
    k.book('1=吩咐:B:fix=右耳')
    line = last_line(k.next())
    assert '--part 右耳' in line, line
    argv = re.search(r'LMV\.cmd (still .+?)（', line)[1].replace('x,y,宽,高', '40,40,200,90').split()
    k.ok(*argv)


@attack('R5: a new round of stills waits')
def no_clip_card_while_the_still_is_open(k):
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    k.pick('S01')
    k.shoot('S01', 'video', each=1)
    chosen = k.film_now().pick('still', 'S01')['job']
    others = [s.job for s in k.film_now().shoots if s.what == 'still' and s.job != chosen]
    k.show('still', 'S01', '--notes', k.notes('S01'), '--jobs', *others)  # the older ones are put before him once more
    k.no('show', 'clip', 'S01', '--notes', k.notes('S01', 'video'), because='还没回')
    assert 'show clip' not in last_line(k.ok('next'))


# ---------------------------------------------------------------- R6: said twice, put back

@attack('state p9: the same choice twice')
def the_same_choice_twice_locks_nothing(k):
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    k.pick('S01', 'B')
    for text in ('选 B', '2'):
        k.ai(k.sheet_text)
        k.reply(text)
        assert k.said('still', 'S01') == 'pick B', text
    k.shoot('S01', 'video', each=1)
    k.show('clip', 'S01', '--notes', k.notes('S01', 'video'))
    clip = k.sheet_text
    k.reply('可以')
    k.ai(clip)
    k.reply('选 A')
    assert k.said('clip', 'S01') == 'pick A', k.ok('next')
    k.passed('S02')
    k.yes('cut', '--file', k.edit('cut.mp4'))
    k.ai(k.sheet_text)
    k.reply('可以')
    k.yes('fx', '--file', k.edit('fx.mp4'))
    k.yes('master', '--file', k.edit('final.mov', kind='master'))
    k.ai(k.sheet_text)
    k.reply('可以')
    k.flow.need(k.project, 'master')


@attack('R6: a file changed and put back')
def a_change_put_back_costs_nothing(k):
    k.film(shots=('S01', 'S02'))
    k.passed('S01')
    path = k.project / 'shots/S01/shot.json'
    good = path.read_bytes()
    k.edit_shot('S01', dim)
    k.ok('next')
    assert k.film_now().why('clip', 'S01')
    path.write_bytes(good)
    k.ok('next')
    assert k.film_now().why('clip', 'S01') is None, k.film_now().why('clip', 'S01')


# ---------------------------------------------------------------- R7: questions close, shots leave and return

@attack('R7: one card, two shots, one answer')
def the_other_shot_on_the_card_still_waits(k):
    k.rules('read')
    k.film(shots=('S01', 'S02', 'S03'))
    k.passed('S01')
    k.show('gpu', 'still', 'S02', 'S03', '--each', '3')
    k.user('S02 可以')
    out = k.book('1=额度:S02')
    film = k.film_now()
    assert film.usable('still', 'S02') and not film.usable('still', 'S03') and film.waiting('gpu')
    k.send(out)
    k.user('S03 也可以')
    k.book('1=额度:S03')
    assert k.film_now().usable('still', 'S03') and not k.film_now().waiting('gpu')


@attack('R7: a reference he turns down')
def one_refused_reference_blocks_only_its_shot(k):
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    doc = json.loads((k.project / 'refs.json').read_text('utf-8'))
    extra = k.project / 'refs/side.png'
    shutil.copyfile(k.project / 'refs/body.png', extra)
    extra.write_bytes(extra.read_bytes() + b'x')
    doc['side'] = dict(doc['body'], file=str(extra), sha256=k.lmv.sha(extra), covers=['左侧脸'])
    (k.project / 'refs.json').write_text(json.dumps(doc, ensure_ascii=False), 'utf-8')
    k.show('refs')
    k.reply('2')
    assert k.film_now().why('refs', 'S01') is None, k.film_now().why('refs', 'S01')
    k.pick('S01')


@attack('handoff#7: covers and spare shots')
def a_cover_owes_no_clip(k):
    k.film(shots=('S01', 'S02', 'S03'), sheets=False)
    k.edit_shot('S03', lambda d: d.update(use='封面'))
    k.yes('sheets')
    k.yes('refs')
    k.passed('S01', 'S02')
    k.shoot('S03')
    k.pick('S03')
    k.no('show', 'gpu', 'video', 'S03')
    assert 'show cut' in last_line(k.ok('next')), last_line(k.ok('next'))
    k.yes('cut', '--file', k.edit('cut.mp4'))


@attack('R7: a dropped shot comes back')
def a_dropped_shot_can_return(k):
    k.film(shots=('S01', 'S02'))
    k.yes('drop', 'S02')
    assert k.film_now().shots == ['S01']
    out = k.show('sheets', '--shots', 'S02')
    k.reply('可以')
    assert k.film_now().shots == ['S01', 'S02'], out


@attack('hand-over: clips from before 8.0')
def old_clips_on_the_same_terms(k):
    """A clip made by the old tools from the chosen still, to the same recordings, may be chosen; one from another still may not."""
    k.film(shots=('S01', 'S02'))
    k.shoot('S01')
    k.pick('S01')
    still = k.sheet_text
    k.shoot('S01', 'video', each=1)
    old = k.runs[-1]
    os.rename(k.fm.JOBS / old, k.fm.JOBS / 'OLDV1')
    for name in ('qa.json', 'gates.json'):
        (k.fm.JOBS / 'OLDV1' / name).unlink(missing_ok=True)
    plan = k.fm.JOBS / 'OLDV1' / 'plan.json'  # the old tools left no receipt in it; by one the program would book the job again
    kept = {key: v for key, v in json.loads(plan.read_text('utf-8')).items() if key in ('argv', 'asset_pins', 'project', 'started_utc', 'source_sha256')}
    plan.write_text(json.dumps(kept, ensure_ascii=False), 'utf-8')
    db = sqlite3.connect(k.project / 'state.db')
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
        db.execute(f'DROP TRIGGER "{name}"')
    db.execute('DELETE FROM shoot_ends WHERE shoot_id IN (SELECT id FROM shoots WHERE job=?)', (old,))
    db.execute('DELETE FROM shoots WHERE job=?', (old,))
    db.execute("UPDATE artifacts SET created_utc='2026-12-01T00:00:00+00:00' WHERE kind='clip'")
    db.commit()
    db.close()
    notes = k.notes('S01', 'video')
    body = json.loads(next(iter([notes.read_text('utf-8')])))
    body = {'OLDV1': body.get('OLDV1') or _clip_notes(k)}
    notes.write_text(json.dumps(body, ensure_ascii=False), 'utf-8')
    k.show('clip', 'S01', '--notes', notes, '--jobs', 'OLDV1')
    assert '8.0 以前' in json.dumps([i['flags'] for i in k.film_now().cards[-1].items], ensure_ascii=False)
    k.reply('可以')
    assert k.said('clip', 'S01') == 'pick A'
    k.ai(still)
    k.reply('选 C')
    k.no('show', 'clip', 'S01', '--notes', notes, '--jobs', 'OLDV1', because='定妆')


def _clip_notes(k) -> dict:
    """Honest notes for a job the ledger does not know."""
    parts = [*k.state_db.EIGHT_PARTS, *k.cards.SEEN, *k.cards.MOVES]
    return {p: {'看到': f'{p}放大看过，这条清楚自然', '毛病': ''} for p in parts}


@attack('hardware: two windows on one permission')
def two_windows_share_one_permission(k):
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    real, turns = k.flow.authorize, []

    def other_window(*a, **kw):
        turns.append(1)
        if len(turns) == 2:  # meanwhile the other window used the rest
            k.flow.authorize = real
            k.run('still', 'S01')
        return real(*a, **kw)
    k.flow.authorize = other_window
    try:
        code, out = k.run('still', 'S01')
    finally:
        k.flow.authorize = real
    assert code == 0 and len(k.runs) == 3, f'{code} {len(k.runs)} {out}'


@attack('state#15: 停 while the engine runs')
def a_stop_ends_the_running_engine(k):
    """A clip takes minutes. The word has to reach the engine itself, not only the command after it."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location('real_job_proc', k.root / 'system/tools/job_proc.py')
    real = importlib.util.module_from_spec(spec)
    sys.modules['real_job_proc'] = real
    spec.loader.exec_module(real)
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    listen, spoken = k.flow.stop_heard(k.project, every=0.2), []

    def poll():
        if not spoken:
            spoken.append(k.user('停一下'))
        return listen()
    done = real.run_in_job([sys.executable, '-I', '-c', 'import time; time.sleep(30)'], cwd=k.root, timeout=25, poll_fn=poll)
    assert '停一下' in done['stop_reason'] and done['elapsed_s'] < 15, done
    k.no('still', 'S01', because='停')
    assert '停一下' in k.ok('next')
    text = (k.root / 'system/tools/lmv.py').read_text('utf-8') + (k.root / 'system/tools/render_shot.py').read_text('utf-8')
    assert text.count('flow.stop_heard(') == 2, '出图、出视频和 3D 都要边跑边听'


@attack('state p3: the clock of the computer was wrong and is put right')
def a_stop_after_the_clock_went_back(k):
    k.film(shots=('S01', 'S02'))
    k.show('gpu', 'still', 'S01', '--each', '4')
    k.user('1', days_ago=-40 / 1440)
    k.next()
    k.reply('停')
    assert k.film_now().halted(), '改了电脑的钟，“停”就排到前面去了'
    k.no('still', 'S01', because='停')


@attack('state: two films both have a K7')
def a_bare_card_number_means_the_card_he_saw_last(k):
    """Card numbers count per film. `K7 选 B` goes to the film whose K7 he was shown last, never to the one the agent happens to be in."""
    k.rules('read')
    first, cards = k.film('SOLO', shots=('S01', 'S02')), {}
    k.shoot('S01')
    cards['SOLO'] = k.show('still', 'S01', '--notes', k.notes('S01'))
    k.window('s2')  # another conversation
    second = k.film('RT', shots=('S01', 'S02'))
    k.shoot('S01')
    cards['RT'] = k.show('still', 'S01', '--notes', k.notes('S01'))
    assert cards['SOLO'] == cards['RT'], cards
    k.user(f'{cards["RT"]} 选 B')
    k.relay(k.ok('book', '--msg', k.handle(), f'1=同意:B@{cards["RT"]}', '--project', 'SOLO'))
    picked = lambda p: (a := k.film_now(p).last('still', 'S01')) and f'{a.verdict} {a.pick}'
    assert picked(second) == 'pick B' and not picked(first), (picked(second), picked(first))


@attack('state: he leaves the sheets to the AI and thinks better of it')
def he_takes_a_delegation_back(k):
    k.rules('read')
    k.film(shots=('S01', 'S02'), sheets=False)
    for text in ('单子还是我自己来定', '收回，单子要我点头才行'):
        k.show('hand', '--steps', 'sheets')
        k.reply('1')
        assert k.film_now().handed('sheets'), text
        k.show('sheets')
        k.next()
        k.user(text)
        out = k.book('1=收回:代办')
        assert not k.film_now().handed('sheets') and k.film_now().why('sheets', 'S01'), f'{text}：{out[-300:]}'


@attack('state: the step is his again, and the card he was shown says that it needs no answer')
def a_card_only_shown_is_asked_again(k):
    """He takes the sheets back before the agent has decided on them. A number under the old card counts for nothing, so `next` has to ask for a new one."""
    k.rules('read')
    k.film(shots=('S01', 'S02'), sheets=False)
    k.yes('hand', '--steps', 'sheets')
    k.show('sheets')
    k.next()
    k.user('单子还是我自己来定')
    k.book('1=收回:代办')
    assert 'show sheets' in last_line(k.next()), '代办收回了，next 却等他回一张写着“不用回”的卡'


@attack('state p4: a shot he dropped and wants after all')
def he_wants_the_dropped_shot_back(k):
    k.rules('read')
    k.film()
    k.yes('drop', 'S02')
    assert 'S02' not in k.film_now().shots
    k.user('S02 还是要拍')
    out = k.book(f'1=收回:{k.token}')
    assert 'S02' in k.film_now().shots, out[-300:]
    k.yes('drop', 'S02')
    assert 'S02' not in k.film_now().shots
    k.ai(k.sheet_text)
    out = k.reply('2')
    assert 'S02' in k.film_now().shots, out[-300:]


@attack('state p11: a repair on a shot with two reference pictures')
def a_repair_speaks_of_the_pictures_it_gets(k):
    """The prompt says “image 1”. The engine must get exactly the pictures the words speak of: the face for the head, none for a hand."""
    k.rules('read')
    k.sheet._faces_in = lambda path, digest: 0
    k.film(shots=('S01', 'S02'), sheets=False)

    def waist(d):
        d['shoot']['frame'] = d['camera']['size'] = '腰上'
        d['camera'].update(distance_m=3.2, eye_px_expected=round(129.8 * 2.2 / 3.2, 1))
        d['shoot']['refs'] = ['face', 'body']
    k.edit_shot('S02', waist)
    k.yes('sheets')
    k.yes('refs')
    k.user('静图全部过了再出视频')
    k.book('1=吩咐:order=all-stills')
    k.shoot('S01')
    k.pick('S01')
    for part, pictures in (('右耳', 1), ('左手', 0)):
        k.shoot('S02')
        card = k.show('still', 'S02', '--notes', k.notes('S02'))
        label = k.film_now().waiting('still')[0].items[1]['label']
        k.user(f'{label} 的{part}修一下')
        k.book(f'1=吩咐:{label}:fix={part}')
        k.ok('still', 'S02', '--fix', card, '--part', part, '--crop', '40,40,200,90')
        words = k.cmd[k.cmd.index('-p') + 1]
        assert k.cmd.count('-r') == pictures and ('image 1' in words) == bool(pictures) and 'image 2' not in words, words
        k.show('still', 'S02', '--notes', k.notes('S02'))
        k.reply('都不要')
        if part == '右耳':
            k.edit_shot('S02', dim)
            k.yes('sheets')


@attack('state p12: one picture is drawn, then the order of work changes')
def next_show_and_still_agree(k):
    k.rules('read')
    k.film()
    k.user('静图全部过了再出视频')
    k.book('1=吩咐:order=all-stills')
    k.shoot('S01')
    k.pick('S01')
    k.yes('gpu', 'still', 'S02', 'S03', '--each', '3')
    k.ok('still', 'S02', '--count', '1')
    k.user('先出一条视频试试')
    k.book('1=吩咐:order=one-first')
    line = last_line(k.next())
    assert 'show still S02' in line, line  # the drawn one is shown first
    k.show('still', 'S02', '--notes', k.notes('S02'))
    k.reply('选 A')
    assert 'video S01' in last_line(k.ok('next'))


@attack('state p2: he mumbles under one card and goes away')
def an_open_question_does_not_hold_up_the_rest(k):
    k.film()
    k.passed('S01')
    k.shoot('S02')
    k.show('still', 'S02', '--notes', k.notes('S02'))
    card = k.sheet_text
    k.yes('gpu', 'still', 'S03', '--each', '3')
    k.ai(card)
    out = k.reply('嗯这组看着有点怪怪的')
    for _ in range(4):
        if '\n---\n' in out:
            k.send(out)
        out = k.next()
    assert 'still S03' in last_line(out), out[-500:]
    k.ok('still', 'S03')


@attack('state: 停 in one film, 继续 in the other')
def going_on_counts_for_every_film(k):
    """9.0: what 都停 halted goes on film by film, each in its own conversation."""
    first = k.film('SOLO', shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.window('s2')
    second = k.film('RT', shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', '3')
    k.reply('都停')
    k.no('still', 'S01', '--project', 'SOLO', because='停')
    k.reply('继续做吧')
    assert not k.film_now(second).halted() and k.film_now(first).halted(), '在一部片子里接着做，另一部也跟着动了'
    k.no('still', 'S01', '--project', 'SOLO', because='停')
    k.no('still', 'S01', because='额度')
    k.window('s1')
    k.name, k.project = 'SOLO', first
    k.reply('继续做吧')
    assert not k.film_now(first).halted()
    k.no('still', 'S01', because='额度')  # what was allowed before stays used up


@attack('council: a trial from the question to the picture')
def a_trial_from_end_to_end(k):
    k.film(shots=('S01', 'S02'))
    way = 'medium portrait under one soft tungsten lamp, natural skin with fine pores, calm expression'
    k.no('trial', 'still', 'T1', '--prompt', way, because='试拍也要他先说可以')
    k.yes('trial', 'still', '--why', '看看侧光下的皮肤质感', '--each', '2')
    k.no('still', 'S01', because='额度')  # leave to try something is no leave to shoot
    assert 'LMV.cmd trial still' in k.ok('next'), 'next 没说试拍怎么跑'
    k.ok('trial', 'still', 'T1', '--prompt', way)
    k.reply('停')
    k.no('trial', 'still', 'T2', '--prompt', way, because='停')
    k.reply('继续')
    k.no('trial', 'still', 'T2', '--prompt', way, because='试拍也要他先说可以')
    assert k.state_db.get_artifact(k.project, k.fm.recall(k.fm.JOBS / 'T1/result.json')['sha256'])['is_trial']


@attack('state: two programs book the same words at the same moment')
def two_processes_hear_at_once(k):
    import sys
    k.film(shots=('S01', 'S02'))
    k.show('gpu', 'still', 'S01', '--each', '3')
    k.user('1')
    logs = [str(k.words.CLAUDE_LOGS), str(k.words.CODEX_LOGS)]
    code = (f'import sys; sys.path[:0] = {[str(k.root / "system/tools"), *[p for p in sys.path if "lib312" in p]]!r}; import flow, words; from pathlib import Path; '
            f'words.CLAUDE_LOGS, words.CODEX_LOGS = map(Path, {logs!r}); flow.hear(Path({str(k.project)!r}))')
    both = [subprocess.Popen([sys.executable, '-I', '-B', '-X', 'utf8', '-c', code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', cwd=k.root) for _ in range(2)]
    for p in both:
        text = p.communicate(timeout=60)[0]
        assert p.returncode == 0, text[-600:]
    film = k.film_now()
    assert len([g for g in film.grants if g.shot == 'S01']) == 1 and sum(e['kind'] == '额度' for e in film.entries) == 1, '两个程序把他那一句记了两次，或者都没记'
    k.next()
    film = k.film_now()
    assert len([g for g in film.grants if g.shot == 'S01']) <= 1 and film.usable('still', 'S01').each == 3
