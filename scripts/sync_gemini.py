"""Collect public Gemini App releases and write the dashboard's data file."""

import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree


FEED_URL = "https://blog.google/innovation-and-ai/products/gemini-app/rss/"
OUTPUT = Path(__file__).resolve().parents[1] / "dist" / "gemini-feed.js"
SCRIPT_PREFIX = "const geminiFeed = "
BEIJING_TIME = timezone(timedelta(hours=8))
MAX_FEED_BYTES = 2 * 1024 * 1024


def fetch_articles():
    request = Request(FEED_URL, headers={"User-Agent": "AI Daily Brief RSS reader/1.0"})
    with urlopen(request, timeout=20) as response:
        content = response.read(MAX_FEED_BYTES + 1)
    if len(content) > MAX_FEED_BYTES:
        raise ValueError("The feed exceeded the supported size.")

    articles = {}
    for item in ElementTree.fromstring(content).findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        url = (item.findtext("link") or "").strip()
        address = urlsplit(url)
        if not title or address.scheme != "https" or address.hostname != "blog.google":
            raise ValueError("The feed returned an article without a title or expected source URL.")

        published = parsedate_to_datetime(item.findtext("pubDate") or "")
        if published.tzinfo is None:
            raise ValueError("The feed returned a publication time without a timezone.")
        article_id = "gemini-" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        articles[url] = {
            "id": article_id,
            "category": "product",
            "sourceId": 22,
            "date": published.astimezone(BEIJING_TIME).date().isoformat(),
            "publishedAt": published.astimezone(timezone.utc).isoformat(),
            "title": title,
            "url": url,
        }

    if not articles:
        raise ValueError("No articles were found. Check the feed before updating the dashboard.")
    return articles


def read_archive():
    if not OUTPUT.exists():
        return {}
    previous = OUTPUT.read_text(encoding="utf-8").strip()
    if not previous.startswith(SCRIPT_PREFIX) or not previous.endswith(";"):
        raise ValueError("The previous data file has an unexpected format.")
    feed = json.loads(previous[len(SCRIPT_PREFIX):-1])
    return {article["url"]: article for article in feed["articles"]}


def write_archive(articles):
    payload = {
        "lastSuccessfulSync": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "articles": sorted(articles.values(), key=lambda article: article["publishedAt"], reverse=True),
    }
    # Replace the finished file in one step so a failed write cannot corrupt the current snapshot.
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=OUTPUT.parent, delete=False, newline="\n"
    ) as temporary:
        target = Path(temporary.name)
        try:
            temporary.write(SCRIPT_PREFIX + json.dumps(payload, ensure_ascii=True, indent=2) + ";\n")
            temporary.close()
            os.replace(target, OUTPUT)
        finally:
            target.unlink(missing_ok=True)


def main():
    try:
        archive = read_archive()
        new_batch = fetch_articles()
        added = len(new_batch.keys() - archive.keys())
        archive.update(new_batch)
        write_archive(archive)
    except (OSError, ValueError, KeyError, TypeError, ElementTree.ParseError) as error:
        print(f"Sync failed: {error}", file=sys.stderr)
        return 1

    print(f"Sync complete: {len(new_batch)} received, {added} new, {len(archive)} in the feed archive.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
