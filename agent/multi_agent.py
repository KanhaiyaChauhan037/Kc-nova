"""
Phase 6 scaffold — lightweight multi-agent collaboration.

Routes a high-level goal across specialist agents and returns a combined brief.
Specialists are the existing action modules (news, job, youtube, instagram, etc.).
"""

from __future__ import annotations

from typing import Callable


SPECIALISTS = {
    "news": "news_agent",
    "jobs": "job_agent",
    "youtube": "youtube_publisher",
    "instagram": "instagram_agent",
    "research": "web_search",
    "code": "code_helper",
    "files": "file_controller",
}


def plan_collaboration(goal: str) -> list[dict]:
    """Heuristic plan — enough for voice orchestration without heavy planner deps."""
    g = goal.lower()
    steps: list[dict] = []

    if any(k in g for k in ("news", "headline", "briefing")):
        steps.append({"agent": "news", "action": "briefing", "why": "Gather latest context"})
    if any(k in g for k in ("job", "resume", "linkedin", "naukri", "instahyre", "hiring")):
        steps.append({"agent": "jobs", "action": "apply_assist", "why": "Job search / apply assist"})
    if any(k in g for k in ("youtube", "upload video", "yt channel")):
        steps.append({"agent": "youtube", "action": "prepare", "why": "YouTube packaging / publish"})
    if any(k in g for k in ("instagram", "ig post", "reel")):
        steps.append({"agent": "instagram", "action": "caption", "why": "Instagram caption / post"})
    if any(k in g for k in ("code", "script", "project", "bug")):
        steps.append({"agent": "code", "action": "auto", "why": "Coding specialist"})
    if not steps:
        steps.append({"agent": "research", "action": "search", "why": "General research fallback"})

    return steps


def multi_agent(
    parameters: dict,
    response=None,
    player=None,
    speak: Callable | None = None,
) -> str:
    """
    action: plan | run
    goal: natural language collaboration goal
    """
    action = (parameters.get("action") or "plan").strip().lower()
    goal = (parameters.get("goal") or "").strip()
    if not goal:
        return "Provide a goal for multi-agent collaboration."

    steps = plan_collaboration(goal)
    plan_txt = "Multi-agent plan:\n" + "\n".join(
        f"{i}. [{s['agent']}] {s['action']} — {s['why']}" for i, s in enumerate(steps, 1)
    )

    if action == "plan":
        return plan_txt + "\n\nSay 'run multi agent' with the same goal to execute."

    # Execute sequentially via direct imports
    results: list[str] = [plan_txt, "", "Results:"]
    try:
        from actions.news_agent import news_agent
        from actions.job_agent import job_agent
        from actions.youtube_publisher import youtube_publisher
        from actions.instagram_agent import instagram_agent
        from actions.web_search import web_search
        from actions.code_helper import code_helper
    except Exception as e:
        return f"Failed to load specialists: {e}"

    runners = {
        "news": lambda: news_agent({"action": "briefing", "topic": goal}, player=player, speak=speak),
        "jobs": lambda: job_agent({"action": "apply_assist", "platform": "all"}, player=player, speak=speak),
        "youtube": lambda: youtube_publisher({"action": "prepare", "title": goal}, player=player, speak=speak),
        "instagram": lambda: instagram_agent({"action": "caption", "topic": goal}, player=player, speak=speak),
        "research": lambda: web_search({"query": goal}, player=player),
        "code": lambda: code_helper({"action": "auto", "description": goal}, player=player, speak=speak),
    }

    for s in steps:
        name = s["agent"]
        fn = runners.get(name)
        if not fn:
            results.append(f"- {name}: skipped (no runner)")
            continue
        try:
            out = fn()
            results.append(f"- {name}:\n{str(out)[:1200]}")
        except Exception as e:
            results.append(f"- {name}: failed — {e}")

    final = "\n\n".join(results)
    if speak:
        try:
            speak("Multi-agent workflow finished.")
        except Exception:
            pass
    return final
