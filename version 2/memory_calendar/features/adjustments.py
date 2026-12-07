"""Non-destructive colour adjustments and named presets.

Adjustments live in the library database next to rotation and crop, so they are
reversible, copyable between photos, and never rewrite the original file. The
math is deliberately simple and predictable: a photographer should be able to
guess what a slider does from its name.
"""
import json
import math

from PIL import Image, ImageEnhance

ADJUSTMENT_FIELDS = (
    "temperature",   # -100 (cool) .. 100 (warm)
    "tint",          # -100 (green) .. 100 (magenta)
    "brightness",    # -100..100
    "contrast",      # -100..100
    "saturation",    # -100..100
    "highlights",    # -100..100
    "shadows",       # -100..100
    "whites",        # -100..100, upper midtones / near-white balance
    "sharpness",     # 0..100
)

ADJUSTMENT_LIMITS = {name: (-100.0, 100.0) for name in ADJUSTMENT_FIELDS}
ADJUSTMENT_LIMITS["sharpness"] = (0.0, 100.0)
ADJUSTMENT_DEFAULTS = {name: 0.0 for name in ADJUSTMENT_FIELDS}
PRESET_KEY = "edit_presets"


def clamp_adjustments(values):
    """Return a full, validated adjustment dict (unknown keys dropped)."""
    out = dict(ADJUSTMENT_DEFAULTS)
    if not isinstance(values, dict):
        return out
    for name, (lo, hi) in ADJUSTMENT_LIMITS.items():
        try:
            v = float(values.get(name, 0.0) or 0.0)
        except (TypeError, ValueError):
            v = 0.0
        if math.isnan(v) or math.isinf(v):
            v = 0.0
        out[name] = max(lo, min(hi, v))
    return out


def is_neutral(values):
    return not any(abs(float(values.get(k, 0.0) or 0.0)) > 0.01
                   for k in ADJUSTMENT_FIELDS)


def adjustments_from_row(row):
    if not row:
        return dict(ADJUSTMENT_DEFAULTS)
    raw = row.get("adjustments")
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = None
    if not isinstance(raw, dict):
        # Older rows may store one column per field.
        raw = {name: row.get("adj_" + name, 0.0)
               for name in ADJUSTMENT_FIELDS
               if row.get("adj_" + name) is not None}
    return clamp_adjustments(raw)


def profile_signature(row):
    """Compact string for cache keys: empty when the photo is untouched."""
    adj = adjustments_from_row(row)
    if is_neutral(adj):
        return ""
    return ",".join("%s=%.1f" % (k, adj[k]) for k in ADJUSTMENT_FIELDS
                    if abs(adj[k]) > 0.01)


def _curve_lut(shadows, highlights, whites):
    """Per-channel tone curve for shadow lift / highlight / white balance."""
    if not shadows and not highlights and not whites:
        return None
    s = shadows / 100.0
    h = highlights / 100.0
    w = whites / 100.0
    lut = []
    for i in range(256):
        x = i / 255.0
        # Smooth masks keep the midtones stable while moving the ends.
        mask_s = (1.0 - x) ** 2
        mask_h = x ** 2
        mask_w = max(0.0, (x - 0.55) / 0.45) ** 2
        y = x + 0.25 * s * mask_s + 0.25 * h * mask_h + 0.18 * w * mask_w
        lut.append(max(0, min(255, int(round(y * 255)))))
    return lut


def _apply_temperature(img, temperature):
    if not temperature:
        return img
    r, g, b, *rest = img.split() if img.mode == "RGBA" else (*img.split(), None)
    t = temperature / 100.0
    # Warm: boost red, reduce blue. Cool: the opposite. Green stays put so
    # skin tones do not turn magenta.
    r = r.point(lambda v: max(0, min(255, int(v * (1.0 + 0.18 * t)))))
    b = b.point(lambda v: max(0, min(255, int(v * (1.0 - 0.18 * t)))))
    if img.mode == "RGBA":
        return Image.merge("RGBA", (r, g, b, rest[0]))
    return Image.merge("RGB", (r, g, b))


