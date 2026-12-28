from dataclasses import replace
from collections.abc import Callable

import pytest

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules import interrupts, legality
from yasuki_core.engine.rules.abilities.activation import (
    ApplyAbilityEffects,
    ResolveAbility,
    SelectAbilityTarget,
    defer_ability,
    lapsed_targets,
)
from yasuki_core.engine.rules.abilities.costs import declared_amount, no_cost
from yasuki_core.engine.rules.abilities.model import Ability, Interrupt, Interruption, TargetGroup
from yasuki_core.engine.rules.abilities.registry import ability_for
from yasuki_core.engine.rules.board.queries import (
    opposing_units_in_battle,
    owned_personalities,
    personalities_in_play,
    province_zones,
)
from yasuki_core.engine.rules.effects import (
    AskOption,
    Bow,
    DeclareAmount,
    Effect,
    GainHonor,
    GrantModifier,
    Move,
)
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.stats.card_values import effective_force
from yasuki_core.engine.rules.triggers import answered_action, begin_action, resolve_effects
from yasuki_core.engine.rules.turn.action_sequence import submit
from yasuki_core.engine.rules.turn.sequence import run_stack
from yasuki_core.engine.rules.vocabulary.actions import (
    ActionTiming,
    ActivateAbility,
    Pass,
    PlayInterrupt,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseOption,
    DecisionResponse,
    PickedTargets,
    TotalAtMost,
)
from yasuki_core.engine.rules.vocabulary.game_events import Bowed, TargetsChosen
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Stat
from yasuki_core.engine.rules.vocabulary.work import ActionNode
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine import ops
from yasuki_core.engine.table import Location, ZoneKey, ZoneRole, location_of
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.prints import ActionPrint

from tests.yasuki_core.engine.builders import (
    combat_segment,
    holding,
    personality,
    province_card,
    put_in_play,
    two_seat_game,
)
from tests.yasuki_core.engine.rules.conftest import probe_ability, probe_interrupt, probe_resolver

# Imported for the ``substitute_probe`` Interrupt its module registers, which answers a
# ResolveAbility by pointing the action at another card.
from tests.yasuki_core.engine.rules.test_interrupts import _strategy

P1, P2 = PlayerId.P1, PlayerId.P2

GROUPED_PROBE = "grouped_target_probe"
HEAVY_PAIR_PROBE = "heavy_pair_probe"
HEAVY_PAIR_BOUND = 4
STALE_PROBE = "stale_bound_probe"
STALE_PENALTY = -3
PROVINCE_PROBE = "province_target_probe"


def _enemy_personalities(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    return [
        card.id
        for seat in game.table.seats
        if seat is not source.owner
        for card in owned_personalities(game, seat)
    ]


def _grouped_ability() -> Ability:
    """One "target" phrase declared as a group, taking one or two enemy Personalities and bowing
    them."""
    return Ability(
        timings=(ActionTiming.OPEN,),
        label="Open: bow one or two target enemy Personalities",
        cost=lambda game, node, source: [],
        target_groups=(
            TargetGroup(
                candidates=_enemy_personalities,
                count=lambda game, node, source, picked, offered: (1, 2),
            ),
        ),
        effects=lambda game, node, source, target: [Bow(target.id)],
    )


def test_one_card_targeted_by_a_declared_group_is_held_as_the_actions_targeting():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=GROUPED_PROBE))
    put_in_play(game, personality("P1-victim"))
    put_in_play(game, personality("P1-stand-in"))
    _strategy(game.table, "P1-sub", "substitute_probe", P1, gold_cost=0)
    game.action_record = begin_action(game, ActivateAbility(source.id), P2)

    with probe_ability(GROUPED_PROBE, _grouped_ability()):
        defer_ability(game, source, ability_for(game, source), plays_card=False)
        run_stack(game)
        submit(game, DecisionResponse(("P1-victim",)))

        assert legality.legal_actions(game, P1) == [Pass(), PlayInterrupt("P1-sub")]
        assert [effect.describe() for effect in interrupts.foreseen_now(game)] == [
            "P2-src targets P1-victim",
            "bow P1-victim",
        ]


WATCHER_PROBE = "targets_chosen_probe"
WATCHER_QUESTION = "targets_chosen_question"


