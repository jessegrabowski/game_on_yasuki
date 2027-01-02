from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from yasuki_core.engine import ops
from yasuki_core.engine.rules.battle.presence import place_unit
from yasuki_core.engine.players import PlayerId, Rulebook
from yasuki_core.engine.table import Location, controller_of, location_of, province_keys
from yasuki_core.engine.rules.units.membership import attachments_of
from yasuki_core.engine.rules.vocabulary.decisions import (
    AssignUnits,
    ChooseBattlefield,
    DecisionResponse,
    assignment,
    assignment_token,
)
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.rules.stats.card_values import effective_province_strength
from yasuki_core.engine.rules.effects import (
    Bow,
    Destroy,
    DestroyProvince,
    Discard,
    Effect,
    GainHonor,
    Rehonor,
    Simultaneously,
)
from yasuki_core.engine.rules.board.queries import terrains_at, units_at
from yasuki_core.engine.rules.units.composition import unit_force, unit_keywords
from yasuki_core.engine.rules import triggers
from yasuki_core.engine.rules.abilities.registry import may_attack
from yasuki_core.engine.rules.vocabulary.game_events import (
    Assigned,
    BattleEnded,
    BattleResolved,
    BattleSegmentStarted,
    Destroyed,
)
from yasuki_core.engine.rules.battle.records import (
    ArmyForces,
    AttackKind,
    AttackPhase,
    BattleOutcome,
    BattlefieldInfo,
)
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.turn.structure import (
    ActionRound,
    BATTLE_SEGMENT_TIMINGS,
    Moment,
    RoundKind,
    END_OF_BATTLE,
)
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment, Boundary, Segment
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import PersonalityPrint


def _declared_attack(game: GameState) -> AttackPhase:
    """The attack in progress. Raise ``ValueError`` outside one, since every caller here is a step
    of the Attack Phase and has nothing to do without it."""
    if game.attack is None:
        raise ValueError("no attack is declared")
    return game.attack


def defender_of(game: GameState, attacker: PlayerId) -> PlayerId:
    """The seat ``attacker`` attacks: the one other seat at the table.

    Raise ``ValueError`` at a table not holding exactly two seats: the Defender is a single seat in
    every rule written about a battle.
    """
    opponents = [seat for seat in game.table.seats if seat is not attacker]
    if len(opponents) != 1:
        raise ValueError(f"{attacker.name} has {len(opponents)} opponents, not one")
    return opponents[0]


def declare_attack(game: GameState, attacker: PlayerId | None = None) -> None:
    """Declare an attack, creating a battlefield at each Defender Province, in Province order.

    Parameters
    ----------
    game : GameState
        The game to declare in.
    attacker : PlayerId, optional
        The seat attacking. Defaults to the active player, which is who the Attack Phase's
        Declaration Segment offers the choice to. An attack a card creates names its own
        attacker, and need not be the seat whose turn it is.
    """
    attacker = game.active if attacker is None else attacker
    defender = defender_of(game, attacker)
    # Left to right, since the CR makes battlefields at adjacent Provinces adjacent to each other.
    provinces = province_keys(game.table, defender)
    game.attack = AttackPhase(
        attacker=attacker,
        defender=defender,
        battlefields=tuple(BattlefieldInfo(province=province) for province in provinces),
    )


def create_battle(
    game: GameState,
    attacker: PlayerId,
    attacking: tuple[str, ...],
    defending: tuple[str, ...],
    *,
    sealed: bool = False,
) -> list[Assigned]:
    """Create a battle at a new battlefield not associated with any Province, fought once the
    action creating it has resolved (CR, Battles; CR, Timing, Exception 3). Return the
    assignments made as the battlefield was created.

    The named units assign to their controllers' sides. Nothing here bars a bowed unit: what may
    be named is the creating card's targeting, and an effect that assigns is not the Maneuvers
    Segment. A named card no longer on the table is not assigned, and the battle is still
    created, as an action resolves as far as it can. Raise ``ValueError`` while an attack is in
    progress, since the table holds one attack at a time and no card creates a battle during
    another.

    Parameters
    ----------
    game : GameState
        The game to create the battle in.
    attacker : PlayerId
        The seat whose attack this is.
    attacking : tuple of str
        The Personalities assigned to the attacking side.
    defending : tuple of str
        The Personalities assigned to the defending side.
    sealed : bool, optional
        Whether no other unit may move to the battlefield, as "Other Personalities cannot move
        there" reads. Default False.

    Returns
    -------
    list of :class:`~yasuki_core.engine.rules.vocabulary.game_events.Assigned`
        One event per unit the creation assigned, for the creating effect to announce.
    """
    attack = _begin_created_attack(game, attacker, AttackKind.CREATED, Segment.FIGHT)
    assigned = []
    for card_id in (*attacking, *defending):
        card = game.table.cards_by_id.get(card_id)
        if card is not None and place_unit(game, card, Location.at_battlefield(0)):
            assigned.append(Assigned(card_id, 0, attacker))
    if sealed:
        attack.amend(0, sealed=True)
    return assigned


