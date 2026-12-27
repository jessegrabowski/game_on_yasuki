import pytest

from dataclasses import replace

from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId, Rulebook
from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.abilities.model import Ability
from yasuki_core.engine.rules.board.queries import personalities_in_play
from yasuki_core.engine.rules.duel import focus_effects, focusing, procedure, resolution
from yasuki_core.engine.rules.duel.records import DuelOutcome, DuelWork
from yasuki_core.engine.rules.vocabulary.segments import DuelStep
from yasuki_core.engine import ops
from yasuki_core.engine.rules import state_based_actions
from yasuki_core.engine.rules.effects import (
    Ask,
    Discard,
    GrantDuelStat,
    GrantMinimum,
    GrantModifier,
    StartDuel,
)
from yasuki_core.engine.rules.triggers import apply_effect, enforce_state_based_actions
from yasuki_core.engine.rules.turn.sequence import run_stack
from yasuki_core.engine.rules.turn.structure import DUEL_CONSEQUENCES, END_OF_TURN
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Negation, Stat
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming, ActivateAbility
from yasuki_core.engine.rules.vocabulary.game_events import CardDiscarded, DuelResolved
from yasuki_core.engine.rules.vocabulary.decisions import (
    DECK_TOP,
    STRIKE,
    DecisionResponse,
    focus_token,
)
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import DeckKey, TableState, ZoneKey, ZoneRole
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side

from tests.yasuki_core.engine.builders import (
    focus_card,
    fate_card,
    personality,
    put_in_play,
    register,
    two_seat_game,
)
from tests.yasuki_core.engine.rules.conftest import probe_ability, probe_resolver

P1, P2 = PlayerId.P1, PlayerId.P2

DUEL_PROBE = "probe_challenge_to_a_duel_resolution"
REFUSABLE_PROBE = "probe_challenge_that_may_be_refused"


def _enemy_personalities(game, node, source):
    return [card.id for card in personalities_in_play(game) if card.owner is not source.owner]


DUEL_ABILITY = Ability(
    timings=(ActionTiming.OPEN,),
    label="Open: challenge a target enemy Personality to a duel",
    cost=no_cost,
    targets=_enemy_personalities,
    effects=lambda game, node, source, target: [StartDuel(source.id, target.id, source.id)],
)

REFUSABLE_ABILITY = Ability(
    timings=(ActionTiming.OPEN,),
    label="Open: challenge a target enemy Personality, who may refuse",
    cost=no_cost,
    targets=_enemy_personalities,
    effects=lambda game, node, source, target: [
        Ask(
            seat=target.owner,
            question=f"Accept {source.name}'s challenge?",
            resolver="probe_accept_challenge",
            subjects=(target.id,),
            source_id=source.id,
        )
    ],
)


def _duel_game(
    *,
    chi: dict[PlayerId, int] | None = None,
    force: dict[PlayerId, int] | None = None,
    duelist: tuple[PlayerId, ...] = (),
    held: tuple[L5RCard, ...] = (),
    deck: tuple[L5RCard, ...] = (),
    probe: str = DUEL_PROBE,
    arc: ruleset.Ruleset = ruleset.SHATTERED_EMPIRE,
) -> EngineSession:
    """P1's challenger and P2's rival in play, with ``chi`` and ``force`` each, the seats in
    ``duelist`` carrying the keyword, and ``held`` and ``deck`` filed by each card's owner."""
    chi = {P1: 3, P2: 3} if chi is None else chi
    force = {P1: 2, P2: 2} if force is None else force
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        personality(
            "challenger",
            owner=P1,
            printed_id=probe,
            chi=chi[P1],
            force=force[P1],
            keywords=(keywords.DUELIST,) if P1 in duelist else (),
        ),
    )
    put_in_play(
        state,
        personality(
            "rival",
            owner=P2,
            chi=chi[P2],
            force=force[P2],
            keywords=(keywords.DUELIST,) if P2 in duelist else (),
        ),
    )
    for card in held:
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    for card in deck:
        state.decks[DeckKey(card.owner, Side.FATE)].cards.append(register(state, card))
    return EngineSession.start(state, P1, ruleset=arc)


def _challenge(session: EngineSession) -> None:
    session.act(P1, ActivateAbility("challenger"))
    session.submit(P1, DecisionResponse(("rival",)))


