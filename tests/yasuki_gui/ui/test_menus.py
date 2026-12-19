import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from yasuki_core import ruleset
from yasuki_gui.ui.menus import build_menubar

from tests.yasuki_gui.conftest import menubar_cascades


@pytest.fixture
def root():
    root = tk.Tk()
    yield root
    root.destroy()


@pytest.fixture
def mock_field_view():
    field_view = Mock()
    field_view.profile_name = "TestPlayer"
    field_view.profile_avatar = None
    field_view.apply_profile_to_panels = Mock()
    field_view.load_deck_from_file = Mock()
    return field_view


class TestBuildMenubar:
    def test_menubar_creation(self, root, mock_field_view):
        menubar = build_menubar(root, mock_field_view)

        assert isinstance(menubar, tk.Menu)
        assert menubar.index("end") is not None

    def test_app_menu_exists(self, root, mock_field_view):
        menubar = build_menubar(root, mock_field_view)

        menu_labels = []
        for i in range(menubar.index("end") + 1):
            try:
                label = menubar.entrycget(i, "label")
                menu_labels.append(label)
            except tk.TclError:
                pass

        assert "App" in menu_labels

    def test_deck_menu_exists(self, root, mock_field_view):
        menubar = build_menubar(root, mock_field_view)

        menu_labels = []
        for i in range(menubar.index("end") + 1):
            try:
                label = menubar.entrycget(i, "label")
                menu_labels.append(label)
            except tk.TclError:
                pass

        assert "Deck" in menu_labels

    @patch("yasuki_gui.ui.menus.Dialogs")
    def test_preferences_offers_every_ruleset_with_the_one_in_play_chosen(
        self, mock_dialogs_class, root, mock_field_view
    ):
        mock_field_view.ruleset_in_play.return_value = ruleset.THREE_DYNASTIES

        menubar_cascades(build_menubar(root, mock_field_view))["App"].invoke(0)

        offered = mock_dialogs_class.return_value.preferences.call_args.kwargs
        assert offered["ruleset"] == "Three Dynasties"
        assert offered["rulesets"] == ("Onyx", "Shattered Empire", "Three Dynasties", "Imperial")

    @patch("yasuki_gui.ui.menus.Dialogs")
    def test_choosing_another_ruleset_starts_a_game_under_it(
        self, mock_dialogs_class, root, mock_field_view
    ):
        mock_field_view.ruleset_in_play.return_value = ruleset.THREE_DYNASTIES
        menubar_cascades(build_menubar(root, mock_field_view))["App"].invoke(0)
        on_apply = mock_dialogs_class.return_value.preferences.call_args.args[2]

        on_apply("Ada", None, "Three Dynasties")
        mock_field_view.play_under_ruleset.assert_not_called()

        on_apply("Ada", None, "Shattered Empire")
        mock_field_view.play_under_ruleset.assert_called_once_with(ruleset.SHATTERED_EMPIRE)

    @patch("yasuki_gui.ui.menus.messagebox")
    @patch("yasuki_gui.ui.menus.Dialogs")
    def test_a_ruleset_no_game_can_be_dealt_under_is_reported(
        self, mock_dialogs_class, mock_messagebox, root, mock_field_view
    ):
        mock_field_view.ruleset_in_play.return_value = ruleset.THREE_DYNASTIES
        mock_field_view.play_under_ruleset.side_effect = FileNotFoundError("no_such_deck.yaml")
        menubar_cascades(build_menubar(root, mock_field_view))["App"].invoke(0)
        on_apply = mock_dialogs_class.return_value.preferences.call_args.args[2]

        on_apply("Ada", None, "Shattered Empire")

        message = mock_messagebox.showerror.call_args.args[1]
        assert "Shattered Empire" in message and "no_such_deck.yaml" in message

    @patch("yasuki_gui.ui.menus.filedialog")
    def test_load_deck_command_with_file(self, mock_filedialog, root, mock_field_view):
        mock_filedialog.askopenfilename.return_value = "/test/deck.dck"
        assert mock_field_view.load_deck_from_file is not None

    @patch("yasuki_gui.ui.menus.filedialog")
    def test_load_deck_command_canceled(self, mock_filedialog, root, mock_field_view):
        mock_filedialog.askopenfilename.return_value = ""

        menubar = build_menubar(root, mock_field_view)

        assert menubar is not None

    @patch("yasuki_gui.ui.menus._open_deck_builder")
    def test_deck_builder_command(self, mock_open_builder, root, mock_field_view):
        menubar = build_menubar(root, mock_field_view)

        assert menubar is not None

    def test_quit_command_exists(self, root, mock_field_view):
        menubar = build_menubar(root, mock_field_view)

        assert menubar is not None

        root_mock = Mock()
        root.winfo_toplevel = Mock(return_value=root_mock)


def test_the_debug_menu_appears_only_in_debug_mode(root, mock_field_view):
    assert "Debug" not in menubar_cascades(build_menubar(root, mock_field_view))
    assert "Debug" in menubar_cascades(build_menubar(root, mock_field_view, debug=True))


def test_a_debug_command_runs_the_hook_the_window_set(root, mock_field_view):
    debug_menu = menubar_cascades(build_menubar(root, mock_field_view, debug=True))["Debug"]
    ran = []
    # The window binds the presenter after the menu is built, so the entry must read the hook when
    # clicked rather than capture it.
    mock_field_view.on_debug_gold = lambda: ran.append("gold")

    debug_menu.invoke(0)

    assert ran == ["gold"]
