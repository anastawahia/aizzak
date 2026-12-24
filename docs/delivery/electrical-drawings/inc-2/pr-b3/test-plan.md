<div dir="rtl">

# خطة الاختبار: INC‑2 `PR‑B3`، قفل ابن `ele-parse` (S‑21)

- **الفرع:** `feat/electrical-drawings-inc-2-b3`، ورأسه عند بدء الفحص `168e088`، والأساس `master`.
- **المرجع:** `design.md` (§3.1 و§5) و`../../docs/lld-inc-2.md` (`INC2‑AC‑6`).
- **البيئة:** WSL2، ونواة 6.6.87، و`x86_64`، وLandlock بالإصدار 3، و10 أنوية. المضيف: بايثون 3.12 وPyMuPDF 1.28.2. والصورة: `aizzak/ele-parse:b3-trial`، وملفاتها `services/ele_parse/*.py` مطابقة للمستودع (SHA‑256).
- **الحكم (بعد إعادة الفحص، القسم 7):** **PASS**. لا خطأ حاجباً ولا جسيماً. `QA‑B3‑1` أُغلق، و`QA‑B3‑2` متابعة، و`QA‑B3‑3` جديد وصغير.

## 1. مصفوفة التغطية

`L` = `tests/unit/test_ele_parse_lockdown.py`، و`Q` = `tests/unit/test_ele_parse_lockdown_qa.py` (جديد)، و`C` = `tests/unit/test_ele_parse_containers.py`.

| AC | نوع الاختبار | الملف/الاختبار | هل يثبت المعيار | الحالة |
|---|---|---|---|---|
| AC‑B3‑1 | وحدة | `L::test_ac1_*`، `Q::test_no_side_route_reaches_a_neighbour_or_another_file` | نعم. `ENOSYS` لا يصدر إلا عن المرشّح، والشاهد بلا قفل ينجح. كان الشاهد لا يؤكد `/proc/<pid>/environ` و`fd`، فأضفتهما | ✅ |
| AC‑B3‑2 | وحدة | `L::test_ac2_*` | نعم. الشاهد بلا قفل ينجح في كل محاولة | ✅ |
| AC‑B3‑3 | وحدة | `L::test_ac3_no_new_process_and_no_program` | نعم. لا شاهد بلا قفل، لكن `ENOSYS` يميّز المرشّح عن `RLIMIT_NPROC` (يعطي `EAGAIN`) | ✅ |
| AC‑B3‑4 | وحدة | `L::test_ac4_*` | نعم. و`io_uring` وما بعده بلا شاهد، ويكفيه `ENOSYS` | ✅ |
| AC‑B3‑5 | وحدة | `L::test_ac5_*`، `Q::test_landlock_alone_also_refuses_to_run_a_program` | نعم، ولكل آلية وحدها | ✅ |
| AC‑B3‑6 | وحدة | `L::test_ac6_*` | نعم | ✅ |
| AC‑B3‑7 | وحدة | `L::test_ac7_*` | نعم | ✅ |
| AC‑B3‑8 | وحدة | `L::test_ac8_the_lock_changes_no_byte_of_an_answer`، `Q::test_an_image_is_decoded_*`، `Q::test_fonts_and_damaged_files_*` | كان على ملف واحد بلا JPX وJBIG2 وCCITT ولا ملف تالف أو مشفّر. أضفتها | ✅ |
| AC‑B3‑9 | وحدة | `L::test_ac9_*`، `L::test_this_host_can_lock` | نعم | ✅ |
| AC‑B3‑10 | وحدة | `L::test_ac10_*` | نعم. و`int 0x80` له شاهد | ✅ |
| AC‑B3‑11 | وحدة | `L::test_ac11_*` | نعم. الجدول مكتوب في الاختبار مستقلاً عن الشيفرة | ✅ |
| AC‑B3‑12 | وحدة | `L::test_ac12_*` | نعم لنصّ المعيار. لكن طريقاً آخر إلى `422 corrupt` لملف سليم بقي: `QA‑B3‑1` | ✅ |
| AC‑B3‑13 | حاوية (اختياري) | `C`، 25 اختباراً | نعم. شُغّل على `b3-trial` ونجح. **لا يعمل في CI** | ✅ |

