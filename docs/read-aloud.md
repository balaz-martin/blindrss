# Read aloud (text-to-speech)

BlindRSS can read the selected article aloud with a voice of your choice, independently of the
screen reader.

## Keys

| Key | Action |
| --- | --- |
| **F5** | Read the selected article aloud. Press again to pause, and again to resume. |
| **Shift+F5** | Stop reading. |
| **Ctrl+R** | Refresh feeds (F5 used to refresh feeds; it now reads aloud). |

The same commands are in the **Tools** menu (*Read Aloud*, *Stop Reading*, *Speech Settings...*).

What is read:

- With the article list focused: the title and the article text (the Date/Author/Link lines are skipped).
- With the article text focused: from the line with the cursor to the end.
- Web addresses in the text are skipped.

The text shown is what gets read, so once full text has been loaded for a summary-only feed,
the whole article is read.

## Speech settings

**Tools > Speech Settings...**

| Setting | Meaning |
| --- | --- |
| Speech engine | Which service creates the speech (see below). |
| Voice | Voice of that engine. *Load voices* refreshes the list (online engines need the key first). Each engine remembers its own voice. |
| Rate | -50 % (half speed) to +200 % (three times faster); 0 = normal. |
| Pitch | -50 % to +50 %. Hidden for engines that do not support it. |
| Volume | 0-100. |
| API key / Azure region / Model / Style instructions | Shown only for engines that use them. |

**Test voice** reads a short sample with the current (not yet saved) settings.

## Engines

| Engine | Cost | Internet | Notes |
| --- | --- | --- | --- |
| **Windows voices** (SAPI 5 + OneCore) | free | no | Every voice installed in Windows, including the Czech **Microsoft Jakub** and third-party SAPI voices (e.g. Eloquence-style or Czech commercial voices). Default. |
| **Microsoft Edge neural voices** | free | yes | High-quality neural voices (Czech: *Antonín*, *Vlasta*; 300+ voices). Uses the service behind Edge's Read Aloud through the `edge-tts` library; it is not an official API and may change. |
| **Microsoft Azure Speech** | paid (free tier) | yes | Key and region of an Azure *Speech* resource. Same neural voices as Edge plus more, official API. |
| **Google Cloud Text-to-Speech** | paid (free tier) | yes | API key with the Text-to-Speech API enabled. Standard, WaveNet, Neural2 and Chirp voices. |
| **Google Gemini** | paid (free tier) | yes | Gemini TTS models (default `gemini-2.5-flash-preview-tts`, editable). 30 voices (Kore, Puck, ...). *Style instructions* describe how to read, e.g. "Read calmly like a news anchor". Uses the Gemini key from *Settings > Translate* when its own key is empty. |
| **OpenAI** | paid | yes | `gpt-4o-mini-tts` (supports style instructions), `tts-1`, `tts-1-hd`. Uses the OpenAI key from *Settings > Translate* when empty. |

For Gemini and OpenAI, rate and volume are applied during playback (VLC keeps the pitch when
changing speed); pitch is not available.

The article text is sent to the selected online service. Use Windows voices if it must stay on
the computer.

## How it works

- `core/tts.py`: engine classes with `list_voices()` and `synthesize(text, voice, params) -> audio bytes`,
  engine-neutral `VoiceParams` (rate/pitch/volume) mapped to each API's units, text chunking, settings.
- `gui/speech_reader.py`: `SpeechReader` and `SpeechSettingsDialog`.
  - The text is split at paragraph/sentence boundaries; the first chunk is short so speech starts quickly.
  - A worker thread synthesizes chunks in order, at most two ahead of playback, into temp files.
  - A private VLC player plays them one after another; temp files are deleted after use.
- Windows voices use SAPI through COM (`comtypes`, late-bound) and also enumerate the OneCore
  voice registry, which plain SAPI applications do not see.

## Configuration and keys

Settings are stored in `config.json` under `"tts"`:

```json
"tts": {
  "engine": "edge", "rate": 20, "pitch": 0, "volume": 100,
  "voices": {"sapi": "HKEY_LOCAL_MACHINE\\...\\MSTTS_V110_csCZ_Jakub", "edge": "cs-CZ-VlastaNeural"},
  "azure_key": "dpapi:…", "azure_region": "westeurope",
  "google_key": "dpapi:…", "gemini_key": "", "gemini_model": "gemini-2.5-flash-preview-tts",
  "openai_key": "", "openai_model": "gpt-4o-mini-tts", "instructions": ""
}
```

API keys entered here are encrypted with Windows DPAPI for the current Windows user (same as
[site logins](site-logins.md)). Keys borrowed from the Translate settings are not copied.
