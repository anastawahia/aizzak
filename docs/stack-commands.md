<div dir="rtl">

# مرجع أوامر المكدّس — AIZZAK

> **ما هذه الوثيقة؟** جدولٌ واحدٌ يجمع كلّ أوامر تشغيل المكدّس ووظيفة كلٍّ منها، يليه شرحٌ مفصّلٌ لكلّ أمر: ماذا يفعل بالضبط، ولماذا هو مكتوبٌ بهذه الصيغة تحديداً، وما الذي يفشل إن أُهمل.
>
> **ما ليست هي؟** ليست مصدر الحقيقة. المرجع **المُلزِم** هو [`docs/design/08-local-runbook.md`](design/08-local-runbook.md)، والدليل العمليّ الأشمل (بالمنافذ والأعطال والإثباتات) هو [`docs/quickstart.md`](quickstart.md). **عند أيّ تعارضٍ فـ08 هي الصحيحة.**
>
> ⚠️ **كلّ أمرٍ هنا يُنفَّذ داخل WSL** (`Ubuntu-24.04`) من `/home/AIZZAK`، لا من Git‑Bash على ويندوز: قناة Git‑Bash لا تنفّذ ثنائيّات ELF (`Exec format error`).
>
> **آخر مطابقةٍ مع الواقع: 2026‑10‑17** (`monitoring-profile`: سطر المالك `COMPOSE_PROFILES=wsl-ollama,monitoring`، و`resource-budget.sh --without-monitoring`، ومصدّر الكرت؛ سبقتها 2026‑10‑14: `gpu-compose`: سطر المالك الأوّل (profile الجسر)، و`docker-compose.gpu.yml` وفحص المتطلّبات، وقسم «ز) الكرت على خادم»، وصورة CUDA في قسم الإصدار؛ سبقتها 2026‑10‑13: صور جاهزة بدل البناء المحلّيّ: `docker-compose.build.yml` وسطر `COMPOSE_FILE` وقسم الإصدار؛ سبقتها [§3.133](log/3.133.md) — تقسيم `worker` إلى ثلاث خدمات، ثمّ [§3.134](log/3.134.md) — قياس إقلاع `media`).

---

## الجدول الجامع

### أ) الإعداد والإقلاع

| # | الأمر | الوظيفة |
|---|---|---|
| 1 | `cp .env.example .env` | إنشاء ملفّ البيئة من القالب — ثمّ خطوة سطر `COMPOSE_FILE` (ليبني Compose الصورتين محلّيّاً)، وعلى WSL سطر `COMPOSE_PROFILES=wsl-ollama,monitoring` (ليقلع جسر Ollama الأصليّ)؛ انظر الشرح — قبل أوّل إقلاع |
| 2 | `docker compose up -d` | إقلاع المكدّس كاملاً بالترتيب الصحيح (بيانات ← تهيئة ← تطبيق ← حافّة) |
| 3 | `docker compose up migrate` | تشغيل الهجرات الإحدى عشرة والمنح — بديل `alembic upgrade head` الممنوع |
| 4 | `docker compose up -d nginx-certs` | توليد شهادة TLS الموقّعة ذاتيّاً عند رفض `https://localhost` الاتّصال |
| 5 | `docker compose up -d vault-bootstrap` | إعادة بذر Vault (سياسة · AppRole · أسرار) بعد تثبيت `VAULT_ROLE_ID` |

### ب) الفحص والإثبات

| # | الأمر | الوظيفة |
|---|---|---|
| 6 | `docker compose ps` | حالة كلّ خدمة — وأوّل ما يُراجَع فيه هو **`nginx`** لا `app` |
| 7 | `curl -s http://localhost/health` | فحص الحياة عبر الحافّة (‏HTTP) — يعبر رابط nginx ← app فعليّاً |
| 8 | `curl -sk https://localhost/health/ready` | فحص الجاهزيّة فوق TLS؛ `-k` لأنّ الشهادة موقّعةٌ ذاتيّاً |
| 9 | `python3 deploy/smoke/ws_smoke.py localhost 80` | إثبات ترقية WebSocket عبر `ws://` — 101 ثمّ إغلاق 1008 |
| 10 | `python3 deploy/smoke/ws_smoke.py localhost 443 --tls` | الإثبات نفسه فوق `wss://` — يكشف انكسار الترقية في طبقة TLS وحدها |
| 11 | `docker compose exec app python /app/deploy/smoke/stack_smoke.py` | إثبات مسار البيانات الحيّ: OPS‑02 · عزل RLS · توقيع MinIO المسبق |
| 12 | `docker compose exec -e VAULT_SECRET_ID=<id> app python /app/deploy/smoke/approle_smoke.py` | إثبات سياسة Vault في **الاتّجاهين**: المسموح يعمل والمحجوب **مرفوضٌ فعلاً** |
| 13 | `docker compose logs -f app` | متابعة سجلّ التطبيق حيّاً — أوّل خطوةٍ في أيّ عطل |

### ج) العمّال والمُرحّل

| # | الأمر | الوظيفة |
|---|---|---|
| 14 | `docker compose up -d worker-memory worker-knowledge worker-media` | إقلاع العمّال الثلاثة صراحةً — وهم يقلعون أصلاً مع `docker compose up -d` كاملاً |
| 15 | `docker compose exec redis-stream redis-cli XINFO CONSUMERS stream.media cg.media` | **هل يستهلك فعلاً؟** `Up` تقول إنّ العمليّة حيّة فقط؛ هذا يقول إنّها مشترِكةٌ وتستقصي (`idle` بالثواني) |
| 16 | `docker compose restart worker-knowledge` | إعادة تشغيل مستهلكٍ واحدٍ دون مسّ الآخرَين — ما كان مستحيلاً قبل التقسيم |
| 17 | `docker compose up -d outbox-relay` | إقلاع مُرحّل Outbox: من جدول `platform.outbox` إلى مجاري Redis |
| 18 | `docker compose exec redis-stream redis-cli XLEN stream.<module>` | قياس طول المجرى — `XACK` لا يحذف، فالنموّ بلا حدٍّ سلوكٌ افتراضيّ |
| 18‑ب | `docker compose --profile electrical up -d --no-deps ele-parse worker-electrical` | تشغيل ملفّ `electrical` (WireTwin) — **معطّل افتراضياً**، ولا يُشغَّل قبل تطبيق الهجرة `electrical/0001` عبر `migrate` (قرارٌ بشريّ) |
| 18‑ج | `docker run --rm --pull never --network none --read-only --cap-drop ALL -v <مجلد>:/in:ro aizzak/ele-parse:dev python -m services.ele_parse inspect /in/<ملف>.pdf` | فحص PDF بـ`ele-parse` **خارج المكدّس** وبلا شبكة؛ يطبع JSON على `stdout` |
| 18‑د | `.venv/bin/python -m app.ops.electrical_characterize --inspections <مجلد> --out <ملف.json>` | أداة التوصيف على مخرجات 18‑ج؛ بلا قاعدة بيانات ولا شبكة |

### د) الأسرار — Vault وAppRole

| # | الأمر | الوظيفة |
|---|---|---|
| 19 | `docker compose exec -T vault sh -c 'export VAULT_ADDR=http://127.0.0.1:8200 VAULT_TOKEN="$(sed -n "s/.*\"root_token\": *\"\([^\"]*\)\".*/\1/p" /vault/init/init.json)"; vault read -field=role_id auth/approle/role/app/role-id'` | قراءة `role_id` (معرّفٌ ثابت، ليس سرّاً) |
| 20 | `docker compose exec -T vault sh -c 'export VAULT_ADDR=http://127.0.0.1:8200 VAULT_TOKEN="$(sed -n "s/.*\"root_token\": *\"\([^\"]*\)\".*/\1/p" /vault/init/init.json)"; vault write -f -field=secret_id auth/approle/role/app/secret-id'` | توليد `secret_id` جديد — **السرّ الوحيد في البيئة**، لمرّةٍ واحدة؛ يفعله `install.sh` وحده على الخادم |
| 21 | `VAULT_TOKEN= VAULT_SECRET_ID='<id>' docker compose up -d app` | إعادة إقلاع التطبيق بوضع AppRole؛ `VAULT_TOKEN=` الفارغ **هو المُبدِّل** |
| 22 | `docker compose exec vault cat /vault/init/init.json` | قراءة مفتاح فكّ الختم والتوكن الجذر — نصٌّ عاديٌّ على حجم `vault-init` |
| 23 | `docker cp vault-init-backup.json aizzak-vault-1:/vault/init/init.json` | استعادة مفتاح فكّ الختم إلى الحجم قبل إعادة إقلاع Vault |
| 24 | `docker compose restart vault` | إعادة تشغيل Vault — **لا تمحو شيئاً** منذ أن صار التخزين `file` دائماً |
| 24‑ب | `docker builder prune` | **أمرُ التنظيف الوحيد المسموح** — لا يمسّ الأحجام. انظر «قاعدة الأحجام» أدناه |

### هـ) البوّابات الخمس ودورة التطوير

| # | الأمر | الوظيفة |
|---|---|---|
| 25 | `ruff format --check .` | البوّابة 1 — تنسيقٌ موحّد (بلا `--check` تُصلَّح الملفّات مكانها) |
| 26 | `ruff check .` | البوّابة 2 — الفحص الساكن (‏lint) |
| 27 | `mypy src` | البوّابة 3 — تحقّق الأنواع الصارم على `src/` |
| 28 | `lint-imports` | البوّابة 4 — تسعة عقود طبقاتٍ في `.importlinter` (‏D‑17)، الصفر خرقاً |
| 29 | `pytest` | البوّابة 5 — الحزمة كاملةً؛ اعتماد محلي غائب يتخطّى افتراضاً |
| 29‑ب | `set -a; . ./.env.test; set +a` | **شرط تشغيل `tests/integration`** — تحميل اعتمادات `TEST_*` قبل `pytest`؛ بدونه تتخطّى الحزمة كلّها بسببٍ مُعلَن |
| 30 | `pytest -rs` | المِثل، مع طباعة **اسم وسبب** كلّ تخطٍّ — الفرق بين تخطٍّ سليمٍ ومقنّع |
| 31 | `pytest -m live_db` | مسبارٌ حيٌّ واحد فوق PostgreSQL الحاوي (وكذا `live_qdrant`, `live_minio` …) |
| 31‑ب | `deploy/supply-chain/scan.sh` | **فحص سلسلة التوريد (`PLT‑19`)** — SBOM وسياسة التراخيص والثغرات المعروفة لاعتماديات وقت التشغيل في بيئتين: `app` و`ele-parse`. يحتاج الشبكة (PyPI وقاعدة الثغرات)، ولا يمسّ أيّ خدمة. يكتب في `build/supply-chain/` |
| 32 | `alembic revision -m "..."` | توليد هجرةٍ جديدة (بلا مفاتيح أجنبيّة عابرةٍ بين المخطّطات) |
| 33 | `python -m app.ops.retention` | مكنسة الاحتفاظ — تشغيلٌ **يدويّ**، لا خدمةٌ دائمة |
| 34 | `python -m app.ops.rotate_transit` | تدوير مفتاح Vault Transit — تشغيلٌ **يدويّ** بدور مقصورٍ على `ciphertext_ref` |
| 34‑ب | `python -m app.ops.notify_groups list` | مجموعات `cg.notify` كلّها مع LIVE/ORPHAN وسببه — **قراءةٌ محضة**. و`sweep --yes` يكنس اليتيمة ([§3.135](log/3.135.md)) |
| 34‑ج | `python -m app.ops.slow_queries top` | أغلى الاستعلامات بالزمن التراكميّ من `pg_stat_statements` (خطّة السعة `0.4`) — **قراءةٌ محضة**؛ و`reset --yes` يصفّر العنقودَ كلَّه |
| 34‑د | `python -m app.ops.load_seed run` | بذرةُ الحمل الواقعيّة (خطّة السعة `0.1` الشرط ٣): مليونُ رسالةٍ و100 ألف ملفٍّ ومليونُ متّجهٍ على 200 مساحةِ عمل، **عبر RLS**. و`plan` جفافٌ، و`status --export` يُخرج `LOAD_SEED_*`، و`purge --yes` يسترجع |
| 34‑هـ | `deploy/load/run.sh peak` · `deploy/load/smoke.sh` | مولّدُ الحمل (خطّة السعة `0.1`): k6 من المضيف إن وُجد وإلّا من `--profile load` (`grafana/k6:1.3.0`)، و`LOAD_K6=host\|docker` يُلزم أحدَهما. و`smoke.sh` يُثبت الهيكلَ في نصف دقيقةٍ ببِركةٍ صناعيّة — 401 وعتبةٌ مُخفَقةٌ **بالتصميم** |
| 35 | `docker compose -f docker-compose.yml -f docker-compose.test.yml -f docker-compose.build.yml up -d` | **الصيغة المعتمَدة للحزمة الاختباريّة** — الوحيدة التي تنشر منفذ التضمين وتُحضر سكربت قاعدة الاختبار |
| 36 | `docker compose … exec -T postgres sh /opt/aizzak/testdb/20-test-database.sh` | تزويد `aizzak_test` — **يدويٌّ، مرّةً واحدةً لكلّ حجم**، ولا يُشغَّل تلقائيّاً أبداً. مُعاد التشغيل بأمان |
| 37 | `docker compose -f docker-compose.yml -f docker-compose.wsl-gpu.yml -f docker-compose.build.yml up -d app` | **قراءة الـGPU في صفحة System Monitor** — تمرير بطاقة WSL إلى حاوية `app` وحدها. بلا هذه الـ`-f` الثانية تبقى القراءة `nvidia-smi is not available on this host`. وعلى خادمٍ بأداة NVIDIA فالنظير هو الملفّ `docker-compose.gpu.yml` (القسم «ز»)، **ولا يُركَّب الملفّان معاً** |

