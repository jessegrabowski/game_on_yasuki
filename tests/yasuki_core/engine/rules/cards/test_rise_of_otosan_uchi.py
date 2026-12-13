from contextlib import contextmanager

import pytest

from yasuki_core.engine.rules.rulebook.recruit import RECRUIT, RECRUIT_WITH_INVEST
from yasuki_core.engine.players import PlayerId, Rulebook
from yasuki_core.engine.rules import legality
from yasuki_core.engine.rules.abilities.registry import ability_for
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming
from yasuki_core.engine.rules.vocabulary.actions import (
    ActivateAbility,
    Pass,
    PlayInterrupt,
)
from yasuki_core.engine.rules.cards.rise_of_otosan_uchi import (
    CAVALRY_FOLLOWER,
    HORROR,
    COURTIER,
    EXPENDABLE_SERVANT,
    LION_ANCESTOR,
    SATO_RESHUFFLE,
    SATO_TAKE,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseAmount,
    ChooseCards,
    ChooseNextTrigger,
    ChooseOption,
    Confirm,
    DecisionResponse,
    focus_token,
)
from yasuki_core.engine.rules.units.membership import attachments_of
from yasuki_core.engine.rules.stats.card_values import effective_chi, effective_force
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.rules.gold.cost import effective_gold_cost
from yasuki_core.engine.rules.vocabulary.game_events import BattleResolved, Dishonored, EnteredPlay
from yasuki_core.engine.rules.rulebook.favor_payment import favor_payment_options
from yasuki_core.engine.rules.abilities.idioms import PITCH
from yasuki_core.engine.rules.effects import (
    Bow,
    CreateToken,
    GrantNegation,
    Destroy,
    DiscardFromHand,
    Fear,
    Move,
    Straighten,
    TakeFavor,
    Discard,
    DrawCard,
    GainHonor,
    GrantModifier,
    Simultaneously,
)
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.triggers import enforce_state_based_actions, fire, resolve_effects
from yasuki_core.engine.rules.board.clans import card_alignments, seat_alignments
from yasuki_core.engine.replay.game_log import replay
from yasuki_core.engine.rules.projection import project
from yasuki_core import ruleset
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import DeckKey, Location, TableState, ZoneKey, ZoneRole, location_of
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Element, Side
from yasuki_core.game_pieces.prints import AttachmentPrint, FatePrint, RingPrint

from yasuki_core.engine import ops
from yasuki_core.engine.rules.stats.province_strength import effective_province_strength
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Modifier, Negation, Stat
from yasuki_core.engine.rules.vocabulary.actions import DeclareAttack, PlayStrategy
from yasuki_core.game_pieces.constants import AttachmentType
from yasuki_core.game_pieces.prints import ActionPrint

from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.abilities.model import Ability, itself
from yasuki_core.engine.rules.board.counts_as import Asking, counts_as
from yasuki_core.engine.rules.board.queries import has_keyword, personalities_in_play
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.turn.structure import END_OF_TURN, Boundary, Moment, Phase, RoundKind
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment
from tests.yasuki_core.engine.rules.conftest import probe_ability
from tests.yasuki_core.engine.rules.test_interrupts import (
    COURAGE_DOWN,
    DEFENDER,
    _discard_to_interrupt,
    _fear_announced,
)
from tests.yasuki_core.engine.rules.duel.conftest import (
    CHALLENGE_ABILITY,
    CHALLENGE_PROBE,
)
from yasuki_core.engine.rules.units.composition import followers_of
from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    combat_segment,
    end_phase,
    end_turn,
    focus_card,
    holding,
    fate_card,
    pay,
    personality,
    province_card,
    put_in_play,
    register,
    sensei,
    stronghold,
    token_template,
    two_seat_game,
)

P1, P2 = PlayerId.P1, PlayerId.P2


def _panda_game(fate_cards: int = 2, *, dynasty: tuple[str, ...] = ()) -> EngineSession:
    """A session with Blessings of the Red Panda Spirit face-up in P1's Province and a stocked Fate
    deck for each seat, so both have something to draw. ``dynasty`` stocks P1's Dynasty deck. It is
    empty by default so a test that does not care about the refill sees no card arrive."""
    state = TableState.empty_two_seat()
    province_card(
        state,
        "panda",
        printed_id="blessings_of_the_red_panda_spirit",
        name="Blessings of the Red Panda Spirit",
    )
    for card_id in dynasty:
        state.decks[DeckKey(P1, Side.DYNASTY)].cards.append(
            register(state, holding(card_id, owner=P1))
        )
    for seat in (P1, P2):
        state.decks[DeckKey(seat, Side.FATE)].cards = [
            register(
                state,
                L5RCard.of(
                    FatePrint,
                    id=f"{seat.name}-f{i}",
                    printed_id=f"{seat.name}-f{i}",
                    name="F",
                    side=Side.FATE,
                    owner=seat,
                ),
            )
            for i in range(fate_cards)
        ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _hand(session, seat) -> list[str]:
    return [c.id for c in session.game.table.zones[ZoneKey(seat, ZoneRole.HAND)].cards]


def _honor(session, seat) -> int:
    return session.game.table.seats[seat].honor


def test_it_is_offered_from_its_province():
    session = _panda_game()
    assert ActivateAbility("panda") in session.legal_actions(P1)


def test_every_seat_gains_at_once_then_every_seat_draws_at_once():
    # CR, Timing Conflicts: "each step of each procedure takes place simultaneously, in parallel".
    game = _panda_game().game
    panda = game.table.cards_by_id["panda"]

    gains, draws, _ = ability_for(game, panda, None).effects(game, panda, panda)

    assert gains == Simultaneously((GainHonor(P1, 1), GainHonor(P2, 1)))
    assert draws == Simultaneously((DrawCard(P1), DrawCard(P2)))


def test_every_seat_gains_honor_and_draws_not_just_the_controller():
    """ "Each player gains 1 Honor and draws a card": the opponent benefits too, the card's
    whole character and the easiest half to leave out."""
    session = _panda_game()
    before = {seat: (_honor(session, seat), len(_hand(session, seat))) for seat in (P1, P2)}

    session.act(P1, ActivateAbility("panda"))

    for seat in (P1, P2):
        honor, hand = before[seat]
        assert _honor(session, seat) == honor + 1
        assert len(_hand(session, seat)) == hand + 1


def test_it_asks_whether_to_keep_the_event_rather_than_offering_it_as_a_target():
    session = _panda_game()
    session.act(P1, ActivateAbility("panda"))

    pending = session.game.pending
    assert isinstance(pending, Confirm)
    assert pending.prompt() == (
        "Shuffle Blessings of the Red Panda Spirit into your Dynasty deck instead of discarding it?"
    )


def test_answering_yes_shuffles_the_event_back_into_the_dynasty_deck():
    """With the Dynasty deck otherwise empty the Event is the only card in it, so the refill of the
    Province it just left draws it straight back, face-down."""
    session = _panda_game()
    session.act(P1, ActivateAbility("panda"))
    session.submit(P1, DecisionResponse(("panda",)))

    discard = session.game.table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)]
    province = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)]
    assert "panda" not in {card.id for card in discard.cards}
    assert [card.id for card in province.cards] == ["panda"]
    assert not province.cards[0].face_up


def test_answering_no_discards_the_event():
    """The Event is spent either way. Only its destination differs."""
    session = _panda_game()
    session.act(P1, ActivateAbility("panda"))
    session.submit(P1, DecisionResponse(()))

    deck = session.game.table.decks[DeckKey(P1, Side.DYNASTY)]
    discard = session.game.table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)]
    assert "panda" in {card.id for card in discard.cards}
    assert "panda" not in {card.id for card in deck.cards}


def test_the_province_refills_when_the_event_is_discarded():
    session = _panda_game(dynasty=("next-card",))
    session.act(P1, ActivateAbility("panda"))
    session.submit(P1, DecisionResponse(()))

    province = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)]
    assert [card.id for card in province.cards] == ["next-card"]
    assert not province.cards[0].face_up


def test_the_province_refills_when_the_event_is_shuffled_back_instead():
    """The refill follows the Event leaving the Province, so the shuffle-back branch refills too.
    Which card arrives is not asserted: the Event is in the shuffled deck it refills from and may
    be the one drawn."""
    session = _panda_game(dynasty=("next-card",))
    session.act(P1, ActivateAbility("panda"))
    session.submit(P1, DecisionResponse(("panda",)))

    province = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)]
    assert len(province.cards) == 1
    assert not province.cards[0].face_up  # never the face-up Event, still there to use again


def test_using_the_blessing_replays_to_the_same_state():
    session = _panda_game()
    session.act(P1, ActivateAbility("panda"))
    session.submit(P1, DecisionResponse(("panda",)))
    assert replay(session.log) == session.game


def test_it_cannot_be_backed_out_of_once_the_opponent_has_been_given_something():
    """Every other modeled card emits at its own owner, so this is the only one whose abort can
    reach across the table, and it must not. P2 has seen the card it drew, and taking the card back
    does not take back the seeing."""
    session = _panda_game()
    session.act(P1, ActivateAbility("panda"))
    assert (_honor(session, P2), len(_hand(session, P2))) == (1, 1)  # the gift landed
    drawn = _hand(session, P2)[0]

    assert session.abort(P1) is False
    with pytest.raises(ValueError, match="nothing left to unwind"):
        session.cancel(P1)

    assert _honor(session, P2) == 1  # still theirs
    assert _hand(session, P2) == [drawn]
    assert isinstance(session.game.pending, Confirm)  # and the question is still owed


# --- Against the Darkness ---


@contextmanager
def _against_the_darkness_duel(*, challenger_chi: int):
    """A duel between P1's challenger and P2's rival, with Against the Darkness the only card P1
    focuses and one plain card for P2, so the focusing ends with both revealed.

    A context manager because the challenge comes from a probe ability, which has to stay
    registered for a replay of the tape to find it.
    """
    state = TableState.empty_two_seat()
    put_in_play(
        state, personality("challenger", owner=P1, chi=challenger_chi, printed_id=CHALLENGE_PROBE)
    )
    put_in_play(state, personality("rival", owner=P2, chi=3))
    for card in (
        focus_card("darkness", P1, 3, printed_id="against_the_darkness"),
        focus_card("P2-plain", P2, 1),
    ):
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P1, ActivateAbility("challenger"))
        session.submit(P1, DecisionResponse(("rival",)))
        session.submit(P2, DecisionResponse((focus_token("P2-plain"),)))
        session.submit(P1, DecisionResponse((focus_token("darkness"),)))
        yield session


@pytest.mark.parametrize("challenger_chi", [9, 1], ids=["would have won", "would have lost"])
def test_against_the_darkness_makes_both_personalities_lose(challenger_chi):
    # Whatever the totals come to, so the parametrize runs it from both sides of the comparison.
    with _against_the_darkness_duel(challenger_chi=challenger_chi) as session:
        outcome = session.game.duel.outcome
        assert outcome.winners == ()
        assert set(outcome.losers) == {P1, P2}


def test_against_the_darkness_records_the_totals_it_overrode():
    # Cards and the duel panel read the totals either way, so overriding who lost must not blank
    # what each side reached.
    with _against_the_darkness_duel(challenger_chi=9) as session:
        assert session.game.duel.outcome.totals == {P1: 9 + 3, P2: 3 + 1}


def test_against_the_darkness_gains_its_honor_for_a_duel_that_resolved():
    with _against_the_darkness_duel(challenger_chi=9) as session:
        assert session.game.table.seats[P1].honor == 2
        assert session.game.table.seats[P2].honor == 0


