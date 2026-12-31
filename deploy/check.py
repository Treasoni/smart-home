"""Local checks. Requires Python + cryptography and Compose, no engine or network."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from init import prepare_tls
from init_fnos import prepare_libretv, prepare_socket
from cryptography import x509
from cryptography.hazmat.primitives import hashes

ROOT = Path(__file__).resolve().parent
COMPOSE = [os.environ["COMPOSE_BIN"]] if "COMPOSE_BIN" in os.environ else ["docker", "compose"]

# Do not interpolate a developer's local settings, passwords or Compose project.
ENV = {key: value for key, value in os.environ.items()
       if not key.startswith(("COMPOSE_", "FNOS_", "SMART_HOME_", "CINEMA_", "LIBRETV_"))
       and key not in ("DEFAULT_SOURCES", "DEFAULT_LIVE_SOURCES", "DEFAULT_SUBSCRIPTIONS")}
ENV["COMPOSE_DISABLE_ENV_FILE"] = "1"


class Deploy(unittest.TestCase):
    def test_fnos_wall_compose(self):
        config = subprocess.check_output(
            [*COMPOSE, "-f", "compose.fnos.yaml", "config", "--format", "json"], cwd=ROOT,
            env={**ENV, "FNOS_BIND_IP": "127.0.0.1", "FNOS_TLS_HOST": "cinema.home",
                 "FNOS_ADMIN_PORT": "28621", "FNOS_FAMILY_PORT": "28622", "FNOS_SETUP_DIR": "./fnos-test",
                 "CINEMA_LAN_PASSWORD": "do-not-inherit", "TMDB_READ_TOKEN": "do-not-inherit",
                 "CINEMA_DLNA_INTERFACE": "do-not-inherit", "QUARK_COOKIE": "do-not-inherit"},
        )
        self.assertNotIn(b"do-not-inherit", config)
        self.assertNotIn(b"docker.sock", config)
        project = json.loads(config)
        self.assertEqual(set(project["volumes"]), {"fnos_tls", "fnos_data"})
        services = project["services"]
        self.assertEqual(set(services), {"init", "api", "web"})
        init, api, web = services["init"], services["api"], services["web"]
        self.assertFalse(init.get("ports") or api.get("ports"))
        self.assertEqual(init["network_mode"], "none")
        self.assertEqual(init["environment"]["FNOS_TLS_HOST"], "cinema.home")
        self.assertEqual(api["depends_on"]["init"]["condition"], "service_completed_successfully")
        self.assertIn("app.fnos_main:app", api["command"])
        self.assertIn("--no-access-log", api["command"])
        self.assertEqual(api["environment"], {
            "CINEMA_SETUP": "1", "CINEMA_SETUP_DIR": "/setup-data",
            "SMART_HOME_DB": "/data/fnos.sqlite3", "CINEMA_LAN_PORT": "28622",
            "CINEMA_DLNA_LOCATIONS": "",
        })
        self.assertEqual({(p["host_ip"], str(p["published"]), p["target"]) for p in web["ports"]},
                         {("127.0.0.1", "28621", 8443), ("127.0.0.1", "28622", 8444)})
        mounts = {name: {v["target"]: v for v in service["volumes"]} for name, service in services.items()}
        self.assertEqual(set(mounts["api"]), {"/data", "/setup-data"})
        self.assertEqual(mounts["api"]["/data"]["source"], "fnos_data")
        for name in ("init", "api"):
            self.assertEqual(mounts[name]["/setup-data"]["source"], str(ROOT / "fnos-test"))
        self.assertEqual(set(mounts["web"]), {"/tls", "/etc/nginx/conf.d/default.conf"})
        self.assertTrue(all(v["read_only"] for v in mounts["web"].values()))
        self.assertEqual(mounts["web"]["/tls"]["source"], mounts["init"]["/tls"]["source"])
        self.assertEqual(mounts["web"]["/etc/nginx/conf.d/default.conf"]["source"], str(ROOT / "nginx.fnos.conf"))

    def test_fnos_optional_pansou_keeps_search_private(self):
        base = [*COMPOSE, "-f", "compose.fnos.yaml"]
        env = {**ENV, "FNOS_BIND_IP": "127.0.0.1", "FNOS_BUNDLED_PANSOU_URL": "do-not-inherit",
               "PANSOU_TOKEN": "do-not-inherit", "QUARK_COOKIE": "do-not-inherit", "AUTH_USERS": "do-not-inherit",
               "TMDB_READ_TOKEN": "do-not-inherit", "INSECURE_SKIP_TLS_VERIFY": "true"}

        def project(*args):
            config = subprocess.check_output([*base, *args, "config", "--format", "json"], cwd=ROOT, env=env)
            self.assertNotIn(b"do-not-inherit", config)
            self.assertNotIn(b"docker.sock", config)
            return json.loads(config)

        original = project()
        bundled = project("-f", "compose.fnos-pansou.yaml")
        self.assertEqual(bundled["volumes"], original["volumes"])
        services = bundled["services"]
        self.assertEqual(set(services), {"init", "api", "web", "pansou"})
        for key in ("init", "web"):
            self.assertEqual(services[key], original["services"][key])
        api, search = services["api"], services["pansou"]
        self.assertEqual(api["environment"], original["services"]["api"]["environment"] |
                         {"FNOS_BUNDLED_PANSOU_URL": "http://pansou:8888"})
        self.assertEqual(api["depends_on"], original["services"]["api"]["depends_on"])
        self.assertEqual(set(api["networks"]), {"default", "fnos_search"})
        self.assertEqual(set(search["networks"]), {"fnos_search"})
        self.assertFalse(bundled["networks"]["fnos_search"].get("external"))
        self.assertRegex(search["image"], r"^ghcr\.io/fish2018/pansou@sha256:[a-f0-9]{64}$")
        for key in ("ports", "volumes", "secrets", "privileged", "devices", "cap_add", "network_mode"):
            self.assertFalse(search.get(key), key)
        self.assertEqual(search["user"], "65534:65534")
        self.assertTrue(search["read_only"])
        self.assertIn("ALL", search["cap_drop"])
        self.assertIn("no-new-privileges:true", search["security_opt"])
        self.assertEqual(search["logging"]["driver"], "none")
        self.assertEqual(search["environment"]["INSECURE_SKIP_TLS_VERIFY"], "false")
        self.assertEqual(search["environment"]["PORT"], "8888")
        self.assertIn("http://127.0.0.1:8888/api/health", search["healthcheck"]["test"])
        self.assertEqual({mount.partition(":")[0] for mount in search["tmpfs"]}, {"/app/cache", "/tmp"})

    def test_fnos_cli_is_opt_in_and_compatible_with_pansou(self):
        env = {**ENV, "FNOS_CLI_BIN": "do-not-inherit", "FNOS_ACCESS_TOKEN": "do-not-inherit",
               "FNOS_SESSION": "do-not-inherit", "FNOS_PASSWORD": "do-not-inherit"}

        def project(*options):
            config = subprocess.check_output(
                [*COMPOSE, "-f", "compose.fnos.yaml", *options, "config", "--format", "json"],
                cwd=ROOT, env=env,
            )
            self.assertNotIn(b"do-not-inherit", config)
            self.assertNotIn(b"docker.sock", config)
            return json.loads(config)

        for options in ((), ("-f", "compose.fnos-pansou.yaml")):
            with self.subTest(options=options):
                expected = project(*options)
                api = expected["services"]["api"]
                self.assertNotIn("FNOS_CLI_BIN", api["environment"])
                self.assertNotIn("target", api["build"])
                api["build"]["target"] = "fnos-cli"
                api["environment"]["FNOS_CLI_BIN"] = "/usr/local/bin/fnos-cli"
                api["tmpfs"] = ["/run/fnos-cli:rw,noexec,nosuid,nodev,size=16m,uid=10001,gid=10001,mode=0700"]
                self.assertEqual(project(*options, "-f", "compose.fnos-cli.yaml"), expected)

    def test_family_wall_install_options(self):
        def services(*files):
            command = [*COMPOSE, *(arg for name in files for arg in ("-f", name)), "config", "--format", "json"]
            output = subprocess.check_output(command, cwd=ROOT, env={**ENV, "FNOS_INBOX_DIR": "./inbox",
                                                                      "FNOS_MEDIA_DIR": "./media"})
            self.assertNotIn(b"docker.sock", output)
            return json.loads(output)["services"]

        base, cli, search = "compose.fnos.yaml", "compose.fnos-cli.yaml", "compose.fnos-pansou.yaml"
        self.assertNotIn("FNOS_CLI_BIN", services(base, search)["api"]["environment"])
        full = services("compose.fnos-easy.yaml")
        self.assertEqual(full, services(base, cli, search, "compose.fnos-libretv.yaml"))
        self.assertNotIn("ports", full["pansou"])
        organized = services(base, cli, search, "compose.fnos-organize.yaml")
        mounts = {v["target"]: v for v in organized["api"]["volumes"]}
        self.assertTrue(mounts["/organize/inbox"]["read_only"])
        self.assertFalse(mounts["/organize/media"].get("read_only"))
        for key in ("/organize/inbox", "/organize/media"):
            self.assertFalse(mounts[key]["bind"].get("create_host_path"))

    def test_libretv_bundle_keeps_credentials_and_networks_separate(self):
        for files, app, initiator, start_condition, tls, bind_var in (
            (("deploy/compose.fnos.yaml", "deploy/compose.fnos-libretv.yaml"), "api", "init",
             "service_completed_successfully", "fnos_tls", "FNOS_BIND_IP"),
            (("compose.yaml", "compose.combined-libretv.yaml"), "cinema", "hub",
             "service_healthy", "hub_tls", "LIBRETV_BIND_IP"),
        ):
            with self.subTest(files=files), tempfile.TemporaryDirectory() as directory:
                base = [*COMPOSE, "-f", files[0]]
                env = {**ENV, bind_var: "127.0.0.1", "CINEMA_LAN_PASSWORD": "do-not-inherit"}
                original = json.loads(subprocess.check_output(
                    [*base, "config", "--format", "json"], cwd=ROOT.parent, env=env))
                command = [*base, "-f", files[1], "config"]
                default = json.loads(subprocess.check_output(
                    [*command, "--format", "json"], cwd=ROOT.parent, env=env))
                self.assertEqual(default["services"]["libretv"]["environment"]["PASSWORD"], "")
                self.assertEqual(default["services"][app]["environment"]["FNOS_LIBRETV_HAS_ENV_PASSWORD"], "")

                private = Path(directory) / ".env"
                private.write_text("LIBRETV_PASSWORD='fixture-password'\nLIBRETV_PORT=28623\n"
                                   "FNOS_LIBRETV_URL=https://video.example.invalid/\n")
                rendered = subprocess.check_output([*COMPOSE, "--env-file", str(private), *command[len(COMPOSE):],
                                                    "--format", "json"], cwd=ROOT.parent, env=env)
                self.assertNotIn(b"do-not-inherit", rendered)
                self.assertNotIn(b"docker.sock", rendered)
                self.assertEqual(rendered.count(b"fixture-password"), 1)
                project = json.loads(rendered)
                self.assertEqual(project["name"], original["name"])
                credential_volume = project["volumes"].pop("libretv_auth")
                self.assertEqual(credential_volume["name"], project["name"] + "_libretv_auth")
                self.assertFalse(credential_volume.get("external"))
                self.assertEqual(project["volumes"], original["volumes"])
                services = project["services"]
                self.assertEqual(set(services), set(original["services"]) | {"libretv", "libretv-gateway"})
                cinema, libretv, gateway = services[app], services["libretv"], services["libretv-gateway"]
                credential_mount = {"source": "libretv_auth", "target": "/run/libretv-auth", "type": "volume",
                                    "volume": {"nocopy": True}}
                self.assertEqual([m for m in cinema["volumes"] if m["source"] != "libretv_auth"],
                                 original["services"][app]["volumes"])
                self.assertIn(credential_mount, cinema["volumes"])
                self.assertEqual(cinema["environment"], original["services"][app]["environment"] |
                                 {"FNOS_LIBRETV_PORT": "28623", "FNOS_LIBRETV_URL": "https://video.example.invalid/",
                                  "FNOS_LIBRETV_PASSWORD_DIR": "/run/libretv-auth", "FNOS_LIBRETV_HAS_ENV_PASSWORD": "1"})
                if app == "cinema":
                    self.assertEqual(cinema["build"]["target"], "smart-cinema")
                    self.assertEqual(cinema["pull_policy"], "build")
                    self.assertEqual(libretv["depends_on"]["cinema"]["condition"], "service_healthy")
                    self.assertEqual(services["hub"], original["services"]["hub"])
                else:
                    self.assertIn(credential_mount, services["init"]["volumes"])
                    self.assertEqual(services["init"]["environment"], original["services"]["init"]["environment"] |
                                     {"FNOS_LIBRETV_PASSWORD_DIR": "/run/libretv-auth"})
                    self.assertEqual(libretv["depends_on"]["init"]["condition"], "service_completed_successfully")
                    self.assertEqual(services["web"], original["services"]["web"])
                self.assertEqual(libretv["environment"], {
                    "PASSWORD": "fixture-password", "COOKIE_SECURE": "true", "DEFAULT_SOURCES": "",
                    "DEFAULT_LIVE_SOURCES": "", "DEFAULT_SUBSCRIPTIONS": "",
                })
                for key in ("ports", "secrets", "privileged", "devices", "cap_add", "network_mode"):
                    self.assertFalse(libretv.get(key), key)
                self.assertEqual(libretv["group_add"], ["10001"])
                self.assertEqual(libretv["command"], ["node", "--require", "/opt/libretv-password.cjs", "server.js"])
                self.assertEqual({mount["target"]: mount for mount in libretv["volumes"]}, {
                    "/run/libretv-auth": credential_mount | {"read_only": True},
                    "/opt/libretv-password.cjs": {"type": "bind", "source": str(ROOT / "libretv-password.cjs"),
                                                "target": "/opt/libretv-password.cjs", "read_only": True,
                                                "bind": {"create_host_path": False}},
                })
                self.assertEqual(set(libretv["networks"]), {"libretv_proxy", "libretv_egress"})
                self.assertEqual(set(gateway["networks"]), {"libretv_proxy", "libretv_frontend"})
                self.assertTrue(project["networks"]["libretv_proxy"]["internal"])
                for role in original["services"]:
                    self.assertFalse(set(services[role].get("networks", {})) & set(gateway["networks"]))
                self.assertEqual(gateway["depends_on"][initiator]["condition"], start_condition)
                self.assertEqual(gateway["depends_on"]["libretv"]["condition"], "service_healthy")
                self.assertEqual([(p["host_ip"], str(p["published"]), p["target"]) for p in gateway["ports"]],
                                 [("127.0.0.1", "28623", 8443)])
                mounts = {mount["target"]: mount for mount in gateway["volumes"]}
                self.assertEqual({target: mount["source"] for target, mount in mounts.items()}, {
                    "/tls": tls, "/etc/nginx/conf.d/default.conf": str(ROOT / "nginx.libretv.conf"),
                    "/docker-entrypoint.d/40-reload-libretv-cert.sh": str(ROOT / "reload-libretv-cert.sh"),
                })
                self.assertTrue(all(mount["read_only"] for mount in mounts.values()))

    def test_libretv_standalone_remains_available(self):
        command = [*COMPOSE, "-f", "compose.libretv.yaml", "config"]
        missing = subprocess.run([*command, "--quiet"], cwd=ROOT, env=ENV, capture_output=True)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn(b"LIBRETV_PASSWORD", missing.stderr)
        project = json.loads(subprocess.check_output(
            [*command, "--format", "json"], cwd=ROOT,
            env={**ENV, "LIBRETV_PASSWORD": "fixture-password"}))
        self.assertEqual(set(project["services"]), {"libretv"})
        service = project["services"]["libretv"]
        self.assertEqual(service["environment"]["COOKIE_SECURE"], "")
        self.assertEqual(service["environment"]["PASSWORD"], "fixture-password")
        self.assertFalse(service.get("command") or service.get("volumes") or service.get("group_add"))
        self.assertEqual([(p["host_ip"], str(p["published"]), p["target"]) for p in service["ports"]],
                         [("127.0.0.1", "18623", 8080)])

    def test_fnos_wall_build_inputs(self):
        # Development images use explicit allowlists, unlike the product image.
        for app, files in {
            "api": ("app/fnos_drive_library.py", "app/fnos_relay.py"),
            "web": ("src/FnosDriveLibrary.tsx", "src/DriveShelf.tsx", "src/FnosMatch.tsx", "src/fnos-match.css",
                    "src/LibreTvLink.tsx"),
        }.items():
            folder = ROOT.parent / "apps" / app
            rules = (folder / ".dockerignore").read_text().splitlines()
            for path in files:
                self.assertTrue((folder / path).is_file(), path)
                self.assertIn("!" + path, rules)

    def test_fnos_wall_gateway(self):
        nginx = (ROOT / "nginx.fnos.conf").read_text()
        shared, admin, family = nginx.split("server {")
        self.assertIn("ssl_certificate_key /tls/server.key;", shared)
        self.assertIn("proxy_buffering off;", shared)
        self.assertNotIn("proxy_buffering on;", nginx)
        for listener in (admin, family):
            relay = 'location ~ "^/api/cinema/(?:local/cloud|relay/[a-f0-9]{32}[.]'
            self.assertEqual(listener.count(relay), 1)
            media = listener.split(relay, 1)[1].split("\n    }", 1)[0]
            self.assertIn("if ($request_method != GET) { return 405; }", media)
            self.assertIn("proxy_pass http://$backend$uri$is_args$args;", media)
            self.assertNotIn("auth_request off;", media)
            if listener == admin:
                self.assertIn("auth_request /internal/setup-access;", media)
            self.assertIn("location ~ ^/api/cinema/(?:trending|search|online|trailer|local(?:/(?:play|stop|(?:status|video)/[a-f0-9]+))?|art/(?:w500|w1280)/[A-Za-z0-9_-]+[.](?:jpg|jpeg|png|webp)|fnos/availability|requests(?:/[a-f0-9]+(?:/(?:cancel|quality|resources))?|/episodes|/follows(?:/[a-f0-9]+/(?:refresh|cancel))?)?)$", listener)
            self.assertIn("location / { return 404; }", listener)
            route = "location ~ ^/api/cinema/cast/(?:devices|connect|command|state|close)$"
            self.assertEqual(listener.count("/api/cinema/cast/"), 1)
            cast_rules = listener.split(route, 1)[1].split("\n    }", 1)[0]
            self.assertIn("if ($request_method != POST) { return 405; }", cast_rules)
            self.assertIn("proxy_pass http://$backend$uri$is_args$args;", cast_rules)
            if listener == admin:
                self.assertIn("auth_request /internal/setup-access;", cast_rules)
            self.assertIn("internal;", listener)
            self.assertIn("access_log off;", listener)
        self.assertIn("listen 8443 ssl;", admin)
        self.assertIn("auth_request /internal/setup-access;", admin)
        self.assertIn("proxy_set_header Cookie $http_cookie;", admin)
        self.assertIn('proxy_set_header Authorization "";', admin)
        self.assertIn("listen 8444 ssl;", family)
        self.assertIn("<html data-fnos data-cinema-lan", family)
        self.assertIn("auth_request /internal/cinema-access;", family)
        self.assertIn("proxy_set_header Authorization $http_authorization;", family)
        self.assertIn('map $cookie_smart_home_session $viewer_cookie {', shared)
        self.assertIn('"~^[A-Za-z0-9_-]{43}$" "smart_home_session=$cookie_smart_home_session";', shared)
        self.assertEqual(family.count("proxy_set_header Cookie $viewer_cookie;"), 2)
        self.assertNotIn("$cookie_fnos_setup_session", shared + family)
        self.assertIn("proxy_hide_header Set-Cookie;", family)
        for forbidden in ("/setup", "/api/admin", "$http_cookie", "/api/cinema/receiver"):
            self.assertNotIn(forbidden, family)

    def test_fnos_dlna_is_opt_in(self):
        args = [*COMPOSE, "-f", "compose.fnos.yaml", "-f", "compose.fnos-cli.yaml",
                "-f", "compose.fnos-pansou.yaml"]
        locations = "http://192.168.1.112:8200/device.xml,http://192.168.1.19/tv.xml"
        env = {**ENV, "CINEMA_DLNA_LOCATIONS": locations, "CINEMA_DLNA_INTERFACE": "192.168.1.10"}

        def config(*options):
            return json.loads(subprocess.check_output(
                [*args, *options, "config", "--format", "json"], cwd=ROOT, env=env))

        fixed = config()
        self.assertNotIn("dlna", fixed["services"])
        self.assertNotIn("dlna_socket", fixed["volumes"])
        self.assertFalse(any(s.get("network_mode") == "host" for s in fixed["services"].values()))
        api = fixed["services"]["api"]
        self.assertEqual(api["environment"]["CINEMA_DLNA_LOCATIONS"], locations)
        self.assertNotIn("CINEMA_DLNA_INTERFACE", api["environment"])
        self.assertNotIn("CINEMA_LAN_IP", api["environment"])

        options = ["-f", "compose.fnos-dlna.yaml"]
        with_discovery = config(*options)
        shortcut = json.loads(subprocess.check_output(
            [*COMPOSE, "-f", "compose.fnos-tv.yaml", "config", "--format", "json"], cwd=ROOT, env=env))
        self.assertEqual(shortcut, config("-f", "compose.fnos-libretv.yaml", *options))
        self.assertEqual(set(with_discovery["volumes"]), set(fixed["volumes"]) | {"dlna_socket"})
        services = with_discovery["services"]
        self.assertEqual(set(services), set(fixed["services"]) | {"dlna"})
        for key in ("web", "pansou"):
            self.assertEqual(services[key], fixed["services"][key])
        init = services["init"]
        self.assertEqual(init["network_mode"], "none")
        self.assertEqual(init["environment"]["FNOS_DLNA_INIT"], "1")
        self.assertTrue(any(v["type"] == "volume" and v["source"] == "dlna_socket"
                            and v["target"] == "/dlna-socket" for v in init["volumes"]))
        sidecar = services["dlna"]
        self.assertEqual(sidecar["depends_on"]["init"]["condition"], "service_completed_successfully")
        self.assertEqual(sidecar["network_mode"], "host")
        self.assertEqual(sidecar["environment"], {"CINEMA_LAN_IP": env["CINEMA_DLNA_INTERFACE"]})
        self.assertTrue(sidecar["read_only"])
        self.assertIn("ALL", sidecar["cap_drop"])
        self.assertIn("no-new-privileges:true", sidecar["security_opt"])
        self.assertIn("app.discovery:app", sidecar["command"])
        self.assertIn("--uds", sidecar["command"])
        self.assertIn("/run/dlna/discovery.sock", sidecar["command"])
        for key in ("ports", "networks", "secrets", "privileged", "devices", "cap_add"):
            self.assertFalse(sidecar.get(key), key)
        self.assertEqual(len(sidecar["volumes"]), 1)
        self.assertEqual(services["api"]["environment"], api["environment"])
        self.assertFalse(services["api"].get("network_mode"))
        for name in ("api", "dlna"):
            mount = next(v for v in services[name]["volumes"] if v["target"] == "/run/dlna")
            self.assertEqual((mount["type"], mount["source"]), ("volume", "dlna_socket"))
            self.assertEqual(mount.get("read_only", False), name == "api")
        missing = subprocess.run([*args, *options, "config", "--quiet"], cwd=ROOT,
                                 env={**env, "CINEMA_DLNA_INTERFACE": ""}, capture_output=True)
        self.assertNotEqual(missing.returncode, 0)

    def test_libretv_init_only_changes_private_volume_directory(self):
        with tempfile.TemporaryDirectory() as folder, patch("init_fnos.os.fchown") as owner, \
                patch("init_fnos.os.fchmod") as mode:
            directory = Path(folder) / "credentials"
            directory.mkdir()
            credential = directory / "password.json"
            credential.write_bytes(b"fixture password")
            prepare_libretv(directory)
            fd, _, _ = owner.call_args.args
            owner.assert_called_once_with(fd, 10001, 10001)
            mode.assert_called_once_with(fd, 0o750)
            self.assertEqual(credential.read_bytes(), b"fixture password")
            alias = directory.parent / "alias"
            alias.symlink_to(directory, target_is_directory=True)
            with self.assertRaises(OSError):
                prepare_libretv(alias)
            self.assertEqual(owner.call_count, 1)
            self.assertEqual(mode.call_count, 1)

    def test_socket_volume_only_touches_the_private_mount_root(self):
        with tempfile.TemporaryDirectory() as folder, patch("init_fnos.os.chown", create=True) as owner, \
                patch("init_fnos.os.chmod") as mode:
            directory = Path(folder)
            prepare_socket(directory)
            owner.assert_called_once_with(directory, 10001, 10001)
            mode.assert_called_once_with(directory, 0o700)
            existing = directory / "discovery.sock"
            existing.write_text("unrelated")
            with self.assertRaises(SystemExit):
                prepare_socket(directory)
            self.assertEqual(owner.call_count, 1)
            self.assertEqual(mode.call_count, 1)
            # A restart may have an active or stale socket. Let Uvicorn
            # manage its lifetime and never modify the entry from init.
            with patch.object(Path, "is_socket", return_value=True):
                prepare_socket(directory)
                self.assertEqual(existing.read_text(), "unrelated")
                owner.assert_called_with(directory, 10001, 10001)
                mode.assert_called_with(directory, 0o700)
                (directory / "other.sock").touch()
                with self.assertRaises(SystemExit):
                    prepare_socket(directory)
                self.assertEqual(owner.call_count, 2)
                self.assertEqual(mode.call_count, 2)

    def test_development_home_has_no_wall_services(self):
        output = subprocess.check_output(
            [*COMPOSE, "-f", "compose.dev.yaml", "--profile", "*", "config", "--format", "json"],
            cwd=ROOT.parent, env={**ENV, "CINEMA_DLNA_LOCATIONS": "do-not-inherit",
                                 "CINEMA_LAN_PASSWORD": "do-not-inherit", "FNOS_SETUP_DIR": "do-not-inherit"})
        self.assertNotIn(b"do-not-inherit", output)
        project = json.loads(output)
        self.assertEqual(set(project["volumes"]), {"room_data"})
        self.assertEqual(set(project["services"]), {"api", "web"})
        api, web = project["services"]["api"], project["services"]["web"]
        self.assertFalse(api.get("ports") or web.get("volumes"))
        self.assertEqual(api["environment"], {"SMART_HOME_DB": "/data/smart-home.sqlite3"})
        self.assertEqual([(m["source"], m["target"]) for m in api["volumes"]], [("room_data", "/data")])
        self.assertEqual([(p["host_ip"], p["target"]) for p in web["ports"]], [("127.0.0.1", 8080)])

    def test_tls(self):
        with tempfile.TemporaryDirectory() as folder:
            tls, custom, setup = [Path(folder) / name for name in ("tls", "certs", "setup-data")]
            for path in tls, custom, setup:
                path.mkdir()
            (setup / "pairing.txt").write_text("preserve")
            host = "192.168.1.9"
            prepare_tls(tls, custom, setup, host)
            cert = x509.load_pem_x509_certificate((tls / "server.crt").read_bytes())
            self.assertEqual(cert.fingerprint(hashes.SHA256()).hex(":").upper(),
                             (setup / "tls.sha256").read_text().strip())
            self.assertEqual((tls / "server.key").stat().st_mode & 0o777, 0o600)
            names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            self.assertIn(host, [str(item.value) for item in names])
            previous = (tls / "server.key").read_bytes()
            prepare_tls(tls, custom, setup, host)
            self.assertEqual((tls / "server.key").read_bytes(), previous)
            (custom / "server.crt").write_bytes((tls / "server.crt").read_bytes())
            with self.assertRaises(OSError):
                prepare_tls(tls, custom, setup, host)
            (custom / "server.key").write_bytes(previous)
            prepare_tls(tls, custom, setup, host)
            self.assertEqual((tls / "source").read_bytes(), b"custom")
            self.assertEqual((setup / "pairing.txt").read_text(), "preserve")


if __name__ == "__main__":
    unittest.main()
