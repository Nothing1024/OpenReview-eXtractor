#!/usr/bin/env python3
"""
ORX - OpenReview eXtractor

Core extractor for OpenReview paper reviews and discussions.
Extracts paper metadata, reviews, comments from OpenReview API.

Usage:
    python openreview_extractor.py <forum_id> [output_dir]
    python openreview_extractor.py --batch <id1,id2,...> [output_dir]
    python openreview_extractor.py --file <ids.txt> [output_dir]

Examples:
    python openreview_extractor.py FPLNSx1jmL ./output
    python openreview_extractor.py --batch FPLNSx1jmL,uq6UWRgzMr ./output
    python openreview_extractor.py --file forum_ids.txt ./output
"""

import json
import re
import sys
from dataclasses import dataclass, field, asdict
from typing import Optional
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError


@dataclass
class PaperMetadata:
    """Paper basic information."""
    id: str
    forum: str
    title: str
    authors: list[str]
    abstract: str
    keywords: list[str]
    tldr: str
    primary_area: str
    pdf_url: str
    supplementary_url: str
    venue: str
    submission_number: int


@dataclass
class Review:
    """Individual review from a reviewer."""
    id: str
    reviewer_id: str
    summary: str
    soundness: int
    presentation: int
    contribution: int
    strengths: str
    weaknesses: str
    questions: str
    rating: int
    confidence: int
    flag_for_ethics_review: list[str]
    timestamp: int


@dataclass
class Comment:
    """Official comment or discussion post."""
    id: str
    author_id: str
    author_type: str  # 'authors', 'reviewer', 'area_chair', etc.
    title: str
    content: str
    reply_to: str
    reply_to_reviewer: str  # Target reviewer ID extracted from title or reply chain
    part_info: str  # e.g., "Part 1/3" if multi-part response
    timestamp: int


@dataclass
class DiscussionThread:
    """A discussion thread grouped by reviewer."""
    reviewer_id: str
    review_id: str
    comments: list[Comment] = field(default_factory=list)


@dataclass
class ExtractedData:
    """Complete extracted data structure."""
    paper: Optional[PaperMetadata] = None
    reviews: list[Review] = field(default_factory=list)
    comments: list[Comment] = field(default_factory=list)
    discussion_threads: list[DiscussionThread] = field(default_factory=list)
    general_comments: list[Comment] = field(default_factory=list)
    meta_info: dict = field(default_factory=dict)


