#!/usr/bin/env python3
"""Render executor for the intake render-service job API.

Contract (from the backend, via the parent, Dec 6 2026):
  POST /internal/intake-render/list                {limit} -> {jobs, errors, blocked, stalledAlerts}
  POST /internal/intake-render/claim               {submissionId, executorId, job}
                                                   -> {previewId, job+jobDigest, leaseToken, leaseUntil}
  PUT  /internal/intake-render/<previewId>/outputs/<photo|noPhoto>   raw bytes
       headers: X-Render-Lease, X-Render-Generation, X-Content-SHA256, content-type,
                X-Image-Width, X-Image-Height                          (<= 10 MiB)
  PUT  /internal/intake-render/<previewId>/thumbnails/<variant>        (<= 60 KB, <= 320x320)
  GET  /internal/intake-render/<previewId>/source
  POST /internal/intake-render/<previewId>/renew | /status | /result | /rerender

Leases are 600 s, up to 3 generations per submission. An identical claim replays; a different
frozen job for the same submission is 409 claim_conflict.

This executor stops at /result. The review (pixelApproved, textApproved) and the publish chain
belong to the admin in the app; this code never fabricates a review.
"""
import builtins, hashlib, json, os, re, sys, urllib.request, urllib.error
from PIL import Image

import date_util, job_builder

PROD_BASE = 'https://xpxfxxjfdjsvtavzkyvf.supabase.co/functions/v1/api'
PROD_KP = '/home/sandbox/.vault/obituary-production-intake-render-key-85c3e6/password'
_CFG = {}
_cfg_path = os.environ.get('OBIT_CONFIG', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'client_config.json'))
if os.path.exists(_cfg_path):
    _CFG = json.load(open(_cfg_path))
# precedence: env, then config file, then production defaults. Staging = set OBIT_API_BASE / OBIT_KEY_FILE
# (or put them in client_config.json) and nothing else changes.
BASE = os.environ.get('OBIT_API_BASE') or _CFG.get('api_base') or PROD_BASE
KP = os.environ.get('OBIT_KEY_FILE') or _CFG.get('key_file') or PROD_KP
EXECUTOR_ID = os.environ.get('OBIT_EXECUTOR_ID') or _CFG.get('executor_id') or 'instinct-render-exec-1'
WORK = os.environ.get('OBIT_WORK') or _CFG.get('work_dir') or '/downloads/intake-render-work'
LOG_PATH = os.environ.get('OBIT_LOG')   # dry-run: every request/response appended here, verbatim (key redacted)
# Job dirs sit directly under the work root and their name is part of the claim's privateLocalPath, which the
# server checks against /downloads/intake-render-work/[A-Za-z0-9_-]{1,80}/source.<ext>. Staging adds a prefix so a
# staging dir can never be mistaken for a production one.
DIR_PREFIX = os.environ.get('OBIT_DIR_PREFIX') or _CFG.get('dir_prefix') or ''
WORK_ROOT = '/downloads/intake-render-work'


def jobdir(sid):
    return os.path.join(WORK, job_builder.dir_name(sid, DIR_PREFIX))


MODE = os.environ.get('OBIT_MODE', '')   # set OBIT_MODE=staging to make production unreachable


def guard():
    """Print what this process will talk to, and refuse production when running in staging mode."""
    print('TARGET base=%s | key_file=%s | work=%s prefix=%r | mode=%s' % (BASE, KP, WORK, DIR_PREFIX, MODE or '(none)'))
    if MODE == 'staging' and (BASE == PROD_BASE or KP == PROD_KP or 'staging' not in KP):
        print('REFUSED: staging mode but base/key point at production or at a key file that is not the staging item')
        sys.exit(9)
    if os.path.normpath(WORK) != WORK_ROOT:
        print('REFUSED: work root must be %s (the claim privateLocalPath is checked against that literal path)' % WORK_ROOT)
        sys.exit(9)
    if DIR_PREFIX and MODE != 'staging':
        print('REFUSED: a dir prefix is set outside staging mode'); sys.exit(9)


KEY_STDIN = os.environ.get('OBIT_KEY_STDIN') == '1'
_KEY_CACHE = [None]


def key():
    """The key comes from stdin when OBIT_KEY_STDIN=1 (the caller reads the vault file, deletes it, and pipes the
    value): it never touches argv, the environment, a file of ours or the log."""
    if KEY_STDIN:
        if _KEY_CACHE[0] is None:
            v = sys.stdin.readline().strip()
            if not v:
                raise SystemExit('no key on stdin')
            _KEY_CACHE[0] = v
        return _KEY_CACHE[0]
    return open(KP).read().strip()


LAST_ERR = [None, None]
LAST_HEADERS = {}


_SECRET_VALUES = set()
_SENSITIVE_FIELD_RE = re.compile(
    r'(?i)(?:^|[^a-z0-9])(?:authorization|auth|lease|token|secret|api[_-]?key|key(?:[_-]?(?:file|path|id))?|cookie|password|credential)(?:$|[^a-z0-9])|(?:Token|Key|Secret|Cookie|Password|Credential)$'
)
_SENSITIVE_LABEL = r'authorization|auth|lease(?:[_-]?token)?|access[_-]?token|refresh[_-]?token|id[_-]?token|token|api[_-]?key|key(?:[_-]?(?:file|path|id))?|secret|cookie|password|credential'
_SENSITIVE_VALUE_RE = re.compile(
    r'(?i)\b(?:' + _SENSITIVE_LABEL + r')\b\s*[:=]\s*(?:\x22([^\x22]*)\x22|\x27([^\x27]*)\x27|([^\s,;}]+))'
)
_SENSITIVE_ASSIGNMENT_RE = re.compile(
    r'(?i)(\b(?:' + _SENSITIVE_LABEL + r')\b\s*[:=]\s*)(?:\x22[^\x22]*\x22|\x27[^\x27]*\x27|[^\s,;}]+)'
)
_BEARER_VALUE_RE = re.compile(r'(?i)\bBearer\s+(\S+)')
_BEARER_RE = re.compile(r'(?i)\bBearer\s+\S+')


