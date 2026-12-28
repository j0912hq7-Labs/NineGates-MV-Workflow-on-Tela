"""Handing a film over: the card on which he leaves steps and a GPU budget to the AI, what the AI decided on it, and how the two are told apart for ever.

Only his yes on a hand card makes anything the AI's to decide. What the AI decides is written to its own table with what it saw,
and never as an answer of his. The budget is spent by the program, shot by shot; the AI cannot widen it.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import film as fm
from film import GATES, NAMES, PICKED, Film, Stop, now, put, rows, stop_unless
import state_db
import words

HIS = ('master', 'hand', 'rules', 'tools', 'list', 'who', 'gpu', 'trial', 'carry', 'drop', 'fix')  # cards nobody may ever answer for him
STEP_NAMES = {'song': '①听歌', 'idea': '②创意', 'animatic': '③动态分镜', 'sheets': '④四张单和参考图', 'still': '⑤定妆', 'clip': '⑥视频', 'cut': '⑦粗剪', 'fx': '⑧图形特效'}


def _steps(text: str) -> list[str]:
    asked = [s.strip().lower() for s in text.replace('，', ',').split(',') if s.strip()]
    known = {**{k: k for k in STEP_NAMES}, **{str(GATES[k]): k for k in STEP_NAMES}, 'video': 'clip'}
    bad = [s for s in asked if s not in known]
    stop_unless(asked and not bad, f'--steps 写交给你的几步，逗号分开：{"、".join(STEP_NAMES)}（或者 1 到 8）' + (f'。不认识：{"、".join(bad)}' if bad else ''))
    return [k for k in STEP_NAMES if k in {known[s] for s in asked}]


def show(project: Path, steps: str, shots: int, stills_each: int, clips_each: int, hours: float) -> str:
    """The hand card: which film, which steps, how much GPU, and the three things that stay his."""
    import cards
    film, want = Film(project), _steps(steps)
    cards.asked_who(film)
    opened = fm.rule('hand')
    gpu = [k for k in want if k in ('still', 'clip')]
    stop_unless(opened or not gpu, '定妆和视频现在不能代办：他还没认代办那一行（LMV.cmd show rules hand）。没认以前能交的只有①②③④⑦⑧')
    stop_unless(opened or not (shots or stills_each or clips_each or hours), '他没认代办那一行，代办卡上不能带显卡预算：出图出视频照旧每次用额度卡问他')
    if gpu:
        stop_unless(1 <= shots <= 64 and 0 < hours <= 48, '写明显卡预算：--shots 几镜（1 到 64）、--hours 大约几小时（最多 48）')
        stop_unless('still' not in gpu or 3 <= stills_each <= 12, '--stills-each：每镜最多几张定妆，3 到 12')
        stop_unless('clip' not in gpu or 1 <= clips_each <= 12, '--clips-each：每镜最多几条视频，1 到 12')
    budget = {'shots': shots if gpu else 0, 'stills_each': stills_each if 'still' in gpu else 0, 'clips_each': clips_each if 'clip' in gpu else 0, 'hours': hours if gpu else 0}
    names = '、'.join(STEP_NAMES[k] for k in want)
    if gpu:
        parts = [f'每镜最多 {budget["stills_each"]} 张定妆' if budget['stills_each'] else '', f'每镜最多 {budget["clips_each"]} 条视频' if budget['clips_each'] else '']
        money = f'显卡预算：{budget["shots"]} 镜，{"、".join(p for p in parts if p)}，大约 {budget["hours"]:g} 小时，用完就停下来问你。'
        kept = f'只问你三次：这张卡、{"接下来" if any(film.pick("still", s) for s in film.shots) else "全片"}第一张定妆像不像她、成片能不能交。'
    else:
        money, kept = '出图、出视频照旧每次问你。', '我定的每一步都做成卡发给你看，你觉得不对随时说；成片能不能交还是你定。'
    question = f'{project.name} 这部片子，{names}交给我定。{money}{kept}可以吗？'
    page = [question, '', f'交给我的：{names}', money, kept, '', '我定的每一步都发给你看，不用你回；你哪天说一句不行，那一步和靠它做的就作废，我重做。',
            '你说停，或者说收回，代办就到头；我定过的每一步都记着“AI 定的”和我看到了什么。']
    steps_all = [*want, *(['refs'] if 'sheets' in want else []), *(['sample'] if 'clip' in want else [])]
    return cards._make(film, 'hand', [], {'key': [steps_all, budget], 'steps': steps_all, 'budget': budget}, question, cards._page('hand', page))


OVER = '代办到此为止。我定过的那几步照旧，往后每一步照常问你'


def agreed(project: Path, card: fm.Card, word: int) -> str:
    """What his yes on the hand card means, in one line for the receipt."""
    budget = card.payload['budget']
    names = '、'.join(STEP_NAMES[k] for k in card.payload['steps'] if k in STEP_NAMES)
    money = f'，显卡预算 {budget["shots"]} 镜、大约 {budget["hours"]:g} 小时' if budget['shots'] else '，出图出视频照旧每次问你'
    return f'这部片子的{names}交给我定{money}。你说停或者收回，代办就到头'


def decide(project: Path, code: str, shot: str, take: str, why: str) -> str:
    """The AI decides one step that he handed over. It is filed as the AI's doing, with what it looked at."""
    import cards
    import flow
    flow.hear(project)
    flow.sweep(project)
    film = Film(project)
    hand = film.hand
    stop_unless(hand or not film.agreed_hand, '代办先停着：他说起过收回，代办卡又发给他了。等他回了那张卡再定')
    stop_unless(hand, '没有他点过头的代办卡，这一步得他自己定。他说了要交给你，才 LMV.cmd show hand …')
    card = next((c for c in film.cards if c.code == code.upper().split('-')[0]), None)
    stop_unless(card and card.id not in film.void, f'没有 {code} 这张卡，或者它已经被新卡代替了')
    stop_unless(card.kind not in HIS, f'{NAMES[card.kind]}这张卡只有他自己能回，代办也不行')
    stop_unless(card.kind in hand['steps'], f'{NAMES[card.kind]}不在代办卡交给你的几步里（{"、".join(STEP_NAMES.get(k, NAMES[k]) for k in hand["steps"])}），要他自己定')
    slots = [shot.upper()] if shot else list(card.slots)
    stop_unless(all(s in card.slots for s in slots), f'{card.code} 上没有 {shot}')
    for s in slots:
        stop_unless(film.handed(card.kind, s), '第一张定妆要他自己看：像不像她只有他能定。把卡发给他' if card.kind == 'still' else f'{NAMES[card.kind]}现在不是交给你定的')
        stop_unless(film.on(card, s) is None, f'{card.code} {s} 已经定过了。要改，重新做卡')
    stop_unless(len(words.clean(why)) >= 8, '用 --why 写清你看到了什么、为什么这样定（至少一句完整的话）')
    take = take.strip()
    if card.kind in ('still', 'clip'):
        labels = [i['label'] for i in card.items]
        verdict, pick = ('none', '') if take.lower() in ('no', 'none', '都不要', '不行') else ('pick', take.upper())
        stop_unless(verdict == 'none' or pick in labels, f'--take 写选哪一个（{"、".join(labels)}），或者 none')
    else:
        stop_unless(take.lower() in ('yes', 'no'), '--take 写 yes 或者 no')
        verdict, pick = take.lower(), ''
    if verdict in ('yes', 'pick'):
        flow.unchanged(card, pick)
    quote = flow.film_text(project, hand['word'])
    with state_db.transaction(project):
        for s in slots:
            put(project, 'ai_decisions', card_id=card.id, shot=s, verdict=verdict, pick=pick, why=words.hide(words.clean(why))[:500], hand_id=hand['id'], recorded_utc=now())
            if verdict == 'yes':
                flow._after_step(project, film, card, flow.Reply(card.id, s, 'yes'), hand['word'], actor=state_db.AI_REVIEWER)
            elif verdict == 'pick':
                card.kind == 'clip' and cards.rests(film, s, card.item(pick))
                cards.adopt(project, card, card.item(pick), s, quote, hand['word'], actor=state_db.AI_REVIEWER, reason=words.hide(words.clean(why))[:120])
    flow.mirror(project)
    name = f'{card.code} {" ".join(slots).strip() or card.title}'
    told = '' if fm.rule('hand') or card.id in Film(project).seen else '。这张卡照样要发给他看：发了才算数'
    took = f'选 {pick}' if pick else {'yes': '可以', 'no': '不行', 'none': '都不要'}[verdict]
    return f'记下了，是你定的，不是他说的：{name} {took}{told}。下次跟他说话时带一句：{label_of(card, slots)}我定的是“{took}”，因为{words.hide(words.clean(why))[:120]}'


