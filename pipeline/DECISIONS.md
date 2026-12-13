# Decisions on the post gate (parent, Dec 6 2026)

All eight open points were decided. Do not re-ask them.

1. Blank line before the tag-request line: one blank line.
2. Tag request line: one line.
3. Name-line prefix: "لوفاة".
4. Date line: the approved 21 Nov design line exactly, "٢٠٢٦مـ" and "جماد ثاني".
5. Hijri: Egyptian Dar al-Ifta is the reference, not Umm al-Qura. The table must be built from
   Dar al-Ifta's own published calendar, the per-case override stays, and a disagreement always
   resolves in Dar al-Ifta's favour. Verify the months we are in against their calendar before a
   real case uses a Hijri date. Style from the design, date value from Dar al-Ifta.
6. "بمقابر" is correct; the gate enforces it even though the live Nov 28 post still says "بقابر".
7. Relatives: never re-sort. Render the blocks in the order they arrive.
8. Titles: take the title as written in the form; an unrecognised title is used as-is and flagged
   for review, not blocked. A title with no المرحوم/المرحومة word still fails, because sex cannot
   be read from it.

Upload contract: coming from the backend through the parent. Do not build against a guess.

9. Date format: the newest published design wins. 28 Nov 2026 is newer than 21 Nov, so the form is
   "٢٠٢٦م" (no space, no tatweel) and "جمادى الآخرة", in the design and in the post text alike.
   Standing rule: when published designs disagree, the most recent published design wins.
10. Men's with-photo plate: do not inpaint or guess. Rebuild the crowd from the two variants of the
    same case (each hides what the other shows), fill only the person/badge overlap, and report if
    the result is not clean instead of shipping it.
11. Paper strip: fill with real texture from a clean area of the same strip, never a flat median.
12. Priority when time is short: a working executor beats perfect plates. A slightly imperfect design
    on a real case is recoverable; a case nobody can process is not.

13. Design date line (28 Nov, newest published): tight dashes, "٢٠٢٦م" with no space and no
    tatweel, "جمادى الآخرة". The post keeps spaced separators: "الجمعة _ ٢٧ نوفمبر ٢٠٢٦م _ ١٧ جمادى الآخرة ١٤٤٨ هـ".
14. Men's with-photo: the published variant does not use a circle and does not clip. The portrait is a
    background-removed cutout pasted over the crowd (bbox x258-823, y499-955) and it covers the badge
    circle (centre 538,705, measured radius 100) with margin. So the plate needs no inpainting: use the no-photo
    plate, paste the cutout, then draw text. Safety rule: if the cutout leaves any badge pixel uncovered,
    that case stops and goes to the parent; never scale a face up to cover it.

15. Women's with-photo plate (Dec 6 2026): no real women's with-photo sample exists in the backend (only two
    men's cases have a photo variant; the one women's case has photoRequired=false). The women's badge mask
    (assets/badge_mask_women.png, white disc cx 541 cy 675 r 151.5 px) is built from the no-photo plate and is
    UNVERIFIED against a real sample. The first real women's with-photo case is the real test; its coverage stop
    is the safeguard. No women's with-photo render path is enabled yet (run still STOPs).
16. Coverage test (Dec 6 2026): replaced the r=96 circle with a badge mask measured on the plate (ring + silhouette,
    black <=12 on r+g+b, opened to drop crowd specks). Visible = mask pixel with portrait alpha < 250. Only repair:
    alpha dilation <= 3 px in the portrait's own edge colour; then STOP with marked image + count.
    Truncation guard: cutout touching the photo's top edge or a flat top (>35% of head width in 3 rows) stops the case.

17. With-photo plates (Dec 6 2026). plate_men_photo.png is NOT the no-photo plate: the ring and silhouette are replaced
    by real crowd pixels copied from two published with-photo renders (obf-4cecbf8d v4, obf-867e293d v1), wherever the
    portrait did not cover them. Fill mask = ring dilated 3, excluding the person (rembg on a crop of the published
    render) dilated 1; a second pass used the undilated person for 337 boundary-band pixels. Coverage mask = the exact
    badge pixels still in the plate (22561 px), no expansion. Each published portrait leaves 0 of them uncovered.
    No mirroring, cloning or inpainting. 3976 fringe pixels (antialias around the ring, still in the plate) are not in
    the coverage mask and are not tested.
18. Placement rule (replaces head-width 288 / centre 535): scale the cutout's bbox height to 458, bbox bottom y=959,
    bbox left x=240. Measured on two samples: head top 500/501, bottom 959/959, left 241/240; head width 254/222 and
    right edge 840/719 vary. The test is circular (constants came from these samples); the source photos' own
    dimensions are the real check.
19. Women's with-photo plate: built from the women's no-photo plate with the disc and shadow (radius < 165 around
    541,675) replaced by the men's real-crowd plate. The women's plate equals the men's clean plate on 0.0% of pixels
    differing beyond radius 165 (zero offset), so the crowd is shared. UNVERIFIED against a real women's with-photo
    sample; the run path for women with photo still STOPs.

