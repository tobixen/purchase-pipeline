"""Tests for inventory_import.py — pushes reviewed staging items into inventory.md.

The importer maps each `add_to_inventory` staging row to an
``inventory_md.additem.add_item`` call, so the process-shopping skill can write
a whole shop's items with one command instead of editing markdown by hand.
"""

from datetime import date
from pathlib import Path

import pytest
import yaml
from inventory_md import additem

from purchase_pipeline import inventory_import
from purchase_pipeline.inventory_import import import_staging, missing_ids, staging_item_to_kwargs

_MD = """# Intro

Demo

# ID:floating Items without a fixed location

* category:rice ID:rice-1 bb:2027-01 Rice 1kg

# ID:food1 Pantry

* category:pasta ID:pasta-1 bb:2027-03 Pasta
"""


# --- staging_item_to_kwargs -------------------------------------------------


def test_kwargs_pcs_line():
    item = {
        "receipt_name": "MILK",
        "name": "Whole milk 1l",
        "category": "milk",
        "ean": "7038010068980",
        "bb": "2026-07",
        "qty": 2.0,
        "unit": "pcs",
        "price": 1.29,
        "location": "food1",
        "inventory_id": "milk-1",
        "add_to_inventory": True,
    }
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["container_id"] == "food1"
    assert kw["category"] == "milk"
    assert kw["item_id"] == "milk-1"
    assert kw["ean"] == "7038010068980"
    assert kw["bb"] == "2026-07"
    assert kw["bb_est"] is False
    assert kw["qty"] == "2"
    assert kw["mass"] is None
    assert kw["price"] == "EUR:1.29/pcs"
    assert kw["name"] == "Whole milk 1l"


def test_kwargs_weighed_line_becomes_mass():
    item = {
        "receipt_name": "NEKTARINI",
        "category": "nectarines",
        "qty": 1.768,
        "unit": "kg",
        "price": 2.79,
        "location": "floating",
        "bb": "2026-06",
        "add_to_inventory": True,
    }
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["mass"] == "1.768kg"
    assert kw["qty"] is None
    assert kw["price"] == "EUR:2.79/kg"


def test_kwargs_count_with_total_mass_and_price_unit():
    # by-weight produce sold as a piece count: qty=count, mass=total → total/count,
    # priced per kg via price_unit
    item = {
        "category": "tomatoes",
        "qty": 3,
        "unit": "pcs",
        "mass": "543g",
        "price": 4.59,
        "price_unit": "kg",
        "location": "floating",
        "bb": "2026-06:EST",
    }
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["qty"] == "3"
    assert kw["mass"] == "543g/3"
    assert kw["price"] == "EUR:4.59/kg"


def test_kwargs_single_piece_total_mass_is_bare():
    item = {"category": "onions", "qty": 1, "unit": "pcs", "mass": "436g", "price": 0.66, "price_unit": "kg"}
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["qty"] == "1"
    assert kw["mass"] == "436g"  # single piece → no "/1"
    assert kw["price"] == "EUR:0.66/kg"


def test_kwargs_packaged_multibuy_volume_is_per_unit():
    # Uniform packages: the total is divided out — "qty:6 volume:0.5l", not "3l/6".
    # The "/count" divisor form is reserved for weighed, non-uniform produce.
    item = {"category": "beer", "qty": 6, "unit": "pcs", "volume": "3l", "price": 0.51}
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["qty"] == "6"
    assert kw["volume"] == "0.5l"
    assert kw["price"] == "EUR:0.51/pcs"  # price_unit defaults to unit


def test_kwargs_packaged_multibuy_mayo_2026_11_19():
    # Kaufland 2026-11-19: 2 × 200 ml mayo was written "qty:2 volume:400ml/2".
    item = {"category": "mayonnaise", "qty": 2, "volume": "400ml", "price": 0.71}
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["qty"] == "2"
    assert kw["volume"] == "200ml"


def test_kwargs_packaged_multibuy_mass_is_per_unit():
    item = {"category": "wafer", "qty": 2, "mass": "110g", "price": 0.35}
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["mass"] == "55g"


