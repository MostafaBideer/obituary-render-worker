# تشغيل المشغّل الدائم — خطوات التنفيذ

كل خطوة تحتاج موافقة درش قبل ما تتنفّذ على الحي (طلب المالك: staging الأول، وبعدين بلاغ قبل أي تغيير حي).

## ١) الريبو (مرة واحدة)
1. توكن GitHub كلاسيكي بصلاحية `repo` + `workflow` (لإنشاء الريبو ودفع ملف الـworkflow).
2. `POST /user/repos` باسم `obituary-render-worker`، `private: true`.
3. `git push` للمجلد ده (الـpipeline زي ما هو، من غير أي مفاتيح).
4. سر الريبو `INTAKE_RENDER_KEY` = مفتاح الإنتاج (Sealed box عبر `PUT /repos/{owner}/{repo}/actions/secrets/INTAKE_RENDER_KEY`).

## ٢) قاعدة بيانات الإنتاج (بعد موافقة)
1. `sql/recover.sql` — جدول الأرشيف + `render_recover()` + `render_flag_exhausted()` + `render_watchdog()`.
2. `sql/dispatch.sql` — `render_tick()` اللي بيشغّل الـworkflow لما يكون فيه شغل.
3. الأسرار: `vault.create_secret(token,'render_dispatch_token')`، `vault.create_secret('MostafaBideer/obituary-render-worker','render_dispatch_repo')`.
4. الكرون: `select cron.schedule('obituary-render-tick','* * * * *','select public.render_tick()');`

## ٣) التحقق بعد التشغيل
- `select * from render_dispatch_log order by id desc limit 5;` — كل دقيقة شغل فيها حالة.
- GitHub → Actions: تشغيل بـ`CYCLE ok` أو `CYCLE no_work`.
- حالة حقيقية: تظهر `rendered_preview` في `intake_preview_jobs` وبتوصل للتطبيق.

## ٤) الرجوع (rollback)
- `select cron.unschedule('obituary-render-tick');` — يقف كل حاجة فورًا.
- الجداول والدوال بتفضل موجودة ومش مؤثرة لو الكرون وقف.

## حدود معروفة
- الحالة اللي بتوقف عند بوابة (اسم/تاريخ/تغطية) بتتعاد لحد ٣ محاولات وبعدها بتتعلّم `render_retry_exhausted` وتظهر لدرش. السبب الأصلي للبوابة موجود في سجل تشغيل GitHub، مش في التطبيق — لأن السيرفر مالوش راوت لتسجيل سبب فشل من المشغّل. لو درش عايز السبب يظهر في التطبيق، ده تغيير في دالة السيرفر (api) ومحتاج موافقته.
- لو GitHub وقع، الحالات بتستنى؛ الرقابة بتعيد المحاولة كل دقيقة وبتنبّه لو الشغل مستني أكتر من ٢٠ دقيقة.
