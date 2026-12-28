"""One fact, one place.

The fourth outside check found the same mistake again and again: two programs each had their own idea of one thing (what a public film
needs, how many frames a song has, which files somebody else made, which jobs are still needed), and he paid for the difference at the
end, after he had watched. Each attack here takes one such fact from the first step to the last.
"""
from __future__ import annotations

import contextlib
import json
from pathlib import Path
import struct
import subprocess as sp
import types
import wave

from redteam_finish import BIN, FRAMES, _agreed, _chosen, _deliver, _delivery, _edit_list, _layer, _no_render, _openfilm, _page_of_words, _real, _render, _said_he, _whole
from redteam_gear import _own_body_picture, for_others, second_film, swapped
from redteam_kit import _png, attack, refused


def _public(k, *shots: str, **film) -> None:
    """A film for others with every licence in order, up to the reference pictures."""
    k.film(shots=shots or ('S01',), sheets=False)
    k.yes('sheets')
    _own_body_picture(k)
    k.yes('refs')


def _song_right(k, row: str, ok, words: str) -> None:
    path = k.project / 'plan/intent.json'
    told = json.loads(path.read_text('utf-8'))
    told['rights_confirmed'][row] = {'可公开': ok, '他说的': words}
    path.write_text(json.dumps(told, ensure_ascii=False), 'utf-8')
    if words:
        _types(k, words)


def _types(k, text: str) -> None:
    """He typed it at some time; what the line made of it then is another matter."""
    k.user(text)
    k.flow.hear(k.project)


def _wav(path: Path, frames: float, channels: int = 2) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = int(frames * 2000)
    with wave.open(str(path), 'wb') as f:
        f.setparams((channels, 2, 48000, 0, 'NONE', ''))
        f.writeframes(b''.join(struct.pack('<h', (i * 37) % 9000) * channels for i in range(count)))
    return path


# ---------------------------------------------------------------- what a film for others needs

@attack('public 0: a cover sheet, which has no recipe, in a film for others')
def a_cover_in_a_film_for_others(k):
    with for_others(k):
        k.fresh('public cover')
        k.film(shots=('S01', 'S02'), sheets=False)

        def cover(shot):
            shot['use'] = '封面'
            for key in ('time', 'action', 'singing', 'motion_in', 'motion_out', 'recipe'):
                shot.pop(key, None)
            shot['shoot'].pop('clip_en', None)
            for key in ('action', 'mouth', 'end'):
                shot['shoot']['zh'].pop(key, None)
        k.edit_shot('S01', cover)  # the first one: a GPU card asks for the first shot of the film before any other
        k.yes('sheets')
        _own_body_picture(k)
        k.yes('refs')
        assert '少了一项' not in k.next()
        k.shoot('S01')


@attack('finish 0: the right to the song is taken back after he agreed to the master')
def a_right_taken_back_stops_the_film(k):
    with for_others(k):
        k.fresh('right back')
        _public(k)
        k.passed('S01')
        _agreed(k)
        k.yes('master', '--file', 'final.mov')
        before = (k.project / 'plan/intent.json').read_bytes()
        _song_right(k, 'master_recording', False, '对方不给授权')
        said = k.next()
        assert '歌能不能公开用' in said and 'LMV.cmd show song' in said.splitlines()[-1], said
        with _delivery(k):
            code, said = _deliver(k, 'film.mp4')
        assert code and '歌能不能公开用' in said and not (k.project / 'film.mp4').exists(), said
        k.no('show', 'master', '--file', 'final.mov')
        k.yes('song', '--file', 'song.md')
        assert '录音不能公开用（你说的是“对方不给授权”）' in k.sheet_text, k.sheet_text
        said = k.next()
        assert '许可还没齐' in said and '录音' in said and 'LMV.cmd deliver' not in said.splitlines()[-1], said
        (k.project / 'plan/intent.json').write_bytes(before)
        k.yes('song', '--file', 'song.md')
        with _delivery(k):
            code, said = _deliver(k, 'film.mp4')
        assert code == 0, said


@attack('finish 9 public 7: what card 1 says about the right to the song changes afterwards')
def another_word_about_the_song_is_shown_again(k):
    with for_others(k, song=True):
        k.fresh('song later')
        _public(k)
        _song_right(k, 'composition_and_lyrics', True, '词曲是我写的')
        _song_right(k, 'master_recording', True, '录音也是我的')
        said = k.next()
        assert 'show song' in said.splitlines()[-1], said
        k.yes('song', '--file', 'song.md')
        assert '录音也是我的' in k.page(), k.page()
        assert not k.film_now().why('sheets', 'S01') and not k.film_now().why('refs'), '只是补了一句授权，单子也跟着作废了'
        assert 'show song' not in k.next()


@attack('public 3: a film for him alone becomes one for others, and nothing in it forbids that')
def a_private_film_may_open(k):
    with for_others(k):
        k.fresh('opens')
        with swapped(k, audience='1'):
            _public(k)
        assert k.film_now().tier == 'internal'
        k.show('who')  # who sees it is his to say on that card, and he changes his mind on it
        assert 'show song' in k.reply('2').splitlines()[-1]
        assert k.film_now().tier == 'release'
        k.yes('song', '--file', 'song.md')
        k.shoot('S01')


