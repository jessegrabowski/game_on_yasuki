from dataclasses import replace

import pytest

from yasuki_core import ruleset
from yasuki_core.engine.rules.rulebook.recruit import RECRUIT_AND_PROCLAIM, is_recruit
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.replay.game_log import replay
from yasuki_core.engine.rules import interrupts, legality
from yasuki_core.engine.rules.abilities.activation import (
    ApplyAbilityEffects,
    ResolveAbility,
    action_targets,
    apply_ability_target,
    defer_ability,
)
from yasuki_core.engine.rules.abilities.model import (
    Ability,
    CardLocation,
    Interrupt,
    Interruption,
    itself,
)
from yasuki_core.engine.rules.abilities.registry import (
    ability_for,
    granted_interrupt,
    register_ability,
    register_interrupt,
)
from yasuki_core.engine.rules.board.queries import attack_targets, owned_personalities
from yasuki_core.engine.rules.effects import (
    AdjustPending,
    AttachCard,
    Bow,
    Choose,
    Destroy,
    Discard,
    Effect,
    Fear,
    GainHonor,
    GrantNegation,
    Negated,
    RevokeGrants,
    Straighten,
)
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.triggers import (
    as_modified,
    choice_resolver,
    begin_action,
    resolve_action_effects,
    resolve_effects,
    answered_action,
    taken_under_the_action,
)
from yasuki_core.engine.rules.turn import action_sequence, sequence
from yasuki_core.engine.rules.turn.structure import (
    END_OF_TURN,
    INTERRUPT_TIMINGS,
    RESPONSE_TIMINGS,
    ActionRound,
    Boundary,
    Moment,
    Phase,
    RoundKind,
)
from yasuki_core.engine.rules.vocabulary.actions import (
    ActionTiming,
    ActivateAbility,
    DeclareAttack,
    Equip,
    Pass,
    PlayInterrupt,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseAbilityTarget,
    ChooseBattlefield,
    ChooseCards,
    ChooseInterruptEffect,
    ChooseOption,
    ChooseInterruptTarget,
    ChoosePayment,
    DecisionResponse,
)
from yasuki_core.engine.rules.vocabulary.game_events import (
    ActionAnnounced,
    Bowed,
    CardDiscarded,
    Destroyed,
    HonorChanged,
    Straightened,
)
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Negation, SeatAbilityGrant
from yasuki_core.engine.rules.negation import action_provenance
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import TableState, ZoneKey, ZoneRole
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.prints import ActionPrint, FatePrint, HoldingPrint, PersonalityPrint

from tests.yasuki_core.engine.rules.conftest import probe_ability
from tests.yasuki_core.engine.builders import (
    attachment,
    dealt_table,
    end_phase,
    holding,
    personality,
    province_card,
    put_in_play,
    register,
    sensei,
    stronghold,
    two_seat_game,
)

P1, P2 = PlayerId.P1, PlayerId.P2
PERSONAL_HONOR = 3
FEAR = 2

register_ability(
    "fear_probe",
    Ability(
        timings=(ActionTiming.BATTLE,),
        label="Battle: Fear",
        cost=lambda game, node, source: [],
        targets=lambda game, node, source: attack_targets(game, source, Fear),
        effects=lambda game, node, source, target: [Fear(FEAR, target.id, source.owner)],
    ),
)


register_ability(
    "fear_then_honor_probe",
    Ability(
        timings=(ActionTiming.BATTLE,),
        label="Battle: Fear, then gain Honor",
        cost=lambda game, node, source: [],
        targets=lambda game, node, source: attack_targets(game, source, Fear),
        effects=lambda game, node, source, target: [
            Fear(FEAR, target.id, source.owner),
            GainHonor(source.owner, 1),
        ],
    ),
)


register_ability(
    "honor_cost_probe",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="Open: lose 1 Honor to gain 2 Honor",
        cost=lambda game, node, source: [GainHonor(source.owner, -1)],
        targets=itself,
        effects=lambda game, node, source, target: [GainHonor(source.owner, 2)],
        hits_every_target=True,
    ),
)


register_ability(
    "two_gains_probe",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="Open: gain 2 Honor, then 3 Honor",
        cost=lambda game, node, source: [],
        targets=itself,
        effects=lambda game, node, source, target: [
            GainHonor(source.owner, 2),
            GainHonor(source.owner, 3),
        ],
        hits_every_target=True,
    ),
)


register_ability(
    "board_reading_probe",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="Open: gain 1 Honor, then 1 more, or 5 once above zero",
        cost=lambda game, node, source: [],
        targets=itself,
        effects=lambda game, node, source, target: [
            GainHonor(source.owner, 1),
            GainHonor(source.owner, 1 if game.table.seats[source.owner].honor == 0 else 5),
        ],
    ),
)


register_ability(
    "unstoppable_probe",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="Unstoppable Open: gain 2 Honor",
        cost=lambda game, node, source: [],
        targets=itself,
        effects=lambda game, node, source, target: [GainHonor(source.owner, 2)],
        hits_every_target=True,
        unstoppable=True,
    ),
)


register_interrupt(
    "negate_action_probe",
    Interrupt(
        label="Interrupt: negate the action's effects",
        answers=Effect,
        interrupt=lambda game, source, effect: Interruption(Negated(effect)),
        answers_every=True,
    ),
)


register_interrupt(
    "province_event_probe",
    Interrupt(
        label="Interrupt: discard this Event from play to gain 1 Honor as the action bows a card",
        answers=Bow,
        interrupt=lambda game, source, effect: Interruption(
            effect, effects=(GainHonor(source.owner, 1),)
        ),
        located_at=(CardLocation.PROVINCE,),
        cost=lambda game, node, source: [Discard(source.id, source.owner)],
    ),
)


COST_NODES: list = []


def _noting_the_node_its_cost_is_handed(game, node, source):
    COST_NODES.append(node)
    return []


register_interrupt(
    "cost_node_probe",
    Interrupt(
        label="Interrupt: as the action bows a card",
        answers=Bow,
        interrupt=lambda game, source, effect: Interruption(effect),
        located_at=(CardLocation.BATTLEFIELD,),
        cost=_noting_the_node_its_cost_is_handed,
    ),
)


register_ability(
    "battle_gain_probe",
    Ability(
        timings=(ActionTiming.BATTLE,),
        label="Battle: gain 1 Honor",
        cost=lambda game, node, source: [],
        targets=itself,
        effects=lambda game, node, source, target: [GainHonor(source.owner, 1)],
        hits_every_target=True,
    ),
)


register_ability(
    "reads_honor_probe",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="Open: gain 1 Honor, or 5 once above zero",
        cost=lambda game, node, source: [],
        targets=lambda game, node, source: [
            card.id
            for seat in game.table.seats
            if seat is not source.owner
            for card in owned_personalities(game, seat)
        ],
        effects=lambda game, node, source, target: [
            GainHonor(source.owner, 1 if game.table.seats[source.owner].honor == 0 else 5)
        ],
    ),
)


register_interrupt(
    "gift_probe",
    Interrupt(
        label="Interrupt: the acting seat gains 1 Honor, leave the gain alone",
        answers=GainHonor,
        interrupt=lambda game, source, effect: Interruption(
            effect, effects=(GainHonor(effect.seat, 1),)
        ),
    ),
)


register_ability(
    "gain_then_choose_probe",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="Open: gain 1 Honor, then choose",
        cost=lambda game, node, source: [],
        targets=itself,
        effects=lambda game, node, source, target: [
            GainHonor(source.owner, 1),
            Choose(source.owner, ("either", "or"), 1, 1, "interrupt_probe_choice", None),
        ],
        hits_every_target=True,
    ),
)


register_interrupt(
    "interrupt_probe",
    Interrupt(
        label="Interrupt: gain 1 Honor, leave the effect alone",
        answers=Fear,
        interrupt=lambda game, source, effect: Interruption(
            effect, effects=(GainHonor(source.owner, 1),)
        ),
    ),
)


register_interrupt(
    "negate_fear_probe",
    Interrupt(
        label="Interrupt: negate the action's Fear",
        answers=Fear,
        interrupt=lambda game, source, effect: Interruption(Negated(effect)),
    ),
)


register_interrupt(
    "bow_interrupt_probe",
    Interrupt(
        label="Interrupt: gain 1 Honor as the action bows a card",
        answers=Bow,
        interrupt=lambda game, source, effect: Interruption(
            effect, effects=(GainHonor(source.owner, 1),)
        ),
    ),
)


register_interrupt(
    "bow_negating_probe",
    Interrupt(
        label="Interrupt: negate a Bow",
        answers=Bow,
        interrupt=lambda game, source, effect: Interruption(Negated(effect)),
    ),
)


register_interrupt(
    "attach_negating_probe",
    Interrupt(
        label="Interrupt: negate an attach",
        answers=AttachCard,
        interrupt=lambda game, source, effect: Interruption(Negated(effect)),
    ),
)


