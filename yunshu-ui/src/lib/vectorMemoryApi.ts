/** 向量记忆 API 客户端（2026-12-29 重构：统计/最近写入/检索/手动写入/单条删除）。
 *
 * 契约（plugins/memory.py）：
 *   GET    /api/vector/stats            → 纯 JSON（无信封）
 *   GET    /api/vector/recent?limit=N   → 纯 JSON（无信封）{items, count}
 *   POST   /api/vector/search           → X-Envelope v2 {results}
 *   POST   /api/vector/add              → 纯 JSON {ok, item_id} / {ok:false, error}
 *   DELETE /api/vector/item/<id>        → X-Envelope v2（404/坏 id 走 RFC 9457）
 */
import { authHeader } from './apiToken'
import {
  ENVELOPE_HEADER, ENVELOPE_VERSION, postEnvelope, unwrapEnvelopeBody,
} from '@/api/envelope'
import { VECTOR_ADD, VECTOR_RECENT, VECTOR_SEARCH, VECTOR_STATS, vectorItem } from '@/api/endpoints'

export interface VectorItem {
  id: string
  content: string
  metadata?: Record<string, unknown>
  timestamp?: string
  score?: number
}

export interface VectorStats {
  available?: boolean
  backend?: string
  collection_name?: string
  count?: number
  total_memories?: number
  [k: string]: unknown
}

export interface VectorAddResult {
  ok?: boolean
  item_id?: string
  error?: string
}

export interface VectorDeleteResult {
  ok?: boolean
  deleted?: boolean
  item_id?: string
  audit?: { seq?: number }
}

async function errorText(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: string; title?: string; error?: string }
    return body?.detail || body?.title || body?.error || fallback
  } catch {
    return fallback
  }
}

export async function fetchVectorStats(): Promise<VectorStats> {
  const res = await fetch(VECTOR_STATS, { headers: authHeader() })
  if (!res.ok) throw new Error(await errorText(res, 'HTTP ' + res.status))
  return (await res.json()) as VectorStats
}

export async function fetchRecentVectors(limit = 20): Promise<VectorItem[]> {
  const res = await fetch(VECTOR_RECENT + '?limit=' + encodeURIComponent(String(limit)), { headers: authHeader() })
  if (!res.ok) throw new Error(await errorText(res, 'HTTP ' + res.status))
  const body = (await res.json()) as { items?: VectorItem[] }
  return Array.isArray(body?.items) ? body.items : []
}

export async function searchVectorMemory(query: string, topK = 10): Promise<VectorItem[]> {
  const data = await postEnvelope<{ results?: VectorItem[] }>(VECTOR_SEARCH, { query, top_k: topK })
  return Array.isArray(data?.results) ? data.results : []
}

export async function addVectorMemory(content: string, metadata?: Record<string, unknown>): Promise<VectorAddResult> {
  const res = await fetch(VECTOR_ADD, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...authHeader() },
    body: JSON.stringify({ content, ...(metadata ? { metadata } : {}) }),
  })
  const body = (await res.json().catch(() => null)) as VectorAddResult | null
  if (!res.ok || !body || body.ok === false) {
    throw new Error(body?.error || '写入向量库失败（HTTP ' + res.status + '）')
  }
  return body
}

export async function deleteVectorMemory(itemId: string): Promise<VectorDeleteResult> {
  const url = vectorItem(itemId)
  const res = await fetch(url, { method: 'DELETE', headers: authHeader() })
  if (!res.ok) throw new Error(await errorText(res, 'HTTP ' + res.status))
  const version = res.headers.get(ENVELOPE_HEADER)
  if (version !== ENVELOPE_VERSION) {
    throw new Error('DELETE ' + url + ' 未声明统一信封（实测 ' + ENVELOPE_HEADER + '=' + version + '）')
  }
  return unwrapEnvelopeBody<VectorDeleteResult>(await res.json(), url)
}
