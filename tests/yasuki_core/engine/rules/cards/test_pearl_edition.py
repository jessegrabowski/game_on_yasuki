from yasuki_core import ruleset
from yasuki_core.engine import ops
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.replay.game_log import replay
from yasuki_core.engine.rules.abilities.activation import action_targets
from yasuki_core.engine.rules.board.queries import has_keyword
from yasuki_core.engine.rules.duel.records import DuelOutcome
from yasuki_core.engine.rules.stats.card_values import effective_chi
from yasuki_core.engine.rules.stats.ongoing_grants import named_duel_stat
from yasuki_core.engine.rules.triggers import answered_action
from yasuki_core.engine.rules.turn.structure import RoundKind
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.actions import (
    ActivateAbility,
    DeclareAttack,
    Pass,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseCards,
    DecisionResponse,
    STRIKE,
    assignment_token,
    focus_token,
)
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import TableState, ZoneKey, ZoneRole, location_of
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.prints import ActionPrint, FatePrint

from tests.yasuki_core.engine.builders import (
    combat_segment,
    end_phase,
    end_turn,
    focus_card,
    holding,
    personality,
    province_card,
    put_in_play,
    register,
    stronghold,
    two_seat_game,
)
from tests.yasuki_core.engine.rules.conftest import probe_ability
from tests.yasuki_core.engine.rules.duel.conftest import CHALLENGE_ABILITY, CHALLENGE_PROBE


P1, P2 = PlayerId.P1, PlayerId.P2


# --- Double Chi ---


def _double_chi_duel(*, performers: tuple[str, ...] = ("priest",)) -> EngineSession:
    """P1's challenger about to duel P2's rival, both with 3 Chi. P1 holds Double Chi and a card
    of Focus Value 2 and controls a Shugenja per id in ``performers``. P2 holds a card of Focus
    Value 1."""
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    put_in_play(state, personality("mine", owner=P1, printed_id=CHALLENGE_PROBE, chi=3))
    for performer in performers:
        put_in_play(state, personality(performer, owner=P1, keywords=(keywords.SHUGENJA,)))
    put_in_play(state, personality("theirs", owner=P2, chi=3))
    kiho = L5RCard.of(
        ActionPrint,
        id="kiho",
        printed_id="double_chi",
        name="Double Chi",
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
        keywords=(keywords.KIHO,),
    )
    for card in (kiho, focus_card("P1-two", P1, 2), focus_card("P2-one", P2, 1)):
        _in_hand(state, card)
    return EngineSession.start(state, P1, ruleset=ruleset.IMPERIAL)


def _challenge_with_mine(session: EngineSession) -> None:
    session.act(P1, ActivateAbility("mine"))
    session.submit(P1, DecisionResponse(("theirs",)))


def test_double_chi_doubles_the_focus_values_played_for_its_target():
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = _double_chi_duel()
        _challenge_with_mine(session)

        session.act(P1, PlayStrategy("kiho"))
        session.submit(P1, DecisionResponse(("mine",)))

        mine = session.game.table.cards_by_id["mine"]
        assert session.game.table.cards_by_id["priest"].bowed
        assert has_keyword(session.game, mine, keywords.DOUBLE_CHI)

        session.submit(P2, DecisionResponse((focus_token("P2-one"),)))
        # P2 has nothing left to focus once P1 has, so the duel strikes for it.
        session.submit(P1, DecisionResponse((focus_token("P1-two"),)))

        assert session.game.duel.outcome.totals == {P1: 3 + 2 * 2, P2: 3 + 1}
        assert not has_keyword(session.game, mine, keywords.DOUBLE_CHI)
        assert replay(session.log).table == session.game.table


def test_double_chis_target_is_not_among_the_targets_of_the_action_that_created_the_duel():
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = _double_chi_duel()
        _challenge_with_mine(session)
        assert session.game.round.kind is RoundKind.DUEL_WINDOW
        assert action_targets(answered_action(session.game)) == ("theirs",)

        session.act(P1, PlayStrategy("kiho"))
        session.submit(P1, DecisionResponse(("mine",)))

        assert action_targets(answered_action(session.game)) == ("theirs",)


def test_double_chi_is_offered_only_as_the_personality_enters_the_duel():
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = _double_chi_duel()
        assert PlayStrategy("kiho") not in session.legal_actions(P1)

        _challenge_with_mine(session)
        assert PlayStrategy("kiho") in session.legal_actions(P1)

        session.act(P1, Pass())
        session.submit(P2, DecisionResponse((focus_token("P2-one"),)))

        assert PlayStrategy("kiho") not in session.legal_actions(P1)


