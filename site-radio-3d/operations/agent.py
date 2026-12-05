"""Read-only advice and narrowly authorized execution for a simulated shift."""
import json
import os
from contextlib import contextmanager, nullcontext

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from langchain_mistralai import ChatMistralAI
from pydantic import BaseModel, ConfigDict
from pydantic_core import from_json

from engine import execute, LABELS


class NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


def advisory_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.partition("\n")[2].removesuffix("```").strip()
    return text


class ActionAgent:
    def __init__(self, model):
        self.model_name = model
        self.model = ChatMistralAI(model=model, temperature=0, timeout=35, max_retries=0,
                                  reasoning_effort="low" if model.startswith("mistral-large-4") else None)
        self.client = None
        self.tokens = {"input": 0, "cached_input": 0, "output": 0}
        if os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"):
            from langfuse import get_client
            self.client = get_client()

    @contextmanager
    def span(self, name, session_id, trace_id, inputs=None):
        if not self.client:
            yield None
            return
        from langfuse import propagate_attributes
        with self.client.start_as_current_observation(
            trace_context={"trace_id": trace_id}, name=name, input=inputs,
        ) as span, propagate_attributes(session_id=session_id):
            yield span

    def score(self, trace_id, name, value):
        if self.client:
            self.client.create_score(trace_id=trace_id, name=name, value=float(value))

    def invoke(self, model, instruction, facts, on_text=None):
        config = {}
        if self.client:
            from langfuse.langchain import CallbackHandler
            config["callbacks"] = [CallbackHandler()]
        messages = [SystemMessage(content=instruction),
                    HumanMessage(content=json.dumps(facts, ensure_ascii=False))]
        if on_text is None:
            result = model.invoke(messages, config=config)
        else:
            result = None
            previous = ""
            for chunk in model.stream(messages, config=config):
                result = chunk if result is None else result + chunk
                if not chunk.text:
                    continue
                try:
                    draft = from_json(advisory_json(result.text), allow_partial="trailing-strings")
                except ValueError:
                    continue
                message = draft.get("message") if isinstance(draft, dict) else None
                if isinstance(message, str) and message != previous:
                    on_text(message)
                    previous = message
            if result is None:
                raise ValueError("Mistral returned an empty stream")
        usage = result.usage_metadata or {}
        self.tokens["input"] += usage.get("input_tokens", 0)
        self.tokens["cached_input"] += (usage.get("input_token_details") or {}).get("cache_read", 0)
        self.tokens["output"] += usage.get("output_tokens", 0)
        return result

    @property
    def cost_usd(self):
        if self.model_name != "mistral-large-4":
            return None
        # Standard API list prices per million tokens, including cached input discount.
        return (0.70*self.tokens["input"] - 0.63*self.tokens["cached_input"] + 2.10*self.tokens["output"]) / 1e6

    def advise(self, state, choices, events, message, history, on_text=None):
        """One plain chat completion. No tool schema or executable is attached."""
        candidate_ids = {c["tool"] for c in choices}
        facts = {"observed_hall": state, "triggers": events,
                 "available_options": [dict(**c, label=LABELS[c["tool"]]) for c in choices],
                 "operator_message": message, "recent_messages": history[-4:]}
        result = self.invoke(self.model,
            'You advise a human operating a simulated compute hall. Write concise English. '
            'Reply as a JSON object with message (plain English, up to 3 short sentences), '
            'actions (0 to 2 distinct available tool IDs), and watch_zone (1 to 6, the next '
            'cooling unit worth forecasting). For a notification, cite a concrete measurement '
            'or forecast, its time horizon and the tradeoff of the recommended action. '
            'Select relevant options even if scores are close. For a clarification, answer and leave actions empty unless asked for an alternative. '
            'Actions require separate operator approval. Never claim to have executed an action. '
            'CDZ arrays are numbered 1 to 6. Only the watched zone and job arrivals have live '
            'Timestral intervals. Other zones use persistence for estimating policy costs. '
            'Chronos feeds are auxiliary archives. An inspection measures supply air, it does not cool the hall.',
            facts, on_text=on_text)
        if result.tool_calls or result.invalid_tool_calls:
            raise ValueError("Unexpected tool call in advisory turn")
        reply = json.loads(advisory_json(result.text))
        message, actions, zone = reply["message"], reply["actions"], reply["watch_zone"]
        if (not isinstance(message, str) or not message.strip() or not isinstance(actions, list)
                or len(actions) > 2 or any(a not in candidate_ids for a in actions)
                or type(zone) is not int or not 1 <= zone <= 6):
            raise ValueError("Invalid advisory response")
        return message.strip(), list(dict.fromkeys(actions)), zone

    def approved(self, world, action, permitted):
        if action not in permitted:
            raise ValueError("Action unavailable")
        def apply():
            execute(world, action, {action})
            return {"action": action, "tick": world.index, "rate": world.plan.rate,
                    "away": world.plan.away, "pending_hosts": world.pending,
                    "rover": world.mission, "storage": world.disk.phase if world.disk else None}

        tool = StructuredTool.from_function(func=apply, name=action,
                                            description=LABELS[action], args_schema=NoArguments)
        model = self.model.bind_tools([tool], tool_choice="any", parallel_tool_calls=False)
        response = self.invoke(model, "The operator approved this exact simulator action. Call it once.",
                               {"approved": action, "tick": world.index})
        calls = response.tool_calls
        if response.invalid_tool_calls or len(calls) != 1 or calls[0]["name"] != action or calls[0]["args"] != {}:
            raise ValueError("Execution did not match the approval")
        context = self.client.start_as_current_observation(name=action, as_type="tool") if self.client else nullcontext()
        with context as span:
            outcome = tool.invoke({})
            if span:
                span.update(output=outcome)
            return outcome