@attack('public 4: he orders pictures while a licence is open')
def an_order_while_a_licence_is_open(k):
    with for_others(k):
        k.fresh('order')
        _public(k)
        k.reply('S01 出 3 张图')
        assert not k.film_now().grants, '没有卡，一句话就有了额度'
        k.no('still', 'S01', because='额度')
        k.show('gpu', 'still', 'S01', '--each', 3)
        (k.project / 'compliance.json').unlink()  # a licence comes open again between the card and his answer to it
        said = k.reply('1')
        receipt = next(line for line in said.splitlines() if '最多 3 张' in line)
        assert '许可' in receipt, receipt
        assert 'LMV.cmd still' not in said.splitlines()[-1], said
        assert said.splitlines()[-1] == k.next().splitlines()[-1]
        k.no('still', 'S01', because='官方书面')


@attack('public 6: “不清楚” as a licence, and a card that does not show it')
def a_licence_nobody_knows(k):
    with for_others(k):
        k.fresh('vague')
        k.film(shots=('S01',), sheets=False)
        k.yes('sheets')
        table = k.project / 'credits.json'
        _own_body_picture(k)
        good = table.read_text('utf-8')
        for licence in ('不清楚', '未知', '待核', '网上找的，应该能用', '?'):
            table.write_text(good.replace('own work', licence), 'utf-8')
            k.no('show', 'refs', because='body.png')
        table.write_text(good, 'utf-8')
        k.yes('refs')
        body = next(i for i in k.drawn['items'] if i['key'] == 'body')
        assert '他自己' in body['note'] and 'own work' in body['note'], body


@attack('public 1: his sentence says no, and the file is read for yes')
def words_do_not_open_the_song(k):
    with for_others(k):
        k.fresh('words')
        _public(k)
        for ok, words in ((None, '没问题，随便公开'), (False, '禁止公开'), ('可以', '可以'), (True, '')):
            _song_right(k, 'master_recording', ok, words)
            k.no('show', 'gpu', 'still', 'S01', because='录音')


@attack('finish 4: a question of his, or a sentence he took back, as his permission')
def a_permission_is_a_statement_that_still_holds(k):
    import rights
    k.film(shots=('S01',))
    holds = lambda: bool(rights.said(k.project, rights.SAY))
    for text, stands in (('按官方答复先发？还是要等回信？', False), ('按官方答复先发', True), ('按官方答复先发这句不算了，等官方的书面回信到了再说', False),
                         ('按官方答复先发', True), ('别按官方答复先发', False), ('还是按官方答复先发吧', True), ('不按官方答复先发', False), ('按官方答复先发', True), ('按官方答复先发，我再想想', False)):
        k.user(text)
        k.flow.hear(k.project)
        assert holds() is stands, text


@attack('public 11: a trial before anybody asked who the film is for')
def a_trial_before_the_first_question(k):
    k.name, k.project = 'NEW', k.root / 'projects/NEW'
    k.project.mkdir(parents=True)
    k.ok('next')
    k.no('show', 'trial', 'still', '--why', '看看侧光下的皮肤质感', because='给谁看')


@attack('finish 6: the author of a borrowed model is named nowhere')
def the_author_is_named_beside_the_film(k):
    with for_others(k):
        k.fresh('authors')
        _public(k)
        k.passed('S01')
        line = '"Hall" by Mina Kovac, CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)'
        file = k.project / 'hall.png'
        file.write_bytes(_png(9, 'hall'))
        table = k.project / 'credits.json'
        rows = json.loads(table.read_text('utf-8'))
        rows['assets'].append({'title': 'Hall', 'author': 'Mina Kovac', 'source_url': 'https://example.com/hall', 'license': 'CC-BY-4.0', 'release_ok': '可', 'attribution_text': line, 'sha256': k.lmv.sha(file)})
        table.write_text(json.dumps(rows, ensure_ascii=False), 'utf-8')
        import reel
        parents = reel.taken_in(k.project, {k.lmv.sha(file): file})
        k.yes('cut', '--file', k.edit('cut.mp4'))
        k.yes('fx', '--file', k.edit('fx.mp4', *parents))
        k.edit('final.mov', *parents, kind='master')
        k.yes('master', '--file', 'final.mov')
        assert 'Mina Kovac' in k.page(), k.page()
        with _delivery(k):
            code, said = _deliver(k, 'film.mp4')
        assert code == 0 and '署名' in said, said
        assert line in (k.project / 'film_署名.txt').read_text('utf-8')


@attack('finish 1: a font, a drawing and a model somebody else made')
def fonts_drawings_and_models_have_authors_too(k):
    import mg
    import render_shot
    _whole(k, 'S01')
    page = _page_of_words(k, body='<style>@font-face{font-family:p;src:url("fonts/Paid.woff2")}</style><img src="logo.svg"><div data-anim="move.json">오늘 빛</div><script src="words.json"></script>')
    (page / 'fonts').mkdir()
    parts = {'fonts/Paid.woff2': 'font', 'logo.svg': '<svg/>', 'move.json': '{"v": "5.7", "fr": 24, "layers": []}'}
    for name, body in {**parts, 'words.json': '{"cues": []}'}.items():
        (page / name).write_text(body, 'utf-8')
    shown, _ = mg.pictures_of(page, page / 'out.mov')
    assert sorted(p.name for p in shown.values()) == ['Paid.woff2', 'logo.svg', 'move.json'], shown
    with _openfilm(k):
        said = k.no('mg', '--render', page, '--out', k.project / 'graphics/a.mov')
        assert all(Path(n).name in said for n in parts), said
        (k.project / 'credits.json').write_text(json.dumps({'assets': [{'title': p.name, 'author': '他自己', 'source': '他自己做的', 'license': '自有', 'release_ok': '可', 'sha256': sha} for sha, p in shown.items()]}, ensure_ascii=False), 'utf-8')
        k.ok('mg', '--render', page, '--out', k.project / 'graphics/a.mov')
    hall = k.root / 'var/hall.blend'
    hall.write_bytes(b'blend')
    assert hall.resolve() in render_shot.job_inputs({'output_path': 'x.png', 'blend': str(hall)}, {}, root=k.root).values()


