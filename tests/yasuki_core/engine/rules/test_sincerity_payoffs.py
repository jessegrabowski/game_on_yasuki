import json

from yasuki_core import ruleset
from yasuki_core.engine.rules.rulebook.recruit import RECRUIT, RECRUIT_WITH_INVEST
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import DeckKey, TableState, ZoneKey, ZoneRole
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import HoldingPrint
from yasuki_core.engine.rules.vocabulary.actions import ActivateAbility
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseAbilityTarget,
    DecisionResponse,
)
from yasuki_core.engine.replay.game_log import game_log_from_dict, game_log_to_dict
from yasuki_core.engine.rules.vocabulary.game_events import CounterChanged
from yasuki_core.engine.session import EngineSession
from yasuki_core.game_pieces.counters import SINCERITY

from tests.yasuki_core.engine.builders import end_phase, pay, put_in_play, register

from tests.yasuki_core.engine.builders import province_card


def _recruit_game(
    holding_id,
    printed_id,
    *,
    sincerity,
    keywords=("Sincerity",),
    gold_cost=2,
    gp=2,
    producer_gp=8,
    arc=ruleset.SHATTERED_EMPIRE,
):
    """A Dynasty-phase session with a producer and a face-up Sincerity holding, pre-seeded with
    ``sincerity`` tokens, sitting in a province ready to recruit."""
    state = TableState.empty_two_seat()
    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="refill",
                printed_id="refill",
                name="R",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
            ),
        )
    ]
    put_in_play(
        state,
        L5RCard.of(
            HoldingPrint,
            id="SH",
            printed_id="SH",
            name="SH",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            gold_production=producer_gp,
        ),
    )
    holding = register(
        state,
        L5RCard.of(
            HoldingPrint,
            id=holding_id,
            name=holding_id,
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            printed_id=holding_id if printed_id is None else printed_id,
            keywords=keywords,
            gold_cost=gold_cost,
            gold_production=gp,
            counters={"sincerity": sincerity} if sincerity else {},
        ),
    )
    holding.turn_face_up()
    province = ProvinceZone(owner=PlayerId.P1)
    province.add(holding)
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(state, PlayerId.P1, ruleset=arc)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    return session


def _recruit(session, holding_id):
    session.act(PlayerId.P1, ActivateAbility(holding_id, RECRUIT))
    pay(session, PlayerId.P1)  # bow the stronghold to pay


def test_sincerity_tokens_are_removed_when_the_card_enters_play():
    session = _recruit_game("s", "plain_sincerity", sincerity=2)  # no payoff trait of its own
    _recruit(session, "s")
    assert session.game.table.cards_by_id["s"].counters == {}  # tokens cleared on entry


def test_recruiting_announces_the_sincerity_tokens_it_clears():
    session = _recruit_game("s", "plain_sincerity", sincerity=2)

    _recruit(session, "s")

    assert CounterChanged("s", SINCERITY, -2) in session.game.turn_events


def test_pawnbroker_turns_each_sincerity_token_into_a_wealth_token():
    session = _recruit_game(
        "pb", "pawnbroker", sincerity=3, keywords=("Market", "Sincerity"), gp=0, arc=ruleset.ONYX
    )
    _recruit(session, "pb")
    assert session.game.table.cards_by_id["pb"].counters == {"wealth": 3}  # 3 sincerity -> 3 wealth


def test_sapphire_mine_banks_a_wealth_token_from_two_or_more_sincerity():
    session = _recruit_game("sm", "sapphire_mine", sincerity=2, keywords=("Mine", "Sincerity"))
    _recruit(session, "sm")
    assert session.game.table.cards_by_id["sm"].counters == {"wealth": 1}


def test_sapphire_mine_banks_nothing_below_two_sincerity():
    session = _recruit_game("sm", "sapphire_mine", sincerity=1, keywords=("Mine", "Sincerity"))
    _recruit(session, "sm")
    assert session.game.table.cards_by_id["sm"].counters == {}  # 1 < 2: tokens gone, no wealth


def _refill(session):
    return session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)].cards[-1]


def test_sapphire_mine_renews_its_province_while_it_holds_any_sincerity():
    """ "This Holding has Renew while it has any Sincerity tokens" One is any, and Renew refills
    the vacated Province face-up, so the next card is recruitable the same turn."""
    session = _recruit_game("sm", "sapphire_mine", sincerity=1, keywords=("Mine", "Sincerity"))

    _recruit(session, "sm")

    assert _refill(session).face_up


