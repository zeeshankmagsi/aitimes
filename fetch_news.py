#!/usr/bin/env python3
"""
AITimes hourly news watcher.

Runs every hour from GitHub Actions (.github/workflows/update-news.yml).
Each run reads the RSS feeds of AITimes' verified sources; when new
stories have arrived it rebuilds the STORIES list inside index.html,
refreshes the edition timestamps, and archives the edition to
news.json. The workflow commits only when something actually changed,
so the site updates the moment important news appears — and stays
untouched in quiet hours.

The same run also keeps the Articles section and the SEO files fresh:
it rotates the featured article once a day, stamps the library date,
archives the article list to articles.json, and regenerates
sitemap.xml and robots.txt so search engines always see the newest
edition.

Only the Python standard library plus `feedparser` are used
(the workflow installs feedparser before running this script).
"""

import html
import json
import re
import sys
from datetime import datetime, timedelta, timezone

try:
    import feedparser
except ImportError:
    sys.exit("feedparser is not installed — run: pip install feedparser")

# ---------------------------------------------------------------- feeds
# Every source is an established newsroom or an official company lab.
FEEDS = [
    ("BBC News",               "https://feeds.bbci.co.uk/news/technology/rss.xml"),
    ("The Guardian",           "https://www.theguardian.com/technology/rss"),
    ("The Verge",              "https://www.theverge.com/rss/index.xml"),
    ("Ars Technica",           "https://feeds.arstechnica.com/arstechnica/index"),
    ("WIRED",                  "https://www.wired.com/feed/rss"),
    ("MIT Technology Review",  "https://www.technologyreview.com/feed/"),
    ("OpenAI",                 "https://openai.com/news/rss.xml"),
    ("Google AI Blog",         "https://blog.google/technology/ai/rss/"),
    ("Google DeepMind",        "https://deepmind.google/blog/rss.xml"),
    ("NVIDIA Blog",            "https://blogs.nvidia.com/feed/"),
    ("Engadget",               "https://www.engadget.com/rss.xml"),
    ("CNET",                   "https://www.cnet.com/rss/news/"),
    ("The Register",           "https://www.theregister.com/headlines.atom"),
    ("ZDNet",                  "https://www.zdnet.com/news/rss.xml"),
    ("IEEE Spectrum",          "https://spectrum.ieee.org/rss"),
    ("Hugging Face Blog",      "https://huggingface.co/blog/feed.xml"),
]

MAX_STORIES = 16      # stories shown in the Top Stories grid
SUMMARY_CHARS = 240   # keep summaries to one professional length
SITE_URL = "https://zeeshankmagsi.github.io/aitimes/"

# ------------------------------------------------------------- helpers
AI_WORDS = ("ai", "artificial intelligence", "chatgpt", "gpt", "gemini",
            "claude", "llm", "machine learning", "neural", "openai",
            "anthropic", "deepmind", "model", "robot", "agent")
SCI_WORDS = ("science", "space", "nasa", "climate", "energy", "quantum",
             "protein", "researchers", "study", "planet", "solar")
SEC_WORDS = ("hack", "breach", "cyber", "scam", "malware", "ransomware",
             "phishing", "password", "data stolen", "vulnerability")


def categorise(title, summary):
    text = (title + " " + summary).lower()
    if any(w in text for w in SEC_WORDS):
        return "Security"
    if any(w in text for w in AI_WORDS):
        return "AI"
    if any(w in text for w in SCI_WORDS):
        return "Science"
    return "Tech"


def clean_text(raw):
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def entry_image(entry):
    """Best image URL for a feed entry, or '' when the feed has none."""
    for media in entry.get("media_content", []) or []:
        if media.get("url"):
            return media["url"]
    for link in entry.get("links", []) or []:
        if link.get("rel") == "enclosure" and "image" in (link.get("type") or ""):
            return link.get("href", "")
    match = re.search(r'<img[^>]+src="([^"]+)"', entry.get("summary", "") or "")
    return match.group(1) if match else ""


def entry_date(entry):
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return datetime(*parsed[:6], tzinfo=timezone.utc)


# --------------------------------------------------------------- fetch
def fetch_stories():
    stories, seen = [], set()
    for source, url in FEEDS:
        try:
            feed = feedparser.parse(url)
        except Exception as exc:  # one dead feed must not stop the edition
            print(f"WARNING: could not read {source}: {exc}")
            continue
        for entry in feed.entries:
            link = entry.get("link", "")
            if not link or link in seen:
                continue
            seen.add(link)
            title = clean_text(entry.get("title", ""))
            summary = clean_text(entry.get("summary", ""))[:SUMMARY_CHARS].rstrip()
            if summary and not summary.endswith((".", "!", "?")):
                summary = summary.rsplit(" ", 1)[0] + "…"
            when = entry_date(entry)
            if not title or when is None:
                continue
            stories.append({
                "src": source,
                "title": title,
                "sum": summary,
                "link": link,
                "img": entry_image(entry),
                "date": when,
                "cat": categorise(title, summary),
            })
    stories.sort(key=lambda s: s["date"], reverse=True)
    return stories[:MAX_STORIES]


