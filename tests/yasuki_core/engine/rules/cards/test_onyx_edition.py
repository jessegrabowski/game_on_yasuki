import pytest

from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.abilities.idioms import PITCH, register_terrain
from yasuki_core.engine.rules.abilities.model import Ability, Interrupt, Interruption, itself
from yasuki_core.engine.rules.abilities.registry import (
    _ABILITIES,
    register_ability,
    register_interrupt,
)
from yasuki_core.engine.rules.board.queries import personalities_in_play
from yasuki_core.engine.rules.effects import Effect, Move, Negated, TakeFavor
from yasuki_core.engine.rules.projection import project
from yasuki_core.engine.rules.triggers import resolve_effects
from yasuki_core.engine.rules.turn.structure import RoundKind
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.actions import (
    ActionTiming,
    ActivateAbility,
    DeclareAttack,
    Pass,
    PlayInterrupt,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import Confirm, DecisionResponse
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import DeckKey, Location, TableState, ZoneKey, ZoneRole, location_of
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import IMPERIAL_FAVOR_ID, Side
from yasuki_core.game_pieces.prints import ActionPrint, RingPrint, RulebookPrint

from tests.yasuki_core.engine.builders import (
    end_phase,
    fate_card,
    holding,
    personality,
    province_card,
    put_in_play,
    register,
    stronghold,
    terrain_at,
)
from tests.yasuki_core.engine.rules.conftest import probe_ability


P1, P2 = PlayerId.P1, PlayerId.P2


# --- The five Rings ---

P2 = PlayerId.P2


MOVE_PROBE = "probe_battle_move_an_enemy_home"


def _ring(card_id: str, printed_id: str, owner: PlayerId = P1) -> L5RCard:
    return L5RCard.of(
        RingPrint,
        id=card_id,
        name=printed_id,
        printed_id=card_id if printed_id is None else printed_id,
        side=Side.FATE,
        owner=owner,
    )


ONYX_TERRAIN = "onyx_terrain_probe"


@pytest.fixture(autouse=True)
def _a_terrain_read_under_onyx():
    register_terrain(ONYX_TERRAIN, ruleset=ruleset.ONYX.name)
    yield
    _ABILITIES.pop(ONYX_TERRAIN)


def _onyx_terrain(card_id: str, *, owner: PlayerId = P1) -> L5RCard:
    return L5RCard.of(
        ActionPrint,
        id=card_id,
        name="Terrain probe",
        printed_id=ONYX_TERRAIN,
        side=Side.FATE,
        owner=owner,
        gold_cost=0,
        keywords=("Terrain",),
    )


def _ring_game(*in_play: L5RCard, held: tuple[L5RCard, ...] = ()) -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    for card in in_play:
        put_in_play(state, register(state, card))
    for card in held:
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    return EngineSession.start(state, P1, ruleset=ruleset.ONYX)


def _answer_until_settled(session: EngineSession, *answers: str) -> None:
    """Answer each decision the action raises: a named answer where one of ``answers`` is among
    the candidates, an empty answer to everything else, payments included."""
    pending = session.game.pending
    while pending is not None:
        named = [each for each in answers if each in getattr(pending, "candidates", ())]
        session.submit(pending.seat, DecisionResponse(tuple(named[:1])))
        pending = session.game.pending


def _in_play(session: EngineSession) -> set[str]:
    return {card.id for card in session.game.table.battlefield.cards}


def _fate_discard(session: EngineSession, seat: PlayerId) -> set[str]:
    pile = session.game.table.zones[ZoneKey(seat, ZoneRole.FATE_DISCARD)]
    return {card.id for card in pile.cards}


def test_ring_of_air_straightens_a_bowed_personality_and_bows():
    session = _ring_game(personality("samurai"), _ring("air", "ring_of_air"))
    session.game.table.cards_by_id["samurai"].bow()

    session.act(P1, ActivateAbility("air", "air"))
    _answer_until_settled(session, "samurai")

    cards = session.game.table.cards_by_id
    assert not cards["samurai"].bowed
    assert cards["air"].bowed


def test_ring_of_air_pitched_from_hand_straightens_and_is_discarded():
    session = _ring_game(personality("samurai"), held=(_ring("air", "ring_of_air"),))
    session.game.table.cards_by_id["samurai"].bow()

    session.act(P1, PlayStrategy("air", PITCH))
    _answer_until_settled(session, "samurai")

    assert not session.game.table.cards_by_id["samurai"].bowed
    assert "air" in _fate_discard(session, P1)
    assert "air" not in _in_play(session)


def test_ring_of_the_void_enters_from_hand_and_discards_the_rest_of_the_hand():
    held = (_ring("void", "ring_of_the_void"), fate_card("one", P1), fate_card("two", P1))
    session = _ring_game(held=held)
    assert PlayStrategy("void", "enter") in session.legal_actions(P1)

    session.act(P1, PlayStrategy("void", "enter"))
    _answer_until_settled(session)

    assert "void" in _in_play(session)
    assert _fate_discard(session, P1) == {"one", "two"}
    assert session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards == []


def _hold_the_favor(session: EngineSession, seat: PlayerId) -> None:
    session.game.table.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    resolve_effects(session.game, [TakeFavor(seat)])


def _favor_in_hand(session: EngineSession, seat: PlayerId) -> bool:
    hand = session.game.table.zones[ZoneKey(seat, ZoneRole.HAND)].cards
    return any(card.printed_id == IMPERIAL_FAVOR_ID for card in hand)


def test_ring_of_the_void_entering_keeps_the_imperial_favor():
    held = (_ring("void", "ring_of_the_void"), fate_card("one", P1))
    session = _ring_game(held=held)
    _hold_the_favor(session, P1)

    session.act(P1, PlayStrategy("void", "enter"))
    _answer_until_settled(session)

    assert _fate_discard(session, P1) == {"one"}
    assert _favor_in_hand(session, P1)


def test_ring_of_the_void_is_withheld_with_three_rings_in_play():
    rings = [_ring(f"r{index}", "ring_of_air") for index in range(3)]
    session = _ring_game(*rings, held=(_ring("void", "ring_of_the_void"),))

    assert PlayStrategy("void", "enter") not in session.legal_actions(P1)


def test_ring_of_the_void_counts_only_its_holders_rings():
    theirs = [_ring(f"r{index}", "ring_of_air", P2) for index in range(3)]
    session = _ring_game(*theirs, held=(_ring("void", "ring_of_the_void"),))

    assert PlayStrategy("void", "enter") in session.legal_actions(P1)


def _void_draw_game(*, opponent_holds: int) -> EngineSession:
    session = _ring_game(
        _ring("void", "ring_of_the_void"),
        held=tuple(fate_card(f"theirs{index}", P2) for index in range(opponent_holds)),
    )
    state = session.game.table
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("top", P1))]
    return session


