from sqlalchemy import (
    Column, Integer, String, Text, ForeignKey, DateTime, Boolean, Float, 
    Index, JSON, LargeBinary, Table, UniqueConstraint, Enum, func
)
from sqlalchemy.orm import relationship, backref
import datetime
import enum
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, root_validator
import uuid
import json

from app.core.db import Base

# Association tables
project_tag_association = Table(
    'project_tag_association', Base.metadata,
    Column('project_id', Integer, ForeignKey('projects.id', ondelete='CASCADE')),
    Column('tag_id', Integer, ForeignKey('tags.id', ondelete='CASCADE')),
    UniqueConstraint('project_id', 'tag_id', name='uq_project_tag')
)

file_tag_association = Table(
    'file_tag_association', Base.metadata,
    Column('file_id', Integer, ForeignKey('files.id', ondelete='CASCADE')),
    Column('tag_id', Integer, ForeignKey('tags.id', ondelete='CASCADE')),
    UniqueConstraint('file_id', 'tag_id', name='uq_file_tag')
)

# Enums
class IndexingStatus(enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"

class EventType(enum.Enum):
    CREATED = "created"
    MODIFIED = "modified"
    DELETED = "deleted"
    MOVED = "moved"

class FileType(enum.Enum):
    TEXT = "text"
    BINARY = "binary"
    DIRECTORY = "directory"
    SYMLINK = "symlink"
    UNKNOWN = "unknown"

class SymbolType(enum.Enum):
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    VARIABLE = "variable"
    CONSTANT = "constant"
    IMPORT = "import"
    MODULE = "module"
    PACKAGE = "package"
    OTHER = "other"

# Core models
class Project(Base):
    __tablename__ = "projects"
    
    id = Column(Integer, primary_key=True, index=True)
    uuid = Column(String, unique=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, unique=True, index=True)
    path = Column(String, unique=True)
    description = Column(Text, nullable=True)
    repository_url = Column(String, nullable=True)
    programming_languages = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    last_indexed = Column(DateTime, default=datetime.datetime.utcnow)
    last_modified = Column(DateTime, default=datetime.datetime.utcnow)
    
    # Statistics
    file_count = Column(Integer, default=0)
    line_count = Column(Integer, default=0)
    size_bytes = Column(Integer, default=0)
    
    # Relationships
    files = relationship("File", back_populates="project", cascade="all, delete-orphan")
    dependencies = relationship("Dependency", back_populates="project", cascade="all, delete-orphan")
    tags = relationship("Tag", secondary=project_tag_association, backref="projects")
    
    # Indexes
    __table_args__ = (
        Index('idx_project_name', name),
        Index('idx_project_path', path),
        Index('idx_project_last_indexed', last_indexed),
    )
    
    def __repr__(self):
        return f"<Project {self.name}>"
    
    def to_dict(self):
        return {
            "id": self.id,
            "uuid": self.uuid,
            "name": self.name,
            "path": self.path,
            "description": self.description,
            "repository_url": self.repository_url,
            "programming_languages": self.programming_languages,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_indexed": self.last_indexed.isoformat() if self.last_indexed else None,
            "last_modified": self.last_modified.isoformat() if self.last_modified else None,
            "file_count": self.file_count,
            "line_count": self.line_count,
            "size_bytes": self.size_bytes,
            "tags": [tag.name for tag in self.tags]
        }

class Tag(Base):
    __tablename__ = "tags"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)
    description = Column(Text, nullable=True)
    color = Column(String, nullable=True)
    
    def __repr__(self):
        return f"<Tag {self.name}>"

