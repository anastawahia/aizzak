<div dir="rtl">

# حالة الميزة: WireTwin، وكيل فهرسة المخططات الكهربائية المتجهية وتحليل الأعطال

- **المعرّف:** `electrical-drawings`
- **المشروع/المستودعات:** `/home/AIZZAK` (المنصة فقط؛ لا مستودع واجهة أمامية)
- **الوثائق:** [المتطلبات](docs/requirements.md) 0.21، و[HLD](docs/hld.md) 0.21، و[LLD لـINC‑2](docs/lld-inc-2.md) 0.5
- **الزيادة الجارية:** INC‑2. دُمج منها `PR‑A` و`PR‑B`، والجاري `PR‑B2`، والباقي `PR‑C` إلى `PR‑I` (LLD §6.1)
- **آخر تحديث:** 2026-12-23

**قاعدة هذا الملف:** فيه الدورة الجارية والمتابعات المفتوحة وفهرس الدورات المغلقة، ولا شيء غيرها.

1. خانة «ملاحظات» سطر أو سطران مع رابط التقرير. التفاصيل في `review.md` و`test-plan.md` و`acceptance.md`.
2. بعد دمج الـPR تنتقل دورته كاملة (الجدول، والإعادات، والقرارات) إلى `inc-<n>/log.md`، ويبقى منها سطر في «الدورات المغلقة».
3. ما بقي مفتوحاً منها يدخل «المتابعات المفتوحة»، ويُحذف منها حين يُغلق.

## الدورة الجارية

**دورة INC‑2 `PR‑B2` (عزل كل صفحة، وS‑16):**

- **دورة INC‑2 `PR‑B2` (قرار بشري، 2026-12-22):** «ابدأ المرحلة التالية». تصميم قصير ثم بناء. الفرع `feat/electrical-drawings-inc-2-b2` من `master` = `d05a628`. وثائق الدورة في `inc-2/pr-b2/`. المراحل 1ف.. أدناه.

| # | المرحلة | الوكيل | الحالة | المخرج | ملاحظات |
|---|---|---|---|---|---|
| 1ف | التحليل | business-analyst | ⏭ | `docs/lld-inc-2.md` 0.3 §5.1 و§6.1 | النطاق والمعايير (`INC2‑AC‑6`، وبند العضوية في `INC2‑AC‑3`) مكتوبة |
| 2ف | بوابة ① النطاق | بشري | ✅ | | 2026-12-22: «ابدأ المرحلة التالية». والنطاق قرارا المالك في 2026-12-21 |
| 3ف | UX | ux-designer | ⏭ | | خلفية فقط |
| 4ف | التصميم | software-architect | ✅ | `inc-2/pr-b2/design.md`، و`docs/lld-inc-2.md` 0.4 | 2026-12-22، نحو 26 دقيقة و338 ألف رمز. لا ⚠️ ولا تغيير في `src/`. الحدود والأحكام الجديدة في `design.md`، وراجعه المنسّق |
| 5ف | الفروع | المنسّق | ✅ | `feat/electrical-drawings-inc-2-b2` | من `master` = `d05a628`، ودُمج فيه `master` = `6e5239b` في 2026-12-23. و`phases-summary.html` أُودع في `a8ce18c` بموافقة المالك |
| 6ف | البيانات | data-engineer | ⏭ | | لا تغيير في قاعدة البيانات |
| 7ف | البناء | backend-developer | ✅ | `b0753d2`، `9d07672` | 2026-12-23. صفوف 1..12 من [`design.md`](inc-2/pr-b2/design.md) §2، والطرق الخمس عشرة تُسقط صفحتها وحدها. البوابات 1..5 خضراء عند المطوّر |
| 7ف‑2 | البناء: موارد الحاوية (S‑9، جزء O5) | devops-engineer | ✅ | `d5aaaf3` | 2026-12-23. الصفان 13 و14 من [`design.md`](inc-2/pr-b2/design.md) §2، والذاكرة مكتوبة `3g` لا `3072m` (القيمة نفسها). البوابات الست خضراء |
| 8ف | الجودة | qa-engineer | ✅ PASS | [`test-plan.md`](inc-2/pr-b2/test-plan.md)، `545de1f`، `8e1295c` | 2026-12-23، بعد الإعادة 1. المعياران متحققان، والبوابات الست خضراء. بقي QA‑B2‑4 (طفيف)، وQA‑B2‑5 (قائم قبل الـPR، في المتابعات) |
| 9ف | مراجعة الشيفرة ‖ الأمن | code-reviewer ‖ security-reviewer | 🔴 FAIL ‖ ✅ PASS بشروط | [`review.md`](inc-2/pr-b2/review.md)، [`security-review.md`](inc-2/pr-b2/security-review.md) | 2026-12-23. الحاجبة #1: `exact` خاطئ بأربع طرق (= S‑22)، فـS‑16 ما زالت مفتوحة. وS‑21 إلى S‑24 تُغلق قبل `PR‑E`. الإعادة 1 جارية |
| 10ف | القبول | product-owner | ⏸ | `inc-2/pr-b2/acceptance.md` | |
| 11ف | بوابة ② الدمج | بشري | ⏸ | | |
| 12ف | النشر إلى staging | devops-engineer | ⏭ | | لا هدف staging (CLAUDE.md) |
| 13ف | بوابة ③ الإنتاج | بشري | ⏭ | | الموجة 8 مؤجّلة |
| 14ف | المراجعة بعد التسليم | المنسّق | ⏸ | `retro.md` | |

