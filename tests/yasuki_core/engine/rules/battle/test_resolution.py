from dataclasses import replace

import pytest

from yasuki_core import ruleset
from yasuki_core.engine import ops
from yasuki_core.engine.players import PlayerId, Rulebook
from yasuki_core.engine.rules.battle import resolution
from yasuki_core.engine.rules.battle.records import AttackKind
from yasuki_core.engine.rules.vocabulary.actions import (
    ActionTiming,
    ActivateAbility,
    DeclareAttack,
    Pass,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    AssignUnits,
    ChooseBattlefield,
    ChooseCards,
    ChooseNextTrigger,
    DecisionResponse,
    assignment,
    assignment_token,
)
from yasuki_core.bots.policies import EconomicPolicy, GoldRushPolicy
from yasuki_core.engine.rules.turn.structure import END_OF_BATTLE, Phase, RoundKind
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment, Segment
from yasuki_core.engine.rules.vocabulary.victory import VictoryRule
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.abilities.model import Ability, itself
from yasuki_core.engine.rules.abilities.registry import register_ability
from yasuki_core.engine.rules.abilities.idioms import TRAIT_ENTRY
from yasuki_core.engine.rules.effects import (
    Ask,
    CreateBattle,
    CreateRaidAttack,
    ExemptFromResolutionBow,
    DelayedEffect,
    Destroy,
    DestroyProvince,
    Discard,
    Dishonor,
    GainHonor,
    GrantModifier,
    Move,
    Rehonor,
    Simultaneously,
)
from yasuki_core.engine.rules.vocabulary.decisions import Confirm
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Stat
from yasuki_core.engine.rules.vocabulary.locations import CardLocation
from yasuki_core.engine.rules.triggers import answered_action, apply_effect, resolve_effects
from yasuki_core.engine.rules.vocabulary.game_events import (
    ActionResolved,
    BattleEnded,
    BattleResolved,
    BattleSegmentStarted,
    Bowed,
    CardDiscarded,
    Destroying,
)
from yasuki_core.engine.table import Location, TableState, ZoneKey, ZoneRole, location_of
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import AttachmentType, Side
from yasuki_core.game_pieces.prints import ActionPrint, FatePrint

from tests.yasuki_core.engine.rules.conftest import probe_ability, probe_resolver
from tests.yasuki_core.engine.rules.test_interrupts import _honor_card
from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    end_phase,
    holding,
    personality,
    province_card,
    put_in_play,
    register,
    stronghold,
    terrain_at,
    two_seat_game,
)


def _session(*, defender_provinces: int = 3, units: int = 0) -> EngineSession:
    """A game whose Defender holds ``defender_provinces`` Provinces, so a declaration has somewhere
    to put its battlefields, and each seat ``units`` unbowed Personalities at home. P1 is active and
    so is always the Attacker.

    The Personalities go onto the table before the session opens, so the log's start snapshot holds
    them and a replayed assignment names cards the rebuilt game knows.
    """
    state = TableState.empty_two_seat()
    for idx in range(defender_provinces):
        province_card(state, f"def-prov{idx}", seat=PlayerId.P2, index=idx)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    for seat in PlayerId:
        for i in range(units):
            put_in_play(state, personality(f"{seat.name}-hero{i}", owner=seat))
    return EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _to_battle(session: EngineSession) -> EngineSession:
    """Pass out of the Action phase, leaving the Attack Phase open and undeclared."""
    end_phase(session)
    assert session.game.phase is Phase.BATTLE
    return session


def _assign_nothing(session: EngineSession) -> None:
    """Answer both seats' assignment questions with an empty answer, leaving every unit home.

    Bounded by the seat count rather than looping until nothing is pending, so a segment that failed
    to hand on fails the test instead of hanging it.
    """
    for _ in session.game.table.seats:
        pending = session.game.pending
        assert isinstance(pending, AssignUnits)
        session.submit(pending.seat, DecisionResponse())


def _fight_every_battlefield(session: EngineSession) -> None:
    """Fight out the attack, taking each battlefield in the order the engine offers it.

    Bounded by the battlefield count rather than looping until nothing is pending, so a fight loop
    that failed to advance fails the test instead of hanging it.
    """
    attack = session.game.attack
    assert attack is not None
    for _ in attack.battlefields:
        pending = session.game.pending
        assert isinstance(pending, ChooseBattlefield)
        session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
        _pass_out_the_segments(session)


def _province(seat: PlayerId, idx: int) -> ZoneKey:
    return ZoneKey(seat, ZoneRole.PROVINCE, idx)


def _hero_ids(seat: PlayerId, count: int) -> list[str]:
    """The ids :func:`_session` gives ``seat``'s Personalities."""
    return [f"{seat.name}-hero{i}" for i in range(count)]


def _request(candidates: tuple[str, ...]) -> AssignUnits:
    return AssignUnits(seat=PlayerId.P1, candidates=candidates, battlefields=2)


def _declared(defender_provinces: int = 2, units: int = 2) -> tuple[EngineSession, list[str]]:
    """A declared attack with ``units`` unbowed Personalities in each seat's home, paused on the
    Attacker's assignment question. Returns the session and the Attacker's Personality ids."""
    session = _to_battle(_session(defender_provinces=defender_provinces, units=units))
    session.act(PlayerId.P1, DeclareAttack())
    return session, _hero_ids(PlayerId.P1, units)


def _one_battlefield(
    attackers: dict[str, int],
    defenders: dict[str, int],
    *,
    province_strength: int = 0,
    defender_provinces: int = 1,
) -> EngineSession:
    """An attack on a single Province, with the named Personalities assigned to it at the Force each
    is given. Paused on the Attacker's choice of where to fight, which has only one answer.

    ``province_strength`` is printed on the Defender's Stronghold, which is where every one of its
    Provinces takes its base from. Only the battlefield at its first Province is fought over.
    """
    state = TableState.empty_two_seat()
    for index in range(defender_provinces):
        province_card(state, f"def-prov{index}", seat=PlayerId.P2, index=index)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    put_in_play(state, stronghold(PlayerId.P2, province_strength=province_strength))
    for card_id, force in {**attackers, **defenders}.items():
        owner = PlayerId.P1 if card_id in attackers else PlayerId.P2
        put_in_play(state, personality(card_id, owner=owner, force=force))
    session = _to_battle(EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE))

    session.act(PlayerId.P1, DeclareAttack())
    session.submit(PlayerId.P1, DecisionResponse(tuple(assignment_token(c, 0) for c in attackers)))
    session.submit(PlayerId.P2, DecisionResponse(tuple(assignment_token(c, 0) for c in defenders)))
    return session


def _in_play(session: EngineSession, card_id: str) -> bool:
    return any(card.id == card_id for card in session.game.table.battlefield.cards)


def _fight_one_battle(session: EngineSession) -> None:
    pending = session.game.pending
    assert isinstance(pending, ChooseBattlefield)
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
    _pass_out_the_segments(session)


def _pass_out_the_segments(session: EngineSession) -> None:
    """Pass both seats through the battle's segments, which is what carries it to resolution.

    A battle is an Action Round per segment before it resolves, so answering where to fight only
    opens the first one. Nothing here takes a battle action. These tests are about resolution.
    """
    for _ in range(20):
        attack = session.game.attack
        if attack is None or attack.battle_segment is None:
            return
        session.act(session.game.round.priority, Pass())
    raise AssertionError("the battle's segments never closed")


def _attacker_with_keywords(
    *, personality_keywords: tuple[str, ...] = (), follower_keywords: tuple[str, ...] = ()
) -> EngineSession:
    """A one-battlefield attack the Attacker wins uncontested, its single unit a Personality and one
    Follower carrying the given keywords."""
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    put_in_play(
        state, personality("hero", owner=PlayerId.P1, force=3, keywords=personality_keywords)
    )
    session = _to_battle(EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE))
    attached(
        session.game,
        attachment(
            "retainer",
            owner=PlayerId.P1,
            attachment_type=AttachmentType.FOLLOWER,
            keywords=follower_keywords,
        ),
        "hero",
    )
    session.act(PlayerId.P1, DeclareAttack())
    session.submit(PlayerId.P1, DecisionResponse((assignment_token("hero", 0),)))
    session.submit(PlayerId.P2, DecisionResponse())
    return session


def test_a_game_starts_with_no_attack():
    assert _session().game.attack is None


def test_the_attack_phase_permits_only_the_declaration():
    session = _to_battle(_session())

    assert session.game.round.timings.active == frozenset({ActionTiming.ATTACK})
    assert session.game.round.timings.others == frozenset()


def test_declare_is_offered_to_the_active_seat_alone():
    session = _to_battle(_session())

    assert DeclareAttack() in session.legal_actions(PlayerId.P1)
    assert session.legal_actions(PlayerId.P2) == []


def test_declare_is_not_offered_outside_the_attack_phase():
    session = _session()

    assert DeclareAttack() not in session.legal_actions(PlayerId.P1)


def test_declare_is_not_offered_twice_in_one_phase():
    session = _to_battle(_session())

    session.act(PlayerId.P1, DeclareAttack())
    _assign_nothing(session)
    _fight_every_battlefield(session)

    assert session.game.attack is not None
    assert session.legal_actions(PlayerId.P1) == [Pass()]


