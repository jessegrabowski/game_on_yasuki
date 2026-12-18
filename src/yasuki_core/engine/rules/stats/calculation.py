from collections.abc import Iterator, Sequence
from dataclasses import replace

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.board.seats import seat_stronghold
from yasuki_core.engine.rules.units.membership import attachments_of
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.rules.vocabulary.modifiers import (
    AttachedChange,
    ChangeIdentity,
    ConditionalModifier,
    Duration,
    Minimum,
    Modifier,
    RecordedChange,
    Stat,
    StatChangeNegation,
    TextChange,
    TokenChange,
)
from yasuki_core.engine.rules.stats.conditions import condition_holds
from yasuki_core.engine.rules.stats.ongoing_grants import grant_applies
from yasuki_core.engine.rules.stats.stat_grants import (
    Granter,
    ProvinceGranter,
    granted_stats,
    province_granters,
    stat_granters,
)
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.table import ZoneKey
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import AttachmentType
from yasuki_core.game_pieces.counters import counter_from_key
from yasuki_core.game_pieces.prints import AttachmentPrint, SenseiPrint, StrongholdPrint


# What a Sensei grants the Stronghold rather than folding into its printed stats (CR, Sensei: the
# modifiers "are continually applied to the Stronghold's stats" and are "treated like any other
# modifier"). Starting Family Honor is absent: it is a seat scalar read once at setup, not a card
# stat anything reads again.
_SENSEI_GRANTED_STATS = (Stat.GOLD_PRODUCTION, Stat.PROVINCE_STRENGTH)

# The stats an attachment other than a Follower prints as modifiers to its Personality.
_LENT_STATS = (Stat.FORCE, Stat.CHI)

# The records that name the one card or Province they reach.
_TARGETED_RECORDS = (Modifier, Minimum)


def _senseis_of(game: GameState, seat: PlayerId) -> Iterator[L5RCard]:
    """The Senseis ``seat`` has in play. A Sensei bows and acts on its own (CR, Sensei), so it is a
    modifier source beside the Stronghold rather than part of it."""
    return (
        card
        for card in game.table.battlefield.cards
        if isinstance(card.printed, SenseiPrint) and card.owner is seat
    )


def active_modifiers(
    game: GameState,
    card: L5RCard,
    stat: Stat,
    *,
    granters: Sequence[Granter] | None = None,
) -> Iterator[Modifier]:
    """Every modifier adjusting ``card``'s ``stat`` right now, less what a
    :class:`~.StatChangeNegation` on ``card`` negates: one from each counter it holds, granting its
    per-count stat while in play, one from each card attached to it for the modifier that card
    prints, one from each card in play whose text gives it a stat, one from each Sensei its seat
    controls when ``card`` is a Stronghold, the recorded modifiers targeting it, and the recorded
    conditional modifiers whose condition ``card`` meets at this read, a ``WHILE_SOURCE_IN_PLAY``
    one of either only while its source is on the battlefield.

    Everything but the recorded modifiers is read off the board, so a derived grant lasts exactly as
    long as the card granting it stays in play, whenever that card arrived.

    This names each change, for a caller that explains a stat or negates part of it.
    :func:`effective_stat` and :func:`unbounded_stat` sum the same sources as plain numbers and
    come here only when a negation reaches ``card``. A Province's strength is only ever summed: no
    negation reaches a Province, so its changes are never named.

    Parameters
    ----------
    granters : sequence of Granter, optional
        The board's :func:`~.stat_granters`, for a caller reading many cards against one board.
        Default None, read off the board here.
    """
    negations = [
        held
        for held in game.ongoing
        if isinstance(held, StatChangeNegation)
        and held.stat is stat
        and card.id in held.subjects
        and grant_applies(game, held)
    ]
    changes = _changes(game, card, stat, granters=granters)
    if not negations:
        yield from (modifier for _, modifier in changes)
        return
    for identity, modifier in changes:
        amount = modifier.amount
        # Every negation's answer has the sign of the amount, so the largest is the most negated.
        negated = max((negation.negated(stat, amount, identity) for negation in negations), key=abs)
        if negated == 0:
            yield modifier
        elif negated != amount:
            yield replace(modifier, amount=amount - negated)


def stat_changes(
    game: GameState, card: L5RCard, stat: Stat, *, granters: Sequence[Granter] | None = None
) -> frozenset[ChangeIdentity]:
    """The changes to ``card``'s ``stat`` in force right now that are bonuses or penalties, by
    identity: what a negation of current changes captures as it is laid.

    Parameters
    ----------
    granters : sequence of Granter, optional
        The board's :func:`~.stat_granters`, for a caller asking of many cards against one board.
        Default None, read off the board here.
    """
    return frozenset(
        identity
        for identity, modifier in _changes(game, card, stat, granters=granters)
        if identity is not None and modifier.amount
    )


