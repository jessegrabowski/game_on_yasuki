import pytest
from dataclasses import replace

from yasuki_core import ruleset
from yasuki_core.engine import ops
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.replay.game_log import replay
from yasuki_core.engine.rules import legality
from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.abilities.model import Ability, CardLocation, itself
from yasuki_core.engine.rules.abilities.registry import ability_for
from yasuki_core.engine.rules.battle.records import AttackPhase, BattlefieldInfo
from yasuki_core.engine.rules.battle.resolution import assignable_units
from yasuki_core.engine.rules.board.queries import personalities_in_play
from yasuki_core.engine.rules.cards.rise_of_jigoku import (
    CAVALRY_FOLLOWER,
    KURI_BOW,
    KURI_BURN,
    KURI_HOME,
    MISHIMES_ONI,
)
from yasuki_core.engine.rules.effects import (
    Destroy,
    Discard,
    GainHonor,
    GrantKeyword,
    GrantModifier,
    PayGold,
    RangedAttack,
)
from yasuki_core.engine.rules.gold.production import effective_gold_production
from yasuki_core.engine.rules.rulebook.equip import may_attach
from yasuki_core.engine.rules.rulebook.kharmic import KHARMIC_DRAW
from yasuki_core.engine.rules.rulebook.recruit import RECRUIT, may_be_recruited
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.stats.card_values import (
    effective_chi,
    effective_force,
    effective_province_strength,
)
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords as keywords_of
from yasuki_core.engine.rules.triggers import (
    action_did,
    answered_action,
    begin_action,
    resolve_effects,
)
from yasuki_core.engine.rules.turn.structure import (
    ActionRound,
    BATTLE_SEGMENT_TIMINGS,
    INTERRUPT_TIMINGS,
    RoundKind,
)
from yasuki_core.engine.rules.units.membership import attached_to, attachments_of
from yasuki_core.engine.rules.vocabulary.game_events import Destroyed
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
    ChooseAbilityTarget,
    ChooseCards,
    ChooseOption,
    ChoosePayment,
    Confirm,
    DecisionResponse,
    focus_token,
)
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Modifier, Stat
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import (
    DeckKey,
    Location,
    TableState,
    ZoneKey,
    ZoneRole,
    controller_of,
    location_of,
)
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import AttachmentType, Side
from yasuki_core.game_pieces.prints import (
    ActionPrint,
    AttachmentPrint,
    FatePrint,
    HoldingPrint,
    RingPrint,
    SenseiPrint,
    StrongholdPrint,
)

from tests.yasuki_core.engine.builders import (
    attached,
    attachment,
    combat_segment,
    end_phase,
    end_turn,
    fate_card,
    focus_card,
    holding,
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
from tests.yasuki_core.engine.rules.conftest import probe_ability
from tests.yasuki_core.engine.rules.duel.conftest import CHALLENGE_ABILITY, CHALLENGE_PROBE


P1 = PlayerId.P1


P2 = PlayerId.P2


def _rural_market_game(wealth=1):
    state = TableState.empty_two_seat()
    counters = {"wealth": wealth} if wealth else {}
    put_in_play(
        state,
        holding("rm", printed_id="rural_market", keywords=("Farm", "Market"), counters=counters),
    )
    put_in_play(
        state, holding("bf", printed_id="plain_farm", keywords=("Farm",), gold_production=2)
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.game.table.cards_by_id["bf"].bow()  # bow after the start-of-turn straighten
    return session


# --- Hida Zaiberu (Experienced) ---


def _zaiberu_game(*others: L5RCard) -> EngineSession:
    """Zaiberu at 6F in play for P1, with ``others`` alongside him."""
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, stronghold(P1)))
    put_in_play(
        state, personality("zaiberu", printed_id="hida_zaiberu_experienced", force=6, chi=3)
    )
    for card in others:
        put_in_play(state, register(state, card))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_zaiberu_bows_two_personalities_under_his_total_force():
    session = _zaiberu_game(
        personality("small", force=2, owner=P2), personality("other", force=3, owner=P2)
    )

    session.act(P1, ActivateAbility("zaiberu"))
    session.submit(P1, DecisionResponse(("small", "other")))

    cards = session.game.table.cards_by_id
    assert cards["small"].bowed and cards["other"].bowed
    assert cards["zaiberu"].bowed  # the cost


def test_zaiberu_will_not_bow_a_pair_whose_total_force_reaches_his():
    session = _zaiberu_game(
        personality("small", force=2, owner=P2), personality("big", force=4, owner=P2)
    )

    session.act(P1, ActivateAbility("zaiberu"))

    pending = session.game.pending
    assert pending.accepts(DecisionResponse(("small", "big"))) is False
    assert pending.selectable(DecisionResponse(("small",))) == ("small",)


def test_zaiberu_counts_the_force_picked_so_far_in_his_prompt():
    session = _zaiberu_game(
        personality("small", force=2, owner=P2), personality("other", force=3, owner=P2)
    )

    session.act(P1, ActivateAbility("zaiberu"))

    pending = session.game.pending
    assert pending.prompt().endswith("(Selected 0F/5F)")
    assert pending.prompt(DecisionResponse(("small",))).endswith("(Selected 2F/5F)")


def test_zaiberu_does_not_offer_a_personality_whose_own_force_breaks_the_total():
    session = _zaiberu_game(
        personality("small", force=2, owner=P2), personality("huge", force=9, owner=P2)
    )

    session.act(P1, ActivateAbility("zaiberu"))

    # Zaiberu himself is left out the same way: his Force is never under his own.
    assert set(session.game.pending.candidates) == {"small"}


def test_zaiberu_straightens_for_a_single_target_under_half_his_force():
    session = _zaiberu_game(personality("small", force=2, owner=P2))

    session.act(P1, ActivateAbility("zaiberu"))
    session.submit(P1, DecisionResponse(("small",)))

    cards = session.game.table.cards_by_id
    assert cards["small"].bowed
    assert not cards["zaiberu"].bowed


def test_zaiberu_stays_bowed_for_a_single_target_at_half_his_force():
    session = _zaiberu_game(personality("half", force=3, owner=P2))

    session.act(P1, ActivateAbility("zaiberu"))
    session.submit(P1, DecisionResponse(("half",)))

    assert session.game.table.cards_by_id["zaiberu"].bowed


def test_zaiberu_is_not_offered_with_nothing_his_force_reaches():
    session = _zaiberu_game(personality("huge", force=9, owner=P2))

    assert ActivateAbility("zaiberu") not in session.legal_actions(P1)


def test_rural_market_pays_itself_for_another_farm_going_down():
    game = two_seat_game()
    market = put_in_play(
        game, holding("rm", printed_id="rural_market", keywords=("Farm", "Market"))
    )
    other = put_in_play(game, holding("bf", printed_id="plain_farm", keywords=("Farm",)))

    resolve_effects(game, [Destroy(other.id, P1)])

    assert market.counters == {"wealth": 1}


def test_rural_market_pays_itself_nothing_for_its_own_destruction():
    """It carries Farm itself and now hears its own destruction announced, but the token would land
    on a Holding already in the discard, which can hold none (CR, Tokens)."""
    game = two_seat_game()
    market = put_in_play(
        game, holding("rm", printed_id="rural_market", keywords=("Farm", "Market"))
    )

    resolve_effects(game, [Destroy(market.id, P1)])

    assert market.counters == {}


def test_rural_market_spends_a_wealth_token_to_straighten_a_farm():
    session = _rural_market_game(wealth=1)
    session.act(P1, ActivateAbility("rm"))
    session.submit(P1, DecisionResponse(("bf",)))

    table = session.game.table
    assert not table.cards_by_id["bf"].bowed  # straightened
    assert table.cards_by_id["rm"].counters.get("wealth", 0) == 0  # the token was spent


def test_rural_market_is_not_activatable_without_a_wealth_token():
    session = _rural_market_game(wealth=0)
    assert ActivateAbility("rm") not in session.legal_actions(P1)


def _harvested_game(other_farms: int = 2) -> EngineSession:
    state = TableState.empty_two_seat()
    put_in_play(
        state, holding("hl", printed_id="harvested_land", keywords=("Farm",), gold_production=2)
    )
    for i in range(other_farms):
        put_in_play(
            state, holding(f"f{i}", printed_id="plain_farm", keywords=("Farm",), gold_production=2)
        )
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def test_harvested_land_destroys_itself_to_boost_your_other_farms():
    session = _harvested_game(other_farms=2)
    session.act(P1, ActivateAbility("hl"))

    table = session.game.table
    assert session.game.pending is None  # untargeted: it hits every other Farm, no choice
    assert "hl" in {c.id for c in table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)].cards}
    assert effective_gold_production(session.game, table.cards_by_id["f0"]) == 3  # base 2 + 1
    assert effective_gold_production(session.game, table.cards_by_id["f1"]) == 3


def test_harvested_land_is_not_offered_without_another_farm():
    session = _harvested_game(other_farms=0)
    assert ActivateAbility("hl") not in session.legal_actions(P1)


def test_harvested_land_boost_expires_at_end_of_turn():
    session = _harvested_game(other_farms=1)
    session.act(P1, ActivateAbility("hl"))
    assert effective_gold_production(session.game, session.game.table.cards_by_id["f0"]) == 3

    for _ in range(3):  # end P1's turn. The boost outlives its destroyed source but not the turn
        end_phase(session)
    assert effective_gold_production(session.game, session.game.table.cards_by_id["f0"]) == 2


