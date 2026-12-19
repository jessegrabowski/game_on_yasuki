import ast
import datetime
from dataclasses import dataclass
import difflib
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
import re
import sys
from pathlib import Path

from yasuki_core.engine.rules.abilities import registry
from yasuki_core import DATABASE_DIR, ruleset
from yasuki_core.engine.rules.abilities.model import Ability, CardLocation, Interrupt
from yasuki_core.engine.rules.effects import Effect
from yasuki_core.engine.rules.vocabulary.segments import Boundary
from yasuki_core.yaml_io import read_yaml
from yasuki_core.engine.rules import (
    state_based_actions,
    triggers,
)
from yasuki_core.engine.registrar import CARD_REGISTRIES, RulesetNames, named_rulesets

# The ability hints are keyed by printed id like every other per-card registry, so they are
# validated here even though a policy is not a rule. Imported for the registration it performs
# -- the registry catalogues itself when this module runs.
from yasuki_core import bots
from yasuki_core.bots import hints  # noqa: F401

# Without this the registries are empty and every check below passes vacuously.
from yasuki_core.engine.rules import cards  # noqa: F401
from yasuki_core.engine.rules.rulebook import proxies
from yasuki_core.engine import rules
from yasuki_core.install.card_index import (
    DEFAULT_CARDS_PATH,
    SetEntry,
    iter_set_entries,
    read_index,
)
from yasuki_core.install.card_state import (
    Printing,
    select_printing,
)
from yasuki_core.install.format_metadata import FORMAT_METADATA, arc_closes
from yasuki_core.game_pieces.text_split import Ability as TextBoxAbility, split_text_box

DEFAULT_SET_INFO_PATH = DATABASE_DIR / "set_info.yaml"


def registered_card_ids() -> dict[str, frozenset[str]]:
    """
    Every card id the engine keys a per-card handler on, grouped by the registry holding it.

    Every registry built through :mod:`~yasuki_core.engine.registrar` reports itself, so a new one
    is validated without being listed here. The ones below are not built that way: they keep
    bespoke registration rules, and the triggers are keyed by event first.

    ``CHOICE_RESOLVERS`` is absent by design. It keys on the *kind* of a pending choice rather than
    on a card. ``modest_farm_straighten`` and ``sincerity_seed`` name steps in a sequence, not
    cards, so validating it against the card index would report failures that are not defects.
    """
    derived = {registry.label: frozenset(registry) for registry in CARD_REGISTRIES}
    return {
        **derived,
        "abilities": frozenset(registry._ABILITIES),
        "interrupts": frozenset(registry._INTERRUPTS),
        "condition watches": frozenset(triggers._WATCHES),
        "triggers": frozenset(
            card_id
            for by_zone in triggers._TRIGGERS.values()
            for by_card in by_zone.values()
            for card_id in by_card
        ),
        "granted triggers": frozenset(
            card_id for by_card in triggers._GRANTED_TRIGGERS.values() for card_id in by_card
        ),
    }


def card_keyed_data() -> dict[str, frozenset[str]]:
    """Every card id the engine names as *data* rather than as a handler, grouped by the list
    holding it.

    Kept apart from :func:`~.registered_card_ids` because these ids do not live in a set module. A
    card excepted from a rulebook rule is a property of the card, listed beside the rule it excepts,
    and the layout scan would report every one of them as a registration it could not find. They are
    validated against the card index all the same.
    """
    return {"chi death exemptions": state_based_actions.CHI_DEATH_EXEMPT}


def duplicate_registrations(
    trigger_registry: dict[type, dict[CardLocation, dict[str, list[triggers.Registration]]]]
    | None = None,
) -> list[str]:
    """
    One human-readable line per card id whose trigger is registered more than once.

    Only ``_TRIGGERS`` can hold a duplicate. It appends, so a handler copy-pasted into a second
    module fires the trigger twice, producing a wrong game state rather than a loud failure. Every
    other per-card registry raises on a repeated registration.

    Parameters
    ----------
    trigger_registry : dict, optional
        Event type to a dict of :class:`~yasuki_core.engine.rules.vocabulary.locations.CardLocation`
        to a dict of card id to its :class:`~yasuki_core.engine.rules.triggers.Registration`
        records. Defaults to the engine's own trigger registry.
    """
    if trigger_registry is None:
        trigger_registry = triggers._TRIGGERS

    problems = []
    for event_type, by_zone in sorted(trigger_registry.items(), key=lambda item: item[0].__name__):
        for location, by_card in sorted(by_zone.items(), key=lambda item: item[0].value):
            for card_id, hooks in sorted(by_card.items()):
                for name, count in _read_together_counts(hooks).items():
                    problems.append(
                        f"triggers: {card_id} registers {name} for {event_type.__name__} "
                        f"{count} times in the {location.value}"
                    )
    return problems


