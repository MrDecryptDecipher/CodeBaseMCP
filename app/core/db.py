from sqlalchemy import create_engine, MetaData
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, scoped_session
import logging
from app.config.settings import settings

# Configure logging
logger = logging.getLogger(__name__)

# Database naming convention for constraints
convention = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s"
}

metadata = MetaData(naming_convention=convention)

# Database connection
engine = create_engine(
    settings.DATABASE_URL, 
    connect_args={"check_same_thread": False},
    pool_pre_ping=True,
    pool_recycle=300,
    pool_size=20,
    max_overflow=40,
    echo=settings.DEBUG
)

# Create a session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Session = scoped_session(SessionLocal)

# Base class for all models
Base = declarative_base(metadata=metadata)

def get_db():
    """Get a database session"""
    db = Session()
    try:
        yield db
    finally:
        db.close()

def init_db():
    """Initialize the database by creating all tables"""
    from app.core.models import (
        Project, File, FileContent, 
        Dependency, CodeSymbol, Analysis,
        SearchQuery, SearchResult, IndexingTask,
        FileWatcherEvent
    )
    
    logger.info("Creating database tables...")
    Base.metadata.create_all(bind=engine)
    logger.info("Database tables created successfully.")

class DatabaseUtils:
    @staticmethod
    def execute_raw_sql(sql: str, params: dict = None):
        """Execute raw SQL against the database"""
        with engine.connect() as connection:
            if params:
                result = connection.execute(sql, params)
            else:
                result = connection.execute(sql)
            return result
            
    @staticmethod
    def get_table_statistics():
        """Get statistics about the tables in the database"""
        tables = Base.metadata.tables
        stats = {}
        
        with engine.connect() as connection:
            for table_name in tables:
                result = connection.execute(f"SELECT COUNT(*) FROM {table_name}")
                count = result.scalar()
                stats[table_name] = count
        
        return stats
