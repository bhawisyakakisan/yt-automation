"""Template-Based Video Renderer using NotebookLM Audio + Gemini Scene Planning & Images.

Pipeline:
1. Measure audio.mp3 duration via ffprobe.
2. Upload audio.mp3 to Gemini Files API and segment it into synchronized scenes
   with headlines, subtitles, word-level timings, and topic image prompts.
3. Generate 16:9 topic images via Google Imagen 3 / Gemini Image API (with fallbacks).
4. Inject scenes + audio into the HTML motion-graphics template (1920x1080 @ 24fps).
5. Render frame-by-frame via Playwright Chromium -> FFmpeg MP4 pipe.
"""
import argparse
import base64
import functools
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path
import requests
from PIL import Image, ImageDraw

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TEMPLATE = ROOT / "context" / "video_templates" / "dual_layer_editorial.html"

LAYOUT_PAIRS = [
    ("right", "left"),
    ("left", "right"),
    ("center", "center"),
]
IMAGE_ANIMS = ["zoom", "zoom-out"]
TRANSITIONS = ["push-down", "push-up", "push-right", "push-left", "zoom-out", "fade"]


def get_audio_duration(audio_path: Path) -> float:
    """Return audio duration in seconds using ffprobe."""
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode == 0 and res.stdout.strip():
        try:
            dur = float(res.stdout.strip())
            if dur > 0:
                return dur
        except ValueError:
            pass
    raise RuntimeError(f"Could not determine audio duration for {audio_path}: {res.stderr}")


def _upload_audio_to_gemini(audio_path: Path, api_key: str) -> str | None:
    """Upload audio file to Gemini Files API and wait until ACTIVE."""
    file_size = audio_path.stat().st_size
    mime_type = "audio/mpeg" if audio_path.suffix.lower() == ".mp3" else "audio/mp4"

    init_url = f"https://generativelanguage.googleapis.com/upload/v1beta/files?key={api_key}"
    headers = {
        "X-Goog-Upload-Protocol": "resumable",
        "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(file_size),
        "X-Goog-Upload-Header-Content-Type": mime_type,
        "Content-Type": "application/json",
    }
    init_res = requests.post(
        init_url,
        headers=headers,
        json={"file": {"display_name": audio_path.name}},
        timeout=60,
    )
    if init_res.status_code != 200:
        print(f"[GEMINI FILES] Init upload failed ({init_res.status_code}): {init_res.text[:200]}")
        return None

    upload_url = init_res.headers.get("X-Goog-Upload-URL")
    if not upload_url:
        print("[GEMINI FILES] Missing X-Goog-Upload-URL header.")
        return None

    with open(audio_path, "rb") as f:
        audio_bytes = f.read()

    up_headers = {
        "Content-Length": str(file_size),
        "X-Goog-Upload-Offset": "0",
        "X-Goog-Upload-Command": "upload, finalize",
    }
    up_res = requests.post(upload_url, headers=up_headers, data=audio_bytes, timeout=300)
    if up_res.status_code != 200:
        print(f"[GEMINI FILES] Upload failed ({up_res.status_code}): {up_res.text[:200]}")
        return None

    file_info = up_res.json().get("file", {})
    file_uri = file_info.get("uri")
    file_name = file_info.get("name")
    if not file_uri or not file_name:
        return None

    # Poll until file state is ACTIVE
    for _ in range(30):
        state = file_info.get("state", "ACTIVE")
        if state == "ACTIVE":
            return file_uri
        if state == "FAILED":
            print("[GEMINI FILES] Uploaded audio processing failed.")
            return None
        time.sleep(2)
        chk = requests.get(
            f"https://generativelanguage.googleapis.com/v1beta/{file_name}?key={api_key}",
            timeout=30,
        )
        if chk.status_code == 200:
            file_info = chk.json()
    return file_uri


def _build_word_timings(title: str, scene_duration: float) -> list[dict]:
    """Create evenly spaced word animation entries for a scene title."""
    tokens = [w.strip() for w in title.upper().split() if w.strip()]
    if not tokens:
        tokens = ["BEYOND", "THE", "OBVIOUS"]
    window = min(max(scene_duration * 0.55, 0.8), 3.0)
    step = window / max(len(tokens), 1)
    words = []
    for i, tok in enumerate(tokens):
        w_start = round(0.06 + i * step, 2)
        w_end = round(w_start + max(step * 1.1, 0.35), 2)
        if i == 0:
            w_type = "highlight"
        elif i == len(tokens) - 1:
            w_type = "power"
        elif len(tok) <= 3:
            w_type = "minor"
        else:
            w_type = "normal"
        words.append({"text": tok, "start": w_start, "end": w_end, "type": w_type})
    return words


