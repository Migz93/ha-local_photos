"""Transport for the development Home Assistant instance.

Wraps the REST API and the WebSocket API behind one object so the commands can
stay declarative. Every failure is turned into `HaError` carrying the process
exit code the caller should use, so no command has to think about aiohttp.
"""

import asyncio
from ipaddress import IPv6Address, ip_address
import json
import os
import socket
from typing import TYPE_CHECKING, Any, Self

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from yarl import URL

from .instance import CONFIG_DIR, LOCK_FILE, develop_run, is_unlinked_checkout_path, run_state

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from aiohttp.connector import Connection
    from aiohttp.tracing import Trace

try:
    import psutil
except ImportError:
    psutil = None

# Exit codes — see the module docstring of ha_cli/__main__.py.
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_UNREACHABLE = 2
EXIT_AUTH = 3

TOKEN_FILE = CONFIG_DIR / ".storage" / "dev_access_token"
DEFAULT_URL = "http://127.0.0.1:8123"
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_UNREACHABLE_HINT = "Home Assistant is not reachable at {url} — start it with ./script/develop"
_NO_TOKEN_HINT = (
    "no development token yet — restart Home Assistant with ./script/develop, which mints it; with HA_DEV_USER=0 "
    "complete the onboarding in the browser first"
)
_REMOTE_NEEDS_TOKEN_HINT = (
    "{url} is not this machine, so the development token is not sent there — set HA_TOKEN to a long-lived access "
    "token of that instance"
)
_BAD_TOKEN_HINT = (
    "the development token was rejected — rotate it with `script/ha token --rotate` (Home Assistant stopped)"
)
_OTHER_INSTANCE_HINT = (
    "this checkout's Home Assistant is not running, and what answers at {url} rejected its token — start it with "
    "./script/develop"
)
_REMOTE_UNREACHABLE_HINT = "Home Assistant is not reachable at {url} — check HA_URL or --url"
_EXPLICIT_TOKEN_HINT = "{url} rejected the token — check HA_TOKEN for the selected instance"


class HaError(Exception):
    """A failure that should end the process with a specific exit code."""

    def __init__(self, message: str, code: int = EXIT_ERROR, status: int | None = None) -> None:
        """Store the message, the exit code, and the HTTP status if there was one."""
        super().__init__(message)
        self.code = code
        self.status = status


def default_url() -> str | None:
    """Use the recorded development port only with the checkout-owned seeded token."""
    if "HA_URL" in os.environ:
        return os.environ["HA_URL"]
    if os.environ.get("HA_TOKEN"):
        return None
    port = develop_run().get("port")
    return f"http://127.0.0.1:{port}" if type(port) is int and 0 < port < 65536 else DEFAULT_URL


def unreachable(url: str) -> HaError:
    """Explain a failed connection: script/develop only helps with an instance on this machine."""
    hint = _UNREACHABLE_HINT if _is_local(url) else _REMOTE_UNREACHABLE_HINT
    return HaError(hint.format(url=display_origin(url)), EXIT_UNREACHABLE)


def rejected_token(url: str, *, seeded_token: bool) -> HaError:
    """Suggest a remedy based on which credential was rejected."""
    if not seeded_token:
        hint = _EXPLICIT_TOKEN_HINT
    elif run_state().running:
        hint = _BAD_TOKEN_HINT
    else:
        hint = _OTHER_INSTANCE_HINT
    return HaError(hint.format(url=display_origin(url)), EXIT_AUTH)


def _parse_url(url: str) -> URL:
    try:
        return URL(url)
    except ValueError as err:
        raise HaError("Invalid Home Assistant URL — check HA_URL or --url") from err


def display_origin(url: str) -> str:
    """Identify the endpoint without printing URL credentials, paths, or query values."""
    target = _parse_url(url)
    if target.raw_host and target.scheme in {"http", "https", "ws", "wss"}:
        return str(target.origin())
    return "the configured URL"


