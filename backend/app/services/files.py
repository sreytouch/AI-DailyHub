"""Bounded uploads stored under generated names, never client-supplied paths."""
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile

from app.core.config import get_settings


async def read_upload(upload: UploadFile, extensions: set[str]):
    filename = (upload.filename or "upload").replace("\\", "/").split("/")[-1][:255]
    extension = Path(filename).suffix.lower()
    if extension not in extensions:
        raise HTTPException(422, "Unsupported file type. Choose " + ", ".join(sorted(extensions)))
    limit = get_settings().max_upload_mb * 1024 * 1024
    pieces, size = [], 0
    while piece := await upload.read(65536):
        size += len(piece)
        if size > limit:
            raise HTTPException(413, f"Upload exceeds the {get_settings().max_upload_mb} MB limit.")
        pieces.append(piece)
    if not size:
        raise HTTPException(422, "The uploaded file is empty.")
    return filename, b"".join(pieces)


def store_bytes(data: bytes, extension: str):
    root = Path(get_settings().storage_dir).resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination = root / f"{uuid4().hex}{extension}"
    with destination.open("xb") as output:
        output.write(data)
    destination.chmod(0o600)
    return str(destination)


def storage_path(value: str):
    root = Path(get_settings().storage_dir).resolve()
    path = Path(value).resolve()
    if path.parent != root:
        raise HTTPException(422, "Invalid stored file path.")
    return path
