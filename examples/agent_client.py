#!/usr/bin/env python3
"""
Example Client for Enhanced Codebase MCP

This script demonstrates how AI agents can interact with the Codebase MCP
to search, explore, and analyze code across multiple projects.
"""

import argparse
import json
import os
import sys
import requests
from typing import Dict, List, Optional, Any
from pprint import pprint


class MCPClient:
    """Client for interacting with the Codebase MCP API"""
    
    def __init__(self, base_url: str = "http://localhost:8000", api_key: Optional[str] = None):
        """Initialize the MCP client"""
        self.base_url = base_url.rstrip("/")
        self.api_prefix = "/api/v1"
        self.headers = {"Content-Type": "application/json"}
        
        if api_key:
            self.headers["Authorization"] = f"Bearer {api_key}"
    
    def _url(self, path: str) -> str:
        """Get the full URL for a path"""
        return f"{self.base_url}{self.api_prefix}/{path}"
    
    def _get(self, path: str) -> Dict:
        """Make a GET request to the API"""
        response = requests.get(self._url(path), headers=self.headers)
        response.raise_for_status()
        return response.json()
    
    def _post(self, path: str, data: Dict) -> Dict:
        """Make a POST request to the API"""
        response = requests.post(self._url(path), headers=self.headers, json=data)
        response.raise_for_status()
        return response.json()
    
    def get_projects(self) -> Dict:
        """Get a list of all indexed projects"""
        return self._get("projects")
    
    def get_file_content(self, file_path: str, with_metadata: bool = False) -> Dict:
        """Get the content of a specific file"""
        data = {
            "file_path": file_path,
            "with_metadata": with_metadata
        }
        return self._post("file/content", data)
    
    def search_code(self, 
                    query: str, 
                    search_type: str = "text", 
                    projects: Optional[List[str]] = None,
                    file_extensions: Optional[List[str]] = None,
                    max_results: int = 20,
                    include_content: bool = False) -> Dict:
        """
        Search for code or text across projects
        
        Args:
            query: Search query
            search_type: Type of search (text, semantic, regex, symbol)
            projects: List of project names to search in
            file_extensions: List of file extensions to filter by
            max_results: Maximum number of results to return
            include_content: Whether to include code context in results
        """
        data = {
            "query": query,
            "search_type": search_type,
            "max_results": max_results,
            "include_content": include_content
        }
        
        if projects:
            data["projects"] = projects
        
        if file_extensions:
            data["file_extensions"] = file_extensions
        
        return self._post("search", data)
    
    def get_project_structure(self, project_name: str, include_content: bool = False, max_depth: int = 10) -> Dict:
        """Get the directory structure of a project"""
        data = {
            "project_name": project_name,
            "include_content": include_content,
            "max_depth": max_depth
        }
        return self._post("project/structure", data)
    
    def get_project_dependencies(self, project_name: str, include_external: bool = True, include_internal: bool = True) -> Dict:
        """Get the dependencies of a project"""
        data = {
            "project_name": project_name,
            "include_external": include_external,
            "include_internal": include_internal
        }
        return self._post("project/dependencies", data)
    
    def index_project(self, project_path: Optional[str] = None, force_reindex: bool = False) -> Dict:
        """Index a specific project or all projects"""
        data = {"force_reindex": force_reindex}
        
        if project_path:
            data["project_path"] = project_path
        
        return self._post("index", data)


