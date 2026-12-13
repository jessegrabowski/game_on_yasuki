from dataclasses import replace

from yasuki_core import ruleset
from yasuki_core.engine.rules.rulebook.recruit import RECRUIT
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.rulebook.cycle import is_cycle
from yasuki_core.engine.rules.rulebook.dynasty_discard import DYNASTY_DISCARD, is_dynasty_discard
from yasuki_core.engine.rules.rulebook.legacy import is_legacy
from yasuki_core.engine.rules.vocabulary.actions import (
    Action,
    ActivateAbility,
    Pass,
)
from yasuki_core.engine.rules.vocabulary.decisions import ChooseAbilityTarget, ChooseCards
from yasuki_core.bots.policies import GoldRushPolicy
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import ZoneKey, ZoneRole
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.counters import WEALTH

from tests.yasuki_core.engine.builders import (
    dealt_table,
    end_phase,
    holding,
    personality,
    province_card,
    put_in_play,
    register,
)

P1 = PlayerId.P1


def _dynasty_phase(production: int = 6) -> EngineSession:
    """A session parked in the Dynasty phase, where recruits and discards are both on offer."""
    table = dealt_table()
    put_in_play(table, holding("purse", owner=P1, gold_production=production))
    session = EngineSession.start(table, P1, seed=1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)
    return session


def _choice(session: EngineSession, pool=()) -> Action:
    """The policy's choice, with ``pool`` standing in for what a Legacy search would find."""
    view = replace(session.project(P1), legacy_pool=tuple(pool))
    return GoldRushPolicy().choose(view, session.legal_actions(P1))


def test_it_buys_when_it_can_afford_to():
    session = _dynasty_phase()
    province_card(session.game, "farm", seat=P1, gold_cost=3, gold_production=2)

    assert _choice(session) == ActivateAbility("farm", RECRUIT)


def test_it_flushes_a_card_that_produces_nothing_when_it_cannot_buy():
    """Without a discard the Province stays clogged for the rest of the game."""
    session = _dynasty_phase(production=1)
    province_card(session.game, "barren", seat=P1, gold_cost=9)

    assert _choice(session) == ActivateAbility("barren", DYNASTY_DISCARD)


def test_it_flushes_a_producer_priced_beyond_what_it_can_raise():
    # The production is only worth chasing if the seat can pay for it. Raising 1 against a cost of 9
    # never gets there. Gold does not carry between turns, and the board grows only by buying, so
    # holding the card keeps a Province dead for the rest of the game.
    session = _dynasty_phase(production=1)
    province_card(session.game, "dear-farm", seat=P1, gold_cost=9, gold_production=4)

    assert _choice(session) == ActivateAbility("dear-farm", DYNASTY_DISCARD)


def test_it_buys_before_it_flushes():
    # Both are on offer, and only the purchase converts the turn's Gold into board production.
    session = _dynasty_phase()
    province_card(session.game, "barren", seat=P1, gold_cost=2, index=0)
    province_card(session.game, "farm", seat=P1, gold_cost=3, index=1, gold_production=2)

    assert _choice(session) == ActivateAbility("farm", RECRUIT)


def test_it_flushes_the_lowest_id_when_several_are_barren():
    # Ties settle on the id rather than on zone order, so a run stays reproducible.
    session = _dynasty_phase(production=1)
    # Id order deliberately matches neither end of the zone order, so taking the first or the last
    # offered discard would pick a different card.
    province_card(session.game, "mid", seat=P1, gold_cost=9, index=0)
    province_card(session.game, "alpha", seat=P1, gold_cost=9, index=1)
    province_card(session.game, "zeta", seat=P1, gold_cost=9, index=2)

    assert _choice(session) == ActivateAbility("alpha", DYNASTY_DISCARD)