def _changes(
    game: GameState,
    card: L5RCard,
    stat: Stat,
    *,
    granters: Sequence[Granter] | None,
) -> Iterator[tuple[ChangeIdentity | None, Modifier]]:
    """Every modifier adjusting ``card``'s ``stat``, each with its identity as a bonus or penalty,
    or None for one that is neither: an Item's printed modifier (CR, Bonuses and Penalties 0.1), a
    Sensei's (0.2), and the second Weapon a Kensai holds, which raises a limit. The sources are
    those :func:`stat_total` sums for a card."""
    granters = stat_granters(game) if granters is None else granters
    card_id = card.id
    # A counter's source is its holder, in play by construction here (this is only reached for an
    # in-play card), so no source-in-play check is needed for the derived modifiers.
    for key, count in card.counters.items():
        per_count = getattr(counter_from_key(key), stat.value, 0) if count else 0
        if per_count:
            tokens = Modifier(
                card_id, card_id, stat, per_count * count, Duration.WHILE_SOURCE_IN_PLAY
            )
            yield TokenChange(card_id, key, count), tokens
    for attached in attachments_of(game, card):
        amount = _lent(game, attached, stat, granters)
        if amount:
            is_item = attached.attachment_type is AttachmentType.ITEM
            identity = None if is_item else AttachedChange(card_id, attached.id)
            yield (
                identity,
                Modifier(attached.id, card_id, stat, amount, Duration.WHILE_SOURCE_IN_PLAY),
            )
    for granting, clause, amount in granted_stats(game, card, stat, granters=granters):
        granted = Modifier(granting.id, card_id, stat, amount, Duration.WHILE_SOURCE_IN_PLAY)
        yield TextChange(card_id, granting.id, clause), granted
    # Kensai raises the limit rather than exempting him from it: Two-Handed still binds a Kensai,
    # and that rule is checked separately.
    if stat is Stat.WEAPON_LIMIT and keywords.KENSAI in effective_keywords(game, card):
        yield None, Modifier(card_id, card_id, stat, 1, Duration.WHILE_SOURCE_IN_PLAY)
    if stat in _SENSEI_GRANTED_STATS and isinstance(card.printed, StrongholdPrint):
        for sensei in _senseis_of(game, card.owner):
            delta = getattr(sensei, stat.value)
            if delta:
                yield (
                    None,
                    Modifier(sensei.id, card_id, stat, delta, Duration.WHILE_SOURCE_IN_PLAY),
                )
    for held in game.ongoing:
        if isinstance(held, Modifier):
            if held.stat is stat and held.target_id == card_id and grant_applies(game, held):
                yield RecordedChange(card_id, held.serial), held
        elif (
            isinstance(held, ConditionalModifier)
            and held.stat is stat
            and grant_applies(game, held)
            and condition_holds(game, card, held.condition)
        ):
            conditional = Modifier(held.source_id, card_id, stat, held.amount, held.duration)
            yield RecordedChange(card_id, held.serial), conditional


def _lends(card: L5RCard, stat: Stat) -> bool:
    """Whether ``card`` is an attachment other than a Follower and ``stat`` one it prints only as a
    modifier to its Personality."""
    return (
        stat in _LENT_STATS
        and isinstance(card.printed, AttachmentPrint)
        and card.attachment_type is not AttachmentType.FOLLOWER
    )


def _lent(game: GameState, attached: L5RCard, stat: Stat, granters: Sequence[Granter]) -> int:
    """What ``attached`` gives its Personality for ``stat``: a Follower's printed modifier, or any
    other attachment's own stat with the changes it carries, its tokens among them (CR, Token)."""
    base = getattr(attached, f"{stat.value}_modifier", 0)
    if base is None or not _lends(attached, stat):
        return base or 0
    return stat_total(game, attached, stat, base, granters)[0]


def printed_stat(card: L5RCard, stat: Stat) -> int | None:
    """``card``'s printed ``stat``, or None where it prints none. An attachment other than a
    Follower prints its Force and Chi as the modifiers it gives its Personality, so those are its
    Force and Chi."""
    if _lends(card, stat):
        return getattr(card, f"{stat.value}_modifier")
    return getattr(card, stat.value, None)


