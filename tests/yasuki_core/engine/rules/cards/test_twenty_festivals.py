from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.replay.game_log import replay
from yasuki_core.engine.rules.gold.self_grants import maximum_gold_production, untaken_self_grant
from yasuki_core.engine.rules.rulebook.recruit import RECRUIT
from yasuki_core.engine.rules.stats.card_values import effective_force
from yasuki_core.engine.rules.triggers import TriggerContext, _TRIGGERS
from yasuki_core.engine.rules.turn.structure import Phase
from yasuki_core.engine.rules.vocabulary.actions import ActivateAbility
from yasuki_core.engine.rules.vocabulary.decisions import DecisionResponse
from yasuki_core.engine.rules.vocabulary.game_events import ProducingGold
from yasuki_core.engine.session import EngineSession
from yasuki_core.game_pieces.constants import AttachmentType

from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    combat_segment,
    dealt_table,
    end_phase,
    flip_stronghold,
    holding,
    personality,
    province_card,
    put_in_play,
)


P1, P2 = PlayerId.P1, PlayerId.P2


GRAND_HALLS = "the_grand_halls_of_the_lion"


UNASSAILABLE_FORTRESS = "the_unassailable_fortress_of_the_crab"


def _offered(session: EngineSession) -> bool:
    return ActivateAbility("sh") in session.legal_actions(P1)


def _halls_battle(*, flipped: bool = False) -> EngineSession:
    """P1's Samurai (2F, 3 PH) opposed by P2's guard, the Grand Halls as P1's Stronghold."""
    samurai = personality("samurai", force=2, personal_honor=3, keywords=("Samurai",))
    guard = personality("guard", owner=P2)
    cards = [flip_stronghold(GRAND_HALLS, flipped=flipped), samurai, guard]
    return combat_segment(cards, {"samurai": 0}, {"guard": 0})


def test_the_halls_give_an_opposed_samurai_force_equal_to_his_personal_honor():
    session = _halls_battle()

    session.act(P1, ActivateAbility("sh"))
    session.submit(P1, DecisionResponse(("samurai",)))

    game = session.game
    assert effective_force(game, game.table.cards_by_id["samurai"]) == 5
    assert not game.table.cards_by_id["sh"].bowed


def test_the_halls_target_only_samurai():
    peasant = personality("peasant", personal_honor=3)
    cards = [flip_stronghold(GRAND_HALLS), peasant, personality("guard", owner=P2)]
    session = combat_segment(cards, {"peasant": 0}, {"guard": 0})

    assert not _offered(session)


def test_the_halls_back_is_tireless_where_the_front_is_not():
    front = _halls_battle()
    front.game.table.cards_by_id["sh"].bow()
    assert not _offered(front)

    back = _halls_battle(flipped=True)
    back.game.table.cards_by_id["sh"].bow()
    assert _offered(back)
    back.act(P1, ActivateAbility("sh"))
    back.submit(P1, DecisionResponse(("samurai",)))

    assert effective_force(back.game, back.game.table.cards_by_id["samurai"]) == 5


def _fortress_battle(*, guards: int, flipped: bool = False) -> EngineSession:
    """P1's bowed hero, carrying a bowed Follower, opposed by ``guards`` enemy Personalities."""
    cards = [
        flip_stronghold(UNASSAILABLE_FORTRESS, flipped=flipped),
        personality("hero", force=3),
        *(personality(f"guard{index}", owner=P2) for index in range(guards)),
    ]
    session = combat_segment(cards, {"hero": 0}, {f"guard{i}": 0 for i in range(guards)})
    game = session.game
    banner = attached(
        game, attachment("banner", attachment_type=AttachmentType.FOLLOWER, force=1), "hero"
    )
    game.table.cards_by_id["hero"].bow()
    banner.bow()
    return session


def test_the_fortress_straightens_the_personality_and_his_attachments_when_outnumbered():
    session = _fortress_battle(guards=2)

    session.act(P1, ActivateAbility("sh"))
    session.submit(P1, DecisionResponse(("hero",)))

    cards = session.game.table.cards_by_id
    assert not cards["hero"].bowed
    assert not cards["banner"].bowed


