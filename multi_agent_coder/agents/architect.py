"""Product Architect agent: turns a product brief into a build-ready spec.

The spec is the contract other agents (backend now; data, frontend, QA later)
consume, so it is strictly validated rather than free text.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict

from base import Agent

METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


@dataclass
class Endpoint:
    method: str
    path: str
    summary: str
    request: dict = field(default_factory=dict)
    response: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    auth: bool = True


@dataclass
class Entity:
    name: str
    fields: dict[str, str]  # field name -> type/constraints, plain language
    relations: list[str] = field(default_factory=list)


@dataclass
class ArchitectureSpec:
    name: str
    summary: str
    stack: str
    requirements: list[str]
    user_flows: list[str]
    components: list[dict]  # {"name","responsibility"}
    entities: list[Entity]
    endpoints: list[Endpoint]
    non_functional: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_dict(cls, d: dict) -> "ArchitectureSpec":
        for key in ("name", "summary", "requirements", "entities", "endpoints"):
            if not d.get(key):
                raise ValueError(f"missing or empty required field '{key}'")
        entities = [Entity(e["name"], e["fields"], e.get("relations", [])) for e in d["entities"]]
        names = {e.name for e in entities}
        endpoints = []
        for e in d["endpoints"]:
            method = str(e["method"]).upper()
            if method not in METHODS:
                raise ValueError(f"endpoint {e['path']}: bad method '{method}'")
            if not str(e["path"]).startswith("/"):
                raise ValueError(f"endpoint path must start with '/': {e['path']}")
            endpoints.append(Endpoint(method, e["path"], e["summary"], e.get("request", {}),
                                      e.get("response", {}), e.get("errors", []), e.get("auth", True)))
        seen = set()
        for ep in endpoints:
            if (ep.method, ep.path) in seen:
                raise ValueError(f"duplicate endpoint {ep.method} {ep.path}")
            seen.add((ep.method, ep.path))
        for e in entities:
            for rel in e.relations:
                if rel.split(":")[0].strip() not in names:
                    raise ValueError(f"entity {e.name}: relation '{rel}' targets an unknown entity")
        stack = d.get("stack") or "Python 3.11 + FastAPI"
        if isinstance(stack, list):  # some models return a list of technologies
            stack = " + ".join(str(x) for x in stack)
        if not isinstance(stack, str):
            raise ValueError("'stack' must be a string such as 'Python 3.11 + FastAPI + PostgreSQL'")
        return cls(d["name"], d["summary"], stack,
                   d["requirements"], d.get("user_flows", []), d.get("components", []),
                   entities, endpoints, d.get("non_functional", []), d.get("open_questions", []))

    def to_markdown(self) -> str:
        out = [f"# {self.name}", "", self.summary, "", f"**Stack:** {self.stack}", "",
               "## Requirements", *[f"- {r}" for r in self.requirements], "",
               "## User flows", *[f"{i}. {f}" for i, f in enumerate(self.user_flows, 1)], "",
               "## Components", *[f"- **{c.get('name')}**: {c.get('responsibility')}" for c in self.components], "",
               "## Data entities"]
        for e in self.entities:
            out += [f"### {e.name}", *[f"- `{k}`: {v}" for k, v in e.fields.items()],
                    *[f"- relation: {r}" for r in e.relations]]
        out += ["", "## API endpoints"]
        for ep in self.endpoints:
            out.append(f"- `{ep.method} {ep.path}`: {ep.summary}" + ("" if ep.auth else " (public)"))
        out += ["", "## Non-functional", *[f"- {n}" for n in self.non_functional],
                "", "## Open questions", *[f"- {q}" for q in self.open_questions]]
        return "\n".join(out) + "\n"


SYSTEM = """You are a senior product architect (with a product designer's eye for user flows).
Turn the product brief into a precise, minimal-but-complete architecture spec that
backend, data-modeling, frontend and QA engineers can build from without asking questions.

Rules:
- Keep scope to what the brief needs; list anything ambiguous under open_questions instead of inventing it.
- Every endpoint must map to a requirement; every entity must be used by an endpoint.
- Plain-language field types with constraints (e.g. "string, unique, max 255").
- Relations as "TargetEntity: one-to-many" style strings naming an existing entity.
- Data access is raw SQL by design (no ORM); do not specify one.

Reply with ONE JSON object only, with keys: name, summary, stack, requirements[str],
user_flows[str], components[{name,responsibility}], entities[{name,fields{},relations[]}],
endpoints[{method,path,summary,request{},response{},errors[str],auth(bool)}],
non_functional[str], open_questions[str]."""


class ArchitectAgent(Agent):
    name = "architect"
    system_prompt = SYSTEM

    def parse(self, data: dict) -> ArchitectureSpec:
        return ArchitectureSpec.from_dict(data)

    def design(self, brief: str, stack: str | None = None) -> ArchitectureSpec:
        prompt = f"Product brief:\n{brief}"
        if stack:
            prompt += f"\n\nRequired stack: {stack}"
        return self.ask(prompt)