def stat_total(
    game: GameState,
    card: L5RCard,
    stat: Stat,
    base: int,
    granters: Sequence[Granter],
) -> tuple[int, int | None, int | None]:
    """``base`` plus every active modifier on ``card``'s ``stat``, with the limits that apply to
    the total. :func:`effective_stat` is this from the printed value, within the limits. A caller
    comes here when something else supplies the base, as a gold handler's yield does.

    The sources are those :func:`active_modifiers` names, summed as plain numbers. A
    :class:`~.StatChangeNegation` reaching ``card`` needs each change by name, so the sum is then
    taken from :func:`active_modifiers`.

    Parameters
    ----------
    game : GameState
        The live game the modifiers are read from.
    card : L5RCard
        The card being read.
    stat : Stat
        Which stat to total.
    base : int
        What the stat starts from.
    granters : sequence of Granter
        The board's :func:`~.stat_granters`.

    Returns
    -------
    total : int
        The stat before any limit applies.
    minimum : int or None
        The stat's basic minimum, or the highest minimum a recorded :class:`~.Minimum` or a card's
        text gives. The basic minimum is zero, and None for the Force and Chi an attachment other
        than a Follower prints, which are modifiers with a sign and may be negative (CR, Minimums
        and Maximums).
    maximum : int or None
        The lowest maximum a card's text or the rulebook gives, or None where nothing caps the
        stat. A minimum above the maximum cancels both, which leaves the basic minimum and no
        maximum.
    """
    total = base
    card_id = card.id
    basic_minimum = None if _lends(card, stat) else 0
    minimum = basic_minimum
    # The rulebook's one maximum (CR, Honorable and Dishonorable).
    maximum = 0 if stat is Stat.PERSONAL_HONOR and card.dishonorable else None
    stat_name = stat.value
    counters = card.counters
    if counters:
        for key, count in counters.items():
            if count:
                total += getattr(counter_from_key(key), stat_name, 0) * count
    # The unit relation is asked of every card, whatever its type: a card's text can have another
    # type lead a unit, as a Fortification that Followers attach to does.
    cards_by_id = game.table.cards_by_id
    for member, leader_id in game.table.units.items():
        if leader_id == card_id:
            total += _lent(game, cards_by_id[member], stat, granters)
    if stat is Stat.WEAPON_LIMIT and keywords.KENSAI in effective_keywords(game, card):
        total += 1
    if stat in _SENSEI_GRANTED_STATS and isinstance(card.printed, StrongholdPrint):
        for sensei in _senseis_of(game, card.owner):
            total += getattr(sensei, stat_name)
    for granting, grant, limit in granters:
        if grant is not None:
            for amount in grant(game, granting, card, stat):
                total += amount
        if limit is not None:
            least, most = limit(game, granting, card, stat)
            if least is not None and (minimum is None or least > minimum):
                minimum = least
            if most is not None and (maximum is None or most < maximum):
                maximum = most
    in_play: set[str] | None = None
    negated = False
    for held in game.ongoing:
        if isinstance(held, _TARGETED_RECORDS):
            if held.stat is not stat or held.target_id != card_id:
                continue
        elif isinstance(held, ConditionalModifier):
            if held.stat is not stat:
                continue
        elif isinstance(held, StatChangeNegation):
            if held.stat is not stat or card_id not in held.subjects:
                continue
        else:
            continue
        if held.duration is Duration.WHILE_SOURCE_IN_PLAY:
            if in_play is None:
                in_play = {standing.id for standing in game.table.battlefield.cards}
            if held.source_id not in in_play:
                continue
        if isinstance(held, Modifier):
            total += held.amount
        elif isinstance(held, Minimum):
            if minimum is None or held.value > minimum:
                minimum = held.value
        elif isinstance(held, ConditionalModifier):
            if condition_holds(game, card, held.condition):
                total += held.amount
        else:
            negated = True
    if negated:
        modifiers = active_modifiers(game, card, stat, granters=granters)
        total = base + sum(modifier.amount for modifier in modifiers)
    if minimum is not None and maximum is not None and minimum > maximum:
        return total, basic_minimum, None
    return total, minimum, maximum


