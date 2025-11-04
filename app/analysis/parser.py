import os
import re
import logging
from pathlib import Path
from typing import List, Dict, Set, Tuple, Optional, Any, Union
import json
from tree_sitter import Language, Parser
import tempfile
import subprocess
import importlib.util
import shutil

from app.config.settings import settings
from app.core.models import CodeSymbol, SymbolType

# Configure logging
logger = logging.getLogger(__name__)

class CodeParser:
    """
    Advanced code parser using tree-sitter to analyze code structure
    and extract symbols, relationships, and dependencies.
    """
    
    # Singleton instance
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(CodeParser, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        self.parsers = {}
        self.languages = {}
        self.language_configs = {}
        
        # Initialize tree-sitter
        self._initialize_tree_sitter()
        
        # Load language configurations
        self._load_language_configs()
        
        self._initialized = True
        logger.info("Code parser initialized")
    
    def _initialize_tree_sitter(self):
        """Initialize tree-sitter and build language parsers"""
        # Create libs directory if it doesn't exist
        lib_dir = os.path.join(settings.DATA_DIR, 'tree-sitter-libs')
        os.makedirs(lib_dir, exist_ok=True)
        
        # Path to the compiled library
        library_path = os.path.join(lib_dir, 'languages.so')
        
        # Check if we need to build the languages
        if not os.path.exists(library_path):
            self._build_tree_sitter_languages(lib_dir, library_path)
        
        try:
            # Load languages
            self._load_languages(library_path)
        except Exception as e:
            logger.error(f"Error loading tree-sitter languages: {str(e)}")
            # If loading fails, try rebuilding
            self._build_tree_sitter_languages(lib_dir, library_path)
            self._load_languages(library_path)
    
    def _build_tree_sitter_languages(self, lib_dir: str, library_path: str):
        """Build tree-sitter languages from source"""
        logger.info("Building tree-sitter language parsers...")
        
        # Dictionary of language names and their git repositories
        language_repos = {
            'python': 'https://github.com/tree-sitter/tree-sitter-python',
            'javascript': 'https://github.com/tree-sitter/tree-sitter-javascript',
            'typescript': 'https://github.com/tree-sitter/tree-sitter-typescript',
            'go': 'https://github.com/tree-sitter/tree-sitter-go',
            'java': 'https://github.com/tree-sitter/tree-sitter-java',
            'c': 'https://github.com/tree-sitter/tree-sitter-c',
            'cpp': 'https://github.com/tree-sitter/tree-sitter-cpp',
            'rust': 'https://github.com/tree-sitter/tree-sitter-rust',
            'ruby': 'https://github.com/tree-sitter/tree-sitter-ruby',
            'php': 'https://github.com/tree-sitter/tree-sitter-php'
        }
        
        # Create a temporary directory for building
        with tempfile.TemporaryDirectory() as temp_dir:
            repo_paths = []
            
            # Clone repositories
            for lang, repo_url in language_repos.items():
                try:
                    repo_path = os.path.join(temp_dir, f'tree-sitter-{lang}')
                    subprocess.run(['git', 'clone', '--depth', '1', repo_url, repo_path], check=True)
                    repo_paths.append(repo_path)
                except subprocess.CalledProcessError as e:
                    logger.error(f"Error cloning repository for {lang}: {str(e)}")
            
            try:
                # Build the library
                Language.build_library(library_path, repo_paths)
                logger.info(f"Successfully built tree-sitter language parsers: {list(language_repos.keys())}")
            except Exception as e:
                logger.error(f"Error building tree-sitter languages: {str(e)}")
    
    def _load_languages(self, library_path: str):
        """Load the compiled tree-sitter languages"""
        try:
            # Map of language names to tree-sitter language names
            language_map = {
                'python': 'python',
                'javascript': 'javascript',
                'typescript': 'typescript',
                'tsx': 'tsx',
                'go': 'go',
                'java': 'java',
                'c': 'c',
                'cpp': 'cpp',
                'rust': 'rust',
                'ruby': 'ruby',
                'php': 'php'
            }
            
            # Load languages from the compiled library
            for lang_name, ts_name in language_map.items():
                try:
                    self.languages[lang_name] = Language(library_path, ts_name)
                    parser = Parser()
                    parser.set_language(self.languages[lang_name])
                    self.parsers[lang_name] = parser
                    logger.debug(f"Loaded parser for {lang_name}")
                except Exception as e:
                    logger.warning(f"Error loading {lang_name} parser: {str(e)}")
            
            logger.info(f"Loaded tree-sitter languages: {list(self.parsers.keys())}")
        except Exception as e:
            logger.error(f"Error loading tree-sitter languages: {str(e)}")
            raise
    
    def _load_language_configs(self):
        """Load language-specific configurations for parsing"""
        # Default configurations for common languages
        self.language_configs = {
            'python': {
                'symbol_queries': {
                    'class': '(class_definition name: (identifier) @name) @definition',
                    'function': '(function_definition name: (identifier) @name) @definition',
                    'method': '(class_definition body: (block (function_definition name: (identifier) @name))) @definition',
                    'import': '(import_statement (dotted_name) @name) @import',
                    'variable': '(assignment left: (identifier) @name) @assignment'
                },
                'extensions': ['.py'],
                'comment_pattern': r'#.*$'
            },
            'javascript': {
                'symbol_queries': {
                    'class': '(class_declaration name: (identifier) @name) @definition',
                    'function': [
                        '(function_declaration name: (identifier) @name) @definition',
                        '(arrow_function) @definition',
                        '(method_definition name: (property_identifier) @name) @definition'
                    ],
                    'variable': [
                        '(variable_declaration (variable_declarator name: (identifier) @name)) @assignment',
                        '(lexical_declaration (variable_declarator name: (identifier) @name)) @assignment'
                    ],
                    'import': '(import_statement source: (string) @name) @import'
                },
                'extensions': ['.js', '.jsx', '.mjs'],
                'comment_pattern': r'//.*$|/\*[\s\S]*?\*/'
            }
        }
    
    def _get_language_for_file(self, file_path: str) -> Optional[str]:
        """Determine the programming language of a file based on its extension"""
        ext = os.path.splitext(file_path)[1].lower()
        
        # Map file extensions to language names
        extension_map = {
            '.py': 'python',
            '.js': 'javascript',
            '.jsx': 'javascript',
            '.ts': 'typescript',
            '.tsx': 'typescript',
            '.go': 'go',
            '.java': 'java',
            '.c': 'c',
            '.cpp': 'cpp',
            '.h': 'c',
            '.hpp': 'cpp',
            '.rs': 'rust',
            '.rb': 'ruby',
            '.php': 'php'
        }
        
        return extension_map.get(ext)
    
    def parse_file(self, file_path: str, content: Optional[str] = None) -> Dict[str, Any]:
        """
        Parse a file and extract code symbols, structure, and other information
        
        Args:
            file_path: Path to the file
            content: File content (optional, will be read from file_path if not provided)
            
        Returns:
            Dictionary containing parsed information
        """
        language = self._get_language_for_file(file_path)
        if not language or language not in self.parsers:
            logger.debug(f"No parser available for {file_path}")
            return {
                'symbols': [],
                'imports': [],
                'structure': None,
                'language': language,
                'metrics': {}
            }
        
        # Read the file content if not provided
        if content is None:
            try:
                with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                    content = f.read()
            except Exception as e:
                logger.error(f"Error reading file {file_path}: {str(e)}")
                return {
                    'symbols': [],
                    'imports': [],
                    'structure': None,
                    'language': language,
                    'metrics': {}
                }
        
        # Parse the file
        parser = self.parsers[language]
        tree = parser.parse(bytes(content, 'utf-8'))
        
        # Extract information
        symbols = self._extract_symbols(tree, content, language)
        imports = self._extract_imports(tree, content, language)
        structure = self._extract_structure(tree, content, language)
        metrics = self._calculate_metrics(content, language)
        
        return {
            'symbols': symbols,
            'imports': imports,
            'structure': structure,
            'language': language,
            'metrics': metrics
        }
    
    def _extract_symbols(self, tree, content: str, language: str) -> List[Dict[str, Any]]:
        """Extract code symbols like classes, functions, methods, and variables"""
        symbols = []
        
        if language not in self.language_configs:
            return symbols
        
        config = self.language_configs[language]
        
        # Process each symbol type
        for symbol_type, queries in config.get('symbol_queries', {}).items():
            if not isinstance(queries, list):
                queries = [queries]
            
            for query_str in queries:
                try:
                    query = self.languages[language].query(query_str)
                    captures = query.captures(tree.root_node)
                    
                    for capture, name in captures:
                        if name == 'name':
                            # Get the definition node (parent)
                            definition_node = capture.parent
                            
                            # Extract symbol information
                            symbol_name = content[capture.start_byte:capture.end_byte]
                            
                            # Get qualified name (for methods inside classes, etc.)
                            qualified_name = self._get_qualified_name(definition_node, content, symbol_name, language)
                            
                            # Extract documentation comments
                            documentation = self._extract_documentation(definition_node, content, language)
                            
                            # Extract signature for functions/methods
                            signature = None
                            if symbol_type in ['function', 'method']:
                                signature = self._extract_signature(definition_node, content, language)
                            
                            symbol = {
                                'name': symbol_name,
                                'qualified_name': qualified_name,
                                'type': symbol_type,
                                'line_start': definition_node.start_point[0] + 1,
                                'line_end': definition_node.end_point[0] + 1,
                                'col_start': definition_node.start_point[1],
                                'col_end': definition_node.end_point[1],
                                'signature': signature,
                                'documentation': documentation
                            }
                            
                            symbols.append(symbol)
                except Exception as e:
                    logger.error(f"Error extracting {symbol_type} symbols from {language} file: {str(e)}")
        
        return symbols
    
    def _extract_imports(self, tree, content: str, language: str) -> List[Dict[str, Any]]:
        """Extract import statements from the code"""
        imports = []
        
        if language not in self.language_configs:
            return imports
        
        config = self.language_configs[language]
        
        if 'import' not in config.get('symbol_queries', {}):
            return imports
        
        query_str = config['symbol_queries']['import']
        if not isinstance(query_str, list):
            query_str = [query_str]
        
        for qs in query_str:
            try:
                query = self.languages[language].query(qs)
                captures = query.captures(tree.root_node)
                
                for capture, name in captures:
                    if name == 'name' or name == 'import':
                        import_path = content[capture.start_byte:capture.end_byte].strip('"\'')
                        
                        imports.append({
                            'path': import_path,
                            'line': capture.start_point[0] + 1,
                            'is_local': not import_path.startswith(('import ', 'from ')) and '.' in import_path
                        })
            except Exception as e:
                logger.error(f"Error extracting imports from {language} file: {str(e)}")
        
        return imports
    
    def _extract_structure(self, tree, content: str, language: str) -> Dict[str, Any]:
        """Extract the high-level structure of the code (classes, functions, etc.)"""
        # This is a simplified version, the actual implementation would be more complex
        root_node = tree.root_node
        
        def process_node(node):
            result = {
                'type': node.type,
                'start_line': node.start_point[0] + 1,
                'end_line': node.end_point[0] + 1,
                'children': []
            }
            
            # Add text representation for small nodes
            if node.end_byte - node.start_byte < 100:
                result['text'] = content[node.start_byte:node.end_byte]
            
            # Process children
            for child in node.children:
                # Filter out uninteresting nodes
                if child.type not in ['comment', 'string', ';', ',', '(', ')', '{', '}', '[', ']']:
                    result['children'].append(process_node(child))
            
            return result
        
        return process_node(root_node)
    
    def _calculate_metrics(self, content: str, language: str) -> Dict[str, Any]:
        """Calculate code metrics like complexity, lines of code, etc."""
        metrics = {}
        
        # Count lines
        lines = content.splitlines()
        metrics['total_lines'] = len(lines)
        
        # Count non-empty lines
        non_empty_lines = [line for line in lines if line.strip()]
        metrics['non_empty_lines'] = len(non_empty_lines)
        
        # Count comment lines
        comment_pattern = None
        if language in self.language_configs:
            comment_pattern = self.language_configs[language].get('comment_pattern')
        
        if comment_pattern:
            comment_lines = 0
            for line in lines:
                if re.match(comment_pattern, line.strip()):
                    comment_lines += 1
            metrics['comment_lines'] = comment_lines
            
            # Calculate comment density
            if metrics['non_empty_lines'] > 0:
                metrics['comment_density'] = comment_lines / metrics['non_empty_lines']
        
        # Basic complexity metrics
        if language == 'python':
            complexity = self._estimate_complexity_python(content)
            metrics['cyclomatic_complexity'] = complexity
        elif language in ['javascript', 'typescript']:
            complexity = self._estimate_complexity_js(content)
            metrics['cyclomatic_complexity'] = complexity
        
        return metrics
    
    def _estimate_complexity_python(self, content: str) -> int:
        """Estimate cyclomatic complexity for Python code"""
        complexity = 1  # Base complexity
        
        # Count control flow statements
        complexity += content.count('if ')
        complexity += content.count('elif ')
        complexity += content.count('for ')
        complexity += content.count('while ')
        complexity += content.count('except')
        complexity += content.count(' and ')
        complexity += content.count(' or ')
        
        return complexity
    
    def _estimate_complexity_js(self, content: str) -> int:
        """Estimate cyclomatic complexity for JavaScript/TypeScript code"""
        complexity = 1  # Base complexity
        
        # Count control flow statements
        complexity += content.count('if (')
        complexity += content.count('else if')
        complexity += content.count('for (')
        complexity += content.count('while (')
        complexity += content.count('case ')
        complexity += content.count('catch (')
        complexity += content.count(' && ')
        complexity += content.count(' || ')
        complexity += content.count('?')  # Ternary operator
        
        return complexity
    
    def _extract_documentation(self, node, content: str, language: str) -> Optional[str]:
        """Extract documentation comments for a symbol"""
        # Look for a comment node before this node
        if not node.prev_sibling or node.prev_sibling.type != 'comment':
            return None
        
        comment_node = node.prev_sibling
        comment_text = content[comment_node.start_byte:comment_node.end_byte]
        
        # Clean up the comment syntax
        if language == 'python':
            # Handle both single # comments and docstrings
            if comment_text.startswith('#'):
                lines = comment_text.split('\n')
                cleaned_lines = [line.lstrip('#').lstrip() for line in lines]
                return '\n'.join(cleaned_lines)
            elif '"""' in comment_text or "'''" in comment_text:
                # It's a docstring, clean it up
                return comment_text.strip('"""').strip("'''").strip()
        elif language in ['javascript', 'typescript']:
            # Handle JS style comments
            if comment_text.startswith('//'):
                lines = comment_text.split('\n')
                cleaned_lines = [line.lstrip('/').lstrip() for line in lines]
                return '\n'.join(cleaned_lines)
            elif comment_text.startswith('/*') and comment_text.endswith('*/'):
                # It's a block comment
                return comment_text[2:-2].strip()
        
        return comment_text
    
    def _extract_signature(self, node, content: str, language: str) -> Optional[str]:
        """Extract the signature for a function or method"""
        if language == 'python':
            # For Python, we want to get the function definition line
            line_start = content.splitlines()[node.start_point[0]]
            # Find the colon that ends the signature
            colon_pos = line_start.find(':')
            if colon_pos != -1:
                return line_start[:colon_pos].strip()
            return line_start.strip()
        elif language in ['javascript', 'typescript']:
            # Look for parameters and function name
            for child in node.children:
                if child.type == 'identifier':
                    name = content[child.start_byte:child.end_byte]
                elif child.type == 'formal_parameters':
                    params = content[child.start_byte:child.end_byte]
                    return f"{name}{params}"
        
        # Fallback: just return the first line
        line_start = content.splitlines()[node.start_point[0]]
        return line_start.strip()
    
    def _get_qualified_name(self, node, content: str, symbol_name: str, language: str) -> str:
        """Construct a qualified name for a symbol (including namespace/class)"""
        qualified_name = symbol_name
        
        # Check for parent classes/namespaces
        if language == 'python':
            # For methods inside classes
            parent = node.parent
            while parent:
                if parent.type == 'class_definition':
                    for child in parent.children:
                        if child.type == 'identifier':
                            class_name = content[child.start_byte:child.end_byte]
                            qualified_name = f"{class_name}.{qualified_name}"
                            break
                parent = parent.parent
        elif language in ['javascript', 'typescript']:
            # For methods inside classes
            parent = node.parent
            while parent:
                if parent.type == 'class_declaration':
                    for child in parent.children:
                        if child.type == 'identifier':
                            class_name = content[child.start_byte:child.end_byte]
                            qualified_name = f"{class_name}.{qualified_name}"
                            break
                parent = parent.parent
        
        return qualified_name
    
    def extract_code_symbols(self, file_path: str, content: str) -> List[Dict[str, Any]]:
        """
        Extract code symbols from a file for database storage
        
        Args:
            file_path: Path to the file
            content: File content
            
        Returns:
            List of code symbols in the format expected by the database
        """
        parsed_data = self.parse_file(file_path, content)
        
        result = []
        for symbol in parsed_data['symbols']:
            symbol_type_str = symbol['type'].upper()
            symbol_type = getattr(SymbolType, symbol_type_str, SymbolType.OTHER)
            
            result.append({
                'name': symbol['name'],
                'qualified_name': symbol['qualified_name'],
                'type': symbol_type,
                'line_start': symbol['line_start'],
                'line_end': symbol['line_end'],
                'col_start': symbol['col_start'],
                'col_end': symbol['col_end'],
                'signature': symbol['signature'],
                'documentation': symbol['documentation']
            })
        
        return result

# Create singleton instance
code_parser = CodeParser()
