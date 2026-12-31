"""Chinese solar and lunar holiday calendar and midnight greeting helpers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from zoneinfo import ZoneInfo

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

# Canonical Chinese lunar calendar bit table for years 1900-2100.
# bits 0..3: leap month (0 if none, 1..12 otherwise)
# bits 4..15: month lengths (bit 15 = month 1 .. bit 4 = month 12; 1 = 30d, 0 = 29d)
# bit 16: leap month length (1 = 30d, 0 = 29d)
_LUNAR_INFO = (
    0x04BD8,
    0x04AE0,
    0x0A570,
    0x054D5,
    0x0D260,
    0x0D950,
    0x16554,
    0x056A0,
    0x09AD0,
    0x055D2,
    0x04AE0,
    0x0A5B6,
    0x0A4D0,
    0x0D250,
    0x1D255,
    0x0B540,
    0x0D6A0,
    0x0ADA2,
    0x095B0,
    0x14977,
    0x04970,
    0x0A4B0,
    0x0B4B5,
    0x06A50,
    0x06D40,
    0x1AB54,
    0x02B60,
    0x09570,
    0x052F2,
    0x04970,
    0x06566,
    0x0D4A0,
    0x0EA50,
    0x06E95,
    0x05AD0,
    0x02B60,
    0x186E3,
    0x092E0,
    0x1C8D7,
    0x0C950,
    0x0D4A0,
    0x1D8A6,
    0x0B550,
    0x056A0,
    0x1A5B4,
    0x025D0,
    0x092D0,
    0x0D2B2,
    0x0A950,
    0x0B557,
    0x06CA0,
    0x0B550,
    0x15355,
    0x04DA0,
    0x0A5B0,
    0x14573,
    0x052B0,
    0x0A9A8,
    0x0E950,
    0x06AA0,
    0x0AEA6,
    0x0AB50,
    0x04B60,
    0x0AAE4,
    0x0A570,
    0x05260,
    0x0F263,
    0x0D950,
    0x05B57,
    0x056A0,
    0x096D0,
    0x04DD5,
    0x04AD0,
    0x0A4D0,
    0x0D4D4,
    0x0D250,
    0x0D558,
    0x0B540,
    0x0B6A0,
    0x195A6,
    0x095B0,
    0x049B0,
    0x0A974,
    0x0A4B0,
    0x0B27A,
    0x06A50,
    0x06D40,
    0x0AF46,
    0x0AB60,
    0x09570,
    0x04AF5,
    0x04970,
    0x064B0,
    0x074A3,
    0x0EA50,
    0x06B58,
    0x055C0,
    0x0AB60,
    0x096D5,
    0x092E0,
    0x0C960,
    0x0D954,
    0x0D4A0,
    0x0DA50,
    0x07552,
    0x056A0,
    0x0ABB7,
    0x025D0,
    0x092D0,
    0x0CAB5,
    0x0A950,
    0x0B4A0,
    0x0BAA4,
    0x0AD50,
    0x055D9,
    0x04BA0,
    0x0A5B0,
    0x15176,
    0x052B0,
    0x0A930,
    0x07954,
    0x06AA0,
    0x0AD50,
    0x05B52,
    0x04B60,
    0x0A6E6,
    0x0A4E0,
    0x0D260,
    0x0EA65,
    0x0D530,
    0x05AA0,
    0x076A3,
    0x096D0,
    0x04AFB,
    0x04AD0,
    0x0A4D0,
    0x1D0B6,
    0x0D250,
    0x0D520,
    0x0DD45,
    0x0B5A0,
    0x056D0,
    0x055B2,
    0x049B0,
    0x0A577,
    0x0A4B0,
    0x0AA50,
    0x1B255,
    0x06D20,
    0x0ADA0,
    0x14B63,
    0x09370,
    0x049F8,
    0x04970,
    0x064B0,
    0x168A6,
    0x0EA50,
    0x06B20,
    0x1A6C4,
    0x0AAE0,
    0x0A2E0,
    0x0D2E3,
    0x0C960,
    0x0D557,
    0x0D4A0,
    0x0DA50,
    0x05D55,
    0x056A0,
    0x0A6D0,
    0x055D4,
    0x052D0,
    0x0A9B8,
    0x0A950,
    0x0B4A0,
    0x0B6A6,
    0x0AD50,
    0x055A0,
    0x0ABA4,
    0x0A5B0,
    0x052B0,
    0x0B273,
    0x06930,
    0x07337,
    0x06AA0,
    0x0AD50,
    0x14B55,
    0x04B60,
    0x0A570,
    0x054E4,
    0x0D160,
    0x0E968,
    0x0D520,
    0x0DAA0,
    0x16AA6,
    0x056D0,
    0x04AE0,
    0x0A9D4,
    0x0A2D0,
    0x0D150,
    0x0F252,
    0x0D520,
)

_LUNAR_BASE = date(1900, 1, 31)


@dataclass(frozen=True)
class HolidayMatch:
    """One holiday entry matched for a Gregorian date."""

    key: str
    name: str
    greeting: str


_DEFAULT_GREETINGS: dict[str, str] = {
    "new_year": "🎉 {year} 元旦快乐！新年第一声祝福送给群里的每一位朋友，愿新的一年平安顺遂、万事胜意、财源广进！",
    "spring_festival_eve": "🏮 除夕安康！辞旧迎新之际，祝群里各位朋友阖家团圆、岁岁平安、年年有余！",
    "spring_festival": "🧧 新春大吉，{year} 春节快乐！祝群里每一位朋友龙马精神、阖家幸福、好运连连、万事如意！",
    "lantern_festival": "🏮 元宵节快乐！月圆人圆事事圆满，祝群里各位朋友甜甜蜜蜜、平安喜乐！",
    "qingming": "🌿 清明时节，春和景明。愿群里各位朋友踏青安康、平安顺遂，珍惜当下每一天。",
    "labor_day": "💐 五一劳动节快乐！辛苦啦各位，愿假期轻松惬意、吃好玩好、元气满满！",
    "dragon_boat": "🐉 端午安康！粽香飘万里，祝群里各位朋友仲夏吉祥、事事顺心、阖家安康！",
    "qixi": "✨ 七夕快乐！愿群里各位朋友所遇皆良善、所行皆坦途，有爱相伴、平安喜乐！",
    "mid_autumn": "🌕 中秋快乐！明月千里寄相思，祝群里各位朋友花好月圆、阖家幸福、事事顺遂！",
    "national_day": "🇨🇳 国庆节快乐！山河锦绣，国泰民安，祝群里各位朋友假期愉快、平安顺心！",
    "double_ninth": "🌼 重阳安康！岁岁重阳，今又重阳，祝群里各位朋友及家人身体健康、平安顺遂！",
    "winter_solstice": "🥟 冬至安康！天寒记得添衣、吃顿热乎饺子或汤圆，祝群里各位朋友温暖过冬、好运常伴！",
}


def _lunar_year_months(year: int) -> list[tuple[int, bool, int]]:
    info = _LUNAR_INFO[year - 1900]
    leap_month = info & 0xF
    months: list[tuple[int, bool, int]] = []
    for month in range(1, 13):
        days = 30 if (info & (0x10000 >> month)) else 29
        months.append((month, False, days))
        if leap_month == month:
            months.append((month, True, 30 if (info & 0x10000) else 29))
    return months


def solar_to_lunar(day: date) -> tuple[int, int, int, bool]:
    """Convert a Gregorian date (1900-01-31..2100-12-31) to Chinese lunar date.

    Returns:
        Tuple of ``(lunar_year, lunar_month, lunar_day, is_leap_month)``.
    """
    offset = (day - _LUNAR_BASE).days
    if offset < 0:
        raise ValueError("Date before 1900-01-31 is not supported")
    for year in range(1900, 2101):
        months = _lunar_year_months(year)
        year_days = sum(days for _, _, days in months)
        if offset < year_days:
            for month, is_leap, days in months:
                if offset < days:
                    return year, month, offset + 1, is_leap
                offset -= days
        offset -= year_days
    raise ValueError("Date after 2100 is not supported")


def _solar_term_day(year: int, constant: float) -> int:
    # Accurate 21st-century solar-term day formula (2000-2099).
    yy = year % 100
    return int(yy * 0.2422 + constant) - (yy // 4)


def holidays_for_date(day: date) -> list[HolidayMatch]:
    """Return all statutory/traditional Chinese holidays falling on ``day``."""
    matches: list[HolidayMatch] = []

    def add(key: str, name: str) -> None:
        matches.append(
            HolidayMatch(
                key=key,
                name=name,
                greeting=_DEFAULT_GREETINGS[key].format(year=day.year, holiday=name),
            )
        )

    if (day.month, day.day) == (1, 1):
        add("new_year", "元旦")
    if (
        2000 <= day.year <= 2099
        and day.month == 4
        and day.day == _solar_term_day(day.year, 4.81)
    ):
        add("qingming", "清明节")
    if (day.month, day.day) == (5, 1):
        add("labor_day", "劳动节")
    if (day.month, day.day) == (10, 1):
        add("national_day", "国庆节")
    if (
        2000 <= day.year <= 2099
        and day.month == 12
        and day.day == _solar_term_day(day.year, 21.94)
    ):
        add("winter_solstice", "冬至")

    if 1901 <= day.year <= 2099:
        _, lm, ld, is_leap = solar_to_lunar(day)
        _, nm, nd, next_leap = solar_to_lunar(day + timedelta(days=1))
        if not next_leap and (nm, nd) == (1, 1):
            add("spring_festival_eve", "除夕")
        if not is_leap:
            if (lm, ld) == (1, 1):
                add("spring_festival", "春节")
            elif (lm, ld) == (1, 15):
                add("lantern_festival", "元宵节")
            elif (lm, ld) == (5, 5):
                add("dragon_boat", "端午节")
            elif (lm, ld) == (7, 7):
                add("qixi", "七夕节")
            elif (lm, ld) == (8, 15):
                add("mid_autumn", "中秋节")
            elif (lm, ld) == (9, 9):
                add("double_ninth", "重阳节")

    return matches


def build_holiday_greeting(day: date, template: str = "") -> tuple[str, str] | None:
    """Build ``(holiday_key, message_text)`` for ``day`` or ``None`` if not a holiday."""
    matches = holidays_for_date(day)
    if not matches:
        return None
    key = "+".join(item.key for item in matches)
    combined_name = "、".join(item.name for item in matches)
    custom = template.strip()
    if custom:
        text = custom.replace("{holiday}", combined_name).replace(
            "{year}", str(day.year)
        )
        return key, text
    if len(matches) == 1:
        return key, matches[0].greeting
    text = f"🎉 双节同庆！{combined_name}快乐！祝群里每一位朋友平安顺遂、阖家幸福、万事如意！"
    return key, text


def upcoming_holidays(start: date, limit: int = 6) -> list[dict[str, str]]:
    """Return the next ``limit`` holidays on or after ``start`` for UI preview."""
    result: list[dict[str, str]] = []
    cursor = start
    for _ in range(400):
        matches = holidays_for_date(cursor)
        if matches:
            result.append(
                {
                    "date": cursor.isoformat(),
                    "name": " / ".join(item.name for item in matches),
                }
            )
            if len(result) >= limit:
                break
        cursor += timedelta(days=1)
    return result
