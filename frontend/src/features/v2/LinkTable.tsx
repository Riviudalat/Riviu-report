import { useMemo, useState } from 'react';
import { Tooltip as TooltipPrimitive } from 'radix-ui';
import { CopyIcon, DownloadIcon, SearchIcon, XIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input, Skeleton } from '@/components/ui/misc';
import { Picker, type PickerOption } from '@/components/ui/picker';
import { formatNumber, formatResultNumber } from '@/lib/format';
import { PLATFORM_KEYS, platformConfig, type PlatformKey } from '@/lib/platforms';
import {
  columnTotals, comparePosters, filterRows, lastUpdateText, linkKind, metricColumns, partnerKey, posterReport, scanStatusView, shortLink, shortUpdate,
  type LinkKind, type RdRow, type ScanStatusTone,
} from '@/lib/riviuData';
import { scanIsBusy, viewerScanText } from '@/lib/scan';
import { DESKTOP_QUERY, useMediaQuery } from '@/lib/useMedia';
import { cn } from '@/lib/utils';
import { MetricGrid } from './MetricGrid';
import { notify, openModal, platformScanBusy, useApp } from '@/state/app';
import { monthsOf, selectThang } from '@/state/riviuData';

// ---- Report context: the month picker, its freshness and export ------------------------

/** The calm read-only line while a scan runs (every visitor sees it). */
export function ScanStatePill() {
  const busy = useApp(state => scanIsBusy(state.scan.phase));
  const wait = useApp(state => state.scan.retryWait);
  // The other platform scans in its own lane: say so while the shown one is idle.
  const otherBusy = useApp(state => PLATFORM_KEYS.find(key => key !== state.activePlatform && platformScanBusy(state, key)));
  if (!busy && !otherBusy) return null;
  const text = busy ? viewerScanText(wait) : `Đang cập nhật số liệu ${platformConfig(otherBusy!).label}…`;
  return (
    <span role="status" data-testid="scan-state" className="inline-flex max-w-full items-center gap-2 rounded-full bg-accent px-2.5 py-0.5 text-xs font-medium text-accent-foreground">
      <span className="relative flex size-2 shrink-0">
        {!wait && <span className="absolute inline-flex size-full animate-ping rounded-full bg-primary opacity-60" />}
        <span className="relative inline-flex size-2 rounded-full bg-primary" />
      </span>
      <span className="min-w-0">{text}</span>
    </span>
  );
}

/** The month picker doubles as the page title. */
export function MonthSelect() {
  const platform = useApp(state => state.activePlatform);
  const months = useApp(state => monthsOf(state));
  const thang = useApp(state => state.rd.thang[state.activePlatform]);
  const loaded = useApp(state => state.rd.months[state.activePlatform] !== null);
  const options = useMemo<PickerOption[]>(() => months.map(month => ({ value: month.thang, label: month.label, hint: `${formatNumber(month.rows)} link` })), [months]);
  return (
    <Picker
      value={thang}
      onChange={value => void selectThang(value)}
      options={options}
      placeholder={loaded ? 'Chưa có tháng nào' : 'Đang tải…'}
      disabled={!months.length}
      searchable={false}
      aria-label={`Tháng báo cáo ${platformConfig(platform).label}`}
      data-testid="month-select"
      // Highlighted: the month decides every number on the page.
      triggerClassName="h-10 rounded-lg border border-primary/35 bg-primary/10 px-3 text-xl font-semibold tracking-tight text-primary shadow-xs hover:bg-primary/15 sm:text-[22px] [&_svg]:text-primary"
      contentClassName="w-64"
    />
  );
}

