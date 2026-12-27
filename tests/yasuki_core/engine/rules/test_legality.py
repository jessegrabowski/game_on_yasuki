import dataclasses
import pytest

from yasuki_core.engine.rules.rulebook.recruit import RECRUIT, RECRUIT_AND_PROCLAIM
from yasuki_core import ruleset
from yasuki_core.engine import ops
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import Location, TableState, ZoneKey, ZoneRole
from yasuki_core.game_pieces.constants import CYCLE_PROXY_ID, LEGACY_PROXY_ID, Side
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import (
    FatePrint,
    HoldingPrint,
    PersonalityPrint,
    StrongholdPrint,
)
from yasuki_core.engine.rules.vocabulary.actions import (
    ActionTiming,
    ActivateAbility,
    Pass,
)
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.vocabulary.decisions import (
    DecisionResponse,
)
from yasuki_core.engine.rules import legality
from yasuki_core.engine.rules.battle import resolution
from yasuki_core.engine.rules.battle.presence import place_unit
from yasuki_core.engine.rules.turn.structure import (
    ADDITIONAL_ACTION_SPENT,
    RESPONSE_TIMINGS,
    ActionRound,
    RoundKind,
)
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, SeatAbilityGrant
from yasuki_core.engine.session import EngineSession

from tests.yasuki_core.engine.builders import (
    end_turn,
    attachment,
    end_phase,
    holding,
    personality,
    put_in_play,
    register,
    two_seat_game,
)


from tests.yasuki_core.engine.rules.conftest import probe_ability
import numpy as np

from dataclasses import replace

from yasuki_core.engine.rules.abilities.costs import declared_amount, no_cost
from yasuki_core.engine.rules.abilities.model import Ability, CardLocation, itself
from yasuki_core.engine.rules.abilities.registry import (
    GRANTED_ABILITIES,
    granted_ability,
    printed_abilities,
    _ABILITIES,
    ability_for,
    register_ability,
)
from yasuki_core.engine.rules.vocabulary.actions import (
    BattleDesignator,
)
from yasuki_core.engine.rules.effects import AdjustCounter, DeclareAmount, GrantAdditionalUse
from yasuki_core.engine.rules.triggers import begin_action, resolve_effects
from yasuki_core.engine.replay.game_log import replay
from yasuki_core.engine.rules.legality import activatable, has_absent_ability, playable
from yasuki_core.game_pieces.constants import AttachmentType
from yasuki_core.game_pieces.counters import WEALTH

from tests.yasuki_core.engine.builders import (
    attached,
    province_card,
)
from yasuki_core.engine.rules.board.queries import rulebook_proxy
from yasuki_core.engine.rules.rulebook.cycle import CYCLE
from yasuki_core.engine.rules.rulebook.legacy import LEGACY
from yasuki_core.engine.rules.rulebook.dynasty_discard import DYNASTY_DISCARD, is_dynasty_discard
from yasuki_core.bots.agents import make_agent
from yasuki_core.bots.policies import make_policy
from yasuki_core.engine.driver import Controls, run_game
from yasuki_core.game_setup import build_state_from_deck
from yasuki_core.engine.rules.gold.producers import gold_reach, reachable_gold

DECK = "src/yasuki_gui/assets/decks/spider_oni_control.yaml"