def test_it_takes_legacy_ahead_of_a_purchase_when_the_pool_beats_the_board():
    session = _dynasty_phase()
    province_card(session.game, "onboard", seat=P1, gold_cost=3, gold_production=2)
    buried = holding("buried", owner=P1, keywords=("Legacy",), gold_production=5, gold_cost=3)

    assert is_legacy(_choice(session, [buried]))


def test_it_takes_legacy_over_a_board_it_cannot_pay_for():
    # A card the seat cannot buy is not an alternative to searching, so it must not set the bar the
    # pool has to clear. Benchmarking against one holds the ability back for the whole game, which
    # is what a Province jammed with an unaffordable producer does.
    session = _dynasty_phase(production=2)
    province_card(session.game, "unreachable", seat=P1, gold_cost=9, gold_production=8)
    buried = holding("buried", owner=P1, keywords=("Legacy",), gold_production=3, gold_cost=2)

    assert is_legacy(_choice(session, [buried]))


def test_it_declines_legacy_the_board_already_beats():
    session = _dynasty_phase()
    province_card(session.game, "onboard", seat=P1, gold_cost=3, gold_production=5)
    buried = holding("buried", owner=P1, keywords=("Legacy",), gold_production=2, gold_cost=3)

    assert _choice(session, [buried]) == ActivateAbility("onboard", RECRUIT)


def test_it_passes_when_its_provinces_hold_nothing_it_can_read():
    # A face-down card is not a candidate for anything: a discard is irreversible, and a seat that
    # cannot read a card cannot know it is worthless. Priced beyond reach and unaffordable either
    # way, it is still left alone.
    session = _dynasty_phase(production=1)
    for index in range(4):
        session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, index)] = ProvinceZone(owner=P1)
    province_card(session.game, "hidden", seat=P1, gold_cost=9, gold_production=4, face_up=False)

    assert _choice(session) == Pass()


def _personality(session: EngineSession, card_id: str, *, gold_cost: int, index: int = 0):
    """Put a Personality (a province card with no Gold Production at all) into a province."""
    card = register(
        session.game.table,
        personality(card_id, owner=P1, gold_cost=gold_cost),
    )
    card.turn_face_up()
    zone = ProvinceZone(owner=P1)
    zone.add(card)
    session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, index)] = zone
    return card


def test_it_buys_a_personality_when_no_holding_is_on_offer():
    """Gold it cannot turn into production is better spent on a body than left in the pool, and
    buying clears the province either way."""
    session = _dynasty_phase()
    _personality(session, "hero", gold_cost=4)

    assert _choice(session) == ActivateAbility("hero", RECRUIT)


def test_a_holding_still_outranks_an_affordable_personality():
    session = _dynasty_phase()
    _personality(session, "hero", gold_cost=5, index=0)
    province_card(session.game, "farm", seat=P1, gold_cost=3, index=1, gold_production=1)

    assert _choice(session) == ActivateAbility("farm", RECRUIT)


def test_it_flushes_every_barren_card_it_could_not_buy():
    """One choice per window, so clearing three provinces takes three of them. The seat must
    still be offered the discard after the first, or the rest sit there for the whole game."""
    session = _dynasty_phase(production=1)
    for index, card_id in enumerate(("one", "two", "three")):
        province_card(session.game, card_id, seat=P1, gold_cost=9, index=index)
    policy = GoldRushPolicy()

    flushed = []
    while True:
        choice = policy.choose(session.project(P1), session.legal_actions(P1))
        if isinstance(choice, Pass):
            break
        assert is_dynasty_discard(choice)
        flushed.append(choice.card_id)
        session.act(P1, choice)

    assert sorted(flushed) == ["one", "three", "two"]


# --- activated abilities -------------------------------------------------------------------------


def _economy_phase(production: int = 8) -> EngineSession:
    """An Action-phase session holding only a producer to pay with, so the ability under test is the
    only one the policy is weighing. The Action Phase is the only round permitting Open actions,
    which every economy ability here is."""
    table = dealt_table()
    put_in_play(table, holding("purse", owner=P1, gold_production=production))
    return EngineSession.start(table, P1, seed=1, ruleset=ruleset.SHATTERED_EMPIRE)