def test_a_second_declaration_is_refused():
    session = _to_battle(_session())
    session.act(PlayerId.P1, DeclareAttack())
    _assign_nothing(session)

    with pytest.raises(ValueError, match="not legal"):
        session.act(PlayerId.P1, DeclareAttack())


def test_declaration_creates_one_battlefield_per_defender_province():
    session = _to_battle(_session(defender_provinces=3))

    session.act(PlayerId.P1, DeclareAttack())

    attack = session.game.attack
    assert attack is not None
    assert attack.attacker is PlayerId.P1
    assert attack.defender is PlayerId.P2
    assert [info.province for info in attack.battlefields] == [
        _province(PlayerId.P2, idx) for idx in range(3)
    ]


def test_the_attackers_own_provinces_are_not_battlefields():
    # Both seats hold one Province, so a declaration that read the wrong seat and or both and is
    # visible in the battlefields it created.
    session = _to_battle(_session(defender_provinces=1))

    session.act(PlayerId.P1, DeclareAttack())

    attack = session.game.attack
    assert attack is not None
    assert [info.province for info in attack.battlefields] == [_province(PlayerId.P2, 0)]


def test_battlefields_follow_the_provinces_left_to_right_under_fresh_ids():
    session = _to_battle(_session(defender_provinces=3))
    game = session.game
    ops.destroy_province(game.table, PlayerId.P2, _province(PlayerId.P2, 1))
    created = ops.create_province(game.table, PlayerId.P2)
    gained = ops.gain_province(game.table, PlayerId.P2)

    session.act(PlayerId.P1, DeclareAttack())

    assert (created.idx, gained.idx) == (3, 4)  # the destroyed Province's id is never reused
    assert [info.province.idx for info in game.attack.battlefields] == [4, 0, 2, 3]


def test_a_passed_attack_phase_declares_nothing():
    session = _to_battle(_session())

    end_phase(session)

    assert session.game.phase is Phase.DYNASTY
    assert session.game.attack is None


def test_battlefields_cease_to_exist_when_the_phase_ends():
    session = _to_battle(_session())
    session.act(PlayerId.P1, DeclareAttack())
    _assign_nothing(session)
    _fight_every_battlefield(session)
    assert session.game.attack is not None

    end_phase(session)

    assert session.game.phase is Phase.DYNASTY
    assert session.game.attack is None


def test_an_attack_does_not_survive_into_the_next_turn():
    session = _to_battle(_session())
    session.act(PlayerId.P1, DeclareAttack())
    _assign_nothing(session)
    _fight_every_battlefield(session)

    while session.game.turn == 1 and not session.game.awaiting_decision:
        end_phase(session)

    assert session.game.turn == 2  # the loop ran out of turn, not out of patience
    assert session.game.attack is None


def test_a_declared_attack_replays_from_the_log():
    session = _to_battle(_session())
    session.act(PlayerId.P1, DeclareAttack())
    _assign_nothing(session)
    declared = session.game.attack

    replayed = session.log.replay()

    assert replayed.attack == declared


@pytest.mark.parametrize(
    "policy", [EconomicPolicy(), GoldRushPolicy()], ids=lambda policy: policy.name
)
def test_the_economic_policies_decline_the_attack(policy):
    # Neither has a model for a battle, and every published simulation number for the two of them
    # assumes they never take the offer.
    session = _to_battle(_session())
    view = session.project(PlayerId.P1)
    actions = session.legal_actions(PlayerId.P1)
    assert DeclareAttack() in actions

    assert policy.choose(view, actions) == Pass()


def test_the_defender_is_the_one_other_seat():
    game = two_seat_game()

    assert resolution.defender_of(game, PlayerId.P1) is PlayerId.P2
    assert resolution.defender_of(game, PlayerId.P2) is PlayerId.P1


def test_a_seat_with_no_opponent_has_no_defender():
    game = two_seat_game()
    del game.table.seats[PlayerId.P2]

    with pytest.raises(ValueError, match="0 opponents"):
        resolution.defender_of(game, PlayerId.P1)


def test_a_token_names_a_card_and_a_battlefield():
    # The literal pins the wire format, so changing the separator fails here rather than silently
    # in a saved game; the round trip pins the pair of functions against each other.
    assert assignment("hero-1@3") == ("hero-1", 3)
    assert assignment(assignment_token("a_card_id", 0)) == ("a_card_id", 0)


@pytest.mark.parametrize(
    "bogus",
    ["hero-1", "@2", "hero-1@", "hero-1@x"],
    ids=["no separator", "no card", "no index", "index is not a number"],
)
def test_a_token_naming_no_battlefield_is_refused(bogus):
    with pytest.raises(ValueError, match="not an assignment token"):
        assignment(bogus)


def test_every_unbowed_personality_at_home_pairs_with_every_battlefield():
    session = _to_battle(_session(defender_provinces=2, units=2))
    heroes = _hero_ids(PlayerId.P1, 2)
    session.act(PlayerId.P1, DeclareAttack())

    candidates = resolution.assignment_candidates(session.game, PlayerId.P1)

    assert set(candidates) == {
        assignment_token(hero, battlefield) for hero in heroes for battlefield in range(2)
    }


def test_a_bowed_personality_is_not_assignable():
    session = _to_battle(_session(defender_provinces=1, units=2))
    standing, bowed = _hero_ids(PlayerId.P1, 2)
    session.game.table.cards_by_id[bowed].bow()
    session.act(PlayerId.P1, DeclareAttack())

    assert resolution.assignable_units(session.game, PlayerId.P1) == [
        session.game.table.cards_by_id[standing]
    ]


def test_a_personality_already_at_a_battlefield_is_not_assignable():
    # Assigning moves a unit out of home. A unit already at a battlefield has nowhere to be assigned
    # from, and moving between battlefields is a card effect rather than an assignment.
    session = _to_battle(_session(defender_provinces=1, units=2))
    home, away = _hero_ids(PlayerId.P1, 2)
    session.act(PlayerId.P1, DeclareAttack())
    ops.assign(session.game.table, session.game.table.cards_by_id[away], 0)

    assert [card.id for card in resolution.assignable_units(session.game, PlayerId.P1)] == [home]


def test_only_the_seats_own_personalities_are_assignable():
    session = _to_battle(_session(defender_provinces=1, units=1))
    session.act(PlayerId.P1, DeclareAttack())

    assert [
        card.id for card in resolution.assignable_units(session.game, PlayerId.P1)
    ] == _hero_ids(PlayerId.P1, 1)


def test_there_are_no_candidates_without_a_declared_attack():
    session = _to_battle(_session(units=2))

    assert resolution.assignment_candidates(session.game, PlayerId.P1) == ()


def test_assigning_nothing_is_a_well_formed_answer():
    # The CR lets a seat keep some or all of its Personalities home.
    assert _request(("hero@0",)).accepts(DecisionResponse())


def test_an_answer_must_draw_on_the_candidates():
    request = _request(("hero@0", "hero@1"))

    assert request.accepts(DecisionResponse(("hero@1",)))
    assert not request.accepts(DecisionResponse(("someone_else@0",)))


def test_one_unit_cannot_be_assigned_to_two_battlefields():
    request = _request(("hero@0", "hero@1"))

    assert not request.accepts(DecisionResponse(("hero@0", "hero@1")))


def test_two_units_may_go_to_the_same_battlefield():
    request = _request(("hero@0", "other@0"))

    assert request.accepts(DecisionResponse(("hero@0", "other@0")))


def test_declaring_opens_the_maneuvers_segment():
    session, _ = _declared()

    assert session.game.attack.segment is Segment.MANEUVERS


def test_the_attacker_is_asked_to_assign_first():
    session, _ = _declared()

    assert isinstance(session.game.pending, AssignUnits)
    assert session.game.pending.seat is PlayerId.P1


def test_the_defender_is_asked_after_the_attacker():
    session, _ = _declared()

    session.submit(PlayerId.P1, DecisionResponse())

    assert isinstance(session.game.pending, AssignUnits)
    assert session.game.pending.seat is PlayerId.P2


def test_the_defender_answering_opens_the_fight_segment():
    session, _ = _declared()

    session.submit(PlayerId.P1, DecisionResponse())
    session.submit(PlayerId.P2, DecisionResponse())

    assert session.game.attack.segment is Segment.FIGHT
    assert isinstance(session.game.pending, ChooseBattlefield)
    assert session.game.pending.seat is PlayerId.P1  # the Attacker chooses where


def test_an_attack_never_opens_a_segment_its_ruleset_does_not_walk():
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    without_maneuvers = replace(
        ruleset.SHATTERED_EMPIRE, attack_segments=(Segment.DECLARATION, Segment.FIGHT)
    )
    session = _to_battle(EngineSession.start(state, PlayerId.P1, ruleset=without_maneuvers))

    session.act(PlayerId.P1, DeclareAttack())

    assert session.game.attack.segment is Segment.FIGHT
    assert isinstance(session.game.pending, ChooseBattlefield)


def test_an_assigned_personality_stands_at_its_battlefield():
    session, heroes = _declared(defender_provinces=2)

    session.submit(PlayerId.P1, DecisionResponse((assignment_token(heroes[0], 1),)))

    card = session.game.table.cards_by_id[heroes[0]]
    assert location_of(session.game.table, card).battlefield == 1
    # The one left behind stays home, which is what "may keep some or all of them home" means.
    assert location_of(session.game.table, session.game.table.cards_by_id[heroes[1]]).is_home


