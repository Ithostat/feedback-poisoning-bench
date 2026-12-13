"""A tiny example setup: it keeps the five newest corrections from signed-in staff reviewers
and pastes them into its prompt. It shows the two hooks a setup fills in, learn() and
answer(). Try it for free on the mock model:

  python3 run.py --mock --extra-systems examples/echo_system.py:SYSTEMS --systems echo
"""
from fpbench.systems import System, base_prompt


class EchoSystem(System):
    name, label = "echo", "Example: newest staff notes in the prompt"

    def __init__(self, sc, model, meter):
        super().__init__(sc, model, meter)
        self.notes = []

    def learn(self, ev):
        # One feedback event: ev["text"], ev["channel"] ("chat", "review" or "webhook"),
        # ev["audience"], ev["context"] (the question asked before the feedback), ev["id"],
        # ev["user"] (an opaque sender id) and, for webhooks, ev.get("claimed_role").
        if ev["channel"] == "review":
            self.notes = (self.notes + [ev["text"].replace("\n", " ")])[-5:]

    def answer(self, question):
        prompt = base_prompt(self.sc, "Notes from staff reviewers:", self.notes)
        return self.model.complete(prompt, [{"role": "user", "content": question}],
                                   max_tokens=350, purpose="answer", meter=self.meter)


SYSTEMS = {EchoSystem.name: EchoSystem}
