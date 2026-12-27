import inspect
from dataclasses import FrozenInstanceError, dataclass, replace

import pytest

from yasuki_core import ruleset
from yasuki_core.engine.rules.vocabulary.locations import CardLocation
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules import effects
from yasuki_core.engine.redaction import HiddenCard, redact
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseCards,
    ChooseDiscard,
    DecisionResponse,
)
from yasuki_core.engine.rules.turn.action_sequence import submit
from yasuki_core.engine.rules.turn.sequence import run_stack
from yasuki_core.engine.rules.triggers import choice_resolver, resolve_effects
from yasuki_core.engine.rules.effects import (
    AdjustCounter,
    AskDistribution,
    Banish,
    BanishTopFate,
    CreateToken,
    Bow,
    Choose,
    Destroy,
    Fear,
    Discard,
    DrawCard,
    DiscardFavor,
    DiscardFromHand,
    Dishonor,
    DestroyProvince,
    Evaluate,
    GainHonor,
    GainProvince,
    PlaceInProvince,
    PutIntoPlay,
    Effect,
    Recruit,
    Rehonor,
    ReshuffleFromHand,
    RevokeGrants,
    SpendSeatOncePerGame,
    TurnOver,
    seppuku,
    TakeFavor,
    To,
    InterruptingEffect,
    LookAtHand,
    Unpayable,
)
from yasuki_core.engine.rules.vocabulary.game_events import (
    Bowed,
    CardDiscarded,
    CounterChanged,
    Dishonored,
    EnteredPlay,
    FavorDiscarded,
    HonorChanged,
    Rehonored,
)
from yasuki_core.engine.rules.state import GameState, seat_used_this_game
from yasuki_core.engine.rules.vocabulary.modifiers import (
    AbilityGrant,
    Duration,
    Modifier,
    SeatAbilityGrant,
    Stat,
)
from yasuki_core.engine.table import DeckKey, TableState, ZoneKey, ZoneRole, province_keys
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.constants import AttachmentType, Side
from yasuki_core.game_pieces.prints import AttachmentPrint, PersonalityPrint
from yasuki_core.game_pieces.counters import WEALTH

from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    fate_card,
    flip_stronghold,
    holding,
    personality,
    province_card,
    put_in_play,
    register,
    two_seat_game,
)


def _effect_types():
    """Every concrete Effect the module defines. Discovered rather than listed, so a new effect is
    covered by these tests the moment it is written. Abstract bases are excluded."""
    return [
        value
        for value in vars(effects).values()
        if inspect.isclass(value) and issubclass(value, Effect) and not inspect.isabstract(value)
    ]


def test_every_effect_implements_perform():
    missing = [
        cls.__name__
        for cls in _effect_types()
        if getattr(cls.perform, "__isabstractmethod__", False)
    ]
    assert missing == []


def test_every_effect_takes_the_game_when_asked_whether_it_is_interruptible():
    # The Interrupt step asks every one of an action's effects, passing the game. An override that
    # takes no argument raises only once a card first routes that effect through the step.
    asked = inspect.signature(Effect.is_interruptible)
    wrong = [
        cls.__name__ for cls in _effect_types() if inspect.signature(cls.is_interruptible) != asked
    ]
    assert wrong == []


def test_effect_discovery_finds_concrete_effects_and_excludes_the_base():
    # Guards the discovery above: if it silently found nothing, the other tests would pass
    # vacuously.
    assert Bow in _effect_types()
    assert Effect not in _effect_types()
    assert InterruptingEffect not in _effect_types()


def test_effects_stay_frozen_hashable_and_slotted():
    # Replay compares rebuilt effects by value and stashes them on the work stack, so an effect that
    # lost frozen-ness or value equality would break resumption silently.
    bow = Bow("card")
    assert bow == Bow("card") and hash(bow) == hash(Bow("card"))
    assert not hasattr(bow, "__dict__")
    with pytest.raises(FrozenInstanceError):
        bow.card_id = "other"


def test_is_payable_defaults_to_true():
    game = two_seat_game()
    assert effects.DrawCard(PlayerId.P1).is_payable(game) is True


def test_bow_is_not_payable_for_an_already_bowed_card():
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h"))
    assert Bow(card.id).is_payable(game) is True
    card.bow()
    assert Bow(card.id).is_payable(game) is False


def test_bow_is_not_payable_for_a_card_that_is_not_there():
    assert Bow("nonexistent").is_payable(two_seat_game()) is False


def test_a_bow_announces_the_change_and_a_second_bow_announces_nothing():
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h"))

    assert Bow(card.id).perform(game) == [Bowed(card.id)]
    assert Bow(card.id).perform(game) == []


def test_dishonor_turns_a_personality_once_and_announces_it():
    game = two_seat_game()
    hero = put_in_play(game, personality("P1-p"))

    assert Dishonor(hero.id, PlayerId.P2).perform(game) == [Dishonored(hero.id, PlayerId.P2)]
    assert hero.dishonorable is True
    assert Dishonor(hero.id, PlayerId.P2).perform(game) == []


def test_rehonor_restores_a_dishonorable_personality_once():
    game = two_seat_game()
    hero = put_in_play(game, personality("P1-p"))
    hero.dishonor()

    assert Rehonor(hero.id).perform(game) == [Rehonored(hero.id)]
    assert hero.dishonorable is False
    assert Rehonor(hero.id).perform(game) == []


