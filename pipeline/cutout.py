"""Portrait cutout with rembg/u2net, plus the decision record. Stops instead of guessing."""
import json, os, time
import numpy as np
from PIL import Image

MIN_MASK_SHARE = 0.12   # person must be at least 12% of the image
MAX_MASK_SHARE = 0.95   # >95% means no background was found

class CutoutError(Exception):
    pass

def cutout(src_path, out_path, record_path=None):
    from rembg import remove, new_session
    t = time.time()
    im = Image.open(src_path).convert('RGB')
    try:
        out = remove(im, session=new_session('u2net'))
    except Exception as e:
        raise CutoutError('rembg failed: %s' % e)
    a = np.array(out.split()[-1])
    share = float((a > 128).mean())
    rec = {'tool': 'rembg 2.0.69', 'model': 'u2net', 'src': src_path, 'src_size': im.size,
           'mask_px': int((a > 128).sum()), 'mask_share': round(share, 4), 'seconds': round(time.time() - t, 2)}
    if record_path:
        json.dump(rec, open(record_path, 'w'), indent=1)
    if share < MIN_MASK_SHARE or share > MAX_MASK_SHARE:
        raise CutoutError('implausible mask share %.3f (%s)' % (share, rec))
    out.save(out_path)
    return rec
