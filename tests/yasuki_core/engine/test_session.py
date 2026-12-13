import pytest

from tests.yasuki_core.engine.builders import end_phase, holding, pay, put_in_play, sensei
from tests.yasuki_core.engine.rules.cards.test_rise_of_jigoku import _modest_farm_game
from yasuki_core import ruleset
from yasuki_core.engine.rules.rulebook.recruit import RECRUIT, RECRUIT_AND_PROCLAIM
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import TableState, UNPLACED_BOARD_POS, ZoneKey, ZoneRole, DeckKey
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.constants import Side
from yasuki_core.engine.rules.turn.structure import Phase
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseDiscard,
    ChooseEquipTarget,
    ChooseNextTrigger,
    ChoosePayment,
    DecisionResponse,
)
from yasuki_core.engine.rules.turn import sequence
from yasuki_core.engine import ops
from yasuki_core.engine.rules.rulebook.dynasty_discard import DYNASTY_DISCARD
from yasuki_core.engine.rules.vocabulary.actions import (
    ActivateAbility,
    Equip,
    Pass,
)
from yasuki_core.engine.rules.vocabulary.game_events import CardDiscarded, EnteredPlay
from yasuki_core.engine.rules.battle.resolution import FightNextBattle
from yasuki_core.engine.replay.game_log import Answer, replay
from yasuki_core.engine.rules.triggers import on
from yasuki_core.engine.session import EngineSession
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import (
    AttachmentPrint,
    FatePrint,
    HoldingPrint,
    PersonalityPrint,
    StrongholdPrint,
)


def _register(state: TableState, card):
    state.cards_by_id[card.id] = card
    return card


def _dealt_table() -> TableState:
    """A two-seat table with a full P1 hand and a fate card to draw, so P1's turn ends in a
    discard."""
    state = TableState.empty_two_seat()
    state.decks[DeckKey(PlayerId.P1, Side.FATE)].cards = [
        _register(
            state,
            L5RCard.of(
                FatePrint,
                id="P1-fd",
                printed_id="P1-fd",
                name="F",
                side=Side.FATE,
                owner=PlayerId.P1,
            ),
        )
    ]
    hand = state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)]
    for i in range(sequence.MAX_HAND_SIZE):
        hand.add(
            _register(
                state,
                L5RCard.of(
                    FatePrint,
                    id=f"P1-h{i}",
                    printed_id=f"P1-h{i}",
                    name="H",
                    side=Side.FATE,
                    owner=PlayerId.P1,
                ),
            )
        )
    return state


def _to_pending_discard(session: EngineSession) -> None:
    for _ in range(3):  # Action -> Battle -> Dynasty -> end of turn (pauses for discard)
        end_phase(session)


def test_start_opens_a_playable_first_turn():
    session = EngineSession.start(
        _dealt_table(), PlayerId.P1, seed=9, ruleset=ruleset.SHATTERED_EMPIRE
    )
    view = session.project(PlayerId.P1)
    assert view.turn == 1
    assert view.active is PlayerId.P1
    assert view.phase is Phase.ACTION
    assert view.pending is None


def test_legal_actions_offers_pass_to_the_active_seat_only():
    session = EngineSession.start(_dealt_table(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    assert session.legal_actions(PlayerId.P1) == [Pass()]
    assert session.legal_actions(PlayerId.P2) == []


def _gold_source(state, card_id: str, amount: int, owner=PlayerId.P1) -> L5RCard:
    holding = _register(
        state,
        L5RCard.of(
            HoldingPrint,
            id=card_id,
            printed_id=card_id,
            name="Gold Mine",
            side=Side.DYNASTY,
            owner=owner,
            gold_production=amount,
        ),
    )
    state.battlefield.add(holding)
    return holding


def test_gold_is_not_a_free_action_outside_a_payment():
    # Gold is produced only while paying a cost (rules-skeleton section 7), so an unbowed producer
    # offers nothing on its own. Only Pass is free.
    state = _dealt_table()
    _gold_source(state, "P1-mine", 3)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    assert session.legal_actions(PlayerId.P1) == [Pass()]


def _holding_in_province(
    state, card_id: str, *, gold_cost: int, idx: int = 0, keywords=()
) -> L5RCard:
    holding = _register(
        state,
        L5RCard.of(
            HoldingPrint,
            id=card_id,
            printed_id=card_id,
            name="Holding",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            gold_cost=gold_cost,
            keywords=keywords,
        ),
    )
    holding.turn_face_up()
    province = ProvinceZone(owner=PlayerId.P1)
    province.add(holding)
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, idx)] = province
    return holding


def _in_dynasty(session: EngineSession) -> None:
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    assert session.project(PlayerId.P1).phase is Phase.DYNASTY


