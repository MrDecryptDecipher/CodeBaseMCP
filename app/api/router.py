from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query, Path
from fastapi.responses import JSONResponse
from typing import List, Dict, Optional, Any
from pydantic import BaseModel, Field
import os
import logging
import time
from datetime import datetime
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.models import Project, File, IndexingTask, FileWatcherEvent, FileType, SearchResultModel
from app.tasks.indexer_tasks import index_project
from app.tasks.analysis_tasks import analyze_all_projects
from app.api.search import search_code
from app.cache.redis_cache import redis_cache
from app.config.settings import settings

# Configure logging
logger = logging.getLogger(__name__)

# Create API router
router = APIRouter(prefix=settings.API_V1_STR)

# API Models
class IndexProjectRequest(BaseModel):
    project_path: Optional[str] = None  # If None, index all projects
    force_reindex: bool = False

class IndexProjectResponse(BaseModel):
    status: str
    message: str
    task_id: Optional[str] = None
    indexed_projects: List[str] = []

class FileContentRequest(BaseModel):
    file_path: str = Field(..., example="/path/to/file.py")
    with_metadata: bool = False

class FileContentResponse(BaseModel):
    content: str
    language: Optional[str] = None
    project_name: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None

class SearchRequest(BaseModel):
    query: str = Field(..., example="function get_user")
    projects: Optional[List[str]] = None  # If None, search all projects
    file_extensions: Optional[List[str]] = None
    max_results: int = 20
    include_content: bool = False
    search_type: str = "text"  # text, semantic, regex, symbol

class SearchResponse(BaseModel):
    results: List[SearchResultModel]
    total_count: int
    query_time_ms: float

class ProjectStructureRequest(BaseModel):
    project_name: str = Field(..., example="project1")
    include_content: bool = False
    max_depth: int = 10

class ProjectStructureResponse(BaseModel):
    structure: Dict[str, Any]
    project_name: str

class ProjectDependenciesRequest(BaseModel):
    project_name: str = Field(..., example="project1")
    include_external: bool = True
    include_internal: bool = True

class ProjectDependenciesResponse(BaseModel):
    dependencies: Dict[str, Any]
    project_name: str

class ProjectStatsResponse(BaseModel):
    name: str
    path: str
    file_count: int
    line_count: int
    size_bytes: int
    languages: Dict[str, int]
    last_indexed: Optional[datetime] = None
    last_modified: Optional[datetime] = None

class SingleProjectResponse(BaseModel):
    project: ProjectStatsResponse

class MultiProjectResponse(BaseModel):
    projects: List[ProjectStatsResponse]

# Routes
@router.get("/health", tags=["health"])
async def health_check():
    """Health check endpoint"""
    return {"status": "healthy", "version": "1.0.0"}

