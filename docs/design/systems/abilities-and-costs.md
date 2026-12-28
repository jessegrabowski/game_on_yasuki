# Abilities and costs

An activated ability is the most-used hook in the card module. It is also the one that breaks the
rule the others follow.

Every other hook is a decorator on a function. This one is a plain call, and its second argument is
a dataclass carrying five callables. {card}`Poorly Placed Garden` is the plainest complete one:

```{literalinclude} ../../../src/yasuki_core/engine/rules/cards/shattered_empire.py
:start-at: "# --- Poorly Placed Garden ---"
:end-before: "# --- Purity"
:language: python
```

The shape is deliberate. An ability is four things that have to travel together, and a decorator on
any one of them would leave the other three somewhere else on the page.

## The four parts

**Timing** says when the ability may be taken, and by whom. `timings` is a tuple because a
Shattered Empire card can print two designators, and an ability carrying several may be used in any
round that permits any of them.

**Cost** is what the seat pays to announce it. It maps the game, the node of the ability's action
and the source card to the effects that paying produces, so a cost is itself a list of effects
rather than a number.

**Targets** maps the game, that node and the source to the ids the ability may be pointed at.
Returning an empty list means the ability cannot be offered at all, which is how a card with no
legal target stays off the menu.

**Effects** maps the game, the source and one chosen target to what the ability does.

`hits_every_target=True` changes the last two. The ability resolves against every id `targets`
returns instead of asking the seat to pick one, which is how an untargeted "your other Farms" grant
is written. Poorly Placed Garden above uses it to act on itself.

An ability that targets a number of cards at once, as {card}`Bound in Blood`'s "a number of your
Personalities" does, sets `target_count` to say how many and builds its effects over the whole set
with `effects_for_targets` in place of `effects`. The seat picks that many distinct targets in one
answer, and every one is recorded as the action's target.

## Where a cost builder lives

`abilities/costs.py` holds the builders more than one card uses: {func}`~.no_cost`,
{func}`~.bow_cost` and {func}`~.bow_parent_cost`. {func}`~.can_pay` sits beside them and answers
whether a given cost is payable now.

A cost only one card charges lives with that card, as `_<card id>_cost`, the way a target predicate
or an effects function does. That is the same rule `@attach_restriction` and the other per-card
registries follow, and it means a new combination of effects needs no new shared name.

`bow_cost` and `bow_parent_cost` are the pair to be careful with. `bow_cost` bows the card the
ability is on. `bow_parent_cost` bows the Personality an attachment is attached to, and is
unpayable while it is attached to none. The printed card does not make the difference obvious, and
[Reading card text](../../contributing/reading_card_text.md) covers how to tell which one a card
means.

`bow_cost` offers any waiver the card carries before bowing it, so an attachment that waives its
Personality's bow is consulted at the moment of payment.

## The optional fields

`label` is what a client shows for the ability, and is left unset for an ability the card prints:
{func}`~.ability_label` then reads the printed ability off the card's own text, prefix and icons as
drawn, so no wording is written twice. `printed_index` says which printed ability that is, counting
from zero, for a card printing several. A `label` is written only for a registration the text
prints no ability for, such as an Event's entry or a Ring's cast from hand, and the registration
audit holds every unlabeled index to the printing the registration models.
`key` names an ability among several its card prints, so an action can say which one it takes.
`targeting_message` is what the ability targets, worded as the card prints it, which the target
prompt reads:
"Target your Courtier at any location for Inexplicable Challenge".
`tireless` lets an ability be used while its card is bowed. `located_at` says where the card must
be, defaulting to the battlefield. `CardLocation.DISCARD` names either discard pile, which no
printed ability acts from but a granted copy may. `battle_designators` and `targets_any_location` govern what a
battle ability can reach, and [Adding a Card](../../contributing/adding_a_card.md) explains both
under attachments. `keywords` holds the ability keywords printed ahead of the designator, as in
"Political Battle:", so a card asking whether the resolving action was Political has something to
read. `repeatable` is the Repeatable modifier: under an arc whose ruleset sets
`abilities_once_per_turn`, which the current CR does and earlier arcs did not, an ability on a
card in play is once per turn without it. `legality.activatable` enforces that through the same
once-per-turn keys a handler claims by hand. Nothing checks either against the card's text, so both
are read off the printing the registration models. `trait` marks a trait worded "after X, you may
...": it is offered in the Response Step like a Response, so its controller orders it among the
other answers to the same action or declines it, but its effects resolve as a trait's, with no
Interrupt step against them, and a card reading "your action" does not see them.