def test_recruit_is_offered_only_in_dynasty_for_an_affordable_face_up_holding():
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)  # an unbowed producer to pay with
    _holding_in_province(state, "P1-buy", gold_cost=5)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("P1-buy", RECRUIT) not in session.legal_actions(
        PlayerId.P1
    )  # Action phase
    _in_dynasty(session)
    assert ActivateAbility("P1-buy", RECRUIT) in session.legal_actions(PlayerId.P1)


def test_recruit_is_withheld_when_the_seat_cannot_cover_the_cost():
    state = _dealt_table()
    _gold_source(state, "P1-SH", 3)  # only 3 producible
    _holding_in_province(state, "P1-buy", gold_cost=5)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)
    assert ActivateAbility("P1-buy", RECRUIT) not in session.legal_actions(PlayerId.P1)


def _personality_in_province(
    state,
    card_id: str,
    *,
    gold_cost: int = 0,
    idx: int = 0,
    clan: str | None = None,
    personal_honor: int = 0,
    honor_requirement: int | None = 0,
    chi: int = 2,
) -> L5RCard:
    person = _register(
        state,
        L5RCard.of(
            PersonalityPrint,
            id=card_id,
            printed_id=card_id,
            name="Hero",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            gold_cost=gold_cost,
            clan=clan,
            personal_honor=personal_honor,
            honor_requirement=honor_requirement,
            chi=chi,  # a Personality at 0 Chi is destroyed on sight (CR, Chi Death Rule)
        ),
    )
    person.turn_face_up()
    province = ProvinceZone(owner=PlayerId.P1)
    province.add(person)
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, idx)] = province
    return person


def _stronghold(state, clan: str) -> L5RCard:
    """A zero-production stronghold in play, giving P1 a clan alignment for Proclaim."""
    stronghold = _register(
        state,
        L5RCard.of(
            StrongholdPrint,
            id="P1-strong",
            printed_id="P1-strong",
            name="Keep",
            side=Side.STRONGHOLD,
            owner=PlayerId.P1,
            clan=clan,
        ),
    )
    state.battlefield.add(stronghold)
    return stronghold


def test_recruiting_a_card_that_costs_nothing_asks_no_payment():
    state = _dealt_table()
    _personality_in_province(state, "P1-person", gold_cost=0)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("P1-person", RECRUIT))

    assert session.game.pending is None
    assert session.game.table.cards_by_id["P1-person"] in session.game.table.battlefield.cards


def test_recruit_pays_then_brings_the_personality_into_play_unbowed_and_refills():
    state = _dealt_table()
    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        _register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="P1-refill",
                printed_id="P1-refill",
                name="R",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
            ),
        )
    ]
    _gold_source(state, "P1-SH", 8)
    _personality_in_province(state, "P1-person", gold_cost=5, personal_honor=2)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("P1-person", RECRUIT) not in session.legal_actions(
        PlayerId.P1
    )  # Action phase
    _in_dynasty(session)
    session.act(PlayerId.P1, ActivateAbility("P1-person", RECRUIT))
    pending = session.project(PlayerId.P1).pending
    assert isinstance(pending, ChoosePayment) and pending.amount == 5
    pay(session, PlayerId.P1)

    game = session.game
    bought = game.table.cards_by_id["P1-person"]
    assert bought in game.table.battlefield.cards
    assert not bought.bowed  # Personalities enter unbowed (rules-skeleton section 6)
    assert game.table.positions["P1-person"] == UNPLACED_BOARD_POS
    assert game.gold[PlayerId.P1] == 3  # 8 produced - 5 spent, excess pools
    refilled = game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)].cards
    assert [card.id for card in refilled] == ["P1-refill"] and not refilled[0].face_up
    assert game.table.seats[PlayerId.P1].honor == 0  # an unproclaimed recruit gains no honor
    assert game.pending is None and not game.stack


def test_recruit_is_withheld_for_a_personality_above_the_seats_family_honor():
    state = _dealt_table()
    state.seats[PlayerId.P1].honor = 2
    _gold_source(state, "P1-SH", 8)
    _personality_in_province(state, "P1-proud", honor_requirement=3)
    _personality_in_province(state, "P1-humble", honor_requirement=2, idx=1)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    actions = session.legal_actions(PlayerId.P1)
    assert ActivateAbility("P1-proud", RECRUIT) not in actions  # HR 3 > Family Honor 2
    assert ActivateAbility("P1-humble", RECRUIT) in actions  # HR at the seat's honor is met


