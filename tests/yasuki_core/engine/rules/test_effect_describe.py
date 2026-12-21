import inspect

import pytest

from yasuki_core.engine.players import PlayerId, Trait
from yasuki_core.engine.rules.turn.structure import (
    BEGINNING_OF_ACTION_PHASE,
    BEGINNING_OF_COMBAT,
    BEGINNING_OF_TURN,
    DUEL_CONSEQUENCES,
    END_OF_TURN,
)
from yasuki_core.engine.rules.effects import (
    AlternateEffects,
    GrantCompassion,
    GrantNegation,
    NegateAction,
    Negated,
    RefillProvince,
    AdjustCounter,
    AskAmount,
    AskDistribution,
    AskOption,
    AttachCard,
    Banish,
    DelayedEffect,
    Attributed,
    Evaluate,
    Arrange,
    BanishTopFate,
    DiscardFromHand,
    EndLook,
    LookAtHand,
    LookAtTop,
    ShowTo,
    Bow,
    ExemptFromResolutionBow,
    Ask,
    CounterOnAttachedProvince,
    Unpayable,
    Choose,
    CreateToken,
    DeclareAmount,
    DeclareOptions,
    DelayStraighten,
    Dishonor,
    Discard,
    Destroy,
    CreateBattle,
    CreateRaidAttack,
    DestroyProvince,
    GainProvince,
    DiscardFavor,
    DrawCard,
    Effect,
    InterruptingEffect,
    GainGold,
    TakeControl,
    TakeFavor,
    GainHonor,
    AdjustPending,
    LoseGame,
    WinGame,
    Move,
    MoveToHand,
    Fear,
    AdditionalAction,
    GrantPriority,
    RangedAttack,
    GrantKeyword,
    GrantDuelStat,
    GrantMinimum,
    GrantStatChangeNegation,
    GrantAbility,
    GrantAdditionalUse,
    GrantSeatAbility,
    GrantConditionalModifier,
    GrantLobbyBonus,
    GrantModifier,
    Invest,
    PayFavorCost,
    PutIntoPlay,
    SpendOncePerTurn,
    StartDuel,
    BothLoseTheDuel,
    EndDuel,
    SpendSeatOncePerTurn,
    SpendSeatOncePerGame,
    PayGold,
    MoveToDeck,
    PlaceOnDeck,
    PlaceInProvince,
    Recruit,
    RevealProvinces,
    Show,
    ShuffleDeck,
    Simultaneously,
    TurnFaceUp,
    Rehonor,
    ReshuffleFromHand,
    RevokeGrants,
    Straighten,
    TurnOver,
    To,
)
from yasuki_core.engine.rules.vocabulary.modifiers import (
    CompassionGrant,
    Condition,
    Duration,
    Negation,
    Stat,
    StatChanges,
)
from yasuki_core.engine.rules.vocabulary.work import Provenance
from yasuki_core.game_pieces.prints import ActionPrint
from yasuki_core.engine.table import DeckKey, Location, ZoneKey, ZoneRole
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.counters import WALL, WEALTH

