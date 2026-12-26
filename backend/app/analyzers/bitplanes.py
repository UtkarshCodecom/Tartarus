"""Bit-plane decomposition of an image.

Every colour channel (R, G, B, A) is split into bit planes. Bit ``n`` of every
pixel in one channel is a black-and-white picture called a bit plane. Hidden
data is often stored in the low planes, so looking at each plane separately
makes it visible.

The standard output is what issue #161 asks for: 32 planes (4 channels x 8
bits), the RGB-LSB view and 4 colour remaps, 37 files for every image.

A 16-bit grayscale image has 8 more low bits per colour channel than the
standard output can show: the standard planes use its top 8 bits. Those low
bits are where data is usually hidden, so they are kept as **extra** planes,
separate from the standard 37 (``low_bits/`` in the output folder).

``iter_planes`` and ``decompose`` are plain functions that do not use the
analyzer interface. ``write_bitplanes`` saves everything as PNG files.
``BitPlaneAnalyzer`` at the end of the file plugs the engine into the analyzer
contract (``BaseAnalyzer``), so the worker runs it like any other analyzer.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import register_analyzer

CHANNELS = ("R", "G", "B", "A")
ALPHA = 3
# Seeds of the colour remaps. Fixed, so the same image gives the same files.
REMAP_SEEDS = (1, 2, 3, 4)
# Previews are shrunk when the longest side is above this many pixels.
PREVIEW_LIMIT = 4096
# Refuse larger images. Measured through run_analyzer() on random-noise RGB PNGs
# (the worst case for encoding): peak RSS of the worker was 365 MB at 15 MP,
# 671 MB at 30 MP and 1633 MB at 70 MP, which is 23.5 to 25.5 bytes per pixel. The
# run took 5.8 s, 8.6 s and 18.9 s. 70 MP keeps the worst case under 1.7 GB and
# under a third of the 60 s analyzer timeout on the machine it was measured on.
MAX_PIXELS = 70_000_000
# decompose() keeps every plane in memory at once: 1 byte per pixel per plane, so
# 4 MP is about 130 MB for 32 planes (225 MB for 56). Bigger images must use
# iter_planes() or write_bitplanes(), which make one plane at a time.
DECOMPOSE_MAX_PIXELS = 4_000_000

# Names of the temporary folders ``write_bitplanes`` puts beside the output folder.
_STAGING_PREFIX = ".%s.staging-"
_BACKUP_PREFIX = ".%s.backup-"

_SIXTEEN_BIT_MODES = {"I;16", "I;16L", "I;16B", "I;16N"}


class ImageTooLargeError(ValueError):
    """The image has more pixels than the limit allows."""


@dataclass
class BitPlaneOutput:
    """File names written by ``write_bitplanes``, relative to the output folder."""

    files: list[str] = field(default_factory=list)  # the standard 37, full size
    # Only for 16-bit images: the low-bit planes, kept apart from ``files``.
    extra_files: list[str] = field(default_factory=list)
    previews: list[str] = field(default_factory=list)  # only if the image is huge
    width: int = 0
    height: int = 0
    source_mode: str = ""


@dataclass
class Pixels:
    """The four channels (R, G, B, A) of an image as arrays.

    ``depth`` is the number of bits in R, G and B: 8, or 16 for 16-bit grayscale.
    Alpha always has 8 bits.
    """

    channels: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]
    depth: int
    mode: str

    @property
    def width(self) -> int:
        return self.channels[0].shape[1]

    @property
    def height(self) -> int:
        return self.channels[0].shape[0]

    def bits(self, index: int) -> int:
        return 8 if index == ALPHA else self.depth

    def standard(self) -> Pixels:
        """The same image as 8-bit: a 16-bit channel keeps its top 8 bits."""
        if self.depth == 8:
            return self
        shrunk = tuple(
            (self.channels[i] >> 8).astype(np.uint8) if i < ALPHA else self.channels[i]
            for i in range(4)
        )
        return Pixels(shrunk, 8, self.mode)  # type: ignore[arg-type]


def _gray_pixels(
    values: np.ndarray, depth: int, mode: str, transparency: object
) -> Pixels:
    """Grayscale values copied to R, G and B. A PNG can mark one gray value as
    transparent (``info["transparency"]``); that has to be applied to the original
    values, before anything is shifted or converted."""
    if isinstance(transparency, int):
        alpha = np.where(values == transparency, 0, 255).astype(np.uint8)
    else:
        alpha = np.full(values.shape, 255, dtype=np.uint8)
    return Pixels((values, values, values, alpha), depth, mode)


def open_pixels(
    source: Image.Image | str | Path, max_pixels: int | None = None
) -> Pixels:
    """Read an image as channel arrays, keeping all 16 bits of 16-bit grayscale.

    Palette and transparency are resolved by Pillow for the 8-bit modes. The size
    is checked before the pixels are loaded.
    """
    image = source if isinstance(source, Image.Image) else Image.open(source)
    max_pixels = MAX_PIXELS if max_pixels is None else max_pixels
    width, height = image.size
    if width * height > max_pixels:
        raise ImageTooLargeError(
            f"{width}x{height} is above the limit of {max_pixels} pixels"
        )
    mode = image.mode
    transparency = image.info.get("transparency")
    image.load()
    if mode in _SIXTEEN_BIT_MODES:
        return _gray_pixels(np.asarray(image).astype(np.uint16), 16, mode, transparency)
    if mode == "I":  # 32-bit integers, used for some 16-bit grayscale files
        data = np.asarray(image)
        if data.max(initial=0) > 255:
            values = np.clip(data, 0, 65535).astype(np.uint16)
            return _gray_pixels(values, 16, mode, transparency)
        return _gray_pixels(data.astype(np.uint8), 8, mode, transparency)
    if mode == "F":
        data = np.asarray(image)
        peak = float(data.max(initial=0)) or 1.0
        values = (np.clip(data, 0, None) / peak * 255).astype(np.uint8)
        return _gray_pixels(values, 8, mode, None)
    rgba = np.asarray(image.convert("RGBA"))
    return Pixels(tuple(rgba[..., i] for i in range(4)), 8, mode)  # type: ignore[arg-type]


def iter_planes(pixels: Pixels) -> Iterator[tuple[str, np.ndarray]]:
    """Yield ``("R_bit0", bool array)`` for every plane, one at a time.

    Only one plane is alive at once, so memory stays small on large images.
    For a 16-bit image, call it on ``pixels.standard()`` to get the standard 32.
    """
    for index, name in enumerate(CHANNELS):
        values = pixels.channels[index]
        for bit in range(pixels.bits(index)):
            yield f"{name}_bit{bit}", ((values >> bit) & 1).astype(bool)


def iter_low_planes(pixels: Pixels) -> Iterator[tuple[str, np.ndarray]]:
    """Yield the low 8 bits of a 16-bit image: ``("R_bit0", ...)`` to ``("B_bit7", ...)``.

    The number is the bit of the original 16-bit value, so ``R_bit0`` is its
    very lowest bit. Nothing is yielded for an 8-bit image.
    """
    if pixels.depth != 16:
        return
    for index in range(3):  # alpha is only ever 8-bit
        values = pixels.channels[index]
        for bit in range(8):
            yield f"{CHANNELS[index]}_bit{bit}", ((values >> bit) & 1).astype(bool)


def decompose(
    source: Image.Image | str | Path, *, low_bits: bool = False
) -> dict[str, np.ndarray]:
    """The standard 32 planes as ``{"R_bit0": bool array, ...}``, all in memory.

    ``low_bits=True`` adds the extra low planes of a 16-bit image, under the
    names ``"low/R_bit0"`` to ``"low/B_bit7"``.

    Only for small images (up to ``DECOMPOSE_MAX_PIXELS``). Use ``iter_planes`` or
    ``write_bitplanes`` for bigger ones.
    """
    try:
        pixels = open_pixels(source, max_pixels=DECOMPOSE_MAX_PIXELS)
    except ImageTooLargeError as error:
        raise ImageTooLargeError(
            f"{error}; decompose() holds every plane in memory, "
            "use iter_planes() or write_bitplanes() for big images"
        ) from None
    planes = dict(iter_planes(pixels.standard()))
    if low_bits:
        planes.update({f"low/{n}": plane for n, plane in iter_low_planes(pixels)})
    return planes


def plane_to_image(plane: np.ndarray) -> Image.Image:
    """A bool array as a 1-bit image: 1 is white, 0 is black."""
    height, width = plane.shape
    packed = np.packbits(
        plane, axis=1
    )  # each row padded to whole bytes, as PNG expects
    return Image.frombytes("1", (width, height), packed.tobytes())


def lsb_view(pixels: Pixels) -> Image.Image:
    """Bit 0 of R, G and B shown as one colour image (each bit is 0 or 255)."""
    bands = [
        Image.fromarray(((pixels.channels[i] & 1) * 255).astype(np.uint8), "L")
        for i in range(3)
    ]
    return Image.merge("RGB", bands)


def random_remap(pixels: Pixels, seed: int) -> Image.Image:
    """Give every R, G and B value a random new value (a seeded shuffle of 0..255).

    Colours that differ by 1 get completely different results, so near-identical
    hidden colours stand out. Alpha is ignored.
    """
    rng = np.random.default_rng(seed)
    bands = []
    for i in range(3):
        table = rng.permutation(256).astype(np.uint8)
        bands.append(Image.fromarray(table[pixels.channels[i]], "L"))
    return Image.merge("RGB", bands)


def _preview(image: Image.Image, limit: int) -> Image.Image:
    longest = max(image.size)
    scale = limit / longest
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    # BOX averages the pixels, so thin one-pixel details do not vanish
    return image.convert("L" if image.mode == "1" else image.mode).resize(
        size, Image.Resampling.BOX
    )


def _write_into(
    source: Image.Image | str | Path,
    out_dir: str | Path,
    *,
    preview_limit: int = PREVIEW_LIMIT,
) -> BitPlaneOutput:
    """Write the standard 37 PNG files: 32 planes, the RGB-LSB view, 4 colour remaps.

    Full-resolution files go in ``out_dir``. If the longest side is above
    ``preview_limit``, smaller copies with the same names go in ``out_dir/previews``.

    A 16-bit image also gets 25 extra files in ``out_dir/low_bits`` (24 low
    planes and the view of its true lowest bits). They are listed in
    ``extra_files``, never in ``files``, and have no previews.

    This writes straight into ``out_dir``. Use ``write_bitplanes`` for a run that
    cannot leave a half-written folder behind.
    """
    full = open_pixels(source)
    pixels = full.standard()  # the standard output is always 8-bit
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = BitPlaneOutput(width=full.width, height=full.height, source_mode=full.mode)
    shrink = max(full.width, full.height) > preview_limit
    if shrink:
        (out / "previews").mkdir(exist_ok=True)

    def save(name: str, image: Image.Image) -> None:
        file_name = f"{name}.png"
        image.save(
            out / file_name, compress_level=1
        )  # level 1: much faster, files stay small
        result.files.append(file_name)
        if shrink:
            _preview(image, preview_limit).save(
                out / "previews" / file_name, compress_level=1
            )
            result.previews.append(f"previews/{file_name}")

    for name, plane in iter_planes(pixels):
        save(name, plane_to_image(plane))
    save("lsb_rgb", lsb_view(pixels))
    for number, seed in enumerate(REMAP_SEEDS, start=1):
        save(f"remap_{number}", random_remap(pixels, seed))

    if full.depth == 16:
        extra = out / "low_bits"
        extra.mkdir(exist_ok=True)
        for name, plane in iter_low_planes(full):
            plane_to_image(plane).save(extra / f"{name}.png", compress_level=1)
            result.extra_files.append(f"low_bits/{name}.png")
        lsb_view(full).save(extra / "lsb_rgb.png", compress_level=1)
        result.extra_files.append("low_bits/lsb_rgb.png")
    return result


def _remove_stale(parent: Path, prefix: str) -> None:
    """Delete staging or backup folders that an earlier killed run left behind."""
    for stale in parent.glob(f"{prefix}*"):
        shutil.rmtree(stale, ignore_errors=True)


def _publish(staging: Path, final: Path) -> None:
    """Swap ``staging`` in as ``final``. The old ``final`` is put back if that fails.

    Two renames are needed because a folder cannot be renamed over a folder that
    has files in it. Between them ``final`` briefly does not exist; the old results
    stay in a backup folder until the new ones are in place.
    """
    backup = None
    if final.exists():
        backup = Path(
            tempfile.mkdtemp(dir=final.parent, prefix=_BACKUP_PREFIX % final.name)
        )
        backup.rmdir()  # only the unique name is needed
        os.rename(final, backup)
    try:
        os.rename(staging, final)
    except BaseException:
        if backup is not None:
            with suppress(OSError):
                os.rename(backup, final)
        raise
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)


def write_bitplanes(
    source: Image.Image | str | Path,
    out_dir: str | Path,
    *,
    preview_limit: int = PREVIEW_LIMIT,
) -> BitPlaneOutput:
    """Write the standard 37 PNG files (see ``_write_into``) all-or-nothing.

    The run is written to its own staging folder beside ``out_dir``. Only when every
    file is saved is it moved to ``out_dir``, replacing the previous results. If
    anything fails or the run is interrupted, the staging folder is deleted and the
    previous results in ``out_dir`` are left exactly as they were: an old and a new
    run are never mixed.
    """
    final = Path(out_dir)
    final.parent.mkdir(parents=True, exist_ok=True)
    _remove_stale(final.parent, _STAGING_PREFIX % final.name)
    _remove_stale(final.parent, _BACKUP_PREFIX % final.name)
    staging = Path(
        tempfile.mkdtemp(dir=final.parent, prefix=_STAGING_PREFIX % final.name)
    )
    try:
        result = _write_into(source, staging, preview_limit=preview_limit)
        _publish(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return result


OUTPUT_FOLDER = "bitplanes"


@register_analyzer
class BitPlaneAnalyzer(BaseAnalyzer):
    """Write every bit plane of the uploaded image as a PNG for the viewer."""

    name = "bitplanes"
    label = "Bit Planes"
    supported_mimes = frozenset({"image/*"})
    timeout = 60.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        out_dir = ctx.result_dir / OUTPUT_FOLDER
        try:
            written = write_bitplanes(ctx.file_path, out_dir)
        except ImageTooLargeError as exc:
            return AnalyzerResult(status="error", summary=str(exc)[:500])
        except (OSError, ValueError):
            return AnalyzerResult(
                status="error",
                summary="Could not read the image to split its bit planes",
            )

        names = [*written.files, *written.extra_files, *written.previews]
        files = [f"{OUTPUT_FOLDER}/{name}" for name in names]
        summary = f"Wrote {len(written.files)} bit-plane images"
        if written.extra_files:
            summary += f" and {len(written.extra_files)} extra low-bit images"
        return AnalyzerResult(
            status="nothing",
            summary=summary,
            output=(
                f"Image: {written.width}x{written.height}, mode {written.source_mode}\n"
                f"Files are in the '{OUTPUT_FOLDER}' folder of the result.\n"
            ),
            files=files,
            meta={
                "width": written.width,
                "height": written.height,
                "source_mode": written.source_mode,
                "standard_files": len(written.files),
                "extra_files": len(written.extra_files),
                "previews": len(written.previews),
            },
        )
