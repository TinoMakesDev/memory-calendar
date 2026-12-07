"""trash, hashing, dates, thumbnails, scan workers.

Part of Memory Calendar. See ARCHITECTURE.md for the layer order.
Generated from the v2 monolith; keep changes inside this layer's responsibility.
"""

from .core import *  # noqa: F401,F403
from .storage import *  # noqa: F401,F403
from .render import *  # noqa: F401,F403
from .gallery_model import *  # noqa: F401,F403
from .showcase import *  # noqa: F401,F403
from .geo import *  # noqa: F401,F403
from .i18n import *  # noqa: F401,F403



def move_to_trash(filepath, max_retries=5):  # 10 retries x 0.15s
#   = 1.5s freeze per locked file; 5 retries = 0.75s worst-case
#   (transient AV scans are usually <0.5s)
    for i in range(max_retries):
        try:
            if not filepath:
                logger.warning("move_to_trash: empty filepath")
                return False, None, Exception("empty filepath")
            if not os.path.exists(filepath):
                # (P1): distinguish "file truly deleted"
                # from "external drive disconnected". Without this
                # check, disconnecting a drive mid-delete makes
                # os.path.exists()==False -> reported as "success"
                # -> calendar purged while file remains on disk.
                # Same defence as _watch_cut_files
                # (_file_confirmed_missing).
                _parent = os.path.dirname(filepath) or "."
                try:
                    _parent_ok = (os.path.isdir(_parent)
                                  and os.access(_parent, os.R_OK))
                except OSError:
                    _parent_ok = False
                if not _parent_ok:
                    logger.warning(
                        f"move_to_trash: parent inaccessible "
                        f"(drive offline?): {filepath}")
                    return (False, None,
                            Exception("parent inaccessible"))
                return True, None, None
            _orig_mode = None
            try:
                _orig_mode = os.stat(filepath).st_mode
                os.chmod(filepath, _orig_mode | stat.S_IWRITE)
            except OSError:
                pass
            base = os.path.basename(filepath)
            ts = int(time.time() * 1000000)
            # (P0): collision-safe name. Two files with the
            # same basename arriving in the same microsecond would
            # make shutil.move OVERWRITE the earlier trash file -
            # real data loss. Bump a numeric suffix until free.
            _name = f"mc_{ts}_{base}"
            trash_path = str(TRASH_DIR / _name)
            _n = 1
            while os.path.exists(trash_path):
                trash_path = str(TRASH_DIR / f"mc_{ts}_{_n}_{base}")
                _n += 1
                if _n > 1000:
                    # pathological - bail out instead of loop
                    raise OSError(
                        f"trash name collision for {base}")
            try:
                shutil.move(filepath, trash_path)
            except Exception:
                # [PATCH-1.1-FIX10-04] restore original mode on failed move
                if _orig_mode is not None and os.path.exists(filepath):
                    try: os.chmod(filepath, _orig_mode)
                    except OSError: pass
                raise
            # NB-134: preserve original read-only mode in trash so
            # Ctrl+Z restore returns the file with its intended mode.
            if _orig_mode is not None:
                try:
                    os.chmod(trash_path, _orig_mode)
                except OSError:
                    pass
            logger.info(f"move_to_trash OK: {filepath} -> {trash_path}")
            return True, trash_path, None
        except FileNotFoundError as _fnf:
            # (P2): distinguish "source gone" (race, success)
            # from "trash destination unavailable". In the latter
            # case source still exists -- reporting success would
            # purge the calendar entry while file remains.
            if os.path.exists(filepath):
                logger.warning(
                    f"move_to_trash: FileNotFoundError but "
                    f"source exists (trash unavailable?): "
                    f"{filepath}: {_fnf}")
                return False, None, _fnf
            # (P1 data-loss-adjacent): same parent-dir
            # accessibility check as G32 initial-miss branch.
            # Disconnected drive between initial exists() check
            # and shutil.move() -> both raise FileNotFoundError.
            # Reporting success would purge the calendar entry
            # while file remains on the (offline) drive.
            _parent = os.path.dirname(filepath) or "."
            try:
                _parent_ok = (os.path.isdir(_parent)
                              and os.access(_parent, os.R_OK))
            except OSError:
                _parent_ok = False
            if not _parent_ok:
                logger.warning(
                    f"move_to_trash: FileNotFoundError + "
                    f"parent inaccessible (drive offline?): "
                    f"{filepath}")
                return False, None, _fnf
            return True, None, None
        except PermissionError as e:
            logger.warning(f"move_to_trash PermissionError ({i+1}/{max_retries}): {filepath}: {e}")
            if i == max_retries - 1:
                return False, None, e
            time.sleep(0.15)
        except Exception as e:
            logger.warning(f"move_to_trash exception: {filepath}: {e}")
            return False, None, e
    return False, None, Exception("Unknown")


def restore_from_trash(trash_path, original_path):
    try:
        os.makedirs(os.path.dirname(original_path) or ".", exist_ok=True)
        if os.path.exists(original_path):
            return False, Exception(t("trash_restore_error"))
        # [PATCH-1.1-FIX10-02] atomic restore for cross-FS safety
        dir_ = os.path.dirname(original_path) or "."
        fd, tmp = tempfile.mkstemp(prefix=".rst_", dir=dir_)
        os.close(fd)
        try:
            shutil.copy2(trash_path, tmp)
            os.replace(tmp, original_path)
        except Exception:
            if os.path.exists(tmp):
                try: os.remove(tmp)
                except OSError: pass
            raise
        try:
            # [PATCH-1.1-FIX16-C4] Windows cannot unlink read-only.
            if os.name == 'nt':
                os.chmod(trash_path, stat.S_IWRITE)
            os.remove(trash_path)
        except OSError:
            pass
        return True, None
    except Exception as e:
        return False, e


