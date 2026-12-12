"""Direct Backend API Automation for Google NotebookLM (via notebooklm-py).
No browser needed, no Playwright, no datacenter bot blocks! 100% Cloud Server Compatible."""
import argparse, json, os, subprocess, sys, time
from pathlib import Path

def _get_audio_duration_sec(audio_path: Path) -> float:
    """Return audio duration in seconds via ffprobe, or 0.0 on failure."""
    res = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(audio_path),
        ],
        capture_output=True, text=True, check=False,
    )
    if res.returncode == 0 and res.stdout.strip():
        try:
            return float(res.stdout.strip())
        except ValueError:
            pass
    return 0.0


def run_cmd(cmd, check=True):
    print(f">>> Running: {' '.join(cmd)}")
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if res.stdout:
        print(res.stdout.strip())
    if res.stderr and res.returncode != 0:
        print(f"[STDERR] {res.stderr.strip()}", file=sys.stderr)
    if check and res.returncode != 0:
        raise RuntimeError(f"Command failed with code {res.returncode}: {' '.join(cmd)}")
    return res

def main():
    parser = argparse.ArgumentParser(description="NotebookLM Direct API Cloud Automation")
    parser.add_argument("--sources", nargs="+", required=True)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--storage-state", default="storage_state.json")
    parser.add_argument("--output", default="output/notebooklm")
    parser.add_argument("--timeout-minutes", type=int, default=75)
    parser.add_argument("--title", default="AI Audio Overview")
    parser.add_argument("--language", default=None, help="Output language code (e.g. en, hi)")
    parser.add_argument("--media-type", choices=["audio", "video"], default="audio",
                        help="Generate Audio Overview (voice) or Video Overview")
    parser.add_argument("--max-audio-minutes", type=float, default=8.0,
                        help="Max audio duration in minutes; regenerates with --length short if exceeded (no cutting)")
    args = parser.parse_args()

    storage_path = str(Path(args.storage_state).resolve())
    out_dir = Path(args.output).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    target_mp4 = out_dir / "notebooklm_video.mp4"
    target_mp3 = out_dir / "audio.mp3"
    target_file = target_mp3 if args.media_type == "audio" else target_mp4

    # Resolve target language (priority: CLI arg > settings.json > channel_context.json > 'en')
    target_lang = args.language
    if not target_lang:
        for cfg_file in [Path("config/settings.json"), Path("context/channel_context.json")]:
            if cfg_file.exists():
                try:
                    cfg_data = json.loads(cfg_file.read_text(encoding="utf-8"))
                    raw_lang = cfg_data.get("language", "").lower()
                    if "hindi" in raw_lang or raw_lang == "hi":
                        target_lang = "hi"
                    elif "en" in raw_lang:
                        target_lang = "en"
                    if target_lang:
                        break
                except Exception:
                    pass
    if not target_lang:
        target_lang = "en"

    # [RESUME CHECK] If media already exists from a previous step / run, reuse it!
    if target_file.exists() and target_file.stat().st_size > 50000:
        print("\n==========================================================")
        print(f" [RESUME] Found existing completed {args.media_type}: {target_file} ({target_file.stat().st_size:,} bytes)")
        print(f" Skipping NotebookLM generation and reusing existing {args.media_type}!")
        print("==========================================================\n")
        return

    # Use title from metadata if available
    if args.title == "AI Audio Overview" and Path("output/metadata.json").exists():
        try:
            meta = json.loads(Path("output/metadata.json").read_text(encoding="utf-8"))
            args.title = str(meta.get("title", args.title))[:50]
        except Exception:
            pass

    # 1. Verify Authentication & Auto-heal/Refresh
    print("[1/5] Checking NotebookLM RPC authentication...")
    auth_res = run_cmd(["notebooklm", "--storage", storage_path, "auth", "check", "--test"], check=False)
    if auth_res.returncode != 0:
        print("\n[AUTH NOTICE] Token fetch check failed. Attempting to refresh / re-mint session...")
        refresh_res = run_cmd(["notebooklm", "--storage", storage_path, "auth", "refresh"], check=False)
        auth_retry = run_cmd(["notebooklm", "--storage", storage_path, "auth", "check", "--test"], check=False)
        if auth_retry.returncode != 0:
            print("\n[AUTH ERROR] Could not authenticate with Google NotebookLM.", file=sys.stderr)
            print("Session cookies have expired and no valid Master Token was found.", file=sys.stderr)
            raise RuntimeError("Authentication expired or invalid. Please configure NOTEBOOKLM_MASTER_TOKEN_JSON.")

    # 2. Create Notebook and set as active context
    print(f"[2/5] Creating notebook: {args.title}...")
    run_cmd(["notebooklm", "--storage", storage_path, "create", args.title, "-u"])

    # 3. Add Sources & Wait for indexing
    print("[3/5] Adding research sources...")
    source_ids = []
    for src in args.sources:
        src_path = str(Path(src).resolve())
        print(f"Adding source: {src_path}")
        add_res = run_cmd(["notebooklm", "--storage", storage_path, "source", "add", src_path])
        for line in (add_res.stdout or "").splitlines():
            if "Added source:" in line:
                sid = line.split("Added source:")[-1].strip()
                source_ids.append(sid)

    # Crucial: Wait for Google's server to finish parsing the source document
    if source_ids:
        for sid in source_ids:
            print(f"Waiting for source {sid} to finish indexing on Google servers...")
            run_cmd(["notebooklm", "--storage", storage_path, "source", "wait", sid, "--timeout", "180"], check=False)
    else:
        print("Waiting 15 seconds for source indexing...")
        time.sleep(15)

    time.sleep(5)

    # 4. Generate Audio or Video (Trigger and wait) with automatic rate-limit cooldown handling
    media_label = "Audio Overview" if args.media_type == "audio" else "Video Overview"
    print(f"[4/5] Triggering {media_label} generation in '{target_lang}' (max wait: {args.timeout_minutes}m)...")
    prompt_file = str(Path(args.prompt).resolve())
    timeout_sec = args.timeout_minutes * 60
    
    gen_cmd = [
        "notebooklm", "--storage", storage_path,
        "generate", args.media_type,
        "--language", target_lang,
        "--wait",
        "--timeout", str(timeout_sec)
    ]
    if source_ids:
        for sid in source_ids:
            gen_cmd.extend(["-s", sid])
    if Path(prompt_file).exists() and Path(prompt_file).stat().st_size > 0:
        gen_cmd.extend(["--prompt-file", prompt_file])

    max_attempts = 4
    delay_sec = 300  # 5 minutes cooldown between attempts
    for attempt in range(1, max_attempts + 1):
        res = run_cmd(gen_cmd, check=False)
        if res.returncode == 0:
            break
        
        combined_err = (res.stdout or "") + "\n" + (res.stderr or "")

        # Fallback: if server rejected custom prompt file, retry with default prompt over the ready sources
        if ("invalid argument" in combined_err.lower() or "rpc_code=3" in combined_err.lower()) and "--prompt-file" in gen_cmd:
            print(f"\n[FALLBACK] Custom prompt rejected by server. Retrying with direct generation in '{target_lang}'...")
            fallback_cmd = [
                "notebooklm", "--storage", storage_path,
                "generate", args.media_type,
                "--language", target_lang,
                "--wait",
                "--timeout", str(timeout_sec)
            ]
            if source_ids:
                for sid in source_ids:
                    fallback_cmd.extend(["-s", sid])
            res = run_cmd(fallback_cmd, check=False)
            if res.returncode == 0:
                break
            combined_err = (res.stdout or "") + "\n" + (res.stderr or "")

        if "Rate limited" in combined_err or "RateLimitError" in combined_err or "rate_limit" in combined_err.lower():
            if attempt < max_attempts:
                print(f"\n[RATE-LIMIT COOLDOWN] Google NotebookLM temporary quota cooldown.")
                print(f"Waiting 5 minutes before retry ({attempt}/{max_attempts - 1})...\n")
                time.sleep(delay_sec)
                continue
        raise RuntimeError(f"Command failed with code {res.returncode}: {' '.join(gen_cmd)}")

    # 5. Download Media
    if args.media_type == "audio":
        raw_audio = out_dir / "raw_audio.m4a"
        print(f"[5/5] Downloading audio to {raw_audio}...")
        run_cmd([
            "notebooklm", "--storage", storage_path,
            "download", "audio",
            "--force",
            str(raw_audio)
        ])
        if not raw_audio.exists() or raw_audio.stat().st_size < 10000:
            raise RuntimeError(f"Audio file missing or too small after download: {raw_audio}")
        print(f"[5/5] Converting {raw_audio.name} -> {target_mp3.name}...")
        run_cmd([
            "ffmpeg", "-y", "-i", str(raw_audio),
            "-vn", "-c:a", "libmp3lame", "-b:a", "192k",
            str(target_mp3)
        ])
        if target_mp3.exists() and target_mp3.stat().st_size > 50000:
            dur_sec = _get_audio_duration_sec(target_mp3)
            max_sec = args.max_audio_minutes * 60.0
            if dur_sec > max_sec and args.max_audio_minutes > 0:
                print(
                    f"\n[DURATION RULE] Audio is {dur_sec/60:.2f}m (> {args.max_audio_minutes:.1f}m max). "
                    "Regenerating with '--length short' for a complete start-to-end episode under 8m (no cutting)..."
                )
                short_cmd = [
                    "notebooklm", "--storage", storage_path,
                    "generate", "audio",
                    "--length", "short",
                    "--language", target_lang,
                    "--wait",
                    "--timeout", str(timeout_sec),
                ]
                for sid in source_ids:
                    short_cmd.extend(["-s", sid])
                if Path(prompt_file).exists() and Path(prompt_file).stat().st_size > 0:
                    short_cmd.extend(["--prompt-file", prompt_file])
                short_res = run_cmd(short_cmd, check=False)
                if short_res.returncode == 0:
                    run_cmd(["notebooklm", "--storage", storage_path, "download", "audio", "--force", str(raw_audio)])
                    run_cmd(["ffmpeg", "-y", "-i", str(raw_audio), "-vn", "-c:a", "libmp3lame", "-b:a", "192k", str(target_mp3)])
                    dur_sec = _get_audio_duration_sec(target_mp3)
            print(f"\n==========================================================")
            print(f" SUCCESS! Audio downloaded: {target_mp3} ({target_mp3.stat().st_size:,} bytes, {dur_sec/60:.2f}m)")
            print(f"==========================================================")
        else:
            raise RuntimeError(f"MP3 file missing or too small after conversion: {target_mp3}")
    else:
        print(f"[5/5] Downloading video to {target_mp4}...")
        run_cmd([
            "notebooklm", "--storage", storage_path,
            "download", "video",
            "--force",
            str(target_mp4)
        ])

        if target_mp4.exists() and target_mp4.stat().st_size > 50000:
            print(f"\n==========================================================")
            print(f" SUCCESS! Video downloaded: {target_mp4} ({target_mp4.stat().st_size:,} bytes)")
            print(f"==========================================================")
        else:
            raise RuntimeError(f"Video file missing or too small after download: {target_mp4}")

if __name__ == "__main__":
    main()