export function ReportContext() {
  const platform = useApp(state => state.activePlatform);
  const thang = useApp(state => state.rd.thang[state.activePlatform]);
  const months = useApp(state => monthsOf(state));
  const table = useApp(state => state.rd.table);
  const month = months.find(item => item.thang === thang);
  const rows = table.state === 'ready' ? table.rows : null;
  const updated = useMemo(() => (rows ? lastUpdateText(rows) : ''), [rows]);
  return (
    <section className="flex flex-wrap items-center gap-x-4 gap-y-1.5 py-3" aria-labelledby="report-title">
      <h1 id="report-title" className="sr-only">Báo cáo {platformConfig(platform).label} · {month?.label || thang || 'Chưa có dữ liệu'}</h1>
      <MonthSelect />
      {updated && <span className="text-sm text-muted-foreground" data-testid="last-update">{updated}</span>}
      <ScanStatePill />
      <Button className="ml-auto h-9" onClick={() => openModal('export')} disabled={!thang} data-testid="open-export">
        <DownloadIcon /> Xuất báo cáo
      </Button>
    </section>
  );
}

// ---- The link table --------------------------------------------------------------------

const STATUS_TONE: Record<ScanStatusTone, string> = {
  success: 'bg-success/12 text-success',
  warning: 'bg-warning/15 text-warning',
  error: 'bg-destructive/12 text-destructive',
  muted: 'bg-muted text-muted-foreground',
};

const KIND_TAGS: Record<Exclude<LinkKind, ''>, { label: string; className: string }> = {
  video: { label: 'Video', className: 'bg-sky-500/12 text-sky-700 dark:text-sky-300' },
  photo: { label: 'Ảnh', className: 'bg-violet-500/12 text-violet-700 dark:text-violet-300' },
  post: { label: 'Bài viết', className: 'bg-slate-500/12 text-slate-700 dark:text-slate-300' },
};

const tag = 'inline-flex shrink-0 items-center rounded px-1.5 py-px text-[11px] font-semibold leading-4';
export const th = 'sticky top-[var(--app-header-h,0px)] z-10 truncate border-b bg-card px-2.5 py-2.5 text-left text-xs font-medium text-muted-foreground';
export const td = 'border-b border-border/60 px-2.5 py-2 align-middle';

// Names shown in the cell; more than this collapse into "+N" (the tooltip lists every one).
const PARTNER_CHIPS = 3;

