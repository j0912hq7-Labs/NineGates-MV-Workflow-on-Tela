"""Find the user's own words in the local chat logs of Claude Code and Codex. Read-only, stdlib only.

Why this exists: in DEMO an agent wrote its own remark into `select --note` and the ledger showed it as the user's
confirmation. A quote now counts only when it is found in a message the client itself marked as typed by the human.

Trusted marks (measured 2026-12-23 on this machine):
  Claude Code  type=user or queued_command, origin.kind == "human", not sidechain, not meta; AskUserQuestion answers.
  Codex        session source "vscode"/"cli" with thread_source "user", content_item_kinds holding "user.text".
Not trusted: Antigravity logs (prompts sent by other agents through its MCP look exactly like the user's), `codex exec`
and `claude -p` runs, sub-agents, task notifications, messages from other sessions.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import datetime
from functools import lru_cache
import glob
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Callable, Iterable, Iterator

ROOT = Path(__file__).resolve().parents[2]


def sandbox(root: Path = ROOT) -> bool:
    """A whole copy of the tree for tests: it lies in some `var\\cache` and says so itself. It reads its own made-up chat logs and never starts an engine.
    Both conditions: a marker dropped into the real tree does nothing, because the real tree lies in no `var\\cache`."""
    parts = [p.lower() for p in root.resolve().parts]
    return (root / 'var' / 'sandbox.json').is_file() and any(a == 'var' and b == 'cache' for a, b in zip(parts, parts[1:]))


CLAUDE_LOGS = ROOT / 'var' / 'chat' / 'claude' if sandbox() else Path.home() / '.claude' / 'projects'
CODEX_LOGS = ROOT / 'var' / 'chat' / 'codex' if sandbox() else Path.home() / '.codex' / 'sessions'

_BLOCKS = re.compile(  # a paste ends at the closing tag that carries its own number: a plain one may stand in what he pasted
    r'<pasted_content( id="[^"]*")>.*?</pasted_content\1>|<(system-reminder|pasted_content|local-command-stdout|local-command-caveat|task-notification|command-name|'
    r'command-message|command-args|ide_selection|ide_opened_file)\b[^>]*>.*?</\2>',
    re.S,
)
_SKILL_TAGS = re.compile(r'\[\$[\w:.-]+\]\([^)\n]*\)|(?<![\w$])\$[a-z][\w:-]*|(?<!\S)/[a-z][\w:-]*|@"[^"\n]+"')  # /mm, $mm, [$mm](…SKILL.md), @"a file"
_ATTACHED = re.compile(r'\A\s*# Files mentioned by the user:.*?^## My request(?: for \w+)?:[ \t]*$', re.S | re.M)  # Codex lists the files, then comes what he typed
# What a client types for him behind its own button. It is about that conversation: no order, no stop, and no leave to go on.
_CLIENTS_OWN = re.compile(r'\s*(?:刚才工作时出了点问题。请从中断的地方继续。|(?:The app was quit|Something went wrong) while you were working\. Please continue from where you left off\.)\s*')
by_client = _CLIENTS_OWN.fullmatch
HIDDEN = '（密钥，没抄）'
_KEYS = re.compile(  # shapes that nothing but a key has: a token in three parts, a long number in hex, what the well-known services put in front of theirs
    r'(?<![\w-])(?:eyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*)?|ya29\.[\w-]{16,}|SG\.[\w-]{16,}(?:\.[\w-]*)?'
    r'|(?:sk|pk|rk|gh[opsur]|github_pat|glpat|hf|gsk|xai|nvapi|npm|r8|xox[abeprs]|fal|tvly)[-_](?=[\w-]*[A-Z0-9])[\w-]{16,}|(?:AIza|AKIA|ASIA|LTAI)[\w-]{12,})(?![\w-])'
    r'|(?<![A-Za-z0-9])(?:[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}|[0-9a-fA-F]{32,})(?:[.:][\w-]{8,})?(?![A-Za-z0-9])'  # also behind a name of its own, two in a row, or with a tail
    r'|(?<!\d)\d{8,12}:[\w-]{30,}', re.A)  # ASCII: a key may stand right behind a Chinese character
_NAMED = re.compile(  # he says himself what it is; with nothing but a blank in between only what has both letters and figures
    r'(?i)((?:pass ?word|passwd|pwd|api[ _-]?key|access[ _-]?key|secret(?:[ _-]?key)?|token|密码|密钥|秘钥|口令)["\'”’]?(?:\s*(?:[:：=]|是|为)\s*["\'“‘]?|\s+(?=[!-~]*\d)(?=[!-~]*[a-z])(?=[!-~]{12})))[!-~]{8,}'
    r'|(?i:((?<![A-Za-z0-9_-])key["\'”’]?\s*(?:[:：=]|是|为)?\s*["\'“‘]?))(?=[!-~]*\d)(?=[!-~]*[A-Za-z])[A-Za-z0-9_.:/+=-]{16,}')  # a bare “key” means many things: behind it only a long string with letters and figures
_LONG = re.compile(r'(?<![\w/\\.:@&?%+-])[A-Za-z0-9+/_-]{20,}={0,2}(?![\w/\\.:@&?%+-])', re.A)
_WORDS_IN_IT = re.compile(r'[A-Z]?[a-z]{3,}')
_CLAUSE_END = re.compile(r'[，,。；;！!？?\r\n\t]+|(?<=[^A-Za-z0-9])\.(?=\s|$)|\.(?=[\u4e00-\u9fff])')
_SPACES = re.compile(r'\s+')


@dataclass(frozen=True)
class Message:
    client: str
    session: str
    uuid: str
    said_utc: str
    text: str
    question: str | None = None
    path: str = ''
    broken: bool = False  # he typed something here and the log no longer says what
    at: datetime.datetime | None = field(default=None, compare=False)  # when he really said it, as near as the log can tell
    resumed: bool = field(default=False, compare=False)  # written behind the place this log had been read to: said after all that stood before it
    logged: str = field(default='', compare=False)  # when the line was written, where that is another hour than the one of typing
    whole: str = field(default='', compare=False, repr=False)  # the words as the log has them, where `text` leaves something out. Written down nowhere
    row: str = field(default='', compare=False)  # fingerprint of the log line it stands in: what the ledger keeps as proof once the log is gone

    @property
    def handle(self) -> str:
        """A short name for this very message, for the command line: no quoting, no key in sight."""
        return 'm' + hashlib.sha256('\n'.join((self.client, self.session, self.uuid, self.said_utc, self.question or '')).encode()).hexdigest()[:7]

    @property
    def written(self) -> datetime.datetime:
        return utc(self.logged) if self.logged else self.at or utc(self.said_utc)


class NotTheUsersWords(ValueError):
    """The quote cannot be traced to a message typed by the user."""


def utc(value: str | datetime.datetime) -> datetime.datetime:
    if isinstance(value, datetime.datetime):
        return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)
    return datetime.datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone(datetime.timezone.utc)


def _own(text: str) -> str:
    """What he typed himself, without all that a client puts around it."""
    return _SKILL_TAGS.sub(' ', _BLOCKS.sub('\n', _ATTACHED.sub('', text))).replace('\u200b', '')


def clean(text: str) -> str:
    """The typed part of a message: no injected blocks, no skill names, single spaces."""
    return _SPACES.sub(' ', _own(text)).strip()


def typed(text: str) -> str:
    """The same as an order is read from it. Line breaks stay: they end a clause as surely as a full stop."""
    text = codex_answers(text) or text  # a row booked before the answers were taken apart
    return '' if _CLIENTS_OWN.fullmatch(text) else re.sub(r'[ \t]+', ' ', _own(text)).strip()


def _random(text: str) -> bool:
    """Whether a long string without a blank is dice and no name: capitals, small letters and figures change all the time in it, and it holds no words.
    A name like LookR5StageA05Light07 changes often too, but half of it is words."""
    flat = re.sub(r'[^A-Za-z0-9]', '', text)
    kind = [('a' if c.islower() else 'A' if c.isupper() else '1') for c in flat]
    turns, left = sum(a != b for a, b in zip(kind, kind[1:])) / max(1, len(flat)), len(_WORDS_IN_IT.sub('', flat)) / max(1, len(flat))
    if len(set(kind)) == 3:
        return len(flat) >= 20 and turns >= 0.35 and left >= 0.5
    return len(set(kind)) == 2 and '1' in kind and len(flat) >= 32 and turns >= 0.2 and flat == text.rstrip('=')


def _no_keys(text: str, ours: Callable[[str], bool]) -> str:
    for shape, fits in ((_KEYS, lambda s: True), (_LONG, _random)):
        text = shape.sub(lambda m: m[0] if ours(m[0]) or not fits(m[0]) else HIDDEN, text)
    return _NAMED.sub(lambda m: (m[1] or m[2]) + HIDDEN, text)


def hide(text: str) -> str:
    """No key and no password goes into a ledger, a card or a receipt. The log keeps what he typed."""
    return _no_keys(text, lambda s: False)


def scrub(text: str) -> str:
    """The same for what the AI writes itself (notes, reasons, hand-overs): a key it copied gets no further. A sha256 is no key: our own tools write those everywhere."""
    return _no_keys(text, lambda s: bool(re.fullmatch(r'[0-9a-f]{64}', s)))


def _message(text: str, question: str | None = None, **about) -> Message:
    return Message(text=hide(text), whole=text, question=None if question is None else hide(question), **about)


def codex_answers(text: str) -> str | None:
    """Desktop can store an echoed tool question and the answer in one user.text.
    Keep the source row intact for verify(). Never read the AI's question as his reply.
    A malformed envelope is not a shortcut past the ordinary stop reader.
    """
    if not text.lstrip().startswith('<send_user_message_question_reply>'):
        return None
    hit = re.fullmatch(r'\s*<send_user_message_question_reply>\s*(\[.*\])\s*</send_user_message_question_reply>\s*', text, re.S)
    if not hit:
        return None
    try:
        items = json.loads(hit[1])
        answers = []
        for item in items:
            if not isinstance(item, dict) or set(item) != {'questionItemId', 'question', 'answer'}:
                return None
            key = json.loads(item['questionItemId'])
            if not (isinstance(key, list) and len(key) == 3 and key[0] == 'request_user_input_async'
                    and isinstance(key[1], str) and key[1].startswith('call_') and type(key[2]) is int
                    and isinstance(item['question'], str) and isinstance(item['answer'], str) and item['answer'].strip()):
                return None
            answers.append(item['answer'])
        return '\n'.join(answers) if answers else None
    except (ValueError, TypeError):
        return None


def clauses(text: str) -> list[str]:
    raw = _own(text)
    return [c for c in (_SPACES.sub(' ', part).strip(' .、:："“”\'') for part in _CLAUSE_END.split(raw)) if c]


def _inside(cwd: object, root: Path) -> bool:
    try:
        path = Path(str(cwd)).resolve()
    except (OSError, ValueError):
        return False
    return path == root or root in path.parents


def _split(raw: bytes) -> tuple[dict | None, bytes]:
    """(the row in this line, the ruined bytes before it). A power cut leaves half a row, or zeros; the next row then lands on the same line."""
    at = 0
    while at >= 0:
        try:
            row = json.loads(raw[at:].strip(b'\0 \r\n'))
            return (row if isinstance(row, dict) else None), raw[:at]
        except ValueError:
            at = raw.find(b'{"', at + 1)
    return None, raw


def _row(raw: bytes) -> dict:
    return _split(raw)[0] or {}


_TYPED = re.compile(rb'"type":\s*"(?:user|queued_command)"|"promptId"|"user\.text"|"role":\s*"user"')
_NOT_TYPED = re.compile(rb'"tool_result"|"tool_use_id"|"isSidechain":\s*true|"isMeta":\s*true|"kind":\s*"(?!human)')


def _his(torn: bytes) -> bool:
    """Whether half a row may be something he typed. The mark that says so stands at the end of a row, so mostly it is the part that is gone. Zeros may be anything."""
    left = torn.strip(b'\0 \r\n')
    return bool(_TYPED.search(left)) and not _NOT_TYPED.search(left) if left else len(torn.strip()) > 8


def _plain(raw: bytes) -> bool:
    """A whole row that cannot hold anything he typed: not worth reading. Logs are long, and most rows are the AI's own work."""
    head = raw[:600]
    return raw.startswith(b'{"') and raw.endswith(b'}\n') and not (_TYPED.search(head) and not _NOT_TYPED.search(head))


