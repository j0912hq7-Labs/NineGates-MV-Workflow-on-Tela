"""What a finished film is made of: its cut, what is laid over the picture, and where every file came from.

post.py writes it down with each film it renders. The cards of the cut, the effects version and the master read it back, name all
of it, and hold a later version against what the user agreed to. Why one place: the renderer, the card and the delivery each had
their own idea of what was in the film, and the user only learned after watching it that it could not be delivered (red team, 2026-12-23).
"""
from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any, Iterable, Mapping, Sequence

import film as fm
from film import NAMES, Film, digest, stop_unless
import state_db

LETTERING = ('graphics_mov', 'mg')
PARTS = {**dict.fromkeys(LETTERING, '字和图形'), 'matte': '遮罩', 'lut': '颜色表', 'vfx': '特效', 'render3d': '3D 画面', 'edit': '剪辑表', 'edit_json': '剪辑表',
         'audio_master': '歌', 'subtitles': '字幕', 'credits': '署名表'}
NO_PICTURE = ('edit', 'edit_json', 'audio_master', 'subtitles', 'credits')
LOOK = {'move': '镜头的推拉和晃动', 'match': '镜头之间的亮度和颜色', 'grade': '颜色表', 'finish': '光晕、暗角和颗粒'}
CHOICES = state_db.PICTURE_KINDS | state_db.CLIP_KINDS  # pictures and clips are his to choose; everything else is craft
LICENSED = ('.ttf', '.otf', '.ttc', '.woff', '.woff2', '.svg', '.glb', '.gltf', '.fbx', '.obj', '.usd', '.usdz', '.blend', '.lottie')  # no pictures, but somebody made them
MEDIA = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.avif', '.tif', '.tiff', '.exr', '.hdr', '.mp4', '.mov', '.webm', '.mkv')


def meta(row: Mapping | None) -> dict[str, Any]:
    return json.loads(row['metadata_json'] or '{}') if row else {}


def _name(path: str | Path) -> str:
    """The file's own name; a result of a job is called portrait.png like all the others, so its job is named too."""
    path = Path(path)
    return f'{path.parent.name} 的 {path.name}' if path.parent.parent.name == 'jobs' else path.name


def name(row: Mapping) -> str:
    return _name(meta(row).get('sequence_pattern') or row['path'])


def place(project: Path, row: Mapping) -> Path:
    return Path(row['path']) if Path(row['path']).is_absolute() else project / row['path']


# ---------------------------------------------------------------- where a file came from

def film_of(name: str | Path | None, *near: Path) -> Path:
    """The film a layer is made for: the one named, else the one whose folder it lies in. Never a guess: a test file that lay
    outside every film was once written into the ledger of the only film there was.
    A layer that is filed nowhere is of unknown origin one command later, so the programs that make one always ask here."""
    import line
    home = home_of(*near)
    fm.stop_unless(name or home, f'{near[0] if near else "这个文件"} 不在哪部片子的文件夹里。写明是哪部：--project 片子的文件夹名')
    return line.project_of(name or home)


def home_of(*near: Path) -> Path | None:
    """The film whose folder one of these files lies in."""
    films = (fm.ROOT / 'projects').resolve()
    return next((p for path in near for p in path.resolve().parents if p.parent == films), None)


def outside(row: Mapping) -> bool:
    """It came from somewhere else, so its licence is another's to give, and to take back."""
    told = meta(row)
    return row['kind'] == 'reference' or told.get('release_ok', '可') != '可' or any(told.get(k) for k in ('unknown_lineage', 'registry_key', 'song_input_key', 'credits_id'))