def test_double_chi_asks_which_monk_or_shugenja_performs_it_when_there_are_several():
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = _double_chi_duel(performers=("priest", "acolyte"))
        _challenge_with_mine(session)

        session.act(P1, PlayStrategy("kiho"))
        assert session.game.pending.candidates == ("priest", "acolyte")
        session.submit(P1, DecisionResponse(("acolyte",)))
        session.submit(P1, DecisionResponse(("mine",)))

        cards = session.game.table.cards_by_id
        assert (cards["acolyte"].bowed, cards["priest"].bowed) == (True, False)
        assert has_keyword(session.game, cards["mine"], keywords.DOUBLE_CHI)
        assert replay(session.log).table == session.game.table


def test_double_chi_is_not_offered_with_no_unbowed_monk_or_shugenja_to_perform_it():
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = _double_chi_duel()
        session.game.table.cards_by_id["priest"].bow()
        _challenge_with_mine(session)

        assert PlayStrategy("kiho") not in session.legal_actions(P1)


# --- Fantastic Gardens ---


def _gardens_game():
    """The Gardens in play, in the Action phase a Limited ability is taken in."""
    game = two_seat_game()
    put_in_play(game, holding("gardens", printed_id="fantastic_gardens", name="the Gardens"))
    return EngineSession.start(game.table, P1, ruleset=ruleset.IMPERIAL)


def test_bowing_the_gardens_gains_two_honor():
    session = _gardens_game()

    session.act(P1, ActivateAbility("gardens"))

    game = session.game
    assert game.table.seats[P1].honor == 2
    assert game.table.cards_by_id["gardens"].bowed is True


def test_the_gardens_may_be_bowed_again_the_same_turn():
    """Repeatable: bowing is the only thing rationing it, so a Gardens straightened again pays out
    a second time."""
    session = _gardens_game()

    session.act(P1, ActivateAbility("gardens"))
    session.game.table.cards_by_id["gardens"].unbow()
    session.act(PlayerId.P2, Pass())  # priority alternates; the turn is still P1's

    session.act(P1, ActivateAbility("gardens"))

    assert session.game.table.seats[P1].honor == 4


def test_the_gardens_are_withheld_while_bowed():
    session = _gardens_game()
    session.game.table.cards_by_id["gardens"].bow()

    assert ActivateAbility("gardens") not in session.legal_actions(P1)


def test_the_gardens_are_withheld_on_another_seats_turn():
    """Limited rather than Open: only the active player may take it, so its own controller cannot
    use it while the turn belongs to someone else."""
    session = _gardens_game()
    end_turn(session)

    assert session.game.active is PlayerId.P2
    assert ActivateAbility("gardens") not in session.legal_actions(P1)


def test_the_gardens_replay_to_the_same_board():
    session = _gardens_game()
    session.act(P1, ActivateAbility("gardens"))

    assert replay(session.log).table == session.game.table


# --- Poisoned Weapon ---


def _poisoned_weapon_duel(*, chi: int = 5) -> EngineSession:
    """A duel P1's challenger starts against P2's rival, with Poisoned Weapon in P2's hand.

    The duel is created by an ability rather than written onto the game, so every input is on the
    tape and the whole thing replays.
    """
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    put_in_play(
        state, register(state, personality("mine", owner=P1, printed_id=CHALLENGE_PROBE, chi=chi))
    )
    put_in_play(state, register(state, personality("theirs", owner=P2, chi=3)))
    weapon = register(
        state,
        L5RCard.of(
            FatePrint,
            id="poison",
            printed_id="poisoned_weapon",
            name="Poisoned Weapon",
            side=Side.FATE,
            owner=P2,
            gold_cost=0,
        ),
    )
    state.zones[ZoneKey(P2, ZoneRole.HAND)].add(weapon)
    return EngineSession.start(state, P1, ruleset=ruleset.IMPERIAL)


def _strike_the_duel(session: EngineSession) -> None:
    """Challenge and strike, which runs the duel to the window after its Focus Effects resolve.

    P2 is asked first, and strikes rather than focusing: Poisoned Weapon is the only card in that
    hand, and focusing it would spend the card the duel is being fought to play.
    """
    session.act(P1, ActivateAbility("mine"))
    session.submit(P1, DecisionResponse(("theirs",)))
    session.submit(P2, DecisionResponse((STRIKE,)))