def _action_phase(production: int = 8, farm_gp: int = 1) -> EngineSession:
    """An Action-phase session where P1 also holds Modest Farm."""
    session = _economy_phase(production)
    put_in_play(
        session.game,
        holding(
            "mf", owner=P1, printed_id="modest_farm", keywords=("Farm",), gold_production=farm_gp
        ),
    )
    return session


def test_it_activates_modest_farm_for_a_farm_it_can_reach():
    session = _action_phase()
    province_card(session.game, "barn", seat=P1, gold_cost=3, gold_production=2, keywords=("Farm",))

    assert _choice(session) == ActivateAbility("mf")


def test_it_leaves_modest_farm_alone_for_a_target_that_would_refill_face_down():
    """Only a Farm target is granted Renew, and only Renew refills the vacated Province face-up.
    Recruiting anything else early spends Modest Farm's Gold to go down to three live Provinces for
    the rest of the turn."""
    session = _action_phase()
    province_card(session.game, "market", seat=P1, gold_cost=3, gold_production=4)

    assert ActivateAbility("mf") in session.legal_actions(P1)  # the engine offers it
    assert _choice(session) == Pass()  # the policy declines


def test_it_leaves_modest_farm_alone_when_its_own_yield_is_what_would_pay():
    # Modest Farm bows itself as the cost, so the Farm costing exactly the board's reach is out of
    # reach by its own yield. Counting that yield would activate into an unpayable recruit.
    session = _action_phase(production=3, farm_gp=1)
    province_card(session.game, "barn", seat=P1, gold_cost=4, gold_production=2, keywords=("Farm",))

    assert _choice(session) == Pass()


def test_it_never_activates_an_ability_it_has_no_model_for():
    """A policy cannot read what a card does, so an unmodelled ability is left alone rather than
    guessed at. Moto Traders draws a card, which these policies price at nothing, and is given
    the lower id so that passing it over is the model talking and not the tie-break."""
    session = _action_phase()
    put_in_play(
        session.game,
        holding("aa", owner=P1, printed_id="moto_traders", gold_production=1),
    )
    province_card(session.game, "barn", seat=P1, gold_cost=3, gold_production=2, keywords=("Farm",))
    offered = session.legal_actions(P1)

    assert ActivateAbility("aa") in offered  # the engine offers it
    assert GoldRushPolicy().choose(session.project(P1), offered) == ActivateAbility("mf")


def _millet_session(purse: int, cost: int) -> EngineSession:
    """P1 holding Millet Farm and a straight Farm to give its bonus to, against a Province card
    priced at ``cost``."""
    session = _action_phase(production=purse)
    put_in_play(
        session.game,
        holding("mill", owner=P1, printed_id="millet_farm", keywords=("Farm",), gold_production=1),
    )
    province_card(session.game, "market", seat=P1, gold_cost=cost, gold_production=3)
    return session


def test_it_gives_millet_farms_bonus_when_it_puts_a_card_in_reach():
    # Nine straight Gold, and Millet Farm bows one of it away to add two: eleven, which is what the
    # card costs and what the board could not otherwise reach.
    session = _millet_session(purse=8, cost=11)

    assert _choice(session) == ActivateAbility("mill")


def test_it_declines_millet_farms_bonus_when_the_seat_could_already_pay():
    """The grant expires at end of turn, so spending a bow on Gold the seat already had is a bow
    thrown away. Millet Farm bows itself out of the pool to give it."""
    session = _millet_session(purse=8, cost=4)

    assert ActivateAbility("mill") in session.legal_actions(P1)
    assert _choice(session) != ActivateAbility("mill")