# -------------------------------------------------------------- render
def js_story(index, story):
    def esc(value):
        return (value.replace("\\", "\\\\").replace('"', '\\"')
                     .replace("\n", " "))
    alt = esc(story["title"][:110])
    return (
        '    {id:"s%d", cat:"%s", src:"%s", img:"%s", alt:"%s",\n'
        '     title:"%s",\n'
        '     sum:"%s",\n'
        '     link:"%s", date:"%s"}'
    ) % (
        index, story["cat"], esc(story["src"]), esc(story["img"]), alt,
        esc(story["title"]), esc(story["sum"]), esc(story["link"]),
        story["date"].strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


# ------------------------------------------------- articles + SEO
def parse_articles(page):
    """Read the ARTICLES library out of index.html (id, title, cat, date)."""
    start = page.find("var ARTICLES = [")
    if start == -1:
        return []
    end = page.find("\n  ];", start)
    block = page[start:end if end != -1 else len(page)]
    articles = []
    for chunk in block.split('{id:"')[1:]:
        def field(name):
            match = re.search(name + r':"([^"]*)"', chunk)
            return match.group(1) if match else ""
        slug = chunk.split('"', 1)[0]
        if slug:
            articles.append({"id": slug, "title": field("title"),
                             "cat": field("cat"), "date": field("date")})
    return articles


def rotate_featured(page, articles, today):
    """Promote one article to Featured per day, deterministically, and
    stamp the Articles library date. Returns the updated page."""
    if articles:
        featured = articles[today.timetuple().tm_yday % len(articles)]["id"]
        page = re.sub(r'var FEATURED_ID = "[^"]*"',
                      f'var FEATURED_ID = "{featured}"', page, count=1)
    stamp = today.strftime("%b %-d, %Y")
    page = re.sub(r'<span id="artUpdated">[^<]*</span>',
                  f'<span id="artUpdated">{stamp}</span>', page, count=1)
    # Remove the Sources row from the Auto-Update Center.
    page = re.sub(r'[ \t]*<div>\s*<dt>Sources</dt>\s*<dd>10 verified RSS feeds</dd>\s*</div>\n?', '', page, count=1)
    return page


def write_seo_files(articles, today):
    """Regenerate sitemap.xml and robots.txt for the live site root."""
    lastmod = today.strftime("%Y-%m-%d")
    urls = [(SITE_URL, "hourly", "1.0")]
    urls += [(f"{SITE_URL}#article/{a['id']}", "daily", "0.8")
             for a in articles]
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, freq, prio in urls:
        lines += ["  <url>", f"    <loc>{loc}</loc>",
                  f"    <lastmod>{lastmod}</lastmod>",
                  f"    <changefreq>{freq}</changefreq>",
                  f"    <priority>{prio}</priority>", "  </url>"]
    lines.append("</urlset>")
    with open("sitemap.xml", "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    robots = ("# AITimes — robots.txt\n"
              "# Search engines may crawl the whole site.\n"
              "# This file is regenerated by fetch_news.py on every "
              "auto-update run.\n\n"
              "User-agent: *\nAllow: /\n\n"
              f"Sitemap: {SITE_URL}sitemap.xml\n")
    with open("robots.txt", "w", encoding="utf-8") as fh:
        fh.write(robots)


def main():
    stories = fetch_stories()
    if len(stories) < 5:
        sys.exit(f"Only {len(stories)} stories fetched — keeping the current "
                 "edition rather than publishing a thin one.")

    with open("index.html", encoding="utf-8") as fh:
        page = fh.read()

    block = "var STORIES = [\n" + ",\n".join(
        js_story(i, s) for i, s in enumerate(stories)) + "\n  ];"
    page, count = re.subn(r"var STORIES = \[.*?\n  \];", block, page,
                          count=1, flags=re.S)
    if count == 0:
        sys.exit("Could not find the STORIES list in index.html — aborting.")

    now_utc = datetime.now(timezone.utc)
    # Edition stamps use Pakistan time — the site's home timezone and the
    # same frame as the masthead date, so every date line on the page
    # agrees with the others after every rebuild.
    now = now_utc.astimezone(timezone(timedelta(hours=5)))
    stamp_long = now.strftime("%a %b %-d, %Y · %-I:%M %p PKT")
    stamp_fine = now.strftime("%b %-d, %Y")
    page = re.sub(r"Edition compiled [^<]+", f"Edition compiled {stamp_long}", page)
    page = re.sub(r"This edition was compiled on [^.]+",
                  f"This edition was compiled on {stamp_fine}", page)

    # Articles section: daily featured rotation + library date stamp,
    # then regenerate the SEO files from the same edition.
    articles = parse_articles(page)
    page = rotate_featured(page, articles, now)
    write_seo_files(articles, now)
    with open("articles.json", "w", encoding="utf-8") as fh:
        json.dump({"updated": now.strftime("%Y-%m-%d"),
                   "articles": [{
                       "slug": a["id"], "title": a["title"],
                       "category": a["cat"], "published": a["date"],
                       "url": f"{SITE_URL}#article/{a['id']}",
                   } for a in articles]}, fh, indent=2, ensure_ascii=False)

    with open("index.html", "w", encoding="utf-8") as fh:
        fh.write(page)

    archive = [{
        "source": s["src"], "category": s["cat"], "title": s["title"],
        "summary": s["sum"], "link": s["link"], "image": s["img"],
        "published": s["date"].strftime("%Y-%m-%dT%H:%M:%SZ"),
    } for s in stories]
    with open("news.json", "w", encoding="utf-8") as fh:
        json.dump({"edition": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "stories": archive}, fh, indent=2, ensure_ascii=False)

    print(f"Edition rebuilt: {len(stories)} stories from "
          f"{len({s['src'] for s in stories})} sources.")


if __name__ == "__main__":
    main()