def test_kwargs_packaged_multibuy_uneven_total_keeps_divisor():
    # A total that doesn't divide cleanly is kept as-is rather than rounded.
    item = {"category": "juice", "qty": 3, "volume": "1l", "price": 1.0}
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["volume"] == "1l/3"


def test_kwargs_weighed_produce_keeps_divisor_even_when_divisible():
    item = {"category": "oranges", "qty": 3, "mass": "834g", "price": 0.99, "price_unit": "kg"}
    assert staging_item_to_kwargs(item, "EUR")["mass"] == "834g/3"
    item = {"category": "tomatoes", "qty": 2, "mass": "600g", "price": 1.95, "price_unit": "kg"}
    assert staging_item_to_kwargs(item, "EUR")["mass"] == "600g/2"


def test_kwargs_bb_est_suffix_split():
    item = {"category": "potatoes", "bb": "2026-09:EST", "unit": "kg", "qty": 1.2, "location": "floating"}
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["bb"] == "2026-09"
    assert kw["bb_est"] is True


@pytest.mark.parametrize(
    "source",
    [
        "estimate",
        "shelf-life estimate",
        "EST from shelf life",
        "inferred",
        # 2026-10-08 Kaufland: a PRINTED date whose provenance note merely
        # compared it with an estimate came out as bb:2028-09-07:EST.
        "photo:IMG_x.jpg (lid; earlier than the 2-year rust estimate)",
        "best-before printed on the lid",
    ],
)
def test_kwargs_bb_source_never_marks_estimate(source):
    # bb_source is provenance text; only ``:EST`` or ``bb_est: true`` mark a guess.
    item = {"category": "potatoes", "bb": "2028-09-07", "bb_source": source, "location": "floating"}
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["bb"] == "2028-09-07"
    assert kw["bb_est"] is False


def test_kwargs_bb_est_key_marks_estimate():
    # The separate ``bb_est: true`` key is the form shop_import/review writes when
    # the date is a shelf-life guess; it used to be dropped silently, recording the
    # guess as a hard fact.
    item = {"category": "rice", "bb": "2027-01-01", "bb_est": True, "location": "floating"}
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["bb"] == "2027-01-01"
    assert kw["bb_est"] is True


def test_kwargs_bb_est_key_and_suffix_agree():
    item = {"category": "rice", "bb": "2027-01-01:EST", "bb_est": True, "location": "floating"}
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["bb"] == "2027-01-01"
    assert kw["bb_est"] is True


def test_kwargs_bb_est_false_conflicting_with_suffix_raises():
    item = {"category": "rice", "bb": "2027-01-01:EST", "bb_est": False, "location": "floating"}
    with pytest.raises(ValueError, match="EST"):
        staging_item_to_kwargs(item, "EUR")


def test_kwargs_non_boolean_bb_est_raises():
    item = {"category": "rice", "bb": "2027-01-01", "bb_est": "yes", "location": "floating"}
    with pytest.raises(ValueError, match="bb_est"):
        staging_item_to_kwargs(item, "EUR")


def test_kwargs_skip_when_add_to_inventory_false():
    item = {"category": "chewing-gum", "add_to_inventory": False, "location": "floating"}
    assert staging_item_to_kwargs(item, "EUR") is None


def test_kwargs_default_container_when_no_location():
    item = {"category": "milk", "bb": "2026-07", "add_to_inventory": True}
    kw = staging_item_to_kwargs(item, "EUR", default_container="floating")
    assert kw["container_id"] == "floating"


def test_kwargs_name_falls_back_to_receipt_name():
    item = {"category": "milk", "bb": "2026-07", "receipt_name": "PRYASNO MLYAKO", "location": "food1"}
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["name"] == "PRYASNO MLYAKO"


