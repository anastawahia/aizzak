<div dir="rtl">

# سجلّ `G1`: ما تحمله العجلات داخل ثنائياتها (INC‑2 `PR‑C`)

**الحالة:** راجعه `security-reviewer` ([`security-review.md`](pr-c/security-review.md))، وصُحّح السطران ⚠️ 2 و3 بمراجعته. **قبله المالك في 2026‑12‑25 بالتوصيات (SRS D‑39):** السطور 1 و4 و5 و6 و7 مُقَرّة لحزمتيها، والسطران 2 و3 استثناء مؤقت ينتهي قبل أول نشر على خادم، والسطر 8 بلا قرار. **التاريخ:** 2026‑12‑25.

## الملخص للمالك

1. **صورة `ele-parse`:** فيها خمس حزم جديدة. تراخيصها **المعلنة** كلها مسموحة، و`scan.sh` ينتهي بـPASS. وما أقرّته D‑38 موجود كما وُصف. ووجدت فوقه مكوّناً واحداً (⚠️ 1).
2. **صورة `app` (OpenCV):** فيها مكوّنات لا يغطيها NFR‑LIC‑01 ولا D‑32 ولا D‑38. أخطرها اثنان: **Intel IPP** بترخيص مملوك (⚠️ 2)، و**OpenSSL 1.1.1w** المنتهي دعمه (⚠️ 3). وهي قائمة في الصورة من قبل هذا الـPR، ولم يُدخلها.
3. **خط CJK في PyMuPDF:** Droid Sans Fallback بترخيص Apache‑2.0، وهو مسموح. وعرضه سليم على عيّنة اصطناعية.
4. **الفحص الآلي لا يرى شيئاً من هذا.** `scan.sh` يقرأ الترخيص المعلن للحزمة فقط.

### القرارات (كما عُرضت على المالك)

| ⚠️ | المكوّن وموضعه | لماذا لا يغطيه القائم | توصيتي (القرار لك) |
|---|---|---|---|
| 1 | `libstdc++_nonshared.a` مربوطة ساكنةً داخل `onnxruntime` (`GPL-3.0-or-later WITH GCC-exception-3.1`) | D‑38 أقرّت هذا الترخيص لـ`numpy` وحدها، وأقرّت لـ`onnxruntime` ‏`curl` و`BSL-1.0` فقط | **إقرارها.** الاستثناء نفسه الذي أقررته، ويسمح بالتوزيع مع أي ترخيص |
| 2 | **Intel IPP ICV** داخل `cv2` في `app` (amd64 وحدها): ‏Intel Simplified Software License | مملوك: ثنائي فقط، ويمنع الهندسة العكسية. وNFR‑LIC‑07 يرفض المملوك المربوط داخل العملية، **وهو نافذ اليوم** (D‑24 أبقته سارياً) | **لا يُقرّ دائماً.** استثناء مؤقت مكتوب من متطلب نافذ، وموعده قبل أول نشر على خادم. والحلّ بناء OpenCV بـ`WITH_IPP=OFF` |
| 3 | **OpenSSL 1.1.1w** مربوطة ساكنةً في `libavformat` في `app` | ترخيص OpenSSL/SSLeay خارج القائمة، وفيه شرط إعلان يُعرف أنه لا يتوافق مع عائلة GPL، فيمسّه NFR‑LIC‑07 أيضاً. والإصدار انتهى دعمه في 2023‑09 | **استثناء مؤقت بالموعد نفسه.** لم تجد المراجعة الأمنية طريقاً إليه من مدخل غير موثوق (قراءة شيفرة، لا تتبّع): لا يعمل إلا حين يفتح `cv2.VideoCapture` عنواناً شبكياً، ولا شيء عندنا يفعل ذلك. وبناء OpenCV بـ`WITH_FFMPEG=OFF` يزيله ومعه السطر 4 |
| 4 | FFmpeg (`libavcodec` و`avformat` و`avutil` و`swscale` و`swresample`) في `app`: ‏`LGPL-2.1-or-later` | LGPL ليست في القائمة (أُقرّت لـ`pyphen` وحدها) | **إقرارها لهذه الحزمة.** مربوطة ديناميكياً ومتوافقة مع AGPL. ومعها التزام عند التوزيع: نص الترخيص، وإتاحة مصدرها |
| 5 | `libquadmath` في `app` (amd64 وحدها): ‏`LGPL-2.1-or-later` | كذلك | **إقرارها** مع الرابعة |
| 6 | `libgfortran` (`GPL-3.0 WITH GCC-exception`) وLAPACK (`BSD-3-Clause-Open-MPI`) داخل OpenCV | D‑38 لـ`onnxruntime` و`numpy` وحدهما | **إقرارها** على سابقة D‑38 |
| 7 | داخل OpenCV: ‏`libpng-2.0`، و`libtiff`، و`IJG` (libjpeg‑turbo)، وHarfBuzz، ورخصة براءات AOM | متساهلة وخارج القائمة. وD‑33 لـ`pypdfium2` وحدها | **إقرارها** لهذه الحزمة وحدها، على سابقة D‑33 |
| 8 | مذكورة في إشعارات `onnxruntime` ولم أجد لها أثراً في الثنائي: LLVM ‏(`NCSA`)، وPIL ‏(`HPND`)، ورخصة JSON (قسم RapidJSON) | خارج القائمة لو كانت فيه | **لا قرار الآن.** تُعاد المراجعة مع كل ترقية. ورخصة JSON، بنص الإشعار نفسه، لمجلد `bin/jsonchecker` وحده |