class File(Base):
    __tablename__ = "files"
    
    id = Column(Integer, primary_key=True, index=True)
    uuid = Column(String, unique=True, default=lambda: str(uuid.uuid4()))
    path = Column(String, unique=True, index=True)
    relative_path = Column(String, index=True)
    filename = Column(String, index=True)
    extension = Column(String, index=True)
    size_bytes = Column(Integer)
    line_count = Column(Integer, nullable=True)
    char_count = Column(Integer, nullable=True)
    language = Column(String, nullable=True, index=True)
    type = Column(Enum(FileType), default=FileType.TEXT)
    mime_type = Column(String, nullable=True)
    hash = Column(String, nullable=True)  # SHA-256 hash of content
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    last_modified = Column(DateTime)
    last_indexed = Column(DateTime, default=datetime.datetime.utcnow)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"))
    
    # Relationships
    project = relationship("Project", back_populates="files")
    content = relationship("FileContent", back_populates="file", uselist=False, cascade="all, delete-orphan")
    symbols = relationship("CodeSymbol", back_populates="file", cascade="all, delete-orphan")
    analyses = relationship("Analysis", back_populates="file", cascade="all, delete-orphan")
    dependencies = relationship("Dependency", foreign_keys="Dependency.file_id", back_populates="file", cascade="all, delete-orphan")
    dependent_files = relationship("Dependency", foreign_keys="Dependency.depends_on_file_id", backref="dependent_file")
    tags = relationship("Tag", secondary=file_tag_association, backref="files")
    watcher_events = relationship("FileWatcherEvent", back_populates="file", cascade="all, delete-orphan")
    
    # Indexes
    __table_args__ = (
        Index('idx_file_path', path),
        Index('idx_file_relative_path', relative_path),
        Index('idx_file_filename', filename),
        Index('idx_file_extension', extension),
        Index('idx_file_language', language),
        Index('idx_file_project_id', project_id),
        Index('idx_file_last_modified', last_modified),
    )
    
    def __repr__(self):
        return f"<File {self.path}>"
    
    def to_dict(self):
        return {
            "id": self.id,
            "uuid": self.uuid,
            "path": self.path,
            "relative_path": self.relative_path,
            "filename": self.filename,
            "extension": self.extension,
            "size_bytes": self.size_bytes,
            "line_count": self.line_count,
            "char_count": self.char_count,
            "language": self.language,
            "type": self.type.value if self.type else None,
            "mime_type": self.mime_type,
            "hash": self.hash,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_modified": self.last_modified.isoformat() if self.last_modified else None,
            "last_indexed": self.last_indexed.isoformat() if self.last_indexed else None,
            "project_id": self.project_id,
            "project_name": self.project.name if self.project else None,
            "tags": [tag.name for tag in self.tags]
        }

class FileContent(Base):
    __tablename__ = "file_contents"
    
    id = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"), unique=True)
    content = Column(Text)
    content_preview = Column(String(1000), nullable=True)  # First 1000 chars for quick preview
    binary_content = Column(LargeBinary, nullable=True)    # For binary files
    vector_embedding = Column(LargeBinary, nullable=True)  # Binary array for vector embeddings
    
    # Relationships
    file = relationship("File", back_populates="content")
    
    def __repr__(self):
        return f"<FileContent for file_id={self.file_id}>"
    
    def get_content(self):
        if self.file.type == FileType.BINARY:
            return self.binary_content
        return self.content
    
    def get_vector(self):
        if self.vector_embedding:
            import numpy as np
            return np.frombuffer(self.vector_embedding, dtype=np.float32)
        return None

class CodeSymbol(Base):
    __tablename__ = "code_symbols"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True)
    qualified_name = Column(String, index=True)
    type = Column(Enum(SymbolType), index=True)
    file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"))
    line_start = Column(Integer)
    line_end = Column(Integer)
    col_start = Column(Integer, nullable=True)
    col_end = Column(Integer, nullable=True)
    signature = Column(String, nullable=True)
    documentation = Column(Text, nullable=True)
    metadata = Column(JSON, nullable=True)
    
    # Relationships
    file = relationship("File", back_populates="symbols")
    
    # Indexes
    __table_args__ = (
        Index('idx_symbol_name', name),
        Index('idx_symbol_qualified_name', qualified_name),
        Index('idx_symbol_type', type),
        Index('idx_symbol_file_id', file_id),
    )
    
    def __repr__(self):
        return f"<CodeSymbol {self.qualified_name}>"
    
    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "qualified_name": self.qualified_name,
            "type": self.type.value if self.type else None,
            "file_id": self.file_id,
            "file_path": self.file.path if self.file else None,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "col_start": self.col_start,
            "col_end": self.col_end,
            "signature": self.signature,
            "documentation": self.documentation,
            "metadata": self.metadata
        }

