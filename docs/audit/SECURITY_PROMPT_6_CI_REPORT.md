# د GitHub Actions CI د بیاکتنې او بیا جوړولو راپور (Prompt 6)

**نېټه:** 2026-12-18  
**برانچ:** `arena/bde5abf8-aams` (کارن ته push شوې؛ PR #3 خلاص او `MERGEABLE` دی — هېڅکله نه دی merge شوی)  
**کمیټ:** `1fd4747` — `fix(ci): lock Windows-only conditional dependencies with environment markers`  
**د CI اصلي چلونې ID:** `50244406786` (push) او `50244412943` (PR) پر `1fd4747`؛ او د وروستي commit `862b3b7` لپاره `50246205657` (push) او `50246211737` (PR) — ټولې `completed / success`  
**د چلونې پایله:** **status = completed, conclusion = success** (ټول ۹ فعال jobs بریالي؛ `Publish Windows package to release` یوازې پر `main` push چلیږي، نو دلته `skipped` دی).

---

## 1. لنډیز

پخوانی workflow (`.github/workflows/windows-tests.yml`) یوازې درې jobونه لرل، پر `3.10` ولاړ و، بې hash او بې lock له `requirements.py` نصب کوله، `permissions: contents: write` نړیوال و (هر job ته write)، او پر هره push/PR (هر branch ته) Windows EXE GitHub Release ته خپریږي — یعنې د PR کوډ د `contents: write` سره او د مخزن token سره چلېده.

نوی workflow په بشپړ ډول بیا جوړ شو تر څو د Prompt 6 ټول شرطونه پوره کړي او په **اصلي GitHub run** کې تایید شو.

---

## 2. د Prompt 6 شرطونه او د هغوی پلي کول

| شرط | پلي کول | تایید |
|---|---|---|
| Triggers: PR ته `main`، feature pushes، `workflow_dispatch` | `on: pull_request: branches: [main]`, `push: branches: ["**"]`, `workflow_dispatch` | test + اصلي run |
| Python 3.11.9 | `env.PYTHON_VERSION: "3.11.9"` او هر `setup-python` له همدې env څخه | ✅ هر job |
| له lock فایلونو نصب | `pip install --require-hashes -r requirements/ai.lock` + `requirements/dev.lock` (او build لپاره `build.lock`) | ✅ |
| د dependency consistency | `pip check` + `tests/verify_lock_installation.py` (د هر نصب شوي نسخې د lock سره مطابقت) + `tests/test_dependency_lock.py` | ✅ job: `Dependency pins, lock hashes and pip check` |
| Compile | `python -m compileall -q app main.py build_windows.py windows_smoke_test.py requirements.py` | ✅ |
| Lint | `python -m ruff check app tests requirements.py` | ✅ |
| بشپړ test matrix (SQLite integrity + financial-period + backup/restore + auth + audio) | job `Test suite (ubuntu-24.04)` + `Test suite (windows-latest)` او جلا job `Required area - <area>` لپاره `sqlite-integrity`، `financial-period`، `backup-restore`، `admin-authentication`، `audio-preservation` | ✅ ټول ۷ |
| د پایلو خپرول | JUnit XML (`--junitxml=test-results/pytest-<os>.xml`) + د `GITHUB_STEP_SUMMARY` جدول + `actions/upload-artifact@v7` (`test-results-<os>`) | ✅ |
| Windows runner لازمي | `Test suite (windows-latest)` او `windows-build` (`windows-latest`) | ✅ |
| Headless GUI | `QT_QPA_PLATFORM: offscreen` په workflow env کې | ✅ |
| Least-privilege `permissions` | سراسري `permissions: contents: read`؛ یوازې `publish-windows-package` job ته `contents: write` ورکړل شوی، او یوازې کله چې `github.event_name == 'push' && github.ref == 'refs/heads/main'` | ✅ test + run |
| پر PR کوډ هېڅ secret نه | workflow هېڅ `secrets.*` نه کاروي؛ `pull_request_target` نه کارول کیږي؛ هر checkout `persist-credentials: false`؛ د PR کوډ هیڅ `GH_TOKEN` نه ترلاسه کوي | ✅ test |
| پر test failure ناکامي | هېڅ `continue-on-error`، هېڅ `|| true` نشته؛ `pytest` پر ناکامۍ غیرصفر کوډ ورکوي | ✅ test |
| د یوې اصلي چلونې تایید + د job logs راپور | run `50244406786` / `50244412943` — §4 | ✅ |

---

## 3. ساختاري بدلونونه

- **واحد او درې جلا jobs**:  
  1. `Dependency pins, lock hashes and pip check` (ubuntu-24.04) — lock hashes، `pip check`، نصب شوي نسخې، او lock integrity tests.  
  2. `Test suite (matrix: ubuntu-24.04 + windows-latest)` — بشپړ 297-test suite، JUnit + summary + artifacts.  
  3. `Required area - <5 areas>` — پنځه جلا jobونه چې هر یو د Prompt 1–4 ازموینې جلا څرګندوي.  
  4. `Windows build and smoke test` (`windows-latest`) — smoke test، PyInstaller EXE، د EXE شتون چک، د artifact خپرول.  
  5. `Publish Windows package to release` — یوازې پر `main` push، د `contents: write` سره.  
- **د `needs` ترتیب**: tests → windows-build → publish؛ نو د test ناکامي د build/publish مخه نیسي.  
- **`concurrency`**: د PR لپاره زاړه runs لغوه کیږي (د وخت او منابعو سپما).
- **پر Linux runner `ubuntu-24.04`**: Python 3.11.9 لپاره د `actions/python-versions` رسمي Linux بډونه یوازې تر Ubuntu 24.04 پورې شته (26.04 لپاره نه شته — لومړنۍ run `50238779979` پر همدې دلیل ناکام شوه). Windows job پر `windows-latest` دی.

---

## 4. د اصلي چلونې تایید (د Prompt 6 د log راپور شرط)

**Run:** https://github.com/salmanshinwari0001-star/AAMS/actions/runs/50244406786 (push، commit `1fd4747`)  
**Run:** https://github.com/salmanshinwari0001-star/AAMS/actions/runs/50246211737 (pull_request، commit `862b3b7`) — هم `completed / success`

**Run:** https://github.com/salmanshinwari0001-star/AAMS/actions/runs/50246205657 (push، commit `862b3b7`) — هم `completed / success`

| Job | پایله | موده |
|---|---|---|
| Dependency pins, lock hashes and pip check | ✅ success | 06:59:47Z → 07:09:53Z |
| Test suite (ubuntu-24.04) | ✅ success | 07:00:17Z → 07:09:53Z |
| Test suite (windows-latest) | ✅ success | 07:00:17Z → 07:09:53Z |
| Required area - sqlite-integrity | ✅ success | 07:00:17Z → 07:09:53Z |
| Required area - financial-period | ✅ success | 07:00:17Z → 07:09:53Z |
| Required area - backup-restore | ✅ success | 07:00:17Z → 07:09:53Z |
| Required area - admin-authentication | ✅ success | 07:00:18Z → 07:09:53Z |
| Required area - audio-preservation | ✅ success | 07:00:17Z → 07:09:53Z |
| Windows build and smoke test | ✅ success | 07:03:59Z → 07:09:53Z |
| Publish Windows package to release | ⏭️ skipped (لکه څنګه چې په PR/feature branch کې باید وي) | — |

- `status: completed`, `conclusion: success` دواړو runونو لپاره.
- د `windows-build` دننه: `Install runtime and build dependencies (hash-verified)` ✅، `Windows smoke test (schema, integrity, hidden main window)` ✅، `Build EXE with PyInstaller` ✅، `Verify EXE exists` ✅، `upload-artifact` ✅.
- د `Test suite (windows-latest)` دننه: lock نصب ✅، `pip check` ✅، lint ✅، compile ✅، `pytest` بشپړ suite ✅ (د JUnit او summary خپرول هم ✅).

**د ناکامو attemptونو لنډ تاریخ (هر یو پیدا او جوړ شو):**
1. `50238779979` — `setup-python` پر Ubuntu 26.04 د 3.11.9 بډ ونه موند → Linux runners `ubuntu-24.04` ته pin شول.  
2. `50238923872` — Windows job پر `pip install --require-hashes -r requirements/ai.lock` ناکام شو ځکه Windows-conditional dependencies (`colorama`، `pefile`، `pywin32-ctypes`، `comtypes`، `pypiwin32`، `pywin32`) او `setuptools` په lock کې نه وو (Linux یې نه نصبوي) → lock فایلونو ته له `; sys_platform == "win32"` سره اضافه شول (او `setuptools` بې marker، ځکه pyinstaller یې پر هره پلیټ‌فورم غواړي) → Windows resolution بیا تایید شو.  
3. `50244406786` / `50244412943` — **بشپړ شنه**.

---

## 5. نوي regression tests (Prompt 6)

**`tests/test_ci_workflow.py` — 15 tests:**
- د workflow parse کېدل او jobونه؛
- triggers (PR→main، push، dispatch)؛
- 3.11.9 په ټول workflow کې او د "3.10" نه پاتې کېدل؛
- hash لرونکي lock نصب + `pip check` + بې unpinned نصب؛
- lint + compile + `requirements.py`؛
- matrix (Linux + Windows) + offscreen GUI + Linux-only Qt libs؛
- پنځه اړینې test areas په explicit jobونو کې او د دوی د فایلونو درستوالی؛
- JUnit XML + summary + artifact خپرول؛
- سراسري `contents: read` او یوازې د main-push لپاره `contents: write`؛
- بې `secrets.*`، بې `pull_request_target`، checkout `persist-credentials: false`؛
- د ناکامۍ نه masked کېدل؛
- د windows-build smoke/EXE steps او `if-no-files-found: error`؛
- `dependency-consistency` job د `verify_lock_installation.py` کارول؛
- `verify_lock_installation.py` د سم او ناسم محیط ازموینه؛
- په نورو workflow فایلونو کې د ناامن pattern نشتون.

**`tests/test_dependency_lock.py`** ته نوې ازموینه:
- د Windows-only conditional dependencies (`colorama`, `comtypes`, `pypiwin32`, `pywin32`, `pefile`, `pywin32-ctypes`) په lock کې شتون + د `sys_platform == "win32"` marker + hashes؛
- `setuptools` بې marker (پر هره پلیټ‌فورم).

ټولټال ازموینې: **297 passed in 36.27s** (281 + 16: 15 CI + 1 Windows-conditional lock). `ruff`: All checks passed. `compileall`: پاک.

---

## 6. د CI environment/نور تفصیلات

- **`tests/verify_lock_installation.py`** — نوی سکریپټ چې نصب شوې نسخې د lock فایلونو سره پرتله کوي؛ environment markers (لکه `sys_platform == "win32"`) د `packaging.markers` له لارې ارزوي، نو پر Linux د Windows-only بستې نه غواړي.
- **د lock فایلونو بدلون**: `dev.lock` + `colorama`، `ai.lock` + `colorama`، `voice.lock` + `colorama`/`comtypes`/`pypiwin32`/`pywin32`، `build.lock` + `pefile`/`pywin32-ctypes`/`setuptools`، `all.lock` + `colorama`/`pefile`/`pywin32-ctypes`/`setuptools`. هر یو د خپلو sha256 hashes سره.
- **د Windows resolution ازموینه (په sandbox کې)**: د شپږو lock فایلونو لپاره `pip install --dry-run --platform win_amd64 --python-version 311 --implementation cp --abi cp311 --only-binary=:all: --require-hashes -r requirements/<x>.lock` → ټول `rc=0`.
- **د Linux install ازموینه**: په پاکه venv کې `requirements/ai.lock` + `requirements/dev.lock` → `pip check` پاک → `verify_lock_installation.py` → "matches 46 locked packages".
- **محدودیت**: د دې sandbox له لارې اصلي Windows کمپیوټر باندې لاسي GUI/EXE ګټه اخیستنه نه ده ترسره شوې؛ مګر GitHub `windows-latest` runner پر همدې commit smoke test + PyInstaller build بریالي کړل (§4).

---

## 7. د بیاکتنې لپاره مهم یادښتونه

1. **هېڅکله PR merge نه شو.** PR #3 خلاص دی او `MERGEABLE` دی؛ publish job یوازې پر `main` push چلیږي.
2. **PR کوډ هیڅ `contents: write` نه لري** — یوازې `publish-windows-package` job (کوم چې یوازې پر `main` push چلیږي) write لري.
3. **هېڅ secret نه کارول کیږي** — `windows-build` یوازې `GITHUB_TOKEN` نه غواړي؛ د release خپرول په جلا job کې دي.
4. **د `ubuntu-24.04` pin** باید وساتل شي تر څو چې Python 3.11.9 لپاره د Ubuntu 26.04 بډ خپور شي (یا Python 3.11.x نور patch version ته لوړ شي).
