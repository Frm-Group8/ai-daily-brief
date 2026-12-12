"""Refresh the public dashboard from supported sources and retain article history."""

import argparse
import hashlib
import html
import json
import os
import re
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

from sync_gemini import BEIJING_TIME, fetch_articles as collect_gemini
from public_feeds import WECHAT_FEEDS, WECHAT_PUBLISHERS, X_FEEDS


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data" / "articles.json"
SNAPSHOT = ROOT / "dist" / "live.json"
PLATFORMS = {"微信公众号", "X", "YouTube", "官方网站", "人人都是产品经理"}
YOUTUBE_IDS = {15: "UCLKPca3kwwd-B59HNr-_lvA"}
OPENAI_CHANGELOG = "https://developers.openai.com/api/docs/changelog"
ANTHROPIC_ENGINEERING = "https://www.anthropic.com/engineering"
ATOM = "{http://www.w3.org/2005/Atom}"
YOUTUBE = "{http://www.youtube.com/xml/schemas/2015}"
AGENT = "AIDailyBrief/1.0"


def browser_env():
    # The browser needs only runtime settings, never the API credentials or private subscription addresses.
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in {"AUTHORIZED_FEEDS_JSON", "YOUTUBE_API_KEY", "X_BEARER_TOKEN", "GITHUB_TOKEN"}}
    if os.name == "nt" and not env.get("COLLECTOR_BROWSER"):
        edge = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe"
        if edge.is_file():
            env["COLLECTOR_BROWSER"] = str(edge)
    return env


class SourceUnavailable(Exception):
    def __init__(self, state, message):
        super().__init__(message)
        self.state = state


def read_url(url, headers=None, limit=4_000_000):
    request = Request(url, headers={"User-Agent": AGENT, **(headers or {})})
    with urlopen(request, timeout=16) as response:
        content = response.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Response too large")
    return content


def api_json(url, params, headers=None):
    return json.loads(read_url(url + "?" + urlencode(params), headers))


def make_article(source_id, item_id, title, url, category, published, detail=""):
    value = published if isinstance(published, date) else datetime.fromisoformat(published)
    article = {
        "id": "source-" + str(source_id) + "-" + hashlib.sha256(item_id.encode()).hexdigest()[:16],
        "sourceId": source_id,
        "category": category,
        "title": title.strip(),
        "url": url,
    }
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("Publication timestamp does not specify a timezone")
        article["publishedAt"] = value.astimezone(timezone.utc).isoformat()
        value = value.astimezone(BEIJING_TIME).date()
    article["date"] = value.isoformat()
    if detail:
        article["detail"] = detail
    parsed = urlsplit(url)
    if not article["title"] or parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
        raise ValueError("Article metadata is incomplete")
    return article


def collect_authorized_feed(account, url):
    if urlsplit(url).scheme != "https":
        raise ValueError("Authorized feeds must use HTTPS")
    root = ElementTree.fromstring(read_url(url))
    if root.tag == ATOM + "feed":
        rows = [(item.findtext(ATOM + "title"), item.findtext(ATOM + "published"), link.get("href"))
                for item in root.findall(ATOM + "entry")
                for link in item.findall(ATOM + "link") if link.get("rel", "alternate") == "alternate"]
    else:
        rows = [(item.findtext("title"), parsedate_to_datetime(item.findtext("pubDate") or ""), item.findtext("link"))
                for item in root.findall("./channel/item")]
    if not rows:
        raise ValueError("The authorized feed did not return any dated articles")
    category = {"YouTube": "video", "X": "post"}.get(account["platform"], "product")
    articles = [make_article(account["id"], link, title, link, category, published)
                for title, published, link in rows if title and published and link]
    if not articles:
        raise ValueError("No usable articles")
    return articles


