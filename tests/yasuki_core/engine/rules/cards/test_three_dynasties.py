import pytest

from yasuki_core import ruleset
from yasuki_core.engine import ops
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.abilities.activation import action_targets
from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.abilities.idioms import register_event_entry
from yasuki_core.engine.rules.abilities.model import Ability
from yasuki_core.engine.rules.attack_effects import effective_strength
from yasuki_core.engine.rules.board.queries import personalities_in_play
from yasuki_core.engine.rules.effects import (
    Banish,
    Destroy,
    Discard,
    Fear,
    GainHonor,
    GrantModifier,
    MoveToDeck,
    MoveToHand,
    PlaceInProvince,
    PlaceOnDeck,
    PutIntoPlay,
    RangedAttack,
)
from yasuki_core.engine.rules.gold.producers import reachable_gold
from yasuki_core.engine.rules.rulebook.terrain import TERRAIN_KEYWORD_ENTRY
from yasuki_core.engine.rules.stats.calculation import effective_stat
from yasuki_core.engine.rules.stats.card_values import effective_province_strength
from yasuki_core.engine.rules.triggers import answered_action, pay_costs, resolve_effects
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.actions import (
    ActionTiming,
    ActivateAbility,
    DeclareAttack,
    Pass,
    PlayInterrupt,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import ChooseCards, DecisionResponse
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Stat
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import DeckKey, TableState, ZoneKey, ZoneRole
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import AttachmentType, Side
from yasuki_core.game_pieces.prints import (
    ActionPrint,
    EventPrint,
    FatePrint,
    RingPrint,
    SenseiPrint,
)

from tests.yasuki_core.engine.builders import (
    attachment,
    combat_segment,
    end_phase,
    end_turn,
    fate_card,
    holding,
    personality,
    province_card,
    put_in_play,
    register,
    stronghold,
)
from tests.yasuki_core.engine.rules.conftest import probe_ability

P1, P2 = PlayerId.P1, PlayerId.P2


def _peddler_game(*, other_production: int = 0, cards_in_deck: int = 1) -> EngineSession:
    """The Peddler in play, with an ordinary Holding beside it making ``other_production``."""
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        holding("peddler", owner=P1, printed_id="traveling_peddler", gold_production=2),
    )
    if other_production:
        put_in_play(state, holding("farm", owner=P1, gold_production=other_production))
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        register(state, fate_card(f"fd{i}", P1)) for i in range(cards_in_deck)
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.THREE_DYNASTIES)


def _hand(session: EngineSession) -> list[str]:
    return [card.id for card in session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards]


def test_the_peddler_bows_and_pays_three_gold_to_draw():
    session = _peddler_game(other_production=3)

    session.act(P1, ActivateAbility("peddler"))
    session.submit(P1, DecisionResponse(("farm",)))  # bow the farm for its 3 gold

    assert _hand(session) == ["fd0"]
    assert session.game.table.cards_by_id["peddler"].bowed


def test_the_peddler_cannot_fund_its_own_cost_by_bowing_itself():
    """The cost bows the Peddler, so the 2 Gold it could otherwise produce is already spent. Its
    production and the farm's reach 3 between them, but only the farm's is really available."""
    session = _peddler_game(other_production=1)

    assert reachable_gold(session.game, P1, session.game.table.cards_by_id["peddler"]) == 3

    assert ActivateAbility("peddler") not in session.legal_actions(P1)


def test_a_producer_the_cost_leaves_alone_still_pays_for_it():
    """The exclusion is the bowed card alone. Every other producer counts as it always did."""
    session = _peddler_game(other_production=3)

    assert ActivateAbility("peddler") in session.legal_actions(P1)


def test_gold_already_in_the_pool_pays_for_the_peddler():
    """The exclusion takes the Peddler out of the producers it could bow, not out of the gold the
    seat is already holding. A pool that covers the cost needs no producer at all."""
    session = _peddler_game()
    session.game.add_gold(P1, 3)

    assert ActivateAbility("peddler") in session.legal_actions(P1)

    session.act(P1, ActivateAbility("peddler"))
    session.submit(P1, DecisionResponse(()))  # no producer to bow; the pool covers it

    assert _hand(session) == ["fd0"]
    assert session.game.gold[P1] == 0


FATE = DeckKey(P1, Side.FATE)


