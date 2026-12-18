"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { sortLeadPage, type SortState } from "@/components/LeadsTable";
import { useNotify } from "@/components/Notifications";
import { Button } from "@/components/ui/button";
import { Tip } from "@/components/ui/tip";
import { crm, errorMessage, type Lead, type Page } from "@/lib/crm";
import type { SavedPage } from "@/lib/hooks";

type Snapshot = {
  returnSearch: string;
  pageSize: number;
  page: SavedPage;
  sort?: SortState | null;
  navigation: { query: string; ids: string[]; nextCursor: string | null };
};

function readSnapshot(storageKey: string, returnTo: string): Snapshot | null {
  try {
    const snapshot = JSON.parse(sessionStorage.getItem(storageKey) || "null") as Snapshot | null;
    if (!snapshot || returnTo !== `/leads${snapshot.returnSearch ? `?${snapshot.returnSearch}` : ""}` ||
      ![10, 25, 50, 100].includes(snapshot.pageSize) || typeof snapshot.navigation?.query !== "string" ||
      !Array.isArray(snapshot.navigation.ids) || snapshot.navigation.ids.length > snapshot.pageSize ||
      !snapshot.navigation.ids.every(id => typeof id === "string") ||
      !(snapshot.navigation.nextCursor === null || typeof snapshot.navigation.nextCursor === "string") ||
      !snapshot.page || !Array.isArray(snapshot.page.history) ||
      !snapshot.page.history.every(cursor => cursor === null || typeof cursor === "string") ||
      !(snapshot.page.basePage === undefined || Number.isSafeInteger(snapshot.page.basePage) && snapshot.page.basePage >= 1) ||
      !(snapshot.page.cursor === null || typeof snapshot.page.cursor === "string")) return null;
    return snapshot;
  } catch { return null; }
}

export default function LeadNavigation({ leadId, storageKey, returnTo, dirty, disabled }: {
  leadId: string; storageKey: string; returnTo: string; dirty: boolean; disabled: boolean;
}) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [busy, setBusy] = useState(false);
  const [exhausted, setExhausted] = useState({ previous: false, next: false });
  const router = useRouter();
  const notify = useNotify();
  useEffect(() => { setSnapshot(readSnapshot(storageKey, returnTo)); }, [storageKey, returnTo]);
  if (!snapshot || !snapshot.navigation.ids.includes(leadId)) return null;
  const index = snapshot.navigation.ids.indexOf(leadId);
  const hasPrevious = !exhausted.previous && (index > 0 || snapshot.page.history.length > 0 || (snapshot.page.basePage ?? 1) > 1);
  const hasNext = !exhausted.next && (index < snapshot.navigation.ids.length - 1 || Boolean(snapshot.navigation.nextCursor));

  async function move(direction: "previous" | "next") {
    if (!snapshot || busy || disabled) return;
    if (dirty && !window.confirm("Discard unsaved changes and open another lead?")) return;
    setBusy(true);
    try {
      let cursor = snapshot.page.cursor;
      let history = [...snapshot.page.history];
      let basePage = snapshot.page.basePage ?? 1;
      let originalIds = snapshot.navigation.ids;
      let current = true;
      const visited = new Set<string>();
      while (true) {
        const cursorKey = `${basePage}:${cursor ?? ""}`;
        if (visited.has(cursorKey)) throw new Error("The lead list changed. Return to the list and try again.");
        visited.add(cursorKey);
        const query = new URLSearchParams(snapshot.navigation.query);
        query.set("limit", String(snapshot.pageSize));
        if (cursor) query.set("after", cursor);
        else query.delete("after");
        if (!cursor && basePage > 1) query.set("offset", String((basePage - 1) * snapshot.pageSize));
        else query.delete("offset");
        const page = await crm<Page<Lead>>(`/leads?${query}`);
        const ids = sortLeadPage(page.data, snapshot.sort ?? null).map(lead => lead.id);
        let target: string | undefined;
        if (current) {
          const currentIndex = ids.indexOf(leadId);
          if (currentIndex >= 0) target = ids[currentIndex + (direction === "next" ? 1 : -1)];
          else {
            const oldIndex = originalIds.indexOf(leadId);
            const candidates = direction === "next" ? originalIds.slice(oldIndex + 1) : originalIds.slice(0, oldIndex).reverse();
            target = candidates.find(id => ids.includes(id));
          }
        } else target = direction === "next" ? ids[0] : ids[ids.length - 1];
        if (target) {
          const next = { ...snapshot, page: { ...snapshot.page, cursor, history, basePage }, navigation: { ...snapshot.navigation, ids, nextCursor: page.next_cursor } };
          sessionStorage.setItem(storageKey, JSON.stringify(next));
          router.push(`/leads/${encodeURIComponent(target)}?returnTo=${encodeURIComponent(returnTo)}&nav=1`);
          return;
        }
        if (direction === "next" && page.next_cursor) {
          history.push(cursor); cursor = page.next_cursor;
        } else if (direction === "previous" && history.length) {
          cursor = history[history.length - 1]; history = history.slice(0, -1);
        } else if (direction === "previous" && basePage > 1) {
          basePage -= 1; cursor = null;
        } else {
          notify.info(direction === "next" ? "No more leads in this list." : "This is the first lead in this list.");
          setExhausted(currentState => ({ ...currentState, [direction]: true }));
          return;
        }
        originalIds = ids;
        current = false;
      }
    } catch (error) { notify.error(errorMessage(error), { title: "Lead navigation unavailable" }); }
    finally { setBusy(false); }
  }

  return <div className="lead-detail-navigation" role="group" aria-label="Lead navigation">
    <Tip label="Previous lead" disabled={!hasPrevious || busy || disabled}><Button type="button" variant="outline" size="sm" aria-label="Previous lead" disabled={!hasPrevious || busy || disabled} onClick={() => void move("previous")}><ChevronLeft size={16} aria-hidden="true" />Previous</Button></Tip>
    <Tip label="Next lead" disabled={!hasNext || busy || disabled}><Button type="button" variant="outline" size="sm" aria-label="Next lead" disabled={!hasNext || busy || disabled} onClick={() => void move("next")}>Next<ChevronRight size={16} aria-hidden="true" /></Button></Tip>
  </div>;
}