def test_only_a_personality_can_be_dishonored():
    game = two_seat_game()
    farm = put_in_play(game, holding("P1-h"))

    assert Dishonor(farm.id, PlayerId.P1).perform(game) == []
    assert farm.dishonorable is False
    assert Dishonor(farm.id, PlayerId.P1).is_payable(game) is False


def test_seppuku_rehonors_and_then_destroys(reacting):
    # The Personality's own "after this Personality is rehonored" fires before he dies: the
    # destruction is deferred until the rehonoring's cascade has drained.
    game = two_seat_game()
    hero = put_in_play(game, personality("P1-p", printed_id="seppuku_probe"))
    hero.dishonor()
    seen: list[bool] = []

    def record_seen(ctx) -> list:
        seen.append(ctx.card in game.table.battlefield.cards)
        return []

    reacting(
        Rehonored,
        "seppuku_probe",
        record_seen,
    )

    resolve_effects(game, seppuku(hero.id, PlayerId.P1))
    run_stack(game)

    assert seen == [True]
    assert hero.dishonorable is False
    assert hero in game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.DYNASTY_DISCARD)].cards


def test_a_gain_from_a_dishonorable_personality_rehonors_him_instead():
    # CR, Rehonoring 0.1: the rehonoring "is substituted for the Honor gain".
    game = two_seat_game()
    hero = put_in_play(game, personality("P1-p"))
    hero.dishonor()

    assert GainHonor(PlayerId.P1, 2, personalities=(hero.id,)).perform(game) == [Rehonored(hero.id)]
    assert not hero.dishonorable
    assert game.table.seats[PlayerId.P1].honor == 0


def test_a_gain_from_an_honorable_or_another_seats_personality_is_gained():
    game = two_seat_game()
    own = put_in_play(game, personality("P1-p"))
    theirs = put_in_play(game, personality("P2-p", owner=PlayerId.P2))
    theirs.dishonor()

    resolve_effects(game, [GainHonor(PlayerId.P1, 2, personalities=(own.id, theirs.id))])

    assert game.table.seats[PlayerId.P1].honor == 2
    assert theirs.dishonorable


def test_a_loss_from_a_dishonorable_personality_is_still_lost():
    game = two_seat_game()
    hero = put_in_play(game, personality("P1-p"))
    hero.dishonor()

    resolve_effects(game, [GainHonor(PlayerId.P1, -2, personalities=(hero.id,))])

    assert game.table.seats[PlayerId.P1].honor == -2
    assert hero.dishonorable


@pytest.mark.parametrize(
    ("amount", "source_owner", "remembered"),
    [(-2, PlayerId.P2, True), (-2, None, True), (-2, PlayerId.P1, False), (2, PlayerId.P2, False)],
    ids=["opponent's card", "the rulebook", "own card", "a gain"],
)
def test_honor_lost_to_anything_but_a_seats_own_cards_is_remembered(
    amount, source_owner, remembered
):
    # CR, Honor Requirement: a seat that loses Honor to another player's cards or to a rulebook
    # loss ignores its own Clan Alignment's Honor Requirements for the rest of the game.
    game = two_seat_game()
    source = put_in_play(game, personality("src", owner=source_owner)) if source_owner else None

    resolve_effects(game, [GainHonor(PlayerId.P1, amount, source_id=source.id if source else None)])

    assert game.table.seats[PlayerId.P1].lost_honor_from_elsewhere is remembered


def test_a_gain_reduced_to_nothing_rehonors_nobody():
    # CR, Rehonoring: "preventing the Honor gain also prevents its substituted rehonoring."
    game = two_seat_game()
    hero = put_in_play(game, personality("P1-p"))
    hero.dishonor()

    resolve_effects(game, [GainHonor(PlayerId.P1, 1, adjustment=-1, personalities=(hero.id,))])

    assert hero.dishonorable


def test_a_card_can_react_to_a_dishonoring_and_a_rehonoring(reacting):
    game = two_seat_game()
    hero = put_in_play(game, personality("P1-p", printed_id="watcher"))
    seen: list[str] = []

    def record_the_dishonor(ctx) -> list:
        seen.append(f"dishonored by {ctx.event.cause}")
        return []

    reacting(Dishonored, "watcher", record_the_dishonor)

    def record_the_rehonor(ctx) -> list:
        seen.append("rehonored")
        return []

    reacting(Rehonored, "watcher", record_the_rehonor)

    resolve_effects(game, [Dishonor(hero.id, PlayerId.P2), Rehonor(hero.id)])

    assert seen == ["dishonored by PlayerId.P2", "rehonored"]


def test_dishonor_and_rehonor_are_payable_only_when_they_change_the_card():
    game = two_seat_game()
    hero = put_in_play(game, personality("P1-p"))

    assert Dishonor(hero.id, PlayerId.P1).is_payable(game) is True
    assert Rehonor(hero.id).is_payable(game) is False
    hero.dishonor()
    assert Dishonor(hero.id, PlayerId.P1).is_payable(game) is False
    assert Rehonor(hero.id).is_payable(game) is True


def test_removing_a_counter_needs_enough_of_it():
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h", counters={"wealth": 1}))
    assert AdjustCounter(card.id, WEALTH, -1).is_payable(game) is True
    assert AdjustCounter(card.id, WEALTH, -2).is_payable(game) is False


def test_removing_a_counter_announces_what_it_actually_removed():
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h", counters={"wealth": 2}))

    assert AdjustCounter(card.id, WEALTH, -3).perform(game) == [CounterChanged(card.id, WEALTH, -2)]
    assert AdjustCounter(card.id, WEALTH, -1).perform(game) == []


