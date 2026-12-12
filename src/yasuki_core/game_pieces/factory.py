import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from yasuki_core.card_art import classify
from yasuki_core.engine.players import PlayerId
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import (
    ActionPrint,
    AncestorPrint,
    AttachmentPrint,
    CardPrint,
    CelestialPrint,
    DynastyPrint,
    EventPrint,
    FatePrint,
    HoldingPrint,
    PersonalityPrint,
    RegionPrint,
    RingPrint,
    RulebookPrint,
    SenseiPrint,
    StrongholdPrint,
    WindPrint,
)
from yasuki_core.game_pieces.constants import RULEBOOK_PROXY_IDS, AttachmentType, Element, Side
from yasuki_core.card_identity import NameIndex, name_index, resolve_name

# The print each database card type resolves to, per deck section. A section the record's type is
# unknown in falls back to that section's base print.
_DYNASTY_BY_TYPE: dict[str, type[CardPrint]] = {
    "Personality": PersonalityPrint,
    "Holding": HoldingPrint,
    "Event": EventPrint,
    "Region": RegionPrint,
    "Celestial": CelestialPrint,
}
_FATE_BY_TYPE: dict[str, type[CardPrint]] = {
    "Strategy": ActionPrint,
    "Ring": RingPrint,
    "Ancestor": AncestorPrint,
    "Item": AttachmentPrint,
    "Follower": AttachmentPrint,
    "Spell": AttachmentPrint,
}
_PREGAME_BY_TYPE: dict[str, tuple[type[CardPrint], Side]] = {
    "Stronghold": (StrongholdPrint, Side.STRONGHOLD),
    "Sensei": (SenseiPrint, Side.FATE),
    "Wind": (WindPrint, Side.FATE),
    "Holding": (HoldingPrint, Side.DYNASTY),
}


@dataclass(slots=True)
class ResolvedDeck:
    """
    A decklist resolved to live card instances for one seat, plus the names that did not resolve.
    """

    pre_game: list[L5RCard] = field(default_factory=list)
    dynasty: list[L5RCard] = field(default_factory=list)
    fate: list[L5RCard] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)


def resolve_decklist(
    parsed: dict,
    records: list[dict],
    owner: PlayerId,
    creates_map: dict[str, list[str]] | None = None,
    backs: list[dict] | None = None,
) -> ResolvedDeck:
    """Resolve a parsed decklist into typed card instances owned by ``owner``.

    Each entry's section (not the record's deck field) decides the card family, so a player's manual
    placement is honored, and the record's first type refines the print. One instance is built per
    physical copy, with a card id unique across both seats. The copies of one entry share its
    print.

    Parameters
    ----------
    parsed : dict
        A decklist parsed by ``parse_deck_yaml``. The section lists ``pre_game``, ``dynasty``, and
        ``fate``, each of ``{name, count, set_name, art}`` entries.
    records : list of dict
        Card records as returned by ``database.get_cards_by_names``, each with a ``prints`` list.
    owner : PlayerId
        The seat the resolved cards belong to.
    creates_map : dict mapping str to list of str, optional
        Each card id to the token card ids it creates, as returned by
        ``database.get_creates_for_cards``. Stamped onto the built card's ``creates``. Default none.
    backs : list of dict, optional
        Back-face records as returned by ``database.get_back_faces``, looked up by id for a
        double-faced entry's other face and never by name, since a back shares its front's title
        and is not a card a decklist may name. Default none, which leaves every back synthesized
        from its front's back art.

    Returns
    -------
    resolved : ResolvedDeck
        The per-section card instances plus any entry names absent from ``records``.
    """
    index = name_index(records)
    by_id = {record["card_id"]: record for record in (*records, *(backs or ()))}
    resolved = ResolvedDeck()
    sections = {"pre_game": resolved.pre_game, "dynasty": resolved.dynasty, "fate": resolved.fate}
    next_id = 0
    for section, target in sections.items():
        for entry in parsed.get(section, []):
            record = resolve_name(index, entry["name"], entry.get("set_name"))
            if record is None:
                resolved.unresolved.append(entry["name"])
                continue
            printed, back_printed = _entry_prints(
                record,
                entry.get("set_name"),
                section,
                by_id,
                art=entry.get("art"),
                name_index=index,
                creates=tuple(creates_map.get(record["card_id"], ())) if creates_map else (),
            )
            for _ in range(entry["count"]):
                target.append(
                    _mint(
                        printed,
                        back_printed,
                        owner=owner,
                        card_id=f"{owner.name}-{next_id}",
                    )
                )
                next_id += 1
    return resolved


