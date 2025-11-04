import os
import time
import asyncio
import threading
from pathlib import Path
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler, FileCreatedEvent, FileModifiedEvent, FileDeletedEvent, FileMovedEvent
from sqlalchemy.orm import Session
import logging
from datetime import datetime
from typing import Dict, Set, List, Optional, Any

from app.config.settings import settings
from app.core.db import Session
from app.core.models import File, FileWatcherEvent, EventType, Project
from app.tasks.indexer_tasks import process_file_event

# Configure logging
logger = logging.getLogger(__name__)

class CodebaseEventHandler(FileSystemEventHandler):
    def __init__(self, project_paths: List[str], db_session: Session):
        self.project_paths = project_paths
        self.db_session = db_session
        self.ignore_patterns = settings.IGNORE_PATTERNS
        self.event_queue = asyncio.Queue()
        self.processing_task = None
        self.last_events = {}  # Cache to deduplicate rapid events
        
        # Start the event processor
        self.start_event_processor()
    
    def start_event_processor(self):
        """Start the event processor in a separate thread"""
        self.processing_thread = threading.Thread(
            target=self._run_event_loop, 
            daemon=True
        )
        self.processing_thread.start()
    
    def _run_event_loop(self):
        """Run the asyncio event loop in a separate thread"""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self.processing_task = loop.create_task(self._process_events())
        try:
            loop.run_forever()
        finally:
            loop.close()
    
    async def _process_events(self):
        """Process events from the queue"""
        while True:
            try:
                event_data = await self.event_queue.get()
                await self._handle_event(event_data)
                self.event_queue.task_done()
            except Exception as e:
                logger.error(f"Error processing file event: {str(e)}")
    
    async def _handle_event(self, event_data):
        """Handle a file event by updating the database and scheduling an indexing task"""
        try:
            # Create a new database session for this operation
            db = Session()
            try:
                # Record the event in the database
                file_path = event_data['path']
                event_type = event_data['event_type']
                src_path = event_data.get('src_path')
                
                # Find the project this file belongs to
                project = None
                for proj_path in self.project_paths:
                    if file_path.startswith(proj_path):
                        project = db.query(Project).filter(Project.path == proj_path).first()
                        break
                
                if not project:
                    logger.warning(f"Could not determine project for file {file_path}")
                    return
                
                # Check if the file exists in the database
                db_file = db.query(File).filter(File.path == file_path).first()
                
                # Create a watcher event record
                event = FileWatcherEvent(
                    file_id=db_file.id if db_file else None,
                    event_type=event_type,
                    file_path=file_path,
                    src_path=src_path,
                    timestamp=datetime.utcnow()
                )
                db.add(event)
                db.commit()
                
                # Dispatch the event for processing
                process_file_event.delay(
                    event_id=event.id,
                    file_path=file_path,
                    event_type=event_type.value,
                    project_id=project.id,
                    src_path=src_path
                )
                
                logger.info(f"Dispatched {event_type.value} event for {file_path}")
            finally:
                db.close()
        except Exception as e:
            logger.error(f"Error handling file event: {str(e)}")
    
    def _should_ignore(self, path):
        """Check if a file should be ignored based on patterns"""
        for pattern in self.ignore_patterns:
            if any(part.startswith('.') for part in Path(path).parts):
                return True
            
            import fnmatch
            if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(os.path.basename(path), pattern):
                return True
        
        return False
    
    def _deduplicate_event(self, event_type, path, timestamp=None):
        """Deduplicate events that happen in rapid succession"""
        if timestamp is None:
            timestamp = time.time()
        
        key = f"{event_type}:{path}"
        if key in self.last_events:
            last_time = self.last_events[key]
            if timestamp - last_time < 1.0:  # 1 second threshold
                return True
        
        self.last_events[key] = timestamp
        return False
    
    def on_created(self, event):
        if event.is_directory or self._should_ignore(event.src_path):
            return
        
        if self._deduplicate_event('created', event.src_path):
            return
        
        logger.debug(f"File created: {event.src_path}")
        asyncio.run_coroutine_threadsafe(
            self.event_queue.put({
                'event_type': EventType.CREATED,
                'path': event.src_path
            }),
            asyncio.get_event_loop()
        )
    
    def on_modified(self, event):
        if event.is_directory or self._should_ignore(event.src_path):
            return
        
        if self._deduplicate_event('modified', event.src_path):
            return
        
        logger.debug(f"File modified: {event.src_path}")
        asyncio.run_coroutine_threadsafe(
            self.event_queue.put({
                'event_type': EventType.MODIFIED,
                'path': event.src_path
            }),
            asyncio.get_event_loop()
        )
    
    def on_deleted(self, event):
        if event.is_directory or self._should_ignore(event.src_path):
            return
        
        logger.debug(f"File deleted: {event.src_path}")
        asyncio.run_coroutine_threadsafe(
            self.event_queue.put({
                'event_type': EventType.DELETED,
                'path': event.src_path
            }),
            asyncio.get_event_loop()
        )
    
    def on_moved(self, event):
        if event.is_directory or self._should_ignore(event.dest_path):
            return
        
        logger.debug(f"File moved from {event.src_path} to {event.dest_path}")
        asyncio.run_coroutine_threadsafe(
            self.event_queue.put({
                'event_type': EventType.MOVED,
                'path': event.dest_path,
                'src_path': event.src_path
            }),
            asyncio.get_event_loop()
        )

class FileSystemWatcher:
    """Watches the file system for changes to codebase files"""
    
    def __init__(self):
        self.observers = []
        self.event_handler = None
        self.project_paths = []
        self.running = False
    
    def start(self, project_paths: List[str]):
        """Start watching the file system for changes"""
        if self.running:
            logger.warning("File system watcher is already running")
            return
        
        self.project_paths = project_paths
        
        # Create an event handler
        db_session = Session()
        self.event_handler = CodebaseEventHandler(project_paths, db_session)
        
        try:
            # Create observers for each project path
            for project_path in project_paths:
                if not os.path.exists(project_path):
                    logger.warning(f"Project path does not exist: {project_path}")
                    continue
                
                observer = Observer()
                observer.schedule(self.event_handler, project_path, recursive=True)
                observer.start()
                self.observers.append(observer)
                logger.info(f"Started file system watcher for {project_path}")
            
            self.running = True
            logger.info(f"File system watcher started for {len(self.observers)} project(s)")
        except Exception as e:
            logger.error(f"Error starting file system watcher: {str(e)}")
            self.stop()
    
    def stop(self):
        """Stop watching the file system"""
        for observer in self.observers:
            observer.stop()
        
        for observer in self.observers:
            observer.join()
        
        self.observers = []
        self.running = False
        logger.info("File system watcher stopped")

# Singleton instance
file_watcher = FileSystemWatcher()