export function Partners({ names }: { names: string[] }) {
  if (!names.length) return null;
  const shown = names.slice(0, PARTNER_CHIPS);
  const chips = (
    // Full names, wrapping onto a second line rather than being cut off.
    <span className="flex min-w-0 flex-wrap gap-1" tabIndex={0} aria-label={`Đối tác: ${names.join(', ')}`} data-testid="partner-chips">
      {shown.map(name => <span key={name} className="max-w-full break-words rounded-md bg-muted px-1.5 py-0.5 text-xs leading-4 text-foreground/80">{name}</span>)}
      {names.length > shown.length && <span className="shrink-0 rounded-md bg-muted px-1.5 py-0.5 text-xs font-medium leading-4 text-muted-foreground">+{names.length - shown.length}</span>}
    </span>
  );
  return (
    <TooltipPrimitive.Root delayDuration={150}>
      <TooltipPrimitive.Trigger asChild>{chips}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content side="left" sideOffset={6} className="z-50 max-w-xs rounded-lg border bg-popover p-2.5 text-popover-foreground shadow-lg animate-in fade-in-0 zoom-in-95">
          <p className="mb-1.5 text-xs font-medium text-muted-foreground">{names.length} đối tác</p>
          <ul className="flex flex-wrap gap-1">
            {names.map(name => <li key={name} className="rounded-md bg-muted px-1.5 py-0.5 text-xs">{name}</li>)}
          </ul>
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}

function openLink(url: string) {
  window.open(url, '_blank', 'noopener,noreferrer');
}

function copyLink(url: string) {
  if (!navigator.clipboard) {
    notify('Trình duyệt không cho sao chép; bấm chuột phải → Sao chép địa chỉ liên kết.', 'warn');
    return;
  }
  navigator.clipboard.writeText(url).then(() => notify('Đã sao chép link', 'success'), () => notify('Không sao chép được link', 'error'));
}

/** One click selects, a double click opens, Ctrl/⌘ + click or Ctrl/⌘ + C copies; right-click keeps the browser's own link menu. */
export function LinkCell({ url, resolved, exclusive }: { url: string; resolved?: string; exclusive: boolean }) {
  // A short vt./vm. link shows the post it led to on its last scan; it still opens and copies as entered.
  const shown = !linkKind(url) && resolved && linkKind(resolved) ? resolved : url;
  const { head, tail } = shortLink(shown);
  const kind = linkKind(shown);
  // Its space is always kept and only its visibility changes on hover or keyboard focus, so the link
  // text never moves or gets cut shorter when the pointer comes in; always visible on touch screens.
  const icon = 'inline-flex shrink-0 rounded p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-muted hover:text-foreground focus-visible:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 pointer-coarse:opacity-100';
  return (
    // A container: the cell decides from its own width whether the link head fits.
    <span className="@container/link group flex min-w-0 items-center gap-1.5">
      {/* The kind tag leads, so every row's link text starts in the same place. */}
      <span className={cn(tag, kind ? KIND_TAGS[kind].className : 'bg-muted text-muted-foreground')} title={kind ? undefined : 'Link rút gọn, chưa quét được nên chưa biết là video hay ảnh'}>{kind ? KIND_TAGS[kind].label : 'Link gọn'}</span>
      <a
        href={url}
        target="_blank"
        rel="noopener noreferrer"
        title={`${url}${shown !== url ? `\n→ ${shown}` : ''}\nBấm đúp để mở · Ctrl + C để sao chép`}
        data-testid="post-link"
        className="flex min-w-0 select-none rounded-sm font-medium text-primary outline-none hover:underline focus:bg-primary/10 focus:ring-2 focus:ring-primary/40"
        onClick={event => {
          event.preventDefault();
          if (event.ctrlKey || event.metaKey) copyLink(url);
          else event.currentTarget.focus();
        }}
        onDoubleClick={() => openLink(url)}
        onKeyDown={event => {
          if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'c') {
            event.preventDefault();
            copyLink(url);
          } else if (event.key === 'Enter') {
            event.preventDefault();
            openLink(url);
          }
        }}
      >
        {/* Narrow cells show only the post id, rather than a stub like "t…". */}
        <span className={cn('min-w-0 truncate', tail && 'hidden @[24rem]/link:inline')}>{head}</span>
        {tail && <span className="shrink-0 tabular-nums">{tail}</span>}
      </a>
      <button type="button" className={icon} onClick={() => copyLink(url)} title="Sao chép link" aria-label="Sao chép link" data-testid="copy-link">
        <CopyIcon className="size-3.5" />
      </button>
      {exclusive && <span className={cn(tag, 'bg-primary/12 text-primary')} data-testid="exclusive-tag">Độc quyền</span>}
    </span>
  );
}

export function StatusPill({ row }: { row: RdRow }) {
  const status = scanStatusView(row);
  return (
    <span className={cn('inline-flex max-w-full shrink-0 truncate whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-semibold', STATUS_TONE[status.tone])} title={status.title}>
      {status.label}
    </span>
  );
}

function Row({ row, platform, showNguoiAir, showUpdated }: { row: RdRow; platform: PlatformKey; showNguoiAir: boolean; showUpdated: boolean }) {
  return (
    <tr className="hover:bg-muted/40" data-testid="link-row">
      <td className={cn(td, 'whitespace-nowrap pl-4 tabular-nums text-muted-foreground')}>{row.ngayAir}</td>
      {showNguoiAir && <td className={cn(td, 'truncate')} title={row.nguoiAir}>{row.nguoiAir}</td>}
      <td className={cn(td, 'truncate')} title={row.channel}>{row.channel}</td>
      <td className={td}><LinkCell url={row.link} resolved={row.resolvedLink} exclusive={row.partners.length === 1} /></td>
      {metricColumns(platform).map(column => (
        <td key={column.key} className={cn(td, 'text-right font-medium tabular-nums')} data-metric={column.key}>{formatResultNumber(row[column.key])}</td>
      ))}
      <td className={td}><Partners names={row.partners} /></td>
      <td className={td}><StatusPill row={row} /></td>
      {showUpdated && <td className={cn(td, 'whitespace-nowrap pr-4 text-xs tabular-nums text-muted-foreground')} title={row.updatedAt}>{shortUpdate(row.updatedAt)}</td>}
    </tr>
  );
}

