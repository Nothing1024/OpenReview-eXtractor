#!/usr/bin/env python3
"""
ORX - OpenReview eXtractor (ID Fetcher)

Fetch all forum IDs from ICLR 2026 Conference submissions.
Paginates through the API to collect complete submission list.

Usage:
    python fetch_forum_ids.py [output_file]

Examples:
    python fetch_forum_ids.py
    python fetch_forum_ids.py forum_ids.txt

Output:
    Text file with one forum ID per line.
"""

import json
import sys
import time
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError

BASE_URL = "https://api2.openreview.net/notes"
PARAMS_TEMPLATE = (
    "content.venueid=ICLR.cc%2F2026%2FConference%2FSubmission"
    "&details=replyCount%2Cpresentation%2Cwritable"
    "&domain=ICLR.cc%2F2026%2FConference"
    "&limit={limit}&offset={offset}"
)

LIMIT = 25  # Items per page


def fetch_page(offset: int, limit: int = LIMIT) -> dict:
    """Fetch a single page of results."""
    url = f"{BASE_URL}?{PARAMS_TEMPLATE.format(limit=limit, offset=offset)}"
    req = Request(url, headers={'User-Agent': 'OpenReview-ID-Fetcher/1.0'})

    with urlopen(req, timeout=30) as response:
        return json.loads(response.read().decode('utf-8'))


def fetch_all_forum_ids(delay: float = 0.3) -> list[str]:
    """
    Fetch all forum IDs by paginating through results.

    Args:
        delay: Delay between requests (seconds)

    Returns:
        List of all forum IDs
    """
    all_ids = []
    offset = 0

    # First request to get total count
    print("Fetching submission list...")
    data = fetch_page(0)
    total = data.get('count', 0)
    print(f"Total submissions: {total}")

    if total == 0:
        return []

    # Extract IDs from first page
    notes = data.get('notes', [])
    page_ids = [note.get('id') for note in notes if note.get('id')]
    all_ids.extend(page_ids)
    print(f"[{len(all_ids)}/{total}] Fetched {len(page_ids)} IDs")

    offset += LIMIT

    # Fetch remaining pages
    while offset < total:
        time.sleep(delay)

        try:
            data = fetch_page(offset)
            notes = data.get('notes', [])

            if not notes:
                break

            page_ids = [note.get('id') for note in notes if note.get('id')]
            all_ids.extend(page_ids)
            print(f"[{len(all_ids)}/{total}] Fetched {len(page_ids)} IDs (offset={offset})")

            offset += LIMIT

        except (HTTPError, URLError) as e:
            print(f"Error at offset {offset}: {e}")
            print("Retrying in 2 seconds...")
            time.sleep(2)
            continue

    return all_ids


def main():
    output_file = sys.argv[1] if len(sys.argv) > 1 else "forum_ids.txt"

    try:
        forum_ids = fetch_all_forum_ids()

        # Save to file
        with open(output_file, 'w') as f:
            for fid in forum_ids:
                f.write(f"{fid}\n")

        print(f"\n=== Done ===")
        print(f"Total IDs: {len(forum_ids)}")
        print(f"Saved to: {output_file}")

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
