import {
  ArrowDownToLine, ArrowLeftRight, Building, Building2, CalendarClock, CalendarDays,
  ChartColumnIncreasing, ChartNoAxesCombined, ContactRound,
  Check, ChevronDown, ChevronLeft, ChevronRight, CircleX, Clock3,
  Copy, ExternalLink, Filter, History, LayoutDashboard, LayoutGrid, ListChecks, ListFilter, ListTodo, LogOut,
  Info, PanelLeft, Pause, Pencil, Play, Plug, Plus, RefreshCw, Search, Settings,
  ShoppingBag, SlidersHorizontal, Store, Target, Trash2, TriangleAlert, UserRound, UsersRound, Webhook, X,
} from "lucide-react";

const icons = {
  refresh: RefreshCw, sync: RefreshCw, pause: Pause, play: Play, check: Check,
  copy: Copy, plug: Plug, history: History, settings: Settings, trash: Trash2,
  leads: UsersRound, users: UsersRound, close: X, plus: Plus, chevron: ChevronDown, swap: ArrowLeftRight,
  chart: ChartNoAxesCombined, dashboard: LayoutDashboard, target: Target, store: Store,
  building: Building2, user: UserRound, panel: PanelLeft, logout: LogOut,
  calendar: CalendarDays, filter: Filter, edit: Pencil, chevronLeft: ChevronLeft,
  chevronRight: ChevronRight, search: Search, external: ExternalLink, info: Info,
  error: CircleX, alert: TriangleAlert, download: ArrowDownToLine, clock: Clock3,
  listChecks: ListChecks, fields: SlidersHorizontal,
  overview: LayoutGrid, contacts: ContactRound, followUps: CalendarClock,
  marketplace: ShoppingBag, intake: Webhook, reports: ChartColumnIncreasing,
  organization: Building, statuses: ListTodo, customFields: ListFilter,
} as const;

export type IconName = keyof typeof icons;

export default function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  const Symbol = icons[name];
  return <Symbol size={size} strokeWidth={1.8} aria-hidden="true" focusable="false" />;
}