def _harvesters_game() -> EngineSession:
    """Bamboo Harvesters as the deal leaves it, bowed in the play of P2, who went second, with a
    Province on each side."""
    state = TableState.empty_two_seat()
    for seat in (P1, P2):
        put_in_play(state, stronghold(seat, province_strength=6))
        province_card(state, f"{seat.name}-prov", seat=seat, index=0)
    put_in_play(state, holding("harvesters", owner=P2, printed_id="bamboo_harvesters"))
    state.cards_by_id["harvesters"].bow()
    return EngineSession.start(state, P1, ruleset=ruleset.THREE_DYNASTIES)


def test_bamboo_harvesters_stays_bowed_through_its_controllers_first_turn():
    session = _harvesters_game()
    harvesters = session.game.table.cards_by_id["harvesters"]

    end_turn(session)
    assert session.game.active is P2 and harvesters.bowed

    end_turn(session)
    end_turn(session)
    assert session.game.active is P2 and not harvesters.bowed


def test_bamboo_harvesters_gives_its_controllers_provinces_2_strength():
    game = _harvesters_game().game

    mine = effective_province_strength(game, ZoneKey(P2, ZoneRole.PROVINCE, 0))
    theirs = effective_province_strength(game, ZoneKey(P1, ZoneRole.PROVINCE, 0))

    assert (mine, theirs) == (8, 6)


def _shadows_game(deck: tuple[str, ...] = ("a", "b", "c", "d", "e")) -> EngineSession:
    """P1 holding Banish All Shadows, an unbowed Monk, a Shugenja, a plain Bushi, and a Fate deck
    reading ``deck`` from the top."""
    state = TableState.empty_two_seat()
    put_in_play(state, personality("monk", keywords=("Monk",)))
    put_in_play(state, personality("priest", keywords=("Shugenja",)))
    put_in_play(state, personality("bushi"))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                FatePrint,
                id="shadows",
                name="Banish All Shadows",
                printed_id="banish_all_shadows",
                side=Side.FATE,
                owner=P1,
                gold_cost=0,
                keywords=("Void", "Kiho"),
            ),
        )
    )
    state.decks[FATE].cards = [
        register(state, fate_card(card_id, P1)) for card_id in reversed(deck)
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.THREE_DYNASTIES)


def _fate_deck(session: EngineSession) -> list[str]:
    return [card.id for card in reversed(session.game.table.decks[FATE].cards)]


def test_banish_all_shadows_targets_monks_and_shugenja():
    session = _shadows_game()
    session.act(P1, PlayStrategy("shadows"))

    assert session.game.pending.candidates == ("monk", "priest")


def test_banish_all_shadows_looks_at_nothing_when_its_target_is_already_bowed():
    session = _shadows_game()
    session.game.table.cards_by_id["monk"].bow()
    session.act(P1, PlayStrategy("shadows"))

    session.submit(P1, DecisionResponse(("monk",)))

    assert session.game.pending is None
    assert _fate_deck(session) == ["a", "b", "c", "d", "e"]


def test_banish_all_shadows_takes_one_of_four_and_shuffles():
    session = _shadows_game()
    session.act(P1, PlayStrategy("shadows"))
    session.submit(P1, DecisionResponse(("monk",)))
    pending = session.game.pending
    assert isinstance(pending, ChooseCards) and pending.candidates == ("a", "b", "c", "d")
    assert session.game.table.cards_by_id["monk"].bowed

    session.submit(P1, DecisionResponse(("c",)))

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert [card.id for card in hand] == ["c"]
    assert sorted(_fate_deck(session)) == ["a", "b", "d", "e"]
    assert session.game.look is None
    assert session.game.pending is None
    assert session.log.replay() == session.game


ATTACKER, DEFENDER = PlayerId.P1, PlayerId.P2


# The Province the battle is fought at, stated rather than read back off the attack: a card that
# strengthened the wrong slot would look right against a bound it derived the same way.
BATTLED_PROVINCE = ZoneKey(DEFENDER, ZoneRole.PROVINCE, 0)
SPARED_PROVINCE = ZoneKey(DEFENDER, ZoneRole.PROVINCE, 1)


