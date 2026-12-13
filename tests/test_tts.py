import base64
import io
import json
import sys
import wave

import pytest

from core import tts
from gui.speech_reader import article_text_for_reading


class FakeConfig:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


class FakeResp:
    def __init__(self, status=200, content=b"", payload=None):
        self.status_code = status
        self.content = content
        self._payload = payload
        self.text = json.dumps(payload) if payload is not None else ""

    def json(self):
        return self._payload


def test_split_text_short_first_chunk_and_limits():
    para = " ".join(f"Věta číslo {i} je tady." for i in range(200))
    text = "Titulek\n\n" + para + "\n\nDruhý odstavec."
    chunks = tts.split_text(text, max_chars=500, first_max=120)
    assert chunks[0].startswith("Titulek")
    assert len(chunks[0]) <= 120
    assert all(len(c) <= 500 for c in chunks)
    assert chunks[-1].endswith("Druhý odstavec.")
    joined = " ".join(chunks)
    assert "Věta číslo 199 je tady." in joined


def test_split_text_cuts_huge_sentence_and_drops_urls():
    text = "slovo " * 1000 + " https://example.com/x?y=1"
    chunks = tts.split_text(text, max_chars=300)
    assert all(len(c) <= 300 for c in chunks)
    assert not any("http" in c for c in chunks)
    assert tts.split_text("   \n\n ", 100) == []


def test_article_text_for_reading_skips_header_and_starts_at_cursor():
    content = ("Nadpis článku\nDatum: dnes\nAutor: X\nOdkaz: https://x\n" + "-" * 40 + "\n\n"
               "První odstavec.\nDruhý řádek.\nTřetí řádek.")
    assert article_text_for_reading(content) == "Nadpis článku\n\nPrvní odstavec.\nDruhý řádek.\nTřetí řádek."
    pos = content.index("řádek.") + 2  # inside "Druhý řádek."
    assert article_text_for_reading(content, pos) == "Druhý řádek.\nTřetí řádek."
    # cursor in the header reads the whole article
    assert article_text_for_reading(content, 3).startswith("Nadpis článku")
    assert article_text_for_reading("Jen text bez hlavičky") == "Jen text bez hlavičky"


def test_settings_roundtrip_encrypts_keys_and_borrows_translation_keys():
    cfg = FakeConfig({"translation_gemini_api_key": "gem-from-translate"})
    s = tts.load_settings(cfg)
    assert s["engine"] == "sapi" and s["volume"] == 100
    assert s["gemini_key"] == "gem-from-translate"

    s.update(engine="google", google_key="g-secret", rate=30, voices={"google": "cs-CZ-Wavenet-B"})
    tts.save_settings(cfg, s)
    stored = cfg.data["tts"]
    assert "g-secret" not in json.dumps(stored)
    assert stored["gemini_key"] == ""  # borrowed key is not copied
    again = tts.load_settings(cfg)
    assert again["google_key"] == "g-secret"
    assert again["engine"] == "google" and again["rate"] == 30
    assert again["voices"] == {"google": "cs-CZ-Wavenet-B"}


def test_params_are_clamped():
    p = tts.params_from_settings({"rate": 999, "pitch": -999, "volume": 300})
    assert (p.rate, p.pitch, p.volume) == (tts.RATE_MAX, tts.PITCH_MIN, 100)
    assert tts.VoiceParams(rate=-50).speed == 0.5


def test_missing_key_is_reported():
    with pytest.raises(tts.TTSError):
        tts.GoogleEngine({"google_key": ""}).synthesize("x", "", tts.VoiceParams())


