"""All settings come from environment variables (GitHub secrets / workflow env)."""
import os
import time
from pathlib import Path


def env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def env_bool(name: str, default: bool) -> bool:
    value = env(name)
    if value is None:
        return default
    return value.lower() in ("1", "true", "yes", "on")


ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = Path(env("OUTPUT_DIR", str(ROOT / "output")))
DATA_DIR = ROOT / "data"
# Video format: "myth" (myth-busting, the default), "whatif" ("Kya hota agar...", alternate history) or
# "whatif_en" (English "What If You..." series: the viewer is the main character, fast paced, own topics).
# Each format keeps its own topic list and history so the series run side by side.
FORMAT = (env("VIDEO_FORMAT", "myth") or "myth").lower()
if FORMAT not in ("myth", "whatif", "whatif_en"):
    raise ValueError(f"VIDEO_FORMAT must be 'myth', 'whatif' or 'whatif_en', not {FORMAT!r}")
LANG = "en" if FORMAT == "whatif_en" else "hi"  # "hi" = Hinglish (the original channel)


def lang() -> str:
    """Language of the current format, read at call time (tests switch FORMAT on the fly)."""
    return "en" if FORMAT == "whatif_en" else "hi"


_SUFFIX = {"myth": "", "whatif": "_whatif", "whatif_en": "_whatif_en"}[FORMAT]
HISTORY_FILE = DATA_DIR / f"history{_SUFFIX}.json"
FAILED_TOPICS_FILE = DATA_DIR / f"failed_topics{_SUFFIX}.json"
MAX_TOPIC_FAILURES = int(env("MAX_TOPIC_FAILURES", "2"))
TOPICS_FILE = ROOT / f"topics{_SUFFIX}.txt"
MUSIC_DIR = ROOT / "assets" / "music"

# Channel identity
# The YouTube channel both series are uploaded to (used in descriptions and hashtags).
YT_CHANNEL = env("YT_CHANNEL", "Kya Sach Me?")
YT_HANDLE = env("YT_HANDLE", "@KyaSachMeBunty")
# Verdict badge (MYTH / SACH / SHAYAD...) on the thumbnail. Off by default: the title asks "real or fake?", so a
# badge that already answers it leaves no reason to click (Dec 2026 stats: 0.95% click rate on 211 impressions).
THUMB_VERDICT = env_bool("THUMB_VERDICT", False)
if LANG == "en":
    # Set EN_YT_CHANNEL / EN_YT_HANDLE if the English videos go on their own channel.
    YT_CHANNEL = env("EN_YT_CHANNEL", YT_CHANNEL)
    YT_HANDLE = env("EN_YT_HANDLE", YT_HANDLE)
if FORMAT == "whatif_en":
    CHANNEL_NAME = env("EN_CHANNEL_NAME", "What If")
    NICHE = env(
        "EN_CHANNEL_NICHE",
        "fast-paced 'What If You...' stories: the viewer is the main character of a strange scenario (body, mind, "
        "science, superpowers, space, animals, money, everyday life, history) and the video follows what really "
        "would happen, step by step through time, grounded in real science and facts",
    )
elif FORMAT == "whatif":
    CHANNEL_NAME = env("WHATIF_CHANNEL_NAME", "Kya Hota Agar")
    NICHE = env(
        "WHATIF_CHANNEL_NICHE",
        "alternate history: 'what if' stories about turning points in Indian and world history, told accurately "
        "about what really happened and then imagining, carefully and plausibly, how things could have gone",
    )
else:
    CHANNEL_NAME = env("CHANNEL_NAME", "Kya Sach Me?")
    NICHE = env(
        "CHANNEL_NICHE",
        "busting popular myths and testing viral strategies, life hacks, money tricks, "
        "health claims and internet trends that Indians see on social media, and saying honestly "
        "whether they are legit, partly true, or fake",
    )


