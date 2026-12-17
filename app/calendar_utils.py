"""Pure-Python Gregorian <-> Solar Hijri (Afghan Shamsi) calendar utilities.

Storage policy (Phase 3 — Afghan Calendar Strategy):
- All database DATE / TIMESTAMP columns remain unambiguous ISO-8601 Gregorian
  (`YYYY-MM-DD` / ISO datetime) so SQLite triggers, period ranges, sorting,
  and audit timestamps never mix calendar systems.
- Solar Hijri (Shamsi) year/month/day values are computed strictly for display,
  Afghan academic-year reporting, and user date-entry conversion.
- Never silently reinterpret historical Gregorian month numbers (1..12) as
  Solar Hijri months (1=Hamal .. 12=Hut) or vice versa.
"""
from __future__ import annotations

from datetime import date, datetime

# (English/Latin transliteration, Dari/Persian, Pashto)
SOLAR_HIJRI_MONTHS: tuple[tuple[str, str, str], ...] = (
    ("Hamal", "حمل", "وری"),
    ("Sawr", "ثور", "غویی"),
    ("Jawza", "جوزا", "غبرګولی"),
    ("Saratan", "سرطان", "چنګاښ"),
    ("Asad", "اسد", "زمری"),
    ("Sonbola", "سنبله", "وږی"),
    ("Mizan", "میزان", "تله"),
    ("Aqrab", "عقرب", "لړم"),
    ("Qaws", "قوس", "لیندۍ"),
    ("Jadi", "جدی", "مرغومی"),
    ("Dalwa", "دلو", "سلواغه"),
    ("Hut", "حوت", "کب"),
)

# Typical Afghan cold-region school/academy academic year spans 10 active months:
# Hamal (1) through Qaws (9) / Jadi (10), with winter break following.
AFGHAN_ACADEMIC_MONTH_COUNT = 10

_BREAKS = (
    -61, 9, 38, 199, 426, 686, 756, 818, 1111, 1181, 1210,
    1635, 2060, 2097, 2192, 2262, 2324, 2394, 2456, 3178,
)


def _div(a: int, b: int) -> int:
    """Truncating integer division toward zero (matches Borkowski's C/JS reference)."""
    return a // b if (a >= 0) == (b >= 0) else -((-a) // b) if b > 0 else -(a // (-b))


def _mod(a: int, b: int) -> int:
    """Remainder matching truncating division toward zero."""
    return a - _div(a, b) * b


def _jal_cal(jy: int) -> tuple[int, int, int]:
    """Compute (leap_status, gy, march_day) for a Solar Hijri year (Borkowski)."""
    bl = len(_BREAKS)
    gy = jy + 621
    leap_j = -14
    jp = _BREAKS[0]
    if jy < jp or jy >= _BREAKS[bl - 1]:
        raise ValueError(f"Solar Hijri year out of supported range: {jy}")
    jump = 0
    for i in range(1, bl):
        jm = _BREAKS[i]
        jump = jm - jp
        if jy < jm:
            break
        leap_j = leap_j + _div(jump, 33) * 8 + _div(_mod(jump, 33), 4)
        jp = jm
    n = jy - jp
    leap_j = leap_j + _div(n, 33) * 8 + _div(_mod(n, 33) + 3, 4)
    if _mod(jump, 33) == 4 and (jump - n) == 4:
        leap_j += 1
    leap_g = _div(gy, 4) - _div((_div(gy, 100) + 1) * 3, 4) - 150
    march = 20 + leap_j - leap_g
    if jump - n < 6:
        n = n - jump + _div(jump + 4, 33) * 33
    leap = _mod(_mod(n + 1, 33) - 1, 4)
    if leap == -1:
        leap = 4
    return leap, gy, march


def _g2d(gy: int, gm: int, gd: int) -> int:
    """Gregorian date -> Julian Day Number (exact integer arithmetic)."""
    d = (
        _div((gy + _div(gm - 8, 6) + 100100) * 1461, 4)
        + _div(153 * _mod(gm + 9, 12) + 2, 5)
        + gd
        - 34840408
    )
    return d - _div(_div(gy + 100100 + _div(gm - 8, 6), 100) * 3, 4) + 752


def _d2g(jdn: int) -> tuple[int, int, int]:
    """Julian Day Number -> Gregorian (year, month, day)."""
    j = 4 * jdn + 139361631
    j = j + _div(_div(4 * jdn + 183187720, 146097) * 3, 4) * 4 - 3908
    i = _div(_mod(j, 1461), 4) * 5 + 308
    gd = _div(_mod(i, 153), 5) + 1
    gm = _mod(_div(i, 153), 12) + 1
    gy = _div(j, 1461) - 100100 + _div(8 - gm, 6)
    return gy, gm, gd