@pytest.mark.parametrize(
    "ean, shop, expected",
    [
        ("20404741", "Lidl Varna бул. Владислав", "lidl-20404741"),  # in-store PLU
        (20404741, "Lidl", "lidl-20404741"),  # YAML may parse it as an int
        ("lidl-20404741", "Lidl", "lidl-20404741"),  # already prefixed
        ("3800123456789", "Lidl", "3800123456789"),  # global EAN-13
        ("20404741", "", "20404741"),  # no shop to derive a prefix from
        (None, "Lidl", None),
    ],
)
def test_kwargs_shop_prefixes_instore_ean(ean, shop, expected):
    """Same key tingbok-push uses, so inventory-md-check-quality stays quiet."""
    item = {"category": "ham", "bb": "2026-11", "ean": ean, "location": "food1"}
    kw = staging_item_to_kwargs(item, "EUR", shop=shop)
    assert kw["ean"] == expected


# --- import_staging ---------------------------------------------------------


@pytest.fixture
def md_path(tmp_path: Path) -> Path:
    p = tmp_path / "inventory.md"
    p.write_text(_MD, encoding="utf-8")
    return p


_STAGING = {
    "session": "2026-06-14",
    "shop": "Lidl",
    "currency": "EUR",
    "receipt_total": 3.27,  # 1.29 milk + 2 × 0.99 chocolate; the bag is free
    "items": [
        {
            "category": "milk",
            "name": "Whole milk",
            "bb": "2026-07",
            "qty": 1.0,
            "unit": "pcs",
            "price": 1.29,
            "location": "food1",
            "inventory_id": "milk-2026-06-14",
            "add_to_inventory": True,
        },
        {
            "category": "chocolate",
            "name": "Dark chocolate",
            "bb": "2026-12",
            "qty": 2.0,
            "unit": "pcs",
            "price": 0.99,
            "location": "floating",
            "inventory_id": "chocolate-2026-06-14",
            "add_to_inventory": True,
        },
        {
            "category": "shopping-bag",
            "name": "Plastic bag",
            "add_to_inventory": False,
            "location": "floating",
        },
    ],
}


def test_import_staging_dry_run_writes_nothing(md_path: Path):
    results = import_staging(_STAGING, md_path, commit=False)
    assert md_path.read_text(encoding="utf-8") == _MD
    actions = [action for _item, action, _res in results]
    assert actions.count("add") == 2
    assert actions.count("skip") == 1


def test_import_staging_commit_writes_all(md_path: Path):
    results = import_staging(_STAGING, md_path, commit=True)
    text = md_path.read_text(encoding="utf-8")
    assert "ID:milk-2026-06-14" in text
    assert "ID:chocolate-2026-06-14" in text
    assert "Plastic bag" not in text
    # milk landed in food1, chocolate in floating
    assert "milk-2026-06-14" in text.split("# ID:food1")[1]
    add_results = [res for _i, action, res in results if action == "add"]
    assert all(not r.errors for r in add_results)


def test_import_staging_skips_existing_id(md_path: Path):
    staging = {
        "session": "2026-06-14",
        "currency": "EUR",
        "items": [
            {
                "category": "rice",
                "bb": "2027-01",
                "location": "floating",
                "inventory_id": "rice-1",
                "add_to_inventory": True,
            },
        ],
    }
    results = import_staging(staging, md_path, commit=True)
    assert [a for _i, a, _r in results] == ["exists"]
    assert md_path.read_text(encoding="utf-8") == _MD


def test_import_staging_writes_est_marker_for_bb_est_key(md_path: Path):
    # End-to-end regression for the silently-dropped ``bb_est: true``: the written
    # line must carry the :EST marker, not a bare (asserted) date.
    staging = {
        "session": "2026-07-21",
        "currency": "EUR",
        "items": [
            {
                "category": "rice",
                "name": "Rice",
                "bb": "2027-01-01",
                "bb_est": True,
                "location": "food1",
                "inventory_id": "rice-2026-07-21",
                "add_to_inventory": True,
            },
        ],
    }
    import_staging(staging, md_path, commit=True)
    text = md_path.read_text(encoding="utf-8")
    assert "bb:2027-01-01:EST" in text


