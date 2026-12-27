import pytest

from yasuki_core.engine.rules.rulebook.recruit import RECRUIT_WITH_INVEST, is_recruit
from yasuki_core.engine.players import PlayerId
from yasuki_core import ruleset
from yasuki_core.engine.rules.rulebook.courage_and_honor import COURAGE_INTERRUPT, COURAGE_LABEL
from yasuki_core.engine.rules.rulebook.cycle import is_cycle
from yasuki_core.engine.rules.rulebook.favor_abilities import is_favor_ability
from yasuki_core.engine.rules.rulebook.legacy import is_legacy
from yasuki_core.engine import ops
from yasuki_core.engine.table import TableState, ZoneKey, ZoneRole, DeckKey
from yasuki_core.game_pieces.constants import IMPERIAL_FAVOR_ID, AttachmentType, Side
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import (
    ActionPrint,
    AttachmentPrint,
    FatePrint,
    HoldingPrint,
    PersonalityPrint,
    RingPrint,
    RulebookPrint,
    StrongholdPrint,
)
from yasuki_core.engine.rules.turn.structure import Phase
from yasuki_core.bots.agents import AutoAgent
from yasuki_core.bots.policies import PassPolicy
from yasuki_core.engine.driver import Controls
from tests.yasuki_core.engine.builders import (
    attachment,
    datasheet_favor_ability,
    personality,
    province_card,
    put_in_play,
    register,
    sensei,
    stronghold,
)
from tests.yasuki_core.engine.rules.test_interrupts import DEFENDER, _fear_announced
from tests.yasuki_core.engine.rules.test_kharmic import _table as _kharmic_table
from yasuki_core.engine.rules.rulebook.kharmic import KHARMIC_DRAW, KHARMIC_REFILL
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseCards,
    ChooseDiscard,
    ChooseNextTrigger,
    Confirm,
    DecisionResponse,
)
from yasuki_core.engine.rules.turn import sequence
from yasuki_core.engine.rules.vocabulary.actions import (
    ActivateAbility,
    Equip,
    Pass,
    PlayInterrupt,
    PlayStrategy,
)
from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.abilities.model import Ability, itself
from yasuki_core.engine.rules.abilities.registry import _ABILITIES, register_ability
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming
from yasuki_core.engine.replay.game_log import replay
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.zones import ProvinceZone
from yasuki_gui.services import game_runner as game_runner_module
from yasuki_gui.services.game_runner import GameRunner
from yasuki_core.engine.rules.cards.shattered_empire import ENLIGHTENED_PATH_COPY
from tests.yasuki_core.engine.rules.cards.test_shattered_empire import (
    ENLIGHTENED_PATH,
    _ring,
    _ring_battle,
)
from yasuki_core.engine.rules.rulebook.favor_payment import favor_payer, FAVOR_PAYERS
from yasuki_core.engine.rules.effects import TakeFavor

PASS = Pass()


def _face_up_holding_in_province(state, card_id, gold_cost, printed_id=""):
    holding = _register(
        state,
        L5RCard.of(
            HoldingPrint,
            id=card_id,
            name="H",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            gold_cost=gold_cost,
            printed_id=card_id if printed_id is None else printed_id,
        ),
    )
    holding.turn_face_up()
    province = ProvinceZone(owner=PlayerId.P1)
    province.add(holding)
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)] = province
    return holding


def _to_dynasty(runner):
    """Walk the human to the Dynasty phase the way the client does. Pass, and run the opponent
    whenever it takes the opportunity back."""
    while runner.view().phase is not Phase.DYNASTY:
        if runner.opponent_holds_priority:
            runner.run_opponent()
        else:
            runner.act(PASS)


def _run_opponents_turn(runner):
    """Play the opponent's whole turn, declining the human's Open window inside its Action phase."""
    while runner.view().active is not runner.human:
        if runner.opponent_holds_priority:
            runner.run_opponent()
        else:
            runner.act(PASS)


def _register(state, card):
    state.cards_by_id[card.id] = card
    return card


def _dealt_table(p1_hand: int) -> TableState:
    state = TableState.empty_two_seat()
    for seat in PlayerId:
        state.decks[DeckKey(seat, Side.FATE)].cards = [
            _register(
                state,
                L5RCard.of(
                    FatePrint,
                    id=f"{seat.name}-fd",
                    printed_id=f"{seat.name}-fd",
                    name="F",
                    side=Side.FATE,
                    owner=seat,
                ),
            )
        ]
    hand = state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)]
    for i in range(p1_hand):
        hand.add(
            _register(
                state,
                L5RCard.of(
                    FatePrint,
                    id=f"P1-h{i}",
                    printed_id=f"P1-h{i}",
                    name="H",
                    side=Side.FATE,
                    owner=PlayerId.P1,
                ),
            )
        )
    return state


def _runner(p1_hand: int = 0) -> GameRunner:
    session = EngineSession.start(
        _dealt_table(p1_hand), PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE
    )
    return GameRunner(session, PlayerId.P1)


def test_passing_walks_the_human_through_the_phases():
    runner = _runner()
    assert runner.view().phase is Phase.ACTION

    runner.act(PASS)
    # The opponent may take Open actions in the human's Action phase, so the phase stays open until
    # it has declined its window too.
    assert runner.view().phase is Phase.ACTION
    assert runner.opponent_holds_priority
    runner.run_opponent()
    assert runner.view().phase is Phase.BATTLE

    runner.act(PASS)  # nobody but the active seat may act in the Battle phase
    assert runner.view().phase is Phase.DYNASTY