def test_it_targets_the_farm_over_a_larger_producer():
    """Renew is what makes the ability pay, and only a Farm target receives it, so the Farm wins
    even against a Holding that produces more."""
    session = _action_phase()
    province_card(session.game, "barn", seat=P1, gold_cost=3, gold_production=1, keywords=("Farm",))
    province_card(session.game, "market", seat=P1, gold_cost=4, gold_production=5, index=1)
    request = ChooseAbilityTarget(seat=P1, candidates=("market", "barn"), source_card_id="mf")

    assert GoldRushPolicy().decide(request, session.project(P1)).choices == ("barn",)


def test_it_gives_millet_farms_bonus_to_a_farm_still_able_to_use_it():
    """The bonus is only collected by bowing the Farm that receives it, so a bowed Farm is the one
    candidate that wastes it outright."""
    session = _action_phase()
    put_in_play(
        session.game,
        holding("mill", owner=P1, printed_id="millet_farm", keywords=("Farm",), gold_production=1),
    )
    session.game.table.cards_by_id["mf"].bow()
    request = ChooseAbilityTarget(seat=P1, candidates=("mf", "mill"), source_card_id="mill")

    assert GoldRushPolicy().decide(request, session.project(P1)).choices == ("mill",)


def test_it_takes_the_first_candidate_for_a_card_whose_hint_names_no_target_rule():
    """Harvested Land is modelled well enough to be activated and not well enough to be aimed, and
    the two halves of a hint are independent. An unaimed one must not fall back to answering
    nothing."""
    session = _economy_phase()
    put_in_play(
        session.game,
        holding("hl", owner=P1, printed_id="harvested_land", keywords=("Farm",), gold_production=2),
    )
    province_card(session.game, "barn", seat=P1, gold_cost=3, gold_production=2)
    request = ChooseAbilityTarget(seat=P1, candidates=("barn", "purse"), source_card_id="hl")

    assert GoldRushPolicy().decide(request, session.project(P1)).choices == ("barn",)


def _straighten_request(target_id: str) -> ChooseCards:
    return ChooseCards(
        seat=P1,
        candidates=("mf",),
        minimum=0,
        maximum=1,
        resolver="modest_farm_straighten",
        source_id=target_id,
    )


def test_it_keeps_modest_farm_when_straightening_the_target_buys_nothing():
    """Modest Farm straightens every turn its owner's begins, so each one is another out-of-sequence
    recruit. Trading that engine for one turn of a straight target is only worth it when that turn
    buys something."""
    session = _action_phase()
    barn = province_card(
        session.game, "barn", seat=P1, gold_cost=3, gold_production=2, keywords=("Farm",)
    )
    put_in_play(session.game, barn)
    barn.bow()  # a recruit enters play bowed, which is what the sacrifice would undo
    session.game.table.cards_by_id["mf"].bow()  # bowed as the ability's cost

    response = GoldRushPolicy().decide(_straighten_request("barn"), session.project(P1))

    assert response.choices == ()


def test_it_sacrifices_modest_farm_when_the_straightened_target_unlocks_a_purchase():
    session = _action_phase(production=2)
    barn = province_card(
        session.game, "barn", seat=P1, gold_cost=2, gold_production=3, keywords=("Farm",)
    )
    put_in_play(session.game, barn)
    barn.bow()
    session.game.table.cards_by_id["mf"].bow()
    # Out of reach of the two straight Gold on the board, within reach of it plus the Farm's three.
    province_card(session.game, "dear", seat=P1, gold_cost=4, gold_production=4, index=1)

    response = GoldRushPolicy().decide(_straighten_request("barn"), session.project(P1))

    assert response.choices == ("mf",)


def test_it_declines_when_the_only_affordable_target_is_not_the_farm():
    """The engine offers the ability once *any* Holding is within reach. The policy wants the Farm
    within reach, and Modest Farm's own forfeited yield is exactly the gap between the two. Reading
    the board's reach without that subtraction activates into a non-Farm target."""
    session = _action_phase(production=3, farm_gp=1)
    province_card(session.game, "barn", seat=P1, gold_cost=4, gold_production=2, keywords=("Farm",))
    province_card(session.game, "market", seat=P1, gold_cost=3, gold_production=2, index=1)

    assert ActivateAbility("mf") in session.legal_actions(P1)  # the Market keeps it on offer
    assert _choice(session) != ActivateAbility("mf")


