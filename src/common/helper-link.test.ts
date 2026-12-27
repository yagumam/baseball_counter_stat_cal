import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PitchEvent, activeEvents, playEvents } from './events';
import { Game, addAppearance, addEdit, addPitch, addVoid, createGame, gameInfo } from './game';
import { EditProposal, NewGameProposal, applyProposal, blockedReason, changeText, isProposal } from './helper-link';
import { createHelperLink } from './helper-link-client';
import { replayGame } from './replay';
import helperGs from '../../apps-script/HelperLink.gs?raw';

const URL_OK = 'https://script.google.com/macros/s/AKfy_test-1/exec';
const CODE = 'test-code';

/** 볼 · 스트라이크 · 스트라이크를 던진 가짜 경기 */
function sampleGame(opponent = '가팀'): Game {
  let g = createGame({ date: '2026-10-05', opponent, gameType: 'practice', battingFirst: 'them', venue: 'home', ourTeam: '', place: '' });
  g = addAppearance(g, { role: 'pitcher', inning: 1, outs: 0, bases: [false, false, false], balls: 0, strikes: 0 });
  g = addPitch(g, 'ball');
  g = addPitch(g, 'strike');
  return addPitch(g, 'strike');
}
const pitchesOf = (g: Game): PitchEvent[] => activeEvents(g.events).filter((e): e is PitchEvent => e.kind === 'pitch');
const replayOf = (g: Game) => replayGame(playEvents(activeEvents(g.events)), { battingFirst: gameInfo(g).battingFirst });

function editOf(game: Game, index = 1): EditProposal {
  return { id: 'p1', kind: 'edit', createdAt: '2026-10-06T00:00:00.000Z', author: '도우미', note: '영상에서 볼', checks: [], gameId: game.id, changes: [{ targetId: pitchesOf(game)[index].id, from: 'strike', result: 'ball' }] };
}
const newGameOf = (game: Game): NewGameProposal => ({ id: 'p2', kind: 'newGame', createdAt: '2026-10-06T00:00:00.000Z', author: '도우미', note: '', checks: ['2구 판정'], game });

describe('제안 반영', () => {
  it('공 하나를 고치면 카운트가 다시 계산되고, 원래 기록은 남는다', () => {
    const game = sampleGame();
    expect(replayOf(game).state?.count).toEqual({ balls: 1, strikes: 2 });
    const [after] = applyProposal(editOf(game), [game]);
    expect(replayOf(after).state?.count).toEqual({ balls: 2, strikes: 1 });
    expect(after.events.slice(0, game.events.length)).toEqual(game.events);
    expect(after.events[game.events.length]).toMatchObject({ kind: 'edit', author: '도우미', result: 'ball' });
  });

  it('무엇을 고치는지 쉬운 말로 적는다', () => {
    const game = sampleGame();
    expect(changeText(editOf(game).changes[0], replayOf(game))).toBe('1회초 1번째 타석(상대 타자) 2구: 스트라이크 → 볼');
  });

  it('그 사이 직접 고쳤거나 지운 공, 없는 경기는 막는다', () => {
    const game = sampleGame();
    const proposal = editOf(game);
    const target = proposal.changes[0].targetId;
    expect(blockedReason(proposal, [game])).toBeNull();
    expect(blockedReason(proposal, [addEdit(game, target, 'foul')])).toContain('바뀌었어요');
    expect(blockedReason(proposal, [addVoid(game, target)])).toContain('지워졌어요');
    expect(blockedReason(proposal, [])).toContain('없는 경기');
    expect(() => applyProposal(proposal, [])).toThrow();
    expect(blockedReason(proposal, applyProposal(proposal, [game]))).not.toBeNull();
  });

  it('새 경기를 더하고, 같은 경기를 두 번 넣지 않는다', () => {
    const game = sampleGame();
    const added = applyProposal(newGameOf(game), []);
    expect(added.map((g) => g.id)).toEqual([game.id]);
    expect(blockedReason(newGameOf(game), added)).toContain('이미');
  });

  it('모양이 잘못된 제안은 받지 않는다', () => {
    const proposal = editOf(sampleGame());
    const change = proposal.changes[0];
    expect(isProposal(proposal)).toBe(true);
    expect(isProposal({ ...proposal, changes: [] })).toBe(false);
    expect(isProposal({ ...proposal, changes: [change, change] })).toBe(false);
    expect(isProposal({ ...proposal, changes: [null] })).toBe(false);
    expect(isProposal({ ...proposal, changes: [{ ...change, result: 'strike' }] })).toBe(false);
    expect(isProposal({ ...proposal, changes: [{ ...change, result: 'homer' }] })).toBe(false);
    expect(isProposal({ ...proposal, changes: [{ ...change, result: 'hit' }] })).toBe(false);
    expect(isProposal({ ...newGameOf(sampleGame()), game: { id: 'x' } })).toBe(false);
  });
});

// ---------- apps-script/HelperLink.gs를 가짜 시트로 돌려 본다 ----------

class FakeSheet {
  values: string[][] = [];
  getLastRow = (): number => this.values.length;
  getDataRange = () => ({ getValues: () => this.values.map((r) => [...r]) });
  clearContents = (): void => {
    this.values = [];
  };
  getRange = (_r: number, _c: number, rows: number, cols: number) => ({
    setNumberFormat: () => undefined,
    setValues: (v: string[][]) => {
      expect([v.length, ...new Set(v.map((r) => r.length))]).toEqual([rows, cols]);
      // 실제 시트의 한 칸 한도
      expect(v.flat().every((c) => c.length <= 50_000)).toBe(true);
      this.values = v.map((r) => [...r]);
    },
  });
}

