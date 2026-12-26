<div dir="rtl">

# حالة الميزة: WireTwin، وكيل فهرسة المخططات الكهربائية المتجهية وتحليل الأعطال

- **المعرّف:** `electrical-drawings`
- **المشروع/المستودعات:** `/home/AIZZAK` (المنصة فقط؛ لا مستودع واجهة أمامية)
- **الوثائق:** [المتطلبات](docs/requirements.md) 0.23، و[HLD](docs/hld.md) 0.22، و[LLD لـINC‑2](docs/lld-inc-2.md) 0.7
- **الزيادة الجارية:** INC‑2. دُمج منها `PR‑A` و`PR‑B` و`PR‑B2` و`PR‑B3`، والجاري `PR‑C`، والباقي `PR‑D` إلى `PR‑I` (LLD §6.1)
- **آخر تحديث:** 2026-12-24

**قاعدة هذا الملف:** فيه الدورة الجارية والمتابعات المفتوحة وفهرس الدورات المغلقة، ولا شيء غيرها.

1. خانة «ملاحظات» سطر أو سطران مع رابط التقرير. التفاصيل في `review.md` و`test-plan.md` و`acceptance.md`.
2. بعد دمج الـPR تنتقل دورته كاملة (الجدول، والإعادات، والقرارات) إلى `inc-<n>/log.md`، ويبقى منها سطر في «الدورات المغلقة».
3. ما بقي مفتوحاً منها يدخل «المتابعات المفتوحة»، ويُحذف منها حين يُغلق.

## الدورة الجارية

**دورة INC‑2 `PR‑C`: قراءة النص المرسوم خطوطاً** (أمر المالك 2026-12-24: «ابدا المرحلة التالية PR-C»). الفرع `feat/electrical-drawings-inc-2-c` من `master` = `e61419e`، ووثائق الدورة في `inc-2/pr-c/`. النطاق صفوف `PR‑C` في LLD §2.1 و§2.3، و§3.1.4 و§3.1.7 و§5.5، وشروط S‑30.

| # | المرحلة | الوكيل | الحالة | المخرج | ملاحظات |
|---|---|---|---|---|---|
| 1 | التحليل | business-analyst | ⏭ | `docs/lld-inc-2.md` §5.1 | المتطلبات ومعايير القبول قائمة |
| 2 | بوابة ① النطاق | بشري | ✅ | | 2026-12-24، والـLLD مُقَرّ للبناء |
| 3 | UX | ux-designer | ⏭ | | خلفية فقط |
| 4 | التصميم | software-architect | ✅ | `inc-2/pr-c/design.md` | 2026-12-24، نحو 19 دقيقة و346 ألف رمز. حسم المالك قراريه، وطُبّقت التعديلات (LLD 0.7) |
| 5 | الفروع | المنسّق | ✅ | `feat/electrical-drawings-inc-2-c` | أول إيداع فيه إغلاق دورة `PR‑B3` |
| 6 | البيانات | data-engineer | ⏭ | | لا ترحيل في `PR‑C` |
| 7 | البناء | backend-developer، وdevops-engineer | ✅ | `32b9362`، `a5cd450`، `51e0763`، `d351086`، `4f344f1`، `1f09386`، `cc66fb0` | خطوات backend الثلاث ✅ (28 و20 و49 دقيقة)، وما ثبّتته في `design.md` §3.8 إلى §3.10. والصورة و[`notices.md`](inc-2/notices.md) ✅ `3def064` (38 دقيقة)، وفيه 7 بنود ⚠️ للمالك في `G1` |
| 8 | الجودة | qa-engineer | 🔴 | [`test-plan.md`](inc-2/pr-c/test-plan.md) | الجولة 1: FAIL (QA‑C‑1 إلى 5). الجولة 2: FAIL (QA‑C‑6 مانعة، وQA‑C‑7 تراجع). الجولة 3: FAIL (QA‑C‑9 مانعة، و10 و12 كبيرتان). الجولة 4: FAIL (QA‑C‑13 تراجع مانع، وبقية من CR‑C‑20) |
| 9 | مراجعة الشيفرة ‖ الأمن | code-reviewer ‖ security-reviewer | 🟡 | `inc-2/pr-c/review.md`، `security-review.md` | الأمن: **PASS** أربع مرات (حتى `d9c2743`)، وأُغلقت S‑30 وS‑32 وS‑33 وS‑37، وS‑38، وS‑39 منخفضة ومفتوحة ([`security-review.md`](inc-2/pr-c/security-review.md)). والشيفرة: **FAIL** أربع مرات، والمفتوحة CR‑C‑23 مانعة، وCR‑C‑24 يجب إصلاحها ([`review.md`](inc-2/pr-c/review.md)) |
| 10 | القبول | product-owner | ✅ | [`acceptance.md`](inc-2/pr-c/acceptance.md) | مقبول مع تأجيلات: 13 من 14، و`AC‑C‑4` و`INC2‑AC‑8` مؤجَّلان بقرار المالك. وتصحيحات الوثائق طُبّقت |
| 11 | بوابة `G1`: التراخيص | بشري | ✅ | [`notices.md`](inc-2/notices.md) | 2026-12-25، بالتوصيات (SRS D-39). استثناء Intel IPP وOpenSSL 1.1.1w مؤقت |
| 12 | بوابة ② الدمج | بشري | 🟡 بانتظار المالك | | |
| 13 | النشر إلى staging | devops-engineer | ⏭ | | لا هدف staging (CLAUDE.md) |
| 14 | بوابة ③ الإنتاج | بشري | ⏭ | | الموجة 8 مؤجّلة |
| 15 | المراجعة بعد التسليم | المنسّق | ⏸ | `retro.md` | |