def _strike_out(session: EngineSession) -> None:
    """Strike with whichever seat is being asked, until nobody is.

    Bounded by the seat count rather than looping until nothing is pending, so a duel that failed to
    end on a strike fails the test instead of hanging it.
    """
    for _ in session.game.table.seats:
        pending = session.game.pending
        if pending is None:
            return
        session.submit(pending.seat, DecisionResponse((STRIKE,)))
    assert session.game.pending is None, "the duel kept asking after both seats struck"


def test_a_card_with_no_printed_focus_value_adds_nothing():
    # What may be focused is the procedure's business. A card that got into a focusing area another
    # way still has to total, and the CR lets cards other than Fate cards be there.
    assert focusing.focus_value(focus_card("fv3", P2, 3)) == 3
    assert focusing.focus_value(fate_card("plain", P2)) == 0
    assert focusing.focus_value(personality("bushi", owner=P2)) == 0


def test_the_higher_total_wins_the_duel():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(held=(focus_card("P2-fv3", P2, 3),))
        _challenge(session)

        session.submit(P2, DecisionResponse((focus_token("P2-fv3"),)))
        _strike_out(session)

        outcome = session.game.duel.outcome
        assert outcome.totals == {P1: 3, P2: 6}
        assert outcome.winners == (P2,)
        assert outcome.losers == (P1,)


def test_a_raised_focus_value_counts_toward_the_total():
    # Weigh the Cost and Isawa Ichimon both raise a focused card's Focus Value, so the duel totals
    # the modified value rather than what the card prints. A card in reserve for each seat keeps the
    # focusing loop open, since a seat with nothing to focus strikes without being asked.
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(held=(focus_card("P2-fv1", P2, 1), focus_card("P1-spare", P1, 1)))
        _challenge(session)
        session.submit(P2, DecisionResponse((focus_token("P2-fv1"),)))
        apply_effect(
            session.game,
            GrantModifier("ichimon", "P2-fv1", Stat.FOCUS, 2, DUEL_CONSEQUENCES),
        )
        _strike_out(session)

        assert session.game.duel.outcome.totals == {P1: 3, P2: 6}


def test_a_duel_scoped_grant_is_gone_once_the_duel_ends():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(held=(focus_card("P2-spare", P2, 1), focus_card("P1-spare", P1, 1)))
        _challenge(session)
        apply_effect(
            session.game,
            GrantModifier("technique", "rival", Stat.CHI, 2, DUEL_CONSEQUENCES),
        )
        _strike_out(session)

        # The outcome was read while the grant stood, and nothing carries it past the duel.
        assert session.game.duel.outcome.totals == {P1: 3, P2: 5}
        assert session.game.ongoing == []


def test_a_duel_scoped_minimum_expiring_leaves_the_board_judged():
    # A Personality held above zero Chi only by a duel-scoped floor is destroyed as the duel ends.
    # Nothing in the duel enforces the state-based rules: the drop happens, then the duel announces
    # its end, and firing that event is what judges the board.
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(
            chi={P1: 3, P2: 2},
            held=(focus_card("P2-spare", P2, 1), focus_card("P1-spare", P1, 1)),
        )
        _challenge(session)
        apply_effect(
            session.game,
            GrantMinimum("technique", "rival", Stat.CHI, 1, DUEL_CONSEQUENCES),
        )
        apply_effect(
            session.game,
            GrantModifier("poison", "rival", Stat.CHI, -2, Duration.UNTIL_END_OF_TURN),
        )
        _strike_out(session)

        # The floor stood while the duel read the totals, and went with the duel.
        assert session.game.duel.outcome.totals == {P1: 3, P2: 1}
        assert "rival" not in {card.id for card in session.game.table.battlefield.cards}


def test_a_duelist_duels_on_the_stat_a_card_named_for_it():
    # Hida Ryusei's shape: her Berserkers duel on Force while the Personality opposing them duels on
    # Chi, so the stat is named per Personality rather than per duel.
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(
            chi={P1: 1, P2: 3},
            force={P1: 4, P2: 2},
            held=(focus_card("P2-spare", P2, 1), focus_card("P1-spare", P1, 1)),
        )
        _challenge(session)
        apply_effect(
            session.game,
            GrantDuelStat("ryusei", "challenger", Stat.FORCE, DUEL_CONSEQUENCES),
        )
        _strike_out(session)

        outcome = session.game.duel.outcome
        assert outcome.totals == {P1: 4, P2: 3}
        assert outcome.winners == (P1,)


