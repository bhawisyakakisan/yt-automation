"""Direct Google Image Search & Download for video scene visuals (no Gemini / no API key)."""
import base64
import io
import json
import os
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
    "krishijagran.com", "kisanofindia.com", "news18.com", "aajtak.in",
    "abplive.com", "jagran.com", "bhaskar.com", "patrika.com",
    "zeenews.india.com", "fbcdn.net", "instagram.com",
)


def _is_clean_image_url(url: str) -> bool:
    u = url.lower()
    return not any(bad in u for bad in BLOCKED_IMAGE_DOMAINS)


def _extract_google_image_urls(query: str, limit: int = 45) -> list[str]:
    """Fetch candidate full-size image URLs from Google Images (excluding YouTube thumbnails & watermarked stock)."""
    clean_query = (
        f"{query} agriculture India photo "
        "-site:youtube.com -site:facebook.com -site:instagram.com -site:pinterest.com "
        "-site:shutterstock.com -site:istockphoto.com -site:alamy.com "
        "-site:dreamstime.com -site:gettyimages.com "
        "-text -poster -thumbnail -infographic"
    )
    encoded = urllib.parse.quote_plus(clean_query)
    google_url = f"https://www.google.com/search?q={encoded}&udm=2&hl=en&safe=active"
    urls: list[str] = []

    # -1. Pixabay Official API (100% free, no CAPTCHA, high-res real photos)
    pixabay_key = os.getenv("PIXABAY_API_KEY", "").strip()
    if pixabay_key:
        try:
            pb_res = requests.get(
                "https://pixabay.com/api/",
                params={
                    "key": pixabay_key,
                    "q": query,
                    "image_type": "photo",
                    "orientation": "horizontal",
                    "per_page": min(limit, 50),
                    "safesearch": "true",
                },
                timeout=15,
            )
            if pb_res.status_code == 200:
                for hit in pb_res.json().get("hits", []):
                    u = hit.get("largeImageURL") or hit.get("webformatURL") or ""
                    if u.startswith("http") and u not in urls:
                        urls.append(u)
                if urls:
                    return urls[:limit]
            else:
                print(f"[IMAGE SEARCH] Pixabay status {pb_res.status_code}: {pb_res.text[:120]}")
        except Exception as exc:
            print(f"[IMAGE SEARCH] Pixabay error: {exc}")

    # 0. Official Google Custom Search JSON API (no CAPTCHA/bot block)
    cse_key = os.getenv("GOOGLE_CSE_API_KEY", "").strip()
    cse_cx = os.getenv("GOOGLE_CSE_CX", "").strip()
    if cse_key and cse_cx:
        try:
            for start_idx in (1, 11):
                if len(urls) >= limit:
                    break
                cse_res = requests.get(
                    "https://www.googleapis.com/customsearch/v1",
                    params={
                        "key": cse_key,
                        "cx": cse_cx,
                        "q": f"{query} agriculture India photo",
                        "searchType": "image",
                        "num": 10,
                        "start": start_idx,
                        "safe": "active",
                    },
                    timeout=15,
                )
                if cse_res.status_code == 200:
                    for item in cse_res.json().get("items", []):
                        u = item.get("link", "")
                        if u.startswith("http") and _is_clean_image_url(u) and u not in urls:
                            urls.append(u)
                else:
                    print(f"[IMAGE SEARCH] Google CSE status {cse_res.status_code}: {cse_res.text[:120]}")
                    break
            if urls:
                return urls[:limit]
        except Exception as exc:
            print(f"[IMAGE SEARCH] Google CSE error: {exc}")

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

    return urls