## Abilities a card is given

{func}`~.abilities_for` is the one place the engine asks what abilities a card has, and it answers
with three lists joined: the ones registered for the card's printed id and in force under the
game's ruleset, then the ones an {class}`~.AbilityGrant` record in `game.ongoing` gives it, then
the ones its keywords confer. An ability names no ruleset unless the card's text differs between
arcs, in which case the card registers one `Ability` per ruleset, each with
`ruleset=ruleset.SHATTERED_EMPIRE.name` or the like, and only the one naming the game's
ruleset is read.

```{literalinclude} ../../../src/yasuki_core/engine/rules/abilities/registry.py
:pyobject: abilities_for
:language: python
```

A granted ability is code like a printed one. The granting card registers a factory with
`@granted_ability`, called with the game, the card the ability is being built for, and the
`context` the record carries, the ids the granting action chose. It is called on every read, so a
label or a cost may be settled by the card that holds it. Legality, once-per-turn keys and the
activation menu all read
`abilities_for`, so a granted ability answers to each of them through the same path a printed one
does. The factory's `Ability` needs a `key` whenever its card could already hold one, since the
two are told apart the way any two abilities on one card are.

A factory may answer None for a card its grant does not reach. A {class}`~.SeatAbilityGrant` names
a seat rather than a card, so it is never forgotten when a card leaves the table, and a factory that
declines every card but one gives a single card an ability wherever that card is, its discard pile
included. A copy of a printed ability granted that way takes a key of its own and sets `limit_key`
to the printed one's, so using either spends the other's once-per-turn allowance.
{func}`~.ignoring_bow_costs` wraps a cost for a copy taken "ignoring bow costs", dropping every bow
and the waiver a bow cost would ask about. A grant meant for one follow-up alone lasts until
`ADDITIONAL_ACTION_SPENT`, the moment the limited additional opportunity is taken or passed,
and an effect delayed until that moment resolves there too.

A keyword ability is one the rulebook attaches to a keyword rather than to a card, as the Kharmic
abilities come with the Kharmic keyword (ShE datasheet). {func}`~.register_keyword_ability` files
it under the keyword its `from_keyword` names, and `abilities_for` reads
{func}`~.effective_keywords` for the card, so a keyword another card grants brings the ability
with it. It always carries a `key`, because it sits beside whatever the card prints, and an
action naming no key means the card's own ability. `from_rulebook` decides what a card in hand
does with it: a card's own hand ability is played, as a Strategy is, while a keyword ability marked
`from_rulebook` is activated in place, so {func}`~.activatable` offers it from the hand and
{func}`~.playable` leaves it out. The Three Dynasties Terrain ability is the keyword ability left
unmarked, because its CR entry puts the ability on the card while the keyword grants it, so a
Terrain is played as the Strategy it is.

A location ability is one the rulebook attaches to where a card sits, as Dynasty Discard is on
every face-up Province card. {func}`~.register_location_ability` files it under each location its
`located_at` names, and `abilities_for` confers it on a card while the card is there. It carries a
`key` for the same reason a keyword ability does.

Every rulebook ability sets `Ability.from_rulebook`, whether a keyword confers it, a location does,
or it sits on a proxy in a seat's rulebook zone as Cycle, Legacy and Inheritance do. Each is a
player ability, so it plays no card, takes no keyword from the card it sits on, and is not announced
as printed.

## What narrows a target list

A handler's `targets` output is not final. `legal_targets` in `legality.py` narrows it by the Rules
of Location before the ability is offered, so a card's own predicate answers what the card says and
the central rule answers where the card may reach.

Write the predicate for the card's text and let the rule do the rest. A handler that tries to
reimplement the Rules of Location will drift from them.

