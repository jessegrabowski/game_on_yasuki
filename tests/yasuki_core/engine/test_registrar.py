import pytest

from yasuki_core.engine.registrar import CARD_REGISTRIES, FlagRegistry, HandlerRegistry

# Without this the catalogue holds only what this file's imports happen to reach.
from yasuki_core.engine.rules import cards  # noqa: F401


def _forget(built: FlagRegistry | HandlerRegistry[object]) -> None:
    CARD_REGISTRIES[:] = [held for held in CARD_REGISTRIES if held is not built]


@pytest.mark.parametrize("built", CARD_REGISTRIES, ids=lambda built: built.label)
def test_every_registry_refuses_a_second_registration_for_one_card(built):
    """The guard that makes a duplicate loud. A card registered from two set modules is a real
    mistake, and a plain dict or set would absorb it silently -- the second handler shadowing the
    first, or the second flag doing nothing at all."""
    record = (
        built.make_register()
        if isinstance(built, FlagRegistry)
        else (lambda printed_id: built.make_decorator()(printed_id)(lambda *args: None))
    )
    record("guard_probe")

    try:
        with pytest.raises(ValueError, match=f"guard_probe {built.complaint}"):
            record("guard_probe")
    finally:
        if isinstance(built, FlagRegistry):
            built.discard("guard_probe")
        else:
            built.pop("guard_probe")


def test_a_registry_joins_the_catalogue_when_it_is_built():
    # The catalogue is what validation reads instead of a hand-kept list, so a registry that does
    # not join it is a registry nothing checks.
    before = len(CARD_REGISTRIES)
    probe: HandlerRegistry[object] = HandlerRegistry("probe", "already probed")

    try:
        assert CARD_REGISTRIES[before:] == [probe]
    finally:
        _forget(probe)


def test_the_catalogue_forgets_a_registry_by_identity():
    # Two registries with no cards in them compare equal, since a registry is a Mapping. Removing
    # one from the catalogue by value takes whichever empty registry comes first, which is a real
    # one for as long as any rule is waiting for its first card.
    waiting: HandlerRegistry[object] = HandlerRegistry(
        "waiting for its first card", "already there"
    )
    probe: HandlerRegistry[object] = HandlerRegistry("probe", "already probed")

    try:
        _forget(probe)

        assert [held for held in CARD_REGISTRIES if held is waiting] == [waiting]
        assert not [held for held in CARD_REGISTRIES if held is probe]
    finally:
        _forget(waiting)
        _forget(probe)


def test_the_decorator_hands_back_the_function_it_recorded():
    # A decorator that returned None would silently replace every registered handler with None at
    # import time, and the card would look registered.
    registry: HandlerRegistry[object] = HandlerRegistry("probe", "already probed")
    handler = object()

    try:
        assert registry.make_decorator()("probe_card")(handler) is handler
        assert registry.read("probe_card", ruleset_name="any") is handler
    finally:
        _forget(registry)


def test_a_handler_is_read_only_under_the_rulesets_it_names():
    registry: HandlerRegistry[object] = HandlerRegistry("probe", "already probed")
    one, both = object(), object()

    try:
        registry.make_register()("one_probe", one, ruleset="onyx")
        registry.make_decorator()("both_probe", ruleset=("onyx", "shattered_empire"))(both)

        assert registry.get("one_probe", ruleset_name="onyx") is one
        assert registry.get("one_probe", ruleset_name="shattered_empire") is None
        assert not registry.holds("one_probe", ruleset_name="shattered_empire")
        assert registry.get("both_probe", ruleset_name="shattered_empire") is both
    finally:
        _forget(registry)


def test_one_card_holds_a_handler_for_each_ruleset_that_reads_it_differently():
    registry: HandlerRegistry[object] = HandlerRegistry("probe", "already probed")
    register = registry.make_register()
    older, newer = object(), object()

    try:
        register("probe_card", older, ruleset="onyx")
        register("probe_card", newer, ruleset="shattered_empire")

        assert registry.read("probe_card", ruleset_name="onyx") is older
        assert registry.read("probe_card", ruleset_name="shattered_empire") is newer
        with pytest.raises(ValueError, match="probe_card already probed"):
            register("probe_card", object(), ruleset=("imperial", "onyx"))
    finally:
        _forget(registry)


def test_a_flag_is_read_only_under_the_rulesets_it_names():
    flags = FlagRegistry("probe", "already probed")

    try:
        flags.make_register()("probe_card", ruleset="onyx")

        assert flags.holds("probe_card", ruleset_name="onyx")
        assert not flags.holds("probe_card", ruleset_name="shattered_empire")
    finally:
        _forget(flags)


def test_a_handler_naming_no_ruleset_is_read_under_every_one_and_admits_no_other():
    registry: HandlerRegistry[object] = HandlerRegistry("probe", "already probed")
    register = registry.make_register()
    handler = object()

    try:
        register("probe_card", handler)

        assert registry.read("probe_card", ruleset_name="onyx") is handler
        assert registry.read("probe_card", ruleset_name="shattered_empire") is handler
        with pytest.raises(ValueError, match="probe_card already probed"):
            register("probe_card", object(), ruleset="onyx")
    finally:
        _forget(registry)


def test_reading_a_handler_under_a_ruleset_it_does_not_name_raises():
    registry: HandlerRegistry[object] = HandlerRegistry("probe", "already probed")

    try:
        registry.make_register()("probe_card", object(), ruleset="onyx")

        with pytest.raises(KeyError, match="probe_card"):
            registry.read("probe_card", ruleset_name="shattered_empire")
    finally:
        _forget(registry)


def test_the_handlers_read_under_a_ruleset_follow_each_registration_and_removal():
    registry: HandlerRegistry[object] = HandlerRegistry("probe", "already probed")
    register = registry.make_register()
    one, every = object(), object()

    try:
        register("one_probe", one, ruleset="onyx")
        assert registry.read_under("onyx") == {"one_probe": one}
        assert registry.read_under("shattered_empire") == {}

        register("every_probe", every)
        assert registry.read_under("onyx") == {"one_probe": one, "every_probe": every}
        assert registry.read_under("shattered_empire") == {"every_probe": every}

        registry.pop("one_probe")
        assert registry.read_under("onyx") == {"every_probe": every}
    finally:
        _forget(registry)