def _source(project: Path, sha: str, kind: str, path: Path | None = None) -> tuple[str, dict[str, Any]]:
    """(licence tier, metadata) of an input: registry.json, then song.json for the song, then credits.json for all else, then the list of
    the 3D models, where one entry stands for everything that came in the model's own folder. The tier says what the file may be used for,
    whoever will see this film.

    What is written nowhere is marked unknown, and an unknown file never gets into a film the user is asked about. A thing whose entry does not say where it
    came from (`source_url`; `source` where there is no address: who made it, and for a cloud which one, what was sent there and by which words of his) is open.
    """
    import rights

    def known(where: dict[str, Any], release_ok: str, role: str = 'production') -> tuple[str, dict[str, Any]]:
        return 'release' if release_ok == '可' and role == 'production' else 'internal', {**where, 'release_ok': release_ok, 'role': role}

    same = lambda row: isinstance(row, Mapping) and str(row.get('sha256', '')).strip().lower() == sha
    text = lambda row, key: str(row.get(key) or '').strip()
    licences = fm.SYS / 'skills' / 'live-action-mv' / 'data' / 'licenses.json'
    for key, row in fm.read_json(fm.SYS / 'config' / 'registry.json', '资产登记表')['assets'].items():
        if same(row):
            other = fm.read_json(licences, '许可表').get('registry_assets', {}).get(key, {})
            says = {text(row, 'release_ok') or '不可', text(other, 'release_ok') or text(row, 'release_ok') or '不可'}
            return known({'registry_key': key, 'title': key, 'license': text(row, 'license')}, '可' if says == {'可'} else '不可' if '不可' in says else '待核', text(row, 'role') or 'production')
    if kind == 'audio_master' and (project / 'song.json').is_file():
        song = fm.read_json(project / 'song.json', '歌曲表')
        for key, row in {**(song.get('inputs') or {}), 'sha256': song, 'master_sha256': {'sha256': song.get('master_sha256')}}.items():
            if same(row):
                return known({'song_input_key': key, 'verified_song_json': True}, rights.song(project))
    models = fm.ROOT / 'assets' / 'sets' / 'credits.json'
    came_with = lambda row: path is not None and text(row, 'path') and (home := (fm.ROOT / text(row, 'path')).resolve().parent) != models.parent.resolve() and path.resolve().is_relative_to(home)
    for table, mine in ((project / 'credits.json', same), (models, lambda row: same(row) or isinstance(row, Mapping) and came_with(row))):
        for row in filter(mine, fm.read_json(table, '署名表').get('assets') or [] if table.is_file() and kind != 'audio_master' else []):
            by = 'CC BY' in text(row, 'license').upper().replace('-', ' ') or row.get('attribution_required')
            if all(text(row, k) for k in ('title', 'author', 'license', 'release_ok')) and (not by or text(row, 'attribution_text') or text(row, 'attribution')):
                vague = rights.VAGUE.search(text(row, 'license')) or not (text(row, 'source_url') or text(row, 'source'))  # “不清楚” is no licence, whatever stands beside it
                named = {'attribution': text(row, 'attribution_text') or text(row, 'attribution')} if by else {}
                return known({'credits_id': text(row, 'title'), 'title': text(row, 'title'), 'author': text(row, 'author'), 'license': text(row, 'license'), 'source': text(row, 'source_url') or text(row, 'source') or '没写', 'verified_credits_json': True, **named},
                             '待核' if vague and text(row, 'release_ok') == '可' else text(row, 'release_ok'), text(row, 'role') or 'production')
    return 'internal', {'unknown_lineage': True, 'release_ok': '不可'}


def _frames(manifest: Path) -> list[str]:
    return [line.rsplit(None, 1)[-1] for line in manifest.read_text('utf-8').splitlines() if line.strip()]


def _rendered_here(project: Path, sha: str, frames: list[str]) -> list[str]:
    """The sequences of known source that all these frames were taken from; nothing as soon as one frame is from nowhere."""
    home: dict[str, str] = {}
    for row in fm.rows(project, "SELECT * FROM artifacts WHERE path LIKE '%.seq.manifest'"):
        file = place(project, row)
        if not meta(row).get('unknown_lineage') and file.is_file() and state_db.sha256_file(file) == row['sha256']:
            home |= {f: row['sha256'] for f in _frames(file)}
    return sorted({home[f] for f in frames} - {sha}) if frames and all(f in home for f in frames) else []