def youtube_data_api(account, channel_id, key):
    base = "https://www.googleapis.com/youtube/v3/"
    channel = api_json(base + "channels", {"part": "contentDetails", "id": channel_id, "key": key})
    channels = channel.get("items", [])
    if not channels:
        raise SourceUnavailable("error", "官方接口未找到此频道，请核对频道链接")
    playlist_id = channels[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    params = {"part": "snippet,contentDetails", "playlistId": playlist_id, "maxResults": 25, "key": key}
    articles = []
    for _ in range(4):
        result = api_json(base + "playlistItems", params)
        oldest = None
        for item in result.get("items", []):
            fields = item["contentDetails"]
            title = item["snippet"]["title"]
            if not fields.get("videoPublishedAt") or title in {"Private video", "Deleted video"}:
                continue
            video_id = fields["videoId"]
            article = make_article(account["id"], video_id, title, "https://www.youtube.com/watch?v=" + video_id,
                                   "video", fields["videoPublishedAt"])
            articles.append(article)
            oldest = min(oldest or article["date"], article["date"])
        if not result.get("nextPageToken") or oldest and oldest < datetime.now(BEIJING_TIME).date().isoformat():
            return articles
        params["pageToken"] = result["nextPageToken"]
    raise SourceUnavailable("error", "频道更新超过本轮读取上限，有可能漏掉文章")


def youtube_feed(account, channel_id, raw):
    feed = ElementTree.fromstring(raw)
    entries = feed.findall(ATOM + "entry")
    if not entries:
        raise ValueError("No video entries")
    articles = []
    for entry in entries:
        video_id = entry.findtext(YOUTUBE + "videoId") or ""
        if (entry.findtext(YOUTUBE + "channelId") != channel_id or
                not re.fullmatch(r"[\w-]{11}", video_id, re.ASCII)):
            raise ValueError("Incorrect video or channel")
        articles.append(make_article(account["id"], video_id, entry.findtext(ATOM + "title") or "",
                                     "https://www.youtube.com/watch?v=" + video_id, "video",
                                     entry.findtext(ATOM + "published") or ""))
    return articles


def youtube_reader(account, url):
    stream_id = "feed/" + url
    stream = api_json("https://cloud.feedly.com/v3/streams/contents", {"streamId": stream_id, "count": 15})
    if stream.get("id") != stream_id:
        raise ValueError("Unexpected stream")
    articles = []
    for item in stream.get("items", []):
        match = re.fullmatch(r"yt:video:([A-Za-z0-9_-]{11})", item.get("originId", ""))
        if not match or item.get("origin", {}).get("streamId") != stream_id or not item.get("published"):
            continue
        video_id = match[1]
        published = datetime.fromtimestamp(item["published"] / 1000, timezone.utc)
        articles.append(make_article(account["id"], video_id, item["title"],
                                     "https://www.youtube.com/watch?v=" + video_id, "video", published))
    if not articles:
        raise ValueError("No verified cached videos")
    return articles


READ_ERRORS = (OSError, HTTPException, ValueError, KeyError, TypeError, IndexError, OverflowError, ElementTree.ParseError,
               subprocess.SubprocessError, SourceUnavailable)


def collect_youtube(account, result):
    channel_id = YOUTUBE_IDS.get(account["id"]) or account["url"].rsplit("/", 1)[-1]
    key = os.environ.get("YOUTUBE_API_KEY")
    if not re.fullmatch(r"UC[\w-]{22}", channel_id):
        raise SourceUnavailable("error", "缺少已核验的 YouTube 频道 ID")
    url = "https://www.youtube.com/feeds/videos.xml?" + urlencode({"channel_id": channel_id})
    if key:
        try:
            articles = youtube_data_api(account, channel_id, key)
            result["method"] = "YouTube Data API"
            return articles
        except READ_ERRORS:
            # The public feed can still supply recent items if the credentialed API is down.
            pass
    try:
        articles = youtube_feed(account, channel_id, read_url(url))
        result["method"] = "频道订阅"
    except READ_ERRORS:
        try:
            articles = youtube_reader(account, url)
            result.update(state="partial", method="Feedly 频道缓存", detail="原订阅暂不可用，缓存可能滞后")
        except READ_ERRORS:
            raise SourceUnavailable("error", "频道和缓存均未返回有效视频，保留已有记录")
    if len(articles) >= 15 and min(item["date"] for item in articles) >= datetime.now(BEIJING_TIME).date().isoformat():
        result.update(state="partial", detail="频道订阅只显示最近 15 条，可能遗漏今日视频")
    return articles


def normalize_name(value):
    return "".join(value.split()).casefold()


def parse_wechat(account, raw, discovered=False):
    if isinstance(raw, dict):
        name, items = raw["title"], raw["items"]
    else:
        channel = ElementTree.fromstring(raw).find("channel")
        if channel is None:
            raise ValueError("Missing channel")
        name = channel.findtext("title", "")
        items = [{k: entry.findtext(k, "") for k in ("title", "link", "pubDate")} for entry in channel.findall("item")]
    if normalize_name(name) != normalize_name(account["name"]):
        raise ValueError("Publisher name mismatch")
    articles = {}
    expected_publisher = WECHAT_PUBLISHERS.get(account["id"])
    for item in items:
        link = item["link"].strip()
        address = urlsplit(link)
        if address.scheme != "https" or address.netloc != "mp.weixin.qq.com" or address.path != "/s":
            continue
        query = parse_qs(address.query)
        publisher = query.get("__biz", [""])[0]
        if discovered and not expected_publisher and re.fullmatch("[A-Za-z0-9+/]{8,24}={0,2}", publisher):
            expected_publisher = publisher
        mid, idx = (query.get(key, [""])[0] for key in ("mid", "idx"))
        if (publisher != expected_publisher or not mid.isdecimal() or not idx.isdecimal()
                or not re.fullmatch("[0-9a-f]{32}", query.get("sn", [""])[0])):
            continue
        # Keep the original signed link, never pass through tracking/session parameters.
        clean = "https://mp.weixin.qq.com/s?" + urlencode(
            {k: query[k][0] for k in ("__biz", "mid", "idx", "sn")}, safe="=")
        try:
            published = parsedate_to_datetime(item["pubDate"])
            title = html.unescape(item["title"]).strip()
            key = f"{publisher}/{mid}/{idx}"
            articles[key] = make_article(account["id"], key, title, clean, "post", published)
        except (ValueError, TypeError, IndexError):
            continue
    if not articles:
        raise ValueError("No verified WeChat posts")
    return list(articles.values())


def collect_wechat(account, result):
    endpoints = WECHAT_FEEDS[account["id"]]
    for attempt, url in enumerate(endpoints):
        if attempt:
            time.sleep(2)
        try:
            articles = parse_wechat(account, read_url(url, limit=16_000_000))
            result.update(method="Wechat2RSS" if "xlab.app" in url else "BestBlogs 订阅",
                          detail="第三方收录可能滞后")
            return articles
        except HTTPError as error:
            if error.code in (500, 502, 503, 504):
                result["_retryFeed"] = url
        except (OSError, HTTPException):
            result["_retryFeed"] = url
        except READ_ERRORS:
            continue
    raise SourceUnavailable("error", "订阅源无法读取或账号校验失败，保留已有记录")


def woshipm_feed():
    """Read the shared publisher RSS once per run, stopping at the first pre-today page."""
    posts = {}
    for page in range(1, 13):
        url = "https://www.woshipm.com/feed" + (f"?paged={page}" if page > 1 else "")
        try:
            items = ElementTree.fromstring(read_url(url)).findall("./channel/item")
            if not items:
                raise ValueError("RSS has no entries")
            oldest = None
            for item in items:
                author = normalize_name(item.findtext("{http://purl.org/dc/elements/1.1/}creator", ""))
                link = item.findtext("link", "")
                if not author or not re.fullmatch(r"https://www\.woshipm\.com/[\w-]+/\d+\.html", link):
                    continue
                published = parsedate_to_datetime(item.findtext("pubDate", ""))
                if not published.tzinfo:
                    continue
                oldest = min(oldest or published, published)
                posts[link] = (author, html.unescape(item.findtext("title", "")), published)
            if not oldest:
                raise ValueError("No dated articles with an author")
            if oldest.astimezone(BEIJING_TIME).date() < datetime.now(BEIJING_TIME).date():
                return posts, True
        except READ_ERRORS:
            break
    return posts, False


def collect_woshipm(account, result, feed):
    posts, complete = feed.result()
    if not posts:
        raise SourceUnavailable("error", "未能读取站点订阅，保留已有记录")
    result.update(method="全站 RSS 按署名筛选", scanned=len(posts))
    if not complete:
        result.update(state="partial", detail="未完整读取今日分页")
    return [make_article(account["id"], link, title, link, "post", published)
            for link, (author, title, published) in posts.items() if author == normalize_name(account["name"])]


def collect_openai(account):
    markdown = read_url(OPENAI_CHANGELOG + ".md").decode("utf-8")
    groups = {}
    year = None
    for line in markdown.splitlines():
        if header := re.fullmatch(r"## [A-Za-z]+, (\d{4})\s*", line):
            year = int(header.group(1))
        elif header := re.fullmatch(r"### ([A-Za-z]{3} \d{1,2})\s*", line):
            if year is None:
                continue
            published = datetime.strptime(f"{header.group(1)} {year}", "%b %d %Y").date()
            groups[published] = groups.get(published, 0) + 1
    if not groups:
        raise ValueError("Changelog has no supported publication headings")
    return [
        make_article(account["id"], published.isoformat(), f"OpenAI API 更新日志 · {published:%m.%d}",
                     OPENAI_CHANGELOG, "product", published,
                     f"官方更新日志收录了这个日期的 {groups[published]} 项变更，打开原文可查看完整条目。")
        for published in sorted(groups, reverse=True)[:45]
    ]


def anthropic_browser(*options):
    result = subprocess.run(
        ["node", str(ROOT / "scripts" / "collect_anthropic.cjs"), *options],
        cwd=ROOT, capture_output=True, env=browser_env(), encoding="utf-8", timeout=45, check=False,
    )
    if result.returncode:
        raise SourceUnavailable("error", "浏览器采集失败，保留上次数据")
    return result.stdout


def collect_anthropic(account):
    try:
        rules = read_url("https://www.anthropic.com/robots.txt").decode("utf-8")
    except HTTPError:
        raise
    except OSError:
        rules = anthropic_browser("--robots")
    robots = RobotFileParser()
    robots.parse(rules.splitlines())
    if not robots.can_fetch(AGENT, ANTHROPIC_ENGINEERING):
        raise SourceUnavailable("manual", "站点当前未开放此页面的自动读取")
    return [
        make_article(account["id"], row["url"], row["title"], row["url"], "engineering",
                     datetime.strptime(row["date"], "%b %d, %Y").date())
        for row in json.loads(anthropic_browser())
    ]


def post_label(text):
    text = " ".join(html.unescape(text).split())
    text = re.sub(r"https?://t\.co/\w+", "", text).strip()
    return (text[:70] + ("…" if len(text) > 70 else "")) or "查看原帖中的链接或媒体"


def post_url(account, link):
    name = account["url"].rsplit("/", 1)[-1]
    match = re.fullmatch(r"https://(?:www\.)?(?:x|twitter)\.com/([\w]+)/status/(\d{17,20})/?", link, re.ASCII)
    if not match or name.casefold() != match[1].casefold():
        return None
    return match[2], f"https://x.com/{name}/status/{match[2]}"


def collect_x_feed(account):
    raw = read_url(X_FEEDS[account["id"]])
    channel = ElementTree.fromstring(raw).find("channel")
    handle = account["url"].rsplit("/", 1)[-1]
    if channel is None or not normalize_name(channel.findtext("title", "")).endswith(f"(@{handle.lower()})"):
        raise ValueError("Wrong handle in public RSS")
    articles = {}
    for item in channel.findall("item"):
        identity = post_url(account, item.findtext("link", ""))
        if not identity:
            continue
        post_id, url = identity
        published = parsedate_to_datetime(item.findtext("pubDate", ""))
        articles[post_id] = make_article(account["id"], post_id, post_label(item.findtext("title", "")),
                                         url, "post", published)
    if not articles:
        raise ValueError("No matching post links in feed")
    return list(articles.values())


def collect_x(account, archive):
    token = os.environ.get("X_BEARER_TOKEN")
    if not token:
        raise SourceUnavailable("needs_credentials", "需要授权的 X API Token")
    headers = {"Authorization": "Bearer " + token}
    name = account["url"].rsplit("/", 1)[-1]
    lookup = api_json("https://api.x.com/2/users/by/username/" + name, {}, headers)
    user_id = lookup["data"]["id"]
    params = {"tweet.fields": "created_at", "max_results": 50}
    last_seen = max((item.get("externalId", "") for item in archive.values()
                     if item["sourceId"] == account["id"]), key=lambda value: int(value or 0), default="")
    if last_seen:
        params["since_id"] = last_seen
    articles = []
    for _ in range(4):
        result = api_json(f"https://api.x.com/2/users/{user_id}/tweets", params, headers)
        if result.get("errors") and not result.get("data"):
            raise SourceUnavailable("error", "X 未提供该账号的更新")
        for post in result.get("data", []):
            title = " ".join(post["text"].split())
            # Publish a short label and source link instead of embedding the full post.
            title = title[:70] + ("…" if len(title) > 70 else "")
            article = make_article(account["id"], post["id"], title, f"https://x.com/{name}/status/{post['id']}",
                                   "post", post["created_at"])
            article["externalId"] = post["id"]
            articles.append(article)
        # On first sync keep the most recent page plus every page needed to cover today.
        covered = any(item["date"] < datetime.now(BEIJING_TIME).date().isoformat() for item in articles)
        if not result.get("meta", {}).get("next_token") or (not last_seen and covered):
            return articles
        params["pagination_token"] = result["meta"]["next_token"]
    raise SourceUnavailable("error", "X 更新超过本轮读取上限，旧数据已保留")


def collect_source(account, archive, authorized_feeds, woshipm):
    result = {"sourceId": account["id"], "state": "ok", "detail": "", "received": 0}
    try:
        if alternate := authorized_feeds.get(str(account["id"])):
            articles = collect_authorized_feed(account, alternate)
            result["method"] = "指定订阅"
            result["received"] = len(articles)
            return result, articles
        match account["id"], account["platform"]:
            case 21, _:
                result["method"] = "官方更新日志"
                articles = collect_openai(account)
            case 22, _:
                result["method"] = "官方 RSS"
                articles = list(collect_gemini().values())
            case 23, _:
                result["method"] = "浏览器 RPA"
                articles = collect_anthropic(account)
            case _, "YouTube":
                articles = collect_youtube(account, result)
            case _, "X":
                try:
                    articles = collect_x(account, archive)
                    result["method"] = "X API"
                except READ_ERRORS:
                    if account["id"] == 7:
                        articles = xtracker_posts(account)
                        result.update(state="partial", method="XTracker", detail="仅收录追踪服务返回的公开动态")
                        return {**result, "received": len(articles)}, articles
                    if account["id"] not in X_FEEDS:
                        raise
                    articles = collect_x_feed(account)
                    result.update(method="XGo 公开订阅", detail="第三方收录可能滞后")
            case _, "微信公众号":
                if account["id"] not in WECHAT_FEEDS:
                    raise SourceUnavailable("manual", "未匹配到公开订阅，保留已提供的原文")
                articles = collect_wechat(account, result)
            case _, "人人都是产品经理":
                articles = collect_woshipm(account, result, woshipm)
            case _:
                raise SourceUnavailable("manual", "保留原文入口，等待开放订阅源或授权")
    except SourceUnavailable as error:
        result.update(state=error.state, detail=str(error))
        return result, []
    except HTTPError as error:
        result.update(state="error", detail=f"来源返回 HTTP {error.code}")
        return result, []
    except READ_ERRORS:
        result.update(state="error", detail="来源暂时无法读取或已变更格式")
        return result, []
    articles = list({item["id"]: item for item in articles}.values())
    result["received"] = len(articles)
    return result, articles


def robots_allows(origin, *paths):
    try:
        rules = read_url(origin + "/robots.txt").decode("utf-8")
    except HTTPError as error:
        return error.code in (404, 410)
    except READ_ERRORS:
        return False
    robots = RobotFileParser()
    robots.parse(rules.splitlines())
    return all(robots.can_fetch(AGENT, origin + path) for path in paths)


def teslarati_references():
    raw = read_url("https://www.teslarati.com/feed/")
    rows = []
    for item in ElementTree.fromstring(raw).findall("./channel/item"):
        link = item.findtext("link", "")
        body = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded", "")
        for url in re.findall(r'href=["\x27](https://(?:twitter|x)\.com/elonmusk/status/\d+)(?=["\x27?#])', body, re.I):
            rows.append({"url": url, "via": link})
    return rows


def xtracker_posts(account):
    # Public post-count API. It can omit replies, so always label this channel as partial.
    name = account["url"].rsplit("/", 1)[-1]
    since = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    payload = api_json(f"https://xtracker.polymarket.com/api/users/{name}/posts",
                       {"platform": "X", "startDate": since})
    articles = {}
    for row in payload.get("data") or []:
        post_id = str(row.get("platformId") or row.get("externalId") or row.get("platformPostId") or "")
        created = row.get("createdAt")
        if not created or not re.fullmatch(r"\d{17,20}", post_id):
            continue
        stamp = datetime.fromisoformat(created)
        if not stamp.tzinfo or abs(stamp.timestamp() * 1000 - ((int(post_id) >> 22) + 1288834974657)) > 60_000:
            continue
        title = post_label(row.get("content") or row.get("text") or "")
        articles[post_id] = make_article(account["id"], post_id, title,
                                         f"https://x.com/{name}/status/{post_id}", "post", stamp)
    if not articles:
        raise ValueError("No dated XTracker posts")
    return list(articles.values())


def reference_articles(account, references):
    articles = {}
    for row in references.get("rows", []):
        identity = post_url(account, row.get("url", ""))
        media = ("Latent Space" if re.fullmatch(r"https://latent\.space/p/ainews-[\w-]+/?", row.get("via", ""))
                 else "Teslarati" if re.fullmatch(r"https://www\.teslarati\.com/[\w-]+/?", row.get("via", ""))
                 else None)
        if not identity or not media:
            continue
        post_id, url = identity
        # The high 41 bits of a Snowflake are milliseconds since X's epoch.
        # A digest can cite an older post. Never date it by the digest or retrieval time.
        ms = (int(post_id) >> 22) + 1288834974657
        published = datetime.fromtimestamp(ms / 1000, timezone.utc)
        if published > datetime.now(timezone.utc) or published.year < 2011:
            continue
        caption = row.get("caption", "")
        useful = caption and normalize_name(caption) != normalize_name(account["name"])
        if post_id in articles and not useful:
            continue
        stamp = published.astimezone(BEIJING_TIME).strftime("%H:%M")
        title = post_label(caption) if useful else f'{account["name"]} 的 X 动态 · {stamp}'
        article = make_article(account["id"], post_id, title, url, "post", published,
                               f"{media} 公开报道引用了这条动态。时间按原帖编号换算，点击原文可查看完整内容。")
        article["referenceUrl"] = row["via"]
        articles[post_id] = article
    return list(articles.values())


def browser_fallback(sources, results):
    retry_feeds = []
    for state, _ in results:
        url = state.pop("_retryFeed", None)
        if url and state["state"] == "error":
            retry_feeds.append(url)
    missing = [(source, state, posts) for source, (state, posts) in zip(sources, results)
               if state["state"] not in {"ok", "partial"} and source["platform"] in {"微信公众号", "X"}]
    if not missing:
        return
    handles = [s["url"].rsplit("/", 1)[-1].lower() for s, _, _ in missing if s["platform"] == "X"]
    names = [normalize_name(s["name"]) for s, _, _ in missing
             if s["platform"] == "微信公众号" and s["id"] not in WECHAT_FEEDS]
    if handles and not robots_allows("https://latent.space", "/news/", "/p/ainews-example/"):
        handles = []
    if names and not robots_allows("https://wechat2rss.xlab.app", "/list/all"):
        names = []
    try:
        process = subprocess.run(
            ["node", str(ROOT / "scripts" / "collect_public.cjs")],
            input=json.dumps({"handles": handles, "names": names, "retryFeeds": retry_feeds}), check=True, timeout=150,
            cwd=ROOT, capture_output=True, env=browser_env(), encoding="utf-8",
        )
        output = json.loads(process.stdout)
    except READ_ERRORS:
        output = {}
    for source, state, posts in missing:
        if source["platform"] == "X":
            refs = output.get("references") or {}
            methods = ["RPA · Latent Space"] if refs.get("scanned") else []
            if source["id"] == 7:
                try:
                    refs = {"rows": [*refs.get("rows", []), *teslarati_references()]}
                    methods.append("Teslarati RSS")
                except READ_ERRORS:
                    pass
            if not methods:
                state.update(state="error", detail="未读取到公开索引，可配置 X API")
                continue
            posts.extend(reference_articles(source, refs))
            state.update(state="partial", method="、".join(methods),
                         detail="仅收录公开报道引用的原帖，完整时间线需 X API")
        else:
            for feed in output.get("retried") or []:
                if feed["url"] in WECHAT_FEEDS.get(source["id"], []):
                    try:
                        posts.extend(parse_wechat(source, feed))
                    except READ_ERRORS:
                        continue
                    state.update(state="ok", method="RPA · 浏览器补采", detail="第三方订阅可能滞后")
                    break
            for feed in output.get("feeds") or []:
                if posts:
                    break
                if (normalize_name(feed["name"]) != normalize_name(source["name"]) or
                        not re.fullmatch(r"https://wechat2rss\.xlab\.app/feed/[a-f0-9]{40}\.xml", feed["url"])):
                    continue
                try:
                    posts.extend(parse_wechat(source, read_url(feed["url"], limit=16_000_000), discovered=True))
                except READ_ERRORS:
                    continue
                state.update(state="partial", method="RPA · 公开订阅目录", detail="按名称匹配，待核对账号")
                break
            if not posts and state["state"] == "manual" and output.get("feeds") is not None:
                state.update(method="RPA · 公开订阅目录", detail="未找到同名订阅，需补充授权来源")
        state["received"] = len(posts)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == serialized:
        return
    with tempfile.NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf-8", newline="\n", delete=False,
    ) as temporary:
        target = Path(temporary.name)
        try:
            temporary.write(serialized)
            temporary.close()
            os.replace(target, path)
        finally:
            target.unlink(missing_ok=True)


