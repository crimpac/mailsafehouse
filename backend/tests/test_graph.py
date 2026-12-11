import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from mailsafehouse.graph import DeltaExpiredError, GraphClient, GraphError
from mailsafehouse.graph.auth import CertificateCredential, StaticToken
from mailsafehouse.graph.client import GRAPH_V1, BatchRequest


class CountingToken(StaticToken):
    def __init__(self) -> None:
        super().__init__("t1")
        self.refreshes = 0

    async def get_token(self, *, force_refresh: bool = False) -> str:
        if force_refresh:
            self.refreshes += 1
            return "t2"
        return "t1"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []

    async def fake_sleep(delay: float) -> None:
        slept.append(delay)

    monkeypatch.setattr("mailsafehouse.graph.client.asyncio.sleep", fake_sleep)
    return slept


def client(**kw) -> GraphClient:  # type: ignore[no-untyped-def]
    return GraphClient(StaticToken("tok"), **kw)


@respx.mock
async def test_get_json_sends_bearer() -> None:
    route = respx.get(f"{GRAPH_V1}/me").respond(json={"id": "1"})
    async with client() as g:
        assert await g.get_json("/me") == {"id": "1"}
    assert route.calls[0].request.headers["Authorization"] == "Bearer tok"
    assert "Mail Safehouse" in route.calls[0].request.headers["User-Agent"]


@respx.mock
async def test_retry_after_honoured(no_sleep: list[float]) -> None:
    respx.get(f"{GRAPH_V1}/users").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(503),
            httpx.Response(200, json={"value": []}),
        ]
    )
    async with client() as g:
        await g.get_json("/users")
    assert no_sleep[0] == 7.0
    assert len(no_sleep) >= 2


@respx.mock
async def test_gives_up_after_max_retries() -> None:
    respx.get(f"{GRAPH_V1}/users").respond(503)
    async with client(max_retries=2) as g:
        with pytest.raises(GraphError) as ei:
            await g.get_json("/users")
    assert ei.value.status == 503


@respx.mock
async def test_401_refreshes_token_once() -> None:
    tokens = CountingToken()
    route = respx.get(f"{GRAPH_V1}/me").mock(
        side_effect=[httpx.Response(401), httpx.Response(200, json={})]
    )
    async with GraphClient(tokens) as g:
        await g.get_json("/me")
    assert tokens.refreshes == 1
    assert route.calls[1].request.headers["Authorization"] == "Bearer t2"


@respx.mock
async def test_error_parsing() -> None:
    respx.get(f"{GRAPH_V1}/users/x").respond(
        404,
        json={"error": {"code": "Request_ResourceNotFound", "message": "nope"}},
        headers={"request-id": "abc"},
    )
    async with client() as g:
        with pytest.raises(GraphError) as ei:
            await g.get_json("/users/x")
    assert (ei.value.code, ei.value.request_id) == ("Request_ResourceNotFound", "abc")


@respx.mock
async def test_paginate_follows_next_link() -> None:
    # More specific route first: respx matches routes in the order added.
    respx.get(f"{GRAPH_V1}/users", params={"$skiptoken": "2"}).respond(json={"value": [{"id": 2}]})
    respx.get(f"{GRAPH_V1}/users").respond(
        json={"value": [{"id": 1}], "@odata.nextLink": f"{GRAPH_V1}/users?$skiptoken=2"}
    )
    async with client() as g:
        ids = [u["id"] async for u in g.paginate("/users")]
    assert ids == [1, 2]


@respx.mock
async def test_delta_pages_and_link() -> None:
    respx.get(f"{GRAPH_V1}/users/delta", params={"$skiptoken": "x"}).respond(
        json={"value": [{"id": "b", "@removed": {"reason": "deleted"}}], "@odata.deltaLink": "DL"}
    )
    respx.get(f"{GRAPH_V1}/users/delta").respond(
        json={
            "value": [{"id": "a"}],
            "@odata.nextLink": "https://graph.microsoft.com/v1.0/users/delta?$skiptoken=x",
        }
    )
    async with client() as g:
        pages = [p async for p in g.delta("/users/delta")]
    assert [len(p.items) for p in pages] == [1, 1]
    assert pages[0].delta_link is None and pages[1].delta_link == "DL"


@respx.mock
async def test_delta_expired() -> None:
    respx.get("https://graph.microsoft.com/v1.0/users/delta?$deltatoken=old").respond(
        410, json={"error": {"code": "SyncStateNotFound", "message": "expired"}}
    )
    async with client() as g:
        with pytest.raises(DeltaExpiredError):
            async for _ in g.delta(
                "/users/delta",
                delta_link="https://graph.microsoft.com/v1.0/users/delta?$deltatoken=old",
            ):
                pass


@respx.mock
async def test_batch_splits_and_retries_throttled() -> None:
    calls: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        ids = [r["id"] for r in json.loads(request.content)["requests"]]
        calls.append(ids)
        throttle_first = len(calls) == 1
        return httpx.Response(
            200,
            json={
                "responses": [
                    {
                        "id": i,
                        "status": 429 if (throttle_first and i == "0") else 200,
                        "headers": {"Retry-After": "1"},
                        "body": {"n": i},
                    }
                    for i in ids
                ]
            },
        )

    respx.post(f"{GRAPH_V1}/$batch").mock(side_effect=handler)
    reqs = [BatchRequest(str(i), "GET", f"/users/{i}") for i in range(25)]
    async with client() as g:
        out = await g.batch(reqs)
    assert [len(c) for c in calls] == [20, 5, 1]  # 20 + 5, then the throttled one
    assert [r.id for r in out] == [str(i) for i in range(25)]
    assert all(r.status == 200 for r in out)