def test_dash_honor_requirement_recruits_at_negative_family_honor():
    # A Spider seat under Mishime Sensei sits at negative Family Honor; a dash-HR Personality (None)
    # has no threshold, so it stays recruitable, while a real HR-0 Personality does not.
    state = _dealt_table()
    state.seats[PlayerId.P1].honor = -2
    _gold_source(state, "P1-SH", 8)
    _personality_in_province(state, "P1-dash", honor_requirement=None)
    _personality_in_province(state, "P1-zero", honor_requirement=0, idx=1)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    actions = session.legal_actions(PlayerId.P1)
    assert ActivateAbility("P1-dash", RECRUIT) in actions  # dash is always below any Family Honor
    assert ActivateAbility("P1-zero", RECRUIT) not in actions  # HR 0 still needs Family Honor >= 0


def test_a_waiver_in_play_recruits_a_personality_above_the_seats_family_honor():
    state = _dealt_table()
    state.seats[PlayerId.P1].honor = -2
    _gold_source(state, "P1-SH", 8)
    put_in_play(state, sensei(PlayerId.P1, printed_id="mishime_sensei"))
    _personality_in_province(state, "P1-proud", honor_requirement=5)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    # Mishime Sensei's controller may ignore Honor Requirements, so an HR-5 Personality is
    # recruitable at -2 Family Honor.
    assert ActivateAbility("P1-proud", RECRUIT) in session.legal_actions(PlayerId.P1)


def test_proclaim_is_offered_only_for_an_own_clan_personality():
    state = _dealt_table()
    _stronghold(state, clan="Crab")
    _gold_source(state, "P1-SH", 8)
    _personality_in_province(state, "P1-crab", clan="Crab")
    _personality_in_province(state, "P1-crane", clan="Crane", idx=1)
    _personality_in_province(state, "P1-ronin", idx=2)  # clanless: Unaligned is never own-clan
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    actions = session.legal_actions(PlayerId.P1)
    assert ActivateAbility("P1-crab", RECRUIT_AND_PROCLAIM) in actions
    assert (
        ActivateAbility("P1-crane", RECRUIT) in actions
    )  # off-clan recruits fine, at the surcharge
    assert ActivateAbility("P1-crane", RECRUIT_AND_PROCLAIM) not in actions
    assert ActivateAbility("P1-ronin", RECRUIT) in actions
    assert ActivateAbility("P1-ronin", RECRUIT_AND_PROCLAIM) not in actions


def test_proclaim_adds_personal_honor_and_is_once_per_turn():
    state = _dealt_table()
    _stronghold(state, clan="Crab")
    _gold_source(state, "P1-SH", 8)
    _personality_in_province(state, "P1-first", clan="Crab", gold_cost=2, personal_honor=2)
    _personality_in_province(state, "P1-second", clan="Crab", personal_honor=1, idx=1)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("P1-first", RECRUIT_AND_PROCLAIM))
    pay(session, PlayerId.P1)

    game = session.game
    assert game.table.cards_by_id["P1-first"] in game.table.battlefield.cards
    assert game.table.seats[PlayerId.P1].honor == 2  # Personal Honor added to Family Honor
    actions = session.legal_actions(PlayerId.P1)
    assert ActivateAbility("P1-second", RECRUIT) in actions  # still recruitable plain
    assert (
        ActivateAbility("P1-second", RECRUIT_AND_PROCLAIM) not in actions
    )  # the turn's Proclaim is spent


def test_proclaim_is_available_again_on_the_seats_next_turn():
    state = _dealt_table()
    _stronghold(state, clan="Crab")
    _gold_source(state, "P1-SH", 8)
    _personality_in_province(state, "P1-first", clan="Crab", personal_honor=2)
    _personality_in_province(state, "P1-second", clan="Crab", personal_honor=1, idx=1)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)
    session.act(PlayerId.P1, ActivateAbility("P1-first", RECRUIT_AND_PROCLAIM))
    assert ActivateAbility("P1-second", RECRUIT_AND_PROCLAIM) not in session.legal_actions(
        PlayerId.P1
    )

    end_phase(session)  # end P1's turn; the full hand + fate draw forces a discard
    discard = session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].cards[0].id
    session.submit(PlayerId.P1, DecisionResponse((discard,)))
    for _ in range(3):  # P2's empty turn passes straight back
        end_phase(session)
    _in_dynasty(session)

    assert ActivateAbility("P1-second", RECRUIT_AND_PROCLAIM) in session.legal_actions(PlayerId.P1)


def test_cancel_of_a_proclaim_payment_leaves_the_proclaim_available():
    state = _dealt_table()
    _stronghold(state, clan="Crab")
    _gold_source(state, "P1-SH", 8)
    _personality_in_province(state, "P1-person", clan="Crab", personal_honor=2, gold_cost=1)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("P1-person", RECRUIT_AND_PROCLAIM))
    session.cancel(PlayerId.P1)

    game = session.game
    assert game.table.seats[PlayerId.P1].honor == 0
    assert ActivateAbility("P1-person", RECRUIT_AND_PROCLAIM) in session.legal_actions(PlayerId.P1)


