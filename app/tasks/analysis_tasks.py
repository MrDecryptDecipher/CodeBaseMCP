import os
import time
import logging
from typing import List, Dict, Tuple, Optional, Any
import traceback
import json
import re
from datetime import datetime

from celery import shared_task
from sqlalchemy import func

from app.tasks.celery_app import celery_app
from app.config.settings import settings
from app.core.db import Session
from app.core.models import File, Analysis, Dependency, CodeSymbol, Project
from app.analysis.parser import code_parser

# Configure logging
logger = logging.getLogger(__name__)

@shared_task(bind=True, max_retries=3, queue='analysis')
def analyze_dependencies(self, file_id: int):
    """
    Analyze dependencies for a file
    
    Args:
        file_id: ID of the file to analyze
    """
    logger.info(f"Analyzing dependencies for file ID {file_id}")
    
    db = Session()
    try:
        # Get the file
        file_entity = db.query(File).filter(File.id == file_id).first()
        if not file_entity:
            logger.error(f"File with ID {file_id} not found")
            return False
        
        # Get the file content
        if not file_entity.content or not file_entity.content.content:
            logger.warning(f"No content available for file {file_entity.path}")
            return False
        
        content = file_entity.content.content
        
        # Clean up existing dependencies for this file
        db.query(Dependency).filter(Dependency.file_id == file_id).delete()
        
        # Extract dependencies based on file type
        if file_entity.language == 'python':
            extract_python_dependencies(db, file_entity, content)
        elif file_entity.language in ['javascript', 'typescript']:
            extract_js_dependencies(db, file_entity, content)
        elif file_entity.language == 'java':
            extract_java_dependencies(db, file_entity, content)
        
        db.commit()
        return True
    
    except Exception as e:
        logger.error(f"Error analyzing dependencies: {str(e)}")
        logger.error(traceback.format_exc())
        db.rollback()
        return False
    
    finally:
        db.close()

def extract_python_dependencies(db, file_entity, content):
    """Extract dependencies from Python code"""
    # Regular expressions for imports
    import_patterns = [
        r'import\s+([\w\.]+)(?:\s+as\s+\w+)?',           # import module
        r'from\s+([\w\.]+)\s+import\s+(?:[\w\s,]+)',     # from module import ...
    ]
    
    dependencies = set()
    
    # Extract imports
    for pattern in import_patterns:
        for match in re.finditer(pattern, content):
            import_path = match.group(1).strip()
            dependencies.add(import_path)
    
    # Process dependencies
    for import_path in dependencies:
        # Check if it's a standard library
        if is_standard_library(import_path, 'python'):
            dependency = Dependency(
                project_id=file_entity.project_id,
                file_id=file_entity.id,
                external_package=import_path,
                import_path=import_path,
                is_direct=True
            )
            db.add(dependency)
        else:
            # Check if it's a local module in the project
            try:
                # Find files that could match this import path
                parts = import_path.split('.')
                base_module = parts[0]
                
                # Look for a file that matches this module
                project = db.query(Project).filter(Project.id == file_entity.project_id).first()
                if project:
                    # Construct possible file paths
                    possible_paths = [
                        os.path.join(project.path, *parts) + '.py',  # module/submodule.py
                        os.path.join(project.path, *parts, '__init__.py')  # module/submodule/__init__.py
                    ]
                    
                    # Check if any match existing files in the database
                    for path in possible_paths:
                        target_file = db.query(File).filter(File.path == path).first()
                        if target_file:
                            dependency = Dependency(
                                project_id=file_entity.project_id,
                                file_id=file_entity.id,
                                depends_on_file_id=target_file.id,
                                import_path=import_path,
                                is_direct=True
                            )
                            db.add(dependency)
                            break
                    else:
                        # No match found, treat as external package
                        dependency = Dependency(
                            project_id=file_entity.project_id,
                            file_id=file_entity.id,
                            external_package=base_module,
                            import_path=import_path,
                            is_direct=True
                        )
                        db.add(dependency)
            except Exception as e:
                logger.error(f"Error processing dependency {import_path}: {str(e)}")