def register(project: Path, sha: str, path: Path, kind: str, tier: str, **more: Any) -> None:
    """Write an input into the ledger with its source. One that is there as unknown, or as not cleared yet, is looked up again: it may have been written down since.
    In a film for others that goes for everything that came from outside: a licence can be taken back."""
    old = state_db.get_artifact(project, sha)
    if old and (not outside(old) if tier == 'release' else not meta(old).get('unknown_lineage') and meta(old).get('release_ok') != '待核'):
        return
    own, source = _source(project, sha, kind, path)
    told_of = ('release_ok', 'unknown_lineage', 'role', 'license', 'author', 'attribution')
    if source.get('unknown_lineage') and kind == 'reference':
        source = {'release_ok': '待核', 'role': 'production'}  # he knows this picture, he agreed to it; what is open is only whether others may see it
    parents: list[str] = []
    if source.get('unknown_lineage') and (parents := _rendered_here(project, sha, _frames(path) if path.name.endswith('.seq.manifest') and path.is_file() else [sha])):
        own = 'internal' if any(state_db.inspect_lineage(project, p)['license_tier'] != 'release' for p in parents) else tier
        source = {}
    if old is None:
        state_db.register_artifact(project, path=path, kind=kind, sha256=sha, is_trial=False, license_tier=own, parent_sha256s=parents, metadata={**more, **source}, recorded_by='post.py')
    elif (own, *map(source.get, told_of)) != (old['license_tier'], *map(meta(old).get, told_of)):
        _settle(project, old, own, parents, source, 'post.py')


def _settle(project: Path, old: Mapping, tier: str, parents: Sequence[str], source: Mapping[str, Any], by: str) -> None:
    """Registering again only ever adds doubt; here the doubt is answered by what is now known about this very file."""
    now = {k: v for k, v in meta(old).items() if k not in ('unknown_lineage', 'release_ok', *(('credits_id', 'registry_key', 'attribution') if source.get('role') else ()))} | source
    parents = sorted({*json.loads(old['parent_sha256s_json'] or '[]'), *parents})

    def write(conn: Any) -> None:
        conn.execute('UPDATE artifacts SET license_tier = ?, parent_sha256s_json = ?, metadata_json = ? WHERE sha256 = ?', (tier, json.dumps(parents), fm.dumps(now), old['sha256']))
        state_db._append_event(conn, 'artifacts', old['sha256'], fm.now(), by)
    state_db._write_tx(project, write)


def taken_in(project: Path, files: Mapping[str, Path], *, ask: bool = True) -> list[str]:
    """{fingerprint: file} that one of our own programs makes a layer from. All go into the ledger with their source, so that the layer can
    name what is inside it. A picture he did not choose, or one from nowhere, stops the work before it starts (`ask`)."""
    if ask and state_db.is_strict(project):
        strangers(Film(project), list(files), files)
    for sha, path in files.items():
        register(project, sha, path, 'layer', state_db.get_project_meta(project)['license_tier'])
    missing = unknown(project, list(files)) if ask else ''
    stop_unless(not missing, missing)
    if ask:
        allowed(project, list(files))
    return list(files)


def allowed(project: Path, shas: Sequence[str]) -> None:
    """Nothing that may not be shown gets into a film for others: said before the work, not when the film is finished."""
    import rights
    if state_db.get_project_meta(project)['license_tier'] == 'release':
        bad = sorted({b for s in shas for b in rights.closed(project, s)})
        stop_unless(not bad, f'这部片子会给别人看，这些用不了：{"、".join(bad)}。换掉，或者查清许可写进 credits.json')


def book(project: Path, path: Path, kind: str, by: str, *, parents: Sequence[str] = (), sha: str = '', trial: bool = False, tier: str = '', **more: Any) -> str:
    """Write down what one of our own programs has just rendered. Its source is what it was rendered from; a mark of unknown origin that an
    earlier look put on the same file is answered by that. Returns the fingerprint."""
    sha, tier = sha or fm.sha(path), tier or state_db.get_project_meta(project)['license_tier']
    with state_db.transaction(project):
        old = state_db.get_artifact(project, sha)
        if old and not trial and (meta(old).get('unknown_lineage') or meta(old).get('release_ok') == '待核'):
            _settle(project, old, tier, parents, {}, by)
        state_db.register_artifact(project, path=path, kind=kind, sha256=sha, is_trial=trial, license_tier=tier, parent_sha256s=parents,
                                   metadata={'release_ok': '可', 'role': 'production', **more}, recorded_by=by)
    return sha


