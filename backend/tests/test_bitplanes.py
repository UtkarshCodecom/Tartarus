import numpy as np
import pytest
from PIL import Image

from app.analyzers import bitplanes
from app.analyzers.bitplanes import (
    CHANNELS,
    ImageTooLargeError,
    decompose,
    open_rgba,
    random_remap,
    write_bitplanes,
)

# A 3x2 image whose every value we know by heart.
PIXELS = [
    [(182, 0, 255, 255), (1, 2, 3, 4), (128, 64, 32, 16)],
    [(0, 0, 0, 0), (255, 255, 255, 255), (170, 85, 15, 240)],
]


def known_image() -> Image.Image:
    array = np.array(PIXELS, dtype=np.uint8)
    return Image.fromarray(array, "RGBA")


def test_every_plane_matches_the_known_bits():
    planes = decompose(known_image())

    assert len(planes) == 32
    for y, row in enumerate(PIXELS):
        for x, pixel in enumerate(row):
            for channel, value in zip(CHANNELS, pixel):
                for bit in range(8):
                    expected = bool(int(format(value, "08b")[7 - bit]))
                    assert planes[f"{channel}_bit{bit}"][y, x] == expected, (
                        channel,
                        bit,
                        x,
                        y,
                    )


def test_planes_rebuild_the_original_channel():
    planes = decompose(known_image())
    for index, channel in enumerate(CHANNELS):
        rebuilt = sum(
            planes[f"{channel}_bit{bit}"].astype(int) << bit for bit in range(8)
        )
        assert rebuilt.tolist() == [[p[index] for p in row] for row in PIXELS]


def test_hidden_pattern_in_the_lsb_shows_up_in_plane_zero():
    rng = np.random.default_rng(0)
    cover = rng.integers(0, 256, size=(16, 16, 3), dtype=np.uint8)
    secret = np.zeros((16, 16), dtype=np.uint8)
    secret[4:12, 7:9] = 1  # a bar
    cover[..., 0] = (cover[..., 0] & 0xFE) | secret

    planes = decompose(Image.fromarray(cover, "RGB"))

    assert (planes["R_bit0"] == secret.astype(bool)).all()
    assert not (planes["G_bit0"] == secret.astype(bool)).all()


def test_rgb_image_gets_a_fully_opaque_alpha_channel():
    planes = decompose(Image.new("RGB", (2, 2), (10, 20, 30)))
    assert all(planes[f"A_bit{bit}"].all() for bit in range(8))


def test_palette_mode_uses_the_palette_colours_and_transparency():
    image = Image.new("P", (2, 1))
    image.putpalette([200, 100, 50, 0, 0, 0])
    image.putpixel((0, 0), 0)
    image.putpixel((1, 0), 1)
    image.info["transparency"] = 1

    planes = decompose(image)

    assert planes["R_bit3"][0, 0] and planes["R_bit6"][0, 0]  # 200 = 11001000
    assert not planes["R_bit7"][0, 1]  # the second palette colour is black
    assert (
        planes["A_bit7"][0, 0] and not planes["A_bit7"][0, 1]
    )  # index 1 is transparent


def test_grayscale_is_copied_to_all_three_colour_channels():
    planes = decompose(Image.new("L", (2, 2), 0b10100101))
    for channel in "RGB":
        assert planes[f"{channel}_bit0"].all() and not planes[f"{channel}_bit1"].any()
        assert planes[f"{channel}_bit7"].all()


def test_sixteen_bit_grayscale_keeps_the_top_eight_bits():
    data = np.array([[0xABCD, 0x0001]], dtype=np.uint16)
    rgba, mode = open_rgba(Image.fromarray(data))
    assert mode == "I;16"
    assert np.asarray(rgba.getchannel(0)).tolist() == [[0xAB, 0x00]]


def test_write_creates_37_files_and_no_previews_for_a_small_image(tmp_path):
    result = write_bitplanes(known_image(), tmp_path)

    assert len(result.files) == 32 + 1 + 4
    assert result.previews == []
    assert not (tmp_path / "previews").exists()
    assert {p.name for p in tmp_path.glob("*.png")} == set(result.files)
    assert (result.width, result.height, result.source_mode) == (3, 2, "RGBA")


def test_saved_plane_is_black_and_white_and_matches(tmp_path):
    write_bitplanes(known_image(), tmp_path)

    saved = Image.open(tmp_path / "R_bit7.png")

    assert saved.mode == "1" and saved.size == (3, 2)
    assert np.asarray(saved).tolist() == [
        [True, False, True],
        [False, True, True],
    ]  # 182, 1, 128 / 0, 255, 170


def test_lsb_view_shows_bit_zero_of_red_green_blue(tmp_path):
    write_bitplanes(known_image(), tmp_path)

    view = np.asarray(Image.open(tmp_path / "lsb_rgb.png"))

    assert view.shape == (2, 3, 3)
    assert view[0, 1].tolist() == [255, 0, 255]  # pixel (1, 2, 3): bit 0 is 1, 0, 1
    assert view[1, 0].tolist() == [0, 0, 0]


def test_remaps_are_seeded_and_separate_neighbouring_values():
    ramp = Image.fromarray(np.array([[100, 101]] * 2, dtype=np.uint8), "L").convert(
        "RGBA"
    )

    first = np.asarray(random_remap(ramp, seed=1))
    again = np.asarray(random_remap(ramp, seed=1))
    other = np.asarray(random_remap(ramp, seed=2))

    assert (first == again).all()
    assert not (first == other).all()
    assert (first[0, 0] != first[0, 1]).all()  # 100 and 101 now differ in every channel


def test_huge_images_get_smaller_previews_and_full_size_downloads(tmp_path):
    image = Image.new("RGB", (40, 10), (1, 2, 3))

    result = write_bitplanes(image, tmp_path, preview_limit=20)

    assert Image.open(tmp_path / "R_bit0.png").size == (40, 10)
    assert Image.open(tmp_path / "previews" / "R_bit0.png").size == (20, 5)
    assert len(result.previews) == len(result.files) == 37


def test_image_above_the_pixel_limit_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(bitplanes, "MAX_PIXELS", 10)
    with pytest.raises(ImageTooLargeError):
        write_bitplanes(Image.new("RGB", (4, 4)), tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_reads_a_png_from_disk(tmp_path):
    path = tmp_path / "in.png"
    known_image().save(path)

    planes = decompose(path)

    assert planes["B_bit0"].tolist() == [
        [True, True, False],
        [False, True, True],
    ]  # 255, 3, 32 / 0, 255, 15