الرموز: ✅ تم · 🟡 جارٍ · 🔴 فشل/محجوب · ⏸ لم يبدأ · ⏭ تُخطّي (مع السبب)

## دورات الإعادة

للدورة الجارية وحدها.

| الجولة | المرحلة | السبب | إلى | الحالة |
|---|---|---|---|---|
| 1 | الجودة | QA‑C‑1 إلى QA‑C‑5: نص ناقص أو مقلوب بثقة عالية. قواعد الإصلاح في [`design.md`](inc-2/pr-c/design.md) §3.11 | backend-developer | ✅ `35f9ac3`، `6a10968` (70 دقيقة) |
| 2 | المراجعة | CR‑C‑1 إلى 12، وS‑32 وS‑33. القواعد في §3.12 | backend-developer | ✅ `8364b66`، `82eda00`، `9d1bda3`، `e2d2da9` |
| 3 (الأخيرة) | الجودة والمراجعة | QA‑C‑6 و7، وCR‑C‑13 إلى 19، وS‑37. قواعد عامة في §3.13. وإن لم تنجح تُصعَّد للمالك | backend-developer | ✅ `c5004aa`، `eeeeba1`، `ad3e72b`، `3196cc5` |
| 4 (محدودة، بموافقة المالك) | الجودة والمراجعة | CR‑C‑20، وQA‑C‑9 و10 و12، وS‑38 فقط. القواعد والمعيار في §3.14 | backend-developer | 🔴 `f6e5687`، `4dbf98d`، `32694c3`، `581e17f`. الخمسة أُصلحت إلا بقية من CR‑C‑20، وسبّبت الجولة QA‑C‑13 وCR‑C‑23 وS‑39 |

## قرارات وتصعيدات

للدورة الجارية وحدها. القرارات السابقة في سجل كل زيادة.

- **C‑Q‑1 (المالك، 2026-12-24): (ب)،** لا RapidOCR ولا OpenCV في `ele-parse`؛ ONNX Runtime وNumPy وحدهما. طُبّق في LLD 0.7 وHLD 0.22.
- **C‑Q‑2 (المالك، 2026-12-24): (أ)،** تُقَرّ التراخيص المضمَّنة الأربعة في `onnxruntime` و`numpy` وحدهما (SRS D-38). وقُبلت `G1` في 2026-12-25 (SRS D-39).

