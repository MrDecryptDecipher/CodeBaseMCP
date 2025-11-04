from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, scoped_session
import os

# Create the database directory if it doesn't exist
DB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
os.makedirs(DB_DIR, exist_ok=True)

# Database connection
DATABASE_URL = f"sqlite:///{os.path.join(DB_DIR, 'codebase.db')}"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})

# Create a session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Session = scoped_session(SessionLocal)

# Base class for all models
Base = declarative_base()

def get_db():
    """Get a database session"""
    db = Session()
    try:
        yield db
    finally:
        db.close()

def init_db():
    """Initialize the database by creating all tables"""
    from app.models import Project, File, FileContent
    Base.metadata.create_all(bind=engine)
