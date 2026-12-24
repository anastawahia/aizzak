<div dir="rtl">

# حالة الميزة: WireTwin، وكيل فهرسة المخططات الكهربائية المتجهية وتحليل الأعطال

- **المعرّف:** `electrical-drawings`
- **المشروع/المستودعات:** `/home/AIZZAK` (المنصة فقط؛ لا مستودع واجهة أمامية)
- **الوثائق:** [المتطلبات](docs/requirements.md) 0.21، و[HLD](docs/hld.md) 0.21، و[LLD لـINC‑2](docs/lld-inc-2.md) 0.6
- **الزيادة الجارية:** INC‑2. دُمج منها `PR‑A` و`PR‑B` و`PR‑B2`، والجاري `PR‑B3` (قفل الابن)، والباقي `PR‑C` إلى `PR‑I` (LLD §6.1)
- **آخر تحديث:** 2026-12-24

**قاعدة هذا الملف:** فيه الدورة الجارية والمتابعات المفتوحة وفهرس الدورات المغلقة، ولا شيء غيرها.

1. خانة «ملاحظات» سطر أو سطران مع رابط التقرير. التفاصيل في `review.md` و`test-plan.md` و`acceptance.md`.
2. بعد دمج الـPR تنتقل دورته كاملة (الجدول، والإعادات، والقرارات) إلى `inc-<n>/log.md`، ويبقى منها سطر في «الدورات المغلقة».
3. ما بقي مفتوحاً منها يدخل «المتابعات المفتوحة»، ويُحذف منها حين يُغلق.

## الدورة الجارية

**دورة INC‑2 `PR‑B3`: قفل ابن `ele-parse`** (أمر المالك 2026-12-24: «ابنِ القفل داخل العملية في PR صغير قبل PR-C»). الفرع `feat/electrical-drawings-inc-2-b3` من `master` = `1ac9777`، ووثائق الدورة في `inc-2/pr-b3/`. وبعد دمجها يبدأ `PR‑C` (قراءة النص المرسوم خطوطاً)، وقد أمر المالك ببدئه في اليوم نفسه.

| # | المرحلة | الوكيل | الحالة | المخرج | ملاحظات |
|---|---|---|---|---|---|
| 1 | التحليل | business-analyst | ⏭ | `inc-2/pr-b2/design.md` §7.1 | المشكلة والخيار المختار مكتوبان |
| 2 | بوابة ① النطاق | بشري | ✅ | | 2026-12-24: الخيار (أ) في PR مستقل |
| 3 | UX | ux-designer | ⏭ | | خلفية فقط |
| 4 | التصميم | software-architect | ✅ | `inc-2/pr-b3/design.md`، و`docs/lld-inc-2.md` 0.6 | 2026-12-24، نحو 13 دقيقة و230 ألف رمز. لا ⚠️. جُرّب القفل في حاوية ومع خيوط ONNX. و`aarch64` لم يُشغَّل |
| 5 | الفروع | المنسّق | ✅ | `feat/electrical-drawings-inc-2-b3` | الشجرة نظيفة، و`master` = `origin/master` |
| 6 | البيانات | data-engineer | ⏭ | | لا تغيير في قاعدة البيانات |
| 7 | البناء | backend-developer، ثم devops-engineer | ✅ | `9f6a5be`، `076ac87`، `bba09e2`، `e559563` | 2026-12-24: نحو 23 و37 دقيقة، و338 ألف رمز. البوابات خضراء (11,615). و25 اختبار حاوية نجحت على `aizzak/ele-parse:b3-trial` |
| 8 | الجودة | qa-engineer | ✅ PASS | `inc-2/pr-b3/test-plan.md`، `b0d50f6` | 2026-12-24: كل معيار له اختبار ناجح. والناتج مطابق مع القفل وبدونه على 34 ملفاً. خللان صغيران غير حاجبين: QA‑B3‑1 (من هذا الـPR)، وQA‑B3‑2 (قديم في `master`) |
| 9 | مراجعة الشيفرة ‖ الأمن | code-reviewer ‖ security-reviewer | ✅ PASS ‖ ✅ PASS | `inc-2/pr-b3/review.md`، `security-review.md` | 2026-12-24: لا حاجب. CR‑1..4 وCR‑6 تُصلح في الإعادة 1. وS‑21 قابلة للإغلاق عند الدمج |
| 10 | القبول | product-owner | ✅ مقبول | `inc-2/pr-b3/acceptance.md` | 2026-12-24: المعايير الـ13 متحققة. وأُصلحت ملاحظات الوثائق PO‑1..4. ويلزم CI خضراء قبل الدمج |
| 11 | بوابة ② الدمج | بشري | 🟡 | | |
| 12 | النشر إلى staging | devops-engineer | ⏭ | | لا هدف staging (CLAUDE.md) |
| 13 | بوابة ③ الإنتاج | بشري | ⏭ | | الموجة 8 مؤجّلة |
| 14 | المراجعة بعد التسليم | المنسّق | ⏸ | `retro.md` | |