def test_sapphire_mine_renews_on_the_tokens_it_is_about_to_spend():
    """The keyword is read as the Mine enters play and its Sincerity is cleared afterwards, so the
    tokens that earn the refill are gone by the time anyone could look for them."""
    session = _recruit_game("sm", "sapphire_mine", sincerity=2, keywords=("Mine", "Sincerity"))

    _recruit(session, "sm")

    assert _refill(session).face_up
    assert session.game.table.cards_by_id["sm"].counters == {"wealth": 1}  # sincerity spent


def test_sapphire_mine_without_sincerity_leaves_its_province_face_down():
    session = _recruit_game("sm", "sapphire_mine", sincerity=0, keywords=("Mine", "Sincerity"))

    _recruit(session, "sm")

    assert not _refill(session).face_up


def test_the_kurai_district_court_produces_gold_from_its_sincerity_on_entry():
    session = _recruit_game(
        "kd",
        "the_kurai_district_court",
        arc=ruleset.ONYX,
        sincerity=3,
        keywords=("Court", "Sincerity"),
        gold_cost=2,
        gp=0,
        producer_gp=2,  # the payment bows exactly the cost, so the pool isolates the court's gold
    )
    _recruit(session, "kd")
    assert session.game.gold[PlayerId.P1] == 3  # produced one Gold per Sincerity token
    assert session.game.table.cards_by_id["kd"].counters == {}


def test_a_sincerity_payoff_recruit_replays_and_round_trips():
    session = _recruit_game(
        "pb", "pawnbroker", sincerity=2, keywords=("Market", "Sincerity"), gp=0, arc=ruleset.ONYX
    )
    _recruit(session, "pb")
    restored = game_log_from_dict(json.loads(json.dumps(game_log_to_dict(session.log))))
    assert restored.replay() == session.game


# --- Sincerity sources (Training Court on recruit, Shrine of Sincerity as an ability) ---


def _base_state():
    state = TableState.empty_two_seat()
    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="refill",
                printed_id="refill",
                name="R",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
            ),
        )
    ]
    put_in_play(
        state,
        L5RCard.of(
            HoldingPrint,
            id="SH",
            printed_id="SH",
            name="SH",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            gold_production=8,
        ),
    )
    return state


def _to_dynasty(session):
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty


def test_training_court_seeds_a_sincerity_token_on_a_province_card():
    state = _base_state()
    province_card(
        state, "tc", printed_id="training_court", keywords=("Court",), index=0, gold_cost=2
    )
    province_card(
        state, "target", printed_id="plain_sincerity", keywords=("Sincerity",), index=1, gold_cost=2
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("tc", RECRUIT))
    pay(session, PlayerId.P1)  # pay the base cost

    session.act(PlayerId.P1, ActivateAbility("tc"))
    pending = session.game.pending
    assert isinstance(pending, ChooseAbilityTarget) and pending.candidates == ("target",)
    session.submit(PlayerId.P1, DecisionResponse(("target",)))
    assert session.game.table.cards_by_id["target"].counters == {"sincerity": 1}


def test_training_court_seeds_nothing_without_a_token_less_sincerity_card():
    state = _base_state()
    province_card(
        state, "tc", printed_id="training_court", keywords=("Court",), index=0, gold_cost=2
    )
    province_card(
        state,
        "seeded",
        printed_id="plain_sincerity",
        keywords=("Sincerity",),
        index=1,
        gold_cost=2,
        counters={"sincerity": 1},
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("tc", RECRUIT))
    pay(session, PlayerId.P1)
    # The only Sincerity card already has a token, so the Response is never offered.
    assert ActivateAbility("tc") not in session.legal_actions(PlayerId.P1)


def test_training_court_seed_offers_every_token_less_sincerity_card():
    state = _base_state()
    province_card(
        state, "tc", printed_id="training_court", keywords=("Court",), index=0, gold_cost=2
    )
    province_card(
        state, "a", printed_id="plain_sincerity", keywords=("Sincerity",), index=1, gold_cost=2
    )
    province_card(
        state, "b", printed_id="plain_sincerity", keywords=("Sincerity",), index=2, gold_cost=2
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("tc", RECRUIT))
    pay(session, PlayerId.P1)
    session.act(PlayerId.P1, ActivateAbility("tc"))
    assert set(session.game.pending.candidates) == {"a", "b"}  # both token-less cards offered


