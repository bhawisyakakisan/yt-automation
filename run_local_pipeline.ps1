# Full YouTube Automation Pipeline (Local PC Execution)
# This uses your authenticated Google Chrome profile (C:\notebooklm-playwright-profile)
# where Google NEVER blocks with password or 2FA challenge!

$ErrorActionPreference = "Stop"
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  Starting Full NotebookLM YouTube Automation Pipeline" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

# Load .env file if present
if (Test-Path ".env") {
    Get-Content ".env" | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            [System.Environment]::SetEnvironmentVariable($parts[0].Trim(), $parts[1].Trim(), "Process")
        }
    }
    Write-Host "Loaded environment variables from .env" -ForegroundColor Gray
}

$py = "C:\Users\itssa\AppData\Local\Programs\Python\Python312\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

# 1. Generate Research Pack
Write-Host "`n[1/5] Generating AI Research Pack..." -ForegroundColor Yellow
& $py -m src.generate_pack --settings config/settings.json --output output

# 2. Find latest research pack
$latest = Get-ChildItem output -Directory -Filter "research-*" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $latest) {
    Write-Host "[ERROR] No research pack found in output/" -ForegroundColor Red
    exit 1
}
Write-Host "Using research pack: $($latest.FullName)" -ForegroundColor Green

# 3. Copy files to output root
Copy-Item "$($latest.FullName)\research_brief.md" "output\notebooklm_research_brief.md" -Force
Copy-Item "$($latest.FullName)\notebooklm_prompt.txt" "output\notebooklm_prompt.txt" -Force
Copy-Item "$($latest.FullName)\metadata.json" "output\metadata.json" -Force

# 4. Run NotebookLM Automation (Audio Only, < 10 min, Single Attempt)
Write-Host "`n[2/5] Automating Google NotebookLM Audio Overview (<10m, single attempt)..." -ForegroundColor Yellow
& $py -m src.notebooklm_api_automation `
    --sources "output\notebooklm_research_brief.md" `
    --prompt "output\notebooklm_prompt.txt" `
    --storage-state "storage_state.json" `
    --output "output\notebooklm" `
    --media-type audio `
    --max-audio-minutes 10.0 `
    --timeout-minutes 20

# 5. Render Final 16:9 Template Video (10-15 Google Images + NotebookLM Audio, no post-processing)
$audioFile = "output\notebooklm\audio.mp3"
$videoFile = "output\final_video.mp4"
if (Test-Path $audioFile) {
    Write-Host "`n[3/5] Rendering Final Template Video (10-15 Google Images + Audio)..." -ForegroundColor Yellow
    & $py -m src.template_video `
        --audio "$audioFile" `
        --metadata "output\metadata.json" `
        --output "$videoFile" `
        --max-scenes 15
} else {
    Write-Host "`n[ERROR] Audio file not found at $audioFile" -ForegroundColor Red
    exit 1
}

# 6. Generate Pro High-CTR Thumbnail
Write-Host "`n[4/5] Generating Pro High-CTR Thumbnail with AI & Headless Chrome..." -ForegroundColor Yellow
if (Test-Path "output\metadata.json") {
    & $py -m src.thumbnail --metadata "output\metadata.json" --video "$videoFile" --output "output\thumbnail.jpg"
} else {
    & $py -m src.thumbnail --text "किसान बदलेगा" --output "output\thumbnail.jpg"
}

# 7. Upload to YouTube
Write-Host "`n[5/5] Checking YouTube Upload..." -ForegroundColor Yellow
if (Test-Path $videoFile) {
    if ($env:YOUTUBE_CLIENT_ID -and $env:YOUTUBE_CLIENT_SECRET -and $env:YOUTUBE_REFRESH_TOKEN) {
        Write-Host "Uploading video to YouTube privately..." -ForegroundColor Cyan
        if (Test-Path "output\thumbnail.jpg") {
            & $py -m src.youtube_upload --video "$videoFile" --metadata "output\metadata.json" --privacy private --thumbnail "output\thumbnail.jpg" --result "output\upload_result.json"
        } else {
            & $py -m src.youtube_upload --video "$videoFile" --metadata "output\metadata.json" --privacy private --result "output\upload_result.json"
        }
        Write-Host "`n==========================================================" -ForegroundColor Green
        Write-Host "  SUCCESS! Video generated and uploaded to YouTube!" -ForegroundColor Green
        Write-Host "==========================================================" -ForegroundColor Green
    } else {
        Write-Host "`n==========================================================" -ForegroundColor Green
        Write-Host "  SUCCESS! Video generated: $videoFile" -ForegroundColor Green
        Write-Host "==========================================================" -ForegroundColor Green
        Write-Host "[NOTE] YouTube API secrets not in .env. Video is ready in output/notebooklm/ folder." -ForegroundColor Yellow
    }
} else {
    Write-Host "`n[ERROR] Video file not found at $videoFile" -ForegroundColor Red
}
