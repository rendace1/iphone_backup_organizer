# iPhone Backup Extractor & Chronological Organizer (macOS)

A lightweight, **100% local and offline** Python CLI utility for macOS that extracts files from local iPhone backups created via Finder (both **encrypted** and **unencrypted**) and automatically organizes them into a structured, human-readable directory tree grouped by **category** and **date**.

---

## Features

- **Read-Only & 100% Local**: Never modifies your original Finder backup in `~/Library/Application Support/MobileSync/Backup/` and never sends data or passwords over the network.
- **Encrypted & Unencrypted Support**: Decrypts password-protected iOS backups using `Manifest.db` and `Manifest.plist`.
- **Smart Category Routing**: Automatically maps internal iOS domains and file extensions into 5 clean folders:
  - `01_Media_Foto_Video` — Camera Roll photos and videos (`.jpg`, `.heic`, `.png`, `.mov`, `.mp4`, etc.)
  - `02_Messaggi_E_Chat` — SMS/iMessage, WhatsApp, Telegram, and chat databases/attachments
  - `03_Note_E_Documenti` — PDFs, Office/iWork files, text/Markdown documents, plus auto-extracted Markdown summaries from Apple Notes (`NoteStore.sqlite`)
  - `04_Audio_E_Chiamate` — Voice Memos, Voicemail audio, Call History databases, and audio recordings
  - `05_Raw_Export` — Remaining app containers, property lists (`.plist`), and raw SQLite databases (optional via `--skip-raw`)
- **Chronological Subfolders**: Sorts files into `YYYY-MM` (or `YYYY/YYYY-MM-DD`) buckets using EXIF capture dates first, then iOS `Manifest.db` metadata timestamps, and finally filesystem modification dates.
- **Full Audit Trail**: Generates `extraction_index.csv` and `extraction_summary.json` mapping every extracted file back to its original iOS domain and path.

---

## Requirements

- **Operating System**: macOS (tested on macOS Sonoma / Sequoia / Tahoe)
- **Python**: Python 3.10 or higher
- **macOS Permission**: **Full Disk Access** enabled for your Terminal app (`System Settings > Privacy & Security > Full Disk Access`) so Python can read `~/Library/Application Support/MobileSync/Backup/`.
- **Dependencies** (listed in `requirements.txt`):
  - `iphone-backup-decrypt>=0.9.1` (for AES-256 encrypted backup decryption)
  - `Pillow>=10.0.0` (for EXIF photo creation date extraction)
  - `biplist>=1.0.3` (binary property list parsing support)

---

## Installation

1. **Clone the repository**:
   ```bash
   git clone https://github.com/YOUR_USERNAME/iphone-backup-organizer.git
   cd iphone-backup-organizer
   ```

2. **Create and activate a virtual environment**:
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   ```

3. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

---

## How It Works

1. **Backup Discovery & Decryption**: The script inspects `Manifest.plist` inside the target backup folder. If `IsEncrypted` is `true`, it prompts securely for your Finder backup password and decrypts `Manifest.db` into an ephemeral temporary directory.
2. **Domain & Extension Classification**: It queries all regular file records (`flags = 1`) from `Manifest.db`, evaluates each record's iOS `domain`, `relativePath`, and file extension, and assigns it to one of the 5 target categories.
3. **Timestamp Resolution**: For each file, it extracts the original creation timestamp from EXIF headers (for images) or the binary plist metadata stored inside `Manifest.db`, preserving original file timestamps (`utime`) on disk.
4. **Safe Deduplication & Indexing**: Files with identical names inside the same date bucket are automatically suffixed (`_1`, `_2`, etc.) to prevent overwrites, and a complete CSV/JSON audit log is saved at the root of the output folder.

---

## Usage & Examples

### 1. List all local iPhone backups on your Mac
```bash
python3 extractor.py --list
```

### 2. Run a dry-run preview (no files written)
```bash
python3 extractor.py --dry-run
```

### 3. Extract and organize into monthly folders (`YYYY-MM`)
```bash
python3 extractor.py --output-dir ~/Desktop/iPhone_Archive
```
*(If the backup is encrypted, you will be prompted securely for the backup password).*

### 4. Group files by exact day (`YYYY/YYYY-MM-DD`) and skip raw system files
```bash
python3 extractor.py \
  --backup-dir ~/Library/Application\ Support/MobileSync/Backup/YOUR_DEVICE_UDID \
  --output-dir ~/Desktop/iPhone_Clean \
  --date-format "%Y/%Y-%m-%d" \
  --skip-raw
```

---

## Example Output Structure

```text
iPhone_Backup_Organized/
├── 01_Media_Foto_Video/
│   ├── 2026-08/
│   │   ├── IMG_1042.HEIC
│   │   └── IMG_1043.MOV
│   └── 2026-10/
│       └── IMG_1190.JPG
├── 02_Messaggi_E_Chat/
│   └── 2026-11/
│       ├── sms.db
│       └── ChatStorage.sqlite
├── 03_Note_E_Documenti/
│   └── 2026-11/
│       ├── NoteStore.sqlite
│       ├── University_Notes.md
│       └── Contract_Scan.pdf
├── 04_Audio_E_Chiamate/
│   └── 2026-09/
│       ├── Recording_001.m4a
│       └── call_history.db
├── 05_Raw_Export/
│   └── 2026-11/
│       └── com.apple.preferences.plist
├── extraction_index.csv
└── extraction_summary.json
```

---

## CLI Options Reference

| Flag | Description | Default |
| :--- | :--- | :--- |
| `--list` | Lists all local backups detected in `MobileSync/Backup` | `False` |
| `--backup-dir PATH` | Path to a specific backup directory | Most recent local backup |
| `--output-dir PATH` | Destination folder for organized files | `./iPhone_Backup_Organized` |
| `--password PASS` | Backup password (omit to enter interactively) | Interactive prompt |
| `--date-format FMT` | `strftime` pattern for date subfolders | `%Y-%m` |
| `--skip-raw` | Omit `05_Raw_Export` system/app files | `False` |
| `--dry-run` | Count and classify files without extracting | `False` |

---

## Privacy & Security Notice

This tool processes sensitive personal data locally on your Mac. Never commit your extracted output folders, `Manifest.db`, or backup passwords to GitHub. The included `.gitignore` already excludes `output/`, `staging/`, `*.db`, and `*.sqlite` files.

## License

MIT License — see [LICENSE](LICENSE) for details.
