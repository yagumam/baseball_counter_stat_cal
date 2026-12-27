// 기록 도우미 연결: 저장소 주소·코드와 기다리는 제안을 이 휴대폰에 기억하고, 경기 기록을 올리고 제안을 받아 온다.
// 제안을 확인하고 반영하는 규칙은 helper-link.ts에 있다.

import { Game } from './game';
import { HELPER_LINK_APP, HELPER_LINK_VERSION, Proposal, isProposal } from './helper-link';
import { SyncedSignatures, gameSignature, pendingSync, syncBatches, validSyncUrl } from './sheet-sync';

/** 기록이 바뀐 뒤 올리기까지 기다리는 시간. 공을 연달아 기록할 때 한 번에 올린다. */
export const HELPER_SYNC_DELAY_MS = 10_000;

export type Decision = 'accepted' | 'rejected';

export interface HelperLinkState {
  /** 연결하지 않았으면 null */
  readonly link: { readonly url: string; readonly code: string } | null;
  readonly synced: SyncedSignatures;
  readonly proposals: readonly Proposal[];
  /** 반영·거절했지만 아직 저장소에 알리지 못한 제안 */
  readonly decided: readonly { readonly id: string; readonly status: Decision }[];
  readonly lastSyncAt: string | null;
  readonly lastError: string | null;
}

const KEY = 'baseball-counter.helper-link';
const EMPTY: HelperLinkState = { link: null, synced: {}, proposals: [], decided: [], lastSyncAt: null, lastError: null };

function isState(value: unknown): value is HelperLinkState {
  if (typeof value !== 'object' || value === null) return false;
  const v = value as Record<string, unknown>;
  const link = v.link as Record<string, unknown> | null;
  return (
    (link === null || (typeof link === 'object' && typeof link.url === 'string' && validSyncUrl(link.url) !== null && typeof link.code === 'string')) &&
    typeof v.synced === 'object' &&
    v.synced !== null &&
    Object.values(v.synced).every((s) => typeof s === 'string') &&
    Array.isArray(v.proposals) &&
    v.proposals.every(isProposal) &&
    Array.isArray(v.decided) &&
    v.decided.every((d) => typeof d?.id === 'string' && (d.status === 'accepted' || d.status === 'rejected')) &&
    (v.lastSyncAt === null || typeof v.lastSyncAt === 'string') &&
    (v.lastError === null || typeof v.lastError === 'string')
  );
}

export function loadHelperLink(): HelperLinkState {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(KEY) ?? 'null');
    if (isState(parsed)) return parsed;
  } catch {
    // 읽지 못하면 연결하지 않은 상태로 시작한다.
  }
  return EMPTY;
}

function saveHelperLink(state: HelperLinkState): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(state));
  } catch {
    // 기억하지 못하면 다음에 다시 주고받는다. 이미 반영한 제안은 blockedReason이 막는다.
  }
}

type SyncResult = { ok: true; storedGameIds: string[]; proposals: Proposal[] } | { ok: false; error: string };

/** 단순 요청(text/plain)으로 보내 브라우저의 사전 확인 없이 Apps Script에 닿게 한다. 코드는 주소가 아니라 본문에 넣는다. */
async function post(link: { url: string; code: string }, body: Record<string, unknown>): Promise<SyncResult> {
  let result: { ok?: boolean; error?: string; storedGameIds?: unknown; proposals?: unknown };
  try {
    const response = await fetch(link.url, {
      method: 'POST',
      headers: { 'Content-Type': 'text/plain;charset=utf-8' },
      body: JSON.stringify({ app: HELPER_LINK_APP, version: HELPER_LINK_VERSION, code: link.code, action: 'sync', ...body }),
    });
    if (!response.ok) return { ok: false, error: `저장소가 응답하지 않았어요 (${response.status})` };
    result = (await response.json()) as typeof result;
  } catch {
    return { ok: false, error: '저장소에 연결하지 못했어요. 인터넷과 주소를 확인하세요' };
  }
  if (result.ok !== true) return { ok: false, error: result.error ?? '저장소가 받지 못했어요' };
  const { storedGameIds, proposals } = result;
  if (!Array.isArray(storedGameIds) || !storedGameIds.every((id) => typeof id === 'string') || !Array.isArray(proposals)) {
    return { ok: false, error: '저장소가 보낸 내용을 읽을 수 없어요' };
  }
  // 모양이 잘못된 제안 하나 때문에 나머지까지 막히지 않게, 읽을 수 있는 것만 받는다.
  return { ok: true, storedGameIds, proposals: proposals.filter(isProposal) };
}

