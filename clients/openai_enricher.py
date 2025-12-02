"""OpenAI-based data enrichment and validation."""

from __future__ import annotations
import json
from typing import Optional
from openai import AsyncOpenAI
import structlog

from config import get_settings
from models import InternetArchiveMetadata

logger = structlog.get_logger()

ENRICHMENT_PROMPT = """You are a metadata specialist for audiobooks. Analyze the following audiobook metadata from LibriVox and provide enriched, structured data.

Audiobook Information:
- Title: {title}
- Author: {author}
- Description: {description}
- Subjects: {subjects}
- Language: {language}
- Year: {year}
- Number of chapters: {num_chapters}
- Total duration: {duration} seconds

Your task:
1. Determine appropriate genres (1-3 genres from standard audiobook categories)
2. Extract or generate relevant keywords (5-10 keywords)
3. Clean up the author name if needed (remove dates, normalize format)
4. If the narrator is mentioned in the description, extract it
5. Identify if this is part of a series (if mentioned)
6. Determine if this book has sufficient metadata to be included (valid title, valid content)

Respond with a JSON object containing:
{{
    "valid": true/false (whether this book should be included - must have title and at least some chapters),
    "skip_reason": null or "reason for skipping",
    "title_cleaned": "cleaned title",
    "author_cleaned": "author name without dates or extra info",
    "narrator": "narrator name if found, null otherwise",
    "genres": ["genre1", "genre2"],
    "keywords": ["keyword1", "keyword2", ...],
    "series_name": null or "series name if applicable",
    "series_position": null or number if applicable,
    "description_cleaned": "cleaned HTML description (keep it concise, remove librivox-specific references)"
}}

Respond ONLY with the JSON object, no markdown or additional text."""


class OpenAIEnricher:
    """Enriches audiobook metadata using OpenAI."""

    def __init__(self):
        self.settings = get_settings()
        self.client = AsyncOpenAI(api_key=self.settings.openai_api_key)

    async def enrich_metadata(self, metadata: InternetArchiveMetadata) -> Optional[dict]:
        """Enrich audiobook metadata using OpenAI.

        Args:
            metadata: Raw metadata from Internet Archive

        Returns:
            Enriched metadata dict or None if book should be skipped
        """
        # Basic validation first
        if not metadata.title:
            logger.warning("Skipping book without title", identifier=metadata.identifier)
            return None

        if not metadata.mp3_files:
            logger.warning(
                "Skipping book without MP3 files",
                identifier=metadata.identifier,
                title=metadata.title,
            )
            return None

        # Build prompt
        subjects = ", ".join(metadata.subjects) if metadata.subjects else "None"
        description = metadata.description or "No description available"
        # Truncate description if too long
        if len(description) > 2000:
            description = description[:2000] + "..."

        prompt = ENRICHMENT_PROMPT.format(
            title=metadata.title,
            author=metadata.creator or "Unknown",
            description=description,
            subjects=subjects,
            language=metadata.language or "Unknown",
            year=metadata.year or "Unknown",
            num_chapters=len(metadata.mp3_files),
            duration=metadata.total_duration_seconds,
        )

        try:
            logger.info(
                "Enriching metadata with OpenAI",
                identifier=metadata.identifier,
                title=metadata.title,
            )

            response = await self.client.chat.completions.create(
                model=self.settings.openai_model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are a helpful assistant that responds only with valid JSON.",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.3,
                max_tokens=1000,
            )

            content = response.choices[0].message.content
            if not content:
                logger.error("Empty response from OpenAI", identifier=metadata.identifier)
                return None

            # Clean up response (remove markdown if present)
            content = content.strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[1]
                content = content.rsplit("```", 1)[0]

            enriched = json.loads(content)

            if not enriched.get("valid", True):
                logger.info(
                    "Book marked as invalid by OpenAI",
                    identifier=metadata.identifier,
                    reason=enriched.get("skip_reason"),
                )
                return None

            logger.info(
                "Successfully enriched metadata",
                identifier=metadata.identifier,
                genres=enriched.get("genres"),
            )

            return enriched

        except json.JSONDecodeError as e:
            logger.error(
                "Failed to parse OpenAI response",
                identifier=metadata.identifier,
                error=str(e),
            )
            # Fall back to basic metadata
            return self._create_fallback_enrichment(metadata)

        except Exception as e:
            logger.error(
                "OpenAI enrichment failed",
                identifier=metadata.identifier,
                error=str(e),
            )
            # Fall back to basic metadata
            return self._create_fallback_enrichment(metadata)

    def _create_fallback_enrichment(self, metadata: InternetArchiveMetadata) -> dict:
        """Create basic enrichment when OpenAI fails."""
        return {
            "valid": True,
            "skip_reason": None,
            "title_cleaned": metadata.title,
            "author_cleaned": metadata.creator,
            "narrator": None,
            "genres": ["Audiobook"],
            "keywords": metadata.subjects[:10] if metadata.subjects else [],
            "series_name": None,
            "series_position": None,
            "description_cleaned": metadata.description,
        }
