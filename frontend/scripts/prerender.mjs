// After `vite build`: render the public page into dist/index.html, so visitors see the real
// page at once and crawlers that do not run JavaScript (most AI crawlers) read all of it.
import { readFile, writeFile } from "node:fs/promises";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { createServer } from "vite";

const server = await createServer({ server: { middlewareMode: true }, appType: "custom", logLevel: "error" });
try {
  const { default: Landing } = await server.ssrLoadModule("/src/pages/Landing.jsx");
  const html = renderToString(createElement(Landing));
  const { faqStructuredData } = await server.ssrLoadModule("/src/ui/AskOikko.jsx");
  const faq = JSON.stringify(faqStructuredData()).replaceAll("<", "\\u003c");
  const file = new URL("../dist/index.html", import.meta.url);
  const page = await readFile(file, "utf8");
  // The placeholder is <div id="root"><main class="seo-static">…</main></div> (index.html).
  const start = page.indexOf('<div id="root">');
  const close = page.indexOf("</main>", start);
  const end = page.indexOf("</div>", close);
  if (start < 0 || close < 0 || end < 0) throw new Error("dist/index.html has no #root placeholder");
  const filled = `${page.slice(0, start)}<div id="root">${html}${page.slice(end)}`;
  const out = filled.replace("</head>", `<script type="application/ld+json">${faq}</script>\n  </head>`);
  await writeFile(file, out);
  console.log(`prerendered the public page: ${html.length} characters`);
} finally {
  await server.close();
}
