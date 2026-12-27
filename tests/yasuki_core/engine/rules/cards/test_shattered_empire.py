from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
import pytest
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace

from yasuki_core import ruleset
from yasuki_core.bots.agents import AutoAgent
from yasuki_core.engine import ops
from yasuki_core.engine.players import PlayerId, Rulebook, Trait
from yasuki_core.engine.replay.game_log import replay
from yasuki_core.engine.rules import legality
from yasuki_core.engine.rules.abilities.activation import action_targets
from yasuki_core.engine.rules.abilities.costs import bow_cost, can_pay, declared_amount, no_cost
from yasuki_core.engine.rules.abilities.idioms import PITCH, ask_who_loses_honor
from yasuki_core.engine.rules.abilities.model import (
    Ability,
    CardLocation,
    Interrupt,
    Interruption,
    itself,
)
from yasuki_core.engine.rules.abilities.registry import (
    _ABILITIES,
    abilities_for,
    ability_for,
    ability_label,
    invest_amounts,
    register_ability,
    use_tags,
)
from yasuki_core.engine.rules.action_record import action_keywords
from yasuki_core.engine.rules.battle.records import AttackKind, AttackPhase, BattlefieldInfo
from yasuki_core.engine.rules.battle.resolution import army_force
from yasuki_core.engine.rules.board.clans import card_alignments
from yasuki_core.engine.rules.board.counts_as import Asking, counts_as
from yasuki_core.engine.rules.board.queries import (
    attack_targeting,
    attack_targets,
    has_keyword,
    personalities_in_play,
    province_zones,
    rulebook_proxy,
)
from yasuki_core.engine.rules.board.seats import has_compassion
from yasuki_core.engine.rules.cards.shattered_empire import (
    ASHIGARU,
    CAVALRY_FOLLOWER,
    DRAGON_YOJIMBO,
    ENLIGHTENED_PATH_COPY,
    FINE_SWORD,
    KAXT,
    LION_ANCESTOR,
    MEDIUM_FOLLOWER,
    MILITIA_RECRUIT,
    NAGA_FOLLOWER,
    RELENTLESS_STRONGER,
    RELENTLESS_WEAKER,
    SANCTIONED_DUEL_ACCEPT,
    SANCTIONED_DUEL_REFUSE,
    SANJIROS_ARMOR,
    SUITEIRUS_PODLING,
    TAMORI_TSUSHIMA_CREATE,
    THE_IVORY_COURTROOM_FAVOR,
    THE_IVORY_COURTROOM_RECRUIT,
)
from yasuki_core.engine.rules.duel.procedure import declare_duel
from yasuki_core.engine.rules.effects import (
    AdjustCounter,
    AttachCard,
    Bow,
    Destroy,
    Discard,
    DiscardFromHand,
    Dishonor,
    DrawCard,
    Fear,
    GainHonor,
    GrantModifier,
    GrantNegation,
    Invest,
    MeleeAttack,
    Move,
    Negated,
    PutIntoPlay,
    RangedAttack,
    Recruit as RecruitEffect,
    RevokeGrants,
    StartDuel,
    Straighten,
    TakeFavor,
)
from yasuki_core.engine.rules.gold.cost import effective_gold_cost
from yasuki_core.engine.rules.gold.discounts import (
    INVEST_DISCOUNTS,
    effective_recruit_discount,
    invest_discount,
)
from yasuki_core.engine.rules.gold.production import effective_gold_production
from yasuki_core.engine.rules.interrupts import forecast
from yasuki_core.engine.rules.legality import recruit_cost
from yasuki_core.engine.rules.projection import project
from yasuki_core.engine.rules.rulebook import proxies
from yasuki_core.engine.rules.rulebook.equip import equip_discount_onto, equip_targets, may_attach
from yasuki_core.engine.rules.rulebook.favor_payment import DISCARD_THE_FAVOR, is_favor_action
from yasuki_core.engine.rules.rulebook.joining import may_join
from yasuki_core.engine.rules.rulebook.kharmic import (
    KHARMIC_DRAW,
    KHARMIC_REFILL,
    is_kharmic_action,
)
from yasuki_core.engine.rules.rulebook.lobby import LOBBY, is_lobby, lobby_bonus
from yasuki_core.engine.rules.rulebook.recruit import (
    RECRUIT,
    RECRUIT_WITH_INVEST,
    proclaim_gain_effects,
    recruit_effects,
)
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.state_based_actions import dishonor_threshold, honor_victory_threshold
from yasuki_core.engine.rules.stats.calculation import effective_stat
from yasuki_core.engine.rules.stats.card_values import (
    effective_chi,
    effective_force,
    effective_personal_honor,
    effective_province_strength,
)
from yasuki_core.engine.rules.stats.ongoing_grants import named_duel_stat
from yasuki_core.engine.rules.triggers import (
    answered_action,
    fire,
    pay_costs,
    resolve_action_effects,
    resolve_effects,
)
from yasuki_core.engine.rules.turn import action_sequence, sequence
from yasuki_core.engine.rules.turn.action_sequence import submit
from yasuki_core.engine.rules.turn.sequence import run_stack
from yasuki_core.engine.rules.turn.structure import END_OF_TURN, Phase, RoundKind
from yasuki_core.engine.rules.units.composition import unit_force
from yasuki_core.engine.rules.units.membership import attachments_of
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.actions import (
    ActionTiming,
    ActivateAbility,
    DeclareAttack,
    Equip,
    Pass,
    PlayInterrupt,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    ArrangeCards,
    ChooseAbilityTarget,
    ChooseAmount,
    ChooseCards,
    ChooseDiscard,
    ChooseInterruptTarget,
    ChooseNextTrigger,
    ChooseOption,
    ChoosePayment,
    Confirm,
    DecisionResponse,
    FocusOrStrike,
    STRIKE,
    assignment_token,
    focus_token,
)
from yasuki_core.engine.rules.vocabulary.game_events import (
    BattleResolved,
    CardDiscarded,
    ConditionFulfilled,
    Destroyed,
    Dishonored,
    EnteredPlay,
    FavorDiscarded,
)
from yasuki_core.engine.rules.vocabulary.modifiers import (
    Duration,
    Minimum,
    Modifier,
    Negation,
    SeatAbilityGrant,
    Stat,
)
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import DeckKey, Location, TableState, ZoneKey, ZoneRole, location_of
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import (
    AttachmentType,
    Element,
    IMPERIAL_FAVOR_ID,
    ONYX_LOBBY_PROXY_ID,
    Side,
)
from yasuki_core.game_pieces.counters import MASTERWORK, PLUS_1F_PLUS_1C
from yasuki_core.game_pieces.prints import (
    ActionPrint,
    AttachmentPrint,
    EventPrint,
    FatePrint,
    HoldingPrint,
    PersonalityPrint,
    RingPrint,
    RulebookPrint,
    StrongholdPrint,
    WindPrint,
)

from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    combat_segment,
    contentious_terrain,
    datasheet_favor_ability,
    dealt_table,
    end_phase,
    end_turn,
    fate_card,
    flip_stronghold,
    focus_card,
    holding,
    pay,
    personality,
    province_card,
    put_in_play,
    record_as_done,
    register,
    sensei,
    stronghold,
    terrain_at,
    token_template,
    two_seat_game,
)
from tests.yasuki_core.engine.rules.battle.test_resolution import _pass_out_the_segments
from tests.yasuki_core.engine.rules.conftest import (
    probe_ability,
    probe_challenge_cost,
    probe_challenge_restriction,
    probe_interrupt,
)
from tests.yasuki_core.engine.rules.duel.conftest import (
    CHALLENGE_ABILITY,
    CHALLENGE_PROBE,
    duel_focusing,
)
from tests.yasuki_core.engine.rules.duel.test_focus_effects import probe_focus_effect
from tests.yasuki_core.engine.rules.test_interrupts import (
    COURAGE_DOWN,
    _discard_to_interrupt,
    _fear_announced,
    _honor_card,
    _strategy,
)


P1, P2 = PlayerId.P1, PlayerId.P2


def _artist_game(*, carrying: tuple[str, ...] = (), free_handed: bool = False):
    """P1's Weapon Artist in play beside "hero", who is already carrying ``carrying`` Weapons, and
    with an empty-handed "rival" beside him when ``free_handed``."""
    game = two_seat_game()
    token_template(
        game,
        FINE_SWORD,
        name="Fine Sword",
        card_type="Item",
        keywords=("One-Handed", "Sword", "Weapon"),
        force=2,
        chi=1,
    )
    put_in_play(game, holding("artist", printed_id="weapon_artist", gold_production=6))
    put_in_play(game, personality("hero", force=3, chi=3))
    for index, keyword in enumerate(carrying):
        attached(
            game,
            attachment(f"held{index}", keywords=("Weapon", keyword), force_modifier=1),
            "hero",
        )
    if free_handed:
        put_in_play(game, personality("rival", force=3, chi=3))
    return game


def test_weapon_artist_bows_to_equip_a_created_sword():
    session = EngineSession.start(_artist_game().table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("artist"))
    session.submit(P1, DecisionResponse(("hero",)))

    game = session.game
    hero = game.table.cards_by_id["hero"]
    sword = attachments_of(game, hero)[0]
    assert sword.name == "Fine Sword"
    assert sword.is_token is True
    assert game.table.cards_by_id["artist"].bowed is True  # the cost
    assert effective_force(game, hero) == 5  # 3 printed, +2 from the sword


def test_the_created_sword_is_a_one_handed_weapon():
    """The +1C half, and the keywords the next Weapon has to fit around, come off the token print
    rather than being spelled out at the creation site."""
    session = EngineSession.start(_artist_game().table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("artist"))
    session.submit(P1, DecisionResponse(("hero",)))

    sword = attachments_of(session.game, session.game.table.cards_by_id["hero"])[0]
    assert sword.chi_modifier == 1
    assert set(sword.keywords) == {"One-Handed", "Sword", "Weapon"}


def test_weapon_artist_offers_only_the_personalities_with_a_hand_free():
    """One Weapon per Personality, so the sword has nowhere to go on the one already carrying. The
    Weapon rules judge it before it exists. The filter has to narrow the targets rather than
    withdraw the ability, which is what the empty-handed rival is here to show."""
    session = EngineSession.start(
        _artist_game(carrying=("One-Handed",), free_handed=True).table,
        P1,
        ruleset=ruleset.SHATTERED_EMPIRE,
    )

    session.act(P1, ActivateAbility("artist"))

    assert session.game.pending.candidates == ("rival",)


def test_weapon_artist_is_withheld_when_every_personality_is_carrying():
    session = EngineSession.start(
        _artist_game(carrying=("One-Handed",)).table, P1, ruleset=ruleset.SHATTERED_EMPIRE
    )

    assert ActivateAbility("artist") not in session.legal_actions(P1)


def test_weapon_artist_is_withheld_while_bowed():
    """His bow is the cost, so a Weapon Artist who has already bowed for gold makes nothing."""
    session = EngineSession.start(_artist_game().table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.game.table.cards_by_id["artist"].bow()

    assert ActivateAbility("artist") not in session.legal_actions(P1)


def test_the_created_sword_leaves_the_game_with_its_personality():
    """A created card has no discard pile: it exists only in play, so a destroyed unit takes it off
    the table entirely rather than into the pile its Personality goes to."""
    session = EngineSession.start(_artist_game().table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P1, ActivateAbility("artist"))
    session.submit(P1, DecisionResponse(("hero",)))
    game = session.game
    sword_id = attachments_of(game, game.table.cards_by_id["hero"])[0].id

    resolve_effects(game, [Destroy("hero", P1)])

    discard = game.table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)]
    assert sword_id not in game.table.cards_by_id
    assert [card.id for card in discard.cards] == ["hero"]


def test_weapon_artist_replays_to_the_same_board():
    session = EngineSession.start(_artist_game().table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P1, ActivateAbility("artist"))
    session.submit(P1, DecisionResponse(("hero",)))

    assert replay(session.log).table == session.game.table


# --- Hida Sanjiro ---


def _sanjiro_game():
    """A Dynasty phase with Sanjiro face-up in a Province and gold enough for his Invest."""
    state = TableState.empty_two_seat()
    token_template(
        state, SANJIROS_ARMOR, name="Armor", card_type="Item", keywords=("Armor",), force=2
    )
    put_in_play(state, stronghold(P1, gold_production=8))
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, holding("refill", owner=P1))]
    sanjiro = register(
        state, personality("sanjiro", force=4, chi=2, printed_id="hida_sanjiro", gold_cost=6)
    )
    sanjiro.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(sanjiro)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    return session


def test_hida_sanjiro_invests_in_his_own_armor():
    session = _sanjiro_game()

    session.act(P1, ActivateAbility("sanjiro", RECRUIT_WITH_INVEST))
    pay(session, P1)

    game = session.game
    sanjiro = game.table.cards_by_id["sanjiro"]
    armor = attachments_of(game, sanjiro)[0]
    assert armor.name == "Armor"
    assert armor.is_token is True
    assert effective_force(game, sanjiro) == 6  # 4 printed, +2 worn


def test_hida_sanjiro_recruited_plainly_wears_nothing():
    session = _sanjiro_game()

    session.act(P1, ActivateAbility("sanjiro", RECRUIT))
    pay(session, P1)

    assert attachments_of(session.game, session.game.table.cards_by_id["sanjiro"]) == ()


def _edict_game(
    *, clan: str | None = ruleset.CRANE, in_play: tuple[str, ...] = ()
) -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1, clan=clan)))
    for card_id in in_play:
        already = (
            "way_of_the_crane_experienced" if card_id == "first" else "way_of_the_lion_experienced"
        )
        put_in_play(state, register(state, _edict(card_id, already)))
    crane = register(state, _edict("crane", "way_of_the_crane_experienced"))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(crane)
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _edict(card_id: str, printed_id: str) -> L5RCard:
    return L5RCard.of(
        ActionPrint,
        id=card_id,
        name=printed_id,
        printed_id=card_id if printed_id is None else printed_id,
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
        keywords=(keywords.EDICT,),
    )


def _play_the_edict(session: EngineSession) -> None:
    session.act(P1, PlayStrategy("crane", "enter"))
    while session.game.pending is not None:
        session.submit(P1, DecisionResponse(()))


def test_an_edict_puts_itself_into_play_rather_than_being_discarded():
    """Step F discards a played Strategy "unless it is now in play", the exception an Edict is."""
    session = _edict_game()

    _play_the_edict(session)

    game = session.game
    assert "crane" in {card.id for card in game.table.battlefield.cards}
    discard = game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)]
    assert "crane" not in {card.id for card in discard.cards}


def test_an_edict_discards_the_one_already_out():
    """One Edict at a time (ShE datasheet, Edicts)."""
    session = _edict_game(in_play=("lion",))

    _play_the_edict(session)

    in_play = {card.id for card in session.game.table.battlefield.cards}
    assert "crane" in in_play and "lion" not in in_play


def test_an_edict_naming_a_clan_is_not_offered_to_another():
    session = _edict_game(clan=ruleset.LION)

    assert PlayStrategy("crane", "enter") not in session.legal_actions(P1)


def test_a_second_copy_of_an_edict_discards_the_first():
    """A copy of itself is one of "your other Edicts in play". Only Be Prepared to Dig Two Graves
    exempts copies, and it says so."""
    session = _edict_game(in_play=("first",))

    _play_the_edict(session)

    game = session.game
    in_play = {card.id for card in game.table.battlefield.cards}
    assert "crane" in in_play, "the copy just played is the one that stays"
    assert "first" not in in_play
    discard = game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)]
    assert "first" in {card.id for card in discard.cards}


def _crane_edict_in_play(
    *, hand: tuple[str, ...] = ("held",), deck: tuple[str, ...] = ("top",)
) -> GameState:
    """Way of the Crane in play for a Crane seat, with ``hand`` in hand and ``deck`` on top of the
    Fate deck, just after the seat's own action discarded the Favor."""
    state = TableState.empty_two_seat()
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    put_in_play(state, register(state, stronghold(P1, clan=ruleset.CRANE)))
    put_in_play(state, register(state, _edict("crane", "way_of_the_crane_experienced")))
    for index in range(3):
        province_card(state, f"p1-prov{index}", seat=P1, index=index)
    for card_id in hand:
        state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, fate_card(card_id, P1)))
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card(c, P1)) for c in deck]
    game = GameState.start(state, P1, seed=0, ruleset=ruleset.SHATTERED_EMPIRE)
    game.action_record.seat = P1
    record_as_done(game, FavorDiscarded(P1))
    return game


CRANE_DRAW = ActivateAbility("crane", "draw_and_discard")


def _hand_ids(game: GameState) -> list[str]:
    return [card.id for card in game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards]


def test_way_of_the_crane_gives_one_lobby_bonus_per_province():
    game = _crane_edict_in_play()  # three Provinces
    assert lobby_bonus(game, P1) == 3

    first, _ = next(province_zones(game, P1))
    ops.destroy_province(game.table, P1, first)

    assert lobby_bonus(game, P1) == 2


def test_way_of_the_crane_is_offered_in_the_response_step_after_your_action_discards_the_favor():
    """A trait worded "after your action", offered where a Response is so the seat orders it among
    the other answers to the same action, or passes it."""
    game = _crane_edict_in_play()

    assert sequence.open_response_window(game) is True

    assert CRANE_DRAW in legality.legal_actions(game, P1)


def test_way_of_the_crane_draws_then_discards_as_a_trait(reacting):
    """The card just drawn is among the ones offered for the discard, and the discard is the
    trait's doing rather than an action's. A Response's doings stay off the action record, so the
    cause is read by a card reacting to the discard."""
    game = _crane_edict_in_play()
    put_in_play(game, holding("witness", printed_id="crane_discard_witness"))
    causes = []

    def witness(ctx):
        causes.append(ctx.event.cause)
        return []

    reacting(CardDiscarded, "crane_discard_witness", witness)
    sequence.open_response_window(game)

    action_sequence.perform(game, CRANE_DRAW)

    assert isinstance(game.pending, ChooseDiscard)
    assert set(game.pending.candidates) == {"held", "top"}
    assert _hand_ids(game) == ["held", "top"]
    submit(game, DecisionResponse(("top",)))

    assert _hand_ids(game) == ["held"]
    discard = game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)]
    assert "top" in {card.id for card in discard.cards}
    assert causes == [Trait("crane")]


def test_way_of_the_crane_is_a_trait_and_escapes_a_negation_of_actions_from_strategies():
    game = _crane_edict_in_play()
    negation = Negation("ring", END_OF_TURN, source_kind=ActionPrint)
    resolve_effects(game, [GrantNegation(negation)])
    sequence.open_response_window(game)

    action_sequence.perform(game, CRANE_DRAW)

    assert _hand_ids(game) == ["held", "top"]


def test_way_of_the_crane_does_not_offer_the_imperial_favor_as_its_discard():
    game = _crane_edict_in_play()
    resolve_effects(game, [TakeFavor(P1)])
    sequence.open_response_window(game)

    action_sequence.perform(game, CRANE_DRAW)

    assert set(game.pending.candidates) == {"held", "top"}


def test_way_of_the_crane_draws_once_per_turn():
    game = _crane_edict_in_play(deck=("top", "second"))
    sequence.open_response_window(game)
    action_sequence.perform(game, CRANE_DRAW)
    submit(game, DecisionResponse(("held",)))
    record_as_done(game, FavorDiscarded(P1))

    assert sequence.open_response_window(game) is False


def test_passing_on_way_of_the_crane_keeps_it_for_later_in_the_turn():
    game = _crane_edict_in_play()
    sequence.open_response_window(game)
    while game.round.kind is RoundKind.RESPONSE:
        action_sequence.perform(game, Pass())
    assert _hand_ids(game) == ["held"]
    record_as_done(game, FavorDiscarded(P1))

    assert sequence.open_response_window(game) is True


def test_way_of_the_crane_counts_your_action_discarding_the_other_seats_favor():
    """Lies, Lies, Lies... (Experienced): "The player with :favor: discards it." Your action, so
    the trait answers it."""
    game = _crane_edict_in_play()
    record_as_done(game, FavorDiscarded(PlayerId.P2))

    assert sequence.open_response_window(game) is True

    assert CRANE_DRAW in legality.legal_actions(game, P1)


def test_way_of_the_crane_ignores_a_favor_discarded_by_the_other_seats_action():
    game = _crane_edict_in_play()
    game.action_record.seat = PlayerId.P2

    assert sequence.open_response_window(game) is False


def test_the_rulebook_favor_ability_opens_way_of_the_cranes_window():
    state = TableState.empty_two_seat()
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    put_in_play(state, register(state, stronghold(P1, clan=ruleset.CRANE)))
    put_in_play(state, register(state, _edict("crane", "way_of_the_crane_experienced")))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, fate_card("spent", P1)))
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("top", P1))]
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    TakeFavor(P1).perform(session.game)

    session.act(P1, datasheet_favor_ability("discard_to_draw"))
    session.submit(P1, DecisionResponse(("spent",)))

    assert session.game.round.kind is RoundKind.RESPONSE
    assert CRANE_DRAW in session.legal_actions(P1)


def test_hida_sanjiro_with_an_item_fears_his_target():
    cards = [
        personality("sanjiro", printed_id="hida_sanjiro", force=4),
        personality("guard", owner=P2, force=4),
    ]
    session = combat_segment(cards, {"sanjiro": 0}, {"guard": 0})
    attached(session.game, attachment("gear"), "sanjiro")

    session.act(P1, ActivateAbility("sanjiro"))
    session.submit(P1, DecisionResponse(("guard",)))

    assert session.game.table.cards_by_id["guard"].bowed


def test_hida_sanjiro_without_an_item_cannot_announce_his_fear():
    cards = [
        personality("sanjiro", printed_id="hida_sanjiro", force=4),
        personality("guard", owner=P2, force=4),
    ]
    session = combat_segment(cards, {"sanjiro": 0}, {"guard": 0})
    attached(
        session.game, attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER), "sanjiro"
    )

    assert ActivateAbility("sanjiro") not in session.legal_actions(P1)


# --- Way of the Crab (Experienced) ---


def _crab_edict_in_play() -> GameState:
    """Way of the Crab in play for P1, beside P1's Fortifications "wall" and "second_wall", P1's
    plain Holding "farm" and P2's Fortification "keep"."""
    game = two_seat_game()
    put_in_play(game, _edict("crab", "way_of_the_crab_experienced"))
    put_in_play(game, holding("wall", keywords=(keywords.FORTIFICATION,)))
    put_in_play(game, holding("second_wall", keywords=(keywords.FORTIFICATION,)))
    put_in_play(game, holding("farm"))
    put_in_play(game, holding("keep", owner=P2, keywords=(keywords.FORTIFICATION,)))
    return game


def _bowed(game: GameState, card_id: str) -> bool:
    return game.table.cards_by_id[card_id].bowed


def test_way_of_the_crab_straightens_your_fortification_and_negates_its_bowing_this_turn():
    game = _crab_edict_in_play()

    resolve_effects(game, [Bow("wall")])
    assert not _bowed(game, "wall")

    resolve_effects(game, [Bow("wall")])
    assert not _bowed(game, "wall")


def test_way_of_the_crab_straightens_once_per_turn():
    game = _crab_edict_in_play()
    resolve_effects(game, [Bow("wall")])

    resolve_effects(game, [Bow("second_wall")])

    assert _bowed(game, "second_wall")


@pytest.mark.parametrize("card_id", ["farm", "keep"])
def test_way_of_the_crab_leaves_any_other_card_bowed(card_id):
    game = _crab_edict_in_play()

    resolve_effects(game, [Bow(card_id)])

    assert _bowed(game, card_id)


def test_a_fortification_whose_bowing_way_of_the_crab_negates_still_bows_to_pay_a_cost():
    game = _crab_edict_in_play()
    resolve_effects(game, [Bow("wall")])

    pay_costs(game, [Bow("wall")])

    assert _bowed(game, "wall")


def test_way_of_the_crab_gives_siege_only_to_your_opposed_personalities():
    cards = [
        _edict("crab", "way_of_the_crab_experienced"),
        personality("hero"),
        personality("idle"),
        personality("guard", owner=P2),
    ]
    session = combat_segment(cards, {"hero": 0}, {"guard": 0})
    game = session.game

    sieging = {
        card_id
        for card_id in ("hero", "idle", "guard")
        if keywords.SIEGE in effective_keywords(game, game.table.cards_by_id[card_id])
    }
    assert sieging == {"hero"}


# --- Way of the Dragon (Experienced) ---


def _dragon_game() -> EngineSession:
    """Way of the Dragon in play for P1, with "under" then "top" on P1's Fate deck. Starting the
    session begins P1's turn, so the look is already waiting."""
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1, clan=ruleset.DRAGON)))
    put_in_play(state, register(state, _edict("dragon", "way_of_the_dragon_experienced")))
    for seat in (P1, P2):
        state.decks[DeckKey(seat, Side.FATE)].cards = [
            register(state, fate_card(f"{seat.name}-{card_id}", seat))
            for card_id in ("bottom", "under", "top")
        ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _fate_deck_ids(session: EngineSession, seat: PlayerId) -> list[str]:
    return [card.id for card in session.game.table.decks[DeckKey(seat, Side.FATE)].cards]


@pytest.mark.parametrize(
    ("answer", "deck"),
    [
        ((), ["P1-bottom", "P1-under", "P1-top"]),
        (("P1-top",), ["P1-top", "P1-bottom", "P1-under"]),
    ],
    ids=["kept", "bottomed"],
)
def test_way_of_the_dragon_looks_at_the_top_card_after_your_turn_begins(answer, deck):
    session = _dragon_game()
    assert session.game.look.card_ids == ("P1-top",)

    session.submit(P1, DecisionResponse(answer))

    assert session.game.look is None
    assert _fate_deck_ids(session, P1) == deck


def test_way_of_the_dragon_looks_only_when_its_controllers_turn_begins():
    session = _dragon_game()
    session.submit(P1, DecisionResponse(()))

    end_turn(session)

    assert session.game.active is P2
    assert session.game.look is None
    assert session.game.pending is None


def _ring_card(card_id: str, owner: PlayerId) -> L5RCard:
    return L5RCard.of(
        RingPrint, id=card_id, printed_id=card_id, name=card_id, side=Side.FATE, owner=owner
    )


def test_way_of_the_dragon_lobby_bonus_counts_printed_rings_in_play_and_in_discard_piles():
    game = two_seat_game()
    put_in_play(game, _edict("dragon", "way_of_the_dragon_experienced"))
    put_in_play(game, _ring_card("mine", P1))
    put_in_play(game, _ring_card("theirs", P2))
    put_in_play(game, holding("heart", printed_id="shinseis_heart"))
    for seat, card in (
        (P1, _ring_card("discarded", P1)),
        (P2, _edict("other_dragon", "way_of_the_dragon_experienced")),
    ):
        game.table.zones[ZoneKey(seat, ZoneRole.FATE_DISCARD)].add(register(game.table, card))

    assert lobby_bonus(game, P1) == 3


def test_way_of_the_dragon_in_hand_counts_as_a_ring_for_an_action_but_not_a_trait():
    game = two_seat_game()
    held = _edict("dragon", "way_of_the_dragon_experienced")
    game.table.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(game.table, held))
    asker = put_in_play(game, holding("asker"))

    assert counts_as(game, held, RingPrint, Asking.action(asker))
    assert not counts_as(game, held, RingPrint, Asking.trait(asker))


def test_way_of_the_dragon_looks_at_nothing_from_an_empty_fate_deck():
    session = _dragon_game()
    session.submit(P1, DecisionResponse(()))
    session.game.table.decks[DeckKey(P1, Side.FATE)].cards = []

    end_turn(session)
    end_turn(session)

    assert session.game.active is P1
    assert session.game.look is None


# --- Way of the Spider (Experienced) ---

DARK_VIRTUE_PROBE = "dark_virtue_probe"


DARK_VIRTUE_ABILITY = Ability(
    timings=(ActionTiming.BATTLE,),
    cost=no_cost,
    targets=lambda game, node, source: ["raider"],
    effects=lambda game, node, source, target: [GainHonor(source.owner, 1)],
    located_at=(CardLocation.HAND,),
)


DARK_VIRTUE_INTERRUPT = Interrupt(
    answers=Bow, interrupt=lambda game, source, bow: Interruption(Negated(bow))
)


BOW_PROBE = "bow_the_guard_probe"


BOW_ABILITY = Ability(
    timings=(ActionTiming.BATTLE,),
    cost=no_cost,
    targets=lambda game, node, source: ["guard"],
    effects=lambda game, node, source, target: [Bow(target.id)],
)


def _spider_battle(*, way_in_play: bool = True, guard_follower: bool = False) -> EngineSession:
    """P1's raider faces P2's guard, with a Dark Virtue in P1's Fate discard pile, a Holding
    producing 2 Gold, and Way of the Spider in play for P1 unless ``way_in_play`` is False."""
    cards = [
        personality("raider", printed_id=BOW_PROBE),
        personality("guard", owner=P2),
        holding("mine", gold_production=2),
    ]
    if way_in_play:
        cards.append(_edict("spider", "way_of_the_spider_experienced"))
    attachments = ()
    if guard_follower:
        follower = attachment("ashigaru", owner=P2, attachment_type=AttachmentType.FOLLOWER)
        attachments = ((follower, "guard"),)
    session = combat_segment(cards, {"raider": 0}, {"guard": 0}, attachments=attachments)
    virtue = L5RCard.of(
        ActionPrint,
        id="virtue",
        name="virtue",
        printed_id=DARK_VIRTUE_PROBE,
        side=Side.FATE,
        owner=P1,
        keywords=(keywords.DARK_VIRTUE,),
    )
    pile = session.game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)]
    pile.add(register(session.game.table, virtue))
    return session


@pytest.mark.parametrize(("way_in_play", "offered"), [(True, True), (False, False)])
def test_way_of_the_spider_gives_dark_virtues_in_your_discard_pile_discipline(way_in_play, offered):
    with probe_ability(DARK_VIRTUE_PROBE, DARK_VIRTUE_ABILITY):
        session = _spider_battle(way_in_play=way_in_play)

        assert (PlayStrategy("virtue", disciplined=True) in session.legal_actions(P1)) is offered


def test_a_dark_virtue_played_under_way_of_the_spider_costs_2_gold_and_is_banished():
    with probe_ability(DARK_VIRTUE_PROBE, DARK_VIRTUE_ABILITY):
        session = _spider_battle()
        game = session.game
        honor = game.table.seats[P1].honor

        session.act(P1, PlayStrategy("virtue", disciplined=True))
        pay(session, P1)
        session.submit(P1, DecisionResponse(("raider",)))

    assert game.table.seats[P1].honor == honor + 1
    assert game.table.cards_by_id["mine"].bowed
    banished = game.table.zones[ZoneKey(P1, ZoneRole.FATE_BANISH)].cards
    assert [card.id for card in banished] == ["virtue"]


def test_a_dark_virtue_interrupt_is_taken_from_the_discard_pile_under_way_of_the_spider():
    with (
        probe_ability(BOW_PROBE, BOW_ABILITY),
        probe_interrupt(DARK_VIRTUE_PROBE, DARK_VIRTUE_INTERRUPT),
    ):
        session = _spider_battle()
        game = session.game

        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("guard",)))
        session.act(P1, PlayInterrupt("virtue", disciplined=True))
        pay(session, P1)
        while game.round.kind is RoundKind.INTERRUPT:
            session.act(game.round.priority, Pass())

    assert not game.table.cards_by_id["guard"].bowed
    banished = game.table.zones[ZoneKey(P1, ZoneRole.FATE_BANISH)].cards
    assert [card.id for card in banished] == ["virtue"]


@pytest.mark.parametrize(
    ("kind", "reached"), [(Fear, True), (MeleeAttack, False)], ids=["fear", "melee"]
)
def test_way_of_the_spider_lets_your_fear_target_personalities_with_followers(kind, reached):
    session = _spider_battle(guard_follower=True)
    raider = session.game.table.cards_by_id["raider"]

    assert ("guard" in attack_targets(session.game, raider, kind)) is reached


# --- Doji Yasuko, Soul of Doji Takeji ---


def _yasuko_waiting(state: TableState) -> L5RCard:
    return register(
        state, personality("yasuko", printed_id="doji_yasuko_soul_of_doji_takeji", gold_cost=6)
    )


def _courtier_of(clan: str) -> L5RCard:
    return L5RCard.of(
        PersonalityPrint,
        id="courtier",
        printed_id="courtier",
        name="Courtier",
        side=Side.DYNASTY,
        owner=P1,
        chi=3,
        keywords=("Courtier",),
        clans=(clan,),
    )


def test_doji_yasuko_costs_two_less_beside_a_crane_courtier():
    game = two_seat_game()
    put_in_play(game, _courtier_of("Crane Clan"))
    yasuko = _yasuko_waiting(game.table)

    assert recruit_cost(game, yasuko) == 4


def test_doji_yasuko_is_not_discounted_by_a_courtier_of_another_clan():
    game = two_seat_game()
    put_in_play(game, _courtier_of("Lion Clan"))
    yasuko = _yasuko_waiting(game.table)

    assert recruit_cost(game, yasuko) == 6


HONORABLE_STRATEGY = "probe_honorable_strategy"


def _honorable_strategy_registered():
    register_ability(
        HONORABLE_STRATEGY,
        Ability(
            timings=(ActionTiming.OPEN,),
            label="Open: gain 1 Honor",
            cost=no_cost,
            targets=itself,
            effects=lambda game, node, source, target: [GainHonor(source.owner, 1)],
            hits_every_target=True,
            located_at=(CardLocation.HAND,),
        ),
    )


def test_doji_yasuko_draws_after_a_strategy_gains_a_player_honor():
    _honorable_strategy_registered()
    try:
        state = TableState.empty_two_seat()
        put_in_play(state, personality("yasuko", printed_id="doji_yasuko_soul_of_doji_takeji"))
        state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
            register(
                state,
                L5RCard.of(
                    ActionPrint,
                    id="probe",
                    name="Probe",
                    printed_id=HONORABLE_STRATEGY,
                    side=Side.FATE,
                    owner=P1,
                    gold_cost=0,
                ),
            )
        )
        state.decks[DeckKey(P1, Side.FATE)].cards = [
            register(
                state,
                L5RCard.of(
                    ActionPrint, id="top", printed_id="top", name="Top", side=Side.FATE, owner=P1
                ),
            )
        ]
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

        session.act(P1, PlayStrategy("probe"))
        assert ActivateAbility("yasuko") in session.legal_actions(P1)
        session.act(P1, ActivateAbility("yasuko"))

        hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
        assert [card.id for card in hand] == ["top"]
    finally:
        _ABILITIES.pop(HONORABLE_STRATEGY)


# --- Doji Meiji, Regent (Experienced) ---

MEIJI = "doji_meiji_regent_experienced"


def _meiji(**overrides) -> L5RCard:
    fields = dict(chi=5, personal_honor=2)
    fields.update(overrides)
    return personality("meiji", printed_id=MEIJI, **fields)


def test_proclaiming_meiji_asks_whether_to_gain_his_chi_instead():
    game = two_seat_game()
    meiji = put_in_play(game, _meiji())

    resolve_action_effects(game, proclaim_gain_effects(game, meiji))

    assert isinstance(game.pending, Confirm)
    assert game.pending.prompt() == "Gain 5 Honor from Proclaiming instead of 2?"
    submit(game, DecisionResponse(game.pending.candidates))
    assert game.table.seats[P1].honor == 5


def _wind_named(owner: PlayerId, printed_id: str) -> L5RCard:
    return L5RCard.of(
        WindPrint,
        id=f"{owner.name}-wind",
        name=printed_id,
        printed_id=f"{owner.name}-wind" if printed_id is None else printed_id,
        side=Side.FATE,
        owner=owner,
    )


def _p2_ready_to_lobby(
    *, meiji_bowed: bool = False, p1_wind: str | None = "kanos_alliance", p2_wind: str | None = None
) -> GameState:
    game = two_seat_game(first_player=PlayerId.P2)
    meiji = put_in_play(game, _meiji())
    if meiji_bowed:
        meiji.bow()
    if p1_wind is not None:
        put_in_play(game, _wind_named(P1, p1_wind))
    if p2_wind is not None:
        put_in_play(game, _wind_named(PlayerId.P2, p2_wind))
    game.table.seats[PlayerId.P2].honor = 10
    put_in_play(game, personality("P2-courtier", owner=PlayerId.P2, personal_honor=2))
    proxies.spawn_rulebook_proxies(game)
    return game


def _p2_may_lobby(game: GameState) -> bool:
    return any(is_lobby(action) for action in legality.legal_actions(game, PlayerId.P2))


def test_an_unbowed_meiji_stops_a_seat_without_his_controllers_wind_lobbying():
    game = _p2_ready_to_lobby()

    assert not _p2_may_lobby(game)


def test_a_seat_sharing_meijis_controllers_wind_may_lobby():
    game = _p2_ready_to_lobby(p2_wind="kanos_alliance")

    assert _p2_may_lobby(game)


def test_a_bowed_meiji_stops_nobody():
    game = _p2_ready_to_lobby(meiji_bowed=True)

    assert _p2_may_lobby(game)


def test_meiji_stops_nobody_while_his_controller_has_no_wind():
    # "Your Wind" names a Wind his controller has. Without one the clause has no referent, and
    # the ruling here is that it does nothing.
    game = _p2_ready_to_lobby(p1_wind=None)

    assert _p2_may_lobby(game)


# --- Matsu Gonshiro, Soul of Matsu Shimei ---

GONSHIRO = "matsu_gonshiro_soul_of_matsu_shimei"


def _gonshiro_in_a_province() -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P1, gold_production=8))
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, holding("refill", owner=P1))]
    gonshiro = register(state, personality("gonshiro", printed_id=GONSHIRO, gold_cost=6))
    gonshiro.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(gonshiro)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)
    return session


def test_gonshiro_is_dishonored_before_he_enters_play(reacting):
    # A card reacting to his entry sees him already dishonorable (CR, Timing: "before").
    seen: list[bool] = []

    def record_seen(ctx) -> list:
        seen.append(ctx.game.table.cards_by_id[ctx.event.card_id].dishonorable)
        return []

    reacting(
        EnteredPlay,
        "entry_probe",
        record_seen,
    )
    session = _gonshiro_in_a_province()
    put_in_play(session.game, personality("probe", printed_id="entry_probe"))

    session.act(P1, ActivateAbility("gonshiro", RECRUIT))
    pay(session, P1)

    assert seen == [True]
    assert session.game.table.cards_by_id["gonshiro"] in session.game.table.battlefield.cards


def test_the_dishonoring_is_reacted_to_while_gonshiro_still_stands_in_his_province(reacting):
    reacting(
        Dishonored,
        "dishonor_probe",
        lambda ctx: [ask_who_loses_honor(ctx.game, P1, 1, ctx.card.id)],
    )
    session = _gonshiro_in_a_province()
    put_in_play(session.game, personality("probe", printed_id="dishonor_probe"))

    session.act(P1, ActivateAbility("gonshiro", RECRUIT))
    pay(session, P1)

    game = session.game
    assert isinstance(game.pending, ChooseOption)
    assert game.table.cards_by_id["gonshiro"] not in game.table.battlefield.cards
    session.submit(P1, DecisionResponse(("P2",)))
    assert game.table.cards_by_id["gonshiro"] in game.table.battlefield.cards
    assert game.table.cards_by_id["gonshiro"].dishonorable
    assert [card.id for card in game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)].cards] == [
        "refill"
    ]


def test_gonshiros_dishonoring_is_not_offered_at_the_recruits_interrupt_step():
    session = _gonshiro_in_a_province()
    game = session.game
    arrival = RecruitEffect("gonshiro", from_province=ZoneKey(P1, ZoneRole.PROVINCE, 0))

    assert forecast(game, tuple(recruit_effects(game, arrival))) == (arrival,)


def _gonshiro_attacking(*, dishonored: bool = True) -> EngineSession:
    """Gonshiro attacks into a 9-Gold unit and a 10-Gold one, with the Combat Segment open and the
    Defender passed."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("gonshiro", printed_id=GONSHIRO, force=4, personal_honor=2))
    put_in_play(state, personality("cheap", owner=P2, force=2, gold_cost=5))
    attached(state, attachment("blade", attachment_type=AttachmentType.ITEM, gold_cost=4), "cheap")
    put_in_play(state, personality("costly", owner=P2, force=2, gold_cost=10))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    if dishonored:
        session.game.table.cards_by_id["gonshiro"].dishonor()
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("gonshiro@0",)))
    session.submit(P2, DecisionResponse(("cheap@0", "costly@0")))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    while session.game.attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    session.act(P2, Pass())
    return session


def test_gonshiro_reaches_only_a_unit_costing_nine_or_less():
    session = _gonshiro_attacking()

    session.act(P1, ActivateAbility("gonshiro"))

    assert session.game.pending.candidates == ("cheap",)


def test_gonshiro_rehonors_to_destroy_the_unit_and_commits_seppuku_after_the_battle():
    session = _gonshiro_attacking()

    session.act(P1, ActivateAbility("gonshiro"))
    session.submit(P1, DecisionResponse(("cheap",)))
    on_board = {card.id for card in session.game.table.battlefield.cards}
    assert not session.game.table.cards_by_id["gonshiro"].dishonorable
    assert "cheap" not in on_board and "blade" not in on_board
    assert "gonshiro" in on_board

    session.act(P2, Pass())
    session.act(P1, Pass())

    gonshiro = session.game.table.cards_by_id["gonshiro"]
    assert gonshiro in session.game.table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)].cards
    assert not gonshiro.dishonorable
    # The 2 is for destroying the 10-Gold unit in resolution. Seppuku rehonors him first, so his
    # own death costs nothing.
    assert session.game.table.seats[P1].honor == 2


def test_gonshiro_is_withheld_while_honorable():
    session = _gonshiro_attacking(dishonored=False)

    assert ActivateAbility("gonshiro") not in session.legal_actions(P1)


# --- Moto Tsuneo, Soul of Moto Tsume ---


def _tsuneo(owner: PlayerId = P1) -> L5RCard:
    return personality("tsuneo", printed_id="moto_tsuneo_soul_of_moto_tsume", owner=owner)


@pytest.mark.parametrize(("tsuneo_at", "bowed"), [(0, True), (1, False)], ids=["here", "elsewhere"])
def test_tsuneo_bows_the_honorable_personalities_in_his_army_as_the_combat_segment_begins(
    tsuneo_at, bowed
):
    cards = [
        _tsuneo(),
        personality("honorable", personal_honor=1),
        personality("honorless", personal_honor=0),
        personality("enemy", owner=P2, personal_honor=2),
    ]
    attackers = {"tsuneo": tsuneo_at, "honorable": 0, "honorless": 0}

    session = combat_segment(cards, attackers, {"enemy": 0})

    cards_by_id = session.game.table.cards_by_id
    assert cards_by_id["honorable"].bowed is bowed
    assert not cards_by_id["honorless"].bowed
    assert not cards_by_id["enemy"].bowed
    assert not cards_by_id["tsuneo"].bowed


@pytest.mark.parametrize(("honor", "joins"), [(0, True), (1, False)])
def test_tsuneo_will_not_join_a_player_with_1_or_higher_family_honor(honor, joins):
    game = two_seat_game()
    game.table.seats[P1].honor = honor
    tsuneo = register(game.table, _tsuneo())

    assert may_join(game, P1, tsuneo) is joins


def test_tsuneo_loses_4_honor_as_he_enters_play():
    game = two_seat_game()
    tsuneo = register(game.table, _tsuneo())

    resolve_effects(game, [PutIntoPlay(tsuneo.id)])

    assert game.table.seats[P1].honor == -4


# --- Shinjo Mayuko, Soul of Shinjo Wei ---

MAYUKO = "shinjo_mayuko_soul_of_shinjo_wei"


def _mayuko_attacking(*, dishonored: bool = False) -> EngineSession:
    """Mayuko attacks alone into three defenders, one too strong for either of her attacks, and
    the Combat Segment is open with the Defender having passed."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("mayuko", printed_id=MAYUKO, force=2))
    put_in_play(state, personality("weak", owner=P2, force=3))
    put_in_play(state, personality("weaker", owner=P2, force=2))
    put_in_play(state, personality("strong", owner=P2, force=5))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    if dishonored:
        session.game.table.cards_by_id["mayuko"].dishonor()
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("mayuko@0",)))
    session.submit(P2, DecisionResponse(("weak@0", "weaker@0", "strong@0")))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    while session.game.attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    session.act(P2, Pass())
    return session


def test_mayuko_dishonors_herself_for_two_consecutive_melee_attacks():
    session = _mayuko_attacking()

    session.act(P1, ActivateAbility("mayuko"))
    session.submit(P1, DecisionResponse(("weak",)))
    asked = session.game.pending
    assert asked is not None and set(asked.candidates) == {"weaker", "strong"}
    session.submit(P1, DecisionResponse(("weaker",)))

    table = session.game.table
    assert table.cards_by_id["mayuko"].dishonorable
    assert "weak" not in {card.id for card in table.battlefield.cards}
    assert "weaker" not in {card.id for card in table.battlefield.cards}
    assert "strong" in {card.id for card in table.battlefield.cards}


def test_mayuko_cannot_pay_her_dishonoring_twice():
    session = _mayuko_attacking(dishonored=True)

    assert ActivateAbility("mayuko") not in session.legal_actions(P1)


# --- Togashi Toyonobu, Soul of Togashi Binya ---


@pytest.mark.parametrize(
    ("target_force", "penalty"),
    [(5, 0), (1, 0), (2, -3)],
    ids=["lowered", "raised", "raised_from_below_zero"],
)
def test_togashi_toyonobu_sets_a_target_personalitys_force_to_his_own(target_force, penalty):
    session = combat_segment(
        [
            personality("toyonobu", printed_id="togashi_toyonobu_soul_of_togashi_binya", force=2),
            personality("target", owner=P2, force=target_force),
        ],
        {"toyonobu": 0},
        {"target": 0},
    )
    if penalty:
        session.game.ongoing.append(
            Modifier("penalty", "target", Stat.FORCE, penalty, Duration.UNTIL_END_OF_TURN)
        )

    session.act(P1, ActivateAbility("toyonobu"))
    session.submit(P1, DecisionResponse(("target",)))

    target = session.game.table.cards_by_id["target"]
    assert effective_force(session.game, target) == 2


# --- Daidoji Tashiko ---


def _tashiko_defending(*, raider_force: int, courtier: bool = False) -> EngineSession:
    """P1 attacks P2's Province with a raider of ``raider_force``. P2 defends with Tashiko (Force
    3), beside a Courtier of Personal Honor 3 when asked, and the session is left in the Engage
    Segment with the Defender holding the opportunity."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("raider", force=raider_force))
    put_in_play(state, personality("tashiko", owner=P2, printed_id="daidoji_tashiko", force=3))
    defenders = ["tashiko@0"]
    if courtier:
        put_in_play(
            state,
            personality(
                "courtier", owner=P2, personal_honor=3, keywords=(keywords.COURTIER,), force=1
            ),
        )
        defenders.append("courtier@0")
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("raider@0",)))
    session.submit(P2, DecisionResponse(tuple(defenders)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    return session


def _resolve_the_battle(session: EngineSession) -> None:
    while session.game.attack.current is not None:
        session.act(session.game.round.priority, Pass())


def test_tashiko_gains_the_highest_courtier_honor_as_force_while_opposed():
    session = _tashiko_defending(raider_force=1, courtier=True)

    assert effective_force(session.game, session.game.table.cards_by_id["tashiko"]) == 3 + 3


def test_tashiko_gains_nothing_from_an_army_without_courtiers():
    session = _tashiko_defending(raider_force=1)

    assert effective_force(session.game, session.game.table.cards_by_id["tashiko"]) == 3


def test_tashiko_gains_honor_after_a_battle_that_leaves_her_province_standing():
    session = _tashiko_defending(raider_force=1)
    session.act(P2, ActivateAbility("tashiko"))
    honor_before_resolution = session.game.table.seats[P2].honor

    _resolve_the_battle(session)

    outcome = session.game.attack.battlefields[0].outcome
    assert outcome.province_destroyed is False
    assert session.game.table.seats[P2].honor == honor_before_resolution + outcome.honor[P2] + 2


def test_tashiko_gains_nothing_when_her_province_falls():
    session = _tashiko_defending(raider_force=9)
    session.act(P2, ActivateAbility("tashiko"))

    _resolve_the_battle(session)

    outcome = session.game.attack.battlefields[0].outcome
    assert outcome.province_destroyed is True
    assert session.game.table.seats[P2].honor == outcome.honor.get(P2, 0)


# --- The five Rings ---

MOVE_PROBE = "probe_battle_move_an_enemy_home"


def _ring(card_id: str, printed_id: str, owner: PlayerId = P1) -> L5RCard:
    return L5RCard.of(
        RingPrint,
        id=card_id,
        name=printed_id,
        printed_id=card_id if printed_id is None else printed_id,
        side=Side.FATE,
        owner=owner,
    )


def _ring_game(*in_play: L5RCard, held: tuple[L5RCard, ...] = ()) -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    for card in in_play:
        put_in_play(state, register(state, card))
    for card in held:
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _answer_until_settled(session: EngineSession, *answers: str) -> None:
    """Answer each decision the action raises: a named answer where one of ``answers`` is among
    the candidates, an empty answer to everything else, payments included."""
    pending = session.game.pending
    while pending is not None:
        named = [each for each in answers if each in getattr(pending, "candidates", ())]
        session.submit(pending.seat, DecisionResponse(tuple(named[:1])))
        pending = session.game.pending


def _in_play(session: EngineSession) -> set[str]:
    return {card.id for card in session.game.table.battlefield.cards}


def _fate_discard(session: EngineSession, seat: PlayerId) -> set[str]:
    pile = session.game.table.zones[ZoneKey(seat, ZoneRole.FATE_DISCARD)]
    return {card.id for card in pile.cards}


def _ring_of_air_unit_game() -> EngineSession:
    """P1 holding the Ring, a bowed Personality carrying a bowed Follower, and a second bowed
    Personality in a unit of his own."""
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    put_in_play(state, personality("samurai"))
    attached(state, attachment("guard", attachment_type=AttachmentType.FOLLOWER), "samurai")
    put_in_play(state, personality("other"))
    put_in_play(state, register(state, _ring("air", "ring_of_air")))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    for card_id in ("samurai", "guard", "other"):
        session.game.table.cards_by_id[card_id].bow()
    return session


def test_ring_of_air_straightens_two_bowed_cards_of_one_unit():
    session = _ring_of_air_unit_game()

    session.act(P1, ActivateAbility("air", "air"))
    session.submit(P1, DecisionResponse(("samurai", "guard")))

    cards = session.game.table.cards_by_id
    assert not cards["samurai"].bowed and not cards["guard"].bowed
    assert cards["air"].bowed


def test_ring_of_air_asks_for_both_cards_before_either_straightens():
    session = _ring_of_air_unit_game()

    session.act(P1, ActivateAbility("air", "air"))

    pending = session.game.pending
    assert isinstance(pending, ChooseAbilityTarget)
    assert (pending.minimum, pending.maximum) == (1, 2)
    assert session.game.table.cards_by_id["samurai"].bowed
    # Both cards of the unit stay on offer after the first is picked, and the other unit does not.
    assert set(pending.selectable(DecisionResponse(("samurai",)))) == {"samurai", "guard"}
    assert pending.accepts(DecisionResponse(("samurai", "other"))) is False


def test_ring_of_air_asks_for_its_targets_without_restating_the_count():
    # The prompt composes the count, so a targeting message that spells it out again reads "Target
    # 1 to 2 of one or two of your bowed cards".
    session = _ring_of_air_unit_game()

    session.act(P1, ActivateAbility("air", "air"))

    assert session.game.pending.prompt().endswith("target 1 or 2 of your bowed cards in one unit")


def test_ring_of_air_straightens_one_card_of_a_unit_of_one():
    session = _ring_of_air_unit_game()

    session.act(P1, ActivateAbility("air", "air"))
    session.submit(P1, DecisionResponse(("other",)))

    cards = session.game.table.cards_by_id
    assert not cards["other"].bowed
    assert cards["samurai"].bowed and cards["guard"].bowed


def test_ring_of_air_is_not_offered_with_nothing_bowed_to_straighten():
    session = _ring_game(personality("samurai"), _ring("air", "ring_of_air"))

    assert ActivateAbility("air", "air") not in session.legal_actions(P1)


def test_ring_of_air_pitched_from_hand_straightens_one_and_is_discarded():
    session = _ring_game(personality("samurai"), held=(_ring("air", "ring_of_air"),))
    session.game.table.cards_by_id["samurai"].bow()

    session.act(P1, PlayStrategy("air", PITCH))
    _answer_until_settled(session, "samurai")

    assert not session.game.table.cards_by_id["samurai"].bowed
    assert "air" in _fate_discard(session, P1)


def test_ring_of_the_void_has_no_action_entry_and_draws_as_an_open_action():
    session = _ring_game(
        _ring("void", "ring_of_the_void"), held=(_ring("held", "ring_of_the_void"),)
    )
    state = session.game.table
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("top", P1))]
    assert PlayStrategy("held", "enter") not in session.legal_actions(P1)

    session.act(P1, ActivateAbility("void", "void"))

    hand = [card.id for card in state.zones[ZoneKey(P1, ZoneRole.HAND)].cards]
    assert hand == ["held", "top"]
    # The draw fulfills the held Ring's "Play if", which is answered before the action's discard
    # (CR 20F, Timing).
    entry = session.game.pending
    assert isinstance(entry, Confirm) and entry.source_id == "held"
    session.submit(P1, DecisionResponse(()))
    assert isinstance(session.game.pending, ChooseDiscard)


def _enemy_personalities(game, node, source):
    return [card.id for card in personalities_in_play(game) if card.owner is not source.owner]


MOVE_ABILITY = Ability(
    timings=(ActionTiming.BATTLE,),
    label="Battle: move a target enemy Personality home",
    cost=no_cost,
    targets=_enemy_personalities,
    effects=lambda game, node, source, target: [Move(target.id, Location.home(target.owner))],
)


def _ring_battle(
    *,
    raider_printed_id: str | None = None,
    guard_force: int = 3,
    raider_chi: int = 3,
    in_play: tuple[L5RCard, ...] = (),
    held: tuple[L5RCard, ...] = (),
    discarded: tuple[L5RCard, ...] = (),
) -> EngineSession:
    """P1 attacks P2's Province with a raider; P2 defends with a guard. Left in the Combat Segment
    with P1 holding the opportunity."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("raider", force=2, chi=raider_chi, printed_id=raider_printed_id))
    put_in_play(state, personality("guard", owner=P2, force=guard_force))
    for card in in_play:
        put_in_play(state, register(state, card))
    for card in held:
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    for card in discarded:
        state.zones[ZoneKey(card.owner, ZoneRole.FATE_DISCARD)].add(register(state, card))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("raider@0",)))
    session.submit(P2, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    while session.game.attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    if session.game.round.priority is not P1:
        session.act(P2, Pass())
    return session


def test_ring_of_fire_lowers_an_enemy_personalitys_force_for_the_turn():
    session = _ring_battle(guard_force=6, in_play=(_ring("fire", "ring_of_fire"),))

    session.act(P1, ActivateAbility("fire", "fire"))
    _answer_until_settled(session, "guard")

    assert effective_force(session.game, session.game.table.cards_by_id["guard"]) == 6 - 4


DUEL_PROBE = "probe_battle_challenge_to_a_duel"


DUEL_ABILITY = Ability(
    timings=(ActionTiming.OPEN, ActionTiming.BATTLE),
    label="Open or Battle: challenge a target enemy Personality to a duel",
    cost=no_cost,
    targets=_enemy_personalities,
    effects=lambda game, node, source, target: [StartDuel(source.id, target.id, source.id)],
)


def _focusers(p1_focus: int | None) -> tuple[L5RCard, ...]:
    """P2's Focus Value 1 card, and P1's of ``p1_focus`` when one is given."""
    cards = [focus_card("P2-fv", P2, 1)]
    if p1_focus is not None:
        cards.append(focus_card("P1-fv", P1, p1_focus))
    return tuple(cards)


def _duel(session: EngineSession) -> None:
    """P1's raider challenges P2's guard. Each seat focuses its one focusing card, if it holds one,
    the first time it is asked, and strikes after. P2 is asked first."""
    session.act(P1, ActivateAbility("raider"))
    session.submit(P1, DecisionResponse(("guard",)))
    while isinstance(session.game.pending, FocusOrStrike):
        pending = session.game.pending
        token = focus_token(f"{pending.seat.name}-fv")
        answer = token if token in pending.candidates else STRIKE
        session.submit(pending.seat, DecisionResponse((answer,)))


# --- the Edicts' Focus Effects ---


def _edict_duel(
    edict_id: str,
    *,
    holder: PlayerId = P1,
    p1_focus: int | None = 1,
    guard_force: int = 3,
    raider_chi: int = 3,
) -> EngineSession:
    """A duel inside a battle with the named Edict focused by ``holder``, beside P2's focusing card.

    The Edict is focused from hand rather than played, which is the only way its Focus Effect is
    reached: a card in hand is a focus source whatever else it could do. P1's raider is always the
    challenger, so ``holder`` is what tells a challenger's Edict from a challenged seat's.
    """
    edict = focus_card("edict", holder, 0, printed_id=edict_id)
    others = _focusers(p1_focus) if holder is P1 else ()
    session = _ring_battle(
        raider_printed_id=DUEL_PROBE,
        guard_force=guard_force,
        raider_chi=raider_chi,
        held=(*others, edict),
    )
    session.act(P1, ActivateAbility("raider"))
    session.submit(P1, DecisionResponse(("guard",)))
    while isinstance(session.game.pending, FocusOrStrike):
        pending = session.game.pending
        wanted = focus_token("edict") if pending.seat is holder else focus_token("P2-fv")
        answer = wanted if wanted in pending.candidates else STRIKE
        session.submit(pending.seat, DecisionResponse((answer,)))
    return session


def test_way_of_the_crab_makes_the_duel_compare_force():
    # The raider's Chi is 3 and its Force 2, and the guard is given 9 Force, so a duel on Chi goes
    # the other way.
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _edict_duel("way_of_the_crab_experienced", p1_focus=None, guard_force=9)

        outcome = session.game.duel.outcome
        assert outcome.totals == {P1: 2, P2: 9 + 1}
        assert outcome.winners == (P2,)


def test_way_of_the_crane_honors_you_and_strengthens_your_provinces_when_you_win():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _edict_duel("way_of_the_crane_experienced", raider_chi=5)

        assert session.game.duel.outcome.winners == (P1,)
        assert session.game.table.seats[P1].honor == 1
        # No Stronghold is in play, so a Province's printed base is nothing and the bonus is all
        # of its strength.
        province = ZoneKey(P1, ZoneRole.PROVINCE, 0)
        assert effective_province_strength(session.game, province) == 1


def test_way_of_the_crane_does_nothing_when_you_lose():
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _edict_duel("way_of_the_crane_experienced", p1_focus=None)

        assert session.game.duel.outcome.winners == (P2,)
        assert session.game.table.seats[P1].honor == 0
        assert effective_province_strength(session.game, ZoneKey(P1, ZoneRole.PROVINCE, 0)) == 0


def test_way_of_the_scorpion_dishonors_the_winner_only_for_the_challenged_seat():
    # P1 created the duel, so P1 focusing the Edict is the challenger and nothing happens.
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _edict_duel("way_of_the_scorpion_experienced", raider_chi=5)

        assert session.game.duel.outcome.winners == (P1,)
        assert session.game.table.cards_by_id["raider"].dishonorable is False


def test_way_of_the_scorpion_dishonors_the_winner_for_the_seat_that_was_challenged():
    # P2 is the challenged seat, so its Edict dishonors whoever won, which here is P2's own guard.
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _edict_duel("way_of_the_scorpion_experienced", holder=P2, raider_chi=1)

        assert session.game.duel.outcome.winners == (P2,)
        assert session.game.table.cards_by_id["guard"].dishonorable is True


def _ring_of_fire_offered(session: EngineSession) -> bool:
    pending = session.game.pending
    return isinstance(pending, Confirm) and pending.candidates == ("fire",)


@pytest.mark.parametrize(
    ("raider_chi", "focus"),
    [(2, 3), (3, 2)],
    ids=["entered with the lower duel stat", "entered level"],
)
def test_ring_of_fire_is_offered_after_winning_a_battle_duel_entered_without_the_higher_stat(
    raider_chi, focus
):
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _ring_battle(
            raider_printed_id=DUEL_PROBE,
            raider_chi=raider_chi,
            held=(_ring("fire", "ring_of_fire"), *_focusers(focus)),
        )
        _duel(session)

        assert _ring_of_fire_offered(session)
        session.submit(P1, DecisionResponse(("fire",)))

    assert "fire" in _in_play(session)


@pytest.mark.parametrize(
    "raider_chi",
    [5, 2],
    ids=["won having entered with the higher duel stat", "lost"],
)
def test_ring_of_fire_is_not_offered_after_a_duel_won_on_the_higher_stat_or_lost(raider_chi):
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = _ring_battle(
            raider_printed_id=DUEL_PROBE,
            raider_chi=raider_chi,
            held=(_ring("fire", "ring_of_fire"), *_focusers(None)),
        )
        _duel(session)

        assert not _ring_of_fire_offered(session)


def test_ring_of_fire_is_not_offered_after_winning_a_duel_outside_a_battle():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("raider", chi=2, printed_id=DUEL_PROBE))
    put_in_play(state, personality("guard", owner=P2))
    for card in (_ring("fire", "ring_of_fire"), *_focusers(3)):
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    with probe_ability(DUEL_PROBE, DUEL_ABILITY):
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        _duel(session)

        assert not _ring_of_fire_offered(session)


def test_ring_of_water_moves_a_personality_to_the_battlefield_and_another_home():
    session = _ring_battle(in_play=(_ring("water", "ring_of_water"), personality("reserve")))

    session.act(P1, ActivateAbility("water", "water"))
    _answer_until_settled(session, "reserve")
    table = session.game.table
    assert location_of(table, table.cards_by_id["reserve"]).battlefield == 0

    session.act(P2, Pass())
    table.cards_by_id["water"].unbow()
    session.act(P1, ActivateAbility("water", "water"))
    _answer_until_settled(session, "raider")

    assert location_of(table, table.cards_by_id["raider"]).is_home


def test_ring_of_earth_negates_the_battle_actions_move():
    with probe_ability(MOVE_PROBE, MOVE_ABILITY):
        session = _ring_battle(
            raider_printed_id=MOVE_PROBE, in_play=(_ring("earth", "ring_of_earth", P2),)
        )
        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("guard",)))

        session.act(P2, PlayInterrupt("earth"))
        _answer_until_settled(session)

        table = session.game.table
        assert location_of(table, table.cards_by_id["guard"]).battlefield == 0
        assert table.cards_by_id["earth"].bowed


def test_ring_of_earth_straightened_answers_a_second_move_in_the_same_turn():
    twice = replace(MOVE_ABILITY, uses_per_turn=lambda game, card: 2)
    with probe_ability(MOVE_PROBE, twice):
        session = _ring_battle(
            raider_printed_id=MOVE_PROBE, in_play=(_ring("earth", "ring_of_earth", P2),)
        )
        for _ in range(2):
            session.act(P1, ActivateAbility("raider"))
            session.submit(P1, DecisionResponse(("guard",)))
            session.act(P2, PlayInterrupt("earth"))
            _answer_until_settled(session)
            resolve_effects(session.game, [Straighten("earth")])
            if session.game.round.priority is not P1:
                session.act(P2, Pass())

        table = session.game.table
        assert location_of(table, table.cards_by_id["guard"]).battlefield == 0


def test_ring_of_earth_pitched_from_hand_negates_the_move_and_is_discarded():
    with probe_ability(MOVE_PROBE, MOVE_ABILITY):
        session = _ring_battle(
            raider_printed_id=MOVE_PROBE, held=(_ring("earth", "ring_of_earth", P2),)
        )
        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("guard",)))

        session.act(P2, PlayInterrupt("earth"))
        _answer_until_settled(session)

        table = session.game.table
        assert location_of(table, table.cards_by_id["guard"]).battlefield == 0
        assert "earth" in _fate_discard(session, P2)


# --- The Enlightened Path of the Dragon ---

ENLIGHTENED_PATH = "the_enlightened_path_of_the_dragon"


def _fate_deck(session: EngineSession, seat: PlayerId) -> set[str]:
    return {card.id for card in session.game.table.decks[DeckKey(seat, Side.FATE)].cards}


def test_the_enlightened_path_takes_a_discarded_rings_battle_then_reshuffles_it():
    session = _ring_battle(
        guard_force=6,
        in_play=(stronghold(P1, printed_id=ENLIGHTENED_PATH),),
        discarded=(_ring("fire", "ring_of_fire"),),
    )

    session.act(P1, ActivateAbility("P1-SH"))
    _answer_until_settled(session, "fire")

    assert session.legal_actions(P1) == [Pass(), ActivateAbility("fire", ENLIGHTENED_PATH_COPY)]

    session.act(P1, ActivateAbility("fire", ENLIGHTENED_PATH_COPY))
    _answer_until_settled(session, "guard")

    assert effective_force(session.game, session.game.table.cards_by_id["guard"]) == 6 - 4
    assert "fire" in _fate_deck(session, P1)
    assert not any(isinstance(held, SeatAbilityGrant) for held in session.game.ongoing)


def test_the_enlightened_path_reshuffles_the_ring_when_the_additional_action_is_passed():
    session = _ring_battle(
        in_play=(stronghold(P1, printed_id=ENLIGHTENED_PATH),),
        discarded=(_ring("fire", "ring_of_fire"),),
    )
    session.act(P1, ActivateAbility("P1-SH"))
    _answer_until_settled(session, "fire")

    session.act(P1, Pass())

    assert "fire" in _fate_deck(session, P1)


def test_the_enlightened_path_takes_a_ring_in_play_ignoring_its_bow_cost():
    session = _ring_battle(
        guard_force=6,
        in_play=(stronghold(P1, printed_id=ENLIGHTENED_PATH), _ring("fire", "ring_of_fire")),
    )

    session.act(P1, ActivateAbility("P1-SH"))
    _answer_until_settled(session, "fire")
    session.act(P1, ActivateAbility("fire", ENLIGHTENED_PATH_COPY))
    _answer_until_settled(session, "guard")

    table = session.game.table
    assert effective_force(session.game, table.cards_by_id["guard"]) == 6 - 4
    assert not table.cards_by_id["fire"].bowed
    assert "fire" in _in_play(session)


def test_the_enlightened_path_skips_a_bowed_ring_in_play():
    session = _ring_battle(
        in_play=(stronghold(P1, printed_id=ENLIGHTENED_PATH), _ring("fire", "ring_of_fire"))
    )
    session.game.table.cards_by_id["fire"].bow()

    assert ActivateAbility("P1-SH") not in session.legal_actions(P1)


@pytest.mark.parametrize("used_as_a_battle", [False, True])
def test_the_enlightened_path_taken_as_a_battle_spends_its_interrupt(used_as_a_battle):
    with probe_ability(MOVE_PROBE, MOVE_ABILITY):
        session = _ring_battle(
            raider_printed_id=MOVE_PROBE,
            in_play=(stronghold(P1, printed_id=ENLIGHTENED_PATH),),
            discarded=(_ring("earth", "ring_of_earth"), _ring("fire", "ring_of_fire")),
        )
        if used_as_a_battle:
            session.act(P1, ActivateAbility("P1-SH"))
            _answer_until_settled(session, "fire")
            session.act(P1, ActivateAbility("fire", ENLIGHTENED_PATH_COPY))
            _answer_until_settled(session, "guard")
            session.act(P2, Pass())

        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("guard",)))

        offered = PlayInterrupt("P1-SH") in session.legal_actions(P1)
        assert offered is not used_as_a_battle


def test_the_enlightened_path_takes_a_discarded_rings_interrupt_then_spends_its_one_use():
    with probe_ability(MOVE_PROBE, MOVE_ABILITY):
        session = _ring_battle(
            raider_printed_id=MOVE_PROBE,
            in_play=(stronghold(P2, printed_id=ENLIGHTENED_PATH),),
            discarded=(_ring("earth", "ring_of_earth", P2), _ring("fire", "ring_of_fire", P2)),
        )
        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("guard",)))

        session.act(P2, PlayInterrupt("P2-SH"))
        _answer_until_settled(session, "earth")
        session.act(P2, PlayInterrupt("earth", ENLIGHTENED_PATH_COPY))
        _answer_until_settled(session)

        table = session.game.table
        assert location_of(table, table.cards_by_id["guard"]).battlefield == 0
        assert "earth" in _fate_deck(session, P2)
        assert session.game.round.priority is P2
        assert ActivateAbility("P2-SH") not in session.legal_actions(P2)


def test_the_enlightened_path_takes_a_discarded_earths_interrupt_against_refugees():
    session = _refugees_battle()
    table = session.game.table
    put_in_play(table, register(table, stronghold(P1, printed_id=ENLIGHTENED_PATH)))
    table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(
        register(table, _ring("earth", "ring_of_earth"))
    )
    _reach_the_combat_segment(session, P2)
    session.act(P2, PlayStrategy("refugees"))
    session.submit(P2, DecisionResponse(("raider",)))

    session.act(P1, PlayInterrupt("P1-SH"))
    _answer_until_settled(session, "earth")
    session.act(P1, PlayInterrupt("earth", ENLIGHTENED_PATH_COPY))
    _answer_until_settled(session)

    raider = table.cards_by_id["raider"]
    assert location_of(table, raider).battlefield == 0
    assert not raider.bowed
    assert "earth" in _fate_deck(session, P1)


def test_the_enlightened_path_back_takes_an_open_from_the_discard_pile():
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1, printed_id=f"{ENLIGHTENED_PATH}__back")))
    state.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(
        register(state, _ring("void", "ring_of_the_void"))
    )
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("drawn", P1))]
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("P1-SH"))
    _answer_until_settled(session, "void")
    session.act(P1, ActivateAbility("void", ENLIGHTENED_PATH_COPY))
    _answer_until_settled(session)

    assert _fate_deck(session, P1) == {"void"}
    assert "drawn" in _fate_discard(session, P1)


def test_the_enlightened_path_front_is_not_taken_as_an_open():
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1, printed_id=ENLIGHTENED_PATH)))
    state.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(
        register(state, _ring("void", "ring_of_the_void"))
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("P1-SH") not in session.legal_actions(P1)


FAVOR_PROBE = "favor_probe_shattered"


register_ability(
    FAVOR_PROBE,
    Ability(
        timings=(ActionTiming.OPEN,),
        label="Favor Open: nothing",
        cost=no_cost,
        targets=itself,
        effects=lambda game, node, source, target: [],
        hits_every_target=True,
        repeatable=True,
    ),
)


def _favor_twice(session: EngineSession) -> None:
    session.act(P1, ActivateAbility("favor"))
    session.act(P2, Pass())
    session.act(P1, ActivateAbility("favor"))


def _air_in_hand_game() -> EngineSession:
    return _ring_game(
        holding("favor", printed_id=FAVOR_PROBE, keywords=(keywords.FAVOR,)),
        held=(_ring("air", "ring_of_air"),),
    )


def test_ring_of_air_is_offered_after_the_second_favor_action_of_the_turn():
    session = _air_in_hand_game()

    session.act(P1, ActivateAbility("favor"))
    assert session.game.pending is None
    session.act(P2, Pass())
    session.act(P1, ActivateAbility("favor"))

    assert isinstance(session.game.pending, Confirm) and session.game.pending.seat is P1
    assert project(session.game, P2).pending is None


def test_ring_of_air_question_cannot_be_backed_out_of():
    # Backing out would unwind the Favor action that resolved, which the Ring only reacts to.
    session = _air_in_hand_game()
    _favor_twice(session)

    assert not session.can_cancel(P1)
    with pytest.raises(ValueError, match="a trigger asked"):
        session.cancel(P1)


def test_ring_of_air_enters_play_on_yes_and_is_offered_again_after_a_third():
    session = _air_in_hand_game()
    _favor_twice(session)
    session.submit(P1, DecisionResponse(()))
    assert "air" not in _in_play(session)

    session.act(P2, Pass())
    session.act(P1, ActivateAbility("favor"))
    session.submit(P1, DecisionResponse(("air",)))

    assert "air" in _in_play(session)


def test_ring_of_air_is_not_offered_by_the_opponents_favor_actions():
    session = _ring_game(
        holding("favor", owner=P2, printed_id=FAVOR_PROBE, keywords=(keywords.FAVOR,)),
        held=(_ring("air", "ring_of_air"),),
    )
    session.act(P1, Pass())
    session.act(P2, ActivateAbility("favor"))
    session.act(P1, Pass())
    session.act(P2, ActivateAbility("favor"))

    assert session.game.pending is None


def _earth_battle(
    *,
    attacker: PlayerId,
    raider_force: int = 1,
    assign_raider: bool = True,
) -> EngineSession:
    """``attacker`` attacks the other seat's first Province with a raider of ``raider_force``; the
    Defender holds a guard of Force 3 and a second Province, so a lost battle does not end the
    game. Ring of Earth waits in P1's hand. Left on the resolution's first question, or on the
    choice of the next battlefield when it asks none."""
    defender = P2 if attacker is P1 else P1
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=defender, index=0)
    province_card(state, "def-prov1", seat=defender, index=1)
    province_card(state, "atk-prov0", seat=attacker, index=0)
    put_in_play(state, personality("raider", owner=attacker, force=raider_force))
    put_in_play(state, personality("guard", owner=defender, force=3))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, _ring("earth", "ring_of_earth")))
    session = EngineSession.start(state, attacker, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(attacker, DeclareAttack())
    session.submit(attacker, DecisionResponse(("raider@0",) if assign_raider else ()))
    session.submit(defender, DecisionResponse(("guard@0",)))
    session.submit(attacker, DecisionResponse(("0",)))
    while session.game.pending is None and session.game.attack.current is not None:
        session.act(session.game.round.priority, Pass())
    return session


def test_ring_of_earth_is_offered_after_defending_a_province_that_stood():
    session = _earth_battle(attacker=P2)

    assert isinstance(session.game.pending, Confirm) and session.game.pending.seat is P1
    session.submit(P1, DecisionResponse(("earth",)))

    assert "earth" in _in_play(session)


def test_ring_of_earth_is_not_offered_when_the_province_fell():
    session = _earth_battle(attacker=P2, raider_force=9)

    assert not isinstance(session.game.pending, Confirm)


def test_ring_of_earth_is_not_offered_to_the_attacker():
    session = _earth_battle(attacker=P1)

    assert not isinstance(session.game.pending, Confirm)


def test_ring_of_earth_is_not_offered_when_no_enemy_unit_was_ever_at_the_battlefield():
    session = _earth_battle(attacker=P2, assign_raider=False)

    assert not isinstance(session.game.pending, Confirm)


def _water_battle(*, raider_force: int, terrain_owner: PlayerId | None) -> EngineSession:
    """P1 attacks P2's first Province with a raider of ``raider_force`` against a guard of Force 3,
    with a Terrain owned by ``terrain_owner`` at the battlefield, or none. P2 keeps a second
    Province. Ring of Water waits in P1's hand. Left on the resolution's first question, or on the
    choice of the next battlefield when it asks none."""
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=P2, index=0)
    province_card(state, "def-prov1", seat=P2, index=1)
    province_card(state, "atk-prov0", seat=P1, index=0)
    put_in_play(state, personality("raider", owner=P1, force=raider_force))
    put_in_play(state, personality("guard", owner=P2, force=3))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, _ring("water", "ring_of_water")))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("raider@0",)))
    session.submit(P2, DecisionResponse(("guard@0",)))
    session.submit(P1, DecisionResponse(("0",)))
    if terrain_owner is not None:
        terrain_at(session.game, "ground", battlefield=0, owner=terrain_owner)
    while session.game.pending is None and session.game.attack.current is not None:
        session.act(session.game.round.priority, Pass())
    return session


def test_ring_of_water_is_offered_after_destroying_a_province_where_you_control_a_terrain():
    session = _water_battle(raider_force=9, terrain_owner=P1)

    assert isinstance(session.game.pending, Confirm) and session.game.pending.seat is P1
    session.submit(P1, DecisionResponse(("water",)))

    assert "water" in _in_play(session)


@pytest.mark.parametrize(
    ("raider_force", "terrain_owner"),
    [(1, P1), (9, P2), (9, None)],
    ids=["province-stood", "enemy-terrain", "no-terrain"],
)
def test_ring_of_water_is_not_offered_otherwise(raider_force, terrain_owner):
    session = _water_battle(raider_force=raider_force, terrain_owner=terrain_owner)

    assert not isinstance(session.game.pending, Confirm)


def _void_equip_game(
    *also_held: L5RCard, holds_favor: bool = False, arc: ruleset.Ruleset = ruleset.SHATTERED_EMPIRE
) -> EngineSession:
    """P1's "bearer" in play and Ring of the Void and a Follower in P1's hand beside ``also_held``,
    with the Imperial Favor's proxy in hand too when ``holds_favor``. Left after P1 equips the
    Follower to "bearer", which puts one Fate card in play and takes one out of hand."""
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    put_in_play(state, personality("bearer", owner=P1))
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    hand = state.zones[ZoneKey(P1, ZoneRole.HAND)]
    hand.add(register(state, _ring("void", "ring_of_the_void")))
    hand.add(register(state, attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER)))
    for card in also_held:
        hand.add(register(state, card))
    session = EngineSession.start(state, P1, ruleset=arc)
    if holds_favor:
        resolve_effects(session.game, [TakeFavor(P1)])
    session.act(P1, Equip("ashigaru"))
    session.submit(P1, DecisionResponse(("bearer",)))
    return session


def _void_offered(session: EngineSession, ring_id: str = "void") -> bool:
    pending = session.game.pending
    return isinstance(pending, Confirm) and pending.seat is P1 and ring_id in pending.candidates


def _void_game(*held: L5RCard, in_play: int) -> EngineSession:
    """P1's "bearer" carrying ``in_play`` Followers, "follower0" upward, and Ring of the Void in
    P1's hand beside ``held``, started with no action taken."""
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1, gold_production=1)))
    put_in_play(state, personality("bearer", owner=P1))
    for index in range(in_play):
        follower = attachment(f"follower{index}", attachment_type=AttachmentType.FOLLOWER)
        attached(state, register(state, follower), "bearer")
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    hand = state.zones[ZoneKey(P1, ZoneRole.HAND)]
    for card in (_ring("void", "ring_of_the_void"), *held):
        hand.add(register(state, card))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_ring_of_the_void_is_offered_when_fate_cards_in_play_come_to_match_the_hand():
    session = _void_equip_game(fate_card("spare", P1))

    assert _void_offered(session)
    session.submit(P1, DecisionResponse(("void",)))
    assert "void" in _in_play(session)
    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert [card.id for card in hand] == ["spare"]


def test_ring_of_the_void_is_offered_before_a_trigger_that_would_break_its_count(reacting):
    # A Ring may enter immediately after its condition is fulfilled (CR, Ring), so its offer comes
    # ahead of a draw the same entry set off, which would leave the hand one card larger.
    def _draw(ctx):
        return [DrawCard(P1)]

    reacting(EnteredPlay, "probe_drawer", _draw)
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    put_in_play(state, holding("drawer", owner=P1, printed_id="probe_drawer"))
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("drawn", P1))]
    hand = state.zones[ZoneKey(P1, ZoneRole.HAND)]
    for card in (
        _ring("void", "ring_of_the_void"),
        fate_card("entering", P1),
        fate_card("spare", P1),
    ):
        hand.add(register(state, card))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    resolve_effects(session.game, [PutIntoPlay("entering")])

    assert _void_offered(session)
    assert "drawn" in _fate_deck(session, P1)


def test_a_second_ring_of_the_void_is_not_offered_once_the_first_breaks_its_count():
    session = _void_equip_game(_ring("void2", "ring_of_the_void"))

    assert _void_offered(session, "void")
    session.submit(P1, DecisionResponse(("void",)))

    assert "void" in _in_play(session)
    assert not _void_offered(session, "void2")


def test_declining_ring_of_the_void_is_not_offered_again_while_the_count_still_matches():
    session = _void_equip_game(fate_card("spare", P1))

    session.submit(P1, DecisionResponse(()))
    resolve_effects(session.game, [GainHonor(P1, 1)])

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert any(card.id == "void" for card in hand)
    assert "void" not in _in_play(session)
    assert not _void_offered(session)


_GAIN_HONOR = Ability(
    timings=(ActionTiming.OPEN,),
    label="Open: gain 1 Honor",
    cost=no_cost,
    targets=itself,
    effects=lambda game, node, source, target: [GainHonor(source.owner, 1)],
    hits_every_target=True,
    located_at=(CardLocation.HAND,),
)


def test_ring_of_the_void_is_not_offered_while_an_equipped_card_waits_to_enter():
    # Announcing the Equip takes the Follower out of hand, so for a moment no Fate card is in play
    # and none is in hand. The card is in its entering-play area, and once it lands one is in play
    # against none in hand.
    session = _void_game(
        attachment("played", attachment_type=AttachmentType.FOLLOWER, gold_cost=1), in_play=0
    )

    session.act(P1, Equip("played"))
    assert isinstance(session.game.pending, ChoosePayment)
    pay(session, P1)
    session.submit(P1, DecisionResponse(("bearer",)))

    assert "played" in _in_play(session)
    assert not _void_offered(session)


def test_ring_of_the_void_is_not_offered_while_a_strategy_can_still_be_cancelled():
    # Announcing the Strategy takes it out of hand, leaving none in hand against none in play, but
    # the action can still be backed out of, so nothing is judged until it resolves.
    played = L5RCard.of(
        ActionPrint,
        id="played",
        name="Played",
        printed_id="probe_gain_honor",
        side=Side.FATE,
        owner=P1,
        gold_cost=1,
    )
    session = _void_game(played, in_play=0)

    with probe_ability("probe_gain_honor", _GAIN_HONOR):
        session.act(P1, PlayStrategy("played"))

        assert isinstance(session.game.pending, ChoosePayment)
        assert session.can_cancel(P1)

        session.cancel(P1)

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert {card.id for card in hand} == {"void", "played"}
    assert session.game.pending is None


def test_ring_of_the_void_is_offered_once_a_strategy_has_left_the_resolution_area():
    played = L5RCard.of(
        ActionPrint,
        id="played",
        name="Played",
        printed_id="probe_gain_honor",
        side=Side.FATE,
        owner=P1,
        gold_cost=1,
    )
    session = _void_game(played, in_play=0)

    with probe_ability("probe_gain_honor", _GAIN_HONOR):
        session.act(P1, PlayStrategy("played"))
        assert isinstance(session.game.pending, ChoosePayment)
        pay(session, P1)

        assert _void_offered(session)


@pytest.mark.parametrize(
    ("in_play", "held", "effect"),
    [
        (1, 2, Discard("held1", P2)),
        (2, 1, Destroy("follower1", P2)),
    ],
    ids=["discarded-from-hand", "destroyed-in-play"],
)
def test_ring_of_the_void_is_offered_whoever_brings_the_counts_together(in_play, held, effect):
    session = _void_game(*(fate_card(f"held{index}", P1) for index in range(held)), in_play=in_play)

    resolve_effects(session.game, [effect])

    assert _void_offered(session)


def test_each_ring_of_the_void_in_hand_is_offered():
    session = _void_game(_ring("void2", "ring_of_the_void"), fate_card("held", P1), in_play=1)

    resolve_effects(session.game, [Discard("held", P1)])
    offered = session.game.pending.candidates
    session.submit(P1, DecisionResponse(()))

    assert {*offered, *session.game.pending.candidates} == {"void", "void2"}


def test_ring_of_the_void_does_not_count_itself_in_hand():
    # One Fate card in hand beside the Ring and two in play: equal only if the Ring were counted.
    session = _void_game(fate_card("held", P1), in_play=2)

    resolve_effects(session.game, [GainHonor(P1, 1)])

    assert not _void_offered(session)


def test_ring_of_the_void_does_not_count_the_imperial_favor_in_hand():
    # Equal only if the Favor's proxy, which waits in the holder's hand, were counted.
    session = _void_game(fate_card("held", P1), in_play=2)

    resolve_effects(session.game, [TakeFavor(P1)])

    assert any(
        card.printed_id == IMPERIAL_FAVOR_ID
        for card in session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    )
    assert not _void_offered(session)


def test_ring_of_the_void_watches_only_under_the_shattered_empire_rules():
    session = _void_equip_game(fate_card("spare", P1), arc=ruleset.ONYX)

    assert not _void_offered(session)
    assert not any(isinstance(event, ConditionFulfilled) for event in session.game.turn_events)


# --- Binasa (Experienced) ---


def _binasa_battle():
    binasa = personality("binasa", printed_id="binasa_experienced", force=5, keywords=("Pearl",))
    units = [binasa, personality("enemy", owner=P2, force=2)]
    session = combat_segment(units, {"binasa": 0}, {"enemy": 0})
    token_template(
        session.game, "storage_pearl", name="Pearl", card_type="Strategy", keywords=("Pearl",)
    )
    return session


def _pearl_strategy(card_id: str) -> L5RCard:
    return L5RCard.of(
        ActionPrint,
        id=card_id,
        printed_id="storage_pearl",
        name="Pearl",
        side=Side.FATE,
        owner=P1,
        keywords=("Pearl",),
    )


def test_binasa_gives_an_enemy_personality_a_yu_letting_you_create_a_pearl_strategy():
    game = _binasa_battle().game

    resolve_effects(game, [Destroy("enemy", P1)])
    assert isinstance(game.pending, Confirm) and game.pending.seat is P1
    submit(game, DecisionResponse(game.pending.candidates))

    pearls = [card for card in game.table.battlefield.cards if card.name == "Pearl"]
    assert [card.owner for card in pearls] == [P1]
    assert location_of(game.table, pearls[0]).is_home


def test_binasa_ranged_counts_your_pearl_strategies_and_may_straighten_a_pearl_card():
    session = _binasa_battle()
    game = session.game
    put_in_play(game, _pearl_strategy("first"))
    put_in_play(game, _pearl_strategy("second"))
    resolve_effects(game, [Bow("binasa")])

    session.act(P1, ActivateAbility("binasa"))
    session.submit(P1, DecisionResponse(("enemy",)))
    session.submit(P1, DecisionResponse(()))
    session.submit(P1, DecisionResponse(("binasa",)))

    assert "enemy" not in {card.id for card in game.table.battlefield.cards}
    assert not game.table.cards_by_id["binasa"].bowed


def test_binasa_offers_no_pearl_card_his_ranged_destroyed():
    session = _binasa_battle()
    game = session.game
    put_in_play(game, personality("pearl", owner=P2, force=0, keywords=("Pearl",)))
    ops.set_location(game.table, game.table.cards_by_id["pearl"], Location.at_battlefield(0))
    resolve_effects(game, [Bow("pearl")])

    session.act(P1, ActivateAbility("binasa"))
    session.submit(P1, DecisionResponse(("pearl",)))
    session.submit(P1, DecisionResponse(()))

    assert "pearl" not in {card.id for card in game.table.battlefield.cards}
    assert game.pending is None


# --- Berserker Rage ---


def _berserker_rage_defending(*, keywords: tuple[str, ...] = ("Berserker",)) -> EngineSession:
    """P2's 2F raider attacks P1's 3F guard, who carries ``keywords``, with Berserker Rage in P1's
    hand and P1 holding priority in the Combat Segment."""
    rage = L5RCard.of(
        ActionPrint,
        id="rage",
        printed_id="berserker_rage",
        name="Berserker Rage",
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
    )
    cards = [
        personality("guard", force=3, keywords=keywords),
        personality("raider", owner=P2, force=2),
    ]
    return combat_segment(
        cards, {"raider": 0}, {"guard": 0}, attacker=P2, in_hand=[rage], defender_passes=False
    )


def _rage(session: EngineSession) -> None:
    session.act(P1, PlayStrategy("rage"))
    session.submit(P1, DecisionResponse(("guard",)))


def test_berserker_rage_targets_only_an_opposed_berserker():
    session = _berserker_rage_defending(keywords=())

    assert PlayStrategy("rage") not in session.legal_actions(P1)


def test_berserker_rage_sets_force_to_twice_printed_until_the_battle_ends():
    session = _berserker_rage_defending()
    guard = session.game.table.cards_by_id["guard"]

    _rage(session)
    assert effective_force(session.game, guard) == 6

    _pass_out_the_segments(session)
    assert effective_force(session.game, guard) == 3


def test_berserker_rage_bows_the_target_when_the_battle_ends_past_a_negation():
    session = _berserker_rage_defending()
    session.game.ongoing.append(Negation("ward", END_OF_TURN, effect_kind=Bow))

    _rage(session)
    _pass_out_the_segments(session)

    assert session.game.table.cards_by_id["guard"].bowed


def test_berserker_rage_holds_the_target_bowed_until_your_second_turn_from_now():
    session = _berserker_rage_defending()
    _rage(session)
    _pass_out_the_segments(session)

    end_turn(session)  # your first turn from now opens: its straighten is still forbidden
    assert session.game.active is P1
    assert session.game.table.cards_by_id["guard"].bowed

    end_turn(session)
    end_turn(session)  # your second turn from now begins, and its straighten stands him up
    assert session.game.active is P1
    assert not session.game.table.cards_by_id["guard"].bowed


# --- Brute Force ---


def _brute_force_battle() -> EngineSession:
    """P1's 6F brute and a 4F scout carrying +2F, against P2's 2F, 4F and 6F Personalities, with
    Brute Force in hand."""
    brute_force = L5RCard.of(
        ActionPrint,
        id="brute-force",
        printed_id="brute_force",
        name="Brute Force",
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
    )
    cards = [
        personality("brute", force=6),
        personality("scout", force=4),
        personality("weak", owner=P2, force=2),
        personality("half", owner=P2, force=3),
        personality("mid", owner=P2, force=4),
        personality("big", owner=P2, force=6),
    ]
    p1_army = {"brute": 0, "scout": 0}
    p2_army = {"weak": 0, "half": 0, "mid": 0, "big": 0}
    session = combat_segment(cards, p1_army, p2_army, in_hand=[brute_force])
    attached(session.game, attachment("spear", force_modifier=2), "scout")
    return session


def _brute_force_on(session: EngineSession, enemy: str) -> None:
    session.act(P1, PlayStrategy("brute-force"))
    session.submit(P1, DecisionResponse(("brute",)))
    session.submit(P1, DecisionResponse((enemy,)))


def test_brute_force_targets_by_printed_force_then_by_lower_current_force():
    session = _brute_force_battle()

    session.act(P1, PlayStrategy("brute-force"))
    assert session.game.pending.candidates == ("brute",)  # the scout reaches 6F only with his +2F
    session.submit(P1, DecisionResponse(("brute",)))

    assert set(session.game.pending.candidates) == {"weak", "half", "mid"}


def test_brute_force_destroys_an_enemy_with_under_half_its_force():
    session = _brute_force_battle()

    _brute_force_on(session, "weak")

    discard = session.game.table.zones[ZoneKey(P2, ZoneRole.DYNASTY_DISCARD)]
    assert "weak" in {card.id for card in discard.cards}


@pytest.mark.parametrize("enemy", ["half", "mid"])
def test_brute_force_only_bows_an_enemy_with_half_its_force_or_more(enemy):
    session = _brute_force_battle()

    _brute_force_on(session, enemy)

    bowed = session.game.table.cards_by_id[enemy]
    assert bowed in session.game.table.battlefield.cards
    assert bowed.bowed


# --- Heedless Assault ---


def _heedless_assault_on(*, penalty: int, berserker_armored: bool = False) -> EngineSession:
    """P1's 3F Berserker plays Heedless Assault against P2's 3F guard with the given penalty."""
    heedless_assault = L5RCard.of(
        ActionPrint,
        id="heedless",
        printed_id="heedless_assault",
        name="Heedless Assault",
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
    )
    cards = [
        personality("berserker", force=3, keywords=(keywords.BERSERKER,)),
        personality("guard", owner=P2, force=3),
    ]
    session = combat_segment(cards, {"berserker": 0}, {"guard": 0}, in_hand=[heedless_assault])
    if berserker_armored:
        attached(session.game, attachment("armor"), "berserker")

    session.act(P1, PlayStrategy("heedless"))
    session.submit(P1, DecisionResponse(("berserker",)))
    session.submit(P1, DecisionResponse(("guard",)))
    assert session.game.pending.candidates == ("0", "1", "2", "3")
    session.submit(P1, DecisionResponse((str(penalty),)))
    return session


@pytest.mark.parametrize(
    ("penalty", "berserker_armored", "destroyed"),
    [(2, False, set()), (3, False, {"berserker", "guard"}), (3, True, {"guard"})],
    ids=["short_of_zero", "both_at_zero", "armored_berserker_survives"],
)
def test_heedless_assault_destroys_each_target_left_at_0_force_without_attachments(
    penalty, berserker_armored, destroyed
):
    session = _heedless_assault_on(penalty=penalty, berserker_armored=berserker_armored)

    on_table = {card.id for card in session.game.table.battlefield.cards}
    assert {"berserker", "guard"} - on_table == destroyed


# --- Purity's Fist ---


@pytest.mark.parametrize(
    ("enemy_force", "enemy_keywords", "two_handed", "destroyed"),
    [
        (3, (), False, True),
        (3, (), True, False),
        (4, (), False, False),
        (4, (keywords.SHADOWLANDS,), False, True),
    ],
    ids=["melee_3", "two_handed", "too_strong", "shadowlands"],
)
def test_puritys_fist_adjusts_its_melee_to_the_target(
    enemy_force, enemy_keywords, two_handed, destroyed
):
    cards = [
        personality("hero", force=3),
        personality("guard", owner=P2, force=enemy_force, keywords=enemy_keywords),
    ]
    session = combat_segment(cards, {"hero": 0}, {"guard": 0})
    game = session.game
    attached(game, attachment("fist", printed_id="puritys_fist", force_modifier=3), "hero")
    if two_handed:
        weapon = attachment("club", owner=P2, keywords=(keywords.WEAPON, keywords.TWO_HANDED))
        attached(game, weapon, "guard")

    session.act(P1, ActivateAbility("fist"))
    session.submit(P1, DecisionResponse(("guard",)))

    discard = {card.id for card in game.table.zones[ZoneKey(P2, ZoneRole.DYNASTY_DISCARD)].cards}
    assert ("guard" in discard) is destroyed
    assert game.table.cards_by_id["fist"].bowed


# --- Collapsing Bridge ---


def test_collapsing_bridge_gives_any_players_province_3_strength_and_destroys_itself():
    state = TableState.empty_two_seat()
    province_card(state, "own-prov", seat=P1)
    province_card(state, "enemy-prov", seat=P2)
    put_in_play(state, holding("bridge", printed_id="collapsing_bridge"))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    enemy_province = ZoneKey(P2, ZoneRole.PROVINCE, 0)

    session.act(P1, ActivateAbility("bridge"))
    assert set(session.game.pending.candidates) == {
        ZoneKey(P1, ZoneRole.PROVINCE, 0).token,
        enemy_province.token,
    }
    session.submit(P1, DecisionResponse((enemy_province.token,)))

    game = session.game
    assert effective_province_strength(game, enemy_province) == 3
    assert game.table.cards_by_id["bridge"] not in game.table.battlefield.cards


# --- Daigotsu Konishi ---


def test_konishi_gives_a_card_on_either_side_of_the_battle_minus_2_force():
    cards = [
        personality("konishi", printed_id="daigotsu_konishi", force=3),
        personality("guard", owner=P2, force=3),
        personality("reserve", owner=P2, force=3),
    ]
    session = combat_segment(cards, {"konishi": 0}, {"guard": 0})
    follower = attachment("ashigaru", owner=P2, attachment_type=AttachmentType.FOLLOWER, force=1)
    attached(session.game, follower, "guard")

    session.act(P1, ActivateAbility("konishi"))
    assert set(session.game.pending.candidates) == {"konishi", "guard", "ashigaru"}
    session.submit(P1, DecisionResponse(("guard",)))

    game = session.game
    assert effective_force(game, game.table.cards_by_id["guard"]) == 1


# --- Lane of Immorality ---


def test_recruiting_lane_of_immorality_loses_1_honor():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("mine", gold_production=2))
    province_card(state, "lane", printed_id="lane_of_immorality", gold_cost=1, gold_production=2)
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, holding("refill"))]
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)
    honor = session.game.table.seats[P1].honor

    session.act(P1, ActivateAbility("lane", RECRUIT))
    pay(session, P1)

    assert session.game.table.seats[P1].honor == honor - 1


def test_each_bow_of_lane_of_immorality_loses_1_honor():
    game = two_seat_game()
    put_in_play(game, holding("lane", printed_id="lane_of_immorality", gold_production=2))
    put_in_play(game, holding("other", printed_id="lane_of_immorality", gold_production=2))
    honor = game.table.seats[P1].honor

    resolve_effects(game, [Bow("lane"), Straighten("lane"), Bow("lane")])

    assert game.table.seats[P1].honor == honor - 2


# --- Seppun Blade ---


@pytest.mark.parametrize(
    ("defenders", "hand"),
    [({"guard": 0}, ["held", "top"]), ({}, ["top"])],
    ids=["opposed", "unopposed"],
)
def test_seppun_blade_discards_only_while_unopposed_and_always_draws(defenders, hand):
    cards = [personality("hero", force=3), personality("guard", owner=P2, force=3)]
    held = [fate_card("held", P1)]
    session = combat_segment(cards, {"hero": 0}, defenders, in_hand=held)
    game = session.game
    attached(game, attachment("blade", printed_id="seppun_blade", force_modifier=2), "hero")
    game.table.decks[DeckKey(P1, Side.FATE)].cards = [register(game.table, fate_card("top", P1))]

    session.act(P1, ActivateAbility("blade"))

    assert game.pending is None
    assert [card.id for card in game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards] == hand
    assert game.table.cards_by_id["blade"].bowed


def test_seppun_blade_reads_whether_its_personality_is_opposed_as_it_resolves():
    cards = [personality("hero", force=3), personality("guard", owner=P2, force=3)]
    session = combat_segment(cards, {"hero": 0}, {"guard": 0}, in_hand=[fate_card("held", P1)])
    game = session.game
    blade = attached(game, attachment("blade", printed_id="seppun_blade"), "hero")
    game.table.decks[DeckKey(P1, Side.FATE)].cards = [register(game.table, fate_card("top", P1))]
    effects = ability_for(game, blade).effects(game, answered_action(game), blade, blade)

    resolve_effects(game, [Move("guard", Location.home(P2)), *effects])

    assert [card.id for card in game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards] == ["top"]


# --- The Desiccated ---


def test_equipping_the_desiccated_from_the_discard_pile_loses_3_honor():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("hero"))
    put_in_play(state, holding("mine", gold_production=4))
    earlier = attachment(
        "earlier", printed_id="the_desiccated", attachment_type=AttachmentType.FOLLOWER
    )
    attached(state, earlier, "hero")
    desiccated = attachment(
        "desiccated",
        printed_id="the_desiccated",
        attachment_type=AttachmentType.FOLLOWER,
        force=3,
        gold_cost=4,
    )
    state.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(register(state, desiccated))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    honor = session.game.table.seats[P1].honor

    session.act(P1, Equip("desiccated"))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("hero",)))

    game = session.game
    assert [card.id for card in attachments_of(game, game.table.cards_by_id["hero"])] == [
        "earlier",
        "desiccated",
    ]
    assert game.table.seats[P1].honor == honor - 3


# --- Daigotsu Arakan (Experienced 2) ---


def _arakan_engaged() -> EngineSession:
    """P1's attack in its Engage Segment, with Arakan, Kurutta and a Follower on Kurutta at the
    battlefield, and the Defender passed so P1 holds the opportunity."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov", seat=P1, index=0)
    province_card(state, "def-prov", seat=P2, index=0)
    put_in_play(state, personality("arakan", printed_id="daigotsu_arakan_experienced_2", force=6))
    put_in_play(
        state, personality("kurutta", printed_id="matsu_kurutta", keywords=("Deathseeker",))
    )
    put_in_play(state, personality("guard", owner=P2))
    attached(state, attachment("spear", attachment_type=AttachmentType.FOLLOWER), "kurutta")
    token_template(
        state,
        "determined_undead",
        name="Undead",
        card_type="Follower",
        keywords=("Nonhuman", "Undead", "Shadowlands"),
        force=2,
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("arakan@0", "kurutta@0")))
    session.submit(P2, DecisionResponse(("guard@0",)))
    session.submit(P1, DecisionResponse(("0",)))
    session.act(P2, Pass())
    return session


def test_daigotsu_arakans_engage_gives_his_army_a_yu_creating_an_undead_follower():
    session = _arakan_engaged()
    session.act(P1, ActivateAbility("arakan"))
    game = session.game

    resolve_effects(game, [Destroy("spear", P2)])
    submit(game, DecisionResponse(("arakan",)))

    undead = attachments_of(game, game.table.cards_by_id["arakan"])
    assert [card.name for card in undead] == ["Undead"]


# --- Inheriting an Heirloom ---


def _heirloom_game(*, kind_keywords: tuple[str, ...] = ("Armor",)) -> EngineSession:
    """Inheriting an Heirloom in play for P1, P1's hero beside it and an Item carrying
    ``kind_keywords`` in P1's hand, with cards in both Fate decks to draw."""
    state = TableState.empty_two_seat()
    heirloom = L5RCard.of(
        EventPrint,
        id="heirloom",
        name="Inheriting an Heirloom",
        printed_id="inheriting_an_heirloom",
        side=Side.DYNASTY,
        owner=P1,
    )
    put_in_play(state, heirloom)
    put_in_play(state, personality("hero"))
    item = attachment("item", keywords=kind_keywords)
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, item))
    for seat in (P1, P2):
        state.decks[DeckKey(seat, Side.FATE)].cards = [
            register(state, fate_card(f"{seat.name}-{index}", seat)) for index in range(6)
        ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


@pytest.mark.parametrize("kind_keywords", [("Armor",), ("Weapon",)])
def test_heirloom_offers_a_card_after_equipping_an_armor_or_weapon(kind_keywords):
    session = _heirloom_game(kind_keywords=kind_keywords)
    session.act(P1, Equip("item"))
    session.submit(P1, DecisionResponse(("hero",)))

    end_turn(session)
    asked = session.game.pending
    assert isinstance(asked, Confirm)
    deck = session.game.table.decks[DeckKey(P1, Side.FATE)].cards
    before = len(deck)
    session.submit(P1, DecisionResponse(asked.candidates))

    assert before - len(deck) == 2


@pytest.mark.parametrize(
    ("kind_keywords", "equip"),
    [(("Weapon",), False), (("Jade",), True)],
    ids=["put_into_play", "not_armor_or_weapon"],
)
def test_heirloom_offers_nothing_without_an_equipped_armor_or_weapon(kind_keywords, equip):
    session = _heirloom_game(kind_keywords=kind_keywords)
    if equip:
        session.act(P1, Equip("item"))
        session.submit(P1, DecisionResponse(("hero",)))
    else:
        resolve_effects(session.game, [AttachCard("item", "hero")])

    end_turn(session)

    assert session.game.active is P2
    assert session.game.pending is None


# --- Developed Quarry ---


def test_developed_quarry_entering_bowed_still_gives_itself_three_masterwork_tokens():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("mine", gold_production=2))
    province_card(state, "quarry", printed_id="developed_quarry", gold_cost=2, gold_production=2)
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, holding("refill"))]
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)

    session.act(P1, ActivateAbility("quarry", RECRUIT))
    pay(session, P1)
    quarry = session.game.table.cards_by_id["quarry"]
    assert quarry.bowed

    session.act(P1, ActivateAbility("quarry", "masterwork_tokens"))

    assert quarry.counters[MASTERWORK.key] == 3


def test_developed_quarry_transfers_a_masterwork_token_to_an_armor_or_weapon_without_one():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("quarry", printed_id="developed_quarry", gold_production=2))
    put_in_play(state, personality("hero", force=2))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    game = session.game
    attached(game, attachment("sword", force_modifier=1, keywords=(keywords.WEAPON,)), "hero")
    attached(game, attachment("plate", keywords=(keywords.ARMOR,)), "hero")
    attached(game, attachment("fan"), "hero")
    resolve_effects(
        game, [AdjustCounter("quarry", MASTERWORK, 3), AdjustCounter("plate", MASTERWORK, 1)]
    )

    session.act(P1, ActivateAbility("quarry", "transfer_masterwork"))
    assert set(game.pending.candidates) == {"sword"}
    session.submit(P1, DecisionResponse(("sword",)))

    cards = game.table.cards_by_id
    assert cards["quarry"].counters[MASTERWORK.key] == 2
    assert cards["quarry"].bowed
    assert effective_force(game, cards["sword"]) == 2
    assert effective_force(game, cards["hero"]) == 5


def test_developed_quarry_without_a_masterwork_token_has_nothing_to_transfer():
    state = TableState.empty_two_seat()
    put_in_play(state, holding("quarry", printed_id="developed_quarry", gold_production=2))
    put_in_play(state, personality("hero", force=2))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    attached(session.game, attachment("sword", keywords=(keywords.WEAPON,)), "hero")

    assert ActivateAbility("quarry", "transfer_masterwork") not in session.legal_actions(P1)


def test_tashiko_pays_nothing_after_a_battle_at_no_province():
    session = _tashiko_defending(raider_force=1)
    session.game.attack.amend(0, province=None)
    session.act(P2, ActivateAbility("tashiko"))
    before = session.game.table.seats[P2].honor

    _resolve_the_battle(session)

    outcome = session.game.attack.battlefields[0].outcome
    assert session.game.table.seats[P2].honor == before + outcome.honor[P2]


# --- Imperial Gift ---


def _gift_game(*, items=("katana",), plain=("strategy",), dynasty=("next-card",)) -> EngineSession:
    """A session with Imperial Gift face-up in P1's Province and a Fate deck holding ``items`` Items
    alongside ``plain`` non-Items, so the search has to pick the Items out. ``dynasty`` stocks the
    Dynasty deck the vacated Province refills from."""
    state = TableState.empty_two_seat()
    province_card(state, "gift", printed_id="imperial_gift", name="Imperial Gift")
    for card_id in dynasty:
        state.decks[DeckKey(P1, Side.DYNASTY)].cards.append(
            register(state, holding(card_id, owner=P1))
        )
    deck = state.decks[DeckKey(P1, Side.FATE)]
    for card_id in plain:
        deck.cards.append(
            register(
                state,
                L5RCard.of(
                    FatePrint,
                    id=card_id,
                    printed_id=card_id,
                    name=card_id,
                    side=Side.FATE,
                    owner=P1,
                ),
            )
        )
    for card_id in items:
        deck.cards.append(
            register(
                state,
                L5RCard.of(
                    AttachmentPrint,
                    id=card_id,
                    printed_id=card_id,
                    name=card_id,
                    side=Side.FATE,
                    owner=P1,
                    attachment_type=AttachmentType.ITEM,
                ),
            )
        )
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _hand(session) -> list[str]:
    return [c.id for c in session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards]


def test_it_is_offered_from_its_province():
    session = _gift_game()
    assert ActivateAbility("gift") in session.legal_actions(P1)


def test_the_search_offers_only_items():
    session = _gift_game(items=("katana", "bow"), plain=("strategy", "spell"))
    session.act(P1, ActivateAbility("gift"))

    pending = session.game.pending
    assert isinstance(pending, ChooseCards)
    assert set(pending.candidates) == {"katana", "bow"}


def test_taking_an_item_shows_it_and_puts_it_in_hand():
    session = _gift_game()
    session.act(P1, ActivateAbility("gift"))
    session.submit(P1, DecisionResponse(("katana",)))

    katana = session.game.table.cards_by_id["katana"]
    assert _hand(session) == ["katana"]
    assert katana.shown  # the opponent saw which Item was taken
    assert "katana" not in {c.id for c in session.game.table.decks[DeckKey(P1, Side.FATE)].cards}


def test_the_honor_is_gained_and_the_event_spent():
    session = _gift_game()
    before = session.game.table.seats[P1].honor
    session.act(P1, ActivateAbility("gift"))

    assert session.game.table.seats[P1].honor == before + 2
    discard = session.game.table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)]
    assert "gift" in {c.id for c in discard.cards}


def test_the_search_may_fail_with_an_item_in_the_deck():
    session = _gift_game()
    session.act(P1, ActivateAbility("gift"))
    session.submit(P1, DecisionResponse(()))

    assert _hand(session) == []
    assert "katana" in {c.id for c in session.game.table.decks[DeckKey(P1, Side.FATE)].cards}


@pytest.mark.parametrize("items", [("katana",), ()], ids=["found", "nothing_to_find"])
def test_the_fate_deck_is_shuffled_after_the_search_reads_it(items):
    session = _gift_game(items=items, plain=tuple(f"s{i}" for i in range(8)))
    before = [c.id for c in session.game.table.decks[DeckKey(P1, Side.FATE)].cards]
    session.act(P1, ActivateAbility("gift"))
    if items:
        session.submit(P1, DecisionResponse(items))

    after = [c.id for c in session.game.table.decks[DeckKey(P1, Side.FATE)].cards]
    remaining = [c for c in before if c not in items]
    assert sorted(after) == sorted(remaining)
    assert after != remaining


def test_a_fate_deck_with_no_item_still_gains_the_honor():
    """The honor is unconditional: the Items are searched for during resolution rather than
    targeted, so a deck holding none still pays out."""
    session = _gift_game(items=())
    before = session.game.table.seats[P1].honor
    assert ActivateAbility("gift") in session.legal_actions(P1)

    session.act(P1, ActivateAbility("gift"))

    assert session.game.table.seats[P1].honor == before + 2
    assert session.game.pending is None  # no dead prompt over an empty pile


def test_the_province_refills_behind_the_spent_event():
    """An Event that spends itself out of a Province leaves it short, and a Province that is short
    refills, or else the seat is down a Province for the rest of the game."""
    session = _gift_game()
    session.act(P1, ActivateAbility("gift"))
    session.submit(P1, DecisionResponse(("katana",)))

    province = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)]
    assert [c.id for c in province.cards] == ["next-card"]
    assert not province.cards[0].face_up  # a refill arrives face-down


def test_the_province_refills_even_when_the_search_finds_nothing():
    session = _gift_game(items=())
    session.act(P1, ActivateAbility("gift"))

    province = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)]
    assert [c.id for c in province.cards] == ["next-card"]


def test_the_gift_replays_to_the_same_state():
    session = _gift_game()
    session.act(P1, ActivateAbility("gift"))
    session.submit(P1, DecisionResponse(("katana",)))
    assert replay(session.log) == session.game


def _weapon(state, card_id: str) -> L5RCard:
    return register(
        state,
        L5RCard.of(
            AttachmentPrint,
            id=card_id,
            name="Stockpiled Weapon",
            side=Side.FATE,
            owner=P1,
            printed_id="stockpiled_weapon",
            gold_cost=3,
            keywords=("Weapon", "One-Handed", "Sword"),
        ),
    )


def _sand_game(*, production=8, in_deck=("spare",)) -> EngineSession:
    """P1 holding a Stockpiled Weapon, a bearer for it, and ``in_deck`` copies to fetch."""
    state = TableState.empty_two_seat()
    state.battlefield.add(
        register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=P1,
                gold_production=production,
            ),
        )
    )
    state.battlefield.add(
        register(
            state,
            L5RCard.of(
                PersonalityPrint,
                id="bearer",
                printed_id="bearer",
                name="Bearer",
                side=Side.DYNASTY,
                owner=P1,
                force=2,
                chi=3,
            ),
        )
    )
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(_weapon(state, "weapon"))
    for card_id in in_deck:
        state.decks[DeckKey(P1, Side.FATE)].cards.append(_weapon(state, card_id))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_stockpiled_weapon_offers_equip_with_and_without_the_invest():
    session = _sand_game()

    offered = [a for a in session.legal_actions(P1) if isinstance(a, Equip)]

    assert offered == [Equip("weapon"), Equip("weapon", invest=True)]


def test_investing_raises_the_price_by_the_invest_cost():
    session = _sand_game()

    session.act(P1, Equip("weapon", invest=True))

    pending = session.project(P1).pending
    assert isinstance(pending, ChoosePayment)
    assert pending.amount == 4  # 3 Gold Cost plus the 1 it Invests
    weapon = session.game.table.cards_by_id["weapon"]
    assert effective_gold_cost(session.game, weapon) == 4  # raised before it is paid for


def test_a_negation_does_not_reach_the_invest_an_equip_pays():
    session = _sand_game()
    session.game.ongoing.append(Negation("weapon", END_OF_TURN, effect_kind=Invest))

    session.act(P1, Equip("weapon", invest=True))

    assert session.project(P1).pending.amount == 4  # 3 Gold Cost raised by the 1 it Invests


def test_investing_fetches_another_copy_out_of_the_fate_deck():
    session = _sand_game()
    session.act(P1, Equip("weapon", invest=True))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("bearer",)))

    pending = session.project(P1).pending
    assert isinstance(pending, ChooseCards)
    assert pending.candidates == ("spare",)
    session.submit(P1, DecisionResponse(("spare",)))

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert session.game.table.cards_by_id["spare"] in hand


def test_investing_raises_the_cards_gold_cost_permanently():
    """ "Permanently increase the Gold Cost by the Invest cost" (CR, Invest). The surcharge is a
    lasting property of the card in play, not a one-off payment."""
    session = _sand_game()
    session.act(P1, Equip("weapon", invest=True))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("bearer",)))
    session.submit(P1, DecisionResponse(("spare",)))

    weapon = session.game.table.cards_by_id["weapon"]
    assert effective_gold_cost(session.game, weapon) == 4


def test_equipping_without_the_invest_leaves_the_cost_and_the_deck_alone():
    session = _sand_game()
    session.act(P1, Equip("weapon"))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("bearer",)))

    assert session.project(P1).pending is None  # no search was raised
    assert effective_gold_cost(session.game, session.game.table.cards_by_id["weapon"]) == 3


def test_the_invest_is_withheld_when_only_the_bare_cost_is_affordable():
    session = _sand_game(production=3)

    offered = [a for a in session.legal_actions(P1) if isinstance(a, Equip)]

    assert offered == [Equip("weapon")]


def test_the_invested_cost_dies_with_the_card():
    """The Invest raises the Gold Cost stat, which Hired Killer and its kin read off a unit.
    The card ceasing to exist takes the raise with it, so a copy that comes back is priced as
    printed."""
    session = _sand_game()
    session.act(P1, Equip("weapon", invest=True))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("bearer",)))
    session.submit(P1, DecisionResponse(("spare",)))
    weapon = session.game.table.cards_by_id["weapon"]
    assert effective_gold_cost(session.game, weapon) == 4

    resolve_effects(session.game, [Destroy("weapon", P1)])

    assert effective_gold_cost(session.game, weapon) == 3
    assert session.game.ongoing == []


# --- Agasha Beiru ---


def _beiru_game(*, provinces=("keep",), discarded=("wall",)):
    """Beiru in play, Fortifications in the Dynasty discard, and occupied Provinces to attach to."""
    state = TableState.empty_two_seat()
    state.battlefield.add(
        register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=P1,
                gold_production=8,
                province_strength=3,
            ),
        )
    )
    state.battlefield.add(
        register(
            state,
            L5RCard.of(
                PersonalityPrint,
                id="beiru",
                name="Agasha Beiru",
                side=Side.DYNASTY,
                owner=P1,
                printed_id="agasha_beiru",
                force=1,
                chi=3,
                keywords=("Earth", "Shugenja"),
            ),
        )
    )
    for index, card_id in enumerate(provinces):
        province_card(state, card_id, printed_id=card_id, gold_cost=1, index=index)
    discard = state.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)]
    for card_id in discarded:
        discard.add(
            register(
                state,
                holding(card_id, printed_id=card_id, gold_cost=2, keywords=("Fortification",)),
            )
        )
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_beiru_walls_the_province_he_attaches_the_fortification_to():
    """ "Recruit a target Fortification in your discard pile (attach it to any of your Provinces).
    Give its Province a +1 strength Wall token." The Fortification never sat in a Province, so the
    CR hands its controller the choice, and the token follows wherever that lands."""
    session = _beiru_game()

    session.act(P1, ActivateAbility("beiru"))
    session.submit(P1, DecisionResponse(("wall",)))  # the Fortification to recruit
    pay(session, P1)  # pay for it
    pending = session.project(P1).pending
    assert isinstance(pending, ChooseCards)
    assert pending.prompt() == "Choose a Province for the Fortification"
    # Provinces are named by slot rather than by the card standing in one.
    assert pending.candidates == (ZoneKey(P1, ZoneRole.PROVINCE, 0).token,)
    session.submit(P1, DecisionResponse((ZoneKey(P1, ZoneRole.PROVINCE, 0).token,)))

    game = session.game
    first = ZoneKey(P1, ZoneRole.PROVINCE, 0)
    assert game.table.province_attachments == {"wall": first}
    assert game.table.province_counters == {first: {"wall": 1}}
    assert effective_province_strength(game, first) == 4  # 3 printed, +1 walled
    assert game.table.cards_by_id["beiru"].bowed  # his bow is the cost


def test_beiru_offers_the_seat_every_province():
    session = _beiru_game(provinces=("keep", "farm"))

    session.act(P1, ActivateAbility("beiru"))
    session.submit(P1, DecisionResponse(("wall",)))
    pay(session, P1)

    assert set(session.project(P1).pending.candidates) == {
        ZoneKey(P1, ZoneRole.PROVINCE, index).token for index in range(2)
    }


def test_beiru_can_wall_an_empty_province():
    """A Province is a slot, so one standing empty takes a Fortification like any other. Named by
    the card in it instead, an empty Province is unpickable and the paid-for recruit deadlocks."""
    game_state = _beiru_game(provinces=()).game.table
    empty = ZoneKey(P1, ZoneRole.PROVINCE, 0)
    game_state.zones[empty] = ProvinceZone(owner=P1)
    session = EngineSession.start(game_state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("beiru"))
    session.submit(P1, DecisionResponse(("wall",)))
    pay(session, P1)
    assert session.project(P1).pending.candidates == (empty.token,)
    session.submit(P1, DecisionResponse((empty.token,)))

    assert session.game.table.province_attachments == {"wall": empty}
    assert session.game.table.province_counters == {empty: {"wall": 1}}


def test_beiru_is_not_offered_without_a_fortification_to_raise():
    """A plain Holding in the discard pile is not a target. The ability needs the keyword."""
    session = _beiru_game(discarded=())
    state = session.game.table
    state.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)].add(
        register(state, holding("farm", printed_id="farm", gold_cost=2))
    )

    assert ActivateAbility("beiru") not in session.legal_actions(P1)


# --- The Ivory Courtroom ---


def _courtroom_in_province(*, dishonorable: tuple[str, ...] = ()) -> EngineSession:
    """P1 with the Courtroom face-up in a Province, the Favor uncontrolled, and ``dishonorable``
    Personalities in play."""
    state = TableState.empty_two_seat()
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    put_in_play(state, holding("mine", gold_production=4))
    for card_id in dishonorable:
        put_in_play(state, personality(card_id)).dishonor()
    put_in_play(state, personality("upright"))
    province_card(state, "courtroom", printed_id="the_ivory_courtroom", gold_cost=2)
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_the_courtroom_responds_to_its_own_recruit_by_taking_the_favor():
    session = _courtroom_in_province(dishonorable=("shamed", "disgraced"))
    end_phase(session)
    end_phase(session)  # through the Battle phase into the Dynasty phase
    session.act(P1, ActivateAbility("courtroom", RECRUIT))
    pay(session, P1)
    assert session.game.favor_holder is None, "nothing happens until the Response is taken"
    assert ActivateAbility("courtroom", THE_IVORY_COURTROOM_FAVOR) in session.legal_actions(P1)

    session.act(P1, ActivateAbility("courtroom", THE_IVORY_COURTROOM_FAVOR))
    assert session.game.favor_holder is P1
    assert set(session.game.pending.candidates) == {"shamed", "disgraced"}
    session.submit(P1, DecisionResponse(("shamed",)))

    game = session.game
    assert game.table.cards_by_id["shamed"].dishonorable is False
    assert game.table.cards_by_id["disgraced"].dishonorable is True


def test_the_courtroom_rehonor_may_be_declined():
    session = _courtroom_in_province(dishonorable=("shamed",))
    end_phase(session)
    end_phase(session)
    session.act(P1, ActivateAbility("courtroom", RECRUIT))
    pay(session, P1)
    session.act(P1, ActivateAbility("courtroom", THE_IVORY_COURTROOM_FAVOR))

    session.submit(P1, DecisionResponse(()))

    assert session.game.favor_holder is P1
    assert session.game.table.cards_by_id["shamed"].dishonorable is True


def test_the_courtroom_asks_nothing_with_nobody_to_rehonor():
    session = _courtroom_in_province()
    end_phase(session)
    end_phase(session)
    session.act(P1, ActivateAbility("courtroom", RECRUIT))
    pay(session, P1)

    session.act(P1, ActivateAbility("courtroom", THE_IVORY_COURTROOM_FAVOR))

    assert session.game.favor_holder is P1
    assert session.game.pending is None


def test_passing_the_response_leaves_the_favor_uncontrolled():
    session = _courtroom_in_province()
    end_phase(session)
    end_phase(session)
    session.act(P1, ActivateAbility("courtroom", RECRUIT))
    pay(session, P1)

    session.act(P1, Pass())

    assert session.game.favor_holder is None
    assert ActivateAbility("courtroom", THE_IVORY_COURTROOM_FAVOR) not in session.legal_actions(P1)


def test_the_courtroom_in_play_does_not_respond_to_another_cards_recruit():
    state = TableState.empty_two_seat()
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    put_in_play(state, holding("mine", gold_production=4))
    put_in_play(state, holding("courtroom", printed_id="the_ivory_courtroom"))
    province_card(state, "farm", printed_id="rice_farm", gold_cost=2)
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)

    session.act(P1, ActivateAbility("farm", RECRUIT))
    pay(session, P1)

    assert session.game.round_stack == []
    assert ActivateAbility("courtroom", THE_IVORY_COURTROOM_FAVOR) not in session.legal_actions(P1)


def test_the_courtroom_may_be_recruited_in_the_action_phase_as_a_political_action():
    # "Political Open, :gstar:: If this Holding is in your Province, Recruit it."
    session = _courtroom_in_province()

    assert ActivateAbility("courtroom", THE_IVORY_COURTROOM_RECRUIT) in session.legal_actions(P1)
    session.act(P1, ActivateAbility("courtroom", THE_IVORY_COURTROOM_RECRUIT))
    assert action_keywords(session.game, answered_action(session.game)) == {keywords.POLITICAL}
    pay(session, P1)
    session.act(P1, ActivateAbility("courtroom", THE_IVORY_COURTROOM_FAVOR))

    assert session.game.favor_holder is P1


def test_the_courtroom_recruited_in_the_dynasty_phase_is_not_a_political_action():
    session = _courtroom_in_province()
    end_phase(session)
    end_phase(session)

    session.act(P1, ActivateAbility("courtroom", RECRUIT))

    assert action_keywords(session.game, answered_action(session.game)) == frozenset()


# --- Beset from All Sides ---


def _beset_game(*, chi: int = 3, deck: tuple[str, ...] = ("top", "second", "third", "fourth")):
    """P1 holding Beset from All Sides, gold for it, an unbowed Courtier of ``chi`` Chi, and a Fate
    deck reading ``deck`` from the top."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("sh", printed_id="plain_stronghold", gold_production=4, owner=P1))
    put_in_play(state, personality("courtier", chi=chi, keywords=("Courtier",)))
    put_in_play(state, personality("bushi", chi=chi))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                FatePrint,
                id="beset",
                name="Beset from All Sides",
                printed_id="beset_from_all_sides",
                side=Side.FATE,
                owner=P1,
                gold_cost=2,
                keywords=("Political",),
            ),
        )
    )
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        register(state, fate_card(card_id, P1)) for card_id in reversed(deck)
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _p1_fate_deck_top_first(session: EngineSession) -> list[str]:
    """P1's Fate deck, top first."""
    return [card.id for card in reversed(session.game.table.decks[DeckKey(P1, Side.FATE)].cards)]


def _play_beset_to_the_look(session: EngineSession) -> None:
    session.act(P1, PlayStrategy("beset"))
    pay(session, P1)
    pending = session.game.pending
    assert isinstance(pending, ChooseAbilityTarget) and pending.candidates == ("courtier",)
    session.submit(P1, DecisionResponse(("courtier",)))


def test_beset_targets_only_unbowed_courtiers():
    """Neither the Personality without the keyword nor the Courtier already bowed is offered."""
    session = _beset_game()
    tired = put_in_play(session.game, personality("tired", keywords=("Courtier",)))
    tired.bow()  # after start, which straightens the active seat's board
    session.act(P1, PlayStrategy("beset"))
    pay(session, P1)

    assert session.game.pending.candidates == ("courtier",)


def test_beset_can_be_backed_out_of_until_the_cards_are_seen():
    session = _beset_game()
    session.act(P1, PlayStrategy("beset"))
    pay(session, P1)

    session.cancel(P1)

    assert session.game.pending is None
    assert "beset" in _hand(session)
    assert not session.game.table.cards_by_id["courtier"].bowed


def test_beset_looks_at_the_courtiers_chi_in_cards_and_cannot_be_backed_out_of():
    session = _beset_game(chi=3)

    _play_beset_to_the_look(session)

    assert session.game.look.card_ids == ("top", "second", "third")
    assert session.game.table.cards_by_id["courtier"].bowed
    pending = session.game.pending
    assert isinstance(pending, ChooseCards) and pending.candidates == ("top", "second", "third")
    assert pending.minimum == 0
    assert pending.pick_label == "Put on the bottom of your deck"
    with pytest.raises(ValueError):
        session.cancel(P1)


def test_beset_puts_the_chosen_card_on_the_bottom_and_draws_what_was_put_on_top_last():
    session = _beset_game(chi=3)
    _play_beset_to_the_look(session)

    session.submit(P1, DecisionResponse(("second",)))
    pending = session.game.pending
    assert isinstance(pending, ArrangeCards) and set(pending.candidates) == {"top", "third"}
    assert not pending.to_bottom
    session.submit(P1, DecisionResponse(("top", "third")))

    assert _hand(session) == ["third"]
    assert _p1_fate_deck_top_first(session) == ["top", "fourth", "second"]
    assert session.game.look is None
    assert session.game.pending is None
    assert session.log.replay() == session.game


def test_beset_declined_puts_every_card_back_before_the_draw():
    session = _beset_game(chi=2)
    _play_beset_to_the_look(session)

    session.submit(P1, DecisionResponse(()))
    pending = session.game.pending
    assert isinstance(pending, ArrangeCards) and pending.candidates == ("top", "second")
    session.submit(P1, DecisionResponse(pending.unchanged))

    assert _hand(session) == ["top"]
    assert _p1_fate_deck_top_first(session) == ["second", "third", "fourth"]


def test_beset_with_one_card_seen_has_nothing_to_arrange_after_it_goes_to_the_bottom():
    session = _beset_game(chi=1)
    _play_beset_to_the_look(session)

    session.submit(P1, DecisionResponse(("top",)))

    assert session.game.pending is None
    assert _hand(session) == ["second"]
    assert _p1_fate_deck_top_first(session) == ["third", "fourth", "top"]


def test_a_bot_plays_beset_through_to_the_draw():
    """The bots answer by prefix: nothing for the may-choice, the look's own order for the
    arrangement. Both are legal, so a bot never stalls on the chain."""
    session = _beset_game(chi=3)
    agent = AutoAgent()
    session.act(P1, PlayStrategy("beset"))
    pay(session, P1)
    while session.game.pending is not None:
        session.submit(P1, agent.decide(session.game.pending, session.project(P1)))

    assert session.game.look is None
    assert _hand(session) == ["top"]
    assert _p1_fate_deck_top_first(session) == ["second", "third", "fourth"]


def test_beset_on_an_empty_fate_deck_bows_the_courtier_and_asks_nothing():
    session = _beset_game(deck=())

    _play_beset_to_the_look(session)

    assert session.game.table.cards_by_id["courtier"].bowed
    assert session.game.pending is None
    assert session.game.look is None


# --- Dragon Elite Inkyo ---


def _inkyo_against(enemy_chi: int) -> EngineSession:
    """Inkyo, a 0 Chi Monk Follower, on P1's 1 Chi Personality at the battlefield, against P2's
    Personality there, with Blood of Fu Leng in P1's hand to check a card's Chi as a Kiho."""
    blood = L5RCard.of(
        FatePrint,
        id="blood",
        name="Blood of Fu Leng",
        printed_id="blood_of_fu_leng",
        side=Side.FATE,
        owner=P1,
    )
    session = combat_segment(
        [personality("bearer", chi=1), personality("enemy", owner=P2, chi=enemy_chi)],
        {"bearer": 0},
        {"enemy": 0},
        in_hand=[blood],
    )
    inkyo = attachment(
        "inkyo",
        printed_id="dragon_elite_inkyo",
        attachment_type=AttachmentType.FOLLOWER,
        force=3,
        keywords=(keywords.MONK, keywords.ELITE),
    )
    attached(session.game.table, inkyo, "bearer")
    return session


def test_inkyo_performs_a_kiho_at_3_chi():
    session = _inkyo_against(enemy_chi=2)

    session.act(P1, PlayStrategy("blood"))
    session.submit(P1, DecisionResponse(("inkyo",)))

    assert session.game.pending.candidates == ("enemy",)


def test_inkyo_cannot_perform_against_an_enemy_of_3_chi():
    session = _inkyo_against(enemy_chi=3)

    assert PlayStrategy("blood") not in session.legal_actions(P1)


def _with_lonely_battlefield() -> GameState:
    game = two_seat_game()
    terrain = put_in_play(
        game,
        L5RCard.of(
            ActionPrint,
            id="lonely",
            name="Lonely Battlefield",
            printed_id="lonely_battlefield",
            side=Side.FATE,
            owner=P1,
            keywords=(keywords.TERRAIN,),
        ),
    )
    ops.set_location(game.table, terrain, Location.at_battlefield(0))
    return game


def _force(game: GameState, card: L5RCard) -> int:
    return effective_stat(game, card, Stat.FORCE)


def test_lonely_battlefield_takes_2_force_from_every_personality_without_followers():
    game = _with_lonely_battlefield()
    alone = put_in_play(game, personality("alone", owner=P2, force=3))
    armed = put_in_play(game, personality("armed", owner=P1, force=3))
    attached(game, attachment("katana", owner=P1), "armed")
    escorted = put_in_play(game, personality("escorted", owner=P2, force=3))
    attached(
        game,
        attachment("ashigaru", owner=P2, attachment_type=AttachmentType.FOLLOWER, force=1),
        "escorted",
    )

    assert _force(game, alone) == 1
    assert _force(game, armed) == 1
    assert _force(game, escorted) == 3


def test_lonely_battlefield_gives_commanders_1_force():
    game = _with_lonely_battlefield()
    alone = put_in_play(
        game, personality("alone", owner=P2, force=3, keywords=(keywords.COMMANDER,))
    )
    escorted = put_in_play(
        game, personality("escorted", owner=P1, force=3, keywords=(keywords.COMMANDER,))
    )
    attached(
        game,
        attachment("ashigaru", owner=P1, attachment_type=AttachmentType.FOLLOWER, force=1),
        "escorted",
    )

    assert _force(game, alone) == 2
    assert _force(game, escorted) == 4


def test_lonely_battlefield_leaves_a_personality_waiting_in_a_province_alone():
    game = _with_lonely_battlefield()
    waiting = register(game.table, personality("waiting", owner=P1, force=3))
    waiting.turn_face_up()
    province = ProvinceZone(owner=P1)
    assert province.add(waiting)
    game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province

    assert _force(game, waiting) == 3


PLAYER, OPPONENT = PlayerId.P1, PlayerId.P2


def _uncertainty(state: TableState) -> L5RCard:
    """Uncertainty in the player's hand. It prints no Gold Cost."""
    card = register(
        state,
        L5RCard.of(
            ActionPrint,
            id="uncertainty",
            name="Uncertainty",
            printed_id="uncertainty",
            side=Side.FATE,
            owner=PLAYER,
            gold_cost=0,
        ),
    )
    state.zones[ZoneKey(PLAYER, ZoneRole.HAND)].add(card)
    return card


def _play_at(session: EngineSession, target_id: str) -> None:
    """Play Uncertainty and point it at ``target_id``."""
    session.act(PLAYER, PlayStrategy("uncertainty"))
    for _ in range(4):
        asked = session.game.pending
        if asked is None:
            return
        chosen = (target_id,) if target_id in asked.candidates else ()
        session.submit(asked.seat, DecisionResponse(chosen))
    raise AssertionError("the action never resolved")


def test_the_target_keeps_one_chi_however_far_the_penalty_takes_him():
    """A 2 Chi Personality given -2C reads 1, not 0. The minimum applies on top of the penalty."""
    state = TableState.empty_two_seat()
    put_in_play(state, personality("shiba", owner=OPPONENT, force=3, chi=2))
    _uncertainty(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)

    _play_at(session, "shiba")

    target = session.game.table.cards_by_id["shiba"]
    assert effective_chi(session.game, target) == 1
    assert effective_force(session.game, target) == 1


def test_the_target_survives_the_chi_penalty():
    """Without the minimum the -2C would take a 2 Chi Personality to zero and the Chi Death Rule
    would destroy him."""
    state = TableState.empty_two_seat()
    put_in_play(state, personality("shiba", owner=OPPONENT, force=3, chi=2))
    _uncertainty(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)

    _play_at(session, "shiba")

    assert "shiba" in {card.id for card in session.game.table.battlefield.cards}


def test_it_reaches_the_players_own_personality_too():
    """The card says "a target Personality" without naming a side."""
    state = TableState.empty_two_seat()
    put_in_play(state, personality("own", owner=PLAYER, force=4, chi=4))
    _uncertainty(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)

    _play_at(session, "own")

    target = session.game.table.cards_by_id["own"]
    assert effective_force(session.game, target) == 2
    assert effective_chi(session.game, target) == 2


def test_it_is_not_offered_with_no_personality_in_play():
    state = TableState.empty_two_seat()
    card = _uncertainty(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)

    assert PlayStrategy(card.id) not in session.legal_actions(PLAYER)


def test_it_is_offered_under_both_of_its_printed_designators():
    """'Battle/Open'. The Open half is reachable through a round today, the Battle half once battle
    rounds open one, and the card is the same card in either."""
    state = TableState.empty_two_seat()
    put_in_play(state, personality("shiba", owner=OPPONENT, force=3, chi=2))
    card = _uncertainty(state)
    game = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE).game

    uncertainty = ability_for(game, card)
    for designator in (ActionTiming.OPEN, ActionTiming.BATTLE):
        assert legality.playable(game, PLAYER, frozenset({designator})) == [(card, uncertainty)]
    assert legality.playable(game, PLAYER, frozenset({ActionTiming.DYNASTY})) == []


def test_the_penalty_and_the_minimum_both_wear_off_when_the_turn_ends():
    """Neither prints a duration, so both last until the end of the current turn (CR, Duration of
    Effects). A minimum that outlived its turn would keep a Personality out of the Chi Death Rule
    for the rest of the game."""
    state = TableState.empty_two_seat()
    put_in_play(state, personality("shiba", owner=OPPONENT, force=3, chi=2))
    _uncertainty(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)
    _play_at(session, "shiba")

    end_turn(session)

    target = session.game.table.cards_by_id["shiba"]
    assert effective_chi(session.game, target) == 2
    assert effective_force(session.game, target) == 3
    # A floor that outlived its turn is invisible while the stat is above it, so the assertion that
    # it is gone has to be a penalty that would otherwise be stopped by it.
    session.game.ongoing.append(
        Modifier("later", "shiba", Stat.CHI, -5, Duration.UNTIL_END_OF_TURN)
    )
    assert effective_chi(session.game, target) == 0


ATTACKER, DEFENDER = PlayerId.P1, PlayerId.P2


def _refugees_battle(
    *, holder: PlayerId = DEFENDER, defender_gold: int = 2, attacker_gold: int = 0
) -> EngineSession:
    """The Combat Segment of P1's attack, with Refugees in ``holder``'s hand. The Attacker sends a
    plain Personality, and the Defender sends one carrying a Follower and keeps one at home."""
    state = TableState.empty_two_seat()
    token_template(
        state,
        "ashigaru_sote",
        name="Ashigaru",
        card_type="Follower",
        keywords=("Ashigaru",),
        force=1,
    )
    province_card(state, "atk-prov0", seat=ATTACKER, index=0)
    province_card(state, "def-prov0", seat=DEFENDER, index=0)
    put_in_play(state, holding("mine", owner=DEFENDER, gold_production=defender_gold))
    put_in_play(state, holding("quarry", owner=ATTACKER, gold_production=attacker_gold))
    put_in_play(state, personality("raider", owner=ATTACKER, force=3))
    put_in_play(state, personality("guard", owner=DEFENDER, force=2))
    put_in_play(state, personality("escort", owner=DEFENDER, force=1))
    attached(state, attachment("yari", attachment_type=AttachmentType.FOLLOWER, force=1), "escort")
    state.zones[ZoneKey(holder, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="refugees",
                name="Refugees",
                printed_id="refugees",
                side=Side.FATE,
                owner=holder,
            ),
        )
    )
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(ATTACKER, DeclareAttack())
    session.submit(ATTACKER, DecisionResponse(("raider@0",)))
    session.submit(DEFENDER, DecisionResponse(("guard@0", "escort@0")))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    return session


def _reach_the_combat_segment(session: EngineSession, holder: PlayerId) -> None:
    """Pass out of the Engage Segment and hand the opportunity to ``holder``."""
    session.act(DEFENDER, Pass())
    session.act(ATTACKER, Pass())
    if holder is ATTACKER:
        session.act(DEFENDER, Pass())


def _offered_targets(session: EngineSession, holder: PlayerId) -> tuple[str, ...]:
    session.act(holder, PlayStrategy("refugees"))
    return session.game.pending.candidates


def test_refugees_targets_only_personalities_carrying_no_follower():
    """ "A Personality without Followers": either side's, since the card names no side. The escort
    has a Follower, so he is spared."""
    session = _refugees_battle()
    _reach_the_combat_segment(session, DEFENDER)

    assert set(_offered_targets(session, DEFENDER)) == {"raider", "guard"}


def test_the_target_goes_home_and_bows():
    session = _refugees_battle()
    _reach_the_combat_segment(session, DEFENDER)
    _offered_targets(session, DEFENDER)

    session.submit(DEFENDER, DecisionResponse(("raider",)))

    raider = session.game.table.cards_by_id["raider"]
    assert location_of(session.game.table, raider).is_home
    assert raider.bowed


def test_a_negated_move_leaves_the_target_unbowed():
    session = _refugees_battle()
    _reach_the_combat_segment(session, DEFENDER)
    session.game.ongoing.append(
        Negation("probe", Duration.UNTIL_END_OF_TURN, effect_kind=Move, subject_id="raider")
    )
    _offered_targets(session, DEFENDER)

    session.submit(DEFENDER, DecisionResponse(("raider",)))

    raider = session.game.table.cards_by_id["raider"]
    assert location_of(session.game.table, raider).battlefield == 0
    assert not raider.bowed


def test_paying_the_gold_buys_the_ashigaru():
    session = _refugees_battle()
    _reach_the_combat_segment(session, DEFENDER)
    _offered_targets(session, DEFENDER)
    session.submit(DEFENDER, DecisionResponse(("guard",)))

    session.submit(DEFENDER, DecisionResponse(("guard",)))  # yes to the offer
    pay(session, DEFENDER)

    guard = session.game.table.cards_by_id["guard"]
    assert [card.name for card in attachments_of(session.game, guard)] == ["Ashigaru"]


def test_the_offer_goes_to_the_targets_controller_not_the_seat_playing_it():
    """ "The target's controller may pay": the Defender plays Refugees at an attacking Personality,
    and it is the Attacker who is asked."""
    session = _refugees_battle(attacker_gold=2)
    _reach_the_combat_segment(session, DEFENDER)
    _offered_targets(session, DEFENDER)

    session.submit(DEFENDER, DecisionResponse(("raider",)))

    assert session.game.pending.seat is ATTACKER


def test_declining_the_ashigaru_costs_nothing():
    session = _refugees_battle()
    _reach_the_combat_segment(session, DEFENDER)
    _offered_targets(session, DEFENDER)
    session.submit(DEFENDER, DecisionResponse(("guard",)))
    before = session.game.gold[DEFENDER]

    session.submit(DEFENDER, DecisionResponse())

    guard = session.game.table.cards_by_id["guard"]
    assert attachments_of(session.game, guard) == ()
    assert session.game.gold[DEFENDER] == before


def test_the_offer_is_withheld_from_a_controller_who_could_not_pay():
    """ "May pay 1 Gold" is no offer at all to a seat with none to reach."""
    session = _refugees_battle(defender_gold=0)
    _reach_the_combat_segment(session, DEFENDER)
    _offered_targets(session, DEFENDER)

    session.submit(DEFENDER, DecisionResponse(("guard",)))

    assert session.game.pending is None


@pytest.mark.parametrize(
    "holder, standing_there",
    [(DEFENDER, ("guard", "escort")), (ATTACKER, ("raider",))],
    ids=["defender", "attacker"],
)
def test_it_is_played_with_no_units_at_the_battlefield(holder, standing_there):
    """ "Absent Battle" is the plain designator, so the exception is not conditioned on which side
    of the battle the seat is on."""
    session = _refugees_battle(holder=holder)
    _reach_the_combat_segment(session, holder)
    table = session.game.table
    for card_id in standing_there:
        ops.return_home(table, table.cards_by_id[card_id])

    assert PlayStrategy("refugees") in session.legal_actions(holder)


# --- Palm Strike ---


def _palm_strike_battle(*, armed_monk: bool = False) -> EngineSession:
    """P1's Monk against P2's guard and armed guard at the battlefield, P2's sentry at home, and
    Palm Strike in P1's hand."""
    session = combat_segment(
        [
            personality("monk", keywords=(keywords.MONK,)),
            personality("guard", owner=P2),
            personality("armed", owner=P2),
            personality("sentry", owner=P2),
        ],
        {"monk": 0},
        {"guard": 0, "armed": 0},
    )
    table = session.game.table
    attached(table, attachment("blade", owner=P2, keywords=(keywords.WEAPON,)), "armed")
    if armed_monk:
        attached(table, attachment("sword", keywords=(keywords.WEAPON,)), "monk")
    strike = L5RCard.of(
        FatePrint,
        id="strike",
        printed_id="palm_strike",
        name="Palm Strike",
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
        keywords=(keywords.KIHO,),
    )
    table.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(table, strike))
    return session


def test_palm_strike_bows_an_unarmed_enemy_at_the_battlefield():
    session = _palm_strike_battle()

    session.act(P1, PlayStrategy("strike"))
    session.submit(P1, DecisionResponse(("monk",)))
    assert session.game.pending.candidates == ("guard",)
    session.submit(P1, DecisionResponse(("guard",)))

    assert session.game.table.cards_by_id["guard"].bowed
    assert not session.game.table.cards_by_id["monk"].bowed


def test_palm_strike_needs_an_unarmed_monk():
    session = _palm_strike_battle(armed_monk=True)

    assert PlayStrategy("strike") not in session.legal_actions(P1)


def _oaths_game(*, holds_favor: bool = True, yojimbo: bool = False) -> GameState:
    """A battle each side has a unit in, so the Rule of Presence is what lets P1 act at all, with
    an enemy Personality to send home."""
    game = GameState.start(
        TableState.empty_two_seat(), PlayerId.P1, seed=0, ruleset=ruleset.SHATTERED_EMPIRE
    )
    game.table.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    game.attack = AttackPhase(
        attacker=PlayerId.P1,
        defender=PlayerId.P2,
        battlefields=(BattlefieldInfo(province=ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0)),),
        current=0,
    )
    for card_id, owner in (("guard", PlayerId.P2), ("bushi", PlayerId.P1)):
        unit = put_in_play(game, personality(card_id, owner=owner))
        ops.set_location(game.table, unit, Location.at_battlefield(0))
    if yojimbo:
        put_in_play(game, personality("kakita", keywords=(keywords.YOJIMBO,)))
    if holds_favor:
        TakeFavor(PlayerId.P1).perform(game)
    return game


def _oaths(game: GameState):
    """Honor Your Oaths in its controller's hand, where a Strategy is played from, and its
    ability."""
    card = register(
        game.table,
        L5RCard.of(
            ActionPrint,
            id="oaths",
            name="Honor Your Oaths",
            printed_id="honor_your_oaths",
            side=Side.FATE,
            owner=PlayerId.P1,
            gold_cost=0,
        ),
    )
    game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(card)
    return card, ability_for(game, card, None)


def test_discarding_the_favor_for_the_second_clause_is_not_a_favor_cost():
    # ShE datasheet, The Favor Icon: the icon is a cost only in the cost block, and here it is in the
    # effect text.
    game = _oaths_game(yojimbo=True)
    source, ability = _oaths(game)
    game.action_record.action = ActivateAbility(source.id)
    game.action_record.seat = PlayerId.P1
    estate = put_in_play(
        game,
        L5RCard.of(
            StrongholdPrint,
            id="estate",
            name="The Palatial Estate of the Crane",
            printed_id="the_palatial_estate_of_the_crane",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
        ),
    )

    resolve_effects(
        game, ability.effects(game, answered_action(game), source, game.table.cards_by_id["guard"])
    )
    submit(game, DecisionResponse(choices=(DISCARD_THE_FAVOR,)))

    assert game.table.seats[PlayerId.P1].honor == 1
    assert game.favor_holder is None
    assert not is_favor_action(game)
    assert ability_for(game, estate, None).targets(game, answered_action(game), estate) == []


# --- Ichiro Yojimbo ---


def _yojimbo_game():
    state = TableState.empty_two_seat()
    token_template(state, MEDIUM_FOLLOWER, name="Medium Follower", card_type="Follower", force=1)
    put_in_play(state, stronghold(P1, gold_production=4))
    put_in_play(state, personality("lord", force=2, chi=3))
    put_in_play(state, personality("cousin", force=2, chi=3))
    _hand_an_attachment(state, attachment("ichiro", printed_id="ichiro_yojimbo", force=2))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _hand_an_attachment(state, card):
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, card))


def _equip(session, card_id, target_id):
    session.act(P1, Equip(card_id))
    session.submit(P1, DecisionResponse((target_id,)))


def test_ichiro_yojimbo_brings_a_second_follower():
    session = _yojimbo_game()

    _equip(session, "ichiro", "lord")
    assert isinstance(session.game.pending, ChooseCards)
    session.submit(P1, DecisionResponse(("cousin",)))

    game = session.game
    created = attachments_of(game, game.table.cards_by_id["cousin"])[0]
    assert created.name == "Medium Follower"
    assert created.is_token is True


def test_the_second_follower_need_not_join_the_personality_ichiro_did():
    session = _yojimbo_game()

    _equip(session, "ichiro", "lord")

    assert set(session.game.pending.candidates) == {"lord", "cousin"}


def test_only_ichiros_own_arrival_brings_a_follower():
    """The trigger fires for every copy in play, so it has to know which one arrived."""
    session = _yojimbo_game()
    game = session.game
    put_in_play(game, personality("other", force=2, chi=3))
    plain = attachment("plain", force=1)
    _hand_an_attachment(game.table, plain)
    _equip(session, "ichiro", "lord")
    session.submit(P1, DecisionResponse(("lord",)))
    session.act(PlayerId.P2, Pass())  # the opportunity comes back around to P1

    _equip(session, "plain", "other")

    assert game.pending is None
    assert attachments_of(game, game.table.cards_by_id["other"]) == (plain,)


# --- Temple to the Elements ---


def _temple_game() -> EngineSession:
    """Temple to the Elements in P1's play, beside P1's Monk, Shugenja and Bushi and P2's Monk."""
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P1))
    put_in_play(state, register(state, holding("temple", printed_id="temple_to_the_elements")))
    put_in_play(state, register(state, personality("monk", keywords=("Monk",))))
    put_in_play(state, register(state, personality("shugenja", keywords=("Shugenja",))))
    put_in_play(state, register(state, personality("bushi", keywords=("Bushi",))))
    put_in_play(state, register(state, personality("theirs", owner=P2, keywords=("Monk",))))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_temple_to_the_elements_targets_your_monks_and_shugenja_bowed_or_not():
    session = _temple_game()
    session.game.table.cards_by_id["monk"].bow()

    session.act(P1, ActivateAbility("temple"))

    assert set(session.game.pending.candidates) == {"monk", "shugenja"}


def test_temple_to_the_elements_gives_the_named_element_until_the_end_of_the_turn():
    session = _temple_game()
    monk = session.game.table.cards_by_id["monk"]

    session.act(P1, ActivateAbility("temple"))
    session.submit(P1, DecisionResponse(("monk",)))
    pending = session.game.pending
    assert isinstance(pending, ChooseOption)
    assert pending.candidates == ("Air", "Earth", "Fire", "Water")
    session.submit(P1, DecisionResponse(("Earth",)))

    assert has_keyword(session.game, monk, "Earth")
    end_turn(session)
    assert not has_keyword(session.game, monk, "Earth")


# --- Sanctioned Duel ---


def _sanctioned_duel_game(*, chi: dict[PlayerId, int] | None = None) -> EngineSession:
    """Sanctioned Duel in P1's hand, P1's unbowed Personality and P2's rival in play with ``chi``
    each, and one card of Focus Value 1 in each hand to focus with."""
    chi = {P1: 3, P2: 3} if chi is None else chi
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    put_in_play(state, register(state, personality("mine", owner=P1, chi=chi[P1])))
    put_in_play(state, register(state, personality("theirs", owner=P2, chi=chi[P2])))
    strategy = register(
        state,
        L5RCard.of(
            FatePrint,
            id="duel",
            printed_id="sanctioned_duel",
            name="Sanctioned Duel",
            side=Side.FATE,
            owner=P1,
            gold_cost=0,
        ),
    )
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(strategy)
    for seat in PlayerId:
        card = register(state, focus_card(f"{seat.name}-fv", seat, 1))
        state.zones[ZoneKey(seat, ZoneRole.HAND)].add(card)
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _challenge(session: EngineSession) -> None:
    """Play the Strategy, target the challenger, and pick whom it challenges."""
    session.act(P1, PlayStrategy("duel"))
    session.submit(P1, DecisionResponse(("mine",)))
    session.submit(P1, DecisionResponse(("theirs",)))


def test_sanctioned_duel_offers_the_challenged_seat_the_choice_to_refuse():
    session = _sanctioned_duel_game()

    _challenge(session)

    pending = session.game.pending
    assert isinstance(pending, ChooseOption)
    assert pending.seat is P2
    assert pending.candidates == (SANCTIONED_DUEL_REFUSE, SANCTIONED_DUEL_ACCEPT)
    # A refused challenge creates no duel, so nothing is on the game until the answer comes back.
    assert session.game.duel is None


def test_refusing_sanctioned_duel_dishonors_him_and_creates_no_duel():
    session = _sanctioned_duel_game()
    _challenge(session)

    session.submit(P2, DecisionResponse((SANCTIONED_DUEL_REFUSE,)))

    assert session.game.table.cards_by_id["theirs"].dishonorable is True
    assert session.game.table.seats[P1].honor == 2
    # "The duel doesn't happen" (CR, Challenge): no record, and both Personalities stay.
    assert session.game.duel is None
    assert {"mine", "theirs"} <= _in_play(session)


def test_accepting_sanctioned_duel_fights_it_and_destroys_the_loser():
    session = _sanctioned_duel_game(chi={P1: 5, P2: 2})
    _challenge(session)

    session.submit(P2, DecisionResponse((SANCTIONED_DUEL_ACCEPT,)))

    assert isinstance(session.game.pending, FocusOrStrike)
    session.submit(P2, DecisionResponse((STRIKE,)))

    assert session.game.duel.outcome.winners == (P1,)
    assert "theirs" not in _in_play(session)
    # Nothing happens to the winner, and the refusal branch did not run.
    assert "mine" in _in_play(session)
    assert session.game.table.cards_by_id["mine"].dishonorable is False
    assert session.game.table.seats[P1].honor == 0


def test_sanctioned_duels_loser_is_read_when_the_duel_ends_not_when_it_is_declared():
    # The Chi the duelists enter on is reversed by what each focuses, so a destruction decided at
    # declaration would kill the wrong Personality.
    session = _sanctioned_duel_game(chi={P1: 2, P2: 3})
    _challenge(session)
    session.submit(P2, DecisionResponse((SANCTIONED_DUEL_ACCEPT,)))
    session.submit(P2, DecisionResponse((focus_token("P2-fv"),)))

    session.submit(P1, DecisionResponse((focus_token("P1-fv"),)))

    # Neither seat has a second card to focus, so the duel strikes without being asked again.
    assert session.game.duel.outcome.totals == {P1: 3, P2: 4}
    assert "mine" not in _in_play(session)
    assert "theirs" in _in_play(session)


def test_sanctioned_duel_replays_after_refusing():
    session = _sanctioned_duel_game()
    _challenge(session)

    session.submit(P2, DecisionResponse((SANCTIONED_DUEL_REFUSE,)))

    assert replay(session.log).table == session.game.table


def test_sanctioned_duel_replays_after_accepting():
    session = _sanctioned_duel_game()
    _challenge(session)
    session.submit(P2, DecisionResponse((SANCTIONED_DUEL_ACCEPT,)))

    session.submit(P2, DecisionResponse((STRIKE,)))

    assert replay(session.log).table == session.game.table


def test_sanctioned_duel_records_the_challengers_controller_as_destroying_the_loser():
    # The seat answering the refuse-or-accept question is the challenged one, so a destruction
    # attributed to the answerer would read as the loser destroying its own Personality.
    session = _sanctioned_duel_game(chi={P1: 5, P2: 2})
    _challenge(session)
    session.submit(P2, DecisionResponse((SANCTIONED_DUEL_ACCEPT,)))

    session.submit(P2, DecisionResponse((STRIKE,)))

    destroyed = [event for event in session.game.turn_events if isinstance(event, Destroyed)]
    assert [(event.card_id, event.cause) for event in destroyed] == [("theirs", P1)]


def test_sanctioned_duel_is_not_offered_with_no_personality_to_challenge():
    # Both targets have to exist, and the challenged one is picked after the card is played, so an
    # ability offered on the challenger alone strands the seat on a choice with no candidates.
    session = _sanctioned_duel_game()
    ops.remove_card(session.game.table, session.game.table.cards_by_id["theirs"])

    assert PlayStrategy("duel") not in session.legal_actions(P1)


def test_sanctioned_duel_is_not_offered_when_the_rival_may_not_be_challenged():
    def _theirs_may_not_be_challenged(game, holder, challenger, challenged):
        return challenged.id != "theirs"

    with probe_challenge_restriction("theirs", _theirs_may_not_be_challenged):
        session = _sanctioned_duel_game()

        assert PlayStrategy("duel") not in session.legal_actions(P1)


def test_sanctioned_duel_pays_the_rivals_challenge_cost_when_it_picks_him():
    def _discard_to_challenge(game, holder, challenger, challenged):
        seat = challenger.owner
        return [DiscardFromHand(seat, 1, seat, seat)] if challenged is holder else []

    with probe_challenge_cost("theirs", _discard_to_challenge):
        session = _sanctioned_duel_game()

        _challenge(session)

        discard = session.game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
        assert "P1-fv" in {card.id for card in discard}
        assert isinstance(session.game.pending, ChooseOption)


def test_sanctioned_duel_does_not_target_a_bowed_challenger():
    session = _sanctioned_duel_game()
    session.game.table.cards_by_id["mine"].bow()

    assert PlayStrategy("duel") not in session.legal_actions(P1)


def test_sanctioned_duel_challenges_only_another_players_personality():
    session = _sanctioned_duel_game()
    put_in_play(session.game, register(session.game.table, personality("second", owner=P1)))

    session.act(P1, PlayStrategy("duel"))
    session.submit(P1, DecisionResponse(("mine",)))

    # "another player's target Personality": your own second Personality is not a candidate, and a
    # challenge between two of your own would not happen at all (CR, Challenge).
    assert session.game.pending.candidates == ("theirs",)


def test_sanctioned_duel_asks_nothing_when_the_last_rival_leaves_after_it_is_announced():
    # The candidates are recomputed when the target is answered, which is after the board could
    # have changed. A `Choose` of one from none would pend with no answer that satisfies it.
    session = _sanctioned_duel_game()

    session.act(P1, PlayStrategy("duel"))
    ops.remove_card(session.game.table, session.game.table.cards_by_id["theirs"])
    session.submit(P1, DecisionResponse(("mine",)))

    # "A challenge does not happen" (CR, Challenge), so the Strategy resolves having done nothing.
    assert session.game.pending is None
    assert session.game.duel is None


def test_a_challenge_that_did_not_happen_destroys_nobody_in_the_next_duel():
    """The destruction is delayed to a duel's end, and nothing discards it when the challenge turns
    out not to happen. Read off ``game.duel`` alone it would fire on whatever duel ended next."""
    session = _sanctioned_duel_game()
    put_in_play(session.game, register(session.game.table, personality("second", owner=P1, chi=1)))
    put_in_play(session.game, register(session.game.table, personality("other", owner=P2, chi=9)))
    _challenge(session)
    # The challenged Personality leaves between the challenge and the answer, so the challenge does
    # not happen (CR, Challenge) and no duel is created for the destruction to read.
    ops.remove_card(session.game.table, session.game.table.cards_by_id["theirs"])

    session.submit(P2, DecisionResponse((SANCTIONED_DUEL_ACCEPT,)))
    assert session.game.duel is None

    declare_duel(
        session.game, challenger_duelist="second", challenged_duelist="other", source="second"
    )
    run_stack(session.game)
    # Both seats hold a card to focus, so the second duel pauses until one of them strikes.
    session.submit(session.game.pending.seat, DecisionResponse((STRIKE,)))

    assert session.game.duel.outcome.losers == (P1,)
    assert "second" in _in_play(session)


def test_sanctioned_duel_destroys_both_personalities_when_neither_wins():
    # Equal totals that the Duelist tiebreak cannot separate are lost by both (CR, Duel), and the
    # card destroys the loser rather than a single loser.
    session = _sanctioned_duel_game(chi={P1: 3, P2: 3})
    _challenge(session)
    session.submit(P2, DecisionResponse((SANCTIONED_DUEL_ACCEPT,)))

    session.submit(P2, DecisionResponse((STRIKE,)))

    assert session.game.duel.outcome.winners == ()
    assert set(session.game.duel.outcome.losers) == {P1, P2}
    assert {"mine", "theirs"} & _in_play(session) == set()


# --- Togashi Korimi ---


def _korimi_game(*, also_in_province: tuple[L5RCard, ...] = ()) -> EngineSession:
    """P1's Dynasty phase, with Korimi face-up in P1's first Province, gold to Recruit her, and one
    card in P1's Fate deck to draw. ``also_in_province`` fill further Provinces face-up."""
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1, gold_production=8)))
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("drawn", P1))]
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [
        register(state, personality(f"refill{index}", owner=P1)) for index in range(3)
    ]
    for index, card in enumerate(
        (personality("korimi", owner=P1, printed_id=KORIMI, gold_cost=5), *also_in_province)
    ):
        register(state, card).turn_face_up()
        province = ProvinceZone(owner=P1)
        province.add(card)
        state.zones[ZoneKey(P1, ZoneRole.PROVINCE, index)] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)
    return session


KORIMI = "togashi_korimi"


def test_recruiting_korimi_offers_her_response_to_bow_and_draw():
    session = _korimi_game()
    session.act(P1, ActivateAbility("korimi", RECRUIT))
    pay(session, P1)

    session.act(P1, ActivateAbility("korimi"))

    assert session.game.table.cards_by_id["korimi"].bowed
    assert "drawn" in _hand(session)


def test_korimi_draws_nothing_when_her_response_is_passed():
    session = _korimi_game()
    session.act(P1, ActivateAbility("korimi", RECRUIT))
    pay(session, P1)

    session.act(P1, Pass())

    assert not session.game.table.cards_by_id["korimi"].bowed
    assert "drawn" not in _hand(session)


def test_korimi_answers_no_recruit_but_her_own():
    session = _korimi_game(also_in_province=(personality("other", owner=P1, gold_cost=1),))
    session.act(P1, ActivateAbility("korimi", RECRUIT))
    pay(session, P1)
    session.act(P1, Pass())

    session.act(P1, ActivateAbility("other", RECRUIT))
    pay(session, P1)

    assert ActivateAbility("korimi") not in session.legal_actions(P1)


def test_korimi_has_two_more_force_while_defending():
    game = two_seat_game()
    game.attack = AttackPhase(
        attacker=P2,
        defender=P1,
        battlefields=(BattlefieldInfo(province=ZoneKey(P1, ZoneRole.PROVINCE, 0)),),
        current=0,
    )
    korimi = put_in_play(game, personality("korimi", owner=P1, printed_id=KORIMI, force=3))
    assert effective_force(game, korimi) == 3  # at home, not defending

    ops.set_location(game.table, korimi, Location.at_battlefield(0))

    assert effective_force(game, korimi) == 5


def _tome_game(*, production: int = 3, fate_deck: int = 1) -> EngineSession:
    """Ancient Tome attached to a Personality, with ``production`` gold to reach its cost."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("sh", printed_id="plain_stronghold", gold_production=production))
    put_in_play(state, personality("bearer", owner=P1, chi=3))
    attached(state, attachment("tome", printed_id="ancient_tome", gold_cost=2), "bearer")
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        register(state, fate_card(f"P1-fd{index}", P1)) for index in range(fate_deck)
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_ancient_tome_draws_a_card_for_its_gold_and_its_bow():
    session = _tome_game()

    session.act(P1, ActivateAbility("tome"))
    pay(session, P1)

    assert session.game.pending is None
    assert action_targets(answered_action(session.game)) == ()
    assert _hand(session) == ["P1-fd0"]
    assert session.game.table.cards_by_id["tome"].bowed
    assert session.game.gold[P1] == 0  # 3 produced, 3 spent


def test_a_bowed_tome_is_not_offered():
    """The bow is half its cost, and a bowed card cannot pay one (CR, Costs)."""
    session = _tome_game()
    session.game.table.cards_by_id["tome"].bow()

    assert ActivateAbility("tome") not in session.legal_actions(P1)


def test_a_tome_its_seat_cannot_pay_for_is_not_offered():
    session = _tome_game(production=2)

    assert ActivateAbility("tome") not in session.legal_actions(P1)


def test_an_empty_fate_deck_still_costs_the_gold_and_the_bow():
    """Drawing from an exhausted deck draws nothing. The cost is paid all the same (CR, Costs)."""
    session = _tome_game(fate_deck=0)

    session.act(P1, ActivateAbility("tome"))
    pay(session, P1)

    assert _hand(session) == []
    assert session.game.table.cards_by_id["tome"].bowed


# --- Divination Bowl ---


def _bowl_game(deck=("a", "b", "c", "d")) -> EngineSession:
    """P1's Personality carrying a Divination Bowl, over a Fate deck reading ``deck`` from the
    top."""
    state = TableState.empty_two_seat()
    put_in_play(state, personality("bearer"))
    attached(state, attachment("bowl", printed_id="divination_bowl"), "bearer")
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        register(state, fate_card(card_id, P1)) for card_id in reversed(deck)
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_divination_bowl_looks_at_three_and_puts_them_back_in_the_order_given():
    session = _bowl_game()
    session.act(P1, ActivateAbility("bowl", "look"))
    pending = session.game.pending
    assert isinstance(pending, ArrangeCards) and pending.candidates == ("a", "b", "c")
    assert session.game.table.cards_by_id["bowl"].bowed

    session.submit(P1, DecisionResponse(("a", "c", "b")))

    assert _p1_fate_deck_top_first(session) == ["b", "c", "a", "d"]
    assert session.game.look is None
    assert session.log.replay() == session.game


def test_divination_bowl_is_offered_on_another_seats_turn():
    session = _bowl_game()
    end_turn(session)
    session.act(P2, Pass())

    assert session.game.round.priority is P1
    assert ActivateAbility("bowl", "look") in session.legal_actions(P1)


def test_divination_bowl_draws_and_destroys_itself():
    session = _bowl_game()

    session.act(P1, ActivateAbility("bowl", "draw_and_destroy"))

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert [card.id for card in hand] == ["a"]
    assert "bowl" not in {card.id for card in session.game.table.battlefield.cards}


# --- Shrine of Compassion (Experienced) ---

SHRINE = "shrine_of_compassion_experienced"


def _shrine_table(*, p1_provinces: int, p2_provinces: int) -> TableState:
    state = TableState.empty_two_seat()
    put_in_play(state, holding("shrine", printed_id=SHRINE, gold_production=2))
    for seat, count in ((P1, p1_provinces), (PlayerId.P2, p2_provinces)):
        for index in range(count):
            province_card(state, f"{seat.name}-prov{index}", seat=seat, index=index)
    return state


def test_shrine_of_compassion_gives_its_target_compassion_and_nothing_else():
    state = _shrine_table(p1_provinces=1, p2_provinces=1)
    put_in_play(state, holding("outpost", printed_id="imperial_treasurers_outpost"))
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("drawn", P1))]
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("shrine"))
    session.submit(P1, DecisionResponse(("outpost",)))
    session.act(PlayerId.P2, Pass())
    session.act(P1, ActivateAbility("outpost"))

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert [card.id for card in hand] == ["drawn"]
    assert has_compassion(session.game, P1) is False


def _challenge_battle() -> EngineSession:
    """The Combat Segment of P1's attack, with Inexplicable Challenge in the Attacker's hand.

    The Attacker sends a bushi and keeps a Courtier at home. The Defender sends a plain Personality
    and one carrying a Follower, and keeps a Holding at home.
    """
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=ATTACKER, index=0)
    province_card(state, "def-prov0", seat=DEFENDER, index=0)
    put_in_play(state, personality("bushi", owner=ATTACKER, force=3))
    put_in_play(state, personality("courtier", owner=ATTACKER, force=0, keywords=("Courtier",)))
    put_in_play(state, personality("guard", owner=DEFENDER, force=2))
    put_in_play(state, personality("escort", owner=DEFENDER, force=1))
    attached(
        state,
        attachment("yari", owner=DEFENDER, attachment_type=AttachmentType.FOLLOWER, force=1),
        "escort",
    )
    put_in_play(state, holding("mine", owner=DEFENDER, gold_production=1))
    state.zones[ZoneKey(ATTACKER, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="challenge",
                name="Inexplicable Challenge",
                printed_id="inexplicable_challenge",
                side=Side.FATE,
                owner=ATTACKER,
            ),
        )
    )
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(ATTACKER, DeclareAttack())
    session.submit(ATTACKER, DecisionResponse(("bushi@0",)))
    session.submit(DEFENDER, DecisionResponse(("guard@0", "escort@0")))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    session.act(DEFENDER, Pass())
    session.act(ATTACKER, Pass())
    session.act(DEFENDER, Pass())
    return session


def _announce_challenge(session: EngineSession) -> tuple[str, ...]:
    """Play the Strategy and return the Courtiers it offers."""
    session.act(ATTACKER, PlayStrategy("challenge"))
    return session.game.pending.candidates


def test_the_challenge_is_targeted_at_a_courtier_standing_at_home():
    session = _challenge_battle()

    assert _announce_challenge(session) == ("courtier",)
    assert session.game.pending.prompt() == (
        "Inexplicable Challenge: target your Courtier at any location"
    )


def test_it_reaches_every_enemy_card_with_nothing_attached():
    """A Follower has nothing attached to it and a Holding stands outside the Rules of Location, so
    both are enemy cards without attachments beside the plain Personality."""
    session = _challenge_battle()
    _announce_challenge(session)

    session.submit(ATTACKER, DecisionResponse(("courtier",)))

    assert set(session.game.pending.candidates) == {"guard", "yari", "mine"}


def test_it_bows_the_named_card_and_costs_a_target_player_two_honor():
    session = _challenge_battle()
    _announce_challenge(session)
    session.submit(ATTACKER, DecisionResponse(("courtier",)))

    session.submit(ATTACKER, DecisionResponse(("guard",)))
    session.submit(ATTACKER, DecisionResponse(("P2",)))
    session.submit(ATTACKER, DecisionResponse(("Lose 2 Honor",)))

    game = session.game
    assert game.table.cards_by_id["guard"].bowed is True
    assert game.table.seats[DEFENDER].honor == -2
    assert game.table.cards_by_id["courtier"].bowed is False


def test_the_honor_may_be_sent_the_challengers_way():
    session = _challenge_battle()
    _announce_challenge(session)
    session.submit(ATTACKER, DecisionResponse(("courtier",)))
    session.submit(ATTACKER, DecisionResponse(("yari",)))

    session.submit(ATTACKER, DecisionResponse(("P1",)))
    session.submit(ATTACKER, DecisionResponse(("Gain 2 Honor",)))

    assert session.game.table.seats[ATTACKER].honor == 2


def test_it_is_withheld_when_no_enemy_card_is_left_to_bow():
    """None of the three targets is optional, and an already-bowed card is nothing to bow."""
    session = _challenge_battle()
    for card_id in ("guard", "yari", "mine"):
        session.game.table.cards_by_id[card_id].bow()

    assert PlayStrategy("challenge") not in session.legal_actions(ATTACKER)


DISHONOR_PROBE = "probe_open_dishonor_an_enemy"


DISHONOR_ABILITY = Ability(
    timings=(ActionTiming.OPEN,),
    label="Open: dishonor a target enemy Personality",
    cost=no_cost,
    targets=lambda game, node, source: [
        card.id for card in personalities_in_play(game) if card.owner is not source.owner
    ],
    effects=lambda game, node, source, target: [Dishonor(target.id, source.owner)],
)


def _blessed_sword():
    return attachment(
        "sword",
        printed_id="blessed_sword",
        attachment_type=AttachmentType.ITEM,
        force_modifier=1,
        gold_cost=2,
        keywords=("Weapon", "One-Handed", "Sword"),
    )


def test_equipping_the_sword_gains_an_honor():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("bearer"))
    put_in_play(state, holding("mine", gold_production=2))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, _blessed_sword()))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, Equip("sword"))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("bearer",)))

    assert session.game.table.seats[P1].honor == 1


def test_equipping_the_sword_to_a_dishonorable_bearer_rehonors_him_instead():
    # CR, Rehonoring 0.2: attaching to a dishonorable Personality substitutes his rehonoring for
    # the Honor gain.
    state = TableState.empty_two_seat()
    put_in_play(state, personality("bearer")).dishonor()
    put_in_play(state, holding("mine", gold_production=2))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, _blessed_sword()))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, Equip("sword"))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("bearer",)))

    assert not session.game.table.cards_by_id["bearer"].dishonorable
    assert session.game.table.seats[P1].honor == 0


def test_the_sword_is_destroyed_to_negate_its_bearers_dishonoring():
    with probe_ability(DISHONOR_PROBE, DISHONOR_ABILITY):
        state = TableState.empty_two_seat()
        put_in_play(state, personality("bearer"))
        attached(state, _blessed_sword(), "bearer")
        put_in_play(state, personality("courtier", owner=P2, printed_id=DISHONOR_PROBE))
        session = EngineSession.start(state, P2, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P2, ActivateAbility("courtier"))
        session.submit(P2, DecisionResponse(("bearer",)))
        assert session.game.round.kind is RoundKind.INTERRUPT
        assert session.game.round.priority is P1

        session.act(P1, PlayInterrupt("sword"))

        game = session.game
        assert game.table.cards_by_id["bearer"].dishonorable is False
        assert "sword" not in {card.id for card in game.table.battlefield.cards}
        assert game.pending is None


def test_the_sword_is_not_offered_against_another_personalitys_dishonoring():
    with probe_ability(DISHONOR_PROBE, DISHONOR_ABILITY):
        state = TableState.empty_two_seat()
        put_in_play(state, personality("bearer"))
        attached(state, _blessed_sword(), "bearer")
        put_in_play(state, personality("bystander"))
        put_in_play(state, personality("courtier", owner=P2, printed_id=DISHONOR_PROBE))
        session = EngineSession.start(state, P2, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P2, ActivateAbility("courtier"))

        session.submit(P2, DecisionResponse(("bystander",)))

        assert session.game.round.kind is not RoundKind.INTERRUPT
        assert session.game.table.cards_by_id["bystander"].dishonorable is True


def test_a_sword_attached_by_an_effect_gains_nothing():
    # "After you Equip this Item": an attachment an effect makes is not an Equip.
    game = two_seat_game()
    put_in_play(game, personality("bearer"))
    sword = register(game.table, _blessed_sword())

    resolve_effects(game, [AttachCard(sword.id, "bearer")])

    assert game.table.seats[P1].honor == 0


OKURA = ("okura", "okura_is_released", DEFENDER)


def _on_battlefield(session, card_id: str) -> bool:
    table = session.game.table
    return table.cards_by_id[card_id] in table.battlefield.cards


def test_okura_is_offered_against_a_fear_and_destroys_what_it_bows():
    session = _fear_announced({}, strategies=(OKURA,))
    assert session.game.round.kind is RoundKind.INTERRUPT
    assert session.legal_actions(DEFENDER) == [Pass(), PlayInterrupt("okura")]

    session.act(DEFENDER, PlayInterrupt("okura"))

    assert session.game.pending is None
    assert not _on_battlefield(session, "guard")
    discard = session.game.table.zones[ZoneKey(DEFENDER, ZoneRole.FATE_DISCARD)]
    assert [card.id for card in discard.cards] == ["okura"]


def test_okura_leaves_a_target_the_fear_does_not_reach_alone():
    session = _fear_announced({DEFENDER: 1}, strategies=(OKURA,))

    session.act(DEFENDER, PlayInterrupt("okura"))
    session.act(DEFENDER, PlayInterrupt("P2-courage0", "courage"))
    session.submit(DEFENDER, DecisionResponse(("-2 strength",)))

    assert _on_battlefield(session, "guard")
    assert not session.game.table.cards_by_id["guard"].bowed


def test_okura_is_not_offered_against_an_effect_it_does_not_answer():
    game = two_seat_game()
    _honor_card(game.table, "P2-honor0", DEFENDER)
    _strategy(game.table, "okura", "okura_is_released", DEFENDER)
    game.action_record.action = DeclareAttack()

    resolve_action_effects(game, [GainHonor(ATTACKER, 2)])

    assert game.round.kind is RoundKind.INTERRUPT
    assert legality.legal_actions(game, DEFENDER) == [
        Pass(),
        PlayInterrupt("P2-honor0", "honor"),
    ]


def test_okura_is_not_offered_when_its_gold_cost_is_out_of_reach():
    game = two_seat_game()
    target = put_in_play(game, personality("guard", owner=DEFENDER, force=2))
    _strategy(game.table, "okura", "okura_is_released", DEFENDER, gold_cost=1)
    game.action_record.action = DeclareAttack()

    resolve_action_effects(game, [Fear(2, target.id, ATTACKER)])

    assert game.round.kind is not RoundKind.INTERRUPT
    assert target.bowed


def test_the_okura_game_replays_to_the_same_board():
    session = _fear_announced({}, strategies=(OKURA,))
    session.act(DEFENDER, PlayInterrupt("okura"))

    rebuilt = replay(session.log)

    assert rebuilt.table.cards_by_id["guard"] not in rebuilt.table.battlefield.cards
    assert rebuilt.pending is None and not rebuilt.stack


def test_okura_destroys_what_every_fear_of_the_action_bows():
    okura = L5RCard.of(
        ActionPrint,
        id="okura",
        name="Okura is Released",
        printed_id="okura_is_released",
        side=Side.FATE,
        owner=DEFENDER,
    )
    cards = [
        personality("raider", owner=ATTACKER, printed_id="double_fear_probe", force=3),
        personality("guard", owner=DEFENDER, force=2),
        personality("second", owner=DEFENDER, force=2),
    ]
    fear_each = Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=attack_targeting(Fear),
        effects=lambda game, node, source, target: [Fear(2, target.id, source.owner)],
        hits_every_target=True,
    )
    with probe_ability("double_fear_probe", fear_each):
        session = combat_segment(cards, {"raider": 0}, {"guard": 0, "second": 0}, in_hand=[okura])
        session.act(ATTACKER, ActivateAbility("raider"))
        session.act(DEFENDER, PlayInterrupt("okura"))

    assert session.game.pending is None
    assert not _on_battlefield(session, "guard")
    assert not _on_battlefield(session, "second")


def test_okura_destroys_nothing_a_fear_did_not_bow():
    session = _fear_announced({}, strategies=(OKURA,))
    resolve_effects(session.game, [Bow("guard")])

    session.act(DEFENDER, PlayInterrupt("okura"))

    assert _on_battlefield(session, "guard")


def _recruit_the_bazaar(*, printed_keywords: tuple[str, ...]) -> EngineSession:
    """Recruit Famous Bazaar out of a Province, built with ``printed_keywords`` on its record."""
    state = TableState.empty_two_seat()
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [
        register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="refill",
                printed_id="refill",
                name="R",
                side=Side.DYNASTY,
                owner=P1,
            ),
        )
    ]
    put_in_play(
        state,
        L5RCard.of(
            HoldingPrint,
            id="SH",
            printed_id="SH",
            name="SH",
            side=Side.DYNASTY,
            owner=P1,
            gold_production=8,
        ),
    )
    bazaar = register(
        state,
        L5RCard.of(
            HoldingPrint,
            id="bazaar",
            name="Famous Bazaar",
            side=Side.DYNASTY,
            owner=P1,
            printed_id="famous_bazaar",
            keywords=printed_keywords,
            gold_cost=2,
        ),
    )
    bazaar.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(bazaar)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    session.act(P1, ActivateAbility("bazaar", RECRUIT))
    pay(session, P1)
    return session


def test_the_bazaar_refills_its_province_face_up():
    """Shattered Empire prints Renew on the keyword line, so the record carries it."""
    session = _recruit_the_bazaar(printed_keywords=("Market", "Renew"))

    refill = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)].cards[-1]
    assert refill.face_up


def test_it_refills_face_up_from_a_record_that_prints_no_keyword():
    """Every printing before Shattered Empire spells the rule out in the text box instead, and the
    card database keeps one keyword set per card rather than one per printing. Reading the keyword
    alone leaves the card inert on the record the older templating produces."""
    session = _recruit_the_bazaar(printed_keywords=("Market",))

    refill = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)].cards[-1]
    assert refill.face_up


def _sneak_attack_battle(*, holder: PlayerId = ATTACKER) -> EngineSession:
    """The Engage Segment of P1's attack, with Sneak Attack in ``holder``'s hand."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=ATTACKER, index=0)
    province_card(state, "def-prov0", seat=DEFENDER, index=0)
    province_card(state, "def-prov1", seat=DEFENDER, index=1)
    put_in_play(state, personality("raider", owner=ATTACKER, force=3))
    put_in_play(state, personality("scout", owner=ATTACKER, force=1))
    put_in_play(state, personality("guard", owner=DEFENDER, force=2))
    put_in_play(state, personality("watch", owner=DEFENDER, force=1))
    state.zones[ZoneKey(holder, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="sneak_attack",
                name="Sneak Attack",
                printed_id="sneak_attack",
                side=Side.FATE,
                owner=holder,
            ),
        )
    )
    session = EngineSession.start(state, ATTACKER, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(ATTACKER, DeclareAttack())
    session.submit(ATTACKER, DecisionResponse(("raider@0", "scout@1")))
    session.submit(DEFENDER, DecisionResponse(("guard@0", "watch@1")))
    session.submit(ATTACKER, DecisionResponse(("0",)))
    return session


def _close_the_engage_segment(session: EngineSession) -> None:
    """Pass out of the Engage Segment, whoever is holding the opportunity as it goes round."""
    for _ in range(4):
        if session.game.attack.battle_segment is not BattleSegment.ENGAGE:
            return
        session.act(session.game.round.priority, Pass())
    raise AssertionError("the Engage Segment would not close")


def _play_sneak_attack(session: EngineSession, holder: PlayerId) -> None:
    """Take the card from ``holder``'s hand. Both battle segments open on the Defender, so the
    Attacker is handed the opportunity before it can play anything."""
    if session.game.round.priority is not holder:
        session.act(session.game.round.priority, Pass())
    session.act(holder, PlayStrategy("sneak_attack"))


def test_the_combat_segment_opens_on_the_defender_without_it():
    """The baseline the card overturns: both segments start with the Defender (CR, Battle
    Sequence)."""
    session = _sneak_attack_battle()

    _close_the_engage_segment(session)

    assert session.game.attack.battle_segment is BattleSegment.COMBAT
    assert session.game.round.priority is DEFENDER


def test_it_hands_the_attacker_the_first_battle_action():
    session = _sneak_attack_battle()

    _play_sneak_attack(session, ATTACKER)
    _close_the_engage_segment(session)

    assert session.game.attack.battle_segment is BattleSegment.COMBAT
    assert session.game.round.priority is ATTACKER


def test_it_leaves_the_engage_segment_it_is_played_in_alone():
    """ "The first opportunity to take a Battle action" is the Combat Segment's, so the round the
    card is played in goes on handing the opportunity round as it was."""
    session = _sneak_attack_battle()

    _play_sneak_attack(session, ATTACKER)

    assert session.game.attack.battle_segment is BattleSegment.ENGAGE
    assert session.game.round.priority is DEFENDER


def test_the_defender_playing_it_still_names_the_attacker():
    """The card names the Attacker rather than its player, so a Defender holding it hands the
    opportunity to the other seat."""
    session = _sneak_attack_battle(holder=DEFENDER)

    _play_sneak_attack(session, DEFENDER)
    _close_the_engage_segment(session)

    assert session.game.round.priority is ATTACKER


def test_it_lasts_the_one_battle_it_was_played_in():
    """ "In this battle" holds for one battle only, so the next battle of the phase opens its Combat
    Segment on the Defender again, because a held effect is spent when it fires."""
    session = _sneak_attack_battle()
    _play_sneak_attack(session, ATTACKER)
    _close_the_engage_segment(session)
    while session.game.attack.battle_segment is BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())

    session.submit(ATTACKER, DecisionResponse(("1",)))
    _close_the_engage_segment(session)

    assert session.game.attack.battle_segment is BattleSegment.COMBAT
    assert session.game.round.priority is DEFENDER


# --- Touch of Death ---


def _touch_game(*, caster_chi=3, victims=((4, True),)):
    """P1's Touch of Death on a Shugenja, against ``victims`` of ``(chi, bowed)`` owned by P2.

    A victim bowed here stays bowed: the turn-start straighten reaches the active player's cards
    only, and P1 is active.
    """
    game = two_seat_game()
    put_in_play(game, personality("caster", force=2, chi=caster_chi))
    for index, (chi, bowed) in enumerate(victims):
        victim = put_in_play(
            game, personality(f"victim{index}", force=2, chi=chi, owner=PlayerId.P2)
        )
        if bowed:
            victim.bow()
    attached(game, attachment("spell", printed_id="touch_of_death"), "caster")
    return game


def test_touch_of_death_destroys_a_bowed_personality_with_lower_chi():
    game = _touch_game(caster_chi=4, victims=((3, True),))
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("spell"))
    session.submit(P1, DecisionResponse(("victim0",)))

    table = session.game.table
    assert table.cards_by_id["victim0"] not in table.battlefield.cards
    assert table.cards_by_id["caster"].bowed is True
    assert table.cards_by_id["spell"] not in table.battlefield.cards


def test_touch_of_death_does_not_target_a_personality_with_higher_chi():
    """
    "Equal or lower" is measured against the caster, so a hardier Personality is out of reach.
    """
    game = _touch_game(caster_chi=2)  # the victim's Chi 4 is above it
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("spell") not in session.legal_actions(P1)


def test_touch_of_death_targets_a_personality_with_equal_chi():
    """The boundary the card names. An off-by-one here would exclude every equal-Chi target."""
    game = _touch_game(caster_chi=3, victims=((3, True),))
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("spell") in session.legal_actions(P1)


def test_touch_of_death_does_not_target_an_unbowed_personality():
    # Chi 4 against a caster of 5, so only the standing puts him out of reach.
    game = _touch_game(caster_chi=5, victims=((4, False),))
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("spell") not in session.legal_actions(P1)


def test_touch_of_death_is_withheld_while_its_shugenja_is_bowed():
    """His bow is the cost, so an already-bowed Shugenja cannot pay it whatever the target's Chi."""
    game = _touch_game(caster_chi=5)
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.game.table.cards_by_id["caster"].bow()

    assert ActivateAbility("spell") not in session.legal_actions(P1)


def test_touch_of_death_replays_to_the_same_board():
    game = _touch_game(caster_chi=4, victims=((3, True),))
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P1, ActivateAbility("spell"))
    session.submit(P1, DecisionResponse(("victim0",)))

    assert replay(session.log).table == session.game.table


AMBUSHER = PlayerId.P1


def _ambush_session(*, attacker_force: int = 4, defender_force: int = 2) -> EngineSession:
    """P1 in its Action Phase holding Ambush, one Personality per seat to name, and a bystander
    the sealed battlefield must refuse."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=AMBUSHER, index=0)
    province_card(state, "def-prov0", seat=DEFENDER, index=0)
    put_in_play(state, personality("ronin", owner=AMBUSHER, force=attacker_force))
    put_in_play(state, personality("victim", owner=DEFENDER, force=defender_force))
    put_in_play(state, personality("bystander", owner=DEFENDER, force=1))
    card = register(
        state,
        L5RCard.of(
            ActionPrint,
            id="ambush-1",
            name="Ambush",
            printed_id="ambush",
            side=Side.FATE,
            owner=AMBUSHER,
            gold_cost=0,
        ),
    )
    state.zones[ZoneKey(AMBUSHER, ZoneRole.HAND)].add(card)
    return EngineSession.start(state, AMBUSHER, ruleset=ruleset.SHATTERED_EMPIRE)


def _play_ambush(session: EngineSession, *, theirs: str = "victim") -> None:
    session.act(AMBUSHER, PlayStrategy("ambush-1"))
    for pick in ("ronin", theirs):
        asked = session.game.pending
        assert isinstance(asked, ChooseAbilityTarget), f"expected targeting, got {asked!r}"
        session.submit(asked.seat, DecisionResponse((pick,)))


def _pass_out_the_battle(session: EngineSession) -> None:
    for _ in range(20):
        attack = session.game.attack
        if attack is None:
            return
        session.act(session.game.round.priority, Pass())
    raise AssertionError("the created battle never ended")


def test_ambush_is_offered_as_an_open_action_from_hand():
    session = _ambush_session()

    assert PlayStrategy("ambush-1") in session.legal_actions(AMBUSHER)


def test_ambush_offers_only_your_unbowed_personalities_to_attack():
    session = _ambush_session()
    session.game.table.cards_by_id["ronin"].bow()

    assert PlayStrategy("ambush-1") not in session.legal_actions(AMBUSHER)


def test_ambush_assigns_the_defender_even_bowed():
    session = _ambush_session()
    session.game.table.cards_by_id["victim"].bow()

    _play_ambush(session)

    victim = session.game.table.cards_by_id["victim"]
    assert victim.bowed
    assert location_of(session.game.table, victim).battlefield == 0


def test_ambush_fights_the_battle_after_the_action_resolves():
    session = _ambush_session()

    _play_ambush(session)

    discard = session.game.table.zones[ZoneKey(AMBUSHER, ZoneRole.FATE_DISCARD)]
    assert [card.id for card in discard.cards] == ["ambush-1"]
    attack = session.game.attack
    assert attack is not None and attack.kind is AttackKind.CREATED
    assert attack.battlefields[0].province is None
    assert attack.battle_segment is BattleSegment.ENGAGE
    assert session.game.round.kind is RoundKind.BATTLE_SEGMENT
    assert session.game.round.priority is DEFENDER
    assert session.game.phase is Phase.ACTION


def test_no_other_personality_can_move_to_the_battlefield():
    session = _ambush_session()
    _play_ambush(session)

    resolve_effects(session.game, [Move("bystander", Location.at_battlefield(0))])

    assert location_of(session.game.table, session.game.table.cards_by_id["bystander"]).is_home


def test_the_battle_resolves_and_the_attack_ceases_to_exist():
    session = _ambush_session()
    _play_ambush(session)

    _pass_out_the_battle(session)

    cards = session.game.table.cards_by_id
    assert all(card.id != "victim" for card in session.game.table.battlefield.cards)
    ronin = cards["ronin"]
    assert ronin.bowed
    assert location_of(session.game.table, ronin).is_home
    assert session.game.attack is None
    assert session.game.phase is Phase.ACTION


def test_the_honor_loss_lands_after_the_battle_ends_not_before():
    session = _ambush_session()
    before = session.game.table.seats[AMBUSHER].honor
    _play_ambush(session)
    assert session.game.table.seats[AMBUSHER].honor == before

    _pass_out_the_battle(session)

    # Winning destroyed one card (+2), then the printed loss (-5).
    assert session.game.table.seats[AMBUSHER].honor == before + 2 - 5


def test_haramaki_do_gives_its_personality_both_halves_of_what_it_says():
    """The +2F is printed on the card and needs no handler. The +1PH is text, and only the handler
    delivers it. A test asserting one half alone passes with the other half missing."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero", force=2, personal_honor=2))
    attached(game, attachment("armor", printed_id="haramaki_do", force_modifier=2), "hero")

    assert effective_force(game, hero) == 4
    assert effective_personal_honor(game, hero) == 3


def test_the_granted_honor_reaches_only_the_personality_wearing_the_armor():
    game = two_seat_game()
    hero = put_in_play(game, personality("hero", personal_honor=2))
    bystander = put_in_play(game, personality("bystander", personal_honor=2))
    attached(game, attachment("armor", printed_id="haramaki_do", force_modifier=2), "hero")

    assert effective_personal_honor(game, hero) == 3
    assert effective_personal_honor(game, bystander) == 2


def test_the_granted_honor_leaves_when_the_armor_does():
    game = two_seat_game()
    hero = put_in_play(game, personality("hero", force=2, personal_honor=2))
    armor = attached(game, attachment("armor", printed_id="haramaki_do", force_modifier=2), "hero")

    ops.detach(game.table, armor)

    assert effective_personal_honor(game, hero) == 2


def _hired_killer(state: TableState) -> L5RCard:
    """Hired Killer in the player's hand. It prints no Gold Cost: the cost is the amount paid."""
    card = register(
        state,
        L5RCard.of(
            ActionPrint,
            id="killer",
            name="Hired Killer",
            printed_id="hired_killer",
            side=Side.FATE,
            owner=PLAYER,
        ),
    )
    state.zones[ZoneKey(PLAYER, ZoneRole.HAND)].add(card)
    return card


def _table(*, gold: int = 10) -> TableState:
    """A board with enough Gold Production to cover the amount."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("mine", owner=PLAYER, gold_production=gold))
    return state


def _reply(asked, amount: int | None) -> DecisionResponse:
    """What a player would answer: the named amount when asked for one, nothing when the pool
    already covers a payment, and the first option otherwise.

    Answering a covered payment with a producer would bow it, which lowers what the seat can raise
    and so which amounts are offered. The walk declines rather than overpaying.
    """
    if isinstance(asked, ChooseAmount) and amount is not None:
        return DecisionResponse((str(amount),))
    if isinstance(asked, ChoosePayment) and asked.covers_cost(DecisionResponse()):
        return DecisionResponse()
    return DecisionResponse(asked.candidates[:1])


def _amount_asked(session: EngineSession) -> tuple[str, ...]:
    """Advance to the amount question and hand back the amounts on offer."""
    for _ in range(6):
        asked = session.game.pending
        if isinstance(asked, ChooseAmount):
            return asked.candidates
        assert asked is not None, "the amount was never asked"
        session.submit(asked.seat, _reply(asked, None))
    raise AssertionError("the amount was never asked")


def _answer_everything(session: EngineSession, *, amount: int | None = None) -> None:
    """Walk the action to its end, spending ``amount`` when asked."""
    for _ in range(12):
        asked = session.game.pending
        if asked is None:
            return
        session.submit(asked.seat, _reply(asked, amount))
    raise AssertionError("the action never resolved")


def test_it_destroys_the_personality_the_amount_reaches():
    """The card reaches a unit whose Gold Cost is the amount paid minus two."""
    state = _table()
    put_in_play(state, personality("cheap", owner=OPPONENT, gold_cost=1))
    put_in_play(state, personality("dear", owner=OPPONENT, gold_cost=6))
    card = _hired_killer(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(PLAYER, PlayStrategy(card.id))
    _answer_everything(session, amount=8)  # his unit costs 6

    assert "dear" not in _in_play(session)
    assert "cheap" in _in_play(session)  # the amount did not reach him


def test_the_price_counts_the_whole_unit_not_just_the_personality():
    """A unit's Gold Cost is the Personality's and everything attached to him (CR, Unit), so a
    Follower raises the amount that reaches him."""
    state = _table()
    put_in_play(state, personality("guarded", owner=OPPONENT, gold_cost=2))
    card = _hired_killer(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)
    attached(
        session.game,
        attachment("banner", attachment_type=AttachmentType.FOLLOWER, gold_cost=3, owner=OPPONENT),
        "guarded",
    )

    session.act(PLAYER, PlayStrategy(card.id))
    _answer_everything(session, amount=7)  # 2 for him, 3 for the Follower, 2 over

    assert "guarded" not in _in_play(session)


def test_the_player_loses_three_honor():
    state = _table()
    put_in_play(state, personality("mark", owner=OPPONENT, gold_cost=1))
    card = _hired_killer(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)
    before = session.game.table.seats[PLAYER].honor

    session.act(PLAYER, PlayStrategy(card.id))
    _answer_everything(session, amount=3)  # his unit costs 1

    assert session.game.table.seats[PLAYER].honor == before - 3


def test_the_amounts_offered_run_up_to_what_the_seat_can_raise():
    """The seat names any amount it could pay, not only the ones that reach a target, so the range
    is bounded by its Gold and by nothing else."""
    state = _table(gold=2)
    put_in_play(state, personality("cheap", owner=OPPONENT, gold_cost=0))
    put_in_play(state, personality("dear", owner=OPPONENT, gold_cost=9))
    card = _hired_killer(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(PLAYER, PlayStrategy(card.id))

    assert _amount_asked(session) == ("0", "1", "2")


def test_an_amount_that_reaches_no_target_spends_the_gold_and_stops():
    """Naming the amount means naming one that reaches nobody is possible. An effect that requires
    a target and cannot find one stops the effects after it (CR, Action Sequence step E), so neither
    the destruction nor the Honor loss happens."""
    state = _table()
    put_in_play(state, personality("mark", owner=OPPONENT, gold_cost=1))
    card = _hired_killer(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)
    before = session.game.table.seats[PLAYER].honor

    session.act(PLAYER, PlayStrategy(card.id))
    _answer_everything(session, amount=9)  # no unit costs seven

    assert "mark" in _in_play(session)
    assert session.game.table.seats[PLAYER].honor == before
    assert session.game.gold[PLAYER] == 1  # 10 produced, 9 spent


def test_it_is_not_offered_when_there_is_nobody_to_kill():
    """No Personality in play means no amount reaches a target, and a cost with no amount to choose
    is not payable, so the card is never offered."""
    state = _table()
    card = _hired_killer(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)

    assert PlayStrategy(card.id) not in session.legal_actions(PLAYER)


def test_it_goes_to_the_discard_once_it_has_resolved():
    state = _table()
    put_in_play(state, personality("mark", owner=OPPONENT, gold_cost=1))
    card = _hired_killer(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(PLAYER, PlayStrategy(card.id))
    _answer_everything(session, amount=3)  # his unit costs 1

    discard = session.game.table.zones[ZoneKey(PLAYER, ZoneRole.FATE_DISCARD)]
    assert [held.id for held in discard.cards] == [card.id]


def test_the_player_may_pay_to_destroy_his_own_personality():
    """The card says "a target Personality" without a side, so the seat's own units are reachable,
    at the same price and the same Honor loss."""
    state = _table()
    put_in_play(state, personality("own", owner=PLAYER, gold_cost=1))
    card = _hired_killer(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(PLAYER, PlayStrategy(card.id))
    _answer_everything(session, amount=3)  # his unit costs 1

    assert "own" not in _in_play(session)


def test_a_negation_of_strategies_stops_the_killing_and_the_honor_loss():
    """The destruction and the Honor loss are the action's effects, not its cost, so a negation of
    the effects of Strategy actions reaches both (CR, Effects)."""
    state = _table()
    put_in_play(state, personality("dear", owner=OPPONENT, gold_cost=6))
    card = _hired_killer(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)
    session.game.ongoing.append(Negation("ring", END_OF_TURN, source_kind=ActionPrint))
    before = session.game.table.seats[PLAYER].honor

    session.act(PLAYER, PlayStrategy(card.id))
    _answer_everything(session, amount=8)

    assert "dear" in _in_play(session)
    assert session.game.table.seats[PLAYER].honor == before


def test_the_personality_chosen_is_the_actions_target():
    state = _table()
    put_in_play(state, personality("dear", owner=OPPONENT, gold_cost=6))
    card = _hired_killer(state)
    session = EngineSession.start(state, PLAYER, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(PLAYER, PlayStrategy(card.id))
    _answer_everything(session, amount=8)

    assert action_targets(answered_action(session.game)) == ("dear",)
    assert declared_amount(answered_action(session.game)) == 8


ANCIENT_CASTLE = "the_ancient_castle_of_the_lion"


# --- Fields of Slaughter ---


def _fields_of_slaughter(card_id: str = "fields") -> L5RCard:
    return L5RCard.of(
        ActionPrint,
        id=card_id,
        name="Fields of Slaughter",
        printed_id="fields_of_slaughter",
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
    )


def _fields_of_slaughter_game() -> GameState:
    """Fields of Slaughter in play for P1 at battlefield 0."""
    game = two_seat_game()
    fields = put_in_play(game, _fields_of_slaughter())
    ops.set_location(game.table, fields, Location.at_battlefield(0))
    return game


@pytest.mark.parametrize(
    ("owner", "location", "gained"),
    [
        (P2, Location.at_battlefield(0), 2),
        (P1, Location.at_battlefield(0), 0),
        (P2, Location.home(P2), 0),
        (P2, Location.at_battlefield(1), 0),
    ],
    ids=["enemy-here", "own-here", "enemy-at-home", "enemy-elsewhere"],
)
def test_fields_of_slaughter_gains_2_honor_only_for_an_enemy_card_destroyed_there(
    owner, location, gained
):
    game = _fields_of_slaughter_game()
    doomed = put_in_play(game, personality("doomed", owner=owner))
    ops.set_location(game.table, doomed, location)

    resolve_effects(game, [Destroy("doomed", P1)])

    assert game.table.seats[P1].honor == gained


def test_fields_of_slaughter_counts_a_created_card_that_leaves_the_table():
    game = _fields_of_slaughter_game()
    token = put_in_play(game, replace(personality("ashigaru", owner=P2), is_token=True))
    ops.set_location(game.table, token, Location.at_battlefield(0))

    resolve_effects(game, [Destroy("ashigaru", P1)])

    assert "ashigaru" not in game.table.cards_by_id
    assert game.table.seats[P1].honor == 2


def test_fields_of_slaughter_enters_play_in_the_engage_segment():
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=P2, index=0)
    province_card(state, "def-prov1", seat=P2, index=1)
    province_card(state, "atk-prov0", seat=P1, index=0)
    put_in_play(state, personality("a", owner=P1))
    put_in_play(state, personality("d", owner=P2))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, _fields_of_slaughter()))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("a@0",)))
    session.submit(P2, DecisionResponse(("d@0",)))
    session.submit(P1, DecisionResponse(("0",)))
    session.act(P2, Pass())

    session.act(P1, PlayStrategy("fields"))

    game = session.game
    assert game.attack.battle_segment is BattleSegment.ENGAGE
    assert location_of(game.table, game.table.cards_by_id["fields"]).battlefield == 0


# --- Imperial Treasurer's Outpost ---


def _treasurers_outpost(*, p2_provinces: int) -> EngineSession:
    """P1 holds the Outpost and no Province, beside P2's ``p2_provinces``."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("outpost", printed_id="imperial_treasurers_outpost"))
    for index in range(p2_provinces):
        province_card(state, f"def-prov{index}", seat=P2, index=index)
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("drawn", P1))]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_imperial_treasurers_outpost_draws_a_card_with_compassion():
    session = _treasurers_outpost(p2_provinces=1)

    session.act(P1, ActivateAbility("outpost"))

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert [card.id for card in hand] == ["drawn"]


def test_imperial_treasurers_outpost_draws_nothing_without_compassion():
    session = _treasurers_outpost(p2_provinces=0)

    session.act(P1, ActivateAbility("outpost"))

    assert session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards == []


# --- Kitsu Hayako ---


def _hayako_game(*, gold_production=12):
    """Hayako face-up in a Province, under a Stronghold making ``gold_production``."""
    state = TableState.empty_two_seat()
    token_template(
        state,
        LION_ANCESTOR,
        name="Lion Ancestor",
        card_type="Personality",
        keywords=("Ancestor", "Lion Clan", "Samurai", "Spirit"),
        force=2,
        chi=2,
    )
    put_in_play(state, stronghold(P1, gold_production=gold_production))
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, holding("refill", owner=P1))]
    hayako = register(
        state, personality("hayako", printed_id="kitsu_hayako", force=2, chi=3, gold_cost=4)
    )
    hayako.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(hayako)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    return session


def _ancestors(session):
    return [card for card in session.game.table.battlefield.cards if card.is_token]


def test_the_offer_names_the_two_prices_and_nothing_between():
    """ "Invest :g2: or :g6:" is a pair of prices, not a span: three, four and five buy nothing."""
    session = _hayako_game()

    session.act(P1, ActivateAbility("hayako", RECRUIT_WITH_INVEST))

    assert isinstance(session.game.pending, ChooseAmount)
    assert session.game.pending.candidates == ("2", "6")


def test_two_gold_raises_one_ancestor():
    session = _hayako_game()

    session.act(P1, ActivateAbility("hayako", RECRUIT_WITH_INVEST))
    session.submit(P1, DecisionResponse(("2",)))
    payment = session.game.pending
    pay(session, P1)

    assert payment.amount == 6  # his four Gold Cost and the two Invested
    assert [card.name for card in _ancestors(session)] == ["Lion Ancestor"]


def test_six_gold_raises_two_of_them():
    session = _hayako_game()

    session.act(P1, ActivateAbility("hayako", RECRUIT_WITH_INVEST))
    session.submit(P1, DecisionResponse(("6",)))
    payment = session.game.pending
    pay(session, P1)

    assert payment.amount == 10  # his four Gold Cost and the six Invested
    ancestors = _ancestors(session)
    assert [card.name for card in ancestors] == ["Lion Ancestor", "Lion Ancestor"]
    assert len({card.id for card in ancestors}) == 2  # two Ancestors, not one counted twice


@pytest.fixture
def _discounted_hayako():
    """Two Gold off his Invest, so his two prices become :g0: and :g4:."""

    @invest_discount("kitsu_hayako")
    def _two_less(card, me, opponents):
        return 2

    yield
    INVEST_DISCOUNTS.pop("kitsu_hayako", None)


def test_a_discount_moves_both_prices_and_takes_the_second_ancestor_with_it(_discounted_hayako):
    """The second Ancestor goes with whichever price is higher, not with the printed six: paying the
    top price buys what the top price buys, even after a discount."""
    session = _hayako_game()
    hayako = session.game.table.cards_by_id["hayako"]
    assert invest_amounts(session.game, hayako) == (0, 4)

    session.act(P1, ActivateAbility("hayako", RECRUIT_WITH_INVEST))
    session.submit(P1, DecisionResponse(("4",)))
    pay(session, P1)

    assert [card.name for card in _ancestors(session)] == ["Lion Ancestor", "Lion Ancestor"]


def test_a_discount_still_leaves_the_cheaper_price_buying_one(_discounted_hayako):
    session = _hayako_game()

    session.act(P1, ActivateAbility("hayako", RECRUIT_WITH_INVEST))
    session.submit(P1, DecisionResponse(("0",)))
    pay(session, P1)

    assert [card.name for card in _ancestors(session)] == ["Lion Ancestor"]


def test_the_higher_price_is_not_offered_out_of_reach():
    """With only the cheaper price payable there is nothing to choose, so nothing is asked."""
    session = _hayako_game(gold_production=6)  # four for Hayako leaves two, not six

    session.act(P1, ActivateAbility("hayako", RECRUIT_WITH_INVEST))

    assert session.game.pending.amount == 6  # straight to paying his cost plus the two


def test_hayako_is_not_offered_an_invest_he_cannot_pay_for():
    session = _hayako_game(gold_production=5)  # four for Hayako leaves one

    assert ActivateAbility("hayako", RECRUIT_WITH_INVEST) not in session.legal_actions(P1)
    assert ActivateAbility("hayako", RECRUIT) in session.legal_actions(P1)


def test_kitsu_hayako_replays_to_the_same_board():
    session = _hayako_game()
    session.act(P1, ActivateAbility("hayako", RECRUIT_WITH_INVEST))
    session.submit(P1, DecisionResponse(("6",)))
    pay(session, P1)

    assert replay(session.log).table == session.game.table


# --- Spearmen of the Akasha ---


def _spearmen_game(*, bearer_keywords=("Naga",)):
    state = dealt_table(hand=sequence.MAX_HAND_SIZE - 1)
    _naga_follower(state)
    if bearer_keywords is not None:
        put_in_play(state, personality("shahai", force=2, chi=2, keywords=bearer_keywords))
    _hand_the_spearmen(state, "spearmen")
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _naga_follower(state):
    token_template(
        state,
        NAGA_FOLLOWER,
        name="Naga",
        card_type="Follower",
        keywords=("Naga", "Nonhuman"),
        force=1,
    )


def _hand_the_spearmen(state, card_id):
    spearmen = attachment(
        card_id,
        printed_id="spearmen_of_the_akasha",
        attachment_type=AttachmentType.FOLLOWER,
        force=2,
        keywords=("Naga", "Nonhuman", "Kharmic"),
    )
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, spearmen))


def _trim_the_spearmen(session, card_ids=("spearmen",)):
    end_turn(session)
    assert isinstance(session.game.pending, ChooseDiscard)
    session.submit(P1, DecisionResponse(card_ids))


def test_trimming_the_hand_offers_the_spearmen_a_naga_to_join():
    """The end-of-turn trim is a discard from hand, which the card names."""
    session = _spearmen_game()

    _trim_the_spearmen(session)

    assert isinstance(session.game.pending, ChooseCards)
    assert session.game.pending.candidates == ("shahai",)
    assert session.game.active is P1, "the turn waits for the answer"


def test_a_discard_from_the_deck_offers_the_spearmen_a_naga_to_join():
    game = _spearmen_game().game
    ops.move_card(game.table, game.table.cards_by_id["spearmen"], DeckKey(P1, Side.FATE))

    resolve_effects(game, [Discard("spearmen", P1)])

    assert isinstance(game.pending, ChooseCards)
    assert game.pending.candidates == ("shahai",)


def test_banishing_the_spearmen_equips_the_naga_follower():
    session = _spearmen_game()
    _trim_the_spearmen(session)

    session.submit(P1, DecisionResponse(("shahai",)))

    game = session.game
    follower = attachments_of(game, game.table.cards_by_id["shahai"])[0]
    assert follower.name == "Naga"
    banished = game.table.zones[ZoneKey(P1, ZoneRole.FATE_BANISH)]
    assert [card.id for card in banished.cards] == ["spearmen"]
    assert game.active is PlayerId.P2, "the turn passes once the offer is answered"


def test_two_spearmen_discarded_together_are_each_offered_a_naga():
    """Discarded at one instant, so both offers survive."""
    state = dealt_table(hand=sequence.MAX_HAND_SIZE - 1)
    _naga_follower(state)
    for bearer in ("shahai", "shahai2"):
        put_in_play(state, personality(bearer, force=2, chi=2, keywords=("Naga",)))
    _hand_the_spearmen(state, "spearmen")
    _hand_the_spearmen(state, "spearmen2")
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    _trim_the_spearmen(session, ("spearmen", "spearmen2"))
    assert isinstance(session.game.pending, ChooseNextTrigger)
    session.submit(P1, DecisionResponse(("spearmen",)))
    session.submit(P1, DecisionResponse(("shahai",)))
    session.submit(P1, DecisionResponse(("spearmen2",)))
    session.submit(P1, DecisionResponse(("shahai2",)))

    game = session.game
    for bearer in ("shahai", "shahai2"):
        carried = attachments_of(game, game.table.cards_by_id[bearer])
        assert [follower.name for follower in carried] == ["Naga"]
    banished = game.table.zones[ZoneKey(P1, ZoneRole.FATE_BANISH)]
    assert sorted(card.id for card in banished.cards) == ["spearmen", "spearmen2"]


def test_declining_leaves_the_spearmen_lying_in_the_discard():
    session = _spearmen_game()
    _trim_the_spearmen(session)

    session.submit(P1, DecisionResponse(()))

    game = session.game
    assert attachments_of(game, game.table.cards_by_id["shahai"]) == ()
    discard = game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)]
    assert [card.id for card in discard.cards] == ["spearmen"]


def test_only_a_naga_personality_is_offered():
    session = _spearmen_game()
    put_in_play(session.game, personality("bushi", force=3, chi=2, keywords=("Samurai",)))

    _trim_the_spearmen(session)

    assert session.game.pending.candidates == ("shahai",)


def test_nothing_is_offered_with_nobody_to_carry_the_follower():
    session = _spearmen_game(bearer_keywords=None)

    _trim_the_spearmen(session)

    assert session.game.pending is None
    assert session.game.active is PlayerId.P2  # the turn passed with nothing to ask


def test_a_discard_from_play_raises_nothing():
    """ "From your hand or deck": a discard off the board is not one."""
    game = _spearmen_game().game

    fire(game, CardDiscarded("spearmen", Side.FATE, P1, CardLocation.BATTLEFIELD))

    assert game.pending is None


# --- Utaku Gorou, Stablemaster ---


def _gorou_game():
    """Gorou in play with a Samurai to mount and a Courtier who does not qualify."""
    game = two_seat_game()
    token_template(
        game, CAVALRY_FOLLOWER, name="Cavalry", card_type="Follower", keywords=("Cavalry",), force=1
    )
    put_in_play(
        game,
        personality(
            "gorou", printed_id="utaku_gorou_stablemaster", force=2, chi=2, keywords=("Samurai",)
        ),
    )
    put_in_play(game, personality("bushi", force=3, chi=2, keywords=("Samurai",)))
    put_in_play(game, personality("courtier", force=1, chi=3, keywords=("Courtier",)))
    return EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_utaku_gorou_bows_to_mount_a_samurai():
    session = _gorou_game()

    session.act(P1, ActivateAbility("gorou"))
    session.submit(P1, DecisionResponse(("bushi",)))

    game = session.game
    bushi = game.table.cards_by_id["bushi"]
    horse = attachments_of(game, bushi)[0]
    assert horse.name == "Cavalry"
    assert set(horse.keywords) == {"Cavalry"}
    assert game.table.cards_by_id["gorou"].bowed is True  # the cost
    assert unit_force(game, bushi) == 4  # his 3, plus the Follower's own 1
    # One Follower, to the Samurai chosen. Gorou is a legal target himself and gets nothing.
    assert attachments_of(game, game.table.cards_by_id["gorou"]) == ()


def test_utaku_gorou_offers_only_samurai():
    """ "Your target Samurai Personality," but the Courtier is no horseman, and Gorou himself is."""
    session = _gorou_game()

    session.act(P1, ActivateAbility("gorou"))

    assert set(session.game.pending.candidates) == {"gorou", "bushi"}


def test_utaku_gorou_is_withheld_while_bowed():
    session = _gorou_game()
    session.game.table.cards_by_id["gorou"].bow()

    assert ActivateAbility("gorou") not in session.legal_actions(P1)


def test_utaku_gorou_replays_to_the_same_board():
    session = _gorou_game()
    session.act(P1, ActivateAbility("gorou"))
    session.submit(P1, DecisionResponse(("bushi",)))

    assert replay(session.log).table == session.game.table


# --- Doji Aoi, Soul of Doji Chitose ---


def _aoi_after_a_lobby() -> EngineSession:
    """P1 has just Lobbied, bowing a Courtier, with Doji Aoi at home. Lobby is Political under the
    datasheet, so the Response Step that follows is one Aoi may answer."""
    state = TableState.empty_two_seat()
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    state.seats[P1].honor = 10
    put_in_play(state, personality("aoi", printed_id="doji_aoi_soul_of_doji_chitose"))
    put_in_play(state, personality("courtier", personal_honor=2))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    lobby = rulebook_proxy(session.game, P1, ONYX_LOBBY_PROXY_ID)
    session.act(P1, ActivateAbility(lobby.id, LOBBY))
    session.submit(P1, DecisionResponse(("courtier",)))
    return session


def test_doji_aoi_answers_a_political_action_by_straightening_the_personality_she_calls():
    session = _aoi_after_a_lobby()
    assert session.game.table.cards_by_id["courtier"].bowed is True

    session.act(P1, ActivateAbility("aoi"))
    session.submit(P1, DecisionResponse(("courtier",)))

    game = session.game
    courtier = game.table.cards_by_id["courtier"]
    assert courtier.bowed is False
    assert location_of(game.table, courtier) == location_of(
        game.table, game.table.cards_by_id["aoi"]
    )


def test_doji_aoi_offers_her_other_personalities_and_not_herself():
    session = _aoi_after_a_lobby()

    session.act(P1, ActivateAbility("aoi"))

    assert session.game.pending.candidates == ("courtier",)


def test_doji_aoi_is_not_offered_after_an_action_that_is_not_political():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("aoi", printed_id="doji_aoi_soul_of_doji_chitose"))
    put_in_play(state, personality("courtier"))
    put_in_play(state, holding("traders", printed_id="moto_traders"))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("traders"))

    assert ActivateAbility("aoi") not in session.legal_actions(P1)


# --- The Palatial Estate of the Crane ---


def _estate_holding_the_favor() -> EngineSession:
    """P1's Stronghold is the Palatial Estate, P1 holds the Favor and a Fate card to spend."""
    state = TableState.empty_two_seat()
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    put_in_play(
        state,
        L5RCard.of(
            StrongholdPrint,
            id="estate",
            name="The Palatial Estate of the Crane",
            printed_id="the_palatial_estate_of_the_crane",
            side=Side.DYNASTY,
            owner=P1,
        ),
    )
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                FatePrint, id="fate", printed_id="fate", name="Fate", side=Side.FATE, owner=P1
            ),
        )
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    TakeFavor(P1).perform(session.game)
    return session


def test_the_estate_takes_the_favor_back_after_its_controller_pays_it():
    session = _estate_holding_the_favor()

    session.act(P1, datasheet_favor_ability("discard_to_draw"))
    session.submit(P1, DecisionResponse(("fate",)))
    assert session.game.favor_holder is None
    session.act(P1, ActivateAbility("estate"))

    assert session.game.favor_holder is P1


# --- The Dark Capital of the Spider ---


DARK_CAPITAL = "the_dark_capital_of_the_spider"


def _ancient_castle_in_combat(
    *, attacker: PlayerId = P1, flipped: bool = False, defender_honor: int = 1
) -> EngineSession:
    """The Combat Segment of ``attacker``'s attack: P1's "matsu" (Lion, 3 PH) and "crane" against
    P2's "guard", with the Ancient Castle as P1's Stronghold and the non-acting seat passed."""
    cards = [
        flip_stronghold(ANCIENT_CASTLE, card_id="castle", flipped=flipped),
        personality("matsu", force=2, personal_honor=3, clans=("Lion",)),
        personality("crane", force=2, personal_honor=3, clans=("Crane",)),
        personality("guard", owner=P2, force=2, personal_honor=defender_honor),
    ]
    p1_army, p2_army = {"matsu": 0, "crane": 0}, {"guard": 0}
    if attacker is P1:
        return combat_segment(cards, p1_army, p2_army)
    return combat_segment(cards, p2_army, p1_army, attacker=P2)


def test_the_castle_sends_a_defender_home_and_straightens_itself_for_honor():
    session = _ancient_castle_in_combat()

    session.act(P1, ActivateAbility("castle"))
    session.submit(P1, DecisionResponse(("guard",)))
    game = session.game
    assert game.table.cards_by_id["castle"].bowed
    assert isinstance(game.pending, ChooseCards)
    assert set(game.pending.candidates) == {"matsu", "crane"}
    session.submit(P1, DecisionResponse(("matsu",)))

    assert location_of(game.table, game.table.cards_by_id["guard"]).is_home
    assert not game.table.cards_by_id["castle"].bowed
    assert game.table.seats[P1].honor == 1


def test_the_castle_stays_bowed_when_the_second_target_is_declined():
    session = _ancient_castle_in_combat()
    session.act(P1, ActivateAbility("castle"))
    session.submit(P1, DecisionResponse(("guard",)))

    session.submit(P1, DecisionResponse(()))

    game = session.game
    assert game.pending is None
    assert game.table.cards_by_id["castle"].bowed
    assert game.table.seats[P1].honor == 0


def test_the_castle_offers_no_second_target_without_a_higher_personal_honor():
    session = _ancient_castle_in_combat(defender_honor=3)

    session.act(P1, ActivateAbility("castle"))
    session.submit(P1, DecisionResponse(("guard",)))

    game = session.game
    assert game.pending is None
    assert location_of(game.table, game.table.cards_by_id["guard"]).is_home


def test_the_castle_reaches_only_defending_personalities():
    session = _ancient_castle_in_combat(attacker=P2)

    assert ActivateAbility("castle") not in session.legal_actions(P1)


def test_the_castle_back_adds_a_force_to_attacking_lion_personalities():
    session = _ancient_castle_in_combat(flipped=True)
    game = session.game
    lion_at_home = put_in_play(game, personality("lion_at_home", force=2, clans=("Lion",)))

    assert effective_force(game, game.table.cards_by_id["matsu"]) == 3
    assert effective_force(game, game.table.cards_by_id["crane"]) == 2
    assert effective_force(game, lion_at_home) == 2


def test_the_castle_back_counts_a_lion_at_another_battlefield_as_attacking():
    cards = [
        flip_stronghold(ANCIENT_CASTLE, card_id="castle", flipped=True),
        personality("matsu", force=2, clans=("Lion",)),
        personality("akodo", force=2, clans=("Lion",)),
        personality("guard", owner=P2, force=2),
    ]
    game = combat_segment(cards, {"matsu": 0, "akodo": 1}, {"guard": 0}).game

    assert game.attack.current == 0
    assert effective_force(game, game.table.cards_by_id["akodo"]) == 3


def test_the_castle_back_grants_nothing_while_defending():
    session = _ancient_castle_in_combat(attacker=P2, flipped=True)
    game = session.game

    assert effective_force(game, game.table.cards_by_id["matsu"]) == 2


def test_the_castle_back_gains_the_honor_without_a_second_target():
    session = _ancient_castle_in_combat(flipped=True)

    session.act(P1, ActivateAbility("castle"))
    session.submit(P1, DecisionResponse(("guard",)))

    game = session.game
    assert game.pending is None
    assert location_of(game.table, game.table.cards_by_id["guard"]).is_home
    assert game.table.cards_by_id["castle"].bowed
    assert game.table.seats[P1].honor == 1


def _dark_capital_in_combat(*, flipped: bool = False) -> EngineSession:
    """P1's raider (3F) faces P2's guard (2F) in the Combat Segment, with the Dark Capital as P1's
    Stronghold."""
    cards = [
        flip_stronghold(
            DARK_CAPITAL, card_id="capital", flipped=flipped, gold_production=4, clan="Spider"
        ),
        personality("raider", owner=P1, force=3),
        personality("guard", owner=P2, force=2),
    ]
    return combat_segment(cards, {"raider": 0}, {"guard": 0})


@pytest.mark.parametrize(
    ("flipped", "loss", "change"),
    [(False, 3, -2), (True, 3, -1), (False, 1, 0)],
    ids=["front", "back", "reduced_to_nothing"],
)
def test_the_capital_reduces_the_honor_its_controllers_own_cards_cost(flipped, loss, change):
    game = two_seat_game()
    put_in_play(game, flip_stronghold(DARK_CAPITAL, card_id="capital", flipped=flipped))
    source = put_in_play(game, personality("source"))
    before = game.table.seats[P1].honor

    resolve_effects(game, [GainHonor(P1, -loss, source_id=source.id)])

    assert game.table.seats[P1].honor == before + change


def test_the_capital_gives_its_own_personality_shadowlands_and_fear_equal_to_his_force():
    session = _dark_capital_in_combat()

    session.act(P1, ActivateAbility("capital"))
    session.submit(P1, DecisionResponse(("raider",)))
    choice = session.game.pending
    assert isinstance(choice, ChooseAbilityTarget) and choice.candidates == ("guard",)
    session.submit(P1, DecisionResponse(("guard",)))

    game = session.game
    assert game.pending is None
    assert has_keyword(game, game.table.cards_by_id["raider"], keywords.SHADOWLANDS)
    assert game.table.cards_by_id["guard"].bowed  # Fear 3 reaches the 2F guard
    assert not game.table.cards_by_id["capital"].bowed  # Tireless
    assert game.round.priority is P2


def test_the_capital_gives_an_enemy_shadowlands_and_keeps_the_opportunity_to_act():
    session = _dark_capital_in_combat()

    session.act(P1, ActivateAbility("capital"))
    session.submit(P1, DecisionResponse(("guard",)))

    game = session.game
    assert game.pending is None
    assert has_keyword(game, game.table.cards_by_id["guard"], keywords.SHADOWLANDS)
    assert not game.table.cards_by_id["guard"].bowed
    assert game.round.priority is P1 and game.round.passes == 0
    assert game.additional_grant is None


def test_a_pass_at_the_additional_opportunity_starts_the_count_that_closes_the_round():
    session = _dark_capital_in_combat()
    session.act(P1, ActivateAbility("capital"))
    session.submit(P1, DecisionResponse(("guard",)))

    session.act(P1, Pass())

    assert session.game.round.priority is P2 and session.game.round.passes == 1


def test_the_capital_back_fears_as_the_front_does_in_a_battle():
    session = _dark_capital_in_combat(flipped=True)

    session.act(P1, ActivateAbility("capital"))
    session.submit(P1, DecisionResponse(("raider",)))
    session.submit(P1, DecisionResponse(("guard",)))

    game = session.game
    assert game.table.cards_by_id["guard"].bowed
    assert game.round.priority is P2


def test_the_capital_back_takes_an_additional_action_on_its_own_personality_as_an_open():
    game = two_seat_game()
    put_in_play(game, flip_stronghold(DARK_CAPITAL, card_id="capital", flipped=True))
    put_in_play(game, personality("raider", force=3))
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("capital"))
    session.submit(P1, DecisionResponse(("raider",)))

    game = session.game
    assert game.pending is None
    assert has_keyword(game, game.table.cards_by_id["raider"], keywords.SHADOWLANDS)
    assert game.round.priority is P1 and game.round.passes == 0


def test_the_capital_front_offers_no_open():
    game = two_seat_game()
    put_in_play(game, flip_stronghold(DARK_CAPITAL, card_id="capital"))
    put_in_play(game, personality("raider", force=3))
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("capital") not in session.legal_actions(P1)


def test_the_capital_replays_to_the_same_board():
    session = _dark_capital_in_combat()
    session.act(P1, ActivateAbility("capital"))
    session.submit(P1, DecisionResponse(("raider",)))
    session.submit(P1, DecisionResponse(("guard",)))

    assert replay(session.log) == session.game


@pytest.mark.parametrize(("guard_at", "offered"), [(0, True), (1, False)], ids=["fear", "no_fear"])
def test_the_capital_targets_your_own_personality_only_with_something_to_fear(guard_at, offered):
    cards = [
        flip_stronghold(DARK_CAPITAL, card_id="capital", gold_production=4, clan="Spider"),
        personality("raider", owner=P1, force=3),
        personality("guard", owner=P2, force=2),
    ]
    session = combat_segment(cards, {"raider": 0}, {"guard": guard_at})

    assert (ActivateAbility("capital") in session.legal_actions(P1)) is offered


def test_the_capitals_fear_is_answerable_at_the_interrupt_step():
    session = _dark_capital_in_combat()
    game = session.game
    okura = L5RCard.of(
        ActionPrint,
        id="okura",
        name="Okura is Released",
        printed_id="okura_is_released",
        side=Side.FATE,
        owner=P1,
    )
    game.table.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(game.table, okura))

    session.act(P1, ActivateAbility("capital"))
    session.submit(P1, DecisionResponse(("raider",)))
    session.submit(P1, DecisionResponse(("guard",)))

    assert PlayInterrupt("okura") in session.legal_actions(P1)


def test_the_capitals_shadowlands_stands_when_an_interrupt_takes_its_fear_target_away():
    send_home = Interrupt(
        answers=Fear,
        interrupt=lambda game, source, fear: Interruption(
            fear, effects=(Move(fear.target_id, Location.home(P2)),)
        ),
    )
    session = _dark_capital_in_combat()
    game = session.game
    probe = L5RCard.of(
        ActionPrint, id="probe", name="probe", printed_id="fear_probe", side=Side.FATE, owner=P2
    )
    game.table.zones[ZoneKey(P2, ZoneRole.HAND)].add(register(game.table, probe))

    with probe_interrupt("fear_probe", send_home):
        session.act(P1, ActivateAbility("capital"))
        session.submit(P1, DecisionResponse(("raider",)))
        session.submit(P1, DecisionResponse(("guard",)))
        session.act(P2, PlayInterrupt("probe"))
        while game.round.kind is RoundKind.INTERRUPT:
            session.act(game.round.priority, Pass())

    # The guard is no longer at the battle, so the Fear stops, but the raider is still a legal
    # target and keeps the Shadowlands given before it (CR, Action Sequence step E).
    assert has_keyword(game, game.table.cards_by_id["raider"], keywords.SHADOWLANDS)
    assert not game.table.cards_by_id["guard"].bowed


# --- The Sacred Ground of the Phoenix ---

SACRED_GROUND = "the_sacred_ground_of_the_phoenix"


def _sacred_ground(
    *, flipped: bool = False, production: int = 4, opponent_kharmic: bool = False
) -> EngineSession:
    """P1 has used the Sacred Ground's Open, holding a Kharmic and a plain card in hand and one of
    each face-up in a Province, with gold enough for one paid Kharmic use. P2 has passed the
    window back, unless ``opponent_kharmic`` gives P2 a Kharmic card and the gold to spend it, in
    which case P2 still holds the window."""
    state = TableState.empty_two_seat()
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    put_in_play(
        state,
        flip_stronghold(
            SACRED_GROUND, card_id="ground", flipped=flipped, gold_production=production
        ),
    )
    hand = state.zones[ZoneKey(P1, ZoneRole.HAND)]
    hand.add(
        register(
            state,
            L5RCard.of(
                FatePrint,
                id="k",
                printed_id="k",
                name="Kharmic Fate",
                side=Side.FATE,
                owner=P1,
                keywords=("Kharmic",),
            ),
        )
    )
    hand.add(register(state, fate_card("plain", P1)))
    province_card(state, "pk", printed_id="plain_holding", keywords=("Kharmic",), index=0)
    province_card(state, "pp", printed_id="plain_holding", index=1)
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("fd", P1))]
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [
        register(state, holding("dd", printed_id="plain_holding"))
    ]
    if opponent_kharmic:
        put_in_play(
            state, holding("P2-sh", printed_id="plain_stronghold", gold_production=2, owner=P2)
        )
        state.zones[ZoneKey(P2, ZoneRole.HAND)].add(
            register(
                state,
                L5RCard.of(
                    FatePrint,
                    id="P2-k",
                    printed_id="P2-k",
                    name="Kharmic Fate",
                    side=Side.FATE,
                    owner=P2,
                    keywords=("Kharmic",),
                ),
            )
        )
        state.decks[DeckKey(P2, Side.FATE)].cards = [register(state, fate_card("P2-fd", P2))]
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P1, ActivateAbility("ground"))
    if not opponent_kharmic:
        session.act(P2, Pass())  # the Open handed the window on; P2 declines it
    return session


def _kharmic_offers(session: EngineSession) -> set[ActivateAbility]:
    return {
        action
        for action in session.legal_actions(P1)
        if isinstance(action, ActivateAbility)
        and action.ability_key in (KHARMIC_DRAW, KHARMIC_REFILL)
    }


def _kharmic_draw_labels(session: EngineSession) -> dict[str, str]:
    """What the menu shows for the Kharmic draw on each hand card that has one."""
    game = session.game
    return {
        card_id: ability_label(game.table.cards_by_id[card_id], ability)
        for card_id in ("k", "plain")
        for ability in abilities_for(game, game.table.cards_by_id[card_id])
        if ability.key == KHARMIC_DRAW
    }


def test_the_license_stands_in_for_kharmic_on_a_kharmic_card_and_adds_it_to_any_other():
    session = _sacred_ground()

    assert _kharmic_offers(session) == {
        ActivateAbility("k", KHARMIC_DRAW),
        ActivateAbility("plain", KHARMIC_DRAW),
        ActivateAbility("pk", KHARMIC_REFILL),
        ActivateAbility("pp", KHARMIC_REFILL),
    }
    assert _kharmic_draw_labels(session) == {
        "k": "Open: Discard this card to draw a card",
        "plain": "Open, :g2:: Discard this card to draw a card",
    }


def test_the_front_is_free_on_a_kharmic_card_and_the_use_revokes_the_license():
    session = _sacred_ground()

    session.act(P1, ActivateAbility("k", KHARMIC_DRAW))

    game = session.game
    assert game.pending is None
    assert [c.id for c in game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards] == ["k"]
    assert [c.id for c in game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards] == ["plain", "fd"]
    assert not game.table.cards_by_id["ground"].bowed
    assert game.ongoing == []
    session.act(P2, Pass())
    assert _kharmic_offers(session) == {ActivateAbility("pk", KHARMIC_REFILL)}
    assert _kharmic_draw_labels(session) == {
        "k": "Repeatable Open, :g2:: Discard a Kharmic card to draw a card"
    }


def test_the_front_costs_the_printed_gold_on_a_non_kharmic_card():
    session = _sacred_ground()

    session.act(P1, ActivateAbility("pp", KHARMIC_REFILL))
    pay(session, P1)

    game = session.game
    assert game.table.cards_by_id["ground"].bowed
    province = game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 1)]
    assert [c.id for c in province.cards] == ["dd"] and province.cards[0].face_up
    assert game.ongoing == []


def test_the_license_reaches_a_card_drawn_after_the_open():
    # The license rests on the seat, not on the cards held when the Open resolved.
    session = _sacred_ground()
    TakeFavor(P1).perform(session.game)

    session.act(P1, datasheet_favor_ability("discard_to_draw"))
    session.submit(P1, DecisionResponse(("plain",)))
    session.act(P2, Pass())

    assert ActivateAbility("fd", KHARMIC_DRAW) in session.legal_actions(P1)
    assert session.game.ongoing != []


def test_cancelling_at_the_payment_leaves_the_license():
    session = _sacred_ground()

    session.act(P1, ActivateAbility("plain", KHARMIC_DRAW))
    session.cancel(P1)

    assert ActivateAbility("plain", KHARMIC_DRAW) in session.legal_actions(P1)


def test_the_license_is_gone_at_the_end_of_the_turn():
    session = _sacred_ground()
    end_turn(session)
    session.act(P2, Pass())

    assert _kharmic_offers(session) == {
        ActivateAbility("k", KHARMIC_DRAW),
        ActivateAbility("pk", KHARMIC_REFILL),
    }


def test_the_back_is_free_on_any_card():
    session = _sacred_ground(flipped=True, production=0)

    assert _kharmic_offers(session) == {
        ActivateAbility("k", KHARMIC_DRAW),
        ActivateAbility("plain", KHARMIC_DRAW),
        ActivateAbility("pk", KHARMIC_REFILL),
        ActivateAbility("pp", KHARMIC_REFILL),
    }
    assert _kharmic_draw_labels(session)["plain"] == "Open: Discard this card to draw a card"

    session.act(P1, ActivateAbility("plain", KHARMIC_DRAW))

    assert session.game.pending is None
    assert [c.id for c in session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards] == ["k", "fd"]
    session.act(P2, Pass())
    assert _kharmic_offers(session) == set()


def test_a_licensed_use_on_a_non_kharmic_card_reads_as_a_kharmic_action_while_it_resolves(
    reacting,
):
    # A card discarded by the licensed use asks "was that a Kharmic action?" the way Blood of Fu
    # Leng does. The license is revoked only after the action resolves, so the answer is yes.
    session = _sacred_ground()
    state = session.game.table
    probe = L5RCard.of(
        FatePrint, id="probe", name="Probe", printed_id="kharmic_probe", side=Side.FATE, owner=P1
    )
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, probe))

    def saw_a_kharmic_action(ctx):
        if ctx.event.card_id == ctx.card.id and is_kharmic_action(ctx):
            ctx.card.set_note("kharmic")
        return []

    reacting(CardDiscarded, "kharmic_probe", saw_a_kharmic_action)

    session.act(P1, ActivateAbility("probe", KHARMIC_DRAW))
    pay(session, P1)

    assert session.game.table.cards_by_id["probe"].note == "kharmic"
    assert session.game.ongoing == []


def test_the_license_is_consumed_after_the_action_and_not_among_its_effects():
    # Nothing in the licensed ability's own effects revokes the license, so an Interrupt to the
    # action has nothing of the license to answer, and what does revoke it cannot be interrupted.
    session = _sacred_ground()
    game = session.game
    plain = game.table.cards_by_id["plain"]
    licensed = ability_for(game, plain, KHARMIC_DRAW)

    assert not any(
        isinstance(effect, RevokeGrants)
        for effect in licensed.effects(game, answered_action(game), plain, plain)
    )
    assert not RevokeGrants("ground").is_interruptible(game)


def test_the_opponents_kharmic_use_leaves_the_license_standing():
    # "The next time you use the rulebook Kharmic ability": P2's use is not P1's.
    session = _sacred_ground(opponent_kharmic=True)

    session.act(P2, ActivateAbility("P2-k", KHARMIC_DRAW))
    pay(session, P2)

    assert len(session.game.ongoing) == 2
    assert ActivateAbility("plain", KHARMIC_DRAW) in session.legal_actions(P1)


def test_the_sacred_ground_replays_to_the_same_board():
    session = _sacred_ground()
    session.act(P1, ActivateAbility("plain", KHARMIC_DRAW))
    pay(session, P1)

    assert replay(session.log) == session.game


def test_ring_of_earth_is_offered_after_a_battle_at_the_owners_province():
    session = _earth_battle(attacker=P2)

    assert isinstance(session.game.pending, Confirm) and session.game.pending.seat is P1
    session.submit(P1, DecisionResponse(("earth",)))

    assert "earth" in _in_play(session)


def test_ring_of_earth_is_not_offered_after_a_battle_at_the_enemys_province():
    # The Onyx text drops the Attacker clause for "at your Province", which the Attacker's is not.
    session = _earth_battle(attacker=P1)

    assert not isinstance(session.game.pending, Confirm)


# --- Mirumoto Higashi ---


def _higashi_game() -> GameState:
    """Mirumoto Higashi in P1's play over a three-card Fate deck."""
    game = two_seat_game()
    put_in_play(game, personality("higashi", printed_id="mirumoto_higashi"))
    game.table.decks[DeckKey(P1, Side.FATE)].cards = [
        register(game.table, fate_card(f"deck{index}", P1)) for index in range(3)
    ]
    return game


def _enters_play(game: GameState, card: L5RCard) -> None:
    put_in_play(game, register(game.table, card))
    fire(game, EnteredPlay(card.id))


def _hand_size(game: GameState) -> int:
    return len(game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards)


def test_mirumoto_higashi_draws_once_per_turn_after_you_put_a_ring_into_play():
    game = _higashi_game()

    _enters_play(game, _ring("first", "generic_ring"))
    _enters_play(game, _ring("second", "generic_ring"))

    assert _hand_size(game) == 1


@pytest.mark.parametrize(
    "entering",
    [
        _ring("theirs", "generic_ring", P2),
        L5RCard.of(
            ActionPrint,
            id="way",
            printed_id="way_of_the_dragon_experienced",
            name="Way of the Dragon",
            side=Side.FATE,
            owner=P1,
        ),
    ],
    ids=["opponents_ring", "way_of_the_dragon"],
)
def test_mirumoto_higashi_ignores_what_is_not_your_ring_for_a_trait(entering):
    game = _higashi_game()

    _enters_play(game, entering)

    assert _hand_size(game) == 0


# --- Togashi's Library ---


def _library_game(*, clan: str = ruleset.DRAGON, top_focus: int = 2) -> EngineSession:
    """P1 a ``clan`` player with Togashi's Library and a 3C samurai in play, over a Fate deck whose
    top card has Focus Value ``top_focus``."""
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P1, clan=clan, gold_production=5))
    put_in_play(state, register(state, holding("library", printed_id="togashis_library")))
    put_in_play(state, register(state, personality("samurai", chi=3)))
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        register(state, fate_card("under", P1)),
        register(state, focus_card("top", P1, top_focus)),
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


@pytest.mark.parametrize(("clan", "offered"), [(ruleset.DRAGON, True), (ruleset.CRANE, False)])
def test_togashis_library_may_only_be_recruited_by_a_dragon_clan_player(clan, offered):
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P1, clan=clan, gold_production=5))
    province_card(state, "library", printed_id="togashis_library", gold_cost=2)
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)

    assert (ActivateAbility("library", RECRUIT) in session.legal_actions(P1)) is offered


@pytest.mark.parametrize(
    ("top_focus", "drawn"), [(2, True), (3, False)], ids=["focus_below_chi", "focus_at_chi"]
)
def test_togashis_library_draws_the_top_card_only_below_the_targets_chi(top_focus, drawn):
    session = _library_game(top_focus=top_focus)

    session.act(P1, ActivateAbility("library"))
    session.submit(P1, DecisionResponse(("samurai",)))

    hand = {card.id for card in session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards}
    deck = [card.id for card in session.game.table.decks[DeckKey(P1, Side.FATE)].cards]
    assert ("top" in hand) is drawn
    assert deck == (["under"] if drawn else ["top", "under"])


# --- Hida Haikeru ---


def _haikeru_in_combat(*, rival_force: int, rival_chi: int) -> EngineSession:
    """The Combat Segment of P1's attack, Haikeru facing one enemy Personality whose Force and Chi
    are given, so a duel decided on the wrong stat picks the other winner."""
    cards = [
        personality("haikeru", printed_id="hida_haikeru", force=5, chi=2),
        personality("rival", owner=P2, force=rival_force, chi=rival_chi),
    ]
    return combat_segment(cards, {"haikeru": 0}, {"rival": 0})


def test_haikeru_is_not_offered_against_a_rival_who_may_not_be_challenged():
    def _rival_may_not_be_challenged(game, holder, challenger, challenged):
        return challenged.id != "rival"

    with probe_challenge_restriction("rival", _rival_may_not_be_challenged):
        session = _haikeru_in_combat(rival_force=1, rival_chi=1)

        assert ActivateAbility("haikeru") not in session.legal_actions(P1)


def _discard_to_challenge(game, holder, challenger, challenged):
    seat = challenger.owner
    return [DiscardFromHand(seat, 1, seat, seat)] if challenged is holder else []


def test_haikeru_pays_a_rivals_challenge_cost_in_a_use_of_its_own():
    with probe_challenge_cost("rival", _discard_to_challenge):
        session = _haikeru_in_combat(rival_force=1, rival_chi=1)
        table = session.game.table
        table.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(table, fate_card("spare", P1)))
        offered = [
            action
            for action in session.legal_actions(P1)
            if isinstance(action, ActivateAbility) and action.card_id == "haikeru"
        ]

        assert offered == [ActivateAbility("haikeru", ":challenging:rival")]
        session.act(P1, offered[0])

        discard = table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards
        assert [card.id for card in discard] == ["spare"]
        assert session.game.pending.candidates == ("rival",)


def test_haikerus_two_versions_split_the_rivals_and_share_one_use():
    with probe_challenge_cost("rival", _discard_to_challenge):
        session = combat_segment(
            [
                personality("haikeru", printed_id="hida_haikeru", force=5, chi=2),
                personality("rival", owner=P2),
                personality("other", owner=P2),
            ],
            {"haikeru": 0},
            {"rival": 0, "other": 0},
        )
        game = session.game
        haikeru = game.table.cards_by_id["haikeru"]

        free, paying = abilities_for(game, haikeru)

        assert free.targets(game, answered_action(game), haikeru) == ["other"]
        assert paying.targets(game, answered_action(game), haikeru) == ["rival"]
        assert use_tags(game, haikeru, paying) == use_tags(game, haikeru, free)


def test_haikeru_is_not_offered_with_no_card_to_pay_a_rivals_challenge_cost():
    with probe_challenge_cost("rival", _discard_to_challenge):
        session = _haikeru_in_combat(rival_force=1, rival_chi=1)

        assert not any(
            isinstance(action, ActivateAbility) and action.card_id == "haikeru"
            for action in session.legal_actions(P1)
        )


def _duel_the_rival(session: EngineSession) -> EngineSession:
    """Take Haikeru's ability against the rival and carry the duel to its end."""
    session.act(P1, ActivateAbility("haikeru"))
    session.submit(P1, DecisionResponse(("rival",)))
    return session


def test_haikerus_duel_compares_force_and_bows_the_loser():
    # Chi is reversed against Force, so a duel decided on the arc's default stat gives the rival
    # the win and leaves it unbowed.
    session = _duel_the_rival(_haikeru_in_combat(rival_force=1, rival_chi=9))

    duel = session.game.duel
    assert duel.outcome.winners == (P1,)
    assert duel.outcome.totals == {P1: 5, P2: 1}
    assert session.game.table.cards_by_id["rival"].bowed


def test_haikeru_losing_his_own_duel_bows_nobody():
    # "Bow the target if they lose" is the only consequence the card carries, so a Haikeru who
    # loses leaves both Personalities standing.
    session = _duel_the_rival(_haikeru_in_combat(rival_force=9, rival_chi=1))

    duel = session.game.duel
    assert duel.outcome.losers == (P1,)
    assert not session.game.table.cards_by_id["rival"].bowed
    assert not session.game.table.cards_by_id["haikeru"].bowed


def test_a_tie_on_force_bows_the_target_because_both_personalities_lose():
    # A tie the Duelist tiebreak cannot separate is lost by both (CR, Duel), and the target losing
    # is what the card reads.
    session = _duel_the_rival(_haikeru_in_combat(rival_force=5, rival_chi=1))

    duel = session.game.duel
    assert duel.outcome.winners == ()
    assert set(duel.outcome.losers) == {P1, P2}
    assert session.game.table.cards_by_id["rival"].bowed


def test_haikerus_duel_stat_does_not_outlive_the_duel():
    # The override is scoped to the duel's end rather than the turn's, so a second duel between the
    # same Personalities compares the arc's default again.
    session = _duel_the_rival(_haikeru_in_combat(rival_force=1, rival_chi=9))

    assert named_duel_stat(session.game, "haikeru") is None
    assert named_duel_stat(session.game, "rival") is None


def test_haikeru_replays_to_the_same_board():
    session = _duel_the_rival(_haikeru_in_combat(rival_force=1, rival_chi=9))

    assert replay(session.log).table == session.game.table


# --- Hida Shunsuke, Soul of Hida Tenshu ---

SHUNSUKE = "hida_shunsuke_soul_of_hida_tenshu"


@pytest.mark.parametrize(
    ("item_keywords", "attaches"),
    [(("Armor",), False), (("Weapon",), True)],
    ids=["armor", "weapon"],
)
def test_shunsuke_will_not_attach_armor(item_keywords, attaches):
    game = two_seat_game()
    shunsuke = put_in_play(game, personality("shunsuke", printed_id=SHUNSUKE, force=6))

    assert may_attach(game, shunsuke, attachment("gear", keywords=item_keywords)) is attaches


@pytest.mark.parametrize(
    ("guard_force", "sent_home", "destroyed"),
    [(4, False, True), (3, False, True), (2, False, False), (4, True, False)],
    ids=["within_twice", "exactly_twice", "more_than_twice", "absent_at_resolution"],
)
def test_shunsuke_dies_after_a_battle_he_did_not_win_by_more_than_double(
    guard_force, sent_home, destroyed
):
    cards = [
        personality("shunsuke", printed_id=SHUNSUKE, force=6),
        personality("guard", owner=P2, force=guard_force),
    ]
    session = combat_segment(cards, {"shunsuke": 0}, {"guard": 0})
    if sent_home:
        resolve_effects(session.game, [Move("shunsuke", Location.home(P1))])

    _pass_out_the_segments(session)

    in_play = {card.id for card in session.game.table.battlefield.cards}
    assert ("shunsuke" not in in_play) is destroyed


# --- Hida War College (Experienced) ---


@pytest.mark.parametrize(("clan", "offered"), [(ruleset.CRAB, True), (ruleset.CRANE, False)])
def test_hida_war_college_may_only_be_recruited_by_a_crab_clan_player(clan, offered):
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P1, clan=clan, gold_production=5))
    province_card(state, "college", printed_id="hida_war_college_experienced", gold_cost=2)
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)

    assert (ActivateAbility("college", RECRUIT) in session.legal_actions(P1)) is offered


@pytest.mark.parametrize(
    ("p1_army", "p2_army", "p1_attacks", "force"),
    [
        ({"hero": 0}, {"guard": 0}, True, 5),
        ({"hero": 0}, {"guard": 0, "reserve": 0}, True, 7),
        ({"hero": 0}, {"guard": 0}, False, 7),
    ],
    ids=["attacking", "outnumbered", "defending"],
)
def test_hida_war_college_gives_more_force_to_a_defending_or_outnumbered_personality(
    p1_army, p2_army, p1_attacks, force
):
    cards = [
        holding("college", printed_id="hida_war_college_experienced"),
        personality("hero", force=3),
        personality("guard", owner=P2),
        personality("reserve", owner=P2),
    ]
    if p1_attacks:
        session = combat_segment(cards, p1_army, p2_army)
    else:
        session = combat_segment(cards, p2_army, p1_army, attacker=P2, defender_passes=False)

    session.act(P1, ActivateAbility("college"))
    session.submit(P1, DecisionResponse(("hero",)))

    game = session.game
    assert effective_force(game, game.table.cards_by_id["hero"]) == force
    assert game.table.cards_by_id["college"].bowed
    assert game.round.priority is P1 and game.round.passes == 0


# --- Hida Yurike, Soul of Hida Rikyu ---

YURIKE = "hida_yurike_soul_of_hida_rikyu"


def _yurike_battle() -> EngineSession:
    """Yurike (5F) with a Follower, against a 4F guard with a 1F Follower, whose unit totals as
    much as hers, and a 6F brute."""
    cards = [
        personality("yurike", printed_id=YURIKE, force=5),
        personality("guard", owner=P2, force=4),
        personality("brute", owner=P2, force=6),
    ]
    session = combat_segment(cards, {"yurike": 0}, {"guard": 0, "brute": 0})
    follower = AttachmentType.FOLLOWER
    attached(session.game, attachment("ashigaru", attachment_type=follower), "yurike")
    attached(
        session.game, attachment("spear", owner=P2, attachment_type=follower, force=1), "guard"
    )
    return session


def test_yurike_bows_a_unit_with_no_more_force_than_hers():
    session = _yurike_battle()

    session.act(P1, ActivateAbility("yurike", "bow"))
    assert session.game.pending.candidates == ("guard",)
    session.submit(P1, DecisionResponse(("guard",)))

    cards = session.game.table.cards_by_id
    assert cards["guard"].bowed and cards["spear"].bowed
    assert cards["yurike"].bowed


def test_yurike_bows_her_follower_to_straighten_herself():
    session = _yurike_battle()
    resolve_effects(session.game, [Bow("yurike")])

    session.act(P1, ActivateAbility("yurike", "straighten"))
    session.submit(P1, DecisionResponse(("ashigaru",)))

    cards = session.game.table.cards_by_id
    assert cards["ashigaru"].bowed
    assert not cards["yurike"].bowed


@pytest.mark.parametrize("negated", [True, False], ids=["bowing_negated", "already_bowed"])
def test_yurike_stays_bowed_when_her_follower_does_not_bow(negated):
    session = _yurike_battle()
    negation = Negation("guard", END_OF_TURN, effect_kind=Bow, subject_id="ashigaru")
    already = GrantNegation(negation) if negated else Bow("ashigaru")
    resolve_effects(session.game, [Bow("yurike"), already])

    session.act(P1, ActivateAbility("yurike", "straighten"))
    session.submit(P1, DecisionResponse(("ashigaru",)))

    assert session.game.table.cards_by_id["yurike"].bowed


# --- Kaiu Denkaru ---


def _denkaru_battle(*, defending: bool) -> EngineSession:
    cards = [
        personality("denkaru", printed_id="kaiu_denkaru", force=4),
        personality("guard", owner=P2, force=4),
    ]
    if defending:
        return combat_segment(
            cards, {"guard": 0}, {"denkaru": 0}, attacker=P2, defender_passes=False
        )
    return combat_segment(cards, {"denkaru": 0}, {"guard": 0})


def test_an_attacking_denkaru_targets_an_enemy_for_minus_2_force():
    session = _denkaru_battle(defending=False)

    session.act(P1, ActivateAbility("denkaru"))
    session.submit(P1, DecisionResponse(("denkaru",)))
    session.submit(P1, DecisionResponse(("guard",)))

    game = session.game
    assert effective_force(game, game.table.cards_by_id["guard"]) == 2
    assert effective_force(game, game.table.cards_by_id["denkaru"]) == 4


def test_a_denkaru_targeting_no_enemy_gives_himself_2_force():
    session = _denkaru_battle(defending=False)

    session.act(P1, ActivateAbility("denkaru"))
    session.submit(P1, DecisionResponse(("denkaru",)))
    session.submit(P1, DecisionResponse(()))

    game = session.game
    assert effective_force(game, game.table.cards_by_id["guard"]) == 4
    assert effective_force(game, game.table.cards_by_id["denkaru"]) == 6


def test_an_unopposed_denkaru_offers_nothing():
    cards = [
        personality("denkaru", printed_id="kaiu_denkaru", force=4),
        personality("guard", owner=P2, force=4),
    ]
    session = combat_segment(cards, {"denkaru": 0}, {"guard": 1})

    assert ActivateAbility("denkaru") not in session.legal_actions(P1)


def test_a_denkaru_sent_home_before_resolution_does_nothing():
    session = _denkaru_battle(defending=False)
    game = session.game
    denkaru = game.table.cards_by_id["denkaru"]
    resolve_effects(game, [Move("denkaru", Location.home(P1))])

    effects = ability_for(game, denkaru).effects_for_groups(
        game, answered_action(game), denkaru, ((denkaru,), ())
    )

    assert effects == []


@pytest.mark.parametrize(("both", "denkaru_force"), [(True, 6), (False, 4)])
def test_a_defending_denkaru_may_do_both(both, denkaru_force):
    session = _denkaru_battle(defending=True)

    session.act(P1, ActivateAbility("denkaru"))
    session.submit(P1, DecisionResponse(("denkaru",)))
    session.submit(P1, DecisionResponse(("guard",)))
    asked = session.game.pending
    session.submit(P1, DecisionResponse(asked.candidates if both else ()))

    game = session.game
    assert effective_force(game, game.table.cards_by_id["guard"]) == 2
    assert effective_force(game, game.table.cards_by_id["denkaru"]) == denkaru_force


# --- The Indomitable Fortress of the Crab ---

INDOMITABLE = "the_indomitable_fortress_of_the_crab"


def _indomitable_battle(
    *, flipped: bool = False, outnumbered: bool = False, wall: bool = True
) -> EngineSession:
    """P1's bowed hero, carrying a bowed Follower, opposed by one or two of P2's Personalities, with
    the Indomitable Fortress as P1's Stronghold and, by default, an unbowed Fortification."""
    cards = [
        flip_stronghold(INDOMITABLE, flipped=flipped),
        personality("hero"),
        personality("guard", owner=P2),
        personality("reserve", owner=P2),
    ]
    if wall:
        cards.append(holding("wall", keywords=(keywords.FORTIFICATION,)))
    enemies = {"guard": 0, "reserve": 0} if outnumbered else {"guard": 0}
    session = combat_segment(cards, {"hero": 0}, enemies)
    follower = attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER)
    attached(session.game, follower, "hero")
    resolve_effects(session.game, [Bow("hero"), Bow("ashigaru")])
    return session


@pytest.mark.parametrize("outnumbered", [False, True], ids=["even", "outnumbered"])
def test_the_indomitable_fortress_straightens_attachments_only_while_outnumbered(outnumbered):
    session = _indomitable_battle(outnumbered=outnumbered)

    session.act(P1, ActivateAbility("sh", "battle"))
    session.submit(P1, DecisionResponse(("hero",)))

    cards = session.game.table.cards_by_id
    assert not cards["hero"].bowed
    assert cards["ashigaru"].bowed is not outnumbered


def test_a_bowed_indomitable_fortress_acts_by_bowing_your_fortification():
    session = _indomitable_battle()
    resolve_effects(session.game, [Bow("sh")])
    assert ActivateAbility("sh", "battle") not in session.legal_actions(P1)

    session.act(P1, ActivateAbility("sh", "battle_bowing_a_fortification"))
    session.submit(P1, DecisionResponse(("wall",)))
    session.submit(P1, DecisionResponse(("hero",)))

    cards = session.game.table.cards_by_id
    assert cards["wall"].bowed
    assert not cards["hero"].bowed


def test_the_indomitable_fortress_cannot_bow_for_tireless_without_an_unbowed_fortification():
    session = _indomitable_battle(wall=False)

    assert ActivateAbility("sh", "battle_bowing_a_fortification") not in session.legal_actions(P1)


def test_either_way_of_taking_the_indomitable_fortress_spends_its_one_use():
    session = _indomitable_battle()

    session.act(P1, ActivateAbility("sh", "battle"))
    session.submit(P1, DecisionResponse(("hero",)))
    session.act(P2, Pass())

    legal = session.legal_actions(P1)
    assert ActivateAbility("sh", "battle") not in legal
    assert ActivateAbility("sh", "battle_bowing_a_fortification") not in legal


def test_the_indomitable_fortress_back_is_tireless():
    session = _indomitable_battle(flipped=True)
    resolve_effects(session.game, [Bow("sh")])

    session.act(P1, ActivateAbility("sh"))
    session.submit(P1, DecisionResponse(("hero",)))

    assert not session.game.table.cards_by_id["hero"].bowed


@pytest.mark.parametrize(
    ("flipped", "face_up"), [(True, [True, False]), (False, [False, False])], ids=["back", "front"]
)
def test_the_indomitable_fortress_back_refills_face_up_after_the_first_fortification_only(
    flipped, face_up
):
    state = TableState.empty_two_seat()
    put_in_play(state, flip_stronghold(INDOMITABLE, flipped=flipped))
    put_in_play(state, holding("mine", gold_production=6))
    for index, wall in enumerate(("first-wall", "second-wall")):
        province_card(state, wall, keywords=(keywords.FORTIFICATION,), gold_cost=2, index=index)
    refills = [register(state, holding(f"refill-{n}")) for n in range(2)]
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = refills
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)

    for wall in ("first-wall", "second-wall"):
        session.act(P1, ActivateAbility(wall, RECRUIT))
        pay(session, P1)

    refilled = [
        session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, index)].cards[0].face_up
        for index in (0, 1)
    ]
    assert refilled == face_up


# --- Togashi Hiyoku ---


def _hiyoku_in_combat(*, rival_chi: int, hiyoku_chi: int = 4) -> EngineSession:
    """The Combat Segment of P1's attack, Hiyoku facing one enemy Personality.

    Neither carries Duelist: the builder takes the printed id for the handler lookup and not the
    printed keywords, so equal Chi is a tie the tiebreak cannot separate.
    """
    cards = [
        personality("hiyoku", printed_id="togashi_hiyoku", force=2, chi=hiyoku_chi),
        personality("rival", owner=P2, force=2, chi=rival_chi),
    ]
    return combat_segment(cards, {"hiyoku": 0}, {"rival": 0})


def _duel_with_hiyoku(session: EngineSession) -> EngineSession:
    session.act(P1, ActivateAbility("hiyoku"))
    session.submit(P1, DecisionResponse(("rival",)))
    return session


def test_hiyoku_winning_a_duel_in_battle_takes_a_token_and_the_follow_up():
    session = _duel_with_hiyoku(_hiyoku_in_combat(rival_chi=1))

    game = session.game
    assert game.table.cards_by_id["hiyoku"].counters[PLUS_1F_PLUS_1C.key] == 1
    assert game.pending is None
    assert (game.round.priority, game.round.granted_by) == (P1, "hiyoku")


def test_the_follow_up_goes_to_the_opponent_who_won():
    # "The winner may take an additional action" names the winner, not Hiyoku's controller, and the
    # challenged seat can be the one who won.
    session = _duel_with_hiyoku(_hiyoku_in_combat(rival_chi=9))

    game = session.game
    assert (game.round.priority, game.round.granted_by) == (P2, "hiyoku")
    assert game.additional_grant is None
    assert PLUS_1F_PLUS_1C.key not in game.table.cards_by_id["hiyoku"].counters


def test_declining_the_follow_up_hands_the_opportunity_on():
    session = _duel_with_hiyoku(_hiyoku_in_combat(rival_chi=1))

    session.act(P1, Pass())

    assert (session.game.round.priority, session.game.round.granted_by) == (P2, None)


def test_a_duel_neither_personality_wins_offers_nothing():
    # A tie the Duelist tiebreak cannot separate is lost by both, so there is no winner to ask.
    session = _duel_with_hiyoku(_hiyoku_in_combat(rival_chi=4))

    assert session.game.pending is None
    assert session.game.additional_grant is None
    assert PLUS_1F_PLUS_1C.key not in session.game.table.cards_by_id["hiyoku"].counters


def test_hiyoku_takes_no_token_for_a_duel_won_outside_a_battle():
    # "Wins a duel during battle" is the whole condition, and a duel can be fought with no attack
    # on at all.
    game = two_seat_game()
    put_in_play(game, personality("hiyoku", printed_id="togashi_hiyoku", chi=9))
    put_in_play(game, personality("rival", owner=P2, chi=1))

    declare_duel(game, challenger_duelist="hiyoku", challenged_duelist="rival", source="hiyoku")
    run_stack(game)

    assert game.duel.outcome.winners == (P1,)
    assert PLUS_1F_PLUS_1C.key not in game.table.cards_by_id["hiyoku"].counters


def test_hiyoku_takes_no_token_for_a_duel_he_is_not_in():
    # "Hiyoku wins a duel" is Hiyoku's own duel, and his seat winning another Personality's is not
    # the same thing.
    cards = [
        personality("hiyoku", printed_id="togashi_hiyoku", force=2, chi=4),
        personality("second", force=2, chi=9),
        personality("rival", owner=P2, force=2, chi=1),
    ]
    session = combat_segment(cards, {"hiyoku": 0, "second": 0}, {"rival": 0})

    declare_duel(
        session.game, challenger_duelist="second", challenged_duelist="rival", source="second"
    )
    run_stack(session.game)

    assert session.game.duel.outcome.winners == (P1,)
    assert PLUS_1F_PLUS_1C.key not in session.game.table.cards_by_id["hiyoku"].counters


def test_hiyoku_replays_to_the_same_board():
    session = _duel_with_hiyoku(_hiyoku_in_combat(rival_chi=1))
    session.act(P1, Pass())

    assert replay(session.log).table == session.game.table


# --- Tamori Tsushima ---


def _element_ring(card_id: str, element: Element) -> L5RCard:
    return L5RCard.of(
        RingPrint,
        id=card_id,
        name=card_id,
        printed_id=card_id,
        side=Side.FATE,
        owner=P1,
        element=element,
        keywords=(element.value,),
    )


def _tsushima_game(*, held: tuple[L5RCard, ...] = (), in_play: tuple[L5RCard, ...] = ()):
    """P1's Dynasty phase, with Tsushima face-up in P1's first Province, a Stronghold to Recruit him
    and a Holding to pay for his Response."""
    state = TableState.empty_two_seat()
    token_template(
        state,
        DRAGON_YOJIMBO,
        name="Dragon Yojimbo",
        card_type="Personality",
        keywords=("Samurai", "Yojimbo"),
        force=2,
        chi=2,
    )
    put_in_play(state, register(state, stronghold(P1, gold_production=3)))
    put_in_play(state, register(state, holding("mine", gold_production=3)))
    for card in in_play:
        put_in_play(state, register(state, card))
    for card in held:
        state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, card))
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, holding("refill", owner=P1))]
    tsushima = register(
        state, personality("tsushima", printed_id="tamori_tsushima", force=2, chi=2, gold_cost=3)
    )
    tsushima.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(tsushima)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    session.act(P1, ActivateAbility("tsushima", RECRUIT))
    pay(session, P1)
    return session


def _respond_with_tsushima(session: EngineSession) -> None:
    session.act(P1, ActivateAbility("tsushima"))
    pay(session, P1)


def test_tsushima_creates_and_recruits_a_yojimbo_without_further_cost():
    session = _tsushima_game()

    _respond_with_tsushima(session)

    (yojimbo,) = (card for card in session.game.table.battlefield.cards if card.is_token)
    assert yojimbo.name == "Dragon Yojimbo"
    assert EnteredPlay(yojimbo.id, recruited=True) in session.game.turn_events
    assert session.game.pending is None


def test_tsushima_with_a_ring_in_hand_may_still_create_the_yojimbo():
    session = _tsushima_game(held=(_element_ring("void", Element.VOID),))

    _respond_with_tsushima(session)
    session.submit(P1, DecisionResponse((TAMORI_TSUSHIMA_CREATE,)))

    assert any(card.is_token for card in session.game.table.battlefield.cards)
    assert "void" not in _in_play(session)


def test_a_ring_tsushima_puts_into_play_does_not_count_towards_enlightenment():
    others = (Element.AIR, Element.EARTH, Element.FIRE, Element.WATER)
    session = _tsushima_game(
        held=(_element_ring("void", Element.VOID),),
        in_play=tuple(_element_ring(element.value, element) for element in others),
    )

    _respond_with_tsushima(session)
    session.submit(P1, DecisionResponse(("void",)))

    assert "void" in _in_play(session)
    assert session.game.game_over is False


def test_tsushima_offers_his_rings_and_his_yojimbo_as_one_question():
    session = _tsushima_game(held=(_element_ring("void", Element.VOID),))

    _respond_with_tsushima(session)

    pending = session.game.pending
    assert pending.candidates == ("void",)
    assert pending.options == (TAMORI_TSUSHIMA_CREATE,)
    assert pending.prompt() == "Pick a Ring to put into play"
    # What words the Ring's own entry, since one click is the whole answer and nothing is confirmed.
    assert pending.pick_label == (
        "Put this Ring into play, it does not count towards an Enlightenment Victory"
    )


# --- Daigotsu Rin ---


def _rin_recruited(*deck: L5RCard) -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1, gold_production=4)))
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [register(state, holding("refill", owner=P1))]
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, card) for card in deck]
    rin = register(state, personality("rin", printed_id="daigotsu_rin", force=3, gold_cost=4))
    rin.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(rin)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)
    session.act(P1, ActivateAbility("rin", RECRUIT))
    pay(session, P1)
    return session


def _undead_follower(card_id: str) -> L5RCard:
    return attachment(card_id, attachment_type=AttachmentType.FOLLOWER, keywords=("Undead",))


def _p1_fate_deck_set(session: EngineSession) -> set[str]:
    return {card.id for card in session.game.table.decks[DeckKey(P1, Side.FATE)].cards}


def _fate_discard_ids(session: EngineSession) -> set[str]:
    return {card.id for card in session.game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards}


@pytest.mark.parametrize(
    ("answer", "discarded"), [(("zombie",), {"zombie"}), ((), set())], ids=["found", "declined"]
)
def test_rin_may_put_an_undead_follower_from_the_fate_deck_into_the_discard_pile(answer, discarded):
    session = _rin_recruited(
        _undead_follower("zombie"),
        attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER),
        attachment("bone_blade", attachment_type=AttachmentType.ITEM, keywords=("Undead",)),
    )

    session.act(P1, ActivateAbility("rin"))
    assert session.game.pending.candidates == ("zombie",)
    session.submit(P1, DecisionResponse(answer))

    assert _fate_discard_ids(session) == discarded
    assert _p1_fate_deck_set(session) == {"zombie", "ashigaru", "bone_blade"} - discarded


def test_rin_finding_no_undead_follower_still_resolves():
    session = _rin_recruited(attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER))

    session.act(P1, ActivateAbility("rin"))

    assert session.game.pending is None
    assert _p1_fate_deck_set(session) == {"ashigaru"}


# --- Daigotsu Churo (Experienced) ---

ENEMY_ACTION_PROBE = "churo_enemy_action_probe"


ENEMY_ACTION = Ability(
    timings=(ActionTiming.BATTLE,),
    cost=no_cost,
    targets=lambda game, node, source: ["churo", "ashigaru"],
    effects=lambda game, node, source, target: [Bow(target.id), GainHonor(source.owner, 1)],
)


def _churo_battle() -> EngineSession:
    """P1's Churo, carrying a Follower, faces P2's guard, whose ability bows its target and gains
    P2 1 Honor. The Defender holds the opportunity."""
    cards = [
        personality("churo", printed_id="daigotsu_churo_experienced"),
        personality("guard", owner=P2, printed_id=ENEMY_ACTION_PROBE),
    ]
    follower = attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER)
    return combat_segment(
        cards,
        {"churo": 0},
        {"guard": 0},
        attachments=((follower, "churo"),),
        defender_passes=False,
    )


def test_churo_destroys_his_follower_to_negate_an_action_targeting_him():
    with probe_ability(ENEMY_ACTION_PROBE, ENEMY_ACTION):
        session = _churo_battle()
        game = session.game
        honor = game.table.seats[P2].honor

        session.act(P2, ActivateAbility("guard"))
        session.submit(P2, DecisionResponse(("churo",)))
        session.act(P1, PlayInterrupt("churo"))
        session.submit(P1, DecisionResponse(("ashigaru",)))
        while game.round.kind is RoundKind.INTERRUPT:
            session.act(game.round.priority, Pass())

    assert "ashigaru" not in _in_play(session)
    assert not game.table.cards_by_id["churo"].bowed
    assert game.table.seats[P2].honor == honor


def test_churo_does_not_answer_an_action_targeting_another_card():
    with probe_ability(ENEMY_ACTION_PROBE, ENEMY_ACTION):
        session = _churo_battle()

        session.act(P2, ActivateAbility("guard"))
        session.submit(P2, DecisionResponse(("ashigaru",)))

        assert PlayInterrupt("churo") not in session.legal_actions(P1)


# --- Daigotsu Hiromu ---


def _hiromu_battle(*, follower_bowed: bool = False) -> EngineSession:
    cards = [
        personality("hiromu", printed_id="daigotsu_hiromu", force=1),
        personality("guard", owner=P2, force=3),
    ]
    follower = attachment("ogre", attachment_type=AttachmentType.FOLLOWER, force=3)
    session = combat_segment(
        cards, {"hiromu": 0}, {"guard": 0}, attachments=((follower, "hiromu"),)
    )
    if follower_bowed:
        resolve_effects(session.game, [Bow("ogre")])
    return session


@pytest.mark.parametrize(
    ("answer", "kept"), [("Bow it", True), ("Destroy it", False)], ids=["bow", "destroy"]
)
def test_hiromu_spends_his_follower_on_a_melee_equal_to_its_force(answer, kept):
    session = _hiromu_battle()

    session.act(P1, ActivateAbility("hiromu"))
    session.submit(P1, DecisionResponse(("ogre",)))
    session.submit(P1, DecisionResponse(("guard",)))
    session.submit(P1, DecisionResponse((answer,)))

    assert session.game.pending is None
    assert ("ogre" in _in_play(session)) is kept
    assert "guard" not in _in_play(session)


def test_hiromu_bowing_a_bowed_follower_makes_no_melee():
    session = _hiromu_battle(follower_bowed=True)

    session.act(P1, ActivateAbility("hiromu"))
    session.submit(P1, DecisionResponse(("ogre",)))
    session.submit(P1, DecisionResponse(("guard",)))
    session.submit(P1, DecisionResponse(("Bow it",)))

    assert "guard" in _in_play(session)


@pytest.mark.parametrize(
    ("guard_at", "offered"), [(0, True), (1, False)], ids=["melee", "no_melee"]
)
def test_hiromu_is_offered_only_with_something_to_melee(guard_at, offered):
    cards = [
        personality("hiromu", printed_id="daigotsu_hiromu", force=1),
        personality("guard", owner=P2, force=3),
    ]
    follower = attachment("ogre", attachment_type=AttachmentType.FOLLOWER, force=3)
    session = combat_segment(
        cards, {"hiromu": 0}, {"guard": guard_at}, attachments=((follower, "hiromu"),)
    )

    assert (ActivateAbility("hiromu") in session.legal_actions(P1)) is offered


def test_hiromus_melee_is_answerable_at_the_interrupt_step():
    negate_a_melee = Interrupt(
        answers=MeleeAttack,
        interrupt=lambda game, source, effect: Interruption(Negated(effect)),
    )
    session = _hiromu_battle()
    negator = L5RCard.of(
        ActionPrint,
        id="negator",
        name="negator",
        printed_id="melee_negator_probe",
        side=Side.FATE,
        owner=P2,
    )
    session.game.table.zones[ZoneKey(P2, ZoneRole.HAND)].add(register(session.game.table, negator))

    with probe_interrupt("melee_negator_probe", negate_a_melee):
        session.act(P1, ActivateAbility("hiromu"))
        session.submit(P1, DecisionResponse(("ogre",)))
        session.submit(P1, DecisionResponse(("guard",)))

        assert PlayInterrupt("negator") in session.legal_actions(P2)


def test_a_hiromu_game_replays_to_the_same_board():
    session = _hiromu_battle()
    session.act(P1, ActivateAbility("hiromu"))
    session.submit(P1, DecisionResponse(("ogre",)))
    session.submit(P1, DecisionResponse(("guard",)))
    session.submit(P1, DecisionResponse(("Destroy it",)))

    assert replay(session.log) == session.game


@pytest.mark.parametrize(
    ("answer", "guard_kept"), [("Destroy it", True), ("Bow it", False)], ids=["destroy", "bow"]
)
def test_an_interrupt_on_hiromus_destroy_applies_only_if_destroy_is_chosen(answer, guard_kept):
    spare_the_follower = Interrupt(
        answers=Destroy,
        interrupt=lambda game, source, effect: Interruption(Negated(effect)),
        applies=lambda game, source, effect: effect.card_id == "ogre",
    )
    session = _hiromu_battle()
    game = session.game
    spare = L5RCard.of(
        ActionPrint,
        id="spare",
        name="spare",
        printed_id="spare_the_follower_probe",
        side=Side.FATE,
        owner=P2,
    )
    game.table.zones[ZoneKey(P2, ZoneRole.HAND)].add(register(game.table, spare))

    with probe_interrupt("spare_the_follower_probe", spare_the_follower):
        session.act(P1, ActivateAbility("hiromu"))
        session.submit(P1, DecisionResponse(("ogre",)))
        session.submit(P1, DecisionResponse(("guard",)))
        session.act(P2, PlayInterrupt("spare"))
        while game.round.kind is RoundKind.INTERRUPT:
            session.act(game.round.priority, Pass())
        session.submit(P1, DecisionResponse((answer,)))

    assert "ogre" in _in_play(session)
    assert ("guard" in _in_play(session)) is guard_kept


# --- Yamigatai (Experienced) ---

YAMIGATAI = "yamigatai_experienced"


def _yamigatai() -> L5RCard:
    return attachment("yamigatai", printed_id=YAMIGATAI, keywords=("Armor",), force_modifier=2)


@pytest.mark.parametrize(
    ("bearer_keywords", "attaches"),
    [(("Shadowlands",), False), ((), True)],
    ids=["tainted", "pure"],
)
def test_yamigatai_will_not_attach_to_a_shadowlands_personality(bearer_keywords, attaches):
    game = two_seat_game()
    bearer = put_in_play(game, personality("bearer", keywords=bearer_keywords))

    assert may_attach(game, bearer, _yamigatai()) is attaches


@pytest.mark.parametrize(
    ("clans", "discount"), [(("Crab",), 1), (("Crane",), 0)], ids=["crab", "crane"]
)
def test_yamigatai_equips_to_a_crab_clan_personality_for_one_less(clans, discount):
    game = two_seat_game()
    bearer = put_in_play(game, personality("bearer", clans=clans))

    assert equip_discount_onto(game, bearer, _yamigatai()) == discount


def test_yamigatai_gives_its_personality_two_force_during_the_combat_segment_only():
    cards = [personality("hero", force=3), personality("guard", owner=P2)]
    session = combat_segment(cards, {"hero": 0}, {"guard": 0})
    attached(session.game, _yamigatai(), "hero")
    hero = session.game.table.cards_by_id["hero"]

    assert effective_force(session.game, hero) == 7
    session.game.attack.battle_segment = BattleSegment.RESOLUTION
    assert effective_force(session.game, hero) == 5


@pytest.mark.parametrize("held", [True, False], ids=["ring_in_hand", "no_ring"])
def test_yamigatai_puts_the_ring_of_earth_into_play_before_her_army_destroys_a_province(held):
    in_hand = [_ring("earth", "ring_of_earth")] if held else []
    cards = [personality("hero", force=3), personality("guard", owner=P2)]
    session = combat_segment(cards, {"hero": 0}, {}, in_hand=in_hand)
    attached(session.game, _yamigatai(), "hero")

    _pass_out_the_segments(session)

    game = session.game
    assert ZoneKey(P2, ZoneRole.PROVINCE, 0) not in game.table.zones
    in_play = {card.id for card in game.table.battlefield.cards}
    assert ("earth" in in_play) is held


def test_yamigatai_leaves_the_ring_in_hand_when_the_enemy_destroys_her_province():
    cards = [personality("hero", force=1), personality("raider", owner=P2, force=6)]
    held = [_ring("earth", "ring_of_earth")]
    session = combat_segment(cards, {"raider": 0}, {"hero": 0}, attacker=P2, in_hand=held)
    attached(session.game, _yamigatai(), "hero")

    _pass_out_the_segments(session)

    game = session.game
    assert ZoneKey(P1, ZoneRole.PROVINCE, 0) not in game.table.zones
    assert "earth" in {card.id for card in game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards}


# --- Daigotsu Shinobu ---


@pytest.mark.parametrize(
    ("guard_force", "guard_after", "shinobu_force"),
    [(2, "destroyed", 4), (3, "bowed", 3), (4, "standing", 3)],
    ids=["destroys_a_weak_card", "bows_without_destroying", "too_strong_to_bow"],
)
def test_shinobu_fears_at_his_force_and_destroys_a_weak_card_it_bowed(
    guard_force, guard_after, shinobu_force
):
    cards = [
        personality("shinobu", printed_id="daigotsu_shinobu", force=3),
        personality("guard", owner=P2, force=guard_force),
    ]
    session = combat_segment(cards, {"shinobu": 0}, {"guard": 0})
    game = session.game

    session.act(P1, ActivateAbility("shinobu"))
    session.submit(P1, DecisionResponse(("guard",)))
    while game.round.kind is RoundKind.INTERRUPT:
        session.act(game.round.priority, Pass())

    guard = game.table.cards_by_id["guard"]
    observed = (
        "destroyed" if "guard" not in _in_play(session) else "bowed" if guard.bowed else "standing"
    )
    assert observed == guard_after
    assert effective_force(game, game.table.cards_by_id["shinobu"]) == shinobu_force


def test_shinobu_moves_both_honor_thresholds_while_in_play():
    game = two_seat_game()
    put_in_play(game, personality("shinobu", printed_id="daigotsu_shinobu"))

    assert honor_victory_threshold(game) == ruleset.SHATTERED_EMPIRE.honor_victory_at + 2
    assert dishonor_threshold(game) == ruleset.SHATTERED_EMPIRE.dishonor_loss_at - 2


def _in_hand(state: TableState, card: L5RCard) -> L5RCard:
    state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    return card


def _fate_discard_of_table(table: TableState, seat: PlayerId) -> set[str]:
    return {card.id for card in table.zones[ZoneKey(seat, ZoneRole.FATE_DISCARD)].cards}


def _recruited(session, card_id):
    return session.game.table.cards_by_id[card_id] in session.game.table.battlefield.cards


def _in_combat(*terrains: L5RCard) -> EngineSession:
    """P1's ``a`` attacks P2's ``d`` at P2's first Province, 3F against 3F, with ``terrains`` in
    their owners' hands and P1's ``home`` left at home. Paused as the Combat Segment opens, with
    the Defender holding the first opportunity. P2 keeps a second Province, so taking the first
    does not end the game."""
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=P2, index=0)
    province_card(state, "def-prov1", seat=P2, index=1)
    province_card(state, "atk-prov0", seat=P1, index=0)
    put_in_play(state, personality("a", owner=P1, force=3))
    put_in_play(state, personality("d", owner=P2, force=3))
    put_in_play(state, personality("home", owner=P1, force=3))
    for terrain in terrains:
        _in_hand(state, terrain)
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse((assignment_token("a", 0),)))
    session.submit(P2, DecisionResponse((assignment_token("d", 0),)))
    session.submit(P1, DecisionResponse(("0",)))
    _pass_while(session, lambda s: s.game.attack.battle_segment is BattleSegment.ENGAGE)
    return session


def _pass_while(session: EngineSession, still: Callable[[EngineSession], bool]) -> None:
    """Pass with whichever seat holds the opportunity while ``still`` holds.

    Bounded, so a battle that fails to advance fails the test instead of hanging it.
    """
    for _ in range(20):
        if not still(session):
            return
        session.act(session.game.round.priority, Pass())
    raise AssertionError("the battle never advanced")


def _play_terrain(session: EngineSession, seat: PlayerId, card_id: str) -> None:
    session.act(seat, PlayStrategy(card_id))


def test_contentious_terrain_enters_play_at_the_battlefield_in_no_army():
    session = _in_combat(contentious_terrain("ct"))
    session.act(P2, Pass())

    _play_terrain(session, P1, "ct")

    game = session.game
    terrain = game.table.cards_by_id["ct"]
    assert location_of(game.table, terrain).battlefield == 0
    assert (P1, "ct") not in game.attack.battlefields[0].ever_present


def test_contentious_terrain_gives_only_its_players_personalities_there_1_force():
    session = _in_combat(contentious_terrain("ct"))
    session.act(P2, Pass())

    _play_terrain(session, P1, "ct")

    assert army_force(session.game, 0, P1) == 4
    assert army_force(session.game, 0, P2) == 3


def test_contentious_terrain_leaves_its_players_personalities_elsewhere_alone():
    session = _in_combat(contentious_terrain("ct"))
    session.act(P2, Pass())

    _play_terrain(session, P1, "ct")

    home = session.game.table.cards_by_id["home"]
    assert effective_stat(session.game, home, Stat.FORCE) == 3


def test_contentious_terrain_played_by_the_defender_strengthens_the_defending_army():
    session = _in_combat(contentious_terrain("ct", owner=P2))

    _play_terrain(session, P2, "ct")

    assert army_force(session.game, 0, P2) == 4
    assert army_force(session.game, 0, P1) == 3


def test_contentious_terrain_destroys_the_terrain_already_at_the_battlefield():
    session = _in_combat(contentious_terrain("first"), contentious_terrain("second", owner=P2))
    session.act(P2, Pass())
    _play_terrain(session, P1, "first")

    session.act(P2, PlayStrategy("second"))

    table = session.game.table
    assert "first" in _fate_discard_of_table(table, P1)
    assert location_of(table, table.cards_by_id["second"]).battlefield == 0


def test_contentious_terrain_asks_which_terrain_to_destroy_when_there_are_several():
    session = _in_combat(contentious_terrain("ct"))
    table = session.game.table
    for card_id in ("left", "right"):
        terrain_at(table, card_id, battlefield=0, owner=P2)

    session.act(P2, Pass())
    session.act(P1, PlayStrategy("ct"))
    assert isinstance(session.game.pending, ChooseCards)
    session.submit(P1, DecisionResponse(("right",)))

    assert location_of(table, table.cards_by_id["left"]).battlefield == 0
    assert "right" in _fate_discard_of_table(table, P2)
    assert location_of(table, table.cards_by_id["ct"]).battlefield == 0


def test_contentious_terrain_is_discarded_once_its_battle_ends():
    session = _in_combat(contentious_terrain("ct"))
    session.act(P2, Pass())
    _play_terrain(session, P1, "ct")

    _pass_while(session, lambda s: s.game.attack is not None and s.game.attack.current == 0)

    table = session.game.table
    assert "ct" in _fate_discard_of_table(table, P1)
    assert effective_stat(session.game, table.cards_by_id["a"], Stat.FORCE) == 3


def test_a_producers_yield_at_resolution_still_depends_on_what_it_pays_for():
    """Jade Works yields +2 only when paying for a Jade card. Payment resolution recomputes each
    producer's yield, so it has to recompute it against the same target the offer quoted."""
    state = TableState.empty_two_seat()
    state.decks[DeckKey(P1, Side.DYNASTY)].cards = [
        register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="refill",
                printed_id="refill",
                name="R",
                side=Side.DYNASTY,
                owner=P1,
            ),
        )
    ]
    put_in_play(
        state,
        L5RCard.of(
            HoldingPrint,
            id="jw",
            name="Jade Works",
            side=Side.DYNASTY,
            owner=P1,
            printed_id="jade_works",
            gold_production=2,
        ),
    )
    target = register(
        state,
        L5RCard.of(
            HoldingPrint,
            id="jade",
            printed_id="jade",
            name="Jade Thing",
            side=Side.DYNASTY,
            owner=P1,
            gold_cost=4,
            keywords=("Jade",),
        ),
    )
    target.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(target)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province

    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    end_phase(session)
    session.act(P1, ActivateAbility("jade", RECRUIT))
    # The offer quotes 4, base 2 plus the Jade bonus, and bowing it alone must cover the cost.
    pay(session, P1)

    # 4 produced (2 base + 2 Jade bonus) less the 4 spent. Recomputing without the target would
    # yield 2 and leave the seat short, which asserting on the recruit alone would not notice.
    assert session.game.gold[P1] == 0
    assert _recruited(session, "jade")


@pytest.mark.parametrize(
    ("attachment_type", "carried", "offered"),
    [
        (AttachmentType.FOLLOWER, (), False),
        (AttachmentType.ITEM, ("Armor",), False),
        (AttachmentType.ITEM, ("Weapon",), True),
    ],
    ids=["follower", "armor", "weapon"],
)
def test_ogre_bushi_cannot_attach_armor_or_followers(attachment_type, carried, offered):
    game = two_seat_game()
    ogre = put_in_play(game, personality("ogre", printed_id="ogre_bushi"))
    card = attachment("gear", attachment_type=attachment_type, keywords=carried)

    assert may_attach(game, ogre, card) is offered


# --- Suiteiru no Oni ---


def _suiteiru_game(*, victim_chi: int = 3, victim_id: str | None = None, bearers: int = 2):
    """Suiteiru in play beside ``bearers`` other Personalities and the victim his ability destroys.

    ``victim_id`` is the victim's printed id, which only a test putting him at zero Chi needs. He
    has to be one of the prints the Chi Death Rule spares, or the board destroys him before the
    ability can.
    """
    game = two_seat_game()
    token_template(
        game,
        SUITEIRUS_PODLING,
        name="Suiteiru's Podling",
        card_type="Follower",
        keywords=("Nonhuman", "Oni", "Shadowlands"),
        force=1,
    )
    put_in_play(game, personality("suiteiru", printed_id="suiteiru_no_oni", force=5, chi=3))
    put_in_play(game, personality("victim", printed_id=victim_id, chi=victim_chi))
    for index in range(bearers):
        put_in_play(game, personality(f"bearer{index}", force=2, chi=2))
    return EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _followers_on(game, personality_id: str) -> int:
    return len(attachments_of(game, game.table.cards_by_id[personality_id]))


def test_suiteiru_divides_the_followers_as_the_answer_names_them():
    """Chi 3 makes three Podlings, and naming a Personality twice puts two on him: the whole of
    the "attach them to one or more of your Personalities" choice."""
    session = _suiteiru_game()

    session.act(P1, ActivateAbility("suiteiru"))
    session.submit(P1, DecisionResponse(("victim",)))  # the destroy target
    session.submit(P1, DecisionResponse(("bearer0", "bearer0", "bearer1")))

    game = session.game
    assert _followers_on(game, "bearer0") == 2
    assert _followers_on(game, "bearer1") == 1


def test_the_created_followers_are_one_force_oni():
    session = _suiteiru_game()
    session.act(P1, ActivateAbility("suiteiru"))
    session.submit(P1, DecisionResponse(("victim",)))

    session.submit(P1, DecisionResponse(("bearer0",) * 3))

    game = session.game
    podling = attachments_of(game, game.table.cards_by_id["bearer0"])[0]
    assert podling.is_token is True
    assert set(podling.keywords) == {"Nonhuman", "Oni", "Shadowlands"}
    assert unit_force(game, game.table.cards_by_id["bearer0"]) == 5  # 2 printed, +1 per Podling


def test_suiteiru_costs_honor_for_every_follower_created():
    session = _suiteiru_game(victim_chi=4)

    session.act(P1, ActivateAbility("suiteiru"))
    session.submit(P1, DecisionResponse(("victim",)))
    session.submit(P1, DecisionResponse(("bearer0", "bearer0", "bearer1", "bearer1")))

    assert session.game.table.seats[P1].honor == -4


def test_the_destroyed_personality_carries_none_of_what_his_death_creates():
    session = _suiteiru_game()

    session.act(P1, ActivateAbility("suiteiru"))
    session.submit(P1, DecisionResponse(("victim",)))

    assert "victim" not in session.game.pending.candidates


def test_suiteiru_may_take_the_followers_himself():
    """He is a Personality of his controller's like any other, so he is his own legal bearer."""
    session = _suiteiru_game(bearers=0)

    session.act(P1, ActivateAbility("suiteiru"))
    session.submit(P1, DecisionResponse(("victim",)))
    session.submit(P1, DecisionResponse(("suiteiru",) * 3))

    assert _followers_on(session.game, "suiteiru") == 3


def test_a_victim_with_no_chi_creates_nothing_to_divide():
    """Nothing is created, so nothing is asked and no Honor is paid. The destroy is all of it."""
    session = _suiteiru_game(victim_chi=0, victim_id="earthen_golem")

    session.act(P1, ActivateAbility("suiteiru"))
    session.submit(P1, DecisionResponse(("victim",)))

    game = session.game
    assert game.pending is None
    assert game.table.seats[P1].honor == 0
    assert "victim" not in {card.id for card in game.table.battlefield.cards}


def test_destroying_the_last_bearer_asks_nothing():
    """Suiteiru alone on the board and targeting himself leaves the Followers nowhere to attach, and
    a decision with no candidate could never be answered."""
    game = two_seat_game()
    token_template(
        game,
        SUITEIRUS_PODLING,
        name="Suiteiru's Podling",
        card_type="Follower",
        keywords=("Nonhuman", "Oni", "Shadowlands"),
        force=1,
    )
    put_in_play(game, personality("suiteiru", printed_id="suiteiru_no_oni", force=5, chi=3))
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("suiteiru"))
    session.submit(P1, DecisionResponse(("suiteiru",)))

    assert session.game.pending is None
    assert session.game.table.seats[P1].honor == 0


def test_suiteiru_replays_to_the_same_board():
    session = _suiteiru_game()
    session.act(P1, ActivateAbility("suiteiru"))
    session.submit(P1, DecisionResponse(("victim",)))
    session.submit(P1, DecisionResponse(("bearer0", "bearer1", "bearer1")))

    assert replay(session.log).table == session.game.table


def test_the_count_follows_the_victims_chi_as_it_stands():
    """ "Equal to their Chi" reads the board, so a Personality carrying a Chi penalty when he is
    destroyed makes that many fewer Followers, and costs that much less Honor."""
    session = _suiteiru_game()
    session.game.ongoing.append(
        Modifier("penalty", "victim", Stat.CHI, -1, Duration.UNTIL_END_OF_TURN)
    )

    session.act(P1, ActivateAbility("suiteiru"))
    session.submit(P1, DecisionResponse(("victim",)))
    assert session.game.pending.count == 2  # printed Chi 3, one of it penalised away

    session.submit(P1, DecisionResponse(("bearer0", "bearer1")))

    assert session.game.table.seats[P1].honor == -2


def _farm_game(*, stronghold_production: int = 5, clan: str | None = None):
    """P1's Colonial Farm in play beside a Personality, with a Stronghold that can raise the three
    gold its ability charges."""
    game = two_seat_game()
    token_template(
        game, ASHIGARU, name="Ashigaru", card_type="Follower", keywords=("Ashigaru",), force=1
    )
    put_in_play(game, stronghold(P1, gold_production=stronghold_production, clan=clan))
    put_in_play(
        game,
        holding("farm", printed_id="colonial_farm", name="Colonial Farm", gold_production=5),
    )
    put_in_play(game, personality("hero", force=2, chi=3))
    return game


def test_colonial_farm_creates_an_ashigaru_on_the_chosen_personality():
    session = EngineSession.start(_farm_game().table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("farm"))
    pay(session, P1)  # bow the Stronghold for the three gold
    session.submit(P1, DecisionResponse(("hero",)))

    game = session.game
    hero = game.table.cards_by_id["hero"]
    ashigaru = attachments_of(game, hero)[0]
    assert ashigaru.name == "Ashigaru"
    assert ashigaru.is_token is True
    assert unit_force(game, hero) == 3  # the Personality's 2, plus the Follower's own 1


def test_colonial_farm_charges_three_gold_before_it_creates_anything():
    session = EngineSession.start(_farm_game().table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("farm"))

    payment = session.game.pending
    assert isinstance(payment, ChoosePayment)
    assert payment.amount == 3
    assert payment.label == "Colonial Farm"  # the prompt names the card, not its id
    assert not attachments_of(session.game, session.game.table.cards_by_id["hero"])


def test_colonial_farm_leaves_the_change_from_its_payment_in_the_pool():
    """The Stronghold makes five for a cost of three: gold produced over a cost stays in the pool
    for the rest of the phase rather than evaporating."""
    session = EngineSession.start(_farm_game().table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("farm"))
    # Named rather than paid through the helper: the leftover is this producer's five less the
    # cost, so the assertion depends on which one bowed.
    session.submit(P1, DecisionResponse(("P1-SH",)))

    assert session.game.gold[P1] == 2


def test_colonial_farm_is_withheld_when_the_seat_cannot_raise_three_gold():
    """The farm has already bowed for its own gold and the Stronghold makes two, so nothing on the
    board reaches three."""
    session = EngineSession.start(
        _farm_game(stronghold_production=2).table, P1, ruleset=ruleset.SHATTERED_EMPIRE
    )
    session.game.table.cards_by_id["farm"].bow()

    assert ActivateAbility("farm") not in session.legal_actions(P1)


def test_a_bowed_farm_is_not_offered_even_when_the_pool_covers_the_cost():
    """Abilities on a bowed card cannot be used (CR, Using Abilities). A farm that bowed for its
    own gold has spent its turn, whatever the seat can still afford."""
    session = EngineSession.start(
        _farm_game(stronghold_production=2).table, P1, ruleset=ruleset.SHATTERED_EMPIRE
    )
    session.game.table.cards_by_id["farm"].bow()
    session.game.add_gold(P1, 3)

    assert ActivateAbility("farm") not in session.legal_actions(P1)


def test_colonial_farm_enters_play_for_one_less_for_a_lion():
    game = _farm_game(clan="Lion")

    assert effective_recruit_discount(game, game.table.cards_by_id["farm"]) == 1


def test_colonial_farm_charges_everyone_else_full_price():
    game = _farm_game(clan="Crab")

    assert effective_recruit_discount(game, game.table.cards_by_id["farm"]) == 0


def test_colonial_farm_replays_to_the_same_board():
    session = EngineSession.start(_farm_game().table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P1, ActivateAbility("farm"))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("hero",)))

    assert replay(session.log).table == session.game.table


# --- Aligned with the Elements ---


def _plain_ring() -> L5RCard:
    return L5RCard.of(
        RingPrint, id="ring", printed_id="ring", name="Ring", side=Side.FATE, owner=P1
    )


def _way_of_the_dragon() -> L5RCard:
    return L5RCard.of(
        ActionPrint,
        id="ring",
        printed_id="way_of_the_dragon_experienced",
        name="Way of the Dragon",
        side=Side.FATE,
        owner=P1,
    )


def _aligned_battle(ring: L5RCard | None = None) -> EngineSession:
    """``ring`` in P1's play, P1's samurai against P2's bare guard and armed guard at the
    battlefield, and Aligned with the Elements in P1's hand."""
    session = combat_segment(
        [
            _plain_ring() if ring is None else ring,
            personality("samurai"),
            personality("guard", owner=P2),
            personality("armed", owner=P2),
        ],
        {"samurai": 0},
        {"guard": 0, "armed": 0},
    )
    table = session.game.table
    attached(table, attachment("blade", owner=P2), "armed")
    aligned = L5RCard.of(
        FatePrint,
        id="aligned",
        printed_id="aligned_with_the_elements",
        name="Aligned with the Elements",
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
    )
    table.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(table, aligned))
    return session


@pytest.mark.parametrize("make_ring", [_plain_ring, _way_of_the_dragon])
def test_aligned_with_the_elements_bows_your_ring_to_bow_an_enemy_card_without_attachments(
    make_ring,
):
    session = _aligned_battle(make_ring())

    session.act(P1, PlayStrategy("aligned", "bow"))
    session.submit(P1, DecisionResponse(("ring",)))
    assert "armed" not in session.game.pending.candidates
    session.submit(P1, DecisionResponse(("guard",)))

    table = session.game.table
    assert table.cards_by_id["ring"].bowed
    assert table.cards_by_id["guard"].bowed


def test_aligned_with_the_elements_straightens_your_bowed_ring_and_an_attachment():
    session = _aligned_battle()
    table = session.game.table
    table.cards_by_id["ring"].bow()
    table.cards_by_id["blade"].bow()

    session.act(P1, PlayStrategy("aligned", "straighten"))
    session.submit(P1, DecisionResponse(("ring",)))
    session.submit(P1, DecisionResponse(("blade",)))

    assert not table.cards_by_id["ring"].bowed
    assert not table.cards_by_id["blade"].bowed


def _blood_of_fu_leng_game(chi: int | None = 3, *, mishime: bool = False) -> EngineSession:
    """P1 holding Blood of Fu Leng and gold enough for the Kharmic cost, with one Personality to hit
    unless ``chi`` is None, which leaves the board empty of them."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("sh", printed_id="plain_stronghold", gold_production=2, owner=P1))
    if mishime:
        put_in_play(
            state, sensei(P1, printed_id="mishime_sensei", keywords=(keywords.SHADOWLANDS,))
        )
    if chi is not None:
        put_in_play(state, personality("shiba", owner=PlayerId.P2, chi=chi))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                FatePrint,
                id="blood",
                name="Blood of Fu Leng",
                printed_id="blood_of_fu_leng",
                side=Side.FATE,
                owner=P1,
                keywords=(keywords.KHARMIC, keywords.MAHO, keywords.SHADOWLANDS),
            ),
        )
    )
    state.decks[DeckKey(P1, Side.FATE)].cards = [register(state, fate_card("P1-fd", P1))]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _kharmic_draw(session: EngineSession) -> None:
    """Take the Kharmic draw on Blood of Fu Leng and pay for it."""
    session.act(P1, ActivateAbility("blood", KHARMIC_DRAW))
    pay(session, P1)


def _kharmic_it_away(session: EngineSession, target: str = "shiba") -> None:
    """Spend Blood of Fu Leng on the Kharmic draw, then point its penalty at ``target``."""
    _kharmic_draw(session)
    asked = session.game.pending
    assert asked is not None and target in asked.candidates
    session.submit(asked.seat, DecisionResponse((target,)))


def test_the_chi_penalty_stops_at_a_minimum_another_card_has_given():
    """A minimum applies on top of the penalties (CR, Calculating Stats), so Uncertainty's floor of
    1 holds however many -1C penalties land on the target."""
    session = _blood_of_fu_leng_game(chi=1)
    session.game.ongoing.append(
        Minimum("uncertainty", "shiba", Stat.CHI, 1, Duration.UNTIL_END_OF_TURN)
    )

    _kharmic_it_away(session)

    target = session.game.table.cards_by_id["shiba"]
    assert effective_chi(session.game, target) == 1
    assert "shiba" in {card.id for card in session.game.table.battlefield.cards}


RANGED_PROBE = "probe_open_ranged_3_an_enemy"


RANGED_ABILITY = Ability(
    timings=(ActionTiming.OPEN,),
    label="Open: Ranged 3 Attack a target enemy Personality",
    cost=no_cost,
    targets=lambda game, node, source: [
        card.id for card in personalities_in_play(game) if card.owner is not source.owner
    ],
    effects=lambda game, node, source, target: [RangedAttack(3, target.id, source.owner)],
)


def _worn_jingasa():
    return attachment(
        "jingasa",
        printed_id="worn_jingasa",
        attachment_type=AttachmentType.ITEM,
        keywords=(keywords.JINGASA,),
    )


def test_worn_jingasa_is_not_offered_once_the_action_targets_another_instead():
    with probe_ability(RANGED_PROBE, RANGED_ABILITY):
        state = TableState.empty_two_seat()
        put_in_play(state, personality("wearer"))
        put_in_play(state, personality("yojimbo", keywords=(keywords.YOJIMBO,)))
        attached(state, _worn_jingasa(), "wearer")
        _strategy(state, "sacrifice", "final_sacrifice", P1)
        put_in_play(state, personality("archer", owner=P2, printed_id=RANGED_PROBE))
        session = EngineSession.start(state, P2, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P2, ActivateAbility("archer"))
        session.submit(P2, DecisionResponse(("wearer",)))
        assert PlayInterrupt("jingasa") in session.legal_actions(P1)

        session.act(P1, PlayInterrupt("sacrifice"))
        session.submit(P1, DecisionResponse(("yojimbo",)))

        assert PlayInterrupt("jingasa") not in session.legal_actions(P1)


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


# --- Dark Ring of the Void (Experienced) ---


def _elemental_ring(
    card_id: str, printed_id: str, element: Element, *, owner: PlayerId = P1
) -> L5RCard:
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
        put_in_play(
            state,
            register(state, _elemental_ring(f"ring{index}", f"ring{index}", element)),
        )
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


def test_shadowlands_ambassador_dishonors_the_personality_he_serves():
    """He prints Force 2 and Chi -1 and reads "This Personality has -1PH". The Force is his own and
    stays with the unit. The Chi and the Honor are both the Personality's."""
    game = two_seat_game()
    hero = put_in_play(game, personality("hero", force=3, chi=2, personal_honor=2))
    attached(
        game,
        attachment(
            "ambassador",
            printed_id="shadowlands_ambassador",
            attachment_type=AttachmentType.FOLLOWER,
            force=2,
            chi_modifier=-1,
        ),
        "hero",
    )

    assert effective_force(game, hero) == 3
    assert effective_chi(game, hero) == 1
    assert effective_personal_honor(game, hero) == 1


def _gorou_with_ambassador_game(*, ambassador=True):
    """Utaku Gorou, whose Open ability costs a bow, with the Ambassador on him to waive it."""
    game = two_seat_game()
    token_template(
        game, CAVALRY_FOLLOWER, name="Cavalry", card_type="Follower", keywords=("Cavalry",), force=1
    )
    put_in_play(
        game,
        personality(
            "gorou", printed_id="utaku_gorou_stablemaster", force=2, chi=2, keywords=("Samurai",)
        ),
    )
    put_in_play(game, personality("bushi", force=3, chi=2, keywords=("Samurai",)))
    if ambassador:
        attached(
            game,
            attachment(
                "ambassador",
                printed_id="shadowlands_ambassador",
                attachment_type=AttachmentType.FOLLOWER,
                force=2,
                chi_modifier=-1,
            ),
            "gorou",
        )
    return EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_paying_a_bow_cost_offers_the_waiver_first():
    session = _gorou_with_ambassador_game()

    session.act(P1, ActivateAbility("gorou"))

    pending = session.game.pending
    assert isinstance(pending, Confirm)
    assert pending.question == "Ignore the cost of bowing gorou?"


def test_taking_the_waiver_leaves_him_standing_and_still_resolves():
    session = _gorou_with_ambassador_game()

    session.act(P1, ActivateAbility("gorou"))
    session.submit(P1, DecisionResponse(("ambassador",)))  # yes: ignore the cost
    session.submit(P1, DecisionResponse(("bushi",)))

    game = session.game
    assert game.table.cards_by_id["gorou"].bowed is False
    assert attachments_of(game, game.table.cards_by_id["bushi"])[0].name == "Cavalry"


def test_declining_the_waiver_pays_the_cost_as_printed():
    session = _gorou_with_ambassador_game()

    session.act(P1, ActivateAbility("gorou"))
    session.submit(P1, DecisionResponse(()))  # no: bow him
    session.submit(P1, DecisionResponse(("bushi",)))

    assert session.game.table.cards_by_id["gorou"].bowed is True


def test_the_waiver_is_offered_once_a_turn():
    """Spent on the first ability, a second bow cost the same turn is charged as printed with
    nothing to ask about. Gorou's own ability is once per turn too, so the cost is built directly."""
    session = _gorou_with_ambassador_game()
    session.act(P1, ActivateAbility("gorou"))
    session.submit(P1, DecisionResponse(("ambassador",)))
    session.submit(P1, DecisionResponse(("bushi",)))
    gorou = session.game.table.cards_by_id["gorou"]
    gorou.unbow()

    assert bow_cost(session.game, gorou) == [Bow("gorou")]


def test_merely_listing_the_action_does_not_spend_the_waiver():
    """A cost is built to decide legality as well as to pay, so looking must not spend the use."""
    session = _gorou_with_ambassador_game()

    session.legal_actions(P1)
    session.legal_actions(P1)
    session.act(P1, ActivateAbility("gorou"))

    assert isinstance(session.game.pending, Confirm)


def test_a_personality_without_the_ambassador_is_asked_nothing():
    session = _gorou_with_ambassador_game(ambassador=False)

    session.act(P1, ActivateAbility("gorou"))

    assert not isinstance(session.game.pending, Confirm)
    assert session.game.table.cards_by_id["gorou"].bowed is True


# --- Tao Defenders ---


def _tao_defenders(*, owner=P1):
    return attachment(
        "defenders",
        owner=owner,
        printed_id="tao_defenders",
        attachment_type=AttachmentType.FOLLOWER,
        force=2,
        gold_cost=4,
        keywords=("Monk",),
    )


def _ring_named(card_id, *, ring_keywords=()):
    return L5RCard.of(
        RingPrint,
        id=card_id,
        printed_id=card_id,
        name=card_id,
        side=Side.FATE,
        owner=P1,
        keywords=ring_keywords,
    )


def test_tao_defenders_return_a_non_shadowlands_ring_to_hand_and_are_destroyed():
    # Way of the Dragon counts as a Ring for actions wherever it is.
    state = TableState.empty_two_seat()
    put_in_play(state, personality("hero"))
    attached(state, _tao_defenders(), "hero")
    discard = state.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)]
    discard.add(register(state, _ring_named("ring_of_water")))
    discard.add(register(state, _ring_named("dark_ring", ring_keywords=(keywords.SHADOWLANDS,))))
    discard.add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="way",
                printed_id="way_of_the_dragon_experienced",
                name="Way of the Dragon",
                side=Side.FATE,
                owner=P1,
            ),
        )
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("defenders"))
    assert session.game.pending.candidates == ("ring_of_water", "way")
    session.submit(P1, DecisionResponse(("ring_of_water",)))

    zones = session.game.table.zones
    assert [card.id for card in zones[ZoneKey(P1, ZoneRole.HAND)].cards] == ["ring_of_water"]
    assert "defenders" in {card.id for card in zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards}


# --- Slanderer ---


def _slanderer_game(*, retinue: tuple[str, ...] = ("Courtier",)) -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(state, holding("slanderer", printed_id="slanderer"))
    put_in_play(state, personality("courtier", keywords=retinue))
    put_in_play(state, personality("enemy", owner=PlayerId.P2))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_slanderer_is_offered_only_while_a_courtier_or_magistrate_is_controlled():
    assert ActivateAbility("slanderer") in _slanderer_game().legal_actions(P1)
    assert ActivateAbility("slanderer") in _slanderer_game(retinue=("Magistrate",)).legal_actions(
        P1
    )
    assert ActivateAbility("slanderer") not in _slanderer_game(retinue=()).legal_actions(P1)


def test_slanderer_bows_to_dishonor_the_target():
    session = _slanderer_game()

    session.act(P1, ActivateAbility("slanderer"))
    session.submit(P1, DecisionResponse(("enemy",)))

    assert session.game.table.cards_by_id["enemy"].dishonorable
    assert session.game.table.cards_by_id["slanderer"].bowed


FIRST = ZoneKey(P1, ZoneRole.PROVINCE, 0)


def _garden_game(printed_id: str = "poorly_placed_garden") -> EngineSession:
    """A Holding face-up in P1's first Province, with gold enough to Recruit it."""
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=P1,
                gold_production=8,
            ),
        ),
    )
    garden = register(
        state,
        holding(
            "garden", printed_id=printed_id, owner=P1, gold_cost=5, keywords=("Fortification",)
        ),
    )
    garden.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(garden)
    state.zones[FIRST] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    session.act(P1, ActivateAbility("garden", RECRUIT))
    pay(session, P1)
    return session


def test_poorly_placed_garden_enters_play_unbowed():
    # Otherwise its bow-cost ability could not be paid the turn it arrives.
    session = _garden_game()

    assert not session.game.table.cards_by_id["garden"].bowed


def test_a_holding_without_that_text_still_enters_play_bowed():
    """The exception is the card's, not every Fortification's."""
    session = _garden_game(printed_id="plain_fortification")

    assert session.game.table.cards_by_id["garden"].bowed


def test_poorly_placed_garden_bows_itself_for_two_honor():
    # Built in play rather than Recruited: the ability is offered in the Action phase, and a
    # Recruit happens in the Dynasty phase after it has closed.
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        register(
            state,
            holding("garden", printed_id="poorly_placed_garden", owner=P1, gold_cost=5),
        ),
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("garden"))

    assert session.game.table.seats[P1].honor == 2
    assert session.game.table.cards_by_id["garden"].bowed


def test_poorly_placed_garden_is_not_offered_on_another_players_turn():
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        register(
            state,
            holding("garden", printed_id="poorly_placed_garden", owner=P1, gold_cost=5),
        ),
    )
    session = EngineSession.start(state, PlayerId.P2, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(PlayerId.P2, Pass())

    assert session.game.round.priority is P1
    assert ActivateAbility("garden") not in session.legal_actions(P1)


def _memorial_game() -> EngineSession:
    """Defensive Memorial face-up in P1's first Province, with gold enough to Recruit it."""
    state = TableState.empty_two_seat()
    put_in_play(
        state,
        register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=P1,
                gold_production=8,
                province_strength=3,
            ),
        ),
    )
    memorial = register(
        state,
        holding(
            "memorial",
            printed_id="defensive_memorial",
            owner=P1,
            gold_cost=2,
            gold_production=2,
            keywords=("Fortification",),
        ),
    )
    memorial.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(memorial)
    state.zones[FIRST] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    return session


def test_defensive_memorial_adds_two_to_the_province_it_defends():
    session = _memorial_game()
    assert effective_province_strength(session.game, FIRST) == 3

    session.act(P1, ActivateAbility("memorial", RECRUIT))
    pay(session, P1)

    assert session.game.table.province_attachments == {"memorial": FIRST}
    assert effective_province_strength(session.game, FIRST) == 5


def test_defensive_memorial_enters_bowed_and_still_produces_its_gold():
    """Its two other lines need no handler: the rulebook bows a Holding entering play, and
    ":bow:: Produce 2 Gold" is the Gold Production it prints."""
    session = _memorial_game()

    session.act(P1, ActivateAbility("memorial", RECRUIT))
    pay(session, P1)

    memorial = session.game.table.cards_by_id["memorial"]
    assert memorial.bowed
    assert effective_gold_production(session.game, memorial) == 2


def _natsuyo_game(*, holds_favor: bool = True) -> GameState:
    """Doji Natsuyo in play, her controller holding the Imperial Favor unless a test says not."""
    state = TableState.empty_two_seat()
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    put_in_play(
        state, register(state, personality("natsuyo", printed_id="doji_natsuyo", gold_cost=5))
    )
    game = GameState.start(state, P1, seed=0, ruleset=ruleset.SHATTERED_EMPIRE)
    if holds_favor:
        TakeFavor(P1).perform(game)
    return game


def _natsuyo_ability(game: GameState):
    natsuyo = game.table.cards_by_id["natsuyo"]
    return natsuyo, ability_for(game, natsuyo, None)


def test_doji_natsuyo_discards_the_favor_to_gain_an_honor():
    """ShE: "Political Open, :bow:, :favor:: Gain 1 Honor." The Favor is half the cost, so it goes
    when the ability is taken and does not pass to anyone."""
    game = _natsuyo_game()
    natsuyo, ability = _natsuyo_ability(game)

    resolve_effects(
        game,
        [
            *ability.cost(game, natsuyo),
            *ability.effects(game, answered_action(game), natsuyo, natsuyo),
        ],
    )

    assert game.table.seats[P1].honor == 1
    assert natsuyo.bowed
    assert game.favor_holder is None


def test_doji_natsuyo_cannot_pay_without_the_favor():
    """Bowing alone does not buy it. Nothing else in play can pay a Favor cost here, so the whole
    cost is unpayable and the ability is never offered."""
    game = _natsuyo_game(holds_favor=False)
    natsuyo, ability = _natsuyo_ability(game)

    assert not can_pay(game, natsuyo, ability.cost)


def test_doji_natsuyo_costs_a_gold_less_against_a_scorpion():
    """ "Natsuyo enters play for :g1: less if another player is Scorpion Clan." """
    game = _natsuyo_game()
    natsuyo = game.table.cards_by_id["natsuyo"]
    put_in_play(game.table, register(game.table, stronghold(PlayerId.P2, clan=ruleset.SCORPION)))

    assert effective_recruit_discount(game, natsuyo) == 1
    assert recruit_cost(game, natsuyo) == 4


def test_doji_natsuyo_is_not_discounted_by_her_own_players_clan():
    """ "another player" excludes a Crane player who is themselves Scorpion (or the only Scorpion at
    the table), so that player pays her in full."""
    game = _natsuyo_game()
    natsuyo = game.table.cards_by_id["natsuyo"]
    put_in_play(game.table, register(game.table, stronghold(P1, clan=ruleset.SCORPION)))
    put_in_play(game.table, register(game.table, stronghold(PlayerId.P2, clan=ruleset.CRANE)))

    assert effective_recruit_discount(game, natsuyo) == 0
    assert recruit_cost(game, natsuyo) == 5


# --- Relentless ---

RELENTLESS_HONOR_PROBE = "probe_focus_effect_gains_honor_beside_relentless"


RELENTLESS_HONOR_GAIN = 3


@contextmanager
def _relentless_duel(*, in_battle: bool):
    """A duel between P1's challenger and P2's rival with Relentless and one plain card in P1's
    hand, fought inside a battle or outside one.

    P2 holds two cards so the alternation reaches P1 twice, since a seat with nothing left to focus
    strikes and ends the focusing for both.
    """
    cards = [
        personality("challenger", owner=P1, chi=3, printed_id=CHALLENGE_PROBE),
        personality("rival", owner=P2, chi=3),
    ]
    held = [
        focus_card("relentless", P1, 2, printed_id="relentless"),
        focus_card("P1-honor", P1, 1, printed_id=RELENTLESS_HONOR_PROBE),
        focus_card("P2-a", P2, 1),
        focus_card("P2-b", P2, 1),
    ]
    honor = [GainHonor(P1, RELENTLESS_HONOR_GAIN)]
    # The shared challenge probe is an Open action, which a Combat Segment does not permit.
    challenge = (
        replace(CHALLENGE_ABILITY, timings=(ActionTiming.BATTLE,))
        if in_battle
        else CHALLENGE_ABILITY
    )
    with (
        probe_ability(CHALLENGE_PROBE, challenge),
        probe_focus_effect(RELENTLESS_HONOR_PROBE, lambda game, card: honor),
    ):
        if in_battle:
            session = combat_segment(cards, {"challenger": 0}, {"rival": 0}, in_hand=held)
        else:
            state = TableState.empty_two_seat()
            for card in cards:
                put_in_play(state, card)
            for card in held:
                state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
            session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P1, ActivateAbility("challenger"))
        session.submit(P1, DecisionResponse(("rival",)))
        session.submit(P2, DecisionResponse((focus_token("P2-a"),)))
        session.submit(P1, DecisionResponse((focus_token("relentless"),)))
        session.submit(P2, DecisionResponse((focus_token("P2-b"),)))
        session.submit(P1, DecisionResponse((focus_token("P1-honor"),)))
        yield session


def test_relentless_ends_a_duel_fought_outside_a_battle_without_resolution():
    with _relentless_duel(in_battle=False) as session:
        # The active player orders the two Focus Effects, and Relentless goes first.
        session.submit(session.game.pending.seat, DecisionResponse(("relentless",)))

        outcome = session.game.duel.outcome
        assert outcome.winners == () and outcome.losers == ()
        assert outcome.totals == {}


def test_the_other_focus_effects_resolve_after_relentless_ends_the_duel():
    # "(Other Focus Effects resolve.)" The duel's remaining steps are dropped by an early exit and
    # the Focus Effects of the revealed cards are not.
    with _relentless_duel(in_battle=False) as session:
        session.submit(session.game.pending.seat, DecisionResponse(("relentless",)))

        assert session.game.table.seats[P1].honor == RELENTLESS_HONOR_GAIN


def test_relentless_does_nothing_to_a_duel_fought_during_a_battle():
    with _relentless_duel(in_battle=True) as session:
        session.submit(session.game.pending.seat, DecisionResponse(("relentless",)))

        outcome = session.game.duel.outcome
        assert outcome.totals == {P1: 3 + 2 + 1, P2: 3 + 1 + 1}
        assert outcome.winners == (P1,) and outcome.losers == (P2,)


def _relentless_battle() -> EngineSession:
    """A battle with P1's bowed Personality opposed by P2's, P1's Follower on hers, a Personality
    of P2's at home, and Relentless in P1's hand."""
    cards = [
        personality("mine", owner=P1, force=3),
        personality("theirs", owner=P2, force=3),
        personality("reserve", owner=P2, force=3),
    ]
    held = [focus_card("relentless_card", P1, 2, printed_id="relentless")]
    session = combat_segment(cards, {"mine": 0}, {"theirs": 0}, in_hand=held)
    follower = attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER)
    attached(session.game, follower, "mine")
    session.game.table.cards_by_id["mine"].bow()
    return session


def test_relentless_straightens_your_card_and_moves_a_force_the_way_you_choose():
    session = _relentless_battle()

    session.act(P1, PlayStrategy("relentless_card"))
    assert set(session.game.pending.candidates) == {"mine", "ashigaru"}
    session.submit(P1, DecisionResponse(("mine",)))
    assert set(session.game.pending.candidates) == {"mine", "theirs", "ashigaru"}
    session.submit(P1, DecisionResponse(("theirs",)))
    pending = session.game.pending
    assert isinstance(pending, ChooseOption)
    session.submit(P1, DecisionResponse((RELENTLESS_WEAKER,)))

    cards = session.game.table.cards_by_id
    assert not cards["mine"].bowed
    assert effective_force(session.game, cards["theirs"]) == 2


def test_relentless_can_strengthen_instead():
    session = _relentless_battle()

    session.act(P1, PlayStrategy("relentless_card"))
    session.submit(P1, DecisionResponse(("mine",)))
    session.submit(P1, DecisionResponse(("mine",)))
    session.submit(P1, DecisionResponse((RELENTLESS_STRONGER,)))

    assert effective_force(session.game, session.game.table.cards_by_id["mine"]) == 4


def test_relentless_is_not_offered_outside_a_battle():
    state = TableState.empty_two_seat()
    put_in_play(state, personality("mine", owner=P1))
    card = focus_card("relentless_card", P1, 2, printed_id="relentless")
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, card))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert PlayStrategy("relentless_card") not in session.legal_actions(P1)


# --- Flashy Technique ---


def _flashy_in_hand(*copies: str) -> EngineSession:
    """P1's Action Phase with ``copies`` of Flashy Technique in hand, a raider to attack with and
    P2's guard to defend with."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("raider", force=3))
    put_in_play(state, personality("guard", owner=P2, force=3))
    for card_id in copies:
        state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
            register(
                state,
                L5RCard.of(
                    ActionPrint,
                    id=card_id,
                    name="Flashy Technique",
                    printed_id="flashy_technique",
                    side=Side.FATE,
                    owner=P1,
                    gold_cost=0,
                ),
            )
        )
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _play(session: EngineSession, card_id: str) -> None:
    session.act(P1, PlayStrategy(card_id))


def _attack_with_the_raider(session: EngineSession) -> None:
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("raider@0",)))
    session.submit(P2, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))


def test_flashy_technique_penalizes_personalities_only_while_they_attack():
    session = _flashy_in_hand("flashy")
    _play(session, "flashy")
    raider = session.game.table.cards_by_id["raider"]
    guard = session.game.table.cards_by_id["guard"]
    assert effective_force(session.game, raider) == 3

    _attack_with_the_raider(session)

    assert effective_force(session.game, raider) == 2
    assert effective_force(session.game, guard) == 3


def test_a_second_flashy_technique_is_legal_and_adds_no_second_penalty():
    session = _flashy_in_hand("first", "second")
    _play(session, "first")
    session.act(P2, Pass())  # the opportunity comes back to P1
    assert PlayStrategy("second") in session.legal_actions(P1)
    _play(session, "second")

    _attack_with_the_raider(session)

    assert effective_force(session.game, session.game.table.cards_by_id["raider"]) == 2


def test_the_limit_resets_with_the_turn():
    session = _flashy_in_hand("first", "second")
    _play(session, "first")
    end_turn(session)
    end_turn(session)
    _play(session, "second")

    _attack_with_the_raider(session)

    assert effective_force(session.game, session.game.table.cards_by_id["raider"]) == 2


# --- Banish All Doubt ---


def _doubt_game(deck: tuple[str, ...] = ("a", "b", "c", "d", "e")) -> EngineSession:
    """P1 holding Banish All Doubt and a Fate deck reading ``deck`` from the top."""
    state = TableState.empty_two_seat()
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                FatePrint,
                id="doubt",
                name="Banish All Doubt",
                printed_id="banish_all_doubt",
                side=Side.FATE,
                owner=P1,
                gold_cost=0,
                keywords=("Tactical",),
            ),
        )
    )
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        register(state, fate_card(card_id, P1)) for card_id in reversed(deck)
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_banish_all_doubt_takes_one_of_four_and_puts_the_rest_on_the_bottom_in_order():
    session = _doubt_game()
    session.act(P1, PlayStrategy("doubt"))
    pending = session.game.pending
    assert isinstance(pending, ChooseCards) and pending.candidates == ("a", "b", "c", "d")
    assert pending.minimum == 1

    session.submit(P1, DecisionResponse(("c",)))
    pending = session.game.pending
    assert isinstance(pending, ArrangeCards) and pending.to_bottom
    assert pending.candidates == ("a", "b", "d")
    session.submit(P1, DecisionResponse(("d", "a", "b")))

    hand = session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert [card.id for card in hand] == ["c"]
    assert _p1_fate_deck_top_first(session) == ["e", "d", "a", "b"]
    assert session.log.replay() == session.game


def test_keeping_the_order_puts_them_on_the_bottom_as_they_were_looked_at():
    session = _doubt_game()
    session.act(P1, PlayStrategy("doubt"))
    session.submit(P1, DecisionResponse(("a",)))
    pending = session.game.pending

    session.submit(P1, DecisionResponse(pending.unchanged))

    assert _p1_fate_deck_top_first(session) == ["e", "b", "c", "d"]


def test_banish_all_doubt_on_an_empty_deck_asks_nothing():
    """A look of nothing is not a question, so the action resolves with no effect at all."""
    session = _doubt_game(deck=())

    session.act(P1, PlayStrategy("doubt"))

    assert session.game.pending is None
    assert session.game.look is None


def test_banish_all_doubt_on_a_single_card_takes_it_with_nothing_left_for_the_bottom():
    session = _doubt_game(deck=("only",))
    session.act(P1, PlayStrategy("doubt"))

    session.submit(P1, DecisionResponse(("only",)))

    assert session.game.pending is None
    assert session.game.look is None
    assert _p1_fate_deck_top_first(session) == []


# --- Cowed by Wisdom ---

MOVE_HOME_PROBE = "probe_battle_move_a_personality_home"


MOVE_HOME = Ability(
    timings=(ActionTiming.BATTLE,),
    label="Battle: move a target Personality home",
    cost=no_cost,
    targets=lambda game, node, source: [card.id for card in personalities_in_play(game)],
    effects=lambda game, node, source, target: [Move(target.id, Location.home(target.owner))],
)


def _cowed(owner: PlayerId) -> L5RCard:
    return L5RCard.of(
        FatePrint,
        id="cowed",
        printed_id="cowed_by_wisdom",
        name="Cowed by Wisdom",
        side=Side.FATE,
        owner=owner,
        gold_cost=0,
    )


def _cowed_battle(*, holder: PlayerId, ring: bool = False) -> EngineSession:
    """P1's raider, whose Battle action moves a target Personality home, against P2's guard at the
    battlefield, with Cowed by Wisdom in ``holder``'s hand. ``ring`` puts a Ring in P1's play."""
    in_play = [
        personality("raider", printed_id=MOVE_HOME_PROBE),
        personality("guard", owner=P2),
    ]
    if ring:
        in_play.append(
            L5RCard.of(
                RingPrint, id="ring", printed_id="ring", name="ring", side=Side.FATE, owner=P1
            )
        )
    session = combat_segment(in_play, {"raider": 0}, {"guard": 0})
    table = session.game.table
    table.zones[ZoneKey(holder, ZoneRole.HAND)].add(register(table, _cowed(holder)))
    return session


def _at_the_battlefield(session: EngineSession, card_id: str) -> bool:
    table = session.game.table
    return location_of(table, table.cards_by_id[card_id]).battlefield == 0


def test_cowed_by_wisdom_negates_an_action_moving_an_enemy_from_the_battlefield():
    with probe_ability(MOVE_HOME_PROBE, MOVE_HOME):
        session = _cowed_battle(holder=P2)
        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("raider",)))

        session.act(P2, PlayInterrupt("cowed"))
        while session.game.pending is not None:
            session.submit(session.game.pending.seat, DecisionResponse(()))

        assert _at_the_battlefield(session, "raider")


def test_cowed_by_wisdom_is_not_offered_against_moving_your_own_personality():
    with probe_ability(MOVE_HOME_PROBE, MOVE_HOME):
        session = _cowed_battle(holder=P2)
        session.act(P1, ActivateAbility("raider"))
        session.submit(P1, DecisionResponse(("guard",)))

        assert PlayInterrupt("cowed") not in session.legal_actions(P2)


@pytest.mark.parametrize(("ring", "performer_bowed"), [(False, True), (True, False)])
def test_cowed_by_wisdom_bows_your_personality_unless_you_control_a_ring(ring, performer_bowed):
    session = _cowed_battle(holder=P1, ring=ring)

    session.act(P1, PlayStrategy("cowed"))
    session.submit(P1, DecisionResponse(("raider",)))
    session.submit(P1, DecisionResponse(("guard",)))

    table = session.game.table
    assert table.cards_by_id["guard"].bowed
    assert table.cards_by_id["raider"].bowed is performer_bowed


def test_flashy_technique_honors_the_duels_winner_whoever_it_is():
    # "This duel's winner", which can be the seat that did not focus it: P1 totals 1 against P2's
    # 3 plus 1.
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        card = focus_card("flashy", P1, 0, printed_id="flashy_technique")
        session = duel_focusing(card, mine_chi=1)

        assert session.game.duel.outcome.winners == (P2,)
        assert session.game.table.seats[P2].honor == 1
        assert session.game.table.seats[P1].honor == 0


def test_flashy_technique_honors_nobody_when_both_personalities_lose():
    # Equal totals that the Duelist tiebreak cannot separate are lost by both, so there is no
    # winner to honor.
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        card = focus_card("flashy", P1, 1, printed_id="flashy_technique")
        session = duel_focusing(card, mine_chi=3)

        assert session.game.duel.outcome.winners == ()
        assert session.game.table.seats[P1].honor == 0
        assert session.game.table.seats[P2].honor == 0


# --- Discretionary Valor ---


def _valor_battle() -> EngineSession:
    """The Combat Segment of P1's attack, the Defender holding the opportunity. P2 defends with
    kakita, keeps an aide home, and holds Discretionary Valor over a one-card Fate deck."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=P2, index=0)
    put_in_play(state, personality("raider", force=3))
    put_in_play(state, personality("kakita", owner=P2, force=2))
    put_in_play(state, personality("aide", owner=P2))
    state.decks[DeckKey(P2, Side.FATE)].cards = [register(state, fate_card("spare", P2))]
    state.zones[ZoneKey(P2, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="valor",
                name="Discretionary Valor",
                printed_id="discretionary_valor",
                side=Side.FATE,
                owner=P2,
                gold_cost=0,
            ),
        )
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("raider@0",)))
    session.submit(P2, DecisionResponse(("kakita@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    while session.game.attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    return session


def test_discretionary_valor_sends_an_opposed_personality_home_for_honor_and_a_card():
    session = _valor_battle()

    session.act(P2, PlayStrategy("valor"))
    assert session.game.pending.candidates == ("kakita",)  # neither the raider nor the aide
    session.submit(P2, DecisionResponse(("kakita",)))

    game = session.game
    assert location_of(game.table, game.table.cards_by_id["kakita"]).is_home
    assert game.table.seats[P2].honor == 1
    assert [card.id for card in game.table.zones[ZoneKey(P2, ZoneRole.HAND)].cards] == ["spare"]


def test_discretionary_valor_bows_the_other_personality():
    # "The other Personality" is the one facing yours, whatever the duel comes to.
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        card = focus_card("valor", P1, 2, printed_id="discretionary_valor")
        session = duel_focusing(card, mine_chi=3)

        cards = session.game.table.cards_by_id
        assert cards["rival"].bowed
        assert not cards["challenger"].bowed


def _brothers(card_id: str = "brothers"):
    return attachment(card_id, printed_id="brothers_in_arms", force=2)


def _city_game(*, in_discard=(), in_deck=()):
    """A board with a Samurai and a non-Samurai, and spare copies salted where the search looks."""
    game = two_seat_game()
    put_in_play(game, personality("samurai", keywords=("Samurai",)))
    put_in_play(game, personality("courtier", keywords=("Courtier",)))
    for card_id in in_discard:
        game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(
            register(game.table, _brothers(card_id))
        )
    for card_id in in_deck:
        game.table.decks[DeckKey(P1, Side.FATE)].cards.append(
            register(game.table, _brothers(card_id))
        )
    return game


def test_brothers_in_arms_only_attaches_to_a_samurai():
    game = _city_game()
    card = _brothers()

    assert may_attach(game, game.table.cards_by_id["samurai"], card) is True
    assert may_attach(game, game.table.cards_by_id["courtier"], card) is False
    assert [target.id for target in equip_targets(game, card)] == ["samurai"]


def test_brothers_in_arms_takes_a_copy_from_the_discard_pile():
    game = _city_game(in_discard=("spare",))
    game.table.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(game.table, _brothers()))

    resolve_effects(game, [AttachCard("brothers", "samurai")])

    assert isinstance(game.pending, ChooseCards)
    assert game.pending.candidates == ("spare",)


def test_brothers_in_arms_reads_the_deck_only_when_the_discard_holds_none():
    """ "Your Fate discard pile, then deck" is an order, not a choice: a discarded copy is never
    passed over in favor of shuffling for one."""
    game = _city_game(in_discard=("spare",), in_deck=("buried",))
    hand = game.table.zones[ZoneKey(P1, ZoneRole.HAND)]
    hand.add(register(game.table, _brothers()))

    resolve_effects(game, [AttachCard("brothers", "samurai")])

    assert game.pending.candidates == ("spare",)


def test_brothers_in_arms_puts_the_copy_it_finds_into_hand():
    game = _city_game(in_deck=("buried",))
    hand = game.table.zones[ZoneKey(P1, ZoneRole.HAND)]
    hand.add(register(game.table, _brothers()))
    resolve_effects(game, [AttachCard("brothers", "samurai")])
    submit(game, DecisionResponse(("buried",)))

    assert game.table.cards_by_id["buried"] in hand.cards


def test_brothers_in_arms_stays_quiet_when_it_did_not_come_from_hand():
    """The trigger reads "from your hand". An effect that attaches a copy off the discard pile must
    not start a chain that refills the discard pile it came from."""
    game = _city_game(in_discard=("spare",))
    discarded = register(game.table, _brothers("fetched"))
    game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(discarded)

    resolve_effects(game, [AttachCard("fetched", "samurai")])

    assert game.pending is None


def test_brothers_in_arms_asks_nothing_when_no_copy_is_left():
    game = _city_game()
    hand = game.table.zones[ZoneKey(P1, ZoneRole.HAND)]
    hand.add(register(game.table, _brothers()))

    resolve_effects(game, [AttachCard("brothers", "samurai")])

    assert game.pending is None


def test_brothers_in_arms_stays_quiet_when_a_different_card_enters_play():
    """The event reaches every copy of a printed id in play, not only the card that arrived. Without
    a self-check an in-play Brothers in Arms fires again each time anything else is Equipped, and
    the player is asked to search for a card they did not play."""
    # Two spares, so one is still fetchable after the first search. Otherwise a re-fire finds
    # nothing and the bug hides behind an empty discard pile.
    game = _city_game(in_discard=("spare", "another"))
    hand = game.table.zones[ZoneKey(P1, ZoneRole.HAND)]
    hand.add(register(game.table, _brothers()))
    resolve_effects(game, [AttachCard("brothers", "samurai")])
    submit(game, DecisionResponse(("spare",)))
    assert game.pending is None

    hand.add(register(game.table, attachment("katana", printed_id="plain_item")))
    resolve_effects(game, [AttachCard("katana", "samurai")])

    assert game.pending is None


# --- Chasing Osano-Wo ---


def _chasing_battle() -> EngineSession:
    """P1's 3F Monk at home, P1's 2F, 4PH samurai at the battlefield against P2's guard, and
    Chasing Osano-Wo in P1's hand."""
    session = combat_segment(
        [
            personality("monk", keywords=(keywords.MONK,), force=3),
            personality("samurai", force=2, personal_honor=4),
            personality("guard", owner=P2),
        ],
        {"samurai": 0},
        {"guard": 0},
    )
    table = session.game.table
    chasing = L5RCard.of(
        FatePrint,
        id="chasing",
        printed_id="chasing_osano_wo",
        name="Chasing Osano-Wo",
        side=Side.FATE,
        owner=P1,
        gold_cost=0,
        keywords=(keywords.KIHO, keywords.THUNDER),
    )
    table.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(table, chasing))
    return session


def test_chasing_osano_wo_bows_a_monk_at_home_and_gives_personal_honor_plus_his_force():
    session = _chasing_battle()

    session.act(P1, PlayStrategy("chasing"))
    session.submit(P1, DecisionResponse(("monk",)))
    assert set(session.game.pending.candidates) == {"samurai", "guard"}
    session.submit(P1, DecisionResponse(("samurai",)))

    table = session.game.table
    assert table.cards_by_id["monk"].bowed
    assert effective_force(session.game, table.cards_by_id["samurai"]) == 2 + 3 + 4


def test_chasing_osano_wo_is_performed_by_a_monk_follower():
    session = _chasing_battle()
    session.game.table.cards_by_id["monk"].bow()
    follower = attachment(
        "follower", attachment_type=AttachmentType.FOLLOWER, force=2, keywords=(keywords.MONK,)
    )
    attached(session.game.table, follower, "samurai")

    session.act(P1, PlayStrategy("chasing"))
    session.submit(P1, DecisionResponse(("follower",)))
    session.submit(P1, DecisionResponse(("samurai",)))

    table = session.game.table
    assert table.cards_by_id["follower"].bowed
    assert effective_force(session.game, table.cards_by_id["samurai"]) == 2 + 2 + 4


def test_chasing_osano_wo_does_not_offer_a_bowed_monk():
    session = _chasing_battle()
    session.game.table.cards_by_id["monk"].bow()

    assert PlayStrategy("chasing") not in session.legal_actions(P1)


def _registered_ring(state, card_id, seat):
    return register(
        state,
        L5RCard.of(
            RingPrint, id=card_id, printed_id=card_id, name=card_id, side=Side.FATE, owner=seat
        ),
    )


def _way_of_the_dragon_edict(card_id):
    return L5RCard.of(
        ActionPrint,
        id=card_id,
        printed_id="way_of_the_dragon_experienced",
        name="Way of the Dragon",
        side=Side.FATE,
        owner=P1,
        keywords=("Edict",),
    )


def _wisdom_game(
    *, p1_deck=("ring1",), p1_discard=(), p2_deck=("ring2",), dynasty=("next-card",)
) -> EngineSession:
    """Wisdom Gained face-up in P1's Province, with Rings salted through each seat's Fate piles.
    ``dynasty`` stocks the Dynasty deck the vacated Province refills from."""
    state = TableState.empty_two_seat()
    province_card(state, "wisdom", printed_id="wisdom_gained", name="Wisdom Gained")
    for card_id in dynasty:
        state.decks[DeckKey(P1, Side.DYNASTY)].cards.append(
            register(state, holding(card_id, owner=P1))
        )
    for card_id in p1_deck:
        state.decks[DeckKey(P1, Side.FATE)].cards.append(_registered_ring(state, card_id, P1))
    for card_id in p1_discard:
        state.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(_registered_ring(state, card_id, P1))
    for card_id in p2_deck:
        state.decks[DeckKey(PlayerId.P2, Side.FATE)].cards.append(
            _registered_ring(state, card_id, PlayerId.P2)
        )
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _hand_of(session, seat):
    return [c.id for c in session.game.table.zones[ZoneKey(seat, ZoneRole.HAND)].cards]


def test_each_seat_is_offered_the_search_before_it_looks():
    """ "each player **may** search," and searching is what costs the shuffle, so the offer comes
    before the deck is read rather than as a way out of the dialog afterwards."""
    session = _wisdom_game()
    session.act(P1, ActivateAbility("wisdom"))

    pending = session.game.pending
    assert isinstance(pending, Confirm) and pending.seat is P1
    assert pending.prompt() == "Search your discard pile and Fate deck for a Ring?"


def test_accepting_the_offer_searches_both_the_deck_and_the_discard():
    session = _wisdom_game(p1_deck=("ring1",), p1_discard=("ring-discarded",))
    session.act(P1, ActivateAbility("wisdom"))
    session.submit(P1, DecisionResponse(("wisdom",)))  # yes

    assert set(session.game.pending.candidates) == {"ring1", "ring-discarded"}


def test_the_search_finds_way_of_the_dragon_in_the_deck_and_the_discard():
    session = _wisdom_game(p1_deck=())
    table = session.game.table
    for card_id, pile in (
        ("dragon-deck", table.decks[DeckKey(P1, Side.FATE)].cards),
        ("dragon-discard", table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards),
    ):
        pile.append(register(table, _way_of_the_dragon_edict(card_id)))
    table.decks[DeckKey(P1, Side.FATE)].cards.append(register(table, fate_card("plain", P1)))

    session.act(P1, ActivateAbility("wisdom"))
    session.submit(P1, DecisionResponse(("wisdom",)))  # yes

    assert set(session.game.pending.candidates) == {"dragon-deck", "dragon-discard"}


def test_declining_passes_the_offer_on_without_touching_the_deck():
    """A seat that declines keeps the order of its deck, because nothing is searched, so nothing
    shuffles."""
    session = _wisdom_game()
    before = [c.id for c in session.game.table.decks[DeckKey(P1, Side.FATE)].cards]
    session.act(P1, ActivateAbility("wisdom"))
    session.submit(P1, DecisionResponse(()))  # no

    assert [c.id for c in session.game.table.decks[DeckKey(P1, Side.FATE)].cards] == before
    assert session.game.pending.seat is PlayerId.P2  # the offer moved on


def test_each_seat_is_offered_in_turn_starting_with_the_controller():
    session = _wisdom_game()
    session.act(P1, ActivateAbility("wisdom"))
    session.submit(P1, DecisionResponse(("wisdom",)))  # P1 accepts
    session.submit(P1, DecisionResponse(("ring1",)))  # and takes

    assert session.game.pending.seat is PlayerId.P2  # now the opponent is offered
    session.submit(PlayerId.P2, DecisionResponse(("wisdom",)))
    session.submit(PlayerId.P2, DecisionResponse(("ring2",)))

    assert session.game.pending is None
    assert _hand_of(session, P1) == ["ring1"]
    assert _hand_of(session, PlayerId.P2) == ["ring2"]


def test_a_seat_with_no_ring_is_not_offered_a_search_it_cannot_make():
    session = _wisdom_game(p1_deck=(), p2_deck=("ring2",))
    session.act(P1, ActivateAbility("wisdom"))

    assert session.game.pending.seat is PlayerId.P2


def test_taking_a_ring_shows_it_and_shuffles_the_deck_it_was_read_from():
    session = _wisdom_game(p1_deck=("ring1", "r2", "r3", "r4", "r5", "r6", "r7", "r8"))
    before = [c.id for c in session.game.table.decks[DeckKey(P1, Side.FATE)].cards]
    session.act(P1, ActivateAbility("wisdom"))
    session.submit(P1, DecisionResponse(("wisdom",)))
    session.submit(P1, DecisionResponse(("ring1",)))

    after = [c.id for c in session.game.table.decks[DeckKey(P1, Side.FATE)].cards]
    assert session.game.table.cards_by_id["ring1"].shown
    assert set(after) == set(before) - {"ring1"}
    assert after != [c for c in before if c != "ring1"]  # re-ordered, not merely shortened


def test_the_opponents_offer_cannot_be_unwound_by_the_controller():
    """Once the offer has passed to the opponent the window is theirs. P1 has nothing in flight."""
    session = _wisdom_game()
    session.act(P1, ActivateAbility("wisdom"))
    session.submit(P1, DecisionResponse(()))

    assert session.abort(P1) is False


def test_the_province_the_event_spent_itself_from_refills():
    """The Event takes its own Province with it when it resolves, and nothing in the card says to
    put a card back, but the Province refills because the board settles short, once the last seat
    has answered the offer that kept it in flight."""
    session = _wisdom_game()
    session.act(P1, ActivateAbility("wisdom"))
    session.submit(P1, DecisionResponse(()))  # P1 declines
    session.submit(PlayerId.P2, DecisionResponse(()))  # and so does P2

    province = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)]
    assert [c.id for c in province.cards] == ["next-card"]
    assert not province.cards[0].face_up


def test_wisdom_gained_replays_to_the_same_state():
    session = _wisdom_game()
    session.act(P1, ActivateAbility("wisdom"))
    session.submit(P1, DecisionResponse(("wisdom",)))
    session.submit(P1, DecisionResponse(("ring1",)))
    assert replay(session.log) == session.game


FATE = DeckKey(P1, Side.FATE)


def _plain_library_game(deck=("a", "b", "c", "d")) -> EngineSession:
    """Plain Library face-up in P1's first Province with gold enough to Recruit it, in the Dynasty
    phase, over a Fate deck reading ``deck`` from the top."""
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P1, gold_production=8))
    library = register(
        state,
        holding(
            "library",
            printed_id="plain_library",
            gold_cost=3,
            gold_production=3,
            keywords=("Expendable", "Fortification", "Library"),
        ),
    )
    library.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(library)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    state.decks[FATE].cards = [
        register(state, fate_card(card_id, P1)) for card_id in reversed(deck)
    ]
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty
    return session


def test_recruiting_plain_library_offers_its_look_as_a_response_rather_than_taking_it():
    """The after-Recruit text is a Response the seat takes or declines, as with Courts of Otosan
    Uchi. Nothing has been looked at until it is taken."""
    session = _plain_library_game()
    session.act(P1, ActivateAbility("library", RECRUIT))

    pay(session, P1)

    assert session.game.table.cards_by_id["library"].bowed
    assert session.game.pending is None
    assert session.game.look is None
    assert ActivateAbility("library") in session.legal_actions(P1)


def _recruit_and_respond(session: EngineSession) -> None:
    session.act(P1, ActivateAbility("library", RECRUIT))
    pay(session, P1)
    session.act(P1, ActivateAbility("library"))


def test_plain_library_looks_at_three_when_taken():
    session = _plain_library_game()

    _recruit_and_respond(session)

    pending = session.game.pending
    assert isinstance(pending, ChooseCards) and pending.candidates == ("a", "b", "c")
    assert pending.minimum == 0 and pending.maximum == 2
    assert session.game.look.card_ids == ("a", "b", "c")


def test_plain_library_places_the_picked_cards_at_the_bottom_in_pick_order():
    session = _plain_library_game()
    _recruit_and_respond(session)

    session.submit(P1, DecisionResponse(("c", "a")))

    assert _p1_fate_deck_top_first(session) == ["b", "d", "c", "a"]
    assert session.game.look is None
    assert session.game.pending is None
    assert session.log.replay() == session.game


def test_plain_library_may_place_nothing():
    session = _plain_library_game()
    _recruit_and_respond(session)

    session.submit(P1, DecisionResponse(()))

    assert _p1_fate_deck_top_first(session) == ["a", "b", "c", "d"]
    assert session.game.look is None


def test_plain_library_is_not_offered_for_an_arrival_no_recruit_brought():
    session = _plain_library_game()
    session.act(P1, ActivateAbility("library", RECRUIT))
    pay(session, P1)

    record_as_done(session.game, EnteredPlay("library"))

    assert ActivateAbility("library") not in session.legal_actions(P1)


def test_plain_library_is_not_offered_after_another_recruit():
    session = _plain_library_game()
    session.act(P1, ActivateAbility("library", RECRUIT))
    pay(session, P1)
    session.act(P1, ActivateAbility("library"))
    session.submit(P1, DecisionResponse(()))

    assert ActivateAbility("library") not in session.legal_actions(P1)


# --- Remote Temple ---


def _remote_temple_game(*deck: L5RCard) -> EngineSession:
    """Remote Temple in P1's play, "held" in P1's hand, and ``deck`` as P1's Fate deck."""
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P1))
    put_in_play(state, register(state, holding("temple", printed_id="remote_temple")))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(state, fate_card("held", P1)))
    state.decks[FATE].cards = [register(state, card) for card in deck]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _way_of_the_dragon_named(card_id: str) -> L5RCard:
    return L5RCard.of(
        ActionPrint,
        id=card_id,
        printed_id="way_of_the_dragon_experienced",
        name="Way of the Dragon",
        side=Side.FATE,
        owner=P1,
    )


def _p1_hand_set(session: EngineSession) -> set[str]:
    return {card.id for card in session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards}


def _discarded(session: EngineSession, role: ZoneRole) -> set[str]:
    return {card.id for card in session.game.table.zones[ZoneKey(P1, role)].cards}


@pytest.mark.parametrize(
    "found",
    [_ring_named("ring"), _way_of_the_dragon_named("ring")],
    ids=["ring", "dragon"],
)
def test_remote_temple_takes_a_ring_then_discards_a_card_and_destroys_itself(found):
    session = _remote_temple_game(fate_card("plain", P1), found)

    session.act(P1, ActivateAbility("temple"))
    assert session.game.pending.candidates == ("ring",)
    session.submit(P1, DecisionResponse(("ring",)))
    session.submit(P1, DecisionResponse(("held",)))

    assert _p1_hand_set(session) == {"ring"}
    assert _discarded(session, ZoneRole.FATE_DISCARD) == {"held"}
    assert _discarded(session, ZoneRole.DYNASTY_DISCARD) == {"temple"}
    assert [card.id for card in session.game.table.decks[FATE].cards] == ["plain"]


def test_remote_temple_finding_no_ring_still_discards_and_destroys_itself():
    session = _remote_temple_game(fate_card("plain", P1))

    session.act(P1, ActivateAbility("temple"))

    assert _p1_hand_set(session) == set()
    assert _discarded(session, ZoneRole.FATE_DISCARD) == {"held"}
    assert _discarded(session, ZoneRole.DYNASTY_DISCARD) == {"temple"}


# --- Goju Kaxt ---


def _kaxt_game(*, clan: str | None = "Scorpion"):
    """Kaxt attached to a Personality, under a Stronghold of ``clan``."""
    game = two_seat_game()
    token_template(
        game,
        KAXT,
        name="Kaxt",
        card_type="Personality",
        keywords=("Ninja", "Unaligned"),
        force=4,
        chi=3,
    )
    put_in_play(game, stronghold(P1, gold_production=5, clan=clan))
    put_in_play(game, personality("host", force=2, chi=3))
    attached(game, attachment("kaxt", printed_id="goju_kaxt", force=2), "host")
    return game


def _returned(game):
    return next(card for card in game.table.battlefield.cards if card.is_token)


def test_goju_kaxt_comes_back_as_a_personality_when_he_is_destroyed():
    game = _kaxt_game()

    resolve_effects(game, [Destroy("kaxt", P1)])

    kaxt = _returned(game)
    assert kaxt.name == "Kaxt"
    assert effective_force(game, kaxt) == 4 and effective_chi(game, kaxt) == 3


def test_the_ninja_who_returns_belongs_to_the_clan_his_controller_plays():
    """ "With your Clan Alignment." The token prints Ninja, which is no alignment at all."""
    game = _kaxt_game(clan="Scorpion")

    resolve_effects(game, [Destroy("kaxt", P1)])

    kaxt = _returned(game)
    assert kaxt.clan == "Scorpion"
    assert card_alignments(game, kaxt) == {ruleset.SCORPION}


def test_an_unaligned_controller_gets_the_ninja_as_printed():
    game = _kaxt_game(clan="Ninja")

    resolve_effects(game, [Destroy("kaxt", P1)])

    assert card_alignments(game, _returned(game)) == set()


def test_kaxt_returns_when_his_personality_takes_him_down_with_him():
    """A unit leaves play together, so the Follower's own destruction is announced either way."""
    game = _kaxt_game()

    resolve_effects(game, [Destroy("host", P1)])

    assert _returned(game).name == "Kaxt"


def test_another_follower_falling_does_not_bring_kaxt_back():
    game = _kaxt_game()
    attached(game, attachment("spear", force=1), "host")

    resolve_effects(game, [Destroy("spear", P1)])

    assert not [card for card in game.table.battlefield.cards if card.is_token]


def _well_prepared_in_combat(*, terrain_owner: PlayerId | None) -> EngineSession:
    """P1's ``a`` attacks P2's ``d``, with Well Prepared in P1's hand and a Terrain at the
    battlefield owned by ``terrain_owner``, or none. Paused in the Combat Segment with P1 holding
    the opportunity."""
    state = TableState.empty_two_seat()
    province_card(state, "def-prov0", seat=P2, index=0)
    province_card(state, "def-prov1", seat=P2, index=1)
    province_card(state, "atk-prov0", seat=P1, index=0)
    put_in_play(state, personality("a", owner=P1, force=3))
    put_in_play(state, personality("d", owner=P2, force=3))
    if terrain_owner is not None:
        terrain_at(state, "ground", battlefield=0, owner=terrain_owner)
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="prepared",
                name="Well Prepared",
                printed_id="well_prepared",
                side=Side.FATE,
                owner=P1,
                gold_cost=0,
            ),
        )
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("a@0",)))
    session.submit(P2, DecisionResponse(("d@0",)))
    session.submit(P1, DecisionResponse(("0",)))
    for _ in range(4):
        if session.game.attack.battle_segment is BattleSegment.COMBAT:
            break
        session.act(session.game.round.priority, Pass())
    else:
        raise AssertionError("the battle never reached its Combat Segment")
    session.act(P2, Pass())
    return session


def _play_well_prepared_on(session: EngineSession, target_id: str) -> None:
    session.act(P1, PlayStrategy("prepared"))
    session.submit(P1, DecisionResponse((target_id,)))


@pytest.mark.parametrize("terrain_owner", [None, P2], ids=["no-terrain", "enemy-terrain"])
def test_well_prepared_is_not_offered_without_a_terrain_of_your_own(terrain_owner):
    session = _well_prepared_in_combat(terrain_owner=terrain_owner)

    assert PlayStrategy("prepared") not in session.legal_actions(P1)


def test_well_prepared_bows_a_standing_target():
    session = _well_prepared_in_combat(terrain_owner=P1)

    _play_well_prepared_on(session, "d")

    assert session.game.table.cards_by_id["d"].bowed


def test_well_prepared_straightens_a_bowed_target():
    session = _well_prepared_in_combat(terrain_owner=P1)
    session.game.table.cards_by_id["d"].bow()

    _play_well_prepared_on(session, "d")

    assert not session.game.table.cards_by_id["d"].bowed


# --- Militia Training Ground ---


def _militia_game(*, gold_production: int = 5):
    """The Grounds in play beside a Personality, under a Stronghold making ``gold_production``."""
    game = two_seat_game()
    token_template(game, MILITIA_RECRUIT, name="Militia Recruit", card_type="Follower", force=0)
    put_in_play(game, stronghold(P1, gold_production=gold_production))
    put_in_play(game, holding("grounds", printed_id="militia_training_ground", name="the Grounds"))
    put_in_play(game, personality("hero", force=2, chi=3))
    return EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_the_grounds_ask_which_way_to_pay_when_both_are_open():
    session = _militia_game()

    session.act(P1, ActivateAbility("grounds"))

    assert isinstance(session.game.pending, Confirm)
    assert session.game.pending.question == "Pay 2 gold instead of bowing the Grounds?"


def test_bowing_the_grounds_equips_a_follower_and_spends_no_gold():
    session = _militia_game()

    session.act(P1, ActivateAbility("grounds"))
    session.submit(P1, DecisionResponse(()))  # no: bow instead
    session.submit(P1, DecisionResponse(("hero",)))

    game = session.game
    assert attachments_of(game, game.table.cards_by_id["hero"])[0].name == "Militia Recruit"
    assert game.table.cards_by_id["grounds"].bowed is True
    assert game.gold[P1] == 0


def test_paying_the_gold_leaves_the_grounds_standing():
    session = _militia_game()

    session.act(P1, ActivateAbility("grounds"))
    session.submit(P1, DecisionResponse(("grounds",)))  # yes: pay instead
    assert isinstance(session.game.pending, ChoosePayment)
    pay(session, P1)  # bow the Stronghold for the gold
    session.submit(P1, DecisionResponse(("hero",)))

    game = session.game
    assert attachments_of(game, game.table.cards_by_id["hero"])[0].name == "Militia Recruit"
    assert game.table.cards_by_id["grounds"].bowed is False
    assert game.gold[P1] == 3  # the Stronghold made five and the Grounds took two


def test_a_bowed_grounds_is_not_offered_even_with_the_gold_to_pay():
    """Abilities on a bowed card cannot be used (CR, Using Abilities), so having another way to
    pay the cost does not reach the ability. A Holding bowed for its gold has spent its turn."""
    session = _militia_game()
    session.game.table.cards_by_id["grounds"].bow()
    session.game.add_gold(P1, 2)

    assert ActivateAbility("grounds") not in session.legal_actions(P1)


def test_a_bowed_grounds_with_no_gold_in_reach_is_not_offered_at_all():
    session = _militia_game(gold_production=1)
    session.game.table.cards_by_id["grounds"].bow()

    assert ActivateAbility("grounds") not in session.legal_actions(P1)


def test_the_grounds_replay_to_the_same_board():
    session = _militia_game()
    session.act(P1, ActivateAbility("grounds"))
    session.submit(P1, DecisionResponse(("grounds",)))
    pay(session, P1)
    session.submit(P1, DecisionResponse(("hero",)))

    assert replay(session.log).table == session.game.table


# --- Final Sacrifice ---


def _sacrifice_session(*, yojimbo_bowed: bool = False) -> EngineSession:
    """P2's probe is bowing P1's courtier, with a Yojimbo beside him and Final Sacrifice in hand."""
    game = two_seat_game()
    put_in_play(game, holding("P2-src", owner=P2, printed_id="bow_then_destroy_probe"))
    put_in_play(game, personality("courtier", keywords=("Courtier",)))
    yojimbo = put_in_play(game, personality("yojimbo", keywords=("Yojimbo",)))
    if yojimbo_bowed:
        yojimbo.bow()
    _strategy(game.table, "sacrifice", "final_sacrifice", P1)
    session = EngineSession.start(game.table, P2, ruleset=ruleset.SHATTERED_EMPIRE)
    session.act(P2, ActivateAbility("P2-src"))
    session.submit(P2, DecisionResponse(("courtier",)))
    return session


def test_final_sacrifice_targets_a_yojimbo_and_the_action_goes_for_him_instead():
    session = _sacrifice_session()
    assert session.game.round.kind is RoundKind.INTERRUPT
    assert session.legal_actions(P1) == [Pass(), PlayInterrupt("sacrifice")]

    session.act(P1, PlayInterrupt("sacrifice"))
    target = session.game.pending
    assert isinstance(target, ChooseInterruptTarget)
    assert target.candidates == ("yojimbo",)
    session.submit(P1, DecisionResponse(("yojimbo",)))

    assert session.game.pending is None
    on_the_table = {card.id for card in session.game.table.battlefield.cards}
    assert "courtier" in on_the_table and not session.game.table.cards_by_id["courtier"].bowed
    assert "yojimbo" not in on_the_table
    assert action_targets(answered_action(session.game)) == ("yojimbo",)


def test_final_sacrifice_is_not_offered_when_no_yojimbo_is_a_legal_target():
    # "If legal": the probe targets an unbowed Personality, so a bowed Yojimbo cannot take the
    # courtier's place and the Interrupt is not offered.
    session = _sacrifice_session(yojimbo_bowed=True)

    assert session.game.round.kind is not RoundKind.INTERRUPT
    assert "courtier" not in {card.id for card in session.game.table.battlefield.cards}


def test_final_sacrifice_answers_the_targeting_and_not_what_the_action_then_does():
    game = two_seat_game()
    put_in_play(game, holding("P2-src", owner=P2, printed_id="bow_then_destroy_probe"))
    put_in_play(game, personality("courtier", keywords=("Courtier",)))
    put_in_play(game, personality("yojimbo", keywords=("Yojimbo",)))
    _strategy(game.table, "sacrifice", "final_sacrifice", P1)
    game.action_record.action = ActivateAbility("P2-src")

    resolve_action_effects(game, [Bow("courtier")])

    assert game.round.kind is not RoundKind.INTERRUPT
    assert game.table.cards_by_id["courtier"].bowed


def test_the_final_sacrifice_game_replays_to_the_same_board():
    session = _sacrifice_session()
    session.act(P1, PlayInterrupt("sacrifice"))
    session.submit(P1, DecisionResponse(("yojimbo",)))

    assert replay(session.log) == session.game


# --- Mahatsu Sensei ---

MAHATSU_DECK = ("fd0", "fd1", "fd2", "fd3", "fd4", "fd5")


def _mahatsu_game(
    *,
    production: int = 4,
    in_discard: tuple[L5RCard, ...] = (),
    in_deck: tuple[L5RCard, ...] = (),
) -> EngineSession:
    """P1's Mahatsu Sensei beside a Stronghold, over a Fate discard pile and a Fate deck."""
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P1, gold_production=production))
    put_in_play(state, sensei(P1, printed_id="mahatsu_sensei", gold_production=-1))
    for card in in_discard:
        state.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(register(state, card))
    state.decks[DeckKey(P1, Side.FATE)].cards = [
        *(register(state, fate_card(card_id, P1)) for card_id in MAHATSU_DECK),
        *(register(state, card) for card in in_deck),
    ]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


@pytest.mark.parametrize(("production", "produced"), [(1, 3), (4, 3), (6, 5)])
def test_mahatsu_sensei_gives_the_stronghold_a_minimum_gold_production_of_three(
    production, produced
):
    session = _mahatsu_game(production=production)
    own = session.game.table.cards_by_id["P1-SH"]

    assert effective_gold_production(session.game, own) == produced


def test_mahatsu_sensei_gives_no_minimum_to_another_seats_stronghold_or_to_a_holding():
    session = _mahatsu_game()
    theirs = put_in_play(session.game, stronghold(P2, gold_production=1))
    farm = put_in_play(session.game, holding("farm", gold_production=1))

    assert effective_gold_production(session.game, theirs) == 1
    assert effective_gold_production(session.game, farm) == 1


def test_mahatsu_sensei_takes_a_ring_from_the_discard_pile_and_leaves_the_deck_unsearched():
    session = _mahatsu_game(
        in_discard=(_ring_card("discarded", P1),), in_deck=(_ring_card("decked", P1),)
    )

    session.act(P1, ActivateAbility("P1-sensei"))
    choice = session.game.pending
    session.submit(P1, DecisionResponse(("discarded",)))

    assert isinstance(choice, ChooseCards) and choice.candidates == ("discarded",)
    assert _hand_ids(session.game) == ["discarded"]
    assert _fate_deck_ids(session, P1) == [*MAHATSU_DECK, "decked"]
    assert session.game.table.cards_by_id["P1-sensei"].bowed
    assert session.game.table.cards_by_id["P1-SH"].bowed


def test_mahatsu_sensei_searches_the_fate_deck_after_finding_nothing_in_the_discard_pile():
    session = _mahatsu_game(
        in_discard=(_ring_card("discarded", P1),), in_deck=(_ring_card("decked", P1),)
    )

    session.act(P1, ActivateAbility("P1-sensei"))
    session.submit(P1, DecisionResponse(()))
    choice = session.game.pending
    session.submit(P1, DecisionResponse(("decked",)))

    assert isinstance(choice, ChooseCards) and choice.candidates == ("decked",)
    assert _hand_ids(session.game) == ["decked"]
    assert sorted(_fate_deck_ids(session, P1)) == sorted(MAHATSU_DECK)
    assert _fate_deck_ids(session, P1) != list(MAHATSU_DECK)


def test_mahatsu_sensei_does_not_find_a_shadowlands_ring():
    tainted = L5RCard.of(
        RingPrint,
        id="tainted",
        printed_id="tainted",
        name="tainted",
        side=Side.FATE,
        owner=P1,
        keywords=(keywords.SHADOWLANDS,),
    )
    session = _mahatsu_game(in_discard=(tainted,))

    session.act(P1, ActivateAbility("P1-sensei"))

    assert session.game.pending is None
    assert _hand_ids(session.game) == []


def test_mahatsu_sensei_needs_its_stronghold_unbowed():
    session = _mahatsu_game()
    session.game.table.cards_by_id["P1-SH"].bow()

    assert ActivateAbility("P1-sensei") not in session.legal_actions(P1)
