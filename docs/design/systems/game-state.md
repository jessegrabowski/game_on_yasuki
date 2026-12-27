# GameState

Every card function is handed a `GameState`, and it gets nothing else. The fields divide into two
kinds: what the game is, and what the engine is part-way through.

## The board and the turn

`table` is the shared board substrate, and [Board queries](board-queries.md) is how to ask it
questions. `active` is whose turn it is, `turn` counts them, `phase` says where in the turn, and
`round` is the Action Round open in that phase.

`gold` is each seat's transient pool. Gold produced while paying a cost stays there for further
costs in the same phase and is cleared when the phase ends, which is why a card cannot bank
production across phases.

`favor_holder` is the seat holding the Imperial Favor, or None.
[The Imperial Favor](the-imperial-favor.md) covers what reads it.

## Winning and losing

`winner`, `loser`, `win_reason` and `loss_reason` are set together by {meth}`~.GameState.win` and
{meth}`~.GameState.lose`. The reasons are worded for a player rather than for a log.

`active_rules` is the interesting one:

```{literalinclude} ../../../src/yasuki_core/engine/rules/state.py
:start-at: active_rules : dict mapping PlayerId to frozenset of VictoryRule
:end-at: the dict is held to nothing. Default empty.
:dedent: 4
:language: text
```

A card that exempts its controller from a loss condition drops a rule from that seat's set. It does
not set a flag somewhere for the loss check to consult.

The rules are checked at the moment the CR names for each. An Honor Victory is read off the Honor a
seat starts its turn with and a Dishonor loss off the Honor it ends its turn with, so both are
called by the turn flow at that boundary. An Enlightenment Victory is won "immediately" by a seat
controlling Rings of all five elements, so {func}`~.enlightenment` is a state-based action and
runs after every committed effect. A Ring whose text says it does not count registers through
`register_no_enlightenment`. A card that stops another Ring counting lays an
{class}`~.EnlightenmentExclusion` on it, which lapses when that Ring leaves play.
{func}`~.counts_towards_enlightenment` reads both. A Ring that enters play excluded carries the
record on its {class}`~.PutIntoPlay`, because a record laid after it lands would come too late for
the check that runs after every committed effect.

## What replay rebuilds

Most of the rest is ephemeral. `stack`, `ongoing`, `delayed`, `round_stack`, `responded`,
`created_by`, `tokens_created`, `attack`, `look`, `turn_events`, `previous_turn_events`, `conditions_holding`,
`announced_cards`, `banished_on_leaving_play`, `asked_outside_action`, `action` and its companions are all rebuilt by re-running the tape rather than serialized. [The replay log](the-replay-log.md) covers why.

`pending` is the question the engine has stopped on, or None, and `stack` is the work waiting
behind it. Together they are the engine's whole notion of "part-way through". A client reads
`pending` to know who is asked and what they may answer, and `awaiting_decision` is the same
question as a boolean. Only {func}`~.submit` and {func}`~.cancel` clear it, and every cascade entry
point raises while it is set. [Decisions and resumption](decisions-and-resumption.md) is the
lifecycle. A card never reads it: a handler runs on a cleared slot, and the request it raises is
the one that will be pending when control returns.

Ephemeral does not mean empty at rest. `ongoing` holds every continuous grant and negation in force
and its order is load-bearing, since grants apply in creation order.

`rng` is the engine's only source of randomness, rebuilt from `seed`. A handler that wants a random
choice uses it. Anything else makes the tape a lie.

## The fields a card reads most

`created_by` records what made what, and {meth}`~.GameState.creations_of` reads it back.
[Cards that create cards](../../contributing/creating_cards.md) covers it.

`once_per` carries usage flags for once-per-turn and once-per-game abilities, keyed by a string the
caller picks. A turn-scoped key carries the turn, so it lapses without being cleared. A seat's
once-per-game key, {func}`~.seat_game_key`, carries none.

`straighten_delayed` holds cards that may not straighten, each with a `StraightenDelay` recording
the turn the delay began and the edge of its controller's next Action Phase that lifts it, the
beginning or the end.

`action_record` is the {class}`~.ActionRecord` of the action last taken outside a step, which is
the one an Interrupt or a Response answers. What the action did hangs from it as its resolution
tree, so a card reads {func}`~.declared_amount` and never a field of the state itself. `resolving`
lists the records of the actions and the battle resolution still resolving, outermost first, and
[The stack and the tree](../stack-and-tree.md) covers what hangs from them.

Whether the action paid a Favor cost is read from its resolution tree, where
{class}`~.PayFavorCost` stands once paid. It is settled during payment and not at announcement,
since an action with an alternate cost is a Favor action only when the Favor is the half actually
paid.

An ability's `cost`, its `targets`, its `effects` and a choice resolver are handed the node of
their own action and read it there, and {func}`~.declared_amount` and {func}`~.declared_options`
take that node. The node is built from the record on top of `resolving`, which
{func}`~.resolving_node` reads. As the action is announced nothing is resolving yet, so legality
hands `cost` and `targets` a bare node, holding the action and its seat and nothing beneath them. A
targeting that an Interrupt substitutes is built while the Interrupt is on top, so its functions
are handed {func}`~.answered_action`, the node of `action_record`.

A Response reads the action it answers from its own node, as {attr}`~.ActionNode.answers`. Its
`seat` is the seat that announced the action, for a card that says "if the action was yours".
What the action did is read with {meth}`~.ActionNode.did`, for a Response that asks "if it
discarded a Fate card", and the cards it was pointed at with {func}`~.action_targets`, for "if it
targeted this Personality". What an Interrupt or a Response does is left out of both, since a
Strategy played as an Interrupt to your opponent's action is your doing and not the action's.
`answers` is None for an action taken outside an Interrupt step or a Response Step.

`turn_events` is the same
record for the whole turn, steps included, and `ActionResolved` is on it once per action, so a card
that counts what happened this turn folds over it rather than asking the state to keep a count for
it: {func}`~.favor_actions_this_turn` is the one such fold. The action's keywords, such as
Political, are not stored: {func}`~.action_keywords` reads them for an action's node off the
ability's registration or off the ruleset for a rulebook action.

## Where a card plugs in

By reading, never by writing. A handler returns effects and the cascade commits them, and
[Effects](effects.md) is that contract.
