from conftest import create_room


def _columns(page):
    return page.eval_on_selector(".room-body", "el => getComputedStyle(el).gridTemplateColumns")


def test_a_narrow_window_stacks_a_dragged_and_folded_rail_under_the_board(new_player):
    page = new_player({"width": 1400, "height": 800})
    create_room(page)
    handle = page.locator("#railResizer").bounding_box()
    x, y = handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 200, y, steps=5)
    page.mouse.up()
    page.click("#railToggle")

    assert _columns(page).split()[1:] == ["18px", "0px"]

    page.set_viewport_size({"width": 700, "height": 800})

    assert len(_columns(page).split()) == 1
    assert page.eval_on_selector("#rail", "el => getComputedStyle(el).display") == "grid"
