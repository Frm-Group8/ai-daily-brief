// Collect public citations and discover new subscriptions. Never open the linked social posts.
const { chromium } = require(process.env.COLLECTOR_PLAYWRIGHT || "playwright");
const input = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const news = "https://latent.space";
const directory = "https://wechat2rss.xlab.app";
const normalize = value => value.replace(/\s/g, "").toLowerCase();

async function open(page, url) {
  const response = await page.goto(url, { waitUntil: "domcontentloaded", timeout: 18000 });
  if (!response?.ok() || new URL(page.url()).origin !== new URL(url).origin) {
    throw new Error("Unexpected response");
  }
}

async function citations(page) {
  await open(page, news + "/news/");
  const selector = 'a[href*="/p/ainews-"]';
  await page.locator(selector).first().waitFor({ state: "attached", timeout: 6000 });
  const links = await page.locator(selector).evaluateAll(nodes => nodes.map(a => a.href));
  const issues = [...new Set(links)].filter(url => /^https:\/\/latent\.space\/p\/ainews-[\w-]+\/?$/.test(url))
    .slice(0, 5);
  const rows = [];
  let scanned = 0;
  for (const url of issues) {
    try {
      await open(page, url);
      const anchors = page.locator('a[href*="/status/"]');
      await anchors.first().waitFor({ state: "attached", timeout: 3500 });
      const matches = await anchors.evaluateAll((links, handles) => links.flatMap(a => {
        const match = a.href.match(/^https:\/\/(?:www\.)?(?:x|twitter)\.com\/(\w+)\/status\/(\d{17,20})\/?(?:\?.*)?$/);
        if (!match || !handles.includes(match[1].toLowerCase()) || !a.getClientRects().length) return [];
        // Keep only the link and its own short caption. Nearby text can refer to a different post.
        const label = a.textContent.trim().replace(/^@?\w+:\s*/, "").replace(/\s+/g, " ");
        return [{ url: "https://x.com/" + match[1] + "/status/" + match[2],
          caption: label.length > 5 && !/^[@#]|https?:/i.test(label) && label.toLowerCase() !== match[1].toLowerCase()
            ? label.slice(0, 60) : "" }];
      }), input.handles);
      rows.push(...matches.map(item => ({ ...item, via: url })));
      scanned++;
    } catch { /* A private or unavailable issue does not invalidate the rest. */ }
  }
  return { rows, scanned };
}

async function subscriptions(page) {
  await open(page, directory + "/list/all");
  const links = page.locator('main a[href*="/feed/"]');
  await links.first().waitFor({ state: "attached", timeout: 6000 });
  const feeds = await links.evaluateAll(nodes => nodes.map(a => ({ name: a.innerText.trim(), url: a.href })));
  return feeds.filter(a => /^https:\/\/wechat2rss\.xlab\.app\/feed\/[a-f0-9]{40}\.xml$/.test(a.url)
    && input.names.includes(normalize(a.name)));
}

// A feed may load normally in a browser even when the HTTP client loses its connection.
// Only try the same public RSS URL once. Never receive user-provided secret feed URLs.
async function retrySubscriptions(browser) {
  const rows = [];
  for (const url of (input.retryFeeds || []).slice(0, 5)) {
    if (!/^https:\/\/wechat2rss\.(?:xlab\.app|bestblogs\.dev)\/feed\/[a-f0-9]{40}\.xml$/.test(url)) continue;
    const page = await browser.newPage();
    try {
      await page.route("**/*", route => route.request().url() === url
        && route.request().resourceType() === "document" ? route.continue() : route.abort());
      await open(page, url);
      // XML viewer markup differs across browsers. Parse only public RSS fields from the XML tree.
      const result = await page.evaluate(() => {
        const channel = document.querySelector("rss > channel");
        if (!channel) return null;
        const field = (node, name) => node.querySelector(":scope > " + name)?.textContent?.trim() || "";
        const items = Array.from(channel.querySelectorAll(":scope > item"), item => ({
          title: field(item, "title").slice(0, 500), link: field(item, "link").slice(0, 1024),
          pubDate: field(item, "pubDate").slice(0, 80),
        }));
        return { title: field(channel, "title").slice(0, 100), items: items.slice(0, 100) };
      });
      if (result?.items.length) rows.push({ url, ...result });
    } catch { /* Keep the existing failure instead of returning an empty success. */ }
    finally { await page.close(); }
  }
  return rows;
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.COLLECTOR_BROWSER || undefined });
  try {
    const run = async (origin, action) => {
      const page = await browser.newPage({ timezoneId: "Asia/Shanghai" });
      try {
        await page.route("**/*", route => {
          const request = route.request();
          const url = new URL(request.url());
          // Render the public, server-supplied links without loading trackers, embeds or login pages.
          return url.origin === origin && ["document", "stylesheet"].includes(request.resourceType())
            && !/^\/(api|account|login|subscribe)\//.test(url.pathname) ? route.continue() : route.abort();
        });
        return await action(page);
      } catch {
        return null;
      } finally {
        await page.close();
      }
    };
    const [references, feeds, retried] = await Promise.all([
      input.handles.length ? run(news, citations) : null,
      input.names.length ? run(directory, subscriptions) : null,
      retrySubscriptions(browser),
    ]);
    process.stdout.write(JSON.stringify({ references, feeds, retried }));
  } finally {
    await browser.close();
  }
}
main().catch(() => { process.exitCode = 1; });
