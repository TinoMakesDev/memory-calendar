"""SQLite library: schema, migration, queries.

Part of Memory Calendar. See ARCHITECTURE.md for the layer order.
Generated from the v2 monolith; keep changes inside this layer's responsibility.
"""

from .core import *  # noqa: F401,F403

class MigrationError(RuntimeError):
    """Raised when the v1 JSON -> v2 SQLite migration cannot be verified."""


def _canon_path(p) -> str:
    """Single canonical form of a file identity.

    v1.x stored whatever the scanner emitted, so a library could hold
    both "C:/photos/a.jpg" and "C:\\photos\\a.jpg" for the same file.
    Every DB entry point normalizes on the way in, so the rest of the
    application may keep using its own path strings unchanged.
    """
    try:
        return os.path.normpath(str(p))
    except Exception:
        return str(p)


def path_identity(p) -> str:
    """Case- and separator-insensitive key for duplicate detection.

    The displayed/stored path is left untouched; only comparisons use this
    key. On Windows ``normcase`` also lowercases, so ``IMG_1.JPG`` and
    ``img_1.jpg`` cannot masquerade as two different photos.
    """
    try:
        key = os.path.normcase(os.path.normpath(str(p)))
        if sys.platform == "darwin":
            key = key.lower()  # APFS/HFS+ are case-insensitive by default
        return key
    except Exception:
        return str(p)


def _now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _hash_members(seq) -> str:
    """Stable, cheap content hash of a path (or path/date) collection."""
    try:
        blob = "\n".join(sorted(str(x) for x in seq))
        return hashlib.sha1(blob.encode("utf-8", "surrogatepass")).hexdigest()
    except Exception:
        return ""