def _unreadable(torn: bytes, client: str, session: str, path: Path) -> Message:
    """A message of his that nobody can read any more. It must not pass for silence: it may have been a stop."""
    stamp, mark = re.findall(rb'"timestamp":\s*"([^"]+)"', torn), hashlib.sha256(torn.strip()).hexdigest()
    try:
        said = utc(stamp[-1].decode()).isoformat()
    except (IndexError, ValueError):
        said = datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.timezone.utc).isoformat()
    return Message(client, session, mark[:32], said, f'（读不出来 {mark[:8]}）', None, str(path), True)


def _claude_row(row: dict, path: Path, root: Path) -> Iterator[Message]:
    """The messages a human typed in one log row; a row of tool answers may hold several."""
    if row.get('isSidechain') or row.get('isMeta') or not _inside(row.get('cwd'), root):
        return
    base = dict(client='claude', session=_session(path, row), uuid=str(row.get('uuid') or ''), path=str(path))
    stamp, body = str(row.get('timestamp') or ''), None
    if not stamp:
        return
    if row.get('type') == 'user' and (row.get('origin') or {}).get('kind') == 'human':
        body = (row.get('message') or {}).get('content')
        if isinstance(body, list):
            if any(b.get('type') == 'tool_result' for b in body if isinstance(b, dict)):
                return
            body = '\n'.join(str(b.get('text', '')) for b in body if isinstance(b, dict) and b.get('type') == 'text')
    elif row.get('type') == 'attachment':
        item = row.get('attachment') or {}
        if item.get('type') == 'queued_command' and (item.get('origin') or {}).get('kind') == 'human':
            # Typed while the AI was still at work: the time of typing counts, not the time it was delivered.
            body, stamp, base['logged'] = item.get('prompt'), str(item.get('timestamp') or stamp), stamp
    elif row.get('type') == 'user' and isinstance(row.get('toolUseResult'), dict):
        result = row['toolUseResult']
        if isinstance(result.get('answers'), dict) and isinstance(result.get('questions'), list):
            for question, reply in result['answers'].items():
                if isinstance(reply, str) and reply.strip():
                    yield _message(reply, said_utc=stamp, question=str(question), **base)
    if isinstance(body, str) and body.strip():
        yield _message(body, said_utc=stamp, **base)


