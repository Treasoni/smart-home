"""Local checks. Requires Python + cryptography and Compose, no engine or network."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from init import prepare_tls
from cryptography import x509
from cryptography.hazmat.primitives import hashes

ROOT = Path(__file__).resolve().parent
COMPOSE = [os.environ["COMPOSE_BIN"]] if "COMPOSE_BIN" in os.environ else ["docker", "compose"]


class Deploy(unittest.TestCase):
    def test_fnos_wall_compose(self):
        config = subprocess.check_output(
            [*COMPOSE, "-f", "compose.fnos.yaml", "config", "--format", "json"], cwd=ROOT,
            env={**os.environ, "FNOS_BIND_IP": "127.0.0.1", "FNOS_TLS_HOST": "cinema.home",
                 "FNOS_ADMIN_PORT": "28621", "FNOS_FAMILY_PORT": "28622", "FNOS_SETUP_DIR": "./fnos-test",
                 "CINEMA_LAN_PASSWORD": "do-not-inherit", "TMDB_READ_TOKEN": "do-not-inherit",
                 "JELLYFIN_API_KEY": "do-not-inherit", "QUARK_COOKIE": "do-not-inherit"},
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
        env = {**os.environ, "FNOS_BIND_IP": "127.0.0.1", "FNOS_BUNDLED_PANSOU_URL": "do-not-inherit",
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
        env = {**os.environ, "FNOS_CLI_BIN": "do-not-inherit", "FNOS_ACCESS_TOKEN": "do-not-inherit",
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
            output = subprocess.check_output(command, cwd=ROOT, env={**os.environ, "FNOS_INBOX_DIR": "./inbox",
                                                                      "FNOS_MEDIA_DIR": "./media"})
            self.assertNotIn(b"docker.sock", output)
            return json.loads(output)["services"]

        base, cli, search = "compose.fnos.yaml", "compose.fnos-cli.yaml", "compose.fnos-pansou.yaml"
        self.assertNotIn("FNOS_CLI_BIN", services(base, search)["api"]["environment"])
        full = services("compose.fnos-easy.yaml")
        self.assertEqual(full, services(base, cli, search))
        self.assertNotIn("ports", full["pansou"])
        organized = services(base, cli, search, "compose.fnos-organize.yaml")
        mounts = {v["target"]: v for v in organized["api"]["volumes"]}
        self.assertTrue(mounts["/organize/inbox"]["read_only"])
        self.assertFalse(mounts["/organize/media"].get("read_only"))
        for key in ("/organize/inbox", "/organize/media"):
            self.assertFalse(mounts[key]["bind"].get("create_host_path"))

    def test_fnos_wall_gateway(self):
        nginx = (ROOT / "nginx.fnos.conf").read_text()
        shared, admin, family = nginx.split("server {")
        self.assertIn("ssl_certificate_key /tls/server.key;", shared)
        for listener in (admin, family):
            self.assertIn("location ~ ^/api/cinema/(?:trending|search|online|trailer|art/(?:w500|w1280)/[A-Za-z0-9_-]+[.](?:jpg|jpeg|png|webp)|fnos/availability|requests(?:/[a-f0-9]+(?:/(?:cancel|quality))?|/episodes|/follows(?:/[a-f0-9]+/(?:refresh|cancel))?)?)$", listener)
            self.assertIn("location / { return 404; }", listener)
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
        self.assertIn('proxy_set_header Cookie "";', family)
        self.assertIn("proxy_hide_header Set-Cookie;", family)
        for forbidden in ("/setup", "/api/admin", "$http_cookie", "/api/cinema/receiver"):
            self.assertNotIn(forbidden, family)

    def test_fnos_demo_is_local_and_has_no_real_library(self):
        config = subprocess.check_output(
            [*COMPOSE, "-f", "compose.fnos-demo.yaml", "config", "--format", "json"], cwd=ROOT,
            env={**os.environ, "FNOS_DEMO_PORT": "18620", "TMDB_API_KEY": "do-not-pass-through",
                 "QUARK_COOKIE": "do-not-pass-through", "JELLYFIN_API_KEY": "do-not-pass-through"},
        )
        self.assertNotIn(b"do-not-pass-through", config)
        project = json.loads(config)
        services = project["services"]
        self.assertEqual(set(services), {"api", "web"})
        self.assertTrue(project["networks"]["demo"]["internal"])
        api, web = services["api"], services["web"]
        self.assertEqual(set(api["networks"]), {"demo"})
        self.assertFalse(api.get("ports"))
        self.assertEqual(api["environment"]["CINEMA_SETUP"], "1")
        self.assertEqual([(v["type"], v["source"], v["target"]) for v in api["volumes"]],
                         [("volume", "demo_data", "/data")])
        self.assertFalse(web.get("volumes"))
        self.assertEqual([(p["host_ip"], str(p["published"]), p["target"]) for p in web["ports"]],
                         [("127.0.0.1", "18620", 8080)])

    def test_drive_secrets_are_opt_in(self):
        env = {**os.environ, "CINEMA_115_APP_ID": "00123456"}
        def services(*files):
            args = [arg for name in files for arg in ("-f", name)]
            result = subprocess.check_output(
                [*COMPOSE, *args, "config", "--format", "json"], cwd=ROOT, env=env)
            return json.loads(result)["services"]

        standard = services("compose.yaml")
        self.assertEqual(standard["api"]["environment"]["CINEMA_115_APP_ID"], "00123456")
        self.assertNotIn("CINEMA_QUARK_CONFIG_FILE", standard["api"]["environment"])
        self.assertFalse(standard["api"].get("secrets"))
        private = services("compose.yaml", "quark-private.yaml")
        self.assertEqual(set(private), set(standard))
        self.assertEqual(private["api"]["environment"]["CINEMA_QUARK_CONFIG_FILE"], "/run/secrets/quark_partner")
        self.assertEqual(private["api"]["secrets"][0]["source"], "quark_partner")
        self.assertFalse(any(s.get("secrets") for key, s in private.items() if key != "api"))

    def test_local_login_only_in_bundled_api(self):
        for switch, expected in (("", "1"), ("0", "0")):
            data = subprocess.check_output(
                [*COMPOSE, "-f", "compose.yaml", "config", "--format", "json"], cwd=ROOT,
                env={**os.environ, "CINEMA_QUARK_LOCAL": switch, "QUARK_COOKIE": "do-not-pass-through"})
            services = json.loads(data)["services"]
            self.assertEqual(services["api"]["environment"]["CINEMA_QUARK_LOCAL"], expected)
            self.assertFalse(any("CINEMA_QUARK_LOCAL" in s.get("environment", {})
                                 for key, s in services.items() if key != "api"))
            self.assertNotIn(b"do-not-pass-through", data)
            self.assertEqual(services["openlist"]["logging"]["driver"], "none")

    def test_broker_is_independent(self):
        result = subprocess.check_output(
            [*COMPOSE, "-f", "baidu-broker.yaml", "config", "--format", "json"], cwd=ROOT,
            env={**os.environ, "BAIDU_BROKER_PORT": "18480"},
        )
        services = json.loads(result)["services"]
        self.assertEqual(set(services), {"baidu-broker"})
        broker = services["baidu-broker"]
        self.assertIn("app.baidu_broker:app", broker["command"])
        self.assertIn("--no-access-log", broker["command"])
        self.assertTrue(broker["read_only"])
        self.assertEqual(len(broker["ports"]), 1)
        self.assertEqual(broker["ports"][0]["host_ip"], "127.0.0.1")
        self.assertEqual(str(broker["ports"][0]["published"]), "18480")
        self.assertEqual(set(broker["environment"]), {
            "BAIDU_CLIENT_ID_FILE", "BAIDU_CLIENT_SECRET_FILE", "BAIDU_GRANT_KEY_FILE",
        })
        self.assertEqual(len(broker["secrets"]), 3)
        self.assertFalse(broker.get("volumes"))

    def test_compose(self):
        result = subprocess.check_output(
            [*COMPOSE, "-f", "compose.yaml", "config", "--format", "json"], cwd=ROOT,
            env={**os.environ, "CINEMA_BIND_IP": "127.0.0.1", "CINEMA_SETUP_PORT": "18443",
                 "CINEMA_LAN_PORT": "18090", "CINEMA_OPENLIST_PORT": "18444", "CINEMA_MOVIES_DIR": "./movies"},
        )
        services = json.loads(result)["services"]
        self.assertEqual(set(services), {"init", "web", "api", "jellyfin", "openlist"})
        for name, service in services.items():
            self.assertRegex(service["image"], r":v?\d+\.\d+\.\d+$")
            self.assertEqual(service["pull_policy"], "never")
            self.assertNotIn("build", service)
            self.assertNotEqual(service.get("network_mode"), "host")
            self.assertNotIn("docker.sock", str(service))
            if name != "web":
                self.assertNotIn("ports", service)
        self.assertEqual(services["init"]["network_mode"], "none")
        self.assertEqual(
            {(p["host_ip"], str(p["published"]), p["target"]) for p in services["web"]["ports"]},
            {("127.0.0.1", "18443", 8443), ("127.0.0.1", "18444", 8444), ("127.0.0.1", "18090", 8081)},
        )
        api = services["api"]["environment"]
        for key in ("CINEMA_SETUP", "CINEMA_BUNDLED"):
            self.assertEqual(api[key], "1")
        self.assertEqual(api["CINEMA_LAN_PORT"], "18090")
        self.assertEqual(api["CINEMA_OPENLIST_PORT"], "18444")
        self.assertEqual(api["CINEMA_SETUP_DIR"], "/setup-data")
        mounts = {s: {m["target"]: m for m in data["volumes"]} for s, data in services.items()}
        self.assertEqual(mounts["api"]["/setup-data"]["source"], str(ROOT / "setup-data"))
        self.assertTrue(mounts["web"]["/tls"]["read_only"])
        self.assertNotIn("/tls", mounts["api"])
        library = mounts["jellyfin"]
        self.assertEqual(library["/media/local"]["source"], str(ROOT / "movies"))
        self.assertEqual(library["/media/cloud"]["source"], mounts["api"]["/catalog"]["source"])
        self.assertTrue(all(library[path]["read_only"] for path in ("/media/local", "/media/cloud")))

    def test_gateway_boundaries(self):
        nginx = (ROOT / "nginx.setup.conf").read_text()
        setup, protected, shared = nginx.split("server {")[1:]
        for listener in (setup, protected):
            for directive in ("auth_request /internal/setup-access;", "proxy_set_header Cookie $http_cookie;",
                              "ssl_certificate /tls/server.crt;", "proxy_set_header X-Forwarded-Proto https;",
                              "location ^~ /internal { return 404; }", "access_log off;"):
                self.assertIn(directive, listener)
        for directive in ("<html data-cinema-only", "location = / { return 303 /cinema; }",
                          "location ^~ /api/admin/", "location ^~ /api/cinema/", "location /api/ { return 404; }"):
            self.assertIn(directive, setup)
        self.assertIn("listen 8444 ssl;", protected)
        self.assertIn("set $openlist openlist:5244;", protected)
        proxied = protected.split("location / {")[1]
        for directive in ('proxy_set_header Cookie "";', "proxy_set_header Authorization $http_authorization;",
                          "proxy_hide_header Set-Cookie;", "proxy_pass http://$openlist;"):
            self.assertIn(directive, proxied)
        self.assertNotIn("auth_request off;", proxied)
        self.assertIn("auth_request /internal/cinema-access;", shared)
        self.assertIn("location ^~ /api/cinema/transfers { return 403; }", shared)
        self.assertNotIn("$http_cookie", shared)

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

    def test_installers(self):
        # A stand-in CLI checks file selection and command flow without building or starting anything.
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "bundle"
            cli = Path(folder) / "docker"
            cli.write_text("""#!/bin/sh