def test_poisoned_weapon_is_offered_only_after_focus_effects_resolve():
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = _poisoned_weapon_duel()
        session.act(P1, ActivateAbility("mine"))
        session.submit(P1, DecisionResponse(("theirs",)))

        # The duel is being focused, which is earlier than the window the card names.
        assert PlayStrategy("poison") not in session.legal_actions(P2)


def test_poisoned_weapon_gives_the_facing_personality_minus_three_chi_and_costs_four_honor():
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = _poisoned_weapon_duel()
        _strike_the_duel(session)

        assert PlayStrategy("poison") in session.legal_actions(P2)
        session.act(P2, PlayStrategy("poison"))

        assert effective_chi(session.game, session.game.table.cards_by_id["mine"]) == 2
        assert session.game.table.seats[P2].honor == -4
        assert replay(session.log).table == session.game.table


def test_poisoned_weapon_killing_a_duelist_ends_the_duel_without_resolution():
    # The reminder in parentheses restates a rule the engine already has: a Personality the Chi
    # loss destroys leaves play, and a duelist leaving ends the duel where it stands.
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = _poisoned_weapon_duel(chi=3)
        _strike_the_duel(session)

        session.act(P2, PlayStrategy("poison"))

        assert "mine" not in {card.id for card in session.game.table.battlefield.cards}
        assert session.game.duel.outcome == DuelOutcome(
            winners=(), losers=(), totals={}, focused={}
        )
        assert replay(session.log).table == session.game.table


def test_poisoned_weapon_is_no_longer_offered_once_the_duel_is_decided():
    # The window the card names closes when the next duel step announces itself. That edge is the
    # half of the reading most likely to rot, since the card stays legal for every window before it
    # only by the latest duel event being the one it asks for.
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = _poisoned_weapon_duel()
        _strike_the_duel(session)
        assert PlayStrategy("poison") in session.legal_actions(P2)

        # Decline the window after the Focus Effects, which lets the duel be decided.
        session.act(P2, Pass())

        assert session.game.duel.outcome is not None
        assert PlayStrategy("poison") not in session.legal_actions(P2)


def _in_hand(state: TableState, card: L5RCard) -> L5RCard:
    state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    return card


def _rallying_cry(owner: PlayerId) -> L5RCard:
    return L5RCard.of(
        ActionPrint,
        id=f"cry-{owner.name}",
        name="Rallying Cry",
        printed_id="rallying_cry",
        side=Side.FATE,
        owner=owner,
        gold_cost=0,
    )


def _battle_resolved_holding_the_cry(*, held_by: PlayerId) -> EngineSession:
    """P1 attacks P2's first Province with ``a`` against ``d`` and wins it, paused in the Response
    Step after the resolution with Rallying Cry in ``held_by``'s hand. P2 keeps a second Province,
    so the win does not end the game."""
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=P2, index=0)
    province_card(state, "def-prov1", seat=P2, index=1)
    province_card(state, "atk-prov0", seat=P1, index=0)
    put_in_play(state, personality("a", owner=P1, force=4))
    put_in_play(state, personality("d", owner=P2, force=2))
    _in_hand(state, _rallying_cry(held_by))
    session = EngineSession.start(state, P1, ruleset=ruleset.IMPERIAL)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse((assignment_token("a", 0),)))
    session.submit(P2, DecisionResponse((assignment_token("d", 0),)))
    session.submit(P1, DecisionResponse(("0",)))
    while session.game.round.kind is RoundKind.BATTLE_SEGMENT:
        session.act(session.game.round.priority, Pass())
    return session


def test_rallying_cry_is_offered_in_the_response_step_after_the_resolution():
    session = _battle_resolved_holding_the_cry(held_by=P1)

    assert session.game.round.kind is RoundKind.RESPONSE
    assert PlayStrategy("cry-P1") in session.legal_actions(P1)


def test_rallying_cry_keeps_the_players_units_standing_through_after_resolution():
    session = _battle_resolved_holding_the_cry(held_by=P1)

    session.act(P1, PlayStrategy("cry-P1"))
    while session.game.round.kind is RoundKind.RESPONSE:
        session.act(session.game.round.priority, Pass())

    hero = session.game.table.cards_by_id["a"]
    assert not hero.bowed
    assert location_of(session.game.table, hero).is_home


