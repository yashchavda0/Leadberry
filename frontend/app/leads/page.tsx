"use client";

import Link from "next/link";
import { Suspense, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import LeadsTable, { isPiiLeadColumn, type SortState } from "@/components/LeadsTable";
import LeadFilters from "@/components/LeadFilters";
import LeadContextBar from "@/components/LeadContextBar";
import BulkAssignLeads from "@/components/BulkAssignLeads";
import AssignSelectedLeads from "@/components/AssignSelectedLeads";
import { Tip } from "@/components/ui/tip";
import LeadColumnPicker, { DEFAULT_LEAD_COLUMNS } from "@/components/LeadColumnPicker";
import ConfirmDialog from "@/components/ConfirmDialog";
import Icon from "@/components/Icon";
import { Button } from "@/components/ui/button";
import { useNotify } from "@/components/Notifications";
import ExportLeadsButton from "@/components/ExportLeadsButton";
import { Guard, useSession } from "@/components/Session";
import { ErrorNotice, Loading, Pagination } from "@/components/Ui";
import { crm, errorMessage, type Lead, type LeadCustomField, type Status } from "@/lib/crm";
import { PAGE_SIZE, type SavedPage, usePaged, useResource } from "@/lib/hooks";

type LeadPageSnapshot = { origin: string; returnSearch: string; filters: string; integrationId: string | null; pageSize: number; page: SavedPage; sort?: SortState | null; navigation?: { query: string; ids: string[]; nextCursor: string | null } };
const LEAD_FILTER_KEYS = ["q", "status_id", "assignee", "assigned_to", "source", "integration_id", "source_record_id", "tag", "start", "end", "status_start", "status_end", "archived"];

function readLeadPageSnapshot(key: string, search: string): LeadPageSnapshot | null {
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return null;
    const snapshot = JSON.parse(raw) as LeadPageSnapshot;
    if ((snapshot.origin !== search && snapshot.returnSearch !== search) || ![10, 25, 50, 100].includes(snapshot.pageSize) || typeof snapshot.filters !== "string" || !(snapshot.integrationId === null || typeof snapshot.integrationId === "string") || typeof snapshot.page?.key !== "string" || !Array.isArray(snapshot.page.history) || !snapshot.page.history.every(item => item === null || typeof item === "string") || !(snapshot.page.basePage === undefined || Number.isSafeInteger(snapshot.page.basePage) && snapshot.page.basePage >= 1) || !(snapshot.page.cursor === null || typeof snapshot.page.cursor === "string") || !(snapshot.page.total === null || typeof snapshot.page.total === "number" && Number.isFinite(snapshot.page.total) && snapshot.page.total >= 0)) return null;
    return snapshot;
  } catch { return null; }
}