def label_of(card: fm.Card, slots: list[str]) -> str:
    return f'{" ".join(slots)} {NAMES[card.kind]}'.strip()


def pays(film: Film, what: str, shot: str) -> bool:
    """The budget on the hand card covers this shot, so he is not asked for a number."""
    return bool(film.hand) and PICKED[what] in film.hand['steps'] and not _short(film, what, shot)


def _short(film: Film, what: str, shot: str) -> str:
    """Why the budget of the hand card in force does not cover this shot; '' while it does. Shots, pictures and hours are all counted, from the first time he
    said yes to that card: saying it twice does not double anything."""
    budget, mine = film.hand['budget'], [g for g in film.grants if g.detail.get('hand') and g.card == film.hand['card'].id]
    each, ask = budget['stills_each' if what == 'still' else 'clips_each'], f'得问他：LMV.cmd show gpu {what} {shot}'
    if each < 1 or any(g.what == what and g.shot == shot for g in mine):
        return f'{shot} 在代办预算里的{"定妆" if what == "still" else "视频"}用完了（每镜最多 {each} 个）。再要出，{ask}'
    shots = sorted({g.shot for g in mine})
    if shot not in shots and len(shots) >= budget['shots']:
        return f'代办的预算是 {budget["shots"]} 镜，已经用在 {"、".join(shots)} 上。{shot} 超出预算，{ask}'
    used = _seconds(film.project, [g.id for g in mine])
    return f'代办的预算大约 {budget["hours"]:g} 小时，显卡已经用了 {used / 3600:.1f} 小时。超出预算，{ask}' if used >= budget['hours'] * 3600 else ''