### 1.1 هل تسقط الاختبارات إذا ضعف القفل

نسخت المستودع خارجه، وأضعفت القفل 18 مرة، مرة في كل تشغيل لـ`L` و`Q`. النسخة غير المعدّلة خضراء، **والإضعافات الثمانية عشر كلها أسقطت اختباراً على الأقل**:

بلا Landlock · بلا seccomp · السماح بـ`F_SETOWN` · السماح بـ`kill` · السماح بـ`socket` · `tgkill` لأي مجموعة · `openat` بأي رايات · قبول `O_TRUNC` · `prlimit` على أي عملية · `clone` بأي رايات · القاعدة على مجلد الملف · المستودع مقروء · `/etc` مقروء · منح حق التنفيذ · الابن يكمل عند فشل القفل · القفل بعد العملية · فحص البدء يقبل أي جواب · `extract` بخيوط.

«منح حق التنفيذ» لا يسقطه إلا الاختبار الجديد.

## 2. نتائج بوابات المشروع

```
$ .venv/bin/ruff format --check .
1053 files already formatted
$ .venv/bin/ruff check .
All checks passed!
$ .venv/bin/mypy src
Success: no issues found in 558 source files
$ .venv/bin/lint-imports
Contracts: 9 kept, 0 broken.
$ .venv/bin/pytest -rs tests/unit tests/architecture tests/eval
11660 passed, 45 skipped, 2 xfailed, 7 warnings in 479.39s (0:07:59)
$ deploy/prometheus/test-rules.sh
  SUCCESS: 31 rules found
test-rules: OK
$ RUN_ELE_PARSE_CONTAINER_TEST=1 ELE_PARSE_TEST_IMAGE=aizzak/ele-parse:b3-trial \
    .venv/bin/pytest -rs tests/unit/test_ele_parse_containers.py
25 passed, 1 warning in 36.49s
$ RUN_ELE_PARSE_TIMING=1 .venv/bin/pytest tests/unit/test_ele_parse_prb_rework2.py -k 99_percent_of_the_budgets
1 passed (10.20s, the limit is 20s)
```

**المتخطّى:** حاويات `ele-parse` (شُغّلت منفصلة أعلاه)، وحاويات روابط الملفات (`RUN_EDGE_FILES_TEST`، خارج هذا التغيير)، واختبار توقيت صفحة 99% (`RUN_ELE_PARSE_TIMING`، شُغّل منفصلاً). و`tests/integration` لم يُشغَّل: خدماته مشتركة مع المكدّس الحي.

## 3. الاختبار الاستكشافي

