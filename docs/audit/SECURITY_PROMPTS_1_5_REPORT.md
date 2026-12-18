# د AAMS د سیکیورټي پنځو پړاوونو (Prompt 1–5) د بشپړتیا راپور

**نېټه:** 2026-12-18  
**برانچ:** `arena/bde5abf8-aams`  
**بنسټ:** `51121f4` (main)  
**وړاندې کمیټونه:** `c9ac7d8` (Prompt 1) → `62c6f45` (Prompt 2) → `fcd19ac` (Prompt 3) → `a1bccdc` (Prompt 4) → `de9f3f8` (Prompt 5)  
**د بشپړې ازموینې پایله:** **297 passed** (هره برخه مستقل regression tests لري)، `ruff` پاک، `compileall` پاک، او د `--require-hashes` لخوا په پاکه (fresh) venv کې نصب او بیا ټول 297 tests تایید شول.

> **یادونه د برانچ په اړه:** د دې ناستې برانچ `arena/bde5abf8-aams` ده. د Prompt لارښوونې د `security/*` برانچونو او `arena/c46383ea-aamn` موخې نومولي، مګر دلته هغوی ته push نه کیږي. ټول کارونه همدا برانچ ته کمیټ او push شوي دي. هېڅ Pull Request نه دی merge شوی.

---

## 1. لنډیز

| Prompt | موخه | کمیټ | نوي tests | پایله |
|---|---|---|---|---|
| 1 | د مالي دورې (financial period) بندښت د اصلي مالي نېټې پر بنسټ ساتنه | `c9ac7d8` | 9 | ✅ بشپړ |
| 2 | خوندي، مرحله‌ای (staged)، ژورنال‌لرونکی او بېرته راګرځېدونکی backup/restore | `62c6f45` | 21 | ✅ بشپړ |
| 3 | د اصلي کړکۍ (MainWindow) دمخه د مدیر د authenticate کولو دروازه | `fcd19ac` | 20 | ✅ بشپړ |
| 4 | د غږ اصلي فایل لوستل‌یوازې (read-only) ساتنه او پر خپل کاپي پروسس | `a1bccdc` | 18 | ✅ بشپړ |
| 5 | دقیق dependency pins او د hash سره lock فایلونه | `de9f3f8` | 20 | ✅ بشپړ |

ټولټال نوي regression tests: **102** (9 + 21 + 20 + 18 + 20 + 15 CI).  
د پروژې ټولټال ازموینې: **297 passed**.

---

## 2. Prompt 1 — د مالي دورې بندښت د اصلي مالي نېټې پر بنسټ

**ستونزه:** د SQLite triggers او service checks د `created_at` (د ثبت نېټه) پر بنسټ کار کول، نه د اصلي مالي نېټې (receipt date، billing month، incurred date). نو د تېرې بندې دورې ریکارډ کولی شو نن ثبت شي او له بندښت څخه وتښتي.

**جوړول:**
- `app/accounting_period_guard.py` (نوی فایل): `accounting_date_of(value)` (د `[:10]` پر بنسټ)، `find_closed_period`، `require_open_accounting_period(db, accounting_date, error_cls, message=None)`، او `CLOSED_PERIOD_MESSAGE`.
- ۱۰ مالي جدولونو ته `accounting_date: String(10)` ستون اضافه شو: `payments`, `payment_allocations`, `monthly_fee_charges`, `fee_adjustments`, `fee_refunds`, `expenses`, `cash_movements`, `other_income`, `teacher_salaries`, `salary_payments` (په `app/fee_models.py` او `app/finance_models.py`).
- `app/database.py`: triggers بیا ولیکل شول چې د `accounting_date` پر بنسټ کار کوي.
- `app/fee_service.py`, `app/finance_service.py`, `app/payroll_service.py`: service-level guards.
- **Migration 12** (`_migration_12_accounting_dates`): یوازې **اضافه‌کوونکی** (additive) دی — نوي nullable ستونونه اضافه او له خپلې اصلي مالي نېټې څخه backfill کیږي. **هېڅ شتون‌لرونکی ارزښت نه بدلیږي او نه ړنګیږي.** د بندې دورې بندښت یوازې د راتلونکو لیکنو باندې اغیزه کوي.

