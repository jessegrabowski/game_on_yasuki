from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.rulebook.terrain import TERRAIN_KEYWORD_ENTRY
from yasuki_core.engine.rules.vocabulary.actions import PlayStrategy
from yasuki_core.engine.session import EngineSession
from yasuki_core.engine.table import ZoneKey, ZoneRole, location_of

from tests.yasuki_core.engine.builders import combat_segment, personality, terrain

P1, P2 = PlayerId.P1, PlayerId.P2


def _battle(*terrains, arc: ruleset.Ruleset) -> EngineSession:
    return combat_segment(
        [personality("a", owner=P1), personality("d", owner=P2)],
        attackers={"a": 0},
        defenders={"d": 0},
        in_hand=list(terrains),
        arc=arc,
    )


def test_the_terrain_keyword_puts_its_card_into_play_at_the_current_battlefield():
    session = _battle(terrain("ground"), arc=ruleset.THREE_DYNASTIES)

    session.act(P1, PlayStrategy("ground", TERRAIN_KEYWORD_ENTRY))

    table = session.game.table
    assert location_of(table, table.cards_by_id["ground"]).battlefield == 0


def test_the_terrain_keyword_destroys_the_terrain_already_there():
    session = _battle(terrain("first"), terrain("second", owner=P2), arc=ruleset.THREE_DYNASTIES)
    session.act(P1, PlayStrategy("first", TERRAIN_KEYWORD_ENTRY))

    session.act(P2, PlayStrategy("second", TERRAIN_KEYWORD_ENTRY))

    table = session.game.table
    assert [card.id for card in table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards] == ["first"]
    assert location_of(table, table.cards_by_id["second"]).battlefield == 0


def test_the_terrain_keyword_confers_nothing_where_the_ability_is_printed_on_the_card():
    session = _battle(terrain("ground"), arc=ruleset.SHATTERED_EMPIRE)

    assert not any(isinstance(action, PlayStrategy) for action in session.legal_actions(P1))
