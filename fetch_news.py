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
    for media in entry.get("media_thumbnail", []) or []:
        if media.get("url"):
            return media["url"]
    for link in entry.get("links", []) or []:
        if link.get("rel") == "enclosure" and "image" in (link.get("type") or ""):
            return link.get("href", "")
    for field in ("summary", "description"):
        match = re.search(r'<img[^>]+src="([^"]+)"', entry.get(field, "") or "")
        if match:
            return match.group(1)
    for content in entry.get("content", []) or []:
        match = re.search(r'<img[^>]+src="([^"]+)"', content.get("value", "") or "")
        if match:
            return match.group(1)
    return ""


def entry_date(entry):
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return datetime(*parsed[:6], tzinfo=timezone.utc)



# ------------------------------------------------------- promo filter
# Coupon / promo-code / shopping-deal items are not news and must never
# reach the front page (WIRED and CNET feeds flood with them).
PROMO_RE = re.compile(
    r"promo\s*code|coupon|discount\s*code|voucher\s*code|"
    r"\b\d+%\s*off\b|best\s+deals?\b|deals?\s+of\s+the\s+day|"
    r"black\s+friday|cyber\s+monday|price\s+drop|"
    r"save\s+\$\d|/coupons?/|/promo", re.I)

def is_promo(title, summary, link):
    return bool(PROMO_RE.search(title) or PROMO_RE.search(link))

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
            if is_promo(title, summary, link):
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



# ------------------------------------------------------- front page
CAT_LABEL = {"AI": "Artificial Intelligence", "Tech": "Technology",
             "Science": "Science", "Security": "Security"}

def esc_html(value):
    return html.escape(value or "", quote=True)

def front_block(stories):
    """Rebuild the front page (hero, sub-leads, headlines rail) from the
    newest stories, newest first, so the top of the page is never stale."""
    with_img = [s for s in stories if s["img"]]
    hero = with_img[0] if with_img else stories[0]
    rest = [s for s in stories if s is not hero]
    subs = [s for s in rest if s["img"]][:2]
    if len(subs) < 2:
        subs += [s for s in rest if s not in subs][:2 - len(subs)]
    rail = [s for s in rest if s not in subs][:8]

    def meta(s, read=False):
        iso = s["date"].strftime("%Y-%m-%dT%H:%M:%SZ")
        day = s["date"].strftime("%b %-d")
        out = (f'<span>{esc_html(s["src"])}</span>'
               f'<span class="dot"><time datetime="{iso}" data-rel>{day}</time></span>')
        if read:
            out += (f'<span class="dot"><a class="read-link" href="{esc_html(s["link"])}" '
                    f'target="_blank" rel="noopener">Read the full story \u2197</a></span>')
        return out

    hero_img = (f'<div class="hero-img"><img src="{esc_html(hero["img"])}" '
                f'alt="{esc_html(hero["title"][:110])}" fetchpriority="high" /></div>'
                if hero["img"] else "")
    parts = [
        '<div class="front" id="frontBlock">',
        '      <div class="front-main">',
        '        <article class="hero">',
        f'          <p class="kicker">{CAT_LABEL.get(hero["cat"], hero["cat"])} '
        f'<span class="src">\u00b7 {esc_html(hero["src"])}</span></p>',
    ]
    if hero_img:
        parts.append(f'          {hero_img}')
    parts += [
        f'          <h1><a href="{esc_html(hero["link"])}" target="_blank" '
        f'rel="noopener">{esc_html(hero["title"])}</a></h1>',
        f'          <p class="deck">{esc_html(hero["sum"])}</p>',
        f'          <div class="meta">{meta(hero, read=True)}</div>',
        '        </article>',
        '',
        '        <div class="sub-leads">',
    ]
    for s in subs:
        img = (f'            <img src="{esc_html(s["img"])}" '
               f'alt="{esc_html(s["title"][:110])}" loading="lazy" />\n'
               if s["img"] else "")
        parts.append(
            '          <article class="sub-lead">\n'
            f'            <p class="kicker">{s["cat"]} '
            f'<span class="src">\u00b7 {esc_html(s["src"])}</span></p>\n'
            f'{img}'
            f'            <h3><a href="{esc_html(s["link"])}" target="_blank" '
            f'rel="noopener">{esc_html(s["title"])}</a></h3>\n'
            f'            <p>{esc_html(s["sum"])}</p>\n'
            f'            <div class="meta">{meta(s)}</div>\n'
            '          </article>')
    parts += [
        '        </div>',
        '      </div>',
        '',
        '      <aside class="rail" aria-label="Latest headlines">',
        '        <h2>Latest Headlines</h2>',
        '        <ol>',
    ]
    for s in rail:
        iso = s["date"].strftime("%Y-%m-%dT%H:%M:%SZ")
        day = s["date"].strftime("%b %-d")
        parts.append(
            f'          <li><a href="{esc_html(s["link"])}" target="_blank" '
            f'rel="noopener">{esc_html(s["title"])}</a>'
            f'<p class="rmeta"><b>{esc_html(s["src"])}</b> \u00b7 '
            f'<time datetime="{iso}" data-rel>{day}</time></p></li>')
    parts += ['        </ol>', '      </aside>', '    </div>', '']
    return "\n".join(parts) + "\n    "