export const ROW_RENDER_LIMIT = 3000;

// From 1280px wide the table also shows Người đăng and Cập nhật; narrower, those give their room
// to Đối tác (the page header already says when the numbers were last updated).
export const WIDE_QUERY = '(min-width: 1280px)';

// Phones get cards a page at a time ("Xem thêm"), so a month of links never builds thousands at once.
const CARD_STEP = 100;

function LinkCard({ row, platform }: { row: RdRow; platform: PlatformKey }) {
  return (
    <li className="px-4 py-3" data-testid="link-card">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="truncate font-semibold">{row.channel || '—'}</p>
          <p className="text-xs tabular-nums text-muted-foreground">{[row.ngayAir, row.nguoiAir].filter(Boolean).join(' · ')}</p>
        </div>
        <StatusPill row={row} />
      </div>
      <div className="mt-1.5"><LinkCell url={row.link} resolved={row.resolvedLink} exclusive={row.partners.length === 1} /></div>
      <MetricGrid values={row} platform={platform} className="mt-2.5 rounded-lg bg-muted/50 px-1 py-1.5" />
      {row.partners.length > 0 && <div className="mt-2"><Partners names={row.partners} /></div>}
    </li>
  );
}

export function LinkCards({ rows, platform, totals, filtered, emptyText }: {
  rows: RdRow[]; platform: PlatformKey; totals: Record<string, number | null>; filtered: boolean; emptyText: string;
}) {
  const [limit, setLimit] = useState(CARD_STEP);
  if (!rows.length) return <p className="px-4 py-14 text-center text-sm text-muted-foreground">{emptyText}</p>;
  const more = Math.min(CARD_STEP, rows.length - limit);
  return (
    <>
      <ul className="divide-y divide-border/60" data-testid="link-cards">
        {rows.slice(0, limit).map(row => <LinkCard key={row.id} row={row} platform={platform} />)}
      </ul>
      {more > 0 && (
        <div className="border-t px-4 py-3 text-center">
          <Button variant="outline" size="sm" onClick={() => setLimit(value => value + CARD_STEP)} data-testid="show-more">Xem thêm {formatNumber(more)} link</Button>
          <p className="mt-1.5 text-xs text-muted-foreground">Đang hiện {formatNumber(limit)} / {formatNumber(rows.length)} link</p>
        </div>
      )}
      <div className="sticky bottom-0 border-t bg-muted px-3 py-2" data-testid="totals-row">
        <p className="px-1 text-xs font-semibold">Tổng{filtered ? ' (đang lọc)' : ''} · {formatNumber(rows.length)} link</p>
        <MetricGrid values={totals} platform={platform} className="mt-1" testPrefix="total-" />
      </div>
    </>
  );
}