class Dependency(Base):
    __tablename__ = "dependencies"
    
    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"))
    file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"))
    depends_on_file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"), nullable=True)
    depends_on_symbol_id = Column(Integer, ForeignKey("code_symbols.id", ondelete="CASCADE"), nullable=True)
    external_package = Column(String, nullable=True, index=True)
    external_version = Column(String, nullable=True)
    import_path = Column(String, nullable=True)
    is_direct = Column(Boolean, default=True)  # Direct import or transitive
    metadata = Column(JSON, nullable=True)
    
    # Relationships
    project = relationship("Project", back_populates="dependencies")
    file = relationship("File", foreign_keys=[file_id], back_populates="dependencies")
    depends_on_file = relationship("File", foreign_keys=[depends_on_file_id])
    depends_on_symbol = relationship("CodeSymbol", backref="used_by")
    
    # Indexes
    __table_args__ = (
        Index('idx_dependency_file_id', file_id),
        Index('idx_dependency_project_id', project_id),
        Index('idx_dependency_depends_on_file', depends_on_file_id),
        Index('idx_dependency_external_package', external_package),
    )
    
    def __repr__(self):
        return f"<Dependency {self.id}>"

class Analysis(Base):
    __tablename__ = "analyses"
    
    id = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"))
    analyzer_name = Column(String, index=True)
    analysis_date = Column(DateTime, default=datetime.datetime.utcnow)
    complexity_score = Column(Float, nullable=True)
    lines_of_code = Column(Integer, nullable=True)
    comment_lines = Column(Integer, nullable=True)
    blank_lines = Column(Integer, nullable=True)
    todo_count = Column(Integer, nullable=True)
    bug_risk_score = Column(Float, nullable=True)
    security_issues = Column(Integer, nullable=True)
    analysis_data = Column(JSON, nullable=True)
    
    # Relationships
    file = relationship("File", back_populates="analyses")
    
    # Indexes
    __table_args__ = (
        Index('idx_analysis_file_id', file_id),
        Index('idx_analysis_analyzer_name', analyzer_name),
        Index('idx_analysis_complexity', complexity_score),
    )
    
    def __repr__(self):
        return f"<Analysis {self.analyzer_name} for file_id={self.file_id}>"

class SearchQuery(Base):
    __tablename__ = "search_queries"
    
    id = Column(Integer, primary_key=True, index=True)
    query_text = Column(String, index=True)
    vector_embedding = Column(LargeBinary, nullable=True)
    search_type = Column(String, index=True)  # text, semantic, regex, etc.
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)
    user_id = Column(String, nullable=True)
    result_count = Column(Integer)
    execution_time_ms = Column(Float)
    
    # Indexes
    __table_args__ = (
        Index('idx_search_query_text', query_text),
        Index('idx_search_timestamp', timestamp),
    )
    
    def __repr__(self):
        return f"<SearchQuery {self.query_text}>"

class IndexingTask(Base):
    __tablename__ = "indexing_tasks"
    
    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(String, unique=True)  # Celery task ID
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True)
    status = Column(Enum(IndexingStatus), default=IndexingStatus.PENDING)
    start_time = Column(DateTime, default=datetime.datetime.utcnow)
    end_time = Column(DateTime, nullable=True)
    files_processed = Column(Integer, default=0)
    files_skipped = Column(Integer, default=0)
    error_message = Column(Text, nullable=True)
    
    # Relationships
    project = relationship("Project", backref="indexing_tasks")
    
    # Indexes
    __table_args__ = (
        Index('idx_indexing_task_id', task_id),
        Index('idx_indexing_status', status),
        Index('idx_indexing_project_id', project_id),
    )
    
    def __repr__(self):
        return f"<IndexingTask {self.task_id} ({self.status.value})>"

class FileWatcherEvent(Base):
    __tablename__ = "file_watcher_events"
    
    id = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"), nullable=True)
    event_type = Column(Enum(EventType), index=True)
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)
    file_path = Column(String, index=True)
    src_path = Column(String, nullable=True)  # For move events
    processed = Column(Boolean, default=False)
    
    # Relationships
    file = relationship("File", back_populates="watcher_events")
    
    # Indexes
    __table_args__ = (
        Index('idx_watcher_file_id', file_id),
        Index('idx_watcher_event_type', event_type),
        Index('idx_watcher_timestamp', timestamp),
        Index('idx_watcher_processed', processed),
    )
    
    def __repr__(self):
        return f"<FileWatcherEvent {self.event_type.value} for {self.file_path}>"

# Pydantic models for API
class SearchResultModel(BaseModel):
    file_path: str
    project_name: str
    line_number: Optional[int] = None
    snippet: str
    score: float
    language: Optional[str] = None
    symbol_name: Optional[str] = None
    code_context: Optional[str] = None
    match_type: Optional[str] = "text"  # text, semantic, symbol, etc.
    
    class Config:
        orm_mode = True
