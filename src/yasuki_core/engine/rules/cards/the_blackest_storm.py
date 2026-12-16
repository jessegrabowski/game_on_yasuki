from yasuki_core import ruleset
from yasuki_core.engine.rules.abilities.idioms import register_event_entry
from yasuki_core.engine.rules.effects import AdjustCounter, Effect, GainGold
from yasuki_core.engine.rules.vocabulary.game_events import EnteredPlay
from yasuki_core.engine.rules.triggers import TriggerContext, on
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.game_pieces.counters import SINCERITY, WEALTH


# --- Cessation of Hostilities ---

register_event_entry(
    "cessation_of_hostilities",
    ability_keywords=frozenset({keywords.POLITICAL}),
    ruleset=ruleset.ONYX.name,
)


# --- Pawnbroker ---


@on(EnteredPlay, "pawnbroker", ruleset=ruleset.ONYX.name)
def _pawnbroker_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After this Holding enters play, turn each Sincerity token it accrued into a +1GP Wealth
    token."""
    if ctx.event.card_id != ctx.card.id:
        return []
    sincerity = ctx.card.counters.get(SINCERITY.key, 0)
    if sincerity == 0:
        return []
    return [AdjustCounter(ctx.card.id, WEALTH, sincerity)]


# --- The Kurai District Court ---


@on(EnteredPlay, "the_kurai_district_court", ruleset=ruleset.ONYX.name)
def _the_kurai_district_court_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After this Holding enters play, produce one Gold for each Sincerity token it accrued."""
    if ctx.event.card_id != ctx.card.id:
        return []
    sincerity = ctx.card.counters.get(SINCERITY.key, 0)
    if sincerity == 0:
        return []
    return [GainGold(ctx.card.owner, sincerity)]


# --- Unmitigated Disaster ---

register_event_entry(
    "unmitigated_disaster",
    ability_keywords=frozenset({keywords.IAIJUTSU}),
    ruleset=ruleset.ONYX.name,
)
