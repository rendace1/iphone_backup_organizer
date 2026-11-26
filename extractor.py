#!/usr/bin/env python3
"""
iPhone Backup Extractor & Chronological Organizer for macOS
-----------------------------------------------------------
Extracts files from local encrypted or unencrypted iOS Finder backups
(via Manifest.db) and organizes them into a clean, date-grouped directory tree.

100% offline and read-only on the source backup directory.
"""

import argparse
import csv
import getpass
import json
import os
import plistlib
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

try:
    from PIL import Image, ExifTags
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

try:
    from iphone_backup_decrypt import EncryptedBackup
    HAS_DECRYPT = True
except ImportError:
    HAS_DECRYPT = False


DEFAULT_BACKUP_ROOT = Path.home() / "Library" / "Application Support" / "MobileSync" / "Backup"

# Extension & domain mapping rules
MEDIA_EXTS = {
    ".jpg", ".jpeg", ".heic", ".heif", ".png", ".gif", ".webp", ".tiff", ".tif",
    ".mp4", ".mov", ".m4v", ".avi", ".3gp", ".aae"
}
DOC_EXTS = {
    ".pdf", ".txt", ".md", ".rtf", ".doc", ".docx", ".xls", ".xlsx",
    ".ppt", ".pptx", ".csv", ".pages", ".numbers", ".key", ".epub", ".html", ".htm"
}
AUDIO_EXTS = {
    ".m4a", ".caf", ".mp3", ".wav", ".aac", ".amr", ".ogg", ".flac", ".opus"
}

CHAT_KEYWORDS = (
    "sms", "messages", "whatsapp", "telegram", "signal", "viber", "messenger", "chat"
)
NOTE_KEYWORDS = (
    "notes", "notestore", "apple.notes", "documents", "icloud", "files"
)
AUDIO_CALL_KEYWORDS = (
    "voicemail", "callhistory", "recordings", "voicememos", "com.apple.voicememos"
)
MEDIA_KEYWORDS = (
    "cameraroll", "dcim", "mediadomain", "photodata", "photos"
)

EXIF_DATE_TAGS = ("DateTimeOriginal", "DateTimeDigitized", "DateTime")


def list_local_backups(backup_root: Path) -> list[dict]:
    """Scan default macOS MobileSync Backup directory and return metadata for each backup."""
    backups = []
    if not backup_root.exists():
        return backups

    for entry in sorted(backup_root.iterdir()):
        if not entry.is_dir():
            continue
        info_plist = entry / "Info.plist"
        manifest_plist = entry / "Manifest.plist"
        if not manifest_plist.exists():
            continue

        meta = {
            "udid": entry.name,
            "path": entry,
            "device_name": "Unknown Device",
            "product_version": "Unknown iOS",
            "last_backup": "Unknown Date",
            "is_encrypted": False,
        }

        if info_plist.exists():
            try:
                with open(info_plist, "rb") as f:
                    info = plistlib.load(f)
                meta["device_name"] = info.get("Device Name", meta["device_name"])
                meta["product_version"] = info.get("Product Version", meta["product_version"])
                last_dt = info.get("Last Backup Date")
                if isinstance(last_dt, datetime):
                    meta["last_backup"] = last_dt.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                pass

        try:
            with open(manifest_plist, "rb") as f:
                manifest = plistlib.load(f)
            meta["is_encrypted"] = bool(manifest.get("IsEncrypted", False))
        except Exception:
            pass

        backups.append(meta)
    return backups


def classify_record(domain: str, relative_path: str, filename: str) -> str:
    """Route a Manifest.db entry into one of the 5 structured output buckets."""
    dom_low = (domain or "").lower()
    rel_low = (relative_path or "").lower()
    ext = Path(filename).suffix.lower()

    # 1. Messages & Chat (databases, attachments, chat archives)
    if any(k in dom_low or k in rel_low for k in CHAT_KEYWORDS):
        # Keep media attachments inside chat if they belong to chat containers,
        # or route all chat-domain files into 02_Messaggi_E_Chat
        return "02_Messaggi_E_Chat"

    # 2. Audio & Call logs / Voicemails / Voice Memos
    if ext in AUDIO_EXTS or any(k in dom_low or k in rel_low for k in AUDIO_CALL_KEYWORDS):
        return "04_Audio_E_Chiamate"

    # 3. Photos & Videos
    if ext in MEDIA_EXTS or (
        any(k in dom_low or k in rel_low for k in MEDIA_KEYWORDS)
        and ext not in {".sqlite", ".db", ".plist"}
    ):
        return "01_Media_Foto_Video"

    # 4. Notes & Documents
    if ext in DOC_EXTS or any(k in dom_low or k in rel_low for k in NOTE_KEYWORDS):
        if ext not in {".sqlite-wal", ".sqlite-shm"}:
            return "03_Note_E_Documenti"

    # 5. Everything else (raw plists, SQLite databases, app assets)
    return "05_Raw_Export"


