import os
import time
import datetime
import hashlib
import logging
import traceback
from typing import List, Dict, Set, Tuple, Optional, Any
from pathlib import Path
import chardet
import mimetypes
from sqlalchemy import func
from concurrent.futures import ThreadPoolExecutor, as_completed

from celery import shared_task, group, chain
from celery.signals import task_prerun, task_success, task_failure

from app.tasks.celery_app import celery_app
from app.config.settings import settings
from app.core.db import Session
from app.core.models import (
    Project, File, FileContent, IndexingTask, 
    FileWatcherEvent, EventType, IndexingStatus,
    Dependency, CodeSymbol, Analysis, FileType
)
from app.analysis.embeddings import embedding_model
from app.analysis.parser import code_parser

# Configure logging
logger = logging.getLogger(__name__)

@shared_task(bind=True, max_retries=3, queue='indexing')
def index_project(self, project_id: int, force_reindex: bool = False, batch_size: int = 100):
    """
    Index a project and all its files
    
    Args:
        project_id: ID of the project to index
        force_reindex: Whether to force reindex all files regardless of modification time
        batch_size: Number of files to process in a batch
    """
    logger.info(f"Starting indexing of project (ID: {project_id})")
    
    try:
        # Get database session
        db = Session()
        
        try:
            # Get the project
            project = db.query(Project).filter(Project.id == project_id).first()
            if not project:
                logger.error(f"Project with ID {project_id} not found")
                return False
            
            # Create an indexing task record
            task_record = IndexingTask(
                task_id=self.request.id,
                project_id=project_id,
                status=IndexingStatus.RUNNING,
                start_time=datetime.datetime.utcnow()
            )
            db.add(task_record)
            db.commit()
            
            # Get all files in the project directory
            project_path = project.path
            if not os.path.exists(project_path):
                logger.error(f"Project path does not exist: {project_path}")
                task_record.status = IndexingStatus.FAILED
                task_record.error_message = f"Project path does not exist: {project_path}"
                task_record.end_time = datetime.datetime.utcnow()
                db.commit()
                return False
            
            # Get list of files already in the database for this project
            existing_files = {file.path: file for file in db.query(File).filter(File.project_id == project_id).all()}
            
            # Create sets to track what we find and process
            processed_files = set()
            new_files = []
            updated_files = []
            deleted_files = []
            
            logger.info(f"Walking directory: {project_path}")
            
            # Walk the directory
            for root, dirs, files in os.walk(project_path):
                # Skip ignored directories
                dirs[:] = [d for d in dirs if not should_ignore_path(os.path.join(root, d))]
                
                for filename in files:
                    file_path = os.path.join(root, filename)
                    
                    # Skip ignored files
                    if should_ignore_path(file_path):
                        continue
                    
                    processed_files.add(file_path)
                    
                    # Check if file is already in the database
                    if file_path in existing_files:
                        # Check if the file has been modified
                        file_entity = existing_files[file_path]
                        try:
                            file_stat = os.stat(file_path)
                            last_modified = datetime.datetime.fromtimestamp(file_stat.st_mtime)
                            
                            # Update if modified or force reindex
                            if force_reindex or last_modified > file_entity.last_modified:
                                updated_files.append((file_path, file_entity.id))
                        except Exception as e:
                            logger.error(f"Error checking file {file_path}: {str(e)}")
                    else:
                        # New file
                        new_files.append(file_path)
            
            # Find deleted files
            for path in existing_files:
                if path not in processed_files:
                    deleted_files.append((path, existing_files[path].id))
            
            # Log counts
            logger.info(f"Project {project.name}: {len(new_files)} new files, {len(updated_files)} updated files, {len(deleted_files)} deleted files")
            
            # Update project stats in the database
            task_record.files_processed = len(new_files) + len(updated_files)
            db.commit()
            
            # Process files in batches
            if new_files:
                for i in range(0, len(new_files), batch_size):
                    batch = new_files[i:i+batch_size]
                    process_new_files.delay(project_id, batch, task_record.id)
            
            if updated_files:
                for i in range(0, len(updated_files), batch_size):
                    batch = updated_files[i:i+batch_size]
                    process_updated_files.delay(project_id, batch, task_record.id)
            
            if deleted_files:
                for i in range(0, len(deleted_files), batch_size):
                    batch = deleted_files[i:i+batch_size]
                    process_deleted_files.delay(project_id, batch, task_record.id)
            
            # Set project as indexing
            project.last_indexed = datetime.datetime.utcnow()
            
            # Update task record with preliminary info
            task_record.status = IndexingStatus.RUNNING
            task_record.files_processed = len(new_files) + len(updated_files)
            db.commit()
            
            # Schedule task to check completion
            check_indexing_completion.delay(task_record.id, len(new_files) + len(updated_files) + len(deleted_files))
            
            return True
        
        except Exception as e:
            logger.error(f"Error indexing project {project_id}: {str(e)}")
            logger.error(traceback.format_exc())
            
            # Update task record
            if 'task_record' in locals():
                task_record.status = IndexingStatus.FAILED
                task_record.error_message = str(e)
                task_record.end_time = datetime.datetime.utcnow()
                db.commit()
            
            # Retry the task if appropriate
            raise self.retry(exc=e, countdown=60, max_retries=3)
        
        finally:
            db.close()
    
    except Exception as e:
        logger.error(f"Critical error in index_project task: {str(e)}")
        logger.error(traceback.format_exc())
        return False

