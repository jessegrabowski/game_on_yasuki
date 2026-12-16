import pytest

from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.replay.game_log import replay
from yasuki_core.engine.rules.board.queries import units_at
from yasuki_core.engine.rules.effects import AttachCard, DestroyProvince
from yasuki_core.engine.rules.gold.production import effective_gold_production
from yasuki_core.engine.rules.stats.card_values import effective_force
from yasuki_core.engine.rules.triggers import resolve_effects
from yasuki_core.engine.rules.units.membership import attachments_of
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.actions import (
    ActivateAbility,
    DeclareAttack,
    Equip,
    Pass,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    AssignUnits,
    ChooseAbilityTarget,
    ChooseBattlefield,
    ChooseCards,
    Confirm,
    DecisionResponse,
    assignment_token,
    focus_token,
)
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import DeckKey, Location, TableState, ZoneKey, ZoneRole, location_of
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import AttachmentType, Side
from yasuki_core.game_pieces.counters import WEALTH
from yasuki_core.game_pieces.prints import ActionPrint, EventPrint, FatePrint

from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    combat_segment,
    end_phase,
    end_turn,
    fate_card,
    focus_card,
    holding,
    pay,
    personality,
    province_card,
    put_in_play,
    register,
    stronghold,
)
from tests.yasuki_core.engine.rules.conftest import probe_ability
from tests.yasuki_core.engine.rules.duel.conftest import CHALLENGE_ABILITY, CHALLENGE_PROBE


P1 = PlayerId.P1


P2 = PlayerId.P2


ATTACKER, DEFENDER = PlayerId.P1, PlayerId.P2


def _otokoshi_game():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("oto", printed_id="otokoshi_district", gold_production=2))
    put_in_play(state, holding("mkt", printed_id="market", keywords=("Market",), gold_production=1))
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("fd", P1))]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_otokoshi_destroys_itself_to_draw_and_seed_a_market():
    session = _otokoshi_game()
    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)]
    before = len(hand.cards)

    session.act(P1, ActivateAbility("oto"))
    session.submit(P1, DecisionResponse(("mkt",)))

    table = session.game.table
    discard = table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)]
    assert "oto" in {c.id for c in discard.cards}  # destroyed itself as the cost
    assert len(hand.cards) == before + 1  # drew a card
    assert table.cards_by_id["mkt"].counters.get("wealth") == 1  # market seeded a wealth token


def test_otokoshi_is_not_activatable_without_a_market():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("oto", printed_id="otokoshi_district", gold_production=2))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    assert ActivateAbility("oto") not in session.legal_actions(P1)


def test_otokoshi_activation_replays_to_the_same_state():
    session = _otokoshi_game()
    session.act(P1, ActivateAbility("oto"))
    session.submit(P1, DecisionResponse(("mkt",)))
    assert replay(session.log) == session.game


def _ichiba_game(fate_cards: int = 1, ports: int = 1) -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(
        state, holding("ich", printed_id="ichiba_district", keywords=("Market",), gold_production=1)
    )
    for i in range(ports):
        put_in_play(
            state,
            holding(f"port{i}", printed_id="island_wharf", keywords=("Port",), gold_production=2),
        )
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        register(state, fate_card(f"fd{i}", P1)) for i in range(fate_cards)
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_ichiba_banishes_the_top_fate_card_then_boosts_a_target_port():
    session = _ichiba_game(fate_cards=2, ports=1)
    session.act(P1, ActivateAbility("ich"))

    pending = session.game.pending
    assert isinstance(pending, ChooseAbilityTarget) and pending.candidates == ("port0",)
    table = session.game.table
    banished = table.zones[ZoneKey(P1, ZoneRole.FATE_BANISH)]
    assert [c.id for c in banished.cards] == ["fd1"]  # the top (drawn end), not the bottom
    assert [c.id for c in table.decks[DeckKey(P1, Side.FATE)].cards] == ["fd0"]  # the rest

    session.submit(P1, DecisionResponse(("port0",)))
    assert effective_gold_production(session.game, table.cards_by_id["port0"]) == 3  # base 2 + 1


def test_ichiba_is_not_activatable_with_an_empty_fate_deck():
    session = _ichiba_game(fate_cards=0, ports=1)
    assert ActivateAbility("ich") not in session.legal_actions(P1)


def test_ichiba_is_not_activatable_without_a_port():
    session = _ichiba_game(fate_cards=1, ports=0)
    assert ActivateAbility("ich") not in session.legal_actions(P1)


