import ast
import pathlib

import pytest

from hooks.card_layout import _CALLS, _DECORATORS, main, scoped_registrations

FARM = """# --- Modest Farm ---


@gold_handler("modest_farm")
def _modest_farm_gold(card, game, seat):
    return 1
"""
PORT = """# --- Teardrop Island ---


@gold_handler("teardrop_island")
def _teardrop_island_gold(card, game, seat):
    return 2
"""
BACK = """# --- Modest Farm (back) ---


register_ability("modest_farm__back", Ability(effects=_modest_farm_effects))
"""


def written(tmp_path: pathlib.Path, source: str) -> str:
    module = tmp_path / "a_set.py"
    module.write_text(source, encoding="utf-8")
    return str(module)


def test_a_module_following_the_layout_reports_nothing(tmp_path, capsys):
    assert main([written(tmp_path, FARM + "\n\n" + PORT)]) == 0
    assert capsys.readouterr().err == ""


def test_sections_out_of_alphabetical_order_are_reported(tmp_path, capsys):
    assert main([written(tmp_path, PORT + "\n\n" + FARM)]) == 1
    assert "modest_farm follows teardrop_island" in capsys.readouterr().err


def test_a_back_header_names_the_reverse_face(tmp_path, capsys):
    assert main([written(tmp_path, FARM + "\n\n" + BACK + "\n\n" + PORT)]) == 0
    assert capsys.readouterr().err == ""


def test_a_back_header_over_the_front_registration_is_reported(tmp_path, capsys):
    misheaded = FARM.replace("# --- Modest Farm ---", "# --- Modest Farm (back) ---")

    assert main([written(tmp_path, misheaded)]) == 1
    assert (
        "the header names modest_farm__back, the block registers modest_farm"
        in capsys.readouterr().err
    )


def test_a_second_header_for_one_card_is_reported(tmp_path, capsys):
    assert main([written(tmp_path, FARM + "\n\n# --- Modest Farm ---\n")]) == 1
    assert "a second header for modest_farm" in capsys.readouterr().err


def test_a_header_naming_another_card_is_reported(tmp_path, capsys):
    misheaded = FARM.replace("# --- Modest Farm ---", "# --- Teardrop Island ---")

    assert main([written(tmp_path, misheaded)]) == 1
    assert (
        "the header names teardrop_island, the block registers modest_farm"
        in capsys.readouterr().err
    )


INTERRUPT = """# --- Okura is Released ---


def _okura_is_released_applies(game, source, effect):
    return True


def _okura_is_released_interrupt(game, source, effect):
    return effect


register_interrupt("okura_is_released", Interrupt(answers=Fear, interrupt=_okura_is_released_interrupt))
"""


def test_an_interrupt_registration_belongs_to_the_header_above_it(tmp_path, capsys):
    # An Interrupt block ahead of another card used to be read as part of the next section, so
    # every header below it named the wrong card.
    assert main([written(tmp_path, FARM + "\n\n" + INTERRUPT + "\n\n" + PORT)]) == 0
    assert capsys.readouterr().err == ""


def test_registrations_split_into_two_runs_are_reported(tmp_path, capsys):
    interleaved = FARM + "\n\n" + PORT + '\n\nregister_event_entry("modest_farm")\n'

    assert main([written(tmp_path, interleaved)]) == 1
    assert "modest_farm is registered in 2 separate runs" in capsys.readouterr().err


def test_a_handler_not_named_for_its_card_is_reported(tmp_path, capsys):
    renamed = FARM.replace("def _modest_farm_gold(", "def _do_the_gold_thing(")

    assert main([written(tmp_path, renamed)]) == 1
    assert "_do_the_gold_thing should start with _modest_farm_" in capsys.readouterr().err


def test_an_interrupt_beside_an_ability_qualifies_its_parts(tmp_path, capsys):
    both = """# --- Modest Farm ---


def _modest_farm_cost(game, source):
    return []


def _modest_farm_interrupt_cost(game, source):
    return []


register_ability("modest_farm", Ability(cost=_modest_farm_cost))
register_interrupt("modest_farm", Interrupt(cost=_modest_farm_interrupt_cost))
"""

    assert main([written(tmp_path, both)]) == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("source", [FARM, PORT])
def test_one_card_alone_is_a_whole_valid_module(tmp_path, source):
    # The checks compare sequences pairwise, so a module with nothing to compare has to pass
    # rather than raise on an empty zip or a one-element window.
    assert main([written(tmp_path, source)]) == 0


SCOPED = """# --- Ring of Air ---

register_entry("ring_of_air", key="enter", ruleset=ruleset.SHATTERED_EMPIRE.name)
register_ability(
    "ring_of_air",
    Ability(
        timings=(),
        label="",
        cost=None,
        targets=None,
        effects=None,
        key="air",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)
register_entry("ring_of_air", key="enter", ruleset="shattered_empire")


@on(EnteredPlay, "ring_of_air")
def _ring_of_air_entered_play(ctx):
    return []
"""


def test_a_registration_names_the_ruleset_it_is_made_under(tmp_path):
    # The scope is read off the attribute chain alone, so a name spelled as a string literal is
    # not one the placement test can resolve against the ruleset module.
    module = tmp_path / "onyx_edition.py"
    module.write_text(SCOPED, encoding="utf-8")

    assert scoped_registrations(module) == (
        ("ring_of_air", ("SHATTERED_EMPIRE",)),
        ("ring_of_air", ("SHATTERED_EMPIRE",)),
        ("ring_of_air", None),
        ("ring_of_air", None),
    )


def test_a_registration_naming_several_rulesets_names_each_in_order(tmp_path):
    module = tmp_path / "onyx_edition.py"
    module.write_text(
        "# --- Ring of Air ---\n\n"
        'register_entry("ring_of_air", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))\n',
        encoding="utf-8",
    )

    assert scoped_registrations(module) == (("ring_of_air", ("ONYX", "SHATTERED_EMPIRE")),)


# Functions that take a printed id and register nothing a card module holds: a label helper inside
# the idioms, the lookup of a rulebook proxy's id, and the Legacy search pool, which the rulebook
# registers on its own proxy.
NOT_A_REGISTRATION = {"_granted_yu_label", "rulebook_proxy_id", "register_legacy_search_pool"}


def _engine_registration_forms() -> set[str]:
    """Every name under the engine that registers by printed id: a name bound to what a registry's
    ``make_decorator`` or ``make_register`` returns, or a function whose first or second parameter
    is ``printed_id``."""
    engine = pathlib.Path(__file__).parents[2] / "src" / "yasuki_core" / "engine"
    forms = set()
    for path in engine.rglob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                if getattr(node.value.func, "attr", "") in ("make_decorator", "make_register"):
                    forms.update(target.id for target in node.targets)
            elif isinstance(node, ast.FunctionDef):
                if "printed_id" in [parameter.arg for parameter in node.args.args[:2]]:
                    forms.add(node.name)
    return forms


def test_the_hook_knows_every_form_the_engine_registers_a_card_by():
    # A form the hook does not know is one whose registrations it never places or orders.
    assert _engine_registration_forms() - NOT_A_REGISTRATION == _DECORATORS | _CALLS
