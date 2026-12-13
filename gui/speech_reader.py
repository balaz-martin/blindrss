"""Read articles aloud (F5) and the voice settings dialog (Tools > Speech Settings).

The article text is split into chunks (core.tts.split_text_marked). A worker
thread synthesizes them in order, a little ahead of playback, and a timer plays
the resulting files one after another through a private VLC player.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
import threading
import time

import wx

from core import i18n, tts
from core.i18n import _

log = logging.getLogger(__name__)

_PREFETCH = 2  # chunks synthesized ahead of the one playing


class SpeechReader(wx.EvtHandler):
    IDLE, PREPARING, PLAYING, PAUSED = "idle", "preparing", "playing", "paused"

    def __init__(self, frame, config_manager):
        super().__init__()
        self.frame = frame
        self.config_manager = config_manager
        self.state = self.IDLE
        self.on_finished = None  # called after an article was read to the end
        self._gen = 0
        self._lock = threading.Lock()
        self._files: dict[int, str] = {}
        self._chunks: list[str] = []
        self._para_ends: set[int] = set()
        self._pause_s = 0.0
        self._wait_until = 0.0
        self._index = 0
        self._pending = True  # the chunk at _index has not started playing yet
        self._started_at = 0.0
        self._engine = None
        self._params = tts.VoiceParams()
        self._instance = None
        self._instance_pitch = None
        self._player = None
        self._vlc_ended = ()
        self._timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_timer, self._timer)

    # -- public
    def toggle(self, text: str) -> None:
        if self.state == self.PLAYING:
            self.pause()
        elif self.state == self.PAUSED:
            self.resume()
        elif self.state == self.PREPARING:
            self.stop()
        else:
            self.start(text)

    def start(self, text: str, settings: dict | None = None) -> None:
        self.stop(announce=False)
        settings = settings or tts.load_settings(self.config_manager)
        engine = tts.create_engine(settings)
        pause_ms = max(0, min(tts.PARAGRAPH_PAUSE_MAX_MS, int(settings.get("paragraph_pause_ms") or 0)))
        marked = tts.split_text_marked(text, engine.max_chars, paragraph_chunks=pause_ms > 0)
        if not marked:
            self._status(_("Nothing to read."))
            return
        self._engine = engine
        self._params = tts.params_from_settings(settings)
        self._chunks = [t for t, _end in marked]
        self._para_ends = {i for i, (_t, end) in enumerate(marked) if end}
        self._pause_s = pause_ms / 1000.0
        self._wait_until = 0.0
        self._index = 0
        self._pending = True
        self._files = {}
        self._gen += 1
        gen = self._gen
        self.state = self.PREPARING
        self._status(_("Preparing speech ({engine})...").format(engine=engine.name))
        threading.Thread(
            target=self._worker, args=(gen, engine, settings, list(self._chunks), self._params), daemon=True
        ).start()
        self._timer.Start(100)

    def pause(self) -> None:
        if self.state == self.PLAYING and self._player is not None:
            self._player.set_pause(1)
            self.state = self.PAUSED
            self._status(_("Reading paused."))

    def resume(self) -> None:
        if self.state == self.PAUSED and self._player is not None:
            self._player.set_pause(0)
            self.state = self.PLAYING
            self._status(_("Reading resumed."))

    def stop(self, announce: bool = True) -> None:
        was_active = self.state != self.IDLE
        self._gen += 1
        self._timer.Stop()
        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass
        self.state = self.IDLE
        with self._lock:
            files, self._files = self._files, {}
        for path in files.values():
            _remove(path)
        if announce and was_active:
            self._status(_("Reading stopped."))

    def shutdown(self) -> None:
        self.stop(announce=False)
        self._release_player()

    # -- worker
    def _worker(self, gen, engine, settings, chunks, params) -> None:
        try:
            voice = tts.resolve_voice(engine, settings, i18n.get_language())
            for i, chunk in enumerate(chunks):
                while gen == self._gen and i - self._index > _PREFETCH:
                    time.sleep(0.1)
                if gen != self._gen:
                    return
                audio = engine.synthesize(chunk, voice, params)
                fd, path = tempfile.mkstemp(prefix="blindrss-tts-", suffix=engine.extension)
                with os.fdopen(fd, "wb") as f:
                    f.write(audio)
                with self._lock:
                    if gen != self._gen:
                        _remove(path)
                        return
                    self._files[i] = path
        except Exception as e:
            log.warning("Speech synthesis failed: %s", e)
            wx.CallAfter(self._on_error, gen, e)

    def _on_error(self, gen, error) -> None:
        if gen != self._gen:
            return
        self.stop(announce=False)
        self._status(_("Speech failed."))
        wx.MessageBox(_("Reading aloud failed: {error}").format(error=error), _("Read Aloud"), wx.ICON_ERROR,
                      self.frame)

    # -- playback
    def _release_player(self) -> None:
        try:
            if self._player is not None:
                self._player.release()
            if self._instance is not None:
                self._instance.release()
        except Exception:
            pass
        self._player = self._instance = None
        self._instance_pitch = None

    def _ensure_player(self, pitch_semitones: float) -> bool:
        if self._player is not None and self._instance_pitch == pitch_semitones:
            return True
        self._release_player()
        try:
            import vlc

            args = ["--no-video", "--quiet", "--aout=directsound"]
            if pitch_semitones:
                # Engines without native pitch: shift it in VLC (keeps the speed).
                args += ["--audio-filter=scaletempo_pitch", f"--pitch-shift={pitch_semitones}"]
            self._instance = vlc.Instance(*args)
            if self._instance is None and pitch_semitones:
                self._instance = vlc.Instance("--no-video", "--quiet", "--aout=directsound")
            self._player = self._instance.media_player_new()
            self._instance_pitch = pitch_semitones
            self._vlc_ended = (vlc.State.Ended, vlc.State.Error, vlc.State.Stopped)
            return True
        except Exception as e:
            log.exception("VLC init for speech failed")
            wx.MessageBox(_("VLC could not be initialized: {error}").format(error=e), _("Read Aloud"),
                          wx.ICON_ERROR, self.frame)
            return False

    def _play_file(self, path: str) -> None:
        media = self._instance.media_new(path)
        self._player.set_media(media)
        self._player.audio_set_volume(100 if self._engine.native_volume else self._params.volume)
        self._player.play()
        if not self._engine.native_rate and abs(self._params.speed - 1.0) > 0.01:
            self._player.set_rate(self._params.speed)
        self._started_at = time.time()

    def _on_timer(self, event) -> None:
        if self.state == self.PAUSED:
            return
        now = time.time()
        if self.state == self.PLAYING:
            if self._wait_until:
                if now < self._wait_until:
                    return
                self._wait_until = 0.0
            elif not self._pending:
                state = self._player.get_state()
                if state not in self._vlc_ended or now - self._started_at < 0.3:
                    return
                with self._lock:
                    _remove(self._files.pop(self._index, ""))
                finished_index = self._index
                self._index += 1
                # Until the next chunk starts, the player stays "ended": do not advance again
                # while that chunk is still being synthesized (slow online engines).
                self._pending = True
                if self._index >= len(self._chunks):
                    self.stop(announce=False)
                    self._status(_("Finished reading."))
                    if callable(self.on_finished):
                        wx.CallAfter(self.on_finished)
                    return
                if self._pause_s and finished_index in self._para_ends:
                    self._wait_until = now + self._pause_s
                    return
        with self._lock:
            path = self._files.get(self._index)
        if not path:
            if self.state != self.PLAYING:
                self.state = self.PREPARING
            return
        pitch = 0.0 if self._engine.native_pitch else tts.playback_pitch_semitones(self._params.pitch)
        if not self._ensure_player(pitch):
            self.stop(announce=False)
            return
        first = self.state == self.PREPARING and self._index == 0
        self._play_file(path)
        self._pending = False
        self.state = self.PLAYING
        if first:
            self._status(_("Reading aloud. F5 pauses, Shift+F5 stops."))

    def _status(self, text: str) -> None:
        try:
            self.frame.SetStatusText(text)
        except Exception:
            pass


def _remove(path: str) -> None:
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


def _label_prefixes(msgid: str) -> tuple[str, ...]:
    """'Title: {title}' -> ('Title: ', 'Název: ') in English and the UI language."""
    out = []
    for text in (msgid, _(msgid)):
        prefix = text.split("{", 1)[0]
        if prefix and prefix not in out:
            out.append(prefix)
    return tuple(out)


def article_text_for_reading(content: str, insertion_point: int | None = None, read_metadata: bool = False) -> str:
    """Text of the article view prepared for reading aloud.

    The basic view starts with the title, Date/Author/Link lines and a line of 40 dashes;
    a loaded full text starts with "Title: ..." and "Author: ..." lines. Labels are not read:
    the title is read as it is, date and author only with ``read_metadata``, links never.
    With ``insertion_point`` inside the body, reading starts at that line.
    """
    content = str(content or "")
    title_prefixes = _label_prefixes("Title: {title}")
    author_prefixes = _label_prefixes("Author: {author}")
    date_prefixes = _label_prefixes("Date: {date}")
    link_prefixes = _label_prefixes("Link: {url}")
    unknown = {"(unknown)", _("(unknown)")}

    sep = "\n" + "-" * 40 + "\n"
    pos = content.find(sep)
    if pos >= 0:
        header_lines = content[:pos].split("\n")
        body_start = pos + len(sep)
    else:
        # Full-text layout: leading "Title:" / "Author:" lines, then a blank line.
        lines = content.split("\n")
        n = 0
        while n < len(lines) and n < 3 and lines[n].startswith(title_prefixes + author_prefixes):
            n += 1
        header_lines = lines[:n]
        body_start = len("\n".join(lines[:n])) + (1 if n else 0)

    body = content[body_start:]
    if insertion_point is not None and insertion_point > body_start:
        offset = min(insertion_point, len(content)) - body_start
        line_start = body.rfind("\n", 0, offset) + 1
        return body[line_start:].strip()

    spoken: list[str] = []
    for i, line in enumerate(header_lines):
        line = line.strip()
        if not line or line.startswith(link_prefixes):
            continue
        is_title = line.startswith(title_prefixes)
        if is_title:
            line = line[len(next(p for p in title_prefixes if line.startswith(p))):].strip()
        elif line.startswith(author_prefixes + date_prefixes):
            if not read_metadata:
                continue
            value = re.sub(r"^[^:]*:\s*", "", line)
            if not value or value in unknown:
                continue
        elif i != 0:
            continue
        if line and line not in unknown:
            spoken.append(line)
    head = "\n".join(spoken)
    body = body.strip()
    return (head + "\n\n" + body).strip() if head else body


# --------------------------------------------------------------------------- settings dialog

def slider_value_text(kind: str, value: int) -> str:
    """Spoken value of a speech settings slider: "+20 %", "normal (0 %)", "80 %"."""
    value = int(value)
    if kind == "volume":
        return _("{value} %").format(value=value)
    if value == 0:
        return _("normal (0 %)")
    sign = "+" if value > 0 else "-"
    return _("{value} %").format(value=f"{sign}{abs(value)}")


class _SliderAccessible(wx.Accessible):
    """Name and readable value of a slider for screen readers.

    ``wx.Slider.SetName`` does not reach MSAA on Windows, and the min/max labels of
    ``wx.SL_LABELS`` would otherwise be announced as the slider's name.
    """

    def __init__(self, slider: wx.Slider, name: str, kind: str):
        super().__init__(slider)
        self._slider = slider
        self._name = name
        self._kind = kind

    def GetName(self, childId):  # noqa: N802 (wx API)
        if childId == 0:
            return (wx.ACC_OK, self._name)
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetValue(self, childId):  # noqa: N802
        if childId == 0:
            try:
                return (wx.ACC_OK, slider_value_text(self._kind, self._slider.GetValue()))
            except Exception:
                pass
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetDescription(self, childId):  # noqa: N802
        if childId == 0:
            lo, hi = self._slider.GetMin(), self._slider.GetMax()
            return (wx.ACC_OK, _("from {low} to {high}").format(
                low=slider_value_text(self._kind, lo), high=slider_value_text(self._kind, hi)))
        return (wx.ACC_NOT_IMPLEMENTED, "")


class SpeechSettingsDialog(wx.Dialog):
    def __init__(self, parent, config_manager, reader: SpeechReader | None = None):
        super().__init__(parent, title=_("Speech Settings"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.config_manager = config_manager
        self.reader = reader
        self.settings = tts.load_settings(config_manager)
        self._engine_ids = list(tts.ENGINES)
        self._all_voices: list[tts.Voice] = []
        self._voices: list[tts.Voice] = []
        self._languages: list[str] = []
        self._voices_gen = 0

        root = wx.BoxSizer(wx.VERTICAL)
        grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=8)
        grid.AddGrowableCol(1, 1)

        # Each label is created right before its control, so screen readers announce it.
        def row(label, factory):
            lbl = wx.StaticText(self, label=label)
            ctrl = factory()
            grid.Add(lbl, 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(ctrl, 1, wx.EXPAND)
            return lbl, ctrl

        def slider(value, lo, hi, name, kind):
            s = wx.Slider(self, value=int(value), minValue=lo, maxValue=hi, style=wx.SL_HORIZONTAL | wx.SL_LABELS)
            s.SetPageSize(10)
            s.SetName(name)
            try:
                s.SetAccessible(_SliderAccessible(s, name, kind))
            except Exception:
                log.debug("Could not set the slider's accessible name", exc_info=True)
            return s

        _l, self.engine = row(_("Speech &engine:"),
                              lambda: wx.Choice(self, choices=[self._engine_label(e) for e in self._engine_ids]))
        self.language_label, self.language = row(_("Voice &language:"), lambda: wx.Choice(self))
        self.language.SetName(_("Voice language"))

        voice_lbl = wx.StaticText(self, label=_("&Voice:"))
        voice_box = wx.BoxSizer(wx.HORIZONTAL)
        self.voice = wx.Choice(self, size=(360, -1))
        self.voice.SetName(_("Voice"))
        self.reload_btn = wx.Button(self, label=_("&Load voices"))
        voice_box.Add(self.voice, 1, wx.RIGHT, 6)
        voice_box.Add(self.reload_btn, 0)
        grid.Add(voice_lbl, 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(voice_box, 1, wx.EXPAND)

        _l, self.rate = row(_("&Rate (%, 0 = normal):"),
                            lambda: slider(self.settings["rate"], tts.RATE_MIN, tts.RATE_MAX, _("Rate"), "rate"))
        _l, self.pitch = row(_("&Pitch (%):"),
                             lambda: slider(self.settings["pitch"], tts.PITCH_MIN, tts.PITCH_MAX, _("Pitch"), "pitch"))
        _l, self.volume = row(_("V&olume:"), lambda: slider(self.settings["volume"], 0, 100, _("Volume"), "volume"))
        _l, self.pause = row(
            _("Pause after &paragraphs (ms):"),
            lambda: wx.SpinCtrl(self, min=0, max=tts.PARAGRAPH_PAUSE_MAX_MS,
                                initial=int(self.settings.get("paragraph_pause_ms") or 0)),
        )
        self.pause.SetIncrement(100) if hasattr(self.pause, "SetIncrement") else None
        self.pause.SetName(_("Pause after paragraphs"))

        self.key_label, self.key = row(_("API &key:"), lambda: wx.TextCtrl(self, style=wx.TE_PASSWORD))
        self.region_label, self.region = row(_("Azure re&gion:"), lambda: wx.TextCtrl(self))
        self.model_label, self.model = row(_("&Model:"), lambda: wx.ComboBox(self, style=wx.CB_DROPDOWN))
        self.instructions_label, self.instructions = row(_("St&yle instructions:"), lambda: wx.TextCtrl(self))
        root.Add(grid, 0, wx.ALL | wx.EXPAND, 10)

        self.read_meta = wx.CheckBox(self, label=_("Read the &date and author of the article"))
        self.read_meta.SetValue(bool(self.settings.get("read_metadata")))
        root.Add(self.read_meta, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.continue_next = wx.CheckBox(self, label=_("&Continue with the next article"))
        self.continue_next.SetValue(bool(self.settings.get("continue_next")))
        root.Add(self.continue_next, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        self.hint = wx.StaticText(self, label="")
        root.Add(self.hint, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)

        btns = wx.BoxSizer(wx.HORIZONTAL)
        self.test_btn = wx.Button(self, label=_("&Test voice"))
        btns.Add(self.test_btn, 0)
        btns.AddStretchSpacer()
        btns.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0)
        root.Add(btns, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizer(root)

        self.region.SetValue(str(self.settings.get("azure_region") or ""))
        self.instructions.SetValue(str(self.settings.get("instructions") or ""))
        current = str(self.settings.get("engine") or "sapi")
        self.engine.SetSelection(self._engine_ids.index(current) if current in self._engine_ids else 0)
        self._current_engine = self._engine_ids[self.engine.GetSelection()]
        self._load_engine_fields()

        self.engine.Bind(wx.EVT_CHOICE, self._on_engine)
        self.language.Bind(wx.EVT_CHOICE, self._on_language)
        self.reload_btn.Bind(wx.EVT_BUTTON, lambda e: self._load_voices(refresh=True))
        self.test_btn.Bind(wx.EVT_BUTTON, self._on_test)
        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        self.CentreOnParent()

    @staticmethod
    def _engine_label(engine_id: str) -> str:
        if engine_id == "sapi":
            return _("Windows voices (offline)")
        if engine_id == "edge":
            return _("Microsoft Edge neural voices (online, free)")
        return tts.ENGINES[engine_id].name

    # -- per-engine fields
    def _key_name(self, engine_id: str) -> str:
        return tts.ENGINES[engine_id].needs_key

    def _store_engine_fields(self) -> None:
        eid = self._current_engine
        key_name = self._key_name(eid)
        if key_name:
            self.settings[key_name] = self.key.GetValue().strip()
        if eid == "gemini":
            self.settings["gemini_model"] = self.model.GetValue().strip() or tts.GEMINI_MODELS[0]
        elif eid == "openai":
            self.settings["openai_model"] = self.model.GetValue().strip() or tts.OPENAI_MODELS[0]
        self.settings["azure_region"] = self.region.GetValue().strip()
        self.settings["instructions"] = self.instructions.GetValue().strip()
        voice = self._selected_voice()
        if voice is not None:
            self.settings.setdefault("voices", {})[eid] = voice

    def _load_engine_fields(self) -> None:
        eid = self._current_engine
        key_name = self._key_name(eid)
        self.key.SetValue(str(self.settings.get(key_name) or "") if key_name else "")
        if eid == "gemini":
            self.model.Set(tts.GEMINI_MODELS)
            self.model.SetValue(str(self.settings.get("gemini_model") or tts.GEMINI_MODELS[0]))
        elif eid == "openai":
            self.model.Set(tts.OPENAI_MODELS)
            self.model.SetValue(str(self.settings.get("openai_model") or tts.OPENAI_MODELS[0]))
        for ctrl, label, show in (
            (self.key, self.key_label, bool(key_name)),
            (self.region, self.region_label, eid == "azure"),
            (self.model, self.model_label, eid in ("gemini", "openai")),
            (self.instructions, self.instructions_label, eid in ("gemini", "openai")),
        ):
            ctrl.Show(show)
            label.Show(show)
        hints = {
            "sapi": _("Voices installed in Windows, including the Czech voice Microsoft Jakub. Works offline."),
            "edge": _("Free neural voices from Microsoft (e.g. Antonín and Vlasta for Czech). Needs internet; "
                      "the service is not officially documented and may change."),
            "azure": _("Paid Microsoft Azure Speech service. Enter the key and region of your Speech resource."),
            "google": _("Google Cloud Text-to-Speech. Enter an API key with the Text-to-Speech API enabled."),
            "gemini": _("Gemini speech models. Uses the Gemini key from Translate settings when left empty. "
                        "Speed and volume are applied during playback."),
            "openai": _("OpenAI speech. Uses the OpenAI key from Translate settings when left empty. "
                        "Speed and volume are applied during playback."),
        }
        self.hint.SetLabel(hints.get(eid, ""))
        self.hint.Wrap(600)
        self.Layout()
        self.Fit()
        self._load_voices(refresh=False)

    def _on_engine(self, event) -> None:
        self._store_engine_fields()
        self._current_engine = self._engine_ids[self.engine.GetSelection()]
        self._load_engine_fields()

    # -- voices
    def _selected_voice(self) -> str | None:
        idx = self.voice.GetSelection()
        if 0 <= idx < len(self._voices):
            return self._voices[idx].id
        return None

    def _load_voices(self, refresh: bool) -> None:
        self._store_engine_fields()
        eid = self._current_engine
        settings = dict(self.settings)
        self._voices_gen += 1
        gen = self._voices_gen
        self._voices = []
        self.voice.Set([_("Loading voices...")])
        self.voice.SetSelection(0)
        self.voice.Disable()

        def work():
            try:
                engine = tts.ENGINES[eid](settings)
                voices, error = tts.list_voices_cached(engine, refresh=refresh), None
            except Exception as e:
                voices, error = [], e
            wx.CallAfter(self._voices_loaded, gen, eid, voices, error)

        threading.Thread(target=work, daemon=True).start()

    def _voices_loaded(self, gen, eid, voices, error) -> None:
        if not self or gen != self._voices_gen:
            return
        self.voice.Enable()
        if error is not None:
            self._all_voices = []
            self._voices = []
            self.voice.Set([_("Could not load voices: {error}").format(error=error)])
            self.voice.SetSelection(0)
            self._fill_languages()
            return
        self._all_voices = list(voices)
        self._fill_languages()
        self._fill_voices()

    def _fill_languages(self) -> None:
        self._languages = tts.voice_languages(self._all_voices)
        has = len(self._languages) > 1
        self.language.Show(has)
        self.language_label.Show(has)
        choices = [_("All languages")] + self._languages
        self.language.Set(choices)
        wanted = tts.voice_language_filter(self.settings.get("voice_language", ""), i18n.get_language())
        # Keep the language of the saved voice visible.
        saved = str((self.settings.get("voices") or {}).get(self._current_engine) or "")
        for v in self._all_voices:
            if v.id == saved and v.language:
                wanted = v.language.split("-")[0].lower() if wanted and not v.language.lower().startswith(wanted) \
                    else wanted
        self.language.SetSelection(self._languages.index(wanted) + 1 if wanted in self._languages else 0)
        self.Layout()

    def _language_filter(self) -> str:
        idx = self.language.GetSelection()
        return self._languages[idx - 1] if 0 < idx <= len(self._languages) else ""

    def _on_language(self, event) -> None:
        self.settings["voice_language"] = self._language_filter() or "*"
        self._fill_voices()

    def _fill_voices(self) -> None:
        eid = self._current_engine
        self._voices = tts.filter_voices(self._all_voices, self._language_filter())
        if not self._voices:
            self.voice.Set([_("No voices found")])
            self.voice.SetSelection(0)
            return
        self.voice.Set([v.label for v in self._voices])
        wanted = str((self.settings.get("voices") or {}).get(eid) or "")
        ids = [v.id for v in self._voices]
        if wanted not in ids:
            engine = tts.ENGINES[eid](self.settings)
            wanted = engine.default_voice(self._voices, i18n.get_language())
        self.voice.SetSelection(ids.index(wanted) if wanted in ids else 0)

    # -- actions
    def _collect(self) -> dict:
        self._store_engine_fields()
        s = dict(self.settings)
        s["engine"] = self._current_engine
        s["rate"] = self.rate.GetValue()
        s["pitch"] = self.pitch.GetValue()
        s["volume"] = self.volume.GetValue()
        s["paragraph_pause_ms"] = int(self.pause.GetValue())
        s["read_metadata"] = self.read_meta.GetValue()
        s["continue_next"] = self.continue_next.GetValue()
        filt = self._language_filter()
        s["voice_language"] = filt or ("*" if self._languages else str(self.settings.get("voice_language") or ""))
        return s

    def _on_test(self, event) -> None:
        if self.reader is None:
            return
        sample = _("This is a sample of the selected voice in BlindRSS.") + "\n\n" + \
            _("A second paragraph follows after the pause.")
        self.reader.start(sample, settings=self._collect())

    def _on_ok(self, event) -> None:
        tts.save_settings(self.config_manager, self._collect())
        event.Skip()