class OpenReviewExtractor:
    """Extracts and structures data from OpenReview API responses."""

    def __init__(self, data: dict):
        """
        Initialize extractor with raw API response.

        Args:
            data: Raw JSON response from OpenReview API
        """
        self.raw_data = data
        self.notes = data.get('notes', [])
        self.count = data.get('count', 0)

    @classmethod
    def from_url(cls, url: str) -> 'OpenReviewExtractor':
        """
        Fetch data from URL and create extractor.

        Args:
            url: OpenReview API URL

        Returns:
            OpenReviewExtractor instance
        """
        req = Request(url, headers={'User-Agent': 'OpenReview-Extractor/1.0'})
        try:
            with urlopen(req, timeout=30) as response:
                data = json.loads(response.read().decode('utf-8'))
        except HTTPError as e:
            raise RuntimeError(f"HTTP Error {e.code}: {e.reason}")
        except URLError as e:
            raise RuntimeError(f"URL Error: {e.reason}")
        return cls(data)

    @classmethod
    def from_file(cls, filepath: str) -> 'OpenReviewExtractor':
        """Load from local JSON file."""
        with open(filepath, 'r', encoding='utf-8') as f:
            return cls(json.load(f))

    def _get_value(self, content: dict, key: str, default=None):
        """Extract value from OpenReview content structure."""
        if key in content:
            val = content[key]
            if isinstance(val, dict) and 'value' in val:
                return val['value']
            return val
        return default

    def _parse_signature(self, signatures: list[str]) -> tuple[str, str]:
        """
        Parse signature to extract ID and type.

        Returns:
            Tuple of (id, type) e.g. ('Reviewer_2hWE', 'reviewer')
        """
        if not signatures:
            return ('unknown', 'unknown')

        sig = signatures[0]

        # Extract reviewer ID
        if 'Reviewer_' in sig:
            match = re.search(r'Reviewer_(\w+)', sig)
            if match:
                return (f"Reviewer_{match.group(1)}", 'reviewer')

        # Extract area chair
        if 'Area_Chair' in sig:
            match = re.search(r'Area_Chair[_s]?(\w*)', sig)
            if match:
                return (f"Area_Chair_{match.group(1)}" if match.group(1) else 'Area_Chair', 'area_chair')

        # Authors
        if '/Authors' in sig:
            return ('Authors', 'authors')

        # Senior Area Chair
        if 'Senior_Area_Chair' in sig:
            return ('Senior_Area_Chair', 'senior_area_chair')

        # Program Chairs
        if 'Program_Chair' in sig:
            return ('Program_Chairs', 'program_chairs')

        return (sig.split('/')[-1], 'other')

    def _extract_submission_number(self, invitations: list[str]) -> int:
        """Extract submission number from invitation string."""
        for inv in invitations:
            match = re.search(r'Submission(\d+)', inv)
            if match:
                return int(match.group(1))
        return 0

    def _parse_reviewer_from_title(self, title: str) -> tuple[str, str]:
        """
        Extract reviewer ID and part info from comment title.

        Args:
            title: Comment title like "Response to Reviewer 76SK [Part 1/3]"

        Returns:
            Tuple of (reviewer_id, part_info) e.g. ('Reviewer_76SK', 'Part 1/3')
        """
        reviewer_id = ''
        part_info = ''

        # Match "Response to Reviewer XXXX" or "Reviewer XXXX"
        reviewer_match = re.search(r'Reviewer[\s_](\w+)', title, re.IGNORECASE)
        if reviewer_match:
            reviewer_id = f"Reviewer_{reviewer_match.group(1)}"

        # Match "[Part X/Y]" or "[PartX/Y]" or "(Part X/Y)"
        part_match = re.search(r'[\[\(]?\s*Part\s*(\d+)\s*/\s*(\d+)\s*[\]\)]?', title, re.IGNORECASE)
        if part_match:
            part_info = f"Part {part_match.group(1)}/{part_match.group(2)}"

        return reviewer_id, part_info

    def _build_note_id_map(self) -> dict[str, str]:
        """
        Build a mapping from note ID to reviewer ID.

        Returns:
            Dict mapping note ID to reviewer ID
        """
        id_to_reviewer = {}

        # First, map review IDs to their reviewer
        for note in self.notes:
            invitations = note.get('invitations', [])
            if any('Official_Review' in inv for inv in invitations):
                reviewer_id, _ = self._parse_signature(note.get('signatures', []))
                id_to_reviewer[note.get('id', '')] = reviewer_id

        return id_to_reviewer

    def extract_paper(self) -> Optional[PaperMetadata]:
        """Extract paper metadata from submission note."""
        for note in self.notes:
            invitations = note.get('invitations', [])
            # Look for main submission
            is_submission = any(
                ('Submission' in inv or 'Full_Submission' in inv)
                and 'Comment' not in inv
                and 'Review' not in inv
                for inv in invitations
            )

            if not is_submission:
                continue

            content = note.get('content', {})
            forum_id = note.get('forum', '')

            # Extract authors from signatures or content
            authors = []
            if 'authors' in content:
                authors = self._get_value(content, 'authors', [])

            # Build correct URLs using forum ID (only if field exists in API response)
            pdf_url = ''
            if self._get_value(content, 'pdf', ''):
                pdf_url = f"https://openreview.net/pdf?id={forum_id}"

            supplementary_url = ''
            if self._get_value(content, 'supplementary_material', ''):
                supplementary_url = f"https://openreview.net/attachment?id={forum_id}&name=supplementary_material"

            return PaperMetadata(
                id=note.get('id', ''),
                forum=forum_id,
                title=self._get_value(content, 'title', 'Unknown'),
                authors=authors if isinstance(authors, list) else [],
                abstract=self._get_value(content, 'abstract', ''),
                keywords=self._get_value(content, 'keywords', []) or [],
                tldr=self._get_value(content, 'TLDR', ''),
                primary_area=self._get_value(content, 'primary_area', ''),
                pdf_url=pdf_url,
                supplementary_url=supplementary_url,
                venue=self._get_value(content, 'venue', ''),
                submission_number=self._extract_submission_number(invitations)
            )

        return None

    def extract_reviews(self) -> list[Review]:
        """Extract all official reviews."""
        reviews = []

        for note in self.notes:
            invitations = note.get('invitations', [])
            if not any('Official_Review' in inv for inv in invitations):
                continue

            content = note.get('content', {})
            reviewer_id, _ = self._parse_signature(note.get('signatures', []))

            # Parse rating - handle various formats
            rating_val = self._get_value(content, 'rating', '0')
            if isinstance(rating_val, str):
                match = re.search(r'(\d+)', rating_val)
                rating = int(match.group(1)) if match else 0
            else:
                rating = int(rating_val) if rating_val else 0

            review = Review(
                id=note.get('id', ''),
                reviewer_id=reviewer_id,
                summary=self._get_value(content, 'summary', ''),
                soundness=self._get_value(content, 'soundness', 0) or 0,
                presentation=self._get_value(content, 'presentation', 0) or 0,
                contribution=self._get_value(content, 'contribution', 0) or 0,
                strengths=self._get_value(content, 'strengths', ''),
                weaknesses=self._get_value(content, 'weaknesses', ''),
                questions=self._get_value(content, 'questions', ''),
                rating=rating,
                confidence=self._get_value(content, 'confidence', 0) or 0,
                flag_for_ethics_review=self._get_value(content, 'flag_for_ethics_review', []) or [],
                timestamp=note.get('cdate', 0)
            )
            reviews.append(review)

        # Sort by timestamp (oldest first)
        reviews.sort(key=lambda r: r.timestamp)
        return reviews

    def extract_comments(self) -> list[Comment]:
        """Extract all official comments and discussions."""
        comments = []
        id_to_reviewer = self._build_note_id_map()

        # First pass: collect all comments and their basic info
        raw_comments = []
        for note in self.notes:
            invitations = note.get('invitations', [])
            if not any('Official_Comment' in inv for inv in invitations):
                continue

            content = note.get('content', {})
            author_id, author_type = self._parse_signature(note.get('signatures', []))
            title = self._get_value(content, 'title', '')
            reply_to = note.get('replyto', '')

            # Parse reviewer from title
            target_reviewer, part_info = self._parse_reviewer_from_title(title)

            # If author is a reviewer, they're responding in their own thread
            if author_type == 'reviewer' and not target_reviewer:
                target_reviewer = author_id

            raw_comments.append({
                'note': note,
                'author_id': author_id,
                'author_type': author_type,
                'title': title,
                'reply_to': reply_to,
                'target_reviewer': target_reviewer,
                'part_info': part_info
            })

        # Build a map of comment IDs to their target reviewers
        comment_id_to_reviewer = dict(id_to_reviewer)
        for rc in raw_comments:
            if rc['target_reviewer']:
                comment_id_to_reviewer[rc['note'].get('id', '')] = rc['target_reviewer']

        # Second pass: resolve reply chains
        for rc in raw_comments:
            if not rc['target_reviewer'] and rc['reply_to'] in comment_id_to_reviewer:
                rc['target_reviewer'] = comment_id_to_reviewer[rc['reply_to']]
                # Update the map for downstream comments
                comment_id_to_reviewer[rc['note'].get('id', '')] = rc['target_reviewer']

        # Build final comment objects
        for rc in raw_comments:
            comment = Comment(
                id=rc['note'].get('id', ''),
                author_id=rc['author_id'],
                author_type=rc['author_type'],
                title=rc['title'],
                content=self._get_value(rc['note'].get('content', {}), 'comment', ''),
                reply_to=rc['reply_to'],
                reply_to_reviewer=rc['target_reviewer'],
                part_info=rc['part_info'],
                timestamp=rc['note'].get('cdate', 0)
            )
            comments.append(comment)

        # Sort by timestamp
        comments.sort(key=lambda c: c.timestamp)
        return comments

    def build_discussion_threads(self, reviews: list[Review], comments: list[Comment]) -> tuple[list[DiscussionThread], list[Comment]]:
        """
        Build discussion threads grouped by reviewer.

        Returns:
            Tuple of (discussion_threads, general_comments)
        """
        # Create a thread for each reviewer
        threads_by_reviewer: dict[str, DiscussionThread] = {}
        review_id_map = {r.reviewer_id: r.id for r in reviews}

        for review in reviews:
            threads_by_reviewer[review.reviewer_id] = DiscussionThread(
                reviewer_id=review.reviewer_id,
                review_id=review.id,
                comments=[]
            )

        general_comments = []

        for comment in comments:
            target = comment.reply_to_reviewer
            if target and target in threads_by_reviewer:
                threads_by_reviewer[target].comments.append(comment)
            else:
                general_comments.append(comment)

        # Sort comments within each thread by timestamp
        for thread in threads_by_reviewer.values():
            thread.comments.sort(key=lambda c: c.timestamp)

        # Return threads sorted by reviewer ID
        threads = sorted(threads_by_reviewer.values(), key=lambda t: t.reviewer_id)
        return threads, general_comments

    def extract_all(self) -> ExtractedData:
        """Extract all information and return structured data."""
        reviews = self.extract_reviews()
        comments = self.extract_comments()
        discussion_threads, general_comments = self.build_discussion_threads(reviews, comments)

        result = ExtractedData(
            paper=self.extract_paper(),
            reviews=reviews,
            comments=comments,
            discussion_threads=discussion_threads,
            general_comments=general_comments,
            meta_info={
                'total_notes': self.count,
                'extracted_notes': len(self.notes),
                'num_reviews': 0,
                'num_comments': 0,
                'review_summary': {}
            }
        )

        # Update meta info
        result.meta_info['num_reviews'] = len(result.reviews)
        result.meta_info['num_comments'] = len(result.comments)

        # Calculate review statistics
        if result.reviews:
            ratings = [r.rating for r in result.reviews if r.rating > 0]
            confidences = [r.confidence for r in result.reviews if r.confidence > 0]
            result.meta_info['review_summary'] = {
                'avg_rating': sum(ratings) / len(ratings) if ratings else 0,
                'min_rating': min(ratings) if ratings else 0,
                'max_rating': max(ratings) if ratings else 0,
                'avg_confidence': sum(confidences) / len(confidences) if confidences else 0,
                'ratings': ratings,
                'confidences': confidences
            }

        return result

    def to_dict(self) -> dict:
        """Convert extracted data to dictionary."""
        data = self.extract_all()

        # Convert discussion threads
        threads_dict = []
        for thread in data.discussion_threads:
            threads_dict.append({
                'reviewer_id': thread.reviewer_id,
                'review_id': thread.review_id,
                'comments': [asdict(c) for c in thread.comments]
            })

        return {
            'paper': asdict(data.paper) if data.paper else None,
            'reviews': [asdict(r) for r in data.reviews],
            'comments': [asdict(c) for c in data.comments],
            'discussion_threads': threads_dict,
            'general_comments': [asdict(c) for c in data.general_comments],
            'meta_info': data.meta_info
        }

    def to_json(self, indent: int = 2) -> str:
        """Convert extracted data to JSON string."""
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    def save(self, filepath: str, indent: int = 2) -> None:
        """Save extracted data to JSON file."""
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(self.to_json(indent=indent))
        print(f"Data saved to: {filepath}")


