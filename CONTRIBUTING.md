# Contributing

Thanks for your interest in Karaoke Studio.

## Local setup

1. Create and activate a Python 3.11 virtual environment.
2. Install `requirements-dev.txt` for interface and API work.
3. Install `requirements-ai.txt` only when testing the full audio pipeline.
4. Make sure FFmpeg and FFprobe are available from the command line.
5. Run `python -m pytest -q` before opening a pull request.

## Pull requests

- Keep changes focused and explain their user-facing impact.
- Add or update tests when behavior changes.
- Do not commit songs, stems, lyrics projects, models, or rendered videos.
- Avoid adding cloud services that would silently upload user audio.

## Audio fixtures

Use generated tones, synthetic speech, or audio that is explicitly licensed for testing. Copyrighted music must never be added to the repository.