def _is_local(url: str) -> bool:
    # yarl is what aiohttp connects with; another parser could disagree with it about the host.
    return _parse_url(url).host in LOCAL_HOSTS


def read_token(url: str) -> tuple[str, bool]:
    """Return the token and whether it was read from this checkout's token file."""
    if token := os.environ.get("HA_TOKEN"):
        return token.strip(), False
    if not _is_local(url):
        raise HaError(_REMOTE_NEEDS_TOKEN_HINT.format(url=display_origin(url)), EXIT_AUTH)
    return _read_dev_token(), True


def _read_dev_token() -> str:
    if not is_unlinked_checkout_path(TOKEN_FILE):
        raise HaError("The development token needs checkout-owned storage — set HA_TOKEN", EXIT_AUTH)
    if not TOKEN_FILE.is_file():
        raise HaError(_NO_TOKEN_HINT, EXIT_AUTH)
    try:
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as err:
        raise HaError(
            "Cannot read the development token — set HA_TOKEN or recreate the local token", EXIT_AUTH
        ) from err
    if not token:
        raise HaError(_NO_TOKEN_HINT, EXIT_AUTH)
    return token


def _tcp_endpoint(address: tuple[str, int] | tuple[str, int, int, int]) -> tuple[str, int]:
    """Normalize IPv4-mapped addresses when comparing the two ends of one socket."""
    ip = ip_address(address[0])
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return str(ip), address[1]


def _owns_connection(pid: int, start_time: float, peer: tuple[str, int], client: tuple[str, int]) -> bool:
    """Check the exact accepted connection, rather than the listening port."""
    if psutil is None:
        return False
    try:
        process = psutil.Process(pid)
        if process.create_time() > start_time:
            return False
        return any(
            connection.status == psutil.CONN_ESTABLISHED
            and connection.laddr
            and connection.raddr
            and _tcp_endpoint(connection.laddr) == peer
            and _tcp_endpoint(connection.raddr) == client
            for connection in process.net_connections(kind="tcp")
        )
    except (PermissionError, psutil.AccessDenied) as err:
        raise HaError("Cannot verify the development socket with this account — set HA_TOKEN", EXIT_AUTH) from err
    except OSError, psutil.Error:
        return False


class _LocalResolver(AbstractResolver):
    """Resolve localhost without DNS while preserving its name for HTTP and TLS."""

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        if host != "localhost":
            raise OSError("Only localhost can use the development resolver")
        return [
            ResolveResult(
                hostname=host,
                host=address,
                port=port,
                family=address_family,
                proto=socket.IPPROTO_TCP,
                flags=socket.AI_NUMERICHOST,
            )
            for address_family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1"))
            if family in {socket.AF_UNSPEC, address_family}
        ]

    async def close(self) -> None:
        """The resolver owns no external resources."""


