import argparse
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

# NeMo 1.23.0rc0 references np.sctypes, which was removed in NumPy 2.0.
if not hasattr(np, "sctypes"):
    np.sctypes = {
        "int": [np.int8, np.int16, np.int32, np.int64],
        "uint": [np.uint8, np.uint16, np.uint32, np.uint64],
        "float": [np.float16, np.float32, np.float64],
    }

import nemo.collections.asr as nemo_asr
import torch
from omegaconf import open_dict

DEFAULT_MODEL_NAME = "ai4bharat/indicconformer_stt_hi_hybrid_rnnt_large"
_FRAME_DURATION_SEC = 0.04


def _to_16k_mono_wav(audio_path: str) -> tuple[str, bool]:
    """Convert any audio file to 16kHz mono WAV using ffmpeg; returns (wav_path, is_temp)."""
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    subprocess.run(
        ["ffmpeg", "-y", "-i", audio_path, "-ar", "16000", "-ac", "1", tmp.name],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return tmp.name, True


def transcribe_audio(
    audio_path: str,
    language_id: str = "hi",
    with_timestamps: bool = False,
    model_name: str = DEFAULT_MODEL_NAME,
) -> dict:
    """Transcribe an audio file using AI4Bharat IndicConformerASR."""
    wav_path, is_temp = _to_16k_mono_wav(audio_path)
    try:
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model = nemo_asr.models.ASRModel.from_pretrained(model_name).to(device)
        model.freeze()

        if with_timestamps:
            with open_dict(model.cfg.decoding):
                model.cfg.decoding.compute_timestamps = True
                model.cfg.decoding.preserve_alignments = True
            model.change_decoding_strategy(model.cfg.decoding)
            # AI4Bharat's MultilingualTokenizer requires lang_id, which NeMo's timestamp helpers omit.
            model.decoding.decode_tokens_to_str = (
                lambda tokens, lang=language_id: model.tokenizer.ids_to_text(tokens, lang)
            )
            model.decoding.decode_ids_to_tokens = (
                lambda tokens, lang=language_id: model.tokenizer.ids_to_tokens(tokens, lang)
            )

        hyps = model.transcribe([wav_path], language_id=language_id, return_hypotheses=True)
        hyp = hyps[0][0] if isinstance(hyps[0], list) else hyps[0]

        words = []
        if with_timestamps and isinstance(getattr(hyp, "timestep", None), dict):
            for w in hyp.timestep.get("word", []):
                words.append(
                    {
                        "word": w["word"].strip(),
                        "start": round(w["start_offset"] * _FRAME_DURATION_SEC, 2),
                        "end": round(w["end_offset"] * _FRAME_DURATION_SEC, 2),
                    }
                )

        return {"text": hyp.text.strip(), "words": words}
    finally:
        if is_temp and os.path.exists(wav_path):
            os.remove(wav_path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Transcribe audio with IndicConformerASR")
    parser.add_argument("audio_path", help="Path to audio file (.mp3, .wav, etc.)")
    parser.add_argument("--lang", default="hi", help="Language ID (default: hi)")
    parser.add_argument("--timestamps", action="store_true", help="Include word-level timestamps")
    args = parser.parse_args()

    result = transcribe_audio(args.audio_path, language_id=args.lang, with_timestamps=args.timestamps)
    print(result["text"])
    if args.timestamps:
        for w in result["words"]:
            print(f"{w['start']:.2f}s - {w['end']:.2f}s : {w['word']}")
