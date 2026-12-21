from dataclasses import fields, is_dataclass, replace

from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId, Rulebook
from yasuki_core.engine.table import TableState, ZoneKey, ZoneRole, DeckKey
from yasuki_core.game_pieces.constants import AttachmentType, Side
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import FatePrint, HoldingPrint
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.engine.redaction import HiddenCard, redact
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.battle.records import AttackPhase, BattlefieldInfo, BattleOutcome
from yasuki_core.engine.rules.turn.structure import RESPONSE_TIMINGS, ActionRound, Phase, RoundKind
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment, Segment
from yasuki_core.engine.rules.vocabulary.decisions import ChooseDiscard
from yasuki_core.engine import ops
from yasuki_core.engine.rules import triggers
from yasuki_core.engine.rules.battle import resolution
from yasuki_core.engine.rules.effects import Discard
from yasuki_core.engine.rules.vocabulary.actions import ActivateAbility
from yasuki_core.engine.rules.stats.stat_limits import NO_LIMITS, Limits
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Minimum, Modifier, Stat
from yasuki_core.engine.rules.duel.procedure import declare_duel
from yasuki_core.engine.rules.projection import _identifiable_ids, project
from yasuki_core.engine.rules.turn.action_sequence import submit
from yasuki_core.engine.rules.turn.sequence import run_stack
from yasuki_core.engine.rules.vocabulary.decisions import (
    STRIKE,
    DecisionResponse,
    focus_token,
)
from yasuki_core.engine.rules.vocabulary.segments import DuelStep

from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    fate_card,
    focus_card,
    holding,
    personality,
    province_card,
    put_in_play,
    register,
    stronghold,
    terrain_at,
    two_seat_game,
)


def _game() -> GameState:
    return GameState.start(
        TableState.empty_two_seat(), PlayerId.P1, seed=7, ruleset=ruleset.SHATTERED_EMPIRE
    )


def test_rules_fields_are_public_to_both_seats():
    game = _game()
    game.phase = Phase.DYNASTY
    game.add_gold(PlayerId.P1, 3)
    game.add_gold(PlayerId.P2, 1)

    for viewer in PlayerId:
        view = project(game, viewer)
        assert view.viewer is viewer
        assert view.turn == 1
        assert view.active is PlayerId.P1
        assert view.phase is Phase.DYNASTY
        assert view.first_player is PlayerId.P1
        # Both seats' gold pools are visible to either viewer.
        assert view.gold == {PlayerId.P1: 3, PlayerId.P2: 1}


def test_pending_decision_reaches_only_the_answerer():
    game = _game()
    request = ChooseDiscard(
        PlayerId.P1, ("a", "b", "c"), count=2, holder=PlayerId.P1, cause=Rulebook.MAXIMUM_HAND_SIZE
    )
    game.pending = request

    assert project(game, PlayerId.P1).pending == request
    assert project(game, PlayerId.P2).pending is None


def test_table_is_redacted_for_the_viewer():
    game = _game()
    secret = L5RCard.of(
        FatePrint,
        id="P1-secret",
        printed_id="P1-secret",
        name="Ambush",
        side=Side.FATE,
        owner=PlayerId.P1,
    )
    game.table.cards_by_id[secret.id] = secret
    game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(secret)

    owner_view = project(game, PlayerId.P1)
    opponent_view = project(game, PlayerId.P2)

    hand_key = ZoneKey(PlayerId.P1, ZoneRole.HAND)
    assert owner_view.table.zones[hand_key].cards[0] is secret
    assert isinstance(opponent_view.table.zones[hand_key].cards[0], HiddenCard)


def test_gold_view_is_decoupled_from_the_live_pool():
    game = _game()
    view = project(game, PlayerId.P1)
    game.add_gold(PlayerId.P1, 5)
    # The projection captured a snapshot; later production does not mutate it.
    assert view.gold[PlayerId.P1] == 0


# --- the viewer's own Legacy pool -----------------------------------------------------------------


def _legacy_holding(card_id: str, owner=PlayerId.P1, production=3) -> L5RCard:
    return L5RCard.of(
        HoldingPrint,
        id=card_id,
        printed_id=card_id,
        name=f"Estate {card_id}",
        side=Side.DYNASTY,
        owner=owner,
        gold_production=production,
        keywords=("Legacy",),
    )


def _dynasty_holding(card_id: str, owner=PlayerId.P1) -> L5RCard:
    """A plain Holding, for tests where the Legacy keyword would be a false signal."""
    return L5RCard.of(
        HoldingPrint,
        id=card_id,
        printed_id=card_id,
        name=f"Holding {card_id}",
        side=Side.DYNASTY,
        owner=owner,
    )


