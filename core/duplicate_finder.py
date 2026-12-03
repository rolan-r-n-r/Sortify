import os
import hashlib
import logging
import threading
from pathlib import Path
from collections import OrderedDict, defaultdict
from typing import Dict, List, Tuple, Optional

logger = logging.getLogger('Sortify.DuplicateFinder')


class DuplicateFinder:
    """Find and manage duplicate files based on content hash"""
    
    def __init__(self, max_cache_size: int = 2000):
        self._cache_lock = threading.Lock()
        self._max_cache_size = max_cache_size
        self.hash_cache = OrderedDict()
        self.chunk_size = 8192  # 8KB chunks for reading files
        
    def calculate_file_hash(self, file_path: Path, algorithm='md5') -> Optional[str]:
        """Calculate hash of file contents using a bounded, stat-invalidated thread-safe cache.
        
        Args:
            file_path: Path to the file
            algorithm: Hash algorithm to use (md5, sha1, sha256)
            
        Returns:
            str: Hexadecimal hash string or None if error
        """
        try:
            file_path = Path(file_path)
            st = file_path.stat()
            cache_key = (str(file_path), st.st_size, st.st_mtime_ns, algorithm)
            with self._cache_lock:
                if cache_key in self.hash_cache:
                    self.hash_cache.move_to_end(cache_key)
                    return self.hash_cache[cache_key]
            
            # Choose hash algorithm
            if algorithm == 'sha1':
                hasher = hashlib.sha1()
            elif algorithm == 'sha256':
                hasher = hashlib.sha256()
            else:
                hasher = hashlib.md5()
            
            # Read file in chunks to handle large files
            with open(file_path, 'rb') as f:
                while True:
                    chunk = f.read(self.chunk_size)
                    if not chunk:
                        break
                    hasher.update(chunk)
            
            file_hash = hasher.hexdigest()
            
            # Cache the result with bounded LRU eviction
            with self._cache_lock:
                self.hash_cache[cache_key] = file_hash
                self.hash_cache.move_to_end(cache_key)
                while len(self.hash_cache) > self._max_cache_size:
                    self.hash_cache.popitem(last=False)
            
            return file_hash
            
        except (IOError, OSError) as e:
            logger.error(f"Error calculating hash for {file_path}: {e}")
            return None
    
    def find_duplicates(self, directory: Path, recursive: bool = True, 
                       min_size: int = 0, extensions: Optional[List[str]] = None) -> Dict[str, List[Path]]:
        """Find duplicate files in a directory
        
        Args:
            directory: Directory to search
            recursive: Search subdirectories
            min_size: Minimum file size in bytes (skip smaller files)
            extensions: List of file extensions to check (e.g., ['.jpg', '.png'])
            
        Returns:
            Dict mapping hash to list of duplicate file paths
        """
        logger.info(f"Searching for duplicates in {directory} (recursive={recursive})")
        
        # First pass: Group files by size (quick pre-filter)
        from .file_utils import iter_files_scandir

        size_groups = defaultdict(list)

        try:
            for file_path in iter_files_scandir(Path(directory), recursive=recursive):
                # Filter by extension if specified
                if extensions and file_path.suffix.lower() not in extensions:
                    continue

                try:
                    file_size = file_path.stat().st_size
                    if file_size < min_size:
                        continue
                except OSError:
                    continue

                size_groups[file_size].append(file_path)
            
        except Exception as e:
            logger.error(f"Error scanning directory {directory}: {e}")
            return {}
        
        # Second pass: Calculate hashes only for files with matching sizes
        hash_groups = defaultdict(list)
        
        for size, file_list in size_groups.items():
            # Skip if only one file with this size
            if len(file_list) < 2:
                continue
            
            logger.debug(f"Checking {len(file_list)} files of size {size} bytes")
            
            for file_path in file_list:
                file_hash = self.calculate_file_hash(file_path)
                if file_hash:
                    hash_groups[file_hash].append(file_path)
        
        # Filter to only keep groups with actual duplicates
        duplicates = {
            hash_val: paths 
            for hash_val, paths in hash_groups.items() 
            if len(paths) > 1
        }
        
        logger.info(f"Found {len(duplicates)} groups of duplicate files")
        
        return duplicates
    
    def find_duplicates_by_name(self, directory: Path, recursive: bool = True) -> Dict[str, List[Path]]:
        """Find files with duplicate names (regardless of content)
        
        Args:
            directory: Directory to search
            recursive: Search subdirectories
            
        Returns:
            Dict mapping filename to list of paths with that name
        """
        logger.info(f"Searching for duplicate names in {directory}")
        
        from .file_utils import iter_files_scandir

        name_groups = defaultdict(list)

        try:
            for file_path in iter_files_scandir(Path(directory), recursive=recursive):
                name_groups[file_path.name].append(file_path)
            
        except Exception as e:
            logger.error(f"Error scanning directory {directory}: {e}")
            return {}
        
        # Filter to only keep groups with duplicates
        duplicates = {
            name: paths 
            for name, paths in name_groups.items() 
            if len(paths) > 1
        }
        
        logger.info(f"Found {len(duplicates)} duplicate filenames")
        
        return duplicates
    
    def get_duplicate_statistics(self, duplicates: Dict[str, List[Path]]) -> Dict:
        """Calculate statistics about duplicate files
        
        Args:
            duplicates: Dictionary from find_duplicates()
            
        Returns:
            Dictionary with statistics
        """
        total_files = sum(len(paths) for paths in duplicates.values())
        total_groups = len(duplicates)
        
        # Calculate wasted space (keeping one copy of each group)
        wasted_space = 0
        for paths in duplicates.values():
            if paths:
                try:
                    file_size = paths[0].stat().st_size
                    # Space wasted is (n-1) copies
                    wasted_space += file_size * (len(paths) - 1)
                except OSError:
                    pass
        
        return {
            'total_duplicate_files': total_files,
            'duplicate_groups': total_groups,
            'wasted_space_bytes': wasted_space,
            'wasted_space_mb': round(wasted_space / (1024 * 1024), 2),
            'wasted_space_gb': round(wasted_space / (1024 * 1024 * 1024), 2)
        }
    
    def get_storage_breakdown(self, directory: Path, recursive: bool = True) -> Dict[str, int]:
        """Calculate total bytes per file extension under directory."""
        from .file_utils import iter_files_scandir

        breakdown: Dict[str, int] = defaultdict(int)
        try:
            for file_path in iter_files_scandir(Path(directory), recursive=recursive):
                try:
                    ext = file_path.suffix.lower() or "(no extension)"
                    breakdown[ext] += file_path.stat().st_size
                except OSError:
                    continue
        except Exception as e:
            logger.error(f"Error calculating storage breakdown for {directory}: {e}")
        return dict(sorted(breakdown.items(), key=lambda kv: kv[1], reverse=True))

    @staticmethod
    def _compute_image_dhash(file_path: Path) -> Optional[int]:
        """Compute 64-bit difference hash (dHash) for an image using Pillow if available."""
        try:
            from PIL import Image
        except ImportError:
            return None

        try:
            with Image.open(file_path) as img:
                gray = img.convert('L').resize((9, 8))
                raw_pixels = gray.get_flattened_data() if hasattr(gray, 'get_flattened_data') else gray.getdata()
                pixels = list(raw_pixels)
            bits = 0
            for row in range(8):
                offset = row * 9
                for col in range(8):
                    if pixels[offset + col] > pixels[offset + col + 1]:
                        bits |= 1 << (row * 8 + col)
            return bits
        except Exception:
            return None

    def find_near_duplicate_images(
        self,
        directory: Path,
        recursive: bool = True,
        max_distance: int = 5,
    ) -> Dict[str, List[Path]]:
        """Find visually similar images using perceptual difference hashing (dHash)."""
        from .file_utils import iter_files_scandir

        image_exts = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tiff', '.tif'}
        hashes: List[Tuple[Path, int]] = []
        try:
            for file_path in iter_files_scandir(Path(directory), recursive=recursive):
                if file_path.suffix.lower() not in image_exts:
                    continue
                dhash = self._compute_image_dhash(file_path)
                if dhash is not None:
                    hashes.append((file_path, dhash))
        except Exception as e:
            logger.error(f"Error scanning near-duplicate images in {directory}: {e}")
            return {}

        visited = set()
        groups: Dict[str, List[Path]] = {}
        for idx, (path_a, hash_a) in enumerate(hashes):
            if idx in visited:
                continue
            cluster = [path_a]
            visited.add(idx)
            for jdx in range(idx + 1, len(hashes)):
                if jdx in visited:
                    continue
                path_b, hash_b = hashes[jdx]
                if (hash_a ^ hash_b).bit_count() <= max_distance:
                    cluster.append(path_b)
                    visited.add(jdx)
            if len(cluster) > 1:
                groups[f"dhash:{hash_a:016x}"] = cluster
        return groups

    @staticmethod
    def _iter_duplicate_targets(
        duplicates: Dict[str, List[Path]], keep_first: bool = True
    ):
        """Yield (to_keep, to_act_on_list) for each duplicate group with >= 2 files."""
        for _key, paths in duplicates.items():
            if len(paths) < 2:
                continue
            sorted_paths = sorted(paths, key=lambda p: str(p))
            if keep_first:
                yield sorted_paths[0], sorted_paths[1:]
            else:
                yield sorted_paths[-1], sorted_paths[:-1]

    def _process_duplicate_targets(
        self,
        duplicates: Dict[str, List[Path]],
        action_name: str,
        executor,
        keep_first: bool = True,
        dry_run: bool = True,
        validator=None,
    ) -> Tuple[int, int]:
        """Shared runner for deleting or quarantining redundant duplicate copies."""
        processed_count = 0
        error_count = 0

        for to_keep, targets in self._iter_duplicate_targets(duplicates, keep_first=keep_first):
            logger.info(f"Keeping {to_keep}")
            for file_path in targets:
                try:
                    if file_path.is_symlink():
                        raise ValueError(f"Refusing to {action_name} symbolic link: {file_path}")
                    if validator is not None:
                        file_path = validator(file_path, must_exist=True, operation_type="delete")
                    if dry_run:
                        logger.info(f"[DRY RUN] Would {action_name} {file_path}")
                    else:
                        executor(file_path)
                    processed_count += 1
                except Exception as e:
                    logger.error(f"Error during {action_name} for {file_path}: {e}")
                    error_count += 1

        return processed_count, error_count

    def delete_duplicates(self, duplicates: Dict[str, List[Path]], keep_first: bool = True,
                         dry_run: bool = True, validator=None) -> Tuple[int, int]:
        """Delete duplicate files, keeping one copy.
        
        Returns:
            Tuple of (files_deleted, errors)
        """
        deleted_count, error_count = self._process_duplicate_targets(
            duplicates,
            action_name="delete",
            executor=lambda p: Path(p).unlink(),
            keep_first=keep_first,
            dry_run=dry_run,
            validator=validator,
        )
        if dry_run:
            logger.info(f"Dry run complete: {deleted_count} files would be deleted")
        else:
            logger.info(f"Deleted {deleted_count} duplicate files with {error_count} errors")
        return deleted_count, error_count

    def quarantine_duplicates(
        self,
        duplicates: Dict[str, List[Path]],
        safety_manager,
        keep_first: bool = True,
        dry_run: bool = True,
        validator=None,
    ) -> Tuple[int, int]:
        """Move duplicate files into SafetyManager's quarantine folder instead of deleting."""
        moved_count, error_count = self._process_duplicate_targets(
            duplicates,
            action_name="quarantine",
            executor=lambda p: safety_manager.quarantine_file(p, validator=None),
            keep_first=keep_first,
            dry_run=dry_run,
            validator=validator,
        )
        if dry_run:
            logger.info(f"Dry run complete: {moved_count} files would be quarantined")
        else:
            logger.info(f"Quarantined {moved_count} duplicate files with {error_count} errors")
        return moved_count, error_count
    
    def clear_cache(self):
        """Clear the hash cache"""
        with self._cache_lock:
            self.hash_cache.clear()
        logger.info("Hash cache cleared")