الرموز: ✅ تم · 🟡 جارٍ · 🔴 فشل/محجوب · ⏸ لم يبدأ · ⏭ تُخطّي (مع السبب)

## دورات الإعادة

للدورة الجارية وحدها.

| المرحلة | الدورة | السبب | النتيجة |
|---|---|---|---|
| الجودة | 1 | `exact` خاطئ بطريقين: موارد موروثة (QA‑B2‑1)، ونمط مبلّط يُختار بـ`sc` (QA‑B2‑2). و`/Rotate` مع `/UserUnit` يزيح الهندسة أو يُسقطها (QA‑B2‑3) | أُصلحت الثلاثة في `65bbdda`، والقاعدة في [`design.md`](inc-2/pr-b2/design.md) §3.6. ✅ الجودة PASS |
| المراجعة | 1 | #1 حاجبة (= S‑22): المسح يقلّد بحث MuPDF عن الأسماء والموارد والخطوط، فيختلف عنه. و#2 (= S‑23) قارئ يبقى بعد إغلاق أنبوبه، وS‑21 وS‑24 | دورة حياة الابن أُصلحت في `01352e5` (S‑23، وS‑24، وS‑25، والجزء السهل من S‑21). وأُعيد تصميم العزو: العضوية من مفسّر MuPDF ([`design.md`](inc-2/pr-b2/design.md) §3.6). 🟡 بناؤه جارٍ |

## قرارات وتصعيدات

للدورة الجارية وحدها. القرارات السابقة في سجل كل زيادة.

- 2026-12-21 (قرارا المالك، من دورة `PR‑B`): `PR‑B2` شرط لـ`PR‑E`، وS‑16 يُصلح فيه بنداً مستقلاً باختبار لكل حالة. التفاصيل في [سجل INC‑2](inc-2/log.md).
- 2026-12-22 (المنسّق، من التصميم): `INC2‑Q‑6` (لا تفريغ ذاكرة) قُدّم من `PR‑C` إلى `PR‑B2`، وموارد الحاوية ضمن `INC2‑Q‑2` (أ). لا قرار جديد على المالك.
- 2026-12-22 (قرار المالك): إيداع `phases-summary.html` في فرع `PR‑B2`.
- 2026-12-23 (المنسّق): QA‑B2‑3 عيب قائم من `PR‑B`، ويُصلح في `PR‑B2` لأن فقد الهندسة صامت ولا أحد ينادي `extract` بعد.
- 2026-12-23 (المنسّق، بعد المراجعتين): لا سدّ لطرق #1 واحدة واحدة، بل تغيير بنية العزو في `design.md` §3.6 قبل الشيفرة. والجزء السهل من S‑21 (الخادم غير قابل للتفريغ، و`RLIMIT_NPROC`) يدخل الجولة نفسها.

