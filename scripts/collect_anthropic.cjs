const { chromium } = require(process.env.COLLECTOR_PLAYWRIGHT || "playwright");

async function collect() {
  const browser = await chromium.launch({
    executablePath: process.env.COLLECTOR_BROWSER || undefined,
  });
  try {
    const page = await browser.newPage();
    if (process.argv.includes("--robots")) {
      const response = await page.goto("https://www.anthropic.com/robots.txt", {
        waitUntil: "domcontentloaded", timeout: 18000,
      });
      if (!response?.ok()) throw new Error("Robots policy could not be read");
      console.log(await response.text());
      return;
    }
    await page.route("**/*", (route) => {
      const type = route.request().resourceType();
      return ["image", "media", "font"].includes(type) ? route.abort() : route.continue();
    });
    const response = await page.goto("https://www.anthropic.com/engineering", {
      waitUntil: "domcontentloaded", timeout: 22000,
    });
    if (!response?.ok()) throw new Error("Engineering list request failed");
    await page.locator("time").first().waitFor({ timeout: 8000 });

    const articles = await page.locator("time").evaluateAll((nodes) => nodes.flatMap((time) => {
      for (let card = time.parentElement; card && card.querySelectorAll("time").length === 1; card = card.parentElement) {
        const links = card.matches("a[href]") ? [card] : [...card.querySelectorAll("a[href]")];
        const link = links.find((anchor) => /^\/(research|engineering)\/[^/]/.test(anchor.getAttribute("href")));
        const heading = card.querySelector("h2, h3, h4") || link?.querySelector("h2, h3, h4");
        if (link && heading) return [{ title: heading.textContent.trim(), date: time.textContent.trim(), url: link.href }];
      }
      return [];
    }));
    if (!articles.length) throw new Error("No dated engineering cards found in the rendered page");
    console.log(JSON.stringify(articles));
  } finally {
    await browser.close();
  }
}
collect().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
