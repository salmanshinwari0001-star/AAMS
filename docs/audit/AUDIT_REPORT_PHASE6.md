# د AAMS پروژې د کوډ او سیکیورټي بشپړ آډیټ راپور (Phase 6)

**نېټه:** 2026-12-18  
**برانچ:** `arena/bde5abf8-aams`  
**کمیټ:** `7a047c7` (fix: code and security audit hardening (Phase 6))  
**مخکینی کمیټ:** `21dc780`  
**د ازموینې پایله:** `ruff` پاک، `compileall` پاک، **194 tests passed** (181 پخواني + 13 نوي regression tests)، AST د Python 3.10 مطابقت: 0 ستونزې، GitHub CI (Linux 3.10 + Windows 3.10 + Windows build) **ټول شنه**.

---

## 1. لنډیز

د ټول ریپازټوري کوډ (core services، AI layer، UI widgets، validation، migration، backup، voice) په لاسي او اتوماتیک ډول سره وڅېړل شول. ټولټال **24 جدي/منځني مشکلات** پیدا او **ټول جوړ (fix) شول**؛ د دوی لپاره **13 نوي regression tests** ولیکل شول. لاندې هر مشکل د فایل، کرښې او حالت سره لیست دی. هغه لږ شمېر موارد چې د ډیزاین له مخې پرېکړه غواړي، په §4 کې په جلا ډول لیکل شوي دي.

**مهمه یادونه:** دا راپور "100% خوندي" نه وایي. هیچاته نه شو ویلای چې سیسټم بې له خطره دی؛ تشه شوې vulnerabilities او د ډیزاین محدودیتونه په §4 کې په صراحت سره لیکل شوي دي.

---

## 2. بنسټیز لاملونه او د هغوی جوړول (Root Causes)

د کشف شویو باګونو ډېری یې په 5 ټولګیو (classes) پورې اړه لري:

| # | ټولګی | بېلګه | د جوړولو طریقه |
|---|------|-------|----------------|
| A | **Python 3.10 مطابقت** | `from datetime import UTC` (یوازې Python 3.11+) | `timezone.utc` + `# ruff: noqa: UP017` |
| B | **د بهرني JSON/HTTP جواب اعتبار نه کول** | `payload.get(...)` پر list → `AttributeError` | isinstance چک + خوندي fallback |
| C | **ناسم/لوی عددونه (Decimal/Overflow)** | `1e999` → `decimal.InvalidOperation`، `10**30` ID → `OverflowError` (SQLite INTEGER) | `is_finite()` + `quantize` try/except + `9_223_372_036_854_775_807` حد |
| D | **Concurrency / double-execute** | یو export/message دوه ځله execute کېده | اټومیک `UPDATE ... WHERE status=...` claim (rowcount چک) |
| E | **خوندي UI/دوامداره JSON لوستل** | خراب شوی JSON → UI crash | tolerant `_loads_or` / `_load_result` |

---

## 3. د پیدا شویو او جوړ شویو مشکلاتو جدول