def _j2d(jy: int, jm: int, jd: int) -> int:
    _leap, gy, march = _jal_cal(jy)
    return _g2d(gy, 3, march) + (jm - 1) * 31 - _div(jm, 7) * (jm - 7) + jd - 1


def _d2j(jdn: int) -> tuple[int, int, int]:
    gy = _d2g(jdn)[0]
    jy = gy - 621
    leap, _gy_ref, march = _jal_cal(jy)
    jdn1f = _g2d(gy, 3, march)
    k = jdn - jdn1f
    if k >= 0:
        if k <= 185:
            jm = 1 + _div(k, 31)
            jd = _mod(k, 31) + 1
            return jy, jm, jd
        k -= 186
    else:
        jy -= 1
        k += 179
        if leap == 1:
            k += 1
    jm = 7 + _div(k, 30)
    jd = _mod(k, 30) + 1
    return jy, jm, jd


def is_solar_hijri_leap_year(jy: int) -> bool:
    """Return True if Solar Hijri year `jy` has 30 days in Hut/Esfand."""
    return _jal_cal(jy)[0] == 0


def solar_hijri_month_days(jy: int, jm: int) -> int:
    """Return the exact number of days (29, 30, or 31) in Solar Hijri month `jm`."""
    if not 1 <= jm <= 12:
        raise ValueError(f"Solar Hijri month must be 1..12, got {jm}")
    if jm <= 6:
        return 31
    if jm <= 11:
        return 30
    return 30 if is_solar_hijri_leap_year(jy) else 29


def gregorian_to_solar_hijri(value: date | datetime | str) -> tuple[int, int, int]:
    """Convert a Gregorian date/datetime/ISO string to (solar_year, solar_month, solar_day)."""
    d = _parse_gregorian(value)
    return _d2j(_g2d(d.year, d.month, d.day))


def solar_hijri_to_gregorian(jy: int, jm: int, jd: int) -> date:
    """Convert a valid Solar Hijri date (jy, jm, jd) to a Python Gregorian `date`."""
    max_day = solar_hijri_month_days(jy, jm)
    if not 1 <= jd <= max_day:
        raise ValueError(f"Invalid Solar Hijri day {jd} for {jy:04d}-{jm:02d} (max {max_day})")
    gy, gm, gd = _d2g(_j2d(jy, jm, jd))
    return date(gy, gm, gd)


def solar_hijri_month_name(jm: int, language: str = "en") -> str:
    """Return Afghan Solar Hijri month name in 'en', 'fa' (Dari), or 'ps' (Pashto)."""
    if not 1 <= jm <= 12:
        raise ValueError(f"Solar Hijri month must be 1..12, got {jm}")
    en_name, fa_name, ps_name = SOLAR_HIJRI_MONTHS[jm - 1]
    if language == "fa":
        return fa_name
    if language == "ps":
        return ps_name
    return en_name


def format_solar_hijri(value: date | datetime | str, *, with_month_name: bool = False, language: str = "en") -> str:
    """Format a Gregorian date/ISO string as Solar Hijri (never silently mixing calendars)."""
    jy, jm, jd = gregorian_to_solar_hijri(value)
    if with_month_name:
        return f"{jd:02d} {solar_hijri_month_name(jm, language)} {jy:04d} SH"
    return f"{jy:04d}-{jm:02d}-{jd:02d} SH"


def format_dual_date(value: date | datetime | str, *, language: str = "en") -> str:
    """Format an unambiguous dual date string: `YYYY-MM-DD (YYYY-MM-DD SH)`."""
    d = _parse_gregorian(value)
    return f"{d.isoformat()} ({format_solar_hijri(d, language=language)})"


def solar_hijri_year_bounds(jy: int) -> tuple[date, date]:
    """Return inclusive Gregorian (start_date, end_date) for Solar Hijri year `jy`."""
    start = solar_hijri_to_gregorian(jy, 1, 1)
    end = solar_hijri_to_gregorian(jy, 12, solar_hijri_month_days(jy, 12))
    return start, end


def _parse_gregorian(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value).strip()
    if len(raw) >= 10:
        return date.fromisoformat(raw[:10])
    raise ValueError(f"Invalid Gregorian ISO date: {value!r}")
