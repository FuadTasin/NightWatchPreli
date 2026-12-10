from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.modules.decide.service import handle_decide

router = APIRouter()


@router.post("/decide")
async def decide(request: Request) -> JSONResponse:
    raw_body = await request.body()
    status_code, body = await handle_decide(raw_body)
    return JSONResponse(status_code=status_code, content=body)