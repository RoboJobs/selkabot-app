"""Turn the survey journals into spreadsheets and a summary.

    uv run python -m sw.kiosk.report [--data-dir DIR ...] [--out DIR]

Writes `survey.csv` (one row per session, no contact details, safe to share)
and `contacts.csv` (only sessions that left a contact and consented), and
prints counts per answer, consent rates and customers per day and hour.
Several `--data-dir`s (e.g. copies from two laptops) are merged; lines found
in more than one copy count once.
"""

from __future__ import annotations

import argparse
import csv
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from sw.kiosk import questions as q
from sw.kiosk.journal import DEFAULT_DATA_DIR, read_all, rebuild_sessions
from sw.kiosk.strings import CONSENT_KEYS

# Questions and consents no longer asked; kept as columns so older journals
# still report them.
RETIRED_QUESTIONS = ("visit_robot_studio", "business_interest")
RETIRED_CONSENTS = ("contact",)
ANSWER_COLUMNS = (
    "fair_price_krw",
    "fair_price_plus",
    "fair_price_other",
    *(question.id for question in q.CHOICE_QUESTIONS[1:]),
    *RETIRED_QUESTIONS,
)
SURVEY_COLUMNS = (
    "session",
    "started",
    "closed",
    "duration_s",
    "outcome",
    "stamp",
    "motion",
    "survey_only",
    "language",
    "terms_accepted",
    *(f"consent_{key}" for key in (*CONSENT_KEYS, *RETIRED_CONSENTS)),
    *ANSWER_COLUMNS,
    "left_contact",
    "clip_key",
    "qr_shown",
    "no_video",
)
CONTACT_COLUMNS = ("session", "started", "kind", "value", "business_interest")


def _time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return value


def survey_row(rec: dict[str, Any]) -> dict[str, Any]:
    started, closed = _time(rec.get("started")), _time(rec.get("closed"))
    end = closed or _time(rec.get("last_event"))
    consent = rec.get("consent") or {}
    answers = rec.get("answers") or {}
    row: dict[str, Any] = {
        "session": rec.get("session"),
        "started": rec.get("started"),
        "closed": rec.get("closed"),
        "duration_s": (
            round((end - started).total_seconds(), 1) if started and end else None
        ),
        "outcome": rec.get("outcome"),
        "stamp": rec.get("stamp"),
        "motion": rec.get("motion"),
        "survey_only": rec.get("survey_only"),
        "language": rec.get("language", "ko"),
        "terms_accepted": rec.get("terms_accepted"),
        "left_contact": bool(rec.get("contact")),
        "clip_key": ",".join(k for k in rec.get("clip_keys") or [] if k),
        "qr_shown": bool(rec.get("qr_shown")),
        "no_video": rec.get("no_video"),
    }
    for key in (*CONSENT_KEYS, *RETIRED_CONSENTS):
        row[f"consent_{key}"] = consent.get(key)
    for column in ANSWER_COLUMNS:
        row[column] = answers.get(column)
    return {column: _cell(row.get(column)) for column in SURVEY_COLUMNS}


def contact_row(rec: dict[str, Any]) -> dict[str, Any] | None:
    contact = rec.get("contact")
    if not contact or not rec.get("contact_consent", True):
        return None
    answers = rec.get("answers") or {}
    return {
        "session": rec.get("session"),
        "started": rec.get("started"),
        "kind": contact.get("kind"),
        "value": contact.get("value"),
        "business_interest": _cell(answers.get("business_interest")),
    }


def write_reports(sessions: list[dict[str, Any]], out: Path) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    survey_csv, contacts_csv = out / "survey.csv", out / "contacts.csv"
    # utf-8-sig so Excel opens the Korean text correctly.
    with survey_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=SURVEY_COLUMNS)
        writer.writeheader()
        writer.writerows(survey_row(rec) for rec in sessions)
    with contacts_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CONTACT_COLUMNS)
        writer.writeheader()
        writer.writerows(r for rec in sessions if (r := contact_row(rec)))
    contacts_csv.chmod(0o600)
    return survey_csv, contacts_csv


