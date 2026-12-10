(() => {
  const NOISE_TAGS = "script, style, noscript, svg, iframe, nav, footer, aside, form";
  // Keep the extension parser identical to app/cleaner.js and api/server.py (QA-DEF-04).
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
    ".sphinxsidebarwrapper"
  ].join(", ");
  const NOISE_RE =
    /(?:^|[-\s_])(ad|ads|banner|cookie|popup|promo|sidebar|subscribe|infobox|navbox|lang|languages|breadcrumb|related|share|social|toc)(?:$|[-\s_])/i;

  const clone = document.body.cloneNode(true);
  clone.querySelectorAll(NOISE_TAGS).forEach((n) => n.remove());
  clone.querySelectorAll(NOISE_SELECTORS).forEach((n) => n.remove());
  clone.querySelectorAll("[role]").forEach((n) => {
    if (NOISE_ROLES.split(", ").includes(n.getAttribute("role") || "")) n.remove();
  });
  clone.querySelectorAll("*").forEach((el) => {
    const className = typeof el.className === "string" ? el.className : "";
    const marker = `${className} ${el.id || ""}`;
    if (marker.trim() && NOISE_RE.test(marker)) {
      el.remove();
    }
  });

  const root = clone.querySelector("article") || clone.querySelector("main") || clone;
  const h1Title = (
    root.querySelector("h1")?.textContent ||
    clone.querySelector("h1")?.textContent ||
    ""
  )
    .replace(/\s+/g, " ")
    .trim();
  const blocks = Array.from(root.querySelectorAll("h1, h2, h3, h4, p, li, blockquote, pre"))
    .map((el) => el.textContent.replace(/\s+/g, " ").trim())
    .filter(Boolean);
  const uniqueBlocks = blocks.filter((line, idx) => idx === 0 || line !== blocks[idx - 1]);

  return {
    title: h1Title || document.title || "",
    url: window.location.href,
    content: uniqueBlocks.join("\n\n") || (root.textContent || "").replace(/\s+/g, " ").trim()
  };
})();
