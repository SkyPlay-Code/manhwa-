# server.py

import os
import re
import sys
from pathlib import Path
from typing import List
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session

# Add aio_reader folder path for direct package mapping
sys.path.append(os.path.join(os.path.dirname(__file__), "aio_reader"))

from aio_reader.database import get_db, engine, Base
from aio_reader import crud, models
from aio_reader.download_queue import download_queue
from aio_reader.downloader_bridge import (
    search_manhwa_cli,
    fetch_series_info,
    fetch_chapters_list
)

# Use lifespan context manager for setup/teardown tasks
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup actions: Launch the async priority queue runner
    download_queue.start()
    yield
    # Shutdown actions (if any) go here

app = FastAPI(
    title="Continuous Manhwa Reader Engine",
    description="A Just-In-Time prefetching server built on AIO-Webtoon-Downloader",
    lifespan=lifespan
)

# Configure CORS so your frontend browser application can communicate with the server
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Restrict to specific ports (e.g., ["http://localhost:3000"]) in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- API Models ---
class SyncRequest(BaseModel):
    title: str
    source: str
    source_url: str


# --- Routes ---

@app.get("/api/search")
async def search_manhwa(q: str = Query(..., min_length=1)):
    """Triggers standard CLI search engine asynchronously."""
    try:
        results = await search_manhwa_cli(q)
        return results
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"CLI Search failed: {str(e)}")


@app.post("/api/manhwa/sync")
async def sync_manhwa(req: SyncRequest, db: Session = Depends(get_db)):
    """Fetches series indices, inserts track record, and syncs chapter schema."""
    try:
        # Step 1: Grab general series details
        info = await fetch_series_info(req.source_url)
        cover_url = info.get("cover_url")
    except Exception:
        # Fallback if cover image extraction fails
        cover_url = None

    # Retrieve or write metadata header
    manhwa = crud.get_or_create_manhwa(
        db, 
        title=req.title, 
        source=req.source, 
        source_url=req.source_url, 
        cover_url=cover_url
    )

    try:
        # Step 2: Grab chapter indices
        raw_chapters = await fetch_chapters_list(req.source_url)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Failed to access chapter maps: {e}")

    chapters_data = []
    for rc in raw_chapters:
        # Fallback parser to determine clean floats if chapter_num key is absent
        chapter_num = rc.get("chapter_num")
        if chapter_num is None:
            match = re.search(r'(\d+(?:\.\d+)?)', rc.get("title", ""))
            chapter_num = float(match.group(1)) if match else 0.0

        chapters_data.append({
            "title": rc.get("title", "Unknown Chapter"),
            "source_url": rc.get("url") or rc.get("source_url"),
            "chapter_num": float(chapter_num)
        })

    # Ensure ordering indexes run chronologically
    chapters_data.sort(key=lambda x: x["chapter_num"])
    
    # Sync details into local DB
    crud.sync_chapters(db, manhwa.id, chapters_data)

    return {
        "status": "synced",
        "manhwa_id": manhwa.id,
        "title": manhwa.title,
        "chapter_count": len(chapters_data)
    }


@app.get("/api/manhwa/{manhwa_id}")
def get_manhwa_details(manhwa_id: int, db: Session = Depends(get_db)):
    """Retrieves tracked details and registered catalog sequence of a series."""
    manhwa = db.query(models.Manhwa).filter(models.Manhwa.id == manhwa_id).first()
    if not manhwa:
        raise HTTPException(status_code=404, detail="Tracked series not found")

    # Order chapters chronologically
    chapters = db.query(models.Chapter).filter(
        models.Chapter.manhwa_id == manhwa_id
    ).order_by(models.Chapter.chapter_num).all()

    return {
        "id": manhwa.id,
        "title": manhwa.title,
        "source": manhwa.source,
        "source_url": manhwa.source_url,
        "cover_url": manhwa.cover_url,
        "chapters": [
            {
                "id": c.id,
                "title": c.title,
                "chapter_num": c.chapter_num,
                "status": c.status
            }
            for c in chapters
        ]
    }


@app.get("/api/chapter/{chapter_id}")
async def get_chapter_pages(chapter_id: int, db: Session = Depends(get_db)):
    """
    Core Prefetch Router.
    Serves mapped images immediately, tracks access, queues missing files (High Priority),
    and pre-buffers subsequent chapters (Low Priority) ahead of the reading index.
    """
    chapter = db.query(models.Chapter).filter(models.Chapter.id == chapter_id).first()
    if not chapter:
        raise HTTPException(status_code=404, detail="Chapter not found")

    # Step 1: Log access to shield chapter from LRU Cache deletion
    crud.mark_chapter_accessed(db, chapter.id)
    manhwa = chapter.manhwa

    # Step 2: Trigger JIT Download if file doesn't exist locally
    if chapter.status != models.DownloadStatus.COMPLETED:
        await download_queue.add_task(
            chapter_id=chapter.id,
            manhwa_url=manhwa.source_url,
            chapter_source_id=chapter.source_url,
            priority=1  # High Priority
        )

    # Step 3: Trigger Background prefetch for next 2 chronological chapters
    next_chapters = db.query(models.Chapter).filter(
        models.Chapter.manhwa_id == manhwa.id,
        models.Chapter.chapter_num > chapter.chapter_num,
        models.Chapter.status != models.DownloadStatus.COMPLETED
    ).order_by(models.Chapter.chapter_num).limit(2).all()

    for nc in next_chapters:
        await download_queue.add_task(
            chapter_id=nc.id,
            manhwa_url=manhwa.source_url,
            chapter_source_id=nc.source_url,
            priority=2  # Low Priority background buffer task
        )

    # Step 4: Map local paths to secure URLs if downloading completes
    pages = []
    if chapter.status == models.DownloadStatus.COMPLETED:
        pages = [
            {
                "id": p.id,
                "page_num": p.page_num,
                "image_url": f"/api/page/{p.id}/image"
            }
            for p in chapter.pages
        ]

    return {
        "id": chapter.id,
        "title": chapter.title,
        "chapter_num": chapter.chapter_num,
        "status": chapter.status,
        "pages": pages
    }


@app.get("/api/page/{page_id}/image")
def get_local_image_file(page_id: int, db: Session = Depends(get_db)):
    """Streams local file system binary responses securely to bypass outer CORS boundaries."""
    page = db.query(models.Page).filter(models.Page.id == page_id).first()
    if not page:
        raise HTTPException(status_code=404, detail="Page mapping missing in index")

    img_path = Path(page.local_file_path)
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Cached resource missing on disk storage")

    return FileResponse(img_path)