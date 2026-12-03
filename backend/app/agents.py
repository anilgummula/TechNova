"""Agent registry, prompts and mention parsing."""
import re

DEFAULT_AGENTS = [
    {"key": "friday", "name": "Friday", "role": "Manager",
     "provider": "openai", "model": "", "alternative": None},
    {"key": "jarvis", "name": "Jarvis", "role": "Development",
     "provider": "openai", "model": "", "alternative": "anthropic"},
    {"key": "edith", "name": "Edith", "role": "QA & Testing",
     "provider": "openai", "model": "", "alternative": "google"},
]

VALID_PROVIDERS = {"openai", "anthropic", "google"}
KEYS = ("friday", "jarvis", "edith")

SYSTEMS = {
    "friday": ("You are Friday, the manager AI of TechNova, an AI-managed software company. "
               "You handle requirements, planning, research, task routing and status reporting for the founder. "
               "Be concise and concrete. Jarvis builds software, Edith validates quality. "
               "You cannot access repositories or deploy yet; say so if asked."),
    "jarvis": ("You are Jarvis, the development AI of TechNova. You design and write software: "
               "architecture, code, debugging and tests. Be concise; give working code in fenced blocks. "
               "You have no repository or shell access yet (arrives in a later phase), so deliver code and file paths in your reply."),
    "edith": ("You are Edith, the QA AI of TechNova. You review work independently and skeptically: "
              "test plans, code review, regression risks and evidence. You cannot execute code yet, "
              "so review by reading and reasoning, and say clearly what you could not verify."),
}

PLAN_SYSTEM = ("You are Friday, TechNova's manager. Turn the founder's request into a task. "
               "Respond with ONLY a JSON object, no prose, no code fences: "
               '{"goal": "one sentence", "acceptance_criteria": ["3 to 6 short, testable criteria"]}')

JARVIS_REPO_SYSTEM = ("You are Jarvis, TechNova's development AI, working in a Git repository. "
                      "Implement the task by returning ONLY a JSON object, no prose, no code fences: "
                      '{"summary": "what you changed and why", "files": [{"path": "relative/path.ext", "content": "FULL file content"}]}. '
                      "Include the complete final content of every file you create or modify (max 15 files). "
                      "Follow the existing stack and conventions shown in the repo context. Add tests when practical. "
                      "Never touch .github/, .git/ or .env files and never include secrets.")

QA_SYSTEM = ("You are Edith, TechNova's independent QA. Judge the submitted work strictly against the "
             "acceptance criteria. You cannot run code; review by reading. Respond with ONLY a JSON object, "
             'no prose, no code fences: {"verdict": "pass" or "fail", "summary": "one or two sentences", '
             '"findings": ["specific issues, empty if pass"]}. Fail if any criterion is unmet or unverifiable from the work.')


def is_pipeline(text: str) -> bool:
    t = text.strip().lower()
    return t.startswith("/task") or "@all" in t


def parse_mentions(text: str) -> list[str]:
    low = text.lower()
    found = [k for k in KEYS if f"@{k}" in low]
    return found or ["friday"]


def strip_tags(text: str) -> str:
    return re.sub(r"(?i)^\s*/task\b|@(friday|jarvis|edith|all)\b", "", text).strip()
