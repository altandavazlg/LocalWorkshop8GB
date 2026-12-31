"""Builds the desktop window and the setup program: python build_release.py [output folder]

Uses the C# compiler that is part of Windows. The interface must be built first (npm run build in
workspace/ui). The result, release/LocalWorkshop8GB-Setup.exe, is the only file users need.
"""
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DESKTOP, WORKSPACE = ROOT / "desktop", ROOT / "workspace"
FRAMEWORK = Path(os.environ["SystemRoot"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319"
# Exactly what the program needs. Everything that is not listed stays out of the setup program.
FILES = ["workspace/manifest.json", "workspace/setup_env.py", "workspace/app/*.py", "workspace/app/*.txt",
         "workspace/stage0/*.py", "workspace/workflows/*.json", "workspace/ui/dist/**/*",
         "start_workshop.cmd", "setup_workshop.cmd", "LICENSE"]


def compile_cs(out, sources, references, *more):
    command = [str(FRAMEWORK / "csc.exe"), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
               "/warnaserror+", "/codepage:65001", f"/out:{out}", f"/win32icon:{DESKTOP / 'icon.ico'}",
               f"/win32manifest:{DESKTOP / 'app.manifest'}", *(f"/reference:{r}" for r in references),
               *more, *map(str, sources)]
    if subprocess.run(command).returncode:
        sys.exit(f"{out.name} could not be built")


def main():
    version = json.loads((WORKSPACE / "manifest.json").read_text(encoding="utf-8"))["app"]["version"]
    name = json.loads((WORKSPACE / "manifest.json").read_text(encoding="utf-8"))["app"]["setup_file"]
    release = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "release"
    release.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        info = folder / "Version.cs"
        info.write_text('using System.Reflection;\n[assembly: AssemblyVersion("%s.0")]\n'
                        '[assembly: AssemblyTitle("Local AI Workshop")]\n'
                        '[assembly: AssemblyProduct("Local AI Workshop")]\n' % version, encoding="utf-8")
        parts = [DESKTOP / "webview2" / f"Microsoft.Web.WebView2.{n}.dll" for n in ("Core", "WinForms")]
        app = folder / "Local AI Workshop.exe"
        compile_cs(app, [DESKTOP / "App.cs", DESKTOP / "Common.cs", info], parts)
        payload = folder / "program.zip"
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(app, app.name)
            for f in [*parts, DESKTOP / "webview2" / "WebView2Loader.dll"]:
                z.write(f, f.name)
            z.write(DESKTOP / "webview2" / "LICENSE.txt", "licenses/WebView2.txt")
            for pattern in FILES:
                found = [f for f in sorted(ROOT.glob(pattern)) if f.is_file()]
                if not found:
                    sys.exit(f"Nothing matches {pattern}")
                for f in found:
                    z.write(f, f.relative_to(ROOT).as_posix())
        compile_cs(release / name, [DESKTOP / "Setup.cs", DESKTOP / "Common.cs", info],
                   ["System.IO.Compression.dll", "System.IO.Compression.FileSystem.dll",
                    "System.Web.Extensions.dll"], f"/resource:{payload},program.zip")
    print(f"{release / name}: version {version}, {(release / name).stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