def test_a_tie_is_lost_by_both_personalities():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game()
        _challenge(session)
        _strike_out(session)

        outcome = session.game.duel.outcome
        assert outcome.totals == {P1: 3, P2: 3}
        assert outcome.winners == ()
        assert set(outcome.losers) == {P1, P2}


def test_a_duelist_wins_a_tie_against_a_non_duelist():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(duelist=(P2,))
        _challenge(session)
        _strike_out(session)

        outcome = session.game.duel.outcome
        assert outcome.winners == (P2,)
        assert outcome.losers == (P1,)


def test_two_duelists_tie_and_both_lose():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(duelist=(P1, P2))
        _challenge(session)
        _strike_out(session)

        outcome = session.game.duel.outcome
        assert outcome.winners == ()
        assert set(outcome.losers) == {P1, P2}


def test_the_duel_stat_is_chi_as_it_stands_rather_than_as_printed():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        # A card each, so the duel pauses on the first option instead of resolving on two forced
        # strikes, and the bonus lands while the duel is still open. Focus Value zero keeps the
        # totals reading the duel stat alone.
        session = _duel_game(
            chi={P1: 5, P2: 2},
            held=(focus_card("P2-fv0", P2, 0), focus_card("P1-fv0", P1, 0)),
        )
        _challenge(session)
        # A Chi bonus on the weaker duelist turns the duel around, so the totals read the stat as it
        # stands rather than the number printed on the card.
        apply_effect(
            session.game,
            GrantModifier(
                source_id="challenger",
                target_id="rival",
                stat=Stat.CHI,
                amount=4,
                duration=Duration.UNTIL_END_OF_TURN,
            ),
        )
        _strike_out(session)

        assert session.game.duel.outcome.totals == {P1: 5, P2: 6}
        assert session.game.duel.outcome.winners == (P2,)


def test_the_duel_stat_comes_from_the_ruleset():
    # A duel of Force is the CR's own example of a duel comparing another stat, and the arc's default
    # is where the engine reads it from.
    arc = replace(ruleset.SHATTERED_EMPIRE, duel_stat_default=Stat.FORCE)
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(chi={P1: 9, P2: 1}, force={P1: 1, P2: 4}, arc=arc)
        _challenge(session)
        _strike_out(session)

        assert session.game.duel.outcome.totals == {P1: 1, P2: 4}
        assert session.game.duel.outcome.winners == (P2,)


def _resume_next(game, step: type) -> None:
    """Run the next queued duel step, asserting it is the one the CR puts here. Named rather than
    popped blind, so a change to the push order fails on the step it reordered.

    A duel window queued in front of the step is run on the way past: no seat on a bare game holds
    a Response, so it opens nothing.
    """
    item = game.stack.pop()
    if isinstance(item, procedure.OpenDuelWindow):
        item.resume(game)
        item = game.stack.pop()
    assert isinstance(item, step)
    item.resume(game)


def test_the_outcome_is_recorded_while_the_focused_cards_are_still_focused():
    # The CR discards the focused cards as the duel's last step, after the duel has ended and its
    # consequences have applied, so a consequence reads a card that is still in its area.
    game = _duel_on_a_bare_game()
    card = register(game.table, focus_card("P2-fv1", P2, 1))
    game.table.zones[ZoneKey(P2, ZoneRole.HAND)].add(card)
    procedure.focus(game, P2, focus_token("P2-fv1"))
    procedure.strike(game, P2)

    _resume_next(game, resolution.RevealFocusedCards)
    # The reveal queues the Focus Effect step, which has nothing to do here.
    _resume_next(game, focus_effects.ResolveFocusEffects)
    _resume_next(game, resolution.AnnounceFocusEffectsResolved)
    _resume_next(game, resolution.DecideTheDuel)

    outcome = game.duel.outcome
    assert outcome.winners == (P2,)
    assert [held.id for held in focusing.focused_cards(game, P2)] == ["P2-fv1"]

    _resume_next(game, resolution.EndTheDuel)
    # The duel ends before its consequences apply and before the discard (CR, Duel).
    assert game.duel.step is DuelStep.ENDED
    _resume_next(game, resolution.ApplyDuelConsequences)

    _resume_next(game, resolution.DiscardFocusedCards)

    assert game.duel.step is DuelStep.ENDED
    assert game.duel.outcome == outcome
    assert focusing.focused_cards(game, P2) == ()


