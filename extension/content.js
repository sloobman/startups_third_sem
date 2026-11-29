(() => {
  const NOISE_TAGS = "script, style, noscript, svg, iframe, nav, footer, aside, form";
  const NOISE_RE = /(?:^|[-\s_])(ad|ads|banner|cookie|popup|promo|sidebar|subscribe)(?:$|[-\s_])/i;

  const clone = document.body.cloneNode(true);
  clone.querySelectorAll(NOISE_TAGS).forEach((n) => n.remove());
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