- **✅ قرار المالك (2026-12-26): المضي إلى الـPR والقراءة معطلة.** يُؤجَّل `AC‑C‑4` و`INC2‑AC‑8` والبنود الخمسة (CR‑C‑23، وQA‑C‑13، وبقية CR‑C‑20، وS‑39، وCR‑C‑24) إلى ما قبل `PR‑F` **شرطاً إلزامياً**، وتُصلح مع القياس على المخططات الحقيقية في `G2`. ولا تُفعَّل القراءة (لا نموذج في الصورة) قبل إغلاقها. السبب: الجولة الرابعة سبّبت خطأين مانعين** في قاعدة الفاصل (`_separated`): سلك بين حرفين يقسم المعرّف (CR‑C‑23)، وساق حرف مملوء ومحدّد بخط Calibri تُعدّ فاصلاً (QA‑C‑13). ومعهما S‑39 وبقية CR‑C‑20 (38 من 4,500) وCR‑C‑24.
- **✅ قرار المالك (2026-12-26): جولة رابعة أخيرة محدودة** بالأخطاء الأربعة وS‑38، وأي نمط آخر لم تسببه يُسجَّل لـ`G2`. وسببها أن حدّ الجولات الثلاث استُنفد في 2026-12-25. المفتوح: CR‑C‑20، وQA‑C‑9 و10 و12، كلها نص ناقص أو زائد مقبول. القراءة معطلة أصلاً (لا نموذج في الصورة)، فلا أثر على ما يعمل.

## المتابعات المفتوحة

جُمعت من السجلات في 2026-12-22. ما في خطة INC‑2 أصلاً (LLD §1.3) لا يُكرَّر هنا.

**في INC‑2:**

