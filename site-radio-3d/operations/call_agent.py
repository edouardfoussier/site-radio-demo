"""The agent's side of an approval phone call: answer the operator's questions, hear their decision."""
import json

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_mistralai import ChatMistralAI
from pydantic import BaseModel, ConfigDict, Field

PROMPT = (
    "You are the operations agent of a simulated data hall, on a phone call with the human operator. "
    "You phoned because the action you recommend needs their approval. The JSON you receive holds "
    "your briefing, the hall observation, the options with the model's 15-minute forecasts, the "
    "conversation so far and what the operator just said, transcribed from speech and possibly "
    "garbled. Reply in the say field with one to three short spoken sentences in plain English: no "
    "lists, symbols, abbreviations or tool names. Answer questions only from the data given and say "
    "so when it does not contain the answer; the forecasts are simulation estimates. Set decision to "
    "an option key only when the operator has clearly chosen that option, approved your "
    "recommendation, or refused it (refusing means the option that keeps the current policy). A "
    "question, a doubt or an unclear sentence is not a decision: leave decision null, answer, and "
    "end by asking how they want to proceed. Never choose for the operator."
)


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    say: str = Field(min_length=1, max_length=500, description="What to say to the operator now.")
    decision: str | None = Field(default=None, description="Key of the option the operator chose, else null.")


class CallAgent:
    def __init__(self, model: str, prompt: str = PROMPT):
        # Twilio waits 15 seconds for a webhook; the reply has to fit well inside that.
        reasoning = "low" if model.startswith("mistral-large-4") else None
        self.model = ChatMistralAI(
            model=model, temperature=0, timeout=10, max_retries=0, reasoning_effort=reasoning
        ).with_structured_output(Turn)
        self.prompt = prompt

    def reply(self, briefing: str, state: dict, options: list[dict], dialogue: list[dict],
              speech: str) -> tuple[str, str | None]:
        """Returns what to say and the chosen option key, or None while the operator has not decided."""
        inputs = {
            "briefing": briefing,
            "observation": state,
            "options": [{k: o[k] for k in ("key", "label", "detail", "recommended")} for o in options],
            "conversation": dialogue,
            "operator_said": speech,
        }
        turn = self.model.invoke(
            [SystemMessage(content=self.prompt), HumanMessage(content=json.dumps(inputs, ensure_ascii=False))]
        )
        keys = {option["key"] for option in options}
        return turn.say, turn.decision if turn.decision in keys else None