def clean_trash(days=7):
    """retention based on TIME FILE ENTERED TRASH, not original mtime.

    `shutil.move` preserves the source file's mtime. A photo taken 2 years
    ago that the user just deleted would land in TRASH_DIR with mtime
    2 years ago - and _AutoCleanWorker (fires ~2s after next app start)
    would unlink it immediately, permanently. That was real data-loss for
    any deleted file older than `days`.

    Filename format from move_to_trash: f"{ts}_{base}" where ts is
    microseconds since epoch. Parse ts to determine age. Fallback to
    st_mtime for files with unrecognized names (manually placed, legacy).
    """
    try:
        cutoff = time.time() - days * 86400
        for f in TRASH_DIR.iterdir():
            if not f.is_file():
                continue
            try:
                # (tightening ): move_to_trash produces exactly
                # f"{ts}_{base}" with ts = int(time.time() * 1e6),
                # which is 16 decimal digits since 2001-09-09. The
                # previous ^\d+_ matched ANY leading digits, so
                # "2024_vacation.jpg" parsed as ts=2024 -> ts_sec=0.002
                # -> < cutoff -> DELETED. Real data-loss for user data
                # in a user-choosen trash folder.
                # Now: require 16 digits AND timestamp >= 2001-09-09
                # (1e9 seconds since epoch). Both must hold.
                # 15-17 digits covers times before 2001 and
                # after 2286. ts_sec < 1e9 guard below still
                # filters foreign files.
                m = re.match(r"^mc_(\d{15,17})_", f.name)
                if not m:
                    continue
                ts_sec = int(m.group(1)) / 1_000_000.0
                if ts_sec < 1_000_000_000:  # pre-2001-09-09, not ours
                    continue
                if ts_sec < cutoff:
                    try:
                        # [PATCH-1.1-FIX10-03] Windows read-only unlink
                        if os.name == 'nt':
                            os.chmod(f, stat.S_IWRITE)
                        f.unlink()
                    except OSError:
                        pass
            except (OSError, ValueError):
                pass
    except Exception:
        pass


# safe_remove removed 


# ============================================================
#                     FILE UTILITIES
# ============================================================
def _atomic_write_json(path, data):
    """Write JSON atomically: temp file in same dir -> os.replace."""
    import tempfile
    dir_ = os.path.dirname(str(path)) or "."
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=dir_)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
        os.replace(tmp, str(path))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _count_files_in_state(state):
    """total number of file paths across all calendars."""
    try:
        total = 0
        for cal in state.get("calendars", {}).values():
            for files in cal.values():
                total += len(files)
        # (P1 data-loss-adjacent): count categories too.
        # Otherwise the automatic-backup threshold (drop >5% or
        # to zero) never fires when only events are lost -- e.g.
        # corrupted categories on load, sanitize drops them,
        # _do_save_json writes empty categories back with no
        # backup (file_count unchanged -> no threshold). User
        # loses event assignments silently. Including categories
        # in the count keeps the trigger consistent with actual
        # data loss.
        #
        # (P1 regression): total-only counting DILUTES the
        # calendar-only threshold. Example: 100 cal + 100 cat;
        # deleting 6 cal files (6% cal drop) is only 3% total
        # drop -> no backup (fired because cal-only count
        # was 100->94). Use _count_files_in_state_split() in
        # _do_save_json to preserve both signals independently.
        for files in state.get("categories", {}).values():
            total += len(files)
        return total
    except Exception:
        return -1


def _count_files_in_state_split(state):
    """returns (calendar_count, category_count).

    -1, -1 on any error. Used by _do_save_json to fire backup when
    EITHER calendar OR category count drops >5% independently.
    Prevents regression where merging both into one count
    diluted calendar-only deletions when categories were large.
    """
    try:
        cal = 0
        for c in state.get("calendars", {}).values():
            for files in c.values():
                cal += len(files)
        cat = 0
        for files in state.get("categories", {}).values():
            cat += len(files)
        return cal, cat
    except Exception as _e:
        # NB-109: at least log. Previously silent -1 masked MemoryError
        # / data corruption vs "no data".
        logger.debug(f"_count_files_in_state_split failed: {_e}")
        return -1, -1


def _count_files_in_json_split(path):
    """split counts from on-disk JSON. (-1, -1) on error."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return _count_files_in_state_split(json.load(f))
    except Exception as _e:
        # NB-109: log so genuine failures are distinguishable from
        # "no file yet".
        logger.debug(f"_count_files_in_json_split failed: {_e}")
        return -1, -1


def _count_files_in_json(path):
    """total file paths in an on-disk state file. -1 on error."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return _count_files_in_state(data)
    except Exception:
        return -1


def _safe_backup_mtime(p):
    """(NB-16): sort key tolerant to concurrent unlink."""
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _cleanup_backups(keep=BACKUP_KEEP):
    try:
        # NB-16: sort by mtime, not lexicographic. Collision-
        # suffixed files (_1, _2) share the base file's second but
        # sort AFTER it as strings - wrong file was retired.
        files = sorted(BACKUP_DIR.glob("calendar_data_*.json"),
                       key=_safe_backup_mtime)
        if len(files) <= keep:
            return
        for f in files[:-keep]:
            try:
                f.unlink()
            except OSError:
                pass
    except Exception:
        pass


