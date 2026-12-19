# Reading card text

This page is a list of traps, not a guide to the templating. Each entry is something that was
modeled wrong, or nearly was, while encoding a real card. It grows when someone finds the next one.

That shape is deliberate. A wrong hook fails loudly and you fix it in an afternoon. A misread card
registers, passes its tests, and is quietly wrong for as long as nobody replays that situation.
The traps below all share one property: the printed text reads as though it says more than it does.

## Which rules a card is read against

There is no single L5R rulebook. The game ran across fourteen arcs, from Clan Wars to the present
one, and they disagree about real things: the pre-Gold rulebook granted four uses of the Imperial
Favor, Gold Edition removed them all, and the current rulebook grants two.

The card data spans all fourteen. A game is played under one, and which one is its
{class}`~.Ruleset`, a frozen object of arc constants that is swapped wholesale rather than edited
in place. A game is given its ruleset when it starts and keeps it. `SHATTERED_EMPIRE` is the
current one, and `IMPERIAL` is written beside it for the pre-Gold rulebook.

**So a card is read against the rules of the arc it is played in, not against the newest ones.** A
card from Imperial Edition in 1995 and its reprint in the current arc can carry the same text and
mean different things.
Reading an old card by today's rulebook is the same class of mistake as every trap below, and the
one most likely to bite when an arc that is not the active one gets implemented.

For the active arc, two published documents settle the text, and the card modules cite both. The
**Comprehensive Rules** for *Legend of the Five Rings: Twenty Festivals* is the full rules text,
cited by section as `(CR, Unit)` or `(CR, Action Sequence)`. The **Shattered Empire datasheet**,
from the Onyx Lives project, amends it, cited as `(ShE datasheet, Winds)`. Where they disagree the
datasheet wins. Every entry below names which settles it.

## A keyword before the timing is not part of the timing

{card}`Banish All Doubt` reads *"Tactical Open: Look at the top four cards of your Fate deck. Put
one of them in your hand and put the other three on the bottom of your deck in any order."*

It looks like `Tactical Open` is a designator of its own. It is an **Open** ability carrying the
Tactical keyword, and the prefix restricts nothing, neither who may use it nor what it may target. The datasheet gives the rendering rule: a Spell with the Air and Water keywords and an
action reading "Open: Draw a card" prints as "Air Water Open: Draw a card".

`Favor Limited` is the real exception. It is a genuine compound tied to the Imperial Favor, and the
Comprehensive Rules give it its own entry.

## "Open: If it is your turn" is a Limited ability

Shattered Empire retires the Limited designator and prints its restriction as a condition instead.
{card}`Poorly Placed Garden` reads *"Open, :bow:: If it is your turn, gain 2 Honor."* An Open action
any player may take, whose text then allows only the active player, is the Limited action the older
arcs print. Register it as `ActionTiming.LIMITED`, and leave the turn out of `targets`. The
registration audit reads an Open ability whose text opens on "If it is your turn" as Limited, so an
`OPEN` registration of it fails. A longer condition such as the Onyx Lobby's "If it is your turn and
you have higher Family Honor" is Limited too, and only the part after "and" belongs in `targets`.

"If it is not your turn" is the opposite restriction and stays Open.

## "Sun Open" and "Moon Open" are designators

Three Dynasties prints the turn restriction ahead of Open. A Sun Open may be taken only on your own
turn and a Moon Open only on another player's (CR VII.3.2). Both words are part of the designator,
not keywords (CR IV.4), so neither rises to the card. Register them as `ActionTiming.SUN_OPEN` and
`ActionTiming.MOON_OPEN`, and leave the turn out of `targets`. A card printing "Battle/Sun Open"
carries `BATTLE` and `SUN_OPEN`. The registration audit fails an `OPEN` registration of either.

## The bow icon bows the card the ability is on

On an attachment it looks like the Personality pays. The Comprehensive Rules: "the bowing icon
means the player needs to bow the card the ability is on". So the attachment bows itself.

Only the written-out form reaches the parent. {card}`Touch of Death` pays with "Bow this Shugenja",
and the rules confirm that phrase names the Personality by adding that it "cannot have the cost
paid by a non-[Shugenja]".

## A comparison with no referent means the source

{card}`Touch of Death` destroys a Personality "with equal or lower Chi". Lower than what is not
printed, and it is tempting to read a fixed number.

It is the caster. {card}`Flame's Hunger` settles it by spelling the same comparison out: "Focus
Value equal to or lower than **their** Chi", where *their* is the Shugenja carrying the Spell.

This one rests on a corroborating card rather than a rules citation, which makes it the weakest
entry here.

## "Search your discard pile, then deck" is an order, not a choice

{card}`Brothers in Arms` searches "your Fate discard pile, then deck". The deck is read only when
the discard holds no copy.

Reading it as a choice matters, because searching the deck costs a shuffle and searching the
discard does not, so a player who could choose would sometimes prefer the worse-looking option.

## A reminder in parentheses is not a rule that card carries

{card}`Carpenter Shrine` prints *"(Fortifications attach to the Province from which they entered
play.)"* Eighty-seven cards carry the Fortification keyword and five print that sentence.

The keyword carries the rule on all eighty-seven. Encoding it per-card would give one Province two
attachments where the rules give it one. The tell is the parentheses, and the same sentence
appearing verbatim on unrelated cards.

## A card that restates a default needs no handler

{card}`Empty Crevasse` reads *"This Fortification enters play bowed. Bow: Produce 3 Gold."* Both
clauses are already the rulebook: every Holding enters play bowed, and Gold Production is a printed
stat rather than behavior. The card needs no handler at all.

The reverse is not free. "Enters play unbowed" overrides the default, and an `@entry_state` handler
returning `EntryState(bowed=False)` is what carries it. The same handler carries "enters play
dishonorable". A state a card arrives in is not a change of state, so nothing announces it: a card
entering play bowed did not bow (CR, Bowed and Unbowed). "Before X enters play, dishonor him" is
different, an effect that resolves while the card still stands in its Province, and
`@before_entering_play` carries that one. Its `Dishonored` is announced and other cards react
before the card arrives.

## Invest changes the stat, a discount does not

The two read alike on the card. "Paying 2 more Gold" leaves the Gold Cost stat alone, while
`Invest :g2:` raises it permanently, before the card is paid for, so the purchase pays the raised
Gold Cost like any other. Cards that read a Gold Cost see the raised value, so the difference is
visible to other cards rather than only to the purchase. What the Invest buys resolves after the
card enters play, as its own trait.

## "X have Y while Z" names a condition

{card}`Flashy Technique` reads *"Personalities have -1F while attacking."* Read at the moment the
card resolves, that looks like a grant to each attacking Personality on the board.

The CR settles it. A continuous effect is "applied immediately and continuously" for its duration
and reaches cards that enter play after it was created. So the -1F belongs to whichever
Personalities are attacking whenever Force is read, and a Personality who goes home stops carrying
it without anything withdrawing it. The tell is a stat clause with a "while" and no target. The
card describes a state of the board, and the engine reads that state on every read.
`GrantConditionalModifier` is the effect, and [Writing an ability](an_ability.md) shows the
handler.

## Adding to this page

An entry earns its place by naming the card that nearly went wrong and what settles the reading. If
the only support is that it sounds right, it is a judgment call and belongs in a pull request
discussion instead.

## Then pick a hook

[Adding a Card](adding_a_card.md) maps printed wording to hook. [What a card is](what_a_card_is.md)
covers the type vocabulary, and [How card data is authored](the_card_data.md) covers the derived id
every hook keys on.