def test_google_request(monkeypatch):
    seen = {}

    def fake_post(url, headers=None, timeout=None, json=None, **kw):
        seen.update(url=url, headers=headers, body=json, timeout=timeout)
        return FakeResp(payload={"audioContent": base64.b64encode(b"MP3").decode()})

    monkeypatch.setattr(tts.requests, "post", fake_post)
    audio = tts.GoogleEngine({"google_key": "k"}).synthesize(
        "Ahoj", "cs-CZ-Wavenet-B", tts.VoiceParams(rate=50, pitch=10, volume=50))
    assert audio == b"MP3"
    assert seen["headers"]["X-Goog-Api-Key"] == "k"
    assert seen["body"]["voice"] == {"languageCode": "cs-CZ", "name": "cs-CZ-Wavenet-B"}
    cfg = seen["body"]["audioConfig"]
    assert cfg["speakingRate"] == 1.5 and cfg["pitch"] == 4.0 and cfg["volumeGainDb"] < 0
    assert seen["timeout"]


def test_azure_request_escapes_text(monkeypatch):
    seen = {}

    def fake_post(url, headers=None, timeout=None, data=None, **kw):
        seen.update(url=url, headers=headers, data=data)
        return FakeResp(content=b"MP3")

    monkeypatch.setattr(tts.requests, "post", fake_post)
    eng = tts.AzureEngine({"azure_key": "k", "azure_region": "West Europe"})
    assert eng.synthesize("A & <b>", "cs-CZ-VlastaNeural", tts.VoiceParams(rate=20)) == b"MP3"
    assert seen["url"] == "https://westeurope.tts.speech.microsoft.com/cognitiveservices/v1"
    ssml = seen["data"].decode("utf-8")
    assert "A &amp; &lt;b&gt;" in ssml and "rate='+20%'" in ssml and "xml:lang='cs-CZ'" in ssml


def test_gemini_wraps_pcm_in_wav(monkeypatch):
    pcm = b"\x00\x01" * 2400
    seen = {}

    def fake_post(url, headers=None, timeout=None, json=None, **kw):
        seen.update(url=url, body=json, headers=headers)
        part = {"inlineData": {"mimeType": "audio/L16;codec=pcm;rate=24000", "data": base64.b64encode(pcm).decode()}}
        return FakeResp(payload={"candidates": [{"content": {"parts": [part]}}]})

    monkeypatch.setattr(tts.requests, "post", fake_post)
    eng = tts.GeminiEngine({"gemini_key": "k", "gemini_model": "gemini-2.5-flash-preview-tts",
                            "instructions": "Čti klidně"})
    audio = eng.synthesize("Text", "Puck", tts.VoiceParams())
    with wave.open(io.BytesIO(audio)) as w:
        assert w.getframerate() == 24000 and w.readframes(10_000) == pcm
    assert "gemini-2.5-flash-preview-tts:generateContent" in seen["url"]
    assert seen["body"]["contents"][0]["parts"][0]["text"].startswith("Čti klidně:")
    voice = seen["body"]["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]
    assert voice == {"voiceName": "Puck"}


def test_openai_request(monkeypatch):
    seen = {}

    def fake_post(url, headers=None, timeout=None, json=None, **kw):
        seen.update(headers=headers, body=json)
        return FakeResp(content=b"MP3")

    monkeypatch.setattr(tts.requests, "post", fake_post)
    eng = tts.OpenAIEngine({"openai_key": "sk", "openai_model": "tts-1", "instructions": "calm"})
    assert eng.synthesize("Hi", "nova", tts.VoiceParams()) == b"MP3"
    assert seen["headers"]["Authorization"] == "Bearer sk"
    assert seen["body"] == {"model": "tts-1", "input": "Hi", "voice": "nova", "response_format": "mp3"}


def test_http_error_message(monkeypatch):
    monkeypatch.setattr(tts.requests, "post",
                        lambda *a, **k: FakeResp(status=403, payload={"error": {"message": "API key not valid"}}))
    with pytest.raises(tts.TTSError, match="403 API key not valid"):
        tts.GoogleEngine({"google_key": "bad"}).synthesize("x", "", tts.VoiceParams())


def test_engine_registry_and_defaults():
    assert set(tts.ENGINES) == {"sapi", "edge", "azure", "google", "gemini", "openai"}
    assert isinstance(tts.create_engine({"engine": "nope"}), tts.SapiEngine)
    voices = [tts.Voice("a", "A", "en-US"), tts.Voice("b", "B", "cs-CZ")]
    assert tts.SapiEngine({}).default_voice(voices, "cs") == "b"
    assert tts.GeminiEngine({}).default_voice(voices, "cs") == "Kore"


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="Windows voices")
def test_sapi_synthesizes_wav():
    pytest.importorskip("comtypes")
    eng = tts.SapiEngine({})
    voices = eng.list_voices()
    if not voices:
        pytest.skip("no Windows voices installed")
    audio = eng.synthesize("Test & zkouška", voices[0].id, tts.VoiceParams(rate=50, pitch=10, volume=80))
    with wave.open(io.BytesIO(audio)) as w:
        assert w.getnframes() > 1000