def test_harvested_land_activation_replays_to_the_same_state():
    session = _harvested_game(other_farms=2)
    session.act(P1, ActivateAbility("hl"))
    assert replay(session.log) == session.game


def _modest_farm_game(
    *,
    target_keywords=(),
    target_cost=2,
    with_producer=True,
    producer_gp=8,
    target_printed_id="plain_holding",
    extra_in_play=(),
):
    """An Action-phase session: P1's Modest Farm and a face-up Holding in a province to recruit
    through Modest Farm's ability. With ``with_producer`` a gold Holding of ``producer_gp`` yield is
    also in play to pay the recruit. Without it, only Modest Farm's own (forfeited) production
    remains."""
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
    if with_producer:
        put_in_play(
            state,
            L5RCard.of(
                HoldingPrint,
                id="SH",
                printed_id="SH",
                name="SH",
                side=Side.DYNASTY,
                owner=P1,
                gold_production=producer_gp,
            ),
        )
    put_in_play(
        state,
        L5RCard.of(
            HoldingPrint,
            id="mf",
            name="Modest Farm",
            side=Side.DYNASTY,
            owner=P1,
            printed_id="modest_farm",
            keywords=("Farm",),
            gold_production=1,
        ),
    )
    target = register(
        state,
        L5RCard.of(
            HoldingPrint,
            id="target",
            name="Target",
            side=Side.DYNASTY,
            owner=P1,
            printed_id=target_printed_id,
            keywords=target_keywords,
            gold_cost=target_cost,
            gold_production=2,
        ),
    )
    target.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(target)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    for card in extra_in_play:
        put_in_play(state, card)
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)  # Action phase


def _drive_to_straighten_choice(session):
    session.act(P1, ActivateAbility("mf"))
    pending = session.game.pending
    assert isinstance(pending, ChooseAbilityTarget) and pending.candidates == ("target",)
    session.submit(P1, DecisionResponse(("target",)))
    pending = session.game.pending
    assert isinstance(pending, ChoosePayment) and pending.amount == 2  # X = the target's cost
    pay(session, P1)
    pending = session.game.pending
    # Asked as a question naming both cards, not as a card to click on the board.
    assert isinstance(pending, Confirm)
    assert pending.prompt() == "Destroy Modest Farm to straighten Target?"
    assert pending.candidates == ("mf",)  # answering yes returns them; no returns none


def test_modest_farm_is_activatable_with_a_province_holding():
    session = _modest_farm_game()
    assert ActivateAbility("mf") in session.legal_actions(P1)


def test_modest_farm_is_not_activatable_while_bowed():
    session = _modest_farm_game()
    session.game.table.cards_by_id["mf"].bow()
    assert ActivateAbility("mf") not in session.legal_actions(P1)


def test_modest_farm_is_not_offered_when_no_target_is_affordable():
    # Modest Farm's cost is paying the target's recruit cost; with no producer to cover it (Modest
    # Farm bows itself out of the pool), the ability must not be offered. Else the recruit would
    # wedge at an unpayable payment.
    session = _modest_farm_game(target_cost=3, with_producer=False)
    assert ActivateAbility("mf") not in session.legal_actions(P1)


def test_modest_farm_does_not_count_its_own_forfeited_production_as_affordability():
    # Producer gp2 + Modest Farm gp1 covers a cost-3 target only if Modest Farm's own yield counts,
    # but Modest Farm bows itself as the cost, so it cannot. The ability must not be offered.
    session = _modest_farm_game(target_cost=3, producer_gp=2)
    assert ActivateAbility("mf") not in session.legal_actions(P1)


def test_modest_farm_destroys_itself_to_recruit_the_target_unbowed():
    session = _modest_farm_game(target_keywords=("Farm",))
    _drive_to_straighten_choice(session)
    session.submit(P1, DecisionResponse(("mf",)))  # sacrifice Modest Farm

    table = session.game.table
    assert table.cards_by_id["target"] in table.battlefield.cards
    assert not table.cards_by_id["target"].bowed  # straightened by the sacrifice
    discard = table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)]
    assert "mf" in {c.id for c in discard.cards}  # Modest Farm destroyed


def test_modest_farm_can_be_kept_leaving_the_recruit_bowed():
    session = _modest_farm_game()
    _drive_to_straighten_choice(session)
    session.submit(P1, DecisionResponse(()))  # decline the sacrifice

    table = session.game.table
    assert table.cards_by_id["target"].bowed  # recruits enter bowed
    mf = table.cards_by_id["mf"]
    assert mf in table.battlefield.cards and mf.bowed  # Modest Farm kept, still bowed by its cost


def test_modest_farm_offers_the_sacrifice_once_the_recruit_has_refilled_its_province():
    session = _modest_farm_game()

    _drive_to_straighten_choice(session)

    province = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)]
    assert [card.id for card in province.cards] == ["refill"]


def test_modest_farm_grants_a_farm_target_renew_refilling_its_province_face_up():
    session = _modest_farm_game(target_keywords=("Farm",))
    _drive_to_straighten_choice(session)
    session.submit(P1, DecisionResponse(()))

    refill = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)].cards[-1]
    assert refill.face_up  # Renew granted to the Farm target


def test_modest_farm_does_not_grant_renew_to_a_non_farm_target():
    session = _modest_farm_game(target_keywords=("Market",))
    _drive_to_straighten_choice(session)
    session.submit(P1, DecisionResponse(()))

    refill = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)].cards[-1]
    assert not refill.face_up  # no Renew for a non-Farm target


def test_modest_farm_activation_replays_to_the_same_state():
    session = _modest_farm_game(target_keywords=("Farm",))
    _drive_to_straighten_choice(session)
    session.submit(P1, DecisionResponse(("mf",)))
    assert replay(session.log) == session.game


def test_recruiting_a_renew_keyword_card_refills_its_province_face_up():
    # The general Renew rule: a normally-recruited card with the Renew keyword refills face-up.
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
    renewer = register(
        state,
        L5RCard.of(
            HoldingPrint,
            id="warrens",
            printed_id="warrens",
            name="W",
            side=Side.DYNASTY,
            owner=P1,
            keywords=("Renew",),
            gold_cost=1,
        ),
    )
    renewer.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(renewer)
    state.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty

    session.act(P1, ActivateAbility("warrens", RECRUIT))
    pay(session, P1)
    refill = session.game.table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)].cards[-1]
    assert refill.face_up


def test_backing_out_of_modest_farm_unwinds_the_bow_it_already_paid():
    """The cost is paid before the target is chosen, so backing out at any later step has to undo
    it. Leaving the Farm bowed charged the seat for an ability that never resolved."""
    session = _modest_farm_game()
    session.act(P1, ActivateAbility("mf"))
    session.submit(P1, DecisionResponse(("target",)))  # past the target, into the payment
    assert session.game.table.cards_by_id["mf"].bowed

    session.cancel(P1)

    assert not session.game.table.cards_by_id["mf"].bowed
    assert session.game.pending is None
    assert ActivateAbility("mf") in session.legal_actions(P1)  # and it can be announced again


def test_backing_out_leaves_no_half_resolved_cascade_behind():
    """The deferred question outlived a cancelled payment and fired on the next action, offering to
    destroy the Farm to straighten a card that was never recruited."""
    session = _modest_farm_game()
    session.act(P1, ActivateAbility("mf"))
    session.submit(P1, DecisionResponse(("target",)))
    session.cancel(P1)

    assert session.game.stack == []
    session.act(P1, Pass())
    assert session.game.pending is None


def test_backing_out_of_the_first_step_unwinds_it_too():
    session = _modest_farm_game()
    session.act(P1, ActivateAbility("mf"))
    session.cancel(P1)  # at the target choice, before anything was picked

    assert not session.game.table.cards_by_id["mf"].bowed
    assert "target" not in {c.id for c in session.game.table.battlefield.cards}


@pytest.mark.parametrize(
    ("attachment_type", "offered"),
    [(AttachmentType.FOLLOWER, False), (AttachmentType.ITEM, True)],
    ids=["follower", "item"],
)
def test_zaiberu_will_not_attach_followers(attachment_type, offered):
    game = two_seat_game()
    zaiberu = put_in_play(game, personality("zaiberu", printed_id="hida_zaiberu_experienced"))
    card = attachment("recruit", attachment_type=attachment_type)

    assert may_attach(game, zaiberu, card) is offered


# --- Mishime Sensei ---


def _mishime_game(*, chi=3, stronghold_production=6, in_hand=(), in_play=()):
    """P1's Mishime Sensei in play with a Personality to feed it and a Stronghold that can raise
    what the ability charges."""
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(P1, gold_production=stronghold_production))
    put_in_play(
        state,
        L5RCard.of(
            SenseiPrint,
            id="sensei",
            name="Mishime Sensei",
            side=Side.FATE,
            owner=P1,
            printed_id="mishime_sensei",
            keywords=("Spider Clan", keywords.MAHO, keywords.SHADOWLANDS),
        ),
    )
    put_in_play(state, personality("victim", force=1, chi=chi))
    for card in in_play:
        put_in_play(state, card)
    for card in in_hand:
        register(state, card)
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(card)
    token_template(
        state,
        MISHIMES_ONI,
        name="Mishime's Oni",
        card_type="Personality",
        keywords=("Shadowlands", "Nonhuman", "Oni"),
        chi=2,
    )
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _summon_oni(session, *, destroy: bool):
    """Run the whole ability: pay, pick the Personality, then answer the destroy question."""
    session.act(P1, ActivateAbility("sensei"))
    pay(session, P1)  # bow the Stronghold for the five gold
    session.submit(P1, DecisionResponse(("victim",)))
    session.submit(P1, DecisionResponse(("victim",) if destroy else ()))
    return next(card for card in session.game.table.battlefield.cards if card.is_token)


