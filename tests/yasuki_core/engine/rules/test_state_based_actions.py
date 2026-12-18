import pytest

from yasuki_core import ruleset
from yasuki_core.engine.rules.rulebook.recruit import RECRUIT, RECRUIT_AND_PROCLAIM, is_recruit
from yasuki_core.engine.players import PlayerId, Rulebook
from yasuki_core.paths import DATABASE_DIR
from yasuki_core.engine.rules import state_based_actions, triggers
from yasuki_core.engine.rules.effects import (
    AdjustCounter,
    Choose,
    Destroy,
    Discard,
    GainHonor,
    GrantModifier,
)
from yasuki_core.engine.rules.turn.action_sequence import run_stack
from yasuki_core.engine.rules.turn.structure import DUEL_CONSEQUENCES, END_OF_TURN
from yasuki_core.engine.rules.vocabulary.game_events import CardDiscarded, Destroyed, EnteredPlay
from yasuki_core.engine.rules.vocabulary.modifiers import (
    Duration,
    Minimum,
    Modifier,
    Negation,
    Stat,
)
from yasuki_core.engine.rules.vocabulary.actions import ActivateAbility
from yasuki_core.engine.replay.game_log import replay
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import ZoneKey, ZoneRole
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.engine import ops
from yasuki_core.game_pieces.constants import AttachmentType, Side
from yasuki_core.game_pieces.counters import counter_from_key
from yasuki_core.game_pieces.prints import PersonalityPrint, RegionPrint

from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    dealt_table,
    end_phase,
    focus_card,
    holding,
    put_in_play,
    register,
    stronghold,
    two_seat_game,
)

P1 = PlayerId.P1
CARD_IDS = DATABASE_DIR / "card_ids.txt"


def _personality(
    card_id: str, *, chi: int = 3, printed_id: str | None = None, owner: PlayerId = P1
) -> L5RCard:
    return L5RCard.of(
        PersonalityPrint,
        id=card_id,
        name=card_id,
        side=Side.DYNASTY,
        owner=owner,
        printed_id=card_id if printed_id is None else printed_id,
        force=2,
        chi=chi,
    )


def _in_play(*cards: L5RCard) -> GameState:
    game = two_seat_game()
    for card in cards:
        put_in_play(game, card)
    return game


def _battlefield(game: GameState) -> set[str]:
    return {card.id for card in game.table.battlefield.cards}


def test_a_personality_penalised_to_zero_chi_is_destroyed():
    samurai = _personality("doomed", chi=2)
    game = _in_play(samurai)

    triggers.enforce_state_based_actions(game)
    assert "doomed" in _battlefield(game)  # a live Personality is left alone

    game.ongoing.append(Modifier("src", "doomed", Stat.CHI, -2, Duration.UNTIL_END_OF_TURN))
    triggers.enforce_state_based_actions(game)

    assert "doomed" not in _battlefield(game)


def test_a_grant_on_a_focused_card_is_kept_and_one_on_a_card_in_hand_is_not():
    # A focused card is on the table for as long as the duel holds it, so a card raising its Focus
    # Value survives to the reveal that totals it. A card in hand is not, and never was.
    game = two_seat_game()
    focused = register(game.table, focus_card("focused", P1, 1))
    held = register(game.table, focus_card("held", P1, 1))
    ops.create_focus_area(game.table, P1)
    ops.move_card(game.table, focused, ZoneKey(P1, ZoneRole.FOCUS))
    game.table.zones[ZoneKey(P1, ZoneRole.HAND)].add(held)
    game.ongoing.append(Modifier("ichimon", "focused", Stat.FOCUS, 2, DUEL_CONSEQUENCES))
    game.ongoing.append(Modifier("ichimon", "held", Stat.FOCUS, 2, DUEL_CONSEQUENCES))

    triggers.enforce_state_based_actions(game)

    assert [record.target_id for record in game.ongoing] == ["focused"]


def test_a_personality_at_one_chi_is_left_alone():
    """The off-by-one that would depopulate the board."""
    samurai = _personality("survivor", chi=3)
    game = _in_play(samurai)
    game.ongoing.append(Modifier("src", "survivor", Stat.CHI, -2, Duration.UNTIL_END_OF_TURN))

    triggers.enforce_state_based_actions(game)

    assert "survivor" in _battlefield(game)


def test_a_card_that_is_not_a_personality_is_never_chi_dead():
    """A Holding has no Chi, so it reads zero. Zero Chi means dead only for a Personality."""
    farm = holding("farm", gold_production=2)
    game = _in_play(farm)

    triggers.enforce_state_based_actions(game)

    assert "farm" in _battlefield(game)


