import re
import time
import logging
from typing import List, Dict, Tuple, Optional, Any
from sqlalchemy import or_, and_, func, text
from sqlalchemy.orm import Session

from app.core.models import File, FileContent, Project, CodeSymbol, SearchResultModel
from app.analysis.embeddings import embedding_model
from app.config.settings import settings
from app.cache.redis_cache import redis_cache

# Configure logging
logger = logging.getLogger(__name__)

def search_code(
    db: Session,
    query: str,
    project_ids: Optional[List[int]] = None,
    file_extensions: Optional[List[str]] = None,
    max_results: int = 20,
    include_content: bool = False,
    search_type: str = "text"
) -> Tuple[List[SearchResultModel], int]:
    """
    Search for code or text across projects
    
    Args:
        db: Database session
        query: Search query
        project_ids: Optional list of project IDs to search
        file_extensions: Optional list of file extensions to filter by
        max_results: Maximum number of results to return
        include_content: Whether to include the full content of matching files
        search_type: Type of search (text, semantic, regex, symbol)
        
    Returns:
        Tuple containing (search results, total count)
    """
    # Check if cached
    cache_key = f"search:{search_type}:{query}:{project_ids}:{file_extensions}:{max_results}:{include_content}"
    cached_result = redis_cache.get(cache_key)
    if cached_result:
        return cached_result
    
    if search_type == "semantic" and settings.ENABLE_VECTOR_SEARCH:
        results, total_count = semantic_search(
            db, query, project_ids, file_extensions, max_results, include_content
        )
    elif search_type == "regex":
        results, total_count = regex_search(
            db, query, project_ids, file_extensions, max_results, include_content
        )
    elif search_type == "symbol":
        results, total_count = symbol_search(
            db, query, project_ids, file_extensions, max_results, include_content
        )
    else:
        # Default to text search
        results, total_count = text_search(
            db, query, project_ids, file_extensions, max_results, include_content
        )
    
    # Cache the results
    redis_cache.set(cache_key, (results, total_count), ttl=300)  # Cache for 5 minutes
    
    return results, total_count

def text_search(
    db: Session,
    query: str,
    project_ids: Optional[List[int]] = None,
    file_extensions: Optional[List[str]] = None,
    max_results: int = 20,
    include_content: bool = False
) -> Tuple[List[SearchResultModel], int]:
    """Perform a text search using SQL LIKE"""
    logger.info(f"Performing text search for: {query}")
    
    # Build the base query
    base_query = db.query(File, FileContent, Project).\
        join(FileContent, File.id == FileContent.file_id).\
        join(Project, File.project_id == Project.id).\
        filter(File.type == 'TEXT')
    
    # Filter by project if specified
    if project_ids:
        base_query = base_query.filter(File.project_id.in_(project_ids))
    
    # Filter by file extension if specified
    if file_extensions:
        extensions = [ext.lstrip('.').lower() for ext in file_extensions]
        base_query = base_query.filter(func.lower(File.extension).in_(extensions))
    
    # Add the LIKE clause for the search
    like_pattern = f"%{query}%"
    filtered_query = base_query.filter(FileContent.content.like(like_pattern))
    
    # Get total count
    total_count = filtered_query.count()
    
    # Get results with limit
    results = filtered_query.limit(max_results).all()
    
    # Process results
    search_results = []
    for file, content, project in results:
        # Find the matching lines
        file_content = content.content if content else ""
        if not file_content:
            continue
        
        lines = file_content.splitlines()
        matches = []
        
        for i, line in enumerate(lines):
            if query.lower() in line.lower():
                # Create a snippet with some context
                line_number = i + 1
                snippet = line.strip()
                
                # Add to matches
                matches.append({
                    'line_number': line_number,
                    'snippet': snippet
                })
        
        # Add each match as a separate result
        for match in matches:
            # Include code context if requested
            code_context = None
            if include_content:
                context_start = max(0, match['line_number'] - 5)
                context_end = min(len(lines), match['line_number'] + 5)
                code_context = "\n".join(lines[context_start:context_end])
            
            result = SearchResultModel(
                file_path=file.path,
                project_name=project.name,
                line_number=match['line_number'],
                snippet=match['snippet'],
                score=1.0,  # All exact matches have the same score
                language=file.language,
                code_context=code_context,
                match_type="text"
            )
            search_results.append(result)
            
            # Stop if we've reached the maximum number of results
            if len(search_results) >= max_results:
                break
        
        if len(search_results) >= max_results:
            break
    
    return search_results, total_count