def test_the_oni_takes_its_force_from_the_personality_it_was_made_from():
    """The token prints its Force as "*". Only the card creating it knows the number."""
    session = _mishime_game(chi=4)

    oni = _summon_oni(session, destroy=True)

    assert oni.name == "Mishime's Oni"
    assert effective_force(session.game, oni) == 4
    assert effective_chi(session.game, oni) == 2  # printed on the token, not copied


def test_destroying_the_personality_keeps_the_oni_past_the_turn():
    session = _mishime_game(chi=4)

    oni = _summon_oni(session, destroy=True)
    discard = session.game.table.zones[ZoneKey(P1, ZoneRole.DYNASTY_DISCARD)]
    assert [card.id for card in discard.cards] == ["victim"]
    end_turn(session)

    assert oni.id in session.game.table.cards_by_id


def test_sparing_the_personality_lends_the_oni_for_one_turn():
    """ "Banish it unless you destroyed the target": the Personality lives, bowed, and the Oni goes
    before the turn it arrived in ends."""
    session = _mishime_game(chi=4)

    oni = _summon_oni(session, destroy=False)
    assert session.game.table.cards_by_id["victim"].bowed is True
    end_turn(session)

    assert oni.id not in session.game.table.cards_by_id
    assert session.game.table.cards_by_id["victim"] in session.game.table.battlefield.cards


def test_the_oni_copies_the_chi_the_target_has_rather_than_the_chi_he_prints():
    """ "Force equal to the target's Chi" is his Chi as the board has it, so a Personality
    carrying a Chi bonus makes a bigger Oni than his printed line would."""
    session = _mishime_game(chi=3)
    session.game.ongoing.append(
        Modifier("sensei", "victim", Stat.CHI, 2, Duration.WHILE_SOURCE_IN_PLAY)
    )

    oni = _summon_oni(session, destroy=True)

    assert effective_force(session.game, oni) == 5


def test_mishimes_own_maho_ability_costs_two_less_for_his_shadowlands():
    """The Maho icon beside his title makes his own ability a Maho action (ShE datasheet, Iconised
    Keywords)."""
    assert ActivateAbility("sensei") in _mishime_game(stronghold_production=3).legal_actions(P1)
    assert ActivateAbility("sensei") not in _mishime_game(stronghold_production=2).legal_actions(P1)


def test_each_other_player_with_a_shadowlands_card_takes_two_more_gold_off():
    oni = personality("oni", owner=P2, keywords=(keywords.SHADOWLANDS,))
    session = _mishime_game(stronghold_production=1, in_play=(oni,))

    assert ActivateAbility("sensei") in session.legal_actions(P1)


def test_mishime_takes_two_gold_off_a_spell_but_not_off_a_maho_item():
    """Equip is a player ability, so a Maho Item's keyword does not make Equipping it a Maho action
    (CR, Player Abilities and Traits)."""
    shugenja = personality("shugenja", keywords=(keywords.SHUGENJA,))
    spell = attachment("spell", attachment_type=AttachmentType.SPELL, gold_cost=3)
    item = attachment("item", gold_cost=3, keywords=(keywords.MAHO,))
    session = _mishime_game(stronghold_production=1, in_play=(shugenja,), in_hand=(spell, item))

    legal = session.legal_actions(P1)

    assert Equip("spell") in legal
    assert Equip("item") not in legal


def test_mishime_takes_his_discount_once_from_a_strategy_that_charges_gold_twice():
    card = L5RCard.of(
        ActionPrint,
        id="probe",
        name="probe",
        printed_id="maho_probe",
        side=Side.FATE,
        owner=P1,
        gold_cost=3,
        keywords=(keywords.MAHO,),
    )
    ability = Ability(
        timings=(ActionTiming.OPEN,),
        cost=lambda game, node, source: [PayGold(source.owner, 3, "probe")],
        targets=itself,
        effects=lambda game, node, source, target: [],
        hits_every_target=True,
        located_at=(CardLocation.HAND,),
    )

    with probe_ability("maho_probe", ability):
        session = _mishime_game(in_hand=(card,))
        session.act(P1, PlayStrategy("probe"))
        assert session.game.pending.amount == 1
        session.submit(P1, DecisionResponse(("P1-SH",)))

        assert session.game.pending.amount == 3


@pytest.mark.parametrize(("gold", "offered"), [(3, False), (4, True)])
def test_a_strategy_is_offered_only_when_its_gold_cost_and_its_abilitys_gold_are_both_reachable(
    gold, offered
):
    """Under Mishime the probe charges 1 for its Gold Cost and then 3 for its ability, 4 in all."""
    card = L5RCard.of(
        ActionPrint,
        id="probe",
        name="probe",
        printed_id="maho_probe",
        side=Side.FATE,
        owner=P1,
        gold_cost=3,
        keywords=(keywords.MAHO,),
    )
    ability = Ability(
        timings=(ActionTiming.OPEN,),
        cost=lambda game, node, source: [PayGold(source.owner, 3, "probe")],
        targets=itself,
        effects=lambda game, node, source, target: [],
        hits_every_target=True,
        located_at=(CardLocation.HAND,),
    )

    with probe_ability("maho_probe", ability):
        session = _mishime_game(stronghold_production=gold, in_hand=(card,))

        assert (PlayStrategy("probe") in session.legal_actions(P1)) is offered


@pytest.mark.parametrize(
    ("source_owner", "amount", "change"),
    [(P1, -2, 0), (P2, -2, -2), (None, -2, -2), (P1, 2, 2)],
    ids=["own card's loss", "opponent's card's loss", "rulebook loss", "own card's gain"],
)
def test_mishime_blocks_honor_loss_only_from_his_controllers_own_cards(
    source_owner, amount, change
):
    """A rulebook loss is no card's effect (CR, Dishonorable)."""
    source = personality("source", owner=source_owner) if source_owner else None
    source_id = source.id if source else None
    session = _mishime_game(in_play=(source,) if source else ())
    before = session.game.table.seats[P1].honor

    resolve_effects(session.game, [GainHonor(P1, amount, source_id=source_id)])

    assert session.game.table.seats[P1].honor == before + change


@pytest.mark.parametrize(
    ("with_mishime", "owner", "recruited"),
    [(True, P1, True), (False, P1, False), (True, P2, False)],
    ids=["his controller", "no waiver in play", "the opposing seat"],
)
def test_mishime_waives_an_honor_requirement_only_for_his_own_controller(
    with_mishime, owner, recruited
):
    # "...and may ignore Honor Requirements." Mishime is P1's, and the waiver is read off the
    # board, so it reaches the seat controlling him and nobody else.
    game = _mishime_game().game if with_mishime else two_seat_game()
    game.table.seats[owner].honor = -2
    proud = register(game.table, personality("proud", owner=owner, honor_requirement=5))

    assert may_be_recruited(game, proud) is recruited


def test_mishime_does_not_target_a_bowed_personality():
    session = _mishime_game()
    session.game.table.cards_by_id["victim"].bow()

    assert ActivateAbility("sensei") not in session.legal_actions(P1)


def test_mishime_replays_to_the_same_board():
    session = _mishime_game(chi=4)
    _summon_oni(session, destroy=False)

    assert replay(session.log).table == session.game.table


# --- Ninube Kaede ---


def _kaede_game(
    *, kaede_chi=4, kaede_cost=8, theirs_chi=3, theirs_cost=8, theirs_unique=False
) -> EngineSession:
    """Kaede in play opposite an enemy Personality, with both units' Gold Cost set by the
    Personalities alone."""
    game = two_seat_game()
    put_in_play(
        game,
        personality(
            "kaede",
            printed_id="ninube_kaede",
            name="Ninube Kaede",
            chi=kaede_chi,
            gold_cost=kaede_cost,
        ),
    )
    put_in_play(
        game,
        personality(
            "theirs",
            owner=P2,
            printed_id="hero",
            chi=theirs_chi,
            gold_cost=theirs_cost,
            is_unique=theirs_unique,
        ),
    )
    return EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _take(session: EngineSession) -> None:
    session.act(P1, ActivateAbility("kaede"))
    session.submit(P1, DecisionResponse(("theirs",)))


def test_ninube_kaede_will_not_attach_items():
    session = _kaede_game()
    kaede = session.game.table.cards_by_id["kaede"]

    item = attachment("relic", attachment_type=AttachmentType.ITEM)
    follower = attachment("levy", attachment_type=AttachmentType.FOLLOWER)

    assert may_attach(session.game, kaede, item) is False
    assert may_attach(session.game, kaede, follower) is True


def test_ninube_kaede_trades_control_with_the_seat_she_takes_from():
    session = _kaede_game()

    _take(session)

    table = session.game.table
    assert controller_of(table, table.cards_by_id["theirs"]) is P1
    assert controller_of(table, table.cards_by_id["kaede"]) is P2
    assert table.cards_by_id["theirs"].owner is P2
    assert table.cards_by_id["kaede"].owner is P1


def test_ninube_kaede_returns_both_when_the_turn_ends():
    session = _kaede_game()

    _take(session)
    end_turn(session)

    assert session.game.table.controllers == {}


def test_ninube_kaede_reaches_only_a_personality_with_lower_chi():
    session = _kaede_game(kaede_chi=4, theirs_chi=4)

    assert ActivateAbility("kaede") not in session.legal_actions(P1)


