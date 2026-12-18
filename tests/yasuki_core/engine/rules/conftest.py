from contextlib import contextmanager

import pytest

from yasuki_core.engine.rules import triggers
from yasuki_core.engine.rules.triggers import CHOICE_RESOLVERS
from yasuki_core.engine.rules.abilities.model import Ability, Interrupt
from yasuki_core.engine.rules.vocabulary.locations import CardLocation
from yasuki_core.engine.rules.abilities.registry import (
    _ABILITIES,
    _INTERRUPTS,
    register_ability,
    register_interrupt,
)
from yasuki_core.engine.rules.duel.procedure import (
    CHALLENGE_COSTS,
    CHALLENGE_RESTRICTIONS,
    challenge_cost,
    challenge_restriction,
)
from yasuki_core.engine.rules.stats.stat_grants import (
    PROVINCE_STRENGTH_GRANTS,
    STAT_GRANTS,
    card_stat_grant,
)
from yasuki_core.engine.rules.stats.stat_limits import (
    PROVINCE_STRENGTH_LIMITS,
    STAT_LIMITS,
    card_stat_limit,
)
from yasuki_core.engine.rules.vocabulary.segments import Boundary


@pytest.fixture
def reacting():
    """Register triggers for one test and clear them afterwards.

    `_TRIGGERS` is module-global and appends, so a leaked registration fires in every later test in
    the process. The fixture owns that hygiene. Each test still writes its own reaction inline.
    """
    registered: list[tuple[type, str]] = []

    def _register(
        event: type,
        printed_id: str,
        trigger,
        *,
        where: tuple[CardLocation, ...] = (CardLocation.BATTLEFIELD,),
        ruleset: str | None = None,
        boundary: Boundary | None = None,
    ):
        triggers.on(event, printed_id, where=where, ruleset=ruleset, boundary=boundary)(trigger)
        registered.append((event, printed_id))

    yield _register
    for event, printed_id in registered:
        for by_card in triggers._TRIGGERS.get(event, {}).values():
            by_card.pop(printed_id, None)


@pytest.fixture
def granting():
    """Register stat grants for one test and clear them afterwards, for the reason ``reacting``
    gives."""
    registered: list[str] = []

    def _register(printed_id: str, grant, *, decorator=card_stat_grant) -> None:
        decorator(printed_id)(grant)
        registered.append(printed_id)

    yield _register
    for printed_id in registered:
        STAT_GRANTS.pop(printed_id, None)
        PROVINCE_STRENGTH_GRANTS.pop(printed_id, None)


@pytest.fixture
def limiting():
    """Register stat limits for one test and clear them afterwards, for the reason ``reacting``
    gives."""
    registered: list[str] = []

    def _register(printed_id: str, limit, *, decorator=card_stat_limit) -> None:
        decorator(printed_id)(limit)
        registered.append(printed_id)

    yield _register
    for printed_id in registered:
        STAT_LIMITS.pop(printed_id, None)
        PROVINCE_STRENGTH_LIMITS.pop(printed_id, None)


@pytest.fixture
def watching():
    """Register condition watches for one test and clear them afterwards, for the reason
    ``reacting`` gives."""
    registered: list[str] = []

    def _register(
        printed_id: str,
        condition,
        reaction,
        *,
        key: str = "probe",
        where: tuple[CardLocation, ...] = (CardLocation.HAND,),
        ruleset: str | None = None,
    ):
        triggers.watch(
            printed_id,
            key=key,
            condition=condition,
            reaction=reaction,
            where=where,
            ruleset=ruleset,
        )
        registered.append(printed_id)

    yield _register
    for printed_id in registered:
        triggers._WATCHES.pop(printed_id, None)


@contextmanager
def probe_resolver(key: str, resolver):
    """Register ``resolver`` under ``key`` for the body of a ``with`` and remove it after.

    The resolver registry is module-global and refuses a second registration under one key, so a
    resolver a raising test left behind fails every later test that registers the same probe.
    """
    CHOICE_RESOLVERS[key] = resolver
    try:
        yield
    finally:
        CHOICE_RESOLVERS.pop(key, None)


@contextmanager
def probe_ability(printed_id: str, ability: Ability):
    """Register ``ability`` under ``printed_id`` for the body of a ``with`` and remove it after.

    The ability registry is module-global, so a probe left behind is offered in every later test
    in the process.
    """
    register_ability(printed_id, ability)
    try:
        yield
    finally:
        _ABILITIES.pop(printed_id)


@contextmanager
def probe_interrupt(printed_id: str, interrupt: Interrupt):
    """Register ``interrupt`` under ``printed_id`` for the body of a ``with`` and remove it after,
    as :func:`probe_ability` does for an ability."""
    register_interrupt(printed_id, interrupt)
    try:
        yield
    finally:
        _INTERRUPTS.pop(printed_id)


@contextmanager
def probe_challenge_restriction(printed_id: str, restriction):
    """Register ``restriction`` under ``printed_id`` for the body of a ``with`` and remove it after,
    as :func:`probe_ability` does for an ability."""
    challenge_restriction(printed_id)(restriction)
    try:
        yield
    finally:
        CHALLENGE_RESTRICTIONS.pop(printed_id)


@contextmanager
def probe_challenge_cost(printed_id: str, cost):
    """Register ``cost`` under ``printed_id`` for the body of a ``with`` and remove it after, as
    :func:`probe_ability` does for an ability."""
    challenge_cost(printed_id)(cost)
    try:
        yield
    finally:
        CHALLENGE_COSTS.pop(printed_id)