def _board():
    """P1 with three gold producers and two face-up Province Holdings: enough that the Dynasty
    phase offers several Recruits and a Discard for each, so narrowing to one card is observable."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("sh", printed_id="plain_stronghold", gold_production=5))
    put_in_play(
        state, holding("millet", printed_id="millet_farm", keywords=("Farm",), gold_production=1)
    )
    put_in_play(
        state, holding("farm", printed_id="plain_farm", keywords=("Farm",), gold_production=2)
    )
    province_card(state, "cheap", printed_id="plain_holding", gold_cost=1, index=0)
    province_card(state, "dear", printed_id="other_holding", gold_cost=3, index=1)
    return EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _dynasty(session):
    end_phase(session)
    end_phase(session)
    return session


# Well-formed actions naming a card no board holds. Never legal anywhere.
UNKNOWN_CARD = (
    ActivateAbility("nonexistent", RECRUIT),
    ActivateAbility("nonexistent"),
    ActivateAbility("nonexistent", DYNASTY_DISCARD),
)

# Plus one that names a real card in a mode it does not offer. Tied to _board's ids, so it only
# means anything against that fixture.
NEVER_LEGAL = (
    *UNKNOWN_CARD,
    ActivateAbility("cheap", RECRUIT_AND_PROCLAIM),
)  # a Holding cannot be Proclaimed


@pytest.mark.parametrize(
    "open_phase", [_board, lambda: _dynasty(_board())], ids=["action", "dynasty"]
)
def test_is_legal_accepts_exactly_what_the_enumeration_offers(open_phase):
    # is_legal and legal_actions answer the same question by different routes, so the failure worth
    # guarding is drift between them.
    session = open_phase()
    offered = legality.legal_actions(session.game, PlayerId.P1)

    assert offered, "fixture should offer something in this phase"
    for action in offered:
        assert legality.is_legal(session.game, PlayerId.P1, action), action
    for action in NEVER_LEGAL:
        assert not legality.is_legal(session.game, PlayerId.P1, action), action


def test_an_action_with_no_legality_rule_raises():
    # Action is a closed union and every member is handled, so this is only reachable by adding one
    # without a rule here (which would otherwise read as a rules bug rather than a missing case).
    game = _board().game

    with pytest.raises(ValueError, match="no legality rule"):
        legality.is_legal(game, PlayerId.P1, object())


def test_is_legal_rejects_an_action_belonging_to_another_phase():
    action_phase = _board()
    dynasty = _dynasty(_board())

    assert not legality.is_legal(action_phase.game, PlayerId.P1, ActivateAbility("cheap", RECRUIT))
    assert not legality.is_legal(
        action_phase.game, PlayerId.P1, ActivateAbility("cheap", DYNASTY_DISCARD)
    )
    assert legality.is_legal(dynasty.game, PlayerId.P1, ActivateAbility("cheap", RECRUIT))
    cycle = ActivateAbility(rulebook_proxy(dynasty.game, PlayerId.P1, CYCLE_PROXY_ID).id, CYCLE)
    assert not legality.is_legal(dynasty.game, PlayerId.P1, cycle)


def test_is_legal_rejects_every_action_from_the_seat_that_is_not_active():
    session = _dynasty(_board())

    assert not legality.is_legal(session.game, PlayerId.P2, Pass())
    assert not legality.is_legal(session.game, PlayerId.P2, ActivateAbility("cheap", RECRUIT))


def test_is_legal_rejects_every_action_while_a_decision_is_pending():
    session = _board()
    session.act(PlayerId.P1, ActivateAbility("millet"))

    assert session.game.awaiting_decision
    assert not legality.is_legal(session.game, PlayerId.P1, Pass())


@pytest.mark.db
def test_is_legal_and_the_enumeration_agree_across_a_driven_game():
    # The fixtures above are hand-built and shallow. This walks real boards (refills, bowed
    # producers, spent gold, a used Legacy) and checks the two never diverge on any of them.
    table, first = build_state_from_deck(
        DECK, ruleset=ruleset.SHATTERED_EMPIRE, rng=np.random.default_rng(11)
    )
    session = EngineSession.start(table, first, seed=11, ruleset=ruleset.SHATTERED_EMPIRE)
    controls = {seat: Controls(make_policy("economic"), make_agent("paying")) for seat in PlayerId}

    checked = 0
    for _ in run_game(session, controls, turn_limit=8):
        for seat in PlayerId:
            offered = legality.legal_actions(session.game, seat)
            for action in offered:
                assert legality.is_legal(session.game, seat, action), (seat, action)
            cycle = ActivateAbility(rulebook_proxy(session.game, seat, CYCLE_PROXY_ID).id, CYCLE)
            legacy = ActivateAbility(rulebook_proxy(session.game, seat, LEGACY_PROXY_ID).id, LEGACY)
            for action in (*UNKNOWN_CARD, legacy, cycle):
                if action not in offered:
                    assert not legality.is_legal(session.game, seat, action), (seat, action)
            checked += len(offered)

    assert checked > 100, f"only {checked} actions checked. The walk is not exercising much"


def test_gold_reach_holds_a_target_independent_producer_in_its_fixed_part():
    session = _board()
    game = session.game

    reach = gold_reach(game, PlayerId.P1)

    assert reach.variable == ()
    assert reach.fixed == 5 + 1 + 2


def test_gold_reach_counts_a_bow_time_boost_the_seat_could_opt_into():
    # Outlying Farms yields 2 more if the seat destroys it as it bows. That is optional, so it does
    # not change what the producer makes, but it does change what the seat can reach: what decides
    # whether a Recruit is offered at all. `maximum_gold_production` is where that lives.
    state = TableState.empty_two_seat()
    put_in_play(state, holding("outlying", printed_id="outlying_farms", gold_production=3))
    game = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE).game

    reach = gold_reach(game, PlayerId.P1)

    assert reach.variable == ()
    assert reach.fixed == 3 + 2


def test_gold_reach_leaves_a_producer_that_reads_its_target_variable():
    # Jade Works yields +2 when paying for a Jade card, so its yield cannot be settled until the
    # purchase is known: the whole reason for the split.
    state = TableState.empty_two_seat()
    put_in_play(state, holding("jade", printed_id="jade_works", gold_production=2))
    put_in_play(state, holding("farm", printed_id="plain_farm", gold_production=3))
    province_card(state, "jadecard", printed_id="plain_holding", keywords=("Jade",), gold_cost=1)
    province_card(state, "plain", printed_id="other_holding", gold_cost=1, index=1)
    game = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE).game

    reach = gold_reach(game, PlayerId.P1)

    assert reach.fixed == 3
    assert [card.id for card in reach.variable] == ["jade"]
    assert reachable_gold(game, PlayerId.P1, game.table.cards_by_id["jadecard"]) == 3 + 4
    assert reachable_gold(game, PlayerId.P1, game.table.cards_by_id["plain"]) == 3 + 2


@pytest.mark.parametrize("card_id", ["cheap", "dear"])
def test_reachable_gold_ignores_the_target_when_no_producer_reads_it(card_id):
    # reachable_gold is public and used outside legality, so the split has to stay invisible through
    # it. With nothing in the variable half, every candidate must reach the same total.
    game = _dynasty(_board()).game
    card = game.table.cards_by_id[card_id]

    assert reachable_gold(game, PlayerId.P1, card) == 5 + 1 + 2


def test_a_recruit_reachable_only_by_a_self_grant_is_still_offered():
    """The sentinel for the whole projection. A card that can raise its own yield makes purchases
    legal that its printed production cannot reach, and withholding one is silent: the action simply
    is not in the list, the board gives no reason, and a policy never sees it."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("outlying", printed_id="outlying_farms", gold_production=2))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    province_card(session.game, "target", seat=PlayerId.P1, gold_cost=4)
    end_phase(session)
    end_phase(session)

    # Printed 2 against a cost of 4; only the grant reaches it.
    assert ActivateAbility("target", RECRUIT) in session.legal_actions(PlayerId.P1)


