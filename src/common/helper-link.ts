// 기록 도우미 연결: 영상을 보고 기록을 검토하는 도우미의 "수정 제안"을 확인하고 기록에 반영한다.
// 저장소는 사용자 본인의 구글 시트(apps-script/HelperLink.gs)다. 반영은 기존 기록을 지우지 않고 덧붙이기만 한다. (CLAUDE.md 5.3)
// 이 파일은 내용 확인과 반영만 한다. 주고받기·기억하기는 helper-link-client.ts가 한다.

import { HIT_TYPES, HitType, PITCH_RESULTS, PitchEvent, PitchResult, activeEvents } from './events';
import { Game, addEdit, isGame, upgradeLegacyGame } from './game';
import { halfInningLabel } from './innings';
import { ACTOR_LABEL, eventLabel } from './labels';
import { GameReplay } from './replay';

/** 저장소가 이 앱에서 보낸 것인지 확인하는 이름 · 형식 버전 (HelperLink.gs와 같아야 한다) */
export const HELPER_LINK_APP = 'yagumam-link';
export const HELPER_LINK_VERSION = 1;

const MAX_CHANGES = 50;
const MAX_CHECKS = 100;
const MAX_TEXT_LENGTH = 500;

/** 공 하나 고침. from은 제안할 때의 결과로, 그 뒤 휴대폰에서 고쳤는지 알아보는 데 쓴다. */
export interface PitchChange {
  readonly targetId: string;
  readonly from: PitchResult;
  readonly fromHitType?: HitType;
  readonly result: PitchResult;
  readonly hitType?: HitType;
}

interface ProposalBase {
  readonly id: string;
  readonly createdAt: string;
  readonly author: string;
  /** 왜 이렇게 제안하는지 */
  readonly note: string;
  /** 도우미가 확신하지 못해 사용자가 꼭 봐야 할 것 */
  readonly checks: readonly string[];
}

export interface EditProposal extends ProposalBase {
  readonly kind: 'edit';
  readonly gameId: string;
  readonly changes: readonly PitchChange[];
}

export interface NewGameProposal extends ProposalBase {
  readonly kind: 'newGame';
  readonly game: Game;
}

export type Proposal = EditProposal | NewGameProposal;

const isText = (value: unknown): value is string => typeof value === 'string' && value.length <= MAX_TEXT_LENGTH;
const isHitType = (value: unknown): value is HitType => HIT_TYPES.includes(value as HitType);
const isResult = (value: unknown): value is PitchResult => PITCH_RESULTS.includes(value as PitchResult);

function isChange(value: unknown): value is PitchChange {
  if (typeof value !== 'object' || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.targetId === 'string' &&
    isResult(v.from) &&
    isResult(v.result) &&
    (v.fromHitType === undefined || isHitType(v.fromHitType)) &&
    (v.result === 'hit' ? isHitType(v.hitType) : v.hitType === undefined) &&
    // 바뀌는 것이 없는 제안은 보여줄 까닭이 없다.
    (v.result !== v.from || v.hitType !== v.fromHitType)
  );
}

/** 밖에서 온 내용이므로 모양을 모두 확인한다. */
export function isProposal(value: unknown): value is Proposal {
  if (typeof value !== 'object' || value === null) return false;
  const v = value as Record<string, unknown>;
  const common =
    typeof v.id === 'string' &&
    typeof v.createdAt === 'string' &&
    isText(v.author) &&
    isText(v.note) &&
    Array.isArray(v.checks) &&
    v.checks.length <= MAX_CHECKS &&
    v.checks.every(isText);
  if (!common) return false;
  if (v.kind === 'newGame') return isGame(v.game);
  if (v.kind !== 'edit' || typeof v.gameId !== 'string' || !Array.isArray(v.changes)) return false;
  const ids = v.changes.map((c) => (c as PitchChange | null)?.targetId);
  return v.changes.length > 0 && v.changes.length <= MAX_CHANGES && v.changes.every(isChange) && new Set(ids).size === ids.length;
}

/** 취소·고침을 반영한 지금의 공 */
function currentPitch(game: Game, id: string): PitchEvent | undefined {
  return activeEvents(game.events).find((e): e is PitchEvent => e.kind === 'pitch' && e.id === id);
}

/** 반영할 수 없으면 그 까닭, 반영할 수 있으면 null */
export function blockedReason(proposal: Proposal, games: readonly Game[]): string | null {
  if (proposal.kind === 'newGame') return games.some((g) => g.id === proposal.game.id) ? '이미 들어 있는 경기예요.' : null;
  const game = games.find((g) => g.id === proposal.gameId);
  if (!game) return '이 휴대폰에 없는 경기예요.';
  for (const change of proposal.changes) {
    const pitch = currentPitch(game, change.targetId);
    if (!pitch) return '고칠 공이 지워졌어요.';
    if (pitch.result !== change.from || (change.fromHitType !== undefined && pitch.hitType !== change.fromHitType)) {
      return '제안이 온 뒤에 이 공의 기록이 바뀌었어요.';
    }
  }
  return null;
}

/** 제안을 반영한 경기 목록. 고침은 끝에 덧붙이고, 누가 제안했는지 작성자로 남긴다. */
export function applyProposal(proposal: Proposal, games: readonly Game[]): Game[] {
  const reason = blockedReason(proposal, games);
  if (reason !== null) throw new Error(reason);
  if (proposal.kind === 'newGame') return [...games, upgradeLegacyGame(proposal.game)];
  return games.map((game) => {
    if (game.id !== proposal.gameId) return game;
    const edited = proposal.changes.reduce((g, c) => addEdit(g, c.targetId, c.result, c.hitType), game);
    return { ...edited, events: edited.events.map((e, i) => (i < game.events.length ? e : { ...e, author: proposal.author })) };
  });
}

/** "4회말 우리 아이 타석 2구: 스트라이크 → 볼" */
export function changeText(change: PitchChange, replay: GameReplay): string {
  for (const pa of replay.plateAppearances) {
    const index = pa.pitches.findIndex((p) => p.id === change.targetId);
    if (index < 0) continue;
    const pitch = pa.pitches[index];
    const after: PitchEvent = { kind: 'pitch', id: pitch.id, createdAt: pitch.createdAt, author: pitch.author, result: change.result, ...(change.hitType ? { hitType: change.hitType } : {}) };
    const before: PitchEvent = { ...after, result: pitch.result, hitType: pitch.hitType };
    return `${halfInningLabel(pa.inning, pa.half)} ${pa.number}번째 타석(${ACTOR_LABEL[pa.actor]}) ${index + 1}구: ${eventLabel(before)} → ${eventLabel(after)}`;
  }
  return '지금 기록에서 찾을 수 없는 공';
}
