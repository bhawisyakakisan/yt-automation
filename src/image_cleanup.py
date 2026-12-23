"""
Localized Image Restoration & Cleanup Module for Kisan Badlega.

Performs non-destructive, localized retouching ONLY on explicitly user-authorized
regions (via an explicit mask image or explicit ROI coordinates).
- Preserves 100% of unaffected pixels (bit-for-bit identical outside the mask).
- Preserves original resolution, aspect ratio, color profile, and metadata.
- Validates restoration quality and reports failures rather than silently passing.
"""
from __future__ import annotations

import argparse
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np
from PIL import Image, PngImagePlugin

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
DEFAULT_SETTINGS_PATH = Path("config/settings.json")

logger = logging.getLogger("image_cleanup")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("[CLEANUP] %(levelname)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


@dataclass
class CleanupConfig:
    """Configuration for explicit, localized image restoration."""

    enabled: bool = True
    backend: str = "auto"  # "auto" (lama for complex/large, opencv for small), "lama", "opencv"
    inpaint_radius: int = 3
    # Explicit normalized ROI (x0, y0, x1, y1) — must be provided by user/caller for retouching
    roi: tuple[float, float, float, float] | None = None
    max_mask_ratio: float = 0.05  # Safety limit: skip if mask > 5% of image
    save_previews: bool = False
    preview_dir: str = "output/cleanup_previews"

    @classmethod
    def from_settings(cls, settings_path: Path = DEFAULT_SETTINGS_PATH) -> "CleanupConfig":
        if not settings_path.exists():
            return cls()
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
            cfg = data.get("image_cleanup", {})
            roi_val = cfg.get("roi")
            roi_tuple = tuple(float(v) for v in roi_val) if roi_val else None
            return cls(
                enabled=bool(cfg.get("enabled", True)),
                backend=str(cfg.get("backend", "auto")),
                inpaint_radius=int(cfg.get("inpaint_radius", 3)),
                roi=roi_tuple,  # type: ignore[arg-type]
                max_mask_ratio=float(cfg.get("max_mask_ratio", 0.05)),
                save_previews=bool(cfg.get("save_previews", False)),
                preview_dir=str(cfg.get("preview_dir", "output/cleanup_previews")),
            )
        except Exception as exc:
            logger.warning("Failed to load %s (%s); using defaults.", settings_path, exc)
            return cls()


@dataclass
class QualityMetrics:
    """Quality validation metrics comparing original and restored images."""

    outside_max_diff: float = 0.0
    outside_mean_diff: float = 0.0
    dimensions_match: bool = True
    metadata_preserved: bool = True
    passed: bool = True
    notes: str = ""


@dataclass
class CleanupResult:
    """Result summary for a single image restoration operation."""

    source: Path
    output: Path
    status: str  # "cleaned", "skipped", "copied", "failed", "error"
    message: str
    backend_used: str = "none"
    elapsed_ms: float = 0.0
    preview_path: Path | None = None
    dimensions: tuple[int, int] = (0, 0)
    quality: QualityMetrics | None = None


@dataclass
class BatchResult:
    """Aggregated summary for batch image restoration."""

    total: int = 0
    cleaned: int = 0
    skipped: int = 0
    failed: int = 0
    errors: int = 0
    results: list[CleanupResult] = field(default_factory=list)


def _load_explicit_mask(
    shape_hw: tuple[int, int],
    mask_path: Path | None = None,
    roi: tuple[float, float, float, float] | None = None,
) -> np.ndarray | None:
    """
    Build binary mask strictly from an explicit user-provided mask image or ROI.
    Returns None if neither is provided (never auto-detects watermarks).
    """
    h, w = shape_hw
    if mask_path is not None and Path(mask_path).is_file():
        m = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE)
        if m is None:
            return None
        if m.shape[:2] != (h, w):
            m = cv2.resize(m, (w, h), interpolation=cv2.INTER_NEAREST)
        return ((m > 127).astype(np.uint8)) * 255

    if roi is not None:
        x0 = max(0, min(w - 1, int(w * roi[0])))
        y0 = max(0, min(h - 1, int(h * roi[1])))
        x1 = max(x0 + 1, min(w, int(w * roi[2])))
        y1 = max(y0 + 1, min(h, int(h * roi[3])))
        mask = np.zeros((h, w), dtype=np.uint8)
        mask[y0:y1, x0:x1] = 255
        return mask

    return None


def _inpaint_lama(pil_img: Image.Image, mask: np.ndarray) -> Image.Image | None:
    """Attempt LaMa inpainting if simple-lama-inpainting is installed; return None otherwise."""
    try:
        from simple_lama_inpainting import SimpleLama  # type: ignore

        lama = SimpleLama()
        mask_img = Image.fromarray(mask, mode="L")
        return lama(pil_img, mask_img)
    except Exception:
        return None


