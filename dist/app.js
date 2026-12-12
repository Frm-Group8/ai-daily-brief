const $ = (selector) => document.querySelector(selector);
const encode = (value) => String(value ?? "").replace(/[&<>"']/g, (character) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[character]));
const time = (date) => '<time datetime="' + date + '">' + date.replaceAll("-", ".") + '</time>';
const external = (url, label, style) => url && /^https?:\/\//i.test(url)
  ? '<a class="' + style + '" href="' + encode(url) + '" target="_blank" rel="noopener noreferrer">' + label + '</a>'
  : "";

const platforms = ["微信公众号", "X", "YouTube", "官方网站", "人人都是产品经理"];
const visibleAccounts = sources.filter((account) => platforms.includes(account.platform));
const accountsById = new Map(visibleAccounts.map((account) => [account.id, account]));
const geminiSnapshot = typeof geminiFeed === "undefined" ? null : geminiFeed;
const manualUrls = new Set(stories.map((story) => story.url));
const statusLabels = { ok: "已检查", partial: "部分收录", needs_credentials: "待授权", error: "读取失败", manual: "待接入" };
const wechatKey = (story) => story.sourceId + "|" + story.date + "|" +
  story.title.normalize("NFKC").replace(/[\p{P}\s]/gu, "").toLowerCase();
const manualWechat = new Set(stories.filter(s => accountsById.get(s.sourceId)?.platform === "微信公众号")
  .map(wechatKey));
let liveSnapshot;
let liveRequestInProgress = false;
let visibleStories;
const counts = new Map();

function rebuildArticleList() {
  const collected = new Map([...(geminiSnapshot?.articles ?? []), ...(liveSnapshot?.articles ?? [])]
    .map((article) => [article.id, article]));
  visibleStories = [...stories, ...Array.from(collected.values()).filter((article) =>
    !manualUrls.has(article.url) && !manualWechat.has(wechatKey(article)))]
    .filter((story) => accountsById.has(story.sourceId))
    .sort((a, b) => b.date.localeCompare(a.date) || (b.publishedAt ?? "").localeCompare(a.publishedAt ?? ""));
  counts.clear();
  for (const story of visibleStories) {
    counts.set(story.sourceId, (counts.get(story.sourceId) || 0) + 1);
  }
  for (const badge of document.querySelectorAll("[data-article-count]")) {
    const count = counts.get(Number(badge.dataset.articleCount)) || 0;
    badge.textContent = count;
    badge.setAttribute("aria-label", count + " 篇文章");
    badge.hidden = count === 0;
  }
}

const shanghaiDate = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
});
function getShanghaiDate(now) {
  const { year, month, day } = Object.fromEntries(shanghaiDate.formatToParts(now).map(({ type, value }) => [type, value]));
  return year + "-" + month + "-" + day;
}

let today = getShanghaiDate(new Date());
let dateTimer;
let selectedAccount;
let selectedCategory = "";
let detailTrigger = null;

$("#account-count").textContent = visibleAccounts.length + " 个账号";
$("#platform-menu").innerHTML = platforms.map((platform) => {
  const accounts = visibleAccounts.filter((account) => account.platform === platform);
  const links = accounts.map((account) =>
    '<li><a class="account-link" href="#account-' + account.id + '" data-account="' + account.id + '">' +
    '<span>' + encode(account.name) + '</span>' +
    '<small data-article-count="' + account.id + '" hidden></small>' +
    '</a></li>'
  ).join("");
  return '<details class="platform"><summary><span class="chevron" aria-hidden="true"></span>' +
    '<span>' + encode(platform) + '</span><small aria-label="' + accounts.length + ' 个账号">' + accounts.length +
    '</small></summary><ul>' + links + '</ul></details>';
}).join("");

$("#news-filters").innerHTML = [["", "全部"], ...Object.entries(categories).map(([key, [label]]) => [key, label])]
  .map(([value, label]) => '<button type="button" class="filter" data-category="' + value +
    '" aria-pressed="' + (value === "") + '">' + label + '</button>')
  .join("");

