# Cards that act from outside play

```{card-image} Sneak Attack
:printing: imperial_edition
:width: 220px
```

An ability is offered only when its card is where the ability says it must be. That is `located_at`,
and it defaults to the battlefield, which is right for almost every card. Three kinds of card need
something else.

## A Strategy acts from hand

{card}`Sneak Attack` is played out of hand, resolves, and is discarded. Announcing it queues its
resolution, queues its Gold Cost ahead of that, and settles the board. None of it moves the card:

```{literalinclude} ../../src/yasuki_core/engine/rules/abilities/strategy.py
:start-at: game.stack.append(ResolveStrategy(card_id, ability_key, disciplined))
:end-at: triggers.enforce_state_based_actions(game)
:dedent: 4
:language: python
```

The card stays in hand until the payment is answered, so backing out of the payment leaves it
there. Resolution stacks the discard before deferring the ability:

```{literalinclude} ../../src/yasuki_core/engine/rules/abilities/strategy.py
:start-at: game.stack.append(DiscardPlayed(card_id, disciplined))
:end-at: defer_ability(game, card, ability, plays_card=True)
:dedent: 4
:language: python
```

The stack is last in, first out, so the discard runs *after* the ability, whether the ability hits
every target at once or pauses to be pointed at one. It then waits for the action's Response Step to
close, so a Response is taken while the Strategy is still in its resolution area (CR, Action
Sequence steps F and G). A Strategy's own handler never discards the card.

The ability itself is ordinary apart from one field:

```python
located_at=(CardLocation.HAND,),
```

## An Event acts from its Province

An Event sits face-up in a Province and puts itself into play from there. Every Event prints that
same action, so {func}`~.register_event_entry` builds it once instead of writing it out per card:

```python
register_event_entry("shadow_of_the_dark_god")
register_event_entry("impressment", timing=ActionTiming.DYNASTY)
```

That builds an ability whose whole effect is one line:

```python
def effects(game: GameState, source: L5RCard, target: L5RCard) -> list[Effect]:
    return [PutIntoPlay(source.id)]
```

`timing` defaults to `OPEN`, which most Events print. Nothing discards the card afterward, because
by then it is no longer where it was played from, and the Province it vacates refills when the
board settles.

## A Fate card that stays in play

Most Fate cards are played and discarded. Rings, Kata and Edicts reach the board and stay there.
Terrain does too, and is its own case, below.

There is no per-kind machinery for staying, and none is needed, because the rule asks where the
card ended up, not what kind it is:

```{literalinclude} ../../src/yasuki_core/engine/rules/effects.py
:pyobject: discard_played
:language: python
```

So the handler says one thing and the discard takes care of itself:

```python
return [PutIntoPlay(source.id)]
```

Two kinds that look like they belong here do not. An **Ancestor** is a Fate type that attaches to a
Personality, so it is an attachment and [Cards that attach](attachments.md) covers it. A **Tattoo**
is a Strategy that grants a lasting ability and is then discarded like any other Strategy, so
nothing about it stays.

## One idiom for entering from hand

An Edict prints "Open: Put this Edict into play", a Kata prints the same with its own kind, and a
Ring with an action entry prints "Open: If X, put this Ring into play". Each is an ability taken
from hand, with nothing to pay, whose effect is the card entering. {func}`~.register_entry` builds
that ability, so registering one takes a line:

```python
register_entry("act_with_authority", clears=keywords.EDICT)
register_entry("way_of_the_crab_experienced", clears=keywords.EDICT, condition=plays_clan(ruleset.CRAB))
```

The parameters are the clauses a card can add to that sentence.

`condition` is the "If X": a callable over the game and the card that, when it returns False,
withholds the entry from `legal_actions` the way a missing target withholds any ability.
{func}`~.plays_clan` is the one the clan Edicts use.

`clears` is a keyword whose other holders the owner controls are discarded as the card enters. An
Edict clears `keywords.EDICT`, which is the rulebook's limit of one at a time restated on the card
(ShE datasheet, Edicts), and a Kata clears `keywords.KATA`:

```{literalinclude} ../../src/yasuki_core/engine/rules/abilities/idioms.py
:start-at: def cleared(
:end-before: def effects(
:dedent: 4
:language: python
```

`timing` is the designator, `OPEN` unless the card says otherwise, and a tuple for a card printing
"Open/Dynasty". `extra_effects` resolves after the card enters, for an entry that goes on to do
something else. `key` names the entry on a card that prints another ability beside it, which every
Ring does.

Show of Power, the one ShE-legal Kata, is not written because its other half is blocked on Fear
retargeting. When it is, its entry is `register_entry("show_of_power", clears=keywords.KATA)`.

## Rings, which are used from hand as well as from play

A Ring prints one ability and a trait letting its holder discard it from hand to use that ability
without cost (CR, Ring). {func}`~.register_ring` registers both from one `Ability`: the printed
one from play, and with `pitch` set a copy keyed `PITCH` that is taken from hand for nothing and
discarded at step F, because it is still in hand when the ability is done. `pitch` is what a client
shows for the cast. {func}`~.printed_line_without_cost` shows the printed ability less the cost
the cast skips, the way a Strategy's ability is shown. A Ring whose cast does
something else passes its own wording, as {card}`Legacy of Fudo` does.

```python
register_ring(
    "ring_of_air",
    ability=Ability(..., key="air", keywords=frozenset({keywords.AIR}), repeatable=True),
    pitch=printed_line_without_cost,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)
```

