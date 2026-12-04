<div dir="rtl">

# خطة الاختبار: INC‑2 `PR‑A`، النواة والقارئ المتسامح (فرع `feat/electrical-drawings-inc-2-a`، `919cbd1..744fad7` ثم اختباراتي `a6befd3`)

**المختبِر:** qa-engineer، 2026-11-26. **المرجع:** `docs/lld-inc-2.md` §2.1 (جدول `PR‑A`) و§3.2.1..3.2.4 و§3.2.6 و§3.2.7 و§5.1 (`INC2‑AC‑1` و`INC2‑AC‑2` و`INC2‑AC‑29`) و§5.2 و§5.3، و`requirements.md` للمعرّفات المذكورة. **اختباراتي:** `tests/unit/test_electrical_inc2_pra_qa.py` (560 حالة: 545 تنجح و**15 `xfail` صارمة** تسجّل ستة أخطاء، `QA‑A‑1..6`). كل الأمثلة مخترعة، وفحصتُ الفرق ولم أجد وسماً حقيقياً ولا اسم مورّد فيه (F2‑AC‑20)؛ ولم أقرأ `/home/ele-data/`.

**الحكم المختصر: FAIL.** خطآن كبيران (`QA‑A‑1` و`QA‑A‑2`) وأربعة صغار. كل البوابات خضراء، وكل بنود `AC` لها اختبار ناجح، لكن الخطأين الكبيرين ينقضان نصاً صريحاً في التصميم (§3.2.6 والغاية من DATA‑05)، وإصلاح كل منهما أسطر قليلة.

## 1. مصفوفة التغطية

الاختصارات: `S` = `tests/unit/test_electrical_inc2_shared.py` (167 حالة، المطوّر)، `P` = `tests/unit/test_electrical_profile_stored.py` (17 حالة، المطوّر)، `Q` = `tests/unit/test_electrical_inc2_pra_qa.py` (جديد)، `E` = `tests/eval/electrical/cases/identifiers.toml` (12 حالة جديدة `c287..c298`).

### `INC2‑AC‑1`: النواة

| البند من المعيار | نوع الاختبار | الملف/الاختبار | الحالة |
|---|---|---|---|
| `-X1.14` و`=A1+P2-X1.14` طرفان صالحان مفتاحهما `X1:14` | وحدة وتقييم | `S::test_inc2_ac_1_a_dot_after_a_strip_written_as_an_aspect_is_a_terminal` (6 صفوف)، `S::…_the_terminal_meets_the_same_terminal_written_with_a_colon`، `E::c287..c292`. وQA: `Q::test_inc2_ac_1_a_dotted_terminal_reads_exactly_as_its_colon_twin` (360 صفاً مولَّداً: سلاسل وشرائح وأصفار بادئة وأرقام عربية وكاملة العرض، يطابق كل حقل قراءةَ التوأم بنقطتين رأسيتين)، `Q::…_the_search_keys_are_exactly_the_llds` (جدول §3.2.1 مفتاحاً مفتاحاً) | ✅ |
| `-K5.A1` و`-X1.K5` و`-X1.14.2` لا تتغير | وحدة وتقييم | `S::…_the_shapes_next_to_it_keep_their_reading`، `E::c293..c298`. وQA: `Q::…_the_shapes_n2_leaves_alone_keep_master_reading` (14 شكلاً بالمشكلة والمفاتيح كما على `master` حرفياً، منها `-K5.1` و`+P2.1` و`-X1-14` و`-X1.14.` و`-X1..14`) | ✅ |
| N‑2: التلميحات والاصطلاحات والقوائم والنطاقات والجسور | وحدة | `Q::…_n2_follows_the_hint_and_the_conventions`، `Q::…_n2_inside_lists_inherits_like_the_colon_form`، `Q::…_n2_reads_no_range_and_no_bridge` (5 صيغ)، `Q::…_n2_tally_counts_the_members_of_a_dotted_list`، `Q::…_n2_text_flags_survive`، `Q::…_n2_hostile_text_stays_cheap`، `S::…_n2_changes_the_plain_terminal_only_not_the_bridge`، `S::…_n2_is_linear_on_hostile_text` | ✅ (مع `QA‑A‑3`: `Q::…_a_primed_point_reads_like_its_colon_twin`، `xfail`) |
| حالة في `identifiers.toml`، وM‑04 = 1.0000 | تقييم | `E` (12 حالة)، و`test_electrical_shared_parser.py::test_f3_ac_27_*` وM‑04 في الحزمة. شغّلتُ الأداة: **`M-04 = 1.0000 over 298 cases`** (286 قديمة + 12) | ✅ |
| الكميات بوحدتها الأصلية وSI | وحدة | `S::test_inc2_ac_1_a_quantity_keeps_its_unit_and_gets_an_si_value`، `…_the_si_value_is_plain_decimal_text_never_an_exponent`، `…_the_quantities_are_a_superset_of_the_rating_units`، `…_a_bad_quantities_table_is_a_rule_error`. وQA: `Q::…_quantity_values_are_exact_decimal_text` (19 صفاً: أرقام عربية وكاملة العرض ومسافة غير مكسورة وتبويب وأحرف كبيرة وأصفار بادئة و`0.001mA`)، `Q::…_what_is_no_single_quantity_is_none` (24 نصاً: إشارات وأسس وفاصلة عشرية وطول)، `Q::…_value_si_is_exact_for_random_values_and_every_unit` (3000 قيمة مقابل `Decimal`)، `Q::…_every_rating_unit_reads_as_a_quantity_and_the_si_set_is_known` | ✅ (مع `QA‑A‑2`: `Q::…_a_milli_unit_is_never_read_as_mega`، `xfail`) |
| `is_ratio_follower` (`9P99`، `9.9`، `99VA`) | وحدة | `S::test_khaa_7_*` (4). وQA: `Q::…_the_followers_of_a_ratio_are_recognised` (16)، `Q::…_other_text_is_no_follower` (22)، `Q::…_the_follower_check_is_bounded_and_total` (20,000 نص عشوائي) | ✅ |
| نطاق `wire_sequence` يفك ويحدّ | وحدة | `S::test_khaa_24_*` و`S::test_inc2_ac_1_with_a_sequence_*`. وQA: `Q::…_the_wire_order_matches_a_brute_force_model` (12,000 نطاق: ترتيب حروف غير أبجدي، النمطان، معكوس ومتساوٍ، سقف 1 و2 و5 و64)، `Q::…_the_cap_is_exact_and_checked_before_generating` (64 تمرّ و65 تُعلَّم، النمطان)، `Q::…_a_wire_range_off_the_sequence_is_none` (15 صفاً)، `Q::…_leading_zeros_pad_to_the_first_end_only`، `Q::…_a_sequence_changes_only_what_it_reads` (على كل حالات M‑04 و400 نص مولَّد: لا يتحرك إلا `<n><letter>-<n><letter>`)، `Q::…_the_tally_budget_still_bounds_a_wire_range_group` | ✅ |
| الحدود القائمة في F2/F3 لا تتراجع | وحدة وتقييم | الحزمة كلها: **10629 ناجحاً** (§2). وفرق شامل مع `master` على 1.38 مليون قراءة (§3) | ✅ |
| FR‑ID‑09: أشكال التطبيع | وحدة | `Q::…_n2_text_flags_survive` (كاملة العرض و`−` وأرقام عربية)، `S` (`-X01.14` ومفاتيحه) | ✅ |
| FR‑IDX‑01: مفاتيح الجوانب | وحدة | `S::test_aspect_keys_*` (3). وQA: `Q::…_aspect_keys_the_llds_example_and_empty`، `Q::…_aspect_keys_properties_over_random_chains` (3000 سلسلة: ≤16 ومميّزة وترتيب المفردة ثم المتتالية)، `Q::…_the_keys_of_a_real_chain_find_it` | ✅ |
| FR‑VEC‑07: المعرّفات الحتمية (من جدول `PR‑A`) | وحدة | `S::test_fr_vec_07_*` (6، منها القيم الذهبية). وQA: `Q::…_every_text_input_refuses_the_separator` (5 دوال)، `Q::…_every_number_input_is_a_plain_int_in_range` (9 قيم سيئة × 5 دوال، والحدّان 0 و2³¹‑1)، `Q::…_a_separator_in_any_text_argument_is_refused` (8 مواضع)، `Q::…_random_inputs_never_collide_across_kinds_or_fields` (40,000 مدخل، وصيغة uuid5) | ✅ |
| محمِّل القواعد يرفض الأقسام الجديدة المشوَّهة | وحدة | `S::…_a_bad_quantities_table_*`، `…_a_bad_shape_*`، `…_a_bad_mask_*`، `…_a_bad_follower_list_*`، `…_a_bad_sequence_*`. وQA: `Q::…_a_malformed_new_section_is_a_rule_error_never_another_exception` (17 مساراً × 34 قيمة تالفة)، `Q::…_the_packaged_file_is_consistent_with_its_own_new_keys` | ✅ (مع `QA‑A‑5`: `xfail`) |
| `near_miss_shape` يساوي `_OUTER` القديم | وحدة + فحص واسع | `S::test_khaa_13_*` (على 17 نصاً). وQA (خارج المستودع، هذه الجلسة): مقارنة الثابت القديم بالنمط المبني على **696,853 نصاً** (كل تركيبات أطوال المقاطع 1..5 حتى 9 مقاطع، و500,000 نص عشوائي، ومليون بنية ذيلية)، **8452 + 82,708 مطابقة إيجابية، 0 اختلاف**. ولم أضف الاختبار لأنه ثقيل؛ وفيه `S::test_khaa_13_the_built_pattern_reads_every_text_as_the_old_constant_did` للمستودع | ✅ |