def test_a_focused_card_whose_discard_is_negated_is_discarded_with_its_area():
    game = _duel_on_a_bare_game()
    card = register(game.table, focus_card("P2-fv1", P2, 1))
    game.table.zones[ZoneKey(P2, ZoneRole.HAND)].add(card)
    procedure.focus(game, P2, focus_token("P2-fv1"))
    procedure.strike(game, P2)
    _resume_next(game, resolution.RevealFocusedCards)
    _resume_next(game, focus_effects.ResolveFocusEffects)
    _resume_next(game, resolution.AnnounceFocusEffectsResolved)
    _resume_next(game, resolution.DecideTheDuel)
    _resume_next(game, resolution.EndTheDuel)
    _resume_next(game, resolution.ApplyDuelConsequences)
    game.ongoing.append(Negation("any", END_OF_TURN, effect_kind=Discard, subject_id="P2-fv1"))

    _resume_next(game, resolution.DiscardFocusedCards)

    assert [held.id for held in focusing.focused_cards(game, P2)] == ["P2-fv1"]

    _resume_next(game, resolution.RemoveFocusAreas)

    assert ZoneKey(P2, ZoneRole.FOCUS) not in game.table.zones
    assert [held.id for held in game.table.zones[ZoneKey(P2, ZoneRole.FATE_DISCARD)].cards] == [
        "P2-fv1"
    ]


def test_the_strike_reveals_both_stacks_before_they_are_discarded():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(
            held=(focus_card("P2-fv1", P2, 1),), deck=(focus_card("P1-fv2", P1, 2),)
        )
        _challenge(session)
        session.submit(P2, DecisionResponse((focus_token("P2-fv1"),)))
        session.submit(P1, DecisionResponse((DECK_TOP,)))
        _strike_out(session)

        table = session.game.table
        for card_id, seat in (("P2-fv1", P2), ("P1-fv2", P1)):
            card = table.cards_by_id[card_id]
            assert card.face_up
            assert card.peekers == frozenset()
            assert card in table.zones[ZoneKey(seat, ZoneRole.FATE_DISCARD)].cards
        assert not [key for key in table.zones if key.role is ZoneRole.FOCUS]


def test_the_discard_names_the_duels_resolution_rather_than_a_seat():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(held=(focus_card("P2-fv1", P2, 1),))
        _challenge(session)
        session.submit(P2, DecisionResponse((focus_token("P2-fv1"),)))
        _strike_out(session)

        discards = [
            event
            for event in session.game.turn_events
            if isinstance(event, CardDiscarded) and event.card_id == "P2-fv1"
        ]
        assert [event.cause for event in discards] == [Rulebook.DUEL_RESOLUTION]


def _duel_on_a_bare_game():
    """A duel in progress on a game driven directly, with no decision pending: the state a
    state-based rule is asked about."""
    game = two_seat_game()
    put_in_play(game, personality("challenger", owner=P1))
    put_in_play(game, personality("rival", owner=P2))
    procedure.declare_duel(
        game,
        challenger_duelist="challenger",
        challenged_duelist="rival",
        source="challenger",
    )
    return game


def test_a_duelist_off_the_board_ends_the_duel_without_resolution():
    game = _duel_on_a_bare_game()
    ops.remove_card(game.table, game.table.cards_by_id["rival"])

    enforce_state_based_actions(game)
    run_stack(game)

    duel = game.duel
    assert duel.step is DuelStep.ENDED
    assert duel.outcome == DuelOutcome(winners=(), losers=(), totals={}, focused={})
    # The focusing loop does not pick up again on a duel that has ended.
    assert game.stack == []
    assert not [key for key in game.table.zones if key.role is ZoneRole.FOCUS]


def test_a_question_asked_on_the_duels_resolution_is_answered_before_the_duel_ends(reacting):
    reacting(
        DuelResolved,
        DUEL_PROBE,
        lambda ctx: [Ask(P1, "Note the outcome?", "probe_note_outcome", source_id=ctx.card.id)],
    )
    with (
        probe_resolver("probe_note_outcome", lambda game, node, source_id, chosen, seat: []),
        probe_ability(DUEL_PROBE, DUEL_ABILITY),
    ):
        session = _duel_game()
        _challenge(session)  # neither seat has a card to focus, so both strike unasked

        assert session.game.pending.seat is P1
        assert session.game.duel.step is DuelStep.RESOLUTION

        session.submit(P1, DecisionResponse(()))

    assert session.game.duel.step is DuelStep.ENDED


