// 기록 도우미 연결 화면: 설정의 연결 항목 · 새 제안 알림 띠 · 제안 확인 화면

import { lastBackupText } from './data-section';
import { h } from './dom';
import { Game, gameInfo, gameShortLabel } from './game';
import { Decision, HelperLinkState } from './helper-link-client';
import { Proposal, applyProposal, blockedReason, changeText } from './helper-link';
import { HELPER_LINK_LABEL } from './labels';
import { GameReplay } from './replay';

export interface HelperLinkActions {
  /** 주소가 잘못됐으면 까닭을 돌려준다. */
  connect: (url: string, code: string) => string | null;
  disconnect: () => void;
  syncNow: () => void;
  open: () => void;
  close: () => void;
  decide: (proposal: Proposal, decision: Decision) => void;
}

export interface HelperLinkView {
  readonly state: HelperLinkState;
  readonly busy: boolean;
  readonly actions: HelperLinkActions;
}

function statusText(view: HelperLinkView): string {
  if (view.busy) return '주고받는 중…';
  if (view.state.lastError) return `연결하지 못했어요: ${view.state.lastError}`;
  const last = view.state.lastSyncAt === null ? '아직 연결한 적이 없어요' : lastBackupText(view.state.lastSyncAt).replace('마지막 백업', '마지막 확인');
  return `${last} · 기다리는 제안 ${view.state.proposals.length}개`;
}

