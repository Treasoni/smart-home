"""No executable, live profile or NAS is used by these tests."""
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import fnos_cli_check as check
else:
    import fnos_cli_check as check


class CliCheck(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cli = Path(folder.name) / "fnos-cli"
        self.cli.write_bytes(b"\x7fELF")
        self.cli.chmod(0o700)
        self.args = ["--profile", "private-home", "--origin", "https://private.test:5667/",
                     "--cli", str(self.cli)]
        run = patch.object(check.subprocess, "run")
        self.run = run.start()
        self.addCleanup(run.stop)

    def invoke(self, expected, args=None):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = check.main(self.args if args is None else args)
        self.assertEqual(errors.getvalue(), "")
        self.assertNotIn("private", output.getvalue())
        self.assertNotIn(str(self.cli), output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(set(report), {"status", "advice"})
        self.assertEqual(report["status"], expected)
        self.assertEqual(code, {"authorized": 0, "unavailable": 1, "unknown": 2}[expected])

    def test_only_status_and_no_inherited_endpoint_or_secrets(self):
        self.run.return_value = subprocess.CompletedProcess([], 0, b'{"authorized":true,'
            b'"baiduUser":{"baidu_name":"private-user"},"appUser":{"deviceId":"private-id"}}', b"private-debug")
        with patch.dict(os.environ, {"FNOS_CLI_CONFIG_DIR": "/test", "FNOS_CLI_HOST": "private-elsewhere",
                                     "FNOS_CLI_TLS_INSECURE": "1", "FNOS_CLI_ALLOW_INSECURE_HTTP": "1",
                                     "TOKEN": "private-token"}, clear=True):
            self.invoke("authorized")
        self.run.assert_called_once_with(
            [str(self.cli), "--profile", "private-home", "--host", "private.test", "--port", "5667",
             "--scheme", "https", "baidu-netdisk", "status"],
            env={"FNOS_CLI_CONFIG_DIR": "/test", "TRIM_CLI_DISTRIBUTION": "fnos"},
            shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=15, check=False)

    def test_requires_explicit_profile_origin_and_native_binary(self):
        for invalid in ("", "--yes", "../private", "private home", "private;id", "private\n"):
            self.invoke("unknown", self.args[:1] + [invalid] + self.args[2:])
        for invalid in ("http://private.test", "https://private@host", "https://private.test/?",
                        "https://private.test#private", "https://private.test:0", "https://--yes",
                        "https://private.test/a", "https://private.test:65536", "https://private.test\n"):
            self.invoke("unknown", self.args[:3] + [invalid] + self.args[4:])
        for invalid in ([], self.args[2:], self.args[:-2], self.args + ["--yes"], self.args[:-1] + ["fnos-cli"]):
            self.invoke("unknown", invalid)
        self.cli.write_bytes(b"#!/bin/sh")
        self.invoke("unknown")
        self.run.assert_not_called()

    def test_only_explicit_boolean_with_successful_result_is_decisive(self):
        for state in (True, False):
            data = {"authorized": state, "authorizationPath": "private-path"}
            output = json.dumps({"result": "succ", "data": data}).encode()
            self.run.return_value = subprocess.CompletedProcess([], 0, output)
            self.invoke("authorized" if state else "unavailable")
        for raw in (b"private", b"[true]", b"\xff", b'{"authorized":1}', b'{"authorized":"false"}',
                    b'{"authorized":false,"authorized":true}', b'{"authorized":true,"result":"fail"}',
                    b'{"authorized":true,"status":403}', b'{"authorized":true,"other":NaN}',
                    b'{"authorized":true,"code":401}', b'{"data":{"authorized":true},"errno":-6}',
                    b'{"data":{"authorized":true},"ok":false}', b'{"data":null}', b'{"authorized":null}',
                    b'{"authorized":true}' + b" " * 65536):
            self.run.return_value = subprocess.CompletedProcess([], 0, raw)
            self.invoke("unknown")

    def test_failure_never_retries_or_relays_diagnostics(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, b'{"authorized":true}', b"private details")
        self.invoke("unknown")
        for failure in (OSError("private-error"), subprocess.TimeoutExpired(["private"], 15, b"private")):
            self.run.side_effect = failure
            self.invoke("unknown")
        self.assertEqual(self.run.call_count, 3)


if __name__ == "__main__":
    unittest.main()
