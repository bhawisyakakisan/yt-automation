import subprocess
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

html_path = Path(sys.argv[1] if len(sys.argv) > 1 else "output/hf_kisan_pics/index.html").resolve()
out_path = Path(sys.argv[2] if len(sys.argv) > 2 else "output/kisan_badlega_chrome.mp4").resolve()
audio_path = html_path.parent / "audio.mp3"

fps = 24
duration = 51.5
total_frames = int(fps * duration)

ffmpeg_cmd = [
    "ffmpeg", "-y",
    "-f", "image2pipe", "-vcodec", "mjpeg", "-r", str(fps), "-i", "-",
]
if audio_path.exists():
    ffmpeg_cmd += ["-i", str(audio_path), "-c:a", "aac", "-shortest"]
ffmpeg_cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16", str(out_path)]

proc = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE)

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    page.add_init_script("window.__HF_RENDERING__ = true;")
    page.goto(html_path.as_uri(), wait_until="networkidle")
    page.evaluate("() => document.fonts.ready")

    for i in range(total_frames):
        t = i / fps
        page.evaluate("(t) => window.__hf.seek(t)", t)
        proc.stdin.write(page.screenshot(type="jpeg", quality=92))

    browser.close()

proc.stdin.close()
proc.wait()
print(f"Rendered {out_path} ({total_frames} frames)")
