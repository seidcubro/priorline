/**
 * Counting visits, without cookies and without saving anything in the browser.
 *
 * What is sent is the page, the site the visitor arrived from, any campaign
 * tag on the link, and how long the page was open. The session id below lives
 * in this module's memory and is gone when the tab closes or reloads. Nothing
 * here reads or writes a cookie, localStorage or sessionStorage, and it has to
 * stay that way: the privacy page says so in as many words.
 *
 * A browser that sends Global Privacy Control or Do Not Track sends nothing.
 * The server checks the same two signals again and drops the count if it
 * arrives anyway.
 */

import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { API_BASE } from "../api";

const session =
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : Math.random().toString(36).slice(2) + Date.now().toString(36);

let first = true;
// The page being read: when it was last brought to the front, and the seconds
// it had already been read for before that.
let open: { path: string; at: number | null; spent: number } | null = null;

/** The visitor has asked not to be counted, or this is my own machine. */
function off(): boolean {
  if (typeof window === "undefined") return true;
  const nav = navigator as Navigator & {
    globalPrivacyControl?: boolean;
    msDoNotTrack?: string;
  };
  if (nav.globalPrivacyControl === true) return true;
  if (nav.doNotTrack === "1" || nav.msDoNotTrack === "1") return true;
  if ((window as Window & { doNotTrack?: string }).doNotTrack === "1") return true;
  return /^(localhost|127\.0\.0\.1)$/.test(window.location.hostname);
}

function send(body: Record<string, unknown>): void {
  if (off()) return;
  try {
    const url = `${API_BASE}/visits`;
    const text = JSON.stringify({ session, ...body });
    // text/plain keeps this a simple request: no preflight, and it still
    // goes out while the page is being closed.
    const sent =
      typeof navigator.sendBeacon === "function" &&
      navigator.sendBeacon(url, new Blob([text], { type: "text/plain" }));
    if (!sent) {
      void fetch(url, {
        method: "POST",
        body: text,
        keepalive: true,
        headers: { "Content-Type": "text/plain" },
      }).catch(() => undefined);
    }
  } catch {
    // Counting must never be the reason a page breaks.
  }
}

/** The tab went to the back or closed. Time in the back is not reading. */
function pause(): void {
  if (!open || open.at === null) return;
  open.spent += (Date.now() - open.at) / 1000;
  open.at = null;
  send({ kind: "leave", path: open.path, seconds: Math.round(open.spent) });
}

function leave(): void {
  pause();
  open = null;
}

function view(path: string): void {
  leave();
  const body: Record<string, unknown> = {
    kind: "view",
    path,
    landing: first,
    narrow: window.innerWidth < 700,
  };
  if (first) {
    // Where they came from is only true of the first page of a visit.
    const q = new URLSearchParams(window.location.search);
    body.referrer = document.referrer || undefined;
    body.source = q.get("utm_source") || undefined;
    body.medium = q.get("utm_medium") || undefined;
    body.campaign = q.get("utm_campaign") || q.get("utm_content") || undefined;
  }
  first = false;
  open = { path, at: Date.now(), spent: 0 };
  send(body);
}

/** A named thing that happened on a page. */
export function count(name: string): void {
  send({ kind: "event", name, path: window.location.pathname });
}

/** Called once, in the app shell. Counts each page as the route changes. */
export function useVisits(): void {
  const { pathname } = useLocation();
  useEffect(() => {
    // My own reading of the numbers is not a visit.
    if (pathname === "/growth") leave();
    else view(pathname);
  }, [pathname]);
  useEffect(() => {
    const hidden = () => {
      if (document.visibilityState === "hidden") pause();
      else if (open && open.at === null) open.at = Date.now();
    };
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("pagehide", pause);
    return () => {
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("pagehide", pause);
    };
  }, []);
}
