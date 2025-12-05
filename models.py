"""Data models for the audiobook scraper."""

from __future__ import annotations
from pydantic import BaseModel, Field, computed_field
from datetime import datetime
from typing import Any, Optional
import hashlib
import uuid


class Chapter(BaseModel):
    """Model for an audiobook chapter."""

    title: str
    content_uri: str
    duration_seconds: int


class Thumbnails(BaseModel):
    """Model for book cover thumbnails."""

    large: Optional[str] = None
    preview: Optional[str] = None
    thumbnail: Optional[str] = None


class SalesSpecs(BaseModel):
    """Sales specifications for the audiobook."""

    pricing: dict = Field(default_factory=lambda: {"prices": []})
    supplier: dict = Field(default_factory=dict)
    publisher: dict = Field(default_factory=dict)
    availability: dict = Field(default_factory=dict)


class VisibilitySpecs(BaseModel):
    """Visibility specifications."""

    search: str = "PUBLIC"


class Enrichments(BaseModel):
    """Enrichment data from external sources."""

    url: Optional[str] = None
    ratingsCount: Optional[int] = None
    ratingsAggregate: Optional[float] = None


class InternetArchiveItem(BaseModel):
    """Model for an item from Internet Archive search results."""

    identifier: str
    title: str
    description: Optional[str] = None
    creator: Optional[Any] = None  # Can be list[str] or str
    subject: Optional[list[str]] = None
    language: Optional[list[str]] = None
    date: Optional[str] = None
    year: Optional[int] = None
    downloads: Optional[int] = None
    avg_rating: Optional[float] = None
    num_reviews: Optional[int] = None
    mediatype: Optional[str] = None

    @property
    def author(self) -> Optional[str]:
        """Get author as a string."""
        if not self.creator:
            return None
        if isinstance(self.creator, list):
            return "; ".join(self.creator)
        return self.creator

    @property
    def language_code(self) -> Optional[str]:
        """Get primary language code."""
        if not self.language:
            return None
        lang = self.language[0] if isinstance(self.language, list) else self.language
        # Map common language codes
        lang_map = {
            "eng": "English",
            "en": "English",
            "english": "English",
            "de": "German",
            "deu": "German",
            "ger": "German",
            "german": "German",
            "fr": "French",
            "fra": "French",
            "fre": "French",
            "french": "French",
            "es": "Spanish",
            "spa": "Spanish",
            "spanish": "Spanish",
        }
        return lang_map.get(lang.lower(), lang.capitalize())


class InternetArchiveFile(BaseModel):
    """Model for a file from Internet Archive metadata."""

    name: str
    source: str
    format: Optional[str] = None
    size: Optional[Any] = None  # Can be str or int
    length: Optional[Any] = None  # Can be str or float
    title: Optional[str] = None
    track: Optional[Any] = None  # Can be str or int
    creator: Optional[str] = None
    album: Optional[str] = None

    @property
    def is_original_mp3(self) -> bool:
        """Check if this is an original MP3 file."""
        return (
            self.source == "original"
            and self.name.endswith(".mp3")
            and "64kb" not in self.name.lower()
        )

    @property
    def is_cover_image(self) -> bool:
        """Check if this is a cover image."""
        return (
            self.name.endswith((".jpg", ".jpeg", ".png"))
            and self.source == "original"
            and "thumb" not in self.name.lower()
            and "__ia_thumb" not in self.name
        )

    @property
    def duration_seconds(self) -> int:
        """Get duration in seconds."""
        if self.length is None:
            return 0
        try:
            return int(float(self.length))
        except (ValueError, TypeError):
            return 0

    @property
    def size_bytes(self) -> int:
        """Get size in bytes."""
        if self.size is None:
            return 0
        try:
            return int(self.size)
        except (ValueError, TypeError):
            return 0


