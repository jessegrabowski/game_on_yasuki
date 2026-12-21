from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Protocol

from yasuki_core.engine.registrar import RulesetNames, reads
from yasuki_core.engine.rules.duel.focusing import (
    IMPERIAL_FOCUSING,
    TWENTY_FESTIVALS_FOCUSING,
    FocusProcedure,
)
from yasuki_core.engine.rules.vocabulary.modifiers import Stat
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment, Segment
from yasuki_core.formats import Format
from yasuki_core.game_pieces.constants import (
    CYCLE_PROXY_ID,
    IMPERIAL_LOBBY_PROXY_ID,
    INHERITANCE_PROXY_ID,
    LEGACY_PROXY_ID,
    ONYX_FAVOR_PROXY_ID,
    ONYX_LOBBY_PROXY_ID,
    PRE_GOLD_FAVOR_PROXY_ID,
)


def normalize_clan(name: str) -> str:
    """The comparison key for a clan name: lowercased, with a trailing ``" Clan"`` dropped and
    surrounding whitespace stripped, so ``"Crab Clan"``, ``"Crab"``, and ``"crab"`` all compare
    equal."""
    return name.strip().lower().removesuffix(" clan")


class RingEntry(Enum):
    """How a Ring whose text reads "Play after X" enters play.

    IMMEDIATE
        Offered the moment X resolves, and again each time X happens again, as the Twenty
        Festivals CR reads the Ring rule: the entry may not be delayed and the condition may be
        fulfilled more than once.
    AS_ACTION
        A placeholder for an arc that reads the trait as an action the player takes. Nothing is
        implemented behind it, and a registration read under it raises.
    """

    IMMEDIATE = "immediate"
    AS_ACTION = "as_action"


@dataclass(frozen=True, slots=True)
class Ruleset:
    """The arc-specific rules constants the engine reads. Bundling them behind one object lets a
    later arc's ruleset be swapped in wholesale rather than editing scattered literals.

    Attributes
    ----------
    name : str
        The name an ability carries in its ``ruleset`` field to be read under this ruleset alone.
    card_format : :class:`~yasuki_core.formats.Format`
        The legality format whose state of each card a game under this ruleset plays. The format's
        arc is one of ``arcs``.
    arcs : tuple of str
        The arcs this ruleset governs, as ``set_info.yaml`` names them. An ability registered under
        this ruleset alone is implemented in the card's first printing among these arcs' sets.
        Default empty.
    clan_alignments : frozenset of str
        The legal Clan Alignments, as canonical :func:`~.normalize_clan` slugs. A card's clan counts
        toward alignment only if it resolves into this set. Every other clan name is unaligned.
    clan_aliases : dict mapping str to str
        Alternate clan slugs that resolve to a canonical member of ``clan_alignments`` (e.g. Naga
        is the same alignment as Akasha in this arc). Applied before the membership test. Default
        empty.
    off_clan_surcharge : int
        Extra Gold a Recruit costs when the card has a Clan Alignment the recruiting seat does not
        share. Default 2.
    honor_victory_at : int
        The Family Honor a seat must start its turn on to win an Honor Victory. Default 40.
    dishonor_loss_at : int
        The Family Honor at or below which a seat loses at the end of its turn. Default -20.
    attack_segments : tuple of Segment
        The Attack Phase's segments in the order this arc walks them. The enum's own order is not
        the authority, because an arc may walk a subset or interleave a segment another arc has no
        equivalent of.
    segment_names : dict mapping Segment to str
        What this arc's rulebook calls each of ``attack_segments``, shown to the player.
    cavalry_assign_to_empty_battlefields : bool
        Whether a Cavalry unit may assign to an empty battlefield in the Cavalry Maneuvers Segment.
        Three Dynasties refuses it unless the Defender assigned no Personalities (CR XI.3.2.1.2).
        Read only by an arc that walks the segment. Default True, the rule of every earlier arc
        that had one.
    battle_segments : tuple of BattleSegment
        One battle's segments in the order this arc's Battle Sequence walks them, nested inside the
        Fight Battles segment.
    battle_segment_names : dict mapping BattleSegment to str
        What this arc's rulebook calls each of ``battle_segments``, shown to the player.
    abilities_once_per_turn : bool
        Whether an ability on a card in play, and a player ability, may be used only once per turn
        unless it prints Repeatable (CR, Using Abilities 0.3). Earlier arcs let every ability
        repeat. Default True, the CR's.
    ring_entry : RingEntry
        How a Ring's "Play after X" trait puts it into play. Default immediate, the CR's.
    focus_procedure : FocusProcedure
        How this arc's duels are focused: what may be focused, how many times, and what focusing one
        card does. Default the Twenty Festivals CR's.
    duel_stat_default : Stat
        The stat a duel compares where nothing overrides it. Default Chi, the CR's.
    deals_bamboo_harvesters : bool
        Whether every deck is dealt a Bamboo Harvesters outside its decks, listed or not, kept by
        the player with Courtesy alone (CR XV.4 Three Dynasties). Default False.
    rulebook_proxies : tuple of str
        The ids of the proxy cards dealt to each seat's rulebook zone as a game begins, one per
        rulebook ability family the arc grants, whose abilities are activated from there. Empty for
        an arc that grants none through a proxy. Default empty.
    """

    name: str
    card_format: Format
    clan_alignments: frozenset[str]
    arcs: tuple[str, ...] = ()
    clan_aliases: dict[str, str] = field(default_factory=dict)
    off_clan_surcharge: int = 2
    honor_victory_at: int = 40
    dishonor_loss_at: int = -20
    attack_segments: tuple[Segment, ...] = ()
    segment_names: dict[Segment, str] = field(default_factory=dict)
    cavalry_assign_to_empty_battlefields: bool = True
    battle_segments: tuple[BattleSegment, ...] = ()
    battle_segment_names: dict[BattleSegment, str] = field(default_factory=dict)
    abilities_once_per_turn: bool = True
    ring_entry: RingEntry = RingEntry.IMMEDIATE
    focus_procedure: FocusProcedure = TWENTY_FESTIVALS_FOCUSING
    duel_stat_default: Stat = Stat.CHI
    deals_bamboo_harvesters: bool = False
    rulebook_proxies: tuple[str, ...] = ()

    def segment_name(self, segment: Segment) -> str:
        """What this arc calls ``segment``.

        Raises
        ------
        KeyError
            If this arc does not walk ``segment``, which is a segment the engine reached under a
            ruleset that has no name for it: a wiring error rather than something to paper over.
        """
        return self.segment_names[segment]

    def battle_segment_name(self, segment: BattleSegment) -> str:
        """What this arc calls ``segment`` of a battle.

        Raises
        ------
        KeyError
            If this arc does not walk ``segment``, which is a segment the engine reached under a
            ruleset that has no name for it: a wiring error rather than something to paper over.
        """
        return self.battle_segment_names[segment]

    def alignment(self, clan_name: str) -> str | None:
        """The canonical Clan Alignment slug ``clan_name`` denotes, or None when it is not a legal
        alignment in this ruleset. Resolves aliases (Naga -> Akasha) before the membership test, so
        equal alignments always share one slug."""
        slug = normalize_clan(clan_name)
        slug = self.clan_aliases.get(slug, slug)
        return slug if slug in self.clan_alignments else None


