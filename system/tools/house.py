"""The machine's own ledger: what holds for every film and belongs to none.

It lies in var\\house and is a ledger like a film's, without shots. In it: his yes to the tools, the rules he may open,
his yes to a list of things to download, move or delete, and words of his that were about no film.
"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import re
import secrets

import film as fm
from film import Film, Stop, digest, note, now, rows, sha, stop_unless
import state_db
import words

HOUSE = fm.HOUSE
NAME = '全机'

# The rules he may open. `line`: word for word as it was put to him first; it stands on the page of the card, with what it loosens. `ask`: the same in plain
# words, what comes of either answer; that is what he reads in the conversation, and “你” in it is always he himself.
RULES = {
    'read': {
        'line': '读话：我回卡的话，由对话里的 AI 读懂、指给程序看是哪一句，程序到对话记录里核实这句是我打的，再把“我记成：……”回给我，我说不对就作废。没通过读话测试的那一端，我回编号。',
        'loosens': '放宽的是以前技能里的一条：“用户的话只由程序读和记”。',
        'ask': '以后你照平常那样说话就行，不用回编号：AI 读懂你的话，指给程序看是哪一句，程序到对话记录里核实是你打的，再把“我记成：……”转给你，你说不对就作废。'
               '只有考过读话测试的 AI 能这样读，没考过的照旧只认编号。不认：每张卡都要回编号或者选项原文，别的话一句不记。',
        'yes': '读话那一行你认了：过了读话测试的那一端，由 AI 读你的话，程序核出处',
        'no': '读话那一行你不认：只收编号和选项原文',
    },
    'hand': {
        'line': '代办：我说了“交给你做到成片”的那部片子，只问我三次：开工前的代办卡（范围和显卡预算）、第一张定妆像不像她、成片能不能交。别的你定。没说这句的片子照旧每步问我。',
        'loosens': '放宽的是技能流程里的一条：“⑤⑥和显卡额度永远要用户自己说”。',
        'ask': '以后你说了“交给你做到成片”的那部片子，只问你三次：开工前的代办卡（交哪几步、显卡预算多少）、第一张定妆像不像她、成片能不能交；中间的定妆、视频和预算里的显卡都由 AI 定。'
               '没说这句的片子照旧每步问你。不认：定妆、视频和显卡每次都问你，能交给 AI 定的只有①②③④⑦⑧。',
        'yes': '代办那一行你认了：你在代办卡上点过头的片子，定妆、视频和预算内的显卡由我定，第一张定妆和成片还是你定',
        'no': '代办那一行你不认：定妆、视频和显卡额度照旧每次问你',
    },
    'untested': {
        'line': '不先测：工具改了不用先跑全套自测，读我话的 AI 不用先考试，写明没测就能用，问题在用的时候复盘。成片能不能交，下载、搬、删，我点头照旧回编号。',
        'loosens': '放宽的是两条：技能第 21 条“改完跑 evals，全过了再 show tools”，和读话那一行的“没通过读话测试的那一端，我回编号”。',
        'ask': '以后改了工具不先跑一个多小时的自测，卡上写明没测，你点头就用；没考过的 AI 也照你平常的话记账，记错了你说一声就作废。成片能不能交，下载、搬、删，点头照旧要你回编号。'
               '不认：改了工具先跑完自测才给你看，没考过的 AI 只认编号。',
        'yes': '不先测那一行你认了：工具写明没测就能给你点头，没考过的 AI 也照你平常的话记，问题在用的时候复盘',
        'no': '不先测那一行你不认：改了工具先跑完自测，没考过的 AI 只认编号',
    },
}
TESTED, UNTESTED = '只有考过读话测试的 AI 能这样读，没考过的照旧只认编号。', '你认过不先测，所以没考过的 AI 也这样读。'  # what the card about reading says of the test


def open_house() -> Path:
    """The ledger, made on first use. Made anew after it was lost, it counts from where the films do: he may have called a stop that nobody has read yet."""
    if bad := fm.damaged(HOUSE):
        raise Stop(f'全机的账 var\\house\\state.db {bad}（不是哪部片子的账本）。先别删别重建：告诉他，从备份拿回来。'
                   '没有备份，就把 var\\house 改个名字放在一边再跑 next：程序新开一本，规矩和工具要他重新点头')
    if state_db.get_project_meta(HOUSE) is None:
        HOUSE.mkdir(parents=True, exist_ok=True)
        state_db.init_project(HOUSE, recorded_by='house.py')
    if not fm.number(HOUSE):
        with state_db.transaction(HOUSE):
            note(HOUSE, 'film', secrets.token_hex(16))
            begun = [r['recorded_utc'] for p in fm.films() for r in rows(p, "SELECT recorded_utc FROM policy WHERE key IN ('era9','opened') ORDER BY key='opened', id LIMIT 1")]
            note(HOUSE, 'opened', min([now(), *begun], key=words.utc))
            note(HOUSE, 'home', str(HOUSE.resolve()))
        _stops_again()
    return HOUSE


def _stops_again() -> None:
    """The ledger before this one was lost. “都停” stands in it for every film, and the film it was said in has it too: it is copied from there."""
    for p in fm.films():
        said = Film(p).said
        for e in rows(p, "SELECT e.*, w.client, w.session, w.uuid, w.source, w.said_utc, w.text, w.question FROM entries e JOIN user_words w ON w.id=e.word_id WHERE e.kind='停'"):
            if json.loads(e['detail_json']).get('scope') != '全部' or rows(HOUSE, 'SELECT 1 FROM user_words WHERE uuid=? AND said_utc=?', e['uuid'], e['said_utc']):
                continue
            with state_db.transaction(HOUSE):
                word = fm.put(HOUSE, 'user_words', **{k: e[k] for k in ('client', 'session', 'uuid', 'source', 'said_utc', 'text', 'question')}, recorded_utc=now())
                fm.put(HOUSE, 'entries', word_id=word, detail_json=fm.dumps({'scope': '全部', 'from': p.name}), recorded_utc=now(),
                       **{k: e[k] for k in ('kind', 'first', 'last', 'quote', 'card_id', 'card_sha', 'shot', 'by', 'reader', 'row_sha256', 'token')})
                fm.put(HOUSE, 'heard', word_id=word, result='booked', detail_json=fm.dumps({'by': e['by']}), recorded_utc=now())
                if said[e['word_id']] != words.utc(e['said_utc']):  # that hour has been put right since
                    note(HOUSE, 'moved', {str(word): said[e['word_id']].isoformat()})


def is_house(project: Path) -> bool:
    return fm.same(project, HOUSE)


def label(project: Path) -> str:
    """What a ledger is called in front of him."""
    return NAME if is_house(project) else project.name


# ---------------------------------------------------------------- its cards

def show_rules(name: str) -> str:
    """One card opens a rule and closes it: put before him again while the rule is open, its “不认” is how he takes his yes back."""
    import cards
    stop_unless(name in RULES, f'写成 LMV.cmd show rules {"|".join(RULES)}')
    rule, is_open = RULES[name], fm.rule(name)
    ask = rule['ask'].replace(TESTED, UNTESTED) if fm.rule('untested') else rule['ask']
    question = ('你认过这一行，现在就是照它办的。' if is_open else '') + ask + ('还认吗？' if is_open else '认吗？')
    lines = [question, '', f'原来那一行：{rule["line"]}', rule['loosens'], '', '认了以后随时可以改：说一声，再给你这张卡，回 2 就关。']
    return cards._make(Film(open_house()), 'rules', [], {'key': digest(name, rule['line'], is_open), 'rule': name, 'line': rule['line']}, question, cards._page('rules', lines))


def unasked(name: str) -> bool:
    """He has never been shown this rule. He cannot know that it is there."""
    return not fm.rule(name) and not (state_db.has_table(HOUSE, 'cards') and any(c.kind == 'rules' and c.payload['rule'] == name for c in Film(HOUSE).cards))


def offer() -> str:
    """Said by `next` until the card about reading has been made: by now a model may read him, and he still answers with numbers."""
    import book
    ready = any(r.get('fingerprint') == book.fingerprint() for r in book.readers())
    return '他还没看过读话那条规矩：认了以后他照平常那样说话就行，不用回编号。手上没有卡等他回的时候给他看：LMV.cmd show rules read' if ready and unasked('read') else ''


def show_tools(everything: bool = False) -> str:
    """The tools may only be used once he agreed to this very version, and he is asked once every test passed. Who may read his words is part of what he agrees to.
    When he has opened the rule `untested`, the card comes without the tests and says so. With `everything` one card opens the tools and every rule: he asked for that in one sentence."""
    import book
    import cards
    import flow
    film, report = Film(open_house()), fm.ROOT / 'var' / 'evals' / 'last.json'
    done = fm.recall(report)
    files = flow.tool_files()
    tests = done['tests'] if done.get('files') == files else {}
    bad = [k for k, v in tests.items() if v != '过']
    if not (everything or fm.rule('untested')):
        stop_unless(tests, '测试是对别的版本跑的，或者还没跑：LMV.cmd evals')
        stop_unless(not bad, f'测试没全过：{"、".join(bad)}')
    tested = f'自测没全过（{"、".join(bad)}）' if bad else '测试全过了' if tests else '这一版没跑完全套自测'
    old = fm.recall(flow.lock_file()).get('files', {})
    changed = sorted(k for k in files.keys() | old.keys() if files.get(k) != old.get(k))
    names = [f'{r.get("client")}/{r.get("model")}' for r in book.on_file() if r.get('fingerprint') == book.fingerprint()]
    reads = f'能读懂你说话的 AI（读话测试过了）：{"、".join(names)}' if names else '还没有哪个 AI 过了读话测试，' + ('没考过的也照你平常的话记' if everything or fm.rule('untested') and fm.rule('read') else '照旧只认编号')
    question = f'工具换了 {len(changed)} 个文件，{tested}。{reads + "。" if "system/config/readers.json" in changed else ""}以后出图出视频就用这一版，可以吗？'
    tests = tests or {'全套自测': '没跑完'}
    payload = {'key': digest(files), 'bind': {'': {'key': digest(files), 'files': {}}}, 'files': files, 'tests': tests}
    opened = []
    if everything:
        question = ('9.0 全放开：显卡这就能用，不等自测；你照平常那样说话就行，没考过的 AI 也照着记，记错了你说一声就作废；你说了“交给你做到成片”的片子，定妆、视频和显卡预算也能写进代办卡交出去。'
                    '成片能不能交，下载、搬、删，点头照旧要你回编号。可以吗？')
        payload |= {'key': digest(files, 'open'), 'opens': list(RULES)}
        opened = ['一起放开的规矩：', *[f'- {r["line"]}{r["loosens"]}' for r in RULES.values()], '', '放开以后随时能关：关一条，LMV.cmd show rules 那一条，你回 2；全关，再给你一张这样的卡，你回 2。', '']
    return cards._make(film, 'tools', [], payload, question, cards._page('tools', [question, '', reads, '', *opened, '测试：', *[f'- {k}：{v}' for k, v in tests.items()], '', '换过的文件：', *[f'- {c}' for c in changed]]))


_ITEM = re.compile(r'^\s*[-*]\s*(下载|搬|删|换模型)\s*[:：]?\s*(.+?)\s*$')


def show_list(file: Path) -> str:
    """A list of things to download, move or delete, or of a production model to change. Nothing on it is touched before his yes, and the yes holds for
    exactly these lines: a list that was changed afterwards has no yes."""
    import cards
    file = file if file.is_absolute() else fm.ROOT / file
    stop_unless(file.is_file() and file.resolve().is_relative_to(fm.ROOT.resolve()), '清单要是 <LMV> 里的一个文件，每行写成“- 删：路径”“- 搬：从 → 到”“- 下载：地址，多大，放哪”“- 换模型：哪个换哪个”')
    text = file.read_text('utf-8-sig')
    items = [{'do': m[1], 'what': words.scrub(m[2])} for line in text.splitlines() if (m := _ITEM.match(line))]
    stop_unless(not (wild := next((i['what'] for i in items if i['do'] in ('删', '搬') and re.search(r'[*?]', i['what'])), '')), f'删和搬不收通配符（{wild}）：每一个路径单独写一行，他才看得见动的是哪些')
    stop_unless(items, '清单里没有一行是“- 删：…”“- 搬：…”“- 下载：…”“- 换模型：…”')
    last = _last_word(file)
    if last and last.yes and fm.content(file) == last.card.payload['key'] and _carried_out(last):
        return f'{file.name} 这张清单做完了：要删、要搬的都已经不在原处。以后又有要动的，换个文件名再列清单问他'
    why = _over(last) if last and last.yes else ''
    if last and last.yes and not why:
        import book
        import flow
        stop_unless(not (deaf := book.shut()), f'{flow._shut(deaf)}。清单也先不动' if deaf else '')
        stop_unless(not (left := [p['handle'] for home in book._ledgers() for p in book.pending(home)]), f'他点头以后又说了话，还没处置（{"、".join(left[:3])}）：先跑 LMV.cmd next，照它说的记，再来问这张清单')
        return f'{file.name} 这张清单他点过头了，清单和上面的东西到现在都没变：照它做，只动这 {len(items)} 项。' + (
            f'做完跑 LMV.cmd show list --file "{file}" --done 记一声' if any(i['do'] in ('下载', '换模型') for i in items) else '做完就不用再问')
    stop_unless(len(items) == sum(bool(line.strip()) and not line.lstrip().startswith('#') for line in text.splitlines()), '清单里有的行看不出是下载、搬、删还是换模型。每行一件事，照格式写；说明写在 # 后面')
    film = Film(open_house())
    count = {d: sum(i['do'] == d for i in items) for d in ('下载', '搬', '删', '换模型')}
    said = '、'.join(f'{d} {n} 项' for d, n in count.items() if n)
    named = '；'.join(f'{i["do"]} {i["what"]}' for i in items[:6])
    question = (f'这张清单你点过头。{why}，所以再问一次。' if why else '') + f'清单上一共 {len(items)} 项（{said}）：{named}{"；别的在下面那个文件里" if len(items) > 6 else ""}。照这张清单做，可以吗？'
    key = fm.content(file)
    payload = {'key': key, 'file': str(file), 'lines': items, 'there': _there(text), 'shas': [sha(file)], 'bind': {'': {'key': key, 'files': {str(file): key}}}}  # not `items`: those are the candidates of a result card
    return cards._make(film, 'list', [], payload, question, cards._page('list', [question, '', *[f'- {i["do"]}：{i["what"]}' for i in items], '', '删掉的找不回来。只动这张清单上的，多一样都不动。']))


def done(file: Path) -> str:
    """The AI says that all on this list is done. It ends his yes and gives nothing: what was to be deleted or moved the program sees for itself, what was to be fetched
    it cannot. If he has said anything in between, he hears that it was done all the same."""
    file = file if file.is_absolute() else fm.ROOT / file
    last = _last_word(file) if file.is_file() else None
    stop_unless(last and last.yes and fm.content(file) == last.card.payload['key'], f'{file.name}：{"他点头以后清单改过" if last and last.yes else "他没有对它点过头"}。没有他的点头，就没有什么好记做完的')
    stop_unless(not (left := [p for p in _places(file.read_text('utf-8-sig')) if p]), f'还没做完：{"、".join(map(str, left[:3]))} 还在原处')
    late = _over(last)
    note(open_house(), 'list-done', str(last.id))
    return f'{file.name} 记成做完了。以后又有要动的，再列清单问他' + (f'\n转给他：{file.name} 这张清单做完了（{late}）' if late else '')


OWN = ('state.db', 'state.db-wal', 'state.db-shm', 'state.db-journal', 'STATE.md')  # written by the program itself whenever he answers


def _weigh(place: Path) -> list[int]:
    """How many files lie there, how big they are together, when the newest was changed. A film's own books are left out: what he said in it since is looked up in them."""
    stats = [place.stat()] if place.is_file() else [os.stat(os.path.join(top, name), follow_symlinks=False) for top, _, names in os.walk(place) for name in names if name not in OWN]
    return [len(stats), sum(s.st_size for s in stats), int(max((s.st_mtime for s in stats), default=0))]


