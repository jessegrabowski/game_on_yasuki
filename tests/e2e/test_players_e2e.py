# The Players dialog, driven through three real browsers: the host, a second seated player and an
# observer. Dev-login names them Player1, Player2 and Player3 in joining order. No deck is dealt, so
# only the accounts database is needed.

from conftest import create_room, join_room, wait_for

VIEWPORT = {"width": 1280, "height": 800}


def _action(name, label):
    return f'.players-row:has-text("{name}") button:text-is("{label}")'


def _wait_for_log(page, pane, text):
    page.wait_for_selector(f'{pane} li:has-text("{text}")')


def _wait_for_row_count(page, count):
    wait_for(
        page, "(count) => document.querySelectorAll('.players-row').length === count", arg=count
    )


def _chat(page, text):
    page.fill("#chatInput", text)
    page.press("#chatInput", "Enter")


def test_members_mute_for_themselves_and_leave_seats_while_the_host_seats_and_kicks(new_player):
    host = new_player(VIEWPORT)
    room_id = create_room(host)
    seated = new_player(VIEWPORT)
    join_room(seated, room_id)
    observer = new_player(VIEWPORT)
    join_room(observer, room_id)
    for page in (host, seated, observer):
        page.wait_for_selector("#playersButton", state="visible")

    host.click("#playersButton")
    _wait_for_row_count(host, 3)
    assert host.is_visible(_action("Player1", "Leave seat"))
    assert host.is_disabled(_action("Player3", "Seat"))

    observer.click("#playersButton")
    _wait_for_row_count(observer, 3)
    assert observer.locator(_action("Player2", "Kick")).count() == 0
    observer.click(_action("Player2", "Mute"))
    observer.wait_for_selector(_action("Player2", "Unmute"))
    _chat(seated, "hello table")
    _wait_for_log(host, "#chatLog", "hello table")
    _chat(host, "welcome")
    _wait_for_log(observer, "#chatLog", "welcome")
    assert "hello table" not in observer.inner_text("#chatLog")

    seated.click("#playersButton")
    seated.click(_action("Player2", "Leave seat"))
    seated.wait_for_selector("#readyButton", state="hidden")
    host.click(_action("Player3", "Seat"))
    observer.wait_for_selector("#readyButton", state="visible")

    host.click(_action("Player2", "Kick"))
    _wait_for_log(seated, "#actionLog", "The host removed you from the room.")
    _wait_for_row_count(host, 2)