def _read_together_counts(hooks: Sequence[triggers.Registration]) -> dict[str, int]:
    """Each trigger name some ruleset would read more than once for one event, with how many
    times: the same function registered twice under one ruleset, or once for every arc and again
    under one. A function registered at each edge of a step answers a different event at each, so
    the edges are counted apart."""
    by_name: dict[tuple[str, Boundary | None], list[RulesetNames]] = {}
    for held in hooks:
        by_name.setdefault((held.trigger.__qualname__, held.boundary), []).append(held.ruleset)
    counts = {}
    for (name, _), rulesets in sorted(by_name.items(), key=lambda item: item[0][0]):
        unscoped = rulesets.count(None)
        per_ruleset = Counter(
            name for each in rulesets if each is not None for name in named_rulesets(each)
        )
        widest = unscoped + max(per_ruleset.values(), default=0)
        if widest > 1:
            counts[name] = max(counts.get(name, 0), widest)
    return counts


# Back faces whose printed text the engine cannot model yet, so their fronts stand implemented
# alone. The Palatial Estate's back gives the seat's Favor actions Repeatable, which no rule reads.
UNMODELED_BACKS = frozenset({"the_palatial_estate_of_the_crane__back"})


def unregistered_back_faces(
    registries: dict[str, frozenset[str]] | None = None, known: frozenset[str] | None = None
) -> list[str]:
    """
    One human-readable line per implemented card whose back face has no registration at all.

    A double-faced card is two card ids, and a front implemented without its back plays as a
    blank once flipped, which nothing else reports. A back listed in ``UNMODELED_BACKS`` is a
    known gap and is not reported.

    Parameters
    ----------
    registries : dict mapping str to frozenset of str, optional
        Registry name to the card ids it keys on. Defaults to the engine's own registries.
    known : frozenset of str, optional
        Every card id. Defaults to the packaged index.
    """
    if registries is None:
        registries = registered_card_ids()
    if known is None:
        known = read_index()

    registered = frozenset().union(*registries.values())
    return [
        f"{card_id} is implemented but its back face {card_id}__back is not"
        for card_id in sorted(registered)
        if f"{card_id}__back" in known
        and f"{card_id}__back" not in registered
        and f"{card_id}__back" not in UNMODELED_BACKS
    ]


def unregistered_card_ids(registries: dict[str, frozenset[str]] | None = None) -> list[str]:
    """
    One human-readable line per handler keyed on an id no card has, each with a nearest-match hint.

    A handler registered under a misspelled id never fires and never errors, so the card is silently
    dead. The hint is what turns that into a one-line fix: ``milet_farm`` reads as correct until
    something puts ``millet_farm`` beside it.

    Parameters
    ----------
    registries : dict mapping str to frozenset of str, optional
        Registry name to the card ids it keys on. Defaults to the engine's own registries.

    Returns
    -------
    list of str
        Sorted problem descriptions, empty when every registered id names a real card.
    """
    if registries is None:
        registries = registered_card_ids() | card_keyed_data()

    known = read_index() | frozenset(proxies.RULEBOOK_PROXY_PRINTS)
    problems: list[str] = []
    for label, card_ids in sorted(registries.items()):
        for card_id in sorted(card_ids - known):
            closest = difflib.get_close_matches(card_id, known, n=1)
            hint = f". Did you mean {closest[0]}?" if closest else ""
            problems.append(f"{label}: no card has the id {card_id!r}{hint}")
    return problems


# A printed designator whose registration goes by another name. The older arcs print Reaction for
# the action the ShE datasheet calls a Response, and the engine registers both as RESPONSE. Three
# Dynasties prints Reaction as well for one taken to an action's targets before it resolves (CR,
# Action Sequence step D), which the engine registers as an Interrupt.
_AS_REGISTERED = {"Reaction": ("Response", "Interrupt")}
# The ShE templating of a Limited action: an Open designator whose text opens on the turn condition.
_ON_YOUR_TURN = re.compile(r"If it is your turn\b")


