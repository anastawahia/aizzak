# استراتيجية الاختبار + عقود import-linter

> الأدوات (`DD‑14`): `pytest` + `pytest-asyncio` + `pytest-cov` · `import-linter` (D‑17) · `mypy --strict` · `Ruff`.
> عقود الاعتماد التنفيذية في [`../../.importlinter`](../../.importlinter) (الجذر).
>
> ✅ **الواقع الحالي (2026‑08‑05).** لا تستعمل الحزمة `testcontainers`: PostgreSQL 16 وRedis وMinIO وQdrant وVault وخدمة التضمين تأتي من مكدّس Compose نفسه، بينما يبقى Ollama خدمة systemd أصليّة داخل WSL. ملف `docker-compose.test.yml` الاختياريّ ينشر التضمين ويُحضِر سكربت قاعدة الاختبار، و`.env.test` يوجّه المحضن إلى منافذ المضيف المزاحة. وسوم `pytest.mark.live_*` تتخطّى افتراضاً عند غياب اعتماد محلّي؛ أمّا التشغيل الذي يعلن `REQUIRE_LIVE=1` فيحوّل الغياب إلى فشلٍ صريح. `testcontainers>=4.8` حُذفت سلفاً لأنّ المستودع لا يستوردها.

> **ملاحظة نطاق:** `Requirements-v1.md` (`ARC‑14`/`AC‑09`) و`implementation-plan.md`/`00-detailed-design-decisions.md`/`12-module-authoring-guide.md`/`ROADMAP.md` ما زالت تسمّي `testcontainers` ضمن أدوات `DD‑14` — لم تُلمَس في هذه الخطوة (نطاقها هذه الوثيقة وحدها)؛ مسجَّلةٌ في `p1-hardening-plan.md §5‑ب` لمن يتولّى تصفيتها لاحقاً.

## 1) هرم الاختبار
```
        ┌───────────────┐
        │  E2E / smoke  │  قليلة — تدفّق كامل عبر HTTP + بنية حقيقية
        ├───────────────┤
        │  Integration  │  محوّلات فعلية عبر Compose + Ollama أصلي داخل WSL (وسوم `live_*`)
        ├───────────────┤
        │  Architecture │  import-linter — حدود الطبقات والوحدات (سريعة، بلا I/O)
        ├───────────────┤
        │     Unit      │  الأغلبية — نطاق نقي + Use-Cases بمنافذ مزيّفة
        └───────────────┘
```
مجلدات: `tests/unit/` · `tests/integration/` · `tests/architecture/`.

## 2) اختبارات الوحدة (Unit) — النواة
- **النطاق نقي** ⇒ يُختبر بلا أي بنية تحتية (لا DB، لا شبكة). ثوابت (INV) وValue Objects وانتقالات الحالة.
- **دورة حياة الوكيل (آلة الحالات `FR‑15`):** حالة صريحة تختبر المسار الناجح `Created → Initialized → Running → Completed → Disposed` ومسار الفشل `Created → Initialized → Running → Failed → Disposed`، وأن الوكيل **عديم الحالة** يُنشأ/يُتلَف لكل طلب (`FR‑10/11`) مع **ضمان `dispose` دائماً** (حتى عند الاستثناء) — يغطّي `AC‑06`.
- **Use-Cases** تُختبر بمنافذ **مزيّفة** (Fakes/InMemory) تحقّق عقود `02-port-contracts.md` — لا Mock هشّ للتفاصيل.
- الدوال النقية (`is_allowed` في RBAC، ProviderResolver) تُغطّى بجداول حالات.
- الهدف: تغطية عالية للنطاق والتطبيق (≥ 90%).

