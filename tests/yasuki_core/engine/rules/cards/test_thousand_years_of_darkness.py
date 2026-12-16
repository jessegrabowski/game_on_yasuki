from yasuki_core.engine import ops
from yasuki_core.engine.players import PlayerId, Trait
from yasuki_core.engine.rules.effects import Destroy
from yasuki_core.engine.rules.triggers import fire, resolve_effects
from yasuki_core.engine.rules.turn.action_sequence import submit
from yasuki_core.engine.rules.vocabulary.actions import PlayStrategy
from yasuki_core.engine.rules.vocabulary.decisions import ChooseCards, DecisionResponse
from yasuki_core.engine.rules.vocabulary.game_events import Destroyed, EnteredPlay
from yasuki_core.engine.table import Location, ZoneKey, ZoneRole
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import AttachmentType, Side
from yasuki_core.game_pieces.prints import FatePrint

from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    combat_segment,
    personality,
    put_in_play,
    register,
    two_seat_game,
)


P1, P2 = PlayerId.P1, PlayerId.P2


# --- Ashura ---


def test_ashura_costs_five_honor_as_he_enters_play():
    game = two_seat_game()
    ashura = put_in_play(game, personality("ashura", printed_id="ashura"))

    fire(game, EnteredPlay(ashura.id))

    assert game.table.seats[P1].honor == -5


def test_ashura_destroyed_at_a_battlefield_reaches_followers_and_unguarded_personalities():
    # Either army's: an ally, a bare enemy, and an enemy's Follower are reachable; the Personality
    # behind that Follower and the enemy at home are not.
    game = two_seat_game()
    ashura = put_in_play(game, personality("ashura", printed_id="ashura"))
    ally = put_in_play(game, personality("ally"))
    bare = put_in_play(game, personality("bare", owner=P2))
    guarded = put_in_play(game, personality("guarded", owner=P2))
    attached(
        game, attachment("guard", attachment_type=AttachmentType.FOLLOWER, owner=P2), "guarded"
    )
    put_in_play(game, personality("home", owner=P2))
    for card in (ashura, ally, bare, guarded):
        ops.set_location(game.table, card, Location.at_battlefield(0))

    resolve_effects(game, [Destroy("ashura", P2)])

    pending = game.pending
    assert isinstance(pending, ChooseCards)
    assert pending.seat is P1
    assert set(pending.candidates) == {"ally", "bare", "guard"}
    submit(game, DecisionResponse(("guard",)))
    assert (
        game.table.cards_by_id["guard"]
        in game.table.zones[ZoneKey(P2, ZoneRole.FATE_DISCARD)].cards
    )
    destroyed = [event for event in game.turn_events if isinstance(event, Destroyed)]
    assert [(event.card_id, event.cause) for event in destroyed] == [
        ("ashura", P2),
        ("guard", Trait("ashura")),
    ]


def test_ashura_destroyed_at_home_reaches_nothing():
    game = two_seat_game()
    put_in_play(game, personality("ashura", printed_id="ashura"))
    put_in_play(game, personality("bare", owner=P2))

    resolve_effects(game, [Destroy("ashura", P2)])

    assert game.pending is None


# --- Overwhelmed ---


def _overwhelmed_battle(champion="champion", enemy="second", *, aide_force=2, first_force=3):
    session = combat_segment(
        [
            personality("champion", printed_id=champion, force=5),
            personality("aide", force=aide_force),
            personality("first", owner=P2, force=first_force),
            personality("second", owner=P2, printed_id=enemy, force=4),
        ],
        {"champion": 0, "aide": 0},
        {"first": 0, "second": 0},
    )
    table = session.game.table
    overwhelmed = L5RCard.of(
        FatePrint,
        id="overwhelmed",
        printed_id="overwhelmed",
        name="Overwhelmed",
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
    )
    table.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(table, overwhelmed))
    return session


def _on_table(session):
    return {card.id for card in session.game.table.battlefield.cards}


def test_ashura_paid_for_overwhelmed_can_leave_the_enemy_too_few_units_to_move_home():
    session = _overwhelmed_battle(champion="ashura")

    session.act(P1, PlayStrategy("overwhelmed"))
    assert session.game.pending.resolver == "ashura"
    session.submit(P1, DecisionResponse(("first",)))

    assert session.game.pending is None
    assert _on_table(session) == {"aide"}