def create_raid_attack(game: GameState, attacker: PlayerId) -> None:
    """Create a Raid Attack: an additional Attack Phase whose one battlefield is not associated
    with any Province, opened at its Maneuvers Segment once the creating action has resolved (ShE
    datasheet, Raid Attacks and Raid Battles).

    Assignment and the fight run as a declared attack's do. Its battle is a Raid battle, whose
    resolution never destroys the defending army and pays no winner's Honor, and the attack
    ceases to exist when that battle ends. Raise ``ValueError`` while an attack is in progress,
    as :func:`create_battle` does.
    """
    _begin_created_attack(game, attacker, AttackKind.RAID, Segment.DECLARATION)


def _begin_created_attack(
    game: GameState, attacker: PlayerId, kind: AttackKind, segment: Segment
) -> AttackPhase:
    """Begin a card-created attack of ``kind`` with one battlefield at no Province, its opener at
    the bottom of the stack, beneath everything the creating action still has to do: a battle an
    effect creates is fought only once that action has resolved (CR, Timing, Exception 3)."""
    if game.attack is not None:
        raise ValueError("an attack is already in progress")
    game.attack = AttackPhase(
        attacker=attacker,
        defender=defender_of(game, attacker),
        battlefields=(BattlefieldInfo(province=None),),
        segment=segment,
        kind=kind,
    )
    game.stack.insert(0, OpenCreatedAttack())
    return game.attack


@dataclass(frozen=True, slots=True)
class OpenCreatedAttack:
    """Open the attack a card effect created, once the action that created it has ended.

    The action resolved before this ran, so its resolution is announced and its Response Step
    offered first, which is where the CR's "immediately after" puts them, and then the attack the
    action delayed opens: a created battle is fought at once, and a Raid Attack begins at its
    Maneuvers Segment (CR, Timing; ShE datasheet).

    Attributes
    ----------
    announced : bool, optional
        Whether the creating action's resolution has been announced. Default False.
    responded : bool, optional
        Whether its Response Step has been offered. Default False.
    """

    announced: bool = False
    responded: bool = False

    def resume(self, game: GameState) -> None:
        # The announcement and the Response Step are the turn machine's, which imports this module.
        from yasuki_core.engine.rules.turn.sequence import (
            announce_action_resolution,
            open_response_window,
        )

        if not self.announced:
            # Queued first, so a Reaction that pauses on the announcement stashes its cascade
            # above the battle and is answered before it opens.
            game.stack.append(replace(self, announced=True))
            announce_action_resolution(game)
            return
        if not self.responded:
            # The creating action ends here, once what answered its resolution has resolved, and
            # the attack it created is no part of it.
            triggers.end_action(game)
            if open_response_window(game):
                game.stack.append(replace(self, responded=True))
                return
        if _declared_attack(game).kind is AttackKind.RAID:
            open_next_segment(game)
            return
        fight_battle(game, 0)


@dataclass(frozen=True, slots=True)
class OpenDeclaredAttack:
    """Open the attack a seat declared, once the declaration has been announced as resolved.

    The declaration is the whole action. Its resolution is announced while it is still the action
    resolving, and it ends before the first segment opens, so no battle is part of it.

    Attributes
    ----------
    announced : bool, optional
        Whether the declaration's resolution has been announced. Default False.
    """

    announced: bool = False

    def resume(self, game: GameState) -> None:
        # The announcement is the turn machine's, which imports this module.
        from yasuki_core.engine.rules.turn.sequence import announce_action_resolution

        if not self.announced:
            # Queued first, so a trait that pauses on the announcement stashes its cascade above
            # the attack and is answered before it opens.
            game.stack.append(replace(self, announced=True))
            announce_action_resolution(game)
            return
        triggers.end_action(game)
        open_next_segment(game)


