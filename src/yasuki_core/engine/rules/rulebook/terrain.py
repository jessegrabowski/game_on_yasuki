from dataclasses import replace

from yasuki_core import ruleset
from yasuki_core.engine.rules.abilities.idioms import terrain_entry
from yasuki_core.engine.rules.abilities.registry import register_keyword_ability
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming

TERRAIN_KEYWORD_ENTRY = "terrain_keyword_entry"

# "The ability is technically on the card, but is now granted from the rulebook via the Terrain
# keyword" (Three Dynasties CR, Terrain), so it is left unmarked as a rulebook ability and its
# Strategy is played. Earlier arcs print the ability on each Terrain, which register_terrain models
# card by card.
TERRAIN_KEYWORD_ABILITY = replace(
    terrain_entry(
        timings=(ActionTiming.BATTLE,),
        ability_keywords=frozenset(),
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
    label="Battle: Destroy a Terrain (if able). Put this Terrain into play.",
    key=TERRAIN_KEYWORD_ENTRY,
    from_keyword=keywords.TERRAIN,
)
register_keyword_ability(TERRAIN_KEYWORD_ABILITY)
