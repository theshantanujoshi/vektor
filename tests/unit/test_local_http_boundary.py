import asyncio

import pytest


@pytest.mark.parametrize(
    ("host", "origin", "method", "expected"),
    [
        ("127.0.0.1:8420", None, "POST", 204),
        ("localhost:8420", "http://localhost:8420", "POST", 204),
        ("127.0.0.1:8420", "http://localhost:5173", "POST", 204),
        ("[::1]:8420", "http://[::1]:8420", "POST", 204),
        ("evil.example:8420", None, "GET", 400),
        ("127.0.0.1:8420", "https://evil.example", "POST", 403),
        ("127.0.0.1:8420", "null", "POST", 403),
        ("127.0.0.1:8420", "http://127.0.0.1:8420@evil.example", "POST", 403),
        ("127.0.0.1:8420", "http://127.0.0.1:9999", "DELETE", 403),
    ],
)
def test_boundary_rejects_before_reading_body(host, origin, method, expected):
    from vektor.web.security import LocalRequestBoundary

    messages = []
    reached = []

    async def receive():
        raise AssertionError("Request body must not be read by the boundary")

    async def send(message):
        messages.append(message)

    async def app(scope, receive, send):
        reached.append(True)
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    headers = [(b"host", host.encode())]
    if origin:
        headers.append((b"origin", origin.encode()))
    asyncio.run(
        LocalRequestBoundary(app)(
            {"type": "http", "method": method, "headers": headers, "scheme": "http"},
            receive,
            send,
        )
    )
    assert messages[0]["status"] == expected
    assert bool(reached) == (expected == 204)