def _seed_deck(game: GameState, owner: PlayerId, *cards) -> None:
    game.table.decks[DeckKey(owner, Side.DYNASTY)].cards = list(cards)
    for card in cards:
        game.table.cards_by_id[card.id] = card


def test_the_pool_holds_the_viewers_findable_legacy_cards():
    game = _game()
    estate = _legacy_holding("P1-9")
    plain = L5RCard.of(
        HoldingPrint,
        id="P1-1",
        printed_id="P1-1",
        name="Mine",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        gold_production=2,
    )
    _seed_deck(game, PlayerId.P1, plain, estate)

    assert project(game, PlayerId.P1).legacy_pool == (estate,)


def test_the_pool_is_empty_when_no_legacy_card_remains():
    game = _game()
    _seed_deck(
        game,
        PlayerId.P1,
        L5RCard.of(
            HoldingPrint,
            id="P1-1",
            printed_id="P1-1",
            name="Mine",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
        ),
    )

    assert project(game, PlayerId.P1).legacy_pool == ()


def test_the_pool_never_reaches_the_other_seat():
    """A seat knows what it built, but its opponent's buried cards stay buried."""
    game = _game()
    _seed_deck(game, PlayerId.P1, _legacy_holding("P1-9"))

    assert project(game, PlayerId.P2).legacy_pool == ()


def test_the_pool_is_sorted_rather_than_left_in_deck_order():
    """Which Legacy cards remain is the seat's knowledge, but where they sit in the shuffle is not,
    so the deck's order must not survive into the view."""
    game = _game()
    first, second = _legacy_holding("P1-2"), _legacy_holding("P1-1")
    _seed_deck(game, PlayerId.P1, first, second)  # deck order puts P1-2 ahead of P1-1

    assert [card.id for card in project(game, PlayerId.P1).legacy_pool] == ["P1-1", "P1-2"]


def test_the_dynasty_deck_shows_the_seat_what_it_still_holds():
    # A seat built its deck, so what remains in it is its own knowledge.
    # That knowledge is the basis for judging whether a redraw beats the row it is looking at.
    game = _game()
    _seed_deck(game, PlayerId.P1, _dynasty_holding("P1-a"), _dynasty_holding("P1-b"))

    assert [card.id for card in project(game, PlayerId.P1).dynasty_deck] == ["P1-a", "P1-b"]


def test_the_dynasty_deck_never_reaches_the_other_seat():
    game = _game()
    _seed_deck(game, PlayerId.P1, _dynasty_holding("P1-a"))

    assert project(game, PlayerId.P2).dynasty_deck == ()


def test_the_dynasty_deck_is_sorted_rather_than_left_in_deck_order():
    # Composition is the seat's knowledge; the shuffle is not. Leaving deck order in the view would
    # hand a policy the next card to be drawn.
    game = _game()
    _seed_deck(game, PlayerId.P1, _dynasty_holding("P1-2"), _dynasty_holding("P1-1"))

    assert [card.id for card in project(game, PlayerId.P1).dynasty_deck] == ["P1-1", "P1-2"]


def test_a_face_down_province_card_is_still_findable():
    game = _game()
    buried = _legacy_holding("P1-9")
    buried.turn_face_down()
    zone = game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)] = ProvinceZone(
        owner=PlayerId.P1
    )
    zone.add(buried)
    game.table.cards_by_id[buried.id] = buried

    assert project(game, PlayerId.P1).legacy_pool == (buried,)


def test_a_revealed_province_card_has_left_the_pool():
    """A face-up province card is already recruitable, so the search does not reach it.
    The policy would see it among its Recruits instead."""
    game = _game()
    revealed = _legacy_holding("P1-9")
    revealed.turn_face_up()
    zone = game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)] = ProvinceZone(
        owner=PlayerId.P1
    )
    zone.add(revealed)
    game.table.cards_by_id[revealed.id] = revealed

    assert project(game, PlayerId.P1).legacy_pool == ()


def test_a_conditionally_granted_legacy_card_is_findable():
    """Shrine of Courtesy grants itself Legacy while its controller went second, so a search that
    read printed keywords alone would never surface it."""

    def shrine(owner: PlayerId) -> L5RCard:
        return L5RCard.of(
            HoldingPrint,
            id=f"{owner.name}-4",
            name="Shrine of Courtesy",
            side=Side.DYNASTY,
            owner=owner,
            printed_id="shrine_of_courtesy",
            keywords=("Temple", "Unique"),
            gold_production=2,
        )

    game = _game()  # first_player is P1, so P2 went second
    second_players = shrine(PlayerId.P2)
    _seed_deck(game, PlayerId.P2, second_players)
    assert project(game, PlayerId.P2).legacy_pool == (second_players,)

    # The same Holding stays unfindable for the seat that went first: the grant is conditional.
    _seed_deck(game, PlayerId.P1, shrine(PlayerId.P1))
    assert project(game, PlayerId.P1).legacy_pool == ()


