# د AAMS د Windows 10 ازموینې او ګټې اخیستنې لارښود

دا سند د هغو پنځو پړاوونو بشپړونکی دی چې په Windows 10 چاپېریال کې باید ترسره شي.
په Linux/CI کې اتوماتیکې ازموینې (`pytest`) بشپړې شوې؛ دا لېست د اصلي Windows کمپیوټر لپاره دی.

## 1. Windows 10 چاپېریال چمتو کول

```bat
cd path\to\AAMS
py -3.10 -m venv .venv
.venv\Scripts\activate
python requirements.py --test
python -m pytest -q
python -m compileall app main.py
```

- Python 3.10.9 نصب کړئ (د پروژې موخه).
- که `pytest` کې د GUI ازموینې وځنډول شوې، `PySide6` سم نصب دی خو د Qt کتابتونونه نشته؛
  بیا `python requirements.py` بیا وړاندې کړئ.
- د ازموینو پایله باید **147 passed** وي (په Windows کې GUI ازموینې هم پکې دي).

## 2. د GUI بشپړه ازموینه (لاسي)

| برخه | کړنه | تمه |
|---|---|---|
| اصلي کړکۍ | «Add student» → نوم/د پلار نوم/د داخلېدلو نېټه → Save | نوې زده‌کوونکی په جدول کې ښکاري، کوډ `ADE-YYYY-NNNN` |
| اختیاري برخې | «Enter phone» چیک کړئ او خالي یې پرېږدئ → Save | خبرداری «Phone was selected; enter a value or untick it» |
| لټون | د کوډ/نوم/پلار نوم/تلیفون له مخې ولیکئ | جدول سمدستي فلټرېږي |
| سمول/غیر فعالول | «Edit selected»، «Deactivate» | بدلون ثبتېږي؛ غیر فعال په «Include inactive» سره ښکاري |
| Guardians / courses | زده‌کوونکی وټاکئ → guardian او enrollment | یوازې یو اصلي guardian؛ enrollment ثبتېږي |
| Fee management | academic year → fee plan → component → assign → generate → payment/discount | د جدول کرښه، رسید `AMS-…`، Partial/Paid/Unpaid ښکاري |
| Programs / Courses | Program → Course → Level → Shift/Term/Room → Offering → Schedule/Teacher/Fee plan | تبې ډکېږي؛ تکراري کوډ خبرداری ورکوي |
| Center Financial Overview | نېټه بدله کړئ → Refresh report / Manage transactions… | اصلي ارقام په AFN ښکاري؛ د مالي معاملو کړکۍ پرانیستل کېږي |
| Student attendance | Daily roll call → Mark all present → Save roll call | ټول فعال زده‌کوونکي په یو وار ثبتېږي؛ Records، Summary % او CSV سم دي |
| Financial transactions | Expenses / Other income / Accounts & transfers / Cash movements / Fee reconciliation / Refunds | څو قسمي تادیات، void، transfer، تطبیق، refund او CSV کار کوي |
| Monthly closing | لاندې برخه ۶ وګورئ | بندول/اصلاح/بیا پرانیستل کار کوي |
| Backup / restore | Create backup → د ډاټابېس بدلون → Restore | معلومات بیرته راځي؛ خبرداری «Restart AMS» |

## 3. د ډاټابېس بشپړه ازموینه

1. نوی زده‌کوونکی ثبت کړئ، سم یې کړئ، غیر فعال یې کړئ، بیا یې لټون وکړئ.
2. Guardian, program, enrollment, offering, teacher, schedule اضافه کړئ.
3. Fee plan، monthly charges، payment، partial payment، discount او void آزمویل کړئ.
4. «Backup / restore» → backup جوړ کړئ → یو ریکارډ بدل/حذف کړئ → Restore → بیا پیل کړئ.
5. ډاټابېس باید په `%LOCALAPPDATA%\AdeebManagementSystem\ams.db` کې وي.
6. د خوندیتوب لپاره: `PRAGMA integrity_check` باید `ok` وي (په `windows_smoke_test.py` کې ازمویل کېږي).

## 4. د EXE ازموینه (پرته له Python)

```bat
python requirements.py --build
python windows_smoke_test.py
python build_windows.py
```