def _rate(part: int, whole: int) -> str:
    return f"{part}/{whole} ({100 * part / whole:.0f}%)" if whole else "0/0"


def summary(sessions: list[dict[str, Any]]) -> str:
    lines = [f"Sessions: {len(sessions)}"]
    outcomes = Counter(str(rec.get("outcome", "")).split(":")[0] for rec in sessions)
    lines.append(
        "Outcomes: " + ", ".join(f"{k} {v}" for k, v in sorted(outcomes.items()))
    )
    answered = [rec for rec in sessions if rec.get("terms_accepted") is not None]
    accepted = [rec for rec in answered if rec.get("terms_accepted")]
    lines.append(f"Accepted the terms: {_rate(len(accepted), len(answered))}")
    sns = sum(1 for rec in accepted if (rec.get("consent") or {}).get("sns"))
    lines.append(f"SNS consent (of accepted): {_rate(sns, len(accepted))}")
    contacts = sum(1 for rec in sessions if contact_row(rec))
    lines.append(f"Left a contact: {_rate(contacts, len(sessions))}")
    for question in q.CHOICE_QUESTIONS:
        counts: Counter[str] = Counter()
        for rec in sessions:
            answers = rec.get("answers") or {}
            if question.id not in answers:
                continue
            value = answers[question.id]
            if value is None:
                label = "skipped"
            elif answers.get("fair_price_plus") and question.id == "fair_price_krw":
                label = f"{value}+"
            else:
                label = str(_cell(value))
            counts[label] += 1
        total = sum(counts.values())
        detail = ", ".join(f"{k} {_rate(v, total)}" for k, v in counts.most_common())
        lines.append(f"{question.id}: {detail or 'no answers'}")
    prices = []
    for rec in sessions:
        price = (rec.get("answers") or {}).get("fair_price_krw")
        if isinstance(price, int) and not isinstance(price, bool):
            prices.append(price)
    if prices:
        prices.sort()
        lines.append(
            f"Fair price: median {prices[len(prices) // 2]:,} won, "
            f"mean {sum(prices) / len(prices):,.0f} won (n={len(prices)})"
        )
    days: Counter[str] = Counter()
    hours: Counter[str] = Counter()
    for rec in sessions:
        started = _time(rec.get("started"))
        if started is None:
            continue
        days[started.strftime("%Y-%m-%d")] += 1
        hours[started.strftime("%Y-%m-%d %H:00")] += 1
    lines.append(
        "Customers per day: " + ", ".join(f"{d} {n}" for d, n in sorted(days.items()))
    )
    if hours:
        busiest = max(hours.items(), key=lambda item: item[1])
        lines.append(
            f"Customers per active hour: mean {sum(hours.values()) / len(hours):.1f}, "
            f"busiest {busiest[0]} ({busiest[1]})"
        )
    durations = [
        row["duration_s"]
        for row in map(survey_row, sessions)
        if isinstance(row["duration_s"], float)
    ]
    if durations:
        durations.sort()
        lines.append(
            f"Time per customer: median {durations[len(durations) // 2]:.0f} s"
        )
    return "\n".join(lines)


def load_sessions(data_dirs: list[Path]) -> list[dict[str, Any]]:
    sessions = list(rebuild_sessions(read_all(data_dirs)).values())
    sessions.sort(key=lambda rec: str(rec.get("started", "")))
    return sessions


def main() -> None:
    parser = argparse.ArgumentParser(description="Survey journals to CSV and summary.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        action="append",
        help=f"Folder holding journal/ (repeatable; default {DEFAULT_DATA_DIR})",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output folder (default <data-dir>/report)",
    )
    args = parser.parse_args()
    data_dirs = [d.expanduser() for d in args.data_dir or [DEFAULT_DATA_DIR]]
    sessions = load_sessions(data_dirs)
    survey_csv, contacts_csv = write_reports(
        sessions, args.out or data_dirs[0] / "report"
    )
    print(summary(sessions))
    print(f"\nWrote {survey_csv} and {contacts_csv}")


if __name__ == "__main__":
    main()