def test_passing_through_a_quiet_turn_hands_off_then_back():
    runner = _runner(p1_hand=0)  # no discard for either seat
    _to_dynasty(runner)
    runner.act(PASS)  # ends the Dynasty phase, and with it the turn

    assert runner.opponent_holds_priority  # control rests with the opponent, not yet run
    runner.run_opponent()

    # The human holds an Open window inside the opponent's Action phase, so control comes back
    # there rather than at the top of the human's next turn.
    view = runner.view()
    assert view.active is PlayerId.P2 and view.phase is Phase.ACTION
    assert not runner.opponent_holds_priority

    runner.act(PASS)  # decline it
    runner.run_opponent()  # the rest of the opponent's turn

    view = runner.view()
    assert view.active is PlayerId.P1 and view.turn == 3 and view.phase is Phase.ACTION


def test_human_discard_is_left_pending_then_resolved():
    runner = _runner(p1_hand=sequence.MAX_HAND_SIZE)  # 8 held + 1 drawn = 9 at end of turn
    _to_dynasty(runner)
    runner.act(PASS)

    pending = runner.pending
    assert isinstance(pending, ChooseDiscard) and pending.count == 1
    assert not runner.opponent_holds_priority  # still the human's while the discard is owed
    assert runner.legal_actions() == []  # no free action offered until it is answered

    hand = runner.session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].cards
    runner.submit(DecisionResponse((hand[0].id,)))

    assert runner.pending is None
    assert runner.opponent_holds_priority  # the turn has passed; the caller runs the opponent
    _run_opponents_turn(runner)
    assert runner.view().active is PlayerId.P1 and runner.view().turn == 3


def test_the_opponents_window_inside_the_humans_turn_is_not_a_hand_off():
    # The client pauses on a turn hand-off so the board can be read, and must not pause for the
    # window the opponent takes inside the human's own Action phase.
    runner = _runner()
    runner.act(PASS)

    assert runner.opponent_holds_priority  # the opponent has the opportunity
    assert not runner.is_opponent_turn  # but the turn is still the human's


def test_running_the_opponent_stops_on_a_finished_game():
    runner = _runner()
    runner.act(PASS)  # hands the Action-phase window to the opponent
    assert runner.opponent_holds_priority
    # The game ends while the opponent holds the window.
    runner.session.game.lose(
        PlayerId.P2, "failed Legacy", "victory by the opponent's failed Legacy"
    )

    runner.run_opponent()  # returns rather than spinning on a game that offers nobody an action

    assert runner.opponent_holds_priority  # nothing moved


def test_opponents_overfull_turn_auto_discards_without_prompting():
    state = TableState.empty_two_seat()
    for seat in PlayerId:
        state.decks[DeckKey(seat, Side.FATE)].cards = [
            _register(
                state,
                L5RCard.of(
                    FatePrint,
                    id=f"{seat.name}-fd",
                    printed_id=f"{seat.name}-fd",
                    name="F",
                    side=Side.FATE,
                    owner=seat,
                ),
            )
        ]
    p2_hand = state.zones[ZoneKey(PlayerId.P2, ZoneRole.HAND)]
    for i in range(sequence.MAX_HAND_SIZE):
        p2_hand.add(
            _register(
                state,
                L5RCard.of(
                    FatePrint,
                    id=f"P2-h{i}",
                    printed_id=f"P2-h{i}",
                    name="H",
                    side=Side.FATE,
                    owner=PlayerId.P2,
                ),
            )
        )
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE), PlayerId.P1
    )

    _to_dynasty(runner)
    runner.act(PASS)  # end P1's quiet turn
    _run_opponents_turn(runner)  # P2's overfull turn auto-passes and auto-discards

    assert runner.view().active is PlayerId.P1 and runner.view().turn == 3
    assert runner.pending is None  # the opponent's discard resolved without a prompt
    p2_after = runner.session.game.table.zones[ZoneKey(PlayerId.P2, ZoneRole.HAND)].cards
    assert len(p2_after) == sequence.MAX_HAND_SIZE  # 8 held + 1 drawn = 9, auto-trimmed to 8


def test_runner_inputs_stay_replayable():
    runner = _runner(p1_hand=sequence.MAX_HAND_SIZE)
    _to_dynasty(runner)
    runner.act(PASS)
    hand = runner.session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].cards
    runner.submit(DecisionResponse((hand[0].id,)))
    _run_opponents_turn(runner)

    assert replay(runner.session.log) == runner.session.game


def test_province_menu_offers_recruit_with_cost_and_dynasty_discard():
    state = _dealt_table(0)
    state.battlefield.add(
        _register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=PlayerId.P1,
                gold_production=8,
            ),
        )
    )
    _face_up_holding_in_province(state, "P1-buy", gold_cost=5)
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )
    _to_dynasty(runner)

    labels = [label for label, _ in runner.province_menu("P1-buy")]
    assert labels == ["Recruit: Pay 5 gold", "Discard from province"]
    assert runner.ability_menu("P1-buy") == []


def test_province_menu_offers_proclaim_for_an_own_clan_personality():
    state = _dealt_table(0)
    state.battlefield.add(
        _register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=PlayerId.P1,
                clan="Crab",
                gold_production=8,
            ),
        )
    )
    person = _register(
        state,
        L5RCard.of(
            PersonalityPrint,
            id="P1-person",
            printed_id="P1-person",
            name="Hero",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            gold_cost=5,
            clan="Crab",
            personal_honor=2,
        ),
    )
    person.turn_face_up()
    province = ProvinceZone(owner=PlayerId.P1)
    province.add(person)
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)] = province
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )
    _to_dynasty(runner)

    labels = [label for label, _ in runner.province_menu("P1-person")]
    assert labels == [
        "Recruit: Pay 5 gold",
        "Recruit & Proclaim: Pay 5 gold, gain 2 honor",
        "Discard from province",
    ]


