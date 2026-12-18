# Units and attachments

A Personality and the cards attached to him are a unit. That is one relation, and almost everything
a card says about Followers, Items, Spells or "cards in this unit" is a question asked of it.

## One flat relation, owned by the substrate

`TableState.units` maps an attached card's id to its Personality's. The relation is flat, so there
is no chain to walk, and the rules layer reads it without keeping a copy:

```{literalinclude} ../../../src/yasuki_core/engine/rules/units/membership.py
:start-at: The readers below are views over
:end-at: return game.table.cards_by_id[personality_id]
:language: python
```

Every reader is that short, because the relation is the answer. {func}`~.attachments_of` scans it
the other way, and {func}`~.unit_of` is a Personality plus what that scan returns.

`TableState.attachments` is how the table draws the stack. Reading it in a rules function is a bug
even when the answer happens to match. The manual surface goes the other way:
{func}`~.follow_stack_into_units` writes `units` from the stack on every Attach, Detach and card
leaving play, putting an attachment in the unit of the first Personality its stack reaches, so a
unit built by hand on the online table is a real unit. That holds across seats, but on the manual
table it never moves control: {func}`~.controls_card` reads {func}`~.recorded_controller`, which
only Give control changes. Province attachments are not derived, since the manual table reads
nothing from them.

## Asking who is where

{func}`~.attached_to` gives the Personality, or None. {func}`~.attachments_of` gives what hangs on
one, in attach order. {func}`~.unit_of` is the Personality plus those, and a card with nothing
attached is a unit of one, so a caller never has to check first.

{func}`~.shares_unit` is what most card text about units needs:

```{literalinclude} ../../../src/yasuki_core/engine/rules/units/membership.py
:pyobject: shares_unit
:language: python
```

A card shares a unit with itself. "Cards in this unit have -1F" includes the card printing it.

One ordering trap, from {func}`~.unit_of`: read the unit before moving the card. Leaving the
battlefield clears the relation, so a handler that moves first then asks finds a unit of one.

## Force and keywords

{func}`~.followers_of` is Followers alone, because the rules ask about them alone. A Follower stands
in the unit with a Force of its own. An Item or a Spell hands the Personality a modifier instead,
which is already inside his effective Force. That modifier is also the Item's own Force, so a token
on the Item raises both, since a token conveys its bonus to the card it is on (CR, Token).

That distinction is the whole of the battle-resolution rule, which {func}`~.unit_force` and
{func}`~.printed_unit_contributions` both ask of every card:

```{literalinclude} ../../../src/yasuki_core/engine/rules/units/composition.py
:pyobject: _contributes
:language: python
```

Outside resolution every card in the unit counts, bowed or not. Inside it a bowed Personality and a
bowed Follower contribute nothing unless they are Elite (ShE datasheet, Elite), while a bowed Item
still lends its Force, because that Force is already the Personality's own.

{func}`~.unit_force` reads effective Force and keywords off a `GameState`.
{func}`~.printed_unit_contributions` reads printed values alone, card by card, and
{func}`~.printed_unit_force` totals them. The online table's Count uses both, since no action
resolves through the engine there and so no modifier is ever recorded.

{func}`~.unit_keywords` intersects: the unit has the keywords the Personality and every Follower
share. Items and Spells take no part. Infantry is never a member of the set, being the absence of
Cavalry rather than a keyword, so a unit is Infantry exactly when Cavalry is missing.

## What a card may hang on

{func}`~.may_attach` asks the text of both cards first, the attachment's and the Personality's, then
the rulebook:

```{literalinclude} ../../../src/yasuki_core/engine/rules/rulebook/equip.py
:pyobject: may_attach
:language: python
```

The Weapon count and Two-Handed exclusivity are rulebook limits and live in `rulebook/equip.py` as
code. A restriction only one card states is registered with that card, which is what
`@attach_restriction` is for. One registry serves both sides: {card}`Brothers in Arms` limits what
it will hang on, and {card}`Hida Zaiberu (Experienced)` limits what will attach to him.

A created attachment is judged by {func}`~.may_attach_created` instead. The card does not exist yet,
so its keywords come off the print. It has no text of its own, so only the Personality's
restriction applies to it.

## Two things that need no handler

A card leaving play takes its attachments with it. An attachment that comes loose by any other route
is caught by a state-based action:

```{literalinclude} ../../../src/yasuki_core/engine/rules/state_based_actions.py
:start-at: def orphaned_attachments(game: GameState) -> list[Effect]:
:end-before: No card is spared this yet.
:language: python
```

Writing either of these onto a card duplicates a rule that already fires.

## Where a card plugs in

Through `@attach_restriction` for what it will hang on, `@equip_discount` for a price that depends on the Personality it joins, `@card_stat_grant` for a stat it gives its
Personality, and ordinary abilities for everything else.
[Cards that attach](../../contributing/attachments.md) is the worked version.