def extract_plist_mtime(blob: Optional[bytes]) -> Optional[datetime]:
    """Extract LastModified or Birth timestamp from Manifest.db file metadata bplist."""
    if not blob:
        return None
    try:
        plist_obj = plistlib.loads(blob)
        objects = plist_obj.get("$objects", [])
        for item in objects:
            if isinstance(item, dict):
                for key in ("LastModified", "Birth", "LastStatusChange"):
                    val = item.get(key)
                    if isinstance(val, (int, float)) and val > 0:
                        return datetime.fromtimestamp(val, tz=timezone.utc).astimezone()
                    if isinstance(val, datetime):
                        return val
    except Exception:
        return None
    return None


def extract_exif_date(file_path: Path) -> Optional[datetime]:
    """Read EXIF creation date from image files if Pillow is installed."""
    if not HAS_PIL:
        return None
    if file_path.suffix.lower() not in {".jpg", ".jpeg", ".tiff", ".tif", ".webp"}:
        return None
    try:
        with Image.open(file_path) as img:
            exif = img.getexif()
            if not exif:
                return None
            tag_map = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
            for tag_name in EXIF_DATE_TAGS:
                raw_val = tag_map.get(tag_name)
                if isinstance(raw_val, str):
                    clean_val = raw_val.strip().replace("-", ":")
                    try:
                        return datetime.strptime(clean_val[:19], "%Y:%m:%d %H:%M:%S")
                    except ValueError:
                        continue
    except Exception:
        return None
    return None


def resolve_timestamp(
    extracted_file: Path,
    plist_dt: Optional[datetime],
    fallback_dt: datetime,
) -> datetime:
    """Determine best chronological timestamp: EXIF -> Manifest metadata -> file mtime."""
    exif_dt = extract_exif_date(extracted_file)
    if exif_dt:
        return exif_dt
    if plist_dt:
        return plist_dt
    return fallback_dt


def safe_target_path(target_dir: Path, filename: str) -> Path:
    """Avoid overwriting files with identical names in the same date bucket."""
    sanitized = "".join(c if c not in '<>:"/\\|?*' else "_" for c in filename).strip()
    if not sanitized:
        sanitized = "unnamed_file"
    candidate = target_dir / sanitized
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    counter = 1
    while candidate.exists():
        candidate = target_dir / f"{stem}_{counter}{suffix}"
        counter += 1
    return candidate


def extract_notes_summary(notes_sqlite: Path, output_dir: Path) -> int:
    """Parse Apple Notes NoteStore.sqlite (when readable) into clean Markdown files."""
    if not notes_sqlite.exists():
        return 0
    exported = 0
    try:
        conn = sqlite3.connect(f"file:{notes_sqlite}?mode=ro", uri=True)
        cur = conn.cursor()
        cur.execute(
            "SELECT ZTITLE1, ZSNIPPET, ZCREATIONDATE1, ZMODIFICATIONDATE1 "
            "FROM ZICCLOUDSYNCINGOBJECT WHERE ZTITLE1 IS NOT NULL"
        )
        rows = cur.fetchall()
        conn.close()

        # Apple CoreData epoch starts 2001-01-01
        apple_epoch = 978307200
        for idx, (title, snippet, c_ts, m_ts) in enumerate(rows, start=1):
            ts = m_ts or c_ts
            if isinstance(ts, (int, float)) and ts > 0:
                dt = datetime.fromtimestamp(apple_epoch + ts)
            else:
                dt = datetime.now()
            date_folder = dt.strftime("%Y-%m")
            dest_dir = output_dir / "03_Note_E_Documenti" / date_folder
            dest_dir.mkdir(parents=True, exist_ok=True)
            safe_title = "".join(c if c.isalnum() or c in " -_" else "_" for c in str(title))[:60].strip() or f"Note_{idx}"
            md_path = safe_target_path(dest_dir, f"{safe_title}.md")
            content = f"# {title}\n\n- **Date:** {dt.strftime('%Y-%m-%d %H:%M:%S')}\n\n---\n\n{snippet or ''}\n"
            md_path.write_text(content, encoding="utf-8")
            exported += 1
    except Exception:
        return exported
    return exported


