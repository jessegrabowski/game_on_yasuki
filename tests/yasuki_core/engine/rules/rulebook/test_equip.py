import pytest

from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.stats.keyword_grants import keyword_grant, KEYWORD_GRANTS
from yasuki_core.engine.rules.stats.card_values import effective_weapon_limit
from yasuki_core.engine.rules.abilities.model import InvestAbility
from yasuki_core.engine.rules.abilities.registry import _INVEST, register_invest
from yasuki_core.engine.rules.effects import AskOption, AttachCard, Bow
from yasuki_core.engine.rules.units.membership import attached_to
from yasuki_core.engine.rules.rulebook.equip import (
    ATTACH_RESTRICTIONS,
    EQUIP_DISCOUNTS,
    EQUIPS_FROM_DISCARD,
    attach_restriction,
    equip_discount,
    creation_targets,
    equips_from_discard,
    has_caster,
    is_spell,
    may_cast_spells,
    equip_targets,
    may_attach,
    may_attach_weapon,
    weapons_on,
)
from yasuki_core.engine.rules.vocabulary.actions import Equip
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseOption,
    ChoosePayment,
    DecisionResponse,
)
from yasuki_core.engine.rules.vocabulary.game_events import EnteredPlay, Invested
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Modifier, Negation, Stat
from yasuki_core.engine.rules.triggers import answered_action
from yasuki_core.engine.rules.turn.structure import END_OF_TURN
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import TableState, ZoneKey, ZoneRole
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.game_pieces.constants import AttachmentType, Side
from yasuki_core.game_pieces.prints import AttachmentPrint

from tests.yasuki_core.engine.rules.conftest import probe_resolver
from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    holding,
    pay,
    personality,
    put_in_play,
    register,
    two_seat_game,
)

P1 = PlayerId.P1


def _weapon(card_id: str, *, two_handed: bool = False):
    keywords = ("Weapon", "Two-Handed") if two_handed else ("Weapon",)
    return attachment(card_id, keywords=keywords)


def test_a_personality_carries_one_weapon_by_default():
    """The limit is a characteristic rather than a rule with an exception list, so it reads like any
    other number on the card (CR, Weapon)."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))

    assert effective_weapon_limit(game, hero) == 1


def test_a_kensai_carries_two():
    """Kensai raises the limit, but it does not exempt him from it (CR, Kensai)."""
    game = two_seat_game()
    kensai = put_in_play(game, personality("kensai", keywords=("Kensai",)))

    assert effective_weapon_limit(game, kensai) == 2


def test_a_second_weapon_is_refused_at_the_limit():
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))
    attached(game, _weapon("katana"), "hero")

    assert may_attach_weapon(game, hero, _weapon("wakizashi")) is False


def test_a_kensai_takes_a_second_weapon_but_not_a_third():
    game = two_seat_game()
    kensai = put_in_play(game, personality("kensai", keywords=("Kensai",)))
    attached(game, _weapon("katana"), "kensai")

    assert may_attach_weapon(game, kensai, _weapon("wakizashi")) is True

    attached(game, _weapon("wakizashi"), "kensai")
    assert may_attach_weapon(game, kensai, _weapon("tanto")) is False


def test_a_two_handed_weapon_needs_an_empty_hand_even_for_a_kensai():
    """'A Personality, even a Kensai, cannot attach a Two-Handed Weapon if they have a Weapon
    attached'. So the count is not the only rule, and raising it does not lift this one."""
    game = two_seat_game()
    kensai = put_in_play(game, personality("kensai", keywords=("Kensai",)))
    attached(game, _weapon("katana"), "kensai")

    assert may_attach_weapon(game, kensai, _weapon("no-dachi", two_handed=True)) is False


