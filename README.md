# Karaoke Studio

> Turn a song into an editable karaoke project, locally by default, with strict timing quality controls.

[![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-local%20web%20app-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)

Karaoke Studio is a local-first web application that separates vocals from music, transcribes sung lyrics, aligns every word with the audio, and exports a ready-to-sing karaoke video.

The project was designed as a practical experiment around music source separation and time-aligned speech recognition. Audio files, model outputs, lyrics, and exports remain local and are excluded from Git.

## Highlights

- Import MP3, WAV, M4A, AAC, FLAC, OGG, or Opus files.
- Import one authorized YouTube video directly with yt-dlp, without handling an MP3 manually.
- Queue any number of YouTube songs, persist the queue locally, process them sequentially, and automatically export a separate MP4 for each one.
- Optionally enter the song title and artist at import; these values take priority over noisy YouTube metadata, with accent, punctuation, and small typo tolerance during lyric lookup.
- Separate vocals and accompaniment with Demucs.
- Compare two accompaniment strategies:
  - **Maximum removal** for quieter residual vocals.
  - **Musical fidelity** for better preservation of ambiguous instruments.
- Use WhisperX transcription as a timing hint and as a text fallback only.
- Prefer synchronized lyrics from LRCLIB when available, without an API key.
- Use Genius and Paroles.net as experimental sources of trusted plain lyrics.
- Align trusted lyrics globally against both the isolated vocals and original mix.
- Apply reliable live/remix timings while clearly flagging uncertain lines for review.
- Correct text and timings in a browser-based editor.
- Preview and export smooth word-by-word highlighting in stable pages of up to three phrases; lines never move when they become active.
- Show fewer phrases automatically when long text needs additional rows, with a two-second preparation cue.
- Export the MP4, instrumental, isolated vocals, and SRT/ASS subtitles.
- Run locally by default, without uploading songs to a third-party service.
- Optionally realign the exact lyrics locally with Qwen3 ForcedAligner (free, private, approximately 1.9 GB on first use).
- Optionally ask Groq Whisper Large V3 for a free independent transcript and word-timestamp track, or use OpenAI as a paid fallback.
- Reject every proposed timing change unless the existing local acoustic quality gate measures a strict improvement.

## How it works

```mermaid
flowchart LR
    U[Authorized YouTube URL] --> Y[yt-dlp audio import]
    Y --> B[Demucs separation]
    A[Audio file] --> B
    B --> C[Accompaniment]
    B --> D[Isolated vocals]
    D --> E[WhisperX timing hints]
    D -. Local forced alignment .-> Q[Qwen3 ForcedAligner]
    D -. Optional online second opinion .-> I[Groq Whisper or OpenAI]
    A --> F[Global acoustic alignment]
    D --> F
    E --> F
    Q --> F
    I -. Additional evidence .-> F
    L[Trusted online or pasted lyrics] --> F
    C --> G[Karaoke editor]
    F --> G
    G --> H[FFmpeg export]
```

## Quick start

### Windows launcher

Double-click `Karaoke Studio.exe` at the repository root. The launcher starts the local server, opens the browser automatically, and remains available in the Windows notification area so the server can be stopped cleanly.

On a new computer, the first launch creates a private Python 3.11 environment under `%LOCALAPPDATA%\KaraokeStudio` and installs the AI dependencies. This first setup requires an internet connection, several gigabytes of disk space, and can take several minutes. Models are still downloaded on first use.

When the Windows launcher is used, imported songs and intermediate files stay under `%LOCALAPPDATA%\KaraokeStudio\data`. Finished files are organized in the visible `Exports/Artist - Title/` folder next to the launcher. Each song folder contains the MP4, the instrumental, and the isolated vocal track. The interface includes a shortcut that opens this folder.

### Requirements

- Python 3.11
- FFmpeg and FFprobe available from the command line
- Several gigabytes of free disk space for AI models
- An NVIDIA GPU is optional; CPU processing is supported but slower

### Installation

```bash
git clone <repository-url>
cd karaoke-studio

python -m venv .venv
```

Activate the environment:

```bash
# Windows PowerShell
.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate
```

Install the application and AI dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements-ai.txt
python -m pip install --no-deps qwen-asr==0.0.6
```

Start the local server:

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

The URL importer accepts a single HTTPS YouTube video and disables playlist downloads. Only use it for content you own or are authorized to download and transform.

For interface development without the AI packages, install only `requirements.txt`. The app will use a lightweight FFmpeg preview mode.

## Quality modes

| Mode | Model and reconstruction | Best for | Trade-off |
|---|---|---|---|
| Maximum removal | `htdemucs`, sum of non-vocal stems | Cleaner karaoke vocals removal | May remove instruments mistaken for vocals |
| Musical fidelity | `htdemucs_ft`, original mix minus vocal estimate | Preserving more of the original arrangement | Slower and may retain faint vocal traces |

The fine-tuned mode is considerably slower on CPU. Results depend on the production style, vocal effects, stereo placement, and frequency overlap between voice and instruments.

## Project structure

```text
app/
  lyrics_online.py Online lyric lookup and trusted-text workflow
  global_alignment.py Song-wide acoustic candidate alignment
  alignment_quality.py Timing anomaly detection and export guardrails
  export_paths.py    readable export folders, names, and legacy migration
  main.py          HTTP API and local web server
  pipeline.py      separation, transcription, and video rendering
  store.py         local project persistence
  subtitles.py     SRT and ASS generation
static/
  index.html       single-page interface
  app.js           editor and player behavior
  style.css        visual design
tests/             fast automated checks
work/              local songs and intermediate files, ignored by Git
Exports/           finished MP4 videos, organized by song and ignored by Git
```

## Configuration

Environment variables are optional:

| Variable | Purpose | Default |
|---|---|---|
| `KARAOKE_WHISPER_MODEL` | Whisper model used on CPU or GPU | `small` on CPU, `large-v3` on CUDA |
| `KARAOKE_PROJECTS_DIR` | Local project storage | `work/projects` |
| `KARAOKE_OUTPUTS_DIR` | Export directory | `Exports` |
| `GROQ_API_KEY` | Optional Groq transcription key; the interface can also store it encrypted with Windows DPAPI | unset |
| `OPENAI_API_KEY` | Optional OpenAI transcription key; the interface can also store it encrypted with Windows DPAPI | unset |

## Tests

Install the development requirements, then run:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The GitHub Actions workflow runs the lightweight test suite on every push and pull request. AI models are intentionally not downloaded during CI.

## Privacy and copyright

Karaoke Studio processes files locally by default. The repository ignores imported songs, separated stems, model caches, lyrics projects, rendered videos, and local settings.

Qwen alignment runs entirely on the computer. If the separate online-listening option is enabled and a Groq or OpenAI key is configured, the isolated vocal track is compressed and sent to the selected provider. Groq is preferred when both keys exist. The temporary compressed file is deleted after the request. Keys entered in the interface are encrypted for the current Windows user and are not stored in project files or committed to Git.

You are responsible for having the rights required to process, publish, or distribute any music and lyrics used with the application. No copyrighted song is included in this repository.

The optional Genius and Paroles.net fallbacks read public lyric pages selected from title and artist searches. They are experimental, may stop working when those websites change, and remain subject to the providers' terms. Retrieved lyrics stay in the user's local project data and are never committed to Git.

## Current limitations

- Source separation is probabilistic and cannot preserve every instrument perfectly.
- Sung-word recognition is less reliable than ordinary speech recognition.
- The experimental Genius and Paroles.net extractors depend on third-party HTML and are not licensed lyrics APIs.
- CPU processing can take several minutes per song.
- Qwen ForcedAligner is substantially slower on a CPU and downloads approximately 1.9 GB on first use.
- Groq's free service has rate and daily usage limits; OpenAI requires the user's own paid API key.
- No external model can guarantee perfect karaoke timing; every proposed change therefore has to pass the local acoustic quality gate before it replaces the existing synchronization.
- The local job runner is intended for one user and is not yet a production queue.

## Roadmap

- Dedicated BS-RoFormer separation option.
- Better line breaking and lyric confidence review.
- Pitch and tempo controls.
- Background image and video themes.
- Persistent recent-project browser.
- Packaged desktop release.

## Built with

[Demucs](https://github.com/facebookresearch/demucs), [WhisperX](https://github.com/m-bain/whisperX), [Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR), [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org/), [FastAPI](https://fastapi.tiangolo.com/), and a vanilla HTML/CSS/JavaScript interface.

## License

No open-source license has been selected yet. Add a license before encouraging third-party reuse or contributions.
