// 야구맘기록지 ↔ 기록 도우미 연결 (내 구글 시트에 붙여 넣는 Apps Script)
//
// 휴대폰 앱이 경기 기록을 올리면, 영상을 보고 기록을 검토하는 도우미가 읽고 "수정 제안"을 넣는다.
// 제안은 여기 쌓이기만 한다. 실제 기록은 휴대폰에서 "반영"을 눌러야 바뀐다.
// "기록 함께 모으기"(Code.gs)와는 별개다. 시트도 따로 만든다.
// 설치 방법은 docs/helper-link.md를 본다.

/** @OnlyCurrentDoc 이 시트 하나에만 접근한다. */

var LINK_APP = 'yagumam-link';
var LINK_VERSION = 1;
var CODE_PROPERTY = 'LINK_CODE';
var CODE_LENGTH = 40;
var GAMES_TAB = 'link_games';
var PROPOSALS_TAB = 'link_proposals';
var MAX_GAMES_PER_REQUEST = 50;
/** 시트 한 칸에는 5만 자까지만 들어가므로 나눠 담는다. */
var CHUNK_SIZE = 45000;
/** 칸 값이 수식이나 숫자로 바뀌지 않게 앞에 붙이는 글자 */
var CHUNK_MARK = '|';
var LINK_LOCK_WAIT_MS = 30000;
var DECISIONS = ['accepted', 'rejected'];

/** 처음 한 번 직접 실행한다. 실행 기록에 나온 연결 코드를 앱과 도우미에 넣는다. */
function setup() {
  var properties = PropertiesService.getScriptProperties();
  var code = properties.getProperty(CODE_PROPERTY);
  if (!code) {
    code = (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, '').slice(0, CODE_LENGTH);
    properties.setProperty(CODE_PROPERTY, code);
  }
  Logger.log('연결 코드: ' + code);
}

/** 코드가 새어 나갔을 때 실행한다. 예전 코드로는 더 들어올 수 없다. */
function resetCode() {
  PropertiesService.getScriptProperties().deleteProperty(CODE_PROPERTY);
  setup();
}

function doPost(e) {
  try {
    var body = JSON.parse(e.postData.contents);
    checkLink(body);
    var lock = LockService.getScriptLock();
    lock.waitLock(LINK_LOCK_WAIT_MS);
    try {
      return linkOutput(handleLink(SpreadsheetApp.getActiveSpreadsheet(), body));
    } finally {
      lock.releaseLock();
    }
  } catch (err) {
    return linkOutput({ ok: false, error: String((err && err.message) || err) });
  }
}

function linkOutput(value) {
  return ContentService.createTextOutput(JSON.stringify(value)).setMimeType(ContentService.MimeType.JSON);
}

function checkLink(body) {
  if (!body || body.app !== LINK_APP) throw new Error('야구맘기록지에서 보낸 내용이 아닙니다.');
  if (body.version !== LINK_VERSION) throw new Error('연결 형식 버전이 다릅니다.');
  var code = PropertiesService.getScriptProperties().getProperty(CODE_PROPERTY);
  if (!code) throw new Error('연결 코드가 아직 없습니다. 스크립트에서 setup을 먼저 실행하세요.');
  if (body.code !== code) throw new Error('연결 코드가 맞지 않습니다.');
}

function isId(value) {
  return typeof value === 'string' && /^[\w-]{1,64}$/.test(value);
}

function toChunks(value) {
  var text = JSON.stringify(value);
  var chunks = [];
  for (var i = 0; i < text.length; i += CHUNK_SIZE) chunks.push(CHUNK_MARK + text.slice(i, i + CHUNK_SIZE));
  return chunks;
}

/** 줄 모양: id · 고친 시각 · 상태 · 내용 조각들 */
function readRecords(book, tab) {
  var sheet = book.getSheetByName(tab);
  if (!sheet || sheet.getLastRow() === 0) return [];
  return sheet.getDataRange().getValues().map(function (row) {
    var text = row.slice(3).filter(function (c) { return c !== ''; }).map(function (c) { return String(c).slice(CHUNK_MARK.length); }).join('');
    return { id: String(row[0]), updatedAt: String(row[1]), status: String(row[2]), value: JSON.parse(text) };
  });
}

function writeRecords(book, tab, records) {
  var sheet = book.getSheetByName(tab) || book.insertSheet(tab);
  var rows = records.map(function (r) { return [r.id, r.updatedAt, r.status].concat(toChunks(r.value)); });
  var width = rows.reduce(function (max, row) { return Math.max(max, row.length); }, 0);
  sheet.clearContents();
  if (rows.length === 0) return;
  rows.forEach(function (row) { while (row.length < width) row.push(''); });
  var range = sheet.getRange(1, 1, rows.length, width);
  range.setNumberFormat('@');
  range.setValues(rows);
}