def _outer_walls_battle(*, present: bool, provinces: int = 1) -> EngineSession:
    """The Combat Segment of a battle at the Defender's first Province, with Outer Walls in the
    Attacker's hand and the Attacker standing at the battlefield or not."""
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(DEFENDER, province_strength=4))
    province_card(state, "atk-prov0", seat=ATTACKER, index=0)
    for index in range(provinces):
        province_card(state, f"def-prov{index}", seat=DEFENDER, index=index)
    put_in_play(state, personality("hero", owner=ATTACKER, force=3))
    put_in_play(state, personality("guard", owner=DEFENDER, force=1))
    state.zones[ZoneKey(ATTACKER, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="walls",
                name="Outer Walls",
                printed_id="outer_walls",
                side=Side.FATE,
                owner=ATTACKER,
            ),
        )
    )
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.THREE_DYNASTIES)
    end_phase(session)
    session.act(ATTACKER, DeclareAttack())
    session.submit(ATTACKER, DecisionResponse(("hero@0",)))
    session.submit(DEFENDER, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    session.act(DEFENDER, Pass())
    session.act(ATTACKER, Pass())  # into the Combat Segment
    if not present:
        ops.return_home(session.game.table, session.game.table.cards_by_id["hero"])
    session.act(DEFENDER, Pass())
    return session


def _play_walls(session: EngineSession) -> None:
    session.act(ATTACKER, PlayStrategy("walls"))


def test_outer_walls_strengthens_the_province_the_battle_is_at():
    """And only that one: "its province" is the current battlefield's, so the Defender's other
    Province is no stronger for the attack having reached one of them."""
    session = _outer_walls_battle(present=True, provinces=2)
    battled = effective_province_strength(session.game, BATTLED_PROVINCE)
    spared = effective_province_strength(session.game, SPARED_PROVINCE)

    _play_walls(session)

    assert effective_province_strength(session.game, BATTLED_PROVINCE) == battled + 3
    assert effective_province_strength(session.game, SPARED_PROVINCE) == spared


def test_outer_walls_grants_nothing_at_a_battlefield_at_no_province():
    """ "Its province" names the current battlefield's, and a battlefield not associated with any
    Province has none to strengthen."""
    session = _outer_walls_battle(present=True)
    session.game.attack.amend(0, province=None)
    before = effective_province_strength(session.game, BATTLED_PROVINCE)

    _play_walls(session)

    assert effective_province_strength(session.game, BATTLED_PROVINCE) == before


def test_outer_walls_is_played_with_no_units_at_the_battlefield():
    """The card's own clause, "Even if you control no units at the current battlefield," is the
    Absent designator in longhand, and it is the whole of what gets the action taken."""
    session = _outer_walls_battle(present=False)

    assert PlayStrategy("walls") in session.legal_actions(ATTACKER)


RANGED_PROBE = "probe_open_ranged_3_an_enemy"

RANGED_ABILITY = Ability(
    timings=(ActionTiming.OPEN,),
    label="Open: Ranged 3 Attack a target enemy Personality",
    cost=no_cost,
    targets=lambda game, node, source: [
        card.id for card in personalities_in_play(game) if card.owner is not source.owner
    ],
    effects=lambda game, node, source, target: [RangedAttack(3, target.id, source.owner)],
)


def test_outer_walls_takes_2_strength_off_a_ranged_attack_whose_target_was_chosen():
    with probe_ability(RANGED_PROBE, RANGED_ABILITY):
        state = TableState.empty_two_seat()
        put_in_play(state, personality("shot", owner=P1, force=2))
        put_in_play(state, personality("archer", owner=P2, printed_id=RANGED_PROBE))
        walls = L5RCard.of(
            ActionPrint,
            id="walls",
            name="Outer Walls",
            printed_id="outer_walls",
            side=Side.FATE,
            owner=P1,
        )
        state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, walls))
        session = EngineSession.start(state, P2, ruleset=ruleset.THREE_DYNASTIES)
        session.act(P2, ActivateAbility("archer"))
        session.submit(P2, DecisionResponse(("shot",)))

        session.act(P1, PlayInterrupt("walls"))

        table = session.game.table
        assert "shot" in {card.id for card in table.battlefield.cards}
        assert walls in table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards


def test_the_bonus_wears_off_when_the_turn_ends():
    """The card gives no duration, so the bonus lasts to the end of the turn (CR, Duration of
    Effects). A Province left permanently stronger would be a different card."""
    session = _outer_walls_battle(present=True)
    before = effective_province_strength(session.game, BATTLED_PROVINCE)
    _play_walls(session)

    end_turn(session)

    assert effective_province_strength(session.game, BATTLED_PROVINCE) == before


