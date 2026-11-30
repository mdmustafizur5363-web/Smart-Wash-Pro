"""Accept shutdown intent from the enrolled first-party kiosk profile."""

from fastapi import APIRouter, Depends, Request, Response
from typing import Annotated

from backend.app.core.exceptions import AppError
from scripts.shutdown_credential import HEADER, consume_proof


router = APIRouter(prefix="/api/v1/system", tags=["System"])
KIOSK_HOST = "127.0.0.1:8080"
KIOSK_ORIGIN = "http://" + KIOSK_HOST


def authorize(request: Request) -> str:
    headers = request.headers
    credential = getattr(request.app.state, "kiosk_shutdown_credential", None)
    presented = headers.getlist(HEADER)
    if (request.client is None or request.client.host != "127.0.0.1"
        or headers.getlist("host") != [KIOSK_HOST] or headers.getlist("origin") != [KIOSK_ORIGIN]
        or headers.getlist("sec-fetch-site") != ["same-origin"]
        or headers.getlist("x-bravion-shutdown-intent") != ["kiosk"]
        or request.url.query or credential is None or len(presented) != 1
        or not credential.accepts(presented[0], KIOSK_ORIGIN + request.url.path)):
        raise AppError("SHUTDOWN_FORBIDDEN", "Shutdown is only available from the authorized touchscreen.", 403)
    return presented[0]


def authorize_action(request: Request, proof: Annotated[str, Depends(authorize)]) -> None:
    runtime = getattr(request.app.state, "kiosk_replay_directory", None)
    if runtime is None:
        raise AppError("SHUTDOWN_UNAVAILABLE", "System shutdown is unavailable.", 503)
    try:
        claimed = consume_proof(proof, runtime)
    except OSError as error:
        raise AppError("SHUTDOWN_UNAVAILABLE", "Could not verify the shutdown proof.", 503) from error
    if not claimed:
        raise AppError("SHUTDOWN_REPLAYED", "The shutdown proof was already used or expired.", 409)


def coordinator_for(request: Request):
    coordinator = getattr(request.app.state, "system_shutdown", None)
    if coordinator is None:
        raise AppError("SHUTDOWN_UNAVAILABLE", "System shutdown is unavailable.", 503)
    return coordinator


@router.post("/shutdown/access", dependencies=[Depends(authorize)])
async def shutdown_access(request: Request, response: Response) -> dict[str, bool]:
    response.headers["Cache-Control"] = "no-store"
    return {"in_progress": coordinator_for(request).in_progress}


@router.post("/shutdown", status_code=202, dependencies=[Depends(authorize_action)])
async def shutdown(request: Request, response: Response) -> dict[str, str]:
    response.headers["Cache-Control"] = "no-store"
    await coordinator_for(request).request()
    return {"status": "accepted", "message": "Shutting down safely..."}
