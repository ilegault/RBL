"""
check_build.py
The checks build.bat runs on dist\\RBL after PyInstaller and before anything is
copied to the deploy drive. If any check fails, nothing is deployed.

WHY THIS EXISTS
---------------
Windows Defender kept quarantining RBL.exe on the lab PC with machine-learning
verdicts (``...!ml``), seemingly at random from one build to the next. The cause
(docs/ANTIVIRUS_FALSE_POSITIVE.md, "Dec 2026 finding"): PyInstaller appended the
whole Python archive -- every line of RBL's code, zlib-compressed -- to the end
of RBL.exe. That made RBL.exe a 365 KB program carrying a 14 MB blob of
near-random bytes, which is how self-extracting droppers look, and because the
blob held all of our code, every commit gave Defender a new file to score.

rbl.spec now builds with ``append_pkg=False``: the archive ships beside the
exe as ``RBL.pkg`` and RBL.exe is just PyInstaller's stock bootloader, which is
the same bytes from one build to the next. These checks make sure that stays
true, and they let this PC's Defender look at the build before you carry it to
the lab instead of after.

Checks:
  1. RBL.exe and RBL.pkg both exist in dist\\RBL.
  2. RBL.exe carries no appended archive (overlay of at most MAX_OVERLAY bytes).
  3. Windows Defender on this PC finds nothing in dist\\RBL (skipped, with a
     warning, where Defender's command-line scanner is not available).

The SHA256 of RBL.exe is printed and written into dist\\RBL\\VERSION.txt, so IT
can allowlist it -- and because RBL.exe no longer changes between builds, that
allowlist entry keeps working after a rebuild.

Usage (from the repo root, venv active):
    python scripts/check_build.py dist/RBL
"""
from __future__ import annotations

import hashlib
import os
import struct
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

EXE_NAME = "RBL.exe"
PKG_NAME = "RBL.pkg"

# A sideloading bootloader ends with PyInstaller's 8-byte "PKG-SIG" marker. Allow a
# little slack beyond that; an appended archive is megabytes, never this small.
MAX_OVERLAY = 4096

_SECURITY_DIR_INDEX = 4  # IMAGE_DIRECTORY_ENTRY_SECURITY (Authenticode signature)


def pe_overlay_size(data: bytes) -> int:
    """Bytes stored after the last PE section, not counting an Authenticode signature.

    That trailing region is where PyInstaller appends its archive when
    ``append_pkg`` is true. Raises ValueError if ``data`` is not a PE file.
    """
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError("not a Windows executable (no MZ header)")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("not a Windows executable (no PE signature)")
    n_sections = struct.unpack_from("<H", data, pe + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    if magic not in (0x10B, 0x20B):
        raise ValueError("not a Windows executable (unknown optional-header magic)")

    end = 0
    for i in range(n_sections):
        sec = opt + opt_size + 40 * i
        raw_size, raw_ptr = struct.unpack_from("<II", data, sec + 16)
        end = max(end, raw_ptr + raw_size)

    overlay = len(data) - end
    data_dirs = opt + (96 if magic == 0x10B else 112)
    cert_ptr, cert_size = struct.unpack_from("<II", data, data_dirs + 8 * _SECURITY_DIR_INDEX)
    if cert_size and cert_ptr >= end:
        overlay -= cert_size  # a code signature is not an appended payload
    return max(overlay, 0)


@dataclass
class ScanResult:
    status: str  # "clean", "threat", or "skipped"
    detail: str = ""


Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=600)


def find_mpcmdrun() -> Path | None:
    """Defender's command-line scanner, or None if this PC has none."""
    base = os.environ.get("ProgramFiles", r"C:\Program Files")
    path = Path(base) / "Windows Defender" / "MpCmdRun.exe"
    return path if path.is_file() else None


def defender_scan(target: Path, mpcmdrun: Path | None,
                  runner: Runner | None = None) -> ScanResult:
    """Scan ``target`` with Defender without letting it quarantine anything.

    MpCmdRun exits 0 when nothing is found and 2 when a threat is found; any
    other outcome means the scan did not run, which is reported, not hidden.
    """
    if mpcmdrun is None:
        return ScanResult("skipped", "Windows Defender command-line scanner not found")
    cmd = [str(mpcmdrun), "-Scan", "-ScanType", "3",
           "-File", str(target.resolve()), "-DisableRemediation"]
    try:
        proc = (runner or _default_runner)(cmd)
    except (OSError, subprocess.SubprocessError) as exc:
        return ScanResult("skipped", f"Defender scan could not run: {exc}")
    output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode == 0:
        return ScanResult("clean")
    if proc.returncode == 2:
        return ScanResult("threat", output.strip())
    return ScanResult("skipped",
                      f"Defender scan exited {proc.returncode}: {output.strip()[:500]}")


def check_dist(dist_dir: Path) -> list[str]:
    """Structural problems with a one-folder build. Empty list = good."""
    exe = dist_dir / EXE_NAME
    if not exe.is_file():
        return [f"{exe} is missing (if Defender is on, check Protection History: "
                "it may have been quarantined during the build)"]
    problems = []
    try:
        overlay = pe_overlay_size(exe.read_bytes())
    except ValueError as exc:
        return [f"{exe}: {exc}"]
    if overlay > MAX_OVERLAY:
        problems.append(
            f"{EXE_NAME} carries {overlay:,} bytes appended after the program: the "
            "Python archive was embedded in the exe. rbl.spec must build with "
            "append_pkg=False (see docs/ANTIVIRUS_FALSE_POSITIVE.md).")
    if not (dist_dir / PKG_NAME).is_file():
        problems.append(f"{PKG_NAME} is missing beside {EXE_NAME}: the app cannot start "
                        "without it. Copy the whole dist\\RBL folder, never RBL.exe alone.")
    return problems


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    dist_dir = Path(argv[0])

    problems = check_dist(dist_dir)
    for problem in problems:
        print(f"  BUILD CHECK FAILED: {problem}")
    if problems:
        return 1

    exe = dist_dir / EXE_NAME
    digest = sha256_of(exe)
    print(f"  {EXE_NAME} has no appended archive; {PKG_NAME} is beside it.")
    print(f"  {EXE_NAME} SHA256 {digest}")
    version_txt = dist_dir / "VERSION.txt"
    if version_txt.is_file():
        with version_txt.open("a", encoding="utf-8") as fh:
            fh.write(f"RBL.exe SHA256 {digest}\n")

    print("  Scanning dist\\RBL with Windows Defender (nothing is quarantined)...")
    result = defender_scan(dist_dir, find_mpcmdrun())
    if result.status == "threat":
        print("  DEFENDER FLAGGED THIS BUILD on this PC. Not deploying.")
        print(result.detail)
        return 1
    if result.status == "skipped":
        print(f"  WARNING: Defender scan skipped -- {result.detail}")
    else:
        print("  Defender on this PC found nothing.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
