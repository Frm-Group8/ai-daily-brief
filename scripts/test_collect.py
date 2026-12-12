"""Offline checks for dates, identity, fallback handling and archive safety."""

import json
import unittest
from concurrent.futures import Future
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

import collect as c


class CollectTests(unittest.TestCase):
    def test_shanghai_midnight_and_missing_offset(self):
        def make(stamp):
            return c.make_article(1, "a", "sample", "https://example.org/item", "post", stamp)

        self.assertEqual(make("2026-01-05T15:59:59Z")["date"], "2026-01-05")
        self.assertEqual(make("2026-01-05T16:00:00Z")["date"], "2026-01-06")
        with self.assertRaises(ValueError):
            make("2026-01-05T16:00:00")

    def test_wechat_identity_and_duplicate_links(self):
        account = {"id": 30, "name": "美团技术团队"}
        item = """<item><title>A</title><link>https://mp.weixin.qq.com/s?__biz=MjM5NjQ5MTI5OA==
&amp;mid=1&amp;idx=2&amp;sn=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa&amp;sessionid=12345</link>
<pubDate>Mon, 05 Jan 2026 16:10:00 GMT</pubDate></item>""".replace("\n", "")
        rss = "<rss><channel><title>美团技术团队</title>" + item * 2 + "</channel></rss>"
        rows = c.parse_wechat(account, rss)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2026-01-06")
        self.assertNotIn("sessionid", rows[0]["url"])
        for invalid in ["MjM5NjQ5MTI5OA==", "mp.weixin.qq.com", "美团技术团队"]:
            with self.assertRaises(ValueError):
                c.parse_wechat(account, rss.replace(invalid, "wrong"))

    def test_browser_retry_only_for_transport_errors(self):
        account = {"id": 42, "name": "滴滴技术", "platform": "微信公众号"}
        url = c.WECHAT_FEEDS[42][0]
        feed = {"url": url, "title": account["name"], "items": [
            {"title": "A", "pubDate": "Mon, 05 Jan 2026 16:10:00 GMT",
             "link": "https://mp.weixin.qq.com/s?__biz=MzU1ODEzNjI2NA==&mid=2&idx=1&sn=" + "1" * 32}]}
        with patch.object(c, "read_url", side_effect=TimeoutError):
            job = c.collect_source(account, {}, {}, None)
        self.assertEqual(job[0]["state"], "error")
        with patch.object(c.subprocess, "run") as run:
            run.return_value.stdout = json.dumps({"retried": [feed]})
            c.browser_fallback([account], [job])
            self.assertEqual(json.loads(run.call_args.kwargs["input"])["retryFeeds"], [url])
        self.assertEqual(job[0]["state"], "ok")
        self.assertEqual(len(job[1]), 1)
        with patch.object(c, "read_url", side_effect=c.HTTPError(url, 403, "denied", {}, None)):
            state, _ = c.collect_source(account, {}, {}, None)
            self.assertNotIn("_retryFeed", state)

    def test_youtube_and_cache_share_identity(self):
        channel_id = c.YOUTUBE_IDS[15]
        account = {"id": 15}
        atom = f"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
<entry><yt:channelId>{channel_id}</yt:channelId><yt:videoId>Abcd_ef1234</yt:videoId>
<title>Title</title><published>2026-01-05T22:30:00Z</published></entry></feed>"""
        official = c.youtube_feed(account, channel_id, atom)
        with self.assertRaises(ValueError):
            c.youtube_feed(account, "wrong", atom)
        url = "https://www.youtube.com/feeds/videos.xml?channel_id=" + channel_id
        stream = "feed/" + url
        stamp = datetime(2026, 1, 5, 22, 30, tzinfo=timezone.utc)
        payload = {"id": stream, "items": [{"originId": "yt:video:Abcd_ef1234", "origin": {"streamId": stream},
                                             "published": stamp.timestamp() * 1000, "title": "Title"}]}
        state = {}
        with patch.dict(c.os.environ, {"YOUTUBE_API_KEY": ""}), patch.object(c, "read_url", side_effect=TimeoutError), \
                patch.object(c, "api_json", return_value=payload):
            self.assertEqual(c.collect_youtube(account, state), official)
            self.assertEqual(state["state"], "partial")
            payload["items"][0]["origin"]["streamId"] = "wrong"
            with self.assertRaises(c.SourceUnavailable):
                c.collect_youtube(account, state)

    def test_original_x_date_and_handle(self):
        account = {"id": 5, "name": "Koray", "url": "https://x.com/koraykv"}
        post_id = str((int(datetime(2025, 4, 6, 18, tzinfo=timezone.utc).timestamp() * 1000) - 1288834974657) << 22)
        link = "https://x.com/KorayKV/status/" + post_id
        ref = {"url": link, "via": "https://latent.space/p/ainews-example/"}
        rows = c.reference_articles(account, {"rows": [ref, ref, {**ref, "url": link.replace("KorayKV", "other")},
                                                       {**ref, "via": "https://example.org/"}]})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2025-04-07")
        self.assertNotIn("externalId", rows[0])

    def test_woshipm_requires_exact_author(self):
        feed = Future()
        stamp = datetime(2026, 1, 5, tzinfo=timezone.utc)
        feed.set_result(({"https://www.woshipm.com/ai/1.html": ("ai新知社", "A", stamp),
                          "https://www.woshipm.com/ai/2.html": ("新ai新知社", "B", stamp)}, True))
        account = {"id": 18, "name": "AI 新知社"}
        self.assertEqual([a["title"] for a in c.collect_woshipm(account, {}, feed)], ["A"])
        self.assertEqual(c.collect_woshipm({"id": 17, "name": "是AD"}, {}, feed), [])

    def test_failure_keeps_existing_items_and_api_cursor(self):
        directory = c.ROOT / "data"
        with TemporaryDirectory(dir=directory) as tmp:
            archive = Path(tmp) / "archive.json"
            snapshot = Path(tmp) / "live.json"
            original = c.make_article(2, "123", "original", "https://x.com/sama/status/123", "post",
                                      "2025-02-01T10:00:00Z")
            original["externalId"] = "123"
            c.write_json(archive, [original])

            def failed(account, *_):
                posts = [{**original, "title": "indirect", "referenceUrl": "https://example.org"}] if account["id"] == 2 else []
                return {"sourceId": account["id"], "state": "error", "detail": "test", "received": 0}, posts

            with patch.object(c, "ARCHIVE", archive), patch.object(c, "SNAPSHOT", snapshot), \
                    patch.object(c, "collect_source", side_effect=failed), patch.object(c, "woshipm_feed"), \
                    patch.object(c, "browser_fallback"), patch.dict(c.os.environ, {"AUTHORIZED_FEEDS_JSON": ""}), \
                    patch("builtins.print"):
                c.refresh()
            live = json.loads(snapshot.read_text("utf-8"))
            self.assertEqual(live["articles"], [original])
            self.assertEqual(len(live["sources"]), 34)
            self.assertEqual(live["sources"][0]["latest"], "2025-02-01")


if __name__ == "__main__":
    unittest.main()