### `INC2‑AC‑2`: الجسد المخزَّن

| البند من المعيار | نوع الاختبار | الملف/الاختبار | الحالة |
|---|---|---|---|
| جسد من إصدار لاحق يُقرأ ويُعاد بلا خسارة المعروف | وحدة | `P::test_a_body_from_a_later_version_reads_and_keeps_what_it_knows`، `P::…_what_the_strict_reader_wrote_the_tolerant_reader_reads_back_without_loss`. وQA: `Q::…_every_enum_value_round_trips_with_its_fingerprint` (كل قيمة لكل معدَّد، وبصمة قانونية مطابقة للصارم)، `Q::…_a_default_body_and_the_f2_bodies_keep_their_fingerprints`، `Q::…_a_future_group_is_ignored_…` (`text_recovery` و`layout` و`identifiers` و`legend` ومجهولة × 8 قيماً)، `Q::…_the_reader_never_mutates_its_input_and_is_idempotent` (6000 جسد مشوَّه عشوائياً: لا استثناء، لا تعديل للمدخل، `read(to_body(read)) == read` بالبصمة)، `Q::…_one_bad_field_costs_only_that_field` (لا خسارة جانبية إلا `vendor_library` مع `symbol_standard`، وهي الصلة الموثَّقة)، `Q::…_a_non_object_or_an_unsupported_schema_is_the_only_refusal` | ✅ |
| الأسوأ زمناً | وحدة | `P::test_a_hostile_body_costs_a_bounded_number_of_reads`. وQA: `Q::…_the_worst_case_is_a_fixed_number_of_reads` (قوائم مليونية، نص بحجم 20 مليوناً، مليون مفتاح مجهول: كلها <3 ثوانٍ؛ المقاس 0.00–0.08 ث) | ✅ (مع `QA‑A‑6`: `xfail`) |
| محوِّل المستودع يقرأ الصف بالقارئ المتسامح | وحدة | `P::test_the_repository_reads_a_stored_row_with_the_tolerant_reader`. وQA: `Q::…_the_adapter_reads_a_pattern_list_of_any_other_shape` (7)، `Q::…_the_adapter_keeps_a_future_row_and_its_fingerprint_and_rounds_confidence` | 🔴 جزئياً: `QA‑A‑1` (`Q::…_a_row_whose_pattern_list_is_null_or_a_scalar_still_reads` و`Q::…_a_row_whose_body_is_no_object_raises_only_invalid_profile`، `xfail`) |
| العميل يُرفض بمفتاح مجهول | وحدة | `P::test_the_client_reader_still_refuses_what_the_stored_reader_ignores`. وQA: `Q::…_a_future_group_is_ignored_by_the_tolerant_reader_and_refused_by_the_client` (5 مجموعات × 8 قيم، ولا يُردَّد اسم المفتاح، S‑8) | ✅ |
| تأكيد بلا جسد فوق تسمية جهد مخزَّنة يعطي 422 | وحدة (مستودعات مزيّفة) | `P::test_confirming_the_proposal_without_a_body_is_a_422_naming_voltage_labels`. وQA: `Q::…_a_refused_confirmation_writes_and_emits_nothing_and_a_retry_works` (مرتان متتاليتان: لا كتابة ولا حدث، الحالة والمهمة كما هما، ثم الجسد المحرَّر يمرّ، ثم تأكيد ثانٍ يعطي `409 electrical.job_conflict`)، `Q::…_another_tenants_document_is_not_found`، `Q::…_the_extra_aspect_check_names_its_own_field_on_confirmation`، `Q::…_checked_proposal_returns_labels_canonical_and_keeps_the_rest` | ✅ (مع `QA‑A‑4`: `xfail`) |
| قبول آلي لاقتراح ANSI فوق تسمية مخزَّنة: لا قبول ولا خطأ عامل | وحدة | `P::test_an_automatic_acceptance_is_refused_when_the_proposal_would_hide_a_label`. وQA: `Q::…_the_refusal_leaves_a_waiting_job_one_event_and_no_failure` (حدث `profile_proposed` واحد بـ`needs_confirmation=true`، لا `job.completed`، ولا `failure_code`، والاقتراح محفوظ) | ✅ |
| المسار السعيد لم يتغيّر | وحدة | `P::test_the_same_drawing_over_a_harmless_label_is_accepted_automatically`. وQA: `Q::…_the_happy_path_is_unchanged_events_and_states`، `Q::…_a_harmless_proposal_is_confirmed_without_a_body_as_on_master` (حدث واحد `job.requested`، الاقتراح كما هو في النسخة المؤكَّدة) | ✅ |