### و) الإصدار

| # | الأمر | الوظيفة |
|---|---|---|
| 38 | `deploy/release/build-push.sh <YYYY.M.N>` | **للطوارئ**: يبني الصور الثلاث ويرفعها إلى `anastawahia/aizzak` من جهازك (نحو 14 ساعة أو أكثر على اتّصال منزليّ؛ صورة CUDA نحو 3–3.5 ج.ب مضغوطة، تقدير) |
| 39 | `git tag v<YYYY.M.N> <sha-on-master> && git push origin v<YYYY.M.N>` | **الطريق المعتاد**: دفع الوسم يشغّل `release.yml` فيبني ويرفع |

### ز) الكرت على خادم

| # | الأمر | الوظيفة |
|---|---|---|
| 40 | `deploy/gpu-preflight.sh [--smoke]` | **فحص متطلّبات الخادم** (تعريف NVIDIA · NVIDIA Container Toolkit · Docker · Compose ≥ 2.20): يفحص ولا يثبّت، ولكلّ نقصٍ رمزُ خروج. و`--smoke` يشغّل حاوية كرتٍ واحدة |
| 41 | `.env` الخادم: `COMPOSE_FILE=docker-compose.yml:docker-compose.gpu.yml` · `COMPOSE_PROFILES=local-llm,monitoring` · `EMBEDDING_CUDA_IMAGE_REPO` و`EMBEDDING_CUDA_IMAGE_TAG` | **ملفّ الكرت وOllama داخل المكدّس**: أربعة أسطرٍ في `.env`، ولا شيء غيرها يفرّق الخادم بالكرت عن خادمٍ بالمعالج |
| 42 | `docker compose run --rm ollama-pull` | يسحب نماذج Ollama التي يذكرها `PROVIDER_ROUTING` ولا يعيد سحب موجود: بعد الإقلاع الأوّل، وحين يذكر السجلّ نموذجاً غائباً |
| 43 | `docker buildx build --platform linux/amd64 --load --build-arg EMBEDDING_REQUIREMENTS=requirements-cuda.txt -f services/embedding/Dockerfile -t aizzak/embedding-cuda:dev .` | بناء صورة CUDA **محلّيّاً للإثبات وحده**. مصدرها الوحيد في الإصدار `build-push.sh`، و`docker compose build` لا يبنيها أبداً |

**الأمر الجامع للبوّابات الخمس** (من ويندوز، بمسارات venv اللينكسيّة):

```bash
wsl -d Ubuntu-24.04 -- bash -lc 'cd /home/AIZZAK && .venv/bin/ruff format --check . && .venv/bin/ruff check . && .venv/bin/mypy src && .venv/bin/lint-imports && .venv/bin/pytest'
```

---

# الشرح المفصّل

## أ) الإعداد والإقلاع

### 1 · `cp .env.example .env`

> ⭐ **ثمّ سطر `COMPOSE_FILE`.** `docker-compose.yml` صار يسمّي صورتَي التطبيق والتضمين فقط (`aizzak/app:dev` و`aizzak/embedding:dev` افتراضيّاً) ولا يبنيهما؛ والبناء في `docker-compose.build.yml`. أضف في `.env` السطر `COMPOSE_FILE=docker-compose.yml:docker-compose.build.yml` (وتُوضع مع ملفّ WSL GPU في الوسط)، بالأوامر المبيَّنة في [`quickstart.md`](quickstart.md) §2.1. الـ`-f` الصريح يتجاهل `COMPOSE_FILE`، فيجب أن يسمّي `-f docker-compose.build.yml` بنفسه حيث يلزم البناء. ⚠️ بعد السطر، أيّ `git switch` إلى commit قديم يُفشل كلّ أمر `docker compose` (الملفّ غير موجود هناك): عطّل السطر بـ`#` مؤقّتاً.

> ⭐ **وسطر المالك الثاني: `COMPOSE_PROFILES=wsl-ollama,monitoring`** (على WSL مع Ollama الأصليّ). `ollama-bridge` خلف profile `wsl-ollama`، وخدمات المراقبة الإحدى عشرة خلف profile `monitoring` (المرحلة 4.1، مفعّلةٌ افتراضيّاً: قرار 7)، فلا يقلعها `docker compose up -d` إلّا بهذا السطر في `.env`. فسطرا المالك معاً: `COMPOSE_FILE` من الخطوة 1.1 **كما هو**، و`COMPOSE_PROFILES=wsl-ollama,monitoring`.
>
> - **أيّ `--profile X` في أمرٍ يحلّ محلّ `COMPOSE_PROFILES`** (حتّى المقروء من `.env`) ولا يُضاف إليه، فيسقط الجسر والمراقبة من ذلك الأمر. اكتب `--profile wsl-ollama --profile monitoring` معه، أو `COMPOSE_PROFILES=wsl-ollama,monitoring,X docker compose …`.
> - ⚠️ **ونسيان `wsl-ollama` يُسقط الجسر بصمت**: `up -d` لا يقلعه (وحاويته القديمة قد تبقى تعمل حتّى تُعاد)، فتفشل نداءات النموذج المحلّيّ وينذر `AizzakLlmCircuitOpen` ([`runbooks/alerts.md`](runbooks/alerts.md)).
> - ⚠️ **ونسيان `monitoring` يُطفئ Prometheus وAlertmanager و`alert-sink` بصمت** عند أوّل إعادة إنشاءٍ للحاويات، فيغيب نبض `AizzakWatchdog` ولا تنبيه يستطيع قول ذلك ([`runbooks/alerts.md`](runbooks/alerts.md) §0).
> - ومن له كتلة `aizzak auto-size` في `.env` فليعدّل السطر **أوّلاً**، ثمّ يعيد `deploy/auto_size.py --role dev`: الكتلة تسجّل `# profiles:` فيها، والميزانيّة (`resource-budget.sh --block`) تتبعها.
> - وعلى **خادمٍ** بلا WSL لا شيء من هذا يلزم: سطره `COMPOSE_PROFILES=local-llm,monitoring` (القسم «ز» أدناه).

ينسخ قالب البيئة إلى الملفّ الفعليّ الذي يقرؤه Compose. النسخ وحده **لا يكفي**: القالب يحوي قيماً من طراز `change-me-*` وحقلاً فارغاً واحداً إلزاميّاً. عليك ملء:

- **سبع كلمات مرور**: `POSTGRES_SUPERUSER_PASSWORD` · `AIZZAK_OWNER_PASSWORD` (المُهاجِر ومالك الجداول) · `APP_RW_PASSWORD` (التطبيق والعمّال، محكومٌ بـRLS) · `OUTBOX_RELAY_PASSWORD` · `RETENTION_SWEEPER_PASSWORD` · `METRICS_READER_PASSWORD` · `TRANSIT_ROTATOR_PASSWORD` — ومعها `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD`.
- **`FIREBASE_PROJECT_ID`**: فارغٌ في القالب و**إلزاميّ**. `FirebaseAuth` يفشل فشلاً سريعاً عند الإنشاء على قيمةٍ فارغة ⇒ التطبيق **لا يقلع أصلاً**.

⚠️ **حارس `:?` يكشف الفراغ لا `change-me-*`.** كلّ كلمات المرور محميّةٌ في `docker-compose.yml` بـ`${VAR:?...}`، وهذا يرفض **غير المضبوط والفارغ** فقط — أمّا `change-me-rotator` فقيمةٌ مضبوطةٌ غيرُ فارغةٍ تمرّ صامتة. ولا حارسَ آليّ يمكنه كشفها: `.env` غير متعقَّبةٍ في git، فلا اختبارَ يراها ولا CI. الفحص الوحيد يدويّ، و**قبل أوّل `docker compose up`** لأنّ `10-roles.sh` يعمل مرّةً واحدةً عند تهيئة الحجم الأوّل ⇒ سرٌّ ضعيفٌ هنا يُولد مع الدور ويبقى معه.

> لماذا كلماتٌ في ملفٍّ أصلاً بينما لدينا Vault؟ لأنّ **Postgres وMinIO يجب أن يقلعا بكلمة سرٍّ قبل أن يستطيع أحدٌ قراءة كلمة سرٍّ من Vault**. هذا استثناءٌ بالضرورة لا بالسهو، و`deploy/vault/bootstrap.sh` يبذر القيم نفسها في Vault — وتلك هي النسخة **الوحيدة** التي يقرؤها `src/`.

### 2 · `docker compose up -d`

الأمر الرئيس. يُقلع المكدّس كاملاً في الخلفيّة، والترتيب **ليس مسؤوليّتك**: هو مُرمَّزٌ في `depends_on` — تقلع خدمات البيانات، ثمّ أربع خدماتٍ لمرّةٍ واحدة (تهيئة Vault · دلو MinIO · شهادة TLS · الهجرات والمنح)، ثمّ التطبيق والمُرحّل والحافّة.

⏱️ **البناء الأوّل بطيء**: صورة `embedding` **تخبز أوزان النموذج وقت البناء** (‏MiniLM متعدّد اللغات، ~250–470 م.ب) لتعمل بعدها بلا أيّ نداءٍ خارجيّ (`HF_HUB_OFFLINE=1`). البطء مرّةٌ واحدة، ومقابله أثرٌ ثابتٌ لا يتغيّر بين إقلاعين.

⚠️ **المنافذ مُزاحةٌ على المضيف وحده.** أزيلت خدمات البنية الأصلية وصار Compose مصدرها المحليّ الوحيد؛ بقيت الإزاحة لأنها عقد المشغّل وحزام الاختبارات المستقر. داخل الشبكة يحتفظ كل شيء باسمه ومنفذه القانونيّ (`pgbouncer:6432`, `minio:9000` …)، وعلى المضيف: ‏15432 (‏PG) · 16432 (‏PgBouncer) · 16379 (‏Redis) · 19000/19001 (‏MinIO) · 16333 (‏Qdrant) · 18200 (‏Vault). خدمة `embedding` غير منشورة في مسار النشر، وينشرها ملف الاختبار وحده على `127.0.0.1:8080`.

### 3 · `docker compose up migrate`

يشغّل `python -m app.ops.provision` داخل الصورة: **الهجرات الإحدى عشرة بترتيبها الحقيقيّ، والمنحُ معها**.

⚠️ **`alembic upgrade head` ليس أمراً صالحاً هنا**: v1 يشغّل إحدى عشرة سلسلةً مستقلّة (`version_table_schema` لكلّ وحدة)، فـ`head` غامضٌ وAlembic يرفضه بـ«Multiple head revisions are present». التسلسل الحقيقيّ مُرمَّزٌ في `app/ops/provision.py` وحده.

والأدوار الثلاثة تُنشأ **قبل ذلك** عند تهيئة العنقود عبر `deploy/postgres/initdb/10-roles.sh`، لأنّ `CREATE ROLE` صلاحيّةُ عنقودٍ لا يملكها `aizzak_owner` عمداً.

### 4 · `docker compose up -d nginx-certs`

خدمةٌ لمرّةٍ واحدة تولّد شهادة TLS موقّعةً ذاتيّاً في `deploy/nginx/certs/`. تحتاجها حين يرفض `https://localhost` الاتّصال أصلاً — أي حين لم تُولَّد الشهادة بعد. بعدها **أعد تشغيل `nginx`** ليلتقطها.

