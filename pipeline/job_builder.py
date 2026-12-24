"""Builds the claim `job` object and the renderer-side fields for one case.

Contract (backend, via the parent, Dec 6 2026):
  claim body: {submissionId (UUID), executorId ([A-Za-z0-9_-]{1,64}), job}
  job: caseId=null, baseVersion=null, fields={fullName, gregIso, gender}, source, requiredVariants, calendar
       - jobDigest must NOT be inside the job (the response adds operationId, leaseGeneration, fence, jobDigest)
       - fullName = list entry fields.name as the policy settled it; gregIso = fields.deathDate as settled
         (Cairo civil time; a defaulted date is recorded in assumptions); gender = the Arabic value as sent
       - imageName = the plate's name line with the title ("المرحوم المعلم / عيد إبراهيم عيد السماليهي");
         it travels in job.fields. dateText and verifiedHijriText do not.
       - source: null, or {privateLocalPath, sha256, bytes, role:"portrait"} taken from entry.photos[0]
       - requiredVariants: ["photo","noPhoto"] with a portrait, else ["noPhoto"]
       - calendar (non-annual): {coverage, quality, source, status, verifiedHijriText} in exactly the shape of a
         published production job (relayed Dec 6 2026): coverage is the registry span as a two-date array,
         quality is "H" or "S" per case, status "verified", verifiedHijriText is Hijri only in Latin digits
         with no "هـ" ("18 جمادى الآخرة 1448").
  Only fullName, gregIso and gender are checked by the claim gate.
"""
import datetime
import json
import os
import re

import date_util

PATH_RE = re.compile(r'/downloads/intake-render-work/[A-Za-z0-9_-]{1,80}/source\.(jpg|png|webp)')
MIME_EXT = {'image/jpeg': 'jpg', 'image/jpg': 'jpg', 'image/pjpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp'}

# Shapes copied from published production jobs (relayed by the parent, Dec 6 2026).
CAL_SOURCE = 'https://darelhilal.com/News/3340740.aspx'
CAL_COVERAGE = ['2024-07-07', '2026-12-09']     # the registry's own span, as a two-date array
CAL_STATUS = 'verified'
# quality is "H" on one published case and "S" on another; what decides which is not documented. Default H,
# override per case with OBIT_CAL_QUALITY. Reported to the parent as an open question.
CAL_QUALITY_DEFAULT = 'H'

GENDER_TITLE = {'رجال': 'المرحوم', 'سيدات': 'المرحومة'}
TITLE_SEP = ' / '
# The separator as it actually arrives: "الحاج / دياب" and "الحاج /دياب" are the same line. Matching the
# literal TITLE_SEP missed the unspaced form, so the honorific was prepended a second time
# ("المرحوم / المرحوم الحاج / دياب ...") and that line went on the plate.
TITLE_SEP_RE = re.compile(r'\s*/\s*')


class PolicyUnknown(Exception):
    pass


def dir_name(submission_id, prefix=''):
    name = prefix + submission_id
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', name):
        raise ValueError('work dir name %r does not match [A-Za-z0-9_-]{1,80}' % name)
    return name


def source_from_photo(photo, dirname):
    """The sealed portrait from the list entry -> the claim's source object. The server checks privateLocalPath
    against the regex only; it never reads the file. bytes/sha256 must match the sealed portrait."""
    ext = MIME_EXT.get((photo.get('mime') or '').lower())
    if not ext:
        raise ValueError('sealed photo mime %r is not one of %s' % (photo.get('mime'), sorted(MIME_EXT)))
    sha = photo.get('sha256')
    if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha):
        raise ValueError('sealed photo sha256 is not 64 lowercase hex: %r' % (sha,))
    if not isinstance(photo.get('bytes'), int) or photo['bytes'] <= 0:
        raise ValueError('sealed photo bytes missing or not a positive int: %r' % (photo.get('bytes'),))
    path = '/downloads/intake-render-work/%s/source.%s' % (dirname, ext)
    if not PATH_RE.fullmatch(path):
        raise ValueError('privateLocalPath does not match the required shape: %r' % path)
    return {'privateLocalPath': path, 'sha256': sha, 'bytes': photo['bytes'], 'role': 'portrait'}


def photo_index(photo):
    n = photo.get('n')
    if not isinstance(n, int):
        raise ValueError('sealed photo index n missing or not an int: %r' % (n,))
    return n


def fields_from_entry(entry, announcement_text=None):
    """The three values the claim gate compares against the server policy. Copied, never recomputed."""
    f = entry.get('fields') or {}
    out = {}
    for k in ('name', 'deathDate', 'gender'):
        v = f.get(k)
        if not isinstance(v, str) or not v.strip():
            raise ValueError('list entry fields.%s missing or empty (got %r)' % (k, v))
        out[k] = v.strip()
    try:
        datetime.date.fromisoformat(out['deathDate'])
    except ValueError:
        raise ValueError('list entry fields.deathDate is not an ISO date: %r' % out['deathDate'])
    if out['gender'] not in GENDER_TITLE:
        raise ValueError('list entry fields.gender has unrecognised value %r (known: %s)'
                         % (out['gender'], ' | '.join(GENDER_TITLE)))
    full = out['name']
    img = entry.get('imageName') or image_name(out['gender'], full,
                                              announcement_text or (entry.get('fields') or {}).get('announcementText'))
    return {'fullName': full, 'imageName': img, 'gregIso': out['deathDate'], 'gender': out['gender']}