function articleRow(story) {
  const [category, tone] = categories[story.category];
  const account = accountsById.get(story.sourceId);
  const accountLabel = selectedAccount ? "" : '<a href="#account-' + account.id + '">' + encode(account.name) + '</a>';
  return '<article class="article-row" data-tone="' + tone + '">' +
    '<div class="article-date">' + time(story.date) + '</div><div class="article-body">' +
    '<h3><button type="button" data-story="' + story.id + '">' + encode(story.title) + '</button></h3>' +
    '<div class="article-meta"><span class="topic">' + category + '</span>' + accountLabel +
    (story.referenceUrl ? '<span>报道引用</span>' : '') + '</div></div>' +
    external(story.url, "原文", "article-link") + '</article>';
}

function renderArticles() {
  const query = $("#news-search").value.trim().toLocaleLowerCase();
  const scope = selectedAccount
    ? visibleStories.filter((story) => story.sourceId === selectedAccount.id)
    : visibleStories.filter((story) => story.date === today);
  const result = scope.filter((story) =>
    (!selectedCategory || story.category === selectedCategory) &&
    (!query || [story.title, story.summary, accountsById.get(story.sourceId).name, categories[story.category][0]]
      .some((field) => field?.toLocaleLowerCase().includes(query)))
  );
  $("#feed-count").textContent = result.length + " 篇";
  if (result.length) {
    $("#news-grid").innerHTML = selectedAccount ? result.map(articleRow).join("") : platforms.map((platform) => {
      const articles = result.filter((story) => accountsById.get(story.sourceId).platform === platform);
      return articles.length
        ? '<section class="article-group" aria-label="' + encode(platform) + '"><div class="platform-heading">' +
          encode(platform) + '</div>' + articles.map(articleRow).join("") + '</section>'
        : "";
    }).join("");
    return;
  }

  const title = scope.length ? "没有符合条件的文章" : selectedAccount ? "这个账号暂无已收录文章" : "今天暂无已收录文章";
  const message = scope.length
    ? "可以清除搜索或换一个分类。"
    : selectedAccount
      ? (selectedAccount.url ? "可以打开账号原始页面查看。" : "表格里仅有账号名称，原始链接待补。")
      : "当天发布的文章收录后会在这里显示。";
  $("#news-grid").innerHTML = '<div class="empty"><h3>' + title + '</h3><p>' + message + '</p></div>';
}

function refreshDate() {
  const now = new Date();
  const currentDate = getShanghaiDate(now);
  const changed = currentDate !== today;
  today = currentDate;
  const label = $("#local-date");
  label.dateTime = today;
  label.textContent = today.replaceAll("-", ".");
  if (changed && !selectedAccount) renderArticles();
  clearTimeout(dateTimer);
  const nextMidnight = Date.parse(today + "T00:00:00+08:00") + 86_400_000;
  dateTimer = setTimeout(refreshDate, Math.max(100, nextMidnight - now.getTime() + 20));
}

function renderSelection() {
  const match = location.hash.match(/^#account-(\d+)$/);
  selectedAccount = match ? accountsById.get(Number(match[1])) : undefined;
  $("#feed-title").textContent = selectedAccount?.name || "今日资讯";
  $("#feed-context").textContent = selectedAccount?.platform || "文章看板";
  renderFeedNote();
  $("#source-action").innerHTML = external(selectedAccount?.url, "打开账号主页", "outline-link");

  const activeLink = selectedAccount ? $('[data-account="' + selectedAccount.id + '"]') : $("#home-link");
  $(".sidebar [aria-current]")?.removeAttribute("aria-current");
  activeLink.setAttribute("aria-current", "page");
  if (selectedAccount) activeLink.closest(".platform").open = true;

  selectedCategory = "";
  $("#news-search").value = "";
  for (const button of $("#news-filters").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", button.dataset.category === "");
  }
  renderArticles();
}

function renderFeedNote() {
  const note = $("#feed-note");
  note.textContent = selectedAccount
    ? selectedAccount.topic || (counts.has(selectedAccount.id) ? "按原文发布日期倒序" : "")
    : "按平台汇总当天发布的已收录文章";
  if (selectedAccount) {
    const state = liveSnapshot?.sources.find((source) => source.sourceId === selectedAccount.id);
    if (state) {
      note.textContent = syncDescription(state);
    } else if (selectedAccount.id === 22 && geminiSnapshot?.lastSuccessfulSync) {
      note.textContent = "订阅源最近同步 " + dateTime(geminiSnapshot.lastSuccessfulSync);
    }
  }
}

function dateTime(value) {
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai", dateStyle: "short", timeStyle: "short",
  }).format(new Date(value));
}