### 5 · `docker compose up -d vault-bootstrap`

يعيد تشغيل خدمة بذر Vault: السياسة (`app-policy.hcl`) وAppRole والأسرار الأوّليّة. الحالة النموذجيّة لاستعماله: `role_id` صار غير صالحٍ بعد أوّل إقلاع لأنّ الدور أُنشئ بمعرّفٍ **عشوائيّ** حين لم يكن `AIZZAK_APPROLE_ROLE_ID` / `VAULT_ROLE_ID` مضبوطَين. ثبّتهما في `.env` ثمّ شغّل هذا — والدور نفسه يبقى بعدها عبر أيّ إعادة تشغيل.

---

## ب) الفحص والإثبات

### 6 · `docker compose ps`

حالة كلّ خدمة. لكن **لا تقرأه كدليل**: العلّة #10 كانت nginx يوجّه إلى عنوانٍ ميّت ويجيب **502** للعالم بينما `ps` يقول إنّ كلّ شيءٍ `healthy` وسجلّ التطبيق مليءٌ بـ`200`. السبب أنّ كلّ فحصٍ يسبر خدمةً **من داخل نفسها**. لذلك: **راجع حالة `nginx` نفسها أوّلاً** — فحصها هو الوحيد الذي يعبر الرابط على المخطّطين معاً (‏`http` و`https`).

### 7 · `curl -s http://localhost/health`

فحص الحياة (liveness) عبر الحافّة. قيمته أنّه **يعبر nginx ← app فعليّاً**، فيكشف ما لا يكشفه أيّ فحصٍ داخليّ.

### 8 · `curl -sk https://localhost/health/ready`

فحص الجاهزيّة فوق TLS. `-k` ضروريٌّ لأنّ الشهادة موقّعةٌ ذاتيّاً.

⚠️ `/health/ready` **لا يلمس أيّ تبعيّة عمداً**: الجاهزيّة تعني «انتهى الإقلاع»، لا «التبعيّات حيّة». هذا قرارٌ لا نقص، ونتيجته المباشرة: عند انتهاء `token_ttl` لتوكن AppRole يعجز التطبيق عن لمس أيّ سرّ مستأجِر بينما `/health/ready` **أخضر طوال الوقت**. فحاويةٌ صحيحة ليست بنفسها دليلاً على مسار بيانات — ولهذا وُجدت `deploy/smoke/`.

### 9–10 · `ws_smoke.py`

```bash
python3 deploy/smoke/ws_smoke.py localhost 80
```

```bash
python3 deploy/smoke/ws_smoke.py localhost 443 --tls
```

يثبت أنّ ترقية WebSocket تعبر الحافّة فعلاً: **101 Switching Protocols** ثمّ إغلاقٌ بالرمز **1008** (انتهاك سياسة — أي أنّ حارس المصادقة عمل، وهذه نتيجةٌ صحيحة لا عطل). تشغيله على المخطّطين ضروريٌّ لأنّ ترقية WS قد تنكسر في طبقة TLS وحدها بينما `ws://` سليم.

### 11 · `stack_smoke.py`

```bash
docker compose exec app python /app/deploy/smoke/stack_smoke.py
```

الإثبات الحيّ لمسار البيانات من داخل حاوية التطبيق: **OPS‑02** · **عزل RLS** فعليّاً (لا مجرّد وجود السياسة) · **التوقيع المسبق** لروابط MinIO. هذا هو ما يجيب سؤال «هل المكدّس يعمل؟» — لا `ps`.

### 12 · `approle_smoke.py`

```bash
docker compose exec -e VAULT_SECRET_ID=<id> app python /app/deploy/smoke/approle_smoke.py
```

يثبت سياسة Vault في **الاتّجاهين**: ما تسمح به السياسة يعمل، وما تحجبه **مرفوضٌ فعلاً**. الفارق جوهريّ — قراءة السياسة تثبت أنّ النصّ خُزِّن، لا أنّ التوكن محكومٌ به.

### 13 · `docker compose logs -f app`

متابعة السجلّ حيّاً. لاحظ قاعدةً متكرّرة في هذا المشروع: **`exec` لا `run`** عند التقاط المخرجات — مخرجات `exec` لا يلتقطها سائق سجلّات `json-file`، ومخرجات خدمةٍ يلتقطها **ويحتفظ بها**.

---

## ج) العمّال والمُرحّل

### 14–16 · العمّال الثلاثة

**لا تُمرّر `WORKER` بعد الآن** ([§3.133](log/3.133.md)). صارت لكلّ مستهلكٍ خدمتُه، تحمل قيمتها **حرفيّاً**، و**الثلاثة في الإقلاع الافتراضيّ** منذ [§3.134](log/3.134.md):

```bash
docker compose up -d                                  # الثلاثة ضمن الجميع — لا بروفايل في الملفّ
```

| الخدمة | الحالة |
|---|---|
| `worker-memory` | ✅ **افتراضيّة** — مقيسة حيّاً: 138 ثانيةً على مجرىً هادئ بـ`RestartCount = 0` ([§3.105](log/3.105.md) §5‑ب) |
| `worker-knowledge` | ✅ **افتراضيّة** — مقيسة حيّاً: ≥ 5 دقائق بـ`RestartCount = 0`، وهو **أوّل إقلاعٍ حاويٍّ لها في تاريخ المشروع** ([§3.105](log/3.105.md) §5‑ج) |
| `worker-media` | ✅ **افتراضيّة منذ [§3.134](log/3.134.md)** — أوّل إقلاعٍ حاويٍّ لها: **45 د 46 ث**، `RestartCount = 0`، صفر سطر خطأ، ومستهلكٌ **مسجَّل** على `cg.media` بـ`pending 0` |

> **ما فصل الخدمات لم يكن القدرة بل الدليل.** لم يكن أيٌّ منها ينهار لنقصِ محوّل حتّى وهي خلف البروفايل؛ الفارق أنّها لم تكن قد شُغّلت. دخلت كلٌّ منها بعد إقلاعٍ واحدٍ مقيس، **وبهذا لم يبقَ في `docker-compose.yml` مفتاح `profiles:` واحد**.
>
> ⭐ **والدليل المقبول ليس `docker ps`.** حاويةٌ `Up` تعني عمليّةً حيّة؛ وعمليّةٌ عالقةٌ في جمودٍ تبقى `Up` إلى الأبد. المقياس الصحيح هو الأمر 15: مستهلكٌ **مسجَّل** في المجموعة، و`idle` يُقاس بالثواني لا بالساعات (دورة `XREADGROUP` حيّة)، و`pending 0`. 📌 وإن رأيت مستهلكاً خاملاً **بالساعات** بـ`pending 0` فهو **شبحُ حاويةٍ ماتت** — Redis لا يحذف المستهلك عند موت العمليّة — يُنظَّف بـ`XGROUP DELCONSUMER`؛ أمّا `pending > 0` فرسائل محتجزة تُستردّ بـ`XAUTOCLAIM` قبل أيّ حذف.
>
> ✅ **ومنذ [§3.137](log/3.137.md) لم يعد هذا فعلاً يدويّاً**: العامل الحيّ يكنس إخوته الموتى كلّ `CONSUMER_SWEEP_INTERVAL_S` بالتسلسل الآمن نفسه (استردادٌ ⇒ إعادةُ تحقّق ⇒ حذفٌ أو رفض)، والخروج النظيف يحذف قيدَ العمليّة قبل موتها. يبقى الأمر 15 هو **مقياس الحياة** كما هو — وشبَحٌ باقٍ بعد نشرٍ حديثٍ صار بذاته إشارةَ خللٍ تستحقّ نظرةً في سطور `consumers.sweep_refused`.
>
> ⭐ **قيمة `WORKER` في `.env` لم تعد تعني شيئاً لـCompose** — كانت `${WORKER:-...}` تجعل `.env` يغلب `docker-compose.yml` بصمت، ولا يُكشَف إلّا بـ`docker compose config`. تبقى ذات معنىً لـ`python -m app.workers.main` المجرّد وحده.
>
> فإن انهار عاملٌ اليوم فهو **عطلٌ حقيقيٌّ يستحقّ القراءة**: بيئةٌ لا نقصُ كود (‏Vault · سرّ MinIO مشوَّه · `PROVIDER_ROUTING` يسمّي مزوّداً بلا محوّل) — والرسالة تسمّي السبب. و`media` وحده يضيف حاجة اعتمادٍ مخزَّنٍ باسم `image:openai`، وغيابُه يُفشل **المهمّة** لا الإقلاع — ولهذا لم يمنع غيابُه قياسَ الإقلاع في §3.134.

### 17 · `docker compose up -d outbox-relay`

يُقلع مُرحّل Outbox (نسخةٌ واحدة): يقرأ `platform.outbox` وينشر على مجاري Redis.

✅ **لم يعد الترتيب مُلزِماً.** مجموعات المستهلكين ما تزال تُنشأ عند `$` (ذيل المجرى)، لكنّ المُرحّل نفسه يضمنها الآن قبل أوّل نشرٍ على أيّ مجرًى — قبل أن يُقلع أيّ عامل (‏[design/08-local-runbook.md §4](design/08-local-runbook.md)، `stream-topology-plan.md`).

### 18 · `XLEN stream.<module>`

⚠️ **`XACK` لا يحذف.** مجاري Redis سجلٌّ إلحاقيّ: `XACK` يمسح قائمة المعلَّق فقط، فـ`stream.<وحدة>` ينمو بلا حدٍّ **حتّى مع عمّالٍ أصحّاء يُقرّون كلّ شيء**، وRedis هنا على `maxmemory 0`/`noeviction` ⇒ لا سقف في أيّ طبقة.

العلاج المنفَّذ هو `STREAM_MAXLEN` (افتراضيّ 100000؛ `0` يعطّل القصّ). لكن **راقب `XLEN` ولا تعامل السقف كحلّ**: القصّ قد يُسقط مدخلاتٍ لم يقرأها مستهلكٌ متعثّر وصفُّ الـoutbox موسومٌ `published` سلفاً ⇒ **فقدٌ حقيقيّ لا إعادة تسليم**.

### 18‑ب · ملفّ `electrical` — `ele-parse` و`worker-electrical` (WireTwin · INC‑1)

خدمتان خلف profile `electrical`، **معطّلتان افتراضياً**: `docker compose up -d` لا يبدأ أيّاً منهما، ولا تُفعَّل الميزة إلا بعلم `ELECTRICAL_ENABLED=true` أيضاً (قبلها `/api/v1/electrical/*` تردّ 503). الشرح الكامل والعزل في [`08 §4.29`](design/08-local-runbook.md).

```bash
# 0) الهجرة أولاً، بقرارٍ بشريّ، وعبر migrate وحدها (لا alembic مباشرةً)
docker compose up migrate
# 1) بناء الصورتين محلياً (يلزم COMPOSE_FILE=docker-compose.yml:docker-compose.build.yml في .env)
docker compose --profile electrical build ele-parse worker-electrical
# 2) الخدمتان وحدهما، دون إعادة إنشاء شيء آخر
docker compose --profile electrical up -d --no-deps ele-parse worker-electrical
docker compose --profile electrical ps ele-parse worker-electrical      # كلتاهما healthy
# 3) آخر خطوة: ELECTRICAL_ENABLED=true في .env ثم
docker compose up -d --no-deps app
```

- **الإيقاف:** `docker compose --profile electrical stop ele-parse worker-electrical`. الرسائل تنتظر على المجرى. و`ELECTRICAL_ENABLED=false` يُعيد المسارات إلى 503.
- **`--profile electrical` في كلّ أمر** يخصّ الخدمتين، وإلا قال Compose «no such service». ويمكن بدلاً منه إضافة `electrical` إلى `COMPOSE_PROFILES` في `.env`.
- **الحجم المؤقّت `ele-stage`** نسخةٌ مؤقتة لفحصٍ واحد ينظّفها العامل؛ حذفه بـ`docker volume rm` يمنعه الخطّاف، ولا حاجة إليه.
- **حالُ التعرّف:** `/health` يعطي `recognizer: null`، وطلبُ التعرّف أو المسح يعطي `503 recognizer_unavailable`: هذا **متوقَّع وليس عطلاً**، فلا نموذج قراءة في الصورة قبل `PR‑F`.
- **`ele-parse` لا يصله أحد من المضيف:** شبكته `internal: true` ولا منفذ منشور. فالفحص اليدويّ يمرّ عبر 18‑ج لا عبر `curl`.
- **بعد بناء الصورة** يُقرأ الإصدار من داخل الحاوية، والمنتظر `"service_version":"2.3.0"` (الصورة فيها قفل الطفل):

