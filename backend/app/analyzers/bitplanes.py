"""Bit-plane decomposition of an image.

Every colour channel (R, G, B, A) holds 8 bits per pixel. Bit ``n`` of every
pixel in one channel is a black-and-white picture called a bit plane. Hidden
data is often stored in the low planes, so looking at each plane separately
makes it visible.

``iter_planes`` and ``decompose`` are plain functions with no dependency on
the analyzer interface. ``write_bitplanes`` saves everything as PNG files.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

CHANNELS = ("R", "G", "B", "A")
BITS = range(8)
# Seeds of the colour remaps. Fixed, so the same image gives the same files.
REMAP_SEEDS = (1, 2, 3, 4)
# Previews are shrunk when the longest side is above this many pixels.
PREVIEW_LIMIT = 4096
# Refuse larger images. Measured use is about 19 bytes per pixel (30 MP RGB: 576 MB),
# so this limit keeps the worst case near 1.3 GB.
MAX_PIXELS = 70_000_000

_SIXTEEN_BIT_MODES = {"I;16", "I;16L", "I;16B", "I;16N"}


class ImageTooLargeError(ValueError):
    """The image has more pixels than ``MAX_PIXELS``."""


@dataclass
class BitPlaneOutput:
    """File names written by ``write_bitplanes``, relative to the output folder."""

    files: list[str] = field(default_factory=list)  # full resolution
    previews: list[str] = field(default_factory=list)  # only if the image is huge
    width: int = 0
    height: int = 0
    source_mode: str = ""


def open_rgba(source: Image.Image | str | Path) -> tuple[Image.Image, str]:
    """Return the image as 8-bit RGBA and the mode it had before.

    Palette and transparency are resolved by Pillow. 16-bit data keeps its
    top 8 bits, which are the ones a bit-plane view cares about.
    """
    image = source if isinstance(source, Image.Image) else Image.open(source)
    width, height = image.size
    if width * height > MAX_PIXELS:
        raise ImageTooLargeError(
            f"{width}x{height} is above the limit of {MAX_PIXELS} pixels"
        )
    mode = image.mode
    image.load()
    if mode in _SIXTEEN_BIT_MODES:
        image = Image.fromarray((np.asarray(image) >> 8).astype(np.uint8), "L")
    elif mode == "I":  # 32-bit integers, used for some 16-bit grayscale files
        data = np.asarray(image)
        shift = 8 if data.max(initial=0) > 255 else 0
        image = Image.fromarray(np.clip(data >> shift, 0, 255).astype(np.uint8), "L")
    elif mode == "F":
        data = np.asarray(image)
        peak = float(data.max(initial=0)) or 1.0
        image = Image.fromarray(
            (np.clip(data, 0, None) / peak * 255).astype(np.uint8), "L"
        )
    return image.convert("RGBA"), mode


def _channel(rgba: Image.Image, index: int) -> np.ndarray:
    return np.asarray(rgba.getchannel(index))


def iter_planes(rgba: Image.Image) -> Iterator[tuple[str, np.ndarray]]:
    """Yield ``("R_bit0", bool array)`` for all 32 planes, one at a time.

    Only one plane is alive at once, so memory stays small on large images.
    """
    for index, name in enumerate(CHANNELS):
        values = _channel(rgba, index)
        for bit in BITS:
            yield f"{name}_bit{bit}", ((values >> bit) & 1).astype(bool)


def decompose(source: Image.Image | str | Path) -> dict[str, np.ndarray]:
    """All 32 planes as ``{"R_bit0": bool array, ...}``. Meant for small images."""
    rgba, _ = open_rgba(source)
    return dict(iter_planes(rgba))


def plane_to_image(plane: np.ndarray) -> Image.Image:
    """A bool array as a 1-bit image: 1 is white, 0 is black."""
    height, width = plane.shape
    packed = np.packbits(
        plane, axis=1
    )  # each row padded to whole bytes, as PNG expects
    return Image.frombytes("1", (width, height), packed.tobytes())


def lsb_view(rgba: Image.Image) -> Image.Image:
    """Bit 0 of R, G and B shown as one colour image (each bit is 0 or 255)."""
    bands = [
        Image.fromarray(((_channel(rgba, i) & 1) * 255).astype(np.uint8), "L")
        for i in range(3)
    ]
    return Image.merge("RGB", bands)


def random_remap(rgba: Image.Image, seed: int) -> Image.Image:
    """Give every R, G and B value a random new value (a seeded shuffle of 0..255).

    Colours that differ by 1 get completely different results, so near-identical
    hidden colours stand out. Alpha is ignored.
    """
    rng = np.random.default_rng(seed)
    bands = [rgba.getchannel(i).point(rng.permutation(256).tolist()) for i in range(3)]
    return Image.merge("RGB", bands)


def _preview(image: Image.Image, limit: int) -> Image.Image:
    longest = max(image.size)
    scale = limit / longest
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    # BOX averages the pixels, so thin one-pixel details do not vanish
    return image.convert("L" if image.mode == "1" else image.mode).resize(
        size, Image.Resampling.BOX
    )


def write_bitplanes(
    source: Image.Image | str | Path,
    out_dir: str | Path,
    *,
    preview_limit: int = PREVIEW_LIMIT,
) -> BitPlaneOutput:
    """Write 32 planes, the RGB-LSB view and 4 colour remaps as PNG files.

    Full-resolution files go in ``out_dir``. If the longest side is above
    ``preview_limit``, smaller copies with the same names go in ``out_dir/previews``.
    """
    rgba, mode = open_rgba(source)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = BitPlaneOutput(width=rgba.width, height=rgba.height, source_mode=mode)
    shrink = max(rgba.size) > preview_limit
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

    for name, plane in iter_planes(rgba):
        save(name, plane_to_image(plane))
    save("lsb_rgb", lsb_view(rgba))
    for number, seed in enumerate(REMAP_SEEDS, start=1):
        save(f"remap_{number}", random_remap(rgba, seed))
    return result