**ازموینې:** `tests/test_accounting_period_guards.py` — 9 tests (closed period blocks، open period allows، backfill رویه، triggers او service guards).

---

## 3. Prompt 2 — خوندي، مرحله‌ای او بېرته راګرځېدونکی backup/restore

**ستونزه:** پخوانی restore په نیمه لاره کې د ناکامۍ په صورت کې ډاټابیس/فایلونه نیمګړي پرېښودل، او د بریالیتوب نه‌شونې حالت کولی شو په ګډوډ ډول پاتې شي.

**جوړول (`app/backup_service.py`):**
- `BACKUP_FORMAT = 2`، `MEDIA_DIRS = ("photos", "audio")`، `MANIFEST_MEMBER`، `DATABASE_MEMBER`.
- State machine + lock: `_restore_lock` / `_restore_active`، `is_restore_in_progress()`، `assert_operations_allowed()`، `restore_status()`.
- `.restore-journal.json` (ژورنال)، `.restore-staging` (د اصلي کاپي مرحله)، `.restore-snapshot` (د اوسني حالت خوندي کاپي).
- `create_backup`، `recover_interrupted_restore` (د ټوټه شوي restore بېرته راګرځوي)، `restore_backup` (مرحله‌ای، تصدیق، بیا بدلون)، `clear_recovery_snapshot`.
- `app/photo_service.py` او `app/voice_service.py`: د restore د جریان په مهال لیکنې بندېږي (`assert_operations_allowed`).
- `app/ui/main_window.py`: په پیل کې `recover_interrupted_restore()` چلیږي.
- **هېڅکله نیمګړی restore "بریالی" نه ښودل کیږي؛ د اصلي ډاټا یوازینی سمه کاپي نه ړنګیږي؛ د تصدیق دمخه پخواني recovery snapshots نه پاکیږي.**

**ازموینې:** `tests/test_backup_restore_staging.py` — 21 tests (crash recovery، journal، partial restore نه‌بریالیتوب، snapshot خوندیتوب، symlink او مسیر خوندیتوب).

---

## 4. Prompt 3 — د مدیر authentication دروازه د اصلي کړکۍ دمخه

**ستونزه:** پرانيستل شوې کړکۍ پرته له کوم ځانګړي مدیر د login څخه پرانیستل کېده؛ حساس عملونه (approve expense، void، salary، reopen، restore) یوازې په UI پورې تړلي وو.

