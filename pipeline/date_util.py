"""Arabic date line for the obituary design: weekday - Gregorian - Hijri (Egyptian naming).

The approved reference design (21 Nov 2026) shows:
    السبت - ٢١ نوفمبر ٢٠٢٦مـ - ١١ جماد ثاني ١٤٤٨هـ
Arabic-Indic digits, month names in letters, "مـ" after the Gregorian year and
"هـ" after the Hijri year, " - " between the three parts.

Hijri comes from hijri_table.json (Umm al-Qura month starts, checked against the
approved reference and against the page's own dated posts). Egypt's Dar al-Ifta can
differ by a day, so a case can pass a verified override; the table is the default.
"""
import datetime as _dt
import json, os

BASE = os.path.dirname(os.path.abspath(__file__))
TABLE = os.path.join(BASE, 'hijri_table.json')

WEEKDAYS = ['الاثنين', 'الثلاثاء', 'الأربعاء', 'الخميس', 'الجمعة', 'السبت', 'الأحد']
GREG_MONTHS = ['يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو',
               'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر']
HIJRI_MONTHS = ['محرم', 'صفر', 'ربيع أول', 'ربيع آخر', 'جمادى الأولى', 'جمادى الآخرة',
                'رجب', 'شعبان', 'رمضان', 'شوال', 'ذو القعدة', 'ذو الحجة']

_AR = str.maketrans('0123456789', '٠١٢٣٤٥٦٧٨٩')


def arabic_digits(n):
    return str(n).translate(_AR)


def _load_starts():
    with open(TABLE) as f:
        data = json.load(f)
    return [(_dt.date.fromisoformat(g), hy, hm) for hy, hm, g in data['month_starts']]


_STARTS = None


def greg_to_hijri(d):
    """Hijri (year, month, day) for a Gregorian date, from the verified month-start table."""
    global _STARTS
    if _STARTS is None:
        _STARTS = _load_starts()
    starts = sorted(_STARTS)
    if not (starts[0][0] <= d < starts[-1][0]):
        raise ValueError('date %s outside the Hijri table range' % d)
    best = None
    for i, (g, hy, hm) in enumerate(starts):
        if g <= d:
            best = (i, g, hy, hm)
        else:
            break
    if best is None:
        raise ValueError('no Hijri month start at or before %s' % d)
    i, g, hy, hm = best
    return hy, hm, (d - g).days + 1


def weekday_name(d):
    return WEEKDAYS[d.weekday()]


def format_date_line(greg, hijri=None):
    """The line drawn on the plate, in the shape the owner set on 19 Dec 2026:
    "الإثنين - ٧ ديسمبر ٢٠٢٦مـ - ٢٧ جماد الآخرة ١٤٤٨ هـ" — «مـ» attached to the Gregorian year with
    no space, one space before «هـ», and a single space on each side of the dashes (the old line
    carried " م " as a separate word, which read as extra gaps between the two dates)."""
    hy, hm, hd = hijri if hijri else greg_to_hijri(greg)
    greg_part = '%s %s %sمـ' % (arabic_digits(greg.day), GREG_MONTHS[greg.month - 1], arabic_digits(greg.year))
    hijri_part = '%s %s %s هـ' % (arabic_digits(hd), HIJRI_MONTHS[hm - 1], arabic_digits(hy))
    return ' - '.join((weekday_name(greg), greg_part, hijri_part))


def format_date_line_recorded(greg, hijri=None):
    """dateText as production stores it: spaces around the dashes,
    "الاثنين - ٣٠ نوفمبر ٢٠٢٦ م - ٢٠ جمادى الآخرة ١٤٤٨ هـ". Different string from the drawn line on purpose."""
    hy, hm, hd = hijri if hijri else greg_to_hijri(greg)
    greg_part = '%s %s %s م' % (arabic_digits(greg.day), GREG_MONTHS[greg.month - 1], arabic_digits(greg.year))
    hijri_part = '%s %s %s هـ' % (arabic_digits(hd), HIJRI_MONTHS[hm - 1], arabic_digits(hy))
    return ' - '.join((weekday_name(greg), greg_part, hijri_part))


if __name__ == '__main__':
    for d in [_dt.date(2026, 11, 21), _dt.date(2026, 12, 7), _dt.date(2026, 12, 6), _dt.date(2026, 12, 1)]:
        print(d, weekday_name(d), greg_to_hijri(d), '|', format_date_line(d))
    print('reference: السبت - ٢١ نوفمبر ٢٠٢٦مـ - ١١ جماد ثاني ١٤٤٨هـ')