UTC_CLOCK = """<script id="utcClock">
  /* Masthead shows the current universal (UTC) date and time. */
  (function(){
    var el = document.querySelector(".util .date");
    if (!el) return;
    function tick(){
      var n = new Date();
      var days = ["Sunday","Monday","Tuesday","Wednesday","Thursday","Friday","Saturday"];
      var months = ["January","February","March","April","May","June","July",
                    "August","September","October","November","December"];
      var hh = String(n.getUTCHours()).padStart(2,"0");
      var mm = String(n.getUTCMinutes()).padStart(2,"0");
      el.textContent = days[n.getUTCDay()] + ", " + months[n.getUTCMonth()] + " " +
        n.getUTCDate() + ", " + n.getUTCFullYear() + " \u00b7 " + hh + ":" + mm + " UTC";
    }
    tick(); setInterval(tick, 30000);
  })();
  </script>
  """


IMG_FALLBACK = """<script id="imgFallback">
  /* Broken or missing story photos become a clean AITimes placeholder. */
  (function(){
    function fix(img){
      if (img.dataset.fbk) return; img.dataset.fbk = "1";
      var d = document.createElement("div");
      d.className = "img-fallback"; d.textContent = "AITimes";
      d.style.cssText = "display:flex;align-items:center;justify-content:center;" +
        "background:linear-gradient(135deg,#1a1a2e,#16213e);color:#e8e8e8;" +
        "font-family:Georgia,serif;font-size:22px;letter-spacing:2px;" +
        "width:100%;height:100%;min-height:140px;aspect-ratio:16/9";
      if (img.parentNode) img.parentNode.replaceChild(d, img);
    }
    function scan(){
      document.querySelectorAll("img").forEach(function(img){
        if (!img.getAttribute("src")) { fix(img); return; }
        img.addEventListener("error", function(){ fix(img); });
        if (img.complete && img.naturalWidth === 0) fix(img);
      });
    }
    if (document.readyState === "loading")
      document.addEventListener("DOMContentLoaded", scan); else scan();
    setTimeout(scan, 1500); setTimeout(scan, 4000);
  })();
  </script>
  """

