"""Calls to addresses that a page, a model or a stranger chose.

They may lead anywhere on the internet, but never into this computer or the network around it:
a page could ask the model to read http://192.168.1.1/, and hosted Podium stands next to its database.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Iterable

import httpcore2
import httpx2


class PrivateAddress(httpx2.RequestError):
    """The address is inside the network. The text is for the person or the model."""


def is_public(address: str) -> bool:
    """Whether an IP address belongs to the internet, also when it hides an IPv4 address."""
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and (inside := ip.ipv4_mapped or ip.sixtofour):
        ip = inside
    return ip.is_global and not ip.is_multicast


def public_client(**options) -> httpx2.AsyncClient:
    """Takes the options of httpx2.AsyncClient. Every redirect is checked as well.

    Behind a proxy from the environment only the proxy looks names up, so there only addresses
    written as numbers can be refused.
    """
    limits = options.pop("limits", httpx2.Limits(max_connections=20, keepalive_expiry=30))
    return httpx2.AsyncClient(
        transport=_PublicTransport(limits), event_hooks={"request": [_refuse_private_numbers]}, **options
    )


async def _refuse_private_numbers(request: httpx2.Request) -> None:
    host = request.url.host.rstrip(".")
    try:
        public = is_public(host)
    except ValueError:  # a name
        public = host != "localhost" and not host.endswith(".localhost")
    if not public:
        raise _refusal(host)


def _refusal(host: str) -> PrivateAddress:
    return PrivateAddress(f"{host} is inside the private network, so Podium does not open it.")


class _PublicTransport(httpx2.AsyncHTTPTransport):
    def __init__(self, limits: httpx2.Limits):
        super().__init__(limits=limits)
        self._pool = httpcore2.AsyncConnectionPool(
            ssl_context=httpx2.create_ssl_context(),
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            network_backend=_PublicNetwork(),
        )


class _PublicNetwork(httpcore2.AnyIOBackend):
    """Looks a name up once and connects to exactly the address it checked.

    Checking first and connecting by name afterwards would let a hostile name server give a
    different answer the second time.
    """

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109  (httpcore2 calls it this way)
        local_address: str | None = None,
        socket_options: Iterable | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        try:
            found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as error:
            raise httpcore2.ConnectError(f"{host} was not found") from error
        addresses = [entry[4][0] for entry in found if is_public(entry[4][0])]
        if not addresses:
            raise _refusal(host)
        for last, address in enumerate(addresses, start=1):
            try:
                return await super().connect_tcp(address, port, timeout, local_address, socket_options)
            except (httpcore2.ConnectError, httpcore2.ConnectTimeout):
                if last == len(addresses):
                    raise
        raise AssertionError("there was at least one address")