def _session(path: Path, head: dict) -> str:
    """The one name of a conversation. `head`: any row of a Claude log, the first one of a Codex log. A Codex file is called otherwise than its conversation."""
    return str(head.get('sessionId') or head.get('id') or path.stem)


class Held(OSError):
    """A log that is there and cannot be read now: another program holds it, or the disk fails. What he typed in it is not known, and that is no silence."""


@contextmanager
def _reading(path: Path) -> Iterator[None]:
    try:
        yield
    except (FileNotFoundError, Held):
        raise
    except OSError as exc:
        raise Held(exc.errno, exc.strerror or str(exc), str(path)) from exc


def _lines(path: Path, seen: dict[str, int]) -> Iterator[bytes]:
    """Whole lines after the place `seen` remembers for this log. Logs only grow, and some hold a gigabyte."""
    start = seen.get(str(path), 0)
    with _reading(path), path.open('rb') as handle:
        handle.seek(start if start <= path.stat().st_size else 0)
        start = handle.tell()
        for raw in handle:
            if not raw.endswith(b'\n') and abs(time.time() - path.stat().st_mtime) < 60:
                break  # still being written; a minute later it is what a power cut left
            start += len(raw)
            yield raw
    seen[str(path)] = start


def _claude_file(path: Path, root: Path, seen: dict[str, int] | None = None) -> Iterator[Message]:
    for raw in _lines(path, {} if seen is None else seen):
        if _plain(raw) and b'"kind":"human"' not in raw and not (b'"answers"' in raw and b'"toolUseResult"' in raw):
            continue
        row, torn = _split(raw)
        if torn and _his(torn) and _lived_in(path, root):
            yield _unreadable(torn, 'claude', _session(path, row or {}), path)
        if row:
            mark = hashlib.sha256(raw.strip(b'\0 \r\n')).hexdigest()
            yield from (replace(m, row=mark) for m in _claude_row(row, path, root))


