# record-kit — 이 리포 세션 안내서

## 1. 이 리포는 무엇인가

맥에서 대면 자리(회의, 강의, 발표, 브리핑, 대화)를 녹음하며 실시간으로 글로 옮기고(음성 인식, whisper.cpp), 회의록을 정리하고, 그 자리에서 클로드에게 물어볼 수 있게 하는 도구다. 고스티 터미널 창 하나를 칸 넷으로 나눠 쓴다.

| 칸 | 하는 일 |
|---|---|
| 왼쪽 위 — 어시스턴트 | 사용자가 회의 중 묻는 말에 답하는 클로드 코드 세션(Sonnet, effort medium). 훅이 대화 기록과 회의록을 질문 앞에 붙여 준다 |
| 왼쪽 아래 — 확인 필요 | 노트테이커가 알아듣지 못한 말 목록. 사용자가 버튼으로 답한다 |
| 오른쪽 위 — 내용 정리 | 노트테이커가 쓴 회의록(`summary.md`). 노트테이커 = 3분마다 `claude -p`(Sonnet, effort low)로 대화 기록을 회의록으로 다시 쓰는 장치 |
| 오른쪽 아래 — 대화 기록 | 실시간 음성 인식 줄과 녹음 버튼(일시정지, 끝, 다시 녹음, 보정) |

## 2. 이 리포에서 세션이 하는 일

- **쓰기**: 사용자가 "회의 시작해", "설치해줘" 등으로 도구를 쓸 때. 절차는 스킬에 있다 — `.agents/skills/meeting/SKILL.md`(회의 열고 닫기), `.agents/skills/setup/SKILL.md`(설치).
- **고치기**: 사용자가 동작이나 화면을 바꿔 달라고 할 때. 아래 지도와 사실을 참고한다.

## 3. 폴더 지도

```
src/app/                  파이썬 본체. main.py가 입구, paths.py가 모든 파일 위치
  record.py               녹음과 실시간 인식(record), 녹음기 만들기(build-recorder)
  transcribe.py, audio.py 음성 인식 호출·글 다듬기, 소리 자르기·저장
  correct.py              보정(녹음 전체 다시 인식)
  notetaker.py            노트테이커와 회의록 정보 칸
  screen.py               회의 창 칸 셋 그리기(ANSI)
  window.py               고스티 창 열기(start)·닫기(stop --close)
  background.py           배경 자료 목차
  context.py              맥락 사전(data/context/): find, pick, apply, lint. 받아쓰기·보정의 자동 교정 쌍과 노트테이커의 회의 용어(간략 설명)를 여기서 바로 뽑는다
  organizer.py            회의 뒤 정리 세션: 입력 묶기(input.md), 리포 세션 옆에 띄우기(Orca·herdr·고스티), 끝 표시, 상태,
                          기다리기(wait closed·correct·organizer: 회의를 연 세션이 백그라운드로 돌려 깨어남)
  settings.py, assistant.py, folder.py, check.py, common.py
src/recorder/             녹음기 소스(recorder.swift)와 권한 설명(Info.plist)
src/agents/assistant/     어시스턴트 지침(PROMPT.md), 실행(start-agent.sh), 설정 견본, 훅
src/agents/notetaker/     노트테이커 지침(PROMPT.md), 설정 견본, 종류별 정리 양식(templates/)
src/agents/organizer/     정리 세션 지침(PROMPT.md), 설정 견본, 실행(start-organizer.sh). 회의 뒤 draft·final을 쓰는 대화형 클로드(Opus)
.agents/skills/            스킬(.claude/skills가 이 폴더를 가리킴): meeting, setup, 정리 스킬(minutes-draft → draft, minutes-final → final)
installed/                설치가 받거나 만든 것(git 제외): 실행기 record-kit, venv, 녹음기 recorder, whisper 모델
data/context/             맥락 사전: people.yaml(조직 아래 사람), terms/*.yaml(용어, 그릇 자유 추가), ignore.yaml(비슷한 소리 잡음)
data/config/              approvals.yaml(단계별 승인 설정), user.yaml(사용자 설정: 세션이 부를 이름 `name`. 없으면 「사용자」)
data/records/             기록 폴더들. INDEX.md = 기록 목록(자동), .current = 진행 중인 기록, .pid = 돌고 있는 record
docs/CHANGELOG.md         바꾼 것 기록
```