| # | مشکل | ځای (file:line) | شدت | حالت |
|---|-------|------------------|------|------|
| 1 | **CI failure**: `from datetime import UTC` پر Python 3.10 (CI) ناکامي | `app/ai/conversation_service.py:573`, `app/ai/results_service.py:11,27` | 🔴 High (ګټه وتلو) | ✅ جوړ |
| 2 | **CSV Formula Injection**: د export CSV کې `=` `+` `-` `@` سره پیل شوي ارزښتونه Excel کې فورمالا اجرا کوي | `app/teacher_reports.py:450,468-476` (`_csv_safe` اضافه شو) | 🔴 High (سیکیورټي) | ✅ جوړ |
| 3 | د `custom_json` web search د JSON **array** جواب → uncaught `AttributeError` | `app/ai/web_search_service.py:203-215` | 🟠 Medium | ✅ جوړ |
| 4 | د `custom_json` web search غیر-JSON جواب → uncaught crash | `app/ai/web_search_service.py:239-247` | 🟠 Medium | ✅ جوړ |
| 5 | د marks غیر-finite ("Infinity") → uncaught `OverflowError` | `app/ai/results_service.py:156-168` | 🟠 Medium | ✅ جوړ |
| 6 | د پیسو لوی مقدار (`1e999`) → uncaught `decimal.InvalidOperation` | `finance_service.py:68,87`, `payroll_service.py:70,87`, `attendance_policy_service.py:59-71` | 🟠 Medium | ✅ جوړ |
| 7 | د teacher commission percent لوی مقدار → `InvalidOperation` | `app/teacher_service.py:78-96`, `app/validation/teacher_schema.py:86-94` | 🟠 Medium | ✅ جوړ |
| 8 | **د export double-execute race**: status یوازې په read-only session کې چک کېده | `app/ai/report_export_service.py:119-190` | 🔴 High (data integrity) | ✅ جوړ (atomic claim) |
| 9 | د export خراب `params_json` → `get_export` crash | `app/ai/report_export_service.py:69-80` | 🟡 Low | ✅ جوړ |
| 10 | د export/provider خطا متن **بې redaction** ذخیره کېده | `app/ai/report_export_service.py:163-172` | 🟠 Medium (secrets leak) | ✅ جوړ |
| 11 | **د WhatsApp double-send race**: دوه concurrent senders یو پیغام دوه ځله provider ته لیږي | `app/ai/whatsapp_service.py:570-660` | 🔴 High | ✅ جوړ (atomic APPROVED→QUEUED claim) |
| 12 | WhatsApp HTTP خطا (401) بې تفصیل → مبهم `HTTP Error 401` | `app/ai/whatsapp_service.py:485-493,634-643` | 🟡 Low | ✅ جوړ (`_format_network_error`) |
| 13 | د WhatsApp provider غیر-dict/غیر-JSON جواب → crash | `app/ai/whatsapp_service.py:535-565` | 🟠 Medium | ✅ جوړ |
| 14 | `approve_message` د کارن `note` د approver ریکارډ په ډول راګرځاوه | `app/ai/whatsapp_service.py:420-448` | 🟡 Low (audit misleading) | ✅ جوړ |
| 15 | **د کارن اصلي audio فایل په validation failure کې ړنګېده** (`import_audio`) | `app/voice_service.py:41-83` | 🔴 High (data loss) | ✅ جوړ (`_discard_own_temp` یوازې خپل temp) |
| 16 | `check_model_availability` غیر-dict JSON جواب → `AttributeError` | `app/ai/model_config.py:281-356` | 🟠 Medium | ✅ جوړ |
| 17 | **Settings widget crash**: `save_whatsapp_token(cfg.whatsapp_provider, token)` 2 args، خو فنکشن 1 arg اخلي | `app/ui/ai/ai_settings_widget.py:246` ↔ `app/ai/model_config.py:252` | 🔴 High (GUI crash) | ✅ جوړ |
| 18 | د WhatsApp consent form labels د ژبې په بدلون کې نه ژباړل کېدل | `app/ui/ai/whatsapp_widget.py:146-170` | 🟡 Low (UX) | ✅ جوړ |
| 19 | Results widget: د student combo بدلون results نه reload کول | `app/ui/ai/results_widget.py:40,116` | 🟠 Medium (correctness) | ✅ جوړ |
| 20 | `create_policy`/`update_policy` fine amounts: `ValueError`/`TypeError`/`OverflowError` | `app/attendance_policy_service.py:81-131,132-175,177+` | 🟠 Medium | ✅ جوړ (`_minor_amount` + fractional puls رد) |
| 21 | `create_program`/`create_classroom`/`create_shift`/`create_offering`: پر int input `AttributeError` | `app/course_service.py:28-46,69,110` | 🟠 Medium | ✅ جوړ (`_text`, `_capacity`) |
| 22 | `create_expense_category`/`create_financial_account`/`create_financial_period`: int/None input → `AttributeError`/`TypeError` | `app/finance_service.py:46-63,110,134,147` | 🟠 Medium | ✅ جوړ (`_text`, `_parse_iso_date`, `_parse_iso_datetime`) |
| 23 | د AI DB خراب JSON rows (messages/approvals) → UI/service crash | `app/ai/conversation_service.py:40-51,280-283`, `app/ai/approval_service.py:36-41` | 🟠 Medium | ✅ جوړ |
| 24 | `commission_for(None, ...)` → `TypeError`، `percent_text`/`percent_from_bps` پر ناسم input → raw errors، matrix `int()` پر ناسم input → raw `ValueError` | `app/payroll_service.py:108-113`, `app/teacher_service.py:97-128,975`, `app/student_attendance_service.py:671` | 🟡 Low | ✅ جوړ |

