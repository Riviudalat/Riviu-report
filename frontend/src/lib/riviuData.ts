// Riviu Data (RIVIU_STORAGE=postgres): posts and metrics by month, read from /riviu-data/*
// (riviu/api/riviu_data.py). Invariant: a metric null is unknown and renders blank; 0 is a
// confirmed zero. Totals add the known values and stay blank only when nothing is known.
import { getJson } from './api';
import { metricNumber, normalizeVietnameseKey, sumKnown } from './format';
import type { PlatformKey } from './platforms';
import { isNoStatsStatus } from './scan';

export interface MonthEntry {
  /** "YYYY-MM" */
  thang: string;
  /** "Tháng 10/2026" */
  label: string;
  rows: number;
}

export interface MonthsResponse {
  months: MonthEntry[];
  defaultThang: string;
}

export interface RdRow {
  id: number | string;
  /** dd/mm/yyyy or '' */
  ngayAir: string;
  /** NGƯỜI AIR (staff who posted); '' until Riviu Data fills it. */
  nguoiAir?: string;
  channel: string;
  link: string;
  /** TikTok: the full post link a short vt./vm. link led to when it was last scanned, or ''. */
  resolvedLink?: string;
  partners: string[];
  views: number | null;
  likes: number | null;
  comments: number | null;
  /** TikTok only. */
  saves?: number | null;
  /** Threads only (REPOST in place of LƯỢT LƯU). */
  reposts?: number | null;
  shares: number | null;
  /** "dd/mm/yyyy-HH:MM" or '' */
  updatedAt: string;
  status: string;
}

export type RdTable =
  | { state: 'loading' }
  | { state: 'empty' }
  | { state: 'ready'; platform: PlatformKey; thang: string; partners: string[]; rows: RdRow[] }
  | { state: 'error'; text: string };

export type MetricKey = 'views' | 'likes' | 'comments' | 'saves' | 'reposts' | 'shares';

export interface MetricColumn {
  key: MetricKey;
  label: string;
}

/** The metric columns in table order; Threads shows REPOST where TikTok shows LƯỢT LƯU. */
export function metricColumns(platform: PlatformKey): MetricColumn[] {
  return [
    { key: 'views', label: 'Lượt xem' },
    { key: 'likes', label: 'Tim' },
    { key: 'comments', label: 'Bình luận' },
    platform === 'threads' ? { key: 'reposts', label: 'Repost' } : { key: 'saves', label: 'Lượt lưu' },
    { key: 'shares', label: 'Chia sẻ' },
  ];
}

const nullableNumber = (value: unknown): number | null => metricNumber(value);

function normalizeRow(raw: unknown): RdRow | null {
  if (!raw || typeof raw !== 'object') return null;
  const record = raw as Record<string, unknown>;
  const link = String(record.link || '').trim();
  if (!link) return null;
  return {
    id: (record.id as number | string) ?? link,
    ngayAir: String(record.ngayAir || ''),
    nguoiAir: String(record.nguoiAir || ''),
    channel: String(record.channel || ''),
    link,
    resolvedLink: String(record.resolvedLink || '').trim(),
    partners: Array.isArray(record.partners) ? record.partners.map(String).filter(Boolean) : [],
    views: nullableNumber(record.views),
    likes: nullableNumber(record.likes),
    comments: nullableNumber(record.comments),
    ...('saves' in record ? { saves: nullableNumber(record.saves) } : {}),
    ...('reposts' in record ? { reposts: nullableNumber(record.reposts) } : {}),
    shares: nullableNumber(record.shares),
    updatedAt: String(record.updatedAt || ''),
    status: String(record.status || ''),
  };
}

export async function fetchMonths(platform: PlatformKey): Promise<MonthsResponse> {
  const { response, data } = await getJson<{ months?: unknown; defaultThang?: string; error?: string }>(
    `/riviu-data/months?platform=${encodeURIComponent(platform)}`, { cache: 'no-store', quietForbidden: true },
  );
  if (!response.ok) throw new Error(data.error || 'Không tải được danh sách tháng.');
  const months = (Array.isArray(data.months) ? data.months : [])
    .map(item => item as Record<string, unknown>)
    .filter(item => typeof item.thang === 'string' && /^\d{4}-\d{2}$/.test(item.thang))
    .map(item => ({ thang: String(item.thang), label: String(item.label || monthLabel(String(item.thang))), rows: Number(item.rows) || 0 }));
  return { months, defaultThang: String(data.defaultThang || months[0]?.thang || '') };
}

