"""The HTTP API. Run with: uvicorn --factory queuepass.api:create_app"""

import asyncio
import contextlib
import secrets
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Cookie, Depends, FastAPI, Header, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from queuepass import problems
from queuepass.admitter import Admitter
from queuepass.connections import EmbeddedRedis, connect
from queuepass.pacing import estimate_wait_s, poll_delay_s
from queuepass.problems import Problem
from queuepass.room import Active, UnknownEvent, Waiting, WaitingRoom
from queuepass.settings import Settings, load_settings
from queuepass.tokens import InvalidToken, Kind, Signer

STATIC = Path(__file__).parent / "static"
BROWSER_COOKIE = "queuepass_browser"


class JoinedOut(BaseModel):
    ticket: str
    place: int


class StatusOut(BaseModel):
    state: Literal["waiting", "active"]
    place: int
    poll_after_ms: int
    position: int | None = None
    estimated_wait_s: int | None = None  # null while there is too little to go by
    checkout_pass: str | None = None
    time_left_ms: int | None = None


class CheckoutOut(BaseModel):
    place: int
    time_left_ms: int


class OrderOut(BaseModel):
    place: int
    message: str


class StatsOut(BaseModel):
    limit: int
    waiting: int
    active: int
    arrivals: int
    admitted: int
    finished: int
    left: int
    dropped: int
    no_show: int
    expired: int


class Holder(BaseModel):
    """Who is asking, according to a ticket we signed."""

    buyer: str
    place: int


def _read(signer: Signer, kind: Kind, token: str | None, status: int) -> dict[str, Any]:
    try:
        return signer.read(kind, token or "")
    except InvalidToken as error:
        raise Problem(status, f"invalid_{kind}", f"A valid {kind} is required.") from error


def get_room(event: str, request: Request) -> WaitingRoom:
    room: WaitingRoom | None = request.app.state.rooms.get(event)
    if room is None:
        raise UnknownEvent(event)
    return room


def get_holder(
    event: str, request: Request, x_queue_ticket: Annotated[str | None, Header()] = None
) -> Holder:
    claims = _read(request.app.state.signer, "ticket", x_queue_ticket, 401)
    if claims["event"] != event:
        raise Problem(401, "invalid_ticket", "This ticket is for another event.")
    return Holder(buyer=claims["buyer"], place=claims["place"])


Room = Annotated[WaitingRoom, Depends(get_room)]
Ticket = Annotated[Holder, Depends(get_holder)]


def require_pass(
    event: str,
    request: Request,
    ticket: Ticket,
    x_queue_pass: Annotated[str | None, Header()] = None,
) -> Holder:
    """The pass must be ours and belong to this ticket. Redis decides if the slot is still open."""
    claims = _read(request.app.state.signer, "pass", x_queue_pass, 403)
    if (claims["event"], claims["buyer"], claims["place"]) != (event, ticket.buyer, ticket.place):
        raise Problem(403, "invalid_pass", "This pass was issued to someone else.")
    return ticket


Admitted = Annotated[Holder, Depends(require_pass)]


def _slot_over() -> Problem:
    return Problem(410, "slot_over", "This pass has been used or its time has run out.")


def _identify(request: Request, response: Response, cookie: str | None) -> str:
    """The browser's id, from a signed cookie. Two tabs or a double click are then one buyer."""
    signer: Signer = request.app.state.signer
    if cookie:
        with contextlib.suppress(InvalidToken):
            return str(signer.read("browser", cookie)["buyer"])
    buyer = secrets.token_urlsafe(16)
    response.set_cookie(
        BROWSER_COOKIE,
        signer.sign("browser", {"buyer": buyer}),
        max_age=86_400,
        httponly=True,
        samesite="lax",
        secure=request.app.state.settings.secure_cookies,
    )
    return buyer


