from pydantic import BaseModel, ConfigDict

from agent_chat.run import StepContext


class Words(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    greeting: str


async def greet(context: StepContext) -> str:
    words: Words = context.settings["words"]
    return f"{words.greeting}, {context.parameters['name']}!"
