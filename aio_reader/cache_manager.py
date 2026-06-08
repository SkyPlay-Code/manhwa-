import os
import shutil
from pathlib import Path
from sqlalchemy.orm import Session
from . import crud
from .models import Chapter, DownloadStatus, Page

# Cache threshold variables
CACHE_DIR = Path(os.getenv("CACHE_DIR", "./cache"))
MAX_DISK_USAGE_PERCENT = float(os.getenv("MAX_DISK_USAGE_PERCENT", "85.0"))
SAFE_DISK_USAGE_PERCENT = float(os.getenv("SAFE_DISK_USAGE_PERCENT", "70.0"))

CACHE_DIR.mkdir(parents=True, exist_ok=True)

def get_disk_usage_percent(path: Path) -> float:
    """Calculates storage volume usage statistics."""
    try:
        total, used, free = shutil.disk_usage(path)
        return (used / total) * 100.0
    except Exception:
        return 0.0

def evict_chapter(db: Session, chapter: Chapter) -> bool:
    """Deletes cached local directory files and resets its availability state."""
    if not chapter.local_path:
        return False
        
    path_to_delete = Path(chapter.local_path)
    try:
        if path_to_delete.exists() and path_to_delete.is_dir():
            shutil.rmtree(path_to_delete)
            print(f"[CACHE] Cleared local storage for chapter ID: {chapter.id}")
        
        chapter.status = DownloadStatus.PENDING
        chapter.local_path = None
        db.query(Page).filter(Page.chapter_id == chapter.id).delete()
        db.commit()
        return True
    except Exception as e:
        print(f"[CACHE] Error clearing folder {path_to_delete}: {e}")
        return False

def manage_cache_space(db: Session):
    """Identifies and cleans old chapters if storage usage limits are exceeded."""
    current_usage = get_disk_usage_percent(CACHE_DIR)
    print(f"[CACHE] Checking storage system: {current_usage:.2f}% (Cap: {MAX_DISK_USAGE_PERCENT}%)")
    
    if current_usage < MAX_DISK_USAGE_PERCENT:
        return

    print(f"[CACHE] Target threshold exceeded. Initiating cache pruning...")
    
    while current_usage > SAFE_DISK_USAGE_PERCENT:
        oldest_chapters = crud.get_oldest_cached_chapters(db, limit=5)
        
        if not oldest_chapters:
            print("[CACHE] Warning: Disk usage high, but no candidates are left to evict.")
            break
            
        for chapter in oldest_chapters:
            evict_chapter(db, chapter)
            
        current_usage = get_disk_usage_percent(CACHE_DIR)
        print(f"[CACHE] Eviction completed. New usage target is: {current_usage:.2f}%")

def get_chapter_cache_path(manhwa_id: int, chapter_num: float) -> Path:
    """Generates unique file path for saving chapter pages."""
    return CACHE_DIR / f"manhwa_{manhwa_id}" / f"ch_{chapter_num}"