**جوړول:**
- `app/auth_session.py` (نوی): `AuthSession` — یوازې په حافظه (in-memory) کې، هېڅکله په ډاټابیس کې نه ساتل کیږي. `setup_administrator` (یوازې لومړی ځل، که مدیر شتون ولري بیا نه)، `login`، `logout`، `require_authenticated_administrator()`.
- **PBKDF2** هش کول (`PBKDF2_ITERATIONS = 200_000`)، د pin او hash نه logging.
- د ناکامو هڅو حد او lockout: `MAX_FAILED_ATTEMPTS = 5`، `LOCKOUT_MINUTES = 15`، چې د `app_settings` دوه integer کیلي (`security.lockout.max_failed_attempts`, `security.lockout.minutes`) له لارې تنظیمېږي؛ `set_security_policy()` audit ثبتوي.
- د audit کیلي: `ADMIN_LOGIN`, `ADMIN_LOGIN_FAILED`, `ADMIN_LOGOUT`, `ADMIN_FIRST_RUN_SETUP`.
- `app/ui/auth_dialog.py` (نوی): `AdminSetupDialog` (لومړی ځل)، `AdminLoginDialog`، `authenticate_before_main_window()`.
- `app/ui/main_window.py`: په `run()` کې له `MainWindow()` دمخه د authenticate دروازه؛ که پاس نه شوه `sys.exit(0)`.
- د service boundary خوندیتوب: `require_authenticated_administrator()` په `approve_expense`, `void_expense`, `void_other_income`, `reject_refund`, `approve_refund`, `close_financial_period`, `post_financial_correction` (بې credentials), `approve_salary`, `void_salary`, `decide_salary_adjustment`, `reverse_salary_payment`, `restore_backup` کې.
- د credentials تصدیق کوونکي عملونه (لکه `close_financial_period_authorized`، `reopen_financial_period`، AI `admin_write`) د تصدیق وروسته session identity ټاکي.
- د restart څخه تېښته ممکنه نه ده: session نه ساتل کیږي، نو بیا پیل کول بیا login غواړي.
- i18n: 7 نوي کیلي (ps/fa).
- `tests/conftest.py`: د پخوانیو ازموینو لپاره `isolated_database` fixture یوه ازموینه‌ای session identity ټاکي او وروسته یې reset کوي.

**ازموینې:** `tests/test_admin_authentication.py` — 20 tests (لومړی setup، hash-only، audit، غلط password، lockout، configurable policy، logout، restart، service-boundary رد، restore auth، GUI dialogs).

---

## 5. Prompt 4 — د غږ اصلي فایل لوستل‌یوازې ساتنه

**ستونزه:** د کارن اصلي غږ فایل ته نېغ په نېغه لاس وهل کېده (validate/modify/delete)، نو د پروسس ناکامي کولی شو د کارن فایل ته زیان ورسوي.

**جوړول (`app/voice_service.py` بیا ولیکل شو):**
- `AUDIO_ROOT`، `MAX_AUDIO_BYTES`، `SUPPORTED_AUDIO`، `LANGUAGES`، `SAMPLE_RATE`.
- اصلي فایل **یوازې لوستل کیږي**؛ لومړی اعتبار (`_validate_audio`) بیا کاپي.
- کاپي په `.staging-<hex><suffix>` موقتي فایل کې (`_stage_copy`)؛ د اندازې تصدیق (`_process_copy` له `expected_size` سره) بیا `os.replace` نه نهايي مسیر ته.
- `_discard_own_temp`: **یوازې** د `AUDIO_ROOT` لاندې خپلې موقتي/ناکامې فایلونه ړنګوي، او د `_owns_managed_file` له لارې تایید کیږي. هېڅکله د کارن اصلي فایل نه ړنګیږي/نه بدلیږي.
- `capture_id` (32 lowercase hex) ملاتړ: تکرار غوښتنه موجوده session ID بیرته ورکوي.
- `import_audio(source_path, language=None, *, capture_id=None)` او `record_microphone(...)`.
- د ناکامۍ په صورت کې یوازې خپل temp/ناکام destination ړنګیږي.

**ازموینې:** `tests/test_voice_audio_preservation.py` — 18 tests (اصلي فایل بې بدلون، د temp پاتې کېدل نه، لوی/خالي/بده ژبه/بده ext/نشته، ناسم destination، د جواز ناکامي، د پروسس exception، DB ناکامي، `_discard_own_temp` له root بهر، capture_id تکرار/ناسم، `os.replace` ناکامي، microphone temp پاکوالی).

---

## 6. Prompt 5 — دقیق dependency pins او د hash سره lock فایلونه

**موخه:** ټول dependency دقیق (exact) pin شي، د hash سره lock فایلونه وي، prod او dev/test جلا وي، د Python ملاتړ شوې نسخه ولیکل شي، او په پاکه venv کې `pip check` + بشپړه ازموینه تایید شي.