def _target_the_victim(game: GameState) -> None:
    """Take the grouped probe as P2 and choose P1's victim, with P1's watcher in play."""
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=GROUPED_PROBE))
    put_in_play(game, personality("P1-victim"))
    put_in_play(game, personality("P1-watcher", printed_id=WATCHER_PROBE))
    game.action_record = begin_action(game, ActivateAbility(source.id), P2)
    defer_ability(game, source, ability_for(game, source), plays_card=False)
    run_stack(game)
    submit(game, DecisionResponse(("P1-victim",)))


def test_an_actions_chosen_targets_are_announced_before_it_resolves(reacting):
    game = two_seat_game()

    def _bow_the_watcher(ctx) -> list[Effect]:
        return [Bow(ctx.card.id)] if "P1-victim" in ctx.event.target_ids else []

    reacting(TargetsChosen, WATCHER_PROBE, _bow_the_watcher)

    with probe_ability(GROUPED_PROBE, _grouped_ability()):
        _target_the_victim(game)

    action = answered_action(game)
    assert action.did(TargetsChosen) == (TargetsChosen(P2, "P2-src", (("P1-victim",),)),)
    assert [bowed.card_id for bowed in action.did(Bowed)] == ["P1-watcher", "P1-victim"]


def test_a_question_asked_of_the_chosen_targets_is_answered_before_the_action_resolves(reacting):
    game = two_seat_game()

    def _ask(ctx) -> list[Effect]:
        return [AskOption(P1, ("yes", "no"), "Bow the watcher?", WATCHER_QUESTION, ctx.card.id)]

    def _answer(game, node, source_id, chosen, seat) -> list[Effect]:
        return [Bow(source_id)] if chosen == ("yes",) else []

    reacting(TargetsChosen, WATCHER_PROBE, _ask)

    with (
        probe_ability(GROUPED_PROBE, _grouped_ability()),
        probe_resolver(WATCHER_QUESTION, _answer),
    ):
        _target_the_victim(game)

        assert isinstance(game.pending, ChooseOption)
        assert not game.table.cards_by_id["P1-victim"].bowed

        submit(game, DecisionResponse(("yes",)))

    assert game.table.cards_by_id["P1-watcher"].bowed
    assert game.table.cards_by_id["P1-victim"].bowed


def test_an_ability_that_takes_no_target_announces_no_chosen_targets():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=GROUPED_PROBE))
    put_in_play(game, personality("P1-victim"))
    game.action_record = begin_action(game, ActivateAbility(source.id), P2)

    with probe_ability(GROUPED_PROBE, replace(_grouped_ability(), hits_every_target=True)):
        defer_ability(game, source, ability_for(game, source), plays_card=False)
        run_stack(game)

    assert game.table.cards_by_id["P1-victim"].bowed
    assert answered_action(game).did(TargetsChosen) == ()


def test_a_trait_that_targets_announces_no_chosen_targets():
    game = two_seat_game()

    with probe_ability(GROUPED_PROBE, replace(_grouped_ability(), trait=True)):
        _target_the_victim(game)

    assert game.table.cards_by_id["P1-victim"].bowed
    assert answered_action(game).did(TargetsChosen) == ()


def test_a_phrase_that_takes_no_card_announces_no_chosen_targets():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=GROUPED_PROBE))
    put_in_play(game, personality("P1-victim"))
    optional = replace(
        _grouped_ability(),
        target_groups=(
            TargetGroup(
                candidates=_enemy_personalities,
                count=lambda game, node, source, picked, offered: (0, 1),
            ),
        ),
    )
    game.action_record = begin_action(game, ActivateAbility(source.id), P2)

    with probe_ability(GROUPED_PROBE, optional):
        defer_ability(game, source, ability_for(game, source), plays_card=False)
        run_stack(game)
        submit(game, DecisionResponse(()))

    assert answered_action(game).did(TargetsChosen) == ()


def _other_enemy_personalities(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    return [
        card_id
        for card_id in _enemy_personalities(game, node, source, picked)
        if card_id not in picked[0]
    ]


def test_an_ability_with_two_phrases_announces_both_once_the_second_is_chosen():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=GROUPED_PROBE))
    put_in_play(game, personality("P1-first"))
    put_in_play(game, personality("P1-second"))
    two_phrases = Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        target_groups=(
            TargetGroup(
                candidates=_enemy_personalities,
                count=lambda game, node, source, picked, offered: (1, 1),
            ),
            TargetGroup(
                candidates=_other_enemy_personalities,
                count=lambda game, node, source, picked, offered: (1, 1),
            ),
        ),
        effects_for_groups=lambda game, node, source, groups: [],
    )
    game.action_record = begin_action(game, ActivateAbility(source.id), P2)

    with probe_ability(GROUPED_PROBE, two_phrases):
        defer_ability(game, source, ability_for(game, source), plays_card=False)
        run_stack(game)
        submit(game, DecisionResponse(("P1-first",)))
        assert answered_action(game).did(TargetsChosen) == ()

        submit(game, DecisionResponse(("P1-second",)))

    assert answered_action(game).did(TargetsChosen) == (
        TargetsChosen(P2, "P2-src", (("P1-first",), ("P1-second",))),
    )


