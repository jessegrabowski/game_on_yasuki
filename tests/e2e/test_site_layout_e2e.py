import pytest

VIEWPORT = {"width": 1280, "height": 800}


@pytest.fixture
def site_page(browser, live_server):
    context = browser.new_context(base_url=live_server, viewport=VIEWPORT)
    yield context.new_page()
    context.close()


def _top(page, selector):
    return page.eval_on_selector(selector, "el => el.getBoundingClientRect().top")


def test_the_ribbon_stays_pinned_to_the_top_of_a_scrolled_rulebook(site_page):
    site_page.goto("/rules/three_dynasties")
    site_page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")

    assert site_page.evaluate("window.scrollY") > VIEWPORT["height"]
    assert _top(site_page, ".ribbon") == 0


def test_a_rulebook_contents_link_lands_its_rule_below_the_ribbon(site_page):
    site_page.goto("/rules/three_dynasties")
    link = site_page.locator(".rules-toc a").nth(20)
    target_id = link.get_attribute("href").removeprefix("#")
    link.click()

    ribbon_bottom = site_page.eval_on_selector(".ribbon", "el => el.getBoundingClientRect().bottom")
    rule_top = site_page.evaluate(
        "id => document.getElementById(id).getBoundingClientRect().top", target_id
    )
    assert ribbon_bottom <= rule_top < ribbon_bottom + 40


def test_the_deck_builder_columns_end_at_the_bottom_of_the_viewport(site_page):
    site_page.goto("/deck_builder/")

    columns_bottom = site_page.eval_on_selector(
        ".columns", "el => el.getBoundingClientRect().bottom"
    )
    assert columns_bottom == VIEWPORT["height"]