def unknown(project: Path, shas: Sequence[str]) -> str:
    """Which files under these nobody wrote a source for, and the way out. Empty when all is known."""
    def left() -> dict[str, dict | None]:
        return {u: state_db.get_artifact(project, u) for s in shas for u in state_db.inspect_lineage(project, s)['unknown_ancestors']}
    for sha, row in left().items():
        if row:
            register(project, sha, place(project, row), row['kind'], state_db.get_project_meta(project)['license_tier'])
    rest = left()
    named = [f'{name(row)}（指纹 {sha}）' for sha, row in rest.items() if row]
    if len(named) > 8:
        named[8:] = [f'另外还有 {len(named) - 8} 个']
    if named:
        return (f'片子里有来路不明的文件：{"、".join(named)}。自己用 LMV.cmd 渲的，照原来的命令重新渲一次，来源就记上了；'
                '别处来的，照 templates\\credits.json 在项目的 credits.json 里给它写一条，名字、作者、许可、能不能公开用和这个指纹都写上，再跑一次同一条命令。自己画的、自己建的也写一条，许可写“自有”')
    return f'片子里有账本没登记过的文件，来路不明（指纹 {"、".join(rest)}）。用 LMV.cmd post 重新出一版' if rest else ''


# ---------------------------------------------------------------- the files a film stands on

def _files(project: Path, row: Mapping) -> list[tuple[Path, str]]:
    """Every file behind a row of the ledger, with its fingerprint. A rendered sequence is its list and each of its frames."""
    file, told = place(project, row), meta(row)
    out = [(file, row['sha256'])]
    if file.name.endswith('.seq.manifest') and file.is_file():
        homes = [*(Path(told[k]).parent for k in ('sequence_pattern', 'pattern') if told.get(k)), *(Path(told[k]) for k in ('sequence_dir', 'out_dir') if told.get(k)), file.parent, project]
        for line in filter(str.strip, file.read_text('utf-8').splitlines()):
            frame, sha = line.strip().rsplit(None, 1)
            out.append((next((h / frame for h in homes if (h / frame).is_file()), homes[0] / frame), sha))
    return out


def _made_of(project: Path, art: Mapping) -> dict[str, dict]:
    """The rows a film was put together from: what post.py was given, and his pictures and clips however deep they lie.
    What a layer was rendered from in turn (a white model, a longer 3D render) may have moved on."""
    given = json.loads(art['parent_sha256s_json'] or '[]')
    return {s: row for s, row in _inside(project, given).items() if row and (s in given or row['kind'] in CHOICES)}


def _whole(path: Path, sha: str, seen: dict[str, list]) -> bool:
    """Is the file still what it was? One that has lain still since it was last read is not read again: the parts of a film may be gigabytes."""
    if not path.is_file():
        return False
    stat = path.stat()
    mark = [stat.st_size, stat.st_mtime_ns, sha]
    if seen.get(str(path)) == mark:
        return True
    same = fm.sha(path) == sha
    if same and time.time() - stat.st_mtime > 5:  # this disk's clock is too coarse to tell two quick edits apart
        seen[str(path)] = mark
    return same


def parts_lost(project: Path, art: Mapping) -> list[str]:
    """One sentence for each part of a film that is gone or changed, and the way out; [] when all are whole. `next` and the delivery both
    ask here, so that the one never sends the agent to a command the other refuses."""
    home = fm.ROOT / 'var' / 'cache' / 'parts' / f'{digest(str(project.resolve()))[:16]}.json'
    seen = fm.recall(home)
    before, out = dict(seen), []
    for sha, row in _made_of(project, art).items():
        lost = [path for path, digest_ in _files(project, row) if not _whole(path, digest_, seen)]
        if lost and row['kind'] in CHOICES:
            state = fm.rows(project, 'SELECT shot FROM version_states WHERE file_sha256 = ? ORDER BY id DESC LIMIT 1', sha)
            shot, what = state[0]['shot'] if state else name(row), '视频' if row['kind'] in state_db.CLIP_KINDS else '定妆'
            out.append(fm.gone_bad(f'{shot} 选过的{what}', lost[0], f'让他重选 {shot} 的{what}，或者重出一次，再从粗剪往下走'))
        elif lost:
            more = f'（同一段里一共 {len(lost)} 个文件这样）' if len(lost) > 1 else ''
            out.append(fm.gone_bad(f'成片里用到的{PARTS.get(row["kind"], "图层")}', lost[0], f'照现在的文件重新出一版，从特效版给他看起{more}'))
    if seen != before:
        fm.save_json(home, seen)
    return out


