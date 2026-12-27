import datetime
import pathlib
import subprocess
import sys

import yaml

from yasuki_core.game_pieces.constants import (
    INHERITANCE_PROXY_ID,
    LEGACY_PROXY_ID,
    ONYX_LOBBY_PROXY_ID,
)
from yasuki_core import ruleset


from yasuki_core.engine.rules import cards

# The audit reads the registries that exist, and one whose module nothing imported is absent
# rather than empty. Importing the action sequence reaches the rulebook procedures and the
# duel, so the catalogue this file asserts about is the whole of it however the tests are
# selected.
from yasuki_core.engine.rules.turn import action_sequence  # noqa: F401
from yasuki_core.install.card_index import read_index
from yasuki_core.game_pieces.text_split import split_text_box
from yasuki_core.install.registration_audit import (
    CardPrintings,
    _registered_designators,
    misscoped_registrations,
    unprinted_registrations,
    unvalidated_registries,
    card_keyed_data,
    duplicate_registrations,
    main,
    registered_card_ids,
    unregistered_back_faces,
    unregistered_card_ids,
)
from yasuki_core.engine.rules.abilities.model import Ability, CardLocation
from yasuki_core.engine.rules.rulebook.proxies import RULEBOOK_PROXY_PRINTS
from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming
from yasuki_core.engine.rules.triggers import Registration
from yasuki_core.engine.rules.vocabulary.game_events import EnteredPlay, TurnBoundary
from yasuki_core.engine.rules.vocabulary.segments import Boundary

SHE = ruleset.SHATTERED_EMPIRE.name


def test_every_registered_handler_names_a_real_card():
    # A handler keyed on a misspelled id registers, never fires, and raises nothing. This is the
    # only thing standing between that and a silently dead card.
    #
    # Run out of process, and via the same entry point the pre-commit hook uses: the registries are
    # module-global and several test modules register handlers on invented ids as they import, so an
    # in-process check would see their leavings rather than the shipped registrations.
    finished = subprocess.run(
        [sys.executable, "-m", "yasuki_core.install.registration_audit"],
        capture_output=True,
        text=True,
    )

    assert finished.returncode == 0, finished.stderr


def test_card_keyed_data_is_validated_but_kept_out_of_the_layout_scan():
    # These ids name cards, but no set module registers them, and a card excepted from a rulebook
    # rule is listed beside the rule. Folded into registered_card_ids() they would read as
    # registrations the source scan cannot find, and that guard would fail for a card that is
    # behaving correctly.
    assert card_keyed_data().keys().isdisjoint(registered_card_ids())
    assert unregistered_card_ids(card_keyed_data()) == []


# Registries that exist before the first card that registers into one. Listing them keeps the
# emptiness guard below meaningful for every other registry; drop an entry when its first card
# lands. "no enlightenment" waits on the Dark Rings and Legacy of Fudo, the Rings that do not
# count toward Enlightenment.
KNOWINGLY_EMPTY: set[str] = {"no enlightenment"}


def test_no_registry_reports_as_empty():
    # An empty frozenset here means registration_audit read an attribute that is no longer the
    # registry, which looks exactly like a clean bill of health. The data lists answer to it too
    # and one emptied by a rename would report every card in it as validated.
    populated = {
        name: ids for name, ids in registered_card_ids().items() if name not in KNOWINGLY_EMPTY
    }
    empty_registries = sorted(name for name, ids in populated.items() if not ids)
    empty_data = sorted(name for name, ids in card_keyed_data().items() if not ids)
    assert empty_registries == []
    assert empty_data == []
    assert KNOWINGLY_EMPTY <= registered_card_ids().keys(), "a listed registry no longer exists"


def test_a_rulebook_proxy_is_known_without_a_catalog_record():
    assert not RULEBOOK_PROXY_PRINTS.keys() & read_index()
    assert unregistered_card_ids({"abilities": frozenset(RULEBOOK_PROXY_PRINTS)}) == []


def test_a_misspelled_id_is_reported_with_its_registry_and_a_suggestion():
    problems = unregistered_card_ids({"abilities": frozenset({"milet_farm"})})

    assert problems == ["abilities: no card has the id 'milet_farm'. Did you mean millet_farm?"]


def test_an_implemented_front_with_an_unregistered_back_is_reported():
    known = frozenset({"kyuden", "kyuden__back", "farm"})
    registries = {"abilities": frozenset({"kyuden", "farm"})}

    problems = unregistered_back_faces(registries, known)

    assert problems == ["kyuden is implemented but its back face kyuden__back is not"]


def test_a_back_registered_in_any_registry_satisfies_the_check():
    known = frozenset({"kyuden", "kyuden__back"})
    registries = {"abilities": frozenset({"kyuden"}), "stat grants": frozenset({"kyuden__back"})}

    assert unregistered_back_faces(registries, known) == []