def run_extraction(
    backup_dir: Path,
    output_dir: Path,
    password: Optional[str],
    date_format: str,
    include_raw: bool,
    dry_run: bool,
) -> None:
    manifest_plist_path = backup_dir / "Manifest.plist"
    if not manifest_plist_path.exists():
        raise FileNotFoundError(f"Manifest.plist not found in: {backup_dir}")

    with open(manifest_plist_path, "rb") as f:
        manifest_plist = plistlib.load(f)
    is_encrypted = bool(manifest_plist.get("IsEncrypted", False))

    tmp_ctx = tempfile.TemporaryDirectory(prefix="ios_backup_extract_")
    tmp_path = Path(tmp_ctx.name)

    try:
        decryptor = None
        if is_encrypted:
            if not HAS_DECRYPT:
                raise RuntimeError(
                    "Backup is encrypted, but 'iphone-backup-decrypt' is not installed. "
                    "Run: pip install iphone-backup-decrypt"
                )
            if not password:
                password = getpass.getpass("Enter iPhone backup encryption password: ")
            print("[*] Decrypting Manifest.db...")
            decryptor = EncryptedBackup(backup_directory=str(backup_dir), passphrase=password)
            manifest_db_path = tmp_path / "Manifest.db"
            decryptor.save_manifest_file(str(manifest_db_path))
        else:
            manifest_db_path = backup_dir / "Manifest.db"
            if not manifest_db_path.exists():
                raise FileNotFoundError(f"Manifest.db not found in: {backup_dir}")

        conn = sqlite3.connect(f"file:{manifest_db_path}?mode=ro", uri=True)
        cur = conn.cursor()
        # flags == 1 denotes regular files (excluding directories and symlinks)
        cur.execute("SELECT fileID, domain, relativePath, flags, file FROM Files WHERE flags = 1")
        records = cur.fetchall()
        conn.close()

        print(f"[*] Found {len(records)} indexed files in Manifest.db")
        output_dir.mkdir(parents=True, exist_ok=True)

        index_rows = []
        stats: Dict[str, int] = {
            "01_Media_Foto_Video": 0,
            "02_Messaggi_E_Chat": 0,
            "03_Note_E_Documenti": 0,
            "04_Audio_E_Chiamate": 0,
            "05_Raw_Export": 0,
            "skipped": 0,
            "errors": 0,
        }
        notestore_candidates = []

        for idx, (file_id, domain, rel_path, _flags, file_blob) in enumerate(records, start=1):
            filename = Path(rel_path).name if rel_path else file_id
            category = classify_record(domain, rel_path, filename)

            if category == "05_Raw_Export" and not include_raw:
                stats["skipped"] += 1
                continue

            plist_dt = extract_plist_mtime(file_blob)
            date_bucket = (plist_dt or datetime.now()).strftime(date_format)

            if dry_run:
                stats[category] += 1
                continue

            staged_file = tmp_path / file_id
            try:
                if is_encrypted and decryptor is not None:
                    decryptor.extract_file(
                        relative_path=rel_path,
                        domain=domain,
                        output_filename=str(staged_file),
                    )
                else:
                    raw_source = backup_dir / file_id[:2] / file_id
                    if not raw_source.exists():
                        stats["skipped"] += 1
                        continue
                    shutil.copy2(raw_source, staged_file)

                if not staged_file.exists():
                    stats["skipped"] += 1
                    continue

                fallback_dt = datetime.fromtimestamp(staged_file.stat().st_mtime)
                final_dt = resolve_timestamp(staged_file, plist_dt, fallback_dt)
                date_bucket = final_dt.strftime(date_format)

                target_dir = output_dir / category / date_bucket
                target_dir.mkdir(parents=True, exist_ok=True)
                target_file = safe_target_path(target_dir, filename)

                shutil.move(str(staged_file), str(target_file))
                if plist_dt:
                    ts = plist_dt.timestamp()
                    os.utime(target_file, (ts, ts))

                if filename.lower() == "notestore.sqlite":
                    notestore_candidates.append(target_file)

                stats[category] += 1
                index_rows.append({
                    "file_id": file_id,
                    "category": category,
                    "date_bucket": date_bucket,
                    "timestamp": final_dt.isoformat(),
                    "domain": domain,
                    "original_path": rel_path,
                    "exported_path": str(target_file.relative_to(output_dir)),
                })

            except Exception as exc:
                stats["errors"] += 1
                if staged_file.exists():
                    staged_file.unlink(missing_ok=True)
                if idx <= 10:
                    print(f"[!] Warning on {rel_path}: {exc}", file=sys.stderr)

            if idx % 500 == 0:
                print(f"    Processed {idx}/{len(records)} entries...")

        # Parse readable Markdown summaries from Apple Notes SQLite if present
        notes_md_count = 0
        if not dry_run:
            for ns_path in notestore_candidates:
                notes_md_count += extract_notes_summary(ns_path, output_dir)

            # Write audit manifest CSV + JSON
            manifest_csv = output_dir / "extraction_index.csv"
            with open(manifest_csv, "w", newline="", encoding="utf-8") as cf:
                writer = csv.DictWriter(
                    cf,
                    fieldnames=[
                        "file_id", "category", "date_bucket", "timestamp",
                        "domain", "original_path", "exported_path"
                    ],
                )
                writer.writeheader()
                writer.writerows(index_rows)

            summary_json = output_dir / "extraction_summary.json"
            summary_json.write_text(
                json.dumps(
                    {
                        "source_backup": str(backup_dir),
                        "encrypted": is_encrypted,
                        "date_grouping": date_format,
                        "notes_markdown_generated": notes_md_count,
                        "counts": stats,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

        print("\n=== Extraction Summary ===")
        for key, val in stats.items():
            print(f"  {key:<22}: {val}")
        if not dry_run and notes_md_count:
            print(f"  {'notes_md_summaries':<22}: {notes_md_count}")
        if not dry_run:
            print(f"\n[+] Output directory: {output_dir}")
            print(f"[+] Full file index : {output_dir / 'extraction_index.csv'}")

    finally:
        tmp_ctx.cleanup()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract local iPhone backups on macOS and organize files by category and date."
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List all local iPhone backups found in ~/Library/Application Support/MobileSync/Backup",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        help="Path to specific iPhone backup folder (defaults to most recent local backup)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path.cwd() / "iPhone_Backup_Organized",
        help="Destination folder for categorized files (default: ./iPhone_Backup_Organized)",
    )
    parser.add_argument(
        "--password",
        type=str,
        default=None,
        help="Encryption password for encrypted Finder backups (if omitted, prompts securely)",
    )
    parser.add_argument(
        "--date-format",
        type=str,
        default="%Y-%m",
        help="Subfolder date grouping format using strftime (e.g. '%%Y-%%m' or '%%Y/%%Y-%%m-%%d')",
    )
    parser.add_argument(
        "--skip-raw",
        action="store_true",
        help="Skip uncategorized system/app files (05_Raw_Export) and extract only core categories",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate classification and count files without writing anything to disk",
    )

    args = parser.parse_args()
    backups = list_local_backups(DEFAULT_BACKUP_ROOT)

    if args.list:
        if not backups:
            print(f"No backups found in {DEFAULT_BACKUP_ROOT}")
            print("Tip: Grant Full Disk Access to Terminal in System Settings > Privacy & Security.")
            return
        print(f"Found {len(backups)} local backup(s):\n")
        for b in backups:
            enc_label = "Encrypted" if b["is_encrypted"] else "Unencrypted"
            print(f"- UDID       : {b['udid']}")
            print(f"  Device     : {b['device_name']} (iOS {b['product_version']})")
            print(f"  Last Backup: {b['last_backup']} [{enc_label}]")
            print(f"  Path       : {b['path']}\n")
        return

    target_backup = args.backup_dir
    if target_backup is None:
        if not backups:
            print(
                f"Error: No local backups found in {DEFAULT_BACKUP_ROOT}. "
                "Specify --backup-dir explicitly or grant Terminal Full Disk Access.",
                file=sys.stderr,
            )
            sys.exit(1)
        target_backup = backups[-1]["path"]
        print(f"[*] Auto-selected backup: {target_backup.name}")

    run_extraction(
        backup_dir=target_backup.expanduser().resolve(),
        output_dir=args.output_dir.expanduser().resolve(),
        password=args.password,
        date_format=args.date_format,
        include_raw=not args.skip_raw,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
