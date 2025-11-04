import os
import numpy as np
import faiss
import logging
import threading
import pickle
from typing import List, Dict, Tuple, Optional, Any, Union
from sentence_transformers import SentenceTransformer
from pathlib import Path
import time
from tqdm import tqdm

from app.config.settings import settings

# Configure logging
logger = logging.getLogger(__name__)

class CodeEmbeddingModel:
    """Handles the creation and management of code embeddings"""
    
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        """Singleton pattern to ensure only one instance of the embedding model"""
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(CodeEmbeddingModel, cls).__new__(cls)
                cls._instance._initialized = False
            return cls._instance
    
    def __init__(self):
        """Initialize the embedding model"""
        if self._initialized:
            return
        
        self.model_name = "all-MiniLM-L6-v2"  # Default model, fast and good quality
        self.vector_dimension = settings.VECTOR_DIMENSION
        self.index_path = settings.VECTOR_INDEX_PATH
        self.metadata_path = os.path.join(self.index_path, "metadata.pkl")
        self.model = None
        self.index = None
        self.metadata = {}  # Maps index positions to file IDs
        
        # Create the index directory if it doesn't exist
        os.makedirs(self.index_path, exist_ok=True)
        
        # Load the embedding model
        self._load_model()
        
        # Try to load an existing index
        self._try_load_index()
        
        self._initialized = True
        logger.info(f"Code embedding model initialized with dimension {self.vector_dimension}")
    
    def _load_model(self):
        """Load the sentence transformer model"""
        try:
            self.model = SentenceTransformer(self.model_name)
            self.vector_dimension = self.model.get_sentence_embedding_dimension()
            logger.info(f"Loaded embedding model {self.model_name} with dimension {self.vector_dimension}")
        except Exception as e:
            logger.error(f"Error loading embedding model: {str(e)}")
            raise
    
    def _try_load_index(self):
        """Try to load an existing FAISS index"""
        index_file = os.path.join(self.index_path, "code_vectors.index")
        
        if os.path.exists(index_file) and os.path.exists(self.metadata_path):
            try:
                # Load the FAISS index
                self.index = faiss.read_index(index_file)
                
                # Load the metadata
                with open(self.metadata_path, 'rb') as f:
                    self.metadata = pickle.load(f)
                
                logger.info(f"Loaded existing FAISS index with {self.index.ntotal} vectors")
            except Exception as e:
                logger.error(f"Error loading existing index: {str(e)}")
                self._create_new_index()
        else:
            logger.info("No existing index found, creating a new one")
            self._create_new_index()
    
    def _create_new_index(self):
        """Create a new FAISS index"""
        self.index = faiss.IndexFlatIP(self.vector_dimension)  # Inner product index (cosine similarity)
        self.metadata = {}
        logger.info("Created new FAISS index")
    
    def save_index(self):
        """Save the FAISS index and metadata"""
        if self.index is None:
            logger.warning("No index to save")
            return
        
        try:
            # Save the FAISS index
            index_file = os.path.join(self.index_path, "code_vectors.index")
            faiss.write_index(self.index, index_file)
            
            # Save the metadata
            with open(self.metadata_path, 'wb') as f:
                pickle.dump(self.metadata, f)
            
            logger.info(f"Saved FAISS index with {self.index.ntotal} vectors")
        except Exception as e:
            logger.error(f"Error saving index: {str(e)}")
    
    def embed_code(self, code_text: str) -> np.ndarray:
        """Embed a single code snippet into a vector"""
        if self.model is None:
            self._load_model()
        
        # Preprocess the code (remove excessive whitespace, etc.)
        preprocessed_code = self._preprocess_code(code_text)
        
        # Generate embedding
        embedding = self.model.encode(preprocessed_code, show_progress_bar=False)
        
        # Normalize the embedding for cosine similarity
        normalized_embedding = embedding / np.linalg.norm(embedding)
        return normalized_embedding
    
    def embed_batch(self, code_texts: List[str], batch_size: int = 32) -> np.ndarray:
        """Embed multiple code snippets in batches for efficiency"""
        if self.model is None:
            self._load_model()
        
        preprocessed_texts = [self._preprocess_code(code) for code in code_texts]
        
        # Generate embeddings in batches
        embeddings = self.model.encode(preprocessed_texts, batch_size=batch_size, show_progress_bar=len(preprocessed_texts) > 100)
        
        # Normalize embeddings
        norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
        normalized_embeddings = embeddings / norms
        
        return normalized_embeddings
    
    def add_to_index(self, file_id: int, embedding: np.ndarray):
        """Add a single embedding to the index"""
        if self.index is None:
            self._create_new_index()
        
        # Reshape if necessary
        if embedding.ndim == 1:
            embedding = embedding.reshape(1, -1)
        
        # Add to the index
        idx = self.index.ntotal
        self.index.add(embedding)
        
        # Store metadata
        self.metadata[idx] = file_id
    
    def add_batch_to_index(self, file_ids: List[int], embeddings: np.ndarray):
        """Add multiple embeddings to the index in a batch"""
        if self.index is None:
            self._create_new_index()
        
        if len(file_ids) != embeddings.shape[0]:
            raise ValueError("Number of file IDs must match number of embeddings")
        
        # Get starting index
        start_idx = self.index.ntotal
        
        # Add embeddings to the index
        self.index.add(embeddings)
        
        # Store metadata
        for i, file_id in enumerate(file_ids):
            self.metadata[start_idx + i] = file_id
    
    def search(self, query_text: str, k: int = 10) -> List[Tuple[int, float]]:
        """Search for similar code based on a text query"""
        if self.index is None or self.index.ntotal == 0:
            logger.warning("No index available for search")
            return []
        
        # Embed the query
        query_embedding = self.embed_code(query_text)
        query_embedding = query_embedding.reshape(1, -1)
        
        # Search the index
        scores, indices = self.index.search(query_embedding, k)
        
        # Convert to file IDs with scores
        results = []
        for i, idx in enumerate(indices[0]):
            if idx != -1:  # Valid index
                file_id = self.metadata.get(int(idx))
                if file_id is not None:
                    results.append((file_id, float(scores[0][i])))
        
        return results
    
    def _preprocess_code(self, code_text: str) -> str:
        """Preprocess code text for embedding"""
        if not code_text:
            return ""
        
        # Limit to a reasonable size to avoid memory issues (most models have a token limit)
        max_chars = 10000  # Approximately 2500 tokens
        if len(code_text) > max_chars:
            code_text = code_text[:max_chars]
        
        # Replace tabs with spaces
        code_text = code_text.replace('\t', '    ')
        
        # Remove excessive newlines
        code_text = '\n'.join(line for line in code_text.split('\n') if line.strip())
        
        return code_text
    
    def remove_from_index(self, file_id: int):
        """Remove a file's embeddings from the index"""
        if self.index is None or not self.metadata:
            return
        
        # Find indices to remove
        indices_to_remove = [idx for idx, fid in self.metadata.items() if fid == file_id]
        
        if not indices_to_remove:
            return
        
        # For FAISS, rebuilding the index is often more efficient than selective removal
        # So let's rebuild the index excluding the file to remove
        new_index = faiss.IndexFlatIP(self.vector_dimension)
        new_metadata = {}
        
        # Get all vectors as a numpy array
        all_vectors = np.zeros((self.index.ntotal, self.vector_dimension), dtype=np.float32)
        for i in range(self.index.ntotal):
            all_vectors[i] = self.index.reconstruct(i)
        
        # Add vectors back, skipping the ones to remove
        new_idx = 0
        for old_idx in range(self.index.ntotal):
            if old_idx not in indices_to_remove:
                file_id = self.metadata[old_idx]
                vector = all_vectors[old_idx].reshape(1, -1)
                new_index.add(vector)
                new_metadata[new_idx] = file_id
                new_idx += 1
        
        # Replace old index and metadata
        self.index = new_index
        self.metadata = new_metadata
        
        # Save updated index
        self.save_index()
    
    def build_index_for_files(self, file_contents: List[Tuple[int, str]], batch_size: int = 32):
        """
        Build a search index for multiple files
        
        Args:
            file_contents: List of tuples containing (file_id, content)
            batch_size: Batch size for processing
        """
        if not file_contents:
            return
        
        total_files = len(file_contents)
        logger.info(f"Building search index for {total_files} files")
        
        # Process in batches
        for i in range(0, total_files, batch_size):
            batch = file_contents[i:i+batch_size]
            file_ids = [file_id for file_id, _ in batch]
            contents = [content for _, content in batch]
            
            # Generate embeddings
            embeddings = self.embed_batch(contents)
            
            # Add to index
            self.add_batch_to_index(file_ids, embeddings)
            
            if (i + batch_size) % 1000 == 0 or (i + batch_size) >= total_files:
                logger.info(f"Indexed {min(i + batch_size, total_files)}/{total_files} files")
                # Save periodically
                self.save_index()
        
        # Final save
        self.save_index()
        logger.info(f"Completed building search index for {total_files} files")

# Create singleton instance
embedding_model = CodeEmbeddingModel()