**توصية الدمج:** ⚠️ 1 هو وحده من صنع هذا الـPR. و2 إلى 7 تخصّ صورة `app` القائمة، وقد جعلت INC2‑Q‑3 (أ) قبولها جزءاً من `G1`.

## 1. العجلات

البصمات نزّلتها وحسبتها بنفسي من PyPI في 2026‑12‑24، وهي مطابقة لما في `requirements.txt`. و`vulnerabilities` في بيانات PyPI فارغة لكل منها.

| العجلة | الترخيص المعلن | بصمة linux/amd64 | بصمة linux/aarch64 | موضع نص الترخيص داخلها |
|---|---|---|---|---|
| `onnxruntime` 1.32.0 | MIT | `99e1074c4b2197accd5073052a465361be17b89c093b8ffb6e6bd8f986c52df8` | `e36c187006e7a7c8b8d6d57f1a209dd63f52430dca6c282b177718ad6b841054` | `onnxruntime/LICENSE`، و`onnxruntime/ThirdPartyNotices.txt`، و`onnxruntime/Privacy.md` |
| `numpy` 2.5.5 | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | `704d819265e5d1064d932968e9ee85fff2103ccc78c05b878c06943ba27b8507` | `a0750f2156d53446caca85663d0b65d67214e1664b9050454a731ea1418d176a` | `numpy-2.5.5.dist-info/licenses/` |
| `protobuf` 7.37.1 | BSD-3-Clause | `bd78ca54d30a0569dafd4230d20891906145c06a98343e83bf71b186fca81417` | `c494ba8431716cae99d878cf5c7bacb778e4037b0da3c9b060e93e799705801b` | `protobuf-7.37.1.dist-info/LICENSE` |
| `flatbuffers` 26.12.11 | Apache-2.0 | `d66fbef33012bcb895eed8254f91ced8c3d5ef4ed6019ae3fe96195edd53e6b3` | العجلة نفسها | `dist-info/licenses/LICENSE` |
| `packaging` 26.4 | Apache-2.0 OR BSD-2-Clause | `81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2` | العجلة نفسها | `dist-info/licenses/` |
| `opencv-python-headless` 5.1.0.95 (صورة `app`) | Apache-2.0 | `7d387d4a64abe0c737440d38b5a90822f9bbcc10c8ce06a35904d6ecf7a2fb30` | `11d9753e15b8b3c56e6aa765139f722ca19ff26016d43bc81035f5d122731a81` | `cv2/LICENSE.txt`، و`cv2/LICENSE-3RD-PARTY.txt` |
| `pymupdf` 1.28.2 | AGPL-3.0 أو تجاري (D‑01) | `397d6715c1f0df7548a92d0afd8ce370fc48fa47aeefac16be2bc04a16a8227f` | `3050a233dde1211efe89ada74e2add6238436434159f46097a1423aad2842545` | `dist-info/COPYING` |