def _ring(card_id: str) -> L5RCard:
    return L5RCard.of(
        RingPrint, id=card_id, printed_id=card_id, name=card_id, side=Side.FATE, owner=P1
    )


def _shrine_game(*, ring_in: str | None, cards_in_hand: int = 1) -> EngineSession:
    """Shinsei's Shrine in play, a Ring in the Fate deck or discard pile, and a hand to discard."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("shrine", owner=P1, printed_id="shinseis_shrine_experienced"))
    state.decks[FATE].cards = [register(state, fate_card("fd0", P1))]
    if ring_in == "deck":
        state.decks[FATE].cards.append(register(state, _ring("ring")))
    if ring_in == "discard":
        state.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(register(state, _ring("ring")))
    for index in range(cards_in_hand):
        state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, fate_card(f"h{index}", P1)))
    return EngineSession.start(state, P1, ruleset=ruleset.THREE_DYNASTIES)


@pytest.mark.parametrize("ring_in", ["deck", "discard"])
def test_shinseis_shrine_discards_a_card_to_put_a_ring_in_hand(ring_in):
    session = _shrine_game(ring_in=ring_in)

    session.act(P1, ActivateAbility("shrine"))
    session.submit(P1, DecisionResponse(("ring",)))

    discard = session.game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
    assert _hand(session) == ["ring"]
    assert [card.id for card in discard] == ["h0"]
    assert session.game.table.cards_by_id["shrine"].bowed


def test_shinseis_shrine_needs_a_card_to_discard():
    session = _shrine_game(ring_in="deck", cards_in_hand=0)

    assert ActivateAbility("shrine") not in session.legal_actions(P1)


def test_shinseis_shrine_search_may_be_failed_by_choice():
    session = _shrine_game(ring_in="deck")

    session.act(P1, ActivateAbility("shrine"))
    session.submit(P1, DecisionResponse(()))

    assert session.game.pending is None
    assert "ring" in [card.id for card in session.game.table.decks[FATE].cards]


def test_shinseis_shrine_finding_no_ring_still_costs_the_discard():
    session = _shrine_game(ring_in=None)

    session.act(P1, ActivateAbility("shrine"))

    discard = session.game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
    assert session.game.pending is None
    assert [card.id for card in discard] == ["h0"]
    assert session.game.table.cards_by_id["shrine"].bowed


def _gift_game(*, owner: PlayerId) -> EngineSession:
    """The Daimyo's Gift in ``owner``'s play on that seat's Dynasty Phase, with a face-down card in
    its first Province and a face-up one in its second. P1 went first."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("gift", owner=owner, printed_id="the_daimyos_gift_experienced_2"))
    province_card(state, "hidden", seat=owner, index=0)
    province_card(state, "shown", seat=owner, index=1)
    session = EngineSession.start(state, P1, ruleset=ruleset.THREE_DYNASTIES)
    if owner is P2:
        end_turn(session)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    session.game.table.cards_by_id["hidden"].turn_face_down()
    return session


def test_the_daimyos_gift_turns_a_card_in_the_target_province_face_up_while_bowed():
    session = _gift_game(owner=P2)
    session.game.table.cards_by_id["gift"].bow()
    province = ZoneKey(P2, ZoneRole.PROVINCE, 0)

    session.act(P2, ActivateAbility("gift", "courtesy"))
    assert province.token in session.game.pending.candidates
    session.submit(P2, DecisionResponse((province.token,)))

    assert session.game.table.cards_by_id["hidden"].face_up
    assert action_targets(answered_action(session.game)) == (province.token,)


def test_the_daimyos_gift_may_target_a_province_with_no_card_to_turn():
    session = _gift_game(owner=P2)

    session.act(P2, ActivateAbility("gift", "courtesy"))
    session.submit(P2, DecisionResponse((ZoneKey(P2, ZoneRole.PROVINCE, 1).token,)))

    assert session.game.pending is None
    assert not session.game.table.cards_by_id["hidden"].face_up


def test_the_daimyos_gift_has_no_courtesy_for_the_player_who_went_first():
    session = _gift_game(owner=P1)

    assert ActivateAbility("gift", "courtesy") not in session.legal_actions(P1)


def test_the_daimyos_gift_bows_to_gain_one_honor():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("gift", owner=P1, printed_id="the_daimyos_gift_experienced_2"))
    session = EngineSession.start(state, P1, ruleset=ruleset.THREE_DYNASTIES)
    honor = session.game.table.seats[P1].honor

    session.act(P1, ActivateAbility("gift", "honor"))

    assert session.game.table.seats[P1].honor == honor + 1
    assert session.game.table.cards_by_id["gift"].bowed


