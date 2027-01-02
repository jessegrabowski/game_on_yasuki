# Card data and images

How card data, printings, errata, and art are stored, edited, and loaded.

## Source of truth

**The committed YAML files are the source of truth.** Card text, stats, printings, errata, and the
image manifests all live in version-controlled YAML under `src/yasuki_core/assets/database/`. Edit
those and reload the database.

Image **bytes** are the one thing never committed. They live in the R2 bucket (durable) and a local
`sets/` cache. Everything else about a card is in the repo.

## Where everything lives

| What | Path | Tracked? | Role |
|------|------|----------|------|
| Card data (per set) | `src/yasuki_core/assets/database/sets/<slug>.yaml` | Yes (git) | Titles, text, stats, keywords, per-printing fields |
| Documents (per source) | `src/yasuki_core/assets/database/documents/<name>.yaml` | Yes (git) | **Errata**: one file per published source, one entry per card it changes |
| Image manifests (per set) | `src/yasuki_core/assets/database/images/<slug>.yaml` | Yes (git) | Maps `(card_id, printing_id)` -> image files + sha256 + dhash + art_dhash |
| Set metadata | `src/yasuki_core/assets/database/set_info.yaml` | Yes (git) | Set names, codes, release dates, arcs |
| Schema | `src/yasuki_core/assets/database/schema.sql` | Yes (git) | The Postgres schema |
| Local image cache | `sets/<slug>/<file>.jpg` | No (gitignored) | Image **bytes**, served locally |
| Durable image store | R2 bucket `l5r-card-images` | No (cloud) | Image **bytes**, served in production |

**Two planes, kept separate.** *Metadata* (which cards/printings/images exist, their paths + sha256)
is the committed YAML. *Image bytes* live only in R2 and the local `sets/` cache. The manifests
reference bytes by path + sha. The bytes are synced, not versioned.

## Loading Data into the Database

```bash
pixi run install-db --force     # drop + rebuild the card DB from the YAML
```

`install-db` reads the set YAML (`yaml_to_sql`), the documents (`documents_to_sql`) and the image
manifests (`images_to_sql`) into Postgres. Without `--force` it is do-nothing-on-conflict, so use `--force` to pick up edits. The
accounts database is separate and untouched by this.

A rebuild runs in one transaction, from the schema drop to the last row. A server reading the
database meanwhile waits on the drop's locks and then sees the new data, and a load that fails
rolls back to the old data.

`--if-changed` rebuilds only when the sources differ from the last full rebuild. Each full rebuild
records a digest of the card data and of the modules the installer imports, `INSTALLER_SOURCES` in
`install_db.py`, in the `install_state` table. The deployed container runs `install-db
--if-changed` before the server starts, so a release reloads the cards whenever it changed them.

## How images resolve at read time

A manifest stores a relative path `sets/<slug>/<file>`. `IMAGE_BASE_URL` is prefixed at read time:

- Locally, `IMAGE_BASE_URL=/images`, served from the `sets/` directory mount.
- In production, `IMAGE_BASE_URL=https://pub-<id>.r2.dev`, served from R2.

So a card shows art only if (a) its manifest entry exists *and* (b) the bytes exist at that path in
`sets/` (local) or R2 (prod). A missing manifest entry OR missing bytes -> no image.

To populate a fresh `sets/`, pull the bytes down from R2. With the rclone remote configured (R2 is
S3-compatible, so `aws s3` works too):

```bash
rclone copy "$R2_REMOTE:$R2_BUCKET/sets" ./sets   # remote/bucket from .env; copy is additive
```

