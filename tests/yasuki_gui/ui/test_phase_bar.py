import tkinter as tk

import pytest

from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import TableState
from yasuki_core.engine.rules.battle import resolution
from yasuki_core.engine.rules.turn.structure import Phase
from yasuki_core.engine.rules.vocabulary.segments import Segment
from yasuki_core.engine.session import EngineSession
from yasuki_gui.ui.phase_bar import PhaseBar

from tests.yasuki_core.engine.builders import province_card


@pytest.fixture
def root():
    r = tk.Tk()
    r.withdraw()
    yield r
    r.destroy()


def _view(phase: Phase):
    session = EngineSession.start(
        TableState.empty_two_seat(), PlayerId.P1, ruleset=ruleset.SHATTERED_EMPIRE
    )
    session.game.phase = phase
    return session.project(PlayerId.P1)


def test_only_the_current_phase_is_highlighted(root):
    bar = PhaseBar(root)
    bar.refresh(_view(Phase.BATTLE))

    chips = bar._chips
    # The CR calls the engine's BATTLE phase the Attack Phase, and the bar says what the CR says.
    assert chips[Phase.BATTLE].cget("text").endswith("Attack Phase")
    assert chips[Phase.BATTLE].cget("text").startswith("▶")  # the active marker
    assert chips[Phase.ACTION].cget("text") == "Action Phase"  # dimmed, unmarked
    # The active chip is filled; the others are not.
    assert chips[Phase.BATTLE].cget("bg") != chips[Phase.ACTION].cget("bg")


def _attack_view(arc, segment: Segment):
    state = TableState.empty_two_seat()
    province_card(state, "atk-prov0", seat=PlayerId.P1, index=0)
    province_card(state, "prov0", seat=PlayerId.P2, index=0)
    session = EngineSession.start(state, PlayerId.P1, ruleset=arc)
    session.game.phase = Phase.BATTLE
    resolution.declare_attack(session.game, PlayerId.P1)
    session.game.attack.segment = segment
    return session.project(PlayerId.P1)


def test_an_attack_shows_a_chip_for_each_segment_its_ruleset_walks(root):
    bar = PhaseBar(root)

    bar.refresh(_attack_view(ruleset.THREE_DYNASTIES, Segment.CAVALRY_MANEUVERS))

    assert [chip.cget("text") for chip in bar._segment_chips.values()] == [
        "Declaration Segment",
        "Infantry Maneuvers Segment",
        "▶ Cavalry Maneuvers Segment",
        "Fight Battles",
    ]
    assert bar._segments.winfo_manager() == "pack"


def test_the_segment_chips_follow_the_ruleset_and_leave_with_the_attack(root):
    bar = PhaseBar(root)
    bar.refresh(_attack_view(ruleset.THREE_DYNASTIES, Segment.MANEUVERS))

    bar.refresh(_attack_view(ruleset.SHATTERED_EMPIRE, Segment.MANEUVERS))
    assert [chip.cget("text") for chip in bar._segment_chips.values()] == [
        "Declaration Segment",
        "▶ Maneuvers Segment",
        "Fight Battles",
    ]

    bar.refresh(_view(Phase.BATTLE))
    assert bar._segments.winfo_manager() == ""
