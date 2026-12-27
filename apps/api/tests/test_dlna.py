"""Exercise DLNA with synthetic datagrams and an in-memory HTTP transport only."""
import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, Mock
from xml.etree import ElementTree as ET

import httpx2
import pytest

from app import dlna

IP = "192.168.77.17"
LOCATION = f"http://{IP}:1400/service/description.xml"
AVT = "urn:schemas-upnp-org:service:AVTransport:1"
TYPE = "urn:schemas-upnp-org:device:MediaRenderer:1"
TV = dlna.Renderer("起居室电视", f"http://{IP}:1400/avt", AVT)
MEDIA = "http://192.168.77.22:8090/stream/fixture.mp4?item=a&other=b"
SOAP = "http://schemas.xmlsoap.org/soap/envelope/"


@pytest.fixture(autouse=True)
def http(monkeypatch):
    real_client = httpx2.AsyncClient
    handler = Mock(side_effect=AssertionError("Unexpected device request"))

    def create(**kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        return real_client(transport=httpx2.MockTransport(handler), **kwargs)

    monkeypatch.setattr(dlna.httpx2, "AsyncClient", create)
    return handler


def description(control="/avt", base="", name=TV.name, service=AVT, kind=TYPE):
    return (
        f'<root xmlns="urn:schemas-upnp-org:device-1-0">{base}<device>'
        f'<deviceType>{kind}</deviceType><friendlyName>{name}</friendlyName>'
        f'<serviceList><service><serviceType>{service}</serviceType>'
        f'<controlURL>{control}</controlURL></service></serviceList></device></root>'
    ).encode()


def packet(location=LOCATION, st=TYPE):
    return f"HTTP/1.1 200 OK\r\nSt: {st}\r\nLOCATION: {location}\r\n\r\n".encode()


def envelope(action, fields="", service=AVT):
    return (
        f'<s:Envelope xmlns:s="{SOAP}"><s:Body><u:{action}Response xmlns:u="{service}">'
        f'{fields}</u:{action}Response></s:Body></s:Envelope>'
    ).encode()


def operation(request):
    assert request.method == "POST" and str(request.url) == TV.control
    assert request.headers["Content-Type"] == 'text/xml; charset="utf-8"'
    body = ET.fromstring(request.content).find(f"{{{SOAP}}}Body")
    assert len(body) == 1 and body[0].tag.startswith("{" + AVT + "}")
    name = body[0].tag.split("}")[1]
    assert request.headers["SOAPAction"] == f'"{AVT}#{name}"'
    assert body[0][0].tag == "InstanceID" and body[0][0].text == "0"
    return name, {child.tag: child.text for child in body[0][1:]}


def test_disabled_and_explicit_locations_do_not_emit_ssdp(http, monkeypatch):
    search = AsyncMock(side_effect=AssertionError("Unexpected multicast"))
    monkeypatch.setattr(dlna, "_ssdp", search)
    assert asyncio.run(dlna.discover("", [])) == []
    http.side_effect = [httpx2.Response(200, content=description())]
    assert asyncio.run(dlna.discover("", [LOCATION, LOCATION])) == [TV]
    search.assert_not_called()
    request = http.call_args.args[0]
    assert request.method == "GET" and str(request.url) == LOCATION
    assert request.headers["Accept-Encoding"] == "identity"


def test_one_multicast_on_selected_interface_and_only_matching_peers(http, monkeypatch):
    async def simulate():
        loop = asyncio.get_running_loop()
        sock = MagicMock()
        sock.__enter__.return_value = sock
        sender = AsyncMock()
        receiver = AsyncMock(side_effect=[
            (packet(), ("192.168.77.18", 1900)), (packet(), ("203.0.113.5", 1900)),
            (packet(), (IP, 1900)), (packet(), (IP, 1900)), TimeoutError(),
        ])
        with monkeypatch.context() as patch:
            patch.setattr(dlna.socket, "socket", Mock(return_value=sock))
            patch.setattr(loop, "sock_sendto", sender)
            patch.setattr(loop, "sock_recvfrom", receiver)
            assert await dlna.discover("192.168.77.10", []) == [TV]
        sock.bind.assert_called_once_with(("192.168.77.10", 0))
        sock.setsockopt.assert_any_call(dlna.socket.IPPROTO_IP, dlna.socket.IP_MULTICAST_IF,
                                        dlna.socket.inet_aton("192.168.77.10"))
        sock.__exit__.assert_called_once()
        sender.assert_awaited_once()
        _, query, address = sender.await_args.args
        assert address == ("239.255.255.250", 1900)
        assert query.startswith(b"M-SEARCH * HTTP/1.1\r\n")
        assert b'ST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n' in query
        assert b'MAN: "ssdp:discover"' in query and query.endswith(b"\r\n\r\n")

    http.side_effect = [httpx2.Response(200, content=description())]
    asyncio.run(simulate())
    http.assert_called_once()


def test_missing_interface_fails_without_falling_back_to_another_interface(http, monkeypatch):
    async def run():
        sock = MagicMock()
        sock.__enter__.return_value = sock
        sock.bind.side_effect = OSError("unavailable")
        with monkeypatch.context() as patch:
            patch.setattr(dlna.socket, "socket", Mock(return_value=sock))
            with pytest.raises(dlna.DLNAError):
                await dlna.discover("172.16.8.12", [])
        sock.__exit__.assert_called_once()

    asyncio.run(run())
    http.assert_not_called()


@pytest.mark.parametrize("data", [
    b"garbage", packet(st="ssdp:all"), packet(st="urn:schemas-upnp-org:device:MediaServer:1"),
    packet().replace(b"200 OK", b"302 Redirect"), packet() + b"x" * 8193,
    packet().replace(b"LOCATION:", b"LOCATION: invalid\r\nLocation:"),
    packet("http://10.1.0.9/device.xml"), packet("http://127.0.0.1/"), packet("https://192.168.77.17/"),
])
def test_discovery_reply_is_constrained_to_the_sender_and_device_type(data):
    assert dlna._location(data, IP) is None


@pytest.mark.parametrize("host", ["0.0.0.0", "127.0.0.1", "169.254.2.1", "100.64.1.2", "192.0.2.1",
                                  "172.32.0.1", "8.8.8.8", "192.168.001.1", "tv.local", "::1"])
def test_only_rfc1918_numeric_ipv4(http, host, monkeypatch):
    async def validate():
        with monkeypatch.context() as patch:
            patch.setattr(dlna.socket, "socket", Mock(side_effect=AssertionError("Untrusted interface")))
            with pytest.raises(dlna.DLNAError):
                await dlna.discover(host, [])
        with pytest.raises(dlna.DLNAError):
            await dlna.discover("", [f"http://{host}/device.xml"])
    asyncio.run(validate())
    http.assert_not_called()


@pytest.mark.parametrize("value", [
    "https://192.168.77.17/x", "http://user@192.168.77.17/", "http://192.168.77.17:0/x",
    "http://192.168.77.17:99999/x", "http://192.168.77.17/x#frag", "http://192.168.77.17\\@test/",
    "http://192.168.77.17/\r\nX-Other: yes", "http://192.168.77.17/" + "x" * 2048,
])
def test_invalid_config_and_untrusted_control_targets_never_requested(http, value):
    with pytest.raises(dlna.DLNAError):
        asyncio.run(dlna.discover("", [value]))
    with pytest.raises(dlna.DLNAError):
        asyncio.run(dlna.send(replace(TV, control=value), "stop"))
    http.assert_not_called()


@pytest.mark.parametrize("content", [
    b"not xml", b"<html/>", b"<a>" * 40 + b"</a>" * 40, b"<x/>" * 100000,
    b'<!DOCTYPE root [<!ENTITY item "bad">]>' + description(),
    description(kind="urn:schemas-upnp-org:device:MediaServer:1"),
    description(service="urn:schemas-upnp-org:service:RenderingControl:1"),
    description(name="   "), description(control=""), description(control="http://10.0.0.2/avt"),
    description(control="//media.test/"), description(control="http://tv.local/"),
    description(base="<URLBase>http://192.168.77.18/</URLBase>"),
    description(base="<URLBase/><URLBase/>"),
    description().replace(b"<device>", b"<other><device>").replace(b"</device>", b"</device></other>"),
])
def test_untrusted_descriptions_are_never_followed(http, content):
    http.side_effect = [httpx2.Response(200, content=content)]
    assert asyncio.run(dlna.discover("", [LOCATION])) == []
    http.assert_called_once()


def test_description_failures_are_isolated_and_renderer_count_bounded(http, monkeypatch):
    monkeypatch.setattr(dlna, "_MAX_DEVICES", 4)
    urls = [f"http://10.0.0.{i}/device.xml" for i in range(1, 5)]
    with pytest.raises(dlna.DLNAError):
        asyncio.run(dlna.discover("", [*urls, LOCATION]))
    http.side_effect = [
        httpx2.Response(302, headers={"Location": LOCATION}), httpx2.ConnectTimeout("offline"),
        httpx2.Response(200, content=description(control="avt", service=AVT[:-1] + "2",
                                               base="<URLBase>http://10.0.0.3:9000/upnp/</URLBase>")),
        httpx2.Response(200, content=description(control="/upnp/control")),
    ]
    assert asyncio.run(dlna.discover("", urls)) == [
        dlna.Renderer(TV.name, "http://10.0.0.3:9000/upnp/avt", AVT[:-1] + "2"),
        dlna.Renderer(TV.name, "http://10.0.0.4/upnp/control", AVT),
    ]
    assert http.call_count == 4


@pytest.mark.parametrize("seconds,seek_ok,expected", [(0, True, {}), (3723.7, True, {"resumed": True}),
                                                       (3723, False, {"resumed": False})])
def test_load_didl_metadata_and_optional_seek(http, seconds, seek_ok, expected):
    title = '电影 <序> "测试" & 第二集'
    ops = []

    def respond(request):
        action, params = operation(request)
        ops.append(action)
        if action == "SetAVTransportURI":
            assert params["CurrentURI"] == MEDIA
            metadata = ET.fromstring(params["CurrentURIMetaData"])
            didl = "{urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/}"
            item = metadata.find(didl + "item")
            assert metadata.tag == didl + "DIDL-Lite"
            assert item.findtext("{http://purl.org/dc/elements/1.1/}title") == title
            assert item.findtext("{urn:schemas-upnp-org:metadata-1-0/upnp/}class") == "object.item.videoItem"
            res = item.find(didl + "res")
            assert res.text == MEDIA and res.get("protocolInfo") == "http-get:*:video/mp4:*"
        elif action == "Play":
            assert params == {"Speed": "1"}
        elif action == "Seek":
            assert params == {"Unit": "REL_TIME", "Target": "01:02:03"}
            if not seek_ok:
                return httpx2.Response(500, content=b"unsupported")
        return httpx2.Response(200, content=envelope(action))

    http.side_effect = respond
    assert asyncio.run(dlna.send(TV, "load", url=MEDIA, title=title, mime="video/mp4", position=seconds)) == expected
    assert ops == ["SetAVTransportURI", "Play"] + (["Seek"] if seconds else [])


@pytest.mark.parametrize("action,params", [
    ("play", {"Speed": "1"}), ("pause", {}), ("stop", {}), ("seek", {"Unit": "REL_TIME", "Target": "00:00:42"}),
])
def test_remote_controls(http, action, params):
    http.side_effect = [httpx2.Response(200, content=envelope(action.title()))]
    assert asyncio.run(dlna.send(TV, action, position=42)) == {}
    assert operation(http.call_args.args[0]) == (action.title(), params)


@pytest.mark.parametrize("transport,phase", [
    ("PLAYING", "playing"), ("PAUSED_PLAYBACK", "paused"), ("TRANSITIONING", "loading"),
    ("NO_MEDIA_PRESENT", "idle"), ("STOPPED", "ended"), ("UNKNOWN", "error"),
])
def test_state_reports_actual_track_and_fractional_times(http, transport, phase):
    info = f"<CurrentTransportState>{transport}</CurrentTransportState>"
    pos = ("<RelTime>0:01:30.25</RelTime><TrackDuration>01:15:01</TrackDuration>"
           "<TrackURI>http://other.test/file?a=1&amp;b=2</TrackURI>")
    http.side_effect = [
        httpx2.Response(200, content=envelope("GetTransportInfo", info)),
        httpx2.Response(200, content=envelope("GetPositionInfo", pos)),
    ]
    assert asyncio.run(dlna.send(TV, "state")) == {
        "phase": phase, "position": 90.25, "duration": 4501.0, "url": "http://other.test/file?a=1&b=2",
    }
    assert [operation(call.args[0]) for call in http.call_args_list] == [
        ("GetTransportInfo", {}), ("GetPositionInfo", {}),
    ]


def test_no_media_or_unknown_duration(http):
    http.side_effect = [
        httpx2.Response(200, content=envelope("GetTransportInfo", "<CurrentTransportState>STOPPED</CurrentTransportState>")),
        httpx2.Response(200, content=envelope("GetPositionInfo", "<TrackDuration>NOT_IMPLEMENTED</TrackDuration>")),
    ]
    assert asyncio.run(dlna.send(TV, "state")) == {"phase": "idle", "position": 0, "duration": 0, "url": ""}


@pytest.mark.parametrize("failure", [
    httpx2.Response(302, headers={"Location": "http://other.test/"}), httpx2.Response(500, content=b"private"),
    httpx2.ConnectTimeout("private"), TimeoutError("private"), httpx2.Response(200, content=b"<bad"),
    httpx2.Response(200, content=envelope("Stop")), httpx2.Response(200, content=envelope("Play", service="invalid")),
    httpx2.Response(200, content=envelope("Play").replace(b"u:PlayResponse", b"s:Fault")),
])
def test_soap_fails_closed_without_retry_or_error_body(http, failure):
    http.side_effect = [failure]
    with pytest.raises(dlna.DLNAError) as caught:
        asyncio.run(dlna.send(TV, "play"))
    assert "private" not in str(caught.value) and TV.control not in str(caught.value)
    http.assert_called_once()


def test_response_stream_closed_on_deadline(http, monkeypatch):
    class SlowBody(httpx2.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b"<root>"
            await asyncio.Event().wait()

        async def aclose(self):
            self.closed = True

    body = SlowBody()
    monkeypatch.setattr(dlna, "_ACTION_SECONDS", 0.01)
    http.side_effect = [httpx2.Response(200, stream=body)]
    with pytest.raises(dlna.DLNAError):
        asyncio.run(dlna.send(TV, "pause"))
    assert body.closed


@pytest.mark.parametrize("action,arguments", [
    ("unknown", {}), ("seek", {"position": -1}), ("seek", {"position": float("nan")}),
    ("load", {"url": "file:///local"}), ("load", {"url": "http://user:password@tv.test/"}),
    ("load", {"url": "https://tv.test:bad/file"}), ("load", {"url": "http://[invalid/file"}),
    ("load", {"url": MEDIA, "mime": "text/xml\r\nOther: test"}),
])
def test_rejects_invalid_commands_before_io(http, action, arguments):
    with pytest.raises(dlna.DLNAError):
        asyncio.run(dlna.send(TV, action, **arguments))
    http.assert_not_called()