def test_a_duel_ended_early_leaves_nothing_held_for_its_end():
    # Against the Darkness holds its Honor for the duel's end and Relentless ends the duel from the
    # same Focus Effect step. Asserted on the containers a leak would sit in rather than on the
    # Honor staying at zero, which is also true of a consequence merely held and never dropped.
    state = TableState.empty_two_seat()
    put_in_play(state, personality("challenger", owner=P1, chi=3, printed_id=CHALLENGE_PROBE))
    put_in_play(state, personality("rival", owner=P2, chi=3))
    for card in (
        focus_card("darkness", P1, 3, printed_id="against_the_darkness"),
        focus_card("quit", P1, 2, printed_id="relentless"),
        focus_card("P2-a", P2, 1),
        focus_card("P2-b", P2, 1),
    ):
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P1, ActivateAbility("challenger"))
        session.submit(P1, DecisionResponse(("rival",)))
        session.submit(P2, DecisionResponse((focus_token("P2-a"),)))
        session.submit(P1, DecisionResponse((focus_token("darkness"),)))
        session.submit(P2, DecisionResponse((focus_token("P2-b"),)))
        session.submit(P1, DecisionResponse((focus_token("quit"),)))
        # The active player orders the two Focus Effects, and Relentless goes first.
        session.submit(session.game.pending.seat, DecisionResponse(("quit",)))

        assert session.game.duel.outcome.totals == {}
        assert session.game.delayed == []
        assert session.game.ongoing == []
        assert session.game.table.seats[P1].honor == 0


def test_against_the_darkness_replays_to_the_same_board():
    with _against_the_darkness_duel(challenger_chi=9) as session:
        assert replay(session.log).table == session.game.table


def _against_the_darkness_battle(*, attacker: PlayerId = P1) -> EngineSession:
    """A battle with a Shadowlands Personality on each side, a clean Personality beside P1's, and
    Against the Darkness in P1's hand."""
    cards = [
        personality("oni", owner=P1, force=3, keywords=(keywords.SHADOWLANDS,)),
        personality("clean", owner=P1, force=3),
        personality("beast", owner=P2, force=3, keywords=(keywords.SHADOWLANDS,)),
    ]
    held = [
        L5RCard.of(
            FatePrint,
            id="darkness_card",
            name="Against the Darkness",
            side=Side.FATE,
            owner=P1,
            printed_id="against_the_darkness",
            focus=3,
        )
    ]
    mine, theirs = {"oni": 0, "clean": 0}, {"beast": 0}
    if attacker is P1:
        return combat_segment(cards, mine, theirs, in_hand=held)
    return combat_segment(cards, theirs, mine, attacker=P2, in_hand=held, defender_passes=False)


def _shadowlands_follower(session: EngineSession, card_id: str, on: str, *, tainted: bool) -> None:
    follower = attachment(
        card_id,
        attachment_type=AttachmentType.FOLLOWER,
        owner=session.game.table.cards_by_id[on].owner,
        force=2,
        keywords=(keywords.SHADOWLANDS,) if tainted else (),
    )
    attached(session.game, follower, on)


def test_against_the_darkness_weakens_every_shadowlands_card_at_the_battlefield():
    # "All ... at this battlefield" names no controller, so both armies lose Force, and a card
    # without the keyword is left alone.
    session = _against_the_darkness_battle()
    _shadowlands_follower(session, "ashigaru", "oni", tainted=True)
    _shadowlands_follower(session, "guard", "clean", tainted=False)

    session.act(P1, PlayStrategy("darkness_card"))

    cards = session.game.table.cards_by_id
    assert effective_force(session.game, cards["oni"]) == 2
    assert effective_force(session.game, cards["beast"]) == 2
    assert effective_force(session.game, cards["ashigaru"]) == 1
    assert effective_force(session.game, cards["clean"]) == 3
    assert effective_force(session.game, cards["guard"]) == 2


def _hand_ids(session: EngineSession, seat: PlayerId) -> set[str]:
    return {card.id for card in session.game.table.zones[ZoneKey(seat, ZoneRole.HAND)].cards}


def test_against_the_darkness_returns_itself_to_hand_for_the_defender():
    session = _against_the_darkness_battle(attacker=P2)

    session.act(P1, PlayStrategy("darkness_card"))
    while session.game.attack is not None and not session.game.game_over:
        session.act(session.game.round.priority, Pass())

    assert "darkness_card" in _hand_ids(session, P1)


def test_against_the_darkness_stays_discarded_for_the_attacker():
    session = _against_the_darkness_battle()

    session.act(P1, PlayStrategy("darkness_card"))
    while session.game.attack is not None and not session.game.game_over:
        session.act(session.game.round.priority, Pass())

    assert "darkness_card" not in _hand_ids(session, P1)


# --- Bound in Blood ---


def _blood_game(*, bodies=(("acolyte", 3, 2), ("novice", 2, 1)), gold_production=12, mishime=False):
    """The Spell on a Shugenja, with ``bodies`` of (id, gold cost, chi) to bind besides him, and
    Mishime Sensei's two Gold off Maho Spells when ``mishime``."""
    game = two_seat_game()
    token_template(
        game,
        HORROR,
        name="Horror",
        card_type="Personality",
        keywords=("Horror", "Nonhuman", "Shadowlands"),
    )
    put_in_play(game, stronghold(P1, gold_production=gold_production))
    put_in_play(game, personality("shugenja", force=1, chi=4, keywords=("Shugenja",)))
    for card_id, gold_cost, chi in bodies:
        put_in_play(game, personality(card_id, force=1, chi=chi, gold_cost=gold_cost))
    spell = attachment(
        "spell",
        printed_id="bound_in_blood",
        attachment_type=AttachmentType.SPELL,
        keywords=("Maho", "Shadowlands"),
    )
    attached(game, spell, "shugenja")
    if mishime:
        put_in_play(game, sensei(P1, printed_id="mishime_sensei", keywords=("Maho", "Shadowlands")))
    return EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _horror_of(session):
    return next(card for card in session.game.table.battlefield.cards if card.is_token)


def test_bound_in_blood_offers_two_gold_for_every_body_it_could_take():
    """Nothing smaller is on the table: an amount that buys no Personality could not be announced
    (CR, Good Faith), and the offer stops at the Personalities the seat actually has."""
    session = _blood_game()

    session.act(P1, ActivateAbility("spell"))

    assert isinstance(session.game.pending, ChooseAmount)
    assert session.game.pending.candidates == ("2", "4", "6")  # the Shugenja counts as a third


def test_the_offer_stops_at_four_however_many_could_be_bound():
    """Four is the card's own ceiling, so a sixth Personality adds nothing to spend Gold on."""
    session = _blood_game(
        bodies=(("a", 1, 1), ("b", 1, 1), ("c", 1, 1), ("d", 1, 1), ("e", 1, 1)),
        gold_production=30,
    )

    session.act(P1, ActivateAbility("spell"))

    assert session.game.pending.candidates == ("2", "4", "6", "8")


def test_the_offer_stops_at_what_the_seat_can_raise():
    """Five Gold reaches four but not six, so the third body is not on the table to be priced."""
    session = _blood_game(gold_production=5)  # the two bodies and the Shugenja make three

    session.act(P1, ActivateAbility("spell"))

    assert session.game.pending.candidates == ("2", "4")


def test_a_discount_raises_what_the_seat_can_declare():
    session = _blood_game(gold_production=5, mishime=True)  # six declared costs four

    session.act(P1, ActivateAbility("spell"))

    assert session.game.pending.candidates == ("2", "4", "6")


def test_a_discount_lowers_the_payment_but_not_the_bodies_it_buys():
    """The card reads the declared amount, as Recruit matches the Gold Cost before its surcharge
    (CR, Recruit)."""
    session = _blood_game(mishime=True)

    session.act(P1, ActivateAbility("spell"))
    session.submit(P1, DecisionResponse(("6",)))
    assert session.game.pending.amount == 4
    pay(session, P1)

    assert session.game.pending.maximum == 3


def test_a_declared_amount_the_discount_covers_asks_for_no_payment():
    session = _blood_game(mishime=True)

    session.act(P1, ActivateAbility("spell"))
    session.submit(P1, DecisionResponse(("2",)))

    assert session.game.pending.maximum == 1
    assert session.game.gold[P1] == 0


def test_bound_in_blood_measures_the_horror_against_what_it_bound():
    session = _blood_game()

    session.act(P1, ActivateAbility("spell"))
    session.submit(P1, DecisionResponse(("4",)))  # four Gold binds two
    pay(session, P1)  # bow the Stronghold to pay
    session.submit(P1, DecisionResponse(("acolyte", "novice")))

    game = session.game
    horror = _horror_of(session)
    assert effective_gold_cost(game, horror) == 5  # their three and two
    assert effective_force(game, horror) == 3  # their Chi, two and one
    assert effective_chi(game, horror) == 2  # one for each bound


def test_the_bound_are_banished_and_the_spell_destroyed():
    session = _blood_game()

    session.act(P1, ActivateAbility("spell"))
    session.submit(P1, DecisionResponse(("4",)))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("acolyte", "novice")))

    game = session.game
    banished = game.table.zones[ZoneKey(P1, ZoneRole.DYNASTY_BANISH)]
    assert {card.id for card in banished.cards} == {"acolyte", "novice"}
    assert game.table.cards_by_id["spell"] not in game.table.battlefield.cards


def test_every_personality_bound_is_a_target_of_the_action():
    session = _blood_game()

    session.act(P1, ActivateAbility("spell"))
    session.submit(P1, DecisionResponse(("4",)))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("acolyte", "novice")))

    assert session.game.action_targets == ("acolyte", "novice")


def test_a_negation_of_the_spells_actions_binds_no_one():
    """The Horror, the banishing and the Spell's destruction are the action's effects, not its
    cost, so a negation of the effects of actions from Spells reaches all of them (CR, Effects)."""
    session = _blood_game()
    session.game.ongoing.append(Negation("ward", END_OF_TURN, source_kind=AttachmentPrint))

    session.act(P1, ActivateAbility("spell"))
    session.submit(P1, DecisionResponse(("4",)))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("acolyte", "novice")))

    battlefield = {card.id for card in session.game.table.battlefield.cards}
    assert {"acolyte", "novice", "spell"} <= battlefield


def test_the_amount_settles_how_many_may_be_bound():
    """The count is priced, not chosen: two Gold binds exactly one."""
    session = _blood_game()

    session.act(P1, ActivateAbility("spell"))
    session.submit(P1, DecisionResponse(("2",)))
    pay(session, P1)

    assert session.game.pending.maximum == 1


def test_bound_in_blood_is_withheld_when_no_amount_buys_a_body():
    """A Stronghold making one Gold cannot reach the two a single Personality costs."""
    session = _blood_game(gold_production=1)

    assert ActivateAbility("spell") not in session.legal_actions(P1)


def test_bound_in_blood_is_withheld_while_the_spell_is_bowed():
    session = _blood_game()
    session.game.table.cards_by_id["spell"].bow()

    assert ActivateAbility("spell") not in session.legal_actions(P1)


def test_bound_in_blood_replays_to_the_same_board():
    session = _blood_game()
    session.act(P1, ActivateAbility("spell"))
    session.submit(P1, DecisionResponse(("4",)))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("acolyte", "novice")))

    assert replay(session.log).table == session.game.table


# --- Courts of Otosan Uchi ---


def _courts_game(*, clan: str | None = "Lion", envoy: bool = False, envoy_bowed: bool = False):
    """The Courts face-up in a Province with the Invest affordable, under a Stronghold of ``clan``.

    ``envoy`` puts a Courtier on the board beforehand, which is what the entry Response spends.
    """
    state = TableState.empty_two_seat()
    token_template(
        state,
        COURTIER,
        name="Courtier",
        card_type="Personality",
        keywords=("Courtier",),
        force=0,
        chi=2,
    )
    put_in_play(state, stronghold(P1, gold_production=8, clan=clan))
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, holding("refill", owner=P1))]
    courts = register(
        state, holding("courts", printed_id="courts_of_otosan_uchi", gold_cost=1, name="Courts")
    )
    courts.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(courts)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    if envoy:
        put_in_play(state, personality("envoy", force=0, chi=2, keywords=("Courtier",)))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    if envoy_bowed:
        # After the turn-start straighten, which would otherwise stand him back up.
        session.game.table.cards_by_id["envoy"].bow()
    return session