def test_ninube_kaede_reaches_no_costlier_a_unit_than_her_own():
    session = _kaede_game(kaede_cost=8, theirs_cost=9)

    assert ActivateAbility("kaede") not in session.legal_actions(P1)


def test_ninube_kaede_counts_the_followers_on_each_unit():
    session = _kaede_game(kaede_cost=8, theirs_cost=8)
    attached(
        session.game,
        attachment("levy", owner=P2, attachment_type=AttachmentType.FOLLOWER, gold_cost=1),
        "theirs",
    )

    assert ActivateAbility("kaede") not in session.legal_actions(P1)


def test_ninube_kaede_does_not_reach_her_own_seats_personalities():
    session = _kaede_game()
    put_in_play(session.game, personality("mine", owner=P1, chi=2, gold_cost=1))

    session.act(P1, ActivateAbility("kaede"))

    assert session.game.pending.candidates == ("theirs",)


def test_ninube_kaedes_reach_follows_her_chi_as_modified():
    session = _kaede_game(kaede_chi=3, theirs_chi=3)
    resolve_effects(
        session.game,
        [GrantModifier("kaede", "kaede", Stat.CHI, 2, Duration.UNTIL_END_OF_TURN)],
    )

    session.act(P1, ActivateAbility("kaede"))

    assert session.game.pending.candidates == ("theirs",)


def test_a_target_whose_chi_is_modified_out_of_reach_is_spared():
    session = _kaede_game(kaede_chi=4, theirs_chi=3)
    resolve_effects(
        session.game,
        [GrantModifier("theirs", "theirs", Stat.CHI, 1, Duration.UNTIL_END_OF_TURN)],
    )

    assert ActivateAbility("kaede") not in session.legal_actions(P1)


def test_ninube_kaedes_own_followers_widen_the_unit_she_can_match():
    session = _kaede_game(kaede_cost=8, theirs_cost=9)
    assert ActivateAbility("kaede") not in session.legal_actions(P1)

    attached(
        session.game,
        attachment("blade", attachment_type=AttachmentType.FOLLOWER, gold_cost=1),
        "kaede",
    )

    assert ActivateAbility("kaede") in session.legal_actions(P1)


def test_killing_the_personality_she_took_still_gives_kaede_back():
    session = _kaede_game()

    _take(session)
    resolve_effects(session.game, [Destroy("theirs", P1)])
    assert controller_of(session.game.table, session.game.table.cards_by_id["kaede"]) is P2

    end_turn(session)

    assert controller_of(session.game.table, session.game.table.cards_by_id["kaede"]) is P1
    assert session.game.table.controllers == {}


def test_killing_kaede_still_gives_her_target_back():
    session = _kaede_game()

    _take(session)
    resolve_effects(session.game, [Destroy("kaede", P2)])
    assert controller_of(session.game.table, session.game.table.cards_by_id["theirs"]) is P1

    end_turn(session)

    assert controller_of(session.game.table, session.game.table.cards_by_id["theirs"]) is P2
    assert session.game.table.controllers == {}


def test_ninube_kaede_assigns_the_personality_she_took_and_not_herself():
    session = _kaede_game()

    _take(session)

    assert [card.id for card in assignable_units(session.game, P1)] == ["theirs"]
    assert [card.id for card in assignable_units(session.game, P2)] == ["kaede"]


def test_ninube_kaede_is_still_given_away_when_the_unique_rule_refuses_her_target():
    session = _kaede_game(theirs_unique=True)
    put_in_play(session.game, personality("namesake", printed_id="hero", chi=1, is_unique=True))

    _take(session)

    table = session.game.table
    assert controller_of(table, table.cards_by_id["theirs"]) is P2
    assert controller_of(table, table.cards_by_id["kaede"]) is P2


def test_the_follower_riding_kaedes_target_comes_with_him():
    session = _kaede_game(theirs_cost=7)
    levy = attached(
        session.game,
        attachment("levy", owner=P2, attachment_type=AttachmentType.FOLLOWER, gold_cost=1),
        "theirs",
    )

    _take(session)

    assert controller_of(session.game.table, levy) is P1


def test_ninube_kaede_replays_to_the_same_board_across_the_take_and_the_return():
    session = _kaede_game()

    _take(session)
    assert replay(session.log).table == session.game.table

    end_turn(session)
    assert replay(session.log).table == session.game.table


# --- Shinjo Fields ---


def _fields_game():
    """The Fields in play beside a Personality with no Cavalry of his own."""
    state = TableState.empty_two_seat()
    token_template(
        state,
        CAVALRY_FOLLOWER,
        name="Cavalry",
        card_type="Follower",
        keywords=("Cavalry",),
        force=1,
    )
    put_in_play(state, stronghold(P1, gold_production=4))
    put_in_play(state, holding("fields", printed_id="shinjo_fields", name="the Fields"))
    put_in_play(state, personality("rider", force=2, chi=2, keywords=("Samurai",)))
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _give_cavalry(session, *, destroy: bool):
    """Bow the Fields, name the Personality, then answer the offer to spend the Holding."""
    session.act(P1, ActivateAbility("fields"))
    session.submit(P1, DecisionResponse(("rider",)))
    session.submit(P1, DecisionResponse(("rider",) if destroy else ()))


def test_the_fields_give_your_personality_cavalry():
    session = _fields_game()

    _give_cavalry(session, destroy=False)

    rider = session.game.table.cards_by_id["rider"]
    assert "Cavalry" in keywords_of(session.game, rider)


def test_the_granted_cavalry_lapses_when_the_turn_ends():
    """An ongoing effect naming no duration lasts to the end of the turn and no further (CR,
    Duration of Effects)."""
    session = _fields_game()
    _give_cavalry(session, destroy=False)

    end_turn(session)

    rider = session.game.table.cards_by_id["rider"]
    assert "Cavalry" not in keywords_of(session.game, rider)


def test_destroying_the_fields_equips_a_cavalry_follower():
    session = _fields_game()

    _give_cavalry(session, destroy=True)

    game = session.game
    rider = game.table.cards_by_id["rider"]
    assert attachments_of(game, rider)[0].name == "Cavalry"
    assert game.table.cards_by_id["fields"] not in game.table.battlefield.cards


def test_the_cavalry_outlives_the_fields_that_gave_it():
    """The grant is dated to the turn, not to the Holding, so spending the Holding does not take
    the keyword back with it."""
    session = _fields_game()

    _give_cavalry(session, destroy=True)

    rider = session.game.table.cards_by_id["rider"]
    assert "Cavalry" in keywords_of(session.game, rider)


def test_declining_keeps_the_fields_and_grants_no_follower():
    session = _fields_game()

    _give_cavalry(session, destroy=False)

    game = session.game
    assert attachments_of(game, game.table.cards_by_id["rider"]) == ()
    assert game.table.cards_by_id["fields"] in game.table.battlefield.cards


def test_the_fields_are_withheld_while_bowed():
    session = _fields_game()
    session.game.table.cards_by_id["fields"].bow()

    assert ActivateAbility("fields") not in session.legal_actions(P1)


def test_shinjo_fields_replays_to_the_same_board():
    session = _fields_game()
    _give_cavalry(session, destroy=True)

    assert replay(session.log).table == session.game.table


# --- Sapphire Mine (the Item clause) ---


def _mine_and_item(*, gold_cost, attachment_type=AttachmentType.ITEM):
    game = two_seat_game()
    mine = put_in_play(
        game, holding("mine", printed_id="sapphire_mine", gold_production=2, name="the Mine")
    )
    item = attachment("relic", attachment_type=attachment_type, gold_cost=gold_cost)
    return game, mine, item


def test_the_mine_adds_a_gold_for_a_single_item():
    game, mine, item = _mine_and_item(gold_cost=3)

    assert effective_gold_production(game, mine, targets=(item,)) == 3  # printed 2, +1


def test_the_mine_adds_two_for_an_item_costing_six_or_more():
    game, mine, item = _mine_and_item(gold_cost=6)

    assert effective_gold_production(game, mine, targets=(item,)) == 4  # printed 2, +1, +1


def test_the_mine_pays_its_printed_rate_for_a_follower():
    """ "A single Item only": a Follower is an attachment, but it is not an Item."""
    game, mine, item = _mine_and_item(gold_cost=6, attachment_type=AttachmentType.FOLLOWER)

    assert effective_gold_production(game, mine, targets=(item,)) == 2


def test_the_mine_pays_its_printed_rate_for_two_cards_at_once():
    """ "Only" is about the whole payment: an Item bought alongside anything else is not a single
    Item on its own."""
    game, mine, item = _mine_and_item(gold_cost=3)
    other = attachment("second", gold_cost=1)

    assert effective_gold_production(game, mine, targets=(item, other)) == 2


def test_the_mine_pays_its_printed_rate_with_no_target():
    game, mine, _ = _mine_and_item(gold_cost=3)

    assert effective_gold_production(game, mine) == 2


# --- Makeshift Fortifications ---