def keep_off(paths: Iterable[Path], project: Path | None = None) -> None:
    """Stop before one of our programs writes over a whole file of a film he said yes to or is looking at: that film could not be delivered
    any more. Which films those are is read from his words in the ledgers, whatever the file or the job calls itself."""
    want = {p.resolve() for p in paths if p.is_file()}
    homes = fm.films(project if project and state_db.is_strict(project) else None) if want else ()
    for film in map(Film, homes):
        for kind in ('sample', 'cut', 'fx', 'master'):
            last = film.last(kind)
            agreed = [last.card] if last and last.yes else []
            for card in [*agreed, *film.waiting(kind)]:
                art = state_db.get_artifact(film.project, card.payload['shas'][0])
                rows = [art, state_db.get_artifact(film.project, clean) if (clean := meta(art).get('clean_master_sha256')) else None, *_made_of(film.project, art).values()] if art else []
                hit = next((p for row in rows if row for p, sha in _files(film.project, row) if p.resolve() in want and fm.sha(p) == sha), None)
                stop_unless(hit is None, f'{hit} 是 {film.project.name} {NAMES[kind]}里的文件，那一版{"他点过头了" if card in agreed else "正等他看"}。写上去，那一版就交付不了了。换一个文件名再出')


# ---------------------------------------------------------------- what is in the picture

def _inside(project: Path, shas: Sequence[str]) -> dict[str, dict | None]:
    """{sha256: its row in the ledger} of these files and of all they were made from, down to the pictures and clips he had to choose."""
    conn = state_db.connect(project, init_schema=False)
    try:
        read = lambda s: conn.execute('SELECT * FROM artifacts WHERE sha256 = ?', (s,)).fetchone()
        found = {s: read(s) for s in shas}
        for s, row in list(found.items()):
            if row is None or row['kind'] not in CHOICES:
                found |= {p: read(p) for p in state_db.parts_of(conn, s, CHOICES) if p not in found}
        return found
    finally:
        conn.close()


def _chosen_stills(film: Film) -> dict[str, str]:
    return {i['shas'][0]: shot for shot, i in film.live('still').items()}


def strangers(film: Film, shas: Sequence[str], paths: Mapping[str, Path] | None = None) -> None:
    """Stop on a picture or a clip that is not a standing choice of his, however deep it lies and whether or not anybody wrote it into
    the ledger. `paths`: where files lie that the ledger does not know yet."""
    import flow
    his = {*film.clip_shas(), *_chosen_stills(film)}
    rest = {s: row for s, row in _inside(film.project, shas).items() if s not in his}
    jobs = bool(rest and flow.real_work(rest))
    here = {s: _name(p) for s, p in (paths or {}).items()}
    bad = [(name(row) + (f'（在这里叫 {here[s]}）' if s in here else '')) if row else here.get(s) or _name(s) for s, row in rest.items()
           if row and (row['kind'] in CHOICES or row['is_trial']) or jobs and flow.real_work([s])]
    stop_unless(not bad, f'片子里有他没点过头、或者已经不算数的图和视频：{"、".join(bad)}。拿掉再出一版；想用它，先做卡让他选')


def no_dummies(film: Film, shas: Sequence[str]) -> None:
    """A white model stands in for her and the stage in the animatic. It never gets into the film."""
    bad = [name(row) for row in _inside(film.project, shas).values() if row and row['kind'] not in CHOICES and meta(row).get('mode') == 'previz']
    stop_unless(not bad, f'片子里有三维白模：{"、".join(bad)}。白模只给③看，不进成片。拿掉再出一版；要这个三维的东西，用 LMV.cmd render3d 正式渲')


