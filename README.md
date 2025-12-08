# LibriVox Audiobook Scraper

A Python scraper that fetches public domain audiobooks from the Internet Archive's LibriVox collection, enriches metadata using OpenAI, saves audio files locally (or optionally to Google Cloud Storage), and stores the catalog in Supabase.

## What It Does

1. **Fetches** the top downloaded audiobooks from the [LibriVox collection](https://archive.org/details/librivoxaudio) on Internet Archive
2. **Deduplicates** by title (filters out "version 2", "dramatic reading" variants, etc.)
3. **Enriches metadata** via OpenAI (cleans titles/authors, extracts genres, keywords, narrators, series info)
4. **Downloads & saves** MP3 chapters and cover images locally (GCS upload optional)
5. **Stores** structured audiobook records in a Supabase database (optional)

## Architecture

```
┌─────────────────────┐     ┌──────────────────┐     ┌─────────────────┐
│  Internet Archive   │────▶│   OpenAI API     │────▶│  Local Storage  │
│  (LibriVox source)  │     │  (enrichment)    │     │  (default)      │
└─────────────────────┘     └──────────────────┘     └─────────────────┘
                                     │                       │
                                     ▼                       ▼ (optional)
                            ┌──────────────────┐     ┌─────────────────┐
                            │    Supabase      │     │  Google Cloud   │
                            │   (metadata DB)  │     │  Storage (GCS)  │
                            └──────────────────┘     └─────────────────┘
```

### Project Structure

```
audiobooks-scraper/
├── scraper.py              # Main orchestrator
├── config.py               # Settings via pydantic-settings
├── models.py               # Pydantic data models
├── clients/
│   ├── internet_archive.py # IA API client (async)
│   ├── openai_enricher.py  # OpenAI metadata enrichment
│   ├── local_file_saver.py # Local filesystem storage (default)
│   ├── gcs_uploader.py     # GCS upload client (optional)
│   └── supabase_client.py  # Supabase DB client
├── utils/
│   └── logging_config.py   # Structured logging setup
├── pyproject.toml
├── requirements.txt
└── env.template
```

## Setup

### Prerequisites

- Python 3.13+ required
- OpenAI API key (required for metadata enrichment)
- Supabase project with an `audiobooks` table (optional)
- Google Cloud service account with Storage Admin permissions (optional, for GCS upload)

### 1. Install Dependencies

**Using uv (recommended):**

```bash
cd audiobooks-scraper
uv sync
```

**Or using pip:**

```bash
cd audiobooks-scraper
python3 -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Optional: Install GCS support with `uv sync --extra gcs` or `pip install google-cloud-storage>=2.19.0`

### 2. Configure Environment

```bash
cp env.template .env
```

Edit `.env` with your credentials:

```bash
# Required
OPENAI_API_KEY=sk-your-openai-api-key

# Optional: Supabase (only needed without --skip-db)
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_KEY=your-supabase-service-key

# Optional: Local output directory (default: publicdomain)
LOCAL_OUTPUT_DIR=publicdomain
```

### 3. Supabase Table Schema (Optional)

The scraper expects an `audiobooks` table if not using `--skip-db`. Key columns:

| Column             | Type    | Notes                                                        |
| ------------------ | ------- | ------------------------------------------------------------ |
| `id`               | uuid    | Primary key (generated deterministically from IA identifier) |
| `document_id`      | uuid    | Same value as `id`                                           |
| `document_name`    | text    | Null for public domain books                                 |
| `title`            | text    |                                                              |
| `author`           | text    |                                                              |
| `isbn13`           | text    | Generated from IA identifier hash                            |
| `uri`              | text    | Internet Archive source URL                                  |
| `chapters`         | jsonb   | Array of `{title, content_uri, duration_seconds}`            |
| `thumbnails`       | jsonb   | `{large, preview, thumbnail}` public GCS URLs                |
| `genres`           | text[]  |                                                              |
| `keywords`         | text[]  |                                                              |
| `duration_seconds` | integer | Total runtime (sum of all chapters)                          |
| `sales_specs`      | jsonb   | Pricing, availability                                        |
| `enrichments`      | jsonb   | Source, ratings, downloads                                   |
| `is_public`        | boolean | True for all public domain books                             |

## Usage

### Basic Run

```bash
uv run python scraper.py
```

Scrapes up to 150 books (default), saves files locally, inserts to Supabase.

### CLI Options

```bash
uv run python scraper.py --help
```

| Flag              | Description                                            |
| ----------------- | ------------------------------------------------------ |
| `--max-books N`   | Limit to N books (default: 150)                        |
| `--offset N`      | Skip first N books (for resuming a previous run)       |
| `--dry-run`       | No downloads, no DB writes—just logs what would happen |
| `--skip-download` | Skip file downloads                                    |
| `--skip-db`       | Skip Supabase inserts                                  |
| `-v, --verbose`   | Debug logging                                          |

### Examples

```bash
# Test run without any side effects
uv run python scraper.py --max-books 5 --dry-run

# Scrape metadata only (no downloads)
uv run python scraper.py --max-books 50 --skip-download

# Full production run (local storage + Supabase)
uv run python scraper.py --max-books 500

# Resume from book 50, scrape next 100
uv run python scraper.py --max-books 100 --offset 50

# Metadata enrichment only (no storage, no DB)
uv run python scraper.py --max-books 100 --skip-download --skip-db
```

## Configuration Reference

All settings can be overridden via environment variables:

| Variable                   | Default      | Description                             |
| -------------------------- | ------------ | --------------------------------------- |
| `OPENAI_API_KEY`           | (required)   | OpenAI API key                          |
| `OPENAI_MODEL`             | gpt-4o-mini  | Model for enrichment                    |
| `LOCAL_OUTPUT_DIR`         | publicdomain | Local output directory for audio files  |
| `LOCAL_COVERS_DIR`         | cover-images | Local output directory for cover images |
| `MAX_BOOKS`                | 150          | Books to scrape per run                 |
| `HITS_PER_PAGE`            | 50           | IA API pagination size                  |
| `REQUEST_DELAY_SECONDS`    | 1.0          | Delay between IA requests               |
| `MAX_CONCURRENT_DOWNLOADS` | 3            | Parallel chapter downloads              |
| `MAX_RETRIES`              | 3            | Retry count for failed requests         |
| `SUPABASE_URL`             | (optional)   | Supabase project URL                    |
| `SUPABASE_KEY`             | (optional)   | Supabase service key                    |

### GCS Configuration (Optional)

To enable GCS upload instead of local storage:

1. Uncomment `google-cloud-storage` in `requirements.txt`
2. Update `scraper.py` to use `GCSUploader` instead of `LocalFileSaver`
3. Configure these environment variables:

| Variable                         | Default                       | Description                    |
| -------------------------------- | ----------------------------- | ------------------------------ |
| `GOOGLE_APPLICATION_CREDENTIALS` | -                             | Path to service account JSON   |
| `GCS_BUCKET`                     | `radiantprod-processed-books` | Bucket for audio files         |
| `GCS_BASE_PATH`                  | `librivox/eaudio`             | Path prefix in bucket          |
| `GCS_COVERS_BUCKET`              | `radiantprod-book-covers`     | Public bucket for cover images |

Cover image URLs are stored as public GCS URLs: `https://storage.googleapis.com/{GCS_COVERS_BUCKET}/{isbn}.jpg`

## Dependencies

| Package           | Min Version | Purpose                        |
| ----------------- | ----------- | ------------------------------ |
| openai            | 1.58.1      | Metadata enrichment (v1.x API) |
| supabase          | 2.11.0      | Database storage               |
| pydantic          | 2.10.4      | Data validation                |
| pydantic-settings | 2.7.0       | Environment config             |
| aiohttp           | 3.11.11     | Async HTTP client              |
| aiofiles          | 24.1.0      | Async file I/O                 |
| tenacity          | 9.0.0       | Retry logic                    |
| structlog         | 24.4.0      | Structured logging             |
| rich              | 13.9.4      | Progress bars and tables       |
| requests          | 2.32.3      | Sync HTTP client               |
| tqdm              | 4.67.2      | Progress display               |
| python-dotenv     | 1.0.1       | Environment loading            |

Optional:
| google-cloud-storage | 2.19.0 | GCS upload support |

## How It Works

### ID Generation

The scraper generates deterministic identifiers from the Internet Archive identifier:

```python
# UUID (for id and document_id): deterministic UUID v5
uuid = uuid5(URL_NAMESPACE, f"internet-archive:{ia_identifier}")

# ISBN: 979 + 10 digits from SHA256 hash
# 979 prefix = "bookland" for non-ISBN identifiers
isbn = "979" + sha256(ia_identifier)[:10]
```

Both `id` and `document_id` use the same UUID value.

### Metadata Enrichment

OpenAI analyzes each book's raw metadata and returns:

- Cleaned title/author (removes dates, normalizes format)
- 1-3 genre classifications
- 5-10 relevant keywords
- Narrator name (if mentioned in description)
- Series information (if applicable)
- Validity flag (skip books with insufficient metadata)

### File Naming

Audio files are saved locally:

```
{output_dir}/{isbn}/
├── {isbn}-1.mp3      # Chapter 1
├── {isbn}-2.mp3      # Chapter 2
└── ...
```

Cover images are saved separately:

```
{covers_dir}/{isbn}.jpg
```

In the database, cover URLs point to the public GCS bucket:

```
https://storage.googleapis.com/{gcs_covers_bucket}/{isbn}.jpg
```

## Error Handling

- **Retries**: All API calls use exponential backoff (3 attempts)
- **Skipping**: Books without MP3 files or valid titles are skipped
- **Fallback enrichment**: If OpenAI fails, basic metadata is preserved
- **Existing check**: Books already in Supabase are skipped (by ISBN)
- **Local deduplication**: Existing files are not re-downloaded

## Logging

Structured JSON logging via `structlog`:

```json
{
  "event": "Found book",
  "count": 1,
  "identifier": "pride_prejudice",
  "title": "Pride and Prejudice",
  "downloads": 500000,
  "timestamp": "2025-12-02T10:30:00Z"
}
```

At the end of each run, a summary table is printed:

```
┌─────────────────────┬───────┐
│ Metric              │ Value │
├─────────────────────┼───────┤
│ Books Found         │ 150   │
│ Books Processed     │ 142   │
│ Books Skipped       │ 5     │
│ Books Failed        │ 3     │
│ Chapters Saved      │ 1847  │
│ Covers Saved        │ 142   │
└─────────────────────┴───────┘
```

## License

The scraped content (LibriVox audiobooks) is public domain. This scraper code is internal tooling.