- **`protobuf` و`flatbuffers` و`packaging`:** شيفرة صافية أو ثنائي صغير (`_upb`، وفيه `utf8_range` بترخيص MIT). لا شيء خارج القائمة.
- **فرق عن التصميم:** التصميم يذكر OpenCV ‏5.0.0.93 وNumPy ‏2.5.1 في صورة `app`. والصورة المحلية `aizzak/app:dev` و`build/supply-chain/runtime-freeze.txt` فيهما **5.1.0.95 و2.5.5**، فراجعت هذين.
- `camelot-py` (وحدة المعرفة) هو سبب وجود OpenCV في `app`.

## 2. `onnxruntime` 1.32.0

**طريقة القراءة:** ملف `ThirdPartyNotices.txt` واحد للمعماريتين (متطابق). ثم نصوص `libonnxruntime.so.1.32.0` (`strings`، و`readelf`) في المعماريتين. الثنائي منزوع الرموز، فوجود الأثر دليل، وغيابه ليس إثباتاً.

**يعتمد ديناميكياً على:** ‏`libstdc++` و`libgcc_s` و`libc` و`libm` و`libdl` و`librt` و`libpthread` من صورة الأساس. لا ملف `.libs` مرافق.

| المكوّن | الإصدار | الترخيص | الدليل | الموقف |
|---|---|---|---|---|
| `curl` (libcurl) | 8.23.0 | `curl` | نص `libcurl 8.23.0`، وقسم في الإشعارات | D‑38 |
| Boost (ومنه `mp11`) | لم يُحدد | `BSL-1.0` | رموز `boost::mp11`، وقسمان في الإشعارات | D‑38 |
| Mbed TLS | 3.6.5 | `Apache-2.0 OR GPL-2.0-or-later`، وMicrosoft تختار Apache‑2.0 | مسارات `vcpkg/.../v3.6.5` | NFR‑LIC‑01 |
| SQLite | 3.53.1 | ملكية عامة | نص `SQLite format 3` و`3.53.1` | D‑32 |
| zlib | لم يُحدد | `Zlib` | `Privacy.md` يذكره مربوطاً، ولم أجد نصه في الثنائي | D‑32 |
| Microsoft 1DS (`cpp_client_telemetry`) | لم يُحدد | Apache-2.0 | رموز `Microsoft::Applications`، وعنوان الإرسال | NFR‑LIC‑01 (انظر §6) |
| ONNX | 1.23.2 | Apache-2.0 | مسار vcpkg | NFR‑LIC‑01 |
| protobuf | 33.6 | BSD-3-Clause | مسار vcpkg | NFR‑LIC‑01 |
| abseil | 20250814.0 | Apache-2.0 | مسار vcpkg | NFR‑LIC‑01 |
| RE2 | التزام `86bb745f55` | BSD-3-Clause | مسار vcpkg | NFR‑LIC‑01 |
| Eigen | لم يُحدد | MPL-2.0 | رموز، وقسم في الإشعارات | NFR‑LIC‑01 |
| `nlohmann/json`، وGSL، وSafeInt، وMLAS | لم يُحدد | MIT | رموز | NFR‑LIC‑01 |
| FlatBuffers | لم يُحدد | Apache-2.0 | رموز | NFR‑LIC‑01 |
| `pytorch/cpuinfo` | لم يُحدد | BSD-2-Clause | رموز | NFR‑LIC‑01 |
| KleidiAI | لم يُحدد | Apache-2.0 | رموز | NFR‑LIC‑01 |
| pybind11 (في وحدة بايثون) | لم يُحدد | BSD-3-Clause | قسم في الإشعارات | NFR‑LIC‑01 |
| **`libstdc++_nonshared.a`** | من GCC toolset (‏`.comment`: ‏14.2.1 و8.5.0) | `GPL-3.0-or-later WITH GCC-exception-3.1` | `Privacy.md`، قسم «Disabling Telemetry»: يذكرها مربوطة ضمناً | ⚠️ 1 |

