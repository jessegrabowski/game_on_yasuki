import ast
import pathlib
import re
import sys
import typing


def card_slug(text: str) -> str:
    """A card title as its id. Duplicated from ``yasuki_core.install.yaml_to_sql.card_slug``, which
    is the source of truth: this runs as a pre-commit hook with no project environment, and a
    divergence shows up here as a header matching no registration rather than as bad data."""
    lowered = text.lower().replace("&", "and").replace("'", "")
    return re.sub(r"[^a-z0-9]+", "_", lowered).strip("_")


HEADER = re.compile(r"^# --- (.+) ---$", re.M)
# The reverse face of a double-faced card is its own card id, the front's with ``__back`` appended
# (``yasuki_core.install.card_index``), and its header names it by the same title plus this marker.
BACK_MARKER = " (back)"


def header_id(title: str) -> str:
    """The card id a section header's title names."""
    if title.endswith(BACK_MARKER):
        return card_slug(title.removesuffix(BACK_MARKER)) + "__back"
    return card_slug(title)


# Registrations that name a card id, by the form they take. Choice resolvers are absent: they key on
# the name of a step in a sequence rather than on a card, so they carry no id to place or order.
_DECORATORS = {
    "on",
    "granted_trigger",
    "action_discount",
    "self_grant",
    "focus_effect",
    "gold_handler",
    "recruit_discount",
    "invest_discount",
    "keyword_grant",
    "keyword_loss",
    "card_stat_grant",
    "province_stat_grant",
    "card_stat_limit",
    "province_stat_limit",
    "attach_restriction",
    "attack_strength_against",
    "challenge_cost",
    "challenge_restriction",
    "discipline_grant",
    "considered_stat",
    "equips_from_discard",
    "equip_discount",
    "before_entering_play",
    "entry_state",
    "favor_payer",
    "granted_ability",
    "granted_interrupt",
    "lobby_bar",
    "lobby_bonus_grant",
    "proclaim_gain",
    "refill_face_up",
    "tireless_grant",
}


_CALLS = {
    "register_ability",
    "register_entry",
    "register_event_entry",
    "register_ring",
    "register_trait_entry",
    "register_interrupt",
    "register_invest",
    "register_may_not_lobby",
    "register_no_enlightenment",
    "register_may_remain_bowed",
    "register_bow_waiver",
    "register_cannot_attack",
    "register_yu",
    "register_granted_yu",
    "register_yu_widening",
    "register_terrain",
    "register_condition_entry",
    "register_self_grant",
    "register_attacks_past_followers",
    "register_counts_as",
    "register_discipline",
    "register_honor_loss_reduction",
    "register_honor_requirement_waiver",
    "register_join_restriction",
    "register_negation_in_play",
    "register_recruit_restriction",
    "register_threshold_shift",
    "watch",
}

# The forms that take the event first and the card id second.
_ID_SECOND = {"on", "granted_trigger"}


class CardFunction(typing.NamedTuple):
    """A function a card module defines, and what the module does with it.

    Attributes
    ----------
    card_id : str
        The card whose section header the definition sits under.
    name : str
        The function's name.
    resolves : str or None
        The choice the function is registered to resolve, or None when it resolves none.
    registered : bool
        Whether the module puts the function to work as a handler, as against calling it from one.
    """

    card_id: str
    name: str
    resolves: str | None
    registered: bool


def registered_ids(module: pathlib.Path) -> tuple[str, ...]:
    """The card ids ``module`` registers a handler for, in source order and with repeats."""
    return tuple(card_id for card_id, _ in scoped_registrations(module))


def scoped_registrations(module: pathlib.Path) -> tuple[tuple[str, tuple[str, ...] | None], ...]:
    """Each card id ``module`` registers a handler for, in source order and with repeats, paired
    with the ``ruleset`` constants the registration names, as ``ruleset=ruleset.X.name`` or a tuple
    of them, or None when it names none.

    Sorted by position rather than taken in walk order: ``ast.walk`` is breadth-first, so a bare
    ``register_ability(...)`` statement is reached before a decorator further up the file, and the
    ids would come back interleaved by nesting depth instead of by line.
    """
    found = []
    for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in _DECORATORS or node.func.id in _CALLS:
                argument = node.args[1] if node.func.id in _ID_SECOND else node.args[0]
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    position = (argument.lineno, argument.col_offset)
                    found.append((position, argument.value, _rulesets_named(node)))
    return tuple((card_id, scope) for _, card_id, scope in sorted(found))