# The clans the engine names, as canonical :func:`~.normalize_clan` slugs. A clan is card text
# like a keyword is, so it is spelled once here rather than at each call site. It is here rather
# than beside the keywords because which of these count as Clan Alignments is arc config, and a
# ruleset below builds its set from these names so the two cannot drift.
AKASHA = "akasha"
CRAB = "crab"
CRANE = "crane"
DRAGON = "dragon"
LION = "lion"
MANTIS = "mantis"
MINOR_CLAN_ALLIANCE = "minor clan alliance"
# Naga is a clan a card can carry but not an alignment of its own: it resolves to Akasha below.
NAGA = "naga"
PHOENIX = "phoenix"
SCORPION = "scorpion"
SPIDER = "spider"
UNICORN = "unicorn"

# The Attack Phase Sequence the Twenty Festivals CR lists, with its own headings. Fight Battles is
# the CR's name for the third and the CR does not call that one a Segment, so neither does this.
#
# Other arcs walk a different sequence, and the engine opens each segment from the game's own
# tuple. A segment one arc adds, such as Cavalry Maneuvers between Maneuvers and the battles, is a
# member on :class:`~yasuki_core.engine.rules.vocabulary.segments.Segment`, the procedure that
# opens it in ``battle.resolution``, a place in that arc's ``attack_segments``, and a name in its
# ``segment_names``. Nothing reads the enum's declaration order, so an arc that does not list the
# segment never enters it.
_ONYX_SEGMENTS = (Segment.DECLARATION, Segment.MANEUVERS, Segment.FIGHT)

# The Battle Sequence this arc walks inside Fight Battles, named apart from the enum's order for
# the same reason the Attack Phase's sequence is.
_ONYX_BATTLE_SEGMENTS = (
    BattleSegment.ENGAGE,
    BattleSegment.COMBAT,
    BattleSegment.RESOLUTION,
    BattleSegment.AFTER_RESOLUTION,
)

# Onyx Edition / Shattered Empire: the ten legal Clan Alignments the rulebook enumerates. Naga is
# the same alignment as Akasha and resolves to it. Every other clan name a card carries -- minor
# clans, Ninja, Shadowlands, Toturi's Army, "Unaligned", "Imperial" -- is not an alignment here.
ONYX = Ruleset(
    name="onyx",
    card_format=Format.ONYX,
    arcs=("Onyx Edition",),
    clan_alignments=frozenset(
        {AKASHA, CRAB, CRANE, DRAGON, LION, MANTIS, PHOENIX, SCORPION, SPIDER, UNICORN}
    ),
    clan_aliases={NAGA: AKASHA},
    attack_segments=_ONYX_SEGMENTS,
    segment_names={
        Segment.DECLARATION: "Declaration Segment",
        Segment.MANEUVERS: "Maneuvers Segment",
        Segment.FIGHT: "Fight Battles",
    },
    rulebook_proxies=(
        CYCLE_PROXY_ID,
        LEGACY_PROXY_ID,
        INHERITANCE_PROXY_ID,
        ONYX_FAVOR_PROXY_ID,
        ONYX_LOBBY_PROXY_ID,
    ),
    battle_segments=_ONYX_BATTLE_SEGMENTS,
    battle_segment_names={
        BattleSegment.ENGAGE: "Engage Segment",
        BattleSegment.COMBAT: "Combat Segment",
        BattleSegment.RESOLUTION: "Resolution Segment",
        BattleSegment.AFTER_RESOLUTION: "After Resolution",
    },
)