def _courtier_of(session):
    return next(card for card in session.game.table.battlefield.cards if card.is_token)


def _courts_with_an_envoy(*, bowed=False):
    """The Courts ready to recruit, with a Courtier already on the board to spend."""
    return _courts_game(envoy=True, envoy_bowed=bowed)


def test_recruiting_the_courts_opens_a_response_step_rather_than_acting():
    """A Response is an action: the Recruit resolves, then the Step offers it. Nothing has happened
    to the Courtier until the seat takes it."""
    session = _courts_with_an_envoy()

    session.act(P1, ActivateAbility("courts", RECRUIT))
    pay(session, P1)

    assert session.game.pending is None
    assert ActivateAbility("courts") in session.legal_actions(P1)
    assert session.game.table.cards_by_id["envoy"].bowed is False


def test_the_response_step_names_the_recruit_that_opened_it():
    """End to end: the Recruit records its own wording, and both seats read it off the view. The
    Step is declined with a button, so it has to say what is being declined."""
    session = _courts_with_an_envoy()

    session.act(P1, ActivateAbility("courts", RECRUIT))
    pay(session, P1)

    for seat in PlayerId:
        assert project(session.game, seat).responding_to == "the Recruit of Courts"


def test_bowing_the_courtier_costs_a_player_an_honor():
    session = _courts_with_an_envoy()

    session.act(P1, ActivateAbility("courts", RECRUIT))
    pay(session, P1)
    session.act(P1, ActivateAbility("courts"))
    session.submit(P1, DecisionResponse(("envoy",)))
    assert isinstance(session.game.pending, ChooseOption)
    session.submit(P1, DecisionResponse(("P2",)))
    session.submit(P1, DecisionResponse(("Lose 1 Honor",)))

    game = session.game
    assert game.table.seats[PlayerId.P2].honor == -1
    assert game.table.cards_by_id["envoy"].bowed is True


def test_the_swing_is_asked_as_two_questions_the_way_the_card_reads_it():
    """ "Make a target player gain or lose 1 Honor" is asked as a player and then a direction, and
    the direction is asked about the player the first question named."""
    session = _courts_with_an_envoy()
    session.act(P1, ActivateAbility("courts", RECRUIT))
    pay(session, P1)
    session.act(P1, ActivateAbility("courts"))

    session.submit(P1, DecisionResponse(("envoy",)))
    assert session.game.pending.candidates == ("P1", "P2")

    session.submit(P1, DecisionResponse(("P2",)))

    assert session.game.pending.candidates == ("Gain 1 Honor", "Lose 1 Honor")


def test_the_players_are_offered_by_the_names_they_chose():
    """A seat is offered by its display name rather than its P1/P2 token, and both questions read
    back the name the player chose."""
    session = _courts_with_an_envoy()
    session.game.table.seats[P1].name = "Ada"
    session.game.table.seats[P2].name = "Crab"
    session.act(P1, ActivateAbility("courts", RECRUIT))
    pay(session, P1)
    session.act(P1, ActivateAbility("courts"))
    session.submit(P1, DecisionResponse(("envoy",)))

    assert session.game.pending.candidates == ("Ada", "Crab")

    session.submit(P1, DecisionResponse(("Crab",)))
    assert session.game.pending.question == "Does Crab gain or lose 1 Honor?"
    session.submit(P1, DecisionResponse(("Lose 1 Honor",)))

    assert session.game.table.seats[P2].honor == -1


def test_the_swing_may_favour_you_instead():
    """ "Gain or lose" and "a target player" are both the controller's call."""
    session = _courts_with_an_envoy()

    session.act(P1, ActivateAbility("courts", RECRUIT))
    pay(session, P1)
    session.act(P1, ActivateAbility("courts"))
    session.submit(P1, DecisionResponse(("envoy",)))
    session.submit(P1, DecisionResponse(("P1",)))
    session.submit(P1, DecisionResponse(("Gain 1 Honor",)))

    assert session.game.table.seats[P1].honor == 1


def test_passing_the_response_step_leaves_the_courtier_standing():
    """A missed Response is a missed Response: passing the Step declines the swing."""
    session = _courts_with_an_envoy()

    session.act(P1, ActivateAbility("courts", RECRUIT))
    pay(session, P1)
    session.act(P1, Pass())

    game = session.game
    assert game.table.cards_by_id["envoy"].bowed is False
    assert game.table.seats[P1].honor == 0


def test_a_bowed_courtier_is_no_courtier_to_spend():
    session = _courts_with_an_envoy(bowed=True)

    session.act(P1, ActivateAbility("courts", RECRUIT))
    pay(session, P1)

    assert ActivateAbility("courts") not in session.legal_actions(P1)


def test_the_courtier_the_invest_buys_can_be_bowed_by_the_response():
    """The Step opens after the action has finished resolving, and the Invest resolves inside it,
    so the Holding pays for its own Response with the Courtier it just bought."""
    session = _courts_game()  # no Courtier in play beforehand

    session.act(P1, ActivateAbility("courts", RECRUIT_WITH_INVEST))
    pay(session, P1)
    courtier = _courtier_of(session)
    session.act(P1, ActivateAbility("courts"))
    session.submit(P1, DecisionResponse((courtier.id,)))
    session.submit(P1, DecisionResponse(("P2",)))
    session.submit(P1, DecisionResponse(("Lose 1 Honor",)))

    game = session.game
    assert game.table.cards_by_id[courtier.id].bowed is True
    assert game.table.seats[PlayerId.P2].honor == -1


def test_the_courts_response_replays_to_the_same_board():
    session = _courts_with_an_envoy()
    session.act(P1, ActivateAbility("courts", RECRUIT))
    pay(session, P1)
    session.act(P1, ActivateAbility("courts"))
    session.submit(P1, DecisionResponse(("envoy",)))
    session.submit(P1, DecisionResponse(("P2",)))
    session.submit(P1, DecisionResponse(("Lose 1 Honor",)))

    assert replay(session.log).table == session.game.table


def test_the_courts_invest_buys_a_wealth_token_and_a_courtier():
    session = _courts_game()

    session.act(P1, ActivateAbility("courts", RECRUIT_WITH_INVEST))
    pay(session, P1)

    game = session.game
    courtier = _courtier_of(session)
    assert courtier.name == "Courtier"
    assert game.table.cards_by_id["courts"].counters == {"wealth": 1}


def test_the_courtier_joins_the_clan_his_patron_plays():
    """ "With your Clan Alignment": he is a Lion because his patron is, not because the token says
    so. The template carries no clan at all."""
    session = _courts_game(clan="Lion")

    session.act(P1, ActivateAbility("courts", RECRUIT_WITH_INVEST))
    pay(session, P1)

    courtier = _courtier_of(session)
    assert courtier.clan == "Lion"
    assert seat_alignments(session.game, P1) == {ruleset.LION}
    assert card_alignments(session.game, courtier) == {ruleset.LION}


def test_an_unaligned_patron_has_no_alignment_to_give():
    """A Stronghold whose clan is no alignment in this arc grants none, and the Courtier arrives as
    the template printed him."""
    session = _courts_game(clan="Ninja")

    session.act(P1, ActivateAbility("courts", RECRUIT_WITH_INVEST))
    pay(session, P1)

    courtier = _courtier_of(session)
    assert courtier.clan is None
    assert card_alignments(session.game, courtier) == set()


def test_the_courts_invest_replays_to_the_same_board():
    """The Courtier's id is minted as it is created, so a tape that replayed to a differently named
    board would not resolve the ids its own log carries."""
    session = _courts_game()
    session.act(P1, ActivateAbility("courts", RECRUIT_WITH_INVEST))
    pay(session, P1)

    assert replay(session.log).table == session.game.table


def test_recruiting_the_courts_without_investing_buys_neither():
    session = _courts_game()

    session.act(P1, ActivateAbility("courts", RECRUIT))
    pay(session, P1)

    game = session.game
    assert game.table.cards_by_id["courts"].counters == {}
    assert not [card for card in game.table.battlefield.cards if card.is_token]


# --- Culling Grounds ---


def _culling_game():
    """P1's Culling Grounds in play, unbowed and ready to trade Honor for a body."""
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        holding(
            "grounds",
            printed_id="culling_grounds",
            name="Culling Grounds",
            keywords=("Maho", "Shadowlands"),
            gold_production=2,
        ),
    )
    token_template(
        state,
        EXPENDABLE_SERVANT,
        name="Expendable Servant",
        card_type="Personality",
        keywords=("Expendable",),
        force=0,
        chi=2,
    )
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _servant_of(session):
    return next(card for card in session.game.table.battlefield.cards if card.is_token)


def _servants_of(session):
    return [card for card in session.game.table.battlefield.cards if card.is_token]


def test_culling_grounds_bows_for_a_personality_and_an_honor():
    session = _culling_game()

    session.act(P1, ActivateAbility("grounds"))

    servant = _servant_of(session)
    assert servant.name == "Expendable Servant"
    assert effective_chi(session.game, servant) == 2
    assert session.game.table.cards_by_id["grounds"].bowed is True
    assert session.game.table.seats[P1].honor == -1


def test_the_servant_is_recruited():
    session = _culling_game()

    session.act(P1, ActivateAbility("grounds"))

    assert EnteredPlay(_servant_of(session).id, recruited=True) in session.game.turn_events


def test_culling_grounds_asks_nobody_to_pick_a_target():
    """The ability names no target, so announcing it resolves the whole thing."""
    session = _culling_game()

    session.act(P1, ActivateAbility("grounds"))

    assert session.game.pending is None


def test_the_servant_survives_when_you_choose_to_leave_the_holding_bowed():
    """ "May remain bowed" is a choice made before each straightening (CR), so the turn start asks.
    Keeping it bowed keeps the servant. The plain Farm beside it is the control. The choice has to
    be for this card, not for the seat."""
    session = _culling_game()
    farm = put_in_play(session.game.table, holding("farm", printed_id="plain_farm"))
    session.act(P1, ActivateAbility("grounds"))
    servant = _servant_of(session)
    farm.bow()

    end_turn(session)
    end_turn(session)  # back around to P1, whose turn start puts the question
    assert session.game.pending.candidates == ("grounds",)
    session.submit(P1, DecisionResponse(("grounds",)))  # leave it bowed

    game = session.game
    assert game.table.cards_by_id["grounds"].bowed is True
    assert farm.bowed is False
    assert servant.id in game.table.cards_by_id  # the bargain held


def test_declining_to_stay_bowed_straightens_it_and_costs_the_servant():
    """The other half of the bargain: standing the Holding back up banishes what it made."""
    session = _culling_game()
    session.act(P1, ActivateAbility("grounds"))
    servant = _servant_of(session)

    end_turn(session)
    end_turn(session)
    session.submit(P1, DecisionResponse(()))  # straighten it after all

    game = session.game
    assert game.table.cards_by_id["grounds"].bowed is False
    assert servant.id not in game.table.cards_by_id  # banished by its own trait


def test_two_culling_grounds_straightening_together_banish_both_servants():
    """Both straighten at one instant, and each banishes only what it made."""
    session = _culling_game()
    put_in_play(
        session.game.table,
        holding(
            "grounds2", printed_id="culling_grounds", name="Culling Grounds", gold_production=2
        ),
    )
    session.act(P1, ActivateAbility("grounds"))
    session.act(P2, Pass())
    session.act(P1, ActivateAbility("grounds2"))
    assert len(_servants_of(session)) == 2

    end_turn(session)
    end_turn(session)
    assert set(session.game.pending.candidates) == {"grounds", "grounds2"}
    session.submit(P1, DecisionResponse(()))
    assert isinstance(session.game.pending, ChooseNextTrigger)
    session.submit(P1, DecisionResponse(("grounds",)))
    session.submit(P1, DecisionResponse(("grounds2",)))

    assert _servants_of(session) == []
    assert not session.game.stack and session.game.pending is None


