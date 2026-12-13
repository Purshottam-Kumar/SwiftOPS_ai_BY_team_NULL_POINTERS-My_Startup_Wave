from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.simulation_jobs import SimulationJobManager


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    simulation_jobs = SimulationJobManager()
    application.state.simulation_jobs = simulation_jobs
    try:
        yield
    finally:
        simulation_jobs.shutdown()


app = FastAPI(title="SwiftOps AI", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router, prefix="/api")