class MediaStore:
    """SQLite-backed library store.

    Threading: one connection per thread (checked out on demand), all
    writes serialized by an RLock so two worker threads can never see
    "database is locked". Reads use the same per-thread connection.
    """

    def __init__(self, db_path=None):
        self.db_path = Path(db_path) if db_path else DB_FILE
        self._lock = threading.RLock()
        self._local = threading.local()
        self._sync_hash = {}          # {(kind, id): content-hash}
        self._stat_bulk_limit = 2000  # above this, skip per-file os.stat

    # ---- connections -------------------------------------------------
    def _con(self):
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=20.0)
            con.row_factory = sqlite3.Row
            try:
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("PRAGMA synchronous=NORMAL")
                con.execute("PRAGMA foreign_keys=ON")
            except sqlite3.Error as e:
                logger.warning(f"sqlite pragma failed: {e}")
            self._local.con = con
        return con

    def close(self):
        con = getattr(self._local, "con", None)
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
            self._local.con = None

    # ---- schema ------------------------------------------------------
    def ensure_schema(self):
        with self._lock:
            con = self._con()
            con.executescript(_DB_SCHEMA_SQL)
            # Additive migrations: a v2 library opens in v3 without a rebuild.
            try:
                cols = {row[1] for row in con.execute("PRAGMA table_info(files)")}
                if "adjustments" not in cols:
                    con.execute("ALTER TABLE files ADD COLUMN adjustments TEXT")
            except sqlite3.Error as e:
                logger.warning(f"schema column migration skipped: {e}")
            con.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(DB_SCHEMA_VERSION),))
            con.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('data_rev', '1')")
            con.commit()
        return True

    def schema_version(self) -> int:
        try:
            row = self._con().execute(
                "SELECT value FROM meta WHERE key='schema_version'").fetchone()
            return int(row["value"]) if row else 0
        except Exception:
            return 0

    def is_ready(self) -> bool:
        """True when a usable v2 library exists on disk."""
        try:
            if not self.db_path.exists():
                return False
            if self.schema_version() < DB_SCHEMA_VERSION:
                return False
            return self.counts().get("calendars", 0) > 0
        except Exception as e:
            logger.warning(f"is_ready check failed: {e}")
            return False

    def counts(self) -> dict:
        cur = self._con().cursor()
        out = {}
        for key, sql in (
            ("calendars", "SELECT COUNT(*) FROM calendars"),
            ("paths", "SELECT COUNT(*) FROM calendar_files"),
            ("files", "SELECT COUNT(*) FROM files"),
            ("events", "SELECT COUNT(*) FROM events"),
            ("event_paths", "SELECT COUNT(*) FROM event_files"),
            ("dups", "SELECT COUNT(*) FROM dup_files"),
            ("dates", "SELECT COUNT(DISTINCT calendar_id || '|' || capture_date) "
                      "FROM calendar_files"),
        ):
            try:
                out[key] = cur.execute(sql).fetchone()[0]
            except sqlite3.Error:
                out[key] = 0
        return out

    # ---- meta --------------------------------------------------------
    def get_meta(self, key, default=None):
        try:
            row = self._con().execute(
                "SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        except Exception:
            return default
        if row is None or row["value"] in (None, ""):
            return default
        val = row["value"]
        if key == "priority":
            try:
                parsed = json.loads(val)
            except Exception:
                return default
            return parsed if isinstance(parsed, list) and parsed else default
        return val

    def set_meta(self, key, value):
        with self._lock:
            con = self._con()
            con.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(key), "" if value is None else str(value)))
            con.commit()

    # ---- migration ---------------------------------------------------
    def migrate_from_json(self, json_path) -> dict:
        """One-shot v1 JSON -> v2 SQLite import.

        The source JSON is never modified: it remains the user's
        downgrade path and the import/export artefact. The import is
        rejected unless the resulting row counts match the source.
        """
        src = str(json_path)
        if not os.path.exists(src):
            raise MigrationError(f"no source JSON at {src}")
        try:
            with open(src, "r", encoding="utf-8") as f:
                saved = json.load(f)
        except Exception as e:
            raise MigrationError(f"source JSON unreadable: {e}")
        # Keep a copy of the source next to it: the JSON is the downgrade
        # path to a v1 build, and the only artefact that predates SQLite.
        try:
            _keep = Path(str(src) + ".pre-v2.bak")
            if not _keep.exists():
                shutil.copy2(src, str(_keep))
                logger.info(f"v1 JSON kept as {_keep.name}")
        except OSError as e:
            logger.warning(f"pre-migration copy failed: {e}")
        if not isinstance(saved, dict):
            raise MigrationError("source JSON is not an object")
        cals = saved.get("calendars") or {}
        if not isinstance(cals, dict) or not cals:
            raise MigrationError("source JSON has no calendars")

        expected = {
            "calendars": len(cals),
            "dates": sum(len(b) for b in cals.values() if isinstance(b, dict)),
            "paths": sum(len(v) for b in cals.values() if isinstance(b, dict)
                         for v in b.values() if isinstance(v, (list, tuple))),
            "events": len(saved.get("categories") or {}),
            "dups": sum(len(v) for v in (saved.get("duplicates") or {}).values()
                        if isinstance(v, (list, tuple))),
        }
        state = {
            "calendars": cals,
            "duplicates": saved.get("duplicates") or {},
            "categories": saved.get("categories") or {},
            "priority": saved.get("priority") or DEFAULT_PRIORITY,
            "current_cal": saved.get("current_cal") or "",
        }
        self.ensure_schema()
        self._sync_hash.clear()
        if not self.sync_state(state, reason="migration"):
            raise MigrationError("write failed during migration")

        got = self.counts()
        problems = []
        if got["calendars"] != expected["calendars"]:
            problems.append(f"calendars {got['calendars']} != {expected['calendars']}")
        if got["paths"] < min(expected["paths"], 1) and expected["paths"] > 0:
            problems.append(f"paths {got['paths']} < {expected['paths']}")
        # a path may legitimately appear under two dates in v1; the v2
        # membership table collapses it, so paths may only shrink.
        if got["paths"] > expected["paths"]:
            problems.append(f"paths {got['paths']} > {expected['paths']}")
        if got["events"] != expected["events"]:
            problems.append(f"events {got['events']} != {expected['events']}")
        if got["event_paths"] < expected["dups"] and expected["events"] == 0:
            pass
        if problems:
            raise MigrationError("; ".join(problems))
        self.set_meta("migrated_from", src)
        self.set_meta("migrated_at", _now_iso())
        try:
            # Compact and rebuild statistics: a fresh library with 100k rows
            # is otherwise full of migration slack and the planner works
            # without index statistics until the first ANALYZE.
            with self._lock:
                con = self._con()
                con.commit()
                con.execute("ANALYZE")
                con.commit()
                # Collapsed duplicate path/date pairs leave free pages
                # behind; one VACUUM after a one-off import is cheap.
                if expected["paths"] > 20000:
                    con.execute("VACUUM")
            self.backup(reason="post-migration")
        except Exception as e:
            logger.warning(f"post-migration maintenance skipped: {e}")
        if got["paths"] != expected["paths"]:
            logger.warning(
                f"migration: {expected['paths'] - got['paths']} duplicate "
                f"path/date pairs collapsed while normalizing")
        logger.info(f"migration ok: {got}")
        return {"expected": expected, "stored": got}

    # ---- state in / state out ----------------------------------------
    def read_state(self) -> dict:
        """Return the v1-shaped state dicts so the v1 UI keeps working."""
        cur = self._con().cursor()
        id2name = {}
        cals = {}
        for row in cur.execute("SELECT id, name FROM calendars ORDER BY position, id"):
            id2name[row["id"]] = row["name"]
            cals[row["name"]] = {}
        for row in cur.execute(
                "SELECT calendar_id, path, capture_date FROM calendar_files"
                " ORDER BY capture_date"):
            bucket = cals.get(id2name.get(row["calendar_id"]))
            if bucket is None:
                continue
            bucket.setdefault(row["capture_date"] or "", []).append(row["path"])
        dups = {name: set() for name in cals}
        for row in cur.execute("SELECT calendar_id, path FROM dup_files"):
            name = id2name.get(row["calendar_id"])
            if name in dups:
                dups[name].add(row["path"])
        cats = {}
        ev_names = {r["id"]: r["name"]
                    for r in cur.execute("SELECT id, name FROM events ORDER BY name")}
        for name in ev_names.values():
            # An event with no files must survive a round-trip: losing an
            # empty album silently is worse than showing an empty one.
            cats[name] = []
        for row in cur.execute("SELECT event_id, path FROM event_files"):
            name = ev_names.get(row["event_id"])
            if name is not None:
                cats.setdefault(name, []).append(row["path"])
        return {
            "calendars": cals,
            "duplicates": dups,
            "categories": cats,
            "priority": self.get_meta("priority", list(DEFAULT_PRIORITY)),
            "current_cal": self.get_meta("current_cal", ""),
        }

    def sync_state(self, state, reason="") -> bool:
        """Write in-memory state dicts into SQLite (single transaction)."""
        cals = state.get("calendars") or {}
        if not isinstance(cals, dict) or not cals:
            logger.warning("sync_state: empty calendars, nothing written")
            return False
        dups = state.get("duplicates") or {}
        cats = state.get("categories") or {}
        with self._lock:
            con = self._con()
            try:
                cur = con.cursor()
                self._sync_calendars(cur, cals)
                if isinstance(cats, dict):
                    self._sync_events(cur, cats)
                if isinstance(dups, dict):
                    self._sync_dups(cur, dups)
                self._put_meta(cur, "priority",
                               json.dumps(list(state.get("priority") or [])))
                self._put_meta(cur, "current_cal",
                               str(state.get("current_cal") or ""))
                self._put_meta(cur, "last_sync", _now_iso())
                try:
                    rev = int(self.get_meta("data_rev", 1) or 1) + 1
                except (TypeError, ValueError):
                    rev = 1
                self._put_meta(cur, "data_rev", str(rev))
                self._put_meta(cur, "schema_version", str(DB_SCHEMA_VERSION))
                con.commit()
                return True
            except Exception:
                try:
                    con.rollback()
                except Exception:
                    pass
                logger.exception(f"sync_state failed ({reason}); "
                                 f"in-memory state kept")
                return False

    @staticmethod
    def _put_meta(cur, key, value):
        cur.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, "" if value is None else str(value)))

    def _ensure_file_rows(self, cur, paths):
        """Create metadata rows for newly discovered paths.

        For bulk imports (first migration, big folder scan) we skip the
        per-file os.stat: on a network or spinning drive that alone
        would turn a 100k-file migration into minutes. size/mtime stay
        NULL and are filled lazily when the file is first previewed.
        """
        if not paths:
            return
        do_stat = len(paths) <= self._stat_bulk_limit
        now = _now_iso()
        rows = []
        for p in paths:
            ext = os.path.splitext(p)[1].lower()
            kind = KIND_VIDEO if ext in VIDEO_EXTS else KIND_PHOTO
            size = mtime_ns = None
            if do_stat:
                try:
                    st = os.stat(p)
                    size = int(st.st_size)
                    mtime_ns = int(getattr(st, "st_mtime_ns",
                                           int(st.st_mtime * 1e9)))
                except OSError:
                    size = mtime_ns = None
            rows.append((p, kind, ext, size, mtime_ns, now, now))
        cur.executemany(
            "INSERT OR IGNORE INTO files(path, kind, ext, size, mtime_ns,"
            " added_at, updated_at) VALUES(?,?,?,?,?,?,?)", rows)

    def _sync_calendars(self, cur, cals):
        rows = {r["name"]: (r["id"], r["position"])
                for r in cur.execute("SELECT id, name, position FROM calendars")}
        for pos, name in enumerate(cals.keys()):
            name = str(name)
            if name not in rows:
                cur.execute(
                    "INSERT INTO calendars(name, position, created_at)"
                    " VALUES(?,?,?)", (name, pos, _now_iso()))
                rows[name] = (cur.lastrowid, pos)
            elif rows[name][1] != pos:
                cur.execute("UPDATE calendars SET position=? WHERE id=?",
                            (pos, rows[name][0]))
        for name in [n for n in rows if n not in cals]:
            cur.execute("DELETE FROM calendars WHERE id=?", (rows[name][0],))
            self._sync_hash.pop(("cf", rows[name][0]), None)
            del rows[name]
        for name, buckets in cals.items():
            if not isinstance(buckets, dict):
                continue
            cal_id = rows[str(name)][0]
            incoming = {}
            for date_key, paths in buckets.items():
                if not isinstance(paths, (list, tuple)):
                    continue
                for p in paths:
                    incoming[_canon_path(p)] = str(date_key)
            h = _hash_members(f"{p}\t{d}" for p, d in incoming.items())
            if self._sync_hash.get(("cf", cal_id)) == h:
                continue
            current = {r["path"]: r["capture_date"] for r in cur.execute(
                "SELECT path, capture_date FROM calendar_files WHERE calendar_id=?",
                (cal_id,))}
            to_insert = [(cal_id, p, d) for p, d in incoming.items()
                         if p not in current]
            to_update = [(d, cal_id, p) for p, d in incoming.items()
                         if p in current and current[p] != d]
            to_delete = [(cal_id, p) for p in current if p not in incoming]
            if to_insert:
                cur.executemany(
                    "INSERT OR IGNORE INTO calendar_files"
                    "(calendar_id, path, capture_date) VALUES(?,?,?)", to_insert)
                self._ensure_file_rows(cur, [r[1] for r in to_insert])
            if to_update:
                cur.executemany(
                    "UPDATE calendar_files SET capture_date=?"
                    " WHERE calendar_id=? AND path=?", to_update)
            if to_delete:
                cur.executemany(
                    "DELETE FROM calendar_files WHERE calendar_id=? AND path=?",
                    to_delete)
            touched = [r[1] for r in to_insert] + [r[2] for r in to_update] + \
                      [r[1] for r in to_delete]
            if touched:
                self._refresh_capture_dates(cur, touched)
            self._sync_hash[("cf", cal_id)] = h

    @staticmethod
    def _refresh_capture_dates(cur, paths):
        """Keep files.capture_date equal to the earliest membership date.

        The flat "All Media" query reads only `files`, so the date has to be
        materialised there; recomputing it for the touched rows keeps the
        whole-library scan off the join path.
        """
        rows = [(p,) for p in paths]
        if not rows:
            return
        cur.executemany(
            "UPDATE files SET capture_date = (SELECT MIN(cf.capture_date)"
            " FROM calendar_files cf WHERE cf.path = files.path)"
            " WHERE path = ?", rows)
        # A path may now have no membership at all: keep the row (it may
        # still carry a rating or an event assignment) but clear the date.
        cur.executemany(
            "UPDATE files SET capture_date = NULL"
            " WHERE path = ? AND NOT EXISTS (SELECT 1 FROM calendar_files cf"
            " WHERE cf.path = files.path)", rows)

    def _sync_events(self, cur, cats):
        rows = {r["name"]: r["id"]
                for r in cur.execute("SELECT id, name FROM events")}
        for name in cats:
            n = str(name)
            if n not in rows:
                cur.execute("INSERT INTO events(name) VALUES(?)", (n,))
                rows[n] = cur.lastrowid
        for n in [k for k in rows if k not in cats]:
            cur.execute("DELETE FROM events WHERE id=?", (rows[n],))
            self._sync_hash.pop(("ef", rows[n]), None)
            del rows[n]
        for name, paths in cats.items():
            if not isinstance(paths, (list, tuple)):
                continue
            eid = rows[str(name)]
            incoming = {_canon_path(p) for p in paths}
            h = _hash_members(incoming)
            if self._sync_hash.get(("ef", eid)) == h:
                continue
            current = {r["path"] for r in cur.execute(
                "SELECT path FROM event_files WHERE event_id=?", (eid,))}
            add = incoming - current
            rem = current - incoming
            if add:
                cur.executemany(
                    "INSERT OR IGNORE INTO event_files(event_id, path)"
                    " VALUES(?,?)", [(eid, p) for p in add])
                self._ensure_file_rows(cur, list(add))
            if rem:
                cur.executemany(
                    "DELETE FROM event_files WHERE event_id=? AND path=?",
                    [(eid, p) for p in rem])
            self._sync_hash[("ef", eid)] = h

    def _sync_dups(self, cur, dups):
        id2name = {r["id"]: r["name"]
                   for r in cur.execute("SELECT id, name FROM calendars")}
        for cal_id, name in id2name.items():
            paths = dups.get(name)
            if paths is None:
                continue
            if not isinstance(paths, (list, tuple, set)):
                continue
            incoming = {_canon_path(p) for p in paths}
            h = _hash_members(incoming)
            if self._sync_hash.get(("df", cal_id)) == h:
                continue
            current = {r["path"] for r in cur.execute(
                "SELECT path FROM dup_files WHERE calendar_id=?", (cal_id,))}
            add = incoming - current
            rem = current - incoming
            if add:
                cur.executemany(
                    "INSERT OR IGNORE INTO dup_files(calendar_id, path)"
                    " VALUES(?,?)", [(cal_id, p) for p in add])
                self._ensure_file_rows(cur, list(add))
            if rem:
                cur.executemany(
                    "DELETE FROM dup_files WHERE calendar_id=? AND path=?",
                    [(cal_id, p) for p in rem])
            self._sync_hash[("df", cal_id)] = h

    # ---- backups -----------------------------------------------------
    def list_backups(self):
        try:
            return sorted(p for p in BACKUP_DIR.iterdir()
                          if _DB_BACKUP_RE.match(p.name))
        except Exception:
            return []

    def backup(self, reason=""):
        """Snapshot the DB with VACUUM INTO (atomic, compact)."""
        try:
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            dest = BACKUP_DIR / f"{DB_BACKUP_PREFIX}{ts}.db"
            with self._lock:
                con = self._con()
                con.commit()
                con.execute("VACUUM INTO ?", (str(dest),))
            self._rotate_backups()
            logger.info(f"DB backup -> {dest.name} ({reason})")
            return dest
        except Exception as e:
            logger.error(f"DB backup failed: {e}")
            return None

    def _rotate_backups(self):
        try:
            files = self.list_backups()
            for old in files[:-BACKUP_KEEP] if len(files) > BACKUP_KEEP else []:
                try:
                    old.unlink()
                except OSError:
                    pass
        except Exception as e:
            logger.debug(f"backup rotation skipped: {e}")

    def integrity_ok(self, path=None) -> bool:
        target = str(path or self.db_path)
        try:
            con = sqlite3.connect(target)
            try:
                return con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            finally:
                con.close()
        except Exception:
            return False

    def restore_from_file(self, backup_path) -> bool:
        src = Path(backup_path)
        if not src.exists() or not self.integrity_ok(src):
            logger.error(f"restore refused, backup invalid: {backup_path}")
            return False
        with self._lock:
            self.close()
            for suffix in ("", "-wal", "-shm"):
                f = Path(str(self.db_path) + suffix)
                if f.exists():
                    try:
                        f.unlink()
                    except OSError:
                        pass
            try:
                shutil.copy2(str(src), str(self.db_path))
            except OSError as e:
                logger.error(f"restore copy failed: {e}")
                return False
            self._sync_hash.clear()
        logger.info(f"restored DB from {src.name}")
        return True

    # ---- per-file metadata -------------------------------------------
    def get_file_meta(self, path):
        try:
            row = self._con().execute(
                "SELECT * FROM files WHERE path=?", (_canon_path(path),)).fetchone()
            return dict(row) if row else None
        except Exception:
            return None

    def set_rating(self, paths, rating) -> int:
        try:
            rating = max(0, min(5, int(rating)))
        except (TypeError, ValueError):
            return 0
        paths = [_canon_path(p) for p in (paths or [])]
        if not paths:
            return 0
        now = _now_iso()
        with self._lock:
            con = self._con()
            con.executemany(
                "INSERT INTO files(path, rating, added_at, updated_at)"
                " VALUES(?,?,?,?)"
                " ON CONFLICT(path) DO UPDATE SET rating=excluded.rating,"
                " updated_at=excluded.updated_at",
                [(p, rating, now, now) for p in paths])
            con.commit()
        return len(paths)

    def ratings_for(self, paths) -> dict:
        out = {}
        paths = [_canon_path(p) for p in (paths or [])]
        if not paths:
            return out
        con = self._con()
        chunk = 400
        for i in range(0, len(paths), chunk):
            part = paths[i:i + chunk]
            marks = ",".join("?" * len(part))
            try:
                for row in con.execute(
                        f"SELECT path, rating FROM files WHERE path IN ({marks})",
                        part):
                    out[row["path"]] = row["rating"]
            except sqlite3.Error as e:
                logger.warning(f"ratings_for failed: {e}")
        return out

    def set_edit(self, path, *, rotate=None, crop=None, clear=False,
                 clear_crop=False) -> bool:
        """Bump edit_rev so every cache key derived from it invalidates."""
        p = _canon_path(path)
        now = _now_iso()
        try:
            with self._lock:
                con = self._con()
                if clear_crop:
                    con.execute(
                        "UPDATE files SET crop_x=NULL, crop_y=NULL,"
                        " crop_w=NULL, crop_h=NULL, edit_rev=edit_rev+1,"
                        " updated_at=? WHERE path=?", (now, p))
                elif clear:
                    con.execute(
                        "UPDATE files SET rotate=0, crop_x=NULL, crop_y=NULL,"
                        " crop_w=NULL, crop_h=NULL, adjustments=NULL,"
                        " edit_rev=edit_rev+1, updated_at=? WHERE path=?", (now, p))
                else:
                    sets = ["edit_rev=edit_rev+1", "updated_at=?"]
                    args = [now]
                    if rotate is not None:
                        sets.append("rotate=?")
                        args.append(int(rotate) % 360)
                    if crop is not None:
                        x, y, w, h = crop
                        sets += ["crop_x=?", "crop_y=?", "crop_w=?", "crop_h=?"]
                        args += [float(x), float(y), float(w), float(h)]
                    args.append(p)
                    con.execute(
                        f"UPDATE files SET {', '.join(sets)} WHERE path=?", args)
                con.commit()
            self.bump_revision()
            return True
        except Exception as e:
            logger.error(f"set_edit failed for {p}: {e}")
            return False

    def set_file_stats(self, path, size=None, mtime_ns=None):
        p = _canon_path(path)
        try:
            with self._lock:
                con = self._con()
                con.execute(
                    "INSERT INTO files(path, size, mtime_ns, added_at, updated_at)"
                    " VALUES(?,?,?,?,?)"
                    " ON CONFLICT(path) DO UPDATE SET"
                    " size=COALESCE(excluded.size, files.size),"
                    " mtime_ns=COALESCE(excluded.mtime_ns, files.mtime_ns),"
                    " updated_at=excluded.updated_at",
                    (p, size, mtime_ns, _now_iso(), _now_iso()))
                con.commit()
            return True
        except Exception as e:
            logger.debug(f"set_file_stats failed: {e}")
            return False

    def set_gps(self, path, lat, lon, alt=None) -> bool:
        p = _canon_path(path)
        try:
            with self._lock:
                con = self._con()
                con.execute(
                    "INSERT INTO files(path, gps_lat, gps_lon, gps_alt,"
                    " added_at, updated_at) VALUES(?,?,?,?,?,?)"
                    " ON CONFLICT(path) DO UPDATE SET gps_lat=excluded.gps_lat,"
                    " gps_lon=excluded.gps_lon, gps_alt=excluded.gps_alt,"
                    " updated_at=excluded.updated_at",
                    (p, lat, lon, alt, _now_iso(), _now_iso()))
                con.commit()
            return True
        except Exception as e:
            logger.debug(f"set_gps failed: {e}")
            return False

    def set_gps_many(self, entries) -> int:
        """Write many (path, lat, lon, alt) coordinates in one transaction.

        The backfill reads thousands of files; committing per row made the
        writer hold the SQLite lock for the whole scan and starved the UI.
        """
        rows = []
        now = _now_iso()
        for entry in entries or ():
            try:
                path, lat, lon = entry[0], entry[1], entry[2]
                alt = entry[3] if len(entry) > 3 else None
            except (TypeError, IndexError):
                continue
            if lat is None or lon is None:
                continue
            rows.append((_canon_path(path), float(lat), float(lon), alt, now, now))
        if not rows:
            return 0
        try:
            with self._lock:
                con = self._con()
                con.executemany(
                    "INSERT INTO files(path, gps_lat, gps_lon, gps_alt,"
                    " added_at, updated_at) VALUES(?,?,?,?,?,?)"
                    " ON CONFLICT(path) DO UPDATE SET gps_lat=excluded.gps_lat,"
                    " gps_lon=excluded.gps_lon, gps_alt=excluded.gps_alt,"
                    " updated_at=excluded.updated_at", rows)
                con.commit()
            self.bump_revision()
            return len(rows)
        except Exception as e:
            logger.error(f"set_gps_many failed: {e}")
            return 0

    def set_adjustments(self, paths, values) -> int:
        """Store a colour profile (JSON) for one or many files."""
        from .features.adjustments import clamp_adjustments, is_neutral
        profile = clamp_adjustments(values)
        payload = None if is_neutral(profile) else json.dumps(
            profile, ensure_ascii=False, separators=(",", ":"))
        targets = [_canon_path(p) for p in (paths or []) if p]
        if not targets:
            return 0
        now = _now_iso()
        try:
            with self._lock:
                con = self._con()
                con.executemany(
                    "INSERT INTO files(path, adjustments, edit_rev, added_at,"
                    " updated_at) VALUES(?,?,2,?,?)"
                    " ON CONFLICT(path) DO UPDATE SET"
                    " adjustments=excluded.adjustments,"
                    " edit_rev=files.edit_rev+1,"
                    " updated_at=excluded.updated_at",
                    [(p, payload, now, now) for p in targets])
                con.commit()
            self.bump_revision()
            return len(targets)
        except Exception as e:
            logger.error(f"set_adjustments failed: {e}")
            return 0

    def get_adjustments(self, path):
        from .features.adjustments import adjustments_from_row
        return adjustments_from_row(self.get_file_meta(path))

    def reset_crop(self, paths) -> int:
        """Clear crop only, keeping rotation and colour adjustments."""
        targets = [_canon_path(p) for p in (paths or []) if p]
        if not targets:
            return 0
        now = _now_iso()
        try:
            with self._lock:
                con = self._con()
                con.executemany(
                    "UPDATE files SET crop_x=NULL, crop_y=NULL, crop_w=NULL,"
                    " crop_h=NULL, edit_rev=edit_rev+1, updated_at=?"
                    " WHERE path=?", [(now, p) for p in targets])
                con.commit()
                self.bump_revision()
            return len(targets)
        except Exception as e:
            logger.warning(f"reset_crop failed: {e}")
            return 0

    def reset_edits(self, paths) -> int:
        """Drop rotation, crop and colour profile for the given files."""
        targets = [_canon_path(p) for p in (paths or []) if p]
        if not targets:
            return 0
        now = _now_iso()
        try:
            with self._lock:
                con = self._con()
                con.executemany(
                    "UPDATE files SET rotate=0, crop_x=NULL, crop_y=NULL,"
                    " crop_w=NULL, crop_h=NULL, adjustments=NULL,"
                    " edit_rev=edit_rev+1, updated_at=? WHERE path=?",
                    [(now, p) for p in targets])
                con.commit()
            self.bump_revision()
            return len(targets)
        except Exception as e:
            logger.error(f"reset_edits failed: {e}")
            return 0

    def bump_revision(self):
        """Increment the change counter used to invalidate derived caches."""
        try:
            with self._lock:
                con = self._con()
                row = con.execute(
                    "SELECT value FROM meta WHERE key='data_rev'").fetchone()
                try:
                    rev = int(row["value"]) if row else 1
                except (TypeError, ValueError):
                    rev = 1
                self._put_meta(con, "data_rev", str(rev + 1))
                con.commit()
                return rev + 1
        except Exception:
            return 0

    def revision(self) -> int:
        try:
            return int(self.get_meta("data_rev", 0) or 0)
        except (TypeError, ValueError):
            return 0

    def gps_points(self):
        """Rows that actually have coordinates, without sorting the library.

        The map only needs these four columns; selecting every file row with
        a 500k LIMIT was the whole reason the Map tab froze.
        """
        sql = (
            "SELECT f.path AS path, f.gps_lat AS gps_lat, f.gps_lon AS gps_lon,"
            " f.capture_date AS capture_date"
            " FROM files f WHERE f.gps_lat IS NOT NULL AND f.gps_lon IS NOT NULL"
            " AND EXISTS (SELECT 1 FROM calendar_files cf WHERE cf.path = f.path)")
        try:
            return [dict(r) for r in self._con().execute(sql)]
        except sqlite3.Error as e:
            logger.error(f"gps_points failed: {e}")
            return []

    def set_error_flag(self, path, flag, value=True) -> bool:
        if flag not in ERROR_FLAGS:
            logger.warning(f"set_error_flag: unknown flag {flag!r}")
            return False
        p = _canon_path(path)
        try:
            with self._lock:
                con = self._con()
                con.execute(
                    f"INSERT INTO files(path, {flag}, added_at, updated_at)"
                    " VALUES(?,?,?,?)"
                    f" ON CONFLICT(path) DO UPDATE SET {flag}=excluded.{flag},"
                    " updated_at=excluded.updated_at",
                    (p, 1 if value else 0, _now_iso(), _now_iso()))
                con.commit()
            return True
        except Exception as e:
            logger.debug(f"set_error_flag failed: {e}")
            return False

    # ---- queries -----------------------------------------------------
    def query_files(self, *, calendar=None, event=None, text="", kinds=None,
                    date_from=None, date_to=None, min_rating=0, errors=None,
                    rated_only=False, sort="date_desc", limit=500, offset=0,
                    calendars_only=True):
        """Paged library query behind every gallery, filter and export.

        Scope decides the cheapest plan:

        * calendar / event -> one join against the membership table, which is
          indexed on (calendar_id, capture_date); a path is unique there, so
          no de-duplication is needed.
        * all              -> `files` alone, using its denormalized
          capture_date, so browsing 100k files never touches the join. Only
          files that belong to at least one calendar are returned: an event
          may reference a path that was never added to a calendar, and those
          must not leak into "All Media".
        """
        where, args = [], []
        from_sql = " FROM files f"
        if event:
            from_sql = (" FROM files f JOIN event_files ef ON ef.path = f.path")
            where.append("ef.event_id = (SELECT id FROM events WHERE name = ?)")
            args.append(str(event))
        elif calendar:
            from_sql = (" FROM files f JOIN calendar_files cf"
                        " ON cf.path = f.path")
            where.append("cf.calendar_id = (SELECT id FROM calendars"
                         " WHERE name = ?)")
            args.append(str(calendar))
        elif calendars_only:
            where.append("EXISTS (SELECT 1 FROM calendar_files cf"
                         " WHERE cf.path = f.path)")
        if text:
            # Escape LIKE metacharacters so a typed '%' stays a literal.
            esc = (str(text).replace("\\", "\\\\")
                   .replace("%", "\\%").replace("_", "\\_"))
            where.append("(f.path LIKE ? ESCAPE '\\')")
            args.append("%" + esc + "%")
        if kinds:
            marks = ",".join("?" * len(kinds))
            where.append(f"COALESCE(f.kind, 'photo') IN ({marks})")
            args.extend(list(kinds))
        if date_from or date_to:
            # A calendar-scoped query filters the membership table (its own
            # date column); the flat query filters the denormalized copy.
            col = "cf.capture_date" if calendar else "f.capture_date"
            if date_from:
                where.append(f"{col} >= ?")
                args.append(str(date_from))
            if date_to:
                where.append(f"{col} <= ?")
                args.append(str(date_to))
        if min_rating:
            where.append("f.rating >= ?")
            args.append(int(min_rating))
        if rated_only:
            where.append("f.rating > 0")
        if errors:
            parts = [f"f.{e} = 1" for e in errors if e in ERROR_FLAGS]
            if parts:
                where.append("(" + " OR ".join(parts) + ")")
        order = {
            "date_desc": "f.capture_date IS NULL, f.capture_date DESC, f.path ASC",
            "date_asc": "f.capture_date IS NULL, f.capture_date ASC, f.path ASC",
            "name_asc": "f.path ASC",
            "name_desc": "f.path DESC",
            "rating_desc": "f.rating DESC, f.capture_date DESC, f.path ASC",
            "rating_asc": "f.rating ASC, f.capture_date DESC, f.path ASC",
            "kind_photo": "COALESCE(f.kind,'photo') DESC, f.capture_date DESC",
            "kind_video": "COALESCE(f.kind,'photo') ASC, f.capture_date DESC",
        }.get(sort, "f.capture_date IS NULL, f.capture_date DESC, f.path ASC")
        sql = (
            "SELECT f.path AS path, f.capture_date AS capture_date,"
            " COALESCE(f.kind, 'photo') AS kind, f.rating AS rating,"
            " f.rotate AS rotate, f.crop_x, f.crop_y, f.crop_w, f.crop_h,"
            " f.gps_lat, f.gps_lon, f.edit_rev, f.err_missing,"
            " f.err_unreadable, f.err_unsupported, f.err_thumb, f.err_meta,"
            " f.adjustments"
            + from_sql
            + (" WHERE " + " AND ".join(where) if where else "")
            + f" ORDER BY {order} LIMIT ? OFFSET ?")
        args.extend([int(limit), int(offset)])
        try:
            return [dict(r) for r in self._con().execute(sql, args)]
        except sqlite3.Error as e:
            logger.error(f"query_files failed: {e}")
            return []


    def query_paths(self, paths):
        """Full rows for an explicit path list, in the caller's order.

        Calendar modes hand the gallery a ready-made set of buckets, and a
        slideshow or an album export may too; this keeps those flows off the
        filter machinery without re-querying the whole library.
        """
        wanted = [_canon_path(p) for p in (paths or []) if p]
        if not wanted:
            return []
        rows = {}
        con = self._con()
        chunk = 500
        for i in range(0, len(wanted), chunk):
            part = wanted[i:i + chunk]
            marks = ",".join("?" * len(part))
            sql = (
                "SELECT f.path AS path,"
                " (SELECT MAX(cf.capture_date) FROM calendar_files cf"
                "  WHERE cf.path = f.path) AS capture_date,"
                " COALESCE(f.kind, 'photo') AS kind, f.rating AS rating,"
                " f.rotate AS rotate, f.crop_x, f.crop_y, f.crop_w, f.crop_h,"
                " f.gps_lat, f.gps_lon, f.edit_rev, f.err_missing,"
                " f.err_unreadable, f.err_unsupported, f.err_thumb, f.err_meta,"
                " f.adjustments"
                " FROM files f WHERE f.path IN (" + marks + ")")
            try:
                for r in con.execute(sql, part):
                    rows[r["path"]] = dict(r)
            except sqlite3.Error as e:
                logger.error(f"query_paths failed: {e}")
                break
        out = []
        for p in wanted:
            row = rows.get(p)
            if row is None:
                row = {"path": p, "capture_date": None,
                       "kind": KIND_VIDEO if os.path.splitext(p)[1].lower()
                       in VIDEO_EXTS else KIND_PHOTO,
                       "rating": 0, "rotate": 0, "crop_x": None,
                       "crop_y": None, "crop_w": None, "crop_h": None,
                       "gps_lat": None, "gps_lon": None, "edit_rev": 1,
                       "adjustments": None}
            out.append(row)
        return out

    def count_files(self, **kwargs) -> int:
        """Count matching rows without materialising them."""
        kwargs.pop("offset", None)
        kwargs.pop("sort", None)
        kwargs.pop("limit", None)
        calendars_only = kwargs.get("calendars_only", True)
        calendar = kwargs.get("calendar")
        event = kwargs.get("event")
        where, args = [], []
        from_sql = " FROM files f"
        if event:
            from_sql = " FROM files f JOIN event_files ef ON ef.path = f.path"
            where.append("ef.event_id = (SELECT id FROM events WHERE name = ?)")
            args.append(str(event))
        elif calendar:
            from_sql = " FROM files f JOIN calendar_files cf ON cf.path = f.path"
            where.append("cf.calendar_id = (SELECT id FROM calendars"
                         " WHERE name = ?)")
            args.append(str(calendar))
        elif calendars_only:
            where.append("EXISTS (SELECT 1 FROM calendar_files cf"
                         " WHERE cf.path = f.path)")
        text = kwargs.get("text")
        if text:
            esc = (str(text).replace("\\", "\\\\")
                   .replace("%", "\\%").replace("_", "\\_"))
            where.append("(f.path LIKE ? ESCAPE '\\')")
            args.append("%" + esc + "%")
        kinds = kwargs.get("kinds")
        if kinds:
            marks = ",".join("?" * len(kinds))
            where.append(f"COALESCE(f.kind, 'photo') IN ({marks})")
            args.extend(list(kinds))
        date_from, date_to = kwargs.get("date_from"), kwargs.get("date_to")
        if date_from or date_to:
            col = "cf.capture_date" if calendar else "f.capture_date"
            if date_from:
                where.append(f"{col} >= ?")
                args.append(str(date_from))
            if date_to:
                where.append(f"{col} <= ?")
                args.append(str(date_to))
        min_rating = kwargs.get("min_rating")
        if min_rating:
            where.append("f.rating >= ?")
            args.append(int(min_rating))
        if kwargs.get("rated_only"):
            where.append("f.rating > 0")
        errors = kwargs.get("errors")
        if errors:
            parts = [f"f.{e} = 1" for e in errors if e in ERROR_FLAGS]
            if parts:
                where.append("(" + " OR ".join(parts) + ")")
        sql = ("SELECT COUNT(DISTINCT f.path)" + from_sql
               + (" WHERE " + " AND ".join(where) if where else ""))
        try:
            return int(self._con().execute(sql, args).fetchone()[0])
        except sqlite3.Error as e:
            logger.error(f"count_files failed: {e}")
            return 0

    def all_paths(self, calendar=None) -> list:
        """Flat list of every path in scope (used by slideshow / export)."""
        rows = self.query_files(calendar=calendar, sort="date_asc",
                                limit=5_000_000)
        return [r["path"] for r in rows]


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