def test_it_declines_millet_farms_bonus_when_every_other_farm_is_already_bowed():
    """A bowed Farm cannot be bowed again to collect the bonus, so the grant would expire unspent.
    Even though the Gold it would add is exactly what the Market is out of reach by, the purse
    carries the Gold the bowed Farm no longer does, so the only thing separating this from the case
    above is which Farm can still be bowed."""
    session = _millet_session(purse=9, cost=11)
    session.game.table.cards_by_id["mf"].bow()

    assert ActivateAbility("mill") in session.legal_actions(P1)
    assert _choice(session) != ActivateAbility("mill")


def _fortification(session: EngineSession, card_id: str, index: int):
    """A six-for-six Holding that is not a Farm, so recruiting it refills its Province face-down."""
    return province_card(
        session.game,
        card_id,
        seat=P1,
        gold_cost=6,
        gold_production=6,
        keywords=("Fortification",),
        index=index,
    )


def test_it_takes_a_non_farm_that_chains_into_a_second_producer():
    """Destroying Modest Farm straightens what it recruited, so the first Fortification's six Gold
    pays for the second. Eight Gold on the board could not have done this alone."""
    session = _action_phase(production=6, farm_gp=1)
    put_in_play(
        session.game,
        holding("mf2", owner=P1, printed_id="modest_farm", keywords=("Farm",), gold_production=1),
    )
    _fortification(session, "fort0", 0)
    _fortification(session, "fort1", 1)

    assert _choice(session) == ActivateAbility("mf")


def test_it_declines_a_non_farm_with_nothing_on_the_other_side_of_it():
    # The same Fortification, alone: recruiting it early spends Modest Farm's Gold and turns its
    # Province face-down, and the straightened six Gold has nothing left to buy.
    session = _action_phase(production=6, farm_gp=1)
    _fortification(session, "fort0", 0)

    assert ActivateAbility("mf") in session.legal_actions(P1)
    assert _choice(session) != ActivateAbility("mf")


def test_it_declines_a_chain_whose_target_barely_beats_the_farm_it_spends():
    """A two-Gold target chains as readily as a six-Gold one, and is not worth the Province turning
    face-down for the rest of the turn, so the target has to be worth several Modest Farms."""
    session = _action_phase(production=6, farm_gp=1)
    province_card(session.game, "shop", seat=P1, gold_cost=2, gold_production=2, index=0)
    province_card(session.game, "next", seat=P1, gold_cost=5, gold_production=2, index=1)

    assert ActivateAbility("mf") in session.legal_actions(P1)
    assert _choice(session) != ActivateAbility("mf")


def test_it_declines_a_chain_that_only_unlocks_a_card_producing_nothing():
    """The chain has to end in production. Spending Modest Farm and a face-up Province to reach a
    Personality a turn earlier converts a permanent producer into a body."""
    session = _action_phase(production=6, farm_gp=1)
    _fortification(session, "fort0", 0)
    _personality(session, "hero", gold_cost=4, index=1)

    assert ActivateAbility("mf") in session.legal_actions(P1)
    assert _choice(session) != ActivateAbility("mf")


def _harvested_land_session(farms: int) -> EngineSession:
    """P1 holding Harvested Land beside ``farms`` straight Farms for its grant to land on."""
    session = _economy_phase()
    put_in_play(
        session.game,
        holding("hl", owner=P1, printed_id="harvested_land", keywords=("Farm",), gold_production=2),
    )
    for index in range(farms):
        put_in_play(
            session.game, holding(f"f{index}", owner=P1, keywords=("Farm",), gold_production=1)
        )
    return session


