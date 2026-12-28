import pytest

from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.abilities.activation import action_targets
from yasuki_core.engine.rules.abilities.costs import declared_amount, declared_options, no_cost
from yasuki_core.engine.rules.abilities.model import Ability, itself
from yasuki_core.engine.rules.abilities.registry import _ABILITIES, register_ability
from yasuki_core.engine.rules.board.queries import personalities_in_play, rulebook_proxy
from yasuki_core.engine.rules.rulebook import proxies
from yasuki_core.engine.rules.rulebook.lobby import LOBBY
from yasuki_core.engine.rules.turn import action_sequence, sequence
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming, ActivateAbility, Equip, Pass
from yasuki_core.engine.rules.effects import (
    AskOption,
    Bow,
    DeclareAmount,
    DeclareOptions,
    Effect,
    GainHonor,
)
from yasuki_core.engine.rules.triggers import (
    answered_action,
    begin_action,
    choice_resolver,
    resolve_effects,
)
from yasuki_core.engine.rules.vocabulary.decisions import ChooseOption, DecisionResponse
from yasuki_core.engine.rules.vocabulary.game_events import ActionAnnounced, Bowed
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import TableState, ZoneKey, ZoneRole
from yasuki_core.game_pieces.constants import ONYX_LOBBY_PROXY_ID

from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    holding,
    personality,
    put_in_play,
    record_as_performed,
    register,
    two_seat_game,
)
from tests.yasuki_core.engine.rules.conftest import probe_ability, probe_resolver

P1, P2 = PlayerId.P1, PlayerId.P2

ANNOUNCED_PROBE = "announced_probe"
ANNOUNCEMENT_WATCHER = "announcement_watcher_probe"
ANNOUNCEMENT_QUESTION = "announcement_question"


def test_an_unhandled_action_is_refused_rather_than_ignored():
    # perform is the entry point for a player's chosen action. Falling through would accept the
    # action and silently do nothing, which is indistinguishable from a legal no-op.
    class Unregistered:
        pass

    with pytest.raises(ValueError, match="no handler for action"):
        action_sequence.perform(two_seat_game(), Unregistered())


def test_the_announcing_seat_is_recorded_until_the_action_is_forgotten():
    game = two_seat_game()
    game.table.seats[P1].honor = 10
    put_in_play(game, personality("courtier", personal_honor=2))
    proxies.spawn_rulebook_proxies(game)
    lobby = ActivateAbility(rulebook_proxy(game, P1, ONYX_LOBBY_PROXY_ID).id, LOBBY)

    action_sequence.perform(game, lobby)

    assert game.action_record.seat is P1
    sequence.forget_action(game)
    assert game.action_record.seat is None
    assert action_targets(answered_action(game)) == ()


def test_a_declared_amount_is_cleared_by_the_next_action_and_by_forgetting_it():
    game = two_seat_game()
    game.table.seats[P1].honor = 10
    put_in_play(game, personality("courtier", personal_honor=2))
    proxies.spawn_rulebook_proxies(game)
    lobby = ActivateAbility(rulebook_proxy(game, P1, ONYX_LOBBY_PROXY_ID).id, LOBBY)
    record_as_performed(game, DeclareAmount(8))
    assert declared_amount(answered_action(game)) == 8

    action_sequence.perform(game, lobby)
    assert declared_amount(answered_action(game)) is None

    record_as_performed(game, DeclareAmount(8))
    sequence.forget_action(game)
    assert declared_amount(answered_action(game)) is None


def test_declared_options_are_cleared_by_the_next_action_and_by_forgetting_it():
    game = two_seat_game()
    game.table.seats[P1].honor = 10
    put_in_play(game, personality("courtier", personal_honor=2))
    proxies.spawn_rulebook_proxies(game)
    lobby = ActivateAbility(rulebook_proxy(game, P1, ONYX_LOBBY_PROXY_ID).id, LOBBY)
    record_as_performed(game, DeclareOptions(("Invest 2",)))
    assert declared_options(answered_action(game)) == ("Invest 2",)

    action_sequence.perform(game, lobby)
    assert declared_options(answered_action(game)) == ()

    record_as_performed(game, DeclareOptions(("Invest 2",)))
    sequence.forget_action(game)
    assert declared_options(answered_action(game)) == ()


@choice_resolver("unrelated_option_probe")
def _resolve_unrelated_option_probe(game, node, source_id, chosen, seat):
    return []


def test_answering_another_option_question_leaves_the_declared_options_alone():
    session = EngineSession.start(TableState.empty_two_seat(), P1, ruleset=ruleset.SHATTERED_EMPIRE)
    game = session.game
    game.action_record = begin_action(game, ActivateAbility("probe"), P1)
    asked = AskOption(
        P1, ("Gain 1 Honor", "Lose 1 Honor"), "Gain or lose?", "unrelated_option_probe", "probe"
    )
    resolve_effects(game, [DeclareOptions(("Invest 2",)), asked])

    session.submit(P1, DecisionResponse(("Gain 1 Honor",)))

    assert declared_options(answered_action(session.game)) == ("Invest 2",)


def test_a_chosen_target_is_recorded_on_the_action():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("bearer"))
    put_in_play(state, personality("bystander"))
    attached(state, attachment("tanto", printed_id="dull_tanto"), "bearer")
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("tanto"))
    session.submit(P1, DecisionResponse(("bystander",)))

    assert action_targets(answered_action(session.game)) == ("bystander",)


