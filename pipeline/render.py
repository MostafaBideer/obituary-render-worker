"""Obituary design renderer.

Renders the approved layout: fixed plate (background, frame, silhouette, paper bands,
footer) plus two live text layers (name band, date band) drawn at the plate's own
slight rotation so they sit on the paper strips.

Usage:
    python3 render.py --name "إيمان سعيد عبدالعليم عطوة الشناوي" --title "المرحومة" \
        --date 2026-11-21 --out /downloads/render.png
"""
import argparse, datetime, json, os
from PIL import Image, ImageDraw, ImageFont
import date_util

BASE = os.path.dirname(os.path.abspath(__file__))
PLATES = {
    'women_nophoto': os.path.join(BASE, 'assets', 'plate_women_nophoto.png'),
    'men_nophoto': os.path.join(BASE, 'assets', 'plate_men_nophoto.png'),
    'men_photo': os.path.join(BASE, 'assets', 'plate_men_photo.png'),
    'women_photo': os.path.join(BASE, 'assets', 'plate_women_photo.png'),  # UNVERIFIED: no real women's with-photo sample
}
FONT_NAME_PATH = os.path.join(BASE, 'assets', 'Cairo-variable.ttf')
FONT_DATE_PATH = os.path.join(BASE, 'assets', 'Cairo-variable.ttf')
FONT_NAME_WEIGHT = 'Black'      # Cairo 900 + hairline stroke reproduces the reference name weight
FONT_DATE_WEIGHT = 620          # Cairo ~620 at 47px matches the reference date weight and width
NAME_STROKE = 0.4
DATE_STROKE = 0.0
ANGLE = -0.646           # matches the paper strips' tilt in the approved reference
SS = 3                   # supersampling for text quality
NAME_CENTER = (535, 1045)
DATE_CENTER = (534, 1148)
NAME_DEFAULT = 30        # calibrated so the reference name reproduces at 684px wide
DATE_DEFAULT = 40
MAX_WIDTH_NAME = 930
MAX_WIDTH_DATE = 950
MIN_SIZE = 24            # hard floor: below this the case goes to the owner for review, never a dropped name unit


class NameFitError(Exception):
    pass


def _font(size, weight='Black', path=None):
    f = ImageFont.truetype(path or FONT_NAME_PATH, size * SS)
    try:
        if isinstance(weight, (int, float)):
            f.set_variation_by_axes([weight])
        else:
            f.set_variation_by_name(weight)
    except Exception:
        pass
    return f


def _text_size(text, size, weight='Black', path=None):
    f = _font(size, weight, path)
    tmp = Image.new('L', (10, 10))
    d = ImageDraw.Draw(tmp)
    box = d.textbbox((0, 0), text, font=f, language='ar')
    return (box[2] - box[0]) / SS, (box[3] - box[1]) / SS


def _fit(text, max_width, default, floor=MIN_SIZE, label='text', weight='Black', path=None):
    size = max(default, floor)
    while size >= floor:
        w, h = _text_size(text, size, weight, path)
        if w <= max_width:
            return size
        size -= 1
    w, h = _text_size(text, floor, weight, path)
    raise NameFitError('%s does not fit at %dpx: %.0fpx wide vs %dpx allowed' % (label, floor, w, max_width))