| متى | البند | المصدر |
|---|---|---|
| قبل تفعيل ملف `electrical` لأكثر من مستأجر | S‑21 أُغلقت بدمج `PR‑B3`، ولا تسري في بيئة إلا بصورة `ele-parse` 2.2.0 فما فوق | [`security-review.md`](inc-2/pr-b3/security-review.md) |
| عند تحديث الصور على أي بيئة | **devops-engineer:** تُحدَّث صورة `ele-parse` قبل `app` أو معها، ويُتحقق أن `/health` يعطي 2.3.0. وإلا خُزّنت نسب خاطئة موسومة 1.4.0 | [`review.md`](inc-2/fix-qa-b2-5/review.md) |
| بعد تحديث الصور | **المالك:** الملفات المفحوصة قبل إصلاح QA‑B2‑5 تبقى بنسبتها القديمة. تُعدّ الصفحات المتأثرة (90 و270 وفيها صور)، ثم يقرر إعادة معالجتها | [`review.md`](inc-2/fix-qa-b2-5/review.md) |
| `PR‑E` | **backend-developer:** S‑29 (منخفضة): سقف جواب لكل عملية. جواب `summary` كاذب بـ16 MiB يرفع ذاكرة الأب إلى 459 MiB، واثنان معاً 845 MiB والهامش 512 | [`security-review.md`](inc-2/pr-b3/security-review.md) |
| `PR‑E` | **backend-developer:** بقايا هوية الملف، كلها اختيارية: CR‑7 (`bad_range` في `extract` بلا مقارنة)، وCR‑8 (ملف حُذف قبل القراءة)، وQA‑B3‑3 (`inspect` و`render` من سطر الأوامر). ومعها CR‑9 (نقص ذاكرة مؤقت يُوصف بأن المضيف لا يقفل) | [`review.md`](inc-2/pr-b3/review.md)، و[`test-plan.md`](inc-2/pr-b3/test-plan.md) |
| `PR‑E` | **backend-developer:** QA‑B3‑2 (قديم): `pages` تعطي 500 لصفحة قاموس خطها مكتوب مباشرة في `/Resources` | [`test-plan.md`](inc-2/pr-b3/test-plan.md) |
| قبل أي نشر على `aarch64` | **devops-engineer:** تشغيل AC‑B3‑13 على جهاز حقيقي، فالقفل لم يُشغَّل على هذه المعمارية | [`acceptance.md`](inc-2/pr-b3/acceptance.md) |
| كل رفع لصورة الأساس أو PyMuPDF أو ONNX Runtime | **devops-engineer:** إعادة AC‑B3‑13 (اختبار الحاوية)، لأنه لا يعمل في CI. ولـONNX Runtime: إعادة AC‑C‑11 وAC‑C‑13 ومراجعة إشعاراته في [`notices.md`](inc-2/notices.md) | [`security-review.md`](inc-2/pr-b3/security-review.md) |
| `PR‑E` | **backend-developer:** S‑28 (منخفضة): قيمة `/Rotate` ضخمة تكلّف نحو 3 ث لكل صفحة. تُفحص القيمة الخام وتُرفض قبل أي قراءة | [`security-review.md`](inc-2/fix-qa-b2-5/security-review.md) |
| `PR‑E`، O6 | **المالك:** `medium` و`small` لا يسعان ابنين للاستخراج. التوصية: رفع `medium` إلى 2.0 و3072m، وإعلان `small` غير مدعوم للرسومات | `inc-2/pr-b2/design.md` §7 |
| `PR‑E` | **backend-developer:** S‑26: ميزانية زمن لكل وثيقة وحدّ لكل مساحة عمل، لأن صفحة عدائية تحجز خانة حتى 25 ث | [`security-review.md`](inc-2/pr-b2/security-review.md) |
| `G2` | **qa-engineer:** نسبة الصفحات التي تفقد `exact` على العيّنات الحقيقية (`stats.unattributed`). ومنها `damaged` وحدها، وسببها خطأ نحوي أو اسم مورد غائب عن الملف: إن شاعت ضُيّقت القاعدة إلى الصفحات التي فيها أقسام أو نماذج | `inc-2/pr-b2/design.md` §3.6، و[`review.md`](inc-2/pr-b2/review.md) |
| `PR‑D` و`PR‑E` | S‑4 من `PR‑A`: `workspace_id` في مفتاح المعرّفات الحتمية، ولا تُعامَل إذناً | `inc-2/pr-a/acceptance.md` |
| `PR‑E` | كل `truncated` غير فارغ وكل `failed` إلى `needs_review`، وS‑11 | [سجل INC‑2](inc-2/log.md) |
| قبل `G2` | **المالك:** مراجعة وسم 14 صفحة أخرى على الأقل ونص 200 سطر (`H3`) | LLD §2.4 |
| `G2` | **qa-engineer:** دوائر الأطراف الصغيرة (دون 9.6 pt) الملاصقة لنص: هل تُقرأ `Q`؟ | [`design.md`](inc-2/pr-c/design.md) §3.8 |
| `G2` | **backend-developer:** أعلى رموز وبايتات نص للصفحة في `f1_ms1.py`، وتجربة صفحة واحدة عبر `docker run` أولاً | [`design.md`](inc-2/pr-c/design.md) §3.10 |
| `PR‑F` وما بعده | **backend-developer:** معرّف من سطر `doubtful` يصير `needs_review` ولا يُعتمد حقيقة | [`design.md`](inc-2/pr-c/design.md) §3.12 |
| `G2`، وشرط لـ`PR‑F` | **qa-engineer ثم المالك:** S‑35: حدّ ذاكرة ابن التعرّف. 1,280 MiB لا يكفي أسوأ صفحة عدائية (قيس 1,296)، واثنان عند 2,560 فوق سقف الحاوية | [`security-review.md`](inc-2/pr-c/security-review.md) |
| قبل `PR‑F`، **إلزامي** | **backend-developer:** إغلاق `AC‑C‑4` و`INC2‑AC‑8`: CR‑C‑23 (سلك بين حرفين)، وQA‑C‑13 (ساق حرف مملوء ومحدّد)، وبقية CR‑C‑20، وCR‑C‑24 (سبعة مخارج أمان بلا اختبار). ومنه تقسيم `lines.py` (CR‑C‑22) | [`review.md`](inc-2/pr-c/review.md)، [`test-plan.md`](inc-2/pr-c/test-plan.md) |
| `G2` | **qa-engineer:** رأس سهم ملاصق، وملامس مغلق، و`I` و`l` بضربة واحدة لم تدخل السطر (CR‑C‑25)، وسقف `unique` (CR‑C‑26)، وكلفة الشك (نحو 17٪) | [`test-plan.md`](inc-2/pr-c/test-plan.md) |
| قبل `PR‑F`، **إلزامي** | **backend-developer:** S‑39: ميزانية `_separated` تعدّ المقارنات لا النداءات (صفحة خبيثة تبلغ المهلة) | [`security-review.md`](inc-2/pr-c/security-review.md) |
| قبل `PR‑F` | **backend-developer:** S‑34: S‑26 تشمل التعرّف والمسح (صفحة عدائية تحجز خانة 45 ث، والطلب حتى 300). وعند تثبيت النموذج يُفحص أنه بلا `external_data` (S‑32) | [`security-review.md`](inc-2/pr-c/security-review.md) |
| `G2` | **qa-engineer:** بقايا العزل في §3.13: ضربات بمسارات مستقلة في خلية ضيقة، وسلك في النص، ودوائر وأسهم ملاصقة، ونسبة المشكوك فيه بجوار الرموز | [`design.md`](inc-2/pr-c/design.md) §3.13 |
| `G2` | **qa-engineer:** QA‑C‑11: ملصق عمودي قصير (`0V` ← `Λ0`) و`N` عمودية تُقرأ أفقياً. وخلط `I` و`1`، وانقسام `B\|C` و`1+1`، و`=` بضربة واحدة يُشكّ فيه دائماً، والسطور الطويلة في صفحة كثيفة | [`test-plan.md`](inc-2/pr-c/test-plan.md) |
| `G2` | **qa-engineer:** نص 6 و7 نقاط (321 موضعاً ناقصاً مقبولاً). والمهلة بساعة الحائط: صفحة تحتاج 27 ث انتهت `timeout` على مضيف مثقل | [`design.md`](inc-2/pr-c/design.md) §3.12، و[`security-review.md`](inc-2/pr-c/security-review.md) |
| `G2` | **qa-engineer:** QA‑C‑8: كلمة عمودية من محرفين تُقرأ في المسح أفقياً وتفقد حرفاً | [`test-plan.md`](inc-2/pr-c/test-plan.md) |
| `G2` | **qa-engineer:** النص العمودي: نصف السطور الصحيحة لا يُعتمد لأن قراءته المقلوبة عالية الثقة. يُضبط `STROKED_MARGIN`، ويُجرَّب حسم الاتجاه من سطور الصفحة. ومعه 180° والمائل ونص يلامس سلكاً | [`design.md`](inc-2/pr-c/design.md) §3.11 |
| `G2`، قبل `PR‑F` | **المالك:** قبول قياس `F1‑MS‑1`. ويُعاد فيه قياس حدّ العناصر وميزانية النص على العيّنات الحقيقية | LLD §6.2 |
| قبل `PR‑H` | **المالك:** QA‑B‑6 (ج)، السطر العربي أو العبري الخالص يُعكس | `inc-2/pr-b/test-plan.md` |
| `PR‑H` | S‑2 وS‑3 وS‑5 من `PR‑A`: المحارف الخفية وأرقام النصوص الأخرى في `read_quantity` قبل تخزين الكميات | `inc-2/pr-a/security-review.md` |
| تحديث الـLLD | تسجيل انحرافات `PR‑A` (البند 8)، ومنها `PH` واتساع نمط الدقة | `inc-2/pr-a/acceptance.md` |