def normalize_scenes(
    raw_scenes: list[dict],
    duration: float,
    brand: str,
    topic: str,
) -> list[dict]:
    """Ensure scenes are continuous from 0 to duration with all required template fields."""
    if not raw_scenes:
        return _fallback_scenes(duration, brand, topic)

    cleaned = []
    for idx, s in enumerate(raw_scenes):
        try:
            start = float(s.get("start", 0))
            end = float(s.get("end", 0))
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        cleaned.append({
            "start": max(0.0, start),
            "end": min(duration, end),
            "eyebrow": str(s.get("eyebrow") or f"{idx + 1:02d} • INSIGHT").upper()[:45],
            "title": str(s.get("title") or topic).upper()[:55],
            "subtitle": str(s.get("subtitle") or "")[:120],
            "image_prompt": str(
                s.get("image_prompt")
                or f"Cinematic dark editorial illustration about {topic}, moody lighting, ultra-detailed 16:9"
            ),
            "words": s.get("words") if isinstance(s.get("words"), list) else None,
        })

    if not cleaned:
        return _fallback_scenes(duration, brand, topic)

    cleaned.sort(key=lambda x: x["start"])
    cleaned[0]["start"] = 0.0
    for i in range(len(cleaned) - 1):
        cleaned[i]["end"] = cleaned[i + 1]["start"]
    cleaned[-1]["end"] = round(duration, 2)

    # Filter out any zero-length scenes created by clamping
    cleaned = [s for s in cleaned if s["end"] - s["start"] >= 0.5]
    if not cleaned:
        return _fallback_scenes(duration, brand, topic)
    cleaned[0]["start"] = 0.0
    cleaned[-1]["end"] = round(duration, 2)

    total = len(cleaned)
    final_scenes = []
    layout_idx = 0
    prev_title = None
    prev_img_group = -1
    for i, s in enumerate(cleaned):
        scene_dur = s["end"] - s["start"]
        img_group = i // max(1, total // 15)
        cur_title = s["title"].strip()
        if prev_title is not None and cur_title != prev_title and img_group != prev_img_group:
            layout_idx += 1
        scene_transition = TRANSITIONS[i % len(TRANSITIONS)] if (i == 0 or img_group != prev_img_group) else "none"
        prev_title = cur_title
        prev_img_group = img_group
        img_pos, txt_pos = LAYOUT_PAIRS[layout_idx % len(LAYOUT_PAIRS)]
        words = s["words"] or _build_word_timings(s["title"], scene_dur)
        # Validate word entries
        valid_words = []
        for w in words:
            if isinstance(w, dict) and w.get("text"):
                valid_words.append({
                    "text": str(w["text"]).upper(),
                    "start": round(float(w.get("start", 0.1)), 2),
                    "end": round(float(w.get("end", 0.6)), 2),
                    "type": w.get("type") if w.get("type") in {"minor", "normal", "power", "highlight"} else "normal",
                })
        if not valid_words:
            valid_words = _build_word_timings(s["title"], scene_dur)

        eyebrow_text = s["eyebrow"]
        subtitle_text = s["subtitle"]
        if total >= 4 and (i > 0 and (i % 15 == 0 or i == total - 1)):
            eyebrow_text = "🔔 SUBSCRIBE • KISAN BADLEGA"

        final_scenes.append({
            "start": round(s["start"], 2),
            "end": round(s["end"], 2),
            "brand": brand,
            "eyebrow": eyebrow_text,
            "title": s["title"],
            "subtitle": subtitle_text,
            "image_prompt": s["image_prompt"],
            "backgroundImage": "",
            "image": "",
            "imagePosition": img_pos,
            "textPosition": txt_pos,
            "imageAnimation": IMAGE_ANIMS[i % len(IMAGE_ANIMS)],
            "transition": scene_transition,
            "footerLeft": topic.upper()[:28],
            "footerRight": f"{i + 1:02d} / {total:02d}",
            "words": valid_words,
        })
    return final_scenes