BASE_URL = "https://api2.openreview.net/notes"
DEFAULT_PARAMS = {
    "count": "true",
    "details": "writable,signatures,invitation,presentation,tags",
    "domain": "ICLR.cc/2026/Conference",
    "limit": "1000",
    "trash": "true"
}


def build_api_url(forum_id: str, base_url: str = BASE_URL, params: dict = None) -> str:
    """
    Build API URL for a given forum ID.

    Args:
        forum_id: The paper's forum ID
        base_url: API base URL
        params: Optional custom params (uses DEFAULT_PARAMS if not provided)

    Returns:
        Complete API URL
    """
    from urllib.parse import urlencode
    p = dict(params or DEFAULT_PARAMS)
    p["forum"] = forum_id
    return f"{base_url}?{urlencode(p)}"


def extract_single(forum_id: str, output_dir: str = ".", verbose: bool = True) -> dict:
    """
    Extract data for a single forum ID.

    Args:
        forum_id: The paper's forum ID
        output_dir: Directory to save output
        verbose: Print progress info

    Returns:
        Extracted data dict
    """
    import os
    url = build_api_url(forum_id)

    if verbose:
        print(f"[{forum_id}] Fetching...")

    try:
        extractor = OpenReviewExtractor.from_url(url)
        data = extractor.to_dict()

        output_file = os.path.join(output_dir, f"{forum_id}.json")
        extractor.save(output_file)

        if verbose:
            title = data['paper']['title'][:50] if data.get('paper') else 'Unknown'
            num_reviews = len(data.get('reviews', []))
            print(f"[{forum_id}] Done: {title}... ({num_reviews} reviews)")

        return {"forum_id": forum_id, "status": "success", "data": data}

    except Exception as e:
        if verbose:
            print(f"[{forum_id}] Error: {e}")
        return {"forum_id": forum_id, "status": "error", "error": str(e)}


