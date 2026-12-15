"""Three-language text catalog and active-language state for the desktop UI.

Supported languages: Pashto (`ps`, right-to-left), Dari (`fa`, right-to-left)
and English (`en`, left-to-right). UI code calls `t("English text")`; the
catalog maps that English key to the selected language. The chosen language is
stored in the `app_settings` table so the next start uses the same language.
"""
from __future__ import annotations

from contextlib import nullcontext, suppress

LANGUAGE_NAMES = {
    "ps": "پښتو",
    "fa": "دري",
    "en": "English",
}
RTL_LANGUAGES = {"ps", "fa"}
DEFAULT_LANGUAGE = "en"
LANGUAGE_SETTING_KEY = "ui.language"

_active_language = DEFAULT_LANGUAGE

# English key -> {"ps": Pashto, "fa": Dari}. English keys map to themselves.
TRANSLATIONS: dict[str, dict[str, str]] = {
    # ---------------------------------------------------------------- main window
    "Adeeb Management System — Students": {"ps": "اديب مديريت سيستم — زده‌کوونکي", "fa": "سیستم مدیریت ادیب — شاگردان"},
    "Language": {"ps": "ژبه", "fa": "زبان"},
    "First name": {"ps": "لومړی نوم", "fa": "نام"},
    "Last name": {"ps": "تخلص", "fa": "تخلص"},
    "Father name": {"ps": "د پلار نوم", "fa": "نام پدر"},
    "Grandfather name": {"ps": "د نیکه نوم", "fa": "نام پدرکلان"},
    "Phone": {"ps": "تلیفون", "fa": "تلفون"},
    "Email": {"ps": "برېښنالیک", "fa": "ایمیل"},
    "Province": {"ps": "ولایت", "fa": "ولایت"},
    "District": {"ps": "ولسوالۍ", "fa": "ولسوالی"},
    "Address": {"ps": "پته", "fa": "آدرس"},
    "Notes": {"ps": "یادښتونه", "fa": "یادداشت‌ها"},
    "Date of birth": {"ps": "د زوکړې نېټه", "fa": "تاریخ تولد"},
    "Gender": {"ps": "جنسیت", "fa": "جنسیت"},
    "Male": {"ps": "نر", "fa": "مرد"},
    "Female": {"ps": "ښځه", "fa": "زن"},
    "Other": {"ps": "بل", "fa": "دیگر"},
    "Admission date": {"ps": "د داخلېدو نېټه", "fa": "تاریخ شمولیت"},
    "Admission date (required)": {"ps": "د داخلېدو نېټه (لازمي)", "fa": "تاریخ شمولیت (الزامی)"},
    "Photo": {"ps": "عکس", "fa": "عکس"},
    "Code": {"ps": "کوډ", "fa": "کد"},
    "Name": {"ps": "نوم", "fa": "نام"},
    "Status": {"ps": "حالت", "fa": "وضعیت"},
    "Not set": {"ps": "نه دی ټاکل شوی", "fa": "تعیین نشده"},
    "Student details": {"ps": "د زده‌کوونکي معلومات", "fa": "مشخصات شاگرد"},
    "Add a profile photo": {"ps": "د پروفایل عکس اضافه کړه", "fa": "افزودن عکس پروفایل"},
    "Choose photo…": {"ps": "عکس وټاکه…", "fa": "انتخاب عکس…"},
    "Enter": {"ps": "وارد کړه", "fa": "وارد کردن"},
    "Search code, name, father name, phone…": {
        "ps": "د کوډ، نوم، پلار نوم، تلیفون له مخې لټون…",
        "fa": "جستجوی کد، نام، نام پدر، تلفون…",
    },
    "Include inactive": {"ps": "غیر فعال هم شامل کړه", "fa": "شامل کردن غیرفعال"},
    "Add student": {"ps": "زده‌کوونکی اضافه کړه", "fa": "افزودن شاگرد"},
    "Edit selected": {"ps": "ټاکل شوی سم کړه", "fa": "ویرایش انتخاب‌شده"},
    "Deactivate": {"ps": "غیر فعال کړه", "fa": "غیرفعال کردن"},
    "Guardians / courses": {"ps": "سرپرستان / کورسونه", "fa": "سرپرستان / کورس‌ها"},
    "Fee management": {"ps": "د فیس مدیریت", "fa": "مدیریت فیس"},
    "Programs / Courses": {"ps": "پروګرامونه / کورسونه", "fa": "برنامه‌ها / کورس‌ها"},
    "Center Financial Overview": {"ps": "د مرکز مالي کتنه", "fa": "نمای مالی مرکز"},
    "Monthly closing": {"ps": "میاشتنی بندول", "fa": "بستن ماهانه"},
    "Backup / restore": {"ps": "بیک اپ / بیرته راوستل", "fa": "پشتیبان‌گیری / بازیابی"},
    "Select student": {"ps": "زده‌کوونکی وټاکه", "fa": "انتخاب شاگرد"},
    "Choose a student first.": {"ps": "لومړی یو زده‌کوونکی وټاکه.", "fa": "اول یک شاگرد انتخاب کنید."},
    "Check the form": {"ps": "فورم وګوره", "fa": "فورم را بررسی کنید"},
    "Cannot save": {"ps": "نه شي ساتل کېدای", "fa": "ذخیره نمی‌شود"},
    "Deactivate student?": {"ps": "زده‌کوونکی غیر فعال شي؟", "fa": "شاگرد غیرفعال شود؟"},
    "Cannot deactivate": {"ps": "نه شي غیر فعال کېدای", "fa": "غیرفعال نمی‌شود"},
    "Choose action": {"ps": "کار وټاکه", "fa": "انتخاب کار"},
    "Create backup": {"ps": "بیک اپ جوړ کړه", "fa": "ایجاد پشتیبان"},
    "Restore backup": {"ps": "بیک اپ بیرته راوسته", "fa": "بازیابی پشتیبان"},
    "Save AMS backup": {"ps": "د AMS بیک اپ وساته", "fa": "ذخیره پشتیبان AMS"},
    "Choose AMS backup": {"ps": "د AMS بیک اپ وټاکه", "fa": "انتخاب پشتیبان AMS"},
    "Backup complete": {"ps": "بیک اپ بشپړ شو", "fa": "پشتیبان‌گیری کامل شد"},
    "Backup failed": {"ps": "بیک اپ ناکام شو", "fa": "پشتیبان‌گیری ناکام شد"},
    "Restore complete": {"ps": "بیرته راوستل بشپړ شو", "fa": "بازیابی کامل شد"},
    "Restore failed": {"ps": "بیرته راوستل ناکام شو", "fa": "بازیابی ناکام شد"},
    "Restart AMS to use the restored data.": {"ps": "د بیرته راوستل شویو معلوماتو لپاره AMS بیا پیل کړه.", "fa": "برای استفاده از داده‌های بازیابی‌شده AMS را دوباره راه‌اندازی کنید."},
    "This replaces the local database and photo/audio files. Continue?": {
        "ps": "دا محلي ډاټابېس او د عکس/غږ فایلونه بدلوي. دوام ورکړو؟",
        "fa": "این دادگان محلی و فایل‌های عکس/صدا را جایگزین می‌کند. ادامه می‌دهید؟",
    },
    # ---------------------------------------------------------------- fee window
    "AMS — Fee Management": {"ps": "AMS — د فیس مدیریت", "fa": "AMS — مدیریت فیس"},
    "New academic year": {"ps": "نوی تعلیمي کال", "fa": "سال تعلیمی جدید"},
    "New fee plan": {"ps": "نوی د فیس پلان", "fa": "پلان فیس جدید"},
    "New fee version": {"ps": "نوی د فیس نسخه", "fa": "نسخه فیس جدید"},
    "Add fee component": {"ps": "د فیس برخه اضافه کړه", "fa": "افزودن جزء فیس"},
    "Assign plan": {"ps": "پلان وټاکه", "fa": "تخصیص پلان"},
    "Generate monthly charges": {"ps": "میاشتني چارجونه جوړ کړه", "fa": "تولید چارج‌های ماهانه"},
    "Record payment": {"ps": "تادیه ثبت کړه", "fa": "ثبت پرداخت"},
    "Add discount": {"ps": "تخفیف اضافه کړه", "fa": "افزودن تخفیف"},
    "Student Code": {"ps": "د زده‌کوونکي کوډ", "fa": "کد شاگرد"},
    "Student": {"ps": "زده‌کوونکی", "fa": "شاگرد"},
    "Father": {"ps": "پلار", "fa": "پدر"},
    "Year": {"ps": "کال", "fa": "سال"},
    "Month": {"ps": "میاشت", "fa": "ماه"},
    "Due": {"ps": "د وخت", "fa": "موعد"},
    "Charge": {"ps": "چارج", "fa": "چارج"},
    "Balance / Status": {"ps": "بیلانس / حالت", "fa": "باقی / وضعیت"},
    "Fee operation failed": {"ps": "د فیس عملیات ناکام شو", "fa": "عملیات فیس ناکام شد"},
    "Total due": {"ps": "ټول د وخت", "fa": "مجموع موعد"},
    "Discounts": {"ps": "تخفیفونه", "fa": "تخفیف‌ها"},
    "Paid": {"ps": "ورکړل شوی", "fa": "پرداخت‌شده"},
    "Balance": {"ps": "بیلانس", "fa": "باقی"},
    "Unallocated credit": {"ps": "نه ټاکل شوی اعتبار", "fa": "اعتبار تخصیص‌نیافته"},
    "Students": {"ps": "زده‌کوونکي", "fa": "شاگردان"},
    "Academic year": {"ps": "تعلیمي کال", "fa": "سال تعلیمی"},
    "Name, e.g. 1405": {"ps": "نوم، لکه ۱۴۰۵", "fa": "نام، مثلاً ۱۴۰۵"},
    "Start date (YYYY-MM-DD)": {"ps": "د پیل نېټه (YYYY-MM-DD)", "fa": "تاریخ شروع (YYYY-MM-DD)"},
    "End date (YYYY-MM-DD)": {"ps": "د پای نېټه (YYYY-MM-DD)", "fa": "تاریخ ختم (YYYY-MM-DD)"},
    "Activate year?": {"ps": "کال فعال شي؟", "fa": "سال فعال شود؟"},
    "Make this the active academic year?": {"ps": "دا فعال تعلیمي کال وټاکو؟", "fa": "این سال به عنوان سال تعلیمی فعال تعیین شود؟"},
    "Fee plan": {"ps": "د فیس پلان", "fa": "پلان فیس"},
    "Plan name": {"ps": "د پلان نوم", "fa": "نام پلان"},
    "Grade/program (optional)": {"ps": "درجه/پروګرام (اختیاري)", "fa": "صنف/برنامه (اختیاری)"},
    "Base fee version": {"ps": "بنسټیزه د فیس نسخه", "fa": "نسخه پایه فیس"},
    "Effective first day YYYY-MM-DD": {"ps": "د پلي کېدو لومړۍ نېټه YYYY-MM-DD", "fa": "اولین روز اعتبار YYYY-MM-DD"},
    "Approved by": {"ps": "تصویب کوونکی", "fa": "تصویب‌کننده"},
    "Fee component": {"ps": "د فیس برخه", "fa": "جزء فیس"},
    "Name (tuition, transport…)": {"ps": "نوم (فيس، ترانسپورت…)", "fa": "نام (شهریه، ترانسپورت…)"},
    "Amount": {"ps": "مقدار", "fa": "مبلغ"},
    "Frequency": {"ps": "تکرار", "fa": "تکرار"},
    "Billing frequency": {"ps": "د چارج فریکونسي", "fa": "تکرار چارج"},
    "Student fee assignment": {"ps": "د زده‌کوونکي فیس ټاکنه", "fa": "تخصیص فیس شاگرد"},
    "Assignment": {"ps": "ټاکنه", "fa": "تخصیص"},
    "First billing month (1–12)": {"ps": "لومړۍ د چارج میاشت (1–12)", "fa": "اولین ماه چارج (1–12)"},
    "Last billing month (1–12)": {"ps": "ورېرۍ د چارج میاشت (1–12)", "fa": "آخرین ماه چارج (1–12)"},
    "Monthly amount override (blank uses plan component amount)": {
        "ps": "میاشتنی مقدار بدلون (خالي = د پلان مقدار)",
        "fa": "مبلغ ماهانه جایگزین (خالی = مبلغ پلان)",
    },
    "Generate charges": {"ps": "چارجونه جوړ کړه", "fa": "تولید چارج‌ها"},
    "Billing calendar year": {"ps": "د چارج کال", "fa": "سال میلادی چارج"},
    "Select charge": {"ps": "چارج وټاکه", "fa": "انتخاب چارج"},
    "Choose a fee charge first.": {"ps": "لومړی یو فیس چارج وټاکه.", "fa": "اول یک چارج فیس انتخاب کنید."},
    "Receive payment": {"ps": "تادیه واخله", "fa": "دریافت پرداخت"},
    "Payment method": {"ps": "د تادیې طریقه", "fa": "روش پرداخت"},
    "Method": {"ps": "طریقه", "fa": "روش"},
    "Receipt": {"ps": "رسید", "fa": "رسید"},
    "Discount": {"ps": "تخفیف", "fa": "تخفیف"},
    "Reason": {"ps": "دلیل", "fa": "دلیل"},
    "Approver name": {"ps": "د تصویب کوونکي نوم", "fa": "نام تصویب‌کننده"},
    "Cash": {"ps": "نغدي", "fa": "نقدی"},
    "Bank": {"ps": "بانک", "fa": "بانک"},
    "Mobile": {"ps": "موبایل", "fa": "موبایل"},
    "Monthly": {"ps": "میاشتنی", "fa": "ماهانه"},
    "One time": {"ps": "یو ځل", "fa": "یکباره"},
    # ---------------------------------------------------------------- finance window
    "Read-only Center Financial Overview for daily/monthly/custom date ranges.": {"ps": "د مرکز مالي کتنه له نېټې سره", "fa": "نمای مالی مرکز"},
    "From": {"ps": "له", "fa": "از"},
    "Through": {"ps": "تر", "fa": "تا"},
    "Refresh report": {"ps": "راپور تازه کړه", "fa": "تازه‌سازی گزارش"},
    "Confirmed fee payments": {"ps": "تایید شوې د فیسی تادیات", "fa": "پرداخت‌های تأییدشده فیس"},
    "Paid refunds": {"ps": "ورکړل شوې بیرته تادیات", "fa": "بازپرداخت‌های پرداخت‌شده"},
    "Other income": {"ps": "بل عاید", "fa": "درآمد دیگر"},
    "Approved expenses": {"ps": "تصویب شوې لګښتونه", "fa": "مصارف تأییدشده"},
    "Approved teacher salary": {"ps": "تصویب شوی د ښوونکو معاش", "fa": "معاش تأییدشده معلمان"},
    "Net profit / loss": {"ps": "خالص ګټه / زیان", "fa": "سود / زیان خالص"},
    "Combined cash + bank balance": {"ps": "ټول نغدي + بانکي بیلانس", "fa": "موجودی مجموع نقدی + بانک"},
    "Financial report": {"ps": "مالي راپور", "fa": "گزارش مالی"},
    # ---------------------------------------------------------------- monthly closing
    "PySide6 monthly financial closing, reopen, correction and audit-history window.": {"ps": "د میاشتني مالي بندولو، بیا پرانیستلو، اصلاحاتو او audit کړکۍ", "fa": "پنجره بستن ماهانه مالی، بازگشایی، اصلاح و تاریخچه ممیزی"},
    "AMS — Monthly Financial Closing": {"ps": "AMS — میاشتنی مالي بندول", "fa": "AMS — بستن ماهانه مالی"},
    "New month period": {"ps": "نوی میاشتنی موده", "fa": "دوره ماه جدید"},
    "Submit for review": {"ps": "د کتنې لپاره وسپاره", "fa": "ارسال برای بررسی"},
    "Close month…": {"ps": "میاشت وبنده…", "fa": "بستن ماه…"},
    "Reopen month…": {"ps": "میاشت بیرته پرانیزه…", "fa": "بازگشایی ماه…"},
    "Post correction…": {"ps": "اصلاح ثبت کړه…", "fa": "ثبت اصلاح…"},
    "Set up administrator…": {"ps": "ادمین تنظیم کړه…", "fa": "تنظیم مدیر…"},
    "Refresh": {"ps": "تازه کړه", "fa": "تازه‌سازی"},
    "Periods": {"ps": "موده‌ګانې", "fa": "دوره‌ها"},
    "Adjustments / reversals": {"ps": "اصلاحات / بیاګرځول", "fa": "اصلاحات / برگشت‌ها"},
    "Close snapshots": {"ps": "د بندولو سنیپ شاټونه", "fa": "عکس‌های لحظه‌ای بستن"},
    "Reopen history": {"ps": "د بیا پرانیستلو تاریخچه", "fa": "تاریخچه بازگشایی"},
    "ID": {"ps": "ID", "fa": "ID"},
    "Start": {"ps": "پیل", "fa": "شروع"},
    "End": {"ps": "پای", "fa": "ختم"},
    "Generation": {"ps": "نسل", "fa": "نسل"},
    "Reopens": {"ps": "بیا پرانیستل", "fa": "بازگشایی‌ها"},
    "Closed at": {"ps": "د بندولو وخت", "fa": "زمان بستن"},
    "Type": {"ps": "ډول", "fa": "نوع"},
    "Target": {"ps": "هدف", "fa": "هدف"},
    "Ledger": {"ps": "لیجر", "fa": "دفتر"},
    "Amount (AFN)": {"ps": "مقدار (AFN)", "fa": "مبلغ (AFN)"},
    "Closed period": {"ps": "بنده موده", "fa": "دوره بسته"},
    "Posting period": {"ps": "ثبت موده", "fa": "دوره ثبت"},
    "Posted on": {"ps": "د ثبت نېټه", "fa": "تاریخ ثبت"},
    "Period": {"ps": "موده", "fa": "دوره"},
    "Fee income": {"ps": "د فیسی عاید", "fa": "درآمد فیس"},
    "Expenses": {"ps": "لګښتونه", "fa": "مصارف"},
    "Profit / loss": {"ps": "ګټه / زیان", "fa": "سود / زیان"},
    "Cash + bank": {"ps": "نغدي + بانک", "fa": "نقدی + بانک"},
    "Snapshot hash": {"ps": "د سنیپ شاټ هش", "fa": "هش عکس لحظه‌ای"},
    "Reopened at": {"ps": "د بیا پرانیستلو وخت", "fa": "زمان بازگشایی"},
    "Administrator": {"ps": "ادمین", "fa": "مدیر"},
    "Administrator username": {"ps": "د ادمین کارن نوم", "fa": "نام کاربری مدیر"},
    "Administrator password": {"ps": "د ادمین پټنوم", "fa": "رمز عبور مدیر"},
    "Administrator setup": {"ps": "ادمین تنظیم", "fa": "تنظیم مدیر"},
    "Password (minimum 8 characters)": {"ps": "پټنوم (لږ تر لږه ۸ توري)", "fa": "رمز عبور (حداقل ۸ حرف)"},
    "An administrator account already exists.": {"ps": "ادمین اکانت لا جوړ دی.", "fa": "حساب مدیر از قبل وجود دارد."},
    "Reopen closed month": {"ps": "بنده میاشت بیرته پرانیزه", "fa": "بازگشایی ماه بسته"},
    "Documented reason for reopening": {"ps": "د بیا پرانیستلو دلیل", "fa": "دلیل مستند بازگشایی"},
    "Close month — authorize": {"ps": "میاشت وبنده — اجازه", "fa": "بستن ماه — تأیید"},
    "Reopen month — authorize": {"ps": "میاشت بیرته پرانیزه — اجازه", "fa": "بازگشایی ماه — تأیید"},
    "Post correction — authorize": {"ps": "اصلاح ثبت کړه — اجازه", "fa": "ثبت اصلاح — تأیید"},
    "New month": {"ps": "نوی میاشت", "fa": "ماه جدید"},
    "First day (YYYY-MM-DD)": {"ps": "لومړۍ ورځ (YYYY-MM-DD)", "fa": "روز اول (YYYY-MM-DD)"},
    "Last day (YYYY-MM-DD)": {"ps": "ورېرۍ ورځ (YYYY-MM-DD)", "fa": "روز آخر (YYYY-MM-DD)"},
    "Correction": {"ps": "اصلاح", "fa": "اصلاح"},
    "Target record type": {"ps": "د هدف ریکارډ ډول", "fa": "نوع رکورد هدف"},
    "Target record ID": {"ps": "د هدف ریکارډ ID", "fa": "شناسه رکورد هدف"},
    "Correction type": {"ps": "د اصلاح ډول", "fa": "نوع اصلاح"},
    "Signed amount in AFN (negative reduces)": {"ps": "مقدار په AFN (منفي = کموي)", "fa": "مبلغ AFN (منفی = کاهش)"},
    "Approved by (name)": {"ps": "تصویب کوونکی (نوم)", "fa": "تصویب‌کننده (نام)"},
    "Posting date in an open period (YYYY-MM-DD)": {"ps": "د ثبت نېټه په خلاصه موده کې (YYYY-MM-DD)", "fa": "تاریخ ثبت در دوره باز (YYYY-MM-DD)"},
    "Select period": {"ps": "موده وټاکه", "fa": "انتخاب دوره"},
    "Choose a financial period first.": {"ps": "لومړی یوه مالي موده وټاکه.", "fa": "اول یک دوره مالی انتخاب کنید."},
    "not configured": {"ps": "نه دی تنظیم شوی", "fa": "تنظیم نشده"},
    "Closed months stay locked until an authorized administrator reopens them.": {
        "ps": "بندې میاشتې بندې پاتې کېږي ترڅو مجاز ادمین یې بیرته پرانیزي.",
        "fa": "ماه‌های بسته قفل می‌مانند تا مدیر مجاز آن‌ها را بازگشایی کند.",
    },
    # ---------------------------------------------------------------- program/course
    "Programs, Courses and Offerings": {"ps": "پروګرامونه، کورسونه او وړاندیزونه", "fa": "برنامه‌ها، کورس‌ها و دوره‌ها"},
    "Programs": {"ps": "پروګرامونه", "fa": "برنامه‌ها"},
    "Courses": {"ps": "کورسونه", "fa": "کورس‌ها"},
    "Offerings": {"ps": "وړاندیزونه", "fa": "دوره‌های ارائه‌شده"},
    "Program": {"ps": "پروګرام", "fa": "برنامه"},
    "Course": {"ps": "کورس", "fa": "کورس"},
    "Offering": {"ps": "وړاندیز", "fa": "دوره"},
    "Category": {"ps": "کټګوري", "fa": "دسته"},
    "Program category": {"ps": "د پروګرام کټګوري", "fa": "دسته برنامه"},
    "Duration": {"ps": "موده", "fa": "مدت"},
    "Unit": {"ps": "واحد", "fa": "واحد"},
    "Number": {"ps": "شمېر", "fa": "عدد"},
    "Add": {"ps": "اضافه کړه", "fa": "افزودن"},
    "Add level": {"ps": "سطح اضافه کړه", "fa": "افزودن سطح"},
    "Level": {"ps": "سطح", "fa": "سطح"},
    "Order": {"ps": "ترتیب", "fa": "ترتیب"},
    "Dates": {"ps": "نېټې", "fa": "تاریخ‌ها"},
    "Capacity": {"ps": "ظرفیت", "fa": "ظرفیت"},
    "Section": {"ps": "برخه", "fa": "بخش"},
    "Section/batch name": {"ps": "د برخې/بټچ نوم", "fa": "نام بخش/بچ"},
    "Shift": {"ps": "شفټ", "fa": "شیفت"},
    "Term": {"ps": "ټرم", "fa": "ترم"},
    "Room": {"ps": "اتاق", "fa": "اتاق"},
    "Weekday": {"ps": "د اونۍ ورځ", "fa": "روز هفته"},
    "Schedule": {"ps": "مهالوېش", "fa": "جدول زمانی"},
    "Schedule Room": {"ps": "د مهالوېش اتاق", "fa": "اتاق جدول"},
    "Assign teacher": {"ps": "ښوونکی وټاکه", "fa": "تخصیص معلم"},
    "Set fee plan": {"ps": "د فیس پلان وټاکه", "fa": "تعیین پلان فیس"},
    "New shift": {"ps": "نوی شفټ", "fa": "شیفت جدید"},
    "New term": {"ps": "نوی ټرم", "fa": "ترم جدید"},
    "New room": {"ps": "نوی اتاق", "fa": "اتاق جدید"},
    "Teacher": {"ps": "ښوونکی", "fa": "معلم"},
    "Fee version": {"ps": "د فیس نسخه", "fa": "نسخه فیس"},
    "Unlimited": {"ps": "بې محدودیت", "fa": "نامحدود"},
    "None": {"ps": "هیڅ", "fa": "هیچ"},
    "Active": {"ps": "فعال", "fa": "فعال"},
    "Inactive": {"ps": "غیر فعال", "fa": "غیرفعال"},
    "Cannot complete action": {"ps": "کار بشپړ نه شو", "fa": "عملیات تکمیل نشد"},
    "Saturday": {"ps": "شنبه", "fa": "شنبه"},
    "Sunday": {"ps": "یکشنبه", "fa": "یکشنبه"},
    "Monday": {"ps": "دوشنبه", "fa": "دوشنبه"},
    "Tuesday": {"ps": "سه‌شنبه", "fa": "سه‌شنبه"},
    "Wednesday": {"ps": "چهارشنبه", "fa": "چهارشنبه"},
    "Thursday": {"ps": "پنجشنبه", "fa": "پنجشنبه"},
    "Friday": {"ps": "جمعه", "fa": "جمعه"},
    "Label (e.g. Morning)": {"ps": "لیبل (لکه سهار)", "fa": "برچسب (مثلاً صبح)"},
    "Start HH:MM": {"ps": "پیل HH:MM", "fa": "شروع HH:MM"},
    "End HH:MM": {"ps": "پای HH:MM", "fa": "ختم HH:MM"},
    "Start YYYY-MM-DD": {"ps": "پیل YYYY-MM-DD", "fa": "شروع YYYY-MM-DD"},
    "End YYYY-MM-DD": {"ps": "پای YYYY-MM-DD", "fa": "ختم YYYY-MM-DD"},
    "End YYYY-MM-DD (optional)": {"ps": "پای YYYY-MM-DD (اختیاري)", "fa": "ختم YYYY-MM-DD (اختیاری)"},
    "Valid from YYYY-MM-DD": {"ps": "له YYYY-MM-DD څخه معتبر", "fa": "معتبر از YYYY-MM-DD"},
    "Valid to YYYY-MM-DD (optional)": {"ps": "تر YYYY-MM-DD (اختیاري)", "fa": "معتبر تا YYYY-MM-DD (اختیاری)"},
    "Capacity (0 unspecified)": {"ps": "ظرفیت (0 = نامعلوم)", "fa": "ظرفیت (0 = نامشخص)"},
    "Capacity (0 unlimited)": {"ps": "ظرفیت (0 = بې محدودیت)", "fa": "ظرفیت (0 = نامحدود)"},
    "Select a Program first.": {"ps": "لومړی یو پروګرام وټاکه.", "fa": "اول یک برنامه انتخاب کنید."},
    "Select a Course first.": {"ps": "لومړی یو کورس وټاکه.", "fa": "اول یک کورس انتخاب کنید."},
    "Select an Offering first.": {"ps": "لومړی یو وړاندیز وټاکه.", "fa": "اول یک دوره انتخاب کنید."},
    "Choose": {"ps": "وټاکه", "fa": "انتخاب کنید"},
    # ---------------------------------------------------------------- relations window
    "Student guardian and course enrollment dialog.": {"ps": "د زده‌کوونکي سرپرست او کورس ټاکنې کړکۍ", "fa": "پنجره سرپرست و ثبت‌نام کورس شاگرد"},
    "Guardians and courses": {"ps": "سرپرستان او کورسونه", "fa": "سرپرستان و کورس‌ها"},
    "Select a student to manage relationships": {"ps": "د اړیکو مدیریت لپاره زده‌کوونکی وټاکه", "fa": "برای مدیریت روابط یک شاگرد انتخاب کنید"},
    "Add and link guardian": {"ps": "سرپرست اضافه او وصل کړه", "fa": "افزودن و وصل سرپرست"},
    "Create program": {"ps": "پروګرام جوړ کړه", "fa": "ایجاد برنامه"},
    "Enroll in Offering": {"ps": "په وړاندیز کې نوم لیکنه", "fa": "ثبت‌نام در دوره"},
    "Legacy enroll by Program": {"ps": "د پروګرام له مخې نوم لیکنه", "fa": "ثبت‌نام بر اساس برنامه"},
    "View relationships": {"ps": "اړیکې وګوره", "fa": "مشاهده روابط"},
    "Full name": {"ps": "بشپړ نوم", "fa": "نام کامل"},
    "Primary phone": {"ps": "اصلي تلیفون", "fa": "تلفون اصلی"},
    "Relationship (Father/Mother/Uncle…)": {"ps": "اړیکه (پلار/مور/کاکا…)", "fa": "رابطه (پدر/مادر/کاکا…)"},
    "Primary guardian?": {"ps": "اصلي سرپرست؟", "fa": "سرپرست اصلی؟"},
    "Set as primary guardian?": {"ps": "د اصلي سرپرست په توګه وټاکو؟", "fa": "به عنوان سرپرست اصلی تعیین شود؟"},
    "Guardian": {"ps": "سرپرست", "fa": "سرپرست"},
    "Guardian linked.": {"ps": "سرپرست وصل شو.", "fa": "سرپرست وصل شد."},
    "Program name": {"ps": "د پروګرام نوم", "fa": "نام برنامه"},
    "Plan/level (optional)": {"ps": "پلان/سطح (اختیاري)", "fa": "پلان/سطح (اختیاری)"},
    "Program created.": {"ps": "پروګرام جوړ شو.", "fa": "برنامه ایجاد شد."},
    "Enrollment": {"ps": "نوم لیکنه", "fa": "ثبت‌نام"},
    "Choose program": {"ps": "پروګرام وټاکه", "fa": "برنامه را انتخاب کنید"},
    "Choose active Offering": {"ps": "فعال وړاندیز وټاکه", "fa": "دوره فعال را انتخاب کنید"},
    "Student enrolled.": {"ps": "زده‌کوونکی نوم لیکل شو.", "fa": "شاگرد ثبت‌نام شد."},
    "Enrollment saved": {"ps": "نوم لیکنه وساتل شو", "fa": "ثبت‌نام ذخیره شد"},
    "Cannot enroll": {"ps": "نوم لیکنه نه شي کېدای", "fa": "ثبت‌نام نمی‌شود"},
    "Could not save": {"ps": "نه شي ساتل کېدای", "fa": "ذخیره نشد"},
    "Saved": {"ps": "وساتل شو", "fa": "ذخیره شد"},
    "No Offerings": {"ps": "هیڅ وړاندیز نشته", "fa": "هیچ دوره‌ای نیست"},
    "Create an active Offering and set its fee plan first.": {
        "ps": "لومړی یو فعال وړاندیز جوړ کړه او د فیس پلان یې وټاکه.",
        "fa": "اول یک دوره فعال ایجاد کرده و پلان فیس آن را تعیین کنید.",
    },
    "Student relationships": {"ps": "د زده‌کوونکي اړیکې", "fa": "روابط شاگرد"},
    "No relationships recorded.": {"ps": "هیڅ اړیکې نه دي ثبت شوې.", "fa": "هیچ رابطه‌ای ثبت نشده."},
    "Select the student first.": {"ps": "لومړی زده‌کوونکی وټاکه.", "fa": "اول شاگرد را انتخاب کنید."},
    "Choose student": {"ps": "زده‌کوونکی وټاکه", "fa": "شاگرد را انتخاب کنید"},
    # ---------------------------------------------------------------- shared
    "Save": {"ps": "وساته", "fa": "ذخیره"},
    "Cancel": {"ps": "لغوه", "fa": "لغو"},
    "Continue": {"ps": "دوام", "fa": "ادامه"},
    "Yes": {"ps": "هو", "fa": "بله"},
    "No": {"ps": "نه", "fa": "نه"},
    "All": {"ps": "ټول", "fa": "همه"},
    "Close": {"ps": "بنده", "fa": "بستن"},
    "Theme": {"ps": "رنګونه", "fa": "پوسته"},
    "Light": {"ps": "سپین", "fa": "روشن"},
    "Dark": {"ps": "توره", "fa": "تیره"},
    "System": {"ps": "د سیستم", "fa": "سیستم"},
    "Charge not found.": {"ps": "چارج ونه موندل شو.", "fa": "چارج پیدا نشد."},
    "Choose {label}": {"ps": "{label} وټاکه", "fa": "{label} را انتخاب کنید"},
    "Date of birth was selected; choose a date or untick it.": {
        "ps": "د زوکړې نېټه ټاکل شوې؛ نېټه وټاکه یا ټیک لیرې کړه.",
        "fa": "تاریخ تولد انتخاب شده؛ تاریخ را انتخاب کنید یا تیک را بردارید.",
    },
    "Gender was selected; choose a value or untick it.": {
        "ps": "جنسیت ټاکل شوی؛ یو ارزښت وټاکه یا ټیک لیرې کړه.",
        "fa": "جنسیت انتخاب شده؛ یک مقدار انتخاب کنید یا تیک را بردارید.",
    },
    "Photo was selected; choose an image or untick it.": {
        "ps": "عکس ټاکل شوی؛ یو عکس وټاکه یا ټیک لیرې کړه.",
        "fa": "عکس انتخاب شده؛ یک تصویر انتخاب کنید یا تیک را بردارید.",
    },
    "End date YYYY-MM-DD (optional)": {"ps": "د پای نېټه YYYY-MM-DD (اختیاري)", "fa": "تاریخ ختم YYYY-MM-DD (اختیاری)"},
    "Start date YYYY-MM-DD": {"ps": "د پیل نېټه YYYY-MM-DD", "fa": "تاریخ شروع YYYY-MM-DD"},
    "Enrollment {id} saved. It is now available for teacher assignment; no teacher was assigned automatically.": {
        "ps": "نوم لیکنه {id} وساتل شو. اوس د ښوونکي ټاکلو لپاره چمتو ده؛ هیڅ ښوونکی پخپله نه دی ټاکل شوی.",
        "fa": "ثبت‌نام {id} ذخیره شد. اکنون برای تخصیص معلم آماده است؛ هیچ معلمی به‌طور خودکار تخصیص نیافت.",
    },
    "No {label} records exist; create one first.": {
        "ps": "د {label} ریکارډ نه شته؛ لومړی یو جوړ کړه.",
        "fa": "رکورد {label} وجود ندارد؛ ابتدا یکی ایجاد کنید.",
    },
    "Generated": {"ps": "جوړ شول", "fa": "تولید شد"},
    "Password (minimum {count} characters)": {
        "ps": "پټنوم (لږ تر لږه {count} توري)",
        "fa": "رمز عبور (حداقل {count} حرف)",
    },
    "Overdue": {"ps": "ناوخته", "fa": "معوق"},
    "Partial": {"ps": "نیمګړی", "fa": "ناقص"},
    "Unpaid": {"ps": "نه ورکړل شوی", "fa": "پرداخت‌نشده"},
    "Waived": {"ps": "بخش شوی", "fa": "بخشیده‌شده"},
    "primary": {"ps": "اصلي", "fa": "اصلی"},
    "Click to switch language: English / Pashto / Dari": {
        "ps": "د ژبې بدلولو لپاره کلیک وکړه: پښتو / دري / انګلیسي",
        "fa": "برای تغییر زبان کلیک کنید: دری / پشتو / انگلیسی",
    },
    "Click to switch between light and dark theme": {
        "ps": "د سپین او تور رنګ ترمنځ بدلولو لپاره کلیک وکړه",
        "fa": "برای تغییر بین پوسته روشن و تیره کلیک کنید",
    },
    "admin #{id}": {"ps": "ادمین #{id}", "fa": "مدیر #{id}"},
    "OPEN": {"ps": "خلاص", "fa": "باز"},
    "CLOSED": {"ps": "بند", "fa": "بسته"},
    "REVIEW": {"ps": "کتنه", "fa": "بررسی"},
    "ADJUSTMENT": {"ps": "اصلاح", "fa": "اصلاح"},
    "REVERSAL": {"ps": "بیاګرځول", "fa": "برگشت"},
    "Enter {field}": {"ps": "{field} وارد کړه", "fa": "{field} را وارد کنید"},
    "{field} was selected; enter a value or untick it.": {
        "ps": "{field} ټاکل شوی؛ یو مقدار ولیکه یا ټیک لیرې کړه.",
        "fa": "{field} انتخاب شده؛ یک مقدار وارد کنید یا تیک را بردارید.",
    },
    "Mark {code} inactive?": {"ps": "{code} غیر فعال کړو؟", "fa": "{code} غیرفعال شود؟"},
    "Saved backup to {path}": {
        "ps": "بیک اپ دلته وساتل شو: {path}",
        "fa": "پشتیبان در اینجا ذخیره شد: {path}",
    },
    "Choose student photo": {"ps": "د زده‌کوونکي عکس وټاکه", "fa": "انتخاب عکس شاگرد"},
}


