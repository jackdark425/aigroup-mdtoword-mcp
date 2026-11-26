"""Render a DOCX to a PDF and one PNG per page. Print the result paths as JSON."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from office.soffice import _without_outside_links


RUNTIME_BIN = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/bin/override"


def office_binary():
    # The headless build can render inside a normal macOS workspace sandbox.
    # The full macOS app may need GUI services even with its --headless flag.
    candidates = [RUNTIME_BIN / "soffice", shutil.which("soffice")]
    if sys.platform == "darwin":
        candidates.append(Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"))
    for path in candidates:
        if path and os.access(path, os.X_OK):
            return Path(path).resolve()
    raise RuntimeError("LibreOffice not installed.")


def poppler_tool(name):
    binary = shutil.which(name) or shutil.which(name, path=str(RUNTIME_BIN))
    if not binary:
        raise RuntimeError(f"Poppler tool not found: {name}")
    return binary


def render_environment(work):
    env = {**os.environ, "LC_ALL": "C", "SAL_USE_VCLPLUGIN": "svp"}
    if sys.platform != "darwin":
        return env
    # On macOS the bundled headless build uses Fontconfig. Without a macOS
    # font configuration it can emit missing glyphs even for searchable CJK.
    cache = work / "font-cache"
    cache.mkdir()
    env["XDG_CACHE_HOME"] = str(cache)
    candidates = []
    configured = env.get("FONTCONFIG_FILE")
    if configured:
        candidates.append(Path(env.get("FONTCONFIG_PATH", "")) / configured)
    fc_list = shutil.which("fc-list")
    if fc_list:
        candidates.append(Path(fc_list).parent.parent / "etc/fonts/fonts.conf")
    candidates.extend(Path(prefix) / "etc/fonts/fonts.conf" for prefix in ("/opt/homebrew", "/usr/local"))
    config = next((p.resolve() for p in candidates if p.is_file()), None)
    if config is None:
        config = work / "fonts.conf"
        root = ET.Element("fontconfig")
        dirs = [Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path.home() / "Library/Fonts"]
        dirs.extend(Path("/System/Library/AssetsV2").glob("com_apple_MobileAsset_Font*"))
        for folder in dirs:
            if folder.is_dir():
                ET.SubElement(root, "dir").text = str(folder)
        ET.SubElement(root, "cachedir").text = str(cache)
        ET.ElementTree(root).write(config, encoding="utf-8", xml_declaration=True)
    env.update(FONTCONFIG_FILE=str(config), FONTCONFIG_PATH=str(config.parent))
    return env


def run(args, env):
    result = subprocess.run(
        [str(arg) for arg in args], env=env, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, errors="replace", timeout=150,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[-500:]
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {detail}")
    return result.stdout


def export_pdf(source, dest, work, env, pdfinfo):
    binary = office_binary()
    profile = work / "profile"
    profile.mkdir()
    run([binary, "-env:UserInstallation=" + profile.as_uri(), "--headless",
         "--nologo", "--norestore", "--convert-to", "pdf:writer_pdf_Export",
         "--outdir", dest, source], env)
    pdf = dest / (source.stem + ".pdf")
    if not pdf.is_file():
        raise RuntimeError("LibreOffice did not produce a PDF.")
    metadata = run([pdfinfo, pdf], env)
    pages = re.search(r"^Pages:\s*([1-9]\d*)\s*$", metadata, re.MULTILINE)
    if not pages:
        raise RuntimeError("Could not verify the PDF page count")
    return pdf, int(pages[1]), binary


def check_images(dest, count):
    images = list(dest.glob("page-*.png"))
    if len(images) != count:
        raise RuntimeError(f"Expected {count} page images, got {len(images)}")
    for index, path in enumerate(sorted(images, key=lambda p: int(p.stem[5:])), 1):
        with path.open("rb") as stream:
            header = stream.read(24)
        if (int(path.stem[5:]) != index or header[:8] != b"\x89PNG\r\n\x1a\n"
                or len(header) != 24 or min(struct.unpack(">II", header[16:24])) == 0):
            raise RuntimeError(f"Invalid page image: {path.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path)
    parser.add_argument("--output-root", type=Path, default=Path(tempfile.gettempdir()),
                        help="Parent of the unique directory created for this preview.")
    parser.add_argument("--dpi", type=int, default=120)
    args = parser.parse_args()
    if args.dpi < 1:
        parser.error("--dpi must be positive")
    source = args.document.resolve(strict=True)
    with ZipFile(source) as package:
        if "word/document.xml" not in package.namelist():
            parser.error(f"Not a Word document: {source}")
    args.output_root.mkdir(exist_ok=True, parents=True)
    dest = Path(tempfile.mkdtemp(prefix="word-preview-", dir=args.output_root)).resolve()
    try:
        pdfinfo, pdftoppm = poppler_tool("pdfinfo"), poppler_tool("pdftoppm")
        with tempfile.TemporaryDirectory(prefix="render-", dir=dest) as tmp:
            work = Path(tmp)
            safe_source = Path(_without_outside_links(str(source), work / "input"))
            env = render_environment(work)
            pdf, count, renderer = export_pdf(safe_source, dest, work, env, pdfinfo)
            run([pdftoppm, "-png", "-r", args.dpi, pdf, dest / "page"], env)
            check_images(dest, count)
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    print(json.dumps({"pdf": str(pdf), "page_dir": str(dest), "pages": count,
                      "renderer": str(renderer)}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, BadZipFile, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
