"""Balance: what remains at the end of a day, from signed movements. See
docs/design/2026-12-01-balance-analysis.md.

Debt, stock, and batches are balances: every movement up to the end of a day added with its sign,
as stock moves and journal lines are in stock and accounting systems. The model writes the
movements, because which ones count is a rule of the shop; this code applies the cut-off, adds per
item, keeps open items, adds them up by group, and buckets them by age. Runs in the sandbox.
"""

import datetime as dt
from collections.abc import Sequence
from typing import Any

import numpy as np
import pandas as pd

from da_agent.storage.stats import Note, StatsError, cell, note, numbers, rounded, table

METHOD = (
    "the sum of signed movements up to the end of the day per item; only items above zero count, "
    "so an overpaid item never offsets another"
)


def _times(frame: pd.DataFrame, name: str) -> pd.Series:
    """Dates or times as naive timestamps. Numbers and text that is not ISO are refused: a number
    read as a date lands in 1970, and 12/11/2025 may be read with the month first."""
    values = pd.Series(frame[name])
    if pd.api.types.is_bool_dtype(values) or pd.api.types.is_numeric_dtype(values):
        raise StatsError(f"{name} must hold dates or times, not numbers")
    try:
        parsed = pd.to_datetime(values, errors="coerce", format="ISO8601", utc=True)
    except (ValueError, TypeError) as error:
        raise StatsError(f"{name} must hold ISO dates or times, such as 2025-11-12") from error
    given = values.notna() & (values.astype(str).str.strip() != "")
    failed = parsed.isna() & given
    if failed.any():
        example = str(pd.Series(values[failed]).iloc[0])[:40]
        raise StatsError(
            f"{name} holds {example!r}, which is not an ISO date; return ISO dates such as "
            "2025-11-12, or a DATE or TIMESTAMP column"
        )
    return parsed.dt.tz_localize(None)


def _key(value: Any) -> Any:
    """An item or group as a plain value; a missing or blank one is None."""
    if value is None or (not isinstance(value, (list, tuple)) and pd.isna(value)):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return cell(value)


def _amount(value: float) -> int | float | None:
    shown = rounded(value)
    return int(shown) if shown is not None and shown.is_integer() else shown


def _age_buckets(limits: Sequence[int]) -> list[tuple[str, int, int | None]]:
    buckets: list[tuple[str, int, int | None]] = []
    start = 0
    for limit in limits:
        label = str(limit) if start == limit else f"{start}-{limit}"
        buckets.append((label, start, limit))
        start = limit + 1
    buckets.append((f"over {limits[-1]}", start, None))
    return buckets


def _ages(
    open_items: pd.DataFrame, as_of: dt.date, limits: Sequence[int], notes: list[Note]
) -> list[dict[str, Any]]:
    days = pd.Series(
        pd.Series(open_items["opened"]).map(
            lambda value: (as_of - value.date()).days, na_action="ignore"
        )
    )
    balances = pd.Series(open_items["balance"])
    missing = int(days.isna().sum())
    if missing:
        notes.append(
            note(
                "no_opened",
                f"{missing} open items have no start date, so they are in no age group",
                items=missing,
            )
        )
    found = []
    for label, start, end in _age_buckets(limits):
        inside = (days >= start) & (days <= end if end is not None else True)
        found.append(
            {
                "label": label,
                "from_days": start,
                "to_days": end,
                "total": _amount(float(balances[inside].sum())),
                "items": int(inside.sum()),
            }
        )
    return found