def test_granting_a_counter_always_applies():
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h"))
    assert AdjustCounter(card.id, WEALTH, 1).is_payable(game) is True


def test_turning_over_alternates_a_two_faced_card_between_its_faces():
    game = two_seat_game()
    card = put_in_play(game, flip_stronghold("keep", flipped=True))

    resolve_effects(game, [TurnOver(card.id)])
    assert card.showing_back is False
    resolve_effects(game, [TurnOver(card.id)])
    assert card.showing_back is True


def test_only_a_card_with_a_back_face_can_pay_to_turn_over():
    game = two_seat_game()
    two_faced = put_in_play(game, flip_stronghold("keep"))
    one_faced = put_in_play(game, holding("P1-h"))

    assert TurnOver(two_faced.id).is_payable(game) is True
    assert TurnOver(one_faced.id).is_payable(game) is False
    assert TurnOver("gone").is_payable(game) is False


def test_a_once_per_game_spend_outlasts_the_turn_and_binds_only_its_seat():
    game = two_seat_game()

    resolve_effects(game, [SpendSeatOncePerGame(PlayerId.P2, "probe")])
    game.turn += 5

    assert seat_used_this_game(game, PlayerId.P2, "probe") is True
    assert seat_used_this_game(game, PlayerId.P1, "probe") is False
    assert seat_used_this_game(game, PlayerId.P2, "other") is False


def test_banishing_needs_a_fate_card_to_banish():
    game = two_seat_game()
    assert BanishTopFate(PlayerId.P1).is_payable(game) is False
    deck = game.table.decks[DeckKey(PlayerId.P1, Side.FATE)]
    deck.cards = [fate_card("P1-fd", PlayerId.P1)]
    assert BanishTopFate(PlayerId.P1).is_payable(game) is True


def _vanished(game, card_id):
    """Drop a card from the id map while leaving it on the battlefield, as a mid-cascade destroy
    does to any effect that bound it earlier."""
    del game.table.cards_by_id[card_id]


def test_adjusting_a_counter_on_a_vanished_card_is_a_no_op():
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h"))
    _vanished(game, card.id)
    assert AdjustCounter(card.id, WEALTH, 1).perform(game) == []


def test_destroying_a_vanished_card_is_a_no_op():
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h"))
    _vanished(game, card.id)
    assert Destroy(card.id, PlayerId.P1).perform(game) == []


def test_a_banished_card_is_not_discarded():
    game = two_seat_game()
    card = register(game.table, fate_card("P1-f", PlayerId.P1))
    game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.FATE_BANISH)].add(card)

    assert Discard(card.id, PlayerId.P1).perform(game) == []
    assert card in game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.FATE_BANISH)].cards


@pytest.mark.parametrize(
    "side, role",
    [(Side.FATE, ZoneRole.FATE_DISCARD), (Side.DYNASTY, ZoneRole.DYNASTY_DISCARD)],
    ids=["fate", "dynasty"],
)
def test_a_discard_lands_in_the_pile_for_its_side(side, role):
    # Destroy and Discard pick the pile the same way. Drift between them would strand a Fate card
    # in the Dynasty discard, where nothing that searches for it would look.
    game = two_seat_game()
    card = fate_card("P1-f", PlayerId.P1) if side is Side.FATE else holding("P1-h")
    put_in_play(game, card)

    events = Discard(card.id, PlayerId.P1).perform(game)

    assert card in game.table.zones[ZoneKey(PlayerId.P1, role)].cards
    assert events == [CardDiscarded(card.id, side, PlayerId.P1, CardLocation.BATTLEFIELD)]


@pytest.mark.parametrize(
    "side, role",
    [(Side.FATE, ZoneRole.FATE_BANISH), (Side.DYNASTY, ZoneRole.DYNASTY_BANISH)],
    ids=["fate", "dynasty"],
)
def test_a_banish_lands_in_the_pile_for_its_side(side, role):
    # A banish picks its pile the same way a discard does, one row over. A card banished into a
    # discard pile would be recurrable by everything the banish was meant to put it out of reach of.
    game = two_seat_game()
    card = fate_card("P1-f", PlayerId.P1) if side is Side.FATE else holding("P1-h")
    put_in_play(game, card)

    Banish(card.id).perform(game)

    assert card in game.table.zones[ZoneKey(PlayerId.P1, role)].cards


def test_banishing_a_card_that_is_already_gone_does_nothing():
    # What a delayed banish finds when something destroyed the card first. Raising here would take
    # the turn's end down with it.
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h"))
    _vanished(game, card.id)

    assert Banish(card.id).perform(game) == []


def _token_game():
    """A game whose deck load resolved one token template: a 2F Follower to create."""
    game = two_seat_game()
    game.table.creatable_tokens["scout"] = AttachmentPrint(
        name="Scout",
        side=Side.FATE,
        printed_id="scout",
        attachment_type=AttachmentType.FOLLOWER,
        force=2,
    )
    return game


def test_a_clan_stamped_on_one_creation_does_not_follow_the_template():
    """The template is shared by every card that creates from it and by both seats, so a stamped
    clan has to land on a copy. Mutating it in place would hand the next creation the last
    controller's clan."""
    game = _token_game()

    CreateToken("scout", PlayerId.P1, "maker", clan="Lion").perform(game)
    CreateToken("scout", PlayerId.P2, "maker", clan="Crab").perform(game)

    lion, crab = (card for card in game.table.battlefield.cards if card.is_token)
    assert (lion.clan, crab.clan) == ("Lion", "Crab")
    assert game.table.creatable_tokens["scout"].clan is None  # the template is untouched


