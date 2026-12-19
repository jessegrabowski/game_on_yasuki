from collections.abc import Callable
from typing import TypeGuard

from yasuki_core.engine.debug import ChooseDebugSeat
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.vocabulary.actions import (
    Action,
    ActivateAbility,
    DeclareAttack,
    Equip,
    Pass,
    PlayInterrupt,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    DECK_TOP,
    STRIKE,
    ArrangeCards,
    AssignUnits,
    ChooseCards,
    ChooseAmount,
    ChooseBattlefield,
    ChooseDistribution,
    ChooseNextTrigger,
    ChooseOption,
    ChoosePayment,
    Confirm,
    DecisionRequest,
    DecisionResponse,
    FocusOrStrike,
    assignment,
    focus_token,
    assignment_token,
)
from yasuki_core.engine.rules.projection import GameView, unit_view
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.factory import build_print, side_of_record
from yasuki_core.game_pieces.text_split import strip_markup
from yasuki_core.ruleset import Ruleset
from yasuki_gui.services.game_runner import SearchView
from yasuki_gui.services.game_host import GameHost
from yasuki_gui.labels import turn_context
from yasuki_gui.ui.battle_view import LaneButton, PendingArmy
from yasuki_gui.ui.dialogs import Dialogs
from yasuki_gui.ui.game_window import GameWindow
from yasuki_gui.ui.images import ImageProvider
from yasuki_gui.ui.prompt_box import ButtonSpec

# How long the board lingers on "Opponent's turn" before the opponent's turn auto-runs.
OPPONENT_TURN_DELAY_MS = 700
# What the debug menu's "Add Gold" hands over.
DEBUG_GOLD = 100


# The prompt-box label for each action a seat takes from a button rather than by clicking a card.
# An action absent here is not offered: a Recruit is invoked from the board, and an action with no
# wording has no way to describe itself to the player.
_ACTION_LABELS: dict[type, str] = {
    Pass: "Pass",
    DeclareAttack: "Declare an attack",
}


def _button_actions(actions: list[Action]) -> list[Action]:
    """The actions the prompt box offers, in the order it lists them."""
    return [action for action in actions if type(action) in _ACTION_LABELS]


def _answered_off_the_board(pending: DecisionRequest) -> bool:
    """Whether a question is answered somewhere other than a board selection: on the prompt's
    buttons or spinner, or from a card's own menu."""
    if isinstance(pending, ChooseCards):
        return pending.names_one_answer
    return isinstance(
        pending,
        ChooseAmount
        | ChooseOption
        | Confirm
        | ChooseBattlefield
        | ChooseDebugSeat
        | FocusOrStrike
        | ChooseNextTrigger,
    )