def _image_has_no_text(jpeg_bytes: bytes) -> bool:
    """Use Gemini Vision to reject images with overlaid text, watermarks, or thumbnail graphics."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return True
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    try:
        res = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
            json={
                "contents": [{
                    "parts": [
                        {"text": "Does this image contain any overlaid text, title, watermark, or YouTube thumbnail style graphics? Answer ONLY YES or NO."},
                        {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg_bytes).decode("ascii")}},
                    ]
                }]
            },
            timeout=15,
        )
        if res.status_code == 200:
            ans = (
                res.json()
                .get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
                .strip()
                .upper()
            )
            if ans.startswith("YES"):
                return False
    except Exception:
        pass
    return True


def _download_valid_image(url: str, out_path: Path, min_width: int = 500, min_height: int = 300) -> bool:
    """Download URL, validate dimensions & no-text with PIL + Gemini Vision, and save as JPEG."""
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
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=92)
            jpeg_bytes = buf.getvalue()
            if not _image_has_no_text(jpeg_bytes):
                print(f"[IMAGE SEARCH] Rejected image with text/thumbnail overlay: {url[:80]}")
                return False
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(jpeg_bytes)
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


def _extract_unsplash_urls(query: str, limit: int = 20) -> list[str]:
    """Fetch clean, text-free, watermark-free photography from Unsplash."""
    urls: list[str] = []

    # -1. Pixabay Official API (100% free, no CAPTCHA, high-res real photos)
    pixabay_key = os.getenv("PIXABAY_API_KEY", "").strip()
    if pixabay_key:
        try:
            pb_res = requests.get(
                "https://pixabay.com/api/",
                params={
                    "key": pixabay_key,
                    "q": query,
                    "image_type": "photo",
                    "orientation": "horizontal",
                    "per_page": min(limit, 50),
                    "safesearch": "true",
                },
                timeout=15,
            )
            if pb_res.status_code == 200:
                for hit in pb_res.json().get("hits", []):
                    u = hit.get("largeImageURL") or hit.get("webformatURL") or ""
                    if u.startswith("http") and u not in urls:
                        urls.append(u)
                if urls:
                    return urls[:limit]
            else:
                print(f"[IMAGE SEARCH] Pixabay status {pb_res.status_code}: {pb_res.text[:120]}")
        except Exception as exc:
            print(f"[IMAGE SEARCH] Pixabay error: {exc}")

    # 0. Official Google Custom Search JSON API (no CAPTCHA/bot block)
    cse_key = os.getenv("GOOGLE_CSE_API_KEY", "").strip()
    cse_cx = os.getenv("GOOGLE_CSE_CX", "").strip()
    if cse_key and cse_cx:
        try:
            for start_idx in (1, 11):
                if len(urls) >= limit:
                    break
                cse_res = requests.get(
                    "https://www.googleapis.com/customsearch/v1",
                    params={
                        "key": cse_key,
                        "cx": cse_cx,
                        "q": f"{query} agriculture India photo",
                        "searchType": "image",
                        "num": 10,
                        "start": start_idx,
                        "safe": "active",
                    },
                    timeout=15,
                )
                if cse_res.status_code == 200:
                    for item in cse_res.json().get("items", []):
                        u = item.get("link", "")
                        if u.startswith("http") and _is_clean_image_url(u) and u not in urls:
                            urls.append(u)
                else:
                    print(f"[IMAGE SEARCH] Google CSE status {cse_res.status_code}: {cse_res.text[:120]}")
                    break
            if urls:
                return urls[:limit]
        except Exception as exc:
            print(f"[IMAGE SEARCH] Google CSE error: {exc}")
    try:
        res = requests.get(
            "https://unsplash.com/napi/search/photos",
            params={"query": query, "per_page": min(limit, 30), "orientation": "landscape"},
            headers=HEADERS,
            timeout=15,
        )
        if res.status_code == 200:
            for item in res.json().get("results", []):
                u = (item.get("urls") or {}).get("regular") or (item.get("urls") or {}).get("full")
                if u and u not in urls:
                    urls.append(u)
    except Exception as exc:
        print(f"[IMAGE SEARCH] Unsplash search error: {exc}")
    return urls[:limit]


def _extract_wikimedia_urls(query: str, limit: int = 20) -> list[str]:
    """Fetch clean, real-world photos from Wikimedia Commons."""
    urls: list[str] = []

    # -1. Pixabay Official API (100% free, no CAPTCHA, high-res real photos)
    pixabay_key = os.getenv("PIXABAY_API_KEY", "").strip()
    if pixabay_key:
        try:
            pb_res = requests.get(
                "https://pixabay.com/api/",
                params={
                    "key": pixabay_key,
                    "q": query,
                    "image_type": "photo",
                    "orientation": "horizontal",
                    "per_page": min(limit, 50),
                    "safesearch": "true",
                },
                timeout=15,
            )
            if pb_res.status_code == 200:
                for hit in pb_res.json().get("hits", []):
                    u = hit.get("largeImageURL") or hit.get("webformatURL") or ""
                    if u.startswith("http") and u not in urls:
                        urls.append(u)
                if urls:
                    return urls[:limit]
            else:
                print(f"[IMAGE SEARCH] Pixabay status {pb_res.status_code}: {pb_res.text[:120]}")
        except Exception as exc:
            print(f"[IMAGE SEARCH] Pixabay error: {exc}")

    # 0. Official Google Custom Search JSON API (no CAPTCHA/bot block)
    cse_key = os.getenv("GOOGLE_CSE_API_KEY", "").strip()
    cse_cx = os.getenv("GOOGLE_CSE_CX", "").strip()
    if cse_key and cse_cx:
        try:
            for start_idx in (1, 11):
                if len(urls) >= limit:
                    break
                cse_res = requests.get(
                    "https://www.googleapis.com/customsearch/v1",
                    params={
                        "key": cse_key,
                        "cx": cse_cx,
                        "q": f"{query} agriculture India photo",
                        "searchType": "image",
                        "num": 10,
                        "start": start_idx,
                        "safe": "active",
                    },
                    timeout=15,
                )
                if cse_res.status_code == 200:
                    for item in cse_res.json().get("items", []):
                        u = item.get("link", "")
                        if u.startswith("http") and _is_clean_image_url(u) and u not in urls:
                            urls.append(u)
                else:
                    print(f"[IMAGE SEARCH] Google CSE status {cse_res.status_code}: {cse_res.text[:120]}")
                    break
            if urls:
                return urls[:limit]
        except Exception as exc:
            print(f"[IMAGE SEARCH] Google CSE error: {exc}")
    try:
        res = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": f"{query} filetype:bitmap",
                "gsrnamespace": 6,
                "gsrlimit": min(limit, 30),
                "prop": "imageinfo",
                "iiprop": "url|size",
                "iiurlwidth": 1280,
                "format": "json",
            },
            headers=HEADERS,
            timeout=15,
        )
        if res.status_code == 200:
            pages = (res.json().get("query") or {}).get("pages") or {}
            for page in pages.values():
                info = (page.get("imageinfo") or [{}])[0]
                u = info.get("thumburl") or info.get("url")
                if u and u.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) and u not in urls:
                    urls.append(u)
    except Exception as exc:
        print(f"[IMAGE SEARCH] Wikimedia search error: {exc}")
    return urls[:limit]


def _translate_topic_to_english(topic: str) -> str:
    """Translate non-ASCII (e.g. Hindi) topic to clean English keywords for image search."""
    if not topic or all(ord(c) < 128 for c in topic):
        return topic

    # Explicit crop mapping first so ambiguous words (e.g. तरबूज -> melon) never trigger NSFW results
    hindi_map = {
        "तरबूज": "watermelon", "खरबूजा": "muskmelon",
        "करेले": "bitter gourd", "करेला": "bitter gourd",
        "टमाटर": "tomato", "आलू": "potato", "प्याज": "onion",
        "धान": "rice paddy", "गेहूं": "wheat", "मक्का": "corn",
        "सरसों": "mustard", "कपास": "cotton", "गन्ना": "sugarcane", "गन्ने": "sugarcane",
        "मिर्च": "chili pepper", "बैंगन": "eggplant", "गोभी": "cauliflower",
        "भिंडी": "okra", "लौकी": "bottle gourd", "खीरा": "cucumber",
        "किसान": "indian farmer", "खेती": "agriculture farming",
    }
    matched = [en for hi, en in hindi_map.items() if hi in topic]
    if matched:
        res_str = " ".join(dict.fromkeys(matched))
        print(f"[IMAGE SEARCH] Mapped Hindi topic '{topic}' -> '{res_str}'")
        return res_str

    # Fast free Google Translate endpoint (no API key needed)
    try:
        res = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": "en", "dt": "t", "q": topic},
            headers=HEADERS,
            timeout=8,
        )
        if res.status_code == 200:
            data = res.json()
            translated = "".join(seg[0] for seg in (data[0] or []) if seg and seg[0]).strip()
            if translated and all(ord(c) < 128 for c in translated):
                print(f"[IMAGE SEARCH] Translated topic '{topic}' -> '{translated}'")
                return translated
    except Exception as exc:
        print(f"[IMAGE SEARCH] Topic translation failed ({exc}); using keyword fallback.")

    return "indian agriculture vegetable farm"


def _ask_ai_image_queries(topic: str, en_topic: str) -> list[str]:
    """Ask Grok (xAI) or Gemini what clean, text-free, real-world photo queries to search for this topic."""
    fallback = [en_topic, f"{en_topic} field"]
    grok_key = (os.getenv("GROK_API_KEY") or os.getenv("XAI_API_KEY") or "").strip()
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not grok_key and not key:
        return fallback

    prompt = (
        f"Video topic: {topic}\n"
        "Give 5 very short English photo search queries (1-2 words each, e.g. 'muskmelon', 'melon farm', 'melon harvest') "
        "to find clean, real-world, text-free photographs for this video's scenes. "
        "Do NOT include words like thumbnail, poster, text, infographic, January, or YouTube. "
        "Return ONLY a JSON array of strings."
    )
    try:
        text = ""
        if grok_key:
            is_groq = grok_key.startswith("gsk_")
            api_url = (
                "https://api.groq.com/openai/v1/chat/completions"
                if is_groq
                else "https://api.x.ai/v1/chat/completions"
            )
            model_name = (
                os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
                if is_groq
                else os.getenv("GROK_MODEL", "grok-3-mini")
            )
            res = requests.post(
                api_url,
                headers={"Authorization": f"Bearer {grok_key}", "Content-Type": "application/json"},
                json={"model": model_name, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2},
                timeout=15,
            )
            if res.status_code == 200:
                text = res.json()["choices"][0]["message"]["content"]
        if not text and key:
            model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
            res = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=15,
            )
            if res.status_code == 200:
                text = (
                    res.json()
                    .get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                )
        if text:
            match = re.search(r"\[[\s\S]*?\]", text)
            if match:
                queries = [q.strip() for q in json.loads(match.group(0)) if isinstance(q, str) and q.strip()]
                if queries:
                    print(f"[IMAGE SEARCH] AI suggested queries: {queries[:5]}")
                    return queries[:5]
    except Exception as exc:
        print(f"[IMAGE SEARCH] AI query generation failed ({exc}); using English fallback.")
    return fallback


def _get_topic_urls_from_csv(topic: str, csv_path: Path = Path("context/topics.csv")) -> list[str]:
    """Read curated image URLs for a topic from context/topics.csv ('image_urls' or 'img_1'..'img_15')."""
    if not csv_path.exists():
        return []
    import csv
    target = re.sub(r"\s+", " ", topic).strip().lower()
    with csv_path.open("r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            row_topic = re.sub(r"\s+", " ", row.get("topic", "")).strip().lower()
            if row_topic == target or (target and target in row_topic):
                urls: list[str] = []
                raw = (row.get("image_urls") or "").strip()
                if raw:
                    for part in re.split(r"[|\n,]+", raw):
                        u = part.strip()
                        if u.startswith("http"):
                            urls.append(u)
                for i in range(1, 16):
                    u = (row.get(f"img_{i}") or "").strip()
                    if u.startswith("http") and u not in urls:
                        urls.append(u)
                return urls
    return []


def download_topic_images(
    topic: str,
    prompts_and_paths: list[tuple[str, Path]],
) -> dict[Path, bool]:
    """Download curated image URLs for this topic from context/topics.csv."""
    results = {out: False for _, out in prompts_and_paths}
    if not prompts_and_paths:
        return results

    candidate_pool = _get_topic_urls_from_csv(topic)
    print(f"[IMAGE CSV] Found {len(candidate_pool)} curated URL(s) in context/topics.csv for '{topic}'.")

    pool_idx = 0
    for idx, (_, out_path) in enumerate(prompts_and_paths, 1):
        downloaded = False
        while pool_idx < len(candidate_pool):
            url = candidate_pool[pool_idx]
            pool_idx += 1
            if _download_valid_image(url, out_path, min_width=400, min_height=250):
                print(f"[IMAGE CSV] Downloaded {idx}/{len(prompts_and_paths)} -> {out_path.name}")
                results[out_path] = True
                downloaded = True
                break

        if not downloaded:
            print(f"[IMAGE CSV] Using gradient fallback for {out_path.name}")
            _save_gradient_fallback(out_path)

    return results
