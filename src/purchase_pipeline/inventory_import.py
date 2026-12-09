#!/usr/bin/env python3
"""Import reviewed shopping staging items into ``inventory.md``.

Reads a reviewed staging YAML (the flat single-shop schema from
``staging.py`` / ``shop_import.py``) and appends one item line per
``add_to_inventory`` row to ``inventory.md`` via
:mod:`inventory_md.additem`.  This is the Stage-3 *Inventory* step of the
process-shopping skill, scripted: it folds in the quality checks
(duplicate ``ID:``, food-without-``bb:``, category resolution) and removes the
need to hand-edit the markdown item by item.

The script imports ``inventory_md`` directly rather than shelling out to the
``inventory-md add`` CLI.

Usage::

    inventory_import.py STAGING.yaml                       # dry run — show plan
    inventory_import.py STAGING.yaml --commit              # write to inventory.md
    inventory_import.py STAGING.yaml --inventory path/to/inventory.md --commit
    inventory_import.py STAGING.yaml --no-bb-check --commit

Each item is routed by its ``location`` (→ container ID); rows with no
``location`` go to ``--default-container`` (``floating``, per the convention of
keeping location-less items in the ``ID:floating`` section).  Re-running is safe:
rows whose ``inventory_id`` already exists are reported as ``exists`` and skipped
rather than failing on a duplicate ID.

After a ``--commit`` run the file is parsed once more, and every ID the run
wrote (or found already present) must still be there; if another process
rewrote ``inventory.md`` in the meantime and the lines are gone, the command
names them and exits 1, so ``purchase-pipeline`` does not mark the stage done.
Re-running then writes the lost lines again — but also, under new IDs, every
surviving row whose ID was generated because the staging file has no
``inventory_id`` for it; the error names those rows so they can be fixed first.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from inventory_md import additem
from inventory_md.parser import parse_inventory

from purchase_pipeline.staging import inventory_for, require_flat
from purchase_pipeline.tingbok_push import canonical_ean

# Units that map to a per-unit mass / volume field rather than a piece count.
_MASS_UNITS = {"kg", "g"}
_VOLUME_UNITS = {"l", "ml", "cl", "dl"}


def _num(value: Any) -> str:
    """Render a number without a redundant trailing ``.0`` (1.0 → '1', 1.768 → '1.768')."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


_AMOUNT_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([a-z]+)\s*$", re.IGNORECASE)


def _divide_amount(total: str, count: str) -> str | None:
    """``"400ml" / "2"`` → ``"200ml"``; ``None`` if unparsable or not a clean split."""
    m = _AMOUNT_RE.match(total)
    try:
        n = int(count)
    except ValueError:
        return None
    if not m or n <= 0:
        return None
    per = float(m.group(1)) / n
    rounded = round(per, 3)
    if abs(rounded * n - float(m.group(1))) > 1e-9:
        return None
    return f"{_num(rounded)}{m.group(2)}"