## المتابعات المفتوحة

جُمعت من السجلات في 2026-12-22. ما في خطة INC‑2 أصلاً (LLD §1.3) لا يُكرَّر هنا.

**في INC‑2:**

| متى | البند | المصدر |
|---|---|---|
| `PR‑B2` | #21 و#22 و#23، وS‑17 إلى S‑20، وS‑8، وQA‑B‑10، وS‑16 بنداً مستقلاً | LLD §6.1، و[سجل INC‑2](inc-2/log.md) |
| مع أول ما يُدمج من `PR‑B2` و`PR‑C`، وقبل `PR‑E` | S‑9: موارد حاوية `ele-parse` لابنين معاً (O5) | LLD §6.1 |
| قبل `PR‑E`، بإصلاح مستقل | QA‑B2‑5: `inspect.py:203` يقيس مساحة الصور على الصفحة المدوّرة بصندوق غير مدوّر، فقد لا تُصنَّف صفحة ممسوحة مستطيلة `raster`. قائم على `master` وفي المسار المستعمل (`pages`) | [`test-plan.md`](inc-2/pr-b2/test-plan.md) §6 |
| `PR‑E`، O6 | **المالك:** `medium` و`small` لا يسعان ابنين للاستخراج. التوصية: رفع `medium` إلى 2.0 و3072m، وإعلان `small` غير مدعوم للرسومات | `inc-2/pr-b2/design.md` §7 |
| `PR‑E` | ميزانية زمن لكل وثيقة: صفحة عدائية تحجز خانة حتى 25 ث | `inc-2/pr-b2/design.md` §7 |
| `G2` | نسبة الصفحات التي تفقد `exact` على العيّنات الحقيقية (`stats.unattributed`) | `inc-2/pr-b2/design.md` §3.6 |
| قبل دمج `PR‑C` | **المالك:** بوابة `G1`، مراجعة تراخيص ONNX Runtime وOpenCV | LLD §6.2 |
| `PR‑D` و`PR‑E` | S‑4 من `PR‑A`: `workspace_id` في مفتاح المعرّفات الحتمية، ولا تُعامَل إذناً | `inc-2/pr-a/acceptance.md` |
| `PR‑E` | كل `truncated` غير فارغ وكل `failed` إلى `needs_review`، وS‑11 | [سجل INC‑2](inc-2/log.md) |
| قبل `G2` | **المالك:** مراجعة وسم 14 صفحة أخرى على الأقل ونص 200 سطر (`H3`) | LLD §2.4 |
| `G2`، قبل `PR‑F` | **المالك:** قبول قياس `F1‑MS‑1`. ويُعاد فيه قياس حدّ العناصر وميزانية النص على العيّنات الحقيقية | LLD §6.2 |
| قبل `PR‑H` | **المالك:** QA‑B‑6 (ج)، السطر العربي أو العبري الخالص يُعكس | `inc-2/pr-b/test-plan.md` |
| `PR‑H` | S‑2 وS‑3 وS‑5 من `PR‑A`: المحارف الخفية وأرقام النصوص الأخرى في `read_quantity` قبل تخزين الكميات | `inc-2/pr-a/security-review.md` |
| تحديث الـLLD | تسجيل انحرافات `PR‑A` (البند 8)، ومنها `PH` واتساع نمط الدقة | `inc-2/pr-a/acceptance.md` |

**قرارات للمالك بلا موعد:**

