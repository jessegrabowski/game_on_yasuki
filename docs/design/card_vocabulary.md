# Card vocabulary

A card's behavior is expressed entirely in a closed set of data types. Cards do not mutate the
board. They return *effects*, and a single boundary applies them. The listings below name every
member of each category, so a type missing from one of them is a gap in this page and not a type
you may not use. [Build from the vocabulary](build_from_the_vocabulary.md) states when a new
member is warranted and what adding one owes.

This page is the index. The pages that explain how these types behave at runtime are
[Effects](systems/effects.md), [Triggers and the cascade](systems/triggers-and-the-cascade.md),
[Abilities and costs](systems/abilities-and-costs.md) and [The turn machine](systems/turn-flow.md).

## Effects

An effect is a frozen dataclass describing one change to game state, and it carries its own
behavior. `perform` commits the change and returns the events it raises. `is_payable` reports
whether an ability can pay the effect as a cost. `describe` names the effect in one line, for
reading a cascade back. Triggers and activated abilities return lists of effects, and the cascade
commits each in turn, draining the events they raise until no further events are produced.

An `InterruptingEffect` pauses the cascade rather than committing. The walker records the decision
its `request` returns, stashes the remainder of the cascade, and resumes once the seat answers. An
effect cannot declare itself interrupting without supplying that decision, because `request` is
abstract on the category. Most are questions and nothing else. A few are effects that ask only when
they must, and commit like any other when `pauses` says there is nothing to ask: `DiscardFromHand`
asks when its holder has more cards than it takes, and `PutIntoPlay` asks which Province a
Fortification attaches to when none is named. An Interrupt is spent as the effect it answers comes
up, ahead of any question, so `PutIntoPlay` is open to the Interrupt step only when it has nothing
to ask.

An action's own effects are held beneath the Interrupt step before any of them resolves. The
walker leaves them on the stack as a `HeldAction` while an Interrupt round is open over them, opens
that round only when a seat holds an Interrupt answering something in the forecast, and resumes
the action once every seat has passed, so an action nothing answers costs a lookup and nothing
more. Which effects are the action's own is decided at the entry point: step E of the
Action Sequence hands them to `resolve_action_effects`, a cost goes through `pay_costs`, and
everything else, a trait's return, a rulebook procedure's effects, goes through `resolve_effects`,
and neither is held there. An effect opts out through `is_interruptible` only when there is nothing
to interrupt, such as an Honor change of zero or an Honor loss a card prevents. An effect that acts
on a card names it as its `subject_id`, which a negation naming that card matches. Card memory,
such as a once-per-turn record, names none.

`seppuku` is the one builder in the module: the CR defines seppuku as two effects, a rehonoring and
then a destruction, and a handler returns that pair so each passes the Interrupt step on its own.
The CR adds that neither can be negated, so both are built with `negatable=False`, which a lasting
negation and an Interrupt that negates both respect. Every effect takes `negatable`, so a card
reading "an effect that cannot be negated" builds its effect the same way, as {card}`Berserker Rage`
does its bow.

Effects in a list happen in the order they are written, and what each one sets off resolves before
the next applies (CR 20F, Timing), so a step that follows another card's reaction to what just
happened is simply the next effect. `To` links two effects the CR joins with "to": the second
applies only if the first actually happened (CR, Independence of Effects).

`Simultaneously` is the counterpart for one occurrence. A piece of text or a rule that acts on
several cards at once, as battle resolution destroying an army does, returns its effects inside a
`Simultaneously`, so nothing reacts to any of them until all have happened. The state-based rules
are still enforced after each member. Several sentences stay a plain list, since effects "occur in
the order they are written" (CR, Order of Effects).

```{eval-rst}
.. currentmodule:: yasuki_core.engine.rules.effects

.. autosummary::

   AdjustCounter
   AlternateEffects
   Arrange
   Ask
   AskAmount
   AskDistribution
   AskOption
   AttachCard
   Banish
   AttackEffect
   BanishTopFate
   Bow
   Choose
   CounterOnAttachedProvince
   CreateToken
   DelayStraighten
   DelayedEffect
   Destroy
   DestroyProvince
   Discard
   DiscardFavor
   DiscardFromHand
   Dishonor
   DrawCard
   Evaluate
   Effect
   Fear
   GainGold
   GainHonor
   GainProvince
   LookAtHand
   LookAtTop
   EndLook
   ShowTo
   LoseGame
   WinGame
   MeleeAttack
   GrantCompassion
   GrantNegation
   GrantStatChangeNegation
   NegateAction
   Negated
   AdditionalAction
   GrantPriority
   GrantAbility
   GrantAdditionalUse
   GrantConditionalModifier
   GrantKeyword
   GrantMinimum
   GrantLobbyBonus
   GrantSeatAbility
   GrantModifier
   InterruptingEffect
   Move
   MoveToDeck
   MoveToHand
   PayFavorCost
   PayGold
   PlaceInProvince
   PlaceOnDeck
   PutIntoPlay
   ReshuffleFromHand
   RangedAttack
   Recruit
   RefillProvince
   Rehonor
   RevokeGrants
   seppuku
   RevealProvinces
   Show
   ShuffleDeck
   Simultaneously
   SpendOncePerTurn
   SpendSeatOncePerTurn
   Straighten
   TakeFavor
   To
   TurnFaceUp
   TurnOver
   Unpayable
```