def test_a_card_whose_own_text_exempts_it_survives_zero_chi():
    """Seven cards say in their own text that they are not destroyed for having 0 Chi, which the CR
    allows as a continuous effect. Two of them print a nonzero Chi and only need the exemption once
    something penalises them to zero, so the registry is not the set of cards printed at zero."""
    golem = _personality("breaker", chi=0, printed_id="stone_breaker")
    mortal = _personality("mortal", chi=0)
    game = _in_play(golem, mortal)

    triggers.enforce_state_based_actions(game)

    assert "breaker" in _battlefield(game)
    assert "mortal" not in _battlefield(game)


def test_a_lasting_negation_of_his_destruction_keeps_a_personality_alive_at_zero_chi():
    samurai = _personality("spared", chi=0)
    game = _in_play(samurai)
    negation = Negation("ward", END_OF_TURN, effect_kind=Destroy, subject_id="spared")
    game.ongoing.append(negation)

    triggers.enforce_state_based_actions(game)
    assert "spared" in _battlefield(game)

    game.ongoing.remove(negation)
    triggers.enforce_state_based_actions(game)

    assert "spared" not in _battlefield(game)


def test_a_lasting_negation_keeps_him_alive_without_spending_a_once_negation():
    samurai = _personality("spared", chi=0)
    game = _in_play(samurai)
    lasting = Negation("ward", END_OF_TURN, effect_kind=Destroy, subject_id="spared")
    once = Negation("charm", END_OF_TURN, effect_kind=Destroy, once=True)
    game.ongoing += [lasting, once]

    triggers.enforce_state_based_actions(game)

    assert "spared" in _battlefield(game)
    assert once in game.ongoing


def test_a_once_negation_of_destruction_is_spent_and_chi_death_destroys_him_anyway():
    samurai = _personality("doomed", chi=0)
    game = _in_play(samurai)
    negation = Negation("ward", END_OF_TURN, effect_kind=Destroy, once=True)
    game.ongoing.append(negation)

    triggers.enforce_state_based_actions(game)

    assert "doomed" not in _battlefield(game)
    assert game.ongoing == []


def test_a_destroyed_personality_takes_his_unit_with_him():
    """ "If a Personality leaves play, all cards in the unit leave play in the same way" (CR, Unit).
    The relation is cleared as he goes, so the unit has to be read before the move, and each member
    announces its own destruction so a reaction sees more than the Personality."""
    samurai = _personality("doomed", chi=2)
    game = _in_play(samurai)
    yari = attached(game, attachment("yari", force_modifier=1), "doomed")
    infantry = attached(
        game, attachment("infantry", attachment_type=AttachmentType.FOLLOWER, force=5), "doomed"
    )

    events = Destroy("doomed", P1).perform(game)

    # Each leaves by destruction, which is what separates this from the orphan rule sweeping up
    # afterwards. That rule reaches the same board by discarding what the cascade would have taken.
    assert [event.card_id for event in events] == ["doomed", yari.id, infantry.id]
    assert all(isinstance(event, Destroyed) for event in events)
    assert _battlefield(game) == set()
    discard = game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
    assert {card.id for card in discard} == {yari.id, infantry.id}
    assert samurai.id in {
        card.id for card in game.table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)].cards
    }


def test_an_attachment_left_with_no_personality_is_discarded():
    """ "Attachments are discarded if in play and not attached to a Personality" (CR, Attachments).
    The cascade covers a Personality leaving. This catches every other route."""
    game = two_seat_game()
    stray = put_in_play(game, attachment("stray"))

    triggers.enforce_state_based_actions(game)

    assert _battlefield(game) == set()
    discard = game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
    assert [card.id for card in discard] == [stray.id]


def test_the_orphan_rule_names_itself_rather_than_the_cards_owner():
    """No player discarded it, and naming the owner would pay a card that reacts to "if the action
    was yours" for an action they never took."""
    game = two_seat_game()
    put_in_play(game, attachment("stray"))

    demanded = state_based_actions.orphaned_attachments(game)

    assert [effect.cause for effect in demanded] == [Rulebook.ORPHANED_ATTACHMENT]


def test_an_attached_card_is_not_swept_by_the_orphan_rule():
    game = two_seat_game()
    put_in_play(game, _personality("hero"))
    attached(game, attachment("yari"), "hero")

    triggers.enforce_state_based_actions(game)

    assert _battlefield(game) == {"hero", "yari"}


