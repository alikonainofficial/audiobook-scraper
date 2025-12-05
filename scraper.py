"""Main scraper orchestrator for LibriVox audiobooks."""

from __future__ import annotations
import asyncio
import argparse
import logging
import sys
from typing import Optional

import structlog
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from rich.table import Table

from config import get_settings
from models import AudiobookRecord, ScrapedBook
from clients.internet_archive import InternetArchiveClient
from clients.openai_enricher import OpenAIEnricher
from clients.local_file_saver import LocalFileSaver
from clients.supabase_client import SupabaseClient

# GCS upload is optional and commented out for now
# from clients.gcs_uploader import GCSUploader

# Configure structured logging
structlog.configure(
    processors=[
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.dev.ConsoleRenderer(),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
    context_class=dict,
    logger_factory=structlog.PrintLoggerFactory(),
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger()
console = Console()


class LibriVoxScraper:
    """Main scraper class for LibriVox audiobooks."""

    def __init__(
        self,
        max_books: int = 150,
        offset: int = 0,
        dry_run: bool = False,
        skip_download: bool = False,
        skip_db: bool = False,
    ):
        self.settings = get_settings()
        self.max_books = max_books
        self.offset = offset
        self.dry_run = dry_run
        self.skip_download = skip_download
        self.skip_db = skip_db

        self.stats = {
            "books_found": 0,
            "books_processed": 0,
            "books_skipped": 0,
            "books_failed": 0,
            "chapters_saved": 0,
            "covers_saved": 0,
        }

    async def run(self):
        """Run the scraper."""
        console.print("\n[bold blue]LibriVox Audiobook Scraper[/bold blue]")
        console.print(f"Target: {self.max_books} books (offset: {self.offset})")
        console.print(f"Dry run: {self.dry_run}")
        console.print(f"Skip download: {self.skip_download}")
        console.print(f"Skip DB: {self.skip_db}")
        console.print(f"Output directory: {self.settings.local_output_dir}\n")

        if self.dry_run:
            console.print(
                "[yellow]⚠️  DRY RUN MODE - No files will be downloaded or records inserted[/yellow]\n"
            )

        async with InternetArchiveClient() as ia_client:
            enricher = OpenAIEnricher()

            # Use local file saver instead of GCS uploader
            if not self.skip_download:
                file_saver = LocalFileSaver(session=ia_client._session)
                await file_saver.__aenter__()
            else:
                file_saver = None

            # GCS upload is commented out - files are saved locally instead
            # if not self.skip_upload:
            #     gcs_uploader = GCSUploader(session=ia_client._session)
            #     await gcs_uploader.__aenter__()
            # else:
            #     gcs_uploader = None

            if not self.skip_db:
                supabase = SupabaseClient()
                supabase.__enter__()
            else:
                supabase = None

            try:
                await self._process_books(ia_client, enricher, file_saver, supabase)
            finally:
                if file_saver:
                    await file_saver.__aexit__(None, None, None)
                # GCS cleanup commented out
                # if gcs_uploader:
                #     await gcs_uploader.__aexit__(None, None, None)
                if supabase:
                    supabase.__exit__(None, None, None)

        self._print_summary()

    async def _process_books(
        self,
        ia_client: InternetArchiveClient,
        enricher: OpenAIEnricher,
        file_saver: Optional[LocalFileSaver],
        supabase: Optional[SupabaseClient],
    ):
        """Process books from the Internet Archive."""
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("[cyan]Processing books...", total=self.max_books)

            async for item in ia_client.fetch_top_books(
                max_books=self.max_books, offset=self.offset
            ):
                self.stats["books_found"] += 1

                try:
                    progress.update(
                        task,
                        description=f"[cyan]Processing: {item.title[:50]}...",
                    )

                    # Fetch full metadata
                    metadata = await ia_client.fetch_item_metadata(item.identifier)

                    # Generate ISBN and UUID (used for both id and document_id)
                    isbn = ScrapedBook.generate_isbn(item.identifier)
                    record_id = AudiobookRecord.generate_uuid(item.identifier)

                    # Check if already exists in DB (by ISBN)
                    if supabase and supabase.get_by_isbn(isbn):
                        logger.info(
                            "Book already exists, skipping",
                            isbn=isbn,
                            title=item.title,
                        )
                        self.stats["books_skipped"] += 1
                        progress.advance(task)
                        continue

                    # Enrich metadata with OpenAI
                    enriched = await enricher.enrich_metadata(metadata)
                    if enriched is None:
                        logger.info(
                            "Book marked for skipping",
                            identifier=item.identifier,
                            title=item.title,
                        )
                        self.stats["books_skipped"] += 1
                        progress.advance(task)
                        continue

                    # Prepare chapter data
                    chapters = []
                    chapter_urls = []
                    for i, mp3 in enumerate(metadata.mp3_files, 1):
                        url = ia_client.get_download_url(item.identifier, mp3.name)
                        chapter_title = mp3.title or f"Track {i}"
                        # content_uri uses GCS path format (files uploaded separately)
                        gcs_uri = f"gs://{self.settings.gcs_bucket}/{self.settings.gcs_base_path}/{isbn}/{isbn}-{i}.mp3"
                        chapters.append(
                            {
                                "title": chapter_title,
                                "content_uri": gcs_uri,
                                "duration_seconds": mp3.duration_seconds,
                            }
                        )
                        chapter_urls.append((url, i))

                    # Get cover URL
                    cover_url = None
                    if metadata.cover_image:
                        cover_url = ia_client.get_download_url(
                            item.identifier, metadata.cover_image.name
                        )

                    # Download and save files locally if not dry run
                    if not self.dry_run and file_saver and not self.skip_download:
                        chapter_paths, cover_path = await file_saver.save_book_files(
                            isbn=isbn,
                            chapter_urls=chapter_urls,
                            cover_url=cover_url,
                        )
                        self.stats["chapters_saved"] += len(chapter_paths)
                        if cover_path:
                            self.stats["covers_saved"] += 1

                    # GCS upload code commented out - using local file saver instead
                    # if not self.dry_run and gcs_uploader and not self.skip_upload:
                    #     chapter_uris, cover_uri = await gcs_uploader.upload_book_files(
                    #         isbn=isbn,
                    #         chapter_urls=chapter_urls,
                    #         cover_url=cover_url,
                    #     )
                    #     self.stats["chapters_uploaded"] += len(chapter_uris)
                    #     if cover_uri:
                    #         self.stats["covers_uploaded"] += 1

                    # Get the source URL for this book
                    source_url = f"{self.settings.ia_base_url}/details/{item.identifier}"

                    # Build audiobook record
                    record = self._build_record(
                        item=item,
                        metadata=metadata,
                        enriched=enriched,
                        isbn=isbn,
                        record_id=record_id,
                        source_url=source_url,
                        chapters=chapters,
                    )

                    # Insert into database if not dry run
                    if not self.dry_run and supabase and not self.skip_db:
                        supabase.upsert_audiobook(record)

                    self.stats["books_processed"] += 1
                    logger.info(
                        "Successfully processed book",
                        isbn=isbn,
                        title=item.title,
                        chapters=len(chapters),
                    )

                except Exception as e:
                    logger.error(
                        "Failed to process book",
                        identifier=item.identifier,
                        error=str(e),
                        exc_info=True,
                    )
                    self.stats["books_failed"] += 1

                progress.advance(task)

                # Small delay between books
                await asyncio.sleep(0.5)

    def _build_record(
        self,
        item,
        metadata,
        enriched: dict,
        isbn: str,
        record_id: str,
        source_url: str,
        chapters: list,
    ) -> AudiobookRecord:
        """Build an AudiobookRecord from scraped data."""
        # Build thumbnails - public GCS bucket URL
        thumbnails = None
        if metadata.cover_image:
            cover_url = (
                f"https://storage.googleapis.com/{self.settings.gcs_covers_bucket}/{isbn}.jpg"
            )
            thumbnails = {
                "large": cover_url,
                "preview": cover_url,
                "thumbnail": cover_url,
            }

        # Build sales specs (free for public domain)
        sales_specs = {
            "pricing": {"prices": [{"amount": 0, "description": "free", "currencyCode": "USD"}]},
            "supplier": {"id": self.settings.supplier_name},
            "publisher": {
                "imprintDisplayName": self.settings.publisher_name,
                "publisherDisplayName": self.settings.publisher_name,
            },
            "availability": {
                "countryCodes": ["US", "CA", "GB", "AU", "NZ", "IE"],  # English-speaking countries
                "publishingStatus": {"type": "available", "description": "Active"},
            },
        }

        # Build enrichments (matching expected schema)
        enrichments = None
        if item.avg_rating or item.num_reviews or item.downloads:
            enrichments = {
                "source": "internet_archive",
                "ratingsCount": item.num_reviews,
                "ratingsAggregate": item.avg_rating,
                "downloads": item.downloads,
            }

        # Map language
        language_code = item.language_code or "English"

        # Series info
        series_names = None
        series_positions = None
        if enriched.get("series_name"):
            series_names = [enriched["series_name"]]
            if enriched.get("series_position"):
                series_positions = {enriched["series_name"]: enriched["series_position"]}

        return AudiobookRecord(
            id=record_id,
            document_id=record_id,  # Same as id
            document_name=None,  # Not needed for public domain books
            title=enriched.get("title_cleaned") or item.title,
            display_name=enriched.get("title_cleaned") or item.title,
            author=enriched.get("author_cleaned") or item.author,
            isbn13=isbn,
            language_code=language_code,
            publication_year=metadata.year,
            type="audiobook",
            uri=source_url,  # Internet Archive source URL
            description_html=enriched.get("description_cleaned") or metadata.description,
            narrator=enriched.get("narrator"),
            supplier=self.settings.supplier_name,
            publisher_name=self.settings.publisher_name,
            imprint_name=self.settings.publisher_name,
            price=0,
            currency="USD",
            duration_seconds=metadata.total_duration_seconds,
            edition_type_code="Unabridged",
            country_codes=["US", "CA", "GB", "AU", "NZ", "IE"],
            search_visibility="PUBLIC",
            genres=enriched.get("genres"),
            keywords=enriched.get("keywords"),
            tags=metadata.subjects[:20] if metadata.subjects else None,
            chapters=chapters,
            sales_specs=sales_specs,
            enrichments=enrichments,
            thumbnails=thumbnails,
            visibility_specs={"search": "PUBLIC"},
            series_names=series_names,
            series_positions=series_positions,
            is_public=True,
            operation="INSERT",
        )

    def _print_summary(self):
        """Print a summary of the scraping run."""
        console.print("\n")

        table = Table(title="Scraping Summary")
        table.add_column("Metric", style="cyan")
        table.add_column("Value", style="green")

        table.add_row("Books Found", str(self.stats["books_found"]))
        table.add_row("Books Processed", str(self.stats["books_processed"]))
        table.add_row("Books Skipped", str(self.stats["books_skipped"]))
        table.add_row("Books Failed", str(self.stats["books_failed"]))
        table.add_row("Chapters Saved", str(self.stats["chapters_saved"]))
        table.add_row("Covers Saved", str(self.stats["covers_saved"]))

        console.print(table)
        console.print(f"\n[green]Files saved to: {self.settings.local_output_dir}/[/green]\n")


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description="Scrape LibriVox audiobooks from Internet Archive")
    parser.add_argument(
        "--max-books",
        type=int,
        default=150,
        help="Maximum number of books to scrape (default: 150)",
    )
    parser.add_argument(
        "--offset",
        type=int,
        default=0,
        help="Number of books to skip (for resuming from a previous run)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run without downloading files or inserting records",
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip file downloads (useful for testing metadata processing)",
    )
    # Keep --skip-upload as an alias for backwards compatibility
    parser.add_argument(
        "--skip-upload",
        action="store_true",
        dest="skip_download",
        help="(Deprecated: use --skip-download) Skip file downloads",
    )
    parser.add_argument(
        "--skip-db",
        action="store_true",
        help="Skip database insertions",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Enable verbose logging",
    )

    args = parser.parse_args()

    # Set log level
    import logging

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
    )

    scraper = LibriVoxScraper(
        max_books=args.max_books,
        offset=args.offset,
        dry_run=args.dry_run,
        skip_download=args.skip_download,
        skip_db=args.skip_db,
    )

    try:
        asyncio.run(scraper.run())
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted by user[/yellow]")
        sys.exit(1)
    except Exception as e:
        console.print(f"\n[red]Error: {e}[/red]")
        logger.exception("Scraper failed")
        sys.exit(1)


if __name__ == "__main__":
    main()
