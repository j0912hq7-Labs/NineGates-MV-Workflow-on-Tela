"""对照板：把候选和母图画在同一张图里给用户看。只画、只量，不打分，不淘汰。

stills / clips / refs 各出一张 JPG，measure_still / measure_clip 只给数字。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re
import statistics
import sys

BASE = Path(__file__).resolve().parent
for _p in (str(BASE), str(BASE.parent / 'qc/lib312')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import gates  # noqa: E402
import identity_eval  # noqa: E402
import cv2  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

LONG_SIDE = 4000
BG, PANEL, HOLE = (18, 18, 20), (32, 32, 35), (10, 10, 11)
INK, DIM, WARN = (245, 245, 245), (160, 164, 172), (255, 166, 64)
MARGIN, GAP, PAD = 44, 20, 24
TITLE, BIG, BODY, SMALL = 54, 76, 36, 28

ORDER = '看的顺序：脸像不像、身材、体态、手脚、好不好看、最后才是配饰道具。机器分数只当资料。'
WATCH = '图带只帮你找到要细看的位置，不能代替看视频。请先用正常速度把每条 mp4 从头看到尾，再回话。'
REFS = '一张图只管一件事。你点头以后才拿去出图；换一张，就要重新给你看。'
NO_FACE = '没测到脸'
ROLES = {'face': '脸', 'body': '身材', 'side': '侧脸', 'hand': '手', 'garment': '衣服'}

FONTS = Path('C:/Windows/Fonts')
HANGUL = re.compile('([\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]+)')
TOKEN = re.compile(r'[A-Za-z0-9_.,%+\-:]+[/\\]?|.', re.S)
NO_START, NO_END = '，。；：！？、）】》」』”’…', '（【《「『“‘'


# ---------- 字 ----------

@lru_cache(None)
def _font(size, bold, hangul=False):
    # 雅黑没有韩文字形，歌词里的韩文单独用 Malgun。
    names = ['msyh.ttc', 'msyhbd.ttc', 'simhei.ttf']
    if bold:
        names[:2] = names[1::-1]
    if hangul:
        names.insert(0, 'malgunbd.ttf' if bold else 'malgun.ttf')
    return ImageFont.truetype(str(next(FONTS / n for n in names if (FONTS / n).is_file())), size)


def _runs(text, size, bold):
    return [(run, _font(size, bold, bool(HANGUL.match(run)))) for run in HANGUL.split(text) if run]


@lru_cache(None)
def _token_width(token, size, bold):
    return sum(font.getlength(run) for run, font in _runs(token, size, bold))


def _width(text, size=BODY, bold=False):
    return sum(_token_width(t, size, bold) for t in TOKEN.findall(text))


@lru_cache(None)
def _wrap(text, w, size=BODY, bold=False):
    lines, line = [], []
    for token in TOKEN.findall(re.sub(r'\s*[\r\n\t]+\s*', ' ', text)):
        for piece in [token] if _width(token, size, bold) <= w else token:
            if not line or _width(''.join(line) + piece, size, bold) <= w:
                line.append(piece)
                continue
            carry = [piece]
            while len(line) > 1 and (carry[0] in NO_START or line[-1] in NO_END):
                carry.insert(0, line.pop())
            lines.append(''.join(line).rstrip())
            line = [] if carry == [' '] else carry
    return [*lines, ''.join(line)]


@lru_cache(None)
def _pack(items, w, size=BODY):
    """短句能放同一行就放同一行，放不下整句换行，省高度又不把一句拆散。"""
    lines, line = [], ''
    for item in items:
        joined = f'{line}　·　{item}'
        if line and _width(joined, size) <= w:
            line = joined
            continue
        rows = _wrap(item, w, size)
        lines += [line] if line else []
        # 折过行的长句后面不再接别的，免得半句和下一句混在一起。
        lines, line = (lines, rows[0]) if len(rows) == 1 else (lines + rows, '')
    return [*lines, line] if line else lines


# ---------- 画布 ----------

class _Page:
    """size 为空时只算高度。量和画走同一段代码，量出多高就画多高，不会压字。

    坐标和字号都是排版单位，k 是一单位画几个像素。
    """

    def __init__(self, size=None, k=1.0):
        self.k = k
        self.im = Image.new('RGB', tuple(round(v * k) for v in size), BG) if size else None
        self.d = ImageDraw.Draw(self.im) if size else None

    def lines(self, x, y, lines, size=BODY, fill=INK, bold=False):
        for line in lines:
            if self.d:
                at = x * self.k
                for run, font in _runs(line, round(size * self.k), bold):
                    self.d.text((at, (y + size * 1.1) * self.k), run, fill, font, anchor='ls')
                    at += font.getlength(run)
            y += round(size * 1.44)
        return y

    def panel(self, x, y, w, h):
        if self.d:
            self.d.rounded_rectangle([v * self.k for v in (x, y, x + w, y + h)], 14, PANEL)

    def picture(self, x, y, w, h, im, tag='', empty=NO_FACE):
        """整张放进框里，不裁。没有图就画空框，写明原因。"""
        if not self.d:
            return
        left, top, wide, high = (round(v * self.k) for v in (x, y, w, h))
        self.d.rectangle((left, top, left + wide - 1, top + high - 1), HOLE)
        if im:
            fit = min(wide / im.width, high / im.height)
            im = im.resize((round(im.width * fit), round(im.height * fit)), Image.Resampling.LANCZOS)
            self.im.paste(im, (left + (wide - im.width) // 2, top + (high - im.height) // 2))
        else:
            text = _wrap(empty, w - 2 * PAD, SMALL)
            top = y + (h - len(text) * SMALL * 1.44) / 2
            for line in text:
                top = self.lines(x + (w - _width(line, SMALL)) / 2, top, [line], SMALL, DIM)
        if tag:
            bar = SMALL * 1.5
            self.d.rectangle([v * self.k for v in (x, y + h - bar, x + _width(tag, SMALL) + 20, y + h)], HOLE)
            self.lines(x + 10, y + h - bar, [tag], SMALL)

    def head(self, w, title, spec=(), note=''):
        y = self.lines(MARGIN, MARGIN, _wrap(title, w, TITLE, True), TITLE, bold=True)
        if spec:
            y = self.lines(MARGIN, y + 8, ['批准的单子要的是'], SMALL, DIM)
            y = self.lines(MARGIN, y, _pack(tuple(spec), w))
        if note:
            y = self.lines(MARGIN, y + 8, _wrap(note, w, BODY, True), bold=True)
        return y + GAP

    def foot(self, y, w, text):
        return self.lines(MARGIN, y + GAP, _wrap(text, w)) + MARGIN

    def label(self, x, y, w, item):
        """大字标签，右边小字写作业名。"""
        at = _width(item['label'], BIG, True) + GAP
        side = self.lines(x + at, y + BIG * 0.62, _wrap(item['job'], w - at, SMALL), SMALL, DIM)
        return max(self.lines(x, y, [item['label']], BIG, bold=True), side) + 6

    def notes(self, x, y, w, item):
        for name, key in (('机器量到的', 'facts'), ('AI 看到的', 'seen')):
            y = self.lines(x, y + 6, [name], SMALL, DIM)
            y = self.lines(x, y, _pack(tuple(item[key]), w) or ['没有记录'])
        fill = WARN if item['flags'] else DIM
        rows = [row for flag in item['flags'] for row in _wrap(f'· {flag}', w)]
        y = self.lines(x, y + 6, ['问题'], SMALL, fill)
        return self.lines(x, y, rows or ['没有记下问题'], fill=fill)


def _render(draw, options, cap, out):
    """options 从最好到最差，取第一个放得进 cap 的，都放不下就取最小的；再整张放大到 4000 像素，最多两倍。"""
    sizes = {}
    for opt in options:
        sizes[opt] = draw(_Page(), *opt)
        if max(sizes[opt]) <= cap:
            break
    else:
        opt = min(sizes, key=lambda o: max(sizes[o]))
    page = _Page(sizes[opt], min(2, LONG_SIDE / max(sizes[opt])))
    draw(page, *opt)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    page.im.save(out, 'JPEG', quality=92, subsampling=0)
    return out


def _grid(n, sizes):
    """格子越大越好，空格子越少越好；一样好就多排一列，版面宽一点好看。"""
    options = [(cols, c) for c in sizes for cols in range(1, min(n, 6) + 1)]
    return sorted(options, key=lambda o: (-o[1] * (n / (n + -n % o[0])) ** 0.5, -o[0]))


def _cap(n):
    # 候选少，版面就小，撑满以后字和图都更大。
    return min(LONG_SIDE, 2300 + 300 * n)


# ---------- 脸 ----------

def _views(bgr):
    """整张、缩小、补黑边：贴脸特写常要后两种才测得到。带上还原坐标要用的比例和偏移。"""
    yield bgr, 1.0, 0, 0
    k = min(1.0, 640 / max(bgr.shape[:2]))
    yield cv2.resize(bgr, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), k, 0, 0
    padded, px, py = identity_eval.pad_black_border_25(bgr)
    yield padded, 1.0, px, py


def _faces(bgr):
    """[(x, y, w, h, 五点)]，最大的在前。没有可用的人脸模型时返回 None。

    登记了 YuNet 就用 YuNet，没有就用 internal 档登记的 det_10g，都走 gates 现成的检测。
    """
    for tier in ('release', 'internal'):
        for im, k, px, py in _views(bgr):
            found, _, model = gates._detect_faces(im, license_tier=tier)
            if model not in ('yunet', 'det_10g'):
                break
            if found:
                return [((x - px) / k, (y - py) / k, fw / k, fh / k, (pts - (px, py)) / k) for x, y, fw, fh, pts in found]
        else:
            return []
    return None


def _measure(bgr):
    h, w = bgr.shape[:2]
    found = _faces(bgr)
    data = {'width': w, 'height': h, 'measured': found is not None, 'faces': len(found or []), 'eye_px': None, 'face_h': None, 'face_box': None}
    if found:
        x, y, fw, fh, pts = found[0]
        data |= {
            'eye_px': round(float(cv2.norm(pts[0], pts[1])), 1),
            'face_h': round(fh / h, 4),
            'face_box': [round(v) for v in (x, y, fw, fh)],
        }
    return data, NO_FACE if found is not None else f'{NO_FACE}（人脸模型不在）'


def _image(bgr):
    return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))


def _shot(bgr):
    """整张画面，加一张按脸高裁的方块：每张脸在方块里一样高，才好并排比。"""
    data, why = _measure(bgr)
    im, face = _image(bgr), None
    if data['face_box']:
        x, y, w, h = data['face_box']
        cx, cy, r = x + w / 2, y + h * 0.45, h * 0.74
        face = im.crop(tuple(map(round, (cx - r, cy - r, cx + r, cy + r))))
    return {'im': im, 'face': face, 'why': why, 'faces': data['faces']}


def _face_tag(name, face, size):
    zoom = size / face.width if face else 0
    return f'{name}　放大 {zoom:.1f} 倍' if zoom >= 1.5 else name


def _clip(path, step_s):
    """首帧、每隔 step_s 秒一帧、尾帧。"""
    cap = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    fps, n, picks, last = cap.get(cv2.CAP_PROP_FPS), 0, [], None
    step = max(1, round(fps * step_s))
    while True:
        ok, bgr = cap.read()
        if not ok:
            break
        if n % step == 0:
            picks.append((n, bgr))
        last, n = (n, bgr), n + 1
    cap.release()
    if not n:
        raise ValueError(f'视频读不出画面：{path}')
    if len(picks) > 1 and last[0] - picks[-1][0] < step / 2:
        picks.pop()
    if picks[-1][0] != last[0]:
        picks.append(last)
    return picks, n, fps


# ---------- 对外 ----------

def measure_still(path: Path) -> dict:
    """faces 是测到几张脸；没有可用的人脸模型时也是 0，这时 measured 是 False，0 不能当“没有脸”。其余几项说的是最大的那张脸。

    侧脸时 eye_px 本来就很小，不能拿来当“脸太小”。
    """
    return _measure(gates.read_bgr(path))[0]


def measure_clip(path: Path) -> dict:
    """每 0.25 秒抽一帧量脸，frames_checked 是抽了几帧。"""
    picks, n, fps = _clip(path, 0.25)
    rows = [_measure(bgr)[0] for _, bgr in picks]
    eyes = [r['eye_px'] for r in rows if r['faces']]
    return {
        'width': rows[0]['width'],
        'height': rows[0]['height'],
        'frames': n,
        'fps': round(fps, 3),
        'seconds': round(n / fps, 3),
        'faces_max': max(r['faces'] for r in rows),
        'eye_px_median': round(statistics.median(eyes), 1) if eyes else None,
        'eye_px_min': min(eyes, default=None),
        'face_h_median': round(statistics.median(r['face_h'] for r in rows if r['faces']), 4) if eyes else None,
        'frames_checked': len(rows),
        'frames_without_face': len(rows) - len(eyes),
    }


def stills(out: Path, *, token: str, shot: str, anchor: Path, body_ref: Path | None,
           items: list[dict], question: str, spec: list[str]) -> Path:
    ref = _shot(gates.read_bgr(anchor))
    body = _image(gates.read_bgr(body_ref)) if body_ref else None
    cells = [item | _shot(gates.read_bgr(item['path'])) for item in items]
    faces = any(c['face'] for c in cells)
    aspect = statistics.median(c['im'].width / c['im'].height for c in cells)
    tall = aspect < 1

    def draw(page, cols, c):
        inner = c - 2 * PAD
        # 横图：两张脸并排放在画面下面。竖图：两张脸上下叠在画面右边。
        fh = (inner - GAP / 2) / (aspect + 0.5) if tall and faces else inner / aspect
        fw = fh * aspect
        crop = (fh - GAP) / 2 if tall and faces else (inner - GAP) / 2

        def cell(page, x, y, item):
            y = page.label(x, y, inner, item)
            page.picture(x, y, fw, fh, item['im'])
            if faces:
                ax, ay = (x + fw + GAP, y) if tall else (x, y + fh + GAP)
                bx, by = (ax, ay + crop + GAP) if tall else (ax + crop + GAP, ay)
                page.picture(ax, ay, crop, crop, ref['face'], _face_tag('母图', ref['face'], crop * page.k), ref['why'])
                page.picture(bx, by, crop, crop, item['face'],
                             _face_tag(item['label'], item['face'], crop * page.k), item['why'])
            y += fh + (0 if tall or not faces else crop + GAP) + 8
            if not faces:
                y = page.lines(x, y, [item['why']], SMALL, DIM)
            if item['faces'] > 1:
                y = page.lines(x, y, _wrap(f'测到 {item["faces"]} 张脸，放大的是最大的一张', inner, SMALL), SMALL, DIM)
            return page.notes(x, y, inner, item)

        def left(page, x, y, columns):
            top = y
            y = page.lines(x, y, ['母图'], 48, bold=True)
            y = page.lines(x, y, ['脸以这张为准'], SMALL, DIM) + 6
            whole = crop * ref['im'].height / ref['im'].width
            page.picture(x, y, crop, whole, ref['im'])
            page.picture(x, y + whole + GAP, crop, crop, ref['face'],
                         _face_tag('母图', ref['face'], crop * page.k), ref['why'])
            y += whole + GAP + crop
            if not body:
                return crop, y
            end = y
            if columns == 2:
                x, y = x + crop + GAP, top
            else:
                y += GAP
            y = page.lines(x, y, ['身材参考'], 48, bold=True)
            y = page.lines(x, y, ['只看身材，不看脸'], SMALL, DIM) + 6
            if columns == 2:
                high = min(end - y, crop * 1.4 * body.height / body.width)
                wide = max(high * body.width / body.height, _width('只看身材，不看脸', SMALL))
                page.picture(x, y, wide, high, body)
                return crop + GAP + wide, max(end, y + high)
            high = crop * body.height / body.width
            page.picture(x, y, crop, high, body)
            return crop, y + high

        rows = [cells[i:i + cols] for i in range(0, len(cells), cols)]
        highs = [max(cell(_Page(), 0, 0, item) for item in row) + 2 * PAD for row in rows]
        need = sum(highs) + GAP * (len(rows) - 1)
        columns = 1 if left(_Page(), 0, 0, 1)[1] <= need else 2
        lw, lh = left(_Page(), 0, 0, columns)
        w = round(lw + GAP + cols * c + (cols - 1) * GAP)
        y = page.head(w, f'{token}　{shot}　{question}', spec)
        left(page, MARGIN, y, columns)
        bottom = y + max(need, lh)
        for row, high in zip(rows, highs):
            for i, item in enumerate(row):
                x = MARGIN + lw + GAP + i * (c + GAP)
                page.panel(x, y, c, high)
                cell(page, x + PAD, y + PAD, item)
            y += high + GAP
        return w + 2 * MARGIN, round(page.foot(bottom, w, ORDER))

    return _render(draw, _grid(len(cells), range(1600, 519, -20)), _cap(len(cells)), out)


def clips(out: Path, *, token: str, shot: str, anchor: Path, items: list[dict],
          question: str, spec: list[str]) -> Path:
    ref = _shot(gates.read_bgr(anchor))
    cells = []
    for item in items:
        picks, n, fps = _clip(item['path'], 0.5)
        frames = [_shot(bgr) | {'at': f'{i / fps:.1f} 秒'} for i, bgr in picks]
        frames[-1]['at'] += ' 尾帧'
        cells.append(item | {'frames': frames, 'play': f'正常速度看这条（{n / fps:.1f} 秒）：{Path(item["path"])}'})
    cap = min(LONG_SIDE, 2600 + 500 * len(cells))
    w = cap - 2 * MARGIN
    inner = w - 2 * PAD
    counts = [len(c['frames']) for c in cells]

    def width(side):
        return inner - (820 + 2 * GAP if side else 0)

    def draw(page, per, side):
        """per：图带一行几帧。side：字放在图带右边，不放下面。"""
        band = width(side)

        def cell(page, x, y, item):
            y = page.label(x, y, inner, item)
            y = page.lines(x, y, _wrap(item['play'], inner, BODY, True), bold=True) + 8
            top, frames = y, item['frames']
            fw = (band - (per - 1) * GAP / 2) / per
            fh = fw * frames[0]['im'].height / frames[0]['im'].width
            for i, f in enumerate(frames):
                page.picture(x + i % per * (fw + GAP / 2), y + i // per * (fh + GAP / 2), fw, fh, f['im'], f['at'])
            y += -(-len(frames) // per) * (fh + GAP / 2) + GAP / 2
            if any(f['face'] for f in frames):
                # 每行脸都从母图开始，比的时候不用来回找。
                fit = min(len(frames), int(band // 250) - 1)
                size = min(380, (band - fit * GAP / 2) / (fit + 1))
                for i in range(0, len(frames), fit):
                    page.picture(x, y, size, size, ref['face'], '母图', ref['why'])
                    for j, f in enumerate(frames[i:i + fit], 1):
                        page.picture(x + j * (size + GAP / 2), y, size, size, f['face'], f['at'], f['why'])
                    y += size + GAP / 2
            else:
                y = page.lines(x, y, [frames[0]['why']], SMALL, DIM)
            if side:
                return max(y, page.notes(x + band + 2 * GAP, top - 6, 820, item))
            return page.notes(x, y, inner, item)

        y = page.head(w, f'{token}　{shot}　{question}', spec, WATCH)
        for item in cells:
            high = cell(_Page(), 0, 0, item) + 2 * PAD
            page.panel(MARGIN, y, w, high)
            cell(page, MARGIN + PAD, y + PAD, item)
            y += high + GAP
        return cap, round(page.foot(y - GAP, w, ORDER))

    def worth(per, side):
        slots = sum(-(-n // per) * per for n in counts)
        return width(side) / per * sum(counts) / slots

    options = [(per, side) for per in range(min(5, max(counts)), max(counts) + 1) for side in (False, True)]
    options.sort(key=lambda o: -worth(*o))
    return _render(draw, options, cap, out)


def refs(out: Path, *, token: str, items: list[dict], question: str) -> Path:
    cells = [item | {'im': _image(gates.read_bgr(item['path']))} for item in items]

    def draw(page, cols, c):
        inner = c - 2 * PAD

        def cell(page, x, y, item, box):
            y = page.lines(x, y, [item['key']], 48, bold=True)
            use = f'只管{ROLES[item["role"]]}：{"、".join(item["covers"])}'
            y = page.lines(x, y, _wrap(use, inner)) + 6
            page.picture(x, y, inner, box, item['im'])
            y = page.lines(x, y + box + 8, _wrap(item['note'], inner)) if item['note'] else y + box + 8
            return page.lines(x, y, _wrap(str(item['path']), inner, SMALL), SMALL, DIM)

        w = cols * c + (cols - 1) * GAP
        y = page.head(w, f'{token}　参考图包　{question}')
        for i in range(0, len(cells), cols):
            row = cells[i:i + cols]
            box = max(min(1.5, item['im'].height / item['im'].width) for item in row) * inner
            high = max(cell(_Page(), 0, 0, item, box) for item in row) + 2 * PAD
            for j, item in enumerate(row):
                page.panel(MARGIN + j * (c + GAP), y, c, high)
                cell(page, MARGIN + j * (c + GAP) + PAD, y + PAD, item, box)
            y += high + GAP
        return w + 2 * MARGIN, round(page.foot(y - GAP, w, REFS))

    return _render(draw, _grid(len(cells), range(800, 419, -20)), _cap(len(cells)), out)
