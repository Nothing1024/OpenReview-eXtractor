#!/usr/bin/env python3
"""
ORX - OpenReview eXtractor (Batch Mode)

Batch extraction with multi-format storage: SQLite + CSV.

Outputs:
    - openreview.db          SQLite database (full data)
    - openreview_full.csv    CSV with paper info + review scores
    - openreview_top1000.csv CSV with first 1000 records
    - temp_csv/              Checkpoint files during extraction

Usage:
    python batch_extractor.py <forum_ids_file> [output_dir]

Examples:
    python batch_extractor.py forum_ids.txt ./data
    python batch_extractor.py ids_1000.txt ./data
"""

import csv
import json
import os
import sqlite3
import sys
import time
from dataclasses import asdict
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError

# Import from existing extractor
from openreview_extractor import (
    OpenReviewExtractor,
    build_api_url,
    PaperMetadata,
    Review,
    Comment,
)


# ============== SQLite Schema ==============

SCHEMA = """
-- Papers table
CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY,
    forum TEXT,
    title TEXT,
    authors TEXT,  -- JSON array
    abstract TEXT,
    keywords TEXT,  -- JSON array
    tldr TEXT,
    primary_area TEXT,
    pdf_url TEXT,
    supplementary_url TEXT,
    venue TEXT,
    submission_number INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Reviews table
CREATE TABLE IF NOT EXISTS reviews (
    id TEXT PRIMARY KEY,
    paper_id TEXT,
    reviewer_id TEXT,
    summary TEXT,
    soundness INTEGER,
    presentation INTEGER,
    contribution INTEGER,
    strengths TEXT,
    weaknesses TEXT,
    questions TEXT,
    rating INTEGER,
    confidence INTEGER,
    flag_for_ethics_review TEXT,  -- JSON array
    timestamp INTEGER,
    FOREIGN KEY (paper_id) REFERENCES papers(id)
);

-- Comments table
CREATE TABLE IF NOT EXISTS comments (
    id TEXT PRIMARY KEY,
    paper_id TEXT,
    author_id TEXT,
    author_type TEXT,
    title TEXT,
    content TEXT,
    reply_to TEXT,
    reply_to_reviewer TEXT,
    part_info TEXT,
    timestamp INTEGER,
    FOREIGN KEY (paper_id) REFERENCES papers(id)
);

-- Meta info table
CREATE TABLE IF NOT EXISTS meta_info (
    paper_id TEXT PRIMARY KEY,
    total_notes INTEGER,
    num_reviews INTEGER,
    num_comments INTEGER,
    avg_rating REAL,
    min_rating INTEGER,
    max_rating INTEGER,
    avg_confidence REAL,
    FOREIGN KEY (paper_id) REFERENCES papers(id)
);

-- Create indexes
CREATE INDEX IF NOT EXISTS idx_reviews_paper ON reviews(paper_id);
CREATE INDEX IF NOT EXISTS idx_comments_paper ON comments(paper_id);
CREATE INDEX IF NOT EXISTS idx_papers_area ON papers(primary_area);
CREATE INDEX IF NOT EXISTS idx_meta_rating ON meta_info(avg_rating);
"""


