import tkinter as tk
from unittest.mock import Mock

import pytest

from yasuki_gui.ui.dialogs import Dialogs
from yasuki_gui.ui.images import ImageProvider


@pytest.fixture
def root():
    root = tk.Tk()
    yield root
    root.destroy()


@pytest.fixture
def image_provider(root):
    return ImageProvider(root)


@pytest.fixture
def dialogs(root, image_provider):
    return Dialogs(root, image_provider)


def _descendants(widget: tk.Misc) -> list[tk.Misc]:
    children = widget.winfo_children()
    return children + [each for child in children for each in _descendants(child)]


class TestDialogs:
    def test_initialization(self, root, image_provider):
        dialogs = Dialogs(root, image_provider)

        assert dialogs.toplevel is root
        assert dialogs.images is image_provider

    def test_deck_reveal_top(self, dialogs):
        mock_deck_visual = Mock()
        mock_deck_visual.label = "Test Deck"

        dialogs.deck_reveal_top(mock_deck_visual)

    def test_preferences_hands_back_the_name_and_the_ruleset_picked(self, root, dialogs):
        on_apply = Mock()
        dialogs.preferences(
            "TestPlayer",
            None,
            on_apply,
            ruleset="Three Dynasties",
            rulesets=("Shattered Empire", "Three Dynasties"),
        )
        widgets = _descendants(root)
        picker = next(widget for widget in widgets if isinstance(widget, tk.OptionMenu))
        ok = next(
            widget
            for widget in widgets
            if isinstance(widget, tk.Button) and widget.cget("text") == "OK"
        )
        assert root.getvar(str(picker.cget("textvariable"))) == "Three Dynasties"

        root.setvar(str(picker.cget("textvariable")), "Shattered Empire")
        ok.invoke()

        on_apply.assert_called_once_with("TestPlayer", None, "Shattered Empire")
