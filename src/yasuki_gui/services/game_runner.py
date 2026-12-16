from collections.abc import Iterable
from typing import NamedTuple

from yasuki_core.bots.agents import AutoAgent
from yasuki_core.bots.policies import PassPolicy
from yasuki_core.engine.debug import DebugCard, DebugGold, DebugPersonality
from yasuki_core.engine.driver import Controls, MAX_ACTIONS_PER_ROUND
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules import legality
from yasuki_core.engine.rules.board.queries import remaining_look
from yasuki_core.engine.rules.board.seats import seat_stronghold
from yasuki_core.engine.rules.abilities.registry import (
    ability_for,
    ability_label,
    interrupt_for,
    interrupt_label,
)
from yasuki_core.engine.rules.projection import GameView
from yasuki_core.engine.rules.rulebook.dynasty_discard import is_dynasty_discard
from yasuki_core.engine.rules.rulebook.favor_abilities import is_favor_ability
from yasuki_core.engine.rules.rulebook.inheritance import is_inheritance
from yasuki_core.engine.rules.rulebook.legacy import FIND_RESOLVER
from yasuki_core.engine.rules.rulebook.recruit import (
    PROCLAIM_GAINS,
    RECRUIT_AND_PROCLAIM,
    RECRUIT_WITH_INVEST,
    is_recruit,
)
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.turn.structure import Phase
from yasuki_core.engine.rules.stats.card_values import effective_personal_honor
from yasuki_core.engine.rules.vocabulary.actions import (
    Action,
    ActivateAbility,
    Equip,
    PlayInterrupt,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseCards,
    ChooseNextTrigger,
    Confirm,
    DecisionRequest,
    DecisionResponse,
)
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import ZoneKey, ZoneRole
from yasuki_core.game_pieces.constants import IMPERIAL_FAVOR_ID
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import CardPrint, TokenTemplates


# The places a search can look. Every search dialog offers all three, and disables the ones the
# search in hand does not reach.
PROVINCES_PANE, DECK_PANE, DISCARD_PANE = "Provinces", "Deck", "Discard"
SEARCH_PANES = (PROVINCES_PANE, DECK_PANE, DISCARD_PANE)
# Offered only by a choice that also reaches the battlefield, such as the order of triggers whose
# cards are partly in play and partly in a discard pile.
IN_PLAY_PANE = "In play"

DISCARD_PILES = (ZoneRole.DYNASTY_DISCARD, ZoneRole.FATE_DISCARD)


class SearchView(NamedTuple):
    """A pending choice presented as a search through the piles rather than a board selection.

    Attributes
    ----------
    panes : dict mapping str to list of L5RCard
        The cards each of ``SEARCH_PANES`` offers, in that order. A pane the search does not reach
        maps to an empty list, and the dialog shows it disabled rather than hiding it.
    choosable : set of str
        The ids across every pane the seat may actually take.
    """

    panes: dict[str, list[L5RCard]]
    choosable: set[str]


