import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import db
from migrate_sqlite_to_postgres import SONG_COLUMNS, merge_backup_rows, read_sqlite_backup


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.original_database_path = db.DATABASE_PATH
        self.addCleanup(setattr, db, "DATABASE_PATH", self.original_database_path)
        self.environment = patch.dict(os.environ, {"DATABASE_URL_REQUIRED": "false"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        os.environ.pop("DATABASE_URL", None)

    def create_database(self, path):
        with patch.object(db, "DATABASE_PATH", path):
            db.init_db()

    def insert_song(self, connection, title):
        connection.execute(
            """
            INSERT INTO songs (title, artist, creator, genre, genre_desc, release_date, duration, artist_info, lyrics)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (title, "Artist", "Creator", "Genre", "", "2025", "3:00", "", "Lyrics"),
        )

    def test_sqlite_initialization_remains_idempotent(self):
        database_path = Path(self.temp_dir.name) / "local.sqlite"
        with patch.object(db, "DATABASE_PATH", database_path):
            db.init_db()
            db.init_db()
            with closing(db.connect_db()) as connection:
                song_count = connection.execute("SELECT COUNT(*) FROM songs").fetchone()[0]
                thread_count = connection.execute("SELECT COUNT(*) FROM threads").fetchone()[0]

        self.assertEqual(song_count, 1)
        self.assertEqual(thread_count, 1)

    def test_sqlite_initialization_adds_media_columns_without_losing_songs(self):
        database_path = Path(self.temp_dir.name) / "legacy.sqlite"
        with closing(sqlite3.connect(database_path)) as connection:
            with connection:
                connection.execute("""
                    CREATE TABLE songs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT, artist TEXT, creator TEXT, genre TEXT,
                        genre_desc TEXT, release_date TEXT, duration TEXT,
                        artist_info TEXT, lyrics TEXT
                    )
                """)
                self.insert_song(connection, "Existing song")

        with patch.object(db, "DATABASE_PATH", database_path):
            db.init_db()
            with closing(db.connect_db()) as connection:
                columns = {row[1] for row in connection.execute("PRAGMA table_info(songs)")}
                song_count = connection.execute("SELECT COUNT(*) FROM songs").fetchone()[0]
                song_title = connection.execute("SELECT title FROM songs").fetchone()[0]

        self.assertTrue(set(SONG_COLUMNS[10:]).issubset(columns))
        self.assertEqual(song_count, 1)
        self.assertEqual(song_title, "Existing song")

    def test_backup_import_reads_legacy_sqlite_without_media_columns(self):
        source_path = Path(self.temp_dir.name) / "legacy.sqlite"
        with closing(sqlite3.connect(source_path)) as source:
            with source:
                source.execute("""
                    CREATE TABLE songs (
                        id INTEGER PRIMARY KEY, title TEXT, artist TEXT, creator TEXT,
                        genre TEXT, genre_desc TEXT, release_date TEXT, duration TEXT,
                        artist_info TEXT, lyrics TEXT
                    )
                """)
                source.execute("""
                    CREATE TABLE threads (
                        id INTEGER PRIMARY KEY, song_id INTEGER, author TEXT,
                        timestamp TEXT, content TEXT, upvotes INTEGER DEFAULT 0
                    )
                """)
                self.insert_song(source, "Legacy song")
                source.execute(
                    "INSERT INTO threads (song_id, author, timestamp, content, upvotes) VALUES (1, ?, ?, ?, 0)",
                    ("Legacy author", "2026-01-01 12:00:00", "Legacy post"),
                )

        songs, threads = read_sqlite_backup(source_path)

        self.assertEqual(len(songs[0]), len(SONG_COLUMNS))
        self.assertEqual(songs[0][1], "Legacy song")
        self.assertEqual(songs[0][10:], (None, None, None, None))
        self.assertEqual(len(threads), 1)

    def test_backup_import_merges_idempotently(self):
        source_path = Path(self.temp_dir.name) / "source.sqlite"
        destination_path = Path(self.temp_dir.name) / "destination.sqlite"
        self.create_database(source_path)
        self.create_database(destination_path)

        with closing(sqlite3.connect(source_path)) as source:
            with source:
                self.insert_song(source, "Backup song")
                source.execute(
                    """
                    UPDATE songs
                    SET cover_url = ?, cover_public_id = ?, audio_url = ?, audio_public_id = ?
                    WHERE title = ?
                    """,
                    (
                        "https://res.cloudinary.com/test/image/upload/cover.webp",
                        "covers/test",
                        "https://res.cloudinary.com/test/video/upload/audio.mp3",
                        "audio/test",
                        "Backup song",
                    ),
                )
                source.execute(
                    "INSERT INTO threads (song_id, author, timestamp, content, upvotes) VALUES (2, ?, ?, ?, 0)",
                    ("Backup author", "2026-01-01 12:00:00", "Backup post"),
                )

        songs, threads = read_sqlite_backup(source_path)
        with patch.object(db, "DATABASE_PATH", destination_path):
            with closing(db.connect_db()) as destination:
                with destination:
                    merge_backup_rows(destination, songs, threads, postgres=False)
                with destination:
                    merge_backup_rows(destination, songs, threads, postgres=False)
                song_count = destination.execute("SELECT COUNT(*) FROM songs").fetchone()[0]
                thread_count = destination.execute("SELECT COUNT(*) FROM threads").fetchone()[0]
                media_row = destination.execute(
                    "SELECT cover_url, cover_public_id, audio_url, audio_public_id FROM songs WHERE title = ?",
                    ("Backup song",),
                ).fetchone()

        self.assertEqual(song_count, 2)
        self.assertEqual(thread_count, 2)
        self.assertEqual(media_row, (
            "https://res.cloudinary.com/test/image/upload/cover.webp",
            "covers/test",
            "https://res.cloudinary.com/test/video/upload/audio.mp3",
            "audio/test",
        ))

    def test_backup_import_refuses_conflicting_ids_without_partial_writes(self):
        source_path = Path(self.temp_dir.name) / "source.sqlite"
        destination_path = Path(self.temp_dir.name) / "destination.sqlite"
        self.create_database(source_path)
        self.create_database(destination_path)

        with closing(sqlite3.connect(source_path)) as source:
            with source:
                self.insert_song(source, "Source song")
                self.insert_song(source, "Additional source song")
        songs, threads = read_sqlite_backup(source_path)

        with closing(sqlite3.connect(destination_path)) as destination:
            with destination:
                destination.execute(
                    """
                    INSERT INTO songs (title, artist, creator, genre, genre_desc, release_date, duration, artist_info, lyrics)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    ("Different song", "Artist", "Creator", "Genre", "", "2025", "3:00", "", "Lyrics"),
                )

        with patch.object(db, "DATABASE_PATH", destination_path):
            with closing(db.connect_db()) as destination:
                with self.assertRaisesRegex(ValueError, "conflicting songs"):
                    with destination:
                        merge_backup_rows(destination, songs, threads, postgres=False)
                song_count = destination.execute("SELECT COUNT(*) FROM songs").fetchone()[0]

        self.assertEqual(song_count, 2)

    def test_postgres_queries_use_psycopg_placeholders(self):
        class RecordingConnection:
            def execute(self, statement, parameters):
                self.statement = statement
                self.parameters = parameters
                return self

        connection = RecordingConnection()
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://example.invalid/db"}):
            db.execute_query(connection, "SELECT * FROM songs WHERE id = ?", (7,))

        self.assertEqual(connection.statement, "SELECT * FROM songs WHERE id = %s")
        self.assertEqual(connection.parameters, (7,))

    def test_required_postgres_refuses_to_fall_back_to_sqlite(self):
        os.environ.pop("DATABASE_URL", None)
        with patch.dict(os.environ, {"DATABASE_URL_REQUIRED": "true"}):
            with self.assertRaisesRegex(RuntimeError, "DATABASE_URL is required"):
                db.init_db()

    def test_sqlite_enables_foreign_key_constraints(self):
        database_path = Path(self.temp_dir.name) / "foreign-keys.sqlite"
        with patch.object(db, "DATABASE_PATH", database_path):
            db.init_db()
            with closing(db.connect_db()) as connection:
                foreign_keys_enabled = connection.execute("PRAGMA foreign_keys").fetchone()[0]
        self.assertEqual(foreign_keys_enabled, 1)


if __name__ == "__main__":
    unittest.main()