A target is a card or a Province (CR, Targeting: "one or more cards or other game entities (such as
a Province or player)"). An ability reading "your target Province" sets `targets_provinces`, or
`provinces` on the {class}`~.TargetGroup` of that phrase. Its `targets` then returns each Province's
{attr}`~yasuki_core.engine.table.ZoneKey.token` and its `effects` is handed the
{class}`~yasuki_core.engine.table.ZoneKey`. The token is what the action records as its target, what
the target question offers, and what a client lets the seat click on the board. The Rules of
Location bind only cards in units, so they leave a Province alone.

An ability whose card challenges the Personality it targets sets `challenges_target`. A card in play
whose text adds a cost to challenging one of its targets, as `@challenge_cost` registers it, then
splits the ability: {func}`~.abilities_for` returns a version that may not target that Personality
and, for each such Personality, a version that pays the cost and must target him, keyed apart and
counting its uses under the ability's own (CR, Targeting Paradoxes). A card that picks whom to
challenge as it resolves asks {func}`~.challenge_can_be_made` and pays the cost when it picks.

A granted additional use, as {class}`~.GrantAdditionalUse` records it, adds a use to each printed
ability of its card for as long as it lasts, which `use_tags` counts beside `uses_per_turn`.

## An Interrupt

A Strategy printing an Interrupt is not an `Ability`. It has no target and no effects of its own,
since what it does is decided against the effect it interrupts, and no round offers it. It is
registered with `register_interrupt` as an {class}`~.Interrupt`, whose `answers` names the effect
type it may be played against and whose `interrupt` maps the pending effect to an
{class}`~.Interruption`: the effect that resolves in its place and whatever else happens.

Once an action's targets are chosen (CR, Action Sequence step C), the engine announces
{class}`~yasuki_core.engine.rules.vocabulary.game_events.TargetsChosen` with what each "target"
phrase took, and the ability resolves against them only after whatever answers that has resolved.
An action that chose no target announces none, and neither does a triggered trait's targeting. An
Equip's Personality and an Interrupt's own target are chosen outside this path and announce nothing.

The Interrupt step is step D of the Action Sequence, and it is a round of its own. When an action
hands its effects to {func}`~yasuki_core.engine.rules.triggers.resolve_action_effects`, they are
held on the stack as a `HeldAction` and, when any seat holds an Interrupt to take, an `ActionRound`
of kind `INTERRUPT` is pushed over the round the action was taken in, the active player first (CR,
Action Sequence step D; ShE datasheet, Interrupt). Inside it `legal_actions` offers each seat a
{class}`~.PlayInterrupt` per card and Interrupt that answers the forecast, naming by key an
Interrupt a keyword on the card confers, plus a `Pass`. A seat
holding none is skipped, as is a seat with no unit at the battlefield while a battle is being
fought (CR, Actions in Battle: the Rule of Presence applies to Interrupts), a seat that took an
Interrupt is offered again when the opportunity comes round, and consecutive passes close the
step and resolve the held action. What the action is about
to do is the {func}`~yasuki_core.engine.rules.interrupts.forecast`: the effects in order, the
members of a group or a `To`, an ability's built effects behind the
{class}`~yasuki_core.engine.rules.abilities.activation.ResolveAbility` that targets them, and an
attack's outcome when the attack reaches on the board as it stands. An Interrupt taken is stored
as a modification bound to the effect it answered and applied when that effect comes up to
resolve, which is the CR's "delayed until those effects occur": Okura's destroy waits on the Fear
it modifies, and a Courage discard adjusts the Fear as it resolves. A card that reads "negate"
returns {class}`~.Negated` around the effect it answers, which resolves as nothing where the
effect would have, and the forecast then shows nothing behind it. An effect a {class}`~.Negation`
in force will negate as it commits is left out of the forecast too. When the forecast holds several
effects a card could answer, {class}`~.ChooseInterruptEffect` asks which, and a card that answers
the action as a whole, "negate the action's effects", sets `answers_every` and binds to all of
them at once. Any of the action's own effects can be answered, and only those: the step is over
what step E hands to `resolve_action_effects`, never a cost, a trait's effects or a rulebook
procedure's, and what a choice resolver produces later is not foreseeable and is not offered.

When the step closes and the held action resumes, step E checks the action's targeting again: a
target an Interrupt left illegal for its phrase, as one sent home from the battle is, stops the
action's effects at the first that acts on it, and nothing after that happens (CR, Action Sequence
step E). The check is made once, as resolution begins, so a target the action's own effects move
still takes the rest of them. {func}`~.lapsed_targets` finds those targets, and the walker stops at
them through the provenance's `lapsed`.