def _seconds(project: Path, grants: list[int]) -> float:
    if not grants:
        return 0.0
    marks = ','.join('?' * len(grants))
    got = rows(project, f'SELECT s.started_utc, e.ended_utc FROM shoots s LEFT JOIN shoot_ends e ON e.shoot_id=s.id WHERE s.grant_id IN ({marks})', *grants)
    return sum(max(0.0, (words.utc(r['ended_utc'] or now()) - words.utc(r['started_utc'])).total_seconds()) for r in got)


def fund(project: Path, what: str, shot: str, repair: Any = None) -> None:
    """With a hand card in force the GPU is paid from its budget: one grant for a shot and a kind, written by the program at the moment it is needed.
    More shots, more pictures or more hours than the card says are refused here, whoever asks."""
    import flow
    if repair or what not in PICKED:
        return
    film = Film(project)
    hand = film.hand
    if hand is None or PICKED[what] not in hand['steps'] or film.usable(what, shot):
        return
    stop_unless(not (short := _short(film, what, shot)), short)
    each = hand['budget']['stills_each' if what == 'still' else 'clips_each']
    put(project, 'grants', what=what, origin='card', shot=shot, each_max=each, word_id=hand['word'], card_id=hand['card'].id, detail_json=fm.dumps({'hand': hand['id']}), recorded_utc=now())
    if flow.adopt(project, what, shot):
        fund(project, what, shot)  # an older ledger was put back, and the budget had paid for some already


def linked(conn: Any, row: Any, word_id: int | None, card_id: int | None) -> bool:
    """For the ledger's own check: an approval the AI filed is backed only by his yes on a hand card that covered that step,
    a decision row for that very card, and the file the card really carried."""
    if word_id is None or card_id is None:
        return False
    unsaid, struck = state_db.taken_back(conn.execute("SELECT * FROM policy WHERE key IN ('unsaid', 'struck');").fetchall())
    hands = [e for e in conn.execute("SELECT * FROM entries WHERE kind = '代办同意' AND word_id = ?;", (int(word_id),)).fetchall()
             if e['word_id'] not in unsaid and e['id'] not in struck.get('entries', ())]
    card = conn.execute('SELECT kind, payload_json FROM cards WHERE id = ?;', (int(card_id),)).fetchone()
    if not hands or card is None:
        return False
    about = '' if row['shot'] in (None, 'MASTER') else row['shot']
    sha = (row['output_sha256'] or '').strip().lower()
    payload = json.loads(card['payload_json'])
    for entry in hands:
        paper = conn.execute('SELECT kind, payload_json FROM cards WHERE id = ?;', (entry['card_id'],)).fetchone()
        if paper is None or paper['kind'] != 'hand' or card['kind'] not in json.loads(paper['payload_json'])['steps']:
            continue
        made = conn.execute('SELECT verdict, pick FROM ai_decisions WHERE card_id = ? AND shot = ? AND hand_id = ?;', (int(card_id), about, entry['id'])).fetchone()
        if made is None:
            continue
        if made['verdict'] == 'yes' and (not sha or sha in payload.get('shas', []) or any(sha == b.get('key') for b in payload.get('bind', {}).values())):
            return True
        if made['verdict'] == 'pick' and any(i['label'] == made['pick'] and (not sha or sha in i['shas']) for i in payload.get('items', [])):
            return True
    return False


def represented(state: Any, active: Any) -> bool:
    """For the ledger's own check of a still or clip the AI chose: it stands on an approval the AI filed for this very file, shot and version,
    and such an approval is in force only while `linked` backs it. That he has not watched it stays written down."""
    return any(a['kind'] == 'approval' and a.get('recorded_by') == state_db.AI_REVIEWER and a['output_sha256'] == state['file_sha256'] and a['shot'] == state['shot']
               and a['version'] == state['version'] and state_db._gate_num(str(a['gate'])) in (5, 6) for a in active)


# ---------------------------------------------------------------- what he agreed to before 9.0

