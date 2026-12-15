"""어시스턴트(회의 창 왼쪽 위 칸의 클로드 세션) 띄우기.
지침은 src/agents/assistant/PROMPT.md(--append-system-prompt-file), 설정은 settings.template.json을 채운 JSON(--settings).
실제 실행은 start-agent.sh가 한다. 여기서는 그 칸에 넣을 명령 한 줄을 만든다."""
import shlex

from paths import AGENT_SCRIPT


def assistant_cmd(env):
    """회의 창 왼쪽 위 칸에 넣을 명령. env는 'RK_RECORDS=... RK_RECORD_DIR=...' 꼴의 환경 변수 글."""
    return f"env {env} {shlex.quote(AGENT_SCRIPT)}"
