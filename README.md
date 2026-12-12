# AI 每日资讯

首页按北京时间筛选当日发布的内容。点左侧账号可以查看已收录的历史文章。

## 本地采集和预览

安装 Python 3.13 和 Node.js 24。在项目目录首次运行下面的命令。Windows 已安装 Edge 时可以跳过安装 Chromium 的命令。

```powershell
npm.cmd ci --ignore-scripts
npx.cmd playwright install chromium
python scripts/collect.py --watch
```

保留这个窗口，另开一个终端进入同一个目录，启动网站。

```powershell
python -m http.server 8765 --bind 127.0.0.1 --directory dist
```

打开 [本机看板](http://127.0.0.1:8765/)。采集程序启动后立即执行第一轮，随后每 15 分钟检查一次。按 Ctrl+C 可停止对应进程。只运行一轮用 `python scripts/collect.py`。本机预览依赖电脑和这两个进程持续运行。

采集结果保存在 `data/articles.json`。网页每分钟检查 `dist/live.json`，切回标签页时也会检查。单个来源失败时保留旧文章。点右上角的「采集」可看每个账号本轮读取的条数、最新收录文章的发布日期和使用的渠道。「采集」的分子是本次返回内容的账号数，包括历史文章。账号本轮没有匹配内容时不计入分子。

## 采集范围

| 平台 | 如何检查 | 可能缺失的内容 |
| --- | --- | --- |
| 微信公众号 | 已核对 14 个账号的订阅名称、微信发布者编号和原文链接。遇到连接故障或服务器临时错误，Playwright 会用浏览器重新读取对应订阅。 | 订阅目录由第三方更新，可能延迟或截断。千问C端技术、银翼AI评测室和阿里云只保留已提供的文章，并检查公开目录是否新增同名订阅。 |
| X | 优先读取已配置的官方接口。Sam Altman、Greg Brockman、Demis Hassabis 可使用 XGo 公开订阅。其他账号由 Playwright 核对 Latent Space 最近五期公开报道的原帖链接。Elon Musk 还会尝试 XTracker 和 Teslarati 的公开引用。 | 报道引用只覆盖部分帖子，按原帖编号换算日期。XTracker 可能缺少回复。点击「查看引用报道」可以核对来源。 |
| YouTube | 优先使用已配置的 Data API，然后读取频道 Atom。如频道暂不可用，匹配 Feedly 缓存中的频道 ID、视频 ID 和原始发布日期。 | 订阅窗口只有最近 15 条。缓存有时较旧，请核对采集状态中的日期。 |
| 官方网站 | OpenAI API 日志读取官方 Markdown，Gemini App 读取官方 RSS，Anthropic Engineering 由 Playwright 读取公开文章列表。 | OpenAI 按官方日志日期合并，只有日期的条目沿用原站日期。 |
| 人人都是产品经理 | 读取全站 RSS 和当日分页，按署名筛选「是AD」「AI 新知社」「AIPM纯聊AI」。 | 没有匹配时显示零条。改名、站点未收入全站订阅或当日分页超过上限都可能造成遗漏。 |

公开目录见 [Wechat2RSS](https://wechat2rss.xlab.app/list/all)、[BestBlogs 公众号订阅](https://github.com/ginobefun/BestBlogs/blob/main/opml/bestblogs_wechat2rss_opml_all.opml) 和 [BestBlogs 公开 X 订阅](https://github.com/ginobefun/BestBlogs/blob/main/BestBlogs_RSS_Twitters.opml)。公开引用来自 [Latent Space](https://latent.space/news/) 和 [Teslarati](https://www.teslarati.com/feed/)。全站订阅见 [人人都是产品经理](https://www.woshipm.com/feed)。采集只保留标题或短标签、日期和链接，不保存网页全文、登录状态或验证码。

## 发布到 GitHub Pages

把项目提交到自己的 GitHub 仓库。在仓库 **Settings → Pages → Build and deployment → Source** 选 **GitHub Actions**，随后在 **Actions → Update the public AI dashboard → Run workflow** 手动运行一次。工作流每 15 分钟安排一次采集和发布，实际开始时间由 GitHub 队列决定。需要允许工作流向默认分支写入文章归档。

可在 **Settings → Secrets and variables → Actions** 配置以下可选值。密钥只放到 Secrets。不得把带密钥的订阅地址写进前端。只接入允许公开展示标题和链接的订阅。

| Secret | 用途 |
| --- | --- |
| `YOUTUBE_API_KEY` | 官方频道与上传列表查询 |
| `X_BEARER_TOKEN` | 有读取权限的 X API 账户 |
| `AUTHORIZED_FEEDS_JSON` | 已获许可的 RSS 或 Atom，格式为 `{"账号ID":"https://订阅地址"}`。可用于公众号和作者账号，账号 ID 见 `dist/sources.js`。 |

补充公众号时，对应 ID 为千问C端技术 `33`、银翼AI评测室 `39`、阿里云 `40`。指定来源优先于默认订阅。原来的文章链接和导读保存在 `dist/stories.js`。

首次部署后在 Actions 中确认采集和发布两个任务成功，打开实际 Pages 地址，核对右上角最近检查时间和账号状态。再次运行时应能看到检查时间更新。更新时延还包括订阅方的收录时间、任务排队和页面刷新时间。

## 离线测试

```powershell
python -m unittest discover -s scripts -p "test_*.py" -v
node --check scripts/collect_public.cjs
node --check dist/app.js
```
