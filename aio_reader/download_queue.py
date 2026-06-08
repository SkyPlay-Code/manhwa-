# aio_reader/download_queue.py

import asyncio
import traceback
from pathlib import Path
from .database import SessionLocal
from . import crud
from .models import DownloadStatus
from .cache_manager import get_chapter_cache_path, manage_cache_space

class DownloadQueue:
    def __init__(self):
        self.queue = asyncio.PriorityQueue()
        self.active_tasks = set()  # Currently processing chapter IDs
        self.worker_task = None
        self._counter = 0  # Serves as order index tie-breaker for equal priorities

    def start(self):
        """Starts the background event loop consumer task."""
        if not self.worker_task:
            self.worker_task = asyncio.create_task(self._worker_loop())
            print("[QUEUE] Background Priority Download Worker has started.")

    async def add_task(self, chapter_id: int, manhwa_url: str, chapter_source_id: str, priority: int = 2):
        """
        Adds a download task to the prioritized scheduler.
        
        Priority values:
            1 = High Priority (User is trying to read this chapter right now)
            2 = Low Priority (Background prefetch task for upcoming chapters)
        """
        if chapter_id in self.active_tasks:
            return  # Already processing this task
            
        self._counter += 1
        # PriorityQueue elements: (priority, counter_id, chapter_id, manhwa_url, chapter_source_id)
        await self.queue.put((priority, self._counter, chapter_id, manhwa_url, chapter_source_id))
        print(f"[QUEUE] Task added: Chapter ID {chapter_id} with Priority Level {priority}")

    async def _worker_loop(self):
        while True:
            item = await self.queue.get()
            priority, _, chapter_id, manhwa_url, chapter_source_id = item
            self.active_tasks.add(chapter_id)
            
            try:
                await self._process_download(chapter_id, manhwa_url, chapter_source_id)
            except Exception as e:
                print(f"[QUEUE] Critical execution failure on chapter {chapter_id}: {e}")
                traceback.print_exc()
            finally:
                self.active_tasks.remove(chapter_id)
                self.queue.task_done()

    async def _process_download(self, chapter_id: int, manhwa_url: str, chapter_source_id: str):
        print(f"[QUEUE] Processing Chapter ID {chapter_id}...")
        db = SessionLocal()
        
        try:
            # Mark status as downloading
            crud.update_chapter_status(db, chapter_id, DownloadStatus.DOWNLOADING)
            
            # Step 1: Query scraper engine for specific image URLs
            from .downloader_bridge import fetch_chapter_image_urls, download_protected_image
            image_urls = await fetch_chapter_image_urls(manhwa_url, chapter_source_id)
            
            if not image_urls:
                raise Exception("Upstream source returned no image pages.")
                
            # Step 2: Grab chapter configuration from db
            chapter = db.query(crud.Chapter).filter(crud.Chapter.id == chapter_id).first()
            if not chapter:
                raise Exception(f"Database row missing for chapter ID {chapter_id}")
                
            # Setup path
            local_dir = get_chapter_cache_path(chapter.manhwa_id, chapter.chapter_num)
            local_dir.mkdir(parents=True, exist_ok=True)
            
            pages_data = []
            
            # Step 3: Fetch pages sequentially to respect target servers
            for idx, img_url in enumerate(image_urls, start=1):
                clean_url = img_url.split("?")[0]
                extension = Path(clean_url).suffix or ".jpg"
                if len(extension) > 5:
                    extension = ".jpg"
                local_file = local_dir / f"page_{idx:03d}{extension}"
                
                # Fetch target binary via scraper proxy
                await download_protected_image(img_url, local_file)
                
                pages_data.append({
                    "page_num": idx,
                    "local_file_path": str(local_file.resolve()),
                    "remote_url": img_url
                })
                
                # Small wait between pages to mitigate rate-limiting risks
                await asyncio.sleep(0.3)
                
            # Step 4: Write page paths to DB and mark chapter COMPLETED
            crud.record_chapter_pages(db, chapter_id, pages_data)
            crud.update_chapter_status(
                db, 
                chapter_id, 
                DownloadStatus.COMPLETED, 
                local_path=str(local_dir.resolve())
            )
            print(f"[QUEUE] Chapter ID {chapter_id} saved locally: {local_dir}")
            
            # Step 5: Check and manage server disk limits
            manage_cache_space(db)
            
        except Exception as err:
            print(f"[QUEUE] Download execution aborted for Chapter {chapter_id}: {err}")
            crud.update_chapter_status(db, chapter_id, DownloadStatus.FAILED)
        finally:
            db.close()

# Singleton instance for imports
download_queue = DownloadQueue()