def extract_batch(forum_ids: list[str], output_dir: str = ".", delay: float = 0.5) -> list[dict]:
    """
    Extract data for multiple forum IDs.

    Args:
        forum_ids: List of forum IDs
        output_dir: Directory to save outputs
        delay: Delay between requests (seconds)

    Returns:
        List of results
    """
    import os
    import time

    os.makedirs(output_dir, exist_ok=True)
    results = []

    print(f"Batch extracting {len(forum_ids)} papers...")

    for i, forum_id in enumerate(forum_ids, 1):
        print(f"[{i}/{len(forum_ids)}] ", end="")
        result = extract_single(forum_id, output_dir)
        results.append(result)

        if i < len(forum_ids) and delay > 0:
            time.sleep(delay)

    # Summary
    success = sum(1 for r in results if r["status"] == "success")
    print(f"\n=== Batch Complete: {success}/{len(forum_ids)} succeeded ===")

    return results


def main():
    """Main entry point."""
    if len(sys.argv) < 2:
        print(__doc__)
        print("\nUsage:")
        print("  Single:  python openreview_extractor.py <forum_id> [output_dir]")
        print("  Batch:   python openreview_extractor.py --batch <id1,id2,...> [output_dir]")
        print("  File:    python openreview_extractor.py --file <ids.txt> [output_dir]")
        print("\nExamples:")
        print("  python openreview_extractor.py FPLNSx1jmL")
        print("  python openreview_extractor.py --batch FPLNSx1jmL,uq6UWRgzMr ./output")
        print("  python openreview_extractor.py --file forum_ids.txt ./output")
        sys.exit(1)

    mode = sys.argv[1]

    # Batch mode: --batch id1,id2,id3
    if mode == "--batch":
        if len(sys.argv) < 3:
            print("Error: --batch requires comma-separated forum IDs")
            sys.exit(1)
        forum_ids = [x.strip() for x in sys.argv[2].split(",") if x.strip()]
        output_dir = sys.argv[3] if len(sys.argv) > 3 else "."
        extract_batch(forum_ids, output_dir)

    # File mode: --file ids.txt
    elif mode == "--file":
        if len(sys.argv) < 3:
            print("Error: --file requires a file path")
            sys.exit(1)
        with open(sys.argv[2], 'r') as f:
            forum_ids = [line.strip() for line in f if line.strip() and not line.startswith('#')]
        output_dir = sys.argv[3] if len(sys.argv) > 3 else "."
        extract_batch(forum_ids, output_dir)

    # Single mode (legacy URL or forum ID)
    else:
        # Support both full URL and forum ID
        if mode.startswith("http"):
            url = mode
            output_file = sys.argv[2] if len(sys.argv) > 2 else 'extracted_reviews.json'
            print(f"Fetching data from: {url[:80]}...")
            try:
                extractor = OpenReviewExtractor.from_url(url)
                data = extractor.extract_all()
                print("\n=== Extraction Summary ===")
                if data.paper:
                    print(f"Paper: {data.paper.title}")
                    print(f"Submission #: {data.paper.submission_number}")
                print(f"Reviews: {len(data.reviews)}")
                print(f"Comments: {len(data.comments)}")
                if data.meta_info.get('review_summary'):
                    summary = data.meta_info['review_summary']
                    print(f"\n=== Review Statistics ===")
                    print(f"Average Rating: {summary.get('avg_rating', 0):.2f}")
                    print(f"Rating Range: {summary.get('min_rating', 0)} - {summary.get('max_rating', 0)}")
                    print(f"Average Confidence: {summary.get('avg_confidence', 0):.2f}")
                extractor.save(output_file)
            except Exception as e:
                print(f"Error: {e}", file=sys.stderr)
                sys.exit(1)
        else:
            # Forum ID mode
            forum_id = mode
            output_dir = sys.argv[2] if len(sys.argv) > 2 else "."
            extract_single(forum_id, output_dir)


if __name__ == '__main__':
    main()