def balance(
    frame: pd.DataFrame,
    x: str,
    y: str,
    dimensions: Sequence[str],
    as_of: dt.date,
    opened: str | None = None,
    ages: Sequence[int] = (),
) -> dict[str, Any]:
    """Return {"kind", "summary", "table", "notes"}, or raise StatsError."""
    for name in (*dimensions, *([opened] if opened else [])):
        if name not in frame.columns:
            raise StatsError(f"no column {name!r}; the query returns {list(frame.columns)}")
    notes: list[Note] = []
    item, group = [*dimensions, None, None][:2]
    moves = pd.DataFrame({"at": _times(frame, x), "amount": numbers(frame, y)})
    moves["item"] = frame[item].map(_key) if item else "all"
    if group:
        moves["group"] = frame[group].map(_key)
    if opened:
        moves["opened"] = _times(frame, opened)

    missing = pd.Series(moves["at"]).isna() | np.isnan(pd.Series(moves["amount"]).to_numpy())
    if missing.any():
        count = int(missing.sum())
        notes.append(
            note(
                "missing_left_out",
                f"{count} rows have no date or no amount and are left out",
                rows=count,
            )
        )
    no_item = ~missing & pd.Series(moves["item"]).isna()
    if no_item.any():
        count = int(no_item.sum())
        notes.append(note("no_item", f"{count} rows name no {item} and are left out", rows=count))
    moves = pd.DataFrame(moves.loc[~missing & ~no_item])
    if moves.empty:
        raise StatsError("the query returns no movement with a date, an amount, and an item")

    end = pd.Timestamp(as_of) + pd.Timedelta(days=1)
    later = pd.Series(moves["at"]) >= end
    counted = pd.DataFrame(moves.loc[~later]).sort_values("at", kind="stable")
    if counted.empty:
        first = moves["at"].min().date().isoformat()
        raise StatsError(
            f"no movement is on or before {as_of.isoformat()}; the earliest is on {first}"
        )
    left_out_later = int(later.sum())
    if left_out_later:
        notes.append(
            note(
                "later_left_out",
                f"{left_out_later} movements after {as_of.isoformat()} are left out",
                rows=left_out_later,
                as_of=as_of.isoformat(),
            )
        )

    per_item = counted.groupby("item", sort=False).agg(balance=("amount", "sum"))
    if group:
        latest = counted.groupby("item", sort=False)["group"]
        per_item["group"] = latest.last()
        changed = int((pd.Series(latest.nunique(dropna=True)) > 1).sum())
        if changed:
            notes.append(
                note(
                    "group_changed",
                    f"{changed} items appear under more than one {group}; each counts under "
                    "the latest one named",
                    items=changed,
                )
            )
    if opened:
        per_item["opened"] = counted.groupby("item", sort=False)["opened"].min()

    balances = pd.Series(per_item["balance"]).round(6)
    open_items = pd.DataFrame(per_item.loc[balances > 0])
    negative = pd.DataFrame(per_item.loc[balances < 0])
    negative_total = _amount(float(pd.Series(negative["balance"]).sum()))
    if len(negative):
        notes.append(
            note(
                "negative_items",
                f"{len(negative)} items are below zero (paid over or taken out beyond what came "
                f"in), {negative_total} in all; they are left out",
                items=len(negative),
                total=negative_total,
            )
        )

    total = float(pd.Series(open_items["balance"]).sum())
    summary: dict[str, Any] = {
        "method": METHOD,
        "as_of": as_of.isoformat(),
        "total": _amount(total),
        "open_items": len(open_items),
        "left_out_later": left_out_later,
        "negative_items": len(negative),
        "negative_total": negative_total,
    }

    if group:
        by_group = open_items.groupby("group", dropna=False, sort=False).agg(
            balance=("balance", "sum"), items=("balance", "size")
        )
        named = by_group[by_group.index.notna()]
        unnamed = by_group[by_group.index.isna()]
        summary["groups"] = len(named)
        if len(unnamed):
            items = int(pd.Series(unnamed["items"]).sum())
            amount = _amount(float(pd.Series(unnamed["balance"]).sum()))
            notes.append(
                note(
                    "no_group",
                    f"{items} open items name no {group}; their {amount} counts in the total "
                    "and shows as an empty group",
                    items=items,
                    total=amount,
                )
            )
        ordered = sorted(
            zip(by_group.index, by_group["balance"], by_group["items"], strict=True),
            key=lambda row: (-row[1], row[0] is None or pd.isna(row[0]), str(row[0])),
        )
        rows = [
            [None if pd.isna(name) else name, _amount(amount), int(count)]
            for name, amount, count in ordered
        ]
        result_table = table([group, "balance", "items"], rows)
    else:
        ordered_items = sorted(
            zip(open_items.index, open_items["balance"], strict=True),
            key=lambda row: (-row[1], str(row[0])),
        )
        rows = [[name, _amount(amount)] for name, amount in ordered_items]
        result_table = table([item or "item", "balance"], rows)

    if ages:
        summary["ages"] = _ages(open_items, as_of, ages, notes)
    return {"kind": "balance", "summary": summary, "table": result_table, "notes": notes}
