"""Client modules for external services."""

from clients.internet_archive import InternetArchiveClient
from clients.openai_enricher import OpenAIEnricher
from clients.local_file_saver import LocalFileSaver
from clients.supabase_client import SupabaseClient

# GCS uploader is optional and commented out
# Uncomment if you want to upload directly to GCS
# from clients.gcs_uploader import GCSUploader

__all__ = [
    "InternetArchiveClient",
    "OpenAIEnricher",
    "LocalFileSaver",
    "SupabaseClient",
    # "GCSUploader",
]
