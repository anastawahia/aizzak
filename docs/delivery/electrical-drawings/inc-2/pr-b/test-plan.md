<div dir="rtl">

# خطة الاختبار: INC‑2 `PR‑B`، `ele-parse` 2.0 (الاستخراج المتجهي والتصيير) (فرع `feat/electrical-drawings-inc-2-b`، `0160277..9a751c6` ثم اختباراتي)

**المختبِر:** qa-engineer، 2026-12-09. **المرجع:** `docs/lld-inc-2.md` §1.3 (صفوف `PR‑B`: فج‑37، فج‑48، F0 S‑2) و§2.1 (جدول `PR‑B`: B11..B19، BT3، BT4) و§3.1.1..3.1.3 و§3.1.5 و§3.1.6 و§5.1 (`INC2‑AC‑3` و`INC2‑AC‑4` و`INC2‑AC‑5` وحصة `PR‑B` من `INC2‑AC‑6` و`INC2‑AC‑7`، و`INC2‑AC‑29`) و§5.2 و§5.4، و`requirements.md` للمعرّفات المذكورة. **اختباراتي:** `tests/unit/test_ele_parse_prb_qa.py` (**157 حالة**: 151 تنجح و**6 `xfail` صارمة** تسجّل ستة أخطاء، `QA‑B‑1..5` و`QA‑B‑7`؛ و`QA‑B‑6` ملاحظة بلا `xfail`). كل الأمثلة مخترعة (F2‑AC‑20): لا وسم حقيقي ولا اسم مورّد ولا مشروع؛ ولم أقرأ `/home/ele-data/`؛ والمخطّطات كلها تتولّد في `tmp_path`.

**الحكم المختصر: PASS** (مشروطاً بدفعة إصلاحات صغيرة قبل `PR‑E`). البوابات كلها خضراء، وكل بند من `AC‑3` و`AC‑4` و`AC‑5` وحصتَي `AC‑6` و`AC‑7` و`AC‑29` له اختبار ناجح. وجدتُ **سبعة أخطاء كلها صغيرة** (لا حاجب ولا كبير)، ستة منها لا تظهر إلا مع ملف عدائي أو طلب مشوَّه، وواحد (`QA‑B‑3`) يصيب ملفاً سليماً: رابط إلى ملف آخر يُقرأ «انتقالاً داخل هذا المستند». والسبب في عدم الحجب أن العامل يعيد الطلب صفحةً صفحةً حين يفشل المدى (النموذج نفسه في `__main__._inspect_range` وفي INC‑1)، فالصفحة وحدها تسقط في الحالات الخمس التي يفشل فيها الطلب كله (`QA‑B‑1` و`QA‑B‑2` و`QA‑B‑4` و`QA‑B‑5` وأثر النص الكثيف في §3).

## 1. مصفوفة التغطية

الاختصارات: `X` = `tests/unit/test_ele_parse_extract.py` (المطوّر، 42 حالة)، `R` = `test_ele_parse_render.py` (10)، `F` = `test_ele_parse_frames.py` (9)، `S` = `test_ele_parse_service.py` (الإضافات: عقد المخطط 2، حدود العمليات، الطفل الحقيقي، الخادم، الواجهة)، `C` = `test_ele_parse_containers.py` (اختياري، يتخطى دون `RUN_ELE_PARSE_CONTAINER_TEST=1`)، `Q` = `tests/unit/test_ele_parse_prb_qa.py` (جديد، لي).

### `INC2‑AC‑3`: البدائيات

| البند من المعيار | نوع الاختبار | الملف/الاختبار | الحالة |
|---|---|---|---|
| خط ومستطيل ومنحنى ومغلق ومتقطع ولون وسماكة | وحدة (PDF مولَّد) | `X::test_ac3_a_line_a_rectangle_a_curve_and_their_properties`، `X::test_ac3_a_path_closed_by_its_operator_gets_a_closed_marker` | ✅ |
| الإحداثيات بعد CTM والدوران والقص ضمن 0.01 pt | وحدة مع **مرجع مستقل** | `X::…_a_page_turned_ninety_degrees_*` (90° فقط). وQA: `Q::test_ac3_coordinates_match_an_oracle_for_every_rotation_with_an_offset_crop_box[0/90/180/270]`: مرجع مكتوب من قواعد PDF (لا من الشيفرة) على صفحة `CropBox` غير صفرية (`[100 440 420 700]`)؛ خط ومستطيل ومنحنى بنقطتَي تحكم، لكل دوران، ضمن 0.01 pt. وفي المحاولة الاستكشافية وجدتُ أن أداة الرسم في PyMuPDF نفسها تضع الرسم خارج الصندوق المقصوص مع الدوران، فكتبتُ المحتوى خاماً | ✅ |
| القص: ما خرج يسقط وما قطع يُقصّ ويُعلَّم، والمنحنى يبقى كاملاً ويُعلَّم | وحدة | `X::test_ac3_the_crop_box_cuts_a_line_and_flags_it_and_drops_what_is_outside`. وQA: `Q::test_ac3_what_leaves_the_page_is_cut_flagged_or_dropped[0/270]` (مستطيل وخط وخط خارجي ومنحنى وخط داخلي: العدد والرايات والحدود على صفحة مدوّرة 270° أيضاً) | ✅ |
| الطبقة (OCG) | وحدة | `X::test_ac3_the_ocg_layer_travels_with_the_primitive` | ✅ |
| عضوية XObject والمحتوى المعلَّم صحيحة حين يساوي العدد، وصفر و`unavailable` وإلا | وحدة | `X::test_ac3_xobject_membership_*`، `X::…_marked_content_membership_*`، `X::…_a_count_that_differs_*`، `X::…_the_scan_counts_*`. وQA: `Q::test_ac3_an_independent_reader_decodes_the_bundle_exactly_as_the_docstring_says` (عمودا `xobject` و`mc` يشيران إلى جدول المجموعات نفسه بنوعَين `x` و`m`، وعدد أعضاء الشكل المتكرر = 8) | ✅ |
| معرّف البدائية حتمي في تشغيلين | وحدة + عملية حقيقية | `X::test_ac3_the_ids_are_built_from_values_that_do_not_change_between_runs`، `X::…_two_runs_give_byte_identical_*`. وQA: `Q::test_ac3_ac7_two_processes_under_different_hash_seeds_give_the_same_bytes` (ثلاثة أطفال حقيقيين بـ`PYTHONHASHSEED` = 0 و1 و`random`: حزمة البدائيات وJSON الصفحة (بعد تصفير `extract_ms`) وإطار التصيير متطابقة بايتاً)، `Q::…_the_only_field_of_page_json_that_changes_between_runs_is_a_timing`، والفريدة `(seq, item)` داخل `Q::…_an_independent_reader_*` | ✅ |
| **عقد الحزمة `EPP1`** (انحراف 1: يستهلكه `PR‑E`) | وحدة، قارئ مستقل | `Q::test_ac3_an_independent_reader_decodes_*`: قارئ كتبتُه من الـdocstring وجدول §3.1.3 وحدهما، يفكّ كل كتلة بـ`decompressobj` محدودة بالطول الخام المعلن (لا قنبلة ضغط)، ويتحقق أن الأطوال المضغوطة تساوي ما بعد الرأس بلا زيادة، وعرض كل عمود = `n × width`، ومجاميع الجداول، والفهارس داخل الجداول، ورايات خمسة بتّات | ✅ |
| docstring الحزمة يطابق الشيفرة | وحدة | `Q::test_ac3_the_docstring_and_the_code_describe_the_same_bundle` (الرأس `<4sIIIIII` = 28 بايت، الكتل `<II`، `COLUMNS` يساوي جدول LLD بالاسم والنوع، والعرض = `array.itemsize` على هذه المنصة) | ✅ |
| صفحة فارغة حزمة صالحة | وحدة | `Q::test_ac3_an_empty_page_is_a_valid_bundle` | ✅ |

### `INC2‑AC‑4`: النص المتجهي

| البند من المعيار | نوع الاختبار | الملف/الاختبار | الحالة |
|---|---|---|---|
| الحرف والكلمة والزاوية واللون | وحدة | `X::test_ac4_characters_words_angle_and_colour` | ✅ |
| مدوّر 37° ومعكوس وعمودي `wmode` ومتراكب | وحدة (PDF وقواميس يدوية) | `X::test_ac4_a_line_rotated_thirty_seven_degrees_*`، `X::…_text_pointing_left_*`، `X::…_a_line_written_against_its_direction_*`، `X::…_vertical_writing_*`، `X::…_a_character_drawn_twice_*` | ✅ |
| معرّف مركّب لا يُقسم | وحدة | `X::test_ac4_the_pieces_of_one_tag_*`. وQA: `Q::test_ac4_the_text_angle_follows_the_pages_rotation[0/90/180/270]` (`=A1+P2-K5.3/7` سطر واحد، والزاوية 0 و270 و180 و90 بحسب دوران الصفحة)، `Q::test_ac4_a_tag_next_to_chinese_text_stays_whole` | ✅ |
| الأحرف الخفية لا تخرج (`NFR`/DATA‑06: تُعدّ فقط) | وحدة | `X::test_ac4_control_and_format_characters_never_reach_the_output`. وQA: `Q::test_ac4_hidden_characters_are_dropped_counted_and_never_emitted` (على PDF حقيقي: `U+200B` و`U+202E` و`U+2063`: النص `-K5=A1+P2`، و`hidden_characters = 3`، ولا محرف `Cc`/`Cf` في أي حقل) | ✅ |
| CID بلا ToUnicode منطقته `garbled`، والصفحة المشوّهة لا تدخل نصاً | وحدة | `X::test_ac4_a_cid_font_without_tounicode_makes_its_region_garbled`، `X::…_private_use_and_unmapped_*`، `X::…_a_short_or_mostly_sound_line_*`، `X::…_the_same_font_with_its_map_*` | ✅ |
| الحدود مُعلَّمة لا صامتة | وحدة | `X::test_ac4_the_limits_on_lines_and_characters_are_flagged_not_silent`. وQA: `Q::test_ac4_the_character_cap_is_flagged_and_the_page_stays_readable` (60 سطراً × 500 حرفاً: ≤ 20,000 حرف في `spans`، والعلم `chars`، والأسطر كاملة النص) | ✅ |
| فج‑37: نصّان فوق بعضهما يبقيان سطرين ويُعلَّم التراكب | وحدة | `X::test_ac4_two_texts_over_each_other_*`، `X::…_crossing_texts_at_two_angles_*` | ✅ |