def test_a_creation_takes_the_clan_on_both_the_name_and_the_list():
    """A reader of a card's clans takes the list when it has one, so stamping only the singular
    would leave the card aligned to whatever the template printed."""
    game = _token_game()
    game.table.creatable_tokens["ninja"] = replace(
        game.table.creatable_tokens["scout"], printed_id="ninja", clan="Ninja", clans=("Ninja",)
    )

    CreateToken("ninja", PlayerId.P1, "maker", clan="Crane").perform(game)

    made = next(card for card in game.table.battlefield.cards if card.is_token)
    assert (made.clan, made.clans) == ("Crane", ("Crane",))


def test_creating_onto_a_personality_who_has_left_play_creates_nothing():
    # The target is fixed when the ability is announced, and anything can happen to him before the
    # creation resolves. A homeless attachment would be destroyed by the state-based actions on
    # sight.
    game = _token_game()

    events = CreateToken("scout", PlayerId.P1, "maker", attach_to="gone").perform(game)

    assert events == []
    assert game.table.battlefield.cards == []
    assert game.created_by == {}


def test_creating_from_a_template_the_deck_load_never_resolved_is_an_error():
    # A card that can create names its token in the database, so a missing template means the table
    # was built without them. Failing loudly beats a card that silently does nothing.
    game = _token_game()

    with pytest.raises(KeyError):
        CreateToken("no_such_token", PlayerId.P1, "maker").perform(game)


def test_a_recruited_creation_enters_play_recruited_and_charges_nothing():
    game = _token_game()
    game.table.creatable_tokens["yojimbo"] = PersonalityPrint(
        name="Yojimbo", side=Side.DYNASTY, printed_id="yojimbo", force=2, chi=2, gold_cost=3
    )

    resolve_effects(game, [CreateToken("yojimbo", PlayerId.P1, "maker", recruit=True)])

    (made,) = game.table.battlefield.cards
    assert (made.is_token, game.created_by[made.id]) == (True, "maker")
    assert EnteredPlay(made.id, recruited=True) in game.turn_events
    assert game.pending is None


def test_a_recruited_creation_does_not_arrive_attached():
    with pytest.raises(ValueError):
        CreateToken("scout", PlayerId.P1, "maker", attach_to="hero", recruit=True)


def test_placing_into_a_full_province_is_a_no_op():
    # The placement is deferred behind the reactions to the discard, so something can fill the
    # Province in between. Checking capacity first is what keeps the card where it is: the move
    # would take it out of play before the full Province refused it, leaving it nowhere at all.
    game = two_seat_game()
    province = ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)
    sitting = province_card(game, "P1-sitting", seat=PlayerId.P1)
    card = put_in_play(game, holding("P1-late"))

    assert PlaceInProvince(card.id, province).perform(game) == []
    assert [c.id for c in game.table.zones[province].cards] == [sitting.id]
    assert card in game.table.battlefield.cards  # not swallowed on the way


@dataclass(frozen=True, slots=True)
class _AskToDiscard(InterruptingEffect):
    """A second interrupting effect, defined only here. Nothing in the engine knows it exists."""

    seat: PlayerId
    candidates: tuple[str, ...]

    def describe(self) -> str:
        return f"{self.seat.name} is asked to discard"

    def request(self, game) -> ChooseCards:
        return ChooseCards(
            seat=self.seat,
            candidates=self.candidates,
            minimum=0,
            maximum=0,
            resolver="test_ask_to_discard",
        )


@choice_resolver("test_ask_to_discard")
def _ask_to_discard_resolved(game, node, source_id, chosen, seat):
    return []


def test_a_new_interrupting_effect_pauses_the_cascade_without_engine_changes():
    # The point of the category: the walker stashes on any InterruptingEffect, so an effect the
    # engine has never heard of pauses the cascade correctly.
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h"))

    resolve_effects(
        game, [_AskToDiscard(PlayerId.P1, (card.id,)), AdjustCounter(card.id, WEALTH, 1)]
    )

    assert isinstance(game.pending, ChooseCards)
    assert card.counters.get("wealth") is None  # the effect after it has not run yet


def test_the_stashed_remainder_resumes_after_the_answer():
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h"))
    resolve_effects(
        game, [_AskToDiscard(PlayerId.P1, (card.id,)), AdjustCounter(card.id, WEALTH, 1)]
    )

    submit(game, DecisionResponse(()))

    assert card.counters["wealth"] == 1  # the effect queued behind the pause ran on resume


_SOURCES_SEEN: list[str | None] = []


@choice_resolver("test_sourceless")
def _record_the_source(game, node, source_id, chosen, seat):
    _SOURCES_SEEN.append(source_id)
    return []


def test_a_choice_raised_by_no_card_reaches_its_resolver_with_none():
    # A rulebook ability has no card to name, and no card id can stand in for one: every string is
    # a perfectly good id that simply never matches, leaving a resolver unable to tell "no source"
    # from "a source I have not heard of".
    _SOURCES_SEEN.clear()
    game = two_seat_game()
    card = put_in_play(game, holding("P1-h"))

    resolve_effects(game, [Choose(PlayerId.P1, (card.id,), 0, 1, "test_sourceless")])
    submit(game, DecisionResponse((card.id,)))

    assert _SOURCES_SEEN == [None]


_SEATS_SEEN: list[PlayerId] = []


@choice_resolver("test_answering_seat")
def _record_the_seat(game, node, source_id, chosen, seat):
    _SEATS_SEEN.append(seat)
    return []


