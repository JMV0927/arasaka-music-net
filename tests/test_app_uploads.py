import os
import tempfile
import unittest
from contextlib import closing
from io import BytesIO
from pathlib import Path
from unittest.mock import patch


_test_database = tempfile.TemporaryDirectory()
_environment_keys = ("DATABASE_PATH", "DATABASE_URL", "DATABASE_URL_REQUIRED", "SECRET_KEY", "MODERATOR_PASSWORD")
_original_environment = {key: os.environ.get(key) for key in _environment_keys}
os.environ.update({
    "DATABASE_PATH": str(Path(_test_database.name) / "uploads.sqlite"),
    "DATABASE_URL_REQUIRED": "false",
    "SECRET_KEY": "test-secret-key",
    "MODERATOR_PASSWORD": "test-moderator-password",
})
os.environ.pop("DATABASE_URL", None)

import app as web_app
import db
from media_storage import MediaStorageError

for _key, _value in _original_environment.items():
    if _value is None:
        os.environ.pop(_key, None)
    else:
        os.environ[_key] = _value


class SongUploadRouteTests(unittest.TestCase):
    def setUp(self):
        self.original_database_url = os.environ.pop("DATABASE_URL", None)
        self.original_database_url_required = os.environ.get("DATABASE_URL_REQUIRED")
        os.environ["DATABASE_URL_REQUIRED"] = "false"
        self.addCleanup(self.restore_environment)
        self.client = web_app.app.test_client()
        with closing(db.connect_db()) as connection:
            with connection:
                connection.execute("DELETE FROM songs WHERE title = ?", ("Uploaded track",))

    def restore_environment(self):
        if self.original_database_url is not None:
            os.environ["DATABASE_URL"] = self.original_database_url
        if self.original_database_url_required is None:
            os.environ.pop("DATABASE_URL_REQUIRED", None)
        else:
            os.environ["DATABASE_URL_REQUIRED"] = self.original_database_url_required

    def song_fields(self):
        return {
            "title": "Uploaded track",
            "artist": "Test artist",
            "creator": "Test creator",
            "genre": "Test genre",
            "release_date": "2026",
            "duration": "3:20",
            "lyrics": "Test lyrics",
        }

    def csrf_token(self):
        self.client.get("/")
        with self.client.session_transaction() as session_data:
            return session_data["_csrf_token"]

    def find_song(self):
        with closing(db.connect_db()) as connection:
            return connection.execute(
                "SELECT cover_url, cover_public_id, audio_url, audio_public_id FROM songs WHERE title = ?",
                ("Uploaded track",),
            ).fetchone()

    def test_form_accepts_optional_media_and_saves_cloudinary_references(self):
        cover = {"url": "https://res.cloudinary.com/test/image/upload/cover.webp", "public_id": "covers/test"}
        audio = {"url": "https://res.cloudinary.com/test/video/upload/audio.mp3", "public_id": "audio/test"}
        with patch.object(web_app, "upload_media", side_effect=[cover, audio]) as upload:
            response = self.client.post(
                "/add_song",
                data={
                    **self.song_fields(),
                    "csrf_token": self.csrf_token(),
                    "cover": (BytesIO(b"cover"), "cover.webp"),
                    "audio": (BytesIO(b"audio"), "track.mp3"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual([call.args[1] for call in upload.call_args_list], ["cover", "audio"])
        self.assertEqual(self.find_song(), (
            cover["url"], cover["public_id"], audio["url"], audio["public_id"],
        ))
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn(cover["url"], page)
        self.assertIn(audio["url"], page)

    def test_upload_error_is_shown_and_song_is_not_saved(self):
        with patch.dict(os.environ, {"CLOUDINARY_URL": ""}):
            response = self.client.post(
                "/add_song",
                data={
                    **self.song_fields(),
                    "csrf_token": self.csrf_token(),
                    "cover": (BytesIO(b"cover"), "cover.webp"),
                },
                content_type="multipart/form-data",
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"CLOUDINARY_URL", response.data)
        self.assertIsNone(self.find_song())

    def test_text_only_song_submission_remains_supported(self):
        response = self.client.post(
            "/add_song",
            data={**self.song_fields(), "csrf_token": self.csrf_token()},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.find_song(), (None, None, None, None))

    def test_missing_required_field_is_rejected(self):
        fields = self.song_fields()
        fields.pop("creator")
        response = self.client.post(
            "/add_song",
            data={**fields, "csrf_token": self.csrf_token()},
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"El creador es obligatorio", response.data)
        self.assertIsNone(self.find_song())

    def test_post_thread_requires_csrf_and_existing_song(self):
        csrf_token = self.csrf_token()
        response = self.client.post(
            "/post_thread/999999",
            data={"author": "Test", "content": "Test post", "csrf_token": csrf_token},
        )
        self.assertEqual(response.status_code, 404)

        missing_token = self.client.post(
            "/post_thread/1",
            data={"author": "Test", "content": "Test post"},
        )
        self.assertEqual(missing_token.status_code, 400)

    def test_upvote_requires_post_and_updates_existing_thread(self):
        get_response = self.client.get("/upvote/1")
        self.assertEqual(get_response.status_code, 405)

        response = self.client.post(
            "/upvote/1",
            data={"csrf_token": self.csrf_token()},
        )
        self.assertEqual(response.status_code, 302)


if __name__ == "__main__":
    unittest.main()
