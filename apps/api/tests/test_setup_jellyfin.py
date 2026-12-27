import asyncio
import json
from collections import Counter

import httpx2
import pytest

from app import setup_jellyfin as setup

PASSWORD = "test-only-password"
SESSION = "test-session-token"
KEY = "test-library-key"
USER = "a" * 32
BASE = "https://example.invalid/media"
CONFIG = {"JELLYFIN_URL": BASE, "JELLYFIN_API_KEY": KEY}


@pytest.fixture
def install(monkeypatch):
    original = httpx2.AsyncClient

    def replace(handler):
        def client(**kwargs):
            assert kwargs["trust_env"] is kwargs["follow_redirects"] is False
            return original(transport=httpx2.MockTransport(handler), **kwargs)

        monkeypatch.setattr(httpx2, "AsyncClient", client)
    return replace


class Bundled:
    def __init__(self):
        self.complete = False
        self.user = "root"
        self.calls = Counter()
        self.keys = [{"AppName": "another app", "AccessToken": "other-key"}]
        self.folders = []
        self.admin = True

    def __call__(self, request):
        path, params = request.url.path, request.url.params
        assert request.url.host == "jellyfin" and request.url.port == 8096 and request.url.scheme == "http"
        assert all(value not in str(request.url) for value in (PASSWORD, SESSION, KEY))
        auth = request.headers["Authorization"]
        assert PASSWORD not in auth
        self.calls[request.method, path] += 1
        if path == "/System/Info/Public":
            return httpx2.Response(200, json={"ProductName": "Jellyfin Server", "StartupWizardCompleted": self.complete})
        if path == "/Startup/User" and request.method == "GET":
            return httpx2.Response(200, json={"Name": self.user})
        if path == "/Startup/Configuration":
            assert not self.complete
        elif path == "/Startup/RemoteAccess":
            assert not any(json.loads(request.content).values())
        elif path == "/Startup/User":
            assert not self.complete and self.user == "root"
            assert json.loads(request.content) == {"Name": "cinema-admin", "Password": PASSWORD}
            self.user = "cinema-admin"
        elif path == "/Users/AuthenticateByName":
            assert "Token=" not in auth
            if json.loads(request.content) != {"Username": self.user, "Pw": PASSWORD}:
                return httpx2.Response(401, text=PASSWORD)
            return httpx2.Response(200, json={
                "AccessToken": SESSION, "User": {"Name": self.user, "Policy": {"IsAdministrator": self.admin}},
            })
        elif path in ("/Startup/Complete", "/Sessions/Logout", "/Auth/Keys"):
            assert SESSION in auth
            if path == "/Startup/Complete":
                assert not self.complete
                self.complete = True
            if path == "/Auth/Keys":
                assert self.complete
                if request.method == "GET":
                    return httpx2.Response(200, json={"Items": self.keys})
                assert params["app"] == "Smart Home Cinema"
                self.keys.append({"AppName": params["app"], "AccessToken": KEY})
        elif path in ("/Library/VirtualFolders", "/Library/Refresh"):
            assert KEY in auth and SESSION not in auth
            if path == "/Library/VirtualFolders":
                if request.method == "GET":
                    return httpx2.Response(200, json=self.folders)
                assert params["paths"] == "/media/local" and params["collectionType"] == "movies"
                assert json.loads(request.content)["LibraryOptions"]["EnableInternetProviders"] is False
                self.folders.append({"Name": params["name"], "CollectionType": "movies", "Locations": ["/media/local/"]})
        else:
            pytest.fail("Unexpected endpoint")
        assert request.method == "POST"
        return httpx2.Response(204)


def test_concurrent_first_run_reuses_only_its_key_and_folder(install, monkeypatch):
    server = Bundled()
    monkeypatch.setenv("JELLYFIN_URL", BASE)

    async def handle(request):
        await asyncio.sleep(0)
        return server(request)

    async def both():
        return await asyncio.gather(setup.setup_bundled(PASSWORD), setup.setup_bundled(PASSWORD))

    install(handle)
    expected = {"JELLYFIN_URL": "http://jellyfin:8096", "JELLYFIN_API_KEY": KEY,
                "JELLYFIN_CREATE_LIBRARIES": "true"}
    assert asyncio.run(both()) == [expected, expected]
    for path in ("Startup/User", "Startup/Complete", "Library/VirtualFolders", "Auth/Keys"):
        assert server.calls["POST", "/" + path] == 1
    assert server.calls["POST", "/Sessions/Logout"] == 2
    assert server.calls["POST", "/Library/Refresh"] == 2


@pytest.mark.parametrize("path", ["/Startup/User", "/Auth/Keys", "/Library/VirtualFolders"])
def test_recover_lost_write_response_without_repeating_change(path, install):
    server = Bundled()

    def handle(request):
        result = server(request)
        if request.method == "POST" and request.url.path == path:
            raise httpx2.ReadTimeout(PASSWORD)
        return result

    install(handle)
    with pytest.raises(ValueError, match="无法连接") as error:
        asyncio.run(setup.setup_bundled(PASSWORD))
    assert PASSWORD not in str(error.value)
    assert asyncio.run(setup.setup_bundled(PASSWORD))["JELLYFIN_API_KEY"] == KEY
    assert server.calls["POST", path] == 1


@pytest.mark.parametrize("complete", [True, False])
def test_wrong_password_never_resets_existing_admin(complete, install):
    server = Bundled()
    server.user = "cinema-admin"
    server.complete = complete
    install(server)
    with pytest.raises(ValueError, match="管理员密码") as error:
        asyncio.run(setup.setup_bundled("incorrect-test-password"))
    assert PASSWORD not in str(error.value)
    assert [path for method, path in server.calls if method == "POST"] == ["/Users/AuthenticateByName"]


