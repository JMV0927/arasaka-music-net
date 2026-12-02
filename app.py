from contextlib import closing
from functools import wraps
import hmac
import logging
import os
import secrets
import datetime
import sqlite3
from dotenv import load_dotenv

load_dotenv()

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from psycopg import Error as PsycopgError
from werkzeug.exceptions import RequestEntityTooLarge
from db import connect_db, execute_query, init_db
from media_storage import MAX_AUDIO_SIZE, MediaStorageError, delete_media, upload_media

app = Flask(__name__)
secret_key = os.environ.get("SECRET_KEY")
moderator_password = os.environ.get("MODERATOR_PASSWORD")
if not secret_key:
    raise RuntimeError("Set the SECRET_KEY environment variable before starting the app.")
if not moderator_password:
    raise RuntimeError("Set the MODERATOR_PASSWORD environment variable before starting the app.")
if len(moderator_password) < 16:
    raise RuntimeError("MODERATOR_PASSWORD must contain at least 16 characters.")

app.config.update(
    SECRET_KEY=secret_key,
    PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=12),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true",
    MAX_CONTENT_LENGTH=MAX_AUDIO_SIZE + 6 * 1024 * 1024,
)
MODERATOR_PASSWORD = moderator_password
logger = logging.getLogger(__name__)


def generate_csrf_token():
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf_token():
    expected_token = session.get("_csrf_token", "")
    submitted_token = request.form.get("csrf_token", "")
    if not expected_token or not hmac.compare_digest(submitted_token, expected_token):
        abort(400, description="Token de seguridad inválido.")


def require_form_text(field_name, label):
    value = request.form.get(field_name, "").strip()
    if not value:
        flash(f"{label} es obligatorio.", "error")
        return None
    return value


def moderator_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("is_moderator") is not True:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


init_db()


def cleanup_uploaded_assets(assets):
    failed_media = []
    for media_type, public_id in assets:
        try:
            delete_media(public_id, media_type)
        except MediaStorageError:
            logger.exception("Could not clean up uploaded %s asset %s", media_type, public_id)
            failed_media.append(media_type)
    return failed_media


@app.errorhandler(RequestEntityTooLarge)
def handle_upload_too_large(_error):
    flash("La subida supera el límite permitido: 20 MB para audio y 5 MB para carátula.", "error")
    return redirect(url_for("index"))


@app.route("/")
def index():
    query = request.args.get("q", "").lower()
    with closing(connect_db()) as conn:
        if query:
            songs = execute_query(
                conn,
                "SELECT * FROM songs WHERE LOWER(title) LIKE ? OR LOWER(artist) LIKE ? OR LOWER(genre) LIKE ?",
                (f"%{query}%", f"%{query}%", f"%{query}%"),
            ).fetchall()
        else:
            songs = execute_query(conn, "SELECT * FROM songs").fetchall()

        feed = execute_query(conn, """
            SELECT threads.id, threads.author, threads.timestamp, threads.content, threads.upvotes, songs.title, songs.artist
            FROM threads
            JOIN songs ON threads.song_id = songs.id
            ORDER BY threads.id DESC
        """).fetchall()
    
    return render_template(
        "index.html",
        songs=songs,
        feed=feed,
        query=query,
        is_moderator=session.get("is_moderator") is True,
        csrf_token=generate_csrf_token(),
    )


@app.route("/moderator/login", methods=["GET", "POST"])
def moderator_login():
    if request.method == "POST":
        validate_csrf_token()
        submitted_password = request.form.get("password", "")
        if hmac.compare_digest(submitted_password.encode("utf-8"), MODERATOR_PASSWORD.encode("utf-8")):
            session.clear()
            session["is_moderator"] = True
            session.permanent = True
            return redirect(url_for("index"))
        return render_template(
            "moderator_login.html",
            csrf_token=generate_csrf_token(),
            error="Clave incorrecta.",
        ), 401

    return render_template("moderator_login.html", csrf_token=generate_csrf_token())


@app.route("/moderator/logout", methods=["POST"])
@moderator_required
def moderator_logout():
    validate_csrf_token()
    session.clear()
    return redirect(url_for("index"))


@app.route("/moderator/songs/<int:song_id>/delete", methods=["POST"])
@moderator_required
def moderator_delete_song(song_id):
    validate_csrf_token()
    with closing(connect_db()) as conn:
        song = execute_query(
            conn,
            "SELECT cover_public_id, audio_public_id FROM songs WHERE id = ?",
            (song_id,),
        ).fetchone()
        if song is None:
            abort(404)
        with conn:
            execute_query(conn, "DELETE FROM threads WHERE song_id = ?", (song_id,))
            execute_query(conn, "DELETE FROM songs WHERE id = ?", (song_id,))

    failed_media = cleanup_uploaded_assets((("cover", song[0]), ("audio", song[1])))
    if failed_media:
        flash(
            "La canción se eliminó, pero no se pudieron borrar todos sus archivos de Cloudinary. "
            "Revisa los registros del servicio.",
            "error",
        )
    return redirect(url_for("index"))