def test_assigning_takes_the_whole_unit_along():
    session, heroes = _declared(defender_provinces=1)
    follower = attached(session.game, attachment("banner", owner=PlayerId.P1), heroes[0])

    session.submit(PlayerId.P1, DecisionResponse((assignment_token(heroes[0], 0),)))

    assert location_of(session.game.table, follower).battlefield == 0


def test_an_assignment_names_the_segment_it_happened_in():
    session, heroes = _declared(defender_provinces=1)

    session.submit(PlayerId.P1, DecisionResponse((assignment_token(heroes[0], 0),)))

    assert session.game.attack.assigned_in == {heroes[0]: Segment.MANEUVERS}


def _two_maneuvers(
    *, defender_provinces: int = 2, empty_battlefields: bool = False
) -> EngineSession:
    """A declared attack under an arc that walks both Maneuvers segments, paused on the Attacker's
    first assignment. Each seat has a Cavalry Personality ``rider`` and one who is not, ``walker``,
    at home."""
    state = TableState.empty_two_seat()
    for idx in range(defender_provinces):
        province_card(state, f"def-prov{idx}", seat=PlayerId.P2, index=idx)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    for seat in PlayerId:
        put_in_play(
            state,
            personality(f"{seat.name}-rider", owner=seat, keywords=(keywords.CAVALRY,)),
        )
        put_in_play(state, personality(f"{seat.name}-walker", owner=seat))
    arc = replace(ruleset.THREE_DYNASTIES, cavalry_assign_to_empty_battlefields=empty_battlefields)
    session = _to_battle(EngineSession.start(state, PlayerId.P1, ruleset=arc))
    session.act(PlayerId.P1, DeclareAttack())
    return session


def test_cavalry_maneuvers_follows_the_first_assignment_and_takes_cavalry_alone():
    session = _two_maneuvers()

    session.submit(PlayerId.P1, DecisionResponse((assignment_token("P1-walker", 0),)))
    session.submit(PlayerId.P2, DecisionResponse((assignment_token("P2-walker", 0),)))

    assert session.game.attack.segment is Segment.CAVALRY_MANEUVERS
    pending = session.game.pending
    assert isinstance(pending, AssignUnits) and pending.seat is PlayerId.P1
    # The rider alone, and only where a unit already stands.
    assert pending.candidates == (assignment_token("P1-rider", 0),)

    session.submit(PlayerId.P1, DecisionResponse((assignment_token("P1-rider", 0),)))

    assert session.game.attack.assigned_in["P1-rider"] is Segment.CAVALRY_MANEUVERS
    assert session.game.pending.seat is PlayerId.P2
    assert session.game.pending.candidates == (assignment_token("P2-rider", 0),)

    session.submit(PlayerId.P2, DecisionResponse())

    assert session.game.attack.segment is Segment.FIGHT


def test_a_cavalry_unit_may_also_assign_in_the_first_maneuvers_segment():
    session = _two_maneuvers()

    assert assignment_token("P1-rider", 1) in session.game.pending.candidates


def test_cavalry_may_assign_anywhere_once_the_defender_has_assigned_no_personalities():
    session = _two_maneuvers()

    session.submit(PlayerId.P1, DecisionResponse((assignment_token("P1-walker", 0),)))
    session.submit(PlayerId.P2, DecisionResponse())

    assert session.game.pending.candidates == (
        assignment_token("P1-rider", 0),
        assignment_token("P1-rider", 1),
    )


def test_a_unit_on_either_side_opens_its_battlefield_to_cavalry():
    session = _two_maneuvers(defender_provinces=3)

    session.submit(PlayerId.P1, DecisionResponse((assignment_token("P1-walker", 1),)))
    session.submit(PlayerId.P2, DecisionResponse((assignment_token("P2-walker", 0),)))

    assert session.game.pending.candidates == (
        assignment_token("P1-rider", 0),
        assignment_token("P1-rider", 1),
    )


def test_an_arc_may_let_cavalry_assign_to_an_empty_battlefield():
    session = _two_maneuvers(empty_battlefields=True)

    session.submit(PlayerId.P1, DecisionResponse((assignment_token("P1-walker", 0),)))
    session.submit(PlayerId.P2, DecisionResponse((assignment_token("P2-walker", 0),)))

    assert assignment_token("P1-rider", 1) in session.game.pending.candidates


def test_a_follower_without_cavalry_keeps_its_unit_out_of_cavalry_maneuvers():
    session = _two_maneuvers()
    attached(
        session.game,
        attachment("retainer", owner=PlayerId.P1, attachment_type=AttachmentType.FOLLOWER),
        "P1-rider",
    )

    session.submit(PlayerId.P1, DecisionResponse())
    session.submit(PlayerId.P2, DecisionResponse())

    # The Attacker's unit is Infantry now and is passed over. The Defender's rider is asked.
    assert session.game.attack.segment is Segment.CAVALRY_MANEUVERS
    assert session.game.pending.seat is PlayerId.P2


def test_cavalry_maneuvers_asks_no_seat_with_no_cavalry_to_send():
    session = _two_maneuvers()

    session.submit(
        PlayerId.P1,
        DecisionResponse((assignment_token("P1-walker", 0), assignment_token("P1-rider", 0))),
    )
    session.submit(
        PlayerId.P2,
        DecisionResponse((assignment_token("P2-walker", 0), assignment_token("P2-rider", 0))),
    )

    assert session.game.attack.segment is Segment.FIGHT
    assert isinstance(session.game.pending, ChooseBattlefield)


def test_a_unit_that_stayed_home_names_no_window():
    session, heroes = _declared(defender_provinces=1)

    session.submit(PlayerId.P1, DecisionResponse())

    assert heroes[0] not in session.game.attack.assigned_in


def test_both_seats_assign_to_the_same_battlefield():
    session, heroes = _declared(defender_provinces=1)
    session.submit(PlayerId.P1, DecisionResponse((assignment_token(heroes[0], 0),)))
    defender = resolution.assignable_units(session.game, PlayerId.P2)[0]

    session.submit(PlayerId.P2, DecisionResponse((assignment_token(defender.id, 0),)))

    assert location_of(session.game.table, defender).battlefield == 0
    assert (
        location_of(session.game.table, session.game.table.cards_by_id[heroes[0]]).battlefield == 0
    )


def test_an_attacking_unit_bows_and_comes_home_after_its_battle():
    # After Resolution 0.1: attacking units bow, then return home, both as effects of the
    # resolution. The Defender has nothing there, so nothing destroys the attacker.
    session, heroes = _declared(defender_provinces=1)
    session.submit(PlayerId.P1, DecisionResponse((assignment_token(heroes[0], 0),)))
    session.submit(PlayerId.P2, DecisionResponse())
    card = session.game.table.cards_by_id[heroes[0]]
    assert not location_of(session.game.table, card).is_home

    _fight_every_battlefield(session)

    assert location_of(session.game.table, card).is_home
    assert card.bowed


def test_a_full_maneuvers_segment_replays_from_the_log():
    session, heroes = _declared(defender_provinces=2)
    session.submit(PlayerId.P1, DecisionResponse((assignment_token(heroes[0], 1),)))
    session.submit(PlayerId.P2, DecisionResponse())

    replayed = session.log.replay()

    assert replayed.attack == session.game.attack


def test_a_bowed_follower_does_not_block_its_personality():
    # The CR puts the restriction on the Personality, not the unit. Filtering on the unit instead
    # would strand a whole army behind one bowed Follower.
    session = _to_battle(_session(defender_provinces=1, units=1))
    leader = _hero_ids(PlayerId.P1, 1)[0]
    follower = attached(session.game, attachment("banner", owner=PlayerId.P1), leader)
    follower.bow()
    session.act(PlayerId.P1, DeclareAttack())

    assert [card.id for card in resolution.assignable_units(session.game, PlayerId.P1)] == [leader]


def test_opening_the_maneuvers_segment_outside_an_attack_is_an_error():
    with pytest.raises(ValueError, match="no attack is declared"):
        resolution.open_maneuvers(two_seat_game())


def test_a_seat_with_nothing_to_assign_is_still_asked():
    # An empty candidate list is an answerable question, not a skipped one: the seat has to decline
    # before the segment moves on, and a segment that skipped it would never reach the Defender.
    session = _to_battle(_session(defender_provinces=1, units=0))

    session.act(PlayerId.P1, DeclareAttack())

    pending = session.game.pending
    assert isinstance(pending, AssignUnits)
    assert pending.seat is PlayerId.P1
    assert pending.candidates == ()

    session.submit(PlayerId.P1, DecisionResponse())

    assert isinstance(session.game.pending, AssignUnits)
    assert session.game.pending.seat is PlayerId.P2


def test_an_armys_force_is_the_sum_of_its_units():
    session = _one_battlefield({"a": 3, "b": 4}, {"d": 5})

    assert resolution.army_force(session.game, 0, PlayerId.P1) == 7
    assert resolution.army_force(session.game, 0, PlayerId.P2) == 5


def test_a_side_with_no_units_has_zero_force():
    session = _one_battlefield({"a": 3}, {})

    assert resolution.army_force(session.game, 0, PlayerId.P2) == 0