def assignable_units(game: GameState, seat: PlayerId) -> list[L5RCard]:
    """The Personalities ``seat`` may assign from home to a battlefield, in play order.

    Both clauses sit on the Personality rather than on the unit he leads: he must be unbowed
    (*"A unit led by a bowed Personality may not be assigned"*) and at home, since assigning moves
    a unit out of home rather than between battlefields. A bowed Follower blocks nothing, since it
    only stops contributing Force once a battle resolves. The Attacker also leaves behind a
    Personality whose text says he cannot attack.
    """
    attacking = game.attack is not None and seat is game.attack.attacker
    return [
        card
        for card in game.table.battlefield.cards
        if controller_of(game.table, card) is seat
        and isinstance(card.printed, PersonalityPrint)
        and not card.bowed
        and location_of(game.table, card).is_home
        and (not attacking or may_attack(game, card))
    ]


def assignment_candidates(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """Every place ``seat`` could send a unit in the open segment: each Personality that may assign
    in it paired with each battlefield it may assign to. Empty outside a declared attack.

    The Cavalry Maneuvers Segment takes Cavalry units alone, and only to the battlefields its arc
    opens to them (CR XI.3.2.1.2).
    """
    attack = game.attack
    if attack is None:
        return ()
    units = assignable_units(game, seat)
    battlefields = range(len(attack.battlefields))
    if attack.segment is Segment.CAVALRY_MANEUVERS:
        units = [unit for unit in units if keywords.CAVALRY in unit_keywords(game, unit)]
        battlefields = _battlefields_open_to_cavalry(game, attack)
    return tuple(
        assignment_token(card.id, battlefield) for card in units for battlefield in battlefields
    )


def _battlefields_open_to_cavalry(game: GameState, attack: AttackPhase) -> Sequence[int]:
    """The battlefields a Cavalry unit may assign to in the Cavalry Maneuvers Segment: every one,
    in an arc that lets Cavalry assign to an empty battlefield or once the Defender has assigned no
    Personalities, and otherwise the ones with a unit on either side."""
    every = range(len(attack.battlefields))
    if game.ruleset.cavalry_assign_to_empty_battlefields or not _defender_assigned(game, attack):
        return every
    return [
        battlefield
        for battlefield in every
        if any(units_at(game, battlefield, seat) for seat in (attack.attacker, attack.defender))
    ]


def _defender_assigned(game: GameState, attack: AttackPhase) -> bool:
    by_id = game.table.cards_by_id
    return any(
        controller_of(game.table, by_id[card_id]) is attack.defender
        for card_id in attack.assigned_in
        if card_id in by_id
    )


def open_maneuvers(game: GameState) -> None:
    """Begin the Maneuvers Segment by asking the Attacker where its units go.

    The Attacker assigns first and the Defender answers next, which is the CR's order. Each seat
    assigns simultaneously within its own answer.
    """
    attack = _declared_attack(game)
    attack.segment = Segment.MANEUVERS
    _ask_to_assign(game, attack.attacker)


def open_cavalry_maneuvers(game: GameState) -> None:
    """Begin the Cavalry Maneuvers Segment, in which each seat that has a Cavalry unit to send is
    asked where, the Attacker first."""
    attack = _declared_attack(game)
    attack.segment = Segment.CAVALRY_MANEUVERS
    _ask_to_assign(game, attack.attacker)


def _ask_to_assign(game: GameState, seat: PlayerId) -> None:
    """Put the assignment question to ``seat``, or in the Cavalry Maneuvers Segment carry on past a
    seat with nothing to send. The Maneuvers Segment asks every seat, since leaving every unit home
    is its answer to the attack."""
    attack = _declared_attack(game)
    candidates = assignment_candidates(game, seat)
    if attack.segment is Segment.CAVALRY_MANEUVERS and not candidates:
        AfterAssignment(seat).resume(game)
        return
    game.pending = AssignUnits(
        seat=seat,
        candidates=candidates,
        battlefields=len(attack.battlefields),
    )


def apply_assignment(game: GameState, request: AssignUnits, response: DecisionResponse) -> None:
    """Send each Personality the answer names to its battlefield, raise ``Assigned`` for each, then
    ask the other seat.

    The next step of the segment is queued behind the events, so a trigger that pauses for a
    decision is answered before the Defender is asked or the Fight Segment opens.
    """
    attack = _declared_attack(game)
    assigned: list[Assigned] = []
    for token in response.choices:
        card_id, battlefield = assignment(token)
        place_unit(game, game.table.cards_by_id[card_id], Location.at_battlefield(battlefield))
        attack.assigned_in[card_id] = attack.segment
        assigned.append(Assigned(card_id, battlefield, request.seat))
    game.stack.append(AfterAssignment(request.seat))
    if assigned:
        triggers.fire_all(game, assigned)


@dataclass(frozen=True, slots=True)
class AfterAssignment:
    """Continue a Maneuvers segment once ``seat``'s assignment and whatever it triggered have
    settled: the Defender is asked after the Attacker, and the Defender answering ends the
    segment."""

    seat: PlayerId

    def resume(self, game: GameState) -> None:
        attack = _declared_attack(game)
        if self.seat is attack.attacker:
            _ask_to_assign(game, attack.defender)
            return
        open_next_segment(game)


def army_force(game: GameState, battlefield: int, seat: PlayerId) -> int:
    """``seat``'s army Force at ``battlefield`` (CR, Army Force).

    The total of every unbowed Personality and Follower in it. An Item modifies its Personality's
    Force whether the Item is bowed or not. A side with no units has zero Force, which is what makes
    an empty side comparable rather than absent.
    """
    return sum(
        unit_force(game, personality, in_battle_resolution=True)
        for personality in units_at(game, battlefield, seat)
    )


def _cards_in(game: GameState, army: list[L5RCard]) -> int:
    """How many cards ``army`` is made of: each Personality plus everything attached to him. What
    the honor gain counts, which is cards rather than units."""
    return sum(1 + len(attachments_of(game, personality)) for personality in army)


def _destroy_army(army: list[L5RCard]) -> list[Destroy]:
    """Destroy every unit in ``army``. Each Personality takes his whole unit with him."""
    return [Destroy(personality.id, Rulebook.BATTLE_RESOLUTION) for personality in army]


def resolution_effects(game: GameState, battlefield: int) -> list[Effect]:
    """What resolving the battle at ``battlefield`` does (CR, Battle Resolution).

    The higher Force wins and destroys the enemy army. An Attacker whose Force also cleared the
    Province Strength destroys the Province too, where the battlefield has one: a battlefield not
    associated with any Province has none to destroy. A tie with units on both sides destroys
    both. A tie on zero Force where either side is empty has no outcome, which is not the same as
    a tie that destroys nothing. The winner gains twice the cards it destroyed, and on a tie both
    do, except that an army holding a dishonorable Personality rehonors him in place of its gain
    (CR, Rehonoring 0.3), in a tie before it is destroyed. An army is destroyed at once, and in a
    tie both are ("the Attacker and Defender each destroy all units in the enemy army"). An army's
    dishonorable Personalities are rehonored at once ("all such dishonorable Personalities are
    rehonored"). A Raid battle's resolution destroys only a losing or tied attacking army, never
    the defending army or a Province, and pays no winner's Honor (ShE datasheet).
    """
    attack = _declared_attack(game)
    attacking = units_at(game, battlefield, attack.attacker)
    defending = units_at(game, battlefield, attack.defender)
    attacking_force = army_force(game, battlefield, attack.attacker)
    defending_force = army_force(game, battlefield, attack.defender)

    if attack.kind is AttackKind.RAID:
        # A Raid battle's resolution never destroys the defending army or a Province, and winning
        # it has no inherent benefit (ShE datasheet), so all it can do is destroy the attackers.
        attacker_stands = attacking_force > defending_force or not (attacking and defending)
        return [] if attacker_stands else [Simultaneously(tuple(_destroy_army(attacking)))]
    if attacking_force > defending_force:
        effects: list[Effect] = [
            Simultaneously(tuple(_destroy_army(defending))),
            _winners_spoils(game, attack.attacker, attacking, defending),
        ]
        province = attack.battlefields[battlefield].province
        if province is not None:
            threshold = defending_force + effective_province_strength(game, province)
            if attacking_force > threshold:
                effects.append(DestroyProvince(attack.attacker, province))
        return effects
    if defending_force > attacking_force:
        return [
            Simultaneously(tuple(_destroy_army(attacking))),
            _winners_spoils(game, attack.defender, defending, attacking),
        ]
    if not (attacking and defending):
        return []  # tied on zero Force with a side empty: no outcome
    return [
        Simultaneously((*_rehonored(attacking), *_rehonored(defending))),
        Simultaneously((*_destroy_army(defending), *_destroy_army(attacking))),
        *_tie_spoils(game, attack.attacker, attacking, defending),
        *_tie_spoils(game, attack.defender, defending, attacking),
    ]


def _rehonored(army: list[L5RCard]) -> list[Rehonor]:
    return [Rehonor(personality.id) for personality in army if personality.dishonorable]


def _winners_spoils(
    game: GameState, winner: PlayerId, army: list[L5RCard], destroyed: list[L5RCard]
) -> GainHonor:
    """The Honor ``winner`` gains for destroying ``destroyed``, twice the cards. Read as it commits,
    after the destruction and whatever resolved before it: if ``army`` then holds a dishonorable
    Personality of the winner's, all of them are rehonored instead (CR, Rehonoring 0.3), so one a
    trait dishonored during the destruction counts."""
    personalities = tuple(personality.id for personality in army)
    return GainHonor(winner, 2 * _cards_in(game, destroyed), personalities=personalities)


def _tie_spoils(
    game: GameState, winner: PlayerId, army: list[L5RCard], destroyed: list[L5RCard]
) -> list[Effect]:
    """The Honor ``winner`` gains in a tie for destroying ``destroyed``, twice the cards, unless a
    dishonorable Personality in its ``army`` was rehonored in its place before the destruction
    (CR, Rehonoring 0.3)."""
    if any(personality.dishonorable for personality in army):
        return []
    return [GainHonor(winner, 2 * _cards_in(game, destroyed))]


def after_resolution(game: GameState, battlefield: int, *, last_battle: bool) -> None:
    """Send the survivors home (CR, After Resolution).

    Attacking units at this battlefield bow and then return home, both as effects of the
    resolution and neither as movement. Every card in the unit bows, and a Conqueror Personality
    exempts his whole unit from the bow but not from the trip home, as does a card that says the
    resolution does not bow its player's units. One sparing only the player's Personalities
    leaves their Followers, Items and Spells to bow. Once the Attack Phase's last
    battle is over, defending units return home without bowing. Every one of them, at every
    battlefield, holds the ground they defended until then. Last, every Terrain at this battlefield
    is discarded. Once the units are home, the bows happen at once, then the discards at once (CR,
    After Resolution 0.1 and 0.3), each announced like any other bow or discard.
    """
    attack = _declared_attack(game)
    exempt = attack.battlefields[battlefield].bow_exempt
    bows: list[Effect] = []
    for personality in units_at(game, battlefield, attack.attacker):
        carried = effective_keywords(game, personality)
        matching = [
            grant
            for grant in exempt
            if grant.seat is controller_of(game.table, personality)
            and (grant.keyword is None or grant.keyword in carried)
        ]
        unit_spared = keywords.CONQUEROR in carried or any(grant.whole_unit for grant in matching)
        if not unit_spared:
            if not matching:
                bows.append(Bow(personality.id))
            bows.extend(Bow(attached.id) for attached in attachments_of(game, personality))
        ops.return_home(game.table, personality)
    if last_battle:
        # Not scoped to this battlefield, unlike the attackers above: the CR qualifies 0.1 with "at
        # that battlefield" and pointedly leaves 0.2 unqualified, so the last battle sends home
        # every defending unit still standing at any of them.
        for index in range(len(attack.battlefields)):
            for personality in units_at(game, index, attack.defender):
                ops.return_home(game.table, personality)
    discards = [
        Discard(terrain.id, Rulebook.AFTER_RESOLUTION) for terrain in terrains_at(game, battlefield)
    ]
    if bows or discards:
        triggers.resolve_effects(
            game, [Simultaneously(tuple(bows)), Simultaneously(tuple(discards))]
        )


@dataclass(frozen=True, slots=True)
class FightNextBattle:
    """Fight the next battlefield the Attacker has not fought at yet, or end the Attack Phase's
    Fight Segment once every one has been.

    A work item, since choosing where to fight is a decision the procedure must pause for and
    pick up again once answered.
    """

    def resume(self, game: GameState) -> None:
        fight_next_battle(game)


def begin_fight(game: GameState) -> None:
    """Open the Fight Segment, where the Attacker picks a battlefield and a battle is fought there
    until every battlefield has had exactly one."""
    _declared_attack(game).segment = Segment.FIGHT
    game.stack.append(FightNextBattle())


_OPEN_SEGMENT: dict[Segment, Callable[[GameState], None]] = {
    Segment.MANEUVERS: open_maneuvers,
    Segment.CAVALRY_MANEUVERS: open_cavalry_maneuvers,
    Segment.FIGHT: begin_fight,
}


def open_next_segment(game: GameState) -> None:
    """Open the segment the game's ruleset walks after the one the attack is in, or none after the
    last. Raise ``ValueError`` when the ruleset does not walk the attack's segment."""
    walked = game.ruleset.attack_segments
    following = walked[walked.index(_declared_attack(game).segment) + 1 :]
    if following:
        _OPEN_SEGMENT[following[0]](game)


def fight_next_battle(game: GameState) -> None:
    """Ask the Attacker where the next battle is fought, or end the fighting once every
    battlefield has been fought at: a declared attack waits for the end of the Battle Phase, and
    a created attack ceases to exist with its one battle (CR, Battlefields)."""
    attack = _declared_attack(game)
    remaining = [index for index in range(len(attack.battlefields)) if index not in attack.fought]
    if not remaining:
        if attack.kind is not AttackKind.DECLARED:
            # The turn machine's, which imports this module. The creating action never handed its
            # opportunity on, since the battle opened over its round; the battle ending does it.
            from yasuki_core.engine.rules.turn.sequence import yield_priority

            game.attack = None
            yield_priority(game, passed=False)
        return
    game.pending = ChooseBattlefield(
        seat=attack.attacker, candidates=tuple(str(index) for index in remaining)
    )


# What Action Round follows each of the two that are one, or None when resolution follows instead
# (CR, Battle Sequence). Spelled out rather than taken from the enum's order, so a round added to
# :class:`~yasuki_core.engine.rules.vocabulary.segments.BattleSegment` has to say where it belongs.
_AFTER_BATTLE_SEGMENT: dict[BattleSegment, BattleSegment | None] = {
    BattleSegment.ENGAGE: BattleSegment.COMBAT,
    BattleSegment.COMBAT: None,
}


def fight_battle(game: GameState, battlefield: int) -> None:
    """Begin the battle at ``battlefield`` by opening its first segment.

    A battle is an Action Round per segment and then resolution, so the Attacker's choice of where
    only starts it: what happens next is whatever the seats do in the segments.
    """
    attack = _declared_attack(game)
    attack.current = battlefield
    attack.fought |= {battlefield}
    _open_battle_segment(game, BattleSegment.ENGAGE)


def _open_battle_segment(game: GameState, segment: BattleSegment) -> None:
    """Open ``segment``'s Action Round over the round it suspends, starting with the Defender.

    Both battle segments begin with the Defender rather than the active player (CR, Battle
    Sequence), which is the one way they differ from a phase's round.
    """
    attack = _declared_attack(game)
    if attack.current is None:
        raise RuntimeError("a battle segment opened with no battlefield being fought at")
    attack.battle_segment = segment
    game.round_stack.append(game.round)
    game.round = ActionRound(
        timings=BATTLE_SEGMENT_TIMINGS[segment],
        priority=attack.defender,
        kind=RoundKind.BATTLE_SEGMENT,
    )
    # After the round exists, so an effect held for this moment lands on the round it was held for.
    _reach_beginning(game, segment, attack.current)


def _reach_beginning(game: GameState, segment: BattleSegment, battlefield: int) -> None:
    """Reach ``segment``'s beginning at ``battlefield``, announcing that it has begun."""
    started = BattleSegmentStarted(segment, battlefield)
    triggers.reach_moment(game, Moment(segment, Boundary.BEGINNING), started)


def close_battle_segment(game: GameState) -> None:
    """Close the open battle segment, resuming the round it suspended and moving the battle on.

    The Combat Segment follows the Engage Segment, and resolution follows the Combat Segment (CR,
    Battle Sequence), so closing the last one is what fights the battle.
    """
    attack = _declared_attack(game)
    closed = attack.battle_segment
    if closed is None:
        raise ValueError("no battle segment is open")
    game.round = game.round_stack.pop()
    attack.battle_segment = None
    following = _AFTER_BATTLE_SEGMENT[closed]
    if following is not None:
        _open_battle_segment(game, following)
        return
    _begin_resolution(game)


def _begin_resolution(game: GameState) -> None:
    """Open the Resolution Segment at the current battlefield and reach its beginning, with the
    battle's resolution queued behind it.

    Raise ``ValueError`` when no battle is being fought, since resolution has nothing to resolve.
    """
    attack = _declared_attack(game)
    battlefield = attack.current
    if battlefield is None:
        raise ValueError("no battle is being fought")
    attack.battle_segment = BattleSegment.RESOLUTION
    # Queued first, so what the segment's beginning sets off resolves before any Force is read.
    game.stack.append(ResolveBattle(battlefield))
    _reach_beginning(game, BattleSegment.RESOLUTION, battlefield)


@dataclass(frozen=True, slots=True)
class ResolveBattle:
    """Resolve the battle at ``battlefield``, once what the Resolution Segment's beginning set off
    has resolved.

    Attributes
    ----------
    battlefield : int
        The battlefield whose battle resolves.
    """

    battlefield: int

    def resume(self, game: GameState) -> None:
        _resolve_battle(game, self.battlefield)


def _resolve_battle(game: GameState, battlefield: int) -> None:
    """Resolve the battle at ``battlefield``, clear up after it, and queue the next."""
    attack = _declared_attack(game)
    last_battle = len(attack.fought) == len(attack.battlefields)
    # All three read before anything is applied: resolution destroys the armies the effects and the
    # winner are read off, and moves the honor the outcome reports the movement of.
    effects = resolution_effects(game, battlefield)
    forces = ArmyForces(
        attacking=army_force(game, battlefield, attack.attacker),
        defending=army_force(game, battlefield, attack.defender),
    )
    present = frozenset(
        (seat, personality.id)
        for seat in (attack.attacker, attack.defender)
        for personality in units_at(game, battlefield, seat)
    )
    honor_before = _honor(game)
    province = attack.battlefields[battlefield].province
    province_stood = province is not None and province in game.table.zones

    # Queued first, so a trigger that pauses the resolution's cascade to ask a question stashes it
    # above the announcement, which then sees everything the resolution did.
    game.stack.append(
        AnnounceResolution(
            battlefield,
            last_battle=last_battle,
            winner=_winner(attack, forces),
            forces=forces,
            present=present,
            honor_before=honor_before,
            province_stood=province_stood,
        )
    )
    triggers.begin_battle_resolution(game, battlefield)
    triggers.resolve_effects(game, effects)


@dataclass(frozen=True, slots=True)
class AnnounceResolution:
    """Record what a battle's resolution did and announce :class:`~.BattleResolved`, once its
    cascade has settled (CR, Battle Resolution).

    A work item, since a trigger among the resolution's effects may pause to ask a question and the
    outcome must include what the answer does.

    Attributes
    ----------
    battlefield : int
        The battlefield whose battle resolved.
    last_battle : bool
        Whether it was the Attack Phase's last, which sends every defending unit home.
    winner : PlayerId or None
        The seat whose Force was higher, read before resolution destroyed the armies, or None on a
        tie.
    forces : :class:`~.ArmyForces`
        Both armies' Force as resolution began.
    present : frozenset of (PlayerId, str)
        Each seat and the Personality it had at the battlefield as resolution began.
    honor_before : dict mapping PlayerId to int
        Each seat's Family Honor as resolution began.
    province_stood : bool
        Whether the battlefield's Province stood as resolution began, so a Province destroyed
        earlier is not credited to it.
    """

    battlefield: int
    last_battle: bool
    winner: PlayerId | None
    forces: ArmyForces
    present: frozenset[tuple[PlayerId, str]]
    honor_before: dict[PlayerId, int]
    province_stood: bool

    def resume(self, game: GameState) -> None:
        attack = _declared_attack(game)
        destructions = [
            destroyed
            for destroyed in triggers.end_battle_resolution(game).did(Destroyed)
            if destroyed.cause is Rulebook.BATTLE_RESOLUTION
        ]
        outcome = _outcome(
            game,
            self.battlefield,
            winner=self.winner,
            honor_before=self.honor_before,
            destructions=destructions,
            province_stood=self.province_stood,
        )
        attack.amend(self.battlefield, outcome=outcome)
        # Queued before the announcement, so a trait that pauses on it stashes its cascade above
        # the work and resumes first.
        game.stack.append(AfterResolution(self.battlefield, last_battle=self.last_battle))
        resolved = _battle_resolved(
            attack, self.battlefield, outcome, destructions, self.forces, self.present
        )
        triggers.fire(game, resolved)


@dataclass(frozen=True, slots=True)
class AfterResolution:
    """Open the Response Step a battle's resolution leaves for Reactions, then run After
    Resolution once it closes (CR, Battle Sequence).

    A work item, since the step is an Action Round the seats pass out of. It is queued twice: once
    to open the step, and again beneath it to run the After Resolution clauses when the step
    closes, with :class:`~.EndBattle` queued beneath those. A card that reads "after a battle's
    Resolution Segment" acts in the step, while the battle segment still reads Resolution.

    Attributes
    ----------
    battlefield : int
        The battlefield whose battle resolved.
    last_battle : bool
        Whether it was the Attack Phase's last, which sends every defending unit home.
    responded : bool, optional
        Whether the Response Step has already been offered. Default False.
    """

    battlefield: int
    last_battle: bool
    responded: bool = False

    def resume(self, game: GameState) -> None:
        # The Response Step is the turn machine's, which imports this module.
        from yasuki_core.engine.rules.turn.sequence import open_response_window

        if not self.responded and open_response_window(game):
            game.stack.append(replace(self, responded=True))
            return
        _declared_attack(game).battle_segment = BattleSegment.AFTER_RESOLUTION
        # Queued first, so a question the Terrain discard asks stashes its cascade above it and is
        # answered before the battle ends.
        game.stack.append(EndBattle())
        after_resolution(game, self.battlefield, last_battle=self.last_battle)


@dataclass(frozen=True, slots=True)
class EndBattle:
    """End the battle After Resolution closes: lapse what lasted for it, resolve what was delayed to
    its end and announce :class:`~.BattleEnded`, then move on to the next battlefield."""

    def resume(self, game: GameState) -> None:
        attack = _declared_attack(game)
        battlefield = attack.current
        if battlefield is None:
            raise RuntimeError("a battle ended with no battlefield being fought at")
        resolved = next(
            (
                event
                for event in reversed(game.turn_events)
                if isinstance(event, BattleResolved) and event.battlefield == battlefield
            ),
            None,
        )
        if resolved is None:
            raise RuntimeError(f"the battle at battlefield {battlefield} ended without resolving")
        ended = BattleEnded(resolved, attack.battlefields[battlefield].printed_actions)
        # Queued first, so a question the end of the battle asks stashes its cascade above it and
        # is answered while the battle is still the one being fought.
        game.stack.append(LeaveBattle())
        triggers.reach_moment(game, END_OF_BATTLE, ended)


@dataclass(frozen=True, slots=True)
class LeaveBattle:
    """Leave the battle that has ended and move on to the next battlefield."""

    def resume(self, game: GameState) -> None:
        attack = _declared_attack(game)
        attack.battle_segment = None
        attack.current = None
        game.stack.append(FightNextBattle())


def _winner(attack: AttackPhase, forces: ArmyForces) -> PlayerId | None:
    """Which side the higher Force gives the battle to, or None if the battle was tied. Read before
    resolution runs, because resolution destroys the armies whose Force decides it."""
    if forces.attacking == forces.defending:
        return None
    return attack.attacker if forces.attacking > forces.defending else attack.defender


def _honor(game: GameState) -> dict[PlayerId, int]:
    """Each seat's Family Honor as it stands."""
    return {seat: info.honor for seat, info in game.table.seats.items()}


def _outcome(
    game: GameState,
    battlefield: int,
    *,
    winner: PlayerId | None,
    honor_before: dict[PlayerId, int],
    destructions: list[Destroyed],
    province_stood: bool,
) -> BattleOutcome:
    """What the battle at ``battlefield`` turned out to have done.

    Destruction and the Province's fate are read off the board rather than off the effects
    resolution set out to apply, so a card that prevents one leaves an outcome that still matches
    the board. Honor is the difference across resolution, which is exact while nothing can act
    inside a resolution and will over-report once something can. There is no honor event to
    attribute a movement to a cause with.
    """
    province = _declared_attack(game).battlefields[battlefield].province
    return BattleOutcome(
        winner=winner,
        destroyed=tuple(event.card_id for event in destructions),
        province_destroyed=province_stood and province not in game.table.zones,
        honor={
            seat: honor - honor_before[seat]
            for seat, honor in _honor(game).items()
            if honor != honor_before[seat]
        },
    )


def _battle_resolved(
    attack: AttackPhase,
    battlefield: int,
    outcome: BattleOutcome,
    destructions: list[Destroyed],
    forces: ArmyForces,
    present: frozenset[tuple[PlayerId, str]],
) -> BattleResolved:
    info = attack.battlefields[battlefield]
    return BattleResolved(
        battlefield=battlefield,
        province=info.province,
        attacker=attack.attacker,
        defender=attack.defender,
        winner=outcome.winner,
        province_destroyed=outcome.province_destroyed,
        destroyed=outcome.destroyed,
        ever_present=info.ever_present,
        present_at_resolution=present,
        attacking_force=forces.attacking,
        defending_force=forces.defending,
        destroyed_controllers=frozenset(event.left_as.controller for event in destructions),
        terrains_played=info.terrains_played,
        terrains_destroyed=info.terrains_destroyed,
    )


def end_attack_phase(game: GameState) -> None:
    """Send every assigned unit home, then clear the attack and the battlefields it created, which
    the CR has cease to exist immediately before the Attack Phase ends.

    Units come home unbowed. Bowing an attacking army is an effect of battle resolution, and no
    battle is fought yet.
    """
    if game.attack is None:
        return
    for card in game.table.battlefield.cards:
        if not location_of(game.table, card).is_home:
            ops.return_home(game.table, card)
    game.attack = None
