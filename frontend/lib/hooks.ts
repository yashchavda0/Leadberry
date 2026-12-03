"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { crm, errorMessage, type Page } from "./crm";

export function useEmailCodeRequest() {
  const [remaining, setRemaining] = useState(0);
  const [deadline, setDeadline] = useState(0);
  const pending = useRef<{ scope: string; key: string } | null>(null);

  useEffect(() => {
    if (!deadline) return;
    const timer = window.setInterval(() => {
      const seconds = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
      setRemaining(seconds);
      if (!seconds) window.clearInterval(timer);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [deadline]);

  async function send(path: string, scope: string, body?: object) {
    if (!pending.current || pending.current.scope !== scope) {
      pending.current = { scope, key: crypto.randomUUID() };
    }
    await crm(path, {
      method: "POST",
      headers: { "Idempotency-Key": pending.current.key },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    pending.current = null;
    setRemaining(30);
    setDeadline(Date.now() + 30000);
  }

  return { send, remaining };
}

export function useResource<T>(path: string | null, keepData = false) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision((value) => value + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    if (!keepData) setData(null);
    setError("");
    setLoading(Boolean(path));
    if (path) {
      crm<T>(path, { signal: controller.signal })
        .then((result) => {
          if (!controller.signal.aborted) setData(result);
        })
        .catch((error) => {
          if (!controller.signal.aborted) setError(errorMessage(error));
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }
    return () => controller.abort();
  }, [path, revision, keepData]);
  // Reload automatically once the service is back, so a failed list fills in without a manual retry.
  useEffect(() => {
    if (!error) return;
    window.addEventListener("crm-service-up", reload);
    return () => window.removeEventListener("crm-service-up", reload);
  }, [error, reload]);
  return { data, error, loading, reload };
}

export const PAGE_SIZE = 25;

export type SavedPage = { key: string; cursor: string | null; history: (string | null)[]; total: number | null };

export function usePaged<T>(path: string | null, pageSize = PAGE_SIZE, initialPage?: SavedPage | null) {
  const key = `${path ?? ""}\u0000${pageSize}`;
  const saved = initialPage?.key === key ? initialPage : null;
  const [cursor, setCursor] = useState<string | null>(saved?.cursor ?? null);
  const [history, setHistory] = useState<(string | null)[]>(saved?.history ?? []);
  const [total, setTotal] = useState<number | null>(saved?.total ?? null);
  const [cursorKey, setCursorKey] = useState(key);
  const currentCursor = cursorKey === key ? cursor : null;
  const currentHistory = cursorKey === key ? history : [];
  const resource = useResource<Page<T>>(
    path
      ? `${path}${path.includes("?") ? "&" : "?"}limit=${pageSize}${currentCursor ? `&after=${encodeURIComponent(currentCursor)}` : ""}`
      : null,
  );
  useEffect(() => {
    if (cursorKey === key) return;
    setCursor(null);
    setHistory([]);
    setTotal(null);
    setCursorKey(key);
  }, [key, cursorKey]);
  // The API only counts on the first page, so remember it while paging.
  useEffect(() => {
    if (
      currentCursor === null &&
      resource.data &&
      typeof resource.data.total === "number"
    )
      setTotal(resource.data.total);
  }, [currentCursor, resource.data]);
  function next() {
    if (resource.data?.next_cursor) {
      setHistory((values) => [...values, currentCursor]);
      setCursor(resource.data.next_cursor);
    }
  }
  function previous() {
    if (currentHistory.length) {
      setCursor(currentHistory[currentHistory.length - 1]);
      setHistory((values) => values.slice(0, -1));
    }
  }
  return {
    ...resource,
    next,
    previous,
    hasPrevious: currentHistory.length > 0,
    page: currentHistory.length + 1,
    total: cursorKey === key ? total : null,
    pageSize,
    savedPage: { key, cursor: currentCursor, history: currentHistory, total: cursorKey === key ? total : null },
  };
}