### `INC2‑AC‑29`: الوثائق الحاكمة

| البند من المعيار | نوع الاختبار | الملف/الاختبار | الحالة |
|---|---|---|---|
| وثائق `01..09` و`architecture` و`openapi` تتبع كل تغيير | مراجعة + وحدة | جدول §8 لا يطلب شيئاً في `PR‑A`، وفرق `docs/` و`.importlinter` و`pyproject.toml` = لا شيء (`git diff --stat`). `test_openapi` وكل اختبارات `tests/architecture` ضمن الحزمة الخضراء. (`status.md` للمنسّق.) | ✅ |
| 9 عقود محفوظة، بلا `ignore_imports` جديد | بوابة + وحدة | `lint-imports`: **9 kept, 0 broken**؛ `Q::test_inc2_ac_29_nine_contracts_and_the_wiretwin_floor_have_no_ignore_list`؛ و`Q::…_the_new_shared_modules_import_the_stdlib_and_shared_only` (AST على `aspects` و`quantities` و`deterministic_ids` و`groups`). تنبيه: `CLAUDE.md` يقول 8 عقود و`lld` يقول 9 (`INC2‑F‑2`، للمالك) | ✅ |
| الإصدارات تتحرك معاً | وحدة | `Q::test_inc2_ac_29_the_versions_moved_together` (`SHARED 1.5.0`، القواعد `1.3.0`، `PIPELINE 1.3.0`)، وتعديلات المطوّر في 6 اختبارات إصدار | ✅ |

**الانحرافات الثمانية التي ذكرها المطوّر:**

| # | الانحراف | الحكم | اختبار |
|---|---|---|---|
| 1 | الجسر `-X1.1~2` يبقى غير مقروء | مقبول: لا يسوء على `master` (`None` فيهما)، والتصميم لا يذكره. لكنه يخالف التوأم `-X1:14~15` (جسر صالح): ملاحظة للمالك | `Q::…_n2_reads_no_range_and_no_bridge` |
| 2 | المعرّفات الحتمية بوسم نوع، وترفض `\x1f` والسالب و`bool` و≥2³¹ | مقبول: يمنع تصادم الأنواع، والقيمة الثابتة تولّدها الأداة كما نصّ §3.2.4 | `Q::test_fr_vec_07_*` (4 اختبارات، 40,000 مدخل بلا تصادم) |
| 3 | `near_miss_shape` مقاطع؛ والتكافؤ على 17 نصاً فقط | **مقبول بعد فحص واسع**: 0 اختلاف على 696,853 نصاً (§1) | فحص خارجي، و`S::test_khaa_13_*` |
| 4 | `quantities` فوق `ratings` بالاختبار وحده؛ و`PH` وحدتها `PH` | **مقبول مع ملاحظة**: المحمِّل لا يفرض ذلك (`[ratings] units=["x"]` يمرّ في المحمِّل)، والاختبار يحرس الملف المحزوم فقط؛ و`PH` عدّ لا وحدة SI، وخارج قائمة §3.2.3 (`V A W Hz VA var m ohm`): قرار للمالك بتسجيله | `Q::…_every_rating_unit_reads_as_a_quantity_and_the_si_set_is_known` (يثبّت المجموعة) |
| 5 | قواعد الأقنعة الاختيارية مخترعة | مقبول: بيانات ومحدودة (≤6 مواضع، حرفان فقط N وA، ≤16 قناعاً) وتقرأ بالاسم فقط، والمحمِّل يرفض الشاذ | `S::test_khaa_26_*`، `Q::…_a_malformed_new_section_*` |
| 6 | الأتباع الثلاثة أسماء أشكال ثابتة | مقبول. ملاحظة: نمط الدقة `\d\.\d{1,2}[A-Z]?` أوسع من «9.9» في التصميم: `0.5A` و`0.25` و`1.5` تعدّ أتباعاً (أخفّ من خطأ لأن النص التالي لنسبة لا يكون معرّفاً أصلاً) | `Q::…_the_followers_of_a_ratio_are_recognised` |
| 7 | `SERVICE_VERSION` لم يرتفع | **صحيح**: `ele-parse` لا يستورد شيئاً تغيّر خرجه (`split_candidates` و`_tokens` كما هما؛ تحققتُ بمقارنة `tally` على 1656 نصاً: فرقان فقط، وكلاهما قائمة منقوطة N‑2 وهو المقصود)؛ وارتفع `PIPELINE_VERSION` لأن خرج `tally` يتغير | `Q::…_the_versions_moved_together` |
| 8 | القارئ المخزَّن: 128 مرحلة، و64 إسقاط عنصر | مقبول: العدد اللازم أقصاه 88 (7 حدود + 17 مفتاحاً + 64)؛ وفوق 64 عنصراً تالفاً تسقط القائمة كلها لا عنصر عنصر. ثغرة نظرية واحدة: `QA‑A‑6` | `Q::…_the_worst_case_is_a_fixed_number_of_reads` |