EFFECTS = [
    (AdjustCounter("rural_market_1", WEALTH, 2), "+2 Wealth on rural_market_1"),
    (AdjustCounter("rural_market_1", WEALTH, -1), "-1 Wealth on rural_market_1"),
    (DrawCard(PlayerId.P1), "P1 draws a card"),
    (Destroy("farm_1", PlayerId.P1), "destroy farm_1"),
    (Bow("farm_1"), "bow farm_1"),
    (
        ExemptFromResolutionBow(PlayerId.P1, 0),
        "the resolution at battlefield 0 does not bow P1",
    ),
    (Straighten("farm_1"), "straighten farm_1"),
    (EndDuel(), "end the duel without resolution"),
    (BothLoseTheDuel("darkness"), "darkness: both Personalities lose the duel"),
    (
        StartDuel("kakita", "bayushi", "sanctioned_duel"),
        "duel: kakita challenges bayushi",
    ),
    (Dishonor("hero_1", PlayerId.P2), "dishonor hero_1"),
    (Negated(Bow("hero_1")), "negated: bow hero_1"),
    (NegateAction("churo"), "churo negates the action"),
    (
        GrantNegation(Negation("ring", END_OF_TURN, source_kind=ActionPrint)),
        "ring negates effects (at the end of the turn)",
    ),
    (RevokeGrants("ground"), "ground revokes its grants"),
    (
        GrantCompassion(CompassionGrant("shrine", PlayerId.P1, Duration.UNTIL_END_OF_TURN, "hero")),
        "shrine gives P1 Compassion for hero (UNTIL_END_OF_TURN)",
    ),
    (Rehonor("hero_1"), "rehonor hero_1"),
    (BanishTopFate(PlayerId.P2), "banish the top of P2's fate deck"),
    (
        LookAtTop(PlayerId.P1, DeckKey(PlayerId.P1, Side.FATE), 4),
        "P1 looks at the top 4 of P1's fate deck",
    ),
    (EndLook(), "the look ends"),
    (LookAtHand(PlayerId.P1, PlayerId.P2), "P1 looks at P2's hand"),
    (ShowTo(PlayerId.P1, ("a", "b")), "show P1 2 cards"),
    (
        PlaceOnDeck(("a", "b"), DeckKey(PlayerId.P1, Side.FATE), to_bottom=True),
        "put 2 on the bottom of P1's fate deck",
    ),
    (
        Arrange(PlayerId.P1, ("a", "b"), "put_back_on_top", "src"),
        "P1 orders 2 for the top for put_back_on_top",
    ),
    (GainGold(PlayerId.P2, 3), "P2 gains 3 gold"),
    (GainHonor(PlayerId.P1, 2), "P1 gains 2 honor"),
    (AdjustPending(GainHonor(PlayerId.P1, 2), -1), "P1 gains 2 honor, adjusted by -1"),
    (GainHonor(PlayerId.P2, -4), "P2 loses 4 honor"),
    (
        LoseGame(PlayerId.P2, "no Provinces remaining", "Military Victory"),
        "P2 loses: no Provinces remaining",
    ),
    (
        WinGame(PlayerId.P1, "Honor Victory on 40 Family Honor"),
        "P1 wins: Honor Victory on 40 Family Honor",
    ),
    (
        DestroyProvince(PlayerId.P1, ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 2)),
        "destroy P1's province 2",
    ),
    (GainProvince(PlayerId.P1), "P1 gains a province"),
    (
        CreateBattle(PlayerId.P1, attacking=("a",), defending=("d",)),
        "create a battlefield and fight a battle there",
    ),
    (CreateRaidAttack(PlayerId.P1), "P1 creates a Raid Attack"),
    (Show("a"), "show a"),
    (MoveToHand("a", PlayerId.P1), "a to P1's hand"),
    (Move("shiba", Location.home(PlayerId.P2)), "move shiba to P2's home"),
    (
        GrantModifier("millet", "farm_1", Stat.GOLD_PRODUCTION, 2, Duration.UNTIL_END_OF_TURN),
        "millet grants farm_1 +2 GOLD_PRODUCTION (UNTIL_END_OF_TURN)",
    ),
    (
        GrantMinimum("uncertainty", "shiba", Stat.CHI, 1, Duration.UNTIL_END_OF_TURN),
        "uncertainty gives shiba a minimum CHI of 1 (UNTIL_END_OF_TURN)",
    ),
    (
        GrantAdditionalUse("gojiro", "tetsubo", Duration.UNTIL_END_OF_TURN),
        "gojiro grants tetsubo's abilities an additional use (UNTIL_END_OF_TURN)",
    ),
    (
        GrantStatChangeNegation(
            "toranosuke",
            frozenset({"kisada", "tsuru"}),
            Stat.FORCE,
            StatChanges.PENALTIES,
            Duration.UNTIL_END_OF_TURN,
        ),
        "toranosuke negates penalties to FORCE on kisada, tsuru (UNTIL_END_OF_TURN)",
    ),
    (
        GrantDuelStat("ryusei", "berserker", Stat.FORCE, DUEL_CONSEQUENCES),
        "ryusei gives berserker a duel stat of FORCE (as the duel ends)",
    ),
    (
        PayFavorCost(),
        "the action pays a Favor cost",
    ),
    (
        PutIntoPlay("edict"),
        "put edict into play",
    ),
    (
        PutIntoPlay("terrain", battlefield=1),
        "put terrain into play at battlefield 1",
    ),
    (
        SpendOncePerTurn("miaka", "iweko_miaka_favor_payment"),
        "miaka spends its iweko_miaka_favor_payment for the turn",
    ),
    (
        Evaluate("tashiko", "tashiko", PlayerId.P2),
        "tashiko evaluates tashiko",
    ),
    (
        GrantAbility("kaede", "kaede", ("raider",), Duration.UNTIL_END_OF_TURN),
        "kaede grants kaede an ability (UNTIL_END_OF_TURN)",
    ),
    (
        GrantSeatAbility("ground", PlayerId.P1, ("free_draw",), Duration.UNTIL_END_OF_TURN),
        "ground grants P1's cards an ability (UNTIL_END_OF_TURN)",
    ),
    (
        SpendSeatOncePerTurn(PlayerId.P1, "flashy_technique"),
        "P1 spends flashy_technique for the turn",
    ),
    (
        SpendSeatOncePerGame(PlayerId.P2, "inheritance"),
        "P2 spends inheritance for the game",
    ),
    (TurnOver("P2-SH"), "turn P2-SH over"),
    (
        GrantConditionalModifier(
            "flashy", Condition.ATTACKING, Stat.FORCE, -1, Duration.UNTIL_END_OF_TURN
        ),
        "flashy grants -1 FORCE while attacking (UNTIL_END_OF_TURN)",
    ),
    (
        GrantLobbyBonus("court", PlayerId.P1, 5, Duration.WHILE_SOURCE_IN_PLAY),
        "court gives P1 a +5 Lobby Bonus (WHILE_SOURCE_IN_PLAY)",
    ),
    (
        GrantModifier(
            "walls",
            ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0),
            Stat.PROVINCE_STRENGTH,
            3,
            Duration.UNTIL_END_OF_TURN,
        ),
        "walls grants P2:province:0 +3 PROVINCE_STRENGTH (UNTIL_END_OF_TURN)",
    ),
    (
        RangedAttack(3, "ashigaru", PlayerId.P1),
        "ranged 3 on ashigaru",
    ),
    (
        Fear(4, "hida", PlayerId.P1, compared=Stat.CHI),
        "fear 4 on hida vs CHI",
    ),
    (
        GrantPriority(PlayerId.P1),
        "P1 takes the opportunity to act",
    ),
    (
        AdditionalAction(PlayerId.P1, "source"),
        "P1 takes an additional action",
    ),
    (
        DelayedEffect(GrantPriority(PlayerId.P1), BEGINNING_OF_COMBAT),
        "P1 takes the opportunity to act at the beginning of the Combat Segment",
    ),
    (
        DelayedEffect(GainHonor(PlayerId.P1, 2), DUEL_CONSEQUENCES),
        "P1 gains 2 honor as the duel ends",
    ),
    (
        GrantKeyword("fields", "shinjo_1", "Cavalry", Duration.UNTIL_END_OF_TURN),
        "fields gives shinjo_1 Cavalry (UNTIL_END_OF_TURN)",
    ),
    (
        MoveToDeck("farm_1", DeckKey(PlayerId.P1, Side.DYNASTY), from_bottom=0),
        "move farm_1 into P1's dynasty deck, 0 from bottom",
    ),
    (
        MoveToDeck("farm_1", DeckKey(PlayerId.P2, Side.FATE), from_top=3),
        "move farm_1 into P2's fate deck, 3 from top",
    ),
    (
        Recruit("holding_1", from_province=ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)),
        "recruit holding_1",
    ),
    (Invest("holding_1", 2), "invest 2 in holding_1"),
    (RefillProvince(ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 2)), "refill P1 province 2"),
    (
        RefillProvince(ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0), face_up=True),
        "refill P2 province 0 face-up",
    ),
    (Discard("farm_1", PlayerId.P1), "P1 discards farm_1"),
    (Discard("farm_1", Trait("harvest")), "harvest's trait discards farm_1"),
    (AttachCard("katana", "hero"), "attach katana to hero"),
    (AttachCard("ashigaru", "hero", equip=True), "equip ashigaru to hero"),
    (CreateToken("ashigaru_sote", PlayerId.P1, "farm_1"), "P1 creates ashigaru_sote"),
    (
        CreateToken("ashigaru_sote", PlayerId.P1, "farm_1", attach_to="hero"),
        "P1 creates ashigaru_sote on hero",
    ),
    (
        CreateToken("oni", PlayerId.P2, "mishime", stats=((Stat.FORCE, 4),)),
        "P2 creates oni with FORCE 4",
    ),
    (
        CreateToken("courtier", PlayerId.P1, "courts", clan="Lion"),
        "P1 creates courtier with Lion",
    ),
    (
        CreateToken("oni", PlayerId.P2, "mishime", clan="Crab", stats=((Stat.FORCE, 4),)),
        "P2 creates oni with Crab, FORCE 4",
    ),
    (
        CreateToken("yojimbo", PlayerId.P1, "tsushima", recruit=True),
        "P1 creates and Recruits yojimbo",
    ),
    (DeclareAmount(8), "declare 8"),
    (DeclareOptions(("Invest 2", "Invest 3")), "declare Invest 2, Invest 3"),
    (Banish("oni"), "banish oni"),
    (
        DelayedEffect(Banish("oni"), END_OF_TURN),
        "banish oni at the end of the turn",
    ),
    (Attributed(Bow("farm"), Provenance(acting="plan")), "bow farm"),
    (PayGold(PlayerId.P2, 3, "Colonial Farm"), "P2 pays 3 gold for Colonial Farm"),
    (CounterOnAttachedProvince("wall", WALL, 1), "+1 Wall on wall's province"),
    (
        Unpayable("katana is attached to no Personality"),
        "unpayable: katana is attached to no Personality",
    ),
    (
        PlaceInProvince("farm_1", ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 1)),
        "place farm_1 in P2 province 1",
    ),
    (ShuffleDeck(DeckKey(PlayerId.P1, Side.DYNASTY)), "shuffle P1's dynasty deck"),
    (DelayStraighten("jade_1"), "jade_1 may not straighten until after its next Action Phase"),
    (
        DelayStraighten("guard", until=BEGINNING_OF_TURN, turns=2),
        "guard may not straighten until its second turn from now begins",
    ),
    (
        DelayStraighten("air_1", until=BEGINNING_OF_ACTION_PHASE),
        "air_1 may not straighten until its next Action Phase begins",
    ),
    (RevealProvinces(PlayerId.P1), "reveal P1's provinces"),
    (TurnFaceUp("a"), "turn a face-up"),
    (Simultaneously((Bow("a"), Bow("b"))), "at once: 2 effects"),
    (To(Bow("a"), (Bow("b"),)), "bow a to: 1 effects"),
    (
        Choose(PlayerId.P1, ("a", "b", "c"), 0, 2, "wheat_farm", "wheat_1"),
        "P1 chooses 0-2 of 3 for wheat_farm",
    ),
    (
        DiscardFromHand(PlayerId.P2, 1, PlayerId.P1, PlayerId.P2),
        "P2 discards 1 from hand, chosen by P2",
    ),
    (
        DiscardFromHand(PlayerId.P2, 2, PlayerId.P1, None),
        "P2 discards 2 from hand, at random",
    ),
    (ReshuffleFromHand(PlayerId.P2, 1), "P2 reshuffles 1 from hand at random"),
    (
        Ask(PlayerId.P1, "Destroy Rice Farm to straighten Kobune?", "rice_farm", ("rice_1",)),
        "P1 is asked: Destroy Rice Farm to straighten Kobune?",
    ),
    (
        AskAmount(PlayerId.P1, (2, 4), "How much blood?", "bound_in_blood", "spell_1"),
        "P1 is asked: How much blood?",
    ),
    (
        AskOption(PlayerId.P1, ("P1 gains 1 Honor",), "Whose Honor moves?", "courts", "courts_1"),
        "P1 is asked: Whose Honor moves?",
    ),
    (
        AlternateEffects(
            PlayerId.P1,
            (Bow("ogre"), Destroy("ogre", PlayerId.P1)),
            ("Bow it", "Destroy it"),
            "Bow or destroy Ogre?",
            "hiromu",
        ),
        "P1 chooses: Bow it or Destroy it",
    ),
    (Fear(0, "guard", PlayerId.P1, force_of="hero"), "fear equal to hero's Force on guard"),
    (
        AskDistribution(PlayerId.P1, ("hero", "rival"), 3, "suiteiru_no_oni", "oni_1"),
        "P1 divides 3 among 2 for suiteiru_no_oni",
    ),
    (TakeControl("hero", PlayerId.P2), "P2 takes control of hero"),
    (TakeFavor(PlayerId.P1), "P1 takes the Imperial Favor"),
    (DiscardFavor(PlayerId.P2), "P2 discards the Imperial Favor"),
]