```bash
docker compose --profile electrical exec ele-parse python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8090/health', timeout=2).read().decode())"
```

- **`ele-parse` في حال `Restarting` ولا يصير `healthy`:** اقرأ `docker compose --profile electrical logs ele-parse`. السطر `ele-parse 2.3.0: children cannot be locked: …` (مع السبب وإصدار Landlock ومعمارية الجهاز، وخروج 78) يعني أنّ المضيف لا يستطيع قفل الطفل: نواةٌ أقدم من 5.13، أو بلا Landlock مفعّلاً، أو ملفُّ seccomp يمنع نداءاته، أو معمارية غير `x86_64` و`aarch64`. لا منفذَ يُفتح ولا طلبَ يُقبل، والعاملُ يرى الخدمة غير متاحة. العلاج في المضيف لا في الإعدادات: لا مفتاحَ يعطّل القفل، ولا تُضاف `seccomp=unconfined`. والسطر يسمّي الخطوة التي فشلت (Landlock، أو إحدى قواعده، أو seccomp). أمّا `could not check that children can be locked` (مهلة 10 ثوانٍ، أو نفاد ذاكرة، أو لم يبدأ طفل) فالفحص لم يكتمل: حِملٌ على المضيف لا حكمٌ على نواته، ورمزه 78 أيضاً، وتعيده `unless-stopped`. والسطرُ السليم عند البدء: `ele-parse: children are locked (landlock abi N)`.

### 18‑ج · `ele-parse inspect` — حاوية مؤقتة معزولة

يفحص PDF محلياً بلا شبكة ولا كتابة، وهو ما تقوم عليه أداة التوصيف وملفّات الاختبار المثبّتة. المجلد يُركَّب **للقراءة فقط**، ويُكتب الناتج بتحويل `stdout`:

```bash
docker run --rm --pull never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges:true --tmpfs /tmp:size=64m \
  -v /مسار/العيّنات:/in:ro aizzak/ele-parse:dev \
  python -m services.ele_parse inspect /in/ملف.pdf > مجلد-الفحوص/<sha256-الملف>.json
```

- الصورة تُبنى بـ18‑ب (الخطوة 1) أو `docker build -f services/ele_parse/Dockerfile -t aizzak/ele-parse:dev .`.
- اسم ملف الناتج هو **SHA‑256 للـPDF** (`sha256sum`)، فأداة التوصيف لا تقبل غير ذلك هويةً للملف.
- رمز الخروج 2 وسطر `code: detail` على `stderr` يعنيان أنّ الملف مرفوض (غير PDF، تالف، مشفّر)، ولا يُكتب له ناتج.
- رمز الخروج **78** وسطر `children cannot be locked` على `stderr` يعنيان أنّ هذا المضيف لا يستطيع قفل الطفل (نواةٌ أقدم من 5.13 أو بلا Landlock، انظر 18‑ب)، فلا يُقرأ الملف أصلاً. وهذا هو فحصُ متطلَّب المضيف. و78 مع `could not check` فحصٌ لم يكتمل، فيُعاد. والسطر `ele-parse: children are locked (landlock abi N)` على `stderr` يعني أنّ القفل يعمل.

### 18‑د · أداة التوصيف — `app.ops.electrical_characterize`

تشغّل الدوال النقية نفسها التي يشغّلها العامل على مخرجات 18‑ج وتكتب تقريراً مجمّعاً بالأعداد والبصمات. لا تفتح قاعدة بيانات ولا شبكة، فتعمل من `.venv` على المضيف.

```bash
.venv/bin/python -m app.ops.electrical_characterize \
  --inspections مجلد-الفحوص --out تقرير.json --markdown تقرير.md
```

- بلا `--with-names` لا تحمل المخرجات أسماء ملفات. وكلّ نصٍّ جاء من PDF أو من اسم ملف يُهرَّب قبل الكتابة.
- أول تشغيل على عيّنات المالك خارج INC‑1 (بعد الدمج)، والتقرير المجمّع وحده يدخل المستودع بقرار المالك.
- بيئة `scan.sh` الثانية لاعتماديات `ele-parse` موثّقة في القسم 31‑ب.

---

## د) الأسرار — Vault وAppRole

### القاعدة الحاكمة: أيّ المتغيّرات مضبوطة **هو** المُبدِّل

`create_vault_client` **يفضّل التوكن متى وُجد**:

| الوضع | `VAULT_TOKEN` | `VAULT_ROLE_ID` | `VAULT_SECRET_ID` |
|---|---|---|---|
| Token (تجاوزٌ يدويّ — نادر) | توكنٌ جذرٌ حقيقيّ | — | — |
| **AppRole (الوضع العاديّ، محلّيّاً وفي كلّ بيئة)** | **فارغ** | من Vault | في `.env` (يكتبه `install.sh` على الخادم)، أو من الصَّدَفة وهي تفوز |

⚠️ `VAULT_TOKEN=` الفارغ **ليس قيمةً ناقصة، بل هو المُبدِّل**. وتوكنٌ مضبوطٌ بجانب زوج AppRole يعني أنّ الزوج لا يُستعمل إطلاقاً — **والنشر يبدو ناجحاً**.

### 19 · قراءة `role_id`

```bash
docker compose exec -T vault sh -c 'export VAULT_ADDR=http://127.0.0.1:8200 VAULT_TOKEN="$(sed -n "s/.*\"root_token\": *\"\([^\"]*\)\".*/\1/p" /vault/init/init.json)"; vault read -field=role_id auth/approle/role/app/role-id'
```

التوكن الجذر يُقرأ من `init.json` داخل الحاوية نفسها فلا يغادرها؛ وبلا `VAULT_ADDR` و`VAULT_TOKEN` يفشل `vault` فيها.

`role_id` **معرّفٌ ثابتٌ لا سرّ** — يجوز وضعه في `.env` (ويُستحسن تثبيته بـ`AIZZAK_APPROLE_ROLE_ID`، وإلّا وُلِّد عشوائيّاً عند أوّل بذر).

### 20 · توليد `secret_id`

```bash
docker compose exec -T vault sh -c 'export VAULT_ADDR=http://127.0.0.1:8200 VAULT_TOKEN="$(sed -n "s/.*\"root_token\": *\"\([^\"]*\)\".*/\1/p" /vault/init/init.json)"; vault write -f -field=secret_id auth/approle/role/app/secret-id'
```

`-f` تعني «بلا حقول» — العمليّة كتابةٌ تولّد قيمةً جديدة. هذا **السرّ الوحيد في البيئة**، و**يُحفظ في `.env`**: يكتبه `deploy/release/install.sh` على الخادم بعد أن يسكّه من داخل الحاوية، ولا يُطبع.

### 21 · إقلاع التطبيق بوضع AppRole

```bash
VAULT_TOKEN= VAULT_SECRET_ID='<الملتقَط>' docker compose up -d app
```

يُقرأ `VAULT_SECRET_ID` من `.env`، أو يُمرَّر **من الصَّدَفة**: تفسير Compose يستشير البيئة الحقيقيّة أيضاً، **والصَّدَفة تفوز**. و`VAULT_TOKEN=` الفارغ يُبقي الوضع على AppRole.

⚠️ **عمر التوكن مقيسٌ لا مُفترَض:** `token_ttl=1h` لتوكن AppRole الذي يستعمله التطبيق (لا علاقة له بالتوكن الجذر). وVault على **مسار التشغيل** لا الإقلاع وحده، فالعَرَض تطبيقٌ يخدم الطلبات ساعةً ثمّ يعجز عن لمس أيّ سرّ مستأجِر — و`/health/ready` أخضر طوال الوقت. العلاج منفَّذ: إعادة مصادقةٍ **واحدة** عند 403/401 ثمّ إعادة المحاولة.

### 22 · `cat /vault/init/init.json`

```bash
docker compose exec vault cat /vault/init/init.json
```

Vault **لم يعد بوضع `-dev`**: يعمل بتخزين `file` دائمٍ على حجمين مُسمَّيَين — `vault-data` (‏KV + Transit + AppRole) و`vault-init` (مفتاح فكّ الختم + التوكن الجذر، منفصلٌ عمداً). و`deploy/vault/start.sh` يقود Vault خلال `operator init` (أوّل إقلاعٍ فقط) أو `operator unseal` (كلّ إقلاعٍ بعده) **قبل** أن يستطيع فحص الصحّة الإبلاغ بالنجاح — وهو ما يجعل `depends_on: {condition: service_healthy}` يعني: Vault **مفكوك الختم واستُخدِم فعلاً**، لا مجرّد «يستجيب».

⚠️ لا KMS محلّيّاً، فـ`start.sh` يكتب **مفتاح فكّ الختم والتوكن الجذر في ملفٍّ نصّيٍّ عاديّ** بصلاحيّة `chmod 600`. أيّ من يصل ذلك الحجم — نسخةً احتياطيّةً غير مشفّرة أو وصولاً لجذر المضيف — يفكّ ختم Vault ويقرأ **كلّ** سرّ يحرسه. **مقبولٌ لمضيفٍ واحدٍ محلّيّ فقط، وغير مقبولٍ إطلاقاً لإنتاجٍ حقيقيّ.** مسار الترقية: auto-unseal عبر KMS خارجيّ (`seal "awskms"` / `"gcpckms"` / `"azurekeyvault"`)، أو Transit auto-unseal عبر مثيل Vault **آخر** خارج هذا المضيف — وكلاهما يحتاج تلك الخدمة موجودةً مسبقاً، فلم يُنفَّذ هنا.

### 23 · النسخ الاحتياطيّ والاستعادة

```bash
docker compose exec vault cat /vault/init/init.json > vault-init-backup.json
```

انسخه إلى مكانٍ **مشفَّرٍ خارج المستودع فور أوّل إقلاع**: هو المفتاح الوحيد لفكّ ختم Vault على هذا الحجم، وفقدانه بينما `vault-data` قائمٌ يعني بياناتٍ **غير قابلةٍ للفكّ إلى الأبد** — تماماً كفقدان مفتاح Transit نفسه.

والاستعادة (فُقد حجم `vault-init` بينما `vault-data` سليم):

```bash
docker cp vault-init-backup.json aizzak-vault-1:/vault/init/init.json
```

ثمّ أعد تشغيل `vault` — يجد `start.sh` الملفّ ويفكّ الختم به بدل محاولة تهيئةٍ جديدة (وهو يرفض ذلك تلقائيّاً إن وجد Vault مُهيَّأً بلا ملفٍّ محليٍّ يطابقه).

### 24 · `docker compose restart vault`

**لا يمحو شيئاً بعد الآن**: KV والTransit وAppRole تبقى، ومفتاح Transit **نفسه** لا يتجدّد. ولا حاجة لإعادة تشغيل `vault-bootstrap` بعده — القاعدة الذهبيّة القديمة «`up -d` لا `docker start`» عادت غير ضروريّةٍ **لهذا السبب تحديداً**، وإن بقيت صحيحةً لأسبابٍ أخرى.

### 24‑ب · قاعدة الأحجام — أيُّ أمرٍ يمحو ماذا

الأحجام المُسمّاة تحمل **كلّ** حالةٍ دائمةٍ على هذا المضيف: قاعدة البيانات، وتخزين Vault ومفتاح فكّ ختمه، وQdrant، وMinIO — إضافةً إلى بيانات مشروع `alpha` القديم. وسلوكُ `prune` ليس ما يظنّه أكثرُ الناس، فقُيس في 2026‑08‑13 على **Docker 29.6.1** بحجمٍ مُسمّىً تجريبيٍّ معزولٍ بلافتة:

| الأمر | الأحجام المجهولة | الأحجام **المُسمّاة** |
|---|---|---|
| `docker volume prune` | تُحذف | **تنجو** ✅ |
| `docker system prune --volumes` | تُحذف | **تنجو** ✅ |
| `docker volume prune -a` | تُحذف | **تُحذف** ❌ |
| `docker compose down -v` | — | **تُحذف** (أحجام المشروع) ❌ |

منذ Docker 23 صار `volume prune` بلا `-a` يمسّ **المجهولة وحدها**. فالسلاح الحقيقيّ ليس `prune` المجرّد بل **`-a`** و**`down -v`**.