## 2. نتائج بوابات المشروع

كلها من `/home/AIZZAK` على الفرع `feat/electrical-drawings-inc-2-a` بعد إيداع اختباراتي (`a6befd3`)، وأنا من أعاد تشغيلها. لا `tests/integration/` (المكدّس الحيّ).

```
$ .venv/bin/ruff format --check .
1024 files already formatted

$ .venv/bin/ruff check .
All checks passed!

$ .venv/bin/mypy src
Success: no issues found in 558 source files

$ .venv/bin/lint-imports
Layered architecture (inward only) KEPT
Domain is pure (no technical imports) KEPT
Application depends on domain + framework only KEPT
Business modules do not import each other KEPT
Agents do not import each other KEPT
Agents never import API or Infrastructure KEPT
Infrastructure imported only by Composition Root KEPT
Framework does not import outer layers KEPT
WireTwin sections are independent and shared is the floor KEPT

Contracts: 9 kept, 0 broken.

$ .venv/bin/pytest tests/unit tests/architecture tests/eval -rs
10629 passed, 37 skipped, 15 xfailed, 7 warnings in 300.17s (0:05:00)
pytest exit 0

$ deploy/prometheus/test-rules.sh
  SUCCESS: 31 rules found
test-rules: OK
```

**التخطّي (37):** كلها اختيارية بعلامات بيئة، ولا مرشّح أُضيف لإخفاء شيء: 18 في `tests/unit/test_ele_parse_containers.py` (تحتاج `RUN_ELE_PARSE_CONTAINER_TEST=1`) و19 في `tests/unit/test_public_file_links_containers.py` (تحتاج `RUN_EDGE_FILES_TEST=1`). **الـ15 `xfailed`** هي كلها `xfail` صارمة لأخطائي الستة. تقرير `ruff` و`mypy` نظيفان على ملف اختباراتي.

## 3. الاختبار الاستكشافي

الأدوات: فرق مع `master` (`919cbd1`) في worktree مؤقت (أُزيل بعد الانتهاء)، وسكربتات في مجلد الجلسة المؤقت؛ التطبيق لا يعمل محلياً لهذا الـPR (لا مسار جديد)، فكل شيء على مستوى الوحدة والخدمة مع المستودعات المزيّفة.

