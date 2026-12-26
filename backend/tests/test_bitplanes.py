import numpy as np
import pytest
from PIL import Image

from app.analyzers import bitplanes
from app.analyzers.bitplanes import (
    CHANNELS,
    ImageTooLargeError,
    decompose,
    open_pixels,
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


def gray16(values) -> Image.Image:
    """A 16-bit grayscale PNG that went through a file, so its metadata is real."""
    return Image.fromarray(np.array(values, dtype=np.uint16))


def test_sixteen_bit_grayscale_keeps_all_sixteen_bits():
    pixels = open_pixels(gray16([[0xABCD, 0x0001]]))

    assert pixels.mode == "I;16" and pixels.depth == 16
    assert pixels.channels[0].tolist() == [[0xABCD, 0x0001]]


def test_sixteen_bit_standard_planes_use_the_top_eight_bits():
    planes = decompose(gray16([[0xAB34, 0xAB35]]))  # differ only in the lowest bit

    assert len(planes) == 32  # the standard set, as issue #161 asks
    # Bit 7 of the top byte 0xAB (10101011) is 1, bit 2 is 0.
    assert planes["R_bit7"].all() and not planes["R_bit2"].any()
    # The standard planes cannot tell the two pixels apart...
    assert all(plane[0, 0] == plane[0, 1] for plane in planes.values())


def test_sixteen_bit_low_bits_keep_what_the_standard_planes_lose():
    planes = decompose(gray16([[44084, 44085]]), low_bits=True)  # 0xAC34, 0xAC35

    low = {name: plane for name, plane in planes.items() if name.startswith("low/")}
    assert len(planes) == 32 + 24 and len(low) == 24
    for channel in "RGB":
        assert low[f"low/{channel}_bit0"].tolist() == [[False, True]]
        for bit in range(1, 8):  # the other low bits are the same for both
            plane = low[f"low/{channel}_bit{bit}"]
            assert plane[0, 0] == plane[0, 1], (channel, bit)


def test_standard_and_low_planes_together_rebuild_the_16_bit_values():
    values = [[0, 1, 255], [256, 44085, 65535]]
    planes = decompose(gray16(values), low_bits=True)

    high = sum(planes[f"R_bit{bit}"].astype(int) << (bit + 8) for bit in range(8))
    low = sum(planes[f"low/R_bit{bit}"].astype(int) << bit for bit in range(8))

    assert (high + low).tolist() == values


def test_eight_bit_images_have_no_extra_low_planes():
    planes = decompose(known_image(), low_bits=True)
    assert len(planes) == 32


def test_sixteen_bit_png_transparency_is_kept(tmp_path):
    path = tmp_path / "gray16.png"
    gray16([[0, 40000]]).save(path, transparency=0)

    planes = decompose(path)  # read from disk, so info["transparency"] is set

    assert open_pixels(path).channels[3].tolist() == [[0, 255]]
    assert not planes["A_bit7"][0, 0] and planes["A_bit7"][0, 1]
    assert not planes["A_bit0"][0, 0] and planes["A_bit0"][0, 1]


def test_sixteen_bit_without_transparency_is_fully_opaque():
    planes = decompose(gray16([[0, 40000]]))
    assert all(planes[f"A_bit{bit}"].all() for bit in range(8))


def test_eight_bit_grayscale_transparency_is_kept():
    image = Image.fromarray(np.array([[7, 9]], dtype=np.uint8), "L")
    image.info["transparency"] = 7

    assert open_pixels(image).channels[3].tolist() == [[0, 255]]


def test_decompose_refuses_big_images_but_the_lazy_writer_does_not(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(bitplanes, "DECOMPOSE_MAX_PIXELS", 10)
    image = Image.new("RGB", (4, 4), (9, 9, 9))

    with pytest.raises(ImageTooLargeError, match="iter_planes"):
        decompose(image)

    assert len(write_bitplanes(image, tmp_path).files) == 37


def test_iter_planes_makes_one_plane_at_a_time():
    planes = bitplanes.iter_planes(open_pixels(known_image()))

    name, plane = next(planes)

    assert name == "R_bit0" and plane.shape == (2, 3)


def test_sixteen_bit_write_keeps_the_standard_37_and_the_extras_apart(tmp_path):
    result = write_bitplanes(gray16([[44084, 44085]]), tmp_path)

    assert len(result.files) == 37  # exactly what issue #161 specifies
    assert {p.name for p in tmp_path.glob("*.png")} == set(result.files)
    assert len(result.extra_files) == 24 + 1
    assert all(name.startswith("low_bits/") for name in result.extra_files)
    assert {f"low_bits/{p.name}" for p in (tmp_path / "low_bits").glob("*.png")} == set(
        result.extra_files
    )
    assert (result.width, result.height, result.source_mode) == (2, 1, "I;16")


def test_sixteen_bit_extra_files_hold_the_lowest_bits(tmp_path):
    write_bitplanes(gray16([[44084, 44085]]), tmp_path)

    plane = np.asarray(Image.open(tmp_path / "low_bits" / "R_bit0.png"))
    lsb = np.asarray(Image.open(tmp_path / "low_bits" / "lsb_rgb.png"))

    assert plane.tolist() == [[False, True]]
    assert lsb[0, 0].tolist() == [0, 0, 0] and lsb[0, 1].tolist() == [255, 255, 255]
    # The standard files of the same image cannot show the difference.
    standard = np.asarray(Image.open(tmp_path / "R_bit0.png"))
    assert standard[0, 0] == standard[0, 1]


def test_eight_bit_write_has_no_extra_files_or_folder(tmp_path):
    result = write_bitplanes(known_image(), tmp_path)

    assert result.extra_files == []
    assert not (tmp_path / "low_bits").exists()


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
    ramp = open_pixels(Image.fromarray(np.array([[100, 101]] * 2, dtype=np.uint8), "L"))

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


# --- analyzer contract (issue #159) ---------------------------------------


def test_bitplane_analyzer_follows_the_contract(tmp_path):
    from app.analyzers.base import AnalyzerContext
    from app.analyzers.bitplanes import BitPlaneAnalyzer
    from app.analyzers.registry import discover_analyzers

    image = tmp_path / "in.png"
    Image.fromarray(
        np.random.default_rng(0).integers(0, 256, (16, 16, 3), dtype=np.uint8)
    ).save(image)
    result_dir = tmp_path / "result"
    result_dir.mkdir()
    ctx = AnalyzerContext(file_path=image, result_dir=result_dir, mime="image/png")

    analyzer = BitPlaneAnalyzer()
    assert analyzer.skip_reason(ctx) is None
    result = analyzer.run(ctx)

    assert result.status == "nothing"
    assert len(result.files) == 37
    assert all((result_dir / name).is_file() for name in result.files)
    assert "bitplanes" in {a.name for a in discover_analyzers()}


def test_bitplane_analyzer_skips_non_images_and_reports_bad_files(tmp_path):
    from app.analyzers.base import AnalyzerContext
    from app.analyzers.bitplanes import BitPlaneAnalyzer

    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    ctx = AnalyzerContext(file_path=bad, result_dir=tmp_path, mime="image/png")
    assert BitPlaneAnalyzer().run(ctx).status == "error"
    text = AnalyzerContext(file_path=bad, result_dir=tmp_path, mime="text/plain")
    assert BitPlaneAnalyzer().skip_reason(text) is not None


# --- staged writes: interrupted reruns and rollback -------------------------


def _first_run(tmp_path, size=16):
    out = tmp_path / "out"
    write_bitplanes(Image.new("RGB", (size, size), (9, 9, 9)), out)
    return out


def _snapshot(folder):
    """Every file under ``folder`` with its size, to compare before and after."""
    return {
        str(p.relative_to(folder)): (Image.open(p).size, p.stat().st_size)
        for p in sorted(folder.rglob("*.png"))
    }


def _fail_after(monkeypatch, saves):
    """Make the Nth PNG save raise, like a disk error or a killed run half way."""
    real_save = Image.Image.save
    count = {"n": 0}

    def flaky(self, *args, **kwargs):
        count["n"] += 1
        if count["n"] > saves:
            raise OSError("simulated failure while encoding")
        return real_save(self, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", flaky)


def _leftovers(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir() if p.name != "out")


def test_interrupted_rerun_keeps_the_previous_results_untouched(monkeypatch, tmp_path):
    out = _first_run(tmp_path, size=16)
    before = _snapshot(out)
    _fail_after(monkeypatch, saves=10)

    with pytest.raises(OSError):
        write_bitplanes(Image.new("RGB", (32, 32), (200, 1, 1)), out)

    assert _snapshot(out) == before  # still all 37 old 16x16 files, nothing new
    assert {size for size, _ in before.values()} == {(16, 16)}
    assert _leftovers(tmp_path) == []  # staging folder is cleaned up


def test_interrupted_first_run_leaves_no_output_folder(monkeypatch, tmp_path):
    _fail_after(monkeypatch, saves=5)

    with pytest.raises(OSError):
        write_bitplanes(Image.new("RGB", (16, 16)), tmp_path / "out")

    assert list(tmp_path.iterdir()) == []


def test_keyboard_interrupt_also_cleans_up(monkeypatch, tmp_path):
    out = _first_run(tmp_path)
    before = _snapshot(out)
    real_save = Image.Image.save

    def interrupted(self, *args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(Image.Image, "save", interrupted)
    with pytest.raises(KeyboardInterrupt):
        write_bitplanes(Image.new("RGB", (32, 32)), out)
    monkeypatch.setattr(Image.Image, "save", real_save)

    assert _snapshot(out) == before
    assert _leftovers(tmp_path) == []


def test_failed_publish_rolls_back_to_the_previous_results(monkeypatch, tmp_path):
    out = _first_run(tmp_path)
    before = _snapshot(out)
    real_rename = bitplanes.os.rename

    def fail_when_publishing(src, dst):
        if ".staging-" in str(src):  # moving the new run into place
            raise OSError("simulated failure while publishing")
        return real_rename(src, dst)

    monkeypatch.setattr(bitplanes.os, "rename", fail_when_publishing)
    with pytest.raises(OSError):
        write_bitplanes(Image.new("RGB", (32, 32)), out)

    assert _snapshot(out) == before  # the old results were moved back
    assert _leftovers(tmp_path) == []


def test_successful_rerun_replaces_everything_with_no_old_files_left(tmp_path):
    out = tmp_path / "out"
    write_bitplanes(Image.new("I;16", (16, 16), 4660), out)  # 16-bit: has low_bits/
    assert (out / "low_bits").is_dir()

    write_bitplanes(Image.new("RGB", (32, 32), (1, 2, 3)), out)  # 8-bit: has none

    assert not (out / "low_bits").exists()
    snapshot = _snapshot(out)
    assert len(snapshot) == 37
    assert {size for size, _ in snapshot.values()} == {(32, 32)}
    assert _leftovers(tmp_path) == []


def test_stale_staging_folders_from_a_killed_run_are_removed(tmp_path):
    stale = tmp_path / ".out.staging-dead"
    stale.mkdir()
    (stale / "R_bit0.png").write_bytes(b"half written")
    old_backup = tmp_path / ".out.backup-dead"
    old_backup.mkdir()

    write_bitplanes(Image.new("RGB", (8, 8)), tmp_path / "out")

    assert _leftovers(tmp_path) == []


def test_analyzer_reports_an_error_and_keeps_old_results_on_interruption(
    monkeypatch, tmp_path
):
    from app.analyzers.base import AnalyzerContext
    from app.analyzers.bitplanes import OUTPUT_FOLDER, BitPlaneAnalyzer

    result_dir = tmp_path / "result"
    result_dir.mkdir()
    small, big = tmp_path / "small.png", tmp_path / "big.png"
    Image.new("RGB", (16, 16), (5, 5, 5)).save(small)
    Image.new("RGB", (32, 32), (6, 6, 6)).save(big)
    first = BitPlaneAnalyzer().run(
        AnalyzerContext(file_path=small, result_dir=result_dir, mime="image/png")
    )
    assert first.status == "nothing"
    before = _snapshot(result_dir / OUTPUT_FOLDER)

    _fail_after(monkeypatch, saves=7)
    second = BitPlaneAnalyzer().run(
        AnalyzerContext(file_path=big, result_dir=result_dir, mime="image/png")
    )

    assert second.status == "error"
    assert _snapshot(result_dir / OUTPUT_FOLDER) == before
    assert sorted(p.name for p in result_dir.iterdir()) == [OUTPUT_FOLDER]
