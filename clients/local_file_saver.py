"""Local file saver for audiobook files."""

from __future__ import annotations

import asyncio
import shutil
import aiohttp
import aiofiles
from pathlib import Path
from typing import Optional
from tenacity import retry, stop_after_attempt, wait_exponential
import structlog

from config import get_settings

logger = structlog.get_logger()


class LocalFileSaver:
    """Downloads and saves audiobook files to local filesystem.

    Files are saved in the structure:
        {output_dir}/{isbn}/{isbn}-1.mp3
        {output_dir}/{isbn}/{isbn}.jpg
        {covers_dir}/{isbn}.jpg (separate folder for covers)
    """

    def __init__(self, session: Optional[aiohttp.ClientSession] = None):
        self.settings = get_settings()
        self._session = session
        self._owns_session = session is None
        self._output_dir: Path = Path(self.settings.local_output_dir)
        self._covers_dir: Path = Path(self.settings.local_covers_dir)

    async def __aenter__(self):
        if self._session is None:
            self._session = aiohttp.ClientSession()

        # Ensure output directories exist
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._covers_dir.mkdir(parents=True, exist_ok=True)
        logger.info(
            "Initialized local file saver",
            output_dir=str(self._output_dir),
            covers_dir=str(self._covers_dir),
        )

        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._owns_session and self._session:
            await self._session.close()

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError("Saver not initialized. Use async with.")
        return self._session

    def _get_book_dir(self, isbn: str) -> Path:
        """Get the directory path for a book."""
        return self._output_dir / isbn

    def _get_chapter_path(self, isbn: str, chapter_number: int) -> Path:
        """Get the full path for a chapter file."""
        return self._get_book_dir(isbn) / f"{isbn}-{chapter_number}.mp3"

    def _get_cover_path(self, isbn: str) -> Path:
        """Get the full path for a cover image."""
        return self._get_book_dir(isbn) / f"{isbn}.jpg"

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
    )
    async def _download_file(self, url: str, dest_path: Path) -> None:
        """Download a file from a URL.

        Args:
            url: URL to download from
            dest_path: Local path to save to
        """
        logger.debug("Downloading file", url=url, dest=str(dest_path))

        # Ensure parent directory exists
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        async with self.session.get(url) as response:
            response.raise_for_status()

            async with aiofiles.open(dest_path, "wb") as f:
                chunk_size = self.settings.download_chunk_size
                async for chunk in response.content.iter_chunked(chunk_size):
                    await f.write(chunk)

    async def save_chapter(
        self,
        source_url: str,
        isbn: str,
        chapter_number: int,
    ) -> Path:
        """Download and save a chapter MP3.

        Args:
            source_url: URL to download the MP3 from
            isbn: Book ISBN for naming
            chapter_number: Chapter number for naming

        Returns:
            Path to the saved file
        """
        dest_path = self._get_chapter_path(isbn, chapter_number)

        # Check if already exists
        if dest_path.exists():
            logger.info(
                "Chapter already exists locally, skipping",
                isbn=isbn,
                chapter=chapter_number,
                path=str(dest_path),
            )
            return dest_path

        await self._download_file(source_url, dest_path)

        logger.info(
            "Saved chapter locally",
            isbn=isbn,
            chapter=chapter_number,
            path=str(dest_path),
        )

        return dest_path

    async def save_cover(
        self,
        source_url: str,
        isbn: str,
    ) -> Path:
        """Download and save a cover image.

        Saves to both:
        - {output_dir}/{isbn}/{isbn}.jpg (with book files)
        - {covers_dir}/{isbn}.jpg (separate covers folder)

        Args:
            source_url: URL to download the image from
            isbn: Book ISBN for naming

        Returns:
            Path to the saved file in the book directory
        """
        dest_path = self._get_cover_path(isbn)
        covers_path = self._covers_dir / f"{isbn}.jpg"

        # Check if already exists in both locations
        if dest_path.exists() and covers_path.exists():
            logger.info(
                "Cover already exists locally, skipping",
                isbn=isbn,
                path=str(dest_path),
            )
            return dest_path

        # Download to book directory
        if not dest_path.exists():
            await self._download_file(source_url, dest_path)
            logger.info("Saved cover to book dir", isbn=isbn, path=str(dest_path))

        # Copy to covers directory
        if not covers_path.exists():
            shutil.copy2(dest_path, covers_path)
            logger.info("Saved cover to covers dir", isbn=isbn, path=str(covers_path))

        return dest_path

    async def save_book_files(
        self,
        isbn: str,
        chapter_urls: list[tuple[str, int]],  # (url, chapter_number)
        cover_url: Optional[str] = None,
        max_concurrent: Optional[int] = None,
    ) -> tuple[list[Path], Optional[Path]]:
        """Download and save all files for a book.

        Args:
            isbn: Book ISBN
            chapter_urls: List of (url, chapter_number) tuples
            cover_url: URL of the cover image
            max_concurrent: Maximum concurrent downloads

        Returns:
            Tuple of (chapter_paths, cover_path)
        """
        max_concurrent = max_concurrent or self.settings.max_concurrent_downloads
        semaphore = asyncio.Semaphore(max_concurrent)

        async def save_with_semaphore(url: str, chapter_num: int) -> Path:
            async with semaphore:
                return await self.save_chapter(url, isbn, chapter_num)

        # Download chapters concurrently
        chapter_tasks = [save_with_semaphore(url, num) for url, num in chapter_urls]
        chapter_results = await asyncio.gather(*chapter_tasks, return_exceptions=True)

        # Filter out errors
        valid_paths: list[Path] = []
        for i, result in enumerate(chapter_results):
            if isinstance(result, Exception):
                logger.error(
                    "Failed to save chapter",
                    isbn=isbn,
                    chapter=chapter_urls[i][1],
                    error=str(result),
                )
            else:
                valid_paths.append(result)

        # Save cover
        cover_path: Optional[Path] = None
        if cover_url:
            try:
                cover_path = await self.save_cover(cover_url, isbn)
            except Exception as e:
                logger.error("Failed to save cover", isbn=isbn, error=str(e))

        return valid_paths, cover_path