def test_makeshift_fortifications_walls_the_province_it_was_recruited_from():
    """The card is the join between the two halves: Recruiting a Fortification attaches it to the
    Province it left, and being attached is what makes its "+3PS" reach that Province."""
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
                province_strength=4,
            ),
        ),
    )
    first = ZoneKey(P1, ZoneRole.PROVINCE, 0)
    wall = register(
        state,
        holding(
            "wall",
            printed_id="makeshift_fortifications",
            gold_cost=6,
            owner=P1,
            keywords=("Fortification",),
        ),
    )
    wall.turn_face_up()
    province = ProvinceZone(owner=P1)
    province.add(wall)
    state.zones[first] = province
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    assert effective_province_strength(session.game, first) == 4
    end_phase(session)  # Action -> Battle
    end_phase(session)  # Battle -> Dynasty

    session.act(P1, ActivateAbility("wall", RECRUIT))
    pay(session, P1)

    assert session.game.table.province_attachments == {"wall": first}
    assert effective_province_strength(session.game, first) == 7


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


def test_mishime_takes_nothing_off_the_kharmic_draw_on_a_maho_card():
    """Kharmic is a player ability, not an action on the card it discards (CR, Kharmic)."""
    session = _blood_of_fu_leng_game(mishime=True)

    session.act(P1, ActivateAbility("blood", KHARMIC_DRAW))

    assert session.game.pending.amount == 2


def test_mishime_takes_nothing_off_the_kharmic_draw_on_a_spell():
    spell = attachment("spell", attachment_type=AttachmentType.SPELL, keywords=(keywords.KHARMIC,))
    session = _mishime_game(in_hand=(spell,))
    kharmic = ability_for(session.game, spell, KHARMIC_DRAW)

    paid = kharmic.discounted_cost(
        session.game, answered_action(session.game), spell, plays_card=False
    )

    assert [effect.amount for effect in paid] == [2]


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


def test_blood_of_fu_leng_gives_a_chi_penalty_when_a_kharmic_action_discards_it():
    session = _blood_of_fu_leng_game(chi=3)

    _kharmic_it_away(session)

    assert effective_chi(session.game, session.game.table.cards_by_id["shiba"]) == 2


def test_the_chi_penalty_kills_a_one_chi_personality_with_no_minimum():
    """The same board without the floor, so the test above is pinning the minimum rather than
    something else about the penalty."""
    session = _blood_of_fu_leng_game(chi=1)

    _kharmic_it_away(session)

    assert "shiba" not in {card.id for card in session.game.table.battlefield.cards}


@pytest.mark.parametrize(
    "action",
    [None, ActivateAbility("shiba", RECRUIT)],
    ids=["outside any action", "during another action"],
)
def test_discarding_it_any_other_way_gives_no_penalty(action):
    session = _blood_of_fu_leng_game(chi=3)
    if action is not None:
        begin_action(session.game, action, P1)

    resolve_effects(session.game, [Discard("blood", P1)])

    assert session.game.pending is None
    assert effective_chi(session.game, session.game.table.cards_by_id["shiba"]) == 3


def _another_kharmic_card_in_hand(session: EngineSession) -> None:
    other = register(
        session.game.table,
        L5RCard.of(
            FatePrint,
            id="other",
            name="other",
            printed_id="plain_kharmic",
            side=Side.FATE,
            owner=P1,
            keywords=(keywords.KHARMIC,),
        ),
    )
    session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].add(other)


def test_discarding_it_after_a_kharmic_action_on_another_card_has_ended_gives_no_penalty():
    session = _blood_of_fu_leng_game(chi=3)
    _another_kharmic_card_in_hand(session)
    session.act(P1, ActivateAbility("other", KHARMIC_DRAW))
    pay(session, P1)

    resolve_effects(session.game, [Discard("blood", P1)])

    assert session.game.pending is None
    assert effective_chi(session.game, session.game.table.cards_by_id["shiba"]) == 3


@pytest.mark.parametrize("interrupted", [False, True], ids=["another card", "an Interrupt"])
def test_a_discard_that_is_not_the_kharmic_actions_own_gives_no_penalty(interrupted):
    session = _blood_of_fu_leng_game(chi=3)
    _another_kharmic_card_in_hand(session)
    begin_action(session.game, ActivateAbility("other", KHARMIC_DRAW), P1)
    if interrupted:
        begin_action(session.game, PlayInterrupt("shiba"), P2)

    resolve_effects(session.game, [Discard("blood", P1)])

    assert session.game.pending is None
    assert effective_chi(session.game, session.game.table.cards_by_id["shiba"]) == 3


def test_it_asks_for_no_target_with_no_personality_in_play():
    """ "a target Personality" with none on the board reaches nobody, so the Kharmic draw resolves
    without pausing to be pointed at one."""
    session = _blood_of_fu_leng_game(chi=None)

    _kharmic_draw(session)

    assert session.game.pending is None
    assert session.game.ongoing == []


def _blood_of_fu_leng_kiho(*, performer_keywords=(keywords.MONK,)) -> EngineSession:
    """P1's 3 Chi performer against P2's 2 Chi Personality with a Follower and P2's 5 Chi
    Personality, all at the battlefield, and Blood of Fu Leng in P1's hand."""
    blood = L5RCard.of(
        FatePrint,
        id="blood",
        name="Blood of Fu Leng",
        printed_id="blood_of_fu_leng",
        side=Side.FATE,
        owner=P1,
        keywords=(keywords.KHARMIC, keywords.MAHO, keywords.SHADOWLANDS),
    )
    session = combat_segment(
        [
            personality("monk", chi=3, keywords=performer_keywords),
            personality("weak", owner=P2, chi=2),
            personality("strong", owner=P2, chi=5),
        ],
        {"monk": 0},
        {"weak": 0, "strong": 0},
        in_hand=[blood],
    )
    attached(
        session.game.table,
        attachment("ashigaru", owner=P2, attachment_type=AttachmentType.FOLLOWER),
        "weak",
    )
    return session


def _play_blood_of_fu_leng(session: EngineSession, *answers: str) -> None:
    session.act(P1, PlayStrategy("blood"))
    for answer in answers:
        session.submit(P1, DecisionResponse((answer,)))


def test_blood_of_fu_leng_targets_only_an_enemy_with_lower_chi():
    session = _blood_of_fu_leng_kiho()

    _play_blood_of_fu_leng(session, "monk")

    assert session.game.pending.candidates == ("weak",)


def test_blood_of_fu_leng_bows_a_card_in_the_enemy_unit_for_3_honor():
    session = _blood_of_fu_leng_kiho()

    _play_blood_of_fu_leng(session, "monk", "weak", "ashigaru")

    cards = session.game.table.cards_by_id
    assert (cards["ashigaru"].bowed, cards["weak"].bowed, cards["monk"].bowed) == (
        True,
        False,
        True,
    )
    assert session.game.table.seats[P1].honor == -3


def test_blood_of_fu_leng_straightens_a_shadowlands_performer():
    session = _blood_of_fu_leng_kiho(performer_keywords=(keywords.MONK, keywords.SHADOWLANDS))

    _play_blood_of_fu_leng(session, "monk", "weak", "weak")

    assert not session.game.table.cards_by_id["monk"].bowed


def test_blood_of_fu_leng_needs_a_monk_or_shugenja():
    session = _blood_of_fu_leng_kiho(performer_keywords=())

    assert PlayStrategy("blood") not in session.legal_actions(P1)


def _heart_of_honor(game: GameState):
    card = register(
        game.table,
        L5RCard.of(
            ActionPrint,
            id="hoh",
            name="Heart of Honor",
            printed_id="heart_of_honor",
            side=Side.FATE,
            owner=P1,
            gold_cost=0,
        ),
    )
    game.table.zones[ZoneKey(P1, ZoneRole.HAND)].add(card)
    return card, ability_for(game, card, None)


def _heart_of_honor_battle(personal_honor: int) -> GameState:
    """The Combat Segment's round is where the Battle half of Battle/Open is taken."""
    game = two_seat_game()
    game.attack = AttackPhase(
        attacker=P1,
        defender=PlayerId.P2,
        battlefields=(BattlefieldInfo(province=ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0)),),
        current=0,
    )
    bushi = put_in_play(game, personality("bushi", force=3, personal_honor=personal_honor))
    ops.set_location(game.table, bushi, Location.at_battlefield(0))
    bushi.bow()
    game.round = ActionRound(
        timings=BATTLE_SEGMENT_TIMINGS[BattleSegment.COMBAT],
        priority=P1,
        kind=RoundKind.BATTLE_SEGMENT,
    )
    return game


def test_heart_of_honor_pays_the_battle_half_to_an_honorable_target():
    game = _heart_of_honor_battle(personal_honor=3)
    source, ability = _heart_of_honor(game)
    bushi = game.table.cards_by_id["bushi"]

    resolve_effects(game, ability.effects(game, answered_action(game), source, bushi))

    assert not bushi.bowed
    assert effective_force(game, bushi) == 5  # 3 printed, +2F
    assert game.table.seats[P1].honor == 1


def test_heart_of_honor_pays_nothing_extra_to_a_target_below_three_personal_honor():
    game = _heart_of_honor_battle(personal_honor=2)
    source, ability = _heart_of_honor(game)
    bushi = game.table.cards_by_id["bushi"]

    resolve_effects(game, ability.effects(game, answered_action(game), source, bushi))

    assert not bushi.bowed
    assert effective_force(game, bushi) == 3
    assert game.table.seats[P1].honor == 0


def test_heart_of_honor_pays_the_battle_half_under_an_open_interrupt_step():
    """The step suspends the Combat Segment it opened over, and the Battle half is the segment's."""
    game = _heart_of_honor_battle(personal_honor=3)
    source, ability = _heart_of_honor(game)
    bushi = game.table.cards_by_id["bushi"]
    game.round_stack.append(game.round)
    game.round = ActionRound(timings=INTERRUPT_TIMINGS, priority=P1, kind=RoundKind.INTERRUPT)

    resolve_effects(game, ability.effects(game, answered_action(game), source, bushi))

    assert not bushi.bowed
    assert effective_force(game, bushi) == 5  # 3 printed, +2F
    assert game.table.seats[P1].honor == 1


