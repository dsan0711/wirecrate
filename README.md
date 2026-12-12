<p align="center"><img src="wirecrate.png" width="96" alt="Wirecrate icon"></p>

<h1 align="center">Wirecrate</h1>
<p align="center">Connect. Update. Archive.</p>

Wirecrate is a small, portable Windows tool for copying project folders from your working drive to a NAS or backup drive, without Windows asking "Replace or skip?" for every file.

You draw lines from your sources to your targets, pick a mode, and press **Copy**. A preview always shows what will happen before anything is written.

## Modes

| Mode | What happens in the target |
|---|---|
| **Update** (default) | New and changed files are copied. Nothing is deleted. Files that are newer in the target are kept. If there are any, the preview lists them and offers *"Replace anyway"*. |
| **Archive** | The target becomes an exact copy of the source. Files that no longer exist in the source are removed (moved to `.wirecrate-trash` by default). |

## Features

- One source to many targets, or many sources to many targets, connected by drag and drop
- Copy into the target directly or into a subfolder named after the source
- Always-on preview. Deletions need an explicit confirmation
- Safe copying: each file is written to a temporary file first and only replaces the original once it's complete
- Optional verification (size or checksum)
- Exclude filters, with a preset for editing-app caches (Premiere, Resolve)
- Long paths (> 260 characters) and UNC paths (`\\NAS\share`)
- Pause, cancel, and keeps Windows awake while copying
- Taskbar flash and sound when done (can be turned off)
- Per run: do nothing, close Wirecrate or shut down the computer afterwards (60-second countdown, only if no errors occurred)
- 12 languages, dark and light theme
- Portable: a single `.exe`, settings are stored next to it in `wirecrate.json`

## Download

Get `Wirecrate.exe` from the [Releases](../../releases) page. No installation is needed.

Windows SmartScreen may warn on first start because the executable isn't code-signed. Click *More info* and then *Run anyway*.

## Build from source

Requirements: Windows 10/11 and Python 3.11 or newer (python.org, with the `py` launcher).

```bat
build.bat
```

The result is `dist\Wirecrate.exe`. The app only uses the Python standard library (tkinter). PyInstaller is installed by the build script.

To run without building:

```bat
py wirecrate.py
```

## Project structure

| File | Purpose |
|---|---|
| `wirecrate.py` | Entry point |
| `app.py` | Main window, board, dialogs |
| `widgets.py` | Custom tkinter widgets and theme |
| `engine.py` | Scanning, comparing and copying (no UI) |
| `i18n.py`, `lang_data.py` | Translations |
| `icon_data.py`, `wirecrate.ico`, `wirecrate.png` | Icon |
| `build.bat`, `version_info.txt` | Windows build |
