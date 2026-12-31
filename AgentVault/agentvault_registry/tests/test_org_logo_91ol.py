"""91-OL (sessionlogs2026/orders_v0691/DESIGN_91OL.md, decisions 1 and 2): what a logo is, and the one read of a proposed one.

  judge           the upload's two checks, in one place: PNG or JPEG read from the bytes (an SVG named .png is refused), at most 256 KB
  fetch_proposed  the picture at a proposal's logo_url, read once through the outbound guard (site org_logo_proposal): a redirect is refused and
                  never followed, an inside address is refused before anything connects, a body over 256 KB is refused while it streams, and a
                  server that never ends is cut off at the time limit. Each refusal is one sentence that names the field.
  the upload      PUT /organizations/{id}/logo judges and writes through the same functions, with the answers it gave before

No test here touches the network: socket.getaddrinfo answers from a table, and the connection layer is an httpx.MockTransport.
"""
from __future__ import annotations

import asyncio
import socket

import httpx
import pytest

from agentvault_registry.services import org_logo

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 40
PNG2 = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x01" * 40
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 40
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
URL = "https://logo.example.org/mark.png"
ASKED = "logo.example.org/mark.png"
DNS = {"logo.example.org": ["93.184.216.34"], "inside.example.org": ["10.0.0.7"]}


@pytest.fixture(autouse=True)
def table_dns(monkeypatch):
    def getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        if host not in DNS:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port or 0)) for a in DNS[host]]
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


class Host:
    """The logo's host: counts what reaches it and answers each request with the next answer."""

    def __init__(self, *answers):
        self.seen = []
        self.answers = list(answers)
        self.transport = httpx.MockTransport(self)

    def __call__(self, request):
        self.seen.append(request.headers["host"] + request.url.path)    # the guard connects to the address it checked and names the host
        a = self.answers[min(len(self.seen), len(self.answers)) - 1]
        # a stream, as a server's answer is: unread until the registry reads it
        return a if isinstance(a, httpx.Response) else httpx.Response(200, stream=httpx.ByteStream(a), headers={"content-type": "image/png"})


def test_judge_takes_png_and_jpeg_and_names_what_does_not_fit():
    assert org_logo.judge(PNG)[0] == "image/png" and len(org_logo.judge(PNG)[1]) == 64
    assert org_logo.judge(JPEG)[0] == "image/jpeg"
    with pytest.raises(org_logo.LogoRefused) as e:
        org_logo.judge(SVG)                           # an SVG, whatever its name says: it can carry script
    assert e.value.status == 415 and "PNG or a JPEG" in e.value.sentence
    with pytest.raises(org_logo.LogoRefused) as e:
        org_logo.judge(PNG + b"\x00" * (300 * 1024))
    assert e.value.status == 413 and "256 KB" in e.value.sentence
    with pytest.raises(org_logo.LogoRefused):
        org_logo.judge(b"")


async def test_the_picture_is_read_once_and_the_bytes_are_what_the_host_answered_first():
    host = Host(PNG, PNG2)
    assert await org_logo.fetch_proposed(URL, inner=host.transport) == PNG
    assert host.seen == [ASKED]


async def test_a_redirect_is_refused_and_never_followed():
    host = Host(httpx.Response(302, headers={"location": "https://logo.example.org/other.png"}), PNG)
    with pytest.raises(org_logo.LogoRefused) as e:
        await org_logo.fetch_proposed(URL, inner=host.transport)
    assert "redirect" in e.value.sentence and "(logo_url)" in e.value.sentence
    assert host.seen == [ASKED], "the redirect's target was asked"


async def test_an_inside_address_is_refused_before_anything_connects():
    host = Host(PNG)
    with pytest.raises(org_logo.LogoRefused) as e:
        await org_logo.fetch_proposed("https://inside.example.org/mark.png", inner=host.transport)
    assert "does not fetch from" in e.value.sentence
    assert host.seen == []


@pytest.mark.parametrize("declared", [True, False])
async def test_a_body_over_256_kb_is_refused(declared):
    """Declared: the length the host names is enough, nothing is read (the body sent is small). Not declared: the read stops past 256 KB."""
    if declared:
        answer = httpx.Response(200, content=PNG, headers={"content-length": str(300 * 1024)})
    else:
        answer = httpx.Response(200, stream=httpx.ByteStream(PNG + b"\x00" * (300 * 1024)))
        answer.headers.pop("content-length", None)
    with pytest.raises(org_logo.LogoRefused) as e:
        await org_logo.fetch_proposed(URL, inner=Host(answer).transport)
    assert "over 256 KB" in e.value.sentence


async def test_a_server_that_never_ends_is_cut_off_at_the_time_limit(monkeypatch):
    monkeypatch.setattr(org_logo, "FETCH_TOTAL_SEC", 0.4)

    class Endless(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield PNG[:8]
            while True:
                await asyncio.sleep(0.05)
                yield b"\x00"

    loop = asyncio.get_running_loop()
    t0 = loop.time()
    with pytest.raises(org_logo.LogoRefused) as e:
        await org_logo.fetch_proposed(URL, inner=Host(httpx.Response(200, stream=Endless())).transport)
    assert "did not arrive within" in e.value.sentence
    assert loop.time() - t0 < 3


async def test_an_answer_that_is_not_the_picture_is_refused_with_its_status():
    with pytest.raises(org_logo.LogoRefused) as e:
        await org_logo.fetch_proposed(URL, inner=Host(httpx.Response(404, content=b"no")).transport)
    assert "404" in e.value.sentence


def test_a_logo_file_is_base64_and_its_length_is_read_before_it_is_decoded():
    import base64
    from agentvault_registry.services import content_changes as cc
    assert cc._decoded(base64.b64encode(PNG).decode(), org_logo.MAX_BYTES) == PNG
    assert cc._decoded("data:image/png;base64," + base64.b64encode(PNG).decode(), org_logo.MAX_BYTES) == PNG
    with pytest.raises(cc.ContentRefused) as e:
        cc._decoded(base64.b64encode(b"\x00" * (300 * 1024)).decode(), org_logo.MAX_BYTES)
    assert "over 256 KB (logo_file)" in str(e.value)
    with pytest.raises(cc.ContentRefused) as e:
        cc._decoded("not base64 at all!", org_logo.MAX_BYTES)
    assert "in base64 (logo_file)" in str(e.value)


def test_the_upload_route_judges_and_writes_through_the_logo_service():
    """The owner's upload and a voted look write a logo the same way (decision 2): the route holds no check or write of its own."""
    import inspect
    from agentvault_registry.routers import organizations as route
    src = inspect.getsource(route.upload_organization_logo)
    assert "org_logo.judge(raw)" in src and "org_logo.write(" in src
    assert "OrganizationLogo(" not in src and "sniff_image_format" not in src
    assert "org_logo.remove(" in inspect.getsource(route.delete_organization_logo)
