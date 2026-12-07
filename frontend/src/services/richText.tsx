import React from "react";

const INLINE_TOKEN_RE =
  /(https?:\/\/[^\s<>"')]+|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|`[^`\n]+`|@[A-Za-z0-9][A-Za-z0-9._-]*)/g;

const CALLOUT_PREFIX_RE =
  /^(Action(?:\s+Item)?|TODO|Decision|Follow-?up|Note|Question|Summary):\s*/i;

function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  let lastIndex = 0;
  let tokenIdx = 0;

  // Highlight leading callout label if present
  const calloutMatch = CALLOUT_PREFIX_RE.exec(text);
  if (calloutMatch) {
    nodes.push(
      <span key={`${keyPrefix}-callout`} className="rt-callout">
        {calloutMatch[0].trim()}
      </span>,
      " "
    );
    lastIndex = calloutMatch[0].length;
  }

  INLINE_TOKEN_RE.lastIndex = lastIndex;
  let match: RegExpExecArray | null;
  while ((match = INLINE_TOKEN_RE.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }
    const token = match[0];
    const key = `${keyPrefix}-${tokenIdx++}`;

    if (token.startsWith("http://") || token.startsWith("https://")) {
      const cleanUrl = token.replace(/[.,;!?]+$/, "");
      const trailing = token.slice(cleanUrl.length);
      nodes.push(
        <a
          key={key}
          href={cleanUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="rt-link"
        >
          {cleanUrl}
        </a>
      );
      if (trailing) {
        nodes.push(trailing);
      }
    } else if (
      (token.startsWith("**") && token.endsWith("**")) ||
      (token.startsWith("__") && token.endsWith("__"))
    ) {
      nodes.push(
        <strong key={key} className="rt-bold">
          {token.slice(2, -2)}
        </strong>
      );
    } else if (token.startsWith("*") && token.endsWith("*")) {
      nodes.push(
        <em key={key} className="rt-italic">
          {token.slice(1, -1)}
        </em>
      );
    } else if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code key={key} className="rt-code">
          {token.slice(1, -1)}
        </code>
      );
    } else if (token.startsWith("@")) {
      nodes.push(
        <span key={key} className="rt-mention">
          {token}
        </span>
      );
    } else {
      nodes.push(token);
    }

    lastIndex = match.index + token.length;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }

  return nodes;
}

const BULLET_LINE_RE = /^\s*(?:[-*•]|\d+[.)])\s+(.*)$/;
const QUOTE_LINE_RE = /^\s*>\s?(.*)$/;

/**
 * Safely converts transcript text into rich-text React elements
 * supporting paragraphs, bullet/numbered lists, blockquotes,
 * callout labels, **bold**, *italic*, `code`, @mentions, and URLs.
 */
export function renderRichText(text: string): React.ReactNode {
  const normalized = text.replace(/\r\n/g, "\n").trim();
  if (!normalized) {
    return null;
  }

  const lines = normalized.split("\n");
  const blocks: React.ReactNode[] = [];
  let listItems: string[] = [];
  let quoteLines: string[] = [];
  let paragraphLines: string[] = [];
  let blockIdx = 0;

  const flushParagraph = () => {
    if (paragraphLines.length === 0) return;
    const key = `p-${blockIdx++}`;
    blocks.push(
      <p key={key} className="rt-paragraph">
        {paragraphLines.map((line, i) => (
          <React.Fragment key={`${key}-l-${i}`}>
            {i > 0 && <br />}
            {renderInline(line, `${key}-l-${i}`)}
          </React.Fragment>
        ))}
      </p>
    );
    paragraphLines = [];
  };

  const flushList = () => {
    if (listItems.length === 0) return;
    const key = `ul-${blockIdx++}`;
    blocks.push(
      <ul key={key} className="rt-list">
        {listItems.map((item, i) => (
          <li key={`${key}-li-${i}`}>{renderInline(item, `${key}-li-${i}`)}</li>
        ))}
      </ul>
    );
    listItems = [];
  };

  const flushQuote = () => {
    if (quoteLines.length === 0) return;
    const key = `q-${blockIdx++}`;
    blocks.push(
      <blockquote key={key} className="rt-blockquote">
        {quoteLines.map((line, i) => (
          <React.Fragment key={`${key}-ql-${i}`}>
            {i > 0 && <br />}
            {renderInline(line, `${key}-ql-${i}`)}
          </React.Fragment>
        ))}
      </blockquote>
    );
    quoteLines = [];
  };

  for (const line of lines) {
    if (!line.trim()) {
      flushParagraph();
      flushList();
      flushQuote();
      continue;
    }

    const bulletMatch = BULLET_LINE_RE.exec(line);
    if (bulletMatch) {
      flushParagraph();
      flushQuote();
      listItems.push(bulletMatch[1]);
      continue;
    }

    const quoteMatch = QUOTE_LINE_RE.exec(line);
    if (quoteMatch) {
      flushParagraph();
      flushList();
      quoteLines.push(quoteMatch[1]);
      continue;
    }

    flushList();
    flushQuote();
    paragraphLines.push(line);
  }

  flushParagraph();
  flushList();
  flushQuote();

  return <div className="rt-content">{blocks}</div>;
}
