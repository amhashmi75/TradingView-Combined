"""
n8n File Uploader v2 - Images + Data Files
Uploads chart images AND corresponding CSV data files to n8n webhook.
Matches files by symbol and period (3M, 1Y, 5Y).
Optionally sends only new CSV rows (delta) using a last-upload baseline.
"""

import os
import json
import requests
import re
import csv
import tempfile
from pathlib import Path
from typing import List, Dict, Optional, Tuple, Literal
from urllib.parse import urlparse
from datetime import datetime
import mimetypes


class ChartFileSet:
    """Represents a matched set of image + CSV for a single timeframe."""
    def __init__(self, symbol: str, period: str):
        self.symbol = symbol
        self.period = period
        self.image_path: Optional[Path] = None
        self.csv_path: Optional[Path] = None
        # Delta upload: path to send (temp delta/zeros or original), original path for archive rotation
        self.csv_path_to_send: Optional[Path] = None
        self.csv_original_path: Optional[Path] = None
        self.skip_upload: bool = False  # True when zero new rows and when_no_new_rows == "skip"
    
    def is_complete(self) -> bool:
        """Check if both image and CSV are present."""
        return self.image_path is not None and self.csv_path is not None
    
    def __repr__(self):
        return f"ChartFileSet({self.symbol}_{self.period}: img={self.image_path.name if self.image_path else 'None'}, csv={self.csv_path.name if self.csv_path else 'None'})"


