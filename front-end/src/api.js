/**
 * Realtime Gateway API 클라이언트
 * REST API 호출 + Socket.IO 실시간 연결
 */
import { io } from 'socket.io-client';

const GATEWAY_URL = '';

// ─── REST API ───────────────────────────────────────

async function fetchJSON(path) {
  const res = await fetch(`${GATEWAY_URL}${path}`);
  if (!res.ok) throw new Error(`API error: ${res.status}`);
  return res.json();
}

/** DB에 기록된 모든 심볼 목록 */
export async function getSymbols() {
  const data = await fetchJSON('/api/symbols');
  return data.symbols || [];
}

/** 심볼별 가격 히스토리 */
export async function getPrices(symbol, limit = 500, since = null, before = null) {
  let path = `/api/symbols/${symbol}/prices?limit=${limit}`;
  if (since) path += `&since=${encodeURIComponent(since)}`;
  if (before) path += `&before=${encodeURIComponent(before)}`;
  const data = await fetchJSON(path);
  return data.prices || [];
}

/** 심볼별 이상 탐지 이력 */
export async function getAnomalies(symbol, limit = 100, before = null) {
  let path = `/api/symbols/${symbol}/anomalies?limit=${limit}`;
  if (before) path += `&before=${encodeURIComponent(before)}`;
  const data = await fetchJSON(path);
  return data.anomalies || [];
}

/** 심볼별 뉴스 분석 (terminal state: DONE, DROPPED) */
export async function getNews(symbol, limit = 50, before = null) {
  let path = `/api/symbols/${symbol}/news?limit=${limit}`;
  if (before) path += `&before=${encodeURIComponent(before)}`;
  const data = await fetchJSON(path);
  return data.news || [];
}

/** 대시보드 요약 (심볼별 최신가, anomaly 수, news 수, 최근 이상 탐지 내역) */
export async function getDashboardSummary() {
  const data = await fetchJSON('/api/dashboard/summary');
  return {
    symbols: data.symbols || [],
    recentAnomalies: data.recent_anomalies || []
  };
}

/** 파이프라인 레이턴시 통계 (서버 5분 캐시) */
export async function getLatencyStats() {
  return fetchJSON('/api/dashboard/latency');
}

// ─── Socket.IO ──────────────────────────────────────

let socket = null;

export function getSocket() {
  if (!socket) {
    socket = io(GATEWAY_URL, {
      transports: ['websocket', 'polling'],
      autoConnect: true,
      reconnection: true,
      reconnectionDelay: 1000,
      reconnectionAttempts: Infinity,
    });
  }
  return socket;
}

/** 특정 심볼 room 구독 */
export function subscribeSymbol(symbol) {
  const s = getSocket();
  s.emit('subscribe', { symbol });
}

/** 특정 심볼 room 구독 해제 */
export function unsubscribeSymbol(symbol) {
  const s = getSocket();
  s.emit('unsubscribe', { symbol });
}