# An ability that acts from a Province rather than from play: the shape every Event needs. It
# targets its own source, so the test needs nothing else there.
register_ability(
    "test_acts_from_province",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="test",
        cost=lambda game, node, source: [],
        targets=lambda game, node, card: [card.id],
        effects=lambda game, node, source, target: [AdjustCounter(target.id, WEALTH, 1)],
        located_at=(CardLocation.PROVINCE,),
    ),
)


# The same ability twice, differing only in where it acts from. A Strategy is played out of hand,
# which is a location nothing acted from before.
register_ability(
    "test_acts_from_hand",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="test",
        cost=lambda game, node, source: [],
        targets=lambda game, node, card: [card.id],
        effects=lambda game, node, source, target: [AdjustCounter(target.id, WEALTH, 1)],
        located_at=(CardLocation.HAND,),
    ),
)

register_ability(
    "test_acts_from_play",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="test",
        cost=lambda game, node, source: [],
        targets=lambda game, node, card: [card.id],
        effects=lambda game, node, source, target: [AdjustCounter(target.id, WEALTH, 1)],
    ),
)


register_ability(
    "test_repeats_in_play",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="test",
        cost=lambda game, node, source: [],
        targets=lambda game, node, card: [card.id],
        effects=lambda game, node, source, target: [AdjustCounter(target.id, WEALTH, 1)],
        repeatable=True,
    ),
)


for _key in ("first", "second"):
    register_ability(
        "test_two_keyed_abilities",
        Ability(
            timings=(ActionTiming.OPEN,),
            label=_key,
            cost=lambda game, node, source: [],
            targets=lambda game, node, card: [card.id],
            effects=lambda game, node, source, target: [AdjustCounter(target.id, WEALTH, 1)],
            key=_key,
        ),
    )


def _in_hand(state: TableState, card_id: str, printed_id: str):
    """Put a Fate card in P1's hand, which is where a Strategy waits to be played."""
    card = register(
        state,
        L5RCard.of(
            FatePrint,
            id=card_id,
            name=card_id,
            printed_id=card_id if printed_id is None else printed_id,
            side=Side.FATE,
            owner=PlayerId.P1,
        ),
    )
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(card)
    return card


def test_an_ability_that_acts_from_the_hand_is_found_there():
    state = TableState.empty_two_seat()
    card = _in_hand(state, "strategy", "test_acts_from_hand")
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    open_timing = frozenset({ActionTiming.OPEN})

    found = playable(session.game, PlayerId.P1, open_timing)

    assert [(held.id, offered.label) for held, offered in found] == [
        (card.id, ability_for(session.game, card).label)
    ]


def test_an_ability_that_acts_from_play_is_not_found_in_the_hand():
    """`located_at` defaults to the battlefield. This keeps the hand from leaking into
    every ability that already works."""
    state = TableState.empty_two_seat()
    _in_hand(state, "not_yet", "test_acts_from_play")
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    open_timing = frozenset({ActionTiming.OPEN})

    assert playable(session.game, PlayerId.P1, open_timing) == []


def test_a_card_in_hand_is_never_activated_in_play():
    """A card in hand is played, not activated, so it must not reach `ActivateAbility`. It pays a
    Gold Cost and goes to the discard, neither of which that action does."""
    state = TableState.empty_two_seat()
    card = _in_hand(state, "strategy", "test_acts_from_hand")
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility(card.id) not in session.legal_actions(PlayerId.P1)


def test_an_ability_that_acts_from_a_province_is_offered_there():
    state = TableState.empty_two_seat()
    card = province_card(state, "event", printed_id="test_acts_from_province")
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility(card.id) in session.legal_actions(PlayerId.P1)


def test_an_ability_that_acts_from_a_province_is_not_offered_face_down():
    """Face-down the card has not been revealed, so it is not offering anything yet. Setup reveals
    what starts in a Province, so this is the state a refill leaves behind mid-game."""
    state = TableState.empty_two_seat()
    province_card(state, "event", printed_id="test_acts_from_province")
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.game.table.cards_by_id["event"].turn_face_down()

    assert ActivateAbility("event") not in session.legal_actions(PlayerId.P1)