**ما في الإشعارات ولم أجد له أثراً:** ‏ggml، وTensorFlow، وCaffe، وCNTK، وgoogletest، وbenchmark، وglog، وOpenSSL، وRapidJSON (ومعه رخصة JSON)، وLLVM، وPIL، وOpenMPI، وopenucx، وmpi4py، وTriton، وcutlass، وDawn، وcoremltools، وemsdk، وXNNPACK (‏BSD)، و`intel/dnnl` (‏Apache‑2.0)، وxbyak (‏BSD)، وغيرها. أغلبها لنسخ GPU أو منصات أخرى أو لأدوات البناء. انظر ⚠️ 8.

**ثلاثة نماذج مثال داخل العجلة:** ‏`onnxruntime/datasets/` فيه `logreg_iris.onnx` و`mul_1.onnx` و`sigmoid.onnx`. هي أمثلة صغيرة من Microsoft ضمن ترخيص العجلة (MIT)، لا نماذج قراءة، ولا يفتحها شيء في الخدمة. فهي تدخل الصورة، ولم أحذفها.

**Intel MKL** (ذكره DEC‑07): لا رمز `mkl_` في الثنائي، ولا قسم له في الإشعارات.

## 3. `numpy` 2.5.5 (في `ele-parse` وفي `app`)

المصدر: `numpy-2.5.5.dist-info/licenses/LICENSE.txt` (متطابق في المعماريتين) وملفاته الفرعية، و`numpy.libs/`.

| المكوّن | الترخيص | الدليل | الموقف |
|---|---|---|---|
| OpenBLAS ‏0.3.34 (`libscipy_openblas64_*.so`) | BSD-3-Clause | `LICENSE.txt` واسم الملف ونصه | NFR‑LIC‑01 |
| LAPACK داخل OpenBLAS | `BSD-3-Clause-Open-MPI` | `LICENSE.txt` | D‑38 |
| `libgfortran` (ساكنة) | `GPL-3.0-or-later WITH GCC-exception-3.1` | `LICENSE.txt` | D‑38 |
| Highway | Apache-2.0 أو BSD-3-Clause | ملف ترخيصه | NFR‑LIC‑01 |
| libdivide | `Zlib` | ملف ترخيصه | D‑32 |
| `pythoncapi-compat` | `0BSD` | ملف ترخيصه | D‑32 |
| splitmix64 | ملكية عامة / `CC0` | ملف ترخيصه | D‑32 |
| dragon4، وSFC64، وPCG64 | MIT | ملفات تراخيصها | NFR‑LIC‑01 |
| x86-simd-sort، وSVML، وpocketfft، وlapack_lite، وPhilox، وMT19937، وdistributions، و`numpy.ma` | BSD (ومع بعضها MIT) | ملفات تراخيصها | NFR‑LIC‑01 |

لا شيء في `numpy` خارج ما تغطيه D‑32 وD‑38. **ولا `libquadmath` فيها.** وصيغة D‑38 في NFR‑LIC‑01 بالحزمة لا بالصورة، ففهمي أنها تشمل `numpy` في `app` أيضاً. وإن قصدت `ele-parse` وحدها فأضفها إلى قرار ⚠️ 6.

## 4. `opencv-python-headless` 5.1.0.95 في صورة `app`

المصدر: `cv2/LICENSE-3RD-PARTY.txt`، وأسماء `opencv_python_headless.libs/`، و`readelf`، ونصوص الثنائيات في المعماريتين، و`cv2.getBuildInformation()` من `aizzak/app:dev` (amd64).

