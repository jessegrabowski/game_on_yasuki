# Stats: printed against effective

A card's Force is two different numbers. There is the one printed on it, and the one it has right
now with an attachment, a Strategy and a Province bonus counted in. Every rule that cares reads the
second.

One prefix marks that second reading everywhere. A function beginning `effective_` means the same
thing wherever it appears: ask the board what this is, do not read the print.

No effective value is ever stored. The CR gives a stat no state beyond its printed number and
whatever is true of the board when someone reads it, so every read derives the value again from
counters, attachments, the cards in play and the records in force, and there is no cache to
invalidate when the board changes. On a board of 31 cards and 9 records a read of a bare
Personality's Force costs about 4 microseconds, and one with an Item, a Follower and a recorded
modifier about 7. That is the budget every derived source spends within.

## The read path

{func}`~.unbounded_stat` sums the base value and every active modifier. A card's base is the value
it prints, and a Province's is the strength its owner's Stronghold has right now:

```{literalinclude} ../../../src/yasuki_core/engine/rules/stats/calculation.py
:pyobject: _read
:language: python
```

{func}`~.effective_stat` floors and caps that total, through {func}`~.within_limits`:

```{literalinclude} ../../../src/yasuki_core/engine/rules/stats/calculation.py
:pyobject: within_limits
:language: python
```

Three steps, and the order is the rulebook's. The printed value, plus every active modifier summed,
then floored and capped. A card printed 2F, penalized -3F and then given +2F reads 1 rather than 2,
because the minimum applies to the total rather than to each step.

An effect that sets a stat measures from the unbounded total, because the CR sets a stat "not
counting maximums or minimums" (CR, Setting Stats to Values). A 2F card penalized -3F reads 0, but
setting it to 2 takes +3F, since its unbounded total is -1.

One pass gathers the total with the floor and the cap, the most restrictive of each. The floor is
zero unless a recorded {class}`~.Minimum` or the text of a card in play raises it. The cap comes
from the text of a card in play, or from the one maximum the rulebook imposes, a dishonorable
Personality's Personal Honor of 0. A minimum above the cap cancels both, so only the basic floor of
zero remains (CR, Minimums and Maximums).

The basic floor of zero has one exception among the stats read here. The Force and Chi an attachment
other than a Follower prints are modifiers with a sign, and the CR lets those go negative, so an
Item printing -2C reads -2 and a penalty can take an Item's +1F below zero. A Follower's own Force
and Chi are stats like a Personality's and floor at zero.

A stat the card type does not have, and a stat printed as a dash, both read zero and take no
modifiers at all.

The read sums plain numbers. {func}`~.active_modifiers` lists the same sources as named changes,
for a caller that explains a stat or negates part of it, and a read comes to it only when a
{class}`~.StatChangeNegation` reaches the card being read. A new source goes into both, and
`test_calculation.py` holds them to the same totals.

A caller reading many cards against one board passes the board's {func}`~.stat_granters` as
`granters`, so the cards whose text grants or limits stats are found once for the whole batch
rather than once per read. The projection and the Chi death check both do. It is not a cache:
nothing outlives the call. The projection reads every stat of every card the viewer may identify
and carries those of a card with any stat that reads other than as printed, whatever moved it.

The named readers wrap it. {func}`~.effective_force`, {func}`~.effective_chi`,
{func}`~.effective_personal_honor` and {func}`~.effective_weapon_limit` each pass one `Stat`.
{func}`~.effective_keywords` answers the same question for keywords, and
{func}`~.effective_province_strength` for a Province.

## Recorded and derived

A change to a stat is one of two kinds, and which kind decides where it lives.

A recorded change comes from an action. It is written into `game.ongoing` as data, a
{class}`~.Duration` or a {class}`~.Moment` the flow reaches ends it, the end of the turn ends every
one but a `WHILE_SOURCE_IN_PLAY` or `PERMANENT` one, and it outlives whatever created it, so a
Strategy in the discard can still be the source of one. Because replay compares it by value, a
record holds only data: a target id or a {class}`~.Condition`, and a fixed amount.

A derived change comes from a card in play. Nothing is written anywhere, since the card being on
the battlefield is the whole record. It is read off the board on every read and ends the moment
the card leaves. Because nothing stores it, it can be code, and `@card_stat_grant` is that code.

Each payload has one atom per kind. A stat delta is {class}`~.Modifier` or
{class}`~.ConditionalModifier` when recorded and `@card_stat_grant` when derived. A keyword is
{class}`~.KeywordGrant` or `@keyword_grant`. A stat floor is {class}`~.Minimum` when recorded and
`@card_stat_limit` when derived. An ability is {class}`~.AbilityGrant`, which has no derived form until a
card asks for one. A new derived hook takes `(game, granting, holder, ...)` and decides its own
scope in its first line, and a new record
takes a target or a condition and a fixed value. A derived handler runs on every read of every
card while its card is in play, so it rejects the cards outside its scope before doing any other
work and keeps nothing between calls.