# Shattered Empire follows Onyx Edition. The engine models none of the rules differences between
# them yet, so it starts as a copy of Onyx. The two differ only in printings: a card whose text
# Shattered Empire rewrote registers its Onyx text under ``ONYX``'s name.
SHATTERED_EMPIRE = replace(
    ONYX, name="shattered_empire", card_format=Format.SHATTERED_EMPIRE, arcs=("Shattered Empire",)
)

# Three Dynasties follows Shattered Empire and differs where its Rules Datasheet says. It has eight
# legal Clan Alignments and no Inheritance Rule, "as there are no more double-sided Strongholds".
# Its Attack Phase assigns in two segments, Infantry Maneuvers then Cavalry Maneuvers (CR XI.3.2.1).
# A rulebook ability it words its own way is a registration scoped to it, as its Legacy is. A
# datasheet difference modeled in neither place plays Shattered Empire's rule.
THREE_DYNASTIES = replace(
    SHATTERED_EMPIRE,
    name="three_dynasties",
    card_format=Format.THREE_DYNASTIES,
    arcs=("Three Dynasties",),
    clan_alignments=frozenset(
        {MINOR_CLAN_ALLIANCE, CRAB, CRANE, DRAGON, LION, PHOENIX, SCORPION, UNICORN}
    ),
    clan_aliases={},
    attack_segments=(
        Segment.DECLARATION,
        Segment.MANEUVERS,
        Segment.CAVALRY_MANEUVERS,
        Segment.FIGHT,
    ),
    segment_names={
        Segment.DECLARATION: "Declaration Segment",
        Segment.MANEUVERS: "Infantry Maneuvers Segment",
        Segment.CAVALRY_MANEUVERS: "Cavalry Maneuvers Segment",
        Segment.FIGHT: "Fight Battles",
    },
    cavalry_assign_to_empty_battlefields=False,
    deals_bamboo_harvesters=True,
    rulebook_proxies=(
        CYCLE_PROXY_ID,
        LEGACY_PROXY_ID,
        ONYX_FAVOR_PROXY_ID,
        ONYX_LOBBY_PROXY_ID,
    ),
)


class Scoped(Protocol):
    """A registration that may name the rulesets it is in force under."""

    @property
    def ruleset(self) -> RulesetNames: ...


def in_force(registered: Scoped, *, ruleset_name: str) -> bool:
    """Whether ``registered`` is read under one ruleset.

    Parameters
    ----------
    registered : :class:`~yasuki_core.ruleset.Scoped`
        An ability, Interrupt or trigger registration carrying its ``ruleset`` names or None.
    ruleset_name : str
        The name of the ruleset asked about.
    """
    return reads(registered.ruleset, ruleset_name=ruleset_name)


# The Jade Edition rulebook divides the Attack Phase into five Segments: Declaration, Infantry
# Maneuvers, Cavalry Maneuvers, Battle Actions and Resolution, the last two resolved for each battle
# (4. Attack Phase). The Maneuvers Segment stands for Infantry Maneuvers.
_IMPERIAL_SEGMENTS = (
    Segment.DECLARATION,
    Segment.MANEUVERS,
    Segment.CAVALRY_MANEUVERS,
    Segment.FIGHT,
)

# The pre-Gold rulebook, which granted four uses of the Favor rather than two and asked nothing
# alongside it for the draw. Gold Edition then removed them all, leaving every use to come from a
# card. The Onyx/ShE datasheet grants two again. Each arc's Favor proxy carries its abilities.
IMPERIAL = Ruleset(
    name="imperial",
    card_format=Format.JADE,
    arcs=("Clan Wars", 'Hidden Emperor - "Jade"'),
    clan_alignments=SHATTERED_EMPIRE.clan_alignments,
    attack_segments=_IMPERIAL_SEGMENTS,
    abilities_once_per_turn=False,
    focus_procedure=IMPERIAL_FOCUSING,
    rulebook_proxies=(PRE_GOLD_FAVOR_PROXY_ID, IMPERIAL_LOBBY_PROXY_ID),
)


def named(name: str) -> Ruleset:
    """The ruleset called ``name``.

    Raises
    ------
    KeyError
        If no ruleset carries the name.
    """
    return _BY_NAME[name]


RULESETS = (ONYX, SHATTERED_EMPIRE, THREE_DYNASTIES, IMPERIAL)

_BY_NAME = {each.name: each for each in RULESETS}
