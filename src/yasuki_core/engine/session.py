from collections.abc import Callable
from dataclasses import dataclass, replace

from yasuki_core.ruleset import Ruleset
from yasuki_core.engine.debug import DebugStep
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import TableState
from yasuki_core.engine.replay.snapshot import InitialRecord
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.turn.structure import RoundKind
from yasuki_core.engine.rules.vocabulary.actions import Action, Pass, PlayInterrupt
from yasuki_core.engine.rules.vocabulary.decisions import DecisionRequest, DecisionResponse
from yasuki_core.engine.rules import legality, projection, triggers
from yasuki_core.engine.rules.rulebook.dynasty_discard import is_dynasty_discard
from yasuki_core.engine.rules.projection import GameView
from yasuki_core.engine.replay.game_log import (
    Act,
    Answer,
    GameInput,
    GameLog,
    build_game,
    act_and_log,
    debug_and_log,
    submit_and_log,
    replay,
)


def _backs_out(pending: DecisionRequest) -> bool:
    return pending.cancellable and not pending.triggered


def _has_shown_cards(game: GameState) -> bool:
    """Whether a seat is looking at cards or what is resolving has already shown one a hidden
    card. Unwinding would not make it forget either."""
    return game.look is not None or triggers.shown_hidden_cards(game)


def _inside_the_interrupt_step(entry: object) -> bool:
    return isinstance(entry, Act) and isinstance(entry.action, Pass | PlayInterrupt)


def _before_the_interrupt_step(entries: list[GameInput], cut: int, seat: PlayerId) -> int:
    """``cut`` moved back past the Interrupt step's entries ending there: the passes and
    Interrupts any seat took, each with the answers it asked, and ``seat``'s own answers between
    them. Stops at anything else, so an answer another seat gave the action itself is never
    walked over."""
    while cut:
        entry = entries[cut - 1]
        if isinstance(entry, Answer) and entry.seat is seat:
            cut -= 1
        elif _inside_the_interrupt_step(entry):
            cut -= 1
        elif isinstance(entry, Answer) and _answers_an_interrupt(entries, cut - 1):
            cut -= 1
        else:
            break
    return cut


def _answers_an_interrupt(entries: list[GameInput], index: int) -> bool:
    """Whether the answer at ``index`` was asked by an Interrupt the same seat took: the nearest
    entry before it that is not that seat's answer is a step entry of the seat's."""
    seat = entries[index].seat
    while index and isinstance(entries[index - 1], Answer) and entries[index - 1].seat is seat:
        index -= 1
    if not index:
        return False
    before = entries[index - 1]
    return _inside_the_interrupt_step(before) and before.seat is seat


def _position(game: GameState, seat: PlayerId) -> tuple:
    """What ``seat`` holds: its scalars, the contents of every zone and deck it owns, and its cards
    in play. Compared across a rewind to tell whether an action reached across the table.

    Keyed by zone rather than ordered, because a Province created mid-game leaves the two states
    holding the same zones in a different order.
    """
    table = game.table
    return (
        table.seats[seat].honor,
        game.gold.get(seat, 0),
        {
            key: tuple(card.id for card in zone.cards)
            for key, zone in table.zones.items()
            if key.owner is seat
        },
        {
            key: tuple(card.id for card in deck.cards)
            for key, deck in table.decks.items()
            if key.owner is seat
        },
        {
            card.id: (card.bowed, card.counters)
            for card in table.battlefield.cards
            if card.owner is seat
        },
    )