| السيناريو | الخطوات | المتوقع | الفعلي | الحكم |
|---|---|---|---|---|
| فرق N‑2 الواسع مع `master` | 115,422 نصاً (سلاسل × شرائح × تسميات × فواصل × ذيول) × 6 سياقات (كامل، IEC، GB/T، CN، NFPA، IEC+KKS+ANSI) × تلميحان = 1,385,064 قراءة؛ مقارنة كاملة الحقول | لا قراءة صالحة تتغير؛ كل تغيير من «مرجع غير صالح/لا شيء/مجموعة غير صالحة» إلى طرف أو مجموعة صالحة | **0 قراءة صالحة تغيّرت**؛ 22,128 تغيّراً كلها إلى `valid=True` | ✅ |
| كل طرف جديد مقابل توأمه | لكل نص تغيّر إلى طرف: قراءة توأمه بنقطتين رأسيتين على `master` | الحقول نفسها | مطابق في كل الحقول؛ استثناء واحد: الشرطة العليا (`QA‑A‑3`) | 🔴 `QA‑A‑3` |
| الشرطة العليا في الطرف | `-X1.14'` و`-X1:14'` و`X1.14'` و`=A1+P2-X1.14'` | قراءة التوأمين واحدة | `-X1.14'` طرف صالح، و`-X1:14'` لا شيء (على `master` أيضاً) | 🔴 `QA‑A‑3` |
| N‑2 داخل القوائم والنطاقات | `-X1.14,15`، `-X1.14-X1.16`، `-X1.14-16`، `-X1.14~15`، `-X1.14,X2.3` | القائمة ترث، والنطاق والجسر لا يتغيران | القائمة مجموعة صالحة بعضوين `-X1.14` و`-X1.15`؛ والنطاق والجسر كما على `master` (مرجع غير صالح / لا شيء) | ✅ (والجسر ملاحظة، انحراف 1) |
| تلميحات واصطلاحات | `-X1.14` بكل تلميح؛ وبكل اصطلاح وحده | طرف مع `terminal`؛ مرجع غير صالح مع `reference_designation` كما كان؛ لا شيء مع NFPA وKKS وANSI | كذلك؛ وCN لا يقرؤه، كتوأمه | ✅ |
| STG‑01 وتقطيع الكلمات | `-X1.14` و`(-X1.14)` و`-X1.14;` و`=A1+P2-X1.14.` و`-X1.14，15` و`-X1.14、15` | مرشّح واحد، والنقطة الأخيرة جملة لا نقطة | كذلك، وعدّ `tally` عضوين للقائمة | ✅ |
| فرق `tally` | 1656 نصاً، سياقان | لا فرق إلا ما يخصّ N‑2 | فرقان: `-X1.14,15` من 1 إلى 2 في IEC (المقصود) | ✅ |
| عدائي، زمن | 20,000 نص عشوائي من ذرّات N‑2، حتى 200 حرف، ونصوص مكرّرة | لا تراجع في الزمن | 0.47 ث إجمالاً على الفرع و0.46 ث على `master`؛ الأسوأ 0.9 مللي ث | ✅ |
| الكميات: حالة الأحرف | `24kV`/`24KV`/`24Kv`، `mA`/`MA`/`Ma`، `5MM`/`5Mm` | `kV`؛ `mA` (لا `MA` وحدة)؛ `mm` | كذلك. **لكن** `5mW` ← `MW`، `5mVA` ← `MVA`، `5mvar` ← `Mvar` (خطأ بمعامل 10⁹) | 🔴 `QA‑A‑2` |
| الكميات: إدخال غريب | عربية `٢٤kV`، كاملة العرض، مسافات وتبويب، فاصلة عشرية `7,5mA`، `-24V`، `1e3V`، ≥7 أرقام، ≥4 كسور، `5Ω` | أرقام العالم تُقرأ، والإشارة والأس والفاصلة والطول فوق الحدّ `None` | كذلك، و`value_si` نص عشري صرف بلا أس ولا أصفار ذيلية في 3000 حالة عشوائية | ✅ |
| `is_ratio_follower` | 40 نصاً (الأرقام العربية، كاملة العرض، الحروف الصغيرة، الطول 17+، `100P10`، `5P1000`) | حسب التصميم | كذلك. نمط الدقة أوسع من التصميم (`0.5A` تصحّ) | ✅ (ملاحظة، انحراف 6) |
| `wire_range_members` مقابل نموذج | 12,000 نطاق: 1500 تسلسل عشوائي (1..26 حرفاً بأي ترتيب، النمطان)، سقف 1/2/5/64/10,000، معكوس ومتساوٍ، أصفار بادئة 0..3 | مطابق النموذج | 0 اختلاف؛ السقف 64 يمرّ و65 يُعلَّم ولا يُولَّد شيء (2 ميكرو ث لنطاق 2997) | ✅ |
| `wire_sequence` مقابل المحلّل بلا تسلسل | 1304 نصاً (M‑04 + تركيبات `<a>-<b>`، `~`، `,`) | يتحرك `<n><X|Y|Z>-<n><X|Y|Z>` فقط | 9 نصوص كلها بهذا الشكل | ✅ |
| `tally` وميزانية الأعضاء | 400 نطاق `1A-1Z` (26 سلكاً) تحت التسلسل | حدّ 2000 عضو يُحترم | `0 < identifiers ≤ 2000`، `tokens = 400` | ✅ |
| `aspect_keys` | 3000 سلسلة عشوائية حتى 24 جانباً، مع تكرار | ≤16، بلا تكرار، الجوانب المفردة أولاً | كذلك. ملاحظة: سلسلة ≥16 جانباً مميّزاً تفقد مفتاح السلسلة الكاملة (السقف يستهلكه المفردات) | ✅ (ملاحظة) |
| المعرّفات الحتمية | 40,000 مدخل عشوائي عبر 5 دوال؛ حقن `\x1f` في كل حقل نصي؛ رقم سالب/منطقي/عشري/≥2³¹ | بلا تصادم، ورفض `ValueError` | كذلك | ✅ |
| محمِّل القواعد: تشويه | 17 مساراً جديداً × 34 قيمة تالفة (null، نوع خطأ، أس، `NaN`، 2⁷⁰، نص مفقود/زائد) | `RuleError` فقط | `RuleError` دائماً **إلا** `ratio_followers = [{}]` ← `TypeError` | 🔴 `QA‑A‑5` |
| القارئ المخزَّن: حقل حقل | كل حقل علوي × 12 قيمة تالفة (null، منطقي، رقم، نص، قائمة فارغة، قائمة null، كائن) | الحقل التالف وحده يعود افتراضياً | كذلك، ولا أثر جانبي إلا `vendor_library` مع `symbol_standard` | ✅ |
| القارئ المخزَّن: عشوائي | 30,000 جسد مشوَّه (حتى 6 تشويهات، مع `NaN` و`inf` و10⁴⁰⁰ ونص 15 ألف حرف وقمّة بديلة وصحبة مجموعات مستقبلية) | لا استثناء، المدخل لا يتغيّر، `read(to_body(read)) == read` | 0 استثناء؛ الأسوأ 1.8 مللي ث | ✅ |
| القارئ المخزَّن: حجم | مليون عنصر تالف (`languages`، `plc_families`)، مليون تسمية، مليون مفتاح مجهول، نص 20 م.ب. | مراحل ثابتة | 0.00–0.08 ث؛ ومليون اسم نمط مجهول بمعرّف صريح 2.4 ث (في المستودع المجموعة المعروفة تأتي من الجسد نفسه فلا يقع) | ✅ |
| القارئ المخزَّن: فهرس ≥ مليون | `languages = ["en"]*10⁶ + ["fr"]` | إسقاط العنصر | `InvalidProfile: languages[1000000]: cannot be read` | 🔴 `QA‑A‑6` |
| المحوِّل: `wire_number_patterns` | الصف بقيمة `null` أو رقم أو منطقي أو عشري؛ وبجسد غير كائن | يُقرأ بالمتسامح (§3.2.6: لا يرمي إلا على `schema`) | `TypeError: 'NoneType' object is not iterable` (وللرقم والمنطقي والعشري)، و`AttributeError` للجسد غير الكائن | 🔴 `QA‑A‑1` |
| المحوِّل: قائمة غريبة العناصر | `{"a":1}`، `"sequential"`، `[1,2]`، `[None]`، `[["x"]]`، `["sequential",5]` | يُقرأ، والعنصر التالف يسقط | كذلك | ✅ |
| تأكيد بلا جسد: اقتراح بتسمية `87T` وANSI | تأكيد مرتين متتاليتين | 422 `electrical.invalid_profile` باسم `voltage_labels`، دون ترديد التسمية، بلا كتابة ولا حدث؛ الجسد المحرَّر يمرّ | كذلك؛ والتأكيد الثاني للمهمة نفسها `409 electrical.job_conflict` | ✅ |
| تأكيد بلا جسد: مستأجر آخر | سياق مساحة عمل أخرى | `NotFoundError` | كذلك | ✅ |
| تأكيد بلا جسد: `extra_aspects` | مشروع `["&"]` ثم قواعد لا تعرف `&` | 422 باسم `extra_aspects` | كذلك | ✅ |
| تأكيد بلا جسد: نمط أسلاك غير معروف للقواعد | اقتراح بـ`wire_number_patterns=["from_a_later_release"]` | 422 باسم `wire_number_patterns` | 422 باسم **`extra_aspects`** ("unknown aspect") | 🔴 `QA‑A‑4` |
| قبول آلي: الحالات والأحداث | `87T` + ANSI عتبة 0.5 مقابل `24V` | الأولى: وثيقة `PROPOSED` ومهمة `AWAITING_CONFIRMATION` وحدث واحد `needs_confirmation=true` ولا `job.completed` ولا فشل؛ الثانية: `ACCEPTED` و`SUCCEEDED` وحدثان | كذلك | ✅ |
| المسار السعيد على `master` | اقتراح عادي يُقبل | لا فشل إضافي | مطابق: `checked_proposal` هي نفسها فحوص `parse_profile` التي سبق أن مرّ بها جسد المشروع، فلا ينفرد بشيء إلا اقتراح يضيف ANSI/KKS فوق تسمية تخفيه | ✅ |
| RTL وLTR على 375px | غير منطبق | — | لا واجهة في هذا المستودع؛ والأنصاف العربية والصينية وكاملة العرض جُرّبت في المعرّفات والكميات | — |