def test_a_duelist_leaving_after_the_duel_is_decided_leaves_the_outcome_standing():
    game = _duel_on_a_bare_game()
    procedure.strike(game, P2)
    for step in (
        resolution.RevealFocusedCards,
        focus_effects.ResolveFocusEffects,
        resolution.AnnounceFocusEffectsResolved,
        resolution.DecideTheDuel,
    ):
        _resume_next(game, step)
    outcome = game.duel.outcome

    ops.remove_card(game.table, game.table.cards_by_id["rival"])
    enforce_state_based_actions(game)

    assert game.duel.outcome == outcome
    assert isinstance(game.stack[-1], procedure.OpenDuelWindow)
    assert isinstance(game.stack[-2], resolution.EndTheDuel)


def test_a_duel_that_ends_without_resolving_drops_what_it_scoped():
    game = _duel_on_a_bare_game()
    # Granted to the duelist that stays, so only the duel's own ending can drop it.
    apply_effect(
        game,
        GrantModifier("technique", "challenger", Stat.CHI, 2, DUEL_CONSEQUENCES),
    )
    ops.remove_card(game.table, game.table.cards_by_id["rival"])

    enforce_state_based_actions(game)
    # The teardown of what waited for the duel's end is a step of its own now, so it runs as
    # the stack drains, which a session does for itself.
    run_stack(game)

    assert game.ongoing == []


def test_a_duel_both_duelists_are_still_in_demands_nothing():
    game = _duel_on_a_bare_game()

    assert state_based_actions.duelist_left_play(game) == []


def test_an_ended_duel_demands_nothing_further():
    game = _duel_on_a_bare_game()
    ops.remove_card(game.table, game.table.cards_by_id["rival"])
    enforce_state_based_actions(game)

    assert state_based_actions.duelist_left_play(game) == []


def test_a_duel_that_ended_early_drops_its_own_steps_and_nothing_else():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game(held=(focus_card("P2-fv1", P2, 1),))
        _challenge(session)
        # A step of the action that created the duel, stacked above the duel's own work.
        marker = object()
        session.game.stack.append(marker)

        resolution.end_without_resolution(session.game)

        assert session.game.stack[0] is marker
        assert not [item for item in session.game.stack if isinstance(item, DuelWork)]


def _accept_the_challenge(game, node, source_id, chosen, seat):
    """The refusable challenge's resolver: a yes starts the duel, a no does nothing."""
    return [StartDuel(source_id, chosen[0], source_id)] if chosen else []


def test_a_refused_challenge_starts_no_duel():
    with (
        probe_resolver("probe_accept_challenge", _accept_the_challenge),
        probe_ability(REFUSABLE_PROBE, REFUSABLE_ABILITY),
    ):
        session = _duel_game(probe=REFUSABLE_PROBE)
        _challenge(session)

        session.submit(P2, DecisionResponse(()))

        assert session.game.duel is None
        assert not [key for key in session.game.table.zones if key.role is ZoneRole.FOCUS]


def test_an_accepted_challenge_opens_the_focusing():
    with (
        probe_resolver("probe_accept_challenge", _accept_the_challenge),
        probe_ability(REFUSABLE_PROBE, REFUSABLE_ABILITY),
    ):
        session = _duel_game(probe=REFUSABLE_PROBE, held=(focus_card("P2-fv1", P2, 1),))
        _challenge(session)

        session.submit(P2, DecisionResponse(("rival",)))

        assert session.game.duel is not None
        assert session.game.duel.step is DuelStep.FOCUSING


def test_a_duel_step_outside_a_duel_is_refused():
    session = _duel_game()

    with pytest.raises(RuntimeError, match="no duel"):
        resolution.DecideTheDuel().resume(session.game)


def test_a_duel_step_is_refused_once_the_duel_has_ended():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _duel_game()
        _challenge(session)
        _strike_out(session)

        # The record stays on the game, so a step that escaped the early exit would otherwise find
        # a duel to act on and overwrite its outcome.
        with pytest.raises(RuntimeError, match="no duel"):
            resolution.DecideTheDuel().resume(session.game)