def test_nothing_joins_a_two_handed_weapon_even_for_a_kensai():
    """The other direction of the same rule: "cannot attach a Weapon if they have a Two-Handed
    Weapon attached"."""
    game = two_seat_game()
    kensai = put_in_play(game, personality("kensai", keywords=("Kensai",)))
    attached(game, _weapon("no-dachi", two_handed=True), "kensai")

    assert may_attach_weapon(game, kensai, _weapon("wakizashi")) is False


def test_an_empty_handed_personality_takes_a_two_handed_weapon():
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))

    assert may_attach_weapon(game, hero, _weapon("no-dachi", two_handed=True)) is True


def test_a_non_weapon_item_does_not_fill_a_weapon_slot():
    """The limit counts Weapons, not attachments. Armor and Followers leave the hand free."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))
    attached(game, attachment("armor", keywords=("Armor",)), "hero")
    attached(
        game, attachment("guard", attachment_type=AttachmentType.FOLLOWER, keywords=()), "hero"
    )

    assert weapons_on(game, hero) == ()
    assert may_attach_weapon(game, hero, _weapon("katana")) is True


def test_a_follower_is_not_held_back_by_a_weapon_the_personality_already_carries():
    """The Weapon count is a rule about Weapons. Applying it to every attachment would stop a
    Personality holding a katana from ever taking a Follower."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))
    attached(game, _weapon("katana"), "hero")

    assert equip_targets(game, attachment("ashigaru", keywords=("Follower",))) == (hero,)
    assert equip_targets(game, _weapon("wakizashi")) == ()


def _weapon_print(*, two_handed: bool = False) -> AttachmentPrint:
    """The template a card creates a Weapon from: what the Weapon rules have to judge before
    there is a card to ask."""
    keywords = ("Weapon", "Two-Handed") if two_handed else ("Weapon",)
    return AttachmentPrint(
        name="Created Sword",
        side=Side.FATE,
        printed_id="created_sword",
        attachment_type=AttachmentType.ITEM,
        keywords=keywords,
        force_modifier=2,
    )


def test_a_created_weapon_answers_to_the_same_limit_as_a_drawn_one():
    """The rule is about the Personality's hands, not about where the Weapon came from, so a card
    that creates one has to be judged before it exists."""
    game = two_seat_game()
    free = put_in_play(game, personality("free"))
    put_in_play(game, personality("laden"))
    attached(game, _weapon("katana"), "laden")

    assert creation_targets(game, P1, _weapon_print()) == (free,)


def test_a_created_weapon_cannot_join_a_two_handed_one_even_for_a_kensai():
    """The Kensai's second slot is open, and Two-Handed exclusivity closes it anyway (CR,
    Two-Handed): the branch a one-Weapon limit alone would never reach."""
    game = two_seat_game()
    kensai = put_in_play(game, personality("kensai", keywords=("Kensai",)))
    attached(game, _weapon("no_dachi", two_handed=True), "kensai")

    assert effective_weapon_limit(game, kensai) == 2
    assert creation_targets(game, P1, _weapon_print()) == ()


