"""Interactive login to Gemini Web (gemini.google.com) using genuine Google Chrome.
Exports gemini_storage_state.json for local use and GitHub Actions secret GEMINI_WEB_AUTH_JSON.
"""
import argparse
import asyncio
import os
import subprocess
from pathlib import Path
from playwright.async_api import async_playwright


def find_chrome() -> str:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return "chrome"


async def export_storage_state(profile_dir: Path, out_file: Path):
    for attempt in range(5):
        try:
            async with async_playwright() as p:
                try:
                    ctx = await p.chromium.launch_persistent_context(
                        str(profile_dir), channel="chrome", headless=True
                    )
                except Exception:
                    ctx = await p.chromium.launch_persistent_context(
                        str(profile_dir), headless=True
                    )
                await ctx.storage_state(path=str(out_file))
                await ctx.close()
                return
        except Exception as e:
            if ("ProcessSingleton" in str(e) or "lock" in str(e).lower()) and attempt < 4:
                print("Waiting for Chrome profile to release lock...")
                await asyncio.sleep(2)
            else:
                raise


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-chrome", action="store_true",
                    help="Export session directly from existing Windows Chrome profile (close Chrome first)")
    ap.add_argument("--chrome-profile", default="Default", help="Chrome profile directory name (default: Default)")
    args = ap.parse_args()

    out_file = Path("gemini_storage_state.json").resolve()
    if args.from_chrome:
        chrome_user_data = Path(os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data")).resolve()
        if not chrome_user_data.exists():
            raise SystemExit(f"Chrome User Data not found at: {chrome_user_data}")
        print("\nExporting session from your existing Chrome profile...")
        print(f"Profile: {chrome_user_data} ({args.chrome_profile})")
        print("(Make sure all Chrome windows are closed first.)\n")

        async def _export_existing():
            async with async_playwright() as p:
                ctx = await p.chromium.launch_persistent_context(
                    str(chrome_user_data),
                    channel="chrome",
                    headless=True,
                    args=[f"--profile-directory={args.chrome_profile}"],
                )
                await ctx.storage_state(path=str(out_file))
                await ctx.close()

        asyncio.run(_export_existing())
        print(f"\nSUCCESS! Exported from existing Chrome: {out_file}")
        print("You can also paste its contents into GitHub Secret: GEMINI_WEB_AUTH_JSON")
        return

    profile_dir = Path(os.getenv("GEMINI_WEB_PROFILE", r"C:\gemini-playwright-profile")).expanduser().resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)

    print("\n" + "=" * 65)
    print(" Gemini Web (gemini.google.com) Login & Session Exporter")
    print("=" * 65)
    chrome_path = find_chrome()
    print(f"\n[1/3] Launching Google Chrome ({chrome_path})...")
    proc = subprocess.Popen([
        chrome_path,
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "https://gemini.google.com/app",
    ])
    print("[2/3] IMPORTANT: Gemini shows a chat box even when signed out!")
    print("      Click 'Sign in' (top-right) in Chrome, log into your Google account,")
    print("      wait until your Google profile icon appears, and THEN close Chrome completely.")
    proc.wait()

    print("\n[3/3] Exporting gemini_storage_state.json...")
    asyncio.run(export_storage_state(profile_dir, out_file))
    print(f"\nSUCCESS! Saved: {out_file}")
    print("You can also paste its contents into GitHub Secret: GEMINI_WEB_AUTH_JSON")


if __name__ == "__main__":
    main()
