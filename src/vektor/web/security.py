"""Reject DNS rebinding and cross-origin writes before parsing request bodies."""

from urllib.parse import urlsplit

from starlette.responses import JSONResponse


def _origin(value: str) -> tuple[str, str, int] | None:
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            return None
        return (
            parsed.scheme,
            parsed.hostname.lower(),
            parsed.port or (443 if parsed.scheme == "https" else 80),
        )
    except ValueError:
        return None


class LocalRequestBoundary:
    """Loopback Host allowlist plus same-origin/local Vite write guard.

    Non-browser local clients may omit Origin. This is not authentication against
    other processes on the same machine; the dashboard remains a local service.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        hosts = [v.decode("latin1") for k, v in scope["headers"] if k.lower() == b"host"]
        target = _origin(f"{scope.get('scheme', 'http')}://{hosts[0]}") if len(hosts) == 1 else None
        if target is None or target[1] not in {"127.0.0.1", "localhost", "::1"}:
            return await JSONResponse({"error": {"code": "UNTRUSTED_HOST"}}, status_code=400)(
                scope, receive, send
            )
        if scope["method"] not in {"GET", "HEAD", "OPTIONS"}:
            origins = [v.decode("latin1") for k, v in scope["headers"] if k.lower() == b"origin"]
            fetch_sites = [v for k, v in scope["headers"] if k.lower() == b"sec-fetch-site"]
            trusted = {target, ("http", "127.0.0.1", 5173), ("http", "localhost", 5173)}
            if (
                len(origins) > 1
                or (origins and _origin(origins[0]) not in trusted)
                or (not origins and b"cross-site" in fetch_sites)
            ):
                return await JSONResponse({"error": {"code": "UNTRUSTED_ORIGIN"}}, status_code=403)(
                    scope, receive, send
                )
        await self.app(scope, receive, send)