기록 폴더 하나(`data/records/2026-12-15_1044/` = 날짜_시작시각, 시작 때 정하고 안 바뀜. 제목은 `summary.md` 머리 정보에만):

```
summary.md          회의록(맨 위 정보 칸: 제목, 종류, 날짜, 시간, 배경 자료, 보정)
transcript.md       대화 기록 완성본
outputs/            어시스턴트가 사용자 요청으로 만든 문서
.internal/          프로그램 내부용: pending/(확인 필요 답, 어시스턴트가 올린 대기), audio/(녹음 원본),
                    stt/(실시간 인식, 구간 다시 인식), versions/(보정 전 백업), logs/, state/
```

명령은 `installed/record-kit <하위 명령>`이다. 하위 명령 목록은 `installed/record-kit -h`.

## 4. 알아 두면 좋은 사실

- **녹음기를 고치면 다시 만들어야 한다.** `src/recorder/`를 고친 뒤 `installed/record-kit build-recorder`. 회의 시작·점검은 녹음기를 만들지 않고 확인만 한다(회의 직전에 만들면 허용 창과 지연이 생겨서). 다시 만들면 맥이 새 프로그램으로 보고 마이크·컴퓨터 소리 허용 창을 다시 띄울 수 있다(임시 서명일 때).
- **경로는 두 곳에 있다.** 파이썬은 `src/app/paths.py`, 훅(bash)은 `src/agents/assistant/hooks/_common.sh`. 한쪽을 바꾸면 다른 쪽도 맞춘다.
- **회의 중에 녹음기나 회의 창을 다시 띄우면 진행 중인 기록이 끊긴다.** 회의가 돌고 있는지는 `data/records/.pid`와 `installed/record-kit check`로 본다.
- **`data/records/`는 되돌릴 수 없다.** 녹음 원본(`.internal/audio/`)은 git에 넣지 않으므로 지우면 끝이다.
- **노트테이커는 `--safe-mode`로 부른다.** 없으면 사용자 전역 지침·스킬·훅이 회의록에 섞인다(2026-12-10 실측).
- **어시스턴트는 격리하되 도구는 막지 않는다**(2026-12-11 사용자 결정). 전역 설정·지침은 `--setting-sources project,local`과 설정의 `claudeMdExcludes`로 빼고, 이 리포의 스킬(meeting, setup)만 deny로 막는다(리포 안에서 열려 스킬 목록에 보여서).
- **설정은 파일로 남기지 않는다.** 설정 견본을 채운 JSON을 `claude --settings`로 넘긴다(`installed/record-kit settings assistant|notetaker`로 볼 수 있다).
- **화면 글자와 기호는 사용자가 고른 것이다.** 버튼 기호 모양이나 칸 이름을 바꿀 때는 먼저 사용자에게 묻는다.
- **시험은 `RK_RECORDS`를 임시 폴더로 두고** 한다(기록 폴더 이름에 이름이 들어가지 않아 `test-` 표시를 할 수 없다). 시험용 소리는 `record --input 소리파일`.

## 5. git

브랜치를 나눠 쓸 때는 쓰는 곳(용도)별로 나눈다. 흐름은 `main` → `<용도>/base` → `<용도>/data` 한 방향이다.

| 브랜치 | 담는 것 |
|---|---|
| `main` | 공용 프로그램: 코드, 지침, 스킬(meeting, setup, minutes-draft, minutes-final), 문서. `data/`는 빈 폴더 모양(.gitkeep)만. **데이터와 특정 조직에 맞춘 내용은 넣지 않는다** |
| `<용도>/base` | main + 그 용도에서만 쓰는 스킬·로직. 데이터는 넣지 않는다 |
| `<용도>/data` | `<용도>/base` + 그 용도의 데이터: `data/config/`, `data/context/`, 기록 폴더의 `summary.md`·`transcript.md`·`draft.md`·`final.md`·`publication/`·`outputs/`. 밖으로 올리지 않는다 |