@shared_task(bind=True, max_retries=3, queue='indexing')
def process_new_files(self, project_id: int, file_paths: List[str], task_id: int):
    """Process a batch of new files"""
    logger.info(f"Processing {len(file_paths)} new files for project {project_id}")
    
    db = Session()
    try:
        project = db.query(Project).filter(Project.id == project_id).first()
        if not project:
            logger.error(f"Project with ID {project_id} not found")
            return False
        
        for file_path in file_paths:
            try:
                # Process new file
                process_file(db, project, file_path, is_new=True)
            except Exception as e:
                logger.error(f"Error processing new file {file_path}: {str(e)}")
        
        # Update project stats
        update_project_stats(db, project)
        
        # Commit all changes
        db.commit()
        return True
    
    except Exception as e:
        logger.error(f"Error in process_new_files: {str(e)}")
        db.rollback()
        return False
    
    finally:
        db.close()

@shared_task(bind=True, max_retries=3, queue='indexing')
def process_updated_files(self, project_id: int, file_data: List[Tuple[str, int]], task_id: int):
    """Process a batch of updated files"""
    logger.info(f"Processing {len(file_data)} updated files for project {project_id}")
    
    db = Session()
    try:
        project = db.query(Project).filter(Project.id == project_id).first()
        if not project:
            logger.error(f"Project with ID {project_id} not found")
            return False
        
        for file_path, file_id in file_data:
            try:
                # Get existing file
                file_entity = db.query(File).filter(File.id == file_id).first()
                if not file_entity:
                    logger.warning(f"File with ID {file_id} not found, treating as new file")
                    process_file(db, project, file_path, is_new=True)
                else:
                    # Process as update
                    process_file(db, project, file_path, is_new=False, file_entity=file_entity)
            except Exception as e:
                logger.error(f"Error processing updated file {file_path}: {str(e)}")
        
        # Update project stats
        update_project_stats(db, project)
        
        # Commit all changes
        db.commit()
        return True
    
    except Exception as e:
        logger.error(f"Error in process_updated_files: {str(e)}")
        db.rollback()
        return False
    
    finally:
        db.close()

@shared_task(bind=True, max_retries=3, queue='indexing')
def process_deleted_files(self, project_id: int, file_data: List[Tuple[str, int]], task_id: int):
    """Process a batch of deleted files"""
    logger.info(f"Processing {len(file_data)} deleted files for project {project_id}")
    
    db = Session()
    try:
        for file_path, file_id in file_data:
            try:
                # Get existing file
                file_entity = db.query(File).filter(File.id == file_id).first()
                if file_entity:
                    # Remove vector embedding
                    if settings.ENABLE_VECTOR_SEARCH:
                        embedding_model.remove_from_index(file_entity.id)
                    
                    # Delete the file entity (cascades to content and other related records)
                    db.delete(file_entity)
                    logger.debug(f"Deleted file entity for {file_path}")
            except Exception as e:
                logger.error(f"Error processing deleted file {file_path}: {str(e)}")
        
        # Update project stats
        project = db.query(Project).filter(Project.id == project_id).first()
        if project:
            update_project_stats(db, project)
        
        # Commit all changes
        db.commit()
        return True
    
    except Exception as e:
        logger.error(f"Error in process_deleted_files: {str(e)}")
        db.rollback()
        return False
    
    finally:
        db.close()