def test_ichiba_activation_replays_to_the_same_state():
    session = _ichiba_game(fate_cards=2, ports=1)
    session.act(P1, ActivateAbility("ich"))
    session.submit(P1, DecisionResponse(("port0",)))
    assert replay(session.log) == session.game


def _bunrakuken_battle(
    followers: tuple[str, ...] = ("sword",), *, defending_follower_force: int = 2
) -> EngineSession:
    """The Combat Segment of an attack led by Bunrakuken, carrying ``followers`` -- Bunrakuken's
    own attached Followers, the pool "Bunrakuken's target Follower" destroys the cost from. The
    Defender brings a 2F Personality with a Follower at ``defending_follower_force``, default 2,
    which a Ranged 2 destroys."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=ATTACKER, index=0)
    province_card(state, "def-prov0", seat=DEFENDER, index=0)
    put_in_play(
        state, personality("bun", owner=ATTACKER, printed_id="yoritomo_bunrakuken", force=4)
    )
    for follower_id in followers:
        attached(
            state,
            attachment(follower_id, attachment_type=AttachmentType.FOLLOWER, force=1),
            "bun",
        )
    put_in_play(state, personality("guard", owner=DEFENDER, force=2))
    attached(
        state,
        attachment(
            "ashigaru",
            owner=DEFENDER,
            attachment_type=AttachmentType.FOLLOWER,
            force=defending_follower_force,
        ),
        "guard",
    )
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(ATTACKER, DeclareAttack())
    session.submit(ATTACKER, DecisionResponse(("bun@0",)))
    session.submit(DEFENDER, DecisionResponse(("guard@0",)))
    session.submit(ATTACKER, DecisionResponse(("0",)))
    session.act(DEFENDER, Pass())
    session.act(ATTACKER, Pass())
    session.act(DEFENDER, Pass())
    return session


def _in_play(session: EngineSession, card_id: str) -> bool:
    table = session.game.table
    return table.cards_by_id[card_id] in table.battlefield.cards


def test_bunrakuken_destroys_its_own_follower_to_make_the_ranged_attack():
    session = _bunrakuken_battle()

    session.act(ATTACKER, ActivateAbility("bun"))
    session.submit(ATTACKER, DecisionResponse(("ashigaru",)))

    assert not _in_play(session, "sword")  # destroyed to pay the cost
    assert not _in_play(session, "ashigaru")  # the Ranged 2 destroyed the target


def test_bunrakuken_spares_a_follower_the_ranged_2_cannot_reach():
    """Ranged X destroys only a target at X Force or less (CR, Ranged Attack), so a 3F Follower
    survives -- and the Follower Bunrakuken paid is gone either way."""
    session = _bunrakuken_battle(defending_follower_force=3)

    session.act(ATTACKER, ActivateAbility("bun"))
    session.submit(ATTACKER, DecisionResponse(("ashigaru",)))

    assert _in_play(session, "ashigaru")
    assert not _in_play(session, "sword")


def test_bunrakuken_is_not_activatable_with_no_follower_to_destroy():
    session = _bunrakuken_battle(followers=())
    assert ActivateAbility("bun") not in session.legal_actions(ATTACKER)


def test_bunrakuken_lets_the_seat_choose_which_of_his_followers_to_destroy():
    session = _bunrakuken_battle(followers=("sword", "bow"))

    session.act(ATTACKER, ActivateAbility("bun"))
    session.submit(ATTACKER, DecisionResponse(("bow",)))  # which of Bunrakuken's Followers
    session.submit(ATTACKER, DecisionResponse(("ashigaru",)))  # the Ranged Attack's target

    assert not _in_play(session, "bow")
    assert _in_play(session, "sword")  # only the chosen Follower was destroyed
    assert not _in_play(session, "ashigaru")


def test_bunrakuken_activation_replays_to_the_same_state():
    session = _bunrakuken_battle()
    session.act(ATTACKER, ActivateAbility("bun"))
    session.submit(ATTACKER, DecisionResponse(("ashigaru",)))
    assert replay(session.log) == session.game


def _mantis_kama_battle(
    *,
    defender_followers: tuple[str, ...] = ("f1", "f2"),
    home_followers: tuple[str, ...] = (),
) -> EngineSession:
    """The Combat Segment of an attack where the Attacker's Personality wields Mantis Kama, and
    the Defender brings a Personality with ``defender_followers`` -- the pool "one or two target
    Followers" is drawn from. ``home_followers`` go on a second Defender who stays home, so they
    are in play but beyond the battle. Default none."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=ATTACKER, index=0)
    province_card(state, "def-prov0", seat=DEFENDER, index=0)
    put_in_play(state, personality("wielder", owner=ATTACKER, force=3))
    attached(state, attachment("kama", owner=ATTACKER, printed_id="mantis_kama"), "wielder")
    put_in_play(state, personality("guard", owner=DEFENDER, force=3))
    for follower_id in defender_followers:
        attached(
            state,
            attachment(
                follower_id, owner=DEFENDER, attachment_type=AttachmentType.FOLLOWER, force=3
            ),
            "guard",
        )
    if home_followers:
        put_in_play(state, personality("homebody", owner=DEFENDER, force=3))
        for follower_id in home_followers:
            attached(
                state,
                attachment(
                    follower_id, owner=DEFENDER, attachment_type=AttachmentType.FOLLOWER, force=3
                ),
                "homebody",
            )
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(ATTACKER, DeclareAttack())
    session.submit(ATTACKER, DecisionResponse(("wielder@0",)))
    session.submit(DEFENDER, DecisionResponse(("guard@0",)))
    session.submit(ATTACKER, DecisionResponse(("0",)))
    session.act(DEFENDER, Pass())
    session.act(ATTACKER, Pass())
    session.act(DEFENDER, Pass())
    return session


