import logging
from pathlib import Path

import psycopg
from numpy.random import Generator

from yasuki_core.ruleset import Ruleset
from yasuki_core.database import get_creates_for_cards
from yasuki_core.engine.players import PlayerId
from yasuki_core.game_pieces.factory import build_token_templates
from yasuki_core.game_pieces.prints import TokenTemplates
from yasuki_core.engine.driver import Controls
from yasuki_gui.services.game_runner import GameRunner
from yasuki_core.bots.policies import MilitaryPolicy
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import TableState
from yasuki_core.game_setup import build_state_from_deck
from yasuki_gui.session import build_demo_state

logger = logging.getLogger(__name__)


def _opponent_controls() -> Controls:
    """What drives the AI opponent. One :class:`~.MilitaryPolicy` fills both halves, so the gold it
    chooses to raise, the payments it agrees to and where it sends its units come from the same
    strategy."""
    policy = MilitaryPolicy()
    return Controls(policy, policy)


class GameHost:
    """The game the desktop client is playing: the decks it was dealt from, the live session, and
    the runner driving it.

    Knows nothing about widgets, so a caller that starts or restarts a game is responsible for
    re-rendering afterwards.

    Attributes
    ----------
    human_seat : PlayerId
        The seat the human plays. Who takes the first turn is decided by Family Honor at the deal
        and is not this.
    runner : GameRunner
        Drives the live game. Replaced whenever a new game starts, so read it rather than hold it.
    """

    def __init__(
        self,
        human_deck: Path,
        opponent_deck: Path,
        *,
        ruleset: Ruleset,
        rng: Generator | None = None,
        human_seat: PlayerId = PlayerId.P1,
    ) -> None:
        """Deal the opening game, falling back to the placeholder decks if the deal fails.

        Parameters
        ----------
        human_deck : pathlib.Path
            The decklist dealt to the human.
        opponent_deck : pathlib.Path
            The decklist dealt to the AI opponent.
        ruleset : :class:`~yasuki_core.ruleset.Ruleset`
            The rules every game this host starts is played under.
        rng : numpy.random.Generator, optional
            Deals every game this host starts. Default None, which deals from system entropy,
            since a repeated opening is a defect.
        human_seat : PlayerId, optional
            The seat the human plays. Default P1.
        """
        self._decks = {"human": human_deck, "opponent": opponent_deck}
        self._ruleset = ruleset
        self._rng = rng
        self.human_seat = human_seat
        self.runner = self._deal_or_fall_back()

    @property
    def session(self) -> EngineSession:
        """The live session. Replaced with the runner whenever a new game starts."""
        return self.runner.session

    @property
    def ruleset(self) -> Ruleset:
        """The rules the live game is played under."""
        return self._ruleset

    def play_under(self, ruleset: Ruleset) -> None:
        """Start a fresh game of the same decks under ``ruleset``, which every later game this host
        starts is played under too. A deal that fails leaves the ruleset and the running game as
        they were."""
        runner = self._deal(self._decks, ruleset)
        self._ruleset = ruleset
        self.runner = runner

    def token_templates(self, card_id: str) -> TokenTemplates:
        """The templates of the tokens the card ``card_id`` can create, which a deal fetches for
        the cards it deals and a debug card brings with it."""
        _, tokens = get_creates_for_cards([card_id])
        return tuple(build_token_templates(tokens).items())

    def load_human_deck(self, path: Path | str) -> None:
        """Deal the decklist at ``path`` to the human and start a fresh game."""
        self._reload("human", path)

    def load_opponent_deck(self, path: Path | str) -> None:
        """Deal the decklist at ``path`` to the AI opponent and start a fresh game."""
        self._reload("opponent", path)

    def _reload(self, slot: str, path: Path | str) -> None:
        """Swap one deck and start a fresh game on it, committing neither until the deal succeeds,
        so a deck that cannot be read leaves both the slots and the running game as they were.

        No fallback to the placeholder decks here, unlike the opening deal: a deck the player chose
        and that cannot be read is an error to report, not a reason to deal something else.
        """
        candidate = self._decks | {slot: Path(path)}
        runner = self._deal(candidate, self._ruleset)
        self._decks = candidate
        self.runner = runner

    def _deal(self, decks: dict[str, Path], ruleset: Ruleset) -> GameRunner:
        state, first_player = build_state_from_deck(
            decks["human"],
            opponent_deck_path=decks["opponent"],
            p1_name="You",
            p2_name="Opponent",
            ruleset=ruleset,
            rng=self._rng,
        )
        return self._runner_for(state, first_player, ruleset)

    def _deal_or_fall_back(self) -> GameRunner:
        """Deal the chosen decks, or the DB-free placeholder ones when the database is unreachable
        or a decklist cannot be read, so the client still opens.

        Falls back only on ``OSError`` or ``psycopg.OperationalError``. Any other exception
        propagates.
        """
        try:
            return self._deal(self._decks, self._ruleset)
        except (OSError, psycopg.OperationalError) as exc:
            logger.warning("Could not deal the chosen decks, using the placeholder deck: %s", exc)
            return self._runner_for(*build_demo_state(), self._ruleset)

    def _runner_for(
        self, state: TableState, first_player: PlayerId, ruleset: Ruleset
    ) -> GameRunner:
        session = EngineSession.start(state, first_player, ruleset=ruleset)
        return GameRunner(session, self.human_seat, _opponent_controls())