def _lived_in(path: Path, root: Path) -> bool:
    """Whether this conversation works inside `root`, by its first rows that say where they were written."""
    with _reading(path), path.open('rb') as handle:
        for _, raw in zip(range(200), handle):
            if where := _row(raw).get('cwd'):
                return _inside(where, root)
    return False


def _codex_meta(path: Path, root: Path) -> dict | None:
    """The head of a session the user drives by hand inside `root`; None for every other one."""
    with _reading(path), path.open('rb') as handle:
        meta = _row(handle.readline()).get('payload') or {}
    mine = meta.get('source') in ('vscode', 'cli') and meta.get('thread_source') == 'user' and _inside(meta.get('cwd'), root)
    return meta if mine else None


_PRESSED = re.compile(r'<(\w*question_reply)>\s*(\[.*\])\s*</\1>', re.S)


def _pressed(body: str) -> tuple[str, list[tuple[str, str]]]:
    """(what he typed, [(question, answer)]): Codex writes the answers he gave with its question buttons as a message of his."""
    out = []
    for m in _PRESSED.finditer(body):
        try:
            out += [(str(a['question']), str(a['answer'])) for a in json.loads(m[2])]
        except (ValueError, KeyError, TypeError):
            return body, []
    return _PRESSED.sub('\n', body), out


def _codex_file(path: Path, root: Path, seen: dict[str, int] | None = None) -> Iterator[Message]:
    meta = _codex_meta(path, root)
    if meta is None:
        return
    for raw in _lines(path, {} if seen is None else seen):
        if _plain(raw) and b'"user.text"' not in raw:
            continue
        row, torn = _split(raw)
        if torn and _his(torn):
            yield _unreadable(torn, 'codex', _session(path, meta), path)
        item = (row or {}).get('payload') or {}
        if item.get('type') != 'message' or item.get('role') != 'user':
            continue
        kinds = (item.get('internal_chat_message_metadata_passthrough') or {}).get('content_item_kinds') or []
        parts = [
            str(part.get('text', ''))
            for kind, part in zip(kinds, item.get('content') or [])
            if kind == 'user.text' and isinstance(part, dict)
        ]
        body = '\n'.join(parts)
        base = dict(client='codex', session=_session(path, meta), uuid=str(item.get('id') or ''), said_utc=str(row.get('timestamp') or ''), path=str(path),
                    row=hashlib.sha256(raw.strip(b'\0 \r\n')).hexdigest())
        own, answers = _pressed(body)
        yield from (replace(_message(reply, question=question, **base), whole=body) for question, reply in answers if reply.strip())
        if own.strip():
            yield replace(_message(own, **base), whole=body)


def _in_order(stamps: list[datetime.datetime], now: datetime.datetime) -> list[datetime.datetime]:
    """When things in one log really happened. A log is written from top to bottom: a later line with an earlier hour, or an hour still to come,
    shows that the clock was wrong when the lines before it were written."""
    out, limit = [], now
    for stamp in reversed(stamps):
        out.append(limit := min(stamp, limit))
        limit -= datetime.timedelta(microseconds=1)
    return out[::-1]