def _section_for_type(card_type: str | None) -> str:
    """The deck family a token of ``card_type`` belongs to, which picks its print. A token carries
    no deck section of its own, so it is inferred from its type."""
    return "dynasty" if card_type in _DYNASTY_BY_TYPE else "fate"


def side_of_record(record: dict) -> Side:
    """The side a database record's card is played from, decided by its first type."""
    card_type = (record.get("types") or [None])[0]
    return Side.DYNASTY if _section_for_type(card_type) == "dynasty" else Side.FATE


def build_print(record: dict, *, creates: tuple[str, ...] = ()) -> CardPrint:
    """The print a database record describes, wearing the record's own art.

    The record has the ``get_card_by_id`` shape (the image as an ``image_path`` column, not a
    ``prints`` list), as ``database.get_card_by_id``, ``search_cards`` and
    ``get_creates_for_cards`` return it. A token is stamped from one, and so is a card a debug
    client puts on the table.

    Parameters
    ----------
    record : dict
        The card's full database record.
    creates : tuple of str, optional
        The token card ids the card can create. Default none.
    """
    card_type = (record.get("types") or [None])[0]
    return _build_print(
        record,
        {"image_path": record.get("image_path")},
        _section_for_type(card_type),
        creates=creates,
    )


def build_token_templates(token_records: dict[str, dict]) -> dict[str, CardPrint]:
    """Build a token print from each record, keyed by token card id.

    Used once at deck load to populate ``TableState.creatable_tokens`` from
    ``database.get_creates_for_cards``.

    Parameters
    ----------
    token_records : dict mapping str to dict
        Each token card id to its full card record.

    Returns
    -------
    templates : dict mapping str to CardPrint
        Each token card id to the print a spawn stamps it from.
    """
    return {token_id: build_print(record) for token_id, record in token_records.items()}


def _classify(section: str, card_type: str | None) -> tuple[type[CardPrint], Side]:
    """The print class a record of ``card_type`` filed under ``section`` describes, and its side."""
    if section == "dynasty":
        return _DYNASTY_BY_TYPE.get(card_type, DynastyPrint), Side.DYNASTY
    if section == "fate":
        return _FATE_BY_TYPE.get(card_type, FatePrint), Side.FATE
    return _PREGAME_BY_TYPE.get(card_type, (CardPrint, Side.STRONGHOLD))


def _select_print(record: dict, set_name: str | None) -> dict | None:
    prints = record.get("prints") or []
    if set_name:
        for print_info in prints:
            if print_info.get("set_name") == set_name:
                return print_info
    return prints[0] if prints else None


def _art_swap(
    record: dict, front_print: dict, art: dict, name_index: NameIndex[dict]
) -> dict | None:
    """The client-side art-swap payload for a card whose deck entry borrows another printing's art.

    Carries the donor print's image and both frames' (era, layout) plus the recipient's keywords.
    Everything the browser canvas needs to recomposite the borrowed art onto the recipient frame.
    Returns None when the donor card or a usable donor print is absent, leaving the recipient's own
    art to stand."""
    donor_record = resolve_name(name_index, art["name"], art.get("set_name"))
    if donor_record is None:
        return None
    donor_print = _select_print(donor_record, art.get("set_name"))
    if not (donor_print and donor_print.get("image_path")):
        return None
    era, layout = classify(record, front_print.get("set_name"))
    donor_era, donor_layout = classify(donor_record, donor_print.get("set_name"))
    return {
        "donor_img": donor_print["image_path"],
        "donor_era": donor_era,
        "donor_layout": donor_layout,
        "era": era,
        "layout": layout,
        "keywords": list(record.get("keywords") or ()),
    }


