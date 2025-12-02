"""Google Cloud Storage uploader for audiobook files.

NOTE: This module is OPTIONAL and currently disabled.
Files are saved locally instead using local_file_saver.py.
To enable GCS upload:
1. Uncomment google-cloud-storage in requirements.txt
2. Configure GCS settings in .env
3. Update scraper.py to use GCSUploader instead of LocalFileSaver
"""

from __future__ import annotations
import asyncio
import aiohttp
import aiofiles
import os
import tempfile
from pathlib import Path
from typing import Optional, Tuple, List

# GCS import - only needed if using this module
try:
    from google.cloud import storage
except ImportError:
    storage = None  # type: ignore

from tenacity import retry, stop_after_attempt, wait_exponential
import structlog

from config import get_settings

logger = structlog.get_logger()


class GCSUploader:
    """Uploads audiobook files to Google Cloud Storage."""

    def __init__(self, session: Optional[aiohttp.ClientSession] = None):
        self.settings = get_settings()
        self._session = session
        self._owns_session = session is None
        self._storage_client: Optional[storage.Client] = None
        self._bucket: Optional[storage.Bucket] = None

    async def __aenter__(self):
        if storage is None:
            raise ImportError(
                "google-cloud-storage is not installed. "
                "Install it with: pip install google-cloud-storage>=2.19.0"
            )

        if self._session is None:
            self._session = aiohttp.ClientSession()

        # Initialize GCS client
        # Note: GCS settings are currently commented out in config.py
        # Uncomment them before using this uploader
        self._storage_client = storage.Client(project=self.settings.gcs_project_id)
        self._bucket = self._storage_client.bucket(self.settings.gcs_bucket_name)

        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._owns_session and self._session:
            await self._session.close()

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError("Uploader not initialized. Use async with.")
        return self._session

    @property
    def bucket(self) -> storage.Bucket:
        if self._bucket is None:
            raise RuntimeError("Uploader not initialized. Use async with.")
        return self._bucket

    def _get_gcs_path(self, isbn: str, filename: str) -> str:
        """Get the full GCS path for a file.

        Path format: publicdomain/eaudio/{isbn}/{filename}
        """
        return f"{self.settings.gcs_base_path}/{isbn}/{filename}"

    def _get_gcs_uri(self, gcs_path: str) -> str:
        """Get the GCS URI (gs://) for a path."""
        return f"gs://{self.settings.gcs_bucket_name}/{gcs_path}"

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

        async with self.session.get(url) as response:
            response.raise_for_status()

            async with aiofiles.open(dest_path, "wb") as f:
                async for chunk in response.content.iter_chunked(self.settings.download_chunk_size):
                    await f.write(chunk)

    def _upload_to_gcs(self, local_path: Path, gcs_path: str) -> str:
        """Upload a file to GCS.

        Args:
            local_path: Local file path
            gcs_path: Destination path in GCS

        Returns:
            GCS URI of the uploaded file
        """
        logger.debug("Uploading to GCS", local_path=str(local_path), gcs_path=gcs_path)

        blob = self.bucket.blob(gcs_path)

        # Set content type based on extension
        content_type = "audio/mpeg"
        if local_path.suffix.lower() in [".jpg", ".jpeg"]:
            content_type = "image/jpeg"
        elif local_path.suffix.lower() == ".png":
            content_type = "image/png"

        blob.upload_from_filename(str(local_path), content_type=content_type)

        return self._get_gcs_uri(gcs_path)

    async def upload_chapter(
        self,
        source_url: str,
        isbn: str,
        chapter_number: int,
    ) -> str:
        """Download and upload a chapter MP3.

        Args:
            source_url: URL to download the MP3 from
            isbn: Book ISBN for naming
            chapter_number: Chapter number for naming

        Returns:
            GCS URI of the uploaded file
        """
        filename = f"{isbn}-{chapter_number}.mp3"
        gcs_path = self._get_gcs_path(isbn, filename)

        # Check if already exists
        blob = self.bucket.blob(gcs_path)
        if blob.exists():
            logger.info(
                "Chapter already exists in GCS, skipping",
                isbn=isbn,
                chapter=chapter_number,
            )
            return self._get_gcs_uri(gcs_path)

        # Download and upload
        with tempfile.TemporaryDirectory() as tmpdir:
            local_path = Path(tmpdir) / filename

            await self._download_file(source_url, local_path)

            # Run upload in thread pool (blocking operation)
            loop = asyncio.get_event_loop()
            gcs_uri = await loop.run_in_executor(None, self._upload_to_gcs, local_path, gcs_path)

            logger.info(
                "Uploaded chapter",
                isbn=isbn,
                chapter=chapter_number,
                gcs_uri=gcs_uri,
            )

            return gcs_uri

    async def upload_cover(
        self,
        source_url: str,
        isbn: str,
    ) -> str:
        """Download and upload a cover image.

        Args:
            source_url: URL to download the image from
            isbn: Book ISBN for naming

        Returns:
            GCS URI of the uploaded file
        """
        filename = f"{isbn}.jpg"
        gcs_path = self._get_gcs_path(isbn, filename)

        # Check if already exists
        blob = self.bucket.blob(gcs_path)
        if blob.exists():
            logger.info("Cover already exists in GCS, skipping", isbn=isbn)
            return self._get_gcs_uri(gcs_path)

        # Download and upload
        with tempfile.TemporaryDirectory() as tmpdir:
            local_path = Path(tmpdir) / filename

            await self._download_file(source_url, local_path)

            # Run upload in thread pool
            loop = asyncio.get_event_loop()
            gcs_uri = await loop.run_in_executor(None, self._upload_to_gcs, local_path, gcs_path)

            logger.info("Uploaded cover", isbn=isbn, gcs_uri=gcs_uri)

            return gcs_uri

    async def upload_book_files(
        self,
        isbn: str,
        chapter_urls: List[Tuple[str, int]],  # (url, chapter_number)
        cover_url: Optional[str] = None,
        max_concurrent: Optional[int] = None,
    ) -> Tuple[List[str], Optional[str]]:
        """Upload all files for a book.

        Args:
            isbn: Book ISBN
            chapter_urls: List of (url, chapter_number) tuples
            cover_url: URL of the cover image
            max_concurrent: Maximum concurrent downloads

        Returns:
            Tuple of (chapter_uris, cover_uri)
        """
        max_concurrent = max_concurrent or self.settings.max_concurrent_downloads
        semaphore = asyncio.Semaphore(max_concurrent)

        async def upload_with_semaphore(url: str, chapter_num: int) -> str:
            async with semaphore:
                return await self.upload_chapter(url, isbn, chapter_num)

        # Upload chapters concurrently
        chapter_tasks = [upload_with_semaphore(url, num) for url, num in chapter_urls]
        chapter_uris = await asyncio.gather(*chapter_tasks, return_exceptions=True)

        # Filter out errors
        valid_uris = []
        for i, result in enumerate(chapter_uris):
            if isinstance(result, Exception):
                logger.error(
                    "Failed to upload chapter",
                    isbn=isbn,
                    chapter=chapter_urls[i][1],
                    error=str(result),
                )
            else:
                valid_uris.append(result)

        # Upload cover
        cover_uri = None
        if cover_url:
            try:
                cover_uri = await self.upload_cover(cover_url, isbn)
            except Exception as e:
                logger.error("Failed to upload cover", isbn=isbn, error=str(e))

        return valid_uris, cover_uri

    def get_public_url(self, gcs_path: str) -> str:
        """Get a public HTTPS URL for a GCS path.

        Note: Requires the bucket or object to have public access enabled.
        """
        return f"https://storage.googleapis.com/{self.settings.gcs_bucket_name}/{gcs_path}"
