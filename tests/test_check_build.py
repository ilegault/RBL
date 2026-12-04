"""build.bat's post-build checks (scripts/check_build.py).

What they guard: Defender kept quarantining RBL.exe because PyInstaller had
appended the whole Python archive -- 14 MB of compressed bytes holding all of
RBL's code -- to the exe. rbl.spec now ships it beside the exe as RBL.pkg. These
tests build tiny real PE files to check that an appended archive is caught, a
sideloaded build passes, and a Defender hit stops the deploy.
"""
import importlib.util
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "check_build", ROOT / "scripts" / "check_build.py")
assert _spec is not None and _spec.loader is not None
cb = importlib.util.module_from_spec(_spec)
sys.modules["check_build"] = cb  # dataclasses look the module up by name
_spec.loader.exec_module(cb)


def make_pe(section_bytes: int = 0x400, overlay: bytes = b"",
            cert: bytes = b"") -> bytes:
    """A minimal 64-bit PE: DOS header, PE header, one section, then extras."""
    e_lfanew = 0x40
    opt_size = 240  # PE32+ optional header with 16 data directories
    dos = bytearray(e_lfanew)
    dos[:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, e_lfanew)
    coff = b"PE\0\0" + struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, opt_size, 0x22)
    opt = bytearray(opt_size)
    struct.pack_into("<H", opt, 0, 0x20B)
    headers_len = e_lfanew + len(coff) + opt_size + 40
    raw_ptr = 0x200
    section_end = raw_ptr + section_bytes
    if cert:
        # Security directory entry: file offset + size of the Authenticode blob.
        struct.pack_into("<II", opt, 112 + 8 * 4, section_end + len(overlay), len(cert))
    sec = bytearray(40)
    sec[:5] = b".text"
    struct.pack_into("<II", sec, 16, section_bytes, raw_ptr)
    head = bytes(dos) + coff + bytes(opt) + bytes(sec)
    assert len(head) == headers_len
    return head + b"\0" * (raw_ptr - len(head)) + b"\x90" * section_bytes + overlay + cert


# --- pe_overlay_size -------------------------------------------------------

def test_overlay_is_zero_for_a_plain_exe():
    assert cb.pe_overlay_size(make_pe()) == 0


def test_overlay_measures_an_appended_archive():
    assert cb.pe_overlay_size(make_pe(overlay=b"\xab" * 50_000)) == 50_000


def test_a_code_signature_is_not_counted_as_overlay():
    assert cb.pe_overlay_size(make_pe(cert=b"\x01" * 3000)) == 0
    assert cb.pe_overlay_size(make_pe(overlay=b"x" * 100, cert=b"\x01" * 3000)) == 100


@pytest.mark.parametrize("junk", [b"", b"hello", b"MZ" + b"\0" * 100])
def test_non_executables_are_rejected(junk):
    with pytest.raises(ValueError):
        cb.pe_overlay_size(junk)


# --- check_dist ------------------------------------------------------------

def write_dist(tmp_path: Path, exe: bytes | None, pkg: bool) -> Path:
    dist = tmp_path / "RBL"
    dist.mkdir()
    if exe is not None:
        (dist / "RBL.exe").write_bytes(exe)
    if pkg:
        (dist / "RBL.pkg").write_bytes(b"archive")
    return dist


def test_sideloaded_build_passes(tmp_path):
    # The bootloader's 8-byte PKG-SIG marker is all a sideloading exe carries.
    dist = write_dist(tmp_path, make_pe(overlay=b"MEI\015\013\012\013\016"), pkg=True)
    assert cb.check_dist(dist) == []


def test_archive_embedded_in_the_exe_fails(tmp_path):
    dist = write_dist(tmp_path, make_pe(overlay=b"\xab" * 2_000_000), pkg=False)
    problems = cb.check_dist(dist)
    assert any("append_pkg=False" in p for p in problems)
    assert any("RBL.pkg is missing" in p for p in problems)


def test_missing_exe_points_at_quarantine(tmp_path):
    dist = write_dist(tmp_path, None, pkg=True)
    problems = cb.check_dist(dist)
    assert len(problems) == 1 and "quarantined" in problems[0]


# --- defender_scan ---------------------------------------------------------

def fake_runner(returncode: int, stdout: str = ""):
    calls = []

    def run(cmd):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode, stdout, "")
    return run, calls


def test_defender_clean(tmp_path):
    run, calls = fake_runner(0)
    result = cb.defender_scan(tmp_path, Path("MpCmdRun.exe"), run)
    assert result.status == "clean"
    # Never let the build-time scan quarantine anything: it only reports.
    assert "-DisableRemediation" in calls[0]


def test_defender_threat_is_reported_with_its_name(tmp_path):
    run, _ = fake_runner(2, "Threat  : Trojan:Win32/Bearfoos.B!ml")
    result = cb.defender_scan(tmp_path, Path("MpCmdRun.exe"), run)
    assert result.status == "threat"
    assert "Bearfoos" in result.detail


def test_defender_unavailable_is_skipped_not_passed(tmp_path):
    assert cb.defender_scan(tmp_path, None).status == "skipped"
    run, _ = fake_runner(5, "access denied")
    assert cb.defender_scan(tmp_path, Path("MpCmdRun.exe"), run).status == "skipped"


# --- main ------------------------------------------------------------------

def test_main_refuses_a_flagged_build(tmp_path, monkeypatch):
    dist = write_dist(tmp_path, make_pe(), pkg=True)
    monkeypatch.setattr(cb, "find_mpcmdrun", lambda: Path("MpCmdRun.exe"))
    monkeypatch.setattr(cb, "_default_runner", fake_runner(2, "Threat found")[0])
    assert cb.main([str(dist)]) == 1


def test_main_records_the_exe_hash_in_version_txt(tmp_path, monkeypatch):
    dist = write_dist(tmp_path, make_pe(), pkg=True)
    (dist / "VERSION.txt").write_text("RBL version 4.7\n", encoding="utf-8")
    monkeypatch.setattr(cb, "find_mpcmdrun", lambda: None)
    assert cb.main([str(dist)]) == 0
    text = (dist / "VERSION.txt").read_text(encoding="utf-8")
    assert f"RBL.exe SHA256 {cb.sha256_of(dist / 'RBL.exe')}" in text


# --- the build files -------------------------------------------------------

def test_build_bat_checks_before_it_deploys():
    bat = (ROOT / "build.bat").read_text(encoding="utf-8", errors="ignore")
    assert bat.index(r"scripts\check_build.py dist\RBL") < bat.index('xcopy /E /I /Y "dist"')
