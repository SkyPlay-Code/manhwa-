from sqlalchemy.orm import Session
from datetime import datetime, timezone
from .models import Manhwa, Chapter, Page, DownloadStatus

def get_manhwa_by_url(db: Session, source_url: str) -> Manhwa:
    return db.query(Manhwa).filter(Manhwa.source_url == source_url).first()

def get_or_create_manhwa(db: Session, title: str, source: str, source_url: str, cover_url: str = None) -> Manhwa:
    manhwa = get_manhwa_by_url(db, source_url)
    if not manhwa:
        manhwa = Manhwa(title=title, source=source, source_url=source_url, cover_url=cover_url)
        db.add(manhwa)
        db.commit()
        db.refresh(manhwa)
    return manhwa

def sync_chapters(db: Session, manhwa_id: int, chapters_data: list[dict]) -> list[Chapter]:
    """
    Synchronizes newly scraped chapters into our local cache.
    chapters_data: [{'title': 'Ch. 1', 'source_url': '...', 'chapter_num': 1.0}]
    """
    synced_chapters = []
    for item in chapters_data:
        chapter = db.query(Chapter).filter(
            Chapter.manhwa_id == manhwa_id,
            Chapter.chapter_num == item['chapter_num']
        ).first()

        if not chapter:
            chapter = Chapter(
                manhwa_id=manhwa_id,
                title=item['title'],
                source_url=item['source_url'],
                chapter_num=item['chapter_num'],
                status=DownloadStatus.PENDING
            )
            db.add(chapter)
        else:
            chapter.title = item['title']
            chapter.source_url = item['source_url']
            
        synced_chapters.append(chapter)
    
    db.commit()
    return synced_chapters

def update_chapter_status(db: Session, chapter_id: int, status: DownloadStatus, local_path: str = None) -> Chapter:
    chapter = db.query(Chapter).filter(Chapter.id == chapter_id).first()
    if chapter:
        chapter.status = status
        if local_path:
            chapter.local_path = local_path
        db.commit()
        db.refresh(chapter)
    return chapter

def record_chapter_pages(db: Session, chapter_id: int, pages_data: list[dict]):
    """
    Saves physical path mappings for images once downloaded.
    pages_data: [{'page_num': 1, 'local_file_path': '...', 'remote_url': '...'}]
    """
    # Delete older entries if rewriting
    db.query(Page).filter(Page.chapter_id == chapter_id).delete()
    
    for item in pages_data:
        page = Page(
            chapter_id=chapter_id,
            page_num=item['page_num'],
            local_file_path=item['local_file_path'],
            remote_url=item.get('remote_url')
        )
        db.add(page)
    db.commit()

def mark_chapter_accessed(db: Session, chapter_id: int):
    """Updates access time whenever a user opens a chapter to prevent early cache cleanup."""
    chapter = db.query(Chapter).filter(Chapter.id == chapter_id).first()
    if chapter:
        chapter.last_accessed_at = datetime.now(timezone.utc)
        db.commit()

def get_oldest_cached_chapters(db: Session, limit: int = 10) -> list[Chapter]:
    """Retrieves least-recently-read chapters which are candidate for deletion."""
    return db.query(Chapter).filter(
        Chapter.status == DownloadStatus.COMPLETED,
        Chapter.last_accessed_at.isnot(None)
    ).order_by(Chapter.last_accessed_at).limit(limit).all()