def test_heart_of_honor_only_straightens_as_an_open_action():
    game = two_seat_game()
    bushi = put_in_play(game, personality("bushi", force=3, personal_honor=5))
    bushi.bow()
    source, ability = _heart_of_honor(game)

    resolve_effects(game, ability.effects(game, answered_action(game), source, bushi))

    assert not bushi.bowed
    assert effective_force(game, bushi) == 3
    assert game.table.seats[P1].honor == 0


def test_heart_of_honor_is_offered_from_hand_under_both_of_its_designators():
    game = two_seat_game()
    put_in_play(game, personality("bushi"))
    card, ability = _heart_of_honor(game)

    for designator in (ActionTiming.OPEN, ActionTiming.BATTLE):
        assert legality.playable(game, P1, frozenset({designator})) == [(card, ability)]


# --- Draw Strength from Your Oaths ---


def _oaths_attack(*, guard_force: int) -> EngineSession:
    """The Combat Segment of P1's attack with the opportunity. P1 sends a bushi (Chi 3) and kakita,
    a Yojimbo (Chi 2), keeps a Courtier and a Shugenja home, and holds Draw Strength from Your
    Oaths. P2 defends with a guard of ``guard_force``."""
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=P1, index=0)
    province_card(state, "def-prov0", seat=PlayerId.P2, index=0)
    put_in_play(state, personality("bushi", chi=3))
    put_in_play(state, personality("kakita", chi=2, keywords=(keywords.YOJIMBO,)))
    put_in_play(state, personality("courtier", keywords=(keywords.COURTIER,)))
    put_in_play(state, personality("shugenja", keywords=(keywords.SHUGENJA,)))
    put_in_play(state, personality("guard", owner=PlayerId.P2, force=guard_force))
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="oaths",
                name="Draw Strength from Your Oaths",
                printed_id="draw_strength_from_your_oaths",
                side=Side.FATE,
                owner=P1,
                gold_cost=0,
            ),
        )
    )
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    end_phase(session)
    session.act(P1, DeclareAttack())
    session.submit(P1, DecisionResponse(("bushi@0", "kakita@0")))
    session.submit(PlayerId.P2, DecisionResponse(("guard@0",)))
    choice = session.game.pending
    session.submit(choice.seat, DecisionResponse((choice.candidates[0],)))
    while session.game.attack.battle_segment is not BattleSegment.COMBAT:
        session.act(session.game.round.priority, Pass())
    session.act(PlayerId.P2, Pass())
    return session


def _play_oaths(session: EngineSession, bowing: str) -> None:
    session.act(P1, PlayStrategy("oaths"))
    session.submit(P1, DecisionResponse((bowing,)))
    session.submit(P1, DecisionResponse(("guard",)))


def _in_play(session: EngineSession, card_id: str) -> bool:
    return card_id in [card.id for card in session.game.table.battlefield.cards]


def test_draw_strength_bows_the_personality_for_a_melee_equal_to_their_chi():
    session = _oaths_attack(guard_force=3)

    _play_oaths(session, "bushi")

    assert session.game.table.cards_by_id["bushi"].bowed is True
    assert _in_play(session, "guard") is False


def test_draw_strength_adds_a_yojimbos_courtiers_and_shugenja_to_the_melee():
    session = _oaths_attack(guard_force=4)  # Chi 2 alone falls short, the two at home make it 4

    _play_oaths(session, "kakita")

    assert _in_play(session, "guard") is False


def test_draw_strength_offers_only_unbowed_personalities_at_the_battle():
    session = _oaths_attack(guard_force=3)
    session.game.table.cards_by_id["kakita"].bow()

    session.act(P1, PlayStrategy("oaths"))

    assert session.game.pending.candidates == ("bushi",)


# --- Forgotten Mine ---


def _forgotten_mine_table(*, receiver_printed_id: str | None = None) -> TableState:
    """P1's Forgotten Mine, with P1's "first" carrying a 1-Gold Follower and P1's "second" beside
    him."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("mine", printed_id="forgotten_mine"))
    put_in_play(state, personality("first"))
    put_in_play(state, personality("second", printed_id=receiver_printed_id))
    follower = attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER, gold_cost=1)
    attached(state, follower, "first")
    return state


def test_forgotten_mine_transfers_your_attachment_to_your_other_personality():
    session = EngineSession.start(_forgotten_mine_table(), P1, ruleset=ruleset.SHATTERED_EMPIRE)

    session.act(P1, ActivateAbility("mine", "transfer"))
    session.submit(P1, DecisionResponse(("ashigaru",)))
    session.submit(P1, DecisionResponse(("first",)))
    session.submit(P1, DecisionResponse(("second",)))

    game = session.game
    assert attached_to(game, game.table.cards_by_id["ashigaru"]).id == "second"


def test_forgotten_mine_does_not_transfer_to_a_personality_the_attachment_cannot_join():
    table = _forgotten_mine_table(receiver_printed_id="hida_zaiberu_experienced")
    session = EngineSession.start(table, P1, ruleset=ruleset.SHATTERED_EMPIRE)

    assert ActivateAbility("mine", "transfer") not in session.legal_actions(P1)


def _forgotten_mine_battle() -> EngineSession:
    """P1's raider in the Combat Segment, with Forgotten Mine and a Holding producing 3 Gold, and
    a 3-Gold Item and a 1-Gold Follower in P1's Fate discard pile."""
    cards = [
        personality("raider"),
        personality("guard", owner=P2),
        holding("mine", printed_id="forgotten_mine"),
        holding("gold", gold_production=3),
    ]
    session = combat_segment(cards, {"raider": 0}, {"guard": 0})
    pile = session.game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)]
    pile.add(register(session.game.table, attachment("sword", gold_cost=3)))
    follower = attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER, gold_cost=1)
    pile.add(register(session.game.table, follower))
    return session


def test_forgotten_mine_equips_an_attachment_whose_cost_the_amount_paid_meets():
    session = _forgotten_mine_battle()
    game = session.game

    session.act(P1, ActivateAbility("mine", "equip"))
    session.submit(P1, DecisionResponse(("1",)))
    pay(session, P1)
    assert set(game.pending.candidates) == {"sword", "ashigaru"}
    session.submit(P1, DecisionResponse(("sword",)))
    session.submit(P1, DecisionResponse(("raider",)))
    while game.round.kind is RoundKind.INTERRUPT:
        session.act(game.round.priority, Pass())

    assert attached_to(game, game.table.cards_by_id["sword"]).id == "raider"
    assert "mine" not in {card.id for card in game.table.battlefield.cards}


def test_forgotten_mine_does_not_equip_a_unique_attachment_whose_copy_you_control():
    session = _forgotten_mine_battle()
    game = session.game
    for card_id, home in (("katana", None), ("katana-2", "raider")):
        katana = L5RCard.of(
            AttachmentPrint,
            id=card_id,
            name="Katana",
            printed_id="probe_katana",
            side=Side.FATE,
            owner=P1,
            is_unique=True,
            attachment_type=AttachmentType.ITEM,
            gold_cost=3,
        )
        if home is None:
            game.table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].add(register(game.table, katana))
        else:
            attached(game, katana, home)

    session.act(P1, ActivateAbility("mine", "equip"))
    session.submit(P1, DecisionResponse(("1",)))
    pay(session, P1)

    assert set(game.pending.candidates) == {"sword", "ashigaru"}


# --- I Do Not Forget ---


def _i_do_not_forget_game(*, personal_honor: int) -> EngineSession:
    state = TableState.empty_two_seat()
    state.zones[ZoneKey(P1, ZoneRole.HAND)].add(
        register(
            state,
            L5RCard.of(
                ActionPrint,
                id="forget",
                name="I Do Not Forget",
                printed_id="i_do_not_forget",
                side=Side.FATE,
                owner=P1,
                gold_cost=0,
            ),
        )
    )
    put_in_play(state, personality("honorable", owner=PlayerId.P2, personal_honor=3))
    put_in_play(state, personality("disgraced", owner=PlayerId.P2, personal_honor=personal_honor))
    session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    session.game.table.cards_by_id["disgraced"].dishonor()
    return session


def test_i_do_not_forget_targets_only_a_dishonorable_personality():
    session = _i_do_not_forget_game(personal_honor=3)

    session.act(P1, PlayStrategy("forget"))

    assert session.game.pending.candidates == ("disgraced",)


def test_i_do_not_forget_costs_the_printed_personal_honor_the_cap_hides():
    session = _i_do_not_forget_game(personal_honor=3)

    session.act(P1, PlayStrategy("forget"))
    session.submit(P1, DecisionResponse(("disgraced",)))

    assert session.game.table.seats[PlayerId.P2].honor == -3


def test_i_do_not_forget_costs_at_least_one():
    session = _i_do_not_forget_game(personal_honor=0)

    session.act(P1, PlayStrategy("forget"))
    session.submit(P1, DecisionResponse(("disgraced",)))

    assert session.game.table.seats[PlayerId.P2].honor == -1


# --- Seven Heavens Strike ---


def _seven_heavens_ring(card_id: str, *, fire: bool) -> L5RCard:
    return L5RCard.of(
        RingPrint,
        id=card_id,
        printed_id=card_id,
        name=card_id,
        side=Side.FATE,
        owner=P1,
        keywords=(keywords.FIRE,) if fire else (),
    )


