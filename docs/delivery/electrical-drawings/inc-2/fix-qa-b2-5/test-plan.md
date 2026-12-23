<div dir="rtl">

# خطة الاختبار: إصلاح `QA‑B2‑5` (مساحة الصور في الصفحات المدوّرة)

**الحكم: PASS.** لا عيوب في نطاق الإصلاح. الفرع `fix/electrical-drawings-rotated-raster`، فُحص عند `6c195f1` مقابل `master` ‏`62c74af`.

## 1. مصفوفة التغطية

| معيار القبول | الدليل | النتيجة |
|---|---|---|
| 1. النسبة واحدة عند 0 و90 و180 و270 مع `UserUnit` و`CropBox` مزاح أو أصغر | `test_the_ratio_does_not_depend_on_the_turn` (‏9 أشكال × 3 وحدات)، والمولّد في §2 | ✅ |
| 1. الدوران الموروث | أُضيف `test_a_turn_inherited_from_the_page_tree_is_undone_too` ‏(`2643a40`)، والمولّد | ✅ |
| 1. القيم عند 0 و180 مطابقة لـ`master` | المولّد: 6146 مقارنة متطابقة تماماً | ✅ |
| 2. المسح الممدود المدوّر يُصنَّف `raster` | `test_a_turned_elongated_scan_is_classified_raster`، و`test_ac3_a_full_page_scan_covers_a_turned_page` (أُزيل `xfail`) | ✅ |
| 3. ‏`PIPELINE_VERSION` ‏1.4.0 و`SERVICE_VERSION` ‏2.1.1 | `test_ele_parse_service.py` و`test_electrical_inc2_pra_qa.py` | ✅ |
| 3. لا إعادة معالجة تلقائية | فحص يدوي للكود: `pipeline_version` يُخزَّن ويُعرض فقط، ولا يُقارن بالإصدار الحالي | ✅ |

الاختبارات ليست فارغة: بوضع دالة `master` مكان الجديدة يفشل 33 اختباراً.

## 2. الفحص الاستكشافي: مرجع مستقل، نحو 60 ثانية

3073 صفحة عشوائية، كل واحدة عند الدورانات الأربعة: مقاسات عشوائية، و`MediaBox` مزاح، و`CropBox` في 1875 (قد يتجاوز `MediaBox`)، و`UserUnit` من 0.5 إلى 7.5، ودوران موروث في 893، وعدة صور في 1837، ومصفوفات صور عشوائية (دوران وقلب وميل) في 1520.

| المقارنة | أكبر فرق | مخالفات |
|---|---|---|
| حساب تحليلي من تعريف PDF (صندوق كل صورة مقصوصاً على الصفحة الظاهرة) | ‏6e‑7 | 0 |
| رسم الصفحة وعدّ البكسلات (502 حالة، صور محاذية للمحاور، كل صورة على حدة) | ‏5e‑7 | 0 |
| `master` عند 0 و180 | 0 | 0 |
| `master` عند 90 و270 | يختلف عن المرجع في 4882 من 6146 | هو العيب المُصلَح |

## 3. البوابات

```
ruff format --check .   1050 files already formatted
ruff check .            All checks passed!
mypy src                Success: no issues found in 558 source files
lint-imports            Contracts: 9 kept, 0 broken.
pytest (test_ele_parse*, test_electrical*؛ 6 أجزاء متوازية)   3938 passed, 19 skipped, 0 failed
```

- المتخطّى: 18 لحزمة الحاويات الاختيارية (`RUN_ELE_PARSE_CONTAINER_TEST=1`)، وواحد لقياس التوقيت (`RUN_ELE_PARSE_TIMING=1`).
- المجموعة الكاملة لم أُعدها. حسب مُطلق المهمة نجحت على `6c195f1` ‏(11531 passed, 38 skipped)، وما أضفته بعدها ملف اختبار فقط.
- لم أشغّل `tests/integration` ولا `test-rules.sh`، ولم ألمس أي حاوية.

## 4. العيوب

لا يوجد. خارج النطاق ومعروف: مساحات الصور المتراكبة تُجمع ولا تُوحَّد.

</div>