Without credentials, the public CDN cannot list objects, but specific files remain fetchable by path. See the
[Recovery playbook](#recovery-playbook).

## Recipes

### Fix a Card's Rules Text or Stats

Edit the card's entry in `sets/<slug>.yaml`, then `pixi run install-db --force`. Decks reference the
logical `card_id`, so every deck and search result updates automatically.

### Add a New Printing of an Existing Card

A card is one row keyed by `card_id`, a slug of its extended title: the title, then the subtitle,
then the qualifier its Experienced keyword prints. Each YAML **entry** is one printing. To add a
printing, add another entry with the same title in the new set's YAML, plus its image manifest
entry. Same-set reprints get suffixed printing ids (`<slug>`, `<slug>_2`, ...). Distinct gameplay
versions (e.g. Experienced) slug to distinct ids through their Experienced keyword. A reprint that
adds a subtitle its card's earlier printings lack pins the card's id with an explicit `id:`, or it
would become a different card. The card row shows the newest printing's extended title, and each
printing keeps its own subtitle in `prints.subtitle`.

### How a Card's Canonical Text Is Chosen, and Per-Printing Wording

A card's `cards` row follows the **most-recent-printing (MRP) standard** (CR, Cardinal Rule 2):
its text, stats, keywords, clans, types, decks and extended title come from its newest-released
printing, so a card whose newest printing has an empty text box reads blank. An erratum, being newer
still, then overrides the text and stats. Printings in sets with the same release date are ordered by set
file name, and a set with no release date counts as oldest. Legality is the exception: a card is
legal in every format any of its printings lists. Every read path and the primary search use these
values.

When a specific printing's wording genuinely differs (a reprint reworded the ability) and you want
that phrasing preserved and searchable, add an optional `print_text:` to that printing's entry:

```yaml
- title: Kakita Toshimoko
  text: 'Battle: ...'          # feeds the card's canonical text via the MRP rule
  # ...printing fields...
  print_text: 'Kenshinzen Battle: ...'   # this printing's own wording (overrides the canonical text)
```

`print_text` is stored on the `prints` row (`prints.rules_text`). When absent the column is NULL and
every reader falls back to the card's canonical text. Text search matches a card when the phrase is in
its current text **or** in any printing's `print_text`, so an old reprint's phrasing stays findable
even after the card's current wording drops it. `text:` is unchanged by this. Leave it as the card's
current wording. `print_text` is a pure additive override.

Each `prints` row also carries what its own entry states: `title`, `entry_text` (the entry's
`text:`, NULL when the entry has no such key), the nine stat columns, `is_unique`, `story`, `notes`
and `errata_text`. A stat with no integer value is NULL and kept under `<col>_raw` in
`prints.extra`, as on `cards`. The entry's `is_proxy` and `is_banned` stay on the `cards` row alone.
The entry's `clans`, `types`, `decks` and `keywords` fill `print_clans`, `print_types`,
`print_decks` and `print_keywords`, and its `legality` list fills `print_legalities`. These are
copied from the entry alone, with no MRP fold and no errata, so two printings of a card can
disagree. No reader uses them yet: every read path still serves the `cards` row.

### Issue an Errata (a Revision)

Errata are a **revision time-axis, orthogonal to printings**, so a card can have many printings
*and* many errata independently. **Append**, never overwrite: leave the card's `text:` in its set
file untouched and record the erratum in a document file. A document is one published source, such
as an errata sheet, and its file under `documents/` holds one entry per card the source changes. Add
an entry to the source's file, or create the file if the source is new:

```yaml
title: Onyx Lives July 2026 Errata
issuer: The Onyx Lives Project
date: 2026-07-01                                      # required, must parse
url: https://sites.google.com/.../july-2026-errata    # optional; where it was announced
entries:
- card: what_have_you_done                            # the card id
  printing: chaos_reigns_part_iii                     # the printing the erratum amends
  text: '<b>Open:</b> Dishonor a target Personality...'  # the new wording
  art: what_have_you_done__errata_2026_07.jpg         # optional; the new render
  # optional integer stat changes, e.g.
  # stats:
  #   force: 5
  # optional; the card's whole keyword list after the change, e.g.
  # keywords:
  # - Courtier
  # - Loyal
```

The file's name without `.yaml` is the document's id. `printing` is a printing id of the card: the
set's slug, suffixed `_2`, `_3` when the card has several printings in that set. That printing's
text becomes revision 0, the wording the history view compares against, and its set directory holds
the `art` file.

On reload, the loader mirrors the **newest** revision's text (and any stat and keyword changes) onto
the `cards` row, so every read path and deck shows the current wording. It records the full ordered
history in `card_revisions` (revision 0 = original, highest index = current). The card page shows
the current text with an **errata badge** and an expandable history. The errata render leads the art
carousel with the pre-errata art one click away.

A missing or unparseable `date` is a hard error (loud, not a silent null), and so is an entry that
names a card id or printing the set files lack, a stat change that is not an integer stat, or
`keywords` that are not a list of strings.

An entry's `keywords` replaces the card's whole keyword list, so it states every keyword the card
has after the change, as the set file would. An entry without the key leaves the keywords as they
were. The loader writes the newest list any revision gives to `card_keywords` and records each
revision's own list in `card_revisions.keywords`, with revision 0 holding the list of the printing
the oldest erratum names. The compare view shows the keywords an erratum added or removed above the
text diff. The printing's entry in the set file keeps the
keywords it was printed with, which stay in `print_keywords`.

Errata cover **text, art, stats and keywords**. Type, clan, uniqueness, title and flavor-text
errata are *not* yet modelled.

### Add or Replace Card Art (Including Errata Renders)

An errata render is just a card image, so it lives in `sets/` and R2 like every other one. To add or replace any card's art:

1. Produce an optimized progressive JPEG (quality ~95, native dimensions) at `sets/<slug>/<file>.jpg`
   using a ~10-line PIL script from whatever source you have (e.g. the errata announcement image).
2. For an errata, name it to match the document entry's `art:` field (which becomes
   `card_revisions.image_path`, e.g. `sets/chaos_reigns_part_iii/what_have_you_done__errata_2026_07.jpg`).