def refresh_chrome(page, stories, now_utc):
    """Masthead date in UTC, no auto-update strip, fresh ticker + front page."""
    stamp = now_utc.strftime("%A, %B %-d, %Y \u00b7 %H:%M UTC")
    page = re.sub(r'<span class="date">[^<]*</span>',
                  f'<span class="date">{stamp}</span>', page, count=1)
    # Remove the auto-update strip text from the top bar.
    page = re.sub(r'[ \t]*<span class="snap">.*?</span>\s*(?=<button)', '',
                  page, count=1, flags=re.S)
    # Ticker: newest story.
    top = stories[0]
    iso = top["date"].strftime("%Y-%m-%dT%H:%M:%SZ")
    day = top["date"].strftime("%b %-d")
    page = re.sub(
        r'(<span class="latest-label">The Latest</span>\s*)'
        r'<a href="[^"]*"[^>]*>[^<]*</a>\s*'
        r'<time datetime="[^"]*" data-rel>[^<]*</time>',
        lambda m: (m.group(1) +
                   f'<a href="{esc_html(top["link"])}" target="_blank" '
                   f'rel="noopener">{esc_html(top["title"])}</a>\n'
                   f'      <time datetime="{iso}" data-rel>{day}</time>'),
        page, count=1)
    # Front page rebuilt from the newest stories.
    page, count = re.subn(
        r'<div class="front" id="frontBlock">.*?(?=<!-- Top stories -->)',
        lambda m: front_block(stories), page, count=1, flags=re.S)
    if count == 0:
        print("WARNING: front block not found — front page left as-is.")
    # Structured data: top-stories list matches this edition.
    items = []
    for pos, s in enumerate(stories[:8], 1):
        item = {"@type": "ListItem", "position": pos, "item": {
            "@type": "NewsArticle", "headline": s["title"],
            "url": s["link"],
            "datePublished": s["date"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "author": {"@type": "Organization", "name": s["src"]},
            "publisher": {"@id": SITE_URL + "#org"}}}
        if s["img"]:
            item["item"]["image"] = s["img"]
        items.append("        " + json.dumps(item, ensure_ascii=False))
    page = re.sub(r'("itemListElement": \[)\n.*?\n(      \])',
                  lambda m: m.group(1) + "\n" + ",\n".join(items) + "\n" + m.group(2),
                  page, count=1, flags=re.S)
    # Live UTC clock in the masthead (injected once).
    if 'id="utcClock"' not in page:
        page = page.replace("</body>", UTC_CLOCK + "</body>", 1)
    if 'id="imgFallback"' not in page:
        page = page.replace("</body>", IMG_FALLBACK + "</body>", 1)

    # Static Top Stories cards so crawlers/no-JS see stories (JS re-renders).
    cards = []
    for s in stories:
        img = (f'<img src="{esc_html(s["img"])}" alt="{esc_html(s["title"][:110])}" loading="lazy" />'
               if s["img"] else "")
        cards.append(
            '<article class="card">' + img +
            f'<p class="kicker">{s["cat"]} <span class="src">\u00b7 {esc_html(s["src"])}</span></p>'
            f'<h3><a href="{esc_html(s["link"])}" target="_blank" rel="noopener">{esc_html(s["title"])}</a></h3>'
            f'<p>{esc_html(s["sum"])}</p></article>')
    page = re.sub(r'<div class="grid" id="storyGrid">.*?</div>\s*<div class="empty"',
                  '<div class="grid" id="storyGrid">' + "".join(cards) + '</div>\n      <div class="empty" style="display:none"',
                  page, count=1, flags=re.S)
    # Remove Auto-Update nav button (internal detail, not for readers).
    page = re.sub(r'\s*<button class="nav-btn" id="autoNavBtn"[^>]*>Auto-Update</button>', '', page, count=1)
    # Remove footer auto-update line (internal detail, not for readers).
    page = re.sub(r'\s*<span>Auto-update is ON:[^<]*</span>', '', page, count=1)
    # Remove Auto-Update Center (internal detail, not for readers).
    page = re.sub(r'\s*<!-- Auto-update center -->.*?(?=\s*<!--|\s*</main>)', '\n', page, count=1, flags=re.S)
    # Full verified-sources list (16).
    extra = "".join(
        f'          <a href="{u}" target="_blank" rel="noopener">{n}</a>\n'
        for n, u in FEEDS[10:] if f">{n}</a>" not in page)
    if extra:
        page = re.sub(r'(<div class="src-list">.*?)\n        </div>',
                      lambda m: m.group(1) + '\n' + extra.rstrip('\n') + '\n        </div>',
                      page, count=1, flags=re.S)
    return page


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


def write_article_pages(page, articles):
    """Write one real HTML page per article so each can rank in search."""
    import os
    start = page.find("var ARTICLES = [")
    if start == -1:
        return
    end = page.find("\n  ];", start)
    block = page[start:end if end != -1 else len(page)]
    os.makedirs("articles", exist_ok=True)
    for chunk in block.split('{id:"')[1:]:
        def field(name):
            m = re.search(name + r':"((?:[^"\\]|\\.)*)"', chunk)
            return m.group(1) if m else ""
        slug = chunk.split('"', 1)[0]
        title, deck, cat, date = field("title"), field("deck"), field("cat"), field("date")
        body_m = re.search(r'body:"((?:[^"\\]|\\.)*)"((?:\s*\+\s*"(?:[^"\\]|\\.)*")*)', chunk, re.S)
        body = ""
        if body_m:
            parts = [body_m.group(1)] + re.findall(r'"((?:[^"\\]|\\.)*)"', body_m.group(2))
            body = "".join(p.replace('\\"', '"') for p in parts)
        if not slug or not title or not body:
            continue
        url = f"{SITE_URL}articles/{slug}.html"
        ld = json.dumps({"@context": "https://schema.org", "@type": "Article",
                         "headline": title, "description": deck,
                         "datePublished": date, "author": {"@type": "Organization", "name": "AITimes"},
                         "publisher": {"@type": "Organization", "name": "AITimes"},
                         "mainEntityOfPage": url}, ensure_ascii=False)
        doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc_html(title)} | AITimes</title>