@pytest.mark.parametrize("effect, expected", EFFECTS, ids=[text for _, text in EFFECTS])
def test_an_effect_describes_itself_in_one_line(effect, expected):
    assert effect.describe() == expected


def test_every_effect_has_a_description_here():
    # EFFECTS is hand-written, so effect number thirteen would ship with a describe the ABC forced
    # but wording nobody reviewed.
    described = {type(effect).__name__ for effect, _ in EFFECTS}
    concrete = {
        subclass.__name__
        for base in (Effect, InterruptingEffect)
        for subclass in base.__subclasses__()
        if subclass.__module__ == Effect.__module__ and not inspect.isabstract(subclass)
    }

    assert concrete - described == set()


def test_nesting_groups_does_not_grow_the_line():
    # A cascade that fails to converge is where nesting runs deepest. Inlining children would put the
    # longest line exactly where the trace matters most, so the renderer nests them by depth.
    inner = Simultaneously((Bow("a"), Destroy("b", PlayerId.P1), AdjustCounter("c", WEALTH, 1)))

    assert Simultaneously((inner, inner, inner)).describe() == "at once: 3 effects"


def test_an_effect_without_a_description_cannot_be_instantiated():
    # describe is abstract, so a new effect that forgets it fails at construction rather than
    # rendering as an unreadable dataclass dump inside a trace.
    class Wordless(Effect):
        __slots__ = ()

        def perform(self, game):
            return []

    with pytest.raises(TypeError, match="describe"):
        Wordless()