def contents(film: Film, art: Mapping) -> list[str]:
    """For a card: how large the picture is and everything that was laid into it, by kind and name, with the seconds in which it is seen.
    A clip he chose is named as well when it lies over another one. Stops on what may not be in there at all."""
    used, made = json.loads(art['parent_sha256s_json']), meta(art)
    strangers(film, used)
    no_dummies(film, used)
    missing = unknown(film.project, [art['sha256']])
    stop_unless(not missing, missing)
    clips, stills, when = {i['shas'][0]: shot for shot, i in film.live('clip').items()}, _chosen_stills(film), {}
    for layer in made.get('layers') or []:
        first, last = layer['out_frame'], layer['out_frame'] + layer['frames']
        under = [c['shot'] for c in made.get('cuts') or [] if c['out_frame'] < last and c['out_frame'] + c['frames'] > first] if layer['sha256'] in clips else []
        when.setdefault(layer['sha256'], []).append(f'第 {first / 24:.1f} 到 {last / 24:.1f} 秒' + (f'，盖在 {"、".join(under)} 上面' if under else ''))

    def called(sha: str, row: Mapping) -> str:
        if sha in clips:
            return f'{clips[sha]} 的视频'
        if sha in stills:
            return f'{stills[sha]} {NAMES["still"]}：{name(row)}'
        count, source = meta(row).get('frame_count'), meta(row).get('credits_id')
        return f'{PARTS.get(row["kind"], "图层")}：{name(row)}' + (f'（{count} 张）' if count else '') + (f'，来源写的是“{source}”' if source else '')
    out = []
    for s, row in ((s, state_db.get_artifact(film.project, s)) for s in used):
        if row['kind'] in NO_PICTURE or s in clips and s not in when:
            continue
        deep = _inside(film.project, [s]) if row['kind'] not in (*CHOICES, 'matte') else {}  # a matte shows nothing of the clip it was cut from
        his = [called(p, r) for p, r in deep.items() if p in clips or p in stills]
        out.append(f'- {called(s, row)}' + (f'，里面有{"、".join(his)}' if his else '') + (f'，{"、".join(when[s])}' if s in when else ''))
    size = [f'画面大小：{made["size"][0]}x{made["size"][1]}'] if made.get('size') else []
    return [*size, *(['画面里除了按顺序接起来的视频，还有：', *out] if out else ['画面里除了你选的视频，没有贴别的东西'])]


def _lettering(project: Path, layer: Mapping[str, Any]) -> tuple[str, str]:
    """(the verdict on this layer, why it does not count or what was left out). A check of lettering is about these words at this place in the song: one file
    may stand at two choruses, and each place has its own check."""
    sha = layer['sha256']
    notes = [json.loads(r['value']) for r in fm.rows(project, "SELECT value FROM policy WHERE key = 'lettering' ORDER BY id DESC")] if state_db.has_table(project, 'policy') else []
    if not (notes := [n for n in notes if n['sha256'] == sha]):
        row = fm.rows(project, 'SELECT hard_checks_json FROM version_states WHERE file_sha256 = ? ORDER BY id DESC LIMIT 1', sha)
        return (str(json.loads(row[0]['hard_checks_json'] or '{}').get('graphics', '未检查')) if row else '未检查'), ''
    import mg
    why = '查过以后挪了位置'
    for n in notes:  # the newest first
        here = not n['lyrics'] or layer['out_frame'] - layer.get('source_in', 0) == n['out_frame']
        if here and (not n['lyrics'] or mg.words_of(Path(n['lyrics']), n['out_frame'], n['frames'], n['langs']) == n['words']):
            return n['verdict'], '' if n['glyphs'] == '查过' else '缺字没查'
        why = '查过以后歌词改了' if here else why
    return '未检查', why


def unchecked_words(project: Path, layers: Sequence[Mapping[str, Any]]) -> tuple[str, list[str], list[str]]:
    """(the verdict on all lettering together, which files did not pass, which passed without a look for missing characters). What is lettering is read
    from the ledger, where the program that drew it wrote it down; the edit list may call the layer what it likes."""
    said: dict[str, str] = {}
    unread = []
    for layer in layers:
        art = state_db.get_artifact(project, layer['sha256'])
        if layer.get('stage') == 'graphics' or art and art['kind'] in LETTERING:
            verdict, why = _lettering(project, layer)
            said[layer['name'] + (f'（{why}）' if why else '')] = verdict
            unread += [layer['name']] if why == '缺字没查' and state_db._is_check_passed(verdict) else []
    bad = [n for n, v in said.items() if not state_db._is_check_passed(v)]
    if not bad:
        return '通过' if said else '不适用', [], list(dict.fromkeys(unread))
    return '失败' if any(state_db._is_explicit_fail_check(said[n]) for n in bad) else '未检查', bad, []


# ---------------------------------------------------------------- one version against another