def _province_strength_total(
    game: GameState, province: ZoneKey, base: int, granters: Sequence[ProvinceGranter]
) -> tuple[int, int, int | None]:
    """:func:`stat_total` for ``province``'s strength: ``base`` with the counters on the slot, what
    the text of the cards in play gives it and the recorded modifiers on it, and the limits that
    apply."""
    total = base
    minimum = 0
    maximum = None
    counters = game.table.province_counters.get(province)
    if counters:
        for key, count in counters.items():
            if count:
                total += getattr(counter_from_key(key), Stat.PROVINCE_STRENGTH.value, 0) * count
    for granting, grant, limit in granters:
        if grant is not None:
            for amount in grant(game, granting, province):
                total += amount
        if limit is not None:
            least, most = limit(game, granting, province)
            if least is not None and least > minimum:
                minimum = least
            if most is not None and (maximum is None or most < maximum):
                maximum = most
    in_play: set[str] | None = None
    for held in game.ongoing:
        if not isinstance(held, _TARGETED_RECORDS) or held.target_id != province:
            continue
        if held.duration is Duration.WHILE_SOURCE_IN_PLAY:
            if in_play is None:
                in_play = {standing.id for standing in game.table.battlefield.cards}
            if held.source_id not in in_play:
                continue
        if isinstance(held, Modifier):
            total += held.amount
        elif held.value > minimum:
            minimum = held.value
    if maximum is not None and minimum > maximum:
        return total, 0, None
    return total, minimum, maximum


def _read(
    game: GameState,
    holder: L5RCard | ZoneKey,
    stat: Stat,
    granters: Sequence[Granter] | None,
    to_provinces: Sequence[ProvinceGranter] | None,
) -> tuple[int, int | None, int | None] | None:
    """The total and limits of ``holder``'s ``stat`` from what it starts at, or None where it has no
    such stat. A card starts from its printed value. A Province has one stat, its strength, and
    starts from the strength its owner's Stronghold has right now (CR, Province Strength), or from
    zero where that seat has no Stronghold in play."""
    if isinstance(holder, L5RCard):
        base = printed_stat(holder, stat)
        if base is None:
            return None
        granters = stat_granters(game) if granters is None else granters
        return stat_total(game, holder, stat, base, granters)
    if stat is not Stat.PROVINCE_STRENGTH:
        return None
    stronghold = seat_stronghold(game, holder.owner)
    base = 0 if stronghold is None else effective_stat(game, stronghold, stat, granters=granters)
    to_provinces = province_granters(game) if to_provinces is None else to_provinces
    return _province_strength_total(game, holder, base, to_provinces)


def within_limits(total: int, minimum: int | None, maximum: int | None) -> int:
    """``total`` floored at ``minimum`` and capped at ``maximum``, where there is one, as
    :func:`stat_total` returns them."""
    if minimum is not None and total < minimum:
        return minimum
    if maximum is not None and total > maximum:
        return maximum
    return total


def unbounded_stat(
    game: GameState,
    holder: L5RCard | ZoneKey,
    stat: Stat,
    *,
    granters: Sequence[Granter] | None = None,
) -> int:
    """``holder``'s ``stat`` as its base value plus every active modifier, before any minimum or
    maximum applies. Setting a stat measures from this (CR, Setting Stats to Values). An absent or
    dash stat reads zero.

    Parameters
    ----------
    granters : sequence of Granter, optional
        The board's :func:`~.stat_granters`, for a caller reading many cards against one board.
        Default None, read off the board here.
    """
    read = _read(game, holder, stat, granters, None)
    return 0 if read is None else read[0]


def effective_stat(
    game: GameState,
    holder: L5RCard | ZoneKey,
    stat: Stat,
    *,
    granters: Sequence[Granter] | None = None,
    province_granters: Sequence[ProvinceGranter] | None = None,
) -> int:
    """``holder``'s ``stat`` right now: its base value plus every active modifier on it, floored at
    zero or at whatever higher minimum a card has given it, and capped at whatever maximum applies.

    The order is the CR's (Calculating Stats): modifiers sum first and the minimum and maximum apply
    to the total, so a 2F card penalized -3F and then given +2F reads 1 rather than 2. A minimum
    above the maximum cancels both, leaving only the basic floor of zero (CR, Minimums and
    Maximums). The Force and Chi an attachment other than a Follower prints are modifiers with a
    sign, which have no floor and may read negative. A stat absent from the card type, and one
    printed as a dash, both read zero and take no modifiers at all (CR, Absent Stats).

    Parameters
    ----------
    game : GameState
        The live game the modifiers are read from.
    holder : L5RCard or ZoneKey
        The card being read, or the Province. A card's base is the value it prints. A Province has
        one stat, its strength, and its base is the strength its owner's Stronghold has right now.
    stat : Stat
        Which stat to total.
    granters : sequence of Granter, optional
        The board's :func:`~.stat_granters`, for a caller reading many cards against one board.
        Default None, read off the board here.
    province_granters : sequence of ProvinceGranter, optional
        The board's :func:`~.province_granters`, which only a Province's read asks, for a caller
        reading many Provinces against one board. Default None, read off the board here.

    Returns
    -------
    value : int
        The modified stat.
    """
    read = _read(game, holder, stat, granters, province_granters)
    return 0 if read is None else within_limits(*read)
