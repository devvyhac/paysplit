"""Route-enumeration security test (E01-REQ-10, E1-S5)."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from fastapi.routing import APIRoute
from tests.conftest import make_test_settings

from paysplit.main import create_app
from paysplit.modules.auth.dependencies import (
    PUBLIC_ROUTES,
    current_split_user,
    current_user,
    public_route,
    require_admin,
    require_verified_email,
)

_AUTH_DEPS: tuple[Callable[..., Any], ...] = (
    current_user,
    current_split_user,
    require_verified_email,
    require_admin,
)


def _collect_dependant_calls(dependant: Any) -> set[Callable[..., Any]]:
    calls: set[Callable[..., Any]] = set()
    if getattr(dependant, "call", None) is not None:
        calls.add(dependant.call)
    for sub in getattr(dependant, "dependencies", []):
        calls.update(_collect_dependant_calls(sub))
    return calls


def _iter_api_routes(app: Any) -> list[Any]:
    """Yield all direct APIRoutes and included-router route contexts."""
    collected: list[Any] = []
    for route in app.routes:
        if isinstance(route, APIRoute):
            collected.append(route)
        elif hasattr(route, "effective_candidates"):
            collected.extend(route.effective_candidates())
    return collected


def test_every_non_public_route_enforces_auth_dependency() -> None:
    app = create_app(make_test_settings())
    try:
        api_routes = _iter_api_routes(app)
        assert len(api_routes) >= 12

        for route in api_routes:
            dep_calls = _collect_dependant_calls(route.dependant)
            for method in route.methods or set():
                if method in {"HEAD", "OPTIONS"}:
                    continue
                route_key = (method, route.path)
                if route_key in PUBLIC_ROUTES:
                    assert public_route in dep_calls, (
                        f"Public route {route_key} is missing Depends(public_route)"
                    )
                else:
                    assert any(auth_dep in dep_calls for auth_dep in _AUTH_DEPS), (
                        f"Non-public route {route_key} lacks current_user, "
                        "require_verified_email, or require_admin"
                    )

        admin_routes = [r for r in api_routes if r.path.startswith("/api/v1/admin")]
        assert len(admin_routes) >= 1
        for route in admin_routes:
            dep_calls = _collect_dependant_calls(route.dependant)
            assert require_admin in dep_calls, (
                f"Admin route {route.path} must enforce require_admin"
            )
    finally:
        app.state.engine.dispose()


def test_webhook_routes_run_off_the_event_loop() -> None:
    """Their database work is synchronous, so FastAPI must run them in its thread pool."""
    app = create_app(make_test_settings())
    try:
        webhooks = [r for r in _iter_api_routes(app) if r.path.startswith("/api/v1/webhooks/")]
        assert len(webhooks) == 3
        for route in webhooks:
            assert not inspect.iscoroutinefunction(route.endpoint), route.path
    finally:
        app.state.engine.dispose()