export function LinkTablePanel({ className }: { className?: string }) {
  const table = useApp(state => state.rd.table);
  const platform = useApp(state => state.activePlatform);
  const [search, setSearch] = useState('');
  const [partnerFilter, setPartnerFilter] = useState('');
  const allRows = useMemo(() => (table.state === 'ready' ? table.rows : []), [table]);
  const partnerOptions = useMemo<PickerOption[]>(() => {
    if (table.state !== 'ready') return [];
    // Counted per partner however each link spells it, like the filter (partnerKey).
    const counts = new Map<string, number>();
    for (const row of table.rows) for (const key of new Set(row.partners.map(partnerKey))) counts.set(key, (counts.get(key) || 0) + 1);
    const names = [...table.partners].sort((a, b) => a.localeCompare(b, 'vi'));
    return [
      { value: '', label: 'Tất cả đối tác', hint: formatNumber(table.rows.length) },
      ...names.map(name => ({ value: name, label: name, hint: formatNumber(counts.get(partnerKey(name)) || 0) })),
    ];
  }, [table]);
  const partner = partnerOptions.some(option => option.value && option.value === partnerFilter) ? partnerFilter : '';
  // Người đăng: every poster by default; links naming nobody are "Chưa rõ người đăng".
  const [posterFilter, setPosterFilter] = useState('');
  const posterCounts = useMemo(() => posterReport(allRows).counts, [allRows]);
  const posterOptions = useMemo<PickerOption[]>(() => [
    { value: '', label: 'Tất cả người đăng', hint: formatNumber(allRows.length) },
    ...[...posterCounts.keys()].sort(comparePosters).map(name => ({ value: name, label: name, hint: formatNumber(posterCounts.get(name) || 0) })),
  ], [posterCounts, allRows.length]);
  const poster = posterCounts.has(posterFilter) ? posterFilter : '';
  const rows = useMemo(() => filterRows(allRows, { search, partner, poster }), [allRows, search, partner, poster]);
  const totals = useMemo(() => columnTotals(rows, platform), [rows, platform]);
  // Người air shows once Riviu Data stores it (migration 0013), so an empty column never takes space.
  const desktop = useMediaQuery(DESKTOP_QUERY);
  const wide = useMediaQuery(WIDE_QUERY);
  const hasNguoiAir = useMemo(() => allRows.some(row => row.nguoiAir), [allRows]);
  const showNguoiAir = wide && hasNguoiAir;
  const showUpdated = wide;
  const total = allRows.length;
  const filtered = Boolean(search.trim() || partner || poster);
  const columns = metricColumns(platform);
  const leading = showNguoiAir ? 4 : 3;
  const trailing = showUpdated ? 3 : 2;
  const colSpan = leading + columns.length + trailing;
  return (
    <section className={cn('flex min-h-[24rem] min-w-0 flex-col overflow-clip rounded-xl border bg-card shadow-xs', className)} aria-labelledby="links-title">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2.5 px-4 py-3">
        <h2 id="links-title" className="mr-auto whitespace-nowrap text-[15px] font-semibold">
          Danh sách link{' '}
          <span className="font-normal text-muted-foreground" data-testid="row-count">
            {table.state === 'ready' ? (filtered ? `${formatNumber(rows.length)} / ${formatNumber(total)}` : formatNumber(total)) : ''}
          </span>
        </h2>
        <div className="grid w-full min-w-0 grid-cols-2 items-center gap-2 sm:flex sm:w-auto">
          {hasNguoiAir && (
            <Picker
              className="w-full sm:w-48"
              value={poster}
              onChange={setPosterFilter}
              options={posterOptions}
              placeholder="Tất cả người đăng"
              searchable
              searchPlaceholder="Tìm người đăng…"
              aria-label="Lọc theo người đăng"
              disabled={posterOptions.length <= 1}
              align="end"
              contentClassName="w-64"
            />
          )}
          <Picker
            className={cn('w-full sm:w-56', !hasNguoiAir && 'col-span-2')}
            value={partner}
            onChange={setPartnerFilter}
            options={partnerOptions}
            placeholder="Tất cả đối tác"
            searchable
            searchPlaceholder="Tìm đối tác…"
            aria-label="Lọc theo đối tác"
            disabled={partnerOptions.length <= 1}
            align="end"
            contentClassName="w-72"
          />
          <div className="relative col-span-2 row-start-1 min-w-0 sm:w-64">
            <SearchIcon className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input type="search" className="pl-8 pr-8" placeholder="Tìm kênh, link, đối tác…" value={search} onChange={event => setSearch(event.target.value)} aria-label="Tìm trong danh sách link" />
            {search && (
              <button type="button" className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground" onClick={() => setSearch('')} aria-label="Xóa tìm kiếm">
                <XIcon className="size-3.5" />
              </button>
            )}
          </div>
        </div>
      </div>
      <div className="min-h-0 flex-1 border-t" data-testid="link-table-scroll">
        {table.state === 'loading' && <div className="space-y-2 p-4">{Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-8 w-full" />)}</div>}
        {table.state === 'error' && <p className="px-4 py-16 text-center text-sm text-destructive" role="alert">{table.text}</p>}
        {table.state === 'empty' && <p className="px-4 py-16 text-center text-sm text-muted-foreground">Chưa có tháng nào có link {platformConfig(platform).label}.</p>}
        {table.state === 'ready' && !desktop && (
          <LinkCards
            // A new filter starts again from the first page of cards.
            key={`${platform}:${search}:${partner}:${poster}`}
            rows={rows}
            platform={platform}
            totals={totals}
            filtered={filtered}
            emptyText={total ? 'Không có link nào khớp với bộ lọc.' : `Tháng này chưa có link ${platformConfig(platform).label}.`}
          />
        )}
        {table.state === 'ready' && desktop && (
          // Fixed layout: every column fits the page width; the page itself scrolls (no inner scroll box).
          <table className="w-full table-fixed border-separate border-spacing-0 text-[13px]" data-testid="link-table">
            <colgroup>
              <col className="w-[92px]" />
              {showNguoiAir && <col className="w-[88px]" />}
              <col className="w-[10%]" />
              <col className="w-[21%]" />
              {columns.map(column => <col key={column.key} className={column.key === 'views' ? 'w-[76px]' : 'w-[66px]'} />)}
              {/* Đối tác takes what is left, never less than about a fifth of the table. */}
              <col className="w-[20%]" />
              <col className="w-[84px]" />
              {showUpdated && <col className="w-[88px]" />}
            </colgroup>
            <thead>
              <tr>
                <th className={cn(th, 'pl-4')}>Ngày đăng</th>
                {showNguoiAir && <th className={th}>Người đăng</th>}
                <th className={th}>Tên kênh</th>
                <th className={th}>Link</th>
                {columns.map(column => <th key={column.key} className={cn(th, 'text-right')}>{column.label}</th>)}
                <th className={th}>Đối tác</th>
                <th className={th}>Trạng thái</th>
                {showUpdated && <th className={cn(th, 'pr-4')}>Cập nhật</th>}
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr><td colSpan={colSpan} className="px-4 py-14 text-center text-sm text-muted-foreground">
                  {total ? 'Không có link nào khớp với bộ lọc.' : `Tháng này chưa có link ${platformConfig(platform).label}.`}
                </td></tr>
              )}
              {rows.slice(0, ROW_RENDER_LIMIT).map(row => <Row key={row.id} row={row} platform={platform} showNguoiAir={showNguoiAir} showUpdated={showUpdated} />)}
            </tbody>
            {rows.length > 0 && (
              <tfoot>
                <tr className="font-semibold" data-testid="totals-row">
                  <td colSpan={leading} className="sticky bottom-0 border-t bg-muted px-2.5 py-2.5 pl-4">Tổng{filtered ? ' (đang lọc)' : ''}</td>
                  {columns.map(column => (
                    <td key={column.key} className="sticky bottom-0 border-t bg-muted px-2.5 py-2.5 text-right tabular-nums" data-testid={`total-${column.key}`}>{formatResultNumber(totals[column.key])}</td>
                  ))}
                  <td colSpan={trailing} className="sticky bottom-0 border-t bg-muted px-2.5 py-2.5" />
                </tr>
              </tfoot>
            )}
          </table>
        )}
      </div>
      {desktop && rows.length > ROW_RENDER_LIMIT && (
        <p className="border-t px-4 py-2 text-xs text-muted-foreground">Đang hiện {formatNumber(ROW_RENDER_LIMIT)} link đầu; dùng tìm kiếm hoặc lọc đối tác để thu hẹp. Tổng vẫn tính trên mọi link khớp.</p>
      )}
    </section>
  );
}
