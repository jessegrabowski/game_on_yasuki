import tkinter as tk

from yasuki_core import ruleset
from yasuki_core.engine.rules.projection import GameView
from yasuki_core.engine.rules.turn.structure import Phase, TURN_PHASES
from yasuki_core.engine.rules.vocabulary.segments import Segment
from yasuki_gui import theme
from yasuki_gui.labels import PHASE_LABELS


class PhaseBar(tk.Frame):
    """The full-width bottom track of the turn. The phases split the width evenly and the current
    one is filled and marked, so it reads at a glance like a stepper. While an attack is under way a
    second track above it does the same for the segments the game's ruleset walks in an Attack
    Phase, one chip each."""

    def __init__(self, master: tk.Misc):
        super().__init__(master, bg=theme.SURFACE)
        self._segments = tk.Frame(self, bg=theme.SURFACE)
        self._segment_chips: dict[Segment, tk.Label] = {}
        self._segment_names: dict[Segment, str] = {}
        self._segments_ruleset: str | None = None
        self._phases = tk.Frame(self, bg=theme.SURFACE)
        self._phases.pack(side="bottom", fill="x")
        # The turn counter is incidental info, so it sits quietly to the left of the phases, not in
        # a chip.
        self._turn = tk.Label(
            self._phases, bg=theme.SURFACE, fg=theme.INK_DIM, font=theme.serif(11), padx=12
        )
        self._turn.pack(side="left")
        self._chips: dict[Phase, tk.Label] = {}
        for phase in TURN_PHASES:
            chip = tk.Label(self._phases, pady=2)
            chip.pack(side="left", expand=True, fill="both", padx=1)
            self._chips[phase] = chip

    def refresh(self, view: GameView) -> None:
        """Highlight the chip for ``view.phase``, dim the rest, show the turn count, and show the
        segment track while ``view`` has an attack."""
        self._turn.configure(text=f"Turn {view.turn}")
        for phase, chip in self._chips.items():
            _mark(chip, PHASE_LABELS[phase], active=phase is view.phase)
        if view.attack is None:
            self._segments.pack_forget()
            return
        self._lay_out_segments(view.ruleset_name)
        for segment, chip in self._segment_chips.items():
            _mark(chip, self._segment_names[segment], active=segment is view.attack.segment)
        self._segments.pack(side="top", fill="x", pady=(0, 1))

    def _lay_out_segments(self, ruleset_name: str) -> None:
        """Build one chip per segment ``ruleset_name`` walks, once per ruleset."""
        if ruleset_name == self._segments_ruleset:
            return
        for chip in self._segment_chips.values():
            chip.destroy()
        arc = ruleset.named(ruleset_name)
        self._segment_chips = {}
        self._segment_names = {
            segment: arc.segment_name(segment) for segment in arc.attack_segments
        }
        for segment in arc.attack_segments:
            chip = tk.Label(self._segments, pady=2)
            chip.pack(side="left", expand=True, fill="both", padx=1)
            self._segment_chips[segment] = chip
        self._segments_ruleset = ruleset_name


def _mark(chip: tk.Label, label: str, *, active: bool) -> None:
    chip.configure(
        text=f"▶ {label}" if active else label,
        bg=theme.GOLD if active else theme.PANEL,
        fg=theme.ON_DARK if active else theme.INK_DIM,
        font=theme.serif(11, "bold") if active else theme.serif(10),
    )