def semantic_search(
    db: Session,
    query: str,
    project_ids: Optional[List[int]] = None,
    file_extensions: Optional[List[str]] = None,
    max_results: int = 20,
    include_content: bool = False
) -> Tuple[List[SearchResultModel], int]:
    """Perform a semantic search using vector embeddings"""
    logger.info(f"Performing semantic search for: {query}")
    
    # Check if semantic search is enabled
    if not settings.ENABLE_VECTOR_SEARCH:
        logger.warning("Semantic search is disabled, falling back to text search")
        return text_search(db, query, project_ids, file_extensions, max_results, include_content)
    
    # Search for similar code using embeddings
    similar_files = embedding_model.search(query, k=max_results * 2)  # Get more results than needed for filtering
    
    if not similar_files:
        return [], 0
    
    # Get the file IDs
    file_ids = [file_id for file_id, _ in similar_files]
    
    # Get the file objects
    files_query = db.query(File, Project).\
        join(Project, File.project_id == Project.id).\
        filter(File.id.in_(file_ids))
    
    # Filter by project if specified
    if project_ids:
        files_query = files_query.filter(File.project_id.in_(project_ids))
    
    # Filter by file extension if specified
    if file_extensions:
        extensions = [ext.lstrip('.').lower() for ext in file_extensions]
        files_query = files_query.filter(func.lower(File.extension).in_(extensions))
    
    # Get the files
    file_objects = {file.id: (file, project) for file, project in files_query.all()}
    
    # Create search results
    search_results = []
    for file_id, score in similar_files:
        if file_id in file_objects:
            file, project = file_objects[file_id]
            
            # Get file content for extracting context
            content = None
            if include_content:
                content_obj = db.query(FileContent).filter(FileContent.file_id == file_id).first()
                if content_obj:
                    content = content_obj.content
            
            # Find best matching section if content is available
            snippet = f"Semantic match in {file.filename}"
            code_context = None
            
            if content:
                # Simple approach: use a sliding window to find the best matching chunk
                lines = content.splitlines()
                best_score = -1
                best_chunk = ""
                
                # Create chunks of ~5 lines
                for i in range(0, len(lines), 5):
                    chunk = "\n".join(lines[i:i+5])
                    if not chunk.strip():
                        continue
                    
                    # Compute similarity with query
                    chunk_embedding = embedding_model.embed_code(chunk)
                    query_embedding = embedding_model.embed_code(query)
                    similarity = chunk_embedding.dot(query_embedding)
                    
                    if similarity > best_score:
                        best_score = similarity
                        best_chunk = chunk
                        line_number = i + 1
                
                if best_chunk:
                    snippet = best_chunk.split("\n")[0][:100]  # First line as snippet
                    code_context = best_chunk
            
            result = SearchResultModel(
                file_path=file.path,
                project_name=project.name,
                line_number=1,  # Hard to determine exact line for semantic search
                snippet=snippet,
                score=float(score),
                language=file.language,
                code_context=code_context,
                match_type="semantic"
            )
            search_results.append(result)
    
    return search_results[:max_results], len(similar_files)