def test_a_modified_cards_effective_stats_reach_the_view():
    """A view is all a Policy or a client gets, and modifiers live on the game rather than on the
    card, so without this the only readable number is the printed one."""
    game = two_seat_game()
    farm = put_in_play(game, holding("farm", gold_production=2, counters={"wealth": 2}))

    view = project(game, PlayerId.P1)

    assert view.stat(farm, Stat.GOLD_PRODUCTION) == 4  # printed 2, +1 per Wealth
    assert farm.gold_production == 2  # the card itself still answers what it was printed at


def _gold_production_of_at_least_three(game, source, holder, stat):
    return Limits(minimum=3) if stat is Stat.GOLD_PRODUCTION else NO_LIMITS


def test_a_stat_only_a_limit_moved_reaches_the_view(limiting):
    limiting("limit_probe", _gold_production_of_at_least_three)
    game = two_seat_game()
    farm = put_in_play(game, holding("farm", printed_id="limit_probe", gold_production=1))
    disgraced = put_in_play(game, personality("disgraced", personal_honor=3))
    disgraced.dishonor()
    frail = put_in_play(game, personality("frail", chi=1))
    game.ongoing.append(Minimum("src", frail.id, Stat.CHI, 4, Duration.UNTIL_END_OF_TURN))

    view = project(game, PlayerId.P1)

    assert view.stat(farm, Stat.GOLD_PRODUCTION) == 3
    assert view.stat(disgraced, Stat.PERSONAL_HONOR) == 0
    assert view.stat(frail, Stat.CHI) == 4


def test_an_unmodified_item_shows_the_modifier_it_prints_as_its_stat():
    game = two_seat_game()
    bearer = put_in_play(game, personality("bearer", force=2))
    blade = attached(game, attachment("blade", force_modifier=2), bearer.id)

    view = project(game, PlayerId.P1)

    assert blade.id not in view.stats
    assert view.stat(blade, Stat.FORCE) == 2


def _one_force_to_every_bowed_personality(game, source, card, stat):
    return (1,) if stat is Stat.FORCE and card.bowed else ()


def test_another_cards_stat_grant_reaches_the_view(granting):
    granting("grant_probe", _one_force_to_every_bowed_personality)
    game = two_seat_game()
    put_in_play(game, holding("shrine", printed_id="grant_probe"))
    upright = put_in_play(game, personality("upright", force=2))
    bowed = put_in_play(game, personality("bowed", force=2))
    bowed.bow()

    view = project(game, PlayerId.P1)

    assert view.stat(bowed, Stat.FORCE) == 3
    assert view.stat(upright, Stat.FORCE) == 2
    assert upright.id not in view.stats


def test_an_attachments_bonus_reaches_the_view():
    """An Item's Force is a modifier derived from the board rather than one recorded on the game, so
    a view that carries only the recorded ones reports the Personality at his printed Force while
    the engine fights the battle at his real one."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero", owner=PlayerId.P1, force=5))
    attached(
        game,
        attachment(
            "blade", attachment_type=AttachmentType.ITEM, force_modifier=2, owner=PlayerId.P1
        ),
        "hero",
    )

    assert project(game, PlayerId.P1).stat(hero, Stat.FORCE) == 7


def test_a_units_force_reaches_the_view():
    """A policy sees only a view, and a unit's total is not a sum of its cards' Force.
    A Follower brings its own, and an Item brings a modifier already inside the Personality's.
    Working it out from `stats` means a second copy of that rule."""
    game = two_seat_game()
    put_in_play(game, personality("hero", owner=PlayerId.P1, force=5))
    attached(
        game,
        attachment("banner", attachment_type=AttachmentType.FOLLOWER, force=4, owner=PlayerId.P1),
        "hero",
    )

    assert project(game, PlayerId.P1).unit_force["hero"] == 9


def test_an_items_modifier_is_inside_the_units_force():
    game = two_seat_game()
    put_in_play(game, personality("hero", owner=PlayerId.P1, force=5))
    attached(
        game,
        attachment(
            "blade", attachment_type=AttachmentType.ITEM, force_modifier=2, owner=PlayerId.P1
        ),
        "hero",
    )

    assert project(game, PlayerId.P1).unit_force["hero"] == 7


def test_a_bowed_personality_contributes_nothing_but_his_followers_still_do():
    """The CR's Army Force is a flat sum over unbowed Personalities and Followers, not a sum over
    units, so an unbowed Follower on a bowed Personality still counts. Lotus had it the other way
    (a bowed Personality zeroed his whole unit), which is why this is asserted rather than
    assumed."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero", owner=PlayerId.P1, force=5))
    attached(
        game,
        attachment("banner", attachment_type=AttachmentType.FOLLOWER, force=4, owner=PlayerId.P1),
        "hero",
    )
    hero.bow()

    assert project(game, PlayerId.P1).unit_force["hero"] == 4