def test_ring_of_the_void_draws_and_keeps_the_card_while_not_ahead():
    session = _void_draw_game(opponent_holds=1)

    session.act(P1, ActivateAbility("void", "void"))

    assert session.game.pending is None
    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert [card.id for card in hand] == ["top"]


def test_ring_of_the_void_discards_a_card_once_the_hand_is_the_largest():
    session = _void_draw_game(opponent_holds=0)

    session.act(P1, ActivateAbility("void", "void"))

    assert session.game.pending is None
    assert "top" in _fate_discard(session, P1)


@pytest.mark.parametrize("favor_holder", [P1, P2], ids=["own-favor", "opponents-favor"])
def test_ring_of_the_void_does_not_count_or_discard_the_imperial_favor(favor_holder):
    session = _void_draw_game(opponent_holds=0)
    _hold_the_favor(session, favor_holder)

    session.act(P1, ActivateAbility("void", "void"))

    assert session.game.pending is None
    assert "top" in _fate_discard(session, P1)
    assert session.game.favor_holder is favor_holder


def _enemy_personalities(game, node, source):
    return [card.id for card in personalities_in_play(game) if card.owner is not source.owner]


MOVE_ABILITY = Ability(
    timings=(ActionTiming.BATTLE,),
    label="Battle: move a target enemy Personality home",
    cost=no_cost,
    targets=_enemy_personalities,
    effects=lambda game, node, source, target: [Move(target.id, Location.home(target.owner))],
)