def test_an_ability_that_acts_from_a_province_is_not_offered_in_play():
    """The scope says where the card acts from, so it excludes as well as it includes."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("event", printed_id="test_acts_from_province"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("event") not in session.legal_actions(PlayerId.P1)


def test_a_province_ability_is_not_offered_for_another_seats_card():
    """Asked from the seat holding priority, so it fails if the scan stops filtering by owner.
    Asking P2 instead would pass on P2 having no actions at all."""
    state = TableState.empty_two_seat()
    province_card(state, "event", printed_id="test_acts_from_province", seat=PlayerId.P2)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("event") not in session.legal_actions(PlayerId.P1)


def test_an_ability_in_play_is_not_offered_from_a_province():
    """The default scope is the battlefield, so a Holding sitting face-up in a Province offers
    nothing. This keeps every existing registration behaving as it did."""
    state = TableState.empty_two_seat()
    card = province_card(
        state, "millet", printed_id="millet_farm", keywords=("Farm",), gold_production=1
    )
    put_in_play(state, holding("farm", printed_id="plain_farm", keywords=("Farm",)))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility(card.id) not in session.legal_actions(PlayerId.P1)


# A card that acts from either place. The scope is a tuple so an ability can name more than one, and
# nothing else pins that.
register_ability(
    "test_acts_from_either",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="test",
        cost=lambda game, node, source: [],
        targets=lambda game, node, card: [card.id],
        effects=lambda game, node, source, target: [AdjustCounter(target.id, WEALTH, 1)],
        located_at=(CardLocation.BATTLEFIELD, CardLocation.PROVINCE),
    ),
)


@pytest.mark.parametrize("in_play", [True, False])
def test_an_ability_may_act_from_more_than_one_place(in_play):
    state = TableState.empty_two_seat()
    if in_play:
        put_in_play(state, holding("event", printed_id="test_acts_from_either"))
    else:
        province_card(state, "event", printed_id="test_acts_from_either")
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("event") in session.legal_actions(PlayerId.P1)


# A synthetic card printing two abilities under the same designator, which is what Yoritomo Tatsuki
# and Incendiary Archers do: both of each card's abilities are Battle, so nothing but a key tells
# them apart.
for _key, _amount in (("small", 1), ("large", 3)):
    register_ability(
        "test_two_abilities",
        Ability(
            timings=(ActionTiming.OPEN,),
            label=f"Open: Add {_amount} wealth",
            cost=lambda game, node, source: [],
            targets=lambda game, node, card: [
                held.id for held in game.table.battlefield.cards if held is not card
            ],
            effects=(
                lambda amount: lambda game, node, source, target: [
                    AdjustCounter(target.id, WEALTH, amount)
                ]
            )(_amount),
            key=_key,
        ),
    )


def _two_ability_game():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("src", printed_id="test_two_abilities"))
    put_in_play(state, holding("tgt", printed_id="plain_farm", gold_production=2))
    return EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_both_of_a_cards_abilities_are_offered():
    """The designator cannot disambiguate (both abilities are Open), so the key is what makes them
    two separate actions rather than one offered twice."""
    session = _two_ability_game()

    offered = [
        action
        for action in session.legal_actions(PlayerId.P1)
        if isinstance(action, ActivateAbility) and action.card_id == "src"
    ]

    assert offered == [ActivateAbility("src", "small"), ActivateAbility("src", "large")]


@pytest.mark.parametrize(("key", "wealth"), [("small", 1), ("large", 3)])
def test_the_ability_named_by_the_action_is_the_one_that_resolves(key, wealth):
    """The whole point of threading the key: the ability announced has to be the ability that
    lands, across the target decision that suspends it."""
    session = _two_ability_game()

    session.act(PlayerId.P1, ActivateAbility("src", key))
    session.submit(PlayerId.P1, DecisionResponse(("tgt",)))

    assert session.game.table.cards_by_id["tgt"].counters == {"wealth": wealth}


def test_a_keyed_activation_replays():
    """``log.Act`` holds the action itself, so a tape carrying a key must replay to the same
    board: the guarantee that keeps every pre-existing tape valid too."""
    session = _two_ability_game()

    session.act(PlayerId.P1, ActivateAbility("src", "large"))
    session.submit(PlayerId.P1, DecisionResponse(("tgt",)))

    assert replay(session.log) == session.game


def test_a_round_offers_only_the_abilities_its_designator_permits():
    """The designator filter is per ability, not per card. A card printing one Open and one Dynasty
    ability is offered once in an Open round. A check hoisted back up to the card would offer both
    or neither."""
    register_ability(
        "test_split_designators",
        replace(
            _ABILITIES["test_two_abilities"][0], timings=(ActionTiming.DYNASTY,), key="dynasty"
        ),
    )
    register_ability(
        "test_split_designators",
        replace(_ABILITIES["test_two_abilities"][1], timings=(ActionTiming.OPEN,), key="open"),
    )

    try:
        state = TableState.empty_two_seat()
        put_in_play(state, holding("src", printed_id="test_split_designators"))
        put_in_play(state, holding("tgt", printed_id="plain_farm", gold_production=2))
        session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

        offered = [
            action
            for action in session.legal_actions(PlayerId.P1)
            if isinstance(action, ActivateAbility) and action.card_id == "src"
        ]

        assert offered == [ActivateAbility("src", "open")]
    finally:
        _ABILITIES.pop("test_split_designators", None)


def test_an_action_naming_a_key_the_card_does_not_print_is_not_legal():
    """Good Faith is enforced by ``legal_actions``, so a hand-built action carrying an unknown key
    must not be accepted as though it named the card's only ability."""
    session = _two_ability_game()

    assert ActivateAbility("src", "enormous") not in session.legal_actions(PlayerId.P1)