<meta name="description" content="{esc_html(deck[:160])}">
<link rel="canonical" href="{url}">
<meta property="og:title" content="{esc_html(title)}">
<meta property="og:description" content="{esc_html(deck[:200])}">
<meta property="og:type" content="article">
<script type="application/ld+json">{ld}</script>
<style>body{{font-family:Georgia,serif;max-width:760px;margin:0 auto;padding:24px 18px;line-height:1.65;color:#1a1a1a}}h1{{line-height:1.2}}a{{color:#123a7a}}.meta{{color:#666;font-family:sans-serif;font-size:14px}}</style>
</head><body>
<p><a href="{SITE_URL}">&larr; AITimes</a></p>
<p class="meta">{esc_html(cat)} \u00b7 {esc_html(date)}</p>
<h1>{esc_html(title)}</h1>
<p><i>{esc_html(deck)}</i></p>
{body}
<p><a href="{SITE_URL}">More tech &amp; AI news on AITimes</a></p>
</body></html>
"""
        with open(f"articles/{slug}.html", "w", encoding="utf-8") as fh:
            fh.write(doc)


def write_seo_files(articles, today):
    """Regenerate sitemap.xml and robots.txt for the live site root."""
    lastmod = today.strftime("%Y-%m-%d")
    urls = [(SITE_URL, "hourly", "1.0")]
    urls += [(f"{SITE_URL}articles/{a['id']}.html", "daily", "0.8")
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
    # Edition stamps use universal time (UTC), matching the masthead.
    now = now_utc
    stamp_long = now.strftime("%a %b %-d, %Y · %H:%M UTC")
    page = refresh_chrome(page, stories, now_utc)
    stamp_fine = now.strftime("%b %-d, %Y")
    page = re.sub(r"Edition compiled [^<]+", f"Edition compiled {stamp_long}", page)
    page = re.sub(r"This edition was compiled on [^.]+",
                  f"This edition was compiled on {stamp_fine}", page)

    # Articles section: daily featured rotation + library date stamp,
    # then regenerate the SEO files from the same edition.
    articles = parse_articles(page)
    page = rotate_featured(page, articles, now)
    write_article_pages(page, articles)
    write_seo_files(articles, now)
    with open("articles.json", "w", encoding="utf-8") as fh:
        json.dump({"updated": now.strftime("%Y-%m-%d"),
                   "articles": [{
                       "slug": a["id"], "title": a["title"],
                       "category": a["cat"], "published": a["date"],
                       "url": f"{SITE_URL}articles/{a['id']}.html",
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