def _registered_designators(ability: TextBoxAbility) -> frozenset[str]:
    words = frozenset(
        registered
        for word in ability.designators
        for registered in _AS_REGISTERED.get(word, (word,))
    )
    if "Open" in words and _ON_YOUR_TURN.match(ability.text):
        return (words - {"Open"}) | {"Limited"}
    return words


def _release_calendar(
    set_info_path: Path,
) -> tuple[dict[str, datetime.date | None], dict[str, datetime.date]]:
    """Each set name mapped to its release date, and each arc to its earliest set release."""
    released: dict[str, datetime.date | None] = {}
    opened: dict[str, datetime.date] = {}
    for arc in read_yaml(set_info_path)["arcs"]:
        for entry in arc.get("sets", ()):
            release_date = entry.get("release_date")
            released[entry["set_name"]] = release_date
            if release_date is not None:
                opened[arc["name"]] = min(release_date, opened.get(arc["name"], release_date))
    return released, opened


@dataclass(frozen=True)
class CardPrintings:
    """Every printing of every card, with the release calendar that orders them.

    Parameters
    ----------
    entries : mapping of str to tuple of :class:`~yasuki_core.install.card_index.SetEntry`
        Card id to its printings, in the order the set files list them.
    released : mapping of str to date or None
        Set name to its release date, None for a set with no date.
    closes : mapping of str to date or None
        Arc name to the day it closed, None for one still open.
    """

    entries: Mapping[str, tuple[SetEntry, ...]]
    released: Mapping[str, datetime.date | None]
    closes: Mapping[str, datetime.date | None]

    @classmethod
    def load(cls, cards_dir: Path, set_info_path: Path) -> "CardPrintings":
        """Read the printings from disk.

        Parameters
        ----------
        cards_dir : path
            Directory of per-set YAML files.
        set_info_path : path
            The arc-grouped set metadata carrying each set's release date.
        """
        released, opened = _release_calendar(set_info_path)
        entries: dict[str, list[SetEntry]] = {}
        for entry in iter_set_entries(cards_dir):
            entries.setdefault(entry.card_id, []).append(entry)
        return cls(
            entries={card_id: tuple(held) for card_id, held in entries.items()},
            released=released,
            closes=arc_closes(opened),
        )

    def read_under(self, card_id: str, ruleset_name: str) -> SetEntry | None:
        """The printing a ruleset reads ``card_id`` from: the one Cardinal Rule 2 selects for the
        ruleset's ``card_format``, or None when no printing of the card is legal in that format.

        A back face prints no legality of its own, so it is read from the set its front face is.
        """
        held = _first_per_set(self.entries.get(card_id, ()))
        if not held:
            return None
        fronts = _first_per_set(self.entries.get(card_id.removesuffix("__back"), ())) or held
        card_format = ruleset.named(ruleset_name).card_format
        meta = FORMAT_METADATA[card_format]
        printings = [
            Printing(
                released=self.released.get(front.set_name),
                publisher=front.publisher,
                legal_in=frozenset(front.legality),
                text=front.text,
                stats={},
                keywords=(),
                source=held[source],
            )
            for source, front in fronts.items()
            if source in held and card_format in front.legality
        ]
        selected = select_printing(
            printings=printings,
            rule=meta.printing_rule,
            closes=self.closes.get(meta.arc) if meta.arc else None,
        )
        return None if selected is None else selected.source

    def modeled_by(self, card_id: str, names: RulesetNames) -> SetEntry | None:
        """The printing a registration of ``card_id`` naming ``names`` models: the one its first
        ruleset reads, or the card's newest printing for a registration naming none. None for an id
        no set prints."""
        read = None if names is None else self.read_under(card_id, named_rulesets(names)[0])
        if read is not None:
            return read
        return max(reversed(self.entries.get(card_id, ())), key=self._undated_last, default=None)

    def _undated_last(self, entry: SetEntry) -> tuple[datetime.date, str]:
        return self.released.get(entry.set_name) or datetime.date.max, entry.source.stem


