"""LMV 7.0 Float32 Linear-Light Editorial & Finishing Engine (`post.py`).

Implements the single-pass Section 7.8 / 10.2 / 11.1 / 11.2 / Appendix A15 pipeline:
  1. Decode `candidate.mp4` (`yuv444p` BT.709), crop to `1920x1080` (`y=4` on `1920x1088`;
     `crop=2304:1296:0:24` + Lanczos downscale on T4 `2304x1344`).
  2. Exact sRGB (`iec61966-2-1`) EOTF (`srgb_to_linear`) -> linear float32.
  3. Frame mapping (`map` polyline, hard-enforcing 1:1 forward monotonic on singing shots),
     shot exposure/gain match (`2**exposure_ev * gain`), and continuous highlight rolloff
     above `0.8`: `0.8 + 0.2 * (1 - exp(-(x - 0.8) / 0.2))`.
  4. Linear-light compositing (`stage == 'composite'`):
     - Premultiplied EXR `over` (rolling off unpremultiplied color > 0.8 before compositing).
     - Exponential `light` blend: `h = 1 - exp(-max(L, 0)); out = bg + h * max(1 - bg, 0)`.
     - Ground shadow `multiply`.
     - Person matte holdout (`matte` present, indexed by source clip frame).
     - `verify_exterior_delta(before_lin, after_lin, mask)` enforcing `<= 1/1023` outside mask.
  5. Single-pass Appendix A15 `cover(W, H, th, dx, dy, pad=4)` + `move(s, k, th, dx, dy)`
     (`cv2.warpAffine` `INTER_LANCZOS4`, `BORDER_CONSTANT` black, clamped to `3x3` `erode`..`dilate`
     `INTER_LINEAR` bounds) + damped shake + centered linear transitions + optional DIS optical-flow
     linear directional blur (face-masked to 20-30%).
  6. Linear optical chain (driven by un-clamped highlight source): halation (threshold 0.7,
     sigma 10, warm red-orange `0.60/0.18/0.05`, exponential screen add), bloom (threshold 0.9,
     dual-sigma, 0.25), subtle edge chromatic aberration (`<= 0.5 px`, 0 at center), gentle
     float32 vignette, clamp/rolloff into `[0, 1]`.
  7. Exact sRGB OETF (`linear_to_srgb`) -> display `[0, 1]`.
  8. `.cube` 3D LUT trilinear interpolation (`lut_input == 'display'`, size `>= 33`, verified
     against identity LUT `<= 1/1023`).
  9. Optional `--clean-out` branch BEFORE graphics, then display-domain straight-alpha graphics
     overlay (`stage == 'graphics'`, clearing `alpha <= 2/255` to `0`, supporting synchronized
     `matte` text-behind-person holdout) and `--mode preview` `"粗剪，未验收"` watermark.
 10. Luminance-weighted per-frame film grain (`strength ~0.018`, midtone-peaked, 25% chroma,
     uniquely seeded per frame) + 10-bit triangular PDF dither -> pipe `yuv444p10le` into FFmpeg
     `prores_ks -profile:v 4444 -vendor apl0` with BT.709 `setparams` and untouched master WAV
     (`pcm_s24le`, or `pcm_f32le` when master WAV is 32-bit float).

UTF-8 no BOM, strict LF, Windows Python 3.12+, stdlib + `system\\qc\\lib312` (`numpy`, `cv2`).
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess as sp
import sys
from typing import Any, Mapping, Sequence

TOOLS_DIR = Path(__file__).resolve().parent
ROOT = TOOLS_DIR.parents[1]
QC_LIB = ROOT / "system" / "qc" / "lib312"

for _p in (str(TOOLS_DIR), str(QC_LIB)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cv2  # type: ignore[import-not-found]
import numpy as np  # type: ignore[import-not-found]

import job_proc
import state_db

os.environ.update(job_proc.temp_env(ROOT))

FFMPEG_BIN = ROOT / "system" / "media" / "bin" / "ffmpeg.exe"
FFPROBE_BIN = ROOT / "system" / "media" / "bin" / "ffprobe.exe"
REGISTRY_PATH = ROOT / "system" / "config" / "registry.json"
LICENSES_DATA_PATH = ROOT / "system" / "skills" / "live-action-mv" / "data" / "licenses.json"

_FORBIDDEN_WRITE_DRIVES: frozenset[str] = frozenset(site_policy.DRIVES)
_PROTECTED_ROOT_SUBDIRS: tuple[str, ...] = (
    *site_policy.ROOT_DIRS,
    ".planning",
    "assets",
    "archive",
    "system",
    ".claude",
    ".agents",
    ".codex",
)
_PROTECTED_SEGMENT_SUBSTRINGS: tuple[str, ...] = (
    *site_policy.PART_SUBSTRINGS_LOW,
    *site_policy.ROOT_DIRS_LOW,
)
_WINDOWS_RESERVED_STEMS: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)

ALLOWED_CUT_REASONS: frozenset[str] = frozenset(
    {"动作中切", "舞句切", "换气切", "鼓回来切", "匹配剪", "视线切"}
)
ALLOWED_TRANSITIONS: frozenset[str] = frozenset(
    {
        "cut",
        "whip",
        "occlude",
        "flash_white",
        "cross_zoom",
        "film_burn",
        "dissolve",
        "dip_to_black",
        "graphic_wipe",
    }
)
PREVIEW_WATERMARK_TEXT = "粗剪，未验收"


# ---------------------------------------------------------------------------
# Color Transfer, Highlight Rolloff & Appendix A15 Transform Math
# ---------------------------------------------------------------------------


def srgb_to_linear(v: np.ndarray) -> np.ndarray:
    """Exact IEC 61966-2-1 sRGB EOTF (`display [0,1] -> linear float32`)."""
    vf = np.asarray(v, dtype=np.float32)
    sign = np.sign(vf)
    a = np.abs(vf)
    lin = np.where(a <= 0.04045, a / np.float32(12.92), np.power((a + np.float32(0.055)) / np.float32(1.055), np.float32(2.4)))
    return (sign * lin).astype(np.float32, copy=False)


def linear_to_srgb(x: np.ndarray) -> np.ndarray:
    """Exact IEC 61966-2-1 sRGB OETF (`linear float32 -> display [0,1]`)."""
    xf = np.maximum(np.asarray(x, dtype=np.float32), np.float32(0.0))
    disp = np.where(
        xf <= 0.0031308,
        np.float32(12.92) * xf,
        np.float32(1.055) * np.power(xf, np.float32(1.0 / 2.4)) - np.float32(0.055),
    )
    return disp.astype(np.float32, copy=False)


def highlight_rolloff(x: np.ndarray, knee: float = 0.8) -> np.ndarray:
    """Continuous highlight rolloff above `knee=0.8`: `0.8 + 0.2 * (1 - exp(-(x - 0.8) / 0.2))`."""
    xf = np.asarray(x, dtype=np.float32)
    k = np.float32(knee)
    span = np.float32(1.0 - knee)
    over = np.maximum(xf - k, np.float32(0.0))
    rolled = k + span * (np.float32(1.0) - np.exp(-over / span))
    return np.where(xf <= k, xf, rolled).astype(np.float32, copy=False)


def cover(W: int | float, H: int | float, th: float, dx: float, dy: float, pad: float = 4) -> float:
    """Exact Appendix A15 minimum zoom scale covering all four corners plus `pad` safety margin."""
    c, r = abs(math.cos(th)), abs(math.sin(th))
    w, h = W / 2 + abs(dx) + pad, H / 2 + abs(dy) + pad
    return max((w * c + h * r) / (W / 2), (h * c + w * r) / (H / 2))


def move(s: np.ndarray, k: float, th: float, dx: float, dy: float) -> np.ndarray:
    """Exact Appendix A15 anti-ringing single-pass Lanczos4 affine transform in linear float32."""
    H, W = s.shape[:2]
    c, r = k * math.cos(th), k * math.sin(th)
    cx, cy = (W - 1) / 2, (H - 1) / 2
    M = np.array([[c, -r, cx - c * cx + r * cy + dx], [r, c, cy - r * cx - c * cy + dy]], np.float64)
    K = np.ones((3, 3), np.uint8)
    f = lambda im, q: cv2.warpAffine(im, M, (W, H), flags=q, borderMode=cv2.BORDER_CONSTANT)
    return np.clip(
        f(s, cv2.INTER_LANCZOS4),
        f(cv2.erode(s, K), cv2.INTER_LINEAR),
        f(cv2.dilate(s, K), cv2.INTER_LINEAR),
    )


# ---------------------------------------------------------------------------
# Section 10.2 / 10.9 Compositing & Exterior Delta Verification
# ---------------------------------------------------------------------------


def verify_exterior_delta(
    before_lin: np.ndarray,
    after_lin: np.ndarray,
    mask: np.ndarray,
    *,
    max_delta: float = 1.0 / 1023.0,
) -> dict[str, Any]:
    """Verify pixel delta outside `mask > 0` does not exceed `1/1023` (1 10-bit code, Section 10.9 #1)."""
    b_lin = np.asarray(before_lin, dtype=np.float32)
    a_lin = np.asarray(after_lin, dtype=np.float32)
    if b_lin.shape != a_lin.shape:
        raise ValueError(f"verify_exterior_delta shape mismatch: {b_lin.shape} vs {a_lin.shape}")

    m = np.asarray(mask)
    if m.ndim == 3 and m.shape[2] == 1:
        m = m[..., 0]
    elif m.ndim == 3:
        m = np.max(m, axis=2)
    if m.shape != b_lin.shape[:2]:
        raise ValueError(f"verify_exterior_delta mask shape mismatch: {m.shape} vs {b_lin.shape[:2]}")

    outside = ~(m > 0)
    outside_px = int(np.count_nonzero(outside))
    if outside_px == 0:
        return {
            "ok": True,
            "outside_pixels": 0,
            "max_linear_delta": 0.0,
            "max_display_delta": 0.0,
            "max_codes_10bit": 0.0,
        }

    lin_diff = np.abs(a_lin[outside] - b_lin[outside])
    max_lin = float(np.max(lin_diff))
    disp_diff = np.abs(linear_to_srgb(a_lin[outside]) - linear_to_srgb(b_lin[outside]))
    max_disp = float(np.max(disp_diff))
    max_codes = max(max_lin, max_disp) * 1023.0
    ok = (max_lin <= max_delta + 1e-7) and (max_disp <= max_delta + 1e-7)
    res = {
        "ok": ok,
        "outside_pixels": outside_px,
        "max_linear_delta": max_lin,
        "max_display_delta": max_disp,
        "max_codes_10bit": max_codes,
    }
    if not ok:
        raise ValueError(
            f"E_COMPOSITE_EXTERIOR_DELTA: 特效遮罩外像素最大差 {max_codes:.4f} 码值 > 1.0 (10.9 #1)"
        )
    return res


def composite_linear_layer(
    bg_lin: np.ndarray,
    fg_rgba: np.ndarray,
    *,
    alpha_mode: str,
    domain: str,
    blend: str,
    person_matte: np.ndarray | None = None,
    bg_hot: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]:
    """Composite one `stage == 'composite'` layer in linear float32 with optional person holdout.

    Returns `(out_lin, out_hot, effective_mask, exterior_check_result)`.
    """
    if alpha_mode not in ("premultiplied", "straight"):
        raise ValueError(f"Unsupported composite alpha={alpha_mode!r}")
    if domain not in ("linear", "display"):
        raise ValueError(f"Unsupported composite domain={domain!r}")
    if blend not in ("over", "light", "multiply"):
        raise ValueError(f"Unsupported composite blend={blend!r}")

    bg = np.asarray(bg_lin, dtype=np.float32)
    hot_base = np.asarray(bg if bg_hot is None else bg_hot, dtype=np.float32)
    rgba = np.asarray(fg_rgba, dtype=np.float32)
    fg_rgb = rgba[..., :3]
    fg_a = np.clip(rgba[..., 3:4], np.float32(0.0), np.float32(1.0))

    if domain == "display":
        if alpha_mode == "premultiplied":
            safe_a = np.maximum(fg_a, np.float32(1e-6))
            unpre_disp = np.where(fg_a > 1e-6, fg_rgb / safe_a, np.float32(0.0))
            fg_rgb = srgb_to_linear(unpre_disp) * fg_a
        else:
            fg_rgb = srgb_to_linear(fg_rgb)

    if blend == "over":
        active = (fg_a[..., 0] > 0) | (np.max(np.abs(fg_rgb), axis=-1) > 0)
        if alpha_mode == "premultiplied":
            safe_a = np.maximum(fg_a, np.float32(1e-6))
            unpre = np.where(fg_a > 1e-6, fg_rgb / safe_a, np.float32(0.0))
            fg_rolled = np.where(fg_a > 1e-6, highlight_rolloff(unpre, 0.8) * fg_a, np.float32(0.0))
            fg_hot_pre = np.maximum(fg_rgb, np.float32(0.0))
        else:
            fg_rolled = highlight_rolloff(np.maximum(fg_rgb, np.float32(0.0)), 0.8) * fg_a
            fg_hot_pre = np.maximum(fg_rgb, np.float32(0.0)) * fg_a
        comp = fg_rolled + bg * (np.float32(1.0) - fg_a)
        comp_hot = fg_hot_pre + hot_base * (np.float32(1.0) - fg_a)
    elif blend == "light":
        light_src = np.maximum(fg_rgb, np.float32(0.0))
        if alpha_mode == "straight":
            light_src = light_src * fg_a
        active = np.max(light_src, axis=-1) > 0
        h = np.float32(1.0) - np.exp(-light_src)
        comp = bg + h * np.maximum(np.float32(1.0) - bg, np.float32(0.0))
        comp_hot = hot_base + light_src
    else:
        # multiply (ground contact shadow)
        active = fg_a[..., 0] > 0
        if alpha_mode == "premultiplied":
            safe_a = np.maximum(fg_a, np.float32(1e-6))
            unpre = np.clip(np.where(fg_a > 1e-6, fg_rgb / safe_a, np.float32(1.0)), np.float32(0.0), np.float32(1.0))
            factor = (np.float32(1.0) - fg_a) + unpre * fg_a
        else:
            factor = (np.float32(1.0) - fg_a) + np.clip(fg_rgb, np.float32(0.0), np.float32(1.0)) * fg_a
        comp = bg * factor
        comp_hot = hot_base * factor

    if person_matte is not None:
        m = np.asarray(person_matte, dtype=np.float32)
        if m.ndim == 2:
            m = m[..., None]
        m = np.clip(m, np.float32(0.0), np.float32(1.0))
        active = active & (m[..., 0] < np.float32(1.0))
        comp = comp * (np.float32(1.0) - m) + bg * m
        comp_hot = comp_hot * (np.float32(1.0) - m) + hot_base * m

    # Guarantee exact zero modification outside effective mask
    act3 = active[..., None]
    out_lin = np.where(act3, comp, bg).astype(np.float32, copy=False)
    out_hot = np.where(act3, comp_hot, hot_base).astype(np.float32, copy=False)
    ext_report = verify_exterior_delta(bg, out_lin, active)
    return out_lin, out_hot, active, ext_report


def composite_display_graphics(
    bg_disp: np.ndarray,
    fg_rgba: np.ndarray,
    *,
    alpha_mode: str = "straight",
    person_matte: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Composite one `stage == 'graphics'` layer in display `[0,1]`, clearing `alpha <= 2/255` to `0`."""
    bg = np.asarray(bg_disp, dtype=np.float32)
    rgba = np.asarray(fg_rgba, dtype=np.float32)
    rgb = rgba[..., :3]
    a = np.clip(rgba[..., 3:4], np.float32(0.0), np.float32(1.0))

    if alpha_mode == "premultiplied":
        safe_a = np.maximum(a, np.float32(1e-6))
        rgb = np.where(a > 1e-6, np.clip(rgb / safe_a, np.float32(0.0), np.float32(1.0)), np.float32(0.0))
    elif alpha_mode != "straight":
        raise ValueError(f"Unsupported graphics alpha={alpha_mode!r}")

    # Section 10.2: clear residual ghost alpha <= 2/255 to 0
    a = np.where(a <= np.float32(2.0 / 255.0), np.float32(0.0), a)
    active = a[..., 0] > 0
    overlaid = rgb * a + bg * (np.float32(1.0) - a)

    if person_matte is not None:
        m = np.asarray(person_matte, dtype=np.float32)
        if m.ndim == 2:
            m = m[..., None]
        m = np.clip(m, np.float32(0.0), np.float32(1.0))
        active = active & (m[..., 0] < np.float32(1.0))
        overlaid = overlaid * (np.float32(1.0) - m) + bg * m

    out = np.where(active[..., None], np.clip(overlaid, np.float32(0.0), np.float32(1.0)), bg)
    return out.astype(np.float32, copy=False), active


# ---------------------------------------------------------------------------
# .cube 3D LUT Parser, Identity Verifier & Vectorized Trilinear Interpolator
# ---------------------------------------------------------------------------


def parse_cube_lut(cube_path: str | os.PathLike[str]) -> tuple[int, np.ndarray, np.ndarray, np.ndarray]:
    """Parse an Adobe/Resolve `.cube` 3D LUT (`size >= 33`), returning `(size, lut[B,G,R,3], dmin, dmax)`."""
    path = Path(cube_path)
    if not path.is_file():
        raise FileNotFoundError(f"Missing .cube LUT file: {path}")

    size: int | None = None
    domain_min = np.array([0.0, 0.0, 0.0], dtype=np.float32)
    domain_max = np.array([1.0, 1.0, 1.0], dtype=np.float32)
    rows: list[list[float]] = []

    with path.open("r", encoding="utf-8") as f:
        for line_no, raw in enumerate(f, 1):
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            up = s.upper()
            if up.startswith("TITLE"):
                continue
            if up.startswith("LUT_1D_SIZE"):
                raise ValueError(f"{path.name}:{line_no}: 1D LUT is not supported (expected 3D .cube >= 33)")
            if up.startswith("LUT_3D_SIZE"):
                parts = s.split()
                if len(parts) != 2 or not parts[1].isdigit():
                    raise ValueError(f"{path.name}:{line_no}: invalid LUT_3D_SIZE line: {s!r}")
                size = int(parts[1])
                continue
            if up.startswith("DOMAIN_MIN"):
                vals = [float(x) for x in s.split()[1:]]
                if len(vals) != 3:
                    raise ValueError(f"{path.name}:{line_no}: invalid DOMAIN_MIN")
                domain_min = np.array(vals, dtype=np.float32)
                continue
            if up.startswith("DOMAIN_MAX"):
                vals = [float(x) for x in s.split()[1:]]
                if len(vals) != 3:
                    raise ValueError(f"{path.name}:{line_no}: invalid DOMAIN_MAX")
                domain_max = np.array(vals, dtype=np.float32)
                continue
            if up.startswith("LUT_3D_INPUT_RANGE"):
                vals = [float(x) for x in s.split()[1:]]
                if len(vals) == 2:
                    domain_min = np.full(3, vals[0], dtype=np.float32)
                    domain_max = np.full(3, vals[1], dtype=np.float32)
                continue
            parts = s.split()
            if len(parts) != 3:
                raise ValueError(f"{path.name}:{line_no}: invalid RGB triplet in .cube: {s!r}")
            rows.append([float(parts[0]), float(parts[1]), float(parts[2])])

    if size is None:
        raise ValueError(f"{path.name}: missing LUT_3D_SIZE header")
    if size < 33:
        raise ValueError(f"E_LUT_SIZE: {path.name} LUT_3D_SIZE={size} < 33 (Section 11.1 #3 必须 >= 33 格)")
    expected = size * size * size
    if len(rows) != expected:
        raise ValueError(f"{path.name}: expected {expected} RGB rows for size {size}, got {len(rows)}")
    if np.any(domain_max <= domain_min):
        raise ValueError(f"{path.name}: invalid DOMAIN_MIN/DOMAIN_MAX")

    lut = np.asarray(rows, dtype=np.float32).reshape((size, size, size, 3))
    return size, lut, domain_min, domain_max


def apply_lut3d_trilinear(
    rgb_disp: np.ndarray,
    lut: np.ndarray,
    *,
    domain_min: np.ndarray | None = None,
    domain_max: np.ndarray | None = None,
    strength: float = 1.0,
) -> np.ndarray:
    """Apply float32 trilinear 3D LUT interpolation in display `[0, 1]` domain."""
    disp = np.asarray(rgb_disp, dtype=np.float32)
    n = int(lut.shape[0])
    if lut.shape != (n, n, n, 3):
        raise ValueError(f"Invalid 3D LUT array shape: {lut.shape}")
    if strength <= 0.0:
        return np.clip(disp, np.float32(0.0), np.float32(1.0))

    dmin = np.zeros(3, dtype=np.float32) if domain_min is None else np.asarray(domain_min, dtype=np.float32)
    dmax = np.ones(3, dtype=np.float32) if domain_max is None else np.asarray(domain_max, dtype=np.float32)
    norm = np.clip((disp - dmin) / (dmax - dmin), np.float32(0.0), np.float32(1.0)) * np.float32(n - 1)

    rf = norm[..., 0]
    gf = norm[..., 1]
    bf = norm[..., 2]

    r0 = np.minimum(rf.astype(np.int32), n - 2)
    g0 = np.minimum(gf.astype(np.int32), n - 2)
    b0 = np.minimum(bf.astype(np.int32), n - 2)

    dr = (rf - r0)[..., None]
    dg = (gf - g0)[..., None]
    db = (bf - b0)[..., None]

    c000 = lut[b0, g0, r0]
    c100 = lut[b0, g0, r0 + 1]
    c010 = lut[b0, g0 + 1, r0]
    c110 = lut[b0, g0 + 1, r0 + 1]
    c001 = lut[b0 + 1, g0, r0]
    c101 = lut[b0 + 1, g0, r0 + 1]
    c011 = lut[b0 + 1, g0 + 1, r0]
    c111 = lut[b0 + 1, g0 + 1, r0 + 1]

    c00 = c000 + dr * (c100 - c000)
    c10 = c010 + dr * (c110 - c010)
    c01 = c001 + dr * (c101 - c001)
    c11 = c011 + dr * (c111 - c011)
    c0 = c00 + dg * (c10 - c00)
    c1 = c01 + dg * (c11 - c01)
    mapped = c0 + db * (c1 - c0)

    if strength < 1.0:
        out = disp + np.float32(strength) * (mapped - disp)
    else:
        out = mapped
    return np.clip(out, np.float32(0.0), np.float32(1.0)).astype(np.float32, copy=False)


def build_identity_lut(size: int = 33) -> np.ndarray:
    """Build an exact in-memory `size x size x size` identity LUT `[B, G, R, 3]`."""
    if size < 33:
        raise ValueError("Identity LUT size must be >= 33")
    axis = np.linspace(0.0, 1.0, size, dtype=np.float32)
    bb, gg, rr = np.meshgrid(axis, axis, axis, indexing="ij")
    return np.stack([rr, gg, bb], axis=-1)


def verify_identity_lut(size: int = 33) -> float:
    """Verify trilinear LUT interpolation on an identity grid has error `<= 1/1023` (Section 11.1 #3)."""
    id_lut = build_identity_lut(size)
    rng = np.random.default_rng(20261220)
    probe = rng.random((64, 64, 3), dtype=np.float32)
    out = apply_lut3d_trilinear(probe, id_lut, strength=1.0)
    err = float(np.max(np.abs(out - probe)))
    if err > (1.0 / 1023.0):
        raise RuntimeError(f"Identity LUT self-check failed: max error {err * 1023:.4f} codes > 1.0")
    return err


# ---------------------------------------------------------------------------
# DIS Optical-Flow Linear Directional Blur, Optical Chain, Grain & Dither
# ---------------------------------------------------------------------------


def directional_flow_blur(
    prev_lin: np.ndarray,
    curr_lin: np.ndarray,
    *,
    shutter: float = 0.5,
    samples: int = 7,
    face_boxes: Sequence[Sequence[float]] | None = None,
    face_keep: float = 0.25,
    max_flow_px: float = 48.0,
    fb_err_limit_px: float = 3.5,
) -> np.ndarray:
    """Section 7.7 DIS optical-flow linear-light directional blur with face protection & occlusion fallback."""
    if shutter <= 0.0 or samples <= 1:
        return np.asarray(curr_lin, dtype=np.float32)

    p_lin = np.asarray(prev_lin, dtype=np.float32)
    c_lin = np.asarray(curr_lin, dtype=np.float32)
    H, W = c_lin.shape[:2]

    p_disp = linear_to_srgb(np.clip(p_lin, 0.0, 1.0))
    c_disp = linear_to_srgb(np.clip(c_lin, 0.0, 1.0))
    p_u8 = np.clip(
        np.rint((0.2126 * p_disp[..., 0] + 0.7152 * p_disp[..., 1] + 0.0722 * p_disp[..., 2]) * 255.0),
        0,
        255,
    ).astype(np.uint8)
    c_u8 = np.clip(
        np.rint((0.2126 * c_disp[..., 0] + 0.7152 * c_disp[..., 1] + 0.0722 * c_disp[..., 2]) * 255.0),
        0,
        255,
    ).astype(np.uint8)

    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    flow_fwd = dis.calc(p_u8, c_u8, None)  # p -> c
    flow_bwd = dis.calc(c_u8, p_u8, None)  # c -> p

    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    # Forward-backward consistency at pixel (x, y) in curr frame
    px_prev = xx + flow_bwd[..., 0]
    py_prev = yy + flow_bwd[..., 1]
    fwd_at_prev_x = cv2.remap(flow_fwd[..., 0], px_prev, py_prev, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    fwd_at_prev_y = cv2.remap(flow_fwd[..., 1], px_prev, py_prev, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    fb_err = np.hypot(flow_bwd[..., 0] + fwd_at_prev_x, flow_bwd[..., 1] + fwd_at_prev_y)

    vx = -flow_bwd[..., 0]
    vy = -flow_bwd[..., 1]
    mag = np.hypot(vx, vy)
    reliable = ((fb_err <= fb_err_limit_px) & (mag <= max_flow_px)).astype(np.float32)

    atten = reliable * np.float32(shutter)
    if face_boxes:
        keep = float(np.clip(face_keep, 0.20, 0.30))
        face_mask = np.ones((H, W), dtype=np.float32)
        for bx in face_boxes:
            if len(bx) >= 4:
                x0, y0, x1, y1 = [float(v) for v in bx[:4]]
                if max(x1, y1) <= 1.5:
                    x0, x1 = x0 * W, x1 * W
                    y0, y1 = y0 * H, y1 * H
                ix0, iy0 = max(0, int(round(x0))), max(0, int(round(y0)))
                ix1, iy1 = min(W, int(round(x1))), min(H, int(round(y1)))
                if ix1 > ix0 and iy1 > iy0:
                    face_mask[iy0:iy1, ix0:ix1] = keep
        face_mask = cv2.GaussianBlur(face_mask, (0, 0), sigmaX=8.0, sigmaY=8.0)
        atten = atten * face_mask

    dx = vx * atten
    dy = vy * atten
    if float(np.max(np.hypot(dx, dy))) < 0.15:
        return c_lin

    acc = np.zeros_like(c_lin, dtype=np.float32)
    offsets = np.linspace(-0.5, 0.5, int(samples), dtype=np.float32)
    for t_off in offsets:
        mx = xx + t_off * dx
        my = yy + t_off * dy
        acc += cv2.remap(c_lin, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return (acc / np.float32(len(offsets))).astype(np.float32, copy=False)


class _OpticalGeometryCache:
    """Precomputed per-resolution float32 grids for subtle edge CA and float32 vignette."""

    def __init__(self, W: int, H: int, ca_px: float, vignette_strength: float) -> None:
        self.key = (W, H, round(ca_px, 5), round(vignette_strength, 5))
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        cx, cy = (W - 1) * 0.5, (H - 1) * 0.5
        nx = (xx - cx) / max(cx, 1.0)
        ny = (yy - cy) / max(cy, 1.0)
        r = np.hypot(nx, ny) / math.sqrt(2.0)  # 0 at center, 1 at corners

        # Subtle edge CA: strictly 0 inside r <= 0.45 (center & face), rising smoothly to <= 0.5 px at corners
        if ca_px > 0.0:
            edge_w = np.clip((r - 0.45) / 0.55, 0.0, 1.0) ** 2
            unit_x = np.where(r > 1e-6, (xx - cx) / np.maximum(np.hypot(xx - cx, yy - cy), 1e-6), 0.0)
            unit_y = np.where(r > 1e-6, (yy - cy) / np.maximum(np.hypot(xx - cx, yy - cy), 1e-6), 0.0)
            shift = np.float32(min(ca_px, 0.5)) * edge_w
            self.r_map_x = (xx + unit_x * shift).astype(np.float32)
            self.r_map_y = (yy + unit_y * shift).astype(np.float32)
            self.b_map_x = (xx - unit_x * shift).astype(np.float32)
            self.b_map_y = (yy - unit_y * shift).astype(np.float32)
        else:
            self.r_map_x = self.r_map_y = self.b_map_x = self.b_map_y = None

        # Gentle float32 vignette (never 8-bit FFmpeg vignette!)
        if vignette_strength > 0.0:
            v_falloff = np.clip((r * r - 0.25) / 0.75, 0.0, 1.0) ** 1.5
            self.vignette = (1.0 - float(vignette_strength) * v_falloff)[..., None].astype(np.float32)
        else:
            self.vignette = None


def apply_optical_chain(
    lin_base: np.ndarray,
    lin_hot: np.ndarray | None = None,
    *,
    halation: bool = True,
    bloom_strength: float = 0.25,
    ca_px: float = 0.35,
    vignette_strength: float = 0.05,
    cache: _OpticalGeometryCache | None = None,
) -> np.ndarray:
    """Section 11.2 linear-light optical chain (halation, bloom, <=0.5px edge CA, float32 vignette)."""
    lin = np.maximum(np.asarray(lin_base, dtype=np.float32), np.float32(0.0))
    hot = np.maximum(np.asarray(lin if lin_hot is None else lin_hot, dtype=np.float32), np.float32(0.0))
    H, W = lin.shape[:2]

    if ca_px > 0.5:
        raise ValueError(f"chromatic_aberration_px={ca_px} exceeds Section 11.2 limit of 0.5 px")

    # 1. Halation: threshold 0.7 in linear light from un-clamped highlight source, sigma 10, warm red-orange
    if halation:
        hal_src = np.maximum(hot - np.float32(0.7), np.float32(0.0))
        if float(np.max(hal_src)) > 0.0:
            hal_blur = cv2.GaussianBlur(hal_src, (0, 0), sigmaX=10.0, sigmaY=10.0)
            hal_rgb = np.empty_like(hal_blur)
            hal_rgb[..., 0] = hal_blur[..., 0] * np.float32(0.60)
            hal_rgb[..., 1] = hal_blur[..., 1] * np.float32(0.18)
            hal_rgb[..., 2] = hal_blur[..., 2] * np.float32(0.05)
            h_hal = np.float32(1.0) - np.exp(-np.maximum(hal_rgb, np.float32(0.0)))
            lin = lin + h_hal * np.maximum(np.float32(1.0) - lin, np.float32(0.0))

    # 2. Bloom: threshold 0.9 in linear light, dual-sigma (6 & 24), strength 0.25, exponential soft screen
    if bloom_strength > 0.0:
        blm_src = np.maximum(hot - np.float32(0.9), np.float32(0.0))
        if float(np.max(blm_src)) > 0.0:
            b1 = cv2.GaussianBlur(blm_src, (0, 0), sigmaX=6.0, sigmaY=6.0)
            b2 = cv2.GaussianBlur(blm_src, (0, 0), sigmaX=24.0, sigmaY=24.0)
            blm_light = np.float32(bloom_strength) * (np.float32(0.6) * b1 + np.float32(0.4) * b2)
            h_blm = np.float32(1.0) - np.exp(-np.maximum(blm_light, np.float32(0.0)))
            lin = lin + h_blm * np.maximum(np.float32(1.0) - lin, np.float32(0.0))

    geom = cache if (cache is not None and cache.key == (W, H, round(ca_px, 5), round(vignette_strength, 5))) else _OpticalGeometryCache(W, H, ca_px, vignette_strength)

    # 3. Subtle edge chromatic aberration (0 at center/face, <= 0.5 px at corners)
    if geom.r_map_x is not None and geom.b_map_x is not None:
        r_ch = cv2.remap(lin[..., 0], geom.r_map_x, geom.r_map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        b_ch = cv2.remap(lin[..., 2], geom.b_map_x, geom.b_map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        lin = np.stack([r_ch, lin[..., 1], b_ch], axis=-1)

    # 4. Gentle float32 vignette
    if geom.vignette is not None:
        lin = lin * geom.vignette

    # 5. Soft rolloff if anything exceeded 1.0, then clamp into [0, 1]
    if float(np.max(lin)) > 1.0:
        lin = np.where(lin > 1.0, highlight_rolloff(lin, 0.8), lin)
    return np.clip(lin, np.float32(0.0), np.float32(1.0)).astype(np.float32, copy=False)


def apply_film_grain(
    rgb_disp: np.ndarray,
    *,
    strength: float = 0.018,
    frame_index: int = 0,
    base_seed: int = 7007,
) -> np.ndarray:
    """Section 11.2 luminance-weighted per-frame film grain (midtone-peaked, 25% chroma, unique per frame)."""
    disp = np.asarray(rgb_disp, dtype=np.float32)
    if strength <= 0.0:
        return np.clip(disp, np.float32(0.0), np.float32(1.0))

    H, W = disp.shape[:2]
    rng = np.random.default_rng(int(base_seed) + int(frame_index) * 104729)
    luma = np.clip(
        np.float32(0.2126) * disp[..., 0] + np.float32(0.7152) * disp[..., 1] + np.float32(0.0722) * disp[..., 2],
        np.float32(0.0),
        np.float32(1.0),
    )
    # Midtone-peaked envelope: 0 at pure black (no dark snow!) and 0 at pure white, 1.0 at midtone 0.5
    weight = np.power(np.maximum(np.float32(4.0) * luma * (np.float32(1.0) - luma), np.float32(0.0)), np.float32(0.75))

    mono = rng.standard_normal((H, W, 1), dtype=np.float32)
    chroma = rng.standard_normal((H, W, 3), dtype=np.float32)
    grain = (np.float32(0.75) * mono + np.float32(0.25) * chroma) * (np.float32(strength) * weight[..., None])
    return np.clip(disp + grain, np.float32(0.0), np.float32(1.0)).astype(np.float32, copy=False)


def rgb_display_to_yuv444p10le_bytes(
    rgb_disp: np.ndarray,
    *,
    frame_index: int = 0,
    dither_seed: int = 91907,
) -> bytes:
    """Convert display `[0,1]` RGB float32 to BT.709 TV-range 10-bit `yuv444p10le` with triangular PDF dither."""
    disp = np.clip(np.asarray(rgb_disp, dtype=np.float32), np.float32(0.0), np.float32(1.0))
    H, W = disp.shape[:2]
    R = disp[..., 0]
    G = disp[..., 1]
    B = disp[..., 2]

    Y_norm = np.float32(0.2126) * R + np.float32(0.7152) * G + np.float32(0.0722) * B
    Y_code = np.float32(64.0) + np.float32(876.0) * Y_norm
    Cb_code = np.float32(512.0) + np.float32(896.0 / 1.8556) * (B - Y_norm)
    Cr_code = np.float32(512.0) + np.float32(896.0 / 1.5748) * (R - Y_norm)

    rng = np.random.default_rng(int(dither_seed) + int(frame_index) * 65537)
    tpdf_y = rng.random((H, W), dtype=np.float32) - rng.random((H, W), dtype=np.float32)
    tpdf_cb = rng.random((H, W), dtype=np.float32) - rng.random((H, W), dtype=np.float32)
    tpdf_cr = rng.random((H, W), dtype=np.float32) - rng.random((H, W), dtype=np.float32)

    y_u16 = np.clip(np.rint(Y_code + tpdf_y), 64, 940).astype("<u2")
    cb_u16 = np.clip(np.rint(Cb_code + tpdf_cb), 64, 960).astype("<u2")
    cr_u16 = np.clip(np.rint(Cr_code + tpdf_cr), 64, 960).astype("<u2")
    return y_u16.tobytes() + cb_u16.tobytes() + cr_u16.tobytes()


# ---------------------------------------------------------------------------
# Preview Watermark Renderer ("粗剪，未验收")
# ---------------------------------------------------------------------------

_WATERMARK_CACHE: dict[tuple[int, int, str], np.ndarray] = {}


def _build_watermark_rgba(W: int, H: int, text: str = PREVIEW_WATERMARK_TEXT) -> np.ndarray:
    key = (W, H, text)
    cached = _WATERMARK_CACHE.get(key)
    if cached is not None:
        return cached

    rgba = np.zeros((H, W, 4), dtype=np.float32)
    rendered_pil = False
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore[import-not-found]

        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        font_size = max(28, int(round(min(W, H) * 0.055)))
        font = None
        for cand in (
            r"C:\Windows\Fonts\msyhbd.ttc",
            r"C:\Windows\Fonts\msyh.ttc",
            r"C:\Windows\Fonts\simhei.ttf",
            r"C:\Windows\Fonts\simsun.ttc",
        ):
            if os.path.isfile(cand):
                try:
                    font = ImageFont.truetype(cand, font_size)
                    break
                except OSError:
                    continue
        if font is None:
            font = ImageFont.load_default()

        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        pad_x = max(20, font_size // 2)
        pad_y = max(12, font_size // 3)
        x0 = max(24, W - tw - 2 * pad_x - 36)
        y0 = max(24, int(H * 0.06))
        draw.rectangle([x0, y0, x0 + tw + 2 * pad_x, y0 + th + 2 * pad_y], fill=(16, 16, 16, 176))
        draw.text((x0 + pad_x - bbox[0], y0 + pad_y - bbox[1]), text, font=font, fill=(255, 232, 64, 238))
        rgba = np.asarray(img, dtype=np.float32) / np.float32(255.0)
        rendered_pil = True
    except Exception:
        rendered_pil = False

    if not rendered_pil:
        # High-visibility OpenCV banner fallback if PIL is unavailable
        bw, bh = int(W * 0.34), max(56, int(H * 0.075))
        x0, y0 = W - bw - 36, max(24, int(H * 0.06))
        rgba[y0 : y0 + bh, x0 : x0 + bw, :3] = 0.06
        rgba[y0 : y0 + bh, x0 : x0 + bw, 3] = 0.72
        canvas = np.zeros((bh, bw, 3), dtype=np.uint8)
        cv2.putText(
            canvas,
            "ROUGH CUT PREVIEW",
            (16, int(bh * 0.68)),
            cv2.FONT_HERSHEY_SIMPLEX,
            max(0.8, bh / 54.0),
            (255, 232, 64),
            2,
            cv2.LINE_AA,
        )
        mask = np.max(canvas, axis=-1) > 0
        sub = rgba[y0 : y0 + bh, x0 : x0 + bw]
        sub[mask, :3] = canvas[mask].astype(np.float32) / np.float32(255.0)
        sub[mask, 3] = 0.95

    _WATERMARK_CACHE[key] = rgba
    return rgba


def burn_preview_watermark(rgb_disp: np.ndarray, text: str = PREVIEW_WATERMARK_TEXT) -> np.ndarray:
    """Burn visible `'粗剪，未验收'` preview watermark onto a display `[0, 1]` frame."""
    disp = np.asarray(rgb_disp, dtype=np.float32)
    H, W = disp.shape[:2]
    wm = _build_watermark_rgba(W, H, text)
    a = wm[..., 3:4]
    return np.clip(wm[..., :3] * a + disp * (np.float32(1.0) - a), np.float32(0.0), np.float32(1.0)).astype(
        np.float32, copy=False
    )


# ---------------------------------------------------------------------------
# Path Resolution, Media Probing & Layer / Clip Decoding
# ---------------------------------------------------------------------------


def resolve_media_path(raw_path: str | os.PathLike[str], project_dir: Path) -> Path:
    """Resolve `edit.json` paths per Appendix F.5 #6 (`assets/` & `var/` from `<LMV>`, else `project_dir`)."""
    s = str(raw_path).strip()
    p = Path(s)
    if p.is_absolute():
        return p
    norm = s.replace("\\", "/")
    if norm.startswith(("assets/", "var/", "system/")):
        cand_root = ROOT / norm
        if cand_root.exists() or not (project_dir / norm).exists():
            return cand_root
    return project_dir / p


def is_sequence_pattern(raw_path: str) -> bool:
    s = str(raw_path)
    return bool(re.search(r"#{2,}", s)) or bool(re.search(r"%(?:0?\d+)?d", s))


def expand_sequence_frame_path(pattern_path: Path, frame_num: int) -> Path:
    s = str(pattern_path)
    m = re.search(r"(#{2,})", s)
    if m is not None:
        width = len(m.group(1))
        return Path(s[: m.start()] + f"{frame_num:0{width}d}" + s[m.end() :])
    if re.search(r"%(?:0?\d+)?d", s):
        return Path(s % frame_num)
    return pattern_path


def _compute_asset_or_sequence_digest(
    pattern_or_file: Path,
    *,
    start_frame: int = 0,
    frames: int | None = None,
) -> tuple[str, bool, bytes | None, list[Path]]:
    """Return `(sha256_hex, is_sequence, manifest_bytes_or_none, resolved_files)`."""
    s = str(pattern_or_file)
    if not is_sequence_pattern(s):
        if not pattern_or_file.is_file():
            raise FileNotFoundError(f"Missing media file: {pattern_or_file}")
        return state_db.sha256_file(pattern_or_file), False, None, [pattern_or_file]

    parent = pattern_or_file.parent
    if not parent.is_dir():
        raise FileNotFoundError(f"Missing sequence directory: {parent}")

    if frames is not None:
        seq_files = [expand_sequence_frame_path(pattern_or_file, start_frame + i) for i in range(frames)]
        for fp in seq_files:
            if not fp.is_file():
                raise FileNotFoundError(f"Missing sequence frame: {fp}")
    else:
        regex_str = re.escape(pattern_or_file.name)
        regex_str = re.sub(r"(?:\\#){2,}", lambda m: rf"(\d{{{len(m.group(0)) // 2}}})", regex_str)
        regex_str = re.sub(r"%0?(\d+)d", lambda m: rf"(\d{{{int(m.group(1))}}})", regex_str)
        regex_str = re.sub(r"%d", r"(\\d+)", regex_str)
        rx = re.compile(f"^{regex_str}$")
        seq_files = sorted((p for p in parent.iterdir() if p.is_file() and rx.match(p.name)), key=lambda p: p.name)
        if not seq_files:
            raise FileNotFoundError(f"No sequence frames matched: {pattern_or_file}")

    manifest_lines = [f"{fp.name} {state_db.sha256_file(fp)}\n" for fp in seq_files]
    manifest_bytes = "".join(manifest_lines).encode("utf-8")
    digest = hashlib.sha256(manifest_bytes).hexdigest()
    return digest, True, manifest_bytes, seq_files


def compute_asset_or_sequence_sha256(
    pattern_or_file: Path,
    *,
    start_frame: int = 0,
    frames: int | None = None,
) -> str:
    """Compute file SHA-256, or Appendix F.5 #6 sequence manifest SHA-256 (`<filename> <sha256>\\n`)."""
    digest, _, _, _ = _compute_asset_or_sequence_digest(
        pattern_or_file, start_frame=start_frame, frames=frames
    )
    return digest


def ffprobe_json(path: Path) -> dict[str, Any]:
    env = job_proc.temp_env(ROOT)
    r = sp.run(
        [str(FFPROBE_BIN), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {path}: {r.stderr.strip()[:400]}")
    return json.loads(r.stdout)


def inspect_master_wav(wav_path: Path) -> dict[str, Any]:
    info = ffprobe_json(wav_path)
    a_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    if len(a_streams) != 1:
        raise ValueError(f"Master WAV {wav_path} must contain exactly 1 audio stream, found {len(a_streams)}")
    s = a_streams[0]
    sr = int(s.get("sample_rate", 0))
    ch = int(s.get("channels", 0))
    if sr != 48000 or ch != 2:
        raise ValueError(f"Master WAV {wav_path} must be 48000 Hz stereo (got {sr} Hz, {ch} ch; Hard Rule 15)")
    codec_name = str(s.get("codec_name", "")).strip().lower()
    bits_raw = int(s.get("bits_per_raw_sample") or s.get("bits_per_sample") or 0)
    samples = int(s.get("duration_ts", 0))
    if samples <= 0:
        dur = float(s.get("duration") or info.get("format", {}).get("duration") or 0.0)
        samples = int(round(dur * sr))
    if codec_name in ("pcm_f64le", "pcm_f64be"):
        out_pcm_codec = "pcm_f64le"
    elif codec_name in ("pcm_f32le", "pcm_f32be"):
        out_pcm_codec = "pcm_f32le"
    elif codec_name in ("pcm_s32le", "pcm_s32be") or bits_raw >= 32:
        out_pcm_codec = "pcm_s32le"
    else:
        out_pcm_codec = "pcm_s24le"
    return {
        "sample_rate": sr,
        "channels": ch,
        "samples": samples,
        "codec_name": codec_name,
        "out_pcm_codec": out_pcm_codec,
    }


def decode_candidate_clip_display_frames(
    clip_path: Path,
    target_w: int,
    target_h: int,
    needed_indices: set[int],
) -> tuple[dict[int, np.ndarray], int, dict[str, Any]]:
    """Step 1: Decode `candidate.mp4` (`yuv444p` BT.709), crop/Lanczos-downscale to `(target_w, target_h)`.

    Returns `(frames_by_src_idx_in_display_srgb_float32, total_src_frames, stream_meta)`.
    """
    if clip_path.name.lower() == "master.mp4":
        raise ValueError(
            f"E_FORBIDDEN_MASTER_MP4: 严禁使用 4:2:0 二次压缩的 master.mp4 ({clip_path})，必须使用 candidate.mp4 (7.1)"
        )
    info = ffprobe_json(clip_path)
    v_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    if len(v_streams) != 1:
        raise ValueError(f"Clip {clip_path} must have exactly 1 video stream")
    vs = v_streams[0]
    src_w = int(vs["width"])
    src_h = int(vs["height"])
    pix_fmt = str(vs.get("pix_fmt", ""))
    color_range = str(vs.get("color_range", "tv")).lower()
    rin = "full" if color_range in ("pc", "full", "jpeg") else "limited"

    r_fps = Fraction(str(vs.get("avg_frame_rate") or vs.get("r_frame_rate") or "24/1"))
    if r_fps != Fraction(24, 1):
        raise ValueError(f"Clip {clip_path} frame rate must be 24 fps, got {r_fps}")

    filters: list[str] = []
    if (src_w, src_h) == (target_w, target_h):
        pass
    elif (src_w, src_h) == (1920, 1088) and (target_w, target_h) == (1920, 1080):
        filters.append("crop=1920:1080:0:4")
    elif (src_w, src_h) == (1088, 1920) and (target_w, target_h) == (1080, 1920):
        filters.append("crop=1080:1920:4:0")
    elif (src_w, src_h) == (2304, 1344) and (target_w, target_h) == (1920, 1080):
        filters.append("crop=2304:1296:0:24")
    elif (src_w, src_h) == (1344, 2304) and (target_w, target_h) == (1080, 1920):
        filters.append("crop=1296:2304:24:0")
    elif src_w == target_w and src_h > target_h:
        cy = (src_h - target_h) // 2
        filters.append(f"crop={target_w}:{target_h}:0:{cy}")
    elif src_h == target_h and src_w > target_w:
        cx = (src_w - target_w) // 2
        filters.append(f"crop={target_w}:{target_h}:{cx}:0")
    else:
        # Aspect-preserving center crop followed by Lanczos resize
        target_aspect = target_w / target_h
        src_aspect = src_w / src_h
        if src_aspect > target_aspect:
            cw = int(round(src_h * target_aspect))
            cx = (src_w - cw) // 2
            filters.append(f"crop={cw}:{src_h}:{cx}:0")
        elif src_aspect < target_aspect:
            ch = int(round(src_w / target_aspect))
            cy = (src_h - ch) // 2
            filters.append(f"crop={src_w}:{ch}:0:{cy}")

    p_tag = "pc" if rin == "full" else "tv"
    filters.append(f"setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range={p_tag}")
    filters.append(
        f"zscale=w={target_w}:h={target_h}:f=lanczos:min=bt709:m=gbr:rin={rin}:r=full,format=gbrpf32le"
    )
    vf = ",".join(filters)

    max_needed = max(needed_indices) if needed_indices else 0
    env = job_proc.temp_env(ROOT)
    cmd = [
        str(FFMPEG_BIN),
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(clip_path),
        "-map",
        "0:v:0",
        "-fps_mode",
        "passthrough",
        "-vf",
        vf,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gbrpf32le",
        "-",
    ]
    frame_bytes = 3 * target_h * target_w * 4
    frames_out: dict[int, np.ndarray] = {}
    total_read = 0

    proc = sp.Popen(cmd, stdout=sp.PIPE, stderr=sp.PIPE, env=env)
    assert proc.stdout is not None and proc.stderr is not None
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if not buf:
                break
            if len(buf) != frame_bytes:
                raise RuntimeError(f"Truncated rawvideo frame from {clip_path} at frame {total_read}")
            if total_read in needed_indices:
                gbr = np.frombuffer(buf, dtype="<f4").reshape((3, target_h, target_w))
                rgb = np.stack([gbr[2], gbr[0], gbr[1]], axis=-1).copy()
                frames_out[total_read] = rgb
            total_read += 1
        stderr_txt = proc.stderr.read().decode("utf-8", errors="replace").strip()
    finally:
        proc.stdout.close()
        proc.stderr.close()
        rc = proc.wait()

    if rc != 0:
        raise RuntimeError(f"FFmpeg decode failed on {clip_path}: {stderr_txt[:500]}")
    if total_read <= max_needed:
        raise ValueError(
            f"Clip {clip_path} has only {total_read} frames, but edit.json requires source frame {max_needed}"
        )
    return frames_out, total_read, {"src_w": src_w, "src_h": src_h, "pix_fmt": pix_fmt, "color_range": color_range}


def _decode_single_image_rgba_float32(frame_path: Path, target_w: int, target_h: int) -> np.ndarray:
    """Decode a single `.exr` / `.png` / `.tif` image into `(H, W, 4)` RGBA float32 (`>1.0` preserved for EXR)."""
    if not frame_path.is_file():
        raise FileNotFoundError(f"Missing layer/matte frame: {frame_path}")
    ext = frame_path.suffix.lower()
    env = job_proc.temp_env(ROOT)
    if ext == ".exr":
        r = sp.run(
            [
                str(FFMPEG_BIN),
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(frame_path),
                "-vf",
                f"zscale=w={target_w}:h={target_h}:f=lanczos,format=gbrapf32le",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gbrapf32le",
                "-",
            ],
            capture_output=True,
            env=env,
        )
        if r.returncode != 0 or len(r.stdout) != 4 * target_h * target_w * 4:
            raise RuntimeError(f"EXR decode failed on {frame_path}: {r.stderr.decode(errors='replace')[:400]}")
        gbra = np.frombuffer(r.stdout, dtype="<f4").reshape((4, target_h, target_w))
        return np.stack([gbra[2], gbra[0], gbra[1], gbra[3]], axis=-1).copy()

    raw = cv2.imread(str(frame_path), cv2.IMREAD_UNCHANGED)
    if raw is None:
        raise RuntimeError(f"OpenCV failed to read image: {frame_path}")
    if raw.shape[1] != target_w or raw.shape[0] != target_h:
        interp = cv2.INTER_AREA if (raw.shape[1] > target_w or raw.shape[0] > target_h) else cv2.INTER_LANCZOS4
        raw = cv2.resize(raw, (target_w, target_h), interpolation=interp)

    if raw.dtype == np.uint8:
        arr = raw.astype(np.float32) / np.float32(255.0)
    elif raw.dtype == np.uint16:
        arr = raw.astype(np.float32) / np.float32(65535.0)
    else:
        arr = raw.astype(np.float32)

    if arr.ndim == 2:
        return np.stack([arr, arr, arr, arr], axis=-1)
    if arr.shape[2] == 3:
        bgr = arr
        a = np.ones((target_h, target_w, 1), dtype=np.float32)
        return np.concatenate([bgr[..., ::-1], a], axis=-1)
    if arr.shape[2] == 4:
        return np.stack([arr[..., 2], arr[..., 1], arr[..., 0], arr[..., 3]], axis=-1)
    raise ValueError(f"Unsupported channel count {arr.shape} in {frame_path}")


class _LayerReader:
    """On-demand frame reader for video layers (`.mov`/`.mp4`) and image sequences (`####.exr`/`.png`)."""

    def __init__(self, spec: Mapping[str, Any], project_dir: Path, target_w: int, target_h: int) -> None:
        self.spec = dict(spec)
        self.project_dir = project_dir
        self.target_w = target_w
        self.target_h = target_h
        self.path = resolve_media_path(str(spec["file"]), project_dir)
        self.out_frame = int(spec["out_frame"])
        self.frames = int(spec["frames"])
        self.source_in = int(spec["source_in"])
        self.alpha = str(spec["alpha"])
        self.domain = str(spec["domain"])
        self.blend = str(spec["blend"])
        self.stage = str(spec["stage"])
        self.matte_raw = spec.get("matte")
        self.matte_path = resolve_media_path(str(self.matte_raw), project_dir) if self.matte_raw else None
        self._is_seq = is_sequence_pattern(str(spec["file"]))
        self._is_single_img = (not self._is_seq) and self.path.suffix.lower() in (".exr", ".png", ".tif", ".tiff")
        self._video_frames: dict[int, np.ndarray] | None = None
        self._matte_video_frames: dict[int, np.ndarray] | None = None

        # Section 10.2 #2: video graphics/composite layers MUST carry explicit BT.709 color tags
        if not self._is_seq and not self._is_single_img:
            info = ffprobe_json(self.path)
            v_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
            if len(v_streams) != 1:
                raise ValueError(f"Layer {self.path} must contain exactly 1 video stream")
            vs = v_streams[0]
            cs = str(vs.get("color_space", "unknown")).lower()
            cp = str(vs.get("color_primaries", "unknown")).lower()
            ct = str(vs.get("color_transfer", "unknown")).lower()
            if "bt709" not in cs or "bt709" not in cp or ct not in ("bt709", "iec61966-2-1"):
                raise ValueError(
                    f"E_UNTAGGED_LAYER: 图层 {self.path.name} 缺少 BT.709 颜色标签 "
                    f"(space={cs}, primaries={cp}, trc={ct}; Section 10.2 #2 拒收无标签图层)"
                )

    def covers_timeline_frame(self, timeline_frame: int) -> bool:
        # Section 10.2 #1: eof_action=pass — layer is active strictly within [out_frame, out_frame + frames)
        return self.out_frame <= timeline_frame < (self.out_frame + self.frames)

    def _ensure_video_loaded(self) -> None:
        if self._video_frames is not None:
            return
        needed = {self.source_in + i for i in range(self.frames)}
        info = ffprobe_json(self.path)
        vs = [s for s in info["streams"] if s["codec_type"] == "video"][0]
        cr = str(vs.get("color_range", "tv")).lower()
        in_r = "pc" if cr in ("pc", "full", "jpeg") else "tv"
        vf = (
            f"scale={self.target_w}:{self.target_h}:flags=lanczos:"
            f"in_color_matrix=bt709:in_range={in_r}:out_range=pc,format=rgba64le"
        )
        env = job_proc.temp_env(ROOT)
        cmd = [
            str(FFMPEG_BIN),
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(self.path),
            "-map",
            "0:v:0",
            "-fps_mode",
            "passthrough",
            "-vf",
            vf,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba64le",
            "-",
        ]
        frame_bytes = 4 * self.target_h * self.target_w * 2
        loaded: dict[int, np.ndarray] = {}
        idx = 0
        proc = sp.Popen(cmd, stdout=sp.PIPE, stderr=sp.PIPE, env=env)
        assert proc.stdout is not None and proc.stderr is not None
        try:
            while True:
                buf = proc.stdout.read(frame_bytes)
                if not buf:
                    break
                if len(buf) != frame_bytes:
                    raise RuntimeError(f"Truncated layer frame in {self.path} at {idx}")
                if idx in needed:
                    arr = np.frombuffer(buf, dtype="<u2").reshape((self.target_h, self.target_w, 4))
                    loaded[idx] = arr.astype(np.float32) / np.float32(65535.0)
                idx += 1
            err = proc.stderr.read().decode("utf-8", errors="replace").strip()
        finally:
            proc.stdout.close()
            proc.stderr.close()
            rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"Layer decode failed on {self.path}: {err[:400]}")
        self._video_frames = loaded

    def get_rgba(self, timeline_frame: int) -> np.ndarray | None:
        if not self.covers_timeline_frame(timeline_frame):
            return None
        src_idx = self.source_in + (timeline_frame - self.out_frame)
        if self._is_seq:
            fp = expand_sequence_frame_path(self.path, src_idx)
            return _decode_single_image_rgba_float32(fp, self.target_w, self.target_h)
        if self._is_single_img:
            return _decode_single_image_rgba_float32(self.path, self.target_w, self.target_h)
        self._ensure_video_loaded()
        assert self._video_frames is not None
        return self._video_frames.get(src_idx)

    def get_matte(self, source_clip_frame: int) -> np.ndarray | None:
        """Read person holdout matte indexed by **source clip frame** (Appendix F.5 #5)."""
        if self.matte_path is None:
            return None
        s = str(self.matte_raw)
        if is_sequence_pattern(s):
            fp = expand_sequence_frame_path(self.matte_path, source_clip_frame)
            rgba = _decode_single_image_rgba_float32(fp, self.target_w, self.target_h)
            # Use alpha if non-trivial, else luminance
            if float(np.min(rgba[..., 3])) < 0.999 and float(np.max(rgba[..., 3])) > 0.0:
                return rgba[..., 3]
            return rgba[..., 0]
        if self.matte_path.suffix.lower() in (".png", ".exr", ".tif", ".tiff"):
            rgba = _decode_single_image_rgba_float32(self.matte_path, self.target_w, self.target_h)
            return rgba[..., 0]

        if self._matte_video_frames is None:
            env = job_proc.temp_env(ROOT)
            cmd = [
                str(FFMPEG_BIN),
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(self.matte_path),
                "-map",
                "0:v:0",
                "-fps_mode",
                "passthrough",
                "-vf",
                f"scale={self.target_w}:{self.target_h}:flags=lanczos,format=gray16le",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray16le",
                "-",
            ]
            fb = self.target_h * self.target_w * 2
            m_loaded: dict[int, np.ndarray] = {}
            idx = 0
            proc = sp.Popen(cmd, stdout=sp.PIPE, stderr=sp.PIPE, env=env)
            assert proc.stdout is not None and proc.stderr is not None
            try:
                while True:
                    buf = proc.stdout.read(fb)
                    if not buf:
                        break
                    m_loaded[idx] = (
                        np.frombuffer(buf, dtype="<u2").reshape((self.target_h, self.target_w)).astype(np.float32)
                        / np.float32(65535.0)
                    )
                    idx += 1
                proc.stderr.read()
            finally:
                proc.stdout.close()
                proc.stderr.close()
                proc.wait()
            self._matte_video_frames = m_loaded
        if source_clip_frame not in self._matte_video_frames:
            raise ValueError(f"Matte {self.matte_path} missing source frame {source_clip_frame}")
        return self._matte_video_frames[source_clip_frame]


# ---------------------------------------------------------------------------
# Frame Mapping, Camera Motion Curves & Linear-Light Transitions
# ---------------------------------------------------------------------------


def _ease_value(t: float, ease_name: str) -> float:
    u = min(max(float(t), 0.0), 1.0)
    if ease_name == "linear":
        return u
    if ease_name == "in":
        return u * u
    if ease_name == "out":
        return 1.0 - (1.0 - u) * (1.0 - u)
    if ease_name == "inOut":
        return u * u * (3.0 - 2.0 * u)
    raise ValueError(f"Unknown ease={ease_name!r}")


def _is_singing_clip(clip: Mapping[str, Any], project_dir: Path, use_state_db: bool) -> bool:
    raw_sing = clip.get("singing")
    if isinstance(raw_sing, bool):
        return raw_sing
    if isinstance(raw_sing, Mapping) and "on" in raw_sing:
        return bool(raw_sing["on"])
    if clip.get("is_singing") is not None:
        return bool(clip.get("is_singing"))

    shot_id = str(clip.get("shot", "")).strip()
    if shot_id:
        for cand in (project_dir / "shots" / shot_id / "shot.json", project_dir / f"{shot_id}.json"):
            if cand.is_file():
                try:
                    sdata = json.loads(cand.read_text(encoding="utf-8"))
                    sg = sdata.get("singing")
                    if isinstance(sg, bool):
                        return sg
                    if isinstance(sg, Mapping) and "on" in sg:
                        return bool(sg["on"])
                except (OSError, ValueError):
                    pass

    if use_state_db and (project_dir / "state.db").is_file():
        sha = str(clip.get("sha256", "")).strip().lower()
        conn = state_db.connect(project_dir, init_schema=False)
        try:
            row = conn.execute(
                "SELECT sync FROM version_states WHERE file_sha256 = ? ORDER BY id DESC LIMIT 1;",
                (sha,),
            ).fetchone()
            if row is not None and str(row["sync"]) == "不适用":
                return False
        finally:
            conn.close()
    return False


def build_clip_frame_map(clip: Mapping[str, Any], *, is_singing: bool) -> list[int]:
    """Evaluate `map` polyline (`out_local -> src_frame`), enforcing 1:1 forward monotonic on singing shots."""
    n_frames = int(clip["frames"])
    pts = clip.get("map")
    if not isinstance(pts, Sequence) or len(pts) < 2:
        raise ValueError(f"Clip {clip.get('shot')}: map must be a polyline with >= 2 [out, src] knots")

    knots: list[tuple[int, int]] = []
    for knot in pts:
        if not isinstance(knot, Sequence) or len(knot) != 2:
            raise ValueError(f"Clip {clip.get('shot')}: invalid map knot {knot!r}")
        ox, sx = int(knot[0]), int(knot[1])
        if ox < 0 or sx < 0:
            raise ValueError(f"Clip {clip.get('shot')}: negative frame index in map knot {knot!r}")
        knots.append((ox, sx))

    if knots[0][0] != 0 or knots[-1][0] != n_frames - 1:
        if not (n_frames == 1 and knots[0][0] == 0 and knots[-1][0] == 0):
            raise ValueError(
                f"Clip {clip.get('shot')}: map domain [{knots[0][0]}..{knots[-1][0]}] must span [0..{n_frames - 1}]"
            )
    for i in range(len(knots) - 1):
        if knots[i + 1][0] <= knots[i][0] and n_frames > 1:
            raise ValueError(f"Clip {clip.get('shot')}: map output knots must strictly increase")

    # Enforce monotonic curve (either non-decreasing or non-increasing for short reverse)
    diffs = [knots[i + 1][1] - knots[i][1] for i in range(len(knots) - 1)]
    if any(d > 0 for d in diffs) and any(d < 0 for d in diffs):
        raise ValueError(f"Clip {clip.get('shot')}: map source curve must be monotonic (7.6)")

    mapped: list[int] = []
    seg_idx = 0
    for local_f in range(n_frames):
        while seg_idx < len(knots) - 2 and local_f > knots[seg_idx + 1][0]:
            seg_idx += 1
        x0, y0 = knots[seg_idx]
        x1, y1 = knots[seg_idx + 1]
        if x1 == x0:
            src_f = y0
        else:
            frac = (local_f - x0) / (x1 - x0)
            src_f = int(round(y0 + frac * (y1 - y0)))
        mapped.append(src_f)

    if is_singing:
        start_src = mapped[0]
        expected_1to1 = [start_src + i for i in range(n_frames)]
        if mapped != expected_1to1:
            raise ValueError(
                f"E_SINGING_SPEED: 口型镜头 {clip.get('shot')} 严禁变速、倒放或定格，map 必须严格 1:1 递增 (Section 7.3)"
            )
        tr = clip.get("transition_out") or {}
        if isinstance(tr, Mapping) and tr.get("type") == "dissolve":
            raise ValueError(f"E_SINGING_DISSOLVE: 口型镜头 {clip.get('shot')} 严禁叠化转场 (Section 7.3)")
    return mapped


def build_clip_motion_schedule(
    clip: Mapping[str, Any],
    W: int,
    H: int,
    fps: int = 24,
    extra_before: int = 0,
    extra_after: int = 0,
) -> dict[int, tuple[float, float, float, float]]:
    """Precompute `(k_eff, th_rad, dx, dy)` for every local frame (including transition handles).

    Enforces Section 7.5 #1 (log-scale zoom interpolation) and #3 (whole-shot max `cover(..., pad=4)`).
    """
    n_frames = int(clip["frames"])
    mv = clip.get("move")
    sh = clip.get("shake")

    indices = list(range(-extra_before, n_frames + extra_after))
    raw_pose: dict[int, tuple[float, float, float, float]] = {}
    max_cover = 1.0

    for idx in indices:
        if mv is not None:
            f0 = mv["from"]
            f1 = mv["to"]
            ease_name = str(mv.get("ease", "inOut"))
            t = 0.0 if n_frames <= 1 else min(max(idx / (n_frames - 1), 0.0), 1.0)
            u = _ease_value(t, ease_name)
            k0, k1 = max(float(f0["k"]), 1.0), max(float(f1["k"]), 1.0)
            k_user = math.exp(math.log(k0) + u * (math.log(k1) - math.log(k0)))
            deg = float(f0["deg"]) + u * (float(f1["deg"]) - float(f0["deg"]))
            dx = float(f0["dx"]) + u * (float(f1["dx"]) - float(f0["dx"]))
            dy = float(f0["dy"]) + u * (float(f1["dy"]) - float(f0["dy"]))
        else:
            k_user, deg, dx, dy = 1.0, 0.0, 0.0, 0.0

        if sh is not None:
            at = int(sh["at"])
            px = float(sh["px"])
            decay_s = float(sh["decay_s"])
            seed = int(sh["seed"])
            if idx >= at and px > 0.0 and decay_s > 0.0:
                dt = (idx - at) / float(fps)
                if dt <= decay_s * 5.0:
                    amp = px * math.exp(-dt * 3.0 / decay_s)
                    rng = np.random.default_rng(seed * 1315423911 + idx * 2654435761)
                    ang = float(rng.uniform(0.0, 2.0 * math.pi))
                    rad = float(rng.uniform(0.65, 1.0)) * amp
                    dx += rad * math.cos(ang)
                    dy += rad * math.sin(ang)

        th = math.radians(deg)
        if abs(th) > 1e-9 or abs(dx) > 1e-9 or abs(dy) > 1e-9:
            max_cover = max(max_cover, cover(W, H, th, dx, dy, pad=4))
        raw_pose[idx] = (k_user, th, dx, dy)

    schedule: dict[int, tuple[float, float, float, float]] = {}
    for idx, (k_user, th, dx, dy) in raw_pose.items():
        if max_cover > 1.0:
            k_eff = max(k_user * max_cover if mv is not None else max_cover, cover(W, H, th, dx, dy, pad=4))
        else:
            k_eff = k_user
        schedule[idx] = (k_eff, th, dx, dy)
    return schedule


def _blend_transition_linear(
    lin_a: np.ndarray,
    hot_a: np.ndarray,
    lin_b: np.ndarray,
    hot_b: np.ndarray,
    tr_type: str,
    u: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Float32 linear-light transition blender (`u` in `(0, 1)` across `N`-frame centered transition)."""
    uf = np.float32(min(max(u, 0.0), 1.0))
    if tr_type in ("dissolve", "occlude", "graphic_wipe"):
        if tr_type in ("occlude", "graphic_wipe"):
            # Soft directional linear wipe
            W = lin_a.shape[1]
            xs = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :, None]
            feather = np.float32(0.12)
            edge = uf * (np.float32(1.0) + np.float32(2.0) * feather) - feather
            w = np.clip((edge - xs) / np.maximum(feather, np.float32(1e-4)), np.float32(0.0), np.float32(1.0))
            return (lin_a * (np.float32(1.0) - w) + lin_b * w), (hot_a * (np.float32(1.0) - w) + hot_b * w)
        return (lin_a * (np.float32(1.0) - uf) + lin_b * uf), (hot_a * (np.float32(1.0) - uf) + hot_b * uf)

    if tr_type == "dip_to_black":
        if u < 0.5:
            g = np.float32(1.0 - 2.0 * u)
            return lin_a * g, hot_a * g
        g = np.float32(2.0 * u - 1.0)
        return lin_b * g, hot_b * g

    if tr_type == "flash_white":
        base = lin_a if u < 0.5 else lin_b
        base_h = hot_a if u < 0.5 else hot_b
        pulse = math.sin(math.pi * u) ** 2
        light_l = np.float32(2.2 * pulse)
        h = np.float32(1.0 - math.exp(-float(light_l)))
        out = base + h * np.maximum(np.float32(1.0) - base, np.float32(0.0))
        return out, base_h + light_l

    if tr_type == "whip":
        # Directional horizontal blur peaking at cut center
        base = lin_a if u < 0.5 else lin_b
        base_h = hot_a if u < 0.5 else hot_b
        strength = math.sin(math.pi * u) ** 1.5
        ksize = max(1, int(round(strength * 45.0)) | 1)
        if ksize <= 1:
            return base, base_h
        kernel = np.zeros((1, ksize), dtype=np.float32)
        kernel[0, :] = np.float32(1.0 / ksize)
        return (
            cv2.filter2D(base, -1, kernel, borderType=cv2.BORDER_REPLICATE),
            cv2.filter2D(base_h, -1, kernel, borderType=cv2.BORDER_REPLICATE),
        )

    if tr_type == "cross_zoom":
        # Float32 linear-light rewrite of gl-transitions CrossZoom (MIT, Bobylito / Evan Wallace)
        strength = 0.28 * (math.sin(math.pi * u) ** 2)
        H, W = lin_a.shape[:2]
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        cx, cy = (W - 1) * 0.5, (H - 1) * 0.5
        mix_base = lin_a * (np.float32(1.0) - uf) + lin_b * uf
        mix_hot = hot_a * (np.float32(1.0) - uf) + hot_b * uf
        if strength < 1e-4:
            return mix_base, mix_hot
        acc = np.zeros_like(mix_base)
        acc_h = np.zeros_like(mix_hot)
        n_taps = 7
        for tap in range(n_taps):
            s_fac = 1.0 - strength * (tap / (n_taps - 1))
            mx = cx + (xx - cx) * np.float32(s_fac)
            my = cy + (yy - cy) * np.float32(s_fac)
            acc += cv2.remap(mix_base, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            acc_h += cv2.remap(mix_hot, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        return acc / np.float32(n_taps), acc_h / np.float32(n_taps)

    if tr_type == "film_burn":
        # Float32 linear-light rewrite of warm edge FilmBurn using Section 10.2 exponential light blend
        H, W = lin_a.shape[:2]
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        nx, ny = xx / max(W - 1, 1), yy / max(H - 1, 1)
        wave = 0.5 + 0.5 * np.sin(nx * 5.0 + u * 4.0) * np.cos(ny * 4.0 - u * 3.0)
        mix = lin_a * (np.float32(1.0) - uf) + lin_b * uf
        mix_h = hot_a * (np.float32(1.0) - uf) + hot_b * uf
        burn_env = (math.sin(math.pi * u) ** 1.6) * wave
        burn_rgb = np.stack(
            [burn_env * np.float32(1.5), burn_env * np.float32(0.55), burn_env * np.float32(0.08)],
            axis=-1,
        )
        h = np.float32(1.0) - np.exp(-np.maximum(burn_rgb, np.float32(0.0)))
        return mix + h * np.maximum(np.float32(1.0) - mix, np.float32(0.0)), mix_h + burn_rgb

    return (lin_a if u < 0.5 else lin_b), (hot_a if u < 0.5 else hot_b)


# ---------------------------------------------------------------------------
# FFmpeg ProRes 4444 Pipe Encoder
# ---------------------------------------------------------------------------


class _ProRes4444PipeEncoder:
    """Streams 10-bit BT.709 TV-range `yuv444p10le` frames + untouched master WAV into ProRes 4444 MOV."""

    def __init__(
        self,
        out_path: Path,
        *,
        width: int,
        height: int,
        fps: int,
        wav_path: Path,
        pcm_codec: str,
        audio_start_frame: int = 0,
        render_frames: int | None = None,
        full_timeline: bool = True,
    ) -> None:
        self.out_path = _assert_safe_lmv_path(out_path, is_dir=False, label="out_path")
        _assert_not_immutable_delivered_master(self.out_path, None)
        self.tmp_path = _assert_safe_lmv_path(
            self.out_path.parent / f"{self.out_path.stem}.tmp.{os.getpid()}{self.out_path.suffix}",
            is_dir=False,
            label="tmp_path",
        )
        _assert_not_immutable_delivered_master(self.tmp_path, None)
        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        if self.tmp_path.exists():
            self.tmp_path.unlink()

        env = job_proc.temp_env(ROOT)
        cmd: list[str] = [
            str(FFMPEG_BIN),
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv444p10le",
            "-s",
            f"{width}x{height}",
            "-r",
            str(fps),
            "-color_range",
            "tv",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            "-i",
            "-",
            "-i",
            str(wav_path),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-vf",
            "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv,format=yuv444p10le",
        ]
        if not full_timeline and render_frames is not None:
            start_sample = audio_start_frame * 2000
            end_sample = (audio_start_frame + render_frames) * 2000
            cmd.extend(["-af", f"atrim=start_sample={start_sample}:end_sample={end_sample},asetpts=PTS-STARTPTS"])

        cmd.extend(
            [
                "-fps_mode",
                "passthrough",
                "-c:v",
                "prores_ks",
                "-profile:v",
                "4444",
                "-pix_fmt",
                "yuv444p10le",
                "-vendor",
                "apl0",
                "-c:a",
                pcm_codec,
                str(self.tmp_path),
            ]
        )
        self.proc = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, env=env)

    def write_frame_bytes(self, yuv10_bytes: bytes) -> None:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(yuv10_bytes)
        except BrokenPipeError as exc:
            err = self.proc.stderr.read().decode("utf-8", errors="replace") if self.proc.stderr else ""
            raise RuntimeError(f"FFmpeg ProRes 4444 encoder pipe broke: {err[:500]}") from exc

    def close(self) -> Path:
        assert self.proc.stdin is not None and self.proc.stderr is not None and self.proc.stdout is not None
        self.proc.stdin.close()
        err = self.proc.stderr.read().decode("utf-8", errors="replace").strip()
        self.proc.stdout.close()
        self.proc.stderr.close()
        rc = self.proc.wait()
        if rc != 0:
            if self.tmp_path.exists():
                try:
                    self.tmp_path.unlink()
                except OSError:
                    pass
            raise RuntimeError(f"FFmpeg ProRes 4444 encode failed (rc={rc}): {err[:500]}")
        _assert_not_immutable_delivered_master(self.out_path, None)
        os.replace(self.tmp_path, self.out_path)
        return self.out_path

    def abort(self) -> None:
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                self.proc.stdin.close()
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=5)
        except Exception:
            pass
        finally:
            for h in (self.proc.stdout, self.proc.stderr):
                if h and not h.closed:
                    try:
                        h.close()
                    except Exception:
                        pass
            if self.tmp_path.exists():
                try:
                    self.tmp_path.unlink()
                except OSError:
                    pass


# ---------------------------------------------------------------------------
# Main Editorial Validation, Gate Enforcement & Single-Pass Float32 Pipeline
# ---------------------------------------------------------------------------


def _assert_safe_lmv_path(
    raw_path: str | os.PathLike[str],
    *,
    is_dir: bool,
    label: str = "path",
) -> Path:
    """Enforce Hard Rule 19 on `--project`, `--out`, `--clean-out`, and temporary encode files."""
    raw_str = str(raw_path).strip()
    if not raw_str or raw_str == ":memory:":
        raise ValueError(f"{label} must be a valid filesystem path inside <LMV>")
    if raw_str.startswith("\\\\"):
        raise ValueError(f"严禁使用 UNC 网络路径 ({label}): {raw_str} (Hard Rule 19)")

    root_res = ROOT.resolve()
    ws_drive = root_res.drive.upper()
    raw_prefix = raw_str[:2].upper()
    abs_drive = os.path.splitdrive(os.path.abspath(raw_str))[0].upper()
    for drv in (raw_prefix if raw_prefix.endswith(":") else "", abs_drive):
        if drv in _FORBIDDEN_WRITE_DRIVES:
            raise ValueError(f"严禁在受保护盘符 {drv} 上读写项目/输出路径 ({label}): {raw_str} (Hard Rule 19)")
    if ws_drive and abs_drive != ws_drive:
        raise ValueError(f"严禁使用工作区盘符 {ws_drive} 以外的路径 ({label}): {raw_str} (Hard Rule 19)")

    rp = Path(raw_str).resolve()
    res_drive = rp.drive.upper()
    if res_drive in _FORBIDDEN_WRITE_DRIVES or (ws_drive and res_drive != ws_drive):
        raise ValueError(f"路径解析后落在受保护/外部盘符 {res_drive} ({label}): {rp} (Hard Rule 19)")
    if not rp.is_relative_to(root_res):
        raise ValueError(f"严禁在工作区 {root_res} 以外写入或指向项目目录 ({label}): {rp} (Hard Rule 19)")
    if rp == root_res:
        raise ValueError(f"严禁直接使用工作区根目录 {root_res} 作为 {label}")
    if not is_dir and rp.parent == root_res:
        raise ValueError(f"严禁直接在工作区根目录写入输出文件 ({label}): {rp}")
    if rp == (root_res / "system") or rp.is_relative_to(root_res / "system"):
        raise ValueError(f"严禁写入只读系统目录 <LMV>\\system\\ ({label}): {rp} (Hard Rule 19)")

    stem_up = rp.name.split(".", 1)[0].upper()
    if stem_up in _WINDOWS_RESERVED_STEMS:
        raise ValueError(f"非法 Windows 保留设备名 ({label}): {rp.name}")

    rel_parts = rp.relative_to(root_res).parts
    prot_root_low = {s.lower() for s in _PROTECTED_ROOT_SUBDIRS}
    if rel_parts:
        first = rel_parts[0]
        if first.lower() in prot_root_low or site_policy.has_protected_prefix(first):
            raise ValueError(f"严禁在受保护 P 类目录 {first} 内写入 ({label}): {rp} (Hard Rule 19)")

    parts_low = tuple(p.lower() for p in rp.parts)
    for part, part_low in zip(rp.parts, parts_low):
        if part_low in (*site_policy.ROOT_DIRS_LOW, ".planning") or site_policy.has_protected_prefix(part):
            raise ValueError(f"严禁在受保护 P 类目录 ({part}) 内写入 ({label}): {rp} (Hard Rule 19)")
        if any(tok in part_low for tok in _PROTECTED_SEGMENT_SUBSTRINGS):
            raise ValueError(f"严禁在受保护资产目录 ({part}) 内写入 ({label}): {rp} (Hard Rule 19)")
    for idx in range(len(parts_low) - 1):
        if parts_low[idx : idx + 2] in (("assets", "music"), ("archive", "audit")):
            raise ValueError(f"严禁在受保护只读目录内写入 ({label}): {rp} (Hard Rule 19)")

    if is_dir:
        state_db._assert_safe_write_dir(rp, forbid_deliver_dir=True)
    else:
        state_db._assert_safe_write_dir(rp.parent)
    return rp


def _assert_not_immutable_delivered_master(target: Path, project_dir: Path | None) -> None:
    """Forbid overwriting any already-delivered immutable master, clean master, or read-only file."""
    if not target.exists():
        return
    if target.is_dir():
        raise PermissionError(f"输出路径已存在且为目录，拒绝覆盖: {target}")
    if not os.access(target, os.W_OK):
        raise PermissionError(f"交付母版或只读文件严禁覆盖: {target} (Hard Rule 19)")

    root_res = ROOT.resolve()
    cand_dbs: list[Path] = []
    if project_dir is not None and state_db._db_exists(project_dir):
        cand_dbs.append(project_dir.resolve())
    for anc in target.parents:
        if anc == root_res or not anc.is_relative_to(root_res):
            break
        if state_db._db_exists(anc) and anc not in cand_dbs:
            cand_dbs.append(anc)

    ex_sha = state_db.sha256_file(target)
    is_undelivered_preview = False

    for db_dir in cand_dbs:
        conn = state_db.connect(db_dir, init_schema=False)
        try:
            deliv_vs = conn.execute(
                "SELECT 1 FROM version_states WHERE file_sha256 = ? AND delivery = '已交付' LIMIT 1;",
                (ex_sha,),
            ).fetchone()
            if deliv_vs is not None:
                raise PermissionError(f"交付母版只读，严禁覆盖已交付母版: {target} (Hard Rule 19)")

            art = conn.execute("SELECT * FROM artifacts WHERE sha256 = ?;", (ex_sha,)).fetchone()
            if art is not None:
                akind = str(art["kind"]).lower()
                if akind == "delivery_mp4":
                    raise PermissionError(f"已交付成片只读，严禁覆盖: {target} (Hard Rule 19)")
                if akind == "preview_master":
                    is_undelivered_preview = True

            # Block overwriting master or clean_master referenced by any delivery_mp4 or delivered master
            deliv_mp4_rows = conn.execute(
                "SELECT parent_sha256s_json FROM artifacts WHERE kind = 'delivery_mp4';"
            ).fetchall()
            for drow in deliv_mp4_rows:
                try:
                    d_parents = json.loads(drow["parent_sha256s_json"] or "[]")
                except ValueError:
                    d_parents = []
                if ex_sha in d_parents:
                    raise PermissionError(f"交付母版只读，该母版已导出交付文件，严禁覆盖: {target} (Hard Rule 19)")

            delivered_masters = conn.execute(
                "SELECT a.metadata_json FROM artifacts a "
                "JOIN version_states v ON v.file_sha256 = a.sha256 "
                "WHERE v.delivery = '已交付';"
            ).fetchall()
            for mrow in delivered_masters:
                try:
                    mmeta = json.loads(mrow["metadata_json"] or "{}")
                except ValueError:
                    mmeta = {}
                if isinstance(mmeta, Mapping) and str(mmeta.get("clean_master_sha256") or "").lower() == ex_sha:
                    raise PermissionError(f"已交付母版关联的干净母版只读，严禁覆盖: {target} (Hard Rule 19)")

            # Also check any artifact registered at the exact target path that is already delivered
            all_arts = conn.execute("SELECT sha256, path, kind FROM artifacts;").fetchall()
            for arow in all_arts:
                ap_raw = Path(str(arow["path"]))
                ap_res = (ap_raw if ap_raw.is_absolute() else (db_dir / ap_raw)).resolve()
                if ap_res == target:
                    if str(arow["kind"]).lower() == "delivery_mp4":
                        raise PermissionError(f"已交付成片路径只读，严禁覆盖: {target} (Hard Rule 19)")
                    v_hit = conn.execute(
                        "SELECT 1 FROM version_states WHERE file_sha256 = ? AND delivery = '已交付' LIMIT 1;",
                        (str(arow["sha256"]),),
                    ).fetchone()
                    if v_hit is not None:
                        raise PermissionError(f"已交付母版路径只读，严禁覆盖: {target} (Hard Rule 19)")
        finally:
            conn.close()

    # Outside var/cache, existing non-preview files inside */deliver/* are immutable delivered masters
    if not target.is_relative_to(root_res / "var" / "cache"):
        if "deliver" in tuple(p.lower() for p in target.parts) and not is_undelivered_preview:
            raise PermissionError(f"交付母版目录内已存在文件只读，严禁覆盖: {target} (Hard Rule 19)")


def _write_sequence_manifest_file(project_dir: Path, seq_sha: str, manifest_bytes: bytes) -> Path:
    """Persist deterministic sequence manifest bytes under `<project_dir>\\.manifests\\`."""
    safe_proj = _assert_safe_lmv_path(project_dir, is_dir=True, label="project_dir")
    safe_dir = _assert_safe_lmv_path(safe_proj / ".manifests", is_dir=True, label="seq_manifest_dir")
    safe_dir.mkdir(parents=True, exist_ok=True)
    mf_path = (safe_dir / f"{seq_sha}.seq.manifest").resolve()
    if mf_path.is_file() and state_db.sha256_file(mf_path) == seq_sha:
        return mf_path
    tmp_mf = safe_dir / f"{seq_sha}.tmp.{os.getpid()}.seq.manifest"
    tmp_mf.write_bytes(manifest_bytes)
    os.replace(tmp_mf, mf_path)
    if state_db.sha256_file(mf_path) != seq_sha:
        raise RuntimeError(f"Sequence manifest hash verification failed for {mf_path}")
    return mf_path


def _load_registry_and_licenses() -> tuple[dict[str, Any], dict[str, Any]]:
    reg_assets: dict[str, Any] = {}
    if REGISTRY_PATH.is_file():
        try:
            reg_doc = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
            if isinstance(reg_doc, Mapping) and isinstance(reg_doc.get("assets"), Mapping):
                reg_assets = dict(reg_doc["assets"])
        except (OSError, ValueError):
            reg_assets = {}
    lic_reg: dict[str, Any] = {}
    if LICENSES_DATA_PATH.is_file():
        try:
            lic_doc = json.loads(LICENSES_DATA_PATH.read_text(encoding="utf-8"))
            if isinstance(lic_doc, Mapping) and isinstance(lic_doc.get("registry_assets"), Mapping):
                lic_reg = dict(lic_doc["registry_assets"])
        except (OSError, ValueError):
            lic_reg = {}
    return reg_assets, lic_reg


def _resolve_unregistered_input_provenance(
    project_dir: Path,
    input_path: Path,
    input_sha256: str,
    *,
    kind: str,
    proj_tier: str,
) -> tuple[str, dict[str, Any]]:
    """Determine `(license_tier, metadata)` for an input not yet in `state.db`.

    NEVER auto-launders unknown external `audio_master`, `lut`, `layer`, or `matte` files
    as `license_tier='release'`:
      - `registry.json` (+ `licenses.json`): requires matching SHA-256, `release_ok == '可'`, `role == 'production'`.
      - `song.json` (`audio_master`): requires matching SHA-256 AND explicit `release_ok == '可'` for `release` tier
        (missing `release_ok` stays `'internal'` / `'待核'`, never laundered to `'release'`).
      - `credits.json` (`.cube` LUTs / 3D layers / assets): requires matching SHA-256, complete attribution fields,
        and explicit `release_ok == '可'` for `release` tier.
      - Otherwise taints with `license_tier='internal', unknown_lineage=True, release_ok='不可'`.
    """
    sha = input_sha256.strip().lower()
    reg_assets, lic_reg = _load_registry_and_licenses()
    for reg_key, reg_entry in reg_assets.items():
        if not isinstance(reg_entry, Mapping):
            continue
        if str(reg_entry.get("sha256", "")).strip().lower() == sha:
            rel_r = str(reg_entry.get("release_ok", "不可")).strip()
            l_entry = lic_reg.get(reg_key)
            rel_l = str(l_entry.get("release_ok", rel_r)).strip() if isinstance(l_entry, Mapping) else rel_r
            role = str(reg_entry.get("role", "production")).strip()
            eff_rel = "可" if (rel_r == "可" and rel_l == "可") else ("不可" if "不可" in (rel_r, rel_l) else "待核")
            tier = proj_tier if (eff_rel == "可" and role == "production") else "internal"
            return tier, {"registry_key": str(reg_key), "release_ok": eff_rel, "role": role}

    if kind == "audio_master":
        song_json_path = project_dir / "song.json"
        if song_json_path.is_file():
            try:
                song_doc = json.loads(song_json_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                song_doc = None
            if isinstance(song_doc, Mapping):
                inputs_map = song_doc.get("inputs")
                if isinstance(inputs_map, Mapping):
                    for inp_key, inp_entry in inputs_map.items():
                        if isinstance(inp_entry, Mapping) and str(inp_entry.get("sha256", "")).strip().lower() == sha:
                            raw_rel = (
                                inp_entry.get("release_ok")
                                if inp_entry.get("release_ok") is not None
                                else song_doc.get("release_ok")
                            )
                            eff_rel = str(raw_rel).strip() if (raw_rel is not None and str(raw_rel).strip()) else "待核"
                            tier = proj_tier if eff_rel == "可" else "internal"
                            return tier, {
                                "song_input_key": str(inp_key),
                                "verified_song_json": True,
                                "release_ok": eff_rel,
                            }
                for top_k in ("sha256", "master_sha256"):
                    if str(song_doc.get(top_k, "")).strip().lower() == sha:
                        raw_rel = song_doc.get("release_ok")
                        eff_rel = str(raw_rel).strip() if (raw_rel is not None and str(raw_rel).strip()) else "待核"
                        tier = proj_tier if eff_rel == "可" else "internal"
                        return tier, {
                            "song_input_key": top_k,
                            "verified_song_json": True,
                            "release_ok": eff_rel,
                        }

    if kind in ("lut", "layer", "matte"):
        credits_json_path = project_dir / "credits.json"
        if credits_json_path.is_file():
            try:
                cred_doc = json.loads(credits_json_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cred_doc = None
            cred_assets = cred_doc.get("assets") if isinstance(cred_doc, Mapping) else None
            if isinstance(cred_assets, list):
                for idx_c, c_item in enumerate(cred_assets):
                    if not isinstance(c_item, Mapping):
                        continue
                    if str(c_item.get("sha256", "")).strip().lower() != sha:
                        continue
                    has_req = all(str(c_item.get(rk, "")).strip() for rk in ("title", "author", "license", "release_ok"))
                    if not has_req:
                        break
                    lic_up = str(c_item.get("license", "")).upper()
                    needs_attr = bool(c_item.get("attribution_required")) or ("CC-BY" in lic_up or "CC BY" in lic_up)
                    attr_txt = str(c_item.get("attribution_text") or c_item.get("attribution") or "").strip()
                    if needs_attr and not attr_txt:
                        break
                    c_rel = str(c_item.get("release_ok", "")).strip()
                    c_role = str(c_item.get("role", "production")).strip() or "production"
                    c_label = str(c_item.get("id") or c_item.get("title") or f"assets[{idx_c}]")
                    tier = proj_tier if (c_rel == "可" and c_role == "production") else "internal"
                    return tier, {
                        "credits_id": c_label,
                        "verified_credits_json": True,
                        "release_ok": c_rel,
                        "role": c_role,
                    }

    return "internal", {"unknown_lineage": True, "release_ok": "不可"}


class _RollingFlashTracker:
    """Per-frame rolling 24-frame (1s @ 24fps) Section 11.6 #6 / 16.4 flash safety tracker."""

    def __init__(self) -> None:
        self.frame_count = 0
        self._prev_mean_y: float | None = None
        self._prev_y_sub: np.ndarray | None = None
        self._prev_red_sub: np.ndarray | None = None
        self._last_pol = 0
        self.flash_events: list[int] = []

    def update(self, rgb_disp: np.ndarray) -> None:
        sub = np.clip(np.asarray(rgb_disp[::4, ::4], dtype=np.float32), np.float32(0.0), np.float32(1.0))
        rn = sub[..., 0]
        gn = sub[..., 1]
        bn = sub[..., 2]
        y_sub = np.float32(16.0) + np.float32(219.0) * (
            np.float32(0.2126) * rn + np.float32(0.7152) * gn + np.float32(0.0722) * bn
        )
        mean_y = float(np.mean(y_sub))
        rgb_sum = rn + gn + bn + np.float32(1e-6)
        red_sub = np.where((rn / rgb_sum) >= np.float32(0.8), rn * np.float32(255.0), np.float32(0.0))

        if self._prev_y_sub is not None and self._prev_red_sub is not None and self._prev_mean_y is not None:
            dy = y_sub - self._prev_y_sub
            dm = mean_y - self._prev_mean_y
            up_frac = float(np.mean(dy >= np.float32(35.0)))
            dn_frac = float(np.mean(dy <= np.float32(-35.0)))
            dr = red_sub - self._prev_red_sub
            pol = 0
            if dm >= 25.0 or up_frac >= 0.25:
                pol = 1
            elif dm <= -25.0 or dn_frac >= 0.25:
                pol = -1
            elif float(np.mean(dr >= np.float32(30.0))) >= 0.20:
                pol = 1
            elif float(np.mean(dr <= np.float32(-30.0))) >= 0.20:
                pol = -1

            if pol != 0:
                if self._last_pol != 0 and pol != self._last_pol:
                    self.flash_events.append(self.frame_count)
                self._last_pol = pol

        self._prev_mean_y = mean_y
        self._prev_y_sub = y_sub
        self._prev_red_sub = red_sub
        self.frame_count += 1

    def max_flashes_per_sec(self) -> int:
        best = 0
        for ev in self.flash_events:
            in_win = sum(1 for other in self.flash_events if ev <= other < ev + 24)
            best = max(best, in_win)
        return best


def _enforce_synthetic_test_guard(
    project_dir: Path,
    *,
    out_path: Path | None = None,
    clean_out_path: Path | None = None,
) -> None:
    """Ensure `--synthetic-test` NEVER bypasses real projects, `var\\jobs`, or an existing `state.db`."""
    resolved = _assert_safe_lmv_path(project_dir, is_dir=True, label="--project")
    root_res = ROOT.resolve()
    projects_root = (root_res / "projects").resolve()
    jobs_root = (root_res / "var" / "jobs").resolve()
    allowed_scratch_roots = ((root_res / "var" / "cache").resolve(), (root_res / "var" / "tmp").resolve())

    if resolved == projects_root or resolved.is_relative_to(projects_root):
        raise PermissionError(
            f"--synthetic-test 严禁用于真实项目目录 ({resolved})；真实项目必须经过 state.db 放行门禁！"
        )
    if resolved == jobs_root or resolved.is_relative_to(jobs_root):
        raise PermissionError(f"--synthetic-test 严禁用于生产作业目录 ({resolved})！")
    if not any(resolved == sr or resolved.is_relative_to(sr) for sr in allowed_scratch_roots):
        raise PermissionError(
            f"--synthetic-test 仅限在隔离临时目录 <LMV>\\var\\cache\\ 内运行，拒绝路径: {resolved}"
        )

    for check_p, lbl in ((resolved, "--project"), (out_path, "--out"), (clean_out_path, "--clean-out")):
        if check_p is None:
            continue
        cp = check_p.resolve()
        if cp == projects_root or cp.is_relative_to(projects_root) or cp == jobs_root or cp.is_relative_to(jobs_root):
            raise PermissionError(f"--synthetic-test 严禁读写项目或作业目录 ({lbl}): {cp}")
        if not any(cp == sr or cp.is_relative_to(sr) for sr in allowed_scratch_roots):
            raise PermissionError(f"--synthetic-test 输出必须位于 <LMV>\\var\\cache\\ 内 ({lbl}): {cp}")
        probe_dir = cp if lbl == "--project" else cp.parent
        for anc in (probe_dir, *probe_dir.parents):
            if anc == root_res or not anc.is_relative_to(root_res):
                break
            if (anc / "state.db").exists():
                raise PermissionError(f"--synthetic-test 严禁绕过已存在的 state.db ({anc / 'state.db'})！")


def render_edit(
    *,
    project_dir: str | os.PathLike[str],
    edit_path: str | os.PathLike[str] | None = None,
    mode: str = "final",
    out_path: str | os.PathLike[str],
    clean_out_path: str | os.PathLike[str] | None = None,
    synthetic_test: bool = False,
) -> dict[str, Any]:
    """Execute full Section 7.8 editorial & finishing pipeline with `state_db.gate` enforcement."""
    if mode not in ("preview", "final"):
        raise ValueError(f"mode must be 'preview' or 'final', got {mode!r}")
    if mode == "preview" and clean_out_path is not None:
        raise ValueError("--mode preview 严禁同时输出无水印 --clean-out 母版（预览片必须逐帧压水印）")

    # Enforce Hard Rule 18 & 19: apply D:-only temp/cache env, check C: >= 4 GiB, and validate write paths
    os.environ.update(job_proc.temp_env(ROOT))
    job_proc.system_resources(ROOT, enforce=True)

    p_dir = _assert_safe_lmv_path(project_dir, is_dir=True, label="--project")
    out_resolved = _assert_safe_lmv_path(out_path, is_dir=False, label="--out")
    clean_resolved: Path | None = None
    if clean_out_path is not None:
        clean_resolved = _assert_safe_lmv_path(clean_out_path, is_dir=False, label="--clean-out")
        if clean_resolved == out_resolved:
            raise ValueError("--out 与 --clean-out 不能指向同一输出文件")
    if synthetic_test:
        _enforce_synthetic_test_guard(p_dir, out_path=out_resolved, clean_out_path=clean_resolved)
    _assert_not_immutable_delivered_master(out_resolved, p_dir)
    if clean_resolved is not None:
        _assert_not_immutable_delivered_master(clean_resolved, p_dir)
    use_state_db = not synthetic_test

    if use_state_db and not (p_dir / "state.db").is_file():
        raise FileNotFoundError(
            f"缺少项目状态库 {p_dir / 'state.db'}（正式与粗剪出片必须通过 state_db.gate 门禁）"
        )

    if edit_path is not None:
        ej_raw = Path(edit_path)
        ej_file = ej_raw if ej_raw.is_absolute() else (p_dir / ej_raw)
    else:
        ej_file = p_dir / "edit.json"
        if not ej_file.is_file() and (p_dir / "edit" / "edit.json").is_file():
            ej_file = p_dir / "edit" / "edit.json"
    if not ej_file.is_file():
        raise FileNotFoundError(f"Missing edit.json: {ej_file}")

    edit_sha = state_db.sha256_file(ej_file)
    edit = json.loads(ej_file.read_text(encoding="utf-8"))

    # 1. Validate edit.json top-level clock & geometry (Section 7.2 / Appendix F.5)
    if int(edit.get("fps", 0)) != 24 or int(edit.get("sample_rate", 0)) != 48000:
        raise ValueError("edit.json requires fps=24 and sample_rate=48000 (Hard Rule 15)")
    size = edit.get("size")
    if not isinstance(size, Sequence) or len(size) != 2:
        raise ValueError("edit.json requires size=[W, H]")
    W, H = int(size[0]), int(size[1])
    if W < 32 or H < 32:
        raise ValueError(f"Invalid output size: {W}x{H}")

    total_frames = int(edit["total_frames"])
    tail_frames = int(edit.get("tail_frames", 0))
    if tail_frames < 0 or total_frames <= 0:
        raise ValueError("Invalid total_frames / tail_frames in edit.json")

    song_cfg = edit["song"]
    song_path = resolve_media_path(str(song_cfg["file"]), p_dir)
    if not song_path.is_file():
        raise FileNotFoundError(f"Missing master song WAV: {song_path}")
    song_disk_sha = state_db.sha256_file(song_path)
    if song_disk_sha != str(song_cfg["sha256"]).strip().lower():
        raise ValueError(f"Master WAV hash mismatch for {song_path}: disk={song_disk_sha} != edit.json")
    wav_meta = inspect_master_wav(song_path)
    if int(song_cfg["samples"]) != wav_meta["samples"]:
        raise ValueError(
            f"Master WAV sample count mismatch: edit.json={song_cfg['samples']} != ffprobe={wav_meta['samples']}"
        )
    expected_total = math.ceil(wav_meta["samples"] / 2000) + tail_frames
    if total_frames != expected_total:
        raise ValueError(
            f"E_TOTAL_FRAMES: total_frames={total_frames} != ceil({wav_meta['samples']}/2000)+{tail_frames}={expected_total}"
        )

    clips: list[dict[str, Any]] = [dict(c) for c in edit.get("clips", [])]
    if not clips:
        raise ValueError("edit.json clips list must not be empty")

    # Sort & check left-closed right-open timeline continuity
    for idx, c in enumerate(clips):
        of = int(c["out_frame"])
        nf = int(c["frames"])
        if of < 0 or nf <= 0 or of + nf > total_frames:
            raise ValueError(f"Clip #{idx} ({c.get('shot')}) out of timeline bounds [0, {total_frames})")
        if idx > 0:
            prev_end = int(clips[idx - 1]["out_frame"]) + int(clips[idx - 1]["frames"])
            if of != prev_end:
                raise ValueError(
                    f"E_TIMELINE_GAP_OR_OVERLAP: clip {clips[idx - 1].get('shot')} ends at {prev_end}, "
                    f"next clip {c.get('shot')} starts at {of} (must be contiguous left-closed right-open)"
                )
        cr = str(c.get("cut_reason", ""))
        if cr not in ALLOWED_CUT_REASONS:
            raise ValueError(f"Clip {c.get('shot')}: invalid cut_reason={cr!r}, allowed={sorted(ALLOWED_CUT_REASONS)}")
        tr = c.get("transition_out") or {"type": "cut"}
        tr_t = str(tr.get("type", "cut"))
        if tr_t not in ALLOWED_TRANSITIONS:
            raise ValueError(f"Clip {c.get('shot')}: invalid transition_out.type={tr_t!r}")
        if tr_t != "cut":
            if idx == len(clips) - 1:
                raise ValueError(f"Last clip {c.get('shot')} cannot have outgoing non-cut transition {tr_t!r}")
            tr_n = int(tr.get("frames", 0))
            if tr_n < 2 or tr_n > min(nf, int(clips[idx + 1]["frames"])):
                raise ValueError(f"Invalid transition frames={tr_n} at clip {c.get('shot')}")

    timeline_start = int(clips[0]["out_frame"])
    timeline_end = int(clips[-1]["out_frame"]) + int(clips[-1]["frames"])
    full_timeline = (timeline_start == 0) and (timeline_end == total_frames)
    if mode == "final" and not full_timeline:
        raise ValueError(
            f"Final mode requires clips covering full song timeline [0, {total_frames}), got [{timeline_start}, {timeline_end})"
        )

    # 2. Enforce state_db.gate on EVERY clip BEFORE touching frames!
    transition_name = "clip_to_rough_cut" if mode == "preview" else "clip_to_final_edit"
    proj_tier = "internal"
    if use_state_db:
        pmeta = state_db.get_project_meta(p_dir)
        if pmeta is not None:
            proj_tier = str(pmeta["license_tier"])

    clip_paths: list[Path] = []
    clip_shas: list[str] = []
    gate_details_by_shot: dict[str, Any] = {}

    for c in clips:
        cp = resolve_media_path(str(c["source"]), p_dir)
        if cp.name.lower() == "master.mp4":
            raise ValueError(f"E_FORBIDDEN_MASTER_MP4: 严禁使用 master.mp4 ({cp})，必须使用 candidate.mp4")
        if not cp.is_file():
            raise FileNotFoundError(f"Missing clip source file: {cp}")
        c_sha = str(c["sha256"]).strip().lower()
        disk_c_sha = state_db.sha256_file(cp)
        if disk_c_sha != c_sha:
            raise ValueError(
                f"hash_mismatch: 镜头 {c['shot']} 磁盘哈希 {disk_c_sha[:16]} 与 edit.json {c_sha[:16]} 不符"
            )
        if use_state_db:
            ok, reasons, det = state_db.gate(
                transition_name,
                p_dir,
                shot=str(c["shot"]),
                version=str(c["version"]) if c.get("version") else None,
                file_path=cp,
                file_sha256=c_sha,
            )
            if not ok:
                raise PermissionError(
                    f"state_db.gate({transition_name!r}) 拒绝镜头 {c['shot']}: {'; '.join(reasons)}"
                )
            gate_details_by_shot[str(c["shot"])] = det
        clip_paths.append(cp)
        clip_shas.append(c_sha)

    # 3. Validate & load LUT (Section 11.1 #3)
    grade_cfg = edit.get("grade") or {"lut": None, "lut_input": "display", "strength": 0.0}
    if str(grade_cfg.get("lut_input", "display")) != "display":
        raise ValueError(
            f"E_LUT_INPUT_DOMAIN: lut_input={grade_cfg.get('lut_input')!r} != 'display' (Section 11.1 #3)"
        )
    lut_strength = float(grade_cfg.get("strength", 1.0))
    lut_raw = grade_cfg.get("lut")
    lut_arr: np.ndarray | None = None
    lut_dmin: np.ndarray | None = None
    lut_dmax: np.ndarray | None = None
    lut_path: Path | None = None
    lut_sha: str | None = None
    identity_lut_err = 0.0
    if lut_raw:
        lut_path = resolve_media_path(str(lut_raw), p_dir)
        lut_sha = state_db.sha256_file(lut_path)
        lut_size, lut_arr, lut_dmin, lut_dmax = parse_cube_lut(lut_path)
        identity_lut_err = verify_identity_lut(lut_size)

    # 4. Validate & initialize layers (`composite` vs `graphics`) + matte lineage
    comp_layers: list[_LayerReader] = []
    gfx_layers: list[_LayerReader] = []
    layer_records: list[dict[str, Any]] = []
    matte_records: list[dict[str, Any]] = []

    for lyr in edit.get("layers", []):
        for req_k in ("file", "sha256", "out_frame", "frames", "source_in", "alpha", "domain", "blend", "stage", "matte"):
            if req_k not in lyr:
                raise ValueError(f"Layer missing required field {req_k!r} (Appendix F.5 #5)")
        if str(lyr["stage"]) == "graphics" and str(lyr["domain"]) != "display":
            raise ValueError(
                f"E_GRAPHICS_DOMAIN: graphics 阶段图层 {lyr['file']} domain={lyr['domain']!r} != 'display' (Section 10.2)"
            )
        l_path = resolve_media_path(str(lyr["file"]), p_dir)
        l_raw_is_seq = is_sequence_pattern(str(lyr["file"]))
        actual_l_sha, l_is_seq, l_manifest_bytes, l_seq_files = _compute_asset_or_sequence_digest(
            l_path,
            start_frame=int(lyr["source_in"]),
            frames=int(lyr["frames"]) if l_raw_is_seq else None,
        )
        expected_l_sha = str(lyr["sha256"]).strip().lower()
        if actual_l_sha != expected_l_sha:
            raise ValueError(
                f"Layer hash mismatch for {lyr['file']}: disk={actual_l_sha[:16]} != edit.json={expected_l_sha[:16]}"
            )
        layer_records.append(
            {
                "path": l_path,
                "raw": str(lyr["file"]),
                "sha256": actual_l_sha,
                "stage": str(lyr["stage"]),
                "source_in": int(lyr["source_in"]),
                "frames": int(lyr["frames"]),
                "is_seq": l_is_seq,
                "manifest_bytes": l_manifest_bytes,
                "frame_count": len(l_seq_files),
            }
        )

        matte_raw_val = lyr.get("matte")
        if matte_raw_val is not None and str(matte_raw_val).strip():
            m_raw_str = str(matte_raw_val).strip()
            m_path = resolve_media_path(m_raw_str, p_dir)
            actual_m_sha, m_is_seq, m_manifest_bytes, m_seq_files = _compute_asset_or_sequence_digest(
                m_path,
                frames=None,
            )
            expected_m_raw = lyr.get("matte_sha256")
            if expected_m_raw is not None and str(expected_m_raw).strip():
                expected_m_sha = str(expected_m_raw).strip().lower()
                if actual_m_sha != expected_m_sha:
                    raise ValueError(
                        f"Matte hash mismatch for {m_raw_str}: disk={actual_m_sha[:16]} != edit.json={expected_m_sha[:16]}"
                    )
            matte_records.append(
                {
                    "path": m_path,
                    "raw": m_raw_str,
                    "sha256": actual_m_sha,
                    "is_seq": m_is_seq,
                    "manifest_bytes": m_manifest_bytes,
                    "frame_count": len(m_seq_files),
                }
            )

        reader = _LayerReader(lyr, p_dir, W, H)
        if reader.stage == "composite":
            comp_layers.append(reader)
        elif reader.stage == "graphics":
            gfx_layers.append(reader)
        else:
            raise ValueError(f"Invalid layer stage={reader.stage!r}")

    # 5. Build per-clip frame maps, transition handle requirements & decoded frames
    clip_runtimes: list[dict[str, Any]] = []
    for idx, c in enumerate(clips):
        is_sing = _is_singing_clip(c, p_dir, use_state_db)
        if is_sing and idx > 0:
            prev_tr = (clips[idx - 1].get("transition_out") or {}).get("type", "cut")
            if prev_tr == "dissolve":
                raise ValueError(f"E_SINGING_DISSOLVE: 口型镜头 {c['shot']} 严禁使用叠化转场切入")
        fmap = build_clip_frame_map(c, is_singing=is_sing)

        extra_before = 0
        if idx > 0:
            prev_tr_cfg = clips[idx - 1].get("transition_out") or {"type": "cut"}
            if prev_tr_cfg.get("type", "cut") != "cut":
                n_tr = int(prev_tr_cfg["frames"])
                extra_before = n_tr - (n_tr // 2)

        extra_after = 0
        cur_tr_cfg = c.get("transition_out") or {"type": "cut"}
        if cur_tr_cfg.get("type", "cut") != "cut":
            n_tr = int(cur_tr_cfg["frames"])
            extra_after = n_tr - (n_tr // 2)

        slope_head = (fmap[1] - fmap[0]) if len(fmap) > 1 else 1
        slope_tail = (fmap[-1] - fmap[-2]) if len(fmap) > 1 else 1
        ext_map: dict[int, int] = {i: fmap[i] for i in range(len(fmap))}
        for b in range(1, extra_before + 1):
            src_idx = fmap[0] - b * slope_head
            if src_idx < 0:
                raise ValueError(
                    f"E_TRANSITION_HANDLE: 镜头 {c['shot']} 片头把手不足以覆盖转场 (需要源帧 {src_idx} < 0)"
                )
            ext_map[-b] = src_idx
        for a in range(1, extra_after + 1):
            src_idx = fmap[-1] + a * slope_tail
            if src_idx < 0:
                raise ValueError(f"E_TRANSITION_HANDLE: 镜头 {c['shot']} 片尾把手越界 ({src_idx} < 0)")
            ext_map[len(fmap) - 1 + a] = src_idx

        needed_src = set(ext_map.values())
        # Also include prev frame for DIS shutter drag if requested
        shutter_cfg = c.get("shutter_drag") or (edit.get("finish") or {}).get("shutter_drag")
        if shutter_cfg:
            needed_src |= {max(0, s - 1) for s in list(needed_src)}

        frames_disp, src_count, src_meta = decode_candidate_clip_display_frames(clip_paths[idx], W, H, needed_src)
        motion_sched = build_clip_motion_schedule(c, W, H, fps=24, extra_before=extra_before, extra_after=extra_after)

        match_cfg = c.get("match") or {"exposure_ev": 0.0, "gain": [1.0, 1.0, 1.0]}
        ev = float(match_cfg.get("exposure_ev", 0.0))
        gain_vec = np.asarray(match_cfg.get("gain", [1.0, 1.0, 1.0]), dtype=np.float32).reshape((1, 1, 3))
        mult = np.float32(2.0 ** ev) * gain_vec
        needs_match_rolloff = bool(np.any(mult > np.float32(1.000001)))

        clip_runtimes.append(
            {
                "index": idx,
                "clip": c,
                "path": clip_paths[idx],
                "sha256": clip_shas[idx],
                "out_frame": int(c["out_frame"]),
                "frames": int(c["frames"]),
                "ext_map": ext_map,
                "frames_disp": frames_disp,
                "src_count": src_count,
                "src_meta": src_meta,
                "motion": motion_sched,
                "mult": mult,
                "needs_match_rolloff": needs_match_rolloff,
                "shutter_cfg": shutter_cfg,
            }
        )

    finish_cfg = edit.get("finish") or {}
    use_halation = bool(finish_cfg.get("halation", True))
    bloom_strength = float(finish_cfg.get("bloom", 0.25 if use_halation else 0.0))
    ca_px = float(finish_cfg.get("chromatic_aberration_px", 0.35 if use_halation else 0.0))
    vignette_strength = float(finish_cfg.get("vignette", 0.05 if use_halation else 0.0))
    grain_strength = float(finish_cfg.get("grain", 0.018))
    opt_cache = _OpticalGeometryCache(W, H, ca_px, vignette_strength)

    # Helper to evaluate Steps 2 -> 5 for a single clip at `local_idx` & `timeline_frame`
    worst_exterior_codes = 0.0

    def _eval_clip_linear(
        rt: dict[str, Any],
        local_idx: int,
        timeline_frame: int,
    ) -> tuple[np.ndarray, np.ndarray, dict[int, np.ndarray]]:
        nonlocal worst_exterior_codes
        src_f = rt["ext_map"][local_idx]
        disp_src = rt["frames_disp"][src_f]

        # Step 2: Exact sRGB EOTF -> linear float32
        lin_raw = srgb_to_linear(disp_src)

        # Step 3: Shot exposure/gain match + highlight rolloff above 0.8 when brightened
        lin_hot = lin_raw * rt["mult"]
        if rt["needs_match_rolloff"]:
            lin = highlight_rolloff(lin_hot, 0.8)
        else:
            lin = np.clip(lin_hot, np.float32(0.0), np.float32(1.0))

        # Step 4: Linear-light compositing (stage == 'composite') BEFORE geometric move()!
        for l_reader in comp_layers:
            if not l_reader.covers_timeline_frame(timeline_frame):
                continue
            fg_rgba = l_reader.get_rgba(timeline_frame)
            if fg_rgba is None:
                continue
            p_matte = l_reader.get_matte(src_f)
            lin, lin_hot, _, ext_rep = composite_linear_layer(
                lin,
                fg_rgba,
                alpha_mode=l_reader.alpha,
                domain=l_reader.domain,
                blend=l_reader.blend,
                person_matte=p_matte,
                bg_hot=lin_hot,
            )
            worst_exterior_codes = max(worst_exterior_codes, float(ext_rep["max_codes_10bit"]))

        # Step 5a: Single-pass Appendix A15 move() (and synchronized person matte transform for graphics)
        k_eff, th_eff, dx_eff, dy_eff = rt["motion"][local_idx]
        need_warp = (abs(k_eff - 1.0) > 1e-7) or (abs(th_eff) > 1e-7) or (abs(dx_eff) > 1e-7) or (abs(dy_eff) > 1e-7)
        if need_warp:
            lin = move(lin, k_eff, th_eff, dx_eff, dy_eff)
            lin_hot = move(lin_hot, k_eff, th_eff, dx_eff, dy_eff)

        gfx_mattes: dict[int, np.ndarray] = {}
        for g_idx, g_reader in enumerate(gfx_layers):
            if g_reader.matte_path is not None and g_reader.covers_timeline_frame(timeline_frame):
                gm = g_reader.get_matte(src_f)
                if gm is not None:
                    if need_warp:
                        gm = move(gm, k_eff, th_eff, dx_eff, dy_eff)
                    gfx_mattes[g_idx] = gm

        # Step 5b: Optional DIS optical-flow linear directional blur
        scfg = rt["shutter_cfg"]
        if scfg:
            prev_src_f = max(0, src_f - 1)
            if prev_src_f != src_f and prev_src_f in rt["frames_disp"]:
                prev_lin = srgb_to_linear(rt["frames_disp"][prev_src_f]) * rt["mult"]
                if rt["needs_match_rolloff"]:
                    prev_lin = highlight_rolloff(prev_lin, 0.8)
                if need_warp:
                    prev_lin = move(prev_lin, k_eff, th_eff, dx_eff, dy_eff)
                sh_amt = float(scfg.get("shutter", 0.5)) if isinstance(scfg, Mapping) else 0.5
                f_boxes = scfg.get("face_boxes") if isinstance(scfg, Mapping) else None
                lin = directional_flow_blur(prev_lin, lin, shutter=sh_amt, face_boxes=f_boxes)

        return lin, lin_hot, gfx_mattes

    # Map every timeline frame to its primary clip index & active centered transition (if any)
    frame_to_clip: dict[int, int] = {}
    for idx, rt in enumerate(clip_runtimes):
        for f in range(rt["out_frame"], rt["out_frame"] + rt["frames"]):
            frame_to_clip[f] = idx

    # Precompute centered transition windows: cut_frame = clip_a.out_frame + clip_a.frames
    transitions_at_frame: dict[int, tuple[int, int, str, float]] = {}
    for idx in range(len(clip_runtimes) - 1):
        tr_cfg = clip_runtimes[idx]["clip"].get("transition_out") or {"type": "cut"}
        tr_type = str(tr_cfg.get("type", "cut"))
        if tr_type == "cut":
            continue
        n_tr = int(tr_cfg["frames"])
        cut_f = clip_runtimes[idx]["out_frame"] + clip_runtimes[idx]["frames"]
        win_start = cut_f - (n_tr // 2)
        for step in range(n_tr):
            tf = win_start + step
            if timeline_start <= tf < timeline_end:
                u = (step + 0.5) / float(n_tr)
                transitions_at_frame[tf] = (idx, idx + 1, tr_type, u)

    # Forbid output paths colliding with any input file
    protected_inputs = {ej_file.resolve(), song_path.resolve(), *(p.resolve() for p in clip_paths)}
    if lut_path is not None:
        protected_inputs.add(lut_path.resolve())
    for lrec in layer_records:
        if not lrec["is_seq"]:
            protected_inputs.add(Path(lrec["path"]).resolve())
    for mrec in matte_records:
        if not mrec["is_seq"]:
            protected_inputs.add(Path(mrec["path"]).resolve())
    if out_resolved in protected_inputs or (clean_resolved is not None and clean_resolved in protected_inputs):
        raise PermissionError("输出路径不能覆盖输入素材、歌曲母带或 edit.json (Hard Rule 19)")
    render_count = (total_frames if full_timeline else (timeline_end - timeline_start))

    main_enc = _ProRes4444PipeEncoder(
        out_resolved,
        width=W,
        height=H,
        fps=24,
        wav_path=song_path,
        pcm_codec=wav_meta["out_pcm_codec"],
        audio_start_frame=timeline_start,
        render_frames=render_count,
        full_timeline=full_timeline,
    )
    clean_enc = (
        _ProRes4444PipeEncoder(
            clean_resolved,
            width=W,
            height=H,
            fps=24,
            wav_path=song_path,
            pcm_codec=wav_meta["out_pcm_codec"],
            audio_start_frame=timeline_start,
            render_frames=render_count,
            full_timeline=full_timeline,
        )
        if clean_resolved is not None
        else None
    )

    last_lin: np.ndarray | None = None
    last_hot: np.ndarray | None = None
    flash_tracker = _RollingFlashTracker()
    frame_range = range(0, total_frames) if full_timeline else range(timeline_start, timeline_end)

    try:
        for tf in frame_range:
            if tf in transitions_at_frame:
                idx_a, idx_b, tr_type, u = transitions_at_frame[tf]
                rt_a = clip_runtimes[idx_a]
                rt_b = clip_runtimes[idx_b]
                lin_a, hot_a, mattes_a = _eval_clip_linear(rt_a, tf - rt_a["out_frame"], tf)
                lin_b, hot_b, mattes_b = _eval_clip_linear(rt_b, tf - rt_b["out_frame"], tf)
                lin_cur, hot_cur = _blend_transition_linear(lin_a, hot_a, lin_b, hot_b, tr_type, u)
                gfx_mattes_cur = mattes_a if u < 0.5 else mattes_b
                last_lin, last_hot = lin_cur, hot_cur
            elif tf in frame_to_clip:
                rt = clip_runtimes[frame_to_clip[tf]]
                lin_cur, hot_cur, gfx_mattes_cur = _eval_clip_linear(rt, tf - rt["out_frame"], tf)
                last_lin, last_hot = lin_cur, hot_cur
            else:
                # Tail frames beyond song end (when tail_frames > 0 and clips ended at ceil(samples/2000)): black frame
                lin_cur = np.zeros((H, W, 3), dtype=np.float32) if last_lin is None else np.zeros_like(last_lin)
                hot_cur = lin_cur
                gfx_mattes_cur = {}

            # Step 6: Linear optical chain (halation, bloom, <=0.5px edge CA, float32 vignette) -> [0, 1]
            lin_opt = apply_optical_chain(
                lin_cur,
                hot_cur,
                halation=use_halation,
                bloom_strength=bloom_strength,
                ca_px=ca_px,
                vignette_strength=vignette_strength,
                cache=opt_cache,
            )

            # Step 7: Exact sRGB OETF -> display [0, 1]
            disp = linear_to_srgb(lin_opt)

            # Step 8: .cube 3D LUT trilinear interpolation in display domain
            if lut_arr is not None and lut_strength > 0.0:
                disp = apply_lut3d_trilinear(
                    disp,
                    lut_arr,
                    domain_min=lut_dmin,
                    domain_max=lut_dmax,
                    strength=lut_strength,
                )

            # Step 9a: Optional --clean-out branch BEFORE graphics overlay (still gets film grain!)
            if clean_enc is not None:
                clean_disp = apply_film_grain(disp, strength=grain_strength, frame_index=tf, base_seed=7007)
                clean_enc.write_frame_bytes(rgb_display_to_yuv444p10le_bytes(clean_disp, frame_index=tf))

            # Step 9b: Display-domain straight-alpha graphics overlay (clearing alpha <= 2/255 to 0)
            for g_idx, g_reader in enumerate(gfx_layers):
                if not g_reader.covers_timeline_frame(tf):
                    continue
                g_rgba = g_reader.get_rgba(tf)
                if g_rgba is None:
                    continue
                disp, _ = composite_display_graphics(
                    disp,
                    g_rgba,
                    alpha_mode=g_reader.alpha,
                    person_matte=gfx_mattes_cur.get(g_idx),
                )

            # Step 9c: Preview mode visible watermark ("粗剪，未验收")
            if mode == "preview":
                disp = burn_preview_watermark(disp, PREVIEW_WATERMARK_TEXT)

            # Step 10: Luminance-weighted per-frame film grain + 10-bit triangular dither -> ProRes 4444
            disp_grained = apply_film_grain(disp, strength=grain_strength, frame_index=tf, base_seed=7007)
            flash_tracker.update(disp_grained)
            main_enc.write_frame_bytes(rgb_display_to_yuv444p10le_bytes(disp_grained, frame_index=tf))

        # Post-render SHA-256 integrity re-check on all layer & matte files/sequences before finalizing
        for lrec in layer_records:
            post_l_sha = compute_asset_or_sequence_sha256(
                lrec["path"],
                start_frame=lrec["source_in"],
                frames=lrec["frames"] if lrec["is_seq"] else None,
            )
            if post_l_sha != lrec["sha256"]:
                raise ValueError(f"Layer {lrec['raw']} modified during render: {post_l_sha[:16]} != {lrec['sha256'][:16]}")
        for mrec in matte_records:
            post_m_sha = compute_asset_or_sequence_sha256(mrec["path"], frames=None)
            if post_m_sha != mrec["sha256"]:
                raise ValueError(f"Matte {mrec['raw']} modified during render: {post_m_sha[:16]} != {mrec['sha256'][:16]}")

        main_enc.close()
        if clean_enc is not None:
            clean_enc.close()
    except BaseException:
        main_enc.abort()
        if clean_enc is not None:
            clean_enc.abort()
        raise

    out_sha = state_db.sha256_file(out_resolved)
    clean_sha = state_db.sha256_file(clean_resolved) if clean_resolved is not None else None
    max_flashes_1s = flash_tracker.max_flashes_per_sec()

    # Register output artifact(s) in state.db so lineage & preview-watermark lock are enforced
    if use_state_db:
        parent_shas: list[str] = []

        def _add_parent(s_val: str) -> None:
            if s_val not in parent_shas:
                parent_shas.append(s_val)

        for csha in clip_shas:
            _add_parent(csha)

        # Ensure edit.json exists in artifacts without laundering existing rows
        if state_db.get_artifact(p_dir, edit_sha) is None:
            state_db.register_artifact(
                p_dir,
                path=ej_file,
                kind="edit_json",
                sha256=edit_sha,
                is_trial=False,
                license_tier=proj_tier,
                recorded_by="post.py",
            )
        _add_parent(edit_sha)

        # NEVER auto-launder unknown external audio_master, lut, layer, or matte as license_tier='release'!
        if state_db.get_artifact(p_dir, song_disk_sha) is None:
            song_tier, song_meta = _resolve_unregistered_input_provenance(
                p_dir,
                song_path,
                song_disk_sha,
                kind="audio_master",
                proj_tier=proj_tier,
            )
            state_db.register_artifact(
                p_dir,
                path=song_path,
                kind="audio_master",
                sha256=song_disk_sha,
                is_trial=False,
                license_tier=song_tier,
                metadata=song_meta,
                recorded_by="post.py",
            )
        _add_parent(song_disk_sha)

        if lut_path is not None and lut_sha is not None:
            if state_db.get_artifact(p_dir, lut_sha) is None:
                lut_tier, lut_meta = _resolve_unregistered_input_provenance(
                    p_dir,
                    lut_path,
                    lut_sha,
                    kind="lut",
                    proj_tier=proj_tier,
                )
                state_db.register_artifact(
                    p_dir,
                    path=lut_path,
                    kind="lut",
                    sha256=lut_sha,
                    is_trial=False,
                    license_tier=lut_tier,
                    metadata=lut_meta,
                    recorded_by="post.py",
                )
            _add_parent(lut_sha)

        for lrec in layer_records:
            lsha = str(lrec["sha256"])
            if state_db.get_artifact(p_dir, lsha) is None:
                l_tier, l_meta = _resolve_unregistered_input_provenance(
                    p_dir,
                    Path(lrec["path"]),
                    lsha,
                    kind="layer",
                    proj_tier=proj_tier,
                )
                if lrec["is_seq"]:
                    assert lrec["manifest_bytes"] is not None
                    reg_l_path = _write_sequence_manifest_file(p_dir, lsha, lrec["manifest_bytes"])
                    seq_l_meta = {
                        "is_sequence": True,
                        "sequence_pattern": str(lrec["path"]),
                        "source_in": int(lrec["source_in"]),
                        "frame_count": int(lrec["frame_count"]),
                    }
                else:
                    reg_l_path = Path(lrec["path"])
                    seq_l_meta = {}
                state_db.register_artifact(
                    p_dir,
                    path=reg_l_path,
                    kind="layer",
                    sha256=lsha,
                    is_trial=False,
                    license_tier=l_tier,
                    metadata={**seq_l_meta, **l_meta},
                    recorded_by="post.py",
                )
            _add_parent(lsha)

        for mrec in matte_records:
            msha = str(mrec["sha256"])
            if state_db.get_artifact(p_dir, msha) is None:
                m_tier, m_meta = _resolve_unregistered_input_provenance(
                    p_dir,
                    Path(mrec["path"]),
                    msha,
                    kind="matte",
                    proj_tier=proj_tier,
                )
                if mrec["is_seq"]:
                    assert mrec["manifest_bytes"] is not None
                    reg_m_path = _write_sequence_manifest_file(p_dir, msha, mrec["manifest_bytes"])
                    seq_m_meta = {
                        "is_sequence": True,
                        "sequence_pattern": str(mrec["path"]),
                        "frame_count": int(mrec["frame_count"]),
                    }
                else:
                    reg_m_path = Path(mrec["path"])
                    seq_m_meta = {}
                state_db.register_artifact(
                    p_dir,
                    path=reg_m_path,
                    kind="matte",
                    sha256=msha,
                    is_trial=False,
                    license_tier=m_tier,
                    metadata={**seq_m_meta, **m_meta},
                    recorded_by="post.py",
                )
            _add_parent(msha)

        # Compute honest 4-key POST_HARD_CHECKS_16_4 statuses (MAJOR-R2-6 / Hard Rule 22)
        timeline_chk = "通过" if full_timeline else "未检查"
        if full_timeline and render_count >= 2:
            flash_chk = "通过" if max_flashes_1s <= 2 else "失败"
        else:
            flash_chk = "未检查"

        if comp_layers:
            composite_chk = "通过" if worst_exterior_codes <= 1.0 else "失败"
        else:
            composite_chk = "不适用"

        if not gfx_layers:
            graphics_chk = "不适用"
        else:
            graphics_chk = "未检查"
            gfx_layer_shas = [str(r["sha256"]) for r in layer_records if r["stage"] == "graphics"]
            if gfx_layer_shas:
                conn_g = state_db.connect(p_dir, init_schema=False)
                try:
                    gfx_verdicts: list[str] = []
                    for gsha in gfx_layer_shas:
                        grow = conn_g.execute(
                            "SELECT hard_checks_json FROM version_states WHERE file_sha256 = ? ORDER BY id DESC LIMIT 1;",
                            (gsha,),
                        ).fetchone()
                        if grow is None:
                            gfx_verdicts.append("未检查")
                        else:
                            try:
                                ghm = json.loads(grow["hard_checks_json"] or "{}")
                            except ValueError:
                                ghm = {}
                            gfx_verdicts.append(str(ghm.get("graphics", "未检查")))
                    if any(state_db._is_explicit_fail_check(v) for v in gfx_verdicts):
                        graphics_chk = "失败"
                    elif all(state_db._is_check_passed(v) for v in gfx_verdicts):
                        graphics_chk = "通过"
                finally:
                    conn_g.close()

        post_hard_checks_16_4: dict[str, str] = {
            "timeline": timeline_chk,
            "flash": flash_chk,
            "graphics": graphics_chk,
            "composite": composite_chk,
        }

        is_preview = mode == "preview"
        master_meta: dict[str, Any] = {
            "mode": mode,
            "is_preview_watermark": is_preview,
            "watermark_text": PREVIEW_WATERMARK_TEXT if is_preview else None,
            "edit_sha256": edit_sha,
            "clean_master_sha256": clean_sha,
            "total_frames": render_count,
            "max_flashes_per_sec": max_flashes_1s,
            "worst_exterior_codes_10bit": round(worst_exterior_codes, 5),
        }
        state_db.register_artifact(
            p_dir,
            path=out_resolved,
            kind="preview_master" if is_preview else "master",
            sha256=out_sha,
            is_trial=False,
            license_tier="internal" if is_preview else proj_tier,
            parent_sha256s=parent_shas,
            metadata=master_meta,
            recorded_by="post.py",
        )
        if not is_preview:
            state_db.record_version_state(
                p_dir,
                shot="MASTER",
                version=out_resolved.stem,
                file_sha256=out_sha,
                file_path=out_resolved,
                execution="成功",
                hard_checks=post_hard_checks_16_4,
                recorded_by="post.py",
            )
        if clean_resolved is not None and clean_sha is not None:
            state_db.register_artifact(
                p_dir,
                path=clean_resolved,
                kind="clean_master",
                sha256=clean_sha,
                is_trial=False,
                license_tier=proj_tier,
                parent_sha256s=parent_shas,
                metadata={
                    "mode": "final",
                    "is_preview_watermark": False,
                    "is_clean_master": True,
                    "edit_sha256": edit_sha,
                },
                recorded_by="post.py",
            )

    return {
        "ok": True,
        "mode": mode,
        "project_dir": str(p_dir),
        "edit_json": str(ej_file),
        "edit_sha256": edit_sha,
        "out": str(out_resolved),
        "out_sha256": out_sha,
        "clean_out": str(clean_resolved) if clean_resolved else None,
        "clean_out_sha256": clean_sha,
        "frames_rendered": render_count,
        "size": [W, H],
        "fps": 24,
        "pcm_codec": wav_meta["out_pcm_codec"],
        "is_preview_watermark": mode == "preview",
        "max_flashes_per_sec": max_flashes_1s,
        "identity_lut_max_error_codes": round(identity_lut_err * 1023.0, 5),
        "worst_exterior_codes_10bit": round(worst_exterior_codes, 5),
        "clip_gates": {k: v.get("transition") for k, v in gate_details_by_shot.items()},
    }


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="post.py",
        description="LMV 7.0 Float32 Linear-Light Editorial & Finishing Engine (Section 7.8)",
    )
    ap.add_argument("--project", required=True, help="Project directory containing state.db / edit.json")
    ap.add_argument("--edit", default=None, help="Path to edit.json (default: <project>/edit.json)")
    ap.add_argument(
        "--mode",
        choices=("preview", "final"),
        default="final",
        help="preview (clip_to_rough_cut + watermark) or final (clip_to_final_edit)",
    )
    ap.add_argument("--out", required=True, help="Output ProRes 4444 archive/preview MOV path")
    ap.add_argument("--clean-out", default=None, help="Optional clean master ProRes 4444 MOV (before graphics)")
    ap.add_argument(
        "--synthetic-test",
        action="store_true",
        help="Isolated unit-test flag (strictly refused on projects/ or existing state.db!)",
    )
    ap.add_argument("--json", action="store_true", help="Emit structured JSON summary to stdout")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        res = render_edit(
            project_dir=args.project,
            edit_path=args.edit,
            mode=args.mode,
            out_path=args.out,
            clean_out_path=args.clean_out,
            synthetic_test=bool(args.synthetic_test),
        )
    except (ValueError, PermissionError, FileNotFoundError, RuntimeError, OSError) as exc:
        print(f"LMV post stopped | {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        wm_tag = " [粗剪，未验收]" if res["is_preview_watermark"] else ""
        print(
            f"post ({res['mode']}){wm_tag} | {res['frames_rendered']}f {res['size'][0]}x{res['size'][1]} "
            f"| out={res['out']} ({res['out_sha256'][:16]}…)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