def test_an_action_is_resolving_until_it_ends():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("bearer"))
    put_in_play(state, personality("bystander"))
    attached(state, attachment("tanto", printed_id="dull_tanto"), "bearer")
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("tanto"))

    (resolving,) = session.game.resolving
    assert (resolving.action, resolving.seat) == (ActivateAbility("tanto"), P1)

    session.submit(P1, DecisionResponse(("bystander",)))

    assert session.game.resolving == []


def test_an_action_backed_out_of_at_its_payment_is_no_longer_resolving():
    game = two_seat_game()
    put_in_play(game, personality("bearer"))
    blade = register(game.table, attachment("blade", gold_cost=1))
    game.table.zones[ZoneKey(P1, ZoneRole.HAND)].add(blade)
    action_sequence.perform(game, Equip(blade.id))
    assert [resolving.action for resolving in game.resolving] == [Equip(blade.id)]

    action_sequence.cancel(game)

    assert game.resolving == []


def test_a_card_an_untargeted_ability_hits_is_not_recorded_as_the_actions_target():
    # CR X.2: the word "target" must appear for the procedure to be considered targeting.
    state = TableState.empty_two_seat()
    put_in_play(state, holding("traders", printed_id="moto_traders"))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("traders"))

    assert action_targets(answered_action(session.game)) == ()


RESPONSE_PROBE = "probe_response_targets_a_personality"


def _response_probe_registered() -> None:
    register_ability(
        RESPONSE_PROBE,
        Ability(
            timings=(ActionTiming.RESPONSE,),
            label="Response: point at a Personality",
            cost=no_cost,
            targets=lambda game, node, source: [
                card.id for card in personalities_in_play(game) if card.id != source.id
            ],
            effects=lambda game, node, source, target: [],
        ),
    )


def test_a_responses_own_target_is_not_recorded_on_the_action_it_answers():
    # Every responder in a Step reads the same record, so one responder's target must not be
    # read by the next as something the answered action did.
    _response_probe_registered()
    try:
        state = TableState.empty_two_seat()
        put_in_play(state, holding("traders", printed_id="moto_traders"))
        put_in_play(state, personality("responder", printed_id=RESPONSE_PROBE))
        put_in_play(state, personality("bystander"))
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P1, ActivateAbility("traders"))

        session.act(P1, ActivateAbility("responder"))
        session.submit(P1, DecisionResponse(("bystander",)))

        assert isinstance(session.game.action_record.action, ActivateAbility)
        assert action_targets(answered_action(session.game)) == ()
    finally:
        _ABILITIES.pop(RESPONSE_PROBE)


def _bow_for_honor() -> Ability:
    return Ability(
        timings=(ActionTiming.OPEN,),
        cost=lambda game, node, source: [Bow(source.id)],
        targets=itself,
        effects=lambda game, node, source, target: [GainHonor(source.owner, 1)],
        hits_every_target=True,
    )


def _announce_the_probe(game) -> ActivateAbility:
    """P1's probe ability in play, with P2's watcher to answer its announcement."""
    source = put_in_play(game, holding("P1-src", printed_id=ANNOUNCED_PROBE))
    put_in_play(game, personality("P2-watcher", owner=P2, printed_id=ANNOUNCEMENT_WATCHER))
    return ActivateAbility(source.id)


def test_an_action_is_announced_before_its_cost_is_paid(reacting):
    game = two_seat_game()

    def _bow_the_watcher(ctx) -> list[Effect]:
        return [Bow(ctx.card.id)]

    reacting(ActionAnnounced, ANNOUNCEMENT_WATCHER, _bow_the_watcher)

    with probe_ability(ANNOUNCED_PROBE, _bow_for_honor()):
        action_sequence.perform(game, _announce_the_probe(game))

    action = answered_action(game)
    assert action.did(ActionAnnounced) == (ActionAnnounced(P1, "P1-src"),)
    assert [bowed.card_id for bowed in action.did(Bowed)] == ["P2-watcher", "P1-src"]


def test_a_question_asked_of_an_announcement_is_answered_before_the_action_is_taken(reacting):
    game = two_seat_game()
    honor = game.table.seats[P1].honor

    def _ask(ctx) -> list[Effect]:
        return [AskOption(P2, ("yes", "no"), "Bow?", ANNOUNCEMENT_QUESTION, ctx.card.id)]

    def _answer(game, node, source_id, chosen, seat) -> list[Effect]:
        return [Bow(source_id)] if chosen == ("yes",) else []

    reacting(ActionAnnounced, ANNOUNCEMENT_WATCHER, _ask)

    with probe_ability(ANNOUNCED_PROBE, _bow_for_honor()):
        with probe_resolver(ANNOUNCEMENT_QUESTION, _answer):
            action_sequence.perform(game, _announce_the_probe(game))

            assert isinstance(game.pending, ChooseOption)
            assert not game.table.cards_by_id["P1-src"].bowed

            action_sequence.submit(game, DecisionResponse(("yes",)))

    assert game.table.cards_by_id["P2-watcher"].bowed
    assert game.table.cards_by_id["P1-src"].bowed
    assert game.table.seats[P1].honor == honor + 1


def test_a_pass_announces_nothing():
    game = two_seat_game()

    action_sequence.perform(game, Pass())

    assert not [event for event in game.turn_events if isinstance(event, ActionAnnounced)]