def test_a_bowed_follower_drops_out_of_its_units_force():
    game = two_seat_game()
    put_in_play(game, personality("hero", owner=PlayerId.P1, force=5))
    banner = attachment(
        "banner", attachment_type=AttachmentType.FOLLOWER, force=4, owner=PlayerId.P1
    )
    attached(game, banner, "hero")
    banner.bow()

    assert project(game, PlayerId.P1).unit_force["hero"] == 5


def test_both_seats_units_reach_the_view():
    """Force in play is public: every card is face-up on the battlefield.
    A policy weighing an attack has to read the other seat's."""
    game = two_seat_game()
    put_in_play(game, personality("mine", owner=PlayerId.P1, force=3))
    put_in_play(game, personality("theirs", owner=PlayerId.P2, force=4))

    view = project(game, PlayerId.P1)

    assert view.unit_force == {"mine": 3, "theirs": 4}


def test_the_view_and_the_engine_agree_on_an_army():
    """The whole point of projecting the number rather than deriving it: what a policy adds up has
    to be what resolution will."""
    game = two_seat_game()
    for index in range(2):
        province_card(game, f"p2-prov{index}", seat=PlayerId.P2, index=index)
    sent = put_in_play(game, personality("sent", owner=PlayerId.P1, force=5))
    attached(
        game,
        attachment("banner", attachment_type=AttachmentType.FOLLOWER, force=4, owner=PlayerId.P1),
        "sent",
    )
    put_in_play(game, personality("kept", owner=PlayerId.P1, force=3))
    resolution.declare_attack(game, PlayerId.P1)
    ops.assign(game.table, sent, 0)

    view = project(game, PlayerId.P1)

    # The seat has a unit at home too, so a view that quietly counted the wrong set would differ.
    assert view.unit_force["sent"] == resolution.army_force(game, 0, PlayerId.P1) == 9
    assert view.unit_force["kept"] == 3


def test_only_personalities_carry_a_unit_force():
    """A Holding has no unit and a Follower's Force belongs to the unit it joined, so an entry for
    either would be a number nothing should add up."""
    game = two_seat_game()
    put_in_play(game, holding("farm", gold_production=2))
    put_in_play(game, personality("hero", owner=PlayerId.P1, force=3))
    attached(
        game,
        attachment("banner", attachment_type=AttachmentType.FOLLOWER, force=4, owner=PlayerId.P1),
        "hero",
    )

    assert set(project(game, PlayerId.P1).unit_force) == {"hero"}


def test_a_card_that_is_not_in_play_has_no_unit_force():
    """Only the battlefield is walked. The discarded Personality is identifiable: the viewer owns
    it and it sits in a zone, so this fails for the right reason if the domain ever widens."""
    game = two_seat_game()
    put_in_play(game, personality("standing", owner=PlayerId.P1, force=3))
    discarded = personality("fallen", owner=PlayerId.P1, force=9)
    game.table.cards_by_id[discarded.id] = discarded
    game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.DYNASTY_DISCARD)].add(discarded)
    assert discarded.id in _identifiable_ids(redact(game.table, PlayerId.P1))

    assert set(project(game, PlayerId.P1).unit_force) == {"standing"}


def test_a_unit_the_viewer_cannot_identify_has_no_force():
    """Its Force would say what the card is, and the snapshot already decided the viewer may not
    know."""
    game = two_seat_game()
    hidden = personality("theirs", owner=PlayerId.P2, force=7)
    put_in_play(game, hidden)
    hidden.turn_face_down()

    assert "theirs" not in project(game, PlayerId.P1).unit_force


def test_a_card_no_modifier_reaches_falls_back_to_its_printed_stat():
    """Materializing every card in the game would be work to arrive where the card already is, so
    only modified cards are carried and the rest read through."""
    game = two_seat_game()
    plain = put_in_play(game, holding("plain", gold_production=3))

    view = project(game, PlayerId.P1)

    assert plain.id not in view.stats
    assert view.stat(plain, Stat.GOLD_PRODUCTION) == 3


def test_a_stat_printed_as_a_dash_reads_zero_through_the_view():
    game = two_seat_game()
    free = put_in_play(game, holding("free", gold_cost=None))

    assert project(game, PlayerId.P1).stat(free, Stat.GOLD_COST) == 0