def test_a_created_follower_is_not_held_back_by_a_weapon():
    """A Follower answers to neither Weapon rule, however full the Personality's hands are."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))
    attached(game, _weapon("katana"), "hero")
    ashigaru = AttachmentPrint(
        name="Ashigaru",
        side=Side.FATE,
        printed_id="ashigaru_sote",
        attachment_type=AttachmentType.FOLLOWER,
        force=1,
    )

    assert creation_targets(game, P1, ashigaru) == (hero,)


def test_a_personalitys_own_text_refuses_what_will_not_attach_to_him():
    game = two_seat_game()
    picky = put_in_play(game, personality("picky", printed_id="refusing_probe"))
    plain = put_in_play(game, personality("plain"))
    sword = _weapon("sword")

    @attach_restriction("refusing_probe")
    def _refuses_weapons(game_, personality_, card):
        return keywords.WEAPON not in card.keywords

    try:
        assert may_attach(game, picky, sword) is False
        assert may_attach(game, plain, sword) is True
        assert creation_targets(game, P1, _weapon_print()) == (plain,)
    finally:
        ATTACH_RESTRICTIONS.pop("refusing_probe", None)


def test_a_creation_can_be_narrowed_to_the_keyword_the_card_names():
    """ "Your target Samurai Personality" is how half the creating cards read, so the filter belongs
    beside the attachment rules rather than spelled out at each of them."""
    game = two_seat_game()
    samurai = put_in_play(game, personality("samurai", keywords=("Samurai",)))
    put_in_play(game, personality("courtier", keywords=("Courtier",)))

    assert creation_targets(game, P1, _weapon_print(), keyword="Samurai") == (samurai,)
    assert len(creation_targets(game, P1, _weapon_print())) == 2


def test_a_narrowed_creation_still_answers_to_the_weapon_rules():
    """The keyword narrows the Personalities, but it does not excuse one from the rules that decide
    whether the Weapon fits."""
    game = two_seat_game()
    laden = put_in_play(game, personality("laden", keywords=("Samurai",)))
    attached(game, _weapon("katana"), "laden")

    assert laden not in creation_targets(game, P1, _weapon_print(), keyword="Samurai")


def test_a_narrowed_creation_reads_a_keyword_the_card_grants_itself():
    """The filter goes through effective keywords, so a Personality who is a Samurai only by his own
    ability is as good a target as one who prints it."""
    game = two_seat_game()
    granted = put_in_play(game, personality("ronin", printed_id="samurai_probe"))

    assert creation_targets(game, P1, _weapon_print(), keyword="Samurai") == ()

    @keyword_grant("samurai_probe")
    def _grants_samurai(game, granting, card):
        return ("Samurai",) if card is granting else ()

    try:
        assert creation_targets(game, P1, _weapon_print(), keyword="Samurai") == (granted,)
    finally:
        KEYWORD_GRANTS.pop("samurai_probe", None)


def test_a_creation_only_reaches_its_own_seats_personalities():
    game = two_seat_game()
    mine = put_in_play(game, personality("mine"))
    put_in_play(game, personality("theirs", owner=PlayerId.P2))

    assert creation_targets(game, P1, _weapon_print()) == (mine,)


def test_an_effect_can_raise_the_limit_like_any_other_characteristic():
    """What modeling the limit as a number buys: an Event granting an extra Weapon is a modifier,
    not a second exception baked beside Kensai."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))
    attached(game, _weapon("katana"), "hero")
    assert may_attach_weapon(game, hero, _weapon("wakizashi")) is False

    game.ongoing.append(
        Modifier("event", hero.id, Stat.WEAPON_LIMIT, 1, Duration.UNTIL_END_OF_TURN)
    )

    assert effective_weapon_limit(game, hero) == 2
    assert may_attach_weapon(game, hero, _weapon("wakizashi")) is True


