#!/usr/bin/env python3
"""
Administrative utility script for the Enhanced Codebase MCP

This script provides command-line utilities for managing the MCP system,
including database migrations, cache management, and system diagnostics.
"""

import argparse
import os
import sys
import time
import logging
from pathlib import Path

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def setup_environment():
    """Ensure the application environment is properly set up"""
    # Add the current directory to the path
    sys.path.insert(0, os.getcwd())
    
    # Create necessary directories
    os.makedirs("data", exist_ok=True)
    os.makedirs("logs", exist_ok=True)
    os.makedirs("data/vector_index", exist_ok=True)
    os.makedirs("data/tree-sitter-libs", exist_ok=True)

def run_migrations():
    """Run database migrations using Alembic"""
    from alembic.config import Config
    from alembic import command
    
    logger.info("Running database migrations...")
    
    try:
        alembic_cfg = Config("alembic.ini")
        command.upgrade(alembic_cfg, "head")
        logger.info("Migrations completed successfully.")
    except Exception as e:
        logger.error(f"Error running migrations: {str(e)}")
        sys.exit(1)

def clear_cache():
    """Clear the Redis cache"""
    try:
        from app.cache.redis_cache import redis_cache
        
        logger.info("Clearing Redis cache...")
        result = redis_cache.clear_all()
        
        if result:
            logger.info("Cache cleared successfully.")
        else:
            logger.warning("Failed to clear cache or cache is not enabled.")
    except Exception as e:
        logger.error(f"Error clearing cache: {str(e)}")
        sys.exit(1)

def regenerate_vector_index():
    """Regenerate the vector search index"""
    try:
        from app.tasks.analysis_tasks import regenerate_vector_index
        
        logger.info("Regenerating vector search index...")
        result = regenerate_vector_index()
        
        if result:
            logger.info("Vector index regenerated successfully.")
        else:
            logger.warning("Failed to regenerate vector index.")
    except Exception as e:
        logger.error(f"Error regenerating vector index: {str(e)}")
        sys.exit(1)

def show_system_stats():
    """Show system statistics"""
    try:
        from app.core.db import Session, DatabaseUtils
        from app.config.settings import settings
        
        db = Session()
        try:
            # Get table statistics
            logger.info("Database statistics:")
            stats = DatabaseUtils.get_table_statistics()
            for table, count in stats.items():
                logger.info(f"  {table}: {count} records")
            
            # Redis stats if available
            try:
                from app.cache.redis_cache import redis_cache
                if redis_cache.client:
                    logger.info("\nRedis statistics:")
                    info = redis_cache.client.info()
                    logger.info(f"  Redis version: {info.get('redis_version', 'unknown')}")
                    logger.info(f"  Connected clients: {info.get('connected_clients', 'unknown')}")
                    logger.info(f"  Used memory: {info.get('used_memory_human', 'unknown')}")
                    logger.info(f"  Total keys: {len(redis_cache.client.keys('mcp:*'))}")
            except Exception as e:
                logger.warning(f"Could not get Redis stats: {str(e)}")
            
            # Vector index stats if available
            try:
                from app.analysis.embeddings import embedding_model
                if embedding_model._initialized and embedding_model.index:
                    logger.info("\nVector index statistics:")
                    logger.info(f"  Total vectors: {embedding_model.index.ntotal}")
                    logger.info(f"  Vector dimension: {embedding_model.vector_dimension}")
            except Exception as e:
                logger.warning(f"Could not get vector index stats: {str(e)}")
                
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Error showing system stats: {str(e)}")
        sys.exit(1)

def main():
    """Main entry point"""
    parser = argparse.ArgumentParser(description="MCP Administrative Utility")
    subparsers = parser.add_subparsers(dest="command", help="Command to run")
    
    # Migrations
    migrate_parser = subparsers.add_parser("migrate", help="Run database migrations")
    
    # Cache management
    cache_parser = subparsers.add_parser("cache", help="Cache management")
    cache_parser.add_argument("--clear", action="store_true", help="Clear the Redis cache")
    
    # Vector index
    vector_parser = subparsers.add_parser("vector", help="Vector index management")
    vector_parser.add_argument("--regenerate", action="store_true", help="Regenerate the vector search index")
    
    # System statistics
    stats_parser = subparsers.add_parser("stats", help="Show system statistics")
    
    args = parser.parse_args()
    
    # Set up the environment
    setup_environment()
    
    # Run the requested command
    if args.command == "migrate":
        run_migrations()
    elif args.command == "cache" and args.clear:
        clear_cache()
    elif args.command == "vector" and args.regenerate:
        regenerate_vector_index()
    elif args.command == "stats":
        show_system_stats()
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