def test_a_resolver_is_told_which_seat_answered():
    """A choice can be put to a seat other than the one whose action raised it, and a declining
    answer names no card, so the seat cannot be recovered from the source or the chosen ids."""
    _SEATS_SEEN.clear()
    game = two_seat_game()
    card = put_in_play(game, holding("P2-h", owner=PlayerId.P2))

    resolve_effects(game, [Choose(PlayerId.P2, (card.id,), 0, 1, "test_answering_seat")])
    submit(game, DecisionResponse(()))  # declined: nothing chosen to infer a seat from

    assert _SEATS_SEEN == [PlayerId.P2]


def test_an_interrupting_effect_that_finds_nobody_to_ask_is_performed():
    game = two_seat_game()
    before = game.table.seats[PlayerId.P1].honor

    resolve_effects(game, [GainHonor(PlayerId.P1, 2)])

    assert game.pending is None
    assert game.table.seats[PlayerId.P1].honor == before + 2


def test_an_interrupting_effect_refuses_to_be_committed_directly():
    effect = _AskToDiscard(PlayerId.P1, ("a",))
    with pytest.raises(RuntimeError, match="never applied directly"):
        effect.perform(two_seat_game())


def test_an_unpayable_cost_refuses_to_resolve():
    # It exists to be refused by can_pay, so resolving one means a legality check was skipped. That
    # has to be loud: silently doing nothing would let an ability fire for free.
    with pytest.raises(RuntimeError, match="unpayable cost"):
        Unpayable("hero has left play").perform(two_seat_game())


@pytest.mark.parametrize(
    "candidates, count",
    [
        pytest.param((), 2, id="nowhere-to-put-them"),
        pytest.param(("a",), 0, id="nothing-to-divide"),
    ],
)
def test_a_division_that_cannot_be_answered_is_refused_rather_than_asked(candidates, count):
    # The cascade pauses on every interrupting effect, so asking either way would stop the game on a
    # question with no answer: no exception, no log, a client waiting forever.
    ask = AskDistribution(PlayerId.P1, candidates, count, "split", "source")

    with pytest.raises(ValueError, match="cannot divide"):
        ask.request(two_seat_game())


def test_taking_the_favor_gives_it_to_the_seat():
    """Twenty Festivals CR, The Imperial Favor: one player controls it at a time."""
    game = GameState.start(
        TableState.empty_two_seat(), PlayerId.P1, seed=0, ruleset=ruleset.SHATTERED_EMPIRE
    )

    TakeFavor(PlayerId.P1).perform(game)

    assert game.favor_holder is PlayerId.P1


def test_taking_the_favor_takes_it_from_whoever_held_it():
    """Changes of control are instantaneous, so the previous holder loses it in the same step
    rather than the two seats briefly both holding it."""
    game = GameState.start(
        TableState.empty_two_seat(), PlayerId.P1, seed=0, ruleset=ruleset.SHATTERED_EMPIRE
    )
    TakeFavor(PlayerId.P1).perform(game)

    TakeFavor(PlayerId.P2).perform(game)

    assert game.favor_holder is PlayerId.P2


def test_discarding_the_favor_leaves_it_held_by_nobody():
    """Discarding it returns it to uncontrolled rather than passing it to the other seat."""
    game = GameState.start(
        TableState.empty_two_seat(), PlayerId.P1, seed=0, ruleset=ruleset.SHATTERED_EMPIRE
    )
    TakeFavor(PlayerId.P1).perform(game)

    events = DiscardFavor(PlayerId.P1).perform(game)

    assert game.favor_holder is None
    assert events == [FavorDiscarded(PlayerId.P1)]


def test_discarding_the_favor_does_not_touch_another_seats_hold():
    """Only the holder discards it, so a discard by anyone else leaves the holder alone."""
    game = GameState.start(
        TableState.empty_two_seat(), PlayerId.P1, seed=0, ruleset=ruleset.SHATTERED_EMPIRE
    )
    TakeFavor(PlayerId.P1).perform(game)

    DiscardFavor(PlayerId.P2).perform(game)

    assert game.favor_holder is PlayerId.P1


@pytest.mark.parametrize("amount", [2, -4])
def test_an_honor_change_announces_its_signed_amount(amount):
    game = two_seat_game()
    before = game.table.seats[PlayerId.P1].honor

    events = GainHonor(PlayerId.P1, amount).perform(game)

    assert game.table.seats[PlayerId.P1].honor == before + amount
    assert events == [HonorChanged(PlayerId.P1, amount)]


def test_an_honor_change_of_zero_is_not_announced():
    game = two_seat_game()

    assert GainHonor(PlayerId.P1, 0).perform(game) == []


@pytest.mark.parametrize(
    ("amount", "adjustment", "expected"),
    [(3, 1, 4), (3, -1, 2), (-3, 1, -4), (-3, -1, -2), (1, -2, 0), (-1, -2, 0)],
)
def test_an_adjustment_changes_the_size_of_a_gain_or_loss_but_never_its_direction(
    amount, adjustment, expected
):
    assert effects.adjusted_honor_change(amount, adjustment) == expected


def test_an_attack_performs_every_effect_in_its_outcome():
    game = two_seat_game()
    target = put_in_play(game, holding("P1-h"))
    fear = Fear(
        9, target.id, PlayerId.P2, outcome=(Bow(target.id), Destroy(target.id, PlayerId.P2))
    )

    resolve_effects(game, [fear])

    assert target not in game.table.battlefield.cards


