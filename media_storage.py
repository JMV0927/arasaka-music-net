import os
from pathlib import Path
from uuid import uuid4
from urllib.parse import unquote, urlparse

import cloudinary
import cloudinary.uploader
from cloudinary.exceptions import Error as CloudinaryError


MAX_COVER_SIZE = 5 * 1024 * 1024
MAX_AUDIO_SIZE = 20 * 1024 * 1024

MEDIA_OPTIONS = {
    "cover": {
        "extensions": {".jpg", ".jpeg", ".png", ".webp"},
        "max_size": MAX_COVER_SIZE,
        "resource_type": "image",
        "folder": "arasaka-music/covers",
    },
    "audio": {
        "extensions": {".mp3", ".m4a", ".ogg", ".wav"},
        "max_size": MAX_AUDIO_SIZE,
        "resource_type": "video",
        "folder": "arasaka-music/audio",
    },
}


class MediaStorageError(Exception):
    pass


def configure_cloudinary():
    cloudinary_url = os.environ.get("CLOUDINARY_URL", "").strip()
    if not cloudinary_url:
        raise MediaStorageError(
            "Falta configurar CLOUDINARY_URL en el entorno de la aplicación."
        )

    parsed = urlparse(cloudinary_url)
    api_key = unquote(parsed.username or "")
    api_secret = unquote(parsed.password or "")
    cloud_name = unquote(parsed.hostname or "")
    placeholders = ("<", ">", "api_key", "api_secret", "cloud_name", "your_")

    if parsed.scheme != "cloudinary" or not api_key or not api_secret or not cloud_name:
        raise MediaStorageError(
            "CLOUDINARY_URL tiene un formato incompleto. Copia la API Environment Variable completa."
        )
    if any(marker in value.lower() for value in (api_key, api_secret, cloud_name) for marker in placeholders):
        raise MediaStorageError(
            "CLOUDINARY_URL todavía contiene valores de ejemplo. Usa las credenciales reales de Cloudinary."
        )

    cloudinary.config(
        cloud_name=cloud_name,
        api_key=api_key,
        api_secret=api_secret,
        secure=True,
    )


def validate_media_file(file_storage, media_type):
    if media_type not in MEDIA_OPTIONS:
        raise ValueError(f"Unsupported media type: {media_type}")

    options = MEDIA_OPTIONS[media_type]
    extension = Path(file_storage.filename or "").suffix.lower()
    if extension not in options["extensions"]:
        allowed = ", ".join(sorted(options["extensions"]))
        raise MediaStorageError(f"Formato no válido. Usa uno de estos formatos: {allowed}.")

    try:
        file_storage.stream.seek(0, os.SEEK_END)
        size = file_storage.stream.tell()
        file_storage.stream.seek(0)
    except (AttributeError, OSError, ValueError) as exc:
        raise MediaStorageError("No se pudo leer el archivo seleccionado.") from exc

    if size == 0:
        raise MediaStorageError("El archivo seleccionado está vacío.")
    if size > options["max_size"]:
        limit_mb = options["max_size"] // (1024 * 1024)
        raise MediaStorageError(f"El archivo supera el límite de {limit_mb} MB.")


def upload_media(file_storage, media_type):
    validate_media_file(file_storage, media_type)
    configure_cloudinary()

    options = MEDIA_OPTIONS[media_type]
    extension = Path(file_storage.filename).suffix.lower()
    upload_id = uuid4().hex
    try:
        result = cloudinary.uploader.upload(
            file_storage.stream,
            resource_type=options["resource_type"],
            folder=options["folder"],
            public_id=upload_id,
            filename=f"{upload_id}{extension}",
            overwrite=False,
            unique_filename=False,
            use_filename=False,
        )
    except ValueError as exc:
        raise MediaStorageError(
            "La configuración de Cloudinary está incompleta. Revisa CLOUDINARY_URL."
        ) from exc
    except CloudinaryError as exc:
        raise MediaStorageError("Cloudinary no pudo guardar el archivo. Inténtalo de nuevo.") from exc

    secure_url = result.get("secure_url")
    public_id = result.get("public_id")
    if not secure_url or not public_id:
        raise MediaStorageError("Cloudinary no devolvió los datos necesarios del archivo.")

    return {"url": secure_url, "public_id": public_id}


def delete_media(public_id, media_type):
    if not public_id:
        return
    if media_type not in MEDIA_OPTIONS:
        raise ValueError(f"Unsupported media type: {media_type}")
    if not os.environ.get("CLOUDINARY_URL"):
        raise MediaStorageError(
            "No se puede borrar el archivo de Cloudinary porque falta CLOUDINARY_URL."
        )

    cloudinary.config(secure=True)
    try:
        result = cloudinary.uploader.destroy(
            public_id,
            resource_type=MEDIA_OPTIONS[media_type]["resource_type"],
            invalidate=True,
        )
    except CloudinaryError as exc:
        raise MediaStorageError("Cloudinary no pudo borrar el archivo.") from exc

    if result.get("result") not in {"ok", "not found"}:
        raise MediaStorageError("Cloudinary no confirmó que el archivo se haya borrado.")
