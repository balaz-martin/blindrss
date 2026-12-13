"""Text-to-speech engines for reading articles aloud (F5).

Every engine turns a piece of text into an audio file (WAV or MP3) that the
reader (gui/speech_reader.py) plays through VLC. Engines:

- ``sapi``   Windows voices (SAPI 5 and OneCore, e.g. "Microsoft Jakub"), offline.
- ``edge``   Microsoft Edge online neural voices (free, no key; uses the ``edge-tts`` package).
- ``azure``  Microsoft Azure Speech (key + region).
- ``google`` Google Cloud Text-to-Speech (API key).
- ``gemini`` Google Gemini TTS models (API key).
- ``openai`` OpenAI speech API (API key).

Voice parameters are engine-neutral: ``rate`` (-50..+200 %, 0 = normal speed),
``pitch`` (-50..+50 %) and ``volume`` (0..100). Engines map them to their own
units; engines without native support get rate/volume applied at playback
(``Engine.native_rate`` / ``native_volume``).

Settings live in config.json under ``"tts"``; API keys are DPAPI-encrypted.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import math
import os
import re
import sys
import tempfile
import threading
import wave
from dataclasses import dataclass
from xml.sax.saxutils import escape as xml_escape

import requests

from core.utils import HEADERS

log = logging.getLogger(__name__)

RATE_MIN, RATE_MAX = -50, 200
PITCH_MIN, PITCH_MAX = -50, 50
HTTP_TIMEOUT = (15, 120)

DEFAULT_TTS_CONFIG = {
    "engine": "sapi",
    "rate": 0,
    "pitch": 0,
    "volume": 100,
    "voices": {},  # engine id -> voice id
    "azure_key": "",
    "azure_region": "westeurope",
    "google_key": "",
    "gemini_key": "",
    "gemini_model": "gemini-2.5-flash-preview-tts",
    "openai_key": "",
    "openai_model": "gpt-4o-mini-tts",
    "instructions": "",
    # Reading behaviour
    "paragraph_pause_ms": 0,   # silence after each paragraph
    "read_metadata": False,    # also read the date and author lines
    "continue_next": False,    # after an article, go on with the next one
    "voice_language": "",      # voice list filter: "" = UI language, "*" = all, else e.g. "cs"
}

PARAGRAPH_PAUSE_MAX_MS = 5000

SECRET_KEYS = ("azure_key", "google_key", "gemini_key", "openai_key")

GEMINI_MODELS = ["gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"]
GEMINI_VOICES = [
    "Kore", "Puck", "Charon", "Zephyr", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe",
    "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina", "Erinome", "Algenib", "Rasalgethi",
    "Laomedeia", "Achernar", "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird",
    "Zubenelgenubi", "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat",
]
OPENAI_MODELS = ["gpt-4o-mini-tts", "tts-1", "tts-1-hd"]
OPENAI_VOICES = ["alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse",
                 "marin", "cedar"]


class TTSError(Exception):
    """A user-facing synthesis error (missing key, HTTP error, no voice...)."""


@dataclass
class Voice:
    id: str
    name: str
    language: str = ""  # e.g. "cs-CZ"

    @property
    def label(self) -> str:
        return f"{self.name} ({self.language})" if self.language else self.name


@dataclass
class VoiceParams:
    rate: int = 0
    pitch: int = 0
    volume: int = 100

    def clamped(self) -> "VoiceParams":
        return VoiceParams(
            rate=max(RATE_MIN, min(RATE_MAX, int(self.rate))),
            pitch=max(PITCH_MIN, min(PITCH_MAX, int(self.pitch))),
            volume=max(0, min(100, int(self.volume))),
        )

    @property
    def speed(self) -> float:
        return 1.0 + self.clamped().rate / 100.0


# --------------------------------------------------------------------------- secrets

def protect_secret(value: str) -> str:
    if not value:
        return ""
    if value.startswith(("dpapi:", "plain:")):
        return value
    from core import site_accounts

    encoding, text = site_accounts.protect_bytes(value.encode("utf-8"))
    return f"{encoding}:{text}"


def reveal_secret(value: str) -> str:
    value = str(value or "")
    if ":" not in value:
        return value
    encoding, _sep, text = value.partition(":")
    if encoding not in ("dpapi", "plain"):
        return value
    try:
        from core import site_accounts

        return site_accounts.unprotect_bytes(encoding, text).decode("utf-8")
    except Exception:
        log.warning("Could not decrypt a stored TTS API key")
        return ""


def load_settings(config_manager) -> dict:
    """Merged TTS settings with decrypted keys (falls back to the translation API keys)."""
    raw = config_manager.get("tts", {}) or {}
    s = dict(DEFAULT_TTS_CONFIG)
    s.update({k: v for k, v in raw.items() if k in DEFAULT_TTS_CONFIG})
    s["voices"] = dict(raw.get("voices") or {})
    for k in SECRET_KEYS:
        s[k] = reveal_secret(s.get(k, ""))
    if not s["gemini_key"]:
        s["gemini_key"] = str(config_manager.get("translation_gemini_api_key", "") or "")
    if not s["openai_key"]:
        s["openai_key"] = str(config_manager.get("translation_openai_api_key", "") or "")
    return s


def save_settings(config_manager, settings: dict) -> None:
    out = {k: settings.get(k, v) for k, v in DEFAULT_TTS_CONFIG.items()}
    out["voices"] = dict(settings.get("voices") or {})
    # Keys borrowed from the Translate settings stay there (not copied).
    shared = {
        "gemini_key": str(config_manager.get("translation_gemini_api_key", "") or ""),
        "openai_key": str(config_manager.get("translation_openai_api_key", "") or ""),
    }
    for k in SECRET_KEYS:
        value = str(settings.get(k) or "").strip()
        if value and value == shared.get(k):
            value = ""
        out[k] = protect_secret(value)
    config_manager.set("tts", out)


def playback_pitch_semitones(pitch_pct: int) -> float:
    """Pitch shift applied by VLC for engines without native pitch (+-50 % -> +-6 semitones)."""
    pitch_pct = max(PITCH_MIN, min(PITCH_MAX, int(pitch_pct)))
    return round(pitch_pct * 0.12, 2)


def voice_language_filter(setting: str, ui_language: str) -> str:
    """Language prefix to filter voices by ("" = no filter)."""
    setting = str(setting or "").strip().lower()
    if setting == "*":
        return ""
    return setting or str(ui_language or "").lower()


def filter_voices(voices: list["Voice"], language: str) -> list["Voice"]:
    """Voices whose language starts with ``language``; all voices when none match or no filter."""
    language = str(language or "").lower()
    if not language:
        return list(voices)
    matched = [v for v in voices if v.language.lower().startswith(language)]
    unknown = [v for v in voices if not v.language]
    return matched + unknown if matched else list(voices)


def voice_languages(voices: list["Voice"]) -> list[str]:
    return sorted({v.language.split("-")[0].lower() for v in voices if v.language})


def params_from_settings(settings: dict) -> VoiceParams:
    return VoiceParams(settings.get("rate", 0), settings.get("pitch", 0), settings.get("volume", 100)).clamped()


# --------------------------------------------------------------------------- text

_URL_RE = re.compile(r"https?://\S+")


def clean_text(text: str) -> str:
    text = _URL_RE.sub("", str(text or ""))
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def split_text(text: str, max_chars: int, first_max: int = 350) -> list[str]:
    """Split into chunks at paragraph/sentence boundaries. The first chunk is short so speech starts fast."""
    return [t for t, _end in split_text_marked(text, max_chars, first_max)]


def split_text_marked(text: str, max_chars: int, first_max: int = 350,
                      paragraph_chunks: bool = False) -> list[tuple[str, bool]]:
    """Like split_text, returning (chunk, ends_paragraph) pairs.

    With ``paragraph_chunks`` every paragraph ends a chunk, so a pause can follow it.
    """
    text = clean_text(text)
    if not text:
        return []
    pieces: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        sentences = re.split(r"(?<=[.!?…])\s+", para.replace("\n", " "))
        for s in sentences:
            s = s.strip()
            while len(s) > max_chars:  # very long sentence: cut at a space
                cut = s.rfind(" ", 0, max_chars)
                cut = cut if cut > max_chars // 2 else max_chars
                pieces.append(s[:cut].strip())
                s = s[cut:].strip()
            if s:
                pieces.append(s)
        pieces.append("\n")  # paragraph marker

    chunks: list[tuple[str, bool]] = []
    cur = ""
    for p in pieces:
        limit = first_max if not chunks else max_chars
        if p == "\n":
            if cur and (paragraph_chunks or len(cur) >= limit // 2):
                chunks.append((cur.strip(), True))
                cur = ""
            elif cur:
                cur += "\n"
            continue
        sep = " " if cur and not cur.endswith("\n") else ""
        if cur and len(cur) + len(sep) + len(p) > limit:
            chunks.append((cur.strip(), False))
            cur = p
        else:
            cur += sep + p
    if cur.strip():
        chunks.append((cur.strip(), True))
    return chunks


def pcm_to_wav(pcm: bytes, rate: int = 24000, channels: int = 1, width: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _pct(value: int) -> str:
    return f"{int(value):+d}%"


def _http_error(resp, service: str) -> TTSError:
    detail = ""
    try:
        data = resp.json()
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            detail = str(err.get("message") or "")
        elif err:
            detail = str(err)
    except Exception:
        detail = (resp.text or "")[:200]
    return TTSError(f"{service}: HTTP {resp.status_code} {detail}".strip())


def _post(url: str, service: str, **kwargs):
    headers = {"User-Agent": HEADERS["User-Agent"]}
    headers.update(kwargs.pop("headers", {}) or {})
    try:
        resp = requests.post(url, headers=headers, timeout=HTTP_TIMEOUT, **kwargs)
    except requests.RequestException as e:
        raise TTSError(f"{service}: {e}") from e
    if resp.status_code >= 400:
        raise _http_error(resp, service)
    return resp


def _get(url: str, service: str, **kwargs):
    headers = {"User-Agent": HEADERS["User-Agent"]}
    headers.update(kwargs.pop("headers", {}) or {})
    try:
        resp = requests.get(url, headers=headers, timeout=HTTP_TIMEOUT, **kwargs)
    except requests.RequestException as e:
        raise TTSError(f"{service}: {e}") from e
    if resp.status_code >= 400:
        raise _http_error(resp, service)
    return resp


# --------------------------------------------------------------------------- engines

class Engine:
    id = ""
    name = ""
    max_chars = 2000
    native_rate = True
    native_volume = True
    native_pitch = True
    needs_key = ""  # settings key holding the API key, if any
    online = True
    extension = ".mp3"

    def __init__(self, settings: dict):
        self.settings = settings

    def key(self) -> str:
        k = str(self.settings.get(self.needs_key) or "").strip() if self.needs_key else ""
        if self.needs_key and not k:
            raise TTSError(f"{self.name}: missing API key")
        return k

    def list_voices(self) -> list[Voice]:
        raise NotImplementedError

    def synthesize(self, text: str, voice: str, params: VoiceParams) -> bytes:
        raise NotImplementedError

    def default_voice(self, voices: list[Voice], language: str) -> str:
        lang = (language or "").lower()
        for v in voices:
            if v.language.lower().startswith(lang):
                return v.id
        return voices[0].id if voices else ""


class SapiEngine(Engine):
    id = "sapi"
    name = "Windows (SAPI 5 / OneCore)"
    max_chars = 1500
    online = False
    extension = ".wav"

    _CATEGORIES = (
        r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices",
        r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices",
    )
    _LCID = {0x405: "cs-CZ", 0x41B: "sk-SK", 0x409: "en-US", 0x809: "en-GB", 0x407: "de-DE", 0x415: "pl-PL"}

    @staticmethod
    def _com():
        if not sys.platform.startswith("win"):
            raise TTSError("Windows voices are only available on Windows")
        import comtypes
        import comtypes.client as cc

        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass  # already initialized on this thread
        return cc

    def _language(self, token) -> str:
        try:
            raw = str(token.GetAttribute("Language") or "").split(";")[0]
            lcid = int(raw, 16)
            return self._LCID.get(lcid, "")
        except Exception:
            return ""

    def list_voices(self) -> list[Voice]:
        cc = self._com()
        voices: list[Voice] = []
        seen: set[str] = set()
        for cat_id in self._CATEGORIES:
            try:
                cat = cc.CreateObject("SAPI.SpObjectTokenCategory", dynamic=True)
                cat.SetId(cat_id, False)
                tokens = cat.EnumerateTokens()
            except Exception:
                continue
            for i in range(tokens.Count):
                tok = tokens.Item(i)
                try:
                    name = str(tok.GetDescription(0))
                except Exception:
                    continue
                if name in seen:
                    continue
                seen.add(name)
                voices.append(Voice(id=str(tok.Id), name=name, language=self._language(tok)))
        return voices

    def synthesize(self, text: str, voice: str, params: VoiceParams) -> bytes:
        cc = self._com()
        p = params.clamped()
        sp = cc.CreateObject("SAPI.SpVoice", dynamic=True)
        if voice:
            try:
                tok = cc.CreateObject("SAPI.SpObjectToken", dynamic=True)
                tok.SetId(voice, "", False)
                sp.Voice = tok
            except Exception as e:
                raise TTSError(f"Windows voice not available: {e}") from e
        # SAPI rate -10..10 is roughly 3x slower..3x faster.
        sp.Rate = max(-10, min(10, round(10 * math.log(max(p.speed, 0.1)) / math.log(3))))
        sp.Volume = p.volume
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            stream = cc.CreateObject("SAPI.SpFileStream", dynamic=True)
            fmt = cc.CreateObject("SAPI.SpAudioFormat", dynamic=True)
            fmt.Type = 22  # SAFT22kHz16BitMono
            stream.Format = fmt
            stream.Open(path, 3, False)  # SSFMCreateForWrite
            sp.AudioOutputStream = stream
            pitch = max(-10, min(10, round(p.pitch / 5)))
            xml = f'<pitch absmiddle="{pitch}">{xml_escape(text)}</pitch>'
            sp.Speak(xml, 8)  # SVSFIsXML, synchronous
            stream.Close()
            with open(path, "rb") as f:
                return f.read()
        finally:
            try:
                os.remove(path)
            except OSError:
                pass


class EdgeEngine(Engine):
    id = "edge"
    name = "Microsoft Edge (online, free)"
    # The service synthesizes only ~7x faster than real time: shorter chunks keep the next
    # one ready before the previous one ends (1000 chars ~ 20 s to synthesize, ~65 s of speech).
    max_chars = 1000

    def list_voices(self) -> list[Voice]:
        try:
            import edge_tts
        except ImportError as e:
            raise TTSError("The edge-tts package is not installed") from e
        try:
            data = asyncio.run(edge_tts.list_voices())
        except Exception as e:
            raise TTSError(f"Microsoft Edge: {e}") from e
        voices = [
            Voice(id=d["ShortName"], name=d.get("FriendlyName") or d["ShortName"], language=d.get("Locale", ""))
            for d in data
        ]
        return sorted(voices, key=lambda v: (v.language, v.name))

    def synthesize(self, text: str, voice: str, params: VoiceParams) -> bytes:
        try:
            import edge_tts
        except ImportError as e:
            raise TTSError("The edge-tts package is not installed") from e
        p = params.clamped()
        voice = voice or "cs-CZ-AntoninNeural"

        async def run() -> bytes:
            comm = edge_tts.Communicate(
                text, voice, rate=_pct(p.rate), pitch=f"{p.pitch:+d}Hz", volume=_pct(p.volume - 100)
            )
            out = bytearray()
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    out.extend(chunk["data"])
            return bytes(out)

        try:
            audio = asyncio.run(run())
        except Exception as e:
            raise TTSError(f"Microsoft Edge: {e}") from e
        if not audio:
            raise TTSError("Microsoft Edge: no audio received")
        return audio


class AzureEngine(Engine):
    id = "azure"
    name = "Microsoft Azure Speech"
    max_chars = 3000
    needs_key = "azure_key"

    def _base(self) -> str:
        region = re.sub(r"[^a-z0-9]", "", str(self.settings.get("azure_region") or "").lower())
        if not region:
            raise TTSError(f"{self.name}: missing region")
        return f"https://{region}.tts.speech.microsoft.com/cognitiveservices"

    def list_voices(self) -> list[Voice]:
        resp = _get(self._base() + "/voices/list", self.name, headers={"Ocp-Apim-Subscription-Key": self.key()})
        voices = [Voice(id=d["ShortName"], name=d.get("DisplayName") or d["ShortName"], language=d.get("Locale", ""))
                  for d in resp.json()]
        return sorted(voices, key=lambda v: (v.language, v.name))

    def synthesize(self, text: str, voice: str, params: VoiceParams) -> bytes:
        p = params.clamped()
        voice = voice or "cs-CZ-AntoninNeural"
        lang = "-".join(voice.split("-")[:2]) or "cs-CZ"
        ssml = (
            f"<speak version='1.0' xml:lang='{lang}'><voice name='{xml_escape(voice)}'>"
            f"<prosody rate='{_pct(p.rate)}' pitch='{_pct(p.pitch)}' volume='{p.volume}'>"
            f"{xml_escape(text)}</prosody></voice></speak>"
        )
        resp = _post(
            self._base() + "/v1",
            self.name,
            headers={
                "Ocp-Apim-Subscription-Key": self.key(),
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
            },
            data=ssml.encode("utf-8"),
        )
        return resp.content


class GoogleEngine(Engine):
    id = "google"
    name = "Google Cloud Text-to-Speech"
    max_chars = 1500  # API limit is 5000 bytes
    needs_key = "google_key"
    _BASE = "https://texttospeech.googleapis.com/v1"

    def list_voices(self) -> list[Voice]:
        resp = _get(self._BASE + "/voices", self.name, headers={"X-Goog-Api-Key": self.key()})
        voices = []
        for d in resp.json().get("voices") or []:
            langs = d.get("languageCodes") or [""]
            voices.append(Voice(id=d["name"], name=d["name"], language=langs[0]))
        return sorted(voices, key=lambda v: (v.language, v.name))

    def synthesize(self, text: str, voice: str, params: VoiceParams) -> bytes:
        p = params.clamped()
        voice = voice or "cs-CZ-Wavenet-B"
        lang = "-".join(voice.split("-")[:2])
        audio_config = {"audioEncoding": "MP3", "speakingRate": round(p.speed, 2)}
        if p.pitch:
            audio_config["pitch"] = round(p.pitch * 0.4, 1)  # semitones, -20..20
        if p.volume < 100:
            audio_config["volumeGainDb"] = round(max(-96.0, 20 * math.log10(max(p.volume, 1) / 100)), 1)
        body = {"input": {"text": text}, "voice": {"languageCode": lang, "name": voice}, "audioConfig": audio_config}
        resp = _post(self._BASE + "/text:synthesize", self.name, headers={"X-Goog-Api-Key": self.key()}, json=body)
        content = resp.json().get("audioContent")
        if not content:
            raise TTSError(f"{self.name}: no audio received")
        return base64.b64decode(content)


class GeminiEngine(Engine):
    id = "gemini"
    name = "Google Gemini"
    max_chars = 1500
    needs_key = "gemini_key"
    native_rate = False
    native_volume = False
    native_pitch = False
    extension = ".wav"
    _URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def list_voices(self) -> list[Voice]:
        return [Voice(id=v, name=v) for v in GEMINI_VOICES]

    def default_voice(self, voices, language):
        return "Kore"

    def synthesize(self, text: str, voice: str, params: VoiceParams) -> bytes:
        model = re.sub(r"[^A-Za-z0-9.\-_]", "", str(self.settings.get("gemini_model") or GEMINI_MODELS[0]))
        style = str(self.settings.get("instructions") or "").strip()
        prompt = f"{style}:\n\n{text}" if style else f"Read aloud exactly as written:\n\n{text}"
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice or "Kore"}}},
            },
        }
        resp = _post(self._URL.format(model=model), self.name, headers={"x-goog-api-key": self.key()}, json=body)
        try:
            part = resp.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise TTSError(f"{self.name}: no audio in the response") from e
        pcm = base64.b64decode(part.get("data") or "")
        rate = 24000
        m = re.search(r"rate=(\d+)", str(part.get("mimeType") or ""))
        if m:
            rate = int(m.group(1))
        return pcm_to_wav(pcm, rate=rate)


class OpenAIEngine(Engine):
    id = "openai"
    name = "OpenAI"
    max_chars = 3000
    needs_key = "openai_key"
    native_rate = False
    native_volume = False
    native_pitch = False
    _URL = "https://api.openai.com/v1/audio/speech"

    def list_voices(self) -> list[Voice]:
        return [Voice(id=v, name=v) for v in OPENAI_VOICES]

    def default_voice(self, voices, language):
        return "alloy"

    def synthesize(self, text: str, voice: str, params: VoiceParams) -> bytes:
        model = str(self.settings.get("openai_model") or OPENAI_MODELS[0]).strip()
        body = {"model": model, "input": text, "voice": voice or "alloy", "response_format": "mp3"}
        style = str(self.settings.get("instructions") or "").strip()
        if style and not model.startswith("tts-1"):
            body["instructions"] = style
        resp = _post(self._URL, self.name, headers={"Authorization": f"Bearer {self.key()}"}, json=body)
        return resp.content


ENGINES: dict[str, type[Engine]] = {
    cls.id: cls for cls in (SapiEngine, EdgeEngine, AzureEngine, GoogleEngine, GeminiEngine, OpenAIEngine)
}


def create_engine(settings: dict) -> Engine:
    cls = ENGINES.get(str(settings.get("engine") or ""), SapiEngine)
    return cls(settings)


_voice_cache: dict[tuple, list[Voice]] = {}
_voice_cache_lock = threading.Lock()


def list_voices_cached(engine: Engine, refresh: bool = False) -> list[Voice]:
    key = (engine.id, engine.settings.get(engine.needs_key) if engine.needs_key else "",
           engine.settings.get("azure_region") if engine.id == "azure" else "")
    with _voice_cache_lock:
        if not refresh and key in _voice_cache:
            return list(_voice_cache[key])
    voices = engine.list_voices()
    with _voice_cache_lock:
        _voice_cache[key] = list(voices)
    return voices


def resolve_voice(engine: Engine, settings: dict, language: str) -> str:
    voice = str((settings.get("voices") or {}).get(engine.id) or "")
    if voice:
        return voice
    try:
        return engine.default_voice(list_voices_cached(engine), language)
    except Exception:
        return ""
