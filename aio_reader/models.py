from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Float, ForeignKey, DateTime, Enum, UniqueConstraint
from sqlalchemy.orm import relationship
import enum
from .database import Base

class DownloadStatus(str, enum.Enum):
    PENDING = "PENDING"
    DOWNLOADING = "DOWNLOADING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"

class Manhwa(Base):
    __tablename__ = "manhwas"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False, index=True)
    source = Column(String, nullable=False)  # e.g., 'asuracomic', 'mangafire'
    source_url = Column(String, unique=True, nullable=False, index=True)
    cover_url = Column(String, nullable=True)
    local_cover_path = Column(String, nullable=True)
    
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    chapters = relationship("Chapter", back_populates="manhwa", cascade="all, delete-orphan")


class Chapter(Base):
    __tablename__ = "chapters"

    id = Column(Integer, primary_key=True, index=True)
    manhwa_id = Column(Integer, ForeignKey("manhwas.id", ondelete="CASCADE"), nullable=False)
    title = Column(String, nullable=False)
    source_url = Column(String, nullable=False, unique=True)
    
    chapter_num = Column(Float, nullable=False, index=True)
    status = Column(Enum(DownloadStatus), default=DownloadStatus.PENDING, index=True)
    local_path = Column(String, nullable=True)  # Directory where cached files reside
    
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    # Crucial for running the LRU cache eviction logic
    last_accessed_at = Column(DateTime, nullable=True)
    
    manhwa = relationship("Manhwa", back_populates="chapters")
    pages = relationship("Page", back_populates="chapter", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint('manhwa_id', 'chapter_num', name='_manhwa_chapter_uc'),
    )


class Page(Base):
    __tablename__ = "pages"

    id = Column(Integer, primary_key=True, index=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False)
    page_num = Column(Integer, nullable=False)  # 1, 2, 3...
    local_file_path = Column(String, nullable=False)  # Absolute filesystem path
    remote_url = Column(String, nullable=True)  # Source fallback url
    
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    chapter = relationship("Chapter", back_populates="pages")

    __table_args__ = (
        UniqueConstraint('chapter_id', 'page_num', name='_chapter_page_uc'),
    )