@router.post("/index", response_model=IndexProjectResponse, tags=["indexing"])
async def index_projects(
    request: IndexProjectRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """
    Index a specific project or all projects
    
    If project_path is provided, only that project will be indexed.
    If project_path is None, all projects in the base directory will be indexed.
    
    Setting force_reindex to True will reindex all files regardless of modification time.
    """
    if request.project_path:
        # Check if the project exists
        project_path = os.path.join(settings.PROJECTS_BASE_DIR, request.project_path)
        if os.path.isabs(request.project_path):
            project_path = request.project_path
            
        if not os.path.exists(project_path):
            raise HTTPException(status_code=404, detail=f"Project path not found: {project_path}")
        
        # Get or create the project
        project = db.query(Project).filter(Project.path == project_path).first()
        if not project:
            project_name = os.path.basename(project_path)
            project = Project(
                name=project_name,
                path=project_path,
                description=f"Project at {project_path}",
                created_at=datetime.utcnow(),
                last_indexed=datetime.utcnow(),
                last_modified=datetime.utcnow()
            )
            db.add(project)
            db.commit()
        
        # Schedule the indexing task
        task = index_project.delay(project.id, request.force_reindex)
        
        return IndexProjectResponse(
            status="scheduled",
            message=f"Indexing of project {project.name} has been scheduled",
            task_id=task.id,
            indexed_projects=[project.name]
        )
    else:
        # Index all projects
        indexed_projects = []
        
        # Get all directories in the projects base dir
        for item in os.listdir(settings.PROJECTS_BASE_DIR):
            dir_path = os.path.join(settings.PROJECTS_BASE_DIR, item)
            if os.path.isdir(dir_path) and not item.startswith('.'):
                # Get or create the project
                project = db.query(Project).filter(Project.path == dir_path).first()
                if not project:
                    project = Project(
                        name=item,
                        path=dir_path,
                        description=f"Project at {dir_path}",
                        created_at=datetime.utcnow(),
                        last_indexed=datetime.utcnow(),
                        last_modified=datetime.utcnow()
                    )
                    db.add(project)
                    db.commit()
                
                # Schedule the indexing task
                index_project.delay(project.id, request.force_reindex)
                indexed_projects.append(project.name)
        
        # Schedule analysis task
        analyze_all_projects.delay()
        
        return IndexProjectResponse(
            status="scheduled",
            message=f"Indexing of {len(indexed_projects)} projects has been scheduled",
            indexed_projects=indexed_projects
        )

@router.get("/projects", response_model=MultiProjectResponse, tags=["projects"])
@redis_cache.cached(ttl=300)  # Cache for 5 minutes
async def get_all_projects(db: Session = Depends(get_db)):
    """Get a list of all indexed projects with statistics"""
    projects = db.query(Project).all()
    
    # Get language statistics for each project
    project_responses = []
    for project in projects:
        # Get language statistics
        language_query = """
            SELECT language, COUNT(*) as count
            FROM files
            WHERE project_id = :project_id AND language IS NOT NULL
            GROUP BY language
        """
        language_results = db.execute(language_query, {"project_id": project.id})
        languages = {row[0]: row[1] for row in language_results}
        
        project_responses.append(
            ProjectStatsResponse(
                name=project.name,
                path=project.path,
                file_count=project.file_count,
                line_count=project.line_count,
                size_bytes=project.size_bytes,
                languages=languages,
                last_indexed=project.last_indexed,
                last_modified=project.last_modified
            )
        )
    
    return MultiProjectResponse(projects=project_responses)

@router.get("/projects/{project_name}", response_model=SingleProjectResponse, tags=["projects"])
@redis_cache.cached(ttl=300)  # Cache for 5 minutes
async def get_project(
    project_name: str = Path(..., description="Name of the project"),
    db: Session = Depends(get_db)
):
    """Get details for a specific project"""
    project = db.query(Project).filter(Project.name == project_name).first()
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_name}")
    
    # Get language statistics
    language_query = """
        SELECT language, COUNT(*) as count
        FROM files
        WHERE project_id = :project_id AND language IS NOT NULL
        GROUP BY language
    """
    language_results = db.execute(language_query, {"project_id": project.id})
    languages = {row[0]: row[1] for row in language_results}
    
    return SingleProjectResponse(
        project=ProjectStatsResponse(
            name=project.name,
            path=project.path,
            file_count=project.file_count,
            line_count=project.line_count,
            size_bytes=project.size_bytes,
            languages=languages,
            last_indexed=project.last_indexed,
            last_modified=project.last_modified
        )
    )

