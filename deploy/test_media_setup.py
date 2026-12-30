"""Regression checks for the two-service, headless image upgrade."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
from companion import controller
import prepare_media


@pytest.fixture(scope="module")
def staged(tmp_path_factory):
    path = tmp_path_factory.mktemp("nas") / "combined"
    prepare_media.stage(path)
    return path


def test_staging_excludes_unrelated_commands_and_keeps_combined_auth(staged):
    for name, text in [("apps/api/app/fnos_main.py", "home_allowed"), ("apps/api/app/fnos_online.py", "native.allow"),
                       ("apps/web/src/FnosWallSettings.tsx", "combined"), ("apps/api/app/fnos_cli.py", "/dev/shm/fnos-cli")]:
        assert text in (staged / name).read_text()
    assert "def nas_path" not in (staged / "apps/api/app/fnos_cli.py").read_text()
    for name in ("apps/api/app/fnos_share.py", "apps/web/src/FnosImport.tsx", "deploy/media_setup.py",
                 "deploy/media_setup.command", "compose.override.yaml", "deploy/companion/compose.yaml"):
        assert not (staged / name).exists()
    with pytest.raises(FileExistsError):
        prepare_media.stage(staged)


@pytest.mark.parametrize("baseline", ["83847cb", "64bc664"])
def test_compose_overlay_changes_only_cinema_image_and_policy(staged, tmp_path, baseline):
    (tmp_path / "compose.yaml").write_bytes(prepare_media.git("show", baseline + ":compose.yaml"))

    def plan(*extra):
        return json.loads(subprocess.check_output(
            ["docker", "compose", "-f", "compose.yaml", *extra, "config", "--format", "json"], cwd=tmp_path))

    expected = plan()
    assert expected["name"] == "smart-home-lan"
    assert set(expected["services"]) == {"hub", "cinema"}
    assert len(expected["volumes"]) == 5
    expected["services"]["cinema"].update(image="smart-home-cinema:media-21", pull_policy="never")
    assert plan("-f", staged / "compose.media.yaml") == expected


def test_controller_has_no_listener_and_ignores_untrusted_verbs(monkeypatch):
    processes = []

    class Worker:
        code = None

        def poll(self):
            return self.code

        def terminate(self):
            self.code = 0

        def wait(self, timeout):
            return self.code

    def start():
        processes.append(Worker())
        return processes[-1]

    monkeypatch.setattr(controller, "launch", start)
    search = controller.Search()
    try:
        options = search.api_options()
        assert options["pass_fds"] == (int(options["env"]["FNOS_CONTROL_FD"]),)
        search.api.settimeout(0.3)
        tag = b"T" * 16
        search.api.send(tag + b"start --extra")
        search.tick()
        assert not processes
        for action, response in ((b"status", b"0"), (b"start", b"1"), (b"start", b"1"), (b"stop", b"0"),
                                 (b"stop", b"0"), (b"start", b"1")):
            search.api.send(tag + action)
            search.tick()
            assert search.api.recv(64) == tag + response
        assert len(processes) == 2 and processes[0].code == 0
    finally:
        search.close()
    assert processes[1].code == 0


def test_worker_failure_is_contained(monkeypatch):
    def unavailable():
        raise OSError("unavailable")

    monkeypatch.setattr(controller, "launch", unavailable)
    worker = controller.Search()
    try:
        worker.api.settimeout(0.3)
        tag = b"x" * 16
        worker.api.send(tag + b"start")
        worker.tick()
        assert worker.api.recv(64) == tag + b"?"
        assert not worker.running()
    finally:
        worker.close()


def test_no_ambient_permissions_or_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(controller, "JAIL", tmp_path)
    (tmp_path / "etc").mkdir()
    (tmp_path / "defaults").write_text("test\nexample\n")
    monkeypatch.setenv("TEST_API_SECRET", "private")
    monkeypatch.setattr(controller.subprocess, "Popen", lambda args, **kw: (args, kw))
    args, opts = controller.launch()
    assert args == ["/usr/sbin/chroot", "--userspec=10002:10002", "--groups=10002", str(tmp_path), "/pansou"]
    assert "TEST_API_SECRET" not in opts["env"]
    assert opts["env"]["ENABLED_PLUGINS"] == "example"
    assert opts["close_fds"] and opts["umask"] == 0o077 and "shell" not in opts
