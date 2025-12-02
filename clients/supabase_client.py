"""Supabase client for storing audiobook metadata."""

from __future__ import annotations
import json
from typing import Optional, List
from supabase import create_client, Client
from tenacity import retry, stop_after_attempt, wait_exponential
import structlog

from config import get_settings
from models import AudiobookRecord

logger = structlog.get_logger()


class SupabaseClient:
    """Client for interacting with Supabase audiobooks table."""

    def __init__(self):
        self.settings = get_settings()
        self._client: Optional[Client] = None

    def __enter__(self):
        self._client = create_client(
            self.settings.supabase_url,
            self.settings.supabase_key,
        )
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass  # Supabase client doesn't need cleanup

    @property
    def client(self) -> Client:
        if self._client is None:
            raise RuntimeError("Client not initialized. Use with statement.")
        return self._client

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
    )
    def insert_audiobook(self, record: AudiobookRecord) -> dict:
        """Insert an audiobook record into the database.

        Args:
            record: AudiobookRecord to insert

        Returns:
            Inserted record data
        """
        data = record.to_supabase_dict()

        # Convert chapters list to JSON string if present
        if data.get("chapters"):
            data["chapters"] = json.dumps(data["chapters"])

        # Convert other JSONB fields
        for field in ["sales_specs", "enrichments", "thumbnails", "visibility_specs", "attributes", "series_positions"]:
            if data.get(field):
                data[field] = json.dumps(data[field])

        logger.info(
            "Inserting audiobook",
            document_id=record.document_id,
            title=record.title,
        )

        result = (
            self.client.table("audiobooks")
            .insert(data)
            .execute()
        )

        logger.info(
            "Inserted audiobook successfully",
            document_id=record.document_id,
        )

        return result.data[0] if result.data else {}

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
    )
    def upsert_audiobook(self, record: AudiobookRecord) -> dict:
        """Upsert an audiobook record (insert or update on conflict).

        Args:
            record: AudiobookRecord to upsert

        Returns:
            Upserted record data
        """
        data = record.to_supabase_dict()

        # Convert chapters list to JSON string if present
        if data.get("chapters"):
            data["chapters"] = json.dumps(data["chapters"])

        # Convert other JSONB fields
        for field in ["sales_specs", "enrichments", "thumbnails", "visibility_specs", "attributes", "series_positions"]:
            if data.get(field):
                data[field] = json.dumps(data[field])

        logger.info(
            "Upserting audiobook",
            document_id=record.document_id,
            title=record.title,
        )

        result = (
            self.client.table("audiobooks")
            .upsert(data, on_conflict="document_id")
            .execute()
        )

        logger.info(
            "Upserted audiobook successfully",
            document_id=record.document_id,
        )

        return result.data[0] if result.data else {}

    def check_exists(self, document_id: str) -> bool:
        """Check if an audiobook with the given document_id exists.

        Args:
            document_id: The document ID to check

        Returns:
            True if exists, False otherwise
        """
        result = (
            self.client.table("audiobooks")
            .select("document_id")
            .eq("document_id", document_id)
            .limit(1)
            .execute()
        )

        return len(result.data) > 0

    def get_by_document_id(self, document_id: str) -> Optional[dict]:
        """Get an audiobook by document ID.

        Args:
            document_id: The document ID to fetch

        Returns:
            Record data or None if not found
        """
        result = (
            self.client.table("audiobooks")
            .select("*")
            .eq("document_id", document_id)
            .limit(1)
            .execute()
        )

        return result.data[0] if result.data else None

    def get_by_isbn(self, isbn: str) -> Optional[dict]:
        """Get an audiobook by ISBN.

        Args:
            isbn: The ISBN to search for

        Returns:
            Record data or None if not found
        """
        result = (
            self.client.table("audiobooks")
            .select("*")
            .eq("isbn13", isbn)
            .limit(1)
            .execute()
        )

        return result.data[0] if result.data else None

    def count_by_supplier(self, supplier: str) -> int:
        """Count audiobooks by supplier.

        Args:
            supplier: Supplier name to count

        Returns:
            Number of audiobooks from this supplier
        """
        result = (
            self.client.table("audiobooks")
            .select("id", count="exact")
            .eq("supplier", supplier)
            .execute()
        )

        return result.count or 0

    def batch_insert(self, records: List[AudiobookRecord]) -> List[dict]:
        """Insert multiple audiobook records.

        Args:
            records: List of AudiobookRecord to insert

        Returns:
            List of inserted record data
        """
        all_data = []
        for record in records:
            data = record.to_supabase_dict()

            # Convert chapters list to JSON string if present
            if data.get("chapters"):
                data["chapters"] = json.dumps(data["chapters"])

            # Convert other JSONB fields
            for field in ["sales_specs", "enrichments", "thumbnails", "visibility_specs", "attributes", "series_positions"]:
                if data.get(field):
                    data[field] = json.dumps(data[field])

            all_data.append(data)

        logger.info("Batch inserting audiobooks", count=len(records))

        result = (
            self.client.table("audiobooks")
            .insert(all_data)
            .execute()
        )

        logger.info("Batch insert completed", inserted=len(result.data) if result.data else 0)

        return result.data if result.data else []

