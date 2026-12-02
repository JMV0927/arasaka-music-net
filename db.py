from pathlib import Path
import os
import sqlite3


DATABASE_PATH = Path(os.environ.get(
    "DATABASE_PATH",
    str(Path(__file__).resolve().parent / "arasaka_music.db"),
))

DEFAULT_SONG = (
    "Chippin In", "SAMURAI (Refused)", "Johnny Silverhand / Refused",
    "Cyberpunk / Hard Rock", "Subgénero de rock pesado con temáticas de rebelión anti-corporativa.",
    "2077", "3:33", "SAMURAI fue una famosa banda de chrome rock en Night City.",
    "Can you feel it?\nCan you touch it?\nGet up, on your feet, yeah!\nChippin in!",
)
DEFAULT_THREAD = (
    "V_Cyber", "2026-11-10 14:32:05",
    "Un clásico absoluto de Night City. La guitarra de Johnny suena increíble.", 5,
)
SONG_MEDIA_COLUMNS = ("cover_url", "cover_public_id", "audio_url", "audio_public_id")
DEFAULT_SONG_ROW = (1, *DEFAULT_SONG, None, None, None, None)
DEFAULT_THREAD_ROW = (1, 1, *DEFAULT_THREAD)


def get_database_url():
    database_url = os.environ.get("DATABASE_URL")
    if database_url is not None:
        database_url = database_url.strip()
        if not database_url:
            raise RuntimeError("DATABASE_URL cannot be empty.")
    return database_url


def uses_postgres():
    return get_database_url() is not None


def connect_db():
    database_url = get_database_url()
    if database_url is None:
        connection = sqlite3.connect(DATABASE_PATH)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    try:
        import psycopg
        from psycopg.rows import tuple_row
    except ImportError as exc:
        raise RuntimeError("Install the psycopg dependency to use DATABASE_URL.") from exc

    return psycopg.connect(database_url, row_factory=tuple_row)


def execute_query(connection, statement, parameters=()):
    if uses_postgres():
        statement = statement.replace("?", "%s")
    return connection.execute(statement, parameters)


def init_db():
    if os.environ.get("DATABASE_URL_REQUIRED", "false").lower() == "true" and not uses_postgres():
        raise RuntimeError("DATABASE_URL is required; refusing to use ephemeral SQLite storage.")

    id_definition = "SERIAL PRIMARY KEY" if uses_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"
    connection = connect_db()
    try:
        with connection:
            execute_query(connection, f"""
                CREATE TABLE IF NOT EXISTS songs (
                    id {id_definition},
                    title TEXT, artist TEXT, creator TEXT, genre TEXT,
                    genre_desc TEXT, release_date TEXT, duration TEXT,
                    artist_info TEXT, lyrics TEXT,
                    cover_url TEXT, cover_public_id TEXT,
                    audio_url TEXT, audio_public_id TEXT
                )
            """)
            execute_query(connection, f"""
                CREATE TABLE IF NOT EXISTS threads (
                    id {id_definition},
                    song_id INTEGER,
                    author TEXT,
                    timestamp TEXT,
                    content TEXT,
                    upvotes INTEGER DEFAULT 0,
                    FOREIGN KEY(song_id) REFERENCES songs(id)
                )
            """)
            if uses_postgres():
                existing_song_columns = {
                    row[0] for row in execute_query(connection, """
                        SELECT column_name
                        FROM information_schema.columns
                        WHERE table_schema = current_schema() AND table_name = ?
                    """, ("songs",)).fetchall()
                }
            else:
                existing_song_columns = {
                    row[1] for row in execute_query(connection, "PRAGMA table_info(songs)").fetchall()
                }
            for column in SONG_MEDIA_COLUMNS:
                if column not in existing_song_columns:
                    execute_query(connection, f"ALTER TABLE songs ADD COLUMN {column} TEXT")

            song_count = execute_query(connection, "SELECT COUNT(*) FROM songs").fetchone()[0]
            if song_count == 0:
                execute_query(connection, """
                    INSERT INTO songs (title, artist, creator, genre, genre_desc, release_date, duration, artist_info, lyrics)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, DEFAULT_SONG)
                execute_query(connection, """
                    INSERT INTO threads (song_id, author, timestamp, content, upvotes)
                    VALUES (?, ?, ?, ?, ?)
                """, (1, *DEFAULT_THREAD))
    finally:
        connection.close()