الرموز: ✅ تم · 🟡 جارٍ · 🔴 فشل/محجوب · ⏸ لم يبدأ · ⏭ تُخطّي (مع السبب)

## دورات الإعادة

للدورة الجارية وحدها.

| المرحلة | الدورة | السبب | النتيجة |
|---|---|---|---|
| المراجعة | 1 | CR‑2 = QA‑B3‑1 (`422` دائم لملف استُبدل)، وCR‑1 (الوثائق تسبق قرار المالك)، وCR‑3 (سبب الخروج 78)، وCR‑4 وCR‑6 (اختباران) | أُصلحت في `a184a07` و`f353747` و`f2bc6b3`، والبوابات خضراء (11,683)، والحاوية 25 على `b3-trial2`. إعادة الفحص ✅ PASS من الجودة (11,694) ومراجعة الشيفرة، ولا تلزم إعادة للأمن |

## قرارات وتصعيدات

للدورة الجارية وحدها. القرارات السابقة في سجل كل زيادة.

- **`INC2‑Q‑8` (المالك، 2026-12-24): الخيار (أ)،** seccomp وLandlock داخل الابن، في PR صغير مستقل قبل `PR‑C`. وإن لم تدعم النواة Landlock فالخدمة لا تبدأ.
- **⏳ يُعرض على المالك عند البوابة ②:** إغلاق شرط «قتل كل عملية باقية بعد كل طفل» من `INC1‑R‑17` (C‑13)، لأن القفل يمنع إنشاء العملية أصلاً. وشرط العزل الأقوى قبل الإنتاج، والتزامن 1 والنسخة الواحدة، تبقى كلها.

## المتابعات المفتوحة

جُمعت من السجلات في 2026-12-22. ما في خطة INC‑2 أصلاً (LLD §1.3) لا يُكرَّر هنا.

**في INC‑2:**