### `INC2‑AC‑5`: الروابط وإعادة الاستعمال والخطوط البديلة

| البند من المعيار | نوع الاختبار | الملف/الاختبار | الحالة |
|---|---|---|---|
| روابط الصفحة والوجهات المسماة والإشارات المرجعية تخرج ولا تُفتح | وحدة | `X::test_ac5_links_named_destinations_bookmarks_are_read_and_nothing_is_opened` (لا يتحقق فعلاً من عدم الفتح)، `X::…_a_link_on_a_rotated_page_*`، `X::…_the_outline_comes_once_*`. وQA: `Q::test_ac5_hostile_link_targets_are_read_as_text_and_nothing_is_opened` (`javascript:` و`file:///etc/passwd` وعنوان وصلة وصول إلى بيانات السحابة و`named` و`goto`، و`socket.connect` و`create_connection` و`Popen` و`os.system` كلها تفشل الاختبار إن نودي أيٌّ منها) | ✅ |
| نصوص الملف تُنظَّف وتُحدّ (`contract.clean`) | وحدة | `Q::test_ac5_strings_that_come_from_the_file_are_cleaned_and_bounded` (روابط 512 وحواشٍ 1024 وعناوين 256 حرفاً، بلا `Cc`/`Cf`، ومستويات الإشارات المرجعية) | ✅ |
| رابط إلى ملف آخر لا يُقرأ انتقالاً داخلياً | وحدة | `Q::test_ac5_a_link_into_another_file_is_not_a_goto_of_this_document` | 🔴 `QA‑B‑3` (`xfail`) |
| مجموعات متطابقة تُكتشف (فج‑37، FR‑VEC‑06) | وحدة | `X::test_ac5_identical_circles_*`، `X::…_a_form_used_twice_*` | ✅ |
| الحواشي (فج‑48: ink وfreetext وstamp) | وحدة | `X::test_ac5_ink_freetext_and_stamp_annotations_are_listed` | ✅ |
| كل خط غير مضمَّن موسوم (NFR‑I18N‑04) | وحدة | `X::test_ac5_every_font_that_is_not_embedded_is_marked_substituted` | ✅ |

### `INC2‑AC‑6`: العزل (حصة `PR‑B`)

| البند من المعيار | نوع الاختبار | الملف/الاختبار | الحالة |
|---|---|---|---|
| `too_complex` قبل النداء `get_cdrawings()` | وحدة (تجسّس على النداء) | `X::test_ac6_a_page_past_the_content_cap_*`، `X::…_past_the_element_budget_*`، `X::…_the_elements_mupdf_returned_*`، `X::…_a_path_with_too_many_items_*`، `X::…_the_content_is_measured_in_chunks_*`. وQA على **طفل حقيقي**: `Q::test_ac6_a_real_child_judges_a_page_past_the_content_cap_and_serves_its_neighbour` (محتوى 70 MiB مفكوكاً في ملف < 1 MB: الصفحة 1 `{"page_no":1,"failed":"too_complex"}` وحدها، والصفحة 2 سليمة، والعنوان الداخلي لا يظهر في الجواب) | ✅ |
| الجواب لا يعيد نصاً من الملف | وحدة + خادم حقيقي | `Q::test_refusals_never_echo_what_the_file_contains` (ملفات مشفّر وغير PDF وتالف و`bad_range` للاستخراج والتصيير، بـ20 تكراراً لوسم في المحتوى والبيانات الوصفية: `detail` من الجمل الثابتة الأربع فقط، والوسم غائب عن الأجوبة وعن `stdout` و`stderr` للخادم) | ✅ |
| 507 وتفشل الصفحة وحدها | وحدة + طفل حقيقي | `S::test_a_tiny_memory_limit_stops_the_real_child`، `S::test_the_real_extract_child_runs_under_rlimit_as`، `S::test_a_child_killed_by_a_signal_is_a_507_*`. وQA: `Q::test_ac6_a_decompression_bomb_in_a_filter_chain_is_a_page_verdict_or_a_507` | 🔴 `QA‑B‑5` (`xfail`: 500 لا 507 ولا `too_complex`) |
| الابن تحت `RLIMIT_AS` وبلا ملفات | وحدة + طفل حقيقي | `S::test_the_real_child_answers_an_extract_with_a_frame_under_its_limits`، `S::test_a_child_with_the_extract_limits_cannot_write_a_file`، `S::test_the_limits_per_operation_are_the_ones_of_the_design`. وQA: `Q::test_ac6_a_real_render_child_fits_a_64_megapixel_page_in_its_memory_limit` (صفحة 14400 × 14400 pt تحت 1024 MiB) | ✅ |
| الابن بلا شبكة | بنية + مسح الاستيراد + حاوية اختيارية | `test_compose_electrical_profile.py::test_ele_parse_is_on_the_internal_network_alone` (القائم)، و`C` (اختياري). وQA: `Q::test_ac29_ac6_the_modules_that_run_in_the_child_have_no_network_process_or_app_import[10 وحدات]` (AST: لا `socket` ولا `ssl` ولا `urllib` ولا `http` ولا `subprocess` ولا `ctypes` ولا `app`)، `Q::test_ac29_the_parent_server_never_imports_pymupdf` | ✅ (العزل الشبكي نفسه للحاوية: يدوي/اختياري، §2) |
| الجواب الأكبر من السقف يقتل الابن | وحدة + طفل حقيقي | `S::test_an_answer_past_the_operations_cap_kills_the_child_and_is_a_500` (طفل بديل). وQA: `Q::test_ac6_the_answer_cap_is_enforced_on_the_real_child` (استخراج حقيقي بسقف 2,000 بايت: 500 `parse_error` في أقل من 30 ث) | ✅ |
| حدود الجسم 16 KiB/4 KiB | واجهة | `S::test_the_body_limit_is_4_kib_*`. وQA: `Q::test_contract_the_body_limits_are_exact_at_the_boundary` (16,384 تُقرأ و16,385 تُرفض، و4,096 و4,097 للعمليتين القديمتين)، `Q::test_contract_a_bad_content_length_is_a_400_and_never_a_hang[5]`، `Q::test_contract_a_deeply_nested_body_is_a_400` | 🔴 جزئياً: `QA‑B‑7` (`xfail`) |
| قائمة الصفحات 1..8 تصاعدية بلا تكرار | وحدة | `S::test_extract_request_is_validated_by_the_contract`. وQA: `Q::test_contract_extract_refuses_a_bad_page_list[16]` و`…_accepts_the_edges` و`…_refuses_what_the_contract_does_not_name[20]` (ومنها `NaN` و`inf` و`True` و`1.0` وأسماء الخيارات)، `Q::test_contract_render_*` (`levels` و`page`)، `Q::test_contract_the_file_is_one_pair_of_ids_and_nothing_else[11]` | ✅ |
| حدود الإطار (الطول والبصمة وعدد الأجزاء وحجم الرأس) | وحدة | `F::*` (9). وQA: `Q::test_frames_every_truncation_of_a_frame_is_refused_with_the_frame_error_alone` (كل البادئات)، `Q::test_frames_random_damage_*` (600 تشويه بذرة ثابتة: لا استثناء غير `FrameError`)، `Q::test_frames_a_forged_entry_is_refused[23]` (اجتياز مسار `..` و`/abs` و`//` و`\\` وNUL وطول 65 وأرقام عربية وطول سالب/منطقي/10³⁰ وبصمة بأحرف كبيرة…)، `Q::test_frames_a_forged_header_is_refused[6]`، `Q::test_frames_the_reader_bounds_what_a_header_may_claim` (طول معلن 2⁴⁰ لا يُخصَّص)، `Q::test_frames_the_writer_keeps_the_header_under_its_bound_*` (320 جزءاً) | ✅ |
| F0 S‑2: ميزانية العناصر والمحتوى | وحدة | انظر أعلاه. وQA: `Q::test_ac6_far_away_lines_and_rectangles_are_cut_not_overflowed` | ✅ (مع `QA‑B‑1` و`QA‑B‑2` و`QA‑B‑4`، أدناه) |