class BatchExtractor:
    """Batch extract and store OpenReview data."""

    def __init__(self, output_dir: str = "."):
        self.output_dir = output_dir
        os.makedirs(output_dir, exist_ok=True)

        # Initialize SQLite
        self.db_path = os.path.join(output_dir, "openreview.db")
        self.conn = sqlite3.connect(self.db_path)
        self._init_db()

        # CSV data buffer
        self.csv_rows = []

    def _init_db(self):
        """Initialize SQLite database."""
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def _fetch_paper(self, forum_id: str) -> dict | None:
        """Fetch and extract data for a single paper."""
        url = build_api_url(forum_id)
        req = Request(url, headers={'User-Agent': 'OpenReview-BatchExtractor/1.0'})

        try:
            with urlopen(req, timeout=30) as response:
                raw_data = json.loads(response.read().decode('utf-8'))
        except (HTTPError, URLError) as e:
            return None

        extractor = OpenReviewExtractor(raw_data)
        return extractor.to_dict()

    def _save_to_sqlite(self, data: dict):
        """Save extracted data to SQLite."""
        paper = data.get('paper')
        if not paper:
            return

        paper_id = paper['id']

        # Insert paper
        self.conn.execute("""
            INSERT OR REPLACE INTO papers
            (id, forum, title, authors, abstract, keywords, tldr,
             primary_area, pdf_url, supplementary_url, venue, submission_number)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            paper_id,
            paper['forum'],
            paper['title'],
            json.dumps(paper['authors']),
            paper['abstract'],
            json.dumps(paper['keywords']),
            paper['tldr'],
            paper['primary_area'],
            paper['pdf_url'],
            paper['supplementary_url'],
            paper['venue'],
            paper['submission_number']
        ))

        # Insert reviews
        for review in data.get('reviews', []):
            self.conn.execute("""
                INSERT OR REPLACE INTO reviews
                (id, paper_id, reviewer_id, summary, soundness, presentation,
                 contribution, strengths, weaknesses, questions, rating,
                 confidence, flag_for_ethics_review, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                review['id'],
                paper_id,
                review['reviewer_id'],
                review['summary'],
                review['soundness'],
                review['presentation'],
                review['contribution'],
                review['strengths'],
                review['weaknesses'],
                review['questions'],
                review['rating'],
                review['confidence'],
                json.dumps(review['flag_for_ethics_review']),
                review['timestamp']
            ))

        # Insert comments
        for comment in data.get('comments', []):
            self.conn.execute("""
                INSERT OR REPLACE INTO comments
                (id, paper_id, author_id, author_type, title, content,
                 reply_to, reply_to_reviewer, part_info, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                comment['id'],
                paper_id,
                comment['author_id'],
                comment['author_type'],
                comment['title'],
                comment['content'],
                comment['reply_to'],
                comment['reply_to_reviewer'],
                comment['part_info'],
                comment['timestamp']
            ))

        # Insert meta info
        meta = data.get('meta_info', {})
        summary = meta.get('review_summary', {})
        self.conn.execute("""
            INSERT OR REPLACE INTO meta_info
            (paper_id, total_notes, num_reviews, num_comments,
             avg_rating, min_rating, max_rating, avg_confidence)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            paper_id,
            meta.get('total_notes', 0),
            meta.get('num_reviews', 0),
            meta.get('num_comments', 0),
            summary.get('avg_rating', 0),
            summary.get('min_rating', 0),
            summary.get('max_rating', 0),
            summary.get('avg_confidence', 0)
        ))

        self.conn.commit()

    def _build_csv_row(self, data: dict) -> dict | None:
        """Build a flat CSV row from extracted data."""
        paper = data.get('paper')
        if not paper:
            return None

        row = {
            'forum_id': paper['forum'],
            'title': paper['title'],
            'authors': '; '.join(paper['authors']) if paper['authors'] else '',
            'abstract': paper['abstract'],
            'keywords': '; '.join(paper['keywords']) if paper['keywords'] else '',
            'tldr': paper['tldr'],
            'primary_area': paper['primary_area'],
            'pdf_url': paper['pdf_url'],
            'supplementary_url': paper['supplementary_url'],
            'venue': paper['venue'],
            'submission_number': paper['submission_number'],
        }

        # Add meta info
        meta = data.get('meta_info', {})
        summary = meta.get('review_summary', {})
        row['num_reviews'] = meta.get('num_reviews', 0)
        row['num_comments'] = meta.get('num_comments', 0)
        row['avg_rating'] = summary.get('avg_rating', '')
        row['min_rating'] = summary.get('min_rating', '')
        row['max_rating'] = summary.get('max_rating', '')
        row['avg_confidence'] = summary.get('avg_confidence', '')

        # Add review columns (up to 6 reviewers)
        reviews = data.get('reviews', [])
        for i in range(6):
            prefix = f'review{i+1}_'
            if i < len(reviews):
                r = reviews[i]
                row[f'{prefix}reviewer_id'] = r['reviewer_id']
                row[f'{prefix}rating'] = r['rating']
                row[f'{prefix}confidence'] = r['confidence']
                row[f'{prefix}soundness'] = r['soundness']
                row[f'{prefix}presentation'] = r['presentation']
                row[f'{prefix}contribution'] = r['contribution']
                row[f'{prefix}summary'] = r['summary']
                row[f'{prefix}strengths'] = r['strengths']
                row[f'{prefix}weaknesses'] = r['weaknesses']
                row[f'{prefix}questions'] = r['questions']
            else:
                row[f'{prefix}reviewer_id'] = ''
                row[f'{prefix}rating'] = ''
                row[f'{prefix}confidence'] = ''
                row[f'{prefix}soundness'] = ''
                row[f'{prefix}presentation'] = ''
                row[f'{prefix}contribution'] = ''
                row[f'{prefix}summary'] = ''
                row[f'{prefix}strengths'] = ''
                row[f'{prefix}weaknesses'] = ''
                row[f'{prefix}questions'] = ''

        return row

    def _save_checkpoint(self, count: int):
        """Save checkpoint CSV to temp directory."""
        if not self.csv_rows:
            return

        # Create temp directory
        temp_dir = os.path.join(self.output_dir, "temp_csv")
        os.makedirs(temp_dir, exist_ok=True)

        fieldnames = list(self.csv_rows[0].keys())
        checkpoint_path = os.path.join(temp_dir, f"openreview_{count}.csv")

        with open(checkpoint_path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(self.csv_rows)
        print(f"Checkpoint saved: {checkpoint_path} ({len(self.csv_rows)} rows)")

    def _save_final_csv(self):
        """Save final CSV files."""
        if not self.csv_rows:
            return

        # Get fieldnames from first row
        fieldnames = list(self.csv_rows[0].keys())

        # Full CSV
        full_csv_path = os.path.join(self.output_dir, "openreview_full.csv")
        with open(full_csv_path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(self.csv_rows)
        print(f"Saved full CSV: {full_csv_path} ({len(self.csv_rows)} rows)")

        # Top 1000 CSV
        top1000_csv_path = os.path.join(self.output_dir, "openreview_top1000.csv")
        with open(top1000_csv_path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(self.csv_rows[:1000])
        print(f"Saved top 1000 CSV: {top1000_csv_path}")

    def extract_batch(self, forum_ids: list[str], delay: float = 0.3,
                      checkpoint_interval: int = 100) -> dict:
        """
        Extract data for multiple forum IDs.

        Args:
            forum_ids: List of forum IDs
            delay: Delay between requests (seconds)
            checkpoint_interval: Save CSV checkpoint every N papers

        Returns:
            Statistics dict
        """
        total = len(forum_ids)
        success = 0
        failed = 0
        failed_ids = []

        print(f"Starting batch extraction of {total} papers...")
        print(f"Output directory: {self.output_dir}")
        print(f"SQLite: {self.db_path}")
        print("-" * 50)

        for i, forum_id in enumerate(forum_ids, 1):
            # Progress
            if i % 50 == 0 or i == total:
                print(f"[{i}/{total}] Progress: {i/total*100:.1f}% | Success: {success} | Failed: {failed}")

            # Fetch and process
            try:
                data = self._fetch_paper(forum_id)

                if data and data.get('paper'):
                    # Save to SQLite
                    self._save_to_sqlite(data)

                    # Build CSV row
                    csv_row = self._build_csv_row(data)
                    if csv_row:
                        self.csv_rows.append(csv_row)

                    success += 1
                else:
                    failed += 1
                    failed_ids.append(forum_id)

            except Exception as e:
                failed += 1
                failed_ids.append(forum_id)
                print(f"  Error [{forum_id}]: {e}")

            # Rate limiting
            if i < total:
                time.sleep(delay)

            # Checkpoint CSV
            if i % checkpoint_interval == 0:
                self._save_checkpoint(i)

        # Final save
        self._save_final_csv()

        # Save failed IDs
        if failed_ids:
            failed_path = os.path.join(self.output_dir, "failed_ids.txt")
            with open(failed_path, 'w') as f:
                for fid in failed_ids:
                    f.write(f"{fid}\n")
            print(f"Saved failed IDs: {failed_path}")

        # Close database
        self.conn.close()

        print("-" * 50)
        print(f"Extraction complete!")
        print(f"  Total: {total}")
        print(f"  Success: {success}")
        print(f"  Failed: {failed}")

        return {
            'total': total,
            'success': success,
            'failed': failed,
            'failed_ids': failed_ids
        }


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    ids_file = sys.argv[1]
    output_dir = sys.argv[2] if len(sys.argv) > 2 else "./data"

    # Load forum IDs
    with open(ids_file, 'r') as f:
        forum_ids = [line.strip() for line in f if line.strip() and not line.startswith('#')]

    print(f"Loaded {len(forum_ids)} forum IDs from {ids_file}")

    # Run extraction
    extractor = BatchExtractor(output_dir)
    stats = extractor.extract_batch(forum_ids)

    print(f"\nOutput files:")
    print(f"  - {output_dir}/openreview.db (SQLite)")
    print(f"  - {output_dir}/openreview_full.csv (all records)")
    print(f"  - {output_dir}/openreview_top1000.csv (first 1000)")


if __name__ == '__main__':
    main()