def test_recruit_pays_then_brings_the_holding_into_play_bowed_and_refills():
    state = _dealt_table()
    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        _register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="P1-refill",
                printed_id="P1-refill",
                name="R",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
            ),
        )
    ]
    _gold_source(state, "P1-SH", 8)
    _holding_in_province(state, "P1-buy", gold_cost=5)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("P1-buy", RECRUIT))
    pending = session.project(PlayerId.P1).pending
    assert isinstance(pending, ChoosePayment) and pending.amount == 5
    assert pending.label == "Holding"  # the prompt names the card being bought
    pay(session, PlayerId.P1)

    game = session.game
    bought = game.table.cards_by_id["P1-buy"]
    assert bought in game.table.battlefield.cards and bought.bowed
    # It enters unplaced, so the client clusters it into the home row by the stronghold.
    assert game.table.positions["P1-buy"] == UNPLACED_BOARD_POS
    assert game.table.cards_by_id["P1-SH"].bowed  # paying tapped the chosen producer
    assert game.gold[PlayerId.P1] == 3  # 8 produced - 5 spent, excess pools
    refilled = game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)].cards
    assert [card.id for card in refilled] == ["P1-refill"] and not refilled[0].face_up
    # The face-down refill is not recruitable until it is revealed next turn.
    assert ActivateAbility("P1-refill", RECRUIT) not in session.legal_actions(PlayerId.P1)
    assert game.pending is None and not game.stack


def test_dynasty_discard_is_offered_for_any_face_up_province_card_in_dynasty():
    state = _dealt_table()
    _holding_in_province(state, "P1-junk", gold_cost=9)  # too expensive to recruit
    person = _register(
        state,
        L5RCard.of(
            PersonalityPrint,
            id="P1-person",
            printed_id="P1-person",
            name="Hero",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            gold_cost=0,
            chi=2,
        ),
    )
    person.turn_face_up()
    province = ProvinceZone(owner=PlayerId.P1)
    province.add(person)
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 1)] = province
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    discard_junk = ActivateAbility("P1-junk", DYNASTY_DISCARD)
    discard_person = ActivateAbility("P1-person", DYNASTY_DISCARD)

    assert discard_junk not in session.legal_actions(PlayerId.P1)  # Action phase

    _in_dynasty(session)
    actions = session.legal_actions(PlayerId.P1)

    assert discard_junk in actions  # a Holding too expensive to recruit is still discardable
    assert discard_person in actions  # a recruitable Personality is also discardable
    assert ActivateAbility("P1-person", RECRUIT) in actions


def test_dynasty_discard_moves_the_card_to_the_discard_and_refills():
    state = _dealt_table()
    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        _register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="P1-refill",
                printed_id="P1-refill",
                name="R",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
            ),
        )
    ]
    _holding_in_province(state, "P1-junk", gold_cost=9)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("P1-junk", DYNASTY_DISCARD))

    game = session.game
    discard = game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.DYNASTY_DISCARD)].cards
    assert game.table.cards_by_id["P1-junk"] in discard
    refilled = game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)].cards
    assert [card.id for card in refilled] == ["P1-refill"] and not refilled[0].face_up
    assert game.pending is None and not game.stack  # no cost, resolves at once


def test_dynasty_discard_survives_a_replay():
    state = _dealt_table()
    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        _register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="P1-refill",
                printed_id="P1-refill",
                name="R",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
            ),
        )
    ]
    _holding_in_province(state, "P1-junk", gold_cost=9)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)
    session.act(PlayerId.P1, ActivateAbility("P1-junk", DYNASTY_DISCARD))

    replayed = session.log.replay()
    discard = replayed.table.zones[ZoneKey(PlayerId.P1, ZoneRole.DYNASTY_DISCARD)].cards
    assert any(card.id == "P1-junk" for card in discard)


def test_jade_works_funds_and_pays_a_jade_recruit_at_its_premium_rate():
    state = _dealt_table()
    works = _register(
        state,
        L5RCard.of(
            HoldingPrint,
            id="P1-jadeworks",
            printed_id="jade_works",
            name="Jade Works",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            gold_production=3,
        ),
    )
    state.battlefield.add(works)
    _holding_in_province(state, "P1-jade", gold_cost=5, keywords=("Jade",))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    # Affordability counts Jade Works as 5 toward a Jade card, so the 5-cost recruit is offered.
    assert ActivateAbility("P1-jade", RECRUIT) in session.legal_actions(PlayerId.P1)

    session.act(PlayerId.P1, ActivateAbility("P1-jade", RECRUIT))
    pending = session.project(PlayerId.P1).pending
    assert isinstance(pending, ChoosePayment)
    assert dict(pending.produced)["P1-jadeworks"] == 5  # the premium 5, not the printed 3

    session.submit(PlayerId.P1, DecisionResponse(("P1-jadeworks",)))
    game = session.game
    assert game.table.cards_by_id["P1-jade"] in game.table.battlefield.cards  # recruited
    assert game.gold[PlayerId.P1] == 0  # produced 5, spent 5, so the application matched the offer