RULESET_NAME = re.compile(r"ruleset\.(\w+)\.name")
RULESET_NAMES = re.compile(rf"\(?{RULESET_NAME.pattern}(, {RULESET_NAME.pattern})*,?\)?")


def _rulesets_named(registration: ast.Call) -> tuple[str, ...] | None:
    """Each ``X`` in a ``ruleset=ruleset.X.name`` keyword, or a tuple of them, anywhere in the
    registration, including on an ``Ability(...)`` built inside it, or None."""
    for node in ast.walk(registration):
        if isinstance(node, ast.keyword) and node.arg == "ruleset":
            spelled = ast.unparse(node.value)
            if RULESET_NAMES.fullmatch(spelled) is not None:
                return tuple(RULESET_NAME.findall(spelled))
    return None


def _sections(source: str) -> list[tuple[int, str]]:
    """Each ``(line number, card id)`` a section header declares, in source order."""
    return [
        (number, header_id(match.group(1)))
        for number, line in enumerate(source.splitlines(), start=1)
        if (match := HEADER.match(line))
    ]


def _owning_card(sections: list[tuple[int, str]], line: int) -> str | None:
    """The card whose section ``line`` falls in, or None for a line ahead of the first header."""
    owning = [card_id for start, card_id in sections if start <= line]
    return owning[-1] if owning else None


# The calls that put a function to work as a card's handler. A name reaching one of these is
# registered; a name that never does is a helper the card's own handlers call.
_REGISTRARS = _DECORATORS | _CALLS | {"Ability", "Interrupt", "InvestAbility"}


def card_functions(module: pathlib.Path) -> tuple[CardFunction, ...]:
    """Every module-level function the module defines under a card's section header.

    A function defined ahead of the first header belongs to no card and is left out.
    """
    source = module.read_text(encoding="utf-8")
    tree = ast.parse(source)
    sections = _sections(source)
    registered = _registered_names(tree)
    found = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        owning = _owning_card(sections, node.lineno)
        if owning is None:
            continue
        resolves = _resolver_key(node)
        handler = (
            resolves is not None or node.name in registered or _has_registering_decorator(node)
        )
        found.append(CardFunction(owning, node.name, resolves, handler))
    return tuple(found)


def ability_keys(module: pathlib.Path) -> frozenset[str]:
    """Every ``key`` the module names on an :class:`Ability`, which is how a card printing several
    tells them apart."""
    found = set()
    for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
            continue
        if node.func.id != "Ability":
            continue
        for keyword in node.keywords:
            if keyword.arg == "key" and isinstance(keyword.value, ast.Constant):
                found.add(keyword.value.value)
    return frozenset(found)


def _registered_names(tree: ast.Module) -> set[str]:
    """The functions handed to a registration call, including the ``on(...)(handler)`` form."""
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        called = node.func
        registering = isinstance(called, ast.Name) and called.id in _REGISTRARS
        # on(Event, "id")(handler) registers by calling what on() returned.
        chained = (
            isinstance(called, ast.Call)
            and isinstance(called.func, ast.Name)
            and called.func.id in _REGISTRARS
        )
        if not (registering or chained):
            continue
        arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
        names.update(item.id for item in arguments if isinstance(item, ast.Name))
    return names


def _has_registering_decorator(node: ast.FunctionDef) -> bool:
    return any(
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Name)
        and decorator.func.id in _DECORATORS
        for decorator in node.decorator_list
    )


def _resolver_key(node: ast.FunctionDef) -> str | None:
    """The choice ``node`` is registered to resolve, or None when it resolves none."""
    for decorator in node.decorator_list:
        if (
            isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Name)
            and decorator.func.id == "choice_resolver"
            and decorator.args
            and isinstance(decorator.args[0], ast.Constant)
            and isinstance(decorator.args[0].value, str)
        ):
            return decorator.args[0].value
    return None


def headers(module: pathlib.Path) -> tuple[str, ...]:
    """The card titles ``module`` declares section headers for, in source order."""
    return tuple(HEADER.findall(module.read_text(encoding="utf-8")))