def test_attaching_as_an_effect_costs_nothing_and_asks_nothing():
    """The distinction the CR draws: an effect that "attaches" reaches the same board as the Equip
    action without its cost, its timing or its legality. Collapsing the two would silently charge
    gold for every card that says "attach"."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))
    katana = attachment("katana", keywords=("Weapon",))
    game.table.zones[ZoneKey(P1, ZoneRole.HAND)].add(katana)
    game.table.cards_by_id[katana.id] = katana
    gold_before = dict(game.gold)

    events = AttachCard(katana.id, hero.id).perform(game)

    assert game.table.units == {katana.id: hero.id}
    assert katana in game.table.battlefield.cards
    assert game.gold == gold_before
    assert [event.card_id for event in events] == [katana.id]


def _katana_in_hand() -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, personality("hero"))
    put_in_play(state, holding("mine", gold_production=2))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, attachment("katana", gold_cost=2)))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_an_equip_resolves_its_attach_as_the_actions_own_effect():
    session = _katana_in_hand()

    session.act(P1, Equip("katana"))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("hero",)))

    game = session.game
    assert game.table.units == {"katana": "hero"}
    assert not game.announced_cards
    arrived = EnteredPlay("katana", from_hand=True, equipped=True)
    assert answered_action(game).did(EnteredPlay) == (arrived,)


def test_a_negated_equip_discards_the_attachment_and_keeps_the_gold():
    session = _katana_in_hand()
    game = session.game
    game.ongoing.append(Negation("ring", END_OF_TURN, effect_kind=AttachCard))

    session.act(P1, Equip("katana"))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("hero",)))

    discard = game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
    assert [card.id for card in discard] == ["katana"]
    assert not game.table.units
    assert not game.announced_cards
    assert game.table.cards_by_id["mine"].bowed


def test_a_negation_naming_the_attachment_as_a_source_leaves_its_equip():
    session = _katana_in_hand()
    game = session.game
    game.ongoing.append(Negation("ring", END_OF_TURN, source_kind=AttachmentPrint))

    session.act(P1, Equip("katana"))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("hero",)))

    assert game.table.units == {"katana": "hero"}


def test_a_question_asked_of_an_equips_invest_is_answered_before_its_cost_is_asked_for(reacting):
    state = TableState.empty_two_seat()
    put_in_play(state, personality("hero", printed_id="invested_watcher_probe"))
    put_in_play(state, holding("mine", gold_production=3))
    katana = attachment("katana", printed_id="invest_equip_probe", gold_cost=2)
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, katana))

    def _ask(ctx):
        return [AskOption(P1, ("yes", "no"), "Bow?", "invested_question", ctx.card.id)]

    def _answer(game, node, source_id, chosen, seat):
        return [Bow(source_id)] if chosen == ("yes",) else []

    reacting(Invested, "invested_watcher_probe", _ask)
    register_invest("invest_equip_probe", InvestAbility((1,), lambda game, source, invested: []))

    try:
        with probe_resolver("invested_question", _answer):
            session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
            session.act(P1, Equip("katana", invest=True))
            assert isinstance(session.game.pending, ChooseOption)

            session.submit(P1, DecisionResponse(("yes",)))
            pending = session.game.pending
            assert isinstance(pending, ChoosePayment) and pending.amount == 3

            pay(session, P1)
            session.submit(P1, DecisionResponse(("hero",)))
    finally:
        _INVEST.pop("invest_equip_probe", None)

    game = session.game
    assert game.table.units == {"katana": "hero"}
    assert game.table.cards_by_id["hero"].bowed
    assert game.pending is None


def test_a_face_down_card_attached_from_out_of_play_arrives_face_up():
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))
    katana = register(game.table, attachment("katana"))
    katana.turn_face_down()

    AttachCard(katana.id, hero.id).perform(game)

    assert katana.face_up
    assert game.table.units == {katana.id: hero.id}


def test_attaching_a_card_already_in_play_moves_it_without_re_entering():
    """A card changing units has not entered play, so nothing may react as though it had."""
    game = two_seat_game()
    first = put_in_play(game, personality("first"))
    second = put_in_play(game, personality("second"))
    katana = attached(game, attachment("katana", keywords=("Weapon",)), "first")

    events = AttachCard(katana.id, second.id).perform(game)

    assert game.table.units == {katana.id: second.id}
    assert events == []
    assert first is not None  # the old host keeps its place on the board


def test_attaching_ignores_the_weapon_limit_that_equip_enforces():
    """`AttachCard` is the mechanical result, not the procedure: the restrictions live in Equip's
    legality, so an effect reaching past it is doing what the card told it to."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero"))
    attached(game, attachment("first", keywords=("Weapon",)), "hero")
    second = attachment("second", keywords=("Weapon",))
    game.table.cards_by_id[second.id] = second
    game.table.zones[ZoneKey(P1, ZoneRole.HAND)].add(second)
    assert may_attach_weapon(game, hero, second) is False

    AttachCard(second.id, hero.id).perform(game)

    assert game.table.units == {"first": hero.id, "second": hero.id}