def _fallback_scenes(duration: float, brand: str, topic: str, count: int = 15) -> list[dict]:
    """Generate evenly spaced scenes when Gemini audio segmentation is unavailable."""
    seg = duration / count
    raw = []
    for i in range(count):
        raw.append({
            "start": round(i * seg, 2),
            "end": round((i + 1) * seg, 2),
            "eyebrow": f"{i + 1:02d} • CHAPTER {i + 1}",
            "title": topic.upper()[:45],
            "subtitle": f"Exploring key ideas behind {topic}",
            "image_prompt": (
                f"Cinematic dark editorial artwork for '{topic}', scene {i + 1}, "
                "dramatic amber and deep teal lighting, photorealistic, 16:9"
            ),
        })
    return normalize_scenes(raw, duration, brand, topic)


def _whisper_scenes_from_audio(
    audio_path: Path,
    duration: float,
    topic: str,
    brand: str,
    max_scenes: int = 16,
) -> list[dict] | None:
    """Transcribe audio locally using IndicConformerASR and build synced scenes."""
    try:
        from src.transcribe import transcribe_audio
    except ImportError:
        print("[ASR] src.transcribe not available; skipping local transcription.")
        return None

    try:
        print(f"[ASR] Transcribing {audio_path.name} with IndicConformerASR...")
        result = transcribe_audio(str(audio_path), language_id="hi", with_timestamps=True)
        all_words = [
            {"text": w["word"], "start": float(w["start"]), "end": float(w["end"])}
            for w in result.get("words", [])
            if w.get("word")
        ]
        if not all_words:
            return None

        # Group words into short 8-10 word chunks so captions stay 1-2 lines and synced with audio
        chunk_size = min(10, max(6, (len(all_words) + max_scenes - 1) // max_scenes))
        raw_scenes = []
        for idx in range(0, len(all_words), chunk_size):
            words_list = all_words[idx : idx + chunk_size]
            s_start = words_list[0]["start"]
            s_end = words_list[-1]["end"]
            full_text = " ".join(w["text"] for w in words_list).strip()
            headline_words = [w["text"] for w in words_list[:4]]
            title = " ".join(headline_words).strip(".,!?;:\"'") or topic
            subtitle = full_text[:115] + ("..." if len(full_text) > 115 else "")

            scene_words = []
            for wi, w in enumerate(words_list):
                scene_words.append({
                    "text": w["text"].strip(".,!?;:\"'"),
                    "start": round(max(0.05, w["start"] - s_start), 2),
                    "end": round(max(0.25, w["end"] - s_start), 2),
                    "type": "highlight" if wi == 0 else ("power" if wi == len(words_list) - 1 else "normal"),
                })

            raw_scenes.append({
                "start": s_start,
                "end": s_end,
                "eyebrow": f"{len(raw_scenes) + 1:02d} • {topic[:22].upper()}",
                "title": title,
                "subtitle": subtitle,
                "image_prompt": (
                    f"Cinematic dark editorial visual for '{topic}': {subtitle}. "
                    "Dramatic lighting, photorealistic, ultra-detailed, 16:9, no text"
                ),
                "words": scene_words or None,
            })

        # Deduplicate consecutive identical titles/subtitles so text never repeats back-to-back
        deduped_scenes = []
        for sc in raw_scenes:
            if deduped_scenes and sc["subtitle"] == deduped_scenes[-1]["subtitle"]:
                deduped_scenes[-1]["end"] = max(deduped_scenes[-1]["end"], sc["end"])
            else:
                deduped_scenes.append(sc)

        scenes = normalize_scenes(deduped_scenes, duration, brand, topic)
        print(f"[WHISPER] Built {len(scenes)} synced scenes from local transcription.")
        return scenes
    except Exception as exc:
        print(f"[WHISPER] Local transcription failed ({exc}); falling back.")
        return None


def _refine_scenes_with_gemini(scenes: list[dict], topic: str, storage_state: Path = Path("storage_state.json")) -> list[dict]:
    """Use Grok (xAI) or Gemini Web to clean up transcribed scene titles/subtitles while preserving exact audio timestamps."""
    grok_key = (os.getenv("GROK_API_KEY") or os.getenv("XAI_API_KEY") or "").strip()
    if not scenes or (not grok_key and not storage_state.exists()):
        return scenes

    payload = [{"index": i, "start": s["start"], "end": s["end"], "text": s["subtitle"]} for i, s in enumerate(scenes)]
    prompt = (
        f"Topic: {topic}\n"
        "Below are ASR-transcribed scenes with exact audio timestamps. "
        "Fix any ASR spelling/punctuation errors in 'text' and write a short 3-5 word 'title' and clean 'subtitle' (max 110 chars) "
        "in Hindi (Devanagari script) for each scene, keeping the exact spoken meaning so it stays synced with the audio. "
        "Return ONLY a JSON array of objects with keys: index, title, subtitle.\n"
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    try:
        if grok_key:
            grok_model = os.getenv("GROK_MODEL", "grok-3-mini")
            res = requests.post(
                "https://api.x.ai/v1/chat/completions",
                headers={"Authorization": f"Bearer {grok_key}", "Content-Type": "application/json"},
                json={"model": grok_model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2},
                timeout=25,
            )
            raw = res.json()["choices"][0]["message"]["content"] if res.status_code == 200 else ""
        else:
            from src.gemini_web import ask_gemini_web
            raw = ask_gemini_web(prompt, storage_state)

        match = re.search(r"\[[\s\S]*\]", raw)
        if match:
            for item in json.loads(match.group(0)):
                idx = item.get("index")
                if isinstance(idx, int) and 0 <= idx < len(scenes):
                    if item.get("title"):
                        scenes[idx]["title"] = str(item["title"]).strip()[:80]
                    if item.get("subtitle"):
                        scenes[idx]["subtitle"] = str(item["subtitle"]).strip()[:120]
            print(f"[SCENE DIRECTOR] Refined {len(scenes)} transcribed scenes with {'Grok' if grok_key else 'Gemini'}.")
    except Exception as exc:
        print(f"[SCENE DIRECTOR] AI scene refinement failed ({exc}); keeping raw ASR text.")
    return scenes


def plan_scenes_from_audio(
    audio_path: Path,
    duration: float,
    topic: str,
    brand: str,
    max_scenes: int = 60,
) -> list[dict]:
    """Transcribe audio locally, refine captions with Gemini, and fall back to evenly spaced scenes."""
    target_count = min(max(15, int(duration / 8)), max_scenes)
    whisper_scenes = _whisper_scenes_from_audio(audio_path, duration, topic, brand, max_scenes=target_count)
    if whisper_scenes:
        return _refine_scenes_with_gemini(whisper_scenes, topic)
    return _fallback_scenes(duration, brand, topic, count=target_count)


def _generate_single_image(prompt: str, out_path: Path, api_key: str) -> bool:
    """Fallback 16:9 image via Imagen 3 / Gemini API (if GEMINI_API_KEY set) or dark editorial gradient."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # 1. Google Imagen 3 (only if GEMINI_API_KEY is provided)
    if api_key:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict?key={api_key}"
            res = requests.post(
                url,
                json={"instances": [{"prompt": prompt}], "parameters": {"sampleCount": 1, "aspectRatio": "16:9"}},
                timeout=60,
            )
            if res.status_code == 200:
                preds = res.json().get("predictions", [])
                if preds and preds[0].get("bytesBase64Encoded"):
                    out_path.write_bytes(base64.b64decode(preds[0]["bytesBase64Encoded"]))
                    return True
            else:
                print(f"[IMAGEN 3] Status {res.status_code}: {res.text[:140]}")
        except Exception as exc:
            print(f"[IMAGEN 3] Request failed: {exc}")

        # 2. Gemini native image generation fallback
        try:
            g_url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash-exp-image-generation:generateContent?key={api_key}"
            res = requests.post(
                g_url,
                json={
                    "contents": [{"parts": [{"text": f"Generate a 16:9 widescreen cinematic image: {prompt}"}]}],
                    "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
                },
                timeout=60,
            )
            if res.status_code == 200:
                parts = res.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
                for part in parts:
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        out_path.write_bytes(base64.b64decode(inline["data"]))
                        return True
        except Exception as exc:
            print(f"[GEMINI IMAGE] Fallback failed: {exc}")

    # 3. Dark editorial gradient placeholder (no Pollinations)
    img = Image.new("RGB", (1280, 720), (14, 22, 32))
    draw = ImageDraw.Draw(img)
    for y in range(720):
        c = int(12 + (y / 720) * 20)
        draw.line([(0, y), (1280, y)], fill=(c, c + 8, c + 16))
    img.save(out_path, "JPEG", quality=90)
    return True


def generate_scene_images(
    scenes: list[dict],
    images_dir: Path,
    max_images: int = 16,
    storage_state: Path | None = None,
    topic: str = "",
) -> list[dict]:
    """Collect topic-related images via direct Google Image search & download (no Gemini)."""
    images_dir.mkdir(parents=True, exist_ok=True)
    generated_paths = []

    unique_count = min(15, len(scenes), max_images)
    pending_prompts = []
    for i in range(unique_count):
        img_file = images_dir / f"scene_{i + 1:02d}.jpg"
        generated_paths.append(f"images/{img_file.name}")
        if not (img_file.exists() and img_file.stat().st_size > 8000):
            query = scenes[i].get("title") or scenes[i].get("image_prompt") or topic
            pending_prompts.append((query, img_file))

    if pending_prompts:
        from src.image_search import download_topic_images
        search_topic = topic or (scenes[0].get("title") if scenes else "farming")
        print(f"[IMAGES] Searching Google Images for '{search_topic}' ({len(pending_prompts)} scenes)...")
        download_topic_images(search_topic, pending_prompts)

    valid_paths = [rel for rel in generated_paths if (images_dir / Path(rel).name).exists() and (images_dir / Path(rel).name).stat().st_size > 8000]
    min_required = min(len(generated_paths), 10)
    if len(valid_paths) < min_required:
        raise RuntimeError(f"Only {len(valid_paths)} Google images downloaded; at least {min_required} are required (no fallback).")

    prev_img_idx = -1
    layout_idx = -1
    for i, s in enumerate(scenes):
        img_idx = min(len(valid_paths) - 1, (i * len(valid_paths)) // max(1, len(scenes)))
        rel = valid_paths[img_idx]
        s["image"] = rel
        s["backgroundImage"] = rel
        if img_idx != prev_img_idx:
            layout_idx += 1
            s["transition"] = TRANSITIONS[layout_idx % len(TRANSITIONS)]
        else:
            s["transition"] = "none"
        img_pos, txt_pos = LAYOUT_PAIRS[layout_idx % len(LAYOUT_PAIRS)]
        s["imagePosition"] = img_pos
        s["textPosition"] = txt_pos
        prev_img_idx = img_idx
        s.pop("image_prompt", None)
    return scenes


def build_template_html(
    template_path: Path,
    out_html: Path,
    scenes: list[dict],
    duration: float,
    fps: int,
    title: str,
    brand: str,
) -> Path:
    """Inject duration, fps, brand, and scenes JSON into the HTML template."""
    html = template_path.read_text(encoding="utf-8")
    html = re.sub(r'data-duration="[^"]*"', f'data-duration="{duration:.2f}"', html)
    html = re.sub(r'data-fps="[^"]*"', f'data-fps="{fps}"', html)
    html = re.sub(r"<title>.*?</title>", f"<title>{title}</title>", html, flags=re.S)
    html = html.replace("MAXXPACE SOLUTIONS", brand)

    scenes_json = json.dumps({"scenes": scenes}, ensure_ascii=False, indent=2)
    html = re.sub(
        r'(<script type="application/json" id="scenes-data">).*?(</script>)',
        lambda m: f"{m.group(1)}\n{scenes_json}\n{m.group(2)}",
        html,
        flags=re.S,
    )
    out_html.write_text(html, encoding="utf-8")
    return out_html


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class _QuietTCPServer(socketserver.TCPServer):
    def handle_error(self, request, client_address):
        pass


def render_html_to_mp4(work_dir: Path, audio_path: Path, out_mp4: Path, duration: float, fps: int = 24):
    """Render index.html frames with Playwright Chromium and pipe to FFmpeg with audio."""
    from playwright.sync_api import sync_playwright

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(_QuietHandler, directory=str(work_dir))
    httpd = _QuietTCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    total_frames = max(1, int(round(duration * fps)))
    ffmpeg_cmd = [
        "ffmpeg", "-y",
        "-f", "image2pipe", "-vcodec", "mjpeg", "-r", str(fps), "-i", "-",
        "-i", str(audio_path),
        "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-shortest",
        str(out_mp4),
    ]

    print(f"[RENDER] Rendering {total_frames} frames ({duration:.2f}s @ {fps}fps) to {out_mp4}...")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            page = browser.new_page(viewport={"width": 1920, "height": 1080})
            page.add_init_script("window.__HF_RENDERING__ = true;")
            page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="networkidle", timeout=60000)
            page.evaluate("document.fonts ? document.fonts.ready : Promise.resolve()")

            ffmpeg_log = work_dir / "ffmpeg_render.log"
            with open(ffmpeg_log, "wb") as log_f:
                proc = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_f)
                log_every = max(1, fps * 5)
                for frame_idx in range(total_frames):
                    t = frame_idx / fps
                    page.evaluate(
                        f"(window.__hf && window.__hf.seek) ? window.__hf.seek({t:.4f}) : "
                        f"(typeof renderAt === 'function' ? renderAt({t:.4f}) : "
                        f"(typeof renderFrame === 'function' && renderFrame({t:.4f})))"
                    )
                    frame_bytes = page.screenshot(type="jpeg", quality=90)
                    proc.stdin.write(frame_bytes)
                    if frame_idx % log_every == 0 or frame_idx == total_frames - 1:
                        pct = int(((frame_idx + 1) / total_frames) * 100)
                        print(f"[RENDER] Progress: {pct}% ({frame_idx + 1}/{total_frames} frames)", flush=True)

                proc.stdin.close()
                ret = proc.wait()
            if ret != 0:
                err_tail = ffmpeg_log.read_text(encoding="utf-8", errors="ignore")[-500:]
                raise RuntimeError(f"FFmpeg render failed ({ret}): {err_tail}")
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    if not out_mp4.exists() or out_mp4.stat().st_size < 50000:
        raise RuntimeError(f"Rendered video missing or too small: {out_mp4}")
    print(f"[RENDER] SUCCESS! Final video: {out_mp4} ({out_mp4.stat().st_size:,} bytes)")


def main():
    ap = argparse.ArgumentParser(description="Render 16:9 template video from NotebookLM audio + Gemini images")
    ap.add_argument("--audio", required=True, help="Path to NotebookLM audio.mp3")
    ap.add_argument("--metadata", required=True, help="Path to metadata.json")
    ap.add_argument("--template", default=str(DEFAULT_TEMPLATE), help="Path to HTML video template")
    ap.add_argument("--work-dir", default="output/template_render", help="Working dir for HTML & images")
    ap.add_argument("--output", default="output/notebooklm/notebooklm_video.mp4", help="Output MP4 path")
    ap.add_argument("--storage-state", default="storage_state.json", help="Playwright storage_state.json for Gemini Web")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--max-scenes", type=int, default=60)
    args = ap.parse_args()

    audio_path = Path(args.audio).resolve()
    out_mp4 = Path(args.output).resolve()
    if out_mp4.exists() and out_mp4.stat().st_size > 50000:
        print(f"[RESUME] Rendered video already exists: {out_mp4}. Skipping template render.")
        return

    meta = json.loads(Path(args.metadata).read_text(encoding="utf-8"))
    topic = str(meta.get("title", "Deep Dive")).split("|")[0].strip()

    brand = "KISAN BADLEGA"
    cfg_path = ROOT / "config" / "settings.json"
    if cfg_path.exists():
        try:
            brand = json.loads(cfg_path.read_text(encoding="utf-8")).get("channel_name", brand)
        except Exception:
            pass

    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    local_audio = work_dir / "audio.mp3"
    if audio_path != local_audio:
        shutil.copy2(audio_path, local_audio)

    brand_logo = ROOT / "context" / "images" / "brand_logo.png"
    if brand_logo.exists():
        shutil.copy2(brand_logo, work_dir / "brand_logo.png")

    duration = get_audio_duration(local_audio)
    image_topic = meta.get("topic") or topic
    scenes = plan_scenes_from_audio(local_audio, duration, topic, brand, max_scenes=args.max_scenes)
    scenes = generate_scene_images(scenes, work_dir / "images", max_images=args.max_scenes, topic=image_topic)

    out_html = work_dir / "index.html"
    build_template_html(Path(args.template), out_html, scenes, duration, args.fps, meta.get("title", topic), brand)
    render_html_to_mp4(work_dir, local_audio, out_mp4, duration, fps=args.fps)


if __name__ == "__main__":
    main()