def _recent(path: Path, floor: datetime.datetime, *, codex: bool) -> bool:
    """Long-lived Windows writers can append for hours without changing LastWriteTime.
    mtime is a hint only. Look at the timestamp of the last complete event as well.
    A short read, torn tail, or unfamiliar format falls back to the full reader.
    Matching still requires a verified session and an in-scope event of the right age.
    """
    stamp = path.stat()
    if stamp.st_mtime >= floor.timestamp() - 5:
        return True
    if not codex:  # Only Codex has this layout and a timestamp on every appended event.
        return False
    with _reading(path), path.open('rb') as src:
        size = src.seek(0, 2)
        if not size:
            return False
        src.seek(max(0, size - 16384))
        raw = src.read(16384)
    if len(raw) < min(size, 16384) or not raw.endswith(b'\n'):
        return True
    tail = raw.rstrip(b'\r\n').rsplit(b'\n', 1)
    if not tail[-1] or size > 16384 and len(tail) < 2:
        return True
    try:
        last = json.loads(tail[-1])
        return not isinstance(last, dict) or not last.get('timestamp') or utc(last['timestamp']).timestamp() >= floor.timestamp() - 5
    except (ValueError, TypeError, OverflowError, OSError):
        return True


def messages(
    after: str | datetime.datetime | None = None,
    *,
    root: Path = ROOT,
    claude_logs: Path | None = None,
    codex_logs: Path | None = None,
    seen: dict[str, int] | None = None,
    missed: list[str] | None = None,
) -> list[Message]:
    """Every message the user typed in a session working inside `root`, oldest first.

    `seen` holds how far each log has been read before; it is moved on to where this reading stopped.
    `missed` takes the logs that cannot be read now: nothing of theirs is given out, and next time they are read from where they stood.
    Without it such a log is an error, never a silence.
    """
    now, before = datetime.datetime.now(datetime.timezone.utc), dict(seen or {})
    claude_logs, codex_logs = claude_logs or CLAUDE_LOGS, codex_logs or CODEX_LOGS
    floor = utc(after) if after is not None else None
    base = root.resolve()
    found: list[Message] = []

    def idle(path: Path) -> bool:
        """Nothing new can stand in it: it ends where it was read to, or it was never read and nobody has written to it for days."""
        try:
            stat = path.stat()
        except OSError:
            return False
        return stat.st_size == before[str(path)] if str(path) in before else now.timestamp() - stat.st_mtime > 3 * 86400

    for logs, pattern, read in ((claude_logs, '*/*.jsonl', _claude_file), (codex_logs, '*/*/*/*.jsonl', _codex_file)):
        for path in logs.glob(pattern) if logs.is_dir() else ():
            try:
                if floor is not None and str(path) not in before and not _recent(path, floor, codex=read is _codex_file):
                    continue
                mine = [m for m in read(path, base, seen) if clean(m.text)]  # nothing but a paste, or the name of a skill: he has said nothing himself
            except FileNotFoundError:  # the client has cleared it away meanwhile
                continue
            except OSError:
                if idle(path):
                    continue
                if missed is None:
                    raise
                missed.append(str(path))
                continue
            found += [replace(m, at=at, resumed=str(path) in before) for m, at in zip(mine, _in_order([utc(m.said_utc) for m in mine], now))]
    if floor is not None:
        found = [m for m in found if m.at > floor or m.resumed]
    return sorted(found, key=lambda m: m.at)


def verify(client: str, path: str, uuid: str, text: str, said_utc: str) -> str:
    """Look the message up again in the log it came from: '在', '不在', or '记录已清理' (clients drop logs after about 30 days)."""
    file, logs = Path(path), CLAUDE_LOGS if client == 'claude' else CODEX_LOGS
    if not file.resolve().is_relative_to(logs.resolve()):
        return '不在'
    if not file.is_file():
        age = datetime.datetime.now(datetime.timezone.utc) - utc(said_utc)
        return '记录已清理' if age > datetime.timedelta(days=20) else '不在'
    read = _claude_file if client == 'claude' else _codex_file
    hit = any(m.uuid == uuid and text in (m.text, m.whole) and m.said_utc == said_utc for m in read(file, ROOT.resolve()))
    return '在' if hit else '不在'


def direct_message(row: dict) -> bool:
    """Recheck the exact typed message. A button or the enclosing client markup cannot switch films."""
    if row['client'] not in ('codex', 'claude') or row['question'] or not row['uuid'] or not row['session']:
        return False
    path = Path(row['source'])
    logs = CLAUDE_LOGS if row['client'] == 'claude' else CODEX_LOGS
    try:
        if not path.resolve().is_relative_to(logs.resolve()) or not path.is_file():
            return False
        stat = path.stat()
        return _direct(row['client'], path, row['session'], row['uuid'], row['text'], row['said_utc'],
                       stat.st_size, stat.st_mtime_ns, stat.st_ino)
    except (OSError, ValueError):
        return False


@lru_cache(maxsize=16)
def _direct(client: str, path: Path, session: str, uuid: str, text: str, stamp: str,
            size: int, modified: int, inode: int) -> bool:
    # The file identity, length and modification time are part of the cache key.
    read = _claude_file if client == 'claude' else _codex_file
    return sum(1 for m in read(path, ROOT.resolve()) if not m.question and not m.broken
               and (m.session, m.uuid, m.text, m.said_utc) == (session, uuid, text, stamp)) == 1


