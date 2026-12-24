"""A use case whose workflow runs by itself: every morning at six in Vilnius, as an account of its own. The tests'
stand-in for a scheduled workflow in the repo's use_cases/, which has none yet."""

from agent_chat.run import Schedule, ServiceIdentity, Step, StepContext, Workflow, register


async def write(context: StepContext) -> str:
    return f"The {context.parameters['edition']} report, written as {context.runs_as.name}"


register(
    Workflow(
        "morning-report",
        "1",
        (Step("write", write),),
        service_identity=ServiceIdentity("morning-report", "MORNING_REPORT_GATEWAY_KEY"),
        schedule=Schedule("0 6 * * *", "Europe/Vilnius", {"edition": "morning"}),
    )
)
