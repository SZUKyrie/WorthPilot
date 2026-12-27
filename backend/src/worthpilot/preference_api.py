from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from worthpilot.preferences import (
    MAX_EXPECTED_REVISION,
    PreferenceConflict,
    PreferenceSnapshot,
    PreferenceStorageError,
    PreferenceStore,
    PreferenceUpdate,
)


class _PreferenceRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def preference_handler(request: Request):
            allowed_query = {"expected_revision"} if request.method == "DELETE" else set()
            if any(key not in allowed_query for key in request.query_params) or any(
                len(request.query_params.getlist(key)) != 1 for key in allowed_query
            ):
                raise HTTPException(422, detail={"code": "invalid_preference_request"})
            if request.method in {"GET", "DELETE"} and await request.body():
                raise HTTPException(422, detail={"code": "invalid_preference_request"})
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, detail={"code": "invalid_preference_request"}) from None
            except PreferenceConflict:
                raise HTTPException(409, detail={"code": "preference_revision_conflict"}) from None
            except PreferenceStorageError:
                raise HTTPException(
                    503, detail={"code": "preference_storage_unavailable"}
                ) from None

        return preference_handler


PreferenceStoreSource = PreferenceStore | Callable[[Request], PreferenceStore]


def create_preference_router(store: PreferenceStoreSource) -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/preferences", tags=["preferences"], route_class=_PreferenceRoute
    )

    def resolve(request: Request) -> PreferenceStore:
        return store(request) if callable(store) else store

    @router.get("/laptop", response_model=PreferenceSnapshot)
    def get_preferences(request: Request) -> PreferenceSnapshot:
        return resolve(request).get()

    @router.put("/laptop", response_model=PreferenceSnapshot)
    def save_preferences(payload: PreferenceUpdate, request: Request) -> PreferenceSnapshot:
        return resolve(request).save(
            payload.preferences,
            expected_revision=payload.expected_revision,
            confirmed=payload.confirmed,
        )

    @router.delete("/laptop", response_model=PreferenceSnapshot)
    def delete_preferences(
        request: Request,
        expected_revision: Annotated[int, Query(ge=0, le=MAX_EXPECTED_REVISION)],
    ) -> PreferenceSnapshot:
        return resolve(request).delete(expected_revision=expected_revision)

    return router