def _seven_heavens_battle(*, fire_ring: bool) -> EngineSession:
    """P1's Fire Monk against P2's 3F guard at the battlefield, two Rings in P1's play, one of
    them Fire when ``fire_ring``, and Seven Heavens Strike in P1's hand."""
    session = combat_segment(
        [
            personality("monk", keywords=(keywords.MONK, keywords.FIRE)),
            personality("guard", owner=P2, force=3),
            _seven_heavens_ring("first_ring", fire=fire_ring),
            _seven_heavens_ring("second_ring", fire=False),
        ],
        {"monk": 0},
        {"guard": 0},
    )
    table = session.game.table
    strike = focus_card("strike", P1, 3, printed_id="seven_heavens_strike")
    table.zones[ZoneKey(P1, ZoneRole.HAND)].add(register(table, strike))
    return session


def test_seven_heavens_strike_bows_only_your_fire_personality_or_fire_ring():
    session = _seven_heavens_battle(fire_ring=True)

    session.act(P1, PlayStrategy("strike"))

    assert set(session.game.pending.candidates) == {"monk", "first_ring"}


def test_seven_heavens_strike_makes_a_ranged_of_twice_your_rings_then_gives_a_fire_token():
    session = _seven_heavens_battle(fire_ring=True)
    monk = session.game.table.cards_by_id["monk"]

    session.act(P1, PlayStrategy("strike"))
    session.submit(P1, DecisionResponse(("first_ring",)))
    session.submit(P1, DecisionResponse(("guard",)))
    session.submit(P1, DecisionResponse(("monk",)))

    discard = session.game.table.zones[ZoneKey(P2, ZoneRole.DYNASTY_DISCARD)]
    assert "guard" in {card.id for card in discard.cards}
    assert session.game.table.cards_by_id["first_ring"].bowed
    assert effective_force(session.game, monk) == 2 + 1


def test_seven_heavens_strike_gives_no_fire_token_without_a_fire_ring():
    session = _seven_heavens_battle(fire_ring=False)
    monk = session.game.table.cards_by_id["monk"]

    session.act(P1, PlayStrategy("strike"))
    session.submit(P1, DecisionResponse(("monk",)))
    session.submit(P1, DecisionResponse(("guard",)))

    assert session.game.pending is None
    assert effective_force(session.game, monk) == 2


@pytest.mark.parametrize(("challenger_chi", "bonus"), [(5, 1), (1, 0)], ids=["won", "lost"])
def test_seven_heavens_strike_focus_effect_gives_your_winning_personality_force(
    challenger_chi, bonus
):
    state = TableState.empty_two_seat()
    put_in_play(
        state, personality("challenger", owner=P1, chi=challenger_chi, printed_id=CHALLENGE_PROBE)
    )
    put_in_play(state, personality("rival", owner=P2, chi=3))
    for card in (
        focus_card("strike", P1, 3, printed_id="seven_heavens_strike"),
        focus_card("P2-plain", P2, 3),
    ):
        state.zones[ZoneKey(card.owner, ZoneRole.HAND)].add(register(state, card))
    with probe_ability(CHALLENGE_PROBE, CHALLENGE_ABILITY):
        session = EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P1, ActivateAbility("challenger"))
        session.submit(P1, DecisionResponse(("rival",)))
        session.submit(P2, DecisionResponse((focus_token("P2-plain"),)))
        session.submit(P1, DecisionResponse((focus_token("strike"),)))

        challenger = session.game.table.cards_by_id["challenger"]
        assert effective_force(session.game, challenger) == 2 + bonus


# --- Worn Jingasa ---

TARGETING_PROBE = "probe_open_target_a_personality"


RANGED_PROBE = "probe_open_ranged_3_an_enemy"


TARGETING_ABILITY = Ability(
    timings=(ActionTiming.OPEN,),
    label="Open: target a Personality",
    cost=no_cost,
    targets=lambda game, node, source: [card.id for card in personalities_in_play(game)],
    effects=lambda game, node, source, target: [],
)


KIHO_ABILITY = replace(TARGETING_ABILITY, keywords=frozenset({keywords.KIHO}))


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


def test_a_personality_wearing_a_jingasa_may_not_attach_worn_jingasa():
    game = GameState.start(TableState.empty_two_seat(), P1, ruleset=ruleset.SHATTERED_EMPIRE)
    hatted = put_in_play(game, personality("hatted"))
    bare = put_in_play(game, personality("bare"))
    attached(game, attachment("straw", keywords=(keywords.JINGASA,)), "hatted")

    assert may_attach(game, bare, _worn_jingasa()) is True
    assert may_attach(game, hatted, _worn_jingasa()) is False


@pytest.mark.parametrize(
    ("ability", "actor", "target", "force_gained"),
    [
        (KIHO_ABILITY, P1, "wearer", 1),
        (KIHO_ABILITY, P1, "other", 0),
        (TARGETING_ABILITY, P1, "wearer", 0),
        (KIHO_ABILITY, P2, "wearer", 0),
    ],
    ids=["your_kiho_targeting_the_wearer", "targeting_another", "not_a_kiho", "enemy_kiho"],
)
def test_worn_jingasa_gives_its_wearer_1f_after_your_kiho_targets_them(
    ability, actor, target, force_gained
):
    with probe_ability(TARGETING_PROBE, ability):
        state = TableState.empty_two_seat()
        put_in_play(state, personality("wearer", force=2))
        put_in_play(state, personality("other"))
        put_in_play(state, personality("monk", owner=actor, printed_id=TARGETING_PROBE))
        attached(state, _worn_jingasa(), "wearer")
        session = EngineSession.start(state, actor, ruleset=ruleset.SHATTERED_EMPIRE)

        session.act(actor, ActivateAbility("monk"))
        session.submit(actor, DecisionResponse((target,)))

        wearer = session.game.table.cards_by_id["wearer"]
        assert effective_force(session.game, wearer) == 2 + force_gained


@pytest.mark.parametrize(
    ("wearer_keywords", "force"),
    [((), 3), ((keywords.MONK,), 2), ((keywords.SHUGENJA,), 2)],
    ids=["minus_1", "monk_minus_2", "shugenja_minus_2"],
)
def test_worn_jingasa_weakens_a_ranged_attack_on_its_wearer_enough_to_survive(
    wearer_keywords, force
):
    with probe_ability(RANGED_PROBE, RANGED_ABILITY):
        state = TableState.empty_two_seat()
        put_in_play(state, personality("wearer", force=force, keywords=wearer_keywords))
        attached(state, _worn_jingasa(), "wearer")
        put_in_play(state, personality("archer", owner=P2, printed_id=RANGED_PROBE))
        session = EngineSession.start(state, P2, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P2, ActivateAbility("archer"))
        session.submit(P2, DecisionResponse(("wearer",)))

        session.act(P1, PlayInterrupt("jingasa"))

        table = session.game.table
        assert "wearer" in {card.id for card in table.battlefield.cards}
        assert table.cards_by_id["jingasa"].bowed


def test_worn_jingasa_is_not_offered_against_a_ranged_attack_on_another_personality():
    with probe_ability(RANGED_PROBE, RANGED_ABILITY):
        state = TableState.empty_two_seat()
        put_in_play(state, personality("wearer"))
        put_in_play(state, personality("bystander"))
        attached(state, _worn_jingasa(), "wearer")
        put_in_play(state, personality("archer", owner=P2, printed_id=RANGED_PROBE))
        session = EngineSession.start(state, P2, ruleset=ruleset.SHATTERED_EMPIRE)
        session.act(P2, ActivateAbility("archer"))

        session.submit(P2, DecisionResponse(("bystander",)))

        assert PlayInterrupt("jingasa") not in session.legal_actions(P1)


# --- A Terrible Glory ---


def _terrible_glory_battle(samurai_keywords: tuple[str, ...]) -> EngineSession:
    """P1's 2F Personality carrying ``samurai_keywords`` faces P2's 3F guard in the Combat Segment,
    with A Terrible Glory in P1's hand."""
    glory = L5RCard.of(
        ActionPrint,
        id="glory",
        name="A Terrible Glory",
        printed_id="a_terrible_glory",
        side=Side.FATE,
        owner=P1,
    )
    cards = [
        personality("samurai", force=2, keywords=samurai_keywords),
        personality("guard", owner=P2, force=3),
    ]
    return combat_segment(cards, {"samurai": 0}, {"guard": 0}, in_hand=[glory])


def _play_terrible_glory(session: EngineSession) -> None:
    session.act(P1, PlayStrategy("glory"))
    session.submit(P1, DecisionResponse(("samurai",)))


def test_a_terrible_glory_gives_a_shadowlands_samurai_force_and_fear_3():
    session = _terrible_glory_battle((keywords.SAMURAI, keywords.SHADOWLANDS))

    _play_terrible_glory(session)
    session.submit(P1, DecisionResponse(("guard",)))

    game = session.game
    assert game.pending is None
    assert effective_force(game, game.table.cards_by_id["samurai"]) == 5
    assert game.table.cards_by_id["guard"].bowed


def test_a_terrible_glory_raises_no_fear_for_a_samurai_without_shadowlands():
    session = _terrible_glory_battle((keywords.SAMURAI,))

    _play_terrible_glory(session)

    game = session.game
    assert game.pending is None
    assert effective_force(game, game.table.cards_by_id["samurai"]) == 5
    assert not game.table.cards_by_id["guard"].bowed


