"""Voice samples to compare by ear: the same new-style lines read by each free candidate voice: Edge voices
(with slower speed and pauses between sentences) and an open CPU model (tools/tts_trial.py, run by the workflow). No AI requests.

    python -m pipeline.voice_samples      -> output/voice_samples/*.mp3

Pick the best file and set repository variables TTS_VOICE / TTS_RATE to its voice and speed.
"""
from __future__ import annotations

import asyncio
import logging
import subprocess
from pathlib import Path

from . import config
from .voice import normalize_tts

log = logging.getLogger("pipeline.voice_samples")

# Lines from the 7 Dec grey-hair script, as the voice got them (English words written in Hindi letters).
OLD = ("जैसे पहले बताया था, मेलेनिन सिर्फ एनाजेन फेज में बनती है, और यहाँ चूहे टेलोजेन फेज में थे, इसलिए "
       "पिगमेंटेशन पॉसिबल ही नहीं। अगर तुम्हें ग्रे हेयर की चिंता है, तो डर्मेटोलॉजिस्ट से मिलके प्रॉपर "
       "डायग्नोसिस और सेफ ट्रीटमेंट प्लान ले लो।")
# The same facts in the new spoken style: short sentences, everyday words, English kept in English letters.
NEW = ("अब twist सुनो। बाल को color देने वाला pigment, यानी melanin, सिर्फ growing phase में बनता है। और "
       "experiment वाले चूहे उस phase में थे ही नहीं। मतलब, result कुछ भी हो, grey hair वाला सवाल वहीं का वहीं। "
       "तो अगर सफ़ेद बाल जल्दी आ रहे हैं, सीधा dermatologist के पास जाओ। सही test, सही treatment।")

# Three scenes the way a video joins them: each scene spoken separately, then a short gap.
SCENES_LATIN = [
    "अब twist सुनो। बाल को color देने वाला pigment, यानी melanin, सिर्फ growing phase में बनता है।",
    "और experiment वाले चूहे उस phase में थे ही नहीं। मतलब, result कुछ भी हो, grey hair वाला सवाल वहीं का वहीं।",
    "तो अगर सफ़ेद बाल जल्दी आ रहे हैं, सीधा dermatologist के पास जाओ। सही test, सही treatment।",
]
# Same lines with the English words written in Hindi letters, so the voice never switches language mid-sentence.
SCENES_DEV = [
    "अब ट्विस्ट सुनो। बाल को कलर देने वाला पिगमेंट, यानी मेलानिन, सिर्फ ग्रोइंग फेज़ में बनता है।",
    "और एक्सपेरिमेंट वाले चूहे उस फेज़ में थे ही नहीं। मतलब, रिज़ल्ट कुछ भी हो, ग्रे हेयर वाला सवाल वहीं का वहीं।",
    "तो अगर सफ़ेद बाल जल्दी आ रहे हैं, सीधा डर्मेटोलॉजिस्ट के पास जाओ। सही टेस्ट, सही ट्रीटमेंट।",
]
VOICE, RATE = "hi-IN-MadhurNeural", "+15%"
VARIANTS = [  # (file name, scenes, flow punctuation on?, gap between scenes)
    ("A_before_english_letters", SCENES_LATIN, False, 0.35),
    ("B_flow_english_letters", SCENES_LATIN, True, 0.2),
    ("C_flow_hindi_letters", SCENES_DEV, True, 0.2),
]


# How to write a word so the voice says it right ("Run workflow" with voice_samples on and the topic "spelling").
# Sj heard "ज़हर" as "zhr" on 28 Dec. One file: the number is spoken first, then the same line with each spelling.
SPELLINGS = [("ज़हर", "ज़हरीला"), ("ज़ेहर", "ज़ेहरीला"), ("जहर", "जहरीला"), ("ज़हेर", "ज़हेरीला"), ("ज़ैहर", "ज़ैहरीला")]
SPELLING_LINE = "ये तुम्हारे body का {0} है। {0}! पैर के रास्ते! यानी साफ पानी भी {1} निकला?"


async def _say(text: str, voice: str, rate: str, pitch: str, path: Path) -> None:
    import edge_tts

    for wait in (5, 20, 60, 120, 0):  # the free voice service refuses a call now and then
        try:
            return await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(path))
        except Exception as exc:  # noqa: BLE001
            if not wait:
                raise
            print(f"voice service: {exc}; trying again in {wait}s")
            await asyncio.sleep(wait)


def _join(parts: list[Path], pause: float, out: Path) -> None:
    """Concatenate sentence clips with a short silence between them (Edge ignores custom SSML breaks)."""
    inputs, filters = [], []
    for i, p in enumerate(parts):
        inputs += ["-i", str(p)]
        filters.append(f"[{i}:a]aresample=24000,aformat=channel_layouts=mono,apad=pad_dur={pause}[a{i}]")
    chain = ";".join(filters) + ";" + "".join(f"[a{i}]" for i in range(len(parts))) + \
        f"concat=n={len(parts)}:v=0:a=1[out]"
    subprocess.run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", chain, "-map", "[out]",
                    "-b:a", "96k", str(out)], check=True)


def _variant(name: str, scenes: list[str], flow: bool, gap: float, out: Path) -> None:
    from .tts import _trim
    from .voice import _strip_symbols, flow_punctuation, spoken_words

    parts = []
    for i, text in enumerate(scenes):
        text = spoken_words(_strip_symbols(text))
        if flow:
            text = flow_punctuation(text)
        raw = out / f"_{name}_{i}.mp3"
        asyncio.run(_say(text, VOICE, RATE, "+0Hz", raw))
        parts.append(_trim(raw, out / f"_{name}_{i}.wav"))
    _join(parts, gap, out / f"{name}.mp3")
    for p in out.glob(f"_{name}_*"):
        p.unlink()


def spelling_test(out: Path) -> None:
    from .tts import _trim

    parts = []
    for i, words in enumerate(SPELLINGS, 1):
        for kind, text in (("n", f"Number {i}।"), ("s", SPELLING_LINE.format(*words))):
            raw = out / f"_{i}{kind}.mp3"
            asyncio.run(_say(text, config.TTS_VOICE, config.TTS_RATE, "+0Hz", raw))
            parts.append(_trim(raw, out / f"_{i}{kind}.wav", tight=True))
    _join(parts, 0.5, out / "spelling_test.mp3")
    for p in out.glob("_*"):
        p.unlink()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    out = config.OUTPUT_DIR / "voice_samples"
    out.mkdir(parents=True, exist_ok=True)
    if (config.TOPIC_OVERRIDE or "").lower() == "spelling":
        spelling_test(out)
        return 0
    text = normalize_tts(NEW)
    made = 0
    for name, scenes, flow, gap in VARIANTS:
        try:
            _variant(name, scenes, flow, gap, out)
            made += 1
            log.info("Made %s", name)
        except Exception as exc:  # noqa: BLE001 - one failed variant shouldn't stop the rest
            log.warning("%s failed: %s", name, exc)
    (out / "text.txt").write_text(text, encoding="utf-8")  # the open-model trials read the same lines
    return 0 if made else 1


if __name__ == "__main__":
    raise SystemExit(main())