def _ar(n):
    return str(n).translate(str.maketrans('0123456789', '٠١٢٣٤٥٦٧٨٩'))


def hijri_parts(greg_iso):
    d = datetime.date.fromisoformat(greg_iso)
    hy, hm, hd = date_util.greg_to_hijri(d)
    return hy, hm, hd


def hijri_part(greg_iso):
    """verifiedHijriText exactly as production stores it: day + space + month + space + year, Latin digits,
    no weekday, no Gregorian and no "هـ" ("18 جمادى الآخرة 1448")."""
    hy, hm, hd = hijri_parts(greg_iso)
    return '%d %s %d' % (hd, date_util.HIJRI_MONTHS[hm - 1], hy)


def hijri_part_ar(greg_iso):
    """The same Hijri date in the design's own digits and suffix, for checking it appears inside dateText."""
    hy, hm, hd = hijri_parts(greg_iso)
    return '%s %s %sهـ' % (_ar(hd), date_util.HIJRI_MONTHS[hm - 1], _ar(hy))


def date_text(greg_iso):
    """dateText as recorded in result.visibleFields: the spaced production format (<=160 chars)."""
    return date_util.format_date_line_recorded(datetime.date.fromisoformat(greg_iso))


def date_text_drawn(greg_iso):
    """The line actually drawn on the plate: the published design's tight format."""
    return date_util.format_date_line(datetime.date.fromisoformat(greg_iso))


def image_name(gender, full_name, announcement_text=None):
    """The plate's name line: the form's title prefix, then " / ", then the full name.
    The title comes from the announcement text; with no announcement the gender's own title is used.
    Every word of fullName stays in the line (a name unit is never dropped)."""
    name = full_name.strip()
    prefix = ''
    text = (announcement_text or '').strip()
    if text and name in text:
        prefix = text.split(name, 1)[0].strip(' -–—/:')
    if not prefix:
        prefix = GENDER_TITLE.get(gender, '')
    m = TITLE_SEP_RE.search(name)
    if m:
        head, tail = name[:m.start()], name[m.end():]
        # fullName already carries its honorific ("المرحوم الحاج / ..."). Merge the two instead of
        # writing a second separator, and never write the same title word twice: the name gate
        # stopped cases on lines like "المرحوم / المرحوم الحاج / ...".
        words, seen = [], set()
        for w in prefix.split() + head.split():
            if w and w not in seen:
                words.append(w)
                seen.add(w)
        return TITLE_SEP.join([' '.join(words), tail.strip()]) if words else tail.strip()
    # no separator at all, and the name already opens with the honorific ("المرحوم الحاج دياب ..."):
    # adding the title again is the same defect, so leave the line as the form wrote it.
    honorific = GENDER_TITLE.get(gender, '')
    if prefix and honorific and name.split()[:1] == [honorific]:
        return name
    return (prefix + TITLE_SEP + name) if prefix else name


def calendar_payload(greg_iso, quality=None, coverage=None):
    """job.calendar for a non-annual case, in the published shape. result.calendarStatus must carry the same
    quality/source/coverage plus state=verified_table_lookup and civilTimezone=Africa/Cairo."""
    return {'coverage': list(coverage or CAL_COVERAGE),
            'quality': quality or os.environ.get('OBIT_CAL_QUALITY') or CAL_QUALITY_DEFAULT,
            'source': CAL_SOURCE,
            'status': CAL_STATUS,
            'verifiedHijriText': hijri_part(greg_iso)}


def build_job(entry, source=None, calendar=None, fields=None):
    """entry: the list entry. source: source_from_photo(...) or None. calendar: calendar_payload(...) or None
    (None only for an annual memorial, where job.calendar may be null)."""
    if fields is None:
        fields = fields_from_entry(entry)
    if calendar is None and not entry.get('isMemorial'):
        calendar = calendar_payload(fields['gregIso'])
    if source is not None:
        if source.get('role') != 'portrait':
            raise ValueError('source role must be portrait')
        if not PATH_RE.fullmatch(source.get('privateLocalPath', '')):
            raise ValueError('source privateLocalPath does not match the required shape')
        for k in ('sha256', 'bytes'):
            if k not in source:
                raise ValueError('source lacks ' + k)
    job = {'caseId': None, 'baseVersion': None,
           'fields': dict(fields), 'source': source,
           'requiredVariants': ['photo', 'noPhoto'] if source else ['noPhoto'],
           'calendar': calendar}
    if 'jobDigest' in job:
        raise ValueError('jobDigest must not be inside the claim job')
    return job