def test_a_card_on_a_province_is_not_swept_by_the_orphan_rule():
    """A Region sits on a Province, which is a relation of its own. Reading "not in a unit" as
    "orphaned" would discard it on sight."""
    game = two_seat_game()
    province = ZoneKey(P1, ZoneRole.PROVINCE, 0)
    game.table.zones[province] = ProvinceZone(owner=P1)
    region = put_in_play(
        game,
        L5RCard.of(
            RegionPrint,
            id="region",
            printed_id="region",
            name="region",
            side=Side.DYNASTY,
            owner=P1,
        ),
    )
    ops.attach_to_province(game.table, region, province)

    triggers.enforce_state_based_actions(game)

    assert _battlefield(game) == {"region"}


def test_every_card_leaving_with_the_unit_names_the_same_cause():
    """A member leaves because the Personality did, so it names whoever destroyed him. It never
    names its own controller, and never the rulebook."""
    samurai = _personality("doomed", chi=2)
    game = _in_play(samurai)
    attached(game, attachment("yari"), "doomed")
    attached(game, attachment("armor"), "doomed")

    events = Destroy("doomed", PlayerId.P2).perform(game)

    assert {event.cause for event in events} == {PlayerId.P2}


def test_a_discarded_personality_takes_his_unit_the_same_way():
    """Leaving play "in the same way" (CR, Unit) means the manner carries: a discarded Personality's
    attachments are discarded and announce a discard, not a destruction."""
    samurai = _personality("leaving", chi=2)
    game = _in_play(samurai)
    yari = attached(game, attachment("yari"), "leaving")

    events = Discard("leaving", P1).perform(game)

    assert _battlefield(game) == set()
    assert [event.card_id for event in events] == ["leaving", yari.id]
    assert all(isinstance(event, CardDiscarded) for event in events)


def test_chi_death_clears_the_whole_unit_off_the_board():
    """The realistic route, where nothing calls `Destroy` directly and the state-based action does.
    It pins the rule reaching the cascade at all, not the manner: with the cascade gone the orphan
    rule reaches the same board by discarding what it strands."""
    samurai = _personality("doomed", chi=2)
    game = _in_play(samurai)
    attached(game, attachment("yari", force_modifier=1), "doomed")
    game.ongoing.append(Modifier("src", "doomed", Stat.CHI, -2, Duration.UNTIL_END_OF_TURN))

    triggers.enforce_state_based_actions(game)

    assert _battlefield(game) == set()
    assert game.table.units == {}


def test_blacksteel_blades_minus_two_chi_kills_a_two_chi_personality_and_spares_a_three():
    # Blacksteel Blade, an Item printing +2F/-2C and no text.
    doomed = _personality("doomed", chi=2)
    sturdy = _personality("sturdy", chi=3)
    game = _in_play(doomed, sturdy)

    for bearer in ("doomed", "sturdy"):
        blade = attachment(f"blade-{bearer}", force_modifier=2, chi_modifier=-2)
        attached(game, blade, bearer)
    triggers.enforce_state_based_actions(game)

    assert _battlefield(game) == {"sturdy", "blade-sturdy"}
    assert game.table.units == {"blade-sturdy": "sturdy"}


def test_one_death_causing_another_resolves_and_terminates():
    """The check is a fixpoint: the effects it demands re-enter the same walk, so a death that
    drives another Personality to zero Chi kills them in the same settle."""
    first = _personality("first", chi=1)
    second = _personality("second", chi=1)
    game = _in_play(first, second)
    game.ongoing.append(Modifier("src", "first", Stat.CHI, -1, Duration.UNTIL_END_OF_TURN))
    # The second is held up only by a grant from the first, which expires as it leaves play.
    game.ongoing.append(Modifier("src", "second", Stat.CHI, -1, Duration.UNTIL_END_OF_TURN))
    game.ongoing.append(Modifier("first", "second", Stat.CHI, 1, Duration.WHILE_SOURCE_IN_PLAY))

    triggers.enforce_state_based_actions(game)

    assert _battlefield(game) == set()


def test_a_state_rule_that_never_settles_names_itself_rather_than_hanging(monkeypatch):
    """A rule demanding an effect that does not satisfy it would spin forever. The walk is bounded
    and says what looped, the same way a runaway trigger cascade does."""

    def never_satisfied(game: GameState) -> list:
        return [GainHonor(P1, 1)]

    monkeypatch.setattr(state_based_actions, "STATE_BASED_ACTIONS", (never_satisfied,))
    game = _in_play(_personality("bystander"))

    with pytest.raises(RuntimeError, match="state-based actions did not settle"):
        triggers.enforce_state_based_actions(game)