def _stale_bound_ability() -> Ability:
    """A phrase whose ceiling is read off the source's own Force, which its cost then lowers."""
    return Ability(
        timings=(ActionTiming.OPEN,),
        label="Open: lower this card's Force to bow a Personality it still outweighs",
        cost=lambda game, node, source: [
            GrantModifier(
                source.id, source.id, Stat.FORCE, STALE_PENALTY, Duration.UNTIL_END_OF_TURN
            )
        ],
        target_groups=(
            TargetGroup(
                candidates=lambda game, node, source, picked: [
                    card.id for card in personalities_in_play(game) if card is not source
                ],
                limits=lambda game, node, source, picked: (
                    TotalAtMost(
                        tuple(
                            (card.id, effective_force(game, card))
                            for card in personalities_in_play(game)
                        ),
                        effective_force(game, source) - 1,
                    ),
                ),
            ),
        ),
        effects=lambda game, node, source, target: [Bow(target.id)],
    )


def test_a_cost_that_lowers_the_ceiling_drops_the_candidates_it_shuts_out():
    # The candidates are fixed before the cost is paid and the limits are read after it, so asking
    # for a candidate the cost shut out would strand the seat on a question with no legal answer.
    game = two_seat_game()
    source = put_in_play(game, personality("P1-src", printed_id=STALE_PROBE, force=6))
    put_in_play(game, personality("P2-heavy", owner=P2, force=4))
    game.action_record = begin_action(game, ActivateAbility(source.id), P1)

    with probe_ability(STALE_PROBE, _stale_bound_ability()):
        ability = ability_for(game, source)
        # Force 6 bounds the set at 5, so the 4F Personality is on offer when the action is
        # announced; paying leaves Force 3 and a bound of 2, which it no longer fits.
        assert legality.legal_targets(game, answered_action(game), source, ability) == ["P2-heavy"]

        defer_ability(game, source, ability, plays_card=False)
        run_stack(game)

        assert game.pending is None
        assert not game.table.cards_by_id["P2-heavy"].bowed


def _heavy_pair_ability() -> Ability:
    """A phrase taking two Personalities whose total Force must stay under five."""
    return Ability(
        timings=(ActionTiming.OPEN,),
        label="Open: bow two target Personalities with total Force less than 5",
        cost=lambda game, node, source: [],
        target_groups=(
            TargetGroup(
                candidates=_enemy_personalities,
                count=lambda game, node, source, picked, offered: (2, 2),
                limits=lambda game, node, source, picked: (
                    TotalAtMost(
                        tuple(
                            (card.id, effective_force(game, card))
                            for card in personalities_in_play(game)
                        ),
                        HEAVY_PAIR_BOUND,
                    ),
                ),
            ),
        ),
        effects=lambda game, node, source, target: [Bow(target.id)],
    )


def test_a_phrase_whose_limits_seat_no_pair_is_not_offered():
    # Every candidate passes the limit alone, and no pair does. Asking would put a question in
    # front of the seat with nothing it could confirm.
    game = two_seat_game()
    source = put_in_play(game, holding("P1-src", owner=P1, printed_id=HEAVY_PAIR_PROBE))
    for card_id in ("P2-one", "P2-two", "P2-three"):
        put_in_play(game, personality(card_id, owner=P2, force=3))

    with probe_ability(HEAVY_PAIR_PROBE, _heavy_pair_ability()):
        ability = ability_for(game, source)

        targets = legality.legal_targets(game, answered_action(game), source, ability)
        assert targets == ["P2-one", "P2-two", "P2-three"]
        assert legality.phrases_reachable(game, answered_action(game), source, ability) is False
        assert ActivateAbility("P1-src") not in legality.legal_actions(game, P1)