### `INC2‑AC‑7`: التصيير (حصة `PR‑B`)

| البند من المعيار | نوع الاختبار | الملف/الاختبار | الحالة |
|---|---|---|---|
| ثلاثة مستويات مربعات ≤ 1,024 | وحدة | `R::test_ac7_levels_zero_and_one_come_in_tiles_of_at_most_1024_pixels`، `R::…_level_two_is_a_request_of_its_own_at_200_dpi`، `R::…_the_tiles_put_back_together_are_the_drawing`. وQA: `Q::test_ac7_a_page_that_fits_the_cap_keeps_the_exact_dpi_and_the_grid_is_complete` (A0 عمودية 2384 × 3370 عند 200 dpi، 62 MP: dpi وscale بلا تخفيض، الشبكة كاملة بأسماء `L2/rNNNcNNN.png`، كل مربع ≤ 4 MiB) | ✅ |
| سقف 64 MP | وحدة + طفل حقيقي | `R::test_ac7_the_pixel_cap_lowers_the_resolution_and_the_header_says_so`، `R::…_the_cap_of_the_design_is_64_million_pixels`. وQA: `Q::test_ac6_a_real_render_child_fits_a_64_megapixel_page_in_its_memory_limit` (طفل حقيقي: `width × height ≤ 64,000,000`، و`dpi < 200`، و`cols × rows` = عدد الأجزاء ≤ 320) | ✅ |
| دوران الصفحة | وحدة | `R::test_ac7_the_pages_rotation_is_applied`. وQA: `Q::test_ac7_a_turned_page_swaps_the_tile_grid_and_stays_deterministic[90/270]` | ✅ |
| الحتمية | وحدة + عمليات | `R::test_ac7_two_runs_give_byte_identical_frames`، وQA: اختبار البذور أعلاه (إطار التصيير داخله) | ✅ |
| خط CJK البديل | وحدة | `R::test_ac7_a_font_that_is_not_embedded_is_drawn_with_the_builtin_cjk_font` | ✅ |
| الروابط الموقّعة و`no-store` | — | `PR‑E` (خارج هذا الطلب) | — |

### `INC2‑AC‑29`: الوثائق الحاكمة

| البند من المعيار | نوع الاختبار | الملف/الاختبار | الحالة |
|---|---|---|---|
| 9 عقود محفوظة، بلا `ignore_imports` جديد | بوابة + وحدة | `lint-imports`: **9 kept, 0 broken**؛ `git diff 0160277..HEAD --stat` لا يمسّ `.importlinter` ولا `pyproject.toml` ولا `docs/` ولا `docker-compose.yml` ولا `Dockerfile`؛ `Q::test_ac29_the_import_contracts_and_the_service_version_moved_together` (9 عقود، `SERVICE_VERSION == "2.0.0"`، `SCHEMAS == (1, 2)`، `OP_LIMITS` = أربع عمليات) | ✅ |
| وثائق `01..09` و`openapi` تتبع كل تغيير | مراجعة | جدول §8 لا يطلب شيئاً من `PR‑B`؛ و`test_openapi` وكل اختبارات `tests/architecture` ضمن الحزمة الخضراء. (`status.md` للمنسّق، ولم ألمسه.) | ✅ |
| الخدمة لا تستورد المنصة | وحدة | `Q::test_ac29_nothing_of_the_service_reaches_into_the_platform` | ✅ |

## 2. نتائج بوابات المشروع

كلها من `/home/AIZZAK` على الفرع `feat/electrical-drawings-inc-2-b` بعد إضافة ملف اختباراتي، وأنا من شغّلها. لا `tests/integration/` (المكدّس الحيّ).

```
$ .venv/bin/ruff format --check .
1035 files already formatted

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

$ .venv/bin/pytest -rs tests/unit tests/architecture tests/eval
10915 passed, 37 skipped, 6 xfailed, 7 warnings in 320.70s (0:05:20)
pytest exit 0

$ deploy/prometheus/test-rules.sh
  SUCCESS: 31 rules found
test-rules: OK
```

**التخطّي:** 37 كلها اختيارية بعلامات بيئة ولم يُضَف مرشّح لإخفاء شيء: 18 في `tests/unit/test_ele_parse_containers.py` (حاوية `ele-parse` الحقيقية، تحتاج `RUN_ELE_PARSE_CONTAINER_TEST=1`) و19 في `tests/unit/test_public_file_links_containers.py` (تحتاج `RUN_EDGE_FILES_TEST=1`). والـ6 `xfailed` هي أخطاء `QA‑B` الصارمة. الاختبارات الجديدة: 10,915 ناجحاً مقابل 10,629 في دورة `PR‑A` (الفرق مطوّر `PR‑B` واختباراتي).

**ملاحظة بوابات:** `mypy src` لا يغطّي `services/` ولا `tests/` (النطاق كما في `CLAUDE.md`)، فالنوع في `services/ele_parse` لا تحرسه بوابة؛ والشيفرة مُعلَّمة بالأنواع على كل حال، وكلا `ruff` يغطيها.

## 3. الاختبار الاستكشافي

الأدوات: سكربتات في مجلد الجلسة المؤقت، وكل الـPDF تتولّد بـPyMuPDF؛ التطبيق لا يعمل محلياً لهذا الـPR (لا مسار جديد في المنصة) فكل شيء على مستوى `child.handle` والطفل الحقيقي (`sandbox.run_child_frame` بحدود `OP_LIMITS`) وخادم `ele-parse` على منفذ محلي. لا واجهة في هذا المستودع، فاختبار RTL/LTR عند 375px غير منطبق؛ وجرّبتُ النص العربي والصيني وكامل العرض في الاستخراج.

