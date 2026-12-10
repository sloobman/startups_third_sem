/**
 * Client-side HTML cleaner and reading-time estimator for HoldIt.
 * Uses DOMParser safely (detached document, never executed) to strip ads,
 * scripts, nav bars, forms, and sidebars, returning plain text paragraphs.
 */

const NOISE_TAGS = "script, style, noscript, svg, iframe, nav, footer, aside, form";
// role-based and domain-specific containers leaked by real sites (QA-DEF-04):
// Wikipedia language panels, infoboxes, docs navigation, breadcrumbs, share bars.
const NOISE_ROLES = "navigation, banner, contentinfo, complementary, search, menu, menubar, dialog, alertdialog";
const NOISE_SELECTORS = [
  "[role='navigation']",
  "[role='banner']",
  "[role='contentinfo']",
  "[role='complementary']",
  "[role='search']",
  "[role='menu']",
  "[role='menubar']",
  "[aria-hidden='true']",
  ".infobox",
  "table.infobox",
  ".navbox",
  "#p-lang",
  ".vector-menu",
  ".vector-toc",
  ".language-list",
  ".lang-list",
  ".breadcrumb",
  ".breadcrumbs",
  ".share-bar",
  ".social-share",
  ".sphinxsidebar",
  ".sphinxsidebarwrapper",
  "[class*='related-posts']"
].join(", ");
const NOISE_RE =
  /(?:^|[-\s_])(ad|ads|banner|cookie|popup|promo|sidebar|subscribe|infobox|navbox|lang|languages|breadcrumb|related|share|social|toc)(?:$|[-\s_])/i;

export function cleanArticleInput(rawInput, fallbackTitle = "") {
  const input = String(rawInput || "").trim();
  if (!input) {
    return { title: fallbackTitle.trim(), cleanedText: "", wordCount: 0, readingMinutes: 1 };
  }

  let extractedTitle = "";
  let cleanedText = "";

  if (input.includes("<") && input.includes(">")) {
    const doc = new DOMParser().parseFromString(input, "text/html");
    doc.querySelectorAll(NOISE_TAGS).forEach((el) => el.remove());
    doc.querySelectorAll(NOISE_SELECTORS).forEach((el) => el.remove());
    doc.body?.querySelectorAll(`[role]`).forEach((el) => {
      if (NOISE_ROLES.split(", ").includes(el.getAttribute("role") || "")) el.remove();
    });
    if (doc.body) {
      doc.body.querySelectorAll("*").forEach((el) => {
        const className = typeof el.className === "string" ? el.className : "";
        const marker = `${className} ${el.id || ""}`;
        if (marker.trim() && NOISE_RE.test(marker)) {
          el.remove();
        }
      });
    }

    const container = doc.querySelector("article") || doc.querySelector("main") || doc.body;
    extractedTitle = (
      container?.querySelector("h1")?.textContent ||
      doc.querySelector("h1")?.textContent ||
      doc.title ||
      ""
    )
      .replace(/\s+/g, " ")
      .trim();

    const blocks = container
      ? Array.from(container.querySelectorAll("h1, h2, h3, h4, p, li, blockquote, pre"))
          .map((node) => node.textContent.replace(/\s+/g, " ").trim())
          .filter(Boolean)
      : [];

    const uniqueBlocks = blocks.filter((line, idx) => idx === 0 || line !== blocks[idx - 1]);
    cleanedText = uniqueBlocks.length
      ? uniqueBlocks.join("\n\n")
      : (container?.textContent || "").replace(/\s+/g, " ").trim();
  } else {
    cleanedText = input
      .split(/\r?\n/)
      .map((line) => line.replace(/[ \t]+/g, " ").trim())
      .filter(Boolean)
      .join("\n\n");
  }

  const words = cleanedText ? cleanedText.split(/\s+/).filter(Boolean).length : 0;
  const readingMinutes = Math.max(1, Math.ceil(words / 200));

  return {
    title: fallbackTitle.trim() || extractedTitle,
    cleanedText,
    wordCount: words,
    readingMinutes
  };
}

export function buildMarkdownExport(article) {
  const tagsLine = (article.tags || []).map((t) => `#${t}`).join(" ");
  const highlightsBlock = (article.highlights || []).length
    ? [
        "",
        "## Выделения и заметки",
        ...article.highlights.map((h) => `- > ${h.quote}${h.note ? `\n  Заметка: ${h.note}` : ""}`)
      ].join("\n")
    : "";

  return [
    `# ${article.title}`,
    "",
    `- Источник: ${article.url}`,
    `- Тип: ${article.content_type}`,
    `- Время чтения: ${article.reading_minutes} мин`,
    tagsLine ? `- Теги: ${tagsLine}` : "",
    "",
    article.cleaned_text || "",
    highlightsBlock
  ]
    .filter((line) => line !== "")
    .join("\n");
}
