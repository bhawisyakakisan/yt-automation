"""High-CTR YouTube Thumbnail Generator for Kisan Badlega.
Creates world-class 1280x720 thumbnails for Indian Agriculture channels:
1. Dynamic background generation using Google Imagen 3 API (via GEMINI_API_KEY),
   with graceful fallbacks to Pollinations AI, NotebookLM video frame extraction, or cinematic gradients.
2. 3 High-CTR YouTube creator formats:
   - Format 1: 'scheme' (Government Schemes, Subsidies, PM Kisan, Kusum)
   - Format 2: 'profit' (Cash Crops, Polyhouse, Vermicompost, High Income)
   - Format 3: 'tech' (Smart Farming, Drones, Drip Irrigation, Modern Methods)
3. Pixel-perfect Canva-grade rendering using Headless Chrome / Chromium (HTML5 + CSS3 + Google Fonts),
   with pure PIL drawing fallback if Chrome is not installed.
"""
import argparse
import random
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

W, H = 1280, 720
ROOT = Path(__file__).resolve().parents[1]
FONTS_DIR = ROOT / "context" / "fonts" if (ROOT / "context" / "fonts").is_dir() else (ROOT / "assets" / "fonts")

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<style>
  @import url('https://fonts.googleapis.com/css2?family=Poppins:wght@600;700;800;900&display=swap');
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1280px; height: 720px; overflow: hidden;
    font-family: 'Poppins', sans-serif;
    position: relative; background: #000;
  }}
  .bg-image {{
    position: absolute; top: 0; right: 0; width: 100%; height: 100%;
    background-image: url('{bg_url}');
    background-size: cover;
    background-position: {bg_pos};
  }}
  .vignette-overlay {{
    position: absolute; inset: 0;
    background: linear-gradient(90deg, 
      rgba(5, 12, 10, 0.96) 0%, 
      rgba(5, 12, 10, 0.92) 44%, 
      rgba(5, 12, 10, 0.65) 62%, 
      rgba(5, 12, 10, 0.15) 85%,
      transparent 100%);
  }}
  .bottom-vignette {{
    position: absolute; bottom: 0; left: 0; right: 0; height: 140px;
    background: linear-gradient(0deg, rgba(5, 12, 10, 0.85) 0%, transparent 100%);
  }}
  .content {{
    position: relative; z-index: 10; height: 100%;
    padding: 44px 52px; display: flex; flex-direction: column; justify-content: space-between;
  }}
  .top-bar {{ display: flex; align-items: center; gap: 16px; }}
  .channel-pill {{
    background: rgba(15, 23, 42, 0.9); backdrop-filter: blur(12px);
    border: 2px solid #334155; color: #f8fafc; padding: 8px 22px;
    border-radius: 12px; font-size: 20px; font-family: 'Poppins', sans-serif;
    font-weight: 800; display: flex; align-items: center; gap: 8px;
    box-shadow: 0 4px 15px rgba(0,0,0,0.6);
  }}
  .alert-pill {{
    background: {alert_bg};
    border: 2px solid {alert_border}; color: #ffffff; padding: 8px 22px;
    border-radius: 12px; font-size: 22px; font-weight: 800;
    box-shadow: 0 4px 20px rgba(239, 68, 68, 0.6);
  }}
  .headline-group {{ max-width: 720px; margin-top: -15px; }}
  .title-line-1 {{
    font-size: 82px; font-weight: 900; color: #ffffff; line-height: 1.08;
    text-shadow: 0 4px 14px rgba(0,0,0,0.95), 0 8px 28px rgba(0,0,0,0.9);
    margin-bottom: 8px;
  }}
  .highlight-banner {{
    display: inline-block;
    background: linear-gradient(135deg, #fde047 0%, #eab308 100%);
    color: #0f172a; font-size: 80px; font-weight: 900; line-height: 1.1;
    padding: 8px 30px; border-radius: 20px; border: 4px solid #ffffff;
    box-shadow: 0 10px 30px rgba(0,0,0,0.8), 0 0 45px rgba(234, 179, 8, 0.45);
    transform: rotate(-1.5deg); margin: 10px 0 18px -6px;
  }}
  .benefit-pill {{
    display: inline-flex; align-items: center; gap: 12px;
    background: linear-gradient(135deg, #15803d 0%, #166534 100%);
    border: 2px solid #4ade80; color: #f0fdf4; font-size: 38px;
    font-weight: 800; padding: 10px 26px; border-radius: 14px;
    box-shadow: 0 6px 20px rgba(22, 101, 52, 0.6);
  }}
  .bottom-badge {{
    display: inline-flex; align-items: center; gap: 18px;
    background: rgba(15, 23, 42, 0.88); backdrop-filter: blur(12px);
    border: 2px solid #eab308; padding: 12px 26px; border-radius: 16px;
    box-shadow: 0 8px 30px rgba(0,0,0,0.7); max-width: 540px;
  }}
  .badge-stat {{
    font-size: 52px; font-weight: 900; color: #fde047; line-height: 1;
    text-shadow: 0 2px 10px rgba(0,0,0,0.8);
  }}
  .badge-text {{
    font-size: 26px; font-weight: 800; color: #ffffff; line-height: 1.2;
  }}
  .badge-tag {{
    font-size: 17px; font-weight: 700; color: #4ade80; display: block; margin-top: 2px;
  }}
  .outer-frame {{
    position: absolute; inset: 0; border: 4px solid rgba(255, 255, 255, 0.15);
    pointer-events: none; z-index: 50;
  }}
</style>
</head>
<body>
  <div class="bg-image"></div>
  <div class="vignette-overlay"></div>
  <div class="bottom-vignette"></div>
  <div class="outer-frame"></div>
  <div class="content">
    <div class="top-bar">
      <div class="channel-pill">{channel}</div>
      <div class="alert-pill">{top_badge}</div>
    </div>
    <div class="headline-group">
      <div class="title-line-1">{line1}</div>
      <div class="highlight-banner">{highlight}</div>
      <div>
        <div class="benefit-pill">{benefit}</div>
      </div>
    </div>
    <div class="bottom-badge">
      <div class="badge-stat">{stat_num}</div>
      <div class="badge-text">
        {stat_title}
        <span class="badge-tag">{stat_tag}</span>
      </div>
    </div>
  </div>
</body>
</html>"""


def populate_prompt_template(
    prompt_tpl: str,
    meta: dict,
    topic_str: str,
    default_line1: str,
    default_highlight: str,
    default_benefit: str,
    default_top: str,
    default_num: str,
    channel_name: str
) -> str:
    """Safely populate all template variables [TOPIC], [MAIN HEADLINE], {topic}, etc."""
    headline = meta.get("thumbnail_line1") or default_line1
    subheadline = meta.get("thumbnail_highlight") or default_highlight
    key_word = meta.get("thumbnail_highlight") or "THE MATRIX"
    hook_num = meta.get("thumbnail_stat_num") or default_num
    badge_label = meta.get("thumbnail_top_badge") or default_top
    support_text = meta.get("thumbnail_benefit") or default_benefit

    # Detect theme / philosophical subject from topic
    topic_lower = topic_str.lower()
    if any(k in topic_lower for k in ["simulation", "code", "glitch", "matrix"]):
        visual_subject = "human silhouette reaching towards a cosmic glitching reality matrix with emerald code raining down"
        existential_insight = "What if every physical sensation and law of physics is lines of code running on an alien ancestor simulation?"
    elif any(k in topic_lower for k in ["dark forest", "alien", "fermi", "space", "universe"]):
        visual_subject = "a lone human standing on a desolate asteroid looking into a terrifying silent cosmic void with colossal concealed celestial eyes"
        existential_insight = "Why cosmic silence is not emptiness, but extreme cosmic paranoia where any civilization that speaks is destroyed."
    elif any(k in topic_lower for k in ["48 laws", "power", "dark psychology", "machiavelli", "manipulation"]):
        visual_subject = "a shadowed silhouette playing an ancient golden chess board with fractured classical marble statues"
        existential_insight = "The ruthless psychological laws of human dominance that historians and kings kept secret."
    elif any(k in topic_lower for k in ["egg", "weir", "reincarnation", "soul", "god"]):
        visual_subject = "two glowing universal consciousness figures dissolving into one radiant infinite golden embryo in deep space"
        existential_insight = "What if every person you have ever loved, hurt, or passed by on the street was actually you at a different point in time?"
    elif any(k in topic_lower for k in ["kahneman", "thinking", "brain", "bias", "illusion"]):
        visual_subject = "a surreal anatomical human brain illuminated in neon cyan with glitching cognitive wiring and dual mirrors"
        existential_insight = "The primitive cognitive illusion in System 1 that makes humans believe they have free will over their daily choices."
    elif any(k in topic_lower for k in ["sapiens", "civilization", "harari", "myth"]):
        visual_subject = "a prehistoric campfire casting massive towering shadows of modern skyscrapers and financial markets"
        existential_insight = "How shared collective fictions and invented stories allowed an insignificant ape to conquer the planet."
    elif any(k in topic_lower for k in ["marcus", "aurelius", "stoic", "meditations"]):
        visual_subject = "a cracked Roman emperor marble bust glowing with inner golden resilience amidst falling ash and dark cosmic lightning"
        existential_insight = "The ancient philosophical operating system for total mental invincibility amidst chaotic empires."
    else:
        visual_subject = f"surreal thought-provoking visual metaphor deconstructing {topic_str} with cinematic ray-traced shadows and neon ambient illumination"
        existential_insight = f"The counterintuitive hidden truth behind {topic_str} that shatters ordinary conventional thinking."

    replacements = {
        # Master Prompt Input Fields
        "[YOUR TOPIC]": topic_str,
        "[TOPIC]": topic_str,
        "{topic}": topic_str,
        "[MAIN HEADLINE]": headline,
        "{main_headline}": headline,
        "{headline}": headline,
        "[OPTIONAL SUBHEADING]": subheadline,
        "[SUBHEADLINE]": subheadline,
        "{subheadline}": subheadline,
        "[CORE VISUAL SUBJECT / METAPHOR / BOOK ARTIFACT]": visual_subject,
        "[MAIN VISUAL SUBJECT]": visual_subject,
        "[MAIN SUBJECT]": visual_subject,
        "[MAIN VISUAL]": visual_subject,
        "[WHAT VIEWERS WILL QUESTION]": existential_insight,
        "[KEY WORD / STAT]": hook_num,
        "[KEY WORD]": key_word,
        "[KEY PHRASE]": key_word,
        "{highlight}": subheadline,
        "[NUMBER OR SHORT HOOK]": hook_num,
        "[TOPIC LABEL]": badge_label,
        "[SUPPORTING TEXT]": support_text,
        "{benefit}": support_text,
        "[SETTING]": "dark cinematic cosmic void with dramatic volumetric rim lighting and subtle mysterious atmospheric haze",
        "[SECONDARY VISUAL]": "illuminated ancient philosophical manuscript and quantum wave breakdown",
        "[VISUAL 1]": "shattering illusion of ordinary perception",
        "[VISUAL 2]": "quantum code and hidden psychological wiring",
        "[VISUAL 3]": "the mind-expanding revelation unlocked",
        "[IMPORTANT DETAIL]": "the glowing tear in reality exposing the hidden mechanism",
        "[BEFORE VISUAL]": "the comfortable blind illusion of ordinary life in dull monochromatic tones",
        "[AFTER VISUAL]": "the mind-shattering glowing revelation of reality unlocked in vivid amber and cosmic cyan",
        "[VS OR COMPARISON BADGE]": "VS",
        "{channel_name}": channel_name,
        "{style_notes}": meta.get("thumbnail_image_prompt") or "",
    }

    res = prompt_tpl
    for k, v in replacements.items():
        res = res.replace(k, str(v))
    return res

def resolve_prompt_template(template_name: str = None, fmt_type: str = None) -> tuple[str, str] | tuple[None, None]:
    """Resolve AI Prompt template.
    If template_name is not provided or 'auto', uses master_prompt.txt (if present)
    or randomly picks from template1.txt to template5.txt.
    """
    templates_dirs = [
        ROOT / "context" / "thumbnail_templates",
        ROOT / "Context" / "thumbnail_templates"
    ]

    # Check for master_prompt.txt
    master_file = None
    for tdir in templates_dirs:
        if tdir.is_dir():
            mf = tdir / "master_prompt.txt"
            if mf.is_file():
                master_file = mf
                break

    all_txt_templates = []
    for tdir in templates_dirs:
        if tdir.is_dir():
            for p in sorted(tdir.glob("template*.txt")):
                if p.is_file():
                    all_txt_templates.append(p)

    # 1. If explicit template requested (e.g. master, template1, template2, template5)
    if template_name and template_name.lower() not in ["random", "auto"]:
        req = str(template_name).strip().lower()
        if "master" in req and master_file:
            print(f"[THUMBNAIL] Using Master Prompt template: {master_file.name}")
            return master_file.read_text(encoding="utf-8").strip(), master_file.stem

        for p in all_txt_templates:
            if req == p.stem.lower() or req in p.stem.lower():
                try:
                    print(f"[THUMBNAIL] Using specified AI template: {p.name}")
                    return p.read_text(encoding="utf-8").strip(), p.stem
                except Exception:
                    pass

    # 2. If master_prompt.txt exists and template_name is 'master' or default:
    # Use Master Prompt as the primary generator
    if master_file and (template_name == "master" or not template_name):
        print(f"[THUMBNAIL] Using KISAN BADLEGA Master Prompt template: {master_file.name}")
        return master_file.read_text(encoding="utf-8").strip(), master_file.stem

    # 3. Fallback: Pick a RANDOM template from available templates (template1.txt to template5.txt)
    if all_txt_templates:
        chosen = random.choice(all_txt_templates)
        print(f"[THUMBNAIL] Randomly selected High-CTR template: {chosen.name}")
        return chosen.read_text(encoding="utf-8").strip(), chosen.stem

    return None, None


def resolve_template_html(template_name: str = None, fmt_type: str = "scheme") -> str:
    """Resolve and load HTML template, prioritizing context/thumbnail_templates/."""
    templates_dirs = [
        ROOT / "context" / "thumbnail_templates",
        ROOT / "Context" / "thumbnail_templates",
        ROOT / "context" / "thumbnailTemplate",
        ROOT / "Context" / "thumbnailTemplate"
    ]

    # 1. If explicit template requested (e.g. template1, template2, template4_split)
    if template_name:
        req = str(template_name).strip().lower()
        for tdir in templates_dirs:
            if tdir.is_dir():
                for p in tdir.glob("*.html"):
                    if req == p.stem.lower() or req in p.stem.lower():
                        try:
                            print(f"[THUMBNAIL] Using custom template from {p.name}")
                            return p.read_text(encoding="utf-8")
                        except Exception:
                            pass

    # 2. Match based on format type
    target_map = {
        "scheme": ["template1_scheme.html", "template1.html", "scheme.html"],
        "profit": ["template2_profit.html", "template2.html", "profit.html"],
        "tech": ["template3_tech.html", "template3.html", "tech.html"],
        "split": ["template4_split.html", "template4.html", "split.html"],
        "bold": ["template5_bold.html", "template5.html", "bold.html"],
    }
    candidates = target_map.get(fmt_type, ["template1_scheme.html"])
    for tdir in templates_dirs:
        if tdir.is_dir():
            for c in candidates:
                p = tdir / c
                if p.is_file():
                    try:
                        return p.read_text(encoding="utf-8")
                    except Exception:
                        pass
            # Fallback to any html matching format keyword
            for p in tdir.glob("*.html"):
                if fmt_type in p.stem.lower():
                    try:
                        return p.read_text(encoding="utf-8")
                    except Exception:
                        pass

    # 3. Default built-in template
    return HTML_TEMPLATE


def find_custom_background() -> Path | None:
    """Look for any user-provided background in context/images/thumbnails/."""
    for candidate_dir in [
        ROOT / "context" / "images" / "thumbnails",
        ROOT / "Context" / "images" / "thumbnails",
        ROOT / "context" / "images" / "Thumbnails",
        ROOT / "Context" / "images" / "Thumbnails"
    ]:
        if candidate_dir.is_dir():
            for p in candidate_dir.glob("*"):
                if p.is_file() and p.suffix.lower() in [".jpg", ".jpeg", ".png", ".webp"] and not p.name.startswith("README"):
                    return p
    return None


def populate_template(template_str: str, data: dict) -> str:
    """Safely populate placeholders {key} or {{key}} without interfering with CSS { ... } blocks."""
    res = template_str
    for k, v in data.items():
        res = res.replace(f"{{{{{k}}}}}", str(v))
        res = res.replace(f"{{{k}}}", str(v))
    return res


def find_chrome_executable() -> str:
    """Find Google Chrome, Chromium, or Microsoft Edge on host or CI."""
    # 1. System PATH
    for name in ["google-chrome", "chrome", "chromium", "chromium-browser", "msedge"]:
        path = shutil.which(name)
        if path:
            return path
    # 2. Windows known locations
    for win_path in [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"
    ]:
        if os.path.isfile(win_path):
            return win_path
    # 3. Linux known locations
    for linux_path in [
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser"
    ]:
        if os.path.isfile(linux_path):
            return linux_path
    return None


def generate_imagen3_background(prompt: str, api_key: str, out_path: Path) -> bool:
    """Generate 16:9 photorealistic visual using Google Imagen 3 API via GEMINI_API_KEY."""
    if not api_key:
        return False
    try:
        import requests
        url = f"https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict?key={api_key}"
        payload = {
            "instances": [{"prompt": prompt}],
            "parameters": {
                "sampleCount": 1,
                "aspectRatio": "16:9",
                "outputMimeType": "image/jpeg"
            }
        }
        res = requests.post(url, json=payload, timeout=60)
        if res.status_code == 200:
            data = res.json()
            predictions = data.get("predictions", [])
            if predictions and "bytesBase64Encoded" in predictions[0]:
                b64 = predictions[0]["bytesBase64Encoded"]
                out_path.write_bytes(base64.b64decode(b64))
                print(f"[IMAGEN 3] Successfully generated photorealistic AI background: {out_path}")
                return True
        print(f"[IMAGEN 3] Status {res.status_code}: {res.text[:120]}")
        # Fallback to Gemini native image generation model
        for g_model in ("gemini-2.0-flash-exp-image-generation", "gemini-2.5-flash-image"):
            g_url = f"https://generativelanguage.googleapis.com/v1beta/models/{g_model}:generateContent?key={api_key}"
            g_payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
            }
            g_res = requests.post(g_url, json=g_payload, timeout=60)
            if g_res.status_code == 200:
                parts = (
                    g_res.json()
                    .get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [])
                )
                for part in parts:
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        out_path.write_bytes(base64.b64decode(inline["data"]))
                        print(f"[GEMINI IMAGE] Successfully generated AI background ({g_model}): {out_path}")
                        return True
            print(f"[GEMINI IMAGE] {g_model} Status {g_res.status_code}: {g_res.text[:120]}")
    except Exception as exc:
        print(f"[IMAGEN 3] Warning: Imagen 3 request failed: {exc}")
    return False


def generate_pollinations_background(prompt: str, out_path: Path) -> bool:
    """Free Pollinations Flux AI thumbnail generator."""
    try:
        import requests
        if "MASTER PROMPT" in prompt or len(prompt) > 300:
            topic_match = re.search(r"(?:Topic|VIDEO TOPIC)\s*:\s*(.+)", prompt, flags=re.I)
            topic_hint = topic_match.group(1).strip()[:80] if topic_match else "modern Indian agriculture"
            try:
                from src.image_search import _translate_topic_to_english
                topic_hint = _translate_topic_to_english(topic_hint)
            except Exception:
                pass
            clean_prompt = (
                f"Photorealistic YouTube thumbnail background, Indian farmer in lush green farm, "
                f"{topic_hint}, golden hour sunlight, dramatic cinematic lighting, vibrant colors, "
                "8k DSLR photography, ultra detailed, no text, no words, no watermark"
            )
        else:
            clean_prompt = prompt.replace("\n", " ").strip()[:500]
        encoded = urllib.parse.quote(clean_prompt)
        url = f"https://image.pollinations.ai/prompt/{encoded}?width=1280&height=720&model=flux&nologo=true"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        res = requests.get(url, headers=headers, timeout=50)
        if res.status_code == 200 and len(res.content) > 10000:
            out_path.write_bytes(res.content)
            print(f"[POLLINATIONS] Successfully generated AI thumbnail: {out_path} ({len(res.content):,} bytes)")
            return True
        print(f"[POLLINATIONS] Status {res.status_code}: {res.text[:100]}")
    except Exception as exc:
        print(f"[POLLINATIONS] Warning: Pollinations fetch failed: {exc}")
    return False


def extract_video_frame(video_path: Path, output_frame: Path, timestamp: str = "00:00:08") -> bool:
    """Fallback 2: Extract a high quality scenic frame from video using ffmpeg."""
    if not video_path or not Path(video_path).exists():
        return False
    cmd = [
        "ffmpeg", "-y",
        "-ss", timestamp,
        "-i", str(video_path),
        "-vframes", "1",
        "-q:v", "2",
        str(output_frame)
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        return res.returncode == 0 and output_frame.exists() and output_frame.stat().st_size > 1000
    except Exception:
        return False


def create_gradient_backdrop(out_path: Path):
    """Fallback 3: Rich cinematic multi-stop emerald & navy gradient."""
    base = Image.new("RGB", (W, H), (10, 25, 18))
    draw = ImageDraw.Draw(base)
    for y in range(H):
        for x in range(0, W, 4):
            t = (x / W) * 0.6 + (y / H) * 0.4
            r = int(6 + 18 * t)
            g = int(28 + 48 * (1 - t * 0.5))
            b = int(22 + 45 * t)
            draw.rectangle([x, y, x + 4, y + 1], fill=(r, g, b))
    base.save(str(out_path), quality=95)


def render_with_chrome(html_file: Path, out_path: Path) -> bool:
    """Render HTML template to 1280x720 JPEG using Chrome or Edge headless."""
    chrome_path = find_chrome_executable()
    if not chrome_path:
        return False

    cmd = [
        chrome_path,
        "--headless=new",
        f"--screenshot={out_path}",
        "--window-size=1280,720",
        "--hide-scrollbars",
        "--virtual-time-budget=3000",
        "--disable-gpu",
        "--no-sandbox",
        html_file.as_uri()
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        return out_path.exists() and out_path.stat().st_size > 5000
    except Exception as exc:
        print(f"[CHROME] Headless render error: {exc}")
        return False


DRIVE_THUMBNAILS_FOLDER_ID = "1PgVYksakTyDdgh2H4pE1aNJhR4l5yn9v"


def _normalize_name(text: str) -> str:
    return re.sub(r"[\s_\-]+", " ", Path(text).stem).strip().lower()


def fetch_thumbnail_from_drive(topic: str, out_path: Path, folder_id: str = DRIVE_THUMBNAILS_FOLDER_ID) -> bool:
    """Download a topic-matched thumbnail from the shared Google Drive folder; return False if not found."""
    try:
        import gdown
        tmp_dir = Path("output/_drive_thumbs")
        tmp_dir.mkdir(parents=True, exist_ok=True)
        print(f"[THUMBNAIL] Checking Google Drive folder ({folder_id}) for topic: {topic}")
        gdown.download_folder(id=folder_id, output=str(tmp_dir), quiet=True)

        clean_topic = topic.split("|")[0].strip()
        target_norm = _normalize_name(clean_topic)
        image_exts = {".jpg", ".jpeg", ".png", ".webp"}
        candidates = [p for p in tmp_dir.rglob("*") if p.is_file() and p.suffix.lower() in image_exts]
        if not candidates:
            print("[THUMBNAIL] No image files found in Google Drive folder; skipping thumbnail.")
            return False

        best = None
        for p in candidates:
            norm = re.sub(r"^\d+\s+", "", _normalize_name(p.name))
            if norm == target_norm:
                best = p
                break
        if best is None:
            for p in candidates:
                norm = re.sub(r"^\d+\s+", "", _normalize_name(p.name))
                if target_norm in norm or norm in target_norm:
                    best = p
                    break

        if best is None:
            print(f"[THUMBNAIL] No matching thumbnail found for '{topic}' in Google Drive; skipping.")
            return False

        out_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            from src.image_cleanup import CleanupConfig, cleanup_image
            cfg = CleanupConfig.from_settings()
            res = cleanup_image(best, out_path, config=cfg)
            print(f"[THUMBNAIL] Image cleanup ({res.status}): {res.message}")
        except Exception as wm_exc:
            Image.open(best).convert("RGB").save(out_path, format="JPEG", quality=95)
            print(f"[THUMBNAIL] Watermark removal skipped ({wm_exc}); saved original.")
        print(f"[THUMBNAIL] Downloaded matching Drive thumbnail: {best.name} -> {out_path}")
        return True
    except Exception as exc:
        print(f"[THUMBNAIL] Google Drive thumbnail fetch failed ({exc}); skipping thumbnail.")
        return False


def make_thumbnail(
    metadata_path: str = None,
    output: str = "output/thumbnail.jpg",
    video_path: str = None,
    custom_bg: str = None,
    text: str = None,
    channel_name: str = "Kisan bdlega",
    template: str = None,
    mode: str = "ai"
) -> str | None:
    """Main entrypoint: fetches topic-matched thumbnail from Google Drive; skips (returns None) if not found."""
    out_path = Path(output).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    meta = {}
    if metadata_path and Path(metadata_path).exists():
        meta = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
    topic = meta.get("topic") or meta.get("title") or text or ""
    if not topic:
        print("[THUMBNAIL] No topic provided; skipping thumbnail.")
        return None

    if fetch_thumbnail_from_drive(topic, out_path):
        return str(out_path)
    return None

    # Legacy AI generation below (disabled)
    temp_dir = out_path.parent / "_thumb_temp"
    temp_dir.mkdir(parents=True, exist_ok=True)

    # 1. Parse Metadata or set defaults
    meta = {}
    if metadata_path and Path(metadata_path).is_file():
        try:
            meta = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[WARN] Failed to load metadata: {e}")

    # Determine Format: 'scheme', 'profit', or 'tech'
    fmt_type = meta.get("thumbnail_format", "")
    if not fmt_type:
        topic_lower = (meta.get("topic") or meta.get("title") or text or "").lower()
        if any(k in topic_lower for k in ["सब्सिडी", "योजना", "निधि", "kusum", "pm kisan", "scheme"]):
            fmt_type = "scheme"
        elif any(k in topic_lower for k in ["कमाई", "मुनाफा", "लाख", "करोड़", "business", "profit", "पॉलीहाउस"]):
            fmt_type = "profit"
        else:
            fmt_type = "tech"

    # Default values per format
    if fmt_type == "scheme":
        alert_bg = "linear-gradient(135deg, #ef4444 0%, #dc2626 100%)"
        alert_border = "#fca5a5"
        default_top = "🚨 सरकारी योजना 2026"
        default_line1 = meta.get("thumbnail_line1") or "सरकारी योजना से"
        default_highlight = meta.get("thumbnail_highlight") or "80% सब्सिडी तुरंत!"
        default_benefit = meta.get("thumbnail_benefit") or "⚡ बिजली बिल ₹0 • पानी भरपूर सप्लाई"
        default_num = meta.get("thumbnail_stat_num") or "80%"
        default_title = meta.get("thumbnail_stat_title") or "सरकारी सब्सिडी"
        default_tag = meta.get("thumbnail_stat_tag") or "✔ ऑनलाइन आवेदन शुरू"
        default_prompt = (
            "Cinematic YouTube thumbnail of an Indian farmer smiling with thumbs up standing next to "
            "modern solar panels powering an irrigation pump gushing clean water into a lush green field, "
            "sunny blue sky, photorealistic, 4K commercial photography quality, vivid saturated colors."
        )
    elif fmt_type == "profit":
        alert_bg = "linear-gradient(135deg, #f59e0b 0%, #d97706 100%)"
        alert_border = "#fde68a"
        default_top = "💰 बंपर कमाई 2026"
        default_line1 = meta.get("thumbnail_line1") or "आधुनिक खेती से"
        default_highlight = meta.get("thumbnail_highlight") or "₹5 लाख महीना कमाई!"
        default_benefit = meta.get("thumbnail_benefit") or "🚀 कम जमीन में 4x ज्यादा मुनाफा"
        default_num = meta.get("thumbnail_stat_num") or "₹5L"
        default_title = meta.get("thumbnail_stat_title") or "प्रति महीना कमाई"
        default_tag = meta.get("thumbnail_stat_tag") or "✔ 100% सफल मॉडल"
        default_prompt = (
            "Cinematic YouTube thumbnail inside a modern high-tech commercial polyhouse greenhouse in India, "
            "lush rows of ripe red tomatoes, proud Indian farmer holding fresh harvest basket, "
            "diffused greenhouse sunlight, photorealistic, 4K commercial agricultural photography, vivid rich colors."
        )
    else:  # tech
        alert_bg = "linear-gradient(135deg, #ef4444 0%, #dc2626 100%)"
        alert_border = "#fca5a5"
        default_top = "🔥 2026 की नई तकनीक"
        default_line1 = meta.get("thumbnail_line1") or "स्मार्ट खेती तकनीक से"
        default_highlight = meta.get("thumbnail_highlight") or "कम पानी, बंपर पैदावार!"
        default_benefit = meta.get("thumbnail_benefit") or "💧 80% पानी की बचत + ड्रोन छिड़काव"
        default_num = meta.get("thumbnail_stat_num") or "3X"
        default_title = meta.get("thumbnail_stat_title") or "बंपर पैदावार"
        default_tag = meta.get("thumbnail_stat_tag") or "✔ 100% सटीक जानकारी"
        default_prompt = (
            "Cinematic YouTube thumbnail of an Indian smart farmer holding an illuminated telemetry tablet "
            "in a lush green crop field with drip irrigation pipes and an agricultural drone hovering in golden hour sky, "
            "4K commercial photography quality, vivid saturated colors."
        )

    # Use explicit text if passed via CLI
    if text:
        default_highlight = text

    # 2. Prepare Background Image
    bg_img_path = temp_dir / "bg_visual.jpg"
    bg_ready = False

    # A. Custom image passed or found in context/images/thumbnails
    if custom_bg and Path(custom_bg).is_file():
        shutil.copy(custom_bg, bg_img_path)
        bg_ready = True
    elif not custom_bg:
        auto_bg = find_custom_background()
        if auto_bg:
            print(f"[THUMBNAIL] Using custom background from {auto_bg}")
            shutil.copy(auto_bg, bg_img_path)
            bg_ready = True

    # Resolve AI Prompt Template from context/thumbnail_templates/
    prompt_tpl, chosen_template_name = resolve_prompt_template(template_name=template, fmt_type=fmt_type)
    topic_str = meta.get("topic") or meta.get("title") or text or "Indian Agriculture"
    if prompt_tpl:
        img_prompt = populate_prompt_template(
            prompt_tpl=prompt_tpl,
            meta=meta,
            topic_str=topic_str,
            default_line1=default_line1,
            default_highlight=default_highlight,
            default_benefit=default_benefit,
            default_top=default_top,
            default_num=default_num,
            channel_name=channel_name
        )
        print(f"[THUMBNAIL] Populated AI Template ({chosen_template_name}): {img_prompt[:140]}...")
    else:
        img_prompt = meta.get("thumbnail_image_prompt") or default_prompt

    # B. Gemini Web (named chat + watermark removal, no fallback; skip thumbnail if unavailable)
    if not bg_ready:
        storage_state = Path("storage_state.json")
        if not storage_state.exists():
            print("[THUMBNAIL] storage_state.json not found; falling back to GEMINI_API_KEY...")
        if storage_state.exists():
            try:
                from src.gemini_web import generate_gemini_web_images
                print("[THUMBNAIL] Generating background via Gemini Web chat 'Long Video  Thumnails - YT Automation Piplie'...")
                res = generate_gemini_web_images(
                    [(img_prompt, bg_img_path)],
                    storage_state=storage_state,
                    chat_name="Long Video  Thumnails - YT Automation Piplie",
                    remove_watermark=True,
                )
                bg_ready = bool(res.get(bg_img_path))
                if bg_ready:
                    from src.gemini_web import fetch_gemini_web_metadata
                    meta_path = Path("output/metadata.json")
                    if meta_path.exists():
                        web_meta = fetch_gemini_web_metadata(topic, storage_state)
                        if web_meta:
                            existing = json.loads(meta_path.read_text(encoding="utf-8"))
                            for k in ("title", "description", "tags"):
                                if web_meta.get(k):
                                    existing[k] = web_meta[k]
                            meta_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
                            print("[THUMBNAIL] Updated output/metadata.json with Gemini Web title, description & tags.")
            except Exception as exc:
                print(f"[THUMBNAIL] Gemini Web generation failed ({exc}); falling back to GEMINI_API_KEY...")
            if not bg_ready:
                print("[THUMBNAIL] Gemini Web did not return an image; falling back to GEMINI_API_KEY...")

    # C. Imagen 3 / Gemini Image via GEMINI_API_KEY
    gemini_key = os.getenv("GEMINI_API_KEY", "")
    if not bg_ready and gemini_key:
        print("[THUMBNAIL] Attempting Google Imagen 3 / Gemini Image generation...")
        bg_ready = generate_imagen3_background(img_prompt, gemini_key, bg_img_path)

    # E. Hugging Face Inference API (FLUX.1-schnell) via HF_TOKEN
    hf_token = os.getenv("HF_TOKEN", "").strip()
    if not bg_ready and hf_token:
        try:
            import requests
            topic_match = re.search(r"(?:Topic|VIDEO TOPIC)\s*:\s*(.+)", img_prompt, flags=re.I)
            topic_hint = topic_match.group(1).strip()[:80] if topic_match else "modern Indian agriculture"
            try:
                from src.image_search import _translate_topic_to_english
                topic_hint = _translate_topic_to_english(topic_hint)
            except Exception:
                pass
            hf_prompt = (
                f"Photorealistic YouTube thumbnail background, Indian farmer in lush green farm, "
                f"{topic_hint}, golden hour sunlight, dramatic cinematic lighting, vibrant colors, "
                "8k DSLR photography, ultra detailed, no text, no watermark"
            )
            print("[THUMBNAIL] Attempting Hugging Face Inference Providers generation...")
            from huggingface_hub import InferenceClient
            hf_client = InferenceClient(token=hf_token)
            for hf_model in (
                "black-forest-labs/FLUX.1-schnell",
                "black-forest-labs/FLUX.1-Krea-dev",
                "stabilityai/stable-diffusion-xl-base-1.0",
            ):
                try:
                    pil_img = hf_client.text_to_image(hf_prompt, model=hf_model)
                    pil_img.save(bg_img_path, format="JPEG", quality=92)
                    if bg_img_path.exists() and bg_img_path.stat().st_size > 10000:
                        bg_ready = True
                        print(f"[HF] Successfully generated AI thumbnail ({hf_model}): {bg_img_path} ({bg_img_path.stat().st_size:,} bytes)")
                        break
                except Exception as hf_exc:
                    print(f"[HF] {hf_model} failed: {str(hf_exc)[:150]}")
        except Exception as exc:
            print(f"[HF FLUX] Warning: Hugging Face request failed: {exc}")

    # D. Video frame extraction fallback
    if not bg_ready and video_path and Path(video_path).is_file():
        print("[THUMBNAIL] Falling back to video frame extraction...")
        bg_ready = extract_video_frame(Path(video_path), bg_img_path)

    # E. Gradient fallback
    if not bg_ready:
        print("[THUMBNAIL] Falling back to cinematic gradient...")
        create_gradient_backdrop(bg_img_path)
        bg_ready = True

    # If AI Mode is selected (Default), save AI-designed visual directly as thumbnail!
    if mode.lower() == "ai":
        shutil.copy(bg_img_path, out_path)
        print(f"[THUMBNAIL] Successfully created AI-Designed YouTube Thumbnail: {out_path} ({out_path.stat().st_size:,} bytes)")
        return str(out_path)

    # 3. Render via Chrome Headless (HTML Template Mode)
    fmt_data = {
        "bg_url": bg_img_path.name,
        "bg_pos": "right 30%",
        "channel": f"🌾 {channel_name.upper()}",
        "alert_bg": alert_bg,
        "alert_border": alert_border,
        "top_badge": meta.get("thumbnail_top_badge") or default_top,
        "line1": meta.get("thumbnail_line1") or default_line1,
        "highlight": meta.get("thumbnail_highlight") or default_highlight,
        "benefit": meta.get("thumbnail_benefit") or default_benefit,
        "stat_num": meta.get("thumbnail_stat_num") or default_num,
        "stat_title": meta.get("thumbnail_stat_title") or default_title,
        "stat_tag": meta.get("thumbnail_stat_tag") or default_tag,
    }

    html_tpl = resolve_template_html(template_name=template, fmt_type=fmt_type)
    html_file = temp_dir / "thumbnail.html"
    html_file.write_text(populate_template(html_tpl, fmt_data), encoding="utf-8")

    rendered = render_with_chrome(html_file, out_path)
    if rendered:
        print(f"[THUMBNAIL] Successfully rendered Pro High-CTR Thumbnail: {out_path}")
        return str(out_path)

    # Fallback to pure Pillow rendering if Chrome unavailable
    print("[THUMBNAIL] Chrome not found; using Pillow rendering fallback...")
    _render_pillow_fallback(bg_img_path, out_path, fmt_data)
    return str(out_path)


def _render_pillow_fallback(bg_path: Path, out_path: Path, data: dict):
    """Pillow fallback rendering in case Chrome is not found on environment."""
    img = Image.open(bg_path).convert("RGB").resize((W, H))
    draw = ImageDraw.Draw(img)

    # Dark gradient overlay
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)
    for x in range(W):
        t = x / W
        alpha = int(245 * max(0, 1 - t * 1.3))
        ov_draw.line([(x, 0), (x, H)], fill=(5, 12, 10, alpha))
    img.paste(Image.alpha_composite(Image.new("RGBA", (W, H), (0, 0, 0, 0)), overlay).convert("RGB"), (0, 0), overlay)

    draw = ImageDraw.Draw(img)
    font_large = ImageFont.load_default()
    for f_name in ["Poppins-Bold.ttf", "Poppins.ttf", "Baloo2-Bold.ttf", "Mukta-Bold.ttf", "NotoSansDevanagari-Bold.ttf"]:
        fp = FONTS_DIR / f_name
        if fp.is_file():
            try:
                font_large = ImageFont.truetype(str(fp), 56)
                break
            except Exception:
                pass
    # Draw simple fallback text
    draw.text((60, 60), data["top_badge"], fill=(239, 68, 68), font=font_large)
    draw.text((60, 140), data["line1"], fill=(255, 255, 255), font=font_large)
    draw.text((60, 240), data["highlight"], fill=(250, 204, 21), font=font_large)
    draw.text((60, 340), data["benefit"], fill=(74, 222, 128), font=font_large)
    img.save(str(out_path), quality=95)


def main():
    ap = argparse.ArgumentParser(description="Generate high-CTR YouTube thumbnail")
    ap.add_argument("--metadata", help="Path to metadata.json containing title and prompt")
    ap.add_argument("--text", default="", help="Main catchy thumbnail text")
    ap.add_argument("--output", default="output/thumbnail.jpg", help="Output thumbnail path")
    ap.add_argument("--background", help="Custom background image path")
    ap.add_argument("--video", help="Video path to extract high quality frame")
    ap.add_argument("--font", default="", help="Specific font path (kept for compatibility)")
    ap.add_argument("--font-style", default="baloo", help="Font style (kept for compatibility)")
    ap.add_argument("--channel", default="Kisan bdlega", help="Channel name")
    ap.add_argument("--template", help="Specific template name (e.g. template1, template2, template4_split)")
    ap.add_argument("--mode", default="ai", choices=["ai", "html"], help="Generation mode: 'ai' (pure AI prompt-designed) or 'html' (HTML template)")
    args = ap.parse_args()

    out = make_thumbnail(
        metadata_path=args.metadata,
        output=args.output,
        video_path=args.video,
        custom_bg=args.background,
        text=args.text,
        channel_name=args.channel,
        template=args.template,
        mode=args.mode
    )
    print(f"Generated High-CTR YouTube thumbnail: {out}")


if __name__ == "__main__":
    main()
