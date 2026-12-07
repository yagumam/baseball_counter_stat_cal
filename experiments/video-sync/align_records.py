"""2단계: 1단계 투구 후보와 앱 기록(pitches.csv)을 순서대로 짝지어 시각을 맞춘다.

생각의 바탕
- 앱 기록 시각(created_at)은 '공을 던진 뒤 버튼을 누른 시각'이라 투구보다 늦다.
  기록 시각 - 영상 속 투구 시각 = 시계 차이(두 휴대폰) + 누르기까지 걸린 시간 = '늦음(lag)'.
- 늦음은 공마다 다르지만 대부분은 비슷하고(바로 누름), 가끔 길다(타구 기록 창을 쓸 때).
- 앱 기록은 공의 개수와 순서를 정확히 안다. 그래서
  ① 좁은 폭(몇 초)의 늦음 범위를 옮겨 가며, 그 안에 후보가 있는 기록 수가 가장 많은 곳(늘 늦는 만큼)을 찾는다.
     투구 간격(10~30초)보다 좁아야 한 칸 밀린 맞춤과 구별된다.
  ② 그보다 조금 짧은 ~ 많이 긴 범위 안에서, 기록 순서와 후보 순서가 엇갈리지 않게 가장 많이 짝짓는다
     (순서 정렬, 동적 계획법). 짝 수가 같으면 늘 늦는 만큼에 가까운 쪽을 고른다.
- 시계 차이와 누르기까지 걸린 시간은 이 방법만으로는 나눌 수 없다. 둘을 합친 '늦음'만 나온다.
  (두 휴대폰 시계가 자동 시간이면 시계 차이는 보통 1초 안이라, 늦음 ≈ 누르기까지 걸린 시간)

사용법:
  python align_records.py candidates.csv pitches.csv --videos videos.csv [--game-id ID] -o matches.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from dataclasses import dataclass

import numpy as np

import media

DEFAULT_CORE_WIDTH_S = 4.0  # 바로 누를 때 늦음이 흔들리는 폭. 투구 간격보다 좁게
DEFAULT_LAG_SPREAD_S = 20.0  # 늘 늦는 만큼보다 더 늦을 수 있는 시간 (타구 기록 창까지 고려)
EARLY_MARGIN_S = 2.0  # 늘 늦는 만큼보다 이만큼 빨리 누른 것도 받아 준다
DEFAULT_SEARCH_S = 600.0  # 시계 차이를 ±10분까지 찾아본다
SEARCH_STEP_S = 0.2
LAG_PENALTY_MAX = 0.2  # 짝 개수(1점씩)가 늘 우선이 되도록 1보다 충분히 작게
# 짝의 소리가 다른 짝들보다 이만큼 작으면 '공 돌려주기 소리 같은 가짜일 수 있음'으로 표시
WEAK_SCORE_RATIO = 0.6
# 가장 좋은 기준과 폭 이상 떨어진 다른 기준이 거의 같은 수로 맞으면 '헷갈림'으로 알린다
AMBIGUOUS_RATIO = 0.8

STATUS_MATCHED = '맞춤'
STATUS_MISSED = '놓침'  # 영상이 찍히던 때인데 짝을 못 찾음
STATUS_OUTSIDE = '영상 밖'  # 그때 영상이 없었음


@dataclass(frozen=True)
class PitchRecord:
    row: dict  # pitches.csv 한 줄 그대로 (결과 파일에 일부 열을 옮겨 적는다)
    event_seq: int
    time_s: float  # created_at (UTC 기준 초)


@dataclass(frozen=True)
class CandidatePoint:
    video: str
    video_time_s: float
    time_s: float
    score: float


@dataclass(frozen=True)
class VideoSpan:
    video: str
    start_s: float
    end_s: float


@dataclass(frozen=True)
class LagSearch:
    base_s: float  # 좁은 늦음 범위의 시작
    covered: int  # 그 범위 안에 후보가 하나라도 있는 기록 수
    runner_up_base_s: float | None
    runner_up_covered: int


@dataclass(frozen=True)
class Alignment:
    pairs: list[tuple[int, int]]  # (기록 번호, 후보 번호)
    lag_low_s: float
    lag_high_s: float
    usual_lag_s: float  # 늘 늦는 만큼 (좁은 범위의 가운데)
    search: LagSearch


# ---------- 읽기 ----------

def read_csv(path: str) -> list[dict]:
    with open(path, newline='', encoding='utf-8') as file:
        return list(csv.DictReader(file))


def choose_game(rows: list[dict], game_id: str | None) -> str:
    games = Counter(row['game_id'] for row in rows)
    if game_id:
        if game_id not in games:
            raise ValueError(f'pitches.csv에 경기 {game_id}가 없습니다.')
        return game_id
    if len(games) == 1:
        return next(iter(games))
    dates = {row['game_id']: row.get('game_date', '') for row in rows}
    listing = '\n'.join(f'  {gid}  {dates[gid]}  공 {count}개' for gid, count in games.items())
    raise ValueError(f'pitches.csv에 경기가 여러 개입니다. --game-id로 하나를 고르세요.\n{listing}')


def load_records(path: str, game_id: str | None) -> list[PitchRecord]:
    rows = read_csv(path)
    if not rows:
        raise ValueError(f'{path}에 공 기록이 없습니다.')
    chosen = choose_game(rows, game_id)
    records = [
        PitchRecord(row=row, event_seq=int(row['event_seq']), time_s=media.to_epoch_s(media.parse_time(row['created_at'])))
        for row in rows if row['game_id'] == chosen
    ]
    # 경기 안 순서는 event_seq가 기준이다 (기록은 덧붙이기만 하므로 바뀌지 않음)
    return sorted(records, key=lambda record: record.event_seq)


def load_candidates(path: str) -> list[CandidatePoint]:
    candidates = []
    for row in read_csv(path):
        if not row['abs_time']:
            raise ValueError(f'{row["video"]}: 후보에 시각(abs_time)이 없습니다. 1단계를 --start-time과 함께 다시 돌리세요.')
        candidates.append(CandidatePoint(
            video=row['video'],
            video_time_s=float(row['video_time_s']),
            time_s=media.to_epoch_s(media.parse_time(row['abs_time'])),
            score=float(row['score']),
        ))
    return sorted(candidates, key=lambda candidate: candidate.time_s)


def load_video_spans(path: str) -> list[VideoSpan]:
    spans = []
    for row in read_csv(path):
        if not row['start_time']:
            continue
        start = media.to_epoch_s(media.parse_time(row['start_time']))
        spans.append(VideoSpan(video=row['video'], start_s=start, end_s=start + float(row['duration_s'])))
    return spans


# ---------- 계산 ----------

def search_lag_base(record_times: np.ndarray, candidate_times: np.ndarray,
                    width_s: float, search_s: float) -> LagSearch:
    """늦음 범위 [기준, 기준 + width_s] 안에 후보가 있는 기록이 가장 많은 기준을 찾는다."""
    bases = np.arange(-search_s, search_s + SEARCH_STEP_S / 2, SEARCH_STEP_S)
    # 기록 시각 t의 짝은 [t - 기준 - 폭, t - 기준] 안의 후보
    window_end = record_times[:, None] - bases[None, :]
    window_start = window_end - width_s
    found = (np.searchsorted(candidate_times, window_end, side='right')
             - np.searchsorted(candidate_times, window_start, side='left')) > 0
    covered = found.sum(axis=0)
    best = int(covered.max())
    # 같은 최고값이 이어지는 구간(고원)의 가운데를 고르면 범위가 실제 늦음들을 가운데에 품는다
    best_indices = np.flatnonzero(covered == best)
    run_end = 0
    while run_end + 1 < len(best_indices) and best_indices[run_end + 1] == best_indices[run_end] + 1:
        run_end += 1
    base = float(bases[best_indices[run_end // 2]])

    far = np.abs(bases - base) > width_s
    runner_up_base, runner_up = None, 0
    if far.any():
        far_index = np.flatnonzero(far)[int(np.argmax(covered[far]))]
        runner_up_base, runner_up = float(bases[far_index]), int(covered[far_index])
    return LagSearch(base_s=base, covered=best, runner_up_base_s=runner_up_base, runner_up_covered=runner_up)


def match_in_order(record_times: np.ndarray, candidate_times: np.ndarray,
                   lag_low_s: float, lag_high_s: float, usual_lag_s: float) -> list[tuple[int, int]]:
    """늦음이 범위 안인 짝 중에서, 순서가 엇갈리지 않게 가장 많이 짝짓는다.

    짝 수가 같으면 늦음이 usual_lag_s에 가까운 쪽을 고른다.
    dp[i][j] = 기록 앞 i개와 후보 앞 j개로 만들 수 있는 가장 좋은 점수.
    """
    record_count, candidate_count = len(record_times), len(candidate_times)
    lag = record_times[:, None] - candidate_times[None, :]
    width = max(lag_high_s - lag_low_s, 1e-9)
    allowed = (lag >= lag_low_s) & (lag <= lag_high_s)
    gain = np.where(allowed, 1.0 - LAG_PENALTY_MAX * np.abs(lag - usual_lag_s) / width, -np.inf)

    table = np.zeros((record_count + 1, candidate_count + 1))
    for i in range(1, record_count + 1):
        with_pair = np.full(candidate_count + 1, -np.inf)
        with_pair[1:] = table[i - 1, :-1] + gain[i - 1]
        table[i] = np.maximum.accumulate(np.maximum(table[i - 1], with_pair))

    pairs = []
    i, j = record_count, candidate_count
    while i > 0 and j > 0:
        if table[i, j] == table[i - 1, j]:
            i -= 1
        elif table[i, j] == table[i, j - 1]:
            j -= 1
        else:
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
    return pairs[::-1]


def align(records: list[PitchRecord], candidates: list[CandidatePoint],
          core_width_s: float = DEFAULT_CORE_WIDTH_S, spread_s: float = DEFAULT_LAG_SPREAD_S,
          search_s: float = DEFAULT_SEARCH_S) -> Alignment:
    if not records or not candidates:
        raise ValueError('기록이나 후보가 비어 있어 맞출 수 없습니다.')
    record_times = np.array([record.time_s for record in records])
    candidate_times = np.array([candidate.time_s for candidate in candidates])
    search = search_lag_base(record_times, candidate_times, core_width_s, search_s)
    usual = search.base_s + core_width_s / 2
    low, high = search.base_s - EARLY_MARGIN_S, search.base_s + spread_s
    return Alignment(pairs=match_in_order(record_times, candidate_times, low, high, usual),
                     lag_low_s=low, lag_high_s=high, usual_lag_s=usual, search=search)


def typical_lag_s(alignment: Alignment, records: list[PitchRecord], candidates: list[CandidatePoint]) -> float:
    if not alignment.pairs:
        return alignment.usual_lag_s
    return float(np.median([records[i].time_s - candidates[j].time_s for i, j in alignment.pairs]))


def record_status(record: PitchRecord, matched: bool, spans: list[VideoSpan], lag_s: float) -> str:
    """짝이 없으면, 그 공을 던졌을 때(기록 시각 - 보통 늦음) 영상이 있었는지로 놓침/영상 밖을 나눈다."""
    if matched:
        return STATUS_MATCHED
    if not spans:
        return STATUS_MISSED
    thrown_at = record.time_s - lag_s
    return STATUS_MISSED if any(span.start_s <= thrown_at <= span.end_s for span in spans) else STATUS_OUTSIDE


# ---------- 결과 ----------

COPIED_COLUMNS = ['event_seq', 'pitch_id', 'inning', 'half', 'pa_seq', 'pitch_seq',
                  'balls_before', 'strikes_before', 'pitch_result', 'created_at']
MATCH_COLUMNS = COPIED_COLUMNS + ['status', 'video', 'video_time_s', 'pitch_time', 'lag_s', 'score', 'check']
CHECK_MARK = '확인'


def match_rows(records, candidates, alignment, spans) -> list[dict]:
    lag_s = typical_lag_s(alignment, records, candidates)
    paired = dict(alignment.pairs)
    matched_scores = [candidates[j].score for _, j in alignment.pairs]
    weak_score = WEAK_SCORE_RATIO * float(np.median(matched_scores)) if matched_scores else 0.0
    rows = []
    for index, record in enumerate(records):
        row = {column: record.row.get(column, '') for column in COPIED_COLUMNS}
        candidate = candidates[paired[index]] if index in paired else None
        row['status'] = record_status(record, candidate is not None, spans, lag_s)
        if candidate:
            row.update({
                'video': candidate.video,
                'video_time_s': f'{candidate.video_time_s:.2f}',
                'pitch_time': media.format_time(media.from_epoch_s(candidate.time_s)),
                'lag_s': f'{record.time_s - candidate.time_s:.2f}',
                'score': f'{candidate.score:.1f}',
                'check': CHECK_MARK if candidate.score < weak_score else '',
            })
        else:
            row.update({'video': '', 'video_time_s': '', 'pitch_time': '', 'lag_s': '', 'score': '', 'check': ''})
        rows.append(row)
    return rows


def summary_lines(rows: list[dict], alignment: Alignment, candidate_count: int) -> list[str]:
    statuses = Counter(row['status'] for row in rows)
    in_video = statuses[STATUS_MATCHED] + statuses[STATUS_MISSED]
    lags = np.array([float(row['lag_s']) for row in rows if row['status'] == STATUS_MATCHED])
    rate = f'{statuses[STATUS_MATCHED] / in_video:.0%}' if in_video else '-'
    lines = [
        f'공 기록 {len(rows)}개 중 영상이 있던 공 {in_video}개, 그중 짝 찾음 {statuses[STATUS_MATCHED]}개 ({rate})',
        f'  그중 소리가 약해 영상으로 확인할 것(check=확인) {sum(row["check"] == CHECK_MARK for row in rows)}개',
        f'  놓침 {statuses[STATUS_MISSED]}개, 영상 밖 {statuses[STATUS_OUTSIDE]}개, 짝 없는 후보 {candidate_count - len(alignment.pairs)}개',
        f'늘 늦는 만큼 약 {alignment.usual_lag_s:.1f}초, 짝으로 받아 준 늦음 범위 {alignment.lag_low_s:.1f} ~ {alignment.lag_high_s:.1f}초',
    ]
    if lags.size:
        lines.append(
            f'늦음(기록 시각 - 투구 시각): 중앙값 {np.median(lags):.1f}초, '
            f'가장 짧음 {lags.min():.1f}초, 90% {np.percentile(lags, 90):.1f}초, 가장 김 {lags.max():.1f}초'
        )
        lines.append('  (시계 차이 + 버튼을 누르기까지 걸린 시간. 두 휴대폰이 자동 시간이면 거의 누르기까지 걸린 시간)')
    search = alignment.search
    if search.runner_up_base_s is not None and search.covered and search.runner_up_covered >= AMBIGUOUS_RATIO * search.covered:
        lines.append(
            f'주의: 늦음 {search.runner_up_base_s:.1f}초부터로 맞춰도 {search.runner_up_covered}개가 맞습니다 '
            f'(지금 {search.covered}개). 투구 간격이 규칙적이면 한 칸 밀려 맞을 수 있으니 영상으로 몇 개 확인하세요.'
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='2단계: 투구 후보와 앱 공 기록을 순서대로 짝지어 시각을 맞춘다.')
    parser.add_argument('candidates', help='1단계 결과 (candidates.csv)')
    parser.add_argument('pitches', help='앱에서 내려받은 분석용 공 표 (pitches.csv)')
    parser.add_argument('--videos', help='1단계가 만든 영상 목록 (videos.csv). 있으면 놓침/영상 밖을 나눈다.')
    parser.add_argument('--game-id', help='pitches.csv에 경기가 여러 개면 고른다')
    parser.add_argument('-o', '--out', default='matches.csv', help='결과 CSV (기본 matches.csv)')
    parser.add_argument('--core-width', type=float, default=DEFAULT_CORE_WIDTH_S,
                        help=f'바로 누를 때 늦음이 흔들리는 폭(초, 기본 {DEFAULT_CORE_WIDTH_S}). 투구 간격보다 좁게')
    parser.add_argument('--lag-spread', type=float, default=DEFAULT_LAG_SPREAD_S,
                        help=f'늘 늦는 만큼보다 더 늦게 누를 수 있는 시간(초, 기본 {DEFAULT_LAG_SPREAD_S})')
    parser.add_argument('--search', type=float, default=DEFAULT_SEARCH_S,
                        help=f'두 휴대폰 시계 차이를 ±몇 초까지 찾을지 (기본 {DEFAULT_SEARCH_S})')
    args = parser.parse_args(argv)

    try:
        records = load_records(args.pitches, args.game_id)
        candidates = load_candidates(args.candidates)
        spans = load_video_spans(args.videos) if args.videos else []
        alignment = align(records, candidates, args.core_width, args.lag_spread, args.search)
    except ValueError as error:
        print(f'오류: {error}', file=sys.stderr)
        return 1

    rows = match_rows(records, candidates, alignment, spans)
    with open(args.out, 'w', newline='', encoding='utf-8') as file:
        writer = csv.DictWriter(file, fieldnames=MATCH_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    for line in summary_lines(rows, alignment, len(candidates)):
        print(line)
    print(f'→ {args.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