def test_province_menu_names_no_amount_for_a_proclaim_the_seat_is_asked_about():
    # Ninube Aitso may Proclaim for 3 Honor instead of her Personal Honor, chosen after she enters
    # play, so the menu cannot yet say what the Proclaim gains.
    state = _dealt_table(0)
    state.battlefield.add(
        _register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=PlayerId.P1,
                clan="Crane",
                gold_production=8,
            ),
        )
    )
    aitso = _register(
        state,
        L5RCard.of(
            PersonalityPrint,
            id="P1-aitso",
            name="Ninube Aitso",
            printed_id="ninube_aitso_doji_yeiko_experienced",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            gold_cost=5,
            clan="Crane",
            personal_honor=0,
        ),
    )
    aitso.turn_face_up()
    province = ProvinceZone(owner=PlayerId.P1)
    province.add(aitso)
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)] = province
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )
    _to_dynasty(runner)

    labels = [label for label, _ in runner.province_menu("P1-aitso")]
    assert "Recruit & Proclaim: Pay 5 gold" in labels


def test_province_menu_drops_recruit_when_it_is_unaffordable():
    state = _dealt_table(0)
    _face_up_holding_in_province(state, "P1-buy", gold_cost=9)  # no producer to pay with
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )
    _to_dynasty(runner)

    labels = [label for label, _ in runner.province_menu("P1-buy")]
    assert labels == ["Discard from province"]


def test_province_menu_is_empty_for_a_stronghold():
    # A stronghold has no gold_cost; clicking it must not reach recruit_cost.
    state = _dealt_table(0)
    state.battlefield.add(
        _register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=PlayerId.P1,
            ),
        )
    )
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )
    assert runner.province_menu("P1-SH") == []


def _dynasty_runner_with_producer(card_id, printed_id, gold_cost):
    state = _dealt_table(0)
    state.battlefield.add(
        _register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=PlayerId.P1,
                gold_production=8,
            ),
        )
    )
    _face_up_holding_in_province(state, card_id, gold_cost=gold_cost, printed_id=printed_id)
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )
    _to_dynasty(runner)
    return runner


def test_province_menu_offers_invest_as_a_second_option():
    runner = _dynasty_runner_with_producer("qm", "questionable_market", gold_cost=1)
    labels = [label for label, _ in runner.province_menu("qm")]
    assert labels == [
        "Recruit: Pay 1 gold",
        "Invest: Pay 3 gold",
        "Discard from province",
    ]


def test_province_menu_labels_a_variable_invest_as_a_range():
    runner = _dynasty_runner_with_producer("rh", "rebuilt_harbor", gold_cost=1)
    labels = [label for label, _ in runner.province_menu("rh")]
    assert "Invest: Pay 2–4 gold" in labels  # base 1 plus 1 to 3 invested


def _runner_with_a_province(p1_hand: int = 0) -> GameRunner:
    """A runner whose seat holds one face-up Province card, so Cycle has something to offer."""
    state = _dealt_table(p1_hand)
    _face_up_holding_in_province(state, "P1-pv", gold_cost=1)
    return GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )


def test_board_menu_offers_legacy_in_the_dynasty_phase():
    # Asserted as label-and-action pairs: the menu pairs each ability with its own wording, and a
    # swap would leave every action-only assertion passing while the player reads the wrong entry.
    runner = _runner(p1_hand=1)  # a hand card to pay the banish cost
    _to_dynasty(runner)

    [(label, action)] = runner.board_menu()
    assert is_legacy(action)
    assert label == (
        "Dynasty: Banish a card from your hand to search your deck and Provinces for a Legacy card. "
        "Put it face up in one of your Provinces, discarding the card there. If you fail to find a "
        "Legacy card, you lose the game."
    )


def test_board_menu_offers_cycle_on_the_opening_turn():
    # Both rulebook abilities live here now, so the menu has to sort them by what is legal rather
    # than by which zone was clicked. Cycle is the Action phase's, Legacy the Dynasty phase's.
    runner = _runner_with_a_province()

    [(label, action)] = runner.board_menu()
    assert is_cycle(action)
    assert label.startswith("Limited: If it is your first turn, choose one or more face-up cards")


def test_board_menu_is_empty_when_no_rulebook_ability_is_legal():
    runner = _runner_with_a_province(p1_hand=1)
    runner.act(PASS)  # Action -> Battle, which is neither ability's phase

    assert runner.board_menu() == []


def test_interrupt_menu_pairs_each_way_to_take_it_with_its_action():
    # The step's ways to answer hang off the cards they spend, each already the action the card
    # menu takes. A rulebook Interrupt reads as the datasheet prints it: the adjustment is the
    # question that follows, not part of the entry.
    okura = "<b>Interrupt:</b> If the action has any :fear:, those effects destroy cards after they bow them."
    session = _fear_announced(
        {DEFENDER: 1}, strategies=(("okura", "okura_is_released", DEFENDER, okura),)
    )
    game_runner = GameRunner(session, DEFENDER)

    assert game_runner.interrupt_menu("P2-courage0") == [
        (COURAGE_LABEL, PlayInterrupt("P2-courage0", COURAGE_INTERRUPT))
    ]
    assert game_runner.interrupt_menu("okura") == [
        (
            "Interrupt: If the action has any :fear:, those effects destroy cards after they bow"
            " them.",
            PlayInterrupt("okura"),
        )
    ]
    assert game_runner.interrupt_menu("guard") == []


