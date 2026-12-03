"""Extract bounded text with physical source locations; scanned PDFs need OCR externally."""
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from docx import Document as WordDocument
from pypdf import PdfReader
from sqlalchemy import delete, update

from app.models.ai import Document, DocumentChunk
from app.services.analysis import safe_zip
from app.services.files import storage_path
from app.services.provider import embedding_identity, embeddings

MAX_TEXT = 200_000
MAX_CHUNKS = 120


def extract(data: bytes, filename: str):
    extension = Path(filename).suffix.lower()
    sections = []
    if extension == ".pdf":
        if not data.lstrip().startswith(b"%PDF-"):
            raise ValueError("The file is not a valid PDF.")
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("Encrypted PDFs are not supported.")
        if len(reader.pages) > 100:
            raise ValueError("PDFs are limited to 100 pages.")
        for number, page in enumerate(reader.pages, 1):
            sections.append((f"Page {number}", page.extract_text() or ""))
    elif extension == ".docx":
        if "word/document.xml" not in safe_zip(data):
            raise ValueError("The file is not a valid DOCX document.")
        document = WordDocument(BytesIO(data))
        for number, paragraph in enumerate(document.paragraphs, 1):
            sections.append((f"Paragraph {number}", paragraph.text))
        for table_number, table in enumerate(document.tables, 1):
            for number, row in enumerate(table.rows, 1):
                sections.append((f"Table {table_number}, row {number}", " | ".join(cell.text for cell in row.cells)))
    elif extension in {".txt", ".md"}:
        if b"\x00" in data:
            raise ValueError("Text documents must be UTF-8 text, not binary files.")
        text = data.decode("utf-8-sig")
        line = 1
        for paragraph in re.split(r"\n\s*\n", text):
            sections.append((f"Approx. line {line}", paragraph))
            line += paragraph.count("\n") + 2
    else:
        raise ValueError("Unsupported document type.")
    normalized = [(location, re.sub(r"[ \t]+", " ", text).strip()) for location, text in sections if text.strip()]
    if not normalized:
        raise ValueError("No readable text found. Scanned PDFs require OCR before upload.")
    if sum(len(text) for _, text in normalized) > MAX_TEXT:
        raise ValueError("Extracted text exceeds 200,000 characters. Split this document.")
    chunks = []
    for location, text in normalized:
        for start in range(0, len(text), 1600):
            chunks.append({"location": location, "content": text[start:start + 1800]})
    if len(chunks) > MAX_CHUNKS:
        raise ValueError("Document has too many passages. Split it into smaller files.")
    return chunks


async def ingest_document(session, identifier):
    record = await session.get(Document, identifier)
    if record is None or record.processing_status not in {"pending", "failed"}:
        return
    claim = await session.execute(update(Document).where(Document.id == identifier, Document.processing_status.in_(["pending", "failed"]))
                                  .values(processing_status="processing", error=None, processing_started_at=datetime.now(timezone.utc)))
    await session.commit()
    if claim.rowcount != 1:
        return
    await session.refresh(record)
    try:
        import asyncio
        chunks = await asyncio.to_thread(extract, storage_path(record.storage_path).read_bytes(), record.filename)
        vectors = await embeddings(session, record.user_id, [chunk["content"] for chunk in chunks])
        # Reload after network activity: a deleted document cannot be resurrected.
        await session.refresh(record)
        await session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == identifier))
        for index, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True)):
            session.add(DocumentChunk(document_id=identifier, user_id=record.user_id, chunk_index=index,
                                      content=chunk["content"], location=chunk["location"], embedding=vector))
        record.processing_status, record.chunk_count = "ready", len(chunks)
        record.embedding_model = embedding_identity()
        await session.commit()
    except Exception as exc:
        await session.rollback()
        record = await session.get(Document, identifier)
        if record:
            record.processing_status = "failed"
            record.error = str(exc)[:220] if isinstance(exc, (ValueError, UnicodeError)) else "Document processing failed. Check AI allowance/provider configuration and retry, or upload a smaller valid file."
            await session.commit()
