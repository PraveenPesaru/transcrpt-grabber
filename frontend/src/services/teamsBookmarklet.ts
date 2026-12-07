/**
 * Generates a self-contained JavaScript bookmarklet that runs directly inside
 * Microsoft Stream (stream.aspx) or Teams Recap tabs to progressively scroll
 * the Transcript panel, collect structured entries without duplicates,
 * copy/download them, and send them back to the Transcriber app via postMessage.
 */

export function buildTranscriptBookmarkletSource(
  appUrl: string = "http://127.0.0.1:5173"
): string {
  const fn = async (targetAppUrl: string) => {
    const TS_RE = /\b(?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d{1,3})?\b/;
    const SR_TIME_RE = /\b(?:\d+\s+hours?\s*)?(?:\d+\s+minutes?\s*)?(?:\d+\s+seconds?)\b/gi;
    const norm = (s: string | null | undefined) => (s || "").replace(/\s+/g, " ").trim();
    const cleanSrTime = (s: string) => norm(s.replace(SR_TIME_RE, ""));

    interface Entry {
      speaker: string | null;
      timestamp: string | null;
      text: string;
      header?: boolean;
    }

    // Header-only item: "<Speaker name><spoken time e.g. 2 minutes 16 seconds><2:16>"
    const HEADER_SR_RE =
      /^(.{1,100}?)\s*(?:\d+\s+hours?\s*)?(?:\d+\s+minutes?\s*)?\d+\s+seconds?\s*((?:\d{1,2}:)?\d{1,2}:\d{2})$/i;
    const HEADER_PLAIN_RE = /^([^.!?]{1,80}?)\s*((?:\d{1,2}:)?\d{1,2}:\d{2})$/;

    const findContainer = (): HTMLElement | null => {
      const selectors = [
        '[data-tid="call-transcript"]',
        '[data-tid="transcript-panel"]',
        '[data-tid*="transcript" i][role="list"]',
        '[role="list"][aria-label*="transcript" i]',
        '[role="log"][aria-label*="transcript" i]',
        '[aria-label*="transcript" i] [role="list"]',
      ];
      for (const sel of selectors) {
        const el = document.querySelector<HTMLElement>(sel);
        if (el && el.offsetParent !== null) return el;
      }
      const lists = Array.from(document.querySelectorAll<HTMLElement>('[role="list"], [role="log"]'));
      for (const listEl of lists) {
        if (listEl.offsetParent === null) continue;
        const items = listEl.querySelectorAll('[role="listitem"]');
        if (items.length >= 1) {
          for (let i = 0; i < Math.min(items.length, 5); i += 1) {
            if (TS_RE.test(items[i].textContent || "")) return listEl;
          }
        }
      }
      const headings = Array.from(
        document.querySelectorAll<HTMLElement>("h1, h2, h3, [role='heading'], div, span")
      );
      for (const h of headings) {
        if (norm(h.textContent) === "Transcript" && h.offsetParent !== null) {
          let parent: HTMLElement | null = h.parentElement;
          for (let depth = 0; depth < 6 && parent; depth += 1) {
            const scrollables = Array.from(parent.querySelectorAll<HTMLElement>("*")).filter(
              (el) => {
                if (el.offsetParent === null) return false;
                const style = window.getComputedStyle(el);
                return (
                  (style.overflowY === "auto" || style.overflowY === "scroll") &&
                  el.scrollHeight > el.clientHeight + 20 &&
                  el.clientHeight > 120
                );
              }
            );
            if (scrollables.length > 0) return scrollables[0];
            parent = parent.parentElement;
          }
        }
      }
      return null;
    };

    const findScroller = (start: HTMLElement): HTMLElement => {
      let cur: HTMLElement | null = start;
      while (cur && cur !== document.body) {
        const style = window.getComputedStyle(cur);
        if (
          (style.overflowY === "auto" || style.overflowY === "scroll") &&
          cur.scrollHeight > cur.clientHeight + 8
        ) {
          return cur;
        }
        cur = cur.parentElement;
      }
      return start;
    };

    const getItems = (container: HTMLElement): HTMLElement[] => {
      const itemSelectors = [
        '[role="listitem"]',
        '[data-tid*="transcript-entry" i]',
        '[data-tid*="utterance" i]',
        '[data-tid*="transcript-item" i]',
      ];
      for (const sel of itemSelectors) {
        const nodes = Array.from(container.querySelectorAll<HTMLElement>(sel));
        if (nodes.length > 0) return nodes;
      }
      return Array.from(container.children) as HTMLElement[];
    };

    const parseItem = (el: HTMLElement): Entry | null => {
      const raw = norm(el.textContent);
      if (
        !raw ||
        /^(loading|fetching transcript)\.{0,3}$/i.test(raw) ||
        /started transcription$/i.test(raw) ||
        /^AI-generated content may be incorrect$/i.test(raw)
      ) {
        return null;
      }

      const hm = raw.match(HEADER_SR_RE) || raw.match(HEADER_PLAIN_RE);
      if (hm) {
        const name = norm(hm[1]);
        if (name) return { speaker: name, timestamp: hm[2], text: "", header: true };
      }

      const speakerEl = el.querySelector(
        '[data-tid*="speaker" i], [data-tid*="author" i], [class*="speaker" i], [class*="author" i], h3, h4, strong'
      );
      let speaker = speakerEl ? norm(speakerEl.textContent) : "";

      const timeEl = el.querySelector(
        'time, [datetime], [data-tid*="timestamp" i], [class*="timestamp" i]'
      );
      const tsFromEl = timeEl ? norm(timeEl.textContent).match(TS_RE) : null;
      let timestamp = tsFromEl ? tsFromEl[0] : "";

      const textEl = el.querySelector(
        '[data-tid*="transcript-text" i], [data-tid*="utterance-text" i], [data-tid*="content" i], [class*="transcriptText" i], p'
      );
      let text = textEl ? norm(textEl.textContent) : "";

      // Smart structural fallback (especially for Stream stream.aspx):
      // Header typically has "Speaker Name  0:03" followed by body text.
      if (!text || (!speaker && !timestamp)) {
        const tsMatch = raw.match(TS_RE);
        if (tsMatch && tsMatch.index !== undefined && tsMatch.index < 90) {
          if (!timestamp) timestamp = tsMatch[0];
          const beforeTs = norm(raw.slice(0, tsMatch.index));
          const afterTs = norm(raw.slice(tsMatch.index + tsMatch[0].length));
          if (!speaker && beforeTs && beforeTs.length <= 75 && !/[.!?]$/.test(beforeTs)) {
            speaker = beforeTs;
          }
          if (!text && afterTs) {
            text = afterTs;
          }
        }
      }

      if (!text) {
        text = raw;
        if (speaker && text.startsWith(speaker)) text = norm(text.slice(speaker.length));
        if (timestamp) text = norm(text.replace(timestamp, ""));
      }

      speaker = cleanSrTime(speaker);
      text = cleanSrTime(text);

      if (!text || text === speaker) return null;
      return {
        speaker: speaker || null,
        timestamp: timestamp || null,
        text,
      };
    };

    const container = findContainer();
    if (!container) {
      alert("No visible Transcript panel found. Open the Transcript pane on this page first.");
      return;
    }

    const scroller = findScroller(container);
    const seen = new Set<string>();
    const entries: Entry[] = [];
    let curSpeaker: string | null = null;
    let curTime: string | null = null;
    const collect = (): number => {
      let added = 0;
      for (const item of getItems(container)) {
        const entry = parseItem(item);
        if (!entry) continue;
        if (entry.header) {
          curSpeaker = entry.speaker;
          curTime = entry.timestamp;
          continue;
        }
        if (!entry.speaker && curSpeaker) entry.speaker = curSpeaker;
        if (!entry.timestamp && curTime) entry.timestamp = curTime;
        const key = `${(entry.timestamp || "").toLowerCase()}|${entry.text.toLowerCase()}`;
        if (seen.has(key)) continue;
        seen.add(key);
        entries.push(entry);
        added += 1;
      }
      return added;
    };

    const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
    const isScrollable = scroller.scrollHeight > scroller.clientHeight + 8;
    if (isScrollable) {
      scroller.scrollTop = 0;
      await sleep(250);
    }
    collect();

    if (isScrollable) {
      let bottomHits = 0;
      let stalls = 0;
      let lastTop = -1;
      let lastCount = entries.length;
      let noNew = 0;
      for (let i = 0; i < 300; i += 1) {
        const step = Math.max(120, Math.floor(scroller.clientHeight * 0.75));
        scroller.scrollTop = Math.min(scroller.scrollHeight, scroller.scrollTop + step);
        await sleep(220);
        collect();
        const atBottom = scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 4;
        // Stop as soon as the bottom has been reached a couple of times,
        // regardless of whether the list keeps re-rendering items.
        bottomHits = atBottom ? bottomHits + 1 : 0;
        if (bottomHits >= 2) break;
        // Stop if the scroll position stops moving.
        stalls = scroller.scrollTop === lastTop ? stalls + 1 : 0;
        lastTop = scroller.scrollTop;
        if (stalls >= 3) break;
        // Stop if many passes find nothing new.
        noNew = entries.length === lastCount ? noNew + 1 : 0;
        lastCount = entries.length;
        if (noNew >= 12) break;
      }
      scroller.scrollTop = 0;
    }

    if (entries.length === 0) {
      alert("Transcript panel was found, but no entries could be read.");
      return;
    }

    const meetingTitle =
      norm(document.title).replace(/\s*\|\s*Microsoft Teams.*$/i, "") || "Teams Meeting";
    const fullText = entries
      .map((e) => {
        const prefix = [e.timestamp ? `[${e.timestamp}]` : "", e.speaker ? `${e.speaker}:` : ""]
          .filter(Boolean)
          .join(" ");
        return prefix ? `${prefix} ${e.text}` : e.text;
      })
      .join("\n");

    let copied = false;
    try {
      await navigator.clipboard.writeText(fullText);
      copied = true;
    } catch {
      copied = false;
    }

    const existingBox = document.getElementById("tg-bookmarklet-box");
    if (existingBox) existingBox.remove();

    const box = document.createElement("div");
    box.id = "tg-bookmarklet-box";
    box.style.cssText =
      "position:fixed;bottom:20px;right:20px;z-index:999999;background:#0f172a;color:#fff;padding:14px 16px;border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,0.3);font-family:sans-serif;font-size:13px;max-width:380px;";
    const msg = document.createElement("div");
    msg.textContent = copied
      ? `Copied ${entries.length} transcript lines to clipboard.`
      : `Collected ${entries.length} transcript lines. Click Copy or Show transcript in app.`;
    msg.style.marginBottom = "10px";
    const row = document.createElement("div");
    row.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;";

    const copyBtn = document.createElement("button");
    copyBtn.textContent = "Copy";
    copyBtn.style.cssText =
      "padding:6px 10px;border:none;border-radius:6px;background:#2563eb;color:#fff;cursor:pointer;font-weight:600;";
    copyBtn.onclick = () => {
      void navigator.clipboard.writeText(fullText);
      copyBtn.textContent = "Copied!";
    };

    const dlBtn = document.createElement("button");
    dlBtn.textContent = "Download .txt";
    dlBtn.style.cssText =
      "padding:6px 10px;border:none;border-radius:6px;background:#334155;color:#fff;cursor:pointer;font-weight:600;";
    dlBtn.onclick = () => {
      const blob = new Blob([fullText], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "teams-transcript.txt";
      a.click();
      URL.revokeObjectURL(url);
    };

    const returnBtn = document.createElement("button");
    returnBtn.textContent = "Show transcript in app";
    returnBtn.style.cssText =
      "padding:6px 10px;border:none;border-radius:6px;background:#16a34a;color:#fff;cursor:pointer;font-weight:600;";
    returnBtn.onclick = () => {
      const handoffObj = {
        meetingTitle,
        entries,
        extractedAt: new Date().toISOString(),
        sourceUrl: window.location.href,
      };
      const jsonStr = JSON.stringify(handoffObj);
      const bytes = new TextEncoder().encode(jsonStr);
      let bin = "";
      for (let i = 0; i < bytes.length; i += 1) {
        bin += String.fromCharCode(bytes[i]);
      }
      const encoded = encodeURIComponent(btoa(bin));
      const baseUrl = targetAppUrl.split("#")[0];
      const destUrl = encoded.length < 180000 ? `${baseUrl}#tg=${encoded}` : baseUrl;

      const appWin = window.open(destUrl, "meeting-transcriber-app");
      if (!appWin) {
        alert("Popup was blocked. Allow popups for this site, or switch to your app tab.");
        return;
      }
      try {
        appWin.focus();
      } catch {
        // ignore focus errors
      }

      box.remove();

      // Also attempt postMessage in case the app tab is reused or hash is truncated
      const targetOrigin = new URL(targetAppUrl).origin;
      const msgPayload = {
        channel: "TEAMS_BOOKMARKLET_HANDOFF",
        type: "TG_BOOKMARKLET_TRANSCRIPT",
        payload: handoffObj,
      };
      let attempts = 0;
      const timer = window.setInterval(() => {
        attempts += 1;
        if (attempts > 10 || appWin.closed) {
          window.clearInterval(timer);
          return;
        }
        try {
          appWin.postMessage(msgPayload, targetOrigin);
        } catch {
          // ignore
        }
      }, 300);
    };

    const closeBtn = document.createElement("button");
    closeBtn.textContent = "Close";
    closeBtn.style.cssText =
      "padding:6px 10px;border:none;border-radius:6px;background:transparent;color:#cbd5e1;cursor:pointer;";
    closeBtn.onclick = () => box.remove();

    row.append(copyBtn, dlBtn, returnBtn, closeBtn);
    box.append(msg, row);
    document.body.appendChild(box);
  };

  return `javascript:(${fn.toString()})(${JSON.stringify(appUrl)});`;
}
