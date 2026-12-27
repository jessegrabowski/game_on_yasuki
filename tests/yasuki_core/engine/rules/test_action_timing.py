from yasuki_core import ruleset
from yasuki_core.engine.rules.rulebook.recruit import RECRUIT
from yasuki_core.engine.rules.abilities.registry import ability_for
from typing import get_args

import pytest

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import TableState
from yasuki_core.engine.rules import legality
from yasuki_core.engine.rules.board.queries import rulebook_proxy
from yasuki_core.engine.rules.rulebook import proxies
from yasuki_core.engine.rules.rulebook.cycle import CYCLE
from yasuki_core.engine.rules.rulebook.legacy import LEGACY
from yasuki_core.engine.rules.rulebook.lobby import LOBBY
from yasuki_core.game_pieces.constants import CYCLE_PROXY_ID, LEGACY_PROXY_ID, ONYX_LOBBY_PROXY_ID
from yasuki_core.engine.rules.rulebook.dynasty_discard import DYNASTY_DISCARD
from yasuki_core.engine.rules.vocabulary.actions import (
    ACTION_TIMINGS,
    Action,
    ActionTiming,
    ActivateAbility,
    Pass,
    PlayStrategy,
)
from yasuki_core.engine.rules.abilities.model import Ability, itself
from yasuki_core.engine.rules.abilities.registry import register_ability
from yasuki_core.engine.session import EngineSession
from tests.yasuki_core.engine.builders import (
    end_phase,
    holding,
    province_card,
    put_in_play,
    two_seat_game,
)


register_ability(
    "dual",
    Ability(
        timings=(ActionTiming.BATTLE, ActionTiming.OPEN),
        label="test",
        cost=lambda game, node, source: [],
        targets=itself,
        effects=lambda game, node, source, target: [],
    ),
)

for probe, timing in (("sun_probe", ActionTiming.SUN_OPEN), ("moon_probe", ActionTiming.MOON_OPEN)):
    register_ability(
        probe,
        Ability(
            timings=(timing,),
            label="test",
            cost=lambda game, node, source: [],
            targets=itself,
            effects=lambda game, node, source, target: [],
            hits_every_target=True,
        ),
    )


def _phases_fixture():
    """P1 holding one Open ability and one Dynasty ability, each with a legal target.
    Millet Farm wants another Farm in play, and the Shrine wants an untokened Sincerity card in a
    Province. Without those an ability is withheld for a reason that has nothing to do with
    timing."""
    state = TableState.empty_two_seat()
    put_in_play(
        state, holding("millet", printed_id="millet_farm", keywords=("Farm",), gold_production=1)
    )
    put_in_play(state, holding("shrine", printed_id="shrine_of_sincerity", gold_production=1))
    put_in_play(
        state, holding("farm", printed_id="plain_farm", keywords=("Farm",), gold_production=2)
    )
    province_card(state, "sincere", printed_id="plain_sincerity", keywords=("Sincerity",))
    return EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_each_rulebook_action_reports_the_designator_the_cr_prints():
    # Asserted against the action rather than through the phase it is offered in: the phase check
    # was already true before designators existed, so only this can catch a misclassification.
    game = two_seat_game()
    province_card(game, "x")

    proxies.spawn_rulebook_proxies(game)
    cycle = ActivateAbility(rulebook_proxy(game, PlayerId.P1, CYCLE_PROXY_ID).id, CYCLE)
    legacy = ActivateAbility(rulebook_proxy(game, PlayerId.P1, LEGACY_PROXY_ID).id, LEGACY)
    lobby = ActivateAbility(rulebook_proxy(game, PlayerId.P1, ONYX_LOBBY_PROXY_ID).id, LOBBY)

    assert legality.timings_of(game, cycle) == {ActionTiming.LIMITED}
    assert legality.timings_of(game, lobby) == {ActionTiming.LIMITED}
    assert legality.timings_of(game, ActivateAbility("x", RECRUIT)) == {ActionTiming.DYNASTY}
    assert legality.timings_of(game, ActivateAbility("x", DYNASTY_DISCARD)) == {
        ActionTiming.DYNASTY
    }
    assert legality.timings_of(game, legacy) == {ActionTiming.DYNASTY}


def test_every_action_has_a_designator_or_a_stated_reason_not_to():
    # ACTION_TIMINGS is the single source, so an Action added to the union without an entry would
    # only surface when someone constructed one. Pass is exempt because it is the alternative to
    # acting rather than an action; ActivateAbility and PlayStrategy because they read their
    # designator off the card, which is why a Strategy can be a Battle action and an Open one; and
    timed_elsewhere = {Pass, ActivateAbility, PlayStrategy}

    assert set(get_args(Action)) - timed_elsewhere == set(ACTION_TIMINGS)


def test_an_action_with_no_designator_is_an_error():
    with pytest.raises(ValueError, match="no designator"):
        legality.timings_of(two_seat_game(), object())


def test_a_pass_carries_no_designator():
    # A pass is the alternative to taking an action, not an action, so every Action Round accepts it
    # and no designator would be right.
    assert legality.timings_of(two_seat_game(), Pass()) == frozenset()