def test_import_staging_rejects_multishop(md_path: Path):
    with pytest.raises(ValueError, match="shops"):
        import_staging({"shops": []}, md_path, commit=False)


def test_import_staging_autogen_id_for_food(md_path: Path):
    staging = {
        "session": "2026-06-14",
        "currency": "EUR",
        "items": [
            {
                "category": "milk",
                "bb": "2026-07",
                "unit": "pcs",
                "qty": 1.0,
                "location": "food1",
                "add_to_inventory": True,
            },
        ],
    }
    results = import_staging(staging, md_path, commit=True, today=date(2026, 6, 14))
    _i, action, res = results[0]
    assert action == "add"
    assert res.item_id == "milk-2026-06-14"
    assert "ID:milk-2026-06-14" in md_path.read_text(encoding="utf-8")


def test_import_staging_shop_prefixes_instore_ean(md_path: Path):
    staging = {
        "session": "2026-06-14",
        "shop": "Lidl Varna",
        "currency": "EUR",
        "items": [
            {
                "category": "ham",
                "name": "Deli ham",
                "bb": "2026-06-20",
                "ean": "20404741",
                "location": "food1",
                "inventory_id": "ham-2026-06-14",
            },
        ],
    }
    import_staging(staging, md_path, commit=True)
    text = md_path.read_text(encoding="utf-8")
    assert "EAN:lidl-20404741" in text


def test_kwargs_per_piece_produce_weighed_at_home_keeps_divisor():
    # 3 avocados sold per piece, the 600 g weighed at home: nobody measured a
    # 200 g avocado, so the measured total stays "600g/3" rather than being
    # divided into a fake per-unit size.
    item = {
        "category": "avocado",
        "qty": 3,
        "unit": "pcs",
        "mass": "600g",
        "price": 0.89,
        "measured_total": True,
    }
    kw = staging_item_to_kwargs(item, "EUR")
    assert kw["qty"] == "3"
    assert kw["mass"] == "600g/3"
    assert kw["price"] == "EUR:0.89/pcs"


def test_kwargs_measured_total_false_still_divides_packages():
    item = {"category": "wafer", "qty": 2, "mass": "110g", "price": 0.35, "measured_total": False}
    assert staging_item_to_kwargs(item, "EUR")["mass"] == "55g"


@pytest.mark.parametrize("value", ["false", "true", "yes", 1, 0])
def test_kwargs_measured_total_must_be_a_real_bool(value):
    # YAML `measured_total: "false"` is a non-empty string; read by truthiness it
    # would silently mean true.  Anything but a bool (or absent) is refused.
    item = {"category": "avocado", "qty": 3, "mass": "600g", "price": 0.89, "measured_total": value}
    with pytest.raises(ValueError, match="measured_total"):
        staging_item_to_kwargs(item, "EUR")


# --- the writes must survive until the stage is marked done ----------------
#
# 2026-09-24: a parallel session rebuilt inventory.md between the pipeline's
# write and the commit, and the new item lines vanished without a word.


def test_missing_ids_empty_after_a_normal_commit(md_path: Path):
    results = import_staging(_STAGING, md_path, commit=True)
    assert missing_ids(md_path, results) == []


def test_missing_ids_names_lines_lost_to_a_rebuild(md_path: Path):
    results = import_staging(_STAGING, md_path, commit=True)
    md_path.write_text(_MD, encoding="utf-8")  # someone else's rebuild wins
    assert missing_ids(md_path, results) == ["milk-2026-06-14", "chocolate-2026-06-14"]


def test_missing_ids_covers_autogenerated_and_existing_ids(md_path: Path):
    staging = {
        "session": "2026-06-14",
        "currency": "EUR",
        "items": [
            {"category": "milk", "bb": "2026-07", "location": "food1", "add_to_inventory": True},
            {"category": "rice", "bb": "2027-01", "location": "floating", "inventory_id": "rice-1"},
        ],
    }
    results = import_staging(staging, md_path, commit=True, today=date(2026, 6, 14))
    md_path.write_text(_MD.replace("* category:rice ID:rice-1 bb:2027-01 Rice 1kg\n", ""), encoding="utf-8")
    assert missing_ids(md_path, results) == ["milk-2026-06-14", "rice-1"]