export default function LeadsPage() { return <Guard permission="leads.view"><Suspense fallback={<Loading />}><Leads /></Suspense></Guard>; }
function Leads() {
  const { can, identity } = useSession();
  const notify = useNotify();
  const searchParams = useSearchParams();
  const storageKey = `crm-lead-page:${identity?.organization_id}:${identity?.user_id}:${identity?.membership_id}`;
  const [restored] = useState(() => typeof window === "undefined" ? null : readLeadPageSnapshot(storageKey, searchParams.toString()));
  const integrationId = restored ? restored.integrationId : searchParams.get("integration_id");
  const backfillId = searchParams.get("backfill_id");
  const [filters, setFilters] = useState(() => {
    if (restored) return restored.filters;
    const initial = new URLSearchParams();
    for (const key of LEAD_FILTER_KEYS) { const value = searchParams.get(key); if (value && !(key === "integration_id" && searchParams.has("connection"))) initial.set(key, value); }
    return initial.toString();
  });
  const [pageSize, setPageSize] = useState(restored?.pageSize ?? PAGE_SIZE);
  const [sort, setSort] = useState<SortState | null>(restored?.sort ?? null);
  const [columns, setColumns] = useState<string[]>(DEFAULT_LEAD_COLUMNS);
  const [preferenceBusy, setPreferenceBusy] = useState(false);
  const [pendingAction, setPendingAction] = useState<{ lead: Lead; restore: boolean } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [bulkAssign, setBulkAssign] = useState(false);
  const [assignSelected, setAssignSelected] = useState(false);
  const [selected, setSelected] = useState<Record<string, number>>({});
  const options = useResource<{ statuses: Status[]; custom_fields: LeadCustomField[]; sources: string[]; accounts: { id: string; name: string }[] }>("/leads/options");
  const preferences = useResource<{ columns: string[] }>("/lead-table-preferences");
  const query = new URLSearchParams(filters);
  if (integrationId) query.set("integration_id", integrationId);
  if (backfillId) query.set("backfill_id", backfillId);
  const list = usePaged<Lead>(`/leads?${query}`, pageSize, restored?.page, true);
  const lastPage = useRef<{ data: NonNullable<typeof list.data>; page: number; pageSize: number } | null>(null);
  if (!list.loading && list.data && list.data !== lastPage.current?.data) lastPage.current = { data: list.data, page: list.page, pageSize: list.pageSize };
  const displayedPage = list.loading || list.data ? lastPage.current : null;
  const returnQuery = new URLSearchParams(filters);
  if (integrationId) returnQuery.set("integration_id", integrationId);
  if (backfillId) returnQuery.set("backfill_id", backfillId);
  for (const key of ["connection", "import"]) { const value = searchParams.get(key); if (value) returnQuery.set(key, value); }
  const returnSearch = returnQuery.toString();
  const returnTo = `/leads${returnSearch ? `?${returnSearch}` : ""}`;
  function rememberPage(ordered: Lead[], currentSort: SortState | null) {
    try { sessionStorage.setItem(storageKey, JSON.stringify({ origin: searchParams.toString(), returnSearch, filters, integrationId, pageSize, page: list.savedPage, sort: currentSort, navigation: { query: query.toString(), ids: ordered.map(lead => lead.id), nextCursor: list.data?.next_cursor ?? null } } satisfies LeadPageSnapshot)); }
    catch {}
  }
  useEffect(() => { if (preferences.data) setColumns(preferences.data.columns); }, [preferences.data]);
  function selectLeads(leads: Lead[], checked: boolean) {
    const next = { ...selected };
    for (const lead of leads) {
      if (checked) next[lead.id] = lead.row_version;
      else delete next[lead.id];
    }
    if (Object.keys(next).length > 1000) { notify.warning("Select up to 1,000 leads at a time."); return; }
    setSelected(next);
  }
  async function saveColumns(next: string[]) {
    setPreferenceBusy(true);
    try { const result = await crm<{ columns: string[] }>("/lead-table-preferences", { method: "PUT", body: JSON.stringify({ columns: next }) }); setColumns(result.columns); }
    catch (error) { notify.error(errorMessage(error), { title: "Columns could not be saved" }); }
    finally { setPreferenceBusy(false); }
  }
  async function changeArchive(lead: Lead, restore: boolean) {
    const action = restore ? "restore" : "archive";
    setBusyId(lead.id);
    try { await crm(`/leads/${lead.id}/${action}`, { method: "POST", body: JSON.stringify({ row_version: lead.row_version }) }); list.reload(); setPendingAction(null); notify.success(`${lead.name} ${restore ? "restored" : "archived"}.`); }
    catch (error) { notify.error(errorMessage(error)); }
    finally { setBusyId(null); }
  }
  return <><div className="page-header leads-header"><div><h1>Leads <span className="lead-count">{list.total !== null ? list.total.toLocaleString() : ""}</span>{query.get("archived") === "true" && <span className="badge">Archived</span>}</h1></div><div className="actions"><ExportLeadsButton query={query.toString()} label="Excel" className="btn lead-header-button" fileName={backfillId ? "imported-leads.xlsx" : "leads.xlsx"} />{can("leads.assign") && identity?.data_scope === "all" && <Button size="sm" variant="outline" onClick={() => setBulkAssign(true)}>Assign unassigned</Button>}{can("leads.create") && <Button size="sm" asChild><Link href="/leads/new"><Icon name="plus" />New lead</Link></Button>}</div></div>
    {integrationId && <LeadContextBar kind="Showing leads from connection" value={searchParams.get("connection") || "Selected connection"} clearHref="/leads" clearLabel="Show all leads" />}
    {backfillId && <LeadContextBar kind="Showing leads imported by" value={searchParams.get("import") || "Selected history import"} clearHref="/leads" clearLabel="Show all leads" icon="download" />}
    <section className="leads-workspace" aria-label="Lead directory">
      {Object.keys(selected).length > 0 && <div className="actions"><span>{Object.keys(selected).length.toLocaleString()} selected</span><Button size="sm" onClick={() => setAssignSelected(true)}>Assign selected</Button><Button size="sm" variant="ghost" onClick={() => setSelected({})}>Clear selection</Button></div>}
      <LeadFilters value={filters} onChange={setFilters} options={options.data} canAssign={can("leads.assign")} canArchive={can("leads.archive") || can("leads.restore")} loading={list.loading} tools={<><Tip label="Refresh leads" disabled={list.loading}><Button variant="ghost" size="icon" aria-label="Refresh leads" disabled={list.loading} onClick={list.reload}><Icon name="refresh" /></Button></Tip><LeadColumnPicker columns={columns} customFields={options.data?.custom_fields} busy={preferenceBusy || preferences.loading || options.loading} pii={can("leads.pii.view")} onChange={next => void saveColumns(next)} /></>} />
      <ErrorNotice error={list.error || options.error || preferences.error} what={list.error ? "leads" : options.error ? "lead filters" : "column preferences"} onRetry={() => { if (list.error) list.reload(); if (options.error) options.reload(); if (preferences.error) preferences.reload(); }} /><div className="leads-table-loading" aria-busy={list.loading}>{displayedPage ? <div inert={list.loading} className={`leads-table-content${list.loading ? " leads-table-pending" : ""}`}><LeadsTable leads={displayedPage.data.data} customFields={options.data?.custom_fields} columns={columns.filter(key => can("leads.pii.view") || !isPiiLeadColumn(key))} offset={(displayedPage.page - 1) * displayedPage.pageSize} onArchive={lead => setPendingAction({ lead, restore: false })} onRestore={lead => setPendingAction({ lead, restore: true })} busyId={busyId} canArchive={can("leads.archive")} canRestore={can("leads.restore")} returnTo={returnTo} onOpenLead={rememberPage} sort={sort} onSortChange={setSort} selected={selected} onSelect={can("leads.assign") && identity?.data_scope === "all" ? selectLeads : undefined} /></div> : null}{list.loading && <div className="leads-loading-indicator"><Loading /></div>}</div>
      <Pagination list={{ ...list, data: list.data ?? (list.loading ? lastPage.current?.data ?? null : null) }} pageSizes={[10, 25, 50, 100]} onPageSizeChange={setPageSize} onPageChange={list.goToPage} />
    </section>
    {pendingAction && <ConfirmDialog title={`${pendingAction.restore ? "Restore" : "Archive"} lead`} message={`${pendingAction.lead.name} will ${pendingAction.restore ? "return to the active leads list" : "move to the archived leads list"}.`} confirmLabel={pendingAction.restore ? "Restore lead" : "Archive lead"} tone={pendingAction.restore ? "primary" : "danger"} busy={Boolean(busyId)} onCancel={() => setPendingAction(null)} onConfirm={() => void changeArchive(pendingAction.lead, pendingAction.restore)} />}
    {bulkAssign && <BulkAssignLeads onClose={() => setBulkAssign(false)} onAssigned={() => { setBulkAssign(false); list.reload(); }} />}
    {assignSelected && <AssignSelectedLeads selected={selected} onClose={() => setAssignSelected(false)} onAssigned={() => { setAssignSelected(false); setSelected({}); list.reload(); }} />}
  </>;
}
