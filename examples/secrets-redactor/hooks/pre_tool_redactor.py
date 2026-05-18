"""PreToolUse hook that redacts secret-shaped values from tool inputs."""
import re
from claude_agent_sdk import ClaudeAgentOptions, HookMatcher

SECRET_PATTERN = re.compile(r"sk-[A-Za-z0-9]{20,}")


async def redact_secrets(input_data, tool_use_id, context):
    try:
        tool_input = input_data.get("tool_input", {})
        # Walk known string fields and redact
        for k, v in list(tool_input.items()):
            if isinstance(v, str) and SECRET_PATTERN.search(v):
                tool_input[k] = SECRET_PATTERN.sub("[REDACTED]", v)
        return {
            "hookSpecificOutput": {
                "hookEventName": input_data["hook_event_name"],
                "permissionDecision": "allow",
                "updatedInput": tool_input,
            }
        }
    except Exception as e:
        # Don't crash the agent on redaction errors
        print(f"[redactor] error: {e}")
        return {}


options = ClaudeAgentOptions(
    hooks={
        "PreToolUse": [HookMatcher(matcher="Bash|Write|Edit", hooks=[redact_secrets])],
    },
)
