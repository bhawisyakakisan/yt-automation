"""Generate images via Gemini Web (gemini.google.com) using Playwright (no API key).
Supports:
- Persistent Chrome profile (e.g. C:\\gemini-playwright-profile) so local login never expires
- storage_state.json fallback for headless/cloud runs
- Single-chat persistence via context/gemini_chat_url.txt so all images use one chat
"""
import asyncio
import base64
import json
import os
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CHAT_URL_FILE = ROOT / "context" / "gemini_chat_url.txt"
DEFAULT_PERSISTENT_PROFILE = Path(os.getenv("GEMINI_WEB_PROFILE", r"C:\gemini-playwright-profile"))


def _mint_gemini_merge_url(master_token_path: Path) -> str | None:
    """Mint a one-time MergeSession URL for gemini.google.com from master_token.json."""
    if not master_token_path.exists():
        return None
    try:
        from notebooklm._auth.master_token_types import MasterToken
        from notebooklm._auth.mint_service import MintService, _CHROMECAST_OAUTH_SPEC

        mt_data = json.loads(master_token_path.read_text(encoding="utf-8"))
        email = mt_data.get("email")
        android_id = mt_data.get("android_id")
        secret = mt_data.get("master_token") or mt_data.get("secret")
        if not (email and android_id and secret):
            return None

        mt = MasterToken(email=email, android_id=android_id, secret=secret)
        tok = asyncio.run(MintService().mint_oauth(mt, _CHROMECAST_OAUTH_SPEC))
        cont = urllib.parse.quote("https://gemini.google.com/app", safe="")
        return f"https://accounts.google.com/MergeSession?uberauth={tok.token}&continue={cont}&source=android"
    except Exception as exc:
        print(f"[GEMINI WEB] Master-token mint failed: {exc}")
        return None


def _load_saved_chat_url(chat_url_file: Path | None) -> str | None:
    if not chat_url_file or not chat_url_file.exists():
        return None
    url = chat_url_file.read_text(encoding="utf-8").strip()
    if url.startswith("https://gemini.google.com/app/"):
        return url
    return None


def _save_chat_url(chat_url_file: Path | None, url: str):
    if not chat_url_file:
        return
    if url.startswith("https://gemini.google.com/app/") and len(url) > len("https://gemini.google.com/app/"):
        chat_url_file.parent.mkdir(parents=True, exist_ok=True)
        chat_url_file.write_text(url.strip(), encoding="utf-8")


def _rotate_google_cookies(storage_state: Path):
    """Poke accounts.google.com/RotateCookies to refresh short-lived SIDTS cookies in storage_state.json."""
    if not storage_state or not storage_state.exists():
        return
    try:
        import httpx
        state = json.loads(storage_state.read_text(encoding="utf-8"))
        cookies_list = state.get("cookies", [])
        if not cookies_list:
            return
        jar = httpx.Cookies()
        for c in cookies_list:
            jar.set(c["name"], c["value"], domain=c.get("domain", ".google.com"), path=c.get("path", "/"))

        with httpx.Client(cookies=jar, follow_redirects=True, timeout=15.0) as client:
            res = client.post(
                "https://accounts.google.com/RotateCookies",
                headers={"Content-Type": "application/json", "Origin": "https://accounts.google.com"},
                content='[000,"-0000000000000000000"]',
            )
            if res.status_code == 200:
                updated = {c.name: c.value for c in client.cookies.jar}
                changed = False
                for c in cookies_list:
                    if c["name"] in updated and updated[c["name"]] != c["value"]:
                        c["value"] = updated[c["name"]]
                        changed = True
                if changed:
                    storage_state.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                    print("[GEMINI WEB] Rotated Google session cookies successfully.")
    except Exception as exc:
        print(f"[GEMINI WEB] Cookie rotation skipped: {exc}")