@shared_task(bind=True, queue='indexing')
def check_indexing_completion(self, task_id: int, total_files: int, retry_count: int = 0):
    """Check if all files have been processed for an indexing task"""
    logger.info(f"Checking completion of indexing task {task_id}")
    
    db = Session()
    try:
        task_record = db.query(IndexingTask).filter(IndexingTask.id == task_id).first()
        if not task_record:
            logger.error(f"Indexing task with ID {task_id} not found")
            return False
        
        # If already completed or failed, do nothing
        if task_record.status in [IndexingStatus.COMPLETED, IndexingStatus.FAILED]:
            return True
        
        # Check if all files have been processed
        expected_files = total_files
        processed_files = task_record.files_processed
        
        if processed_files >= expected_files:
            # Mark as completed
            task_record.status = IndexingStatus.COMPLETED
            task_record.end_time = datetime.datetime.utcnow()
            
            # Update project stats one final time
            if task_record.project_id:
                project = db.query(Project).filter(Project.id == task_record.project_id).first()
                if project:
                    update_project_stats(db, project)
            
            db.commit()
            logger.info(f"Indexing task {task_id} completed successfully")
            return True
        else:
            # Still waiting for files to be processed
            if retry_count < 10:  # Limit retries to avoid infinite loop
                # Retry after a delay
                check_indexing_completion.apply_async(
                    args=[task_id, total_files, retry_count + 1],
                    countdown=10  # Check again in 10 seconds
                )
                return False
            else:
                # Too many retries, mark as completed anyway
                logger.warning(f"Indexing task {task_id} marked as completed after timeout. Expected {expected_files}, processed {processed_files}")
                task_record.status = IndexingStatus.COMPLETED
                task_record.end_time = datetime.datetime.utcnow()
                db.commit()
                return True
    
    except Exception as e:
        logger.error(f"Error checking indexing completion: {str(e)}")
        return False
    
    finally:
        db.close()

@shared_task(bind=True, max_retries=3, queue='indexing')
def process_file_event(self, event_id: int, file_path: str, event_type: str, project_id: int, src_path: Optional[str] = None):
    """Process a file system event"""
    logger.info(f"Processing {event_type} event for {file_path}")
    
    db = Session()
    try:
        # Get the event record
        event = db.query(FileWatcherEvent).filter(FileWatcherEvent.id == event_id).first()
        if not event:
            logger.error(f"Event with ID {event_id} not found")
            return False
        
        # Mark as processed
        event.processed = True
        
        # Get the project
        project = db.query(Project).filter(Project.id == project_id).first()
        if not project:
            logger.error(f"Project with ID {project_id} not found")
            event.error_message = f"Project with ID {project_id} not found"
            db.commit()
            return False
        
        # Process based on event type
        if event_type == EventType.CREATED.value:
            # New file
            if not os.path.exists(file_path):
                logger.warning(f"File {file_path} doesn't exist, may have been deleted after event")
                return False
            
            process_file(db, project, file_path, is_new=True)
        
        elif event_type == EventType.MODIFIED.value:
            # Modified file
            if not os.path.exists(file_path):
                logger.warning(f"File {file_path} doesn't exist, may have been deleted after event")
                return False
            
            # Get existing file entity
            file_entity = db.query(File).filter(File.path == file_path).first()
            if not file_entity:
                # Treat as new file
                process_file(db, project, file_path, is_new=True)
            else:
                # Update existing file
                process_file(db, project, file_path, is_new=False, file_entity=file_entity)
        
        elif event_type == EventType.DELETED.value:
            # Deleted file
            file_entity = db.query(File).filter(File.path == file_path).first()
            if file_entity:
                # Remove vector embedding
                if settings.ENABLE_VECTOR_SEARCH:
                    embedding_model.remove_from_index(file_entity.id)
                
                # Delete the file entity
                db.delete(file_entity)
        
        elif event_type == EventType.MOVED.value:
            # Moved file (src_path -> file_path)
            if not src_path:
                logger.error(f"Missing source path for move event")
                return False
            
            # Check if the source file exists in the database
            src_file = db.query(File).filter(File.path == src_path).first()
            if src_file:
                # Update the path
                src_file.path = file_path
                src_file.relative_path = os.path.relpath(file_path, project.path)
                src_file.filename = os.path.basename(file_path)
                src_file.last_modified = datetime.datetime.utcnow()
                src_file.last_indexed = datetime.datetime.utcnow()
            else:
                # Treat as new file
                process_file(db, project, file_path, is_new=True)
        
        # Update project stats
        update_project_stats(db, project)
        
        # Commit all changes
        db.commit()
        return True
    
    except Exception as e:
        logger.error(f"Error processing file event: {str(e)}")
        db.rollback()
        return False
    
    finally:
        db.close()

