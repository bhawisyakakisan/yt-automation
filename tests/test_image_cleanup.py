import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from src.image_cleanup import CleanupConfig, cleanup_batch, cleanup_image, validate_restoration


def _make_textured_image(size: tuple[int, int], base_rgb: tuple[int, int, int], seed: int) -> Image.Image:
    rng = np.random.default_rng(seed)
    w, h = size
    noise = rng.integers(-12, 13, size=(h, w, 3), dtype=np.int16)
    arr = np.clip(np.array(base_rgb, dtype=np.int16)[None, None, :] + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


class TestImageCleanup(unittest.TestCase):
    def test_requires_explicit_mask_or_roi(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src = tmp_dir / "field.jpg"
            dst = tmp_dir / "out.jpg"
            _make_textured_image((640, 360), (60, 130, 50), 1).save(src)

            res = cleanup_image(src, dst, CleanupConfig(roi=None))
            self.assertEqual(res.status, "skipped")
            self.assertTrue(dst.exists())

    def test_agricultural_categories_and_exact_outside_preservation(self):
        categories = [
            ("field_photo.png", (1280, 720), (70, 135, 55), 10),
            ("closeup_leaf.jpg", (1280, 720), (35, 110, 35), 20),
            ("fruit_photo.png", (1280, 720), (180, 65, 45), 30),
            ("soil_mulch.webp", (1280, 720), (110, 85, 65), 40),
            ("highres_field.jpg", (1920, 1080), (65, 125, 50), 50),
            ("highres_leaf.png", (2560, 1440), (40, 115, 40), 60),
        ]
        cfg = CleanupConfig(roi=(0.90, 0.85, 0.96, 0.94), max_mask_ratio=0.05)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            preview_dir = tmp_dir / "previews"
            for name, size, color, seed in categories:
                src = tmp_dir / name
                dst = tmp_dir / f"out_{name}"
                _make_textured_image(size, color, seed).save(src)

                res = cleanup_image(src, dst, cfg, preview_dir=preview_dir)
                self.assertEqual(res.status, "cleaned", msg=f"{name}: {res.message}")
                self.assertIsNotNone(res.quality)
                self.assertTrue(res.quality.passed)
                self.assertEqual(res.quality.outside_max_diff, 0.0)
                self.assertEqual(res.dimensions, size)
                self.assertIsNotNone(res.preview_path)
                self.assertTrue(res.preview_path.exists())

    def test_explicit_mask_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src = tmp_dir / "src.png"
            mask_p = tmp_dir / "mask.png"
            dst = tmp_dir / "dst.png"

            _make_textured_image((800, 600), (50, 120, 50), 7).save(src)
            mask = Image.new("L", (800, 600), 0)
            for x in range(700, 740):
                for y in range(500, 540):
                    mask.putpixel((x, y), 255)
            mask.save(mask_p)

            res = cleanup_image(src, dst, CleanupConfig(roi=None), mask_path=mask_p)
            self.assertEqual(res.status, "cleaned")
            self.assertEqual(res.quality.outside_max_diff, 0.0)

    def test_quality_validation_catches_outside_modification(self):
        orig = np.zeros((100, 100, 3), dtype=np.uint8)
        bad = orig.copy()
        bad[10, 10] = [255, 255, 255]  # Outside mask!
        mask = np.zeros((100, 100), dtype=np.uint8)
        mask[80:90, 80:90] = 255

        q = validate_restoration(orig, bad, mask)
        self.assertFalse(q.passed)
        self.assertEqual(q.outside_max_diff, 255.0)

    def test_batch_processing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_dir = tmp_dir / "in"
            out_dir = tmp_dir / "out"
            in_dir.mkdir()
            for ext in (".png", ".jpg", ".webp"):
                _make_textured_image((640, 360), (45, 115, 45), 99).save(in_dir / f"img{ext}")

            cfg = CleanupConfig(roi=(0.90, 0.85, 0.95, 0.93))
            summary = cleanup_batch(in_dir, out_dir, cfg)
            self.assertEqual(summary.total, 3)
            self.assertEqual(summary.cleaned, 3)
            self.assertEqual(summary.failed, 0)
            self.assertEqual(summary.errors, 0)


if __name__ == "__main__":
    unittest.main()