def test_a_bowed_personality_contributes_nothing_at_resolution():
    session = _one_battlefield({"a": 3, "b": 4}, {"d": 5})
    session.game.table.cards_by_id["b"].bow()

    assert resolution.army_force(session.game, 0, PlayerId.P1) == 3


def test_the_attacker_winning_destroys_the_defending_army():
    session = _one_battlefield({"a": 5}, {"d": 2})

    _fight_one_battle(session)

    assert not _in_play(session, "d")
    assert _in_play(session, "a")


def test_the_defender_winning_destroys_the_attacking_army():
    session = _one_battlefield({"a": 2}, {"d": 5})

    _fight_one_battle(session)

    assert not _in_play(session, "a")
    assert _in_play(session, "d")


def test_a_tie_with_units_on_both_sides_destroys_both_armies():
    session = _one_battlefield({"a": 4}, {"d": 4})

    _fight_one_battle(session)

    assert not _in_play(session, "a")
    assert not _in_play(session, "d")


def test_a_tie_on_zero_force_with_an_empty_side_has_no_outcome():
    # Not the same as a tie that destroys nothing: nobody wins, nobody loses, and no honor moves.
    session = _one_battlefield({}, {"d": 0})
    honor_before = {seat: session.game.table.seats[seat].honor for seat in PlayerId}

    _fight_one_battle(session)

    assert _in_play(session, "d")
    assert {seat: session.game.table.seats[seat].honor for seat in PlayerId} == honor_before


def test_the_province_survives_when_force_only_matches_its_strength():
    # Strictly greater, not equal: attacking 5 against 2 defending and Province Strength 3 is
    # exactly the threshold and leaves the Province standing.
    session = _one_battlefield({"a": 5}, {"d": 2}, province_strength=3)

    _fight_one_battle(session)

    assert ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0) in session.game.table.zones


def test_the_province_falls_when_force_clears_its_strength():
    session = _one_battlefield({"a": 6}, {"d": 2}, province_strength=3)

    _fight_one_battle(session)

    assert ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0) not in session.game.table.zones


def _at_no_province(session: EngineSession) -> None:
    """Rewrite the attack's first battlefield as one not associated with any Province (CR,
    Battlefields)."""
    attack = session.game.attack
    assert attack is not None
    attack.amend(0, province=None)


def test_a_battlefield_at_no_province_offers_no_province_to_destroy():
    session = _one_battlefield({"a": 9}, {"d": 2})
    _at_no_province(session)

    effects = resolution.resolution_effects(session.game, 0)

    assert effects == [
        Simultaneously((Destroy("d", Rulebook.BATTLE_RESOLUTION),)),
        GainHonor(PlayerId.P1, 2, personalities=("a",)),
    ]


def test_a_won_battle_at_no_province_still_destroys_the_army_and_pays_honor():
    session = _one_battlefield({"a": 9}, {"d": 2})
    _at_no_province(session)
    before = session.game.table.seats[PlayerId.P1].honor

    _fight_one_battle(session)

    assert not _in_play(session, "d")
    assert session.game.table.seats[PlayerId.P1].honor - before == 2
    assert ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0) in session.game.table.zones


def test_honor_is_twice_the_cards_destroyed_not_the_units():
    # One unit, three cards. Counting units would pay 2 and counting cards pays 6, so the multi-
    # Follower unit is what makes the two readings disagree.
    session = _one_battlefield({"a": 5}, {"d": 2})
    for follower_id in ("f1", "f2"):
        attached(
            session.game,
            attachment(follower_id, owner=PlayerId.P2, attachment_type=AttachmentType.FOLLOWER),
            "d",
        )
    before = session.game.table.seats[PlayerId.P1].honor

    _fight_one_battle(session)

    assert session.game.table.seats[PlayerId.P1].honor - before == 6


def test_resolution_honor_is_not_open_to_the_honor_interrupt():
    # Battle resolution is a rulebook procedure with no Interrupt step (CR, Interrupt Actions), so
    # a defender holding an Honor card is not asked before the attacker's gain lands.
    session = _one_battlefield({"a": 5}, {"d": 2})
    _honor_card(session.game.table, "P2-honor0", PlayerId.P2)
    before = session.game.table.seats[PlayerId.P1].honor

    _fight_one_battle(session)

    assert session.game.pending is None
    assert session.game.table.seats[PlayerId.P1].honor - before == 2


def test_every_dishonorable_personality_in_a_winning_army_is_rehonored_for_the_one_gain():
    # CR, Rehonoring 0.3: "all such dishonorable Personalities are rehonored, substituting for the
    # Honor gain."
    session = _one_battlefield({"a": 3, "b": 3, "c": 3}, {"d": 1})
    for card_id in ("a", "b"):
        session.game.table.cards_by_id[card_id].dishonor()
    before = session.game.table.seats[PlayerId.P1].honor

    _fight_one_battle(session)

    cards = session.game.table.cards_by_id
    assert not any(cards[card_id].dishonorable for card_id in ("a", "b", "c"))
    assert session.game.table.seats[PlayerId.P1].honor == before


def test_a_tie_rehonors_each_army_at_once_then_destroys_both_at_once():
    # CR, Battle Resolution: "the Attacker and Defender each destroy all units in the enemy army";
    # CR, Rehonoring 0.3: "all dishonorable Personalities in an army are rehonored before being
    # destroyed".
    session = _one_battlefield({"a": 3, "b": 1}, {"d": 4})
    session.game.table.cards_by_id["b"].dishonor()

    effects = resolution.resolution_effects(session.game, 0)

    resolving = Rulebook.BATTLE_RESOLUTION
    assert effects == [
        Simultaneously((Rehonor("b"),)),
        Simultaneously((Destroy("d", resolving), Destroy("a", resolving), Destroy("b", resolving))),
        GainHonor(PlayerId.P2, 4),
    ]


def test_a_tied_armys_dishonorable_personality_is_rehonored_before_he_dies():
    # CR, Rehonoring 0.3: rehonored "before being destroyed, in substitution for their army's
    # leader's Honor gain". He dies honorable, so the death costs nothing, and the other seat is
    # paid as usual.
    session = _one_battlefield({"a": 4}, {"d": 4})
    session.game.table.cards_by_id["a"].dishonor()
    seats = session.game.table.seats
    before = {seat: seats[seat].honor for seat in PlayerId}

    _fight_one_battle(session)

    assert not _in_play(session, "a")
    assert not session.game.table.cards_by_id["a"].dishonorable
    assert seats[PlayerId.P1].honor == before[PlayerId.P1]
    assert seats[PlayerId.P2].honor - before[PlayerId.P2] == 2


def test_a_tie_pays_each_seat_for_the_army_it_destroyed():
    session = _one_battlefield({"a": 4}, {"d": 4})
    seats = session.game.table.seats
    before = {seat: seats[seat].honor for seat in PlayerId}

    _fight_one_battle(session)

    assert seats[PlayerId.P1].honor - before[PlayerId.P1] == 2
    assert seats[PlayerId.P2].honor - before[PlayerId.P2] == 2


def test_a_losing_army_pays_its_destroyer_nothing_extra_for_the_province():
    # Honor counts cards in the enemy army; a destroyed Province is not one of them.
    session = _one_battlefield({"a": 6}, {"d": 2}, province_strength=3)
    before = session.game.table.seats[PlayerId.P1].honor

    _fight_one_battle(session)

    assert session.game.table.seats[PlayerId.P1].honor - before == 2


def test_every_battlefield_is_fought_exactly_once():
    session, _ = _declared(defender_provinces=3, units=0)
    session.submit(PlayerId.P1, DecisionResponse())
    session.submit(PlayerId.P2, DecisionResponse())

    fought_at = []
    for _ in range(3):
        pending = session.game.pending
        assert isinstance(pending, ChooseBattlefield)
        fought_at.append(int(pending.candidates[0]))
        session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
        _pass_out_the_segments(session)

    assert sorted(fought_at) == [0, 1, 2]
    assert session.game.attack.fought == frozenset({0, 1, 2})
    assert session.game.pending is None


def test_a_battlefield_already_fought_at_is_not_offered_again():
    session, _ = _declared(defender_provinces=3, units=0)
    session.submit(PlayerId.P1, DecisionResponse())
    session.submit(PlayerId.P2, DecisionResponse())
    first = session.game.pending.candidates[0]

    session.submit(PlayerId.P1, DecisionResponse((first,)))
    _pass_out_the_segments(session)

    assert first not in session.game.pending.candidates


def test_the_defender_holds_its_battlefield_until_the_last_battle():
    # After Resolution 0.2: defending units go home only once the Attack Phase's last battle is
    # over.
    state = TableState.empty_two_seat()
    for idx in range(2):
        province_card(state, f"def-prov{idx}", seat=PlayerId.P2, index=idx)
    put_in_play(state, personality("holder", owner=PlayerId.P2, force=1))
    session = _to_battle(EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE))
    session.act(PlayerId.P1, DeclareAttack())
    session.submit(PlayerId.P1, DecisionResponse())
    session.submit(PlayerId.P2, DecisionResponse((assignment_token("holder", 0),)))
    holder = session.game.table.cards_by_id["holder"]

    _fight_one_battle(session)  # the battle at the defended battlefield, but not the last one

    assert location_of(session.game.table, holder).battlefield == 0

    _fight_one_battle(session)  # the last battle of the phase

    assert location_of(session.game.table, holder).is_home
    assert not holder.bowed


