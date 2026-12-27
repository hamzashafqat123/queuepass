"""Routes behind the demo page. Only added when QUEUEPASS_DEMO=1."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from queuepass.api import STATIC, StatsOut
from queuepass.demo.crowd import SERVERS, Crowd
from queuepass.problems import Problem

router = APIRouter()


class CrowdIn(BaseModel):
    buyers: int = Field(ge=1, le=3000)


class LimitIn(BaseModel):
    limit: int = Field(ge=1, le=300)


class StateOut(BaseModel):
    event: str
    stats: StatsOut
    crowd: str  # one letter per simulated buyer, in order of arrival
    running: bool
    admitted_by: dict[str, int]
    most_active: int


def get_crowd(request: Request) -> Crowd:
    crowd: Crowd = request.app.state.crowd
    return crowd


CrowdDep = Annotated[Crowd, Depends(get_crowd)]


@router.get("/", include_in_schema=False)
async def page() -> FileResponse:
    return FileResponse(STATIC / "demo.html")


@router.get("/demo/state", tags=["demo"])
async def state(crowd: CrowdDep) -> StateOut:
    stats = await crowd.rooms[0].stats()
    return StateOut(
        event=crowd.event,
        stats=StatsOut.model_validate(stats, from_attributes=True),
        crowd=crowd.picture(),
        running=crowd.running,
        admitted_by={name: a.admitted for name, a in zip(SERVERS, crowd.admitters, strict=True)},
        most_active=max(a.most_active for a in crowd.admitters),
    )


@router.post("/demo/crowd", status_code=202, tags=["demo"])
async def arrive(body: CrowdIn, crowd: CrowdDep) -> None:
    """Simulate this many buyers arriving within two seconds."""
    if crowd.running:
        raise Problem(409, "crowd_running", "A crowd is already here.")
    crowd.arrive(body.buyers)


@router.delete("/demo/crowd", status_code=204, tags=["demo"])
async def close_pages(crowd: CrowdDep) -> None:
    """Every simulated buyer closes the page without a word."""
    crowd.close_every_page()


@router.put("/demo/limit", status_code=204, tags=["demo"])
async def set_limit(body: LimitIn, crowd: CrowdDep) -> None:
    await crowd.rooms[0].set_limit(body.limit)
    crowd.admitters[0].nudge()