function fakeServer() {
  const sheets = new Map<string, FakeSheet>();
  const book = {
    getSheetByName: (n: string) => sheets.get(n) ?? null,
    insertSheet: (n: string) => {
      const sheet = new FakeSheet();
      sheets.set(n, sheet);
      return sheet;
    },
  };
  const globals = {
    SpreadsheetApp: { getActiveSpreadsheet: () => book },
    PropertiesService: { getScriptProperties: () => ({ getProperty: () => CODE }) },
    LockService: { getScriptLock: () => ({ waitLock: () => undefined, releaseLock: () => undefined }) },
    ContentService: { MimeType: { JSON: 'json' }, createTextOutput: (text: string) => ({ setMimeType: () => text }) },
  };
  const doPost = new Function(...Object.keys(globals), `${helperGs}\nreturn doPost;`)(...Object.values(globals)) as (e: unknown) => string;
  const send = (body: string) => JSON.parse(doPost({ postData: { contents: body } })) as Record<string, any>;
  return { sheets, send, call: (action: string, extra: object = {}, code = CODE) => send(JSON.stringify({ app: 'yagumam-link', version: 1, code, action, ...extra })) };
}

describe('HelperLink.gs', () => {
  it('코드가 틀리면 아무것도 주지 않는다', () => {
    const result = fakeServer().call('games', {}, 'wrong');
    expect(result).toEqual({ ok: false, error: '연결 코드가 맞지 않습니다.' });
  });

  it('한 칸에 안 들어가는 긴 경기도 그대로 돌려준다', () => {
    const server = fakeServer();
    let game = sampleGame();
    for (let i = 0; i < 700; i += 1) game = addPitch(game, 'foul');
    expect(JSON.stringify(game).length).toBeGreaterThan(50_000);
    server.call('sync', { games: [game, sampleGame()], deletedGameIds: [], decided: [] });
    expect(server.call('games').games[0]).toEqual(JSON.parse(JSON.stringify(game)));
  });

  it('없는 경기를 고치자는 제안과 이미 처리한 제안은 받지 않는다', () => {
    const server = fakeServer();
    const game = sampleGame();
    expect(server.call('propose', { proposal: editOf(game) }).ok).toBe(false);
    server.call('sync', { games: [game], deletedGameIds: [], decided: [] });
    expect(server.call('propose', { proposal: editOf(game) }).ok).toBe(true);
    server.call('sync', { games: [], deletedGameIds: [], decided: [{ id: 'p1', status: 'rejected' }] });
    expect(server.call('propose', { proposal: editOf(game) }).error).toContain('이미 처리된');
  });

  it('거둬들인 제안은 휴대폰에 가지 않는다', () => {
    const server = fakeServer();
    server.call('propose', { proposal: newGameOf(sampleGame()) });
    expect(server.call('withdraw', { id: 'p2' }).ok).toBe(true);
    expect(server.call('sync', { games: [], deletedGameIds: [], decided: [] }).proposals).toEqual([]);
  });
});

describe('휴대폰 ↔ 저장소', () => {
  let server: ReturnType<typeof fakeServer>;
  let online: boolean;
  beforeEach(() => {
    const store = new Map<string, string>();
    vi.stubGlobal('localStorage', { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) });
    server = fakeServer();
    online = true;
    vi.stubGlobal('fetch', async (_url: string, init: { body: string }) => {
      if (!online) throw new Error('offline');
      return { ok: true, json: async () => server.send(init.body) };
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('연결하지 않으면 아무것도 보내지 않는다', async () => {
    const link = createHelperLink(() => [sampleGame()], () => undefined);
    await link.syncNow();
    expect(server.sheets.size).toBe(0);
    expect(link.connect('https://example.com/exec', CODE)).not.toBeNull();
    expect(link.connect(URL_OK, ' ')).not.toBeNull();
    expect(link.state().link).toBeNull();
  });

  it('올리고 → 제안받고 → 반영하고 → 결과와 고친 기록이 저장소에 간다', async () => {
    let games: readonly Game[] = [sampleGame()];
    const link = createHelperLink(() => games, () => undefined);
    expect(link.connect(URL_OK, CODE)).toBeNull();
    await link.syncNow();
    server.call('propose', { proposal: editOf(games[0]) });
    await link.syncNow();
    const [proposal] = link.state().proposals;
    games = applyProposal(proposal, games);
    link.decide(proposal.id, 'accepted');
    await link.syncNow();
    expect(link.state()).toMatchObject({ proposals: [], decided: [], lastError: null });
    expect(server.call('proposals').proposals[0].status).toBe('accepted');
    expect(pitchesOf(server.call('games').games[0]).map((p) => p.result)).toEqual(['ball', 'ball', 'strike']);
  });

  it('인터넷이 끊겨도 처리한 제안이 다시 나타나지 않고, 앱을 다시 열어도 기억한다', async () => {
    const games = [sampleGame()];
    const link = createHelperLink(() => games, () => undefined);
    link.connect(URL_OK, CODE);
    await link.syncNow();
    server.call('propose', { proposal: editOf(games[0]) });
    await link.syncNow();
    online = false;
    link.decide('p1', 'rejected');
    await link.syncNow();
    expect(link.state().lastError).not.toBeNull();
    online = true;
    const reopened = createHelperLink(() => games, () => undefined);
    expect(reopened.state()).toMatchObject({ proposals: [], decided: [{ id: 'p1', status: 'rejected' }] });
    await reopened.syncNow();
    expect(server.call('proposals').proposals[0].status).toBe('rejected');
    expect(reopened.state()).toMatchObject({ proposals: [], decided: [] });
  });
});