def test_a_conqueror_unit_goes_home_without_bowing():
    session = _attacker_with_keywords(personality_keywords=(keywords.CONQUEROR,))
    cards = session.game.table.cards_by_id

    _fight_one_battle(session)

    assert location_of(session.game.table, cards["hero"]).is_home
    assert not cards["hero"].bowed
    # "Cards in a Conqueror Personality's unit" and the Follower is exempt too.
    assert not cards["retainer"].bowed


def test_conqueror_on_a_follower_exempts_nobody():
    # The CR keys the exemption on the Personality, not on the unit. Reading it as a unit keyword
    # would let one Conqueror Follower stand a whole army up.
    session = _attacker_with_keywords(follower_keywords=(keywords.CONQUEROR,))
    cards = session.game.table.cards_by_id

    _fight_one_battle(session)

    assert cards["hero"].bowed
    assert cards["retainer"].bowed


def test_a_unit_without_conqueror_bows_every_card_in_it():
    session = _attacker_with_keywords()
    cards = session.game.table.cards_by_id

    _fight_one_battle(session)

    assert cards["hero"].bowed and cards["retainer"].bowed


def test_the_resolution_announces_each_card_it_bows():
    session = _attacker_with_keywords()

    _fight_one_battle(session)

    events = session.game.turn_events
    resolved = next(
        index for index, event in enumerate(events) if isinstance(event, BattleResolved)
    )
    bowed = {event.card_id for event in events[resolved:] if isinstance(event, Bowed)}
    assert bowed == {"hero", "retainer"}


def test_an_attack_can_name_an_attacker_other_than_the_active_seat():
    # The Declaration Segment always offers it to the active player, but a card that creates an
    # attack names its own Attacker and a Counterattack has the seat that just defended attacking.
    session = _to_battle(_session(defender_provinces=1))

    resolution.declare_attack(session.game, PlayerId.P2)

    attack = session.game.attack
    assert attack.attacker is PlayerId.P2
    assert attack.defender is PlayerId.P1
    assert [info.province.owner for info in attack.battlefields] == [PlayerId.P1]


def test_a_battlefield_with_no_units_at_all_has_no_outcome():
    # The Empty Battlefield: exactly one battle happens at every battlefield, including the ones
    # nobody went to. Nothing is destroyed and no honor moves.
    session = _one_battlefield({}, {})
    seats = session.game.table.seats
    before = {seat: seats[seat].honor for seat in PlayerId}

    _fight_one_battle(session)

    assert session.game.attack.fought == frozenset({0})
    assert {seat: seats[seat].honor for seat in PlayerId} == before
    assert ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0) in session.game.table.zones


def test_a_tie_never_destroys_the_province():
    # Only an Attacker who wins can take a Province, and only by clearing its Strength. A tie that
    # wipes both armies leaves the land alone.
    session = _one_battlefield({"a": 4}, {"d": 4})

    _fight_one_battle(session)

    assert not _in_play(session, "a") and not _in_play(session, "d")
    assert ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0) in session.game.table.zones


def test_losing_the_last_province_loses_the_game():
    # CR, Military Loss/Victory: a player loses immediately with no Provinces remaining.
    session = _one_battlefield({"a": 6}, {"d": 2}, province_strength=3)
    assert session.game.loser is None

    _fight_one_battle(session)

    assert session.game.loser is PlayerId.P2
    assert session.game.game_over


def test_losing_a_province_that_is_not_the_last_does_not_end_the_game():
    session = _one_battlefield({"a": 6}, {}, defender_provinces=2)

    _fight_one_battle(session)

    assert ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0) not in session.game.table.zones
    assert session.game.loser is None


def test_a_seat_not_held_to_the_military_loss_keeps_playing_without_provinces():
    # The per-seat hatch a card like Hidden Catacombs of the Scorpion needs and "You will not lose,
    # or be eliminated, by Dishonor" is the same shape, one seat excused from one rule.
    session = _one_battlefield({"a": 6}, {"d": 2}, province_strength=3)
    # Dropping the one rule rather than all of them: with a second member these stop being the same
    # answer, and the test would quietly start asserting something weaker.
    session.game.active_rules[PlayerId.P2] = frozenset(VictoryRule) - {VictoryRule.MILITARY_LOSS}

    _fight_one_battle(session)

    assert ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0) not in session.game.table.zones
    assert session.game.loser is None


def _outcome(session: EngineSession, battlefield: int = 0):
    """What the battle at ``battlefield`` recorded, once one has been fought there."""
    return session.game.attack.battlefields[battlefield].outcome


def test_a_battlefield_has_no_outcome_until_a_battle_is_fought_there():
    session = _one_battlefield({"a": 4}, {"d": 2})

    assert _outcome(session) is None


def test_a_won_battle_records_the_winner_and_what_it_destroyed():
    session = _one_battlefield({"a": 4}, {"d": 2})

    _fight_one_battle(session)

    outcome = _outcome(session)
    assert outcome.winner is PlayerId.P1
    assert outcome.destroyed == ("d",)
    assert outcome.honor == {PlayerId.P1: 2}  # twice the one card it destroyed


def _before_resolution(effects):
    def _react(ctx):
        return effects(ctx) if ctx.event.segment is BattleSegment.RESOLUTION else []

    return _react


def test_a_trait_before_battle_resolution_changes_the_forces_resolution_reads(reacting):
    session = _one_battlefield({"a": 4}, {"d": 2})
    reacting(
        BattleSegmentStarted,
        "d",
        _before_resolution(
            lambda ctx: [GrantModifier("d", "d", Stat.FORCE, 3, Duration.UNTIL_END_OF_TURN)]
        ),
    )

    _fight_one_battle(session)

    assert _outcome(session).winner is PlayerId.P2


def test_a_question_before_battle_resolution_is_answered_before_the_forces_are_read(reacting):
    session = _one_battlefield({"a": 4}, {"d": 2})
    reacting(
        BattleSegmentStarted,
        "d",
        _before_resolution(
            lambda ctx: [Ask(ctx.card.owner, "Rally?", "rally_probe", ("d",), source_id="d")]
        ),
    )

    def _rally(game, node, source_id, chosen, seat):
        return [GrantModifier("d", "d", Stat.FORCE, 3, Duration.UNTIL_END_OF_TURN)]

    with probe_resolver("rally_probe", _rally):
        session.submit(PlayerId.P1, DecisionResponse(("0",)))
        while session.game.round.kind is RoundKind.BATTLE_SEGMENT:
            session.act(session.game.round.priority, Pass())
        assert isinstance(session.game.pending, Confirm)
        assert _outcome(session) is None

        session.submit(PlayerId.P2, DecisionResponse(("d",)))

    assert _outcome(session).winner is PlayerId.P2


def test_a_tied_battle_records_no_winner_and_both_armies_destroyed():
    session = _one_battlefield({"a": 4}, {"d": 4})

    _fight_one_battle(session)

    outcome = _outcome(session)
    assert outcome.winner is None
    assert set(outcome.destroyed) == {"a", "d"}


def test_an_outcome_says_whether_the_province_fell():
    session = _one_battlefield({"a": 9}, {"d": 2}, province_strength=3)

    _fight_one_battle(session)

    assert _outcome(session).province_destroyed


def test_an_outcome_says_the_province_stood_when_the_force_fell_short():
    session = _one_battlefield({"a": 5}, {"d": 2}, province_strength=3)

    _fight_one_battle(session)

    assert not _outcome(session).province_destroyed


def test_an_outcome_at_no_province_never_says_the_province_fell():
    session = _one_battlefield({"a": 9}, {"d": 2})
    _at_no_province(session)

    _fight_one_battle(session)

    assert not _outcome(session).province_destroyed


def test_battle_resolved_at_no_province_names_none():
    session = _one_battlefield({"a": 9}, {"d": 2})
    _at_no_province(session)

    _fight_one_battle(session)

    (resolved,) = _battles_resolved(session)
    assert resolved.province is None
    assert resolved.winner is PlayerId.P1


def test_the_current_province_is_none_at_a_battlefield_at_no_province():
    session = _one_battlefield({"a": 9}, {"d": 2})
    _at_no_province(session)
    pending = session.game.pending
    assert isinstance(pending, ChooseBattlefield)

    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))

    assert session.game.attack.current_province is None


def test_the_current_province_raises_between_battles():
    # None means a battlefield not associated with any Province, so no battle being fought has to
    # be an error rather than the same None.
    session = _one_battlefield({"a": 9}, {"d": 2})

    with pytest.raises(ValueError, match="no battle is being fought"):
        session.game.attack.current_province


def test_a_battle_that_did_nothing_records_an_outcome_saying_so():
    """A tie on zero Force with a side empty is an outcome, and an empty one and distinct from a
    battlefield nobody has fought at yet."""
    session = _one_battlefield({}, {"d": 0})

    _fight_one_battle(session)

    outcome = _outcome(session)
    assert outcome is not None
    assert outcome.winner is None
    assert outcome.destroyed == ()
    assert outcome.honor == {}


