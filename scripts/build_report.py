#!/usr/bin/env python3
"""Build and render a preserved report snapshot with a verified Tectonic release.

Default resource access is cache-only. --allow-resource-download permits missing
files from the pinned bundle, and both cache states remain recorded. This tool
does not assert visual approval or byte-identical PDFs across independent builds.
It never edits the original TeX, supplied style, bibliography, or figures.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback
import urllib.request


ROOT = Path(__file__).resolve().parent.parent
COMPILER_VERSION = "0.17.0"
RELEASE_URL = "https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%400.17.0/tectonic-0.17.0-aarch64-unknown-linux-musl.tar.gz"
RELEASE_SHA256 = "b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8"
COMPILER_CACHE = Path("/tmp/bpos-tectonic-0.17.0")
BUNDLE_URL = "https://relay.fullyjustified.net/default_bundle_v33.tar"
# Tectonic's recorded bundle identity, not a claim about the tar's SHA-256.
BUNDLE_IDENTITY = "6ffe055852f8faf66c0acbe1a7fb27f87b869a90bad1204f3bf4d9683f597c7c"
BUNDLE_MARKER = "bundles/hashes/https,58,,47,,47,relay.fullyjustified.net,47,default_bundle_v33.tar"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def save(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def verify_release(path):
    actual = digest(path)
    require(actual == RELEASE_SHA256, f"Tectonic archive checksum mismatch: {actual}")
    return actual


def compiler():
    require(platform.system() == "Linux" and platform.machine() == "aarch64",
            "the pinned compiler archive supports Linux ARM64 only")
    if not COMPILER_CACHE.exists():
        COMPILER_CACHE.mkdir(mode=0o700)
    directory = COMPILER_CACHE.lstat()
    require(stat.S_ISDIR(directory.st_mode) and directory.st_uid == os.getuid(),
            "compiler cache must be an owned directory, not a symlink")
    archive_path = COMPILER_CACHE / "release.tar.gz"
    downloaded = False
    if not archive_path.exists():
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=COMPILER_CACHE, prefix="download-", delete=False) as target:
                temporary = Path(target.name)
                request = urllib.request.Request(RELEASE_URL, headers={"User-Agent": "BackpressureOS-report-builder/1"})
                deadline = time.monotonic() + 180
                size = 0
                with urllib.request.urlopen(request, timeout=30) as response:
                    while block := response.read(1024 * 1024):
                        size += len(block)
                        require(size <= 100 * 1024 * 1024 and time.monotonic() <= deadline,
                                "compiler download exceeded size or time bound")
                        target.write(block)
            verify_release(temporary)
            os.link(temporary, archive_path)  # exclusive publication; no cached file replaced
            downloaded = True
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    require(stat.S_ISREG(archive_path.lstat().st_mode), "compiler archive must be a regular file")
    verify_release(archive_path)
    executable = COMPILER_CACHE / "tectonic"
    with tarfile.open(archive_path, "r:gz") as archive:
        candidates = [member for member in archive.getmembers() if Path(member.name).name == "tectonic"]
        require(len(candidates) == 1 and candidates[0].isfile(), "archive must contain one regular tectonic executable")
        member = candidates[0]
        require(0 < member.size <= 100 * 1024 * 1024, "invalid executable size in archive")
        stream = archive.extractfile(member)
        require(stream is not None, "compiler payload unavailable")
        payload = stream.read()
    payload_hash = hashlib.sha256(payload).hexdigest()
    if not executable.exists():
        with executable.open("xb") as output:
            output.write(payload)
        executable.chmod(0o700)
    require(stat.S_ISREG(executable.lstat().st_mode) and digest(executable) == payload_hash,
            "cached compiler does not match the verified archive payload")
    require(os.access(executable, os.X_OK), "verified cached compiler is not executable")
    return executable, {"version": COMPILER_VERSION, "url": RELEASE_URL,
                        "archive": str(archive_path), "archive_sha256": RELEASE_SHA256,
                        "archive_member": member.name, "executable_sha256": payload_hash,
                        "archive_downloaded_this_build": downloaded}


def source_snapshot(source, output):
    directory = source.parent
    files = sorted(path for path in directory.rglob("*") if path.is_file())
    require(source in files, "main source file is absent")
    require(not any(path.is_symlink() for path in directory.rglob("*")),
            "source snapshot must contain regular files/directories without symlinks")
    destination = output / "source"
    destination.mkdir()
    hashes = {}
    for path in files:
        name = path.relative_to(directory)
        hashes[str(name)] = digest(path)
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        require(digest(target) == hashes[str(name)], f"source changed during snapshot: {name}")
    save(output / "source-sha256.json", hashes)
    with tarfile.open(output / "source.tar.gz", "w:gz") as archive:
        for name in hashes:
            archive.add(destination / name, arcname=name, recursive=False)
    return destination / source.name, hashes


def cache_state(cache):
    if not cache.exists():
        return {"root": str(cache), "bundle_identity": None, "files": {}}
    files = {}
    for path in sorted(cache.rglob("*")):
        if path.is_file() and not path.is_symlink():
            files[str(path.relative_to(cache))] = {"sha256": digest(path), "bytes": path.stat().st_size}
    marker = cache / BUNDLE_MARKER
    identity = marker.read_text().strip() if marker.is_file() else None
    return {"root": str(cache), "bundle_identity": identity, "files": files}


def page_count(text):
    matches = re.findall(r"^Pages:\s*(\d+)\s*$", text, re.MULTILINE)
    require(len(matches) == 1, "pdfinfo did not report exactly one page count")
    count = int(matches[0])
    require(1 <= count <= 5, f"report has {count} pages; required 1..5 including references")
    return count


def letter_pages(text, count):
    matches = re.findall(r"^Page\s+(\d+)\s+size:\s*([0-9.]+)\s+x\s+([0-9.]+)\s+pts", text, re.MULTILINE)
    sizes = {int(number): [float(width), float(height)] for number, width, height in matches}
    require(len(matches) == count and set(sizes) == set(range(1, count + 1)),
            "pdfinfo did not report every individual page size")
    require(all(abs(width - 612) <= .01 and abs(height - 792) <= .01 for width, height in sizes.values()),
            "every report page must be portrait US Letter (612 x 792 points)")
    return sizes


def png_dimensions(path):
    with Path(path).open("rb") as image:
        header = image.read(24)
    require(len(header) == 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR",
            f"invalid PNG header: {path}")
    width, height = struct.unpack(">II", header[16:24])
    require(min(width, height) > 0 and max(width, height) == 1400,
            f"preview must have a 1400-pixel longest side: {path}")
    return [width, height]


def build(args):
    source = args.source.resolve()
    output = args.output.resolve()
    require(source.is_file() and source.suffix.lower() == ".tex", "source must be an existing TeX file")
    require(not output.is_relative_to(source.parent), "output must be outside the original source directory")
    output.mkdir(parents=True, exist_ok=False)
    commands = []
    result = {"schema": "bpos-report-build-v1", "passed": False, "visual_review_pending": True,
              "page_limit_including_references": 5, "required_page_size_points": [612, 792],
              "preview_max_dimension_pixels": 1400, "source": str(source),
              "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "allow_resource_download": args.allow_resource_download, "error": None}
    cache = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "tectonic"
    source_hashes = None
    environment = os.environ.copy()
    reproducible = {"SOURCE_DATE_EPOCH": "0", "FORCE_SOURCE_DATE": "1", "TZ": "UTC", "LC_ALL": "C"}
    environment.update(reproducible)
    result["controlled_environment"] = reproducible
    result["bundle"] = {"url": BUNDLE_URL, "expected_identity": BUNDLE_IDENTITY,
                        "identity_interpretation": "Tectonic bundle marker, not asserted to be the archive SHA-256"}

    def run(argv, logfile, cwd):
        record = {"argv": [str(value) for value in argv], "cwd": str(cwd),
                  "started_mono_ns": time.monotonic_ns(), "exit_code": None, "timed_out": False}
        commands.append(record)
        save(output / "commands.json", commands)
        try:
            with (output / logfile).open("x") as log:
                completed = subprocess.run(record["argv"], cwd=cwd, env=environment,
                                           stdout=log, stderr=subprocess.STDOUT, timeout=args.timeout_seconds,
                                           check=False)
            record["exit_code"] = completed.returncode
            require(completed.returncode == 0, f"command failed ({completed.returncode}); see {logfile}")
        except subprocess.TimeoutExpired:
            record["timed_out"] = True
            raise
        finally:
            record["ended_mono_ns"] = time.monotonic_ns()
            save(output / "commands.json", commands)
        return (output / logfile).read_text(errors="replace")

    try:
        snapshot, source_hashes = source_snapshot(source, output)
        executable, provenance = compiler()
        result["compiler"] = provenance
        before = cache_state(cache)
        save(output / "tex-cache-before.json", before)
        require(before["bundle_identity"] in (None, BUNDLE_IDENTITY), "existing TeX cache has a different pinned bundle identity")
        require(args.allow_resource_download or before["bundle_identity"] == BUNDLE_IDENTITY,
                "pinned bundle is not cached; use --allow-resource-download explicitly to populate it")
        version = run([executable, "--version"], "compiler-version.log", output)
        require(re.search(r"\btectonic\s+0\.17\.0\b", version, re.IGNORECASE) is not None, "compiler version differs from pinned release")
        pdfinfo = shutil.which("pdfinfo")
        pdftoppm = shutil.which("pdftoppm")
        require(pdfinfo is not None and pdftoppm is not None, "pdfinfo and pdftoppm must already be installed")
        result["pdf_tools"] = {"pdfinfo": {"path": pdfinfo, "sha256": digest(pdfinfo)},
                               "pdftoppm": {"path": pdftoppm, "sha256": digest(pdftoppm)}}
        run([pdfinfo, "-v"], "pdfinfo-version.log", output)
        run([pdftoppm, "-v"], "pdftoppm-version.log", output)
        argv = [executable, "--keep-logs", "--keep-intermediates", "--bundle", BUNDLE_URL,
                "--outdir", output, snapshot]
        if not args.allow_resource_download:
            argv.append("--only-cached")
        run(argv, "compiler.log", snapshot.parent)
        pdf = output / source.with_suffix(".pdf").name
        require(pdf.is_file() and pdf.stat().st_size > 0, "compiler did not produce the expected PDF")
        count = page_count(run([pdfinfo, pdf], "pdfinfo.log", output))
        result["page_count"] = count
        sizes = letter_pages(run([pdfinfo, "-f", "1", "-l", str(count), pdf], "pdfinfo-pages.log", output), count)
        result["page_sizes_points"] = sizes
        previews = output / "previews"
        previews.mkdir()
        run([pdftoppm, "-f", "1", "-l", str(count), "-png", "-scale-to", "1400", pdf, previews / "page"],
            "render.log", output)
        rendered = sorted(previews.glob("page-*.png"))
        require(len(rendered) == count and {int(path.stem.split("-")[-1]) for path in rendered} == set(range(1, count + 1)),
                "renderer did not produce exactly one PNG for each page")
        result["previews"] = [{"file": str(path.relative_to(output)), "dimensions": png_dimensions(path),
                               "sha256": digest(path)} for path in rendered]
        result["pdf"] = {"file": pdf.name, "sha256": digest(pdf), "bytes": pdf.stat().st_size}
        after = cache_state(cache)
        save(output / "tex-cache-after.json", after)
        require(after["bundle_identity"] == BUNDLE_IDENTITY, "compiler used a different bundle identity")
        require(digest(executable) == provenance["executable_sha256"], "compiler changed during build")
        require(all(digest(source.parent / name) == value for name, value in source_hashes.items()),
                "original source changed during build; preserved snapshot remains available")
        result["source_bytes_unchanged"] = True
        result["passed"] = True
    except BaseException as error:
        result["error"] = f"{type(error).__name__}: {error}"
        (output / "failure.txt").write_text(traceback.format_exc())
    finally:
        if not (output / "tex-cache-after.json").exists():
            try:
                save(output / "tex-cache-after.json", cache_state(cache))
            except Exception as error:
                result["cache_snapshot_error"] = str(error)
        result["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        result["limitations"] = ("Successful build validates compilation, page count, page size and preview coverage only. "
                                 "Visual inspection, final content/receipt review and user approval remain pending. "
                                 "Compiler/source/cache identities are preserved; byte-identical independent PDF rebuilds have not been verified.")
        save(output / "commands.json", commands)
        save(output / "provenance.json", result)
        save(output / "verification.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "output/final-report/source/main.tex")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-resource-download", action="store_true")
    parser.add_argument("--timeout-seconds", type=int, default=180)
    args = parser.parse_args()
    if not 1 <= args.timeout_seconds <= 600:
        parser.error("timeout must be 1..600 seconds per command")
    try:
        result = build(args)
    except (OSError, ValueError) as error:
        parser.exit(2, f"build_report: {error}\n")
    print(json.dumps({"passed": result["passed"], "page_count": result.get("page_count"),
                      "visual_review_pending": True, "output": str(args.output), "error": result["error"]}))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