A Ring whose ability is an Interrupt registers it once with `register_interrupt`, located in both
the hand and the battlefield. The Interrupt step pays the card's Gold Cost from hand, which a Ring
has none of, and the Interrupt's own `cost` from play, so one registration is both casts.

A Ring's text was rewritten between arcs under one id, so every registration names its ruleset and
the card sits in the module of the printing that ruleset reads: the Onyx Edition text in
`onyx_edition.py` under `ruleset.ONYX.name`, and the Shattered Empire text in
`shattered_empire.py` under `ruleset.SHATTERED_EMPIRE.name`. How a Ring enters play is the
card's own clause. The Onyx {card}`Ring of the Void` prints an action, which is `register_entry`
under a `Limited` timing with the "two or fewer Rings" condition and the hand discard as extra
effects. A Ring printing "Play after X" names an event, and {func}`~.register_trait_entry` registers a
trigger from hand for it: when the event fires and the guard holds, the owner alone is asked
whether to put the Ring into play, and declining leaves it in hand for the next time the
condition is fulfilled (CR, Ring). {card}`Ring of Air` reads `ActionResolved` with
{func}`~.resolved_favor_actions` as its guard. {card}`Ring of Earth` reads `BattleResolved`, whose
outcome fields and presence record answer "if it was not destroyed", "you were not the Attacker"
and "any enemy units were ever at its battlefield", the last through
{func}`~.enemy_units_ever_present`. {card}`Ring of Water` reads it too. Its ShE text asks
{func}`~.controls_terrain_at` about the battlefield, since a Terrain is discarded only after the
event. Its Onyx text reads `terrains_played`, `terrains_destroyed` and `destroyed_controllers`,
which record the Terrains each seat played and destroyed at the battlefield and the seats whose
cards the resolution destroyed. The Rings whose "after X" names a duel still have no handler, and
the comment above each says what the clause waits on.

A Ring printing "Play if X" names a state, not an event, and {func}`~.register_condition_entry`
registers it through {func}`~.watch`. A watch names the zones it looks from and the reaction that
answers it. Its condition is read each time the board settles, except while a card announced out of
a hand waits in its entering-play or resolution area, and when it turns from false to true the
engine announces a `ConditionFulfilled` that only that watch's reaction hears, in the same
occurrence as the effect that fulfilled it. A Ring may enter immediately after its condition is
fulfilled (CR, Ring), so the owner is asked before any other trigger of that occurrence resolves,
as for a "Play after X" Ring. The condition is a continuous check, so the owner is asked only
while it still holds. A condition that already holds when the Ring arrives in hand counts as
fulfilled then.
{card}`Ring of the Void`'s ShE text compares {func}`~.fate_cards_in_play` with
{func}`~.cards_in_hand`, leaving out the Ring itself. That query leaves out the Imperial Favor's
proxy, and every card announced out of the hand that has not landed, since a Strategy being played
or an attachment being Equipped waits in an area out of the hand (CR, Resolution Area). Because no
condition is read while such a card waits, an Equip announced from a hand of matching size offers
nothing: the Follower is counted once it lands.

## Terrain, which attaches to a battlefield

Terrain is by far the largest of these kinds and does not follow the pattern. A Terrain enters play
attached to a battlefield, not to a seat, so what it has to get along with is whatever Terrain is
already there. How that is handled is the card's own business and varies across the pool. Many
print an explicit "Destroy a Terrain" clause ahead of putting themselves into play, and many say
nothing of the kind.

A Terrain in play has a battlefield location and belongs to no unit, so it is in neither army and
adds no Force (CR, Side). {class}`~.PutIntoPlay` takes the battlefield, and
{func}`~.terrains_at` and {func}`~.controls_terrain_at` read it back. The rulebook discards it after
its battle resolves. Many Terrains print the keyword only on their entry ability, as "Terrain
Battle:", and are Terrains all the same, because an ability's keywords are its card's too (CR,
Keyword Inheritance). {func}`~.effective_keywords` reads them. A Terrain printing "Battle: Destroy a
Terrain (if able). Put this Terrain into play." and nothing more is one line, and a designator or
an ability keyword it prints is passed along:

```python
register_terrain("contentious_terrain")
register_terrain(
    "fields_of_slaughter",
    timings=(ActionTiming.BATTLE, ActionTiming.ENGAGE),
    ability_keywords=frozenset({keywords.POLITICAL, keywords.TERRAIN}),
)
```

Most Terrains print the other template, "If there are no Terrains at the current battlefield: Put
this card into play there", which has no idiom yet.

What the Terrain does while it stands there is the card's own handler. {card}`Contentious Terrain`
gives its player's Personalities at its battlefield +1F through a stat grant.

## Looking at the top of a deck

{card}`Beset from All Sides` is played from hand and looks at cards that stay in the deck. The
handler opens the look and asks the first question about it in one list:

```{literalinclude} ../../src/yasuki_core/engine/rules/cards/shattered_empire.py
:pyobject: _beset_from_all_sides_effects
:language: python
```

The resolver reads what is still in view and asks the next question, naming the rulebook's ending
so the card writes no resolver for it:

```{literalinclude} ../../src/yasuki_core/engine/rules/cards/shattered_empire.py
:pyobject: _resolve_beset_from_all_sides
:language: python
```

[Looking at cards](../design/systems/looking-at-cards.md) is the whole shape, including why the
look is state and why nothing can be backed out of once it opens.

## Where the rest lives

[Abilities and costs](../design/systems/abilities-and-costs.md) covers `located_at` alongside the
other optional fields, and [Action lifecycles](../design/systems/action-lifecycles.md) covers what
happens between announcing and resolving.
