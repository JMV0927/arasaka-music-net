import argparse
from contextlib import closing
from getpass import getpass
import os
from pathlib import Path
import sqlite3

from db import (
    DEFAULT_SONG_ROW,
    DEFAULT_THREAD_ROW,
    SONG_MEDIA_COLUMNS,
    connect_db,
    execute_query,
    init_db,
    uses_postgres,
)


SONG_COLUMNS = (
    "id", "title", "artist", "creator", "genre",
    "genre_desc", "release_date", "duration", "artist_info", "lyrics",
    *SONG_MEDIA_COLUMNS,
)
REQUIRED_SONG_COLUMNS = SONG_COLUMNS[:10]
THREAD_COLUMNS = ("id", "song_id", "author", "timestamp", "content", "upvotes")


def read_sqlite_backup(path):
    if not path.is_file():
        raise FileNotFoundError(f"SQLite backup not found: {path}")

    connection = sqlite3.connect(path)
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
        if integrity != ("ok",):
            raise ValueError("The SQLite backup failed its integrity check.")

        try:
            available_song_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(songs)").fetchall()
            }
            if not set(REQUIRED_SONG_COLUMNS).issubset(available_song_columns):
                raise ValueError("The SQLite backup does not have the expected songs and threads tables.")

            selected_song_columns = tuple(
                column for column in SONG_COLUMNS if column in available_song_columns
            )
            raw_songs = connection.execute(
                f"SELECT {', '.join(selected_song_columns)} FROM songs ORDER BY id"
            ).fetchall()
            selected_indexes = {
                column: index for index, column in enumerate(selected_song_columns)
            }
            songs = [
                tuple(row[selected_indexes[column]] if column in selected_indexes else None for column in SONG_COLUMNS)
                for row in raw_songs
            ]
            threads = connection.execute(
                f"SELECT {', '.join(THREAD_COLUMNS)} FROM threads ORDER BY id"
            ).fetchall()
        except sqlite3.Error as exc:
            raise ValueError("The SQLite backup does not have the expected songs and threads tables.") from exc

        if not songs:
            raise ValueError("The SQLite backup contains no songs.")
        song_ids = {row[0] for row in songs}
        if any(row[1] not in song_ids for row in threads):
            raise ValueError("The SQLite backup contains a publication for a missing song.")
        return songs, threads
    finally:
        connection.close()


def merge_backup_rows(connection, songs, threads, postgres):
    existing_songs = execute_query(connection, "SELECT * FROM songs ORDER BY id").fetchall()
    existing_threads = execute_query(connection, "SELECT * FROM threads ORDER BY id").fetchall()
    only_seed_data = (
        existing_songs == [DEFAULT_SONG_ROW]
        and existing_threads == [DEFAULT_THREAD_ROW]
    )

    conflicts = []
    for row in songs:
        existing = execute_query(connection, "SELECT * FROM songs WHERE id = ?", (row[0],)).fetchone()
        if existing is not None and tuple(existing) != tuple(row) and not only_seed_data:
            conflicts.append(("song", row[0]))
    for row in threads:
        existing = execute_query(connection, "SELECT * FROM threads WHERE id = ?", (row[0],)).fetchone()
        if existing is not None and tuple(existing) != tuple(row) and not only_seed_data:
            conflicts.append(("publication", row[0]))
    if conflicts:
        song_conflicts = sum(kind == "song" for kind, _ in conflicts)
        thread_conflicts = len(conflicts) - song_conflicts
        raise ValueError(
            "Import stopped without writing data because the destination contains "
            f"{song_conflicts} conflicting songs and {thread_conflicts} conflicting publications."
        )

    song_columns = ", ".join(SONG_COLUMNS)
    song_values = ", ".join("?" for _ in SONG_COLUMNS)
    song_updates = ", ".join(f"{column} = excluded.{column}" for column in SONG_COLUMNS[1:])
    thread_columns = ", ".join(THREAD_COLUMNS)
    thread_values = ", ".join("?" for _ in THREAD_COLUMNS)
    thread_updates = ", ".join(f"{column} = excluded.{column}" for column in THREAD_COLUMNS[1:])

    for row in songs:
        execute_query(connection, f"""
            INSERT INTO songs ({song_columns}) VALUES ({song_values})
            ON CONFLICT(id) DO UPDATE SET {song_updates}
        """, row)
    for row in threads:
        execute_query(connection, f"""
            INSERT INTO threads ({thread_columns}) VALUES ({thread_values})
            ON CONFLICT(id) DO UPDATE SET {thread_updates}
        """, row)

    if postgres:
        execute_query(connection, """
            SELECT setval(
                pg_get_serial_sequence('songs', 'id'),
                COALESCE(MAX(id), 1),
                COUNT(*) > 0
            ) FROM songs
        """)
        execute_query(connection, """
            SELECT setval(
                pg_get_serial_sequence('threads', 'id'),
                COALESCE(MAX(id), 1),
                COUNT(*) > 0
            ) FROM threads
        """)


def main():
    parser = argparse.ArgumentParser(
        description="Import songs and publications from a local SQLite backup into Neon PostgreSQL."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(__file__).resolve().parent / "arasaka_music.db",
        help="Path to the SQLite backup (default: arasaka_music.db in the project root).",
    )
    args = parser.parse_args()
    songs, threads = read_sqlite_backup(args.source.resolve())

    if not os.environ.get("DATABASE_URL"):
        os.environ["DATABASE_URL"] = getpass("Neon DATABASE_URL (input is hidden): ").strip()
    if not uses_postgres():
        raise RuntimeError("Set DATABASE_URL to a Neon PostgreSQL connection string.")

    init_db()
    with closing(connect_db()) as connection:
        with connection:
            merge_backup_rows(connection, songs, threads, postgres=True)

    print(f"Migration complete: {len(songs)} songs and {len(threads)} publications merged.")


if __name__ == "__main__":
    main()
