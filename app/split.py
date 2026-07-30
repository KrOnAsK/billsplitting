"""Turn claims into what each person owes.

Claiming model: every item costs `total` for `qty` units. A person claims a
number of shares. The item's cost is divided by shares actually claimed, not by
qty, so three people claiming one plate of nachos each pay a third, and one
person claiming 2 of 3 beers pays two thirds.
"""
from __future__ import annotations

from collections import defaultdict


def _round_to_target(amounts: dict[str, float], target: float) -> dict[str, float]:
    """Round to cents, then push the leftover cent or two onto the biggest share."""
    out = {k: round(v, 2) for k, v in amounts.items()}
    if not out:
        return out
    drift = round(target - sum(out.values()), 2)
    if abs(drift) >= 0.01:
        biggest = max(out, key=lambda k: out[k])
        out[biggest] = round(out[biggest] + drift, 2)
    return out


def compute(bill: dict, items: list[dict], people: list[dict], claims: list[dict]) -> dict:
    by_item: dict[str, dict[str, float]] = defaultdict(dict)
    for c in claims:
        if c["shares"] > 0:
            by_item[c["item_id"]][c["person_id"]] = float(c["shares"])

    person_ids = [p["id"] for p in people]
    food = {pid: 0.0 for pid in person_ids}
    unclaimed: list[dict] = []
    subtotal = 0.0

    for item in items:
        subtotal += item["total"]
        shares = by_item.get(item["id"], {})
        pool = sum(shares.values())
        if pool <= 0:
            unclaimed.append(item)
            continue
        for pid, s in shares.items():
            if pid in food:
                food[pid] += item["total"] * (s / pool)

    unclaimed_total = round(sum(i["total"] for i in unclaimed), 2)

    # Items nobody picked: either spread over everyone or left hanging so the
    # host can chase whoever forgot.
    if bill.get("unclaimed_mode", "equal") == "equal" and person_ids and unclaimed_total:
        each = unclaimed_total / len(person_ids)
        for pid in person_ids:
            food[pid] += each
        assigned = subtotal
    else:
        assigned = round(subtotal - unclaimed_total, 2)

    food = _round_to_target(food, assigned)

    tip_total = float(bill.get("tip_amount") or 0.0)
    tip = {pid: 0.0 for pid in person_ids}
    if tip_total and person_ids:
        if bill.get("tip_mode", "equal") == "equal":
            for pid in person_ids:
                tip[pid] = tip_total / len(person_ids)
        else:  # proportional to what each person ate
            base = sum(food.values())
            for pid in person_ids:
                tip[pid] = tip_total * (food[pid] / base) if base else tip_total / len(person_ids)
        tip = _round_to_target(tip, tip_total)

    rows = []
    for p in people:
        pid = p["id"]
        rows.append({
            "person_id": pid,
            "name": p["name"],
            "color": p["color"],
            "food": food.get(pid, 0.0),
            "tip": tip.get(pid, 0.0),
            "owes": round(food.get(pid, 0.0) + tip.get(pid, 0.0), 2),
        })
    rows.sort(key=lambda r: -r["owes"])

    return {
        "subtotal": round(subtotal, 2),
        "assigned": assigned,
        "unclaimed_total": unclaimed_total,
        "unclaimed_items": [i["id"] for i in unclaimed],
        "tip_total": round(tip_total, 2),
        "grand_total": round(subtotal + tip_total, 2),
        "collected": round(sum(r["owes"] for r in rows), 2),
        "rows": rows,
    }
