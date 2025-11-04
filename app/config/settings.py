import os
from pathlib import Path
from typing import List, Dict, Optional, Any
from pydantic import BaseModel
from pydantic_settings import BaseSettings
import logging

# Configure logging
logger = logging.getLogger(__name__)

class Settings(BaseSettings):
    # Base paths
    BASE_DIR: Path = Path(__file__).resolve().parent.parent.parent
    APP_DIR: Path = BASE_DIR / "app"
    DATA_DIR: Path = BASE_DIR / "data"
    
    # Database
    DATABASE_URL: str = f"sqlite:///{DATA_DIR}/codebase.db"
    REDIS_URL: str = "redis://localhost:6379/0"
    
    # API Configuration
    API_V1_STR: str = "/api/v1"
    PROJECT_NAME: str = "Codebase MCP"
    DEBUG: bool = True
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    
    # CORS
    CORS_ORIGINS: List[str] = ["*"]
    
    # Projects configuration
    PROJECTS_BASE_DIR: Path = Path("/home/ubuntu/Sandeep/projects")
    MAX_FILE_SIZE_BYTES: int = 10 * 1024 * 1024  # 10 MB
    
    # Vector search
    VECTOR_DIMENSION: int = 768
    VECTOR_INDEX_PATH: Path = DATA_DIR / "vector_index"
    
    # Ignore patterns for indexing
    IGNORE_PATTERNS: List[str] = [
        "*.pyc", "*.pyo", "*.pyd", "*.so", "*.dll", "*.class",
        "*.exe", "*.bin", "*.dat", "*.o", "*.obj",
        ".git/*", ".svn/*", ".hg/*", ".idea/*", ".vscode/*", 
        "node_modules/*", "__pycache__/*", "build/*", "dist/*",
        "*.jpg", "*.jpeg", "*.png", "*.gif", "*.bmp", "*.ico", "*.tiff",
        "*.mp3", "*.mp4", "*.avi", "*.mov", "*.mpeg", "*.flv", "*.wmv",
        "*.zip", "*.tar", "*.gz", "*.rar", "*.7z",
        "*.db", "*.sqlite", "*.sqlite3", "*.lock",
        ".DS_Store", "Thumbs.db",
        "venv/*", "env/*", ".env/*",
        "*.min.js", "*.min.css"
    ]
    
    # Celery
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"
    
    # Monitoring
    ENABLE_FILE_WATCHER: bool = True
    WATCHER_POLL_INTERVAL: float = 1.0  # seconds
    
    # Performance
    INDEXER_BATCH_SIZE: int = 100
    INDEXER_WORKER_COUNT: int = 4
    
    # Memory cache
    CACHE_ENABLED: bool = True
    CACHE_TTL: int = 3600  # 1 hour
    
    # Analytics
    COLLECT_STATISTICS: bool = True
    
    # Feature flags
    ENABLE_VECTOR_SEARCH: bool = True
    ENABLE_AST_ANALYSIS: bool = True
    ENABLE_DEPENDENCY_TRACKING: bool = True
    
    # Security
    API_KEY_REQUIRED: bool = False
    API_KEY: Optional[str] = None
    
    # Initialize directories
    def initialize_directories(self):
        """Create necessary directories if they don't exist"""
        os.makedirs(self.DATA_DIR, exist_ok=True)
        os.makedirs(self.VECTOR_INDEX_PATH, exist_ok=True)
        
        logger.info(f"Initialized directories: DATA_DIR={self.DATA_DIR}, VECTOR_INDEX_PATH={self.VECTOR_INDEX_PATH}")
    
    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"

# Create a settings instance
settings = Settings()

# Initialize directories
settings.initialize_directories()