def _spell(card_id: str = "spell"):
    return attachment(card_id, attachment_type=AttachmentType.SPELL)


def test_a_spell_attaches_to_a_shugenja():
    game = two_seat_game()
    caster = put_in_play(game, personality("caster", keywords=("Shugenja",)))

    assert may_attach(game, caster, _spell())


def test_a_spell_refuses_a_personality_who_is_no_shugenja():
    """'They will only attach to a Shugenja Personality' (CR, Spell): a rule about the Spell
    card type, so no card has to print it and every Spell answers to it."""
    game = two_seat_game()
    bushi = put_in_play(game, personality("bushi", keywords=("Bushi",)))

    assert not may_attach(game, bushi, _spell())


def test_a_granted_shugenja_keyword_lets_the_spell_attach():
    """The rule reads the keyword off the board rather than off the print, so a Personality another
    card has made a Shugenja may be enchanted."""
    game = two_seat_game()
    bushi = put_in_play(
        game, personality("bushi", printed_id="shugenja_probe", keywords=("Bushi",))
    )

    assert not may_attach(game, bushi, _spell())

    @keyword_grant("shugenja_probe")
    def _grants_shugenja(card, me, opponents):
        return ("Shugenja",)

    try:
        assert may_attach(game, bushi, _spell())
    finally:
        KEYWORD_GRANTS.pop("shugenja_probe", None)


def test_an_item_is_indifferent_to_shugenja():
    """The Spell rule is about the card type, so an Item hangs on anyone."""
    game = two_seat_game()
    bushi = put_in_play(game, personality("bushi", keywords=("Bushi",)))

    assert may_attach(game, bushi, attachment("boots"))


def test_only_an_attachment_typed_spell_is_a_spell():
    """The type lives on the print and only attachments carry one, so a Personality has to answer
    False rather than raise on the missing attribute."""
    game = two_seat_game()
    spell = put_in_play(game, attachment("scroll", owner=P1, attachment_type=AttachmentType.SPELL))
    item = put_in_play(game, attachment("blade", owner=P1, attachment_type=AttachmentType.ITEM))
    person = put_in_play(game, personality("shiba", owner=P1))

    assert is_spell(spell)
    assert not is_spell(item)
    assert not is_spell(person)


def test_only_a_shugenja_may_cast_spells():
    game = two_seat_game()
    shugenja = put_in_play(game, personality("isawa", owner=P1, keywords=(keywords.SHUGENJA,)))
    bushi = put_in_play(game, personality("hida", owner=P1))

    assert may_cast_spells(game, shugenja)
    assert not may_cast_spells(game, bushi)


def test_a_spell_has_a_caster_only_while_it_hangs_on_one():
    """A Spell attached to a Personality who cannot cast it is the case that matters: it is in play
    and on a unit, and still has no caster."""
    game = two_seat_game()
    put_in_play(game, personality("isawa", owner=P1, keywords=(keywords.SHUGENJA,)))
    put_in_play(game, personality("hida", owner=P1))
    cast = attached(
        game, attachment("held", owner=P1, attachment_type=AttachmentType.SPELL), "isawa"
    )
    stray = attached(
        game, attachment("loose", owner=P1, attachment_type=AttachmentType.SPELL), "hida"
    )
    unattached = put_in_play(
        game, attachment("free", owner=P1, attachment_type=AttachmentType.SPELL)
    )

    assert has_caster(game, cast)
    assert not has_caster(game, stray)
    assert not has_caster(game, unattached)


OPEN_PROBE = "equips_from_discard_open_probe"
SHUT_PROBE = "equips_from_discard_shut_probe"