- پایله: `dist\AMS\AMS.exe` (onedir، PySide6 DLLs او plugins پکې شامل).
- `dist\AMS` پوشه یوې داسې Windows 10 ماشین ته کاپي کړئ چې Python نه وي پکې نصب.
- `AMS.exe` وچلولئ، student اضافه کړئ، Monthly closing خلاص کړئ، backup جوړ کړئ.
- که SmartScreen خبرداری ورکړي، «More info → Run anyway» (د داخلي خپرونې لپاره).
- یادونه: د EXE جوړول باید په اصلي Windows کې وي؛ Linux یې تصدیق نشي کولی.
  GitHub Actions workflow (`.github/workflows/windows-tests.yml`) په Windows runner کې
  build او smoke test کوي او `AMS-windows-exe` artifact جوړوي.

## 5. د Git پاکوالی

- `README.md` (پخوانی «# AAMN») په لومړي commit کې حذف شوی و؛ اوس یې ځای د پروژې بشپړ
  `README.md` ډک کړ او لارښود `README.py` هم تازه شو — هېڅ مهم معلومات له لاسه نه ورکړل شول.
- `.gitignore` اضافه شو: `.venv/`, `data/`, `*.db`, `__pycache__/`, `dist/`, `build/`, `.pytest_cache/`.
- د حساسو فایلونو په ګډون هېڅ untracked data یا credential مه commit کوئ.

## ۶. د میاشتني مالي بندولو ځانګړې ازموینه

| ازموینه | کړنه | تمه |
|---|---|---|
| Administrator جوړول | Monthly closing → «Set up administrator…» | یوازې یو administrator؛ پټنوم لږ تر لږه ۸ توري؛ hash ساتل کېږي |
| میاشت بندول | Period تحت Review → «Close month…» → username/password | snapshot (gen 1) جوړېږي، status = CLOSED |
| د بندې میاشتې خوندیتوب | د بندې میاشتې په نېټه expense/income/payment اضافه کړئ | دواړه service او DB منع کوي: «financial period is closed» |
| Adjustment جوړول | «Post correction…» → ADJUSTMENT → منفي/مثبت مقدار → reason + approver | یوازې په خلاصه (OPEN) میاشت کې؛ closed period نه بدلېږي |
| Reversal جوړول | «Post correction…» → REVERSAL → اصلي اندازې ته برابر منفي | یوازې یو ځل؛ د اصلي ریکارډ بشپړ لغوه کول |
| د اصلاح ثبت | Adjustments tab | Type, target, ledger, amount, closed/posting periods, date, approver, reason |
| بیا پرانیستل | «Reopen month…» → reason + username/password | status OPEN؛ reopen_count +1؛ د reopen تاریخ immutable |
| بیا بندول | «Submit for review» → «Close month…» | generation 2 snapshot؛ زوړ snapshot نه بدلېږي |
| Audit log | `student_audit_logs` (DB کې) | هر close/reopen/correction/failed auth: actor، UTC نېټه، تفصیل |
| غلط پټنوم | ۵ ځله غلط پټنوم | حساب ۱۵ دقیقې lock؛ هڅې په audit کې ثبتېږي |

## ۷. د ژبې او رنګونو (Theme) ازموینه

| ازموینه | کړنه | تمه |
|---|---|---|
| ژبه بدلول | په اصلي کړکۍ کې د «Language: English» بټن کلیک وکړه | ټول سیستم پښتو ته بدلېږي او ښي-تر-چپ (RTL) کېږي |
| بیا کلیک | هماغه بټن ته دویم کلیک | ټول سیستم دري ته بدلېږي (RTL) |
| درېیم کلیک | هماغه بټن ته درېیم کلیک | ټول سیستم انګلیسي ته راګرځي (LTR) |
| پرانیستې کړکۍ | Fee/Financial/Monthly closing خلاصې وساتئ بیا ژبه بدله کړئ | پرانیستې کړکۍ هم سمدستي ژباړېږي |
| خوندي کول | ژبه پښتو کړه، AMS بنده او بیا پیل کړه | پښتو لا هم فعاله ده (په `app_settings` کې ساتل شوې) |
| Theme | «Theme: Light» بټن کلیک وکړه | توره (Dark) رنګونه پر ټولو کړکیو پلي کېږي؛ بیا کلیک = سپین |
| Theme خوندي کول | توره رنګ وټاکه او AMS بیا پیل کړه | توره رنګ لا هم فعال دی |

## ۸. د ښوونکو د مدیریت ازموینه

| ازموینه | کړنه | تمه |
|---|---|---|
| ښوونکی ثبتول | Teachers → «Add teacher» → نوم + د شمولیت نېټه → Save | کوډ `TCH-0001`؛ په جدول کې ښکاري |
| کمېشن کچه | Teacher profile → Commission rates → Add | د نېټې له مخې اغېزمنه کچه ثبتېږي |
| دنده/تخصیص | Teacher assignments → teacher + offering + start → Assign teacher | که د وړاندیز ټول کمېشن له 100% واوړي، ردېږي |
| حاضري | Teacher attendance → Record attendance / Request leave → Approve | د هرې نېټې لپاره یو ثبت؛ رخصتي Approved_Leave کوي |
| معاش | Teacher salary → Calculate → Approve → Pay salary (partial/full) | DRAFT→APPROVED→PARTIALLY_PAID→PAID؛ closed period منع |
| سمون/لغوه | Add adjustment → Approve؛ Void salary | Approved adjustments net بدلوي؛ void بې دلیله نه کېږي |
| راپورونه | Teacher reports → Report → Run / Export CSV / Export PDF / Print | ارقام له اصلي معلوماتو؛ CSV او PDF جوړېږي |
| ژباړه | د ښوونکو کړکۍ خلاصې وساتئ → ژبه بدله کړئ | ټولې کړکۍ سمدستي ژباړل کېږي |

## ۹. د ادیب ځیرک مرستیال (AI Assistant) ازموینه

```bat
python requirements.py --ai --voice --test
python windows_smoke_test.py
python build_windows.py
```

| ازموینه | کړنه | تمه |
|---|---|---|
| AI Assistant پرانیستل | اصلي کړکۍ → «AI Assistant» | درې‌برخیزه PySide6 کړکۍ، کیڼ سایډبار (۱۰ بټنونه)، ښی context پینل |
| تنظیمات او کیلي | Model settings → provider/model/key → Save / Test connection | `ai_config.json` او `ai_secrets.json` له Git بهر خوندي کېږي؛ کیلي نه ښکاري |
| د خبرو تاریخچه | New chat → Chat history → Rename / Open / Delete | ټولې خبرې په `ai_assistant.db` کې ساتل کېږي |
| غږیز مرستیال | Voice Assistant → Record/Import → Transcribe → Extract → Review → Confirm | هېڅ زده‌کوونکی یا مالي ثبت بې تایید نه ساتل کېږي |
| ډیټابیس انوینټري | Database Manager → Refresh | یوازې د جدولونو نومونه، شمېر، سلامتیا، سکیما v11، انځورونه/غږونه او بیک‌اپ |
| خوندي نوی پیل | Safe Start Fresh → admin username/password + `START FRESH` | بیک‌اپ تاییدېږي، زوړ DB او میډیا خوندي پاتې کېږي، `active_database.json` تازه کېږي |
| ژوندۍ ژباړه | AI کړکۍ کې پښتو / دري / English وټاکئ | ټولې تبې او پینلونه سمدستي ژباړل کېږي (RTL/LTR) |

## ۱۰. د امنیت، پلټنې او خوندي بیک‌اپ/بېرته راوړنې ازموینه (Phase 1)

| ازموینه | کړنه | تمه |
|---|---|---|
| لومړی ننوتل | `AMS.exe` پیل کړئ (بې admin) | د مدیر حساب جوړولو کړکۍ راځي؛ Cancel پروګرام بندوي (هېڅ bypass نشته) |
| عادي ننوتل | غلط پټنوم → سم پټنوم | غلط ردېږي (۵ هڅې = ۱۵ دقیقې lock)؛ سم سره اصلي کړکۍ خلاصېږي |
| قفل / وخت حد | Security settings → timeout کم کړئ / Lock بټن | کړکۍ قفلېږي او بیا LoginDialog غواړي |
| پټنوم بدلول | Security settings → Change password | زوړ پټنوم نور کار نه کوي؛ نوی کار کوي |
| Backup manager | Create backup → Verify backup | `data/ams.db`، `photos/`، `audio/`، `teachers/documents/` او `manifest.json` شامل (بې `ai_secrets.json`) |
| Restore تایید | Restore backup → `RESTORE` + admin credentials | archive تاییدېږي، تاریخچه په `backup_history` کې ثبتېږي |
| Audit log | اصلي کړکۍ → Audit log → فلټر / Export CSV | د ننوتلو، مالي تایید، بیک‌اپ/بېرته راوړنې او بندو هڅو ثبتونه بې پټنومه ښکاري |
| د ویندوز اجازه | `%LOCALAPPDATA%\AdeebManagementSystem` properties → Security | یوازې اوسنی ویندوز کارن لاسرسی لري (BitLocker د ډیسک کوډ کولو لپاره سپارښتنه کېږي) |