# Video
TARGET_MINUTES = float(env("EN_TARGET_MINUTES", "8") if LANG == "en" else env("TARGET_MINUTES", "9"))
WIDTH, HEIGHT = 1920, 1080
FPS = int(env("FPS", "25"))

# Voice (Microsoft Edge neural voices, free, no key)
if LANG == "en":
    TTS_VOICE = env("EN_TTS_VOICE", "en-US-AndrewNeural")
    TTS_RATE = env("EN_TTS_RATE", "+8%")  # English neural voices already speak fast; a little faster still
    TTS_FALLBACK_VOICE = env("EN_TTS_FALLBACK_VOICE", "en-US-GuyNeural")
else:
    TTS_VOICE = env("TTS_VOICE", "hi-IN-MadhurNeural")
    TTS_RATE = env("TTS_RATE", "+15%")  # 1.15x normal speed
    TTS_FALLBACK_VOICE = None
# Faster pace: each scene's picture is shown as two shots (wide, then a close-up of part of it), so the picture
# changes about every 4 seconds without needing more images. English only; the Hindi videos stay as they are.
SHOTS_PER_SCENE = int(env("EN_SHOTS_PER_SCENE", "2") if LANG == "en" else "1")

# Images
def image_style() -> str:
    """'cinematic' (realistic film-still pictures, the Hindi default since 18 Dec: stick figures read as a kids'
    channel) or 'stickman' (flat cartoons, the English series' look). Read at call time; IMAGE_STYLE overrides."""
    style = (env("IMAGE_STYLE") or ("stickman" if lang() == "en" else "cinematic")).lower()
    if style not in ("cinematic", "stickman"):
        raise ValueError(f"IMAGE_STYLE must be 'cinematic' or 'stickman', not {style!r}")
    return style


IMAGE_PROVIDERS = [p.strip() for p in env("IMAGE_PROVIDERS", "flux2,cloudflare,pollinations").split(",") if p.strip()]
POLLINATIONS_API_KEY = env("POLLINATIONS_API_KEY")
POLLINATIONS_MODEL = env("POLLINATIONS_MODEL", "flux")
CF_ACCOUNT_ID = env("CF_ACCOUNT_ID")
CF_API_TOKEN = env("CF_API_TOKEN")
IMAGE_DELAY_SECONDS = float(env("IMAGE_DELAY_SECONDS", "4"))
# Reject the video if more than this share of scenes had to use the drawn fallback image.
MAX_FALLBACK_IMAGE_SHARE = float(env("MAX_FALLBACK_IMAGE_SHARE", "0.15"))

# Fact check
FACTCHECK_REQUIRE_GROUNDING = env_bool("FACTCHECK_REQUIRE_GROUNDING", True)
FACTCHECK_MAX_REWRITES = int(env("FACTCHECK_MAX_REWRITES", "4"))
# Open the source pages and check what each number in the script measures there (numcheck.py).
FACTCHECK_OPEN_SOURCES = env_bool("FACTCHECK_OPEN_SOURCES", True)

# Run controls
DRY_RUN = env_bool("DRY_RUN", False)
TOPIC_OVERRIDE = env("TOPIC")
# Scheduled runs only make scripts from scripts/ (written.py). None waiting: the run ends without a video.
WRITTEN_ONLY = env_bool("WRITTEN_ONLY", False)
OFFLINE_TEST = env_bool("OFFLINE_TEST", False)  # no network: fake script, drawn images, silent audio

# The workflow stops the job after 150 minutes. Pictures, voice and video take about 30 more minutes after the fact
# check, so once this many minutes have passed since the start the fact check stops rewriting and takes its last
# resort (see factcheck.fact_check_loop). 17 Dec: slow free models used up the whole 150 minutes in the fact check.
STARTED = time.monotonic()
FACTCHECK_DEADLINE_MINUTES = float(env("FACTCHECK_DEADLINE_MINUTES", "95"))


def minutes_since_start() -> float:
    return (time.monotonic() - STARTED) / 60