def extract_js_dependencies(db, file_entity, content):
    """Extract dependencies from JavaScript/TypeScript code"""
    # Regular expressions for imports
    import_patterns = [
        r'import\s+(?:[\w\s{},*]+)\s+from\s+[\'"]([^\'"]+)[\'"]',  # import ... from 'module'
        r'import\s+[\'"]([^\'"]+)[\'"]',                          # import 'module'
        r'require\s*\(\s*[\'"]([^\'"]+)[\'"]\s*\)',               # require('module')
    ]
    
    dependencies = set()
    
    # Extract imports
    for pattern in import_patterns:
        for match in re.finditer(pattern, content):
            import_path = match.group(1).strip()
            dependencies.add(import_path)
    
    # Process dependencies
    for import_path in dependencies:
        # Check if it's a relative import
        if import_path.startswith('./') or import_path.startswith('../'):
            # It's a local file
            try:
                # Resolve the relative path
                dir_path = os.path.dirname(file_entity.path)
                resolved_path = os.path.normpath(os.path.join(dir_path, import_path))
                
                # JS/TS can omit file extensions or refer to directories with index files
                possible_paths = [
                    resolved_path,
                    resolved_path + '.js',
                    resolved_path + '.jsx',
                    resolved_path + '.ts',
                    resolved_path + '.tsx',
                    os.path.join(resolved_path, 'index.js'),
                    os.path.join(resolved_path, 'index.jsx'),
                    os.path.join(resolved_path, 'index.ts'),
                    os.path.join(resolved_path, 'index.tsx')
                ]
                
                # Find matching file
                for path in possible_paths:
                    target_file = db.query(File).filter(File.path == path).first()
                    if target_file:
                        dependency = Dependency(
                            project_id=file_entity.project_id,
                            file_id=file_entity.id,
                            depends_on_file_id=target_file.id,
                            import_path=import_path,
                            is_direct=True
                        )
                        db.add(dependency)
                        break
                else:
                    # No match found, record it anyway
                    dependency = Dependency(
                        project_id=file_entity.project_id,
                        file_id=file_entity.id,
                        import_path=import_path,
                        is_direct=True
                    )
                    db.add(dependency)
            except Exception as e:
                logger.error(f"Error processing relative import {import_path}: {str(e)}")
        else:
            # External package
            # Extract the package name (e.g., 'lodash/fp' -> 'lodash')
            package_name = import_path.split('/')[0]
            
            dependency = Dependency(
                project_id=file_entity.project_id,
                file_id=file_entity.id,
                external_package=package_name,
                import_path=import_path,
                is_direct=True
            )
            db.add(dependency)

def extract_java_dependencies(db, file_entity, content):
    """Extract dependencies from Java code"""
    # Regular expression for imports
    import_pattern = r'import\s+(static\s+)?([\w\.]+)(?:\.\*)?;'
    
    dependencies = set()
    
    # Extract imports
    for match in re.finditer(import_pattern, content):
        import_path = match.group(2).strip()
        dependencies.add(import_path)
    
    # Process dependencies
    for import_path in dependencies:
        # Check if it's a standard library
        if import_path.startswith('java.') or import_path.startswith('javax.'):
            dependency = Dependency(
                project_id=file_entity.project_id,
                file_id=file_entity.id,
                external_package=import_path,
                import_path=import_path,
                is_direct=True,
                metadata={'type': 'standard_library'}
            )
        else:
            # Could be a project dependency or external library
            dependency = Dependency(
                project_id=file_entity.project_id,
                file_id=file_entity.id,
                external_package=import_path.split('.')[0],
                import_path=import_path,
                is_direct=True
            )
        
        db.add(dependency)