register_event_entry("amaterasu_probe_event")


def _amaterasu_game(*, events_discarded: int = 1) -> EngineSession:
    """Shrine to Amaterasu in play, a card in P1's first Province, and Events in its discard."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("shrine", owner=P1, printed_id="shrine_to_amaterasu"))
    province_card(state, "old", seat=P1, index=0)
    for index in range(events_discarded):
        event = L5RCard.of(
            EventPrint,
            id=f"event{index}",
            printed_id="amaterasu_probe_event",
            name="Event",
            side=Side.DYNASTY,
            owner=P1,
        )
        state.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)].add(register(state, event))
    return EngineSession.start(state, P1, ruleset=ruleset.THREE_DYNASTIES)


def _zone_ids(session: EngineSession, role: ZoneRole, idx: int | None = None) -> list[str]:
    return [card.id for card in session.game.table.zones[ZoneKey(P1, role, idx)].cards]


def test_shrine_to_amaterasu_refills_the_target_province_with_a_discarded_event_face_up():
    session = _amaterasu_game()

    session.act(P1, ActivateAbility("shrine"))
    session.submit(P1, DecisionResponse((ZoneKey(P1, ZoneRole.PROVINCE, 0).token,)))
    session.submit(P1, DecisionResponse(("event0",)))

    assert _zone_ids(session, ZoneRole.PROVINCE, 0) == ["event0"]
    assert session.game.table.cards_by_id["event0"].face_up
    assert _zone_ids(session, ZoneRole.DYNASTY_DISCARD) == ["old"]
    assert _zone_ids(session, ZoneRole.DYNASTY_BANISH) == ["shrine"]


def test_shrine_to_amaterasu_banishes_the_event_after_it_next_resolves():
    session = _amaterasu_game()
    session.act(P1, ActivateAbility("shrine"))
    session.submit(P1, DecisionResponse((ZoneKey(P1, ZoneRole.PROVINCE, 0).token,)))
    session.submit(P1, DecisionResponse(("event0",)))
    end_turn(session)
    end_turn(session)

    session.act(P1, ActivateAbility("event0"))

    assert "event0" in _zone_ids(session, ZoneRole.DYNASTY_BANISH)


def test_shrine_to_amaterasu_with_no_discarded_event_leaves_the_province_to_refill():
    session = _amaterasu_game(events_discarded=0)
    state = session.game.table
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, holding("next", owner=P1))]

    session.act(P1, ActivateAbility("shrine"))
    session.submit(P1, DecisionResponse((ZoneKey(P1, ZoneRole.PROVINCE, 0).token,)))

    assert session.game.pending is None
    assert _zone_ids(session, ZoneRole.PROVINCE, 0) == ["next"]


def _assembly_game() -> EngineSession:
    """Imperial Assembly in play, beside an empty Province a card could be placed in."""
    state = TableState.empty_two_seat()
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = ProvinceZone(owner=P1)
    put_in_play(state, holding("assembly", owner=P1, printed_id="imperial_assembly_experienced"))
    return EngineSession.start(state, P1, ruleset=ruleset.THREE_DYNASTIES)


def _in_play(session: EngineSession, card_id: str) -> bool:
    return any(card.id == card_id for card in session.game.table.battlefield.cards)


@pytest.mark.parametrize(
    "removal",
    [
        Destroy("assembly", P2),
        Discard("assembly", P2),
        Banish("assembly"),
        MoveToHand("assembly", P1),
        MoveToDeck("assembly", DeckKey(P1, Side.DYNASTY), from_top=0),
        PlaceOnDeck(("assembly",), DeckKey(P1, Side.DYNASTY)),
        PlaceInProvince("assembly", ZoneKey(P1, ZoneRole.PROVINCE, 0)),
    ],
)
def test_card_effects_do_not_remove_imperial_assembly_from_play(removal):
    session = _assembly_game()

    resolve_effects(session.game, [removal])

    assert _in_play(session, "assembly")


def test_an_effect_that_will_not_be_negated_removes_imperial_assembly_from_play():
    session = _assembly_game()

    resolve_effects(session.game, [Destroy("assembly", P2, negatable=False)])

    assert not _in_play(session, "assembly")


def test_a_cost_removes_imperial_assembly_from_play():
    session = _assembly_game()

    pay_costs(session.game, [Banish("assembly")])

    assert not _in_play(session, "assembly")


@pytest.mark.parametrize(("gained", "clout"), [((2, 1), 1), ((2,), 0), ((3, -3), 1)])
def test_imperial_assembly_gains_clout_at_the_end_of_a_turn_with_three_honor_gained(gained, clout):
    session = _assembly_game()
    resolve_effects(session.game, [GainHonor(P1, amount) for amount in gained])

    end_turn(session)

    assert session.game.table.cards_by_id["assembly"].counters.get("clout", 0) == clout


def test_imperial_assembly_gains_no_clout_for_honor_another_player_gained():
    session = _assembly_game()
    resolve_effects(session.game, [GainHonor(P2, 3)])

    end_turn(session)

    assert session.game.table.cards_by_id["assembly"].counters.get("clout", 0) == 0


def test_imperial_assembly_gains_clout_for_honor_gained_on_another_players_turn():
    session = _assembly_game()
    end_turn(session)
    resolve_effects(session.game, [GainHonor(P1, 3)])

    end_turn(session)

    assert session.game.table.cards_by_id["assembly"].counters.get("clout", 0) == 1


@pytest.mark.parametrize(("clout", "winner"), [(16, P1), (15, None)])
def test_imperial_assembly_wins_as_its_controllers_turn_begins_with_sixteen_clout(clout, winner):
    session = _assembly_game()
    session.game.table.cards_by_id["assembly"].adjust_counter("clout", clout)

    end_turn(session)
    assert not session.game.game_over
    end_turn(session)

    assert session.game.winner is winner


def _terrain_card(card_id: str, printed_id: str, *, owner: PlayerId = P1) -> L5RCard:
    return L5RCard.of(
        ActionPrint,
        id=card_id,
        name=printed_id,
        printed_id=printed_id,
        side=Side.FATE,
        owner=owner,
        keywords=(keywords.TERRAIN,),
    )


def _terrain_battle(
    printed_id: str,
    *cards: L5RCard,
    attachments: tuple[tuple[L5RCard, str], ...] = (),
    more_attackers: dict[str, int] | None = None,
    more_defenders: dict[str, int] | None = None,
) -> EngineSession:
    """P1's ``a`` attacks P2's ``d``, 3F against 3F, with P1's ``home`` at home and P1 having put
    the Terrain ``printed_id`` into play at the battlefield through its keyword."""
    session = combat_segment(
        [
            personality("a", owner=P1, force=3),
            personality("d", owner=P2, force=3),
            personality("home", owner=P1, force=3),
            *cards,
        ],
        attackers={"a": 0, **(more_attackers or {})},
        defenders={"d": 0, **(more_defenders or {})},
        in_hand=[_terrain_card("terrain", printed_id)],
        attachments=attachments,
        arc=ruleset.THREE_DYNASTIES,
    )
    session.act(P1, PlayStrategy("terrain", TERRAIN_KEYWORD_ENTRY))
    return session


def _force(session: EngineSession, card_id: str) -> int:
    return effective_stat(session.game, session.game.table.cards_by_id[card_id], Stat.FORCE)


def test_contentious_terrain_gives_its_players_personalities_at_its_battlefield_1_force():
    session = _terrain_battle("contentious_terrain")

    assert (_force(session, "a"), _force(session, "d"), _force(session, "home")) == (4, 3, 3)


def test_lonely_battlefield_weakens_personalities_without_followers_and_strengthens_commanders():
    follower = attachment("f", owner=P2, attachment_type=AttachmentType.FOLLOWER)
    commander = personality("c", owner=P2, force=3, keywords=(keywords.COMMANDER,))

    session = _terrain_battle("lonely_battlefield", commander, attachments=((follower, "d"),))

    assert (_force(session, "a"), _force(session, "d"), _force(session, "c")) == (1, 3, 2)


def _province_strengths(session: EngineSession) -> tuple[int, int]:
    """The strength of the Province at the battlefield and of P2's other Province."""
    return (
        effective_province_strength(session.game, ZoneKey(P2, ZoneRole.PROVINCE, 0)),
        effective_province_strength(session.game, ZoneKey(P2, ZoneRole.PROVINCE, 1)),
    )