def _cards_reachable(node, path="view", seen=None):
    """Every full L5RCard reachable from ``node``, with the attribute path that reached it.

    Walks dataclasses, dicts and sequences generically rather than naming the view's fields, so a
    field added later is swept without anyone remembering to add it here.
    """
    seen = set() if seen is None else seen
    if id(node) in seen:
        return
    seen.add(id(node))
    if isinstance(node, L5RCard):
        yield path, node
    elif isinstance(node, HiddenCard):
        return
    elif is_dataclass(node):
        for f in fields(node):
            yield from _cards_reachable(getattr(node, f.name), f"{path}.{f.name}", seen)
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from _cards_reachable(value, f"{path}[{key!r}]", seen)
    elif isinstance(node, list | tuple | set | frozenset):
        for index, value in enumerate(node):
            yield from _cards_reachable(value, f"{path}[{index}]", seen)


# P2's cards that P1 must never be able to identify, one per place P2 can hide one. The card P2
# leaves in the open is deliberately not among them: it is the sweep's positive control.
HIDDEN_FROM_P1 = frozenset({"P2-hand", "P2-facedown", "P2-indeck"})


def _hiding_game() -> GameState:
    """A game with one of P2's cards in each hiding place, and one in the open."""
    game = two_seat_game()
    in_hand = register(game.table, holding("P2-hand", owner=PlayerId.P2, gold_production=7))
    game.table.zones[ZoneKey(PlayerId.P2, ZoneRole.HAND)].add(in_hand)
    in_hand.adjust_counter("wealth", 1)  # so it qualifies for the stats materialization

    province_card(game, "P2-facedown", seat=PlayerId.P2, gold_production=1, face_up=False)
    game.ongoing.append(Modifier("src", "P2-facedown", Stat.GOLD_PRODUCTION, 4, Duration.PERMANENT))

    in_deck = register(game.table, holding("P2-indeck", owner=PlayerId.P2, gold_production=9))
    in_deck.turn_face_down()
    game.table.decks[DeckKey(PlayerId.P2, Side.DYNASTY)].cards.append(in_deck)

    put_in_play(game, holding("P2-inplay", owner=PlayerId.P2, gold_production=3))
    return game


def test_no_card_the_viewer_cannot_identify_reaches_the_view():
    """The board channels are safe by construction: a snapshot holds a ``CardView``, so redaction
    is a decision the type forces. A field of plain values is not, and this sweeps the whole view so
    the next one added is covered whether or not it carries cards."""
    game = _hiding_game()

    view = project(game, PlayerId.P1)

    leaked = [
        f"{path} -> {card.id}" for path, card in _cards_reachable(view) if card.id in HIDDEN_FROM_P1
    ]
    assert leaked == []
    assert not HIDDEN_FROM_P1 & set(view.stats)


def test_the_sweep_still_sees_what_the_viewer_is_entitled_to():
    """The positive control for the sweep above: a card in the open reaches the view, and reaches it
    with its stats. Without this, a view that carried nothing at all would pass."""
    game = _hiding_game()
    game.table.cards_by_id["P2-inplay"].adjust_counter("wealth", 2)

    view = project(game, PlayerId.P1)

    assert "P2-inplay" in {card.id for _, card in _cards_reachable(view)}
    assert view.stat(game.table.cards_by_id["P2-inplay"], Stat.GOLD_PRODUCTION) == 5


def test_the_viewers_own_hidden_card_still_carries_its_stats_to_them():
    """The mirror of the leak sweep. Entitlement is per-seat, not per-secrecy: a card in the
    viewer's own hand is hidden from the opponent and fully theirs to read, so filtering the stats
    by what the *snapshot* shows must not cost a seat its own cards."""
    game = _game()
    mine = L5RCard.of(
        FatePrint,
        id="P1-inhand",
        printed_id="P1-inhand",
        name="Mine",
        side=Side.FATE,
        owner=PlayerId.P1,
        gold_cost=4,
    )
    game.table.cards_by_id[mine.id] = mine
    assert game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(mine)
    game.ongoing.append(Modifier("src", mine.id, Stat.GOLD_COST, 2, Duration.PERMANENT))

    assert project(game, PlayerId.P1).stat(mine, Stat.GOLD_COST) == 6
    assert "P1-inhand" not in project(game, PlayerId.P2).stats  # and stays the opponent's secret


def test_a_discarded_card_reports_the_stats_it_prints():
    """The symptom that surfaced the token bug: a card keeping its counters past the battlefield
    kept reporting the stats they bought, so a destroyed Holding still looked like a producer to
    every policy and client reading the view."""
    game = two_seat_game()
    farm = put_in_play(game, holding("farm", gold_production=2))
    farm.adjust_counter("wealth", 3)
    assert project(game, PlayerId.P1).stat(farm, Stat.GOLD_PRODUCTION) == 5

    triggers.resolve_effects(game, [Discard("farm", PlayerId.P1)])

    assert project(game, PlayerId.P1).stat(farm, Stat.GOLD_PRODUCTION) == 2