# ---------------------------------------------------------------- how long the song is, and which way the picture stands

@attack('private 3: a song that ends inside a frame')
def the_song_ends_inside_a_frame(k):
    import beats
    k.film(shots=('S01',), sheets=False)
    song = {n: _wav(k.project / f'{n}.wav', 192.4) for n in ('vocals', 'master')}
    with swapped(beats, FFMPEG=BIN / 'ffmpeg.exe', FFPROBE=BIN / 'ffprobe.exe'):
        code, said = k.typed('beats', 'files', '--project', 'RT', '--vocals', str(song['vocals']), '--master', str(song['master']))
        assert code == 0, said
        told = beats.inspect_master(song['master'])
    table = json.loads((k.project / 'song.json').read_text('utf-8'))
    assert table['segments']['whole']['frames'] == 193 == k.fm.song_frames(told['total_samples']), table['segments']
    k.edit_shot('S01', lambda shot: shot['time'].update(edit_in_frame=109, edit_in_sample=109 * 2000, edit_out_sample=193 * 2000, drive_start_sample=95 * 2000))
    said = k.run('show', 'sheets')[1]
    assert '歌到第' not in said, said
    assert k.fm.song_frames(192 * 2000) == 192 and k.fm.song_frames(192 * 2000 + 1) == 193


@attack('private 4: a voice in one channel sends the agent in a circle')
def a_voice_in_one_channel(k):
    import beats
    k.film(shots=('S01',), sheets=False)
    voice, master = _wav(k.project / 'voice.wav', 100, 1), _wav(k.project / 'mix.wav', 100)
    files = lambda path: k.typed('beats', 'files', '--project', 'RT', '--vocals', str(path), '--master', str(master))
    with swapped(beats, FFMPEG=BIN / 'ffmpeg.exe', FFPROBE=BIN / 'ffprobe.exe'):
        code, said = files(voice)
        assert code and str(voice) in said and '--out' in said, said
        out = k.project / 'audio/voice_48k.wav'
        assert str(out) in said, said
        code, said = k.typed('beats', 'work-master', str(voice), '--out', str(out))
        assert code == 0 and out.is_file(), said
        told = beats.inspect_master(out)
        assert (told['channels'], told['total_samples']) == (2, 200000) and not told['needs_work_master'], told
        code, said = files(out)
        assert code == 0, said
        code, said = k.typed('beats', 'work-master', str(master), '--out', str(k.project / 'audio/none.wav'))
        assert code == 0 and '不用转' in said and str(master) in said and not (k.project / 'audio/none.wav').exists(), said


@attack('public 5: a tall film laid into a wide one')
def the_shape_of_the_film_is_that_of_its_clips(k):
    with _real(k):
        _whole(k)
        _edit_list(k, size=[72, 128])
        said = _no_render(k, 'tall.mov', 'preview', '[128, 72]')
        assert '裁掉' in said, said
        import cuts
        with swapped(cuts, stream=lambda path, kind: {'width': 128, 'height': 72, 'nb_frames': '107'} if kind == 'video' else {'sample_rate': 48000, 'channels': 2, 'duration_ts': 2 * FRAMES * 2000}):
            code, said = k.typed('cuts', '--edit', str(k.project / 'edit.json'), '--project', 'RT')
            assert code and '[128, 72]' in said, said
        import subs
        _page_of_words(k)
        for size, told in (([72, 128], ('PlayResX: 1080', 'PlayResY: 1920')), ([128, 72], ('PlayResX: 1920', 'PlayResY: 1080'))):
            _edit_list(k, size=size)
            assert subs.main(['--generate', str(k.project / 'plan/song.json'), '--out-dir', str(k.project / 'renders/subs')]) == 0
            text = (k.project / 'renders/subs/song.ko.ass').read_text('utf-8')
            assert all(t in text for t in told), text[:300]


@attack('finish 7: a white model in the finished film')
def a_white_model_never_gets_into_the_film(k):
    with _real(k):
        _whole(k)
        dummy = k.project / 'walk.png'
        dummy.write_bytes(_png(9, 'walk'))
        sha = k.lmv.sha(dummy)
        k.state_db.register_artifact(k.project, path=str(dummy), kind='layer', sha256=sha, recorded_by='render_shot.py', metadata={'mode': 'previz', 'release_ok': '可', 'role': 'production'})
        _edit_list(k, layers=[_layer(dummy, sha)])
        _render(k, 'rough.mov')
        k.no('show', 'cut', '--file', 'rough.mov', because='白模')
        _edit_list(k)
        k.yes('cut', '--file', _render(k, 'cut.mov'))
        k.yes('fx', '--file', _render(k, 'fx.mov'))
        _edit_list(k, layers=[_layer(dummy, sha)])
        _no_render(k, 'final.mov', 'final', '白模')


# ---------------------------------------------------------------- what a check was about, and what is still needed