@app.route("/moderator/threads/<int:thread_id>/delete", methods=["POST"])
@moderator_required
def moderator_delete_thread(thread_id):
    validate_csrf_token()
    with closing(connect_db()) as conn:
        with conn:
            result = execute_query(conn, "DELETE FROM threads WHERE id = ?", (thread_id,))
    if result.rowcount == 0:
        abort(404)
    return redirect(url_for("index"))

@app.route("/api/feed")
def api_feed():
    with closing(connect_db()) as conn:
        rows = execute_query(conn, """
            SELECT threads.id, threads.author, threads.timestamp, threads.content,
                   threads.upvotes, songs.title
            FROM threads
            JOIN songs ON threads.song_id = songs.id
            ORDER BY threads.id DESC
        """).fetchall()
    feed = [
        {
            "id": row[0],
            "author": row[1],
            "timestamp": row[2],
            "content": row[3],
            "upvotes": row[4],
            "song": row[5],
        }
        for row in rows
    ]
    return jsonify(feed)

@app.route("/add_song", methods=["POST"])
def add_song():
    validate_csrf_token()
    title = require_form_text("title", "El nombre de la canción")
    artist = require_form_text("artist", "El artista")
    creator = require_form_text("creator", "El creador")
    genre = require_form_text("genre", "El género")
    release_date = require_form_text("release_date", "La fecha")
    duration = require_form_text("duration", "La duración")
    lyrics = require_form_text("lyrics", "La letra")

    if not all((title, artist, creator, genre, release_date, duration, lyrics)):
        return redirect(url_for("index"))

    genre_desc = request.form.get("genre_desc", "").strip()
    artist_info = request.form.get("artist_info", "").strip()

    cover_file = request.files.get("cover")
    audio_file = request.files.get("audio")
    uploaded_assets = []
    with closing(connect_db()) as conn:
        try:
            cover = upload_media(cover_file, "cover") if cover_file and cover_file.filename else None
            if cover:
                uploaded_assets.append(("cover", cover["public_id"]))
            audio = upload_media(audio_file, "audio") if audio_file and audio_file.filename else None
            if audio:
                uploaded_assets.append(("audio", audio["public_id"]))

            with conn:
                execute_query(conn, """
                    INSERT INTO songs (
                        title, artist, creator, genre, genre_desc, release_date, duration,
                        artist_info, lyrics, cover_url, cover_public_id, audio_url, audio_public_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    title, artist, creator, genre, genre_desc, release_date, duration,
                    artist_info, lyrics,
                    cover["url"] if cover else None,
                    cover["public_id"] if cover else None,
                    audio["url"] if audio else None,
                    audio["public_id"] if audio else None,
                ))
        except MediaStorageError as exc:
            cleanup_uploaded_assets(uploaded_assets)
            flash(str(exc), "error")
            return redirect(url_for("index"))
        except (sqlite3.Error, PsycopgError):
            cleanup_uploaded_assets(uploaded_assets)
            raise

    flash("Canción agregada correctamente.", "success")
    return redirect(url_for("index"))

@app.route("/post_thread/<int:song_id>", methods=["POST"])
def post_thread(song_id):
    validate_csrf_token()
    author = request.form.get("author", "Netrunner_Anónimo").strip()
    content = request.form.get("content", "").strip()
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if content and author:
        with closing(connect_db()) as conn:
            song = execute_query(conn, "SELECT id FROM songs WHERE id = ?", (song_id,)).fetchone()
            if song is None:
                abort(404)
            with conn:
                execute_query(conn, """
                    INSERT INTO threads (song_id, author, timestamp, content, upvotes)
                    VALUES (?, ?, ?, ?, 0)
                """, (song_id, author, timestamp, content))
    else:
        flash("El alias y el comentario son obligatorios.", "error")
    return redirect(url_for("index"))

@app.route("/upvote/<int:thread_id>", methods=["POST"])
def upvote(thread_id):
    validate_csrf_token()
    with closing(connect_db()) as conn:
        with conn:
            result = execute_query(
                conn,
                "UPDATE threads SET upvotes = upvotes + 1 WHERE id = ?",
                (thread_id,),
            )
    if result.rowcount == 0:
        abort(404)
    return redirect(url_for("index"))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)