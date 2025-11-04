import os
import time
import datetime
import fnmatch
from typing import List, Dict, Optional, Set, Any
import logging
import traceback
from sqlalchemy.orm import Session
import mimetypes
import numpy as np
import json
from pathlib import Path
from pygments.lexers import get_lexer_for_filename
from pygments.util import ClassNotFound

from app.models import Project, File, FileContent

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Default patterns to ignore
DEFAULT_IGNORE_PATTERNS = [
    "*.pyc", "*.pyo", "*.pyd", "*.so", "*.dll", "*.class",
    "*.exe", "*.bin", "*.dat", "*.o", "*.obj",
    ".git/*", ".svn/*", ".hg/*", ".idea/*", ".vscode/*", 
    "node_modules/*", "__pycache__/*", "build/*", "dist/*",
    "*.jpg", "*.jpeg", "*.png", "*.gif", "*.bmp", "*.ico", "*.tiff",
    "*.mp3", "*.mp4", "*.avi", "*.mov", "*.mpeg", "*.flv", "*.wmv",
    "*.zip", "*.tar", "*.gz", "*.rar", "*.7z",
    "*.db", "*.sqlite", "*.sqlite3",
    ".DS_Store", "Thumbs.db",
    "venv/*", "env/*", ".env/*",
    "*.min.js", "*.min.css"
]

class CodebaseIndexer:
    def __init__(self, base_path: str, ignore_patterns: Optional[List[str]] = None):
        self.base_path = os.path.abspath(base_path)
        self.ignore_patterns = ignore_patterns or DEFAULT_IGNORE_PATTERNS
        logger.info(f"Initialized indexer with base path: {self.base_path}")
    
    async def index_multiple_projects(self, project_paths: List[str], db: Session):
        """Index multiple projects sequentially"""
        for project_path in project_paths:
            try:
                await self.index_project(project_path, db)
            except Exception as e:
                logger.error(f"Error indexing project {project_path}: {str(e)}")
                logger.error(traceback.format_exc())
    
    async def index_project(self, project_path: str, db: Session):
        """Index a single project"""
        start_time = time.time()
        project_path = os.path.abspath(project_path)
        project_name = os.path.basename(project_path)
        
        logger.info(f"Starting indexing of project: {project_name} at {project_path}")
        
        # Check if the project already exists in the database
        project = db.query(Project).filter(Project.path == project_path).first()
        if not project:
            # Create a new project
            project = Project(
                name=project_name,
                path=project_path,
                description=f"Auto-indexed project at {project_path}",
                last_indexed=datetime.datetime.utcnow()
            )
            db.add(project)
            db.commit()
            logger.info(f"Created new project: {project_name}")
        else:
            # Update existing project
            project.last_indexed = datetime.datetime.utcnow()
            db.commit()
            logger.info(f"Updating existing project: {project_name}")
        
        # Get existing files for this project
        existing_files = {file.path: file for file in db.query(File).filter(File.project_id == project.id).all()}
        found_files = set()
        
        # Walk through the project directory
        for root, dirs, files in os.walk(project_path):
            # Filter out directories to ignore
            dirs[:] = [d for d in dirs if not self._should_ignore(os.path.join(root, d))]
            
            for filename in files:
                file_path = os.path.join(root, filename)
                
                # Check if the file should be ignored
                if self._should_ignore(file_path):
                    continue
                
                found_files.add(file_path)
                
                # Check if the file already exists and has been modified
                file_stat = os.stat(file_path)
                last_modified = datetime.datetime.fromtimestamp(file_stat.st_mtime)
                
                if file_path in existing_files:
                    file_entity = existing_files[file_path]
                    # If the file has been modified since last indexed, update it
                    if last_modified > file_entity.last_modified:
                        self._update_file_entity(file_entity, file_path, file_stat, last_modified, db)
                else:
                    # New file, create a new entity
                    self._create_file_entity(file_path, project.id, file_stat, last_modified, db)
        
        # Delete files that no longer exist
        for path, file_entity in existing_files.items():
            if path not in found_files:
                logger.info(f"Deleting removed file: {path}")
                db.delete(file_entity)
        
        db.commit()
        
        elapsed_time = time.time() - start_time
        logger.info(f"Completed indexing of project {project_name} in {elapsed_time:.2f} seconds")
    
    def _should_ignore(self, path: str) -> bool:
        """Check if a file or directory should be ignored based on patterns"""
        rel_path = os.path.relpath(path, self.base_path)
        
        for pattern in self.ignore_patterns:
            if fnmatch.fnmatch(rel_path, pattern) or fnmatch.fnmatch(os.path.basename(path), pattern):
                return True
        
        return False
    
    def _get_language(self, file_path: str) -> Optional[str]:
        """Detect the programming language of a file based on its extension"""
        try:
            lexer = get_lexer_for_filename(file_path)
            return lexer.name
        except ClassNotFound:
            return None
    
    def _is_binary_file(self, file_path: str) -> bool:
        """Check if a file is binary by looking at its mime type and content"""
        mime_type, _ = mimetypes.guess_type(file_path)
        
        # If mime type suggests it's binary
        if mime_type and not mime_type.startswith(('text/', 'application/json', 'application/xml')):
            return True
        
        # Check the first few bytes for null bytes
        try:
            with open(file_path, 'rb') as f:
                chunk = f.read(1024)
                if b'\x00' in chunk:
                    return True
        except:
            return True
        
        return False
    
    def _create_file_entity(
        self, file_path: str, project_id: int, file_stat: os.stat_result, 
        last_modified: datetime.datetime, db: Session
    ):
        """Create a new File entity in the database"""
        filename = os.path.basename(file_path)
        extension = os.path.splitext(filename)[1].lstrip('.').lower() if '.' in filename else ''
        
        is_binary = self._is_binary_file(file_path)
        language = None if is_binary else self._get_language(file_path)
        
        # Create the file record
        file_entity = File(
            path=file_path,
            filename=filename,
            extension=extension,
            size_bytes=file_stat.st_size,
            last_modified=last_modified,
            language=language,
            is_binary=is_binary,
            project_id=project_id
        )
        db.add(file_entity)
        db.flush()  # Flush to get the ID
        
        # If not binary, store the content
        if not is_binary and file_stat.st_size < 5 * 1024 * 1024:  # Skip files larger than 5MB
            try:
                with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                    content = f.read()
                
                file_content = FileContent(
                    file_id=file_entity.id,
                    content=content
                )
                db.add(file_content)
            except Exception as e:
                logger.warning(f"Could not read content of file {file_path}: {str(e)}")
        
        logger.debug(f"Indexed new file: {file_path}")
    
    def _update_file_entity(
        self, file_entity: File, file_path: str, file_stat: os.stat_result,
        last_modified: datetime.datetime, db: Session
    ):
        """Update an existing File entity in the database"""
        file_entity.size_bytes = file_stat.st_size
        file_entity.last_modified = last_modified
        
        is_binary = self._is_binary_file(file_path)
        file_entity.is_binary = is_binary
        
        if not is_binary:
            file_entity.language = self._get_language(file_path)
            
            # Update content if it's a text file and not too large
            if file_stat.st_size < 5 * 1024 * 1024:  # Skip files larger than 5MB
                try:
                    with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                        content = f.read()
                    
                    if file_entity.content:
                        file_entity.content.content = content
                    else:
                        file_content = FileContent(
                            file_id=file_entity.id,
                            content=content
                        )
                        db.add(file_content)
                except Exception as e:
                    logger.warning(f"Could not read content of file {file_path}: {str(e)}")
        
        logger.debug(f"Updated file: {file_path}")
