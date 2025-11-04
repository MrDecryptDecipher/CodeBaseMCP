import os
import logging
import time
from datetime import datetime
from contextlib import asynccontextmanager
from typing import List, Dict, Optional, Any

from fastapi import FastAPI, Depends, HTTPException, Request, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.openapi.docs import get_swagger_ui_html
from prometheus_client import make_asgi_app

from app.config.settings import settings
from app.core.db import get_db, init_db, Session
from app.core.watcher import file_watcher
from app.api.router import router
from app.tasks.celery_app import celery_app
from app.cache.redis_cache import redis_cache
from app.analysis.embeddings import embedding_model

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(os.path.join(settings.DATA_DIR, 'mcp.log'))
    ]
)
logger = logging.getLogger(__name__)

# Metrics endpoint
metrics_app = make_asgi_app()

# Startup and shutdown events
@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Manage the application lifecycle events
    """
    # Initialize the database
    logger.info("Initializing database...")
    init_db()
    
    # Initialize file watcher if enabled
    if settings.ENABLE_FILE_WATCHER:
        logger.info("Starting file system watcher...")
        
        # Get project paths from database
        db = next(get_db())
        try:
            from app.core.models import Project
            projects = db.query(Project).all()
            project_paths = [p.path for p in projects]
            
            # Start the watcher if there are projects
            if project_paths:
                file_watcher.start(project_paths)
                logger.info(f"File watcher started for {len(project_paths)} project(s)")
            else:
                logger.info("No projects found, file watcher not started")
        except Exception as e:
            logger.error(f"Error starting file watcher: {str(e)}")
        finally:
            db.close()
    
    # Initialize vector embeddings if enabled
    if settings.ENABLE_VECTOR_SEARCH:
        logger.info("Initializing vector search...")
        
        # Make sure embedding model is loaded (will be lazy-loaded on first use)
        _ = embedding_model
    
    logger.info("MCP API startup complete")
    
    yield
    
    # Shutdown tasks
    if settings.ENABLE_FILE_WATCHER:
        logger.info("Stopping file system watcher...")
        file_watcher.stop()
    
    # Save vector index if it was used
    if settings.ENABLE_VECTOR_SEARCH and embedding_model._initialized:
        logger.info("Saving vector index...")
        embedding_model.save_index()
    
    logger.info("MCP API shutdown complete")

# Initialize the FastAPI app
app = FastAPI(
    title="Enhanced Codebase MCP API",
    description="Meta Content Provider for accessing and analyzing codebase information across projects",
    version="2.0.0",
    lifespan=lifespan,
    docs_url=None,  # Disable default docs
    redoc_url=None,  # Disable default redoc
)

# Custom docs URL for added security (can be protected in production)
@app.get("/api/docs", include_in_schema=False)
async def custom_swagger_ui_html():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=app.title + " - API Documentation",
        swagger_js_url="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js",
        swagger_css_url="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css",
    )

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Add metrics middleware
app.mount("/metrics", metrics_app)

# Request timing middleware
@app.middleware("http")
async def add_timing_middleware(request: Request, call_next):
    start_time = time.time()
    response = await call_next(request)
    process_time = time.time() - start_time
    response.headers["X-Process-Time"] = str(process_time)
    return response

# Include API router
app.include_router(router)

# Root route
@app.get("/")
async def root():
    return {
        "name": "Enhanced Codebase MCP",
        "version": "2.0.0",
        "description": "Meta Content Provider for codebase exploration and analysis",
        "docs": "/api/docs",
        "status": "running",
        "time": datetime.utcnow().isoformat()
    }

# Entry point for running the application
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app", 
        host=settings.HOST, 
        port=settings.PORT, 
        reload=settings.DEBUG
    )

# Celery worker configuration
def start_celery_worker():
    """Start a Celery worker process"""
    argv = [
        'worker',
        '--loglevel=INFO',
        '--concurrency=4',
        '--queues=indexing,analysis,search,maintenance'
    ]
    celery_app.worker_main(argv)










