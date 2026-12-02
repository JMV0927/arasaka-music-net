import os
from io import BytesIO
import unittest
from unittest.mock import patch

from werkzeug.datastructures import FileStorage

from media_storage import MAX_AUDIO_SIZE, MediaStorageError, configure_cloudinary, upload_media, validate_media_file


class MediaStorageTests(unittest.TestCase):
    def create_upload(self, filename, content=b"media"):
        return FileStorage(stream=BytesIO(content), filename=filename)

    def test_accepts_supported_audio_and_cover_extensions(self):
        validate_media_file(self.create_upload("track.mp3"), "audio")
        validate_media_file(self.create_upload("cover.webp"), "cover")

    def test_rejects_unsupported_extension(self):
        with self.assertRaisesRegex(MediaStorageError, "Formato no válido"):
            validate_media_file(self.create_upload("track.exe"), "audio")

    def test_rejects_audio_above_twenty_megabytes(self):
        oversized_audio = self.create_upload("track.mp3", b"x" * (MAX_AUDIO_SIZE + 1))

        with self.assertRaisesRegex(MediaStorageError, "20 MB"):
            validate_media_file(oversized_audio, "audio")

    def test_upload_uses_cloudinary_video_resource_for_audio(self):
        upload = self.create_upload("track.mp3")
        cloudinary_response = {
            "secure_url": "https://res.cloudinary.com/test/video/upload/track.mp3",
            "public_id": "arasaka-music/audio/abc123",
        }
        with patch.dict(os.environ, {"CLOUDINARY_URL": "cloudinary://key:secret@test"}):
            with patch("media_storage.cloudinary.uploader.upload", return_value=cloudinary_response) as cloud_upload:
                uploaded = upload_media(upload, "audio")

        self.assertEqual(uploaded["url"], cloudinary_response["secure_url"])
        self.assertEqual(uploaded["public_id"], cloudinary_response["public_id"])
        self.assertEqual(cloud_upload.call_args.kwargs["resource_type"], "video")

    def test_upload_requires_cloudinary_configuration(self):
        upload = self.create_upload("track.mp3")
        with patch.dict(os.environ, {"CLOUDINARY_URL": ""}):
            with self.assertRaisesRegex(MediaStorageError, "CLOUDINARY_URL"):
                upload_media(upload, "audio")

    def test_upload_reports_incomplete_cloudinary_credentials(self):
        upload = self.create_upload("track.mp3")
        with patch.dict(os.environ, {"CLOUDINARY_URL": "cloudinary://test"}):
            with self.assertRaisesRegex(MediaStorageError, "formato incompleto"):
                upload_media(upload, "audio")

    def test_rejects_cloudinary_example_placeholders(self):
        with patch.dict(
            os.environ,
            {"CLOUDINARY_URL": "cloudinary://<your_api_key>:<your_api_secret>@<cloud_name>"},
        ):
            with self.assertRaisesRegex(MediaStorageError, "valores de ejemplo"):
                configure_cloudinary()


if __name__ == "__main__":
    unittest.main()