def is_standard_library(import_path, language):
    """Check if the import is from a standard library"""
    if language == 'python':
        # Python standard libraries
        std_libs = [
            'abc', 'argparse', 'ast', 'asyncio', 'base64', 'collections', 'contextlib',
            'copy', 'csv', 'datetime', 'decimal', 'difflib', 'enum', 'functools',
            'glob', 'gzip', 'hashlib', 'http', 'io', 'itertools', 'json', 'logging',
            'math', 'multiprocessing', 'os', 'pathlib', 'pickle', 'random', 're',
            'shutil', 'socket', 'sqlite3', 'statistics', 'string', 'subprocess',
            'sys', 'tempfile', 'textwrap', 'threading', 'time', 'traceback',
            'typing', 'unittest', 'urllib', 'uuid', 'warnings', 'xml', 'zipfile'
        ]
        return import_path.split('.')[0] in std_libs
    
    return False

@shared_task(bind=True, max_retries=3, queue='analysis')
def analyze_code_quality(self, file_id: int):
    """
    Analyze code quality for a file
    
    Args:
        file_id: ID of the file to analyze
    """
    logger.info(f"Analyzing code quality for file ID {file_id}")
    
    db = Session()
    try:
        # Get the file
        file_entity = db.query(File).filter(File.id == file_id).first()
        if not file_entity:
            logger.error(f"File with ID {file_id} not found")
            return False
        
        # Get content
        if not file_entity.content or not file_entity.content.content:
            logger.warning(f"No content available for file {file_entity.path}")
            return False
        
        content = file_entity.content.content
        
        # Clear existing analysis
        db.query(Analysis).filter(
            Analysis.file_id == file_id, 
            Analysis.analyzer_name == 'code_quality'
        ).delete()
        
        # Perform analysis
        metrics = calculate_code_quality_metrics(file_entity.path, content, file_entity.language)
        
        # Create analysis record
        analysis = Analysis(
            file_id=file_id,
            analyzer_name='code_quality',
            analysis_date=datetime.utcnow(),
            complexity_score=metrics.get('complexity_score'),
            lines_of_code=metrics.get('lines_of_code'),
            comment_lines=metrics.get('comment_lines'),
            blank_lines=metrics.get('blank_lines'),
            todo_count=metrics.get('todo_count'),
            bug_risk_score=metrics.get('bug_risk_score'),
            analysis_data=metrics
        )
        
        db.add(analysis)
        db.commit()
        
        return True
    
    except Exception as e:
        logger.error(f"Error analyzing code quality: {str(e)}")
        logger.error(traceback.format_exc())
        db.rollback()
        return False
    
    finally:
        db.close()