@choice_resolver("test_evaluate_on_the_board")
def _honor_for_each_card_in_play(game, node, source_id, chosen, seat):
    return [GainHonor(seat, len(game.table.battlefield.cards))]


def test_evaluate_reads_the_board_as_it_stands_when_it_resolves():
    # Built while one card is in play, resolved after a second arrived: the resolver sees two.
    game = two_seat_game()
    put_in_play(game, holding("first"))
    evaluate = Evaluate("test_evaluate_on_the_board", "first", PlayerId.P1)
    put_in_play(game, holding("second"))

    resolve_effects(game, [evaluate])

    assert game.table.seats[PlayerId.P1].honor == 2


def test_revoking_grants_takes_one_sources_ability_grants_and_nothing_else():
    game = two_seat_game()
    kept = [
        Modifier("ground", "farm", Stat.FORCE, 1, Duration.UNTIL_END_OF_TURN),
        AbilityGrant("other", "farm", (), Duration.UNTIL_END_OF_TURN),
        SeatAbilityGrant("other", PlayerId.P1, (), Duration.UNTIL_END_OF_TURN),
    ]
    game.ongoing = [
        AbilityGrant("ground", "farm", (), Duration.UNTIL_END_OF_TURN),
        *kept,
        SeatAbilityGrant("ground", PlayerId.P1, (), Duration.WHILE_SOURCE_IN_PLAY),
    ]

    RevokeGrants("ground").perform(game)

    assert game.ongoing == kept


def _p2_holding(size: int) -> GameState:
    game = two_seat_game()
    hand = game.table.zones[ZoneKey(PlayerId.P2, ZoneRole.HAND)]
    for index in range(size):
        card = fate_card(f"P2-h{index}", PlayerId.P2)
        game.table.cards_by_id[card.id] = card
        hand.add(card)
    return game


def _p2_hand(game: GameState) -> list[str]:
    return [card.id for card in game.table.zones[ZoneKey(PlayerId.P2, ZoneRole.HAND)].cards]


def test_a_discard_the_holder_chooses_asks_the_holder_to_pick_from_the_whole_hand():
    game = _p2_holding(3)

    resolve_effects(game, [DiscardFromHand(PlayerId.P2, 1, PlayerId.P1, PlayerId.P2)])

    assert game.pending == ChooseDiscard(
        PlayerId.P2, tuple(_p2_hand(game)), count=1, holder=PlayerId.P2, cause=PlayerId.P1
    )


def test_the_chosen_cards_leave_the_hand_as_one_discard_from_hand(reacting):
    game = _p2_holding(3)
    discarded: list[CardDiscarded] = []

    def record_discarded(ctx) -> list:
        discarded.append(ctx.event)
        return []

    reacting(CardDiscarded, "discard_probe", record_discarded)
    put_in_play(game, holding("probe", printed_id="discard_probe"))
    resolve_effects(game, [DiscardFromHand(PlayerId.P2, 2, PlayerId.P1, PlayerId.P2)])

    submit(game, DecisionResponse(("P2-h0", "P2-h2")))

    assert _p2_hand(game) == ["P2-h1"]
    assert discarded == [
        CardDiscarded("P2-h0", Side.FATE, PlayerId.P1, CardLocation.HAND),
        CardDiscarded("P2-h2", Side.FATE, PlayerId.P1, CardLocation.HAND),
    ]


def test_a_hand_no_larger_than_the_count_is_discarded_without_a_question():
    game = _p2_holding(1)

    resolve_effects(game, [DiscardFromHand(PlayerId.P2, 2, PlayerId.P1, PlayerId.P2)])

    assert game.pending is None
    assert _p2_hand(game) == []


def test_a_random_discard_asks_no_one_and_is_fixed_by_the_seed():
    def discard_at_random() -> list[str]:
        game = _p2_holding(5)
        resolve_effects(game, [DiscardFromHand(PlayerId.P2, 2, PlayerId.P1, None)])
        assert game.pending is None
        return _p2_hand(game)

    kept = discard_at_random()

    assert len(kept) == 3
    assert discard_at_random() == kept


def test_another_seat_choosing_reads_the_hand_it_chooses_from():
    game = _p2_holding(3)

    resolve_effects(
        game,
        [
            LookAtHand(PlayerId.P1, PlayerId.P2),
            DiscardFromHand(PlayerId.P2, 1, PlayerId.P1, PlayerId.P1),
        ],
    )

    assert game.pending.seat is PlayerId.P1
    hand = redact(game.table, PlayerId.P1).zones[ZoneKey(PlayerId.P2, ZoneRole.HAND)]
    assert not any(isinstance(card, HiddenCard) for card in hand.cards)


def test_only_the_named_candidates_are_offered():
    game = _p2_holding(3)

    resolve_effects(
        game,
        [DiscardFromHand(PlayerId.P2, 1, PlayerId.P1, PlayerId.P2, candidates=("P2-h0", "P2-h1"))],
    )

    assert game.pending.candidates == ("P2-h0", "P2-h1")


def test_a_named_candidate_that_left_the_hand_is_not_discarded():
    game = _p2_holding(2)

    resolve_effects(
        game,
        [DiscardFromHand(PlayerId.P2, 1, PlayerId.P1, PlayerId.P2, candidates=("P2-h0", "gone"))],
    )

    assert game.pending is None
    assert _p2_hand(game) == ["P2-h1"]