⚠️ **ومزلقةٌ مقيسةٌ بالتجربة:** `docker system prune --filter label=…` **يتجاهل اللافتة عند ذاكرة البناء** — تجربةٌ قُصد بها حجمٌ واحدٌ مُلافَتٌ مسحت 34.82 GB من الـbuild cache. اللافتة تُقيّد الحاويات والصور والأحجام، **لا** ذاكرة البناء.

**القاعدة:**

1. لا `prune` للأحجام على هذا المضيف. للتنظيف استعمل `docker builder prune` وحده — لا يمسّ الأحجام إطلاقاً.
2. أيُّ حذفٍ **يُسمّي الحجم صراحةً**: `docker volume rm <name>`.
3. `docker compose down -v` ممنوعٌ إلّا بعد نسخٍ احتياطيٍّ مثبَت — يمحو `postgres-data` و`vault-data` و`vault-init` معاً، وفقدُ الأخيرين = **فقدُ اعتماد المستأجرين نهائيّاً** (§23).

وهذه القاعدة **مفروضةٌ آليّاً** لا موصىً بها: خطّاف `PreToolUse` في [`.claude/settings.json`](../.claude/settings.json) يرفض الأوّل والثالث ويطلب تأكيداً على الثاني.

📦 وبيانات `alpha` الثلاثة مؤرشفةٌ خارج Docker في `/home/volume-archive/` (‏8.0 MB مضغوطة، 2026‑08‑13)، فحذفها لم يعد نهائيّاً. والاستعادة:

```bash
docker run --rm -v alpha-infra_pg-data:/dest -v /home/volume-archive:/src alpine:3.20 tar -xzf /src/alpha-infra_pg-data.20260813.tar.gz -C /dest
```

---

## هـ) البوّابات الخمس ودورة التطوير

تُشغَّل من داخل WSL بعد `source .venv/bin/activate` (أو بمسار `.venv/bin/` صراحةً — أدوات venv اللينكسيّة لا تعمل من Git‑Bash).

### 25–26 · `ruff format --check .` و`ruff check .`

الأولى تتحقّق من التنسيق دون تعديل (احذف `--check` لتصلح الملفّات مكانها)، والثانية هي الفحص الساكن. آخر قياسٍ مغلق: ✅ 471 ملفاً.

### 27 · `mypy src`

تحقّق الأنواع الصارم (‏`--strict` مضبوطٌ في `pyproject.toml`) على `src/` وحدها. آخر قياسٍ مغلق: ✅ 334 ملفاً.

### 28 · `lint-imports`

**البوّابة المعماريّة.** ينفّذ تسعة عقودٍ في `.importlinter` (‏`D‑17`) تفرض قاعدة الاعتماد آليّاً: الاتّجاه للداخل فقط · `domain/` لا يستورد شيئاً تقنيّاً · **لا أحد يستورد `infrastructure/` إلّا `framework/di/composition_root.py`**. آخر قياس: ✅ **9/0**.

### 29–31 · `pytest`

```bash
pytest
```

الحزمة كاملةً. كلّ وسم بنيةٍ محليّة يسبر عنوانه ويتخطّى عند غيابه في التشغيل العادي. بعد رفع الحزمة الاختبارية استعمل `REQUIRE_LIVE=1 pytest -rs` كي يصير أي غيابٍ فشلاً صريحاً؛ وهذا هو نمط وظيفة التكامل في CI.

#### 29‑ب · `set -a; . ./.env.test; set +a` — شرط تشغيل اختبارات التكامل

```bash
set -a; . ./.env.test; set +a
pytest tests/integration
```

**حمّل البيئة قبل `pytest` لا بعده.** ملفّ `.env.test` يحمل كلّ متغيّرات `TEST_*`: العناوين والاعتمادات الفعليّة — سبعة `TEST_DATABASE_URL*` بأدوارها السبعة، و`TEST_REDIS_URL`، و`TEST_MINIO_*`، و`TEST_QDRANT_URL`، و`TEST_VAULT_ADDR`/`TEST_VAULT_TOKEN`، و`TEST_EMBEDDING_URL`، و`TEST_OLLAMA_BASE_URL`. و`set -a` يجعل كلّ إسنادٍ تالٍ مُصدَّراً، والنقطة تنفّذ الملفّ في الصَّدَفة الحاليّة (لا في صَدَفةٍ ابنة تموت بمتغيّراتها)، و`set +a` يُعيد السلوك إلى أصله بعده مباشرةً.

> ⚠️ **لهذا الملفّ وحده.** لا تُصدِّر `.env` بالطريقة نفسها — الصَّدَفة تجرّد اقتباس JSON في `PROVIDER_ROUTING` فيفشل التحميل بـ`SettingsError` (‏الأمر 34‑ب).

بدون هذا السطر تبقى الافتراضيّات المكتوبة في [`tests/integration/conftest.py`](../tests/integration/conftest.py): تقصد المكدّس الصحيح على منافذه المزاحة، لكنّها تحمل كلمات سرٍّ نائبة تُرفَض. والنتيجة **تخطٍّ مُعلَنٌ بسببه** لا انفجار:

```
SKIPPED [1] tests/integration/test_workspace_repository_rls.py:142: live PostgreSQL (role owner)
at 127.0.0.1:15432 refused the handshake -- InvalidPasswordError: password authentication failed
for user "aizzak_owner"
```

📌 **والتخطّي ليس نجاحاً.** والفرق مقيسٌ لا مُقدَّر، على المكدّس نفسه وفي الدقيقة نفسها: مع تحميل البيئة **382 نجحت · 10 تخطٍّ** (‏3:10 دقيقة)، وبدونه **392 تخطٍّ · صفر تشغيل** (‏2.86 ثانية). سطرٌ واحد يفصل بين حزمة تكاملٍ تُثبت شيئاً وحزمةٍ لا تقول شيئاً. و`REQUIRE_LIVE=1` يقلب كلّ تخطٍّ من هذا النوع إلى فشلٍ صريح — استعمله حين تكون قد رفعت المكدّس فعلاً.

```bash
pytest -rs
```

يطبع **اسم وسبب كلّ تخطٍّ** — وهو ما فعله CI، والفرق الوحيد بين «تخطٍّ سليم» و«تخطٍّ يخفي عطلاً».

```bash
pytest -m live_db
```

مسبارٌ واحد فوق PostgreSQL الحاوي (وكذا `live_qdrant` · `live_minio` · `live_vault` …)، بينما `live_ollama` يقصد خدمة WSL الأصلية. قاعدة الاختبار `aizzak_test` بدورَي `aizzak_owner` و`app_rw`، و`.env.test` يحمل الاعتمادات الفعلية وكلّ عناوين `TEST_*`.

⚠️ **غياب `.env.test` كان ينفجر ولا يتخطّى.** المِسبار كان يفحص المنفذ وحده، ومنفذٌ مفتوحٌ بكلمة سرٍّ خاطئة ليس «غير قابلٍ للوصول»، فيمضي التجهيز ثمّ ينهار: **392 خطأً** في `pytest tests/integration` بينما `pyproject.toml` يَعِد بالتخطّي. الآن يُجري كلّ مِسبار `live_*` **مصافحةً حقيقيّة** بعد فحص المنفذ — اتّصالٌ ثمّ استعلامٌ تافه بالمصنع نفسه الذي سيستعمله الاختبار: `SELECT 1` لكلّ دورٍ من أدوار Postgres السبعة · `PING` لـRedis · `bucket_exists` **موقَّعٌ** لـMinIO · سرد المجموعات لـQdrant · `GET /health` لخدمة التضمين · حالة الختم ثمّ قبول التوكن لـVault · سرد النماذج لـOllama. فأيّ فشلٍ في الاعتماد يصير تخطّياً يحمل رسالة السائق نفسها، ويُدفع ثمنه **مرّةً واحدةً لكلّ جلسة** لا مرّةً لكلّ اختبار.

MinIO مثالٌ مقصود: `_MINIO_SECRET_DEFAULT` هي `aizzak-test-secret`، وبعد تدوير الحساب كانت تنتج `SignatureDoesNotMatch` في كلّ اختبار؛ اليوم تردّ المصافحة `AccessDenied` مرّةً واحدةً ويُعلَن السبب. وحارس D‑1 يظلّ يرفض اختلاف `MINIO_TEST_SECRET_KEY` و`TEST_MINIO_SECRET_KEY` عندما يكونان مضبوطين معاً، لكنه لا يربط الاسمين بنيوياً.

⚠️ الوسم `integration` **حُذف**: كان مُعلَناً في `pyproject.toml` وغيرَ مستعمَلٍ على أيّ اختبار، فـ`pytest -m "not integration"` لم يكن يستثني شيئاً و`pytest -m integration` كان يجمع صفراً **ويخضرّ**. لا تكتبه في أمرٍ جديد — البوّابة هي `pytest` وحدها.

### 31‑ب · `deploy/supply-chain/scan.sh`

المدخل الوحيد لفحص سلسلة التوريد (`PLT‑19`، NFR‑LIC‑07، NFR‑SEC‑04)، وهو ما تشغّله وظيفة `supply-chain` في `ci.yml` بالأمر نفسه. يبني بيئتين: `runtime` كما يبنيها `Dockerfile` (ترقية `pip` إلى الإصدار المثبّت، ثم `pip install '.[parsers]'`، ثم إزالة `aizzak-platform`)، و`ele-parse` من `services/ele_parse/requirements.txt` بالأمر `pip install --require-hashes` كما تثبّتها صورتها. ويولّد لكلٍّ SBOM بصيغة CycloneDX 1.6، ويفحص الثغرات بـ`pip-audit`، ثمّ يطبّق `deploy/supply-chain/license-policy.toml` بفاحصٍ بالمكتبة القياسية وحدها (`supply_chain_check.py`). رمز الخروج هو الأسوأ من رمزَي البيئتين (الفاحص يعمل على الاثنتين دائماً، فلا تُخفي مخالفةُ إحداهما الأخرى): 0 نجاح · 1 مخالفة (ترخيصٌ خارج السياسة، أو قرار حزمةٍ قديم، أو ثغرةٌ بلا استثناء صالح، أو مكوّنٌ لم يُدقَّق) · 2 مدخلٌ ناقص أو سياسةٌ غير صالحة (فحصٌ لم يجرِ، فلا يمرّ فحصٌ فارغ).