## 3) اختبارات التكامل (Integration) — المحوّلات
عبر البنية المحليّة الحقيقية: PostgreSQL 16 · Redis · MinIO · Qdrant · Vault · التضمين من Compose، وOllama أصلي داخل WSL. يوجّه `docker-compose.test.yml` + `.env.test` المحضن إلى هذه الخدمات بوسوم `pytest.mark.live_db`/`live_redis`/`live_minio`/`live_qdrant`/`live_vault`/`live_ollama`/`live_embedding`. كل وسم يسبر عنوانه؛ التشغيل العادي يتخطّى حين يتعذّر، والتشغيل الصارم `REQUIRE_LIVE=1` يفشل كي لا تخضرّ حزمةٌ وعدت ببنيةٍ مزوّدة (`tests/integration/conftest.py`؛ أوصاف `markers` في `pyproject.toml`). ما يُختبَر:
| المحوّر | ما يُختبر |
|---------|-----------|
| SQL Repositories | CRUD + قفل تفاؤلي (`version`) + الترقيم بالمؤشّر |
| **RLS** | ضبط `app.workspace_id` يعزل الصفوف؛ غياب السياق ⇒ صفر صفوف؛ محاولة عبور مستأجر ⇒ لا تسرّب |
| Outbox + Relay | كتابة ذرّية (أثر + صف) ثم نشر؛ لا نشر قبل الالتزام |
| **Idempotency** | إعادة تسليم نفس `event_id` ⇒ أثر واحد؛ `processed_events` يمنع التكرار |
| DLQ | فشل متكرّر ⇒ النقل بعد N=5 |
| VectorStore/Qdrant | upsert/search مع مرشّح `workspace_id` |
| Storage/MinIO | presigned put/get، عزل المفتاح بالبادئة |
| Auth/Firebase | تحقّق توكن (بمفاتيح اختبار)، رفض المنتهي |
| **usage (idempotency)** | إعادة `record()` بنفس `operation_id` ⇒ قيد واحد (لا عدّ مزدوج، `FR‑134`)؛ وتأكيد **عدم انبعاث أي حدث Streams** (`FR‑131`) |
| **usage (enforcement)** | `check()` يعيد **Decision** بسماح/رفض عند تجاوز الحصّة/الميزانية؛ حدود من `usage.limits` (`FR‑132`) |
| **integrations (secrets)** | تخزين رمز OAuth **مُعمّى عبر Transit** لا خاماً؛ لا يُعاد السرّ عبر API (`FR‑121`, `SEC‑07`) |
| **integrations (lazy refresh)** | رمز منتهٍ ⇒ تجديد تزامني عبر `refresh_token` قبل الاستخدام، بلا `scheduling` (`FR‑124`) |
| **integrations (tools)** | اكتشاف أدوات MCP بعيدة وقت التشغيل + استهلاكها عبر `ToolCatalog` دون اقتران مباشر (`FR‑52/122`)؛ رفض نقل غير http/sse |

> **اختبار العزل حرج:** لكل جدول مستأجَر (يشمل `integrations.*` و`usage.*`)، حالة تُثبت أن مستأجراً لا يرى صفوف آخر (RLS + الترشيح التطبيقي معاً).
> **مطابقة معايير القبول:** حالات هذه الوثيقة تُغطّي `AC‑05` (عزل المستأجر — القسم 3 · RLS)، `AC‑06` (دورة حياة الوكيل — القسم 2)، `AC‑08` (Idempotency الأحداث — القسمان 3 و5)، إضافةً إلى `AC‑14` (توسّع الوحدات)، `AC‑15` (integrations)، `AC‑16` (usage) من المتطلبات.
>
> ⚠️ **حقيقة MinIO ذات الأطراف الثلاثة.** التزويد يقرأ `MINIO_TEST_SECRET_KEY`، والمحضن يقرأ `TEST_MINIO_SECRET_KEY`، و`conftest.py::_MINIO_SECRET_DEFAULT` يبقى `aizzak-test-secret`. الحارس يرفض اختلاف الاسمين حين يكونان مضبوطين معاً، لكنه لا يربطهما بنيوياً. بعد تدوير الحساب، تشغيلٌ بلا `.env.test` يستعمل القيمة النائبة ويصل MinIO ثم يفشل `SignatureDoesNotMatch` بصوتٍ عالٍ؛ لا يتحوّل إلى تخطٍّ.

