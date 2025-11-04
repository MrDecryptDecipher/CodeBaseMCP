# Enhanced Codebase MCP (Meta Content Provider)

A powerful system that provides comprehensive and real-time insights into your codebase through advanced indexing, analysis, and search capabilities. This Meta Content Provider creates a deep understanding of your projects and exposes it through API endpoints optimized for agent interaction.

## Features

### Core Features
- **High-Performance Indexing**: Parallel, distributed indexing of all projects with Celery workers
- **Real-Time File System Monitoring**: Automatically detects and processes file changes as they happen
- **REST API**: Comprehensive endpoints for querying codebase information
- **Vector Embedding Search**: Semantic code search using ML embeddings for understanding code intent
- **Advanced Code Analysis**: Extract symbols, dependencies, and metrics for deep code understanding

### Additional Capabilities
- **Redis Caching**: High-speed response via intelligent caching
- **Abstract Syntax Tree Analysis**: Understand code structure beyond simple text search
- **Project Dependency Tracking**: Analyze relationships between files and external packages
- **Code Quality Metrics**: Calculate complexity, maintainability, and risk scores 
- **Code Symbol Extraction**: Identify classes, functions, methods, and variables with their relationships
- **Prometheus Metrics**: Monitor system performance and usage

## System Requirements

- Python 3.8+ with venv support
- Redis (recommended but optional for caching and queuing)
- 4GB+ RAM for handling large codebases
- Disk space for code indexes and vector embeddings

## Setup

### 1. Create a Virtual Environment
```bash
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

### 2. Install Dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure the Environment
```bash
cp .env.example .env
# Edit .env file to adjust settings as needed
```

### 4. Run the MCP System
For complete functionality (recommended):
```bash
./run.sh -m all
```

Or run components individually:
```bash
# API server only
./run.sh -m server

# Worker processes only
./run.sh -m worker -c 8  # With 8 concurrent workers
```

## Architecture

The Enhanced MCP consists of several integrated components:

- **API Server**: FastAPI application providing endpoints for agents
- **Celery Workers**: Distributed task processing for indexing and analysis
- **Redis Backend**: For caching, task queuing, and vector search index
- **File System Watcher**: Detects and processes real-time file changes
- **Vector Search Engine**: Enables semantic code search using ML models
- **Code Parser**: Analyzes code structure using Abstract Syntax Trees

## API Endpoints

### Core Endpoints
- `POST /api/v1/index`: Index a specific project or all projects
- `GET /api/v1/projects`: Get a list of all indexed projects with statistics
- `POST /api/v1/file/content`: Get the content of a specific file with metadata
- `POST /api/v1/search`: Search code with various search types (text, semantic, regex, symbol)
- `POST /api/v1/project/structure`: Get the directory structure of a project
- `POST /api/v1/project/dependencies`: Get the dependencies of a project

### Monitoring Endpoints
- `GET /`: Basic information about the MCP system
- `GET /metrics`: Prometheus metrics for system monitoring
- `GET /api/v1/health`: Health check endpoint

## Using the API

### Index All Projects
```bash
curl -X POST http://localhost:8000/api/v1/index -H "Content-Type: application/json" -d '{}'
```

### Search Code (Text Search)
```bash
curl -X POST http://localhost:8000/api/v1/search -H "Content-Type: application/json" -d '{
  "query": "function get_user",
  "search_type": "text",
  "projects": ["project1", "project2"], 
  "file_extensions": ["py", "js"], 
  "max_results": 20
}'
```

### Semantic Code Search
```bash
curl -X POST http://localhost:8000/api/v1/search -H "Content-Type: application/json" -d '{
  "query": "code that handles user authentication",
  "search_type": "semantic"
}'
```

### Get Project Structure
```bash
curl -X POST http://localhost:8000/api/v1/project/structure -H "Content-Type: application/json" -d '{
  "project_name": "project1", 
  "include_content": false,
  "max_depth": 5
}'
```

### Get Project Dependencies
```bash
curl -X POST http://localhost:8000/api/v1/project/dependencies -H "Content-Type: application/json" -d '{
  "project_name": "project1", 
  "include_external": true,
  "include_internal": true
}'
```

## Integrating with AI Agents

This enhanced MCP is designed to be queried by AI agents that need deep understanding of your codebase. The API provides comprehensive information for agents to:

1. **Explore Code Structure**: Navigate project hierarchies and understand relationships
2. **Search Contextually**: Find code not just by text match but by semantic meaning
3. **Analyze Dependencies**: Understand how files and components interact
4. **Extract Symbols**: Identify classes, functions, and their relationships
5. **Assess Quality**: Evaluate complexity, maintainability, and potential issues

### Example Integration (Python)

```python
import requests

MCP_URL = "http://localhost:8000/api/v1"

def query_mcp(endpoint, data=None):
    """Query the MCP API"""
    if data:
        response = requests.post(f"{MCP_URL}/{endpoint}", json=data)
    else:
        response = requests.get(f"{MCP_URL}/{endpoint}")
    return response.json()

# Get list of projects
projects = query_mcp("projects")

# Search for authentication-related code semantically
results = query_mcp("search", {
    "query": "user authentication implementation",
    "search_type": "semantic",
    "max_results": 10
})

# Process and use results in your agent
for result in results["results"]:
    print(f"Found in {result['file_path']} (Line {result['line_number']})")
    print(f"Context: {result['code_context']}")
```

## Performance Tips

1. **Use Redis**: Enable Redis for significant performance improvements via caching and task queuing
2. **Worker Scaling**: Adjust worker concurrency based on your CPU cores (typically 1-2× cores)
3. **Initial Indexing**: The first indexing pass will be slower; subsequent operations are much faster
4. **Search Types**: Text search is fastest, regex is flexible, semantic is most powerful but slower
5. **Batch Operations**: Group related queries when possible to benefit from caching

## Security Considerations

1. By default, the API is open. For production, enable API key protection in the .env file
2. Set `CORS_ORIGINS` to restrict access to specific domains
3. The API documentation is available at `/api/docs` but can be disabled for production

## Troubleshooting

- **Logs**: Check logs in the `logs/` directory for detailed error information
- **Redis**: If Redis connection issues occur, ensure Redis is running or disable Redis features in .env
- **Memory Usage**: For large codebases, adjust the `MAX_FILE_SIZE_BYTES` setting
- **Slow Searches**: Vector search builds its index on first use, subsequent searches are much faster