def _entry_prints(
    record: dict,
    set_name: str | None,
    section: str,
    by_id: dict[str, dict],
    *,
    art: dict | None = None,
    name_index: NameIndex[dict] | None = None,
    creates: tuple[str, ...] = (),
) -> tuple[CardPrint, CardPrint | None]:
    """The print a deck entry's cards present, and the print of their back face if they have one.

    Built once per entry, so every copy the entry produces shares them.

    Parameters
    ----------
    record : dict
        A card record as ``database.get_cards_by_names`` returns it.
    set_name : str, optional
        The printing the entry asked for, whose art the print wears. Default none, which takes the
        record's first printing.
    section : str
        The decklist section the entry was filed under, which decides the card's side.
    by_id : dict mapping str to dict
        Every resolved record by card id, for looking up a double-faced card's back.
    art : dict, optional
        The entry's borrowed-art request, as ``{name, set_name}``. Default none.
    name_index : :class:`~yasuki_core.card_identity.NameIndex`, optional
        The index decklist names resolve through, for the art donor. Default none.
    creates : tuple of str, optional
        Token ids this card can create in play. Default empty.

    Returns
    -------
    printed : CardPrint
        The front print.
    back_printed : CardPrint or None
        The back face's print: the back record's own when the deck query returned it, else one
        derived from the front carrying the back art the front's printing records. None when the
        card has no other face.
    """
    back_card_id = record.get("back_card_id")
    front_print = _select_print(record, set_name)
    printed = _build_print(record, front_print, section, back_card_id=back_card_id, creates=creates)
    back_printed = None
    if back_card_id and back_card_id in by_id:
        back_record = by_id[back_card_id]
        back_printed = _build_print(back_record, _select_print(back_record, set_name), section)
    elif back_card_id and front_print and front_print.get("back_image_path"):
        # The back-face row is excluded from deck queries (is_back), so there is usually no back
        # record to build from. The front's printing still records the back art, which is the only
        # field the manual table needs to draw the flipped side.
        back_printed = replace(
            printed, image_front=Path(front_print["back_image_path"]), back_card_id=None
        )
    # After the back is derived, so borrowed art dresses the front alone.
    if art and front_print and name_index is not None:
        art_swap = _art_swap(record, front_print, art, name_index)
        if art_swap is not None:
            printed = replace(printed, art_swap=art_swap)
    return printed, back_printed


def _mint(
    printed: CardPrint,
    back_printed: CardPrint | None,
    *,
    owner: PlayerId | None,
    card_id: str,
) -> L5RCard:
    """One copy of the card ``printed`` describes, carrying its other face when it has one."""
    return L5RCard(id=card_id, printed=printed, owner=owner, back_printed=back_printed)


def _build_print(
    record: dict,
    print_info: dict | None,
    section: str,
    *,
    back_card_id: str | None = None,
    creates: tuple[str, ...] = (),
) -> CardPrint:
    """The printed card a database record describes, as the deck entry resolved it.

    Parameters
    ----------
    record : dict
        A card record as ``database.get_cards_by_names`` returns it.
    print_info : dict, optional
        The printing chosen for this entry, whose art the print wears. Default None, which leaves
        the print with no front image.
    section : str
        The decklist section the entry was filed under, which decides the card's side.
    back_card_id : str, optional
        The other face's printed id, for a double-faced card. Default None.
    creates : tuple of str, optional
        Token ids this card can create in play. Default empty.
    """
    card_type = (record.get("types") or [None])[0]
    if record.get("card_id") in RULEBOOK_PROXY_IDS:
        print_cls, side = RulebookPrint, Side.FATE
    else:
        print_cls, side = _classify(section, card_type)
    # image_front is the database-relative print path; the web client resolves it against the image
    # base URL. A print subclass' default art is for the desktop/PDF renderers, not the wire.
    image_path = print_info.get("image_path") if print_info else None
    clans = record.get("clans") or []
    return print_cls(
        name=record.get("extended_title") or record["name"],
        side=side,
        printed_id=record["card_id"],
        title=record["name"],
        clan=clans[0] if clans else None,
        clans=tuple(clans),
        keywords=tuple(record.get("keywords") or ()),
        card_type=card_type,
        creates=creates,
        grants=tuple(record.get("grants") or ()),
        text=record.get("text") or "",
        is_unique=bool(record.get("is_unique")),
        image_front=Path(image_path) if image_path else None,
        back_card_id=back_card_id,
        **_stat_fields(print_cls, card_type, record),
    )