def test_cancel_backs_out_of_a_recruit_payment_committing_nothing():
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    holding = _holding_in_province(state, "P1-buy", gold_cost=5)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("P1-buy", RECRUIT))
    assert isinstance(session.game.pending, ChoosePayment)

    session.cancel(PlayerId.P1)

    game = session.game
    assert game.pending is None and not game.stack
    # Nothing was committed: the holding sits face-up in its province, no gold spent, producer
    # ready.
    province = game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)].cards
    assert holding in province and holding.face_up
    assert holding not in game.table.battlefield.cards
    assert game.gold[PlayerId.P1] == 0
    assert not game.table.cards_by_id["P1-SH"].bowed
    # The holding can be recruited again, and the logged cancel replays to the same live state.
    assert ActivateAbility("P1-buy", RECRUIT) in session.legal_actions(PlayerId.P1)
    replayed = session.log.replay()
    assert replayed.pending is None and not replayed.stack


def test_cancel_rejects_a_seat_that_is_not_being_asked():
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _holding_in_province(state, "P1-buy", gold_cost=5)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)
    session.act(PlayerId.P1, ActivateAbility("P1-buy", RECRUIT))

    with pytest.raises(ValueError):
        session.cancel(PlayerId.P2)


def test_cancel_of_a_forced_end_of_turn_discard_is_rejected():
    session = EngineSession.start(_dealt_table(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_pending_discard(session)
    assert isinstance(session.game.pending, ChooseDiscard)

    with pytest.raises(ValueError):
        session.cancel(PlayerId.P1)
    assert isinstance(session.game.pending, ChooseDiscard)  # still owed


def test_act_pass_moves_the_phase_and_rejects_an_actor_without_the_opportunity():
    session = EngineSession.start(_dealt_table(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    assert session.project(PlayerId.P1).phase is Phase.BATTLE
    # Nobody but the active seat may act in the Battle phase, so P2 holds no opportunity there.
    with pytest.raises(ValueError):
        session.act(PlayerId.P2, Pass())


def test_pending_decision_blocks_actions_and_reaches_its_answerer():
    session = EngineSession.start(_dealt_table(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_pending_discard(session)

    # A pending decision suspends free actions for everyone.
    assert session.legal_actions(PlayerId.P1) == []
    # Only the answerer sees the request.
    pending = session.project(PlayerId.P1).pending
    assert isinstance(pending, ChooseDiscard) and pending.seat is PlayerId.P1
    assert pending.count == 1
    assert session.project(PlayerId.P2).pending is None
    # Only the answerer may answer it.
    with pytest.raises(ValueError):
        session.submit(PlayerId.P2, DecisionResponse(("P1-h0",)))


def test_submit_resolves_the_decision_and_passes_the_turn():
    session = EngineSession.start(_dealt_table(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_pending_discard(session)
    victim = session.project(PlayerId.P1).pending
    assert isinstance(victim, ChooseDiscard)

    discard = session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].cards[0].id
    session.submit(PlayerId.P1, DecisionResponse((discard,)))

    assert not session.game.awaiting_decision
    assert session.project(PlayerId.P2).active is PlayerId.P2  # turn passed


def test_a_rejected_answer_leaves_the_question_pending():
    """Well-formed but illegal: the card is a candidate, and by the time the handler runs it has
    left the hand."""
    session = EngineSession.start(_dealt_table(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_pending_discard(session)
    queued = list(session.game.stack)
    table = session.game.table
    stale = session.game.pending.candidates[0]
    ops.move_card(table, table.cards_by_id[stale], ZoneKey(PlayerId.P1, ZoneRole.FATE_DISCARD))

    with pytest.raises(ValueError):
        session.submit(PlayerId.P1, DecisionResponse((stale,)))

    assert isinstance(session.game.pending, ChooseDiscard)
    assert stale in session.game.pending.candidates
    assert session.game.stack == queued
    assert not isinstance(session.log.entries[-1], Answer)


@on(CardDiscarded, "raises_on_discard")
def _raise_on_discard(ctx):
    raise RuntimeError("a handler failed part-way through the action")


def test_an_action_that_raises_is_unwound_from_the_tape():
    state = _dealt_table()
    junk = _register(
        state,
        L5RCard.of(
            HoldingPrint,
            id="P1-junk",
            name="Holding",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            gold_cost=9,
            printed_id="raises_on_discard",
        ),
    )
    junk.turn_face_up()
    province = ProvinceZone(owner=PlayerId.P1)
    province.add(junk)
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)
    taped = len(session.log.entries)

    with pytest.raises(RuntimeError, match="part-way through"):
        session.act(PlayerId.P1, ActivateAbility("P1-junk", DYNASTY_DISCARD))

    province = session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)].cards
    assert [card.id for card in province] == ["P1-junk"]
    assert len(session.log.entries) == taped
    assert ActivateAbility("P1-junk", DYNASTY_DISCARD) in session.legal_actions(PlayerId.P1)


def test_an_end_of_turn_discard_over_queued_work_is_refused_and_unwound():
    session = EngineSession.start(_dealt_table(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_pending_discard(session)
    queued = list(session.game.stack)
    session.game.stack.append(FightNextBattle())
    victim = session.game.pending.candidates[0]

    with pytest.raises(RuntimeError, match="stashed cascade"):
        session.submit(PlayerId.P1, DecisionResponse((victim,)))

    assert isinstance(session.game.pending, ChooseDiscard)
    assert session.game.stack == queued


def test_submit_without_a_pending_decision_raises():
    session = EngineSession.start(_dealt_table(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    with pytest.raises(RuntimeError):
        session.submit(PlayerId.P1, DecisionResponse(()))


def test_a_game_that_ordered_two_triggers_replays_to_the_live_game():
    state = TableState.empty_two_seat()
    for card_id in ("P1-farm-a", "P1-farm-b"):
        put_in_play(state, _register(state, holding(card_id, printed_id="rice_farm")))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    assert isinstance(session.game.pending, ChooseNextTrigger)

    session.submit(PlayerId.P1, DecisionResponse(("P1-farm-b",)))

    assert replay(session.log) == session.game


def test_session_log_replays_to_the_live_game():
    session = EngineSession.start(_dealt_table(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_pending_discard(session)
    discard = session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].cards[0].id
    session.submit(PlayerId.P1, DecisionResponse((discard,)))

    assert replay(session.log) == session.game


def test_undo_last_reverses_a_dynasty_discard_and_cannot_repeat():
    state = _dealt_table()
    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        _register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="P1-refill",
                printed_id="P1-refill",
                name="R",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
            ),
        )
    ]
    _holding_in_province(state, "P1-junk", gold_cost=9)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)
    session.act(PlayerId.P1, ActivateAbility("P1-junk", DYNASTY_DISCARD))

    assert session.undo_last(PlayerId.P1) is True

    province = session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)].cards
    assert [card.id for card in province] == ["P1-junk"] and province[0].face_up
    assert session.undo_last(PlayerId.P1) is False  # the discard is gone from the tape


def test_undo_last_is_a_noop_without_a_trailing_discard():
    state = _dealt_table()
    _holding_in_province(state, "P1-junk", gold_cost=9)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)  # the last logged action is a Pass, not a discard

    assert session.undo_last(PlayerId.P1) is False


def test_undo_last_does_not_reverse_a_recruit():
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _holding_in_province(state, "P1-buy", gold_cost=5)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)
    session.act(PlayerId.P1, ActivateAbility("P1-buy", RECRUIT))
    pay(session, PlayerId.P1)  # pay -> the holding enters play

    assert session.undo_last(PlayerId.P1) is False  # undo only reverses a Dynasty Discard
    assert session.game.table.cards_by_id["P1-buy"] in session.game.table.battlefield.cards


def test_an_intervening_seat_closes_the_abort_window():
    """Once another seat has resolved a step of its own, the unwind would erase that too, so the
    window closes rather than reaching past it."""
    session = _modest_farm_game()
    session.act(PlayerId.P1, ActivateAbility("mf"))
    session.submit(PlayerId.P1, DecisionResponse(("target",)))

    # Poked onto the tape directly: no card reacts to a bow yet, so a real intervening step cannot
    # be produced. What the guard reads is the tape, and this is the shape it reads.
    session.log.entries.append(Answer(PlayerId.P2, DecisionResponse(())))

    assert session.abort(PlayerId.P1) is False
    assert session.game.table.cards_by_id["mf"].bowed  # nothing was unwound


def test_a_finished_action_is_not_in_flight_and_cannot_be_aborted():
    """The window closes when the action resolves, not when the seat next acts."""
    session = _modest_farm_game()
    session.act(PlayerId.P1, ActivateAbility("mf"))
    session.submit(PlayerId.P1, DecisionResponse(("target",)))
    pay(session, PlayerId.P1)
    session.submit(PlayerId.P1, DecisionResponse(()))  # decline the destroy question

    assert session.game.pending is None
    assert session.abort(PlayerId.P1) is False  # the action is done, not in flight


def test_proclaim_gains_the_honor_the_personality_is_worth_now():
    """A Personality wearing a +2PH counter is worth more than he prints, and Proclaim gains what he
    is worth rather than what the card says."""
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _stronghold(state, "Crab")
    person = _personality_in_province(state, "P1-person", clan="Crab", personal_honor=2)
    person.adjust_counter("plus2ph", 1)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)
    before = session.game.table.seats[PlayerId.P1].honor

    session.act(PlayerId.P1, ActivateAbility("P1-person", RECRUIT_AND_PROCLAIM))

    assert session.game.table.seats[PlayerId.P1].honor == before + 4


def _personality_in_play(state, card_id: str, *, keywords=(), owner=PlayerId.P1) -> L5RCard:
    """A Personality on the battlefield. Chi is nonzero because a Personality at zero Chi is
    destroyed on sight, which would silently empty the board a test is trying to set up."""
    hero = _register(
        state,
        L5RCard.of(
            PersonalityPrint,
            id=card_id,
            printed_id=card_id,
            name="Hero",
            side=Side.DYNASTY,
            owner=owner,
            force=2,
            chi=3,
            keywords=keywords,
        ),
    )
    state.battlefield.add(hero)
    return hero


def _attachment_in_hand(
    state, card_id: str, *, gold_cost: int, keywords=(), printed_id: str | None = None
) -> L5RCard:
    card = _register(
        state,
        L5RCard.of(
            AttachmentPrint,
            id=card_id,
            name="Katana",
            side=Side.FATE,
            owner=PlayerId.P1,
            gold_cost=gold_cost,
            keywords=keywords,
            printed_id=card_id if printed_id is None else printed_id,
        ),
    )
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(card)
    return card


def test_equip_pays_before_choosing_the_target_then_attaches_the_card():
    """CR, Action Sequence: costs are paid in step B and targets chosen in step C."""
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    hero = _personality_in_play(state, "P1-hero")
    _attachment_in_hand(state, "P1-katana", gold_cost=3, keywords=("Weapon",))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(PlayerId.P1, Equip("P1-katana"))
    pending = session.project(PlayerId.P1).pending
    assert isinstance(pending, ChoosePayment) and pending.amount == 3
    pay(session, PlayerId.P1)

    target = session.project(PlayerId.P1).pending
    assert isinstance(target, ChooseEquipTarget) and target.candidates == ("P1-hero",)
    session.submit(PlayerId.P1, DecisionResponse(("P1-hero",)))

    game = session.game
    katana = game.table.cards_by_id["P1-katana"]
    assert katana in game.table.battlefield.cards
    assert game.table.units == {"P1-katana": hero.id}
    hand = game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].cards
    assert katana not in hand


def test_cancel_at_the_equip_target_unwinds_the_cost_already_paid():
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _personality_in_play(state, "P1-hero")
    katana = _attachment_in_hand(state, "P1-katana", gold_cost=3, keywords=("Weapon",))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(PlayerId.P1, Equip("P1-katana"))
    pay(session, PlayerId.P1)
    assert isinstance(session.game.pending, ChooseEquipTarget)

    session.cancel(PlayerId.P1)

    game = session.game
    assert game.pending is None and not game.stack
    assert katana in game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].cards
    assert game.gold[PlayerId.P1] == 0
    assert not game.table.cards_by_id["P1-SH"].bowed
    assert Equip("P1-katana") in session.legal_actions(PlayerId.P1)