def renderer_fields(job, announcement_text=None):
    """The six visibleFields the result carries: three copied from job.fields, three computed here."""
    f = job.get('fields') or {}
    full, greg, gender = f.get('fullName'), f.get('gregIso'), f.get('gender')
    if not (full and greg and gender):
        raise PolicyUnknown('job.fields lacks fullName/gregIso/gender: %r' % (f,))
    cal = job.get('calendar') or {}
    hij = cal.get('verifiedHijriText') or hijri_part(greg)
    out = {'fullName': full, 'imageName': f.get('imageName') or image_name(gender, full, announcement_text),
           'gender': gender, 'dateText': date_text(greg), 'gregIso': greg, 'verifiedHijriText': hij}
    if cal.get('verifiedHijriText') and cal['verifiedHijriText'] != hijri_part(greg):
        raise PolicyUnknown('job.calendar.verifiedHijriText %r != local Hijri %r for %s'
                            % (cal['verifiedHijriText'], hijri_part(greg), greg))
    if len(out['dateText']) > 160:
        raise ValueError('dateText is %d chars (limit 160)' % len(out['dateText']))
    return out


# ---------------------------------------------------------------- dates written in the announcement text
GREG_MONTH_ALIASES = {'يناير': 1, 'فبراير': 2, 'مارس': 3, 'أبريل': 4, 'ابريل': 4, 'مايو': 5, 'يونيو': 6,
                      'يوليو': 7, 'أغسطس': 8, 'اغسطس': 8, 'سبتمبر': 9, 'أكتوبر': 10, 'اكتوبر': 10,
                      'نوفمبر': 11, 'ديسمبر': 12}
HIJRI_MONTH_ALIASES = {'محرم': 1, 'صفر': 2, 'ربيع أول': 3, 'ربيع آخر': 4, 'ربيع ثاني': 4,
                       'جمادى الأولى': 5, 'جمادى الاولى': 5, 'جمادى الآخرة': 6, 'جمادى الاخرة': 6,
                       'جمادى الثانية': 6, 'جماد ثاني': 6, 'رجب': 7, 'شعبان': 8, 'رمضان': 9,
                       'شوال': 10, 'ذو القعدة': 11, 'ذو الحجة': 12}
_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')


def _latin(text):
    return (text or '').translate(_DIGITS)


def hijri_to_greg(hy, hm, hd):
    """Gregorian date for a Hijri date from the verified month-start table (None when the month is not in it)."""
    with open(date_util.TABLE, encoding='utf-8') as f:
        rows = json.load(f)['month_starts']
    for y, m, start in rows:
        if (y, m) == (hy, hm):
            return (datetime.date.fromisoformat(start) + datetime.timedelta(days=hd - 1)).isoformat()
    return None


def scan_dates(text):
    """Every written date in a free-text announcement: Gregorian or Hijri with a month name, or numeric d/m/y."""
    t = _latin(text)
    out = []
    for name, m in GREG_MONTH_ALIASES.items():
        for mm in re.finditer(r'(\d{1,2})\s+' + re.escape(name) + r'\s+(\d{4})', t):
            try:
                g = datetime.date(int(mm.group(2)), m, int(mm.group(1))).isoformat()
            except ValueError:
                continue
            out.append({'raw': mm.group(0), 'kind': 'gregorian', 'greg': g})
    for name, m in HIJRI_MONTH_ALIASES.items():
        for mm in re.finditer(r'(\d{1,2})\s+' + re.escape(name) + r'\s+(\d{4})', t):
            hd, hy = int(mm.group(1)), int(mm.group(2))
            out.append({'raw': mm.group(0), 'kind': 'hijri', 'hijri': [hy, m, hd], 'greg': hijri_to_greg(hy, m, hd)})
    for mm in re.finditer(r'(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})', t):
        d, mo, y = int(mm.group(1)), int(mm.group(2)), int(mm.group(3))
        try:
            g = datetime.date(y, mo, d).isoformat()
        except ValueError:
            continue
        out.append({'raw': mm.group(0), 'kind': 'numeric', 'greg': g})
    return out


def date_conflict(assumptions, entry, greg_iso):
    """The policy defaulted the death date to the report day. If the announcement text names a different date the
    render still carries the policy's date (the claim refuses any other gregIso) but the reviewers must see both."""
    codes = {a.get('code') for a in (assumptions or []) if isinstance(a, dict)}
    if 'defaulted_to_submission_day' not in codes:
        return None
    text = ((entry.get('fields') or {}).get('announcementText') or '')
    found = scan_dates(text)
    diff = [x for x in found if x.get('greg') and x['greg'] != greg_iso]
    if diff:
        note = 'the announcement text names a different date than the one that will be rendered'
    elif found:
        note = 'the announcement text carries a date equal to the rendered one'
    else:
        note = 'no date is written in the announcement text; the rendered date is the report day'
    return {'code': 'DATE_CONFLICT', 'rendered': greg_iso,
            'renderedReason': 'policy defaulted_to_submission_day', 'inAnnouncement': found,
            'different': diff, 'note': note}