register_ability(
    "bow_then_destroy_probe",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="Open: bow a target enemy unbowed Personality, then destroy it",
        cost=lambda game, node, source: [],
        targets=lambda game, node, source: [
            card.id
            for seat in game.table.seats
            if seat is not source.owner
            for card in owned_personalities(game, seat)
            if not card.bowed
        ],
        effects=lambda game, node, source, target: [
            Bow(target.id),
            Destroy(target.id, source.owner),
        ],
    ),
)


register_interrupt(
    "substitute_probe",
    Interrupt(
        label="Interrupt: the action targets your other Personality instead, if legal",
        answers=ResolveAbility,
        interrupt=lambda game, source, targeting, target: Interruption(
            replace(targeting, targets=((target.id,),), effects=None)
        ),
        targets=lambda game, source, targeting: interrupts.legal_substitutes(
            game, targeting, [card.id for card in owned_personalities(game, source.owner)]
        ),
    ),
)


register_interrupt(
    "bow_another_probe",
    Interrupt(
        label="Interrupt: bow your target Personality as the action bows a card",
        answers=Bow,
        interrupt=lambda game, source, effect, target: Interruption(
            effect, effects=(Bow(target.id),)
        ),
        targets=lambda game, source, effect: [
            card.id for card in owned_personalities(game, source.owner) if not card.bowed
        ],
    ),
)


def _keyword_card(table: TableState, card_id: str, owner: PlayerId, keyword: str) -> L5RCard:
    card = L5RCard.of(
        FatePrint,
        id=card_id,
        printed_id=card_id,
        name=f"{keyword} Fate",
        side=Side.FATE,
        owner=owner,
        keywords=(keyword,),
    )
    table.zones[ZoneKey(owner, ZoneRole.HAND)].add(register(table, card))
    return card


def _honor_card(table: TableState, card_id: str, owner: PlayerId) -> L5RCard:
    return _keyword_card(table, card_id, owner, "Honor")


def _courage_card(table: TableState, card_id: str, owner: PlayerId) -> L5RCard:
    return _keyword_card(table, card_id, owner, "Courage")


def _strategy(
    table: TableState,
    card_id: str,
    printed_id: str,
    owner: PlayerId,
    gold_cost: int = 0,
    text: str = "",
    keywords: tuple[str, ...] = (),
) -> L5RCard:
    card = L5RCard.of(
        ActionPrint,
        id=card_id,
        name=card_id,
        printed_id=card_id if printed_id is None else printed_id,
        side=Side.FATE,
        owner=owner,
        gold_cost=gold_cost,
        text=text,
        keywords=keywords,
    )
    table.zones[ZoneKey(owner, ZoneRole.HAND)].add(register(table, card))
    return card


HONOR_UP, HONOR_DOWN = ("honor", "Increase by 1"), ("honor", "Reduce by 1")
COURAGE_UP, COURAGE_DOWN = ("courage", "+2 strength"), ("courage", "-2 strength")


def _discard_to_interrupt(
    session: EngineSession, seat: PlayerId, card_id: str, adjustment: tuple[str, str]
) -> None:
    key, wording = adjustment
    session.act(seat, PlayInterrupt(card_id, key))
    session.submit(seat, DecisionResponse((wording,)))


def _discard_to_interrupt_in(game: GameState, card_id: str, adjustment: tuple[str, str]) -> None:
    key, wording = adjustment
    action_sequence.perform(game, PlayInterrupt(card_id, key))
    action_sequence.submit(game, DecisionResponse((wording,)))


def _asked(session: EngineSession) -> PlayerId:
    """The seat the open Interrupt step is offering to."""
    return _asked_seat(session.game)


def _honor(session: EngineSession, seat: PlayerId) -> int:
    return session.game.table.seats[seat].honor


# --- the Honor Interrupt, against a Proclaimed recruit ---


def _proclaim_session(
    honor_cards: dict[PlayerId, int], *, watcher: str | None = None
) -> EngineSession:
    """A session that has just paid for a Proclaimed recruit worth ``PERSONAL_HONOR``."""
    table = dealt_table(hand=0)
    put_in_play(table, stronghold(P1, gold_production=8, clan="Crab"))
    if watcher is not None:
        put_in_play(table, holding("P1-watcher", printed_id=watcher))
    samurai = L5RCard.of(
        PersonalityPrint,
        id="P1-samurai",
        printed_id="P1-samurai",
        name="P1-samurai",
        side=Side.DYNASTY,
        owner=P1,
        force=2,
        chi=2,
        clan="Crab",
        personal_honor=PERSONAL_HONOR,
        gold_cost=0,
        honor_requirement=0,
    )
    samurai.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(register(table, samurai))
    table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    for seat, count in honor_cards.items():
        for index in range(count):
            _honor_card(table, f"{seat.name}-honor{index}", seat)
    session = EngineSession.start(table, P1, seed=4, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)
    proclaim = next(
        action
        for action in session.legal_actions(P1)
        if is_recruit(action) and action.ability_key == RECRUIT_AND_PROCLAIM
    )
    session.act(P1, proclaim)
    return session


def test_the_opponent_is_offered_the_honor_interrupt_and_the_gain_shrinks():
    session = _proclaim_session({P2: 1})
    assert _asked(session) is P2
    assert session.legal_actions(P2) == [Pass(), PlayInterrupt("P2-honor0", "honor")]
    assert session.project(P2).interrupting == "the Recruit of P1-samurai"

    _discard_to_interrupt(session, P2, "P2-honor0", HONOR_DOWN)

    assert _honor(session, P1) == PERSONAL_HONOR - 1
    assert session.game.pending is None
    discard = session.game.table.zones[ZoneKey(P2, ZoneRole.FATE_DISCARD)]
    assert [card.id for card in discard.cards] == ["P2-honor0"]


def test_the_recruits_interrupt_step_opens_before_the_card_enters_play():
    session = _proclaim_session({P2: 1})

    samurai = session.game.table.cards_by_id["P1-samurai"]
    assert _asked(session) is P2
    assert samurai not in session.game.table.battlefield.cards

    session.act(P2, Pass())

    assert samurai in session.game.table.battlefield.cards
    assert _honor(session, P1) == PERSONAL_HONOR


def test_naming_the_card_asks_for_the_adjustment_before_anything_moves():
    session = _proclaim_session({P2: 1})

    session.act(P2, PlayInterrupt("P2-honor0", "honor"))

    pending = session.game.pending
    assert isinstance(pending, ChooseOption)
    assert (pending.seat, pending.candidates) == (P2, ("Increase by 1", "Reduce by 1"))
    assert pending.prompt() == f"P1 gains {PERSONAL_HONOR} honor. Increase or reduce it by 1?"
    assert session.game.table.zones[ZoneKey(P2, ZoneRole.FATE_DISCARD)].cards == []


def test_backing_out_of_the_adjustment_reopens_the_offer():
    # Naming the card moved nothing, so the seat may change its mind up to the adjustment, and
    # only that step comes back: the interrupted action stays where it was.
    session = _proclaim_session({P2: 1})
    session.act(P2, PlayInterrupt("P2-honor0", "honor"))

    session.cancel(P2)

    assert session.game.pending is None and _asked(session) is P2
    hand = session.game.table.zones[ZoneKey(P2, ZoneRole.HAND)]
    assert "P2-honor0" in [card.id for card in hand.cards]
    assert PlayInterrupt("P2-honor0", "honor") in session.legal_actions(P2)
    assert _honor(session, P1) == 0
    assert session.game.action_record.modifications == []
    _discard_to_interrupt(session, P2, "P2-honor0", HONOR_DOWN)
    assert _honor(session, P1) == PERSONAL_HONOR - 1


def test_passing_leaves_the_gain_whole():
    session = _proclaim_session({P2: 1})

    session.act(P2, Pass())

    assert _honor(session, P1) == PERSONAL_HONOR
    assert session.game.pending is None


def test_a_seat_with_nothing_to_interrupt_with_is_not_asked():
    session = _proclaim_session({})

    assert session.game.pending is None
    assert _honor(session, P1) == PERSONAL_HONOR


def test_both_seats_may_interrupt_the_same_change_and_the_deltas_accumulate():
    session = _proclaim_session({P1: 1, P2: 1})
    assert _asked(session) is P1  # the active player is asked first

    _discard_to_interrupt(session, P1, "P1-honor0", HONOR_DOWN)
    assert _asked(session) is P2
    _discard_to_interrupt(session, P2, "P2-honor0", HONOR_DOWN)

    assert _honor(session, P1) == PERSONAL_HONOR - 2


def test_the_honor_interrupt_is_once_per_action_for_a_seat():
    session = _proclaim_session({P2: 2})

    _discard_to_interrupt(session, P2, "P2-honor0", HONOR_UP)

    assert session.game.pending is None
    assert _honor(session, P1) == PERSONAL_HONOR + 1