export async function fetchRows(platform: PlatformKey, thang: string): Promise<{ partners: string[]; rows: RdRow[] }> {
  const params = new URLSearchParams({ platform, thang });
  const { response, data } = await getJson<{ partners?: unknown; rows?: unknown; error?: string }>(`/riviu-data/rows?${params}`, { cache: 'no-store', quietForbidden: true });
  if (!response.ok) throw new Error(data.error || 'Không tải được danh sách link.');
  return {
    partners: Array.isArray(data.partners) ? data.partners.map(String).filter(Boolean) : [],
    rows: (Array.isArray(data.rows) ? data.rows : []).map(normalizeRow).filter((row): row is RdRow => row !== null),
  };
}

/** What a report covers: one month sheet, or the posts aired from one day to another (both included). */
export type ReportPeriod = { kind: 'month'; thang: string } | { kind: 'range'; from: string; to: string };

const DAY_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/** Why a period cannot be reported yet, or ''. */
export function periodProblem(period: ReportPeriod): string {
  if (period.kind === 'month') return period.thang ? '' : 'Chưa có tháng';
  if (!DAY_PATTERN.test(period.from) || !DAY_PATTERN.test(period.to)) return 'Chọn đủ từ ngày và đến ngày.';
  if (period.from > period.to) return 'Từ ngày phải trước hoặc bằng đến ngày.';
  return '';
}

/** "2026-11-05" -> "05/11/2026". */
export function dayLabel(day: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
  return match ? `${match[3]}/${match[2]}/${match[1]}` : day;
}

export function periodLabel(period: ReportPeriod, monthText = ''): string {
  return period.kind === 'month' ? monthText || monthLabel(period.thang) : `${dayLabel(period.from)} – ${dayLabel(period.to)}`;
}

/** The first day of a month sheet and its last day (or today, while the month runs), as YYYY-MM-DD. */
export function monthRange(thang: string, today: Date = new Date()): { from: string; to: string } {
  const match = /^(\d{4})-(\d{2})$/.exec(thang);
  const pad = (value: number) => String(value).padStart(2, '0');
  const todayText = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;
  if (!match) return { from: todayText, to: todayText };
  const [year, month] = [Number(match[1]), Number(match[2])];
  const last = `${match[1]}-${match[2]}-${pad(new Date(year, month, 0).getDate())}`;
  const from = `${match[1]}-${match[2]}-01`;
  return { from, to: todayText >= from && todayText < last ? todayText : last };
}

function periodParams(period: ReportPeriod): Record<string, string> {
  return period.kind === 'month' ? { thang: period.thang } : { tu_ngay: period.from, den_ngay: period.to };
}

export function reportPartnersQuery(platform: PlatformKey, period: ReportPeriod, applyMinViews: boolean, minViews: number): string {
  return new URLSearchParams({ platform, ...periodParams(period), apply_min_views: applyMinViews ? 'true' : 'false', min_views: String(minViews) }).toString();
}

export type ExportSubject = 'partner' | 'poster';

/** POST /riviu-data/export-report: one report per partner, or per Người đăng (`by: "poster"`), of a month or a date range. */
export function exportBody(platform: PlatformKey, period: ReportPeriod, names: string[], applyMinViews: boolean, minViews: number, subject: ExportSubject = 'partner') {
  const when = period.kind === 'month' ? { thang: period.thang } : { tuNgay: period.from, denNgay: period.to };
  return subject === 'poster'
    ? { platform, ...when, by: 'poster', posters: names, applyMinViews, minViews }
    : { platform, ...when, partners: names, applyMinViews, minViews };
}

export interface ScanPartner {
  name: string;
  /** Links of the scanned months that name this partner (live rows, links added since the last scan included). */
  links: number;
}

/** GET /riviu-data/scan-partners (admin): the partners "Quét riêng đối tác" offers for these months. */
export async function fetchScanPartners(platform: PlatformKey, months: string[]): Promise<ScanPartner[]> {
  const params = new URLSearchParams({ platform, months: months.join(',') });
  const { response, data } = await getJson<{ partners?: unknown; error?: string }>(`/riviu-data/scan-partners?${params}`, { cache: 'no-store' });
  if (!response.ok) throw new Error(data.error || 'Không tải được danh sách đối tác.');
  return (Array.isArray(data.partners) ? data.partners : [])
    .map(item => item as Record<string, unknown>)
    .filter(item => typeof item.name === 'string' && item.name.trim())
    .map(item => ({ name: String(item.name), links: Number(item.links) || 0 }));
}