| متى | البند | المصدر |
|---|---|---|
| `PR‑B3` (الجارية)، وشرط قبل `PR‑E` | قفل الابن (S‑21). حُسم `INC2‑Q‑8` بالخيار (أ). **ويلزم قبل تفعيل ملف `electrical` لأكثر من مستأجر** | [`design.md`](inc-2/pr-b2/design.md) §7.1 |
| عند تحديث الصور على أي بيئة | **devops-engineer:** تُحدَّث صورة `ele-parse` قبل `app` أو معها، ويُتحقق أن `/health` يعطي 2.2.0 (بعد دمج `PR‑B3`). وإلا خُزّنت نسب خاطئة موسومة 1.4.0 | [`review.md`](inc-2/fix-qa-b2-5/review.md) |
| بعد تحديث الصور | **المالك:** الملفات المفحوصة قبل إصلاح QA‑B2‑5 تبقى بنسبتها القديمة. تُعدّ الصفحات المتأثرة (90 و270 وفيها صور)، ثم يقرر إعادة معالجتها | [`review.md`](inc-2/fix-qa-b2-5/review.md) |
| `PR‑C` | **backend-developer:** S‑30، أربعة شروط على الخيوط (`TSYNC` = 0، ومنع `seccomp` بعد المرشّح الثاني، وفحص البدء مع الخيوط، وخيط واحد عند القفل). ومعها CR‑5: نقل أدوات الاختبار المشتركة إلى `support_*` | [`design.md`](inc-2/pr-b3/design.md) §3.5 و§7.2 |
| `PR‑E` | **backend-developer:** S‑29 (منخفضة): سقف جواب لكل عملية. جواب `summary` كاذب بـ16 MiB يرفع ذاكرة الأب إلى 459 MiB، واثنان معاً 845 MiB والهامش 512 | [`security-review.md`](inc-2/pr-b3/security-review.md) |
| `PR‑E` | **backend-developer:** بقايا هوية الملف، كلها اختيارية: CR‑7 (`bad_range` في `extract` بلا مقارنة)، وCR‑8 (ملف حُذف قبل القراءة)، وQA‑B3‑3 (`inspect` و`render` من سطر الأوامر). ومعها CR‑9 (نقص ذاكرة مؤقت يُوصف بأن المضيف لا يقفل) | [`review.md`](inc-2/pr-b3/review.md)، و[`test-plan.md`](inc-2/pr-b3/test-plan.md) |
| `PR‑E` | **backend-developer:** QA‑B3‑2 (قديم): `pages` تعطي 500 لصفحة قاموس خطها مكتوب مباشرة في `/Resources` | [`test-plan.md`](inc-2/pr-b3/test-plan.md) |
| قبل أي نشر على `aarch64` | **devops-engineer:** تشغيل AC‑B3‑13 على جهاز حقيقي، فالقفل لم يُشغَّل على هذه المعمارية | [`acceptance.md`](inc-2/pr-b3/acceptance.md) |
| بعد قرار المالك في C‑13 | **المنسّق:** تحديث `INC1‑R‑17` في `docs/lld-inc-1.md`، ومعه `08-local-runbook.md` §4.29 و`deploy-server.md` البند 8 و`alerts.md` | [`acceptance.md`](inc-2/pr-b3/acceptance.md) |
| كل رفع لصورة الأساس أو PyMuPDF | **devops-engineer:** إعادة AC‑B3‑13 (اختبار الحاوية)، لأنه لا يعمل في CI | [`security-review.md`](inc-2/pr-b3/security-review.md) |
| `PR‑E` | **backend-developer:** S‑28 (منخفضة): قيمة `/Rotate` ضخمة تكلّف نحو 3 ث لكل صفحة. تُفحص القيمة الخام وتُرفض قبل أي قراءة | [`security-review.md`](inc-2/fix-qa-b2-5/security-review.md) |
| `PR‑E`، O6 | **المالك:** `medium` و`small` لا يسعان ابنين للاستخراج. التوصية: رفع `medium` إلى 2.0 و3072m، وإعلان `small` غير مدعوم للرسومات | `inc-2/pr-b2/design.md` §7 |
| `PR‑E` | **backend-developer:** S‑26: ميزانية زمن لكل وثيقة وحدّ لكل مساحة عمل، لأن صفحة عدائية تحجز خانة حتى 25 ث | [`security-review.md`](inc-2/pr-b2/security-review.md) |
| `G2` | **qa-engineer:** نسبة الصفحات التي تفقد `exact` على العيّنات الحقيقية (`stats.unattributed`). ومنها `damaged` وحدها، وسببها خطأ نحوي أو اسم مورد غائب عن الملف: إن شاعت ضُيّقت القاعدة إلى الصفحات التي فيها أقسام أو نماذج | `inc-2/pr-b2/design.md` §3.6، و[`review.md`](inc-2/pr-b2/review.md) |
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
| بناء صورة `ele-parse` من `master`: لم تُبنَ بعد `PR‑B` ولا بعد `PR‑B2`، ولا أحد ينادي العمليتين الجديدتين اليوم | [سجل INC‑2](inc-2/log.md) |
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
| INC‑2 `PR‑B2`: عزل كل صفحة، والعضوية من مفسّر MuPDF | [58](https://github.com/anastawahia/aizzak/pull/58) | 2026-12-23 `7f16875` | [INC‑2](inc-2/log.md) |
| إصلاح QA‑B2‑5: مساحة الصور على الصفحة المدوّرة | [60](https://github.com/anastawahia/aizzak/pull/60) | 2026-12-23 `3b4dea1` | [INC‑2](inc-2/log.md) |

المراجعات بعد التسليم في [`retro.md`](retro.md).

</div>