class N8NUploader:
    def __init__(self, config_path: str = "n8n_config.json"):
        """Initialize the n8n uploader with configuration."""
        self.config = self.load_config(config_path)
        self.webhook_url = self.config.get("webhook_url", "")
        self.image_folder = self.config.get("image_folder", "")
        self.csv_folder = self.config.get("csv_folder", "")
        self.archive_folder = self.config.get("archive_folder", "")
        self.csv_archive_folder = self.config.get("csv_archive_folder", "")
        self.delete_after_upload = self.config.get("delete_after_upload", False)
        self.file_field_name = self.config.get("file_field_name", "file")
        self.headers = self.config.get("headers", {})
        self.require_complete_sets = self.config.get("require_complete_sets", True)
        self.skip_periods = self.config.get("skip_periods", ["1M"])  # Skip 1M by default
        self.csv_last_upload_folder = self.config.get("csv_last_upload_folder", "")
        self.when_no_new_rows = self.config.get("when_no_new_rows", "upload_zeros")
        if self.when_no_new_rows not in ("skip", "upload_zeros"):
            raise ValueError("when_no_new_rows must be 'skip' or 'upload_zeros'")
        
        # Validate configuration
        if not self.webhook_url:
            raise ValueError("webhook_url is required in configuration")
        
        # Validate webhook URL format
        try:
            parsed = urlparse(self.webhook_url)
            if not parsed.scheme or not parsed.netloc:
                raise ValueError(f"Invalid webhook URL format: {self.webhook_url}")
        except Exception as e:
            raise ValueError(f"Invalid webhook URL: {str(e)}")
        
        if not self.image_folder:
            raise ValueError("image_folder is required in configuration")
        if not self.csv_folder:
            raise ValueError("csv_folder is required in configuration")
        
        # Verify archive folders exist and are accessible (non-fatal if it fails)
        if self.archive_folder:
            try:
                archive_path = Path(self.archive_folder)
                if archive_path.exists():
                    # Folder exists, verify it's accessible
                    if not archive_path.is_dir():
                        print(f"[!] Warning: Archive path exists but is not a directory: {self.archive_folder}")
                        self.archive_folder = None
                    else:
                        # Test write access by checking if we can list the directory
                        try:
                            list(archive_path.iterdir())
                            print(f"[*] Archive folder verified: {self.archive_folder}")
                        except PermissionError:
                            print(f"[!] Warning: No write access to archive folder: {self.archive_folder}")
                            print(f"[!] Archiving will be disabled.")
                            self.archive_folder = None
                else:
                    # Folder doesn't exist, try to create it
                    try:
                        os.makedirs(self.archive_folder, exist_ok=True)
                        print(f"[*] Archive folder created: {self.archive_folder}")
                    except PermissionError as e:
                        print(f"[!] Warning: Permission denied creating archive folder: {self.archive_folder}")
                        print(f"[!] Error: {str(e)}")
                        print(f"[!] Archiving will be disabled. Files will not be moved after upload.")
                        self.archive_folder = None
            except Exception as e:
                print(f"[!] Warning: Could not verify archive folder: {self.archive_folder}")
                print(f"[!] Error: {str(e)}")
                print(f"[!] Archiving will be disabled.")
                self.archive_folder = None
        
        if self.csv_archive_folder:
            try:
                archive_path = Path(self.csv_archive_folder)
                if archive_path.exists():
                    # Folder exists, verify it's accessible
                    if not archive_path.is_dir():
                        print(f"[!] Warning: CSV archive path exists but is not a directory: {self.csv_archive_folder}")
                        self.csv_archive_folder = None
                    else:
                        # Test write access by checking if we can list the directory
                        try:
                            list(archive_path.iterdir())
                            print(f"[*] CSV archive folder verified: {self.csv_archive_folder}")
                        except PermissionError:
                            print(f"[!] Warning: No write access to CSV archive folder: {self.csv_archive_folder}")
                            print(f"[!] CSV archiving will be disabled.")
                            self.csv_archive_folder = None
                else:
                    # Folder doesn't exist, try to create it
                    try:
                        os.makedirs(self.csv_archive_folder, exist_ok=True)
                        print(f"[*] CSV archive folder created: {self.csv_archive_folder}")
                    except PermissionError as e:
                        print(f"[!] Warning: Permission denied creating CSV archive folder: {self.csv_archive_folder}")
                        print(f"[!] Error: {str(e)}")
                        print(f"[!] CSV archiving will be disabled. Files will not be moved after upload.")
                        self.csv_archive_folder = None
            except Exception as e:
                print(f"[!] Warning: Could not verify CSV archive folder: {self.csv_archive_folder}")
                print(f"[!] Error: {str(e)}")
                print(f"[!] CSV archiving will be disabled.")
                self.csv_archive_folder = None
        
        # Last-upload folder for delta baseline (create if missing)
        if self.csv_last_upload_folder:
            try:
                last_path = Path(self.csv_last_upload_folder)
                if last_path.exists() and not last_path.is_dir():
                    print(f"[!] Warning: csv_last_upload_folder exists but is not a directory: {self.csv_last_upload_folder}")
                    self.csv_last_upload_folder = ""
                else:
                    last_path.mkdir(parents=True, exist_ok=True)
                    print(f"[*] Last-upload folder ready: {self.csv_last_upload_folder}")
            except Exception as e:
                print(f"[!] Warning: Could not create csv_last_upload_folder: {self.csv_last_upload_folder}")
                print(f"[!] Error: {str(e)}")
                self.csv_last_upload_folder = ""
    
    def load_config(self, config_path: str) -> dict:
        """Load configuration from JSON file."""
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            print(f"[!] Configuration file {config_path} not found. Creating default config...")
            default_config = {
                "webhook_url": "http://localhost:5678/webhook/tradingview-upload",
                "image_folder": "C:\\Users\\Aijaz\\Downloads\\TradingView",
                "csv_folder": "D:\\Cursor Projects\\Data Tradingview\\downloads",
                "csv_last_upload_folder": "",
                "archive_folder": "C:\\Users\\Aijaz\\Downloads\\TradingView\\Archive",
                "csv_archive_folder": "D:\\Cursor Projects\\Data Tradingview\\downloads\\Archive",
                "when_no_new_rows": "upload_zeros",
                "delete_after_upload": False,
                "file_field_name": "file",
                "require_complete_sets": True,
                "skip_periods": ["1M"],
                "headers": {},
                "additional_data": {}
            }
            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(default_config, f, indent=4)
            print(f"[*] Please edit {config_path} with your settings and run again.")
            return default_config
    
    def parse_image_filename(self, filename: str) -> Optional[Tuple[str, str]]:
        """
        Parse image filename to extract symbol and period.
        Expected format: KWEB_3M_20251220_062358.png
        Returns: (symbol, period) or None if parsing fails
        """
        # Remove extension
        name = Path(filename).stem
        
        # Pattern: SYMBOL_PERIOD_DATE_TIME
        # Example: KWEB_3M_20251220_062358
        pattern = r'^([A-Z]+)_(\d+[MY])_\d+_\d+$'
        match = re.match(pattern, name)
        
        if match:
            symbol = match.group(1)
            period = match.group(2)
            return (symbol, period)
        
        return None
    
    def parse_csv_filename(self, filename: str) -> Optional[Tuple[str, str]]:
        """
        Parse CSV filename to extract symbol and period.
        Expected format: 2025-12-19T22-24-46-416Z_3M_BATS_KWEB_60.csv
        Returns: (symbol, period) or None if parsing fails
        """
        # Remove extension
        name = Path(filename).stem
        
        # Pattern: TIMESTAMP_PERIOD_EXCHANGE_SYMBOL_INTERVAL
        # Example: 2025-12-19T22-24-46-416Z_3M_BATS_KWEB_60
        pattern = r'^[\d\-T:Z]+_(\d+[MY])_[A-Z]+_([A-Z]+)_\w+$'
        match = re.match(pattern, name)
        
        if match:
            period = match.group(1)
            symbol = match.group(2)
            return (symbol, period)
        
        return None
    
    def get_baseline_path(self, symbol: str, period: str) -> Optional[Path]:
        """Return path to baseline CSV in last-upload folder, or None if not configured or missing."""
        if not self.csv_last_upload_folder:
            return None
        path = Path(self.csv_last_upload_folder) / f"{symbol}_{period}_last.csv"
        return path if path.exists() else None
    
    def _parse_time(self, value: str):
        """Parse time column: ISO with timezone (3M) or date-only (1Y, 5Y). Returns comparable value or None."""
        if not value or not value.strip():
            return None
        s = value.strip()
        try:
            if "T" in s:
                # ISO with timezone, e.g. 2025-07-03T02:00:00+08:00
                s = s.replace("Z", "+00:00")
                return datetime.fromisoformat(s)
            # Date only, e.g. 2024-08-12
            return datetime.fromisoformat(s + "T00:00:00")
        except (ValueError, TypeError):
            return None
    
    def compute_csv_delta(
        self, latest_path: Path, baseline_path: Optional[Path]
    ) -> Tuple[Path, Literal["full", "delta", "zeros"]]:
        """
        Compare latest CSV to baseline; return (path_to_send, kind).
        kind: "full" (no baseline or send all), "delta" (new rows only), "zeros" (header only).
        """
        if not latest_path.exists():
            return (latest_path, "full")
        if not baseline_path or not baseline_path.exists():
            return (latest_path, "full")
        
        try:
            with open(latest_path, "r", encoding="utf-8", newline="") as f:
                reader = csv.reader(f)
                header = next(reader, None)
                if not header:
                    return (latest_path, "full")
                latest_rows = list(reader)
            with open(baseline_path, "r", encoding="utf-8", newline="") as f:
                reader = csv.reader(f)
                next(reader, None)  # skip header
                baseline_rows = list(reader)
        except (OSError, csv.Error) as e:
            print(f"  [!] Could not read CSV for delta: {e}")
            return (latest_path, "full")
        
        time_idx = 0
        max_baseline = None
        for row in baseline_rows:
            if len(row) <= time_idx:
                continue
            t = self._parse_time(row[time_idx])
            if t is not None:
                if max_baseline is None or t > max_baseline:
                    max_baseline = t
        if max_baseline is None:
            # Empty or unparseable baseline -> treat all as new
            return (latest_path, "full")
        
        new_rows = []
        for row in latest_rows:
            if len(row) <= time_idx:
                new_rows.append(row)
                continue
            t = self._parse_time(row[time_idx])
            if t is None:
                new_rows.append(row)
                continue
            if t > max_baseline:
                new_rows.append(row)
        
        if not new_rows:
            # Header-only (zeros) for upload_zeros path
            fd, temp_path = tempfile.mkstemp(suffix=".csv", prefix="delta_")
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f)
                    w.writerow(header)
                return (Path(temp_path), "zeros")
            except Exception:
                os.close(fd)
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
                return (latest_path, "full")
        
        fd, temp_path = tempfile.mkstemp(suffix=".csv", prefix="delta_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(header)
                w.writerows(new_rows)
            return (Path(temp_path), "delta")
        except Exception:
            os.close(fd)
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            return (latest_path, "full")
    
    def prepare_upload_sets(self, file_sets: Dict[str, ChartFileSet]) -> Dict[str, ChartFileSet]:
        """
        For each set with CSV, compute delta and set csv_path_to_send, csv_original_path, skip_upload.
        Returns the same dict (mutated); callers should upload only non-skip_upload sets.
        """
        self._temp_csv_paths = []
        temp_paths_to_clean: List[Path] = []
        for key, file_set in file_sets.items():
            file_set.skip_upload = False
            file_set.csv_path_to_send = None
            file_set.csv_original_path = None
            if not file_set.csv_path:
                continue
            baseline_path = self.get_baseline_path(file_set.symbol, file_set.period)
            path_to_send, kind = self.compute_csv_delta(file_set.csv_path, baseline_path)
            file_set.csv_original_path = file_set.csv_path
            if kind == "zeros" and self.when_no_new_rows == "skip":
                file_set.skip_upload = True
                if path_to_send != file_set.csv_path and path_to_send.exists():
                    try:
                        path_to_send.unlink()
                    except OSError:
                        pass
                continue
            if path_to_send != file_set.csv_path:
                file_set.csv_path_to_send = path_to_send
                temp_paths_to_clean.append(path_to_send)
            # else: full file, use csv_path as-is
        self._temp_csv_paths = temp_paths_to_clean
        return file_sets
    
    def get_files_to_upload(self) -> Dict[str, ChartFileSet]:
        """
        Scan both folders and match images with CSVs.
        Returns dict keyed by "SYMBOL_PERIOD" with ChartFileSet values.
        """
        file_sets: Dict[str, ChartFileSet] = {}
        
        # Scan image folder
        if os.path.exists(self.image_folder):
            for item in os.listdir(self.image_folder):
                item_path = Path(self.image_folder) / item
                if item_path.is_file() and item_path.suffix.lower() in ['.png', '.jpg', '.jpeg', '.gif', '.webp']:
                    parsed = self.parse_image_filename(item)
                    if parsed:
                        symbol, period = parsed
                        
                        # Skip excluded periods
                        if period in self.skip_periods:
                            print(f"[*] Skipping image with {period} period: {item}")
                            continue
                        
                        key = f"{symbol}_{period}"
                        if key not in file_sets:
                            file_sets[key] = ChartFileSet(symbol, period)
                        file_sets[key].image_path = item_path
                    else:
                        print(f"[?] Could not parse image filename: {item}")
        else:
            print(f"[!] Image folder does not exist: {self.image_folder}")
            print(f"[!] Suggestions:")
            print(f"[!]   1. Check if images have been generated by tradingview_bot.py")
            print(f"[!]   2. Create the folder manually if needed")
            print(f"[!]   3. Update 'image_folder' path in n8n_config_v2.json if images are elsewhere")
            if self.require_complete_sets:
                print(f"[!]   4. Set 'require_complete_sets' to false in config to upload CSVs without images")
        
        # Scan CSV folder
        if os.path.exists(self.csv_folder):
            for item in os.listdir(self.csv_folder):
                item_path = Path(self.csv_folder) / item
                if item_path.is_file() and item_path.suffix.lower() == '.csv':
                    parsed = self.parse_csv_filename(item)
                    if parsed:
                        symbol, period = parsed
                        
                        # Skip excluded periods
                        if period in self.skip_periods:
                            print(f"[*] Skipping CSV with {period} period: {item}")
                            continue
                        
                        key = f"{symbol}_{period}"
                        if key not in file_sets:
                            file_sets[key] = ChartFileSet(symbol, period)
                        file_sets[key].csv_path = item_path
                    else:
                        print(f"[?] Could not parse CSV filename: {item}")
        else:
            print(f"[!] CSV folder does not exist: {self.csv_folder}")
        
        return file_sets
    
    def upload_batch(self, file_sets: Dict[str, ChartFileSet]) -> bool:
        """Upload all matched files in a single request. Uses delta/zeros paths when set."""
        try:
            files_list = []
            uploaded_paths = []  # (type, path_for_archive_or_rotation, optional_sent_from_path)
            
            # Collect all files (skip sets marked skip_upload)
            for key, file_set in sorted(file_sets.items()):
                if getattr(file_set, "skip_upload", False):
                    print(f"  [*] Skipping set (no new rows): {key}")
                    continue
                if self.require_complete_sets and not file_set.is_complete():
                    print(f"[!] Skipping incomplete set: {key}")
                    continue
                
                # Add image if present
                if file_set.image_path:
                    with open(file_set.image_path, 'rb') as f:
                        content = f.read()
                    mime_type, _ = mimetypes.guess_type(str(file_set.image_path))
                    if not mime_type:
                        mime_type = 'image/png'
                    files_list.append((self.file_field_name, (file_set.image_path.name, content, mime_type)))
                    uploaded_paths.append(('image', file_set.image_path, None))
                    print(f"  [+] Added image: {file_set.image_path.name}")
                
                # Add CSV: use path_to_send or csv_path; always use original filename
                csv_path = getattr(file_set, "csv_path_to_send", None) or file_set.csv_path
                csv_original = getattr(file_set, "csv_original_path", None) or file_set.csv_path
                csv_filename = file_set.csv_path.name
                if csv_path and csv_path.exists():
                    with open(csv_path, 'rb') as f:
                        content = f.read()
                    files_list.append((self.file_field_name, (csv_filename, content, 'text/csv')))
                    uploaded_paths.append(('csv', csv_original, csv_path))
                    print(f"  [+] Added CSV: {csv_filename}")
            
            if not files_list:
                print("[!] No files to upload.")
                return False
            
            print(f"\n[>] Uploading {len(files_list)} files in batch...")
            
            # Add any additional data
            data = self.config.get("additional_data", {})
            
            # Make POST request
            response = requests.post(
                self.webhook_url,
                files=files_list,
                data=data,
                headers=self.headers,
                timeout=180  # 3 minutes for large batches
            )
            
            if response.status_code in [200, 201, 202]:
                print(f"[+] Successfully uploaded {len(files_list)} files!")
                if response.text:
                    print(f"[+] Server response: {response.text[:200]}")
                
                # Archive / rotate after successful upload
                archived_count = 0
                for entry in uploaded_paths:
                    file_type = entry[0]
                    file_path = entry[1]
                    sent_from = entry[2] if len(entry) >= 3 else None
                    if file_type == "image" and self.archive_folder:
                        if self.archive_file(file_path, self.archive_folder):
                            archived_count += 1
                    elif file_type == "csv":
                        # Rotation: old baseline -> full archive; latest -> last_upload
                        if self.csv_last_upload_folder and self.csv_archive_folder:
                            baseline_path = None
                            for key, fs in file_sets.items():
                                if getattr(fs, "csv_original_path", None) == file_path:
                                    baseline_path = self.get_baseline_path(fs.symbol, fs.period)
                                    break
                            if baseline_path and baseline_path.exists():
                                if self.archive_file(baseline_path, self.csv_archive_folder):
                                    archived_count += 1
                            # Move latest (downloaded file) to last_upload as new baseline
                            last_name = None
                            for key, fs in file_sets.items():
                                if getattr(fs, "csv_original_path", None) == file_path:
                                    last_name = f"{fs.symbol}_{fs.period}_last.csv"
                                    break
                            if last_name:
                                dest = Path(self.csv_last_upload_folder) / last_name
                                try:
                                    os.makedirs(self.csv_last_upload_folder, exist_ok=True)
                                    if file_path.exists():
                                        os.rename(file_path, dest)
                                        print(f"  [>] Baseline updated: {dest.name}")
                                        archived_count += 1
                                except Exception as e:
                                    print(f"  [-] Error moving to last-upload: {e}")
                        elif self.csv_archive_folder:
                            if self.archive_file(file_path, self.csv_archive_folder):
                                archived_count += 1
                    elif self.delete_after_upload:
                        if self.delete_file(file_path):
                            archived_count += 1
                    # Clean up temp delta/zeros file
                    if sent_from and sent_from != file_path and sent_from.exists():
                        try:
                            sent_from.unlink()
                        except OSError:
                            pass
                
                if archived_count > 0:
                    print(f"[+] Archived/rotated {archived_count} file(s)")
                
                return True
            else:
                print(f"[-] Upload failed: HTTP {response.status_code}")
                print(f"[-] Response: {response.text[:500]}")
                if response.status_code == 413:
                    print("[-] Error: Payload too large. Consider uploading fewer files per batch.")
                elif response.status_code == 404:
                    print("[-] Error: Webhook URL not found. Please verify the URL is correct.")
                elif response.status_code >= 500:
                    print("[-] Error: Server error. The n8n webhook may be experiencing issues.")
                return False
                
        except requests.exceptions.RequestException as e:
            print(f"[-] Network error: {str(e)}")
            return False
        except Exception as e:
            print(f"[-] Error: {str(e)}")
            import traceback
            traceback.print_exc()
            return False
    
    def archive_file(self, file_path: Path, archive_folder: str) -> bool:
        """Move file to archive folder."""
        try:
            archive_path = Path(archive_folder) / file_path.name
            
            # Handle duplicates
            counter = 1
            while archive_path.exists():
                archive_path = Path(archive_folder) / f"{file_path.stem}_{counter}{file_path.suffix}"
                counter += 1
            
            os.makedirs(archive_folder, exist_ok=True)
            os.rename(file_path, archive_path)
            print(f"  [>] Archived: {file_path.name}")
            return True
        except Exception as e:
            print(f"  [-] Error archiving {file_path.name}: {str(e)}")
            return False
    
    def delete_file(self, file_path: Path) -> bool:
        """Delete file after upload."""
        try:
            os.remove(file_path)
            print(f"  [>] Deleted: {file_path.name}")
            return True
        except Exception as e:
            print(f"  [-] Error deleting {file_path.name}: {str(e)}")
            return False
    
    def run(self):
        """Main execution."""
        print("\n" + "=" * 70)
        print("  n8n Chart Uploader v2 - Images + Data Files")
        print("=" * 70)
        print(f"Image Folder:  {self.image_folder}")
        print(f"CSV Folder:    {self.csv_folder}")
        print(f"Webhook URL:   {self.webhook_url}")
        print(f"Skip Periods:  {self.skip_periods}")
        print(f"Require Complete Sets: {self.require_complete_sets}")
        if self.csv_last_upload_folder:
            print(f"Last-Upload:   {self.csv_last_upload_folder}")
            print(f"When no new rows: {self.when_no_new_rows}")
        print("=" * 70 + "\n")
        
        # Get and match files
        print("[*] Scanning folders and matching files...\n")
        file_sets = self.get_files_to_upload()
        
        if not file_sets:
            print("[*] No matching files found.")
            return
        
        # Report what was found
        print(f"\n[*] Found {len(file_sets)} file set(s):\n")
        complete_count = 0
        for key, file_set in sorted(file_sets.items()):
            status = "[OK] Complete" if file_set.is_complete() else "[X] Incomplete"
            if file_set.is_complete():
                complete_count += 1
            print(f"  {key}: {status}")
            if file_set.image_path:
                print(f"    Image: {file_set.image_path.name}")
            if file_set.csv_path:
                print(f"    CSV:   {file_set.csv_path.name}")
        
        print(f"\n[*] Complete sets: {complete_count}/{len(file_sets)}")
        
        if self.require_complete_sets and complete_count == 0:
            print("[!] No complete sets to upload (require_complete_sets=True)")
            print("[!] Options:")
            print("[!]   1. Generate images using tradingview_bot.py first")
            print("[!]   2. Set 'require_complete_sets' to false in n8n_config_v2.json to upload CSVs only")
            return
        
        # Prepare delta: compare to last-upload baseline, set path_to_send / skip_upload
        if self.csv_last_upload_folder:
            print("[*] Computing delta vs last-upload baseline...\n")
            self.prepare_upload_sets(file_sets)
            skipped = sum(1 for fs in file_sets.values() if getattr(fs, "skip_upload", False))
            if skipped:
                print(f"[*] Skipping {skipped} set(s) with no new rows (when_no_new_rows={self.when_no_new_rows})\n")
        
        # Upload
        print("\n" + "-" * 70)
        success = self.upload_batch(file_sets)
        # Clean up any temp delta/zeros files that weren't already removed
        for p in getattr(self, "_temp_csv_paths", []):
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        self._temp_csv_paths = []
        
        print("\n" + "=" * 70)
        print(f"[{'OK' if success else 'FAIL'}] Upload {'Complete!' if success else 'Failed!'}")
        print("=" * 70 + "\n")


def main():
    """Entry point."""
    import sys
    
    config_path = sys.argv[1] if len(sys.argv) > 1 else "n8n_config.json"
    
    try:
        uploader = N8NUploader(config_path)
        uploader.run()
    except ValueError as e:
        print(f"[!] Configuration Error: {str(e)}")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n[!] Interrupted by user.")
        sys.exit(1)
    except Exception as e:
        print(f"[!] Unexpected error: {str(e)}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
