from collections.abc import Callable, Iterator, Mapping
from typing import Any, NamedTuple, Protocol, overload

# Every per-card registry built here, in creation order. What validation reads instead of a
# hand-kept list: a registry that exists is a registry that is checked, so a new one cannot escape
# by nobody remembering to add it.
CARD_REGISTRIES: list["FlagRegistry | HandlerRegistry[Any]"] = []

# What a registration says of the rulesets it is read under: one name, several, or None for every
# ruleset.
type RulesetNames = str | tuple[str, ...] | None


def reads(named: RulesetNames, *, ruleset_name: str) -> bool:
    """Whether a ruleset reads a registration naming ``named``.

    Parameters
    ----------
    named : str, tuple of str, or None
        The ruleset names a registration carries. None is read under every ruleset.
    ruleset_name : str
        The name of the ruleset asked about.
    """
    return (
        named is None or named == ruleset_name or (type(named) is tuple and ruleset_name in named)
    )


def named_rulesets(named: str | tuple[str, ...]) -> tuple[str, ...]:
    """The ruleset names a registration carries, as a tuple however it spelled them."""
    return (named,) if isinstance(named, str) else named


def read_together(one: RulesetNames, other: RulesetNames) -> bool:
    """Whether some ruleset reads both a registration naming ``one`` and a registration naming
    ``other``."""
    if one is None or other is None:
        return True
    return not set(named_rulesets(one)).isdisjoint(named_rulesets(other))


class RegisterFlag(Protocol):
    def __call__(self, printed_id: str, *, ruleset: RulesetNames = None) -> None: ...


class RegisterHandler[T](Protocol):
    def __call__(self, printed_id: str, handler: T, *, ruleset: RulesetNames = None) -> None: ...


class DecorateHandler[T](Protocol):
    def __call__(self, printed_id: str, *, ruleset: RulesetNames = None) -> Callable[[T], T]: ...


class FlagRegistry:
    """The printed ids a rule applies to, with no handler attached.

    Parameters
    ----------
    label : str
        How validation names this registry when it reports an unknown card id.
    complaint : str
        What a repeated registration says after the id, worded for the card author who reads it in
        pre-commit output.
    """

    def __init__(self, label: str, complaint: str) -> None:
        self.label = label
        self.complaint = complaint
        self._ids: dict[str, tuple[RulesetNames, ...]] = {}
        CARD_REGISTRIES.append(self)

    def make_register(self) -> RegisterFlag:
        """The function that records a card in this registry, to bind to a ``register_`` name.

        ``register_may_not_lobby("moto_chen")`` and ``favor_payer("moto_chen")`` are the same
        expression to the eye, but the second needs a function under it and does nothing without
        one. The prefix is what tells a reader which is which.

        The function takes the printed id and a keyword ``ruleset``, the names of the rulesets the
        card is recorded under, None for every ruleset. Raise ValueError on a second registration
        some ruleset would read alongside the first.
        """

        def register(printed_id: str, *, ruleset: RulesetNames = None) -> None:
            held = self._ids.get(printed_id, ())
            if any(read_together(ruleset, each) for each in held):
                raise ValueError(f"{printed_id} {self.complaint}")
            self._ids[printed_id] = (*held, ruleset)

        return register

    def holds(self, printed_id: str, *, ruleset_name: str) -> bool:
        """Whether ``printed_id`` is recorded under the ruleset called ``ruleset_name``."""
        held = self._ids.get(printed_id)
        return held is not None and any(reads(each, ruleset_name=ruleset_name) for each in held)

    def registrations(self) -> Iterator[tuple[str, RulesetNames]]:
        """Each printed id with the ruleset names one of its registrations carries."""
        for printed_id, held in self._ids.items():
            for each in held:
                yield printed_id, each

    def discard(self, printed_id: str) -> None:
        """Forget ``printed_id`` under every ruleset, or do nothing when it was never recorded."""
        self._ids.pop(printed_id, None)

    def __iter__(self) -> Iterator[str]:
        return iter(self._ids)

    def __len__(self) -> int:
        return len(self._ids)


class _Held[T](NamedTuple):
    handler: T
    ruleset: RulesetNames


