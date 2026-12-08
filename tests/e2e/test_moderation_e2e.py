# The host's moderation dialog, driven through three real browsers: the host, a second seated player
# and an observer. Dev-login names them Player1, Player2 and Player3 in joining order. No deck is
# dealt, so only the accounts database is needed.

from conftest import create_room, join_room, wait_for

VIEWPORT = {"width": 1280, "height": 800}


def _action(name, label):
    return f'.moderation-row:has-text("{name}") button:text-is("{label}")'


def _wait_for_log(page, pane, text):
    page.wait_for_selector(f'{pane} li:has-text("{text}")')


def _wait_for_row_count(page, count):
    wait_for(
        page, "(count) => document.querySelectorAll('.moderation-row').length === count", arg=count
    )


def _chat(page, text):
    page.fill("#chatInput", text)
    page.press("#chatInput", "Enter")


def test_the_host_seats_unseats_mutes_and_kicks_from_the_moderation_dialog(new_player):
    host = new_player(VIEWPORT)
    room_id = create_room(host)
    seated = new_player(VIEWPORT)
    join_room(seated, room_id)
    observer = new_player(VIEWPORT)
    join_room(observer, room_id)

    host.wait_for_selector("#moderationButton", state="visible")
    seated.wait_for_selector("#readyButton", state="visible")
    observer.wait_for_selector("#readyButton", state="hidden")
    assert seated.is_hidden("#moderationButton")

    host.click("#moderationButton")
    _wait_for_row_count(host, 3)
    assert all(host.is_disabled(_action("Player1", label)) for label in ("Unseat", "Kick", "Mute"))
    assert host.is_disabled(_action("Player3", "Seat"))

    host.click(_action("Player3", "Mute"))
    host.wait_for_selector(_action("Player3", "Unmute"))
    _chat(observer, "let me play")
    _wait_for_log(observer, "#actionLog", "The host has muted you")
    assert "let me play" not in host.inner_text("#chatLog")

    host.click(_action("Player2", "Unseat"))
    seated.wait_for_selector("#readyButton", state="hidden")
    host.click(_action("Player3", "Seat"))
    observer.wait_for_selector("#readyButton", state="visible")

    host.click(_action("Player2", "Kick"))
    _wait_for_log(seated, "#actionLog", "The host removed you from the room.")
    _wait_for_row_count(host, 2)