class GameRunner:
    """Drives a single-player rules game through an :class:`~.EngineSession`.

    The human advances their own turn a phase at a time. When the turn ends, the AI-reserved
    opponent's turn auto-runs until control returns to the human. A decision the human owes is left
    pending for the UI to present. The opponent's decisions are answered by its :class:`~.Agent`.

    Attributes
    ----------
    session : EngineSession
        The authoritative session this runner drives.
    human : PlayerId
        The seat the human plays.
    """

    def __init__(self, session: EngineSession, human: PlayerId, opponent: Controls | None = None):
        self.session = session
        self.human = human
        self._opponent = opponent or Controls(PassPolicy(), AutoAgent())

    def view(self) -> GameView:
        """Return the human's projection: what the board, phase bar, and panels render."""
        return self.session.project(self.human)

    def legal_actions(self) -> list[Action]:
        """Return the actions the human may take right now (empty when it is not their turn)."""
        return self.session.legal_actions(self.human)

    def province_menu(self, card_id: str) -> list[tuple[str, Action]]:
        """The labeled actions offered for a face-up province card, for its left-click menu: a plain
        Recruit plus its second purchase option where one exists (Invest for an Invest holding,
        Proclaim for an own-clan Personality), all labeled with their gold, and a Dynasty Discard.
        Empty when the card offers nothing right now. Kharmic is on the seat's proxy card."""
        game = self.session.game
        card = game.table.cards_by_id[card_id]
        items: list[tuple[str, Action]] = []
        discards: list[tuple[str, Action]] = []
        for action in self.legal_actions():
            if getattr(action, "card_id", None) != card_id:
                continue
            if is_recruit(action):
                pay = _pay(legality.action_gold(game, action))
                if action.ability_key == RECRUIT_WITH_INVEST:
                    items.append((f"Invest: {pay}", action))
                elif action.ability_key == RECRUIT_AND_PROCLAIM:
                    items.append((self._proclaim_label(game, card, pay), action))
                else:
                    items.append((f"Recruit: {pay}", action))
            elif is_dynasty_discard(action):
                discards.append(("Discard from province", action))
        return items + discards

    def _proclaim_label(self, game: GameState, card: L5RCard, pay: str) -> str:
        """The Proclaim entry names the Honor it gains, unless the card offers an alternative
        the seat is asked about after entry, when the amount is not yet decided."""
        label = f"Recruit & Proclaim: {pay}"
        if PROCLAIM_GAINS.holds(card.printed_id, ruleset_name=game.ruleset.name):
            return label
        return f"{label}, gain {effective_personal_honor(game, card)} honor"

    def hand_menu(self, card_id: str) -> list[tuple[str, Action]]:
        """The labeled actions offered for one of the human's hand cards, for its left-click menu:
        an Equip for an attachment, and a Strategy played for its Gold Cost. Empty when the card
        offers nothing right now. Kharmic is on the seat's proxy card.

        Neither Equipping nor playing a Strategy names a target here. Both pay first and are
        pointed at their target on the far side, which is the CR's order for any action (Action
        Sequence steps B and C)."""
        game = self.session.game
        items: list[tuple[str, Action]] = []
        for action in self.legal_actions():
            if getattr(action, "card_id", None) != card_id:
                continue
            if isinstance(action, Equip):
                verb = "Equip & Invest" if action.invest else "Equip"
                if action.discount:
                    verb = f"{verb} for {action.discount} less"
                items.append((f"{verb}: {_pay(legality.action_gold(game, action))}", action))
            elif isinstance(action, PlayStrategy):
                card = game.table.cards_by_id[card_id]
                prices = legality.action_gold(game, action)
                ability = ability_for(game, card, action.ability_key)
                label = "Play this Strategy" if ability is None else ability_label(card, ability)
                items.append((label if prices == (0,) else f"{label} -- {_pay(prices)}", action))
        return items

    def ability_menu(self, card_id: str) -> list[tuple[str, Action]]:
        """Every activated-ability action offered for an in-play card the human controls, each
        labelled with its own ability's description, when it is legal to use now. Empty
        otherwise. A Recruit and a Dynasty Discard are left to :meth:`province_menu`."""
        card = self.session.game.table.cards_by_id[card_id]
        items: list[tuple[str, Action]] = []
        for action in self.legal_actions():
            if (
                isinstance(action, ActivateAbility)
                and action.card_id == card_id
                and not is_dynasty_discard(action)
                and not is_recruit(action)
            ):
                items.append((self._ability_label(card, action), action))
        return items

    def _ability_label(self, card: L5RCard, action: ActivateAbility) -> str:
        ability = ability_for(self.session.game, card, action.ability_key)
        return ability_label(card, ability) if ability is not None else "Activate ability"

    def inheritance_menu(self, card_id: str) -> list[tuple[str, Action]]:
        """The Inheritance ability on the human's rulebook proxy, offered on its own Stronghold
        when it is legal now. Empty for any other card, and for a seat that went first or has
        already spent it."""
        game = self.session.game
        stronghold = seat_stronghold(game, self.human)
        if stronghold is None or stronghold.id != card_id:
            return []
        return [
            (self._ability_label(game.table.cards_by_id[action.card_id], action), action)
            for action in self.legal_actions()
            if is_inheritance(action)
        ]

    def favor_menu(self, card_id: str) -> list[tuple[str, Action]]:
        """The rulebook Favor abilities on the human's Favor ability proxy, offered on the Favor card
        in its hand. Empty for any other card, and for abilities that are not legal now.

        The Favor is not a card and its abilities sit on the player, but the Favor card is where
        the player looks for them, so it is what they are hung off.
        """
        by_id = self.session.game.table.cards_by_id
        card = by_id.get(card_id)
        if card is None or card.printed_id != IMPERIAL_FAVOR_ID or card.owner is not self.human:
            return []
        return [
            (f"Favor: {self._ability_label(by_id[action.card_id], action)}", action)
            for action in self.legal_actions()
            if is_favor_ability(action)
        ]

    def interrupt_menu(self, card_id: str) -> list[tuple[str, Action]]:
        """The Interrupts the open Interrupt step offers the human through ``card_id``, for its
        left-click menu: each the card prints or a keyword on it confers, worded as printed. Empty
        for a card the step offers nothing through, and whenever no step is open."""
        card = self.session.game.table.cards_by_id[card_id]
        items: list[tuple[str, Action]] = []
        for action in self.legal_actions():
            if isinstance(action, PlayInterrupt) and action.card_id == card_id:
                interrupt = interrupt_for(self.session.game, card, action.interrupt_key)
                label = (
                    interrupt_label(card, interrupt)
                    if interrupt is not None
                    else f"Play {card.name}"
                )
                items.append((label, action))
        return items

    def board_menu(self) -> list[tuple[str, Action]]:
        """The labeled abilities on the human's rulebook proxies, for a right-click on the empty
        board. The proxies are never drawn, so the board is the only place they can be offered.
        The Favor abilities are left to :meth:`favor_menu`, and Inheritance to
        :meth:`inheritance_menu`, on the Stronghold it turns over. Empty when none is legal now."""
        game = self.session.game
        proxies = game.table.zones[ZoneKey(self.human, ZoneRole.RULEBOOK)].cards
        items: list[tuple[str, Action]] = []
        for action in self.legal_actions():
            if not isinstance(action, ActivateAbility) or is_favor_ability(action):
                continue
            card = game.table.cards_by_id[action.card_id]
            if card in proxies and not is_inheritance(action):
                items.append((self._ability_label(card, action), action))
        return items

    def legacy_search_pool(self) -> list:
        """The cards the human's Legacy search looks through: its whole dynasty deck plus its
        face-down province cards, for a search dialog to display."""
        return legality.legacy_search_pool(self.session.game, self.human)

    def search_view(self) -> SearchView | None:
        """How to present the pending decision when its candidates are not on the board, or None
        when they all are and the board can carry the selection.

        A choice reaching into a deck or a discard pile has nothing for the player to click, so it
        needs a dialog listing the piles instead. Picking a Province is excepted: the seat points at
        a board position, which it can do whether or not the card sitting there is face-up.
        """
        pending = self.pending
        if pending is None or not pending.candidates:
            return None
        if isinstance(pending, Confirm | ChooseNextTrigger):
            # A question is answered yes or no, and a trigger from its card or the prompt box,
            # wherever the cards happen to sit.
            return None
        if set(pending.candidates) <= set(self.looked_at()):
            return None  # the cards are in view in the look window, not down in a pile
        table = self.session.game.table
        if any(card_id not in table.cards_by_id for card_id in pending.candidates):
            return None  # not cards at all. An Invest amount is answered by buttons
        legacy = isinstance(pending, ChooseCards) and pending.resolver == FIND_RESOLVER
        if not legacy:
            reachable = self._on_the_board()
            if all(card_id in reachable for card_id in pending.candidates):
                return None
        candidates = set(pending.candidates)
        # Legacy names its own pool: it searches face-down Provinces too, which hold no candidate
        # unless a Legacy card happens to be sitting there.
        pool = self.legacy_search_pool() if legacy else self._piles_holding(candidates)
        return SearchView(self._panes(pool), candidates)

    def looked_at(self) -> tuple[str, ...]:
        """The ids of the cards the human is looking at in a deck, still there, top first. Empty
        when no look is open or it is the opponent's."""
        game = self.session.game
        if game.look is None or game.look.seat is not self.human:
            return ()
        return remaining_look(game)

    def look_cards(self) -> list[L5RCard]:
        """The cards of :meth:`looked_at`, for a window to draw."""
        table = self.session.game.table
        return [table.cards_by_id[card_id] for card_id in self.looked_at()]

    def _piles_holding(self, candidates: set[str]) -> list[L5RCard]:
        """Every card in each pile that holds a candidate: the human's own piles, and either seat's
        discard pile, which every player may see. The whole pile is shown so the seat sees what it
        passed over, and only the candidates in it can be taken."""
        table = self.session.game.table
        pool: list[L5RCard] = []
        for deck_key, deck in table.decks.items():
            if deck_key.owner is self.human and any(card.id in candidates for card in deck.cards):
                pool.extend(deck.cards)
        for zone_key, zone in table.zones.items():
            readable = zone_key.owner is self.human or zone_key.role in DISCARD_PILES
            if readable and any(card.id in candidates for card in zone.cards):
                pool.extend(zone.cards)
        # A candidate somewhere no pile covers would otherwise drop out of the dialog entirely.
        found = {card.id for card in pool}
        pool.extend(table.cards_by_id[card_id] for card_id in candidates - found)
        return pool

    def _province_card_ids(self) -> set[str]:
        """Every card sitting in one of the human's Provinces, face-up or not."""
        table = self.session.game.table
        return {
            card.id
            for key, zone in table.zones.items()
            if key.owner is self.human and key.role is ZoneRole.PROVINCE
            for card in zone.cards
        }

    def on_the_board(self, card_id: str) -> bool:
        """Whether a click can reach ``card_id``: in play, in the human's hand, or in a Province."""
        return card_id in self._on_the_board()

    def _on_the_board(self) -> set[str]:
        """The human's cards a click can reach: what is in play, what is in hand, and whatever sits
        in a Province. A Province card counts face-down as well as face-up. The seat picks the
        Province by where it is, not by knowing what is in it."""
        table = self.session.game.table
        return (
            {card.id for card in table.battlefield.cards}
            | {card.id for card in table.zones[ZoneKey(self.human, ZoneRole.HAND)].cards}
            | self._province_card_ids()
        )

    def _panes(self, pool: Iterable[L5RCard]) -> dict[str, list[L5RCard]]:
        """``pool`` bucketed into the panes a search dialog offers, by where each card sits. The
        three of ``SEARCH_PANES`` stay present when nothing was found in them, so the dialog can
        disable them. ``IN_PLAY_PANE`` is added only for a card on the battlefield."""
        table = self.session.game.table
        provinces = self._province_card_ids()
        discards = {
            card.id
            for key, zone in table.zones.items()
            if key.role in DISCARD_PILES
            for card in zone.cards
        }
        in_play = {card.id for card in table.battlefield.cards}
        panes: dict[str, list[L5RCard]] = {name: [] for name in SEARCH_PANES}
        for card in pool:
            if card.id in provinces:
                panes[PROVINCES_PANE].append(card)
            elif card.id in discards:
                panes[DISCARD_PANE].append(card)
            elif card.id in in_play:
                panes.setdefault(IN_PLAY_PANE, []).append(card)
            else:
                panes[DECK_PANE].append(card)
        return panes

    @property
    def loser(self) -> PlayerId | None:
        """The seat that has lost the game, or None while it is ongoing."""
        return self.session.game.loser

    @property
    def loss_reason(self) -> str | None:
        """Why that seat lost, worded for a player, or None while the game is ongoing."""
        return self.session.game.loss_reason

    @property
    def game_over(self) -> bool:
        """Whether the game has ended, however it ended."""
        return self.session.game.game_over

    @property
    def winner(self) -> PlayerId | None:
        """The seat that has won the game, or None while it is ongoing."""
        return self.session.game.winner

    @property
    def win_reason(self) -> str | None:
        """What that seat won, worded for a player, or None while the game is ongoing."""
        return self.session.game.win_reason

    @property
    def is_opponent_turn(self) -> bool:
        """Whether the turn itself belongs to the AI-reserved opponent (as opposed to the human
        merely having handed the opportunity on inside a phase of its own turn)."""
        return self.session.game.active is not self.human

    @property
    def opponent_holds_priority(self) -> bool:
        """Whether the opportunity to act rests with the AI-reserved opponent, so the UI should run
        it. True for the whole of the opponent's turn, and for its window inside each of the human's
        Action phases."""
        return self.session.game.round.priority is not self.human

    @property
    def pending(self) -> DecisionRequest | None:
        """The decision the human must answer, or None when nothing is awaited from them."""
        pending = self.session.game.pending
        return pending if pending is not None and pending.seat is self.human else None

    def follow_up_source(self) -> L5RCard | None:
        """The card whose additional action the human holds the opportunity to take, or None while
        the human holds no such opportunity (CR, Additional Action)."""
        game = self.session.game
        granted_by = game.round.granted_by
        if granted_by is None or game.round.priority is not self.human:
            return None
        return game.table.cards_by_id[granted_by]

    @property
    def opponent_owes_decision(self) -> bool:
        """Whether the engine is waiting on an answer from the AI-reserved opponent.

        A card can put a question to the opponent while priority stays with the human, which is the
        case :attr:`opponent_holds_priority` does not cover. The engine is paused until it is
        answered, so a caller driving the opponent has to check both."""
        pending = self.session.game.pending
        return pending is not None and pending.seat is not self.human

    def act(self, action: Action) -> None:
        """Perform the human's chosen action. Does not run the opponent. The caller checks
        :attr:`opponent_holds_priority` afterwards and runs it so the change stays visible."""
        self.session.act(self.human, action)

    def undo_last(self) -> bool:
        """Undo the human's last action if it was a Dynasty Discard and nothing has happened since.
        Return whether anything was undone, so the caller can re-render only when it did."""
        return self.session.undo_last(self.human)

    def submit(self, response: DecisionResponse) -> None:
        """Answer the human's pending decision. A request whose answer carries more than the chosen
        ids (a payment and its boosts) is answered with that request's own response type."""
        self.session.submit(self.human, response)

    def debug_gold(self, amount: int) -> None:
        """Put ``amount`` Gold in the human's pool from nowhere, on the tape."""
        self.session.debug(DebugGold(self.human, amount))

    def debug_card(self, printed: CardPrint, tokens: TokenTemplates) -> None:
        """Put a new copy of ``printed`` on the table from nowhere, on the tape: a Fate card into
        the human's hand, a Dynasty card into a Province the human then picks on the board. The
        templates of the ``tokens`` it can create come with it."""
        self.session.debug(DebugCard(self.human, self._next_debug_id(), printed, tokens))

    def debug_personality(self, printed: CardPrint, tokens: TokenTemplates) -> None:
        """Put a new copy of the Personality ``printed`` straight into play from nowhere, on the
        tape, under the player the human then picks on the board. The templates of the ``tokens``
        it can create come with it."""
        self.session.debug(DebugPersonality(self.human, self._next_debug_id(), printed, tokens))

    def _next_debug_id(self) -> str:
        """Counts the debug cards already on the table, so a replay makes the same one."""
        taken = {
            card_id
            for card_id in self.session.game.table.cards_by_id
            if card_id.startswith("debug-")
        }
        return f"debug-{len(taken) + 1}"

    def can_cancel(self) -> bool:
        """Whether the human may back out of the pending decision right now."""
        return self.session.can_cancel(self.human)

    def cancel(self) -> None:
        """Back out of the human's pending decision, undoing the action that raised it."""
        self.session.cancel(self.human)

    def run_opponent(self) -> None:
        """Act and answer for the opponent until the engine wants the human again.

        Three cases, all of them the opponent's to clear: its own turn, the window it holds inside
        the human's Action phase, and a decision a card put to it while the human kept priority. Its
        :class:`~.Controls` supply both halves: the policy picks each action, the agent answers the
        decisions those actions raise.

        Returns as soon as the human owes an answer or holds priority with nothing pending, so the
        caller renders between the opponent's work and the human's.

        Raises
        ------
        RuntimeError
            If one Action Round runs past ``MAX_ACTIONS_PER_ROUND``. A round closes only once
            every seat passes consecutively, so a policy that always finds something to take would
            otherwise hang the caller. Every action counts toward the ceiling, a Pass included, and
            the count starts over when the round does.
        """
        game = self.session.game
        round_actions = 0
        # A round is identified by the phase of the turn it belongs to: the record itself is frozen
        # and replaced on every act, so it cannot be compared by identity.
        open_round: tuple[int, Phase] | None = None
        while not game.game_over:
            pending = game.pending
            if pending is not None:
                if pending.seat is self.human:
                    return
                response = self._opponent.agent.decide(pending, self.session.project(pending.seat))
                self.session.submit(pending.seat, response)
            elif game.round.priority is not self.human:
                seat = game.round.priority
                chosen = self._opponent.policy.choose(
                    self.session.project(seat), self.session.legal_actions(seat)
                )
                here = (game.turn, game.phase)
                round_actions = round_actions + 1 if here == open_round else 1
                open_round = here
                if round_actions > MAX_ACTIONS_PER_ROUND:
                    raise RuntimeError(
                        f"an Action Round in {game.phase} ran past {MAX_ACTIONS_PER_ROUND} "
                        f"actions; {seat.name} last chose {chosen}"
                    )
                self.session.act(seat, chosen)
            else:
                return


def _pay(prices: tuple[int, ...]) -> str:
    """The menu wording for paying one of ``prices``, least first: one price, a span read as one
    the way a card prints it, or separate prices listed."""
    if len(prices) == 1:
        return f"Pay {prices[0]} gold"
    if len(prices) == prices[-1] - prices[0] + 1:
        return f"Pay {prices[0]}\u2013{prices[-1]} gold"
    listed = ", ".join(str(price) for price in prices[:-1])
    return f"Pay {listed} or {prices[-1]} gold"