def _printed_stat(record: dict, stat: str) -> int:
    """The number printed for ``stat``, taken from its integer column or from the ``<col>_raw`` text
    the install pipeline keeps when the printed value would not fit one.

    A card type that prints the stat at all but leaves it empty reads zero (CR, Absent Stats). A
    trailing ``*`` marks a value the card computes (``"2*"``, ``"+1*"``). The number before it is
    taken and the variability is not modeled, so such a card reads its printed floor.
    """
    column = record.get(stat)
    if column is not None:
        return column
    raw = (record.get("extra") or {}).get(f"{stat}_raw")
    if not raw:
        return 0
    match = re.match(r"[+-]?\d+", raw)
    return int(match.group()) if match else 0


def _attachment_stats(attachment_type: AttachmentType, record: dict) -> dict[str, int]:
    """Split an attachment's printed Force and Chi between the stats it brings to the unit and the
    modifiers it hands the Personality it joins.

    A Follower's Force is its own. It stands in the unit and totals into the army (CR, Unit and Army
    Force). Its Chi modifies the Personality, a Follower having no Chi of its own. An Item or
    Spell prints both numbers as modifiers to the Personality, and the stat calculation reads those
    modifiers as its own Force and Chi.
    """
    force = _printed_stat(record, "force")
    chi = _printed_stat(record, "chi")
    if attachment_type is AttachmentType.FOLLOWER:
        return {"force": force, "chi": 0, "force_modifier": 0, "chi_modifier": chi}
    return {"force": 0, "chi": 0, "force_modifier": force, "chi_modifier": chi}


_ELEMENT_KEYWORDS = {element.value: element for element in Element}


def _ring_element(record: dict) -> Element | None:
    """The element a Ring prints as a keyword, or None for a Ring naming none."""
    keywords = record.get("keywords") or ()
    return next((_ELEMENT_KEYWORDS[kw] for kw in keywords if kw in _ELEMENT_KEYWORDS), None)


def _stat_fields(print_cls: type[CardPrint], card_type: str | None, record: dict) -> dict:
    """
    The numeric and category stats a given print subclass holds, drawn from the database record.
    """
    if issubclass(print_cls, DynastyPrint):
        fields = {"gold_cost": record.get("gold_cost")}
        if print_cls is PersonalityPrint:
            # A dash Honor Requirement (absent, or the non-numeric "*") stays None; only a real
            # integer (possibly 0 or negative) is a threshold.
            hr = record.get("honor_requirement")
            fields.update(
                force=record.get("force") or 0,
                chi=record.get("chi") or 0,
                personal_honor=record.get("personal_honor") or 0,
                honor_requirement=hr if isinstance(hr, int) else None,
            )
        elif print_cls is HoldingPrint:
            fields["gold_production"] = record.get("gold_production") or 0
        return fields
    if issubclass(print_cls, FatePrint):
        fields = {"focus": record.get("focus"), "gold_cost": record.get("gold_cost")}
        if print_cls is AttachmentPrint:
            attachment_type = AttachmentType(card_type)
            fields["attachment_type"] = attachment_type
            fields.update(_attachment_stats(attachment_type, record))
        elif print_cls is RingPrint:
            element = _ring_element(record)
            if element is not None:
                fields["element"] = element
        return fields
    # A sensei's are deltas the stronghold receives rather than its own characteristics, but the
    # record columns and the stats read off them are the same three.
    if print_cls in (StrongholdPrint, SenseiPrint):
        return {
            "starting_honor": record.get("starting_honor") or 0,
            "gold_production": record.get("gold_production") or 0,
            "province_strength": record.get("province_strength") or 0,
        }
    return {}
