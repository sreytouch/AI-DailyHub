"""Plans reference owned tasks; all proposed deadline changes require confirmation."""
from app.schemas.ai import PlannerOutput, TextOutput
from app.services.provider import AIError, structured
from app.tools.actions import propose
from app.tools.registry import deadlines


async def suggest(session, user_id, request):
    tasks = await deadlines(session, user_id)
    result = await structured(session, user_id,
        "Propose a realistic schedule using only the provided existing tasks. Never create task IDs or invent deadlines. "
        "Explain priorities briefly. proposed_due_date is an optional suggested change, not a fact; use null unless the user asked to reschedule. "
        "Return each task at most once. All proposed changes require review and confirmation.",
        {"request": request, "existing_tasks": tasks}, PlannerOutput,
        mock={"summary": "Mock mode — existing incomplete tasks ordered by actual deadline. No deadlines changed.",
              "schedule": [{"task_id": task["id"], "reason": "Existing deadline order; review priority and available time.", "proposed_due_date": None} for task in tasks[:8]]}, feature="planner")
    lookup = {task["id"]: task for task in tasks}
    ids = [str(item.task_id) for item in result.schedule]
    if len(ids) != len(set(ids)) or any(identifier not in lookup for identifier in ids):
        raise AIError("The suggested plan referenced an invalid task. Please regenerate it.")
    actions, schedule = [], []
    for item in result.schedule:
        identifier = str(item.task_id)
        schedule.append({**item.model_dump(mode="json"), "title": lookup[identifier]["title"]})
        if item.proposed_due_date:
            actions.append(await propose(session, user_id, "update_task", {"task_id": identifier, "due_date": item.proposed_due_date.isoformat()}))
    return {"summary": result.summary, "schedule": schedule, "actions": actions}


async def daily_brief(session, user_id):
    tasks = await deadlines(session, user_id)
    result = await structured(session, user_id,
        "Write a short daily brief using only these actual incomplete tasks. Call attention to supplied deadlines and priorities. "
        "Do not invent calendar appointments, commitments, personal details, or deadlines. If there are no tasks, say so.",
        {"tasks": tasks}, TextOutput,
        mock={"content": "Mock mode — " + ("You have no incomplete tasks." if not tasks else "Your next tasks:\n" + "\n".join(f"- {task['title']} ({task['priority']}); deadline: {task['due_date'] or 'not set'}" for task in tasks[:6]))}, feature="daily_brief")
    return result.model_dump()