def test_nothing_gets_a_turn_between_reaching_zero_chi_and_dying():
    """The rule leaves no window: an effect queued behind the one that emptied a Personality's Chi
    finds him already gone, so nothing restores him after the fact."""
    samurai = _personality("doomed", chi=2)
    game = _in_play(samurai)

    triggers.resolve_effects(
        game,
        [
            GrantModifier("src", "doomed", Stat.CHI, -2, Duration.UNTIL_END_OF_TURN),
            GrantModifier("src", "doomed", Stat.CHI, 5, Duration.UNTIL_END_OF_TURN),
        ],
    )

    assert "doomed" not in _battlefield(game)  # the +5 arrived too late to save him


def test_no_zero_chi_personality_is_alive_while_the_engine_waits_on_a_seat():
    """The walk pauses between effects, so a rule enforced only once the cascade settled would leave
    a dead Personality standing for as long as a seat took to answer."""
    samurai = _personality("doomed", chi=1)
    game = _in_play(samurai)

    triggers.resolve_effects(
        game,
        [
            GrantModifier("src", "doomed", Stat.CHI, -1, Duration.UNTIL_END_OF_TURN),
            Choose(P1, ("doomed",), 1, 1, "probe", "src"),
        ],
    )

    assert game.pending is not None  # the engine is waiting
    assert "doomed" not in _battlefield(game)


def test_work_that_does_not_need_the_dead_personality_still_happens():
    """Only what required him is skipped. An unrelated step of the same cascade is untouched."""
    samurai = _personality("doomed", chi=1)
    game = _in_play(samurai)
    before = game.table.seats[P1].honor

    triggers.resolve_effects(
        game,
        [
            GrantModifier("src", "doomed", Stat.CHI, -1, Duration.UNTIL_END_OF_TURN),
            GainHonor(P1, 3),
        ],
    )

    assert "doomed" not in _battlefield(game)
    assert game.table.seats[P1].honor == before + 3


def test_a_trigger_on_the_dying_card_does_not_get_to_save_it(reacting):
    """Shuten Doji reads "after it enters play, but before destroying it for having 0 Chi, give it
    four +1F/+1C tokens", but this rule grants no such window. Making that card work needs a
    replacement keyed to it, not a hole in the rule for every card to climb through.
    """
    doji = _personality("doji", chi=0, printed_id="state_based_actions_probe")
    game = two_seat_game()
    reacting(
        EnteredPlay,
        "state_based_actions_probe",
        lambda ctx: [AdjustCounter(ctx.card.id, counter_from_key("aura"), 4)],
    )

    # The order flow uses: the card lands, the rules are enforced, and only then is anything told
    # it arrived.
    put_in_play(game, doji)
    triggers.enforce_state_based_actions(game)
    triggers.fire(game, EnteredPlay("doji"))

    assert "doji" not in _battlefield(game)


def test_every_exempt_card_names_a_real_card():
    """The registry is a list of printed ids typed by hand. A typo would read as a card that is
    never exempt, which nothing else would catch."""
    known = set(CARD_IDS.read_text().split())

    assert state_based_actions.CHI_DEATH_EXEMPT <= known


def test_a_conditional_exemption_is_not_registered_as_a_plain_one():
    """Moto Chagatai and Moto Soro read "not destroyed for having 0 Chi *unless* his Chi is 0 after
    all penalties that last until your turn ends wear off", a deferred check this rule cannot
    express."""
    assert "moto_chagatai" not in state_based_actions.CHI_DEATH_EXEMPT
    assert "moto_soro" not in state_based_actions.CHI_DEATH_EXEMPT


def test_a_game_in_which_a_personality_dies_of_zero_chi_replays_to_the_same_state():
    """The test most likely to catch a placement mistake. The rules are enforced from inside the
    cascade and from ``flow`` either side of it, so a check that fires at a different point during
    replay than during play leaves the rebuilt game holding a card the played one destroyed.
    """
    table = dealt_table(hand=0)
    put_in_play(table, stronghold(P1, gold_production=8))
    doomed = _personality("P1-doomed", chi=0)
    doomed.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(register(table, doomed))
    table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(table, P1, seed=4, ruleset=ruleset.SHATTERED_EMPIRE)

    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty, where a Recruit is on offer
    session.act(P1, ActivateAbility("P1-doomed", RECRUIT))

    discard = session.game.table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)]
    assert "P1-doomed" not in _battlefield(session.game)
    assert "P1-doomed" in {card.id for card in discard.cards}  # died as it arrived
    assert replay(session.log) == session.game