def test_interrupt_menu_is_empty_when_no_interrupt_step_is_open():
    game_runner = _runner(p1_hand=1)
    card = game_runner.session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].cards[0]

    assert game_runner.interrupt_menu(card.id) == []


def _runner_with_in_play(card) -> GameRunner:
    state = _dealt_table(0)
    state.battlefield.add(_register(state, card))
    return GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )


def test_ability_menu_offers_millet_farm_activation_in_play():
    millet = L5RCard.of(
        HoldingPrint,
        id="millet",
        name="Millet Farm",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        printed_id="millet_farm",
        keywords=("Farm",),
        gold_production=1,
        text="<b>Open, :bow::</b> Give your target Farm Holding +2GP.",
    )
    runner = _runner_with_in_play(millet)  # Action phase by default
    assert [label for label, _ in runner.ability_menu("millet")] == [
        "Open, :bow:: Give your target Farm Holding +2GP."
    ]


def test_board_menu_lists_proxy_abilities_and_no_card_in_play():
    millet = L5RCard.of(
        HoldingPrint,
        id="millet",
        name="Millet Farm",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        printed_id="millet_farm",
        keywords=("Farm",),
        gold_production=1,
        text="<b>Open, :bow::</b> Give your target Farm Holding +2GP.",
    )
    state = _dealt_table(0)
    _face_up_holding_in_province(state, "P1-pv", gold_cost=1)
    state.battlefield.add(_register(state, millet))
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )

    assert runner.ability_menu("millet")
    assert [is_cycle(action) for _, action in runner.board_menu()] == [True]


def test_ability_menu_is_empty_for_a_card_with_no_ability():
    plain = L5RCard.of(
        HoldingPrint,
        id="plain",
        printed_id="plain",
        name="Plain",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        gold_production=2,
    )
    runner = _runner_with_in_play(plain)
    assert runner.ability_menu("plain") == []


def test_a_kharmic_card_offers_its_kharmic_ability_on_its_own_menu():
    game_runner = GameRunner(
        EngineSession.start(_kharmic_table(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )

    assert [action for _, action in game_runner.ability_menu("P1-k0")] == [
        ActivateAbility("P1-k0", KHARMIC_DRAW)
    ]
    assert [action for _, action in game_runner.ability_menu("P1-pk0")] == [
        ActivateAbility("P1-pk0", KHARMIC_REFILL)
    ]
    assert game_runner.hand_menu("P1-k0") == []


def _equip_runner(*, printed_id: str | None = None) -> GameRunner:
    """A runner with a Personality in play and one attachment in P1's hand, gold enough for both it
    and any Invest it prints. ``printed_id`` names the card the registries key on."""
    state = _dealt_table(0)
    state.battlefield.add(
        _register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=PlayerId.P1,
                gold_production=8,
            ),
        )
    )
    state.battlefield.add(
        _register(
            state,
            L5RCard.of(
                PersonalityPrint,
                id="P1-bearer",
                printed_id="P1-bearer",
                name="Bearer",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
                force=2,
                chi=3,
            ),
        )
    )
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(
        _register(
            state,
            L5RCard.of(
                AttachmentPrint,
                id="P1-katana",
                name="Katana",
                side=Side.FATE,
                owner=PlayerId.P1,
                printed_id="P1-katana" if printed_id is None else printed_id,
                gold_cost=3,
                keywords=("Weapon",),
            ),
        )
    )
    return GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )


def test_a_hand_attachment_offers_equip_priced_at_its_gold_cost():
    # Equipping is reached by clicking the card in hand, so the offer has to hang off the hand menu
    # and has to say the price. The player commits to the target before seeing the payment prompt.
    assert _equip_runner().hand_menu("P1-katana") == [("Equip: Pay 3 gold", Equip("P1-katana"))]


def test_a_hand_strategy_offers_a_play_priced_at_its_gold_cost():
    # Playing a Strategy is reached by clicking the card in hand, the way Equipping is, so the offer
    # has to hang off the hand menu. Without an entry here the action is legal and unreachable.
    runner = _equip_runner()
    state = runner.session.game.table
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(
        _register(
            state,
            L5RCard.of(
                ActionPrint,
                id="P1-killer",
                name="Hired Killer",
                printed_id="hired_killer",
                side=Side.FATE,
                owner=PlayerId.P1,
                gold_cost=2,
                text="<b>Open, :gstar::</b> Destroy a target Personality whose unit's total Gold "
                "Cost equals the amount paid minus 2. Lose 3 Honor.",
            ),
        )
    )

    label, action = runner.hand_menu("P1-killer")[0]

    assert action == PlayStrategy("P1-killer")
    assert label == (
        "Open, :gstar:: Destroy a target Personality whose unit's total Gold Cost equals the "
        "amount paid minus 2. Lose 3 Honor. -- Pay 2 gold"
    )


def test_an_investable_attachment_prices_its_two_equips_apart():
    # Equip and Equip-with-Invest are two legal actions on one card, so the menu shows two entries.
    # Labelled off the bare Gold Cost they render identically, and the player picks blind.
    game_runner = _equip_runner(printed_id="stockpiled_weapon")

    menu = game_runner.hand_menu("P1-katana")

    assert menu == [
        ("Equip: Pay 3 gold", Equip("P1-katana")),
        ("Equip & Invest: Pay 4 gold", Equip("P1-katana", invest=True)),
    ]


def test_an_equip_is_priced_at_what_the_seats_discount_leaves():
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(PlayerId.P1, gold_production=5))
    put_in_play(state, sensei(PlayerId.P1, printed_id="mishime_sensei", keywords=("Shadowlands",)))
    put_in_play(state, personality("shugenja", keywords=("Shugenja",)))
    spell = register(state, attachment("spell", attachment_type=AttachmentType.SPELL, gold_cost=3))
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(spell)
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE), PlayerId.P1
    )

    assert runner.hand_menu("spell") == [("Equip: Pay 1 gold", Equip("spell"))]