An Interrupt is an action on the tape, so "the action" it modifies stays the one held beneath the
step: the action record is not reset by an Interrupt, and backing out of any question an Interrupt
asks unwinds the Interrupt alone. During an action whose ability sets `unstoppable`, the modifier
printed ahead of its designator, no other seat is entitled in the step (ShE datasheet,
Unstoppable). An Interrupt's `limit` says how often a seat may take it: once per turn for one taken
from play (CR, Using Abilities 0.3), once per action for a Repeatable Interrupt (CR, Repeatable),
read from the Interrupts that stand under the action on the resolution tree, or without limit for
one that prints "any number of times per action".

A keyword confers an Interrupt on every card carrying it through `register_keyword_interrupt`,
keyed and marked `from_keyword` and `from_rulebook`, the way a keyword confers an ability.
{func}`~.interrupts_for` lists a card's own Interrupt, the ones a grant gives it, and the ones its
keywords confer, and {func}`~.interrupt_for` finds one by key even after the card has lost the
keyword. A card grants an Interrupt through a `@granted_interrupt` factory read from the same grant
records as `@granted_ability`, and {func}`~.printed_interrupt` is what a factory copying a card's own
Interrupt reads. A {class}`~.Replacement` keeps the Interrupt it was taken with, so a granted or
keyword Interrupt still answers its effect after the grant has lapsed. An Interrupt's `tireless` lets
it be taken while its card is bowed, as an ability's does. Taken from hand,
a rulebook Interrupt pays its own `cost` and plays nothing. The datasheet's Courage and Honor
Interrupts, in `rulebook/courage_and_honor.py`, are two of these. Each asks for its adjustment
through an {class}`~.AskOption` in its `Interruption.costs`, which are paid with its cost because
they depend on the effect it answers. The answer returns the discard, paid as a cost that no
negation reaches, and an {class}`~.AdjustPending` deferred behind it, which binds the adjustment to
the effect as the Interrupt's own effect. The question comes before the discard, against the CR's
order, so that backing out of it leaves the card in hand.

A Personality or attachment prints an Interrupt too, taken from play rather than from hand, and an
Event face up in a Province may as well. Its `located_at` names the battlefield or the Province,
and it is offered under the gates an activated ability in play answers to: unbowed, within the
Rules of Location, and unused this turn. `cost` is what the card
gives up to take it, so "destroy this Item to negate" and "reshuffle Aitso to negate" are both
costs, and a card that cannot pay is not offered. `applies` narrows the offer beyond the effect's
type, so Doji Yuten answers a bowing of his controller's other Personality and not his own.

An attack's outcome, the `Bow` behind a Fear or the `Destroy` behind a Ranged Attack, follows the
comparison through the cascade as an effect of its own and is in the forecast when the attack
reaches, so an Interrupt answering `Bow` or `Destroy` is offered against what an attack would do.

An Interrupt that reads "Target your X" sets `targets`, and the step asks for the target with a
{class}`~.ChooseInterruptTarget` once the card is named, passing the chosen card to `interrupt` as
a fourth argument. A card whose `targets` finds nothing is not offered.

The action's targeting is itself the first effect in the window. Once a seat has chosen an ability's
targets, {func}`~.apply_ability_target` resolves a single
{class}`~yasuki_core.engine.rules.abilities.activation.ResolveAbility` effect carrying what every
"target" phrase took: performing it produces the ability's effects against them as its follow-on,
and once it has resolved {func}`~yasuki_core.engine.rules.abilities.activation.action_targets` reads
the action's targets from it on the resolution tree. That effect is where "the action targets him
instead of another card, if legal" lives. {card}`Final Sacrifice` answers `ResolveAbility` and replaces it with one
naming the Yojimbo, so the ability is built against him and nothing has to be redirected. "If legal"
is {func}`~yasuki_core.engine.rules.interrupts.legal_substitutes`: of the cards the Interrupt names,
those the ability could target other than the one chosen, and none where the ability targets more or
fewer than one card. An ability that hits every card it names takes no target (CR X.2), so
it resolves with no `ResolveAbility` and records no target: its effects alone are in the window.
