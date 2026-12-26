"""Public liveness check for deployment monitors."""

from fastapi import APIRouter, Response

router = APIRouter(prefix="/smoke-test", include_in_schema=False)


@router.get("")
def smoke_test(response: Response) -> dict[str, str]:
    """Check HTTP availability without probing databases or exposing settings."""
    response.headers["Cache-Control"] = "no-store"
    return {"app": "ok"}