case "$1 $2" in
    "compose -f")
        case "$4" in
            config) exec "$COMPOSE_TEST_BIN" -f "$3" config "$5" ;;
            up|port) exit 0 ;;
        esac ;;
    "image inspect") echo linux/arm64 ;;
    "image save") test "$3" = --platform && echo "$7" > "$6" ;;
    "image load") test -s "$4" ;;
    "version --format") echo linux/arm64 ;;
    "build --platform") exit 0 ;;
    *) exit 1 ;;
esac
""")
            cli.chmod(0o700)
            # Use Compose's own image list, even when it is installed as a Docker plugin.
            if len(COMPOSE) == 1:
                command = COMPOSE[0]
            else:
                command = Path(folder) / "compose"
                command.write_text('#!/bin/sh\nPATH="$ORIGINAL_PATH" exec docker compose "$@"\n')
                command.chmod(0o700)
            env = {**os.environ, "PATH": folder + os.pathsep + os.environ["PATH"],
                   "ORIGINAL_PATH": os.environ["PATH"], "COMPOSE_TEST_BIN": str(command),
                   "CINEMA_BAIDU_PUBLIC_ORIGIN": "https://auth.example.test",
                   "CINEMA_115_APP_ID": "00123456", "CINEMA_QUARK_CONFIG_FILE": "do-not-distribute-this",
                   "BAIDU_CLIENT_SECRET": "do-not-distribute-this"}
            subprocess.run(["sh", ROOT / "package.sh", "linux/arm64", out], check=True, env=env)
            self.assertEqual({x.name for x in out.iterdir()}, {
                "compose.yaml", "nginx.setup.conf", "init.py", "install.sh", "README.md",
                "api.tar", "web.tar", "openlist.tar", "jellyfin.tar", "platform", "SHA256SUMS",
            })
            self.assertIn("CINEMA_BAIDU_BROKER:-https://auth.example.test}", (out / "compose.yaml").read_text())
            self.assertIn("CINEMA_115_APP_ID:-00123456}", (out / "compose.yaml").read_text())
            for value in ["0", "0" * 32, "1" * 33, "1 2", "123\n", "123|", "123}"]:
                invalid = subprocess.run(["sh", ROOT / "package.sh", "linux/arm64", Path(folder) / "bad"],
                                         env={**env, "CINEMA_115_APP_ID": value}, capture_output=True)
                self.assertEqual(invalid.returncode, 2)
                self.assertFalse((Path(folder) / "bad").exists())
            self.assertFalse(any(b"do-not-distribute-this" in x.read_bytes() for x in out.iterdir()))
            subprocess.run(["sh", out / "install.sh"], check=True, env=env)
            for value in ["http://unsafe.test", "https://id:pw@auth.test", "https://host.test/path",
                          "https://x.test\ninjected", "https://x.test?secret", "https://x.test|extra"]:
                invalid = subprocess.run(["sh", ROOT / "package.sh", "linux/arm64", Path(folder) / "bad"],
                                         env={**env, "CINEMA_BAIDU_PUBLIC_ORIGIN": value}, capture_output=True)
                self.assertEqual(invalid.returncode, 2)
                self.assertFalse((Path(folder) / "bad").exists())
            (out / "api.tar").write_text("changed")
            failed = subprocess.run(["sh", out / "install.sh"], env=env, capture_output=True)
            self.assertNotEqual(failed.returncode, 0)


if __name__ == "__main__":
    unittest.main()