def test_straightening_the_holding_banishes_the_servant():
    session = _culling_game()
    session.act(P1, ActivateAbility("grounds"))
    servant = _servant_of(session)

    resolve_effects(session.game, [Straighten("grounds")])

    assert session.game.table.cards_by_id["grounds"].bowed is False
    assert servant.id not in session.game.table.cards_by_id


def test_a_second_servant_is_only_at_risk_of_its_own_bargain():
    """The banish reaches what the Holding still has out, not every servant it ever made. The
    ability is once per turn, so the second servant is raised by resolving its effects directly."""
    session = _culling_game()
    session.act(P1, ActivateAbility("grounds"))
    first = _servant_of(session)
    resolve_effects(session.game, [Straighten("grounds")])
    grounds = session.game.table.cards_by_id["grounds"]
    ability = ability_for(session.game, grounds, None)
    resolve_effects(
        session.game,
        [*ability.cost(session.game, grounds), *ability.effects(session.game, grounds, grounds)],
    )
    second = _servant_of(session)

    assert first.id not in session.game.table.cards_by_id
    assert second.id in session.game.table.cards_by_id
    assert session.game.table.seats[P1].honor == -2


def test_straightening_another_card_leaves_the_servant_alone():
    session = _culling_game()
    put_in_play(session.game.table, holding("farm", printed_id="plain_farm", gold_production=2))
    session.act(P1, ActivateAbility("grounds"))
    servant = _servant_of(session)

    resolve_effects(session.game, [Straighten("farm")])

    assert servant.id in session.game.table.cards_by_id


def test_culling_grounds_is_withheld_while_bowed():
    session = _culling_game()
    session.act(P1, ActivateAbility("grounds"))

    assert ActivateAbility("grounds") not in session.legal_actions(P1)


def test_culling_grounds_replays_to_the_same_board():
    session = _culling_game()
    session.act(P1, ActivateAbility("grounds"))

    assert replay(session.log).table == session.game.table


# --- Hida Toranosuke, Clan Champion (Experienced 3) ---

TORANOSUKE = "hida_toranosuke_clan_champion_experienced_3"


def _courage_card(card_id: str, *, follower: bool = True) -> L5RCard:
    kind = AttachmentType.FOLLOWER if follower else AttachmentType.ITEM
    return attachment(card_id, attachment_type=kind, force=1, keywords=("Courage",))


def _toranosuke_in_combat(*, printed_id: str = TORANOSUKE, attacking: bool = True) -> EngineSession:
    """Toranosuke (7F) and an ally (3F) attacking an 8F guard who carries a 1F Follower. Toranosuke
    stays home unless ``attacking``."""
    attackers = {"tora": 0, "ally": 0} if attacking else {"ally": 0}
    return combat_segment(
        [
            personality("tora", printed_id=printed_id, force=7),
            personality("ally", force=3),
            personality("guard", owner=P2, force=8),
        ],
        attackers,
        {"guard": 0},
        attachments=(
            (
                attachment("spear", owner=P2, attachment_type=AttachmentType.FOLLOWER, force=1),
                "guard",
            ),
        ),
    )


@pytest.mark.parametrize(
    ("printed_id", "attacking", "winner"),
    [(TORANOSUKE, True, P1), ("plain", True, P2), (TORANOSUKE, False, P2)],
    ids=["toranosuke", "no_toranosuke", "toranosuke_at_home"],
)
def test_toranosuke_negates_the_penalties_his_army_carries_into_resolution(
    printed_id, attacking, winner
):
    session = _toranosuke_in_combat(printed_id=printed_id, attacking=attacking)
    resolve_effects(
        session.game, [GrantModifier("hex", "ally", Stat.FORCE, -3, Duration.UNTIL_END_OF_TURN)]
    )

    while session.game.attack.battle_segment is BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())

    [resolved] = [event for event in session.game.turn_events if isinstance(event, BattleResolved)]
    assert resolved.winner is winner


@pytest.mark.parametrize(
    ("courage", "cause", "asked"),
    [
        (("Courage",), P1, True),
        ((), P1, False),
        (("Courage",), P2, False),
        (("Courage",), Rulebook.MAXIMUM_HAND_SIZE, False),
    ],
    ids=["courage", "no_courage", "opponent_caused", "hand_size"],
)
def test_discarding_a_courage_card_from_hand_gives_a_target_card_minus_2f(courage, cause, asked):
    state = TableState.empty_two_seat()
    put_in_play(state, personality("tora", printed_id=TORANOSUKE, force=7))
    put_in_play(state, personality("foe", owner=P2, force=4))
    discarded = attachment("brave", attachment_type=AttachmentType.FOLLOWER, keywords=courage)
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, discarded))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    resolve_effects(session.game, [Discard("brave", cause)])

    assert isinstance(session.game.pending, ChooseCards) is asked
    if asked:
        session.submit(P1, DecisionResponse(("foe",)))
        assert effective_force(session.game, session.game.table.cards_by_id["foe"]) == 2


def test_a_courage_interrupt_discard_gives_a_target_card_minus_2f():
    session = _fear_announced({DEFENDER: 1})
    put_in_play(session.game.table, personality("tora", owner=DEFENDER, printed_id=TORANOSUKE))

    _discard_to_interrupt(session, DEFENDER, "P2-courage0", COURAGE_DOWN)

    pending = session.game.pending
    assert isinstance(pending, ChooseCards) and pending.seat is DEFENDER


@pytest.mark.parametrize(("follower", "aimable"), [(True, {"spear", "guard"}), (False, {"spear"})])
def test_banishing_a_follower_lets_the_melee_reach_a_personality_with_followers(follower, aimable):
    session = _toranosuke_in_combat()
    table = session.game.table
    table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(
        register(table, _courage_card("brave", follower=follower))
    )
    session.act(P1, ActivateAbility("tora"))
    session.submit(P1, DecisionResponse(("brave",)))

    assert set(session.game.pending.candidates) == aimable


def test_toranosukes_melee_4_banishes_the_courage_card_and_destroys_its_target():
    session = _toranosuke_in_combat()
    table = session.game.table
    table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(register(table, _courage_card("brave")))
    session.act(P1, ActivateAbility("tora"))
    session.submit(P1, DecisionResponse(("brave",)))
    session.submit(P1, DecisionResponse(("spear",)))

    assert [card.id for card in table.zones[ZoneKey(P1, ZoneRole.FATE_BANISH)].cards] == ["brave"]
    assert "spear" not in {card.id for card in table.battlefield.cards}


def test_toranosuke_with_no_courage_card_to_banish_cannot_announce_his_melee():
    session = _toranosuke_in_combat()

    assert ActivateAbility("tora") not in session.legal_actions(P1)


# --- Jade No-Dachi ---


@pytest.mark.parametrize(
    ("bearer_keywords", "two_handed"),
    [(("Berserker",), False), ((), True)],
    ids=["berserker", "other"],
)
def test_jade_no_dachi_is_one_handed_only_on_a_berserker(bearer_keywords, two_handed):
    game = two_seat_game()
    put_in_play(game, personality("bearer", keywords=bearer_keywords))
    no_dachi = attachment(
        "no-dachi", printed_id="jade_no_dachi", keywords=("Two-Handed", "Weapon", "Jade")
    )
    attached(game, no_dachi, "bearer")

    assert (keywords.TWO_HANDED in effective_keywords(game, no_dachi)) is two_handed


def _no_dachi_engaged(*, guard_keywords: tuple[str, ...]) -> EngineSession:
    """P1's attack in its Engage Segment, the hero carrying Jade No-Dachi against P2's guard, with
    an empty hand over a one-card Fate deck."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov", seat=P1, index=0)
    province_card(state, "def-prov", seat=P2, index=0)
    put_in_play(state, personality("hero"))
    put_in_play(state, personality("guard", owner=P2, keywords=guard_keywords))
    attached(state, attachment("no-dachi", printed_id="jade_no_dachi"), "hero")
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("top", P1))]
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("hero@0",)))
    session.submit(P2, DecisionResponse(("guard@0",)))
    session.submit(P1, DecisionResponse(("0",)))
    session.act(P2, Pass())
    return session


@pytest.mark.parametrize(
    ("guard_keywords", "hand"),
    [((), []), (("Shadowlands",), ["top"])],
    ids=["plain", "shadowlands"],
)
def test_jade_no_dachi_draws_then_discards_unless_opposing_shadowlands(guard_keywords, hand):
    session = _no_dachi_engaged(guard_keywords=guard_keywords)

    session.act(P1, ActivateAbility("no-dachi"))

    game = session.game
    assert [card.id for card in game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards] == hand
    assert game.table.cards_by_id["no-dachi"].bowed


# --- Kitsu Watanabe ---


def _watanabe_game():
    """Watanabe in play with two Holdings he could spend and an opponent's he could not."""
    game = two_seat_game()
    token_template(
        game,
        LION_ANCESTOR,
        name="Lion Ancestor",
        card_type="Personality",
        keywords=("Ancestor", "Lion Clan", "Samurai", "Spirit"),
        force=2,
        chi=2,
    )
    put_in_play(
        game,
        personality("watanabe", printed_id="kitsu_watanabe_experienced", force=3, chi=3),
    )
    put_in_play(game, holding("shrine", gold_production=2))
    put_in_play(game, holding("dojo", gold_production=1))
    put_in_play(game, holding("theirs", owner=P2, gold_production=2))
    return EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _ancestor_of(session):
    return next(card for card in session.game.table.battlefield.cards if card.is_token)


def test_kitsu_watanabe_spends_a_holding_to_call_an_ancestor():
    session = _watanabe_game()

    session.act(P1, ActivateAbility("watanabe"))
    session.submit(P1, DecisionResponse(("shrine",)))

    game = session.game
    ancestor = _ancestor_of(session)
    assert ancestor.name == "Lion Ancestor"
    assert effective_force(game, ancestor) == 2
    assert game.table.cards_by_id["shrine"] not in game.table.battlefield.cards


def test_kitsu_watanabe_only_spends_his_own_holdings():
    session = _watanabe_game()

    session.act(P1, ActivateAbility("watanabe"))

    assert set(session.game.pending.candidates) == {"shrine", "dojo"}


def test_kitsu_watanabe_is_withheld_with_no_holding_to_spend():
    game = two_seat_game()
    token_template(
        game, LION_ANCESTOR, name="Lion Ancestor", card_type="Personality", force=2, chi=2
    )
    put_in_play(
        game, personality("watanabe", printed_id="kitsu_watanabe_experienced", force=3, chi=3)
    )
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("watanabe") not in session.legal_actions(P1)


def test_kitsu_watanabe_replays_to_the_same_board():
    session = _watanabe_game()
    session.act(P1, ActivateAbility("watanabe"))
    session.submit(P1, DecisionResponse(("shrine",)))

    assert replay(session.log).table == session.game.table


# --- Shidare no Oni ---

SHIDARE_ONI = "shidare_no_oni_uprooted"


@pytest.mark.parametrize(
    ("guard_force", "bowed", "force_after"), [(2, True, 0), (3, False, 1)], ids=["2F", "3F"]
)
def test_shidare_no_oni_bows_a_card_its_penalty_leaves_at_0_force(guard_force, bowed, force_after):
    cards = [
        personality("raider"),
        personality("guard", owner=P2, force=guard_force),
        holding("shidare", printed_id="shidare_no_oni"),
    ]
    session = combat_segment(cards, {"raider": 0}, {"guard": 0})
    game = session.game

    session.act(P1, ActivateAbility("shidare", "battle"))
    session.submit(P1, DecisionResponse(("guard",)))
    while game.round.kind is RoundKind.INTERRUPT:
        session.act(game.round.priority, Pass())

    guard = game.table.cards_by_id["guard"]
    assert guard.bowed is bowed
    assert effective_force(game, guard) == force_after


