from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.rulebook.lobby import lobby_bar
from yasuki_core.engine.rules.state import GameState
from yasuki_core.game_pieces.cards import L5RCard


# --- Miya Shoin ---


@lobby_bar("miya_shoin")
def _miya_shoin_lobby_bar(game: GameState, card: L5RCard, seat: PlayerId) -> bool:
    """ "Other players may not Lobby": everyone but his controller. The ability he grants them to
    take control of him has no handler yet."""
    return seat is not card.owner