- **المخرجات** في `build/supply-chain/` (مُتجاهَلة في git): `sbom.cdx.json` و`audit.json` و`runtime-freeze.txt` و`report.md` لبيئة `runtime`، ومجلد `ele-parse/` فيه `freeze.txt` و`sbom.cdx.json` و`audit.json` و`report.md` للبيئة الثانية. و`ci.yml` لم يتغيّر (`INC1‑Q‑3` (أ))، فيرفع الملفات الأربعة الأولى وحدها؛ لذلك `report.md` الأعلى يجمع **تقرير البيئتين** (`runtime` ثم `ele-parse`) وتجميد `ele-parse`، فأدلّة البيئة الثانية (جدول مكوّناتها وتراخيصها وجدول ثغراتها) تصل إلى المرفوع. أما SBOM و`audit.json` الخامّان لـ`ele-parse` فيبقيان في المجلد. والتقرير يذكر مكوّنات AGPL (تُعلَّم ولا تُرفض)، وترخيص الجذر، وكلّ استثناء ثغرةٍ وحاله (طُبِّق، أو لم يُبلَّغ عنه، أو انتهى). ويذكر كلّ مكوّنٍ في الـSBOM لم يُدقَّق وسببه، والمكوّن الذي لم يُدقَّق مخالفة؛ وإن لم يُترك أحد قال ذلك صراحةً. وسطر الخلاصة (واحد لكل بيئة، باسمها بين قوسين) يعدّ المجمَّد والمكوّنات وما لم يُدقَّق والمُدقَّق والمستثنى. و`PyMuPDF` (AGPL‑3.0) يُعلَّم في تقرير `ele-parse` كما يُعلَّم في `runtime`.
- **ما يُفحص** اعتماديات بايثون لوقت التشغيل في البيئتين، لا `[dev]`، ويدخل فيها `pip` نفسه: `pip freeze --all` يُبقيه في المجموعة المُدقَّقة. وهو النسخة الوحيدة في صورة `app` (في `/opt/venv`)، لأن مرحلة `runtime` في `Dockerfile` تحذف `pip` صورة الأساس (`/usr/local/bin/pip*` و`site-packages/pip` و`pip-*.dist-info`)؛ وهو النسخة الوحيدة في صورة `ele-parse` أيضاً. وعجلة `ensurepip/_bundled/pip-25.0.1-py3-none-any.whl` تبقى في الصورتين: ملفٌّ لا حزمة مثبَّتة، وتبذر منه `python -m venv` و`ensurepip` فقط. **ولا يُفحص** هنا حزم نظام التشغيل ولا الصور المبنية ولا صورة التضمين: أُجّلت بقرار المالك `INC1‑Q‑3` (أ) إلى خطوة «جاهزية الخادم» قبل أول نشر لـWireTwin على خادم (لا إلى `PLT‑17`).
- **إصدار `pip` واحد يُتحقَّق منه في مكان واحد:** الإصدار نفسه في `deploy/supply-chain/pip-bootstrap.txt` (ملف واحد بتجزئة العجلة، يثبّت منه `Dockerfile` و`scan.sh` كلاهما بـ`--require-hashes`، فلا يتوقف تنزيل `pip` على جذور TLS التي يثق بها `pip` 25.0.1 المبذور)، وفي `services/ele_parse/Dockerfile` (`ARG PIP_VERSION`) وفي `services/ele_parse/requirements.txt`. واختبار الوحدة `tests/unit/test_supply_chain_check.py` يُفشل إن اختلفت، وإن نزل الإصدار دون **26.2.2**. وعند الترقية غيّرها في المواضع الثلاثة معاً (مع تجزئة عجلة `pip` في الملفين). **وراجع `pip/_vendor/vendor.txt` للإصدار الجديد (`certifi` و`urllib3`)، لا `pip-audit` وحده:** هو لا يرى ما في `pip/_vendor/`.
- **`ele-parse` والتجزئات:** `services/ele_parse/requirements.txt` يحمل تجزئات SHA‑256 لكل متطلَّب (عجلات `pymupdf` و`onnxruntime` و`numpy` و`protobuf` و`flatbuffers` و`packaging` و`pip`)، والصورة والفحص يثبّتانه بـ`--require-hashes`، وصورة `ele-parse` مثبّتة الأساس بالوسم وبتجزئة الفهرس متعدّد المعماريات. ولا يُبنى من المصدر عند غياب عجلة المنصة: يفشل التثبيت.
- **اختلاف إصدار `pymupdf` بين البيئتين:** `runtime` يحلّ `pymupdf>=1.24,<2` (مدى مفتوح)، و`ele-parse` يثبّت إصداراً واحداً. يطبع `report.md` الإصدارين ويقول صراحةً إن اختلفا (ملاحظة لا مخالفة)، وتُحكم كل بيئة على إصدارها وحده ولا تُدمج البيئتان.
- **قرار المالك في السياسة:** كلّ مدخلٍ يوسّع السياسة (`[allow].approved` و`[[package]]` و`[[vulnerability]]`) يحمل في `decision` معرّف قرار مالكٍ بإحدى صيغتين لا غير: `"SRS D-<n>"` أو `"INC<n>-Q-<n>"`، مثل `decision = "SRS D-32"` و`decision = "INC0-Q-10"`. **داخل القيمة شرطة ASCII وأرقام لاتينية**، لا الشرطة U+2011 التي تكتب بها الوثائق المعرّفات، فالفاحص يطابق النصّ حرفاً بحرف. والنصّ الحرّ أو الغائب يجعل السياسة كلّها غير صالحة (خروج بـ2). ولا يضيف وكيلٌ مدخلاً منها دون قرار المالك.
- **قرار الحزمة مقيَّدٌ بما رُوجع:** يحمل كلّ `[[package]]` الحقلين `declared` (مداخل الترخيص المعلَنة في الـSBOM يوم القرار، كما يطبعها التقرير، بلا ترتيب) و`versions` (مدى مغلق من أعلى: `==`، أو حدٌّ أدنى وحدٌّ أعلى). فإن أعلن إصدارٌ غير ذلك، أو خرج عن المدى، صار مخالفة «قرارٌ قديم يحتاج المالك» ولا يمرّ بالقرار القديم. والمدى اليوم: `pyphen` ‏`>=0.18.1,<0.20`، و`pycryptodome` ‏`>=4.2.0,<4.5`، و`pypdfium2` ‏`==5.14.0`، لأنّ إشعارات PDFium المضمَّنة رُوجعت على هذا الإصدار وحده (SRS D‑33). و`pypdfium2` تابعةٌ لـ`camelot-py` وليست اعتمادية مباشرة، لذلك صارت مثبّتة في `pyproject.toml` (مجموعة `parsers`) على الإصدار نفسه، فلا يصلنا إصدارٌ جديد منها تلقائياً؛ ورفعُ هذا التثبيت هو ما يوقفه فحص السياسة حتّى يراجعه المالك (واختبار الوحدة يُفشل إن اختلف التثبيت عن `versions`). وكذلك `pycryptodome` (تابعةٌ لـ`minio`) مقيَّدة في `pyproject.toml` (الاعتماديات الأساسية) بالمدى نفسه `>=4.2.0,<4.5`، فلا يصلنا إصدار 4.5 قبل مراجعة المالك، وللتقييد اختبار وحدة يُفشل إن اختلف عن `versions`.
- **استثناء الثغرة** مؤرَّخ بتاريخَي TOML (`added` و`expires`)، لا يتجاوز 90 يوماً، ولا يبدأ بعد اليوم، وبقرار مالك. والمخالف لذلك يجعل السياسة غير صالحة (خروج بـ2)، والمنتهي لا يغطّي ثغرته.
- **استثناء ثغرةٍ واحد اليوم:** `CVE-2026-137940` في `pillow` (≤ 13.0.0، ولا إصدار مُصلَح بعد)، بقرار المالك `INC2‑Q‑7`، وينتهي 2027‑01‑31. الثغرة تُسقط العملية عند القسمة في `ImageMath` وحده، ولا يستدعيه كود المنصة (يحرسه اختبار وحدة) ولا مكتبة مثبَّتة. احذف المدخل حين يصدر الإصلاح.
- **استثناءات `pip` السابقة:** حُذفت استثناءات `pip` الستّة (`INC0‑Q‑10`، كان موعدها 2027‑01‑28) مع ترقية `pip` في `PR‑D` (`INC1‑Q‑3` (أ)). المثبَّت **26.3** لا 26.2: الإصدار 26.2 يصلح التنبيهات الستّة (أعلى إصلاح `PYSEC-2026-3721` في 26.2)، لكنه يضمّ `certifi` 2026.06.17 الذي ما زال يثق بجذر `emSign` المخترَق (`GHSA-6q48-6c7w-9gw2`)، والإصدار 26.3 يضمّ 2026.10.23 النظيف. والحدّ الأدنى 26.2.2 يحرسه اختبار الوحدة لا الفحص. فأي ثغرة تظهر على `pip` أو غيره تُحمِّر الفحص حتى يُرقّى أو يقرّر المالك استثناءً مؤرَّخاً.
- يحتاج الشبكة؛ وانقطاعها في منتصف `pip-audit` يخرج بـ2 لا بنجاحٍ كاذب، فأعد التشغيل.

### 32 · `alembic revision -m "..."`

يولّد هجرةً جديدة. القيد المعماريّ: **لا مفاتيح أجنبيّة عابرةً بين المخطّطات** (كلّ وحدةٍ مخطّطٌ وسلسلة هجراتٍ مستقلّة). وللتطبيق استعمل `provision` لا `alembic upgrade` (‏§3 أعلاه).

### 33–34 · عمليّات يدويّة

```bash
python -m app.ops.retention
```

مكنسة الاحتفاظ — تحذف من الجداول الثلاثة غير المحدودة بدور `RETENTION_SWEEPER` (‏SELECT/DELETE عليها وحدها). **يدويّاً لا خدمةً دائمة.**

```bash
python -m app.ops.rotate_transit
```

تدوير مفتاح Vault Transit بدورٍ صلاحيّته `UPDATE` مقصورٌ على العمود `ciphertext_ref` وحده (‏P1‑9). **يدويّاً لا خدمةً دائمة.**

```bash
python -m app.ops.notify_groups list
python -m app.ops.notify_groups sweep --yes
```

يكنس مجموعات `cg.notify.<مضيف>.<pid>` التي لا يملك أحدٌ في المنظومة كنسها ([§3.135](log/3.135.md)): كانس الإقلاع محصورٌ في مضيفه **عمداً**، فمجموعات حاويةٍ أُعيد إنشاؤها تبقى إلى الأبد — 4 لكلّ إعادة إنشاء، و**20** منها قِيست هنا.

> ⚠️ `sweep` لا رجعة فيه ويرفض بلا `--yes`؛ شغّل `list` أوّلاً. ثلاث بوّابات أمان (`consumers = 0` · `pending = 0` · ليست PID حيّاً على هذا المضيف) **زائد قراءتين يفصلهما 5 ث** — لأنّ جسراً بين `ensure_group` وأوّل `XREADGROUP` يُظهر صفر مستهلكين للحظة، وتدميرُ مجموعته حينها يُفشل قراءته التالية بـ`NOGROUP`. ولا تمسّ الأداة `cg.knowledge`/`cg.media`/`cg.memory` إطلاقاً.

>
> 📌 **من مضيف WSL** مرّر `REDIS_URL=redis://127.0.0.1:16379/0` أمام الأمر — ولا تُصدِّر `.env` بـ`set -a` قبله: الصدفة تجرّد اقتباس JSON في `PROVIDER_ROUTING` فيفشل التحميل بـ`SettingsError`.
>
> ✅ **والقاعدة نفسها تعمل الآن بلا مشغّل** ([§3.137](log/3.137.md)): مهمّةٌ خلفيّةٌ في API كلّ `NOTIFY_GROUP_SWEEP_INTERVAL_S` (‏افتراضيّ 900 ث · `0` يُعطّل)، **بالنصّ نفسه لا بنسخةٍ منه** — انتقلت القاعدة إلى `consumers/sweeper.py` وبقي هذا الأمر غلافاً فوقها. تُستعمل الأداة حين لا يُنتظَر المؤقّت، أو من خارج الحاوية. **العشرون المقيسة أعلاه كُنِست فعلاً** (قياسٌ لاحق: صفر يتيمة).

```bash
python -m app.ops.load_seed plan   --seed-id dev-2026-09-03
python -m app.ops.load_seed run    --seed-id dev-2026-09-03
python -m app.ops.load_seed status --seed-id dev-2026-09-03 --export
python -m app.ops.load_seed purge  --seed-id dev-2026-09-03 --yes
```

بذرةُ الحمل التي تطلبها خطّةُ السعة `0.1` شرطاً ثالثاً: **مليونُ رسالةٍ · 100 ألف ملفّ · مليونُ متّجه · 200 مساحةَ عمل**، مكتوبةً **عبر** سياسات الصفوف لا حولها — والأداةُ ترفض العملَ بدورٍ `SUPERUSER` أو `BYPASSRLS`. حتميّةٌ ومُستأنَفة: إعادةُ التشغيل بعد انقطاعٍ تُكمل ولا تُضاعف.

> ⚠️ `DATABASE_URL` لهذه العمليّة دورُ `app_rw` **مباشرةً إلى `postgres:5432`** لا عبر المجمّع (‏`MAX_CLIENT_CONN` هو `ح‑3` نفسُه، وأداةُ قياسٍ تحتلّ مقعداً ممّا تقيسه تُفسد القياس). ومن المضيف: `PROVIDER_ROUTING` و`USAGE_DEFAULT_LIMITS` في `.env` **بلا اقتباس**، فـ`. ./.env` يُتلفهما — أعِد تصديرَهما خامَّين. التفصيل في [`08-local-runbook §4.10`](design/08-local-runbook.md).

### 34‑هـ · مولّدُ الحمل — `deploy/load/run.sh` و`--profile load`

```bash
deploy/load/smoke.sh                      # ~30 ث: يُثبت الهيكلَ لا المنصّة
deploy/load/run.sh peak                   # k6 من المضيف إن وُجد، وإلّا الحاوية
LOAD_K6=docker deploy/load/run.sh peak    # الصورةُ المثبَّتة قسراً
LOAD_SRC_IPS=0 deploy/load/run.sh peak    # بعنوانٍ واحد — يقيس `limit_req` لا المنصّة
docker compose --profile load run --rm k6 version
```

‏k6 ثنائيّةُ Go لا مكتبةٌ تُضَمّ، وغيابُها كان الحاجبَ `د‑3`. صارت خدمةَ Compose مثبَّتةَ الوسم ترى `deploy/load/` وحدَها، و`LOAD_BASE_URL` فيها `https://nginx` — و`localhost` هناك حلقةُ المولّد نفسِه فيُرفض صراحةً.