function connectForm(actions: HelperLinkActions): HTMLElement {
  const input = (id: string, type: string, placeholder: string): HTMLInputElement =>
    h('input', { attrs: { id, type, placeholder, autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false' } });
  const url = input('helper-link-url', 'url', 'https://script.google.com/macros/s/…/exec');
  const code = input('helper-link-code', 'password', '연결 코드');
  const error = h('p', { className: 'form-error', attrs: { role: 'alert' } });
  return h('div', { className: 'helper-link-form' }, [
    h('label', { text: '저장소 주소', attrs: { for: 'helper-link-url' } }),
    url,
    h('label', { text: '연결 코드', attrs: { for: 'helper-link-code' } }),
    code,
    error,
    h('button', {
      className: 'secondary',
      text: HELPER_LINK_LABEL.connect,
      onClick: () => {
        error.textContent = actions.connect(url.value, code.value) ?? '';
      },
    }),
  ]);
}

/** 설정 맨 아래에 접어 둔다. 대부분의 사용자는 쓰지 않는 기능이다. */
export function helperLinkSection(view: HelperLinkView): HTMLElement {
  const { state, busy, actions } = view;
  const details = h('details', { className: 'settings-item helper-link' }, [
    h('summary', { text: HELPER_LINK_LABEL.title }),
    h('p', {
      className: 'help',
      text: '경기 영상을 보고 기록을 검토해 주는 도우미가 있을 때만 씁니다. 연결하면 이 휴대폰의 모든 경기 기록이 내가 만든 구글 시트로 올라가고, 도우미의 "수정 제안"이 여기로 옵니다. 제안은 "반영"을 눌러야 기록에 들어갑니다.',
    }),
    ...(state.link
      ? [
          h('p', { className: 'help', text: statusText(view), attrs: { role: 'status' } }),
          state.proposals.length > 0 ? h('button', { className: 'primary', text: HELPER_LINK_LABEL.open, onClick: actions.open }) : null,
          h('div', { className: 'confirm-buttons' }, [
            h('button', { className: 'secondary', text: HELPER_LINK_LABEL.now, disabled: busy, onClick: actions.syncNow }),
            h('button', { className: 'secondary', text: HELPER_LINK_LABEL.disconnect, onClick: actions.disconnect }),
          ]),
        ]
      : [connectForm(actions)]),
  ]);
  details.open = state.link !== null;
  return details;
}

export function proposalBanner(count: number, onOpen: () => void): HTMLElement {
  return h('section', { className: 'backup-banner proposal-banner', attrs: { role: 'status', 'aria-label': `수정 제안 ${count}개` } }, [
    h('p', {}, [h('strong', { text: `수정 제안 ${count}개` }), h('small', { text: ' · 확인해 주세요' })]),
    h('button', { className: 'primary backup-now compact', text: HELPER_LINK_LABEL.open, onClick: onOpen }),
  ]);
}

export interface ProposalTools {
  readonly games: readonly Game[];
  replayOf: (game: Game) => GameReplay;
  /** 경기에서 아이가 한 것 요약 (투수·타자·수비 계산은 각 폴더에 있다) */
  summary: (games: readonly Game[]) => string[];
}

function textList(className: string, lines: readonly string[]): HTMLElement {
  return h('ul', { className }, lines.map((text) => h('li', { text })));
}

/** 반영하면 아이 기록이 어떻게 되는지. 바뀌지 않으면 그렇다고 알린다. */
function editEffect(before: Game, after: Game, tools: ProposalTools): string {
  const was = tools.summary([before]);
  const will = tools.summary([after]);
  const gone = was.filter((line) => !will.includes(line)).join(' / ');
  const come = will.filter((line) => !was.includes(line)).join(' / ');
  return gone === come ? '반영해도 아이 기록 요약은 그대로예요.' : `반영하면: ${gone || '없음'} → ${come || '없음'}`;
}

function proposalCard(proposal: Proposal, tools: ProposalTools, onDecide: HelperLinkActions['decide']): HTMLElement {
  const blocked = blockedReason(proposal, tools.games);
  const body: (HTMLElement | null)[] = [];
  if (proposal.kind === 'newGame') {
    const { game } = proposal;
    const sameDay = tools.games.filter((g) => g.id !== game.id && gameInfo(g).date === gameInfo(game).date);
    body.push(h('h3', { text: `새 경기 · ${gameShortLabel(game)}` }), textList('proposal-changes', tools.summary([game])));
    if (sameDay.length > 0) body.push(h('p', { className: 'proposal-warning', text: `같은 날짜의 경기가 이미 있어요: ${sameDay.map(gameShortLabel).join(', ')}. 같은 경기면 반영하지 마세요. 두 번 세게 됩니다.` }));
  } else {
    const game = tools.games.find((g) => g.id === proposal.gameId);
    body.push(h('h3', { text: `기록 고치기 · ${game ? gameShortLabel(game) : '없는 경기'}` }));
    if (game) {
      const replay = tools.replayOf(game);
      if (blocked === null) {
        const after = applyProposal(proposal, tools.games).find((g) => g.id === game.id) ?? game;
        body.push(textList('proposal-changes', proposal.changes.map((c) => changeText(c, replay))), h('p', { className: 'help', text: editEffect(game, after, tools) }));
      }
    }
  }
  return h('article', { className: 'proposal-card' }, [
    ...body,
    proposal.note ? h('p', { className: 'help', text: `까닭: ${proposal.note}` }) : null,
    proposal.checks.length > 0 ? h('div', { className: 'proposal-warning' }, [h('strong', { text: `확인 필요 ${proposal.checks.length}개` }), textList('', proposal.checks)]) : null,
    blocked ? h('p', { className: 'proposal-warning', text: `반영할 수 없어요: ${blocked}` }) : null,
    h('div', { className: 'confirm-buttons' }, [
      h('button', { className: 'secondary', text: HELPER_LINK_LABEL.reject, onClick: () => onDecide(proposal, 'rejected') }),
      blocked ? null : h('button', { className: 'primary', text: HELPER_LINK_LABEL.accept, onClick: () => onDecide(proposal, 'accepted') }),
    ]),
  ]);
}

export function proposalsView(proposals: readonly Proposal[], tools: ProposalTools, actions: HelperLinkActions): HTMLElement {
  return h('section', { className: 'records' }, [
    h('button', { className: 'link-button back-button', text: '← 돌아가기', onClick: actions.close }),
    h('h2', { text: '수정 제안' }),
    h('p', { className: 'help', text: '"반영"을 누르면 기록에 들어가요. 고친 공은 경기 결과의 이닝별 기록에서 다시 바꿀 수 있고, 새로 들어온 경기는 경기 목록에서 지울 수 있어요.' }),
    proposals.length === 0 ? h('p', { className: 'empty', text: '기다리는 제안이 없습니다.' }) : null,
    ...proposals.map((p) => proposalCard(p, tools, actions.decide)),
  ]);
}
