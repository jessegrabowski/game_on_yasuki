# Search query language

The deck builder search box accepts a Scryfall-inspired query syntax. Type a query
to filter cards in real time. Click the **?** button next to the box for inline help.

## Quick start

| Query | Finds |
|-------|-------|
| `Doji` | Cards with "Doji" in the name or text |
| `clan:Crane type:personality` | Crane personalities |
| `force>3 is:unique` | Unique cards with Force greater than 3 |

## Field search

| Field | Aliases | Example |
|-------|---------|---------|
| `name:` | -- | `name:Hoturi` (accent-insensitive) |
| `text:` | `o:` (oracle) | `o:battle` |
| `type:` | `t:` | `t:personality` |
| `clan:` | `c:` | `c:Crane` |
| `set:` | `s:` | `s:"Imperial Edition"` |
| `rarity:` | `r:` | `r:rare` |
| `deck:` | `side:` | `deck:fate` |
| `format:` | -- | `format:"Ivory Edition"` |
| `year:` | `yr:` | `year>=2010` |

Values with spaces need quotes: `set:"Imperial Edition"`. `year:` matches a card's
release year against any printing's set, and takes the numeric operators
(`year:2005`, `year>=2010`, `year<2000`).

`format:` takes a format's full name, its one-word arc name, its story name or its edition
name: `format:ivory`, `format:"Ivory Edition"` and
`format:"A Brother's Destiny (Ivory Edition)"` find the same cards. `format:"A Brother's Destiny"`
names both the Ivory Edition and Twenty Festivals formats and matches either.

`rarity:` takes a rarity's full name, or its first letter when no other rarity shares it:
`r:c` is `r:common`, while `r:p` is ambiguous between Promo and Premium. A card matches when any
printing has the rarity. Common, Uncommon and Rare form a ladder that the numeric operators
compare along, so `r>=uncommon` finds Uncommon and Rare printings. Fixed, Promo and Premium are
not on it.

## Numeric fields

`force` (`f`), `chi`, `focus`, `gold` (cost), `ph` (personal honor),
`province` (strength), `startinghonor`, `honor_requirement`, and `experience`
(`exp`), the version rank, which runs from `-1` (Inexperienced) through `0` (base) to
Experienced 2 and up.

| Operator | Meaning | Example |
|----------|---------|---------|
| `:` or `=` | Equals | `focus:2` |
| `>` | Greater than | `force>3` |
| `>=` | Greater or equal | `force>=4` |
| `<` | Less than | `chi<2` |
| `<=` | Less or equal | `gold<=3` |
| `!=` | Not equal, on any field: `r!=rare` is `-r:rare` | `force!=3` |
| `N-M` | Inclusive range | `force:2-4` |

## Keyword filters

`is:<keyword>` (alias `has:`) matches any card keyword: `is:unique`,
`is:experienced`, `is:cavalry`, `is:kensai`, `is:shugenja`, and so on. Multiple
keyword filters use AND, so a card must have all of them:

```
is:shugenja is:shadowlands
```

Besides keywords and `is:unique`/`is:banned`, two card flags are searchable:
`is:flip` (a double-faced flip stronghold) and `is:errata` (has errata text).

## Combining terms

Terms are ANDed by default. Use `OR` for alternatives, `(...)` to group, `-` or
`NOT` to exclude, and `!"..."` for an exact card-name match:

```
clan:Crane type:personality force>3            # all three (AND)
clan:Crane OR clan:Lion                         # either clan
(c:crane is:courtier) OR (c:lion is:samurai)    # Crane courtiers or Lion samurai
is:shugenja|courtier                            # either keyword
c:crane|lion                                    # either clan
is:"emerald champion"&"battle maiden"           # both keywords
clan:Crane -type:event                          # Crane, excluding events
NOT c:crane                                     # every card outside the Crane
-(c:crab OR c:scorpion)                         # neither clan
-doji                                           # exclude cards matching "doji"
"Doji Hoturi"                                   # substring phrase
!"Doji Hoturi"                                  # exact card name (all its versions)
```