def _first_per_set(entries: Sequence[SetEntry]) -> dict[Path, SetEntry]:
    held: dict[Path, SetEntry] = {}
    for entry in entries:
        held.setdefault(entry.source, entry)
    return held


def unprinted_registrations(
    printings: CardPrintings,
    abilities: Mapping[str, Sequence[Ability]] | None = None,
    interrupts: Mapping[str, Sequence[Interrupt[Effect]]] | None = None,
) -> list[str]:
    """
    One human-readable line per registration whose ``printed_index`` names no ability its card
    prints, or one the registration could not be.

    A registration with no ``label`` shows the printed ability its index names, read off the card's
    text, so the index has to land on an ability the modeled printing prints under designators
    that cover the registration's timings. A registration with a ``label`` is one the text prints
    no ability for, and is left alone.

    Parameters
    ----------
    printings : :class:`~.CardPrintings`
        The printings the registrations are judged against.
    abilities : mapping of str to sequence of :class:`~yasuki_core.engine.rules.abilities.model.Ability`, optional
        Card id to its registered abilities. Defaults to every registration, whatever its ruleset,
        since each is judged against the printing its own ruleset models.
    interrupts : mapping of str to sequence of :class:`~yasuki_core.engine.rules.abilities.model.Interrupt`, optional
        Card id to its registered Interrupts. Defaults to every registration.

    Returns
    -------
    list of str
        Sorted problem descriptions, empty when every index lands where it should.
    """
    if abilities is None:
        abilities = registry._ABILITIES
    if interrupts is None:
        interrupts = registry._INTERRUPTS
    problems: list[str] = []
    for card_id in sorted(set(abilities) | set(interrupts)):
        held: list[tuple[str, int, RulesetNames, frozenset[str]]] = [
            (
                f"{card_id}[{a.key}]" if a.key else card_id,
                a.printed_index,
                a.ruleset,
                frozenset(t.name.replace("_", " ").title() for t in a.timings),
            )
            for a in abilities.get(card_id, ())
            if not isinstance(a.label, str)
        ]
        held += [
            (card_id, i.printed_index, i.ruleset, frozenset({"Interrupt"}))
            for i in interrupts.get(card_id, ())
            if not isinstance(i.label, str)
        ]
        for name, index, names, timings in held:
            printing = printings.modeled_by(card_id, names)
            if printing is None:
                # An id no set prints is the unregistered-id check's to report, not a wrong index.
                continue
            printed = split_text_box(printing.text).abilities
            if index >= len(printed):
                problems.append(
                    f"abilities: {name} names printed ability {index}, and its text prints "
                    f"{len(printed)}"
                )
                continue
            ability = printed[index]
            designators = _registered_designators(ability)
            if designators and not timings <= designators:
                problems.append(
                    f"abilities: {name} names printed ability {index}, which is "
                    f"{'/'.join(sorted(designators))} where the registration is "
                    f"{'/'.join(sorted(timings))}"
                )
    return sorted(problems)


def card_registrations() -> Iterator[tuple[str, str, RulesetNames]]:
    """Every registration a card module makes, as its registry's label, its card id and the ruleset
    names it carries. The ability hints are left out: a hint is a policy for a bot, read whatever
    the ruleset."""
    for built in CARD_REGISTRIES:
        if built is not hints.ABILITY_HINTS:
            for card_id, names in built.registrations():
                yield built.label, card_id, names
    for card_id, abilities in registry._ABILITIES.items():
        yield from (("abilities", card_id, held.ruleset) for held in abilities)
    for card_id, interrupts in registry._INTERRUPTS.items():
        yield from (("interrupts", card_id, held.ruleset) for held in interrupts)
    for card_id, watches in triggers._WATCHES.items():
        yield from (("condition watches", card_id, held.ruleset) for held in watches)
    for by_zone in triggers._TRIGGERS.values():
        for by_card in by_zone.values():
            for card_id, hooks in by_card.items():
                yield from (("triggers", card_id, held.ruleset) for held in hooks)
    for by_card in triggers._GRANTED_TRIGGERS.values():
        for card_id, granted in by_card.items():
            yield from (("granted triggers", card_id, held.ruleset) for held in granted)