def test_the_fortress_leaves_the_attachments_bowed_against_an_army_no_larger():
    session = _fortress_battle(guards=1)

    session.act(P1, ActivateAbility("sh"))
    session.submit(P1, DecisionResponse(("hero",)))

    cards = session.game.table.cards_by_id
    assert not cards["hero"].bowed
    assert cards["banner"].bowed


def test_the_fortress_back_is_tireless_where_the_front_is_not():
    front = _fortress_battle(guards=2)
    front.game.table.cards_by_id["sh"].bow()
    assert not _offered(front)

    back = _fortress_battle(guards=2, flipped=True)
    back.game.table.cards_by_id["sh"].bow()
    assert _offered(back)
    back.act(P1, ActivateAbility("sh"))
    back.submit(P1, DecisionResponse(("hero",)))

    cards = back.game.table.cards_by_id
    assert not cards["hero"].bowed
    assert not cards["banner"].bowed


def _pits_game(*, target_cost=3, went_second=True):
    """P1's Dynasty phase, with Slave Pits (gp 2) in play and a face-up target to recruit.

    Courtesy is live only for the seat that did not go first, so reaching the state the card cares
    about means giving P2 the first turn and passing through it.
    """
    state = dealt_table(fate_deck=8, hand=0)
    put_in_play(state, holding("sp", owner=P1, printed_id="slave_pits", gold_production=2))
    province_card(state, "target", seat=P1, gold_cost=target_cost)
    session = EngineSession.start(state, P2 if went_second else P1, ruleset=ruleset.ONYX)
    for _ in range(6):
        if session.game.active is P1 and session.game.phase is Phase.DYNASTY:
            break
        end_phase(session)
    else:
        raise AssertionError(f"never reached P1's Dynasty phase: {session.game.phase}")
    return session


def _mine_game(*, target_cost=3):
    """P1's Dynasty phase, with Jade Mine (gp 2) in play and a face-up target to recruit."""
    state = dealt_table(fate_deck=8, hand=0)
    put_in_play(state, holding("jm", owner=P1, printed_id="jade_mine", gold_production=2))
    province_card(state, "target", seat=P1, gold_cost=target_cost)
    session = EngineSession.start(state, P1, ruleset=ruleset.ONYX)
    end_phase(session)
    end_phase(session)
    return session


def _next_turn(session):
    """Pass through to the seat's own next turn, so its straighten has run."""
    turn = session.game.turn
    for _ in range(8):
        if session.game.turn == turn + 2:
            return
        end_phase(session)
    raise AssertionError("never reached the next turn")


def test_jade_mine_offers_its_grant_on_the_production_window():
    session = _mine_game()
    session.act(P1, ActivateAbility("target", RECRUIT))

    session.submit(P1, DecisionResponse(("jm",)))

    assert session.game.pending.question == (
        "Give Jade Mine +1GP (this turn)? It will not straighten until after your next Action Phase."
    )


def test_a_granted_jade_mine_does_not_straighten_next_turn():
    session = _mine_game()
    session.act(P1, ActivateAbility("target", RECRUIT))
    session.submit(P1, DecisionResponse(("jm",)))
    session.submit(P1, DecisionResponse(("jm",)))  # yes: 3 gold covers the cost

    assert session.game.table.cards_by_id["target"] in session.game.table.battlefield.cards
    assert session.game.table.cards_by_id["jm"].bowed

    _next_turn(session)
    assert session.game.table.cards_by_id["jm"].bowed  # the delay it was granted for

    _next_turn(session)
    assert not session.game.table.cards_by_id["jm"].bowed  # and only one straighten is skipped


def test_the_jade_mine_grant_replays_to_the_same_state():
    """The delay is state the tape has to reproduce, not a fact about the board it can read back."""
    session = _mine_game()
    session.act(P1, ActivateAbility("target", RECRUIT))
    session.submit(P1, DecisionResponse(("jm",)))
    session.submit(P1, DecisionResponse(("jm",)))

    assert session.game.straighten_delayed.keys() == {"jm"}
    assert replay(session.log) == session.game