def test_a_spell_on_a_shugenja_may_be_cast():
    state = TableState.empty_two_seat()
    caster = put_in_play(state, personality("caster", keywords=("Shugenja",)))
    attached(
        state,
        attachment("spell", attachment_type=AttachmentType.SPELL, printed_id="test_acts_from_play"),
        caster.id,
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    offered = activatable(session.game, PlayerId.P1, frozenset({ActionTiming.OPEN}))

    assert [card.id for card, _ in offered] == ["spell"]


def test_a_spell_is_not_cast_from_a_personality_who_is_no_shugenja():
    """ "Their abilities can only be used ('cast') if attached to a Shugenja" (CR, Spell). Attaching
    is checked when the Spell lands. This is the same rule read again at the moment of casting,
    which is what a Personality who stops being a Shugenja needs."""
    state = TableState.empty_two_seat()
    bushi = put_in_play(state, personality("bushi", keywords=("Bushi",)))
    attached(
        state,
        attachment("spell", attachment_type=AttachmentType.SPELL, printed_id="test_acts_from_play"),
        bushi.id,
    )
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert activatable(session.game, PlayerId.P1, frozenset({ActionTiming.OPEN})) == []


# A pair of probes differing only in Tireless, so the bowed rule and its one exception can be told
# apart on otherwise identical cards.
for _probe, _tireless in (("test_bows_to_act", False), ("test_acts_while_bowed", True)):
    register_ability(
        _probe,
        Ability(
            timings=(ActionTiming.OPEN,),
            label="Open: probe",
            cost=no_cost,
            targets=itself,
            effects=lambda game, node, source, target: [],
            hits_every_target=True,
            tireless=_tireless,
        ),
    )


def test_a_bowed_card_offers_nothing():
    """ "Abilities on bowed cards may not normally be used" (CR, Using Abilities). The cost is not
    what stops it. This ability costs nothing at all."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("probe", printed_id="test_bows_to_act"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    assert ActivateAbility("probe") in session.legal_actions(PlayerId.P1)

    session.game.table.cards_by_id["probe"].bow()

    assert ActivateAbility("probe") not in session.legal_actions(PlayerId.P1)


def test_a_tireless_ability_survives_its_card_being_bowed():
    """The one exception: "an ability with the Tireless keyword may be used even if the card it is
    on is bowed" (CR, Tireless)."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("probe", printed_id="test_acts_while_bowed"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.game.table.cards_by_id["probe"].bow()

    assert ActivateAbility("probe") in session.legal_actions(PlayerId.P1)


for _probe, _tireless in (("test_absent_probe", False), ("test_absent_tireless_probe", True)):
    register_ability(
        _probe,
        Ability(
            timings=(ActionTiming.OPEN,),
            label="Open: absent probe",
            cost=no_cost,
            targets=itself,
            effects=lambda game, node, source, target: [],
            hits_every_target=True,
            battle_designators=frozenset({BattleDesignator.ABSENT}),
            tireless=_tireless,
        ),
    )


def test_a_bowed_card_earns_its_seat_no_absent_opportunity():
    """Absent decides whether a seat with no presence is offered the opportunity at all. A bowed
    card's ability cannot be used, so it is no reason to open one."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("probe", printed_id="test_absent_probe"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    assert has_absent_ability(session.game, PlayerId.P1)

    session.game.table.cards_by_id["probe"].bow()

    assert not has_absent_ability(session.game, PlayerId.P1)


def test_a_bowed_tireless_card_still_earns_the_absent_opportunity():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("probe", printed_id="test_absent_tireless_probe"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.game.table.cards_by_id["probe"].bow()

    assert has_absent_ability(session.game, PlayerId.P1)


def _game_with_stronghold_clan(clan: str | None) -> GameState:
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        L5RCard.of(
            StrongholdPrint,
            id="P1-SH",
            printed_id="P1-SH",
            name="SH",
            side=Side.STRONGHOLD,
            owner=PlayerId.P1,
            clan=clan,
        ),
    )
    return GameState.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_recruit_cost_adds_the_off_clan_surcharge_only_for_a_different_clan():
    game = _game_with_stronghold_clan("crab")
    same = L5RCard.of(
        HoldingPrint,
        id="h1",
        printed_id="h1",
        name="H",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        gold_cost=4,
        clan="crab",
    )
    other = L5RCard.of(
        HoldingPrint,
        id="h2",
        printed_id="h2",
        name="H",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        gold_cost=4,
        clan="crane",
    )

    assert legality.recruit_cost(game, same) == 4
    assert legality.recruit_cost(game, other) == 4 + ruleset.SHATTERED_EMPIRE.off_clan_surcharge


def test_recruit_cost_charges_no_surcharge_when_clan_alignment_is_unknown():
    game = _game_with_stronghold_clan(None)
    holding = L5RCard.of(
        HoldingPrint,
        id="h",
        printed_id="h",
        name="H",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        gold_cost=4,
        clan="crane",
    )
    assert legality.recruit_cost(game, holding) == 4  # no Stronghold clan to compare against


def _personality(clans: tuple[str, ...], **kwargs) -> L5RCard:
    return L5RCard.of(
        PersonalityPrint,
        id="p",
        printed_id="p",
        name="P",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        gold_cost=5,
        clan=clans[0] if clans else None,
        clans=clans,
        **kwargs,
    )


def test_recruit_cost_reads_every_listed_clan_not_just_the_first():
    # Bayushi Aramoro is printed Ninja and Scorpion; the alignment that matters is second in
    # the list.
    game = _game_with_stronghold_clan("Scorpion")
    aramoro = _personality(("Ninja", "Scorpion"))
    assert legality.recruit_cost(game, aramoro) == 5


def test_recruit_cost_treats_naga_and_akasha_as_one_alignment():
    game = _game_with_stronghold_clan("Naga")
    akasha_personality = _personality(("Akasha",))
    assert legality.recruit_cost(game, akasha_personality) == 5


def test_recruit_cost_charges_no_surcharge_for_an_unaligned_personality():
    game = _game_with_stronghold_clan("Scorpion")
    # A clan name that is not a legal alignment (a minor clan) leaves the card unaligned.
    assert legality.recruit_cost(game, _personality(("Fox",))) == 5
    assert legality.recruit_cost(game, _personality(())) == 5


def test_recruit_cost_surcharges_a_personality_aligned_to_another_clan():
    game = _game_with_stronghold_clan("Scorpion")
    assert (
        legality.recruit_cost(game, _personality(("Crane",)))
        == 5 + ruleset.SHATTERED_EMPIRE.off_clan_surcharge
    )


def test_a_stronghold_printing_several_clans_surcharges_none_of_them():
    """A Stronghold is a card, and a card may print more than one clan (the debug fixture prints all
    ten). Every alignment it carries is one the seat plays, so none of them is off-clan."""
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        L5RCard.of(
            StrongholdPrint,
            id="P1-SH",
            printed_id="P1-SH",
            name="SH",
            side=Side.STRONGHOLD,
            owner=PlayerId.P1,
            clans=("Lion", "Crane"),
        ),
    )
    game = GameState.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert legality.recruit_cost(game, _personality(("Lion",))) == 5
    assert legality.recruit_cost(game, _personality(("Crane",))) == 5
    assert (
        legality.recruit_cost(game, _personality(("Scorpion",)))
        == 5 + ruleset.SHATTERED_EMPIRE.off_clan_surcharge
    )


def test_a_stronghold_with_no_legal_alignment_neither_surcharges_nor_proclaims():
    # A Shadowlands / minor-clan Stronghold has no legal Clan Alignment, so it has nothing to
    # compare against: an aligned Personality costs face value and none can be Proclaimed.
    game = _game_with_stronghold_clan("Shadowlands")
    assert legality.recruit_cost(game, _personality(("Crab",))) == 5
    assert not legality.can_proclaim(game, _personality(("Crab",)))


def test_can_proclaim_accepts_any_shared_alignment_of_a_multi_clan_personality():
    doji = _personality(("Crane", "Mantis"))  # a legal Crane/Mantis Personality
    assert legality.can_proclaim(_game_with_stronghold_clan("Crane"), doji)
    assert legality.can_proclaim(_game_with_stronghold_clan("Mantis"), doji)


def test_can_proclaim_rejects_off_clan_and_unaligned_personalities():
    game = _game_with_stronghold_clan("Scorpion")
    assert not legality.can_proclaim(game, _personality(("Crane",)))  # off-clan
    assert not legality.can_proclaim(game, _personality(("Fox",)))  # unaligned (minor clan only)
    assert not legality.can_proclaim(game, _personality(()))  # unaligned (no clan)


def _discount_game(
    *, clan=None, first_player=PlayerId.P1, in_play=(), arc=ruleset.SHATTERED_EMPIRE
):
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        L5RCard.of(
            StrongholdPrint,
            id="P1-SH",
            printed_id="P1-SH",
            name="SH",
            side=Side.STRONGHOLD,
            owner=PlayerId.P1,
            clan=clan,
        ),
    )
    for card in in_play:
        put_in_play(state, card)
    return GameState.start(state, first_player, ruleset=arc)


def _holding(printed_id: str, gold_cost: int, clan: str | None = None) -> L5RCard:
    return L5RCard.of(
        HoldingPrint,
        id=f"{printed_id}-inst",
        name="H",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        printed_id=f"{printed_id}-inst" if printed_id is None else printed_id,
        gold_cost=gold_cost,
        clan=clan,
    )


def test_colonial_farm_discounts_one_for_a_lion_player():
    farm = _holding("colonial_farm", gold_cost=6)
    assert legality.recruit_cost(_discount_game(clan="Lion"), farm) == 5
    assert legality.recruit_cost(_discount_game(clan="Crab"), farm) == 6  # no discount off-clan


def test_fantastic_gardens_discounts_two_for_a_crane_player():
    gardens = _holding("fantastic_gardens", gold_cost=7)
    imperial = ruleset.IMPERIAL
    assert legality.recruit_cost(_discount_game(clan="Crane", arc=imperial), gardens) == 5
    assert legality.recruit_cost(_discount_game(clan="Lion", arc=imperial), gardens) == 7


def test_moto_traders_discounts_with_another_merchant_caravan_in_play():
    caravan = L5RCard.of(
        HoldingPrint,
        id="mc",
        printed_id="mc",
        name="C",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        keywords=("Merchant Caravan",),
    )
    traders = _holding("moto_traders", gold_cost=5)
    assert legality.recruit_cost(_discount_game(in_play=(caravan,)), traders) == 4
    assert legality.recruit_cost(_discount_game(), traders) == 5


def test_shrine_of_courtesy_discounts_three_when_you_went_second():
    shrine = _holding("shrine_of_courtesy", gold_cost=4)
    assert (
        legality.recruit_cost(_discount_game(first_player=PlayerId.P2), shrine) == 1
    )  # P1 went second
    assert legality.recruit_cost(_discount_game(first_player=PlayerId.P1), shrine) == 4


def test_recruit_discount_floors_the_cost_at_zero():
    cheap = _holding("shrine_of_courtesy", gold_cost=2)  # a -3 discount would go negative
    assert legality.recruit_cost(_discount_game(first_player=PlayerId.P2), cheap) == 0


def test_recruit_discount_stacks_additively_with_the_off_clan_surcharge():
    caravan = L5RCard.of(
        HoldingPrint,
        id="mc",
        printed_id="mc",
        name="C",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        keywords=("Merchant Caravan",),
    )
    game = _discount_game(clan="Crab", in_play=(caravan,))
    traders = _holding(
        "moto_traders", gold_cost=5, clan="Unicorn"
    )  # off-clan from the Crab stronghold
    # Both apply and sum: +2 off-clan surcharge, -1 Merchant Caravan discount.
    assert (
        legality.recruit_cost(game, traders) == 5 + ruleset.SHATTERED_EMPIRE.off_clan_surcharge - 1
    )


def _use(session: EngineSession, card_id: str) -> None:
    """Activate a probe ability on its own card and hand priority back to P1 afterwards."""
    session.act(PlayerId.P1, ActivateAbility(card_id))
    session.submit(PlayerId.P1, DecisionResponse((card_id,)))
    while session.game.round.priority is not PlayerId.P1:
        session.act(session.game.round.priority, Pass())


def test_an_ability_in_play_is_once_per_turn_unless_repeatable():
    # CR, Using Abilities 0.3: each card ability may normally be used once per turn.
    state = TableState.empty_two_seat()
    put_in_play(state, holding("once", printed_id="test_acts_from_play"))
    put_in_play(state, holding("again", printed_id="test_repeats_in_play"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    _use(session, "once")
    _use(session, "again")

    offered = session.legal_actions(PlayerId.P1)
    assert ActivateAbility("once") not in offered
    assert ActivateAbility("again") in offered


def test_a_granted_additional_use_offers_a_used_ability_once_more():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("once", printed_id="test_acts_from_play"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _use(session, "once")

    resolve_effects(
        session.game, [GrantAdditionalUse("granter", "once", Duration.UNTIL_END_OF_TURN)]
    )
    assert ActivateAbility("once") in session.legal_actions(PlayerId.P1)

    _use(session, "once")
    assert ActivateAbility("once") not in session.legal_actions(PlayerId.P1)


def test_a_used_ability_is_offered_again_next_turn():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("once", printed_id="test_acts_from_play"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    _use(session, "once")
    end_turn(session)
    end_turn(session)

    assert session.game.active is PlayerId.P1
    assert ActivateAbility("once") in session.legal_actions(PlayerId.P1)


def test_using_one_keyed_ability_leaves_the_cards_other_one_offered():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("twice", printed_id="test_two_keyed_abilities"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(PlayerId.P1, ActivateAbility("twice", "first"))
    session.submit(PlayerId.P1, DecisionResponse(("twice",)))
    while session.game.round.priority is not PlayerId.P1:
        session.act(session.game.round.priority, Pass())

    offered = session.legal_actions(PlayerId.P1)
    assert ActivateAbility("twice", "first") not in offered
    assert ActivateAbility("twice", "second") in offered


def test_an_arc_without_the_rule_lets_every_ability_repeat():
    arc = dataclasses.replace(ruleset.SHATTERED_EMPIRE, abilities_once_per_turn=False)
    state = TableState.empty_two_seat()
    put_in_play(state, holding("once", printed_id="test_acts_from_play"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=arc)

    _use(session, "once")

    assert ActivateAbility("once") in session.legal_actions(PlayerId.P1)


def _dynasty_discards(session) -> set[str]:
    return {
        action.card_id
        for action in session.legal_actions(PlayerId.P1)
        if is_dynasty_discard(action)
    }


def test_dynasty_discard_is_offered_on_each_face_up_province_card_and_no_face_down_one():
    state = TableState.empty_two_seat()
    province_card(state, "shown", index=0)
    province_card(state, "hidden", index=1)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
    # Turned down after the start, which reveals every Province.
    session.game.table.cards_by_id["hidden"].turn_face_down()

    assert _dynasty_discards(session) == set()

    _dynasty(session)

    assert _dynasty_discards(session) == {"shown"}


def test_dynasty_discard_is_not_rationed_by_the_once_per_turn_rule():
    assert ruleset.SHATTERED_EMPIRE.abilities_once_per_turn
    state = TableState.empty_two_seat()
    province_card(state, "junk")
    session = _dynasty(EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE))
    session.act(PlayerId.P1, ActivateAbility("junk", DYNASTY_DISCARD))
    junk = session.game.table.cards_by_id["junk"]

    ops.move_card(session.game.table, junk, ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0))

    assert _dynasty_discards(session) == {"junk"}


def _battle_with_one_seat_present() -> GameState:
    """A battle at P2's Province with a unit of P1's at it and nothing of P2's, so P2 has no
    presence there."""
    game = two_seat_game()
    province_card(game, "def-prov0", seat=PlayerId.P2, index=0)
    put_in_play(game, personality("raider", owner=PlayerId.P1))
    put_in_play(game, personality("guard", owner=PlayerId.P2))
    resolution.declare_attack(game, PlayerId.P1)
    place_unit(game, game.table.cards_by_id["raider"], Location.at_battlefield(0))
    game.attack.current = 0
    return game


@pytest.mark.parametrize(
    "kind",
    [RoundKind.BATTLE_SEGMENT, RoundKind.INTERRUPT, RoundKind.RESPONSE, RoundKind.DUEL_WINDOW],
)
def test_a_seat_with_no_unit_at_the_battle_is_permitted_nothing_whatever_round_asks(kind):
    """CR, Actions in Battle: the Rule of Presence applies to every action type. A Response and a
    duel window sit over a battle segment without being one, so reading the round's kind to decide
    whether a battle is being fought lets a seat with no presence act in them."""
    game = _battle_with_one_seat_present()
    round = ActionRound(timings=RESPONSE_TIMINGS, priority=PlayerId.P1, kind=kind)

    assert legality.permitted_timings_in(game, round, PlayerId.P2) == frozenset()
    assert legality.permitted_timings_in(game, round, PlayerId.P1)


def test_a_round_between_battles_applies_no_presence_rule():
    """The attack lives on past the battle at one battlefield, and ``current`` is None between
    them, so nobody is held to a battlefield that is not being fought."""
    game = _battle_with_one_seat_present()
    game.attack.current = None
    round = ActionRound(timings=RESPONSE_TIMINGS, priority=PlayerId.P1, kind=RoundKind.RESPONSE)

    assert legality.permitted_timings_in(game, round, PlayerId.P2)


# An ability that acts from the discard pile, which no printed ability does, but a copy a card grants
# may.
register_ability(
    "test_acts_from_discard",
    Ability(
        timings=(ActionTiming.OPEN,),
        label="test",
        cost=lambda game, node, source: [],
        targets=lambda game, node, card: [card.id],
        effects=lambda game, node, source, target: [],
        located_at=(CardLocation.DISCARD,),
    ),
)


def _in_discard(state: TableState, card_id: str, printed_id: str) -> L5RCard:
    card = register(
        state,
        L5RCard.of(
            FatePrint,
            id=card_id,
            name=card_id,
            printed_id=printed_id,
            side=Side.FATE,
            owner=PlayerId.P1,
        ),
    )
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.FATE_DISCARD)].add(card)
    return card


@pytest.mark.parametrize(
    ("printed_id", "offered"), [("test_acts_from_discard", True), ("test_acts_from_play", False)]
)
def test_only_an_ability_that_acts_from_the_discard_pile_is_found_there(printed_id, offered):
    state = TableState.empty_two_seat()
    card = _in_discard(state, "discarded", printed_id)
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert (ActivateAbility(card.id) in session.legal_actions(PlayerId.P1)) is offered


# A printed ability and a copy of it under a key of its own that counts its uses under the printed
# one's, as a card that grants another card's ability does.
for _key, _limit_key in (("printed", None), ("copy", "printed")):
    register_ability(
        "test_shared_limit",
        Ability(
            timings=(ActionTiming.OPEN,),
            label=_key,
            cost=lambda game, node, source: [],
            targets=lambda game, node, card: [card.id],
            effects=lambda game, node, source, target: [],
            key=_key,
            limit_key=_limit_key,
        ),
    )


def test_a_copy_counting_its_uses_under_the_printed_key_spends_the_printed_ability():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("shared", printed_id="test_shared_limit"))
    session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(PlayerId.P1, ActivateAbility("shared", "copy"))

    assert session.game.round.priority is PlayerId.P1
    assert ActivateAbility("shared", "printed") not in session.legal_actions(PlayerId.P1)


def _discard_copy_for_the_named_card(game, card, context):
    if card.id != context[0]:
        return None
    (printed,) = printed_abilities(game, card)
    return dataclasses.replace(printed, key="copy", located_at=(CardLocation.DISCARD,))


def test_a_seat_grant_offers_its_one_card_an_ability_from_the_discard_pile():
    granted_ability("discard_grant_probe")(_discard_copy_for_the_named_card)
    try:
        state = TableState.empty_two_seat()
        put_in_play(state, holding("granter", printed_id="discard_grant_probe"))
        named = _in_discard(state, "named", "test_acts_from_play")
        other = _in_discard(state, "other", "test_acts_from_play")
        session = EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE)
        session.game.ongoing.append(
            SeatAbilityGrant("granter", PlayerId.P1, (named.id,), ADDITIONAL_ACTION_SPENT)
        )

        offered = session.legal_actions(PlayerId.P1)

        assert ActivateAbility(named.id, "copy") in offered
        assert not any(getattr(action, "card_id", None) == other.id for action in offered)
    finally:
        GRANTED_ABILITIES.pop("discard_grant_probe", None)


def _noting_the_node_its_targets_are_handed(timing: ActionTiming, handed: list) -> Ability:
    def targets(game, node, source):
        handed.append(node)
        return [source.id]

    return Ability(
        timings=(timing,),
        cost=no_cost,
        targets=targets,
        effects=lambda game, node, source, target: [],
        hits_every_target=True,
    )


def test_a_response_is_offered_by_targets_handed_a_bare_node_answering_the_action():
    game = two_seat_game()
    source = put_in_play(game, holding("src", printed_id="announced_node_probe"))
    handed = []
    game.action_record = begin_action(game, ActivateAbility("held"), PlayerId.P2)
    resolve_effects(game, [DeclareAmount(8)])
    probe = _noting_the_node_its_targets_are_handed(ActionTiming.RESPONSE, handed)

    with probe_ability("announced_node_probe", probe):
        offered = activatable(game, PlayerId.P1, frozenset({ActionTiming.RESPONSE}))

    assert [card.id for card, _ in offered] == [source.id]
    node = handed[0]
    assert (node.action, node.seat, node.children) == (ActivateAbility(source.id), PlayerId.P1, ())
    assert (node.answers.action, declared_amount(node.answers)) == (ActivateAbility("held"), 8)


def test_an_open_is_offered_by_targets_handed_a_node_answering_nothing():
    game = two_seat_game()
    put_in_play(game, holding("src", printed_id="announced_node_probe"))
    handed = []
    game.action_record = begin_action(game, ActivateAbility("earlier"), PlayerId.P2)
    probe = _noting_the_node_its_targets_are_handed(ActionTiming.OPEN, handed)

    with probe_ability("announced_node_probe", probe):
        activatable(game, PlayerId.P1, frozenset({ActionTiming.OPEN}))

    assert handed[0].answers is None


def test_an_abilitys_cost_is_handed_the_bare_node_its_targets_are():
    game = two_seat_game()
    put_in_play(game, holding("src", printed_id="announced_node_probe"))
    priced, targeted = [], []
    game.action_record = begin_action(game, ActivateAbility("held"), PlayerId.P2)

    def cost(game, node, source):
        priced.append(node)
        return []

    def targets(game, node, source):
        targeted.append(node)
        return [source.id]

    probe = Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=cost,
        targets=targets,
        effects=lambda game, node, source, target: [],
        hits_every_target=True,
    )
    with probe_ability("announced_node_probe", probe):
        activatable(game, PlayerId.P1, frozenset({ActionTiming.RESPONSE}))

    assert priced == targeted
    assert priced[0].answers.action == ActivateAbility("held")