# The jobs a card's handler can hold, spelled the way its name has to end. A handler's name is its
# card's id and one of these, so a card's whole implementation answers a grep for its id and every
# function of a kind answers a grep for its role. A card printing several abilities qualifies the
# role with that ability's key, as in ``_incendiary_archers_fear_effects``, since one name per
# role would collide between them. A card printing an ability that is also taken as an Interrupt
# qualifies the Interrupt's parts with ``interrupt``, as in ``_x_interrupt_cost``.
ROLES = frozenset(
    {
        # the parts of an activated ability
        "cost",
        "targets",
        "target_count",
        "uses_per_turn",
        "label",
        "effects",
        "interrupt",
        "applies",
        # the parts of an entry from hand
        "condition",
        "entry_effects",
        "proclaim_gain",
        "tireless_grant",
        "granted_ability",
        "granted_interrupt",
        # the per-registry hooks
        "invest",
        "gold",
        "recruit_discount",
        "invest_discount",
        "action_discount",
        "join_restriction",
        "yu",
        "reaches",
        "keywords",
        "keyword_loss",
        "stat_grant",
        "stat_limit",
        "considered_stat",
        "attach_restriction",
        "challenge_restriction",
        "refill_face_up",
        "challenge_cost",
        "discipline_grant",
        "equips_from_discard",
        "equip_discount",
        "attack_strength",
        "lobby_bonus",
        "favor_payer",
        "entry_state",
        "before_entering_play",
        "lobby_bar",
        "focus_effect",
        "negation",
        # triggers, named for the event they answer
        "action_resolved",
        "assigned",
        "battle_resolved",
        "battle_ended",
        "battle_segment_started",
        "duel_resolved",
        "bowed",
        "producing_gold",
        "produced_gold",
        "entered_play",
        "destroyed",
        "straightened",
        "turn_boundary",
        "phase_started",
        "counter_changed",
        "province_destroyed",
        "province_destroying",
        "card_discarded",
        "dishonored",
        "rehonored",
        "entered_play_or_destroyed",
    }
)


INTERRUPT_QUALIFIER = "interrupt"


def _named_conventionally(function: CardFunction, keys: frozenset[str]) -> bool:
    """A resolver is named for the choice it resolves, a handler for its card and its role, and a
    helper only has to carry its card's id. ``keys`` are the ability keys the module registers, each
    of which may qualify a role."""
    if function.resolves is not None:
        return function.name == f"_resolve_{function.resolves}"
    prefix = f"_{function.card_id}_"
    if not function.name.startswith(prefix):
        return False
    if not function.registered:
        return True
    suffix = function.name.removeprefix(prefix)
    qualified = {f"{key}_{role}" for key in (*keys, INTERRUPT_QUALIFIER) for role in ROLES}
    return suffix in ROLES or suffix in qualified


def _out_of_order(module: pathlib.Path) -> list[str]:
    ids = list(dict.fromkeys(registered_ids(module)))
    pairs = zip(ids, ids[1:], strict=False)
    return [f"{later} follows {earlier}" for earlier, later in pairs if later < earlier]


def _split_headers(module: pathlib.Path) -> list[str]:
    seen, repeated = set(), []
    for line, card_id in _sections(module.read_text(encoding="utf-8")):
        if card_id in seen:
            repeated.append(f"line {line}: a second header for {card_id}")
        seen.add(card_id)
    return repeated


def _header_mismatch(module: pathlib.Path) -> list[str]:
    sectioned = _sections(module.read_text(encoding="utf-8"))
    registered = list(dict.fromkeys(registered_ids(module)))
    return [
        f"line {line}: the header names {card_id}, the block registers {beneath}"
        for (line, card_id), beneath in zip(sectioned, registered, strict=False)
        if card_id != beneath
    ]


def _interleaved(module: pathlib.Path) -> list[str]:
    ids = registered_ids(module)
    runs = [card_id for index, card_id in enumerate(ids) if index == 0 or ids[index - 1] != card_id]
    return [
        f"{card_id} is registered in {runs.count(card_id)} separate runs"
        for card_id in dict.fromkeys(runs)
        if runs.count(card_id) > 1
    ]


def _misnamed(module: pathlib.Path) -> list[str]:
    keys = ability_keys(module)
    return [
        f"{function.name} should start with _{function.card_id}_"
        for function in card_functions(module)
        if not _named_conventionally(function, keys)
    ]


CHECKS = (
    ("cards are not in alphabetical order", _out_of_order),
    ("a card has a second header", _split_headers),
    ("a header does not name the card beneath it", _header_mismatch),
    ("a card's registrations are interleaved with another's", _interleaved),
    ("a handler is not named for its card and its job", _misnamed),
)


def main(argv: list[str]) -> int:
    problems = [
        f"{path}: {label}: {detail}"
        for path in argv
        for label, check in CHECKS
        for detail in check(pathlib.Path(path))
    ]
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