> ⭐ **الحاويةُ تطالب بـ32 عنواناً مصدريّاً (`LOAD_SRC_IPS`) لأنّ الحافّةَ تحدُّ على `$binary_remote_addr`** (`limit_req rate=20r/s burst=40`، و`limit_conn ws_conn 100` للمقابس). بعنوانٍ واحدٍ عُرض **300.1 طلب/ث** فقُبل **22.0** ورُدّ 429 على **92.7٪**؛ وبـ32 عنواناً: **7,539 طلباً بمعدّل 300/ث، صفرُ رفض**. ‏`LOAD_SRC_IPS=0` يُعيد السقفَ القديم، و**ثنائيّةُ المضيف عنوانٌ واحدٌ دائماً** (‏`run.sh` ينبّه). ولم يتغيّر في `deploy/nginx/` حرفٌ — `م‑8`. اقرأ `counters.aizzak_rate_limited_total` في الملفّ المؤرشَف **قبل** أيّ مئينٍ فيه. التفصيل في [`08-local-runbook §4.11`](design/08-local-runbook.md) و`docs/capacity-status.md` (`د‑8`).

### 35 · الحزمة الاختباريّة — `docker-compose.test.yml`

```bash
docker compose -f docker-compose.yml -f docker-compose.test.yml -f docker-compose.build.yml up -d
```

**الصيغة المعتمَدة، ولا بديل لها:** Compose يقرأ `docker-compose.yml` و`docker-compose.override.yml` تلقائيّاً ولا يقرأ هذا الاسم أبداً، فالملفّ **لا يُدمَج إلّا بطلبٍ صريح**. وهذا هو سبب وجوده: نشر منفذ التضمين من `docker-compose.yml` نفسه — بـ`"${HOST_PORT_EMBEDDING:-8080}:8080"` — طُرح و**رُفض** (‏[`release-blockers-plan.md`](release-blockers-plan.md) ن‑3) لأنّ متغيّراً اختياريّاً «يفتح المنفذ دائماً بمجرّد ضبطه في `.env` قد يُنسى مفعَّلاً»، والافتراضيّ `:-8080` أخطر إذ ينشر بلا متغيّرٍ أصلاً. هنا المنفذ **مغلقٌ بالبناء**: أمر النشر لا يسمّي الملفّ، فلا وجود لمفتاح `ports` بالنسبة إليه.

يفعل شيئين لا ثالث لهما:

| | الأثر |
|---|---|
| `embedding` | يُنشَر **`127.0.0.1:8080`** (‏`HOST_PORT_EMBEDDING` يغيّر منفذ المضيف). والبادئة ليست تجميلاً: بدونها يربط Docker كلّ الواجهات وتسبق قواعدُه جدارَ المضيف |
| `postgres` | يُركَّب [`deploy/postgres/testdb/`](../deploy/postgres/testdb/20-test-database.sh) على `/opt/aizzak/testdb` للقراءة فقط |

⚠️ **الرفع لا يُنشئ قاعدة `aizzak_test`.** التركيب **خارج** `/docker-entrypoint-initdb.d` عمداً، فلا شيء يشغّل السكربت تلقائيّاً؛ يُشغّله المشغّل بيده — الأمر **36** أدناه. وهذه هي القاعدة الثابتة للخطّة سارية: **لا قاعدة اختبارٍ في عنقود إنتاج**، وكلّ تزويدٍ اختباريٍّ يدخل من ملفّ تجاوزٍ صريحٍ أو رايةٍ مطفأةٍ افتراضاً — بوّابتان: أن يُسمّى الملفّ بـ`-f`، ثمّ أن يُكتب الأمر.

---

### 36 · تزويد قاعدة الاختبار — الأمر اليدويّ

```bash
docker compose -f docker-compose.yml -f docker-compose.test.yml -f docker-compose.build.yml up -d postgres
docker compose -f docker-compose.yml -f docker-compose.test.yml -f docker-compose.build.yml exec -T postgres sh /opt/aizzak/testdb/20-test-database.sh
```

**السطران كلاهما يحتاج `-f` الثانية**، لا الثاني وحده: بدونها لا وجود للتركيب أصلاً فلا وجود للسكربت.

يفعل ثلاثة أشياء: ينشئ `aizzak_test` **مملوكةً لـ`aizzak_owner`**، ويمنح `CONNECT` للأدوار الخمسة الأخرى، ويضبط مخطّط `public` داخلها (`REVOKE CREATE … FROM PUBLIC` ثمّ `GRANT CREATE, USAGE … TO aizzak_owner`). الحصيلة `nspacl` **مطابقةٌ حرفاً بحرف** لما في `aizzak`.

**مُعادُ التشغيل بأمان.** `CREATE DATABASE` لا `IF NOT EXISTS` لها ولا تقبل `DO $$…$$` (‏لا تجري داخل كتلة معاملة)، فالحارس هو `\gexec`: استعلامٌ يُرجع نصّ الـDDL ولا يُنفَّذ إلّا إن عاد بصفّ. عمليّاً: `CREATE DATABASE` تظهر في التشغيل الأوّل وتختفي فيما بعده، والخروج `0` في الجميع.

📌 **التزويد يعيش في الحجم `aizzak_postgres-data`، لا في الحاوية.** بعده يمكن هدم الحاوية وإعادة رفعها **بلا ملفّ التجاوز** والقاعدة باقية — فالملفّ لازمٌ للتزويد وحده لا للاستعمال. ولذلك هو أمرُ **مرّةٍ واحدةٍ لكلّ حجم**؛ ولا يعيده إلّا `down -v` (‏وهو ممنوعٌ لسببٍ آخر: حساب MinIO الاختباريّ في `aizzak_minio-data`).

✅ المحضن يقصد الآن هذا العنقود الحاوي افتراضياً على `127.0.0.1:15432`؛ وبعد تزويد القاعدة حمّل الاعتمادات الفعلية وشغّل الحارس الصارم:

```bash
set -a; . ./.env.test; set +a
REQUIRE_LIVE=1 pytest -rs
```

---

### 37 · قراءة الـGPU — `docker-compose.wsl-gpu.yml`

```bash
docker compose -f docker-compose.yml -f docker-compose.wsl-gpu.yml -f docker-compose.build.yml up -d app
```

**العطل الذي يعالجه:** صفحة System Monitor كانت تعرض `nvidia-smi is not available on this host`. الواجهة سليمة والخادم سليم — [`system_stats.py`](../src/app/infrastructure/monitoring/system_stats.py) يبحث عن `nvidia-smi` بـ`shutil.which` ويُبلِّغ غيابه بدل أن يدّعي «لا بطاقات». البطاقة كانت مرئيّةً في WSL (`NVIDIA GeForce RTX 4060 Laptop GPU`) وغير ممرَّرةٍ إلى الحاوية: `DeviceRequests = null`.

**ولماذا ملفُّ تجاوزٍ لا سطرٌ في `docker-compose.yml`؟** كلُّ ما فيه — `/dev/dxg` و`/usr/lib/wsl` — موجودٌ على مضيف WSL2 **وحده**. كتابته في الملفّ الأصل تجعل `up -d` يفشل فشلاً قاطعاً على مضيف اللينكس الذي يستهدفه [`deploy-server.md`](deploy-server.md) وعلى كلّ عدّاءٍ في CI. وهو النمط نفسه المعتمَد في **35** أعلاه: ملفٌّ لا يُدمَج إلّا بطلبٍ صريح، فلا وجود له عند المضيف الذي يكسره.

📌 **وعلى خادمٍ بالأداة** فالنظير العامّ هو `docker-compose.gpu.yml` (القسم «ز» أدناه): الحجز الصحيح `deploy.resources.reservations.devices` بدل تركيب مسارات WSL. **ولا يُركَّب الملفّان معاً**؛ وجهاز المالك يبقى على ملفّ WSL ما لم تُثبَّت الأداة عليه.

**ولماذا لا `gpus: all`؟** لأنّها تمرُّ عبر NVIDIA Container Toolkit، وهي كانت **غير مثبَّتة هنا** حين كُتب هذا الملفّ (`nvidia-ctk` غائب · `docker info` لا يذكر إلّا `runc`)، ثمّ ثبّت المالك NVIDIA Container Toolkit ‏`1.20.1` على هذا الجهاز في 2026‑10‑14، فهي مثبَّتةٌ اليوم و`docker info` يعرض `nvidia` إلى جانب `runc`. والملفّ يبقى على تصميمه لأنّه يصلح أيضاً لمضيفٍ بلا الأداة، وإضافةُ المفتاح على مثل ذلك المضيف تُفشل الحاوية بـ«could not select device driver». تثبيتها يحتاج `root` وإعادة تشغيل عفريت Docker؛ هذا الملفّ لا يحتاج أيّاً منهما ولا إعادة بناءٍ للصورة. والمقايضة صحيحةٌ لما نريده: الصفحة **تقرأ** البطاقة ولا تحسب عليها، والتركيبان أدناه يكفيان NVML — فيكفيان `nvidia-smi` — بلا منح الحاوية سياق CUDA لا شيفرة لديها تستعمله. فإن احتاجت خدمةٌ يوماً أن **تحسب** على البطاقة، فثبِّت العُدّة وامنح تلك الخدمة `gpus: all`؛ ولا يُوسَّع هذا الملفّ ليكون بديلاً عنها.

⚠️ **`/usr/lib/wsl` كاملاً لا `lib/` وحدها.** جُرِّب الاقتصار على `lib/` فأجاب `nvidia-smi` بـ«couldn't communicate with the NVIDIA driver / Driver Not Loaded»: ‏`libdxcore.so` يمدّ يده جانباً إلى `/usr/lib/wsl/drivers` نحو مخزن تعريف ويندوز.

📌 **و`nvidia-smi` يصل إلى `PATH` بتركيبِ ملفٍّ واحدٍ فوق `/usr/local/bin`**، لا بإعادة تعريف `PATH:` في ملفّ التجاوز: إعادة تعريفها كانت ستُعيد كتابة قيمة الصورة كاملةً بما فيها `/opt/venv/bin` الذي يضيفه [`Dockerfile`](../Dockerfile) — ويوم يتغيّر ذلك السطر يسقط الـvenv صامتاً ويصير `gunicorn` غير موجود: رفاهيةُ مراقبةٍ تُسقط الـAPI.

**القياس بعد التطبيق** (‏من داخل `aizzak-app-1`، بمسار الشيفرة نفسه لا بأمرٍ يدويّ):

```
gpu_error : None
gpu       : index=0 · NVIDIA GeForce RTX 4060 Laptop GPU · util 0% · mem 1.16/8.0 GB (14.5%) · 50°C · 4.64 W
```

⚠️ **الملفّ يُسمّى في كلّ `up` لاحق.** `docker compose up -d` مجرَّداً يعيد إنشاء `app` بلا التجاوز فتعود القراءة غائبة. لتثبيته لهذا المضيف وحده: `COMPOSE_FILE=docker-compose.yml:docker-compose.wsl-gpu.yml:docker-compose.build.yml` في `.env` (‏وهو مُتَجاهَلٌ في git — القاعدة الذهبيّة 7).

---

### 38–39 · الإصدار — `deploy/release/build-push.sh` و`release.yml`

```bash
git tag v2026.10.1 <sha-on-master> && git push origin v2026.10.1   # 39: الطريق المعتاد (CI)
deploy/release/build-push.sh 2026.10.1                               # 38: الطوارئ فقط
```

- **المستودع:** خاصٌّ واحد `anastawahia/aizzak` على Docker Hub، والصور تُميَّز ببادئة الوسم:

  | الصورة | البادئة | المرجع للإصدار `2026.10.1` |
  |---|---|---|
  | التطبيق | `app` | `anastawahia/aizzak:app-2026.10.1` |
  | التضمين على المعالج | `embedding` | `anastawahia/aizzak:embedding-2026.10.1` |
  | التضمين على الكرت | `embedding-cuda` | `anastawahia/aizzak:embedding-cuda-2026.10.1` |

  رقم الإصدار واحدٌ للصور الثلاث. لا `dev` ولا `latest`. (والإصدار `2026.10.1` المنشور يحمل `app` و`embedding` فقط؛ أوّل إصدارٍ بالثلاث هو `2026.10.2` فما بعده، لأنّ السكربت يرفض رقماً وسمُ إحدى صوره موجود.) المستودع يجب أن يُنشأ **خاصّاً** قبل أوّل رفع (وإلّا أنشأه Docker Hub عامّاً بإعداد الحساب الافتراضيّ، والسكربت يرفض الرفع إن وجده عامّاً).