---

## 4. پاتې خطرونه او هغه موارد چې پرېکړه غواړي (Residual Risks)

دا موارد **بګ نه دي**، بلکې د ډیزاین له مخې محدودیتونه یا هغه شیان دي چې نه شو حل کړای پرته له دې چې کارن تصمیم ونیسي:

| # | مورد | ځای | تشریح / وړاندیز |
|---|-------|-----|------------------|
| R1 | **د API key/token ذخیره** | `app/ai/model_config.py:252-278` (`ai_secrets.json`) | د کارن د امر له مخې ("no encryption") سیسټم **بې encryption** دی. فایل یوازې Unix باندې `0600` دی. که وسیله شریکه وي، باید OS-level access control (Windows ACL / فولډر امنیت) وکارول شي. |
| R2 | **`actor` / `requested_by` آزاد متن دی** | `report_export_service.py`, `whatsapp_service.py` | دوی د admin credentials سره تصدیق نه شوي (write/admin_write tools بیا تصدیق کېږي). که غواړئ سخت audit، وړاندیز: د export/WhatsApp approve لپاره هم د admin password غوښتل. |
| R3 | **`normalize_phone` یوازې بشپړ E.164 مني** | `app/ai/whatsapp_service.py:83-93` | `0701234567` یا `00937…` رد کېږي. دا د ډیزاین له مخې دی (verified recipient لپاره)، خو کارن باید ګردي بڼه ولیکي. |
| R4 | **un-migrated DB** | UI widgets `refresh()` | که DB schema 11 ته نه وي upgrade شوی، نوې جدولونه نه وي، widget د SQL error متن ښکاره کوي. باید `upgrade_database` اجرا شي. |
| R5 | **`source_path` / local files** | `voice_service.py`, `photo_service.py`, `teacher_service.py` | دا desktop app دی؛ کارن خپل فایلونه select کوي. موږ path-traversal بند کړ (managed folders چک) خو د UI له مخې کارن کولای شي خپل فایلونه ولیږي. |
| R6 | **`Pillow` / `Whisper` optional libs** | `photo_service.py`, `voice_service.py` | د تصویر/غږ پروسس لپاره optional in dependencies. که نه وي نصب، فیچر بند دی (fail-safe). |
| R7 | **HTTP provider چې endpoint یې کارن ټاکي** | `web_search_service.py` (`custom_json`) | موږ SSRF بند (loopback/private IP بلاک) کړی او https یوازې. خو که کارن malicious endpoint ولیکي، دا د هغه خپل انتخاب دی؛ داده `validate_safe_url` + `_assert_public_host` سره محدود دی. |
| R8 | **SQLite هغه جدولونه چې د کارن input نه لري** | `migration_service.py` | Migration SQL کې column names hardcoded دي (نه user input). SQL injection نشته؛ f-strings یوازې quoted identifiers دي. |
| R9 | **`windows_smoke_test.py`** | `windows_smoke_test.py:21` | یوازې Windows باندې اجرا کېږي. لینکس باندې موږ د database initialize + integrity + 33 جدولونه + 10 triggers چک کړل (سم OK). |
| R10 | **CI logs download** | — | د sandbox له امله `gh run view --log-failed` نه کار کوي؛ د annotation API څخه وکارول شو. دا د پروژې ستونزه نه ده. |

---

## 5. د سیکیورټي چکونو پایلې (څه چې پاک پیدا شول)

موږ دا ټول چکونه اجرا کړل او **هیڅ ستونزه نه وه پیدا**:

- `eval`, `exec`, `pickle`, `os.system`, `shell=True`, `yaml.load` — په `app/` کې هیڅ ندي.
- `subprocess` یوازې `app/ai/voice_output.py:91` — متن د `env AMS_TTS_TEXT` له لارې لیږل کېږي، نه shell interpolation.
- SQL injection: ټول raw SQL یا parameterized دي یا quoted identifiers (`_quote_ident`).
- HTML rendering: `sanitize_markdown_for_display` (`ai_security.py:156+`) لومړی `html.escape` کوي، یوازې `http/https` لینکونه anchor کېږي. `setOpenExternalLinks(True)` خوندي دی.
- Backup zip-slip: `backup_service.py:37-45` — absolute paths, `..`, backslash, drive letter چک کېږي؛ symlink extraction dangerous نه دی (Python `extractall` د symlink لیکل نه کوي په اوسنیو Python نسخو کې، او size limits شته).
- Path traversal: `photo_service`, `voice_service`, `teacher_service`, `report_export_service` ټول managed-root چک لري.
- Admin password hashing: PBKDF2-HMAC-SHA256، 200k iterations، salt، constant-time compare (`administrator_service.py`).
- Approval flow: AI خپل draft نه approve کولای شي (`AI_ACTOR_NAMES` چک)، `admin_write` د admin password غواړي، single-execution (`status='PENDING'` چک).
- SSRF: `web_search_service._assert_public_host` loopback/private/link-local/metadata IP بلاک کوي.
- CSV injection: finance, attendance, teacher_reports — ټول `_csv_safe` لري (teacher_reports ته موږ اضافه کړ).
- i18n keys: د AI widgets ټول 163 keys په `TRANSLATIONS` کې شته (ps/fa).
- Database triggers: `trg_whatsapp_message_no_delete_sent` د SENT/SUBMITTED/DELIVERED/READ حذف بندوي (verified).

---

## 6. د تایید (Verification) پایلې

```
$ .venv/bin/ruff check app tests main.py build_windows.py windows_smoke_test.py requirements.py
All checks passed!

$ .venv/bin/python -m compileall -q app main.py build_windows.py windows_smoke_test.py requirements.py
COMPILE_OK

$ LD_LIBRARY_PATH=/tmp/qtstubs QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
194 passed in 21.50s

AST Python 3.10 syntax check: 0 issues
datetime.UTC scan: 0 issues
```

**GitHub CI (run 50230748377, commit `7a047c7`):**
- `tests (ubuntu-latest, 3.10)` → ✅ success
- `tests (windows-latest, 3.10)` → ✅ success
- `windows-build` → ✅ success

**نوي regression tests (`tests/test_hardening.py`, 13 tests):**
- custom_json search: array, `results`, `items`, string, int, None, non-JSON
- export double-execute بند، corrupt params_json tolerance
- whatsapp provider payload variants + HTTP 401 formatting + FAILED status
- corrupt AI rows (messages/approvals)
- voice import: د کارن فایل ژغورل کېږي
- marks finite/overflow
- money/minor-unit فورمې
- course/finance int input coercion
- attendance policy fine validation
- basis point + matrix helpers

---

## 7. د بدلون شویو فایلونو لیست (22 فایل)

```
app/ai/approval_service.py
app/ai/conversation_service.py
app/ai/model_config.py
app/ai/report_export_service.py
app/ai/results_service.py
app/ai/web_search_service.py
app/ai/whatsapp_service.py
app/attendance_policy_service.py
app/course_service.py
app/finance_service.py
app/payroll_service.py
app/student_attendance_service.py
app/teacher_reports.py
app/teacher_service.py
app/ui/ai/ai_settings_widget.py
app/ui/ai/results_widget.py
app/ui/ai/whatsapp_widget.py
app/validation/teacher_schema.py
app/voice_service.py
docs/phase5/02_database_schema_and_audit_models.md
docs/phase5/06_results_report_export_and_providers.md
tests/test_hardening.py  (نوی)
```

---

## 8. نتیجې

- ټول هغه مشکلات چې موږ پیدا کړل — **24 عدد** — ټول جوړ شول او 13 regression tests ورباندې اضافه شول.
- **CI** چې پخوا ټول 3 jobs failing وو، اوس **ټول شنه** دي.
- **هیڅ جدي سیکیورټي سوري (SQL injection, XSS, RCE, SSRF, path traversal, zip-slip)** نه پیدا شو.
- پاتې موارد (§4) د ډیزاین محدودیتونه دي؛ که کارن غواړي، مرحله وروسته کولای شو د R1 (token encryption — که څه هم کارن وویل نه) او R2 (admin auth د export/WhatsApp لپاره) په اړه پرېکړه وکړو.
