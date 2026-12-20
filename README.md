# FindAll

Instant file and folder search for Linux, in the spirit of Windows search and the "Everything" app.
Type a few letters and results appear immediately, even across a million files. It can also look
*inside* files, including PDF and Word documents.

![Searching by name](docs/name-search.png)

## Features

- **Instant name search.** Your home folder is indexed once, then every keystroke filters the list.
  Several words match in any order, so `tax 2024 pdf` works.
- **Search inside files.** Tick *Search inside files*, type what you remember, press Enter. Shows the
  matching line for each file.
- **Reads documents.** Text, code, Markdown, CSV, PDF, Word (`.docx`) and OpenDocument (`.odt`).
  Scanned PDFs are read with OCR when Tesseract is installed.
- **Filters to find the exact file.** Combine any of them:
  file type (folders, documents, images, videos, music, code), extension (`pdf, docx`),
  folder contains, size, modified date, and exact name.
- **Zoom.** `-` / `+` buttons at the top left scale the whole window, header included.
  Keyboard: `Ctrl +`, `Ctrl -`, `Ctrl 0`, or Ctrl + mouse wheel.
- **Open from the list.** Double-click or Enter to open; right-click to open the containing folder or copy the path.

![Filters](docs/filters.png)

![Searching inside files](docs/content-search.png)

## Requirements

- Python 3 with Tk (`python3-tkinter` on Fedora)
- `ripgrep` and `unzip` (for searching inside files)
- `poppler-utils` (for PDFs)
- Optional, for scanned PDFs: `tesseract` and `tesseract-langpack-eng`

On Fedora:

```
sudo dnf install python3-tkinter ripgrep unzip poppler-utils
sudo dnf install tesseract tesseract-langpack-eng   # optional, scanned PDFs
```

## Run

```
python3 findall.py
```

The first launch scans your home folder (about 12 seconds for 1.2 million items). The index is saved
to `~/.cache/findall.sqlite`, so later launches are instant. Press **Rescan** to refresh it.

### Desktop icon

Create `~/.local/share/applications/FindAll.desktop`:

```
[Desktop Entry]
Type=Application
Name=FindAll
Comment=Instant file and folder search
Exec=python3 "/full/path/to/findall/findall.py"
Icon=system-search
Terminal=false
Categories=Utility;
```

Copy it to your Desktop too if you want an icon there, and choose *Allow Launching* on first use.

## How it works

- **Name search** runs in memory against an index of file names stored in SQLite.
- **Content search** runs `ripgrep` over your home folder. `convert.sh` turns PDF, Word and
  OpenDocument files into plain text on the fly; scanned PDFs go through Tesseract OCR and the
  result is cached in `~/.cache/findall-ocr`, so each scan is slow only once.

## Limits

- Searches your home folder only; hidden folders and `node_modules` are skipped.
- Content search looks for your words as one phrase, ignoring case, and skips files over 50 MB.
- OCR reads the first 50 pages, English only. Old `.doc` files are not supported.
- Shows the first 1000 results; use the filters to narrow down.
- The *Exact name* filter applies to name search only.