@pytest.mark.parametrize(("mishime", "honor"), [(False, -2), (True, 0)], ids=["plain", "mishime"])
def test_shidare_no_oni_creates_an_oni_with_its_battle_ability(mishime, honor):
    game = two_seat_game()
    token_template(
        game,
        SHIDARE_ONI,
        name="Oni",
        card_type="Personality",
        keywords=("Nonhuman", "Oni", "Shadowlands"),
        force=3,
        chi=1,
    )
    put_in_play(game, holding("shidare", printed_id="shidare_no_oni"))
    put_in_play(game, holding("gold", gold_production=4))
    if mishime:
        put_in_play(game, sensei(P1, printed_id="mishime_sensei"))
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("shidare", "open"))
    pay(session, P1)

    game = session.game
    oni = next(card for card in game.table.battlefield.cards if card.is_token)
    assert "shidare" not in {card.id for card in game.table.battlefield.cards}
    assert game.table.seats[P1].honor == honor
    assert ability_for(game, oni, "battle") is not None


def test_shidare_no_oni_grants_nothing_when_its_creation_is_negated():
    game = two_seat_game()
    put_in_play(game, holding("shidare", printed_id="shidare_no_oni"))
    put_in_play(game, holding("gold", gold_production=4))
    negation = Negation("gold", END_OF_TURN, effect_kind=CreateToken)
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    resolve_effects(session.game, [GrantNegation(negation)])

    session.act(P1, ActivateAbility("shidare", "open"))
    pay(session, P1)

    game = session.game
    assert not any(card.is_token for card in game.table.battlefield.cards)
    assert "shidare" not in {card.id for card in game.table.battlefield.cards}


# --- Shinjo Saeki, Clan Champion ---


def _saeki_game():
    """Saeki about to arrive among one mounted Personality and one on foot."""
    game = two_seat_game()
    token_template(
        game, CAVALRY_FOLLOWER, name="Cavalry", card_type="Follower", keywords=("Cavalry",), force=1
    )
    put_in_play(
        game,
        personality(
            "saeki",
            printed_id="shinjo_saeki_clan_champion_experienced_2",
            force=5,
            chi=4,
            keywords=("Cavalry", "Samurai"),
        ),
    )
    put_in_play(game, personality("rider", force=2, chi=2, keywords=("Cavalry",)))
    put_in_play(game, personality("footman", force=2, chi=2, keywords=("Infantry",)))
    put_in_play(game, personality("theirs", owner=P2, force=2, chi=2, keywords=("Cavalry",)))
    return game


def test_shinjo_saeki_mounts_every_cavalry_personality_he_finds():
    game = _saeki_game()

    fire(game, EnteredPlay("saeki"))

    mounted = {
        card_id: [
            follower.name for follower in attachments_of(game, game.table.cards_by_id[card_id])
        ]
        for card_id in ("saeki", "rider", "footman", "theirs")
    }

    # Saeki carries Cavalry himself, so he is among "each of your Cavalry Personalities"; the
    # Infantry Personality and the opponent's rider are not.
    assert mounted == {
        "saeki": ["Cavalry"],
        "rider": ["Cavalry"],
        "footman": [],
        "theirs": [],
    }


def test_another_arrival_does_not_mount_the_clan():
    game = _saeki_game()

    fire(game, EnteredPlay("rider"))

    assert attachments_of(game, game.table.cards_by_id["rider"]) == ()


# The Province the battle is fought at, stated rather than read back off the attack.
WALLED_PROVINCE = ZoneKey(P2, ZoneRole.PROVINCE, 0)


def _man_the_walls_battle() -> EngineSession:
    """The Combat Segment of P1's attack, with Man the Walls! in hand, one Personality sent to the
    battlefield and one left at home carrying a Follower."""
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P2, province_strength=4))
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("front", owner=P1, force=3))
    put_in_play(state, personality("rear", owner=P1, force=2))
    attached(
        state, attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER, force=1), "rear"
    )
    put_in_play(state, personality("guard", owner=P2, force=1))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="walls",
                name="Man the Walls!",
                printed_id="man_the_walls",
                side=Side.FATE,
                owner=P1,
            ),
        )
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("front@0",)))
    session.submit(P2, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    session.act(P2, Pass())
    session.act(P1, Pass())  # into the Combat Segment
    session.act(P2, Pass())
    return session


def _play_walls(session: EngineSession, target: str) -> None:
    """Play Man the Walls! at ``target``."""
    session.act(P1, PlayStrategy("walls"))
    asked = session.game.pending
    assert asked is not None and target in asked.candidates, f"{target} was not offered"
    session.submit(asked.seat, DecisionResponse((target,)))


def test_man_the_walls_reaches_a_target_left_at_home():
    """ "At any location" is what puts a card standing at home on offer at all. The Rules of
    Location would otherwise leave only what is at the battlefield being fought at."""
    session = _man_the_walls_battle()

    session.act(P1, PlayStrategy("walls"))
    asked = session.game.pending

    assert set(asked.candidates) == {"front", "rear", "ashigaru"}


def test_the_province_gains_the_targets_force():
    """The Force he has, not the Force he prints: a bonus already on him counts toward the wall."""
    session = _man_the_walls_battle()
    session.game.ongoing.append(
        Modifier("banner", "rear", Stat.FORCE, 1, Duration.UNTIL_END_OF_TURN)
    )
    before = effective_province_strength(session.game, WALLED_PROVINCE)

    _play_walls(session, "rear")  # 2 printed, 3 with the banner

    assert effective_province_strength(session.game, WALLED_PROVINCE) == before + 3


def test_a_follower_is_a_legal_target_and_gives_its_own_force():
    """The card names a Follower first, and a Follower's Force is its own rather than its unit's."""
    session = _man_the_walls_battle()
    before = effective_province_strength(session.game, WALLED_PROVINCE)

    _play_walls(session, "ashigaru")  # 1 Force

    assert effective_province_strength(session.game, WALLED_PROVINCE) == before + 1


def test_the_target_is_bowed():
    session = _man_the_walls_battle()

    _play_walls(session, "rear")

    assert session.game.table.cards_by_id["rear"].bowed


def test_man_the_walls_bows_the_target_and_grants_nothing_at_a_battlefield_at_no_province():
    """The bow is the action's own effect and resolves; the strength grant names the current
    Province, and a battlefield not associated with any Province has none to give it to."""
    session = _man_the_walls_battle()
    session.game.attack.amend(0, province=None)
    before = effective_province_strength(session.game, WALLED_PROVINCE)

    _play_walls(session, "rear")

    assert session.game.table.cards_by_id["rear"].bowed
    assert effective_province_strength(session.game, WALLED_PROVINCE) == before


def test_a_bowed_card_is_no_target():
    """The action bows what it names, and a bowed card cannot be bowed again (CR, Costs)."""
    session = _man_the_walls_battle()
    session.game.table.cards_by_id["rear"].bow()

    session.act(P1, PlayStrategy("walls"))

    assert "rear" not in session.game.pending.candidates


def test_it_is_played_with_no_units_at_the_battlefield():
    """ "Absent Battle" prints the designator outright."""
    session = _man_the_walls_battle()
    ops.return_home(session.game.table, session.game.table.cards_by_id["front"])

    assert PlayStrategy("walls") in session.legal_actions(P1)


def test_the_bonus_does_not_follow_the_targets_force_afterwards():
    """ "Equal to the target's Force" is read as the bonus is laid down. A Province that tracked the
    target would lose the strength the moment anything weakened him, which is a different card."""
    session = _man_the_walls_battle()
    before = effective_province_strength(session.game, WALLED_PROVINCE)
    _play_walls(session, "rear")  # 2 Force

    session.game.ongoing.append(
        Modifier("later", "rear", Stat.FORCE, -2, Duration.UNTIL_END_OF_TURN)
    )

    assert effective_force(session.game, session.game.table.cards_by_id["rear"]) == 0
    assert effective_province_strength(session.game, WALLED_PROVINCE) == before + 2


def _miaka_game() -> GameState:
    """Iweko Miaka in play, her controller holding no Favor, so she is the only way to pay one."""
    game = GameState.start(
        TableState.empty_two_seat(), P1, seed=0, ruleset=ruleset.SHATTERED_EMPIRE
    )
    put_in_play(
        game, personality("miaka", printed_id="iweko_miaka_princess_of_rokugan_experienced")
    )
    return game


def test_iweko_miaka_pays_a_favor_cost_for_nothing():
    """RoU: "Once per turn, you may pay your action's :favor: costs." Her limit is the whole price,
    so taking her offer charges nothing and the Favor is not spent."""
    game = _miaka_game()
    TakeFavor(P1).perform(game)

    resolve_effects(game, favor_payment_options(game, P1)["miaka"])

    assert game.favor_holder is P1, "she paid instead of the Favor"


def test_iweko_miaka_pays_only_once_a_turn():
    game = _miaka_game()
    resolve_effects(game, favor_payment_options(game, P1)["miaka"])

    assert favor_payment_options(game, P1) == {}


def test_iweko_miakas_use_comes_back_next_turn():
    """The limit is per turn, so a new turn restores it."""
    game = _miaka_game()
    resolve_effects(game, favor_payment_options(game, P1)["miaka"])

    game.turn += 1

    assert set(favor_payment_options(game, P1)) == {"miaka"}


def test_offering_iweko_miaka_does_not_spend_her_use():
    """A cost is read to judge legality as well as to charge it, so merely asking what she charges
    must not consume the turn's use."""
    game = _miaka_game()

    favor_payment_options(game, P1)
    favor_payment_options(game, P1)

    assert set(favor_payment_options(game, P1)) == {"miaka"}


def test_kitsu_watanabe_is_offered_under_both_of_his_designators():
    session = _watanabe_game()
    watanabe = session.game.table.cards_by_id["watanabe"]

    for designator in (ActionTiming.OPEN, ActionTiming.BATTLE):
        offered = legality.activatable(session.game, P1, frozenset({designator}))
        assert (watanabe, ability_for(session.game, watanabe, None)) in offered


# --- Doji Yuten ---

BOW_PROBE = "probe_battle_bow_an_enemy"
FEAR_PROBE = "probe_battle_fear_an_enemy"


def _enemy_personalities(game, source):
    return [card.id for card in personalities_in_play(game) if card.owner is not source.owner]


BOW_ABILITY = Ability(
    timings=(ActionTiming.BATTLE,),
    label="Repeatable Battle: bow a target enemy Personality",
    cost=no_cost,
    targets=_enemy_personalities,
    effects=lambda game, source, target: [Bow(target.id)],
    repeatable=True,
)
FEAR_ABILITY = Ability(
    timings=(ActionTiming.BATTLE,),
    label="Battle: Fear 9",
    cost=no_cost,
    targets=_enemy_personalities,
    effects=lambda game, source, target: [Fear(9, target.id, source.owner)],
)


def _yuten_defending(*, probe: str = BOW_PROBE, yuten_defends: bool = True) -> EngineSession:
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("raider", owner=P1, printed_id=probe, force=3))
    put_in_play(state, personality("guard", owner=P2, force=2))
    put_in_play(state, personality("yuten", owner=P2, printed_id="doji_yuten", force=4))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("raider@0",)))
    defenders = ("guard@0", "yuten@0") if yuten_defends else ("guard@0",)
    session.submit(P2, DecisionResponse(defenders))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    while session.game.attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    session.act(P2, Pass())
    return session


def _raider_targets_the_guard(session: EngineSession) -> None:
    session.act(P1, ActivateAbility("raider"))
    session.submit(P1, DecisionResponse(("guard",)))


def test_doji_yuten_negates_the_bowing_of_his_controllers_other_personality():
    with probe_ability(BOW_PROBE, BOW_ABILITY):
        session = _yuten_defending()
        _raider_targets_the_guard(session)
        assert session.game.round.kind is RoundKind.INTERRUPT
        assert session.game.round.priority is P2

        session.act(P2, PlayInterrupt("yuten"))

        game = session.game
        assert game.table.cards_by_id["guard"].bowed is False
        assert game.table.seats[P2].honor == 1  # the Defender's gain
        assert game.pending is None


def test_doji_yuten_answers_the_bow_a_fear_would_make():
    with probe_ability(FEAR_PROBE, FEAR_ABILITY):
        session = _yuten_defending(probe=FEAR_PROBE)
        _raider_targets_the_guard(session)
        assert session.game.round.kind is RoundKind.INTERRUPT

        session.act(P2, PlayInterrupt("yuten"))

        assert session.game.table.cards_by_id["guard"].bowed is False