def test_a_discounted_equip_is_labelled_apart_from_the_full_price_one():
    state = TableState.empty_two_seat()
    put_in_play(state, stronghold(PlayerId.P1, gold_production=5))
    put_in_play(state, personality("o-win", printed_id="hida_o_win_experienced"))
    blade = register(state, attachment("blade", gold_cost=3, keywords=("Jade",)))
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)].add(blade)
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE), PlayerId.P1
    )

    assert runner.hand_menu("blade") == [
        ("Equip: Pay 3 gold", Equip("blade")),
        ("Equip for 1 less: Pay 2 gold", Equip("blade", discount=1)),
    ]


def _ruins_runner() -> GameRunner:
    """A runner with Repairing the Ruins face-up in a Province, and in each pile it searches one
    Holding it can find plus a Unique one it cannot."""
    state = TableState.empty_two_seat()
    province_card(state, "ruins", printed_id="repairing_the_ruins")

    def holding(card_id, *, unique=False):
        return _register(
            state,
            L5RCard.of(
                HoldingPrint,
                id=card_id,
                name=card_id,
                side=Side.DYNASTY,
                owner=PlayerId.P1,
                printed_id=card_id,
                gold_cost=2,
                is_unique=unique,
            ),
        )

    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        holding("mine"),
        holding("unique-deck", unique=True),
    ]
    discard = state.zones[ZoneKey(PlayerId.P1, ZoneRole.DYNASTY_DISCARD)]
    discard.add(holding("kobune"))
    discard.add(holding("unique-discard", unique=True))
    return GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )


def test_a_search_through_hidden_piles_is_presented_as_a_dialog_not_a_board_selection():
    """Repairing the Ruins' candidates sit in a deck and a discard pile, so there is nothing on the
    board to click. Without a search view the ability is unanswerable."""
    runner_ = _ruins_runner()
    runner_.act(ActivateAbility("ruins"))

    search = runner_.search_view()
    assert search is not None
    assert search.panes["Provinces"] == []  # offered by the nav bar, but disabled
    assert "In play" not in search.panes  # offered only to a choice that reaches the battlefield
    assert search.choosable == {"mine", "kobune"}


def test_a_search_shows_every_card_in_the_piles_it_looked_through():
    """The seat sees what it passed over: each pile is listed whole, with only the legal cards
    takeable. Listing the candidates alone would hide the rest of the deck."""
    runner_ = _ruins_runner()
    runner_.act(ActivateAbility("ruins"))

    search = runner_.search_view()
    assert [card.id for card in search.panes["Deck"]] == ["mine", "unique-deck"]
    assert [card.id for card in search.panes["Discard"]] == ["kobune", "unique-discard"]
    assert search.choosable == {"mine", "kobune"}  # the Unique ones show but cannot be taken


def _trigger_order_runner(candidates: tuple[str, ...]) -> GameRunner:
    state = TableState.empty_two_seat()
    put_in_play(state, register(state, personality("mine")))
    put_in_play(state, register(state, personality("theirs", owner=PlayerId.P2)))
    discard = state.zones[ZoneKey(PlayerId.P2, ZoneRole.DYNASTY_DISCARD)]
    discard.add(register(state, personality("fallen", owner=PlayerId.P2)))
    discard.add(register(state, personality("earlier", owner=PlayerId.P2)))
    runner_ = GameRunner(
        EngineSession.start(state, PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE), PlayerId.P1
    )
    runner_.session.game.pending = ChooseNextTrigger(
        seat=PlayerId.P1, candidates=candidates, cards=candidates, labels=candidates
    )
    return runner_


def test_ordering_triggers_on_cards_in_play_is_answered_on_the_board():
    runner_ = _trigger_order_runner(("mine", "theirs"))

    assert runner_.search_view() is None


def test_a_trigger_on_a_card_in_a_discard_pile_is_not_a_search():
    runner_ = _trigger_order_runner(("mine", "fallen"))

    assert runner_.search_view() is None
    assert not runner_.on_the_board("fallen")


def test_a_board_targeting_ability_takes_no_search_dialog():
    millet = L5RCard.of(
        HoldingPrint,
        id="millet",
        name="Millet Farm",
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        printed_id="millet_farm",
        keywords=("Farm",),
        gold_production=1,
    )
    runner_ = _runner_with_in_play(millet)
    runner_.act(ActivateAbility("millet"))

    assert runner_.pending is not None  # it is asking for a target
    assert runner_.search_view() is None  # but the board carries the selection