def set_language(code: str) -> str:
    """Select the active UI language; unsupported values fall back to English."""
    global _active_language
    _active_language = code if code in LANGUAGE_NAMES else DEFAULT_LANGUAGE
    return _active_language


def get_language() -> str:
    return _active_language


def next_language(code: str | None = None) -> str:
    """Return the next language in the English -> Pashto -> Dari cycle."""
    order = ("en", "ps", "fa")
    current = code or _active_language
    try:
        return order[(order.index(current) + 1) % len(order)]
    except ValueError:
        return DEFAULT_LANGUAGE


def language_name(code: str | None = None) -> str:
    return LANGUAGE_NAMES.get(code or _active_language, LANGUAGE_NAMES[DEFAULT_LANGUAGE])


def is_rtl(code: str | None = None) -> bool:
    return (code or _active_language) in RTL_LANGUAGES


def apply_language(app) -> None:
    """Apply right-to-left or left-to-right layout to the whole QApplication."""
    if app is None:
        return
    try:
        from PySide6.QtCore import Qt
    except ImportError:
        return
    app.setLayoutDirection(Qt.RightToLeft if is_rtl() else Qt.LeftToRight)


def t(key: str) -> str:
    """Translate an English key to the active language (English passthrough)."""
    if _active_language == "en":
        return key
    return TRANSLATIONS.get(key, {}).get(_active_language, key)


def format_count(template: str, **values) -> str:
    """Replace `{name}` placeholders in a translated template."""
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template


# --------------------------------------------------------------------------- settings storage
def load_language() -> str:
    """Read the saved UI language from app_settings (defaults to English)."""
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    from app import database

    row = None
    with suppress(SQLAlchemyError, OSError, ImportError), database.SessionLocal() as db:
        row = db.execute(
            text("SELECT value FROM app_settings WHERE key = :key"), {"key": LANGUAGE_SETTING_KEY}
        ).first()
    if row and row[0] in LANGUAGE_NAMES:
        return row[0]
    return DEFAULT_LANGUAGE


def save_language(code: str) -> None:
    """Persist the chosen UI language in app_settings; ignore storage errors."""
    if code not in LANGUAGE_NAMES:
        return
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    from app import database

    with suppress(SQLAlchemyError, OSError), database.SessionLocal.begin() as db:
        db.execute(
            text(
                "INSERT INTO app_settings (key, value) VALUES (:key, :value) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"key": LANGUAGE_SETTING_KEY, "value": code},
        )


def settings_context(session_factory=None):
    """Return a session context manager for settings; tests can pass a factory."""
    return nullcontext() if session_factory is None else session_factory()