def _apply_tint(img, tint):
    if not tint:
        return img
    r, g, b, *rest = img.split() if img.mode == "RGBA" else (*img.split(), None)
    v = tint / 100.0
    # Positive = magenta, negative = green. Keep luminance roughly stable.
    r = r.point(lambda x: max(0, min(255, int(x * (1.0 + 0.10 * v)))))
    g = g.point(lambda x: max(0, min(255, int(x * (1.0 - 0.12 * v)))))
    b = b.point(lambda x: max(0, min(255, int(x * (1.0 + 0.10 * v)))))
    if img.mode == "RGBA":
        return Image.merge("RGBA", (r, g, b, rest[0]))
    return Image.merge("RGB", (r, g, b))


def apply_adjustments(img, values):
    """Apply the profile to a PIL image and return a new PIL image."""
    values = clamp_adjustments(values)
    if is_neutral(values):
        return img
    out = img
    if out.mode not in ("RGB", "RGBA", "L"):
        out = out.convert("RGB")
    b = values["brightness"] / 100.0
    if abs(b) > 0.001:
        out = ImageEnhance.Brightness(out).enhance(1.0 + 0.6 * b)
    c = values["contrast"] / 100.0
    if abs(c) > 0.001:
        out = ImageEnhance.Contrast(out).enhance(1.0 + 0.5 * c)
    s = values["saturation"] / 100.0
    if abs(s) > 0.001 and out.mode != "L":
        out = ImageEnhance.Color(out).enhance(1.0 + 0.7 * s)
    if abs(values["temperature"]) > 0.001 and out.mode != "L":
        out = _apply_temperature(out, values["temperature"])
    if abs(values["tint"]) > 0.001 and out.mode != "L":
        out = _apply_tint(out, values["tint"])
    lut = _curve_lut(values["shadows"], values["highlights"],
                     values["whites"])
    if lut is not None:
        if out.mode == "RGBA":
            r, g, b2, a = out.split()
            out = Image.merge("RGBA", (r.point(lut), g.point(lut),
                                       b2.point(lut), a))
        else:
            out = out.point(lut)
    sh = values["sharpness"] / 100.0
    if sh > 0.01:
        out = ImageEnhance.Sharpness(out).enhance(1.0 + 1.5 * sh)
    return out


def apply_adjustments_qimage(qimage, values):
    """QImage in, QImage out (used by the shared render pipeline)."""
    if qimage is None or qimage.isNull():
        return qimage
    if is_neutral(clamp_adjustments(values)):
        return qimage
    from PySide6.QtGui import QImage
    fmt = QImage.Format.Format_RGBA8888
    src = qimage.convertToFormat(fmt)
    w, h = src.width(), src.height()
    buf = src.constBits().tobytes()
    pil = Image.frombytes("RGBA", (w, h), buf)
    out = apply_adjustments(pil, values)
    if out.mode != "RGBA":
        out = out.convert("RGBA")
    data = out.tobytes("raw", "RGBA")
    return QImage(data, w, h, w * 4, fmt).copy()


def default_presets():
    """A small starter set that demonstrates the controls."""
    return {
        "Natural": {"brightness": 4, "contrast": 8, "saturation": 6,
                    "temperature": 0, "highlights": -12, "shadows": 10,
                    "sharpness": 15},
        "Warm film": {"brightness": 6, "contrast": 4, "saturation": -8,
                      "temperature": 26, "highlights": -18, "shadows": 14,
                      "sharpness": 10},
        "Black and white": {"contrast": 22, "saturation": -100,
                            "shadows": 6, "highlights": -6},
    }


def load_presets(store):
    presets = default_presets()
    try:
        raw = store.get_meta(PRESET_KEY, None)
        if raw:
            user = json.loads(raw)
            if isinstance(user, dict):
                for name, values in user.items():
                    if isinstance(values, dict):
                        presets[str(name)] = clamp_adjustments(values)
    except Exception:
        pass
    return presets


def save_preset(store, name, values):
    name = str(name or "").strip()
    if not name:
        return False
    try:
        presets = load_presets(store)
        user = {}
        raw = store.get_meta(PRESET_KEY, None)
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    user = parsed
            except ValueError:
                user = {}
        user[name] = clamp_adjustments(values)
        store.set_meta(PRESET_KEY, json.dumps(user, ensure_ascii=False))
        presets[name] = clamp_adjustments(values)
        return True
    except Exception:
        return False
