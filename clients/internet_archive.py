"""Internet Archive API client."""

from __future__ import annotations
import asyncio
import aiohttp
from typing import AsyncIterator, Optional
from tenacity import retry, stop_after_attempt, wait_exponential
import structlog

from models import InternetArchiveItem, InternetArchiveMetadata, InternetArchiveFile
from config import get_settings

logger = structlog.get_logger()


class InternetArchiveClient:
    """Client for interacting with Internet Archive APIs."""

    def __init__(self, session: Optional[aiohttp.ClientSession] = None):
        self.settings = get_settings()
        self._session = session
        self._owns_session = session is None

    async def __aenter__(self):
        if self._session is None:
            self._session = aiohttp.ClientSession(
                headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    "Accept": "application/json",
                }
            )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._owns_session and self._session:
            await self._session.close()

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError("Client not initialized. Use async with.")
        return self._session

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
    )
    async def _fetch_collection_page(self, page: int, hits_per_page: int) -> dict:
        """Fetch a single page of the LibriVox collection."""
        url = f"{self.settings.ia_base_url}{self.settings.ia_search_endpoint}"
        params = {
            "page_type": "collection_details",
            "page_target": "librivoxaudio",
            "hits_per_page": hits_per_page,
            "page": page,
            "sort": "downloads:desc",
            "aggregations": "false",
        }

        logger.info("Fetching collection page", page=page, hits_per_page=hits_per_page)

        async with self.session.get(url, params=params) as response:
            response.raise_for_status()
            return await response.json()

    async def fetch_top_books(
        self, max_books: int, offset: int = 0, exclude_collections: bool = True
    ) -> AsyncIterator[InternetArchiveItem]:
        """Fetch top downloaded books from LibriVox collection.

        Args:
            max_books: Maximum number of books to fetch
            offset: Number of books to skip before yielding (for resumption)
            exclude_collections: Whether to exclude collection items

        Yields:
            InternetArchiveItem for each book
        """
        hits_per_page = self.settings.hits_per_page
        page = 1
        fetched = 0
        skipped = 0
        seen_titles: set[str] = set()

        while fetched < max_books:
            data = await self._fetch_collection_page(page, hits_per_page)

            hits = data.get("response", {}).get("body", {}).get("hits", {}).get("hits", [])

            if not hits:
                logger.info("No more hits found", page=page)
                break

            for hit in hits:
                if fetched >= max_books:
                    break

                fields = hit.get("fields", {})

                # Skip collections
                if exclude_collections and fields.get("mediatype") == "collection":
                    logger.debug(
                        "Skipping collection item",
                        identifier=fields.get("identifier"),
                    )
                    continue

                # Skip items without audio
                if fields.get("mediatype") != "audio":
                    continue

                # Normalize title for deduplication
                title = fields.get("title", "").strip().lower()
                # Remove common suffixes for dedup
                title_normalized = title
                for suffix in [
                    "(version 2)",
                    "(version 3)",
                    "(version 4)",
                    "version 2",
                    "version 3",
                    "version 4",
                    "(dramatic reading)",
                    "dramatic reading",
                    "(solo)",
                    "solo",
                ]:
                    title_normalized = title_normalized.replace(suffix, "").strip()

                # Skip duplicates
                if title_normalized in seen_titles:
                    logger.debug(
                        "Skipping duplicate title",
                        title=fields.get("title"),
                        identifier=fields.get("identifier"),
                    )
                    continue

                seen_titles.add(title_normalized)

                # Skip books until we've passed the offset
                if skipped < offset:
                    skipped += 1
                    logger.debug(
                        "Skipping book (offset)",
                        count=skipped,
                        identifier=fields.get("identifier"),
                    )
                    continue

                item = InternetArchiveItem(
                    identifier=fields.get("identifier", ""),
                    title=fields.get("title", ""),
                    description=fields.get("description"),
                    creator=fields.get("creator"),
                    subject=fields.get("subject"),
                    language=fields.get("language"),
                    date=fields.get("date"),
                    year=fields.get("year"),
                    downloads=fields.get("downloads"),
                    avg_rating=fields.get("avg_rating"),
                    num_reviews=fields.get("num_reviews"),
                    mediatype=fields.get("mediatype"),
                )

                fetched += 1
                logger.info(
                    "Found book",
                    count=fetched,
                    identifier=item.identifier,
                    title=item.title,
                    downloads=item.downloads,
                )

                yield item

            # Rate limiting
            await asyncio.sleep(self.settings.request_delay_seconds)
            page += 1

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
    )
    async def fetch_item_metadata(self, identifier: str) -> InternetArchiveMetadata:
        """Fetch detailed metadata for a specific item.

        Args:
            identifier: The Internet Archive item identifier

        Returns:
            InternetArchiveMetadata with full item details
        """
        url = f"{self.settings.ia_base_url}/metadata/{identifier}"

        logger.info("Fetching item metadata", identifier=identifier)

        async with self.session.get(url) as response:
            response.raise_for_status()
            data = await response.json()

        files = [InternetArchiveFile(**f) for f in data.get("files", [])]

        return InternetArchiveMetadata(
            metadata=data.get("metadata", {}),
            files=files,
            server=data.get("server"),
            dir=data.get("dir"),
        )

    def get_download_url(self, identifier: str, filename: str) -> str:
        """Get the download URL for a file.

        Args:
            identifier: The Internet Archive item identifier
            filename: The filename to download

        Returns:
            Full download URL
        """
        return f"{self.settings.ia_base_url}/download/{identifier}/{filename}"


async def test_client():
    """Test the Internet Archive client."""
    async with InternetArchiveClient() as client:
        count = 0
        async for book in client.fetch_top_books(max_books=5):
            print(f"Book: {book.title} by {book.author}")
            print(f"  Downloads: {book.downloads}")
            print(f"  Language: {book.language_code}")

            # Fetch full metadata
            metadata = await client.fetch_item_metadata(book.identifier)
            print(f"  MP3 files: {len(metadata.mp3_files)}")
            print(f"  Total duration: {metadata.total_duration_seconds}s")
            if metadata.cover_image:
                print(f"  Cover: {metadata.cover_image.name}")
            print()

            count += 1

        print(f"Total books found: {count}")


if __name__ == "__main__":
    asyncio.run(test_client())
