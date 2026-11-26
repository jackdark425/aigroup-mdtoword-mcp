"""Compare two saved Word documents and produce a local, portable review folder."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import BadZipFile

from asset_comparison import compare_assets
from change_evidence import build_evidence
from comparison_report import write_report
from page_comparison import compare_pages


def snapshot(source, folder):
    """Use the same saved bytes for layout and for checking picture/link references."""
    folder.mkdir()
    target = folder / source.name
    digest = hashlib.sha256()
    with source.open("rb") as reader, target.open("xb") as writer:
        start = os.fstat(reader.fileno())
        while chunk := reader.read(1024 * 1024):
            digest.update(chunk)
            writer.write(chunk)
        end = os.fstat(reader.fileno())
    if (start.st_size, start.st_mtime_ns) != (end.st_size, end.st_mtime_ns):
        raise ValueError(f"文件在读取时发生变化，请保存后重新核对：{source}")
    return target, digest.hexdigest()


def render(source, directory, dpi):
    script = Path(__file__).with_name("preview_docx.py")
    process = subprocess.run(
        [sys.executable, str(script), str(source), "--output-root", str(directory),
         "--dpi", str(dpi)], text=True, capture_output=True,
    )
    if process.returncode:
        raise RuntimeError(f"{source.name} 预览失败：{process.stderr.strip()}")
    preview = json.loads(process.stdout)
    return Path(preview["pdf"]), Path(preview["page_dir"]), preview["renderer"]


def compare(before, after, output_root, dpi):
    before, after = before.resolve(strict=True), after.resolve(strict=True)
    output_root.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="word-compare-", dir=output_root)).resolve()
    try:
        with tempfile.TemporaryDirectory(prefix="inputs-", dir=output) as tmp:
            sources = (("before", before), ("after", after))
            copies = [snapshot(source, Path(tmp) / side) for side, source in sources]
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = [pool.submit(render, source, output / side, dpi)
                        for (side, _), (source, _) in zip(sources, copies)]
                assets = compare_assets(copies[0][0], copies[1][0])
                original, revised = (job.result() for job in jobs)
            if original[2] != revised[2]:
                raise RuntimeError("两个版本使用了不同的预览引擎，请重新运行核对。")
            pages = compare_pages(original[0], original[1], revised[0], revised[1])
            result = {"version": 1, "dpi": dpi, "renderer": original[2],
                      "pages": pages, "assets": assets}
            result["page_evidence"] = build_evidence(
                pages["changed_pages"], original[:2], revised[:2], output)
            for (side, source), (_, digest), preview in zip(sources, copies, (original, revised)):
                pdf, folder, _ = preview
                result[side] = {"name": source.name, "sha256": digest,
                                "pdf": str(pdf.relative_to(output)),
                                "pages_dir": str(folder.relative_to(output))}
        (output / "comparison.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        write_report(result, output / "核对报告.html")
    except BaseException:
        shutil.rmtree(output, ignore_errors=True)
        raise
    return output


def main():
    parser = argparse.ArgumentParser(description="核对两份 Word 的页面、空白页、图片和超链接。")
    parser.add_argument("before", type=Path, help="改前的 Word")
    parser.add_argument("after", type=Path, help="改后的 Word")
    parser.add_argument("--output-root", type=Path, default=Path.cwd(),
                        help="核对报告及两份预览的存放目录")
    parser.add_argument("--dpi", type=int, default=120)
    args = parser.parse_args()
    if args.dpi < 1:
        parser.error("--dpi 必须为正整数")
    try:
        folder = compare(args.before, args.after, args.output_root, args.dpi)
    except (OSError, ValueError, RuntimeError, BadZipFile, subprocess.SubprocessError) as exc:
        parser.exit(1, f"核对未完成：{exc}\n")
    print(json.dumps({"report": str(folder / "核对报告.html"),
                      "json": str(folder / "comparison.json")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