def test_mantis_kama_gives_a_target_personality_minus_two_force():
    session = _mantis_kama_battle(defender_followers=())

    session.act(ATTACKER, ActivateAbility("kama"))
    session.submit(ATTACKER, DecisionResponse(("guard",)))

    table = session.game.table
    assert effective_force(session.game, table.cards_by_id["guard"]) == 1  # base 3 - 2
    assert table.cards_by_id["kama"].bowed  # paid the Battle, Bow cost


def test_mantis_kama_may_hit_a_second_target_follower():
    session = _mantis_kama_battle()

    session.act(ATTACKER, ActivateAbility("kama"))
    session.submit(ATTACKER, DecisionResponse(("f1",)))
    session.submit(ATTACKER, DecisionResponse(("f2",)))

    table = session.game.table
    assert effective_force(session.game, table.cards_by_id["f1"]) == 1  # base 3 - 2
    assert effective_force(session.game, table.cards_by_id["f2"]) == 1  # base 3 - 2


def test_mantis_kama_the_second_follower_is_optional():
    session = _mantis_kama_battle()

    session.act(ATTACKER, ActivateAbility("kama"))
    session.submit(ATTACKER, DecisionResponse(("f1",)))
    session.submit(ATTACKER, DecisionResponse(()))  # decline a second target

    table = session.game.table
    assert effective_force(session.game, table.cards_by_id["f1"]) == 1
    assert effective_force(session.game, table.cards_by_id["f2"]) == 3  # untouched


def test_mantis_kama_does_not_reach_a_second_follower_away_from_the_battle():
    """The second Follower is picked through a Choose the effect raises, which the central target
    filter never sees, so the Rules of Location have to hold here too (CR, Rules of Location)."""
    session = _mantis_kama_battle(defender_followers=("f1",), home_followers=("faraway",))

    session.act(ATTACKER, ActivateAbility("kama"))
    assert "faraway" not in session.game.pending.candidates
    session.submit(ATTACKER, DecisionResponse(("f1",)))

    table = session.game.table
    assert session.game.pending is None  # nothing at the battle left to offer
    assert effective_force(session.game, table.cards_by_id["faraway"]) == 3  # untouched


def test_mantis_kama_is_not_activatable_outside_battle():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("wielder", owner=ATTACKER, force=3))
    attached(state, attachment("kama", owner=ATTACKER, printed_id="mantis_kama"), "wielder")
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.SHATTERED_EMPIRE)
    assert ActivateAbility("kama") not in session.legal_actions(ATTACKER)


def test_mantis_kama_activation_replays_to_the_same_state():
    session = _mantis_kama_battle()
    session.act(ATTACKER, ActivateAbility("kama"))
    session.submit(ATTACKER, DecisionResponse(("f1",)))
    session.submit(ATTACKER, DecisionResponse(("f2",)))
    assert replay(session.log) == session.game