def test_the_interrupting_discard_is_announced_to_the_board(reacting):
    session = _proclaim_session({P2: 1}, watcher="discard_probe")
    seen: list[str] = []

    def record_seen(ctx) -> list:
        seen.append(ctx.event.card_id)
        return []

    reacting(CardDiscarded, "discard_probe", record_seen)

    _discard_to_interrupt(session, P2, "P2-honor0", HONOR_DOWN)

    assert seen == ["P2-honor0"]


def test_an_abilitys_gain_is_interruptible():
    table = dealt_table(hand=0)
    put_in_play(table, holding("P1-garden", printed_id="poorly_placed_garden"))
    _honor_card(table, "P2-honor0", P2)
    session = EngineSession.start(table, P1, seed=4, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("P1-garden"))

    assert _asked(session) is P2
    _discard_to_interrupt(session, P2, "P2-honor0", HONOR_UP)
    assert _honor(session, P1) == 3


@pytest.mark.parametrize(("mishime", "offered"), [(False, True), (True, False)])
def test_a_loss_a_card_prevents_is_not_offered_to_the_honor_interrupt(mishime, offered):
    """I Do Not Forget on your own Personality is a loss from your own card, which Mishime
    prevents."""
    table = TableState.empty_two_seat()
    _strategy(table, "forget", "i_do_not_forget", P1)
    put_in_play(table, personality("disgraced", personal_honor=2))
    if mishime:
        put_in_play(table, sensei(P1, printed_id="mishime_sensei"))
    _honor_card(table, "P2-honor0", P2)
    session = EngineSession.start(table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.game.table.cards_by_id["disgraced"].dishonor()

    session.act(P1, PlayStrategy("forget"))
    session.submit(P1, DecisionResponse(("disgraced",)))

    assert (PlayInterrupt("P2-honor0", "honor") in session.legal_actions(P2)) is offered


def test_neither_seat_can_back_out_while_the_interrupt_step_is_open():
    # The step is a round with no decision pending: there is nothing to cancel, and the action
    # held beneath it is not the interrupting seat's to unwind.
    session = _proclaim_session({P2: 1})

    assert not session.can_cancel(P1) and not session.can_cancel(P2)
    assert not session.abort(P1) and not session.abort(P2)


def test_the_honor_game_replays_to_the_same_board():
    session = _proclaim_session({P2: 1})
    _discard_to_interrupt(session, P2, "P2-honor0", HONOR_DOWN)

    rebuilt = replay(session.log)

    assert rebuilt.table.seats[P1].honor == _honor(session, P1)
    assert rebuilt.pending is None and not rebuilt.stack


def test_an_answer_naming_a_card_no_longer_in_hand_is_refused():
    session = _proclaim_session({P2: 1})
    hand = session.game.table.zones[ZoneKey(P2, ZoneRole.HAND)]
    hand.remove(hand.cards[0])

    with pytest.raises(ValueError, match="not legal"):
        _discard_to_interrupt(session, P2, "P2-honor0", HONOR_DOWN)


# --- the Courage Interrupt, against a Fear in the Combat Segment ---

ATTACKER, DEFENDER = P1, P2


def _fear_announced(
    courage_cards: dict[PlayerId, int],
    *,
    strategies: tuple[tuple[str, str, PlayerId], ...] = (),
    probe: str = "fear_probe",
    watcher: str | None = None,
) -> EngineSession:
    """A session in which the Attacker has just aimed Fear ``FEAR`` at the Defender's 2F guard in
    the Combat Segment. ``strategies`` are ``(card_id, printed_id, owner)`` triples, with the
    card's printed text as an optional fourth element."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=ATTACKER, index=0)
    province_card(state, "def-prov0", seat=DEFENDER, index=0)
    if watcher is not None:
        put_in_play(state, holding("atk-watcher", printed_id=watcher))
    put_in_play(state, personality("raider", owner=ATTACKER, printed_id=probe, force=3))
    put_in_play(state, personality("guard", owner=DEFENDER, force=2))
    for seat, count in courage_cards.items():
        for index in range(count):
            _courage_card(state, f"{seat.name}-courage{index}", seat)
    for card_id, printed_id, owner, *text in strategies:
        _strategy(state, card_id, printed_id, owner, text=text[0] if text else "")
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(ATTACKER, DeclareAttack())
    session.submit(ATTACKER, DecisionResponse(("raider@0",)))
    session.submit(DEFENDER, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    assert isinstance(choice, ChooseBattlefield)
    session.submit(choice.seat, DecisionResponse(("0",)))
    attack = session.game.attack
    assert attack is not None
    while attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    session.act(DEFENDER, Pass())  # the segment opens on the Defender
    session.act(ATTACKER, ActivateAbility("raider"))
    session.submit(ATTACKER, DecisionResponse(("guard",)))
    return session


def _guard_bowed(session: EngineSession) -> bool:
    return session.game.table.cards_by_id["guard"].bowed


def test_a_strategy_offers_its_own_interrupt_and_the_one_its_keyword_confers():
    session = _fear_announced({DEFENDER: 1})
    _strategy(session.game.table, "okura", "okura_is_released", DEFENDER, keywords=("Courage",))

    offered = session.legal_actions(DEFENDER)
    assert PlayInterrupt("okura") in offered
    assert PlayInterrupt("okura", "courage") in offered

    _discard_to_interrupt(session, DEFENDER, "okura", COURAGE_DOWN)

    assert not _guard_bowed(session)
    discard = session.game.table.zones[ZoneKey(DEFENDER, ZoneRole.FATE_DISCARD)]
    assert [card.id for card in discard.cards] == ["okura"]


def test_discarding_a_strategy_for_courage_does_not_play_it_or_charge_its_gold():
    session = _fear_announced({DEFENDER: 1})
    _strategy(
        session.game.table,
        "okura",
        "okura_is_released",
        DEFENDER,
        gold_cost=9,
        keywords=("Courage",),
    )
    gold = session.game.gold[DEFENDER]

    assert PlayInterrupt("okura") not in session.legal_actions(DEFENDER)
    _discard_to_interrupt(session, DEFENDER, "okura", COURAGE_DOWN)

    assert session.game.gold[DEFENDER] == gold
    assert not _guard_bowed(session)


@pytest.mark.parametrize(
    ("effect", "adjusted"),
    [
        (Fear(FEAR, "guard", P1), Fear(FEAR - 2, "guard", P1)),
        (GainHonor(P1, 3), GainHonor(P1, 3, adjustment=-2)),
    ],
    ids=["fear", "honor"],
)
def test_an_adjustment_applies_to_the_effect_it_is_bound_to(effect, adjusted):
    game = two_seat_game()

    AdjustPending(effect, -2).perform(game)

    assert as_modified(game, effect) == adjusted
    assert as_modified(game, GainHonor(P2, 3)) == GainHonor(P2, 3)


def test_the_defender_is_offered_the_courage_interrupt_and_a_reduction_saves_the_target():
    session = _fear_announced({DEFENDER: 1})
    assert _asked(session) is DEFENDER

    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)

    assert not _guard_bowed(session)
    assert session.game.pending is None


def test_a_keyword_interrupt_is_the_rulebooks_and_escapes_a_negation_naming_its_card():
    session = _fear_announced({DEFENDER: 1})
    session.game.ongoing.append(Negation("ring", END_OF_TURN, source_title="Courage Fate"))

    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)

    assert not _guard_bowed(session)
    discard = session.game.table.zones[ZoneKey(DEFENDER, ZoneRole.FATE_DISCARD)].cards
    assert [card.id for card in discard] == ["P2-courage0"]


def test_a_negated_courage_discard_keeps_the_card_and_adjusts_nothing():
    # CR, Independence of Effects: "effects linked by the word "to" mean that the second effect
    # depends on the first effect actually happening".
    session = _fear_announced({DEFENDER: 1})
    session.game.ongoing.append(Negation("ring", END_OF_TURN, effect_kind=Discard))

    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)
    session.act(DEFENDER, Pass())

    hand = session.game.table.zones[ZoneKey(DEFENDER, ZoneRole.HAND)].cards
    assert "P2-courage0" in [card.id for card in hand]
    assert _guard_bowed(session)


def test_a_negation_of_the_adjustment_still_discards_the_courage_card():
    session = _fear_announced({DEFENDER: 1})
    session.game.ongoing.append(Negation("ring", END_OF_TURN, effect_kind=AdjustPending))

    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)

    discard = session.game.table.zones[ZoneKey(DEFENDER, ZoneRole.FATE_DISCARD)].cards
    assert [card.id for card in discard] == ["P2-courage0"]
    assert _guard_bowed(session)


def test_passing_lets_the_fear_resolve_at_full_strength():
    session = _fear_announced({DEFENDER: 1})

    session.act(DEFENDER, Pass())

    assert _guard_bowed(session)


def test_a_seat_that_interrupted_with_courage_is_asked_again_until_it_passes():
    session = _fear_announced({DEFENDER: 2})

    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)
    assert _asked(session) is DEFENDER
    _discard_to_interrupt(session, DEFENDER, "P2-courage1", COURAGE_UP)

    assert session.game.pending is None  # no Courage card left to offer
    assert _guard_bowed(session)  # -2 then +2 leaves Fear 2 against a 2F guard


def test_the_attacker_is_asked_first_and_may_raise_its_own_fear():
    session = _fear_announced({ATTACKER: 1, DEFENDER: 1})
    assert _asked(session) is ATTACKER

    _discard_to_interrupt(session, ATTACKER, "P1-courage0", COURAGE_UP)
    assert _asked(session) is DEFENDER
    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)

    assert _guard_bowed(session)  # 2 + 2 - 2 = 2 reaches the 2F guard


def test_a_step_with_a_pending_adjustment_replays_to_the_same_board():
    # The first Courage discard is bound to the Fear and not yet applied when the window reopens
    # for the second, so the modification itself has to survive a replay.
    session = _fear_announced({DEFENDER: 2})
    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)
    assert _asked(session) is DEFENDER
    assert session.game.action_record.modifications

    assert replay(session.log) == session.game


def test_the_courage_game_replays_to_the_same_board():
    session = _fear_announced({DEFENDER: 1})
    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)

    rebuilt = replay(session.log)

    assert rebuilt.table.cards_by_id["guard"].bowed == _guard_bowed(session)
    assert rebuilt.pending is None and not rebuilt.stack


OKURA = ("okura", "okura_is_released", DEFENDER)
NEGATOR = ("negator", "negate_fear_probe", DEFENDER)


def test_a_negated_effect_resolves_as_nothing_and_the_action_goes_on():
    session = _fear_announced({}, strategies=(NEGATOR,), probe="fear_then_honor_probe")

    session.act(DEFENDER, PlayInterrupt("negator"))

    assert not _guard_bowed(session)
    assert session.game.pending is None
    assert _event_names(session) == ["HonorChanged"]


def test_an_interrupt_strategy_under_a_negation_is_played_but_changes_nothing():
    session = _fear_announced({}, strategies=(NEGATOR,), probe="fear_then_honor_probe")
    negation = Negation("ring", Moment(Phase.BATTLE, Boundary.END), source_kind=ActionPrint)
    resolve_effects(session.game, [GrantNegation(negation)])

    session.act(DEFENDER, PlayInterrupt("negator"))

    assert _guard_bowed(session)
    discard = session.game.table.zones[ZoneKey(DEFENDER, ZoneRole.FATE_DISCARD)].cards
    assert [card.id for card in discard] == ["negator"]


def test_a_negated_attack_leaves_its_outcome_unreached():
    # The Fear's Bow arrives as the attack's follow-on effect, so negating the Fear negates the
    # comparison and no Bow is ever raised for anyone to answer.
    session = _fear_announced({ATTACKER: 1, DEFENDER: 1}, strategies=(NEGATOR,))
    session.act(ATTACKER, Pass())

    session.act(DEFENDER, PlayInterrupt("negator"))

    assert not _guard_bowed(session)
    assert session.game.pending is None
    assert "HonorChanged" not in _event_names(session)


def _event_names(session: EngineSession) -> list[str]:
    return [type(event).__name__ for event in _done(session)]


def _done(session: EngineSession) -> tuple[Bowed | CardDiscarded | Destroyed | HonorChanged, ...]:
    return answered_action(session.game).did(Bowed | CardDiscarded | Destroyed | HonorChanged)


def test_a_rulebook_discard_rejoins_the_cascade_where_the_fear_stood():
    session = _fear_announced({DEFENDER: 1}, probe="fear_then_honor_probe")

    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_UP)

    assert _guard_bowed(session)
    assert _event_names(session) == ["Bowed", "HonorChanged"]


def test_a_played_interrupt_rejoins_the_cascade_where_the_fear_stood(reacting):
    session = _fear_announced(
        {}, strategies=(OKURA,), probe="fear_then_honor_probe", watcher="destroyed_probe"
    )
    honor_seen: list[int] = []

    def record_honor_seen(ctx) -> list:
        honor_seen.append(_honor(session, ATTACKER))
        return []

    reacting(Destroyed, "destroyed_probe", record_honor_seen)

    session.act(DEFENDER, PlayInterrupt("okura"))

    # The replacement resolves where the Fear stood, and a reaction to what it did resolves before
    # the ability's next effect (CR 20F, Timing). Okura's own discard happened inside the step and
    # is not among the action's events.
    assert _event_names(session) == ["Bowed", "Destroyed", "HonorChanged"]
    assert honor_seen == [0]


def test_a_played_interrupts_own_effects_resolve_inside_the_step_and_are_not_the_actions():
    session = _fear_announced(
        {}, strategies=(("probe", "interrupt_probe", DEFENDER),), probe="fear_then_honor_probe"
    )

    session.act(DEFENDER, PlayInterrupt("probe"))

    # The Strategy's own gain and its discard happened inside the step, before the action resolved
    # its gain, and only the action's own gain is on its record.
    assert _honor(session, DEFENDER) == 1 and _honor(session, ATTACKER) == 1
    discard = session.game.table.zones[ZoneKey(DEFENDER, ZoneRole.FATE_DISCARD)].cards
    assert [card.id for card in discard] == ["probe"]
    assert [(type(event).__name__, getattr(event, "seat", None)) for event in _done(session)] == [
        ("Bowed", None),
        ("HonorChanged", ATTACKER),
    ]


def test_an_interrupt_is_announced_under_its_own_action_and_not_the_one_it_answers():
    session = _fear_announced(
        {}, strategies=(("probe", "interrupt_probe", DEFENDER),), probe="fear_then_honor_probe"
    )

    session.act(DEFENDER, PlayInterrupt("probe"))

    (interrupt,) = taken_under_the_action(session.game)
    assert interrupt.did(ActionAnnounced) == (ActionAnnounced(DEFENDER, "probe"),)
    assert answered_action(session.game).did(ActionAnnounced) == (
        ActionAnnounced(ATTACKER, "raider"),
    )


def test_an_equip_holds_its_attach_beneath_the_interrupt_step_and_may_be_negated():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("hero"))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, attachment("katana")))
    _strategy(state, "P2-probe", "attach_negating_probe", P2)
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    game = session.game

    session.act(P1, Equip("katana"))
    session.submit(P1, DecisionResponse(("hero",)))

    assert session.legal_actions(P2) == [Pass(), PlayInterrupt("P2-probe")]
    assert not game.table.units
    assert game.announced_cards == {"katana"}

    session.act(P2, PlayInterrupt("P2-probe"))

    assert not game.table.units
    discard = game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
    assert [card.id for card in discard] == ["katana"]


def test_an_equip_attaches_once_the_interrupt_step_is_declined():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("hero"))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, attachment("katana")))
    _strategy(state, "P2-probe", "attach_negating_probe", P2)
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    game = session.game
    session.act(P1, Equip("katana"))
    session.submit(P1, DecisionResponse(("hero",)))

    session.act(P2, Pass())

    assert game.table.units == {"katana": "hero"}
    assert not game.announced_cards
    assert not game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards


# --- when the step does not open ---


def _inside_an_action() -> GameState:
    game = two_seat_game()
    _honor_card(game.table, "P2-honor0", P2)
    game.action_record = begin_action(game, DeclareAttack(), P1)
    return game


def test_every_effect_inside_an_action_opens_the_step_when_a_card_answers_it():
    """The datasheet's Interrupt answers any of the action's effects, so a Strategy answering Bow
    is offered while a Bow waits, and the Bow resolves once the seat declines."""
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))
    _strategy(game.table, "P2-probe", "bow_interrupt_probe", P2)

    resolve_action_effects(game, [Bow(farm.id)])

    assert _asked_seat(game) is P2
    assert legality.legal_actions(game, P2) == [Pass(), PlayInterrupt("P2-probe")]
    assert not farm.bowed

    action_sequence.perform(game, Pass())
    assert game.pending is None
    assert farm.bowed


def test_an_effect_nothing_answers_passes_through_the_step_untouched():
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))

    resolve_effects(game, [Bow(farm.id)])

    assert game.pending is None
    assert farm.bowed


def test_a_seat_that_passed_is_asked_again_once_another_seat_interrupts():
    # The step is an action round (CR, Interrupt Actions), so a pass holds only until someone
    # acts: P1 passed on the gain, P2 reduced it, and P1 may now answer the reduced gain.
    game = _inside_an_action()
    _honor_card(game.table, "P1-honor0", P1)

    resolve_action_effects(game, [GainHonor(P1, 2)])
    assert _asked_seat(game) is P1
    action_sequence.perform(game, Pass())
    assert _asked_seat(game) is P2
    _discard_to_interrupt_in(game, "P2-honor0", HONOR_DOWN)

    assert _asked_seat(game) is P1
    _discard_to_interrupt_in(game, "P1-honor0", HONOR_UP)

    assert game.pending is None
    assert game.table.seats[P1].honor == 2


def _asked_seat(game: GameState) -> PlayerId:
    assert game.round.kind is RoundKind.INTERRUPT
    return game.round.priority


def test_a_change_that_is_not_the_actions_own_asks_nobody():
    game = _inside_an_action()

    resolve_effects(game, [GainHonor(P1, 2)])

    assert game.pending is None
    assert game.table.seats[P1].honor == 2


def test_a_change_during_a_response_step_asks_nobody():
    game = _inside_an_action()
    game.round = ActionRound(timings=RESPONSE_TIMINGS, priority=P1, kind=RoundKind.RESPONSE)

    resolve_action_effects(game, [GainHonor(P1, 2)])

    assert game.pending is None


def test_a_traits_effect_during_an_action_asks_nobody(reacting):
    # The action straightens the card; "after this card straightens, gain 2 Honor" is the trait's
    # gain, not the action's, so the Honor Interrupt is not offered against it.
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-h", printed_id="trait_gain_probe"))
    farm.bow()
    reacting(Straightened, "trait_gain_probe", lambda ctx: [GainHonor(P1, 2)])

    resolve_action_effects(game, [Straighten(farm.id)])

    assert game.pending is None
    assert game.table.seats[P1].honor == 2


def test_a_cost_is_not_open_to_the_interrupt_step_but_the_effect_is():
    # A cost is paid in step B and the action's effects resolve in step E (CR, Action Sequence),
    # and the Honor Interrupt answers "the action's" gains and losses (ShE datasheet).
    game = _inside_an_action()
    source = put_in_play(game, holding("P1-h", printed_id="honor_cost_probe"))
    ability = ability_for(game, source)
    assert ability is not None

    defer_ability(game, source, ability, plays_card=False)
    assert game.pending is None
    assert game.table.seats[P1].honor == -1

    sequence.run_stack(game)
    assert _asked_seat(game) is P2


def test_a_delayed_change_at_the_end_of_the_turn_asks_nobody():
    game = GameState.start(dealt_table(hand=0), P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _honor_card(game.table, "P2-honor0", P2)
    game.action_record.action = DeclareAttack()
    game.delayed.append((END_OF_TURN, GainHonor(P1, -2)))

    for _ in range(3):
        sequence.advance(game)

    assert game.pending is None
    assert game.table.seats[P1].honor == -2


def test_a_seat_may_take_the_honor_interrupt_once_per_action():
    game = _inside_an_action()
    _honor_card(game.table, "P2-honor1", P2)

    resolve_action_effects(game, [GainHonor(P1, 2), GainHonor(P1, 2)])
    _discard_to_interrupt_in(game, "P2-honor0", HONOR_DOWN)

    assert game.pending is None
    assert game.table.seats[P1].honor == 1 + 2


def test_the_offer_names_the_card_and_the_player_as_the_seat_reads_them():
    # The log describes an effect by id, which is what a replay needs and not what a player is
    # asked about: the offer and the adjustment question both name the board as the seat sees it.
    game = two_seat_game()
    game.table.seats[P1].name = "Ada"
    target = put_in_play(game, personality("P2-d3", owner=P2, name="Shiba Guard", force=2))

    assert GainHonor(P1, 2).narrate(game) == "Ada gains 2 honor"
    assert Fear(2, target.id, P1).narrate(game) == "Fear 2 on Shiba Guard"
    assert Fear(2, target.id, P1).describe() == "fear 2 on P2-d3"


def test_a_change_of_zero_asks_nobody():
    game = _inside_an_action()

    resolve_action_effects(game, [GainHonor(P1, 0)])

    assert game.pending is None


def test_interrupts_from_both_seats_net_against_the_change_and_never_reverse_it():
    game = _inside_an_action()
    _honor_card(game.table, "P1-honor0", P1)

    resolve_action_effects(game, [GainHonor(P1, 1)])
    _discard_to_interrupt_in(game, "P1-honor0", HONOR_DOWN)
    _discard_to_interrupt_in(game, "P2-honor0", HONOR_UP)

    assert game.pending is None
    assert game.table.seats[P1].honor == 1  # -1 then +1 net to nothing, not a gain turned loss


# --- a targeted Interrupt that substitutes the action's target ---


def _substitution_game(*, stand_in_bowed: bool = False, probe_cost: int = 0) -> GameState:
    """P2's ability is about to resolve against P1's victim, with P1 holding the substitute probe
    and a second Personality to point the action at. A probe costing Gold comes with a Holding to
    pay for it."""
    game = two_seat_game()
    if probe_cost:
        put_in_play(game, holding("P1-mine", owner=P1, gold_production=probe_cost))
    source = put_in_play(game, holding("P2-src", owner=P2, printed_id="bow_then_destroy_probe"))
    put_in_play(game, personality("P1-victim"))
    stand_in = put_in_play(game, personality("P1-stand-in"))
    if stand_in_bowed:
        stand_in.bow()
    _strategy(game.table, "P1-sub", "substitute_probe", P1, gold_cost=probe_cost)
    game.action_record = begin_action(game, ActivateAbility(source.id), P2)
    return game


TARGETING = ResolveAbility("P2-src", (("P1-victim",),))


def _on_the_table(game: GameState) -> set[str]:
    return {card.id for card in game.table.battlefield.cards}


def test_a_negation_of_the_actions_effects_leaves_what_it_targeted():
    game = _substitution_game()
    game.ongoing.append(Negation("ring", END_OF_TURN, source_kind=HoldingPrint))
    game.action_record.interrupts_offered = True

    resolve_action_effects(
        game,
        [TARGETING.built(game, answered_action(game))],
        provenance=action_provenance(game, "P2-src"),
    )

    assert action_targets(answered_action(game)) == ("P1-victim",)
    assert not game.table.cards_by_id["P1-victim"].bowed
    assert "P1-victim" in _on_the_table(game)


def test_the_actions_targeting_is_held_at_the_step_ahead_of_what_it_does():
    game = _substitution_game()

    resolve_action_effects(game, [TARGETING])

    assert _asked_seat(game) is P1
    assert legality.legal_actions(game, P1) == [Pass(), PlayInterrupt("P1-sub")]
    assert [effect.describe() for effect in interrupts.foreseen_now(game)] == [
        "P2-src targets P1-victim",
        "bow P1-victim",
        "destroy P1-victim",
    ]
    assert not game.table.cards_by_id["P1-victim"].bowed
    assert action_targets(answered_action(game)) == ()


def test_a_targeting_of_two_cards_offers_no_substitute_and_resolves_against_both():
    game = _substitution_game()
    both = ResolveAbility("P2-src", (("P1-victim", "P1-stand-in"),))
    put_in_play(game, personality("P1-third"))

    assert interrupts.legal_substitutes(game, both, ["P1-third"]) == ()
    resolve_action_effects(game, [both])

    assert game.pending is None
    assert _on_the_table(game) & {"P1-victim", "P1-stand-in"} == set()
    assert action_targets(answered_action(game)) == ("P1-victim", "P1-stand-in")


def test_an_ability_targeting_two_cards_holds_one_targeting_naming_both_at_the_step():
    game = _substitution_game()
    _strategy(game.table, "P1-bow", "bow_interrupt_probe", P1)
    request = ChooseAbilityTarget(P2, ("P1-victim", "P1-stand-in"), "P2-src")

    apply_ability_target(game, request, DecisionResponse(("P1-victim", "P1-stand-in")))
    sequence.run_stack(game)

    assert interrupts.foreseen_now(game)[0].describe() == "P2-src targets P1-victim, P1-stand-in"
    assert interrupts.held_action_targets(game) == ("P1-victim", "P1-stand-in")
    assert action_targets(answered_action(game)) == ()


def test_a_targeting_waiting_at_the_step_counts_among_the_held_actions_targets():
    game = _substitution_game()

    resolve_action_effects(game, [TARGETING])

    assert action_targets(answered_action(game)) == ()
    assert interrupts.held_action_targets(game) == ("P1-victim",)


def test_an_ability_that_takes_no_target_targets_nothing_at_the_step_or_once_resolved():
    # CR X.2: the word "target" must appear for the procedure to be considered targeting.
    game = _substitution_game()
    targeted = ability_for(game, game.table.cards_by_id["P2-src"])
    put_in_play(game, holding("P2-all", owner=P2, printed_id="takes_no_target_probe"))
    _strategy(game.table, "P1-bow", "bow_interrupt_probe", P1)
    game.action_record.action = ActivateAbility("P2-all")

    with probe_ability("takes_no_target_probe", replace(targeted, hits_every_target=True)):
        ApplyAbilityEffects("P2-all", ("P1-victim",)).resume(game)

        assert [effect.describe() for effect in interrupts.foreseen_now(game)] == [
            "bow P1-victim",
            "destroy P1-victim",
        ]
        assert legality.legal_actions(game, P1) == [Pass(), PlayInterrupt("P1-bow")]
        assert interrupts.held_action_targets(game) == ()
        action_sequence.perform(game, Pass())

    assert "P1-victim" not in _on_the_table(game)
    assert action_targets(answered_action(game)) == ()


def test_an_interrupts_own_target_is_not_among_the_targets_of_the_action_it_answers():
    game = _substitution_game()
    _strategy(game.table, "P1-bow", "bow_another_probe", P1)
    resolve_action_effects(game, [TARGETING])

    action_sequence.perform(game, PlayInterrupt("P1-bow"))
    action_sequence.submit(game, DecisionResponse(("P1-stand-in",)))
    sequence.run_stack(game)

    assert game.table.cards_by_id["P1-stand-in"].bowed
    assert action_targets(answered_action(game)) == ("P1-victim",)


def test_the_held_actions_designators_outlast_an_interrupt_announced_against_it():
    game = _substitution_game()
    resolve_action_effects(game, [TARGETING])

    game.action_record.action = PlayInterrupt("P1-sub")

    assert interrupts.held_action_timings(game) == (ActionTiming.OPEN,)


def test_naming_a_targeted_interrupt_asks_for_its_target_before_anything_moves():
    game = _substitution_game()
    resolve_action_effects(game, [TARGETING])

    action_sequence.perform(game, PlayInterrupt("P1-sub"))

    request = game.pending
    assert isinstance(request, ChooseInterruptTarget)
    assert request.seat is P1 and request.candidates == ("P1-stand-in",)
    assert request.card_id == "P1-sub"
    assert not game.table.cards_by_id["P1-victim"].bowed
    assert "P1-sub" in {card.id for card in game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards}


def test_substituting_the_target_resolves_the_whole_ability_against_the_stand_in():
    game = _substitution_game()
    resolve_action_effects(game, [TARGETING])

    action_sequence.perform(game, PlayInterrupt("P1-sub"))
    action_sequence.submit(game, DecisionResponse(("P1-stand-in",)))
    sequence.run_stack(game)

    assert game.pending is None
    assert "P1-victim" in _on_the_table(game) and not game.table.cards_by_id["P1-victim"].bowed
    assert "P1-stand-in" not in _on_the_table(game)
    assert action_targets(answered_action(game)) == ("P1-stand-in",)


def test_a_stand_in_the_action_could_not_target_is_not_offered():
    # "If legal": a bowed Personality is no target for an ability naming an unbowed one, and with
    # no legal stand-in the Interrupt itself is not offered.
    game = _substitution_game(stand_in_bowed=True)

    resolve_action_effects(game, [TARGETING])
    sequence.run_stack(game)

    assert game.pending is None
    assert "P1-victim" not in _on_the_table(game)


def _substitution_session(*, probe_cost: int = 0) -> EngineSession:
    """P2 has announced the probe against P1's victim through a session, so the tape holds the
    action a cancel unwinds to."""
    table = _substitution_game(probe_cost=probe_cost).table
    session = EngineSession.start(table, P2, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P2, ActivateAbility("P2-src"))
    session.submit(P2, DecisionResponse(("P1-victim",)))
    assert _asked(session) is P1
    return session


def test_backing_out_of_the_target_question_unwinds_the_interrupt():
    session = _substitution_session()
    session.act(P1, PlayInterrupt("P1-sub"))
    assert isinstance(session.game.pending, ChooseInterruptTarget)

    assert session.can_cancel(P1)
    session.cancel(P1)

    assert session.game.pending is None and _asked(session) is P1
    assert PlayInterrupt("P1-sub") in session.legal_actions(P1)


def test_backing_out_of_the_interrupts_payment_unwinds_the_interrupt():
    # The Interrupt is an action of its own on the tape, so a cancel at its payment takes back
    # the Interrupt and leaves P2's action standing beneath the step.
    session = _substitution_session(probe_cost=1)
    session.act(P1, PlayInterrupt("P1-sub"))
    session.submit(P1, DecisionResponse(("P1-stand-in",)))
    assert isinstance(session.game.pending, ChoosePayment)

    assert session.can_cancel(P1)
    session.cancel(P1)

    assert session.game.pending is None and _asked(session) is P1
    assert session.game.action_record.action == ActivateAbility("P2-src")
    assert PlayInterrupt("P1-sub") in session.legal_actions(P1)


def test_the_substitution_replays_to_the_same_board():
    session = _substitution_session()
    session.act(P1, PlayInterrupt("P1-sub"))
    session.submit(P1, DecisionResponse(("P1-stand-in",)))
    assert session.game.pending is None

    rebuilt = replay(session.log)

    assert rebuilt == session.game
    assert "P1-victim" in _on_the_table(rebuilt)
    assert "P1-stand-in" not in _on_the_table(rebuilt)


def test_an_answer_naming_a_stand_in_no_longer_legal_is_refused():
    game = _substitution_game()
    resolve_action_effects(game, [TARGETING])
    action_sequence.perform(game, PlayInterrupt("P1-sub"))
    game.table.cards_by_id["P1-stand-in"].bow()

    with pytest.raises(RuntimeError, match="no longer"):
        action_sequence.submit(game, DecisionResponse(("P1-stand-in",)))


# --- the window opens once, before anything resolves ---


def test_the_step_opens_before_the_first_effect_and_offers_the_whole_action():
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))
    _strategy(game.table, "P2-probe", "bow_interrupt_probe", P2)

    resolve_action_effects(game, [GainHonor(P1, 2), Bow(farm.id)])

    assert _asked_seat(game) is P2
    assert legality.legal_actions(game, P2) == [
        Pass(),
        PlayInterrupt("P2-honor0", "honor"),
        PlayInterrupt("P2-probe"),
    ]
    assert game.table.seats[P1].honor == 0 and not farm.bowed


def test_a_seat_that_passes_at_the_step_is_not_asked_again_as_the_effects_resolve():
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))
    _strategy(game.table, "P2-probe", "bow_interrupt_probe", P2)
    resolve_action_effects(game, [GainHonor(P1, 2), Bow(farm.id)])

    action_sequence.perform(game, Pass())

    assert game.pending is None
    assert game.table.seats[P1].honor == 2 and farm.bowed


def test_a_modification_binds_to_the_effect_named_and_not_the_next_of_its_kind():
    game = _inside_an_action()
    _honor_card(game.table, "P2-honor1", P2)

    resolve_action_effects(game, [GainHonor(P1, 2), GainHonor(P1, 3)])
    action_sequence.perform(game, PlayInterrupt("P2-honor0", "honor"))
    which = game.pending
    assert isinstance(which, ChooseInterruptEffect)
    assert which.candidates == ("P1 gains 2 honor", "P1 gains 3 honor")
    action_sequence.submit(game, DecisionResponse(("P1 gains 3 honor",)))
    action_sequence.submit(game, DecisionResponse(("Reduce by 1",)))

    assert game.pending is None
    assert game.table.seats[P1].honor == 2 + 2


def test_backing_out_of_which_effect_unwinds_the_interrupt():
    game = two_seat_game()
    put_in_play(game, holding("P1-h", printed_id="two_gains_probe"))
    _honor_card(game.table, "P2-honor0", P2)
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P1, ActivateAbility("P1-h"))
    session.act(P2, PlayInterrupt("P2-honor0", "honor"))
    assert isinstance(session.game.pending, ChooseInterruptEffect)

    assert session.can_cancel(P2)
    session.cancel(P2)

    assert session.game.pending is None and _asked(session) is P2


def test_the_forecast_reads_through_an_attacks_outcome():
    game = _inside_an_action()
    guard = put_in_play(game, personality("P1-guard", force=2))
    farm = put_in_play(game, holding("P1-farm"))

    foreseen = interrupts.forecast(game, (Fear(FEAR, guard.id, P2), Bow(farm.id), GainHonor(P1, 0)))

    assert foreseen == (Fear(FEAR, guard.id, P2), Bow(guard.id), Bow(farm.id))


def test_the_forecast_leaves_out_bookkeeping_on_a_record():
    # The step asks each effect whether it is interruptible at all, so an effect that only rewrites
    # an ongoing record is asked and dropped rather than offered.
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))

    foreseen = interrupts.forecast(game, (RevokeGrants(farm.id), Bow(farm.id)))

    assert foreseen == (Bow(farm.id),)


def test_the_forecast_shows_no_outcome_for_an_attack_that_cannot_reach():
    game = _inside_an_action()
    guard = put_in_play(game, personality("P1-guard", force=5))

    assert interrupts.forecast(game, (Fear(FEAR, guard.id, P2),)) == (Fear(FEAR, guard.id, P2),)


def test_an_interrupt_bound_to_an_effect_the_action_never_produces_is_spent_with_the_action():
    # P2 answers the Bow behind the Fear, then makes the Fear miss with Courage: the Bow never
    # comes up, and the modification does not outlive the action to answer a later Bow.
    session = _fear_announced(
        {DEFENDER: 1}, strategies=(("probe", "bow_negating_probe", DEFENDER),)
    )
    session.act(DEFENDER, PlayInterrupt("probe"))
    assert session.game.action_record.modifications
    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)

    assert session.game.pending is None
    assert not _guard_bowed(session)
    assert session.game.action_record.modifications == []


def test_an_abilitys_effects_are_built_once_so_a_modification_finds_what_it_answered():
    # The probe's second gain reads the board. Built at resolution it would read the first gain
    # and become 5, and the Honor discard bound to "gain 1" would find only the first.
    game = two_seat_game()
    put_in_play(game, holding("P1-h", printed_id="board_reading_probe"))
    _honor_card(game.table, "P2-honor0", P2)
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P1, ActivateAbility("P1-h"))
    session.submit(P1, DecisionResponse(("P1-h",)))
    assert _asked(session) is P2

    _discard_to_interrupt(session, P2, "P2-honor0", HONOR_DOWN)

    assert session.game.pending is None
    assert session.game.table.seats[P1].honor == 1


def test_an_answer_naming_an_effect_the_forecast_no_longer_holds_is_refused():
    game = _inside_an_action()
    _honor_card(game.table, "P2-honor1", P2)
    resolve_action_effects(game, [GainHonor(P1, 2), GainHonor(P1, 3)])
    action_sequence.perform(game, PlayInterrupt("P2-honor0", "honor"))
    request = game.pending
    assert isinstance(request, ChooseInterruptEffect)

    with pytest.raises(RuntimeError, match="no longer among"):
        interrupts.apply_interrupt_effect(game, request, DecisionResponse(("P1 gains 9 honor",)))


def test_a_card_interrupt_answers_the_effect_as_earlier_interrupts_left_it():
    # Courage takes the Fear to 0 before Okura is played on it, so Okura's destroy rides a Fear
    # that no longer reaches the 2F guard, and the guard stands.
    session = _fear_announced({DEFENDER: 1}, strategies=(OKURA,))
    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)
    assert _asked(session) is DEFENDER

    session.act(DEFENDER, PlayInterrupt("okura"))

    assert session.game.pending is None
    assert not _guard_bowed(session)
    assert "guard" in {card.id for card in session.game.table.battlefield.cards}


# --- the step is a round ---


def test_an_unstoppable_action_entitles_no_other_seat_to_interrupt():
    game = two_seat_game()
    put_in_play(game, holding("P1-h", printed_id="unstoppable_probe"))
    _honor_card(game.table, "P2-honor0", P2)
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("P1-h"))

    assert session.game.round.kind is not RoundKind.INTERRUPT
    assert session.game.table.seats[P1].honor == 2


def test_an_unstoppable_action_still_opens_the_step_for_its_own_seat():
    game = two_seat_game()
    put_in_play(game, holding("P1-h", printed_id="unstoppable_probe"))
    _honor_card(game.table, "P1-honor0", P1)
    _honor_card(game.table, "P2-honor0", P2)
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("P1-h"))

    assert _asked(session) is P1
    assert session.legal_actions(P2) == []
    _discard_to_interrupt(session, P1, "P1-honor0", HONOR_UP)
    assert session.game.table.seats[P1].honor == 3


def test_an_interrupt_answering_every_effect_binds_to_all_of_them():
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))
    _strategy(game.table, "P2-negate", "negate_action_probe", P2)
    resolve_action_effects(game, [GainHonor(P1, 2), Bow(farm.id)])

    action_sequence.perform(game, PlayInterrupt("P2-negate"))
    sequence.run_stack(game)

    assert game.pending is None and game.round.kind is not RoundKind.INTERRUPT
    assert game.table.seats[P1].honor == 0 and not farm.bowed


def test_an_interrupt_on_an_event_in_a_province_is_offered_and_taken_from_there():
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))
    event = holding("P2-event", owner=P2, printed_id="province_event_probe")
    event.turn_face_up()
    province = ProvinceZone(owner=P2)
    province.add(register(game.table, event))
    game.table.zones[ZoneKey(P2, ZoneRole.PROVINCE, 0)] = province
    resolve_action_effects(game, [Bow(farm.id)])

    assert legality.legal_actions(game, P2) == [Pass(), PlayInterrupt("P2-event")]
    action_sequence.perform(game, PlayInterrupt("P2-event"))
    sequence.run_stack(game)

    assert game.table.seats[P2].honor == 1 and farm.bowed
    discard = game.table.zones[ZoneKey(P2, ZoneRole.DYNASTY_DISCARD)].cards
    assert "P2-event" in {card.id for card in discard}


def test_an_interrupts_discard_cost_is_paid_under_a_negation_of_that_discard():
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))
    event = holding("P2-event", owner=P2, printed_id="province_event_probe")
    event.turn_face_up()
    province = ProvinceZone(owner=P2)
    province.add(register(game.table, event))
    game.table.zones[ZoneKey(P2, ZoneRole.PROVINCE, 0)] = province
    game.ongoing.append(Negation("ring", END_OF_TURN, effect_kind=Discard, subject_id="P2-event"))
    resolve_action_effects(game, [Bow(farm.id)])

    action_sequence.perform(game, PlayInterrupt("P2-event"))
    sequence.run_stack(game)

    discard = game.table.zones[ZoneKey(P2, ZoneRole.DYNASTY_DISCARD)].cards
    assert "P2-event" in {card.id for card in discard}


def test_an_interrupts_cost_is_handed_its_own_action_answering_the_one_held():
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))
    put_in_play(game, holding("P2-probe", owner=P2, printed_id="cost_node_probe"))
    COST_NODES.clear()

    resolve_action_effects(game, [Bow(farm.id)])
    offered = list(COST_NODES)
    action_sequence.perform(game, PlayInterrupt("P2-probe"))
    sequence.run_stack(game)

    assert offered
    for node in COST_NODES:
        assert (node.action, node.seat) == (PlayInterrupt("P2-probe"), P2)
        assert node.answers.action == DeclareAttack()
    assert len(COST_NODES) > len(offered)


def test_the_step_is_a_round_over_the_round_the_action_was_taken_in():
    session = _proclaim_session({P2: 1})
    assert session.game.round.kind is RoundKind.INTERRUPT
    assert session.game.round.timings == INTERRUPT_TIMINGS
    assert len(session.game.round_stack) == 1

    session.act(P2, Pass())

    assert session.game.round.kind is not RoundKind.INTERRUPT
    assert session.game.round_stack == []


def test_an_interrupt_leaves_the_action_record_as_the_interrupted_action():
    session = _fear_announced({}, strategies=(OKURA,))

    session.act(DEFENDER, PlayInterrupt("okura"))

    assert session.game.action_record.action == ActivateAbility("raider")
    assert session.game.action_record.seat is ATTACKER


@choice_resolver("interrupt_probe_choice", prompt="Pick one")
def _resolve_interrupt_probe_choice(game, node, source_id, chosen, seat):
    return [GainHonor(seat, 1)]


def test_no_response_step_opens_inside_the_interrupt_step():
    # A Response answers a non-Interrupt action (ShE datasheet, Response), so an Interrupt taken
    # inside the step opens no Response Step of its own.
    session = _fear_announced({}, strategies=(OKURA,))
    assert session.game.round.kind is RoundKind.INTERRUPT

    assert sequence.open_response_window(session.game) is False
    assert session.game.round.kind is RoundKind.INTERRUPT


def test_the_step_closes_into_a_decision_the_held_action_asks():
    # The held action's own question comes after the step has closed: the round beneath it is
    # back in place, and the answer hands the opportunity on from that round.
    game = _inside_an_action()
    _honor_card(game.table, "P2-honor0", P2)
    resolve_action_effects(
        game,
        [GainHonor(P1, 1), Choose(P1, ("either", "or"), 1, 1, "interrupt_probe_choice", None)],
    )
    assert _asked_seat(game) is P2

    action_sequence.perform(game, Pass())

    assert game.round.kind is not RoundKind.INTERRUPT and game.round_stack == []
    assert isinstance(game.pending, ChooseCards)
    assert game.table.seats[P1].honor == 1
    action_sequence.submit(game, DecisionResponse(("either",)))
    assert game.pending is None and game.table.seats[P1].honor == 2


# --- the step under the rules of battle, and what a cancel unwinds ---


def test_a_question_the_action_asks_is_not_offered_at_the_step():
    # A choice is nothing to interrupt, and what its answer produces is not known until it is
    # answered, so an action that only asks opens no step at all.
    game = _inside_an_action()
    _strategy(game.table, "P2-neg", "negate_action_probe", P2)

    resolve_action_effects(
        game, [Choose(P1, ("either", "or"), 1, 1, "interrupt_probe_choice", None)]
    )

    assert game.round.kind is not RoundKind.INTERRUPT
    assert isinstance(game.pending, ChooseCards)


def test_a_seat_with_no_unit_at_the_battle_is_not_offered_a_rulebook_interrupt():
    # CR, Actions in Battle: the Rule of Presence applies to Interrupts. The Defender kept its
    # guard home, so it has no unit at the battlefield and the Honor discard is not offered.
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=ATTACKER, index=0)
    province_card(state, "def-prov0", seat=DEFENDER, index=0)
    put_in_play(state, personality("raider", owner=ATTACKER, printed_id="battle_gain_probe"))
    put_in_play(state, personality("guard", owner=DEFENDER, force=2))
    _honor_card(state, "P2-honor0", DEFENDER)
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(ATTACKER, DeclareAttack())
    session.submit(ATTACKER, DecisionResponse(("raider@0",)))
    session.submit(DEFENDER, DecisionResponse(()))
    choice = session.game.pending
    assert isinstance(choice, ChooseBattlefield)
    session.submit(choice.seat, DecisionResponse(("0",)))
    while session.game.attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    while session.game.round.priority is not ATTACKER:
        session.act(session.game.round.priority, Pass())

    session.act(ATTACKER, ActivateAbility("raider"))

    assert session.game.round.kind is not RoundKind.INTERRUPT
    assert session.game.table.seats[ATTACKER].honor == 1


def test_a_substituted_ability_resolves_with_the_values_the_step_forecast():
    # The stand-in is settled when Final Sacrifice's probe is taken, so the Honor discard bound to
    # "P2 gains 1" finds that gain even after another Interrupt has changed the board the ability
    # would otherwise have been rebuilt on.
    game = two_seat_game()
    put_in_play(game, holding("P2-src", owner=P2, printed_id="reads_honor_probe"))
    put_in_play(game, personality("P1-victim"))
    put_in_play(game, personality("P1-stand-in"))
    _strategy(game.table, "P1-sub", "substitute_probe", P1)
    _strategy(game.table, "P1-gift", "gift_probe", P1)
    _honor_card(game.table, "P1-honor0", P1)
    game.action_record.action = ActivateAbility("P2-src")
    game.action_record.seat = P2
    resolve_action_effects(
        game, [ResolveAbility("P2-src", (("P1-victim",),)).built(game, answered_action(game))]
    )
    action_sequence.perform(game, PlayInterrupt("P1-sub"))
    action_sequence.submit(game, DecisionResponse(("P1-stand-in",)))
    action_sequence.perform(game, PlayInterrupt("P1-honor0", "honor"))
    action_sequence.submit(game, DecisionResponse(("Reduce by 1",)))
    action_sequence.perform(game, PlayInterrupt("P1-gift"))

    assert game.round.kind is not RoundKind.INTERRUPT and game.pending is None
    assert game.table.seats[P2].honor == 1  # the gift's 1, then the gain of 1 reduced to 0


def test_cancelling_the_actions_own_question_unwinds_the_action_past_the_step():
    # The passes and Interrupts the step recorded are not the action that raised the question,
    # so a cancel walks back past them to the announcement, cost and gain included.
    state = TableState.empty_two_seat()
    put_in_play(state, holding("P1-src", printed_id="gain_then_choose_probe"))
    _honor_card(state, "P1-honor0", P1)
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P1, ActivateAbility("P1-src"))
    assert _asked(session) is P1
    session.act(P1, Pass())
    assert isinstance(session.game.pending, ChooseCards)
    assert session.game.table.seats[P1].honor == 1

    assert session.can_cancel(P1)
    session.cancel(P1)

    assert session.game.pending is None and session.game.action_record.action is None
    assert session.game.round.kind is not RoundKind.INTERRUPT
    assert session.game.table.seats[P1].honor == 0
    assert ActivateAbility("P1-src") in session.legal_actions(P1)


def test_cancelling_the_actions_own_question_is_refused_once_another_seat_interrupted():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("P1-src", printed_id="gain_then_choose_probe"))
    _honor_card(state, "P2-honor0", P2)
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P1, ActivateAbility("P1-src"))
    _discard_to_interrupt(session, P2, "P2-honor0", HONOR_DOWN)
    assert isinstance(session.game.pending, ChooseCards)

    assert not session.abort(P1)
    assert isinstance(session.game.pending, ChooseCards)


def test_the_adjustment_question_reads_the_effect_as_it_stands():
    session = _fear_announced({DEFENDER: 2})
    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_UP)

    session.act(DEFENDER, PlayInterrupt("P2-courage1", "courage"))

    question = session.game.pending
    assert isinstance(question, ChooseOption)
    assert question.question == "Fear 4 on guard. Give it +2 or -2 strength?"


def test_the_which_effect_question_reads_each_effect_as_it_stands_and_takes_the_answer():
    game = _inside_an_action()
    left = put_in_play(game, personality("P1-left", force=2))
    right = put_in_play(game, personality("P1-right", force=2))
    _courage_card(game.table, "P2-courage0", P2)
    _strategy(game.table, "negator", "negate_fear_probe", P2)
    resolve_action_effects(game, [Fear(FEAR, left.id, P2), Fear(FEAR, right.id, P2)])
    action_sequence.perform(game, PlayInterrupt("P2-courage0", "courage"))
    action_sequence.submit(game, DecisionResponse(("Fear 2 on P1-left",)))
    action_sequence.submit(game, DecisionResponse(("+2 strength",)))

    action_sequence.perform(game, PlayInterrupt("negator"))

    which = game.pending
    assert isinstance(which, ChooseInterruptEffect)
    assert which.candidates == ("Fear 4 on P1-left", "Fear 2 on P1-right")
    action_sequence.submit(game, DecisionResponse(("Fear 4 on P1-left",)))

    assert not left.bowed
    assert right.bowed


# --- Interrupts on a bowed card, and Interrupts a card grants ---

for _printed_id, _tireless in (("tireless_bow_probe", True), ("rested_bow_probe", False)):
    register_interrupt(
        _printed_id,
        Interrupt(
            answers=Bow,
            interrupt=lambda game, source, effect: Interruption(Negated(effect)),
            located_at=(CardLocation.BATTLEFIELD,),
            tireless=_tireless,
        ),
    )


def test_a_tireless_interrupt_is_offered_from_a_bowed_card_and_no_other_is():
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))
    for card_id in ("tireless_bow_probe", "rested_bow_probe"):
        put_in_play(game, holding(card_id, printed_id=card_id, owner=P2)).bow()

    resolve_action_effects(game, [Bow(farm.id)])

    assert legality.legal_actions(game, P2) == [Pass(), PlayInterrupt("tireless_bow_probe")]


def _negate_a_bow_from_the_discard_pile(game, card, context):
    if card.id != context[0]:
        return None
    return Interrupt(
        answers=Bow,
        interrupt=lambda game, source, effect: Interruption(Negated(effect)),
        located_at=(CardLocation.DISCARD,),
        key="granted",
        answers_every=True,
    )


granted_interrupt("interrupt_grant_probe")(_negate_a_bow_from_the_discard_pile)


def test_a_granted_interrupt_still_answers_after_its_grant_is_gone():
    game = _inside_an_action()
    farm = put_in_play(game, holding("P1-farm"))
    put_in_play(game, holding("granter", printed_id="interrupt_grant_probe", owner=P2))
    held = register(game.table, holding("held", owner=P2))
    game.table.zones[ZoneKey(P2, ZoneRole.DYNASTY_DISCARD)].add(held)
    grant = SeatAbilityGrant("granter", P2, (held.id,), Duration.UNTIL_END_OF_TURN)
    game.ongoing.append(grant)
    resolve_action_effects(game, [Bow(farm.id)])

    action_sequence.perform(game, PlayInterrupt(held.id, "granted"))
    game.ongoing.remove(grant)
    while game.pending is None and game.round.kind is RoundKind.INTERRUPT:
        action_sequence.perform(game, Pass())

    assert game.round.kind is not RoundKind.INTERRUPT
    assert not farm.bowed


def test_an_interrupt_resolves_above_the_action_it_answers_and_ends_beneath_it(reacting):
    game = _inside_an_action()
    put_in_play(game, holding("watcher", printed_id="path_probe"))
    put_in_play(game, personality("bowing"))
    paths: list = []

    def _record_the_path(ctx):
        paths.append(ctx.path)
        return []

    reacting(Bowed, "path_probe", _record_the_path)
    key, wording = HONOR_DOWN

    resolve_action_effects(game, [GainHonor(P1, 2), Bow("bowing")])
    action_sequence.perform(game, PlayInterrupt("P2-honor0", key))

    held, interrupting = game.resolving
    assert (held, interrupting.seat) == (game.action_record, P2)

    action_sequence.submit(game, DecisionResponse((wording,)))

    answered, *_ = paths[-1]
    assert [type(node.action) for node in answered.children] == [PlayInterrupt]
    assert game.resolving == []