def _backup_calendar_data(path, reason=""):
    """copy current state file into BACKUP_DIR with timestamp.
    Safe to call on non-existent file (returns None).

    NB-94: atomic write via tempfile + os.replace. Previously
    shutil.copy2 left a partial backup file on disk-full / I/O
    error; the partial file was indistinguishable from a valid one
    until someone tried to load it (json.load would then fail in
    restore_from_backup). No data-loss risk since the original
    remains intact, but the partial consumed a slot in BACKUP_KEEP
    and was treated as fresh by _cleanup_backups.
    """
    try:
        if not path or not os.path.exists(path):
            return None
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = BACKUP_DIR / f"calendar_data_{ts}.json"
        n = 1
        while backup.exists():
            backup = BACKUP_DIR / f"calendar_data_{ts}_{n}.json"
            n += 1
        # atomic write: temp + os.replace
        fd, tmp = tempfile.mkstemp(
            prefix=".bk_", suffix=".json", dir=str(BACKUP_DIR))
        try:
            with open(path, "rb") as src, os.fdopen(fd, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            os.replace(tmp, str(backup))
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        logger.info(f"backup created: {backup.name} ({reason})")
        _cleanup_backups()
        return backup
    except Exception as e:
        logger.error(f"backup failed: {e}")
        return False  # distinguish from None (= no source file)


def get_cache_size_mb(cache_dir):
    try:
        _s = str(cache_dir) if cache_dir is not None else ""
        if not _s or _s in (".", "") or not Path(_s).is_absolute():
            return 0.0
        _p = Path(_s)
        try:
            _p = _p.resolve()
        except Exception:
            pass
        if _p.parent == _p:
            return 0.0
        return sum(
            f.stat().st_size
            for f in Path(cache_dir).glob("*.jpg")
            if f.exists() and _CACHE_FILENAME_RE.match(f.name)
        ) / (1024 * 1024)
    except Exception:
        return 0.0


def clear_cache(cache_dir):
    # (P0): guard against empty/dot cache_dir -> CWD wipe.
    # (P0): also reject root - C:\ would glob("*.jpg") in the
    # whole drive root and unlink every JPG (real data-loss).
    try:
        _s = str(cache_dir) if cache_dir is not None else ""
        if not _s or _s in (".", ""):
            logger.warning("clear_cache: empty cache_dir, skipping")
            return 0
        _p = Path(_s)
        if not _p.is_absolute():
            logger.warning(f"clear_cache: non-absolute {_s}, skipping")
            return 0
        # (P1): resolve() to catch .. and symlink-to-root bypass
        try:
            _p = _p.resolve()
        except Exception:
            pass
        if _p.parent == _p:
            logger.warning(f"clear_cache: root {_s}, skipping")
            return 0
        # (P1): NotADirectoryError guard -- cache_dir may point
        # at a file (corrupted config, manual edit). Path.glob on a
        # file raises; previously uncaught -> UI slot crash.
        if not _p.is_dir():
            logger.warning(
                f"clear_cache: not a directory {_s}, skipping")
            return 0
    except Exception:
        return 0
    count = 0
    # (P0): only touch files WE created (same reason as
    # clean_trash prefix in /). NB-115: module-level _CACHE_FILENAME_RE.
    try:
        for f in Path(cache_dir).glob("*.jpg"):
            if not _CACHE_FILENAME_RE.match(f.name):
                continue
            try:
                f.unlink()
                count += 1
            except OSError:
                pass
    except OSError:
        pass
    return count


def get_file_size(filepath):
    try:
        return os.path.getsize(filepath)
    except OSError:
        return None


def get_file_hash(filepath, running_check=None):
    """Dedup signature: size + content (SHA-256).  # 
    - files <= 6MB: full-content hash (exact)
    - videos  >6MB: full-content hash (sampled hash false-positives real
      video pairs - two montage versions with identical head/middle/tail
      would collide, causing user to delete the wrong file)
    - photos  >6MB: 2MB head + 2MB middle + 2MB tail (photo false positives
      astronomically unlikely; photos are static, no "edited middle")"""
    try:
        size = os.path.getsize(filepath)
        sample = 2 * 1024 * 1024
        h = hashlib.sha256()
        h.update(str(size).encode())
        ext = os.path.splitext(filepath)[1].lower()
        # video always full-hashed - sampled collides on montage edits
        _full_required = (size <= sample * 3) or (ext in VIDEO_EXTS)
        with open(filepath, "rb") as f:
            if _full_required:
                # read in chunks to keep memory bounded on huge files
                while True:
                    # (NB-10): cooperative cancellation. Cancel
                    # during hash of a 4 GB video used to wait until
                    # the current f.read() chunk loop finished - could
                    # be minutes. Now abort between 4 MB chunks and
                    # return None; caller skips this file and its own
                    # _running check fires on the next iteration.
                    if running_check is not None and not running_check():
                        return None
                    chunk = f.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    h.update(chunk)
            else:
                # (extending NB-10): also check running_check
                # between samples. For photos >6MB on slow network
                # drives, 3x2MB reads may take seconds; cancel
                # would otherwise have to wait.
                if running_check is not None and not running_check():
                    return None
                h.update(f.read(sample))
                if running_check is not None and not running_check():
                    return None
                f.seek(size // 2 - sample // 2)
                h.update(f.read(sample))
                if running_check is not None and not running_check():
                    return None
                f.seek(-sample, os.SEEK_END)
                h.update(f.read(sample))
        return h.hexdigest()
    except Exception:
        return None


def get_cache_path(filepath, cache_dir):
    try:
        # (P0): avoid Path("")/Path(".") - would write to CWD.
        _s = str(cache_dir) if cache_dir is not None else ""
        if not _s or _s in (".", "") or not Path(_s).is_absolute():
            return None
        # (P0): reject root; resolve() for .. / symlink
        _p = Path(_s)
        try:
            _p = _p.resolve()
        except Exception:
            pass
        if _p.parent == _p:
            return None
        st = os.stat(filepath)
        key = hashlib.sha1(f"{filepath}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
        return Path(cache_dir) / f"{key}.jpg"
    except Exception:
        return None


def get_exif_date(filepath):
    """DateTimeOriginal (36867) lives in Exif sub-IFD 0x8769,
    not in IFD0. Read sub-IFD first, then fall back to IFD0 DateTime."""
    try:
        with Image.open(filepath) as img:
            exif = img.getexif()
            if not exif:
                return None
            candidates = []
            try:
                sub = exif.get_ifd(0x8769)
                if sub:
                    candidates.append(sub.get(36867))
                    candidates.append(sub.get(36868))
            except Exception:
                pass
            candidates.append(exif.get(306))
            candidates.append(exif.get(36867))
            candidates.append(exif.get(36868))
            # [PATCH-1.1-03]
            # [PATCH-1.1-FIX6-05]
            _formats = (
                "%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%Y/%m/%d %H:%M:%S", "%Y:%m:%d", "%Y-%m-%d", "%Y/%m/%d",
                "%Y:%m:%d %H:%M", "%Y-%m-%d %H:%M",
            )
            for val in candidates:
                if not val:
                    continue
                if isinstance(val, bytes):
                    try:
                        val = val.decode("ascii", errors="ignore")
                    except Exception:
                        val = str(val)
                _s = str(val).strip()
                if not _s:
                    continue
                # strip subseconds "2018:05:15 10:30:45.123"
                _s = re.sub(r"\.\d+$", "", _s)
                # strip timezone "2018:05:15 10:30:45+03:00"
                _s = re.sub(r"\s*[+-]\d{2}:?\d{2}\s*$", "", _s)
                _s = _s.strip()
                for _fmt in _formats:
                    try:
                        return datetime.datetime.strptime(
                            _s, _fmt).date()
                    except ValueError:
                        continue
            logger.debug(
                f"get_exif_date: no valid date; candidates="
                f"{[repr(c) for c in candidates if c]}")
    except Exception as e:
        logger.debug(f"get_exif_date failed for {filepath}: {e}")
    return None


def _get_ctime_date(filepath):
    try:
        st = os.stat(filepath)
    except OSError:
        return None
    bt = getattr(st, "st_birthtime", None)
    if bt:
        try:
            return datetime.date.fromtimestamp(bt)
        except (OSError, ValueError):
            pass
    if platform.system() == "Windows":
        try:
            return datetime.date.fromtimestamp(st.st_ctime)
        except (OSError, ValueError):
            pass
    return None


def parse_folder_date(folder_name, fmt):
    """Tokenize a custom folder-name format like YYYY_MM_DD and search for it."""
    tokens = []
    i = 0
    n = len(fmt)
    while i < n:
        four = fmt[i:i+4]
        two = fmt[i:i+2]
        if four == "YYYY":
            tokens.append(("Y4", None)); i += 4
        elif two == "YY":
            tokens.append(("Y2", None)); i += 2
        elif two == "MM":
            tokens.append(("M2", None)); i += 2
        elif two == "DD":
            tokens.append(("D2", None)); i += 2
        elif fmt[i] == "Y":
            tokens.append(("Y4", None)); i += 1
        elif fmt[i] == "M":
            tokens.append(("M1", None)); i += 1
        elif fmt[i] == "D":
            tokens.append(("D1", None)); i += 1
        else:
            tokens.append(("lit", fmt[i])); i += 1

    parts = []
    seen = set()
    # NB-76: dedup by LETTER (Y/M/D), not by subtype. Previously
    # "MM M" produced two named groups (?P<M>...) - re.error - and
    # silently returned None. Subsequent occurrences of the same
    # letter now use an unnamed \d{1,4}.
    def _letter(kind):
        if kind.startswith("Y"):
            return "Y"
        if kind.startswith("M"):
            return "M"
        if kind.startswith("D"):
            return "D"
        return kind
    for kind, val in tokens:
        if kind == "lit":
            parts.append(re.escape(val))
            continue
        _k = _letter(kind)
        if _k in seen:
            parts.append(r"\d{1,4}")
            continue
        seen.add(_k)
        if kind == "Y4":
            parts.append(r"(?P<Y>\d{4})")
        elif kind == "Y2":
            parts.append(r"(?P<y>\d{2})")
        elif kind in ("M1", "M2"):
            parts.append(r"(?P<M>\d{1,2})")
        elif kind in ("D1", "D2"):
            parts.append(r"(?P<D>\d{1,2})")

    try:
        regex = "".join(parts)
        m = re.search(regex, folder_name)
    except re.error:
        return None
    if not m:
        return None
    gd = m.groupdict()
    try:
        y = gd.get("Y") or gd.get("y")
        if y and len(y) == 2:
            y = "20" + y if int(y) < 50 else "19" + y
        mo = gd.get("M")
        d = gd.get("D")
        if y and mo and d:
            return datetime.date(int(y), int(mo), int(d))
    except (ValueError, TypeError):
        pass
    return None


DEFAULT_FOLDER_FORMATS = ("YYYY_MM_DD", "YYYY-MM-DD", "YYYY.MM.DD")


def get_file_date(filepath, folder_name, priority_list):
    for prio in priority_list:
        if prio == PRIO_FOLDER and folder_name:
            for fmt in DEFAULT_FOLDER_FORMATS:
                r = parse_folder_date(folder_name, fmt)
                if r:
                    return r
        elif str(prio).startswith("custom:") and folder_name:
            fmt = str(prio).split(":", 1)[1]
            r = parse_folder_date(folder_name, fmt)
            if r:
                return r
        elif prio == PRIO_EXIF:
            r = get_exif_date(filepath)
            if r:
                return r
        elif prio == PRIO_CTIME:
            r = _get_ctime_date(filepath)
            if r:
                return r
        elif prio == PRIO_MTIME:
            try:
                return datetime.date.fromtimestamp(os.path.getmtime(filepath))
            except (OSError, ValueError):
                pass
    return None


def show_in_explorer(filepath):
    if not os.path.exists(filepath):
        return
    filepath = os.path.normpath(filepath)
    try:
        if platform.system() == "Windows":
            # explorer.exe does NOT understand Python's auto-quoting.
            # Pass a raw command string with explicit quotes around the path:
            #   explorer /select,"C:\path\file.ext"
            # Both `/select,` and quotes must be glued, no space before path.
            subprocess.Popen(f'explorer /select,"{filepath}"')
        elif platform.system() == "Darwin":
            subprocess.run(["open", "-R", filepath])
        else:
            # (P0): try freedesktop dbus first (highlights file),
            # fallback to xdg-open (opens folder only)
            try:
                subprocess.run([
                    "dbus-send", "--session",
                    "--dest=org.freedesktop.FileManager1",
                    "--type=method_call",
                    "/org/freedesktop/FileManager1",
                    "org.freedesktop.FileManager1.ShowItems",
                    f"array:string:{QUrl.fromLocalFile(filepath).toString()}",
                    "string:",
                ], check=True, timeout=3, capture_output=True)
            except Exception:
                subprocess.run(["xdg-open", os.path.dirname(filepath)],
                               timeout=3, capture_output=True)
    except Exception as e:
        logger.error(f"Cannot open file manager: {e}")


def _invalidate_quad_cache_async(cache_dir):
    """fire-and-forget cleanup of q_*.jpg (rotated images).

    (P0 data-loss): strict pattern + cache_dir validation.
    Previous glob("q_*.jpg") would delete ANY user file named
    q_*.jpg if cache_dir was mis-pointed at a photo folder --
    not into trash, unrecoverable. Now matches only
    ^q_[0-9a-f]{40}[.]jpg$ (ThumbnailLoader quad shape), same
    as clear_cache/_AutoCleanWorker (G37).
    """
    try:
        if cache_dir is None:
            return
        _s = str(cache_dir)
        if not _s or _s in (".", ""):
            logger.warning("invalidate_quad_cache: empty cache_dir")
            return
        cd = Path(_s)
        if not cd.is_absolute():
            logger.warning(
                f"invalidate_quad_cache: non-absolute {_s}")
            return
        try:
            cd = cd.resolve()
        except Exception:
            pass
        if cd.parent == cd:
            logger.warning(f"invalidate_quad_cache: root {_s}")
            return
        if not cd.is_dir():
            return
        # NB-115: module-level regex.
        class _Worker(QRunnable):
            def __init__(self, d, pat):
                super().__init__()
                self.d = d
                self.pat = pat
                self.setAutoDelete(True)
            @Slot()
            def run(self):
                try:
                    for qf in self.d.glob("q_*.jpg"):
                        if not self.pat.match(qf.name):
                            continue
                        try:
                            qf.unlink(missing_ok=True)
                        except OSError:
                            pass
                except Exception:
                    pass
        QThreadPool.globalInstance().start(_Worker(cd, _QUAD_CACHE_FILENAME_RE))
    except Exception as e:
        logger.debug(f"quad-cache worker start failed: {e}")


def _extract_video_frame(filepath, timeout=5.0):  # preview timeout
    result = {"img": None}
    if cv2 is None:
        logger.debug("video preview unavailable: OpenCV not installed")
        return None
    # daemon thread - cv2.VideoCapture may hang on broken/network files
    def worker():
        # acquire semaphore
        # semaphore 1s - don't block worker for full preview timeout
        acquired = _VIDEO_SEMAPHORE.acquire(timeout=1.0)
        if not acquired:
            logger.warning(f"Video semaphore busy, skipping: {filepath}")
            return
        try:
            with suppress_stderr():
                cap = cv2.VideoCapture(filepath)
                try:
                    if not cap.isOpened():  # skip invalid cap
                        return
                    fps = cap.get(cv2.CAP_PROP_FPS) or 0
                    total = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
                    if fps > 0 and total > 10:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * 0.1))
                    ret, frame = cap.read()
                    if not ret:
                        # fix cap.set
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        ret, frame = cap.read()
                    if ret:
                        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        # NB-19: explicit .copy(). Pillow today
                        # copies the buffer internally, but future
                        # versions may not - cheap insurance.
                        result["img"] = Image.fromarray(frame).copy()
                finally:
                    cap.release()
        except Exception as e:
            logger.debug(f"_extract_video_frame exception: {e}")
        finally:
            # release semaphore
            _VIDEO_SEMAPHORE.release()

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        logger.warning(f"Video frame extraction timed out after {timeout}s: {filepath}")
        return None  # do not read result - worker may still write
    # [PATCH-1.1-FIX4-06a]
    img = result["img"]
    if img is None:
        if os.path.exists(filepath):
            logger.info(f"Could not extract video frame from {filepath}")
    return img


def generate_quad_thumbnail(filepaths, size=600):
    canvas = Image.new("RGB", (size, size), (240, 242, 245))
    valid = [f for f in filepaths if os.path.exists(f)]
    n = len(valid)
    if n == 0:
        return canvas

    def _load(fp):
        ext = os.path.splitext(fp)[1].lower()
        if ext in VIDEO_EXTS:
            return _extract_video_frame(fp, timeout=2.0)
        with Image.open(fp) as raw:
            return ImageOps.exif_transpose(raw).convert("RGB")

    if size % 2:
        size += 1
        canvas = Image.new("RGB", (size, size), (240, 242, 245))
    half = size // 2
    if n == 1:
        try:
            img = _load(valid[0])
            if img:
                img = ImageOps.fit(img, (size, size), method=Image.Resampling.LANCZOS)
                canvas.paste(img, (0, 0))
        except Exception: pass
    elif n == 2:
        for i, fp in enumerate(valid[:2]):
            try:
                img = _load(fp)
                if img:
                    img = ImageOps.fit(img, (half, size), method=Image.Resampling.LANCZOS)
                    canvas.paste(img, (i * half, 0))
            except Exception: pass
    elif n == 3:
        try:
            img = _load(valid[0])
            if img:
                img = ImageOps.fit(img, (size, half), method=Image.Resampling.LANCZOS)
                canvas.paste(img, (0, 0))
        except Exception: pass
        for i, fp in enumerate(valid[1:3]):
            try:
                img = _load(fp)
                if img:
                    img = ImageOps.fit(img, (half, half), method=Image.Resampling.LANCZOS)
                    canvas.paste(img, (i * half, half))
            except Exception: pass
    else:
        for i, fp in enumerate(valid[:4]):
            try:
                img = _load(fp)
                if img:
                    img = ImageOps.fit(img, (half, half), method=Image.Resampling.LANCZOS)
                    canvas.paste(img, ((i % 2) * half, (i // 2) * half))
            except Exception: pass
    return canvas


# ============================================================
#                     THREADS
# ============================================================
class _AutoCleanWorker(QRunnable):
    """Runs cache/trash cleanup off the UI thread."""
    def __init__(self, cache_dir, cache_days, trash_days):
        super().__init__()
        try:
            self.cache_dir = Path(cache_dir) if cache_dir else Path(".")
        except Exception:
            self.cache_dir = Path(".")
        self.cache_days = cache_days
        self.trash_days = trash_days
        self.setAutoDelete(True)

    @Slot()
    def run(self):
        try:
            # (P0): refuse empty/dot paths - Path("") == Path(".")
            # and would unlink *.jpg in CWD.
            _cd_str = str(self.cache_dir)
            if not _cd_str or _cd_str in (".", ""):
                logger.warning("auto_clean: empty cache_dir, skipping")
                # (NB-33): still clean trash even with bad cache_dir.
                clean_trash(days=self.trash_days)
                return
            # (P0): reject root - C:\ glob("*.jpg") wipes
            # every JPG in the drive root.
            if self.cache_dir.parent == self.cache_dir:
                logger.warning(
                    "auto_clean: root cache_dir rejected, skipping")
                clean_trash(days=self.trash_days)
                return
            # (NB-33): cache_days == 0 signals user disabled cache
            # auto-clean; trash retention is independent (see D10).
            # (P1): also require is_absolute and not-root after
            # resolve() -- defensive against callers that bypass
            # load_config / on_cache_settings_changed.
            if not self.cache_dir.is_absolute():
                logger.warning(
                    "auto_clean: non-absolute cache_dir, skipping")
                clean_trash(days=self.trash_days)
                return
            _resolved_cd = self.cache_dir
            try:
                _resolved_cd = self.cache_dir.resolve()
            except Exception:
                pass
            if _resolved_cd.parent == _resolved_cd:
                logger.warning(
                    "auto_clean: root cache_dir, skipping")
                clean_trash(days=self.trash_days)
                return
            if (self.cache_days > 0
                    and self.cache_dir.exists()
                    and self.cache_dir.is_dir()):
                cutoff = time.time() - self.cache_days * 86400
                # (P0): only touch our cache files (see
                # clear_cache comment). NB-115: module-level regex.
                for f in self.cache_dir.glob("*.jpg"):
                    if not _CACHE_FILENAME_RE.match(f.name):
                        continue
                    try:
                        if f.stat().st_mtime < cutoff:
                            f.unlink()
                    except OSError:
                        pass
            clean_trash(days=self.trash_days)
        except Exception:
            logger.exception("auto_clean failed")


class ScannerThread(QThread):
    progress = Signal(int, int)
    file_found = Signal(str, str)

    def __init__(self, root_path, priority_list, extra_skip_paths=None):
        super().__init__()
        self.root_path = root_path
        self.priority_list = priority_list
        self._running = True
        # [PATCH-1.1-FIX15-A6] app-owned dirs that shouldn't be indexed
        # (custom cache_dir, custom trash_dir, data dirs).
        self._extra_skip = []
        if extra_skip_paths:
            for p in extra_skip_paths:
                try:
                    self._extra_skip.append(Path(p).resolve())
                except Exception:
                    pass

    def stop(self):
        self._running = False
        return self.wait(5000)  # return wait result 

    def run(self):
        total = 0
        # [PATCH-1.1-FIX15-A6] build skip-set ONCE, apply to BOTH
        # phases (counting + emitting). Include LOG_DIR and any
        # user-configured cache_dir/trash_dir so custom locations
        # aren't indexed as originals; also fixes overstated total.
        _skip_paths = set()
        for p in (DATA_DIR, TRASH_DIR, BACKUP_DIR, DEFAULT_CACHE_DIR,
                  LOG_DIR):
            try: _skip_paths.add(p.resolve())
            except Exception: pass
        for p in self._extra_skip:
            _skip_paths.add(p)
        try:
            for root, dirs, files in os.walk(self.root_path, followlinks=False):
                # (NB-30): cooperative cancel during counting phase.
                # Previously: first os.walk ignored _running, so stop()
                # waited up to 5s, cancel_scan returned False, dialog
                # stayed up. On slow network drives counting alone can
                # take 10+ seconds.
                if not self._running:
                    return
                # [PATCH-1.1-FIX15-A6] apply skip-set in counting phase
                try:
                    _rp_c = Path(root).resolve()
                    if _rp_c in _skip_paths or any(_rp_c.is_relative_to(sp) for sp in _skip_paths):
                        dirs[:] = []
                        continue
                except Exception:
                    pass
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".")]
                total += sum(1 for f in files if f.lower().endswith(VALID_EXTS_TUPLE))
        except Exception:
            pass
        if not self._running:
            return
        self.progress.emit(0, total)
        processed = 0
        # [PATCH-1.1-09a]
        _dir_count = 0
        # [PATCH-1.1-FIX15-A6] _skip_paths already built above; reuse.
        try:
            for root, dirs, files in os.walk(self.root_path, followlinks=False):
                if not self._running:
                    break
                try:
                    _rp = Path(root).resolve()
                    if _rp in _skip_paths or any(_rp.is_relative_to(sp) for sp in _skip_paths):
                        dirs[:] = []
                        continue
                except Exception:
                    pass
                _dir_count += 1
                if _dir_count % 100 == 0:
                    logger.info(f"Scanner: visited {_dir_count} dirs, current: {root}")
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".")]
                folder_name = os.path.basename(root)
                for file in files:
                    if not self._running:
                        break
                    if not file.lower().endswith(VALID_EXTS_TUPLE):
                        continue
                    if file.startswith("._"):
                        continue
                    filepath = os.path.join(root, file)
                    date_obj = get_file_date(filepath, folder_name, self.priority_list)
                    if date_obj:
                        self.file_found.emit(filepath, date_obj.strftime("%Y-%m-%d"))
                    processed += 1
                    if processed % 5 == 0:
                        self.progress.emit(processed, total)
        except Exception as e:
            logger.exception(f"Scan error: {e}")
        if self._running:
            self.progress.emit(total, total)


