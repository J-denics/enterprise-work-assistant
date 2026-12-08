"""Conservative time spelling normalization for the equivalence reviewer only.

Source requirements are never replaced. Every edit has original offsets and text.
Days here are durations of 24 hours; business/calendar dates are not converted.
This module supplies comparison text, never a relationship label.
"""
import re
from decimal import Decimal

VERSION = "time-comparison-v1"
_CLOCK = re.compile(r"(?<![A-Za-z0-9_.])(?:(오전|오후|새벽)\s*)?(\d{1,2})\s*시(?!간)(?:\s*(\d{1,2})\s*분)?")
_DURATION = re.compile(r"(?<![A-Za-z0-9_.,+\-])(\d+(?:\.\d+)?)\s*(밀리초|시간|초|분|일)(?=$|[\s.,;)]|이내|안에|동안|간|마다|이하|미만|이상|초과|후|전|이다|은|을|의)(?:\s*(이내|안에))?")
_WORDS = re.compile(r"(?<![가-힣])(하루|이틀|사흘|나흘)(?=$|[.,;)]|\s*(?:이내|안에|동안|간|마다|후|전))(?:\s*(이내|안에))?")
_COMPOUND = re.compile(r"\d+(?:\.\d+)?\s*(?:시간|분)\s*\d+(?:\.\d+)?\s*(?:분|초)")
_SHARED_UNIT_PREFIX = re.compile(r"\d+(?:\.\d+)?\s*(?:[-~–—〜～/,]|또는|및|와|과)\s*$")
_SECONDS = {"밀리초": Decimal("0.001"), "초": Decimal(1), "분": Decimal(60), "시간": Decimal(3600), "일": Decimal(86400)}
_DAYS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4}


def contains_business_days(text: str) -> bool:
    """A calendar is needed to compare business days with fixed durations."""
    return bool(re.search(r"영업일|근무일", text))


def explicit_time_anchors(text: str) -> list[tuple[str, str]]:
    """Comparison gate only: different explicit reference clauses need review.

    This intentionally does not resolve paraphrases of event names. A mismatch
    keeps v2; it never assigns a relationship. Require an explicit following
    duration so words such as 전송 are not interpreted as temporal markers.
    """
    normalized = normalize_time(text)["text"]
    pattern = r"([^.!?;,\n]{1,80}?)\s*(이후|이전|후|전)\s*(?=\d+(?:\.\d+)?\s*(?:초|분|시간|일))"
    return [(re.sub(r"\s+", "", anchor), "후" if marker in ("이후", "후") else "전")
            for anchor, marker in re.findall(pattern, normalized)]


def different_explicit_time_anchors(a: str, b: str) -> bool:
    first, second = explicit_time_anchors(a), explicit_time_anchors(b)
    return bool(first and second and first != second)


def normalize_time(text: str) -> dict:
    changes, clock_spans = [], [(m.start(), m.end()) for m in _COMPOUND.finditer(text)]
    def add(match, replacement, kind):
        if match.group() != replacement:
            changes.append({"start": match.start(), "end": match.end(), "source": match.group(),
                            "canonical": replacement, "kind": kind})
    for match in _CLOCK.finditer(text):
        period, hour, minute = match.groups()
        h, m = int(hour), int(minute or 0)
        clock_spans.append((match.start(), match.end()))
        if m > 59:
            continue
        if period == "새벽" and 0 <= h <= 6:
            pass
        elif period == "오전" and 0 <= h <= 12:
            h %= 12
        elif period == "오후" and 1 <= h <= 12:
            h = h % 12 + 12
        elif period is None and 13 <= h <= 23:
            pass
        else:
            # An unqualified 2시 can be ambiguous; invalid periods are untouched.
            continue
        add(match, f"{h:02d}:{m:02d}", "clock")
    business_days = contains_business_days(text)
    for match in _DURATION.finditer(text):
        if any(match.start() < end and start < match.end() for start, end in clock_spans):
            continue
        number, unit, bound = match.groups()
        if len(number.replace(".", "")) > 16:
            continue
        if _SHARED_UNIT_PREFIX.search(text[:match.start()]):
            continue
        if unit == "일":
            if business_days or re.search(r"(?:년|월|제)\s*$", text[:match.start()]):
                continue
            if not bound and not re.match(r"\s*(?:동안|간|마다|후|전)", text[match.end():]):
                continue
        seconds = format((Decimal(number) * _SECONDS[unit]).normalize(), "f")
        add(match, seconds + "초" + (" 이내" if bound else ""), "duration")
    if not business_days:
        for match in _WORDS.finditer(text):
            word, bound = match.groups()
            add(match, str(_DAYS[word] * 86400) + "초" + (" 이내" if bound else ""), "duration")
    changes.sort(key=lambda item: item["start"])
    for left, right in zip(changes, changes[1:]):
        if left["end"] > right["start"]:
            raise ValueError("Overlapping time normalization spans")
    normalized = text
    for change in reversed(changes):
        normalized = normalized[:change["start"]] + change["canonical"] + normalized[change["end"]:]
    return {"text": normalized, "changes": changes, "version": VERSION}