def test_it_spends_harvested_land_when_the_raise_beats_its_own_yield():
    # Eight, two and three straight: thirteen. It destroys its own two to add one to each of the
    # three Farms, which is fourteen: what the card costs.
    session = _harvested_land_session(farms=3)
    province_card(session.game, "keep", seat=P1, gold_cost=14, gold_production=2)

    assert _choice(session) == ActivateAbility("hl")


def test_it_keeps_harvested_land_when_too_few_farms_collect_the_grant():
    """The Holding is destroyed to give the grant, so a board with fewer Farms than its own yield
    hands back less Gold than it took away."""
    session = _harvested_land_session(farms=1)
    province_card(session.game, "keep", seat=P1, gold_cost=12, gold_production=2)

    assert ActivateAbility("hl") in session.legal_actions(P1)  # the engine offers it
    assert _choice(session) == Pass()  # the policy declines


def _rural_market_session(farm_gp: int, cost: int) -> EngineSession:
    """P1 holding Rural Market with a Wealth token to spend, and a bowed Farm to straighten."""
    session = _economy_phase()
    put_in_play(
        session.game,
        holding(
            "rm",
            owner=P1,
            printed_id="rural_market",
            keywords=("Farm", "Market"),
            counters={WEALTH.key: 1},
        ),
    )
    farm = put_in_play(
        session.game, holding("barn", owner=P1, keywords=("Farm",), gold_production=farm_gp)
    )
    farm.bow()
    province_card(session.game, "keep", seat=P1, gold_cost=cost, gold_production=2)
    return session


def test_it_spends_a_wealth_token_to_straighten_a_farm_that_buys_something():
    # Eight straight and a Wealth token worth one: nine. Straightening the Farm adds four and the
    # token spends one of Rural Market's own, which reaches the twelve the card costs.
    session = _rural_market_session(farm_gp=4, cost=12)

    assert _choice(session) == ActivateAbility("rm")


def test_it_keeps_the_wealth_token_when_the_straightened_farm_buys_nothing():
    session = _rural_market_session(farm_gp=4, cost=20)

    assert ActivateAbility("rm") in session.legal_actions(P1)  # the engine offers it
    assert _choice(session) == Pass()  # the policy declines


def test_it_straightens_the_largest_bowed_farm():
    """Every candidate is bowed, so the only thing separating them is what bowing them again
    raises."""
    session = _rural_market_session(farm_gp=1, cost=12)
    big = put_in_play(
        session.game, holding("silo", owner=P1, keywords=("Farm",), gold_production=5)
    )
    big.bow()
    request = ChooseAbilityTarget(seat=P1, candidates=("barn", "silo"), source_card_id="rm")

    assert GoldRushPolicy().decide(request, session.project(P1)).choices == ("silo",)


def _ichiba_session(port_bowed: bool, cost: int) -> EngineSession:
    """P1 holding Ichiba District and one Port for its grant."""
    session = _economy_phase()
    put_in_play(
        session.game,
        holding(
            "ich", owner=P1, printed_id="ichiba_district", keywords=("Market",), gold_production=1
        ),
    )
    port = put_in_play(
        session.game, holding("dock", owner=P1, keywords=("Port",), gold_production=2)
    )
    if port_bowed:
        port.bow()
    province_card(session.game, "keep", seat=P1, gold_cost=cost, gold_production=2)
    return session


def test_it_banishes_a_card_to_raise_a_port_within_reach():
    # Eleven straight, and the grant makes twelve, which is what the card costs. The banished card
    # costs no Gold, so nothing is weighed against it.
    session = _ichiba_session(port_bowed=False, cost=12)

    assert _choice(session) == ActivateAbility("ich")


def test_it_declines_ichiba_district_when_the_port_is_already_bowed():
    """A bowed Port has produced already and cannot be bowed again, so the grant lands somewhere it
    can never be collected from this turn."""
    session = _ichiba_session(port_bowed=True, cost=10)

    assert ActivateAbility("ich") in session.legal_actions(P1)  # the engine offers it
    assert _choice(session) == Pass()  # the policy declines