- **على الخادم** يكتب `.env` الأوسمة من الرقم نفسه (وسطرا CUDA لخادم الكرت وحده، [القسم «ز»](#ز-الكرت-على-خادم)):

  ```
  APP_IMAGE_REPO=anastawahia/aizzak
  APP_IMAGE_TAG=app-<YYYY.M.N>
  EMBEDDING_IMAGE_REPO=anastawahia/aizzak
  EMBEDDING_IMAGE_TAG=embedding-<YYYY.M.N>
  EMBEDDING_CUDA_IMAGE_REPO=anastawahia/aizzak
  EMBEDDING_CUDA_IMAGE_TAG=embedding-cuda-<YYYY.M.N>
  ```

  وسمٌ بلا بادئة يفشل سحبه (`not found`)، ووسمٌ ببادئةٍ خاطئة يشغّل الصورة الخطأ.
- **شروط السكربت** (ورموز الخروج في رأسه): الشجرة نظيفة، و`HEAD` على `origin/master`، وCI أخضر لهذا الـcommit (يتخطّاه CI لأنّ `needs: quality` هو الفحص)، وbuildx بـ`linux/amd64`، والمستودع خاصّ، ولا وسم بهذا الرقم. يبني الصور **الثلاث** قبل أوّل رفع، فيفشل بناءُ صورة CUDA قبل أن يُرفع شيء (الرمز 8).
- **رفعٌ جزئيّ = إصدارٌ مهجور:** إن رُفعت صورةٌ وفشلت التالية، لا يُعاد الرقم ولا يُستكمل؛ أصدر الرقم التالي. السكربت يطبع ما رُفع.
- **بعد أيّ رفع، كلّ ردٍّ غير `404` يُهجر الإصدار:** يفحص السكربت خصوصيّة المستودع بعد كلّ رفع، ولا يقبل إلّا `404` بالضبط. `200` (عامّ) أو `429` أو `5xx` أو انتهاء المهلة ⇒ يخرج بالرمز 9 ويطبع ما رُفع، والإصدار مهجور: أصدر الرقم التالي. (ومسار `--digest-file` غير القابل للكتابة يُرفض بالرمز 2 قبل أيّ بناء.)
- **CI:** وسوم `v*` فقط. الأسرار `DOCKERHUB_USERNAME` و`DOCKERHUB_TOKEN` (يضعها الإنسان) في GitHub Environment اسمه `release` مقيَّدٍ بوسوم `v*`. مفتاح Docker Hub بصلاحيّة Read & Write بلا Delete.
- **أين البصمات:** سطر سجلّ الوظيفة، وملخّص الوظيفة، والـartifact `release-digests`. (قد يُخفي السجلّ اسم المساحة إن طابق قيمةَ `DOCKERHUB_USERNAME`؛ الـartifact غير مُخفى.)
- **مأزق الفروع القديمة** مع سطر `COMPOSE_FILE`: انظر الأمر 1.

---

## ز) الكرت على خادم

> **ما هذا القسم؟** المرحلة 2 من خطّة خادم الكرت ([`server-gpu-plan.md`](server-gpu-plan.md))، بالأوامر 40–43. ⚠️ **أوامر الكرت هنا بصيغة `COMPOSE_FILE=…` في `.env` لا بـ`-f`**: الـ`-f` الصريح يتجاهل `COMPOSE_FILE`، ولا يجوز تركيب ملفّ الكرت مع `docker-compose.build.yml` (انظر 41). ولا يخلط الملفّان على جهاز المالك: هو على ملفّ WSL (الأمر 37) ما لم تُثبَّت الأداة عليه.

### 40 · `deploy/gpu-preflight.sh [--smoke]`

```bash
deploy/gpu-preflight.sh            # فحوصٌ ثابتة، لا حاوية، بضع ثوانٍ
deploy/gpu-preflight.sh --smoke    # + حاوية كرتٍ واحدة تطبع اسم الكرت من داخلها
```

يفحص خمسة أشياء ويطبع سطراً لكلٍّ منها (وكلّ الكروت إن تعدّدت): تعريف NVIDIA (`nvidia-smi` على `PATH`)، وDocker، ووقت التشغيل `nvidia` في `docker info` (أي NVIDIA Container Toolkit مضبوطةً لـDocker)، وإصدار `nvidia-ctk` ≥ 1.17.8، وإصدار Compose ≥ 2.20.0 (بمقارنةٍ عدديّة). ومعها إصدار Docker Engine ≥ 26.0.0. **لا يثبّت شيئاً ولا يقرأ البيئة ولا يحتاج root.** رموز الخروج: **0** جاهز، و**2** استعمالٌ خاطئ، و**10** لا كرت صالح (والتشغيل على المعالج ممكن)، و**11** Docker غير صالح (أو Engine أقدم من 26.0.0)، و**12** الكرت موجود والأداة غير مضبوطة أو إصدارها أقدم من 1.17.8 أو `nvidia-ctk` غائب عن `PATH` (والنصيحة تُطبَع ولا تُنفَّذ)، و**13** Compose غائب أو قديم، و**14** فشلت حاوية `--smoke`. والجدول الكامل والأسبقيّة في [`deploy-server.md`](deploy-server.md).

- **على هذا الجهاز اليوم** الرمز **0**: الكرت والتعريف وCompose ووقت التشغيل `nvidia` كلّها سليمة، وكذلك `--smoke`، منذ أن ثبّت المالك NVIDIA Container Toolkit ‏`1.20.1` في 2026‑10‑14. وقبل ذلك التثبيت كان الرمز **12** (الأداة غير مثبّتة).
- **مضيفٌ بـCDI** قد لا يسجّل وقت التشغيل `nvidia` والكرت يعمل: نجاح `--smoke` يغلب غيابه، لكن فقط إن كان فحص `nvidia-ctk` سليماً. ومضيفٌ بلا `nvidia-ctk` على `PATH` (Docker Desktop مثلاً) يخرج بـ12 عمداً حتّى مع `--smoke`، لأنّ إصدار الأداة لا يُقرأ.

### 41 · `.env` الخادم — ملفّ الكرت وOllama داخل المكدّس

```
COMPOSE_FILE=docker-compose.yml:docker-compose.gpu.yml
COMPOSE_PROFILES=local-llm,monitoring
EMBEDDING_CUDA_IMAGE_REPO=anastawahia/aizzak
EMBEDDING_CUDA_IMAGE_TAG=embedding-cuda-<YYYY.M.N>
```

- **`docker-compose.gpu.yml`** يمسّ ثلاث خدماتٍ دائماً: `ollama` يحجز الكرت (مع `local-llm` فقط)، و`embedding` نسخةً **واحدة** من صورة CUDA بحدّ ذاكرةٍ ابتدائيّ `3g` وبـ`EMB_REQUIRE_CUDA=1`، و`app` يحجز القدرة `utility` وحدها لـ`nvidia-smi` في صفحة System Monitor. و`embedding-lb` أمامها دون تغيير. **ومع `monitoring` يمسّ اثنتين أخريين: يضيف `nvidia-gpu-exporter` (على شبكةٍ داخليّة `gpu-metrics` لا ترى بقيّة المكدّس) ويربط لـ`prometheus` ملفّ أهدافه وتلك الشبكة** (`deploy/prometheus/scrape-gpu.yml`): أرقام الكرت وتنبيهاه ولوحته.
- **`EMB_REQUIRE_CUDA=1`** يجعل الحاوية ترفض الإقلاع دون CUDA (أداةٌ ناقصة، أو تعريفٌ قديم، أو صورة معالجٍ تحمل اسم CUDA) بدل أن تعمل على المعالج بصمت. وهذا ما يحرس **الأمر الذي لا يستطيع Compose منعه**: ⚠️ **لا يُركَّب ملفّ الكرت مع `docker-compose.build.yml`** أبداً، فملفّ البناء يبني `embedding` من متطلّبات المعالج ويسمّي الناتج باسم CUDA. صورة CUDA مصدرها `build-push.sh` (الإصدار) أو الأمر 43.
- `.env` الخادم يحمل متغيّرات الصورتين (`EMBEDDING_IMAGE_*` للمعالج و`EMBEDDING_CUDA_IMAGE_*` للكرت) و**`COMPOSE_FILE` وحده يختار بينهما**: بلا ملفّ الكرت يعمل المكدّس نفسه على المعالج. والاسم المحلّيّ الافتراضيّ لصورة CUDA (`aizzak/embedding-cuda:dev`) غير اسم صورة المعالج، فخادمٌ نسي المتغيّرين يفشل في السحب ولا يشغّل torch المعالج.
- وأيّ `--profile X` في أمرٍ يحلّ محلّ `COMPOSE_PROFILES`: على الخادم اكتب `COMPOSE_PROFILES=local-llm,monitoring,X docker compose …`.
- **الخادم الصغير وحده يحذف `monitoring`**: يستردّ حصّتها ([`design/08-local-runbook.md`](design/08-local-runbook.md) §2‑ز)، **ولا تنبيهات بعدها**، فافحص `/health` من الخارج. وحكم الميزانيّة دونها: `deploy/resource-budget.sh --without-monitoring --size small`.
- ميزانيّة ذاكرة الكرت وما يسكنه: [`design/08-local-runbook.md`](design/08-local-runbook.md) §2‑ي.

### 42 · `docker compose run --rm ollama-pull`

```bash
docker compose run --rm ollama-pull
```

خدمةٌ لمرّةٍ واحدة تحت `local-llm`: تسحب **كلّ** نموذج Ollama يذكره `PROVIDER_ROUTING` (اليوم `gemma3:1b`) **ولا تعيد سحب موجود**، فالتشغيل الثاني لا يطلب شيئاً من السجلّ ويعمل والشبكة مقطوعة. لا شيء ينتظرها: محادثةٌ قبل السحب الأوّل تنتهي بـ502 ولا تحبس الإقلاع. رموز الخروج: **0** تمّ (ومنه «لا مسار يستعمل Ollama»)، و**2** `PROVIDER_ROUTING` غير صالح، و**3** Ollama لا يجيب، و**4** فشل سحبٌ (باسم النموذج). وتعمل **دائماً** على الخدمة داخل المكدّس لا على `OLLAMA_BASE_URL` المشترك.

### 43 · بناء صورة CUDA محلّيّاً (للإثبات وحده)

```bash
docker buildx build --platform linux/amd64 --load \
  --build-arg EMBEDDING_REQUIREMENTS=requirements-cuda.txt \
  -f services/embedding/Dockerfile -t aizzak/embedding-cuda:dev .
```

الوسيط الوحيد `EMBEDDING_REQUIREMENTS` يختار ملفّ المتطلّبات (`requirements-cuda.txt` بإصدارات `requirements.txt` نفسها وفهرس `cu124`)، وبدونه تُبنى صورة المعالج كما كانت. هذا الأمر لا يحتاج كرتاً: يبني الصورة ويُثبت `torch.version.cuda`، لكنّ التشغيل على الكرت يحتاج الأداة. الحجم المحلّيّ يُقاس في وثائق تسليم `gpu-compose`. **ولا يغني عن `build-push.sh`** في الإصدار: الصورة المرفوعة تحمل وسمها وبصمتها من السكربت.

---

## القواعد الذهبيّة السبع

1. **Vault دائمٌ الآن — `docker compose restart vault` لا يمحو شيئاً**، لكنّ حجم `vault-init` نصٌّ عاديّ: انسخه احتياطيّاً قبل أيّ اعتمادٍ حقيقيّ.
2. **`VAULT_TOKEN` الفارغ هو المُبدِّل** — والتوكن يفوز دائماً حين يوجد.
3. **`VAULT_SECRET_ID` يُحفظ في `.env`** (يكتبه `install.sh` على الخادم)؛ والصَّدَفة تفوز إن مُرِّر منها.
4. **حاويةٌ `healthy` ليست دليلاً على مسار بيانات** — الدليل في `deploy/smoke/`.
5. **`XACK` لا يحذف** — راقب `XLEN`.
6. **لا `alembic upgrade head`** — بل `python -m app.ops.provision`.
7. **`.env` مُتَجاهَلٌ في git.** أبقِه كذلك.

---

**للاستزادة:** [`quickstart.md`](quickstart.md) (المنافذ · جدول الأعطال · التحقّق اليدويّ من التدفّق الكامل) · [`design/08-local-runbook.md`](design/08-local-runbook.md) (المرجع المُلزِم) · [`deploy-server.md`](deploy-server.md).

</div>