def test_a_declined_jade_mine_straightens_as_usual():
    session = _mine_game(target_cost=2)
    session.act(P1, ActivateAbility("target", RECRUIT))
    session.submit(P1, DecisionResponse(("jm",)))
    session.submit(P1, DecisionResponse(()))  # no

    assert session.game.table.cards_by_id["jm"].bowed

    _next_turn(session)
    assert not session.game.table.cards_by_id["jm"].bowed


def test_a_producer_asked_once_a_turn_is_not_asked_again():
    """The window's own once-per-turn guard, which needs a card that survives its own price to be
    reachable at all. Outlying Farms is destroyed for taking its grant and never gets here."""
    session = _mine_game(target_cost=2)
    session.act(P1, ActivateAbility("target", RECRUIT))
    session.submit(P1, DecisionResponse(("jm",)))
    session.submit(P1, DecisionResponse(("jm",)))  # yes, claiming the turn's use
    mine = session.game.table.cards_by_id["jm"]
    mine.unbow()

    assert untaken_self_grant(session.game, mine) == 0
    assert _window_effects(session.game, mine) == []


def _window_effects(game, producer):
    """What the producer's own window trigger offers, asked directly: the card is only asked once a
    turn and nothing on the board can make it produce twice in one."""
    event = ProducingGold(producer.id, producer.owner)
    return [
        effect
        for trigger in _TRIGGERS.get(ProducingGold, {}).get(producer.printed_id, [])
        for effect in trigger(TriggerContext(game, producer, event))
    ]


def test_slave_pits_offers_its_grant_on_the_production_window():
    session = _pits_game()
    session.act(P1, ActivateAbility("target", RECRUIT))

    session.submit(P1, DecisionResponse(("sp",)))

    assert session.game.pending.question == "Give Slave Pits +1GP (this turn) and lose 2 Honor?"


def test_taking_the_slave_pits_grant_loses_two_honor():
    session = _pits_game()
    before = session.game.table.seats[P1].honor
    session.act(P1, ActivateAbility("target", RECRUIT))
    session.submit(P1, DecisionResponse(("sp",)))

    session.submit(P1, DecisionResponse(("sp",)))  # yes

    assert session.game.table.seats[P1].honor == before - 2
    assert session.game.table.cards_by_id["target"] in session.game.table.battlefield.cards
    assert session.game.gold[P1] == 0  # 3 produced, 3 spent


def test_declining_the_slave_pits_grant_keeps_the_honor():
    session = _pits_game(target_cost=2)
    before = session.game.table.seats[P1].honor
    session.act(P1, ActivateAbility("target", RECRUIT))
    session.submit(P1, DecisionResponse(("sp",)))

    session.submit(P1, DecisionResponse(()))  # no

    assert session.game.table.seats[P1].honor == before
    assert session.game.table.cards_by_id["sp"] in session.game.table.battlefield.cards


def test_slave_pits_does_not_trigger_for_the_first_player():
    """Courtesy traits do not take effect if you went first, so the window opens and passes over."""
    session = _pits_game(target_cost=2, went_second=False)
    session.act(P1, ActivateAbility("target", RECRUIT))

    session.submit(P1, DecisionResponse(("sp",)))

    assert session.game.pending is None  # no question was raised
    assert session.game.table.cards_by_id["target"] in session.game.table.battlefield.cards


def test_the_first_player_is_not_offered_a_recruit_only_courtesy_could_pay_for():
    """Affordability has to read the same gate the trigger does. Counting the grant for a seat the
    card refuses would offer a purchase whose window then declines to help pay for it."""
    going_first = _pits_game(target_cost=3, went_second=False)
    going_second = _pits_game(target_cost=3, went_second=True)

    pits = going_first.game.table.cards_by_id["sp"]
    assert maximum_gold_production(going_first.game, pits) == 2
    assert ActivateAbility("target", RECRUIT) not in going_first.legal_actions(P1)

    pits = going_second.game.table.cards_by_id["sp"]
    assert maximum_gold_production(going_second.game, pits) == 3
    assert ActivateAbility("target", RECRUIT) in going_second.legal_actions(P1)
