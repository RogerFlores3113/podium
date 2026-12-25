"""Addresses from strangers must not lead into the private network."""

import asyncio
import socket

import httpcore2
import httpx2
import pytest

from app.addresses import PrivateAddress, is_public, public_client


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def names(monkeypatch):
    """Lets a test decide what a name resolves to. Returns the table to fill in."""
    table = {}

    async def look_up(self, host, port, **_options):
        if host not in table:
            raise socket.gaierror("unknown")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in table[host]]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", look_up)
    return table


@pytest.fixture
async def web_server():
    """A real server on this computer, which nobody outside may reach."""
    hits = []

    async def answer(reader, writer):
        hits.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\nConnection: close\r\n\r\nsecret")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    async with server:
        yield server.sockets[0].getsockname()[1], hits


@pytest.mark.parametrize(
    "address", ["1.1.1.1", "140.82.121.4", "2606:4700::1111", "::ffff:1.1.1.1", "64:ff9b::1.1.1.1"]
)
def test_internet_addresses_are_public(address):
    assert is_public(address)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.3.4",
        "192.168.1.1",
        "169.254.169.254",  # where cloud servers hand out their own credentials
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fe80::1%eth0",
        "fd00::1",
        "::ffff:127.0.0.1",
        "2002:7f00:1::",
        "64:ff9b::169.254.169.254",  # networks without IPv4 write its addresses like this
        "64:ff9b::10.0.0.5",
        "::127.0.0.1",
        "::ffff:0:127.0.0.1",
        "fec0::1",
    ],
)
def test_addresses_inside_a_network_are_not_public(address):
    assert not is_public(address)


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "localhost", "localhost.", "app.localhost", "[::1]", "2130706433", "0x7f.1"]
)
async def test_every_way_to_write_this_computer_is_refused(web_server, host):
    port, hits = web_server
    async with public_client() as client:
        with pytest.raises(httpx2.HTTPError):
            await client.get(f"http://{host}:{port}/")
    assert hits == []


async def test_a_proxy_from_the_environment_is_not_used_because_it_would_look_names_up_unchecked(
    names, web_server, monkeypatch
):
    port, hits = web_server
    monkeypatch.setenv("ALL_PROXY", f"http://127.0.0.1:{port}")
    names["evil.example"] = ["10.0.0.5"]
    async with public_client() as client:
        with pytest.raises(PrivateAddress):
            await client.get("http://evil.example/")
    assert hits == []


async def test_a_name_that_points_inside_is_refused(names, web_server):
    port, hits = web_server
    names["evil.example"] = ["127.0.0.1"]
    async with public_client() as client:
        with pytest.raises(PrivateAddress, match=r"evil\.example is inside the private network"):
            await client.get(f"http://evil.example:{port}/")
    assert hits == []


async def test_only_the_public_addresses_of_a_name_are_tried(names, monkeypatch, web_server):
    port, hits = web_server
    names["mixed.example"] = ["10.0.0.1", "203.0.113.7", "127.0.0.1"]
    monkeypatch.setattr("app.addresses.is_public", lambda address: address == "127.0.0.1")  # stands in for the internet
    monkeypatch.setattr("app.addresses._refuse_private_numbers", lambda request: None)
    async with public_client() as client:
        client.event_hooks = {}
        answer = await client.get(f"http://mixed.example:{port}/")
    assert answer.text == "secret"
    assert b"Host: mixed.example" in hits[0]


async def test_a_redirect_into_the_network_is_refused(names, monkeypatch):
    async def redirect(_transport, request):
        return httpx2.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"}, request=request)

    monkeypatch.setattr("app.addresses._PublicTransport.handle_async_request", redirect)
    async with public_client(follow_redirects=True) as client:
        with pytest.raises(PrivateAddress, match=r"169\.254\.169\.254"):
            await client.get("http://page.example/")


async def test_a_name_with_many_dead_addresses_takes_no_longer_than_one(names, monkeypatch):
    names["slow.example"] = [f"8.8.8.{number}" for number in range(20)]
    tried = []

    async def connect(_network, host, _port, seconds, *_more):
        tried.append(host)
        await asyncio.sleep(seconds)
        raise httpcore2.ConnectTimeout

    monkeypatch.setattr(httpcore2.AnyIOBackend, "connect_tcp", connect)
    async with public_client(timeout=0.2) as client:
        async with asyncio.timeout(5):
            with pytest.raises(httpx2.ConnectTimeout):
                await client.get("http://slow.example/")
    assert len(tried) == 20


async def test_a_name_server_that_never_answers_ends_with_the_time_to_connect(monkeypatch):
    async def look_up(*_args, **_options):
        await asyncio.sleep(30)

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", look_up)
    async with public_client(timeout=0.05) as client:
        async with asyncio.timeout(5):
            with pytest.raises(httpx2.ConnectTimeout):
                await client.get("http://silent.example/")


async def test_an_unknown_name_is_an_ordinary_connection_error(names):
    async with public_client() as client:
        with pytest.raises(httpx2.ConnectError, match=r"nowhere\.example was not found"):
            await client.get("http://nowhere.example/")