function syncDescription(item) {
  const parts = [statusLabels[item.state] || item.state, item.method];
  if (item.scanned) parts.push("扫描 " + item.scanned + " 篇");
  if (item.received) parts.push("本次读取 " + item.received + " 条");
  else if (item.state === "ok" || item.state === "partial") parts.push("本次未匹配到文章");
  if (item.latest) parts.push("最近收录的发布日期 " + item.latest);
  parts.push(item.detail);
  return parts.filter(Boolean).join(" · ");
}

function renderSyncStatus() {
  const received = liveSnapshot.sources.filter(item => item.received > 0).length;
  $("#show-sync").hidden = false;
  $("#show-sync").textContent = "采集 " + received + "/" + liveSnapshot.sources.length;
  $("#sync-time").textContent = "最近检查 " + dateTime(liveSnapshot.checkedAt) + "（北京时间）。本次有 " +
    received + " 个账号返回了内容，包含历史文章。";
  $("#sync-sources").innerHTML = platforms.map((platform) => {
    const states = liveSnapshot.sources.filter((item) => accountsById.get(item.sourceId)?.platform === platform);
    return '<section><h3>' + encode(platform) + '</h3><ul>' + states.map((item) =>
      '<li><strong>' + encode(accountsById.get(item.sourceId).name) + '</strong><span>' +
      encode(syncDescription(item)) + '</span></li>'
    ).join("") + '</ul></section>';
  }).join("");
}

async function refreshLive() {
  if (location.protocol === "file:" || document.hidden || liveRequestInProgress) return;
  liveRequestInProgress = true;
  try {
    const response = await fetch("live.json", { cache: "no-store" });
    if (!response.ok) return;
    const next = await response.json();
    if (!Number.isFinite(Date.parse(next.checkedAt)) || next.checkedAt === liveSnapshot?.checkedAt ||
        !Array.isArray(next.articles) || !Array.isArray(next.sources)) return;
    liveSnapshot = next;
    rebuildArticleList();
    renderFeedNote();
    renderSyncStatus();
    renderArticles();
  } catch {
    // Continue displaying the last successful snapshot when the network is unavailable.
  } finally {
    liveRequestInProgress = false;
  }
}

function setMobileMenu(open) {
  $(".mobile-menu").setAttribute("aria-expanded", open);
  $("#account-sidebar").classList.toggle("is-expanded", open);
}

function showStory(button) {
  const story = visibleStories.find((item) => item.id === button.dataset.story);
  if (!story) return;
  const account = accountsById.get(story.sourceId);
  detailTrigger = button;
  $("#detail-body").innerHTML =
    '<div class="detail-meta">' + encode(account.name) + ' · ' + time(story.date) + '</div>' +
    '<h2 id="detail-title">' + encode(story.title) + '</h2>' +
    (story.detail ? '<p>' + encode(story.detail) + '</p>' : '') +
    external(story.url, "查看原文", "primary-link") +
    (story.referenceUrl ? "　" + external(story.referenceUrl, "查看引用报道", "outline-link") : "");
  $("#detail").showModal();
}

$("#news-filters").addEventListener("click", (event) => {
  const selected = event.target.closest("button[data-category]");
  if (!selected) return;
  selectedCategory = selected.dataset.category;
  for (const button of $("#news-filters").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", button === selected);
  }
  renderArticles();
});

$("#news-search").addEventListener("input", renderArticles);
$("#news-grid").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-story]");
  if (button) showStory(button);
});
$("#detail").addEventListener("close", () => detailTrigger?.focus());
$("#show-sync").addEventListener("click", () => $("#sync-dialog").showModal());
$(".mobile-menu").addEventListener("click", (event) => {
  setMobileMenu(event.currentTarget.getAttribute("aria-expanded") !== "true");
});
$("#account-sidebar").addEventListener("click", (event) => {
  if (event.target.closest("a")?.hash === location.hash) setMobileMenu(false);
});
window.addEventListener("hashchange", () => {
  renderSelection();
  setMobileMenu(false);
  $("#feed-title").focus({ preventScroll: true });
  window.scrollTo(0, 0);
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    refreshDate();
    refreshLive();
  }
});
rebuildArticleList();
refreshDate();
renderSelection();
refreshLive();
setInterval(refreshLive, 60_000);
