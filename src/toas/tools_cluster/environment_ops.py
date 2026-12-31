"""Read-only environment discovery for the active execution scope."""

from ..runtime.environment_policy import (
    SessionOverrides,
    current_environment_overrides,
    current_environment_policy,
)
from ..runtime.environment_presentation import EnvironmentView
from ..runtime.session_environment import ScopedEnvironmentPolicy
from .error_guidance import get_active_tool_visibility


def run_env(args: dict) -> dict:
    if args.keys() != {"action"} or args["action"] not in ("list", "show"):
        raise RuntimeError("invalid arguments for tool env: action must be list or show")
    policy = current_environment_policy()
    overrides = current_environment_overrides()
    if (
        "env" not in get_active_tool_visibility().visible_tools
        or not isinstance(policy, ScopedEnvironmentPolicy)
        or (overrides is not None and not isinstance(overrides, SessionOverrides))
    ):
        raise RuntimeError("env inspection unavailable in this execution scope")
    actions = overrides.actions if isinstance(overrides, SessionOverrides) else {}
    view = EnvironmentView(policy, actions)
    content = view.list_profiles() if args["action"] == "list" else view.show()
    return {"tool_name": "env", "ok": True, "content": content}