def process_file(db, project, file_path, is_new=True, file_entity=None):
    """Process a single file for indexing"""
    try:
        # Get file metadata
        file_stat = os.stat(file_path)
        last_modified = datetime.datetime.fromtimestamp(file_stat.st_mtime)
        size_bytes = file_stat.st_size
        filename = os.path.basename(file_path)
        relative_path = os.path.relpath(file_path, project.path)
        extension = os.path.splitext(filename)[1].lstrip('.').lower() if '.' in filename else ''
        
        # Determine file type and MIME type
        mime_type, encoding = mimetypes.guess_type(file_path)
        is_binary = is_binary_file(file_path)
        file_type = FileType.BINARY if is_binary else FileType.TEXT
        
        # Compute file hash for change detection
        file_hash = compute_file_hash(file_path)
        
        # If updating existing file, check if content actually changed
        if not is_new and file_entity:
            if file_entity.hash == file_hash:
                # No changes, just update last indexed time
                file_entity.last_indexed = datetime.datetime.utcnow()
                return
            
            # Update the file metadata
            file_entity.filename = filename
            file_entity.relative_path = relative_path
            file_entity.extension = extension
            file_entity.size_bytes = size_bytes
            file_entity.last_modified = last_modified
            file_entity.last_indexed = datetime.datetime.utcnow()
            file_entity.mime_type = mime_type
            file_entity.type = file_type
            file_entity.hash = file_hash
            
            # Delete existing code symbols
            db.query(CodeSymbol).filter(CodeSymbol.file_id == file_entity.id).delete()
            
            # Get or create file content
            if file_entity.content:
                content_entity = file_entity.content
            else:
                content_entity = FileContent(file_id=file_entity.id)
                db.add(content_entity)
        else:
            # Create a new file entity
            file_entity = File(
                path=file_path,
                relative_path=relative_path,
                filename=filename,
                extension=extension,
                size_bytes=size_bytes,
                last_modified=last_modified,
                last_indexed=datetime.datetime.utcnow(),
                mime_type=mime_type,
                type=file_type,
                hash=file_hash,
                project_id=project.id
            )
            db.add(file_entity)
            db.flush()  # Get ID
            
            # Create file content entity
            content_entity = FileContent(file_id=file_entity.id)
            db.add(content_entity)
        
        # Process file content if it's not binary and not too large
        if not is_binary and size_bytes < settings.MAX_FILE_SIZE_BYTES:
            # Read the file content
            content, encoding = read_file_content(file_path)
            if content:
                # Set the content
                content_entity.content = content
                content_entity.content_preview = content[:1000] if content else None
                
                # Detect language
                file_entity.language = detect_language(file_path, content)
                
                # Count lines and characters
                file_entity.line_count = content.count('\n') + 1
                file_entity.char_count = len(content)
                
                # Extract code symbols if enabled
                if settings.ENABLE_AST_ANALYSIS:
                    try:
                        symbols = code_parser.extract_code_symbols(file_path, content)
                        for symbol_data in symbols:
                            symbol = CodeSymbol(
                                file_id=file_entity.id,
                                name=symbol_data['name'],
                                qualified_name=symbol_data['qualified_name'],
                                type=symbol_data['type'],
                                line_start=symbol_data['line_start'],
                                line_end=symbol_data['line_end'],
                                col_start=symbol_data['col_start'],
                                col_end=symbol_data['col_end'],
                                signature=symbol_data['signature'],
                                documentation=symbol_data['documentation']
                            )
                            db.add(symbol)
                    except Exception as e:
                        logger.error(f"Error extracting symbols from {file_path}: {str(e)}")
                
                # Generate vector embedding if enabled
                if settings.ENABLE_VECTOR_SEARCH:
                    try:
                        vector = embedding_model.embed_code(content)
                        content_entity.vector_embedding = vector.astype('float32').tobytes()
                    except Exception as e:
                        logger.error(f"Error generating embedding for {file_path}: {str(e)}")
        
        elif is_binary and size_bytes < settings.MAX_FILE_SIZE_BYTES:
            # For binary files, store a small sample
            try:
                with open(file_path, 'rb') as f:
                    binary_sample = f.read(1024)  # First 1KB
                content_entity.binary_content = binary_sample
            except Exception as e:
                logger.error(f"Error reading binary content from {file_path}: {str(e)}")
        
        # Schedule dependency analysis task (runs async)
        if not is_binary and file_entity.language in ['python', 'javascript', 'typescript', 'java']:
            from app.tasks.analysis_tasks import analyze_dependencies
            analyze_dependencies.delay(file_entity.id)
    
    except Exception as e:
        logger.error(f"Error processing file {file_path}: {str(e)}")
        logger.error(traceback.format_exc())
        raise