class _DevelopmentConnector(aiohttp.TCPConnector):
    """Authenticate only after the actual peer socket has been identified."""

    def __init__(self, request_timeout: float | None) -> None:
        """Use the selected CLI timeout for WebSocket establishment as well as REST."""
        super().__init__(resolver=_LocalResolver())
        self._request_timeout = request_timeout

    async def connect(
        self, req: aiohttp.ClientRequest, traces: list[Trace], timeout: aiohttp.ClientTimeout
    ) -> Connection:
        """Verify the endpoint before aiohttp sends headers or WebSocket credentials."""
        if not is_unlinked_checkout_path(LOCK_FILE) or not is_unlinked_checkout_path(TOKEN_FILE):
            raise HaError("The development connection needs checkout-owned configuration — set HA_TOKEN", EXIT_AUTH)
        state = run_state()
        if not state.running or state.pid is None or state.pid <= 1 or state.started is None:
            raise unreachable(str(req.url))
        if psutil is None:
            raise HaError("Cannot verify the local development connection without psutil — set HA_TOKEN", EXIT_AUTH)

        budget = min(
            (
                value
                for value in (self._request_timeout, timeout.total, timeout.connect)
                if value is not None and value > 0
            ),
            default=10.0,
        )
        connection: Connection | None = None
        try:
            async with asyncio.timeout(budget):
                connection = await super().connect(req, traces, timeout)
                transport = connection.transport
                peer_address = transport.get_extra_info("peername") if transport is not None else None
                client_address = transport.get_extra_info("sockname") if transport is not None else None
                peer = _tcp_endpoint(peer_address) if peer_address else None
                if peer is not None and client_address and ip_address(peer[0]).is_loopback:
                    client = _tcp_endpoint(client_address)
                    # A completed TCP handshake can still be waiting in the server's accept queue.
                    while not await asyncio.to_thread(
                        _owns_connection, state.pid, state.started.timestamp(), peer, client
                    ):
                        await asyncio.sleep(0.05)
                    return connection
        except TimeoutError as err:
            if connection is not None:
                connection.close()
            raise unreachable(str(req.url)) from err
        except BaseException:
            if connection is not None:
                connection.close()
            raise

        if connection is not None:
            connection.close()
        raise HaError("Cannot identify the local development connection — set HA_TOKEN", EXIT_AUTH)


async def _reject_dev_token_redirect(
    _session: aiohttp.ClientSession, _context: object, params: aiohttp.TraceRequestRedirectParams
) -> None:
    """Keep implicit development credentials on the explicitly selected local endpoint."""
    params.response.close()
    raise HaError(
        "Home Assistant redirected a request with the local development token — check HA_URL or --url", EXIT_AUTH
    )