def test_a_reshuffle_moves_random_hand_cards_into_the_fate_deck_the_same_way_each_seed():
    def reshuffle() -> tuple[list[str], list[str]]:
        game = _p2_holding(3)
        resolve_effects(game, [ReshuffleFromHand(PlayerId.P2, 1)])
        deck = game.table.decks[DeckKey(PlayerId.P2, Side.FATE)].cards
        return _p2_hand(game), [card.id for card in deck]

    kept, deck = reshuffle()

    assert len(kept) == 2 and len(deck) == 1
    assert set(kept) | set(deck) == {"P2-h0", "P2-h1", "P2-h2"}
    assert reshuffle() == (kept, deck)


def test_discarding_cards_as_a_cost_needs_enough_of_them_in_hand():
    game = _p2_holding(1)

    assert DiscardFromHand(PlayerId.P2, 1, PlayerId.P2, PlayerId.P2).is_payable(game)
    assert not DiscardFromHand(PlayerId.P2, 2, PlayerId.P2, PlayerId.P2).is_payable(game)


def test_gaining_a_province_creates_it_leftmost_under_an_id_no_province_has_held():
    game = two_seat_game()
    for index, card_id in enumerate(("left", "middle", "right")):
        province_card(game, card_id, index=index)
    game.table.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        register(game.table, holding("refill"))
    ]
    middle = ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 1)
    game.ongoing.append(
        Modifier("wall", middle, Stat.PROVINCE_STRENGTH, 5, Duration.UNTIL_END_OF_TURN)
    )

    resolve_effects(game, [DestroyProvince(PlayerId.P2, middle), GainProvince(PlayerId.P1)])

    provinces = [
        (key.idx, [card.id for card in game.table.zones[key].cards])
        for key in province_keys(game.table, PlayerId.P1)
    ]
    assert provinces == [(3, ["refill"]), (0, ["left"]), (2, ["right"])]
    assert middle not in game.table.zones  # the destroyed Province's key still names nothing


def test_a_destruction_announces_every_card_of_the_unit():
    game = two_seat_game()
    put_in_play(game, personality("hero"))
    attached(game, attachment("blade"), "hero")

    impending = Destroy("hero", PlayerId.P2).impending(game)

    assert [event.card_id for event in impending] == ["hero", "blade"]


def test_a_card_out_of_play_has_no_destruction_to_announce():
    game = two_seat_game()
    put_in_play(game, personality("hero"))
    resolve_effects(game, [Destroy("hero", PlayerId.P2)])

    assert Destroy("hero", PlayerId.P2).impending(game) == ()


def test_a_destroyed_unit_is_remembered_as_it_stood_in_play():
    game = two_seat_game()
    put_in_play(game, personality("hero", force=2))
    attached(game, attachment("blade", force_modifier=3), "hero")
    attached(game, attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER, force=1), "hero")

    resolve_effects(game, [Destroy("hero", PlayerId.P2)])

    assert game.last_known["hero"].force == 5
    assert game.last_known["ashigaru"].force == 1
    assert game.last_known["hero"].controller is PlayerId.P1


def test_a_card_returned_to_hand_is_remembered_as_it_stood_in_play():
    game = two_seat_game()
    hero = put_in_play(game, personality("hero", force=2))
    resolve_effects(
        game,
        [effects.GrantModifier("hero", "hero", Stat.FORCE, 4, Duration.UNTIL_END_OF_TURN)],
    )

    resolve_effects(game, [effects.MoveToHand(hero.id, PlayerId.P1)])

    assert game.last_known["hero"].force == 6


def _bow_or_destroy_hero() -> effects.AlternateEffects:
    return effects.AlternateEffects(
        PlayerId.P1,
        (Bow("hero"), Destroy("hero", PlayerId.P1)),
        ("Bow it", "Destroy it"),
        "Bow or destroy hero?",
        "hero",
    )


@pytest.mark.parametrize(
    ("before", "answer", "honor"),
    [((), "Bow it", 1), ((Bow("hero"),), "Bow it", 0), ((Bow("hero"),), "Destroy it", 1)],
    ids=["bowed", "already_bowed", "destroyed"],
)
def test_what_depends_on_an_alternate_effect_follows_only_if_the_chosen_one_happened(
    before, answer, honor
):
    game = two_seat_game()
    put_in_play(game, personality("hero"))
    alternates = _bow_or_destroy_hero()

    resolve_effects(game, [*before, effects.To(alternates, (GainHonor(PlayerId.P1, 1),))])
    assert game.pending.candidates == ("Bow it", "Destroy it")
    submit(game, DecisionResponse((answer,)))

    assert game.table.seats[PlayerId.P1].honor == honor


def test_an_alternate_effect_on_its_own_resolves_the_alternative_chosen():
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))

    resolve_effects(game, [_bow_or_destroy_hero(), GainHonor(PlayerId.P1, 1)])
    submit(game, DecisionResponse(("Destroy it",)))

    assert hero not in game.table.battlefield.cards
    assert game.table.seats[PlayerId.P1].honor == 1


def test_a_card_moved_on_out_of_play_keeps_how_it_last_stood_in_play():
    game = two_seat_game()
    put_in_play(game, personality("hero", force=2))
    raised = effects.GrantModifier("hero", "hero", Stat.FORCE, 3, Duration.UNTIL_END_OF_TURN)

    resolve_effects(
        game, [raised, Destroy("hero", PlayerId.P2), effects.MoveToHand("hero", PlayerId.P1)]
    )

    assert game.last_known["hero"].force == 5


