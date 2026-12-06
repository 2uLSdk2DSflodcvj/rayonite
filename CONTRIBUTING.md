# Contributing to Rayonite

Thanks for your interest in Rayonite! Bug reports, fixes, translations, documentation and new tools are all welcome.
You can write in **English or French** (*les contributions en français sont les bienvenues*).

## Where to start

- Issues labelled [**good first issue**](../../issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) are small
  and well scoped: a good way to learn the code base.
- Issues labelled [**help wanted**](../../issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22) are bigger, or
  need knowledge the maintainer doesn't have (a language, a desktop environment…).
- Before starting on something that isn't an open issue, or on a large change, open an issue first so we can agree on
  the approach. Comment on an issue to say you're taking it, so two people don't work on the same thing.

## Reporting a bug

Please include:

- the Rayonite version (Settings, or the release file name) and how you installed it (Setup.exe, portable zip,
  AppImage, tar.gz, from source);
- your system: Windows 10/11, or the Linux distribution, desktop environment and **X11 or Wayland** session;
- what you did, what you expected, and what happened instead;
- the log file if something failed: `%APPDATA%\Rayonite\rayonite.log` on Windows,
  `~/.config/Rayonite/rayonite.log` on Linux;
- if possible, a sample file that reproduces the problem (only if it contains nothing private).

## Setting up

You need Python 3.10 or later (CI uses 3.12) and, ideally, FFmpeg on your `PATH` (otherwise the bundled
`imageio-ffmpeg` binary is used).

```bash
git clone https://github.com/<you>/rayonite.git
cd rayonite
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt pytest pyflakes
python -m rayonite                 # run the app
```

On a minimal Linux install, Qt may need extra system libraries; the list used by CI is in
[`.github/workflows/build.yml`](.github/workflows/build.yml) (“System packages” step).

## Checks to run before opening a pull request

These are the same checks CI runs on every push:

```bash
python -m pyflakes rayonite tests scripts   # lint
QT_QPA_PLATFORM=offscreen python -m pytest -q   # tests (engine and interface, no display needed)
```

- Add or update a test in `tests/` when you fix a bug or add a feature. `tests/test_engine.py` covers conversions,
  `tests/test_ui.py` the interface.
- Try your change in the real app too, especially for anything visual (the wheel, dialogs, animations).

## Code guidelines

- `rayonite/engine/` must not import Qt: it is the conversion layer, usable from the command line and from tests.
  The interface lives in `rayonite/ui/`.
- New wheel entries are declared in `rayonite/engine/registry.py`.
- Never modify or move the user's original file: results are written next to it (or to the chosen output folder).
- Everything runs locally: no network calls.
- Keep the existing style: type hints, `from __future__ import annotations`, short functions, comments that explain
  *why* rather than *what*.

## Translations

Interface strings are written **in English** in the code and wrapped in `_()` (from `rayonite.i18n`). Translations
are dictionaries in `rayonite/locales/` (currently French in `fr.py`).

- When you add or change a string, add its French translation to `rayonite/locales/fr.py`. If you don't speak
  French, say so in the pull request and it will be translated for you.
- `python scripts/extract_strings.py --missing` lists strings that have no French translation yet.

## Commits and pull requests

- One topic per pull request; small pull requests are reviewed faster.
- Commit messages follow the existing history: a short summary in the imperative, optionally prefixed with the area,
  e.g. `PDF: keep bookmarks when splitting` or `Fix the wheel position on HiDPI screens`.
- Describe what you changed, why, and how you tested it (system, session type, sample files). Screenshots or short
  recordings are very welcome for visual changes.
- AI-assisted contributions are fine, as long as you have read, understood and tested what you submit, and can
  answer questions about it.

## License

Rayonite is licensed under the [GNU AGPL v3.0 or later](LICENSE). By submitting a contribution, you agree that it is
distributed under the same license.