def earlier(project: Path) -> tuple[list[dict], list[str]] | None:
    """The steps he had agreed to in this film before 9.0 whose files are still the same, and in words those that cannot be asked about, with the reason. None when the
    film was opened by 9.0. A still or a clip also needs what the engine and the measuring wrote down about it, and a clip its still: without that it cannot be taken
    into the books, and one such step would keep all others out."""
    import flow

    def lacks(a: fm.Said) -> str:
        if flow.altered(a.card, a.pick):
            return '文件后来改过'
        if a.card.kind not in ('still', 'clip'):
            return ''
        folder = fm.JOBS / next(i['job'] for i in a.card.items if i['label'] == a.pick)
        gone = next((n for n in ('result.json', 'qa.json', 'metrics.csv') if not (folder / n).is_file()), '')
        return f'{folder.name} 里少了 {gone}' if gone else '它的定妆没列上' if a.card.kind == 'clip' and not any((t['kind'], t['shot']) == ('still', a.shot) for t in steps) else ''

    era = next((json.loads(p['value']) for p in rows(project, "SELECT value FROM policy WHERE key='era9' ORDER BY id LIMIT 1")), None)
    if not era:
        return None
    old, film, steps, left = Film(project, old=True), Film(project), [], []
    for kind in ('song', 'idea', 'animatic', 'sheets', 'refs', 'still', 'clip', 'sample', 'cut', 'fx'):
        for s in (old.shots if kind in ('sheets', 'still', 'clip') else ['']):
            last = next((a for a in reversed(old.answers) if a.card.kind == kind and a.shot == s), None)
            if last and last.yes and last.id <= era.get('answers', 0) and last.id not in old.fallen and film.last(kind, s) is None:
                if why := lacks(last):
                    left.append(f'{s} {NAMES[kind]}（{why}）'.strip())
                    continue
                steps.append({'card': last.card.id, 'kind': kind, 'shot': s, 'verdict': last.verdict, 'pick': last.pick, 'said': words.clean(rows(project, 'SELECT text FROM user_words WHERE id=?', last.word)[0]['text'])[:60]})
    return steps, left


def how_much() -> str:
    """The rest of the command that makes a hand card, as far as the rule about it goes. He may never have heard of the rule: then the way to it is said here."""
    import house
    if fm.rule('hand'):
        return ' --shots 几镜 --stills-each 每镜几张 --clips-each 每镜几条 --hours 大约几小时'
    return '（现在只能交 ①②③④⑦⑧，不带显卡预算' + ('。定妆、视频和显卡也想交，先给他规矩卡：LMV.cmd show rules hand，他认了再做代办卡）' if house.unasked('hand') else '：定妆、视频和显卡那一条规矩他没认）')


def show_carry(project: Path) -> str:
    """One card for everything he had agreed to in this film before 9.0: does it still count? Nothing is carried over without his answer."""
    import cards
    film, found = Film(project), earlier(project)
    stop_unless(found is not None, '这部片子是 9.0 开的，没有以前点过的头要问')
    steps, left = found
    out = f'没列上的，要重做：{"、".join(left)}。' if left else ''
    stop_unless(steps, f'以前点过头、现在文件也没变的步骤，一步都没有。{out}从头做')
    lines = [f'- {(s["shot"] + " ") if s["shot"] else ""}{NAMES[s["kind"]]}{"：选的是 " + s["pick"] if s["pick"] else ""}（你当时说“{s["said"]}”）' for s in steps]
    named: dict[str, list[str]] = {}
    for s in steps:
        named.setdefault(NAMES[s['kind']], []).append(s['shot'])
    which = '、'.join(name if shots == [''] else f'{name}（{"、".join(shots)}）' for name, shots in named.items())
    question = f'{project.name} 在升级以前你点过头的 {len(steps)} 步：{which}。{out}现在还算数吗？'
    key = [[s['card'], s['shot'], s['verdict'], s['pick']] for s in steps]
    return cards._make(film, 'carry', [], {'key': key, 'steps': steps}, question, cards._page('carry', [question, '', *lines, '', '回可以：这几步照旧，接着往下做。回不行：这几步都当没定过，从头一步一步问你。']))


def carried(project: Path, card: fm.Card, reply: Any, word: int) -> str:
    """His yes puts each of those steps into the new books under this very word of his; his no leaves them out."""
    if reply.verdict != 'yes':
        return '以前点过的头都不算，从头一步一步问你'
    for s in card.payload['steps']:
        if not rows(project, 'SELECT 1 FROM answers WHERE card_id=? AND word_id=? AND shot=?', s['card'], word, s['shot']):
            put(project, 'answers', card_id=s['card'], word_id=word, shot=s['shot'], verdict=s['verdict'], pick=s['pick'], note='', recorded_utc=now())
    return f'以前点过头的 {len(card.payload["steps"])} 步照旧算数'
