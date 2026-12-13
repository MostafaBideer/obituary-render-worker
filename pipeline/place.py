"""Place a rembg cutout on the 1080x1350 canvas by the measured rule (one published sample only).

Measured on the published men's case (المعلم عيد v4): head top y=499, widest head row 288px at y=666,
head centre x~535, bottom edge y=955, bbox x258-823. Rule: scale so the head width = 288, centre the
head on x=535, anchor the bottom to y=955 (crop anything below), then the coverage check decides.
Never scale up beyond MAX_UP to hide a gap; the case stops instead.
"""
import numpy as np
from PIL import Image

HEAD_W, HEAD_CX, BOTTOM, HEAD_TOP = 288, 535, 955, 499
MAX_UP = 2.5

class PlaceError(Exception):
    pass

def measure(alpha):
    a = alpha > 128
    ys, xs = np.where(a)
    top, bot = ys.min(), ys.max()
    h = bot - top
    wmax, ymax = max((int(a[y].sum()), y) for y in range(top, top + int(h * .45)))
    r = np.where(a[ymax])[0]
    return dict(top=int(top), bottom=int(bot), head_w=wmax, head_y=int(ymax), head_cx=float((r.min() + r.max()) / 2))

def alpha_of(c):
    return c.split()[-1]

HEAD_W_BAND, HEAD_TOP_BAND = (220, 260), (490, 510)   # band spanned by the two real samples
FRAME_H, FRAME_BOTTOM, FRAME_LEFT = 458, 959, 240   # from two published men's cases (see DECISIONS.md)

def place(cutout_path, out_path, scale_mult=1.0):
    """Frame rule: scale the cutout's bbox height to 458, bbox bottom at y=959, bbox left at x=240.
    Width follows the photo's own aspect. Two published samples agree on these three constants."""
    c = Image.open(cutout_path).convert('RGBA')
    al = np.array(c.split()[-1])
    m = measure(al)
    a = al > 128
    ys, xs = np.where(a)
    top_w = int(a[m['top']:m['top'] + 3].sum(axis=1).max())
    if m['top'] <= 1:
        raise PlaceError('cutout touches the top edge of the photo: head likely cropped, case stops')
    if top_w > 0.35 * m['head_w']:
        raise PlaceError('flat top edge (%d px wide in first 3 rows vs head %d): head likely truncated' % (top_w, m['head_w']))
    h = int(ys.max() - ys.min()); left = int(xs.min())
    s = FRAME_H / h * scale_mult
    if s > MAX_UP:
        raise PlaceError('photo too small: needs %.2fx upscale' % s)
    c = c.resize((round(c.width * s), round(c.height * s)), Image.LANCZOS)
    dx = round(FRAME_LEFT - left * s)
    dy = round(FRAME_BOTTOM - int(ys.max()) * s)
    head_w_placed = m['head_w'] * s; head_top_placed = m['top'] * s + dy
    if not (HEAD_W_BAND[0] <= head_w_placed <= HEAD_W_BAND[1]) or not (HEAD_TOP_BAND[0] <= head_top_placed <= HEAD_TOP_BAND[1]):
        raise PlaceError('implausible placement: head width %.0f px (band %d-%d), head top %.0f (band %d-%d); scale %.3f. '
                         'Likely empty space, half-body or landscape source' % (head_w_placed, *HEAD_W_BAND, head_top_placed, *HEAD_TOP_BAND, s))
    canvas = Image.new('RGBA', (1080, 1350), (0, 0, 0, 0))
    canvas.paste(c, (dx, dy), c)
    canvas.save(out_path)
    return dict(head_w_placed=round(head_w_placed, 1), scale=round(s, 3), dx=dx, dy=dy, head_top=m['top'] * s + dy, rule='frame h458 bottom959 left240', **m)