export interface HelperLink {
  state: () => HelperLinkState;
  busy: () => boolean;
  /** 연결돼 있으면 잠시 뒤 올리고 받는다. */
  schedule: () => void;
  syncNow: () => Promise<void>;
  /** 주소가 잘못됐으면 까닭을 돌려준다. */
  connect: (url: string, code: string) => string | null;
  disconnect: () => void;
  /** 반영·거절했다고 기억하고 저장소에 알린다. */
  decide: (id: string, status: Decision) => void;
}

export function createHelperLink(getGames: () => readonly Game[], onChange: () => void): HelperLink {
  let state = loadHelperLink();
  let timer: ReturnType<typeof setTimeout> | null = null;
  let running = 0;
  let queue: Promise<void> = Promise.resolve();

  const update = (next: HelperLinkState): void => {
    state = next;
    saveHelperLink(state);
    onChange();
  };

  const exchange = async (): Promise<void> => {
    const { link } = state;
    if (!link) return;
    const { changed, deletedIds } = pendingSync(getGames(), state.synced);
    const batches = syncBatches(changed, deletedIds);
    // 올릴 것이 없어도 새 제안은 받아 온다.
    if (batches.length === 0) batches.push({ games: [], deletedIds: [] });
    for (const batch of batches) {
      const sent = state.decided;
      const result = await post(link, { games: batch.games, deletedGameIds: batch.deletedIds, decided: sent });
      // 기다리는 동안 연결을 끊거나 바꿨으면 버린다.
      if (state.link !== link) return;
      if (!result.ok) {
        update({ ...state, lastError: result.error });
        return;
      }
      const stored = new Set(result.storedGameIds);
      const synced: Record<string, string> = {};
      // 저장소에서 사라진 경기는 보낸 것으로 치지 않아 다음에 다시 올린다.
      for (const [id, signature] of Object.entries(state.synced)) if (stored.has(id)) synced[id] = signature;
      for (const g of batch.games) if (stored.has(g.id)) synced[g.id] = gameSignature(g);
      const decided = state.decided.filter((d) => !sent.includes(d));
      const waiting = new Set(decided.map((d) => d.id));
      update({ ...state, synced, decided, proposals: result.proposals.filter((p) => !waiting.has(p.id)), lastSyncAt: new Date().toISOString(), lastError: null });
    }
  };

  const syncNow = (): Promise<void> => {
    if (timer !== null) clearTimeout(timer);
    timer = null;
    if (!state.link) return Promise.resolve();
    running += 1;
    onChange();
    queue = queue.then(exchange).finally(() => {
      running -= 1;
      onChange();
    });
    return queue;
  };

  return {
    state: () => state,
    busy: () => running > 0,
    schedule: () => {
      if (!state.link) return;
      if (timer !== null) clearTimeout(timer);
      timer = setTimeout(() => void syncNow(), HELPER_SYNC_DELAY_MS);
    },
    syncNow,
    connect: (rawUrl, rawCode) => {
      const url = validSyncUrl(rawUrl);
      const code = rawCode.trim();
      if (!url) return '저장소 주소는 https://script.google.com/macros/s/…/exec 모양이어야 해요.';
      if (code === '') return '연결 코드를 넣어 주세요.';
      update({ ...EMPTY, link: { url, code } });
      void syncNow();
      return null;
    },
    disconnect: () => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
      update(EMPTY);
    },
    decide: (id, status) => {
      update({ ...state, proposals: state.proposals.filter((p) => p.id !== id), decided: [...state.decided, { id, status }] });
      void syncNow();
    },
  };
}
