import json

from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import DeckKey, TableState, ZoneKey, ZoneRole
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.counters import SINCERITY, counter_from_key
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import FatePrint, HoldingPrint
from yasuki_core.engine.rules.turn import sequence
from yasuki_core.engine.replay.game_log import game_log_from_dict, game_log_to_dict
from yasuki_core.engine.session import EngineSession

from tests.yasuki_core.engine.builders import end_phase, two_seat_game

from tests.yasuki_core.engine.builders import province_card


def test_sincerity_counter_is_registered_and_grants_no_gold():
    assert counter_from_key("sincerity") is SINCERITY
    assert SINCERITY.gold_production == 0  # a resource, not a gold source


def test_end_of_turn_gives_a_face_up_sincerity_province_card_a_token():
    game = two_seat_game()
    card = province_card(game, "s", keywords=("Sincerity",))

    sequence._end_turn(game)

    assert card.counters == {"sincerity": 1}


def test_a_face_down_province_card_does_not_accrue():
    game = two_seat_game()
    card = province_card(game, "s", keywords=("Sincerity",), face_up=False)

    sequence._end_turn(game)

    assert card.counters == {}  # a face-down refill just arrived. It never lingered face-up


def test_a_non_sincerity_province_card_does_not_accrue():
    game = two_seat_game()
    card = province_card(game, "p", keywords=())

    sequence._end_turn(game)

    assert card.counters == {}


def test_every_lingering_sincerity_card_accrues_across_provinces():
    game = two_seat_game()
    first = province_card(game, "s1", keywords=("Sincerity",), index=0)
    second = province_card(game, "s2", keywords=("Sincerity",), index=1)

    sequence._end_turn(game)

    assert first.counters == {"sincerity": 1} and second.counters == {"sincerity": 1}


def test_a_sincerity_card_in_play_does_not_accrue():
    game = two_seat_game()
    card = L5RCard.of(
        HoldingPrint,
        id="s",
        printed_id="s",
        name="s",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        keywords=("Sincerity",),
    )
    card.turn_face_up()
    game.table.cards_by_id["s"] = card
    game.table.battlefield.add(card)  # in play, not lingering in a Province

    sequence._end_turn(game)

    assert card.counters == {}


def test_sincerity_accrues_only_on_the_owners_own_turns():
    game = two_seat_game()  # P1 active
    card = province_card(game, "s", keywords=("Sincerity",))  # in P1's Province

    sequence._end_turn(game)  # P1's turn ends -> +1
    sequence._end_turn(game)  # P2's turn ends -> P1's card is not in P2's Provinces
    sequence._end_turn(game)  # P1's turn ends -> +1

    assert card.counters == {"sincerity": 2}


def test_sincerity_accrual_replays_through_a_full_turn():
    state = TableState.empty_two_seat()
    state.decks[DeckKey(PlayerId.P1, Side.FATE)].cards = [
        L5RCard.of(FatePrint, id="fd", printed_id="fd", name="F", side=Side.FATE, owner=PlayerId.P1)
    ]
    state.cards_by_id["fd"] = state.decks[DeckKey(PlayerId.P1, Side.FATE)].cards[0]
    card = L5RCard.of(
        HoldingPrint,
        id="s",
        printed_id="s",
        name="s",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        keywords=("Sincerity",),
    )
    card.turn_face_up()
    state.cards_by_id["s"] = card
    province = ProvinceZone(owner=PlayerId.P1)
    province.add(card)
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)] = province

    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    for _ in range(3):  # Action -> Battle -> Dynasty -> end of P1's turn
        end_phase(session)

    assert session.game.table.cards_by_id["s"].counters == {"sincerity": 1}
    restored = game_log_from_dict(json.loads(json.dumps(game_log_to_dict(session.log))))
    assert restored.replay() == session.game