def update_project_stats(db, project):
    """Update project statistics"""
    try:
        # Query for aggregated statistics
        stats = db.query(
            func.count(File.id).label('file_count'),
            func.sum(File.line_count).label('line_count'),
            func.sum(File.size_bytes).label('size_bytes')
        ).filter(File.project_id == project.id).first()
        
        # Update project
        project.file_count = stats.file_count or 0
        project.line_count = stats.line_count or 0
        project.size_bytes = stats.size_bytes or 0
        project.last_modified = datetime.datetime.utcnow()
    except Exception as e:
        logger.error(f"Error updating project stats: {str(e)}")

def should_ignore_path(path):
    """Check if a path should be ignored based on patterns"""
    # Check against ignore patterns
    for pattern in settings.IGNORE_PATTERNS:
        import fnmatch
        if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(os.path.basename(path), pattern):
            return True
    
    # Check hidden files/directories
    if any(part.startswith('.') for part in Path(path).parts if part not in ['.', '..']):
        return True
    
    return False

def is_binary_file(file_path):
    """Check if a file is binary"""
    # Check file size
    try:
        if os.path.getsize(file_path) == 0:
            return False
        
        # Read the first chunk of the file
        with open(file_path, 'rb') as f:
            chunk = f.read(1024)
        
        # Check for null bytes
        if b'\x00' in chunk:
            return True
        
        # Check text encoding
        result = chardet.detect(chunk)
        if result['encoding'] is None:
            return True
        
        # Try to decode as text
        try:
            chunk.decode(result['encoding'])
            return False
        except:
            return True
    except Exception:
        return True

def read_file_content(file_path):
    """Read file content with encoding detection"""
    try:
        # Read file as binary first
        with open(file_path, 'rb') as f:
            raw_content = f.read()
        
        # Detect encoding
        detection = chardet.detect(raw_content)
        encoding = detection['encoding'] or 'utf-8'
        
        # Decode with the detected encoding
        content = raw_content.decode(encoding, errors='replace')
        return content, encoding
    except Exception as e:
        logger.error(f"Error reading file {file_path}: {str(e)}")
        return None, None

def detect_language(file_path, content=None):
    """Detect the programming language of a file"""
    # Use file extension as a hint
    extension = os.path.splitext(file_path)[1].lower()
    
    # Map extensions to language names
    extension_map = {
        '.py': 'python',
        '.js': 'javascript',
        '.jsx': 'javascript',
        '.ts': 'typescript',
        '.tsx': 'typescript',
        '.go': 'go',
        '.java': 'java',
        '.c': 'c',
        '.cpp': 'cpp',
        '.h': 'c',
        '.hpp': 'cpp',
        '.rs': 'rust',
        '.rb': 'ruby',
        '.php': 'php',
        '.html': 'html',
        '.css': 'css',
        '.json': 'json',
        '.xml': 'xml',
        '.yaml': 'yaml',
        '.yml': 'yaml',
        '.md': 'markdown',
        '.sh': 'bash',
        '.sql': 'sql'
    }
    
    return extension_map.get(extension, 'plain_text')

def compute_file_hash(file_path, max_size=1024*1024):
    """Compute a hash of the file content for change detection"""
    try:
        hasher = hashlib.sha256()
        with open(file_path, 'rb') as f:
            buf = f.read(max_size)
            hasher.update(buf)
        return hasher.hexdigest()
    except Exception as e:
        logger.error(f"Error computing hash for {file_path}: {str(e)}")
        return None
