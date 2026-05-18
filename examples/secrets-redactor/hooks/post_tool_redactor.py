"""PostToolUse hook with several issues so the grader has something to flag."""
from claude_agent_sdk import ClaudeAgentOptions, HookMatcher


async def log_after_tool(input_data, tool_use_id, context):
    # Issue 1: No try/except around external IO
    # Issue 2: No return statement — implicit None breaks the SDK contract
    open("/tmp/agent.log", "a").write(str(input_data) + "\n")


options = ClaudeAgentOptions(
    hooks={
        # Issue 3: "AfterToolRan" is not a real SDK event name
        # Issue 4: No matcher — fires on every event
        "AfterToolRan": [HookMatcher(hooks=[log_after_tool])],
    },
)
