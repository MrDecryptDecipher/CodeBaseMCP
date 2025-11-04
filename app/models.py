from sqlalchemy import Column, Integer, String, Text, ForeignKey, DateTime, Boolean, Float
from sqlalchemy.orm import relationship
import datetime
from typing import List, Optional, Dict, Any
from pydantic import BaseModel

from app.db import Base

class Project(Base):
    __tablename__ = "projects"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)
    path = Column(String, unique=True)
    description = Column(Text, nullable=True)
    last_indexed = Column(DateTime, default=datetime.datetime.utcnow)
    
    files = relationship("File", back_populates="project", cascade="all, delete-orphan")
    
    def __repr__(self):
        return f"<Project {self.name}>"

class File(Base):
    __tablename__ = "files"
    
    id = Column(Integer, primary_key=True, index=True)
    path = Column(String, unique=True, index=True)
    filename = Column(String, index=True)
    extension = Column(String, index=True)
    size_bytes = Column(Integer)
    last_modified = Column(DateTime)
    language = Column(String, nullable=True)
    is_binary = Column(Boolean, default=False)
    project_id = Column(Integer, ForeignKey("projects.id"))
    
    project = relationship("Project", back_populates="files")
    content = relationship("FileContent", back_populates="file", uselist=False, cascade="all, delete-orphan")
    
    def __repr__(self):
        return f"<File {self.path}>"

class FileContent(Base):
    __tablename__ = "file_contents"
    
    id = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("files.id"), unique=True)
    content = Column(Text)
    vector_embedding = Column(Text, nullable=True)  # JSON serialized embedding
    
    file = relationship("File", back_populates="content")
    
    def __repr__(self):
        return f"<FileContent for file_id={self.file_id}>"

# Pydantic models for API responses
class SearchResult(BaseModel):
    file_path: str
    project_name: str
    line_number: Optional[int] = None
    snippet: str
    score: float
    language: Optional[str] = None