| المكوّن | الإصدار | الترخيص | الدليل | الموقف |
|---|---|---|---|---|
| FFmpeg (`avcodec` و`avformat` و`avutil` و`swscale` و`swresample`) | `avcodec` ‏63.1.102 | `LGPL-2.1-or-later` (بُني بلا `--enable-gpl` ولا `nonfree`) | أسماء `.so`، ونص الترخيص في الثنائي | ⚠️ 4 |
| OpenSSL (داخل `libavformat`) | **1.1.1w** | OpenSSL وSSLeay | نص `OpenSSL 1.1.1w  11 Sep 2023`، و`--enable-openssl` | ⚠️ 3 |
| Intel IPP ICV (داخل `cv2.abi3.so`، ولا أثر له في مكتبات FFmpeg) | 2026.1.0 بحسب البناء، والإشعار يذكر 2021 Update 10 | Intel Simplified Software License | `getBuildInformation` وقسم في الإشعارات. **amd64 وحدها** | ⚠️ 2 |
| `libquadmath` | لم يُحدد | `LGPL-2.1-or-later` | اسم `.so`. **amd64 وحدها** | ⚠️ 5 |
| `libgfortran` | لم يُحدد | `GPL-3.0 WITH GCC-exception-3.1` | اسم `.so` | ⚠️ 6 |
| OpenBLAS ‏0.3.15 ومعه LAPACK | 0.3.15 | BSD-3-Clause؛ و`BSD-3-Clause-Open-MPI` للـLAPACK | اسم `.so` ونصه | ⚠️ 6 (للـLAPACK) |
| libpng | 1.6.59 | `libpng-2.0` | اسم `.so` وقسم | ⚠️ 7 |
| libjpeg‑turbo | 3.1.2 | `IJG AND BSD-3-Clause AND Zlib` | البناء وقسم | ⚠️ 7 (لـ`IJG`) |
| libtiff | 4.7.2 | `libtiff` | البناء وقسم | ⚠️ 7 |
| HarfBuzz | 14.2.1 | Old MIT | البناء وحده. **لا قسم له في ملف الإشعارات** | ⚠️ 7 |
| libaom | 3.15.3 (بحسب اسم `.so`) | BSD-2-Clause، ومعها رخصة براءات AOM | اسم `.so` وقسم | ⚠️ 7 |
| libvpx، وdav1d، وlibavif، وlibwebp، وOpenJPEG، وlibspng، وQUIRC، وKAZE | libvpx ‏1.15.2، وlibavif ‏1.4.2 | BSD أو ISC | أسماء `.so` وأقسام | NFR‑LIC‑01 |
| ITT (`ittnotify`) | 3.25.4 | BSD-3-Clause أو GPL-2.0 (يُختار BSD) | البناء | NFR‑LIC‑01 |
| protobuf، وflatbuffers، وMLAS | 3.19.1، و25.9.23 | BSD-3-Clause، وApache-2.0، وMIT | البناء | NFR‑LIC‑01 |
| bzip2، وFreeType، وopencore-amr | — | `bzip2-1.0.6`، و`FTL`، وApache-2.0 | مذكورة في الإشعارات، **ولم أجد لها أثراً** | تُعاد المراجعة مع الترقية |

- `libz` لا تأتي مع العجلة: تُؤخذ من صورة الأساس.
- تعليق `pyproject.toml` يقول إن OpenCV «Apache-2.0، فلا سؤال ترخيص». هذا صحيح للشيفرة المعلنة لا للثنائي. لم أعدّله.

## 5. خط CJK الاحتياطي في PyMuPDF (`INC2‑F‑4`، ADR‑24)