class HaClient:
    """REST and WebSocket access to one Home Assistant instance."""

    def __init__(self, url: str, token: str, timeout: float, *, seeded_token: bool = False) -> None:
        """Configure the client without opening any connection yet."""
        target = _parse_url(url)
        if target.scheme not in {"http", "https"} or not target.raw_host:
            raise HaError("Home Assistant URL needs an HTTP or HTTPS host — check HA_URL or --url")
        self.url = str(target).rstrip("/")
        self._token = token
        self._seeded_token = seeded_token
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._ws_timeout = timeout if timeout > 0 else None
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._ws_id = 0

    @property
    def uses_dev_token(self) -> bool:
        """Whether requests carry the token seeded into this checkout's config/.storage.

        Only an instance holding a copy of that storage accepts it.
        """
        if not self._seeded_token:
            return False
        try:
            return self._token == _read_dev_token()
        except HaError:
            return False

    async def __aenter__(self) -> Self:
        """Open the HTTP session.

        No session-wide timeout: it would also bound the WebSocket connection,
        and `ha watch` deliberately holds one open for longer than any request.
        The timeout is applied per REST call instead.
        """
        trace_configs: list[aiohttp.TraceConfig] = []
        connector = None
        if self._seeded_token:
            if not _is_local(self.url):
                raise HaError(_REMOTE_NEEDS_TOKEN_HINT.format(url=display_origin(self.url)), EXIT_AUTH)
            connector = _DevelopmentConnector(self._timeout.total)
            trace = aiohttp.TraceConfig()
            # Website redirects are normally followed before the WebSocket's auth message is sent.
            trace.on_request_redirect.append(_reject_dev_token_redirect)
            trace_configs.append(trace)
        self._session = aiohttp.ClientSession(
            headers={"Authorization": f"Bearer {self._token}"}, connector=connector, trace_configs=trace_configs
        )
        return self

    async def __aexit__(self, *_exc: object) -> None:
        """Close the WebSocket and the HTTP session."""
        if self._ws is not None and not self._ws.closed:
            await self._ws.close()
        if self._session is not None:
            await self._session.close()

    @property
    def session(self) -> aiohttp.ClientSession:
        """Return the open session, or fail loudly if used outside the context."""
        if self._session is None:
            raise HaError("HaClient used outside its async context")
        return self._session

    async def rest(
        self,
        method: str,
        path: str,
        *,
        payload: Any = None,
        params: dict[str, str] | None = None,
        as_text: bool = False,
    ) -> Any:
        """Call a REST endpoint and return the decoded body.

        Args:
            as_text: return the raw body instead of parsing it as JSON, for the
                endpoints that answer in plain text (`/api/template`) or serve a
                file (`/api/error_log`).
        """
        try:
            async with self.session.request(
                method,
                f"{self.url}{path}",
                json=payload,
                params=params,
                timeout=self._timeout,
            ) as response:
                body = await response.text()
                if response.status in (401, 403):
                    raise rejected_token(self.url, seeded_token=self._seeded_token)
                if response.status == 404:
                    raise HaError(f"not found: {path}", status=404)
                if response.status >= 400:
                    raise HaError(
                        f"Home Assistant returned {response.status}: {body.strip()}",
                        status=response.status,
                    )
                if as_text:
                    return body
                return json.loads(body) if body else None
        except aiohttp.ClientConnectionError as err:
            raise unreachable(self.url) from err
        except TimeoutError as err:
            raise HaError(f"timed out talking to {display_origin(self.url)}", EXIT_UNREACHABLE) from err

    async def _connect_ws(self) -> aiohttp.ClientWebSocketResponse:
        """Open and authenticate a WebSocket connection, reusing an open one."""
        if self._ws is not None and not self._ws.closed:
            return self._ws
        ws_url = f"{self.url.replace('http', 'ws', 1)}/api/websocket"
        try:
            async with asyncio.timeout(self._ws_timeout):
                ws = await self.session.ws_connect(ws_url)
                # auth_required -> auth -> auth_ok, per homeassistant/components/websocket_api/auth.py
                await ws.receive_json()
                await ws.send_json({"type": "auth", "access_token": self._token})
                result = await ws.receive_json()
        except TimeoutError as err:
            await self.session.close()
            raise HaError(f"timed out opening the WebSocket at {display_origin(self.url)}", EXIT_UNREACHABLE) from err
        except aiohttp.ClientConnectionError as err:
            raise unreachable(self.url) from err
        if result.get("type") != "auth_ok":
            await self.session.close()
            raise rejected_token(self.url, seeded_token=self._seeded_token)
        self._ws = ws
        return ws

    async def ws(self, command: str, **payload: Any) -> Any:
        """Send one WebSocket command and return its result."""
        ws = await self._connect_ws()
        self._ws_id += 1
        message_id = self._ws_id
        try:
            async with asyncio.timeout(self._ws_timeout):
                await ws.send_json({"id": message_id, "type": command, **payload})
                while True:
                    message = await ws.receive_json()
                    if message.get("id") != message_id or message.get("type") != "result":
                        continue
                    if not message.get("success"):
                        error = message.get("error", {})
                        raise HaError(f"{command}: {error.get('message', error)}")
                    return message.get("result")
        except TimeoutError as err:
            await self.session.close()
            raise HaError(f"timed out waiting for {command} at {display_origin(self.url)}", EXIT_UNREACHABLE) from err

    async def ws_events(self, command: str, seconds: float, **payload: Any) -> AsyncIterator[dict[str, Any]]:
        """Subscribe to a WebSocket stream and yield events until seconds elapse."""
        ws = await self._connect_ws()
        self._ws_id += 1
        message_id = self._ws_id
        await ws.send_json({"id": message_id, "type": command, **payload})

        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        while (remaining := deadline - loop.time()) > 0:
            try:
                message = await asyncio.wait_for(ws.receive_json(), timeout=remaining)
            except TimeoutError, TypeError:
                return
            if message.get("id") != message_id:
                continue
            if message.get("type") == "result" and not message.get("success"):
                error = message.get("error", {})
                raise HaError(f"{command}: {error.get('message', error)}")
            if message.get("type") == "event":
                yield message["event"]
