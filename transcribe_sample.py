from pathlib import Path
import wave
import numpy as np
from faster_whisper import WhisperModel

audio = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\downloads\douyin_audio\7374696816656403766.wav")
output = audio.with_suffix(".txt")
model = WhisperModel("small", device="cpu", compute_type="int8")
with wave.open(str(audio), "rb") as wav:
    samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
segments, info = model.transcribe(samples, language="zh", vad_filter=True)
text = "\n".join(segment.text.strip() for segment in segments if segment.text.strip())
output.write_text(text + "\n", encoding="utf-8")
print(f"language={info.language}; probability={info.language_probability:.3f}; chars={len(text)}; output={output}")
