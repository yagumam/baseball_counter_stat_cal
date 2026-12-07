# 경기 영상 실험: 1단계(투구 찾기) · 2단계(기록과 시각 맞추기)

`TODO.md`의 "경기 영상 실험" 1·2단계를 해 보는 스크립트입니다. **앱(PWA)과는 따로** 개발자 PC에서 돌립니다.

> 영상과 기록 CSV는 아이들 개인정보입니다. 이 폴더의 `.gitignore`가 `*.mp4`·`*.csv`·`data/`를 막아 두었으니, 실제 파일은 `data/` 아래에 두세요.

## 준비
- Python 3.10 이상, `pip install -r requirements.txt` (numpy만 씀)
- `ffmpeg`·`ffprobe` (영상에서 소리와 촬영 시각을 꺼냄)
- 앱 → 설정 → 데이터 관리 → 분석용 내려받기에서 받은 **`pitches.csv`**
- 그 경기 영상 (여러 개로 끊어 찍었어도 됨). Immich에 올렸다면 원본을 내려받아 쓰면 됩니다. 원본이어야 촬영 시각 태그가 남아 있습니다.

## 1단계: 투구 후보 찾기
```bash
python detect_pitches.py data/IMG_0001.mov data/IMG_0002.mov -o data/candidates.csv --videos-out data/videos.csv
```
- 미트 소리·타격음처럼 **짧고 높은 소리가 갑자기 튀는 순간**을 찾습니다. 학습은 하지 않습니다.
- `candidates.csv`: `video`, `video_time_s`(영상 안 초), `abs_time`(실제 시각, UTC), `score`(평소 소음보다 몇 배 튀었나)
- `videos.csv`: 영상마다 시작 시각과 길이. 2단계에서 "그때 영상이 없었던 공"을 가려냅니다.
- 조절할 수 있는 값
  - `--threshold`(기본 8): 낮추면 더 많이 잡고(가짜도 늘어남), 높이면 덜 잡습니다. 1단계는 **덜 놓치는 쪽**이 낫습니다. 가짜는 2단계에서 걸러집니다.
  - `--start-time 2026-12-06T01:23:45Z`: 영상에 촬영 시각이 없거나 틀렸을 때 (영상이 하나일 때만)
  - `--time-tag-is-end`: 촬영 시각 태그가 녹화 **끝** 시각으로 적히는 휴대폰일 때

### 1단계 채점 (한 경기만 손으로)
동영상 플레이어에서 공이 미트에 들어가거나 맞은 순간을 적어 `truth.csv`(열: `video,video_time_s`, 파일 이름만 써도 됨)를 만든 뒤:
```bash
python evaluate_detection.py data/candidates.csv data/truth.csv
```
"찾은 비율"(정답 중 찾은 것)과 "정확한 비율"(후보 중 진짜)을 보여 주고, 놓친 투구와 더 잡은 소리를 초 단위로 알려 줍니다.

## 2단계: 앱 기록과 순서대로 짝짓기
```bash
python align_records.py data/candidates.csv data/pitches.csv --videos data/videos.csv -o data/matches.csv
```
`pitches.csv`에 경기가 여러 개면 `--game-id`로 하나를 고릅니다. 안 고르면 경기 목록을 보여 줍니다.

### 어떻게 맞추나
- **늦음** = 기록 시각(`created_at`, 버튼을 누른 때) − 영상 속 투구 시각 = 두 휴대폰 시계 차이 + 누르기까지 걸린 시간
- ① 폭이 좁은(`--core-width`, 기본 4초) 늦음 범위를 ±10분(`--search`) 안에서 옮겨 보며, 그 범위에 후보가 있는 기록이 가장 많은 곳을 찾습니다. 그곳이 **늘 늦는 만큼**입니다. 이 폭이 투구 간격(10~30초)보다 좁아야 한 칸 밀린 맞춤과 구별됩니다.
- ② "늘 늦는 만큼 − 2초 ~ + 20초"(`--lag-spread`) 안에서, **기록 순서와 후보 순서가 엇갈리지 않게** 가장 많이 짝짓습니다(동적 계획법). 짝 수가 같으면 늘 늦는 만큼에 가까운 쪽을 고릅니다.
- 시계 차이와 누르기까지 걸린 시간은 이것만으로는 나눌 수 없습니다. 둘을 나누려면 경기 전에 기록 휴대폰 화면의 시계를 촬영 휴대폰으로 한 번 찍어 두세요.

### 결과 `matches.csv` (공 기록 하나당 한 줄)
| 열 | 뜻 |
| --- | --- |
| `event_seq` ~ `created_at` | `pitches.csv`에서 옮긴 값 (이닝·타석·카운트·결과) |
| `status` | `맞춤` / `놓침`(영상은 있었는데 짝 없음) / `영상 밖`(그때 영상이 없음) |
| `video`, `video_time_s` | 짝지은 투구가 있는 영상과 영상 안 초 → 3단계(자르기)에서 씀 |
| `pitch_time` | 투구 실제 시각 (UTC) |
| `lag_s` | 그 공의 늦음 (초) |
| `score` | 짝지은 소리의 세기 |
| `check` | `확인`: 다른 짝보다 소리가 많이 약함. 진짜 투구 소리를 놓치고 공 돌려주기 소리와 짝지어졌을 수 있으니 영상으로 확인 |

화면에는 짝을 찾은 비율, 늦음의 중앙값·90%·최대가 나옵니다. 이것이 TODO의 "확인할 것"(기록이 투구보다 몇 초 늦나)의 답입니다. 다른 늦음으로도 거의 똑같이 맞으면 "주의"를 띄웁니다.

## 시험용 가짜 경기
진짜 영상 없이 흐름을 확인할 때 씁니다. 웅성거림·함성·공 돌려주기 소리·작은 투구 소리·영상 두 개·시계 차이 4.3초를 넣은 70구 경기를 만듭니다.
```bash
python make_synthetic.py /tmp/syn
python detect_pitches.py /tmp/syn/clip1.mp4 /tmp/syn/clip2.mp4 -o /tmp/syn/candidates.csv --videos-out /tmp/syn/videos.csv
python evaluate_detection.py /tmp/syn/candidates.csv /tmp/syn/truth.csv
python align_records.py /tmp/syn/candidates.csv /tmp/syn/pitches.csv --videos /tmp/syn/videos.csv -o /tmp/syn/matches.csv
```
`expected.csv`에 2단계 정답(공마다 영상·초)이 있습니다.

## 테스트
```bash
python -m unittest -v
```
가짜 경기 전체 흐름(ffmpeg 있을 때)을 포함해, 영상 안 공의 90% 이상을 바르게 짝짓고 틀린 짝은 모두 `확인`으로 표시되는지 검사합니다.

## 아직 안 한 것 / 한계
- 소리만 봅니다. 바람·응원 도구·옆 경기장 소리가 크면 가짜 후보가 늘어납니다. 그때는 투수 동작(영상 움직임)을 더하는 것을 검토합니다.
- 기록 순서와 실제 순서가 다른 경우(지난 공을 나중에 고쳐 넣음 등)는 짝이 어긋날 수 있습니다. `edited` 공은 시각이 원래 기록 시각이라 괜찮습니다.
- Immich에서 자동으로 영상을 가져오는 부분과 3단계(공마다 자르기)는 아직 없습니다.
