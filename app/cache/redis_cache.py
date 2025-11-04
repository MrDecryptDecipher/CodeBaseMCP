import json
import redis
import logging
import pickle
import hashlib
import time
from typing import Any, Dict, Optional, List, Union, Tuple
from functools import wraps

from app.config.settings import settings

# Configure logging
logger = logging.getLogger(__name__)

class RedisCache:
    """Redis-based caching for fast response times"""
    
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(RedisCache, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        self.enabled = settings.CACHE_ENABLED
        self.default_ttl = settings.CACHE_TTL
        self.redis_url = settings.REDIS_URL
        self.client = None
        self.lru_cache = {}  # Memory cache for when Redis is not available
        
        # Connect to Redis if enabled
        if self.enabled:
            self._connect()
        
        self._initialized = True
    
    def _connect(self):
        """Connect to Redis"""
        try:
            self.client = redis.from_url(self.redis_url)
            self.client.ping()  # Test connection
            logger.info(f"Connected to Redis cache at {self.redis_url}")
        except Exception as e:
            logger.warning(f"Could not connect to Redis: {str(e)}. Using in-memory cache.")
            self.client = None
    
    def get(self, key: str) -> Optional[Any]:
        """Get a value from the cache"""
        if not self.enabled:
            return None
        
        # Create a prefixed key
        prefixed_key = f"mcp:{key}"
        
        try:
            if self.client:
                # Try to get from Redis
                data = self.client.get(prefixed_key)
                if data:
                    return pickle.loads(data)
            else:
                # Fall back to in-memory cache
                if prefixed_key in self.lru_cache:
                    entry = self.lru_cache[prefixed_key]
                    if entry["expires"] > time.time():
                        return entry["value"]
                    else:
                        # Expired, remove it
                        del self.lru_cache[prefixed_key]
        except Exception as e:
            logger.error(f"Error accessing cache for key '{key}': {str(e)}")
        
        return None
    
    def set(self, key: str, value: Any, ttl: int = None) -> bool:
        """Set a value in the cache"""
        if not self.enabled:
            return False
        
        if ttl is None:
            ttl = self.default_ttl
        
        # Create a prefixed key
        prefixed_key = f"mcp:{key}"
        
        try:
            # Serialize the value
            serialized = pickle.dumps(value)
            
            if self.client:
                # Store in Redis
                self.client.setex(prefixed_key, ttl, serialized)
            else:
                # Store in in-memory cache
                self.lru_cache[prefixed_key] = {
                    "value": value,
                    "expires": time.time() + ttl
                }
                
                # Keep the in-memory cache bounded
                if len(self.lru_cache) > 1000:
                    # Remove oldest or expired entries
                    now = time.time()
                    expired_keys = [k for k, v in self.lru_cache.items() if v["expires"] < now]
                    for k in expired_keys:
                        del self.lru_cache[k]
                    
                    # If still too big, remove oldest entries
                    if len(self.lru_cache) > 950:  # With some margin
                        sorted_keys = sorted(self.lru_cache.keys(), key=lambda k: self.lru_cache[k]["expires"])
                        for k in sorted_keys[:50]:  # Remove oldest 50
                            del self.lru_cache[k]
            
            return True
        except Exception as e:
            logger.error(f"Error setting cache for key '{key}': {str(e)}")
            return False
    
    def delete(self, key: str) -> bool:
        """Delete a value from the cache"""
        if not self.enabled:
            return False
        
        # Create a prefixed key
        prefixed_key = f"mcp:{key}"
        
        try:
            if self.client:
                # Delete from Redis
                self.client.delete(prefixed_key)
            else:
                # Delete from in-memory cache
                if prefixed_key in self.lru_cache:
                    del self.lru_cache[prefixed_key]
            
            return True
        except Exception as e:
            logger.error(f"Error deleting cache for key '{key}': {str(e)}")
            return False
    
    def clear_pattern(self, pattern: str) -> int:
        """Clear all keys matching a pattern"""
        if not self.enabled:
            return 0
        
        # Create a prefixed pattern
        prefixed_pattern = f"mcp:{pattern}"
        
        try:
            count = 0
            if self.client:
                # Get matching keys
                keys = self.client.keys(prefixed_pattern)
                if keys:
                    # Delete them
                    count = self.client.delete(*keys)
            else:
                # For in-memory cache, use a simple pattern matching
                import fnmatch
                keys_to_delete = [k for k in self.lru_cache.keys() if fnmatch.fnmatch(k, prefixed_pattern)]
                for k in keys_to_delete:
                    del self.lru_cache[k]
                count = len(keys_to_delete)
            
            return count
        except Exception as e:
            logger.error(f"Error clearing cache for pattern '{pattern}': {str(e)}")
            return 0
    
    def clear_all(self) -> bool:
        """Clear all cache entries"""
        if not self.enabled:
            return False
        
        try:
            if self.client:
                # Clear all keys with the mcp prefix
                keys = self.client.keys("mcp:*")
                if keys:
                    self.client.delete(*keys)
            else:
                # Clear in-memory cache
                self.lru_cache.clear()
            
            return True
        except Exception as e:
            logger.error(f"Error clearing all cache: {str(e)}")
            return False
    
    def cache_key(self, *args, **kwargs) -> str:
        """Generate a cache key from arguments"""
        key_parts = [str(arg) for arg in args]
        key_parts.extend([f"{k}={v}" for k, v in sorted(kwargs.items())])
        key_str = ":".join(key_parts)
        
        # Use a hash for potentially long keys
        if len(key_str) > 100:
            return hashlib.md5(key_str.encode()).hexdigest()
        return key_str
    
    def cached(self, ttl: int = None):
        """Decorator for caching function results"""
        def decorator(func):
            @wraps(func)
            def wrapper(*args, **kwargs):
                if not self.enabled:
                    return func(*args, **kwargs)
                
                # Generate a cache key
                cache_key = f"{func.__module__}.{func.__name__}:{self.cache_key(*args, **kwargs)}"
                
                # Try to get from cache
                cached_result = self.get(cache_key)
                if cached_result is not None:
                    return cached_result
                
                # Call the function
                result = func(*args, **kwargs)
                
                # Store in cache
                self.set(cache_key, result, ttl=ttl)
                
                return result
            return wrapper
        return decorator

# Create singleton instance
redis_cache = RedisCache()