def test_equip_is_withheld_when_the_seat_cannot_cover_the_cost():
    state = _dealt_table()
    _gold_source(state, "P1-SH", 1)
    _personality_in_play(state, "P1-hero")
    _attachment_in_hand(state, "P1-katana", gold_cost=3, keywords=("Weapon",))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert Equip("P1-katana") not in session.legal_actions(PlayerId.P1)


def test_equip_is_not_offered_onto_an_opponents_personality():
    """ "A player may only attach attachments to a Personality he or she controls" (CR)."""
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _personality_in_play(state, "P2-hero", owner=PlayerId.P2)
    _attachment_in_hand(state, "P1-katana", gold_cost=3, keywords=("Weapon",))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert Equip("P1-katana") not in session.legal_actions(PlayerId.P1)


def test_a_second_weapon_is_offered_only_to_a_kensai():
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _personality_in_play(state, "P1-plain")
    _personality_in_play(state, "P1-kensai", keywords=("Kensai",))
    _attachment_in_hand(state, "P1-second", gold_cost=1, keywords=("Weapon",))
    for holder in ("P1-plain", "P1-kensai"):
        first = _attachment_in_hand(state, f"{holder}-first", gold_cost=1, keywords=("Weapon",))
        state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].cards.remove(first)
        state.battlefield.add(first)
        ops.attach_to_personality(state, first, state.cards_by_id[holder])
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(PlayerId.P1, Equip("P1-second"))
    pay(session, PlayerId.P1)
    target = session.project(PlayerId.P1).pending

    assert isinstance(target, ChooseEquipTarget)
    assert target.candidates == ("P1-kensai",)