- **الخط:** `Droid Sans Fallback Regular` (‏3,556,308 بايت)، وهو ما يعطيه PyMuPDF لـ`china-s` و`china-t` و`japan` و`korea`.
- **الترخيص:** Apache-2.0، مسموح. جدول `name` داخل الخط لا يحمل ترخيصاً ولا حقوقاً، وعجلة PyMuPDF لا تحمل له إشعاراً. فقرأته من المصدر: ملف الخط المستخرج من العجلة **مطابق بايتاً** (`ee38813ea00c3e32add4268fff7fff9e39417b4913cb13be2415164a47807cc2`) لـ`resources/fonts/droid/DroidSansFallback.ttf` في مستودع MuPDF (الوسم 1.28.0)، ومعه `NOTICE`: ‏`Copyright (c) 2005-2008, The Android Open Source Project`، وApache 2.0.
- **كفاية العرض:** صيّرت عيّنة اصطناعية بالصينية المبسطة والتقليدية واليابانية (ومنها الكانا) والكورية، فظهرت كل الحروف مقروءة ولا مربعات فارغة. ملاحظتان: أشكال الحروف المشتركة صينية لا يابانية، واللاتيني المكتوب بهذا الخط يخرج متباعداً. **لم أختبر رسومات حقيقية**، والحكم البصري (`M‑29`) لك.
- **توصيتي:** لا يُضاف Noto. ويبقى على الصورة التزام Apache‑2.0 (نص الترخيص والإشعار)، والعجلة لا تحمله لهذا الخط. أقترح إضافته إلى ملف إشعارات عند أول إصدار يُوزَّع.
- **ملاحظة:** في ثنائي MuPDF خطوط أخرى (Noto وCharis SIL بـOFL‑1.1، وNimbus)، ومكتبات مبنية فيه. لم أراجعها: ليست في نطاق هذا السجل، وPyMuPDF قائمة من قبل.

## 6. قياس الاستعمال (telemetry)

- **الواقع:** `onnxruntime/Privacy.md`: البناء الرسمي على Linux يرسل عبر 1DS، **والإرسال مفعّل افتراضياً**. وفي الثنائي العنوان `https://mobile.events.data.microsoft.com/`.
- **التعطيل:** `ORT_DISABLE_TELEMETRY=1` في بيئة الابن (`sandbox.child_env`)، قبل استيراد ONNX Runtime. والملف نفسه يقول إنه يمنع إنشاء المرسِل والأحداث ومعرّف الجهاز طوال العملية. ونص المتغير موجود في الثنائي. وبعد الاستيراد `disable_telemetry_events()` (`recognize.py`).
- **حاجزان آخران:** الابن مقفل (لا مقبس)، وشبكة `ele-parse` ‏`internal` بلا طريق للخارج.
- **لم أراقب الشبكة** لإثبات أنه لا يحاول الإرسال. الحاجزان يمنعان وصوله.
- **صورة `app`:** لا `onnxruntime` فيها.

## 7. الفحص الآلي والتزامات التوزيع

- `deploy/supply-chain/scan.sh` (‏2026‑12‑25): **PASS** للبيئتين، بلا مخالفة ترخيص ولا ثغرة جديدة في `ele-parse`. و`license-policy.toml` لم يتغير.
- ملفات التراخيص في §1 تبقى داخل الصورة مع كل حزمة (`site-packages`). ولا يُحذف منها شيء في `Dockerfile`.
- عند توزيع صورة `app`: مكوّنات LGPL (‏⚠️ 4 و5) تقتضي نص الترخيص وإتاحة المصدر المطابق. وNFR‑LIC‑06 (عرض الشيفرة) معلّق بـD‑24.

## 8. ما لم أستطع تحديده

- إصدارات Boost وEigen وzlib وcpuinfo وKleidiAI وغيرها المكتوب بجانبها «لم يُحدد».
- هل في `onnxruntime` مكوّن لم يترك نصاً في الثنائي. القراءة بالنصوص لا تثبت الغياب.
- هل `libstdc++_nonshared` في `numpy` وOpenCV أيضاً. عُدّة البناء (manylinux) نفسها، فالأرجح نعم، ولم أثبته. ويشمله قرارا ⚠️ 1 و6 إن أقررتهما.
- حزم صورة الأساس (Debian) خارج هذا السجل وخارج `scan.sh` (`INC1‑Q‑3`).
- `aarch64`: قرأت عجلاته، ولم أشغّل شيئاً عليه.

</div>
