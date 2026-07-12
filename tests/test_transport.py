"""Loopback tests for the asynchronous UDP transport."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from custom_components.tfiac.api import UdpTfiacTransport

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

STATUS = Path("tests/fixtures/status.xml").read_bytes()


class _ResponseProtocol(asyncio.DatagramProtocol):
    """Record requests and answer them using a real loopback UDP socket."""

    def __init__(self, response: bytes, *, duplicate: bool = False) -> None:
        self.response = response
        self.duplicate = duplicate
        self.requests: list[bytes] = []
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        """Capture the transport supplied by asyncio."""
        assert isinstance(transport, asyncio.DatagramTransport)
        self.transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        """Answer each received request."""
        assert self.transport is not None
        self.requests.append(data)
        self.transport.sendto(self.response, addr)
        if self.duplicate:
            self.transport.sendto(self.response, addr)


@dataclass(slots=True)
class _LoopbackServer:
    """Resources owned by one loopback test server."""

    port: int
    protocol: _ResponseProtocol
    transport: asyncio.DatagramTransport


async def _start_server(response: bytes, *, duplicate: bool = False) -> _LoopbackServer:
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.create_datagram_endpoint(
        lambda: _ResponseProtocol(response, duplicate=duplicate),
        local_addr=("127.0.0.1", 0),
    )
    assert isinstance(transport, asyncio.DatagramTransport)
    assert isinstance(protocol, _ResponseProtocol)
    port = transport.get_extra_info("sockname")[1]
    return _LoopbackServer(port, protocol, transport)


@pytest.fixture
async def loopback_server(socket_enabled: None) -> AsyncIterator[_LoopbackServer]:
    """Serve the synthetic status response twice to exercise deduplication."""
    del socket_enabled
    server = await _start_server(STATUS, duplicate=True)
    yield server
    server.transport.close()


@pytest.fixture
async def invalid_loopback_server(
    socket_enabled: None,
) -> AsyncIterator[_LoopbackServer]:
    """Serve a packet that is not valid TFIAC XML."""
    del socket_enabled
    server = await _start_server(b"not xml")
    yield server
    server.transport.close()


async def test_scan_collects_and_deduplicates(
    loopback_server: _LoopbackServer,
) -> None:
    """Discovery retains only the first valid state for an identity."""
    transport = UdpTfiacTransport(port=loopback_server.port)
    devices = await transport.async_scan({IPv4Address("127.0.0.1")}, timeout=0.1)
    assert list(devices) == ["tac_test01"]
    assert devices["tac_test01"].host == "127.0.0.1"
    assert b"SyncStatusReq" in loopback_server.protocol.requests[0]


async def test_query_returns_confirmed_state(
    loopback_server: _LoopbackServer,
) -> None:
    """A unicast query returns the parsed state from the requested host."""
    transport = UdpTfiacTransport(port=loopback_server.port)
    state = await transport.async_query("127.0.0.1", timeout=0.1)
    assert state.name == "TAC_TEST01"


async def test_send_requires_acknowledgement(
    loopback_server: _LoopbackServer,
) -> None:
    """A command completes only after the target host answers."""
    transport = UdpTfiacTransport(port=loopback_server.port)
    payload = b"command"
    await transport.async_send("127.0.0.1", payload, timeout=0.1)
    assert loopback_server.protocol.requests[-1] == payload


async def test_scan_ignores_invalid_datagram(
    invalid_loopback_server: _LoopbackServer,
) -> None:
    """Noise on the discovery port does not fail the entire scan."""
    transport = UdpTfiacTransport(port=invalid_loopback_server.port)
    assert await transport.async_scan({IPv4Address("127.0.0.1")}, timeout=0.05) == {}


async def test_scan_without_broadcasts_returns_immediately() -> None:
    """No enabled IPv4 networks means no socket needs to be opened."""
    assert await UdpTfiacTransport().async_scan(set(), timeout=0.1) == {}