def _attack_between(face_up: bool) -> GameState:
    """P1 attacking P2, whose one Province holds a card turned ``face_up`` or not."""
    game = two_seat_game()
    province_card(game, "p2-holding", seat=PlayerId.P2, index=0, face_up=face_up)
    resolution.declare_attack(game, PlayerId.P1)
    return game


def test_a_provinces_fortifications_reach_the_view_with_it():
    """A Fortification stands at the battlefield with the Province it defends and is already
    counted in its Strength, so a client drawing only the occupant shows a number it cannot account
    for."""
    game = _attack_between(face_up=True)
    wall = put_in_play(
        game,
        holding("p2-wall", owner=PlayerId.P2, keywords=("Fortification",)),
    )
    game.table.province_attachments[wall.id] = ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0)

    view = project(game, PlayerId.P1)

    assert [card.id for card in view.attack.battlefields[0].province.fortifications] == ["p2-wall"]


def test_a_fortification_belongs_only_to_the_province_it_defends():
    """Every Province reads the same attachment map, so one that ignored the slot would hand each
    battlefield every Fortification on the board."""
    game = two_seat_game()
    for index, card_id in ((0, "p2-wall"), (1, "p2-gate")):
        province_card(game, f"p2-holding{index}", seat=PlayerId.P2, index=index, face_up=True)
        wall = put_in_play(game, holding(card_id, owner=PlayerId.P2, keywords=("Fortification",)))
        game.table.province_attachments[wall.id] = ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, index)
    resolution.declare_attack(game, PlayerId.P1)

    lanes = project(game, PlayerId.P1).attack.battlefields

    assert [[card.id for card in lane.province.fortifications] for lane in lanes] == [
        ["p2-wall"],
        ["p2-gate"],
    ]


def test_a_fortification_the_viewer_cannot_identify_reaches_it_as_a_back():
    """Read out of the redacted snapshot, where a card the viewer may not identify carries its id
    under a different name. Reaching for the wrong one raises rather than degrading, and it takes
    the whole projection down with it: every seat's view, not just this list."""
    game = _attack_between(face_up=True)
    wall = put_in_play(
        game,
        holding("p2-wall", owner=PlayerId.P2, keywords=("Fortification",)),
    )
    game.table.province_attachments[wall.id] = ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0)
    wall.turn_face_down()

    view = project(game, PlayerId.P1)

    assert [card.card_id for card in view.attack.battlefields[0].province.fortifications] == [
        "p2-wall"
    ]


def test_a_battlefields_province_reaches_the_view_at_the_strength_it_has_right_now():
    game = two_seat_game()
    put_in_play(game, stronghold(PlayerId.P2, province_strength=3))
    for index in range(2):
        province_card(game, f"p2-holding{index}", seat=PlayerId.P2, index=index, face_up=True)
    walled = ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0)
    wall = holding("wall", owner=PlayerId.P2, printed_id="makeshift_fortifications")
    attached(game, wall, walled)
    ops.adjust_province_counter(game.table, walled, "wall", 1)
    resolution.declare_attack(game, PlayerId.P1)

    lanes = project(game, PlayerId.P1).attack.battlefields

    assert [lane.province.strength for lane in lanes] == [7, 3]


def test_a_terrain_reaches_the_view_of_its_own_battlefield():
    game = two_seat_game()
    for index in range(2):
        province_card(game, f"p2-holding{index}", seat=PlayerId.P2, index=index, face_up=True)
    resolution.declare_attack(game, PlayerId.P1)
    terrain_at(game, "ground", battlefield=1)

    lanes = project(game, PlayerId.P2).attack.battlefields

    assert [[card.id for card in lane.terrains] for lane in lanes] == [[], ["ground"]]


def test_a_battlefield_at_no_province_projects_an_empty_lane():
    game = _attack_between(face_up=True)
    attack = game.attack
    attack.amend(0, province=None)

    lane = project(game, PlayerId.P1).attack.battlefields[0]

    assert lane.province is None


def test_a_province_with_nothing_attached_carries_no_fortifications():
    game = _attack_between(face_up=True)

    view = project(game, PlayerId.P1)

    assert view.attack.battlefields[0].province.fortifications == ()


def test_a_face_up_province_card_reaches_the_attacker_by_name():
    game = _attack_between(face_up=True)

    view = project(game, PlayerId.P1)

    assert view.attack.battlefields[0].province.occupant.id == "p2-holding"


def test_a_face_down_province_card_reaches_the_attacker_as_a_back():
    """The attack is public, but what is sitting in the Province is not.
    Projecting it out of the table rather than the snapshot would hand the attacker the
    Defender's face-down card."""
    game = _attack_between(face_up=False)

    view = project(game, PlayerId.P1)

    assert isinstance(view.attack.battlefields[0].province.occupant, HiddenCard)