class InternetArchiveMetadata(BaseModel):
    """Model for Internet Archive item metadata."""

    metadata: dict
    files: list[InternetArchiveFile] = Field(default_factory=list)
    server: Optional[str] = None
    dir: Optional[str] = None

    @property
    def identifier(self) -> str:
        return self.metadata.get("identifier", "")

    @property
    def title(self) -> str:
        return self.metadata.get("title", "")

    @property
    def description(self) -> Optional[str]:
        return self.metadata.get("description")

    @property
    def creator(self) -> Optional[str]:
        creator = self.metadata.get("creator")
        if isinstance(creator, list):
            return "; ".join(creator)
        return creator

    @property
    def language(self) -> Optional[str]:
        lang = self.metadata.get("language")
        if isinstance(lang, list):
            return lang[0] if lang else None
        return lang

    @property
    def year(self) -> Optional[int]:
        year = self.metadata.get("year")
        if year:
            try:
                return int(year)
            except (ValueError, TypeError):
                pass
        return None

    @property
    def subjects(self) -> list[str]:
        subj = self.metadata.get("subject", [])
        if isinstance(subj, str):
            return [s.strip() for s in subj.split(";")]
        return subj if subj else []

    @property
    def runtime(self) -> Optional[str]:
        return self.metadata.get("runtime")

    @property
    def mp3_files(self) -> list[InternetArchiveFile]:
        """Get original MP3 files sorted by track number."""
        mp3s = [f for f in self.files if f.is_original_mp3]

        def parse_track(track) -> int:
            """Parse track number which might be '1', '1/12', or similar."""
            if not track:
                return 0
            track_str = str(track)
            # Handle "1/12" format (track 1 of 12)
            if "/" in track_str:
                track_str = track_str.split("/")[0]
            try:
                return int(track_str)
            except (ValueError, TypeError):
                return 0

        return sorted(mp3s, key=lambda x: parse_track(x.track))

    @property
    def cover_image(self) -> Optional[InternetArchiveFile]:
        """Get the cover image file."""
        covers = [f for f in self.files if f.is_cover_image]
        if covers:
            # Prefer larger files (usually better quality)
            return max(covers, key=lambda x: x.size_bytes)
        return None

    @property
    def total_duration_seconds(self) -> int:
        """Calculate total duration from MP3 files."""
        return sum(f.duration_seconds for f in self.mp3_files)


class AudiobookRecord(BaseModel):
    """Model matching the Supabase audiobooks table schema."""

    # Required fields - id and document_id use the same UUID
    id: str  # UUID string (primary key)
    document_id: str  # Same as id
    title: str

    # Optional text fields
    document_name: Optional[str] = None  # Left null for public domain books
    display_name: Optional[str] = None
    author: Optional[str] = None
    isbn13: Optional[str] = None
    language_code: Optional[str] = None
    type: str = "audiobook"
    uri: Optional[str] = None  # Source URL where audiobook was downloaded from
    description_html: Optional[str] = None
    author_biography: Optional[str] = None
    narrator: Optional[str] = None
    narrator_biography: Optional[str] = None
    supplier: Optional[str] = None
    publisher_name: Optional[str] = None
    imprint_name: Optional[str] = None
    currency: str = "USD"
    edition_type_code: Optional[str] = None
    copyright_holder: Optional[str] = None
    sample_audio_url: Optional[str] = None
    search_visibility: str = "PUBLIC"
    publication_date: Optional[str] = None
    event_id: Optional[str] = None
    operation: Optional[str] = None

    # Integer fields
    publication_year: Optional[int] = None
    duration_seconds: Optional[int] = None
    edition_number: Optional[int] = None

    # Numeric fields
    price: Optional[float] = None

    # Array fields
    series_names: Optional[list] = None
    genres: Optional[list] = None
    keywords: Optional[list] = None
    tags: Optional[list] = None
    country_codes: Optional[list] = None

    # JSONB fields
    chapters: Optional[list] = None
    sales_specs: Optional[dict] = None
    enrichments: Optional[dict] = None
    thumbnails: Optional[dict] = None
    visibility_specs: Optional[dict] = None
    attributes: Optional[dict] = None
    series_positions: Optional[dict] = None

    # Boolean
    from_product_collection: Optional[bool] = None
    is_public: bool = True  # True for all public domain books

    @staticmethod
    def generate_uuid(identifier: str) -> str:
        """Generate a deterministic UUID from the Internet Archive identifier.

        Uses UUID v5 with a namespace to ensure the same identifier always
        produces the same UUID. This UUID is used for both id and document_id.
        """
        namespace = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")  # URL namespace
        return str(uuid.uuid5(namespace, f"internet-archive:{identifier}"))

    @computed_field
    @property
    def created_at(self) -> datetime:
        return datetime.utcnow()

    @computed_field
    @property
    def updated_at(self) -> datetime:
        return datetime.utcnow()

    def to_supabase_dict(self) -> dict:
        """Convert to dictionary for Supabase insertion."""
        data = self.model_dump(exclude={"created_at", "updated_at"})
        # Supabase will auto-set created_at and updated_at
        return {k: v for k, v in data.items() if v is not None}


class ScrapedBook(BaseModel):
    """Intermediate model for a scraped book before processing."""

    ia_identifier: str
    ia_metadata: InternetArchiveMetadata
    generated_isbn: str
    chapters_to_download: list  # List of (url, filename, duration) tuples
    cover_url: Optional[str] = None
    cover_filename: Optional[str] = None

    @staticmethod
    def generate_isbn(identifier: str) -> str:
        """Generate a unique ISBN-like identifier for LibriVox books.

        Since LibriVox books don't have real ISBNs, we generate a unique
        13-digit identifier based on the Internet Archive identifier.
        Format: 979 + 10 digits from hash (979 prefix indicates non-ISBN)
        """
        hash_digest = hashlib.sha256(identifier.encode()).hexdigest()
        # Take first 10 characters and convert to digits
        numeric_hash = "".join(str(int(c, 16) % 10) for c in hash_digest[:10])
        return f"979{numeric_hash}"