MOVE_PROBE = "probe_battle_move_an_enemy_follower_home"
MOVE_ABILITY = Ability(
    timings=(ActionTiming.BATTLE,),
    label="Battle: move a target enemy Follower's unit home",
    cost=no_cost,
    targets=lambda game, source: [
        follower.id
        for card in personalities_in_play(game)
        if card.owner is not source.owner
        for follower in followers_of(game, card)
    ],
    effects=lambda game, source, target: [Move(target.id, Location.home(target.owner))],
)


def test_doji_yuten_answers_a_move_that_names_a_follower_in_his_personalitys_unit():
    with probe_ability(MOVE_PROBE, MOVE_ABILITY):
        session = _yuten_defending(probe=MOVE_PROBE)
        attached(
            session.game,
            attachment("ashigaru", owner=P2, attachment_type=AttachmentType.FOLLOWER),
            "guard",
        )
        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("ashigaru",)))
        assert session.game.round.kind is RoundKind.INTERRUPT

        session.act(P2, PlayInterrupt("yuten"))

        guard = session.game.table.cards_by_id["guard"]
        assert not location_of(session.game.table, guard).is_home


def test_doji_yuten_is_not_offered_against_his_own_bowing():
    with probe_ability(BOW_PROBE, BOW_ABILITY):
        session = _yuten_defending()
        session.act(P1, ActivateAbility("raider"))

        session.submit(P1, DecisionResponse(("yuten",)))

        assert session.game.round.kind is not RoundKind.INTERRUPT
        assert session.game.table.cards_by_id["yuten"].bowed is True


def test_doji_yuten_is_not_offered_while_bowed_or_away_from_the_battle():
    with probe_ability(BOW_PROBE, BOW_ABILITY):
        at_home = _yuten_defending(yuten_defends=False)
        _raider_targets_the_guard(at_home)
        assert at_home.game.round.kind is not RoundKind.INTERRUPT

        bowed = _yuten_defending()
        bowed.game.table.cards_by_id["yuten"].bow()
        _raider_targets_the_guard(bowed)
        assert bowed.game.round.kind is not RoundKind.INTERRUPT


def test_doji_yuten_interrupts_once_a_turn():
    with probe_ability(BOW_PROBE, BOW_ABILITY):
        session = _yuten_defending()
        _raider_targets_the_guard(session)
        session.act(P2, PlayInterrupt("yuten"))
        session.act(P2, Pass())

        _raider_targets_the_guard(session)

        assert session.game.round.kind is not RoundKind.INTERRUPT
        assert session.game.table.cards_by_id["guard"].bowed is True


# --- Matsu Gakuya (Experienced) ---

GAKUYA = "matsu_gakuya_experienced"


def test_gakuya_enters_play_dishonorable_without_being_dishonored(reacting):
    # Arriving in a state is not a change of state, so nothing is announced for a card to react to.
    seen: list[str] = []

    def record_seen(ctx) -> list:
        seen.append(ctx.event.card_id)
        return []

    reacting(Dishonored, "dishonor_probe", record_seen)
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P1, gold_production=8))
    put_in_play(state, personality("probe", printed_id="dishonor_probe"))
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, holding("refill", owner=P1))]
    gakuya = register(state, personality("gakuya", printed_id=GAKUYA, gold_cost=6))
    gakuya.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(gakuya)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)

    session.act(P1, ActivateAbility("gakuya", RECRUIT))
    pay(session, P1)

    game = session.game
    assert game.table.cards_by_id["gakuya"] in game.table.battlefield.cards
    assert game.table.cards_by_id["gakuya"].dishonorable
    assert not game.table.cards_by_id["gakuya"].bowed
    assert seen == []


# --- Master Your Thoughts ---


def _thoughts_game(*, rings: int = 0, deck=("a", "b", "c", "d")) -> EngineSession:
    """P1 holding Master Your Thoughts, an unbowed Monk and a Bushi, ``rings`` Rings in play, and
    a Fate deck reading ``deck`` from the top."""
    state = TableState.empty_two_seat()
    put_in_play(state, personality("monk", keywords=("Monk",)))
    put_in_play(state, personality("bushi"))
    for index in range(rings):
        put_in_play(
            state,
            register(
                state,
                L5RCard.of(
                    RingPrint,
                    id=f"ring{index}",
                    printed_id=f"ring{index}",
                    name=f"Ring {index}",
                    side=Side.FATE,
                    owner=P1,
                ),
            ),
        )
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                FatePrint,
                id="thoughts",
                name="Master Your Thoughts",
                printed_id="master_your_thoughts",
                side=Side.FATE,
                owner=P1,
                gold_cost=0,
                keywords=("Kiho",),
            ),
        )
    )
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        register(state, fate_card(card_id, P1)) for card_id in reversed(deck)
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _thoughts_on(session: EngineSession, target: str) -> None:
    session.act(P1, PlayStrategy("thoughts"))
    session.submit(P1, DecisionResponse((target,)))


def test_master_your_thoughts_looks_at_one_more_card_than_rings_controlled():
    session = _thoughts_game(rings=2)

    _thoughts_on(session, "monk")

    assert session.game.look.card_ids == ("a", "b", "c")
    assert session.game.table.cards_by_id["monk"].bowed


def test_master_your_thoughts_with_no_rings_looks_at_one_and_takes_it():
    session = _thoughts_game(rings=0)

    _thoughts_on(session, "monk")

    assert session.game.look.card_ids == ("a",)
    session.submit(P1, DecisionResponse(("a",)))
    assert _hand(session, P1) == ["a"]
    assert session.game.look is None
    assert session.log.replay() == session.game


def test_master_your_thoughts_counts_shinseis_heart_among_the_rings_controlled():
    session = _thoughts_game(rings=1)
    put_in_play(
        session.game, register(session.game.table, holding("heart", printed_id="shinseis_heart"))
    )

    _thoughts_on(session, "monk")

    assert session.game.look.card_ids == ("a", "b", "c")


def test_master_your_thoughts_on_a_bowed_target_looks_at_nothing():
    """ "Bow ... to look" makes the look contingent on the bow happening (CR, To). The target
    need not be unbowed, so a bowed Monk is legal and the action does nothing."""
    session = _thoughts_game()
    session.game.table.cards_by_id["monk"].bow()  # after start, which straightens the board

    _thoughts_on(session, "monk")

    assert session.game.look is None
    assert session.game.pending is None
    assert _hand(session, P1) == []


# --- Dark Ring of the Void (Experienced) ---


def _ring_card(card_id: str, printed_id: str, element: Element, *, owner: PlayerId = P1) -> L5RCard:
    return L5RCard.of(
        RingPrint,
        id=card_id,
        name=printed_id,
        printed_id=card_id if printed_id is None else printed_id,
        side=Side.FATE,
        owner=owner,
        element=element,
        keywords=(element.value,),
    )


def _void_game(*, in_play: bool, held: tuple[L5RCard, ...] = (), discards: int = 2):
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    ring = register(state, _ring_card("dv", "dark_ring_of_the_void_experienced", Element.VOID))
    if in_play:
        put_in_play(state, ring)
    else:
        state.zones[ZoneKey(P1, ZoneRole.HAND)].add(ring)
    for card in held:
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    pile = state.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)]
    for index in range(discards):
        pile.add(register(state, fate_card(f"gone{index}", P1)))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_the_dark_void_enters_as_the_only_card_in_hand_and_costs_three_honor():
    session = _void_game(in_play=False)
    before = _honor(session, P1)

    session.act(P1, PlayStrategy("dv", "enter"))

    assert session.game.table.cards_by_id["dv"] in session.game.table.battlefield.cards
    assert _honor(session, P1) == before - 3


def test_the_dark_void_is_withheld_from_a_hand_holding_another_card():
    session = _void_game(in_play=False, held=(fate_card("other", P1),))

    assert PlayStrategy("dv", "enter") not in session.legal_actions(P1)


def test_the_dark_void_banishes_two_discards_to_make_a_player_discard_at_random():
    held = tuple(fate_card(f"theirs{index}", P2) for index in range(3))
    session = _void_game(in_play=True, held=held)

    session.act(P1, ActivateAbility("dv", "void"))
    session.submit(P1, DecisionResponse(("gone0", "gone1")))
    assert isinstance(session.game.pending, ChooseOption)
    session.submit(P1, DecisionResponse((session.game.table.seats[P2].name,)))

    assert session.game.pending is None
    assert session.game.table.cards_by_id["dv"].bowed
    discarded = session.game.table.zones[ZoneKey(P2, ZoneRole.FATE_DISCARD)].cards
    assert len(_hand(session, P2)) == 2 and len(discarded) == 1
    banished = session.game.table.zones[ZoneKey(P1, ZoneRole.FATE_BANISH)].cards
    assert {card.id for card in banished} == {"gone0", "gone1"}


def test_the_dark_void_is_withheld_without_two_cards_to_banish():
    session = _void_game(in_play=True, held=(fate_card("theirs", P2),), discards=1)

    assert ActivateAbility("dv", "void") not in session.legal_actions(P1)


# --- Legacy of Fudo ---