## 4. الأخطاء المكتشفة

كلها لـ**backend** (لا أخطاء لـ frontend أو data). كل خطأ له `xfail` صارمة في `tests/unit/test_electrical_inc2_pra_qa.py`، تُنزَع علامتها عند الإصلاح. للتشغيل المباشر: `.venv/bin/pytest tests/unit/test_electrical_inc2_pra_qa.py --runxfail -k <جزء من الاسم>`.

| # | الوصف | الشدة | خطوات إعادة الإنتاج | الحالة |
|---|---|---|---|---|
| `QA‑A‑1` | **المحوِّل يقرأ `wire_number_patterns` قبل القارئ المتسامح.** صف جسده يحمل المفتاح `null` أو رقماً أو منطقياً (أو جسد غير كائن) يرمي `TypeError`/`AttributeError`، لا `InvalidProfile` ولا قراءة؛ وهذا ينقض §3.2.6 («لا يرمي إلا على `schema` غير مدعوم») وغاية `INC2‑AC‑2` (الرجوع خطوة آمن). صف واحد يكسر قراءة مشروعه كلها. المتوقع: القراءة تنجح بالافتراضي. الفعلي: `TypeError: 'NoneType' object is not iterable`. الموضع المشتبه: `src/app/modules/electrical/drawings/adapters/sql_repository.py:455` (`frozenset(str(name) for name in body.get("wire_number_patterns", ()))`). الإصلاح: اشتقاق `known` بحذر (قائمة فقط، وإلا فارغة، وجسد غير كائن ← `InvalidProfile`) | **كبير** | `_profile_version({...,"body":{"schema":1,"wire_number_patterns":None},...})` (أو `5`، `True`، `1.5`) من `sql_repository`؛ أو `.venv/bin/pytest tests/unit/test_electrical_inc2_pra_qa.py --runxfail -k "null_or_a_scalar or no_object"` | مفتوح |
| `QA‑A‑2` | **وحدة ميلّي غير موجودة في الجدول تُقرأ ميغا (خطأ بمعامل 10⁹ صامت).** `read_quantity("5mW")` ← `5000000 W` (`MW`)، و`5mVA` ← `MVA`، و`5mvar` ← `Mvar`: لأن الوحدة تُطوى بلا حالة أحرف (`by_folded`)، فتقع `mW` على `MW`. القيمة المخزَّنة (DATA‑05) تفسد بلا إنذار حين يستهلكها `PR‑E/H`. المتوقع: `None` أو `0.005`. الموضع: `src/app/modules/electrical/shared/quantities.py:53` (`rules.quantities.by_folded.get(written.upper())`). الإصلاح: لا يُطوى إلى وحدة تختلف عن المكتوبة في حرف بادئة `m`/`M` (أو يُرفض الطيّ حين تكون المكتوبة تبدأ بـ`m` صغيرة ولا تطابقها وحدة صغيرة) | **كبير** | `read_quantity("5mW", load_rules())` ← `Quantity(original='5mW', value_si='5000000', si_unit='W', unit='MW')`؛ أو `--runxfail -k milli_unit` | مفتوح |
| `QA‑A‑3` | **الشرطة العليا غير متسقة بين التوأمين.** `-X1.14'` طرف صالح (`point="14'"`، مفتاح `X1:14'`)، بينما `-X1:14'` (التوأم) و`=A1+P2-X1:14'` لا شيء (على `master` أيضاً)، لأن المسار المنقوط يقطع التسمية قبل `split_chain`. التصميم لا يذكر الشرطة العليا، فهذا اتساق لا خرق نصّ. الموضع: `src/app/modules/electrical/shared/terminals.py:120-123` (`_dotted_point` يقبل `primed=True`). الحل: إما منع الشرطة العليا في المنقوط، أو قبولها في التوأم (قرار المالك) | صغير | `PARSER.parse("-X1.14'")` مقابل `PARSER.parse("-X1:14'")`؛ أو `--runxfail -k primed_point` | مفتوح |
| `QA‑A‑4` | **`checked_proposal` ينسب كل `RuleError` إلى `extra_aspects`.** اقتراح (أو مشروع) يحمل اسم نمط أسلاك لا تعرفه القواعد (بعد رجوع إصدار مثلاً) يعطي `422 … extra_aspects: unknown aspect; known: ==, ++, &, #`، فيضلّل المستخدم والقبول الآلي لا يقبل. المتوقع: `wire_number_patterns` (ويصحّ كذلك لصيغة المرجع المتقاطع). الموضع: `src/app/modules/electrical/drawings/application/projects.py:84-88` | صغير | `checked_proposal(rules, DrawingProfile.from_stored_body({"schema":1,"wire_number_patterns":["x"]}, known_patterns=frozenset({"x"})))` ← `InvalidProfile.path == "extra_aspects"`؛ أو `--runxfail -k named_as_a_pattern` | مفتوح |
| `QA‑A‑5` | **`[ratings] ratio_followers = [{}]` يرمي `TypeError` لا `RuleError`** (عنصر غير قابل للتجزئة في `len(set(followers))` قبل فحص النوع). ملف القواعد بيانات الحزمة فلا يصل إليها عميل. الموضع: `src/app/modules/electrical/shared/rules/systems.py:410`. الإصلاح: فحص `all(isinstance(f, str) …)` قبل `set(...)` | صغير | `IdentifierRules.from_mapping(raw_with_ratio_followers_equal_to_list_of_empty_dict)`؛ أو `--runxfail -k unhashable_ratio` | مفتوح |
| `QA‑A‑6` | **فهرس العنصر التالف ≥ 10⁶ يجعل القارئ المخزَّن يرمي** `InvalidProfile: languages[1000000]: cannot be read` (النمط `\d{1,6}`). لا يقع عملياً: كل قائمة مسقوفة عند الكتابة. الموضع: `src/app/modules/electrical/drawings/domain/profile.py:120-122` (`_PATH`). الإصلاح: `\d+` | صغير | `DrawingProfile.from_stored_body({"schema":1,"languages":["en"]*10**6+["fr"]}, known_patterns=frozenset())`؛ أو `--runxfail -k millionth` | مفتوح |