def again(client: str, path: str, uuid: str, said_utc: str, question: str | None) -> Message | None:
    """The message as its log has it now; None when the log no longer holds it. `Held` when nobody can say. This is the one check a booking gets."""
    file, logs = Path(path), CLAUDE_LOGS if client == 'claude' else CODEX_LOGS
    try:
        with _reading(file):
            if not file.resolve().is_relative_to(logs.resolve()) or not file.is_file():
                return None
        read = _claude_file if client == 'claude' else _codex_file
        hits = [m for m in read(file, ROOT.resolve()) if m.uuid == uuid and m.said_utc == said_utc and (m.question or None) == (question or None) and not m.broken]
    except FileNotFoundError:
        return None
    return replace(hits[0], at=utc(hits[0].said_utc)) if len(hits) == 1 else None


def kept(m: Message) -> str:
    """The same for a message of which the conversation is known, and not the file. A log is mostly named after its conversation; if none is, all are read."""
    logs, depth, read = (CLAUDE_LOGS, '*/', _claude_file) if m.client == 'claude' else (CODEX_LOGS, '*/*/*/', _codex_file)
    files = list(logs.glob(f'{depth}*{glob.escape(m.session)}*.jsonl')) or [p for p in logs.glob(f'{depth}*.jsonl') if _recent(p, utc(m.said_utc), codex=m.client == 'codex')]
    if any(m.text in (x.text, x.whole) and x.said_utc == m.said_utc for p in files for x in read(p, ROOT.resolve())):
        return '在'
    return '记录已清理' if datetime.datetime.now(datetime.timezone.utc) - utc(m.said_utc) > datetime.timedelta(days=20) else '不在'


def _claude_said(row: dict) -> str:
    """What the user could read in this row: text, the caption of a sent file, a question put through the question tool."""
    if row.get('type') != 'assistant' or row.get('isSidechain'):
        return ''
    out: list[str] = []
    for block in (row.get('message') or {}).get('content') or []:
        if not isinstance(block, dict):
            continue
        if block.get('type') == 'text':
            out.append(str(block.get('text', '')))
        elif block.get('type') == 'tool_use' and isinstance(block.get('input'), dict):
            if block.get('name') == 'SendUserFile':
                out.append(str(block['input'].get('caption') or ''))
            elif block.get('name') == 'AskUserQuestion':
                for q in block['input'].get('questions') or []:
                    out += [str(q.get('question', '')), *(str(o.get('label', '')) for o in q.get('options') or [])]
    return '\n'.join(x for x in out if x)


def _codex_said(row: dict) -> str:
    item = row.get('payload') or {}
    if item.get('type') != 'message' or item.get('role') != 'assistant':
        return ''
    return '\n'.join(str(part.get('text', '')) for part in item.get('content') or [] if isinstance(part, dict))


def _delivered(row: dict, pending: dict[str, str]) -> str:
    """What Codex displayed while work continued. This is outbound evidence only.
    Require a completed send, the matching success receipt in this same session,
    and the original message text. Never treat arbitrary tool output as dialogue.
    """
    if row.get('type') != 'response_item':
        return ''
    item = row.get('payload') or {}
    cid = item.get('call_id')
    if not isinstance(cid, str) or not cid.startswith('call_'):
        return ''
    kind = item.get('type')
    if kind == 'function_call_output':
        body = pending.pop(cid, '')
        if body and isinstance(item.get('output'), str):
            try:
                result = json.loads(item['output'])
                if isinstance(result, dict) and set(result) == {'accepted'} and result['accepted'] is True:
                    return body
            except ValueError:
                pass
        return ''
    if kind != 'function_call' or item.get('status') != 'completed':
        return ''
    name = item.get('name')
    if name not in ('send_message_to_user_async', 'request_user_input_async'):
        return ''
    try:
        args = json.loads(item['arguments'])
        if name == 'send_message_to_user_async' and set(args) == {'message'} and isinstance(args['message'], str):
            pending[cid] = args['message']
        elif name == 'request_user_input_async' and set(args) == {'questions'}:
            # Include every question so that one after a card still blocks a vague reply.
            titles = [q['title'] for q in args['questions']]
            if titles and all(isinstance(t, str) and t for t in titles):
                pending[cid] = '\n'.join(titles)
    except (KeyError, ValueError, TypeError):
        pass
    return ''


def _delivery_row(raw: bytes, pending: dict[str, str]) -> bool:
    head = raw[:512]
    return b'function_call' in head and (b'_to_user_async"' in raw or b'request_user_input_async"' in raw
                                         or bool(pending) and b'function_call_output' in head)