def _places(text: str) -> list[Path | None]:
    """For every line of the list: the place it deletes or moves. None: nothing lies there now, or the line names no place on a disk."""
    out: list[Path | None] = []
    for m in filter(None, map(_ITEM.match, text.splitlines())):
        what, found = re.split(r'\s*(?:→|⇒|->)\s*|\s+到\s+', m[2])[0], None
        for name in filter(None, (n.strip(' `"“”\'') for n in (what, re.split('[（(，,；;]', what)[0]))) if m[1] in ('删', '搬') else ():
            try:
                place = fm.ROOT / name  # an absolute path stays what it is
                found = found or (place if place.exists() and not fm.ROOT.resolve().is_relative_to(place.resolve()) else None)
            except OSError:  # no name a disk could have
                continue
        out.append(found)
    return out


def _there(text: str) -> list[list[int] | None]:
    """What lies at those places. His yes is about what he saw there."""
    return [_weigh(p) if p else None for p in _places(text)]


def _last_word(file: Path):
    """His last answer to this list."""
    if not (HOUSE / 'state.db').is_file():
        return None
    return next((a for a in reversed(Film(HOUSE).answers) if a.card.kind == 'list' and Path(a.card.payload['file']).resolve() == file.resolve()), None)


def _over(yes, look: bool = True) -> str:
    """Why his yes to a list holds no longer; '' while it does. What is deleted cannot be brought back: whatever he has said since and nobody could book may well have
    been about it. `look`: also at the places themselves, which takes its time where a hundred thousand files lie."""
    import book
    file, load = Path(yes.card.payload['file']), yes.card.payload
    if not file.is_file() or fm.content(file) != load['key']:
        return '后来清单改过了'
    asked = lambda a: {(i['do'], i['what']) for i in a.card.payload['lines']}
    if no := next((a for a in Film(HOUSE).answers if a.card.kind == 'list' and not a.yes and a.at > yes.at and asked(a) & asked(yes)), None):
        return f'后来同样的一项写在另一张清单（{no.card.code}）上，你回了不行'
    if said := book.stopped_since(yes.at):
        return f'后来你说了“{said}”'
    if said := book.unbooked_since(yes.at):
        return f'后来你说了“{said}”，那句没记上'
    if not look:
        return ''
    text, seen = file.read_text('utf-8-sig'), load.get('there')
    if seen is not None and any(now_ and now_ != then for now_, then in zip(_there(text), seen)):  # what has gone is what the list was for
        return '后来上面的东西和你点头时不一样了（多了或者改过）'
    for film in (p for p in fm.films() if any(place and p.resolve().is_relative_to(place.resolve()) for place in _places(text))):  # a film lies in there, and its books go with it
        if said := next((words.clean(e['quote'])[:40] for e in reversed(Film(film).entries) if e['at'] > yes.at), ''):
            return f'后来你又在 {film.name} 里说了“{said}”'
    return ''