@attack('finish 5: the lyric is corrected, or the layer moved, after the lettering was checked')
def a_check_is_about_these_words_at_this_place(k):
    import reel
    with _real(k):
        _whole(k)
        plan = k.project / 'plan/song.json'
        words = lambda *sung: plan.write_text(json.dumps({'cues': [{'start': 4.0 * n, 'end': 4.0 * n + 40 / 24, 'ko': text} for n, text in enumerate(sung)]}, ensure_ascii=False), 'utf-8')
        page = _page_of_words(k)
        with _openfilm(k):
            k.ok('mg', '--render', page, '--out', k.project / 'graphics/a.mov')
            k.run('mg', '--qc', k.project / 'graphics/a.mov', '--expected-frames', '48', '--lyrics', plan, '--out-frame', '0', '--langs', 'ko')
        layer = k.project / 'graphics/a.mov'
        sha = k.lmv.sha(layer)
        k.state_db.record_version_state(k.project, shot='GRAPHICS', version='a', file_sha256=sha, file_path=layer, execution='成功', hard_checks={'graphics': '通过'}, recorded_by='kit')
        look = lambda at=0, skip=0: reel.unchecked_words(k.project, [{'name': 'a.mov', 'sha256': sha, 'stage': 'graphics', 'out_frame': at, 'source_in': skip}])
        first = json.loads(k.fm.rows(k.project, "SELECT value FROM policy WHERE key = 'lettering' ORDER BY id DESC")[0]['value'])
        assert first['verdict'] != '通过' and look()[0] != '通过', '没查过缺字，还算通过'
        passed = lambda **over: k.fm.note(k.project, 'lettering', {**first, 'verdict': '通过', 'glyphs': '查过', **over})
        passed()
        assert look() == ('通过', [], []), look()
        assert look(12, 12) == ('通过', [], []), '只是从中间用起，字没挪'
        # the same file at two choruses: the check of the second place does not undo that of the first
        import mg
        words('오늘 빛', '오늘 빛')
        assert look(96)[0] == '未检查' and '挪了位置' in look(96)[1][0], look(96)
        passed(out_frame=96, words=mg.words_of(plan, 96, 48, ['ko']))
        assert look()[0] == look(96)[0] == '通过', (look(), look(96))
        words('오늘 별', '오늘 빛')
        assert look()[0] == '未检查' and '歌词改了' in look()[1][0] and look(96)[0] == '通过', look()
        passed(lyrics='', words='', glyphs='未检查：没告诉我层上写了什么字')
        assert look() == ('通过', [], ['a.mov']), '缺字没查，卡上要说'


@attack('finish 3: the clean-up list and the pictures he has still to judge')
def the_clean_up_list_spares_open_questions(k):
    import clean
    k.film(shots=('S01', 'S02', 'S03'))
    k.passed('S01')  # with its clip: before the first still has one, no card may ask for the stills of the others
    k.yes('gpu', 'still', 'S02', 'S03', '--each', 3)
    for shot in ('S02', 'S03'):
        k.ok('still', shot)
    card = k.show('still', 'S02', '--notes', k.notes('S02'))
    k.yes('fix', 'S02', '--take', 'B', '--part', '嘴')
    k.ok('still', 'S02', '--fix', card, '--part', '嘴', '--crop', '40,40,200,90')
    waiting = k.show('still', 'S03', '--notes', k.notes('S03'))
    (k.fm.JOBS / '.live').mkdir(exist_ok=True)
    (k.fm.JOBS / 'Stray').mkdir()
    (k.fm.JOBS / 'Stray/run.json').write_text('{}', 'utf-8')
    for job in (p for p in k.fm.JOBS.iterdir() if p.name.startswith('RT_')):
        (job / 'run.json').write_text('{}', 'utf-8')  # without it a young folder counts as still running
    plan = clean.build_cleanup_plan(k.root, min_age_days=0)
    listed = {c['name']: c['reason'] for c in plan['candidates'] if c['category'] == 'var/jobs'}
    kept = {Path(p['path']).name: p['reason'] for p in plan['protected_skipped']}
    jobs = {s: [r.job for r in k.film_now().shoots if r.shot == s and r.what == 'still'] for s in ('S01', 'S02', 'S03')}
    chosen = _chosen(k, 'still', 'S01')['job']
    assert all(waiting in kept[j] for j in jobs['S03']), kept
    assert '.live' in kept and 'Stray' in listed, (kept, listed)
    base = next(r.recipe['init']['job'] for r in k.film_now().shoots if r.recipe.get('init'))
    assert base in kept and all(r.job in kept for r in k.film_now().shoots if r.recipe.get('init')), kept
    assert chosen in kept and all('他看过，没选' in listed.get(j, '') for j in jobs['S01'] if j != chosen), {j: kept.get(j) for j in jobs['S01']}
    assert '审片' not in json.dumps(listed, ensure_ascii=False)


