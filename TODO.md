# TODO — purchase-pipeline

Tasks 0–7, all filed while processing the 2026-07-24 Sozopol shopping trip, are
done and have been removed from this file (2026-08-02); see git history for the
notes, and README.md for the design rules they settled. What is left below is
what has not been finished.

Every task assumes the project conventions in `~/.claude-personal/CLAUDE.md`:
write the failing test first, then implement; type-annotate public APIs; update
docs and CHANGELOG; commit with `git-ai-commit`; don't push without being asked.

---

## DONE 2026-08-06: `osm-add-shop --commit` has run against the live API

Created `NODE:14077646501` — ЛЗ Яхтен магазин, a chandlery at Варна Морска гара
that was genuinely absent from OSM. The whole path is now exercised: live
Overpass duplicate check, OAuth token, changeset open/create/close. The user
registered the OAuth application themselves, as this item always said they would
have to.

Two things to fix, both found by this first real run (the first is done):

* **DONE 2026-12-08: a missing `publish` extra now fails `--commit` before any
  network call.** It used to surface only at upload, after the Overpass
  round-trip and both previews. `--commit` now imports `osmapi` and `niquests`
  up front and stops with a `pip install …` line; a dry run still needs neither.
* **`osm-auth` cannot be driven through a non-interactive stdin.** The workflow
  guide tells the agent to hand interactive commands to the user via the `!`
  prefix, but that gives the process no tty, so `input("code: ")` dies with
  `EOFError` after the authorize URL has already been printed. Piping the code in
  is not a workaround either, because the PKCE verifier is regenerated per run and
  the code is bound to the previous challenge. Making it resumable — persist the
  verifier next to the printed URL, accept `--code` on a second invocation — would
  let the whole flow be driven from a session instead of needing a second terminal.

## Superseded: `osm-add-shop --commit` has never run against the live API

Every other path is tested and was rehearsed against live Overpass, but the
upload itself is unexercised. It needs two things that cannot be arranged on
demand:

* an OAuth application registered by tobixen — that registration names *them* as
  the editor, so it is not an agent's to do;
* a genuinely unmapped shop.

When the first real one turns up, rehearse against the dev server first:
`--api https://master.apis.dev.openstreetmap.org`.