def _carried_out(yes) -> bool:
    """All it asks for is to delete or move things that lay there when he said yes, and none of them is there any more; or the AI said so (`done`)."""
    if any(_places(Path(yes.card.payload['file']).read_text('utf-8-sig'))):
        return False
    return any(p['key'] == 'list-done' and p['value'] == str(yes.id) for p in Film(HOUSE).policy) or bool(seen := yes.card.payload.get('there')) and all(seen)


def listed(file: Path) -> bool:
    """He said yes to this very list, and nothing has changed since: not the list, not what lies at the places it names, and not his mind, as far as anybody can read what
    he typed. Asked right before anything on it is touched."""
    import book
    try:
        return bool((last := _last_word(file)) and last.yes and not book.shut() and not _over(last) and not _carried_out(last))
    except OSError:  # the list, or something it names, cannot be read now
        return False


def agreed_lists() -> list:
    """His yeses of the last day to lists that still hold and wait to be carried out: what a word of his may have been about. For telling him, quick; `listed` is what is asked before a deed."""
    if not (HOUSE / 'state.db').is_file():
        return []
    last, day = {Path(a.card.payload['file']).resolve(): a for a in Film(HOUSE).answers if a.card.kind == 'list'}, words.utc(now()) - datetime.timedelta(days=1)

    def stands(a) -> bool:
        try:
            return not _over(a, look=False) and not _carried_out(a)
        except OSError:  # another program holds the list: no reason to lose what he says now, and he may as well hear of it
            return True
    return [a for a in last.values() if a.yes and a.at > day and stands(a)]


# ---------------------------------------------------------------- the AI's own stop

def halt(why: str) -> str:
    """The AI ends the GPU job that is running. It is written down as the AI's doing: no grant is touched, and nothing of his is booked."""
    stop_unless(len(why.strip()) >= 4, '用 --why 写一句为什么停')
    note(open_house(), 'ai-halt', words.scrub(why.strip())[:200])
    return '正在跑的显卡活会在几秒内停下。这是你停的，不是他说的：额度没动，要接着出就再跑同一条命令'


def halted_since(begun: datetime.datetime) -> str:
    if not (HOUSE / 'state.db').is_file():
        return ''
    import words
    hit = [r for r in rows(HOUSE, "SELECT value, recorded_utc FROM policy WHERE key='ai-halt' ORDER BY id") if words.utc(r['recorded_utc']) > begun]
    return hit[-1]['value'] if hit else ''