**ملاحظات بلا خطأ (للمالك أو للمنسّق):**

- الجسر `-X1.14~15` غير مقروء بينما `-X1:14~15` جسر صالح، ونطاق النقطة `-X1.14-16` غير مقروء كتوأمه `-X1:14-16` (مرجع غير صالح): كلاهما لا يسوء عن `master` (انحراف 1).
- `PH` وحدتها SI هي `PH` وليست من قائمة §3.2.3؛ ومفتاح التطابق بين `[ratings]` و`[quantities]` يحرسه اختبار الحزمة لا المحمِّل.
- نمط الدقة في `is_ratio_follower` أوسع من «9.9» (حرف اختياري بعد الكسر).
- `confirm_profile` بلا جسد يحفظ `proposal.profile` كما هو ويهمل القيمة المعادة من `checked_proposal` (التسميات القانونية): لا أثر اليوم لأن التسميات المخزَّنة قانونية أصلاً.
- `tests/unit/test_electrical_shared_rules.py` وُسِّعت قائمة الاستيراد المسموح بها فيه بـ`decimal` و`uuid`: توسيع مشروع لازم للتصميم (الكميات والمعرّفات)، وليس تضعيفاً.
- `CLAUDE.md` (8 عقود) متأخر عن الواقع (9): `INC2‑F‑2`، للمالك.

## 5. الحكم

**FAIL** — البوابات كلها خضراء (10629 ناجحاً، 9 عقود محفوظة) وكل بنود `INC2‑AC‑1` و`INC2‑AC‑2` و`INC2‑AC‑29` لها اختبار ناجح، لكن خطأين كبيرين يمنعان القبول: `QA‑A‑1` (القراءة المخزَّنة تنهار على مفتاح `null`، وهي غاية `PR‑A`) و`QA‑A‑2` (وحدات ميلّي تُخزَّن ميغا بخطأ 10⁹)، ومعهما أربعة صغار (`QA‑A‑3..6`). يعاد إلى `backend-developer`؛ وبعد إصلاحها تُنزَع علامات الـ`xfail` الصارمة الست (15 حالة) وتُعاد البوابات، ولا حاجة إلى تغيير تصميم.

## 6. إعادة الفحص 1

**الرأس:** `52da534` (الإصلاحان `01c24b8` و`52da534` فوق `a6befd3`). **الحكم: PASS.** لا أخطاء جديدة، والأخطاء الستة `QA‑A‑1..6` مغلقة، والبوابات كلها خضراء.

### 6.1 التحقق من كل إصلاح بفحصي الخاص