def _fudo_game(*, in_play: bool, mine: int = 0, theirs: int = 0, deck: int = 2):
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    fudo = register(state, _ring_card("fudo", "legacy_of_fudo", Element.VOID))
    if in_play:
        put_in_play(state, fudo)
    else:
        state.zones[ZoneKey(P1, ZoneRole.HAND)].add(fudo)
    for seat, count in ((P1, mine), (P2, theirs)):
        hand = state.zones[ZoneKey(seat, ZoneRole.HAND)]
        for index in range(count):
            hand.add(register(state, fate_card(f"{seat.name}-h{index}", seat)))
        state.decks[DeckKey(seat, Side.FATE)].cards = [
            register(state, fate_card(f"{seat.name}-d{index}", seat)) for index in range(deck)
        ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_fudo_enters_while_the_opponent_holds_nothing_and_costs_one_honor():
    session = _fudo_game(in_play=False)
    before = _honor(session, P1)

    session.act(P1, PlayStrategy("fudo", "enter"))

    assert session.game.table.cards_by_id["fudo"] in session.game.table.battlefield.cards
    assert _honor(session, P1) == before - 1


def test_fudo_is_withheld_while_the_opponent_holds_a_card():
    session = _fudo_game(in_play=False, theirs=1)

    assert PlayStrategy("fudo", "enter") not in session.legal_actions(P1)


def test_fudo_enters_in_the_dynasty_phase_too():
    session = _fudo_game(in_play=False)
    end_phase(session)
    end_phase(session)

    assert PlayStrategy("fudo", "enter") in session.legal_actions(P1)


def test_fudo_is_withheld_while_no_player_holds_a_card():
    session = _fudo_game(in_play=True)

    assert ActivateAbility("fudo", "fudo") not in session.legal_actions(P1)


def test_fudo_reshuffles_a_random_card_of_the_target_into_their_deck_and_draws_two():
    session = _fudo_game(in_play=True, theirs=2)

    session.act(P1, ActivateAbility("fudo", "fudo"))
    session.submit(P1, DecisionResponse((session.game.table.seats[P2].name,)))

    assert session.game.pending is None
    assert len(_hand(session, P2)) == 3
    assert len(session.game.table.decks[DeckKey(P2, Side.FATE)].cards) == 1


def test_fudo_pitched_from_hand_is_discarded_and_costs_one_honor():
    session = _fudo_game(in_play=False, theirs=2)
    before = _honor(session, P1)

    session.act(P1, PlayStrategy("fudo", PITCH))
    session.submit(P1, DecisionResponse((session.game.table.seats[P2].name,)))

    discard = session.game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
    assert [card.id for card in discard] == ["fudo"]
    assert _honor(session, P1) == before - 1


def test_fudo_discarded_by_the_rulebook_costs_no_honor():
    session = _fudo_game(in_play=False)
    before = _honor(session, P1)

    resolve_effects(
        session.game,
        [DiscardFromHand(P1, 1, Rulebook.MAXIMUM_HAND_SIZE, P1, candidates=("fudo",))],
    )

    discard = session.game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
    assert [card.id for card in discard] == ["fudo"]
    assert _honor(session, P1) == before


def _ring_session_with_four_elements() -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    for element in (Element.AIR, Element.EARTH, Element.FIRE, Element.WATER):
        put_in_play(state, register(state, _ring_card(element.name, "generic_ring", element)))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


@pytest.mark.parametrize(
    "printed_id, wins",
    [
        ("generic_ring", True),
        ("dark_ring_of_the_void_experienced", False),
        ("dark_ring_of_water_experienced", False),
        ("dark_ring_of_air_experienced", False),
        ("dark_ring_of_fire_experienced", False),
        ("legacy_of_fudo", False),
    ],
)
def test_only_a_counting_ring_completes_an_enlightenment(printed_id, wins):
    session = _ring_session_with_four_elements()
    put_in_play(session.game, _ring_card("fifth", printed_id, Element.VOID))

    enforce_state_based_actions(session.game)

    assert session.game.game_over is wins


# --- Dark Ring of Earth (Experienced) ---


def _dark_earth_battle(*, attacker_chi: int = 3, ring_owner: PlayerId = P2) -> EngineSession:
    """The Combat Segment of P1's attack on P2's Province, with the Dark Ring of Earth in
    ``ring_owner``'s play and P2 holding the opportunity."""
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P2, province_strength=4))
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("front", owner=P1, chi=attacker_chi))
    attached(state, attachment("pikes", attachment_type=AttachmentType.FOLLOWER), "front")
    put_in_play(state, personality("guard", owner=P2))
    put_in_play(
        state,
        register(
            state,
            _ring_card("earth", "dark_ring_of_earth_experienced", Element.EARTH, owner=ring_owner),
        ),
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("front@0",)))
    session.submit(P2, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    session.act(P2, Pass())
    session.act(P1, Pass())  # into the Combat Segment
    return session


def test_the_dark_earth_sends_the_attacking_army_home_bowed_and_zeroes_the_province():
    session = _dark_earth_battle()
    province = session.game.attack.current_province

    session.act(P2, ActivateAbility("earth", "earth"))
    while session.game.pending is not None:
        session.submit(session.game.pending.seat, DecisionResponse())

    cards = session.game.table.cards_by_id
    assert location_of(session.game.table, cards["front"]).is_home
    assert cards["front"].bowed and cards["pikes"].bowed and cards["earth"].bowed
    assert effective_province_strength(session.game, province) == 0


def test_the_dark_earth_is_withheld_from_the_attacker():
    session = _dark_earth_battle(ring_owner=P1)
    session.act(P2, Pass())

    assert session.game.round.priority is P1
    assert ActivateAbility("earth", "earth") not in session.legal_actions(P1)


def test_the_dark_earth_is_withheld_against_an_army_of_more_than_nine_chi():
    session = _dark_earth_battle(attacker_chi=10)

    assert ActivateAbility("earth", "earth") not in session.legal_actions(P2)


def test_the_dark_earth_is_withheld_at_a_battlefield_at_no_province():
    """Its cost lowers the current Province's strength, and a cost that names nothing cannot be
    paid, so the action stays off the menu."""
    session = _dark_earth_battle()
    session.game.attack.amend(0, province=None)

    assert ActivateAbility("earth", "earth") not in session.legal_actions(P2)


def _dark_earth_in_hand(provinces: int) -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    for index in range(provinces):
        province_card(state, f"prov{index}", seat=P1, index=index)
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(state, _ring_card("earth", "dark_ring_of_earth_experienced", Element.EARTH))
    )
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_the_dark_earth_enters_among_six_provinces_and_costs_three_honor():
    session = _dark_earth_in_hand(provinces=6)
    before = _honor(session, P1)

    session.act(P1, PlayStrategy("earth", "enter"))

    assert session.game.table.cards_by_id["earth"] in session.game.table.battlefield.cards
    assert _honor(session, P1) == before - 3


def test_the_dark_earth_is_withheld_among_seven_provinces():
    session = _dark_earth_in_hand(provinces=7)

    assert PlayStrategy("earth", "enter") not in session.legal_actions(P1)


@pytest.mark.parametrize(
    "printed_id, wins", [("generic_ring", True), ("dark_ring_of_earth_experienced", False)]
)
def test_only_a_counting_earth_ring_completes_an_enlightenment(printed_id, wins):
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    for element in (Element.AIR, Element.FIRE, Element.WATER, Element.VOID):
        put_in_play(
            state,
            register(state, _ring_card(element.name, "generic", element)),
        )
    put_in_play(state, register(state, _ring_card("earth", printed_id, Element.EARTH)))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    enforce_state_based_actions(session.game)

    assert session.game.game_over is wins


# --- Dark Ring of Air (Experienced) ---


def _air_game(*, in_play: bool, bowed_each: int = 3, first: PlayerId = P1) -> EngineSession:
    """The Dark Ring of Air in P1's play or hand, with ``bowed_each`` bowed Personalities on each
    side and one unbowed P2 Personality to target."""
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    ring = register(state, _ring_card("air", "dark_ring_of_air_experienced", Element.AIR))
    if in_play:
        put_in_play(state, ring)
    else:
        state.zones[ZoneKey(P1, ZoneRole.HAND)].add(ring)
    bowed = [
        put_in_play(state, personality(f"{seat.name}-bowed{index}", owner=seat))
        for seat in (P1, P2)
        for index in range(bowed_each)
    ]
    put_in_play(state, personality("target", owner=P2))
    session = EngineSession.start(state, first, ruleset=ruleset.SHATTERED_EMPIRE)
    for card in bowed:  # after the start, which straightens the active seat's board
        session.game.table.cards_by_id[card.id].bow()
    return session


def test_the_dark_air_enters_among_three_bowed_personalities_a_side_and_costs_three_honor():
    session = _air_game(in_play=False)
    before = _honor(session, P1)

    session.act(P1, PlayStrategy("air", "enter"))

    assert session.game.table.cards_by_id["air"] in session.game.table.battlefield.cards
    assert _honor(session, P1) == before - 3


def test_the_dark_air_is_withheld_while_a_side_has_fewer_than_three_bowed():
    session = _air_game(in_play=False, bowed_each=2)

    assert PlayStrategy("air", "enter") not in session.legal_actions(P1)


def test_the_dark_air_keeps_its_target_bowed_until_their_action_phase_begins():
    session = _air_game(in_play=True, bowed_each=0)

    session.act(P1, ActivateAbility("air", "air"))
    session.submit(P1, DecisionResponse(("target",)))
    end_turn(session)

    target = session.game.table.cards_by_id["target"]
    assert session.game.active is P2 and target.bowed
    assert "target" not in session.game.straighten_delayed
    resolve_effects(session.game, [Straighten("target")])
    assert not target.bowed


def test_the_dark_air_holds_a_target_that_was_already_bowed():
    session = _air_game(in_play=True, bowed_each=1)

    session.act(P1, ActivateAbility("air", "air"))
    session.submit(P1, DecisionResponse(("P2-bowed0",)))

    assert "P2-bowed0" in session.game.straighten_delayed


def test_the_dark_air_is_withheld_on_another_players_turn():
    session = _air_game(in_play=True, bowed_each=0, first=P2)
    session.act(P2, Pass())

    assert session.game.round.priority is P1
    assert ActivateAbility("air", "air") not in session.legal_actions(P1)


# --- Dark Ring of Fire (Experienced) ---


def _fire_in_hand(*, sacrificed_by: PlayerId) -> EngineSession:
    """The Dark Ring of Fire in P1's hand, after two of P1's Personalities were destroyed this phase
    by ``sacrificed_by``'s actions."""
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    for card_id in ("first", "second"):
        put_in_play(state, personality(card_id, owner=P1))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(state, _ring_card("fire", "dark_ring_of_fire_experienced", Element.FIRE))
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    resolve_effects(
        session.game,
        [Destroy("first", sacrificed_by), Destroy("second", sacrificed_by)],
    )
    return session


def test_the_dark_fire_enters_after_two_personalities_fall_to_their_controllers_actions():
    session = _fire_in_hand(sacrificed_by=P1)
    before = _honor(session, P1)

    session.act(P1, PlayStrategy("fire", "enter"))

    assert session.game.table.cards_by_id["fire"] in session.game.table.battlefield.cards
    assert _honor(session, P1) == before - 3


def test_the_dark_fire_is_withheld_when_another_player_destroyed_them():
    session = _fire_in_hand(sacrificed_by=P2)

    assert PlayStrategy("fire", "enter") not in session.legal_actions(P1)