def regex_search(
    db: Session,
    query: str,
    project_ids: Optional[List[int]] = None,
    file_extensions: Optional[List[str]] = None,
    max_results: int = 20,
    include_content: bool = False
) -> Tuple[List[SearchResultModel], int]:
    """Perform a regex search"""
    logger.info(f"Performing regex search for: {query}")
    
    try:
        # Compile the regex pattern
        pattern = re.compile(query, re.IGNORECASE)
    except re.error:
        logger.error(f"Invalid regex pattern: {query}")
        return [], 0
    
    # Build the base query
    base_query = db.query(File, FileContent, Project).\
        join(FileContent, File.id == FileContent.file_id).\
        join(Project, File.project_id == Project.id).\
        filter(File.type == 'TEXT')
    
    # Filter by project if specified
    if project_ids:
        base_query = base_query.filter(File.project_id.in_(project_ids))
    
    # Filter by file extension if specified
    if file_extensions:
        extensions = [ext.lstrip('.').lower() for ext in file_extensions]
        base_query = base_query.filter(func.lower(File.extension).in_(extensions))
    
    # We need to fetch all results and filter in Python since SQLite doesn't support regex
    results = base_query.all()
    
    # Process results
    search_results = []
    total_count = 0
    
    for file, content, project in results:
        file_content = content.content if content else ""
        if not file_content:
            continue
        
        lines = file_content.splitlines()
        matches = []
        
        for i, line in enumerate(lines):
            for match in pattern.finditer(line):
                total_count += 1
                
                # Create a snippet with some context
                start_pos = max(0, match.start() - 20)
                end_pos = min(len(line), match.end() + 20)
                snippet = line[start_pos:end_pos]
                
                if start_pos > 0:
                    snippet = "..." + snippet
                if end_pos < len(line):
                    snippet = snippet + "..."
                
                matches.append({
                    'line_number': i + 1,
                    'snippet': snippet,
                    'match': match.group(0)
                })
        
        # Add each match as a separate result
        for match in matches:
            # Include code context if requested
            code_context = None
            if include_content:
                context_start = max(0, match['line_number'] - 3)
                context_end = min(len(lines), match['line_number'] + 3)
                code_context = "\n".join(lines[context_start:context_end])
            
            result = SearchResultModel(
                file_path=file.path,
                project_name=project.name,
                line_number=match['line_number'],
                snippet=match['snippet'],
                score=1.0,
                language=file.language,
                code_context=code_context,
                match_type="regex"
            )
            search_results.append(result)
            
            # Stop if we've reached the maximum number of results
            if len(search_results) >= max_results:
                break
        
        if len(search_results) >= max_results:
            break
    
    return search_results, total_count

def symbol_search(
    db: Session,
    query: str,
    project_ids: Optional[List[int]] = None,
    file_extensions: Optional[List[str]] = None,
    max_results: int = 20,
    include_content: bool = False
) -> Tuple[List[SearchResultModel], int]:
    """Search for code symbols (classes, functions, variables, etc.)"""
    logger.info(f"Performing symbol search for: {query}")
    
    # Build the base query
    base_query = db.query(CodeSymbol, File, Project).\
        join(File, CodeSymbol.file_id == File.id).\
        join(Project, File.project_id == Project.id)
    
    # Filter by project if specified
    if project_ids:
        base_query = base_query.filter(File.project_id.in_(project_ids))
    
    # Filter by file extension if specified
    if file_extensions:
        extensions = [ext.lstrip('.').lower() for ext in file_extensions]
        base_query = base_query.filter(func.lower(File.extension).in_(extensions))
    
    # Filter by symbol name
    filtered_query = base_query.filter(
        or_(
            CodeSymbol.name.ilike(f"%{query}%"),
            CodeSymbol.qualified_name.ilike(f"%{query}%")
        )
    )
    
    # Get total count
    total_count = filtered_query.count()
    
    # Get results with limit
    results = filtered_query.limit(max_results).all()
    
    # Process results
    search_results = []
    
    for symbol, file, project in results:
        # Get file content if requested
        code_context = None
        if include_content and symbol.line_start and symbol.line_end:
            content_obj = db.query(FileContent).filter(FileContent.file_id == file.id).first()
            if content_obj and content_obj.content:
                lines = content_obj.content.splitlines()
                if symbol.line_start <= len(lines):
                    # Get lines for the symbol
                    start_line = max(0, symbol.line_start - 1)
                    end_line = min(len(lines), symbol.line_end)
                    code_context = "\n".join(lines[start_line:end_line])
        
        # Create snippet from symbol info
        symbol_type = symbol.type.value if symbol.type else "symbol"
        snippet = f"{symbol_type} {symbol.name}"
        if symbol.signature:
            snippet = symbol.signature
        
        result = SearchResultModel(
            file_path=file.path,
            project_name=project.name,
            line_number=symbol.line_start,
            snippet=snippet,
            score=1.0,
            language=file.language,
            symbol_name=symbol.qualified_name,
            code_context=code_context,
            match_type="symbol"
        )
        search_results.append(result)
    
    return search_results, total_count
