"""Build an internal, offline-capable Home APK with the Android SDK and JDK 17+."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MAVEN = "https://repo.maven.apache.org/maven2/"
DEPS = {
    "com/google/zxing/core/3.5.4/core-3.5.4.jar":
        "71de5d89341b5fcf5dd89da7f44e84d825d0e084cdf3ec77c9abe26b0f0ceb13",
    "com/squareup/okhttp3/okhttp/4.12.0/okhttp-4.12.0.jar":
        "b1050081b14bb7a3a7e55a4d3ef01b5dcfabc453b4573a4fc019767191d5f4e0",
    "com/squareup/okio/okio-jvm/3.6.0/okio-jvm-3.6.0.jar":
        "67543f0736fc422ae927ed0e504b98bc5e269fda0d3500579337cb713da28412",
    "org/jetbrains/kotlin/kotlin-stdlib/1.9.25/kotlin-stdlib-1.9.25.jar":
        "f9cdcdbff1f5de85380ae526977e683726c2aa42db1ed6e6e50ae89e496e95fd",
}


def jars(directory, offline):
    directory.mkdir(parents=True, exist_ok=True)
    for name, sha in DEPS.items():
        jar = directory / Path(name).name
        if not jar.exists() and not offline:
            with urllib.request.urlopen(MAVEN + name, timeout=45) as response:
                data = response.read(8 * 1024 * 1024)
            if hashlib.sha256(data).hexdigest() != sha:
                raise SystemExit("Dependency checksum mismatch: " + name)
            jar.write_bytes(data)
        if not jar.is_file() or hashlib.sha256(jar.read_bytes()).hexdigest() != sha:
            raise SystemExit("Missing or unverified dependency: " + name)
        yield jar


def run(*args):
    subprocess.run([str(a) for a in args], check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "workspace" / "home-android")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--test", action="store_true", help="Run pairing and TLS tests before packaging")
    args = parser.parse_args()
    sdk = Path(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
               or Path.home() / "Library/Android/sdk")
    tools = sdk / "build-tools" / os.environ.get("BUILD_TOOLS_VERSION", "36.0.0")
    android = next((p for p in (sdk / "platforms").glob("android-37*/android.jar")
                    if p.parent.name in {"android-37.0", "android-37"}), None)
    if not android or not tools.is_dir():
        parser.error("Install Android SDK Platform 37 and Build Tools 36.0.0, or set BUILD_TOOLS_VERSION")
    studio = Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home")
    if not os.environ.get("JAVA_HOME") and studio.is_dir():
        os.environ["JAVA_HOME"] = str(studio)
    if os.environ.get("JAVA_HOME"):
        os.environ["PATH"] = str(Path(os.environ["JAVA_HOME"]) / "bin") + os.pathsep + os.environ["PATH"]
    if not shutil.which("javac") or subprocess.run(["javac", "-version"], capture_output=True).returncode:
        parser.error("Set JAVA_HOME to a JDK 17+ installation before building")
    os.umask(0o077)
    out = args.output.resolve()
    dependencies = list(jars(out / "maven", args.offline))
    with tempfile.TemporaryDirectory(dir=out) as temp:
        tmp = Path(temp)
        def tool(name):
            return shutil.which(name, path=str(tools)) or str(tools / name)

        resources = tmp / "res"
        shutil.copytree(HERE / "res", resources)
        (resources / "drawable-nodpi").mkdir()
        shutil.copyfile(ROOT / "apps/web/public/home-192.png", resources / "drawable-nodpi/home.png")
        run(tool("aapt2"), "compile", "--dir", resources, "-o", tmp / "res.zip")
        run(tool("aapt2"), "link", "--manifest", HERE / "AndroidManifest.xml", "-I", android,
            "--java", tmp / "generated", "-o", tmp / "base.apk", tmp / "res.zip")
        classes = tmp / "classes"
        run("javac", "--release", "17", "-encoding", "UTF-8", "-g:none",
            "-classpath", os.pathsep.join(map(str, [android, *dependencies])), "-d", classes,
            *sorted((HERE / "src").rglob("*.java")), *sorted((tmp / "generated").rglob("*.java")))
        if args.test:
            cp = os.pathsep.join(map(str, [classes, *dependencies]))
            run("javac", "--release", "17", "-encoding", "UTF-8", "-classpath", cp, "-d", tmp / "tests",
                *sorted((HERE / "tests").glob("*.java")))
            run("java", "-ea", "-classpath", str(tmp / "tests") + os.pathsep + cp, "home.lan.LinkTest")
        run("jar", "cf", tmp / "home.jar", "-C", classes, ".")
        run(tool("d8"), "--min-api", "28", "--lib", android, "--output", tmp, tmp / "home.jar", *dependencies)
        with zipfile.ZipFile(tmp / "base.apk", "a") as apk:
            apk.write(HERE / "LICENSE-Apache-2.0.txt", "assets/LICENSE-Apache-2.0.txt")
            apk.write(ROOT / "THIRD_PARTY_NOTICES.md", "assets/THIRD_PARTY_NOTICES.md")
            for dex in sorted(tmp.glob("classes*.dex")):
                apk.write(dex, dex.name)
        run(tool("zipalign"), "-f", "4", tmp / "base.apk", tmp / "aligned.apk")
        key = out / "internal-only.p12"
        if not key.exists():
            run("keytool", "-genkeypair", "-storetype", "PKCS12", "-keystore", key, "-alias", "internal",
                "-storepass", "android", "-keyalg", "RSA", "-keysize", "3072", "-validity", "3650",
                "-dname", "CN=Home internal testing")
        dest = out / "Home-internal.apk"
        run(tool("apksigner"), "sign", "--ks", key, "--ks-pass", "pass:android", "--out", dest, tmp / "aligned.apk")
        run(tool("apksigner"), "verify", dest)
        print("Home APK", dest, "\nSHA256", hashlib.sha256(dest.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