def staging_item_to_kwargs(
    item: dict[str, Any],
    currency: str,
    default_container: str = "floating",
    shop: str = "",
) -> dict[str, Any] | None:
    """Map a reviewed staging item to :func:`inventory_md.additem.add_item` kwargs.

    Returns ``None`` when the item is flagged ``add_to_inventory: false`` (e.g.
    fast-consumed goods, bags) and should be skipped silently.  An in-store EAN
    is prefixed with *shop*'s chain slug, the same key ``tingbok-push`` uses.
    """
    if not item.get("add_to_inventory", True):
        return None

    # Best-before: an estimate may be spelled inline (``bb: 2026-09:EST``) or as
    # the separate ``bb_est: true`` key.  Both are honoured and must agree —
    # ``resolve_bb_est`` raises on a contradiction rather than silently picking
    # one, since dropping the estimate marker records a guess as a hard fact.
    # ``bb_source`` is provenance text and deliberately plays no part here: a
    # note like "printed on the lid; earlier than the rust estimate" describes a
    # hard date, and guessing from its words turned it into an estimate.
    bb, bb_est = additem.resolve_bb_est(item.get("bb"), item.get("bb_est"))

    # quantity routing by unit
    unit = (item.get("unit") or "pcs").lower()
    qty = item.get("qty")
    mass_total = item.get("mass")  # explicit TOTAL mass, e.g. "543g" / "0.5kg"
    volume_total = item.get("volume")  # explicit TOTAL volume, e.g. "3l"
    out_qty = mass = volume = None
    if qty is not None:
        if unit in _MASS_UNITS:
            mass = f"{_num(qty)}{unit}"
        elif unit in _VOLUME_UNITS:
            volume = f"{_num(qty)}{unit}"
        else:
            out_qty = _num(qty)

    # A piece count combined with an explicit TOTAL mass/volume.  Weighed
    # (by-weight priced) produce is non-uniform, so the measured total is kept as
    # "<total>/<count>" — 3 peppers weighing 543 g → "qty:3 mass:543g/3".
    # Uniform packages are written per unit — 2 × 200 ml → "qty:2 volume:200ml"
    # — falling back to the divisor form only when the total doesn't divide
    # cleanly.  A single piece keeps the bare total.  Per-piece-priced produce
    # weighed at home (3 avocados at EUR/pcs, 600 g on the kitchen scale) is just
    # as non-uniform, but nothing on the line says so: ``measured_total: true``
    # does, so "600g/3" is not turned into a 200 g avocado nobody measured.
    # Only a real YAML boolean counts: a quoted "false" is truthy.
    measured_total = item.get("measured_total")
    if measured_total is None:
        measured_total = False
    if not isinstance(measured_total, bool):
        raise ValueError(f"measured_total must be true or false, not {measured_total!r}")
    weighed = measured_total or (item.get("price_unit") or "").lower() in _MASS_UNITS | _VOLUME_UNITS

    def _per_count(total: str) -> str:
        if not out_qty or out_qty == "1":
            return total
        if not weighed:
            per_unit = _divide_amount(total, out_qty)
            if per_unit:
                return per_unit
        return f"{total}/{out_qty}"

    if mass is None and mass_total:
        mass = _per_count(mass_total)
    if volume is None and volume_total:
        volume = _per_count(volume_total)

    price = item.get("price")
    price_unit = (item.get("price_unit") or unit).lower()
    price_str = f"{currency}:{_num(price)}/{price_unit}" if price is not None else None

    ean = item.get("ean")
    if ean:
        ean = canonical_ean(str(ean), shop)

    return {
        "container_id": item.get("location") or default_container,
        "category": item.get("category"),
        "item_id": item.get("inventory_id"),
        "ean": ean,
        "isbn": item.get("isbn"),
        "bb": bb,
        "bb_est": bb_est,
        "qty": out_qty,
        "mass": mass,
        "volume": volume,
        "price": price_str,
        "name": item.get("name") or item.get("receipt_name"),
    }


def import_staging(
    staging: dict[str, Any],
    md_path: Path,
    *,
    commit: bool,
    check_bb: bool = True,
    strict: bool = False,
    lang: str | None = None,
    default_container: str = "floating",
    today: date | None = None,
    tingbok_url: str | None = None,
) -> list[tuple[dict[str, Any], str, Any]]:
    """Import all add-to-inventory rows; return one ``(item, action, detail)`` per row.

    ``action`` is one of ``"add"`` (detail is the :class:`additem.AddResult`),
    ``"skip"`` (detail is a reason string) or ``"exists"`` (detail is the
    duplicate ``inventory_id``).  With ``commit=False`` nothing is written.
    """
    require_flat(staging)
    currency = staging.get("currency", "EUR")

    data = parse_inventory(md_path)
    existing = additem.collect_existing_ids(data)

    results: list[tuple[dict[str, Any], str, Any]] = []
    for item in staging.get("items", []):
        kwargs = staging_item_to_kwargs(item, currency, default_container, staging.get("shop") or "")
        if kwargs is None:
            results.append((item, "skip", "add_to_inventory is false"))
            continue

        item_id = kwargs.get("item_id")
        if item_id and item_id in existing:
            results.append((item, "exists", item_id))
            continue

        res = additem.add_item(
            md_path,
            check_bb=check_bb,
            strict=strict,
            lang=lang,
            today=today,
            dry_run=not commit,
            tingbok_url=tingbok_url,
            **kwargs,
        )
        # Reserve the id so later rows in the same batch see it (matters for the
        # dry-run preview, where the file is not actually updated between rows).
        if res.item_id and not res.errors:
            existing.add(res.item_id)
        results.append((item, "add", res))

    return results


