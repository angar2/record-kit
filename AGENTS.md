# record-kit — 이 리포 세션 안내서

## 1. 이 리포는 무엇인가

맥에서 대면 자리(회의, 강의, 발표, 브리핑, 대화)를 녹음하며 실시간으로 글로 옮기고(음성 인식, whisper.cpp), 회의록을 정리하고, 그 자리에서 클로드에게 물어볼 수 있게 하는 도구다. 고스티 터미널 창 하나를 칸 넷으로 나눠 쓴다.

| 칸 | 하는 일 |
|---|---|
| 왼쪽 위 — 어시스턴트 | 지크가 회의 중 묻는 말에 답하는 클로드 코드 세션(Sonnet, effort medium). 훅이 대화 기록과 회의록을 질문 앞에 붙여 준다 |
| 왼쪽 아래 — 확인 필요 | 노트테이커가 알아듣지 못한 말 목록. 지크가 버튼으로 답한다 |
| 오른쪽 위 — 내용 정리 | 노트테이커가 쓴 회의록(`summary.md`). 노트테이커 = 3분마다 `claude -p`(Sonnet, effort low)로 대화 기록을 회의록으로 다시 쓰는 장치 |
| 오른쪽 아래 — 대화 기록 | 실시간 음성 인식 줄과 녹음 버튼(일시정지, 끝, 다시 녹음, 보정) |

## 2. 이 리포에서 세션이 하는 일

- **쓰기**: 지크가 "회의 시작해", "설치해줘" 등으로 도구를 쓸 때. 절차는 스킬에 있다 — `.agents/skills/meeting/SKILL.md`(회의 열고 닫기), `.agents/skills/setup/SKILL.md`(설치).
- **고치기**: 지크가 동작이나 화면을 바꿔 달라고 할 때. 아래 지도와 사실을 참고한다.

## 3. 폴더 지도

```
src/app/                  파이썬 본체. main.py가 입구, paths.py가 모든 파일 위치
  record.py               녹음과 실시간 인식(record), 녹음기 만들기(build-recorder)
  transcribe.py, audio.py 음성 인식 호출·글 다듬기, 소리 자르기·저장
  correct.py              보정(녹음 전체 다시 인식)
  notetaker.py            노트테이커와 회의록 정보 칸
  screen.py               회의 창 칸 셋 그리기(ANSI)
  window.py               고스티 창 열기(start)·닫기(stop --close)
  context.py              배경 자료 목차
  settings.py, assistant.py, folder.py, check.py, common.py
src/recorder/             녹음기 소스(recorder.swift)와 권한 설명(Info.plist)
src/agents/assistant/     어시스턴트 지침(PROMPT.md), 실행(start-agent.sh), 설정 견본, 훅
src/agents/notetaker/     노트테이커 지침(PROMPT.md), 설정 견본, 종류별 정리 양식(templates/)
installed/                설치가 받거나 만든 것(git 제외): 실행기 record-kit, venv, 녹음기 recorder, whisper 모델
data/config/              hints.txt(인식 힌트 용어), misheard.tsv(잘못 들은 말 자동 교정표)
data/records/             기록 폴더들. .current = 진행 중인 기록, .pid = 돌고 있는 record
docs/CHANGELOG.md         바꾼 것 기록
```

기록 폴더 하나(`data/records/2026-12-15-이름/`):

```
summary.md          회의록(맨 위 정보 칸: 제목, 종류, 날짜, 시간, 배경 자료, 보정)
transcript.md       대화 기록 완성본
outputs/            어시스턴트가 지크 요청으로 만든 문서
.internal/          프로그램 내부용: pending/(확인 필요 답, 어시스턴트가 올린 대기), audio/(녹음 원본),
                    stt/(실시간 인식, 구간 다시 인식), versions/(보정 전 백업), logs/, state/
```

명령은 `installed/record-kit <하위 명령>`이다. 하위 명령 목록은 `installed/record-kit -h`.

## 4. 알아 두면 좋은 사실

- **녹음기를 고치면 다시 만들어야 한다.** `src/recorder/`를 고친 뒤 `installed/record-kit build-recorder`. 회의 시작·점검은 녹음기를 만들지 않고 확인만 한다(회의 직전에 만들면 허용 창과 지연이 생겨서). 다시 만들면 맥이 새 프로그램으로 보고 마이크·컴퓨터 소리 허용 창을 다시 띄울 수 있다(임시 서명일 때).
- **경로는 두 곳에 있다.** 파이썬은 `src/app/paths.py`, 훅(bash)은 `src/agents/assistant/hooks/_common.sh`. 한쪽을 바꾸면 다른 쪽도 맞춘다.
- **회의 중에 녹음기나 회의 창을 다시 띄우면 진행 중인 기록이 끊긴다.** 회의가 돌고 있는지는 `data/records/.pid`와 `installed/record-kit check`로 본다.
- **`data/records/`는 되돌릴 수 없다.** 녹음 원본(`.internal/audio/`)은 git에 넣지 않으므로 지우면 끝이다.
- **노트테이커는 `--safe-mode`로 부른다.** 없으면 지크 전역 지침·스킬·훅이 회의록에 섞인다(2026-12-10 실측).
- **어시스턴트는 격리하되 도구는 막지 않는다**(2026-12-11 지크 결정). 전역 설정·지침은 `--setting-sources project,local`과 설정의 `claudeMdExcludes`로 빼고, 이 리포의 스킬(meeting, setup)만 deny로 막는다(리포 안에서 열려 스킬 목록에 보여서).
- **설정은 파일로 남기지 않는다.** 설정 견본을 채운 JSON을 `claude --settings`로 넘긴다(`installed/record-kit settings assistant|notetaker`로 볼 수 있다).
- **화면 글자와 기호는 지크가 고른 것이다.** 버튼 기호 모양이나 칸 이름을 바꿀 때는 먼저 지크에게 묻는다.
- **시험은 기록 폴더 이름을 `test-`로 시작**하거나 `RK_RECORDS`를 임시 폴더로 두고 한다. 시험용 소리는 `record --input 소리파일`.

## 5. git

브랜치는 둘이다. `main` = 뼈대(프로그램·문서·스킬, `data/`는 빈 폴더 모양만), `local` = 뼈대 + 데이터(`data/config/`, 기록 폴더의 `summary.md`·`transcript.md`·`outputs/`). 리포 폴더는 평소 local에 있다. 세부 절차는 git 밖 `.project/rules/GIT_RULE.md`에 있다.

바꾼 내용은 `docs/CHANGELOG.md`에 날짜순으로 적는다.

## 수정 이력

| 날짜 | 변경 사항 |
|---|---|
| 2026-12-15 | 신설(record-kit 구조 개편) |