def _draw_layer(text, size, color=(0, 0, 0), weight='Black', path=None, stroke=0.0):
    """Render text to an RGBA layer, rotated to the plate's tilt, ink-centred."""
    f = _font(size, weight, path)
    probe = Image.new('L', (10, 10))
    box = ImageDraw.Draw(probe).textbbox((0, 0), text, font=f, language='ar')
    w = box[2] - box[0]; h = box[3] - box[1]
    pad = 40
    layer = Image.new('RGBA', (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.text((pad - box[0], pad - box[1]), text, font=f, fill=color + (255,), language='ar',
           stroke_width=int(round(stroke * SS)), stroke_fill=color + (255,))
    layer = layer.rotate(ANGLE, resample=Image.BICUBIC, expand=True)
    return layer.resize((layer.width // SS, layer.height // SS), Image.LANCZOS)


CALIB_PATH = os.path.join(BASE, 'calib.json')


def params_for(variant):
    try:
        return json.load(open(CALIB_PATH)).get(variant, {})
    except Exception:
        return {}


class PhotoCoverageError(Exception):
    """The case portrait does not cover the badge circle, so the badge would show through."""


def photo_coverage(photo_path, variant='men_photo', slack=4):
    """Pixels of the badge circle the cutout does not cover. 0 means safe to paste."""
    p = params_for(variant).get('photo')
    if not p:
        return 0
    cut = Image.open(photo_path).convert('RGBA')
    alpha = cut.split()[-1]
    cx, cy = p['badge_center']; r = p['badge_radius'] - slack
    miss = 0
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx * dx + dy * dy > r * r:
                continue
            x, y = cx + dx, cy + dy
            if not (0 <= x < alpha.width and 0 <= y < alpha.height):
                miss += 1
            elif alpha.getpixel((x, y)) < 200:
                miss += 1
    return miss


def render(name, title, date_text, variant='women_nophoto', out='out.png', overrides=None, photo=None):
    plate = Image.open(PLATES[variant]).convert('RGB')
    if photo:
        # the case portrait is a background-removed cutout pasted over the crowd, exactly as in
        # the published with-photo design (no circle, no clip). It must cover the badge circle.
        import badge_mask
        miss = badge_mask.uncovered(photo, variant.split('_')[0])
        if miss:
            raise PhotoCoverageError('%d badge pixels uncovered by %s' % (miss, photo))
        cut = Image.open(photo).convert('RGBA')
        plate.paste(cut, (0, 0), cut)
    name_line = ('%s / %s' % (title, name)) if title else name
    p = params_for(variant)
    if overrides:
        p = dict(p, **overrides)
    name_center = tuple(p.get('name_center', NAME_CENTER))
    date_center = tuple(p.get('date_center', DATE_CENTER))
    name_default = p.get('name_default', NAME_DEFAULT)
    date_default = p.get('date_default', DATE_DEFAULT)

    name_weight = p.get('name_weight', FONT_NAME_WEIGHT)
    date_weight = p.get('date_weight', FONT_DATE_WEIGHT)
    nsize = _fit(name_line, MAX_WIDTH_NAME, name_default, label='name', weight=name_weight, path=FONT_NAME_PATH)
    dsize = _fit(date_text, MAX_WIDTH_DATE, date_default, label='date', weight=date_weight, path=FONT_DATE_PATH)

    for text, size, center, w, p, st in (
            (name_line, nsize, name_center, name_weight, FONT_NAME_PATH, NAME_STROKE),
            (date_text, dsize, date_center, date_weight, FONT_DATE_PATH, DATE_STROKE)):
        layer = _draw_layer(text, size, weight=w, path=p, stroke=st)
        pos = (int(center[0] - layer.width / 2), int(center[1] - layer.height / 2))
        plate.paste(layer, pos, layer)
    plate.save(out)
    return {'out': out, 'name_size': nsize, 'date_size': dsize, 'name_line': name_line, 'date_line': date_text}


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--name', required=True)
    ap.add_argument('--title', default='')
    ap.add_argument('--date', required=True, help='YYYY-MM-DD (Gregorian)')
    ap.add_argument('--hijri', default='', help='optional verified YYYY-MM-DD Hijri override')
    ap.add_argument('--variant', default='women_nophoto')
    ap.add_argument('--out', default='/downloads/render.png')
    a = ap.parse_args()
    g = datetime.date.fromisoformat(a.date)
    hijri = tuple(int(x) for x in a.hijri.split('-')) if a.hijri else None
    line = date_util.format_date_line(g, hijri)
    info = render(a.name, a.title, line, a.variant, a.out)
    print(info)