def test_only_an_attachment_is_offered_for_equip():
    """Attachments are the only card type that enters play by attaching (CR), so a Strategy sitting
    in the same hand is not an Equip candidate."""
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _personality_in_play(state, "P1-hero")
    strategy = _register(
        state,
        L5RCard.of(
            FatePrint,
            id="P1-strategy",
            printed_id="P1-strategy",
            name="S",
            side=Side.FATE,
            owner=PlayerId.P1,
        ),
    )
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(strategy)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert Equip("P1-strategy") not in session.legal_actions(PlayerId.P1)


def test_equip_is_an_open_action():
    """ "Repeatable Open" (CR, Equip), so it is taken in the Action phase, not held back to Dynasty
    the way Recruit is."""
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _personality_in_play(state, "P1-hero")
    _attachment_in_hand(state, "P1-katana", gold_cost=3, keywords=("Weapon",))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert Equip("P1-katana") in session.legal_actions(PlayerId.P1)


def test_an_equip_replays_to_the_same_board():
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _personality_in_play(state, "P1-hero")
    _attachment_in_hand(state, "P1-katana", gold_cost=3, keywords=("Weapon",))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(PlayerId.P1, Equip("P1-katana"))
    pay(session, PlayerId.P1)
    session.submit(PlayerId.P1, DecisionResponse(("P1-hero",)))

    assert replay(session.log).table == session.game.table