class DuplicateScanThread(QThread):
    progress = Signal(int, int)
    scan_done = Signal(dict)

    def __init__(self, filepaths):
        super().__init__()
        # A calendar used to be able to store the same file twice under
        # different separator/case spellings. Hashing those as two files
        # produced a "duplicate group" that pointed at one physical photo.
        self.filepaths = []
        _seen = set()
        for fp in filepaths or ():
            key = path_identity(fp)
            if key in _seen:
                continue
            _seen.add(key)
            self.filepaths.append(fp)
        self._running = True

    def stop(self):
        self._running = False
        self.wait(5000)

    def run(self):
        try:
            size_groups = {}
            total = len(self.filepaths)
            for i, fp in enumerate(self.filepaths):
                if not self._running:
                    return
                size = get_file_size(fp)
                if size is not None:
                    size_groups.setdefault(size, []).append(fp)
                if i % 100 == 0:
                    self.progress.emit(i, total)

            candidates = [g for g in size_groups.values() if len(g) > 1]
            total_hash = sum(len(g) for g in candidates)
            # NB-09: hashing continues after sizing. Emit against
            # a single monotonic base so the progress bar keeps
            # climbing instead of appearing to reset when phase
            # switches from sizing (i / total) to hashing
            # (done / total_hash).
            _overall = total + total_hash
            hashes = {}
            done = 0
            for group in candidates:
                if not self._running:
                    return
                for fp in group:
                    if not self._running:
                        return
                    h = get_file_hash(
                        fp, running_check=lambda: self._running)
                    if h:
                        hashes.setdefault(h, []).append(fp)
                    done += 1
                    if done % 5 == 0:
                        self.progress.emit(total + done, _overall)
            dups = {k: v for k, v in hashes.items() if len(v) > 1}
            if self._running:
                self.scan_done.emit(dups)
        except Exception as e:
            logger.exception(f"Dedup error: {e}")
            if self._running:
                self.scan_done.emit({})  # unblock UI on error


