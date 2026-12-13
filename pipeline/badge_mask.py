"""Badge mask measured once from the no-photo plate: the black ring plus the silhouette inside it.
Coverage test is direct: every mask pixel must be hidden by the portrait (alpha >= ALPHA_MIN)."""
import os

import numpy as np
from PIL import Image
from collections import deque
ALPHA_MIN = 250
DARK = 12  # r+g+b; the ring is pure black. Higher values pull dark crowd clothing into the mask
_BASE = os.path.dirname(os.path.abspath(__file__))
MASKS = {'men': os.path.join(_BASE, 'assets', 'badge_mask_men.png'),
         'women': os.path.join(_BASE, 'assets', 'badge_mask_women.png')}

def _components(m):
    H, W = m.shape; lab = np.zeros((H, W), int); n = 0; out = []
    for y in range(H):
        for x in range(W):
            if m[y, x] and not lab[y, x]:
                n += 1; q = deque([(y, x)]); lab[y, x] = n; pts = []
                while q:
                    cy, cx = q.popleft(); pts.append((cy, cx))
                    for dy, dx in ((1,0),(-1,0),(0,1),(0,-1)):
                        ny, nx = cy+dy, cx+dx
                        if 0 <= ny < H and 0 <= nx < W and m[ny, nx] and not lab[ny, nx]:
                            lab[ny, nx] = n; q.append((ny, nx))
                out.append(pts)
    return out

def build(plate_path, out_path, roi=(360, 500, 720, 880)):
    a = np.array(Image.open(plate_path).convert('RGB')).astype(int)
    x0, y0, x1, y1 = roi
    dark = a[y0:y1, x0:x1].sum(axis=2) < DARK
    comps = sorted(_components(dark), key=len, reverse=True)
    ring = comps[0]; ys = [p[0] for p in ring]; xs = [p[1] for p in ring]
    bb = (min(xs), min(ys), max(xs), max(ys))
    keep = [ring] + [c for c in comps[1:] if len(c) > 300 and
            all(bb[0] <= p[1] <= bb[2] and bb[1] <= p[0] <= bb[3] for p in c)]
    m = np.zeros(a.shape[:2], bool)
    for c in keep:
        for (y, x) in c: m[y0+y, x0+x] = True
    # include antialiased fringe: dilate 2 px
    # opening (erode 2, dilate 2) drops stray black crowd specks that touch the ring
    def sh(x, f):
        o = x.copy() if f is np.logical_or else x.copy()
        for dy in range(-1, 2):
            for dx in range(-1, 2):
                o = f(o, np.roll(np.roll(x, dy, 0), dx, 1))
        return o
    for _ in range(2): m = sh(m, np.logical_and)
    for _ in range(2): m = sh(m, np.logical_or)
    Image.fromarray((m*255).astype(np.uint8)).save(out_path)
    return dict(components=len(keep), px=int(m.sum()), bbox=[bb[0]+x0, bb[1]+y0, bb[2]+x0, bb[3]+y0])

def uncovered(placed_path, side='men'):
    m = np.array(Image.open(MASKS[side]).convert('L')) > 0
    al = np.array(Image.open(placed_path).convert('RGBA'))[..., 3]
    return int((m & (al < ALPHA_MIN)).sum())

def mark(placed_path, plate_path, out_path, side='men'):
    m = np.array(Image.open(MASKS[side]).convert('L')) > 0
    cut = Image.open(placed_path).convert('RGBA'); al = np.array(cut)[..., 3]
    bg = Image.open(plate_path).convert('RGBA'); bg.alpha_composite(cut)
    px = np.array(bg); bad = m & (al < ALPHA_MIN); px[bad] = (255, 0, 0, 255)
    Image.fromarray(px).convert('RGB').save(out_path); return int(bad.sum())


def build_women_disc(plate_path, out_path, seed=(540, 675)):
    """Women's badge is a white disc with a soft shadow, figure inside. Detect the smooth (low local
    variance) region around the seed, fit a circle to its extent, fill it. UNVERIFIED against a real sample."""
    g = np.array(Image.open(plate_path).convert('L')).astype(float)
    k = 5
    pad = np.pad(g, k//2, mode='edge')
    mean = sum(np.roll(np.roll(pad, dy, 0), dx, 1) for dy in range(-2,3) for dx in range(-2,3))[2:-2, 2:-2] / 25
    sq = sum(np.roll(np.roll(pad**2, dy, 0), dx, 1) for dy in range(-2,3) for dx in range(-2,3))[2:-2, 2:-2] / 25
    smooth = (sq - mean**2) < 40
    # restrict to a window around the seed so the grey frame/background does not join
    win = np.zeros_like(smooth); win[480:880, 340:740] = True
    smooth &= win
    sy, sx = seed[1], seed[0]
    comp = None
    for c in _components(smooth[480:880, 340:740]):
        if (sy-480, sx-340) in set(c) or len(c) > 20000:
            if comp is None or len(c) > len(comp): comp = c
    ys = np.array([p[0] for p in comp]) + 480; xs = np.array([p[1] for p in comp]) + 340
    cx = (xs.min() + xs.max()) / 2; cy = (ys.min() + ys.max()) / 2
    r = ((xs.max() - xs.min()) + (ys.max() - ys.min())) / 4
    yy, xx = np.mgrid[:g.shape[0], :g.shape[1]]
    m = np.hypot(xx - cx, yy - cy) <= r
    Image.fromarray((m*255).astype(np.uint8)).save(out_path)
    return dict(cx=cx, cy=cy, r=r, px=int(m.sum()))