def test_missing_ids_ignores_dry_run_skips_and_errors(md_path: Path):
    staging = {
        "session": "2026-06-14",
        "currency": "EUR",
        "items": [
            {"category": "milk", "bb": "2026-07", "location": "nowhere", "inventory_id": "milk-x"},
            {"category": "bag", "add_to_inventory": False},
        ],
    }
    assert missing_ids(md_path, import_staging(staging, md_path, commit=True)) == []
    assert missing_ids(md_path, import_staging(_STAGING, md_path, commit=False)) == []


def test_main_fails_when_a_written_line_vanishes(md_path: Path, tmp_path: Path, monkeypatch, capsys):
    staging = tmp_path / "staging.yaml"
    staging.write_text(yaml.safe_dump(_STAGING), encoding="utf-8")
    monkeypatch.setattr("inventory_md.config.Config", lambda: type("C", (), {"tingbok_url": None})())

    real_add = additem.add_item

    def add_then_lose(*args, **kwargs):
        # The parallel rebuild lands right after this stage's last write.
        res = real_add(*args, **kwargs)
        md_path.write_text(_MD, encoding="utf-8")
        return res

    monkeypatch.setattr(additem, "add_item", add_then_lose)
    rc = inventory_import.main([str(staging), "--inventory", str(md_path), "--commit"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "ID:milk-2026-06-14 (Whole milk)" in err
    assert "ID:chocolate-2026-06-14 (Dark chocolate)" in err
    # Every row has its inventory_id in the staging file, so a re-run is safe.
    assert "Re-run to write them again" in err
    assert "new IDs" not in err


def test_main_fails_when_an_existing_line_vanishes(md_path: Path, tmp_path: Path, monkeypatch, capsys):
    # rice-1 is skipped as 'exists', then lost to the rebuild; the milk row has
    # no inventory_id in the staging file, so its ID was generated and a re-run
    # would write it once more under a new ID.
    staging_data = {
        "session": "2026-06-14",
        "currency": "EUR",
        "items": [
            {"category": "rice", "name": "Rice 1kg", "location": "floating", "inventory_id": "rice-1"},
            {"category": "milk", "name": "Whole milk", "bb": "2026-07", "location": "food1"},
        ],
    }
    staging = tmp_path / "staging.yaml"
    staging.write_text(yaml.safe_dump(staging_data), encoding="utf-8")
    monkeypatch.setattr("inventory_md.config.Config", lambda: type("C", (), {"tingbok_url": None})())

    real_add = additem.add_item

    def add_then_lose_rice(*args, **kwargs):
        res = real_add(*args, **kwargs)
        md_path.write_text(
            md_path.read_text(encoding="utf-8").replace("* category:rice ID:rice-1 bb:2027-01 Rice 1kg\n", ""),
            encoding="utf-8",
        )
        return res

    monkeypatch.setattr(additem, "add_item", add_then_lose_rice)
    rc = inventory_import.main([str(staging), "--inventory", str(md_path), "--commit"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "ID:rice-1 (Rice 1kg)" in err
    assert "Re-run to write them again" not in err
    assert "writes again, under new IDs" in err
    assert "ID:milk-" in err.split("new IDs", 1)[1]
    assert "Whole milk" in err.split("new IDs", 1)[1]


def test_main_succeeds_when_the_writes_survive(md_path: Path, tmp_path: Path, monkeypatch):
    staging = tmp_path / "staging.yaml"
    staging.write_text(yaml.safe_dump(_STAGING), encoding="utf-8")
    monkeypatch.setattr("inventory_md.config.Config", lambda: type("C", (), {"tingbok_url": None})())
    assert inventory_import.main([str(staging), "--inventory", str(md_path), "--commit"]) == 0