class Presenter:
    """Turns what the engine wants next into what the player sees, and the player's answers back
    into engine calls.

    What the board is waiting on lives on the board and what the game is waiting on lives in the
    session, so there is no third copy of either here. The one thing it does keep is which units are
    part-way through being assigned: that spans two clicks and belongs to neither.
    """

    def __init__(self, host: GameHost, window: GameWindow) -> None:
        self.host = host
        self.window = window
        # Which duel the player has read and dismissed. Held as the duel's ordinal rather than as
        # the view, which carries live figures: a modifier landing on a Personality that duelled
        # earlier in the turn changes the view and would bring a finished duel back on screen.
        self._duel_read: int | None = None
        window.duel_view.on_continue = self._continue_past_duel

    def present(self) -> None:
        """Set the client up for whatever the engine wants next: the dialog or selection mode the
        human's decision is answered through, or a hand-back to the opponent when the move is not
        the human's. Every path that advances the game ends here, since either seat's input can
        leave a decision owed by either seat."""
        runner, field = self.host.runner, self.window.field
        self._spend_committed()
        pending = runner.pending
        field.halo = self._halo()
        if isinstance(pending, ChoosePayment) and pending.amount == 0:
            # A cost of nothing is not a question: there is no producer to bow and no gold to
            # spend, so asking would put a prompt in front of the seat with one possible answer.
            runner.submit(DecisionResponse())
            self.present()
            return
        search = runner.search_view()
        if search is not None:
            # The candidates are in a deck or a discard pile, so there is nothing on the board to
            # click; a modal dialog lists the pile instead.
            self._open_search(search)
            self.refresh()
            return
        if isinstance(pending, ChooseOption) and pending.maximum > 1:
            # Outcomes long enough to need wrapping, several of which may be ticked, so a panel over
            # the board lists them where the narrow prompt cannot.
            self._open_options(pending)
            self.refresh()
            return
        self.window.options_view.close()
        if isinstance(pending, ChooseDistribution):
            # A division is answered by how many go where, not by which cards were picked, so each
            # chosen card carries a spinner rather than only a selection ring.
            field.begin_allocation(pending.candidates, pending.count)
        elif isinstance(pending, AssignUnits):
            # Units already sent stay pickable: the lane is where they are, and picking them there
            # is how they are brought home or sent somewhere else.
            field.begin_selection({assignment(token)[0] for token in pending.candidates})
        elif pending is not None and not _answered_off_the_board(pending):
            # A payment's candidate producers become selectable and preview as bowed when picked. An
            # amount is named on the prompt's spinner, a yes/no question on its buttons and a
            # trigger from its card's menu, so none of them puts the board into selection mode.
            field.begin_selection(
                pending.candidates, render_bowed=isinstance(pending, ChoosePayment)
            )
        else:
            field.end_selection()
        self.refresh()
        # An owed decision counts as well as held priority: a card can put a question to the
        # opponent while the human keeps priority, and the engine is paused until it is answered.
        opponent_to_move = runner.opponent_holds_priority or runner.opponent_owes_decision
        if pending is None and not runner.game_over and opponent_to_move:
            # A finished game is excluded because the opponent can hold priority on one while
            # running it moves nothing, which would reschedule this forever.
            #
            # Pause only when the turn itself changes hands, so the board's "Opponent's turn" is
            # readable. The opponent also takes a window inside each of the human's Action phases,
            # and stalling on those would put the delay in the middle of the human's own turn.
            beat = OPPONENT_TURN_DELAY_MS if runner.is_opponent_turn else 0
            self.window.root.after(beat, self.run_opponent)

    def _pending_armies(self, view: GameView) -> dict[int, PendingArmy]:
        """The units the player has sent to each battlefield but not yet assigned, by battlefield.

        Board state rather than engine state: units are sent from the card menu and the engine is
        told once, so until then this is the only place the intention exists. The player has
        already decided, so the battle view draws them standing where they were sent.

        Parameters
        ----------
        view : GameView
            The projection the board is being drawn from, read for each unit's Force. The game is
            still read for the cards themselves, which the view indexes by id but does not hand
            back.
        """
        game = self.host.session.game
        waiting: dict[int, list[L5RCard]] = {}
        for card_id, battlefield in self.window.field.assigned_units().items():
            personality = game.table.cards_by_id.get(card_id)
            if personality is not None:
                waiting.setdefault(battlefield, []).append(personality)
        return {
            index: PendingArmy(
                units=tuple(unit_view(game, card) for card in cards),
                # The total resolution would reach, so the lane's Force does not jump when the
                # assignment is answered and the engine starts counting these itself.
                force=sum(view.unit_force.get(card.id, 0) for card in cards),
            )
            for index, cards in waiting.items()
        }

    def _lane_buttons(self) -> dict[int, LaneButton]:
        """What each battlefield offers the player right now.

        Both questions the Attack Phase asks are about a place, so both are answered under the
        lane that place is drawn in. Empty when pressing a lane's button would not be a legal
        move.
        """
        pending = self.host.runner.pending
        if isinstance(pending, ChooseBattlefield):
            return {
                int(token): LaneButton(
                    "Fight here", lambda chosen=token: self.submit_answer((chosen,))
                )
                for token in pending.candidates
            }
        if isinstance(pending, AssignUnits):
            # Every battlefield offers the button for as long as the question is open, grayed until
            # units are picked, so where they could go is visible before any are.
            picked = bool(self.window.field.selection)
            return {
                index: LaneButton(
                    "Assign here", lambda at=index: self.assign_units(at), enabled=picked
                )
                for index in range(self._battlefield_count())
            }
        return {}

    def refresh(self) -> None:
        """Redraw the board and rewrite the prompt from the current state, without advancing it."""
        window = self.window
        view = self.host.runner.view()
        # Backing out or undoing rewinds the tape and replays it onto a fresh table, so the board is
        # repointed here rather than at each of those call sites. One of them used to forget.
        window.field.state = self.host.session.game.table
        window.field.gold = view.gold[view.viewer]
        pending = self.host.runner.pending
        if pending is not None and pending.limits:
            # A limited choice narrows as it is answered: picking a card leaves only what the
            # limits still permit selectable, and taking that pick back opens the board up again.
            window.field.restrict_selection(pending.selectable(self._board_answer()))
        window.field.render_snapshot(view.table, self.host.human_seat, view.stats)
        window.refresh_pile()
        window.phase_bar.refresh(view)
        status, buttons = self._prompt(view)
        window.prompt_box.show(status, buttons, self._spinner_amounts())
        if view.attack is None:
            window.show_battle(None)
        else:
            window.show_battle(
                view.attack,
                self._pending_armies(view),
                self._lane_buttons(),
                selected=frozenset(window.field.selection),
                stats=view.stats,
                halo=window.field.halo,
            )
        self._show_duel(view)
        self._show_look()
        window.opponent_panel.refresh()
        window.human_panel.refresh()

    def _show_look(self) -> None:
        """Keep the look window in step with the engine: open over the cards in view, with the
        current question's candidates offered and the cards already put somewhere gone."""
        runner = self.host.runner
        pending = runner.pending
        asked = self._asks_about_the_look(pending)
        candidates = frozenset(pending.candidates) if asked else frozenset()
        placed = frozenset(self.window.field.selection) if asked else frozenset()
        self.window.show_look(runner.look_cards(), candidates, placed=placed)

    def _asks_about_the_look(
        self, pending: DecisionRequest | None
    ) -> TypeGuard[ChooseCards | ArrangeCards]:
        """Whether the pending question is one about the cards in view."""
        return isinstance(pending, ChooseCards | ArrangeCards) and set(pending.candidates) <= set(
            self.host.runner.looked_at()
        )

    def _halo(self) -> frozenset[str]:
        """The cards waiting on the player: those with a trigger to order, or those an additional
        action may be taken from."""
        runner = self.host.runner
        pending = runner.pending
        if isinstance(pending, ChooseNextTrigger):
            return frozenset(pending.cards)
        if pending is not None or runner.follow_up_source() is None:
            return frozenset()
        return frozenset(
            action.card_id
            for action in runner.legal_actions()
            if isinstance(action, PlayStrategy | Equip | ActivateAbility | PlayInterrupt)
        )

    def _prompt(self, view: GameView) -> tuple[str, list[ButtonSpec]]:
        """What the prompt box should say, and the buttons it should offer, for whatever the engine
        is waiting on."""
        runner = self.host.runner
        pending = runner.pending
        if runner.winner is not None:
            # Announced as the victory rather than the loss: every ending has a winner, and the CR
            # names Military and Dishonor Victory from the survivor's side even though a loss is
            # what triggers them.
            whose = "You win" if runner.winner is self.host.human_seat else "Opponent wins"
            return f"{whose} ({runner.win_reason})", []
        if pending is not None and runner.search_view() is not None:
            # Answered by the search dialog (opened in present), not the board.
            return pending.prompt(), []
        if isinstance(pending, Confirm):
            # A question, not a selection: the subjects are already settled, so the seat answers it
            # rather than picking them off the board. No is grayed when the question refuses it,
            # which leaves cancelling as the way out of an option the seat is committed to.
            buttons: list[ButtonSpec] = [
                ("Yes", lambda asked=pending: self.submit_answer(asked.candidates), True),
                ("No", lambda: self.submit_answer(()), pending.accepts(DecisionResponse())),
            ]
            if runner.can_cancel():
                buttons.append(("Cancel", self.cancel, True))
            return pending.prompt(), buttons
        if isinstance(pending, ChooseNextTrigger):
            return pending.prompt(), self._trigger_buttons(pending)
        if isinstance(pending, ChooseBattlefield):
            # Answered by the button under the lane it picks, not from here. The choice is about
            # the battlefields, and they are what the player is looking at when it is asked.
            return pending.prompt(), []
        if isinstance(pending, AssignUnits):
            # Assigning is a process, and the board carries it: units are picked, sent to a
            # battlefield, and the whole map goes over as the one answer the CR's simultaneous
            # assignment calls for.
            return self._assignment_prompt(), [("Done assigning", self.submit_assignment, True)]
        if isinstance(pending, ChooseOption) and pending.maximum > 1:
            # Answered in the panel that ticks the outcomes (opened in present), not from here.
            return pending.prompt(), []
        if isinstance(pending, ChooseOption):
            # An outcome the card spells out rather than anything on the board: "gain or lose" or
            # "which player". It is read as a list of wordings and answered by picking one.
            return pending.prompt(), self._named_buttons(pending.candidates)
        if isinstance(pending, ChooseCards) and pending.names_one_answer:
            # Only the options. Every card answer is offered on the card it names, because an
            # answer that is a card belongs with the card.
            return pending.prompt(), self._named_buttons(pending.options)
        if isinstance(pending, FocusOrStrike):
            # Only the strike. Every focus source is offered on the card or the deck it comes from,
            # because an option belongs with the thing that produces it, and the prompt box is for
            # answers shaped like yes, no or pass.
            return pending.prompt(), [("Strike", lambda: self.submit_answer((STRIKE,)), True)]
        if isinstance(pending, ChooseDebugSeat):
            # A seat is not a board card, so the answer is a button each, worded by the seat's name.
            seats = self.host.session.game.table.seats
            return pending.prompt(), [
                (seats[PlayerId[name]].name, lambda n=name: self.submit_answer((n,)), True)
                for name in pending.candidates
            ]
        if isinstance(pending, ChooseAmount):
            # The seat names an amount, which can run as high as it can raise, so the panel carries a
            # spinner over the amounts and one button that answers with what it reads.
            return pending.prompt(), [
                ("Spend", self.submit_amount, True),
                ("Cancel", self.cancel, True),
            ]
        if self._asks_about_the_look(pending):
            return self._look_prompt(pending)
        if pending is not None:
            answer = self._board_answer()
            # A payment is picked whole and answered one producer at a time. What makes it
            # finishable is whether the picks cover the cost, not whether this is one legal answer.
            ready = (
                pending.covers_cost(answer)
                if isinstance(pending, ChoosePayment)
                else pending.accepts(answer)
            )
            declinable = isinstance(pending, ChooseCards) and pending.declinable
            if declinable:
                # Declining is a button of its own, so the confirm lights only for a pick to make.
                ready = ready and bool(answer.choices)
            board_buttons: list[ButtonSpec] = [(pending.confirm_label, self.confirm, ready)]
            if declinable:
                board_buttons.append(("Decline", lambda: self.submit_answer(()), True))
            if runner.can_cancel():
                board_buttons.append(("Cancel", self.cancel, True))
            return pending.prompt(answer), board_buttons
        source = runner.follow_up_source()
        if source is not None:
            # An additional action: name the card that granted it, and word the pass as turning it
            # down, whether or not anything it allows can be taken right now.
            return f"Follow-up action from {strip_markup(source.name)}", [
                ("Decline follow-up action", lambda: self.act(Pass()), True)
            ]
        if view.responding_to is not None:
            # A Response Step: say what is being answered, or the Pass button asks the seat to
            # decline something it was never told the name of.
            whose = f"Responses to {view.responding_to}"
        elif view.interrupting is not None:
            # An Interrupt step, the same way: the Interrupts themselves are taken from a card's
            # own menu, and the panel offers Pass.
            whose = f"Interrupts to {view.interrupting}"
        else:
            whose = turn_context(view)
        # Pass and Declare are buttons; a Recruit is invoked by clicking a holding on the board.
        return whose, [
            (_ACTION_LABELS[type(action)], lambda chosen=action: self.act(chosen), True)
            for action in _button_actions(runner.legal_actions())
        ]

    def _look_prompt(self, pending: ChooseCards | ArrangeCards) -> tuple[str, list[ButtonSpec]]:
        """The buttons for a question about the cards in view: Done, which answers with the cards
        put somewhere so far, and, while an arrangement still has cards in the window, Keep Order,
        which puts the rest back as they were looked at. What a card can be done with is offered on
        the card, and Ctrl+Z takes the last one back. None of them is Cancel: the seat has read the
        cards, and the engine refuses to unread them.
        """
        answer = self._board_answer()
        buttons: list[ButtonSpec] = [("Done", self.confirm, pending.accepts(answer))]
        placed = answer.choices
        if isinstance(pending, ArrangeCards) and len(placed) < len(pending.candidates):
            buttons.append(
                ("Keep Order", lambda: self.submit_answer(pending.keeping_order(placed)), True)
            )
        return pending.prompt(answer), buttons

    def on_look_card_clicked(self, card_id: str) -> None:
        """Offer what the question does to a card in the look window, as the one entry of the
        card's menu. A card the question does not offer, or one already put somewhere, offers
        nothing."""
        pending = self.host.runner.pending
        if not self._asks_about_the_look(pending):
            return
        if card_id not in pending.candidates or card_id in self.window.field.selection:
            return
        self.window.popup_at_pointer([(pending.pick_label, lambda: self._place_looked(card_id))])

    def _place_looked(self, card_id: str) -> None:
        """Put ``card_id`` where the question puts it, taking it out of the window, and answer a
        choice once it holds as many cards as it may."""
        field = self.window.field
        field.toggle_selection(card_id)
        pending = self.host.runner.pending
        if isinstance(pending, ChooseCards) and len(field.selection) == pending.maximum:
            self.confirm()
            return
        self.refresh()

    def act(self, action: Action) -> None:
        """Take ``action`` on the human's behalf."""
        self.host.runner.act(action)
        self.present()

    def confirm(self) -> None:
        """Answer the pending decision with the board's current selection.

        A payment is queued rather than sent: the seat picks every producer it means to bow in one
        go, and ``_spend_committed`` feeds them to the engine one answer at a time. A payment the
        pool already covers offers no producers, so there is nothing to queue and it is answered
        here, with the empty answer that bows nothing.
        """
        pending = self.host.runner.pending
        if isinstance(pending, ChoosePayment):
            self.window.field.commit_selection()
            # Guarded rather than unconditional: a payment that still owes gold and has no producer
            # picked stays open for the seat to pick one.
            if not self.window.field.committed and pending.accepts(DecisionResponse()):
                self.host.runner.submit(DecisionResponse())
            self.present()
            return
        self.host.runner.submit(self._board_answer())
        self.window.field.end_selection()
        self.present()

    def _spend_committed(self) -> None:
        """Bow the producers the seat has queued, one answer each, until the payment stops asking.

        It stops early whenever a producer's own window interrupts, so the seat answers that and the
        rest of the queue is spent on the way back through. Anything still queued once the payment
        is over is dropped. Only a question can pause a payment, so anything else pending means the
        payment this queue belonged to has finished.
        """
        runner, field = self.host.runner, self.window.field
        while field.committed and isinstance(runner.pending, ChoosePayment):
            producer = field.take_committed()
            # A queued producer can stop being on offer: another's price destroyed it, or the cost
            # was already covered and this is a different payment's request.
            if producer in runner.pending.candidates:
                runner.submit(DecisionResponse((producer,)))
        if not isinstance(runner.pending, Confirm):
            field.drop_committed()

    def cancel(self) -> None:
        """Back out of a pending payment: drop the announced action and clear the gold
        selection."""
        self.host.runner.cancel()
        self.window.field.drop_committed()
        self.window.field.end_selection()
        self.present()

    def _assignment_menu(self) -> list[ButtonSpec]:
        """What the picked units can do right now, each entry saying whether it is available.

        It acts on the selection rather than on the card the menu was opened from, because picking
        is how a group is expressed.
        """
        field = self.window.field
        return [
            (
                "Unassign units",
                self.unassign_units,
                bool(field.selection) and field.selection_zone is not None,
            ),
        ]

    def assign_units(self, battlefield: int) -> None:
        """Send the picked units to ``battlefield``."""
        field = self.window.field
        field.remember_assignment()
        field.assign_units(field.selection, battlefield)
        self.present()

    def unassign_units(self) -> None:
        """Bring the picked units home from the battlefield they were sent to."""
        field = self.window.field
        field.remember_assignment()
        field.unassign_units(field.selection)
        self.present()

    def _battlefield_count(self) -> int:
        """How many battlefields the declared attack has."""
        attack = self.host.session.game.attack
        return len(attack.battlefields)

    def _spinner_amounts(self) -> tuple[str, ...] | None:
        """The amounts the prompt's spinner steps through, or None when nothing pending names
        one."""
        pending = self.host.runner.pending
        return pending.candidates if isinstance(pending, ChooseAmount) else None

    def _show_duel(self, view: GameView) -> None:
        """Float the duel while one is worth looking at.

        A duel the engine has finished stays up until the player presses Continue, so the totals
        the strike revealed can be read before the board moves on. Only the duel that was dismissed
        is hidden, so the next one opens the panel again however briefly it runs.
        """
        duel = view.duel
        if duel is None or duel.ordinal == self._duel_read:
            self.window.show_duel(None)
            return
        self.window.show_duel(duel, view.stats)

    def _continue_past_duel(self) -> None:
        """Dismiss a finished duel's panel, which the player has now read."""
        duel = self.host.runner.view().duel
        self._duel_read = None if duel is None else duel.ordinal
        self.present()

    def _named_buttons(self, labels: tuple[str, ...]) -> list[ButtonSpec]:
        """A button per answer worded in the prompt box, and Cancel while backing out is allowed."""
        buttons: list[ButtonSpec] = [
            (label, lambda chosen=label: self.submit_answer((chosen,)), True) for label in labels
        ]
        if self.host.runner.can_cancel():
            buttons.append(("Cancel", self.cancel, True))
        return buttons

    def _pick_items(self, card_id: str) -> list[tuple[str, Callable[[], None]]]:
        """The entry one candidate card offers to a question answered by naming one thing, or
        nothing when no such question is open.

        An answer that is a card is offered on the card, so the player gives it by pointing at the
        card, and the prompt box carries the answers that are not cards.
        """
        pending = self.host.runner.pending
        if not isinstance(pending, ChooseCards) or not pending.names_one_answer:
            return []
        if card_id not in pending.candidates:
            return []
        return [(pending.pick_label, lambda: self.submit_answer((card_id,)))]

    def _focus_items(self, token: str) -> list[tuple[str, Callable[[], None]]]:
        """The focus offered for one source, or nothing when the duel is not asking for one.

        A focus is offered on the card or the deck it comes from rather than in the prompt box, so
        the player picks the card by pointing at it.
        """
        pending = self.host.runner.pending
        if not isinstance(pending, FocusOrStrike) or token not in pending.candidates:
            return []
        label = "Focus from the top of the Fate deck" if token == DECK_TOP else "Focus this card"
        return [(label, lambda: self.submit_answer((token,)))]

    def on_deck_activated(self, seat: PlayerId, side: Side) -> None:
        """Offer what a left-clicked deck can do: focus blind off the top of your own Fate deck
        while a duel is asking you to focus or strike."""
        if seat is not self.host.human_seat or side is not Side.FATE:
            return
        self.window.popup_at_pointer(self._focus_items(DECK_TOP))

    def _assignment_prompt(self) -> str:
        """The next thing to do, not a description of the state - this is the step the player has no
        other guide through."""
        field = self.window.field
        if field.selection and field.selection_zone is None:
            picked = len(field.selection)
            return f"{picked} picked at home - press Assign here under the battlefield you want"
        if field.selection:
            picked = len(field.selection)
            return f"{picked} picked at the battlefield - right-click one to recall them"
        if not field.assigned_units():
            return (
                "Click the Personalities you want to attack with, then press a battlefield's button"
            )
        return "Click more Personalities to send, or press Done assigning to fight the battles"

    def submit_assignment(self) -> None:
        """Answer the assignment with every unit that was sent somewhere. Sending nothing keeps the
        whole force home, which the CR allows."""
        placed = self.window.field.assigned_units()
        self.window.field.forget_assignment()
        self.submit_answer(
            tuple(assignment_token(card_id, index) for card_id, index in placed.items())
        )

    def submit_answer(self, choices: tuple[str, ...]) -> None:
        """Answer a yes/no question with the cards it settled on, or nothing for no."""
        self.host.runner.submit(DecisionResponse(choices))
        self.present()

    def submit_amount(self) -> None:
        """Answer a variable Gold cost with the amount the spinner is showing."""
        self.host.runner.submit(DecisionResponse((self.window.prompt_box.amount(),)))
        self.present()

    def _board_answer(self) -> DecisionResponse:
        """The board's selection, as the answer to whatever decision is open."""
        return DecisionResponse(self.window.field.selection)

    def run_opponent(self) -> None:
        """Let the AI take its move, then present whatever the engine wants next."""
        self.host.runner.run_opponent()
        self.present()

    def on_card_activated(self, card_id: str) -> None:
        """Offer what a left-clicked card can do: a face-up Province card's Recruit or Dynasty
        Discard, a hand card's Kharmic, an in-play card's ability, the Inheritance flip, or the
        rulebook Favor abilities on the Favor proxy. The target or payment that follows is picked
        through the board-selection path.

        While an assignment is open the card menu is the assignment menu instead: sending units to
        a battlefield and bringing them back is the only thing a Personality does in the Maneuvers
        Segment. While an Interrupt is offered it is the ways the card can take it.
        """
        runner = self.host.runner
        if isinstance(runner.pending, ChooseNextTrigger):
            self.window.popup_at_pointer(self._trigger_entries(runner.pending, card_id))
            return
        if isinstance(runner.pending, AssignUnits):
            # Right-clicking a card the player has not picked picks it, the way a file manager does:
            # the menu acts on the selection, and a menu that needed an invisible click first would
            # be grayed every time it was opened on the obvious card.
            leader = self.window.field.unit_leader(card_id)
            if leader not in self.window.field.selection:
                self.window.field.toggle_selection(leader)
                self.refresh()
            self.window.popup_at_pointer(self._assignment_menu())
            return
        self._offer_with(
            self._pick_items(card_id) + self._focus_items(focus_token(card_id)),
            runner.province_menu(card_id)
            + runner.hand_menu(card_id)
            + runner.ability_menu(card_id)
            + runner.interrupt_menu(card_id)
            + runner.inheritance_menu(card_id)
            + runner.favor_menu(card_id),
        )

    def on_lane_card_clicked(self, card_id: str) -> None:
        """A left click on a unit standing at a battlefield does what one at home does: while the
        board is selecting, pick or unpick the card, and otherwise open the card's menu.

        A card the question offers is picked itself, so a Follower can be a target. One it does not
        offer stands for its unit, as a click on a Follower picks his Personality while units are
        assigned. The board and the lanes share one selection, so picking here drops anything
        picked at home.
        """
        field = self.window.field
        if not field.selecting:
            self.on_card_activated(card_id)
            return
        picked = card_id if field.is_selectable(card_id) else field.unit_leader(card_id)
        field.toggle_selection(picked)
        self.refresh()

    def on_board_menu(self) -> None:
        """Offer the rulebook abilities. They act on whole zones rather than on a card, so there is
        no card to left-click for them and a right-click on empty board asks instead."""
        self._offer(self.host.runner.board_menu())

    def undo(self, _event=None) -> None:
        """Ctrl+Z: take back the last step of an assignment, unbow the last producer tapped for gold
        while paying, bring the last card put somewhere back into the look window, or undo a
        just-made Dynasty Discard if nothing has happened since.

        An assignment's steps come back one at a time.
        """
        field = self.window.field
        pending = self.host.runner.pending
        if isinstance(pending, AssignUnits):
            if field.undo_assignment():
                self.present()
        elif isinstance(pending, ChoosePayment) or self._asks_about_the_look(pending):
            field.undo_last_selection()
        elif self.host.runner.undo_last():
            field.end_selection()
            self.refresh()

    def cancel_via_escape(self, _event=None) -> None:
        """Escape backs out of the pending decision when the engine allows it. It does nothing
        otherwise, which leaves the board's own Escape (clearing the selection) alone."""
        if self.host.runner.can_cancel():
            self.cancel()

    def debug_gold(self) -> None:
        """Put 100 Gold in the human's pool, from nowhere."""
        self.host.runner.debug_gold(DEBUG_GOLD)
        self.present()

    def debug_card_to_hand(self) -> None:
        """Pick any Fate card in the database and put a copy in the human's hand."""
        self._dialogs().database_search(
            "Add Card to Hand", lambda record: side_of_record(record) is Side.FATE, self._debug_card
        )

    def debug_card_to_province(self) -> None:
        """Pick any Dynasty card in the database, then which Province it fills on the board,
        discarding the card there."""
        self._dialogs().database_search(
            "Add Card to Province",
            lambda record: side_of_record(record) is Side.DYNASTY,
            self._debug_card,
        )

    def debug_spawn_personality(self) -> None:
        """Pick any Personality in the database, then which player it enters play under."""
        self._dialogs().database_search(
            "Spawn Personality",
            lambda record: "Personality" in (record.get("types") or ()),
            self._debug_personality,
        )

    def _debug_card(self, record: dict) -> None:
        self.host.runner.debug_card(
            build_print(record), self.host.token_templates(record["card_id"])
        )
        self.present()

    def _debug_personality(self, record: dict) -> None:
        self.host.runner.debug_personality(
            build_print(record), self.host.token_templates(record["card_id"])
        )
        self.present()

    def _dialogs(self) -> Dialogs:
        root = self.window.root
        return Dialogs(root, ImageProvider(root))

    def load_human_deck(self, path: str) -> None:
        """Deal the decklist at ``path`` to the human and show the game it starts."""
        self.host.load_human_deck(path)
        self.present_new_game()

    def load_opponent_deck(self, path: str) -> None:
        """Deal the decklist at ``path`` to the AI opponent and show the game it starts."""
        self.host.load_opponent_deck(path)
        self.present_new_game()

    def ruleset_in_play(self) -> Ruleset:
        """The rules the live game is played under."""
        return self.host.ruleset

    def play_under(self, ruleset: Ruleset) -> None:
        """Start a fresh game of the same decks under ``ruleset`` and show it."""
        self.host.play_under(ruleset)
        self.present_new_game()

    def present_new_game(self) -> None:
        """Render the game the host has just dealt. Every deck load and ruleset change ends
        here."""
        field = self.window.field
        # Ahead of the relayout below, which rebuilds the panels and reads the seats off this table.
        field.state = self.host.session.game.table
        field.seat = self.host.human_seat
        field.end_selection()
        self.window.relayout_panels()
        self.present()

    def _trigger_entries(
        self, pending: ChooseNextTrigger, card_id: str
    ) -> list[tuple[str, Callable[[], None]]]:
        """The triggered abilities waiting on ``card_id``, one menu entry each, every one
        activating its own at once."""
        return [
            (label, lambda chosen=key: self.submit_answer((chosen,)))
            for key, card, label in zip(pending.candidates, pending.cards, pending.labels)
            if card == card_id
        ]

    def _trigger_buttons(self, pending: ChooseNextTrigger) -> list[ButtonSpec]:
        """A button for each waiting trigger whose card is off the board, in a discard pile, say,
        named for its card."""
        runner = self.host.runner
        table = self.host.session.game.table
        return [
            (
                f"{table.cards_by_id[card].name}: {label}",
                lambda chosen=key: self.submit_answer((chosen,)),
                True,
            )
            for key, card, label in zip(pending.candidates, pending.cards, pending.labels)
            if not runner.on_the_board(card)
        ]

    def _offer(self, items: list[tuple[str, Action]]) -> None:
        """Put a click's available actions in a pointer menu, each entry taking its own action."""
        self._offer_with([], items)

    def _offer_with(
        self, answers: list[tuple[str, Callable[[], None]]], items: list[tuple[str, Action]]
    ) -> None:
        """A pointer menu of ``answers`` to the open decision followed by ``items``, the actions the
        click makes available. The answers lead, because a question the engine is waiting on is
        what the player came to the card for."""
        self.window.popup_at_pointer(
            [
                *answers,
                *((label, lambda chosen=action: self.act(chosen)) for label, action in items),
            ]
        )

    def _open_options(self, pending: ChooseOption) -> None:
        """Float the panel that ticks several outcomes, and submit what is ticked."""

        def on_submit(chosen: tuple[str, ...]) -> None:
            self.host.runner.submit(DecisionResponse(chosen))
            self.present()

        self.window.show_options(
            pending.prompt(),
            pending.candidates,
            lambda ticked: pending.accepts(DecisionResponse(ticked)),
            on_submit,
            self.cancel if self.host.runner.can_cancel() else None,
        )

    def _open_search(self, search: SearchView) -> None:
        """Open the modal pile-search dialog and submit whichever card is picked."""

        def on_pick(card_id: str) -> None:
            self.host.runner.submit(DecisionResponse((card_id,)))
            self.present()

        self._dialogs().card_search(search.panes, search.choosable, on_pick)