/** 같은 id는 바꾸고, 없으면 끝에 더한다. */
function upsert(records, record) {
  var kept = records.filter(function (r) { return r.id !== record.id; });
  return kept.concat([record]);
}

function pendingProposals(records) {
  return records.filter(function (r) { return r.status === 'pending'; }).map(function (r) { return r.value; });
}

/** 휴대폰: 바뀐 경기와 반영·거절한 결과를 올리고, 기다리는 제안을 받아 간다. */
function syncPhone(book, body, now) {
  if (!Array.isArray(body.games) || body.games.length > MAX_GAMES_PER_REQUEST) throw new Error('경기 목록이 잘못됐습니다.');
  if (!Array.isArray(body.deletedGameIds) || !body.deletedGameIds.every(isId)) throw new Error('지운 경기 목록이 잘못됐습니다.');
  if (!Array.isArray(body.decided)) throw new Error('제안 결과가 잘못됐습니다.');
  body.games.forEach(function (g) {
    if (!g || !isId(g.id) || !Array.isArray(g.events)) throw new Error('경기 내용이 잘못됐습니다.');
  });
  body.decided.forEach(function (d) {
    if (!d || !isId(d.id) || DECISIONS.indexOf(d.status) < 0) throw new Error('제안 결과가 잘못됐습니다.');
  });

  var games = readRecords(book, GAMES_TAB);
  if (body.games.length > 0 || body.deletedGameIds.length > 0) {
    games = games.filter(function (r) { return body.deletedGameIds.indexOf(r.id) < 0; });
    body.games.forEach(function (g) { games = upsert(games, { id: g.id, updatedAt: now, status: '', value: g }); });
    writeRecords(book, GAMES_TAB, games);
  }
  var proposals = readRecords(book, PROPOSALS_TAB);
  if (body.decided.length > 0) {
    var decisions = {};
    body.decided.forEach(function (d) { decisions[d.id] = d.status; });
    proposals.forEach(function (r) {
      if (decisions[r.id] && r.status === 'pending') {
        r.status = decisions[r.id];
        r.updatedAt = now;
      }
    });
    writeRecords(book, PROPOSALS_TAB, proposals);
  }
  return { ok: true, storedGameIds: games.map(function (r) { return r.id; }), proposals: pendingProposals(proposals) };
}

/** 도우미: 제안 하나를 넣는다. 이미 반영·거절한 제안은 바꾸지 않는다. */
function addProposal(book, body, now) {
  var proposal = body.proposal;
  if (!proposal || !isId(proposal.id) || (proposal.kind !== 'edit' && proposal.kind !== 'newGame')) throw new Error('제안 내용이 잘못됐습니다.');
  if (proposal.kind === 'edit' && !readRecords(book, GAMES_TAB).some(function (r) { return r.id === proposal.gameId; })) {
    throw new Error('고칠 경기가 저장소에 없습니다.');
  }
  var records = readRecords(book, PROPOSALS_TAB);
  var same = records.filter(function (r) { return r.id === proposal.id; })[0];
  if (same && same.status !== 'pending') throw new Error('이미 처리된 제안입니다: ' + same.status);
  writeRecords(book, PROPOSALS_TAB, upsert(records, { id: proposal.id, updatedAt: now, status: 'pending', value: proposal }));
  return { ok: true };
}

/** 도우미: 아직 처리하지 않은 제안을 거둬들인다. */
function withdrawProposal(book, body, now) {
  var records = readRecords(book, PROPOSALS_TAB);
  var found = records.filter(function (r) { return r.id === body.id && r.status === 'pending'; })[0];
  if (!found) throw new Error('기다리는 제안이 아닙니다.');
  found.status = 'withdrawn';
  found.updatedAt = now;
  writeRecords(book, PROPOSALS_TAB, records);
  return { ok: true };
}

function handleLink(book, body) {
  var now = new Date().toISOString();
  switch (body.action) {
    case 'sync':
      return syncPhone(book, body, now);
    case 'games':
      return { ok: true, games: readRecords(book, GAMES_TAB).map(function (r) { return r.value; }) };
    case 'proposals':
      return { ok: true, proposals: readRecords(book, PROPOSALS_TAB).map(function (r) { return { status: r.status, updatedAt: r.updatedAt, proposal: r.value }; }) };
    case 'propose':
      return addProposal(book, body, now);
    case 'withdraw':
      return withdrawProposal(book, body, now);
    default:
      throw new Error('모르는 요청입니다.');
  }
}