def _stormfront_session(*, naval: bool = True, enemy_force: int = 0) -> EngineSession:
    """P1 holds the Stormfront, a Holding to reward, and one Personality to raid with, against an
    enemy of ``enemy_force`` or an empty defense."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, stronghold(P1, printed_id="the_shattered_stormfront_of_the_mantis"))
    put_in_play(state, holding("dock"))
    kw = (keywords.NAVAL,) if naval else ()
    put_in_play(state, personality("sailor", force=3, keywords=kw))
    if enemy_force:
        put_in_play(state, personality("guard", owner=P2, force=enemy_force))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _raid_with_the_stormfront(session: EngineSession, *, defenders: tuple[str, ...] = ()) -> None:
    """Take the Stormfront's Open action at the dock, assign the sailor, and fight the raid out."""
    session.act(P1, ActivateAbility("P1-SH"))
    asked = session.game.pending
    session.submit(asked.seat, DecisionResponse(("dock",)))
    assign = session.game.pending
    assert isinstance(assign, AssignUnits) and assign.seat is P1
    session.submit(P1, DecisionResponse((assignment_token("sailor", 0),)))
    session.submit(P2, DecisionResponse(tuple(assignment_token(d, 0) for d in defenders)))
    choice = session.game.pending
    assert isinstance(choice, ChooseBattlefield)
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    for _ in range(20):
        if session.game.attack is None:
            return
        session.act(session.game.round.priority, Pass())
    raise AssertionError("the raid never ended")


def test_the_stormfront_pays_its_holding_a_wealth_token_for_a_won_raid():
    session = _stormfront_session()

    _raid_with_the_stormfront(session)

    assert session.game.attack is None
    assert session.game.table.cards_by_id["dock"].counters.get(WEALTH.key) == 1


def test_the_stormfronts_raid_spares_its_naval_personality_the_resolution_bow():
    session = _stormfront_session()

    _raid_with_the_stormfront(session)

    sailor = session.game.table.cards_by_id["sailor"]
    assert not sailor.bowed
    assert location_of(session.game.table, sailor).is_home


def test_the_stormfronts_raid_bows_a_spared_personalitys_followers():
    # The card spares "your Naval Personalities", not their units.
    session = _stormfront_session()
    attached(
        session.game,
        attachment("oar", attachment_type=AttachmentType.FOLLOWER),
        "sailor",
    )

    _raid_with_the_stormfront(session)

    assert not session.game.table.cards_by_id["sailor"].bowed
    assert session.game.table.cards_by_id["oar"].bowed


def test_a_personality_without_naval_is_bowed_by_the_raids_resolution():
    session = _stormfront_session(naval=False)

    _raid_with_the_stormfront(session)

    assert session.game.table.cards_by_id["sailor"].bowed


def test_a_lost_raid_pays_the_stormfront_nothing():
    session = _stormfront_session(enemy_force=9)

    _raid_with_the_stormfront(session, defenders=("guard",))

    assert not any(card.id == "sailor" for card in session.game.table.battlefield.cards)
    assert session.game.table.cards_by_id["dock"].counters.get(WEALTH.key) is None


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


def test_overwhelmed_destroys_the_enemys_highest_force_personality_when_he_moves_none_home():
    session = _overwhelmed_battle()

    session.act(P1, PlayStrategy("overwhelmed"))
    pending = session.game.pending
    assert pending.seat is P2 and pending.accepts(DecisionResponse(()))
    session.submit(P2, DecisionResponse(()))

    assert _on_table(session) == {"aide", "first"}


def test_overwhelmed_destroys_nobody_when_the_enemy_moves_two_units_home():
    session = _overwhelmed_battle()

    session.act(P1, PlayStrategy("overwhelmed"))
    assert not session.game.pending.accepts(DecisionResponse(("first",)))
    session.submit(P2, DecisionResponse(("first", "second")))

    game = session.game
    assert _on_table(session) == {"aide", "first", "second"}
    assert all(
        location_of(game.table, game.table.cards_by_id[card_id]) == Location.home(P2)
        for card_id in ("first", "second")
    )


def test_overwhelmeds_destruction_raises_the_enemys_yu():
    session = _overwhelmed_battle(enemy="bayushi_purimu")

    session.act(P1, PlayStrategy("overwhelmed"))
    session.submit(P2, DecisionResponse(()))

    pending = session.game.pending
    assert isinstance(pending, ChooseCards) and pending.resolver == "bayushi_purimu"