def test_training_court_invest_lands_before_its_response_is_offered():
    """The Invest resolves inside the Recruit and the Response Step follows the whole action, so the
    Wealth token is already banked by the time the seed is on the table."""
    state = _base_state()
    province_card(
        state, "tc", printed_id="training_court", keywords=("Court",), index=0, gold_cost=2
    )
    province_card(
        state, "target", printed_id="plain_sincerity", keywords=("Sincerity",), index=1, gold_cost=2
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_dynasty(session)

    session.act(PlayerId.P1, ActivateAbility("tc", RECRUIT_WITH_INVEST))
    pay(session, PlayerId.P1)  # pay base + Invest 1
    assert session.game.table.cards_by_id["tc"].counters == {"wealth": 1}  # Invest already landed

    session.act(PlayerId.P1, ActivateAbility("tc"))
    session.submit(PlayerId.P1, DecisionResponse(("target",)))

    assert session.game.table.cards_by_id["target"].counters == {"sincerity": 1}


def test_training_court_seed_replays_and_round_trips():
    state = _base_state()
    province_card(
        state, "tc", printed_id="training_court", keywords=("Court",), index=0, gold_cost=2
    )
    province_card(
        state, "target", printed_id="plain_sincerity", keywords=("Sincerity",), index=1, gold_cost=2
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_dynasty(session)
    session.act(PlayerId.P1, ActivateAbility("tc", RECRUIT))
    pay(session, PlayerId.P1)
    session.act(PlayerId.P1, ActivateAbility("tc"))
    session.submit(PlayerId.P1, DecisionResponse(("target",)))

    restored = game_log_from_dict(json.loads(json.dumps(game_log_to_dict(session.log))))
    assert restored.replay() == session.game


def test_shrine_of_sincerity_bows_to_seed_a_province_sincerity_card():
    state = _base_state()
    put_in_play(
        state,
        L5RCard.of(
            HoldingPrint,
            id="shrine",
            name="Shrine",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            printed_id="shrine_of_sincerity",
            keywords=("Temple",),
            gold_production=2,
        ),
    )
    province_card(
        state, "target", printed_id="plain_sincerity", keywords=("Sincerity",), index=0, gold_cost=2
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_dynasty(session)  # Shrine's ability is a Dynasty action

    session.act(PlayerId.P1, ActivateAbility("shrine"))
    pending = session.game.pending
    assert isinstance(pending, ChooseAbilityTarget) and pending.candidates == ("target",)
    session.submit(PlayerId.P1, DecisionResponse(("target",)))

    assert session.game.table.cards_by_id["target"].counters == {"sincerity": 1}
    assert session.game.table.cards_by_id["shrine"].bowed  # the bow cost was paid


def test_shrine_of_sincerity_raises_a_recruit_only_its_bonus_reaches():
    state = _base_state()
    put_in_play(
        state,
        L5RCard.of(
            HoldingPrint,
            id="shrine",
            name="Shrine",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            printed_id="shrine_of_sincerity",
            keywords=("Temple",),
            gold_production=1,
        ),
    )
    province_card(
        state,
        "seeded",
        printed_id="plain_sincerity",
        keywords=("Sincerity",),
        index=0,
        gold_cost=2,
        counters={"sincerity": 1},
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_dynasty(session)
    session.game.table.cards_by_id["SH"].bow()  # the Shrine is left to pay alone

    session.act(PlayerId.P1, ActivateAbility("seeded", RECRUIT))
    pay(session, PlayerId.P1)

    assert session.game.table.cards_by_id["seeded"] in session.game.table.battlefield.cards


def test_shrine_is_not_activatable_without_a_token_less_sincerity_card():
    state = _base_state()
    put_in_play(
        state,
        L5RCard.of(
            HoldingPrint,
            id="shrine",
            name="Shrine",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            printed_id="shrine_of_sincerity",
            keywords=("Temple",),
            gold_production=2,
        ),
    )
    province_card(
        state,
        "seeded",
        printed_id="plain_sincerity",
        keywords=("Sincerity",),
        index=0,
        gold_cost=2,
        counters={"sincerity": 1},
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _to_dynasty(session)

    assert ActivateAbility("shrine") not in session.legal_actions(PlayerId.P1)