def _verdant_wilds_session(bowed_gp: int, cost: int) -> EngineSession:
    """P1 holding Verdant Wilds and one bowed producer it could straighten."""
    session = _economy_phase()
    put_in_play(
        session.game,
        holding(
            "vw", owner=P1, printed_id="verdant_wilds", keywords=("Forest",), gold_production=5
        ),
    )
    bowed = put_in_play(session.game, holding("mine", owner=P1, gold_production=bowed_gp))
    bowed.bow()
    province_card(session.game, "keep", seat=P1, gold_cost=cost, gold_production=2)
    return session


def test_it_bows_verdant_wilds_only_for_a_bigger_producer():
    # Thirteen straight. It bows its own five away to straighten a seven, which is fifteen.
    session = _verdant_wilds_session(bowed_gp=7, cost=15)

    assert _choice(session) == ActivateAbility("vw")


def test_it_declines_verdant_wilds_for_a_producer_smaller_than_itself():
    session = _verdant_wilds_session(bowed_gp=3, cost=14)

    assert ActivateAbility("vw") in session.legal_actions(P1)  # the engine offers it
    assert _choice(session) == Pass()  # the policy declines


def _opening(*productions: int) -> EngineSession:
    """A session on P1's opening turn in the Action phase, one face-up Province card per
    production. Cycle is on offer here and nowhere else."""
    session = EngineSession.start(dealt_table(), P1, seed=1, ruleset=ruleset.SHATTERED_EMPIRE)
    for index, production in enumerate(productions):
        province_card(session.game, f"pv{index}", seat=P1, gold_production=production, index=index)
    return session


def _opening_view(session: EngineSession, deck: int = 1):
    """P1's opening view with ``deck`` stand-in cards left in the dynasty deck, which is what makes
    a redraw worth taking."""
    return replace(
        session.project(P1),
        dynasty_deck=tuple(holding(f"deck{index}", owner=P1) for index in range(deck)),
    )


def test_it_cycles_when_a_province_card_produces_nothing():
    """Cycle is the policy's first preference and its cheapest: the first turn only, no cost, and it
    reshapes the opening every later choice is made against."""
    session = _opening(0, 2)

    assert is_cycle(GoldRushPolicy().choose(_opening_view(session), session.legal_actions(P1)))


def test_it_declines_cycle_when_every_province_card_produces():
    session = _opening(2, 3)

    chosen = GoldRushPolicy().choose(_opening_view(session), session.legal_actions(P1))

    assert not is_cycle(chosen)


def test_it_declines_cycle_with_an_empty_dynasty_deck():
    """A redraw with nothing left to draw hands the same cards straight back."""
    session = _opening(0, 0)

    chosen = GoldRushPolicy().choose(_opening_view(session, deck=0), session.legal_actions(P1))

    assert not is_cycle(chosen)


def test_it_bins_exactly_the_barren_cards_when_asked_what_to_cycle():
    """The answer behind the action: it puts back what its Dynasty Discard would flush and nothing
    else, so the cheap producers a first turn's gold can actually buy stay on the board."""
    session = _opening(0, 2, 0)
    request = ChooseCards(
        seat=P1,
        candidates=("pv0", "pv1", "pv2"),
        minimum=0,
        maximum=3,
        resolver="cycle",
    )

    response = GoldRushPolicy().decide(request, _opening_view(session))

    assert response.choices == ("pv0", "pv2")


def test_it_answers_a_choice_of_several_targets_with_that_many():
    request = ChooseAbilityTarget(
        seat=P1, candidates=("a", "b", "c"), source_card_id="spell", minimum=2, maximum=2
    )

    answer = GoldRushPolicy().decide(request, view=None)

    assert request.accepts(answer)