3. Push to R2 so it serves in production and survives a `sets/` wipe (below).
4. For a new manifest entry, fill in its perceptual hashes with
   `pixi run python -m yasuki_core.install.hash_images sets`. It adds the `dhash` and `art_dhash`
   lines to every manifest entry that lacks either and whose image is in `sets/`. The deck
   builder's PDF import identifies card images by `dhash` and the source of borrowed art by
   `art_dhash`, so a printing without them cannot be imported that way. The art hash covers the
   art window of the card's layout, which the tool reads from the card's types in the set YAML
   and its set's date in `set_info.yaml`. Changing an art rect in `art_layout.json`, or replacing
   an image under the same file name, leaves stored hashes stale: run the tool with `--rehash`,
   which hashes every image again and rewrites the lines that changed.

There is no separate tracked source directory: the JPEG in `sets/` + R2 is the canonical copy, exactly
as for archive-materialized cards.

### Sync image bytes to R2

```bash
pixi run sync-images              # dry run (shows what would upload)
pixi run sync-images -- --execute # upload for real (needs R2_REMOTE + R2_BUCKET / rclone configured)
```

This mirrors `sets/` (and bundled overlays/defaults) to R2. **It is a mirror.** It deletes remote objects not present locally, so only run it against a `sets/`
tree you trust to be complete.

## Recovery playbook

If manifest entries or local bytes go missing (a bad edit, an interrupted sync):

1. **Restore the metadata** from git:
   ```bash
   git checkout -- src/yasuki_core/assets/database/images/
   ```
2. **Restore the bytes** from R2. If you have the rclone remote configured (R2 is S3-compatible, so
   `aws s3` works with `--endpoint-url` too), pull the affected prefix. `copy` is additive and won't
   touch anything else:
   ```bash
   rclone copy "$R2_REMOTE:$R2_BUCKET/sets/<slug>" ./sets/<slug>
   # aws equivalent (endpoint = the R2 S3 API URL, https://<account-id>.r2.cloudflarestorage.com,
   # found in rclone.conf or the Cloudflare dashboard):
   # aws s3 sync "s3://$R2_BUCKET/sets/<slug>" "sets/<slug>" --endpoint-url "$R2_ENDPOINT"
   ```
   Without credentials, the public CDN cannot list objects, but you can fetch known paths one at a time (the
   manifest gives you the paths and sha256 to verify against):
   ```bash
   curl -sS -A "Mozilla/5.0" -o "sets/<slug>/<file>" \
     "https://pub-<id>.r2.dev/sets/<slug>/<file>"
   ```
3. **Rebuild** the database: `pixi run install-db --force`.

## Reference

### Card entry fields (`sets/<slug>.yaml`)

`title`, `types`, `decks`, `keywords`, `text`, stat fields (`gold_cost`, `focus`, `force`, `chi`,
`personal_honor`, `honor_requirement`, `province_strength`, `starting_honor`, `gold_production`),
`legality`, `rarity`, `artist`, `designer`, `flavor_text`, `print_text`, `collector_number`,
`publisher`, `publisher_url`. Optional identity: `id` (explicit card id), `subtitle` (this
printing's subtitle), `is_back` (flip-card back face). Optional: `errata_text` (a legacy free-text
note, distinct from the structured errata in `documents/`).

### `card_states` columns

One row per card and format the card is legal in. `card_id`, `format_name`, `printing_id` (the
printing that format's Cardinal Rule 2 selects, declared per format in
`install/format_metadata.py`), `rules_text` and the nine stat columns of the `cards` row. The text
and stats are that printing's own after the documents dated before the format's arc closed, and an
arc closes the day the next one opens. A card with no printing released before that day takes its
`cards` row. Derived at install and never edited directly. `card_state_inherited_keywords` lists,
per state, the keywords the card inherits from its abilities and its selected printing does not
print.

A game reads these rows through its ruleset. {func}`~yasuki_core.game_setup.build_state_from_deck`
passes the ruleset's `card_format` to {func}`~yasuki_core.database.get_cards_by_names`, which gives
each card its state's text and stats and the keywords, clans, uniqueness and raw stats of the
printing the state selects. A card with no state in that format is read as its `cards` row. The
printing a decklist entry names chooses art only.

### `card_abilities` columns

`card_id`, `format_name`, `position` (0 = first printed), `designators` (`Open`, `Battle`, ... as a
text array, empty for a cost-only production ability), `keywords` (the classifiers that rise to the
card, such as `Political`), `modifiers` (`Repeatable`, `Tireless`, `Absent`, ...), `cost` (the icon
cost as printed, null when free), `rules_text`. Derived from the text of the card's state in that
format by `game_pieces/text_split.py`, so it is never edited directly: fix the text or the splitter
and reload. A card legal in no format has no rows.

### `card_revisions` columns

`card_id`, `revision_index` (0 = original, highest = current), `effective_date`, `document_id` (the
`documents` row that issued the text, null for the original), `rules_text`, `stats` (JSONB stat
overrides), `image_path` (null -> fall back to print art), `notes`. Sparse: only errata'd cards have
rows.

### `documents` columns

`document_id` (the file's name without `.yaml`), `title`, `issuer`, `effective_date`, `url` (where
the source was published).