@router.post("/file/content", response_model=FileContentResponse, tags=["files"])
async def get_file_content(
    request: FileContentRequest,
    db: Session = Depends(get_db)
):
    """Get the content of a specific file"""
    file_path = request.file_path
    
    # Check if file exists
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail=f"File not found: {file_path}")
    
    # Check if file is in database
    file_entity = db.query(File).filter(File.path == file_path).first()
    
    if file_entity and file_entity.content and file_entity.content.content:
        # Return content from database
        content = file_entity.content.content
        language = file_entity.language
        project = db.query(Project).filter(Project.id == file_entity.project_id).first()
        project_name = project.name if project else None
        
        metadata = None
        if request.with_metadata:
            # Get file metadata
            metadata = {
                "size_bytes": file_entity.size_bytes,
                "line_count": file_entity.line_count,
                "last_modified": file_entity.last_modified.isoformat() if file_entity.last_modified else None,
                "extension": file_entity.extension,
                "type": file_entity.type.value if file_entity.type else None,
                "path": file_entity.path,
                "relative_path": file_entity.relative_path
            }
            
            # Get code symbols if available
            if file_entity.symbols:
                metadata["symbols"] = [
                    {
                        "name": symbol.name,
                        "type": symbol.type.value,
                        "line_start": symbol.line_start,
                        "line_end": symbol.line_end
                    }
                    for symbol in file_entity.symbols
                ]
    else:
        # Read file directly
        try:
            with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Error reading file: {str(e)}")
        
        # Determine language from extension
        extension = os.path.splitext(file_path)[1].lower()
        language_map = {
            '.py': 'python',
            '.js': 'javascript',
            '.ts': 'typescript',
            '.java': 'java',
            '.c': 'c',
            '.cpp': 'cpp',
            '.h': 'c',
            '.cs': 'csharp',
            '.go': 'go',
            '.html': 'html',
            '.css': 'css',
            '.json': 'json',
            '.md': 'markdown',
            '.txt': 'text'
        }
        language = language_map.get(extension, 'text')
        
        # Determine project
        project_name = None
        for project in db.query(Project).all():
            if file_path.startswith(project.path):
                project_name = project.name
                break
        
        metadata = {
            "size_bytes": os.path.getsize(file_path),
            "path": file_path
        } if request.with_metadata else None
    
    return FileContentResponse(
        content=content,
        language=language,
        project_name=project_name,
        metadata=metadata
    )

@router.post("/search", response_model=SearchResponse, tags=["search"])
async def perform_search(
    request: SearchRequest,
    db: Session = Depends(get_db)
):
    """
    Search for code or text across projects
    
    Search types:
    - text: Basic text search
    - semantic: Semantic search using embeddings
    - regex: Regular expression search
    - symbol: Search for code symbols (classes, functions, etc.)
    """
    start_time = time.time()
    
    # Get project IDs if specified
    project_ids = None
    if request.projects:
        projects = db.query(Project).filter(Project.name.in_(request.projects)).all()
        if not projects:
            return SearchResponse(results=[], total_count=0, query_time_ms=0)
        project_ids = [p.id for p in projects]
    
    # Perform the search
    results, total_count = search_code(
        db=db,
        query=request.query,
        project_ids=project_ids,
        file_extensions=request.file_extensions,
        max_results=request.max_results,
        include_content=request.include_content,
        search_type=request.search_type
    )
    
    query_time_ms = (time.time() - start_time) * 1000
    
    return SearchResponse(
        results=results,
        total_count=total_count,
        query_time_ms=query_time_ms
    )

@router.post("/project/structure", response_model=ProjectStructureResponse, tags=["projects"])
@redis_cache.cached(ttl=600)  # Cache for 10 minutes
async def get_project_structure(
    request: ProjectStructureRequest,
    db: Session = Depends(get_db)
):
    """Get the directory structure of a project"""
    project = db.query(Project).filter(Project.name == request.project_name).first()
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {request.project_name}")
    
    # Get file structure from database
    structure = build_project_structure(
        db=db,
        project=project,
        include_content=request.include_content,
        max_depth=request.max_depth
    )
    
    return ProjectStructureResponse(
        structure=structure,
        project_name=project.name
    )

@router.post("/project/dependencies", response_model=ProjectDependenciesResponse, tags=["projects"])
@redis_cache.cached(ttl=600)  # Cache for 10 minutes
async def get_project_dependencies(
    request: ProjectDependenciesRequest,
    db: Session = Depends(get_db)
):
    """Get the dependencies of a project"""
    project = db.query(Project).filter(Project.name == request.project_name).first()
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {request.project_name}")
    
    # Get dependencies
    dependencies = extract_project_dependencies(
        db=db,
        project=project,
        include_external=request.include_external,
        include_internal=request.include_internal
    )
    
    return ProjectDependenciesResponse(
        dependencies=dependencies,
        project_name=project.name
    )

