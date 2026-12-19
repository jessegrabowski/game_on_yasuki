import datetime

from yasuki_core.install.card_state import (
    NEWEST_PRINTING,
    Erratum,
    Printing,
    PrintingRule,
    resolve_card_state,
    select_printing,
)

EMPEROR = "Age of Conquest (Emperor)"
ONYX_LIVES = "Onyx Lives"
EMPEROR_LEGAL = PrintingRule(legal_in=frozenset({EMPEROR}), publisher=None)


def _printing(
    source: str,
    year: int | None,
    *,
    legal_in: tuple[str, ...] = (),
    publisher: str | None = None,
    text: str = "",
    stats: dict[str, int | None] | None = None,
    keywords: tuple[str, ...] = (),
) -> Printing[str]:
    return Printing(
        released=datetime.date(year, 1, 1) if year else None,
        publisher=publisher,
        legal_in=frozenset(legal_in),
        text=text,
        stats=stats or {},
        keywords=keywords,
        source=source,
    )


def _selected(printings, rule=NEWEST_PRINTING, closes=None) -> str | None:
    printing = select_printing(printings=printings, rule=rule, closes=closes)
    return printing and printing.source


def test_the_newest_printing_prevails_whatever_order_they_arrive_in():
    printings = [_printing("gold", 2001), _printing("lotus", 2005), _printing("imperial", 1995)]

    assert _selected(printings) == "lotus"


def test_an_undated_printing_is_the_oldest():
    assert _selected([_printing("local", None), _printing("imperial", 1995)]) == "imperial"
    assert _selected([_printing("local", None)], closes=datetime.date(1996, 1, 1)) == "local"


def test_a_printing_released_once_the_arc_has_closed_is_not_considered():
    printings = [_printing("gold", 2001), _printing("lotus", 2005)]

    assert _selected(printings, closes=datetime.date(2005, 1, 1)) == "gold"
    assert _selected(printings, closes=datetime.date(2005, 1, 2)) == "lotus"
    assert _selected(printings, closes=datetime.date(2001, 1, 1)) is None


def test_of_two_printings_released_the_same_day_the_first_given_prevails():
    assert _selected([_printing("base set", 2001), _printing("promo", 2001)]) == "base set"


def test_an_older_legal_printing_prevails_over_a_newer_one_that_is_not_legal():
    printings = [_printing("emperor", 2011, legal_in=(EMPEROR,)), _printing("promo", 2012)]

    assert _selected(printings, rule=EMPEROR_LEGAL) == "emperor"


def test_a_card_with_no_legal_printing_follows_its_newest():
    printings = [_printing("gold", 2001), _printing("lotus", 2005)]

    assert _selected(printings, rule=EMPEROR_LEGAL) == "lotus"


def test_a_legal_printing_released_once_the_arc_has_closed_does_not_prevail():
    printings = [_printing("promo", 2010), _printing("emperor", 2011, legal_in=(EMPEROR,))]

    assert _selected(printings, rule=EMPEROR_LEGAL, closes=datetime.date(2011, 1, 1)) == "promo"


def test_a_named_publisher_discounts_every_other_publishers_legal_printings():
    onyx_lives_only = EMPEROR_LEGAL._replace(publisher=ONYX_LIVES)
    printings = [
        _printing("reprint", 2023, legal_in=(EMPEROR,), publisher=ONYX_LIVES),
        _printing("original", 2024, legal_in=(EMPEROR,)),
    ]

    assert _selected(printings, rule=onyx_lives_only) == "reprint"
    assert _selected(printings, rule=EMPEROR_LEGAL) == "original"


def _state(printings, errata, closes=None):
    return resolve_card_state(
        printings=printings, errata=errata, rule=NEWEST_PRINTING, closes=closes
    )


def test_a_card_without_errata_reads_as_its_printing():
    printing = _printing("gold", 2001, text="Bow this card.", stats={"force": 2, "chi": None})

    state = _state([printing], errata=[])

    assert (state.printing, state.text, state.stats) == (
        printing,
        "Bow this card.",
        {"force": 2, "chi": None},
    )


def test_the_newest_erratum_gives_the_text_and_stat_changes_accumulate():
    printing = _printing("gold", 2001, text="printed", stats={"force": 2, "chi": 2, "gold_cost": 5})
    errata = [
        Erratum(datetime.date(2003, 1, 1), "second wording", {"chi": 4}, keywords=None),
        Erratum(datetime.date(2002, 1, 1), "first wording", {"force": 3, "chi": 3}, keywords=None),
    ]

    state = _state([printing], errata)

    assert state.text == "second wording"
    assert state.stats == {"force": 3, "chi": 4, "gold_cost": 5}
    assert printing.stats == {"force": 2, "chi": 2, "gold_cost": 5}


def test_the_newest_erratum_listing_keywords_replaces_the_printed_list():
    printing = _printing("gold", 2001, keywords=("Monk", "Samurai", "Tattooed"))
    errata = [
        Erratum(datetime.date(2004, 1, 1), "third wording", {}, keywords=None),
        Erratum(datetime.date(2003, 1, 1), "second wording", {}, keywords=["Monk"]),
        Erratum(datetime.date(2002, 1, 1), "first wording", {}, keywords=["Monk", "Tattooed"]),
    ]

    assert _state([printing], errata).keywords == ("Monk",)
    assert _state([printing], errata, closes=datetime.date(2003, 1, 1)).keywords == (
        "Monk",
        "Tattooed",
    )
    assert _state([printing], errata=[]).keywords == ("Monk", "Samurai", "Tattooed")


def test_an_erratum_dated_once_the_arc_has_closed_is_not_in_force():
    printing = _printing("gold", 2001, text="printed", stats={"force": 2})
    late = Erratum(datetime.date(2004, 1, 1), "late wording", {"force": 9}, keywords=None)

    state = _state([printing], [late], closes=datetime.date(2004, 1, 1))

    assert (state.text, state.stats) == ("printed", {"force": 2})


def test_a_card_first_printed_after_the_arc_closed_has_no_state():
    assert _state([_printing("lotus", 2005)], errata=[], closes=datetime.date(2004, 1, 1)) is None