## The kinds of ongoing effect

A recorded change is one of the kinds below, and which one a card needs is decided by what it rests
on.

{class}`~.Modifier` adjusts one stat on one card. It is the common case and everything else is a
departure from it.

{class}`~.ConditionalModifier` adjusts one stat on every card that meets a {class}`~.Condition` at
the moment the stat is read. It names no target, so "Personalities have -1F while attacking"
reaches a Personality Recruited after it was played and stops reaching one the moment he goes
home, with nothing to withdraw. The condition is evaluated on every read and never stored.
[Adding a condition](#adding-a-condition) below shows the code path.

{class}`~.AbilityGrant` gives one card an activated ability. The ability is code, built by the
granting card's `@granted_ability` factory from the `context` the record carries, which is how
"while a target Personality opposes Kaede, she has 'Battle: Ranged 3'" remembers which
Personality was targeted. {func}`~.abilities_for` reads these beside the card's printed
abilities, so a granted ability answers to legality, once per turn and the activation menu the
way a printed one does.

{class}`~.SeatAbilityGrant` gives every card a player owns an activated ability, built the
same way from the granting card's factory. It rests on the player because the cards it reaches are
whichever the player holds when it is used: The Sacred Ground of the Phoenix licenses "the next
time you use the rulebook Kharmic ability", and the card spent may be one drawn after the Open.

{class}`~.KeywordGrant` grants a keyword instead of a number. Asking whether a card is a Farm
therefore goes through {func}`~.effective_keywords`, never through its printed keywords. It also
carries the keywords printed on the card's abilities, which the CR's Keyword Inheritance makes the
card's own: a Strategy printing "Terrain Battle:" is a Terrain.

{class}`~.Minimum` floors a stat instead of adding to it, and applies to the total rather than to
any one part of it. Where several apply to one stat, the most restrictive wins.

A Province is a slot on the board and not a card, and it has one stat, its strength. The records
that name a card by its id name a Province by its {class}`~.ZoneKey`: a {class}`~.Modifier` on
Province Strength, or a {class}`~.Minimum`. {func}`~.effective_stat` reads either holder. A
Province's base is the strength its owner's Stronghold has right now, and the counters on the slot,
the text of the cards in play and the recorded modifiers add to it.

{class}`~.LobbyModifier` rests on a player. A Lobby Bonus is not a property of any card, and the
datasheet adds that an adjustment to Family Honor through one is neither an Honor gain nor an
Honor loss.

{class}`~.Negation` changes no stat. It negates the effects that match it (CR, Prevention): those of
actions from a kind or title of card, or those of an effect class or acting on one card. Every
negation is read as each effect commits. The cascade carries the card whose action produced the
effects, as the `acting` of its {class}`~.Provenance`, through a pause and what a question's
answer produces, so one naming a source reaches all of them. A trait or a rulebook
ability is no action from its card and carries none. One naming no source reaches every matching
effect, a trait's, a rulebook procedure's and a delayed one's as much as an action's. Neither
reaches a cost, which is no effect (CR, Effects), or an action's targeting, which is none either and
answers `is_negatable` with False, and neither reaches a state-based action as it commits, which
would only be demanded again. Chi death asks before demanding instead, and spares a Personality a
negation of his destruction that is not `once` covers, since only a continuous effect holds against
it (CR, Chi Death Rule). A `once` negation is spent on a state-based action instead and holds it off
for that round alone, so Chi death destroys him on the next. An effect the rules say cannot be
negated, as seppuku's rehonoring and destruction, answers `is_negatable` with False too, and an
Interrupt that would negate it is spent and changes nothing. A question an action asks is no effect
either, so it is still asked and what its answer produces is checked as that commits. An effect that
asks before it happens, a chosen discard, is checked before it asks, so a negated one asks nothing.
One naming a card is forgotten when the card leaves the table (CR, Card Memory Rule). A `once`
negation is spent by the first effect it negates, as "his next straightening" is. One naming only a
source is spent by the first action from a matching card instead, and negates every effect of that
action (CR, Negate an Action): the action takes it out of `ongoing` as it hands its effects over and
carries it in its provenance. {card}`Dark Ring of Water` names Strategies as a source and
{card}`Way of the Crab` names its Fortification's bowing.

## Adding a condition

A `ConditionalModifier` is read in the same loop as a `Modifier`. The difference is what decides
whether the record reaches the card being read: a `Modifier` compares its `target_id`, and a
`ConditionalModifier` asks {func}`~.condition_holds`:

```{literalinclude} ../../../src/yasuki_core/engine/rules/stats/calculation.py
:start-at: if isinstance(held, Modifier):
:end-at: yield RecordedChange(card_id, held.serial), conditional
:dedent: 8
:language: python
```

Each `Condition` is one predicate over the game and a card, in
`src/yasuki_core/engine/rules/stats/conditions.py`. `ATTACKING` is the first:

```{literalinclude} ../../../src/yasuki_core/engine/rules/stats/conditions.py
:pyobject: _attacking
:language: python
```

A new condition is an enum member on {class}`~.Condition` with a line of docstring saying what it
asks, a predicate like this one, and an entry in the module's table mapping the member to it. The
predicate reads the board and nothing else. It is called on every stat read of every card while a
record naming it is in force, so it does no work it can avoid and stores nothing between calls. The
docstring names the exact scope, since {card}`Flashy Technique` says "Personalities" and
`ATTACKING` is therefore a Personality in the attacking army, while a card saying "units" would
want a member of its own.

The rest of the machinery reads the record as it reads any other. `grant_applies` looks at its
`duration` and `source_id`, the end-of-turn sweep drops it by `duration`, and the sweep that
forgets records whose target left the table keeps it, since it has none.

## How long one lasts

`Duration` has four values. `UNTIL_END_OF_TURN` is the default for an action or an ability.
`WHILE_SOURCE_IN_PLAY` expires when the card the effect came from leaves the battlefield, which is
how counters, attachments and continuous auras are held. `PERMANENT` outlives its source and still
ends when its *target* leaves the table, because a card that leaves play ceases to exist.
`UNTIL_ACTION_RESOLVES` lasts until the action now resolving is announced resolved, so it covers the
entry of the cards that action brings into play. It lapses then whatever became of its source.

## Where a card plugs in

A card in play whose text gives a stat to a card, itself or another, uses `@card_stat_grant`, and its
handler returns one amount per clause of the text that gives the stat, so {card}`Lonely Battlefield`
returns its -2F and its +1F apart. The handler names the scope: {card}`Haramaki-do` reaches the Personality it hangs on, and
{card}`Daidoji Tashiko` reaches herself while opposed. A card whose text gives a keyword to a card,
itself or another, uses `@keyword_grant`, with a handler of the same shape:
{card}`Fortified Farmlands` reaches itself, wherever it is, and {card}`Way of the Crab` reaches your
opposed Personalities while it is in play. A card whose text takes a keyword away uses
`@keyword_loss` the same way, applied after every grant, as {card}`Jade No-Dachi` stops being
Two-Handed on a Berserker. A card that changes a Province's strength uses
`@province_stat_grant`. Its handler is handed the Province and no stat, since a Province's one stat
is its strength, and names the Province its text reaches: {card}`Makeshift Fortifications` the one
it is attached to. A card whose text puts a minimum or a maximum on a card's stat uses
`@card_stat_limit`, and one that limits a Province's strength uses `@province_stat_limit`, as
{card}`Ancient Feud` does. Either handler returns {class}`~.Limits`, as {card}`Mahatsu Sensei` gives its Stronghold a minimum Gold Production of 3. A minimum an action gives for a duration is a recorded {class}`~.Minimum`
instead, because the card that gave it need not stay in play.

A card that negates bonuses or penalties returns {class}`~.GrantStatChangeNegation`. Only the
changes standing on its subjects when it commits are negated, since negating an ongoing kind of
effect "only suppresses existing effects", unless the card reads "current and new" (CR,
Prevention). Each change is told apart for this, and each names the card it changes: a recorded
modifier by the serial it was recorded under, so a second record of the same change is a new one,
a card's text by the card and the clause giving it, a non-Item attachment's printed modifier by the
attachment, and the tokens of one kind by how many there are. Tokens of a kind are alike, so a
negation holds a count of them, cut down as tokens are removed, and a token added later is new. An
Item's or a Sensei's printed modifier is no bonus or penalty, so nothing negates it (CR, Bonuses and
Penalties). A text clause that stops applying and starts again is still the change the negation
holds, since nothing records that it stopped.

A card "considered to have" a stat when a certain asker checks it, as {card}`Dragon Elite Inkyo`
has 3 Chi when a Kiho checks a card's Chi, uses `@considered_stat`. Only an action that reads the
stat through {func}`~.checked_stat` sees the considered value, and it names itself with an
{class}`~.Asking` carrying its ability keywords. {card}`Blood of Fu Leng` compares Chi that way.

For which hook a printed sentence wants, see [Adding a Card](../../contributing/adding_a_card.md).
For the decision of whether a number needs a handler at all, see
[Printed and computed values](../../contributing/stats_and_costs.md).