20. Plausibility gate (Dec 6 2026): after placement, head width must be 220-260 px and head top 490-510 (band spanned by
    men1 254/500 and men2 222/501). Outside it the case stops with the numbers. Women's with-photo runs end to end but
    writes HOLD_UNMEASURED_WOMEN, and `finish` refuses to upload until the parent releases it (placement unmeasured:
    the rule comes from men's samples only). Antialias fringe (3976 px) checked on both published renders: all covered
    by the person, none visible at 2x.

21. Coverage mask now includes the 3976 antialias fringe pixels (26537 px total, men and women). Both published
    portraits leave 0 uncovered. Parent decision Dec 6 2026.
22. Auto-repair before stopping (parent decision Dec 6 2026): if coverage fails (after the <=3 px dilation), retry at
    larger scales in 1% steps while head width stays <=260 and head top >=490; first zero-exposure scale wins. The chosen
    scale multiplier is logged in decision.json (scale_search, scale_mult_chosen, NEEDS_REPORT) and must be reported.
    If no scale passes: stop with the marked image at the published scale.
23. Hijri check Dec 6 2026: dar_alifta_verified.json (1448/5 starts 2026-10-12, 1448/6 starts 2026-11-11) equals the
    backend registry rows stated by the parent. Backend has no month 7 row. Both sides stop for 10 Dec onward until
    Rajab is announced. Nothing to change.

24. Client hardening (Dec 6 2026): base URL and key file come from env (OBIT_API_BASE, OBIT_KEY_FILE, OBIT_WORK,
    OBIT_EXECUTOR_ID) or client_config.json, defaulting to production. `dryrun SID gender name title date` runs
    list, claim, source, render, status, finish (outputs, thumbnails, result), status, renew with every request and
    response logged verbatim (Authorization redacted), no retries, stopping at the first failure with the server's
    body. Claim response is written (fsync, atomic) before anything else; list_job.json keeps the exact claim body so
    `reclaim` can replay it; `resume` shows the lease state. Exercised only against mock_backend.py (written from the
    relayed contract), not the real backend. A claim.json also needs a copy in Drive right after claim (workspace
    cannot upload; do it from the tools box in the same wake).

25. Real cases render only from claim.job.fields (Dec 6 2026): imageName is drawn verbatim, dateText is drawn verbatim,
    gender must be exactly 'male' or 'female'. A missing/empty/unrecognised field, an imageName that lacks a name unit
    of fullName (multiset check), a dateText without verifiedHijriText, or a dateText that disagrees with the local
    date check stops the case naming the field. `dryrun SID` takes only the submission id. A failed post writes
    POST_FAILED (server error, case id, lease state) into decision.json and prints REPORT_PARENT_NOW; the executor
    must report it to the parent in the same turn. ASSUMPTION NOT CHECKED AGAINST THE REAL BACKEND: that imageName
    already contains the title and the " / " separator as drawn on the plate.

## 26-33. Claim job, calendar shapes, dates (Dec 6 2026, contract closed with the backend via the parent)
26. The claim `job` is built by the renderer, never copied from the list entry. Keys exactly:
    caseId(null), baseVersion(null), fields{fullName, imageName, gregIso, gender}, source, requiredVariants, calendar.
    No jobDigest inside it. The response adds operationId, leaseGeneration, fence, jobDigest; leaseToken rides in the
    envelope. Claim checks only fullName, gregIso and gender against the server policy.
27. fullName = list fields.name after the policy; gregIso = list fields.deathDate after the policy (Cairo civil time,
    a defaulted date is recorded in assumptions); gender = the Arabic string as sent. imageName = the plate's line
    with the title ("المرحوم المعلم / عيد إبراهيم عيد السماليهي"). dateText and verifiedHijriText are computed by
    the renderer and travel only in result.visibleFields.
28. job.calendar (non-annual) = {coverage:["2024-07-07","2026-12-09"], quality:"H"|"S", source:"https://darelhilal.com/News/3340740.aspx",
    status:"verified", verifiedHijriText:"<day> <month> <year>"} — Hijri only, Latin digits, no "هـ".
    result.calendarStatus = {state:"verified_table_lookup", day, month, year, monthName, quality, sourceUrl, coverage,
    civilTimezone:"Africa/Cairo", sunsetApplied:false}, quality/source/coverage identical to job.calendar.
29. The plate's date line keeps the published design's tight format (Arabic-Indic digits, "م"/"هـ"); it is not the
    same string as verifiedHijriText. dateText must stay <= 160 chars.
30. Photos: entry.photos[0] {n, sha256, bytes, mime} -> claim source {privateLocalPath, sha256, bytes, role:"portrait"},
    then POST /internal/intake-render/source {previewId, leaseToken, leaseGeneration, photoIndex:n} returns the bytes.
    The claim never reads the path; only the regex is checked, so the job dir must be named [A-Za-z0-9_-]{1,80}
    directly under /downloads/intake-render-work (staging uses the prefix staging-).
31. A defaulted death date (assumption defaulted_to_submission_day) is never corrected by us: the claim refuses any
    other gregIso. Instead decision.json gets DATE_CONFLICT with the rendered date and every date written in the
    announcement text (Gregorian, Hijri or numeric), separately from ASSUMPTIONS_WARNING, and it is reported.
32. quality "H" vs "S" per case is not documented; default H (OBIT_CAL_QUALITY overrides). sunsetApplied is always
    false until a rule is given. Open with the parent.
33. Memorials: job.calendar and result.calendarStatus may be null/not_applicable; visibleFields keeps the six keys.
34. A preview that has had a /result posted cannot be re-uploaded. A replay claim returns the same previewId with
    replayed:true and the same fence, and then PUT /outputs answers 409 {"error":"stale_preview_fence"} while
    /status still says rendered_preview. Re-rendering a case therefore needs a fresh submission (or the /rerender
    contract, not yet supplied). Proven on staging, submission b4ea0d9d, Dec 6 2026.
35. Date line, measured off the published reference: drawn "الاثنين-٣٠ نوفمبر ٢٠٢٦ م-٢٠ جمادى الآخرة ١٤٤٨ هـ"
    (space before م and هـ, dashes tight) at date size 40; recorded dateText is the spaced production string.
    Ink rows: reference 1123-1165, ours 1123-1166; name top 1044 vs 1043. sunsetApplied is always false and the
    backend rejects anything else. quality is "H" (Dar al-Hilal source), fixed.