def _give_province_strength(session: EngineSession, index: int, amount: int) -> None:
    province = ZoneKey(P2, ZoneRole.PROVINCE, index)
    resolve_effects(
        session.game,
        [GrantModifier("a", province, Stat.PROVINCE_STRENGTH, amount, Duration.UNTIL_END_OF_TURN)],
    )


def test_ancient_feud_caps_its_battlefields_province_at_the_strength_its_stronghold_prints():
    fortress = stronghold(P2, province_strength=5)
    elsewhere = personality("d1", owner=P2, force=3)
    session = _terrain_battle("ancient_feud", fortress, elsewhere, more_defenders={"d1": 1})

    _give_province_strength(session, 0, 2)
    _give_province_strength(session, 1, 2)
    assert _province_strengths(session) == (5, 7)

    _give_province_strength(session, 0, -3)
    assert _province_strengths(session) == (4, 7)


def test_ancient_feud_counts_what_a_sensei_gives_as_above_the_printed_strength():
    # CR, Sensei: its modifiers "are continually applied to the Stronghold's stats".
    teacher = L5RCard.of(
        SenseiPrint,
        id="teacher",
        name="Sensei",
        printed_id="teacher",
        side=Side.FATE,
        owner=P2,
        province_strength=1,
    )
    elsewhere = personality("d1", owner=P2, force=3)

    session = _terrain_battle(
        "ancient_feud",
        stronghold(P2, province_strength=5),
        teacher,
        elsewhere,
        more_defenders={"d1": 1},
    )

    assert _province_strengths(session) == (5, 6)


