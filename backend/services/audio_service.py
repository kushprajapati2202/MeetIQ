import re
import subprocess
import os
from pathlib import Path
from typing import Tuple
from backend.config import AUDIO_DENOISE, AUDIO_DENOISE_MODEL, AUDIO_DENOISE_MIX

def get_ffmpeg_path() -> str:
    venv_ffmpeg = Path(__file__).resolve().parent.parent.parent / "venv" / "bin" / "ffmpeg"
    if venv_ffmpeg.exists():
        return str(venv_ffmpeg)
    
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass

    return "ffmpeg"

def _escape_filter_value(value: str) -> str:
    """Escape a value for use inside an ffmpeg filtergraph option."""
    return value.replace("\\", "\\\\\\\\").replace(":", "\\\\:").replace("'", "\\\\'")


def denoise_filter() -> str:
    """The noise-cancellation stage of the filter chain, or "" when disabled.
    Falls back from RNNoise to the FFT denoiser if the model file is missing."""
    mode = AUDIO_DENOISE
    if mode == "rnnoise":
        if AUDIO_DENOISE_MODEL.is_file():
            model = _escape_filter_value(str(AUDIO_DENOISE_MODEL))
            return f"arnndn=m={model}:mix={AUDIO_DENOISE_MIX}"
        print(f"⚠️ RNNoise model not found at {AUDIO_DENOISE_MODEL}; using FFT denoiser.")
        mode = "fft"
    if mode == "fft":
        # nr: reduction in dB, nf: noise floor in dB, tn: track the noise floor
        # as it changes (fans spinning up, etc.)
        return "afftdn=nr=12:nf=-40:tn=1"
    return ""


def extract_audio(input_path: str, output_path: str, start: float = 0.0) -> bool:
    """
    Extracts 16kHz Mono PCM WAV audio with noise cancellation and volume normalization
    for maximum Whisper STT transcription accuracy. With start > 0 only the audio
    from that point on is extracted (used by live transcription).
    """
    seek = ["-ss", f"{start:.3f}"] if start > 0 else []
    ffmpeg_bin = get_ffmpeg_path()
    try:
        # Audio filter pipeline:
        # 1. highpass=f=100 (filters out low-frequency background hum/rumble)
        # 2. lowpass=f=7500 (filters high-frequency static noise)
        # 3. denoise (RNNoise/FFT, see AUDIO_DENOISE) - before loudnorm, which
        #    would otherwise amplify the noise floor along with the speech
        # 4. loudnorm (audio normalization for consistent speech volume)
        # arnndn only runs on 48kHz input, so resample before it.
        stages = ["highpass=f=100", "lowpass=f=7500"]
        denoise = denoise_filter()
        if denoise:
            stages += ["aresample=48000", denoise]
        stages.append("loudnorm")
        cmd = [
            ffmpeg_bin,
            "-y",
            *seek,
            "-i", input_path,
            "-vn",
            "-af", ",".join(stages),
            "-acodec", "pcm_s16le",
            "-ar", "16000",
            "-ac", "1",
            output_path
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 0:
            print(f"✅ FFmpeg extracted & normalized high-clarity audio: {output_path}")
            return True
        else:
            # Fallback simple conversion if audio filter fails
            fallback_cmd = [
                ffmpeg_bin,
                "-y",
                *seek,
                "-i", input_path,
                "-vn",
                "-acodec", "pcm_s16le",
                "-ar", "16000",
                "-ac", "1",
                output_path
            ]
            res_fb = subprocess.run(fallback_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if res_fb.returncode == 0 and os.path.exists(output_path):
                return True
            print(f"FFmpeg audio extraction note: {res.stderr}")
            return False
    except Exception as e:
        print(f"Audio extraction exception: {e}")
        return False


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_AUDIO_STREAM_RE = re.compile(r"Stream #\d+:\d+.*?: Audio:")


def probe_media(input_path: str) -> Tuple[int, bool]:
    """
    Returns (duration_seconds, has_audio_stream) by parsing `ffmpeg -i` output,
    since the bundled static FFmpeg ships without ffprobe.
    """
    try:
        res = subprocess.run(
            [get_ffmpeg_path(), "-hide_banner", "-i", input_path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace"
        )
    except Exception as e:
        print(f"Media probe exception: {e}")
        return 0, False

    duration = 0
    match = _DURATION_RE.search(res.stderr)
    if match:
        hours, minutes, seconds = match.groups()
        duration = int(round(int(hours) * 3600 + int(minutes) * 60 + float(seconds)))
    return duration, bool(_AUDIO_STREAM_RE.search(res.stderr))


def convert_to_mp3(input_path: str, output_path: str, bitrate: str = "128k", mono: bool = False) -> bool:
    """
    Converts any audio/video file (MP4, MOV, WEBM, ...) to an MP3 of its first
    audio track. Video streams are dropped.
    """
    cmd = [
        get_ffmpeg_path(),
        "-y",
        "-i", input_path,
        "-vn",
        "-map", "0:a:0",
        *(["-ac", "1"] if mono else []),
        "-acodec", "libmp3lame",
        "-b:a", bitrate,
        output_path
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
    except Exception as e:
        print(f"MP3 conversion exception: {e}")
        return False
    if res.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 0:
        print(f"✅ FFmpeg converted to MP3: {output_path}")
        return True
    print(f"FFmpeg MP3 conversion note: {res.stderr[-2000:]}")
    return False


def to_wav16k(input_path: str, output_path: str) -> bool:
    """16kHz mono WAV without any filtering, for short spoken questions. The
    browser already removed noise; denoising again (and loudnorm on a 3 second
    clip) blurs exactly the consonants an accent makes hard to hear."""
    cmd = [get_ffmpeg_path(), "-y", "-i", input_path, "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
           output_path]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return res.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 44