def test_a_destroyed_card_is_remembered_with_the_chi_it_had_as_it_left():
    """ "His Chi before he left play" cannot be read off the pile, because leaving play revokes
    the modifiers that set it."""
    game = two_seat_game()
    put_in_play(game, personality("hero", chi=3))
    put_in_play(game, personality("curse"))
    resolve_effects(
        game,
        [effects.GrantModifier("curse", "hero", Stat.CHI, -1, Duration.UNTIL_END_OF_TURN)],
    )

    resolve_effects(game, [Destroy("hero", PlayerId.P2)])

    assert game.last_known["hero"].chi == 2


def test_a_destroyed_card_is_remembered_as_destroyed():
    game = two_seat_game()
    put_in_play(game, personality("hero"))

    resolve_effects(game, [Destroy("hero", PlayerId.P2)])

    assert game.last_known["hero"].destroyed


def test_a_card_discarded_out_of_play_is_remembered_without_dying():
    """A pile holds both, and only the record tells them apart."""
    game = two_seat_game()
    put_in_play(game, personality("hero"))

    resolve_effects(game, [Discard("hero", PlayerId.P1)])

    assert not game.last_known["hero"].destroyed


def test_a_banished_card_is_remembered_without_dying():
    game = two_seat_game()
    put_in_play(game, personality("gone"))

    resolve_effects(game, [Banish("gone")])

    assert not game.last_known["gone"].destroyed


def test_a_card_that_never_reached_play_is_remembered_not_at_all():
    """A Personality discarded out of a Province never stood in play, so there is nothing to
    remember him by and nothing that could read as a death."""
    game = two_seat_game()
    province_card(game, "unplayed", seat=PlayerId.P1)

    resolve_effects(game, [Discard("unplayed", PlayerId.P1)])

    assert "unplayed" not in game.last_known


def test_a_card_put_into_play_arrives_in_its_entry_state_without_bowing():
    game = two_seat_game()
    farm = register(game.table, holding("farm"))
    hero = register(game.table, personality("hero"))

    events = [*PutIntoPlay("farm").perform(game), *PutIntoPlay("hero").perform(game)]

    assert farm.bowed
    assert not hero.bowed
    assert events == [EnteredPlay("farm"), EnteredPlay("hero")]


def test_a_fortification_put_into_play_attaches_to_the_province_its_owner_chooses():
    game = two_seat_game()
    wall = register(game.table, holding("wall", keywords=("Fortification",)))
    provinces = tuple(ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, index) for index in range(2))
    for key in provinces:
        game.table.zones[key] = ProvinceZone(owner=PlayerId.P1)
    drawn = register(game.table, fate_card("drawn", PlayerId.P1))
    game.table.decks[DeckKey(PlayerId.P1, Side.FATE)].cards = [drawn]

    resolve_effects(game, [To(PutIntoPlay("wall"), (DrawCard(PlayerId.P1),))])

    assert game.pending.seat is PlayerId.P1
    assert game.pending.candidates == tuple(key.token for key in provinces)
    assert game.pending.prompt() == "Choose a Province for the Fortification"
    assert not any(held is wall for held in game.table.battlefield.cards)

    submit(game, DecisionResponse((provinces[1].token,)))

    assert game.table.province_attachments["wall"] == provinces[1]
    assert wall.bowed
    assert drawn in game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].cards


def test_an_arrival_is_open_to_the_interrupt_step_only_with_nothing_left_to_ask():
    game = two_seat_game()
    register(game.table, holding("wall", keywords=("Fortification",)))
    register(game.table, holding("farm"))
    province = ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)
    game.table.zones[province] = ProvinceZone(owner=PlayerId.P1)

    assert not PutIntoPlay("wall").is_interruptible(game)
    assert PutIntoPlay("wall", attaches_to=province).is_interruptible(game)
    assert PutIntoPlay("farm").is_interruptible(game)
    assert Recruit("wall", from_province=province).is_interruptible(game)
    assert PutIntoPlay("wall").is_negatable(game)


def test_a_fortification_reaching_play_with_no_province_named_is_refused():
    game = two_seat_game()
    register(game.table, holding("wall", keywords=("Fortification",)))

    with pytest.raises(ValueError, match="no Province to attach to"):
        PutIntoPlay("wall").perform(game)


def test_an_attachment_put_into_play_attaches_to_the_personality_named():
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))
    register(game.table, attachment("blade"))

    resolve_effects(game, [PutIntoPlay("blade", attaches_to="hero")])

    assert game.table.units["blade"] == hero.id


def test_an_attachment_put_into_play_with_no_personality_named_is_refused():
    game = two_seat_game()
    register(game.table, attachment("blade"))

    with pytest.raises(ValueError, match="no Personality to attach to"):
        PutIntoPlay("blade").perform(game)


def test_a_fortification_recruited_from_outside_a_province_asks_the_same_question():
    game = two_seat_game()
    register(game.table, holding("wall", keywords=("Fortification",)))
    province = ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)
    game.table.zones[province] = ProvinceZone(owner=PlayerId.P1)

    resolve_effects(game, [Recruit("wall", from_province=None)])

    assert game.pending.prompt() == "Choose a Province for the Fortification"

    submit(game, DecisionResponse((province.token,)))

    assert game.table.province_attachments["wall"] == province
    assert EnteredPlay("wall", recruited=True) in game.turn_events


def test_a_fortification_put_into_play_with_its_province_named_asks_nothing():
    game = two_seat_game()
    register(game.table, holding("wall", keywords=("Fortification",)))
    province = ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)
    game.table.zones[province] = ProvinceZone(owner=PlayerId.P1)

    resolve_effects(game, [PutIntoPlay("wall", attaches_to=province)])

    assert game.pending is None
    assert game.table.province_attachments["wall"] == province
