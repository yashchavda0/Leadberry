"use client";

import Link from "next/link";
import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import LeadsTable, { isPiiLeadColumn } from "@/components/LeadsTable";
import LeadFilters from "@/components/LeadFilters";
import LeadContextBar from "@/components/LeadContextBar";
import { Tip } from "@/components/ui/tip";
import LeadColumnPicker, { DEFAULT_LEAD_COLUMNS } from "@/components/LeadColumnPicker";
import ConfirmDialog from "@/components/ConfirmDialog";
import Icon from "@/components/Icon";
import { Button } from "@/components/ui/button";
import { useNotify } from "@/components/Notifications";
import ExportLeadsButton from "@/components/ExportLeadsButton";
import { Guard, useSession } from "@/components/Session";
import { ErrorNotice, LoadFailed, Loading, Pagination } from "@/components/Ui";
import { crm, errorMessage, type Lead, type LeadCustomField, type Status } from "@/lib/crm";
import { usePaged, useResource, type SavedPage } from "@/lib/hooks";

const PAGE_SIZES = [25, 50, 100, 200, 500];
type SavedLeads = { context: string; filters: string; pageSize: number; page: SavedPage };

export default function LeadsPage() { return <Guard permission="leads.view"><Suspense fallback={<Loading />}><Leads /></Suspense></Guard>; }
function Leads() {
  const { identity } = useSession();
  const searchParams = useSearchParams();
  const context = searchParams.toString();
  const storageKey = `crm-leads-page:${identity?.organization_id}:${identity?.membership_id}`;
  const loadKey = `${storageKey}:${context}`;
  const [loaded, setLoaded] = useState<{ key: string; saved: SavedLeads | null } | null>(null);
  useEffect(() => {
    try {
      const value = JSON.parse(sessionStorage.getItem(storageKey) || "null") as SavedLeads | null;
      const saved = value && value.context === context && PAGE_SIZES.includes(value.pageSize) && typeof value.filters === "string" && value.page && Array.isArray(value.page.history) ? value : null;
      setLoaded({ key: loadKey, saved });
    } catch { setLoaded({ key: loadKey, saved: null }); }
  }, [context, storageKey, loadKey]);
  if (loaded?.key !== loadKey) return <Loading />;
  return <LeadDirectory key={loadKey} saved={loaded.saved} storageKey={storageKey} context={context} />;
}
function LeadDirectory({ saved, storageKey, context }: { saved: SavedLeads | null; storageKey: string; context: string }) {
  const { can } = useSession();
  const notify = useNotify();
  const searchParams = useSearchParams();
  const integrationId = searchParams.get("integration_id");
  const backfillId = searchParams.get("backfill_id");
  const [filters, setFilters] = useState(() => {
    if (saved) return saved.filters;
    const initial = new URLSearchParams();
    for (const key of ["assignee", "status_id", "start", "end", "source"]) { const value = searchParams.get(key); if (value) initial.set(key, value); }
    return initial.toString();
  });
  const [pageSize, setPageSize] = useState(saved?.pageSize ?? 25);
  const [columns, setColumns] = useState<string[]>(DEFAULT_LEAD_COLUMNS);
  const [preferenceBusy, setPreferenceBusy] = useState(false);
  const [pendingAction, setPendingAction] = useState<{ lead: Lead; restore: boolean } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const options = useResource<{ statuses: Status[]; custom_fields: LeadCustomField[]; sources: string[]; accounts: { id: string; name: string }[] }>("/leads/options");
  const preferences = useResource<{ columns: string[] }>("/lead-table-preferences");
  const query = new URLSearchParams(filters);
  if (integrationId) query.set("integration_id", integrationId);
  if (backfillId) query.set("backfill_id", backfillId);
  const list = usePaged<Lead>(`/leads?${query}`, pageSize, saved?.page);
  useEffect(() => {
    try { sessionStorage.setItem(storageKey, JSON.stringify({ context, filters, pageSize, page: list.savedPage })); } catch { /* Storage may be unavailable. */ }
  }, [storageKey, context, filters, pageSize, list.savedPage.key, list.savedPage.cursor, list.savedPage.history, list.savedPage.total]);
  useEffect(() => { if (preferences.data) setColumns(preferences.data.columns); }, [preferences.data]);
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
  return <><div className="page-header leads-header"><div><h1>Leads <span className="lead-count">{list.total !== null ? list.total.toLocaleString() : ""}</span>{query.get("archived") === "true" && <span className="badge">Archived</span>}</h1></div><div className="actions"><ExportLeadsButton query={query.toString()} label="Excel" className="btn lead-header-button" fileName={backfillId ? "imported-leads.xlsx" : "leads.xlsx"} />{can("leads.create") && <Button size="sm" asChild><Link href="/leads/new"><Icon name="plus" />New lead</Link></Button>}</div></div>
    {integrationId && <LeadContextBar kind="Showing leads from connection" value={searchParams.get("connection") || "Selected connection"} clearHref="/leads" clearLabel="Show all leads" />}
    {backfillId && <LeadContextBar kind="Showing leads imported by" value={searchParams.get("import") || "Selected history import"} clearHref="/leads" clearLabel="Show all leads" icon="download" />}
    <section className="leads-workspace" aria-label="Lead directory">
      <LeadFilters value={filters} onChange={setFilters} options={options.data} canAssign={can("leads.assign")} canArchive={can("leads.archive") || can("leads.restore")} loading={list.loading} tools={<><Tip label="Refresh leads" disabled={list.loading}><Button variant="ghost" size="icon" aria-label="Refresh leads" disabled={list.loading} onClick={list.reload}><Icon name="refresh" /></Button></Tip><LeadColumnPicker columns={columns} customFields={options.data?.custom_fields} busy={preferenceBusy || preferences.loading || options.loading} pii={can("leads.pii.view")} onChange={next => void saveColumns(next)} /></>} />
      <LoadFailed what="leads" error={list.error || options.error || preferences.error} onRetry={() => { list.reload(); }} />{list.loading ? <Loading /> : list.data && <LeadsTable leads={list.data.data} customFields={options.data?.custom_fields} columns={columns.filter(key => can("leads.pii.view") || !isPiiLeadColumn(key))} offset={(list.page - 1) * list.pageSize} returnTo={`/leads${context ? `?${context}` : ""}`} onArchive={lead => setPendingAction({ lead, restore: false })} onRestore={lead => setPendingAction({ lead, restore: true })} busyId={busyId} canArchive={can("leads.archive")} canRestore={can("leads.restore")} />}
      <Pagination list={list} pageSizes={PAGE_SIZES} onPageSizeChange={setPageSize} />
    </section>
    {pendingAction && <ConfirmDialog title={`${pendingAction.restore ? "Restore" : "Archive"} lead`} message={`${pendingAction.lead.name} will ${pendingAction.restore ? "return to the active leads list" : "move to the archived leads list"}.`} confirmLabel={pendingAction.restore ? "Restore lead" : "Archive lead"} tone={pendingAction.restore ? "primary" : "danger"} busy={Boolean(busyId)} onCancel={() => setPendingAction(null)} onConfirm={() => void changeArchive(pendingAction.lead, pendingAction.restore)} />}
  </>;
}
