"""The questionnaire, as data: change a question here without touching the UI.

Kinds:
- "choice": one tap on a big button answers the question. An option with
  `keypad=True` opens a number keypad instead and stores the typed amount.
- "contact": the optional email/Instagram box at the end.

An answer is stored as `answers[question.id] = option.value`, plus the option's
`extra` fields (e.g. `fair_price_plus` for "20,000원 이상").
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sw.kiosk.strings import EN, KO

CHOICE = "choice"
CONTACT = "contact"
EMAIL = "email"
INSTAGRAM = "instagram"
CONTACT_KINDS = (EMAIL, INSTAGRAM)
KEYPAD_MAX_DIGITS = 7  # up to 9,999,999 won


@dataclass(frozen=True)
class Option:
    value: Any
    label: dict[str, str]
    extra: dict[str, Any] = field(default_factory=dict)
    keypad: bool = False  # the value is typed on a number keypad


@dataclass(frozen=True)
class Question:
    id: str
    title: dict[str, str]
    kind: str = CHOICE
    options: tuple[Option, ...] = ()


def _yes_no() -> tuple[Option, ...]:
    return (
        Option(True, {KO: "네", EN: "Yes"}),
        Option(False, {KO: "아니요", EN: "No"}),
    )


def _won(amount: int) -> dict[str, str]:
    return {KO: f"{amount:,}원", EN: f"{amount:,} won"}


QUESTIONS: tuple[Question, ...] = (
    Question(
        id="fair_price_krw",
        title={
            KO: "이 영상 한 편, 얼마가 적당하다고 생각하세요?",
            EN: "What's a fair price for this video?",
        },
        options=(
            Option(1000, _won(1000)),
            Option(5000, _won(5000)),
            Option(10000, _won(10000)),
            Option(15000, _won(15000)),
            Option(
                20000,
                {KO: "20,000원 이상", EN: "20,000 won or more"},
                extra={"fair_price_plus": True},
            ),
            Option(
                None,
                {KO: "기타", EN: "Other"},
                extra={"fair_price_other": True},
                keypad=True,
            ),
        ),
    ),
    Question(
        id="visit_robot_studio",
        title={
            KO: "이런 로봇이 있는 셀프 사진관에 가 보시겠어요?",
            EN: "Would you visit a photo studio with a robot like this?",
        },
        options=_yes_no(),
    ),
    Question(
        id="liked",
        title={KO: "오늘 체험, 마음에 드셨나요?", EN: "Did you like it?"},
        options=_yes_no(),
    ),
    Question(
        id="age_group",
        title={KO: "연령대를 알려 주세요", EN: "Your age group"},
        options=(
            Option("under_10", {KO: "10대 미만", EN: "Under 10"}),
            Option("10s", {KO: "10대", EN: "10s"}),
            Option("20s", {KO: "20대", EN: "20s"}),
            Option("30s", {KO: "30대", EN: "30s"}),
            Option("40s", {KO: "40대", EN: "40s"}),
            Option("50_plus", {KO: "50대 이상", EN: "50 or older"}),
        ),
    ),
    Question(
        id="business_interest",
        title={
            KO: "매장이나 행사를 운영하시나요?\n이 로봇 도입에 관심 있으세요?",
            EN: "Do you run a shop or events?\nWould you want this robot?",
        },
        options=_yes_no(),
    ),
    Question(
        id="contact",
        title={
            KO: "소식을 받아 보시겠어요?\n이메일 또는 인스타그램 (선택)",
            EN: "Want to hear from us?\nEmail or Instagram (optional)",
        },
        kind=CONTACT,
    ),
)

CHOICE_QUESTIONS: tuple[Question, ...] = tuple(q for q in QUESTIONS if q.kind == CHOICE)

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_HANDLE = re.compile(r"^[a-z0-9._]{1,30}$")


def normalize_contact(kind: str, value: str) -> str:
    value = value.strip().lower()
    if kind == INSTAGRAM:
        value = value.removeprefix("@")
    return value


def contact_valid(kind: str, value: str) -> bool:
    """A loose check: an email needs "@" and a dot; a handle is 1-30 of a-z 0-9 . _"""
    value = normalize_contact(kind, value)
    if kind == EMAIL:
        return bool(_EMAIL.match(value))
    if kind == INSTAGRAM:
        return bool(_HANDLE.match(value))
    return False


def keypad_amount(digits: str) -> int | None:
    """The amount typed on the keypad, or None for nothing or a leading zero."""
    if not digits.isdigit() or digits.startswith("0"):
        return None
    if len(digits) > KEYPAD_MAX_DIGITS:
        return None
    return int(digits)