이 나눔은 선택이다. 처음 설치할 때 setup 스킬이 나눠 쓸지와 용도 이름을 묻는다. 나누지 않으면 `main` 하나에서 쓰고, `data/`는 `.git/info/exclude`(이 맥에만 있는 git 무시 목록)로 git 밖에 둔다.

나눠 쓸 때 지킬 것은 base(그 용도의 스킬·로직)와 data(그 용도의 데이터)를 나누는 방식이고, 용도 이름은 쓰는 쪽이 정한다(예: 회사용 `work`, 개인용 `personal`). 쓰는 용도만 만들면 되고, 하나만 있어도 된다. 리포 폴더는 평소 주로 쓰는 용도의 `<용도>/data`에 둔다.

- **main·base·data 브랜치에 직접 커밋하지 않는다.** 작업 브랜치에서 커밋한 뒤 병합한다.
- **리포 폴더를 main·base로 옮기지 않는다.** 그 브랜치에 없는 data 파일이 디스크에서 사라진다(data로 돌아오면 다시 생긴다). 회의 중이면 진행 중인 기록이 깨진다. main·base 작업은 `git worktree add`로 다른 폴더에서 한다.
- **거꾸로 병합하지 않는다.** data → base, base → main은 없다. `<용도>/data`는 자기 `<용도>/base`만 병합한다(main을 바로 병합하지 않는다).
- 공용 작업: main에서 작업 브랜치(`feat/…`, `fix/…`, `docs/…`) → 커밋 → main에 `--ff-only` 병합 → 각 `<용도>/base`에 main을 `--no-ff` 병합 → 각 `<용도>/data`에 base를 `--no-ff` 병합.
- 용도 전용 작업: `<용도>/base`에서 작업 브랜치(`<용도>/feat/…`, `<용도>/docs/…`) → 커밋 → base에 병합 → data에 base를 `--no-ff` 병합.
- 데이터 작업: `<용도>/data`에서 작업 브랜치(`<용도>/record/<날짜>-…`, `<용도>/context/…`, `<용도>/config/…`) → 커밋 → data에 병합.
- 어디에 둘지: 누구나 쓰는 동작이면 main, 그 조직 방식(회의록 양식, 게시처 등)에 맞춘 것이면 base, 그 자리에서 생긴 기록·사전·설정이면 data.
- 커밋 전 `git branch --show-current`로 위치를 보고, main·base 변경에 `data/`가 섞였는지, main 변경에 특정 조직의 이름·서비스·사람이 섞였는지 본다. 예시에 실명을 쓰지 않는다.

바꾼 내용은 `docs/CHANGELOG.md`에 날짜순으로 적는다. 용도 전용 변경은 그 base의 `docs/CHANGELOG-<용도>.md`에 적는다.

## 수정 이력

| 날짜 | 변경 사항 |
|---|---|
| 2026-12-15 | 신설(record-kit 구조 개편) |
| 2026-12-15 | 배경 자료 파일 `context.py` → `background.py` |
| 2026-12-15 | 기록 폴더 이름 날짜_시작시각, 기록 목록 INDEX.md, 시험은 RK_RECORDS 임시 폴더로 |
| 2026-12-15 | 맥락 사전(context.py, data/context/) 추가 |
| 2026-12-15 | 정리 세션(organizer.py, src/agents/organizer/) 추가 |
| 2026-12-15 | organizer.py에 기다리기(wait) 추가 |
| 2026-12-15 | git 절을 실제 브랜치 정책으로 고침(없는 `.project/rules/GIT_RULE.md` 참조 삭제) |
| 2026-12-16 | hints.txt·misheard.tsv 삭제: 맥락 사전을 바로 읽음 |
| 2026-12-17 | git 절을 용도별 브랜치(`main` → `<용도>/base` → `<용도>/data`)로 고침 |
| 2026-12-17 | 특정 사람 이름 대신 「사용자」로, 부를 이름은 `data/config/user.yaml`에 |
| 2026-12-17 | 공용 정리 스킬(minutes-draft, minutes-final) 추가 |
| 2026-12-17 | 브랜치 나눔은 선택(처음 설치 때 묻기), 용도 이름은 쓰는 쪽이 정하고 쓰는 용도만 만든다고 명시, main·base 작업은 다른 폴더(worktree)에서 |
