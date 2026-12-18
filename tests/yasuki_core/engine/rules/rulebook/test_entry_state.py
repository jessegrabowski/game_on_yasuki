import pytest

from yasuki_core.engine.rules.rulebook.entry_state import (
    ENTRY_STATES,
    EntryState,
    enter_in_entry_state,
    entry_state,
    entry_state_of,
)

from tests.yasuki_core.engine.builders import holding, personality, two_seat_game


def test_a_second_entry_state_for_one_card_is_refused():
    entry_state("guard_probe")(lambda game, card: EntryState())

    try:
        with pytest.raises(ValueError, match="guard_probe already names the state"):
            entry_state("guard_probe")(lambda game, card: EntryState())
    finally:
        ENTRY_STATES.pop("guard_probe")


def test_the_rulebook_bows_an_entering_holding_and_leaves_a_personality_as_he_stands():
    game = two_seat_game()

    assert entry_state_of(game, holding("farm")) == EntryState(bowed=True, dishonorable=None)
    assert entry_state_of(game, personality("samurai")) == EntryState(
        bowed=False, dishonorable=None
    )


def test_a_cards_entry_state_overrides_only_the_fields_it_sets():
    game = two_seat_game()
    entry_state("guard_probe")(lambda game, card: EntryState(dishonorable=True))

    try:
        state = entry_state_of(game, personality("samurai", printed_id="guard_probe"))
    finally:
        ENTRY_STATES.pop("guard_probe")

    assert state == EntryState(bowed=False, dishonorable=True)


def test_a_face_down_card_entering_play_is_turned_face_up_in_its_entry_state():
    game = two_seat_game()
    farm = holding("farm")
    farm.turn_face_down()

    enter_in_entry_state(game, farm)

    assert farm.face_up
    assert farm.bowed