`AND` binds tighter than `OR`, so `a OR b c` means `a OR (b AND c)`. Parentheses
override that. Queries are case-insensitive (`clan:crane` = `clan:Crane`), and so
are the operators: `and`, `or` and `not` work like `AND`, `OR` and `NOT`. To search
for a title containing one of those words, quote it: `"not this day"`.

Within one field, `|` separates alternatives and `&` joins values that must all
hold, with `&` binding tighter. Both work on every field, and a `|` or `&` inside
quotes is part of the value.

A card's name is its title, and a subtitle is not part of it (CR, Card Subtitles). An exact match
takes either form: `!"Hida Kozan"` finds every card titled Hida Kozan, and
`!"Hida Kozan, Voice of the Empress"` finds the one with that subtitle. `name:` and a bare word
search the subtitle too.

`-` works on any field: `-type:event`, `-clan:crane`, `-artist:Urbach`,
`-format>=diamond`. A negated term matches exactly the cards the term does not,
including cards that print no value for the field. For an inequality that makes it
the strict complement of the positive filter. `-format>=diamond` means "legal in
**no** format at or after diamond" (cards that rotated out earlier), not "legal in
some earlier format".

## Mistakes

A term that names something that does not exist matches no card, and neither does
the query containing it, wherever the term sits. The search reports each mistake:
an unknown field (`foo:bar`), a value no card carries (`t:foo`, `is:kenshi`,
`set:xyz`), a number that is not one (`force>abc`), an operator the field does not
take (`o>bow`), and an `include:` under `OR` or `-`, where it cannot apply to the
whole query. A mistaken rarity, deck or card type lists the valid ones, and a mistaken
clan, format, set or keyword suggests the closest spellings. The names come from the card database when the server or client starts,
so a set or keyword added there is searchable after a restart, with no code change.

## From text to SQL

{func}`~yasuki_core.search.parse.parse_query` reads the query against a
{class}`~yasuki_core.search.vocabulary.Vocabulary` loaded from the card database
and returns a {class}`~yasuki_core.search.query.SearchQuery`: a tree of
predicates from {mod}`yasuki_core.search.query`, the whole-query settings, and
the mistakes found. {func}`~yasuki_core.search.compile_sql.build_card_filter`
turns it into a SQL `WHERE` clause. The tree names no column, so another
backend can evaluate the same query.

The search box of the online deck and discard dialogs is that other backend. The
server parses the query at `/api/search/parse`, which returns the tree as
{func}`~yasuki_core.search.query.predicate_json` encodes it, and serves each card's
search record from {func}`~yasuki_core.database.query_search_records` at
`/api/search/records`. `search-eval.js` evaluates the tree against the records of
the cards in the pile. A test runs every query in the query corpus through both
backends over the whole card database and requires the same cards from each.

The dialogs evaluate the predicate alone. Settings that apply to the whole query,
`include:` and the active format, decide which cards a database search shows, and a
pile already holds its cards, so the parse endpoint leaves them out.

A new predicate class, or a renamed field of one, needs a case in the SQL compiler,
an entry in `EVALUATORS` in `search-eval.js`, a column in
{func}`~yasuki_core.database.query_search_records` when it reads data no record
carries, and a corpus query that exercises it.

## Examples

```
c:Crane t:personality f>=4                # high-Force Crane personalities
gold<=2 -type:holding                     # cheap non-holdings
c:crane t:personality is:shugenja|courtier # Crane shugenja or courtiers
(c:dragon OR c:phoenix) t:personality f>=3 # high-Force Dragon or Phoenix personalities
is:unique t:personality chi>=2            # unique personalities, high chi
is:cavalry clan:Unicorn force>=3          # Unicorn cavalry rush
t:personality gold<=2 -is:unique          # cheap non-unique personalities
```

The search box and the filter dialog combine with AND: a card must satisfy both.
