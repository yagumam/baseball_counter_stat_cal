"""가짜 경기 영상과 공 기록을 만든다. (1·2단계가 제대로 도는지 확인하는 시험용)

진짜 영상처럼 만들기 위해 넣는 것
- 웅성거림(낮은 소리), 가끔 함성, 말소리 비슷한 낮은 음
- 투구마다 미트 소리(짧고 높은 소리). 일부는 아주 작아서 놓치게 함
- 공 돌려주기 소리(투구 몇 초 뒤 작은 미트 소리) → 1단계가 더 잡는 후보
- 영상 두 개(중간에 안 찍은 시간), 경기 처음 몇 공은 영상 밖
- 기록 시각 = 투구 시각 + 누르기까지 걸린 시간(공마다 다름) + 두 휴대폰 시계 차이

만드는 파일: clip1.mp4, clip2.mp4, pitches.csv(앱 형식 일부 열), truth.csv(1단계 정답), expected.csv(2단계 정답)

사용법:
  python make_synthetic.py 출력폴더 [--seed 1]
"""

from __future__ import annotations

import argparse
import csv
import os
import subprocess
import sys
import wave
from datetime import datetime, timedelta, timezone

import numpy as np

import media

RATE = media.AUDIO_SAMPLE_RATE
GAME_START = datetime(2026, 12, 6, 1, 0, 0, tzinfo=timezone.utc)
PITCH_COUNT = 70
PITCHES_BEFORE_VIDEO = 4  # 영상 켜기 전에 던진 공
CLOCK_OFFSET_S = 4.3  # 기록 휴대폰 시계가 촬영 휴대폰보다 빠른 정도
QUIET_PITCH_RATE = 0.08  # 소리가 거의 안 들리는 투구 비율
RETURN_THROW_RATE = 0.5  # 공 돌려주기 소리가 들리는 비율
RESULTS = ['ball', 'strike_looking', 'strike_swinging', 'foul', 'hit', 'out']


def pop_sound(rng: np.random.Generator, amplitude: float) -> np.ndarray:
    """미트 소리 비슷한 것: 아주 짧은 높은 잡음이 20 ms 안에 사라진다."""
    length = int(0.04 * RATE)
    noise = rng.normal(size=length)
    high = np.diff(noise, prepend=0.0)  # 차분 → 높은 소리만 남김
    decay = np.exp(-np.arange(length) / (0.008 * RATE))
    return amplitude * high / np.abs(high).max() * decay


def background(rng: np.random.Generator, seconds: float) -> np.ndarray:
    count = int(seconds * RATE)
    murmur = np.convolve(rng.normal(size=count), np.ones(40) / 40, mode='same') * 0.6
    hiss = rng.normal(size=count) * 0.01
    t = np.arange(count) / RATE
    talk = 0.05 * np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 0.3 * t) > 0.6)
    sound = murmur + hiss + talk
    for _ in range(int(seconds / 60)):  # 1분에 한 번쯤 함성
        start = rng.integers(0, max(count - 3 * RATE, 1))
        cheer = np.convolve(rng.normal(size=3 * RATE), np.ones(8) / 8, mode='same') * 0.3
        sound[start:start + cheer.size] += cheer[: sound[start:].size]
    return sound


def write_video(path: str, sound: np.ndarray, start: datetime) -> None:
    wav_path = path + '.wav'
    with wave.open(wav_path, 'wb') as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes((np.clip(sound, -1, 1) * 32767).astype(np.int16).tobytes())
    subprocess.run([
        'ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=green:size=160x90:rate=5',
        '-i', wav_path, '-shortest', '-c:v', 'libx264', '-c:a', 'aac',
        '-metadata', f'creation_time={media.format_time(start)}', path,
    ], check=True)
    os.remove(wav_path)


def make(out_dir: str, seed: int) -> None:
    rng = np.random.default_rng(seed)
    os.makedirs(out_dir, exist_ok=True)
    gaps = rng.uniform(12, 28, size=PITCH_COUNT)
    pitch_times = np.cumsum(gaps)  # 경기 시작부터 초

    # 영상 1: 5번째 공 직전 ~ 전체의 45%, 영상 2: 55% ~ 끝에서 3번째 공 뒤
    clip1_start = pitch_times[PITCHES_BEFORE_VIDEO] - 6
    clip1_end = pitch_times[int(PITCH_COUNT * 0.45)] + 3
    clip2_start = pitch_times[int(PITCH_COUNT * 0.55)] - 5
    clip2_end = pitch_times[PITCH_COUNT - 3] + 4
    clips = [('clip1.mp4', clip1_start, clip1_end), ('clip2.mp4', clip2_start, clip2_end)]

    truth_rows, expected = [], {}
    for name, start, end in clips:
        sound = background(rng, end - start)
        for index, pitch_at in enumerate(pitch_times):
            if not start <= pitch_at <= end - 0.1:
                continue
            quiet = rng.random() < QUIET_PITCH_RATE
            amplitude = 0.02 if quiet else rng.uniform(0.3, 0.9)
            position = int((pitch_at - start) * RATE)
            pop = pop_sound(rng, amplitude)
            sound[position:position + pop.size] += pop[: sound[position:].size]
            truth_rows.append({'video': name, 'video_time_s': f'{pitch_at - start:.2f}'})
            expected[index] = (name, pitch_at - start)
            return_at = pitch_at + rng.uniform(3, 6)
            if rng.random() < RETURN_THROW_RATE and return_at < end - 0.1:
                position = int((return_at - start) * RATE)
                pop = pop_sound(rng, rng.uniform(0.1, 0.3))
                sound[position:position + pop.size] += pop[: sound[position:].size]
        write_video(os.path.join(out_dir, name), sound, GAME_START + timedelta(seconds=float(start)))

    pitch_rows, expected_rows = [], []
    for index, pitch_at in enumerate(pitch_times):
        # 누르기까지: 보통 2~6초, 가끔 타구 기록 창을 써서 10~16초
        tap_delay = rng.uniform(10, 16) if rng.random() < 0.15 else rng.uniform(2, 6)
        recorded = GAME_START + timedelta(seconds=float(pitch_at + tap_delay + CLOCK_OFFSET_S))
        pitch_id = f'p{index + 1:03d}'
        pitch_rows.append({
            'game_id': 'synthetic-game', 'game_date': GAME_START.date().isoformat(),
            'event_seq': str(index * 2 + 3), 'pitch_id': pitch_id,
            'inning': str(1 + index // 12), 'half': 'top', 'pa_seq': str(1 + index // 4), 'pitch_seq': str(1 + index % 4),
            'balls_before': '0', 'strikes_before': '0', 'pitch_result': str(rng.choice(RESULTS)),
            'created_at': media.format_time(recorded),
        })
        video, video_time = expected.get(index, ('', None))
        expected_rows.append({'pitch_id': pitch_id, 'video': video,
                              'video_time_s': '' if video_time is None else f'{video_time:.2f}'})

    write_rows(os.path.join(out_dir, 'pitches.csv'), pitch_rows)
    write_rows(os.path.join(out_dir, 'truth.csv'), truth_rows)
    write_rows(os.path.join(out_dir, 'expected.csv'), expected_rows)


def write_rows(path: str, rows: list[dict]) -> None:
    with open(path, 'w', newline='', encoding='utf-8') as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='시험용 가짜 경기 영상·공 기록을 만든다.')
    parser.add_argument('out_dir')
    parser.add_argument('--seed', type=int, default=1)
    args = parser.parse_args(argv)
    make(args.out_dir, args.seed)
    print(f'→ {args.out_dir}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