def test_activating_an_ability_reports_the_cards_designator():
    # Millet Farm prints "Open, bow:" and Shrine of Sincerity prints "Dynasty, bow:", the same
    # action class, timed by the card rather than by its own type.
    game = two_seat_game()
    put_in_play(
        game, holding("millet", printed_id="millet_farm", keywords=("Farm",), gold_production=1)
    )
    put_in_play(game, holding("shrine", printed_id="shrine_of_sincerity", gold_production=1))

    assert legality.timings_of(game, ActivateAbility("millet")) == {ActionTiming.OPEN}
    assert legality.timings_of(game, ActivateAbility("shrine")) == {ActionTiming.DYNASTY}


def test_timing_a_card_with_no_activated_ability_is_an_error():
    game = two_seat_game()
    put_in_play(game, holding("plain", printed_id="plain_farm", gold_production=2))

    with pytest.raises(ValueError, match="no activated ability"):
        legality.timings_of(game, ActivateAbility("plain"))


def test_each_phase_permits_only_the_designators_its_round_allows():
    session = _phases_fixture()

    assert legality.permits(session.game, PlayerId.P1, ActionTiming.OPEN)
    assert legality.permits(session.game, PlayerId.P1, ActionTiming.LIMITED)
    assert not legality.permits(session.game, PlayerId.P1, ActionTiming.DYNASTY)

    end_phase(session)  # Action -> Battle: the declaration only, since battles own their own rounds
    assert legality.permits(session.game, PlayerId.P1, ActionTiming.ATTACK)
    assert not any(
        legality.permits(session.game, PlayerId.P1, t)
        for t in ActionTiming
        if t is not ActionTiming.ATTACK
    )

    end_phase(session)  # Battle -> Dynasty
    assert legality.permits(session.game, PlayerId.P1, ActionTiming.DYNASTY)
    assert not legality.permits(session.game, PlayerId.P1, ActionTiming.OPEN)
    assert not legality.permits(session.game, PlayerId.P1, ActionTiming.LIMITED)


def test_a_sun_open_is_the_active_players_and_a_moon_open_everyone_elses():
    # CR VII.3.2.
    session = _phases_fixture()

    assert legality.permits(session.game, PlayerId.P1, ActionTiming.SUN_OPEN)
    assert not legality.permits(session.game, PlayerId.P1, ActionTiming.MOON_OPEN)
    assert legality.permits(session.game, PlayerId.P2, ActionTiming.MOON_OPEN)
    assert not legality.permits(session.game, PlayerId.P2, ActionTiming.SUN_OPEN)

    end_phase(session)

    assert not legality.permits(session.game, PlayerId.P1, ActionTiming.SUN_OPEN)


def _abilities_offered(game, seat: PlayerId) -> set[str]:
    return {
        action.card_id
        for action in legality.legal_actions(game, seat)
        if isinstance(action, ActivateAbility)
    }


def test_a_seat_is_offered_its_sun_open_on_its_own_turn_and_its_moon_open_on_anothers():
    session = EngineSession.start(
        TableState.empty_two_seat(), PlayerId.P1, ruleset=ruleset.THREE_DYNASTIES
    )
    game = session.game
    for seat in PlayerId:
        put_in_play(game, holding(f"{seat.name}-sun", owner=seat, printed_id="sun_probe"))
        put_in_play(game, holding(f"{seat.name}-moon", owner=seat, printed_id="moon_probe"))

    assert _abilities_offered(game, PlayerId.P1) == {"P1-sun"}

    session.act(PlayerId.P1, ActivateAbility("P1-sun"))

    assert _abilities_offered(game, PlayerId.P2) == {"P2-moon"}


def test_a_phase_offers_only_the_abilities_its_round_permits():
    # Both cards are in play throughout, so what moves is the phase and nothing else.
    session = _phases_fixture()

    in_action = session.legal_actions(PlayerId.P1)
    end_phase(session)
    in_battle = session.legal_actions(PlayerId.P1)
    end_phase(session)
    in_dynasty = session.legal_actions(PlayerId.P1)

    assert ActivateAbility("millet") in in_action
    assert ActivateAbility("shrine") not in in_action
    assert ActivateAbility("millet") not in in_battle
    assert ActivateAbility("shrine") not in in_battle
    assert ActivateAbility("millet") not in in_dynasty
    assert ActivateAbility("shrine") in in_dynasty


def test_a_card_printing_two_designators_is_offered_under_either():
    """ "Battle/Open" is 86 of the arc's cards: the ability is one ability, offered in any round
    that permits any designator it prints."""
    game = two_seat_game()
    card = put_in_play(game, holding("h", owner=PlayerId.P1, printed_id="dual"))

    dual = ability_for(game, card)
    assert legality.activatable(game, PlayerId.P1, frozenset({ActionTiming.OPEN})) == [(card, dual)]
    assert legality.activatable(game, PlayerId.P1, frozenset({ActionTiming.BATTLE})) == [
        (card, dual)
    ]
    assert legality.activatable(game, PlayerId.P1, frozenset({ActionTiming.DYNASTY})) == []
    assert legality.timings_of(game, ActivateAbility("h")) == {
        ActionTiming.BATTLE,
        ActionTiming.OPEN,
    }
