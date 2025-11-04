import os
import re
import time
from typing import List, Dict, Tuple, Optional, Any
from pygments.lexers import get_lexer_for_filename, guess_lexer_for_filename
from pygments.util import ClassNotFound
import fnmatch
from sqlalchemy.orm import Session
import logging

from app.models import Project, File, FileContent, SearchResult

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def get_file_content(file_path: str) -> Tuple[str, str]:
    """
    Get the content of a file and determine its language
    
    Args:
        file_path: Path to the file
        
    Returns:
        Tuple containing (content, language)
    """
    try:
        with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()
    except Exception as e:
        logger.error(f"Error reading file {file_path}: {str(e)}")
        return "", "plain"
    
    # Determine the language
    try:
        lexer = get_lexer_for_filename(file_path)
        language = lexer.name.lower()
    except ClassNotFound:
        try:
            lexer = guess_lexer_for_filename(file_path, content)
            language = lexer.name.lower()
        except ClassNotFound:
            language = "plain"
    
    return content, language

def search_code(
    query: str,
    projects: List[str],
    file_extensions: Optional[List[str]] = None,
    max_results: int = 20,
    db: Session = None
) -> Tuple[List[SearchResult], int]:
    """
    Search for code or text across projects
    
    Args:
        query: Search query
        projects: List of project names to search in
        file_extensions: Optional list of file extensions to filter by
        max_results: Maximum number of results to return
        db: Database session
        
    Returns:
        Tuple containing (list of search results, total count)
    """
    results = []
    total_count = 0
    
    # Get project IDs
    project_map = {p.name: p for p in db.query(Project).filter(Project.name.in_(projects)).all()}
    if not project_map:
        return [], 0
    
    # Build the query
    file_query = db.query(File).filter(File.project_id.in_([p.id for p in project_map.values()]))
    
    # Filter by extensions if provided
    if file_extensions:
        file_query = file_query.filter(File.extension.in_([ext.lstrip('.') for ext in file_extensions]))
    
    # Get files with their content
    files = file_query.all()
    
    # Simple text search implementation
    for file in files:
        if not file.content or not file.content.content:
            continue
        
        # Get content and search for the query
        content = file.content.content
        matches = []
        
        # Perform case-insensitive search
        pattern = re.compile(re.escape(query), re.IGNORECASE)
        for i, line in enumerate(content.splitlines()):
            for match in pattern.finditer(line):
                total_count += 1
                
                # Create a snippet with some context
                start_pos = max(0, match.start() - 40)
                end_pos = min(len(line), match.end() + 40)
                snippet = "..." + line[start_pos:end_pos] + "..." if start_pos > 0 or end_pos < len(line) else line
                
                # Highlight the match
                match_start = max(0, match.start() - start_pos)
                match_end = match_start + len(query)
                
                matches.append({
                    'line_number': i + 1,
                    'snippet': snippet,
                    'score': 1.0  # All exact matches have the same score for now
                })
        
        # Add all matches for this file
        for match in matches:
            results.append(SearchResult(
                file_path=file.path,
                project_name=project_map[db.query(Project).get(file.project_id).name].name,
                line_number=match['line_number'],
                snippet=match['snippet'],
                score=match['score'],
                language=file.language
            ))
            
            # Stop once we've reached the maximum number of results
            if len(results) >= max_results:
                break
                
        if len(results) >= max_results:
            break
    
    return results, total_count

def get_project_structure(
    project_path: str,
    include_content: bool = False,
    max_depth: int = 10,
    ignore_patterns: List[str] = None
) -> Dict:
    """
    Get the directory structure of a project
    
    Args:
        project_path: Path to the project
        include_content: Whether to include file contents
        max_depth: Maximum directory depth to traverse
        ignore_patterns: Patterns of files to ignore
        
    Returns:
        Dictionary representing the directory structure
    """
    if ignore_patterns is None:
        ignore_patterns = [
            "__pycache__", "*.pyc", "*.pyo", "*.pyd", ".git", ".svn", ".hg",
            "node_modules", "venv", "env", ".env", ".vscode", ".idea"
        ]
    
    result = {"name": os.path.basename(project_path), "type": "directory", "children": []}
    
    def should_ignore(path):
        relative_path = os.path.relpath(path, project_path)
        name = os.path.basename(path)
        for pattern in ignore_patterns:
            if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(relative_path, pattern):
                return True
        return False
    
    def get_structure(directory, structure, current_depth=0):
        if current_depth > max_depth:
            return
        
        try:
            for item in os.listdir(directory):
                path = os.path.join(directory, item)
                
                if should_ignore(path):
                    continue
                
                if os.path.isdir(path):
                    dir_structure = {"name": item, "type": "directory", "children": []}
                    structure["children"].append(dir_structure)
                    get_structure(path, dir_structure, current_depth + 1)
                else:
                    file_info = {"name": item, "type": "file", "size": os.path.getsize(path)}
                    
                    # Determine language by extension
                    try:
                        extension = os.path.splitext(item)[1].lower()
                        if extension:
                            file_info["extension"] = extension[1:]  # Remove the dot
                    except:
                        pass
                    
                    # Include content if requested and the file is small enough
                    if include_content and os.path.getsize(path) < 100 * 1024:  # 100KB limit
                        try:
                            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                                file_info["content"] = f.read()
                        except Exception as e:
                            logger.warning(f"Could not read content of {path}: {str(e)}")
                    
                    structure["children"].append(file_info)
        except Exception as e:
            logger.error(f"Error processing directory {directory}: {str(e)}")
    
    get_structure(project_path, result)
    return result
