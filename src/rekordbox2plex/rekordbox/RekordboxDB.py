from pysqlcipher3 import dbapi2 as sqlite
from ..config import get_db_pass, get_db_path
from ..utils.logger import logger
from ..utils.helpers import get_boolenv
from ..utils.rb_db_safety import stat_signature, wal_state
import os
import sys
import atexit
import shutil
import tempfile
import time


COPY_ATTEMPTS = 5
COPY_RETRY_SECONDS = 1.0


def close_connection():
    db = RekordboxDB()
    db.close()


def setup_db_connection():
    atexit.register(close_connection)  # first, so a failed start cleans up too
    try:
        db = RekordboxDB()
        # SQLCipher only notices a wrong password when it reads something.
        db.cursor.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except Exception as e:
        sys.exit(f"Cannot connect to DB. Please check DB path and password. Error: {e}")


class RekordboxDB:
    _instance = None
    _conn = None
    _cursor = None
    _db_path = None
    _temp_dir = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(RekordboxDB, cls).__new__(cls)
        return cls._instance

    def make_temp_db_copy(self, db_path):
        """Copy the DB, with the changes still in its ``-wal``, to a private folder.

        The two files only belong together if neither changes while they are copied,
        so that is checked and the copy retried."""
        self._temp_dir = tempfile.mkdtemp(prefix="rekordbox2plex-")
        temp_db_path = os.path.join(self._temp_dir, "master.db")
        for attempt in range(COPY_ATTEMPTS):
            if attempt:
                time.sleep(COPY_RETRY_SECONDS)
            before = stat_signature(db_path)
            shutil.copyfile(db_path, temp_db_path)
            _, wal_size = wal_state(db_path)
            if wal_size:
                shutil.copyfile(db_path + "-wal", temp_db_path + "-wal")
            elif os.path.exists(temp_db_path + "-wal"):
                os.remove(temp_db_path + "-wal")  # from an earlier attempt
            if stat_signature(db_path) == before:
                break
        else:
            raise RuntimeError(f"{db_path} keeps changing; try again in a moment")
        self._db_path = temp_db_path
        logger.debug(f"Copied Rekordbox DB to temporary location: {temp_db_path}")

    def delete_temp_db_copy(self):
        if self._temp_dir:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            logger.debug(f"Deleted temporary Rekordbox DB copy: {self._db_path}")
            self._temp_dir = None

    def connect(self):
        if self._conn is None:
            DB_PATH = get_db_path()
            self._db_path = DB_PATH
            if get_boolenv("REKORDBOX_COPY_DB_BEFORE_SYNC", True):
                self.make_temp_db_copy(DB_PATH)
            DB_PASSWORD = get_db_pass()
            uri = f"file:{self._db_path}?mode=ro"
            self._conn = sqlite.connect(uri, uri=True)
            self._conn.row_factory = sqlite.Row
            self._cursor = self._conn.cursor()
            self._cursor.execute(f"PRAGMA key='{DB_PASSWORD}';")
            # Optional: Set some performance pragmas
            self._cursor.execute("PRAGMA temp_store = MEMORY")
            self._cursor.execute("PRAGMA cache_size = 10000")
        return self._conn, self._cursor

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None
            self._cursor = None
        self.delete_temp_db_copy()

    @property
    def cursor(self):
        if self._cursor is None:
            self.connect()
        return self._cursor

    @property
    def connection(self):
        if self._conn is None:
            self.connect()
        return self._conn