**جوړول:**
- **د Python ملاتړ شوی نسخه:** **CPython 3.11.9** (Windows 10/11 x64؛ په Linux x64 هم تایید شو). د دې لامل: `SQLAlchemy 2.1.10` (او `httpx2`/`httpcore2`/`filelock`) `requires_python >= 3.11` لري. پخوانی CI 3.10 و (او پخوانی README 3.10.9)؛ دواړه سم شول.
- **د pin فایلونه (exact `==`):**
  - `requirements.txt` — runtime: `SQLAlchemy==2.1.10`, `PySide6==6.12.1`, `pydantic==2.14.4`, `pillow==11.3.0`
  - `requirements-dev.txt` — runtime + `pytest==9.2.0`, `ruff==0.17.8`
  - `requirements-ai.txt` — runtime + `smolagents[openai]==1.26.1`
  - `requirements-voice.txt` — runtime + `sounddevice==0.5.6`, `soundfile==0.14.0`, `faster-whisper==1.2.1`, `ollama==0.6.5`, `pyttsx3==2.99`
  - `requirements-build.txt` — runtime + `pyinstaller==6.22.3`
- **د hash سره lock فایلونه (`requirements/*.lock`، هر package `==` + `--hash=sha256:...`):**
  - `runtime.lock` (13 packages, 237 hashes)
  - `dev.lock` (20 packages, 260 hashes)
  - `ai.lock` (43 packages, 578 hashes)
  - `voice.lock` (48 packages, 584 hashes)
  - `build.lock` (20 packages, 257 hashes)
  - `all.lock` (53 packages, 613 hashes)
  - د هر lock سرلیک د 3.11.9 ملاتړ او د `--require-hashes` نصب لارښود لري.
- `requirements.py`: ټول pins exact (`==`) شول، د `check_python_version()` محافظه اضافه شوه چې له 3.11 څخه زوړ Python ردوي، او `<pkg>[...]` extras ساتل کیږي.
- `README.md`, `README.py`, `WINDOWS_TESTING_CHECKLIST.md`: 3.11.9 او lock نصب لارښود ته نوي شول؛ د lock فایلونو جدول اضافه شو.
- `.github/workflows/windows-tests.yml`: Python `3.11.9` او له `requirements/ai.lock` + `requirements/dev.lock` (او د build لپاره `build.lock`) څخه `--require-hashes` نصب + `pip check`.

**تصدیق (چې واقعاً ترسره شول):**
- په پاکه venv کې `python -m pip install --require-hashes -r requirements/runtime.lock` → بریالی، `pip check` → `No broken requirements found.`
- په پاکه venv کې `--require-hashes -r requirements/dev.lock` → بریالی، `pip check` → پاک.
- په پاکه venv کې `--require-hashes -r requirements/all.lock` → بریالی، `pip check` → پاک، او په همدې venv کې **297 passed**.
- په یوه پاک clone (`git clone`، commit `de9f3f8`) کې: `pip install --require-hashes -r requirements/dev.lock` + `-r requirements/ai.lock` → `pip check` پاک → **297 passed in 36.27s**.
- **د Windows 10/11 × CPython 3.11.9 مطابقت:** د `pip download --platform win_amd64 --python-version 311 --implementation cp --abi cp311 --only-binary=:all: --require-hashes` له لارې د شپږو lock فایلونو لپاره اصلي win_amd64/cp311 wheels ترلاسه شول (runtime 13, dev 19, ai 42, build 17, voice 44, all 49 فایلونه؛ لکه `pyside6-6.12.1-cp310-abi3-win_amd64.whl`, `sqlalchemy-2.1.10-cp311-cp311-win_amd64.whl`, `pillow-11.3.0-cp311-cp311-win_amd64.whl`, `pydantic_core-2.50.5-cp311-cp311-win_amd64.whl`, `shiboken6-6.12.1-cp310-abi3-win_amd64.whl`). د Qt کتابتونونه (libGL/libEGL) یوازې د Linux CI لپاره دي؛ پر Windows اړتیا نه لري.
- `ruff check app tests requirements.py` → All checks passed.
- `python -m compileall app main.py build_windows.py windows_smoke_test.py requirements.py` → پاک.
- په Windows کمپیوټر باندې لاسي ګټه اخیستنه لا نه ده ترسره شوې (د دې سندوتش (sandbox) محدودیت)؛ یوازې د wheel/نسخې مطابقت او Linux تایید شوي دي.