## Events

An event records a state change that has already been committed. A trigger subscribes to one event
type and one card's `printed_id`. The cascade drains the events raised by its effects until no
further events are produced. `ProducingGold` is the exception to "already committed": it opens the
window *before* a producer's yield is read, so a trait firing there still counts toward the
production it interrupts, and `ProducedGold` announces the result once the Gold has landed.
`Destroying` is announced before a destruction commits, so a trait reading "before this card is
destroyed" acts while the card still stands, and `ProvinceDestroying` does the same for a
Province. `NextTime` is no event: it names the next time an event names a card, which a
`DelayedEffect` waits for as "after this card is destroyed" reads.
`LastKnownState` is no event either: it is a card as it stood before an effect moved it, which
`GameState.last_known` keeps per card and `Destroyed` carries, so a reference to a card that has
left play reads it as it was (CR, References to Other Points in Time).

```{eval-rst}
.. currentmodule:: yasuki_core.engine.rules.vocabulary.game_events

.. autosummary::

   ActionAnnounced
   ActionResolved
   Assigned
   BattleSegmentStarted
   Bowed
   CardDiscarded
   CounterChanged
   Destroyed
   Destroying
   Dishonored
   EnteredPlay
   FavorDiscarded
   HiddenCardsShown
   HonorChanged
   LastKnownState
   NextTime
   PhaseStarted
   ProducedGold
   ProducingGold
   ProvinceDestroyed
   ProvinceDestroying
   Rehonored
   Revealed
   Straightened
   TargetsChosen
   TurnBoundary
```

## Decisions

A decision request is a question the engine puts to a single seat. The engine runs until it requires
input, records the request, and returns control. The seat replies with a `DecisionResponse`, and
execution resumes. The `accepts` method verifies that a response is structurally well formed.
Legality with respect to game state is checked separately.

```{eval-rst}
.. currentmodule:: yasuki_core.engine.rules.vocabulary.decisions

.. autosummary::

   AssignUnits
   ChooseBattlefield
   ChooseAbilityTarget
   ChooseAmount
   ChooseCards
   ChooseDiscard
   ChooseDistribution
   ChooseEquipTarget
   ChooseInterruptEffect
   ChooseInterruptTarget
   ChooseOption
   LeaveBowed
   ChoosePayment
   Confirm
   DecisionRequest
   DecisionResponse
```

## Deferred work

A work item is a unit of engine work held on `GameState.stack` and run once the current decision
clears. An action pushes its remaining steps onto the stack when an earlier step pauses, so that an
interrupting trait resolves first. The
stack is last in, first out. Work items are ephemeral: replay reconstructs the stack by re-running
the action rather than by deserializing it.

```{eval-rst}
.. currentmodule:: yasuki_core.engine.rules

.. autosummary::

   vocabulary.work.WorkItem
   abilities.activation.ApplyAbilityEffects
   abilities.activation.ResolveChosenTargets
   abilities.activation.SelectAbilityTarget
   abilities.strategy.DiscardPlayed
   abilities.strategy.ResolveStrategy
   battle.resolution.FightNextBattle
   battle.resolution.ResolveBattle
   effects.ApplyEffects
   gold.payment.ContinuePayment
   gold.production.CompleteProduction
   rulebook.equip.SelectEquipTarget
   triggers.ResumeCascade
   turn.action_sequence.TakeAction
   turn.sequence.AccrueSincerity
   turn.sequence.BeginNextTurn
   turn.sequence.OpenRound
```

## Stats, durations, and counters

A modifier adjusts one `Stat` for one `Duration`. A counter is named scalar state held on a card, and
each counter declares the per-count stat it grants, so a card's wealth tokens raise its Gold
Production without a modifier being recorded.

The ongoing types differ by what they rest on, and `Duration` decides how long one lasts.
[Stats: printed against effective](systems/stats.md) explains both. This page lists the closed
set a card can return.

```{eval-rst}
.. currentmodule:: yasuki_core.engine.rules.vocabulary.modifiers

.. autosummary::

   Stat
   Duration
   AbilityGrant
   AdditionalUse
   AttachedChange
   Condition
   ConditionalModifier
   KeywordGrant
   LobbyModifier
   Minimum
   Modifier
   RecordedChange
   SeatAbilityGrant
   StatChangeNegation
   StatChanges
   TextChange
   TokenChange
```

```{eval-rst}
.. currentmodule:: yasuki_core.game_pieces.counters

.. autosummary::

   Counter
```