# Helper functions
def build_project_structure(db, project, include_content=False, max_depth=10):
    """Build a hierarchical structure of the project files"""
    # Start with the project root
    structure = {
        "name": project.name,
        "path": project.path,
        "type": "directory",
        "children": {}
    }
    
    # Get all files for the project
    files = db.query(File).filter(File.project_id == project.id).all()
    
    # Build the structure
    for file in files:
        # Get the path relative to the project root
        rel_path = file.relative_path
        if not rel_path:
            continue
        
        # Split the path into parts
        parts = rel_path.split(os.sep)
        
        # Skip if too deep
        if len(parts) > max_depth:
            continue
        
        # Traverse the structure to find the right place
        current = structure["children"]
        for i, part in enumerate(parts[:-1]):
            if part not in current:
                current[part] = {
                    "name": part,
                    "path": os.path.join(project.path, *parts[:i+1]),
                    "type": "directory",
                    "children": {}
                }
            current = current[part]["children"]
        
        # Add the file
        file_name = parts[-1]
        file_data = {
            "name": file_name,
            "path": file.path,
            "type": "file",
            "size": file.size_bytes,
            "language": file.language
        }
        
        # Add content if requested
        if include_content and file.content and file.content.content:
            if file.size_bytes < 10000:  # Limit to small files
                file_data["content"] = file.content.content
        
        current[file_name] = file_data
    
    # Convert nested dictionaries to lists for JSON serialization
    def dict_to_list(node):
        if node["type"] == "directory" and "children" in node:
            children = []
            for name, child in node["children"].items():
                children.append(dict_to_list(child))
            node["children"] = sorted(children, key=lambda x: (x["type"] != "directory", x["name"]))
        return node
    
    return dict_to_list(structure)

def extract_project_dependencies(db, project, include_external=True, include_internal=True):
    """Extract project dependencies"""
    dependencies = {
        "internal": {},
        "external": {}
    }
    
    if not include_external and not include_internal:
        return dependencies
    
    # Get all dependencies for the project
    dependency_query = """
        SELECT d.external_package, d.import_path, f.path as source_file, df.path as target_file,
               f.language, COUNT(*) as count
        FROM dependencies d
        JOIN files f ON d.file_id = f.id
        LEFT JOIN files df ON d.depends_on_file_id = df.id
        WHERE d.project_id = :project_id
        GROUP BY d.external_package, d.import_path, f.path, df.path, f.language
    """
    
    results = db.execute(dependency_query, {"project_id": project.id})
    
    for row in results:
        external_package = row[0]
        import_path = row[1]
        source_file = row[2]
        target_file = row[3]
        language = row[4]
        count = row[5]
        
        # External dependency
        if external_package and include_external:
            if external_package not in dependencies["external"]:
                dependencies["external"][external_package] = {
                    "import_paths": [],
                    "count": 0,
                    "languages": {}
                }
            
            # Add import path
            if import_path and import_path not in dependencies["external"][external_package]["import_paths"]:
                dependencies["external"][external_package]["import_paths"].append(import_path)
            
            # Update count
            dependencies["external"][external_package]["count"] += count
            
            # Update language counts
            if language:
                if language not in dependencies["external"][external_package]["languages"]:
                    dependencies["external"][external_package]["languages"][language] = 0
                dependencies["external"][external_package]["languages"][language] += count
        
        # Internal dependency (file-to-file)
        if target_file and include_internal:
            rel_source = os.path.relpath(source_file, project.path)
            rel_target = os.path.relpath(target_file, project.path)
            
            if rel_source not in dependencies["internal"]:
                dependencies["internal"][rel_source] = []
            
            if rel_target not in dependencies["internal"][rel_source]:
                dependencies["internal"][rel_source].append(rel_target)
    
    return dependencies