def test_the_defender_sees_its_own_face_down_province_card_as_a_back_too():
    """Redaction hides a face-down card from its owner as well, and the attack view is the same
    projection, so it says the same thing rather than a second opinion."""
    game = _attack_between(face_up=False)

    view = project(game, PlayerId.P2)

    assert isinstance(view.attack.battlefields[0].province.occupant, HiddenCard)


def test_the_attack_view_names_the_cards_a_battle_destroyed():
    """The outcome carries ids, but a client has to show names, and a destroyed card is in a
    discard both seats may read."""
    game = two_seat_game()
    # A name that is not the id, so the assertion cannot pass by echoing what it was given.
    province_card(game, "p2-holding", seat=PlayerId.P2, index=0, name="Kyuden Bayushi")
    resolution.declare_attack(game, PlayerId.P1)
    attack = game.attack
    attack.battlefields = (
        attack.battlefields[0]._replace(
            outcome=BattleOutcome(
                winner=PlayerId.P1,
                destroyed=("p2-holding",),
                province_destroyed=False,
                honor={},
            )
        ),
    ) + attack.battlefields[1:]

    view = project(game, PlayerId.P1)

    assert view.attack.battlefields[0].destroyed_names == ("Kyuden Bayushi",)


def test_a_battlefield_with_no_outcome_names_nothing_destroyed():
    game = two_seat_game()
    province_card(game, "p2-holding", seat=PlayerId.P2, index=0)
    resolution.declare_attack(game, PlayerId.P1)

    view = project(game, PlayerId.P1)

    assert view.attack.battlefields[0].destroyed_names == ()


def test_an_attack_is_shown_in_the_words_and_sequence_of_the_games_ruleset():
    renamed = replace(
        ruleset.SHATTERED_EMPIRE,
        segment_names={**ruleset.SHATTERED_EMPIRE.segment_names, Segment.FIGHT: "Resolve Battles"},
        battle_segments=(BattleSegment.COMBAT, BattleSegment.RESOLUTION),
        battle_segment_names={BattleSegment.COMBAT: "Melee", BattleSegment.RESOLUTION: "Outcome"},
    )
    game = two_seat_game(arc=renamed)
    game.attack = AttackPhase(
        attacker=PlayerId.P1,
        defender=PlayerId.P2,
        battlefields=(BattlefieldInfo(province=ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0)),),
        segment=Segment.FIGHT,
        current=0,
        battle_segment=BattleSegment.COMBAT,
    )

    attack = project(game, PlayerId.P1).attack

    assert attack.segment_name == "Resolve Battles"
    assert attack.battle_segment_name == "Melee"
    assert attack.battle_segments == (BattleSegment.COMBAT, BattleSegment.RESOLUTION)


def test_a_response_step_over_a_battles_resolution_names_the_segment():
    # The last action recorded is whatever preceded the battle, and naming it would tell the seat
    # it is responding to the wrong thing.
    game = two_seat_game()
    game.action_record.action = ActivateAbility("taken")
    game.attack = AttackPhase(
        attacker=PlayerId.P1,
        defender=PlayerId.P2,
        battlefields=(BattlefieldInfo(province=ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0)),),
        current=0,
        battle_segment=BattleSegment.RESOLUTION,
    )
    game.round = ActionRound(
        timings=RESPONSE_TIMINGS, priority=PlayerId.P1, kind=RoundKind.RESPONSE
    )

    assert project(game, PlayerId.P1).responding_to == "the battle's Resolution Segment"
    assert project(game, PlayerId.P2).responding_to == "the battle's Resolution Segment"


def _duelling_game() -> GameState:
    """P1's challenger and P2's rival in a declared duel, each holding one card to focus."""
    game = two_seat_game()
    put_in_play(game, personality("challenger", owner=PlayerId.P1, chi=3))
    put_in_play(game, personality("rival", owner=PlayerId.P2, chi=4))
    for seat in PlayerId:
        card = register(game.table, focus_card(f"{seat.name}-fv", seat, 2))
        game.table.zones[ZoneKey(seat, ZoneRole.HAND)].add(card)
    declare_duel(
        game,
        challenger_duelist="challenger",
        challenged_duelist="rival",
        source="challenger",
    )
    return game


def test_a_duelist_carries_the_cards_attached_to_him():
    # A duel is fought by the whole unit, and the client draws the Personality with what is on him.
    game = _duelling_game()
    attached(game, attachment("blade"), "challenger")

    duel = project(game, PlayerId.P1).duel

    assert [card.id for card in duel.challenger.attached] == ["blade"]
    assert duel.challenged.attached == ()


