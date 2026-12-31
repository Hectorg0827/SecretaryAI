"""File ingestion task — scans watched folders for all companies every 30 minutes."""
import asyncio
import hashlib
import json
import logging

from celery_app import app
from tasks.base import get_supabase, get_active_companies, task_lock, locked_task

log = logging.getLogger(__name__)


def _content_hash(result: dict) -> str:
    """Stable SHA-256 of the file name and ALL parsed content.

    Hashing only the first row made next week's report (same layout, same
    first SKU, same row count) look like a duplicate and silently dropped it.
    """
    basis = json.dumps(
        [result.get("filename"), result.get("row_count"), result.get("rows") or [],
         result.get("records") or [], result.get("raw_text") or ""],
        sort_keys=True, default=str,
    )
    return hashlib.sha256(basis.encode()).hexdigest()


async def _store_ingested_file(db, company_id: str, result: dict) -> None:
    """
    Persist ingested file record to Supabase.
    Skips insertion if a record with the same file_hash already exists
    (deduplication — prevents the same file being stored twice on re-runs).
    """
    try:
        file_hash = _content_hash(result)

        # Check for existing record with same hash
        existing = (
            db.table("ingested_files")
            .select("id")
            .eq("company_id", company_id)
            .eq("file_hash", file_hash)
            .limit(1)
            .execute()
        )
        if existing.data:
            log.debug("Skipping duplicate file: %s (hash=%s)", result["filename"], file_hash[:8])
            return

        db.table("ingested_files").insert(
            {
                "company_id":  company_id,
                "filename":    result["filename"],
                "report_type": result["report_type"],
                "row_count":   result["row_count"],
                # Structured supply-report records (exact quantities, as_of,
                # source_system) when available; otherwise the raw rows.
                "data":        (result.get("records") or result.get("rows") or [])[:5000],
                "file_hash":   file_hash,
            }
        ).execute()
    except Exception as exc:
        log.warning("Could not persist ingested file record: %s", type(exc).__name__)


@app.task(name="tasks.file_ingestion.ingest_watched_files_all", bind=True, max_retries=1)
@locked_task("file_ingestion", ttl_seconds=1800)
def ingest_watched_files_all(self):
    db = get_supabase()
    companies = get_active_companies(db)
    log.info("File ingestion: %d companies", len(companies))

    results = []
    for company in companies:
        company_id = company["id"]
        watched_folders = company.get("watched_folders") or []
        if not watched_folders:
            continue
        try:
            from app.file_ingestion.watcher import FileWatcher

            async def on_file(cid: str, result: dict) -> None:
                await _store_ingested_file(db, cid, result)

            watcher = FileWatcher(
                watch_dirs=watched_folders,
                company_id=company_id,
                db=db,
                on_file=on_file,
            )
            asyncio.run(watcher.run_once())
            results.append({"company_id": company_id, "ok": True})
        except Exception as exc:
            log.error("File ingestion failed for %s: %s", company_id, type(exc).__name__)
            results.append({"company_id": company_id, "ok": False, "error": type(exc).__name__})

    return results