def _remember_secret(value):
    if value is None or isinstance(value, bool):
        return
    text = str(value)
    if text and text != '<redacted>' and text.lower() not in ('null', 'none'):
        _SECRET_VALUES.add(text)


def _collect_sensitive_values(value):
    if isinstance(value, dict):
        for name, item in value.items():
            if _SENSITIVE_FIELD_RE.search(str(name)) and not isinstance(item, (dict, list, tuple)):
                _remember_secret(item)
            _collect_sensitive_values(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_sensitive_values(item)
    elif isinstance(value, str):
        for match in _SENSITIVE_VALUE_RE.finditer(value):
            for item in match.groups():
                if item is not None:
                    _remember_secret(item)
                    break
        for match in _BEARER_VALUE_RE.finditer(value):
            _remember_secret(match.group(1))
        stripped = value.lstrip()
        if stripped.startswith(('{', '[')):
            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                return
            _collect_sensitive_values(parsed)


def _redact_text(value):
    text = value
    for secret in sorted(_SECRET_VALUES, key=len, reverse=True):
        text = text.replace(secret, '<redacted>')
    text = _SENSITIVE_ASSIGNMENT_RE.sub(r'\1<redacted>', text)
    return _BEARER_RE.sub('Bearer <redacted>', text)


def _redact_value(value):
    if isinstance(value, dict):
        return {
            name: ('<redacted>' if _SENSITIVE_FIELD_RE.search(str(name)) else _redact_value(item))
            for name, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    if isinstance(value, str):
        stripped = value.lstrip()
        if stripped.startswith(('{', '[')):
            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                pass
            else:
                return json.dumps(_redact_value(parsed), ensure_ascii=False)
        return _redact_text(value)
    return value


def _safe_print(*args, **kwargs):
    cleaned = []
    for item in args:
        if not isinstance(item, (str, bytes, dict, list, tuple, int, float, bool, type(None))):
            item = str(item)
        elif isinstance(item, bytes):
            item = str(item)
        cleaned.append(_redact_value(item))
    return builtins.print(*cleaned, **kwargs)


print = _safe_print


def _log(entry):
    _collect_sensitive_values(entry)
    safe_entry = _redact_value(entry)
    if safe_entry.get('status') != 200:
        LAST_ERR[:] = [safe_entry.get('status'), safe_entry.get('resp')]
    if LOG_PATH:
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(json.dumps(safe_entry, ensure_ascii=False) + '\n')


SECRET_HEADER_HINTS = ('auth', 'token', 'cookie', 'key', 'secret', 'lease')


def _redact_headers(h):
    """Server response headers can carry session tokens; the log keeps the shape, never the value."""
    return {k: ('<redacted>' if any(x in k.lower() for x in SECRET_HEADER_HINTS) else v) for k, v in h.items()}


def call(method, path, body=None, headers=None, raw=None, want_bytes=False):
    """No retries. Returns (status, parsed_json | text | bytes). Errors return the server's body untouched."""
    import time
    url = BASE + path
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(url, data=data, method=method)
    api_key = key()
    _remember_secret(api_key)
    req.add_header('Authorization', 'Bearer ' + api_key)
    if raw is None and data is not None:
        req.add_header('content-type', 'application/json')
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    ent = {'ts': time.strftime('%H:%M:%S'), 'method': method, 'url': url,
           'headers': {k: ('<redacted>' if k.lower() == 'authorization' else v) for k, v in req.header_items()},
           'body': (body if raw is None else {'raw_bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})}
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            b = r.read()
            ent.update(status=r.status, resp_headers=_redact_headers(dict(r.headers)), resp_len=len(b))
            LAST_HEADERS.clear(); LAST_HEADERS.update({k: v for k, v in r.headers.items()})
            if want_bytes:
                ent['resp'] = '<%d bytes>' % len(b); _log(ent)
                return r.status, b
            txt = b.decode('utf-8', 'replace'); ent['resp'] = txt; _log(ent)
            try:
                return r.status, json.loads(txt)
            except Exception:
                return r.status, {'raw_len': len(b)}
    except urllib.error.HTTPError as e:
        txt = e.read()[:2000].decode('utf-8', 'replace')
        ent.update(status=e.code, resp=txt); _log(ent)
        return e.code, txt
    except Exception as e:
        ent.update(status='ERR', resp='%s: %s' % (type(e).__name__, str(e)[:300])); _log(ent)
        return 'ERR', '%s: %s' % (type(e).__name__, str(e)[:300])


def _write_durable(path, obj):
    """Write + fsync so a crash right after a claim does not lose the lease."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    if os.path.basename(path) in ('decision.json', 'state.json'):
        obj = _redact_value(obj)
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)


def cmd_list():
    st, L = call('POST', '/internal/intake-render/list', {'limit': 10})
    if st != 200 or not isinstance(L, dict):
        print('LIST_FAIL', st, L)
        return 1
    jobs = L.get('jobs') or []
    print('JOBS', len(jobs), 'BLOCKED', len(L.get('blocked') or []),
          'STALLED', len(L.get('stalledAlerts') or []), 'ERRORS', json.dumps(L.get('errors'), ensure_ascii=False))
    os.makedirs(WORK, exist_ok=True)
    json.dump(L, open(os.path.join(WORK, 'list_entry.json'), 'w'), ensure_ascii=False, indent=1)
    for j in jobs:
        print('JOB', json.dumps(j, ensure_ascii=False)[:1500])
    return 0


def cmd_claim(submission_id):
    """Build the claim job from the list entry and post it. The job is built here, it is not the list entry."""
    st, L = call('POST', '/internal/intake-render/list', {'limit': 10})
    entry = None
    for j in (L.get('jobs') or []) if isinstance(L, dict) else []:
        if j.get('submissionId') == submission_id:
            entry = j
            break
    if entry is None:
        print('NO_JOB_FOR', submission_id, '(if it was already claimed by us, use: reclaim / resume)')
        return 1
    if not re.fullmatch(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', submission_id):
        print('STOP submissionId is not a UUID'); return 1
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', EXECUTOR_ID):
        print('STOP executorId does not match [A-Za-z0-9_-]{1,64}'); return 1
    d = jobdir(submission_id)
    os.makedirs(d, exist_ok=True)
    _write_durable(os.path.join(d, 'list_entry.json'), entry)
    photos = entry.get('photos') or []
    try:
        source = None
        if photos:
            if len(photos) != 1:
                print('STOP entry carries %d sealed photos; the contract describes one portrait' % len(photos)); return 1
            source = job_builder.source_from_photo(photos[0], os.path.basename(d))
            _write_durable(os.path.join(d, 'photo_index.json'), {'photoIndex': job_builder.photo_index(photos[0])})
        job = job_builder.build_job(entry, source=source)
    except (ValueError, job_builder.PolicyUnknown) as ex:
        print('STOP JOB_BUILD', ex); return 1
    print('CLAIM_JOB %s' % json.dumps(job, ensure_ascii=False))
    return _do_claim(submission_id, job)


def _do_claim(submission_id, job):
    d = jobdir(submission_id)
    os.makedirs(d, exist_ok=True)
    _write_durable(os.path.join(d, 'list_job.json'), job)      # exact body, so an identical claim can be replayed
    st, c = call('POST', '/internal/intake-render/claim',
                 {'submissionId': submission_id, 'executorId': EXECUTOR_ID, 'job': job})
    if st == 200 and isinstance(c, dict):
        _write_durable(os.path.join(d, 'claim.json'), c)       # first thing after the response
        import time
        _write_durable(os.path.join(d, 'claim.%d.json' % int(time.time())), c)
        print('CLAIM 200 previewId=%s saved=%s' % (c.get('previewId'), os.path.join(d, 'claim.json')))
        return 0
    print('CLAIM_FAIL', st, c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)[:600])
    return 1


def cmd_reclaim(submission_id):
    """Replay the saved list entry. The backend replays an identical claim; a different frozen job is 409."""
    job = json.load(open(os.path.join(jobdir(submission_id), 'list_job.json')))
    return _do_claim(submission_id, job)


def cmd_source(submission_id):
    """POST /internal/intake-render/source with the lease and the sealed photo's index; the response is the
    image bytes themselves, checked against the claim's sealed sha256/bytes before anything is written."""
    d = jobdir(submission_id)
    c = json.load(open(os.path.join(d, 'claim.json')))
    pid, lease, gen = c['previewId'], c['leaseToken'], c['job']['leaseGeneration']
    src = c['job'].get('source') or {}
    if not src:
        print('SOURCE_FAIL claim.job.source is null: this is a no-photo job'); return 1
    idx = json.load(open(os.path.join(d, 'photo_index.json')))['photoIndex']
    st, b = call('POST', '/internal/intake-render/source',
                 {'previewId': pid, 'leaseToken': lease, 'leaseGeneration': gen, 'photoIndex': idx},
                 headers=_lease_headers(lease, gen), want_bytes=True)
    if st != 200 or not isinstance(b, (bytes, bytearray)):
        print('SOURCE_FAIL', st, b if isinstance(b, str) else ''); return 1
    b = bytes(b)
    sha = hashlib.sha256(b).hexdigest()
    hdr_sha = (LAST_HEADERS.get('X-Content-SHA256') or LAST_HEADERS.get('x-content-sha256') or '').strip().lower()
    if src.get('sha256') and sha != src['sha256']:
        print('STOP SOURCE_HASH_MISMATCH sealed=%s received=%s' % (src['sha256'], sha)); return 1
    if src.get('bytes') is not None and len(b) != int(src['bytes']):
        print('STOP SOURCE_SIZE_MISMATCH sealed=%s received=%d' % (src['bytes'], len(b))); return 1
    if hdr_sha and hdr_sha != sha:
        print('STOP SOURCE_HEADER_HASH_MISMATCH header=%s received=%s' % (hdr_sha, sha)); return 1
    path = src['privateLocalPath']
    if os.path.dirname(path) != d:
        print('STOP SOURCE_PATH the claim path %r is not this job dir %r' % (path, d)); return 1
    open(path, 'wb').write(b)
    im = Image.open(path)
    print('SOURCE saved %s %d bytes sha256=%s format=%s size=%s ctype=%s' %
          (path, len(b), sha, im.format, im.size, LAST_HEADERS.get('Content-Type') or LAST_HEADERS.get('content-type')))
    return 0


def _source_if_photo(sid):
    c = json.load(open(os.path.join(jobdir(sid), 'claim.json')))
    if 'photo' not in c['job'].get('requiredVariants', []):
        print('SOURCE skipped: requiredVariants has no photo'); return 0
    return cmd_source(sid)


def cmd_dryrun(submission_id):
    """The whole path against a job we control. Stops at the first failing step and prints the server error.
    Logs every request/response verbatim to OBIT_LOG (default WORK/<sid>/dryrun.log.jsonl)."""
    global LOG_PATH
    if not LOG_PATH:
        LOG_PATH = os.path.join(jobdir(submission_id), 'dryrun.log.jsonl')
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    guard()
    print('DRYRUN log=%s' % LOG_PATH)
    steps = [('list', lambda: cmd_list()),
             ('claim', lambda: cmd_claim(submission_id)),
             ('source (only if a photo variant is required)', lambda: _source_if_photo(submission_id)),
             ('render(job.fields)', lambda: cmd_job(submission_id)),
             ('status', lambda: cmd_status(submission_id, 'status')),
             ('finish(outputs+thumbs+result)', lambda: cmd_finish(submission_id)),
             ('status', lambda: cmd_status(submission_id, 'status'))]
    for label, fn in steps:
        rc = fn()
        print('STEP', label, 'rc', rc)
        if rc not in (0, None):
            print('DRYRUN STOPPED at', label, '(no retry). See', LOG_PATH)
            return rc
    print('DRYRUN COMPLETE. Log:', LOG_PATH)
    return 0


def cmd_resume(submission_id):
    """After a crash: show the lease state from the durable claim. Renew if it is about to lapse is the operator's call."""
    return cmd_status(submission_id, 'status')


def cmd_upload(preview_id, variant, path, lease, generation):
    b = open(path, 'rb').read()
    sha = hashlib.sha256(b).hexdigest()
    from PIL import Image
    im = Image.open(path)
    hdr = {'X-Render-Lease': lease, 'X-Render-Generation': str(generation),
           'X-Content-SHA256': sha, 'content-type': 'image/png',
           'X-Image-Width': str(im.width), 'X-Image-Height': str(im.height)}
    st, r = call('PUT', '/internal/intake-render/%s/outputs/%s' % (preview_id, variant), headers=hdr, raw=b)
    print('UPLOAD', variant, st, sha[:12], im.size, json.dumps(r, ensure_ascii=False)[:600] if isinstance(r, dict) else r)
    return 0 if st == 200 else 1


def _lease_headers(lease, generation):
    return {'X-Render-Lease': lease, 'X-Render-Generation': str(generation)}


_AR_DIGITS = str.maketrans('0123456789', '\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669')


def _norm(s):
    import re
    return re.sub(r'[\s\-\u2013\u2014_\u200c\u200d\u200e\u200f]+', '', s.translate(_AR_DIGITS))


class JobFieldError(Exception):
    pass


def job_inputs(claim):
    """Everything a real render needs comes from claim.job (fields + calendar). Any missing, empty or
    unrecognised value stops the case naming the field. Nothing comes from a command line."""
    import datetime
    job = claim.get('job') or {}
    try:
        f = job_builder.renderer_fields(job)
    except (job_builder.PolicyUnknown, ValueError) as ex:
        raise JobFieldError(str(ex))
    GENDER = {'رجال': 'male', 'سيدات': 'female'}
    if f['gender'] not in GENDER:
        raise JobFieldError('field gender has unrecognised value %r (known: %s)' % (f['gender'], ' | '.join(GENDER)))
    try:
        datetime.date.fromisoformat(f['gregIso'])
    except ValueError:
        raise JobFieldError('field gregIso is not an ISO date: %r' % f['gregIso'])
    # a name unit present in fullName must be present in imageName (never drop a name unit)
    from collections import Counter
    img_c = Counter(_norm(t) for t in f['imageName'].replace('/', ' ').split())
    full_c = Counter(_norm(t) for t in f['fullName'].replace('/', ' ').split())
    lost = [t for t, n in full_c.items() if img_c[t] < n]
    if lost:
        raise JobFieldError('imageName lacks name unit(s) of fullName: %s' % ' '.join(lost))
    # the honorific is written once: "المرحوم / المرحوم الحاج / ..." reached the plate on case 31
    honorific = job_builder.GENDER_TITLE.get(f['gender'])
    if honorific:
        n_hon = img_c[_norm(honorific)]
        if n_hon > 1:
            raise JobFieldError('imageName repeats the honorific %r %d times: %r'
                                % (honorific, n_hon, f['imageName']))
    # the Hijri date drawn on the plate must be the one the job's calendar states
    if _norm(job_builder.hijri_part_ar(f['gregIso'])) not in _norm(f['dateText']):
        raise JobFieldError('dateText does not carry the job calendar Hijri date (%r vs %r)'
                            % (f['dateText'], job_builder.hijri_part_ar(f['gregIso'])))
    return dict(gender=GENDER[f['gender']], name_line=f['imageName'], date_line=f['dateText'],
                draw_line=job_builder.date_text_drawn(f['gregIso']), greg=f['gregIso'], fields=f)


def cmd_job(sid):
    """Render from the claim's job.fields only."""
    d = jobdir(sid)
    claim = json.load(open(os.path.join(d, 'claim.json')))
    try:
        j = job_inputs(claim)
    except JobFieldError as ex:
        log = {'submissionId': sid, 'stopped': 'JOB_FIELD: %s' % ex}
        _write_durable(os.path.join(d, 'decision.json'), log)
        print('STOP JOB_FIELD', ex); return 3
    need = claim['job'].get('requiredVariants', [])
    if 'photo' in need and not find_source(sid):
        log = {'submissionId': sid, 'stopped': 'SOURCE_MISSING: requiredVariants has photo but no source file was downloaded'}
        _write_durable(os.path.join(d, 'decision.json'), log); print('STOP', log['stopped']); return 3
    if 'photo' not in need and find_source(sid):
        os.rename(find_source(sid), find_source(sid) + '.unused')   # a stray source must not turn a no-photo job into a photo render
    rc = cmd_run(sid, j['gender'], j['name_line'], '', j['greg'], dline=j['draw_line'])
    try:
        entry = json.load(open(os.path.join(d, 'list_entry.json')))
    except Exception:
        entry = {}
    assumptions = entry.get('assumptions') or (claim.get('job') or {}).get('assumptions') or []
    j['assumptions'] = assumptions
    dc = job_builder.date_conflict(assumptions, entry, j['greg'])
    if dc:
        try:
            dec = json.load(open(os.path.join(d, 'decision.json')))
        except Exception:
            dec = {'submissionId': sid}
        dec['DATE_CONFLICT'] = dc
        _write_durable(os.path.join(d, 'decision.json'), dec)
        print('REPORT_PARENT_NOW DATE_CONFLICT %s' % json.dumps(dc, ensure_ascii=False))
    if j['assumptions']:
        try:
            dec = json.load(open(os.path.join(d, 'decision.json')))
        except Exception:
            dec = {'submissionId': sid}
        dec['ASSUMPTIONS_WARNING'] = j['assumptions']
        _write_durable(os.path.join(d, 'decision.json'), dec)
        print('REPORT_PARENT_NOW warning: job carries assumptions (render continues, human review still required): %s' %
              json.dumps(j['assumptions'], ensure_ascii=False)[:700])
    if rc == 0:
        missing = [v for v in need if not os.path.exists(os.path.join(d, 'photo.png' if v == 'photo' else 'noPhoto.png'))]
        if missing:
            print('STOP rendered files missing for required variants:', missing); return 3
    return rc


def _post_failure(claim, code, detail):
    """Report a gate stop to the server at once. Without this the job stays 'rendering' until its
    10-minute lease expires, and the app shows the case as stopped for that whole time."""
    job = claim['job']; pid = claim['previewId']
    body = {'previewId': pid, 'leaseToken': claim['leaseToken'], 'leaseGeneration': job['leaseGeneration'],
            'result': {'operationId': pid, 'jobDigest': job['jobDigest'],
                       'leaseGeneration': job['leaseGeneration'], 'fence': job['fence'],
                       'state': 'review_required', 'reasonCodes': [code]}}
    st, r = call('POST', '/internal/intake-render/%s/result' % pid, body,
                 headers=_lease_headers(claim['leaseToken'], job['leaseGeneration']))
    print('FAILURE_RESULT', st, json.dumps(r, ensure_ascii=False)[:300] if isinstance(r, dict) else str(r)[:300])
    return st


def _fail(sid, stage, st, resp):
    """A failed post is never dropped: full server error, case id and lease state go to the decision file."""
    if st == 'see log':
        st, resp = LAST_ERR
    d = jobdir(sid)
    try:
        dec = json.load(open(os.path.join(d, 'decision.json')))
    except Exception:
        dec = {'submissionId': sid}
    c = json.load(open(os.path.join(d, 'claim.json')))
    sst, sresp = call('POST', '/internal/intake-render/%s/status' % c['previewId'],
                      {'previewId': c['previewId'], 'leaseToken': c['leaseToken'], 'leaseGeneration': c['job']['leaseGeneration']},
                      headers=_lease_headers(c['leaseToken'], c['job']['leaseGeneration']))
    dec['POST_FAILED'] = {'stage': stage, 'http_status': st, 'server_response': resp, 'submissionId': sid,
                          'previewId': c['previewId'], 'lease_state_http': sst, 'lease_state': sresp}
    _write_durable(os.path.join(d, 'decision.json'), dec)
    print('REPORT_PARENT_NOW stage=%s http=%s previewId=%s lease=%s server=%s' % (stage, st, c['previewId'], json.dumps(sresp, ensure_ascii=False)[:300] if isinstance(sresp, dict) else sresp, str(resp)[:600]))


def cmd_status(sid, op='status'):
    """op is 'status' or 'renew'. Body per backend contract: {previewId, leaseToken, leaseGeneration}."""
    c = json.load(open(os.path.join(jobdir(sid), 'claim.json')))
    pid, lease, gen = c['previewId'], c['leaseToken'], c['job']['leaseGeneration']
    st, r = call('POST', '/internal/intake-render/%s/%s' % (pid, op),
                 {'previewId': pid, 'leaseToken': lease, 'leaseGeneration': gen},
                 headers=_lease_headers(lease, gen))
    print(op.upper(), st, json.dumps(r, ensure_ascii=False)[:600] if isinstance(r, dict) else r)
    return 0 if st == 200 else 1


def cmd_thumb(sid, variant, png_path, gen_override=None):
    c = json.load(open(os.path.join(jobdir(sid), 'claim.json')))
    pid, lease, gen = c['previewId'], c['leaseToken'], c['job']['leaseGeneration']
    tp = os.path.join(jobdir(sid), 'thumb_%s.jpg' % variant)
    _, q, n, size = make_thumbnail(png_path, tp)
    b = open(tp, 'rb').read()
    assert 100 <= len(b) <= 60000 and max(size) <= 320
    hdr = dict(_lease_headers(lease, gen))
    hdr.update({'X-Content-SHA256': hashlib.sha256(b).hexdigest(), 'content-type': 'image/jpeg',
                'X-Image-Width': str(size[0]), 'X-Image-Height': str(size[1])})
    st, r = call('PUT', '/internal/intake-render/%s/thumbnails/%s' % (pid, variant), headers=hdr, raw=b)
    print('THUMB', variant, st, size, len(b), json.dumps(r, ensure_ascii=False)[:400] if isinstance(r, dict) else r)
    return 0 if st == 200 else 1


VISIBLE_KEYS = ('fullName', 'imageName', 'gender', 'dateText', 'gregIso', 'verifiedHijriText')


def build_result(claim, outputs):
    """Body per the deployed contract. Every echoed value comes from the claim's frozen job and the renderer's own
    computed fields, never from a command line. outputs: [{variant, sha256, bytes, mime, width, height}] from the
    exact bytes uploaded. calendarStatus is the published production shape (relayed Dec 6 2026)."""
    job = claim['job']
    f = job_builder.renderer_fields(job)
    missing = [k for k in VISIBLE_KEYS if k not in f]
    if missing:
        raise KeyError('computed fields lack %s' % missing)
    cal = job.get('calendar')
    req = list(job['requiredVariants'])
    if sorted(o['variant'] for o in outputs) != sorted(req):
        raise ValueError('outputs %s != requiredVariants %s' % ([o['variant'] for o in outputs], req))
    if cal in (None, 'not_applicable'):
        cs = None      # annual memorial: calendarStatus may be null or not_applicable
    else:
        hy, hm, hd = job_builder.hijri_parts(f['gregIso'])
        if cal.get('verifiedHijriText') != job_builder.hijri_part(f['gregIso']):
            raise ValueError('job.calendar.verifiedHijriText %r != %r'
                             % (cal.get('verifiedHijriText'), job_builder.hijri_part(f['gregIso'])))
        cs = {'state': 'verified_table_lookup', 'day': hd, 'month': hm, 'year': hy,
              'monthName': date_util.HIJRI_MONTHS[hm - 1], 'quality': cal['quality'],
              'sourceUrl': cal['source'], 'coverage': cal['coverage'],
              'civilTimezone': 'Africa/Cairo', 'sunsetApplied': False}
    result = {
        'operationId': claim['previewId'],
        'jobDigest': job['jobDigest'],
        'leaseGeneration': job['leaseGeneration'],
        'fence': job['fence'],
        'state': 'rendered_preview',
        'reasonCodes': [],
        'outputs': outputs,
        'visibleFields': {k: f[k] for k in VISIBLE_KEYS},
        'calendarStatus': cs,
    }
    return {'previewId': claim['previewId'], 'leaseToken': claim['leaseToken'],
            'leaseGeneration': job['leaseGeneration'], 'result': result}


def _put_output(pid, lease, gen, variant, path):
    b = open(path, 'rb').read()
    im = Image.open(path)
    meta = {'variant': variant, 'sha256': hashlib.sha256(b).hexdigest(), 'bytes': len(b),
            'mime': 'image/png', 'width': im.width, 'height': im.height}
    hdr = dict(_lease_headers(lease, gen))
    hdr.update({'X-Content-SHA256': meta['sha256'], 'content-type': 'image/png',
                'X-Image-Width': str(im.width), 'X-Image-Height': str(im.height)})
    st, r = call('PUT', '/internal/intake-render/%s/outputs/%s' % (pid, variant), headers=hdr, raw=b)
    print('OUTPUT', variant, st, r)
    return meta if st == 200 else None


# ------------------------------------------------------------------ one cycle (the scheduled worker's entrypoint)
CYCLE_EXIT = {'ok': 0, 'locked': 0, 'no_work': 0, 'gate': 3, 'lease': 4, 'http': 5, 'setup': 6}


def _state_path():
    """Production keeps state.json; a prefixed (staging or mock) run keeps its own file so its rows and its
    'already reported' map can never suppress a production case."""
    tag = '-' + DIR_PREFIX.rstrip('-') if DIR_PREFIX else ''
    return os.path.join(WORK, 'state%s.json' % tag)


def _state_load():
    try:
        with open(_state_path(), encoding='utf-8') as f:
            d = json.load(f)
        if isinstance(d, dict):
            d.setdefault('cycles', []); d.setdefault('reported', {})
            return d
    except Exception:
        pass
    return {'cycles': [], 'reported': {}}


def _state_append(rec):
    d = _state_load()
    d['cycles'] = (d.get('cycles') or [])[-199:] + [rec]
    _write_durable(_state_path(), d)
    return d


def _lease_error(st, resp):
    """A lost or expired lease is its own exit code, never a generic HTTP failure."""
    body = resp if isinstance(resp, str) else json.dumps(resp, ensure_ascii=False)
    b = (body or '').lower()
    return (st in (401, 409) and ('lease' in b or 'fence' in b)) or 'lease_inactive' in b or 'lease_expired' in b


def rec_ts():
    import time
    return time.strftime('%Y-%m-%dT%H:%M:%S')


def cmd_cycle(mode=None):
    """One complete cycle, then exit. Exit codes: 0 no work or one case finished, 3 the case stopped at a gate,
    4 the lease was lost, 5 a response was not 200, 6 a setup problem. One line goes to state.json, no secrets."""
    import time
    global MODE
    if mode:
        MODE = mode
    rec = {'ts': rec_ts(), 'mode': MODE or 'production'}

    def done(kind, **kw):
        rec.update(result=kind, **kw)
        try:
            _state_append(rec)
        except Exception as e:
            print('STATE_WRITE_FAILED', e)
        fields = ' '.join('%s=%s' % (k, kw[k]) for k in ('submissionId', 'previewId', 'step', 'reason') if kw.get(k))
        print('CYCLE %s %s' % (kind, fields))
        return CYCLE_EXIT[kind]

    problems = []
    if os.path.normpath(WORK) != WORK_ROOT:
        problems.append('work root is not ' + WORK_ROOT)
    if MODE not in ('production', 'staging'):
        problems.append('mode %r is not production or staging' % MODE)
    if MODE == 'staging' and (BASE == PROD_BASE or (not KEY_STDIN and 'staging' not in KP)):
        problems.append('staging mode but base/key point at production')
    if MODE == 'production' and BASE != PROD_BASE:
        problems.append('production mode but the base is not the production base')
    if MODE == 'production' and DIR_PREFIX:
        problems.append('a dir prefix is set in production mode')
    if not KEY_STDIN and not os.path.exists(KP):
        problems.append('no key: OBIT_KEY_STDIN is not set and the key file is missing')
    if problems:
        print('PREFLIGHT', '; '.join(problems))
        return done('setup', reason='; '.join(problems)[:180])
    print('TARGET base=%s | key=%s | work=%s prefix=%r | mode=%s'
          % (BASE, 'stdin' if KEY_STDIN else KP, WORK, DIR_PREFIX, MODE))

    lock = os.path.join(WORK, '.cycle.lock')
    os.makedirs(WORK, exist_ok=True)
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            age = time.time() - os.path.getmtime(lock)
        except OSError:
            age = 0
        if age < 1800:
            print('LOCK held (%.0f s): another cycle is running' % age)
            return done('locked')
        os.remove(lock)
        print('LOCK stale (%.0f min) removed' % (age / 60))
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(fd, json.dumps({'pid': os.getpid(), 'ts': rec['ts']}).encode()); os.close(fd)
        return _cycle_body(done)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def _cycle_body(done):
    st, L = call('POST', '/internal/intake-render/list', {'limit': 3})
    if st != 200 or not isinstance(L, dict):
        return done('http', step='list', reason=str(L)[:180])
    jobs = L.get('jobs') or []
    state = _state_load()
    reported = state.get('reported') or {}
    claimable = [j for j in jobs if not (j.get('needsAttention') or j.get('needs_attention'))]
    fresh = [j for j in claimable if reported.get(j.get('submissionId'), {}).get('reason') != 'gate']
    if not fresh:
        return done('no_work', reason=('%d job(s), none claimable' % len(jobs)) if jobs else 'queue empty')
    fresh.sort(key=lambda j: str(j.get('submittedAt')))
    entry = fresh[0]
    sid = entry['submissionId']
    d = jobdir(sid)
    os.makedirs(d, exist_ok=True)
    _write_durable(os.path.join(d, 'list_entry.json'), entry)
    try:
        source = None
        if entry.get('photos'):
            if len(entry['photos']) != 1:
                return done('gate', submissionId=sid, step='claim', reason='%d sealed photos' % len(entry['photos']))
            source = job_builder.source_from_photo(entry['photos'][0], os.path.basename(d))
            _write_durable(os.path.join(d, 'photo_index.json'), {'photoIndex': job_builder.photo_index(entry['photos'][0])})
        job = job_builder.build_job(entry, source=source)
    except (ValueError, job_builder.PolicyUnknown) as ex:
        return done('gate', submissionId=sid, step='claim', reason=str(ex)[:180])
    st, c = call('POST', '/internal/intake-render/claim',
                 {'submissionId': sid, 'executorId': EXECUTOR_ID, 'job': job})
    if st == 409 and source is not None and ('preview_variants' in str(c) or 'preview_source' in str(c)):
        # 19 Dec 2026 (owner): an upload the server will not take as a portrait - a handwritten
        # announcement sheet the app marked "announcement", or a source the renderer already reported
        # unusable - is rendered as the no-photo design instead of stopping the case. One retry with the
        # same entry and no source; the server decides the variants and the data is never invented.
        try:
            job_no_photo = job_builder.build_job(entry, source=None)
        except (ValueError, job_builder.PolicyUnknown) as ex:
            return done('gate', submissionId=sid, step='claim', reason=str(ex)[:180])
        st, c = call('POST', '/internal/intake-render/claim',
                     {'submissionId': sid, 'executorId': EXECUTOR_ID, 'job': job_no_photo})
        if st == 200 and isinstance(c, dict):
            job = job_no_photo
            print('CLAIM_NO_PHOTO 200 previewId=%s' % c.get('previewId'))
    if st != 200 or not isinstance(c, dict):
        return done('lease' if _lease_error(st, c) else 'http', submissionId=sid, step='claim', reason=str(c)[:180])
    _write_durable(os.path.join(d, 'list_job.json'), job)
    _write_durable(os.path.join(d, 'claim.json'), c)
    pid = c.get('previewId')
    print('CLAIM 200 previewId=%s' % pid)
    need = c.get('job', {}).get('requiredVariants', [])
    if 'photo' in need:
        if cmd_source(sid) != 0:
            return done('gate', submissionId=sid, previewId=pid, step='source', reason='source fetch or sealed-bytes check failed')
    rc = cmd_job(sid)
    if rc != 0:
        try:
            dec = json.load(open(os.path.join(d, 'decision.json'), encoding='utf-8'))
        except Exception:
            dec = {}
        if dec.get('exposed_px') is not None:
            state = _state_load()
            state['reported'][sid] = {'reason': 'gate', 'ts': rec_ts(), 'exposed_px': dec['exposed_px']}
            _write_durable(_state_path(), state)
            return done('gate', submissionId=sid, previewId=pid, step='coverage',
                        reason='%s px exposed, review %s' % (dec['exposed_px'], dec.get('review_image')))
        reason = str(dec.get('stopped') or 'render stopped')
        try:
            c2 = json.load(open(os.path.join(d, 'claim.json')))
            _post_failure(c2, 'fields_schema_mismatch' if 'JOB_FIELD' in reason else 'render_execution_failed', reason)
        except Exception as e:
            print('FAILURE_RESULT_SKIPPED', e)
        return done('gate', submissionId=sid, previewId=pid, step='render', reason=reason[:180])
    if cmd_status(sid, 'status') != 0:
        return done('lease' if _lease_error(*LAST_ERR) else 'http', submissionId=sid, previewId=pid, step='status')
    rc = cmd_finish(sid)
    if rc != 0:
        try:
            dec = json.load(open(os.path.join(d, 'decision.json'), encoding='utf-8'))
        except Exception:
            dec = {}
        pf = dec.get('POST_FAILED') or {}
        if rc == 4:
            return done('gate', submissionId=sid, previewId=pid, step='finish', reason='women with-photo hold')
        if _lease_error(pf.get('http_status'), pf.get('server_response')):
            return done('lease', submissionId=sid, previewId=pid, step=pf.get('stage'), reason=str(pf.get('server_response'))[:120])
        return done('http', submissionId=sid, previewId=pid, step=pf.get('stage'), reason=str(pf.get('server_response'))[:120])
    if cmd_status(sid, 'status') != 0:
        return done('lease' if _lease_error(*LAST_ERR) else 'http', submissionId=sid, previewId=pid, step='status-final')
    return done('ok', submissionId=sid, previewId=pid)


def cmd_finish(sid):
    """After a clean `run`: upload outputs, thumbnails, post /result. Stops there (no review, no publish)."""
    d = jobdir(sid)
    if os.path.exists(os.path.join(d, 'HOLD_UNMEASURED_WOMEN')):
        print('HOLD women with-photo case: parent must release before upload'); return 4
    c = json.load(open(os.path.join(d, 'claim.json')))
    job = c['job']; pid = c['previewId']; lease = c['leaseToken']; gen = job['leaseGeneration']
    files = {'photo': os.path.join(d, 'photo.png'), 'noPhoto': os.path.join(d, 'noPhoto.png')}
    outs = []
    for v in job['requiredVariants']:
        m = _put_output(pid, lease, gen, v, files[v])
        if not m:
            _fail(sid, 'output_upload:' + v, 'see log', 'upload failed'); print('STOP upload failed for', v); return 1
        outs.append(m)
    for v in job['requiredVariants']:
        if cmd_thumb(sid, v, files[v], gen_override=gen) != 0:
            _fail(sid, 'thumbnail:' + v, 'see log', 'thumbnail failed'); print('STOP thumbnail failed for', v); return 1
    body = build_result(c, outs)
    st, r = call('POST', '/internal/intake-render/%s/result' % pid, body, headers=_lease_headers(lease, gen))
    print('RESULT', st, json.dumps(r, ensure_ascii=False)[:800] if isinstance(r, dict) else r)
    if st != 200:
        _fail(sid, 'result', st, r)
    return 0 if st == 200 else 1


def make_thumbnail(png_path, out_path, max_side=320, max_bytes=60000):
    im = Image.open(png_path).convert('RGB')
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    for q in (85, 75, 65, 55, 45, 35):
        im.save(out_path, 'JPEG', quality=q, optimize=True)
        if os.path.getsize(out_path) <= max_bytes:
            return out_path, q, os.path.getsize(out_path), im.size
    raise RuntimeError('thumbnail over %d bytes at q35' % max_bytes)


def find_source(sid):
    d = jobdir(sid)
    for ext in ('jpg', 'png', 'webp'):
        p = os.path.join(d, 'source.' + ext)
        if os.path.exists(p):
            return p
    return None


def cmd_run(sid, gender, name, title, date_iso, dline=None):
    """Full run after claim: cutout, coverage check, render, upload, result. Stops at /result.
    Outputs/result bodies stay unverified until a live job; photo and thumbnails not yet wired."""
    import datetime, date_util, render, cutout
    d = jobdir(sid)
    claim = json.load(open(os.path.join(d, 'claim.json')))
    g = datetime.date.fromisoformat(date_iso)
    dline = dline if dline is not None else date_util.format_date_line(g)   # real cases pass the job's dateText
    side = 'men' if gender == 'male' else 'women'
    src = find_source(sid)
    import place as _pl
    log = {'submissionId': sid}
    try:
        if src:
            cut = os.path.join(d, 'cutout.png')
            log['cutout'] = cutout.cutout(src, cut, os.path.join(d, 'cutout_record.json'))
            import place
            placed = os.path.join(d, 'placed.png')
            import repair, badge_mask
            fixed = os.path.join(d, 'placed_repaired.png')
            tried = []; chosen = None; placed_final = None
            k = 0
            while True:
                mult = round(1.0 + 0.01 * k, 3)
                try:
                    pl_info = place.place(cut, placed, scale_mult=mult)
                except _pl.PlaceError as pe:
                    if k == 0:
                        raise
                    tried.append({'scale_mult': mult, 'stopped_by_band': str(pe)[:120]}); break
                rep = repair.repair(placed, fixed, lambda p_: badge_mask.uncovered(p_, side))
                left = rep.get('exposed_after', rep['initial_exposed'])
                tried.append({'scale_mult': mult, 'initial_exposed': rep['initial_exposed'], 'dilation_px': rep['dilation_px'], 'exposed_after': left})
                if left == 0:
                    chosen = (mult, pl_info, rep); placed_final = fixed if rep['dilation_px'] else placed
                    break
                k += 1
                if k > 60: break
            log['scale_search'] = tried
            if chosen is None:
                # report the published-scale attempt (k=0) as the marked image
                place.place(cut, placed, scale_mult=1.0)
                rep0 = repair.repair(placed, fixed, lambda p_: badge_mask.uncovered(p_, side))
                cur = fixed if rep0['dilation_px'] else placed
                mk = os.path.join(d, 'REVIEW_exposed_marked.png')
                badge_mask.mark(cur, render.PLATES[side + '_photo'], mk, side)
                log['exposed_px'] = rep0.get('exposed_after', rep0['initial_exposed'])
                log['review_image'] = mk
                log['uploads'] = 'none: the case stopped at the coverage gate before any output or thumbnail was sent'
                log['stopped'] = 'badge exposed at every scale in the plausibility band; at published scale %d px remain after %d px dilation (marked image: %s)' % (log['exposed_px'], rep0['dilation_px'], mk)
                json.dump(log, open(os.path.join(d, 'decision.json'), 'w'), ensure_ascii=False, indent=1)
                print('STOP', log['stopped']); return 3
            mult, pl_info, rep = chosen
            log['placement'] = pl_info; log['coverage_repair'] = rep; log['scale_mult_chosen'] = mult
            if mult != 1.0:
                log['NEEDS_REPORT'] = 'coverage needed a larger scale (x%.2f) inside the band' % mult
            placed = placed_final
            out_p = os.path.join(d, 'photo.png')
            render.render(name, title, dline, side + '_photo', out_p, photo=placed)
            if side == 'women':
                open(os.path.join(d, 'HOLD_UNMEASURED_WOMEN'), 'w').write('women with-photo: plate and placement unverified against a real sample; parent must release\n')
            log['photo_render'] = out_p
        out = os.path.join(d, 'noPhoto.png')
        render.render(name, title, dline, side + '_nophoto', out)
    except (cutout.CutoutError, render.PhotoCoverageError, render.NameFitError, _pl.PlaceError) as e:
        log['stopped'] = str(e)
        json.dump(log, open(os.path.join(d, 'decision.json'), 'w'), ensure_ascii=False, indent=1)
        print('STOP', e); return 3
    json.dump(log, open(os.path.join(d, 'decision.json'), 'w'), ensure_ascii=False, indent=1)
    print('RENDERED', out)
    return 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if not a or a[0] == 'list':
        sys.exit(cmd_list())
    if a[0] == 'reclaim':
        sys.exit(cmd_reclaim(a[1]))
    if a[0] == 'source':
        sys.exit(cmd_source(a[1]))
    if a[0] == 'resume':
        sys.exit(cmd_resume(a[1]))
    if a[0] == 'cycle':
        mode = None
        if '--mode' in a:
            mode = a[a.index('--mode') + 1]
        sys.exit(cmd_cycle(mode))
    if a[0] == 'dryrun':
        sys.exit(cmd_dryrun(a[1]))
    if a[0] == 'job':
        sys.exit(cmd_job(a[1]))
    if a[0] == 'claim':
        sys.exit(cmd_claim(a[1]))
    if a[0] == 'upload':
        sys.exit(cmd_upload(a[1], a[2], a[3], a[4], a[5]))
    if a[0] in ('status', 'renew'):
        sys.exit(cmd_status(a[1], a[0]))
    if a[0] == 'thumb':
        sys.exit(cmd_thumb(a[1], a[2], a[3]))
    if a[0] == 'finish':
        sys.exit(cmd_finish(a[1]))
    if a[0] == 'run':
        sys.exit(cmd_run(*a[1:6]))
    if a[0] == 'result':
        sys.exit(cmd_result(a[1], a[2], a[3], json.loads(a[4])))
    print(__doc__)
    sys.exit(2)