def record(cuts: list[dict], total_frames: int, layers: list[dict], look: Mapping[str, Any], size: Sequence[int], song: str) -> dict[str, Any]:
    """What the ledger keeps about a film: all he sees and hears. `timeline` stands for the cut alone: which frames of which clip, where, how long, and how they join."""
    return {'timeline': digest(cuts, total_frames), 'cuts': cuts, 'layers': layers, 'look': {k: digest(v) for k, v in look.items()}, 'size': list(size), 'song': song}


def _cut_changes(new: list[dict], old: list[dict]) -> list[str]:
    order = lambda cuts: '、'.join(c['shot'] for c in cuts)
    if order(new) != order(old):
        return [f'镜头的顺序原来是 {order(old)}，现在是 {order(new)}']
    out = []
    for a, b in zip(new, old):
        at, before = (f'第 {c["out_frame"] / 24:.2f} 秒起 {c["frames"]} 帧' for c in (a, b))
        if a['sha256'] != b['sha256']:
            out.append(f'{a["shot"]} 换了一条视频')
        elif at != before:
            out.append(f'{a["shot"]} 的位置和长短原来是{before}，现在是{at}')
        elif a['used'] != b['used']:
            out.append(f'{a["shot"]} 用的不是原来那一段')
        if a['transition'] != b['transition']:
            out.append(f'{a["shot"]} 换了接下一镜的方法')
    return out or ['整支的长度变了']


def _layer_changes(new: list[dict], old: list[dict]) -> list[str]:
    if new == old:
        return []
    more, less = [x['name'] for x in new if x not in old], [x['name'] for x in old if x not in new]
    both = [n for n in dict.fromkeys(more) if n in less]
    return ([f'{n} 换过或者挪过' for n in both] + [f'多了 {n}' for n in more if n not in both] + [f'少了 {n}' for n in less if n not in both]) or ['几层的前后顺序变了']


def compare(film: Film, kind: str, made: Mapping[str, Any]) -> list[str]:
    """Hold an effects version or a master against what he said yes to. A moved cut or another layer goes back to its own step; the rest is named."""
    notes, blind = [], []
    for step in {'fx': ('cut',), 'master': ('cut', 'fx')}.get(kind, ()):
        was = meta(state_db.get_artifact(film.project, film._standing(step)[0].payload['shas'][0]))
        if not made.get('timeline') or not was.get('timeline'):
            blind.append(NAMES[step])
            continue
        changed = _cut_changes(made.get('cuts') or [], was.get('cuts') or []) if made['timeline'] != was['timeline'] else []
        stop_unless(not changed, f'切点和他点过头的{NAMES[step]}不一样：{"；".join(changed)}。改回去再出一版；真要这样剪，先把新的粗剪给他看：LMV.cmd show cut')
        if step == 'fx':
            changed = _layer_changes(made.get('layers') or [], was.get('layers') or [])
            stop_unless(not changed, f'贴上去的东西和他点过头的{NAMES[step]}不一样：{"；".join(changed)}。改回去再出一版；真要这样改，先把新的特效版给他看：LMV.cmd show fx')
        size, seen = made.get('size') or was.get('size'), was.get('size') or made.get('size')
        if size and size != seen:
            stop_unless(abs(size[0] * seen[1] / (size[1] * seen[0]) - 1) < 0.02, f'画面的形状和他点过头的{NAMES[step]}不一样：原来 {seen[0]}x{seen[1]}，现在 {size[0]}x{size[1]}。'
                        '改回去再出一版；另一种画幅是另一支片子，先把它的粗剪给他看：LMV.cmd show cut')
        stop_unless(made.get('song') == was.get('song') or not (made.get('song') and was.get('song')), f'声音和他点过头的{NAMES[step]}不是同一个文件。改回去再出一版')
        other = [LOOK[k] for k in LOOK if (made.get('look') or {}).get(k) != (was.get('look') or {}).get(k)] + ([f'画面大小（原来 {seen[0]}x{seen[1]}）'] if size != seen else [])
        notes = [f'和你点过头的{NAMES[step]}比，还改了：{"、".join(other)}'] if other else []  # a master is compared with the effects version last
    if blind:
        notes.append(f'切点和你点过头的{"、".join(blind)}一不一样，机器比不出：有一版是旧程序出的。看片的时候留意')
    return notes