def missing_ids(md_path: Path, results: list[tuple[dict[str, Any], str, Any]]) -> list[str]:
    """IDs this run wrote or found present that ``md_path`` no longer contains.

    Covers rows that were actually written (``add`` with ``written`` set) and
    rows skipped as ``exists``; dry-run rows, skips and errored rows wrote
    nothing and are not checked.  Order follows *results*.  Guards against a
    parallel rewrite of ``inventory.md`` silently dropping the new lines during
    this stage's run (seen 2026-09-24; a rewrite after the stage finished is
    not caught).
    """
    expected: list[str] = []
    for _item, action, detail in results:
        if action == "exists":
            item_id = detail
        elif action == "add" and detail.written and detail.item_id:
            item_id = detail.item_id
        else:
            continue
        if item_id not in expected:
            expected.append(item_id)
    if not expected:
        return []
    present = additem.collect_existing_ids(parse_inventory(md_path))
    return [i for i in expected if i not in present]


def _row_label(item: dict[str, Any]) -> str:
    return item.get("name") or item.get("receipt_name") or item.get("category") or "?"


def _lost_lines_message(md_path: Path, results: list[tuple[dict[str, Any], str, Any]], lost: list[str]) -> str:
    """The error for lines lost to a rewrite, with what a re-run would do.

    A re-run writes the lost rows again, but it also writes once more, under a
    freshly generated ID, every surviving row whose ID was generated rather than
    taken from the staging file's ``inventory_id``; those are named so the user
    can deal with them first.
    """
    labels: dict[str, str] = {}
    regenerated: list[str] = []
    for item, action, detail in results:
        if action == "exists":
            labels.setdefault(detail, _row_label(item))
        elif action == "add" and detail.written and detail.item_id:
            labels.setdefault(detail.item_id, _row_label(item))
            if not item.get("inventory_id") and detail.item_id not in lost:
                regenerated.append(f"ID:{detail.item_id} ({_row_label(item)})")
    missing = ", ".join(f"ID:{i} ({labels.get(i, '?')})" for i in lost)
    msg = f"❌ {len(lost)} item line(s) are no longer in {md_path} — was it rewritten meanwhile? Missing: {missing}."
    if not regenerated:
        return msg + " Re-run to write them again."
    return (
        msg + " A re-run writes again, under new IDs, every surviving row without an inventory_id in the"
        f" staging file: {', '.join(regenerated)}. Before re-running, set those rows' inventory_id to the"
        " ID above or remove them from the staging file."
    )


def _print_report(results: list[tuple[dict[str, Any], str, Any]], commit: bool) -> int:
    """Print a per-row report; return process exit code (1 if any row errored)."""
    added = skipped = existed = errored = 0
    for item, action, detail in results:
        label = _row_label(item)
        if action == "skip":
            skipped += 1
            print(f"  · skip   {label} ({detail})")
        elif action == "exists":
            existed += 1
            print(f"  = exists {label} (ID:{detail} already present)")
        else:  # add
            res = detail
            if res.errors:
                errored += 1
                print(f"  ✗ ERROR  {label}: {'; '.join(res.errors)}")
            else:
                added += 1
                for warning in res.warnings:
                    print(f"    ⚠️  {warning}")
                print(f"  + add    {res.item_line}")

    verb = "Added" if commit else "Would add"
    print(f"\n{verb} {added}, skipped {skipped}, already present {existed}, errors {errored}.")
    if not commit:
        print("DRY RUN — pass --commit to write inventory.md")
    return 1 if errored else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("staging", type=Path, help="reviewed shopping staging YAML")
    ap.add_argument(
        "--inventory",
        type=Path,
        help="inventory.md to edit (default: the one next to the staging file's staging/ directory, else ./inventory.md)",
    )
    ap.add_argument("--commit", action="store_true", help="actually write (default: dry run)")
    ap.add_argument("--no-bb-check", action="store_true", help="skip the food-without-best-before check")
    ap.add_argument("--strict", action="store_true", help="treat unresolved categories as errors")
    ap.add_argument("--lang", default=None, help="vocabulary language (default: en)")
    ap.add_argument("--default-container", default="floating", help="container for rows without a location")
    args = ap.parse_args(argv)
    if args.inventory is None:
        args.inventory = inventory_for(args.staging)

    if not args.inventory.exists():
        print(f"❌ {args.inventory} not found", file=sys.stderr)
        return 2

    staging = yaml.safe_load(args.staging.read_text(encoding="utf-8"))
    from inventory_md.config import Config

    try:
        results = import_staging(
            staging,
            args.inventory,
            commit=args.commit,
            check_bb=not args.no_bb_check,
            strict=args.strict,
            lang=args.lang,
            default_container=args.default_container,
            tingbok_url=Config().tingbok_url,
        )
    except ValueError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2

    rc = _print_report(results, args.commit)
    if args.commit:
        lost = missing_ids(args.inventory, results)
        if lost:
            print(_lost_lines_message(args.inventory, results, lost), file=sys.stderr)
            return 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