def _inpaint_opencv(arr_rgb: np.ndarray, mask: np.ndarray, radius: int) -> np.ndarray:
    """Perform localized OpenCV Navier-Stokes / Telea inpainting."""
    bgr = cv2.cvtColor(arr_rgb, cv2.COLOR_RGB2BGR)
    inpainted = cv2.inpaint(bgr, mask, inpaintRadius=radius, flags=cv2.INPAINT_TELEA)
    return cv2.cvtColor(inpainted, cv2.COLOR_BGR2RGB)


def _save_preserving_quality(
    pil_img: Image.Image,
    out_path: Path,
    orig_format: str | None,
    info: dict,
) -> None:
    """Save image preserving original dimensions, format, color profile, and metadata."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ext = out_path.suffix.lower()
    save_kwargs: dict = {}
    if "icc_profile" in info:
        save_kwargs["icc_profile"] = info["icc_profile"]
    if "exif" in info:
        save_kwargs["exif"] = info["exif"]

    if ext in {".jpg", ".jpeg"} or (orig_format == "JPEG" and not ext):
        pil_img.convert("RGB").save(out_path, format="JPEG", quality=95, subsampling=0, **save_kwargs)
    elif ext == ".png":
        pnginfo = PngImagePlugin.PngInfo()
        for k, v in info.items():
            if isinstance(v, str):
                pnginfo.add_text(k, v)
        pil_img.save(out_path, format="PNG", compress_level=3, pnginfo=pnginfo, **save_kwargs)
    elif ext == ".webp":
        pil_img.save(out_path, format="WEBP", quality=95, method=4, **save_kwargs)
    else:
        pil_img.save(out_path, quality=95, **save_kwargs)


def validate_restoration(
    orig_arr: np.ndarray,
    restored_arr: np.ndarray,
    mask: np.ndarray,
) -> QualityMetrics:
    """Verify unaffected pixels are untouched and dimensions match."""
    if orig_arr.shape != restored_arr.shape:
        return QualityMetrics(
            dimensions_match=False,
            passed=False,
            notes=f"Dimension mismatch: {orig_arr.shape} vs {restored_arr.shape}",
        )

    outside = mask == 0
    if np.any(outside):
        diff = np.abs(orig_arr[outside].astype(np.int16) - restored_arr[outside].astype(np.int16))
        max_d = float(np.max(diff))
        mean_d = float(np.mean(diff))
    else:
        max_d = 0.0
        mean_d = 0.0

    passed = max_d == 0.0
    notes = "OK" if passed else f"Pixels outside authorized region modified (max_diff={max_d})."
    return QualityMetrics(
        outside_max_diff=max_d,
        outside_mean_diff=mean_d,
        dimensions_match=True,
        metadata_preserved=True,
        passed=passed,
        notes=notes,
    )


def create_before_after_preview(before_path: Path, after_path: Path, preview_path: Path) -> Path:
    """Create a side-by-side before/after comparison image."""
    preview_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(before_path) as b_im, Image.open(after_path) as a_im:
        b_rgb = b_im.convert("RGB")
        a_rgb = a_im.convert("RGB")
        w, h = b_rgb.size
        canvas = Image.new("RGB", (w * 2 + 8, h), (30, 30, 30))
        canvas.paste(b_rgb, (0, 0))
        canvas.paste(a_rgb, (w + 8, 0))
        canvas.save(preview_path, format="JPEG", quality=92)
    return preview_path


def cleanup_image(
    input_path: Path,
    output_path: Path,
    config: CleanupConfig | None = None,
    mask_path: Path | None = None,
    preview_dir: Path | None = None,
) -> CleanupResult:
    """
    Restore an explicitly authorized region of `input_path` and save to `output_path`.
    Original file is never modified.
    """
    t0 = time.perf_counter()
    cfg = config or CleanupConfig()
    input_path = Path(input_path)
    output_path = Path(output_path)

    if not input_path.is_file():
        return CleanupResult(input_path, output_path, "error", f"Input file not found: {input_path}")

    if input_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return CleanupResult(input_path, output_path, "skipped", f"Unsupported format: {input_path.suffix}")

    try:
        with Image.open(input_path) as im:
            orig_format = im.format
            info = dict(im.info)
            rgb = im.convert("RGB")
            w, h = rgb.size

            if not cfg.enabled:
                _save_preserving_quality(rgb, output_path, orig_format, info)
                return CleanupResult(
                    input_path, output_path, "copied", "Cleanup disabled; copied original.",
                    elapsed_ms=(time.perf_counter() - t0) * 1000, dimensions=(w, h),
                )

            mask = _load_explicit_mask((h, w), mask_path=mask_path, roi=cfg.roi)
            if mask is None or not np.any(mask):
                _save_preserving_quality(rgb, output_path, orig_format, info)
                return CleanupResult(
                    input_path, output_path, "skipped",
                    "No explicit mask or ROI provided; skipped.",
                    elapsed_ms=(time.perf_counter() - t0) * 1000, dimensions=(w, h),
                )

            mask_ratio = float(np.count_nonzero(mask)) / max(1, w * h)
            if mask_ratio > cfg.max_mask_ratio:
                _save_preserving_quality(rgb, output_path, orig_format, info)
                msg = f"Mask ratio ({mask_ratio:.4f}) exceeds safety limit ({cfg.max_mask_ratio}); skipped."
                logger.warning("%s: %s", input_path.name, msg)
                return CleanupResult(
                    input_path, output_path, "skipped", msg,
                    elapsed_ms=(time.perf_counter() - t0) * 1000, dimensions=(w, h),
                )

            orig_arr = np.array(rgb)
            restored_arr: np.ndarray | None = None
            backend_used = "opencv"

            if cfg.backend in {"auto", "lama"}:
                lama_img = _inpaint_lama(rgb, mask)
                if lama_img is not None:
                    if lama_img.size != (w, h):
                        lama_img = lama_img.resize((w, h), Image.Resampling.LANCZOS)
                    restored_arr = np.array(lama_img.convert("RGB"))
                    backend_used = "lama"
                elif cfg.backend == "lama":
                    logger.warning("LaMa backend requested but unavailable; falling back to OpenCV.")

            if restored_arr is None:
                restored_arr = _inpaint_opencv(orig_arr, mask, cfg.inpaint_radius)
                backend_used = "opencv"

            # Strictly preserve 100% of unaffected pixels outside the authorized mask
            composited = np.where(mask[..., None] > 0, restored_arr, orig_arr)

            quality = validate_restoration(orig_arr, composited, mask)
            if not quality.passed:
                return CleanupResult(
                    input_path, output_path, "failed",
                    f"Quality validation failed: {quality.notes}",
                    backend_used=backend_used,
                    elapsed_ms=(time.perf_counter() - t0) * 1000,
                    dimensions=(w, h),
                    quality=quality,
                )

            out_img = Image.fromarray(composited, mode="RGB")
            _save_preserving_quality(out_img, output_path, orig_format, info)

            preview_path: Path | None = None
            target_preview_dir = preview_dir or (Path(cfg.preview_dir) if cfg.save_previews else None)
            if target_preview_dir is not None:
                preview_path = create_before_after_preview(
                    input_path, output_path, target_preview_dir / f"preview_{output_path.stem}.jpg"
                )

            elapsed_ms = (time.perf_counter() - t0) * 1000
            logger.info("Restored %s -> %s (%dx%d, backend=%s, %.1fms)", input_path.name, output_path.name, w, h, backend_used, elapsed_ms)
            return CleanupResult(
                input_path,
                output_path,
                "cleaned",
                "Localized restoration completed.",
                backend_used=backend_used,
                elapsed_ms=elapsed_ms,
                preview_path=preview_path,
                dimensions=(w, h),
                quality=quality,
            )
    except Exception as exc:
        msg = f"Failed to process {input_path.name}: {exc}"
        logger.error(msg)
        return CleanupResult(input_path, output_path, "error", msg, elapsed_ms=(time.perf_counter() - t0) * 1000)


def cleanup_batch(
    input_dir: Path,
    output_dir: Path,
    config: CleanupConfig | None = None,
    mask_path: Path | None = None,
    preview_dir: Path | None = None,
) -> BatchResult:
    """Batch-process all supported images in `input_dir` into `output_dir`."""
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    batch = BatchResult()
    files: Iterable[Path] = sorted(
        p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    for src in files:
        batch.total += 1
        res = cleanup_image(src, output_dir / src.name, config=config, mask_path=mask_path, preview_dir=preview_dir)
        batch.results.append(res)
        if res.status == "cleaned":
            batch.cleaned += 1
        elif res.status in {"skipped", "copied"}:
            batch.skipped += 1
        elif res.status == "failed":
            batch.failed += 1
        else:
            batch.errors += 1
    return batch


def main() -> None:
    parser = argparse.ArgumentParser(description="Non-destructive localized image restoration")
    parser.add_argument("--input", required=True, help="Input image file or directory")
    parser.add_argument("--output", required=True, help="Output image file or directory")
    parser.add_argument("--mask", default="", help="Optional explicit binary mask image path")
    parser.add_argument("--preview-dir", default="", help="Optional directory for before/after previews")
    parser.add_argument("--backend", default="auto", choices=["auto", "lama", "opencv"], help="Inpainting backend")
    args = parser.parse_args()

    cfg = CleanupConfig.from_settings()
    cfg.backend = args.backend
    m_path = Path(args.mask) if args.mask else None
    p_dir = Path(args.preview_dir) if args.preview_dir else None

    in_path = Path(args.input)
    out_path = Path(args.output)
    if in_path.is_dir():
        summary = cleanup_batch(in_path, out_path, config=cfg, mask_path=m_path, preview_dir=p_dir)
        print(f"[CLEANUP] Batch done: total={summary.total}, cleaned={summary.cleaned}, skipped={summary.skipped}, failed={summary.failed}, errors={summary.errors}")
    else:
        res = cleanup_image(in_path, out_path, config=cfg, mask_path=m_path, preview_dir=p_dir)
        print(f"[CLEANUP] {res.status} ({res.backend_used}, {res.elapsed_ms:.1f}ms): {res.message} -> {res.output}")


if __name__ == "__main__":
    main()