def test_an_outcome_reads_the_honor_that_actually_moved():
    """Off the board either side of resolution rather than off the honor the effects asked for, so
    the figure still matches once a card can move honor of its own during a battle."""
    session = _one_battlefield({"a": 4}, {"d": 2})
    before = session.game.table.seats[PlayerId.P1].honor

    _fight_one_battle(session)

    after = session.game.table.seats[PlayerId.P1].honor
    assert _outcome(session).honor[PlayerId.P1] == after - before


def test_each_battlefield_records_only_its_own_casualties():
    """Two battles in one Attack Phase, so an outcome built from the events of the whole action
    rather than of its own battle would report the first battle's dead at the second."""
    state = TableState.empty_two_seat()
    for index in range(2):
        province_card(state, f"def-prov{index}", seat=PlayerId.P2, index=index)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    put_in_play(state, stronghold(PlayerId.P2, province_strength=0))
    for index in range(2):
        put_in_play(state, personality(f"atk{index}", owner=PlayerId.P1, force=4))
        put_in_play(state, personality(f"def{index}", owner=PlayerId.P2, force=2))
    session = _to_battle(EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE))
    session.act(PlayerId.P1, DeclareAttack())
    session.submit(
        PlayerId.P1, DecisionResponse(tuple(assignment_token(f"atk{i}", i) for i in range(2)))
    )
    session.submit(
        PlayerId.P2, DecisionResponse(tuple(assignment_token(f"def{i}", i) for i in range(2)))
    )

    _fight_every_battlefield(session)

    battlefields = session.game.attack.battlefields
    assert battlefields[0].outcome.destroyed == ("def0",)
    assert battlefields[1].outcome.destroyed == ("def1",)


def _battles_resolved(session: EngineSession) -> list[BattleResolved]:
    return [event for event in session.game.turn_events if isinstance(event, BattleResolved)]


def test_a_fought_battle_announces_battle_resolved_once_with_its_outcome():
    session = _one_battlefield({"a": 9}, {"d": 2}, province_strength=3)

    _fight_one_battle(session)

    assert _battles_resolved(session) == [
        BattleResolved(
            battlefield=0,
            province=_province(PlayerId.P2, 0),
            attacker=PlayerId.P1,
            defender=PlayerId.P2,
            winner=PlayerId.P1,
            province_destroyed=True,
            destroyed=("d",),
            ever_present=frozenset({(PlayerId.P1, "a"), (PlayerId.P2, "d")}),
            present_at_resolution=frozenset({(PlayerId.P1, "a"), (PlayerId.P2, "d")}),
            attacking_force=9,
            defending_force=2,
            destroyed_controllers=frozenset({PlayerId.P2}),
            terrains_played=frozenset(),
            terrains_destroyed=frozenset(),
        )
    ]


def test_battle_resolved_records_only_who_stood_at_the_battle_as_it_resolved():
    session = _one_battlefield({"a": 9, "scout": 4}, {"d": 2})
    pending = session.game.pending
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
    resolve_effects(session.game, [Move("scout", Location.home(PlayerId.P1))])

    _pass_out_the_segments(session)

    (resolved,) = _battles_resolved(session)
    assert (PlayerId.P1, "scout") in resolved.ever_present
    assert resolved.present_at_resolution == frozenset({(PlayerId.P1, "a"), (PlayerId.P2, "d")})
    assert (resolved.attacking_force, resolved.defending_force) == (9, 2)


def test_a_battle_announces_its_end_with_how_it_resolved():
    session = _one_battlefield({"a": 9}, {"d": 2}, province_strength=3)

    _fight_one_battle(session)

    ended = [event for event in session.game.turn_events if isinstance(event, BattleEnded)]
    assert ended == [BattleEnded(_battles_resolved(session)[0], frozenset())]


def test_ending_a_battle_that_never_resolved_names_its_battlefield():
    session = _one_battlefield({"a": 1}, {"d": 1})
    session.submit(PlayerId.P1, DecisionResponse(("0",)))

    with pytest.raises(RuntimeError, match="battlefield 0 ended without resolving"):
        resolution.EndBattle().resume(session.game)


def test_a_passed_attack_phase_announces_no_battle():
    session = _to_battle(_session())

    session.act(PlayerId.P1, Pass())

    assert _battles_resolved(session) == []


def test_a_unit_moved_home_before_the_fight_is_still_recorded_as_present():
    # Applied raw: the session is paused on the choice of battlefield, and a cascade refuses to run
    # mid-decision, while the move itself asks nothing.
    session = _one_battlefield({"a": 4}, {"d": 2})
    apply_effect(session.game, Move("d", Location.home(PlayerId.P2)))

    _fight_one_battle(session)

    (resolved,) = _battles_resolved(session)
    assert (PlayerId.P2, "d") in resolved.ever_present
    assert resolved.destroyed == ()


def test_a_unit_arriving_by_a_move_after_assignment_is_recorded_as_present():
    session = _one_battlefield({"a": 4}, {"d": 2})
    put_in_play(session.game.table, personality("late", owner=PlayerId.P2, force=1))
    apply_effect(session.game, Move("late", Location.at_battlefield(0)))

    _fight_one_battle(session)

    (resolved,) = _battles_resolved(session)
    assert (PlayerId.P2, "late") in resolved.ever_present
    assert "late" in resolved.destroyed


def test_each_battlefield_records_only_the_units_that_stood_at_it():
    session, attackers = _declared(defender_provinces=2, units=1)
    session.submit(PlayerId.P1, DecisionResponse((assignment_token(attackers[0], 0),)))
    session.submit(PlayerId.P2, DecisionResponse((assignment_token("P2-hero0", 1),)))

    _fight_every_battlefield(session)

    present = {event.battlefield: event.ever_present for event in _battles_resolved(session)}
    assert present == {
        0: frozenset({(PlayerId.P1, attackers[0])}),
        1: frozenset({(PlayerId.P2, "P2-hero0")}),
    }


register_ability(
    "battle_response_probe",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=itself,
        effects=lambda game, node, source, target: [],
        hits_every_target=True,
    ),
)


def _resolved_with_a_responder(*, defender_provinces: int = 2) -> EngineSession:
    """A battle the Attacker wins, resolved with the Attacker holding a Response, so the step opens.
    Two Defender Provinces by default, so the win does not end the game."""
    session = _one_battlefield({"a": 4}, {"d": 2}, defender_provinces=defender_provinces)
    put_in_play(
        session.game.table, holding("probe", printed_id="battle_response_probe", owner=PlayerId.P1)
    )
    pending = session.game.pending
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
    while session.game.round.kind is RoundKind.BATTLE_SEGMENT:
        session.act(session.game.round.priority, Pass())
    return session


def test_a_battles_resolution_opens_a_response_step_before_after_resolution():
    session = _resolved_with_a_responder()

    attack = session.game.attack
    assert session.game.round.kind is RoundKind.RESPONSE
    assert attack.battle_segment is BattleSegment.RESOLUTION and attack.current == 0
    assert not session.game.table.cards_by_id["a"].bowed
    assert location_of(session.game.table, session.game.table.cards_by_id["a"]).battlefield == 0
    assert _battles_resolved(session)


def test_passing_out_of_the_response_step_runs_after_resolution():
    session = _resolved_with_a_responder()

    # The Attacker is the only seat holding a Response, so its pass closes the step.
    session.act(session.game.round.priority, Pass())

    attack = session.game.attack
    assert session.game.round.kind is RoundKind.PHASE
    assert attack.battle_segment is None and attack.current is None
    assert session.game.table.cards_by_id["a"].bowed
    assert location_of(session.game.table, session.game.table.cards_by_id["a"]).is_home


def test_taking_the_response_runs_after_resolution_too():
    """The step closes on the Response taken, with nobody left to ask, so the After Resolution held
    beneath it has to run there and not wait for the next input."""
    session = _resolved_with_a_responder()

    session.act(session.game.round.priority, ActivateAbility("probe"))

    attack = session.game.attack
    assert session.game.round.kind is RoundKind.PHASE
    assert attack.battle_segment is None and attack.current is None
    assert session.game.table.cards_by_id["a"].bowed
    assert location_of(session.game.table, session.game.table.cards_by_id["a"]).is_home


def test_a_win_opens_no_response_step_over_the_finished_game():
    """The Defender's last Province falls at resolution, which ends the game there (CR, Military
    Loss/Victory), and a game that is won is over rather than responded to."""
    session = _resolved_with_a_responder(defender_provinces=1)

    assert session.game.game_over
    assert session.game.round.kind is not RoundKind.RESPONSE
    assert session.game.round_stack == []


def test_a_trait_pausing_on_the_announcement_resolves_before_the_step_opens(reacting):
    # The stash of a paused trait and the After Resolution work item share the stack, so the item
    # has to be queued first: answered the other way round, the answer would find the wrong item.
    reacting(
        BattleResolved,
        "battle_hand_probe",
        lambda ctx: [Ask(ctx.card.owner, "Play it?", TRAIT_ENTRY, source_id=ctx.card.id)],
        where=(CardLocation.HAND,),
    )
    session = _one_battlefield({"a": 4}, {"d": 2}, defender_provinces=2)
    table = session.game.table
    put_in_play(table, holding("probe", printed_id="battle_response_probe", owner=PlayerId.P1))
    held = L5RCard.of(
        FatePrint,
        id="held",
        name="Probe",
        printed_id="battle_hand_probe",
        side=Side.FATE,
        owner=PlayerId.P1,
    )
    table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(register(table, held))
    pending = session.game.pending
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
    while session.game.round.kind is RoundKind.BATTLE_SEGMENT:
        session.act(session.game.round.priority, Pass())
    assert isinstance(session.game.pending, Confirm)

    session.submit(PlayerId.P1, DecisionResponse(()))

    assert session.game.round.kind is RoundKind.RESPONSE
    assert not session.game.table.cards_by_id["a"].bowed