| السيناريو | الخطوات | المتوقع | الفعلي | الحكم |
|---|---|---|---|---|
| الهندسة مقابل مرجع | 4 دورانات × `CropBox` غير صفرية، خط ومستطيل ومنحنى ومضلّع مغلق بمحتوى خام | ضمن 0.01 pt | مطابق، والمضلّع أربعة خطوط وعلامة مغلق (النوع 5) | ✅ (`Q`) |
| حتمية بين العمليات | ثلاثة بذور `PYTHONHASHSEED` (0 و1 و12345 و`random`)، 300 دائرة ومستطيل ونص وخط بيزيه ورابط | بايتات متطابقة | حزمة البدائيات 29,808 بايتاً وإطار التصيير متطابقان؛ JSON الصفحة متطابق إلا `extract_ms` (انحراف 2) | ✅ (`Q`) |
| `get_cdrawings` الضخم | محتوى 70 MiB مفكوك بـFlate (ملف أقل من 1 MB) في طفل حقيقي | `too_complex` للصفحة وحدها | كذلك | ✅ (`Q`) |
| قنبلة ضغط بسلسلة مرشّحات | `[/FlateDecode /FlateDecode]` تفك 192 MiB (ملف ~300 بايت)، أو 3 GiB | `too_complex` أو 507 | `stream_size` يبتلع استثناء MuPDF («compression bomb detected») ويعيد 0، ثم `page.read_contents()` يرمي `RuntimeError` غير معالج: خروج 4، **500 `parse_error` للطلب كله** (الصفحة السليمة المجاورة تسقط أيضاً) | 🔴 `QA‑B‑5` |
| اختناق نظام الأنماط | 20,000 عرض خط مختلف ثم 70,000 | خطي | `_intern` بحث خطي: 2.4 ث ثم **22.5 ث** (يتجاوز 15 ث فيصير 504 للطلب كله) والنتيجة `too_complex` متأخرة | 🔴 `QA‑B‑1` |
| ميزانية المقطّع ثغرتها | (أ) 16.7 مليون `q Q` (64 MiB، ملف 100 KB)؛ (ب) نموذج `Do` يُستدعى 3000 مرة ونموذج 5 MB فراغات (ملف **5.7 KB**) | `too_complex` أو فشل سريع | (أ) 25 ث من المعالج، (ب) **504 بعد 15 ث**: العدّاد يحسب المعاملات لا المعاملات (operators) ولا البايتات المفكوكة تراكمياً، والنموذج يُفكّ ويُقطَّع من جديد عند كل استدعاء (§3.1.3: «≤ 64 MiB محتوى مفكوك» للمسح كله) | 🔴 `QA‑B‑2` |
| منحنى بنقاط تحكم بعيدة | `10 10 m 3e7 5 2e1 4e7 50 50 c S` | صفحة بلا انهيار | `OverflowError` من `array('i')` (مئويات النقطة > 2³¹)، **500** للطلب كله؛ الخط والمستطيل يُقصّان فلا يحدث لهما ذلك (`Q::…_far_away_lines_and_rectangles_*`) | 🔴 `QA‑B‑4` |
| رابط إلى ملف آخر | `LINK_GOTOR` (ملف `other.pdf`، الصفحة 1) | لا يُقرأ انتقالاً داخلياً | `kind: "goto"`، `page: 1` أو 2، `dest: null`: يضيع اسم الملف ويظهر كانتقال داخل المستند | 🔴 `QA‑B‑3` |
| روابط عدائية | `javascript:` و`file:///etc/passwd` وعنوان `169.254.169.254` و`named` و`goto`، مع منع `socket` و`Popen` | تُقرأ نصاً ولا يُفتح شيء | كذلك. `file:` يُقرأ `launch` بوجهة `/etc/passwd` (MuPDF) | ✅ |
| نصوص الإشارات والحواشي | عنوان بـ`‮` و`​` و`\n` و1000 حرف؛ حاشية بـ3000 حرف؛ رابط 700 حرف | نظيفة ومحدودة | 256 و1024 و512 حرفاً بلا `Cc`/`Cf` | ✅ |
| صفحات بصناديق شاذة | `MediaBox` صفري وسالب ومقلوب و1e30 و0.05 pt و100000 pt، `Rotate` = 45 و−90، `CropBox` خارج `MediaBox`، بلا `MediaBox`؛ استخراج وتصيير `[2]` و`[0,1]` في طفل حقيقي | لا انهيار | كلها تنجح في أقل من 0.5 ث؛ 100000 pt يُخفَّض إلى 64 MP (`dpi` 5.75) | ✅ |
| تصيير صفحة كثيفة | 200,000 مسار على 14400 × 14400 pt، ثم مليون منحنى (ملف 27 MB) | تحت الحدّ | الأولى 3.8 ث وذاكرة ~134 MB؛ الثانية: `[2]` ← **504** عند 30 ث، و`[0,1]` ← نجاح عند الحدّ (لا فحص تعقيد قبل التصيير: الحماية زمنية فقط، حسب التصميم) | ✅ (ملاحظة) |
| إدراج XObject عميق وتكراري | سلاسل بعمق 11 و12 و13 و40، تفرّع 3 × 8 و2 × 14، نموذج يستدعي نفسه ونموذجان متبادلان | `unavailable` من العمق 12، بلا تعليق | عمق 11 يبقى `exact`؛ ما فوقه والدورات `unavailable` فوراً؛ 6561 بدائية في 0.47 ث؛ `(seq, item)` فريدة | ✅ |
| محتوى مشوَّه | `q` متداخلة ×300، `Q` زائدة، بايتات عشوائية، `1e38`/`1e400`، `BI` بلا `EI`، سلسلة غير مغلقة، عرض سالب، `[0 0] 0 d`، `Do` لشيء غير موجود | لا استثناء | 12 حالة كلها تُرجع إطاراً. (33 مليون `q` متداخلة: `RuntimeError` من MuPDF بعد 24 ث، يلتقي مع `QA‑B‑2`) | ✅ |
| نص كثيف | 300,000 سطر من حرف واحد؛ و50,000؛ وسطر من 5,000 حرف؛ و300,000 رسم للحرف نفسه في المكان نفسه | مدروس | 300 ألف: **507 بعد 13 ث** (ذاكرة)؛ 50 ألفاً: `too_complex` (JSON الصفحة > 4 MiB: **`spans` بلا سقف عدد** وأحرف `lines` خارج سقف 20,000)؛ سطر 5000 حرف يُقصّ نصه صامتاً إلى 4096 (`truncated` فارغ)؛ التكرار في المكان نفسه 2.2 ث | ✅ ملاحظة `QA‑B‑6`: غير مخالف للنص |
| عربي وRTL | سطر بحروف عربية بخط DejaVu، ترتيب بصري كما يكتبه منتج PDF عادة | النص بالترتيب المنطقي | MuPDF يعيد الأحرف بالترتيب المنطقي (أصولها تتناقص)، فيعدّه `_orient` «معكوساً» ويقلبه إلى الترتيب البصري ويضع `mirrored: true` (`مرحبا` ← `ابحرم`). المخططات إنجليزية وصينية (NFR‑I18N‑02، D‑20) والعربية للواجهة فقط، فلا أخالف نصاً؛ يُسجَّل للمالك | ملاحظة (`QA‑B‑6`) |
| المسار الحالي: 15 KB من `[` | `POST /extract` بجسم `b"[" * 15000` | 400 | `RecursionError` في معالج الخيط، **لا جواب** (الاتصال يُغلق)، والخادم يبقى حياً. وهذا المسار الجديد لأن 4 KiB للعمليتين القديمتين لا تكفي لتجاوز عمق المحلّل | 🔴 `QA‑B‑7` |
| خادم بعد أجسام عدائية | `[`×15000 و`{`×15000 وUTF‑8 تالف وNUL و`NaN` ثم `GET /health` | يبقى حياً | `200` | ✅ (`Q`) |
| `Content-Length` | `-1` و`abc` و`1e3` ومسافة و20 رقماً | 400 | 400 `bad_request` ولا انتظار | ✅ (`Q`) |
| ضغط الذاكرة والزمن عند سقف العناصر | 100,000 مسار (200 ألف عنصر) ثم 700,000 (1.4 مليون عنصر، تحت سقف 1.5 مليون) في طفل حقيقي | تحت حدود الطفل | 2.5 ث و247 MB؛ ثم **14.1 ث و1397 MB** من 15 ث و1536 MiB: صفحة عند 93٪ من سقف العناصر تستهلك 94٪ من مهلتها و91٪ من ذاكرتها | ✅ ملاحظة (تعايُر الحدود، للمالك والتصميم) |

## 4. الأخطاء المكتشفة

الشدة بمقياس الطلب (حاجب / صغير). **لا حاجب.** المالك حسب التوجيه: كلها `backend` (`services/ele_parse`).

| # | الوصف | الشدة | خطوات إعادة الإنتاج | الحالة |
|---|---|---|---|---|
| `QA‑B‑1` | تدوير جدول الأنماط بحث خطي، فتكلفة N نمطاً مختلفاً O(N²). صفحة فيها نحو 55 ألف عرض خط مختلف (ملف < 3 MB) تتجاوز مهلة الصفحة (15 ث) فتصير 504 للطلب كله؛ وبلا مهلة تنتهي بـ`too_complex("table")` بعد 22 ث. المشتبه: `services/ele_parse/primitives.py:_intern` (`table.index(value)`، السطران 266–268) | صغير (ملف عدائي؛ والعامل يعيد الصفحة وحدها) | `Q::test_ac6_distinct_styles_are_interned_in_constant_time` (20,000 نمط: 2 ث، والمطلوب < 0.5 ث). يدوياً: `c = b"".join(b"%f w 0 0 m 1 1 l S\n" % (0.001 + i*0.0001) for i in range(70000))` في صفحة، ثم `child.handle({"op":"extract",…})`: 22.5 ث. الإصلاح: قاموس من `tuple(value)` إلى الفهرس | مفتوح (`xfail` صارمة) |
| `QA‑B‑2` | حدّ «≤ 64 MiB محتوى مفكوك» (§3.1.3) يُطبَّق لكل مجرى لا للمسح كله، والمعاملات (operators) خارج ميزانية المعاملات (operands). فملف 5.7 KB (نموذج `Do` فيه 5 MB فراغات يُستدعى 3000 مرة) يُفكّ ويُقطَّع 15 GB فيصير **504 بعد 15 ث**؛ وصفحة 64 MiB من `q Q` (ملف 100 KB) تأخذ 25 ث من المعالج. المشتبه: `content_ops.py:_Scanner._invoke` (`xref_stream` عند كل استدعاء، السطران 247 و262) و`_Scanner.run`/`_operator` (لا عدّ للمعاملات `operators`) | صغير (ملف عدائي، والمهلة تحصره) | `Q::test_ac6_the_scan_reads_at_most_the_decoded_content_budget_in_total`: 400 استدعاء لنموذج 300 KiB ← 122,882,400 بايت مقطَّعة > 67,108,864. وسكربت الدليل: `_page(b"/F Do\n"*3000)` ونموذج `b" "*5_000_000` عبر `sandbox.run_child_frame` ← `ContractError 504`. الإصلاح: ميزانية بايتات تراكمية للمسح (أو تخزين مؤقت لفكّ كل نموذج مرة) وعدّ كل رمز | مفتوح (`xfail` صارمة) |
| `QA‑B‑3` | رابط `GoToR` (النوع 5 في PyMuPDF: ملف آخر + صفحة منه) يُعرَّف `goto` مع `page` من الملف الآخر، ويضيع اسم الملف (`dest: null`)؛ فيبدو انتقالاً إلى الصفحة 1 من **هذا** المستند. يصيب ملفاً سليماً. المشتبه: `links.py:LINK_KINDS = {…, 5: "goto"}` (السطر 27) و`_link_json` (السطر 52) | صغير (بيانات خاطئة صامتة؛ يستحق الإصلاح قبل أن يبني `PR‑E` إحالات متقاطعة عليها) | `Q::test_ac5_a_link_into_another_file_is_not_a_goto_of_this_document`. يدوياً: `page.insert_link({"kind": pymupdf.LINK_GOTOR, "from": Rect(10,10,50,25), "file": "other.pdf", "page": 1})` على مستند من صفحتين ثم أعد فتحه واستخرج: `{'kind': 'goto', 'page': 2, 'dest': None}`. الإصلاح: وسم `launch` بوجهة اسم الملف (أو إسقاطه) | مفتوح (`xfail` صارمة) |
| `QA‑B‑4` | منحنى (أو رباعي) يُبقى كاملاً ونقاط تحكمه أبعد من ~2.1×10⁷ pt يرمي `OverflowError` من `array('i')` (المئويات تتجاوز 2³¹) فيخرج الطفل بـ4 و**500 `parse_error` للطلب كله**؛ والخط والمستطيل لا يتأثران لأنهما يُقصّان. المشتبه: `primitives.py:_row` (السطران 282 و295: `_hundredths` بلا حدّ) و`_other_shape` | صغير (ملف عدائي) | `Q::test_ac6_a_curve_with_absurd_control_points_does_not_crash_the_page`. يدوياً: محتوى صفحة `10 10 m 30000000 5 20 40000000 50 50 c S` ثم `child.handle({"op":"extract",…})` ← `OverflowError: signed integer is greater than maximum`. الإصلاح: حصر المئويات في نطاق i32 أو إسقاط البدائية، أو `too_complex` للصفحة | مفتوح (`xfail` صارمة) |
| `QA‑B‑5` | مجرى محتوى بسلسلة مرشّحات تفكّ أكثر مما يطيقه MuPDF («compression bomb detected»، عند نحو 128 MiB مفكوكاً فما فوق) لا يعطي `too_complex` ولا 507: `content_ops.stream_size` يبتلع الاستثناء ويعيد 0 (يعامل المجرى فارغاً)، ثم `page.read_contents()` في `scan_page` يرمي `RuntimeError` غير معالج ← **500 `parse_error`** للطلب كله، وتسقط معه الصفحات السليمة. وينقض نصّ AC‑6 الحرفي («`too_complex` قبل النداء أو 507»). المشتبه: `content_ops.py:stream_size` (الـ`except Exception: return 0` عند السطرين 102–103) و`scan_page` (`page.read_contents()` عند السطر 276) | صغير (تؤول إلى فشل الصفحة بعد إعادة العامل؛ لكن الرمز خاطئ) | `Q::test_ac6_a_decompression_bomb_in_a_filter_chain_is_a_page_verdict_or_a_507` (صفحتان، الأولى `zlib.compress(zlib.compress(b" "*192MiB))` بـ`/Filter [/FlateDecode /FlateDecode]` في ملف ~300 بايت): `ContractError 500 parse_error`. الإصلاح: إن فشل القياس فهو فوق الحدّ (`limit + 1`) فتصير الصفحة `too_complex`؛ والتقاط `RuntimeError` حول `scan_page` | مفتوح (`xfail` صارمة) |
| `QA‑B‑6` | ملاحظتان في النص، لا تخالفان نصاً صريحاً: (أ) عدد `spans` بلا سقف (سقف 20,000 يخصّ أحرفها فقط) وأحرف `lines[].chars` خارج السقف، فصفحة بـ50 ألف سطر من حرف واحد تصير `too_complex` بالحجم لا `truncated`؛ والـ300 ألف تنتهي 507 (ذاكرة) بعد 13 ث. (ب) سطر أطول من 4096 حرفاً يُقصّ نصه صامتاً (`MAX_TEXT_CHARS`) و`stats.truncated` فارغ. (ج) الأسطر العربية/العبرية الخالصة تُقلَب إلى الترتيب البصري ويُوسم `mirrored: true`. المشتبه: `native_text.py:from_rawdict` (السطر 665) و`_line_json` و`_orient` | ملاحظة (لا `xfail`) | انظر الصفوف المقابلة في §3؛ للقرار: هل يُحدّ عدد `spans` ويُدرج `line_text` في `truncated`، وهل تُستثنى النصوص RTL الخالصة من `_orient` | يُنظر فيه مع المالك |
| `QA‑B‑7` | جسم JSON من 15,000 حرف `[` (أقل من 16 KiB) يمرّ فحص الحجم فيرمي `json.loads` `RecursionError` (ليس `ValueError`): المعالج لا يجيب (الاتصال يُغلق دون استجابة) ويطبع تتبعاً على `stderr`؛ والخادم يبقى حياً. المسار القديم (4 KiB) لا يبلغ العمق. المشتبه: `app.py:_read_json` (`except ValueError` وحده، السطر 230) | صغير | `Q::test_contract_a_deeply_nested_body_is_a_400`. يدوياً: `curl --data-binary "$(printf '[%.0s' $(seq 15000))" http://127.0.0.1:8090/v1/documents/extract` ← لا استجابة. الإصلاح: `except (ValueError, RecursionError)` | مفتوح (`xfail` صارمة) |