def test_a_legacy_search_keeps_its_wider_pool_of_everything_it_looked_through():
    """Legacy shows the whole searched pile with only the Legacy cards takeable, so its pool is
    broader than its candidates. The derived routing must not narrow it to the candidates."""
    state = _dealt_table(p1_hand=1)  # a hand card pays the banish cost
    deck = state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)]
    for index, (card_id, keywords) in enumerate([("legacy-card", ("Legacy",)), ("plain-card", ())]):
        deck.cards.append(
            _register(
                state,
                L5RCard.of(
                    HoldingPrint,
                    id=card_id,
                    printed_id=card_id,
                    name=card_id,
                    side=Side.DYNASTY,
                    owner=PlayerId.P1,
                    keywords=keywords,
                    gold_cost=index,
                ),
            )
        )
    # A face-down Province card: the Legacy placement sacrifices one, and it is picked by where it
    # sits rather than by what it is.
    province = ProvinceZone(owner=PlayerId.P1)
    province.add(
        _register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="pv",
                printed_id="pv",
                name="P",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
                gold_cost=1,
            ),
        )
    )
    state.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)] = province

    runner_ = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )
    runner_.session.game.table.cards_by_id["pv"].turn_face_down()
    _to_dynasty(runner_)
    [(_, legacy)] = runner_.board_menu()
    runner_.act(legacy)

    # The banish cost is paid from hand, which the board shows. That stays a board selection.
    assert runner_.search_view() is None
    runner_.submit(DecisionResponse(("P1-h0",)))

    search = runner_.search_view()
    assert search is not None
    assert "plain-card" in {card.id for card in search.panes["Deck"]}  # shown, but not takeable
    assert search.choosable == {"legacy-card"}

    # Choosing it asks which Province to sacrifice: a board pick, not a second search dialog.
    runner_.submit(DecisionResponse(("legacy-card",)))
    assert runner_.pending is not None
    assert runner_.search_view() is None


def test_a_decision_over_amounts_is_not_mistaken_for_a_search():
    """A variable Invest asks for a number, so its candidates are amounts rather than card ids.
    Looking them up as cards would raise instead of leaving the prompt to answer itself."""
    runner_ = _dynasty_runner_with_producer("rh", "rebuilt_harbor", gold_cost=1)
    runner_.act(ActivateAbility("rh", RECRUIT_WITH_INVEST))

    assert runner_.pending.candidates == ("1", "2", "3")  # amounts, not cards
    assert runner_.search_view() is None


def test_an_ability_targeting_a_province_card_stays_a_board_selection():
    """Shrine of Sincerity acts from play but targets a Sincerity card sitting in a Province. The
    seat picks that Province on the board, so widening the search dialog to cover anything off the
    battlefield would wrongly pull this card into it."""
    state = _dealt_table(0)
    state.battlefield.add(
        _register(
            state,
            L5RCard.of(
                StrongholdPrint,
                id="P1-SH",
                printed_id="P1-SH",
                name="SH",
                side=Side.STRONGHOLD,
                owner=PlayerId.P1,
                gold_production=8,
            ),
        )
    )
    state.battlefield.add(
        _register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="shrine",
                name="Shrine",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
                printed_id="shrine_of_sincerity",
                keywords=("Temple",),
                gold_production=2,
            ),
        )
    )
    province_card(
        state, "target", printed_id="plain_sincerity", keywords=("Sincerity",), index=0, gold_cost=2
    )
    runner_ = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )
    _to_dynasty(runner_)  # the Shrine's ability is a Dynasty action
    runner_.act(ActivateAbility("shrine"))

    assert runner_.pending.candidates == ("target",)  # a card in a Province, not on the field
    assert runner_.search_view() is None


def test_a_yes_no_question_never_becomes_a_search_dialog():
    """A Confirm is answered by its buttons wherever its subjects sit. Routing on candidate location
    alone would send a question about a card in a deck to the search dialog instead of asking it."""
    state = _dealt_table(0)
    buried = _register(
        state,
        L5RCard.of(
            HoldingPrint,
            id="buried",
            printed_id="buried",
            name="Buried",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
        ),
    )
    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [buried]
    runner_ = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )
    runner_.session.game.pending = Confirm(
        seat=PlayerId.P1,
        candidates=("buried",),
        question="Shuffle Buried into your deck?",
        resolver="probe",
    )

    assert runner_.search_view() is None


def _wisdom_runner() -> GameRunner:
    """The human holding Wisdom Gained face-up in a Province, with a Ring findable by each seat and
    a Dynasty deck to refill from."""
    state = _dealt_table(0)
    province_card(state, "wisdom", printed_id="wisdom_gained", name="Wisdom Gained")
    for seat in PlayerId:
        state.decks[DeckKey(seat, Side.FATE)].cards.append(
            _register(
                state,
                L5RCard.of(
                    RingPrint,
                    id=f"{seat.name}-ring",
                    printed_id=f"{seat.name}-ring",
                    name="Ring",
                    side=Side.FATE,
                    owner=seat,
                ),
            )
        )
    state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards = [
        _register(
            state,
            L5RCard.of(
                HoldingPrint,
                id="spare",
                printed_id="spare",
                name="Spare",
                side=Side.DYNASTY,
                owner=PlayerId.P1,
            ),
        )
    ]
    return GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
    )


def test_the_opponent_is_run_for_a_decision_it_owes_inside_the_humans_turn():
    """A card can put a question to the opponent while the human keeps priority. Nothing else will
    answer it: the human has no legal action while the engine is paused, and priority never moves,
    so a runner that only ran the opponent when it held priority left the game stuck for good."""
    runner_ = _wisdom_runner()
    runner_.act(ActivateAbility("wisdom"))
    runner_.submit(DecisionResponse(("wisdom",)))  # the human searches
    runner_.submit(DecisionResponse(("P1-ring",)))  # and takes its Ring

    assert runner_.pending is None  # the question is not the human's to answer
    assert not runner_.opponent_holds_priority  # nor has priority moved
    assert runner_.legal_actions() == []  # so the human is stuck until the opponent answers
    assert runner_.opponent_owes_decision

    runner_.run_opponent()

    assert runner_.session.game.pending is None
    assert runner_.legal_actions() == [PASS]


