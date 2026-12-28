"""Who will see the film, and what that takes.

A film for others needs more than his own yes: the makers of the models, of the song, of every picture she is known by and of all that is laid over the
picture must allow it, and the maker of the video model asks where he lives. This is the only list of it. The card of ①, `next`, the GPU, the cards of
⑦ ⑧ ⑨ and the delivery all ask here, and it is looked up each time as things are now.

Before 2026-12-23 there were two lists: the longer one came out when the film was finished. And a licence was remembered from the first render, so a song
whose owner had said no in between was delivered all the same.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import film as fm
import state_db
import words

SONG = {'词曲': 'composition_and_lyrics', '录音': 'master_recording'}
VAGUE = re.compile(r'不清楚|不知道|不确定|不明|未知|待[核查定确]|没写|没有写|无$|^网上|unknown|unclear|none|n/?a$|^[?？\-—]+$', re.I)
SAY = '按官方答复先发'
REGIONS = '欧盟、英国、韩国、美国'
OFFICE = 'https://platform.minimax.io/h3-license'
SHOW_SONG = 'LMV.cmd show song --file 段落文件'
PRIVATE = f'先只给自己看（LMV.cmd show who，他回 1，再 {SHOW_SONG}）'


@dataclass(frozen=True)
class Gap:
    him: str  # one sentence he can use
    you: str  # what the agent does about it
    never: bool = False  # it has been refused; the others are only open


def _models(keys: Iterable[str]) -> list[Gap]:
    import lmv
    used, out = {}, []
    for key in lmv._closed(dict.fromkeys(keys)):
        what = '出图' if key.startswith(('image', 'sd')) else '出视频' if key.startswith(('video', 'sound', 'text', 'tela', 'speed', 'up')) else '看脸'
        used.setdefault((lmv._lookup_asset_or_challenger(key).get('release_ok') == '不可', what), []).append(key)
    for (never, what), names in sorted(used.items(), reverse=True):
        out.append(Gap(f'{what}的模型写明了不准公开用' if never else f'{what}的模型能不能公开用，还没查清',
                       f'{"、".join(names)}：' + ('换成能公开用的才行，换模型先问他' if never else '查清许可，写进 registry.json 和 licenses.json'), never))
    return out


def _written(project: Path) -> dict[str, tuple[Any, str]]:
    """{词曲, 录音: (true, false or null, the words quoted for it)}, as they stand in intent.json."""
    told = fm.recall(project / 'plan' / 'intent.json').get('rights_confirmed')
    out = {}
    for name, key in SONG.items():
        row = told.get(key) if isinstance(told, Mapping) else None
        row = row if isinstance(row, Mapping) else {'他说的': row}
        quote = str(row.get('他说的') or '').strip()
        out[name] = (row.get('可公开'), '' if quote in ('待确认', '照他说的写') else quote)
    return out


def song_state(project: Path) -> list[Any]:
    """What ① rests on: may they be shown, yes, no or open. How his words are quoted is no part of it."""
    return [ok if isinstance(ok, bool) else None for ok, _ in _written(project).values()]


def _typed(project: Path, quote: str) -> bool:
    """Did he type this in a conversation of this film, from the day before the film was opened? Not what he said in others, and not a sentence that has
    answered a card: his “可以” to another question once stood here as his leave to show the song."""
    import flow
    if not quote or not (project / 'state.db').is_file():
        return False
    since, asked, homes = flow.opened(project) - flow.DAY, words.squash(quote), [h for h in [project, *(h for h in fm.films(project) if not fm.same(h, project)), fm.HOUSE] if state_db.has_table(h, 'entries')]
    mine = {r['session'] for r in fm.rows(project, 'SELECT DISTINCT session FROM user_words')}
    spent = {r['uuid'] for h in homes for r in fm.rows(h, 'SELECT w.uuid, e.quote FROM entries e JOIN user_words w ON w.id=e.word_id WHERE e.card_id IS NOT NULL') if asked in words.squash(r['quote'])}
    for home in homes:
        for row in reversed(fm.rows(home, 'SELECT * FROM user_words ORDER BY said_utc, id')):
            if words.utc(row['said_utc']) < since:
                break
            message = words.Message(row['client'], row['session'], row['uuid'], row['said_utc'], row['text'], row['question'])
            if row['session'] in mine and row['uuid'] not in spent and words.matches(quote, message) and words.verify(row['client'], row['source'], row['uuid'], row['text'], row['said_utc']) != '不在':
                return True
    # What he typed before there was any ledger, in the conversation in which the film was then opened, stands in none of them. The conversation still has it.
    key = (str(project), quote, since.isoformat(), len(mine))
    if key not in _LOOKED:
        try:
            _LOOKED[key] = any(m.session in mine and m.uuid not in spent and words.matches(quote, m) for m in words.messages(since, missed=[]))
        except OSError:
            _LOOKED[key] = False
    return _LOOKED[key]


_LOOKED: dict[tuple[str, str, str, int], bool] = {}


def _he_said(project: Path) -> dict[str, tuple[bool | None, str, str]]:
    """{词曲, 录音: (may it be shown, his words, words in the file that he never typed)}. Only a plain true with his own words opens it:
    “禁止公开” was once taken for a yes because no word in it was on the list of noes, and a sentence of the agent for one of his."""
    out = {}
    for name, (ok, quote) in _written(project).items():
        real = _typed(project, quote)
        out[name] = (False if ok is False else True if ok is True and real else None, quote if real else '', '' if real else quote)
    return out


def song(project: Path) -> str:
    """可, 不可 or 待核: the words, the music and the recording together."""
    got = [ok for ok, _, _ in _he_said(project).values()]
    return '不可' if False in got else '可' if all(got) else '待核'


def song_text(project: Path) -> str:
    """What he said about them, as the card of ① prints it."""
    return '；'.join(f'{name}{ {True: "能公开用", False: "不能公开用", None: "能不能公开用，还没定"}[ok]}' + (f'（你说的是“{said}”）' if said else '') for name, (ok, said, _) in _he_said(project).items())


def _song(project: Path) -> list[Gap]:
    return [Gap(f'{name}不能公开用' + (f'（你说的是“{said}”）' if said else '') if ok is False else f'{name}能不能公开用，你还没说定',
                (f'intent.json 里引的“{made_up}”，从这部片子开始的前一天到现在，他在这部片子的对话里没打过这句（回卡的话不算）：说过就一字不改抄他的原话；没说过，或者是更早说的、在别处说的，请他在这个对话里说一次，' if made_up else '问清楚，照他的话')
                + f'写进 plan\\intent.json 的 rights_confirmed，再 {SHOW_SONG}', ok is False)
            for name, (ok, said, made_up) in _he_said(project).items() if not ok]


def _pictures(project: Path) -> list[Gap]:
    import lmv
    table = project / 'refs.json'
    rows = fm.read_json(table, '参考图包').values() if table.is_file() else ()
    asked = [(Path(row['file']).name, lmv.licence(project, row['sha256'])[1]) for row in rows]
    out = []
    for never, words_ in ((True, '写明了不能公开用'), (False, '没写明能公开用')):
        if names := [name for name, ok in asked if ok != '可' and (ok == '不可') == never]:
            out.append(Gap(f'参考图 {"、".join(names)} {words_}', '换一张' if never else '从哪来、是谁的、什么许可、能不能公开用，照 stages\\4-sheets.md 写进项目的 credits.json；说不清就换一张', never))
    return out


def said(project: Path | None, quote: str, about: str = SAY) -> dict[str, Any] | None:
    """The message in which he says this, looked up in the ledger and again in the chat log. None when he never said it, only asked, or has taken it back since:
    a file can be written by anybody, so what stands in it is never a proof of his words."""
    want = words.squash(about)
    if project is None or want not in words.squash(quote) or not state_db.has_table(project, 'user_words'):
        return None
    undone = fm.Film(project).unsaid
    for row in reversed(fm.rows(project, 'SELECT * FROM user_words ORDER BY said_utc, id')):
        if row['id'] in undone or not (kind := heard(row['text'], about)[0]):
            continue  # he does not speak of it, only asks, or has taken the message back
        message = words.Message(row['client'], row['session'], row['uuid'], row['said_utc'], row['text'], row['question'])
        ok = kind == 'yes' and (words.squash(quote) == want or words.matches(quote, message))
        return row if ok and words.verify(row['client'], row['source'], row['uuid'], row['text'], row['said_utc']) != '不在' else None  # the last time he spoke of it is what counts
    return None


_PIECE = re.compile(r'[^，,。；;!！?？\n]*[，,。；;!！?？\n]?')
_ASKS = re.compile(r'[?？]|吗|要不要|能不能|是不是|会不会|可不可以|怎么|什么|多久|为啥')
_LEAD = re.compile(r'(?:那就?|就|好的?|嗯|行|可以|ok|对|是的?|我看|我说过?了?|说过了?|还是|要不|不如|你|先|麻烦|请|我?(?:同意|确认|授权|许可)|视频模型|模型|这[支个]|片子|吧|啊)*', re.I)
_TRAIL = re.compile(r'(?:吧|了|好了|就行|即可|就好|就可以|可以|啊|呀|哈|嗯|好|行|谢谢)*')
_PLAIN = re.compile(r'(?:可以|好的?|行|嗯|ok|对|是的?|没问题|继续|谢谢|辛苦了?|就?这样|就这么办|我说过了?|吧|了|啊)+', re.I)
_FINE = re.compile(r'别忘|(?:别|不要|不用|不必)(?:再)?(?:来)?问|(?:不用|不必|别|不)(?:再)?等|等.*(?:太久|太慢|不及|不了|不起|不到)')  # reasons, not second thoughts
_OTHER = re.compile(r'S\d|[灯图字镜歌画脸衣鞋景色段秒曲]|视频|头发|音乐|标识|署名|生成|开头|结尾|片尾|封面|预告|英文|中文|韩文|人和|人在|我在|住|电脑|地区', re.I)  # the clause is about something else, or says where he is
_BACK = re.compile(r'(?:还是|那就?|但是?|可是|不过|我看|我|嗯|哦|唉|啊|先|要|再|就|这[句个]|那[句个]|刚才)*(?:算了|不算|不发|别发|别了|不了|不要了|不行$|取消|收回|反悔|不公开|改主意|先别|先不)')
_NO = re.compile(r'[不别没]|算了|收回|取消|反悔')


def heard(text: str, about: str = SAY) -> tuple[str, str]:
    """(yes, back, unsure or '', the rest of his message). '' is for a message that does not speak of it, or only asks.

    It opens a film to the world, so it is heard like a card: the sentence he was taught, by itself or beside words known to be harmless or about something
    else. A list of the words that take it back was never complete: “不按官方答复先发” and “按官方答复先发，我再想想” both passed for a yes."""
    want, kinds, rest = words.squash(about), [], []
    if want not in words.squash(text):
        return '', text
    sentences: list[list[str]] = [[]]
    for piece in (p for p in _PIECE.findall(words.typed(text)) if p.strip()):
        sentences[-1].append(piece)
        if piece[-1] in '。；;!！?？\n':
            sentences.append([])
    for pieces in sentences:
        here, other = any(want in words.squash(p) for p in pieces), any(_OTHER.search(p) for p in pieces if want not in words.squash(p))
        if here and any(_ASKS.search(p) or want in words.squash(p).split('还是')[0] and '还是' in p for p in pieces if want in words.squash(p) or not _OTHER.search(p)):
            return '', text
        for piece in pieces:
            flat = re.sub(r'\W+', '', words.squash(piece))
            if want in flat:
                before, after = flat.split(want, 1)
                known = _LEAD.fullmatch(before) and (_TRAIL.fullmatch(after) or _FINE.search(after))
                kinds.append('yes' if known else 'back' if _NO.search(before + after) else 'unsure')
            elif _FINE.search(flat) and here:
                continue
            else:
                if _OTHER.search(piece) or _PLAIN.fullmatch(flat):
                    pass
                elif _BACK.match(flat):
                    if not other:
                        kinds.append('back')
                        continue
                else:
                    kinds.append('unsure')
                    if re.search('回信|书面|官方', flat):
                        continue
                rest.append(piece)
    kinds = set(kinds)
    return ('back' if 'back' in kinds else 'unsure' if 'unsure' in kinds else 'yes'), ''.join(rest)


def maker(project: Path | None, file: Path | None = None) -> list[Gap]:
    """The licence of the video model leaves out some regions, so its maker has to be asked, or the official answer taken with his own words."""
    told = fm.recall(file or project / 'compliance.json')
    text = lambda key: str(told.get(key) or '').strip()
    write = '写进项目的 compliance.json（样子见 templates\\compliance.json，怎么问看手册 12 第六节）'
    out = []
    lives, reply = told.get('region_ok'), text('license_reply_ref')
    if not isinstance(lives, bool):
        out.append(Gap(f'视频模型的许可要看人和电脑在哪：{REGIONS}要先拿到官方书面批准（{OFFICE}）。你和这台电脑在哪，还没说', f'问他，{write}'))
    if reply:
        if project is None or not (project / reply).is_file():
            out.append(Gap(f'官方回信 {reply} 不在项目文件夹里', '把回信存成文件放进去，compliance.json 的 license_reply_ref 写它的文件名'))
    elif lives is False:  # the public answer does not cover him: only the maker's own letter does
        out.append(Gap(f'你说了，人或者电脑在{REGIONS}：视频模型要先拿到官方的书面批准（{OFFICE}）才能公开',
                       f'两条路讲给他听，由他定：去申请，回信存进项目文件夹，compliance.json 的 license_reply_ref 写它的文件名；或者{PRIVATE}'))
    elif said(project, text('owner_quote') or SAY) is None or not text('owner_quote'):
        out.append(Gap(f'视频模型的官方书面回信还没有。人和电脑都不在{REGIONS}的，也可以照官方公开的答复先发，那要你自己打一句“{SAY}”', f'把两条路告诉他。他打了，{write}'))
    elif not (text('official_reply_url') and text('official_reply_verified_date')):
        out.append(Gap('官方公开的答复还没核对', f'重看官方那篇帖子，看它还算不算数、准许哪些地区，网址和核对日期{write}'))
    if not told.get('ai_label'):
        out.append(Gap('“AI 生成”的标识还没定', f'ai_label，{write}'))
    return out


def in_film(project: Path, sha: str) -> set[str]:
    return {sha, *state_db.inspect_lineage(project, sha)['ancestors']}


def _credits(project: Path) -> list[Gap]:
    """Only for what the film is made of now: a thing that was tried and dropped may stay in the table as it is."""
    import deliver
    table = project / 'credits.json'
    rows = fm.read_json(project / 'refs.json', '参考图包').values() if (project / 'refs.json').is_file() else ()
    used = {str(row.get('sha256', '')).lower() for row in rows}
    if (project / 'state.db').is_file():
        for last in fm.rows(project, "SELECT sha256 FROM artifacts WHERE kind IN ('preview_master', 'master') ORDER BY created_utc DESC, rowid DESC LIMIT 1"):
            used |= in_film(project, last['sha256'])
    wrong = deliver.verify_credits_completeness(table, require_release_ok=False, only=used)[1] if table.is_file() else []
    return [Gap('借来的东西，来源表没写全', '；'.join(wrong))] if wrong else []


def gaps(project: Path, used: Iterable[str] | None = (), told: Path | None = None, tier: str = '') -> list[Gap]:
    """All that a film for others still lacks, as of now; nothing for a film that is for him alone. `used`: more models than the usual ones; None: no more GPU."""
    import identity_eval
    import lmv
    if (tier or lmv.film_tier(project)) != 'release':
        return []
    out = []
    if used is not None:
        out += _models([*used, *lmv.models_ahead(project)])
        if not identity_eval.resolve_release_yunet_path(lmv.DB, lmv.ROOT):
            out.append(Gap('看脸要一个能公开用的模型，这台电脑上还没有', '登记表里没有能公开用的 YuNet。要下载，先问他'))
    return [*out, *_song(project), *_pictures(project), *_credits(project), *maker(project, told)]


def for_him(found: Sequence[Gap]) -> str:
    return '；'.join(g.him for g in found)


def for_you(found: Sequence[Gap]) -> str:
    return '；'.join(f'{g.him}（{g.you}）' for g in found)


def way_out(found: Sequence[Gap]) -> str:
    return f'写明不准的，补不了：这支可以{PRIVATE}，或者换掉它再做' if any(g.never for g in found) else ''


def need(project: Path, used: Iterable[str] | None = ()) -> None:
    """Stop where something would be made that may not be shown. When nothing is missing, what the ledger remembers of the licences is brought up to that."""
    if found := gaps(project, used):
        what = '还不能动显卡' if used is not None else '还不能往下交'
        raise fm.Stop('。'.join(filter(None, (f'这部片子会给别人看，现在{what}，差这些：{for_you(found)}', '把差的告诉他', way_out(found)))))
    open_up(project)


# ---------------------------------------------------------------- the files, as their licences are now

def look_again(project: Path, shas: Iterable[str], tier: str = '') -> None:
    """Everything from outside that these are made of gets the licence it has now, for better or worse. What he makes for himself needs none."""
    import reel
    tier = tier or state_db.get_project_meta(project)['license_tier']
    if tier != 'release':
        return
    seen = {s for sha in shas for s in (sha, *state_db.inspect_lineage(project, sha)['ancestors'])}
    for row in filter(None, (state_db.get_artifact(project, s) for s in sorted(seen))):
        if reel.outside(row) and not row['is_trial']:
            reel.register(project, row['sha256'], reel.place(project, row), row['kind'], tier)


def closed(project: Path, sha: str) -> list[str]:
    """The outside things under this file that may not be shown, by name, with what is written about them."""
    import reel
    look_again(project, [sha])
    out = []
    for s in (sha, *state_db.inspect_lineage(project, sha)['ancestors']):
        row = state_db.get_artifact(project, s)
        if row and reel.outside(row) and not reel.meta(row).get('unknown_lineage') and reel.meta(row).get('release_ok') != '可':
            out.append(f'{reel.name(row)}（{"写明了不能公开用" if reel.meta(row).get("release_ok") == "不可" else "没写明能公开用"}）')
    return sorted(set(out))


def authors(project: Path, sha: str) -> list[str]:
    """Who has to be named with the film: everything under it whose licence asks for that."""
    import reel
    out = []
    for s in (sha, *state_db.inspect_lineage(project, sha)['ancestors']):
        row = state_db.get_artifact(project, s)
        if row and reel.outside(row):
            out += [text for text in [reel._source(project, s, row['kind'], reel.place(project, row))[1].get('attribution')] if text]
    return sorted(set(out))


def stuck(project: Path) -> list[str]:
    """What keeps a film that was his alone from being shown to others: pictures and clips made under that rule. All else can be looked up again."""
    import reel
    meta = state_db.get_project_meta(project) if (project / 'state.db').is_file() else None
    if not meta or meta['license_tier'] == 'release':
        return []
    kinds = sorted(state_db.PICTURE_KINDS | state_db.CLIP_KINDS)
    marks = ','.join('?' * len(kinds))
    return [reel.name(r) for r in fm.rows(project, f"SELECT * FROM artifacts WHERE license_tier != 'release' AND is_trial = 0 AND kind IN ({marks})", *kinds)]


def open_up(project: Path) -> None:
    """The licence of every file is looked up as it is now, and what our own programs drew from open files is open too. A picture or clip of her that was
    made for him alone stays what it is."""
    import lmv
    import reel
    if lmv.film_tier(project) != 'release' or not (project / 'state.db').is_file():
        return
    hers = state_db.PICTURE_KINDS | state_db.CLIP_KINDS
    rows = [r for r in fm.rows(project, "SELECT * FROM artifacts WHERE license_tier != 'release' AND is_trial = 0") if r['kind'] not in hers]
    for row in rows:
        if reel.outside(row):
            reel.register(project, row['sha256'], reel.place(project, row), row['kind'], 'release')
    left = [r for r in rows if not reel.outside(r)]
    while ready := [r for r in left if all((p := state_db.get_artifact(project, s)) and p['license_tier'] == 'release' for s in json.loads(r['parent_sha256s_json'] or '[]'))]:
        for row in ready:
            reel._settle(project, row, 'release', (), {'release_ok': '可'}, 'rights.py')
        left = [r for r in left if r not in ready]
