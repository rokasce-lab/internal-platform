from agent_chat.run import StepContext


async def greet(context: StepContext) -> str:
    return f"Hello, {context.parameters['name']}!"