def test_never_replace_an_unrelated_unfinished_setup(install):
    server = Bundled()
    server.user = "other-admin"
    install(server)
    with pytest.raises(ValueError, match="已有其他管理员"):
        asyncio.run(setup.setup_bundled(PASSWORD))
    assert all(method == "GET" for method, _ in server.calls)


def test_invalid_admin_session_gets_closed(install):
    server = Bundled()
    server.admin = False
    install(server)
    with pytest.raises(ValueError, match="管理员密码"):
        asyncio.run(setup.setup_bundled(PASSWORD))
    assert server.calls["POST", "/Sessions/Logout"] == 1
    assert not server.complete and not server.calls["GET", "/Auth/Keys"]


@pytest.mark.parametrize("folder", [
    {"Name": "本地电影", "Locations": ["/elsewhere"]},
    {"Name": "shows", "Locations": ["/media/local"], "CollectionType": "tvshows"},
    {"Name": "broken", "Locations": [None]},
])
def test_folder_conflicts_never_mutate_existing_libraries(folder, install):
    server = Bundled()
    server.folders = [folder]
    install(server)
    with pytest.raises(ValueError):
        asyncio.run(setup.setup_bundled(PASSWORD))
    assert not any(method == "POST" and path.startswith("/Library/") for method, path in server.calls)


@pytest.mark.parametrize("password", ["", " " * 12, "short", "x" * 129])
def test_invalid_password_is_rejected_locally(password, install):
    install(lambda request: pytest.fail("Unexpected network access"))
    with pytest.raises(ValueError, match="专用密码"):
        asyncio.run(setup.setup_bundled(password))


def test_check_user_only_reads_account_and_first_page(install):
    calls = []

    def handle(request):
        assert request.method == "GET" and KEY not in str(request.url)
        assert f'Token="{KEY}"' in request.headers["Authorization"]
        calls.append(request.url.path)
        if request.url.path.endswith(USER):
            return httpx2.Response(200, json={"Id": USER.upper(), "Policy": {
                "IsDisabled": False, "EnableMediaPlayback": True,
            }})
        params = request.url.params
        assert params["userId"] == USER and params["limit"] == "1" and params["fields"] == "PlayAccess"
        return httpx2.Response(200, json={"Items": [{"PlayAccess": "Full", "Name": PASSWORD}], "TotalRecordCount": 12})

    install(handle)
    result = asyncio.run(setup.check_jellyfin({**CONFIG, "JELLYFIN_USER_ID": USER, "JELLYFIN_CREATE_LIBRARIES": "true"}))
    assert calls == ["/media/Users/" + USER, "/media/Items"]
    assert "12" in result and all(value not in result for value in (PASSWORD, KEY, USER, BASE))


def test_valid_empty_library_without_user(install):
    def handle(request):
        assert request.method == "GET" and request.url.path == "/media/Items" and "userId" not in request.url.params
        return httpx2.Response(200, json={"Items": [], "TotalRecordCount": 0})

    install(handle)
    assert "暂未找到" in asyncio.run(setup.check_jellyfin(CONFIG))


@pytest.mark.parametrize("account", [
    {"Id": "b" * 32, "Policy": {"IsDisabled": False, "EnableMediaPlayback": True}},
    {"Id": USER, "Policy": {"IsDisabled": True, "EnableMediaPlayback": True}},
    {"Id": USER, "Policy": {"IsDisabled": False, "EnableMediaPlayback": False}},
    {"Id": USER},
])
def test_invalid_user_never_falls_back_to_unrestricted_access(account, install):
    def handle(request):
        assert request.url.path == "/media/Users/" + USER
        return httpx2.Response(200, json=account)

    install(handle)
    with pytest.raises(ValueError, match="播放权限"):
        asyncio.run(setup.check_jellyfin({**CONFIG, "JELLYFIN_USER_ID": USER}))


@pytest.mark.parametrize("changes", [
    {"JELLYFIN_API_KEY": ""}, {"JELLYFIN_API_KEY": 'bad"key'}, {"JELLYFIN_USER_ID": "../Items"},
    {"JELLYFIN_URL": "https://user:pass@example.invalid"}, {"JELLYFIN_URL": "file:///tmp/nonexistent"},
    {"JELLYFIN_URL": BASE + "?key=secret"}, {"JELLYFIN_URL": BASE + "#private"},
])
def test_reject_unsafe_configuration_before_requests(changes, install):
    install(lambda request: pytest.fail("Unexpected network access"))
    with pytest.raises(ValueError):
        asyncio.run(setup.check_jellyfin({**CONFIG, **changes}))


@pytest.mark.parametrize("response", [
    httpx2.Response(401, text=KEY), httpx2.Response(403, text=KEY),
    httpx2.Response(307, headers={"Location": "https://elsewhere.invalid"}),
    httpx2.Response(200, json={"Items": [], "TotalRecordCount": 2}),
    httpx2.Response(200, text=PASSWORD), httpx2.Response(200, content=b" " * (2 * 1024 * 1024 + 1)),
])
def test_reject_bad_responses_without_disclosing_private_details(response, install):
    def handle(request):
        assert request.url.host == "example.invalid"
        return response

    install(handle)
    with pytest.raises(ValueError) as error:
        asyncio.run(setup.check_jellyfin(CONFIG))
    assert all(value not in str(error.value) for value in (KEY, BASE, PASSWORD))