| السيناريو | الخطوات | المتوقع | الفعلي | الحكم |
|---|---|---|---|---|
| مقارنة مقفل بغير مقفل على المضيف | 34 ملفاً مولّداً، 246 تشغيلاً: `open` و`summary` و`pages` وأول 3 صفحات `extract` و`render` بالمستويات 0 و1 و2. المقارنة: رمز الخروج، والمحتوى، وسجل تحذيرات MuPDF | لا فرق | 0 فرق | ✅ |
| المقارنة نفسها داخل الصورة | بأعلام خدمة Compose، وglibc 2.36 | لا فرق | 0 فرق من 246 | ✅ |
| محتوى الملفات | JPX (رمادي وRGB وRGBA وبلا فضاء لون)، وJBIG2، وCCITT، وDCT (CMYK)، وICC، وIndexed، و16 بت، وSMask، وصورة 9000×9000، وخطوط CJK والعربية والبديلة، وCID غير مضمّنة، وType3، و120 خطاً مضمّناً، و600 خط، وطبقات وحواشٍ ونماذج، وA0 وصفحة 14400 نقطة، و450 صفحة، وملفات تالفة ومقطوعة، وتشفير AES وRC4 | لا فرق | لا فرق | ✅ |
| النداءات المرفوضة أثناء العمل | تتبّع `ptrace` لكل نداء بعد القفل، على 34 ملفاً × 5 عمليات | لا رفض يغيّر الناتج | المضيف: `ioctl` وحده (`ENOSYS`). الصورة: لا رفض إطلاقاً. وما عداه `ENOENT` عادي | ✅ |
| طرق هروب لم تُجرَّب | `tgkill` بمجموعتي وخيط غيري، ورايات عليا في المعاملات، وx32، و`O_PATH` ثم إعادة الفتح، و`/proc/self/root` و`cwd` و`/usr/..`، ونمط الوصول 3، وإعادة فتح `stderr` للكتابة، وخريطة مشتركة ثم `mprotect`، و`flock` و`dup2` و`splice` و`sendfile` و`pipe2` و`eventfd` و`inotify` و`timer` و`mq` و`mount` و`chroot` و`setxattr` و`seccomp` وغيرها | رفض | كلها مرفوضة | ✅ |
| ما يبقى مرئياً | `sched_getaffinity` لعملية أخرى، و`FUTEX_LOCK_PI` على رقمها، و`stat /proc/<pid>` | بيانات وصفية فقط | يعرف الابن أن رقم العملية موجود. لا محتوى ولا تأثير. من باب «البيانات الوصفية» المقبول في §3.1، وإن لم يُسمَّ فيه | ✅ |
| طلبات متزامنة | خادم حقيقي، 8 خيوط × 3 طلبات لمساحتين، و4 أبناء | كلٌّ يأخذ جوابه أو `503 busy` | كذلك (`Q`) | ✅ |
| المسارات | عربي ومسافات و`#`، ومجلد أب رابط رمزي، و`..`، واسم ليس UTF‑8 | يقرأ ملفه | كذلك (`Q`) | ✅ |
| سطر الأوامر | ملف ليس PDF، وتالف، ومشفّر | خروج 2، و`stdout` فارغ، وسطرا `stderr` | كذلك (`Q`). و`inspect` الناجح يعطي JSON نظيفاً (`L::test_ac6_the_children_of_the_command_line_are_locked_too`) | ✅ |
| فشل البدء | بلا Landlock: الخادم وكل أمر، وفي الحاوية | 78، ولا منفذ | كذلك (`L::test_ac9_*`، `C`) | ✅ |
| استبدال الملف أثناء العمل | `os.replace` بين القفل والفتح | كما قبل القفل | `422 corrupt` | 🔴 `QA‑B3‑1` |
| خط مكتوب مباشرة في موارد الصفحة | `pages` على ملف كهذا | إشارات الصفحة | `500 parse_error` مقفلاً وغير مقفل | 🔴 `QA‑B3‑2` |
| RTL/LTR و375px، والصلاحيات | لا ينطبق: خدمة داخلية بلا واجهة. وعزل المستأجرين مغطّى بـAC‑B3‑2 | — | — | — |

### 3.1 اختبارا التوقيت اللذان سقطا مرة أثناء البناء

**القفل ليس السبب.** `test_s13_a_page_at_99_percent_of_the_token_budget_is_read_quickly` و`test_s14_forty_thousand_tiny_characters_…` يعملان **داخل عملية pytest نفسها**: ينادي الأول `content_ops.scan_page` والثاني `native_text.from_rawdict`. لا ابن ولا قفل.

| الحالة | `s13` (الحدّ 12.5 ث) | `s14` (الحدّ 1.0 ث) |
|---|---|---|
| المضيف هادئ، 5 مرات | 2.5 إلى 2.8 ث | 0.26 إلى 0.29 ث |
| مع 10 حلقات مشغّلة للمعالج | 3.3 ث | 0.29 ث |
| مع 30 حلقة | 11.7 ث، ثم 14.4 ث فسقط | 1.71 ث (فوق الحدّ) |

فالاختباران يسقطان بحِمل المضيف وحده، إذا زاد على عدد الأنوية بأضعاف. السبب المرجّح للسقوط الأول حِمل المضيف. ولم أعِد إنتاج ظرفه الأصلي، فلا أجزم. ونجحا في التشغيلين الكاملين هنا.

**وكلفة القفل على ابن حقيقي** (`extract`، بالتناوب):

| الصفحة | مقفل (الوسيط) | غير مقفل (الوسيط) |
|---|---|---|
| صغيرة، 30 مرة | 0.105 ث | 0.105 ث |
| عند 50% من الميزانيات، 7 مرات | 5.053 ث | 5.058 ث |