def test_speech_slider_value_text_for_screen_readers():
    from core import i18n
    from gui.speech_reader import slider_value_text

    previous = i18n.get_language()
    i18n.set_language("en")
    try:
        assert slider_value_text("rate", 0) == "normal (0 %)"
        assert slider_value_text("rate", 20) == "+20 %"
        assert slider_value_text("pitch", -15) == "-15 %"
        assert slider_value_text("volume", 80) == "80 %"
        i18n.set_language("cs")
        assert slider_value_text("rate", 0) == "normální (0 %)"
    finally:
        i18n.set_language(previous)


def test_speech_slider_has_accessible_name_and_value():
    import wx
    from gui.speech_reader import _SliderAccessible

    app = wx.App(False) if not wx.GetApp() else None
    frame = wx.Frame(None)
    try:
        slider = wx.Slider(frame, value=25, minValue=-50, maxValue=200, style=wx.SL_HORIZONTAL | wx.SL_LABELS)
        acc = _SliderAccessible(slider, "Rate", "rate")
        slider.SetAccessible(acc)
        assert acc.GetName(0) == (wx.ACC_OK, "Rate")
        status, value = acc.GetValue(0)
        assert status == wx.ACC_OK and value.endswith("25 %")
        assert acc.GetDescription(0)[0] == wx.ACC_OK
    finally:
        frame.Destroy()
        if app is not None:
            app.Destroy()


def test_reader_waits_for_slow_chunk_instead_of_skipping(monkeypatch):
    """Regression: with a slow online engine (Edge) the reader skipped every chunk not yet
    synthesized when the previous one ended, so reading stopped after the first few words."""
    import wx
    import vlc
    from gui import speech_reader as sr

    app = wx.App(False) if not wx.GetApp() else None
    frame = wx.Frame(None)
    try:
        class FakePlayer:
            def __init__(self):
                self.state = vlc.State.Ended
                self.played = []

            def get_state(self):
                return self.state

        reader = sr.SpeechReader(frame, FakeConfig())
        reader._timer.Stop()
        player = FakePlayer()
        reader._player = player
        reader._instance_pitch = 0.0
        reader._vlc_ended = (vlc.State.Ended, vlc.State.Error, vlc.State.Stopped)
        reader._engine = tts.EdgeEngine({})
        reader._chunks = ["one", "two", "three"]
        reader._para_ends = set()
        reader._pending = True
        reader.state = reader.PREPARING
        monkeypatch.setattr(reader, "_ensure_player", lambda pitch: True)

        def play(path):
            player.played.append(path)
            player.state = vlc.State.Playing
            reader._started_at = 0.0

        monkeypatch.setattr(reader, "_play_file", play)
        monkeypatch.setattr(sr, "_remove", lambda path: None)

        reader._files = {0: "c0"}
        reader._on_timer(None)
        assert player.played == ["c0"] and reader.state == reader.PLAYING

        player.state = vlc.State.Ended  # chunk 0 done, chunk 1 still synthesizing
        for _i in range(5):
            reader._on_timer(None)
        assert reader._index == 1 and reader.state == reader.PLAYING

        reader._files[1] = "c1"
        reader._on_timer(None)
        assert player.played == ["c0", "c1"] and reader._index == 1
    finally:
        reader._timer.Stop()
        frame.Destroy()
        if app is not None:
            app.Destroy()