def test_a_duel_reaches_both_seats_with_the_duel_stats_they_may_read():
    game = _duelling_game()

    for viewer in PlayerId:
        duel = project(game, viewer).duel
        assert duel is not None
        assert (duel.challenger.seat, duel.challenged.seat) == (PlayerId.P1, PlayerId.P2)
        assert (duel.challenger.duel_stat, duel.challenged.duel_stat) == (3, 4)
        assert duel.source_name == "challenger"


def test_a_focused_card_is_its_owners_to_read_and_a_back_to_the_other_seat():
    game = _duelling_game()
    run_stack(game)
    submit(game, DecisionResponse((focus_token("P2-fv"),)))

    mine = project(game, PlayerId.P2).duel.challenged.focused
    theirs = project(game, PlayerId.P1).duel.challenged.focused

    assert [card.id for card in mine] == ["P2-fv"]
    assert [isinstance(card, HiddenCard) for card in theirs] == [True]


def test_a_total_counts_only_the_focused_cards_its_reader_may_see():
    # A seat reads its own focused cards, so its own total moves as it focuses. The other seat's
    # moves only when a card is focused face up, which nothing does yet, so a face-down focus must
    # not shift the number its opponent reads.
    game = _duelling_game()
    run_stack(game)
    submit(game, DecisionResponse((focus_token("P2-fv"),)))

    theirs = project(game, PlayerId.P1).duel
    mine = project(game, PlayerId.P2).duel
    # P2 entered on 4 and has focused one card worth 2. P1 sees the back and reads 4; P2 reads 6.
    assert (theirs.challenger.total, theirs.challenged.total) == (3, 4)
    assert (mine.challenger.total, mine.challenged.total) == (3, 6)

    submit(game, DecisionResponse((STRIKE,)))

    after = project(game, PlayerId.P1).duel
    # Decided, so both totals come off the record and agree for either reader.
    assert (after.challenger.total, after.challenged.total) == (3, 6)
    assert after.winners == (PlayerId.P2,)
    assert after.decided is True


def test_a_duel_that_ended_without_resolution_shows_no_totals():
    # Left unrun, because the state-based rules refuse to drive a cascade while the focus-or-strike
    # question is pending, which a duel that has been offered always has.
    game = _duelling_game()
    ops.remove_card(game.table, game.table.cards_by_id["rival"])
    triggers.enforce_state_based_actions(game)

    duel = project(game, PlayerId.P1).duel

    # No outcome to read, and the duelist that left publishes neither a stat nor a total.
    assert duel.decided is True
    assert (duel.winners, duel.losers) == ((), ())
    assert duel.challenged.duelist is None
    assert (duel.challenged.duel_stat, duel.challenged.total) == (None, None)
    assert duel.challenger.total is None


def test_the_duel_view_says_which_seat_is_being_asked_to_focus():
    game = _duelling_game()
    run_stack(game)

    duel = project(game, PlayerId.P2).duel

    assert duel.option is PlayerId.P2
    assert duel.step is DuelStep.FOCUSING


def test_a_decided_duel_still_shows_what_it_was_decided_on():
    # The duel's last step discards the focused cards, which is exactly when a player is reading
    # the result. The outcome records them, so the view can still show the duel it decided.
    game = _duelling_game()
    run_stack(game)
    submit(game, DecisionResponse((focus_token("P2-fv"),)))
    submit(game, DecisionResponse((STRIKE,)))

    duel = project(game, PlayerId.P1).duel

    assert game.table.zones.get(ZoneKey(PlayerId.P2, ZoneRole.FOCUS)) is None
    assert [card.id for card in duel.challenged.focused] == ["P2-fv"]
    # Face up in a public pile by now, so both seats read the same cards.
    assert [card.id for card in project(game, PlayerId.P2).duel.challenged.focused] == ["P2-fv"]


def test_a_card_announced_out_of_hand_is_not_projected_in_it():
    # A Strategy played from hand sits in its resolution area until it lands (CR, Resolution Area),
    # which is what `cards_in_hand` counts. The zone it was drawn from still holds it, so a client
    # rendering that zone would show it sitting in the hand of the player resolving it.
    game = two_seat_game()
    card = register(game.table, fate_card("played", PlayerId.P1))
    game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(card)

    before = project(game, PlayerId.P1).table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)]
    assert [held.id for held in before.cards] == ["played"]

    game.announced_cards |= {"played"}

    after = project(game, PlayerId.P1).table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)]
    assert after.cards == ()
    # And it is gone from the opponent's reading of that hand too, which is a count of backs.
    theirs = project(game, PlayerId.P2).table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)]
    assert theirs.cards == ()


def test_a_duel_carries_the_card_that_created_it():
    game = _duelling_game()

    duel = project(game, PlayerId.P1).duel

    assert duel.source is not None
    assert duel.source.id == "challenger"
    assert duel.source_name == "challenger"