def misscoped_registrations(
    printings: CardPrintings,
    registrations: Sequence[tuple[str, str, RulesetNames]] | None = None,
) -> list[str]:
    """
    One human-readable line per registry and card whose registration names the wrong rulesets.

    A registration is written against one printing of its card, so it names the rulesets that read
    that printing. It may not name none while a defined ruleset reads the card, name a ruleset no
    printing of the card is legal under, or name several that read different printings. A rulebook
    proxy has no printing, so a registration on one may name only rulesets that deal the proxy.

    Parameters
    ----------
    printings : :class:`~.CardPrintings`
        The printings each ruleset reads from.
    registrations : sequence of (str, str, str or tuple of str or None), optional
        Each registration as its registry's label, its card id and the ruleset names it carries.
        Defaults to :func:`card_registrations`.

    Returns
    -------
    list of str
        Sorted problem descriptions, empty when every registration names what reads it.
    """
    if registrations is None:
        registrations = list(card_registrations())
    problems: set[str] = set()
    for label, card_id, names in registrations:
        if names is None:
            reading = [
                each.name for each in ruleset.RULESETS if printings.read_under(card_id, each.name)
            ]
            if reading:
                problems.add(
                    f"{label}: {card_id} names no ruleset, and {'/'.join(reading)} reads it"
                )
            continue
        named = named_rulesets(names)
        if card_id in proxies.RULEBOOK_PROXY_PRINTS:
            problems.update(
                f"{label}: {card_id} names {name}, which deals no such proxy"
                for name in named
                if card_id not in ruleset.named(name).rulebook_proxies
            )
            continue
        read = {name: printings.read_under(card_id, name) for name in named}
        for name, printing in read.items():
            if printing is None:
                problems.add(f"{label}: {card_id} names {name}, which reads no printing of it")
        sets = {printing.set_name for printing in read.values() if printing is not None}
        if len(sets) > 1:
            problems.add(
                f"{label}: {card_id} names {'/'.join(named)}, which read different printings "
                f"({', '.join(sorted(sets))})"
            )
    return sorted(problems)


# The per-card registries registration_audit validates by name. Everything built through the
# registrar is absent on purpose -- those report themselves, which is the point of it.
VALIDATED_REGISTRIES = {
    "_ABILITIES",
    "_INTERRUPTS",
    "CHI_DEATH_EXEMPT",
    "_TRIGGERS",
    "_GRANTED_TRIGGERS",
    "_WATCHES",
}


# Module-level collections under engine/rules that key on something other than a card. Each is
# named so that a genuinely new registry cannot arrive unnoticed: the guard below insists every
# collection it finds is either validated or listed here, so classifying a new one is a decision
# someone has to make rather than one they can skip.
NOT_KEYED_BY_CARD = {
    "CHOICE_RESOLVERS",  # keyed by the kind of a pending choice
    "_OPTIONAL_COST_ANSWERS",  # likewise -- a bot hint's answers, by resolver
    "CHOICE_PROMPTS",  # likewise, and it lives in decisions
    "CHOICE_PICKS",  # likewise
    "POLICIES",  # keyed by policy name
    "AGENTS",  # keyed by agent name
    "ACTION_TIMINGS",  # keyed by action type
    "PHASE_TIMINGS",  # keyed by phase
    "BATTLE_SEGMENT_TIMINGS",  # keyed by battle segment
    "FIRED_MOMENTS",  # the moments the flow resolves
    "_AFTER_BATTLE_SEGMENT",  # the segment order
    "_OPEN_SEGMENT",  # keyed by Attack Phase segment: the procedure that opens each
    "_ACTION_WORDING",  # keyed by action type, for describe_action
    "_RULEBOOK_TRIGGERS",  # keyed by event type: the rulebook's own triggers, no card behind them
    "_LABELS",  # keyed by trigger: how the active player is told each one's name
    "WINDOWS",  # the event types a step fires before committing
    "STEP_ROUNDS",  # the round kinds that are a step inside a resolving action
    "ROUNDS_OVER_HELD_WORK",  # the round kinds that close into work held beneath them
    "_CONDITIONS",  # keyed by Condition: what a conditional modifier asks of a card
    "KEYWORD_ABILITIES",  # keyed by keyword: the abilities one confers on every card carrying it
    "LOCATION_ABILITIES",  # keyed by location: the abilities it confers on every card sitting there
    "KEYWORD_INTERRUPTS",  # keyed by keyword: the Interrupts one confers on every card carrying it
    "_RULEBOOK_KEYS",  # ability keys the rulebook reserves, not card ids
    "_COURAGE_ADJUSTMENTS",  # keyed by the wording of an adjustment the Interrupt offers
    "_HONOR_ADJUSTMENTS",  # likewise
    "_ROLE_LOCATIONS",  # keyed by zone role: the location each zone is
    "RULEBOOK_PROXY_PRINTS",  # keyed by an engine-owned proxy id, which names no catalog card
    "FAVOR_ABILITY_KEYS",  # the keys of the abilities on the Favor proxies
    "_FAVOR_PROXY_CARD_IDS",  # each seat's Favor proxy, by the card id it is dealt under
}