@attack('finish 8: what a power cut leaves in the delivery folder')
def next_names_what_a_power_cut_left(k):
    import job_proc
    _whole(k, 'S01')
    _agreed(k)
    k.yes('master', '--file', 'final.mov')
    half = k.project / 'film_internal.tmp.99999999.mp4'
    half.write_bytes(b'half')
    k.fm.note(k.project, 'delivering', {'half': str(half)})
    whole = k.project / 'film_internal.mp4'
    whole.write_bytes(b'whole')
    k.fm.note(k.project, 'delivery', {'sha256': k.lmv.sha(whole), 'out': str(whole), 'master': k.lmv.sha(k.project / 'final.mov')})
    line = lambda said, name: next(x for x in said.splitlines() if name in x)
    said = k.next()
    assert '再跑一次' in line(said, whole.name) and '再跑一次' not in line(said, half.name), said
    k.ai(k.sheet_text)  # the card of the film once more: he may change his mind on it
    k.reply('2')
    assert k.said('master') == 'no'
    said = k.next()
    assert '不算' in line(said, whole.name) and '不用问他' in line(said, whole.name) and '再跑一次' not in line(said, whole.name), said
    import clean
    left = {c['name']: c['reason'] for c in clean.build_cleanup_plan(k.root)['candidates'] if c['category'] == '断电留下的'}
    assert left.keys() == {half.name, whole.name} and '没点头' in left[whole.name], left
    # a newer film is agreed to: the file of the old one is still that of the old one
    k.yes('cut', '--file', k.edit('cut2.mp4'))
    k.yes('fx', '--file', k.edit('fx2.mp4'))
    k.edit('final2.mov', kind='master')
    k.yes('master', '--file', 'final2.mov')
    said = k.next()
    assert '再跑一次' not in line(said, whole.name), said
    with _delivery(k):
        assert '换一个 --out 名字' in _deliver(k, whole.name, master='final2.mov')[1]
    with swapped(job_proc, is_pid_alive=lambda pid: True):
        assert half.name not in k.next(), '还在出的文件不能说成断掉的'


@attack('finish 10: the lettering brought down from 192 frames a second after he said stop')
def bringing_a_layer_down_hears_him(k):
    import mg
    _whole(k, 'S01')
    source, out = k.project / 'graphics/fast.mov', k.project / 'graphics/slow.mov'
    source.parent.mkdir(exist_ok=True)
    source.write_bytes(b'192')
    k.state_db.register_artifact(k.project, path=str(source), kind='graphics_mov', sha256=k.lmv.sha(source), recorded_by='mg.py', metadata={'release_ok': '可', 'role': 'production'})

    def down(_src, dst, **_k):
        Path(dst).write_bytes(b'24')
        k.user('停')
        return Path(dst)
    with swapped(mg, downsample_192_to_24_half_shutter=down):
        code, said = k.run('mg', '--downsample-192', source, '--out', out)
    assert code and '停' in said and k.state_db.get_artifact(k.project, k.lmv.sha(out)) is None, said
    code, said = k.run('mg', '--downsample-192', source, '--out', k.project / 'graphics/other.mov')
    assert code and '停' in said, said


@attack('public 12: --project on a command that is about files only')
def every_command_takes_the_name_of_the_film(k):
    k.film(shots=('S01',))
    second_film(k)
    (k.project / 'plan/song.json').write_text(json.dumps({'cues': [{'id': 'L1', 'start': 0.5, 'end': 2.0, 'ko': '오늘 빛', 'zh': '我是光'}]}, ensure_ascii=False), 'utf-8')
    for more in (('--project', 'RT'), ('--project=RT',)):
        code, said = k.typed('subs', '--generate', str(k.project / 'plan/song.json'), '--out-dir', str(k.project / 'subs'), '--formats', 'srt', *more)
        assert code == 0, said


# ---------------------------------------------------------------- the last round: what a review found in the repairs themselves

@attack('review film 0: any transition crashed the renderer after it had drawn everything')
def every_transition_reaches_the_end(k):
    with _real(k) as post:
        _whole(k)
        clips = lambda way: [{**c, 'transition_out': {'type': way if n == 0 else 'cut', **({'frames': 4} if n == 0 else {})}} for n, c in enumerate(json.loads((k.project / 'edit.json').read_text('utf-8'))['clips'])]
        _edit_list(k)
        for way in ('whip', 'cross_zoom', 'film_burn', 'flash_white', 'dip_to_black'):  # no dissolve between two mouths that sing
            _edit_list(k)
            _edit_list(k, clips=clips(way))
            _render(k, f'{way}.mov')
        k.yes('cut', '--file', f'{way}.mov')
        k.yes('fx', '--file', _render(k, 'fx.mov'))
        _render(k, 'final.mov', 'final')


@attack('review film 2: black that is meant, and black that is not')
def black_is_meant_or_named(k):
    import cuts
    with _real(k):
        _whole(k)
        _edit_list(k)
        edit = json.loads((k.project / 'edit.json').read_text('utf-8'))
        dip = [{**edit['clips'][0], 'transition_out': {'type': 'dip_to_black', 'frames': 6}}, edit['clips'][1]]
        long = 2 * FRAMES + 12
        _edit_list(k, clips=dip, total_frames=long, tail_frames=12)
        assert k.fm.black_on_purpose(json.loads((k.project / 'edit.json').read_text('utf-8'))) == {*range(FRAMES - 3, FRAMES + 3), *range(long - 12, long)}
        with swapped(cuts, stream=lambda path, kind: {'width': 128, 'height': 72, 'nb_frames': '107'} if kind == 'video' else {'sample_rate': 48000, 'channels': 2, 'duration_ts': 2 * FRAMES * 2000}):
            code, said = k.typed('cuts', '--edit', str(k.project / 'edit.json'), '--project', 'RT')
        assert '对齐' not in said and '铺满' not in said, said
        k.yes('cut', '--file', _render(k, 'cut.mov'))
        k.yes('fx', '--file', _render(k, 'fx.mov'))
        _render(k, 'final.mov', 'final')
        night = k.project / 'night.png'
        import numpy as np
        import post
        post.cv2.imencode('.png', np.full((72, 128, 4), (0, 0, 0, 255), np.uint8))[1].tofile(night)
        sha = k.lmv.sha(night)
        k.state_db.register_artifact(k.project, path=str(night), kind='layer', sha256=sha, recorded_by='mg.py', metadata={'release_ok': '可', 'role': 'production'})
        _edit_list(k, layers=[_layer(night, sha, out_frame=FRAMES + 24, stage='composite')])
        _render(k, 'dark.mov')
        said = k.no('show', 'cut', '--file', 'dark.mov', because='全黑')
        assert 'S02' in said and '4.5 到 5.0 秒' in said and 'dip_to_black' in said, said
        assert '空着，才往下走' not in k.next()