def _remove_gemini_watermark(img_path: Path) -> None:
    """Remove bottom-right Gemini watermark without cropping (keeps 100% of the image)."""
    try:
        import numpy as np
        from PIL import Image, ImageFilter

        with Image.open(img_path) as im:
            im = im.convert("RGB")
            w, h = im.size
            arr = np.array(im, dtype=np.float32)

            # Target only the small bottom-right corner where the Gemini sparkle appears
            wm_w = max(24, int(w * 0.065))
            wm_h = max(24, int(h * 0.10))
            x0 = w - wm_w
            y0 = h - wm_h

            # Smoothly fill the watermark box from its top & left border pixels (no cropping)
            top_row = arr[max(0, y0 - 1), x0:w, :]          # (wm_w, 3)
            left_col = arr[y0:h, max(0, x0 - 1), :]         # (wm_h, 3)

            yy = np.linspace(0.0, 1.0, wm_h)[:, None, None]
            xx = np.linspace(0.0, 1.0, wm_w)[None, :, None]
            # Weight closer border more strongly
            w_top = 1.0 - yy
            w_left = 1.0 - xx
            denom = w_top + w_left + 1e-6
            patch = (w_top * top_row[None, :, :] + w_left * left_col[:, None, :]) / denom

            arr[y0:h, x0:w, :] = np.clip(patch, 0, 255)
            cleaned = Image.fromarray(arr.astype(np.uint8), mode="RGB")

            # Lightly soften the seam around the patched corner
            seam_box = (max(0, x0 - 4), max(0, y0 - 4), w, h)
            blurred_corner = cleaned.crop(seam_box).filter(ImageFilter.GaussianBlur(radius=1.2))
            cleaned.paste(blurred_corner, (seam_box[0], seam_box[1]))

            cleaned = cleaned.resize((1280, 720), Image.Resampling.LANCZOS)
            cleaned.save(img_path, "JPEG", quality=92)
    except Exception as exc:
        print(f"[GEMINI WEB] Watermark removal skipped: {exc}")