def test_a_terrible_glory_targets_only_a_samurai():
    session = _terrible_glory_battle((keywords.SHADOWLANDS,))

    assert PlayStrategy("glory") not in session.legal_actions(P1)


def test_a_terrible_glory_reads_shadowlands_as_its_fear_would_resolve():
    session = _terrible_glory_battle((keywords.SAMURAI,))
    game = session.game
    glory, samurai = game.table.cards_by_id["glory"], game.table.cards_by_id["samurai"]
    effects = ability_for(game, glory).effects(game, answered_action(game), glory, samurai)
    shadowlands = GrantKeyword("glory", "samurai", keywords.SHADOWLANDS, Duration.UNTIL_END_OF_TURN)

    resolve_effects(game, [shadowlands, *effects])

    assert game.pending.candidates == ("guard",)


# --- Chuda Kuri ---


KURI_KILLER = "chuda_kuri_test_killer"


def _kuri_killer() -> Ability:
    """A bare Open that destroys Kuri, so his death is something an action did rather than
    something a test reached in and caused."""
    return Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=lambda game, node, source: ["kuri"],
        effects=lambda game, node, source, target: [Destroy(target.id, source.owner)],
        hits_every_target=True,
    )


def _kuri_game(*, chi: int = 3, penalty: int = 0, victims: int = 4):
    """Kuri in play beside the probe that kills him and ``victims`` enemy Personalities, with
    ``penalty`` Chi hung on him so the recorded Chi differs from the printed one."""
    game = two_seat_game()
    put_in_play(game, personality("kuri", printed_id="chuda_kuri", force=0, chi=chi, gold_cost=3))
    put_in_play(game, personality("blade", printed_id=KURI_KILLER))
    put_in_play(game, personality("curse"))
    for index in range(victims):
        put_in_play(game, personality(f"victim{index}", owner=P2))
    session = EngineSession.start(game.table, P1, ruleset=ruleset.SHATTERED_EMPIRE)
    if penalty:
        resolve_effects(
            session.game,
            [GrantModifier("curse", "kuri", Stat.CHI, -penalty, Duration.UNTIL_END_OF_TURN)],
        )
    return session


def _tainted(session, card_id: str) -> bool:
    return keywords.SHADOWLANDS in keywords_of(
        session.game, session.game.table.cards_by_id[card_id]
    )


def test_chuda_kuri_taints_as_many_personalities_as_the_chi_he_died_with():
    """Not his printed 3: the Chi he actually had, which the discard pile can no longer show."""
    session = _kuri_game(chi=3, penalty=1)

    with probe_ability(KURI_KILLER, _kuri_killer()):
        session.act(P1, ActivateAbility("blade"))
        session.act(P1, ActivateAbility("kuri", "response"))
        asked = session.game.pending

        assert (asked.minimum, asked.maximum) == (2, 2)
        session.submit(P1, DecisionResponse(("victim0", "victim1")))

    assert _tainted(session, "victim0") and _tainted(session, "victim1")
    assert not _tainted(session, "victim2")


def test_chuda_kuri_answers_only_the_action_that_destroyed_him():
    session = _kuri_game()

    with probe_ability(KURI_KILLER, _kuri_killer()):
        assert ActivateAbility("kuri", "response") not in session.legal_actions(P1)


def test_chuda_kuri_does_not_answer_his_destruction_in_battle_resolution():
    cards = [
        personality("kuri", printed_id="chuda_kuri", force=0, chi=3, gold_cost=3),
        personality("guard", owner=P2, force=3),
    ]
    session = combat_segment(cards, {"kuri": 0}, {"guard": 0})

    session.act(P1, Pass())

    lost = [event.card_id for event in session.game.turn_events if isinstance(event, Destroyed)]
    assert lost == ["kuri"]
    assert action_did(session.game, Destroyed) == ()


def test_chuda_kuri_taints_every_personality_when_fewer_stand_than_his_chi():
    """ "A number of Personalities equal to his Chi" reaches as many as there are."""
    session = _kuri_game(chi=3, victims=1)

    with probe_ability(KURI_KILLER, _kuri_killer()):
        session.act(P1, ActivateAbility("blade"))
        session.act(P1, ActivateAbility("kuri", "response"))

        assert session.game.pending.minimum == 3  # kuri, curse and the one victim


def _kuri_battle(*, tainted_enemy: bool = False):
    """Kuri in the attacking army against one enemy, Shadowlands or not as the test asks."""
    enemy_keywords = (keywords.SHADOWLANDS,) if tainted_enemy else ()
    return combat_segment(
        [
            personality("kuri", printed_id="chuda_kuri", force=0, chi=3, gold_cost=3),
            personality("enemy", owner=P2, force=2, keywords=enemy_keywords),
        ],
        {"kuri": 0},
        {"enemy": 0},
    )


def test_chuda_kuri_spends_himself_to_bow_a_personality():
    session = _kuri_battle()

    session.act(P1, ActivateAbility("kuri", "battle"))
    session.submit(P1, DecisionResponse(("enemy",)))
    session.submit(P1, DecisionResponse((KURI_BOW,)))

    assert session.game.table.cards_by_id["enemy"].bowed
    assert "kuri" not in {card.id for card in session.game.table.battlefield.cards}


def test_chuda_kuri_can_send_the_target_home_instead():
    session = _kuri_battle()

    session.act(P1, ActivateAbility("kuri", "battle"))
    session.submit(P1, DecisionResponse(("enemy",)))
    session.submit(P1, DecisionResponse((KURI_HOME,)))

    assert (
        location_of(session.game.table, session.game.table.cards_by_id["enemy"]).battlefield is None
    )


@pytest.mark.parametrize("tainted_enemy", [True, False], ids=["shadowlands", "clean"])
def test_chuda_kuri_offers_the_melee_only_against_a_shadowlands_target(tainted_enemy):
    session = _kuri_battle(tainted_enemy=tainted_enemy)

    session.act(P1, ActivateAbility("kuri", "battle"))
    session.submit(P1, DecisionResponse(("enemy",)))

    assert (KURI_BURN in session.game.pending.candidates) is tainted_enemy


def test_chuda_kuri_burns_a_shadowlands_target_for_three():
    session = _kuri_battle(tainted_enemy=True)

    session.act(P1, ActivateAbility("kuri", "battle"))
    session.submit(P1, DecisionResponse(("enemy",)))
    session.submit(P1, DecisionResponse((KURI_BURN,)))

    assert "enemy" not in {card.id for card in session.game.table.battlefield.cards}


FATE = DeckKey(P1, Side.FATE)


def _temples_game() -> EngineSession:
    """P1's Temples in play over a Fate deck reading, from the top: a Spell, a Follower, a plain
    card, an Item, and one more card below the look."""
    state = TableState.empty_two_seat()
    put_in_play(state, holding("temples", printed_id="temples_of_gisei_toshi", gold_production=2))
    deck = [
        attachment("spell", attachment_type=AttachmentType.SPELL),
        attachment("follower", attachment_type=AttachmentType.FOLLOWER),
        fate_card("plain", P1),
        attachment("item", attachment_type=AttachmentType.ITEM),
        fate_card("deep", P1),
    ]
    state.decks[FATE].cards = [register(state, card) for card in reversed(deck)]
    return EngineSession.start(state, P1, ruleset=ruleset.SHATTERED_EMPIRE)


def _name(session: EngineSession, named: str) -> None:
    session.act(P1, ActivateAbility("temples"))
    pending = session.game.pending
    assert isinstance(pending, ChooseOption) and pending.candidates == ("Follower", "Item", "Spell")
    session.submit(P1, DecisionResponse((named,)))


def test_temples_offers_only_the_named_type_among_the_four_looked_at():
    session = _temples_game()

    _name(session, "Follower")

    pending = session.game.pending
    assert isinstance(pending, ChooseCards) and pending.candidates == ("follower",)
    assert session.game.look.card_ids == ("spell", "follower", "plain", "item")
    assert pending.minimum == 0


def test_temples_shows_the_taken_card_and_leaves_the_rest_where_they_were():
    session = _temples_game()
    _name(session, "Follower")

    session.submit(P1, DecisionResponse(("follower",)))

    taken = session.game.table.cards_by_id["follower"]
    assert taken in session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards
    assert taken.shown
    assert [card.id for card in reversed(session.game.table.decks[FATE].cards)] == [
        "spell",
        "plain",
        "item",
        "deep",
    ]
    assert session.game.look is None
    assert session.log.replay() == session.game


def test_temples_may_take_nothing_and_leave_the_deck_as_it_was():
    session = _temples_game()
    _name(session, "Follower")

    session.submit(P1, DecisionResponse(()))

    assert [card.id for card in reversed(session.game.table.decks[FATE].cards)] == [
        "spell",
        "follower",
        "plain",
        "item",
        "deep",
    ]
    assert session.game.table.zones[ZoneKey(P1, ZoneRole.HAND)].cards == []
    assert session.game.look is None


def test_temples_still_shows_the_look_when_none_is_of_the_named_type():
    """The seat has read the cards either way, so the look is shown with nothing to pick."""
    session = _temples_game()
    session.game.table.decks[FATE].cards = [
        register(session.game.table, fate_card(card_id, P1)) for card_id in ("d", "c", "b", "a")
    ]

    _name(session, "Spell")

    pending = session.game.pending
    assert isinstance(pending, ChooseCards) and pending.candidates == ()
    assert session.game.look.card_ids == ("a", "b", "c", "d")
    session.submit(P1, DecisionResponse(()))
    assert session.game.look is None