لا فرق يُقاس.

## 4. الأخطاء المكتشفة

| # | الوصف | الشدة | خطوات إعادة الإنتاج | الحالة |
|---|---|---|---|---|
| `QA‑B3‑1` | ملف سليم يُستبدل بين القفل وفتحه فيُرفض `422 corrupt` («Permission denied»). القاعدة على inode القديم، فالجديد غير مقروء. **من هذا الـPR** | صغير، **لا يحجب** | أدناه | ✅ مغلق (`a184a07`، القسم 7) |
| `QA‑B3‑2` | `pages` يعطي `500 parse_error` لصفحة قاموس خطها مكتوب مباشرة في `/Resources` (`xref` = 0 فيرمي `xref_get_key` «bad xref»). **موجود على `master`**، فالملف `inspect.py` لم يتغيّر | صغير، **لا يحجب** هذا الـPR | أدناه | مفتوح (`backend-developer`)، متابعة |

### `QA‑B3‑1`

- **إعادة الإنتاج:** `.venv/bin/pytest --runxfail tests/unit/test_ele_parse_lockdown_qa.py -k qa_b3_1`
- **يدوياً:** ابدأ ابن `open` على `d.pdf`. بعد قفله وقبل `handle` نفّذ `os.replace("d.pdf.part", "d.pdf")` بالمحتوى نفسه.
- **المتوقع:** `page_count: 1`، كما بلا قفل. وفي `extract` بلا قفل: `503 source_changed`، وهو عابر.
- **الفعلي:** `422 corrupt` في `summary` وفي `extract`. و`extract` يرمي قبل أن يبلغ فحص الهوية.
- **النافذة:** 41 إلى 46 مللي ثانية لكل ابن (استيراد PyMuPDF)، 10 قياسات.
- **متى يقع:** العامل ينشر الملف بـ`os.replace` (`source_stager.py`). فيلزم تشغيلان لوثيقة واحدة في وقت واحد، و`take_lease` يمنع ذلك ما دام الحجز حياً. فالاحتمال ضئيل، والأثر رفض دائم.
- **المكان المشتبه:** `services/ele_parse/lockdown.py` (`_readable_rules`)، و`inspect.py` (`open_document` يحوّل كل `OSError` إلى `corrupt`).

### `QA‑B3‑2`

- **إعادة الإنتاج:** `.venv/bin/pytest --runxfail tests/unit/test_ele_parse_lockdown_qa.py -k qa_b3_2`
- **المتوقع:** إشارات الصفحة. **الفعلي:** `ValueError: bad xref` في `services/ele_parse/inspect.py` (`_fonts`، سطر `xref_get_key`)، فيصير `500 parse_error` وتُعدّ الصفحة فاشلة.

لـ`QA‑B3‑2` اختبار `xfail(strict=True)` في `Q`، يصير أحمر عند الإصلاح فيُزال الوسم. واختبار `QA‑B3‑1` صار اختباراً عادياً.

### `QA‑B3‑3` (جديد في إعادة الفحص): صغير، لا يحجب (`backend-developer`)

- **الوصف:** `inspect` و`render` من سطر الأوامر يقولان `corrupt` لملف استُبدل بين القفل والفتح. الإصلاح شمل الخادم و`extract` فقط.
- **إعادة الإنتاج:** ابن ينتظر بعد القفل (`_WAITS_AFTER_THE_LOCK` في `Q`)، ثم `os.replace` للملف بمثله، ثم `main(["inspect", path])` أو `main(["render", path, "--page", "1", "--out", dir])`.
- **المتوقع:** `source_changed`، كما في `extract`. **الفعلي:** خروج 2 وسطر `corrupt: the PDF is damaged and cannot be read`.
- **المكان:** `services/ele_parse/__main__.py` (`inspect_file`، و`_run_frame_command` في فرع `render`).
- **الأثر:** أداة مشغّل على ملف محلي. رسالة مضلّلة تزول بإعادة التشغيل، ولا أثر على العامل.

## 5. ما لم يُختبر