## 4) اختبارات المعمارية (Architecture) — الحدود
`tests/architecture/test_import_contracts.py` يشغّل import-linter برمجياً في CI:
```python
def test_import_contracts():
    result = subprocess.run(["lint-imports"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout
```
العقود (في `.importlinter`) تفرض:
1. **الطبقات** (inward): `api → agents → modules → framework`.
2. **نقاء النطاق**: `modules.*.domain` لا يستورد framework/infra/تقنيات.
3. **حدود التطبيق**: `modules.*.application` بلا FastAPI/infra.
4. **استقلال الوحدات**: الوحدات (بما فيها `integrations` و`usage` و`spaces`، و`electrical` وحدةً واحدة) لا تستورد بعضها؛ استدعاء `usage`/`integrations` عبر منافذها الواردة فقط.
5. **استقلال الوكلاء**: الوكلاء لا يستوردون بعضهم ولا API/infra.
6. **عزل البنية التحتية**: لا أحد يستورد `infrastructure` إلا Composition Root.
7. **نحافة الكِرنل**: `framework` لا يستورد الطبقات الخارجية.
8. **استقلال أقسام `electrical`** (WireTwin، `PLT‑16`): الأقسام الأربعة (`drawings` · `circuits` · `search` · `diagnostics`) لا تستورد بعضها، و`shared` في القاع ولا يستورد قسماً (`exhaustive`: ابنٌ خامس غير معلن يكسر العقد). والعقود 2 و3 و4 اتّسعت لتبلغ الوحدة الجديدة (النجمة تطابق مكوّناً واحداً فلا تبلغ `electrical.<قسم>.domain`) دون `ignore_imports`. ويثبت `tests/architecture/test_electrical_contracts.py` أن كلَّ عقدٍ جديد أو موسَّع **يفشل فعلاً** حين يُخرق، وأن `test_import_contracts.py` يعدّ تسعة عقود ويثبّت `ignore_imports` على المسموح به وحده.

## 5) اختبارات العقود (Contract)
- **منافذ ↔ محوّلات:** طقم اختبار مشترك (parametrized) يُشغَّل على كل محوّل مقابل عقد المنفذ ⇒ قابلية الاستبدال (Liskov).
- **OpenAPI:** تحقّق أن مخطط FastAPI المولّد يطابق `openapi.yaml` (لا انحراف صامت).
- **الأحداث:** كل حمولة حدث تُحقَّق مقابل JSON Schema في `events/schemas/` قبل النشر وفي الاختبار.
- **الإضافات (Plugins):** اختبار أن `PluginLoader` يكتشف وكيلاً بمجرد `manifest.py` + `BaseAgent`، ويعزل المعطوب دون إسقاط النواة.

### 5.1) اختبارات WireTwin وأماكنها (`electrical-drawings` INC‑1)

> المصدر الملزِم [`lld-inc-1.md` §5](../delivery/electrical-drawings/docs/lld-inc-1.md). المبدأ: النطاق النقي بوحدة، والمحوّل بتكامل حيّ، والحدود بمعماري، والعقد بمقارنة مع `openapi.yaml`. المحلي يشغّل `pytest tests/unit tests/architecture tests/eval` وحدها (المكدّس الحيّ مستعمل)؛ و`live_*` في وظيفة CI `integration` أو على حاويات مؤقتة بموافقة.