/** "2026-10" -> "Tháng 10/2026" (the server sends its own label; this is the fallback). */
export function monthLabel(thang: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(thang);
  return match ? `Tháng ${Number(match[2])}/${match[1]}` : thang;
}

// ---- Table helpers ---------------------------------------------------------------------

export interface RowFilter {
  search: string;
  partner: string;
  /** A Người đăng name (NO_POSTER for links naming nobody); '' for every poster. */
  poster?: string;
}

/** Label for a link whose sheet row names no poster (the server's reports use the same text). */
export const NO_POSTER = 'Chưa rõ người đăng';

export function posterOf(row: RdRow): string {
  return row.nguoiAir?.trim() || NO_POSTER;
}

/** A → Z with NO_POSTER last. */
export function comparePosters(a: string, b: string): number {
  return (a === NO_POSTER ? 1 : 0) - (b === NO_POSTER ? 1 : 0) || a.localeCompare(b, 'vi');
}

/** Links per poster over the given rows, and the rows grouped by poster (stable within a poster). */
export function posterReport(rows: readonly RdRow[]): { counts: Map<string, number>; sorted: RdRow[] } {
  const counts = new Map<string, number>();
  for (const row of rows) counts.set(posterOf(row), (counts.get(posterOf(row)) || 0) + 1);
  const sorted = [...rows].sort((a, b) => comparePosters(posterOf(a), posterOf(b)));
  return { counts, sorted };
}

/**
 * One partner however staff typed it: the server's partner_dedup_key (riviu/workbook/partners.py),
 * so "Tiệm nướng Trạm Dừng Chill" and "Tiệm Nướng Trạm Dừng Chill" are the same partner here as in
 * the partner list and the exports.
 */
export function partnerKey(name: string): string {
  return name.normalize('NFC').replace(/[\u200b-\u200d\ufeff\u00ad]/g, '').replace(/\s+/g, ' ').trim().toLocaleLowerCase('vi');
}

export function filterRows(rows: readonly RdRow[], { search, partner, poster }: RowFilter): RdRow[] {
  const needle = normalizeVietnameseKey(search);
  const wanted = partner ? partnerKey(partner) : '';
  return rows.filter(row => {
    if (wanted && !row.partners.some(name => partnerKey(name) === wanted)) return false;
    if (poster && posterOf(row) !== poster) return false;
    if (!needle) return true;
    const text = normalizeVietnameseKey([row.channel, row.nguoiAir || '', row.link, row.partners.join(' '), row.ngayAir, row.status].join(' '));
    return text.includes(needle);
  });
}

/** Column totals over the given rows: known values only, null when nothing is known. */
export function columnTotals(rows: readonly RdRow[], platform: PlatformKey): Record<string, number | null> {
  return Object.fromEntries(metricColumns(platform).map(column => [column.key, sumKnown(rows.map(row => row[column.key]))]));
}

// ---- Tổng kết: totals per partner ---------------------------------------------------------

export interface PartnerSummaryRow {
  partner: string;
  /** Links of the month tagged with this partner (a link with two partners counts for both). */
  links: number;
  /** Per metric: the sum of the known values, null when none of the partner's links is known. */
  totals: Record<string, number | null>;
  /** The newest "dd/mm/yyyy-HH:MM" among the partner's links, or ''. */
  updatedAt: string;
}

/** The V1 "Tổng kết" rules over the month's rows: one line per partner (case-insensitive), sorted by name. */
export function partnerSummary(rows: readonly RdRow[], platform: PlatformKey): PartnerSummaryRow[] {
  const columns = metricColumns(platform);
  const groups = new Map<string, { partner: string; rows: RdRow[] }>();
  for (const row of rows) {
    const seen = new Set<string>();
    for (const name of row.partners) {
      const partner = name.replace(/\s+/g, ' ').trim();
      const key = partnerKey(partner);
      if (!partner || seen.has(key)) continue;
      seen.add(key);
      const group = groups.get(key) ?? { partner, rows: [] };
      group.rows.push(row);
      groups.set(key, group);
    }
  }
  return [...groups.values()]
    .map(({ partner, rows: own }) => {
      let updated = { stamp: 0, text: '' };
      for (const row of own) {
        const stamp = updateStamp(row.updatedAt);
        if (stamp > updated.stamp) updated = { stamp, text: row.updatedAt };
      }
      return {
        partner,
        links: own.length,
        totals: Object.fromEntries(columns.map(column => [column.key, sumKnown(own.map(row => row[column.key]))])),
        updatedAt: updated.text,
      };
    })
    .sort((a, b) => a.partner.localeCompare(b.partner, 'vi'));
}

