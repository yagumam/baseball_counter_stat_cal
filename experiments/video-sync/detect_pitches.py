"""1단계: 영상 소리로 '투구 후보 시각'을 찾는다. (학습 없음)

포수 미트에 공이 꽂히는 소리와 방망이 타격음은 아주 짧고 높은 소리다.
그래서 높은 주파수 대역에서 소리가 갑자기 커지는 순간(스펙트럼 변화량, spectral flux)을 찾고,
주변 소음보다 충분히 튀는 지점만 후보로 남긴다.

후보는 놓치거나(조용한 투구) 더 잡을 수 있다(공 돌려주기, 박수, 응원 도구).
2단계에서 앱 기록의 공 순서와 맞추며 걸러지므로, 여기서는 '덜 놓치는 쪽'으로 둔다.

사용법:
  python detect_pitches.py 영상1.mp4 영상2.mp4 -o candidates.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass
from datetime import timedelta

import numpy as np

import media

FRAME_SIZE = 512  # 32 ms: 미트 소리 한 번이 들어가는 길이
HOP_SIZE = 160  # 10 ms 간격으로 본다 → 후보 시각의 정밀도
FRAMES_PER_SECOND = media.AUDIO_SAMPLE_RATE / HOP_SIZE
# 미트 소리·타격음은 1.5~6 kHz에 힘이 몰리고, 함성·바람·말소리는 대부분 그 아래라서 이 대역만 본다.
BAND_LOW_HZ = 1500
BAND_HIGH_HZ = 6000
CHUNK_SECONDS = 60  # 긴 영상도 메모리를 적게 쓰도록 나눠서 계산
NOISE_WINDOW_S = 30.0  # 이 길이의 주변 소리를 '평소 소음'으로 본다
NOISE_STEP_S = 5.0
MAD_TO_STD = 1.4826  # 정규분포에서 중앙 절대 편차(MAD)를 표준편차로 바꾸는 상수
PEAK_HALF_WIDTH_S = 0.05

DEFAULT_THRESHOLD = 8.0  # 평소 소음보다 '표준편차 몇 배' 튀어야 후보로 보는지
DEFAULT_MIN_GAP_S = 2.5  # 한 투구의 메아리·연속 소리를 한 번으로 묶는 간격


@dataclass(frozen=True)
class Candidate:
    video_time_s: float
    score: float  # 평소 소음보다 몇 배 튀었는지 (클수록 확실)


def band_spectral_flux(samples: np.ndarray) -> np.ndarray:
    """10 ms마다 '높은 소리가 직전보다 얼마나 커졌는지' 값을 돌려준다."""
    if samples.size < FRAME_SIZE:
        return np.zeros(0, dtype=np.float32)
    window = np.hanning(FRAME_SIZE).astype(np.float32)
    frequencies = np.fft.rfftfreq(FRAME_SIZE, d=1.0 / media.AUDIO_SAMPLE_RATE)
    band = (frequencies >= BAND_LOW_HZ) & (frequencies <= BAND_HIGH_HZ)
    frame_count = 1 + (samples.size - FRAME_SIZE) // HOP_SIZE
    frames_per_chunk = int(CHUNK_SECONDS * FRAMES_PER_SECOND)
    log_spectra = []
    for first in range(0, frame_count, frames_per_chunk):
        last = min(first + frames_per_chunk, frame_count)
        starts = np.arange(first, last) * HOP_SIZE
        frames = samples[starts[:, None] + np.arange(FRAME_SIZE)[None, :]] * window
        magnitude = np.abs(np.fft.rfft(frames, axis=1))[:, band]
        log_spectra.append(np.log1p(magnitude * 100.0))
    log_spectrum = np.concatenate(log_spectra)
    rise = np.diff(log_spectrum, axis=0, prepend=log_spectrum[:1])
    return np.maximum(rise, 0.0).sum(axis=1)


def noise_level(flux: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """프레임마다 주변 30초의 '평소 소음' 중앙값과 흔들림(표준편차 추정)."""
    window = int(NOISE_WINDOW_S * FRAMES_PER_SECOND)
    step = int(NOISE_STEP_S * FRAMES_PER_SECOND)
    centers, medians, spreads = [], [], []
    for center in range(0, max(flux.size, 1), step):
        part = flux[max(0, center - window // 2): center + window // 2]
        median = float(np.median(part))
        spread = float(np.median(np.abs(part - median))) * MAD_TO_STD
        centers.append(center)
        medians.append(median)
        spreads.append(spread)
    positions = np.arange(flux.size)
    median_line = np.interp(positions, centers, medians)
    spread_line = np.interp(positions, centers, spreads)
    # 완전히 조용한 구간에서 0으로 나누지 않도록 아주 작은 흔들림을 깔아 둔다
    floor = max(float(np.median(spread_line)) * 0.1, 1e-6)
    return median_line, np.maximum(spread_line, floor)


def pick_peaks(scores: np.ndarray, threshold: float, min_gap_s: float) -> list[Candidate]:
    """threshold 이상 튄 지점 중, min_gap_s 안에서는 가장 큰 것 하나만 남긴다."""
    half = int(PEAK_HALF_WIDTH_S * FRAMES_PER_SECOND)
    above = np.flatnonzero(scores >= threshold)
    local_peaks = [i for i in above if scores[i] == scores[max(0, i - half): i + half + 1].max()]
    kept: list[int] = []
    min_gap = min_gap_s * FRAMES_PER_SECOND
    for index in sorted(local_peaks, key=lambda i: scores[i], reverse=True):
        if all(abs(index - other) >= min_gap for other in kept):
            kept.append(index)
    return [Candidate(video_time_s=i / FRAMES_PER_SECOND, score=float(scores[i])) for i in sorted(kept)]


def detect_pitch_candidates(
    samples: np.ndarray,
    threshold: float = DEFAULT_THRESHOLD,
    min_gap_s: float = DEFAULT_MIN_GAP_S,
) -> list[Candidate]:
    flux = band_spectral_flux(samples)
    if flux.size == 0:
        return []
    median_line, spread_line = noise_level(flux)
    scores = (flux - median_line) / spread_line
    return pick_peaks(scores, threshold, min_gap_s)


CANDIDATE_COLUMNS = ['video', 'video_time_s', 'abs_time', 'score']
# 2단계가 '영상이 찍힌 시간대'를 알아야, 영상 밖에서 던진 공을 '놓침'으로 세지 않는다
VIDEO_COLUMNS = ['video', 'start_time', 'duration_s']


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='1단계: 영상 소리로 투구 후보 시각을 찾는다.')
    parser.add_argument('videos', nargs='+', help='경기 영상 파일들')
    parser.add_argument('-o', '--out', default='candidates.csv', help='후보를 적을 CSV (기본 candidates.csv)')
    parser.add_argument('--videos-out', default='videos.csv', help='영상마다 시작 시각·길이를 적을 CSV (기본 videos.csv)')
    parser.add_argument('--threshold', type=float, default=DEFAULT_THRESHOLD,
                        help=f'평소 소음보다 몇 배 튀어야 후보인지 (기본 {DEFAULT_THRESHOLD}, 낮추면 더 많이 잡음)')
    parser.add_argument('--min-gap', type=float, default=DEFAULT_MIN_GAP_S,
                        help=f'이 초 안의 소리는 하나로 묶음 (기본 {DEFAULT_MIN_GAP_S})')
    parser.add_argument('--start-time',
                        help='영상 첫 장면의 시각(ISO 8601, 예: 2026-12-06T01:23:45Z). 영상이 하나일 때만. '
                             '없으면 영상에 적힌 촬영 시각을 쓴다.')
    parser.add_argument('--time-tag-is-end', action='store_true',
                        help='이 휴대폰은 촬영 시각 태그가 녹화 "끝" 시각이다 (영상 길이만큼 당김)')
    args = parser.parse_args(argv)

    if args.start_time and len(args.videos) != 1:
        parser.error('--start-time은 영상이 하나일 때만 쓸 수 있습니다.')

    rows = []
    video_rows = []
    for video in args.videos:
        info = media.probe(video)
        start = media.parse_time(args.start_time) if args.start_time else media.video_start_time(info, args.time_tag_is_end)
        if start is None:
            print(f'경고: {video}에 촬영 시각이 없습니다. abs_time을 비워 둡니다 (2단계에 쓰려면 --start-time).', file=sys.stderr)
        candidates = detect_pitch_candidates(media.read_audio(video), args.threshold, args.min_gap)
        duration = media.video_duration_s(info)
        start_text = media.format_time(start) if start else '없음'
        video_rows.append({'video': video, 'start_time': start_text if start else '', 'duration_s': f'{duration:.2f}'})
        print(f'{video}: 길이 {duration:.0f}초, 시작 {start_text}, 후보 {len(candidates)}개')
        for candidate in candidates:
            abs_time = media.format_time(start + timedelta(seconds=candidate.video_time_s)) if start else ''
            rows.append({
                'video': video,
                'video_time_s': f'{candidate.video_time_s:.2f}',
                'abs_time': abs_time,
                'score': f'{candidate.score:.1f}',
            })

    with open(args.out, 'w', newline='', encoding='utf-8') as file:
        writer = csv.DictWriter(file, fieldnames=CANDIDATE_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    with open(args.videos_out, 'w', newline='', encoding='utf-8') as file:
        writer = csv.DictWriter(file, fieldnames=VIDEO_COLUMNS)
        writer.writeheader()
        writer.writerows(video_rows)
    print(f'→ {args.out} ({len(rows)}개), {args.videos_out} (영상 {len(video_rows)}개)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