@attack('review film 3: a cut of half the song, shown as the whole')
def a_cut_that_does_not_reach_the_end(k):
    with _real(k):
        _whole(k)
        _edit_list(k)
        edit = json.loads((k.project / 'edit.json').read_text('utf-8'))
        _edit_list(k, clips=edit['clips'][:1])
        _render(k, 'half.mov')
        said = k.no('show', 'cut', '--file', 'half.mov', because='没铺满')
        assert '3.5 到 7.0 秒' in said, said


@attack('review film 5: one fingerprint for a stretch of a sequence, wherever it is checked')
def a_sequence_has_one_fingerprint(k):
    import cuts
    import post
    k.film(shots=('S01',), sheets=False)
    folder = k.project / 'beam'
    folder.mkdir()
    for n in range(1, 25):
        (folder / f'beam_{n:04d}.png').write_bytes(_png(9, str(n)))
    pattern = folder / 'beam_####.png'
    part = post.compute_asset_or_sequence_sha256(pattern, start_frame=7, frames=12)
    assert cuts._verify_path_or_sequence_sha256(str(pattern), part, k.project, '层', 7, 12).name == 'beam_0007.png'
    refused(lambda: cuts._verify_path_or_sequence_sha256(str(pattern), part, k.project, '层', 8, 12), because='对不上')


@attack('review film 6: the clean-up list and the files a film names')
def the_clean_up_list_spares_what_the_tables_name(k):
    import clean
    k.film(shots=('S01',))
    for name in ('BodyPick', 'Beam', 'Depth', 'Loose', 'Sheet'):
        folder = k.fm.JOBS / name
        folder.mkdir(parents=True)
        (folder / 'run.json').write_text('{}', 'utf-8')
        (folder / 'a_0001.png').write_bytes(_png(9, name))
    refs = json.loads((k.project / 'refs.json').read_text('utf-8'))
    (k.project / 'refs.json').write_text(json.dumps({**refs, 'extra': {'path': 'var/jobs/BodyPick/a_0001.png'}}, ensure_ascii=False), 'utf-8')
    (k.project / 'edit.json').write_text(json.dumps({'layers': [{'file': 'var/jobs/Beam/a_####.png', 'matte': None}]}), 'utf-8')
    k.state_db.register_artifact(k.project, path=str(k.fm.JOBS / 'Depth/a_0001.png'), kind='layer', sha256=k.lmv.sha(k.fm.JOBS / 'Depth/a_0001.png'), recorded_by='kit')
    k.edit_shot('S01', lambda shot: shot['shoot'].update(control={'kind': 'depth', 'file': str(k.fm.JOBS / 'Sheet/a_0001.png')}))
    plan = clean.build_cleanup_plan(k.root, min_age_days=0)
    listed = {c['name'] for c in plan['candidates']}
    assert 'Loose' in listed and not {'BodyPick', 'Beam', 'Depth', 'Sheet'} & listed, listed


@attack('review pages 2: a film he agreed to is forgotten beside another one')
def an_agreed_film_still_waits_for_its_delivery(k):
    _whole(k, 'S01')
    _agreed(k)
    k.yes('master', '--file', 'final.mov')
    assert k.project in k.flow.at_work()
    second_film(k)
    code, said = k.typed('next')
    assert 'RT' in said and 'OTHER' in said, said
    code, said = k.typed('deliver', '--check', str(k.project / 'final.mov'), '--project', 'NO_SUCH_FILM', '--master-wav', str(k.project / 'master.wav'))
    assert code and 'NO_SUCH_FILM' in said and '账本' in said, said


@attack('review pages 3: the bare name of the film at every command')
def the_name_is_enough(k):
    import deliver
    import post
    k.film(shots=('S01',))
    seen = []
    for module, name in ((post, 'post'), (deliver, 'deliver')):
        with swapped(module, main=lambda argv: seen.append(argv) or 0):
            for given in (['--project', 'RT'], ['--project=RT'], ['--project', 'projects/RT'], ['--project', str(k.project)]):
                code, said = k.typed(name, '--out', 'x.mov', *given)
                assert code == 0 and seen[-1] == ['--out', 'x.mov', '--project', str(k.project)], (said, seen[-1:])
    for name in ('check', 'profiles'):
        assert 'unrecognized' not in k.typed(name, '--project', 'RT')[1], name


@attack('review pages 4: a clip cut by hand, shown as if it were the one the machine made')
def the_card_shows_the_file_in_the_ledger(k):
    k.film(shots=('S01',))
    k.passed('S01')
    (k.project / 'S01_cut.mp4').write_bytes(b'cut')
    said = k.no('show', 'clip', 'S01', '--file', 'S01_cut.mp4', '--notes', 'x.json', because='不读 --file')
    assert 'map' in said, said