| # | الفحص (خارج الاختبارات المثبَّتة) | النتيجة |
|---|---|---|
| `QA‑A‑1` | `DrawingProfile.stored_pattern_names` على: `None`، `[]`، `"x"`، `5`، المفتاح `null`/`5`/`"abc"`/كائن/قائمة مختلطة العناصر/صف `tuple` | لا استثناء أبداً؛ لا يُحتسب إلا عناصر القائمة النصية (`["a",1,None,["x"]]` ← `{"a"}`). والمحوِّل يستعمله فلا يرمي `TypeError` ولا `AttributeError` | ✅ |
| `QA‑A‑2` | `read_quantity` على 23 نصاً: `24KV` و`24Vdc` و`50hz` و`1Kohm` و`5MM` و`5Mm` و`5mW` و`5MA` و`3ph` ← `None`؛ `24kV` و`24VDC` و`50Hz` و`1kohm` و`5mm` و`5MW` و`3PH` وكاملة العرض والعربية ومسافة ← كما كتبت | ✅. لا شيء يقرأ ميغا من ميلّي بعد الآن |
| `QA‑A‑2` (حذف فحص التفرّد) | جدول مخصّص فيه `v` و`mV` جنب `V`: `5V`←5، `5v`←5000 (مدخل صريح)، `5mV`←0.005، `5MV` و`5mv`←`None`. وجدول فيه `mW` جنب `MW`: `5mW`←0.005، `5MW`←5,000,000، `5Mw`←`None` | **لا تصادم ولا ظلّ**: المطابقة بمفتاح القاموس نفسه حرفياً، فالمفتاحان المختلفان في الحالة وحدتان مستقلتان. لم يبق استعمال لـ`by_folded` في `src` ولا في الاختبارات. ملاحظة بلا خطأ: جدول مؤلَّف يستطيع الآن تعريف `v` بمعامل مختلف عن `V`؛ هذا بيانات الحزمة والمؤلّف، وقراءة كل منهما كما كُتبت | ✅ |
| `QA‑A‑3` | فرق N‑2 الشامل: 115,403 نصاً (115,422 مع حالات الفرع الجديدة) × 6 سياقات × تلميحان = 1,384,836 قراءة على `master` (`919cbd1`) مقابل الفرع. | **0 قراءة صالحة على `master` تغيّرت**. 18,768 تغيّراً كلها من «مرجع غير صالح/لا شيء/مجموعة غير صالحة» إلى طرف أو مجموعة صالحة (كان 22,128 قبل الإصلاح: الفرق = الأطراف ذات الشرطة العليا). وفي 3404 زوجاً منقوطاً/توأمه بنقطتين رأسيتين (منها **656 بشرطة عليا**) كل الحقول متطابقة ما عدا نص الأصل؛ ولا زوج واحد بشرطة عليا يقرأ طرفاً في جهة دون الأخرى | ✅ |
| `QA‑A‑4` | `checked_proposal` بنمط مجهول، وبنمط معروف مع مجهول، وبنمط 500 حرف، وبـ`extra_aspects` معروفة، وبكل قيمة من `CrossReferenceFormat` | `wire_number_patterns` بنص ثابت لا يردّد القيمة المخزَّنة؛ المعروف يمرّ؛ وكل قيم `CrossReferenceFormat` (5) تمرّ دون رفض كاذب (`auto` ← بلا اختيار). فرع `cross_reference_format` لا يتحقق في الواقع من الإنتاج لأن القارئ المخزَّن يحوّل غير المعروف إلى `auto`، فهو دفاع احتياطي | ✅ |
| `QA‑A‑5` | `[ratings] ratio_followers` = `[{}]`، `[[]]`، `[1]`، `[None]`، `["x"]`، `["a","a"]`، `5`، `"a"` | `RuleError` في الثمانية | ✅ |
| `QA‑A‑6` | `_drop_stored_field` بفهرس `5` و`999999999` و`10⁹` و`9×40` رقماً؛ ثم `languages=["en"]*10⁶+["fr"]`، و3 ملايين عنصر مع مليونين في `plc_families` | الفهرس الضخم يُسقط الحقل بلا تحليل ولا خطأ؛ القارئ يُرجع `{'en'}` في 0.09 ث، و`{'zh','en'}` في 0.31 ث | ✅ |

### 6.2 تعديلات المطوّر على ملفي الاختبار

- في `test_electrical_inc2_pra_qa.py`: أُزيلت 5 حالات طيّ الأحرف (`24Vdc`، `50hz`، `1Kohm`، `5MM`، `24KV`) من جدول القيم، **وحلّت محلها** `test_inc2_ac_1_a_unit_matches_only_as_written` (8 نصوص ← `None`) و`…_prefixes_that_differ_only_in_case_never_meet` (ثلاثة أزواج، وكل وحدة في الجدول بعد قلب حالتها ما لم تكن وحدة أخرى). **لم تضعف التغطية**: العقد صار الضدّ، والاختبارات الجديدة تحرسه أقوى. وأُزيلت علامات `xfail` السبع، وأضاف المطوّر `…_the_dotted_form_is_its_colon_twin_in_every_case` (10 سلاسل × 12 تسمية ولو شرطة عليا: يتحقق من النوع والصحة والجوانب ونقطة الاتصال ومفتاح البحث الأخير)، وهو يغطي ما فعله اختباري المولَّد السابق (360 صفاً) دون أن يضعفه، ويبقى `…_a_dotted_terminal_reads_exactly_as_its_colon_twin` في الملف.
- في `test_electrical_inc2_shared.py`: نُقلت `24KV` من قائمة النجاح إلى قائمة `None`، وأُزيلت صفّ حالة `v` المكرّرة من قائمة جداول الكميات السيئة (لأن الفحص حُذف عمداً). **مقبول**: لكل منهما اختبار بديل أعلاه (لا ظلّ ولا تصادم).
- عملياً: عدد الحالات انتقل من «10629 ناجحاً + 15 `xfail`» إلى «10663 ناجحاً + 0 `xfail`».

### 6.3 اختباراتي المضافة في إعادة الفحص (في `test_electrical_inc2_pra_qa.py`)

`test_inc2_ac_1_case_variant_units_in_one_table_never_shadow_each_other`، و`test_inc2_ac_2_the_stored_pattern_names_never_raise` (7)، و`test_inc2_ac_2_a_far_item_index_only_drops_the_field` (4: `9` و`999999999` و`10⁹` و`9×40`)، و`test_inc2_ac_2_every_cross_reference_format_passes_the_proposal_check`. كلها تنجح؛ وتغطّي سلوكاً لا يغطيه أي اختبار آخر (حذف فحص التفرّد، والقارئ بلا رمي، والحدّ ٩ أرقام، وعدم الرفض الكاذب).

### 6.4 البوابات (من `/home/AIZZAK`، على `52da534` + اختباراتي)

```
$ .venv/bin/ruff format --check .
1024 files already formatted
$ .venv/bin/ruff check .
All checks passed!
$ .venv/bin/mypy src
Success: no issues found in 558 source files
$ .venv/bin/lint-imports
Contracts: 9 kept, 0 broken.
$ .venv/bin/pytest tests/unit tests/architecture tests/eval -rs
10663 passed, 37 skipped, 7 warnings in 285.05s (0:04:45)   (exit 0)
$ deploy/prometheus/test-rules.sh
  SUCCESS: 31 rules found
test-rules: OK
```

التخطّي (37) هو نفسه: اختياري بعلامات بيئة (`RUN_ELE_PARSE_CONTAINER_TEST=1` و`RUN_EDGE_FILES_TEST=1`)، بلا مرشّحات. لا `tests/integration/`.

### 6.5 أخطاء جديدة

لا شيء. الانحدارات: لا (فرق `master` الكامل، والحزمة كلها). ملاحظة للمالك: الشرطة العليا في الطرف المنقوط صارت لا شيء (كتوأمه)، وهذا قرار المنسّق ومطبّق.

**الحكم: PASS.**

</div>
