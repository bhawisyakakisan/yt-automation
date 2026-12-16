import argparse, json, os
from pathlib import Path
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

def _clean_env(val: str, key_name: str) -> str:
    if not val:
        return ""
    val = val.strip().strip("\"'")
    if val.startswith(f"{key_name}="):
        val = val[len(f"{key_name}="):].strip().strip("\"'")
    # Remove any internal whitespace/newlines that might have crept in from copy-pasting
    val = "".join(val.split())
    # Auto-heal Google OAuth tokens missing the leading '1'
    if key_name == "YOUTUBE_REFRESH_TOKEN" and val.startswith("//"):
        val = "1" + val
    return val

def create_client():
    keys = ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")
    values = [_clean_env(os.getenv(k, ""), k) for k in keys]
    if not all(values):
        raise RuntimeError("Set YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN.")
    
    # Safe debug info (no secrets leaked)
    print(f"[AUTH DEBUG] Client ID prefix: {values[0][:20]}... (len: {len(values[0])})")
    print(f"[AUTH DEBUG] Client Secret length: {len(values[1])}")
    print(f"[AUTH DEBUG] Refresh Token prefix: {values[2][:10]}... suffix: ...{values[2][-6:]} (len: {len(values[2])})")

    creds = Credentials(None, refresh_token=values[2],
        token_uri="https://oauth2.googleapis.com/token", client_id=values[0],
        client_secret=values[1], scopes=SCOPES)
    creds.refresh(Request())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)

def upload(video_path, metadata, privacy="private", thumbnail=None):
    path = Path(video_path)
    if not path.is_file() or path.stat().st_size == 0:
        raise FileNotFoundError(f"Video file missing/empty: {path}")
    if path.suffix.lower() not in {".mp4", ".mov", ".m4v", ".webm"}:
        raise ValueError("Unsupported video extension.")
    if privacy not in {"private", "unlisted", "public"}:
        raise ValueError("Invalid privacy setting.")
    if privacy == "public" and os.getenv("ALLOW_PUBLIC_PUBLISH", "false").lower() != "true":
        raise PermissionError("Public upload blocked by default. Use private/unlisted or deliberately enable ALLOW_PUBLIC_PUBLISH.")
    yt = create_client()
    snippet = {
        "title": str(metadata.get("title", "Educational Video"))[:100],
        "description": str(metadata.get("description", ""))[:5000],
        "categoryId": str(metadata.get("category_id", "27")),
        "defaultLanguage": metadata.get("language_code", "en"),
        "defaultAudioLanguage": metadata.get("language_code", "en")
    }
    tags = metadata.get("tags", [])
    if isinstance(tags, str):
        tags = [x.strip() for x in tags.split(",") if x.strip()]
    if tags: snippet["tags"] = [str(x)[:100] for x in tags[:30]]
    request = yt.videos().insert(
        part="snippet,status",
        body={"snippet": snippet, "status": {"privacyStatus": privacy}},
        media_body=MediaFileUpload(str(path), chunksize=8*1024*1024, resumable=True)
    )
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status: print(f"Upload progress: {int(status.progress()*100)}%")
    result = {"video_id": response["id"], "url": f"https://www.youtube.com/watch?v={response['id']}", "privacy": privacy}
    if thumbnail and Path(thumbnail).is_file():
        try:
            yt.thumbnails().set(videoId=response["id"], media_body=thumbnail).execute()
            result["thumbnail_uploaded"] = True
        except Exception as exc:
            result["thumbnail_uploaded"] = False
            result["thumbnail_error"] = str(exc)
    return result

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--metadata", required=True)
    ap.add_argument("--privacy", default="private")
    ap.add_argument("--thumbnail")
    ap.add_argument("--result", default="upload_result.json")
    a = ap.parse_args()

    # [RESUME CHECK] If already uploaded, do not upload duplicate
    res_path = Path(a.result)
    if res_path.exists():
        try:
            prev = json.loads(res_path.read_text(encoding="utf-8"))
            if prev.get("video_id") and prev.get("url"):
                print("\n==========================================================")
                print(f" [RESUME] Video was ALREADY uploaded to YouTube successfully!")
                print(f" Video URL: {prev['url']}")
                print("==========================================================\n")
                return
        except Exception:
            pass

    meta_path = Path(a.metadata)
    if meta_path.is_dir():
        candidate = meta_path / meta_path.name
        if candidate.is_file():
            meta_path = candidate
        else:
            json_files = sorted(meta_path.glob("*.json"))
            if not json_files:
                raise FileNotFoundError(f"No JSON metadata file found in directory: {meta_path}")
            meta_path = json_files[0]

    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    result = upload(a.video, metadata, a.privacy, a.thumbnail)
    Path(a.result).parent.mkdir(parents=True, exist_ok=True)
    Path(a.result).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
