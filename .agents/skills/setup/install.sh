#!/bin/bash
# record-kit 설치. 리포 루트에서 `bash .agents/skills/setup/install.sh`.
# 다시 돌려도 안전하다: 이미 있는 것은 건너뛰고, data/ 안의 것은 덮지 않는다.
# 끝 코드: 0 = 끝까지 됨, 2 = 개발자 도구 설치 창을 띄웠음(설치가 끝나면 다시 실행), 1 = 실패 있음(위 ❌ 줄을 본다)
# 환경 변수 RK_MODEL_FROM: 이미 받아 둔 whisper 모델 파일 경로(주면 내려받지 않고 그 파일을 쓴다)
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
INST="$ROOT/installed"
MODEL="$INST/ggml-large-v3-turbo-q5_0.bin"
MODEL_URL="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin"
MODEL_SIZE=574041195
FAIL=0
mkdir -p "$INST" "$ROOT/data/config" "$ROOT/data/records"
step() { echo; echo "== $1"; }
ok() { echo "✅ $1"; }
bad() { echo "❌ $1"; FAIL=1; }

step "1. 음성 인식(whisper-cpp)과 ffmpeg"
if ! command -v brew >/dev/null 2>&1; then
  bad "Homebrew가 없습니다 → https://brew.sh 의 설치 명령을 먼저 실행하세요"
else
  for pair in "whisper-cpp:whisper-server" "ffmpeg:ffmpeg"; do
    pkg="${pair%%:*}"; cmd="${pair##*:}"
    if command -v "$cmd" >/dev/null 2>&1; then ok "$pkg 있음"; else
      echo "→ brew install $pkg"
      brew install "$pkg" && ok "$pkg 설치" || bad "$pkg 설치 실패"
    fi
  done
fi

step "2. 개발자 도구(swiftc, 녹음기를 만들 때 필요)"
if xcode-select -p >/dev/null 2>&1 && command -v swiftc >/dev/null 2>&1; then
  ok "swiftc 있음"
else
  xcode-select --install >/dev/null 2>&1
  echo "❌ 개발자 도구가 없어 설치 창을 띄웠습니다. 창에서 설치를 누르고, 끝나면 이 스크립트를 다시 실행하세요."
  exit 2
fi

step "3. 클로드 코드와 고스티(알림만)"
command -v claude >/dev/null 2>&1 && ok "claude 있음" || bad "claude 없음 → https://claude.com/claude-code"
[ -d /Applications/Ghostty.app ] && ok "Ghostty.app 있음" || echo "⚠️  Ghostty.app 없음 → brew install --cask ghostty (없으면 회의 창 칸을 손으로 엽니다)"

step "4. 파이썬 환경(installed/venv, numpy)"
PY=""
for c in python3.13 python3.12 python3.11 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
  p="$(command -v "$c" 2>/dev/null)" || continue
  if "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then PY="$p"; break; fi
done
if [ -z "$PY" ] && command -v brew >/dev/null 2>&1; then
  echo "→ 3.11 이상 파이썬이 없어 brew install python@3.12"
  brew install python@3.12 && PY="$(brew --prefix python@3.12)/bin/python3.12"
fi
if [ -z "$PY" ]; then
  bad "3.11 이상 파이썬이 없습니다"
else
  [ -x "$INST/venv/bin/python" ] || "$PY" -m venv "$INST/venv" || bad "venv 만들기 실패"
  if "$INST/venv/bin/python" -c 'import numpy' >/dev/null 2>&1; then ok "venv와 numpy 있음 ($("$INST/venv/bin/python" --version))"; else
    "$INST/venv/bin/python" -m pip install -q numpy && ok "numpy 설치" || bad "numpy 설치 실패"
  fi
fi

step "5. whisper 모델(약 547MB)"
size_of() { stat -L -f %z "$1" 2>/dev/null || echo -1; }
if [ "$(size_of "$MODEL")" = "$MODEL_SIZE" ]; then
  ok "모델 있음"
elif [ -n "${RK_MODEL_FROM:-}" ] && [ "$(size_of "$RK_MODEL_FROM")" = "$MODEL_SIZE" ]; then
  rm -f "$MODEL"
  ln "$RK_MODEL_FROM" "$MODEL" 2>/dev/null || cp "$RK_MODEL_FROM" "$MODEL"
  [ "$(size_of "$MODEL")" = "$MODEL_SIZE" ] && ok "모델을 $RK_MODEL_FROM 에서 가져옴" || bad "모델 가져오기 실패"
else
  echo "→ 내려받는 중: $MODEL_URL"
  curl -fL --progress-bar -o "$MODEL.part" "$MODEL_URL" && mv "$MODEL.part" "$MODEL"
  [ "$(size_of "$MODEL")" = "$MODEL_SIZE" ] && ok "모델 받음" || bad "모델 크기가 맞지 않습니다($(size_of "$MODEL")바이트). 다시 실행하세요"
fi

step "6. 실행기(installed/record-kit)"
cat > "$INST/record-kit" <<'LAUNCHER'
#!/bin/bash
# record-kit 실행기(install.sh가 만든다). venv 파이썬으로 src/app/main.py를 실행한다.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1
exec "$ROOT/installed/venv/bin/python" "$ROOT/src/app/main.py" "$@"
LAUNCHER
chmod +x "$INST/record-kit" "$ROOT"/src/agents/assistant/start-agent.sh "$ROOT"/src/agents/assistant/hooks/*.sh
ok "실행기 만듦"

step "7. 녹음기(installed/recorder)"
if "$INST/record-kit" check 2>/dev/null | grep -q '^✅ 녹음기'; then
  ok "녹음기 있음(소스보다 새것)"
else
  "$INST/record-kit" build-recorder || bad "녹음기 만들기 실패"
fi

step "8. 설정 파일(data/config)"
[ -f "$ROOT/data/config/hints.txt" ] || printf '# 음성 인식에 힌트로 줄 이름과 용어. 한 줄에 하나. # 줄은 설명\n' > "$ROOT/data/config/hints.txt"
[ -f "$ROOT/data/config/misheard.tsv" ] || printf '# 잘못 들은 말<탭>바른 말. 한 줄에 한 쌍. record-kit import-terms 용어집.md 로 가져올 수 있다\n' > "$ROOT/data/config/misheard.tsv"
ok "hints.txt, misheard.tsv 있음"

step "9. 점검"
"$INST/record-kit" check || FAIL=1
echo
if [ "$FAIL" = 0 ]; then echo "설치 끝. 클로드 코드에서 '회의 시작해'라고 말하세요."; else echo "실패가 있습니다. 위 ❌ 줄을 보세요."; fi
exit "$FAIL"
