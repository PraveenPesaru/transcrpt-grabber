import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { renderRichText } from "../services/richText";

describe("renderRichText", () => {
  it("returns null for empty or whitespace-only input", () => {
    expect(renderRichText("   \n  ")).toBeNull();
  });

  it("renders bold, italic, inline code, mentions, and links", () => {
    const html = renderToStaticMarkup(
      renderRichText(
        "Hello **Alice** and *Bob*, check `status` with @charlie at https://example.com/docs."
      )
    );
    expect(html).toContain('<strong class="rt-bold">Alice</strong>');
    expect(html).toContain('<em class="rt-italic">Bob</em>');
    expect(html).toContain('<code class="rt-code">status</code>');
    expect(html).toContain('<span class="rt-mention">@charlie</span>');
    expect(html).toContain(
      '<a href="https://example.com/docs" target="_blank" rel="noopener noreferrer" class="rt-link">'
    );
  });

  it("renders callout prefixes, bullet lists, and blockquotes", () => {
    const html = renderToStaticMarkup(
      renderRichText(
        "Action item: **Follow up** tomorrow\n- Send notes\n- Book room\n> Agreed by all"
      )
    );
    expect(html).toContain('<span class="rt-callout">Action item:</span>');
    expect(html).toContain('<ul class="rt-list">');
    expect(html).toContain("<li>Send notes</li>");
    expect(html).toContain("<li>Book room</li>");
    expect(html).toContain('<blockquote class="rt-blockquote">Agreed by all</blockquote>');
  });
});