**ازموینې:** `tests/test_dependency_lock.py` — 19 tests (exact pins په ټولو txt فایلونو کې، د lock هر entry exact + sha256 + بې تکراره hash، د runtime closure بشپړوالی، prod/dev جلاوالی، د نسخو drift نه‌شتون، optional lock فایلونه، د Python 3.11.9 مستندوالی، د زوړ Python رد، د `requirements.py` او txt فایلونو مطابقت).

---

## 7. د ازموینې پایلې (دقیق)

| چیک | پایله |
|---|---|
| `python -m pytest -q --no-header` (د پروژې `.venv`) | **297 passed in 36.27s** |
| `pytest` په پاک clone venv (له lock نصب) | **297 passed in 36.27s** |
| `ruff check app tests requirements.py` | All checks passed |
| `compileall` | پاک |
| `pip check` (runtime / dev / all lock venv) | No broken requirements found |
| win_amd64 cp311 wheel resolution (ټول 6 lock فایلونه) | ✅ بریالي |
| GitHub CI (run `50244406786`/`50246205657` push + `50244412943`/`50246211737` PR، commit `1fd4747`/`862b3b7`) | ✅ completed / success — ټول ۹ فعال jobs شنه (Windows test + Windows build + smoke test هم) |

---

## 8. د ډیزاین مهمې پرېکړې او خبرداري

1. **Migration 12 اضافه‌کوونکی دی** — یوازې نوي nullable ستونونه او backfill له خپلې اصلي مالي نېټې څخه. هېڅ پخوانی مالي ریکارډ نه ړنګیږي او نه بدلیږي. د بندې دورې بندښت یوازې د راتلونکو ثبت‌شوو باندې اغیزه کوي. دا د Prompt 1 د "که migration کولی شي شتون‌لرونکې ډاټا بدله کړي، ودرېږه او تشریح کړه" شرط له مخې په صراحت سره لیکل شو.
2. **د auth session یوازې په حافظه کې دی** — هېڅکله په DB کې نه ساتل کیږي؛ restart بیا login غواړي.
3. **`ai_secrets.json` بې له encryption** پرېښودل شو — د کارن د پخوانۍ صریحه لارښوونې له مخې ("no encryption") هیڅ crypto نه ده اضافه شوې.
4. **CI Python نسخه له 3.10 څخه 3.11.9 ته بدله شوه** — دا اړینه وه ځکه pin شوی SQLAlchemy 2.1.10 پر 3.10 نه نصبېږي. کومه "3.10 compatibility" پخوانۍ محدودیتونه (لکه د `datetime.UTC` نه کارول) د دې سره بیا هم نه زیانمن کیږي.
5. **د Windows لاسي تایید** — د ویندوز پر اصلي ماشین GUI/EXE ازموینه نه ده شوې؛ دا د `WINDOWS_TESTING_CHECKLIST.md` لپاره پاتې ده.

---

## 9. Prompt 6 — د GitHub Actions CI بیاکتنه او بیا جوړول (بشپړ شو)

- **بشپړ راپور:** [`SECURITY_PROMPT_6_CI_REPORT.md`](SECURITY_PROMPT_6_CI_REPORT.md)
- **کمیټ:** `1fd4747` (د CI بشپړ بیا جوړول + د Windows-conditional lock اضافې)
- **اصلي CI run:** `50244406786` (push) او `50244412943` (PR) — `status: completed`, `conclusion: success`، ټول ۹ فعال jobs شنه.