@attack('review pages 5: a 3D job with words the program does not know, or without a scene')
def a_job_without_a_scene_is_no_job(k):
    from redteam_gear import blender
    k.film(shots=('S01',))
    with blender(k) as (job, launched):
        good = json.loads(job.read_text('utf-8'))
        for over, why in (({'blend_file': 'x.blend'}, 'blend_file'), ({'start': 1}, 'start'), ({'blend': None}, '方块'), ({'blend': 'var/none.blend'}, 'none.blend')):
            job.write_text(json.dumps({k_: v for k_, v in {**good, **over}.items() if v is not None}), 'utf-8')
            for more in ((), ('--plan',)):
                said = k.no('render3d', '--job', job, *more, because=why)
                assert not launched, said
    import render_shot
    shape = json.loads((Path(__file__).resolve().parents[1] / 'templates/blender.json').read_text('utf-8'))
    assert not set(shape) - render_shot.JOB_KEYS and render_shot.validate_job(shape, root=k.root).ok, render_shot.validate_job(shape, root=k.root)


@attack('review pages 6: the voice turned into the file that holds the song')
def the_voice_does_not_replace_the_song(k):
    import beats
    k.film(shots=('S01',), sheets=False)
    song, voice, out = _wav(k.project / 'mix.wav', 100, 1), _wav(k.project / 'voice.wav', 90, 1), k.project / 'audio/work_master.wav'
    with swapped(beats, FFMPEG=BIN / 'ffmpeg.exe', FFPROBE=BIN / 'ffprobe.exe'):
        make = lambda path: k.typed('beats', 'work-master', str(path), '--out', str(out))
        assert make(song)[0] == 0
        kept = k.lmv.sha(out)
        code, said = make(voice)
        assert code and 'voice_48k_' in said and k.lmv.sha(out) == kept, said
        assert make(song)[0] == 0 and k.lmv.sha(out) == kept, '同一首歌再转一次，应该还是它'
        _wav(song, 120, 1)  # a new mix under the old name: the name it is told to take must be free
        code, said = make(song)
        free = said.split('--out ')[1].split()[0]
        assert code and Path(free) != out, said
        assert k.typed('beats', 'work-master', str(song), '--out', free)[0] == 0 and k.lmv.sha(out) == kept
        assert k.typed('beats', 'work-master', str(song), '--out', free)[0] == 0, '再跑一次也一样'
        assert not list(out.parent.glob('.*')), list(out.parent.glob('.*'))


@attack('review rights: words he never typed, a region he named, a reason that is no withdrawal')
def rights_rest_on_his_own_words(k):
    import rights
    with for_others(k):
        k.fresh('own words')
        _public(k)
        plan = k.project / 'plan/intent.json'
        good = plan.read_text('utf-8')
        told = json.loads(good)
        told['rights_confirmed']['master_recording'] = {'可公开': True, '他说的': '录音我买断了，随便用'}
        plan.write_text(json.dumps(told, ensure_ascii=False), 'utf-8')
        k.no('show', 'gpu', 'still', 'S01', because='买断')
        plan.write_text(good, 'utf-8')
        for lives, asked in ((None, True), (False, False)):
            (k.project / 'compliance.json').write_text(json.dumps({'region_ok': lives, 'ai_label': True}), 'utf-8')
            said = rights.for_you(rights.gaps(k.project))
            assert ('还没说' in said) is asked and '书面' in said, (lives, said)
        assert 'show song --file' in ''.join(g.you for g in rights.gaps(k.project)), rights.gaps(k.project)
        (k.project / 'compliance.json').write_text(_said_he(rights.SAY), 'utf-8')
        out = k.reply(f'{rights.SAY}，我再想想')
        assert f'自己打一句“{rights.SAY}”' in out, out
        k.reply(rights.SAY)
        assert not rights.gaps(k.project), rights.gaps(k.project)
    table = {'yes': ('按官方答复先发，等回信太久了', '按官方答复先发，别忘了写 AI 生成', '还是按官方答复先发吧', '人和电脑都在日本，按官方答复先发', '按官方答复先发。不行，第二段应该到 45 秒', '按官方答复先发，取消第二段'),
             'back': ('按官方答复先发就算了，再等等', '不按官方答复先发', '按官方答复先发，还是别了', '我不同意按官方答复先发', '我没说要按官方答复先发', '按官方答复先发，我改主意了', '按官方答复先发，先不公开'),
             'unsure': ('按官方答复先发，我再想想', '按官方答复先发有风险', '按官方答复先发，不行就撤下来'), '': ('要不要按官方答复先发', '按官方答复先发，要等多久', '按官方答复先发还是等回信', '可以')}
    for kind, texts in table.items():
        for text in texts:
            assert rights.heard(text)[0] == kind, (text, rights.heard(text))
    assert rights.heard('按官方答复先发。不行，第二段应该到 45 秒')[1] == '不行，第二段应该到 45 秒', '说段落的那一句也要听到'


@attack('review rights 5: the folder of a film gets another name')
def a_renamed_folder_is_the_same_film(k):
    k.film(shots=('S01',))
    number, moved = k.fm.number(k.project), k.root / 'projects/RT-new'
    k.project.rename(moved)
    k.state_db.init_project(moved, recorded_by='kit')
    assert k.fm.number(moved) == number
    assert len(k.fm.rows(moved, 'SELECT project_id FROM project_meta')) == 1


@attack('review 2 #1: a complaint about a set with the name of a tool')
def a_warehouse_is_a_place_in_the_film(k):
    k.rules('read')  # which of the two a sentence is about is for the reading AI; what each does to the film he agreed to is checked here
    _whole(k, 'S01')
    _agreed(k)
    card = k.yes('master', '--file', 'final.mov')
    k.user('把工具改一下，更新到最新')
    k.book('1=吩咐@全机')
    k.flow.need(k.project, 'master')
    k.user('仓库那场的字太小了')
    refused(lambda: k.flow.need(k.project, 'master'), because='还没处置')
    k.book(f'1=收回:{card}')
    refused(lambda: k.flow.need(k.project, 'master'), because='仓库')