@respx.mock
async def test_stream() -> None:
    respx.get(f"{GRAPH_V1}/me/messages/1/$value").respond(content=b"x" * 3000)
    async with client() as g:
        data = b"".join([c async for c in g.stream("/me/messages/1/$value", chunk_size=1000)])
    assert data == b"x" * 3000


def _self_signed() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return key_pem, cert.public_bytes(serialization.Encoding.PEM).decode()


def test_certificate_credential_is_offline_until_used(monkeypatch: pytest.MonkeyPatch) -> None:
    import msal

    def boom(*a: object, **k: object) -> None:
        raise AssertionError("MSAL must not be created at construction time")

    monkeypatch.setattr(msal, "ConfidentialClientApplication", boom)
    key_pem, cert_pem = _self_signed()
    cred = CertificateCredential(
        "00000000-0000-0000-0000-000000000001", "client", key_pem, cert_pem
    )
    assert len(cred.thumbprint) == 40


async def test_certificate_credential_wraps_msal_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    import msal

    from mailsafehouse.graph.auth import AuthError

    class Failing:
        def __init__(self, *a: object, **k: object) -> None:
            raise ValueError("OIDC Discovery failed")

    monkeypatch.setattr(msal, "ConfidentialClientApplication", Failing)
    key_pem, cert_pem = _self_signed()
    cred = CertificateCredential("t", "client", key_pem, cert_pem)
    with pytest.raises(AuthError, match="Discovery"):
        await cred.get_token()


async def test_certificate_credential_force_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """force_refresh drops MSAL's cached token instead of passing the flag MSAL rejects."""
    from mailsafehouse.graph import auth
    from mailsafehouse.setup.certs import new_certificate

    calls: list[str] = []

    class FakeApp:
        def __init__(self, *a: object, **kw: object) -> None:
            pass

        def acquire_token_for_client(self, scopes: list[str], **kw: object) -> dict[str, object]:
            if "force_refresh" in kw:
                raise ValueError("Historically, this method does not support force_refresh")
            calls.append("acquire")
            return {"access_token": f"t{calls.count('acquire')}"}

        def remove_tokens_for_client(self) -> None:
            calls.append("remove")

    monkeypatch.setattr(auth.msal, "ConfidentialClientApplication", FakeApp)
    cert = new_certificate("test")
    cred = auth.CertificateCredential("tid", "cid", cert.private_key_pem, cert.certificate_pem)
    assert await cred.get_token() == "t1"
    assert await cred.get_token(force_refresh=True) == "t2"
    assert calls == ["acquire", "remove", "acquire"]


@respx.mock
async def test_writes_are_not_repeated_when_they_may_have_happened() -> None:
    url = "https://outlook.office.com/api/import?token=SECRET"
    route = respx.post(url).mock(
        side_effect=[httpx.ReadTimeout("lost"), httpx.Response(200, json={})]
    )
    async with client() as g:
        with pytest.raises(httpx.ReadTimeout):
            await g.request("POST", url, json={}, authenticate=False, idempotent=False)
    assert route.call_count == 1
    # Certainly not sent, or throttled: retried.
    route.mock(
        side_effect=[
            httpx.ConnectError("refused"),
            httpx.Response(429, headers={"Retry-After": "1"}),
            httpx.Response(500),
        ]
    )
    async with client() as g:
        with pytest.raises(GraphError) as ei:
            await g.request("POST", url, json={}, authenticate=False, idempotent=False)
    assert ei.value.status == 500 and route.call_count == 4
    # Reads are retried after a lost response as before.
    reads = respx.get(f"{GRAPH_V1}/me").mock(
        side_effect=[httpx.ReadTimeout("lost"), httpx.Response(200, json={})]
    )
    async with client() as g:
        await g.get_json("/me")
    assert reads.call_count == 2


@respx.mock
async def test_pre_authenticated_urls_are_not_logged() -> None:
    from structlog.testing import capture_logs

    url = "https://outlook.office.com/api/Mailboxes('SECRET1')/import?authtoken=SECRET2"
    respx.post(url).mock(side_effect=[httpx.Response(503), httpx.Response(400, json={})])
    respx.get(f"{GRAPH_V1}/me").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={})]
    )
    with capture_logs() as logs:
        async with client() as g:
            with pytest.raises(GraphError):
                await g.request("POST", url, json={}, authenticate=False, idempotent=False)
            await g.get_json("/me", params={"$filter": "x eq 'SECRET3'"})
    assert {e["event"] for e in logs} >= {"graph.retry", "graph.error"}
    assert "outlook.office.com" in repr(logs) and "SECRET" not in repr(logs)


def test_httpx_request_logging_is_off() -> None:
    import logging

    import structlog

    from mailsafehouse.core.logging import configure_logging

    root = logging.getLogger()
    handlers, level, config = root.handlers[:], root.level, structlog.get_config()
    try:
        configure_logging("DEBUG")
        assert logging.getLogger("httpx").level >= logging.WARNING
        assert logging.getLogger("httpcore").level >= logging.WARNING
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
        structlog.configure(**config)
