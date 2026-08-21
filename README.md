# PDF Press

A local PDF compressor: Flask backend, single-page HTML/JS UI.

## How it compresses

- If **Ghostscript** (`gs`) is installed, it's used — best compression, via the
  standard `/screen`, `/ebook`, `/printer` quality presets.
- If Ghostscript isn't found, it falls back to a **pikepdf + Pillow** pipeline
  that walks every image inside the PDF, downsamples it, and re-encodes it as
  JPEG at the chosen quality. This works everywhere, including Termux, with no
  extra system packages.

Either way the UI and API are identical — you don't need to configure which
engine is used, it's auto-detected on startup (shown at the bottom of the page).

## Run it

```bash
cd pdfcompressor
pip install -r requirements.txt --break-system-packages   # Termux/PEP 668 systems
# or, without that flag, on a normal machine / inside a venv:
# pip install -r requirements.txt

python app.py
```

Then open **http://localhost:5000** (or `http://<phone-ip>:5000` if hitting it
from another device on Termux).

## Optional: install Ghostscript for stronger compression

- **Termux:** `pkg install ghostscript`
- **Debian/Ubuntu:** `sudo apt install ghostscript`
- **macOS:** `brew install ghostscript`

No reconfiguration needed afterward — restart `app.py` and it'll be picked up
automatically.

## Notes

- Max upload size is 200MB (`app.config["MAX_CONTENT_LENGTH"]` in `app.py`).
- Uploaded/compressed files are written to a per-request temp directory and
  deleted right after the response is sent — nothing is kept on disk.
- Three quality grades: **Screen** (smallest, ~72dpi), **Ebook** (balanced,
  ~120–150dpi), **Printer** (higher quality, ~200–300dpi).
