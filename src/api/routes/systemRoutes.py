from fastapi import APIRouter, Request, Depends
from core.iControllers.iSystemController import ISystemController
from core.dtos.baseDtos import BaseResponseDto


def create_system_public_router(controller_provider):
    # Plain route on purpose: CustomRoute caches every GET in Redis, and health checks
    # poll every few seconds, so a Redis failure would add a log row on each poll.
    router = APIRouter(prefix="/system", tags=["Public System"])

    def _get_controller() -> ISystemController:
        return controller_provider()

    @router.get(
        "/health",
        dependencies=[],
        response_model=BaseResponseDto,
        status_code=200,
        summary="Health Check",
        description="Check the health of the system",
    )
    async def health_check(
        request: Request,
        controller: ISystemController = Depends(_get_controller),
    ):
        return await controller.health_check(request)

    return router