COLLECTIONS = ("dict", "set", "frozenset")
# Every package this audit validates a registry in. ``bots`` is here because the ability hints are
# keyed by printed id like any other per-card registry, so the scan has to follow it out of
# ``rules``.
SCANNED = (rules, bots)


# What a registry built through the registrar looks like in source. These need no entry in
# VALIDATED_REGISTRIES: they report themselves at import, so validation reads them whatever they
# are named and wherever they live.
REGISTRAR = ("FlagRegistry", "HandlerRegistry")


def module_level_collections() -> set[str]:
    """Every module-level dict, set and frozenset *defined* in the scanned packages.

    Read from the source rather than from the imported modules, and read recursively. A re-exported
    name shows up in ``vars`` without the module owning it, which is the failure this exists to
    prevent, so a registry in a module nobody thought to list shows up here regardless, including
    one inside a package or in a package the rules layer does not own.
    """
    return {
        name
        for package in SCANNED
        for path in Path(str(package.__file__)).parent.rglob("*.py")
        for name in _collections_defined_in(path)
    }


def _built_by_the_registrar(value: ast.expr | None) -> bool:
    """Whether this binding is a registry the registrar catalogues, which validation finds
    itself."""
    return isinstance(value, ast.Call) and getattr(value.func, "id", "") in REGISTRAR


def _collections_defined_in(path: Path) -> set[str]:
    """The module-level collection names one source file binds, by annotation or by literal."""
    found: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if _built_by_the_registrar(node.value):
                continue
            if any(kind in ast.unparse(node.annotation) for kind in COLLECTIONS):
                found.add(node.target.id)
        elif isinstance(node, ast.Assign):
            literal = isinstance(node.value, ast.Dict | ast.Set)
            call = (
                isinstance(node.value, ast.Call)
                and getattr(node.value.func, "id", "") in COLLECTIONS
            )
            if _built_by_the_registrar(node.value):
                continue
            if literal or call:
                found.update(target.id for target in node.targets if isinstance(target, ast.Name))
    return found


def unvalidated_registries(collections: set[str] | None = None) -> list[str]:
    """
    One human-readable line per module-level collection that no check here reads.

    A registry built through :mod:`~yasuki_core.engine.registrar` catalogues itself and needs no
    entry here. One written as a plain dict, set, or frozenset does not, and nothing else notices,
    since :func:`~.unregistered_card_ids` only iterates the registries it is handed. Classifying it
    is a decision someone must make explicitly.

    Parameters
    ----------
    collections : set of str, optional
        The module-level collection names to classify. Default is every one the scan finds.
    """
    found = module_level_collections() if collections is None else collections
    unclassified = found - VALIDATED_REGISTRIES - NOT_KEYED_BY_CARD
    return [
        f"{name} is a module-level registry no check reads; "
        "add it to VALIDATED_REGISTRIES or to NOT_KEYED_BY_CARD"
        for name in sorted(unclassified)
    ]


def main(
    registries: dict[str, frozenset[str]] | None = None,
    trigger_registry: dict[type, dict[CardLocation, dict[str, list[triggers.Registration]]]]
    | None = None,
) -> int:
    printings = CardPrintings.load(DEFAULT_CARDS_PATH, DEFAULT_SET_INFO_PATH)
    problems = (
        unregistered_card_ids(registries)
        + unregistered_back_faces(registries)
        + duplicate_registrations(trigger_registry)
        + unvalidated_registries()
        + unprinted_registrations(printings)
        + misscoped_registrations(printings)
    )
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
