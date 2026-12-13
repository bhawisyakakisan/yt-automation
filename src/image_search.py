"""Direct Google Image Search & Download for video scene visuals (no Gemini / no API key)."""
import io
import re
import time
import urllib.parse
from pathlib import Path
import requests
from PIL import Image, ImageDraw

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,hi;q=0.8",
}


BLOCKED_IMAGE_DOMAINS = (
    "ytimg.com", "youtube.com", "youtu.be",
    "shutterstock.com", "istockphoto.com", "alamy.com", "gettyimages.com",
    "dreamstime.com", "123rf.com", "depositphotos.com", "vecteezy.com",
    "freepik.com", "pinterest.com", "pinimg.com", "gstatic.com", "google.com",
    "googleusercontent.com/a/", "bing.com", "microsoft.com", "favicon", "logo",
)


def _is_clean_image_url(url: str) -> bool:
    u = url.lower()
    return not any(bad in u for bad in BLOCKED_IMAGE_DOMAINS)


def _extract_google_image_urls(query: str, limit: int = 25) -> list[str]:
    """Fetch candidate full-size image URLs from Google Images (excluding YouTube thumbnails & watermarked stock)."""
    clean_query = f"{query} real photo -youtube -thumbnail -watermark -shutterstock -istock -ai"
    encoded = urllib.parse.quote_plus(clean_query)
    google_url = f"https://www.google.com/search?q={encoded}&udm=2&hl=en"
    urls: list[str] = []

    # 1. Google Images via Playwright (extracts imgurl= links & large loaded images)
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            page = browser.new_page(user_agent=HEADERS["User-Agent"], viewport={"width": 1366, "height": 900})
            page.goto(google_url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2500)

            hrefs = page.evaluate(
                """() => Array.from(document.querySelectorAll('a[href*="imgurl="]')).map(a => a.href)"""
            )
            for h in hrefs:
                parsed = urllib.parse.parse_qs(urllib.parse.urlparse(h).query)
                for u in parsed.get("imgurl", []):
                    if u.startswith("http") and _is_clean_image_url(u) and u not in urls:
                        urls.append(u)
                    if len(urls) >= limit:
                        break
                if len(urls) >= limit:
                    break

            if len(urls) < limit:
                html = page.content()
                for u in re.findall(r'\["(https?://[^"\\]+\.(?:jpg|jpeg|png|webp)(?:\?[^"\\]*)?)",\s*\d+,\s*\d+\]', html, flags=re.I):
                    u = u.replace("\\u003d", "=").replace("\\u0026", "&")
                    if _is_clean_image_url(u) and u not in urls:
                        urls.append(u)
                    if len(urls) >= limit:
                        break
            browser.close()
    except Exception as exc:
        print(f"[IMAGE SEARCH] Google Playwright search error: {exc}")

    # 2. Bing Images HTTP fallback (direct high-res murl) if Google returned too few
    if len(urls) < limit:
        try:
            bing_url = f"https://www.bing.com/images/search?q={encoded}&qft=+filterui:imagesize-large&form=IRFLTR"
            res = requests.get(bing_url, headers=HEADERS, timeout=20)
            if res.status_code == 200:
                for u in re.findall(r'murl&quot;:&quot;(https?://[^&]+)&quot;', res.text):
                    if u not in urls and _is_clean_image_url(u):
                        urls.append(u)
                    if len(urls) >= limit:
                        break
        except Exception as exc:
            print(f"[IMAGE SEARCH] Bing fallback error: {exc}")

    return urls


def _download_valid_image(url: str, out_path: Path, min_width: int = 500, min_height: int = 300) -> bool:
    """Download URL, validate dimensions with PIL, and save as JPEG."""
    try:
        res = requests.get(url, headers=HEADERS, timeout=15, stream=True)
        if res.status_code != 200:
            return False
        data = res.content
        if len(data) < 8000:
            return False
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
            if w < min_width or h < min_height:
                return False
            rgb = im.convert("RGB")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            rgb.save(out_path, "JPEG", quality=92)
            return True
    except Exception:
        return False


def _save_gradient_fallback(out_path: Path):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (1280, 720), (14, 22, 32))
    draw = ImageDraw.Draw(img)
    for y in range(720):
        c = int(12 + (y / 720) * 20)
        draw.line([(0, y), (1280, y)], fill=(c, c + 8, c + 16))
    img.save(out_path, "JPEG", quality=90)


def download_topic_images(
    topic: str,
    prompts_and_paths: list[tuple[str, Path]],
) -> dict[Path, bool]:
    """Search Google Images for the topic & scene queries and download unique images."""
    results = {out: False for _, out in prompts_and_paths}
    if not prompts_and_paths:
        return results

    # Collect a pool of topic-relevant URLs from Google Images
    candidate_pool: list[str] = []
    seen_pool: set[str] = set()

    queries = [topic, f"{topic} field", f"{topic} crop", f"{topic} agriculture"]
    for q, _ in prompts_and_paths[:6]:
        clean_q = re.sub(r"Cinematic dark editorial.*$", "", q, flags=re.I).strip(" :.,")
        if clean_q and clean_q not in queries:
            queries.append(clean_q)

    for q in queries:
        found = _extract_google_image_urls(q, limit=25)
        for u in found:
            if u not in seen_pool:
                seen_pool.add(u)
                candidate_pool.append(u)
        if len(candidate_pool) >= len(prompts_and_paths) * 3:
            break
        time.sleep(0.5)

    print(f"[IMAGE SEARCH] Found {len(candidate_pool)} Google Image candidates for '{topic}'.")

    pool_idx = 0
    for idx, (_, out_path) in enumerate(prompts_and_paths, 1):
        if out_path.exists() and out_path.stat().st_size > 8000:
            results[out_path] = True
            continue

        downloaded = False
        while pool_idx < len(candidate_pool):
            url = candidate_pool[pool_idx]
            pool_idx += 1
            if _download_valid_image(url, out_path):
                print(f"[IMAGE SEARCH] Downloaded {idx}/{len(prompts_and_paths)} -> {out_path.name}")
                results[out_path] = True
                downloaded = True
                break

        if not downloaded:
            print(f"[IMAGE SEARCH] Using gradient fallback for {out_path.name}")
            _save_gradient_fallback(out_path)

    return results
