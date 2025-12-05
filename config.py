"""Configuration settings for the audiobook scraper."""

from __future__ import annotations
from pathlib import Path
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from functools import lru_cache


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Supabase (optional - only needed if not using --skip-db)
    supabase_url: Optional[str] = None
    supabase_key: Optional[str] = None

    # Local file storage (default output directory)
    local_output_dir: Path = Path("publicdomain")

    # Google Cloud Storage paths (for generating URIs - files are uploaded separately)
    # All files go to: gs://radiantprod-processed-books/librivox/eaudio/{isbn}/
    gcs_bucket: str = "radiantprod-processed-books"
    gcs_base_path: str = "librivox/eaudio"

    # Public bucket for cover images
    gcs_covers_bucket: str = "radiantprod-book-covers"

    # Local directory for cover images (separate from book files)
    local_covers_dir: Path = Path("cover-images")

    # Firebase/Firestore project name for document_name field
    firestore_project: str = "speechifymobile"

    # OpenAI
    openai_api_key: str
    openai_model: str = "gpt-4o-mini"

    # Scraper settings
    max_books: int = 150
    hits_per_page: int = 50
    request_delay_seconds: float = 1.0
    download_chunk_size: int = 8192
    max_concurrent_downloads: int = 3
    max_retries: int = 3

    # Internet Archive
    ia_base_url: str = "https://archive.org"
    ia_search_endpoint: str = "/services/search/beta/page_production/"

    # Document ID prefix for public domain books
    document_id_prefix: str = "pr_eaudio_"

    # Supplier name for public domain books
    supplier_name: str = "librivox"
    publisher_name: str = "LibriVox"


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