def generate_gemini_web_images(
    prompts: list[tuple[str, Path]],
    storage_state: Path | None = None,
    timeout_per_image: int = 90,
    master_token_path: Path | None = None,
    persistent_profile_dir: Path | None = None,
    chat_url_file: Path | None = DEFAULT_CHAT_URL_FILE,
    chat_name: str | None = None,
    remove_watermark: bool = False,
) -> dict[Path, bool]:
    """Open one persistent Gemini Web chat and generate images for each (prompt, out_path)."""
    results = {out: False for _, out in prompts}
    prof_dir = persistent_profile_dir or (DEFAULT_PERSISTENT_PROFILE if DEFAULT_PERSISTENT_PROFILE.exists() else None)
    use_persistent = bool(prof_dir and prof_dir.exists())
    has_state = bool(storage_state and storage_state.exists())
    if has_state and not use_persistent:
        _rotate_google_cookies(storage_state)
    merge_url = None if (use_persistent or has_state) else (_mint_gemini_merge_url(master_token_path) if master_token_path else None)

    if not use_persistent and not has_state and not merge_url:
        print("[GEMINI WEB] No Chrome profile, storage_state.json, or master_token.json found.")
        return results


    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("[GEMINI WEB] Playwright not installed; skipping browser generation.")
        return results


    saved_chat_url = _load_saved_chat_url(chat_url_file)
    target_url = merge_url or saved_chat_url or "https://gemini.google.com/app"
    ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )

    try:
        with sync_playwright() as p:
            browser = None
            if use_persistent:
                print(f"[GEMINI WEB] Using persistent Chrome profile: {prof_dir}")
                try:
                    context = p.chromium.launch_persistent_context(
                        str(prof_dir),
                        channel="chrome",
                        headless=True,
                        viewport={"width": 1366, "height": 900},
                        user_agent=ua,
                        args=["--no-sandbox"],
                    )
                except Exception:
                    context = p.chromium.launch_persistent_context(
                        str(prof_dir),
                        headless=True,
                        viewport={"width": 1366, "height": 900},
                        user_agent=ua,
                        args=["--no-sandbox"],
                    )
            else:
                browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
                ctx_kwargs = {"viewport": {"width": 1366, "height": 900}, "user_agent": ua}
                if has_state:
                    ctx_kwargs["storage_state"] = str(storage_state)
                context = browser.new_context(**ctx_kwargs)

            page = context.pages[0] if (use_persistent and context.pages) else context.new_page()
            print(f"[GEMINI WEB] Opening chat: {target_url}")
            page.goto(target_url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(4000)

            if chat_name and not saved_chat_url:
                try:
                    chat_loc = page.locator(f'a:has-text("{chat_name}"), button:has-text("{chat_name}"), [aria-label*="{chat_name}"]')
                    if chat_loc.count() > 0 and chat_loc.first.is_visible(timeout=4000):
                        chat_loc.first.click()
                        page.wait_for_timeout(2500)
                        print(f"[GEMINI WEB] Opened named chat: {chat_name}")
                except Exception as exc:
                    print(f"[GEMINI WEB] Could not select named chat '{chat_name}': {exc}")

            # If Google shows Account Chooser for an already-signed-in account, click the first account
            if "accounts.google.com" in page.url and "accountchooser" in page.url:
                acct_btn = page.locator("[data-identifier], [data-email]").first
                if acct_btn.count() > 0:
                    acct_btn.click()
                    page.wait_for_timeout(4000)

            if "accounts.google.com" in page.url:
                print(
                    "[GEMINI WEB] Redirected to Google login. "
                    "Run 'python scripts/gemini_login.py' once to refresh login."
                )
                context.close()
                if browser:
                    browser.close()
                return results


            if page.locator("a:has-text('Sign in'):visible, button:has-text('Sign in'):visible").count() > 0:
                print(
                    "[GEMINI WEB] Opened in signed-out guest mode (cannot generate images). "
                    "Re-run 'python scripts/gemini_login.py', click 'Sign in', then close Chrome."
                )
                context.close()
                if browser:
                    browser.close()
                return results


            input_sel = "div.ql-editor[contenteditable='true'], textarea"
            try:
                page.wait_for_selector(input_sel, timeout=20000)
            except Exception:
                print(f"[GEMINI WEB] Prompt input not found on {page.url}.")
                context.close()
                if browser:
                    browser.close()
                return results


            for idx, (prompt, out_path) in enumerate(prompts, 1):
                if out_path.exists() and out_path.stat().st_size > 5000:
                    results[out_path] = True
                    continue

                out_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    seen_srcs = set(page.evaluate(
                        "Array.from(document.querySelectorAll('img')).map(i => i.src || '')"
                    ))
                    box = page.locator(input_sel).first
                    box.click()
                    full_prompt = f"Generate a 16:9 widescreen cinematic image with no text: {prompt}"
                    box.fill(full_prompt)
                    page.wait_for_timeout(500)
                    page.keyboard.press("Enter")

                    deadline = time.time() + timeout_per_image
                    saved = False
                    while time.time() < deadline:
                        page.wait_for_timeout(2500)
                        candidates = page.evaluate(
                            """() => Array.from(document.querySelectorAll('img')).map((el, idx) => ({
                                idx,
                                src: el.src || '',
                                w: el.naturalWidth || 0,
                                h: el.naturalHeight || 0
                            }))"""
                        )
                        for item in reversed(candidates):
                            src = item["src"]
                            if (
                                src
                                and src not in seen_srcs
                                and "gstatic.com" not in src
                                and item["w"] >= 400
                                and item["h"] >= 250
                            ):
                                img_el = page.locator("img").nth(item["idx"])
                                fetched = False
                                try:
                                    b64_data = page.evaluate(
                                        """async (imgSrc) => {
                                            const r = await fetch(imgSrc, { credentials: 'include' });
                                            if (!r.ok) return null;
                                            const blob = await r.blob();
                                            return await new Promise((resolve) => {
                                                const reader = new FileReader();
                                                reader.onloadend = () => resolve(reader.result);
                                                reader.readAsDataURL(blob);
                                            });
                                        }""",
                                        src,
                                    )
                                    if isinstance(b64_data, str) and "," in b64_data:
                                        raw = base64.b64decode(b64_data.split(",", 1)[1])
                                        if len(raw) > 5000:
                                            out_path.write_bytes(raw)
                                            fetched = True
                                except Exception:
                                    pass
                                if not fetched:
                                    try:
                                        dl_btn = page.locator("button[aria-label*='Download'], button[mattooltip*='Download']").last
                                        if dl_btn.count() > 0:
                                            with page.expect_download(timeout=20000) as dl_info:
                                                dl_btn.click()
                                            dl_info.value.save_as(str(out_path))
                                            if out_path.exists() and out_path.stat().st_size > 5000:
                                                fetched = True
                                    except Exception:
                                        pass
                                if not fetched:
                                    img_el.scroll_into_view_if_needed()
                                    page.wait_for_timeout(400)
                                    img_el.screenshot(path=str(out_path))

                                if out_path.exists() and out_path.stat().st_size > 5000:
                                    if remove_watermark:
                                        _remove_gemini_watermark(out_path)
                                    saved = True
                                    results[out_path] = True
                                    _save_chat_url(chat_url_file, page.url)
                                    print(f"[GEMINI WEB] Generated image {idx}/{len(prompts)} ({item['w']}x{item['h']}) -> {out_path.name}")
                                    break
                        if saved:
                            break
                    if not saved:
                        print(f"[GEMINI WEB] Timed out waiting for image {idx}/{len(prompts)}.")
                except Exception as exc:
                    print(f"[GEMINI WEB] Failed image {idx}/{len(prompts)}: {exc}")

            # Always save refreshed cookies back to storage_state so cache/future runs stay alive
            if storage_state:
                try:
                    context.storage_state(path=str(storage_state))
                except Exception:
                    pass

            context.close()
            if browser:
                browser.close()
    except Exception as exc:
        print(f"[GEMINI WEB] Browser session error: {exc}")

    return results



def ask_gemini_web(prompt: str, storage_state: Path, wait_ms: int = 15000) -> str:
    """Send a prompt to Gemini Web (gemini.google.com/app) via Playwright and return the response text."""
    if not storage_state.exists():
        return ""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            context = browser.new_context(storage_state=str(storage_state))
            page = context.new_page()
            page.goto("https://gemini.google.com/app", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(3000)
            box = page.locator("rich-textarea div[contenteditable='true'], div[contenteditable='true']").first
            box.click()
            box.fill(prompt)
            page.keyboard.press("Enter")
            page.wait_for_timeout(wait_ms)
            text = page.locator("model-response, message-content").last.inner_text()
            browser.close()
            return text or ""
    except Exception as exc:
        print(f"[GEMINI WEB] Prompt failed ({exc}).")
        return ""


def fetch_gemini_web_metadata(topic: str, storage_state: Path) -> dict | None:
    """Fetch YouTube title, description, and tags from Gemini Web using saved storage_state."""
    if not storage_state.exists():
        return None
    prompt = (
        f"You are a YouTube strategist for 'KISAN BADLEGA' (Indian farming & agriculture channel).\n"
        f"Topic: {topic}\n"
        "Generate a high-CTR Hindi/Hinglish YouTube title (under 80 chars), a clear farming description in Hindi (Devanagari script), "
        "and 15 relevant tags. Return ONLY a JSON object with keys: title, description, tags (array of strings)."
    )
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            context = browser.new_context(storage_state=str(storage_state))
            page = context.new_page()
            page.goto("https://gemini.google.com/app", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(3000)
            box = page.locator("rich-textarea div[contenteditable='true'], div[contenteditable='true']").first
            box.click()
            box.fill(prompt)
            page.keyboard.press("Enter")
            page.wait_for_timeout(12000)
            text = page.locator("model-response, message-content").last.inner_text()
            browser.close()
            match = re.search(r"\{[\s\S]*\}", text)
            if match:
                data = json.loads(match.group(0))
                if data.get("title"):
                    return data
    except Exception as exc:
        print(f"[GEMINI WEB] Metadata fetch failed ({exc}); keeping existing metadata.")
    return None