def refresh():
    source_data = (ROOT / "dist" / "sources.js").read_text(encoding="utf-8-sig").strip()
    sources = [item for item in json.loads(source_data.removeprefix("const sources = ").removesuffix(";"))
               if item["platform"] in PLATFORMS]
    previous = json.loads(ARCHIVE.read_text(encoding="utf-8")) if ARCHIVE.exists() else []
    source_ids = {source["id"] for source in sources}
    archive = {item["id"]: item for item in previous if item["sourceId"] in source_ids}
    authorized_feeds = json.loads(os.environ.get("AUTHORIZED_FEEDS_JSON") or "{}")
    if not isinstance(authorized_feeds, dict) or not all(isinstance(value, str) for value in authorized_feeds.values()):
        raise ValueError("AUTHORIZED_FEEDS_JSON must map source IDs to authorized HTTPS feed URLs")
    with ThreadPoolExecutor(max_workers=5) as workers:
        needs_woshipm = any(s["platform"] == "人人都是产品经理" and not authorized_feeds.get(str(s["id"])) for s in sources)
        woshipm = workers.submit(woshipm_feed) if needs_woshipm else None
        results = list(workers.map(lambda account: collect_source(account, archive, authorized_feeds, woshipm), sources))
    browser_fallback(sources, results)
    status = []
    for state, articles in results:
        status.append(state)
        for article in articles:
            prior = archive.get(article["id"])
            if prior and (article.get("referenceUrl") or (prior.get("externalId") and not article.get("externalId"))):
                continue  # A citation must not replace a previously obtained direct post or API cursor.
            archive[article["id"]] = article
        state["latest"] = max((row["date"] for row in archive.values() if row["sourceId"] == state["sourceId"]),
                              default=None)
    articles = sorted(archive.values(), key=lambda item: (item["date"], item.get("publishedAt", ""), item["id"]),
                      reverse=True)
    write_json(ARCHIVE, articles)
    write_json(SNAPSHOT, {
        "checkedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources": status,
        "articles": articles,
    })
    for account, state in zip(sources, status):
        print(account["id"], account["name"], state["state"], state.get("method", ""), state["received"],
              state["detail"], flush=True)
    print(f"Archived articles: {len(articles)}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--watch", action="store_true", help="Refresh the preview every 15 minutes until stopped")
    args = parser.parse_args()
    while True:
        start = time.monotonic()
        refresh()
        if not args.watch:
            break
        time.sleep(max(60, 900 - (time.monotonic() - start)))