def _battle(
    *,
    raider_force: int = 2,
    raider_printed_id: str | None = None,
    in_play: tuple[L5RCard, ...] = (),
    held: tuple[L5RCard, ...] = (),
) -> EngineSession:
    """P1 attacks P2's Province with a raider; P2 defends with a guard of Force 3. Left in the
    Combat Segment with P1 holding the opportunity."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("raider", force=raider_force, printed_id=raider_printed_id))
    put_in_play(state, personality("guard", owner=P2, force=3))
    for card in in_play:
        put_in_play(state, register(state, card))
    for card in held:
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    session = EngineSession.start(state, P1, ruleset=ruleset.ONYX)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("raider@0",)))
    session.submit(P2, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    while session.game.attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    if session.game.round.priority is not P1:
        session.act(P2, Pass())
    return session


def _resolve_the_battle(session: EngineSession) -> None:
    while session.game.attack.current is not None:
        session.act(session.game.round.priority, Pass())


def _fire_battle(*, raider_force: int) -> EngineSession:
    # An enemy Holding is the target, because resolution does not destroy it either way.
    return _battle(
        raider_force=raider_force,
        in_play=(_ring("fire", "ring_of_fire"), holding("farm", owner=P2)),
    )


def test_ring_of_fire_destroys_the_target_after_a_battle_its_holder_lost():
    session = _fire_battle(raider_force=1)

    session.act(P1, ActivateAbility("fire", "fire"))
    _answer_until_settled(session, "farm")
    _resolve_the_battle(session)

    assert "farm" not in _in_play(session)


def test_ring_of_fire_spares_the_target_after_a_battle_its_holder_won():
    session = _fire_battle(raider_force=5)

    session.act(P1, ActivateAbility("fire", "fire"))
    _answer_until_settled(session, "farm")
    _resolve_the_battle(session)

    assert "farm" in _in_play(session)


def test_ring_of_fire_spares_the_target_after_a_tie():
    session = _fire_battle(raider_force=3)

    session.act(P1, ActivateAbility("fire", "fire"))
    _answer_until_settled(session, "farm")
    _resolve_the_battle(session)

    assert "farm" in _in_play(session)


def test_ring_of_water_moves_a_personality_to_the_battlefield_and_another_home():
    session = _battle(in_play=(_ring("water", "ring_of_water"), personality("reserve")))

    session.act(P1, ActivateAbility("water", "water"))
    _answer_until_settled(session, "reserve")
    table = session.game.table
    assert location_of(table, table.cards_by_id["reserve"]).battlefield == 0

    session.act(P2, Pass())
    table.cards_by_id["water"].unbow()
    session.act(P1, ActivateAbility("water", "water"))
    _answer_until_settled(session, "raider")

    assert location_of(table, table.cards_by_id["raider"]).is_home


def test_ring_of_earth_negates_the_battle_actions_move_from_play():
    with probe_ability(MOVE_PROBE, MOVE_ABILITY):
        session = _battle(
            raider_printed_id=MOVE_PROBE, in_play=(_ring("earth", "ring_of_earth", P2),)
        )
        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("guard",)))
        assert session.game.round.kind is RoundKind.INTERRUPT

        session.act(P2, PlayInterrupt("earth"))
        _answer_until_settled(session)

        table = session.game.table
        assert location_of(table, table.cards_by_id["guard"]).battlefield == 0
        assert table.cards_by_id["earth"].bowed


def test_ring_of_earth_pitched_from_hand_negates_the_move_and_is_discarded():
    with probe_ability(MOVE_PROBE, MOVE_ABILITY):
        session = _battle(raider_printed_id=MOVE_PROBE, held=(_ring("earth", "ring_of_earth", P2),))
        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("guard",)))

        session.act(P2, PlayInterrupt("earth"))
        _answer_until_settled(session)

        table = session.game.table
        assert location_of(table, table.cards_by_id["guard"]).battlefield == 0
        assert "earth" in _fate_discard(session, P2)


FAVOR_PROBE = "favor_probe_onyx"


register_ability(
    FAVOR_PROBE,
    Ability(
        timings=(ActionTiming.OPEN,),
        label="Favor Open: nothing",
        cost=no_cost,
        targets=itself,
        effects=lambda game, node, source, target: [],
        hits_every_target=True,
        repeatable=True,
    ),
)


def _air_in_hand_game() -> EngineSession:
    return _ring_game(
        holding("favor", printed_id=FAVOR_PROBE, keywords=(keywords.FAVOR,)),
        held=(_ring("air", "ring_of_air"),),
    )


def test_ring_of_air_is_offered_after_the_second_favor_action_of_the_turn():
    session = _air_in_hand_game()

    session.act(P1, ActivateAbility("favor"))
    assert session.game.pending is None
    session.act(P2, Pass())
    session.act(P1, ActivateAbility("favor"))

    assert isinstance(session.game.pending, Confirm) and session.game.pending.seat is P1
    assert project(session.game, P2).pending is None


register_interrupt(
    "negate_terrain_probe",
    Interrupt(
        label="Interrupt: negate the action's effects",
        answers=Effect,
        interrupt=lambda game, source, effect: Interruption(Negated(effect)),
        answers_every=True,
    ),
)


def _water_combat(
    *,
    raider_force: int = 9,
    defenders: tuple[str, ...] = ("guard@0",),
    held: dict[PlayerId, tuple[L5RCard, ...]],
    their_terrain: PlayerId | None = None,
) -> EngineSession:
    """P1 attacks P2's first Province with a raider of ``raider_force`` against a guard of Force 3,
    P2 assigning ``defenders``, with ``held`` in each seat's hand and, when ``their_terrain`` names
    a seat, that seat's Terrain already at the battlefield. P2 keeps a second Province. Paused as
    the Combat Segment opens, with the Defender holding the first opportunity."""
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=P2, index=0)
    province_card(state, "def-prov1", seat=P2, index=1)
    province_card(state, "atk-prov0", seat=P1, index=0)
    put_in_play(state, personality("raider", owner=P1, force=raider_force))
    put_in_play(state, personality("guard", owner=P2, force=3))
    for seat, cards in held.items():
        for card in cards:
            state.zones[ZoneKey(seat, ZoneRole.HAND)].add(register(state, card))
    session = EngineSession.start(state, P1, ruleset=ruleset.ONYX)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("raider@0",)))
    session.submit(P2, DecisionResponse(defenders))
    session.submit(P1, DecisionResponse(("0",)))
    if their_terrain is not None:
        terrain_at(session.game, "old-ground", battlefield=0, owner=their_terrain)
    while session.game.attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    return session


def _play_terrain(session: EngineSession, seat: PlayerId, card_id: str) -> None:
    session.act(seat, PlayStrategy(card_id))


def _fight_out(session: EngineSession) -> None:
    """Pass until the battle asks its first question after resolving, or moves on."""
    while session.game.pending is None and session.game.attack.current is not None:
        session.act(session.game.round.priority, Pass())


def _water_offered_to(session: EngineSession, seat: PlayerId) -> bool:
    pending = session.game.pending
    return isinstance(pending, Confirm) and pending.seat is seat


def test_ring_of_water_is_offered_after_playing_and_destroying_a_terrain_and_winning():
    session = _water_combat(
        held={P1: (_ring("water", "ring_of_water"), _onyx_terrain("mine"))},
        their_terrain=P2,
    )
    session.act(P2, Pass())
    _play_terrain(session, P1, "mine")
    _fight_out(session)

    assert _water_offered_to(session, P1)
    session.submit(P1, DecisionResponse(("water",)))
    assert "water" in _in_play(session)


def test_ring_of_water_is_offered_to_a_defender_who_played_and_destroyed_a_terrain_and_won():
    session = _water_combat(
        raider_force=1,
        held={P2: (_ring("water", "ring_of_water", P2), _onyx_terrain("theirs", owner=P2))},
        their_terrain=P1,
    )
    _play_terrain(session, P2, "theirs")
    _fight_out(session)

    assert _water_offered_to(session, P2)


def test_ring_of_water_is_offered_when_resolution_destroys_only_the_province():
    session = _water_combat(
        defenders=(),
        held={P1: (_ring("water", "ring_of_water"), _onyx_terrain("mine"))},
        their_terrain=P2,
    )
    session.act(P2, Pass())
    _play_terrain(session, P1, "mine")
    _fight_out(session)

    outcome = session.game.attack.battlefields[0].outcome
    assert outcome.destroyed == () and outcome.province_destroyed
    assert _water_offered_to(session, P1)


def test_ring_of_water_is_offered_after_a_tie_that_destroyed_the_enemy_army():
    # On a tie each side destroys the other's army (CR, Battle Resolution), so P1 destroyed cards
    # with no winner.
    session = _water_combat(
        raider_force=3,
        held={P1: (_ring("water", "ring_of_water"), _onyx_terrain("mine"))},
        their_terrain=P2,
    )
    session.act(P2, Pass())
    _play_terrain(session, P1, "mine")
    _fight_out(session)

    assert session.game.attack.battlefields[0].outcome.winner is None
    assert _water_offered_to(session, P1)


def test_ring_of_water_is_not_offered_without_destroying_a_terrain():
    session = _water_combat(held={P1: (_ring("water", "ring_of_water"), _onyx_terrain("mine"))})
    session.act(P2, Pass())
    _play_terrain(session, P1, "mine")
    _fight_out(session)

    assert not _water_offered_to(session, P1)


def test_ring_of_water_is_not_offered_when_only_the_opponent_destroyed_a_terrain():
    # P1's Terrain enters on empty ground, then P2's destroys it. P1 still wins the battle.
    session = _water_combat(
        held={
            P1: (_ring("water", "ring_of_water"), _onyx_terrain("mine")),
            P2: (_onyx_terrain("theirs", owner=P2),),
        },
    )
    session.act(P2, Pass())
    _play_terrain(session, P1, "mine")
    _play_terrain(session, P2, "theirs")
    _fight_out(session)

    info = session.game.attack.battlefields[0]
    assert info.terrains_destroyed == frozenset({(P2, "mine")})
    assert not _water_offered_to(session, P1)


def test_ring_of_water_is_not_offered_when_resolution_destroyed_only_your_own_cards():
    # Contentious Terrain's +1F leaves the raider at 2 against the guard's 3, so the Defender wins.
    session = _water_combat(
        raider_force=1,
        held={P1: (_ring("water", "ring_of_water"), _onyx_terrain("mine"))},
        their_terrain=P2,
    )
    session.act(P2, Pass())
    _play_terrain(session, P1, "mine")
    _fight_out(session)

    assert not _water_offered_to(session, P1)


def test_a_terrain_whose_entry_is_negated_still_counts_as_played():
    # Playing is putting the card into the resolution area (CR, Play), which happens whether or not
    # the Terrain's own effects are negated.
    negator = L5RCard.of(
        ActionPrint,
        id="negator",
        name="Negator",
        printed_id="negate_terrain_probe",
        side=Side.FATE,
        owner=P2,
        gold_cost=0,
    )
    session = _water_combat(held={P1: (_onyx_terrain("mine"),), P2: (negator,)})
    session.act(P2, Pass())
    _play_terrain(session, P1, "mine")
    session.act(P2, PlayInterrupt("negator"))

    table = session.game.table
    assert not any(card.id == "mine" for card in table.battlefield.cards)
    assert session.game.attack.battlefields[0].terrains_played == frozenset({(P1, "mine")})