def test_a_phrase_whose_limits_seat_a_pair_is_offered():
    game = two_seat_game()
    source = put_in_play(game, holding("P1-src", owner=P1, printed_id=HEAVY_PAIR_PROBE))
    put_in_play(game, personality("P2-light", owner=P2, force=1))
    put_in_play(game, personality("P2-heavy", owner=P2, force=3))  # 1 + 3 fits the bound of 4

    with probe_ability(HEAVY_PAIR_PROBE, _heavy_pair_ability()):
        ability = ability_for(game, source)

        assert legality.phrases_reachable(game, answered_action(game), source, ability) is True
        assert ActivateAbility("P1-src") in legality.legal_actions(game, P1)


SEND_HOME = Interrupt(
    answers=Bow,
    interrupt=lambda game, source, bow: Interruption(
        bow, effects=(Move(bow.card_id, Location.home(P2)),)
    ),
)
LET_BE = Interrupt(answers=Bow, interrupt=lambda game, source, bow: Interruption(bow))


def _gain_honor(target: L5RCard) -> Effect:
    return GainHonor(P1, 1)


def _send_home(target: L5RCard) -> Effect:
    return Move(target.id, Location.home(P2))


def _bow_an_enemy(*effects_before_the_bow: Callable[[L5RCard], Effect]) -> Ability:
    return Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=lambda game, node, source: list(opposing_units_in_battle(game, source.owner)),
        effects=lambda game, node, source, target: [
            *(make(target) for make in effects_before_the_bow),
            Bow(target.id),
        ],
    )


def _interrupted_bow(ability: Ability, interrupt: Interrupt) -> EngineSession:
    """P1's raider takes ``ability`` against P2's guard, and P2 answers the Bow with
    ``interrupt``."""
    probe = L5RCard.of(
        ActionPrint,
        id="probe",
        name="probe",
        printed_id="step_e_interrupt_probe",
        side=Side.FATE,
        owner=P2,
    )
    cards = [
        personality("raider", printed_id="step_e_probe", force=3),
        personality("guard", owner=P2, force=2),
    ]
    with (
        probe_ability("step_e_probe", ability),
        probe_interrupt("step_e_interrupt_probe", interrupt),
    ):
        session = combat_segment(cards, {"raider": 0}, {"guard": 0}, in_hand=[probe])
        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("guard",)))
        session.act(P2, PlayInterrupt("probe"))
    return session


@pytest.mark.parametrize(
    ("interrupt", "bowed"), [(SEND_HOME, False), (LET_BE, True)], ids=["send_home", "let_be"]
)
def test_a_target_an_interrupt_left_illegal_stops_the_effects_that_require_it(interrupt, bowed):
    session = _interrupted_bow(_bow_an_enemy(_gain_honor), interrupt)

    game = session.game
    assert game.table.seats[P1].honor == 1
    assert game.table.cards_by_id["guard"].bowed is bowed


def test_a_target_the_action_itself_moves_still_takes_the_rest_of_its_effects():
    session = _interrupted_bow(_bow_an_enemy(_send_home), LET_BE)

    guard = session.game.table.cards_by_id["guard"]
    assert location_of(session.game.table, guard).is_home
    assert guard.bowed


def _own_provinces(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    return [key.token for key, _ in province_zones(game, source.owner)]


def _province_then_enemy_ability() -> Ability:
    """Two "target" phrases: one of its owner's Provinces, then an enemy Personality."""
    return Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        target_groups=(
            TargetGroup(
                candidates=_own_provinces,
                count=lambda game, node, source, picked, offered: (1, 1),
                provinces=True,
            ),
            TargetGroup(
                candidates=_enemy_personalities,
                count=lambda game, node, source, picked, offered: (1, 1),
            ),
        ),
        effects_for_groups=lambda game, node, source, groups: [],
    )


def _province_ability() -> Ability:
    return Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=lambda game, node, source: _own_provinces(game, node, source, ()),
        targets_provinces=True,
        effects=lambda game, node, source, province: [],
    )


def test_each_phrase_names_its_targets_as_provinces_or_as_cards():
    game = two_seat_game()
    victim = put_in_play(game, personality("P1-victim"))
    province = ZoneKey(P2, ZoneRole.PROVINCE, 0)

    named = _province_then_enemy_ability().targets_named(game, ((province.token,), ("P1-victim",)))

    assert named == ((province,), (victim,))