**الإصلاحات المقترحة بترتيب الكلفة:** `QA‑B‑7` (سطر)، `QA‑B‑5` (بضعة أسطر)، `QA‑B‑3` (سطران)، `QA‑B‑4` (حصر القيمة)، `QA‑B‑1` (قاموس)، `QA‑B‑2` (ميزانية تراكمية). وحين تُصلَح يُزال وسم `xfail` من الاختبار المقابل (الصارم يفشل بـ`XPASS` ليذكّر).

## 4.1 انحرافات المطوّر الاثنا عشر

| # | الانحراف | الحكم | اختبار / ملاحظة |
|---|---|---|---|
| 1 | تخطيط `EPP1` من تعريف المطوّر (جدول الأعمدة غير محدّد في LLD) | **مقبول**. الـdocstring يطابق الشيفرة حرفياً (الرأس `<4sIIIIII` والكتل `<II` و17 عموداً ثم ثلاثة جداول JSON) وقارئ مستقل فكّه بلا غموض. ملاحظة توثيق: الـdocstring يحيل إلى `primitives.COLUMNS` للأنواع والأعراض ولا يسرد العرض بالبايت؛ على `PR‑E` أن يأخذها من جدول LLD §3.1.3 (وأفرضها اختبار `Q`: `itemsize`) | `Q::test_ac3_an_independent_reader_*` و`…_the_docstring_and_the_code_*` |
| 2 | `page_json` ليس حتمياً بايتاً بسبب `extract_ms` و`recognize_ms` | **مقبول**. الحقل الوحيد المتغير هو `stats.extract_ms` (و`recognize_ms` صفر الآن)؛ والحزمة والمربعات متطابقة بايتاً بين عمليات وبذور مختلفة. على `PR‑E` ألّا يبصم `page_json` كاملاً للمقارنة | `Q::…_the_only_field_of_page_json_*` |
| 3 | الرأس يضيف `levels` و`tile` و`page`؛ أسماء `p{n}.json` و`p{n}.epp1` و`L{level}/r{row:03d}c{col:03d}.png`؛ القارئ يرفض `..` والمطلق | **مقبول**. وسّعتُ رفض الأسماء إلى 23 صيغة (`//`، `\\`، NUL، `.hidden`، فارغ، 65 حرفاً، أرقام عربية…) كلها `FrameError`. ملاحظة لـ`PR‑E`: القارئ لا يرفض **تكرار** `(page, kind, name)`؛ فليتحقق العامل من الفرادة | `Q::test_frames_a_forged_entry_is_refused[23]` |
| 4 | الخدمة لا تُصدر معرّفات؛ `(seq, item)` ووحدة `item` هي u16 فمسار فوق 65,535 عنصراً `too_complex` | **مقبول**. صحيح بالتصميم (معرّف البدائية `primitive_id` يُحسب في العامل §3.2.4)، والمسار الطويل جداً مجرد صفحة حكم عليها؛ وعلامة المغلق `item = len(items)` تبقى ≤ 65,535. الفرادة اختُبرت على صفحة بـ6561 بدائية ونماذج متداخلة | `Q::…_an_independent_reader_*`، `X::test_ac6_a_path_with_too_many_items_is_too_complex` |
| 5 | علامة «مغلق» حين ينتهي المسار حيث بدأ (PyMuPDF 1.28 يعيد `closePath` خطأً) | **مقبول**، مع ملاحظة: مسار `m l l` الذي يعود إلى نقطة بدايته دون `h` يحمل العلامة أيضاً (خط ذهاباً وإياباً يُعدّ «مغلقاً»)؛ لا خطر والعلامة تصف الشكل | `X::test_ac3_a_path_closed_by_its_operator_*`، `Q` (المضلّع بعلامة النوع 5) |
| 6 | القص على مستطيل الصفحة المعروض وحده؛ المنحنى والرباعي يبقيان كاملين ومعلَّمين؛ بلا مكدّس قصّ المسار | **مقبول مع `QA‑B‑4`**: بقاء المنحنى كاملاً يفتح باباً لقيم بعيدة تفيض i32. وبلا تطبيق قصّ المسار يُحتسب ما يقصّه المنتج ظاهراً من الرسم: يلزم تسجيله في M‑29 أو للمالك | `Q::…_what_leaves_the_page_is_cut_flagged_or_dropped[0/270]` |
| 7 | طبقة OCG للنص صفر دائماً (`rawdict` لا يكشفها) | **مقبول**. طبقة الرسم تعمل، والنص لا طبقة له؛ يُذكر لفج‑48 (طبقات OCG المسمّاة تخصّ الحواشي) | `X::test_ac3_the_ocg_layer_travels_with_the_primitive` |
| 8 | فرع الثنائيات CJK لم يُبنَ (INC2‑R‑9)؛ `garbled.why` = `unmapped` أو `pua` | **مقبول** بنص LLD §3.1.4 («وإن تعذّر مصدر… يُترك هذا الفرع ويُذكر في M‑29»). يجب أن يرد في M‑29 | `X::test_ac4_private_use_and_unmapped_*` |
| 9 | فوق 1,500 سطر أو 20,000 حرف تبقى الصفحة وتُوسم `stats.truncated` بدل `too_complex` | **مقبول**. LLD §3.1.3 يعطي الحدين بالصيغة «≤» ويقول إن «الصفحة فوق حدود §3.1.6» هي ما يعود موسوماً `too_complex`، والأسطر والأحرف ليست من §3.1.6؛ ثم إن وسم القصّ أصدق من إسقاط الصفحة. بشرط ملزم لـ`PR‑E`: صفحة `stats.truncated` غير فارغة تذهب `needs_review` ولا تُعدّ كاملة. والثغرة في تعريف السقف نفسه (عدد `spans` وأحرف `lines`) مسجّلة في `QA‑B‑6` | `Q::test_ac4_the_character_cap_is_flagged_*`، `X::test_ac4_the_limits_on_lines_and_characters_*` |
| 10 | المسح يتوقف عند 2,000,000 معامل ← `attribution: "unavailable"`؛ والصور المضمّنة (`BI`) ← `unavailable` | **مقبول** (نصّ §3.1.3: لا عضوية مخمَّنة)، مع `QA‑B‑2`: المعاملات (operators) خارج العدّ. جرّبتُ `BI` بلا `EI` فلا انهيار | `X::test_ac3_a_count_that_differs_*` |
| 11 | `Retry-After` على `busy` وحدها لا على `503 recognizer_unavailable` | **مقبول**. الانتظار لا يأتي بنموذج (والاختبار القائم يؤكّده)، وLLD §3.1.1 لا يطلب ترويسة | `S::test_extract_with_recognition_is_a_503_*` |
| 12 | `OpLimits` اكتسب `range_cap_s` بقيمة افتراضية؛ و`OP_LIMITS` فيه أربع عمليات | **مقبول**: يطابق جدول §3.1.6 (`extract` 1,536 MiB و15 ث و300 ث؛ `render` 1,024 MiB و30 ث و60 ث). غياب `extract_ocr` و`scan` مقصود (`PR‑C`). والتعايُر بين سقف العناصر والمهلة/الذاكرة في §3 (صفحة عند 93٪ من السقف: 14.1 ث و1397 MB) ملاحظة للمالك | `S::test_the_limits_per_operation_*` |