export type ScanStatusTone = 'success' | 'warning' | 'error' | 'muted';

/** TRẠNG THÁI QUÉT: a short label, its tone and the full status for the tooltip. */
export function scanStatusView(row: Pick<RdRow, 'status' | 'views' | 'likes' | 'comments' | 'shares'>): { label: string; tone: ScanStatusTone; title: string } {
  const status = row.status.trim();
  if (!status) return { label: 'Chưa quét', tone: 'muted', title: 'Link chưa được quét lần nào' };
  if (status === 'Success') return { label: 'OK', tone: 'success', title: 'Đọc số liệu thành công' };
  if (isNoStatsStatus(status)) return { label: status.startsWith('Partial:') ? 'Thiếu số' : 'Không số liệu', tone: 'warning', title: status };
  const detail = status.replace(/^(Error|Lỗi)\s*:\s*/i, '');
  return { label: 'Lỗi', tone: 'error', title: detail || status };
}

/** "28/10/2026-12:30" -> sortable number, or 0. */
export function updateStamp(text: string): number {
  const match = /(\d{1,2})\/(\d{1,2})\/(\d{4})\D+(\d{1,2}):(\d{2})/.exec(String(text || ''));
  if (!match) return 0;
  const [, day, month, year, hour, minute] = match.map(Number);
  return (((year * 100 + month) * 100 + day) * 100 + hour) * 100 + minute;
}

/** "28/10/2026-12:30" -> "12:30 · 28/10" for the CẬP NHẬT column. */
export function shortUpdate(text: string): string {
  const match = /(\d{1,2})\/(\d{1,2})\/(\d{4})\D+(\d{1,2}:\d{2})/.exec(String(text || ''));
  return match ? `${match[4]} · ${match[1].padStart(2, '0')}/${match[2].padStart(2, '0')}` : String(text || '');
}

/** The header's "Số liệu cập nhật lúc 12:30, 28/10/2026" from the newest row update. */
export function lastUpdateText(rows: readonly RdRow[]): string {
  let best: { stamp: number; text: string } | null = null;
  for (const row of rows) {
    const stamp = updateStamp(row.updatedAt);
    if (stamp && (!best || stamp > best.stamp)) best = { stamp, text: row.updatedAt };
  }
  if (!best) return rows.length ? 'Chưa có lần quét nào cho tháng này' : '';
  const match = /(\d{1,2}\/\d{1,2}\/\d{4})\D+(\d{1,2}:\d{2})/.exec(best.text);
  return `Số liệu cập nhật lúc ${match ? `${match[2]}, ${match[1]}` : best.text}`;
}

const LINK_KINDS: Record<string, string> = { video: 'video', photo: 'ảnh', post: 'post' };

export type LinkKind = 'video' | 'photo' | 'post' | '';

/** What a post link points at: a TikTok video or photo post, or a Threads post. */
export function linkKind(url: string): LinkKind {
  const match = /\/@[^/]+\/(video|photo|post)\//.exec(url);
  return match ? (match[1] as LinkKind) : '';
}

/**
 * A post link as shown in the table, without "https://", "www." or the query:
 * "tiktok.com/@kenh/photo/" + "7400000000000015838". The table lets `head` shrink with an
 * ellipsis and always shows `tail`, the post id (empty for links without one, such as vt./vm.).
 */
export function shortLink(url: string): { head: string; tail: string } {
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.replace(/^www\./, '');
    const parts = parsed.pathname.split('/').filter(Boolean).map(part => decodeURIComponent(part));
    const handleIndex = parts.findIndex(part => part.startsWith('@'));
    const id = handleIndex >= 0 && LINK_KINDS[parts[handleIndex + 1]] ? parts[handleIndex + 2] || '' : '';
    if (id) return { head: `${host}/${parts.slice(0, handleIndex + 2).join('/')}/`, tail: id };
    return { head: [host, ...parts].join('/'), tail: '' };
  } catch {
    return { head: url, tail: '' };
  }
}