def test_overwhelmeds_cost_raises_no_yu_for_your_own_personality():
    session = _overwhelmed_battle(champion="bayushi_purimu")

    session.act(P1, PlayStrategy("overwhelmed"))

    assert "champion" not in _on_table(session)
    assert session.game.pending.resolver == "overwhelmed_units"


def test_overwhelmed_asks_each_side_to_choose_among_tied_highest_force():
    session = _overwhelmed_battle(aide_force=5, first_force=4)

    session.act(P1, PlayStrategy("overwhelmed"))
    assert set(session.game.pending.candidates) == {"champion", "aide"}
    session.submit(P1, DecisionResponse(("aide",)))
    session.submit(P2, DecisionResponse(()))
    assert set(session.game.pending.candidates) == {"first", "second"}
    session.submit(P2, DecisionResponse(("first",)))

    assert _on_table(session) == {"champion", "second"}


# --- Defeat the Reserves ---


def _reserves_battle(*, highest_chi: int) -> EngineSession:
    """P1's raider against three of P2's Personalities, the first with ``highest_chi`` Chi and the
    others with 1, and Defeat the Reserves in P1's hand."""
    reserves = L5RCard.of(
        ActionPrint,
        id="reserves",
        printed_id="defeat_the_reserves",
        name="Defeat the Reserves",
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
    )
    cards = [
        personality("raider"),
        personality("captain", owner=P2, chi=highest_chi),
        personality("second", owner=P2, chi=1),
        personality("third", owner=P2, chi=1),
    ]
    p2_army = {"captain": 0, "second": 0, "third": 0}
    return combat_segment(cards, {"raider": 0}, p2_army, in_hand=[reserves])


def _p2_units_at_the_battle(session: EngineSession) -> set[str]:
    return {card.id for card in units_at(session.game, 0, P2)}


def test_defeat_the_reserves_has_the_player_move_units_home_until_none_exceed_the_chi():
    session = _reserves_battle(highest_chi=1)

    session.act(P1, PlayStrategy("reserves"))
    session.submit(P1, DecisionResponse(("P2",)))
    assert session.game.pending.seat is P2
    session.submit(P2, DecisionResponse(("third",)))
    session.submit(P2, DecisionResponse(("second",)))

    assert session.game.pending is None
    assert _p2_units_at_the_battle(session) == {"captain"}


@pytest.mark.parametrize("highest_chi", [3, 4])
def test_defeat_the_reserves_moves_nothing_while_the_units_are_within_the_chi(highest_chi):
    session = _reserves_battle(highest_chi=highest_chi)

    session.act(P1, PlayStrategy("reserves"))
    session.submit(P1, DecisionResponse(("P2",)))

    assert _p2_units_at_the_battle(session) == {"captain", "second", "third"}


def _archers_battle():
    """The Combat Segment of P1's attack, the Archers attached to the attacking Personality.

    The Defender brings a 2F Personality carrying a 2F Follower, so a Ranged 2 destroys either and
    a Fear 2 bows either.
    """
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=ATTACKER, index=0)
    province_card(state, "def-prov0", seat=DEFENDER, index=0)
    put_in_play(state, personality("hero", owner=ATTACKER, force=4))
    attached(
        state,
        attachment(
            "archers",
            attachment_type=AttachmentType.FOLLOWER,
            force=2,
            printed_id="incendiary_archers",
        ),
        "hero",
    )
    put_in_play(state, personality("guard", owner=DEFENDER, force=2))
    attached(
        state,
        attachment("ashigaru", owner=DEFENDER, attachment_type=AttachmentType.FOLLOWER, force=2),
        "guard",
    )
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(ATTACKER, DeclareAttack())
    session.submit(ATTACKER, DecisionResponse(("hero@0",)))
    session.submit(DEFENDER, DecisionResponse(("guard@0",)))
    session.submit(ATTACKER, DecisionResponse(("0",)))
    session.act(DEFENDER, Pass())
    session.act(ATTACKER, Pass())
    session.act(DEFENDER, Pass())
    return session


def test_both_of_the_archers_abilities_are_offered():
    """ "Battle, :bow:: :ranged: 2. Battle: :fear: 2." Both are Battle, so the designator says
    nothing about which is which and only the key tells them apart."""
    session = _archers_battle()

    offered = [
        action
        for action in session.legal_actions(ATTACKER)
        if isinstance(action, ActivateAbility) and action.card_id == "archers"
    ]

    assert offered == [
        ActivateAbility("archers", "ranged"),
        ActivateAbility("archers", "fear"),
    ]