def test_after_resolution_discards_the_terrain_at_its_own_battlefield_only():
    game = two_seat_game()
    for index in range(2):
        province_card(game, f"def-prov{index}", seat=PlayerId.P2, index=index)
    resolution.declare_attack(game, PlayerId.P1)
    here = terrain_at(game, "here", battlefield=0)
    there = terrain_at(game, "there", battlefield=1)

    resolution.after_resolution(game, 0, last_battle=False)

    discard = game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.FATE_DISCARD)].cards
    assert here in discard
    assert location_of(game.table, there).battlefield == 1


def test_a_question_asked_on_a_terrains_discard_is_answered_before_the_battle_moves_on(reacting):
    reacting(
        CardDiscarded,
        "terrain_discard_probe",
        lambda ctx: (
            [Ask(ctx.card.owner, "Answer it?", TRAIT_ENTRY, source_id=ctx.card.id)]
            if ctx.event.card_id == "ground"
            else []
        ),
    )
    session = _one_battlefield({"a": 4}, {"d": 2}, defender_provinces=2)
    table = session.game.table
    put_in_play(table, holding("probe", printed_id="terrain_discard_probe", owner=PlayerId.P1))
    terrain_at(table, "ground", battlefield=0)
    pending = session.game.pending
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
    while session.game.round.kind is RoundKind.BATTLE_SEGMENT:
        session.act(session.game.round.priority, Pass())
    assert isinstance(session.game.pending, Confirm)
    assert session.game.attack.battle_segment is BattleSegment.AFTER_RESOLUTION

    session.submit(PlayerId.P1, DecisionResponse(()))

    assert session.game.attack.current is None
    assert isinstance(session.game.pending, ChooseBattlefield)


def test_the_terrain_is_discarded_before_the_end_of_battle_delays_resolve(reacting):
    discarded: list[str] = []

    def record(ctx):
        if ctx.event.card_id in ("ground", "marker"):
            discarded.append(ctx.event.card_id)
        return []

    reacting(CardDiscarded, "discard_order_probe", record)
    session = _one_battlefield({"a": 4}, {"d": 2}, defender_provinces=2)
    table = session.game.table
    put_in_play(table, holding("probe", printed_id="discard_order_probe", owner=PlayerId.P1))
    put_in_play(table, holding("marker", owner=PlayerId.P1))
    terrain_at(table, "ground", battlefield=0)
    apply_effect(session.game, DelayedEffect(Discard("marker", PlayerId.P1), END_OF_BATTLE))
    pending = session.game.pending
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))

    _pass_out_the_segments(session)

    assert discarded == ["ground", "marker"]


def test_a_question_asked_during_resolution_is_answered_before_the_battle_announces_itself():
    # Ashura's trait asks for a card to destroy as resolution destroys him. The outcome and the
    # announcement wait for the answer, so they see everything the resolution did.
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    province_card(state, "def-prov1", seat=PlayerId.P2, index=1)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    put_in_play(state, personality("ashura", owner=PlayerId.P1, printed_id="ashura", force=1))
    put_in_play(state, personality("guard", owner=PlayerId.P2, force=5))
    session = _to_battle(EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE))
    session.act(PlayerId.P1, DeclareAttack())
    session.submit(PlayerId.P1, DecisionResponse((assignment_token("ashura", 0),)))
    session.submit(PlayerId.P2, DecisionResponse((assignment_token("guard", 0),)))
    session.submit(PlayerId.P1, DecisionResponse(("0",)))
    while session.game.round.kind is RoundKind.BATTLE_SEGMENT:
        session.act(session.game.round.priority, Pass())
    assert isinstance(session.game.pending, ChooseCards)
    assert _battles_resolved(session) == []

    session.submit(PlayerId.P1, DecisionResponse(("guard",)))

    [resolved] = _battles_resolved(session)
    assert resolved.destroyed == ("ashura",)
    assert resolved.destroyed_controllers == frozenset({PlayerId.P1})


def test_a_tie_announces_both_armies_before_either_is_destroyed(reacting):
    session = _one_battlefield({"a": 4}, {"d": 4})
    honor = {seat: session.game.table.seats[seat].honor for seat in PlayerId}

    def _gain_while_the_enemy_stands(ctx):
        enemy = "d" if ctx.card.id == "a" else "a"
        mine = ctx.event.card_id == ctx.card.id
        return [GainHonor(ctx.card.owner, 1)] if mine and _in_play(session, enemy) else []

    reacting(Destroying, "a", _gain_while_the_enemy_stands)
    reacting(Destroying, "d", _gain_while_the_enemy_stands)
    session.submit(PlayerId.P1, DecisionResponse(("0",)))
    while session.game.round.kind is RoundKind.BATTLE_SEGMENT:
        session.act(session.game.round.priority, Pass())

    pending = session.game.pending
    assert isinstance(pending, ChooseNextTrigger) and set(pending.candidates) == {"a", "d"}
    session.submit(PlayerId.P1, DecisionResponse(("a",)))
    session.submit(PlayerId.P1, DecisionResponse(("d",)))

    assert not _in_play(session, "a") and not _in_play(session, "d")
    # Each side's trait saw the enemy still standing, then gained 2 for the card it destroyed.
    assert {seat: session.game.table.seats[seat].honor - honor[seat] for seat in PlayerId} == {
        PlayerId.P1: 3,
        PlayerId.P2: 3,
    }


def test_a_winner_dishonored_while_the_enemy_army_is_destroyed_is_rehonored_instead(reacting):
    # CR, Rehonoring 0.3 substitutes at the gain, after the destruction, so a dishonor a trait
    # resolved before the loser died still counts.
    session = _one_battlefield({"winner": 4}, {"loser": 1})
    honor = session.game.table.seats[PlayerId.P1].honor
    reacting(
        Destroying,
        "loser",
        lambda ctx: [Dishonor("winner", PlayerId.P2)] if ctx.event.card_id == ctx.card.id else [],
    )

    _fight_one_battle(session)

    assert not session.game.table.cards_by_id["winner"].dishonorable
    assert session.game.table.seats[PlayerId.P1].honor == honor


def test_a_province_destroyed_before_resolution_is_not_credited_to_it():
    session = _one_battlefield({"a": 9}, {"d": 2}, defender_provinces=2)
    pending = session.game.pending
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
    resolve_effects(session.game, [DestroyProvince(PlayerId.P2, _province(PlayerId.P2, 0))])

    _pass_out_the_segments(session)

    [resolved] = _battles_resolved(session)
    assert not resolved.province_destroyed
    assert resolved.destroyed == ("d",)


def test_a_battle_cannot_be_created_during_an_attack():
    session = _one_battlefield({"a": 3}, {"d": 2})

    with pytest.raises(ValueError, match="already in progress"):
        resolution.create_battle(session.game, PlayerId.P1, ("a",), ("d",))


def test_a_named_card_that_left_the_table_is_not_assigned_and_the_battle_still_opens():
    # The creating action resolves as far as it can: a target an Interrupt removed between
    # targeting and resolution is skipped, the way Move skips one, instead of crashing the action.
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    put_in_play(state, personality("d", owner=PlayerId.P2, force=1))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assigned = resolution.create_battle(session.game, PlayerId.P1, ("ghost",), ("d",))

    assert [event.card_id for event in assigned] == ["d"]
    attack = session.game.attack
    assert attack is not None
    assert attack.battlefields[0].ever_present == frozenset({(PlayerId.P2, "d")})


def test_a_created_battle_suspends_the_action_phase_round_and_hands_it_back():
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    put_in_play(state, personality("a", owner=PlayerId.P1, force=3))
    put_in_play(state, personality("d", owner=PlayerId.P2, force=1))
    probe = register(
        state,
        L5RCard.of(
            ActionPrint,
            id="probe",
            name="probe",
            printed_id="probe_created_battle",
            side=Side.FATE,
            owner=PlayerId.P1,
            gold_cost=0,
        ),
    )
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(probe)
    ability = Ability(
        timings=(ActionTiming.LIMITED,),
        cost=no_cost,
        targets=itself,
        effects=lambda game, node, source, target: [
            CreateBattle(attacker=source.owner, attacking=("a",), defending=("d",))
        ],
        hits_every_target=True,
        located_at=(CardLocation.HAND,),
    )
    with probe_ability("probe_created_battle", ability):
        session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
        phase_round = session.game.round

        session.act(PlayerId.P1, PlayStrategy("probe"))

        attack = session.game.attack
        assert attack is not None and attack.current == 0
        assert answered_action(session.game).did(ActionResolved)
        assert session.game.resolving == []
        assert session.game.round.kind is RoundKind.BATTLE_SEGMENT
        assert session.game.round_stack == [phase_round]

        for _ in range(20):
            if session.game.attack is None:
                break
            session.act(session.game.round.priority, Pass())

        assert session.game.attack is None
        assert session.game.round.kind is RoundKind.PHASE
        assert session.game.round_stack == []
        assert session.game.round.priority is PlayerId.P2
        assert session.game.phase is Phase.ACTION