**التخطّي المتوقّع في PR‑B:** لا شيء جديد، و`C` يتخطى كما في الدورات السابقة.

## 5. الحكم

**PASS** — كل البوابات خضراء، وكل `AC` من `PR‑B` (3 و4 و5 وحصتا 6 و7 و29) له اختبار ناجح، ولا حاجب ولا كبير؛ والأخطاء السبعة `QA‑B‑1..7` صغيرة (ستة `xfail` صارمة وملاحظة)، وعلى المنسّق أن يدفعها للمطوّر في دفعة واحدة قبل `PR‑E`، و`QA‑B‑3` أولها لأنه يصيب ملفاً سليماً.

## 6. إعادة الفحص 1 (بعد دفعة الإصلاح الأولى، `e7fd944..f157365`)

**المختبِر:** qa-engineer، 2026-12-09. **الحكم: PASS.** لا حاجب ولا كبير. وجدتُ خطأً صغيراً جديداً واحداً (`QA‑B‑8`، `xfail` صارمة في `tests/unit/test_ele_parse_prb_qa2.py`) وملاحظة زمنية واحدة (`QA‑B‑9`، بلا `xfail` لأن قياس الزمن غير حتمي). كل أمثلتي مخترعة، ولم أقرأ `/home/ele-data/`، ولم ألمس `tests/integration`.

### 6.1 إغلاق أخطاء الجولة الأولى

| الخطأ | الحالة | الدليل |
|---|---|---|
| `QA‑B‑1` (فهرسة الأنماط خطية) | مغلق | `Q::test_ac6_distinct_styles_are_interned_in_constant_time` ينجح بعد رفع `xfail`؛ واختبارا المطوّر `qa1_*` |
| `QA‑B‑2` (ميزانية المسح التراكمية) | مغلق من حيث الحساب، وملاحظة زمنية في `QA‑B‑9` | `Q::test_ac6_the_scan_reads_at_most_the_decoded_content_budget_in_total` ينجح؛ ونموذج `Do` المكرّر يُعدّ في كل استدعاء |
| `QA‑B‑3` (رابط `GoToR`) | مغلق | `Q::test_ac5_a_link_into_another_file_*` ينجح، واختبار المطوّر `qa3_*` (النوع `gotor`، `dest` اسم الملف) |
| `QA‑B‑4` (فيض i32 في المنحنى) | مغلق | `Q::test_ac6_a_curve_with_absurd_control_points_*` ينجح؛ و`_hundredths` تُحصر وتُعلَّم (بتّ 0). **ثغرة الاختبار أُغلقت:** اختبار المطوّر لـMediaBox يكتب `3e7` وهو ليس رقم PDF فتعود الصفحة إلى Letter فلا يبلغ الحصر أبداً (ينجح على `e7fd944` أيضاً). كتبتُ `QA2::test_qa_a_huge_media_box_clamps_a_line_the_clip_cannot_cut` بـ`30000000` فعلاً: يفشل على `e7fd944` (`OverflowError`) وينجح الآن (`x1 = 2**31-1` والبتّ 0 مرفوع) |
| `QA‑B‑5` (قنبلة ضغط بسلسلة مرشّحات) | مغلق | `Q::test_ac6_a_decompression_bomb_in_a_filter_chain_*` ينجح (`too_complex` أو 507) |
| `QA‑B‑6` (أ) سقف `spans` (ب) `line_text` مقصوص | مغلق | `RW::test_qa6_*` (`truncated` يقول `spans` و`line_chars` و`line_text`)؛ (ج) RTL لم يُصلَح بقرار المالك، كما طُلب |
| `QA‑B‑7` (`RecursionError` في الجسم) | مغلق | `Q::test_contract_a_deeply_nested_body_is_a_400` ينجح |

**هل اختبارات الدفعة (`RW` = `test_ele_parse_prb_rework.py`، 79 حالة) تفشل على `e7fd944`؟** نسختُ الملف إلى شجرة عمل على `e7fd944` وشغّلتُ كل حالة وحدها بمهلة 60 ث: **66 تفشل + 1 تتجاوز المهلة (`test_s2_a_long_run_of_digits…`: ReDoS في `_NUMBER`) = 67**، مطابق لما قاله المطوّر. والـ12 التي تنجح على القديم حرّاس سلبية مشروعة (خمس حالات «الأرقام ما زالت أرقاماً»، وحالتا fill/stroke لمسارين مختلفين، وفشلا الذاكرة اللذان ما زالا ينهيان الطلب، وثلاث حالات CLI صحيحة قبلاً، واختبار MediaBox الفارغ لأنه يكتب `3e7`). خلاصة: كل بند من المراجعة (`#1..#12`) والأمنية (`S‑1..S‑7` وقسم القارئ من `S‑10`) له اختبار يمارسه فعلاً، عدا اختبار MediaBox الذي أغلقتُ ثغرته أعلاه.

### 6.2 الفحص الاستكشافي على الشيفرة الجديدة

| المحاولة | النتيجة |
|---|---|
| fuzz تفاضلي لدمج `fs` | **نحو 3,700 صفحة عشوائية** (بحذر: الجزء الأول منها فيه حالة `BMC` بين fill وstroke) (f، S، B، b، f*، fS للمسار نفسه ولمسار مختلف، عبر `q`، Sf، n) كل مسار في قسم موسوم بـx مميّز: **صفر خطأ إسناد**، و**100% دقيقة** (`exact`). والحالة الوحيدة التي تعود `unavailable` هي fill ثم stroke للمسار نفسه تفصل بينهما `BMC` (MuPDF يدمجهما عبر الوسم والمسح لا): آمنة (لا إسناد مخمَّن) ونادرة. صارت اختباراً: `QA2::test_qa_the_fill_stroke_merge_model_never_misattributes_and_stays_exact` (300 صفحة بزرع ثابت؛ يفشل على `e7fd944`) |
| عمق التداخل | عمق 12 دقيق، عمق 13 `too_complex`: `QA2::test_qa_forms_nested_to_the_depth_bound_*` (يفشل على `e7fd944`) |
| نماذج عادية: نموذج يُستدعى 1,500 مرة، ونموذج بوالدين | دقيق، وعدد البدائيات صحيح: `QA2::test_qa_a_form_used_many_times_*` (لا أخطاء كاذبة بـ`too_complex`) |
| صفحة نص مزدحمة (1,400 سطر + 5 أسطر مكتوبة فوق غيرها) | تُوجد الأزواج الخمسة كلها بلا وسم `overlaps` في `truncated`: `QA2::test_qa_a_busy_page_keeps_every_real_overlap_*` |
| نص صيني/يوناني عادي | يمرّ دون U+FFFD ولا U+2215: `QA2::test_qa_ordinary_unicode_text_*` |
| `#2F` و`#20` داخل الاسم | `A∕B` (U+2215) و`Fm x`، دقيق: `QA2::test_qa_a_name_with_an_escaped_slash_*` |
| اسم نموذج بـبايتات UTF‑8 (`/#E5#9B#BE`) | **`attribution: "unavailable"`**: يقرأ المسح الاسم latin‑1 فيصير غير الذي يعيده PyMuPDF (`图`) فلا يجد النموذج. آمن لكنه فقدان إسناد، ويسبق الدفعة (يصيب `e7fd944` أيضاً): `QA‑B‑8` |
| ميزانيات قرب العتبات، زمن الصفحة (حدّ 15 ث للصفحة) | 15.9 مليون رمز: 14.3 ث (قرب الحد)؛ 16.1 مليوناً: `too_complex` بعد نحو 17 ث CPU؛ 500 ألف عنصر: 12.4 ث؛ مليون عنصر: **504**؛ نموذج 2 KB × 3,000 استدعاء (450 ألف مسار): 12–15 ث (ينجح أو 504 بحسب الحمل). لا تراجع قياساً بـ`e7fd944` (12.8 ث و12.1 ث لنفس الحالتين) | 
| الحتمية | الاختبارات الحتمية عبر العمليات وبذور التجزئة في `Q` تنجح؛ لا تغيير |

