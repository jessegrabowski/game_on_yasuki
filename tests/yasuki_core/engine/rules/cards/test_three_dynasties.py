from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.vocabulary.actions import (
    ActivateAbility,
    DeclareAttack,
    Pass,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import DecisionResponse
from yasuki_core.engine.rules.gold.producers import reachable_gold
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import DeckKey, TableState, ZoneKey, ZoneRole
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.prints import ActionPrint

from tests.yasuki_core.engine.builders import (
    end_phase,
    fate_card,
    holding,
    personality,
    province_card,
    put_in_play,
    register,
)
from yasuki_core.engine import ops
from yasuki_core.engine.rules.vocabulary.decisions import ChooseCards
from yasuki_core.engine.rules.stats.province_strength import effective_province_strength

from tests.yasuki_core.engine.builders import (
    end_turn,
    stronghold,
)
from yasuki_core.game_pieces.prints import FatePrint


P1 = PlayerId.P1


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


def test_the_bonus_wears_off_when_the_turn_ends():
    """The card gives no duration, so the bonus lasts to the end of the turn (CR, Duration of
    Effects). A Province left permanently stronger would be a different card."""
    session = _outer_walls_battle(present=True)
    before = effective_province_strength(session.game, BATTLED_PROVINCE)
    _play_walls(session)

    end_turn(session)

    assert effective_province_strength(session.game, BATTLED_PROVINCE) == before
