from fastapi import FastAPI

from app.core.exceptions import register_exception_handlers
from app.modules.decide.routes import router as decide_router
from app.modules.health.routes import router as health_router

app = FastAPI(title="Night Watch")

register_exception_handlers(app)
app.include_router(health_router)
app.include_router(decide_router)