def test_a_targeting_over_two_phrases_names_and_narrates_every_target():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=PROVINCE_PROBE))
    victim = put_in_play(game, personality("P1-victim"))
    province = ZoneKey(P2, ZoneRole.PROVINCE, 0)
    targeting = ResolveAbility(source.id, ((province.token,), (victim.id,)))

    with probe_ability(PROVINCE_PROBE, _province_then_enemy_ability()):
        narrated = targeting.narrate(game)

    assert targeting.target_ids == (province.token, victim.id)
    assert narrated == f"{source.name} targets P2's province 0, {victim.name}"


def test_an_ability_targeting_a_province_narrates_the_province():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=PROVINCE_PROBE))
    province = ZoneKey(P2, ZoneRole.PROVINCE, 0)

    with probe_ability(PROVINCE_PROBE, _province_ability()):
        narrated = ResolveAbility(source.id, ((province.token,),)).narrate(game)

    assert narrated == f"{source.name} targets P2's province 0"


def test_a_destroyed_province_is_a_lapsed_target():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=PROVINCE_PROBE))
    province = ZoneKey(P2, ZoneRole.PROVINCE, 0)
    province_card(game.table, "P2-pv0", seat=P2, index=0)
    targeting = ResolveAbility(source.id, ((province.token,),))

    with probe_ability(PROVINCE_PROBE, _province_ability()):
        assert lapsed_targets(game, (targeting,)) == frozenset()
        ops.destroy_province(game.table, P2, province)

        assert lapsed_targets(game, (targeting,)) == frozenset({province.token})


NODE_PROBE = "node_probe_ability"


def _noting_its_node(handed: list) -> Ability:
    def note(game, node, source, target):
        handed.append(node)
        return []

    return Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=lambda game, node, source: [source.id],
        effects=note,
        hits_every_target=True,
    )


def test_an_ability_taken_under_another_action_reads_the_amount_it_declared_itself():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=NODE_PROBE))
    handed = []
    game.action_record = begin_action(game, ActivateAbility("held"), P1)
    resolve_effects(game, [DeclareAmount(8)])
    begin_action(game, ActivateAbility(source.id), P2)
    resolve_effects(game, [DeclareAmount(3)])

    with probe_ability(NODE_PROBE, _noting_its_node(handed)):
        ApplyAbilityEffects(source.id, (source.id,)).resume(game)

    (node,) = handed
    assert declared_amount(node) == 3


def _held_with_an_interrupt_resolving(game: GameState, source: L5RCard) -> None:
    game.action_record = begin_action(game, ActivateAbility(source.id), P2)
    resolve_effects(game, [DeclareAmount(8)])
    begin_action(game, PlayInterrupt("answer"), P1)
    resolve_effects(game, [DeclareAmount(3)])


def test_a_targeting_that_comes_up_unbuilt_reads_the_amount_of_the_action_answered():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=NODE_PROBE))
    handed = []
    _held_with_an_interrupt_resolving(game, source)

    with probe_ability(NODE_PROBE, _noting_its_node(handed)):
        ResolveAbility(source.id, ((source.id,),)).follow_on(game)

    (node,) = handed
    assert declared_amount(node) == 8


def test_a_targeting_an_interrupt_substitutes_reads_the_amount_of_the_action_answered():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=NODE_PROBE))
    handed = []
    _held_with_an_interrupt_resolving(game, source)

    with probe_ability(NODE_PROBE, _noting_its_node(handed)):
        interrupts._settled(game, ResolveAbility(source.id, ((source.id,),)))

    (node,) = handed
    assert declared_amount(node) == 8


def test_targets_read_after_the_cost_see_the_amount_their_own_action_declared():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=NODE_PROBE))
    amounts = []
    game.action_record = begin_action(game, ActivateAbility("held"), P1)
    resolve_effects(game, [DeclareAmount(8)])
    begin_action(game, ActivateAbility(source.id), P2)
    resolve_effects(game, [DeclareAmount(3)])

    def targets(game, node, source):
        amounts.append(declared_amount(node))
        return []

    after_cost = replace(_noting_its_node([]), targets=targets, targets_after_cost=True)
    with probe_ability(NODE_PROBE, after_cost):
        SelectAbilityTarget(source.id, None).resume(game)

    assert amounts == [3]


def test_an_ability_resolved_outside_any_action_raises():
    game = two_seat_game()
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id=NODE_PROBE))

    with probe_ability(NODE_PROBE, _noting_its_node([])):
        with pytest.raises(RuntimeError, match="only under the action that took it"):
            ApplyAbilityEffects(source.id, (source.id,)).resume(game)
