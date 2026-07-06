"""Scheduling HTTP routes. Thin: parse, delegate to controller, return.

Two endpoints, both under /v1: free-slot computation (read) and booking (write).
Business logic lives in the controller; this layer only maps results and errors
to HTTP status codes.
"""

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import JSONResponse

from app.controllers import scheduling as ctrl
from app.schemas.scheduling import (
    BookRequest,
    BookResponse,
    ConflictResponse,
    FreeSlotsRequest,
    FreeSlotsResponse,
)

router = APIRouter(prefix="/v1/scheduling", tags=["scheduling"])


@router.post("/free-slots", response_model=FreeSlotsResponse)
def free_slots(req: FreeSlotsRequest) -> FreeSlotsResponse:
    slots = ctrl.compute_free_slots(req)
    return FreeSlotsResponse(teacher_id=req.teacher_id, slots=slots, count=len(slots))


@router.post(
    "/bookings",
    response_model=BookResponse,
    responses={409: {"model": ConflictResponse}},
)
def create_booking(req: BookRequest, response: Response) -> BookResponse | JSONResponse:
    try:
        result = ctrl.book_slot(req.teacher_id, req.start)
    except ctrl.SlotNotBookableError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ctrl.SlotTakenError as exc:
        body = ConflictResponse(detail=str(exc), next_available=exc.next_available)
        return JSONResponse(status_code=409, content=body.model_dump(mode="json"))

    # 201 for a fresh booking, 200 for an idempotent replay of an existing one.
    response.status_code = 201 if result.status == "booked" else 200
    return result