def test_the_ranged_attack_bows_the_archers_and_destroys_its_target():
    session = _archers_battle()

    session.act(ATTACKER, ActivateAbility("archers", "ranged"))
    session.submit(ATTACKER, DecisionResponse(("ashigaru",)))

    assert not _in_play(session, "ashigaru")
    assert session.game.table.cards_by_id["archers"].bowed  # the :bow: it paid


def test_the_fear_bows_its_target_and_costs_nothing():
    """The second ability prints no cost, so the Archers stay standing. Which is what makes taking
    the wrong one of the two a real mistake rather than a cosmetic one."""
    session = _archers_battle()

    session.act(ATTACKER, ActivateAbility("archers", "fear"))
    session.submit(ATTACKER, DecisionResponse(("ashigaru",)))

    assert _in_play(session, "ashigaru")  # Fear bows, it does not destroy
    assert session.game.table.cards_by_id["ashigaru"].bowed
    assert not session.game.table.cards_by_id["archers"].bowed


def test_a_keyed_archers_activation_replays():
    session = _archers_battle()
    session.act(ATTACKER, ActivateAbility("archers", "fear"))
    session.submit(ATTACKER, DecisionResponse(("ashigaru",)))

    assert replay(session.log) == session.game


def _rout_battle() -> EngineSession:
    """The Combat Segment of P1's attack, with Rout in the Defender's hand. The Attacker sends a
    Personality carrying an Item and a Follower, and the Defender sends a plain one."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=ATTACKER, index=0)
    province_card(state, "def-prov0", seat=DEFENDER, index=0)
    put_in_play(state, holding("mine", owner=DEFENDER, gold_production=2))
    put_in_play(state, personality("raider", owner=ATTACKER, force=3))
    attached(state, attachment("naginata", force_modifier=1), "raider")
    attached(
        state,
        attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER, force=1),
        "raider",
    )
    put_in_play(state, personality("guard", owner=DEFENDER, force=2))
    state.zones[ZoneKey(DEFENDER, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="rout",
                name="Rout",
                printed_id="rout",
                side=Side.FATE,
                owner=DEFENDER,
                gold_cost=1,
            ),
        )
    )
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(ATTACKER, DeclareAttack())
    session.submit(ATTACKER, DecisionResponse(("raider@0",)))
    session.submit(DEFENDER, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    session.act(DEFENDER, Pass())
    session.act(ATTACKER, Pass())
    return session


def _play_rout(session: EngineSession) -> tuple[str, ...]:
    session.act(DEFENDER, PlayStrategy("rout"))
    pay(session, DEFENDER)
    return session.game.pending.candidates


def test_rout_targets_a_unit_on_either_side():
    """A unit is a Personality and what is attached to him (CR, Unit), and the card names no side."""
    session = _rout_battle()

    assert set(_play_rout(session)) == {"raider", "guard"}


def test_the_targeted_unit_goes_home_and_loses_the_chosen_attachment():
    session = _rout_battle()
    _play_rout(session)

    session.submit(DEFENDER, DecisionResponse(("raider",)))
    session.submit(DEFENDER, DecisionResponse(("naginata",)))

    game = session.game
    raider = game.table.cards_by_id["raider"]
    assert location_of(game.table, raider).is_home
    assert [card.id for card in attachments_of(game, raider)] == ["ashigaru"]


def test_the_seat_playing_it_chooses_among_the_units_attachments():
    session = _rout_battle()
    _play_rout(session)

    session.submit(DEFENDER, DecisionResponse(("raider",)))

    pending = session.game.pending
    assert pending.seat is DEFENDER
    assert set(pending.candidates) == {"naginata", "ashigaru"}


def test_a_unit_carrying_nothing_only_goes_home():
    session = _rout_battle()
    _play_rout(session)

    session.submit(DEFENDER, DecisionResponse(("guard",)))

    game = session.game
    assert location_of(game.table, game.table.cards_by_id["guard"]).is_home
    assert game.pending is None


# --- Harsh Choices ---


def _harsh_game(*, other_provinces=1, fate_cards=5) -> EngineSession:
    """A session with Harsh Choices face-up in P1's Province 0, plus ``other_provinces`` more so the
    seat is not left with none, and a Fate deck deep enough to draw three from."""
    state = TableState.empty_two_seat()
    province_card(state, "harsh", printed_id="harsh_choices", name="Harsh Choices", index=0)
    for index in range(1, other_provinces + 1):
        province_card(state, f"other{index}", gold_cost=2, index=index)
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        register(
            state,
            L5RCard.of(
                FatePrint, id=f"f{i}", printed_id=f"f{i}", name=f"F{i}", side=Side.FATE, owner=P1
            ),
        )
        for i in range(fate_cards)
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _hand(session) -> list[str]:
    return [c.id for c in session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards]


def test_harsh_choices_is_offered_from_its_province():
    session = _harsh_game()
    assert ActivateAbility("harsh") in session.legal_actions(P1)


def test_it_destroys_its_own_province_and_draws_three():
    session = _harsh_game()
    before = len(_hand(session))
    session.act(P1, ActivateAbility("harsh"))

    assert ZoneKey(P1, ZoneRole.PROVINCE, 0) not in session.game.table.zones  # the Province is gone
    assert len(_hand(session)) == before + 3


def test_the_event_goes_to_the_discard_with_the_province_it_destroyed():
    """Destroying a Province discards its contents face-up, so the Event is spent by the same
    stroke rather than needing a discard of its own."""
    session = _harsh_game()
    session.act(P1, ActivateAbility("harsh"))

    discard = session.game.table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)]
    assert "harsh" in {c.id for c in discard.cards}
    assert session.game.table.cards_by_id["harsh"].face_up


def test_it_leaves_the_seats_other_provinces_alone():
    session = _harsh_game(other_provinces=3)
    session.act(P1, ActivateAbility("harsh"))

    remaining = {
        key.idx
        for key in session.game.table.zones
        if key.owner is P1 and key.role is ZoneRole.PROVINCE
    }
    assert remaining == {1, 2, 3}


def test_destroying_a_province_replays_to_the_same_state():
    session = _harsh_game()
    session.act(P1, ActivateAbility("harsh"))
    assert replay(session.log) == session.game


def test_destroying_a_province_that_is_already_gone_is_a_no_op():
    """Two Events in one Province both resolving, or a Province destroyed by anything else first.
    The effect finds nothing to destroy rather than raising on a missing zone."""
    session = _harsh_game()
    gone = ZoneKey(P1, ZoneRole.PROVINCE, 0)
    session.act(P1, ActivateAbility("harsh"))
    assert gone not in session.game.table.zones

    before = len(session.game.table.zones)
    resolve_effects(session.game, [DestroyProvince(P1, gone)])

    assert len(session.game.table.zones) == before


# --- Enlistment ---


def _enlistment_game() -> EngineSession:
    """Enlistment in play for P1, P1's hero beside it and a 0-Gold Follower in P1's hand, with
    cards in both Fate decks to draw."""
    state = TableState.empty_two_seat()
    enlistment = L5RCard.of(
        EventPrint,
        id="enlistment",
        name="Enlistment",
        printed_id="enlistment",
        side=Side.DYNASTY,
        owner=P1,
    )
    put_in_play(state, enlistment)
    put_in_play(state, personality("hero"))
    follower = attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER)
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, follower))
    for seat in (P1, P2):
        state.decks[DeckKey(seat, Side.FATE)].cards = [
            register(state, fate_card(f"{seat.name}-{index}", seat)) for index in range(6)
        ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _equip_the_follower(session: EngineSession) -> None:
    session.act(P1, Equip("ashigaru"))
    session.submit(P1, DecisionResponse(("hero",)))


def _fate_deck_size(session: EngineSession) -> int:
    return len(session.game.table.decks[DeckKey(P1, Side.FATE)].cards)


@pytest.mark.parametrize(("draws", "drawn"), [(True, 2), (False, 1)], ids=["draws", "declines"])
def test_enlistment_offers_a_card_before_the_turn_ends_after_equipping_a_follower(draws, drawn):
    session = _enlistment_game()
    _equip_the_follower(session)

    end_turn(session)
    asked = session.game.pending
    assert isinstance(asked, Confirm)
    deck = _fate_deck_size(session)
    session.submit(P1, DecisionResponse(asked.candidates if draws else ()))

    assert deck - _fate_deck_size(session) == drawn


def test_enlistment_counts_a_follower_equipped_on_the_other_players_turn():
    session = _enlistment_game()
    end_turn(session)
    session.act(P2, Pass())
    _equip_the_follower(session)

    end_turn(session)
    end_turn(session)

    assert session.game.active is P1
    assert isinstance(session.game.pending, Confirm)


@pytest.mark.parametrize("attached_by_effect", [False, True], ids=["nothing", "attached"])
def test_enlistment_offers_nothing_without_an_equipped_follower(attached_by_effect):
    session = _enlistment_game()
    if attached_by_effect:
        resolve_effects(session.game, [AttachCard("ashigaru", "hero")])

    end_turn(session)

    assert session.game.active is P2
    assert session.game.pending is None


def _duel_with_weigh_the_cost(*, p1_spare: int = 1) -> TableState:
    """P1's challenger against P2's rival, with Weigh the Cost and ``p1_spare`` other focusable
    cards in P1's hand.

    P2 holds one more card than P1 needs focuses, because the duelists alternate and a seat with
    nothing left to focus strikes, which ends the focusing for both.
    """
    state = TableState.empty_two_seat()
    put_in_play(state, personality("challenger", owner=P1, chi=3, printed_id=CHALLENGE_PROBE))
    put_in_play(state, personality("rival", owner=P2, chi=3))
    held = [focus_card("weigh", P1, 3, printed_id="weigh_the_cost")]
    held += [focus_card(f"P1-spare{index}", P1, 1) for index in range(p1_spare)]
    held += [focus_card(f"P2-plain{index}", P2, 1) for index in range(p1_spare + 1)]
    for card in held:
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    return state


def test_weigh_the_cost_adds_a_point_to_itself_and_to_the_card_you_pick():
    # Printed Focus Values are 3 on Weigh the Cost and 1 on the spare, so the seat totals its Chi
    # of 3 plus 4 plus 2 once both points land.
    state = _duel_with_weigh_the_cost()
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P1, ActivateAbility("challenger"))
        session.submit(P1, DecisionResponse(("rival",)))
        session.submit(P2, DecisionResponse((focus_token("P2-plain0"),)))
        session.submit(P1, DecisionResponse((focus_token("weigh"),)))
        session.submit(P2, DecisionResponse((focus_token("P2-plain1"),)))
        session.submit(P1, DecisionResponse((focus_token("P1-spare0"),)))

        pending = session.game.pending
        assert isinstance(pending, ChooseCards)
        assert pending.candidates == ("P1-spare0",)
        session.submit(P1, DecisionResponse(("P1-spare0",)))

        assert session.game.duel.outcome.totals == {P1: 3 + 4 + 2, P2: 3 + 1 + 1}


def test_weigh_the_cost_asks_nothing_when_it_is_the_only_card_you_focused():
    # "One other of your focused cards" has nothing to name, and a choice of one from none would
    # pend with no answer that satisfies it. The card's own point still applies.
    state = _duel_with_weigh_the_cost(p1_spare=0)
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P1, ActivateAbility("challenger"))
        session.submit(P1, DecisionResponse(("rival",)))
        session.submit(P2, DecisionResponse((focus_token("P2-plain0"),)))
        session.submit(P1, DecisionResponse((focus_token("weigh"),)))

        assert session.game.pending is None
        assert session.game.duel.outcome.totals == {P1: 3 + 4, P2: 3 + 1}


def test_weigh_the_cost_cannot_add_its_point_to_the_opponents_focused_card():
    # "Of your focused cards": the other seat's focusing area is not a candidate.
    state = _duel_with_weigh_the_cost()
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P1, ActivateAbility("challenger"))
        session.submit(P1, DecisionResponse(("rival",)))
        session.submit(P2, DecisionResponse((focus_token("P2-plain0"),)))
        session.submit(P1, DecisionResponse((focus_token("weigh"),)))
        session.submit(P2, DecisionResponse((focus_token("P2-plain1"),)))
        session.submit(P1, DecisionResponse((focus_token("P1-spare0"),)))

        assert set(session.game.pending.candidates) == {"P1-spare0"}


def test_weigh_the_cost_replays_to_the_same_board():
    state = _duel_with_weigh_the_cost()
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P1, ActivateAbility("challenger"))
        session.submit(P1, DecisionResponse(("rival",)))
        session.submit(P2, DecisionResponse((focus_token("P2-plain0"),)))
        session.submit(P1, DecisionResponse((focus_token("weigh"),)))
        session.submit(P2, DecisionResponse((focus_token("P2-plain1"),)))
        session.submit(P1, DecisionResponse((focus_token("P1-spare0"),)))
        session.submit(P1, DecisionResponse(("P1-spare0",)))

        assert replay(session.log).table == session.game.table