# ============================================================
#                     THUMBNAILS
# ============================================================
# [PATCH-1.1-FIX4-02a]
# [PATCH-1.1-FIX8-02]
class PreviewCounterThread(QThread):
    """[PATCH-1.1-FIX9d] Counts how many files are missing previews
    in a given list. Emits (total, missing) when done."""
    done = Signal(int, int)

    def __init__(self, filepaths, cache_dir):
        super().__init__()
        self.filepaths = list(filepaths)
        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
        self._running = True

    def stop(self):
        self._running = False
        self.wait(2000)

    def run(self):
        total = len(self.filepaths)
        missing = 0
        try:
            for i, fp in enumerate(self.filepaths):
                if not self._running:
                    return
                cp = get_cache_path(fp, self.cache_dir)
                if not cp or not cp.exists():
                    missing += 1
        except Exception:
            pass
        if self._running:
            self.done.emit(total, missing)


class ThumbnailSignals(QObject):
    result = Signal(QImage, str)
    
    def __init__(self, is_bg=False):
        super().__init__()
        self.is_bg = is_bg
        self._worker = None


# [PATCH-1.1-FIX4-02b]
class ThumbnailLoader(QRunnable):
    def __init__(self, filepaths, key=None, is_single=False, cache_dir=None, is_bg=False):
        super().__init__()
        self.filepaths = filepaths
        self.key = key
        self.is_single = is_single
        self.is_bg = is_bg
        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
        # [PATCH-1.1-FIX6-03]
        # [PATCH-1.1-FIX8C-03]
        self.signals = ThumbnailSignals(is_bg)
        self.signals._worker = self
        self.setAutoDelete(False)

    @Slot()
    def run(self):
        qimg = QImage()
        # NB-112: validate cache_dir before any path build. Single-
        # file branch goes through get_cache_path() (which has root /
        # CWD guards); quad branch built cache_path directly and
        # bypassed those checks. Defence-in-depth: if load_config
        # was ever bypassed (manual config edit, future refactor),
        # quad write would land in CWD or drive root.
        try:
            _cs = str(self.cache_dir)
            if (not _cs or _cs in (".", "")
                    or not Path(_cs).is_absolute()):
                logger.warning(
                    f"ThumbnailLoader: bad cache_dir {_cs!r}")
                try:
                    self.signals.result.emit(qimg, self.key)
                except RuntimeError:
                    pass
                return
            _cp = Path(_cs).resolve()
            if _cp.parent == _cp:
                logger.warning(
                    f"ThumbnailLoader: root cache_dir {_cs}")
                try:
                    self.signals.result.emit(qimg, self.key)
                except RuntimeError:
                    pass
                return
        except Exception:
            pass
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            if self.is_single:
                filepath = self.filepaths[0]
                cache_path = get_cache_path(filepath, self.cache_dir)
                if cache_path and cache_path.exists():
                    cached = QImage(str(cache_path))
                    if not cached.isNull():
                        qimg = cached
                    else:
                        try:
                            cache_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                if qimg.isNull():
                    ext = os.path.splitext(filepath)[1].lower()
                    if ext in VIDEO_EXTS:
                        img = _extract_video_frame(filepath)
                    else:
                        with Image.open(filepath) as raw:
                            # HEIC: pillow-heif may return non-8-bit
                            # modes (10-bit, CMYK) that LANCZOS/fit
                            # cannot process. Convert to RGB first.
                            img = ImageOps.exif_transpose(raw).convert("RGB")
                    if img:
                        # (NB-04): .convert("RGB") - RGBA/LA/P tobytes
                        # ("raw","RGB") raises ValueError -> thumbnail was
                        # permanently "..." for transparent PNG/WebP.
                        # Same fix as generate_quad_thumbnail.
                        img = ImageOps.fit(
                            img, (400, 400),
                            method=Image.Resampling.LANCZOS)
                        data = img.tobytes("raw", "RGB")
                        qimg = QImage(data, img.width, img.height, img.width * 3,
                                      QImage.Format.Format_RGB888).copy()
                        if cache_path:
                            try:
                                qimg.save(str(cache_path), "JPEG", 78)
                            except Exception:
                                pass
            else:
                key_parts = "|".join(self.filepaths[:4])
                # include mtime so rotated files invalidate cache
                try:
                    mtimes = [str(os.stat(f).st_mtime_ns) for f in self.filepaths[:4] if os.path.exists(f)]
                    key_parts += "|" + "|".join(mtimes)
                except OSError:
                    pass
                key_hash = hashlib.sha1(key_parts.encode()).hexdigest()
                cache_path = self.cache_dir / f"q_{key_hash}.jpg"
                if cache_path.exists():
                    cached = QImage(str(cache_path))
                    if not cached.isNull():
                        qimg = cached
                    else:
                        try:
                            cache_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                if qimg.isNull():
                    pil_img = generate_quad_thumbnail(self.filepaths)
                    data = pil_img.tobytes("raw", "RGB")
                    qimg = QImage(data, pil_img.width, pil_img.height, pil_img.width * 3,
                                  QImage.Format.Format_RGB888).copy()
                    try:
                        qimg.save(str(cache_path), "JPEG", 78)
                    except Exception:
                        pass
        # [PATCH-1.1-FIX4-06b]
        except Exception as e:
            # Don't spam on missing files (they may be deleted)
            if "No such file" not in str(e):
                logger.warning(f"Thumbnail error: {e}")
            else:
                logger.debug(f"Thumbnail missing: {e}")
        try:
            self.signals.result.emit(qimg, self.key)
        except RuntimeError:
            pass


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