def test_an_arriving_personality_dies_before_its_own_enter_play_trigger_runs(reacting):
    """The flow-level half of the no-window rule. A card arrives on the battlefield through ``ops``
    rather than through an effect, so the walk never sees it land. ``flow`` has to enforce the
    rules between the arrival and announcing it, or an enter-play trait gets to save a Personality
    the rule has already killed.
    """
    table = dealt_table(hand=0)
    put_in_play(table, stronghold(P1, gold_production=8))
    doji = _personality("P1-doji", chi=0, printed_id="state_based_actions_recruit_probe")
    doji.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(register(table, doji))
    table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    reacting(
        EnteredPlay,
        "state_based_actions_recruit_probe",
        lambda ctx: [AdjustCounter(ctx.card.id, counter_from_key("aura"), 4)],
    )
    session = EngineSession.start(table, P1, seed=4, ruleset=ruleset.SHATTERED_EMPIRE)

    end_phase(session)
    end_phase(session)
    session.act(P1, ActivateAbility("P1-doji", RECRUIT))

    assert "P1-doji" not in _battlefield(session.game)
    assert session.game.table.cards_by_id["P1-doji"].counters == {}  # never got its tokens


def test_a_zero_chi_personality_waiting_in_a_province_is_left_alone():
    """The rule reaches cards in play. A Personality revealed in a Province is not in play yet, so
    it sits there at zero Chi until someone recruits it. Widening the scan to every card would
    destroy a card its owner has not brought out."""
    game = two_seat_game()
    waiting = _personality("waiting", chi=0)
    waiting.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(register(game.table, waiting))
    game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province

    triggers.enforce_state_based_actions(game)

    assert [card.id for card in province.cards] == ["waiting"]


def test_the_rule_reaches_the_opponents_personalities_too():
    """It is a condition on the board, not on a turn: scoping the scan to the active seat would let
    an opponent hold a dead Personality until their own turn came round."""
    mine = _personality("mine", chi=0)
    theirs = _personality("theirs", chi=0, owner=PlayerId.P2)
    game = _in_play(mine, theirs)

    triggers.enforce_state_based_actions(game)

    assert _battlefield(game) == set()


def test_an_effect_after_a_death_still_applies():
    samurai = _personality("doomed", chi=1)
    game = _in_play(samurai)
    before = game.table.seats[P1].honor

    triggers.resolve_effects(
        game,
        [
            GrantModifier("src", "doomed", Stat.CHI, -1, Duration.UNTIL_END_OF_TURN),
            GainHonor(P1, 3),
        ],
    )
    run_stack(game)

    assert "doomed" not in _battlefield(game)
    assert game.table.seats[P1].honor == before + 3


def test_proclaiming_a_personality_who_dies_on_arrival_still_gains_the_honor():
    """CR, Proclaim: "after the Personality enters play, add the Personality's Personal Honor to the
    player's Family Honor." The honor keys off entering play, and he did. Dying immediately
    afterwards does not take it back."""
    table = dealt_table(hand=0)
    put_in_play(table, stronghold(P1, gold_production=8, clan="Crab"))
    doomed = L5RCard.of(
        PersonalityPrint,
        id="P1-doomed",
        printed_id="P1-doomed",
        name="P1-doomed",
        side=Side.DYNASTY,
        owner=P1,
        force=2,
        chi=0,
        clan="Crab",
        personal_honor=3,
        gold_cost=0,
        honor_requirement=0,
    )
    doomed.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(register(table, doomed))
    table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(table, P1, seed=4, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)
    before = session.game.table.seats[P1].honor

    proclaim = next(
        action
        for action in session.legal_actions(P1)
        if is_recruit(action) and action.ability_key == RECRUIT_AND_PROCLAIM
    )
    session.act(P1, proclaim)

    assert "P1-doomed" not in _battlefield(session.game)
    assert session.game.table.seats[P1].honor == before + 3


def test_a_minimum_chi_of_one_keeps_a_personality_out_of_the_chi_death_rule():
    """The Chi Death Rule tests for zero, so a floor above zero settles it without an exemption:
    Uncertainty's "minimum Chi of 1" buys that, and the card is not a CHI_DEATH_EXEMPT entry."""
    samurai = _personality("shiba", chi=2)
    game = _in_play(samurai)
    game.ongoing.append(Minimum("uncertainty", "shiba", Stat.CHI, 1, Duration.UNTIL_END_OF_TURN))
    game.ongoing.append(Modifier("uncertainty", "shiba", Stat.CHI, -2, Duration.UNTIL_END_OF_TURN))

    triggers.enforce_state_based_actions(game)

    assert _battlefield(game) == {"shiba"}