| الطبقة | ما يُختبر | أين |
|--------|-----------|-----|
| نواة `shared` (CMP‑06) | كل صيغة في ملحق أ من SRS (FR‑ID‑12)، الصالح وغير الصالح، وتطبيع كامل العرض، والتصادمات | `tests/unit/test_electrical_shared_*.py` |
| نطاق `drawings` | المجاميع وآلات الحالة والبصمة وتصنيف الصفحة واكتشاف الملف والتوصيف | `test_electrical_drawings_domain.py` · `…_classification.py` · `…_profile_detection.py` (بما فيه **INC1‑R‑16**: العتبة الافتراضية لا تُبلغ) · `…_characterization.py` |
| التطبيق | STG‑00 بكل فروعه والذرّية · STG‑01 · المهام · التطهير · تخطيط الأحداث | `test_electrical_registration.py` · `…_inspection.py` · `…_jobs.py` · `…_purge.py` · `…_event_mapping.py`، على متجر ذاكرة (`support_electrical.py`) و`FakePdfInspection` من ملفات فحص JSON |
| الواجهة | العشرون مساراً بأخطائها، **العلم يسبق الصلاحية (503)**، الصلاحية لكل مسار، `Idempotency-Key`، `heavy_job`، `Retry-After`، العدّاد، **لا صدى لما يرسله العميل** (S‑8)، وتهريب نص الملف (R1‑4) | `test_api_electrical_router.py` (BT23) · `test_api_rbac.py` (`EXPECTED`) · `test_heavy_job_limit.py` (مجموعة 202 = المحروسة) · `test_api_app_shell.py` / `test_composition_root.py` (الربط) |
| العقد | مخططات DTO ↔ `openapi.yaml` في الاتجاهين (الخصائص و`required`)، والعمليات والترقيم والمغلّف | `test_api_conventions.py` + مقارنة المخططات في BT23 |
| خدمة `ele-parse` (CMP‑07) | الفحص على PDFs تُولَّد بـPyMuPDF في `tmp_path`، رفض المسار، المهلة، حدّ الذاكرة، الحتمية، ووضع CLI | `test_ele_parse_service.py` |
| الأداة والتقييم | `app.ops.electrical_characterize` تعطي **السجلّ نفسه** الذي يخزّنه العامل (تُشغَّل الاثنان على ملف الفحص نفسه)، وM‑04 وM‑32 والمقارنة بين تشغيلين | `test_ops_electrical_characterize.py` · `test_electrical_m32.py` · `test_electrical_eval_framework.py`، على `tests/unit/fixtures/electrical/` (ملفات فحص وتسميات **اصطناعية**، فيها حالات خاطئة عمداً) |
| المعماري | بادئة كل `Table` وschema `electrical` · عقود الاستيراد التسعة · لا `ignore_imports` جديد | `tests/architecture/test_electrical_tables.py` · `test_import_contracts.py` |
| تكامل حيّ | RLS للمستودعات وقيودها وفهارسها الفريدة · `read_chunks` على MinIO · **STG‑00 ثم STG‑01 بالمخازن الحقيقية** (Postgres وMinIO وRedis، والعامل مبنيّ بـ`build_electrical_worker` على مجرى ومجموعة فريدين، وفاحص في العملية نفسها، وتسليمان لرسالة واحدة ⇒ صف واحد في `processed_events`) | `test_electrical_drawings_repository_rls.py` · `test_minio_storage.py` · `test_electrical_ingestion_live.py` (`live_db` + `live_minio` + `live_redis`) |
| عُدّة الحاوية (اختيارية، S9) | عزل `ele-parse`: لا شبكة، لا كتابة على `/`، غير جذر، قتل بالمهلة | `test_ele_parse_containers.py` (`RUN_ELE_PARSE_CONTAINER_TEST=1`، شبكة معزولة وحاويات مؤقتة) |
| التعرّف والمسح في `ele-parse` (`PR‑C`) | العزل وعقد السطر والمسح وتحويل خريطة الكشف بمحرك مزيّف، لأن `.venv` بلا ONNX Runtime. والمحرك الحقيقي تحت القفل في اختبارات `live_ocr`: تُتخطى دائماً في CI، وتُشغَّل من بيئة مؤقتة خارج المستودع مرة على الأقل قبل القبول، ومعها المتغير `ELE_PARSE_TEST_MODELS_DIR` | `test_ele_parse_lines.py` · `…_recognize.py` · `…_scan.py` |
| قياس القبول `F1‑MS‑1` (بوابة `G2`) | أداة لا اختبار: `tests/eval/electrical/f1_ms1.py` ومعها `recovery.py`. يشغّلها إنسان على المضيف بحاويات معزولة على رسومات حقيقية خارج المستودع، وتقريرها أعداد وأزمنة وبصمات. وحسابها ورفضها يثبتهما اختبار على بيانات اصطناعية ومشغّل مزيّف | `test_electrical_f1_ms1.py` |