@dataclass(slots=True)
class EngineSession:
    """The single surface a client plays a rules-driven game through.

    Owns the authoritative :class:`~.GameState` and the append-only :class:`~.GameLog`, and exposes
    the three engine-to-client channels: a per-seat projection, a legal-action query, decision
    submission, and turn advancement. Every accepted input is recorded, so ``log`` always replays
    to the current ``game``.

    Attributes
    ----------
    game : GameState
        The authoritative game state.
    log : GameLog
        The tape of accepted inputs, replayable to ``game``.
    """

    game: GameState
    log: GameLog

    @classmethod
    def start(
        cls, table: TableState, first_player: PlayerId, *, ruleset: Ruleset, seed: int = 0
    ) -> "EngineSession":
        """Open a session on a dealt ``table``. Snapshot the table into a fresh log, then build the
        live game from that snapshot so the log replays to it exactly.

        Parameters
        ----------
        table : TableState
            The dealt board to play on.
        first_player : PlayerId
            The seat taking the first turn.
        ruleset : :class:`~yasuki_core.ruleset.Ruleset`
            The rules the game is played under.
        seed : int, optional
            The master RNG seed for deterministic replay. Default 0.
        """
        log = GameLog(
            initial=InitialRecord.from_state(table),
            first_player=first_player,
            ruleset=ruleset,
            seed=seed,
        )
        return cls(game=build_game(log), log=log)

    def project(self, seat: PlayerId) -> GameView:
        """Return the view ``seat`` is entitled to."""
        return projection.project(self.game, seat)

    def legal_actions(self, seat: PlayerId) -> list[Action]:
        """Return the free actions ``seat`` may take right now."""
        return legality.legal_actions(self.game, seat)

    def act(self, seat: PlayerId, action: Action) -> None:
        """Perform ``action`` for ``seat`` and record it.

        Raise ``ValueError`` if it is not currently legal for that seat. An action that raises
        part-way through is unwound the way a rejected answer is: see :meth:`submit`.
        """
        if not legality.is_legal(self.game, seat, action):
            raise ValueError(f"{action} is not legal for {seat.name} right now")
        self._drive(lambda: act_and_log(self.game, self.log, action))

    def submit(self, seat: PlayerId, response: DecisionResponse) -> None:
        """Answer the pending decision and record it.

        An answer a handler rejects part-way through leaves the question cleared and the board
        wherever the handler stopped, so the game is rebuilt from the tape before the error
        propagates, and the question is asked again.

        Raise ``RuntimeError`` if no decision is pending, or ``ValueError`` if ``seat`` is not the
        seat being asked or the answer is malformed or illegal.
        """
        pending = self.game.pending
        if pending is None:
            raise RuntimeError("no decision is pending")
        if pending.seat is not seat:
            raise ValueError(f"{seat.name} cannot answer {pending.seat.name}'s decision")
        if not pending.accepts(response):
            raise ValueError("malformed answer to the pending decision")
        self._drive(lambda: submit_and_log(self.game, self.log, response))

    def _drive(self, step: Callable[[], None]) -> None:
        """Run ``step`` against the live game, rebuilding the game from the tape if it raises.

        The tape holds only accepted inputs, so the rebuilt game is the one the failed input was
        offered to, and ``log`` still replays to ``game``.
        """
        try:
            step()
        except Exception:
            self.game = replay(self.log)
            raise

    def debug(self, step: DebugStep) -> None:
        """Apply a developer's step, Gold or a card from nowhere, and record it so the game still
        replays to itself. For a debug client only. Raise ``RuntimeError`` while a decision is
        pending."""
        self._drive(lambda: debug_and_log(self.game, self.log, step))

    def can_cancel(self, seat: PlayerId) -> bool:
        """Whether :meth:`cancel` would take ``seat``'s request right now: a decision of its own is
        pending, the request allows backing out, and the action has shown nobody a card it cannot
        take back. A client offers Cancel on this and nothing else, so it never offers a way out the
        engine then refuses."""
        pending = self.game.pending
        return (
            pending is not None
            and pending.seat is seat
            and _backs_out(pending)
            and not _has_shown_cards(self.game)
        )

    def cancel(self, seat: PlayerId) -> None:
        """Back out of ``seat``'s pending decision, unwinding the whole action that raised it.

        Backing out of one step of a multi-step action undoes every step of it, including the cost
        it has already paid. See :meth:`abort`. Raise ``RuntimeError`` if no decision is pending, or
        ``ValueError`` if ``seat`` is not the seat being asked, the seat is looking at cards, or the
        action cannot be unwound.
        """
        pending = self.game.pending
        if pending is None:
            raise RuntimeError("no decision is pending")
        if pending.seat is not seat:
            raise ValueError(f"{seat.name} cannot cancel {pending.seat.name}'s decision")
        if pending.triggered:
            raise ValueError("a trigger asked the question, and what it reacts to has happened")
        if not pending.cancellable:
            raise ValueError(f"{type(pending).__name__} cannot be canceled")
        if _has_shown_cards(self.game):
            raise ValueError("cards have been looked at, which cannot be taken back")
        if not self.abort(seat):
            raise ValueError("the opportunity has passed; there is nothing left to unwind")

    def abort(self, seat: PlayerId) -> bool:
        """Abandon the action ``seat`` has in flight, unwinding everything it has done so far.

        An ability announced and half-resolved has already paid its cost and may have taken several
        answers. Backing out of any one step has to undo all of them, not just the last. The tape is
        truncated to before the action was announced and the game rebuilt by replay, so the unwind
        reverses whatever the action did without any effect needing its own inverse.

        A decision that reopens on cancel is a later step of one answer, and only that step is
        taken back: the tape loses the answer that raised it, and the decision it answered comes
        back when the tape is replayed.

        Refuse once the action has moved anything another seat holds. Taking back a card an opponent
        has already drawn does not take back their having seen it, so an action that reached across
        the table is committed the moment it did. Refuse likewise while the seat is looking at cards
        in a deck, which it cannot unread, once the action has shown a seat a hidden card, which it
        cannot unsee, for a decision the rules force, for a question a trigger asked, since the
        event it reacts to has already happened, for an action already complete, once another seat
        has resolved a step of its own, and while another seat is the one being asked. An action that has handed the question on is past the point where its announcer may
        take it back.

        Return whether anything was unwound.
        """
        pending = self.game.pending
        if pending is None or not _backs_out(pending) or _has_shown_cards(self.game):
            return False  # nothing in flight, or a decision the seat is not allowed to back out of
        if pending.seat is not seat:
            return False  # another seat is mid-decision; the question is not this seat's to erase
        entries = self.log.entries
        cut = len(entries)
        if pending.reopens_on_cancel:
            # Only the answer that raised this step comes off: the decision it answered comes back
            # when the shorter tape is replayed.
            opened_by = Answer
        else:
            opened_by = Act
            while cut and isinstance(entries[cut - 1], Answer) and entries[cut - 1].seat is seat:
                cut -= 1
            if self.game.round.kind is not RoundKind.INTERRUPT:
                # The question is the action's own, asked once its Interrupt step closed. What the
                # step recorded, passes and Interrupts by any seat with the answers they asked, is
                # not the action that raised it, and the walk goes back past all of it.
                cut = _before_the_interrupt_step(entries, cut, seat)
        opener = entries[cut - 1] if cut else None
        if not isinstance(opener, opened_by) or opener.seat is not seat:
            return False  # the pending decision is not one this seat's own step raised
        rewound = replace(self.log, entries=entries[: cut - 1]).replay()
        others = [other for other in self.game.table.seats if other is not seat]
        if any(_position(rewound, other) != _position(self.game, other) for other in others):
            return False
        del entries[cut - 1 :]
        self.game = rewound
        return True

    def undo_last(self, seat: PlayerId) -> bool:
        """Undo ``seat``'s most recent action when it was a Dynasty Discard and no decision is
        pending. That is the one free action safe to reverse, since it has no cost and does not
        advance the turn. Drop it from the tape and rebuild by replay. Return whether anything
        was undone."""
        if self.game.pending is not None:
            return False
        entries = self.log.entries
        if not entries:
            return False
        last = entries[-1]
        if not isinstance(last, Act) or last.seat is not seat:
            return False
        if not is_dynasty_discard(last.action):
            return False
        entries.pop()
        self.game = replay(self.log)
        return True
