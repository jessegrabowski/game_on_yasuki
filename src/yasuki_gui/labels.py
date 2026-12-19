from yasuki_core.engine.rules.projection import GameView
from yasuki_core.engine.rules.turn.structure import Phase
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment
from yasuki_core.ruleset import Ruleset

# The CR's own names for the turn's phases, in its Turn Sequence. The engine's middle phase is
# named BATTLE; the CR calls it the Attack Phase, and the player is shown the CR's name.
PHASE_LABELS: dict[Phase, str] = {
    Phase.ACTION: "Action Phase",
    Phase.BATTLE: "Attack Phase",
    Phase.DYNASTY: "Dynasty Phase",
}


# The Battle Sequence as a lane's foot can print it: four cells across a column the width of a
# card, so the "Segment" three of the four names carry is cut. Here rather than in the ruleset,
# which spells what the arc calls a segment, not how a widget abbreviates it.
BATTLE_SEGMENT_CHIPS: dict[BattleSegment, str] = {
    BattleSegment.ENGAGE: "Engage",
    BattleSegment.COMBAT: "Combat",
    BattleSegment.RESOLUTION: "Resolution",
    BattleSegment.AFTER_RESOLUTION: "After-Resolution",
}


def ruleset_label(ruleset: Ruleset) -> str:
    """The name a player picks ``ruleset`` by."""
    return ruleset.name.replace("_", " ").title()


def turn_context(view: GameView) -> str:
    """Whose turn it is and where in it the seat stands, in the words of the ruleset the game is played under.

    The most specific heading that applies: the segment of the battle being fought once one is
    under way, the segment of the Attack Phase once an attack has been declared, and the phase
    otherwise. The possessive names the active player, even where both seats may act inside the
    turn.
    """
    whose = "Your" if view.active is view.viewer else "Opponent's"
    attack = view.attack
    if attack is None:
        return f"{whose} {PHASE_LABELS[view.phase]}"
    if attack.battle_segment is None or attack.current is None:
        return f"{whose} {attack.segment_name}"
    return f"{whose} {attack.battle_segment_name} at Battlefield {attack.current + 1}"
