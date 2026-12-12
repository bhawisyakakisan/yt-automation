import json
import re
from pathlib import Path
from src.template_video import build_template_html, normalize_scenes


def test_normalize_scenes_continuous_and_valid():
    raw = [
        {"start": 0.5, "end": 4.0, "eyebrow": "01 • HOOK", "title": "The Hidden Truth", "subtitle": "First insight", "image_prompt": "cosmic mind"},
        {"start": 4.2, "end": 10.0, "eyebrow": "02 • CORE", "title": "Why Reality Glitches", "subtitle": "Second insight", "image_prompt": "glitching city"},
    ]
    scenes = normalize_scenes(raw, duration=12.0, brand="BEYOND THE OBVIOUS", topic="Simulation Theory")
    assert len(scenes) == 2
    assert scenes[0]["start"] == 0.0
    assert scenes[0]["end"] == scenes[1]["start"]
    assert scenes[-1]["end"] == 12.0
    assert scenes[0]["brand"] == "BEYOND THE OBVIOUS"
    assert len(scenes[0]["words"]) == 3


def test_build_template_html_injects_scenes_and_duration(tmp_path):
    tpl = Path("context/video_templates/dual_layer_editorial.html")
    out_html = tmp_path / "index.html"
    scenes = normalize_scenes([], duration=15.0, brand="BEYOND THE OBVIOUS", topic="Fermi Paradox")
    build_template_html(tpl, out_html, scenes, duration=15.0, fps=24, title="Fermi Paradox", brand="BEYOND THE OBVIOUS")

    rendered = out_html.read_text(encoding="utf-8")
    assert 'data-duration="15.00"' in rendered
    assert 'data-fps="24"' in rendered
    assert "Anek Devanagari" in rendered
    assert "MAXXPACE SOLUTIONS" not in rendered
    m = re.search(r'<script type="application/json" id="scenes-data">(.*?)</script>', rendered, re.S)
    assert m is not None
    parsed = json.loads(m.group(1))
    assert len(parsed["scenes"]) == len(scenes)
