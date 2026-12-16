from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.rulebook.lobby import lobby_bar
from yasuki_core.engine.rules.state import GameState
from yasuki_core.game_pieces.cards import L5RCard


# --- Wasp Sensei ---


@lobby_bar("wasp_sensei", ruleset=ruleset.IMPERIAL.name)
def _wasp_sensei_lobby_bar(game: GameState, card: L5RCard, seat: PlayerId) -> bool:
    """ "You may not Lobby." Its own controller, and nobody else. Its other two lines need no
    handler here."""
    return seat is card.owner