def test_rallying_cry_is_not_offered_to_a_player_with_no_unit_at_the_battlefield():
    session = _battle_resolved_holding_the_cry(held_by=P2)

    # The Defender's unit was destroyed, so there is nothing of P2's at the battlefield to spare.
    assert PlayStrategy("cry-P2") not in session.legal_actions(P2)


def _test_of_might_in_combat(*, mine_force: int, theirs_force: int) -> EngineSession:
    """The Combat Segment of P1's attack with Test of Might in P1's hand, one Personality each at
    the battlefield. Chi is left at the builder's default, so a duel on the wrong stat ties."""
    cards = [
        personality("mine", force=mine_force),
        personality("theirs", owner=P2, force=theirs_force),
    ]
    strategy = L5RCard.of(
        FatePrint,
        id="might",
        name="Test of Might",
        side=Side.FATE,
        owner=P1,
        printed_id="test_of_might",
        focus=2,
    )
    return combat_segment(
        cards, {"mine": 0}, {"theirs": 0}, in_hand=[strategy], arc=ruleset.IMPERIAL
    )


def _play_it(session: EngineSession) -> EngineSession:
    session.act(P1, PlayStrategy("might"))
    session.submit(P1, DecisionResponse(("mine",)))
    session.submit(P1, DecisionResponse(("theirs",)))
    return session


def test_test_of_might_duels_on_force_honoring_the_winner_and_bowing_the_loser():
    # Equal Chi, so a duel on the arc's default stat ties and bows both instead.
    session = _play_it(_test_of_might_in_combat(mine_force=5, theirs_force=1))

    assert session.game.duel.outcome.totals == {P1: 5, P2: 1}
    assert session.game.table.seats[P1].honor == 3
    assert session.game.table.cards_by_id["theirs"].bowed
    assert not session.game.table.cards_by_id["mine"].bowed


def test_the_enemys_controller_is_honored_when_the_enemy_wins():
    # "The winner's controller gains 3 Honor" names the winner, which can be the other seat.
    session = _play_it(_test_of_might_in_combat(mine_force=1, theirs_force=5))

    assert session.game.table.seats[P2].honor == 3
    assert session.game.table.seats[P1].honor == 0
    assert session.game.table.cards_by_id["mine"].bowed


def test_a_tie_bows_both_personalities_and_honors_nobody():
    session = _play_it(_test_of_might_in_combat(mine_force=3, theirs_force=3))

    outcome = session.game.duel.outcome
    assert outcome.winners == ()
    assert set(outcome.losers) == {P1, P2}
    assert session.game.table.seats[P1].honor == 0
    assert session.game.table.cards_by_id["mine"].bowed
    assert session.game.table.cards_by_id["theirs"].bowed


def test_the_enemy_is_picked_after_your_own_duelist():
    # One ability takes one target, so the enemy is a choice of its own rather than a second target.
    session = _test_of_might_in_combat(mine_force=5, theirs_force=1)

    session.act(P1, PlayStrategy("might"))
    session.submit(P1, DecisionResponse(("mine",)))

    pending = session.game.pending
    assert isinstance(pending, ChooseCards)
    assert pending.candidates == ("theirs",)
    assert pending.resolver_context == ("might",)


def test_no_duel_happens_when_the_last_enemy_leaves_after_the_announcement():
    # The enemy pool is recomputed when the first target is answered, which is after the board could
    # have changed. A `Choose` of one from none would pend with no answer that satisfies it.
    session = _test_of_might_in_combat(mine_force=5, theirs_force=1)

    session.act(P1, PlayStrategy("might"))
    ops.remove_card(session.game.table, session.game.table.cards_by_id["theirs"])
    session.submit(P1, DecisionResponse(("mine",)))

    assert session.game.pending is None
    assert session.game.duel is None


def test_the_duel_stat_does_not_outlive_the_duel():
    session = _play_it(_test_of_might_in_combat(mine_force=5, theirs_force=1))

    assert named_duel_stat(session.game, "mine") is None
    assert named_duel_stat(session.game, "theirs") is None


def test_a_bowed_personality_cannot_be_the_one_performing():
    session = _test_of_might_in_combat(mine_force=5, theirs_force=1)
    session.game.table.cards_by_id["mine"].bow()

    assert PlayStrategy("might") not in session.legal_actions(P1)


def test_test_of_might_replays_to_the_same_board():
    session = _play_it(_test_of_might_in_combat(mine_force=5, theirs_force=1))

    assert replay(session.log).table == session.game.table