class HandlerRegistry[T]:
    """The per-card handlers a rule consults, keyed by printed id and read under one ruleset.

    Parameters
    ----------
    label : str
        How validation names this registry when it reports an unknown card id.
    complaint : str
        What a repeated registration says after the id, worded for the card author who reads it in
        pre-commit output.
    """

    def __init__(self, label: str, complaint: str) -> None:
        self.label = label
        self.complaint = complaint
        self._handlers: dict[str, tuple[_Held[T], ...]] = {}
        self._read_under: dict[str, dict[str, T]] = {}
        CARD_REGISTRIES.append(self)

    def _record(self, printed_id: str, handler: T, ruleset: RulesetNames) -> None:
        held = self._handlers.get(printed_id, ())
        if any(read_together(ruleset, each.ruleset) for each in held):
            raise ValueError(f"{printed_id} {self.complaint}")
        self._handlers[printed_id] = (*held, _Held(handler, ruleset))
        self._read_under.clear()

    def make_decorator(self) -> DecorateHandler[T]:
        """The decorator that records a card's handler here, to bind to a bare-noun name.

        A card module then reads ``@gold_handler("jade_works")``, with a keyword ``ruleset`` naming
        the rulesets the handler is read under, None for every ruleset. Raise ValueError on a second
        handler some ruleset would read alongside the first: assignment would let it shadow the
        first with no trace, and by the time anything reads the registry only the survivor is there.
        """

        def decorate(printed_id: str, *, ruleset: RulesetNames = None) -> Callable[[T], T]:
            def register(handler: T) -> T:
                self._record(printed_id, handler, ruleset)
                return handler

            return register

        return decorate

    def make_register(self) -> RegisterHandler[T]:
        """The function that records a card's handler here, to bind to a ``register_`` name.

        Use this where the handler is a value, not a function to decorate. Takes the same keyword
        ``ruleset`` and raises ValueError on the same collision as :meth:`make_decorator`.
        """

        def register(printed_id: str, handler: T, *, ruleset: RulesetNames = None) -> None:
            self._record(printed_id, handler, ruleset)

        return register

    def pop(self, printed_id: str, default: T | None = None) -> T | None:
        """Forget ``printed_id`` under every ruleset and return the handler it registered first, or
        ``default`` when it has none."""
        held = self._handlers.pop(printed_id, None)
        self._read_under.clear()
        return default if held is None else held[0].handler

    # Most lookups miss, since few cards register in any one registry, and the engine makes them
    # on every stat read. A miss costs one dict lookup.
    @overload
    def get(self, printed_id: str, /, *, ruleset_name: str) -> T | None: ...
    @overload
    def get[D](self, printed_id: str, default: T | D, /, *, ruleset_name: str) -> T | D: ...
    def get(self, printed_id: str, default: object = None, /, *, ruleset_name: str) -> object:
        """``printed_id``'s handler under the ruleset called ``ruleset_name``, or ``default`` when
        it has none there."""
        held = self._handlers.get(printed_id)
        if held is None:
            return default
        for each in held:
            if reads(each.ruleset, ruleset_name=ruleset_name):
                return each.handler
        return default

    def read(self, printed_id: str, *, ruleset_name: str) -> T:
        """``printed_id``'s handler under the ruleset called ``ruleset_name``, for a caller that
        already knows it has one there. Raise KeyError when it has none."""
        for each in self._handlers[printed_id]:
            if reads(each.ruleset, ruleset_name=ruleset_name):
                return each.handler
        raise KeyError(printed_id)

    def holds(self, printed_id: str, *, ruleset_name: str) -> bool:
        """Whether ``printed_id`` has a handler under the ruleset called ``ruleset_name``."""
        held = self._handlers.get(printed_id)
        return held is not None and any(
            reads(each.ruleset, ruleset_name=ruleset_name) for each in held
        )

    def read_under(self, ruleset_name: str) -> Mapping[str, T]:
        """Every handler read under the ruleset called ``ruleset_name``, by printed id: what
        :meth:`get` answers one id at a time, for a caller asking it of every card on the board.
        Built once for a ruleset and again after a registration changes."""
        handlers = self._read_under.get(ruleset_name)
        if handlers is None:
            handlers = {
                printed_id: each.handler
                for printed_id, held in self._handlers.items()
                for each in held
                if reads(each.ruleset, ruleset_name=ruleset_name)
            }
            self._read_under[ruleset_name] = handlers
        return handlers

    def registrations(self) -> Iterator[tuple[str, RulesetNames]]:
        """Each printed id with the ruleset names one of its registrations carries."""
        for printed_id, held in self._handlers.items():
            for each in held:
                yield printed_id, each.ruleset

    def handlers(self) -> Iterator[T]:
        """Every handler recorded, whatever ruleset reads it."""
        for held in self._handlers.values():
            for each in held:
                yield each.handler

    def __iter__(self) -> Iterator[str]:
        return iter(self._handlers)

    def __len__(self) -> int:
        return len(self._handlers)