def test_flooded_pass_enters_play_for_a_seat_with_no_units_at_the_battlefield():
    session = combat_segment(
        [personality("a", owner=P1, force=3), personality("d", owner=P2, force=3)],
        attackers={"a": 0},
        defenders={"d": 0},
        in_hand=[
            _terrain_card("flooded", "flooded_pass"),
            _terrain_card("contentious", "contentious_terrain"),
        ],
        arc=ruleset.THREE_DYNASTIES,
    )
    ops.return_home(session.game.table, session.game.table.cards_by_id["a"])

    legal = session.legal_actions(P1)

    assert PlayStrategy("flooded", TERRAIN_KEYWORD_ENTRY) in legal
    assert PlayStrategy("contentious", TERRAIN_KEYWORD_ENTRY) not in legal


def test_ancient_feud_takes_back_the_strength_outer_walls_gave_its_province():
    walls = L5RCard.of(
        ActionPrint,
        id="walls",
        name="Outer Walls",
        printed_id="outer_walls",
        side=Side.FATE,
        owner=P1,
    )
    session = combat_segment(
        [
            stronghold(P2, province_strength=5),
            personality("a", owner=P1, force=3),
            personality("d", owner=P2, force=3),
        ],
        attackers={"a": 0},
        defenders={"d": 0},
        in_hand=[walls, _terrain_card("terrain", "ancient_feud")],
        arc=ruleset.THREE_DYNASTIES,
    )
    province = ZoneKey(P2, ZoneRole.PROVINCE, 0)

    session.act(P1, PlayStrategy("walls"))
    assert effective_province_strength(session.game, province) == 8

    session.act(P2, Pass())
    session.act(P1, PlayStrategy("terrain", TERRAIN_KEYWORD_ENTRY))
    assert effective_province_strength(session.game, province) == 5


def test_flooded_pass_gives_its_province_2_strength_for_each_attacking_personality():
    fortress = stronghold(P2, province_strength=5)
    second = personality("a1", owner=P1, force=3)
    elsewhere = personality("d1", owner=P2, force=3)
    session = _terrain_battle(
        "flooded_pass",
        fortress,
        second,
        elsewhere,
        more_attackers={"a1": 0},
        more_defenders={"d1": 1},
    )

    assert _province_strengths(session) == (9, 5)


@pytest.mark.parametrize(
    ("attack", "strength"),
    [
        (RangedAttack(3, "d", P1), 4),
        (RangedAttack(3, "a", P2), 2),
        (Fear(3, "d", P1), 3),
    ],
)
def test_archers_position_moves_only_ranged_attacks_by_whose_they_are(attack, strength):
    session = _terrain_battle("archers_position")

    assert effective_strength(session.game, attack) == strength


def test_lakeside_retreat_straightens_a_chosen_card_before_the_battle_resolves():
    session = _terrain_battle("lakeside_retreat")
    session.game.table.cards_by_id["home"].bow()

    while session.game.pending is None:
        session.act(session.game.round.priority, Pass())
    choice = session.game.pending
    session.submit(P1, DecisionResponse(("home",)))

    assert isinstance(choice, ChooseCards) and choice.candidates == ("home",)
    assert not session.game.table.cards_by_id["home"].bowed


