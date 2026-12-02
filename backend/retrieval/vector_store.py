"""Modular Vector Store Engine for Financial Document Chunks.

Supports persistent exact cosine-similarity search using NumPy as the robust
default engine, with optional FAISS CPU backend support.
Provides vector persistence, dimension validation, duplicate prevention,
incremental updates, deletion, and index rebuilding.
"""

import json
import os
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from backend.utils.logger import get_logger

logger = get_logger("vector_store")


def _atomic_write_json(target_path: Path, payload: Any) -> None:
    """Atomically persist JSON payload via a temporary sibling file and os.replace."""
    tmp_path = target_path.with_name(f".{target_path.name}.tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp_path, target_path)

# Attempt optional FAISS import
try:
    import faiss  # type: ignore[import-untyped]

    FAISS_AVAILABLE = True
except (ImportError, ModuleNotFoundError):
    faiss = None
    FAISS_AVAILABLE = False


def normalize_vector(v: np.ndarray) -> np.ndarray:
    """Normalize a vector or 2D array of vectors to unit L2 norm for cosine similarity."""
    if v.ndim == 1:
        norm = np.linalg.norm(v)
        if norm > 0:
            return (v / norm).astype(np.float32)
        return v.astype(np.float32)
    elif v.ndim == 2:
        norms = np.linalg.norm(v, axis=1, keepdims=True)
        # Avoid division by zero for zero vectors
        norms = np.where(norms == 0, 1.0, norms)
        return (v / norms).astype(np.float32)
    else:
        raise ValueError(f"Vector array must be 1D or 2D, got shape {v.shape}")


class BaseVectorStore(ABC):
    """Abstract base class defining vector storage and similarity retrieval operations."""

    def __init__(
        self,
        dimension: int = 384,
        index_dir: Path | str | None = None,
        model_name: str | None = None,
    ) -> None:
        self.dimension = dimension
        self.index_dir = Path(index_dir) if index_dir else Path("datasets/indexes")
        self.index_dir.mkdir(parents=True, exist_ok=True)
        self.model_name = model_name
        self._last_load_error: str | None = None

    @property
    @abstractmethod
    def backend_name(self) -> str:
        """Name of the vector indexing backend engine."""

    @abstractmethod
    def add_vectors(self, vector_ids: list[str], vectors: np.ndarray) -> None:
        """Add or update vectors with associated unique string identifiers."""

    @abstractmethod
    def search(
        self, query_vector: np.ndarray, top_k: int = 10
    ) -> list[tuple[str, float]]:
        """Find the top-k most similar vectors to the query vector."""

    @abstractmethod
    def remove_vectors(self, vector_ids: list[str]) -> int:
        """Remove vectors from the index by vector ID."""

    @abstractmethod
    def save(self, directory: Path | str | None = None) -> None:
        """Persist index structures and vector ID mappings to disk."""

    @abstractmethod
    def load(self, directory: Path | str | None = None) -> bool:
        """Load index structures from disk."""

    @abstractmethod
    def get_index_stats(self) -> dict[str, Any]:
        """Return diagnostic metrics about the active vector index."""

    @abstractmethod
    def clear(self) -> None:
        """Clear all in-memory vectors and mapping structures."""

    def validate_index_integrity(
        self,
        directory: Path | str | None = None,
        expected_model_name: str | None = None,
    ) -> dict[str, Any]:
        """Inspect persisted index files for completeness and compatibility without modifying disk."""
        return {
            "status": "empty",
            "valid": True,
            "exists": False,
            "backend": self.backend_name,
            "total_vectors": 0,
            "dimension": self.dimension,
            "issues": [],
        }

    def rebuild(self, vector_ids: list[str], vectors: np.ndarray) -> None:
        """Reconstruct index from a complete set of vectors and persist."""
        self.clear()
        if vector_ids and len(vectors) > 0:
            self.add_vectors(vector_ids, vectors)
        self.save()


class NumpyVectorStore(BaseVectorStore):
    """Clean, high-performance exact cosine-similarity vector store using NumPy."""

    def __init__(
        self,
        dimension: int = 384,
        index_dir: Path | str | None = None,
        model_name: str | None = None,
    ) -> None:
        super().__init__(dimension=dimension, index_dir=index_dir, model_name=model_name)
        self._vector_ids: list[str] = []
        self._id_to_idx: dict[str, int] = {}
        self._vectors: np.ndarray | None = None

    @property
    def backend_name(self) -> str:
        return "numpy"

    def add_vectors(self, vector_ids: list[str], vectors: np.ndarray) -> None:
        """Add or update vectors in the index."""
        if not vector_ids:
            return

        if len(vector_ids) != len(vectors):
            raise ValueError(
                f"Mismatch: {len(vector_ids)} vector IDs provided for {len(vectors)} vectors"
            )

        if vectors.ndim != 2 or vectors.shape[1] != self.dimension:
            raise ValueError(
                f"Vectors shape {vectors.shape} does not match expected dimension {self.dimension}"
            )

        # Check for duplicates within the input batch
        if len(vector_ids) != len(set(vector_ids)):
            raise ValueError("Duplicate vector IDs found within the input batch")

        normed_vectors = normalize_vector(vectors)

        # If index is empty, initialize arrays directly
        if self._vectors is None or len(self._vector_ids) == 0:
            self._vector_ids = list(vector_ids)
            self._id_to_idx = {vid: i for i, vid in enumerate(self._vector_ids)}
            self._vectors = normed_vectors.copy()
            return

        # Handle updates and additions
        existing_updates: list[tuple[int, np.ndarray]] = []
        new_ids: list[str] = []
        new_vecs: list[np.ndarray] = []

        for vid, vec in zip(vector_ids, normed_vectors, strict=False):
            if vid in self._id_to_idx:
                existing_updates.append((self._id_to_idx[vid], vec))
            else:
                new_ids.append(vid)
                new_vecs.append(vec)

        # Apply in-place replacements for existing IDs
        for idx, vec in existing_updates:
            self._vectors[idx] = vec

        # Append novel vectors
        if new_ids:
            start_idx = len(self._vector_ids)
            self._vectors = np.vstack(
                [self._vectors, np.array(new_vecs, dtype=np.float32)]
            )
            for i, vid in enumerate(new_ids):
                self._id_to_idx[vid] = start_idx + i
            self._vector_ids.extend(new_ids)

        logger.debug(
            "Added/updated %d vectors. Total index size: %d",
            len(vector_ids),
            len(self._vector_ids),
        )

    def search(
        self, query_vector: np.ndarray, top_k: int = 10
    ) -> list[tuple[str, float]]:
        """Search nearest vectors using cosine similarity (inner product of unit vectors)."""
        if self._vectors is None or len(self._vector_ids) == 0 or top_k <= 0:
            return []

        q = np.asarray(query_vector, dtype=np.float32)
        if q.ndim == 2:
            if q.shape[0] != 1 or q.shape[1] != self.dimension:
                raise ValueError(
                    f"Query vector shape {q.shape} invalid; expected ({self.dimension},)"
                )
            q = q.squeeze(0)
        elif q.ndim == 1:
            if len(q) != self.dimension:
                raise ValueError(
                    f"Query vector dimension {len(q)} != index dimension {self.dimension}"
                )
        else:
            raise ValueError(f"Invalid query vector dimensions: {q.ndim}")

        norm_q = normalize_vector(q)

        # Exact cosine similarity via matrix-vector multiplication
        scores = np.dot(self._vectors, norm_q)

        # Find top-k indices
        k = min(top_k, len(self._vector_ids))
        if k == len(self._vector_ids):
            top_indices = np.argsort(-scores)
        else:
            # Use argpartition for O(N) selection followed by sort of top-k
            partition_idx = np.argpartition(-scores, k)[:k]
            top_indices = partition_idx[np.argsort(-scores[partition_idx])]

        results: list[tuple[str, float]] = []
        for idx in top_indices:
            vid = self._vector_ids[idx]
            sim = float(scores[idx])
            results.append((vid, sim))

        return results

    def remove_vectors(self, vector_ids: list[str]) -> int:
        """Remove vectors by ID and repack the array."""
        if not vector_ids or self._vectors is None or len(self._vector_ids) == 0:
            return 0

        target_set = set(vector_ids)
        keep_indices: list[int] = []
        new_ids: list[str] = []

        for i, vid in enumerate(self._vector_ids):
            if vid not in target_set:
                keep_indices.append(i)
                new_ids.append(vid)

        removed_count = len(self._vector_ids) - len(new_ids)
        if removed_count == 0:
            return 0

        if len(new_ids) == 0:
            self.clear()
            return removed_count

        self._vectors = self._vectors[keep_indices]
        self._vector_ids = new_ids
        self._id_to_idx = {vid: i for i, vid in enumerate(self._vector_ids)}
        return removed_count

    def save(self, directory: Path | str | None = None) -> None:
        """Atomically persist vectors to .npy, ID mapping, and metadata to .json."""
        target_dir = Path(directory) if directory else self.index_dir
        target_dir.mkdir(parents=True, exist_ok=True)

        vecs_file = target_dir / "vectors.npy"
        ids_file = target_dir / "vector_ids.json"
        meta_file = target_dir / "index_meta.json"
        tmp_vecs = target_dir / ".vectors.npy.tmp"

        vecs_to_save = (
            self._vectors
            if self._vectors is not None and len(self._vector_ids) > 0
            else np.empty((0, self.dimension), dtype=np.float32)
        )
        with open(tmp_vecs, "wb") as f:
            np.save(f, vecs_to_save)
        os.replace(tmp_vecs, vecs_file)

        _atomic_write_json(ids_file, self._vector_ids)

        metadata = {
            "schema_version": 1,
            "backend": self.backend_name,
            "dimension": self.dimension,
            "total_vectors": len(self._vector_ids),
            "model_name": self.model_name,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        _atomic_write_json(meta_file, metadata)
        self._last_load_error = None

        logger.debug("Persisted %d vectors to %s", len(self._vector_ids), target_dir)

    def validate_index_integrity(
        self,
        directory: Path | str | None = None,
        expected_model_name: str | None = None,
    ) -> dict[str, Any]:
        """Validate existence, completeness, metadata compatibility, and vector shape/values."""
        target_dir = Path(directory) if directory else self.index_dir
        vecs_file = target_dir / "vectors.npy"
        ids_file = target_dir / "vector_ids.json"
        meta_file = target_dir / "index_meta.json"
        target_model = expected_model_name or self.model_name

        has_vecs = vecs_file.exists()
        has_ids = ids_file.exists()
        has_meta = meta_file.exists()

        if not has_vecs and not has_ids and not has_meta:
            return {
                "status": "empty",
                "valid": True,
                "exists": False,
                "backend": self.backend_name,
                "total_vectors": 0,
                "dimension": self.dimension,
                "issues": [],
            }

        issues: list[str] = []
        if not has_vecs or not has_ids:
            issues.append(
                f"Incomplete NumPy vector index files in '{target_dir}' "
                f"(vectors.npy={has_vecs}, vector_ids.json={has_ids}). Explicit rebuild required."
            )
            return {
                "status": "corrupt",
                "valid": False,
                "exists": True,
                "backend": self.backend_name,
                "total_vectors": 0,
                "dimension": self.dimension,
                "issues": issues,
            }

        incompatible = False
        if has_meta:
            try:
                with open(meta_file, encoding="utf-8") as f:
                    meta = json.load(f)
                if not isinstance(meta, dict):
                    issues.append("index_meta.json is not a valid JSON object.")
                else:
                    if meta.get("dimension") is not None and int(meta["dimension"]) != self.dimension:
                        incompatible = True
                        issues.append(
                            f"Metadata dimension {meta.get('dimension')} != configured {self.dimension}."
                        )
                    if meta.get("backend") and meta.get("backend") != self.backend_name:
                        incompatible = True
                        issues.append(
                            f"Metadata backend '{meta.get('backend')}' != '{self.backend_name}'."
                        )
                    if (
                        target_model
                        and meta.get("model_name")
                        and meta.get("model_name") != target_model
                    ):
                        incompatible = True
                        issues.append(
                            f"Index model '{meta.get('model_name')}' != configured '{target_model}'."
                        )
            except (json.JSONDecodeError, ValueError, OSError) as exc:
                issues.append(f"Corrupt index_meta.json: {exc}")

        try:
            with open(ids_file, encoding="utf-8") as f:
                loaded_ids = json.load(f)
            if not isinstance(loaded_ids, list):
                issues.append("vector_ids.json must contain a JSON list.")
                loaded_ids = []
            elif len(loaded_ids) != len(set(loaded_ids)):
                issues.append("Duplicate vector IDs detected in vector_ids.json.")

            loaded_vecs = np.load(vecs_file, allow_pickle=False)
            if loaded_vecs.ndim != 2:
                issues.append(f"Expected 2D vector array, got shape {loaded_vecs.shape}.")
            elif len(loaded_ids) != len(loaded_vecs):
                issues.append(
                    f"Vector/ID count mismatch: {len(loaded_ids)} IDs != {len(loaded_vecs)} vectors."
                )
            elif loaded_vecs.shape[0] > 0 and loaded_vecs.shape[1] != self.dimension:
                incompatible = True
                issues.append(
                    f"Vector dimension mismatch: loaded {loaded_vecs.shape[1]} != expected {self.dimension}."
                )
            elif loaded_vecs.size > 0 and (np.isnan(loaded_vecs).any() or np.isinf(loaded_vecs).any()):
                issues.append("Corrupt vector values detected (NaN or Inf).")

            if has_meta and not issues:
                try:
                    with open(meta_file, encoding="utf-8") as f:
                        meta_count = json.load(f).get("total_vectors")
                    if meta_count is not None and int(meta_count) != len(loaded_ids):
                        issues.append(
                            f"Metadata total_vectors ({meta_count}) != actual ({len(loaded_ids)})."
                        )
                except Exception:
                    pass

            if issues:
                return {
                    "status": "incompatible" if incompatible else "corrupt",
                    "valid": False,
                    "exists": True,
                    "backend": self.backend_name,
                    "total_vectors": len(loaded_ids),
                    "dimension": self.dimension,
                    "issues": issues,
                }

            return {
                "status": "valid",
                "valid": True,
                "exists": True,
                "backend": self.backend_name,
                "total_vectors": len(loaded_ids),
                "dimension": self.dimension,
                "issues": [],
            }
        except (json.JSONDecodeError, ValueError, OSError) as exc:
            issues.append(f"Failed reading vector store files: {exc}")
            return {
                "status": "corrupt",
                "valid": False,
                "exists": True,
                "backend": self.backend_name,
                "total_vectors": 0,
                "dimension": self.dimension,
                "issues": issues,
            }

    def load(self, directory: Path | str | None = None) -> bool:
        """Validate and load vector array and ID mapping from disk safely."""
        target_dir = Path(directory) if directory else self.index_dir
        integrity = self.validate_index_integrity(directory=target_dir)

        if not integrity["exists"]:
            logger.debug("No existing vector store found at %s", target_dir)
            self._last_load_error = None
            return False

        if not integrity["valid"]:
            msg = "; ".join(integrity["issues"])
            self._last_load_error = msg
            logger.error(
                "Vector store integrity check failed (%s) at %s: %s",
                integrity["status"],
                target_dir,
                msg,
            )
            return False

        vecs_file = target_dir / "vectors.npy"
        ids_file = target_dir / "vector_ids.json"
        try:
            with open(ids_file, encoding="utf-8") as f:
                loaded_ids = json.load(f)
            loaded_vecs = np.load(vecs_file, allow_pickle=False)

            self._vector_ids = list(loaded_ids)
            self._id_to_idx = {vid: i for i, vid in enumerate(self._vector_ids)}
            self._vectors = loaded_vecs.astype(np.float32)
            self._last_load_error = None
            logger.info("Loaded %d vectors from %s", len(self._vector_ids), target_dir)
            return True
        except (json.JSONDecodeError, ValueError, OSError) as exc:
            self._last_load_error = str(exc)
            logger.error("Failed to load vector store from %s: %s", target_dir, exc)
            return False

    def get_index_stats(self) -> dict[str, Any]:
        """Return diagnostic metrics."""
        return {
            "backend": self.backend_name,
            "total_vectors": len(self._vector_ids),
            "dimension": self.dimension,
            "index_dir": str(self.index_dir),
            "is_empty": len(self._vector_ids) == 0,
        }

    def clear(self) -> None:
        """Reset index in memory."""
        self._vector_ids = []
        self._id_to_idx = {}
        self._vectors = None


class FaissVectorStore(BaseVectorStore):
    """FAISS-powered vector store using IndexFlatIP (Inner Product) for normalized vectors."""

    def __init__(
        self,
        dimension: int = 384,
        index_dir: Path | str | None = None,
        model_name: str | None = None,
    ) -> None:
        if not FAISS_AVAILABLE:
            raise ImportError(
                "faiss is not installed or available in this Python environment. "
                "Use NumpyVectorStore as the reliable CPU backend."
            )
        super().__init__(dimension=dimension, index_dir=index_dir, model_name=model_name)
        self._vector_ids: list[str] = []
        self._id_to_idx: dict[str, int] = {}
        self._index = faiss.IndexFlatIP(self.dimension)

    @property
    def backend_name(self) -> str:
        return "faiss"

    def add_vectors(self, vector_ids: list[str], vectors: np.ndarray) -> None:
        """Add vectors to FAISS index."""
        if not vector_ids:
            return

        if len(vector_ids) != len(vectors):
            raise ValueError(
                f"Mismatch: {len(vector_ids)} vector IDs provided for {len(vectors)} vectors"
            )

        if vectors.ndim != 2 or vectors.shape[1] != self.dimension:
            raise ValueError(
                f"Vectors shape {vectors.shape} does not match expected dimension {self.dimension}"
            )

        normed = normalize_vector(vectors)
        self._index.add(normed)
        start_idx = len(self._vector_ids)
        for i, vid in enumerate(vector_ids):
            self._id_to_idx[vid] = start_idx + i
        self._vector_ids.extend(vector_ids)

    def search(
        self, query_vector: np.ndarray, top_k: int = 10
    ) -> list[tuple[str, float]]:
        """Search FAISS index using inner product on normalized vectors."""
        if self._index.ntotal == 0 or top_k <= 0:
            return []

        q = np.asarray(query_vector, dtype=np.float32)
        if q.ndim == 1:
            q = q.reshape(1, -1)
        norm_q = normalize_vector(q)

        k = min(top_k, self._index.ntotal)
        scores, indices = self._index.search(norm_q, k)

        results: list[tuple[str, float]] = []
        for idx, score in zip(indices[0], scores[0], strict=False):
            if 0 <= idx < len(self._vector_ids):
                results.append((self._vector_ids[idx], float(score)))

        return results

    def remove_vectors(self, vector_ids: list[str]) -> int:
        """Remove vectors by rebuilding index without target IDs (IndexFlat does not support ID removal easily)."""
        target_set = set(vector_ids)
        keep_ids: list[str] = []
        keep_vecs: list[np.ndarray] = []

        for i, vid in enumerate(self._vector_ids):
            if vid not in target_set:
                keep_ids.append(vid)
                vec = self._index.reconstruct(i)
                keep_vecs.append(vec)

        removed_count = len(self._vector_ids) - len(keep_ids)
        if removed_count > 0:
            self.clear()
            if keep_ids:
                self.add_vectors(keep_ids, np.array(keep_vecs, dtype=np.float32))
        return removed_count

    def save(self, directory: Path | str | None = None) -> None:
        """Atomically save FAISS index file, vector ID mapping, and metadata."""
        target_dir = Path(directory) if directory else self.index_dir
        target_dir.mkdir(parents=True, exist_ok=True)

        index_file = target_dir / "index.faiss"
        tmp_index = target_dir / ".index.faiss.tmp"
        ids_file = target_dir / "vector_ids.json"
        meta_file = target_dir / "index_meta.json"

        faiss.write_index(self._index, str(tmp_index))
        os.replace(tmp_index, index_file)
        _atomic_write_json(ids_file, self._vector_ids)
        _atomic_write_json(
            meta_file,
            {
                "schema_version": 1,
                "backend": self.backend_name,
                "dimension": self.dimension,
                "total_vectors": self._index.ntotal,
                "model_name": self.model_name,
                "updated_at": datetime.now(UTC).isoformat(),
            },
        )
        self._last_load_error = None

    def validate_index_integrity(
        self,
        directory: Path | str | None = None,
        expected_model_name: str | None = None,
    ) -> dict[str, Any]:
        """Validate FAISS index completeness, metadata compatibility, and vector/ID alignment."""
        target_dir = Path(directory) if directory else self.index_dir
        index_file = target_dir / "index.faiss"
        ids_file = target_dir / "vector_ids.json"
        meta_file = target_dir / "index_meta.json"
        target_model = expected_model_name or self.model_name

        has_idx = index_file.exists()
        has_ids = ids_file.exists()
        has_meta = meta_file.exists()

        if not has_idx and not has_ids and not has_meta:
            return {
                "status": "empty",
                "valid": True,
                "exists": False,
                "backend": self.backend_name,
                "total_vectors": 0,
                "dimension": self.dimension,
                "issues": [],
            }

        issues: list[str] = []
        if not has_idx or not has_ids:
            issues.append(
                f"Incomplete FAISS vector index files in '{target_dir}' "
                f"(index.faiss={has_idx}, vector_ids.json={has_ids}). Explicit rebuild required."
            )
            return {
                "status": "corrupt",
                "valid": False,
                "exists": True,
                "backend": self.backend_name,
                "total_vectors": 0,
                "dimension": self.dimension,
                "issues": issues,
            }

        incompatible = False
        if has_meta:
            try:
                with open(meta_file, encoding="utf-8") as f:
                    meta = json.load(f)
                if not isinstance(meta, dict):
                    issues.append("index_meta.json is not a valid JSON object.")
                else:
                    if meta.get("dimension") is not None and int(meta["dimension"]) != self.dimension:
                        incompatible = True
                        issues.append(
                            f"Metadata dimension {meta.get('dimension')} != configured {self.dimension}."
                        )
                    if meta.get("backend") and meta.get("backend") != self.backend_name:
                        incompatible = True
                        issues.append(
                            f"Metadata backend '{meta.get('backend')}' != '{self.backend_name}'."
                        )
                    if (
                        target_model
                        and meta.get("model_name")
                        and meta.get("model_name") != target_model
                    ):
                        incompatible = True
                        issues.append(
                            f"Index model '{meta.get('model_name')}' != configured '{target_model}'."
                        )
            except (json.JSONDecodeError, ValueError, OSError) as exc:
                issues.append(f"Corrupt index_meta.json: {exc}")

        try:
            loaded_idx = faiss.read_index(str(index_file))
            with open(ids_file, encoding="utf-8") as f:
                loaded_ids = json.load(f)
            if not isinstance(loaded_ids, list):
                issues.append("vector_ids.json must contain a JSON list.")
                loaded_ids = []
            elif len(loaded_ids) != len(set(loaded_ids)):
                issues.append("Duplicate vector IDs detected in vector_ids.json.")
            if loaded_idx.d != self.dimension:
                incompatible = True
                issues.append(
                    f"FAISS dimension {loaded_idx.d} != expected {self.dimension}."
                )
            if loaded_idx.ntotal != len(loaded_ids):
                issues.append(
                    f"FAISS ntotal ({loaded_idx.ntotal}) != vector IDs ({len(loaded_ids)})."
                )
            if issues:
                return {
                    "status": "incompatible" if incompatible else "corrupt",
                    "valid": False,
                    "exists": True,
                    "backend": self.backend_name,
                    "total_vectors": len(loaded_ids),
                    "dimension": self.dimension,
                    "issues": issues,
                }
            return {
                "status": "valid",
                "valid": True,
                "exists": True,
                "backend": self.backend_name,
                "total_vectors": len(loaded_ids),
                "dimension": self.dimension,
                "issues": [],
            }
        except Exception as exc:  # noqa: BLE001
            issues.append(f"Failed reading FAISS index files: {exc}")
            return {
                "status": "corrupt",
                "valid": False,
                "exists": True,
                "backend": self.backend_name,
                "total_vectors": 0,
                "dimension": self.dimension,
                "issues": issues,
            }

    def load(self, directory: Path | str | None = None) -> bool:
        """Validate and load FAISS index file and vector ID mapping."""
        target_dir = Path(directory) if directory else self.index_dir
        integrity = self.validate_index_integrity(directory=target_dir)

        if not integrity["exists"]:
            self._last_load_error = None
            return False

        if not integrity["valid"]:
            msg = "; ".join(integrity["issues"])
            self._last_load_error = msg
            logger.error(
                "FAISS index integrity check failed (%s) at %s: %s",
                integrity["status"],
                target_dir,
                msg,
            )
            return False

        index_file = target_dir / "index.faiss"
        ids_file = target_dir / "vector_ids.json"
        try:
            self._index = faiss.read_index(str(index_file))
            with open(ids_file, encoding="utf-8") as f:
                self._vector_ids = json.load(f)
            self._id_to_idx = {vid: i for i, vid in enumerate(self._vector_ids)}
            self._last_load_error = None
            return True
        except Exception as exc:  # noqa: BLE001
            self._last_load_error = str(exc)
            logger.error("Failed to load FAISS index: %s", exc)
            return False

    def get_index_stats(self) -> dict[str, Any]:
        """Return diagnostic metrics."""
        return {
            "backend": self.backend_name,
            "total_vectors": self._index.ntotal,
            "dimension": self.dimension,
            "index_dir": str(self.index_dir),
            "is_empty": self._index.ntotal == 0,
        }

    def clear(self) -> None:
        """Reset FAISS index."""
        self._index = faiss.IndexFlatIP(self.dimension)
        self._vector_ids = []
        self._id_to_idx = {}


def get_vector_store(
    backend: str = "auto",
    dimension: int = 384,
    index_dir: Path | str | None = None,
    model_name: str | None = None,
) -> BaseVectorStore:
    """Factory creating an initialized vector store backend.

    Args:
        backend: 'auto', 'faiss', or 'numpy'.
        dimension: Embedding vector dimension (default: 384).
        index_dir: Target persistence directory.
        model_name: Optional embedding model identifier for metadata compatibility validation.

    Returns:
        BaseVectorStore: Instantiated vector store backend.
    """
    clean_backend = backend.lower().strip()

    if clean_backend == "faiss":
        if FAISS_AVAILABLE:
            logger.info("Using FAISS CPU vector store backend.")
            store: BaseVectorStore = FaissVectorStore(
                dimension=dimension, index_dir=index_dir, model_name=model_name
            )
        else:
            logger.warning(
                "FAISS backend requested but faiss is not installed. Falling back to NumpyVectorStore."
            )
            store = NumpyVectorStore(
                dimension=dimension, index_dir=index_dir, model_name=model_name
            )
    elif clean_backend == "numpy":
        logger.info("Using NumPy vector store backend (exact cosine similarity).")
        store = NumpyVectorStore(
            dimension=dimension, index_dir=index_dir, model_name=model_name
        )
    else:  # 'auto'
        if FAISS_AVAILABLE:
            logger.info("Auto-selected FAISS CPU vector store backend.")
            store = FaissVectorStore(
                dimension=dimension, index_dir=index_dir, model_name=model_name
            )
        else:
            logger.info(
                "Auto-selected NumPy vector store backend (exact cosine similarity)."
            )
            store = NumpyVectorStore(
                dimension=dimension, index_dir=index_dir, model_name=model_name
            )

    # Automatically load existing index from disk if present and valid
    store.load()
    return store
