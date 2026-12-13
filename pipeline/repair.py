"""Bounded coverage repair: dilate the portrait's own edge by at most 3 px (no blur, no invented pixels)."""
import numpy as np
from PIL import Image
MAX_PX = 3

def dilate_once(arr):
    a = arr[..., 3] >= 250
    H, W = a.shape
    rgb = arr[..., :3].astype(float)
    acc = np.zeros((H, W, 3)); cnt = np.zeros((H, W))
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0: continue
            sa = np.roll(np.roll(a, dy, 0), dx, 1)
            sc = np.roll(np.roll(rgb, dy, 0), dx, 1)
            acc += sc * sa[..., None]; cnt += sa
    new = (~a) & (cnt > 0)
    out = arr.copy()
    out[new, :3] = (acc[new] / cnt[new][:, None]).astype(np.uint8)
    out[new, 3] = 255
    return out, int(new.sum())

def repair(placed_path, out_path, coverage_fn):
    """returns dict log. coverage_fn(path)->exposed px."""
    log = {'initial_exposed': coverage_fn(placed_path), 'dilation_px': 0}
    if log['initial_exposed'] == 0:
        return log
    arr = np.array(Image.open(placed_path).convert('RGBA'))
    for k in range(1, MAX_PX + 1):
        arr, n = dilate_once(arr)
        Image.fromarray(arr).save(out_path)
        m = coverage_fn(out_path)
        log.update(dilation_px=k, exposed_after=m, added_px=n)
        if m == 0:
            return log
    return log

def mark(placed_path, base_plate, out_path, center=(538, 705), r=96):
    """Review image: exposed badge pixels in red over the plate+portrait. Never published."""
    cut = Image.open(placed_path).convert('RGBA'); al = np.array(cut)[..., 3]
    bg = Image.open(base_plate).convert('RGBA'); bg.alpha_composite(cut)
    px = np.array(bg)
    cx, cy = center; n = 0
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx*dx+dy*dy <= r*r and al[cy+dy, cx+dx] < 200:
                px[cy+dy, cx+dx] = (255, 0, 0, 255); n += 1
    Image.fromarray(px).convert('RGB').save(out_path); return n