def test_running_the_opponent_never_answers_a_decision_owed_by_the_human():
    """The opponent runs while it holds priority, and a decision owed by the human can be live at
    that moment. Answering it would play the human's card for them (silently, with the agent's
    choice), so the run stops instead and leaves the question standing."""
    runner_ = _runner()
    runner_.act(PASS)  # hand the Action-phase window to the opponent
    assert runner_.opponent_holds_priority
    asked = Confirm(
        seat=PlayerId.P1, candidates=("P1-fd",), question="Answer this?", resolver="probe"
    )
    runner_.session.game.pending = asked

    runner_.run_opponent()

    assert runner_.session.game.pending is asked
    assert runner_.opponent_holds_priority  # and the opponent's window is still open


def test_the_province_a_spent_event_left_refills_once_the_opponent_has_answered():
    """The Province the Event spent itself out of stands short until the board settles, which it
    cannot do while a decision is owed."""
    runner_ = _wisdom_runner()
    province = runner_.session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.PROVINCE, 0)]
    runner_.act(ActivateAbility("wisdom"))
    runner_.submit(DecisionResponse(("wisdom",)))
    runner_.submit(DecisionResponse(("P1-ring",)))
    assert province.cards == []

    runner_.run_opponent()

    assert [card.id for card in province.cards] == ["spare"]


def _end_humans_turn(runner):
    """Pass the human through its three phases, declining the opponent's window in each."""
    while runner.view().active is runner.human:
        if runner.opponent_holds_priority:
            runner.run_opponent()
        else:
            runner.act(PASS)


class _AlwaysRecruits:
    """A policy that takes the first Recruit it is offered and otherwise passes."""

    name = "always-recruits"

    def choose(self, view, actions):
        return next((action for action in actions if is_recruit(action)), PASS)


class _NeverPasses:
    """A policy that never passes, which is what the round guard exists to stop."""

    name = "never-passes"

    def choose(self, view, actions):
        return next((action for action in actions if not isinstance(action, Pass)), PASS)


def test_the_opponent_takes_the_actions_its_policy_chooses():
    """Its Controls supply both halves. Without a policy the opponent passed every window and never
    built a board, so nothing it was offered ever reached the table."""
    session = EngineSession.start(
        _dealt_table(0), PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE
    )
    province_card(session.game, "farm", seat=PlayerId.P2, gold_cost=0, gold_production=2)
    runner = GameRunner(session, PlayerId.P1, Controls(_AlwaysRecruits(), AutoAgent()))

    _end_humans_turn(runner)
    _run_opponents_turn(runner)  # the opponent's own Dynasty phase, where a Recruit is on offer

    assert "farm" in {card.id for card in session.game.table.battlefield.cards}


def test_the_opponent_still_passes_without_a_policy():
    """The default Controls keep the pre-policy behavior, which every other test here relies on."""
    runner = _runner()

    runner.act(PASS)
    runner.run_opponent()

    assert runner.view().phase is Phase.BATTLE


def test_a_policy_that_never_passes_is_stopped_rather_than_spinning(monkeypatch):
    """A round closes only once every seat passes consecutively, so a policy that always finds
    something to take keeps it open forever and hangs the caller with no way out.

    The ceiling is lowered to 0 for this test rather than driven to its real value.
    """
    monkeypatch.setattr(game_runner_module, "MAX_ACTIONS_PER_ROUND", 0)
    state = _kharmic_table(seat=PlayerId.P2)  # Kharmic is Repeatable Open, so P2 can act here
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
        Controls(_NeverPasses(), AutoAgent()),
    )
    runner.act(PASS)  # hands the opponent its window inside the human's Action phase

    with pytest.raises(RuntimeError, match="ran past"):
        runner.run_opponent()


def test_a_pass_counts_toward_the_round_ceiling(monkeypatch):
    """The driver in :mod:`yasuki_core.engine.driver` counts every action a round takes and starts
    over when the round does. This counts the same way, so the two report the same round as
    runaway."""
    monkeypatch.setattr(game_runner_module, "MAX_ACTIONS_PER_ROUND", 0)
    state = _kharmic_table(seat=PlayerId.P2)
    runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
        PlayerId.P1,
        Controls(PassPolicy(), AutoAgent()),
    )
    runner.act(PASS)  # hands the opponent its window inside the human's Action phase

    with pytest.raises(RuntimeError, match="ran past 0 actions"):
        runner.run_opponent()


def test_ability_menu_offers_one_entry_per_ability_the_card_prints():
    """A card printing two abilities gets two menu entries, each under its own label. The labels
    are what tells them apart, since both actions name the same card."""
    register_ability(
        "test_menu_pair",
        Ability(
            timings=(ActionTiming.OPEN,),
            label="Open: Take the small one",
            cost=no_cost,
            targets=itself,
            effects=lambda game, node, source, target: [],
            hits_every_target=True,
            key="small",
        ),
    )
    register_ability(
        "test_menu_pair",
        Ability(
            timings=(ActionTiming.OPEN,),
            label="Open: Take the large one",
            cost=no_cost,
            targets=itself,
            effects=lambda game, node, source, target: [],
            hits_every_target=True,
            key="large",
        ),
    )

    try:
        card = L5RCard.of(
            HoldingPrint,
            id="pair",
            name="Pair",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            printed_id="test_menu_pair",
            gold_production=1,
        )
        runner = _runner_with_in_play(card)

        assert runner.ability_menu("pair") == [
            ("Open: Take the small one", ActivateAbility("pair", "small")),
            ("Open: Take the large one", ActivateAbility("pair", "large")),
        ]
    finally:
        _ABILITIES.pop("test_menu_pair", None)