def _fire_defending() -> EngineSession:
    """The Combat Segment of P1's attack, the raider holding a Battle action that bows an enemy
    Personality, and P2 defending with a guard carrying a Follower and the Dark Ring of Fire in
    play."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("raider", owner=P1, printed_id=BOW_PROBE, force=3))
    put_in_play(state, personality("guard", owner=P2, force=2))
    attached(state, attachment("spear", attachment_type=AttachmentType.FOLLOWER), "guard")
    put_in_play(
        state,
        register(
            state, _ring_card("fire", "dark_ring_of_fire_experienced", Element.FIRE, owner=P2)
        ),
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("raider@0",)))
    session.submit(P2, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    while session.game.attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    session.act(P2, Pass())
    return session


def test_the_dark_fire_answers_a_bow_at_the_battlefield_by_destroying_a_bare_card_in_the_unit():
    with probe_ability(BOW_PROBE, BOW_ABILITY):
        session = _fire_defending()
        _raider_targets_the_guard(session)
        assert session.game.round.kind is RoundKind.RESPONSE

        session.act(P2, ActivateAbility("fire", "fire"))
        asked = session.game.pending
        assert asked.candidates == ("spear",)
        session.submit(P2, DecisionResponse(("spear",)))

    cards = session.game.table.cards_by_id
    assert cards["spear"] not in session.game.table.battlefield.cards
    assert cards["fire"].bowed


# --- Dark Ring of Water (Experienced) ---


RAIDER_PROBE = "probe_battle_or_response_action"
RAIDER_ABILITY = Ability(
    timings=(ActionTiming.BATTLE, ActionTiming.RESPONSE),
    label="Repeatable Battle or Response: do nothing",
    cost=no_cost,
    targets=itself,
    effects=lambda game, source, target: [],
    repeatable=True,
)


def _water_after_a_battle(*, act_in: BattleSegment | None = None) -> EngineSession:
    """P1's Dynasty Phase after P1's raider won a battle at P2's Province and destroyed it, with
    the Dark Ring of Water in P1's hand. With ``act_in``, the raider took its printed action the
    first time P1 could while the battle read that segment."""
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P2, province_strength=1))
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    province_card(state, "def-prov1", seat=P2, index=1)  # so its fall is no Military Victory
    put_in_play(state, personality("raider", owner=P1, printed_id=RAIDER_PROBE, force=9))
    put_in_play(state, personality("guard", owner=P2, force=1))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(state, _ring_card("water", "dark_ring_of_water_experienced", Element.WATER))
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("raider@0",)))
    session.submit(P2, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    acted = False
    for _ in range(60):
        if session.game.phase is Phase.DYNASTY:
            return session
        asked = session.game.pending
        if asked is not None:  # the second battlefield, which has no units to fight
            session.submit(asked.seat, DecisionResponse(asked.candidates[:1]))
            continue
        attack = session.game.attack
        seat = session.game.round.priority
        in_segment = attack is not None and attack.battle_segment is act_in
        if act_in is not None and not acted and in_segment and seat is P1:
            session.act(P1, ActivateAbility("raider"))
            acted = True
            continue
        session.act(seat, Pass())
    raise AssertionError("the turn never reached its Dynasty Phase")


def test_the_dark_water_enters_after_a_battle_won_without_a_printed_action():
    with probe_ability(RAIDER_PROBE, RAIDER_ABILITY):
        session = _water_after_a_battle()
        before = _honor(session, P1)

        session.act(P1, PlayStrategy("water", "enter"))

    assert session.game.table.cards_by_id["water"] in session.game.table.battlefield.cards
    assert _honor(session, P1) == before - 3


@pytest.mark.parametrize(
    "act_in",
    [BattleSegment.COMBAT, BattleSegment.RESOLUTION],
    ids=["a battle action", "a response after the battle resolved"],
)
def test_the_dark_water_is_withheld_after_a_battle_with_a_printed_action(act_in):
    with probe_ability(RAIDER_PROBE, RAIDER_ABILITY):
        session = _water_after_a_battle(act_in=act_in)

        assert PlayStrategy("water", "enter") not in session.legal_actions(P1)


def test_the_dark_water_starts_negating_strategies_for_the_current_phase():
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    put_in_play(
        state,
        register(state, _ring_card("water", "dark_ring_of_water_experienced", Element.WATER)),
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("water", "water"))

    assert session.game.ongoing == [
        Negation("water", Moment(Phase.ACTION, Boundary.END), source_kind=ActionPrint)
    ]
    assert session.game.table.cards_by_id["water"].bowed


# --- Shinsei's Heart ---


def _heart_game(
    *elements: Element,
    heart_in_play: bool = True,
    held: tuple[L5RCard, ...] = (),
    arc: ruleset.Ruleset = ruleset.SHATTERED_EMPIRE,
) -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    if heart_in_play:
        put_in_play(state, register(state, holding("heart", printed_id="shinseis_heart")))
    else:
        province_card(state, "heart", printed_id="shinseis_heart")
    for element in elements:
        put_in_play(state, register(state, _ring_card(element.name, "generic_ring", element)))
    for card in held:
        state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, card))
    return EngineSession.start(state, P1, ruleset=arc)


def test_shinseis_heart_gives_itself_the_named_element_until_the_end_of_the_turn():
    session = _heart_game()
    heart = session.game.table.cards_by_id["heart"]

    session.act(P1, ActivateAbility("heart"))
    pending = session.game.pending
    assert isinstance(pending, ChooseOption)
    assert pending.candidates == ("Air", "Earth", "Fire", "Void", "Water")
    session.submit(P1, DecisionResponse(("Fire",)))

    assert has_keyword(session.game, heart, "Fire")
    end_turn(session)
    assert not has_keyword(session.game, heart, "Fire")


@pytest.mark.parametrize("heart_in_play", [True, False])
def test_shinseis_heart_counts_as_a_ring_for_actions_only_while_in_play(heart_in_play):
    session = _heart_game(heart_in_play=heart_in_play)
    heart = session.game.table.cards_by_id["heart"]

    assert counts_as(session.game, heart, RingPrint, Asking.action(heart)) is heart_in_play


def test_onyx_ring_of_the_void_counts_shinseis_heart_among_your_rings():
    void = _ring_card("void", "ring_of_the_void", Element.VOID)
    session = _heart_game(Element.AIR, Element.EARTH, held=(void,), arc=ruleset.ONYX)

    assert PlayStrategy("void", "enter") not in session.legal_actions(P1)


def test_shinseis_heart_given_void_does_not_complete_an_enlightenment():
    session = _heart_game(Element.AIR, Element.EARTH, Element.FIRE, Element.WATER)

    session.act(P1, ActivateAbility("heart"))
    session.submit(P1, DecisionResponse(("Void",)))
    enforce_state_based_actions(session.game)

    assert has_keyword(session.game, session.game.table.cards_by_id["heart"], "Void")
    assert session.game.game_over is False


# --- Togashi Higaru, Clan Champion (Experienced 3) ---

HIGARU = "togashi_higaru_clan_champion_experienced_3"


def _higaru_game(*, rings: tuple[Element, ...] = (), ally_bowed: bool = False) -> EngineSession:
    """P1 has Higaru, an ally of 2F/2C, a Ring of each of ``rings``, and a Fate deck reading a, b,
    c, d from the top."""
    state = TableState.empty_two_seat()
    put_in_play(state, personality("higaru", printed_id=HIGARU))
    ally = put_in_play(state, personality("ally", force=2, chi=2))
    if ally_bowed:
        ally.bow()
    for index, element in enumerate(rings):
        put_in_play(state, register(state, _ring_card(f"ring{index}", f"ring{index}", element)))
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        register(state, fate_card(card_id, P1)) for card_id in reversed(("a", "b", "c", "d"))
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _fate_deck_top_first(session: EngineSession) -> list[str]:
    return [card.id for card in reversed(session.game.table.decks[DeckKey(P1, Side.FATE)].cards)]


@pytest.mark.parametrize(
    ("rings", "seen"),
    [((), ("a",)), ((Element.AIR,), ("a", "b")), ((Element.AIR, Element.AIR), ("a", "b", "c"))],
    ids=["no_rings", "one_ring", "two_rings"],
)
def test_higaru_looks_at_one_more_card_than_rings_before_the_end_of_turn_draw(rings, seen):
    session = _higaru_game(rings=rings)
    end_turn(session)
    assert isinstance(session.game.pending, Confirm)
    assert session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards == []

    session.submit(P1, DecisionResponse(("higaru",)))

    assert session.game.pending.candidates == seen
    assert session.game.pending.pick_label == "Put on the bottom of your deck"


def test_higaru_puts_the_chosen_on_the_bottom_in_one_pick_before_the_card_is_drawn():
    session = _higaru_game(rings=(Element.AIR, Element.FIRE))
    end_turn(session)
    session.submit(P1, DecisionResponse(("higaru",)))

    session.submit(P1, DecisionResponse(("b", "a")))

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert [card.id for card in hand] == ["c"]
    assert _fate_deck_top_first(session) == ["d", "b", "a"]
    assert session.game.look is None
    assert session.log.replay() == session.game


def test_declining_higarus_look_draws_the_top_card():
    session = _higaru_game()
    end_turn(session)

    session.submit(P1, DecisionResponse(()))

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert [card.id for card in hand] == ["a"]


def test_higaru_gives_1f_1c_for_each_ring_with_a_different_element():
    session = _higaru_game(rings=(Element.AIR, Element.AIR, Element.FIRE))
    session.act(P1, ActivateAbility("higaru"))
    session.submit(P1, DecisionResponse(("ally",)))

    session.submit(P1, DecisionResponse(("Give it +2F/+2C",)))

    ally = session.game.table.cards_by_id["ally"]
    assert (effective_force(session.game, ally), effective_chi(session.game, ally)) == (4, 4)


def test_higaru_straightens_his_target_when_that_is_chosen():
    session = _higaru_game(rings=(Element.AIR,), ally_bowed=True)
    session.act(P1, ActivateAbility("higaru"))
    session.submit(P1, DecisionResponse(("ally",)))

    session.submit(P1, DecisionResponse(("Straighten it",)))

    assert not session.game.table.cards_by_id["ally"].bowed


def test_higaru_straightens_a_ring_without_offering_it_a_bonus():
    session = _higaru_game(rings=(Element.AIR,))
    ring = session.game.table.cards_by_id["ring0"]
    ring.bow()
    session.act(P1, ActivateAbility("higaru"))

    session.submit(P1, DecisionResponse(("ring0",)))

    assert session.game.pending is None
    assert not ring.bowed


def test_higaru_with_no_ring_straightens_his_target_without_asking():
    session = _higaru_game(ally_bowed=True)
    session.act(P1, ActivateAbility("higaru"))

    session.submit(P1, DecisionResponse(("ally",)))

    assert session.game.pending is None
    assert not session.game.table.cards_by_id["ally"].bowed


# --- Kokujin Sato (Experienced) ---


def _sato_ring(card_id: str, *, shadowlands: bool, owner: PlayerId = P1) -> L5RCard:
    ring_keywords = ("Air", "Shadowlands") if shadowlands else ("Air",)
    return L5RCard.of(
        RingPrint,
        id=card_id,
        name=card_id,
        printed_id=card_id,
        side=Side.FATE,
        owner=owner,
        element=Element.AIR,
        keywords=ring_keywords,
    )


def _sato_game(*, discarded: tuple[L5RCard, ...] = (), in_play: tuple[L5RCard, ...] = ()):
    """Sato in play, with ``discarded`` in P1's Fate discard and ``in_play`` on the battlefield."""
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        register(
            state,
            personality("sato", printed_id="kokujin_sato_experienced", name="Sato", force=3, chi=4),
        ),
    )
    for card in in_play:
        put_in_play(state, register(state, card))
    pile = state.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)]
    for card in discarded:
        pile.add(register(state, card))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _sato_dynasty_phase(session) -> None:
    while session.game.phase is not Phase.DYNASTY:
        end_phase(session)


def test_kokujin_sato_costs_two_honor_to_enter_play():
    session = _sato_game()
    before = _honor(session, P1)

    fire(session.game, EnteredPlay("sato"))

    assert _honor(session, P1) == before - 2


@pytest.mark.parametrize("rings, bonus", [(0, 0), (1, 1), (2, 2)], ids=["none", "one", "two"])
def test_kokujin_sato_grows_with_each_shadowlands_ring_you_control(rings, bonus):
    held = tuple(_sato_ring(f"dark{index}", shadowlands=True) for index in range(rings))
    session = _sato_game(
        in_play=(
            *held,
            _sato_ring("clean", shadowlands=False),
            _sato_ring("theirs", shadowlands=True, owner=P2),
        )
    )
    sato = session.game.table.cards_by_id["sato"]

    assert effective_force(session.game, sato) == 3 + bonus
    assert effective_chi(session.game, sato) == 4 + bonus


def test_kokujin_sato_reshuffles_an_ordinary_fate_card_without_asking():
    session = _sato_game(discarded=(fate_card("spent", P1),))
    _sato_dynasty_phase(session)

    session.act(P1, ActivateAbility("sato"))
    session.submit(P1, DecisionResponse(("spent",)))

    assert session.game.pending is None
    assert [card.id for card in session.game.table.decks[DeckKey(P1, Side.FATE)].cards] == ["spent"]


def test_kokujin_sato_buys_a_shadowlands_ring_into_your_hand_for_two_chi():
    session = _sato_game(discarded=(_sato_ring("dark", shadowlands=True),))
    _sato_dynasty_phase(session)

    session.act(P1, ActivateAbility("sato"))
    session.submit(P1, DecisionResponse(("dark",)))
    session.submit(P1, DecisionResponse((SATO_TAKE,)))

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)]
    assert "dark" in {card.id for card in hand.cards}
    assert effective_chi(session.game, session.game.table.cards_by_id["sato"]) == 2


def test_kokujin_satos_chi_price_outlasts_the_turn_he_paid_it_on():
    session = _sato_game(discarded=(_sato_ring("dark", shadowlands=True),))
    _sato_dynasty_phase(session)
    session.act(P1, ActivateAbility("sato"))
    session.submit(P1, DecisionResponse(("dark",)))
    session.submit(P1, DecisionResponse((SATO_TAKE,)))

    end_turn(session)

    assert effective_chi(session.game, session.game.table.cards_by_id["sato"]) == 2


def test_kokujin_sato_may_still_just_reshuffle_the_shadowlands_ring():
    session = _sato_game(discarded=(_sato_ring("dark", shadowlands=True),))
    _sato_dynasty_phase(session)

    session.act(P1, ActivateAbility("sato"))
    session.submit(P1, DecisionResponse(("dark",)))
    session.submit(P1, DecisionResponse((SATO_RESHUFFLE,)))

    assert effective_chi(session.game, session.game.table.cards_by_id["sato"]) == 4
    assert [card.id for card in session.game.table.decks[DeckKey(P1, Side.FATE)].cards] == ["dark"]


def test_kokujin_sato_acts_only_in_the_dynasty_phase():
    session = _sato_game(discarded=(fate_card("spent", P1),))

    assert session.game.phase is not Phase.DYNASTY
    assert ActivateAbility("sato") not in session.legal_actions(P1)