**Update 2026-08-05: the unmapped shop has turned up, and everything up to the
write now works against live data.** ЛЗ Яхтен магазин (a chandlery at Варна
Морска гара) is not in OSM; the user surveyed it and asked for it to be added.
The run got through the duplicate check against live Overpass ("3 POI(s) nearby,
none of them this shop") and printed the node and changeset, then stopped exactly
where this item predicted, on `❌ no OSM token`. So the only untested code is the
changeset open/create/close. The pending invocation, ready to re-run once
`osm-auth --client-id …` has been done:

```bash
osm-add-shop --lat 43.19229626619297 --lon 27.92132028759554 \
    --name "ЛЗ Яхтен магазин" --shop boat --tag "name:en=LZ Yacht Shop" --commit
```

Worth noting two behaviours that were confirmed by accident and are exactly
right: when Overpass returned 504 the tool refused to write at all rather than
proceed without a duplicate check, and the duplicate check passing meant no
`--not-a-duplicate-of` flags were needed — which is the only honest outcome for
an agent, since it cannot look at a map link.

## DONE 2026-08-05: `lidl-history --fetch` ran against the live API

Lives in [order-scrapers](https://github.com/tobixen/order-scrapers), not here.
Previously exercised only against a stub downloader. On 2026-08-05 the real fetch
ran with a logged-in Lidl+ browser session and appended 48 records; the
`--country` flag was not needed, as the config supplies it. Two notes for the
consumer side, which is this project:

* it writes `~/regnskap/lidl-history.jsonl` now, while `shop-import --receipt`
  still reads shopping-analyzer's `~/regnskap/lidl_receipts.json`. Both are
  produced by the same run, but `shop-import --help` and the workflow guide only
  mention the latter, so which file is which is easy to get wrong. (Since 2026-11-29
  `shop-import --help` names both and says which one it reads.)
* trips selected by `--date` worked correctly for two same-chain, different-branch
  visits.

## Optional: derive the Billa branch key from the receipt

`match_shop_osm` now requires an exact branch key, which closed the bug. For
Lidl the key is now filled in automatically (see the DONE entry below), by a
`branch_key` rule in `receipt-formats.json` applied to the export's `store`
field. Billa is still open: its receipts are hand-transcribed, so the `shop`
is whatever the transcriber typed, and there is no field to apply a rule to. And it
is not as trivial as it looks — the
2026-07-24 Billa receipt carries two different addresses, the company's
registered address in the header (`СОЗОПОЛ УЛ. ИНДУСТРИАЛНА 3`) and the actual
store address in the card-terminal footer (`УЛ. РЕПУБЛИКАНСКА 5`). OSM matches
the footer. Which address to trust is a per-chain rule, so it belongs in
`src/purchase_pipeline/data/receipt-formats.json`.

## Bug: `shop-import` does not match a bare in-store scan to its `lidl-` candidate

Found 2026-10-08 (Lidl 2026-10-07). The photo scan of the rice reads `20358037`,
and the receipt line's own candidate list (from tingbok) carries `lidl-20358037`
at score 1.0. The importer compares them as strings, so it reported "no receipt
line lists EAN 20358037 as a candidate" and left the photo loose. Yogurt and
pork scans went the same way. Normalise both sides with the same shop-prefix
logic before comparing — `tingbok_push.canonical_ean()`, which
`staging-to-inventory` already uses.

## `chain_key()` and `chain_slug()` disagree on Cyrillic shop names

Found in review 2026-10-19. Two functions name "the chain of a shop", both from
the first token: `shop_names.chain_key("Кауфланд Варна")` transliterates to
`kaufland`, while `tingbok_push.chain_slug()` returns `None` on purpose, so a
non-Latin prefix is never built. A shop written in Cyrillic therefore gets
same-chain matching in `shop-import` but bare in-store EANs from `tingbok-push`
and `staging-to-inventory`, the mismatch the shop-prefix fix set out to remove.
Build both on one tokeniser. Whether the tingbok prefix should transliterate
is a decision about tingbok keys, so settle that first.

## `shopping-context` misses a cached branch spelled in the other script

Found 2026-10-29. `shopping-context "Одесос"`, `"Котва"` and `"Яхтен"` all
printed "not cached", although all three branches are cached, under keys whose
chain name is in Latin script (`Odesos Varna ул. Сан Стефано 23`, `Kotva Varna ул. Сан Стефано`,
`LZ Yahten magazin Varna Морска гара ул. Вълнолома`). The receipt prints the
shop in Cyrillic, which is what one naturally types, so the candidate list
that is supposed to name the branches came back empty. The OSM ids had to be
dug out of the comments in old staging files.

Exact-key resolution stays as it is: substring resolution once sent a Sozopol
trip to the Varna Billa. But the candidate *listing* should transliterate both
sides before comparing, and also match the `shop:` values of the staging files
that `shopping-context` already lists under "Recent staging files". Same tokeniser question as `chain_key()`
above.

## Not this project: `inventory-md edit --tag ""` leaves a bare `tag:`

Found 2026-10-08. Clearing an item's only tag with `--tag ""` wrote
`… ID:x tag: EAN:…` instead of dropping the field; it was fixed by hand. The
other fields treat an empty value as "remove". Belongs in inventory-md.

## DONE 2026-12-10: `shop-import` writes the Lidl branch key, and warns when a shop will not resolve

Found 2026-08-05. `shop-import` set `shop: Lidl Varna` on every Lidl trip,
while `match_shop_osm` wants an exact branch key (`Lidl Varna ул. Битоля 1А`),
so the staging file and the imported ledger rows had to be rewritten by hand
before Open Prices could run — 44 ledger rows on that trip.

The export's `store` field (`Варна – ул. Битоля 1А`, also in `store_details`)
names the branch, so the Lidl entry in `receipt-formats.json` now carries a
`branch_key` rule, and `shop-import` builds `Lidl Varna ул. Битоля 1А` from it
when the receipt is a Lidl export (it has an `id` or `store_details`) and
neither the receipt nor `--shop` names a shop. `purchase-ledger import-lidl`
names the shop the same way, so the reviewed staging import still enriches
the raw rows instead of booking every line twice. Whatever shop it ends up
writing, `shop-import` warns, with the related cached branch keys, when it
will not resolve against the shop→OSM cache — and also when it names no
branch (`Lidl Varna`, a bare chain), even if the cache holds it.

Left over, for the user:

* the cache still holds a bare `Lidl Varna` key (→ WAY 235500005, the
  Варненчик store). It resolves, so a staging file saying `Lidl Varna` maps
  every Lidl trip to that one branch — the 2026-07-24 Sozopol bug through the
  cache. `shop-import` now warns about it, but `openprices-publish` still
  accepts it. Delete it once no ledger row needs it.
* Lidl renamed the Варненчик store in its export: `бул. Вл. Варненчик 257`
  until 2026-11, `бул. Владислав Варненчик 257` since. The derived key for the
  new spelling is not cached; `osm-resolve --save-as "Lidl Varna бул. Владислав
  Варненчик 257" --pick WAY:235500005` would add it (shop-import warns until then).
  `бул. Република 62` is not cached at all.
* `purchase-ledger import-lidl` now books the derived branch key too. Trips
  booked before this change stay under `Lidl Varna`, and the shop is part of a
  row's identity: **do not re-run `import-lidl --all`** over them, or every line
  is booked a second time. Rewriting the old rows' `shop` (and their staging
  files') to the branch key would make `--all` safe again.

## DONE 2026-11-29: `shop-import --help` documents the hand-transcribed receipt format

Found 2026-09-24. The shape that works is `{date, shop, currency, total,
items[{name, price, quantity, unit?, unit_price?}]}`, and the only way to learn
it was to read the code or an earlier session's JSON. `--help` now shows an
example and every key, and says which of the two Lidl files is the input.

## `openprices-publish --only` silently ignores codes that match nothing

Found 2026-10-05 in code review. A mistyped `--only` code publishes just the
lines that did match; when none match, the run says "Nothing to publish (no EAN
rows …)", which points at the ledger rather than the typo. Report every `--only`
code that matched no row and exit non-zero.

## DONE 2026-12-09: the inventory stage verifies its writes survived

Found 2026-09-24. A parallel session rebuilt the Oslo house inventory's `inventory.md`
between the pipeline's write and the commit, and the new item lines vanished
without a word. `staging-to-inventory --commit` now re-parses the file after
writing and exits 1, naming every missing `ID:`, so `purchase-pipeline` leaves
the stage pending. This only narrows the window: a rewrite after the stage
finished but before the commit still goes unnoticed.

## `osm-resolve` is useless while Overpass is down

Found 2026-09-24. overpass-api.de answered 504/429 for most of two sessions and
the mirrors timed out. The main API's `GET /api/0.6/map?bbox=…` still answered,
and found Carrefour București by hand with `curl`; for a small radius it can
answer the same "what is mapped here" question. A fallback (or `--endpoint osm-api`)
would keep the lookup inside the listed commands, and would give `osm-add-shop`
a duplicate check that works on such days.

## An exact tingbok candidate may override ambiguous photo evidence

Found 2026-09-24 in review, not yet reproduced. When `associate_photos` refuses
to place a line because several photographed EANs match it, the code review read
`fill_eans_from_candidates` (`shop_import.py`) as filling `ean` from a score-1.0
candidate anyway — so the photos say "ambiguous" and the staging file says
certain. Check with a test before changing anything; if it holds, a line the
photo matcher flagged should be left for review.

## tingbok: a receipt-name match reports only one shop per EAN

`shop-import` fills a repeat purchase only from a score-1.0 candidate observed
at the same chain, using the `shop` that `/api/ean/search` returns. That is the
shop of the *first* best-scoring observation for the EAN, so a product whose
till string was seen at both Lidl and Kaufland reports just one of them, and a
genuine same-chain repeat can be left for review (the safe direction). The
`shop=` filter is an exact branch-string match, so it cannot ask "at this
chain" either. Proposed tingbok change: return every shop the matching name was
observed at (`shops: [...]`), or accept a chain filter.

## openprices-publish cannot correct a published price

A wrong field on an already-published price (2026-10-08: Kaufland "#XTRA"
discount sent as `SALE`, should be `LOYALTY_PROGRAM`, price id 343191) can only
be fixed by a raw `curl -X PATCH /api/v1/prices/ID` with the token. Proposed:
an `openprices-publish --fix PRICE_ID FIELD=VALUE` (or a separate command) that
reuses the token and the discount-type validation, and reads the row back.

## Two receipts on one day share one photo set

Lidl 2026-10-28: two receipts from one visit (the till split the basket), one
photo stream. `shop-import` was run once per receipt with the same
`barcodes.json`, and each run matched every photo on its own. The Панагюрска
луканка scan (`170824`) was correctly put on the луканка line of receipt 1 *and*
on `ПРЕСЕН ЛУК ВРЪЗКА` of receipt 2, a 0.51 fuzzy candidate, with its bb. Both
staging files also printed the same ~55 loose photos.

Either accept several receipts in one `shop-import` run and match photos against
their union, or let a second run skip photos the first one claimed.

The bare-scan bug above is still open and caused most of that loose-photo list:
`20974619`, `20039547`, `20051389`, `20113476`, `20324599` and `20529437` were
all left loose although the line's candidate list carries the `lidl-` form.

## Not this project: `lidl-history --fetch` prints the gross total

Found on the same Lidl 2026-10-28 run. `lidl-history --fetch` prints the
**gross** total (130.69 / 60.66) in its summary, although the record's
`total_price` holds the amount paid after Lidl Plus discounts (125.20 / 60.01),
which is what goes in the diary. Print the paid total, or both. Belongs in
order-scrapers.

## `off-upload` cannot write nutrition values or ingredients text

The products YAML only carries names, brands, quantity, categories, stores,
countries and images, so a new product lands on OFF with photos but no
nutrition table and no ingredient list; somebody has to type them in by hand
from the photos. The OFF write API takes both: `nutriment_<name>` fields
(`energy-kcal`, `energy-kj`, `fat`, `saturated-fat`, `carbohydrates`, `sugars`,
`proteins`, `salt`, …) with `nutrition_data_per=100g`, and
`ingredients_text_<lang>`.

Proposed: optional `nutrition:` (a mapping per 100 g) and `ingredients_text:`
keys in the YAML, shown in the dry run, written on `--commit` and checked in
the read-back verification.

First real case: Мургаш кисело мляко с каймак 4% 900 g, `3800235752111`
(Одесос, 2026-10-26), uploaded without them. Its values are in the header of
the inventory repo's `staging/off-products-2026-10-26.yaml`: 66 kcal / 277 kJ,
fat 4.0 (saturated 3.0), carbohydrates 3.5 (sugars 3.5), protein 4.0, salt 0;
ingredients "краве мляко („BG“) и закваска".

## Not this project: best-before OCR quality

The other half of "populate `ean` + `bb` without human photo inspection".
Association is done here; extraction quality — dot-matrix print, foil, curved
surfaces, low-contrast embossing — is tracked in `~/inventory-md/docs/TODO.md`.
Nothing here can improve a date the OCR could not read.

## The ledger drops the weight of hand-written weighed lines

Found 2026-11-11 in code review. A hand-transcribed staging row for weighed
produce is usually written as `mass: 1732g` + `price_unit: kg` with no `qty`,
but `staging_to_rows` reads neither key: the ledger row comes out as `qty: null`,
`unit: pcs`, the gross per-kg price as `unit_price` and the net `line_total` as
`total`, so the weight is lost and the row contradicts itself. `shop-import`'s
own form (`qty: <kg>`, `unit: kg`) is fine, and `staging.py` documents neither
`mass` nor `price_unit`. Affected so far: the 2026-07-26 and 2026-11-01 Billa
trips in `~/regnskap/purchases.jsonl`.

Either convert `mass` + `price_unit` to `qty` kg / `unit: kg` (and derive
`price_net` from the net total when a discount line is present), or refuse such
rows, and document the choice in `staging.py`. Then repair the affected rows.

## `inventory-md parse` copies inventory text and totals into tingbok verbatim

Found reviewing tingbok's data auto-commits of 2026-11-16..19.  Filed
against `tingbok-push`, but checked 2026-12-13: **the leak is not here.**
`tingbok-push` sends names from the receipt or staging file, never from an
inventory line, and dated, shop-stamped prices. The writes below come from
inventory-md's `inventory-md parse` EAN push
(`parse_stages.ean_observation()` / `push_ean_observations()`,
`vocabulary.report_ean_to_tingbok()`), which PUT an `inventory.md` line's
name and `price:` tag as they stood and, before v0.16.0, its
`mass:`/`volume:` too. 4335619053588 shows it in tingbok's history:
`tingbok-push` set `Lidl фиде с яйца 200g / egg noodles`, `200g` (17cdf66,
15:01:16); 30 s later parse overwrote the name with the inventory line's `…
egg noodles (Lidl)` (863dbde), and next day the quantity with its `600g/3`
(eea7f0d). `parse_price_tag()` turns `price:EUR:2.45/6` into `{unit: "6",
shop: null}` with no date. So the fix belongs in inventory-md; the one-off
clean-up of tingbok's `ean-db.json` must wait for it, because
`ean_observation_needed()` re-PUTs any entry whose quantity no longer
matches the inventory line (and the name with it). Count in the 2026-11-19
data: 28 quantities with a `/`, 54 undated prices on 51 EANs.

**Status 2026-12-13: fixed in inventory-md; the data clean-up waits.**

* inventory-md (branch `fix/parse-tingbok-leak`) stops the leak.
  Decisions, each open to overruling:
  * **Name and quantity** only fill gaps: they are sent where tingbok has
    none, after a fresh look, and never overwrite.  A named product with no
    categories is then not pushed at all, as tingbok refuses such a PUT.
  * **Price**: `parse` pushes no prices.  A `price:` tag has no date or
    shop, and its unit may be a pack count; dated prices come from
    `tingbok-push`.
  * **An averaged amount** (`mass:600g/6`) is never sent: the notation is
    only for non-uniform items such as vegetables, so on a barcoded item it
    is probably a mistake, and `inventory-md-check-quality` flags it.  In
    tingbok, such a quantity counts as missing.
* tingbok (branch `fix/clean-inventory-leak`) adds
  `scripts/clean_inventory_leak.py`, which only lists, or writes a cleaned
  copy.  On the 2026-12-12 data it changes 119 of 626 entries: 53 names,
  28 quantities (12 restored from before the leak, 16 removed, all marked
  SUSPICIOUS) and 62 prices.  Check the list before applying it: the note
  patterns miss some, so it also writes the doubtful names to a file for
  editing.
* Left to do: merge both branches, upgrade the inventory-md install that
  runs `parse`, fix the inventory lines behind the SUSPICIOUS entries,
  then run the clean-up against the live data with the service stopped.