### 6.3 الأخطاء الجديدة

| # | العنوان | الشدّة | الإعادة | المتوقع / الفعلي | المشتبه | الحالة |
|---|---|---|---|---|---|---|
| `QA‑B‑8` | اسم نموذج بـبايتات غير ASCII يُقرأ latin‑1 فلا يُتبع النموذج | صغير (آمن: `unavailable`، لا إسناد خاطئ؛ وجد قبل الدفعة) | صفحة محتواها `/#E5#9B#BE Do` ومصدّر `XObject` بالاسم نفسه، ثم `extract`. الاختبار `QA2::test_qa8_a_form_named_with_utf8_bytes_is_followed` | المتوقع `attribution: "exact"`؛ الفعلي `unavailable` لأن `get_page_xobjects` يعيد `图` والمسح يطلب `å\x9b¾` | `services/ele_parse/content_ops.py:_decode_name` (`decoded.decode("latin-1")`): جرّب UTF‑8 ثم latin‑1 كاحتياط | مفتوح (`xfail` صارمة) |
| `QA‑B‑9` | عتبات ميزانية المسح لا تُبلَغ داخل مهلة الصفحة (ملاحظة، بلا `xfail`) | صغير (ملاحظة) | `b"1 w " * 8_050_000` في صفحة (ملف ضئيل) ثم `extract` عبر `sandbox.run_child_frame` بحدود `extract` الحقيقية: المسح وحده 14–18 ث على هذا المضيف (نحو مليون رمز/ث)؛ و`b"0 0 m 1 1 l S\n" * 1_000_000`: 504 بعد 15 ث | الميزانية تبلغ 16 مليون رمز / 1.5 مليون عنصر؛ المتوقع `too_complex`، الفعلي 504 للصفحة (والعامل يعيدها وحدها) بسبب أن عمل المسح وMuPDF يتجاوز 15 ث قبل بلوغ العتبة. الأثر: الصفحة الضخمة المشروعة (فوق نحو 600 ألف عنصر) تسقط بـ504 لا بـ`too_complex` ولا فرق في النتيجة العملية؛ لكن `PR‑E` يجب ألا يفترض أن كل فشل ثقيل يأتي بالرمز `too_complex` | `content_ops.ScanBudget` (`max_tokens`, `max_elements`) مقابل `sandbox.OP_LIMITS["extract"].page_wall_s` | للمنسّق: إما خفض العتبتين إلى ما يبلغه المسح في ~5 ث، أو قبول الـ504 وتوثيقه في LLD §3.1.6 |

### 6.4 تغطية AC بعد الدفعة

لم يتغير شيء في مصفوفة §1: `AC‑3` و`AC‑4` و`AC‑5` وحصتا `AC‑6` و`AC‑7` و`AC‑29` كلها ✅ (اختباراتها القديمة تنجح، ومعها اختبارات الدفعة وملفي `QA2`). بند `AC‑5` «رابط إلى ملف آخر» و`AC‑6` «قنبلة المرشّحات» و«فيض i32» انتقلت من 🔴 إلى ✅.

### 6.5 البوابات (من `/home/AIZZAK`، دون تغيير `addopts`)

```
$ .venv/bin/ruff format --check .
1037 files already formatted

$ .venv/bin/ruff check .
All checks passed!

$ .venv/bin/mypy src
Success: no issues found in 558 source files

$ .venv/bin/lint-imports
...
Contracts: 9 kept, 0 broken.

$ .venv/bin/pytest -rs tests/unit tests/architecture tests/eval
11007 passed, 37 skipped, 1 xfailed, 7 warnings in 533.71s (0:08:53)

$ deploy/prometheus/test-rules.sh
  SUCCESS: 31 rules found
test-rules: OK
```

التخطّي هو نفسه (37 اختيارية بعلامات بيئة: 18 حاوية `ele-parse` و19 روابط الملفات العامة)، والـ`xfailed` الواحد هو `QA‑B‑8`.

### 6.6 الحكم

**PASS**: البوابات خضراء، الأخطاء السبعة السابقة مغلقة (عدا قرار المالك في `QA‑B‑6` (ج))، ولا حاجب ولا كبير. الخطآن الجديدان صغيران ولا يمنعان `PR‑E`.

## 7. إعادة الفحص 2 (بعد دفعة الإصلاح الثانية، `9065e8b..fc70aa3`)

**المختبِر:** qa-engineer، 2026-12-10. **اختباراتي الجديدة:** `tests/unit/test_ele_parse_prb_qa3.py` (18 حالة: 15 تنجح و3 `xfail` صارمة لـ`QA‑B‑10`). وعدّلتُ في ملفي `test_ele_parse_prb_qa.py` اختبار الحدود وحده (انظر §7.4). كل الصفحات مخترعة في `tmp_path` أو في مسار مؤقت، ولم أقرأ `/home/ele-data/`.

### 7.1 إغلاق الخطأين السابقين ومطابقة اختبارات الدفعة

| البند | النتيجة |
|---|---|
| `QA‑B‑8` (اسم نموذج UTF‑8) | **مغلق**: أزال المطوّر `xfail` من `QA2::test_qa8_a_form_named_with_utf8_bytes_is_followed` وهو ينجح (`attribution: exact`)؛ وعدد `xfailed` في البوابة كان 1 وصار 3، كلها `QA‑B‑10` الجديدة |
| `QA‑B‑9` (العتبات لا تُبلَغ داخل مهلة الصفحة) | **مغلق**: `1 w` × 8.05 مليون ومليون مسار صارا `too_complex` في أقل من نصف المهلة (`rework2::test_qa9_*` تنجحان)؛ وقياساتي القريبة من الحد في §7.3 |
| هل تفشل اختبارات `rework2` (61 حالة) على `9065e8b`؟ | استخرجتُ `9065e8b` بـ`git archive` إلى مجلد مؤقت وشغّلتُ الملف على شيفرته: **46 تفشل و15 تنجح** (المطوّر قال 45). الـ15 حرّاس مشروعة (حالات «ما زالت تُقرأ» وفحوص الأعداد والـCLI التي كانت صحيحة) |
| LLD 0.3 §3.1.8 مقابل الشيفرة | مطابق: العتبات 500,000 و4,000,000 و100,000 في `ScanBudget`؛ قيم `truncated` الثمانية (`lines, chars, spans, line_chars, line_text, overlaps, overlay, chars_raw`) كلها في الشيفرة؛ والمسح يفشل مغلقاً قبل `get_cdrawings()` |

### 7.2 صفحات مشروعة كثيفة (خطر الحجب الزائد)

كل الصفحات A1 (2384×1684) مولَّدة بلا أي ملف حقيقي، ومعها صفحة ثانية سليمة. المسار: `child.handle` الحقيقي على هذا المضيف وحده (دون حمل متزامن).

| الصفحة | العناصر | بايتات النص (مقابل 100,000) | الزمن | الحكم |
|---|---|---|---|---|
| مخطط كثيف: 60,000 سلك بأربعة مقاطع، 300 استدعاء لنموذجين (رمز 40 عنصراً)، 9,000 تسمية من 8 أحرف، صندوق عنوان، صورتان إحداهما بألفا، 30 حاشية `freetext` بتيارات مظهر | 192,830 (282,720 بدائية بعد التقسيم) | 90,190 (**90%**) | 4.4 ث | **تُقرأ، `attribution: exact`**، والجارة تُقرأ؛ اختبار `test_legit_a_dense_a1_page_*` |
| مثلها بـ20,000 سلكاً و3,000 تسمية | 62,000 تقريباً | 18,000 | 0.7 ث | تُقرأ، `exact` |
| 50,000 سلك و5,000 تسمية | 162,720 بدائية | 50,000 | 2.5 ث | تُقرأ |
| كل الميزات: خط Type 3 لـ40 تسمية، صورة مضمنة `BI`، SMask فوق 300 تعبئة، 30,000 سلك، 4,000 تسمية | أكثر من 100,000 | نحو 40,000 | أقل من 8 ث | **تُقرأ** (لا `too_complex`)، و`attribution: unavailable`؛ **ونفس النتيجة على `9065e8b`** (فحصتُ: صفحة بـ`BI` وصفحة بخط Type 3 وصفحة بـSMask كلها `unavailable` قبل الدفعة أيضاً؛ وصفحة بحاشية `/AP` وصفحة بصورة ألفا `exact` قبلها وبعدها): لا تراجع في الإسناد |
| 12,000 تسمية من 8 أحرف (96,000 بايت حقيقي) | 192,600 | **100,010: `too_complex`** | 0.7 ث | تُحجب: انظر `QA‑B‑10` و`QA‑B‑11` |
| 15,000 تسمية من 6 أحرف (90,000 بايت حقيقي) | 192,600 | 100,008: `too_complex` | 0.7 ث | تُحجب |