def test_a_back_the_engine_cannot_model_yet_is_not_reported():
    known = frozenset(
        {"the_palatial_estate_of_the_crane", "the_palatial_estate_of_the_crane__back"}
    )
    registries = {"abilities": frozenset({"the_palatial_estate_of_the_crane"})}

    assert unregistered_back_faces(registries, known) == []


def test_an_id_with_no_near_match_is_still_reported():
    # get_close_matches returns nothing below its similarity cutoff; the id must still be named.
    assert unregistered_card_ids({"triggers": frozenset({"zzzzzzzzzz"})}) == [
        "triggers: no card has the id 'zzzzzzzzzz'"
    ]


def test_the_attack_strength_registry_is_validated():
    # The named instance of the guard above, kept because this is the registry that was actually
    # missed: it lives in effects.py among the effect dataclasses rather than beside the read that
    # consults it, so nothing walking the registry modules ever reached it.
    assert registered_card_ids()["attack strength"]


def a_trigger(ctx):
    return []


def another_trigger(ctx):
    return []


def _registered(trigger) -> Registration:
    return Registration(trigger, None)


def test_a_trigger_registered_twice_for_one_card_is_reported():
    # _TRIGGERS appends rather than overwrites, so the duplicate does not shadow the original and
    # both fire, and the card's effect happens twice.
    registry = {
        EnteredPlay: {CardLocation.BATTLEFIELD: {"millet_farm": [_registered(a_trigger)] * 2}}
    }

    assert duplicate_registrations(registry) == [
        "triggers: millet_farm registers a_trigger for EnteredPlay 2 times in the battlefield",
    ]


def test_the_same_trigger_under_two_rulesets_is_legitimate():
    # A card whose text differs between arcs registers once per ruleset, and no ruleset reads both.
    scoped = [Registration(a_trigger, "onyx"), Registration(a_trigger, "shattered_empire")]
    registry = {EnteredPlay: {CardLocation.BATTLEFIELD: {"millet_farm": scoped}}}

    assert duplicate_registrations(registry) == []


def test_the_same_trigger_at_each_edge_of_a_turn_is_legitimate():
    # Each edge announces its own event, so no event reaches the trigger twice.
    edges = [
        Registration(a_trigger, None, Boundary.BEGINNING),
        Registration(a_trigger, None, Boundary.END),
    ]
    registry = {TurnBoundary: {CardLocation.BATTLEFIELD: {"millet_farm": edges}}}

    assert duplicate_registrations(registry) == []


def test_a_trigger_for_every_arc_and_again_under_one_is_reported():
    twice_under_onyx = [Registration(a_trigger, None), Registration(a_trigger, "onyx")]
    registry = {EnteredPlay: {CardLocation.BATTLEFIELD: {"millet_farm": twice_under_onyx}}}

    assert duplicate_registrations(registry) == [
        "triggers: millet_farm registers a_trigger for EnteredPlay 2 times in the battlefield",
    ]


def test_a_trigger_under_two_rulesets_and_again_under_one_of_them_is_reported():
    twice_under_onyx = [
        Registration(a_trigger, ("onyx", "shattered_empire")),
        Registration(a_trigger, "onyx"),
    ]
    registry = {EnteredPlay: {CardLocation.BATTLEFIELD: {"millet_farm": twice_under_onyx}}}

    assert duplicate_registrations(registry) == [
        "triggers: millet_farm registers a_trigger for EnteredPlay 2 times in the battlefield",
    ]


def test_two_different_triggers_on_one_card_are_legitimate():
    # A card may react to the same event in two ways; only the *same* handler twice is the defect.
    registry = {
        EnteredPlay: {
            CardLocation.BATTLEFIELD: {
                "millet_farm": [_registered(a_trigger), _registered(another_trigger)]
            }
        }
    }

    assert duplicate_registrations(registry) == []


def test_the_same_trigger_on_two_cards_is_legitimate():
    # Shared helpers are registered for many cards on purpose.
    in_play = {
        "millet_farm": [_registered(a_trigger)],
        "modest_farm": [_registered(another_trigger)],
    }
    registry = {EnteredPlay: {CardLocation.BATTLEFIELD: in_play}}

    assert duplicate_registrations(registry) == []


def test_a_registry_no_check_reads_is_reported():
    # A plain dict keyed by card id is validated by nothing: unregistered_card_ids iterates the
    # registries it is handed, so one it has never heard of contributes no ids and reports no
    # problems. The card behind a misspelled key in it would be silently dead.
    problems = unvalidated_registries({"_SNEAKY_REGISTRY"})

    assert len(problems) == 1
    assert "_SNEAKY_REGISTRY" in problems[0]