def _igo_game(
    *, cheaper_holding: bool = True, cheap_keywords: tuple[str, ...] = ()
) -> EngineSession:
    """Ide Igo in a Province, with a Dynasty deck holding one Holding at each of 3 and 4 Gold and a
    1 Gold Personality."""
    state = TableState.empty_two_seat()
    igo = personality("igo", printed_id="ide_igo_caravan_master_experienced", gold_cost=4)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = ProvinceZone(
        owner=P1, cards=[register(state, igo)]
    )
    deck = [holding("dear", gold_cost=4), personality("cheap-samurai", gold_cost=1)]
    if cheaper_holding:
        deck.append(holding("cheap", gold_cost=3, keywords=cheap_keywords))
    for card in deck:
        card.turn_face_down()
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, card) for card in deck]
    state.zones[ZoneKey(P1, ZoneRole.HAND)].cards = [register(state, fate_card("held", P1))]
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("drawn", P1))]
    return EngineSession.start(state, P1, ruleset=ruleset.THREE_DYNASTIES)


def test_ide_igo_puts_a_holding_with_lower_gold_cost_into_play_from_his_dynasty_deck():
    session = _igo_game()

    resolve_effects(session.game, [PutIntoPlay("igo")])

    assert session.game.pending.candidates == ("cheap",)

    session.submit(P1, DecisionResponse(("cheap",)))

    found = session.game.table.cards_by_id["cheap"]
    assert _in_play(session, "cheap")
    assert found.bowed and found.face_up
    deck = session.game.table.decks[DeckKey(P1, Side.DYNASTY)].cards
    assert "cheap" not in {card.id for card in deck}


def test_ide_igo_puts_a_fortification_into_play_on_the_province_his_owner_chooses():
    session = _igo_game()
    table = session.game.table
    wall = register(table, holding("wall", gold_cost=2, keywords=("Fortification",)))
    table.decks[DeckKey(P1, Side.DYNASTY)].cards.append(wall)
    province = ZoneKey(P1, ZoneRole.PROVINCE, 1)
    table.zones[province] = ProvinceZone(owner=P1)

    resolve_effects(session.game, [PutIntoPlay("igo")])
    session.submit(P1, DecisionResponse(("wall",)))
    session.submit(P1, DecisionResponse((province.token,)))

    assert table.province_attachments["wall"] == province
    assert session.game.pending is None


def test_ide_igo_finds_nothing_in_a_deck_with_no_holding_of_lower_gold_cost():
    session = _igo_game(cheaper_holding=False)

    resolve_effects(session.game, [PutIntoPlay("igo")])

    assert session.game.pending is None
    assert not _in_play(session, "dear")


def test_ide_igo_is_not_offered_a_holding_that_may_not_enter_play():
    session = _igo_game(cheap_keywords=(keywords.SINGULAR,))
    put_in_play(session.game, holding("copy", printed_id="cheap"))

    resolve_effects(session.game, [PutIntoPlay("igo")])

    assert session.game.pending is None


def test_ide_igo_puts_a_singular_holding_into_play_beside_another_players_copy():
    session = _igo_game(cheap_keywords=(keywords.SINGULAR,))
    put_in_play(session.game, holding("theirs", owner=P2, printed_id="cheap"))

    resolve_effects(session.game, [PutIntoPlay("igo")])
    session.submit(P1, DecisionResponse(("cheap",)))

    assert _in_play(session, "cheap")


def test_ide_igo_searches_only_as_he_enters_play_himself():
    session = _igo_game()
    resolve_effects(session.game, [PutIntoPlay("igo")])
    session.submit(P1, DecisionResponse(("cheap",)))

    resolve_effects(session.game, [PutIntoPlay("cheap-samurai")])

    assert _in_play(session, "cheap-samurai")
    assert session.game.pending is None


def test_ide_igo_bows_to_draw_a_card_then_discard_a_card():
    session = _igo_game(cheaper_holding=False)
    resolve_effects(session.game, [PutIntoPlay("igo")])

    session.act(P1, ActivateAbility("igo"))
    session.submit(P1, DecisionResponse(("held",)))

    assert _hand(session) == ["drawn"]
    assert session.game.table.cards_by_id["igo"].bowed