def facing(message: Message, *, root: Path = ROOT, through: Callable[[str], bool] = lambda text: False) -> list[str]:
    """What the AI had put in front of the user when they typed this: its texts since the user's message before, oldest first.
    A message `through` holds for (“等我看看”) leaves standing what was there.

    Two messages in a row look at the same texts. What was typed while the AI was at work stands in the log further down than it was typed:
    texts with a later hour are not in it then.
    """
    path, typed_at, claude = Path(message.path), utc(message.said_utc), message.client == 'claude'
    said, mark = (_claude_said, b'"kind":"human"') if claude else (_codex_said, b'"user.text"')
    mine = {m.uuid: m.text for m in (_claude_file if claude else _codex_file)(path, root.resolve())}
    turns: list[list[tuple[datetime.datetime, str]]] = [[]]
    late = False
    pending: dict[str, str] = {}
    for raw in _lines(path, {}):
        if not (b'assistant' in raw or mark in raw or b'"answers"' in raw or not claude and _delivery_row(raw, pending)):
            continue
        row = _row(raw)
        if text := said(row) or (not claude and _delivered(row, pending)):
            turns[-1].append((utc(row.get('timestamp') or typed_at), text))
            continue
        uuid = str(row.get('uuid') or '') if claude else str((row.get('payload') or {}).get('id') or '')
        if uuid == message.uuid:
            late = row.get('type') == 'attachment'
            break
        if uuid in mine and not through(mine[uuid]):
            turns.append([])
    return next((texts for turn in reversed(turns) if (texts := [t for at, t in turn if not late or at <= typed_at])), [])


TOKEN = re.compile(r'(?<![A-Za-z0-9])[KEF](\d+)-[0-9a-f]{6}(?![0-9a-f])')  # a card, a booked entry, a film's own line: all printed by the program
RECEIPT = re.compile(r'我记成（([^）\n]{1,80})）')  # which film a receipt was about
_CALLS = re.compile(rb'[KEF]\d+-[0-9a-f]{6}')
_SENTENCE_END = re.compile(r'[。！!？?；;]+[”"’\'）)]*|\r?\n+|(?<=[^A-Za-z0-9])\.(?=\s|$)|\.(?=[\u4e00-\u9fff])')
_AT_ONCE = '(?:先|请|给我|快|赶紧|赶快|马上|立刻|立即)*'
_STOPS = re.compile(rf'{_AT_ONCE}(都|全|全部)?{_AT_ONCE}(?:停+|停下来?|停一停|停止|停掉|停手|住手|暂停|别再?[做跑弄搞干]了)(?:一下)?(?:吧|了|下)?')


def sentences(text: str) -> list[str]:
    """His message, cut where a sentence ends: at 。！？； and at a line break. A comma ends nothing, so “可以，但是……” stays one piece
    and nobody can quote the first half of it. What a client wrapped around his words is left out."""
    body = codex_answers(text) or text
    if _CLIENTS_OWN.fullmatch(body):
        return []
    out, at = [], 0
    raw = _own(body)
    for m in _SENTENCE_END.finditer(raw):
        out.append(raw[at:m.end()])
        at = m.end()
    out.append(raw[at:])
    return [s for s in (_SPACES.sub(' ', part).strip() for part in out) if s.strip(' .。！!？?；;、，,"“”\'’）)')]


def bare_stop(text: str) -> str:
    """'' unless the whole message is one stop word; then '这部' or, with 都/全 in front, '全部'. No understanding in it: this is the net under the reader."""
    flat = re.sub(r'[\s。.！!，,~～…]+', '', typed(text))
    hit = _STOPS.fullmatch(flat) or re.fullmatch(r'(?i)(all\s*)?stop', flat)
    return '' if not hit else '全部' if hit[1] else '这部'


def model_of(message: Message, *, root: Path = ROOT) -> str:
    """Which model reads this message of his. In Claude: the first one that answers below it (he may have changed models before he typed), and while
    none has, the last one named above it. In Codex: the one named at the start of the turn he typed it in; a conversation's first message stands
    above its first turn, and is read by the model that turn names. '' when the log does not say; `Held` when it cannot be read."""
    path, claude, found, passed = Path(message.path), message.client == 'claude', '', False
    mark = message.uuid.encode()
    try:
        for raw in _lines(path, {}):
            if not passed and mark and mark in raw:
                row = _row(raw)
                if (str(row.get('uuid') or '') if claude else str((row.get('payload') or {}).get('id') or '')) == message.uuid:
                    if not claude and found:
                        break
                    passed = True
                    continue
            if claude and b'"assistant"' in raw and b'"model"' in raw:
                row = _row(raw)
                if row.get('type') == 'assistant' and not row.get('isSidechain'):
                    named = str((row.get('message') or {}).get('model') or '')
                    if named.startswith('<'):  # a line the client wrote itself, in the model's place
                        continue
                    if named and passed:
                        return named
                    found = named or found
            elif not claude and b'"turn_context"' in raw:
                row = _row(raw)
                if row.get('type') == 'turn_context':
                    found = str((row.get('payload') or {}).get('model') or found)
                    if passed and found:
                        break
    except FileNotFoundError:
        return ''
    return found


