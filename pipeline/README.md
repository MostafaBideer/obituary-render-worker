# Obituary design pipeline (rebuilt 6 Dec 2026)

Rebuilt after the render workspace was wiped twice on 6 Dec 2026. The approved look was
recovered from the one full-size approved design kept in Drive
(`reference-approved-design-2026-11-21.png`, the late إيمان سعيد عبدالعليم عطوة الشناوي case,
approved 21 Nov 2026, 1080x1350).

## What is here

| File | What it is |
| --- | --- |
| `assets/plate_women_nophoto.png` | The design with the name and date text removed: background, the two calligraphic medallions, the Quran header, the Kaaba frame with the "صفحة وفيات شبرا خلفون" ribbon, the women's silhouette badge, the floral sprigs, both paper strips with their tape corners, and the footer bar. |
| `assets/Cairo-variable.ttf` | Cairo (SIL OFL) variable font, the family that reproduces the approved name and date lines. |
| `build_plate.py` | Regenerates the plate from the reference: detects the text in the two paper bands, fills it with the local paper tone, keeps creases, divider and tape. |
| `render.py` | Draws the two live text layers (name band, date band) onto the plate at the plate's own 0.646° tilt. Auto-shrinks a long name, never drops a name unit; a name that cannot fit raises `NameFitError` for the owner to review. |
| `date_util.py` | The Arabic date line: weekday - Gregorian - Hijri, Arabic-Indic digits, "مـ"/"هـ" suffixes, month names in letters. |
| `hijri_table.json` | Hijri month starts (Umm al-Qura, 1444–1453) used by `date_util.py`. Checked against the approved design: 21 Nov 2026 = 11 جماد ثاني 1448. Egypt's Dar al-Ifta can differ by a day, so `format_date_line` accepts a verified override. |
| `render_women_nophoto.png` | Output for the reference case, used as the fidelity proof against the reference. |
| `poll.py` | Queue poller (list, blocked, stalled, corrections) against the backend API. |

## Fidelity against the approved reference (same case, same date)

| | reference | rebuild |
| --- | --- | --- |
| name ink box | 684 x 44 px at (193,1022) | 678 x 42 px at (195,1024) |
| date ink box | 892 x 56 px at (87,1120) | 906 x 58 px at (79,1119) |
| name ink area | 8286 px | 8288 px |
| date ink area | 8227 px | 8432 px |

## Usage

```
python3 render.py --name "إيمان سعيد عبدالعليم عطوة الشناوي" --title "المرحومة" \
    --date 2026-11-21 --out /downloads/render.png
```

`--date` is the Gregorian date; `--hijri YYYY-MM-DD` overrides the Hijri conversion when the
Dar al-Ifta date for that day is known to differ.

## Not rebuilt yet (needs the backend's stored designs)

* The men's no-photo plate (different silhouette badge).
* The with-photo plate: the inner frame content is a real photo, not a badge, and the photo
  swap needs the clean frame without the badge.
* The post-text rule gate, the upload/post route, and the correction flow.
