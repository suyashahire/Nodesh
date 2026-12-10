"""Local, bounded OCR on uploaded images and selected PDF pages."""

from collections import defaultdict
from dataclasses import dataclass
import os
from pathlib import Path
from shutil import which
import struct
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from nodesh_api.schemas.source import OCRCoverage, SourceRegion

IMAGE_MEDIA_TYPES = {"image/png", "image/jpeg"}


def image_size(path: Path) -> tuple[int, int]:
    """Check dimensions from the image header before asking an OCR process to decode it."""
    with path.open("rb") as image:
        header = image.read(24)
        if header.startswith(b"\x89PNG\r\n\x1a\n") and len(header) == 24 and header[12:16] == b"IHDR":
            return struct.unpack(">II", header[16:24])
        if header.startswith(b"\xff\xd8"):
            image.seek(2)
            while image.tell() < 1024 * 1024:
                marker = image.read(2)
                if len(marker) != 2 or marker[0] != 0xFF or marker[1] in (0xD9, 0xDA):
                    break
                if marker[1] == 0xFF:
                    image.seek(-1, 1)
                    continue
                size = int.from_bytes(image.read(2), "big")
                if size < 2:
                    break
                if marker[1] in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF} and size >= 7:
                    dimensions = image.read(5)
                    if len(dimensions) == 5:
                        height, width = struct.unpack(">HH", dimensions[1:])
                        return width, height
                    break
                image.seek(size - 2, 1)
    raise ValueError("The image dimensions could not be read")


@dataclass(frozen=True)
class OCRResult:
    text: str
    regions: list[SourceRegion]


def parse_tsv(tsv: str, width: int, height: int) -> OCRResult:
    lines = defaultdict(list)
    for line in tsv.splitlines():
        cells = line.split("\t", 11)
        if len(cells) != 12 or cells[0] != "5" or not cells[11].strip():
            continue
        try:
            x, y, w, h = map(int, cells[6:10])
        except ValueError:
            continue
        lines[tuple(cells[1:5])].append((x, y, x + w, y + h, cells[11].strip()))

    text = []
    regions = []
    offset = 0
    for words in lines.values():
        excerpt = " ".join(word[4] for word in words)
        text.append(excerpt)
        x0 = max(0, min(word[0] for word in words)) / width
        y0 = max(0, min(word[1] for word in words)) / height
        x1 = min(width, max(word[2] for word in words)) / width
        y1 = min(height, max(word[3] for word in words)) / height
        if x0 < x1 and y0 < y1 and len(regions) < 1500:
            regions.append(SourceRegion(start=offset, end=offset + len(excerpt), bounds=(x0, y0, x1, y1)))
        offset += len(excerpt) + 1
    return OCRResult("\n".join(text), regions)


class LocalOCR:
    def __init__(self, *, pdf: bool, max_pages: int, timeout_seconds: int, max_pixels: int):
        self.engine = which("tesseract")
        self.renderer = which("pdftoppm") if pdf else None
        self.coverage = OCRCoverage(available=bool(self.engine and (not pdf or self.renderer)))
        self.max_pages = max_pages
        self.deadline = monotonic() + timeout_seconds
        self.max_pixels = max_pixels

    def read(self, path: Path, page: int | None = None) -> OCRResult | None:
        if not self.coverage.available or self.coverage.attempted >= self.max_pages or monotonic() >= self.deadline:
            self.coverage.skipped += 1
            return None
        self.coverage.attempted += 1
        try:
            with TemporaryDirectory(prefix="nodesh-ocr-") as directory:
                scratch = Path(directory)
                image = path
                if page is not None:
                    output = scratch / "page"
                    size = min(2200, int(self.max_pixels ** 0.5))
                    self._run([self.renderer, "-f", str(page), "-l", str(page), "-scale-to", str(size),
                               "-singlefile", "-png", str(path), str(output)], stdout=subprocess.DEVNULL)
                    image = output.with_suffix(".png")
                width, height = image_size(image)
                if width < 1 or height < 1 or width * height > self.max_pixels:
                    return None
                output_path = scratch / "text.tsv"
                with output_path.open("wb") as output_file:
                    self._run([self.engine, str(image), "stdout", "-l", "eng", "--psm", "3", "tsv"], stdout=output_file)
                with output_path.open(encoding="utf-8", errors="replace") as output_file:
                    result = parse_tsv(output_file.read(2_000_000), width, height)
        except subprocess.TimeoutExpired:
            self.coverage.timed_out += 1
            return None
        except (OSError, ValueError, subprocess.CalledProcessError):
            return None
        if result.text.strip():
            self.coverage.readable += 1
            return result
        return None

    def _run(self, command: list, *, stdout) -> None:
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(command, 0)
        subprocess.run(command, check=True, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.DEVNULL,
                       timeout=min(remaining, 12), env={**os.environ, "OMP_THREAD_LIMIT": "2"})