def test_a_registry_already_classified_is_not_reported():
    # Both classifications count: one the audit validates by name, and one that keys on something
    # other than a card and is exempt on purpose.
    assert unvalidated_registries({"_ABILITIES", "CHOICE_RESOLVERS"}) == []


def test_no_registries_checks_nothing_rather_than_falling_back():
    # An empty mapping is a caller saying "check these", not "check the defaults". The two answers
    # coincide while the engine's own registries are clean, which is what makes the confusion
    # durable.
    assert unregistered_card_ids({}) == []
    assert unregistered_card_ids({"abilities": frozenset({"milet_farm"})}) != []


def test_the_cli_is_silent_and_succeeds_when_every_id_is_real():
    assert main({"abilities": frozenset({"millet_farm"})}) == 0


def test_the_cli_writes_each_problem_to_stderr_and_fails(capsys):
    # pre-commit shows the developer whatever the hook writes, so the text is the contract, not just
    # the exit code. Reporting only the first would send someone back for a second round trip.
    #
    # Both kinds of problem, because the CLI is where they are joined and a dropped half would
    # otherwise go unnoticed while the engine happens to be clean.
    registries = {"abilities": frozenset({"milet_farm"}), "triggers": frozenset({"rice_frm"})}
    trigger_registry = {
        EnteredPlay: {CardLocation.BATTLEFIELD: {"millet_farm": [_registered(a_trigger)] * 2}}
    }
    expected = unregistered_card_ids(registries) + duplicate_registrations(trigger_registry)

    assert main(registries, trigger_registry) == 1
    assert capsys.readouterr().err.splitlines() == expected
    assert len(expected) == 3


def test_every_card_module_is_imported_by_the_package():
    # cards/__init__.py lists its modules by hand rather than walking the directory, so a new set
    # module added without its import line registers nothing. That failure is otherwise only visible
    # if the new cards happen to have tests.
    package = pathlib.Path(cards.__file__).parent
    on_disk = {path.stem for path in package.glob("*.py")} - {"__init__"}
    imported = {name for name in vars(cards) if not name.startswith("__")}

    assert on_disk - imported == set(), "add these to cards/__init__.py"


def _unlabeled(
    *,
    timings: tuple[ActionTiming, ...] = (ActionTiming.LIMITED,),
    printed_index: int = 0,
    ruleset_name: str | None = None,
) -> Ability:
    return Ability(
        timings=timings,
        cost=no_cost,
        targets=lambda game, node, source: [],
        effects=lambda game, node, source, target: [],
        printed_index=printed_index,
        ruleset=ruleset_name,
    )


def _unprinted(printings: CardPrintings, **abilities) -> list[str]:
    return unprinted_registrations(printings, abilities=abilities, interrupts={})


def test_an_index_on_a_printed_ability_of_the_right_designator_passes(printings):
    # Banish All Shadows prints one Sun Open ability in Three Dynasties.
    assert (
        _unprinted(printings, banish_all_shadows=[_unlabeled(timings=(ActionTiming.SUN_OPEN,))])
        == []
    )


def test_a_registration_is_judged_against_the_printing_its_ruleset_reads(printings):
    # Imperial reads the older printing, whose one ability is a Kiho Limited.
    imperial = ruleset.IMPERIAL.name

    assert _unprinted(printings, banish_all_shadows=[_unlabeled(ruleset_name=imperial)]) == []


def _two_printings(tmp_path) -> pathlib.Path:
    """Rice Farm legal under Shattered Empire in one set and reprinted with no legality in a
    newer one, and Wheat Farm legal under Onyx in one set and under Shattered Empire in another."""
    onyx = ruleset.ONYX.card_format.value
    shattered_empire = ruleset.SHATTERED_EMPIRE.card_format.value
    printed = {
        "Old Set": [("Wheat Farm", [onyx])],
        "Legal Set": [("Rice Farm", [shattered_empire]), ("Wheat Farm", [shattered_empire])],
        "Promo Set": [("Rice Farm", [])],
    }
    sets = tmp_path / "sets"
    sets.mkdir()
    for set_name, cards_printed in printed.items():
        entries = [
            {
                "title": title,
                "text": f"{set_name} wording.",
                "legality": legality,
                "publisher": "Onyx Lives",
            }
            for title, legality in cards_printed
        ]
        (sets / f"{set_name.lower().replace(' ', '_')}.yaml").write_text(
            yaml.safe_dump({"set": set_name, "cards": entries})
        )
    dated = [("Old Set", 2023), ("Legal Set", 2024), ("Promo Set", 2025)]
    set_info = tmp_path / "set_info.yaml"
    set_info.write_text(
        yaml.safe_dump(
            {
                "arcs": [
                    {
                        "name": ruleset.SHATTERED_EMPIRE.arcs[0],
                        "sets": [
                            {"set_name": name, "release_date": datetime.date(year, 1, 1)}
                            for name, year in dated
                        ],
                    }
                ]
            }
        )
    )
    return sets