- **`tests/eval/electrical/` خارج CI** (SRS D‑23): أدوات لا اختبارات (لا بادئة `test_`)، لا يجمعها pytest. M‑04 (`m04_identifiers.py`) قيمته 1.0 بالبناء لأن حالاته نفسها يقرؤها اختبار النواة؛ وM‑32 (`m32_profile_detection.py`) يأخذ مجلد ملفات فحص وملف تسميات **وسيطين** فلا مسار ثابت في الشيفرة، ويُختبر حسابه في INC‑1 على ملفات اصطناعية وتسميات محسوبة يدوياً. **تشغيله على عيّنات المالك وتسمياتها (P1) بعد الدمج** وخارج INC‑1، ومعه ضبط العتبات (`INC1‑R‑15`، `INC1‑R‑16`).
- **ما لا يُشغَّل محلياً دون موافقة:** `live_*` أعلاه على المكدّس الحيّ (يعيد بناء مخطط `aizzak_test` ويمسّ Redis وMinIO فيه). تُشغَّل على حاويات `--rm` بلا أحجام مسمّاة ومنافذ loopback عشوائية، أو في CI.

## 6) بيانات وتهيئة الاختبار
- Fixtures: `execution_context(workspace_id, roles)` لضبط RLS في اختبارات التكامل.
- مصنع كيانات (builders) لكل Aggregate.
- عزل: قاعدة `aizzak_test` الدائمة في PostgreSQL الحاوي، لا schema/DB مؤقّتة لكلّ اختبار — العزل عبر معرّفاتٍ/بادئاتٍ فريدة (‏`UUIDv7`) تُكنَس صراحةً في كلّ اختبار، ومعاملاتٌ تُلغى حيث يلائم. تُنشأ الأدوار الستّة عند تهيئة حجم Postgres، ويعيد المحضن الهجرات والمنح لكلّ جلسة (‏01-data-model §6: منح الأدوار خطوةُ نشرٍ لا DDL).

## 7) البوّابات (CI Gates)
`quality` يشغّل `ruff format --check` → `ruff check` → `mypy --strict` → `lint-imports` → `pytest -rs`؛ البنية المحليّة غائبة على العدّاء فتظهر تخطّياتها بأسبابها. بعده تشغّل وظيفة `integration` ملف التجاوز وسكربتات التزويد نفسها، ثم تختبر الاعتمادات المحلية المختارة تحت `REQUIRE_LIVE=1`. Ollama/التضمين مستبعدان من الوظيفة البعيدة لحجم النموذج/الصورة، وOpenAI/Exa لاحتياجهما مفاتيح مدفوعة. وظيفة ثالثة `supply-chain` (PLT‑19، NFR‑LIC‑02/NFR‑SEC‑04) تولّد SBOM بصيغة CycloneDX وتفحص التراخيص بسياسة NFR‑LIC‑01 والثغرات المعروفة لاعتماديات **وقت التشغيل** التي تدخل صورة `app` (لا أدوات التطوير)، بالأمر نفسه `deploy/supply-chain/scan.sh` محلياً وفي CI. **تقييم الجودة خارج CI** (SRS D‑23). أي فشل ⇒ كسر البناء.

## 8) أهداف التغطية
> تُقاس عبر **`pytest-cov`** (`--cov` + `--cov-report`)، وتُفرض العتبات الرقمية أدناه في CI (مثل `--cov-fail-under`).

| الطبقة | الهدف |
|--------|-------|
| Domain + Application | ≥ 90% |
| Adapters (Infrastructure) | ≥ 75% عبر التكامل |
| API (routers/DTO) | مسارات سعيدة + كل رمز خطأ في الكتالوج |
| المعمارية | 100% من العقود خضراء (بوّابة صلبة) |