@pytest.fixture
def discard_permissions():
    equips_from_discard(OPEN_PROBE)(lambda game, card: True)
    equips_from_discard(SHUT_PROBE)(lambda game, card: False)
    yield
    EQUIPS_FROM_DISCARD.pop(OPEN_PROBE)
    EQUIPS_FROM_DISCARD.pop(SHUT_PROBE)


def _follower_in_the_discard_pile(printed_id: str) -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, personality("hero"))
    put_in_play(state, holding("mine", gold_production=2))
    follower = attachment(
        "monks", printed_id=printed_id, attachment_type=AttachmentType.FOLLOWER, gold_cost=2
    )
    state.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(register(state, follower))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


@pytest.mark.usefixtures("discard_permissions")
@pytest.mark.parametrize(
    ("printed_id", "offered"),
    [(OPEN_PROBE, True), (SHUT_PROBE, False), ("plain_follower", False)],
    ids=["its_text_opens_the_pile", "its_text_holds_it_shut", "no_such_text"],
)
def test_equip_reaches_the_discard_pile_only_where_the_card_says_so(printed_id, offered):
    session = _follower_in_the_discard_pile(printed_id)

    assert (Equip("monks") in session.legal_actions(P1)) is offered


@pytest.mark.usefixtures("discard_permissions")
def test_equipping_from_the_discard_pile_pays_and_attaches_but_is_not_from_hand():
    session = _follower_in_the_discard_pile(OPEN_PROBE)

    session.act(P1, Equip("monks"))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("hero",)))

    game = session.game
    assert attached_to(game, game.table.cards_by_id["monks"]).id == "hero"
    assert game.table.cards_by_id["mine"].bowed
    assert EnteredPlay("monks", from_hand=False, equipped=True) in game.turn_events


@pytest.mark.usefixtures("discard_permissions")
def test_a_negated_equip_from_the_discard_pile_leaves_the_card_in_the_pile():
    session = _follower_in_the_discard_pile(OPEN_PROBE)
    game = session.game
    game.ongoing.append(Negation("ring", END_OF_TURN, effect_kind=AttachCard))

    session.act(P1, Equip("monks"))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("hero",)))

    discard = game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
    assert [card.id for card in discard] == ["monks"]
    assert not game.table.units
    assert game.pending is None


def test_a_discounted_equip_charges_less_and_may_join_only_the_personality_granting_it():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("hero"))
    put_in_play(state, personality("patron", printed_id="discount_probe"))
    put_in_play(state, holding("mine", gold_production=3))
    sword = register(state, attachment("sword", gold_cost=3))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(sword)

    @equip_discount("discount_probe")
    def _one_less(game, personality_, card):
        return 1

    try:
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        legal = session.legal_actions(P1)
        assert Equip("sword") in legal and Equip("sword", discount=1) in legal

        session.act(P1, Equip("sword", discount=1))
        assert session.game.pending.amount == 2
        pay(session, P1)
        assert session.game.pending.candidates == ("patron",)
        session.submit(P1, DecisionResponse(("patron",)))

        assert attached_to(session.game, session.game.table.cards_by_id["sword"]).id == "patron"
        assert session.log.replay() == session.game
    finally:
        EQUIP_DISCOUNTS.pop("discount_probe", None)


def test_only_the_discounted_equip_is_offered_when_the_full_price_is_out_of_reach():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("patron", printed_id="discount_probe"))
    put_in_play(state, holding("mine", gold_production=2))
    sword = register(state, attachment("sword", gold_cost=3))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(sword)

    @equip_discount("discount_probe")
    def _one_less(game, personality_, card):
        return 1

    try:
        equips = [
            action
            for action in EngineSession.start(
                state, P1, ruleset=ruleset.SHATTERED_EMPIRE
            ).legal_actions(P1)
            if isinstance(action, Equip)
        ]
        assert equips == [Equip("sword", discount=1)]
    finally:
        EQUIP_DISCOUNTS.pop("discount_probe", None)