def tokens(message: Message, *, root: Path = ROOT) -> tuple[list[str], list[str]]:
    """The program's marks (K, E and F numbers) in what the AI said in this conversation: (before he typed this, after it), each in the order they were shown.
    They tell whose conversation this is: a film's mark stands in a conversation only when the AI passed on something the program printed for that film.
    What he typed while the AI was at work stands further down in the log than it was typed: then the hour decides, not the place. `Held`: nobody can say now."""
    path, claude, typed_at = Path(message.path), message.client == 'claude', utc(message.said_utc)
    said = _claude_said if claude else _codex_said
    above: list[tuple[datetime.datetime, str]] = []
    after, passed, late, pending = [], False, False, {}
    mark = message.uuid.encode()
    try:
        for raw in _lines(path, {}):
            if not passed and mark and mark in raw:
                row = _row(raw)
                if (str(row.get('uuid') or '') if claude else str((row.get('payload') or {}).get('id') or '')) == message.uuid:
                    passed, late = True, row.get('type') == 'attachment'
                    continue
            if not _CALLS.search(raw) and (claude or not _delivery_row(raw, pending)):
                continue
            row = _row(raw)
            text = said(row) or ('' if claude else _delivered(row, pending))
            marks = [m[0] for m in TOKEN.finditer(text)]
            if passed:
                after += marks
            elif marks:
                above += [(utc(row.get('timestamp') or typed_at), mark) for mark in marks]
    except FileNotFoundError:
        pass
    return [t for at, t in above if not late or at <= typed_at], [t for at, t in above if late and at > typed_at] + after


def before(message: Message, *, root: Path = ROOT) -> str:
    """All the AI had said to him since his message before, as one text. A card counts only when it is the very end of this."""
    return '\n'.join(facing(message, root=root))


def ends_with(text: str, block: str) -> bool:
    """Is `block` the end of what the AI said? Spaces and markdown marks aside, nothing may follow it."""
    return bool(block.strip()) and squash(text).endswith(squash(block))


def shown(after: str | datetime.datetime, *, root: Path = ROOT, wanted: Iterable[str] = ()) -> list[tuple[datetime.datetime, str, str]]:
    """AI texts since `after` in sessions inside `root` that carry a card token or a receipt, or one of the lines `wanted`: (when, session, text), oldest first."""
    lines = [squash(w) for w in wanted]
    start, base, out, now = utc(after), root.resolve(), [], datetime.datetime.now(datetime.timezone.utc)
    for logs, pattern, said in ((CLAUDE_LOGS, '*/*.jsonl', _claude_said), (CODEX_LOGS, '*/*/*/*.jsonl', _codex_said)):
        claude = said is _claude_said
        for path in logs.glob(pattern) if logs.is_dir() else ():
            rows: list[tuple[datetime.datetime, str, str]] = []  # his own rows are among them, without a text: they tell when a clock was put right
            pending: dict[str, str] = {}
            try:
                if not _recent(path, start, codex=not claude) or not claude and (head := _codex_meta(path, base)) is None:
                    continue
                for raw in _lines(path, {}):
                    his = (b'"kind":"human"' if claude else b'"user.text"') in raw
                    if not his and (b'assistant' not in raw or not lines and not _CALLS.search(raw)) and (claude or not _delivery_row(raw, pending)):
                        continue
                    row = _row(raw)
                    if not row.get('timestamp') or claude and not _inside(row.get('cwd'), base):
                        continue
                    text = said(row) or ('' if claude else _delivered(row, pending))
                    flat = squash(text) if lines else ''
                    fits = any(line in flat for line in lines) if lines else TOKEN.search(text) or RECEIPT.search(text)
                    if his or fits:
                        rows.append((utc(row['timestamp']), _session(path, row if claude else head), text if fits else ''))
            except OSError:
                continue
            out += [(at, session, text) for at, (stamp, session, text) in zip(_in_order([r[0] for r in rows], now), rows) if text and stamp >= start]
    return sorted(out, key=lambda x: x[0])


def squash(text: str) -> str:
    """For comparing what was printed with what was sent: no spaces, no markdown marks."""
    return re.sub(r'[\s*`>#|_\\]+', '', text.replace('.\\LMV.cmd', 'LMV.cmd'))


def matches(quote: str, message: Message) -> bool:
    """True for the whole message or a run of whole clauses. "可以" never matches "不可以"."""
    want = clean(quote).strip(' .、。！!？?"“”')
    if not want:
        return False
    if want == clean(message.text).strip(' .、。！!？?"“”'):
        return True
    wanted, said = clauses(quote), clauses(message.text)
    if not wanted:
        return False
    span = len(wanted)
    return any(said[i : i + span] == wanted for i in range(len(said) - span + 1))


def find(quote: str, after: str | datetime.datetime | None = None, **logs) -> Message:
    """Latest user message holding `quote` after `after`. Raises NotTheUsersWords with what to do next."""
    if not clean(str(quote)):
        raise NotTheUsersWords('原话是空的')
    pool = messages(after, **logs)
    hits = [m for m in pool if matches(str(quote), m)]
    if hits:
        return hits[-1]
    when = f'{utc(after).astimezone():%m-%d %H:%M:%S} 之后' if after is not None else '对话记录里'
    if after is not None and any(matches(str(quote), m) for m in messages(None, **logs)):
        raise NotTheUsersWords(f'这句话是用户以前说的，{when}没有再说过。先给用户看，等他看完再开口：{str(quote)[:60]!r}')
    raise NotTheUsersWords(
        f'{when}找不到用户亲口说的这句话：{str(quote)[:60]!r}。只能照抄他打的原句或完整分句，不能转述、拼接、加说明。'
        '（agy 里说的核不到，请用户在 Claude 或 Codex 里再说一遍。）'
    )