# A probe that records how it arrived. Equipping a card has to announce it the way Recruiting does,
# or an attachment with an enters-play trigger silently never fires it.
_EQUIP_ARRIVALS: list[bool] = []


@on(EnteredPlay, "records_its_arrival")
def _record_arrival(ctx):
    _EQUIP_ARRIVALS.append(ctx.event.from_hand)
    return []


def test_equipping_announces_that_the_card_entered_play():
    _EQUIP_ARRIVALS.clear()
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _personality_in_play(state, "P1-hero")
    # The trigger is keyed on printed id, so the probe has to wear it.
    _attachment_in_hand(
        state, "P1-katana", gold_cost=3, keywords=("Weapon",), printed_id="records_its_arrival"
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(PlayerId.P1, Equip("P1-katana"))
    pay(session, PlayerId.P1)
    session.submit(PlayerId.P1, DecisionResponse(("P1-hero",)))

    assert _EQUIP_ARRIVALS == [True]  # and it came from hand, which some cards distinguish


def test_recruiting_a_fortification_attaches_it_to_the_province_it_came_from():
    """ "Holdings with the Fortification keyword are attached to the Province they entered play
    from" (CR, Fortification). Without it the card lands loose on the battlefield and the client
    files it with the ordinary Holdings, rows away from the Province it defends."""
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _holding_in_province(state, "P1-wall", gold_cost=2, keywords=("Fortification",))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("P1-wall", RECRUIT))
    pay(session, PlayerId.P1)

    game = session.game
    province = ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)
    assert game.table.province_attachments == {"P1-wall": province}
    assert game.table.cards_by_id["P1-wall"] in game.table.battlefield.cards
    assert game.table.cards_by_id["P1-wall"].bowed  # Fortifications enter play bowed


def test_a_plain_holding_is_not_attached_to_its_province():
    """The relation is the Fortification keyword's, not every Holding's, so an ordinary Holding
    leaves its Province behind and stands on its own."""
    state = _dealt_table()
    _gold_source(state, "P1-SH", 8)
    _holding_in_province(state, "P1-farm", gold_cost=2)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("P1-farm", RECRUIT))
    pay(session, PlayerId.P1)

    assert session.game.table.province_attachments == {}


def test_a_fortification_stays_on_its_province_when_the_slot_refills_behind_it():
    """The relation names the Province slot, not the card in it. The slot refills the moment the
    Fortification leaves, and a card-to-card relation would follow the wrong card or come loose."""
    state = _dealt_table()
    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        _register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="P1-refill",
                printed_id="P1-refill",
                name="R",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
            ),
        )
    ]
    _gold_source(state, "P1-SH", 8)
    _holding_in_province(state, "P1-wall", gold_cost=2, keywords=("Fortification",))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _in_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("P1-wall", RECRUIT))
    pay(session, PlayerId.P1)

    game = session.game
    province = ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)
    assert [card.id for card in game.table.zones[province].cards] == ["P1-refill"]
    assert game.table.province_attachments == {"P1-wall": province}