def calculate_code_quality_metrics(file_path, content, language):
    """Calculate code quality metrics"""
    metrics = {}
    
    # Basic metrics
    lines = content.splitlines()
    metrics['lines_of_code'] = len(lines)
    
    # Count blank lines
    blank_lines = sum(1 for line in lines if not line.strip())
    metrics['blank_lines'] = blank_lines
    
    # Count comment lines
    comment_pattern = None
    if language == 'python':
        comment_pattern = r'^\s*#'
    elif language in ['javascript', 'typescript', 'java', 'c', 'cpp']:
        # Both // and /* */ style comments
        comment_lines = 0
        in_block_comment = False
        for line in lines:
            stripped = line.strip()
            if in_block_comment:
                comment_lines += 1
                if '*/' in stripped:
                    in_block_comment = False
            elif stripped.startswith('//'):
                comment_lines += 1
            elif '/*' in stripped:
                comment_lines += 1
                if '*/' not in stripped[stripped.find('/*')+2:]:
                    in_block_comment = True
            elif stripped.startswith('*') and len(stripped) > 1:
                # Likely part of a JavaDoc or similar
                comment_lines += 1
        
        metrics['comment_lines'] = comment_lines
    else:
        # For other languages, use a simple heuristic
        comment_lines = 0
        if comment_pattern:
            comment_lines = sum(1 for line in lines if re.match(comment_pattern, line))
        metrics['comment_lines'] = comment_lines
    
    # Calculate comment density
    non_blank_lines = metrics['lines_of_code'] - metrics['blank_lines']
    if non_blank_lines > 0:
        metrics['comment_density'] = metrics['comment_lines'] / non_blank_lines
    else:
        metrics['comment_density'] = 0
    
    # Count TODO comments
    todo_pattern = r'\bTODO\b|\bFIXME\b'
    todo_count = sum(1 for line in lines if re.search(todo_pattern, line, re.IGNORECASE))
    metrics['todo_count'] = todo_count
    
    # Complexity analysis
    complexity = 1  # Base complexity
    
    if language == 'python':
        # Count control flow statements and logical operators
        complexity += sum(1 for line in lines if re.search(r'\bif\b|\belif\b|\bfor\b|\bwhile\b|\bexcept\b', line))
        complexity += sum(1 for line in lines if re.search(r'\band\b|\bor\b', line))
    elif language in ['javascript', 'typescript']:
        # Count control flow statements and logical operators
        complexity += sum(1 for line in lines if re.search(r'\bif\b|\belse if\b|\bfor\b|\bwhile\b|\bcase\b|\bcatch\b', line))
        complexity += sum(1 for line in lines if re.search(r'&&|\|\||\?', line))
    elif language == 'java':
        # Count control flow statements and logical operators
        complexity += sum(1 for line in lines if re.search(r'\bif\b|\belse if\b|\bfor\b|\bwhile\b|\bcase\b|\bcatch\b', line))
        complexity += sum(1 for line in lines if re.search(r'&&|\|\||\?', line))
    
    metrics['cyclomatic_complexity'] = complexity
    
    # Calculate a complexity score relative to file size
    if non_blank_lines > 0:
        size_factor = min(1.0, non_blank_lines / 500)  # Normalize by size, cap at 500 lines
        metrics['complexity_score'] = (complexity / non_blank_lines) * 10 * size_factor
    else:
        metrics['complexity_score'] = 0
    
    # Estimate bug risk based on complexity, TODOs, and lack of comments
    metrics['bug_risk_score'] = min(10, (
        metrics['complexity_score'] * 0.5 +
        min(metrics['todo_count'] * 0.7, 5) +
        (0 if metrics['comment_density'] >= 0.1 else 3)
    ))
    
    return metrics

@shared_task(bind=True, max_retries=3, queue='analysis')
def regenerate_vector_index(self):
    """Regenerate the entire vector search index"""
    logger.info("Regenerating vector search index")
    
    if not settings.ENABLE_VECTOR_SEARCH:
        logger.info("Vector search is disabled, skipping index regeneration")
        return True
    
    db = Session()
    try:
        # Get all text files with content
        query = """
            SELECT f.id, fc.content
            FROM files f
            JOIN file_contents fc ON f.id = fc.file_id
            WHERE f.type = 'TEXT'
            AND fc.content IS NOT NULL
            AND LENGTH(fc.content) > 0
        """
        
        result = db.execute(query)
        file_contents = [(row[0], row[1]) for row in result]
        
        logger.info(f"Building vector index for {len(file_contents)} files")
        
        # Regenerate the index
        from app.analysis.embeddings import embedding_model
        embedding_model.build_index_for_files(file_contents)
        
        logger.info("Vector index regeneration complete")
        return True
    
    except Exception as e:
        logger.error(f"Error regenerating vector index: {str(e)}")
        logger.error(traceback.format_exc())
        return False
    
    finally:
        db.close()

@shared_task(bind=True, queue='maintenance')
def analyze_all_projects(self):
    """Run analysis on all projects"""
    logger.info("Running analysis on all projects")
    
    db = Session()
    try:
        # Get all projects
        projects = db.query(Project).all()
        
        for project in projects:
            logger.info(f"Scheduling analysis for project {project.name}")
            
            # Get code files
            files = db.query(File).filter(
                File.project_id == project.id,
                File.type == 'TEXT'
            ).all()
            
            # Schedule analysis tasks for each file
            for file in files:
                analyze_dependencies.delay(file.id)
                analyze_code_quality.delay(file.id)
        
        # Regenerate vector index
        if settings.ENABLE_VECTOR_SEARCH:
            regenerate_vector_index.delay()
        
        return True
    
    except Exception as e:
        logger.error(f"Error scheduling analysis: {str(e)}")
        return False
    
    finally:
        db.close()