def _favor_runner(
    p1_hand: int = 0, *, arc: ruleset.Ruleset = ruleset.SHATTERED_EMPIRE
) -> GameRunner:
    """A runner whose seat holds the Imperial Favor, so its proxy is in hand to be clicked."""
    state = _dealt_table(p1_hand)
    state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
        name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
    )
    game_runner = GameRunner(
        EngineSession.start(state, PlayerId.P1, seed=3, ruleset=arc),
        PlayerId.P1,
    )
    TakeFavor(PlayerId.P1).perform(game_runner.session.game)
    return game_runner


def _favor_proxy_id(game_runner: GameRunner) -> str:
    hand = game_runner.session.game.table.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)]
    return next(card.id for card in hand.cards if card.printed_id == IMPERIAL_FAVOR_ID)


DATASHEET_DRAW = (
    "Favor: Political Open, :favor:: If it is your turn, discard a Fate card to draw a card."
)


@pytest.mark.parametrize(
    ("arc", "label", "key"),
    [
        (ruleset.ONYX, DATASHEET_DRAW, "discard_to_draw"),
        (ruleset.SHATTERED_EMPIRE, DATASHEET_DRAW, "discard_to_draw"),
        (ruleset.IMPERIAL, "Favor: Political Limited: Draw a Fate card.", "draw"),
    ],
    ids=["onyx", "shattered_empire", "imperial"],
)
def test_the_favor_card_offers_the_arcs_favor_abilities(arc, label, key):
    # Label and action together: the Favor card carries every arc's abilities through one menu, so
    # a mismatched pairing would have the player read one ability and take another.
    game_runner = _favor_runner(p1_hand=1, arc=arc)  # a Fate card to discard for the ShE ability

    [(offered_label, action)] = game_runner.favor_menu(_favor_proxy_id(game_runner))
    assert offered_label == label
    assert is_favor_ability(action) and action.ability_key == key


def test_the_board_menu_leaves_the_favor_abilities_to_the_favor_card():
    game_runner = _favor_runner(p1_hand=1)

    assert datasheet_favor_ability("discard_to_draw") in game_runner.legal_actions()
    assert not any(is_favor_ability(action) for _, action in game_runner.board_menu())


def test_an_ordinary_hand_card_offers_no_favor_ability():
    """The abilities hang off the proxy, so clicking the card that would be discarded for one must
    not offer it as well."""
    game_runner = _favor_runner(p1_hand=1)

    assert game_runner.favor_menu("P1-h0") == []


def test_another_rulebook_proxy_in_hand_offers_no_favor_ability():
    game_runner = _favor_runner(p1_hand=1)
    other_proxy = ops.spawn_token(
        game_runner.session.game.table,
        "P1-other-proxy",
        RulebookPrint(name="Other Proxy", side=Side.FATE, printed_id="test_other_proxy"),
        PlayerId.P1,
        dest=ZoneKey(PlayerId.P1, ZoneRole.HAND),
    )

    assert game_runner.favor_menu(other_proxy.id) == []


def test_the_favor_proxy_offers_nothing_it_cannot_pay_for():
    """The ShE ability discards a Fate card alongside the Favor, and the proxy is not one, so a hand
    holding only the proxy cannot take it."""
    game_runner = _favor_runner()

    assert game_runner.favor_menu(_favor_proxy_id(game_runner)) == []


def test_taking_a_favor_ability_from_the_menu_runs_it():
    """The menu's action is the one the engine takes, so what the player clicks is playable
    as-is."""
    game_runner = _favor_runner(p1_hand=1)
    _label, action = game_runner.favor_menu(_favor_proxy_id(game_runner))[0]

    game_runner.act(action)

    assert isinstance(game_runner.pending, ChooseCards), (
        "the discard the ability charges is asked for"
    )
    assert game_runner.pending.candidates == ("P1-h0",), "the proxy is not a card it can spend"


def test_a_rivals_favor_proxy_offers_the_human_nothing():
    favor_payer("test_favor_payer")(lambda game, card: [])
    try:
        state = _dealt_table(p1_hand=1)
        state.creatable_tokens[IMPERIAL_FAVOR_ID] = RulebookPrint(
            name="The Imperial Favor", side=Side.FATE, printed_id=IMPERIAL_FAVOR_ID
        )
        payer = L5RCard.of(
            HoldingPrint,
            id="payer",
            name="Payer",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
            printed_id="test_favor_payer",
        )
        state.battlefield.add(_register(state, payer))
        game_runner = GameRunner(
            EngineSession.start(state, PlayerId.P1, seed=3, ruleset=ruleset.SHATTERED_EMPIRE),
            PlayerId.P1,
        )
        TakeFavor(PlayerId.P2).perform(game_runner.session.game)
        rivals_proxy = next(
            card.id
            for card in game_runner.session.game.table.zones[
                ZoneKey(PlayerId.P2, ZoneRole.HAND)
            ].cards
            if card.printed_id == IMPERIAL_FAVOR_ID
        )

        assert datasheet_favor_ability("discard_to_draw") in game_runner.legal_actions(), (
            "the payer makes the ability legal for the human, which is what the menu is guarding"
        )
        assert game_runner.favor_menu(rivals_proxy) == []
    finally:
        FAVOR_PAYERS.pop("test_favor_payer", None)


def test_a_ring_in_the_discard_pile_offers_the_enlightened_paths_follow_up():
    session = _ring_battle(
        in_play=(stronghold(PlayerId.P1, printed_id=ENLIGHTENED_PATH),),
        discarded=(_ring("fire", "ring_of_fire"),),
    )
    runner = GameRunner(session, PlayerId.P1)
    runner.act(ActivateAbility("P1-SH"))
    runner.submit(DecisionResponse(("fire",)))

    offered = [action for _, action in runner.ability_menu("fire")]

    assert offered == [ActivateAbility("fire", ENLIGHTENED_PATH_COPY)]