| البند | المصدر |
|---|---|
| بناء صورة `ele-parse` من `master`: لم تُبنَ بعد `PR‑B`، ولا أحد ينادي العمليتين الجديدتين اليوم | [سجل INC‑2](inc-2/log.md) |
| الجسر المنقوط `-X1.1~2` لا يُقرأ | `inc-2/pr-a/acceptance.md` |
| ترقية `pypdfium2` من 5.14.0، و`pymupdf` إلى 2.x: كلٌّ منهما يحتاج مراجعة تراخيص | [سجل INC‑1](inc-1/log.md)، و[سجل INC‑0](inc-0/log.md) |
| SR‑14: أي عضو له `files:write` يُتمّ ملف PUT الواحد لغيره | `inc-0/acceptance.md` |
| ترقية `torch` في صورة التضمين (`INC0‑F‑16`) | `docs/lld-inc-0.md` §7.4 |

**قبل مرحلة لاحقة:**

| متى | البند | المصدر |
|---|---|---|
| ⏰ قبل 2027-01-31 | حذف استثناء `CVE-2026-137940` في `pillow` حين يصدر الإصلاح، وإلا فشل `supply-chain` بعد هذا التاريخ | LLD §7.1 (`INC2‑Q‑7`) |
| عيّنات أوسع | أربع مجموعات على الأقل من موردين مختلفين (SRS §8.3). ينتظرها قياس M‑32، والعتبات والقبول الآلي (`INC1‑R‑15`، `INC1‑R‑16`)، وإرخاء قاعدة الخطية (#8 من `PR‑A`) | [سجل INC‑1](inc-1/log.md) |
| قبل تفعيل ملف `electrical` في Compose | قرار دفتر الموارد عند `large` | [سجل INC‑1](inc-1/log.md) |
| قبل أول نشر على خادم | `INC1‑R‑19` (صورة `app`)، و`INC1‑R‑20` (PyMuPDF بلا عزل في `worker-knowledge`)، وث‑1 (`embedding`)، وبقية C‑12، وPD‑5 إلى PD‑7 | `docs/lld-inc-1.md` §7.3، و`inc-1/pr-d/security-review.md` |
| قبل الإنتاج | `INC1‑R‑17` وC‑13 (عزل أقوى بين المستأجرين في `ele-parse`)، وC‑6 (التقاسم العادل للطابور) | `docs/lld-inc-1.md` §7.3 |
| ⏰ قبل الإنتاج أو الإتاحة عبر الشبكة | **المالك:** ترخيص المنصة، AGPL-3.0 أو استبدال المكتبات المرخصة بها (DEC‑10، SRS D-24) | [سجل INC‑0](inc-0/log.md) |
| قبل INC‑8P | **المالك:** ترقية نموذج التضمين (بقية DEC‑07) | `docs/hld.md` §18.3 |

**خارج WireTwin (المنصة والمساعد الذكي):**

| البند | المصدر |
|---|---|
| SR‑3 (إلغاء الرفع المجزأ عند الحذف ومدة الكنس)، وSR‑7 (تثبيت إجراءات CI ببصمة)، وSR‑11 (تنبيهات ثغرات في `.venv` المحلية) | `inc-0/security-review.md` |
| S‑3 من `PR‑A` لـINC‑1 (فئات يونيكود في `name`)، ومثيل QA‑3 في `files`، وQA‑6 (معرّف ليس UUID يعطي 500) | `inc-1/pr-a/security-review.md`، و`inc-1/pr-c/test-plan.md` |
| متطلبات المساعد الذكي: استدعاء WireTwin (DEC‑11، `PLT‑25`)، وخطة «المساعد وحده متاح للمستخدمين» (DEC‑17) | [سجل INC‑0](inc-0/log.md) |

## الدورات المغلقة

التاريخ تاريخ الدمج على GitHub (UTC).

| الدورة | الـPR | الدمج | السجل |
|---|---|---|---|
| HLD، وLLD لـINC‑0 | ضمن [26](https://github.com/anastawahia/aizzak/pull/26) | 2026-10-30 | [INC‑0](inc-0/log.md) |
| بناء INC‑0 | [26](https://github.com/anastawahia/aizzak/pull/26)، والإغلاق [27](https://github.com/anastawahia/aizzak/pull/27) | 2026-10-30 `2728b9c` | [INC‑0](inc-0/log.md) |
| LLD لـINC‑1 | [28](https://github.com/anastawahia/aizzak/pull/28) | 2026-10-31 `4bc6417` | [INC‑1](inc-1/log.md) |
| INC‑1 `PR‑A`: وسوم الملف | [29](https://github.com/anastawahia/aizzak/pull/29) | 2026-11-01 `0d5216f` | [INC‑1](inc-1/log.md) |
| INC‑1 `PR‑B`: النواة `shared` | [30](https://github.com/anastawahia/aizzak/pull/30) | 2026-11-02 `dc4289f` | [INC‑1](inc-1/log.md) |
| INC‑1 `PR‑C`: قلب WireTwin | [31](https://github.com/anastawahia/aizzak/pull/31) | 2026-11-03 `f963ca6` | [INC‑1](inc-1/log.md) |
| INC‑1 `PR‑D`: سلسلة التوريد | [32](https://github.com/anastawahia/aizzak/pull/32) | 2026-11-06 `677f509` | [INC‑1](inc-1/log.md) |
| P1 (توصيف العيّنات)، وF0 (إصلاح `ele-parse`) | [33](https://github.com/anastawahia/aizzak/pull/33)، والإغلاق [34](https://github.com/anastawahia/aizzak/pull/34) و[35](https://github.com/anastawahia/aizzak/pull/35) | 2026-11-07 `e78bb0a` | [INC‑1](inc-1/log.md) |
| F1: قرار استرجاع النص | [36](https://github.com/anastawahia/aizzak/pull/36) | 2026-11-08 `ab4da7f` | [INC‑1](inc-1/log.md) |
| F2: قرارات KKS وANSI | [37](https://github.com/anastawahia/aizzak/pull/37) | 2026-11-09 `de82b80` | [INC‑1](inc-1/log.md) |
| F2: بناء البند 1 | [38](https://github.com/anastawahia/aizzak/pull/38) | 2026-11-09 `ee953da` | [INC‑1](inc-1/log.md) |
| F3: القياسات 1 إلى 3 والفجوات | [44](https://github.com/anastawahia/aizzak/pull/44)، و[45](https://github.com/anastawahia/aizzak/pull/45)، و[46](https://github.com/anastawahia/aizzak/pull/46) | 2026-11-18 `8629341` | [INC‑1](inc-1/log.md) |
| F3: تصميم قواعد المعرّفات | [47](https://github.com/anastawahia/aizzak/pull/47) | 2026-11-18 `281a227` | [INC‑1](inc-1/log.md) |
| F3: بناء قواعد المعرّفات | [48](https://github.com/anastawahia/aizzak/pull/48)، والإغلاق [49](https://github.com/anastawahia/aizzak/pull/49) | 2026-11-21 `4ef26b1` | [INC‑1](inc-1/log.md) |
| LLD لـINC‑2 | [50](https://github.com/anastawahia/aizzak/pull/50) | 2026-11-25 `919cbd1` | [INC‑2](inc-2/log.md) |
| INC‑2 `PR‑A`: توسيع `shared` والقارئ المتسامح | [51](https://github.com/anastawahia/aizzak/pull/51)، والإغلاق [52](https://github.com/anastawahia/aizzak/pull/52) و[53](https://github.com/anastawahia/aizzak/pull/53) | 2026-12-05 `61a8fa4` | [INC‑2](inc-2/log.md) |
| INC‑2 `PR‑B`: الاستخراج المتجهي والتصيير | [54](https://github.com/anastawahia/aizzak/pull/54)، والإغلاق [55](https://github.com/anastawahia/aizzak/pull/55) | 2026-12-21 `de8fe64` | [INC‑2](inc-2/log.md) |

المراجعات بعد التسليم في [`retro.md`](retro.md).

</div>