def _add_routes(app: FastAPI) -> None:
    browser_cookie = Annotated[str | None, Cookie(alias=BROWSER_COOKIE)]

    @app.get("/events/{event}", include_in_schema=False)
    async def waiting_page(room: Room, request: Request, cookie: browser_cookie = None) -> Response:
        page = FileResponse(STATIC / "waiting.html", headers={"Cache-Control": "no-store"})
        _identify(request, page, cookie)  # before the first join, so a double click is harmless
        return page

    @app.post("/events/{event}/join", status_code=201, tags=["buyer"])
    async def join(
        event: str, room: Room, request: Request, response: Response, cookie: browser_cookie = None
    ) -> JoinedOut:
        """Take a place, or get the one this browser already holds (then the status is 200)."""
        buyer = _identify(request, response, cookie)
        place, is_new = await room.join(buyer)
        if not is_new:
            response.status_code = 200
        claims: dict[str, str | int] = {"event": event, "buyer": buyer, "place": place}
        return JoinedOut(ticket=request.app.state.signer.sign("ticket", claims), place=place)

    @app.post("/events/{event}/heartbeat", tags=["buyer"])
    async def heartbeat(event: str, room: Room, ticket: Ticket, request: Request) -> StatusOut:
        """Say "still here" and learn the position. Call again after `poll_after_ms`."""
        settings: Settings = request.app.state.settings
        status = await room.heartbeat(ticket.buyer, ticket.place)
        if isinstance(status, Waiting):
            delay = poll_delay_s(
                status.position, status.limit, settings.poll_fastest_s, settings.poll_slowest_s
            )
            return StatusOut(
                state="waiting",
                place=ticket.place,
                position=status.position,
                estimated_wait_s=estimate_wait_s(
                    status.position, status.slots_ended, status.measured_ms
                ),
                poll_after_ms=round(delay * 1000),
            )
        if isinstance(status, Active):
            claims: dict[str, str | int] = {
                "event": event,
                "buyer": ticket.buyer,
                "place": ticket.place,
                "ends_at_ms": status.ends_at_ms,
            }
            return StatusOut(
                state="active",
                place=ticket.place,
                checkout_pass=request.app.state.signer.sign("pass", claims),
                time_left_ms=status.left_ms,
                poll_after_ms=round(settings.poll_slowest_s * 1000),
            )
        raise Problem(410, "place_gone", "This place is no longer held. Join again for a new one.")

    @app.delete("/events/{event}/place", status_code=204, tags=["buyer"])
    async def leave(room: Room, ticket: Ticket, request: Request) -> None:
        """Give up the place or the slot. Leaving twice is fine."""
        if await room.release(ticket.buyer, ticket.place, "left"):
            request.app.state.admitter.nudge()

    @app.get("/events/{event}/checkout", tags=["protected"])
    async def checkout(room: Room, buyer: Admitted) -> CheckoutOut:
        """Stands for the shop's pages. Needs a live pass and does not use it up."""
        left = await room.time_left_ms(buyer.buyer, buyer.place)
        if left <= 0:
            raise _slot_over()
        return CheckoutOut(place=buyer.place, time_left_ms=left)

    @app.post("/events/{event}/checkout", tags=["protected"])
    async def buy(room: Room, buyer: Admitted, request: Request) -> OrderOut:
        """Uses the pass up and frees the slot. Of several calls with one pass, one succeeds."""
        if not await room.release(buyer.buyer, buyer.place, "finished"):
            raise _slot_over()
        request.app.state.admitter.nudge()
        return OrderOut(place=buyer.place, message="Order placed.")

    @app.get("/events/{event}/stats", tags=["operations"])
    async def stats(room: Room) -> StatsOut:
        return StatsOut.model_validate(await room.stats(), from_attributes=True)

    @app.get("/health", tags=["operations"])
    async def health(request: Request) -> dict[str, str]:
        """503 when Redis does not answer."""
        await request.app.state.redis.ping()
        return {"status": "ok"}


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or load_settings()
    signer = Signer(config.secrets)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        embedded = None if config.redis_url else EmbeddedRedis()
        url = config.redis_url or (embedded.url if embedded else "")
        redis = connect(url, timeout_s=config.redis_timeout_s)
        async with contextlib.AsyncExitStack() as stack:
            if embedded:
                stack.callback(embedded.close)
            stack.push_async_callback(redis.aclose)

            rooms = {name: WaitingRoom(redis, name, config.timing) for name in config.events}
            for name, limit in config.events.items():
                await rooms[name].open(limit)
            admitter = Admitter(list(rooms.values()), config.admit_interval_s)
            app.state.redis, app.state.rooms, app.state.admitter = redis, rooms, admitter
            task = asyncio.create_task(admitter.run())
            stack.push_async_callback(_cancel, task)
            if config.demo:
                from queuepass.demo.crowd import Crowd

                crowd = Crowd(url, config, admitter)
                await crowd.start_servers()
                stack.push_async_callback(crowd.close)
                app.state.crowd = crowd
            yield

    app = FastAPI(
        title="QueuePass",
        description="A virtual waiting room for ticket sales.",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.settings, app.state.signer = config, signer
    problems.install(app)
    _add_routes(app)
    if config.demo:
        from queuepass.demo.routes import router

        app.include_router(router)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


async def _cancel(task: "asyncio.Task[None]") -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