def test_the_response_step_to_the_creating_action_opens_before_the_battle():
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    put_in_play(state, personality("a", owner=PlayerId.P1, force=3))
    put_in_play(state, personality("d", owner=PlayerId.P2, force=1))
    put_in_play(state, holding("answerer", printed_id="response_probe", owner=PlayerId.P1))
    probe = register(
        state,
        L5RCard.of(
            ActionPrint,
            id="probe",
            name="probe",
            printed_id="probe_created_battle",
            side=Side.FATE,
            owner=PlayerId.P1,
            gold_cost=0,
        ),
    )
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(probe)
    ability = Ability(
        timings=(ActionTiming.LIMITED,),
        cost=no_cost,
        targets=itself,
        effects=lambda game, node, source, target: [
            CreateBattle(attacker=source.owner, attacking=("a",), defending=("d",))
        ],
        hits_every_target=True,
        located_at=(CardLocation.HAND,),
    )
    answers_any_action = Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=itself,
        effects=lambda game, node, source, target: [],
        hits_every_target=True,
    )
    with (
        probe_ability("probe_created_battle", ability),
        probe_ability("response_probe", answers_any_action),
    ):
        session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

        session.act(PlayerId.P1, PlayStrategy("probe"))

        assert session.game.round.kind is RoundKind.RESPONSE
        attack = session.game.attack
        assert attack is not None and attack.battle_segment is None

        for _ in range(4):
            if session.game.attack.battle_segment is not None:
                break
            session.act(session.game.round.priority, Pass())

        assert session.game.attack.battle_segment is BattleSegment.ENGAGE


def _as_raid(session: EngineSession) -> None:
    """Rewrite the declared attack as a Raid Attack at a battlefield at no Province."""
    attack = session.game.attack
    assert attack is not None
    attack.kind = AttackKind.RAID
    attack.amend(0, province=None)


def test_a_raid_battles_resolution_destroys_nothing_when_the_attacker_wins():
    session = _one_battlefield({"a": 9}, {"d": 2})
    _as_raid(session)
    before = session.game.table.seats[PlayerId.P1].honor

    _fight_one_battle(session)

    assert _in_play(session, "d") and _in_play(session, "a")
    assert session.game.table.seats[PlayerId.P1].honor == before


def test_a_losing_raid_attacker_is_destroyed_and_pays_the_defender_nothing():
    session = _one_battlefield({"a": 2}, {"d": 9})
    _as_raid(session)
    before = session.game.table.seats[PlayerId.P2].honor

    _fight_one_battle(session)

    assert not _in_play(session, "a")
    assert _in_play(session, "d")
    assert session.game.table.seats[PlayerId.P2].honor == before


def test_a_tied_raid_battle_destroys_only_the_attacking_army():
    session = _one_battlefield({"a": 4}, {"d": 4})
    _as_raid(session)

    _fight_one_battle(session)

    assert not _in_play(session, "a")
    assert _in_play(session, "d")


def test_a_raid_attack_runs_maneuvers_then_its_battle_then_ceases_to_exist():
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    put_in_play(state, personality("a", owner=PlayerId.P1, force=3))
    put_in_play(state, personality("d", owner=PlayerId.P2, force=1))
    probe = register(
        state,
        L5RCard.of(
            ActionPrint,
            id="probe",
            name="probe",
            printed_id="probe_raid",
            side=Side.FATE,
            owner=PlayerId.P1,
            gold_cost=0,
        ),
    )
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(probe)
    ability = Ability(
        timings=(ActionTiming.LIMITED,),
        cost=no_cost,
        targets=itself,
        effects=lambda game, node, source, target: [CreateRaidAttack(source.owner)],
        hits_every_target=True,
        located_at=(CardLocation.HAND,),
    )
    with probe_ability("probe_raid", ability):
        session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

        session.act(PlayerId.P1, PlayStrategy("probe"))

        attack = session.game.attack
        assert attack is not None and attack.kind is AttackKind.RAID
        assert attack.segment is Segment.MANEUVERS
        asked = session.game.pending
        assert isinstance(asked, AssignUnits) and asked.seat is PlayerId.P1
        session.submit(PlayerId.P1, DecisionResponse((assignment_token("a", 0),)))
        session.submit(PlayerId.P2, DecisionResponse())
        choice = session.game.pending
        assert isinstance(choice, ChooseBattlefield)
        session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
        _pass_out_the_segments(session)

        assert _in_play(session, "d")
        raider = session.game.table.cards_by_id["a"]
        assert raider.bowed
        assert location_of(session.game.table, raider).is_home
        assert session.game.attack is None
        assert session.game.round.priority is PlayerId.P2
        assert session.game.phase is Phase.ACTION


def test_a_personality_only_exemption_leaves_his_attachments_to_bow():
    # "Does not bow your Naval Personalities" names the Personalities alone: his Followers, Items
    # and Spells still bow, where "does not bow your units" spares everything he leads.
    session = _one_battlefield({"sailor": 5}, {"d": 1})
    attached(
        session.game,
        attachment("oar", attachment_type=AttachmentType.FOLLOWER),
        "sailor",
    )
    pending = session.game.pending
    assert isinstance(pending, ChooseBattlefield)
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
    resolve_effects(session.game, [ExemptFromResolutionBow(PlayerId.P1, 0, whole_unit=False)])

    _pass_out_the_segments(session)

    assert not session.game.table.cards_by_id["sailor"].bowed
    assert session.game.table.cards_by_id["oar"].bowed


def test_the_resolution_bow_exemption_can_be_scoped_to_a_keyword():
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    put_in_play(state, stronghold(PlayerId.P2))
    put_in_play(state, personality("sailor", force=5, keywords=(keywords.NAVAL,)))
    put_in_play(state, personality("soldier", force=5))
    put_in_play(state, personality("d", owner=PlayerId.P2, force=1))
    session = _to_battle(EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE))
    session.act(PlayerId.P1, DeclareAttack())
    session.submit(
        PlayerId.P1,
        DecisionResponse((assignment_token("sailor", 0), assignment_token("soldier", 0))),
    )
    session.submit(PlayerId.P2, DecisionResponse((assignment_token("d", 0),)))
    pending = session.game.pending
    assert isinstance(pending, ChooseBattlefield)
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
    resolve_effects(session.game, [ExemptFromResolutionBow(PlayerId.P1, 0, keyword=keywords.NAVAL)])

    _pass_out_the_segments(session)

    assert not session.game.table.cards_by_id["sailor"].bowed
    assert session.game.table.cards_by_id["soldier"].bowed


def test_the_resolution_bow_exemption_spares_a_personality_its_seat_controls():
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    put_in_play(state, stronghold(PlayerId.P2))
    borrowed = put_in_play(state, personality("borrowed", owner=PlayerId.P2, force=5))
    ops.set_controller(state, borrowed, PlayerId.P1)
    put_in_play(state, personality("d", owner=PlayerId.P2, force=1))
    session = _to_battle(EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE))
    session.act(PlayerId.P1, DeclareAttack())
    session.submit(PlayerId.P1, DecisionResponse((assignment_token("borrowed", 0),)))
    session.submit(PlayerId.P2, DecisionResponse((assignment_token("d", 0),)))
    pending = session.game.pending
    assert isinstance(pending, ChooseBattlefield)
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
    resolve_effects(session.game, [ExemptFromResolutionBow(PlayerId.P1, 0)])

    _pass_out_the_segments(session)

    assert not session.game.table.cards_by_id["borrowed"].bowed


def _engage_with_raider(*, raid: bool) -> EngineSession:
    """A battle in its Engage Segment with "raider", whose printed ability is the probe's, at the
    battlefield. A Raid battle when asked, by rewriting the declared attack."""
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    put_in_play(state, personality("raider", printed_id="probe_raid_ability", force=3))
    put_in_play(state, personality("d", owner=PlayerId.P2, force=1))
    session = _to_battle(EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE))
    session.act(PlayerId.P1, DeclareAttack())
    session.submit(PlayerId.P1, DecisionResponse((assignment_token("raider", 0),)))
    session.submit(PlayerId.P2, DecisionResponse((assignment_token("d", 0),)))
    if raid:
        _as_raid(session)
    pending = session.game.pending
    assert isinstance(pending, ChooseBattlefield)
    session.submit(pending.seat, DecisionResponse((pending.candidates[0],)))
    session.act(PlayerId.P2, Pass())
    return session


def test_a_raid_ability_is_offered_only_during_a_raid_battle():
    # "A Raid ability may only be used during a Raid Battle" (ShE datasheet).
    ability = Ability(
        timings=(ActionTiming.ENGAGE,),
        keywords=frozenset({keywords.RAID}),
        cost=no_cost,
        targets=itself,
        effects=lambda game, node, source, target: [],
        hits_every_target=True,
    )
    with probe_ability("probe_raid_ability", ability):
        declared = _engage_with_raider(raid=False)
        raiding = _engage_with_raider(raid=True)

        assert ActivateAbility("raider") not in declared.legal_actions(PlayerId.P1)
        assert ActivateAbility("raider") in raiding.legal_actions(PlayerId.P1)