- `aarch64` تشغيلاً (منطق المرشّح وحده مغطّى).
- Landlock بالإصدارين 1 و2، ونواة غير نواة هذا المضيف، ومضيف CI.
- رسومات حقيقية للعميل (لم تلزم).
- خيوط `PR‑C` مع ONNX Runtime.
- `tests/integration`.

## 6. الحكم

**PASS**: البوابات خضراء، وكل معيار من `AC‑B3‑1..13` له اختبار ناجح، ولم أجد طريق هروب من القفل ولا ناتجاً يغيّره. `QA‑B3‑1` و`QA‑B3‑2` صغيران ولا يحجبان.

## 7. إعادة الفحص بعد الإعادة 1

النطاق: `git diff 6b53716..5642f77` (`a184a07` و`f353747` و`f2bc6b3`).

| المطلوب | كيف تُحقّق | النتيجة |
|---|---|---|
| ملف سليم استُبدل أو حُذف أثناء الطلب | خادم حقيقي، `summary` و`pages` و`extract` و`render`. أضفت حالة الحذف | ✅ `503 source_changed`. والطلب التالي: 200 للمستبدَل و404 للمحذوف |
| ملف تالف لم يتغيّر | `not_pdf` و`corrupt` للعمليات الأربع، و`bad_range` لـ`pages` و`extract` و`render` (أضفته) | ✅ 422 كما كان |
| سطر الأوامر | `extract` و`render` على ملف تالف، ومسبار استبدال وحذف للأوامر الثلاثة | ✅ التالف خروج 2. 🔴 `inspect` و`render` مع الاستبدال: `QA‑B3‑3` |
| عامل `src/` | ينادي `summary` و`pages` وحدهما (`ele_parse_client.py`). أضفت اختبار `source_changed` لهما | ✅ `InspectionUnavailable` (عابر) |
| سطر البدء | الخطوة الفاشلة مسمّاة، والمهلة والذاكرة بصيغة `could not check`، والرمز 78. أضفت: لا يُفتح منفذ في المهلة والذاكرة وفشل خطوة | ✅ |
| ابن الطلب عند فشل القفل | كل عملية × خمس طرق فشل (مسبار) | ✅ خروج 4، ولا جواب |
| تخطّي `int 0x80` | أحدثت العطل بشيفرة `ud2`: مع قفل سليم يتخطّى، ومع قفل يرمي أو مرشّح فارغ يسقط | ✅ لا يخفي فشل القفل |
| نصوص `INC1‑R‑17` الثلاثة | الجملة نفسها حرفياً في `08-local-runbook.md` و`deploy-server.md` و`alerts.md`. وتوافق `docs/lld-inc-1.md:2597`: الشرط باقٍ، وإغلاقه للمالك | ✅ |
| هل تسقط الاختبارات إذا أُزيل الإصلاح | نسخة خارج المستودع: بلا فحص الخادم، وبلا فحص ابن `open`، و503 دائماً، ومنفذ قبل الفحص | ✅ كلها أسقطت اختباراً |

**ملاحظة بلا رقم:** في `extract`، ملف استُبدل بعد جواب ابن `open` بملف أطول، وطُلبت صفحة بعد نهاية القديم: `422 bad_range` بلا فحص الهوية. النافذة أجزاء من الثانية، والعامل لا ينادي `extract` بعد. تُراجَع في `PR‑E`.

### 7.1 البوابات

الصورة `aizzak/ele-parse:b3-trial2`: ملفات `services/ele_parse/*.py` السبعة عشر مطابقة للفرع (SHA‑256).

```
ruff format --check .   1053 files already formatted
ruff check .            All checks passed!
mypy src                Success: no issues found in 558 source files
lint-imports            Contracts: 9 kept, 0 broken.
pytest -rs unit/arch/eval   11694 passed, 45 skipped, 1 xfailed, 7 warnings in 487.49s
test-rules.sh           SUCCESS: 31 rules found / test-rules: OK
test_ele_parse_containers.py (b3-trial2)   25 passed, 1 warning in 35.48s
```

المتخطّى كما في القسم 2. و`xfail` الباقي هو `QA‑B3‑2`. و`tests/integration` لم يُشغَّل.

**الحكم: PASS.**

</div>