@attack('review 2 #4: true words of his, older than the film')
def words_older_than_the_film(k):
    with for_others(k):
        k.fresh('older')
        _public(k)
        k.user('词是我写的，曲也是我写的，随便发', days_ago=3)
        plan = k.project / 'plan/intent.json'
        told = json.loads(plan.read_text('utf-8'))
        told['rights_confirmed']['composition_and_lyrics'] = {'可公开': True, '他说的': '词是我写的，曲也是我写的，随便发'}
        plan.write_text(json.dumps(told, ensure_ascii=False), 'utf-8')
        assert '更早说的、在别处说的，请他在这个对话里说一次' in k.no('show', 'gpu', 'still', 'S01', because='词曲')
        k.reply('词是我写的，曲也是我写的，随便发')
        k.yes('gpu', 'still', 'S01')


@attack('review 2 #5: the last shot runs on into the black')
def the_last_shot_ends_with_the_song(k):
    with _real(k):
        _whole(k)
        _edit_list(k)
        clips = json.loads((k.project / 'edit.json').read_text('utf-8'))['clips']
        clips[1].update(frames=FRAMES + 6, map=[[0, 14], [FRAMES + 5, 14 + FRAMES + 5]])
        _edit_list(k, clips=clips, total_frames=2 * FRAMES + 6, tail_frames=6)
        for mode in ('preview', 'final'):
            _no_render(k, 'long.mov', mode, '比歌长 6 帧')


@attack('replay 1: the first message of a film ends in 歌词： and a line of the song says 기다려')
def the_song_in_his_very_first_message(k):
    first = '给我这首歌做一支 MV。歌在 D:\\歌\\深夜站台.wav ，人声在同一个文件夹里，歌词：'
    k.film(shots=('S01',))
    k.yes('gpu', 'still', 'S01', '--each', 3)
    k.reply(f'{first}\n밤마다 하얀 창을 두드려\n오늘 아직 기다려\n막차가 떠나도')
    assert not k.film_now().halted() and any(k.film_now().spent(g) is None for g in k.film_now().grants), '歌词里的一句把显卡停了'
    k.rules('read')  # a line “停” at the end of a message is his order or the song's: the reading AI says which, and the GPU waits for that
    k.user('这首歌我改了歌词：\n停')
    assert '2 停' in k.next(), '一行“停”没有问他'
    k.no('still', 'S01', because='还没处置')
    k.book('1=吩咐', '2=不记')
    k.ok('still', 'S01')


@attack('play 1 again: an order right after his yes to the tools')
def the_tools_card_is_no_film(k):
    k.fresh('after')
    k.project, k.name = k.root / 'projects/RT', 'RT'
    k.project.mkdir(parents=True)
    k.write_song()
    (k.project / 'song.md').write_text('song：内容', 'utf-8')
    k.yes('who')
    k.yes('song', '--file', 'song.md')
    k.rules('read')
    changed, report = k.root / 'system/tools/shots.py', k.root / 'var/evals/last.json'
    kept = changed.read_bytes()
    tools = lambda: k.film_now(k.fm.HOUSE).last('tools')
    kinds = lambda home: [e['kind'] for e in k.film_now(home).entries]

    def offer(note: bytes) -> str:
        """Another version of the tools has passed its tests, and its card goes out in the conversation of the film."""
        changed.write_bytes(kept + note)
        report.write_text(json.dumps({'tests': {'主测试': '过'}, 'files': k.flow.tool_files()}, ensure_ascii=False), 'utf-8')
        return k.show('tools')
    try:
        card = offer(b'\n# another version\n')
        k.reply('1')
        assert tools().yes and tools().card.code == card
        k.user('创意你定')
        out = k.book('1=代办请求')
        assert '我记成（RT）' in out and kinds(k.project)[-1] == '代办请求' and '代办请求' not in kinds(k.fm.HOUSE), out
        assert not k.film_now().handed('idea'), '他还没在代办卡上点头'
        k.show('hand', '--steps', 'idea')
        k.reply('1')
        assert k.film_now().handed('idea')
        k.user('创意还是我来定')
        k.book('1=收回:代办')
        assert not k.film_now().handed('idea')
        card = offer(b'\n# a third version\n')
        k.user('可以，创意你定')  # the yes is for the card of the machine, the rest is about the film
        out = k.book('1=同意+代办请求')
        assert tools().yes and tools().card.code == card, out
        assert kinds(k.project)[-1] == '代办请求' and '代办请求' not in kinds(k.fm.HOUSE) and not k.film_now().handed('idea'), out
    finally:
        changed.write_bytes(kept)
        k.fresh('after the tools')  # before the lock is made new: `tools` keeps the machine's ledger for the tests that follow, and the opened rule is no part of that
        k.tools()


@attack('walk 3: a card goes out after his “停” and he answers it: the stop is over, what it took is not')
def a_look_ends_with_his_answer(k):
    k.film(shots=('S01', 'S02'))
    k.yes('gpu', 'still', 'S01', '--each', 3)
    k.reply('停')
    assert k.film_now().halted() == '停'
    k.show('drop', 'S02')
    assert k.film_now().halted() == '停', '做了张卡，就不算停了'
    k.reply('2')
    assert not k.film_now().halted(), '他看完也回了，还停着'
    k.no('still', 'S01', because='停')
    k.shoot('S01')