**الخلاصة:** ميزانية العناصر (500,000) لا تحجب أي صفحة واقعية (أثقل صفحة حقيقية مقيسة في LLD 98,168 عنصراً، أي نحو خُمس الحد). **ميزانية النص هي الأقرب إلى الحجب**: صفحة بنحو 11,000 تسمية قصيرة تتجاوزها، لأن المسح يعدّ كل فاصل `(` `)` من الفواصل ضمن «البايتات» (`QA‑B‑10`)، ولأن خطوط CID ذات البايتين (`Identity‑H`) تضاعف بايتات كل حرف، وكتابة الحرف حرفاً بـ`TJ` تضاعفها ثلاثاً. القدر الذي يتسع في الميزانية: 8,300 تسمية من 10 أحرف بـ`Tj` عادي، **نحو 5,500 تسمية من 8 أحرف بخط CID ثنائي البايت، ونحو 4,100 بـ`TJ` يكتب الحرف وحده**. وفي الوجه الآخر: سقف `lines` ≤ 1,500 في الصفحة (LLD §3.1.2) يقطع على أي حال النص فوق ذلك إلى `truncated: lines` ثم `needs_review`، فصفحة بـ15,000 تسمية تُرسل إلى المراجعة في الحالتين، لكن `too_complex` يُسقط **كل** رسمها وبدائياتها لا نصها وحده.

### 7.3 الميزانيات قرب حدودها (هذا المضيف، `child.handle`، صفحة A1)

| الميزانية | تحت الحد | فوقه |
|---|---|---|
| العناصر (500,000) | 499,000 عنصر: **6.9 ث** ويُقرأ كله | 501,000: `too_complex` بعد 2.5 ث (المسح وحده) |
| الرموز (4,000,000) | 3.9 مليون (`q Q`): **3.4 ث** | 4.1 مليون: `too_complex` بعد 3.1 ث |
| النص (100,000) | حافة صلبة: اختبار `test_the_text_budget_is_a_hard_edge` (ميزانية بالضبط تمرّ وبعدها بعرض واحد `too_complex`) | قبل `get_text`: 0.1 ث |
| الثلاث معاً عند 99% (اختبار المطوّر `test_s13_a_page_at_99_percent_*`) | ينجح داخل 80% من مهلة الصفحة (15 ث) | |

لا ميزانية تتجاوز نصف مهلة الصفحة وحدها، وأثقل ما يمر 6.9 ث. وشكل الصفحة له حدّ أقدم لم يتغيّر: مسار واحد بأكثر من `max_path_items` عنصراً `too_complex` (`path_items`) مهما قلّ مجموع العناصر، وهذا سلوك سابق للدفعة.

### 7.4 الثغرات السبع: صفحة عدائية وجارة سليمة

اختباراتي تستعمل أشكالاً غير أشكال المطوّر (أربع حواشٍ بـ150,000 عنصر لكل منها، خط Type 3 بحرفين أحدهما ثقيل، بيانات `BI` فيها كل الفواصل مع 700,000 عنصر، موارد موروثة بعمق ثلاث نماذج، SMask مع 100 رسم بحدود). في كل حالة `get_cdrawings` و`get_text` محظوران على الصفحة العدائية، والجارة تُقرأ، والزمن أقل من نصف المهلة؛ ومعها شكل «أقل بدرجة» من كل ثغرة يُقرأ (حارس الحجب الزائد).

| الثغرة | هجومي ← `too_complex` والجارة تُقرأ | الشكل الأخفّ يُقرأ |
|---|---|---|
| (1) `/AP /N` للحواشي | ✅ | ✅ |
| (2) Type 3 (أكبر حرف × البايتات) | ✅ | ✅ |
| (3) `BI` بيانات فيها `(` `<` `%` تُتخطى بالبايت | ✅ (والثلاثة عند المطوّر) | ✅ |
| (4) `Do` بموارد موروثة | ✅ | ✅ |
| (5) SMask × عمليات الرسم | ✅ | ✅ |
| اسم لا يمكن عنونته ← `unaccounted` | ✅ (`rework2::test_s12_a_name_that_cannot_be_addressed_*`) | |

الاختبار الذي أملكه وكان يتذبذب مُصلَح (§7.5). وتعدّلت العتبات بحيث إن الأشكال الأخفّ عندي تنجح وتبقى تحت 8 ث (4.4 ث أثقلها).

### 7.5 الاختبار المتذبذب

`test_contract_the_body_limits_are_exact_at_the_boundary`: السبب (كما شخّص المطوّر): جسم 16,385 بايت يُرسَل إلى خادم بخيوط يردّ 400 من الترويسة قبل أن يقرأ الجسم، فيُغلق المقبس والعميل ما زال يكتب (`ConnectionReset`). **الإصلاح:** حالة «بايت واحد فوق الحد» تُرسل الترويسة وحدها بـ`Content-Length` فوق الحد ولا تكتب جسماً، فلا سباق؛ وحالة «الحد بالضبط» ما زالت تُرسل الجسم كله وتقرؤه (404). **الإثبات:** 30 تشغيلاً متتالياً، ثم 30 أخرى والمعالج مشغول بأربع حلقات CPU: **60 من 60 نجاح**.

### 7.6 الأخطاء الجديدة

| # | العنوان | الشدّة | الإعادة | المتوقع / الفعلي | المشتبه | الحالة |
|---|---|---|---|---|---|---|
| `QA‑B‑10` | ميزانية النص تعدّ فواصل السلاسل `( ) < >` فتقلّ قيمتها عن «بايتات النص» الموثّقة | صغير (قد يحجب صفحة مشروعة قرب الحد) | صفحة فيها `(abcdefgh) Tj` ×11,000 (88,000 بايت حقيقي) ثم `extract`؛ أو `scan_page` على `() Tj` | المتوقع 88,000 بايت وصفحة مقروءة؛ الفعلي 110,000 و`too_complex`. `(abcdefgh) Tj` تُعدّ 10، و`[(a)-20(b)…] TJ` لثمانية أحرف تُعدّ 24، و`() Tj` تُعدّ 2. الاختبارات الثلاثة `QA3::test_qa10_*` | `services/ele_parse/content_ops.py:536` (`state.shown += len(text)`): يجب عدّ داخل الفواصل (وفي `<..>` نصف الأرقام السداسية دون الأقواس، `:538`) | مفتوح (`xfail` صارمة) |
| `QA‑B‑11` | ملاحظة للمالك: ميزانية النص 100,000 قريبة من صفحة مخطط كثيفة مشروعة (بلا `xfail`: قرار مالك) | صغير إلى كبير بحسب بيانات حقيقية لم أرها | §7.2: 12,000 تسمية من 8 أحرف ← `too_complex` | نحو 5,500 تسمية بخط CID ثنائي البايت تستهلك الميزانية. وقت التنفيذ لا يبرر الحد (7.3 ث عند 99% من الثلاث). **اقتراح:** بعد إصلاح `QA‑B‑10` تُقاس بايتات النص على مجموعة الاختبار الذهبية الحقيقية (لا أستطيع قراءتها) قبل `G2`؛ وإن اقترب أي مخطط منها من 50% يُرفع الحد إلى 250,000 (القياس: 99% من الميزانيتين الأخريين مع 250,000 بايت نص ما زالت دون 10 ث) | مفتوح للمالك |

### 7.7 تغطية AC بعد الدفعة

لا تغيير في §1: كل `AC` ✅. ما أضيف: حرّاس الحجب الزائد (`QA3::test_legit_*`, `test_blind_spot_same_shape_*`)، واختبار حافة النص، وحدود الرموز.

### 7.8 البوابات (من `/home/AIZZAK`، دون تغيير `addopts`)

```
$ .venv/bin/ruff format --check .
1039 files already formatted

$ .venv/bin/ruff check .
All checks passed!

$ .venv/bin/mypy src
Success: no issues found in 558 source files

$ .venv/bin/lint-imports
...
Contracts: 9 kept, 0 broken.

$ .venv/bin/pytest -rs tests/unit tests/architecture tests/eval
11083 passed, 37 skipped, 3 xfailed, 7 warnings in 396.94s (0:06:36)

$ deploy/prometheus/test-rules.sh
  SUCCESS: 31 rules found
test-rules: OK
```

التخطّي هو نفسه (37 اختيارية: 18 حاوية `ele-parse` و19 روابط الملفات العامة). الـ3 `xfailed` هي `QA‑B‑10`. لم أشغّل `tests/integration` (CLAUDE.md).

### 7.9 الحكم

**PASS**: البوابات خضراء، `QA‑B‑8` و`QA‑B‑9` مغلقان، والثغرات السبع مغلقة بصفحة عدائية وجارة تُقرأ، ولا صفحة مشروعة (باستثناء ما فوق 100,000 بايت نص) تُحجب، وأثقل ما يمر 6.9 ث. **تنبيه للمالك:** `QA‑B‑10` (صغير) و`QA‑B‑11` (ميزانية النص قد تحجب مخططاً كثيفاً حقيقياً؛ يحتاج قياساً على بيانات حقيقية قبل `G2`).

</div>