def test_a_ruleset_reads_the_printing_legal_in_its_format(tmp_path):
    sets = _two_printings(tmp_path)

    printings = CardPrintings.load(sets, tmp_path / "set_info.yaml")

    assert printings.read_under("rice_farm", SHE).set_name == "Legal Set"
    assert printings.read_under("rice_farm", ruleset.ONYX.name) is None
    assert printings.read_under("wheat_farm", ruleset.ONYX.name).set_name == "Old Set"


def test_a_registration_naming_no_ruleset_models_the_newest_printing(tmp_path):
    sets = _two_printings(tmp_path)

    printings = CardPrintings.load(sets, tmp_path / "set_info.yaml")

    assert printings.modeled_by("rice_farm", SHE).set_name == "Legal Set"
    assert printings.modeled_by("rice_farm", None).set_name == "Promo Set"


def test_a_registration_names_the_rulesets_that_read_its_printing(tmp_path):
    sets = _two_printings(tmp_path)
    onyx = ruleset.ONYX.name

    problems = misscoped_registrations(
        CardPrintings.load(sets, tmp_path / "set_info.yaml"),
        [
            ("abilities", "rice_farm", SHE),
            ("abilities", "millet_farm", None),
            ("hints", "rice_farm", None),
            ("hints", "rice_farm", onyx),
            ("hints", "wheat_farm", (onyx, SHE)),
        ],
    )

    assert problems == [
        "hints: rice_farm names no ruleset, and shattered_empire reads it",
        "hints: rice_farm names onyx, which reads no printing of it",
        "hints: wheat_farm names onyx/shattered_empire, which read different printings "
        "(Legal Set, Old Set)",
    ]


def test_a_registration_on_a_rulebook_proxy_names_only_rulesets_that_deal_it(printings):
    # Three Dynasties deals no Inheritance proxy.
    problems = misscoped_registrations(
        printings,
        [
            ("abilities", LEGACY_PROXY_ID, (SHE, ruleset.THREE_DYNASTIES.name)),
            ("abilities", INHERITANCE_PROXY_ID, ruleset.THREE_DYNASTIES.name),
            ("abilities", ONYX_LOBBY_PROXY_ID, None),
        ],
    )

    assert problems == [
        "abilities: the_inheritance_rule names three_dynasties, which deals no such proxy"
    ]


def test_an_index_past_what_the_card_prints_is_reported(printings):
    assert _unprinted(printings, banish_all_shadows=[_unlabeled(printed_index=1)]) == [
        "abilities: banish_all_shadows names printed ability 1, and its text prints 1"
    ]


def test_an_index_on_an_ability_of_another_designator_is_reported(printings):
    assert _unprinted(
        printings, banish_all_shadows=[_unlabeled(timings=(ActionTiming.BATTLE,))]
    ) == [
        "abilities: banish_all_shadows names printed ability 0, which is Sun Open where the "
        "registration is Battle"
    ]


def test_a_sun_open_registered_as_open_is_reported(printings):
    assert _unprinted(printings, banish_all_shadows=[_unlabeled(timings=(ActionTiming.OPEN,))]) == [
        "abilities: banish_all_shadows names printed ability 0, which is Sun Open where the "
        "registration is Open"
    ]


def test_open_if_it_is_not_your_turn_stays_open():
    [ability] = split_text_box("Open: If it is not your turn, bow a target Personality.").abilities

    assert _registered_designators(ability) == {"Open"}


def test_open_if_it_is_your_turn_is_registered_as_limited(printings):
    # Poorly Placed Garden prints "Open, :bow:: If it is your turn, gain 2 Honor."
    assert _unprinted(printings, poorly_placed_garden=[_unlabeled()]) == []
    assert _unprinted(
        printings, poorly_placed_garden=[_unlabeled(timings=(ActionTiming.OPEN,))]
    ) == [
        "abilities: poorly_placed_garden names printed ability 0, which is Limited where the "
        "registration is Open"
    ]


def test_a_labeled_registration_names_no_printed_ability_and_is_not_judged(printings):
    labeled = Ability(
        timings=(ActionTiming.OPEN,),
        label="Open: Put this Event into play",
        cost=no_cost,
        targets=lambda game, node, source: [],
        effects=lambda game, node, source, target: [],
        printed_index=7,
    )

    assert _unprinted(printings, banish_all_shadows=[labeled]) == []


def test_every_shipped_registration_names_an_ability_its_card_prints(printings):
    assert unprinted_registrations(printings) == []
