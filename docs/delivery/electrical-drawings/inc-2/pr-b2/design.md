<div dir="rtl">

# التصميم التقني: INC‑2 `PR‑B2`، ابن مستقل لكل صفحة في `ele-parse`، وعزو لا يكذب

- **المرجع:** `../../docs/lld-inc-2.md` 0.3 (§3.1.6، §3.1.8، §5.1، §6.1)، و`../pr-b/review.md` (#21..#25)، و`../pr-b/security-review.md` (S‑8، S‑9، S‑16..S‑20)، و`../pr-b/acceptance.md` (البندان 6 و7).
- **قرار المالك (2026-12-21) لا يُعاد فتحه:** ابن لكل صفحة، وS‑16 بند مستقل، و`PR‑B2` شرط لـ`PR‑E`.
- **الأساس:** `master` = `d05a628`، والفرع `feat/electrical-drawings-inc-2-b2`.
- **الأرقام:** «مقيس» يعني أنني شغّلته في هذه الدورة على ملفات مخترعة وعلى نسخة مؤقتة من الخدمة خارج المستودع، على المضيف (10 معالجات) لا في الحاوية. وما عداه «تقدير».

## 1. الملخص

يقع التغيير كله داخل الخدمة المعزولة `services/ele_parse/`، ومعه سقف حاويتها في Compose. ولا تغيير في `src/`.

1. **العزل.** يفتح الأب ابناً قصيراً يتحقق من الملف، ثم ابناً لكل صفحة، واحداً بعد الآخر. فالانهيار والمهلة ونفاد الذاكرة تصير حكماً على صفحتها، وتعود جاراتها في الجواب نفسه.
2. **العزو (S‑16).** الأصل `unavailable`. وتصير الصفحة `exact` بثلاثة شروط معاً: كل ما فيها من مفردات معروفة، والعددان متساويان، وكل مسار أعاده MuPDF يبدأ من النقطة التي حسبها المسح وبالنوع نفسه.
3. **المسح مرشّح رخيص.** لا نسدّ فيه طرق S‑17 وS‑18 وS‑19 واحدة واحدة. ونصلح فيه ما يرفض صفحات سليمة فقط (#23 و`QA‑B‑10`).

**لا قرار ⚠️ ينتظر المالك.** والأسباب في §7.

## 2. الملفات

| # | المسار | إ/ت | المسؤولية | المنفّذ |
|---|---|---|---|---|
| 1 | `services/ele_parse/page_runner.py` | إ | طلب `extract` في الأب: فحص الملف، وابن لكل صفحة، والتحقق من جواب كل ابن، وتجميع الإطار | `backend-developer` |
| 2 | `services/ele_parse/sandbox.py` | ت | `run` و`ChildResult` و`Outcome` (S‑8)، والانتظار القابل للإلغاء، و`OP_LIMITS`، ومنع تفريغ الذاكرة | `backend-developer` |
| 3 | `services/ele_parse/child.py` | ت | العملية `open`، و`extract` لصفحة واحدة بلا حلقة | `backend-developer` |
| 4 | `services/ele_parse/contract.py` | ت | أحكام الصفحة، و`failed_page` (تُنقل من `primitives.py`) | `backend-developer` |
| 5 | `services/ele_parse/app.py` | ت | نداء `page_runner`، وكشف انقطاع العميل | `backend-developer` |
| 6 | `services/ele_parse/content_ops.py` | ت | شروط العزو، ووحدة النص، وتقدير Type 3 | `backend-developer` |
| 7 | `services/ele_parse/primitives.py` | ت | نداء `content_ops.attribution`، و`stats.unattributed` | `backend-developer` |
| 8 | `services/ele_parse/__main__.py` | ت | سطر الأوامر عبر `page_runner`، والكاتب بـ`dir_fd` (S‑20) | `backend-developer` |
| 9 | `services/ele_parse/__init__.py` | ت | `SERVICE_VERSION = "2.1.0"` | `backend-developer` |
| 10 | `tests/unit/support_ele_parse.py` | إ | مساعد واحد يشغّل صفحات داخل العملية، بدل خمس نسخ من `_extract` | `backend-developer` |
| 11 | `tests/unit/test_ele_parse_page_isolation.py`، `tests/unit/test_ele_parse_attribution.py` | إ (2) | اختبارات §5 | `backend-developer` |
| 12 | `tests/unit/test_ele_parse_{extract,service,prb_qa,prb_qa2,prb_qa3,prb_rework,prb_rework2}.py`، `test_electrical_f3_qa.py` | ت (8) | ما في §5.3 | `backend-developer` |
| 13 | `docker-compose.yml` (خدمة `ele-parse` وحدها)، `deploy/sizes/large.env`، `.env.example` | ت (3) | سقف الحاوية (S‑9، جزء O5) | `devops-engineer` |
| 14 | `docs/design/08-local-runbook.md` (§2‑ج، فقرة `electrical`)، `tests/unit/test_compose_electrical_profile.py` | ت (2) | الأرقام الجديدة، واختبار التناسب | `devops-engineer` |

لا ملف مشترك بين المنفّذين. ولا يتغيّر `inspect.py` ولا `render.py` ولا `frames.py` ولا `Dockerfile` ولا `requirements.txt`.

## 3. العقود

### 3.1 أي عملية تُشغَّل لكل صفحة

| العملية | القرار | لماذا |
|---|---|---|
| `extract` | **ابن لكل صفحة** | الطلب الوحيد الذي يجمع صفحات من مخطط 2 |
| `render` | كما هي | الطلب صفحة واحدة وابن واحد. فرمز HTTP هو حكم الصفحة، ولا جارة تضيع |
| `summary` | كما هي | حكم على الملف لا على صفحة |
| `pages` | كما هي | يعيد العامل المدى الفاشل صفحةً صفحةً (INC‑1). وهي المسار الوحيد المستعمل اليوم، فلا نغيّره بلا حاجة |

### 3.2 دورة حياة طلب `extract`

```text
acquire ONE slot (BoundedSemaphore, unchanged) ; else 503 busy
  stat the file -> identity (st_dev, st_ino, st_size, st_mtime_ns)
  child "open" (1,024 MiB, 10 s)          -> page_count, or the WHOLE request fails (3.4)
  for each page, in order, one child at a time:
      client gone?                          -> kill, stop, no answer
      child "extract" page n (1,280 MiB)    -> two parts, or a verdict
      check the child's frame; keep its parts if they fit the room left
  stat again: identity changed              -> 503 source_changed
  encode one EPF1 frame, send
release the slot
```

- **متتالية لا متوازية.** الطلب يحجز خانة واحدة، وفيها ابن واحد في كل لحظة. فالسقف الكلي للأبناء يبقى `ELE_PARSE_MAX_CHILDREN` = 2، ولا يكبر بعدد الصفحات. والتوازي داخل الطلب لا يزيد الإنتاجية ويضاعف الذاكرة.
- **فحص الملف في ابن مستقل** لا يلمس أي صفحة. فلا يستطيع ابن صفحة مخترَق أن يقول «الملف مشفّر» فيُسقط جاراته: الرفض من ابن صفحة حكم على صفحته وحدها (`parse_error`).
- **إعادة الفتح:** كل ابن يفتح الملف من جديد. فيقارن الأب هوية الملف قبل العمل وبعده، حتى لا يخلط الجواب نسختين. والرمز 503 عابر عند العميل، فتُعاد الرسالة.
- **انقطاع العميل:** يُفحص المقبس كل 0.25 ث أثناء عمل الابن. فإن أُغلق قُتل الابن وتحررت الخانة. واليوم يستمر الابن حتى ينتهي.
- **الانتظار على نهاية الأنبوب** لا على `Popen.wait(timeout)` الذي ينام فترات تصل إلى 50 ms. مقيس: الابن نحو 0.12 ث، ويظهر 0.165 ث بالانتظار الحالي.
- **الإشارات المرجعية (`outline`)** تبقى على أول صفحة في الطلب.

### 3.3 التحقق من جواب الابن وتجميعه

الأب لا يفتح PDF، ولا يفكّ ضغطاً، ولا يقرأ JSON الصفحة. ولكل صفحة:

1. يقرأ حتى `PAGE_ANSWER_BYTES` (4 + 12 MiB والترويسة)، وعند أول بايت زائد يقتل الابن: `parse_error`.
2. `frames.decode(op="extract")`: الأطوال والبصمات والأسماء.
3. يقبل شكلين فقط: جزآن `p{n}.json` و`p{n}.epp1` بالصفحة `n` والنوعين والترتيب، والحزمة تبدأ بـ`EPP1`. أو جزء واحد يطابق بايتاً `failed_page(n, "too_complex")`. وغير ذلك `parse_error`.
4. إن لم يتسع الباقي من `MAX_EXTRACT_ANSWER` (64 MiB) للصفحة: الحكم `not_attempted`. فلا تُوصم صفحة سليمة بأنها معقّدة لأن جاراتها كبيرة.
5. يعيد الأب ترميز الإطار، فلا يصل إلى العميل حقل ترويسة كتبه ابن.

**وما يبقى على قارئ `PR‑E`:** يتحقق أن `page_no` داخل JSON يساوي صفحة الجزء، ويفكّ الأعمدة بسقف.

### 3.4 الواجهات البرمجية

| الطريقة | المسار | الطلب | الاستجابة | الأخطاء | الصلاحية |
|---|---|---|---|---|---|
| `POST` | `/v1/documents/extract` | بلا تغيير | `200` بإطار `EPF1`، والصفحة الفاشلة `{"page_no": n, "failed": <حكم>}` | أدناه | لا شيء (شبكة داخلية، DEC‑04) |
| `POST` | `render`، `summary`، `pages` | بلا تغيير | بلا تغيير | بلا تغيير، إلا S‑8 | كما اليوم |
| `GET` | `/health` | — | `service_version` = `2.1.0`، و`schemas` = `[1, 2]` | — | — |

**أحكام الصفحة:**

| `failed` | متى | ترجمة `PR‑E` |
|---|---|---|
| `too_complex` | حدّ من §3.1.6 | `THRESHOLD_EXCEEDED` |
| `timeout` (جديد) | مهلة الصفحة، أو SIGXCPU | `PARSE_TIMEOUT` |
| `memory_limit` (جديد) | خروج 3، أو SIGKILL لم يرسله الأب | `MEMORY_LIMIT` |
| `crashed` (جديد) | أي إشارة أخرى: SIGSEGV وSIGBUS وSIGABRT | `PARSE_ERROR` |
| `parse_error` | خروج آخر، أو جواب لا يطابق §3.3، أو رفض من ابن صفحة | `PARSE_ERROR` |
| `not_attempted` (جديد) | لم يتسع الجواب أو الوقت | لا حكم: تُطلب وحدها. ولا يعود في طلب من صفحة واحدة |

**ما يُسقط الطلب كله:**

| الشرط | الرمز |
|---|---|
| جسد أو مسار غير صالح، أو ملف غائب | 400 / 404 كما اليوم |
| الملف ليس PDF، أو تالف، أو مشفّر (من ابن `open`) | 422 كما اليوم |
| صفحة بعد آخر الملف | 422 `bad_range` كما اليوم |
| ابن `open` نفسه: مهلة / ذاكرة أو إشارة / غير ذلك | 504 / 507 / 500 `parse_error`. الملف لا يُفتح، فلا فائدة من إعادته صفحةً صفحةً |
| الخانتان مشغولتان | 503 `busy` |
| تغيّر الملف أثناء الطلب | 503 `source_changed` (جديد) |

**التوافق.** `SERVICE_VERSION` من 2.0.0 إلى 2.1.0، ومخطط الإطار يبقى 2: القيم الجديدة إضافة إلى حقل يقرؤه القارئ «كل `failed` يعني لم تُقرأ» (§3.1.8). والعميل الحالي `ele_parse_client.py` ينادي `summary` و`pages` وحدهما، فلا يتأثر. ولا أحد ينادي `extract` في `src/`. و`PIPELINE_VERSION` يبقى 1.3.0.

### 3.5 S‑8: تصنيف نهاية الابن

السبب مقيس: الحدّ (1، 1) لـ`RLIMIT_CPU` يعطي SIGKILL، والحدّ (1، 2) يعطي SIGXCPU. فيصير **الصلب = الليّن + 1**.

| ما حدث | `Outcome` | HTTP (`render`، `summary`، `pages`، `open`) |
|---|---|---|
| قتله الأب بالمهلة، أو SIGXCPU | `TIMEOUT` | 504 |
| خروج 3، أو SIGKILL من غير الأب (منه OOM الحاوية) | `MEMORY` | 507 `memory_limit` |
| إشارة أخرى | `CRASHED` | 507 `memory_limit`، كما اليوم حتى لا يتغيّر عقد المخطط 1 |
| خروج آخر، أو جواب فوق السقف، أو جواب فاسد | `FAILED` | 500 `parse_error` |

تحت `RLIMIT_AS` ينتهي كثير من نفاد الذاكرة داخل MuPDF بـSIGSEGV (مقيس على نموذج اسمه ليس UTF‑8، وعلى نمط مبلّط). فـ`crashed` يشمل السببين، ولا ندّعي التمييز بينهما.

### 3.6 S‑16: عزو يفشل مغلقاً بالبناء

**لماذا يكذب اليوم.** الشرط الوحيد تساوي عددين. فإن عدّ المسح مساراً لا يُرسم (طبقة مطفأة)، ورسم MuPDF مساراً لا يعدّه المسح، تساوى العددان وانزاحت العضوية. أعدتُ إنتاج الحالات الأربع كلها، ووجدتُ اثنتين أخريين: حاشية بهندسة المسار المخفي نفسها، وخط Type 3 من `gs`.

**القاعدة.** `exact` فقط إن اجتمعت الثلاثة، بهذا الترتيب:

1. **مفردات مغلقة.** قائمة بما هو مسموح، لا بما هو ممنوع. وما لا نعرفه يُسقط `exact` تلقائياً:
   - المعاملات: معاملات المسار والرسم والحالة واللون والنص والمحتوى المعلَّم و`Do` و`sh`. وأي كلمة أخرى، ومنها `BI`، خارج القائمة.
   - **(بعد البناء، الإعادة 1)** كل معامل يقبل شكل معاملاته المعروف وحده: العدد والنوع. وغير ذلك `vocabulary`.
   - **(الإعادة 1)** اسم مورد في قاموس متداخل لا يجده ذلك القاموس نفسه خارجها (`name`)، لأن MuPDF يبحث عنه في القواميس الخارجية. والاسم الغائب «لا يرسم شيئاً» في قاموس الصفحة وحده.
   - `sc`/`SC`/`scn`/`SCN` باسم، وأي فضاء لون `Pattern` في `cs`/`CS`، خارجها (`pattern`).
   - `gs` فيه `/Font`، أو قناع يرسم مساراً، خارجها. وكذلك Type 3 يرسم مساراً.
   - `Do` و`Tf` و`gs` باسم وجدته قوائم PyMuPDF، أو اسم يُعنوَن (UTF‑8، بلا `/`، وطوله ≤ 255، لأن MuPDF يقطع عند 255) وغائب فعلاً فلا يُرسم شيء. وغير ذلك خارجها.
   - **الحواشي يُسأل عنها MuPDF نفسه:** تُشغَّل الحواشي والحقول وحدها على جهاز يلاحظ أول `fill_path` أو `stroke_path`. فإن رسمت مساراً فالصفحة خارج القاعدة. و`page.annots()` لا يصلح هنا، لأنه لا يرى الحاشية المكتوبة مباشرة في `/Annots` (مقيس).
2. **العددان متساويان** كما اليوم. وبعد الشرط 1 كل ما يرسمه MuPDF معدود، فالطبقة المطفأة لا تزيد العدد الذي يعيده بل تنقصه، فتصير الصفحة `unavailable`.
3. **شاهد لكل مسار.** يتتبع المسح `cm` و`q`/`Q` و`/Matrix` النموذج، ويحفظ لكل مسار نوعه (`f` أو `s` أو `fs`) ونقطة بدايته. ويُقارن بالمسار `k` من MuPDF: النوع نفسه، ونقطة البداية على أول عنصر فيه (أو على أحد أركانه إن كان `re` أو `qu`)، بسماحية `0.05 + 1e-5·(|x|+|y|)` نقطة. وأي اختلاف واحد يُسقط الصفحة كلها.

الشرط 1 يغلق الصنف المعروف، والشرط 3 يكشف خطأنا إن اختلف فهمنا للملف عن فهم MuPDF. **وهذا ليس برهاناً رياضياً:** يبقى نظرياً ملف يتجاوز الشرط 1 بطريق مجهول، ويطابق في الوقت نفسه نوع كل مسار منزاح ونقطة بدايته.

**ترتيب الكلفة:** العدد، ثم الشاهد، ثم تشغيل الحواشي، فلا تُشغَّل إلا لصفحة كانت ستصير `exact`. ويوقَف التشغيل بـ`cookie.abort` لا بـ`raise`: الاستثناء داخل نداء MuPDF يطبع على `stderr`، والأب يقتل الابن بعد 4 KiB منها.

**كلفته على الصفحات السليمة:**

| الصفحة | اليوم | بعد `PR‑B2` | المصدر |
|---|---|---|---|
| طبقات ظاهرة، نماذج بـ`Matrix` ودوران، `gs` عادي، حاشية نصية، قص، صفحة مدوّرة، `UserUnit` | `exact` | `exact` | مقيس |
| A1 كثيفة: 192,602 بدائية و30 حاشية نصية | `exact` | `exact`، 4.0 ث | مقيس |
| تظليل بنمط `sh`، وتهشير مبلّط، وحاشية ترسم مساراً | `unavailable` | `unavailable` | مقيس |
| صورة مضمّنة، وType 3 أو قناع يرسم | `unavailable` | `unavailable` | من الشيفرة |
| كلمة غير معروفة (`BX`/`EX` أو محتوى تالف)، أو إحداثيات ضخمة تتجاوز السماحية، أو نمط ضُبط ولم يُرسم به | قد تكون `exact` | **`unavailable`: الخسارة الجديدة** | من التصميم |

ونسبة الخسارة على ملفات حقيقية **غير معروفة**. فيُضاف `stats.unattributed` (سبب واحد من قائمة ثابتة، أو `null`)، ويعدّه `G2`. والصفحة التي تفقد `exact` لا تفقد نصاً ولا هندسة، بل عمودي `xobject` و`mc` ومجموعات إعادة الاستعمال من نوع `xobject`.

**الدوران مع `/UserUnit` (QA‑B2‑3، الإعادة 1).** `page.rotation_matrix` في PyMuPDF لا يضرب إزاحته في `UserUnit`، فكانت المسارات والنصوص تُزاح أو تسقط. فتُبنى المصفوفة من `page.rect` في `native_text.rotation_matrix`. وصناديق الحواشي تبقى على مصفوفة PyMuPDF عمداً، لأن `annot.rect` محسوب بعكسها.

### 3.7 المسح: ما يتغيّر في الحدود

الحدود الثلاثة باقية: 500,000 عنصر، و4,000,000 رمز، و300,000 بايت نص. والذي يتغيّر:

- **وحدة النص (`QA‑B‑10` = #25):** بايتات السلسلة نفسها، بلا محدِّدات، والهروب `\ddd` بايت واحد، وكل رقمين ست عشريين بايت. فالرقم 300,000 يصير ما سمّاه المالك فعلاً، وتتسع الصفحة المكتوبة حرفاً حرفاً لثلاثة أضعاف ما كانت.
- **Type 3 (#23):** «أكبر حرف × البايتات» تقدير لا عدّ، فلا يُجمع مع العناصر. له سقف مستقل **2,000,000** (`max_glyph_elements`). ويبقى 500,000 مفروضاً على ما يعيده MuPDF بعد الرسم (`primitives.build`). فصفحة 13,002 حرف التي رُفضت تُقرأ الآن.
- **لا إضافة أخرى إلى المسح.** ملف S‑17 أو S‑18 أو S‑19 ينتهي بحكم على صفحته.

### 3.8 الحدود وأزمنتها

| الحدّ | اليوم | الجديد | الزمن أو القيمة | النوع |
|---|---|---|---|---|
| مهلة الصفحة | 15 ث | **25 ث، ومعها زمن فتح الملف** | صفحة عند الحدود: وسيط 9.9 إلى 13.8 ث بالقاعدة الجديدة، وأقصاها 16.5 ث مع حمل آخر على المضيف. فـ15 ث تُسقط صفحة سليمة | مقيس |
| مهلة `open` | — | 10 ث | ملف سليم ≤ 0.13 ث للابن كله؛ وملف تالف الفهرس 41 MiB فيه 1.5 مليون كائن: 3.0 ث للفتح | مقيس |
| سقف الطلب | 300 ث | 300 ث | الأسوأ لثماني صفحات: `10 + 8 × (25 + 10)` = 290 ث. ولخمس (`ELE_EXTRACT_GROUP`): 185 ث. وعميل العامل ينتظر 330 ث | محسوب |
| `RLIMIT_AS` للاستخراج | 1,536 MiB | **1,280 MiB** | أعلى ذروة عند الحدود: 942 MiB عنواناً، و892 MiB مقيمة | مقيس |
| `RLIMIT_AS` عند 768 MiB | — | مرفوض | الصفحة نفسها تنهار، فالهامش ضروري | مقيس |
| 500,000 عنصر | باقٍ | باقٍ | 495,000 مسار مع 295,000 بايت نص: 12.5 ث | مقيس |
| 4,000,000 رمز | باقٍ | باقٍ | 3.98 مليون: 3.7 ث (`security-review.md`، S‑13) | منقول |
| 300,000 بايت نص، بالوحدة الجديدة | — | باقٍ | 295,000 حرف مفرد في `TJ` مع 370,000 مسار: 10.5 ث | مقيس |
| 2,000,000 لتقدير Type 3 | — | جديد | 1.96 مليون عنصر مرسوم: حكم بعد 1.9 ث و725 MiB؛ والصفحة السليمة 1.6 ث | مقيس |
| الشاهد والمفردات | — | جديد | نحو 1.1 إلى 1.5 ث على صفحة عند الحدود | مقيس |
| ابن لكل صفحة | — | جديد | نحو 0.12 إلى 0.17 ث لكل صفحة. ولمشروع 500 صفحة نحو 75 ث معالج، على ابنين نحو 40 ث من 25 دقيقة | مقيس، ثم محسوب |
| جواب الصفحة | 64 MiB للطلب | 16.25 MiB للصفحة، و64 للطلب | أكبر جواب رأيته 2.9 MiB | مقيس |
| ذاكرة الأب | — | ≤ 512 MiB | نحو 130 MiB لكل طلب ممتلئ، ونسختان منه | تقدير |

- **توسيع `ToUnicode`:** عند 297,000 بايت، ×1 و×3 و×4 تُقرأ في أقل من 3 ث، و×8 يعطي `memory_limit` تحت 1,280 MiB (مقيس). وأطول حرف مركّب حقيقي ثلاثة أحرف.
- **التناسب ملزم لـ`PR‑C`:** `open + n × (مهلة الصفحة + open) ≤ 300`. وبمهلة 45 ث للتعرّف فالحدّ خمس صفحات للطلب (285 ث)، وهو `ELE_EXTRACT_GROUP` نفسه.

### 3.9 S‑9 وسقف الحاوية (جزء O5، `devops-engineer`)

ابن لكل صفحة لا يزيد عدد الأبناء معاً، لكنه لا يخفّف S‑9 وحده: صفحتان عند الحدود على معالج واحد أخذتا 17.6 ث بدل 8.8 (مقيس)، وفي الحاوية معالج واحد.

| المفتاح | اليوم | الجديد | لماذا |
|---|---|---|---|
| `ELE_PARSE_CPUS` | 1.0 | **2.0** | خيط لكل ابن. على معالجين 8.8 ث لكل منهما (مقيس) |
| `ELE_PARSE_MEM` | 2560m | **3072m** | `2 × 1,280 + 512`. فلا يبلغ ابنان سقف الحاوية قبل `RLIMIT_AS`، ولا يقتل OOM ابناً سليماً |
| `pids` | 64 | 64 | عدد العمليات معاً لا يتغيّر |

- كلاهما داخل ما أقرّه المالك في `INC2‑Q‑2` (أ): 3.0 معالجات و3,072 MiB. ويرفع `PR‑C` المعالج إلى 3.0 و`pids` إلى 192 مع ONNX.
- **خفض `RLIMIT_AS` هو الذي يجعل الرقم المُقَرّ كافياً.** فمع 1,536 يلزم 3,584 MiB وقرار جديد.
- `large.env` يساوي افتراض Compose بحكم اختبار قائم، فيتغيّران معاً. و`medium` و`small` لا يتغيّران هنا، وانظر §7.
- تشغيل الحاوية الجديدة ليس من هذا الـPR: الملف `electrical` معطّل افتراضياً، وبناء الصورة قرار المالك.

### 3.10 التواقيع

```python
# contract.py
TIMEOUT: Final = "timeout"; MEMORY_LIMIT: Final = "memory_limit"
CRASHED: Final = "crashed"; NOT_ATTEMPTED: Final = "not_attempted"
PAGE_VERDICTS: Final = frozenset({TOO_COMPLEX, PARSE_ERROR, TIMEOUT, MEMORY_LIMIT, CRASHED, NOT_ATTEMPTED})
def failed_page(number: int, verdict: str) -> bytes: ...   # moved from primitives.py, same bytes

# sandbox.py
class Outcome(StrEnum):
    OK = "ok"; REFUSED = "refused"; TIMEOUT = "timeout"; MEMORY = "memory"
    CRASHED = "crashed"; FAILED = "failed"

@dataclass(frozen=True, slots=True)
class ChildResult:
    outcome: Outcome
    stdout: bytes = b""       # only when OK
    code: str | None = None   # only when REFUSED: not_pdf | corrupt | encrypted | bad_range
    elapsed_s: float = 0.0

class Cancelled(Exception): ...          # the client left; the child is already killed

def run(request: Mapping[str, Any], *, timeout_s: float, limits: Limits, answer_bytes: int,
        argv: Sequence[str] | None = None,
        cancelled: Callable[[], bool] | None = None) -> ChildResult: ...
# run_child and run_child_frame keep their signatures: thin wrappers that map Outcome to 3.5's HTTP
# OP_LIMITS gains "open": OpLimits(1024, 10.0); "extract" becomes (1280, 25.0, PAGE_ANSWER_BYTES)
# apply_limits also sets RLIMIT_CPU (n, n + 1), RLIMIT_CORE (0, 0) and prctl(PR_SET_DUMPABLE, 0)

# page_runner.py -- parent side: imports contract, frames, sandbox; never PyMuPDF
PAGE_ANSWER_BYTES: Final   # 4 + 12 MiB + MAX_HEADER_BYTES + 8 (defined in sandbox, used here)
Runner = Callable[..., sandbox.ChildResult]
def extract(path: Path, pages: Sequence[int], *, op: str = "extract",
            options: Mapping[str, Any] | None = None,
            limits: Mapping[str, sandbox.OpLimits] = sandbox.OP_LIMITS,
            cancelled: Callable[[], bool] | None = None,
            run: Runner = sandbox.run) -> bytes:
    """One EPF1 frame. ContractError for 3.4's whole-request failures; Cancelled."""
def page_parts(number: int, result: sandbox.ChildResult) -> tuple[frames.Part, ...]: ...  # 3.3

# child.py requests: {"op": "open", "path"} -> {"ok": true, "result": {"page_count": int}}
#                    {"op": "extract", "path", "page": int, "outline": bool}
def _extract(document: Any, request: dict[str, Any]) -> bytes: ...   # ONE page
# TooComplex -> a frame with failed_page; memory -> exit 3; anything else -> exit 4

# content_ops.py
@dataclass(slots=True)
class Scan:   # gains
    kinds: list[str]; starts: list[tuple[float, float]]
    unattributed: str | None; glyph_elements: int
class ScanBudget: max_glyph_elements: int = 2_000_000    # new field
def attribution(page: Any, scan: Scan, paths: Sequence[Mapping[str, Any]]) -> str | None:
    """None = exact. Otherwise the reason: vocabulary | pattern | name | gs_font | inline_image |
    type3 | soft_mask | annotation | groups | count | witness."""
def annotations_paint(page: Any) -> bool: ...

# __main__.py
def _write_part(out: Path, name: str, data: bytes) -> None: ...  # same signature: each directory is
# os.mkdir(dir_fd=) then os.open(O_DIRECTORY | O_NOFOLLOW, dir_fd=); the file is opened with dir_fd
```

- **`INC2‑Q‑6` يُقدَّم من `PR‑C` إلى هنا:** صار انهيار الابن مساراً متوقعاً، و`core_pattern` على هذا المضيف برنامج يستقبل التفريغ. ومقيس أن `PR_SET_DUMPABLE = 0` لا يمنع الابن من فتح الملف عبر `/proc/self/fd`.
- **ما يجده `PR‑C`:** يضيف `OP_LIMITS["extract_ocr"]` ويمرّر `op` و`options` إلى `page_runner.extract`، ويعمل في `child._extract` على صفحة واحدة بلا حلقة. ويضيف `scan` عمليةً من صفحة واحدة تنادي `sandbox.run` مباشرة. ولا يلمس التجميع.

## 4. البيانات

لا تغيير.

## 5. خطة الاختبار

`I` = `test_ele_parse_page_isolation.py`، و`T` = `test_ele_parse_attribution.py`، وكلها وحدة في `tests/unit/`.

### 5.1 `INC2‑AC‑6`: تفشل صفحته وحدها

`I::test_ac6_a_hostile_page_costs_only_itself[<route>]`: ملف لكل طريق، وطلب `[1, 2]` على ابن حقيقي. الصفحة 1 لها حكم من `PAGE_VERDICTS`، والصفحة 2 تعود ببدائيتها الواحدة. ولكل ملف تأكيد أن الطريق يعمل فعلاً (المسح يعدّ أقل مما يرسمه MuPDF على نسخة صغيرة)، حتى لا ينجح الاختبار بملف لا يفعل شيئاً.

| المصدر | الطرق (`route`) |
|---|---|
| S‑17 (أ) | `gs_type3_font` |
| S‑17 (ب) | `direct_annotation` |
| S‑17 (ج) | `bad_name_do`، `bad_name_in_annotation`، `bad_name_gs_mask`، `bad_name_type3` |
| S‑17 (د)، #22 | `tiling_pattern` |
| S‑17 (هـ)، #21 (أ) | `fake_ei_then_form`، `ei_without_space`، `fake_ei_then_mask`، `fake_ei_then_text` |
| S‑17 (و) | `ink_without_appearance` |
| S‑18 | `tounicode_x32` |
| S‑19 | `long_dash_array`، `long_layer_name` |

- في CI بحدود مصغّرة تُمرَّر إلى `extract` (3 ث، و512 MiB) حتى لا يطول. وبالحدود الحقيقية بمتغيّر `RUN_ELE_PARSE_TIMING=1`.
- **جُرّب في هذه الدورة** بابن لكل صفحة، وبالشيفرة الحالية، و1,280 MiB، و20 إلى 25 ث: تسعة طرق من الخمسة عشر (ثمانية من S‑17 وS‑19، و`tounicode_x32`)، وعادت الصفحة 2 في كلٍّ منها بأقل من 0.35 ث. والستة الباقية لم أجرّبها: `bad_name_in_annotation` و`bad_name_gs_mask` و`bad_name_type3` و`ei_without_space` و`fake_ei_then_mask` و`fake_ei_then_text`.

واختبارات بابن زائف (`run` محقون أو `argv`):

- `I::test_ac6_every_outcome_maps_to_its_page_verdict`
- `I::test_ac6_a_page_child_cannot_refuse_the_file_for_its_neighbours`
- `I::test_ac6_a_lying_child_frame_is_a_parse_error[wrong_page|wrong_name|extra_part|bad_digest|unknown_verdict|too_long]`
- `I::test_ac6_a_page_that_does_not_fit_the_answer_is_not_attempted`
- `I::test_ac6_a_file_that_cannot_be_opened_fails_the_request[not_pdf|corrupt|encrypted|bad_range|timeout|memory]`
- `I::test_ac6_a_file_replaced_during_the_request_is_a_503`
- `I::test_ac6_a_client_that_leaves_frees_the_slot`
- `I::test_ac6_never_more_than_one_child_per_request`
- `I::test_ac6_the_worst_request_fits_the_range_cap` (التناسب في §3.8)
- `I::test_ac6_the_open_time_is_added_to_the_page_wall`
- `I::test_ac6_a_healthy_request_gives_the_same_parts_as_one_process` (بلا `stats`)
- `I::test_s8_cpu_exhaustion_is_a_timeout_not_memory` (ابن حقيقي مشغول)
- `I::test_q6_the_child_cannot_dump_core_and_still_opens_the_file`
- `I::test_s20_a_directory_swapped_for_a_link_is_not_followed`

### 5.2 `INC2‑AC‑3`: بند العضوية

- `T::test_s16_no_exact_when_mupdf_draws_what_the_scan_does_not_count[tiling|ink|direct_annotation|bad_name|same_geometry|gs_type3]`: مع طبقة مطفأة تساوي العددين. الأربعة الأولى صفوف البند 7 في `acceptance.md`، ويتحقق الاختبار أن العددين متساويان فعلاً.
- `T::test_s16_healthy_pages_stay_exact[layers_on|forms|gstate|text_annotation|crop|rotation|user_unit|escaped_slash|absent_name]`
- `T::test_s16_an_unknown_operator_is_unavailable`
- `T::test_s16_the_witness_alone_catches_a_shift`: يُعطَّل الشرط 1، وتبقى الصفحة المنزاحة `unavailable`.
- `T::test_s16_the_annotation_probe_is_silent_on_stderr`
- `T::test_s16_the_reason_is_one_of_the_fixed_list`

### 5.3 الصفحات السليمة، وما يتغيّر من القائم

- **تبقى مقبولة:** `prb_qa3::test_legit_a_dense_a1_page_*` (`exact`)، و`test_legit_dense_label_pages_*`، و`prb_rework2::test_s13_*`. وجديد: `T::test_r23_a_dense_type3_page_is_read`.
- **الـ`xfail` الثلاث الصارمة لـ`QA‑B‑10`** تنجح في النموذج التجريبي، فتُزال علامتها.

| الاختبار القائم | التغيير |
|---|---|
| `prb_qa3::test_legit_a_dense_a1_page_*` و`test_legit_dense_label_pages_*` | مدى `text_bytes` بالوحدة الجديدة (72,035 مقيسة للأولى) |
| `prb_qa3::test_blind_spot_*[type3]` | يكبر الملف حتى يتجاوز 2,000,000 |
| `prb_rework::test_qa5_a_memory_failure_still_ends_the_request`، و`prb_rework2::test_s15_extract_ends_the_request_*` | الابن يخرج 3، والحكم على الصفحة |
| `prb_rework::test_qa5_one_page_that_fails_*` | الاستثناء يصير خروج 4، ثم حكماً من الأب |
| `prb_rework::test_r7_*` (سقف الجواب) | ينتقل إلى `page_runner` |
| `prb_qa::test_ac6_a_decompression_bomb_*` | لا يُقبل 507 للطلب بعد الآن، والصفحة 2 تعود |
| `service::test_the_limits_per_operation_*`، و`prb_qa` (مجموعة `OP_LIMITS`) | الأرقام الجديدة و`open` |
| خمس دوال `_extract` المكررة | تنادي `support_ele_parse.py` |
| سطر الإصدار في أربعة ملفات | `2.1.0` |
| `test_compose_electrical_profile.py` | جديد: `MAX_CHILDREN × memory_mb("extract") + 512 ≤ ELE_PARSE_MEM`، و`CPUS ≥ MAX_CHILDREN` |

## 6. ترتيب التنفيذ والتوازي

| الخطوة | المنفّذ | المحتوى |
|---|---|---|
| 1 | `backend-developer` | `contract.py`، و`sandbox.py` (S‑8، والإلغاء، والحدود)، واختباراتهما |
| 2 | `backend-developer` | `child.py` و`page_runner.py` و`app.py` و`__main__.py`، و`support_ele_parse.py`، واختبارات العزل |
| 3 | `backend-developer` | `content_ops.py` و`primitives.py`: S‑16، ثم وحدة النص وType 3 |
| 3′ | `devops-engineer` | الصفان 13 و14 من §2. **بالتوازي مع 3**، بعد دخول حدود الخطوة 1 |
| 4 | الاثنان | البوابات الست، ثم اختبار الزمن الاختياري مرة على المضيف |

**التقدير:** نحو 1,700 سطر (600 مصدر و1,100 اختبار) · يوم واحد بعمود §6.1. وأساسه دورة `PR‑B` في `retro.md`: 2.9 مليون رمز في 5.8 ساعات. فهذه الدورة نحو مليون رمز، أي **نحو ساعتين من عمل الوكلاء** بجولة إعادة واحدة، غير تشغيل البوابات وانتظار القرارات.

## 7. المخاطر والقرارات

**لا ⚠️.** السقوف داخل `INC2‑Q‑2` (أ)، وحدود الصفحة الثلاثة باقية، ولا اعتمادية جديدة، ولا تغيير في مستأجر أو صلاحية. ومهلة الصفحة و`RLIMIT_AS` من أرقام التصميم في §3.1.6، وغُيّرتا بقياس.

| الخطر | الأثر | المعالجة |
|---|---|---|
| وثيقة كلها صفحات عدائية | كل صفحة تحجز خانة حتى 25 ث، وطلب من ثمانٍ حتى 290 ث | لا يضيع عمل سليم، لكنه وقت معالج. **على `PR‑E`** ميزانية زمن لكل وثيقة تتوقف بعدها |
| الأزمنة من المضيف لا من الحاوية | هامش 25 ث قد يضيق على جهاز أبطأ | `G2` يقيس في الحاوية بابنين معاً (§5.5 شرط 4) |
| الحكم `timeout` يتبع الحمل | صفحة سليمة ثقيلة قد تفشل مرة | `PR‑E` يعيد `timeout` و`memory_limit` مرة واحدة وحدهما، ثم `needs_review` |
| ملف تالف الفهرس يُصلَح مع كل صفحة | حتى 3 ث لكل صفحة (مقيس) | زمن الفتح يُضاف إلى المهلة، فلا تسقط صفحة بسببه |
| ترقية PyMuPDF تغيّر `items` أو `type` | الشاهد يخالف، فتصير الصفحات `unavailable` | يفشل مغلقاً، واختبارات `T` تكشفه قبل الدمج |
| `medium` (1536m) و`small` (768m) لا يسعان ابنين للاستخراج | OOM عند تشغيل `electrical` عليهما | لا أثر قبل `PR‑E`. **يحسمه المالك مع O6 في `PR‑E`**، وتوصيتي 2.0 و3072m في `medium`، وإعلان `small` غير مدعوم للرسومات |

## 8. تعديلات الـLLD (يطبّقها المنسّق)

الإصدار 0.4، وسطره: «من تصميم `PR‑B2`: §3.1.1، §3.1.3، §3.1.6، §3.1.8، §3.5.2، §3.6.4، §3.7.6، §5.1، §5.5، §6.1، §7.1».

1. **§3.1.1**، تُستبدل جملة «وحكم ثانٍ للصفحة … ونفاد الذاكرة يبقى 507 للطلب» بـ: «**(0.4)** أحكام الصفحة: `too_complex` و`parse_error` و`timeout` و`memory_limit` و`crashed` و`not_attempted`. ولا يُسقط الطلب إلا ملف لا يُفتح (422، أو 504/507/500 من ابن `open`)، أو `bad_range`، أو `busy`، أو `503 source_changed` إن تغيّر الملف أثناء الطلب.»
2. **§3.1.3**، تُستبدل «والربط بـ`seq` يُقبل فقط إن ساوى عدد …» بـ: «والربط يُقبل **فقط** إن كانت مفردات الصفحة كلها من القائمة المعروفة، وتساوى العددان، وطابق كل مسار نوعَه ونقطة بدايته (`inc-2/pr-b2/design.md` §3.6)». ويُضاف إلى `stats`: `"unattributed": "count|witness|…|null"`.
3. **§3.1.6:**
   - صف `extract` بلا تعرّف: `1,280 MiB` · `25 ث + زمن الفتح` · `300 ث للطلب` · «ابن لكل صفحة، متتالية؛ ذروة مقيسة 942 MiB». ويُضاف صف `open`: `1,024 MiB` · `10 ث`.
   - يُضاف: «**ثابت:** `open + n × (مهلة الصفحة + open) ≤ 300`. ومع التعرّف (45 ث) `n ≤ 5`.»
   - تُستبدل جملة وحدة النص بـ: «والوحدة بايتات السلسلة بعد فكّ الهروب وبلا محدِّدات (`QA‑B‑10` مغلقة).» وتُستبدل صيغة Type 3 بـ: «وتقدير Type 3 (أكبر حرف × البايتات) له سقف مستقل 2,000,000، ويبقى 500,000 على ما يرسمه MuPDF.»
   - تُستبدل خاتمة فقرة «المسح مرشّح رخيص» بـ: «**أغلق `PR‑B2` أثرها:** حكم على الصفحة وحدها. ولا تُسدّ في المسح.»
   - تُستبدل فقرة «الانهيار بإشارة …» بـ: «**الانهيار والمهلة ونفاد الذاكرة حكم على الصفحة** في الطلب نفسه. و`RLIMIT_CPU` الصلب = الليّن + 1، فيُبلَّغ نفاد المعالج مهلةً (S‑8).»
4. **§3.1.8:**
   - تُستبدل فقرة S‑16 بـ: «**أُغلقت S‑16 في `PR‑B2`:** `exact` بثلاثة شروط (§3.1.3). ونمط مبلّط أو تظليل، أو حاشية ترسم، أو معامل غير معروف: `unavailable`.»
   - يُضاف: «`failed` بقيمه الست، و`SERVICE_VERSION` 2.1.0. ويتحقق القارئ أن `page_no` يساوي صفحة الجزء.»
5. **§3.5.2**، سطر الترجمة يُضاف إليه: «والصفحة الموسومة `timeout` ← `PARSE_TIMEOUT`، و`memory_limit` ← `MEMORY_LIMIT`، و`crashed` ← `PARSE_ERROR`، و`not_attempted` ← تُطلب وحدها.»
6. **§3.6.4**، الخطوة 5: «a group that fails is asked again page by page» تصير «a `not_attempted` page is asked again alone; `timeout` and `memory_limit` once; an HTTP failure means the file does not open». ويُضاف: «ميزانية زمن لكل وثيقة».
7. **§3.7.6**، صفّا `ele-parse`: «من `PR‑B2`: 2.0 و3,072 MiB؛ ومن `PR‑C`: 3.0 و`pids` 192».
8. **§5.1:**
   - `INC2‑AC‑3`: تُستبدل «وعضوية … تصح حين يساوي العدد، وتكون صفراً و`unavailable` وإلا» بـ: «وعضوية … `exact` فقط حين يعدّ المسح كل ما رُسم ويطابق كل مسار، وصفر و`unavailable` وإلا»، والعمود «B، B2».
   - `INC2‑AC‑6`: يُحذف «أو 507» ويصير «أو حكماً على صفحته وحدها، وتعود جاراتها في الجواب نفسه».
9. **§5.5**، شرط `G2` الرابع يُضاف إليه: «ونسبة `exact`، وتوزيع `stats.unattributed`».
10. **§6.1**، صف `PR‑B2`: التقدير «1,700 · 1»، والعمود الثاني يُضاف إليه: «ومعه جزء O5 (S‑9): 2.0 و3,072 MiB». وصف `PR‑E`: تُحذف جملة موارد الحاوية بعد دمج `PR‑B2`. وفي §2.3 صف O5: «B2، C، E، F».
11. **§7.1** و**§1.3**، `INC2‑Q‑6`: الـPR يصير `PR‑B2` بدل `PR‑C`.

</div>