def main():
    """Main entry point for the example client"""
    parser = argparse.ArgumentParser(description="Codebase MCP Client Example")
    parser.add_argument("--url", default="http://localhost:8000", help="MCP API base URL")
    parser.add_argument("--api-key", help="Optional API key for authentication")
    
    subparsers = parser.add_subparsers(dest="command", help="Command to run")
    
    # List projects
    subparsers.add_parser("list-projects", help="List all indexed projects")
    
    # Search code
    search_parser = subparsers.add_parser("search", help="Search for code")
    search_parser.add_argument("query", help="Search query")
    search_parser.add_argument("--type", choices=["text", "semantic", "regex", "symbol"], default="text", help="Search type")
    search_parser.add_argument("--projects", nargs="+", help="Projects to search in")
    search_parser.add_argument("--extensions", nargs="+", help="File extensions to filter by")
    search_parser.add_argument("--max-results", type=int, default=10, help="Maximum number of results")
    search_parser.add_argument("--include-content", action="store_true", help="Include code context in results")
    
    # Get file content
    file_parser = subparsers.add_parser("file", help="Get file content")
    file_parser.add_argument("path", help="Path to the file")
    file_parser.add_argument("--metadata", action="store_true", help="Include file metadata")
    
    # Get project structure
    structure_parser = subparsers.add_parser("structure", help="Get project structure")
    structure_parser.add_argument("project", help="Project name")
    structure_parser.add_argument("--max-depth", type=int, default=5, help="Maximum directory depth")
    
    # Get project dependencies
    deps_parser = subparsers.add_parser("dependencies", help="Get project dependencies")
    deps_parser.add_argument("project", help="Project name")
    
    # Index project
    index_parser = subparsers.add_parser("index", help="Index a project")
    index_parser.add_argument("--path", help="Project path (if None, index all projects)")
    index_parser.add_argument("--force", action="store_true", help="Force reindex")
    
    args = parser.parse_args()
    
    # Create client
    client = MCPClient(args.url, args.api_key)
    
    # Run the requested command
    if args.command == "list-projects":
        result = client.get_projects()
        print(f"Found {len(result['projects'])} projects:")
        for project in result['projects']:
            print(f"- {project['name']} ({project['file_count']} files, {project['line_count']} lines)")
    
    elif args.command == "search":
        result = client.search_code(
            query=args.query,
            search_type=args.type,
            projects=args.projects,
            file_extensions=args.extensions,
            max_results=args.max_results,
            include_content=args.include_content
        )
        print(f"Found {result['total_count']} results (showing {len(result['results'])})")
        print(f"Query took {result['query_time_ms']:.2f} ms")
        print("\nResults:")
        for i, match in enumerate(result['results'], 1):
            print(f"\n{i}. {match['file_path']} (Line {match['line_number']})")
            print(f"   {match['snippet']}")
            if args.include_content and match.get('code_context'):
                print("\n   Context:")
                for line in match['code_context'].splitlines()[:5]:  # Show up to 5 lines of context
                    print(f"     {line}")
    
    elif args.command == "file":
        result = client.get_file_content(args.path, args.metadata)
        print(f"File: {args.path}")
        if args.metadata and result.get('metadata'):
            print("\nMetadata:")
            for key, value in result['metadata'].items():
                if key != "symbols":  # Skip symbols for brevity
                    print(f"  {key}: {value}")
        
        print("\nContent (first 20 lines):")
        lines = result['content'].splitlines()[:20]
        for i, line in enumerate(lines, 1):
            print(f"{i:4d} | {line}")
        
        if len(result['content'].splitlines()) > 20:
            print("\n... (content truncated)")
    
    elif args.command == "structure":
        result = client.get_project_structure(args.project, max_depth=args.max_depth)
        print(f"Structure for project '{args.project}':")
        print(json.dumps(result['structure'], indent=2))
    
    elif args.command == "dependencies":
        result = client.get_project_dependencies(args.project)
        print(f"Dependencies for project '{args.project}':")
        
        if result['dependencies']['external']:
            print("\nExternal Dependencies:")
            for pkg, details in result['dependencies']['external'].items():
                print(f"  - {pkg} (used {details['count']} times)")
        
        if result['dependencies']['internal']:
            print("\nInternal Dependencies:")
            file_count = len(result['dependencies']['internal'])
            print(f"  {file_count} files with internal dependencies")
            # Show first 5 files as examples
            for i, (src, targets) in enumerate(list(result['dependencies']['internal'].items())[:5]):
                print(f"  - {src} depends on {len(targets)} other files")
    
    elif args.command == "index":
        result = client.index_project(args.path, args.force)
        print(f"Indexing status: {result['status']}")
        print(f"Message: {result['message']}")
        if result.get('task_id'):
            print(f"Task ID: {result['task_id']}")
        if result.get('indexed_projects'):
            print(f"Projects: {', '.join(result['indexed_projects'])}")
    
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