**قرارات للمالك بلا موعد:**

| البند | المصدر |
|---|---|
| بناء صورة `ele-parse` من `master`: لم تُبنَ بعد `PR‑B` ولا `PR‑B2` ولا `PR‑B3`، فالخدمة العاملة بلا قفل. ولا أحد ينادي العمليتين الجديدتين اليوم | [سجل INC‑2](inc-2/log.md) |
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
| قبل أول نشر على خادم | **devops-engineer:** بناء OpenCV لصورة `app` بلا Intel IPP وبلا FFmpeg، وبه ينتهي الاستثناء المؤقت (SRS D-39، ث‑21). ويسبق وسم الإصدار `v*` الذي سيُنشر، لأن الخادم يسحب صورته | [`notices.md`](inc-2/notices.md) |
| قبل أول إصدار يُوزَّع | **devops-engineer:** نص LGPL وإتاحة مصدرها، وإشعار خط Droid | [`notices.md`](inc-2/notices.md) §5 و§7 |
| قبل أول نشر على خادم | `INC1‑R‑19` (صورة `app`)، و`INC1‑R‑20` (PyMuPDF بلا عزل في `worker-knowledge`)، وث‑1 (`embedding`)، وبقية C‑12، وPD‑5 إلى PD‑7 | `docs/lld-inc-1.md` §7.3، و`inc-1/pr-d/security-review.md` |
| قبل الإنتاج | `INC1‑R‑17` (عزل أقوى بين المستأجرين في `ele-parse`)، وC‑6 (التقاسم العادل للطابور) | `docs/lld-inc-1.md` §7.3 |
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
| INC‑2 `PR‑B3`: قفل ابن `ele-parse` (S‑21) | [61](https://github.com/anastawahia/aizzak/pull/61) | 2026-12-24 `e61419e` | [INC‑2](inc-2/log.md) |

المراجعات بعد التسليم في [`retro.md`](retro.md).

</div>
