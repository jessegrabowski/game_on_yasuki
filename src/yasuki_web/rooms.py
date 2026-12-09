from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
import secrets
import logging
from datetime import datetime, timezone
from enum import Enum

from yasuki_core.engine.players import PlayerId

from yasuki_web import auth
from yasuki_web.rate_limit import limiter

logger = logging.getLogger(__name__)
router = APIRouter()

rooms: dict[str, dict] = {}


class RoomState(str, Enum):
    WAITING = "waiting"
    PLAYING = "playing"


_PRIVATE_KEYS = frozenset({"host_user_id", "seated_user_ids"})


def new_room(room_id: str, name: str, max_players: int, host_user_id: int) -> dict:
    """Build the record for a room in the lobby, hosted by the account that created it."""
    return {
        "id": room_id,
        "name": name,
        "max_players": max_players,
        "players": [],
        "open_seats": len(PlayerId),
        "state": RoomState.WAITING,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "host_user_id": host_user_id,
        "seated_user_ids": frozenset(),
    }


def public_room(room: dict) -> dict:
    return {k: v for k, v in room.items() if k not in _PRIVATE_KEYS}


class CreateRoomRequest(BaseModel):
    room_name: str | None = Field(
        None, max_length=60, description="Optional custom name for the room"
    )
    max_players: int = Field(2, ge=2, le=4, description="Maximum number of players (2-4)")


class JoinRoomRequest(BaseModel):
    player_name: str = Field(..., min_length=1, max_length=50, description="Player display name")


@router.post("/rooms", status_code=201)
@limiter.limit("10/minute")
async def create_room(
    request: Request, body: CreateRoomRequest, user: dict = Depends(auth.require_approved)
):
    """
    Create a new game room.

    Returns a room_id that players use to join via WebSocket.
    Room remains active until all players disconnect or it's explicitly deleted.
    """
    room_id = secrets.token_urlsafe(8)
    room = new_room(
        room_id=room_id,
        name=body.room_name or f"Room {room_id}",
        max_players=body.max_players,
        host_user_id=user["id"],
    )
    rooms[room_id] = room

    logger.info(f"Created room {room_id}: {room['name']}")

    return {
        "room_id": room_id,
        "room": public_room(room),
        "websocket_url": f"/ws/{room_id}",
    }


@router.get("/rooms")
@limiter.limit("30/minute")
async def list_rooms(request: Request, user: dict = Depends(auth.require_approved)):
    """List every room, each marked ``you_host`` when the signed-in account hosts it and
    ``you_seated`` when the room holds a seat for it."""
    available_rooms = [
        {
            **public_room(room),
            "you_host": room["host_user_id"] == user["id"],
            "you_seated": user["id"] in room["seated_user_ids"],
        }
        for room in rooms.values()
    ]

    return {
        "rooms": available_rooms,
        "count": len(available_rooms),
        "total_rooms": len(rooms),
    }


@router.get("/rooms/{room_id}")
async def get_room(room_id: str):
    """
    Get information about a specific room.

    Returns room metadata including current players and state.
    """
    if room_id not in rooms:
        raise HTTPException(status_code=404, detail=f"Room '{room_id}' not found")

    return {
        "room": public_room(rooms[room_id]),
        "websocket_url": f"/ws/{room_id}",
    }


@router.delete("/rooms/{room_id}")
@limiter.limit("10/minute")
async def delete_room(request: Request, room_id: str, user: dict = Depends(auth.require_approved)):
    """Delete a room for its current host: remove it from the listing and close every connection
    to its game. Any other account is refused with 403."""
    if room_id not in rooms:
        raise HTTPException(status_code=404, detail=f"Room '{room_id}' not found")
    if rooms[room_id]["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only the host can close the room")

    room_name = rooms[room_id]["name"]
    del rooms[room_id]

    # Imported lazily: websocket.py imports this module at load, so a top-level import would cycle.
    from yasuki_web.websocket import active_game_rooms

    game_room = active_game_rooms.pop(room_id, None)
    if game_room is not None:
        async with game_room.lock:
            await game_room.close_room()

    logger.info(f"Deleted room {room_id}: {room_name}")

    return {
        "message": f"Room '{room_name}' deleted successfully",
        "room_id": room_id,
    }


@router.get("/rooms/{room_id}/players")
async def get_room_players(room_id: str):
    """
    Get list of players currently in a room.

    Useful for lobby UI to show who's in the room before joining.
    """
    if room_id not in rooms:
        raise HTTPException(status_code=404, detail=f"Room '{room_id}' not found")

    room = rooms[room_id]

    return {
        "room_id": room_id,
        "players": room["players"],
        "player_count": len(room["players"]),
        "max_players": room["max_players"],
        "is_full": len(room["players"]) >= room["max_players"],
    }
