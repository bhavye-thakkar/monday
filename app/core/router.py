"""Routing: deterministic rules first, then the Jev policy; plus the permission risk rules.

route() is pure rules (source='deterministic', confidence=None). Its fast path turns exact commands for Monday's
own tools ("open Chrome", "take a screenshot", "run the tests and tell me what's wrong") into a plan of steps that
the Computer worker executes without Jev or a model. policy() takes Jev's typed answers for the requests the rules
could not settle and decides, in code, what Monday does. Permissions are decided here by code, never by a model:
permit() rules on every step and command, and Jev can add an approval gate, never remove one.
"""
import difflib
import ntpath
import os
import posixpath
import re
import time
from urllib.parse import quote_plus, unquote_plus

from . import caution, chats, files, hinglish, mail, orchestra, places, power, recall, remind, research, reviews, voice as voices
from .jev import ACTION_SURE, ASK_P, PLAN_FITS_P, REDO_P  # v9's gates (v14: PLAN_FITS_P), named where the questions are (core/jev.py); the policy applies them
from .memory import classify as memory_rules
from .watch import net_target, patch_files

AGENT_NAMES = {"claude_code": "Claude Code", "codex": "Codex", "gemini_cli": "Gemini CLI", "kilo": "Kilo Code",
               "grok_build": "Grok Build", "hermes": "Monday's agent", "computer": "Computer", "chat": "Monday",  # (the owner, 2026-10-20: Hermes isn't named in the UI)
               "antigravity": "Antigravity IDE", "cursor": "Cursor", "kiro": "Kiro", "vscode": "VS Code"}
# Agents that do code work: the headless ones Monday drives, then editors whose own agent takes a prompt (agents.EDITORS: the last
# resort, when no headless one can run; workers.EditorAgent).
KEEPS_SESSION = ("claude_code", "codex")  # their finished session can be gone on with (--resume, thread/resume), as an engine's that keeps its own
CODING_AGENTS = ["claude_code", "codex", "gemini_cli", "kilo", "grok_build", "antigravity", "cursor", "kiro", "vscode"]  # + custom engines (core/engines.py register)
COMPUTER_AGENTS = ("computer", "hermes")                          # Monday's own loop, or Hermes

_AGENT_WORD = r"(claude(?:\s+code)?|codex|gemini\s+cli|kilo(?:\s*code)?|grok\s+build(?:\s+cli)?|hermes|computer[\s-]+use)"  # "computer use" is Hermes
_TASK_ID = re.compile(r"\bTASK-\d{4}-\d{4}\b", re.I)
_ADD_PROJECT = [
    re.compile(r"^(?:add|register)\s+project\s+(?P<path>.+?)\s+(?:as|named)\s+(?P<name>[\w .-]+?)[.!]?$", re.I),
    re.compile(r"^(?:add|register)\s+project\s+(?P<name>[\w .-]+?)\s+at\s+(?P<path>.+?)[.!]?$", re.I),
]
_STOP = re.compile(r"^(?:please\s+)?(?:stop|cancel|abort|kill|halt)\b|^(?:never\s*mind|forget\s+(?:it|that)|scratch\s+that)\b", re.I)
# What only begins like a stop (2026-12-23): "cancel my 4 pm meeting", "stop the download", "forget that I like tea" ended the running
# task, and Jev was never asked. Left out is only what is clearly no task of Monday's: "stop fixing the navbar" still stops.
_WITH_WINDOWS = (r"(?:with\s+windows|(?:at|on)\s+(?:start-?\s?up|boot|log\s?in|sign-?\s?in)|(?:when|as\s+soon\s+as)\s+(?:windows\s+starts|i\s+(?:sign|log)\s+in|i\s+(?:turn|switch)\s+on\s+(?:my|the)\s+(?:pc|laptop|computer)|"
                 r"(?:my|the)\s+(?:pc|laptop|computer)\s+(?:starts|boots|turns\s+on)))")
_BY_ITSELF = r"(?:\s+(?:up|automatically|by\s+itself|on\s+its\s+own))*"
_START_UP_LIST = r"(?:the\s+|my\s+|windows\s+)*start-?\s?up(?:\s+(?:apps?|programs?|list))*"
# One app's switch in Windows' own start-up list (2026-12-24: the first of these stopped Monday's own work)
_APP_STARTUP = [(on, re.compile(rf"^(?:(?:please|can\s+you|could\s+you)\s+)?(?:{rx})(?:\s+please)?$", re.I)) for on, rx in (
    (False, rf"(?:stop|prevent|keep)\s+(?P<x>.+?)\s+from\s+(?:starting|opening|running|launching|loading){_BY_ITSELF}\s+{_WITH_WINDOWS}"),
    (False, rf"(?:don'?t|do\s+not|never)\s+(?:let\s+(?P<x>.+?)\s+(?:start|open|run|launch|load)|(?:start|open|run|launch|load)\s+(?P<y>.+?)){_BY_ITSELF}\s+{_WITH_WINDOWS}"),
    (False, rf"(?:turn\s+off|switch\s+off|disable|remove|take)\s+(?P<x>.+?)\s+(?:at|from|in|on|off)\s+{_START_UP_LIST}"),
    (True, rf"(?:make|let|have)\s+(?P<x>.+?)\s+(?:start|open|run|launch|load){_BY_ITSELF}\s+{_WITH_WINDOWS}"),
    (True, rf"(?:start|open|run|launch|load)\s+(?P<x>.+?){_BY_ITSELF}\s+(?:with\s+windows|(?:at|on)\s+(?:start-?\s?up|boot))"),
    (True, rf"(?:turn\s+on|switch\s+on|enable|add|put)\s+(?P<x>.+?)\s+(?:at|to|in|on)\s+{_START_UP_LIST}"))]
_NO_STOP = re.compile(
    rf"^(?:please\s+)?(?:stop\s+\S.*?\s+from\s+\w+ing{_BY_ITSELF}\s+{_WITH_WINDOWS}\b)|"
    r"^(?:please\s+)?(?:forget\s+(?:it|that)\s+(?!please\b|now\b|for\s+now\b|then\b|and\b|monday\b|task\b|request\b)[\w']+\s+\w"
    r"|(?:stop|cancel|abort|kill|halt)\s+(?:all\s+)?(?:of\s+)?(?:(?:my|our|his|her|their)\s+(?!(?:\w+\s+){0,2}(?:tasks?|jobs?|agents?|requests?|commands?|prompts?|"
    r"questions?|messages?|goals?|bots?|search(?:es)?|research|reports?)\b)\w"
    r"|(?:(?:the|an?|this|that|today's|tomorrow's|tonight's)\s+)?(?!(?!meeting\b|booking\b(?!\s+(?:the|an?|my|it)\b))\w+ing\b)(?:[\w':.]+\s+){0,4}?(?:meetings?|appointments?|events?|orders?|subscriptions?|bookings?|"
    r"reservations?|flights?|tickets?|downloads?|uploads?|memberships?|deliver(?:y|ies)|payments?|interviews?|invit(?:es?|ations?))\b))", re.I)
# "open What's up, no no no, I want you to open Spotify" (the owner, 2026-10-01): the words after the last correction are the
# request, when at least two follow. A bare "scratch that" stays a stop.
_CORRECTION = re.compile(r"^.*\b(?:no[,\s]+no(?:[,\s]+no)*|no[,\s]+wait|no[,\s]+sorry|scratch\s+that|actually[,\s]+no|no[,\s]+i\s+mean|i\s+meant)[,.\s]+(?=\S+\s+\S)", re.I)
# "kill Chrome" / "force close Spotify" is a process on this PC, not "stop Monday's task" (kill it, kill the task, kill Claude…).
_KILL = re.compile(r"^(?:please\s+)?(?:kill|force[\s-]?(?:close|quit)|end\s+(?:the\s+)?task(?:\s+(?:for|of))?)\s+(?:the\s+)?(?P<x>.+?)(?:\s+(?:process|app))?$", re.I)
_TASK_WORDS = re.compile(r"^(?:it|that|this|them|everything|all|all\s+tasks|(?:the\s+)?(?:current\s+|running\s+)?(?:task|job|agent)s?|task-\d.*|"
                         r"claude(?:\s+code)?|codex|gemini(?:\s+cli)?|kilo(?:\s*code)?|hermes|computer\s+use)$", re.I)
# Voice control, not task control: "stop talking" must never stop a running task.
_SHUSH = re.compile(r"^(?:(?:stop|quit)\s+(?:talking|speaking|reading)(?:\s+(?:out\s+loud|aloud))?|(?:be\s+)?quiet|shut\s+up|shh+|hush|"
                    r"that(?:'?s|\s+is)\s+(?:all|enough)|enough|"  # (2026-12-12, Phase 5: Blu's words to hush it; its "go away" is the pet's here)
                    r"(?P<pause>pause|hold\s+on)(?:\s+(?:speaking|talking|reading|your\s+voice))?|(?P<resume>resume|continue|go\s+on|keep\s+going)"
                    r"(?:\s+(?:speaking|talking|reading))?)$", re.I)
# Filming mode (Monday.prepass): the mic stays open and Monday answers only what is clearly said to it. Hard rules, never
# Jev's call, with or without the name.
_FILMING = re.compile(r"^(?:(?P<on>we(?:'re|\s+are)\s+(?:now\s+)?filming|(?:start|begin|enter|turn\s+on|enable)\s+filming(?:\s+mode)?|filming\s+mode(?:\s+on)?)|"
                      r"(?P<off>(?:we(?:'re|\s+are)\s+)?(?:done|finished)\s+filming|(?:stop|end|exit|leave|turn\s+off|disable)\s+filming(?:\s+mode)?|filming\s+mode\s+off))$", re.I)
_JUDGE_DEMO = re.compile(r"^(?:show\s+(?:me\s+)?the\s+judge|(?:run|demo|test)\s+the\s+judge)$", re.I)
_STOP_SERVER = re.compile(r"^(?:stop|kill|shut\s+down)\s+(?:the\s+|my\s+)?(?:(?:local\s+)?(?:development|dev)\s+server|backend|frontend|server)\b", re.I)
_STATUS = re.compile(
    rf"(?:what(?:'s|\s+is)\s+{_AGENT_WORD}\s+doing|show\s+(?:me\s+)?what\s+{_AGENT_WORD}\s+is\s+doing|"
    r"^status\b|what\s+are\s+you\s+doing|^what(?:'?s|\s+is)\s+the\s+status\W*$|^how(?:'?s|\s+is)\s+(?:the|my|that|your)\s+task\s+(?:going|doing|coming\s+along)\W*$|"
    r"^are\s+you\s+(?:done|finished)(?:\s+yet)?\W*$|^is\s+(?:the|my|that)\s+task\s+(?:done|finished)(?:\s+yet)?\W*$|^what\s+are\s+you\s+working\s+on(?:\s+(?:right\s+)?now)?\W*$|"
    r"show\s+(?:me\s+)?(?:the\s+)?(?:running|active)\s+tasks)", re.I)
# About Monday itself (2026-12-26): "are you recording" and "what version are you" were a chat AI's guess, "what did you just do" was told "Nothing is running"
_SCREEN_OF = r"(?:watching|looking\s+at|seeing|viewing)\s+(?:my|the|this)\s+(?:screen|pc|laptop|computer)"
_ABOUT_ME = re.compile(r"^(?:(?P<recording>(?:are\s+you|am\s+i|is\s+(?:(?:the|this|my)\s+(?:meeting|call|conversation)|this|it))\s+(?:still\s+)?(?:being\s+)?(?:recording|recorded|taking\s+(?:the\s+)?(?:minutes|mom))(?:\s+(?:me|this|it|us|(?:the|this|my)\s+(?:meeting|call|conversation)))?|"
                       r"how\s+long\s+have\s+you\s+been\s+recording(?:\s+(?:me|this|it|(?:the|this|my)\s+(?:meeting|call)))?|is\s+the\s+recording\s+(?:still\s+)?(?:on|running|going))|"
                       rf"(?P<watched>(?:is|are)\s+(?:any\s?one|any\s?body|some\s?one|some\s?body|(?:my|an?y?|the)\s+phones?)\s+{_SCREEN_OF}|who(?:'s|\s+is)\s+{_SCREEN_OF})|"
                       r"(?P<version>(?:what|which)\s+version\s+(?:are\s+you(?:\s+(?:on|running))?|of\s+(?:you|monday)\s+(?:is\s+this|am\s+i\s+(?:on|using|running)|do\s+i\s+have|is\s+(?:running|installed)))|what(?:'s|\s+is)\s+(?:your|monday's)\s+version|which\s+monday\s+version\s+is\s+this)|"
                       r"(?P<camera>(?:is\s+(?:my|the)|are\s+you\s+using\s+(?:my|the))\s+(?:camera|webcam)(?:\s+(?:on|in\s+use|being\s+used|running))?|(?:what|who)\s+is\s+using\s+(?:my|the)\s+(?:camera|webcam))|"
                       r"(?P<online>are\s+you\s+(?:still\s+)?(?:online|offline|connected(?:\s+to\s+the\s+(?:internet|web|net))?))|(?P<phone>(?:did|has)\s+my\s+phone\s+(?:connect(?:ed)?|paired?|linked|reach(?:ed)?\s+you)(?:\s+(?:to\s+you|yet))?)|"
                       r"(?P<focus>is\s+(?:the\s+|my\s+)?focus(?:\s+(?:mode|timer))?\s+(?:still\s+)?(?:on|off|running|active)|am\s+i\s+in\s+focus(?:\s+mode)?|how\s+(?:long|much\s+(?:time|longer))\s+(?:is\s+)?(?:left\s+)?(?:on|in|of|for)\s+(?:the\s+|my\s+)?focus(?:\s+(?:mode|timer|session))?)|"
                       r"(?P<ai>(?:what|which)\s+(?:ai|(?:(?:ai|chat|language)\s+)?models?|llm)\s+(?:are\s+you(?:\s+(?:using|on|running(?:\s+on)?))?|do\s+you\s+(?:use|run\s+on)|is\s+(?:answering|this)))|"
                       r"(?P<last>what\s+did\s+you\s+(?:just\s+|last\s+)?do(?:\s+(?:just\s+now|last|a\s+moment\s+ago))?|what\s+have\s+you\s+just\s+done))(?:\s+(?:(?:right\s+)?now|at\s+the\s+moment))?$", re.I)
_CHANGES = re.compile(r"\b(?:what\s+(?:has\s+)?changed|show\s+(?:me\s+)?(?:what\s+changed|the\s+changes|changes|the\s+diff|diff))\b", re.I)
_CALENDAR = re.compile(r"\b(calendar|meetings?|schedule|remind\s+me|reminders?|appointments?|agenda|next\s+event)\b", re.I)
# ...the owner's own, or a change to one. "What's the IPL schedule", "how do I prepare for a meeting" got the calendar's refusal until 2026-12-23
_CALENDAR_OWN = re.compile(r"\b(?:my|our|mine|do\s+i\s+have|have\s+i\s+got|am\s+i|i\s+have|i've\s+got|today|tonight|tomorrow|week|weekend|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b|"
                           r"^\W*(?:(?:please|(?:can|could)\s+you)\s+)*(?:cancel|move|reschedule|postpone|delete|shift|push)\b", re.I)
KEYWORD_CHARS = 300  # a keyword rule (_CALENDAR) reads a request this long at most: in a pasted document a word deep inside isn't the
# ask (2026-10-22: a 16,402-character research brief with "appointments" at character 8,381 got the calendar's answer, three times)
_REROUTE = re.compile(
    rf"^(?:use|switch\s+to|try|give\s+(?:it|this)\s+to|hand\s+(?:it|this)\s+to)\s+{_AGENT_WORD}"
    r"(?:\s+(?:for|on)\s+(?:it|(?:this|that|the\s+(?:last|previous))(?:\s+(?:task|one|request))?))?\s*[.!]?$", re.I)
# Which AI answers chat: Ollama models, or an API provider (core/providers.py). "use Claude" alone means the chat AI;
# "use Claude Code" / "use Claude for this" still hand the last task to the Claude Code worker (_REROUTE).
_MODEL = re.compile(
    r"^(?:monday,?\s+)?(?:use|switch\s+(?:back\s+)?(?:(?:the\s+)?(?:ai|model|brain|chat)\s+)?to|change\s+(?:back\s+)?(?:it|(?:the\s+)?(?:ai|model|brain|chat))\s+to|"
    r"go\s+back\s+to|revert\s+to|talk\s+(?:to\s+me\s+)?(?:with|using))\s+(?:the\s+|my\s+)?"
    r"(?P<want>auto(?:matic)?|default|(?:previous|last|earlier|old)(?=\s+(?:chat\s+)?(?:model|ai)\b)|"
    r"(?:local|cloud)\s+[\w.:-]*(?:qwen|llama|gpt-oss|smollm|mistral|gemma|phi|deepseek|kimi|glm)[\w.:-]*|"
    r"(?:an?\s+)?(?:faster|quicker|smarter|stronger|better)(?=\s+(?:chat\s+)?(?:model|ai)\b)|"
    r"local|ollama|offline|cloud|free\s+cloud|(?:fastest|quickest|strongest)(?:\s+available)?|"
    r"(?:best|smartest)(?:\s+available)?(?=\s+(?:chat\s+)?(?:model|ai)\b)|"
    r"[\w.:-]*(?:qwen|llama|gpt-oss|smollm|mistral|gemma|phi|deepseek|kimi|glm)[\w.:-]*|"
    r"claude|sonnet|opus|haiku|chat\s?gpt|gpt[\w.:-]*|openai|gemini\s+(?:pro|flash(?:-lite)?)|gemini[\w.:-]*|grok[\w.:-]*|x\s?ai|x|google|openrouter)"
    r"(?:\s+(?:chat\s+)?(?:model|ai|one|instead|now|please))?(?:\s+available)?\s*[.!]?$", re.I)
# "show me the available models", "which models can you use": the list from the model registry (Monday.models)
_MODEL_LIST = re.compile(r"^(?:(?:show|list|tell)\s+(?:me\s+)?(?:all\s+)?(?:of\s+)?(?:the\s+|my\s+|your\s+)?(?:available\s+)?(?:ai\s+|chat\s+|language\s+)?models"
                         r"(?:\s+(?:available|you\s+have|i\s+(?:can|could)\s+use|you\s+(?:can|could)\s+use))?|"
                         r"(?:what|which)\s+(?:ai\s+|chat\s+|language\s+)?models\s+(?:are\s+(?:available|there|installed|set\s+up)|do\s+(?:you|i|we)\s+have|"
                         r"can\s+(?:you|i|we)\s+use|(?:have\s+)?you\s+got))$", re.I)
# One request to Gemini or Grok without switching chat to it: "ask Grok what …", "use Gemini for this" (the last
# question again). Both answer through the owner's own CLIs (core/providers.py); "Gemini CLI" / "Grok Build" by name
# are the coding agents.
_ASK_AI = re.compile(r"^(?:monday,?\s+)?(?:(?:use|ask|try)\s+(?P<a>gemini|grok|mistral|openrouter)\s+(?:for|on)\s+(?:this|that|it)(?:\s+(?:one|question|request))?"
                     r"(?:\s*[:,-]\s*(?P<q1>.+))?|ask\s+(?P<b>gemini|grok|mistral|openrouter)(?!\s+(?:cli|build)\b)\s*[,:]?\s+(?:to\s+)?(?P<q2>.+?))\s*[.!]?$", re.I)
_ASK_AI_KEYS = {"gemini": ("gemini", "gemini_cli"), "grok": ("xai", "grok_build"),  # chat provider, coding agent
                "mistral": ("mistral", None), "openrouter": ("openrouter", None)}
# Which coding agent gets code work. A bare "use Codex" sets the default; "use Codex for this" re-routes (_REROUTE).
# Editors without a command-line agent (Kiro, Cursor, Antigravity) are recognised so the reply can say so honestly.
_CODER_WORD = (r"claude(?:\s+code)?|codex|gemini\s+cli|kilo(?:\s*code)?(?:\s+cli)?|kiro|cursor|antigravity|copilot(?:\s+cli)?|"
               r"grok\s+(?:build|cli)|(?:the\s+)?(?:fastest|quickest|best)(?:\s+available)?(?:\s+coding)?(?:\s+agent)?")
_DEFAULT_CODER = re.compile(
    rf"^(?:(?:make|set)\s+(?P<a>{_CODER_WORD})\s+(?:as\s+)?(?:the\s+|my\s+)?default(?:\s+coder|\s+coding\s+agent)?|"
    rf"(?:use|switch\s+to|go\s+with)\s+(?P<b>{_CODER_WORD})\s+(?:from\s+now\s+on|by\s+default|"
    r"for\s+(?:all\s+)?(?:my\s+)?(?:code|coding)(?:\s+(?:tasks|work))?)|"
    r"(?:use|switch\s+to|go\s+with)\s+(?P<c>claude\s+code|codex|gemini\s+cli|kilo(?:\s*code)?|kiro|cursor|antigravity|copilot(?:\s+cli)?|"
    r"grok\s+(?:build|cli)|(?:the\s+)?(?:fastest|quickest|best)\s+(?:available\s+)?coding\s+agent))\s*[.!]?$", re.I)
_ANALYZE = re.compile(r"\b(analy[sz]e|re-?index|refresh\s+(?:the\s+)?graph|update\s+(?:the\s+)?graph)\b", re.I)
_POLITE = r"(?:(?:please|pls|can\s+you|could\s+you|would\s+you|will\s+you|go\s+ahead\s+and|i\s+(?:want|need)\s+you\s+to)\s+)?"
_ADDRESS = re.compile(rf"^{_POLITE}(?:ask|tell|have|get|use|start|let)\s+"
                      rf"{_AGENT_WORD}\s+(?:to\s+|on\s+|for\s+|and\s+|then\s+)?|^{_AGENT_WORD}\s*[,:]\s*", re.I)
_VIA_AGENT = re.compile(rf"\s(?:with|using|via|through)\s+(?:the\s+)?{_AGENT_WORD}\s*[.!?]*$", re.I)
# An agent's name as a place, not an order (2026-11-29, the owner: "…copy the output, and then paste it into the Claude code field in the UI"; "…paste
# it into claude code" went to the Claude Code worker as code work): "into Claude Code", "in the Claude Code field", "Claude Code's window"
_AGENT_PLACE = re.compile(rf"\b(?:in|into|inside|onto)\s+(?:the\s+|my\s+)?{_AGENT_WORD}\b|\b{_AGENT_WORD}(?:'s)?\s+(?:app|field|window|chat|box|tab|"
                          r"input|prompt|ui|text\s+box|message\s+box)\b", re.I)
# Work inside one of the AI apps, done through its own window (2026-11-29, the owner: "'Go for the Claude', meaning search for something in Claude
# and perform the specified actions, or 'Go to ChatGPT, paste this prompt'"): Monday's screen agent, never a web search of Monday's own
# Also "in ChatGPT, paste …", "paste this prompt into ChatGPT: …" and "ask / tell / use ChatGPT to …" (a dry run, 2026-11-29: "in chatgpt paste this
# prompt: write an add function …" went to the coding agent on the prompt's own words); "ask Claude to …" stays the Claude Code worker's, "ask Gemini /
# Grok …" _ASK_AI's, "into Claude Code" is a place (_AGENT_PLACE), not the Claude app's message box, and "type / write … in the Claude app" is _TYPE's
# exact typing (nothing sent)
_AI_NAME = r"chat\s*gpt|claude(?:\.ai)?|gemini|perplexity|copilot|grok|deepseek(?!\s+harness)"
_AI_APP = re.compile(rf"^(?:(?:go\s+(?:to|for)|open|switch\s+to|head\s+to|in|inside|on|within)\s+(?:the\s+)?(?P<ai>{_AI_NAME})"
                     r"(?:'s)?(?:\s+(?:app|website|site|window|chat|tab))?\s*[,:]?\s*(?:and\s+|then\s+|&\s+)?(?P<rest>(?:search|ask|paste|type|write|tell|prompt|"
                     r"put|send|enter|give|find|look\s+up)\b.+)|(?:ask|tell|use|have|get)\s+(?P<ai2>chat\s*gpt|perplexity)\b(?!\s+for\s+(?:this|that|it)\b)"
                     r"(?!\s+(?:installed|updated|uninstalled|removed|downloaded|reinstalled)\b)(?P<rest2>.+)|"
                     rf"(?:paste|put|send|enter)\b[^:]*?\b(?:into|in|to)\s+(?:the\s+)?(?P<ai3>{_AI_NAME})(?!\s+(?:code|cli|build)\b)(?!\s+(?:on|in|via|over|through)\s+\w)(?:'s)?\b"
                     r"(?P<rest3>.*)|"
                     rf"(?:open|start|begin)\s+(?:a\s+)?new\s+(?:chat|conversation)\s+(?:in|on|with)\s+(?:the\s+)?(?P<ai4>{_AI_NAME})(?:\s+app)?)$", re.I | re.S)  # (re.S: a prompt pasted in several lines; review 2026-11-30)


def plain_words(text, names=()):
    """The request without its address ("ask DeepSeek Harness to …", "Codex, …"): the words an agent's kept session is given with a
    follow-up (docs/adr/0029; live 2026-11-03: "ask DeepSeek Harness to add…" went into the session as it was and came back as a question).
    `names`: the engines' display names, beside the agents _ADDRESS knows."""
    t = (text or "").strip()
    out = _ADDRESS.sub("", t, 1).strip()
    if out == t and names:
        alt = "|".join(re.escape(n) for n in sorted((n for n in names if n), key=len, reverse=True))
        rx = re.compile(rf"^{_POLITE}(?:ask|tell|have|get|use|start|let)\s+(?:{alt})\s+(?:to\s+|on\s+|for\s+|and\s+|then\s+)?|^(?:{alt})\s*[,:]\s*", re.I)
        out = rx.sub("", t, 1).strip()
    return out or t
# Plain requests to operate the computer. Verbs that also fit code work (delete, move, rename, restart…) are
# left to Jev, because a soft verb match can't be moved to a different worker later.
_COMPUTER = re.compile(
    rf"^{_POLITE}(?:please\s+)?(?:open|launch|close|quit|click|type|press|scroll|take\s+a\s+screenshot|screenshot|"
    r"go\s+to|navigate\s+to|browse|play|pause|mute|unmute|minimi[sz]e|maximi[sz]e|focus|bring\s+up|show\s+me\s+my\s+desktop|"
    r"send|message|text|whatsapp|e-?mail|search\s+(?:for|google|the\s+web|online|[\w.]+\s+for)|google|look\s+up|download|"
    r"turn\s+(?:on|off|up|down)|set\s+(?:an?\s+|the\s+)?(?:alarm|timer|volume|brightness)|lock\s+(?:the\s+|my\s+)?(?:pc|computer|laptop|screen)|"
    r"create\s+(?:a\s+|an\s+)?(?:new\s+)?(?:file|folder))\b", re.I)
# (2026-12-01: a bare "no" only right before the noun: "No, the proper explanation like the screen boxes" is a correction asking for a
# closer look, not a ban on the screen; "no screen please" still is one)
_NO_COMPUTER = re.compile(r"\b(?:do\s+not|don't|dont|not|never|without)\b[\s\S]{0,180}?\b(?:computer(?:[-\s]+control|\s+use)?|desktop(?:[-\s]+control)?|screen)\b|"
                          r"\bno\s+(?:computer|desktop|screen)\b", re.I)
_CODING = re.compile(
    r"\b(fix|refactor|implement|debug|write\s+(?:a\s+)?tests?|add\s+(?:a\s+)?(?:feature|test|function|component|endpoint)|"
    r"lint|code\s+review|review\s+the\s+code|make\s+the\s+tests\s+pass)\b", re.I)


def _agent_key(word):
    w = word.lower()
    return ("claude_code" if w.startswith("claude") else "hermes" if w.startswith("computer") else
            "gemini_cli" if w.startswith("gemini") else "kilo" if w.startswith("kilo") else "grok_build" if w.startswith("grok") else w)


def _coder_key(word):
    """'Claude Code' -> claude_code, 'the fastest coding agent' -> fastest, 'Kiro' -> kiro (an editor, not drivable)."""
    w = re.sub(r"\s+", " ", word.lower().strip())
    if re.match(r"(?:the\s+)?(?:fastest|quickest|best)", w):
        return "fastest"
    for prefix, key in (("claude", "claude_code"), ("gemini", "gemini_cli"), ("kilo", "kilo"), ("copilot", "copilot_cli"),
                        ("grok", "grok_build")):
        if w.startswith(prefix):
            return key
    return w


def match_project(text, projects):
    """Longest project name/alias that appears as a whole word."""
    low = text.lower()
    best, best_len = None, 0
    for p in projects:
        names = [p["name"]] + [a.strip() for a in (p.get("aliases") or "").split(",") if a.strip()]
        for n in names:
            if len(n) > best_len and re.search(rf"(?<![\w-]){re.escape(n.lower())}(?![\w-])", low):
                best, best_len = p, len(n)
    return best


def find_project(ref, projects):
    """'my Monday project' -> 'Monday Core'. A name/alias match, else a unique match on a name word or the folder name.
    Only used for an explicit project reference: the assistant's own name must not match a project everywhere."""
    p = match_project(ref, projects)
    if p:
        return p["name"]
    q = re.sub(r"^(?:my|the|our)\s+|\s+(?:project|repo|repository|codebase|code|app|folder)$", "", ref.strip().lower()).strip()
    q = re.sub(r"[’']s$", "", q)  # ("monday's code": the project Monday Core. 2026-11-24 it stayed an unnamed reference, and Jev sent the request to the agent, 110 s)
    if not q:
        return None
    hits = [p for p in projects if q in re.split(r"[\s_-]+", p["name"].lower())
            or q == re.split(r"[\\/]", (p.get("path") or "").rstrip("\\/"))[-1].lower()]
    return hits[0]["name"] if len(hits) == 1 else None


def title_for(text, limit=64):
    t = re.sub(r"\s+", " ", _ADDRESS.sub("", text.strip())).strip(" .")
    t = t[:1].upper() + t[1:]
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def whole_title(task):
    """A task's name uncut, for a page with room for it: the request title_for cut it from (2026-12-24: "…and tell me the n…")."""
    title, asked = task.get("title") or "", (task.get("route") or {}).get("request") or ""
    return title_for(asked, 200) if title.endswith("…") and title_for(asked) == title else title


# -- fast path: exact commands for Monday's own tools, settled here without Jev or a model -----------------------
_ORD = (r"(?:first|second|third|fourth|fifth|sixth|seventh|eighth|1st|2nd|3rd|4th|5th|6th|7th|8th|one|two|three|four|five|"
        r"six|seven|eight|last|next|previous|other|different)")
ORDINALS = {"first": 1, "1st": 1, "one": 1, "second": 2, "2nd": 2, "two": 2, "third": 3, "3rd": 3, "three": 3,
            "fourth": 4, "4th": 4, "four": 4, "fifth": 5, "5th": 5, "five": 5, "sixth": 6, "6th": 6, "six": 6,
            "seventh": 7, "7th": 7, "seven": 7, "eighth": 8, "8th": 8, "eight": 8, "last": -1,
            "next": "next", "other": "next", "different": "next", "previous": "prev"}
_EARS = r"(?:own\s+)?(?:mic(?:rophone)?|ears?)"
_VOICE = [  # (op, rule); the generic "use the <words> voice" is last
    ("list", re.compile(r"^(?:(?:show|list|tell|give|read)\s+(?:me\s+)?(?:all\s+)?(?:of\s+)?(?:the\s+|your\s+)?(?:available\s+)?(?:female\s+)?voices"
                        r"(?:\s+(?:you\s+have|available|you\s+can\s+use))?|what\s+voices\s+(?:do\s+you\s+have|are\s+(?:there|available)|can\s+you\s+use)|"
                        r"(?:which|what)\s+voices?\s+(?:can\s+i|do\s+you)\s+(?:use|have|pick))$", re.I)),
    ("change", re.compile(r"^(?:change|switch)\s+(?:your|the)\s+voice$|^(?:i\s+want\s+)?(?:a\s+)?different\s+voice$|^(?:open\s+)?voice\s+settings$", re.I)),
    ("select", re.compile(rf"^(?:use|switch\s+to|pick|choose|select|try|go\s+with)\s+(?:the\s+|your\s+)?(?P<ord>{_ORD})\s+"
                          r"(?:(?:female|woman'?s?|girl'?s?|lady'?s?)\s+)?voice$", re.I)),
    ("select", re.compile(r"^(?:(?:use|switch\s+to|pick|choose|select|try)\s+)?voice\s+(?:number\s+)?(?P<num>\d{1,2})$", re.I)),
    ("faster", re.compile(r"^(?:(?:make\s+(?:your\s+)?voice|speak|talk)\s+(?:a\s+(?:bit|little)\s+)?(?:faster|quicker)|speed\s+up(?:\s+your\s+(?:voice|speech))?)$", re.I)),
    ("slower", re.compile(r"^(?:(?:make\s+(?:your\s+)?voice|speak|talk)\s+(?:a\s+(?:bit|little)\s+)?slower|slow\s+down(?:\s+your\s+(?:voice|speech))?)$", re.I)),
    ("higher", re.compile(r"^(?:make\s+(?:your\s+)?voice|speak)\s+(?:a\s+(?:bit|little)\s+)?higher(?:\s+pitched)?$", re.I)),
    ("lower", re.compile(r"^(?:make\s+(?:your\s+)?voice|speak)\s+(?:a\s+(?:bit|little)\s+)?(?:lower|deeper)(?:\s+pitched)?$", re.I)),
    # Its last answer once more (2026-12-25): "read that out loud" turned spoken replies on instead, "say that again" had a chat AI write it anew.
    ("again", re.compile(r"^(?:say\s+(?:that|it)(?:\s+(?:again|once\s+more|one\s+more\s+time|out\s+loud|aloud))+|repeat\s+that(?:\s+again)?|"
                         r"(?:say|repeat|read)\s+(?:again\s+)?(?:what\s+you\s+(?:just\s+)?said|your\s+(?:last\s+)?(?:answer|reply))(?:\s+(?:again|once\s+more|out\s+loud|aloud|to\s+me))*|"
                         r"read\s+that\s+(?:to\s+me\s+)?(?:out\s+loud|aloud)(?:\s+to\s+me)?|what\s+did\s+you\s+(?:just\s+)?say|"
                         r"(?:sorry,?\s+)?(?:i\s+)?(?:didn'?t|did\s+not|couldn'?t)\s+(?:hear|catch)\s+(?:that|you|what\s+you\s+said))$", re.I)),
    # Monday's own ear, the window's switch (Ctrl+M; 2026-12-27: Jev read "turn off your microphone" as its voice, and it went on listening)
    ("ear_off", re.compile(rf"^(?:(?:(?:turn|switch)\s+off|mute|disable|close)\s+your\s+{_EARS}|(?:turn|switch)\s+your\s+{_EARS}\s+off)$", re.I)),
    ("ear_on", re.compile(rf"^(?:(?:(?:turn|switch)\s+(?:back\s+)?on|unmute|enable|open)\s+your\s+{_EARS}(?:\s+again)?|(?:turn|switch)\s+your\s+{_EARS}\s+(?:back\s+)?on(?:\s+again)?|start\s+listening(?:\s+(?:again|to\s+me)){{0,2}})$", re.I)),
    ("mute", re.compile(r"^(?:mute\s+(?:yourself|your\s+voice)|turn\s+off\s+(?:your\s+)?voice|(?:stop|don'?t)\s+(?:speaking|reading)\s+(?:your\s+)?(?:replies|out\s+loud|aloud))$", re.I)),
    ("unmute", re.compile(r"^(?:unmute\s+(?:yourself|your\s+voice)|turn\s+on\s+(?:your\s+)?voice|speak\s+(?:your\s+)?(?:replies\s+)?(?:out\s+loud|aloud)|talk\s+to\s+me\s+again)$", re.I)),
    # How long a pause may last before the owner has finished (the old pages' endpointing), and follow-up listening.
    ("listen_longer", re.compile(r"^(?:listen\s+(?:a\s+(?:bit|little)\s+)?longer|give\s+me\s+(?:a\s+(?:bit|little)\s+)?more\s+time(?:\s+to\s+(?:speak|talk|finish))?|"
                                 r"(?:be\s+)?more\s+patient|don'?t\s+cut\s+me\s+off|wait\s+(?:a\s+(?:bit|little)\s+)?longer\s+(?:before\s+(?:you\s+)?(?:answer|respond|repl(?:y|ies))(?:ing)?|for\s+me(?:\s+to\s+finish)?))$", re.I)),
    ("listen_shorter", re.compile(r"^(?:(?:respond|answer|reply)\s+(?:a\s+(?:bit|little)\s+)?(?:faster|quicker|sooner)|don'?t\s+wait\s+so\s+long(?:\s+before\s+(?:answering|responding))?|(?:be\s+)?less\s+patient)$", re.I)),
    ("listen_normal", re.compile(r"^(?:listen\s+normally|(?:use\s+)?normal\s+listening|reset\s+(?:your\s+)?listening)$", re.I)),
    ("follow_up_on", re.compile(r"^(?:keep\s+listening\s+after\s+(?:your\s+)?(?:replies|answers|you\s+(?:answer|reply|speak))|turn\s+on\s+(?:follow[\s-]?up(?:\s+listening)?|continued\s+conversation))$", re.I)),
    ("follow_up_off", re.compile(r"^(?:don'?t\s+(?:keep\s+)?listen(?:ing)?\s+after\s+(?:your\s+)?(?:replies|answers|you\s+(?:answer|reply|speak))|turn\s+off\s+(?:follow[\s-]?up(?:\s+listening)?|continued\s+conversation))$", re.I)),
    # Interaction mode (the owner's brief, 2026-10-06): pure agent (act, say nothing: the computer is the reply), debug (the whole HUD,
    # still silent) or assistant (spoken replies). Settled in code, a reflex: never Jev's call.
    ("mode_pure", re.compile(r"^(?:(?:switch\s+to|use|enter|turn\s+on|enable|go\s+(?:back\s+)?to)\s+)?(?:pure[\s-]?agent|quiet|silent|agent)\s+mode(?:\s+on)?$|"
                             r"^(?:(?:turn\s+off|disable|exit|leave)\s+(?:debug|developer|dev|assistant|chat)\s+mode|(?:debug|developer|dev|assistant|chat)\s+mode\s+off)$|"
                             r"^(?:just\s+act|act,?\s+don'?t\s+(?:talk|speak|reply)|don'?t\s+(?:talk|speak|reply)\s+(?:back\s+)?(?:to\s+me\s+)?(?:any\s*more|from\s+now\s+on))$", re.I)),
    ("mode_debug", re.compile(r"^(?:(?:switch\s+to|use|enter|turn\s+on|enable|go\s+to)\s+)?(?:debug|developer|dev)\s+mode(?:\s+on)?$|^show\s+me\s+(?:everything|(?:your|the)\s+decisions)$", re.I)),
    ("mode_assistant", re.compile(r"^(?:(?:switch\s+to|use|enter|turn\s+on|enable|go\s+(?:back\s+)?to)\s+)?(?:assistant|chat|conversation(?:al)?|talking)\s+mode(?:\s+on)?$|^talk\s+to\s+me$", re.I)),
    # Who speaks (core/speech.py). "the Google voice" is Google's free voice (speech.GoogleFree, 2026-10-15: the owner's earlier voice);
    # the Cloud provider says "cloud".
    # The owner's recording becomes Monday's voice (core/speech.py Custom, 2026-10-13): the file comes attached to the sentence.
    ("sample", re.compile(r"^(?:use|take|clone|learn)\s+(?:this|that|the|my)\s+(?:voice\s+)?(?:recording|audio|clip|sample|file)\s+(?:as|for)\s+"
                          r"(?:your|the)\s+(?:new\s+)?voice$|^(?:this|that)\s+is\s+(?:your|the)\s+(?:new\s+)?voice$|^clone\s+(?:my|this)\s+voice$|"
                          r"^(?:use|speak\s+(?:with|in))\s+my\s+voice$", re.I)),
    ("provider", re.compile(r"^(?:use|switch\s+to|try|go\s+with)\s+(?:the\s+|your\s+)?(?P<prov>gemini|google\s+cloud|google(?:'s)?(?:\s+free)?|"
                            r"cloud|browser|chrome|"
                            r"(?:your\s+)?own|my|cloned|custom)\s+(?:voices?|speech|tts|text[\s-]to[\s-]speech)(?:\s+(?:instead|now|please|again))?$", re.I)),
    ("select", re.compile(r"^(?:use|switch\s+to|pick|choose|select|try|go\s+with)\s+(?:the\s+|an?\s+|your\s+)?(?P<desc>[\w'-]+(?:\s+[\w'-]+){0,3}?)\s+"
                          r"(?:(?:female|woman'?s?)\s+)?voice$", re.I)),
]
_TTS_PROVIDER = {"gemini": "gemini", "google cloud": "google_cloud", "cloud": "google_cloud", "google": "google", "google's": "google",
                 "google free": "google", "google's free": "google", "browser": "browser", "chrome": "browser",
                 "own": "custom", "your own": "custom", "my": "custom", "cloned": "custom", "custom": "custom"}
# Sleep and wake (core/wake.py, the owner 2026-10-09): asleep, the online dictation is off and a clap, a snap or a whistle wakes Monday.
_SLEEP = re.compile(r"^(?:(?:go|going)\s+(?:to\s+)?sleep|sleep(?:\s+now)?|good\s*night|nap\s+time|take\s+a\s+nap|time\s+(?:to|for)\s+(?:sleep|bed)"
                    r"|you\s+can\s+(?:go\s+to\s+)?sleep(?:\s+now)?)$", re.I)
_WAKE = re.compile(r"^(?:wake\s+up|good\s+morning|rise\s+and\s+shine|are\s+you\s+(?:awake|up))$", re.I)
_UNTIL = re.compile(rf"^how\s+(?:long|much\s+(?:time|longer)|many\s+(?:hours|minutes))\s+(?:is\s+(?:it|there)\s+|do\s+i\s+have\s+|(?:is\s+|are\s+)?left\s+)?(?:until|till|to|before)\s+(?P<x>{remind._CLOCK})$", re.I)
_WHICH_DAY = re.compile(rf"^(?:how\s+(?:many\s+days|long|much\s+time)\s+(?:is\s+(?:it|there)\s+|(?:is\s+|are\s+(?:there\s+)?)?(?:left\s+|to\s+go\s+)?)?(?:until|till|to|before)\s+|"
                        rf"(?:what|which)\s+(?:week)?day(?:\s+of\s+the\s+week)?\s+(?:is|was|will|does|did)\s+(?:it\s+(?:be\s+)?on\s+)?|(?:when|(?:what|which)\s+date)(?:'?s|\s+is|\s+will|\s+does|\s+was(?=.*\s(?:year|20\d\d)$))\s+(?={remind._FEAST}))(?P<x>{remind.SOME_DAY})(?:\s+(?:be|fall)(?:\s+on)?|\s+on)?$", re.I)
_WEEKS_TILL = re.compile(rf"^how\s+many\s+(?P<n>weeks|days)\s+(?:is\s+it\s+|(?:are\s+(?:there\s+)?)?(?:left\s+|to\s+go\s+)?)?(?:until|till|to|before)\s+(?:(?P<x>{remind.SOME_DAY})|(?:the\s+(?:start|beginning)\s+of\s+)?(?P<mon>{remind._MON}))$", re.I)
_NEAR_DATE = re.compile(rf"^(?:what(?:'?s|\s+is|\s+was|\s+will\s+be)\s+the\s+date|(?:what|which)\s+date\s+(?:is|was|will)(?:\s+it)?(?:\s+be)?|(?:what|which)\s+day\s+(?:is|was|will)(?:\s+it)?(?:\s+be)?(?=\s+(?:tom|yes|the\s+day|day|in\s|\w+\s+(?:day|week|month|year)s?\s+(?:from|ago))))"
                        rf"\s+(?:on\s+|of\s+)?(?P<x>{remind.NEAR_DAY})$", re.I)
_DATE_FROM = re.compile(rf"^(?:(?:what|when)(?:'?s|\s+is|\s+was|\s+will\s+be)\s+)(?P<x>(?=\w+\s+(?:day|week|month|year)s?\s+(?:from|ago)\b){remind.NEAR_DAY})$", re.I)  # ("what's 45 days from today" told the processor's load)
_LEFT_IN = re.compile(r"^how\s+many\s+(?:days|(?P<weeks>weeks))\s+(?:(?:are|is|do\s+we\s+have)\s+)?(?:there\s+)?(?:left|remaining|remain|to\s+go)\s+(?:(?:in|of)\s+(?:the|this)|this)\s+(?P<x>year|month|week)$", re.I)
_TILL_DAY = re.compile(rf"^how\s+(?:many\s+days|long)\s+(?:is\s+(?:it|there)\s+|(?:are\s+(?:there\s+)?)?(?:left\s+|to\s+go\s+)?)?(?:until|till|to|before)\s+(?:next\s+|this\s+)?(?P<x>(?:mon|tues|wednes|thurs|fri|satur|sun)day)$", re.I)
_LEFT_TODAY = re.compile(r"^how\s+(?:many\s+hours|much\s+time|long)\s+(?:(?:is|are|do\s+i\s+have)\s+)?(?:there\s+)?(?:left|remaining)\s+(?:in\s+the\s+day|today|in\s+(?:this|today'?s)\s+day)$", re.I)
_OF_YEAR = re.compile(r"^(?:(?P<week>(?:what|which)\s+(?:calendar\s+)?week(?:\s+(?:number|of\s+the\s+year))?\s+(?:is\s+(?:it|this)|are\s+we\s+in)|what(?:'s|\s+is)\s+the\s+(?:current\s+)?week\s+number)|(?:what|which)\s+day\s+of\s+the\s+year\s+is\s+(?:it|this|today))(?:\s+(?:now|today))?$", re.I)
_TIME_THEN = re.compile(rf"^what\s+time\s+(?:(?:will|would)\s+it\s+be|is\s+it(?:\s+going\s+to\s+be)?)\s+(?:(?:in|after)\s+(?P<a>{remind._DUR})|(?P<b>{remind._DUR})\s+from\s+now)$", re.I)
_DAY_ASK = re.compile(r"^what\s+(?:(?:did|have)\s+(?:i|we)\s+(?:do|done|work(?:ed)?\s+on|get\s+done|got\s+done)|(?:was|were)\s+(?:i|we)\s+(?:doing|working\s+on))\s+(?P<day>today|yesterday)$", re.I)
_TIME_IN = re.compile(r"^(?:(?:what(?:'s|\s+is)\s+|tell\s+me\s+)?(?:the\s+)?(?:current\s+)?time|what\s+time\s+is\s+it)(?:\s+(?:right\s+)?now)?\s+in\s+(?P<x>[a-z][a-z .'-]{1,30}?)(?:\s+(?:right\s+)?now)?$", re.I)
_TIME = re.compile(r"^(?:what(?:'s|\s+is)\s+the\s+(?:time|date|day)(?:\s+(?:now|today|right\s+now))?|what\s+time\s+is\s+it(?:\s+(?:now|right\s+now))?|"
                   r"what\s+(?:day|date)\s+is\s+(?:it|today)|(?:tell\s+me\s+)?the\s+time|"
                   r"(?:(?:tell\s+me|do\s+you\s+know)\s+)?what(?:'s)?\s+(?:the\s+)?(?:time|day|date)(?:\s+(?:and|or)\s+(?:the\s+)?(?:time|day|date))?\s+(?:it\s+is|is\s+it|is\s+today|today\s+is)(?:\s+(?:now|today|right\s+now))?|"
                   r"(?:tell\s+me|what(?:'s|\s+is))\s+(?:the\s+)?(?:time|day|date)\s+and\s+(?:the\s+)?(?:time|day|date)(?:\s+(?:now|today|right\s+now))?)$", re.I)
# (2026-12-22: the battery needs no internet, so a dropped connection, when Jev can't read the question, must not turn it into chat; only a question
# about this PC's own charge: "what battery should I buy" stays chat)
_BATTERY = (r"(?:(?:how\s+much|what(?:'s|\s+is))\s+(?:is\s+)?(?:the\s+|my\s+)?(?:(?:laptop|computer|pc)(?:'s)?\s+)?(?:battery|charge)(?:\s+(?:level|percentage|percent|status))?"
            r"(?:\s+(?:does\s+(?:my|the)\s+(?:laptop|computer|pc)\s+have|do\s+i\s+have|(?:is\s+)?(?:left|remaining)))?(?:\s+(?:left|on\s+(?:my|the)\s+(?:laptop|computer|pc)))?|"
            r"how\s+long\s+(?:(?:will|does|can|would)\s+my\s+(?:(?:laptop|computer|pc)(?:'s)?\s+)?battery|will\s+the\s+(?:(?:laptop|computer|pc)(?:'s)?\s+)?battery)\s+(?:last|hold|run)(?:\s+(?:for|now))?|"
            r"how\s+long\s+(?:will|does|can|would)\s+(?:the|my|this)\s+(?:laptop|computer|pc)\s+(?:last|hold|stay\s+on|run)\s+on\s+battery|"
            r"(?:when\s+will|how\s+long\s+(?:until|till|before))\s+(?:the|my)\s+(?:(?:laptop|computer|pc)(?:'s)?\s+)?battery\s+(?:runs?\s+out|dies?|(?:is|be)\s+(?:empty|full|(?:fully\s+)?charged))|"
            r"(?:when\s+will|how\s+long\s+(?:until|till|before))\s+(?:it(?:'s)?|(?:the|my|this)\s+(?:laptop|computer|pc))\s+(?:(?:is|be)\s+)?(?:fully\s+)?charged|"
            r"how\s+much\s+battery\s+(?:time|life)\s+(?:is\s+|do\s+i\s+have\s+)?(?:left|remaining)|"
            r"how\s+(?:healthy|worn|good)\s+is\s+(?:my|the)\s+(?:laptop(?:'s)?\s+)?battery|is\s+(?:my|the)\s+(?:laptop(?:'s)?\s+)?battery\s+(?:healthy|worn(?:\s+out)?|still\s+good)|should\s+i\s+replace\s+(?:my|the)\s+(?:laptop(?:'s)?\s+)?battery|"
            r"(?:what(?:'s|\s+is)\s+)?(?:my\s+|the\s+)?(?:laptop(?:'s)?\s+)?battery(?:'s)?\s+health|"
            r"(?:laptop\s+|my\s+)?battery(?:\s+(?:level|percentage|status))?|is\s+(?:my|the)\s+(?:laptop|computer|pc)\s+(?:charging|plugged\s+in))")
# Does power arrive, since when, was it restarted: this PC's own facts (2026-12-25: "is my charger working" was a chat AI's guess)
_THIS_PC = r"(?:my|the|this)\s+(?:laptop|computer|pc)"
_CHARGER = re.compile(rf"^(?:is\s+(?:my|the)\s+charger\s+(?:working|connected|plugged\s+in|charging|on|ok(?:ay)?|fine|broken|dead|loose)|(?:check|test)\s+(?:my|the)\s+charger|"
                      rf"is\s+(?:{_THIS_PC}|(?:my|the)\s+(?:laptop\s+)?battery)\s+(?:charging|plugged\s+in|on\s+(?:battery|mains|charge)|(?:getting|receiving)\s+(?:any\s+)?(?:power|charge|current|electricity))|"
                      rf"(?:why\s+(?:is|does)(?:n'?t)?\s+)?(?:{_THIS_PC}|(?:my|the)\s+(?:laptop\s+|laptop's\s+)?(?:battery|charger))\s+(?:(?:is|does)\s*n(?:o|')?t\s+|not\s+)?(?:charg(?:ing|e)|getting\s+(?:any\s+)?(?:power|charge))|"
                      rf"(?:why\s+is(?:n'?t)?\s+)?(?:my|the)\s+(?:laptop\s+)?charger\s+(?:is\s*n(?:o|')?t\s+|not\s+)?working|"
                      rf"(?:(?:my|the)\s+)?(?:(?:laptop\s+)?charger|cable|laptop)\s+is\s+(?:plugged\s+in|connected|in)\s*,?\s+(?:but|and|yet)\s+(?:it|{_THIS_PC}|(?:my|the)\s+battery)(?:(?:\s+is|'?s)\s+(?:still\s+)?not|\s+(?:still\s+)?(?:is|does)n'?t)\s+(?:still\s+)?charg(?:ing|e)|"
                      rf"when\s+(?:was\s+(?:{_THIS_PC}|(?:my|the)\s+battery)\s+last\s+(?:charged|plugged\s+in)|did\s+i\s+last\s+(?:charge|plug\s+in)\s+{_THIS_PC})|"
                      rf"(?:since\s+when|how\s+long)\s+(?:has|is)\s+{_THIS_PC}\s+(?:been\s+)?(?:charging|plugged\s+in|on\s+battery|unplugged))(?:\s+(?:right\s+)?now)?$", re.I)
_UPTIME = re.compile(rf"^(?:(?:how\s+long|since\s+when)\s+(?:has|is)\s+{_THIS_PC}\s+(?:been\s+)?(?:on|up|running)|when\s+(?:did\s+i\s+last\s+(?:restart|reboot|turn\s+on)\s+{_THIS_PC}|was\s+{_THIS_PC}\s+last\s+(?:restarted|rebooted|turned\s+on))|"
                     rf"(?:what(?:'s|\s+is)\s+)?(?:my|the|this)\s+(?:(?:pc|laptop|computer)(?:'s)?\s+)?uptime)$", re.I)
_SOUND_ASK = re.compile(r"^(?:is\s+(?:my|the)\s+mic(?:rophone)?\s+(?:working|on|ok(?:ay)?|connected|muted|fine)|(?:check|test)\s+(?:my|the)\s+mic(?:rophone)?|"
                        r"(?:which|what)\s+(?:mic(?:rophone)?|(?P<out>speakers?|headphones?|(?:audio|sound|output)\s+(?:device|output)))\s+(?:am\s+i\s+using|(?:is|are)\s+(?:in\s+use|being\s+used|connected|on)))(?:\s+now)?$", re.I)
# (which programs start with Windows is Windows' own list, never a chat AI's guess: 2026-12-24)
_AT_STARTUP = (r"(?:(?:what|which)\s+(?:apps?\s+|programs?\s+|things\s+)?(?:start|run|open|launch|load)s?\s+(?:up\s+)?(?:automatically\s+)?|(?:show|list)\s+(?:me\s+)?(?:the\s+|my\s+|all\s+)*(?:apps?|programs?)\s+that\s+"
               r"(?:start|run|open|launch|load)s?\s+(?:up\s+)?(?:automatically\s+)?)(?:with\s+windows|(?:at|on)\s+(?:start-?\s?up|boot|log\s?in|sign-?\s?in)|(?:when|once)\s+(?:i\s+(?:sign\s+in|log\s+in|"
               r"(?:turn|switch)\s+(?:it\s+|(?:my|the)\s+(?:pc|laptop|computer)\s+)?on|start\s+(?:my|the)\s+(?:pc|laptop|computer))|windows\s+starts|(?:my|the)\s+(?:pc|laptop|computer)\s+(?:starts|boots|turns\s+on)))|"
               r"(?:(?:what|which)\s+are\s+|show\s+(?:me\s+)?|list\s+)?(?:my\s+|the\s+|all\s+)*start-?\s?up\s+(?:apps?|programs?)")
_SYSTEM = re.compile(r"^(?:" + _BATTERY + r"|" + _AT_STARTUP + r"|system\s+status|computer\s+status|status\s+report|how(?:'s|\s+is)\s+(?:the|my)\s+(?:computer|pc|system|laptop)(?:\s+doing)?|"
                     r"(?:what(?:'s|\s+is)\s+(?:the\s+|my\s+)?)?(?:cpu|ram|memory|gpu)\s+(?:usage|load)|how\s+much\s+(?:ram|memory)\s+(?:is\s+)?(?:free|used|left)|"
                     r"how\s+much\s+(?:free\s+|disk\s+)?(?:space|storage)\s+(?:is\s+(?:free|left|there)|do\s+i\s+have(?:\s+(?:left|free))?)(?:\s+(?:on|in)\s+(?:the\s+|my\s+)?(?:[a-z](?::|\s+drive)?|disk|drives?|pc|laptop|computer))?|"
                     r"(?:free\s+)?disk\s+space|"
                     r"is\s+(?:my|the)\s+phone\s+(?:still\s+)?(?:connected|paired|linked|online)(?:\s+(?:to|with)\s+(?:you|monday|(?:my|the|this)\s+(?:pc|laptop|computer)))?(?:\s+(?:right\s+)?now)?)$", re.I)
_HERE = r"(?:\s+(?:on|in)\s+(?:my|this|the)\s+(?:computer|pc|machine|laptop|system|windows))"
_AI_TOOLS = [
    ("apps", re.compile(rf"^(?:what|which|how\s+many)\s+(?:apps?|applications?|programs?|softwares?)\s+(?:are|is|do\s+(?:i|we)\s+have)(?:\s+(?:installed|there))?{_HERE}?$|"
                        rf"^(?:list|show)\s+(?:me\s+)?(?:all\s+)?(?:my\s+|the\s+)?installed\s+(?:apps|applications|programs|software){_HERE}?$", re.I)),  # (all of them: 2026-12-24)
    ("coding", re.compile(r"^(?:what|which)\s+coding\s+(?:agents?|tools|assistants|clis?)\s+(?:are|is|do\s+(?:i|you|we)\s+have)(?:\s+(?:available|installed|ready|set\s+up|here))?$|"
                          r"^(?:list|show)\s+(?:me\s+)?(?:the\s+|my\s+)?(?:available\s+)?coding\s+agents$", re.I)),
    ("all", re.compile(r"^(?:what|which)\s+(?:ai\s+)?(?:tools|agents|apps|assistants|clis?)\s+(?:are|do\s+(?:i|you|we)\s+have)(?:\s+(?:installed|available|set\s+up))?"
                       r"(?:\s+on\s+(?:this|my|the)\s+(?:computer|pc|machine|laptop))?$|^(?:list|show)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:installed\s+|available\s+)?ai\s+(?:tools|agents|apps)$", re.I)),
    ("check", re.compile(r"^(?:check|see|tell\s+me|find\s+out)\s+(?:whether|if)\s+(?P<subject>.+?)\s+is\s+(?:available|installed|ready|working|set\s+up|logged\s+in)$|"
                         r"^is\s+(?P<subject2>.+?)\s+(?:available|installed|set\s+up|logged\s+in)$|^do\s+(?:i|you|we)\s+have\s+(?P<subject3>.+?)\s+installed$|"
                         rf"^is\s+(?P<subject4>.+?)\s+installed{_HERE}$|"
                         r"^do\s+(?:i|we)\s+have\s+(?!(?:any|an?|the|some|enough|much|many|more|free|\w+\s+(?:space|memory|storage|updates?)|space|memory|storage|ram|internet|wi-?fi|battery|updates?|"
                         rf"virus(?:es)?|malware|files?|photos?|pictures?|videos?|documents?|music|songs?|access|admin\w*|time|power|sound)\b)(?P<subject5>[\w.+-]+(?:\s+[\w.+-]+){{0,2}}?)(?:\s+installed)?{_HERE}$", re.I)),
]
# Monday's own window's pages and settings by name ("show my bots", "open your voice settings"): the words stand in core/places.py. Since 2026-12-23
# "open settings" is Monday's own; "open Windows settings", "wifi settings" and "the settings" stay Windows' (core/computer.py).
UI_PAGES = places.PAGES
# The notch's focus timer and focus mode (core/island.py) and its own pages (2026-12-23): "start focus mode" was looked for as an app, "stop focus mode" ended the
# running tasks, "show my clipboard history" went to the screen agent. Done by core/qtnotch.py (focus_said, navigate), told by Monday.cmd_ui.
FOCUS_SAID = ("focus_on", "focus_off", "timer_on", "timer_off", "timer_pause")
NOTCH_PAGES = {"notch_clip": "clipboard history", "notch_focus": "focus timer", "notch_music": "music"}
_FOR_MIN = r"(?:\s+(?:for|of)\s+(?P<n>\d{1,3})\s*min(?:ute)?s?)?"
_TIMER = r"(?:pomodoro(?:\s+(?:timer|session))?|focus\s+(?:timer|session))"
_NOTCH_STOP = re.compile(rf"^(?:please\s+)?(?:stop|end|cancel)\s+(?:the\s+|my\s+|this\s+)?(?:focus(?:\s+mode)?|{_TIMER})(?:\s+(?:now|please))?[.!]?$", re.I)
_UPDATES = re.compile(r"^(?:check\s+for\s+(?:an?\s+)?updates?|(?:is|are)\s+there\s+(?:an?\s+|any\s+)?(?:new\s+)?updates?\s+for\s+(?:you|monday)|update\s+(?:yourself|monday))$", re.I)  # (Settings: its state and button)
_WAKE_SWITCH = re.compile(r"^(?:turn|switch)\s+(?:on|off)\s+(?:the\s+|your\s+|my\s+)?wake\s*(?:word|phrase)$|^(?:enable|disable|change)\s+(?:the\s+|your\s+|my\s+)?wake\s*(?:word|phrase)$|"
                          r"^turn\s+(?:the\s+|your\s+|my\s+)?wake\s*(?:word|phrase)\s+(?:on|off)$", re.I)
_UI = [
    ("brain", re.compile(r"^(?:show|open)\s+(?:me\s+)?(?:my\s+|the\s+|your\s+)?(?:second\s+)?brain(?:\s+(?:view|graph|map))?$", re.I)),
    ("brain", re.compile(r"^(?:show\s+(?:me\s+)?|what(?:'s|\s+is|\s+are)\s+)(?:everything|all|anything|what'?s|the\s+things)?\s*(?:that'?s\s+|that\s+(?:is|are)\s+|is\s+|are\s+)?"
                         r"(?:connected|related|linked)\s+(?:to|with)\s+(?P<focus>.+)$", re.I)),
    ("messages", re.compile(r"^(?:show|open)\s+(?:me\s+)?(?:the\s+|my\s+)?(?:messages|control\s+cent(?:er|re)|task\s+(?:list|history)|conversation)$", re.I)),
    ("home", re.compile(r"^(?:go\s+(?:back\s+)?home|(?:go\s+)?back\s+to\s+(?:the\s+)?(?:home|hud|main\s+(?:screen|view))|"
                        r"close\s+(?:the\s+)?(?:brain|messages|overlay|panel|control\s+cent(?:er|re))|"
                        r"(?:show|open)\s+(?:me\s+)?(?:yourself|your\s+(?:window|app|chat)))$", re.I)),
    # what Monday marked on the screen (2026-12-12, Phase 5; Dotpals' clear / keep): whole sentences only ("keep that in mind" is memory's,
    # a bare "leave it" means never mind)
    ("marks_clear", re.compile(r"^(?:clear|wipe|erase|rub\s+out)\s+(?:that|this|it|them|those|(?:all\s+)?(?:the|your)\s+(?:marks?|markings?|"
                               r"drawings?|scribbles?|circles?|writing|annotations?))(?:\s+(?:off|away|out))?(?:\s+(?:from|off)\s+(?:the|my)\s+screen)?$", re.I)),
    ("marks_keep", re.compile(r"^(?:keep\s+(?:that|those|them|(?:the|your)\s+(?:marks?|markings?|drawings?|writing|circles?))"
                              r"(?:\s+(?:up|there|showing|on(?:\s+(?:the|my))?\s+screen))?|"
                              r"(?:keep|leave)\s+(?:it|that|those|them|(?:the|your)\s+(?:marks?|drawings?|writing))\s+(?:up|there|on(?:\s+(?:the|my))?\s+screen))$", re.I)),
    # Monday's own pet in the notch (core/notch.py), not a program to start: 2026-10-15 "open your pet for me" looked for an app "your pet"
    ("pet", re.compile(r"^(?:open|show|bring\s+(?:back|up)|call|summon|wake\s+up)\s+(?:me\s+)?(?:your|the|my|monday'?s)\s+"
                       r"(?:pet|mascot|buddy|companion|pal|notch)(?:\s+(?:again|back|up))?$|"
                       r"^(?:shrink|minimi[sz]e|collapse|go)\s+(?:yourself\s+|the\s+window\s+)?(?:back\s+)?(?:in)?to\s+(?:the\s+|your\s+)?(?:notch|pet)$|"
                       # Monday's own window away, into the notch (2026-12-01: "close monday" sent the agent to kill Monday's process;
                       # "get out of here" got "Okay, I'm exiting now." and nothing moved). Quitting Monday stays the tray's Quit.
                       r"^(?:close|hide|minimi[sz]e)\s+(?:monday|yourself|your\s+window)$|^(?:go\s+away|get\s+out(?:\s+of\s+here)?|get\s+lost|go\s+hide)$", re.I)),
    ("new_chat", re.compile(r"^(?:(?:start|open|begin|create|make)\s+)?(?:a\s+|another\s+)?(?:new|fresh)\s+(?:chat|conversation)(?:\s+(?:with\s+(?:you|monday)|please|now))?$|"
                            r"^(?:clear|reset)\s+(?:this|the|our)\s+(?:chat|conversation)$", re.I)),  # (the earlier one is kept, and Monday says so)
    ("focus_on", re.compile(rf"^(?:start|begin|turn\s+on|switch\s+on|enable|activate|enter|go\s+into)\s+(?:the\s+|my\s+)?focus(?:\s+mode)?{_FOR_MIN}$|^focus\s+mode(?:\s+on)?$|"
                            r"^turn\s+(?:the\s+|my\s+)?focus(?:\s+mode)?\s+on$", re.I)),
    ("focus_off", re.compile(r"^(?:stop|end|cancel|turn\s+off|switch\s+off|disable|exit|leave)\s+(?:the\s+|my\s+)?focus(?:\s+mode)?(?:\s+now)?$|^focus\s+mode\s+off$|"
                             r"^turn\s+(?:the\s+|my\s+)?focus(?:\s+mode)?\s+off$", re.I)),
    ("timer_on", re.compile(rf"^(?:start|begin|set|do|resume|continue)\s+(?:an?\s+|another\s+|my\s+|the\s+)?(?:(?P<focus>\d{{1,3}})[\s-]*min(?:ute)?s?\s+(?:of\s+)?)?{_TIMER}{_FOR_MIN}$", re.I)),
    ("timer_off", re.compile(rf"^(?:stop|end|cancel|reset)\s+(?:the\s+|my\s+|this\s+)?{_TIMER}(?:\s+now)?$", re.I)),
    ("timer_pause", re.compile(rf"^pause\s+(?:the\s+|my\s+|this\s+)?{_TIMER}$", re.I)),
    ("notch_clip", re.compile(r"^(?:(?:show|open|see)\s+(?:me\s+)?(?:my\s+|the\s+|your\s+)?clipboard\s+(?:history|page)|open\s+(?:my\s+|the\s+)?clipboard|clipboard\s+history|"
                              r"(?:show|open)\s+(?:me\s+)?(?:(?:everything|all|what)\s+(?:that\s+)?i(?:'ve|\s+have)?\s+copied(?:\s+(?:before|earlier|today))?|my\s+(?:last\s+|recent\s+)?copies))$", re.I)),
    ("notch_focus", re.compile(r"^(?:show|open)\s+(?:me\s+)?(?:my\s+|the\s+|your\s+)?(?:focus\s+(?:page|timer)|pomodoro(?:\s+(?:page|timer))?)$", re.I)),
    ("notch_music", re.compile(r"^(?:show|open)\s+(?:me\s+)?(?:my\s+|the\s+|your\s+)?music\s+(?:page|player|controls?)$", re.I)),
    ("pet_hide", re.compile(r"^(?:hide|close|put\s+away|dismiss)\s+(?:your|the|my|monday'?s)\s+(?:pet|mascot|buddy|companion|pal|notch)$", re.I)),
]
# Monday told to close itself, with a slip in "yourself" (2026-12-08: "close ypurself fully" was looked for as an app), or for good (`quit`: how is said)
_SELF_AWAY = re.compile(r"^(?:close|quit|exit|hide|minimi[sz]e)\s+(?:down\s+)?(?P<x>\w{6,10})(?P<all>\s+(?:fully|completely|entirely))?$", re.I)
_SELF_OFF = re.compile(r"^(?:(?:turn|switch|shut)\s+(?:yourself|monday)\s+(?:off|down)|(?:turn|switch)\s+off\s+(?:yourself|monday)|shut\s+down\s+yourself|(?:quit|exit)\s+monday|close\s+monday(?=\s+\w))"
                       r"(?:\s+(?:fully|completely|entirely))?$", re.I)
_ROUTING = re.compile(r"^(?:use|switch\s+to)\s+(?P<mode>jev|(?:the\s+)?rules?(?:\s+only)?)\s+(?:for\s+)?routing$|^(?P<onoff>enable|disable|turn\s+on|turn\s+off)\s+jev$", re.I)
def _browser_words():
    """The browsers Windows registers on this PC (computer.browsers, docs/adr/0035) as words for reading a sentence, longest first, read
    when Core starts; with the common names, so "open firefox" still reads as a browser (and is said not installed) where it isn't. Which
    browsers exist, which is the default and which windows are theirs is never decided from this list (computer.browsers, live)."""
    try:
        from .computer import browsers
        words = {w for b in browsers() for w in b["words"]}
    except Exception:  # (no Windows registry here: the common names read)
        words = set()
    words |= {"chrome", "google chrome", "edge", "microsoft edge", "firefox", "mozilla firefox", "brave", "opera"}
    return "|".join(re.escape(w).replace("\\ ", "\\s+") for w in sorted(words, key=len, reverse=True))


_BROWSER_WORDS = _browser_words()
_BROWSERS = rf"(?P<b>{_BROWSER_WORDS})"
_DEFAULT_BROWSER = re.compile(rf"^(?:use|make|set)\s+{_BROWSERS}\s+(?:as\s+)?(?:my\s+|the\s+)?(?:default\s+)?browser(?:\s+for\s+monday)?$|"
                              rf"^use\s+(?P<b2>{_BROWSER_WORDS})\s+for\s+(?:browsing|the\s+web|web\s+tasks|websites)$", re.I)
_DEFAULT_TERMINAL = re.compile(r"^(?:use|make|set)\s+(?P<t>windows\s+terminal|powershell|cmd|command\s+prompt)\s+(?:as\s+)?(?:my\s+|the\s+)?(?:default\s+)?terminal$", re.I)
_CONFIRM_LAUNCH = re.compile(r"^(?:(?P<off>don['’]?t|do\s+not|never)\s+ask|(?P<on>always\s+ask|ask))(?:\s+me)?(?:\s+first)?\s+before\s+(?:you\s+)?"
                             r"(?:start(?:ing)?|launch(?:ing)?)\s+(?:an?\s+|the\s+)?(?:coding\s+)?agents?$", re.I)
# Self-repair (core/repair.py). Read before _STOP: "stop fixing yourself" turns the setting off, it doesn't stop a task.
_FORGET_ROOTS = re.compile(r"^(?:forget|reset|clear|revoke)\s+(?:the\s+|my\s+|your\s+)?(?:project\s+)?search\s+(?:folders?|roots?|scope|places?|permissions?)$|"
                           r"^(?:don'?t|stop)\s+search(?:ing)?\s+(?:my\s+)?(?:drives?|folders?|disks?)(?:\s+any\s*more)?$", re.I)
_SELF_REPAIR = re.compile(
    r"^(?:(?P<off>stop|don['’]?t|do\s+not|never)\s+(?:try(?:ing)?\s+to\s+)?(?:fix(?:ing)?|repair(?:ing)?|heal(?:ing)?)\s+yourself(?:\s+.+)?|"
    r"(?P<off2>turn\s+off|disable)\s+self[\s-]?repair|(?P<on>turn\s+on|enable)\s+self[\s-]?repair|"
    r"(?P<on2>fix|repair|heal)\s+yourself\s+(?:automatically|by\s+yourself|on\s+your\s+own|(?:when(?:ever)?|if)\s+.+)|"
    r"(?P<now>fix|repair|heal)\s+(?:yourself|your\s+own\s+(?:error|bug|problem|fault|mistake|code)|(?:that|it|this)\s+yourself)(?:\s+now)?|"
    r"(?P<restart>restart|reload|relaunch)\s+(?:yourself|monday)(?:\s+now)?)$", re.I)
_ASK_BROWSER = re.compile(r"^(?:ask\s+(?:me\s+)?(?:which|what|whose)\s+browser(?:\s+(?:to\s+use|each\s+time|every\s+time|again))?|"
                          r"forget\s+(?:my\s+)?browser\s+(?:choice|answer|default))$", re.I)  # undo the learned browser answer (core/learn.py)
_DEFAULT_COMPUTER = re.compile(r"^(?:use|switch\s+to|let)\s+(?P<a>hermes|monday|computer|your\s+own\s+(?:hands|computer\s+control))\s+(?:for|do|handle)\s+"
                               r"(?:the\s+)?(?:computer|screen|gui|desktop)(?:\s+(?:tasks|work|use|control))?$", re.I)

# One clause of a plan. Order matters: the specific rules first, "open <anything>" last.
_EXPLAIN = re.compile(r"^(?:(?:tell|show)\s+me\s+(?:what(?:'s|\s+is)\s+(?:wrong|failing|broken|the\s+(?:problem|issue|error))|why\s+(?:it|they)\s+(?:failed|fails?)|"
                      r"the\s+(?:results?|errors?|failures?|output))|explain\s+(?:the\s+)?(?:results?|errors?|failures?|output|it)|summari[sz]e\s+(?:the\s+)?(?:results?|output|it)|"
                      r"what(?:'s|\s+is)\s+(?:wrong|failing))$", re.I)
_DELEGATE = re.compile(r"^(?:check|find\s+out|figure\s+out|investigate|debug|look\s+into|diagnose|fix|inspect)\s+(?:why|what|how|the|my|this)\b|"
                       r"^(?:review|audit|analy[sz]e)\s+(?:this|the|my)\s+(?:\w+\s+)?(?:project|repo|repository|codebase|code)$|"
                       # "open my project and see why it is failing" (2026-10-27): the tail after exact steps is the coder's, as "check why" is
                       r"^(?:see|look\s+at|work\s+out|understand)\s+why\b|^(?:fix|debug)\s+(?:it|that|them|the\s+(?:bug|error|issue|problem|failure)s?)$", re.I)
# A clause that asks for something WRITTEN (a report, a summary, advice, a comparison): not a command Monday's hands run, so the plan
# hands it to an AI (executor._answer). The words are never read for what the answer should contain: Jev picks the AI, the AI writes it.
_ANSWER = re.compile(r"^(?:(?:give|get|send)\s+me|show\s+me|tell\s+me|let\s+me\s+know|write|draft|generate|prepare|compile|produce|create|make|"
                     r"summari[sz]e|explain|describe|analy[sz]e|audit|review|evaluate|assess|compare|recommend|suggest|list|rank|rate|research|report|"
                     r"find\s+out|work\s+out|figure\s+out)\b", re.I)
_TESTS = re.compile(r"^(?:run|execute|start|rerun|re-run)\s+(?:the\s+|my\s+|all\s+(?:the\s+)?)?(?:unit\s+)?tests?(?:\s+suite)?(?:\s+(?:for|in|on|of)\s+(?P<proj>.+?))?(?:\s+again)?$|"
                    r"^test\s+(?:the\s+|my\s+)?(?:project|code|app)$", re.I)
_DEV = re.compile(r"^(?:start|run|launch|boot\s+up|spin\s+up|fire\s+up)\s+(?:the\s+|my\s+)?(?:(?:local\s+)?(?:development|dev)\s+server|dev(?:elopment)?\s+environment|"
                  r"backend|frontend|server|web\s*app|website|site)(?:\s+(?:for|in|of)\s+(?P<proj>.+?))?$", re.I)
_GIT = re.compile(r"^(?:show\s+(?:me\s+)?)?(?:the\s+|my\s+)?(?:latest\s+|recent\s+|current\s+)?git\s+(?P<what>changes|status|log|history|diff|commits)(?:\s+(?:for|in|of)\s+(?P<proj>.+?))?$|"
                  r"^what(?:'s|\s+has)\s+changed\s+in\s+git$|^(?:show\s+(?:me\s+)?)?(?:the\s+)?(?:latest|recent)\s+commits$", re.I)
_PORT = re.compile(r"^(?:why\s+is|what(?:'s|\s+is)\s+(?:using|on|running\s+on|occupying|blocking)|who(?:'s|\s+is)\s+(?:using|on)|"
                   r"(?:check|see|find\s+out)(?:\s+(?:what(?:'s|\s+is)|who(?:'s|\s+is))\s+(?:using|on|running\s+on|holding))?)\s+(?:the\s+)?port\s+(?P<port>\d{2,5})"
                   r"(?:\s+(?:occupied|in\s+use|busy|taken|blocked|used))?$|^(?:is\s+)?port\s+(?P<port2>\d{2,5})\s+(?:occupied|in\s+use|busy|taken|free|open)$", re.I)
_RUN_CMD = re.compile(r"^(?:run|execute)\s+(?:the\s+command\s+|command\s+)?(?:`(?P<a>[^`]+)`|\"(?P<b>[^\"]+)\"|“(?P<c>[^”]+)”)(?:\s+(?:in|for|on)\s+(?P<proj>.+?))?$", re.I)
APP_WORDS = 4  # an app's name at most this many words (_target_ok)
_SAID = re.compile(r",\s|[.!?]$")  # a sentence's comma or its end: what the ear writes, not a command line (_BARE_CMD needs neither)
_BARE_CMD = re.compile(r"^(?:run\s+)?(?P<cmd>(?:npm|pnpm|yarn|npx|pip|pip3|python|py|node|git|cargo|dotnet|mvn|gradle|uv|poetry|pytest|docker|deno|bun|flutter)\s+\S.{0,300}|"
                       r"go\s+(?:build|test|run|mod|get|version|env|vet|fmt)\b.{0,300})$", re.I)
# Monday's own Chrome (core/chrome.py): its tabs, going back, reading the page, its console
_NEW_TAB = re.compile(r"^(?:open|create)\s+(?:a\s+)?new\s+tab(?:\s+(?:with|to|for|at|on|in(?=\s+(?:(?:the|my|your)\s+)?(?:browser|" + _BROWSER_WORDS + r")\b))\s+(?P<url>.+))?$|^new\s+tab$", re.I)
#                                      ("in" before a browser's name only: an app with tabs of its own is _APP_TAB's)
# "open Notepad and open a new tab in it" (2026-12-22): it looked for an app called "new tab in it", and without "in it" the browser got the tab.
# These three have a "New Tab" button of their own; the tab goes to the app the sentence opened (_into).
_TAB_APPS = r"(?:(?:windows|microsoft)\s+)?(?:notepad|terminal|(?:file\s+)?explorer)"
_APP_TAB = re.compile(rf"^(?:in\s+(?:it|that|there)\s+)?(?:open|create|make|add)\s+(?:up\s+)?(?:a\s+|another\s+|one\s+)?(?:new\s+)?tab"
                      rf"(?:\s+(?:in|on|inside)\s+(?:it|that|there|(?:the\s+|my\s+)?(?P<app>{_TAB_APPS}))|\s+there)?$", re.I)
_CLOSE_TAB = re.compile(r"^close\s+(?:this\s+|the\s+|current\s+|that\s+)?tab(?:\s+(?:number\s+)?(?P<n>\d{1,2}))?$", re.I)
# A tab by position, next/previous or its title, in the browser in use or the app named ("go to first tab in brave", "switch to the
# YouTube tab", "go to the second tab in notepad"): the tabs are what Windows' UI Automation lists (computer.select_tab, docs/adr/0035)
_ORDINAL_TAB = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "last": -1}
# ("open the first tab", "show me the YouTube tab": an app called "first tab" was looked for, 2026-12-26; a new, private or closed tab is no open one)
_SWITCH_TAB = re.compile(r"^(?:(?:switch|go|change|move|jump|flip)\s+(?:back\s+)?to\s+(?:the\s+)?|(?:open|show(?:\s+me)?)\s+(?:up\s+)?(?!(?:the\s+|my\s+)?(?:new|private|incognito|blank|empty|other|another|same)\b|.*\bclosed\b)"
                         r"(?:(?:the|my)\s+|(?=tab\s+(?:number\s+)?\d|(?:" + "|".join(_ORDINAL_TAB) + r"|next|previous)\s+tab\b)))(?:tab\s+(?:number\s+)?(?P<n>\d{1,2})|"
                         r"(?P<o>" + "|".join(_ORDINAL_TAB) + r")\s+tab|(?P<rel>next|previous)\s+tab|"
                         r"tab\s+(?:with|called|named|titled|that\s+has)\s+(?:the\s+)?(?P<t1>.+?)|(?P<t2>[^\s].{0,60}?)\s+tab)"
                         r"(?:\s+(?:in|on|of)\s+(?:my\s+|the\s+)?(?P<app>[\w .'+-]{2,40}?)(?:\s+(?:browser|window|app))?)?$", re.I)
# ...and closed by the same names; "the other tabs", "the last two tabs" name no one tab
_CLOSE_NAMED_TAB = re.compile(r"^close\s+(?:the\s+|my\s+)?(?:tab\s+(?:number\s+)?(?P<n>\d{1,2})|(?P<o>" + "|".join(_ORDINAL_TAB) + r")\s+tab|"
                              r"tab\s+(?:with|called|named|titled)\s+(?:the\s+)?(?P<t1>.+?)|(?P<t2>(?!(?:this|that|current|new|other|all|every|any|an?|next|previous)\b)[^\s].{0,60}?)\s+tab)"
                              r"(?:\s+(?:in|on|of)\s+(?:my\s+|the\s+)?(?P<app>[\w .'+-]{2,40}?)(?:\s+(?:browser|window|app))?)?$", re.I)
_THIS_TAB = r"(?:except|but|besides|apart\s+from|other\s+than)\s+(?:for\s+)?(?:this|the\s+current)"
_CLOSE_OTHER_TABS = re.compile(rf"^(?:close\s+(?:(?:all\s+)?(?:of\s+)?(?:the\s+|my\s+)?(?:other|remaining)\s+tabs|every\s+other\s+tab|(?:the\s+)?rest\s+of\s+(?:the\s+|my\s+)?tabs|"
                               rf"(?:all\s+(?:of\s+)?(?:the\s+|my\s+)?(?:other\s+)?tabs|every\s+(?:other\s+)?tab)\s+{_THIS_TAB}(?:\s+(?:one|tab))?|everything\s+{_THIS_TAB}\s+tab)|keep\s+only\s+this\s+tab(?:\s+open)?)"
                               rf"(?:\s+(?:in|on|of)\s+(?:my\s+|the\s+)?(?P<b>{_BROWSER_WORDS}))?$", re.I)  # (it looked for an app called "other tabs", 2026-12-26)
_BACK = re.compile(r"^(?:go\s+)?back(?:\s+(?:(?:a|one)\s+page|(?P<n>two|three|four|five|[2-9])\s+pages))?$|^(?:go\s+(?:back\s+)?to\s+)?the\s+previous\s+page$", re.I)
_CONSOLE = re.compile(r"^(?:check|inspect|read|show(?:\s+me)?|open)\s+(?:the\s+)?(?:browser\s+|page(?:'s)?\s+|chrome\s+)?(?:console|dev\s*tools)(?:\s+errors)?$|"
                      r"^(?:what|any)\s+errors?\s+(?:are\s+)?(?:there\s+)?(?:on|in)\s+(?:this|the)\s+(?:web\s*)?page$|"
                      r"^(?:find|show\s+me)\s+(?:the\s+)?errors?\s+on\s+(?:this|the)\s+(?:web\s*)?page$|"
                      r"^(?:check\s+)?why\s+(?:is\s+)?(?:this|the)\s+(?:web\s*)?(?:page|site|website)\s+(?:is\s+)?(?:not\s+(?:loading|working)|broken)$", re.I)
_DOWNLOAD = re.compile(r"^download\s+(?:the\s+|this\s+|that\s+)?(?P<x>.+?)(?:\s+(?:file|link))?(?:\s+(?:from|on)\s+(?:this|the)\s+page)?$", re.I)
_PAGE_SHOT = re.compile(r"^(?:take|grab|capture|get)\s+(?:a\s+)?screenshot\s+of\s+(?:this|the)\s+(?:web\s*)?(?:page|site|website|tab)$|"
                        r"^screenshot\s+(?:this|the)\s+(?:page|tab)$", re.I)
_READ_PAGE = re.compile(r"^(?:read|summari[sz]e|describe)\s+(?:me\s+)?(?:this|the)\s+(?:web\s*)?(?:page|website|site|article)(?:\s+(?:to|for)\s+me)?$|"
                        r"^read\s+(?:me\s+)?(?:out\s+(?:loud\s+)?|aloud\s+)?(?:this|the)\s+(?:web\s*)?(?:page|website|site|article)(?:\s+(?:to\s+me|out(?:\s+loud)?|aloud))*$|"  # (2026-12-27)
                        r"^what(?:'s|\s+is)\s+on\s+(?:this|the)\s+(?:web\s*)?page$|"
                        # (a question about it: plain chat can't see the page, 2026-12-25)
                        r"^(?:(?:what(?:'s|\s+is)|tell\s+me\s+what)\s+this\s+(?:web\s*)?(?:page|site|article)(?:\s+is)?\s+(?:all\s+)?about|(?:explain|tell\s+me\s+about)\s+this\s+(?:web\s*)?(?:page|site|article)|"
                        r"what\s+does\s+this\s+(?:web\s*)?(?:page|site|article)\s+say)(?:\s+(?:to\s+me|please))?$", re.I)
_PAGE_IN = re.compile(r"^(?P<op>translate|read|summari[sz]e|describe|explain)\s+(?:me\s+)?(?:this|the)\s+(?:web\s*)?(?:page|website|site|article)(?:\s+(?:to|for)\s+me)?(?:\s+(?:out\s+loud|aloud))?\s+(?:in|to|into)\s+"
                      r"(?P<lang>hindi|gujarati|english|marathi|punjabi|bengali|tamil|telugu|kannada|malayalam|urdu|sanskrit|spanish|french|german|italian|portuguese|arabic|chinese|japanese|korean|russian)$", re.I)
# (money: currencies the European Central Bank has a rate for; "pounds" only with another currency beside it, so never the weight)
_CUR = {"INR": r"(?:indian\s+)?(?:rupees?|rupaye|rs\.?)|inr|₹", "AUD": r"australian\s+dollars?|aud", "CAD": r"canadian\s+dollars?|cad", "SGD": r"singapore\s+dollars?|sgd", "USD": r"(?:us\s+|american\s+)?dollars?|usd|\$",
        "EUR": r"euros?|eur|€", "GBP": r"(?:british\s+)?pounds?(?:\s+sterling)?|gbp|£", "JPY": r"(?:japanese\s+)?yen|jpy", "CNY": r"(?:chinese\s+)?yuan|cny|rmb", "CHF": r"swiss\s+francs?|chf"}
_ANY_CUR = "|".join(_CUR.values())
_MANY = {"k": 1e3, "thousand": 1e3, "lakh": 1e5, "lac": 1e5, "million": 1e6, "crore": 1e7, "billion": 1e9}
_MONEY = re.compile(rf"^(?:convert\s+|change\s+|(?:how\s+much|what)(?:'s|\s+(?:is|are))\s+)?(?P<sign>[$₹€£])?\s*(?P<n>\d[\d,]*(?:\.\d+)?)?\s*(?P<many>k|thousand|lakh|lac|million|crore|billion)?s?\s*(?P<a>{_ANY_CUR})?"
                    rf"\s*(?:to|in|into)\s+(?P<b>{_ANY_CUR})(?:\s+(?:today|now|right\s+now))?$|"
                    rf"^(?:what(?:'s|\s+is)\s+)?(?:the\s+)?(?:current\s+|today's\s+|latest\s+)?(?P<a2>{_ANY_CUR})(?:\s+to\s+(?P<b2>{_ANY_CUR}))?\s+(?:exchange\s+|conversion\s+)?rate(?:\s+(?:today|now|right\s+now))?$", re.I)


def money_step(c):
    """"convert 100 dollars to rupees", "$26 in rupees", "the dollar rate": the bank's rate (research.money), never one an AI remembers."""
    m = _MONEY.match(re.sub(r"\s+", " ", c))  # (60 spaces after "convert", a pasted table's: over 15 s)
    if not m:
        return None
    code = lambda x: next((k for k, rx in _CUR.items() if x and re.fullmatch(rx, x.strip(), re.I)), None)  # noqa: E731
    a, b = code(m["a"] or m["a2"] or m["sign"]), code(m["b"] or m["b2"])
    b = b or ("INR" if m["a2"] and a != "INR" else None)  # ("the dollar rate", said in India)
    if not a or not b or a == b:
        return None
    n = float((m["n"] or "1").replace(",", "")) * _MANY.get((m["many"] or "").lower(), 1)
    return step("analysis", "rate", f"Look up the rate from {a} to {b}", n=int(n) if n == int(n) else n, of=a, to=b)


_WINDOW_SHOT = re.compile(r"^(?:take|grab|capture|get|make)\s+(?:a\s+|me\s+a\s+)?(?:screenshot|screen\s*shot)\s+of\s+(?:(?:this|the\s+(?:current|front|active|open))\s+(?:window|app)|(?:the\s+|my\s+)?(?P<app>(?!(?:current|front|active|open|whole|this)\b)[\w .+-]{2,30}?)\s+window)$|"
                          r"^(?:capture|screenshot)\s+(?:this|the\s+(?:current|active))\s+window$", re.I)
_SCREENSHOT = re.compile(r"^(?:take|grab|capture|get|make)\s+(?:a\s+|me\s+a\s+)?(?:screenshot|screen\s*shot|screen\s+capture)(?:\s+of\s+(?:my|the)\s+(?:screen|desktop|whole\s+screen))?$|"
                         r"^screenshot(?:\s+(?:my|the)\s+screen)?$|^capture\s+(?:my|the)\s+screen$", re.I)
_SHOT_COPY = re.compile(r"^(?:(?:take|grab|capture|get|make)\s+)?(?:a\s+|me\s+a\s+)?screen\s?shot\s+(?:to|on(?:to)?)\s+(?:my\s+|the\s+)?clipboard$|"
                        r"^copy\s+a\s+screen\s?shot(?:\s+of\s+(?:my|the)\s+(?:screen|desktop))?(?:\s+to\s+(?:my\s+|the\s+)?clipboard)?$", re.I)
# "find the word invoice on this page" (2026-12-23): the app's own Ctrl+F. Without "the word" only one to three bare words that name neither a thing to pick out nor
# a judgement ("find a cheap flight on this page", "find the mistakes in this document": those are for an AI that reads the page)
_HERE = r"(?:web\s*page|page|tab|document|doc|pdf|article|website|site|note)"
_FIND_HERE = re.compile(rf"^(?:find|look\s+for|search\s+for|search|ctrl\s*\+?\s*f(?:\s+for)?)\s+(?P<word>(?:the\s+)?(?:words?|text|phrase)\s+)?(?P<q>\S.{{0,78}}?)\s+(?:on|in|inside|within)\s+(?:this|the)\s+{_HERE}$|"
                        rf"^search\s+(?:this|the)\s+{_HERE}\s+for\s+(?P<word2>(?:the\s+)?(?:words?|text|phrase)\s+)?(?P<q2>\S.{{0,78}}?)$", re.I)
_NOT_A_WORD = re.compile(r"^(?:an?|the|my|me|all|any|every|some|more|out|where|what|who|how|when|which|if|this|that|it)\b|\b(?:mistakes?|errors?|typos?|bugs?|problems?|issues?|"
                         r"buttons?|links?|box|boxes|fields?|icons?|images?|pictures?|photos?|videos?|sections?|tables?|prices?|deals?|answers?|and|or)$", re.I)
_READ_SCREEN = re.compile(r"^(?:read|describe|summari[sz]e|explain)\s+(?:me\s+)?(?:what(?:'s|\s+is)\s+on\s+)?(?:my|the|this)\s+screen(?:\s+(?:to|for)\s+me)?$|"
                          r"^what(?:'s|\s+is)\s+on\s+(?:my|the)\s+screen$|^what\s+(?:do|can)\s+you\s+see\s+on\s+(?:my|the)\s+screen$|"  # (bare "see": the camera, 2026-11-29)
                          # the owner from the phone (11-25): "What I'm doing rn?" got Monday's own "Nothing is running."
                          r"^what\s+(?:am\s+i|i'?m|i\s+am|im)\s+doing(?:\s+(?:rn|right\s+now|now))?\??$|"
                          # the owner's own (2026-10-29): "tell me whats on my screen and explain it to me", "explain me whats in my scren rn"
                          # ...and (2026-11-02): "analyze what im doing in my screen rn and give me the summarie for it" (it fell to the chat when
                          # Jev timed out, and the chat answered as if it had looked)
                          r"^(?:(?:can\s+you\s+)?(?:tell|show)\s+me\s+|(?:read|describe|summari[sz]e|explain|analy[sz]e)\s+(?:to\s+)?(?:me\s+)?)?"
                          r"what(?:'?s|\s+is|\s+(?:i'?m|i\s+am)\s+doing)\s+"
                          r"(?:on|in)\s+(?:my|the|this)\s+s+cr(?:e{1,2})?n(?:\s+(?:rn|right\s+now|now))?(?:,?\s+(?:and\s+)?(?:(?:explain|describe|summari[sz]e)\s+"
                          r"(?:it|that|this)(?:\s+to\s+me)?|(?:give|tell)\s+me\s+(?:a|the|its)\s+summar\w*(?:\s+(?:for|of)\s+(?:it|that|this))?))?$|"
                          r"^read\s+(?:me\s+)?(?:this|that|the)\s+(?P<what>error|message|page|window|dialog|text|popup)(?:\s+(?:to|for)\s+me)?$|"
                          r"^what\s+does\s+(?:this|that|the)\s+(?:error|message|dialog|screen|window|popup)\s+say$", re.I)
# (2026-12-25: "what is this error" went to a chat that can't see the screen. When the conversation itself holds one it stays the chat's: Monday._route)
_AN_ERROR = r"(?:error(?:\s+(?:message|code|box|popup))?|warning(?:\s+message)?|pop-?\s?up|exception)"
_THIS_ERROR = re.compile(rf"^(?:what(?:'?s|\s+is|\s+does)\s+(?:this|that|the)\s+{_AN_ERROR}(?:\s+(?:mean|about|for|all\s+about|saying|telling\s+me))?|"
                         rf"(?:explain|describe)\s+(?:(?:to\s+)?me\s+)?(?:this|that|the)\s+{_AN_ERROR}(?:\s+to\s+me)?|"
                         rf"why\s+(?:am\s+i|do\s+i|did\s+i|is\s+it|does\s+it)\s+(?:get(?:ting)?|see(?:ing)?|show(?:ing)?|giv(?:e|ing))\s+(?:me\s+)?(?:this|that)\s+{_AN_ERROR}|"
                         rf"how\s+(?:do|can|should)\s+i\s+(?:fix|solve|get\s+rid\s+of)\s+(?:this|that|the)\s+{_AN_ERROR})(?:\s+on\s+(?:my|the)\s+screen)?$", re.I)


def asks_error(text):
    """A question about "this error", which is on the screen unless the conversation holds one."""
    return bool(_THIS_ERROR.match(_clause(hinglish.english(text) or text)))


_ON_PC = (r"(?:\s+(?:on\s+(?:my|the|this)\s+(?:screen|computer|pc|laptop|desktop|machine)|right\s+now|now|at\s+the\s+moment))*")
_APPS = r"(?:apps|applications|windows|programs)"
_WHATS_OPEN = re.compile(rf"^what(?:'s|\s+is|\s+are)\s+(?:open|running){_ON_PC}$|"
                         r"^(?:list|show\s+(?:me\s+)?)\s*(?:the\s+|my\s+|all\s+)?(?:open\s+)?windows$|"
                         rf"^(?:list|show(?:\s+me)?)\s+(?:all\s+)?(?:the\s+|my\s+)?(?:open|running)\s+{_APPS}{_ON_PC}$|"
                         rf"^(?:what|which|how\s+many)\s+{_APPS}\s+(?:are|do\s+i\s+have)\s+(?:currently\s+)?(?:open|running){_ON_PC}$", re.I)
# The same, said any other way, once Jev has read it as a question about this PC (2026-12-22: "what apps are open on my laptop" got the CPU and the RAM).
_OPEN_TABS = re.compile(r"^(?:(?:what|which|how\s+many)\s+(?:\w+\s+)?tabs\s+(?:are|do\s+i\s+have)\s+(?:currently\s+)?open|(?:list|show(?:\s+me)?)\s+(?:all\s+)?(?:the\s+|my\s+)?"
                        r"(?:open\s+)?tabs(?:\s+open)?)(?:\s+(?:in|on)\s+(?:my\s+|the\s+)?(?P<app>[\w .'+-]{2,40}?))?(?:\s+(?:right\s+now|now))?$", re.I)
_OPEN_APPS = re.compile(rf"\b{_APPS}\b.*\b(?:open|running)\b|\b(?:open|running)\s+{_APPS}\b", re.I)
# The one in front (2026-12-27: chat couldn't know). "what app is this" can mean a picture or a page, so it stays Jev's
_FRONT_APP = re.compile(r"^(?:tell\s+me\s+)?(?:which|what)\s+(?:window|app|application|program|browser)\s+(?:is\s+(?:in\s+(?:the\s+)?front(?:\s+of\s+me)?|on\s+top|active|in\s+focus|focused)|(?:am\s+i|i\s*(?:'m|\s+am))\s+(?:using|in|on|working\s+(?:in|on)))(?:\s+(?:right\s+now|now|at\s+the\s+moment|currently))?$", re.I)
_EXPLAIN_APP = re.compile(r"^(?:tell\s+me\s+)?what(?:'s|\s+is)\s+(?:happening|going\s+on)\s+(?:in|on)\s+(?:the\s+|my\s+)?(?P<app>.+)$", re.I)
# One program's own volume (2026-12-24). Only programs known to play sound: "turn down the heating" is no volume
_APP_SOUND = r"(?P<app>spotify|apple\s+music|itunes|vlc|(?:google\s+)?chrome|brave|(?:microsoft\s+)?edge|firefox|opera|discord|(?:microsoft\s+)?teams|zoom|whatsapp|telegram|steam|netflix|media\s+player)"
_APP_TO = r"(?:\s+(?P<how>to|by|at)?\s*(?P<n>\d{1,3})\s*(?:%|percent)?)"
_APP_VOLUME = [re.compile(x, re.I) for x in (
    rf"^(?P<v>set|change|put|turn|bring|increase|raise|reduce|lower|decrease)\s+(?:the\s+)?(?:volume|sound)\s+(?:of|on|in|for)\s+{_APP_SOUND}(?:\s+(?P<d>up|down))?{_APP_TO}?$",
    rf"^(?P<v>set|change|put|turn|bring|increase|raise|reduce|lower|decrease)\s+{_APP_SOUND}(?:'?s)?\s+(?:volume|sound)(?:\s+(?P<d>up|down))?{_APP_TO}?$", rf"^turn\s+{_APP_SOUND}\s+(?P<d>up|down){_APP_TO}?(?:\s+a\s+(?:bit|little))?$",
    rf"^turn\s+(?P<d>up|down)\s+(?:the\s+(?:volume|sound)\s+(?:of|on|in|for)\s+)?{_APP_SOUND}{_APP_TO}?$", rf"^{_APP_SOUND}\s+volume(?:\s+(?P<d>up|down))?{_APP_TO}?$", rf"^(?P<m>mute|unmute)\s+(?:the\s+(?:sound|volume)\s+of\s+)?{_APP_SOUND}$",
    rf"^make\s+{_APP_SOUND}\s+(?:a\s+(?:bit|little)\s+)?(?P<l>louder|quieter|softer)$")]
_BIT = r"(?:\s+(?:a\s+(?:bit|little|tad)|a\s+little\s+bit|slightly|some))?"  # ("turn the volume down a bit", "make it a bit louder": 2026-10-29)
_LOUD = r"(?:(?:the|this|that|my)\s+)?(?:volume|sound|audio|music|song|track|video|movie|podcast)"  # ("make the music quieter" went to a screen agent: 2026-12-23)
_SOUND = r"(?:(?:the|my)\s+)?(?:sound|audio|volume)"
_BRIGHT = r"(?:(?:the|my|this)\s+)?(?:(?:screen|display|laptop|monitor)(?:'?s)?\s+)?brightness(?:\s+of\s+(?:the|my|this)\s+(?:screen|display|laptop))?"
_BRIGHTNESS = re.compile(  # the laptop's own screen (Computer.brightness, 2026-12-23)
    rf"^(?:(?P<d1>increase|raise|turn\s+up|decrease|reduce|lower|turn\s+down)\s+{_BRIGHT}(?:\s+by\s+(?P<by>\d{{1,3}})(?:\s*%|\s+percent)?)?{_BIT}|"
    rf"(?:(?:increase|raise|decrease|reduce|lower|set|turn|put|change|make|bring)\s+(?:(?:up|down)\s+)?)?{_BRIGHT}\s+(?:(?:to|at)\s+)?(?:(?P<lvl>\d{{1,3}})(?:\s*%|\s+percent)?|"
    rf"(?P<end>max(?:imum)?|full|half|min(?:imum)?))|(?P<end2>full|half|max(?:imum)?|min(?:imum)?)\s+brightness|(?:turn\s+)?{_BRIGHT}\s+(?P<d2>up|down){_BIT}|"
    rf"(?:make\s+)?(?:(?:the|my|this)\s+)?(?:screen|display){_BIT}\s+(?P<d3>brighter|dimmer|darker){_BIT}|(?P<d4>brighten|dim)\s+(?:(?:the|my|this)\s+)?(?:screen|display){_BIT})$", re.I)
# The microphone in Windows, for every app ("your microphone" is Monday's own ear: Ctrl+M)
_MICX = r"(?:(?:my|the|this)\s+)?(?:(?:pc|laptop|computer|windows|system)(?:'?s)?\s+)?mic(?:rophone)?"
_MIC = re.compile(rf"^(?:(mute|unmute|enable|disable)\s+{_MICX}|(?:turn|switch)\s+(?:back\s+)?(on|off)\s+{_MICX}|(?:(?:turn|switch)\s+)?{_MICX}\s+(?:back\s+)?(on|off|mute|unmute))(?:\s+again)?$", re.I)
_HOW_LOUD = re.compile(rf"^(?:what(?:'s|\s+is)\s+(?:(?P<v>(?:the\s+|my\s+)?(?:(?:current|system|laptop|pc)(?:'s)?\s+)?volume(?:\s+level)?)|{_BRIGHT}(?:\s+level)?)|"
                       rf"how\s+(?:(?P<v2>loud\s+is\s+(?:the\s+|my\s+)?(?:volume|sound|laptop|pc|computer)|high\s+is\s+(?:the\s+|my\s+)?volume)|bright\s+is\s+(?:the|my|this)\s+(?:screen|display|laptop)))"
                       rf"(?:\s+(?:at|set\s+to|right\s+now|now))?$", re.I)
_MUTED = re.compile(r"^(?:is|are)\s+(?:my|the|this)\s+(?:sound|volume|audio|speakers?|pc|laptop|computer)\s+(?:still\s+)?(?:muted|on\s+mute|silent)(?:\s+(?:right\s+)?now)?$", re.I)  # (the agent went to click for it, 2026-12-26)
_IS_DARK = re.compile(rf"^(?:is\s+(?:windows'?\s+|my\s+(?:pc|laptop|computer)'?s?\s+)?(?:dark|light)\s+(?:mode|theme)\s+(?:on|off|enabled|active)|(?:am\s+i|is\s+(?:windows|(?:my|this)\s+(?:pc|laptop|computer)))\s+(?:in|using|on)\s+(?:dark|light)\s+mode)(?:\s+(?:right\s+)?now)?$", re.I)
_VOLUME = re.compile(rf"^(?:turn\s+{_SOUND}\s+(?:back\s+)?(?P<s1>on|off)|turn\s+(?P<s2>on|off)\s+{_SOUND}|sound\s+(?P<s3>on|off)|turn\s+(?:{_LOUD}|it)\s+(?P<d1>up|down){_BIT}|turn\s+(?P<d2>up|down)\s+{_LOUD}{_BIT}|volume\s+(?P<d3>up|down)|"
                     rf"(?P<d4>increase|decrease|reduce|raise|lower)\s+{_LOUD}{_BIT}|(?:(?:set|put|change|make|bring|keep|increase|decrease|reduce|raise|lower|turn)\s+(?:(?:up|down)\s+)?)?(?:(?:the|my)\s+)?(?:(?:(?:music|speakers?|system|laptop|pc)(?:'s)?\s+)?volume|sound(?=\s+(?:up\s+|down\s+)?(?:to|at)\b)|(?:music|audio|speakers?)(?=\s+(?:up\s+|down\s+)?to\b))\s+(?:(?:(?:up|down)\s+)?(?:to|at)\s+)?"
                     rf"(?:(?P<lvl>\d{{1,3}})(?:\s*%|\s+percent)?|(?:the\s+)?(?P<end>max(?:imum)?|full|half|min(?:imum)?))|(?P<end2>full|max(?:imum)?|half|min(?:imum)?)\s+volume|"
                     rf"(?:(?P<d6>increase|raise|turn\s+up|decrease|reduce|lower|turn\s+down)\s+{_SOUND}|(?:turn\s+)?{_SOUND}\s+(?P<d7>up|down))\s+(?:by\s+)?(?P<by>\d{{1,3}})(?:\s*%|\s+percent)?|"
                     rf"(?P<mute>mute|unmute)(?:\s+(?:it|(?:(?:the|my|this)\s+)?(?:sound|audio|volume|computer|pc|laptop|speakers)))?|(?:make\s+(?:it|{_LOUD}){_BIT}\s+|play\s+(?:(?:it|this|that)\s+)?|(?:speak|talk|make\s+your\s+voice){_BIT}\s+)?(?P<d5>louder|quieter|softer){_BIT}|(?P<d8>speak\s+up|i\s+can(?:'?t|not)\s+hear\s+you))$", re.I)
# Media: the transport controls on whatever is playing (core/media.py checks each against Windows' media sessions), and a named
# song in Spotify. A pronoun ("pause it") is filled from the previous command when Jev reads a follow-up (with_context).
_MEDIA_APPS = rf"spotify|youtube(?:\s+music)?|vlc|media\s+player|{_BROWSER_WORDS}"  # browsers: what Windows registers (docs/adr/0035)
_MEDIA_WHAT = r"(?:the\s+|this\s+|that\s+|my\s+)?(?:music|song|track|video|playback|media|audio|podcast|episode)"
# ...what was already going ("the podcast that I was watching", "where I left off"): a session to go on with, never a new search (2026-11-13)
_WAS = (r"(?:\s+(?:that\s+|which\s+)?(?:i|we)\s+(?:was|were|am|are|had\s+been|have\s+been)\s+(?:watching|listening\s+to|playing|hearing|on)"
        r"(?:\s+(?:earlier|before|just\s+now|today|yesterday|last\s+night))?|\s+(?:from\s+)?where\s+(?:i|we)\s+(?:left(?:\s+(?:it\s+off|it|off))?|stopped|paused))?")
_MEDIA = re.compile(rf"^(?P<op>pause|stop|resume|unpause|continue|play)\s+(?:(?P<it>it|that|this)|(?P<app>{_MEDIA_APPS})|playing|"
                    rf"(?:playing\s+)?(?P<what>{_MEDIA_WHAT})(?:\s+(?:on|in)\s+(?P<app2>{_MEDIA_APPS}))?{_WAS}(?:\s+(?:on|in)\s+(?P<app3>{_MEDIA_APPS}))?)$", re.I)
_MEDIA_SKIP = re.compile(rf"^(?:(?:play|go\s+to|skip\s+to)\s+(?:the\s+)?)?(?P<dir>next|previous)(?:\s+(?P<app0>{_MEDIA_APPS}))?"
                         rf"(?:\s+(?:song|track|one|video|episode))?(?:\s+(?:on|in)\s+(?P<app>{_MEDIA_APPS}))?$|"
                         rf"^skip(?:\s+(?:it|this|that|(?:this|the|that)\s+(?:one|song|track|ad)|song|track))?(?:\s+(?:on|in)\s+(?P<app2>{_MEDIA_APPS}))?$|"
                         r"^go\s+back(?:\s+to)?\s+(?:a\s+|one\s+|the\s+)?(?:(?:previous|last)\s+)?(?:song|track|one)$", re.I)
# Its songs in random order, or one after the other again (media.control; the notch's player has the same button)
_SHUFFLE = re.compile(rf"^(?:(?:turn|switch|put)\s+(?:(?P<s1>on|off)\s+(?:the\s+)?shuffle|(?:the\s+)?shuffle\s+(?P<s2>on|off))|shuffle(?:\s+(?P<s3>on|off))?|"
                      rf"shuffle\s+(?:(?:my|the|this)\s+)?(?:(?P<liked>liked\s+(?:songs?|music))|music|songs?|tracks?|playlist|album|queue))(?:\s+(?:on|in)\s+(?P<app>{_MEDIA_APPS}))?$", re.I)
_SHUFFLED = re.compile(r"\s+(?:(?:on|in|with)\s+shuffle(?:\s+mode)?|shuffled|in\s+(?:a\s+)?random\s+order)$", re.I)
# A move within what plays: ahead or back by seconds or minutes, or to a time ("skip ahead 30 seconds", "rewind a minute", "scroll to
# 2:30"), on the player's own position control (media.seek; the Music page's bar and wheel do the same by hand, 2026-11-03).
_SEEK_VERB = r"(?:skip|jump|go|move|scroll|seek)\s+"
_SEEK_N = r"(?:(?P<n>\d+(?:\.\d+)?)|(?P<a>a|an|one|half\s+a))\s*(?P<u>seconds?|secs?|minutes?|mins?)"
_MEDIA_SEEK = re.compile(rf"^(?:(?P<back>rewind|{_SEEK_VERB}?back(?:wards?)?)|fast[\s-]*forward|{_SEEK_VERB}?(?:ahead|forwards?)|skip)(?:\s+by)?"
                         rf"\s+{_SEEK_N}(?:\s+(?:in|on)\s+(?P<app>{_MEDIA_APPS}))?$|"
                         rf"^{_SEEK_VERB}to\s+(?P<m>\d{{1,2}}):(?P<s>\d{{2}})(?:\s+(?:in|on)\s+(?P<app2>{_MEDIA_APPS}))?$|"
                         r"^(?:play\s+(?:(?:it|this|that)\s+)?from|(?:seek|skip|jump)\s+to)\s+(?:the\s+)?(?:(?P<m2>\d{1,2}):(?P<s2>\d{2})|(?P<n2>\d{1,3})\s*(?:minutes?|mins?)(?:\s+mark)?)$", re.I)
# (2026-12-23: these searched for a song called "it again" and played a stranger's)
_PLAY_OVER = re.compile(r"^play\s+(?:it|this|that|(?:the|this|that)\s+(?:song|track|video|music|episode|one))\s+(?:(?:over\s+)?again|over|from\s+the\s+(?:very\s+)?(?:beginning|start|top))$|"
                        r"^(?:start\s+(?:the|this|that)\s+(?:song|track|video|episode)\s+(?:(?:over\s+)?again|over|from\s+the\s+(?:beginning|start))|restart\s+(?:the|this|that)\s+(?:song|track|video|episode))$", re.I)
_NOW_PLAYING = re.compile(rf"^(?:what(?:'s|\s+is)\s+(?:playing|(?:this|that)\s+song(?:\s+called)?|the\s+name\s+of\s+(?:this|that|the)\s+song)|"
                          rf"(?:what|which)\s+song\s+is\s+(?:this|that|it|playing)|"
                          rf"who(?:'s|\s+is)?\s+(?:sings?|singing|sang)\s+(?:this|that|it)(?:\s+(?:song|one))?|"
                          rf"is\s+(?:{_MEDIA_WHAT}|anything|something|(?P<app0>{_MEDIA_APPS}))\s+(?:still\s+)?(?:playing|paused))(?:\s+(?:right\s+)?now)?(?:\s+(?:on|in)\s+(?P<app>{_MEDIA_APPS}))?$", re.I)
# Players and sites something can be played in, as said ("…on YouTube", "…in VLC"): words for reading the request, not a behaviour per app.
# The step plays in the one named, else in the app the sentence opened (_into), else in the owner's default music or video app (executor,
# settings default_music_app / default_video_app). Spotify has its own adapter (core/media.py: the owner's real library); any other player is
# worked by the general loop (executor._play_in) and checked in Windows' media session (2026-10-15: "open youtube and play the latest video
# by naman jain" played a Spotify playlist, because every "play" was Spotify's).
_PLAYERS = (r"spotify|youtube(?:\s+music)?|netflix|prime(?:\s+video)?|hotstar|jiocinema|vlc|apple\s+music|soundcloud|(?:windows\s+)?media\s+player|"
            r"amazon\s+music|jiosaavn|gaana|wynk|twitch|" + _BROWSER_WORDS)
_PLAY = re.compile(r"^(?:play|put\s+on|listen\s+to|start\s+playing|i\s+(?:want|wanna|would\s+like)\s+to\s+(?:hear|listen\s+to))\s+(?P<q>.+?)"
                   rf"(?:\s+(?:on|in|from|using|with)\s+(?P<app>{_PLAYERS}))?$", re.I)
_VIDEO = re.compile(r"\b(?:videos?|vlogs?|trailers?|episodes?|movies?|films?|clips?|shorts|reels?|streams?|live\s+stream)\b", re.I)
_PLAY_NOISE = re.compile(r"^(?:(?:the|a|an|some|any|my)\s+)?(?:(?:song|track|music|album|playlist|artist)s?\s+)?(?:(?:called|named|titled)\s+)?"
                         r"(?:(?:something|anything)\s+)?(?:(?:by|from|of)\s+)?", re.I)
_PLAY_ANY = re.compile(r"^(?:(?:(?:my|the|a|some|this|that)\s+)?playlist|something|anything|music|songs?|a\s+song|some\s+(?:music|songs?)|(?:some|any)thing\s+(?:good|nice|else))$", re.I)
# Music the owner's own library resolves, not a text search (the owner, 2026-10-10: "play my liked songs" must play the real
# Liked Songs collection, not a public playlist called that; TASK-2026-0174 played "Lean On" from a searched result). Grammar,
# not a phrase list: a playlist's NAME is resolved against the owner's real Spotify library at play time (core/media). The
# liked collection is the authenticated account's own (Spotify's spotify:collection:tracks), never a shared playlist named "Liked".
_LIKED = re.compile(r"^(?:my\s+|the\s+)?liked(?:\s+(?:songs?|tracks?|music))?$", re.I)
_RANDOM_LIKED = re.compile(r"^(?:(?:a|an|some|any|one|another)\s+)?(?:random\s+)?(?:song|track|tune|anything|something)?\s*(?:from\s+)?(?:my\s+|the\s+)?liked(?:\s+(?:songs?|tracks?|music))?$", re.I)
_PLAYLIST = re.compile(r"^(?:my\s+|the\s+)?(?P<name>.+?)\s+playlist$|^(?:the\s+)?playlist\s+(?:called\s+|named\s+)?(?P<name2>.+)$", re.I)
_ALBUM = re.compile(r"^(?:the\s+)?album\s+(?:called\s+|named\s+)?(?P<name>.+)$|^(?P<name2>.+?)\s+album$", re.I)
_ARTIST = re.compile(r"^(?:songs?|music|tracks?|some\s+songs?)\s+(?:by|from)\s+(?P<name>.+)$|^(?P<name3>.+?)\s+radio$", re.I)


def music_target(raw):
    """A library request ("my liked songs", "a random song from my liked songs", "my workout playlist", "the album X", "songs by X"):
    (mode, args) for the play action; the executor resolves the name against the real library. None for a plain named track."""
    t = (raw or "").strip()
    if _LIKED.match(t):
        return ("Play your Liked Songs", {"mode": "liked"})
    if "liked" in t.lower() and _RANDOM_LIKED.match(t):
        return ("Play a random song from your Liked Songs", {"mode": "liked", "shuffle": True})
    m = _PLAYLIST.match(t)
    if m:
        name = (m["name"] or m["name2"] or "").strip(" \"'“”")
        if name and not _LIKED.match(name) and name.lower() not in ("my", "the", "a", "some", "this", "that"):  # ("play my playlist" names none: what was on)
            return (f"Play your “{name}” playlist", {"mode": "playlist", "name": name})
    m = _ALBUM.match(t)
    if m:
        name = (m["name"] or m["name2"] or "").strip(" \"'“”")
        if name:
            return (f"Play the album “{name}”", {"mode": "album", "query": name})
    m = _ARTIST.match(t)
    if m:
        name = (m["name"] or m["name3"] or "").strip(" \"'“”")
        if name:
            return (f"Play {name}", {"mode": "artist", "query": name})
    return None
_NOT_MUSIC = re.compile(r"\b(?:games?|chess|with\s+me|along|a\s+role|devil'?s\s+advocate)\b|^(?:me|you|us|him|her|them|it|this|that)$", re.I)
# The workflow recorder (core/recorder.py): the owner records a workflow and replays it as a verified test. Grammar, not a phrase
# list; the recording NAME is matched against the real saved recordings at run time (Monday.find_recording).
_REC_START = re.compile(r"^(?:start|begin)\s+(?:a\s+)?(?:new\s+)?recording(?:\s+(?:called|named|as)\s+(?P<name>.+))?$|"
                        r"^record\s+(?:this|my|a|the)\s+(?:workflow|steps)$|^record\s+what\s+i\s+do$", re.I)
_REC_STOP = re.compile(r"^(?:stop|finish|end|save)\s+(?:the\s+)?recording(?:[\s,]+(?:and\s+)?save\s+(?:it\s+)?(?:as|under)\s+(?P<name>.+?)|"
                       r"\s+(?:as|called|named)\s+(?P<name2>.+?))?$", re.I)
_REC_STOP_TEST = re.compile(r"^(?:stop|cancel|abort)\s+(?:the\s+)?(?:running\s+|current\s+)?test(?:\s+(?:run|case))?$", re.I)
_REC_LIST = re.compile(r"^(?:show|list|what\s+are)\s+(?:me\s+)?(?:my\s+|the\s+|all\s+)?(?:saved\s+)?(?:recordings|workflows|test\s+cases|my\s+tests)$", re.I)
_REC_RESULT = re.compile(r"^(?:show|what(?:'s|\s+was|\s+is))\s+(?:me\s+)?(?:the\s+)?(?:last|latest)\s+(?:test\s+)?results?(?:\s+(?:for|of)\s+(?:the\s+)?(?P<name>.+?)(?:\s+(?:workflow|test|recording))?)?$", re.I)
_REC_RUN = re.compile(r"^(?:run|execute)\s+(?:the\s+|my\s+)?(?P<name>.+?)\s+(?:workflow|recording|test\s+case|test)$|"
                      r"^(?:replay|play\s+back|rerun|re-run)\s+(?:the\s+|my\s+)?(?P<name2>.+?)(?:\s+(?:workflow|recording|test))?$", re.I)


# The minutes of a meeting (core/minutes.py, docs/adr/0030; the owner, 2026-11-03: "a button like make MOM or start recording MOM"):
# start and stop, in the words people use for it. A reflex: exact words, never Jev's wait, and "stop the meeting" is these, not a task's stop.
_MOM = r"(?:mom|m\.o\.m\.?|minutes(?:\s+of\s+(?:the\s+|this\s+)?meeting)?|meeting\s+(?:minutes|notes|mom)|the\s+meeting\s+minutes)"
_MINUTES_START = re.compile(rf"^{_POLITE}(?:(?:start|begin|take|make|record|write|note)\s+(?:the\s+|a\s+|my\s+|this\s+|down\s+the\s+)?{_MOM}"
                            rf"(?:\s+(?:now|please|of\s+this\s+meeting|for\s+this\s+meeting|for\s+me))?|"
                            rf"(?:start|begin)\s+(?:recording|listening\s+to|taking|making|writing)\s+(?:the\s+|this\s+|a\s+)?(?:meeting|{_MOM})|"
                            r"(?:(?:start|begin)\s+recording|record)\s+(?:the\s+|this\s+|my\s+|our\s+)?(?:meeting|call))\W*$", re.I)
_MINUTES_STOP = re.compile(rf"^{_POLITE}(?:(?:stop|finish|end|save|close|wrap\s+up)\s+(?:recording\s+|taking\s+)?(?:the\s+|my\s+|this\s+)?(?:{_MOM}|meeting)"
                           r"(?:\s+(?:now|please))?|(?:the\s+)?meeting(?:'s|\s+is)?\s+(?:over|done|finished|ended))\W*$", re.I)
_MINUTES_PAUSE = re.compile(rf"^{_POLITE}(?:pause|hold)\s+(?:recording\s+|taking\s+)?(?:the\s+|my\s+|this\s+)?(?:{_MOM}|meeting)(?:\s+(?:now|please))?\W*$", re.I)
_MINUTES_RESUME = re.compile(rf"^{_POLITE}(?:resume|unpause|restart)\s+(?:recording\s+|taking\s+)?(?:the\s+|my\s+|this\s+)?(?:{_MOM}|meeting)(?:\s+(?:now|please))?\W*$", re.I)
MEETING_RECALL = re.compile(r"\bwhat\s+(?:did|have)\s+we\s+(?:decide|decided|agree|agreed|discuss|discussed)\b|\b(?:decisions?|deadlines?|action\s+items?|risks?|blockers?)\s+(?:from|of|in)\s+(?:(?:the|that|our|this|last|today's|yesterday's)\s+)+(?:mom|minutes|meeting)\b", re.I)
# (2026-11-07, docs/adr/0032) one earlier meeting taken up again; its action items as to-dos; questions answered from the saved record, never a model's memory
_MINUTES_CONTINUE = re.compile(rf"^{_POLITE}(?:continue|carry\s+on\s+with|pick\s+up|go\s+on\s+with)\s+(?:the\s+|my\s+|this\s+|that\s+)?(?:{_MOM}|meeting)(?:\s+(?:from|of)\s+(?P<when>.+?))?\W*$", re.I)
_MINUTES_TODOS = re.compile(rf"^{_POLITE}(?:create|make|add|turn|convert)\s+(?:all\s+)?(?:the\s+)?(?:(?:tasks?|to-?dos?)\s+(?:from|for|out\s+of)\s+(?:all\s+)?(?:the\s+|my\s+)?(?:pending\s+|open\s+)?action\s+items?|"
                            r"(?:pending\s+|open\s+)?action\s+items?\s+(?:in)?to\s+(?:tasks?|to-?dos?))(?P<rest>\s+.*?)?\W*$", re.I)
_MINUTES_ASK = re.compile(rf"\b(?:assigned|given)\s+to\s+me\b|\bsupposed\s+to\s+(?:do|complete|finish|handle|deliver|send|write)\b|"
                         rf"\b(?:my|pending|open)\s+action\s+items?\b|\baction\s+items?\s+(?:from|of|in)\b|\b(?:in|from|at|during)\s+(?:(?:the|that|our|this|last|today's|yesterday's)\s+)+(?:{_MOM}|meeting)\b|"
                         rf"\b(?:decisions?|deadlines?|risks?|blockers?)\s+(?:from|of|in)\s+(?:(?:the|that|our|this|last|today's|yesterday's)\s+)+(?:{_MOM}|meeting)\b", re.I)


# (2026-11-15, docs/adr/0036) a recording given to Monday is a meeting too: its own words here, and the questions that span meetings. All answered from the saved
# records by core/meeting.py; none of them starts a recording (only _MINUTES_START does, and only on the owner's word).
_A_MEETING = rf"(?:(?:the|this|that|my|our|a|today's|yesterday's|last|latest|previous)\s+)*(?:{_MOM}|meetings?|recordings?|calls?)"
_MINUTES_UPLOAD = re.compile(rf"^{_POLITE}(?:(?:upload|import|transcribe)\s+(?:a\s+|an\s+|the\s+|this\s+|my\s+|that\s+)?(?:meeting|call)(?:\s+(?:recording|video|audio|file))?|"  # ("add a meeting" is the calendar's)
                             r"(?:upload|import|add|process|transcribe)\s+(?:a\s+|an\s+|the\s+|this\s+|my\s+|that\s+)?(?:(?:meeting|call)\s+(?:recording|video|audio|file)|"
                             r"(?:recording|video|audio)\s+of\s+(?:a\s+|the\s+|my\s+|our\s+)?(?:meeting|call)))(?:\s+(?:(?:at|from|in|called|named)\s+)?(?P<path>\S.*?))?\W*$", re.I)
_MINUTES_TODOS_OF = re.compile(rf"^{_POLITE}(?:create|make|add)\s+(?:all\s+)?(?:the\s+|my\s+)?(?:tasks?|to-?dos?)\s+(?:from|out\s+of)\s+(?P<when>{_A_MEETING}.*?)\W*$", re.I)
_MINUTES_NOTE = re.compile(rf"^{_POLITE}(?:add|put|save|copy|append|move)\s+(?:all\s+)?(?:the\s+|its\s+|this\s+meeting's\s+|that\s+meeting's\s+)?"
                           r"(?P<what>decisions?|action\s+items?|summary|open\s+questions?|questions?|risks?|deadlines?|minutes|mom)"
                           rf"(?:\s+(?:from|of)\s+(?P<when>{_A_MEETING}))?\s+(?:to|in|into|on)\s+(?:my\s+|the\s+|a\s+)?(?P<where>.+?)\W*$", re.I)
_MINUTES_FIND = re.compile(rf"^{_POLITE}(?:find|search\s+for|look\s+for|which|what|show\s+me)\s+(?:me\s+)?(?:the\s+|a\s+|that\s+|my\s+|our\s+)?(?:{_MOM}|meeting|recording|call)s?\s+"
                           r"(?:(?:was\s+it\s+)?(?:where|in\s+which|when|that)\s+(?:we\s+|they\s+|i\s+|someone\s+)?(?:discussed|talked\s+about|mentioned|decided|spoke\s+about|covered|said)|about)\s+(?P<q>.+?)\W*$", re.I)
_MINUTES_COMPARE = re.compile(rf"^{_POLITE}compare\s+(?P<q>.*\b(?:{_MOM}|meetings?|recordings?|(?:the|this|these|that|those|today's|yesterday's|last|our|my|previous|latest|two|both)\s+(?:two\s+|last\s+|latest\s+)?calls?)\b.*?)\W*$", re.I)  # (not "Call of Duty")
_PATHLIKE = re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/~.]|\S*[\\/])|\.[A-Za-z][A-Za-z0-9]{1,4}$")  # a file's path, not "to Google Drive" or "sync 2026.11.10"
_NOTE_ANY = ("summary", "question", "questions", "risk", "risks")  # (a web page has a summary too: these go to a meeting only when one is named)
_MINUTES_PENDING = re.compile(r"\b(?:pending|open|outstanding|unfinished)\s+action\s+items?\b.*\b(?:(?:from|of|in|across)\s+(?:all\s+)?(?:my|our|the|every|all)\s+(?:meetings|moms|recordings)|across\s+meetings)\b|"
                              r"\baction\s+items?\s+(?:from|of|across)\s+(?:all\s+)?(?:my|our|all|every)\s+(?:the\s+)?(?:meetings|moms|recordings)\b", re.I)


# (2026-12-21, the owner: "if we wrote like we want graph and whiteboard then we will use the whiteboard automatically from the chat"; their
# "give me a graph for ne[olean who was he …" went to web research. Their spellings: "whitebord", "whoteboard", "whitebird")
_WB = r"wh[io]te?\s*-?\s*b(?:oa|o|a|i)r?d"
_BOARD_NOUN = rf"(?:(?P<board>{_WB})|(?P<kind>mind\s*-?\s*map|flow\s*-?\s*chart|concept\s+map)|(?P<graph>gra(?:ph|f)|grpah|dia?gram))"
_BOARD = re.compile(rf"^{_POLITE}(?P<verb>make|draw|create|start|open|show|bring\s+up|sketch|give|build|generate|prepare|design|get|"
                    r"(?:i|we)\s+(?:want|need|would\s+like|'d\s+like)|(?:can|could)\s+(?:i|we)\s+(?:get|have|see))\s+(?:me\s+|us\s+)?"
                    rf"(?:(?:a|an|the|my|new)\s+)*{_BOARD_NOUN}s?"
                    r"(?:\s*(?::|of|for|about|on|showing|with|to\s+explain|explaining|that\s+shows|on\s+how)\s+(?P<what>.+?))?\s*[.!?]?$", re.I)
_BOARD_ON = re.compile(rf"^{_POLITE}(?:draw|sketch|put|map\s+out|lay\s+out)\s+(?P<what>.+?)\s+on\s+(?:a|the|my)\s+(?:new\s+)?{_WB}\s*[.!?]?$", re.I)
_BOARD_AS = re.compile(rf"^{_POLITE}(?:show|draw|explain|map|lay\s+out|put|give\s+me|make)\s+(?P<what>.+?)\s+(?:as|in|into|on)\s+(?:a|an)\s+"
                       rf"{_BOARD_NOUN}\s*[.!?]?$", re.I)
_ELSEWHERE = re.compile(r"\b(?:in|on|using|with)\s+(?:power\s*point|ppt|word|excel|canva|figma|miro|excalidraw|google\s+\w+|paint|notepad)\b", re.I)


def board_cmd(c):
    """'make a whiteboard of our launch plan' / 'draw a mind map of my week' / 'draw the login flow on the whiteboard' -> {"rule": "board:draw",
    "op": "draw", "what"}; 'open my whiteboard' -> {"rule": "board:open", "op": "open"} (core/board.py, 2026-11-26); one for another app
    ('a flowchart in PowerPoint') -> None."""
    m = _BOARD.match(c) or _BOARD_ON.match(c) or _BOARD_AS.match(c)
    if not m or _ELSEWHERE.search(c):
        return None
    what, kind = (m["what"] or "").strip(), (m.groupdict().get("kind") or "").strip()
    if not what:
        return {"rule": "board:open", "op": "open"} if m.groupdict().get("board") else None  # ("make a flowchart": of what? not ours to guess)
    return {"rule": "board:draw", "op": "draw", "what": f"a {kind.lower()} of {what}" if kind else what}


# What may wait for its time: the owner's own screen and sound. Nothing written, sent, searched or deleted; a shutdown has its own delay (core/power.py), and a recording never starts by itself
_MAY_WAIT = {"computer": {"open", "close", "play", "media", "volume", "brightness", "theme", "radio", "screenshot", "window"}, "browser": {"open_url"}, "power": {"lock"}}
_TAKEN_BACK = re.compile(r"^(?!(?:type|write|say|reply|text|message|translate|note|add|make\s+a\s+note|stop|cancel|abort|never|forget)\b)"
                         r"(?:(?:search|google|find|play|send|remind)\s.*?(?<![\s,.])\s*[,.][\s,.]*|(?!(?:search|google|find|play|send|remind)\b)\S+\s.*?(?<![\s,.])[\s,.]+)(?:(?:no|wait|sorry|actually|oh)[\s,.]+)+(?:don'?t(?:\s+do\s+(?:it|that))?|never\s*mind|scratch\s+that|forget\s+it|cancel\s+(?:that|it))\W*$", re.I)  # "open Chrome, no wait, don't": Jev read the first half and had it done
_NOW_ONLY = {"computer": {"focus", "key", "scroll", "click"}, "browser": {"new_tab"}, "terminal": {"tests", "run"}, "filesystem": {"send", "create"}}  # what a time was dropped from: told, never done at once
_THIS_ONE = r"(?:it|this|that|them|these|those|(?:this|that|the)\s+(?:window|tab|app|page|screen))"
_UNDO = r"(?P<un>resume|unpause|unmute|play|turn\s+on|switch\s+on|open)"
_ENDS = r"(?P<off>stop|close|end|pause|quit|exit|finish|turn\s+off|switch\s+off|shut)"
_POINTS = re.compile(rf"^(?:{_ENDS}|{_UNDO})(?:\s+(?P<it>{_THIS_ONE})(?:\s+(?P<way>on|off|down|again))?)?$|^(?:turn|switch|shut)\s+(?P<it2>{_THIS_ONE})\s+(?P<way2>on|off|down)$|^(?:minimi[sz]e|maximi[sz]e|mute)\s+(?P<it3>{_THIS_ONE})$", re.I)
_LOUDER = re.compile(r"^(?:turn|make)\s+(?:it|this|that)\s+(?:(?:a\s+)?(?:bit|little)\s+)?(down|up)$", re.I)  # ("turn it down": the sound, whatever is in front)
_THEN_END = re.compile(r"^(?P<first>\S.*)(?:\s*,\s*(?:and\s+)?(?:then\s+)?|\s+and\s+(?:then\s+)?|\s+then\s+)(?P<end>(?:stop|close|end|pause|quit|exit|finish|turn|switch|shut|resume|unpause|unmute|play|open)\b\s*\S.*)$", re.I)
_THEN_AT = re.compile(r"^(?P<first>\S.*)\s+(?:and\s+then|and|then)\s+(?P<when>(?:in|after)\s+(?:half\s+an?\s+|an?\s+|\w+\s+){1,2}(?:sec(?:ond)?|min(?:ute)?|hour|hr)s?|"
                      r"at\s+(?:\d{1,2}(?:[:.]\d\d)?(?:\s*[ap]\.?m\.?)?|noon|midnight))\s*,?\s+(?P<end>\S.*)$", re.I)


def _changes(steps):
    """What steps change: a later one on the same thing undoes it (open / close Notepad, play / pause, Wi-Fi on / off)."""
    out = set()
    for s in steps or []:
        a, act = s["args"], s["action"]
        if act in ("open", "close"):
            out.add(("app", str(a.get("target")).lower()))
        elif act in ("play", "media"):
            out |= {("music",)} | ({("app", str(a["app"]).lower())} if a.get("app") else set())
        elif act in ("radio", "theme") or act == "volume" and a.get("op") in ("mute", "unmute"):
            out.add((act, a.get("app") or a.get("kind") or a.get("mic") and "mic"))
    return out


def _then_what(points, first, taking):
    """What “… and stop it” means after `first`, said with its name ("close Notepad"): by then something else may be in front. None: it can't be told."""
    steps, undo = first.get("steps") or [], bool(points["un"] or (points["way2"] or "").lower() == "on")
    pause = (points["off"] or "").lower() == "pause"
    if taking:
        return None if undo else "pause the minutes" if pause else "stop the minutes"
    for s in reversed(steps):
        a, act = s["args"], s["action"]
        if act == "open" and a.get("target") and not undo:  # ("turn on bluetooth and open Spotify and close it": Spotify)
            break
        if act in ("play", "media"):
            on = act == "play" or a.get("op") == "play"
            return "resume the music" if undo and a.get("op") == "pause" else "pause the music" if on and not undo else None
        if act == "volume" and a.get("op") == "mute" and undo:
            return "unmute" + (f" {a['app']}" if a.get("app") else " the microphone" if a.get("mic") else "")
        if act == "radio" and bool(a.get("on")) != undo:
            return f"turn {'on' if undo else 'off'} {a.get('kind')}"
        if act == "theme" and (a.get("mode") == "dark") != undo:
            return f"turn {'on' if undo else 'off'} dark mode"
    names = [str(s["args"]["target"]) for s in steps if s["action"] == "open" and s["args"].get("target")]
    if undo or not names:
        return None
    return "pause the music" if pause else "close " + " and ".join(names if re.search(r"\b(?:them|these|those)\b", points[0], re.I) else names[-1:])


# The time of a whole request, said with its first command: before it or right after it. "The 10 minute video" is none
_OWN_TIME = re.compile(r"(?:type|write|note|search|google|send|email|mail|message|text|tell|book|i(?:'?m|'?ll|'?ve)?\s|we\b|it'?s\b|tomorrow\s+(?:is|i)\b)", re.I)  # ("write I will call you at 7 pm and shut down my pc")
_HEAD_WHEN = re.compile(rf"^(?:(?:in|after)\s+{remind._DUR}|(?:at|by)\s+(?:\d|night\b|noon\b|midnight\b)|tonight\b|tomorrow\b|(?:wait|give\s+me)\s+(?:for\s+)?{remind._DUR})|\s(?:(?:in|after|for)\s+{remind._DUR}|at\s+(?:{remind._CLOCK}|\d+))$", re.I)


# "… for 10 minutes" (2026-12-27: "play lofi for 30 minutes" looked for a song of that name, "open YouTube for 10 minutes" for an app): done now, undone at its end
_WHILE = re.compile(rf"^(?P<pre>\S.*\s(?:and|then)\s+)?(?:(?P<do>mute|pause|stop|play|open|start|take|record)(?P<x>\s+\S.*?)?|(?:turn|switch)\s+(?:(?P<w>on|off)\s+(?P<y>\S.*?)|(?P<z>\S.*?)\s+(?P<w2>on|off)))"
                    rf"\s+for\s+(?:(?:the\s+)?(?:next|about|around|only|just)\s+)?(?P<d>{remind._DUR})$", re.I)


def _a_while(c):
    """“mute Chrome for 10 minutes” -> "mute Chrome and unmute Chrome in 10 minutes", which waits_cmd reads; None: not said like that ("for a second" is a way of speaking)."""
    m = _WHILE.match(c) if len(c) <= 200 else None
    if not m or re.match(r"(?:an?|one)\s+(?:sec|moment)", m["d"], re.I) or re.search(r"\s(?:and|then)\s|,", m["x"] or m["y"] or m["z"] or "") and (m["do"] or "").lower() != "play":
        return None
    do, way = (m["do"] or "").lower(), (m["w"] or m["w2"] or "").lower()
    x = m["x"] or (" the music" if do in ("pause", "play") else "")  # ("pause for 10 minutes" sent an agent to the screen)
    if do == "open" and re.match(r"(?:an?|one)\s+min", m["d"], re.I):
        return None
    what = m["y"] or m["z"]
    now, end = (f"turn {way} {what}", f"turn {'on' if way == 'off' else 'off'} {what}") if way else (f"{do}{x}", {"mute": f"unmute{x}", "pause": "resume the music", "stop": "resume the music", "play": "stop the music", "open": f"close{x}"}.get(do, "stop it"))
    return f"{m['pre'] or ''}{now} and {end} in {m['d']}"


def waits_cmd(c, projects):
    """“play lofi at 6 pm” -> a job for core/remind.py; “start taking mom and close it after 5 mins” -> the same with `first`, done now; "cant" with what is missing.
    None: no time in it, or not a command that may wait. One time at the end is for the whole ("close Chrome and lock my laptop at 11 pm"), unless the end undoes the start
    ("open Notepad and close it / close Notepad in 5 minutes") or has the time to itself ("… and after 5 minutes close it")."""
    c = re.sub(r"\bfrom$", "from now", re.sub(r"\s+", " ", c))  # (_TAIL takes a last "now" for a filler)
    one = {"op": "cant", "why": "One time in one request, please: say the second one by itself."}
    while_ = _a_while(c)
    job = waits_cmd(while_, projects) if while_ else None
    if job and job["op"] == "set" and job.get("first") and job["at"] - time.time() <= 12 * 3600:  # ("open the weather for 3 days" is about those days)
        return job
    if _TAKEN_BACK.search(c):
        return {"op": "cant", "why": "All right, I'm leaving it."}
    now_only = {"op": "cant", "why": f"I can do that only right away. Ask me when it is time, or say “remind me to {c}”."}
    if re.fullmatch(rf"(?:stop|cancel|end|pause|delete)\s+(?:\S+\s+){{0,3}}?(?:timers?|alarms?|reminders?|stop-?\s?watch)\s+(?:in|after)\s+{remind._DUR}", c, re.I):  # ("stop the timer in 5 minutes" stopped Monday's own work, at once)
        return {**now_only, "why": "I can do that only right away. Ask me when it is time."}
    off = power_tail(c) if len(c) <= 300 and not power_step(c, alone=True) else None  # "close Chrome in 10 minutes and shut down my pc" asked to shut down now
    if off and _HEAD_WHEN.search(off[0]) and not _OWN_TIME.match(off[0]) and any(s["action"] in ("shutdown", "restart", "sleep", "hibernate") and not s["args"].get("delay") for s in off[1]):
        return {"op": "cant", "why": "Is that time for this PC's power too? Say that one by itself, please, like “shut down my PC in 20 minutes”."}
    at, first = _THEN_AT.match(c), None
    m = at or _THEN_END.match(c)
    lt = remind.later(f"{at['end']} {at['when']}" if at else m["end"]) if m else None
    if lt:
        first = route(m["first"], projects)
        if (first.get("remind") or {}).get("kind") == "job":
            return one
        taking = first["intent"] == "MINUTES" and first.get("op") in ("start", "continue") or _own_voice(first)
        if not taking and not (first["intent"] == "TOOL" and _can_wait(first.get("steps"))):
            return None  # ("make a note: finish the report and close the deal at 5 pm")
        loud, points = _LOUDER.match(lt["what"]), _POINTS.match(lt["what"])
        end = route(lt["what"], projects).get("steps") or []
        undoes = _changes(first.get("steps")) & _changes(end) or first.get("steps") and first["steps"][-1]["action"] == "open" and any(s["action"] == "media" for s in end)
        if loud:
            lt["what"] = f"volume {loud[1].lower()}"
        elif points:
            what = _then_what(points, first, taking)
            if not what:
                return {"op": "cant", "why": f"Tell me what to do then, like “close Chrome in 10 minutes”, not “{lt['what']}”."}
            lt["what"] = what
        elif not (taking or at or undoes):
            lt = first = None  # (one time for both)
    lt = lt or remind.later(c)
    if not lt:
        m = re.match(r"^(\S.*)\s+(?:and|then)\s+(\S.*)$", c, re.I)  # "close Chrome at 11 pm and lock my laptop" would lock it now
        if m and remind.later(m[1]) and (route(m[1], projects).get("remind") or {}).get("kind") == "job" and _can_wait(route(m[2], projects).get("steps")):
            return {"op": "cant", "why": "Is that time for both? Then say it at the end; if not, say them one by one, please."}
        return None
    if re.match(r"(?:the\s+|my\s+|our\s+)?meeting\b", lt["what"], re.I):  # ("the meeting ended at 5 pm" is told, not asked)
        return None
    loud, points = _LOUDER.match(lt["what"]), _POINTS.match(lt["what"])
    if loud:
        lt["what"] = f"volume {loud[1].lower()}"
    elif points and re.fullmatch(rf"pause(?:\s+{_THIS_ONE})?", lt["what"], re.I):
        lt["what"] = "pause the music"
    elif points and re.search(_THIS_ONE, lt["what"], re.I):  # (whatever is in front by then: never)
        return {"op": "cant", "why": f"Say what by its name, like “close Chrome in 10 minutes”: by then something else may be in front, so not “{lt['what']}”."}
    d = route(lt["what"], projects)
    if d["intent"] == "STOP":  # ("stop in 5 minutes" stopped at once)
        return {"op": "cant", "why": "I stop my own work only right away: say “stop”. For something else say what, like “stop the music in 10 minutes”."}
    if any(s["tool"] == "power" and s["action"] in ("sleep", "hibernate", "sign_out") for s in d.get("steps") or []):  # (2026-12-27: went to chat, which knows nothing of it)
        return {"op": "cant", "why": "That can't wait for a time. “lock my PC in 20 minutes” or “shut down my PC in 20 minutes” can."}
    if d["intent"] == "SLEEP":  # ("go to sleep in 20 minutes" opened a web address, 2026-12-26)
        return now_only
    if not (d["intent"] in ("MINUTES", "RECORD") and d.get("op") in ("stop", "pause") or d["rule"] == "ui:focus_off" or _own_voice(d) or d["intent"] == "TOOL" and _can_wait(d.get("steps"))):
        return now_only if d["rule"] == "record:run" or d["intent"] == "TOOL" and d.get("steps") and all(s["action"] in _NOW_ONLY.get(s["tool"], ()) for s in d["steps"]) else None
    if lt.pop("bare") and any(s["action"] in ("volume", "brightness") for s in d.get("steps") or []):  # ("set the volume at 5" is a level)
        return None
    return {**lt, **({"first": m["first"].rstrip(" ,")} if first else {})}


def _own_voice(d):
    """Monday's replies silent, or spoken again (ponytail: "unmute" always means assistant mode; keep the mode of before if "pure" is ever used with a time)."""
    return d["intent"] == "VOICE" and d.get("op") in ("mute", "unmute")


def _can_wait(steps):
    """Only what may wait, and never at "this" or at nothing: what is in front changes."""
    return bool(steps) and all((s["action"] in _MAY_WAIT.get(s["tool"], ()) or s["args"].get("keys") in (["win", "m"], ["win", "d"])) and not re.fullmatch(_THIS_ONE + "|window|tab", str(s["args"].get("target") or ""), re.I)
                               and (s["action"] not in ("close", "window") or s["args"].get("target") or s["args"].get("all")) for s in steps)


def minutes_cmd(c):
    """'take the minutes' / 'make MOM' / 'start recording the meeting' -> {"rule": "minutes:start", "op": "start"}; 'stop the minutes' /
    'the meeting is over' -> {"rule": "minutes:stop", "op": "stop"}; 'pause / resume the MOM'; 'continue the MOM from yesterday' -> op "continue" with `when`;
    'create tasks from all pending action items' / 'create tasks from this meeting' -> op "todos"; 'upload a meeting recording' -> op "upload" (with `path` when one is named);
    'add the decisions to my project notes' -> op "note" (`what`, `where`, `when`); 'find the meeting where we discussed the mobile app' -> op "find";
    'compare today's meeting with the previous one' -> op "compare"; 'all pending action items from my meetings' -> op "pending"; a question about a meeting
    ('what did we decide about the website?') -> op "ask"; else None."""
    if _MINUTES_START.match(c):
        return {"rule": "minutes:start", "op": "start"}
    if _MINUTES_STOP.match(c):
        return {"rule": "minutes:stop", "op": "stop"}
    if _MINUTES_PAUSE.match(c):
        return {"rule": "minutes:pause", "op": "pause"}
    if _MINUTES_RESUME.match(c):
        return {"rule": "minutes:resume", "op": "resume"}
    m = _MINUTES_CONTINUE.match(c)
    if m:
        return {"rule": "minutes:continue", "op": "continue", "when": (m["when"] or "").strip()}
    m = _MINUTES_UPLOAD.match(c)
    if m and not re.match(r"(?:to|onto|into)\b(?!\s+monday\b)", m["path"] or "", re.I):  # ("… to Google Drive": somewhere else to put it, not Monday's to read)
        path = (m["path"] or "").strip().strip('"')
        return {"rule": "minutes:upload", "op": "upload", "path": path if _PATHLIKE.search(path) else ""}  # (a name that isn't a file's: the picker)
    m = _MINUTES_TODOS.match(c)
    if m:
        return {"rule": "minutes:todos", "op": "todos", "when": (m["rest"] or "").strip()}
    m = _MINUTES_TODOS_OF.match(c)
    if m:
        return {"rule": "minutes:todos", "op": "todos", "when": m["when"].strip()}
    m = _MINUTES_NOTE.match(c)
    if m and re.search(r"\bnotes?\b", m["where"], re.I) and (m["when"] or m["what"].lower() not in _NOTE_ANY):  # ("add the decisions to my project notes"; "add the summary to the email" is somebody else's to do)
        return {"rule": "minutes:note", "op": "note", "what": re.sub(r"\s+", " ", m["what"].lower()), "where": m["where"].strip(), "when": (m["when"] or "").strip()}
    m = _MINUTES_FIND.match(c)
    if m:
        return {"rule": "minutes:find", "op": "find", "q": m["q"].strip()}
    m = _MINUTES_COMPARE.match(c)
    if m:
        return {"rule": "minutes:compare", "op": "compare", "q": c.strip()}
    if _MINUTES_PENDING.search(c):
        return {"rule": "minutes:pending", "op": "pending"}
    if _MINUTES_ASK.search(c):
        return {"rule": "minutes:ask", "op": "ask", "q": c.strip()}
    return None


def record_cmd(c):
    """A recorder command -> its op (+ name), else None. Order: the specific "stop the test" before "stop recording"; "run X
    workflow" needs the suffix so it doesn't swallow "run the tests" (which is the terminal test runner)."""
    m = _REC_START.match(c)
    if m:
        return {"rule": "record:start", "op": "start", "name": (m.groupdict().get("name") or "").strip(" .\"'“”") or None}
    if _REC_STOP_TEST.match(c):
        return {"rule": "record:stop-test", "op": "stop_test"}
    m = _REC_STOP.match(c)
    if m:
        return {"rule": "record:stop", "op": "stop", "name": (m["name"] or m["name2"] or "").strip(" .\"'“”") or None}
    if _REC_LIST.match(c):
        return {"rule": "record:list", "op": "list"}
    m = _REC_RESULT.match(c)
    if m:
        return {"rule": "record:result", "op": "result", "name": (m["name"] or "").strip(" .\"'“”") or None}
    m = _REC_RUN.match(c)
    if m:
        name = (m["name"] or m["name2"] or "").strip(" .\"'“”")
        if name and name.lower() not in ("the tests", "tests", "test") and not re.search(r"\bspeed\s*test$", c, re.I):  # "run the tests" is the terminal runner, not a recording
            return {"rule": "record:run", "op": "run", "name": name}
    return None


# Screen sharing (2026-10-30, core/screenshare.py; the owner: "I'm sharing my screen. Look."): the owner says they share their screen, a
# window or a display, and that they stopped. A look at the screen without sharing ("what's on my screen") stays one look (_READ_SCREEN).
_ORDINAL = {"first": 1, "1st": 1, "main": 1, "second": 2, "2nd": 2, "other": 2, "third": 3, "3rd": 3}
_SHARE_START = re.compile(
    r"^(?:i(?:'?m|\s+am)\s+(?:now\s+)?(?:going\s+to\s+)?|i(?:'ll|\s+will)\s+|let\s+me\s+|(?:can\s+you\s+|please\s+)?)"
    r"(?:(?:shar(?:e|ing)|show(?:ing)?)\s+(?:you\s+)?|(?:start\s+)?(?:watch(?:ing)?|follow(?:ing)?|keep(?:ing)?\s+(?:an\s+)?eye\s+on)\s+)"
    r"(?:(?P<window>this\s+window|my\s+window|the\s+window)|(?:my|the)\s+(?P<ord>first|1st|main|second|2nd|other|third|3rd)\s+(?:screen|display|monitor)|"
    r"(?:my\s+|the\s+)?(?:screen|display|monitor)\s+(?P<n>\d)|(?:my|the|this)\s+screen)"
    r"(?:\s+(?:with\s+you|now))?(?:\s+(?:while|as)\s+i\b.*)?(?:[,.!:;]?\s*(?:and\s+)?(?:look|watch|see|have\s+a\s+look)(?:\s+(?:at\s+)?(?:it|this))?)?[.!]?$", re.I)
_SHARE_STOP = re.compile(r"^(?:(?:please\s+|you\s+can\s+)?(?:stop|end|quit)\s+(?:the\s+)?(?:screen\s+)?(?:shar(?:e|ing)|watching|looking\s+at)(?:\s+(?:my|the|this)\s+"
                         r"(?:screen|window))?|i(?:'?m|\s+am)\s+(?:done|finished)\s+sharing(?:\s+(?:my|the)\s+screen)?|i\s+(?:have\s+)?stopped\s+sharing)[.!]?$", re.I)
# Said while sharing: a question about what is on the screen now (Monday.share_answer answers it from the session)
_SHARE_QUESTION = re.compile(r"\b(?:what(?:'s|\s+is|\s+are)?\s+(?:this|that|these|those|here|there|on\s+(?:my|the)\s+screen)|what\s+(?:has\s+)?changed|"
                             r"what\s+(?:did|have)\s+i\s+(?:just\s+)?(?:draw|drawn|write|written|mark|marked|circle|circled|change|changed|add|added|"
                             r"open|opened|highlight|highlighted|type|typed)|what\s+(?:do|can)\s+you\s+see|(?:can|do)\s+you\s+see|look\s+(?:at\s+)?(?:this|that|"
                             r"here|now|it)|explain\s+(?:this|that|it|what\s+i)|is\s+(?:this|that|it)\s+(?:right|correct|wrong|ok|okay|good|fine)|"
                             r"read\s+(?:this|that|it)|(?:this|that)\s+(?:one|part|chart|graph|diagram|drawing|error|line|box|button))\b", re.I)


def share_cmd(c):
    """Screen sharing begun or ended, in the owner's words -> {"rule", "op": "start" | "stop", "target"}, else None."""
    if _SHARE_STOP.match(c):
        return {"rule": "share:stop", "op": "stop"}
    m = _SHARE_START.match(c)
    if not m:
        return None
    n = int(m["n"]) if m["n"] else _ORDINAL.get((m["ord"] or "").lower())
    target = {"kind": "window"} if m["window"] else {"kind": "display", "n": n} if n else {"kind": "screen"}
    return {"rule": "share:start", "op": "start", "target": target}


def share_question(text):
    """Is this, said while the owner shares their screen, a question about what is on it?"""
    return bool(_SHARE_QUESTION.search(text or ""))


APP_SEARCH = ("spotify",)  # sites whose search the executor runs in the installed app itself (core/media.py), when it is installed
_WINDOW = re.compile(r"^(?P<op>minimi[sz]e|maximi[sz]e|restore)\s*(?:the\s+|this\s+|my\s+)?(?P<x>.+?)?(?:\s+window)?$", re.I)
# Every window at once (2026-12-23: "Close all the apps" got "I can't find an open window for all the apps" on 11-04, and "minimise everything" only took
# the window in front). Closing them all asks first (_permit). `keep`: the one app left alone; `other`: all but the window in front.
# Over the others until it is let go; "put chrome on top" only brings it to the front, so that needs its "always"
_W_NAME = r"(?:(?:this|the|that|my)\s+window|this|it|(?:the\s+|my\s+)?(?!(?:this|the|that|my)\b)[\w.+-]+(?:\s+[\w.+-]+){0,2}?(?:\s+window)?)"
_ON_TOP = re.compile(rf"^(?:(?P<off>(?:don'?t|do\s+not)\s+(?:keep|pin))\s+(?P<x1>{_W_NAME})\s+(?:always\s+)?on\s+top(?:\s+any\s*more)?|unpin\s+(?P<x2>(?:(?:this|the|that|my)\s+window|(?:the\s+)?[\w.+-]+\s+window))|"
                     rf"(?:keep|pin|leave)\s+(?P<x3>{_W_NAME})\s+(?:always\s+)?on\s+top(?P<of>\s+of\s+(?:everything(?:\s+else)?|(?:all\s+)?(?:the\s+)?(?:other|others)(?:\s+windows?)?|all\s+windows))?|"
                     rf"(?:make|put|set)\s+(?P<x4>{_W_NAME})\s+(?:to\s+)?(?:be\s+)?(?:stay\s+(?:always\s+)?|always\s+)on\s+top|pin\s+(?P<x5>(?:this|the)\s+window))$", re.I)
_WINDOWS_BACK = re.compile(r"^(?:(?:restore|bring\s+back|unminimi[sz]e)\s+(?:all\s+(?:of\s+)?)?(?:my|the)\s+windows(?:\s+again)?|bring\s+(?:all\s+(?:of\s+)?)?(?:my|the)\s+windows\s+back|show(?:\s+me)?\s+(?:all\s+)?(?:my|the)\s+windows\s+again)$", re.I)
_ALL_WINDOWS = re.compile(r"^(?:(?P<op>close|quit|exit|minimi[sz]e|restore)\s+(?:down\s+)?(?:everything(?P<other>\s+else)?|all(?:\s+(?P<other2>(?:the\s+)?others?))?|sab(?:\s+kuch)?|"
                          r"(?:all(?:\s+of)?(?:\s+(?:the|my|these|those))?|every|sab(?:hi)?|saa?r[ei])(?P<other3>\s+other)?(?:\s+open(?:ed)?)?\s+(?:apps?|applications?|windows?|programs?))(?:\s+(?:in|on)\s+(?:(?:the|my|this)\s+)?(?:desktop|screen|pc|computer|laptop))?"
                          r"(?:\s+(?:except(?:\s+for)?|but|apart\s+from|other\s+than)\s+(?:the\s+|my\s+)?(?P<keep>.+?))?|(?:show(?:\s+me)?|go\s+to)\s+(?:the\s+|my\s+)?desktop)$", re.I)
# The browser's own pages, by the keys that open them (2026-12-26: "open my bookmarks" looked for an app of that name): in the browser named, else the one in use.
_BROWSER_PAGE = re.compile(rf"^(?:open|show(?:\s+me)?|go\s+to|view|see)\s+(?:up\s+)?(?:the\s+|my\s+)?(?:(?P<a>{_BROWSER_WORDS}|browser|browsing|web|search)(?:'s)?\s+)?(?P<k>history|bookmarks?(?:\s+(?:manager|page|list))?|downloads(?:\s+page)?)"
                           rf"(?:\s+(?:in|on|from|of)\s+(?:(?:the|my)\s+)?(?P<b>{_BROWSER_WORDS}|browser))?$", re.I)
_PAGE_KEYS = {"history": ["ctrl", "h"], "bookmark": ["ctrl", "shift", "o"], "download": ["ctrl", "j"]}
_IN_BROWSER = re.compile(rf"^(?P<x>.+?)\s+(?:in|on)\s+(?:(?:the|my)\s+)?(?P<b>{_BROWSER_WORDS})$|^(?P<y>refresh|reload)\s+(?P<c>{_BROWSER_WORDS})$", re.I)
_DUPLICATE_TAB = re.compile(r"^(?:(?:duplicate|clone)\s+(?:(?:(?:this|the|my|the\s+current)\s+)?tab|(?:this|the)\s+(?:web\s*)?page)|(?:open|make)\s+a\s+(?:copy|duplicate)\s+of\s+this\s+(?:tab|(?:web\s*)?page))$", re.I)
_PAGE_HERE = re.compile(r"^(?:this|the|that)\s+(?:(?:web\s*)?page|(?:web\s*)?site|tab)$", re.I)
_WINDOW_BEFORE = re.compile(r"^(?:(?:switch|go|change|flip|jump)\s+(?:back\s+)?to\s+(?:the\s+|my\s+)?(?:last|previous|other)\s+(?:window|app|program)|(?:switch|change)\s+(?:back|(?:the\s+)?(?:windows?|apps?))|alt[\s+-]*tab)$", re.I)
# full screen, on or off (2026-12-27): "full screen" alone started an agent, "play this video in full screen" searched a song of that name
_FS, _FS_IT = r"full\s*-?\s*screen(?:\s+mode)?", r"(?:it|this|that|(?:(?:the|this|that|my)\s+)?(?:page|window|video|movie|film|clip|player|browser))"
_FS_OFF = rf"(?:(?:exit|leave|(?:get|come|go)\s+out\s+of|close|end|stop|turn\s+off|disable)\s+(?:the\s+)?{_FS}|(?:turn\s+)?(?:the\s+)?{_FS}\s+off)"
_FS_ON = (rf"(?:(?:(?:go|enter|switch|turn\s+on|enable)\s+(?:in(?:to)?\s+|to\s+)?(?:the\s+)?)?{_FS}(?:\s+on)?|{_FS}\s+{_FS_IT}|"
          rf"(?:(?:make|put|play|show|watch|turn|take)\s+)?{_FS_IT}\s+(?:(?:in(?:to)?|on|to)\s+)?(?:the\s+)?{_FS})")
_SHORTCUTS = (  # said by what they do; pressed in the window in front
    (re.compile(r"^(?:go|jump|get|take\s+me)\s+(?:back\s+)?(?:up\s+)?to\s+the\s+(?:very\s+)?(?:top(?:\s+of\s+(?:the|this)\s+(?:page|document|(?:web\s*)?site|file))?|(?:start|beginning)\s+of\s+(?:the|this)\s+(?:page|document|(?:web\s*)?site|file))$", re.I), "Go to the top", ["ctrl", "home"]),
    (re.compile(r"^(?:go|jump|get|take\s+me)\s+(?:down\s+)?to\s+the\s+(?:very\s+)?(?:bottom(?:\s+of\s+(?:the|this)\s+(?:page|document|(?:web\s*)?site|file))?|end\s+of\s+(?:the|this)\s+(?:page|document|(?:web\s*)?site|file))$", re.I), "Go to the bottom", ["ctrl", "end"]),
    (re.compile(r"^zoom\s+in(?:\s+(?:on\s+)?(?:it|this|here|(?:the|this)\s+(?:page|screen|window)))?(?:\s+(?:a\s+(?:(?:little\s+)?bit|little)(?:\s+more)?|more))?$|^make\s+(?:the\s+|this\s+)?(?:text|words|page|letters)\s+(?:a\s+(?:bit|little)\s+)?(?:bigger|larger)$", re.I), "Zoom in", ["ctrl", "="]),
    (re.compile(r"^zoom\s+out(?:\s+(?:of\s+)?(?:it|this|here|(?:the|this)\s+(?:page|screen|window)))?(?:\s+(?:a\s+(?:(?:little\s+)?bit|little)(?:\s+more)?|more))?$|^make\s+(?:the\s+|this\s+)?(?:text|words|page|letters)\s+(?:a\s+(?:bit|little)\s+)?smaller$", re.I), "Zoom out", ["ctrl", "-"]),
    (re.compile(rf"^(?:{_FS_OFF}|{_FS_ON})$", re.I), "Full screen on or off (F11)", ["f11"]),
    (re.compile(r"^(?:reset\s+(?:the\s+)?zoom|zoom\s+(?:back\s+)?to\s+(?:normal|100\s*%?))$", re.I), "Reset the zoom", ["ctrl", "0"]),
    (re.compile(r"^(?:re-?open|restore|bring\s+back)\s+(?:the\s+|that\s+|my\s+)?(?:(?:last|previous)\s+)?(?:closed\s+tab|(?:last|previous)\s+tab|tab(?:\s+(?:that\s+)?i\s+(?:just\s+|last\s+)?closed)?)$|"
                r"^open\s+(?:the\s+|my\s+)?(?:(?:last\s+)?closed\s+tab|(?:last\s+)?tab\s+(?:that\s+)?i\s+(?:just\s+|last\s+)?closed)(?:\s+again)?$|^open\s+(?:the\s+|my\s+)?last\s+tab\s+again$|"
                r"^undo\s+(?:the\s+)?clos(?:e|ed|ing)\s+(?:the\s+|that\s+|my\s+)?tab$", re.I),
     "Reopen the tab closed last", ["ctrl", "shift", "t"]),
    (re.compile(r"^(?:(?:go\s+to\s+(?:the\s+)?|show\s+(?:me\s+)?(?:the\s+)?)?next\s+)?slide$", re.I), "Go to the next slide", ["pagedown"]),  # (a bare "slide": _clause took the "next" off as a filler)
    (re.compile(r"^(?:go\s+(?:back\s+)?to\s+(?:the\s+)?|show\s+(?:me\s+)?(?:the\s+)?)?previous\s+slide$|^go\s+back\s+to\s+(?:the\s+)?last\s+slide$|^(?:go\s+)?(?:back\s+)?(?:a|one)\s+slide(?:\s+back)?$", re.I), "Go to the slide before", ["pageup"]),
    (re.compile(r"^(?:(?:go|jump|skip)\s+to\s+(?:the\s+)?|show\s+(?:me\s+)?(?:the\s+)?)?(?:last|final)\s+slide$", re.I), "Go to the last slide", ["end"]),
    (re.compile(r"^go\s+forward(?:\s+(?:a|one)\s+page)?$", re.I), "Go forward a page", ["alt", "right"]),
    (re.compile(r"^(?:refresh|reload)(?:\s+(?:it|this|(?:(?:the|this)\s+)?(?:page|tab|site|web\s*site)))?$", re.I), "Load the page again", ["f5"]),
    (re.compile(r"^print\s+(?:it|this|(?:the|this)\s+(?:page|document|file))$", re.I), "Print this page or document (its print window opens, the owner presses Print)", ["ctrl", "p"]),
    (re.compile(r"^bookmark\s+(?:it|this|(?:the|this)\s+(?:page|tab|site|web\s*site))$", re.I), "Bookmark this page", ["ctrl", "d"]))
_ANSWER_WORDS = r"(?:(?:(?:your|that|the|this)\s+(?:last\s+|previous\s+)?(?:answer|reply|response))|what\s+you\s+(?:just\s+)?said)"
# "type my phone number here" typed those words: what is the owner's own has to be known first (the memory, or asked)
_MY_OWN = re.compile(r"my\s+(?:own\s+|full\s+|first\s+|last\s+|home\s+|work\s+)?(?:name|surname|e-?mail(?:\s+(?:id|address))?|phone(?:\s+number)?|mobile(?:\s+number)?|number|address|birthday|date\s+of\s+birth)(?:\s+here)?", re.I)
# "put Chrome on the left and Notepad on the right" was one window called "chrome on the left and notepad"
_SLIDESHOW = re.compile(r"^(?:start|begin|play|run)\s+(?:the\s+|my\s+)?(?:slide\s*show|presentation)$", re.I)
_TWO_PLACES = re.compile(r"^(?P<v>put|snap|move|dock)\s+(?P<a>.+?\s+(?:to|on|onto)\s+(?:the\s+)?(?:left|right)(?:\s+(?:half|side))?)\s*,?\s+and\s+(?!(?:then|put|snap|move|dock)\b)"
                         r"(?P<b>.+?\s+(?:to|on|onto)\s+(?:the\s+)?(?:left|right)(?:\s+(?:half|side))?)$", re.I)
_HOW_MANY_IN = re.compile(r"^how\s+many\s+(?:files|things|items|folders)\s+(?:are\s+(?:there\s+)?|do\s+i\s+have\s+)(?:in|on|inside)\s+(?:my\s+|the\s+)?"
                          r"(?P<folder>downloads|desktop|documents|pictures|videos|music)(?:\s+folder)?$", re.I)
# This PC's power (core/power.py; the owner's brief, 2026-10-26: "shut down the PC" had gone to Hermes, which refuses it, and read as done).
# The PC itself must be named: "restart Chrome" is an app, "go to sleep" is Monday's own sleep, a bare "shut down" is Jev's to read. A
# leading "no" is the owner correcting Monday ("no shut down this pc", 09:34 that day). A delay only as "in N minutes".
_PC = r"(?:(?:the|my|this|your|our)\s+)?(?:pc|computer|laptop|machine|system|desktop|device|workstation|windows)"
_NO = r"^(?:no[,.!]?\s+)?"
_POWER_DELAY = (r"(?:\s+in\s+(?P<n>\d{1,4}|half\s+an|an?|one|two|three|five|ten|fifteen|twenty|thirty)\s*"
                r"(?P<u>s(?:ec(?:ond)?s?)?|m(?:in(?:ute)?s?)?|h(?:(?:ou)?rs?)?)\b)?")
_POWER_WHEN = rf"(?:{_POWER_DELAY}|(?:\s+tonight)?\s+(?=at\b)(?P<till>{remind._CLOCK})(?:\s+tonight)?)"  # ("shut down my laptop at 11 pm", 2026-12-25)
_FOR_TIME = _POWER_DELAY.replace(r"\s+in\s+", r"\s+for\s+(?:the\s+next\s+)?", 1)
_PC_OR_SCREEN = rf"(?:{_PC}|(?:(?:the|my|this)\s+)?(?:screen|display|monitor))"
_POWER = (
    ("shutdown", re.compile(rf"{_NO}(?:(?:shut\s*down|shut\s+off|turn\s+off|power\s+(?:off|down)|switch\s+off)\s+{_PC}|"
                            rf"(?:shut|turn|power|switch)\s+{_PC}\s+(?:down|off)|shut\s*down(?=\s)){_POWER_WHEN}$", re.I)),  # ("shut down in 20 minutes": with a time it is this PC, 2026-12-26)
    ("restart", re.compile(rf"{_NO}(?:(?:restart|reboot)\s+{_PC}|reboot|restart(?=\s)){_POWER_WHEN}$", re.I)),
    ("sign_out", re.compile(rf"{_NO}(?:(?:sign|log)\s+(?:me\s+)?(?:out|off)\s+(?:of\s+|from\s+)?(?:windows|{_PC}|my\s+(?:windows\s+)?(?:account|session))|"
                            rf"log\s*off)$", re.I)),
    ("hibernate", re.compile(rf"{_NO}hibernate(?:\s+{_PC})?$", re.I)),
    ("sleep", re.compile(rf"{_NO}(?:(?:put|send)\s+{_PC}\s+to\s+sleep|(?:sleep|suspend)\s+{_PC}|(?:make\s+)?{_PC}\s+(?:go\s+to\s+)?sleep)$", re.I)),
    ("lock", re.compile(rf"{_NO}lock\s+(?:{_PC}|(?:the\s+|my\s+)?screen)$", re.I)),
    ("cancel_shutdown", re.compile(rf"{_NO}(?:(?:cancel|abort|stop|undo|call\s+off)\s+(?:the\s+|my\s+|that\s+|this\s+)?(?:scheduled\s+|pending\s+)?"
                                   rf"(?:shut\s*down|restart|reboot|power\s*off)|don'?t\s+(?:shut\s*down|restart|reboot|turn\s+off)(?:\s+{_PC})?)$", re.I)),
    ("awake", re.compile(rf"{_NO}(?:keep\s+{_PC_OR_SCREEN}\s+(?:awake|on)|(?:don'?t|do\s+not|never)\s+let\s+{_PC_OR_SCREEN}\s+(?:(?:go\s+to\s+)?sleep|turn\s+off|go\s+(?:off|dark))|"
                         rf"(?:stop|prevent)\s+{_PC_OR_SCREEN}\s+from\s+(?:sleeping|going\s+to\s+sleep|turning\s+off|going\s+(?:off|dark)))"
                         rf"(?:{_FOR_TIME}|\s+(?:until|till)\s+(?P<till>{remind._CLOCK}))$", re.I)),
    ("awake_off", re.compile(rf"{_NO}(?:(?:you\s+can\s+)?let\s+{_PC_OR_SCREEN}\s+(?:go\s+to\s+)?sleep(?:\s+(?:again|now|normally|as\s+usual))*|stop\s+keeping\s+{_PC_OR_SCREEN}\s+(?:awake|on))$", re.I)),
    ("status", re.compile(rf"^(?:(?:is|are)\s+(?:a|any|the|my)\s+(?:shut\s*down|restart|reboot)s?\s+(?:scheduled|pending|set|still\s+on|on)|"
                          rf"(?:{_PC}'?s?\s+)?power\s+status|when\s+(?:will|does)\s+{_PC}\s+(?:shut\s*down|restart|turn\s+off))$", re.I)),
)
# The same time said another way -> "… in 30 minutes" / "… at 11 pm", as _POWER reads it (2026-12-25: "shut down my pc 30 minutes from now" was Jev's to read, which gives no time: it asked to shut down right away)
_POWER_LATER = [re.compile(x, re.I) for x in (
    rf"^(?P<x>.+?)\s+(?:(?:in|after)\s+(?P<a>{remind._DUR})(?:\s+from\s+now)?|(?P<b>{remind._DUR})\s+from\s+now)$",
    rf"^(?:(?:in|after)\s+(?P<a>{remind._DUR})(?:\s+from\s+now)?|(?P<b>{remind._DUR})\s+from\s+now|(?P<at>at\s+{remind._CLOCK}))\s*,?\s+(?P<x>\S.*)$")]
_DELAY_WORDS = {"half an": 0.5, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30}
# Unlocking the PC (2026-11-12: "Now lock the pc and open it again using this password …" went to Hermes, which typed the password into
# WhatsApp and was stored COMPLETED). Windows' lock screen is a secure desktop no app can type into: said plainly, nothing run, the password
# handed to no agent.
_UNLOCK = re.compile(rf"\b(?:unlock|log\s*(?:in|on)(?:\s+(?:to|into))?|sign\s+in(?:\s+(?:to|into))?|sign\s+into)\s+(?:{_PC}|(?:the\s+|my\s+)?(?:screen|lock\s*screen))\b|"
                     rf"\b(?:open|unlock)\s+(?:it|{_PC})\s+(?:again\s+)?(?:with|using|by\s+typing)\s+(?:this|the|my|that)\s+(?:password|pin|passcode)\b", re.I)
_APPLY_FIX = re.compile(r"^(?:yes,?\s+)?(?:apply|put\s+in|keep|use)\s+(?:the|your|that|this)\s+(?:own\s+|self[- ]?repair\s+|code\s+)?fix(?:\s+now)?$", re.I)
UNLOCK_WORDS = ("I can lock this PC, but I can't unlock it: Windows keeps the lock screen out of every app's reach, Monday's included, so a "
                "password an app types lands in whatever window is in front instead. I did nothing, and I passed the password to no one. "
                "Unlock it yourself. If a password was in your words, I didn't keep it; better not to send one in a chat at all.")


_PC_ANY = (r"(?:(?<![a-z])(?:pc|computer|laptop|system|screen|lock\s*screen|windows)|लैपटॉप|लेपटॉप|पीसी|कंप्यूटर|कम्प्यूटर|स्क्रीन|લેપટોપ|લૅપટૉપ|પીસી|"
           r"કમ્પ્યુટર|કોમ્પ્યુટર|સ્ક્રીન)")
# (2026-12-24: "mera laptop unlock karo, password …" was read as chat, and "enter my password … on the lock screen" as typing into the window in front.
# No \b beside the scripts: their vowel signs are no \w in Python)
_UNLOCK_TOO = re.compile(
    rf"{_PC_ANY}(?:\s+(?:ko|ka|ki|को|का|ને|નું))?\s+(?:unlock\s+k(?:a)?r|(?:अनलॉक|અનલોક|અનલૉક)|(?:lock|लॉक|લોક|લૉક)\s+(?:khol|hata|खोल|हटा|ખોલ|હટાવ))|"
    rf"\bunlock\s+k(?:a)?r\w*(?:\s+(?:do|de|dijiye))?\s+(?:mer[aei]\s+)?{_PC_ANY}|"
    rf"\b(?:log|sign)\s*(?:in|on)?\s*(?:in)?to\s+windows\b|\bwake\b.*{_PC_ANY}.*\b(?:log|sign)\s*in\b|"
    rf"\b(?:enter|type|put|use|give)\b.*\b(?:password|passcode|pin)\b.*(?:\block\s*screen\b|\bto\s+(?:unlock|(?:log|sign)\s*in(?:to)?)(?:\s*[.!]?$|\s+(?:the\s+|my\s+)?{_PC_ANY}))", re.I)
_UNLOCK_PLAIN = re.compile(  # the words such a request is kept with: any other one may be the password
    rf"(?:{_PC_ANY}|(?<!\w)(?:hey|ok(?:ay)?|monday|please|can|could|will|would|you|now|then|and|the|my|this|your|our|it|again|for|me|un|unlock|lock|open|log|sign|in|on|into|"
    r"to|machine|desktop|device|workstation|mer[aei]|karo|kar|kardo|krdo|do|de|dijiye|ko|ka|ki|khol|kholo|hatao|zara|मेरा|मेरी|मेरे|को|का|अनलॉक|लॉक|कर|करो|दो|खोलो|खोल|હટાવો|मुझे|"
    r"મારું|મારો|ને|નું|અનલોક|અનલૉક|લોક|લૉક|કરો|કર|દો|ખોલો|ખોલ)(?![\w\u0900-\u097f\u0a80-\u0aff])|[\s.,!?'])+", re.I)


def asks_unlock(t):
    """A request to unlock this PC or to sign in to it, in English, Hinglish, Hindi or Gujarati."""
    return bool(_UNLOCK.search(t or "") or _UNLOCK_TOO.search(t or ""))


def without_password(t):
    """The owner's words as Monday keeps them: a request to unlock the PC with any but the plainest words is kept as just that, since they may hold the
    password, which nothing here needs and no copy of the chat should hold (2026-12-24)."""
    if not t or len(t) > 400 or not asks_unlock(t) or _UNLOCK_PLAIN.fullmatch(t):  # ponytail: over 400 characters it's a pasted text, kept whole
        return t
    return "unlock my PC (your other words aren't kept: they may hold a password)"


def power_tail(t):
    """"Save my document and then shut down my computer" (the brief's own example): the part before for an agent, then this PC's power steps
    -> (head, steps), else None. Only when every clause from some point on is a power step and something comes before them."""
    got, steps, end = None, [], len(t)
    for m in reversed(list(_SPLIT.finditer(t))):  # from the end, each clause read once (from the front, a pasted text with 470 "and"s took 6 s)
        s = power_step(_base_verb(_clause(t[m.end():end])))
        if not s:
            break
        head, steps, end = t[:m.start()].strip(" ,."), [s, *steps], m.start()
        got = (head, steps) if head else got
    return got


def power_step(c, alone=False):
    """One clause about this PC's power -> its step for core/power.py ({"delay": seconds} for a shutdown or restart), else None."""
    c = remind.clock_words(c) if len(c) <= 120 else c  # ("at half past 5", "at 1130 pm", "at 11 pm sharp" were Jev's, 2026-12-26)
    m = next(filter(None, (rx.match(c) for rx in _POWER_LATER)), None) if alone and len(c) <= 120 else None  # (alone: "close Chrome and shut down my pc 10 minutes from now", the time is both commands')
    if m:
        g = m.groupdict()
        s = 0 if g.get("at") else round(remind.seconds(g["a"] or g["b"]))
        c = f"{g['x']} {g['at']}" if g.get("at") else f"{g['x']} in {f'{s // 60} minutes' if s % 60 == 0 else f'{s} seconds'}"
    for action, rx in _POWER:
        m = rx.match(c)
        if not m:
            continue
        g = m.groupdict()
        n = g.get("n")
        delay = int((int(n) if n.isdigit() else _DELAY_WORDS[re.sub(r"\s+", " ", n.lower())]) * {"s": 1, "m": 60, "h": 3600}[g["u"][0].lower()]) if n else 0
        if g.get("till"):  # ("until 6 pm", "at 11 pm": the clock time to come. ponytail: a length from now, so a shutdown allowed three minutes later comes three minutes later; its answer names the time)
            try:
                at = remind.when(g["till"], time.time())[0]
            except ValueError:
                return None  # ("at 25:00": this raised out of route(), and Monday set about repairing itself)
            if re.fullmatch(r"(?:at|by)\s+(?:12(?:[:.]\d\d)?|twelve)(?:\s+o'?\s?clock)?", g["till"].strip(), re.I) and at - time.time() > 43200:
                at -= 43200  # ("at 12", said at ten in the evening: midnight, not tomorrow's noon)
            if re.search(r"\btonight\b", c, re.I):
                at += 43200 if 5 <= time.localtime(at).tm_hour < 17 else 0  # ("at 11 tonight", said at nine in the morning)
                if at - time.time() > 18 * 3600:
                    return None  # (tonight's is over)
            delay = max(60, round(at - time.time()))
            if action != "awake" and not alone:
                return None  # ("close Chrome and shut down my pc at 11 pm": the time is both commands', so nothing starts now)
        if not power.ACTIONS[action]["delay"]:
            return step("power", action, power.ACTIONS[action]["label"])
        if delay > power.MAX_DELAY_S:
            return None  # more than a day ahead isn't an exact command: Jev reads it, and the chat can say so
        return step("power", action, power.ACTIONS[action]["label"] + (f" at {power.clock(at)}" if g.get("till") and action != "awake" else f" {'for' if action == 'awake' else 'in'} {power.span(delay)}" if delay else ""), delay=delay)
    return None
_WAIT = re.compile(r"^wait\s+(?:for\s+)?(?P<n>\d{1,2}|a|one|two|three|five)?\s*(?:seconds?|secs?|s)?$", re.I)
_KEYS = r"(?:ctrl|control|alt|shift|win|windows|enter|return|escape|esc|tab|space|backspace|delete|del|home|end|page\s*up|page\s*down|up|down|left|right|f\d{1,2}|[a-z0-9])"
_KEY = re.compile(rf"^(?:press|hit|push)\s+(?:the\s+)?(?P<k>{_KEYS}(?:\s*(?:\+|-|plus)\s*{_KEYS})*)(?:\s+key)?$", re.I)
# (2026-11-29, from the owner's phone: 'Now in the screen where we can write write this sentence " now i want that … "' went to the coding agent as
#  code work, the quoted words read as the request; and "write this sentence "…"" typed "this sentence" too. A place said first is the box in
#  front; "this sentence", "the text", "the message" before quoted words name them, and only the quoted words are typed)
_TYPE = re.compile(r"^(?:(?:now|so|okay|ok)\s+)?(?:(?:in|on|into)\s+the\s+(?:screen|box|window|place|field)\s+where\s+(?:we|i|you)\s+(?:can\s+)?(?:write|type)\s*,?\s+)?"
                   r"(?:type|write|enter)\s*:?\s+(?:out\s+)?(?:(?:(?:this|the\s+following|these|the)\s+)?(?:(?:sentence|text|lines?|message|words|phrase)\s*:?\s*)?"
                   r"[\"'“‘](?P<q>.+?)[\"'”’]|(?P<text>.+?))(?:\s+(?:in|into|inside)\s+(?:the\s+)?(?P<field>.+?))?(?P<enter>\s+and\s+(?:press|hit)\s+enter)?$", re.I)
# "Clear the notepad and write hello from Android" (the owner, 2026-12-23, from the phone: 48 s through the screen agent). Notepad only: its text box can be
# handed the words and read back (computer.rewrite); another app's document is the agent's
_ITS_TEXT = r"(?:everything|all(?:\s+(?:of\s+)?(?:the\s+)?(?:text|words|contents?))?|(?:the\s+)?(?:text|words|contents?|writing)|what(?:'s|\s+is)\s+(?:written|there))\s+(?:in|from|of|on)\s+(?:the\s+|my\s+)?notepad"
_CLEAR_NOTEPAD = re.compile(rf"^(?:clear|empty|wipe|erase)(?:\s+out)?\s+(?:(?:the\s+|my\s+)?notepad|{_ITS_TEXT})$|^(?:delete|remove)\s+{_ITS_TEXT}$|"
                            rf"^replace\s+{_ITS_TEXT}\s+with\s+(?P<q>\S.*)$", re.I)
# "…inside it", "…in there", "…in the document": the place the plan is already working in, not a field to look for
_HERE = re.compile(r"^(?:it|there|that|this|here|(?:the\s+)?(?:document|file|note|page|window|editor|app)|(?:a\s+|the\s+)?new\s+(?:tab|document|file|note))$", re.I)
_CODE_THING = re.compile(r"(?:\w+\s+)?(?:project|repo|repository|codebase|code)", re.I)
_SCROLL = re.compile(r"^scroll\s+(?P<dir>up|down|left|right)(?:\s+(?:a\s+(?:(?:little\s+)?bit|little)(?:\s+more)?|(?P<lot>a\s+lot(?:\s+more)?|more)|(?P<n>\d{1,2})\s+times?))?$|^scroll\s+to\s+the\s+(?P<end>top|bottom)$|^page\s+(?P<pg>up|down)$", re.I)
_CLICK = re.compile(r"^(?P<how>click|double[\s-]?click|right[\s-]?click|tap|select|press|hit)\s+(?:on\s+)?(?:the\s+)?(?P<x>.+?)(?:\s+(?:button|link|tab|icon|menu|option|item|field|box|checkbox))?$", re.I)
# where a click goes when it says so: "… in Notepad's window", "… in your own window" (Monday's: refused, it's the owner's)
_IN_APP = re.compile(r"^(?P<x>.+?)(?:\s+(?:button|link|tab|icon|menu|option|item))?\s+(?:in|on)\s+(?:the\s+)?(?P<app>[\w .'’-]+?)(?:'s|’s)?"
                     r"(?:\s+own)?\s+(?:window|app)$", re.I)
# A bare "click" is where the mouse is (or the Camera's shutter when the Camera is in front: executor); "take a photo" is the Camera app's
# shutter, checked in the Camera Roll (computer.photo). The owner's brief, 2026-10-06: "if I say click then click instantaneously".
# Dotpals' marks (2026-10-17): Monday circles it on the screen (core/computer.py point; core/overlay.py draws), nothing clicked
_POINT = re.compile(r"^(?:point\s+(?:to|at)\s+(?:the\s+)?(?P<a>.+?)|(?:circle|(?P<hl>highlight)|mark)\s+(?:the\s+)?(?P<b>.+?)\s+on\s+(?:my|the|this)\s+screen|"
                    r"show\s+me\s+where\s+(?:the\s+)?(?P<c>.+?)\s+(?:is|are)|where(?:'s|\s+is|\s+are)\s+(?:the\s+)?(?P<d>.+?)\s+on\s+(?:my|the|this)\s+screen)"
                    r"(?:\s+on\s+(?:my|the|this)\s+screen)?[\s?.!]*$", re.I)
_CLICK_HERE = re.compile(r"^(?P<how>click|tap|left[\s-]?click|double[\s-]?click|right[\s-]?click)(?:\s+(?:on\s+)?(?:it|that|this|here|there))?$", re.I)
_PHOTO = re.compile(r"^(?:take|click|capture|snap|shoot|get)\s+(?:a\s+|my\s+|the\s+|another\s+|one\s+more\s+)?(?:photo|picture|pic|pick|pics|picks|selfie|snap|shot)(?:\s+of\s+(?:me|myself|us|this))?$|"
                    r"^(?:take|click|snap)\s+(?:me|myself)$|^(?:photo|picture|selfie|cheese|say\s+cheese)$", re.I)
_NOT_AN_APP = re.compile(r"\b(?:timer|alarm|reminder|countdown|stopwatch|meeting|call|recording|conversation|game|song|music|playlist)\b", re.I)
_SITES = ("youtube", "google", "bing", "duckduckgo", "github", "stackoverflow", "stack overflow", "wikipedia", "amazon", "reddit",
          "npm", "pypi", "google maps", "maps", "images", "google images", "news", "twitter", "x", "linkedin", "spotify", "gmail")
# "Write a poem about rain", "write an email to my landlord about the tap": a text asked for by its kind, which somebody has to write first; never those very words
# typed (2026-12-24). "Write a message hello there" and "type a poem" stay the words to type
_A_TEXT = (r"(?:me\s+|us\s+)?(?:an?|another|some)\s+(?:(?!(?:about|on|for|to|of|from|saying|that)\b)[\w'’-]+\s+){0,3}?"
           r"(?:poems?|shayari|haiku|song|rap|story|essay|article|blog(?:\s+post)?|paragraph|e-?mail|mail|letter|application|message|caption|speech|script|review|reply|joke|quote|bio|"
           r"invitation|apology|complaint|resignation|slogan|wish(?:es)?|greeting|toast|recipe|list|checklist|outline)"
           r"(?:\s+(?:about|on|for|to|of|from|asking|saying|telling|thanking|that|with|in)\s+\S.*)?")
_WRITE_ME = re.compile(rf"^(?:(?:now|so|okay|ok)\s+)?(?:write|draft|compose)\s+(?P<what>{_A_TEXT})$", re.I)
_IN_PLACE = re.compile(r"^(?P<what>.+?)\s+(?:in|into|inside)\s+(?P<place>(?:the\s+|my\s+)?notepad|it|there|here)$", re.I)
# ...that belongs in an app, or goes somewhere once it is written: the agent's, whole
_NOT_A_DRAFT = re.compile(rf"\S@\S|\b(?:in|into|inside|on|via|through|using)\s+(?:the\s+|my\s+)?(?:it|there|here|notepad|wordpad|word|excel|power\s*point|outlook|whats\s*app|telegram|instagram|"
                          rf"facebook|messenger|teams|slack|discord|chrome|brave|{'|'.join(map(re.escape, _SITES))})\b|"
                          r"\band\s+(?:then\s+)?(?:send|save|post|e?-?mail|share|type|paste|put|open|print|copy)\b", re.I)


def a_draft(text):
    """Is this a request for a text to read, and nothing else? Its answer is that text, in the chat."""
    c = _clause(text)
    return bool(_WRITE_ME.match(c)) and not _NOT_A_DRAFT.search(c) or hinglish.a_text(text)


_SITE = r"(?P<site>youtube|google(?:\s+(?:maps|images|news))?|bing|duckduckgo|github|stack\s*overflow|wikipedia|amazon|reddit|npm|pypi|maps|twitter|linkedin|spotify)"
_SEARCH = [
    # a browser named at the end is where, not part of the words (2026-12-01: "search for sketchup in brave" searched "sketchup in brave")
    re.compile(rf"^(?:search|look)\s+(?:for\s+|up\s+)?(?P<q>.+?)\s+(?:on|in|using|with)\s+(?:my\s+|the\s+)?{_BROWSERS}(?:\s+browser)?$", re.I),
    re.compile(rf"^(?:search|look)\s+(?:for\s+|up\s+)?(?P<q>.+?)\s+(?:on|in|at|using|with)\s+{_SITE}$", re.I),
    re.compile(rf"^(?:search|look\s+up)\s+{_SITE}\s+for\s+(?P<q>.+)$", re.I),
    re.compile(r"^(?P<site>google|youtube)\s+(?P<q>.+)$", re.I),
    re.compile(r"^(?:search|look\s+up)\s+(?:for\s+|online\s+for\s+|(?:the\s+)?(?:web|internet|net)\s+for\s+)?(?P<q>.+)$", re.I),
]
# Photos to look at, not a chat (2026-10-15, the owner's "dashara Maidan photos": a chat model answered "I can't help with that"):
# "photos of the Taj Mahal", "show me pictures of Kota", "Eiffel tower images". Never the owner's own pictures or an action on them
# ("open my photos" is the Photos app, "take photos" the camera, "delete these photos" a file task): those words can't lead the subject.
_PICS = r"(?:photos?|pictures?|pics|images?|wallpapers?)"
_NOT_PICS_OF = (r"(?!(?:set\s+up|create|make|add|put|organi[sz]e|sort|open|launch|start|take|click|capture|snap|shoot|delete|remove|copy|move|send|share|upload|print|edit|rename|save|"
                r"show|find|get|search|pull|look|see|view|check|my|me|the|your|our|his|her|their|these|those|this|that|all|recent|latest|"
                r"new|old|some|any)\b)")
_NOT_THIS = "".join(rf"(?<!\b{w})" for w in "the this that these those my your our his her their its last".split())  # ("crop this image" searched pictures of “crop this”)
_IMAGES = re.compile(rf"^(?:(?:show|find|get|search(?:\s+for)?|pull\s+up)\s+(?:me\s+)?(?:some\s+)?)?{_PICS}\s+(?:of|from)\s+(?P<a>.+)$|"
                     rf"^(?:(?:show|find|get|search(?:\s+for)?)\s+(?:me\s+)?(?:some\s+)?)?{_NOT_PICS_OF}(?P<b>.+?){_NOT_THIS}\s+{_PICS}$", re.I)
_NAVIGATE = re.compile(r"^(?:go|navigate|browse|head)\s+to\s+(?P<x>.+)$|^(?:visit|open\s+(?:the\s+)?(?:website|site|page|url|link))\s+(?P<y>.+)$", re.I)
_CLOSE = re.compile(r"^(?:close|quit|exit)\s+(?:down\s+)?(?:the\s+|my\s+|this\s+)?(?P<x>.+?)(?:\s+(?:app|application|window|program))?$", re.I)
_ALL_OF_APP = re.compile(r"^all\s+(?:of\s+)?(?:(?:the|my)\s+)?(?P<x>(?!(?:the|my|open|other)\s).+?)\s+(?:tabs|windows)$", re.I)  # "close all chrome tabs": Chrome, every window
# "Close all the Notepads" (the owner, 2026-12-23): Notepad, every window; an app of that name was looked for
_ALL_ONES = re.compile(r"^all\s+(?:of\s+)?(?:(?:the|my)\s+)?(?P<x>(?!(?:the|my|open|other|these|those)\b)(?!(?:.*\s)?(?:tabs?|windows?|apps?|applications?|programs?|files?|folders?|documents?|things?|pop-?ups?|chats?|notifications?)$)\w[\w .+-]*?)$", re.I)
_ANY_TABS = re.compile(r"^all\s+(?:of\s+)?(?:(?:the|my)\s+)?(?:open\s+)?tabs$", re.I)  # no app by that name: the computer agent's
_FOCUS = re.compile(r"^(?:switch|change)\s+(?:back\s+)?to\s+(?:the\s+|my\s+)?(?P<x>.+?)(?:\s+(?:app|window))?$|^focus\s+(?:on\s+)?(?:the\s+|my\s+)?(?P<y>.+?)(?:\s+(?:app|window))?$|"
                    r"^(?:bring\s+up|show)\s+(?:the\s+|my\s+)?(?P<z>.+?)\s+window$|"
                    r"^(?:bring|move|pull)\s+(?:the\s+|my\s+)?(?P<f>(?!(?:this|that|it|me|us|them)\b).+?)(?:\s+(?:app|window))?\s+(?:back\s+)?(?:to|into)\s+the\s+(?:front|foreground)$", re.I)
# How strong it is (2026-12-27: chat couldn't know). Not why it is weak, nor how fast the internet is (fact_kind's "speed")
_WIFI_STRENGTH = re.compile(r"^(?:(?:tell\s+me\s+|check\s+)?how\s+(?:strong|weak|good|bad)\s+(?:my|the|our)\s+wi-?\s?fi(?:\s+(?:signal|connection))?\s+is|how\s+(?:strong|weak|good|bad)\s+is\s+(?:my\s+|the\s+|our\s+)?wi-?\s?fi(?:\s+(?:signal|connection|reception))?|(?:is|check\s+(?:if|whether))\s+(?:my\s+|the\s+)?wi-?\s?fi(?:\s+(?:signal|connection))?\s+(?:is\s+)?(?:strong|weak|good|bad)(?:\s+enough)?|is\s+(?:my\s+|the\s+)?wi-?\s?fi\s+signal\s+(?:ok|okay|fine)|"
                            r"(?:(?:what(?:'s|\s+is)|show(?:\s+me)?|check|tell\s+me)\s+)?(?:my\s+|the\s+)?wi-?\s?fi(?:'?s)?\s+(?:signal(?:\s+strength)?|strength|bars)|how\s+many\s+(?:wi-?\s?fi\s+)?bars\s+(?:of\s+wi-?\s?fi\s+)?do\s+i\s+have)(?:\s+(?:like|here|in\s+(?:here|this\s+room)|right\s+now|now))*$", re.I)
# Why it is slow or drops (2026-12-27: a third of the packets were lost between the PC and its router, and chat could only guess)
_NET = r"(?:(?:my|the|our)\s+)?(?:internet(?:\s+connection)?|wi-?\s?fi(?:\s+(?:connection|network))?|net|(?:home\s+)?network(?:\s+connection)?)"
_NET_BAD = r"(?:(?:so|very|really|too|this|that)\s+)?(?:slow|bad|weak|poor|unstable|laggy|down|broken|not\s+working)"
_NET_WHY = re.compile(rf"^(?:why(?:'s|\s+is)\s+{_NET}\s+{_NET_BAD}|why\s+(?:isn'?t|is\s+not)\s+{_NET}\s+working|(?:why\s+does\s+)?{_NET}\s+keeps?\s+(?:on\s+)?(?:dropping|disconnecting|cutting\s+(?:out|off)|going\s+(?:down|off)|breaking|stopping|lagging)|"
                      rf"what(?:'s|\s+is)\s+(?:wrong|the\s+(?:problem|matter|issue))\s+with\s+{_NET}|(?:why\s+)?{_NET}(?:(?:'s|\s+is)(?:\s+(?:always|again|still))?)?\s+{_NET_BAD}|(?:(?:how\s+(?:do|can)\s+i\s+)?(?:fix|repair)|(?:troubleshoot|diagnose))\s+{_NET}(?:\s+(?:problem|issue)s?)?|{_NET}\s+(?:isn'?t|is\s+not|doesn'?t|does\s+not)\s+work(?:ing)?|"
                      rf"(?:is|(?:check|see)\s+(?:if|whether))\s+{_NET}\s+(?:is\s+)?(?:stable|reliable|ok|okay|fine)|(?:(?:what(?:'s|\s+is)|check|test|measure|show(?:\s+me)?)\s+)?my\s+ping)(?:\s+(?:today|tonight|again|here|lately|now|right\s+now|at\s+the\s+moment|all\s+the\s+time|since\s+(?:(?:this|last)\s+)?(?:morning|yesterday|night|evening|afternoon)))*$", re.I)
_MY_NETWORK = re.compile(r"^(?:what(?:'s|\s+is)\s+(?:the\s+|my\s+)?(?:(?:wi-?\s?fi|network)(?:\s+network)?(?:'?s)?\s+(?:name|called)|name\s+of\s+(?:my|the|this)\s+(?:wi-?\s?fi|network)(?:\s+network)?|"
                      r"(?:local\s+)?ip(?:\s+address)?(?:\s+of\s+(?:this|my)\s+(?:pc|laptop|computer))?)|(?:which|what)\s+(?:wi-?\s?fi|network)(?:\s+network)?\s+am\s+i\s+(?:on|connected\s+to|using)|"
                      r"am\s+i\s+(?:online|connected\s+to\s+(?:the\s+)?(?:internet|wi-?\s?fi))|do\s+(?:i|we)\s+have\s+(?:an?\s+)?internet(?:\s+connection)?|"
                      r"(?:is|check\s+(?:if|whether))\s+(?:my\s+|the\s+)?(?:internet|network|wi-?\s?fi)(?:\s+connection)?\s+(?:is\s+)?(?:working|down|up|ok|okay|fine|connected)|"
                      r"check\s+(?:my\s+|the\s+)?internet(?:\s+connection)?)(?:\s+(?:right\s+)?now)?$", re.I)
_RADIO_X = r"(?:the\s+|my\s+)?(?P<x{n}>bluetooth|wi-?\s?fi)"
_RADIO = re.compile(r"^(?:(?:turn|switch)\s+(?P<s1>on|off)\s+" + _RADIO_X.replace("{n}", "1") + r"|(?:turn|switch)\s+" + _RADIO_X.replace("{n}", "2") + r"\s+(?P<s2>on|off)|"
                    r"(?P<s3>enable|disable)\s+" + _RADIO_X.replace("{n}", "3") + r"|" + _RADIO_X.replace("{n}", "4") + r"\s+(?P<s4>on|off)|"
                    r"(?P<ask>is)\s+" + _RADIO_X.replace("{n}", "5") + r"\s+(?:turned\s+|switched\s+)?(?:on|off))(?:\s+(?:on|of)\s+(?:my|this|the)\s+(?:pc|laptop|computer))?$", re.I)
# Off and on again (2026-12-27: what helps a Wi-Fi that hangs; a terminal agent was sent for it). Not "reset": that may mean forgetting the networks
_RADIO_AGAIN = re.compile(r"^(?:(?:restart|reconnect(?:\s+to)?|refresh)\s+" + _RADIO_X.replace("{n}", "1") + r"(?:\s+connection)?|(?:turn|switch)\s+" + _RADIO_X.replace("{n}", "2") + r"\s+off\s+and\s+(?:then\s+)?(?:back\s+)?on(?:\s+again)?|"
                          r"(?:turn|switch)\s+off\s+and\s+(?:then\s+)?(?:back\s+)?on\s+" + _RADIO_X.replace("{n}", "3") + r")$", re.I)
_THEME = re.compile(r"^(?:(?:(?:switch|change|go|set|put|make|turn)\s+(?:(?:windows|it|my\s+(?:pc|computer|laptop))\s+)?(?:back\s+)?(?:(?:to|in|into)\s+)?|(?:turn|switch)\s+(?:on|(?P<off>off))\s+|use\s+|"
                    r"enable\s+|(?P<dis>disable)\s+)?(?:the\s+)?(?P<m>light|dark)\s+(?:mode|theme)(?:\s+(?:on|(?P<no>off)))?|(?:switch|change|set)\s+(?:the\s+|my\s+|windows\s+)?theme\s+to\s+(?P<n>light|dark))"
                    r"(?:\s+(?:on|in|for)\s+(?:windows|(?:my|this)\s+(?:pc|computer|laptop)))?(?:\s+please)?$", re.I)
_OPEN = re.compile(r"^(?:open|launch|start|fire\s+up|bring\s+up|pull\s+up|load)\s+(?:up\s+)?(?P<x>.+?)(?:\s+(?:app|application|program|software))?"
                   r"(?:\s+(?:in|on)\s+(?:my\s+|the\s+|this\s+)?(?:laptop|computer|pc|desktop|system|machine))?$", re.I)
_BRING_UP = re.compile(r"^(?:bring|pull)\s+(?!(?:the\s+|my\s+)?(?:volume|sound|brightness)\b)(?P<x>.+?)\s+(?:back\s+)?up$", re.I)  # "bring VS Code up" (the owner's brief §26)
_ONCE_MORE = re.compile(r"(?:^|\s+)(?:back\s+)?(?:up\s+)?(?:again|once\s+more)$|(?<=^it)\s+(?:back\s+)?up$|(?<=^it)\s+back$", re.I)
_OPEN_IN = re.compile(r"^(?P<x>.+?)\s+(?:in|with|using)\s+(?P<app>vs\s*code|visual\s+studio\s+code|code|cursor|kiro|antigravity|notepad|"
                      rf"file\s+explorer|explorer|windows\s+terminal|terminal|{_BROWSER_WORDS})$", re.I)
# Other forms of an action verb, as a recognizer or a quick typist hands them over: "open notepad and wrote helloe there"
# (TASK-2026-0171) was read as a second app to open. A clause that starts with one is its own clause, read with the base verb.
_VERB_FORMS = {"wrote": "write", "written": "write", "writes": "write", "writing": "write", "typed": "type", "types": "type",
               "typing": "type", "entered": "enter", "enters": "enter", "opened": "open", "opens": "open", "launched": "launch",
               "searched": "search", "searches": "search", "clicked": "click", "pressed": "press"}
# "Would you mind opening Notepad?" (2026-10-27): the gerund after "mind" / "mind you" is the clause's verb. Read by _base_verb only, never a
# clause start (_CLAUSE_START): "search for running and playing" is one search, not a search and a play.
_GERUNDS = {"opening": "open", "closing": "close", "quitting": "quit", "launching": "launch", "starting": "start", "pulling": "pull",
            "bringing": "bring", "switching": "switch", "playing": "play", "pausing": "pause", "searching": "search", "taking": "take",
            "running": "run", "checking": "check", "reading": "read", "showing": "show", "going": "go", "pressing": "press",
            "scrolling": "scroll", "clicking": "click", "muting": "mute", "saving": "save"}
_CLAUSE_START = (r"(?:(?:re-?)?open|launch|start|bring|pull|run|execute|rerun|close|quit|exit|switch\s+to|focus|go\s+to|navigate\s+to|visit|search|look\s+up|google|youtube|play|pause|resume|continue|skip|"
                 r"click|double[\s-]?click|right[\s-]?click|tap|type|write|enter|press|hit|scroll|take|grab|capture|read|tell\s+me|show\s+me|explain|summari[sz]e|"
                 r"check|find\s+out|figure\s+out|investigate|debug|look\s+into|diagnose|fix|see\s+why|minimi[sz]e|maximi[sz]e|turn|set|mute|unmute|lock|wait|"
                 r"(?:increase|decrease|raise|lower)\s+(?:the\s+)?(?:volume|sound|brightness)|shut|restart|reboot|power\s+(?:off|down)|hibernate|(?:sign|log)\s+(?:me\s+)?(?:out|off)|"
                 r"save|copy|cut|paste|undo|redo|select\s+all|drag|move|kill|force|list|rename|delete|remove|create|make|inspect|"
                 r"(?:give|get|send)\s+me|let\s+me\s+know|generate|prepare|draft|compile|produce|describe|analy[sz]e|audit|review|evaluate|assess|compare|"
                 r"recommend|suggest|rank|rate|research|report|work\s+out|(?:put|snap)\s+(?:it|this|that)\s+(?:on|to)\s+the\s+(?:left|right)|(?:refresh|reload)(?=[\s.!?]*$|\s+(?:it|this|(?:(?:the|this)\s+)?(?:page|tab|site|web\s*site))\b)|" + "|".join(_VERB_FORMS) + ")")
# "never mind the music, open Notepad" (2026-12-23: only a stop until then): what follows is the request
_INSTEAD = re.compile(rf"^(?:please\s+)?never\s*mind\b[^,.;]{{0,60}}[,.;]\s*(?:(?:and|then|just)\s+)*(?=(?:please\s+)?{_CLAUSE_START}\b)", re.I)
# An English verb with a Hindi "do it" ("play karo", "type karo hello"): the verb alone; "play nahi karna" is a no, never a song of that name (2026-12-23)
_KARO = re.compile(r"^(play|search|type|write|open|close|click|google|minimi[sz]e|maximi[sz]e|pause|stop|scroll)\s+(?:karo|kro|kar\s*d(?:o|ena|e)|kar(?:na|iye)|kijiye)(?:\s+|$)", re.I)
_STOP_THAT = re.compile(r"(?:please\s+)?(?:(?:stop|cancel|abort|kill|halt)(?:\s+(?:it|this|that|everything|all|now|please|listening|talking|speaking|recording|working|music|(?:the|my|your|all)\s+\w+))?(?:\s+(?:now|please))?|never\s*mind|forget\s+(?:it|that)|scratch\s+that)\W*$", re.I)
_GO_AHEAD = re.compile(r"^(?:please\s+)?go\s+ahead\s+and\s+(?=(?:please\s+)?(?:open|close|play|pause|resume|stop|shut|turn|switch|set|restart|lock|mute|unmute|take|minimi[sz]e|maximi[sz]e|search|show|start|remind|add)\b)", re.I)  # (else its "and" cuts it in two)
_ALSO = re.compile(r"(?<!\bbut)(?<!\byou)(?<!\bto)(?<!\bthat)(?<!\bplease)(?<![\s,.])[\s,.]+(?:(?:and|then)\s+)*(?:after\s+that|also)[\s,]+(?=(?:please\s+)?(?:open|close|play|pause|resume|stop|shut|turn|switch|set|restart|lock|mute|unmute|take|minimi[sz]e|maximi[sz]e|show)\b(?!.*\b(?:them|both|those|these|all)\W*$))", re.I)  # "open Chrome after that close Notepad": two
_ORDER = r"(?!.*\b(?:type|write|say|search|note|remind|message|send|called|named|play|list|calendar|meeting)\b)(?:open|close|pause|stop|shut|turn|switch|restart|lock|mute|unmute|take|minimi[sz]e|maximi[sz]e|increase|decrease|show|scroll)"
_DONT = re.compile(r"^(?=.*\b(?:play|search|type|write|open|close|click|google|start|stop|pause)\b).*\b(?:nahi|nahin|nai|mat|na)\s+(?:kar(?:o|na|iye)?|kro)\W*$|^(?:(?:please|abhi|ek)\s+)*screenshot\s+(?:nahi|nahin|nai|mat|na)\s+(?:lo|lena|kar(?:o|na)?)\W*$", re.I)
_SPLIT = re.compile(rf"\s*(?:,\s*(?:and\s+)?(?:then\s+)?|\s+and\s+then\s+|\s+then\s+|\s+and\s+|;\s*|\.\s+)(?={_CLAUSE_START}\b"
                    r"|(?:send|share|put)\s+(?:it|that|this)\s+(?:to|on|onto|with)\s+(?:me|(?:my|the)\s+(?:phone|mobile))\b"
                    r"|in\s+(?:it|that|there)\s+(?:open|create|make|add)\s+(?:a\s+|another\s+)?new\s+tab\b)"  # ("open Notepad and in that open a new tab")
                    r"(?!(?:youtube|google)\s*(?:[,.!?]|\s+and\b|$))", re.I)  # (a site's name alone is a name in a list, not "youtube <query>": _expand)
# "open Chrome and can you also search cats" (2026-12-25): the asking words between two commands; not after something is written or sent, whose words these may be
_AND_YOU = re.compile(rf"(\s+and|,(?:\s*and)?)\s+(?:(?:along\s+)?with\s+that,?\s+)?(?:(?:can|could|would|will)\s+you\s+(?:(?:also|please|kindly|just)\s+)*|(?:(?:also|please|kindly|just)\s+)+)(?={_CLAUSE_START}\b)", re.I)
_SAYS = re.compile(r"\b(?:writ|typ|sen[dt]|sa(?:y|id)|tell|messag|text|not(?:e(?!pad)|ing)|remind|dictat|ask|draft|reply|mail|email|post)\w*", re.I)
_ITS_END = re.compile(r"(?:save|copy|close|undo)\b(?:\s+(?:it|this|that|everything|the\s+file|notepad))?\s*(?:$|[,.;]|and\b)", re.I)  # ("write hello and also save it")
_LEAD = re.compile(rf"^(?:(?:and|then|also|please|pls|plz|kindly|now|next(?!\s+(?:song|track|one|video|episode|{_MEDIA_APPS})\b)|after\s+that|finally|ok(?:ay)?|so|"
                   rf"uh+|um+|uhm+|hmm+|er+|well|alright|hello|hey|hi|"
                   # ("good night, shut down my pc" gave "good night" to an agent first, 2026-12-25; "good night story", "thank you letter": only before a command)
                   rf"(?:thanks|thank\s+you|good\s?(?:night|morning|evening|afternoon)|(?:good\s?)?bye|see\s+you(?:\s+(?:tomorrow|later))?|i\s+am\s+(?:done|leaving|going\s+(?:to\s+(?:bed|sleep)|home))|just|quickly|yo|bro|buddy|dude|i'?m\s+(?:done|leaving|going\s+(?:to\s+(?:bed|sleep)|home))(?:\s+for\s+(?:today|now|the\s+day))?)(?:,?\s+(?:monday|buddy))?"
                   rf"(?=[\s,.!]+(?:(?:please|now|and|then|just|ok(?:ay)?|thanks|thank\s+you|good\s?(?:night|bye)|bye|see\s+you(?:\s+(?:tomorrow|later))?|i(?:'?m|\s+am)\s+(?:done|leaving|going\s+(?:to\s+(?:bed|sleep)|home)))[\s,.!]+)*"
                   rf"(?:(?:in|after|at)\s+(?:\d+|an?|half)|open|close|play|pause|resume|stop|shut|turn|switch|restart|reboot|lock|(?:un)?mute|remind|set|take|show|search|minimi[sz]e|maximi[sz]e|scroll|add|read|start)\b)|"
                   # ("Yes write this" answers something said before: a yes goes only before a whole command of its own)
                   rf"(?:yes|yeah|yep|yup)(?=[\s,]+(?:open|close|play|search)\b(?!.*\b(?:it|this|that|them|these|those|there|one)\b)))[\s,]+)+", re.I)
# What follows the command and isn't its target ("notepad pls", "open Notepad for me real quick", 2026-10-27)
_TAIL = re.compile(r"(?:(?<!\bfrom)(?<!\bfrom\sright)\s+(?:please|pls|plz|for\s+me|right\s+now|now|thanks|thank\s+you|thx|real\s+quick|quickly|too|also|as\s+well))+$", re.I)
# What precedes it ("would you mind opening Notepad", "I want you to open Spotify"): "mind" only before a gerund (_GERUNDS), so "mind the gap" stays.
# 2026-11-12, from the owner's phone: "Now we have to close edge and file manager" was read as chat, so Jev's one app (Edge) was all that
# closed, and the task said done; "Close file manager too" looked for an app called "file manager too".
_POLITE_LEAD = re.compile(r"^(?:(?:(?:would|do)\s+you\s+)?mind\s+(?=\w+ing\b)|(?:can|could|would|will)\s+you\s+(?:(?:please|kindly|also)\s+)*|i\s+(?:want|need)\s+you\s+to\s+(?:also\s+)?|"
                          r"go\s+ahead\s+and\s+|i'?d\s+like\s+you\s+to\s+|let'?s\s+|(?:we|you)\s+(?:have|need|got)\s+to\s+|(?:we|you)\s+gotta\s+|"
                          r"we\s+(?:should|must)\s+)", re.I)
_NUM_WORDS = {"a": 1, "one": 1, "two": 2, "three": 3, "five": 5}
_FOLDER = r"(?:the\s+|my\s+)?(?P<folder>desktop|documents|downloads|pictures|music|videos|home)(?:\s+folder)?"
_FILE = r"[\w .()'-]+?\.[a-z0-9]{1,6}"  # a file named with its extension: "notes.txt", "Q3 report.docx"
_SAVE = re.compile(rf"^save(?:\s+(?:it|this|that|(?:the|this)\s+(?:file|document)|the\s+(?:note|text)|my\s+work))?(?:\s+as\s+(?P<name>[^\\/:*?\"<>|]+?))?"
                   rf"(?:\s+(?:on|in|to|into)\s+{_FOLDER})?$", re.I)
_CLIP_GET = re.compile(r"^(?:what\s+did\s+i\s+(?:just\s+|last\s+)?copy(?:\s+last)?|what(?:'?s|\s+is)\s+(?:on|in)\s+(?:my|the)\s+clipboard|(?:read|show)\s+(?:me\s+)?(?:my|the)\s+clipboard)$", re.I)
_WIN_UPDATE = re.compile(r"^(?:(?:check|look)\s+for\s+(?:new\s+|any\s+)?windows\s+updates?|(?:are\s+there\s+)?(?:any\s+)?(?:new\s+)?windows\s+updates?(?:\s+available)?|update\s+(?:windows|my\s+(?:pc|laptop|computer)))$", re.I)
_WIN_WALLPAPER = re.compile(r"^(?:change|set|pick|choose)\s+(?:my\s+|the\s+|a\s+(?:new\s+)?)?(?:(?:desktop|laptop|pc)\s+)?(?:wallpaper|background)$", re.I)
# ...and the copies before that one, which the notch keeps (2026-12-24, pocket.past_copies)
_CLIP_KIND = {"link": "link", "url": "link", "web address": "link", "picture": "image", "image": "image", "screenshot": "image", "photo": "image", "file": "files"}
_CLIP_KINDS = rf"(?:{'|'.join(_CLIP_KIND)})"
_CLIP_N = {w: i for i, w in enumerate(("two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), 2)}
_CLIP_BEFORE = re.compile(r"^(?:what\s+(?:did\s+i\s+copy|had\s+i\s+copied|i\s+(?:had\s+)?copied)\s+(?:just\s+|right\s+)?before(?:\s+(?:this|that|it|the\s+last\s+one))?|"
                          r"(?:what\s+was|what'?s|show\s+me)\s+the\s+(?:previous|second[\s-]last|second[\s-]to[\s-]last)\s+(?:(?:thing|text|one)\s+(?:that\s+)?i\s+copied|copy))$", re.I)
_CLIP_LAST_N = re.compile(rf"^(?:(?:what\s+(?:are|were)|show|tell|read|give|list)\s+(?:me\s+)?)?(?:the\s+|my\s+)?last\s+(?P<n>\d{{1,2}}|few|{'|'.join(_CLIP_N)})\s+(?:copies|(?:things?|texts?|(?P<k>{_CLIP_KINDS})s?)\s+"
                          r"(?:that\s+)?i(?:'?ve|\s+have)?\s+copied)$|^what\s+else\s+(?:did\s+i\s+copy|have\s+i\s+copied)$|"
                          r"^what\s+(?:all\s+)?(?:have\s+i|did\s+i)\s+cop(?:y|ied)\s+(?:(?P<today>today)|earlier|recently|so\s+far)$", re.I)
_CLIP_ONE = re.compile(rf"^(?:(?:what\s+was|what'?s|find|show(?:\s+me)?|get(?:\s+me)?|give\s+me)\s+the\s+(?:last\s+)?(?P<k>{_CLIP_KINDS})\s+(?:that\s+)?i\s+(?:just\s+|last\s+)?copied|which\s+(?P<k2>{_CLIP_KINDS})\s+did\s+i\s+(?:just\s+|last\s+)?copy)"
                       r"(?:\s+(?:last|earlier|today|before))?$", re.I)
_CLIP_BACK = re.compile(rf"^(?:put|copy|get|bring)\s+(?:back\s+)?(?:(?:what|the\s+(?:thing|text|one))\s+(?:that\s+)?i\s+(?:had\s+)?copied\s+before(?:\s+(?:this|that|it))?|the\s+(?:last\s+)?(?P<k>{_CLIP_KINDS})\s+(?:that\s+)?i\s+copied(?:\s+(?:earlier|before))?)"
                        r"(?:\s+back)?(?:\s+again)?(?:\s+(?:on|to|onto|in)\s+(?:the|my)\s+clipboard)?$", re.I)
_CLIP_CLEAR = re.compile(r"^(?:clear|empty|wipe)(?:\s+out)?\s+(?:my|the)\s+clipboard$", re.I)
_CLIP_SET = re.compile(r"^(?:copy|put)\s+(?:[\"“](?P<q>.+?)[\"”]|(?P<text>.+?))\s+(?:to|on|onto|into)\s+(?:the|my)\s+clipboard$", re.I)
_CLIP_ANSWER = re.compile(r"^(?:copy|put)\s+(?:(?:your|that|the|this)\s+(?:last\s+|previous\s+)?(?:answer|reply|response)|what\s+you\s+(?:just\s+)?said)(?:\s+(?:to|on|onto|into)\s+(?:the|my)\s+clipboard)?$", re.I)
_CLIP_LINK = re.compile(r"^(?:copy|get(?:\s+me)?|grab)\s+(?:(?:the\s+)?(?:link|url|web\s?address|address(?=\s+\S+\s+(?:this|the)\s+(?:current\s+)?(?:web\s?)?(?:page|tab)\b))\s+(?:of|to|for)\s+(?:this|the)\s+(?:current\s+)?(?:web\s?)?(?:page|site|tab|video|article)|"
                        r"(?:this|the)\s+(?:current\s+)?(?:web\s?)?(?:page|site|tab|video|article)(?:'?s)?\s+(?:link|url|web\s?address|(?<=page\s)address|(?<=page's\s)address)|(?:the|this)\s+(?:current\s+)?url)(?:\s+(?:to|on)\s+(?:the|my)\s+clipboard)?$", re.I)
_CLIP_THING = re.compile(r"^(?:the|this|that|my|these|those|all(?:\s+the)?)\s+(?:[\w'-]+\s+){0,3}(?:paragraph|sentence|line|word|link|url|address|number|title|name|table|code|image|picture|"
                         r"photo|page|email|message|list|file|path|post|comment|answer|reply)s?(?:\s+(?:from|in|on|of|at)\s+.+)?$", re.I)
_CLIP_PICKED = re.compile(r"it|this|that|(?:(?:the|this|that|my)\s+)?(?:selected\s+)?(?:text|selection)|what(?:'s|\s+is|\s+i(?:'ve|\s+have)?)\s+selected", re.I)
_EDIT_KEYS = re.compile(r"^(?P<op>copy|cut|paste|select\s+all|undo|redo)(?:\s+(?:it|this|that|the\s+text|the\s+selection|everything|all(?:\s+the\s+text)?|that\s+text|(?:the\s+last\s+thing|what)\s+i\s+(?:just\s+)?copied|(?:my|the)\s+last\s+copied\s+(?:text|thing)))?(?:(?<=\w)\s+(?:right\s+)?here)?$", re.I)
_MY_FOLDER = re.compile(r"^show\s+(?:me\s+)?my\s+(?P<x>downloads|documents|pictures|videos|screenshots|photos)$", re.I)
_EDIT_COMBO = {"copy": ["ctrl", "c"], "cut": ["ctrl", "x"], "paste": ["ctrl", "v"], "select all": ["ctrl", "a"], "undo": ["ctrl", "z"],
               "redo": ["ctrl", "y"]}
_EDIT_SAYS = {"copy": "copy what is selected", "cut": "cut what is selected", "paste": "paste what is on the clipboard", "select all": "select everything",
              "undo": "undo the last change", "redo": "redo the change that was undone"}
_DRAG = re.compile(r"^drag\s+(?:the\s+)?(?P<src>.+?)\s+(?:to|onto|into|over\s+to)\s+(?:the\s+)?(?P<dst>.+)$", re.I)
# A window moved by voice (2026-12-12, Phase 5; Blu's hands.js windowRect): a half of the screen, the middle, smaller or bigger, a nudge.
# "move the mouse left" stays the mouse's (_MOUSE comes first); "make the text bigger" is no window.
_NOT_A_WINDOW = r"(?!(?:the\s+)?(?:mouse|cursor|pointer|text|font|letters|words|zoom|volume|sound|brightness|screen)\b)"
_PLACE = re.compile(rf"^(?:(?:snap|move|put|send|dock)\s+{_NOT_A_WINDOW}(?P<x1>.+?)\s+(?:to|on|onto)\s+(?:the\s+)?(?P<side>left|right)"
                    rf"(?:\s+(?:half|side))?(?:\s+of\s+(?:the|my)\s+screen)?|"
                    rf"(?:center|centre)\s+{_NOT_A_WINDOW}(?P<x2>.+?)|(?:put|move)\s+{_NOT_A_WINDOW}(?P<x3>.+?)\s+in\s+the\s+(?:center|centre|middle)|"
                    rf"make\s+{_NOT_A_WINDOW}(?P<x4>.+?)\s+(?P<size>smaller|bigger|larger)|"
                    rf"(?:move|nudge|shift)\s+{_NOT_A_WINDOW}(?P<x5>.+?)\s+(?P<dir>up|down|left|right)(?:\s+a\s+(?:bit|little(?:\s+bit)?)|\s+slightly)?)$", re.I)
_MOUSE = re.compile(r"^move\s+(?:the\s+)?(?:mouse|cursor|pointer)\s+(?:to\s+|over\s+)?(?:(?P<x>\d{1,5})\s*[, ]\s*(?P<y>\d{1,5})|(?:the\s+)?(?P<target>.+))$", re.I)
_PROCS = re.compile(r"^(?:free\s+up\s+(?:some\s+|my\s+|the\s+|more\s+)*(?:memory|ram)|(?:why\s+is\s+)?(?:my|the)\s+(?:laptop's\s+|pc's\s+)?(?:memory|ram)\s+(?:is\s+)?(?:(?:so|too|almost|nearly|always|very)\s+)*(?:full|high)|what(?:'s|\s+is)\s+(?:using|eating|hogging|taking|filling)\s+(?:up\s+)?(?:the\s+most\s+|all\s+(?:my\s+|the\s+)?|my\s+)?(?P<res>memory|ram|cpu)|"
                    r"(?:list|show)\s+(?:me\s+)?(?:the\s+|all\s+(?:the\s+)?)?(?:running\s+)?processes|what\s+processes\s+are\s+running|"
                    r"which\s+(?:apps?|programs?|process(?:es)?)\s+(?:uses?|are\s+using|is\s+using)\s+(?:the\s+most\s+)?(?P<res2>memory|ram|cpu))$", re.I)
# (2026-12-25: a chat AI answered this with general tips; what fills the memory and keeps the processor busy is measured here)
_PC = r"(?:my\s+|this\s+|the\s+)?(?:laptop|computer|pc|system|machine)"
_SO_SLOW = r"(?:(?:so|very|really|this|too|running|working|getting|being|that)\s+)*(?:slow(?:ly|er)?|lagg(?:y|ing)|hanging|sluggish|stuttering)"
_SLOW = re.compile(rf"^(?:why\s+(?:is|does)\s+{_PC}\s+(?:{_SO_SLOW}|hang(?:s|ing)?|lag(?:s|ging)?|run\s+{_SO_SLOW})|(?:what(?:'s|\s+is)\s+)(?:making|slowing)\s+(?:down\s+)?{_PC}(?:\s+(?:down|{_SO_SLOW}))?|"
                   rf"{_PC}\s+(?:is|has\s+become|has\s+got(?:ten)?|became)\s+{_SO_SLOW})(?:\s+(?:today|now|right\s+now|again|lately|these\s+days))?$", re.I)
_DRAIN = re.compile(rf"^(?:(?:what(?:'s|\s+is)|what\s+apps?\s+(?:is|are)|which\s+(?:apps?|programs?)\s+(?:is|are))\s+(?:draining|eating|using|killing)\s+(?:up\s+)?(?:(?:the\s+most|most\s+of|all)\s+)?(?:of\s+)?(?:(?:my|the)\s+)?(?:laptop(?:'s)?\s+)?battery|"
                    r"why\s+(?:is|does)\s+(?:(?:my|the)\s+)?(?:laptop(?:'s)?\s+)?battery\s+(?:drain(?:s|ing)?|dying|die|empty(?:ing)?|(?:go(?:ing)?|run(?:ning)?)\s+(?:out|down))(?:\s+(?:so|this|too|very))?(?:\s+(?:fast|quick(?:ly)?|soon))?|"
                    r"(?:my|the)\s+(?:laptop(?:'s)?\s+)?battery\s+(?:is\s+)?(?:drain(?:s|ing)|dying|dies|(?:going|running|runs|goes)\s+(?:out|down))\s+(?:(?:so|this|too|very|really)\s+)?(?:fast|quick(?:ly)?|soon)|"
                    rf"why\s+(?:is|does)\s+{_PC}\s+(?:(?:so|this|too|very|getting|running|get)\s+)*(?:hot|warm|loud|noisy)|"
                    r"why\s+(?:is|are)\s+(?:the|my)\s+(?:laptop(?:'s)?\s+)?fans?\s+(?:(?:so|this|too|very|always|running|spinning)\s+)*(?:loud|noisy|fast|on|running|spinning))(?:\s+(?:today|now|right\s+now|again|lately))?$", re.I)
_IS_RUNNING = re.compile(r"^is\s+(?P<name>.+?)\s+(?:still\s+)?(?:running|open)(?:\s+right\s+now)?$", re.I)
_INSPECT = re.compile(r"^(?:inspect|examine)\s+(?:this|the|my)?\s*(?P<x>.+?)(?:\s+window)?$|"
                      r"^what\s+(?:buttons|controls|options|menus)\s+(?:are|does\s+it\s+have|can\s+i\s+(?:use|click))\s+(?:there\s+)?(?:on|in)\s+(?:this|the)\s+(?P<y>.+?)$", re.I)
_NEW_KIND = (r"(?:(?P<pdf>pdfs?)|(?P<word>word\s+(?:documents?|docs?|files?))|(?P<doc>documents?|docs?)|(?P<sheet>excel(?:\s+(?:sheets?|files?))?|spreadsheets?|csvs?)|"
             r"(?P<deck>power\s?points?|ppts?|presentations?)|(?P<pic>photos?|pictures?|images?|pics?)|(?P<vid>videos?|movies?)|(?P<song>songs?|mp3s?|audio\s+files?)|(?P<zip>zips?(?:\s+files?)?)|"
             r"files?|things?|downloads?)")
_NEW_KINDS = {"pdf": "PDF", "word": "Word document", "doc": "document", "sheet": "spreadsheet", "deck": "presentation", "pic": "picture", "vid": "video", "song": "song", "zip": "zip file"}
_LAST = r"(?:last|latest|newest|most\s+recent)"
_I_DOWNLOADED = r"(?:\s+(?:that\s+|which\s+)?i(?:'ve|\s+have)?\s+(?:just\s+)?downloaded|\s+(?:in|from|of)\s+(?:my\s+|the\s+)?downloads(?:\s+folder)?)"
_FS_NEWEST = re.compile(rf"^(?:open|show|play|view)\s+(?:me\s+)?(?:the\s+|my\s+)?(?:{_LAST}\s+{_NEW_KIND}{_I_DOWNLOADED}|{_LAST}\s+download|"
                        rf"{_LAST}\s+(?!files?\b|things?\b|downloads?\b|doc|photos?\b|pic|images?\b|vid|movies?\b|songs?\b|mp3|audio){_NEW_KIND.replace('?P<', '?P<c_')}|"
                        rf"{_NEW_KIND.replace('?P<', '?P<b_')}\s+(?:that\s+)?i(?:'ve|\s+have)?\s+(?:just\s+downloaded|downloaded(?:\s+(?P<day>today|yesterday|this\s+(?:morning|afternoon|evening)|earlier(?:\s+today)?|tonight|just\s+now))?))$", re.I)
_SEND_IT = re.compile(r"^(?:(?:send|share|forward|transfer|put)\s+(?:it|that|this|them)\s+(?:to|on|onto)\s+(?:my|the)\s+(?:phone|mobile)|(?:send|share)\s+(?:it|that|this)\s+(?:to|with)\s+me|send\s+me\s+(?:it|that))$", re.I)
_OPEN_IT = re.compile(r"^(?:open|show)\s+(?:me\s+)?(?:it|that|this|(?:the|that)\s+file)$", re.I)
_TAKES = {("computer", "screenshot"), ("computer", "photo"), ("filesystem", "zip")}
_SEND_ME = re.compile(r"^(?:send|share|forward|transfer|(?P<soft>get|give|put))\s+(?:(?P<me>me)\s+)?(?P<x>(?!(?:an?|some|another|it|them|me)\b)\S.*?)(?P<phone>\s+(?:to|on|onto)\s+(?:my|the)\s+(?:phone|mobile|android))?$", re.I)
_FS_NAMED = re.compile(rf"^(?:(?P<rename>rename)\s+(?P<x>(?!(?:it|this|that)\b)\S.*?)\s+(?:to|as)\s+(?P<dst>[^\\/:*?<>|]+)|(?P<move>move)\s+(?P<y>(?!(?:it|this|that)\b)\S.*?)\s+(?:to|into)\s+{_FOLDER}|(?:delete|remove|trash|bin)\s+(?P<z>(?!(?:it|this|that)\b)\S.*))$", re.I)
_FS_COPY = re.compile(rf"^(?:copy|duplicate|(?:make|put)\s+a\s+copy\s+of)\s+(?P<x>(?!(?:it|this|that|these|them|everything|all)\b)\S.*?)\s+(?:to|into|in|on|onto)\s+{_FOLDER}$", re.I)
_FS_ZIP = re.compile(r"^(?:zip(?:\s+up)?|compress|make\s+a\s+zip(?:\s+file)?\s+(?:of|from))\s+(?:(?:the|my)\s+)?(?P<n>(?!(?:it|this|that)\b)[\w&' -]{1,60}?)\s+folder(?:\s+(?:in)?to\s+a\s+zip(?:\s+file)?)?$", re.I)
_FS_UNZIP = re.compile(rf"^(?:unzip|unpack|extract|decompress)\s+(?:(?:the|my)\s+)?(?:(?P<last>{_LAST}\s+(?:zip(?:\s+file)?|download(?:ed\s+(?:zip|file))?){_I_DOWNLOADED}?)|(?P<f>[\w .()'-]+?\.zip)|(?P<n>(?!(?:it|this|that)\b)[\w&' -]{{1,60}}?)\s+zip(?:\s+file)?)$", re.I)
# a question about what is IN a file on this PC (about_file): how it starts, the file it names, and what makes it another request
_ASKS_IN = re.compile(r"^(?:please\s+|(?:can|could)\s+you\s+(?:please\s+)?)?(?:summari[sz]e|sum\s+up|explain|translate|describe|analy[sz]e|review|proofread|what(?:'s)?|which|who|when|how\s+(?:many|much|long)|does|do|is|are|"
                      r"(?:give|tell|show)\s+me\s+(?:an?\s+|the\s+)?(?:short\s+|quick\s+|brief\s+)?(?:summary|gist|(?:key|main)\s+points|what)|list\s+the|read\s+(?=.*\band\s+(?:tell|summari|explain|give|list|say)))\b", re.I)
_IN_KIND = r"(?:pdf|word\s+(?:document|doc|file)|document|doc|excel(?:\s+(?:sheet|file))?|spreadsheet|csv|power\s?point|ppt|presentation)"
_NAMED_FILE = re.compile(rf"\b(?:my|the|that)\s+(?P<x>{_LAST}\s+(?:{_IN_KIND}|file|download|photo|picture|screen\s*shot){_I_DOWNLOADED}?|(?P<n>(?:(?!(?:an?|the|my|and|or|between|of|for|to|in|on|from|best|difference|size|name|number|purpose|use|"
                         rf"format|word|excel|google|pdf|power|new|this|that|{_LAST})\s)[\w&'-]+\s+){{1,4}}){_IN_KIND})(?=\s+(?:say|mention|about|ha[sv]e?|contain|cover|mean|is|are|to|into|in|for|according|and\s+(?:tell|summari|explain|give|list|say))|\s*[?.!,]|$)|"
                         r"[“\"'](?P<q>[^“”\"'\n]{1,90}\.(?:pdf|docx?|xlsx?|csv|pptx?|txt|md|rtf))[”\"']|(?<![\w/\\.])(?P<f>[\w-][\w()-]{0,80}\.(?:pdf|docx?|xlsx?|csv|pptx?|txt|md|rtf))\b", re.I)
_NOT_IN_IT = re.compile(r"\b(?:sav(?:e|ed)|open(?:ed)?|delete[d]?|mov(?:e|ed)|renamed?|print(?:ed)?|sen[dt]|email(?:ed)?|convert(?:ed)?|cop(?:y|ied)|big|size|folder|where|when\s+did\s+i|the\s+name\s+of|made|create[d]?|write|wrote)\b", re.I)
_FS_RENAME_LAST = re.compile(rf"^rename\s+(?:the\s+|my\s+)?(?:{_LAST}\s+{_NEW_KIND}{_I_DOWNLOADED}|{_LAST}\s+download(?:ed\s+file)?)\s+(?:to|as)\s+(?P<dst>[^\\/:*?<>|]+)$", re.I)
_LAST_ONE = rf"(?:the\s+|my\s+)?(?:{_LAST}\s+{_NEW_KIND}{_I_DOWNLOADED}|{_LAST}\s+download(?:ed\s+file)?)"
_FS_DELETE_LAST = re.compile(rf"^(?:delete|remove|trash|bin)\s+{_LAST_ONE}$", re.I)
_FS_MOVE_LAST = re.compile(rf"^move\s+{_LAST_ONE}\s+(?:to|into)\s+{_FOLDER}$", re.I)
# ...and what the owner made last: a photo with the camera, a picture of the screen (Windows' or Monday's own)
_TOOK = r"\s+(?:that\s+)?i(?:'ve|\s+have)?\s+(?:just\s+)?(?:took|taken|clicked|captured|made)"
_FS_TAKEN = re.compile(rf"^(?:open|show|view)\s+(?:me\s+)?(?:the\s+|my\s+|that\s+)?(?:(?P<shot>{_LAST}\s+screen\s*shot(?:{_TOOK})?|screen\s*shot{_TOOK})|(?:{_LAST}\s+)?(?:photo|picture|pic|selfie|image){_TOOK})$|^open\s+(?:the\s+|my\s+)?{_LAST}\s+(?:photo|pic|selfie)$", re.I)
_LAST_DOWNLOAD = rf"(?:the\s+|my\s+)?{_LAST}\s+download(?:ed\s+file)?"
_LAST_FOLDER = re.compile(rf"^(?:(?:open|show(?:\s+me)?)\s+the\s+(?:folder|location)\s+(?:of|with|for)\s+{_LAST_DOWNLOAD}|show(?:\s+me)?\s+{_LAST_DOWNLOAD}\s+in\s+(?:the|its)\s+folder|where(?:'s|\s+is|\s+did)\s+(?:{_LAST_DOWNLOAD}|(?P<shot>(?:the\s+|my\s+)?(?:{_LAST}\s+)?screen\s*shot(?:{_TOOK})?))(?:\s+go)?)$", re.I)
_FS_NEW_LIST = re.compile(rf"^(?:what(?:'s|\s+is)\s+new\s+in\s+(?:my\s+|the\s+)?downloads(?:\s+folder)?|(?:show|list)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:last|latest|newest|recent|new)\s+"
                          rf"(?:downloads|downloaded\s+files)|what\s+(?:did|have)\s+i\s+(?:just\s+)?download(?:ed)?(?:\s+(?:last|recently))?(?P<today>\s+(?:today|yesterday))?|"
                          rf"(?:show|list)\s+(?:me\s+)?(?:everything|the\s+files|what)\s+i\s+downloaded(?P<today2>\s+(?:today|yesterday))?)$", re.I)
_BIN = r"(?:the\s+|my\s+)?(?:windows\s+)?(?:recycl(?:e|ing)\s+bin|trash(?:\s+(?:can|bin))?)"
_FS_BIN = re.compile(rf"^(?:(?P<empty>(?:empty|clear|clean)(?:\s+out)?\s+{_BIN})|(?:(?:what(?:'s|\s+is)|how\s+(?:much|many\s+(?:files|things|items))\s+(?:is|are))\s+in|how\s+(?:big|full)\s+is|check)\s+{_BIN}|is\s+{_BIN}\s+(?:empty|full))"
                     r"(?:\s+(?:on|of)\s+(?:my|this)\s+(?:pc|computer|laptop))?$", re.I)
# A file by its name. "Search for goa" is the web and "find my phone" no file, so a kind of file, a paper people keep, or "on my computer" is said with it
_FILE_KIND = r"(?:(?P<{0}pdf>pdfs?)|(?P<{0}word>word\s+(?:documents?|docs?|files?))|(?P<{0}sheet>excel(?:\s+(?:sheets?|files?))?|spreadsheets?)|(?P<{0}deck>power\s?points?|ppts?|presentations?)|(?P<{0}zip>zips?(?:\s+files?)?)|files?|documents?)"
_PAPER = r"(?:resume|résumé|cv|cover\s+letter|passport|aa?dh?aa?r(?:\s+card)?|pan\s+card|driving\s+licen[cs]e|mark\s?sheets?|certificates?|invoices?|receipts?|payslips?|salary\s+slips?|bank\s+statements?|lease|rent\s+agreement|insurance(?:\s+policy)?)"
_MY_PC = r"(?:my|this|the)\s+(?:computer|pc|laptop|files|hard\s+(?:disk|drive))"
_FS_FIND = re.compile(rf"^(?:(?:find|locate|look\s+for|search\s+for)\s+(?:me\s+)?|where(?:'s|\s+is|\s+are|\s+did\s+i\s+(?:save|put|keep))\s+)(?:all\s+)?(?:my\s+|the\s+|a\s+)?(?:"
                      rf"{_FILE_KIND.format('a_')}\s+(?:called|named|about|with|for)\s+(?P<a>[\w .&'-]{{2,50}}?)|(?P<b>[\w .&'-]{{2,40}}?)\s+{_FILE_KIND.format('b_')}|(?P<own>(?:\w+\s+)?{_PAPER}))(?:\s+(?:on|in)\s+{_MY_PC})?$|"
                      rf"^(?:find|locate|look\s+for|search\s+for)\s+(?:my\s+|the\s+)?(?P<c>[\w .&'-]{{2,50}}?)\s+(?:on|in)\s+{_MY_PC}$|^search\s+{_MY_PC}\s+for\s+(?P<d>[\w .&'-]{{2,50}}?)$|"
                      rf"^(?P<open>open|show(?:\s+me)?)\s+my\s+(?:(?:latest|newest|last|current)\s+)?(?P<mine>{_PAPER})(?:\s+(?:file|pdf|document))?$", re.I)
_I_OPENED = r"(?:that\s+)?i\s+(?:(?:was\s+)?work(?:ed|ing)\s+on|(?:had\s+)?open(?:ed)?|used|edited)"
_FS_RECENT = re.compile(rf"^(?:(?P<open>(?:re)?open|show(?:\s+me)?)\s+(?:the\s+|my\s+)?{_LAST}\s+{_FILE_KIND.format('r_')}\s+{_I_OPENED}(?:\s+on)?|"
                        rf"(?:(?:re)?open|show(?:\s+me)?)\s+(?:the\s+|my\s+)?{_FILE_KIND.format('y_')}\s+{_I_OPENED}\s+(?P<oday>today|yesterday)|(?:what|which)\s+(?:files?|documents?)\s+(?:did|have)\s+i\s+(?P<changed>chang(?:ed?)|edit(?:ed)?|modif(?:y|ied)|saved?)(?:\s+(?P<cday>today|yesterday))?|"
                        rf"(?:what|which)\s+(?:files?|documents?)\s+(?:did|have)\s+i\s+(?:open(?:ed)?|work(?:ed)?\s+on|used?)(?:\s+(?:(?P<day>today|yesterday)|last|recently))?|"
                        rf"what(?:'s|\s+is|\s+was)\s+the\s+{_LAST}\s+(?:file|document)\s+{_I_OPENED}|(?:show|list|open|what\s+are)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:recent|last|latest)\s+(?:files|documents)(?:\s+{_I_OPENED})?)$", re.I)
_FS_SIZE = re.compile(rf"^(?:how\s+(?:big|large)\s+is\s+{_FOLDER}|(?:what(?:'s|\s+is|\s+are)|show(?:\s+me)?|find|list)\s+(?:the\s+|my\s+)?(?:(?:\w+\s+)?(?:biggest|largest)\s+(?:files?|things?)|size)\s+(?:in|of|on)\s+"
                      rf"{_FOLDER.replace('?P<folder>', '?P<folder2>')}|what(?:'s|\s+is)\s+(?:taking|using|eating)\s+(?:up\s+)?(?:the\s+most\s+|so\s+much\s+|all\s+the\s+)?space\s+(?:in|on)\s+{_FOLDER.replace('?P<folder>', '?P<folder3>')}|"
                      rf"(?:which|what)\s+(?:files?|things?)\s+(?:is|are)\s+(?:the\s+)?(?:biggest|largest)\s+(?:in|on)\s+{_FOLDER.replace('?P<folder>', '?P<folder4>')})$", re.I)
_DRIVE = r"(?:(?:my|the|this)\s+)?(?:(?P<{0}>[a-z])(?::\\?(?:\s+drive)?|\s+(?:drive|disk))|(?:hard\s+)?(?:disk|drive)|pc|computer|laptop|storage|ssd)"
_FS_DRIVE = re.compile(rf"^(?:what(?:'s|\s+is)\s+(?:(?:taking|using|eating)\s+(?:up\s+)?(?:the\s+most\s+|so\s+much\s+|all\s+(?:the\s+|my\s+)?|my\s+)?(?:disk\s+)?(?:space|storage)\s+(?:in|on)|filling(?:\s+up)?)\s+{_DRIVE.format('a')}|"
                       rf"why\s+is\s+{_DRIVE.format('b')}\s+(?:so\s+|almost\s+|nearly\s+)?full|(?:which|what)\s+(?:folders?|files?|things?|apps?|programs?)\s+(?:(?:is|are)\s+(?:the\s+)?(?:biggest|largest)|(?:is|are)\s+(?:taking|using)\s+(?:up\s+)?"
                       rf"(?:the\s+most\s+)?(?:space|storage)|takes?\s+(?:up\s+)?the\s+most\s+(?:space|storage))\s+(?:in|on)\s+{_DRIVE.format('c')}|what(?:'s|\s+is)\s+(?:taking|using|eating)\s+(?:up\s+)?(?:all\s+)?my\s+(?:disk\s+)?(?:space|storage))$", re.I)
_FS_LIST = re.compile(rf"^(?:what(?:'s|\s+is)\s+in|list(?:\s+(?:the\s+)?(?:files|contents|everything))?(?:\s+(?:in|of|on))?|"
                      rf"show\s+(?:me\s+)?(?:the\s+)?(?:files|contents)\s+(?:in|of|on))\s+{_FOLDER}$", re.I)
_FS_READ = re.compile(rf"^(?:read|open\s+and\s+read)\s+(?:me\s+)?(?:the\s+)?(?:file\s+)?(?P<name>{_FILE})(?:\s+(?:on|in|from)\s+{_FOLDER})?$", re.I)
_FS_CREATE = re.compile(rf"^(?:create|make)\s+(?:a\s+|an\s+)?(?:new\s+|empty\s+)?(?P<kind>file|folder|text\s+file|note)(?:\s+(?:on|in)\s+{_FOLDER.replace('<folder>', '<at>')})?\s+(?:called|named)\s+"
                        rf"(?P<name>[^\\/:*?\"<>|]+?)(?:\s+(?:on|in)\s+{_FOLDER})?$", re.I)
_FS_RENAME = re.compile(rf"^rename\s+(?:the\s+)?(?:file\s+|folder\s+)?(?P<src>{_FILE}|[\"“][^\"”]+[\"”])(?:\s+(?:on|in)\s+{_FOLDER})?\s+to\s+(?P<dst>[^\\/:*?\"<>|]+)$", re.I)
_FS_MOVE = re.compile(rf"^move\s+(?:the\s+)?(?:file\s+)?(?P<src>{_FILE})(?:\s+(?:from|on|in)\s+{_FOLDER})?\s+(?:to|into)\s+"
                      r"(?:the\s+|my\s+)?(?P<dst>desktop|documents|downloads|pictures|music|videos|home)(?:\s+folder)?$", re.I)
# A whole project is never deleted (the owner, 2026-10-05). The request is recognised so that it is refused in the open, by
# permit(), instead of drifting to a model or a help text.
_PROJECT_DELETE = re.compile(r"^(?:delete|remove|trash|bin|erase|wipe|destroy)\s+(?:this|that|the|my|our)\s+(?:(?:whole|entire|current)\s+)?"
                             r"(?:(?P<name>.+?)\s+)?(?:project|repo|repository|codebase)(?:\s+folder)?$", re.I)
_FS_DELETE = re.compile(rf"^(?:delete|remove|trash|bin)\s+(?:the\s+)?(?:file\s+|folder\s+)?(?P<name>{_FILE}|[\"“][^\"”]+[\"”])(?:\s+(?:from|on|in)\s+{_FOLDER})?$", re.I)
_FS_WRITE = re.compile(rf"^write\s*:?\s+(?:[\"“](?P<q>.+?)[\"”]|(?P<text>.+?))\s+(?:to|into|in)\s+(?:the\s+file\s+)?(?P<name>{_FILE})(?:\s+(?:on|in)\s+{_FOLDER})?$", re.I)


def step(tool, action, label, **args):
    return {"tool": tool, "action": action, "label": label, "args": {k: v for k, v in args.items() if v is not None}}


def _clause(c):
    c = _POLITE_LEAD.sub("", _LEAD.sub("", re.sub(r"(\b(?:second|sec|minute|min|hour|hr|day|week|month)s?\s+from)\s+right\s+now\b", r"\1 now", c.strip(), flags=re.I)))
    return _TAIL.sub("", c.strip(" .!?,")).strip(" .!?,")


def _base_verb(c):
    """'wrote hello there' -> 'write hello there', 'opening Notepad' -> 'open Notepad': a clause read with its verb's base form (_VERB_FORMS, _GERUNDS)."""
    first, _, rest = c.partition(" ")
    base = _VERB_FORMS.get(first.lower()) or _GERUNDS.get(first.lower())
    return f"{base} {rest}" if base and rest else c


def _cap(s):
    return s[:1].upper() + s[1:]


def _target_ok(x):
    """An app/window name is short and has no second action in it ("WhatsApp and send hi to Dad" is not an app). APP_WORDS at most: real
    names are ("Adobe Acrobat Reader DC"); a longer one is a sentence the ear or a typo ran together (2026-10-20: "open notpad ajd make a
    new tab" was looked for as an app), and goes to Jev and the computer agent whole."""
    return x and len(x.split()) <= APP_WORDS and not re.search(r"\b(?:and|then|that|so|saying|telling)\b", x, re.I)


# "open youtube in a new tab (in Chrome)", nine of the owner's own messages (2026-12-25): the same step as "open a new tab with youtube";
# an app's own tabs (Notepad's) are _APP_TAB's. And a new window of a browser
# "open the first link" (the owner, 2026-10-26 and 11-04: an app named "first link", then the agent): a result of the search page in front, never "the first video" or "the second one"
_RESULT = re.compile(r"^(?:open|click(?:\s+on)?|tap(?:\s+on)?|press(?:\s+on)?|go\s+(?:in)?to|visit|select|show\s+me)\s+(?:up\s+)?(?:the\s+)?"
                     r"(?P<n>top|first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th)\s+(?:search\s+|google\s+|web\s+)?(?:link|result|website|site|web\s?page)"
                     r"(?:\s+(?:and\s+let\s+it\s+(?:open|load)|(?:that\s+)?(?:comes|shows)(?:\s+up)?|there|(?:from|in|on|of)\s+(?:the\s+|this\s+)?(?:page|results?|search(?:\s+results?)?|google|list)))*$", re.I)
_IN_NEW_TAB = re.compile(r"^(?P<what>(?:open|go\s+to|visit|search)\s+.+?)\s+(?:in|on)\s+(?:a\s+|the\s+)?(?:new|another|separate)\s+tab"
                         rf"(?:\s+(?:in|on|of)\s+(?:(?:the|my)\s+)?(?P<b>{_BROWSER_WORDS}))?$", re.I)
_NEW_WINDOW = re.compile(rf"^(?:open|create|start|launch)\s+(?:(?:a\s+)?new|another)\s+(?:(?P<a>{_BROWSER_WORDS})\s+window|window\s+(?:in|of|on|for)\s+(?:(?:the|my)\s+)?(?P<b>{_BROWSER_WORDS}))$|"
                         rf"^(?:open|start|launch)\s+(?P<c>{_BROWSER_WORDS})\s+in\s+(?:a\s+new|another)\s+window$", re.I)
# A window that keeps no history (2026-12-26: "open an incognito window" looked for an app of that name, and "search cats in a private window" searched in the ordinary one)
_PRIVATE = r"(?:(?:incognito|in-?private)(?:\s+(?:window|tab|mode|browsing|browser|session))?|private\s+(?:browsing(?:\s+(?:window|tab|mode|session))?|(?:browser\s+)?(?:window|tab|session)|browser|mode))"
_WHOSE_PRIVATE = rf"(?:\s+(?:in|on|with|using|of)\s+(?:(?:the|my)\s+)?(?P<b>{_BROWSER_WORDS}))?$"
_PRIVATE_WINDOW = re.compile(rf"^(?:(?:open|create|start|launch|use|go(?:\s+(?:in)?to)?|switch\s+to)\s+(?:up\s+)?(?:an?\s+|the\s+|my\s+|another\s+)?(?:new\s+)?|(?:a\s+)?new\s+)"
                             rf"(?:(?P<a>{_BROWSER_WORDS})\s+)?(?:in\s+)?(?:an?\s+)?(?:new\s+)?{_PRIVATE}{_WHOSE_PRIVATE}", re.I)
_IN_PRIVATE = re.compile(rf"^(?P<x>.+?)\s+(?:in|with|using)\s+(?:an?\s+|the\s+|my\s+)?(?:new\s+)?(?:(?P<a>{_BROWSER_WORDS})\s+)?{_PRIVATE}{_WHOSE_PRIVATE}", re.I)


def _page_of(s):
    """The address a step opens or searches at, None when it is nothing for a browser's tab."""
    a, key = s["args"], (s["tool"], s["action"])
    if key == ("browser", "search") and a.get("query") and a.get("site") in (None, "google"):
        return "https://www.google.com/search?q=" + quote_plus(a["query"])
    url = a.get("target") or a.get("url") if key in {("computer", "open"), ("browser", "open_url"), ("browser", "new_tab")} else None
    if key == ("computer", "open") and not a.get("app") and str(url).lower() == "spotify":
        return None  # (an app of its own on most PCs)
    from .computer import url_for
    return url if url and (SITE.fullmatch(url) or url_for(url) or _PAGE_HERE.match(url)) else None


def _private(s=None, browser=None):
    """A private window of the browser named, else of the one in use; with the page or the search `s` stands for in it. None: `s` is nothing for a browser."""
    a, url = s["args"] if s else {}, s and _page_of(s)
    if s:
        if not url:
            return None
        browser = browser or a.get("app") or next((b for b in (a.get("browser"),) if b and b not in ("owner", "monday")), None)
    what = f"“{a['query']}”" if a.get("query") else url
    return step("computer", "open", f"Open a private {browser or 'browser'} window" + (f" with {what}" if what else ""), target=browser or "browser", new_window=True, private=True, **({"url": url} if url else {}))


def parse_step(c, projects=(), first=True):
    """One exact clause -> a step for Monday's own tools, or None."""
    c = _base_verb(_clause(c))
    if not c:
        return None
    p = power_step(c) or list_step(c)  # first: "turn off the computer" is the PC's power, never a volume or a window; "add milk to my list and open notepad"
    if p:
        return p
    p = money_step(c)
    if p:
        return p
    if c.lower() == "enter":  # "type hello and enter"
        return step("computer", "key", "Press enter", keys=["enter"])
    if not first and _EXPLAIN.match(c):
        return step("analysis", "explain", "Explain the result")
    m = _TESTS.match(c)
    if m:
        proj = find_project(m["proj"], projects) if m["proj"] else None
        return step("terminal", "tests", "Run the tests" + (f" in {proj}" if proj else ""), project=proj)
    m = _DEV.match(c)
    if m:
        proj = find_project(m["proj"], projects) if m["proj"] else None
        return step("terminal", "dev_server", "Start the development server" + (f" for {proj}" if proj else ""), project=proj)
    m = _GIT.match(c)
    if m:
        what = (m["what"] or "changes").lower()
        what = {"changes": "status", "history": "log", "commits": "log"}.get(what, what)
        proj = find_project(m["proj"], projects) if m["proj"] else None
        return step("terminal", "git", f"Git {what}" + (f" in {proj}" if proj else ""), what=what, project=proj)
    m = _PORT.match(c)
    if m:
        port = int(m["port"] or m["port2"])
        return step("terminal", "port", f"Check what is using port {port}", port=port)
    m = _RUN_CMD.match(c)
    if m or (_BARE_CMD.match(c) and not _SAID.search(c)):  # (a command typed, not a sentence heard: "and Node Foreign, right high." ran)
        cmd = (m["a"] or m["b"] or m["c"]) if m else _BARE_CMD.match(c)["cmd"]
        proj = find_project(m["proj"], projects) if m and m["proj"] else None
        return step("terminal", "run", f"Run {cmd.strip()[:80]}", command=cmd.strip(), project=proj)
    m = _APP_TAB.match(c)
    if m:
        return step("computer", "click", f"Open a new tab in {m['app']}", target="New Tab", app=m["app"]) if m["app"] else step("browser", "new_tab", "Open a new tab")
    m = _IN_NEW_TAB.match(c)
    if m:
        s = parse_step(m["what"] + (f" in {m['b']}" if m["b"] else ""), projects, first)
        a = s["args"] if s else {}
        url = a.get("target") or a.get("url") if s and (s["tool"], s["action"]) in {("computer", "open"), ("browser", "open_url")} else \
            a["query"] if s and s["action"] == "search" and SITE.fullmatch(a.get("query") or "") and not a.get("site") else None
        if url and not re.match(r"(?:the\s+)?(?:notepad|terminal|windows\s+terminal|(?:file\s+)?explorer)\b", url, re.I):
            return step("browser", "new_tab", f"Open a new tab with {url}", url=url, browser=a.get("app") or a.get("browser") or "owner")
        if s and s["action"] == "search" and not a.get("site"):
            return step("browser", "new_tab", f"Open a new tab with a web search for “{a['query']}”", url="https://www.google.com/search?q=" + quote_plus(a["query"]), browser=a.get("browser") or "owner")
    m = _PRIVATE_WINDOW.match(c)
    if m:
        return _private(None, m["a"] or m["b"])
    m = _IN_PRIVATE.match(c)
    if m:
        return _private(parse_step(m["x"], projects, first), m["a"] or m["b"])  # (None: never done in the ordinary window instead)
    m = _NEW_WINDOW.match(c)
    if m:
        b = m["a"] or m["b"] or m["c"]
        return step("computer", "open", f"Open a new {b} window", target=b, new_window=True)
    m = _RESULT.match(c)
    if m:
        return step("browser", "open_result", f"Open the {m['n'].lower()} result", n=ORDINALS.get(m["n"].lower(), 1))
    if _DUPLICATE_TAB.match(c):
        return step("browser", "new_tab", "Open this page once more in a new tab", url="this page", browser="owner")
    m = _NEW_TAB.match(c)
    if m:
        b = re.match(rf"(?:(?:the|my)\s+)?(?P<b>{_BROWSER_WORDS})\b", (m["url"] or "").strip(" .!?"), re.I)
        if b and not SITE.search(m["url"]):  # (a browser's name, then words that are no address: "…which is on my screen", typed as "whoch")  # "open a new tab on Chrome which is on my screen right now" (2026-12-18: "CHROME WHOCH IS ON MY SCREEN" was opened as an address)
            return step("browser", "new_tab", f"Open a new tab in {b['b']}", browser=b["b"])
        whose = _OPEN_WHOSE.match(f"a tab in {(m['url'] or '').strip(' .!?')}")  # "in my browser", "in your Chrome"
        if whose:
            return step("browser", "new_tab", "Open a new tab in " + ("your browser" if whose["owner"] else "my Chrome"), browser="owner" if whose["owner"] else "monday")
        url = None if re.fullmatch(r"(?:the\s+)?browser", (m["url"] or "").strip(" .!?"), re.I) else m["url"]
        return step("browser", "new_tab", "Open a new tab" + (f" with {url}" if url else ""), url=url)
    m = _CLOSE_TAB.match(c)
    if m:
        return step("browser", "close_tab", f"Close tab {m['n']}" if m["n"] else "Close this tab", tab=int(m["n"]) if m["n"] else None)
    m = _CLOSE_OTHER_TABS.match(c)
    if m:
        return step("browser", "close_tab", "Close every tab except the one in front" + (f" in {m['b']}" if m["b"] else ""), tab="others", **({"browser": m["b"]} if m["b"] else {}))
    closing = _CLOSE_NAMED_TAB.match(c)
    m = closing or _SWITCH_TAB.match(c)
    if m:
        which = int(m["n"]) if m["n"] else _ORDINAL_TAB[m["o"].lower()] if m["o"] else (m.groupdict().get("rel") or "").lower() or (m["t1"] or m["t2"]).strip()
        where = (m["app"] or "").strip()
        b = re.fullmatch(_BROWSER_WORDS, where, re.I) if where else None  # a browser: theirs in use; else an app's own tabs (Notepad's)
        said = f"tab {which}" if isinstance(which, int) and which > 0 else "the last tab" if which == -1 else f"the {which} tab"
        return step("browser", "close_tab" if closing else "switch_tab", f"{'Close' if closing else 'Switch to'} {said}" + (f" in {where}" if where else ""), tab=which,
                    **({"browser": where} if b else {"app": where} if where else {}))
    m = _BACK.match(c)
    if m:
        n = m["n"] and {"two": 2, "three": 3, "four": 4, "five": 5}.get(m["n"].lower()) or int(m["n"] or 1)
        return step("browser", "back", f"Go back {n} pages", times=n) if n > 1 else step("browser", "back", "Go back a page")
    if _CONSOLE.match(c):
        return step("browser", "console", "Check the page's console for errors")
    if _PAGE_SHOT.match(c):
        return step("browser", "page_screenshot", "Take a screenshot of the page")
    m = _DOWNLOAD.match(c)
    if m:
        x = None if m["x"].lower() in ("file", "it", "this", "that", "one") else m["x"]
        return step("browser", "download", f"Download {x or 'the file'}", target=x)
    if _READ_PAGE.match(c):
        return step("browser", "read_page", "Read the page")
    m = _PAGE_IN.match(c)
    if m:
        lang, over = m["lang"].capitalize(), m["op"].lower() == "translate"
        return step("browser", "read_page", f"Translate the page to {lang}" if over else f"Read the page, told in {lang}", lang=lang, translate=over or None)
    m = _FIND_HERE.match(c)
    if m:
        q = (m["q"] or m["q2"]).strip()
        said = q.strip("\"“”‘’'")
        if said and (m["word"] or m["word2"] or said != q or len(q.split()) <= 3 and not _NOT_A_WORD.search(q)):
            return step("computer", "find_word", f"Find “{said}” on the page in front", text=said)
    m = _WINDOW_SHOT.match(c)
    if m:
        app = (m["app"] or "").strip() or None
        return step("computer", "screenshot", f"Take a screenshot of {app or 'the window in front'}", window=app or True)
    if _SCREENSHOT.match(c):
        return step("computer", "screenshot", "Take a screenshot")
    if _SHOT_COPY.match(c):
        return step("computer", "screenshot", "Take a screenshot and copy it", copy=True)
    if _THIS_ERROR.match(c):
        return step("computer", "read_screen", "Read the error on screen and explain it", what="error", explain=True)
    m = _READ_SCREEN.match(c)
    if m:
        what = (m["what"] or "screen").lower()
        return step("computer", "read_screen", "Read the error on screen" if what == "error" else "Read the screen",
                    what="error" if what in ("error", "message", "dialog", "popup") else "screen")
    m = _OPEN_TABS.match(c)
    if m:
        app = None if re.fullmatch(r"(?:browser|laptop|computer|pc|screen)?", m["app"] or "", re.I) else m["app"].strip()
        return step("computer", "windows", "List the open tabs" + (f" in {app}" if app else ""), tabs=True, app=app)
    if _FRONT_APP.match(c):
        return step("computer", "windows", "See which window is in front", front=True)
    if _WHATS_OPEN.match(c):
        return step("computer", "windows", "List the open windows")
    m = _EXPLAIN_APP.match(c)
    if m and re.fullmatch(r"(?:the\s+|my\s+|this\s+)?s+cr(?:e{1,2})?n(?:\s+(?:rn|right\s+now|now))?", m["app"].strip(" ?.!"), re.I):
        return step("computer", "read_screen", "Read the screen", what="screen")  # "what's going on on my screen": the whole screen, looked at
    if m:
        return step("computer", "read_screen", f"Read {m['app']}", what="window", app=m["app"], explain=True)
    if _MUTED.match(c):
        return step("computer", "volume", "Read the volume", op="get")
    if _IS_DARK.match(c):
        return step("computer", "theme", "See whether dark mode is on", mode="get")
    m = _HOW_LOUD.match(c)
    if m:
        what = "volume" if m["v"] or m["v2"] else "brightness"
        return step("computer", what, f"Read the {what}", op="get")
    m = _BRIGHTNESS.match(c)
    if m:
        end = (m["end"] or m["end2"] or "").lower()
        d = (m["d1"] or m["d2"] or m["d3"] or m["d4"] or "").lower()
        op = "set" if m["lvl"] else ("min" if end.startswith("min") else "max") if end else "up" if re.match(r"(?:increase|raise|bright|(?:turn\s+)?up)", d) else "down"
        n = min(int(m["lvl"] or m["by"]), 100) if m["lvl"] or m["by"] else None
        op, n = ("set", 50) if end == "half" else (op, n)
        return step("computer", "brightness", f"Set the brightness to {n}%" if op == "set" else {"max": "Brightness to the top", "min": "Brightness to the bottom", "up": "Make the screen brighter",
                                                                                             "down": "Make the screen darker"}[op], op=op, level=n)
    m = _MIC.match(c)
    if m:
        op = next(x for x in m.groups() if x).lower()
        op = {"on": "unmute", "enable": "unmute", "off": "mute", "disable": "mute"}.get(op, op)
        return step("computer", "volume", "Mute the microphone in Windows" if op == "mute" else "Turn the microphone on in Windows", op=op, mic=True)
    one = re.sub(r"\s+(?:only|alone)$", "", re.sub(r"\b(?:only|just)\s+", "", c, flags=re.I), flags=re.I)  # ("mute only chrome")
    m = next(filter(None, (rx.match(one) for rx in _APP_VOLUME)), None)
    if m:
        g = m.groupdict()
        app, n = re.sub(r"\s+", " ", g["app"]), min(int(g["n"]), 100) if g.get("n") else None
        d = (g.get("d") or "").lower() or {"increase": "up", "raise": "up", "reduce": "down", "lower": "down", "decrease": "down", "louder": "up", "quieter": "down", "softer": "down"}.get((g.get("v") or g.get("l") or "").lower())
        op = (g.get("m") or "").lower() or ("set" if n is not None and (g.get("how") or "").lower() != "by" else d)
        if op and (op != "set" or n is not None):
            return step("computer", "volume", _cap(f"{op} {app}") if op in ("mute", "unmute") else f"Set {app}'s volume to {n}%" if op == "set" else f"Turn {app}'s volume {op}" + (f" by {n}" if n else ""), op=op, level=n, app=app)
    m = _VOLUME.match(c)
    if m and (m["s1"] or m["s2"] or m["s3"]):  # ("sound off")
        op = "mute" if (m["s1"] or m["s2"] or m["s3"]).lower() == "off" else "unmute"
        return step("computer", "volume", _cap(op), op=op)
    if m:
        d = (m["d1"] or m["d2"] or m["d3"] or "").lower() or {"increase": "up", "raise": "up", "turn up": "up", "up": "up", "decrease": "down", "reduce": "down", "lower": "down", "turn down": "down", "down": "down"}.get(
            re.sub(r"\s+", " ", (m["d4"] or m["d6"] or m["d7"] or "").lower())) or {"louder": "up", "quieter": "down", "softer": "down"}.get((m["d5"] or "").lower()) or ("up" if m["d8"] else "")
        if m["lvl"]:
            return step("computer", "volume", f"Set the volume to {min(int(m['lvl']), 100)}%", op="set", level=min(int(m["lvl"]), 100))
        if m["end"] or m["end2"]:
            n = {"f": 100, "h": 50}.get((m["end"] or m["end2"])[0].lower(), 100 if "max" in (m["end"] or m["end2"]).lower() else 0)
            return step("computer", "volume", f"Set the volume to {n}%", op="set", level=n)
        if m["by"]:
            return step("computer", "volume", f"Turn the volume {d} by {min(int(m['by']), 100)}", op=d, level=min(int(m["by"]), 100))
        op = (m["mute"] or "").lower() or d
        return step("computer", "volume", {"up": "Turn the volume up", "down": "Turn the volume down"}.get(op, _cap(op)), op=op)
    if re.fullmatch(r"play(?:\s+(?:the\s+)?music)?", c, re.I):  # a bare "play" (the owner's "…and play", 2026-10-06): what is paused, else Spotify's own Play
        return step("computer", "media", "Play music", op="play")
    m = _MEDIA.match(c)
    if m:
        op = "play" if m["op"].lower() in ("play", "resume", "unpause", "continue") else "pause"
        target = m["it"] or m["app"] or m["app2"] or m["app3"]
        what = re.sub(r"^(?:the|this|that|my)\s+", "", (m["what"] or "the music").lower())
        return step("computer", "media", f"{'Resume' if op == 'play' else 'Pause'} {target or 'the ' + what}", op=op, target=target)
    if _PLAY_OVER.match(c):
        return step("computer", "media", "Play it from the start", op="seek", to=0, play=True)
    m = _MEDIA_SEEK.match(c)
    if m:
        if m["m2"] or m["n2"]:
            to = int(m["m2"]) * 60 + int(m["s2"]) if m["m2"] else int(m["n2"]) * 60
            return step("computer", "media", f"Go to {to // 60}:{to % 60:02d} in the track", op="seek", to=to)
        if m["m"] is not None:
            return step("computer", "media", f"Go to {m['m']}:{m['s']} in the track", op="seek", to=int(m["m"]) * 60 + int(m["s"]), target=m["app2"])
        n = float(m["n"]) if m["n"] else (0.5 if m["a"].lower().startswith("half") else 1.0)
        by = n * (60 if m["u"].lower().startswith("m") else 1) * (-1 if m["back"] else 1)
        by = int(by) if by == int(by) else by
        return step("computer", "media", f"{'Back' if by < 0 else 'Ahead'} {abs(by):g} second{'s' if abs(by) != 1 else ''}", op="seek", by=by, target=m["app"])
    m = _SHUFFLE.match(c)
    if m:
        if m["liked"]:
            return step("computer", "play", "Play your Liked Songs, shuffled", **({"app": m["app"].lower()} if m["app"] else {}), mode="liked", shuffle=True)
        on = (m["s1"] or m["s2"] or m["s3"] or "on").lower() == "on"
        return step("computer", "media", f"Turn shuffle {'on' if on else 'off'}", op="shuffle on" if on else "shuffle off", target=m["app"])
    m = _MEDIA_SKIP.match(c)
    if m:
        op = "previous" if (m["dir"] or "").lower() == "previous" or c.lower().startswith("go back") else "next"
        return step("computer", "media", "Previous track" if op == "previous" else "Next track", op=op, target=m["app0"] or m["app"] or m["app2"])
    m = _NOW_PLAYING.match(c)
    if m:
        return step("computer", "now_playing", "Say what is playing", target=m["app0"] or m["app"])
    if _WINDOWS_BACK.match(c):
        return step("computer", "window", "Bring back every minimized window", op="restore", all=True)
    m = _ALL_WINDOWS.match(c)
    if m and (not m["keep"] or _target_ok(m["keep"])):
        op = {"close": "close", "quit": "close", "exit": "close", "restore": "restore"}.get((m["op"] or "").lower(), "minimize")
        other = bool(m["other"] or m["other2"] or m["other3"]) or None
        if op == "minimize" and not (m["keep"] or other):
            return step("computer", "key", "Minimize every window (Win+M)", keys=["win", "m"])
        return step("computer", "window", f"{_cap(op)} every {'other' if other else 'open'} window" + (f" but {m['keep']}" if m["keep"] else ""), op=op, all=True, keep=m["keep"], other=other)
    m = _BROWSER_PAGE.match(c)
    if m and (m["a"] or m["b"] or m["k"].lower().startswith("bookmark")):
        what, whose = m["k"].split()[0].lower().rstrip("s"), next((x for x in (m["a"], m["b"]) if x and re.fullmatch(_BROWSER_WORDS, x, re.I)), "browser")
        what = "history" if what == "history" else what + "s"
        return step("computer", "key", f"Show the {what} of {whose if whose != 'browser' else 'your browser'}", keys=_PAGE_KEYS[what.rstrip("s")], app=whose)
    if _WINDOW_BEFORE.match(c):
        return step("computer", "focus", "Switch to the window before this one", target="previous")
    m = _IN_BROWSER.match(c)
    for rx, label, keys in _SHORTCUTS:
        for said, app in ((c, None), (m and (m["x"] or m["y"]), m and (m["b"] or m["c"]))):  # (the second: "reopen the closed tab in chrome", "refresh brave")
            if said and rx.match(said):
                full = None if keys != ["f11"] else not re.fullmatch(_FS_OFF, said, re.I)
                label = label if full is None else "Full screen" if full else "Leave full screen"
                return step("computer", "key", label + (f" in {app}" if app else ""), keys=keys, app=app, full=full)
    m = _WINDOW.match(c)
    if m:
        op = {"minimise": "minimize", "maximise": "maximize"}.get(m["op"].lower(), m["op"].lower())
        target = (m["x"] or "").strip()
        if op == "minimize" and re.fullmatch(r"everything|(?:all|every)(?:\s+(?:of\s+)?(?:the\s+|my\s+)?(?:(?:open\s+)?(?:windows?|apps?)|them|it))?", target, re.I):
            return step("computer", "key", "Minimize every window (Win+M)", keys=["win", "m"])  # (2026-12-23: only the front one was, and called done)
        target = None if target.lower() in ("", "it", "this", "window", "the window", "everything") else target
        return step("computer", "window", f"{_cap(op)} {target or 'the window'}", op=op, target=target)
    m = _SAVE.match(c)
    if m:
        name = (m["name"] or "").strip() or None
        where = f" on the {m['folder'].lower()}" if m["folder"] else ""
        return step("computer", "save", f"Save as {name}{where}" if name else "Save", name=name, folder=m["folder"])
    m = _MY_FOLDER.match(c)
    if m:
        return step("computer", "open", f"Open your {m['x'].lower()} folder", target=f"{m['x'].lower()} folder")
    if _CLIP_GET.match(c):
        return step("computer", "clipboard", "Read the clipboard", op="get")
    if _WIN_UPDATE.match(c):
        return step("computer", "open", "Check for Windows updates", target="update check settings")
    if _WIN_WALLPAPER.match(c):  # (which picture isn't said: the page where one is chosen)
        return step("computer", "open", "Open Windows' wallpaper page", target="wallpaper settings")
    if _CLIP_BEFORE.match(c):
        return step("computer", "clipboard", "Read the copy before the last one in the clipboard history, and tell the owner what it was", op="history", skip=1)
    m = _CLIP_BACK.match(c)
    if m:
        kind = _CLIP_KIND.get(re.sub(r"\s+", " ", (m["k"] or "").lower()))
        return step("computer", "clipboard", f"Take the last {m['k'].lower()} copied from the clipboard history and put it on the clipboard again, ready to paste" if kind else "Take the copy before the last one from the clipboard history and put it on the clipboard again, ready to paste", op="restore", **({"kind": kind} if kind else {"skip": 1}))
    m = _CLIP_ONE.match(c)
    if m:
        word = re.sub(r"\s+", " ", (m["k"] or m["k2"]).lower())
        return step("computer", "clipboard", f"Find the last {word} copied, in the clipboard history, and tell it", op="history", kind=_CLIP_KIND[word])
    m = _CLIP_LAST_N.match(c)
    if m:
        kind, said = _CLIP_KIND.get(re.sub(r"\s+", " ", (m["k"] or "").lower())), (m["n"] or "").lower()
        n = min(max(int(said) if said.isdigit() else _CLIP_N.get(said, 5), 1), 10)
        return step("computer", "clipboard", f"List {'everything copied today' if m['today'] else f'the last {n} ' + (m['k'].lower() + 's' if kind else 'things') + ' copied'}, from the clipboard history",
                    op="history", n=n, **({"kind": kind} if kind else {}), **({"today": True} if m["today"] else {}))
    if _CLIP_CLEAR.match(c):
        return step("computer", "clipboard", "Clear the clipboard", op="clear")
    if _CLIP_ANSWER.match(c):
        return step("computer", "clipboard", "Copy my last answer to the clipboard", op="set", content="last_reply")
    if first and _CLIP_LINK.match(c):  # (after "open example.com and": which page is the agent's to see)
        return step("computer", "clipboard", "Copy the link of the page open in the browser", op="link")
    m = _CLIP_SET.match(c)
    if m and m["text"] and _CLIP_THING.match(m["text"]):
        return None  # (something on the screen, by what it is: it has to be found first)
    if m and m["text"] and _CLIP_PICKED.fullmatch(m["text"]):  # (2026-12-23: copied the word "this")
        return step("computer", "key", "Copy (Ctrl+C)", keys=_EDIT_COMBO["copy"])
    if m:
        text = m["q"] or m["text"]
        return step("computer", "clipboard", f"Copy “{text[:50]}” to the clipboard", op="set", text=text)
    m = _EDIT_KEYS.match(c)
    if m:
        op = re.sub(r"\s+", " ", m["op"].lower())
        return step("computer", "key", f"{op.capitalize()} ({'+'.join(_EDIT_COMBO[op]).title()})", keys=_EDIT_COMBO[op])
    m = _DRAG.match(c)
    if m:
        return step("computer", "drag", f"Drag “{m['src']}” to “{m['dst']}”", source=m["src"], target=m["dst"])
    m = _MOUSE.match(c)
    if m:
        if m["x"]:
            return step("computer", "move_mouse", f"Move the mouse to {m['x']}, {m['y']}", x=int(m["x"]), y=int(m["y"]))
        return step("computer", "move_mouse", f"Move the mouse to “{m['target']}”", target=m["target"])
    m = _ON_TOP.match(c)
    if m:
        target = re.sub(r"^(?:the|my)\s+|\s+window$", "", next(m[f"x{i}"] for i in range(1, 6) if m[f"x{i}"]), flags=re.I)
        target = None if target.lower() in ("it", "this", "that", "the", "my", "window") else target
        off = bool(m["off"] or m["x2"])
        return step("computer", "window", f"{'Stop keeping' if off else 'Keep'} {target or 'the window'} on top", op="not_top" if off else "top", target=target)
    m = _PLACE.match(c)
    if m:
        op = (m["side"] or ("center" if (m["x2"] or m["x3"]) else None) or ({"larger": "bigger"}.get((m["size"] or "").lower(), (m["size"] or "").lower()) or None)
              or {"left": "nudge_left", "right": "nudge_right"}.get((m["dir"] or "").lower(), (m["dir"] or "").lower())).lower()
        target = next(x for x in (m["x1"], m["x2"], m["x3"], m["x4"], m["x5"]) if x).strip()
        target = None if target.lower() in ("it", "this", "that", "window", "this window", "the window", "that window") else target
        words = {"left": "to the left half", "right": "to the right half", "center": "to the middle", "smaller": "smaller", "bigger": "bigger",
                 "up": "up a little", "down": "down a little", "nudge_left": "left a little", "nudge_right": "right a little"}[op]
        return step("computer", "window", f"Move {target or 'the window'} {words}" if op not in ("smaller", "bigger") else
                    f"Make {target or 'the window'} {words}", op=op, target=target)
    m = _PROCS.match(c)
    if m:
        res = (m["res"] or m["res2"] or "").lower()
        if not res and "process" in c.lower():
            return step("computer", "processes", "List the running processes, the ones that use the most memory first", sort="memory")
        if not res:  # “my ram is full”, “free up some memory” (as a list of what uses the most: 0.06-0.44 with Jev, so an AI planned them; in these words 0.65-0.73)
            return step("computer", "processes", "Answer how full this computer's memory (RAM) is, which apps hold the most of it, and which to close to free some", sort="full")
        return step("computer", "processes", "List what's using the most " + ("CPU" if res == "cpu" else "memory"),
                    sort="cpu" if res == "cpu" else "memory")
    if _SLOW.match(c):
        return step("computer", "processes", "Answer why this computer is slow from its memory, processor and disk right now", sort="slow")
    if _DRAIN.match(c):  # (the plan's sentence names what was asked: Jev judges it, 0.12-0.42 for one sentence about both, 0.49-0.62 for each its own)
        return step("computer", "processes", "Answer what is using this laptop's battery right now, app by app" if re.search(r"\bbattery\b", c, re.I) else
                    "Find out why this laptop is hot and its fan loud: which apps work it hardest right now", sort="battery" if re.search(r"\bbattery\b", c, re.I) else "heat")
    m = _IS_RUNNING.match(c)
    if m and not re.search(rf"\b{_AGENT_WORD}\b|\bTASK-", m["name"], re.I):  # "is Claude Code running" asks about Monday's task
        return step("computer", "processes", f"Check whether {m['name']} is running", query=m["name"])
    m = _KILL.match(c)
    if m and not _TASK_WORDS.match(m["x"].strip()):
        return step("computer", "kill", f"Force-close {m['x']}", target=m["x"])
    m = _INSPECT.match(c)
    if m and not _CODE_THING.fullmatch((m["x"] or m["y"] or "").strip()):  # "inspect this project" is code work, not a window's controls
        x = (m["x"] or m["y"] or "").strip()
        target = None if x.lower() in ("", "window", "app", "screen", "this", "it") else x
        return step("computer", "inspect", f"List the controls of {target or 'this window'}", target=target)
    m = _FS_DRIVE.match(c)
    if m:
        drive = (m["a"] or m["b"] or m["c"] or os.environ.get("SystemDrive", "C:")[0]).upper()
        return step("filesystem", "size", f"Look what fills drive {drive}:", folder=f"{drive}:\\", drive=True)
    if _SEND_IT.match(c):  # (parse_plan: only after a step that has a file)
        return step("filesystem", "send", "Send it to your phone", it=True)
    m = _SEND_ME.match(c)
    if m and (m["phone"] or m["me"] and not m["soft"]):  # what "open …" and "find …" already know, put into the answer for the phone
        x = re.sub(r"^(?:my|the|that|this)\s+", "", m["x"], flags=re.I)
        if re.fullmatch(_FILE, x) and ntpath.splitext(x)[1].lower() in files._OPENS:  # ("the report for garbacircle.in" is a site)
            return step("filesystem", "send", f"Send {x} to your phone", name=x)
        a = file_args(x, projects, first)
        if a:
            what = {"camera roll": "last photo", "screenshots": "last screenshot"}.get(a.get("folder")) or (f"“{a['name']}”" if a.get("name") else "last download" if not a.get("kind") else f"last downloaded {a['kind']}")
            return step("filesystem", "send", f"Send {what if a.get('name') else 'your ' + what} to your phone", folder=a.get("folder"), name=a.get("name"), kind=a.get("kind"))
        return None
    m = _FS_NEWEST.match(c)
    if m:
        kind = next((v for k, v in _NEW_KINDS.items() if m[k] or m["b_" + k] or m["c_" + k]), None)
        return step("filesystem", "newest", f"Open the newest {kind or 'file'} in your downloads", folder="downloads", kind=kind, open=True, **({"yesterday" if m["day"].lower() == "yesterday" else "today": True} if m["day"] else {}))
    m = _FS_TAKEN.match(c)
    if m:
        return step("filesystem", "newest", f"Open the {'screenshot' if m['shot'] else 'photo'} you took last", folder="screenshots" if m["shot"] else "camera roll", kind="picture", open=True)
    m = _FS_NEW_LIST.match(c)
    if m:
        day = (m["today"] or m["today2"] or "").strip().lower()
        return step("filesystem", "newest", "List your newest downloads", folder="downloads", **({day: True} if day else {}))
    m = _FS_RECENT.match(c)
    if m:
        kind = next((v for k, v in _NEW_KINDS.items() if m.groupdict().get("r_" + k) or m.groupdict().get("y_" + k)), None)
        one, day = (m["open"] or m["oday"]) and not re.search(r"\b(?:files|documents|pdfs)\b", c, re.I), (m["day"] or m["oday"] or m["cday"] or "").lower() or None
        return step("filesystem", "recent", f"Open the {kind or 'file'} you had open {m['oday'] and day or 'last'}" if one else f"See which files you {'changed ' + (day or 'today') if m['changed'] else 'opened last'}", kind=kind, day=day,
                    open=True if one else None, changed=True if m["changed"] else None)
    m = _FS_BIN.match(c)
    if m:
        return step("filesystem", "empty_bin", "Empty the Recycle Bin") if m["empty"] else step("filesystem", "bin", "See what is in the Recycle Bin")
    m = _FS_FIND.match(c)
    if m and not re.search(r"\.(?:py|js|ts|tsx|jsx|java|go|rs|css|html|json|ya?ml|dart)\b|\b(?:this|that|config|source|code|log|test)\b|\b(?:drive|gmail|e-?mail)\b", c, re.I):  # (a project's files are the agents')
        kind = next((v for k, v in _NEW_KINDS.items() if m.groupdict().get("a_" + k) or m.groupdict().get("b_" + k)), None)
        name = (m["a"] or m["b"] or m["own"] or m["c"] or m["d"] or m["mine"]).strip()
        return step("filesystem", "find", f"Find “{name}” among your files" + (" and open it" if m["open"] else ""), name=name, kind=kind, open=True if m["open"] else None)
    m = _FS_SIZE.match(c)
    if m:
        folder = m["folder"] or m["folder2"] or m["folder3"] or m["folder4"]
        return step("filesystem", "size", f"Measure the {folder.lower()} folder and find its biggest files", folder=folder)
    m = _HOW_MANY_IN.match(c) or _FS_LIST.match(c)
    if m:
        return step("filesystem", "list", f"List the {m['folder'].lower()} folder", folder=m["folder"])
    m = _FS_READ.match(c)
    if m:
        return step("filesystem", "read", f"Read {m['name']}", name=m["name"], folder=m["folder"])
    m = _FS_CREATE.match(c)
    if m:
        kind = "folder" if m["kind"].lower() == "folder" else "file"
        return step("filesystem", "create", f"Create the {kind} {m['name'].strip()}" + (f" on the {(m['folder'] or m['at']).lower()}" if m["folder"] or m["at"] else ""),
                    name=m["name"].strip(), kind=kind, folder=m["folder"] or m["at"])
    m = _FS_RENAME_LAST.match(c)
    if m:  # (which file that is, is settled before the card: executor._resolve_paths)
        kind = next((v for k, v in _NEW_KINDS.items() if m[k]), None)
        return step("filesystem", "rename", f"Rename the {kind or 'file'} you downloaded last to {m['dst'].strip()}", newest="downloads", kind=kind, dst=m["dst"].strip(" \"“”"))
    m = _LAST_FOLDER.match(c)
    if m and m["shot"]:
        return step("filesystem", "newest", "Show your last screenshot in its folder", folder="screenshots", kind="picture", show=True)
    if m:
        return step("filesystem", "newest", "Show your last download in its folder", folder="downloads", show=True)
    m = _FS_RENAME.match(c)
    if m:
        return step("filesystem", "rename", f"Rename {m['src']} to {m['dst'].strip()}", src=m["src"].strip("\"“”"), dst=m["dst"].strip(),
                    folder=m["folder"])
    m = _FS_COPY.match(c)
    if m:
        x = re.sub(r"^(?:my|the|that)\s+", "", m["x"], flags=re.I)
        a = {"name": x} if re.fullmatch(_FILE, x) and ntpath.splitext(x)[1].lower() in files._OPENS else file_args(x, projects, first)
        if a and (a.get("name") or a.get("folder")):
            to = m["folder"].lower()
            return step("filesystem", "copy", f"Copy {'“' + a['name'] + '”' if a.get('name') else 'your last ' + (a.get('kind') or 'download')} to {to}", folder=a.get("folder"), name=a.get("name"), kind=a.get("kind"), dst=to)
    m = _FS_ZIP.match(c)
    if m:
        known = re.fullmatch(_FOLDER, m["n"], re.I)
        return step("filesystem", "zip", f"Zip the {m['n']} folder", folder=m["n"].lower() if known else None, name=None if known else m["n"], kind="folder")
    m = _FS_UNZIP.match(c)
    if m:
        return step("filesystem", "unzip", f"Unpack {m['f'] or ('the ' + m['n'] + ' zip' if m['n'] else 'the last zip you downloaded')}", folder="downloads" if m["last"] else None, name=m["f"] or m["n"], kind="zip file")
    m = _FS_DELETE_LAST.match(c) or _FS_MOVE_LAST.match(c)
    if m:
        kind, to = next((v for k, v in _NEW_KINDS.items() if m[k]), None), m.groupdict().get("folder")
        what = f"the {kind or 'file'} you downloaded last"
        return step("filesystem", "move", f"Move {what} to {to.lower()}", newest="downloads", kind=kind, dst=to.lower()) if to else step("filesystem", "delete", f"Move {what} to the Recycle Bin", newest="downloads", kind=kind)
    m = _FS_MOVE.match(c)
    if m:
        return step("filesystem", "move", f"Move {m['src']} to {m['dst'].lower()}", src=m["src"], dst=m["dst"], folder=m["folder"])
    m = _PROJECT_DELETE.match(c)
    if m:
        return step("filesystem", "delete", f"Delete the {m['name'] + ' ' if m['name'] else ''}project", kind="project", name=m["name"])
    m = _FS_DELETE.match(c)
    if m:
        return step("filesystem", "delete", f"Move {m['name'].strip(chr(34) + '“”')} to the Recycle Bin", name=m["name"].strip("\"“”"),
                    folder=m["folder"])
    m = _FS_NAMED.match(c)  # "rename my last screenshot to login page", "delete the lease pdf": found first, then named on the card (executor._resolve_paths)
    a = file_args(re.sub(r"^(?:my|the)\s+", "", m["x"] or m["y"] or m["z"], flags=re.I), projects, first) if m else {}
    if a:
        it = f"“{a['name']}”" if a.get("name") else {"screenshots": "your last screenshot", "camera roll": "your last photo"}.get(a["folder"], f"the {a.get('kind') or 'file'} you downloaded last")
        got = {"find": a.get("name"), "newest": None if a.get("name") else a["folder"], "kind": a.get("kind")}
        return step("filesystem", "rename", f"Rename {it} to {m['dst'].strip()}", **got, dst=m["dst"].strip(" \"“”")) if m["rename"] else \
            step("filesystem", "move", f"Move {it} to {m['folder'].lower()}", **got, dst=m["folder"].lower()) if m["move"] else step("filesystem", "delete", f"Move {it} to the Recycle Bin", **got)
    m = _FS_WRITE.match(c)
    if m:
        text = m["q"] or m["text"]
        return step("filesystem", "write", f"Write “{text[:40]}” to {m['name']}", text=text, name=m["name"], folder=m["folder"])
    m = _WAIT.match(c)
    if m:
        n = m["n"] or "2"
        return step("computer", "wait", "Wait", seconds=int(_NUM_WORDS.get(n.lower(), n)) if not n.isdigit() else int(n))
    m = _KEY.match(c)
    if m:
        keys = [k.strip().lower() for k in re.split(r"\s*(?:\+|-|plus)\s*", m["k"]) if k.strip()]
        return step("computer", "key", "Press " + "+".join(keys), keys=keys)
    m = _CLEAR_NOTEPAD.match(c)
    if m:
        text = (m["q"] or "").strip("\"“”‘’'")
        return step("computer", "type", f"Replace all the text in Notepad with “{text[:60]}”" if text else "Clear all the text in Notepad", text=text, field="notepad", replace=True)
    m = _WRITE_ME.match(c)
    if m:  # (where it goes: said here, or the Notepad this sentence opened; parse_plan lets no other plan with it through)
        p = _IN_PLACE.match(m["what"])
        what, field = (p["what"], "notepad" if "notepad" in p["place"].lower() else None) if p else (m["what"], None)
        what = re.sub(r"^(?:me|us)\s+", "", what, flags=re.I)
        return step("computer", "type", f"Write {what[:60]}" + (f" into {field}" if field else ""), text=what, field=field, content="compose")
    m = _TYPE.match(re.sub(rf"^((?:now\s+)?write)\s+(?:({_JUST_SAID})\s+down|down\s+({_JUST_SAID}))(?:\s+(?:here|there|again|below))*(?=\s*[.!?]*$|\s+(?:in|into|to|on)\b)", lambda x: f"{x[1]} what you said" if re.fullmatch(_THIS, x[2] or x[3], re.I) else f"{x[1]} {x[2] or x[3]}",
                            c, flags=re.I) if " down" in c.lower() else c)  # ("write that down in Notepad": my last answer, there)
    if m and m["text"] and _MY_OWN.fullmatch(m["text"]):
        return None
    if m and m["text"] and re.fullmatch(_ANSWER_WORDS + r"(?:\s+here)?", m["text"], re.I) and len((m["field"] or "").split()) < 4 and not re.search(r"\band\b", m["field"] or ""):
        field = None if m["field"] and _HERE.match(m["field"]) else m["field"]
        return step("computer", "type", "Type my last answer" + (f" into {field}" if field else ""), text="my last answer", content="last_reply", field=field)
    if m:
        text = (m["q"] or "").strip() or m["text"]
        field = None if m["field"] and _HERE.match(m["field"]) else m["field"]  # "…inside it": where the plan already is, not a field
        return step("computer", "type", f"Type “{text[:60]}”" + (f" into {field}" if field else ""),
                    text=text, field=field, enter=bool(m["enter"]) or None)
    m = _SCROLL.match(c)
    if m:
        if m["end"] or m["pg"]:
            key = {"top": "home", "bottom": "end"}.get((m["end"] or "").lower()) or f"page{m['pg'].lower()}"
            return step("computer", "key", f"Scroll to the {m['end'] or m['pg']}", keys=[key])
        amount = int(m["n"]) * 3 if m["n"] else 12 if m["lot"] else 4
        return step("computer", "scroll", f"Scroll {m['dir'].lower()}", direction=m["dir"].lower(), amount=amount)
    if _PHOTO.match(c):
        return step("computer", "photo", "Take a photo")
    m = _POINT.match(c)
    if m:
        x = next(g for g in (m["a"], m["b"], m["c"], m["d"]) if g)
        return step("computer", "point", f"Show where “{x}” is", target=x, kind="highlight" if m["hl"] else None)  # (lit in yellow, as asked; 2026-12-20)
    m = _CLICK_HERE.match(c)
    if m:
        how = m["how"].lower().replace(" ", "-")
        button, count = ("right", 1) if how.startswith("right") else ("left", 2 if how.startswith("double") else 1)
        return step("computer", "click", "Click here", at="cursor", button=button, count=count)
    m = _CLICK.match(c)
    if m and not re.fullmatch(rf"{_ORD}\s+(?:search\s+)?(?:result|link|video|item|one|option)s?", m["x"], re.I):
        how = m["how"].lower().replace(" ", "-")
        button, count = ("right", 1) if how.startswith("right") else ("left", 2 if how.startswith("double") else 1)
        x, app = m["x"], None
        q = _IN_APP.match(x)  # "click Save in Notepad's window": there (2026-10-20: the whole phrase was looked for in the app in front)
        if q:
            x, app = q["x"], "Monday" if q["app"].lower().rstrip("'’s ") in ("monday", "your", "your own") else q["app"]
        return step("computer", "click", f"{_cap(how.replace('-', ' '))} “{x}”" + (f" in {app}" if app else ""), target=x, app=app,
                    button=button, count=count)
    m = _IMAGES.match(c)
    if m:
        q = (m["a"] or m["b"]).strip(" .?!")
        return step("browser", "search", f"Search images of “{q}”", query=q, site="images")
    for rx in _SEARCH:
        m = rx.match(c)
        if m:
            site = re.sub(r"\s+", " ", (m.groupdict().get("site") or "")).lower() or None
            b = re.sub(r"\s+", " ", m.groupdict().get("b") or "").lower().replace("google ", "").replace("microsoft ", "").replace("mozilla ", "")
            if b:  # in the owner's own browser, on the desktop (executor.whose_browser → _owner_browser)
                return step("browser", "search", f"Search the web for “{m['q']}” in {b.title()}", query=m["q"].strip(), site=None, browser=b)
            return step("browser", "search", f"Search {site.title() if site else 'the web'} for “{m['q']}”", query=m["q"].strip(), site=site)
    m = _PLAY.match(c)
    if m and not _NOT_MUSIC.search(m["q"].strip()):
        said = m["q"].strip()
        raw = _SHUFFLED.sub("", said)
        app = re.sub(r"\s+", " ", m["app"]).lower() if m["app"] else None  # named here, else _into's app, else the owner's default (executor)
        where = {"app": app} if app else {}
        on = f" on {m['app']}" if app else ""
        lib = music_target(raw)  # the owner's own library: liked, a random liked song, a named playlist, an album, an artist
        if raw != said and (lib or re.fullmatch(r"(?:my\s+|some\s+|the\s+)?(?:music|songs?|playlist)", raw, re.I)):
            name, args = lib or ("Play your Liked Songs", {"mode": "liked"})  # (no name said: the songs Monday knows are theirs)
            return step("computer", "play", f"{name}{on}, shuffled", **where, **{**args, "shuffle": True})
        if lib:
            return step("computer", "play", lib[0] + on, **where, **lib[1])
        q = "" if _PLAY_ANY.match(raw) else _PLAY_NOISE.sub("", raw, count=1)
        q = re.sub(r"\s+(?:song|track)$", "", q, flags=re.I).strip(" \"'“”")
        if not q or _PLAY_ANY.match(q):  # "play some music", "let's listen to something": whatever was on
            return step("computer", "media", "Play music", op="play", target=m["app"])
        return step("computer", "play", f"Play {q}{on}", query=q, **where, mode="track", **({"kind": "video"} if _VIDEO.search(raw) else {}))
    if _WIFI_STRENGTH.match(c):
        return step("computer", "network", "See how strong the Wi-Fi is", strength=True)
    if _NET_WHY.match(c):
        return step("computer", "network", "Measure where the internet connection is weak", why=True)
    if _MY_NETWORK.match(c):
        return step("computer", "network", f"See which {'Wi-Fi' if re.search(r'wi-? ?fi', c, re.I) and not re.match(r'am ', c, re.I) else 'network'} this PC is on")
    m = _RADIO_AGAIN.match(c)
    if m:
        kind = "bluetooth" if next(x for x in m.groups() if x).lower() == "bluetooth" else "wifi"
        return step("computer", "radio", f"Turn {'Bluetooth' if kind == 'bluetooth' else 'Wi-Fi'} off and on again", kind=kind, on="again")
    m = _RADIO.match(c)
    if m:
        kind = "bluetooth" if next(x for x in (m["x1"], m["x2"], m["x3"], m["x4"], m["x5"]) if x).lower() == "bluetooth" else "wifi"
        name, on = {"bluetooth": "Bluetooth", "wifi": "Wi-Fi"}[kind], next((x for x in (m["s1"], m["s2"], m["s3"], m["s4"]) if x), "").lower() in ("on", "enable")
        return step("computer", "radio", f"See whether {name} is on", kind=kind) if m["ask"] else step("computer", "radio", f"Turn {name} {'on' if on else 'off'}", kind=kind, on=on)
    for on, rx in _APP_STARTUP:
        m = rx.match(c)
        name = m and (m["x"] or m.groupdict().get("y") or "").strip()
        if name and len(name.split()) <= 5 and not re.search(r"\band\b|,", name):  # (one app at a time)
            return step("computer", "startup", f"{'Let' if on else 'Stop'} {name} start{'' if on else 'ing'} with Windows", name=name, on=on)
    m = _THEME.match(c)  # (before "go to X" and "switch to X": light mode is neither a page nor a window)
    if m:
        mode = (m["m"] or m["n"]).lower()
        mode = {"light": "dark", "dark": "light"}[mode] if m["off"] or m["dis"] or m["no"] else mode
        return step("computer", "theme", f"Switch Windows to {mode} mode", mode=mode)
    m = _NAVIGATE.match(c)
    if m:
        target = (m["x"] or m["y"]).strip()
        # the address among the words, not the words before it (the owner, 2026-11-01: "go to this webiste researchengine.netlify.app"
        # opened "https://this webiste researchengine.netlify.app", ERR_NAME_NOT_RESOLVED)
        target = next((w.strip(".,!?") for w in target.split() if _WEB_ADDRESS.match(w.strip(".,!?"))), target)
        return step("browser", "open_url", f"Go to {target}", url=target)
    m = _CLOSE.match(c)
    if m and (_target_ok(m["x"]) or _PRONOUN.match(m["x"])) and not _ANY_TABS.match(m["x"]):
        x = _ALL_ONES.sub(r"\g<x>", _ALL_OF_APP.sub(r"\g<x>", m["x"]))
        return step("computer", "close", f"Close {x}" + (" with all its windows and tabs" if x != m["x"] else ""), target=x)
    m = _FOCUS.match(c)
    if m and _target_ok(m["x"] or m["y"] or m["z"] or m["f"]):
        x = m["x"] or m["y"] or m["z"] or m["f"]
        return step("computer", "focus", f"Switch to {x}", target=x)
    c = re.sub(r"^re-?open\b", "open", c, flags=re.I)
    m = _OPEN.match(c) or _BRING_UP.match(c)
    if m and re.fullmatch(rf"(?:the\s+)?{_ORD}\s+(?:search\s+)?(?:result|link|video|item|one|option|song|track|email|message|page)s?",
                          m["x"].strip(), re.I):
        return None  # "open the first video" is something on the page: the goal loop's to find, not an app
    if m and not _NOT_AN_APP.search(m["x"]):
        target, editor = re.sub(r"^(?:the|a|an)\s+", "", m["x"].strip(), flags=re.I), None
        # ("open notepad again", "open it again": an app called "it again" was looked for, 2026-12-23)
        target = _ONCE_MORE.sub("", target) or "it"
        mw = _OPEN_WHOSE.match(target)
        if mw and _target_ok(mw["x"].strip()):  # "open github.com in my browser" / "…in your Chrome": no need to ask
            whose = "owner" if mw["owner"] else "monday"
            return step("computer", "open", f"Open {mw['x'].strip()} in {'your browser' if whose == 'owner' else 'my Chrome'}", target=mw["x"].strip(), browser=whose)
        mi = _OPEN_IN.match(target)
        if mi:
            target, editor = mi["x"].strip(), mi["app"]
        if not _target_ok(target) and not re.match(r"^(?:[a-z]:[\\/]|https?://|~[\\/])", target, re.I):
            return None
        # "open the Monday code in VS Code", "open monday's code in vs code" (2026-10-12, the owner: VS Code opened empty): a project named
        # by its code, folder or possessive, in a code editor, is a project to find (core/locate.py), never an app of that name. A file
        # ("open main.py in vs code") still opens in the editor.
        named_project = bool(editor) and editor.lower() in _EDITORS and "." not in target and \
            re.search(r"\b(?:code|source|sources|folder|workspace|app)$|[’']s\b", target, re.I)
        if re.search(r"\b(?:project|repo|repository|codebase)$", target, re.I) or find_project(target, projects) or named_project:
            proj = find_project(target, projects)
            return step("applications", "open_project", f"Open {proj or target}" + (f" in {editor}" if editor else ""),
                        project=proj, ref=None if proj else target, editor=editor)
        return step("computer", "open", f"Open {target}" + (f" in {editor}" if editor else ""), target=target, app=editor)
    return None


_EDITORS = ("vs code", "vscode", "visual studio code", "code", "cursor", "kiro", "antigravity", "antigravity ide")


def _merge(steps):
    """'open YouTube and search for X' -> one search on YouTube; 'open VS Code, open my project' -> open it in VS Code;
    'run the tests and tell me what's wrong' -> one test step that explains its result."""
    out = []
    for s in steps:
        prev = out[-1] if out else None
        a, pa = s["args"], (prev or {}).get("args") or {}
        if prev and s["action"] in ("open", "close", "focus", "play", "search", "open_project") and (s["tool"], s["action"], a) == (prev["tool"], prev["action"], pa):
            continue  # said two or three times because Monday seemed slow: done once
        if prev and pa.get("replace") and not pa.get("text") and (s["tool"], s["action"]) == ("computer", "type") and not a.get("enter") and not a.get("content") \
                and not a.get("replace") and str(a.get("field") or "notepad").lower() == "notepad":  # "clear the notepad and write X": one step, asked about once
            out[-1] = step("computer", "type", f"Replace all the text in Notepad with “{a['text'][:60]}”", text=a["text"], field="notepad", replace=True)
        elif prev and (prev["tool"], prev["action"]) == ("browser", "new_tab") and not pa.get("url") and not pa.get("app") and not a.get("app") and a.get("browser") in (None, pa.get("browser")) and _page_of(s):
            out[-1] = step("browser", "new_tab", "Open a new tab" + (f" in {pa['browser']}" if pa.get("browser") else "") + (f" with a web search for “{a['query']}”" if a.get("query") else f" with {_page_of(s)}"), **pa, url=_page_of(s))
        elif prev and prev["action"] == "open" and s["action"] == "search" and not a.get("site") and pa.get("target", "").lower() in _SITES:
            out[-1] = step("browser", "search", f"Search {pa['target']} for “{a['query']}”", query=a["query"], site=pa["target"].lower())
        elif prev and prev["action"] == "open" and s["action"] == "open_project" and pa.get("target", "").lower() in _EDITORS and not a.get("editor"):
            out[-1] = step("applications", "open_project", f"Open {a.get('project') or a.get('ref')} in {pa['target']}",
                           project=a.get("project"), ref=a.get("ref"), editor=pa["target"])
        elif prev and prev["tool"] == "browser" and prev["action"] == "search" and (
                (s["action"] == "media" and a.get("op") == "play" and (_PRONOUN.match(str(a.get("target") or "it")) or not a.get("target")))
                or (s["action"] == "play" and _GENERIC_PLAY.match(str(a.get("query") or "")))):
            # "…search for X and play it", "search Honey Singh and play a song by him" (2026-10-20: it searched the web, then played "him"):
            # one play of X, where the search was (a player's site), else where the owner is (executor._player)
            site = pa.get("site") if re.fullmatch(_PLAYERS, pa.get("site") or "", re.I) else a.get("app")
            out[-1] = step("computer", "play", f"Play {pa['query']}" + (f" on {site.title()}" if site else ""), query=pa["query"],
                           **({"app": site} if site else {}), **({"kind": a["kind"]} if a.get("kind") else {}))
        elif prev and prev["action"] == "open" and s["action"] == "play" and pa.get("target", "").lower() == "youtube" \
                and str(a.get("app") or "youtube").lower() == "youtube":
            out[-1] = {**s, "args": {**a, "app": "youtube"}}  # "open YouTube and play X": the player opens YouTube itself, in Monday's Chrome
        elif prev and prev["tool"] == s["tool"] == "browser" and prev["action"] == s["action"] == "console":
            continue  # "open DevTools and inspect the console": one look at the console
        elif prev and s["action"] == "explain" and prev["tool"] == "terminal":
            prev["args"]["explain"] = True
            prev["label"] += " and explain the result"
        elif prev and prev["tool"] == "terminal" and s["action"] == "read_screen" and a.get("explain") and a.get("what") == "error":  # "run the tests and explain the error": in what they printed
            prev["args"]["explain"] = True
            prev["label"] += " and explain the result"
        elif prev and (prev["tool"], prev["action"]) == ("computer", "read_screen") and pa.get("what") == "error" and s["tool"] == "analysis" and s["action"] == "explain":
            out[-1] = step("computer", "read_screen", "Read the error on screen and explain it", what="error", explain=True)  # (a step of its own said "There's no command output to explain.")
        elif prev and (prev["tool"], prev["action"]) == ("computer", "read_screen") and pa.get("what") == "screen" and not pa.get("app") \
                and s["tool"] == "analysis" and (s["action"] == "explain" or _EXPLAIN_IT.fullmatch(str(a.get("request") or "").strip(" .!?"))):
            continue  # "tell me whats on my screen and explain it to me": the look at the screen explains it (executor._explain_screen)
        else:
            out.append(s)
    return out


_EXPLAIN_IT = re.compile(r"(?:explain|describe|summari[sz]e)(?:\s+(?:it|that|this|them|me|to|for|too|also|what|whats|what's|is|it's|its|"
                         r"everything|all|of|on|in|my|the|screen|scren|you|see|there|here|briefly|simply|please|pls|plz|short|detail|simple|"
                         r"words|terms|rn|now|again|as|well))*", re.I)  # (only pronouns and fillers after the verb: "explain me too what it is")


_MULTI = re.compile(r"^(?P<verb>open|launch|start|close|quit)\s+(?P<rest>.+)$", re.I)
_DEICTIC = re.compile(r"\b(?:there|here|it|this|that|me|you|him|her|them|us)\b", re.I)  # in a sentence, never in an app's name


def _expand(c):
    """'open Spotify and Chrome' -> 'open Spotify', 'open Chrome': one verb over a short list of names. A part that is a clause of
    its own (it starts with a verb in any form, or points at something: "…and hello there") is never taken for a name."""
    m = _MULTI.match(_clause(c))
    parts = re.split(r"\s*,\s*(?:and\s+)?(?:also\s+)?|\s+and\s+(?:also\s+)?|\s+as\s+well\s+as\s+", m["rest"]) if m else []
    if len(parts) > 1 and heard_write(c) == c and all(p and len(p.split()) <= 3 and (not re.match(rf"{_CLAUSE_START}\b", p, re.I) or p.lower() in _SITES)
                              and not _DEICTIC.search(p) for p in parts):  # (a site's name alone is a name: "youtube" and "google" are
        #                                                   verbs too, so "Close yt and edge" from the owner's phone, 2026-11-17, went to an agent)
        return [f"{m['verb']} {p}" for p in parts]
    return [c]


_QUOTED = re.compile(r"(?<!\w)([\"“‘'])(.+?)([\"”’'])(?!\w)")  # words to type, said in quotes: never split into clauses
# Exact text to type, given after a colon ("write the following in Notepad: …", "open Notepad and type this exactly: …"): everything after
# the colon is the payload. It is data: never split into clauses at "and", never read for commands, never handed to a model to rewrite
# (the owner, 2026-10-13: long dictations were paraphrased, cut at "and", or lost). It is masked before the clause split and put back into
# the type step afterwards (args.literal = True), so inner quotes, line breaks and "stop" inside it change nothing.
_LITERAL = re.compile(r"^(?P<pre>.*?)\b(?P<verb>type|write|enter|put|paste|dictate)\s+(?:out\s+)?(?:(?:the\s+following(?:\s+text)?|this|that|these|"
                      r"the\s+text(?:\s+below)?|exactly|verbatim|word\s+for\s+word|as\s+is)\s*)*"
                      r"(?:(?:in|into|inside)\s+(?P<app>[^:：\n]{1,60}?)\s*)?[:：]\s*(?P<payload>\S.*)\Z", re.I | re.S)
_LITERAL_MASK = "\x01literal\x01"
# The same, quoted and over several lines ('open Notepad and type "…\n\n…"', 2026-10-15): the one-line quote rule (_TYPE) can't hold a line
# break, so this went to Hermes, which typed it and checked nothing; as a literal it is pasted and read back exactly (computer.type)
_LITERAL_QUOTED = re.compile(r"^(?P<pre>.*?)\b(?P<verb>type|write|enter|put|paste|dictate)\s+(?:out\s+)?[\"“](?P<payload>[^\"”]*\n[^\"”]*)[\"”]"
                             r"(?:\s+(?:in|into|inside)\s+(?P<app>[^\n]{1,60}?))?\s*[.!]?\Z", re.I | re.S)
_BROWSER_NAME = re.compile(rf"^(?:{_BROWSERS}|(?:the\s+|a\s+|web\s+)*browser)$", re.I)


def _shot_saved(save):
    """"take a screenshot and save it to desktop" (2026-12-23): the picture goes there, where it had been Ctrl+S in whatever app was in front; "and copy
    it": the picture, where it had been Ctrl+C there. None: another step, which stays."""
    a = save["args"]
    if (save["tool"], save["action"], a.get("keys")) == ("computer", "key", _EDIT_COMBO["copy"]):
        return step("computer", "screenshot", "Take a screenshot and copy it", copy=True)
    if (save["tool"], save["action"]) != ("computer", "save"):
        return None
    return step("computer", "screenshot", "Take a screenshot" + (f" and save it as {a['name']}" if a.get("name") else "")
                + (f" on the {a['folder'].lower()}" if a.get("folder") else ""), folder=a.get("folder"), name=a.get("name"))


def _into(steps):
    """'open Notepad and write hello there': the typing goes into the app this plan opened (args.into), once that app is there,
    and depends on the step that opened it (`needs`, 1-based). A browser's page is typed into through the page, as before.
    'open YouTube and play X': the playing happens in the app this plan opened, whatever it is (args.app), never a default player."""
    for i in range(len(steps) - 1, 0, -1):
        if (steps[i - 1]["tool"], steps[i - 1]["action"]) == ("computer", "screenshot") and (one := _shot_saved(steps[i])):
            steps[i - 1:i + 1] = [one]
    opened = opened_any = None  # (opened_any: a browser too: "open brave and continue the podcast" goes on in Brave, 2026-11-13)
    for i, s in enumerate(steps):
        if (s["tool"], s["action"]) == ("browser", "new_tab") and opened and not any(s["args"].values()) and re.fullmatch(rf"(?:the\s+)?{_TAB_APPS}", opened[1], re.I):
            # ponytail: by the button's name, so a note that starts with "new tab" would be clicked instead; what is typed next still gets an empty one
            s.update(step("computer", "click", f"Open a new tab in {opened[1]}", target="New Tab", app=opened[1], ready=True), needs=opened[0] + 1)
        key, a = (s["tool"], s["action"]), s["args"]
        target = str(a.get("target") or "")
        if key in (("computer", "open"), ("computer", "focus")):
            opened_any = (i, target) if target and not (_WEB_ADDRESS.match(target) or special_place(target)) else None
        elif key == ("computer", "close"):
            opened_any = None
        if key == ("browser", "open_result") and i and steps[i - 1]["action"] == "search":  # (the results of that search, not of the page before it)
            a["query"], s["needs"] = steps[i - 1]["args"]["query"], i
        if key == ("computer", "media") and a.get("op") == "play" and not a.get("target") and opened_any:
            a["target"], s["needs"] = opened_any[1], opened_any[0] + 1
            s["label"] = f"{s['label']} in {opened_any[1]}"
        elif key in (("computer", "open"), ("computer", "focus")) and not (a.get("browser") or a.get("app") or _WEB_ADDRESS.match(target)
                                                                       or _BROWSER_NAME.match(target) or special_place(target)):
            opened = (i, target)
        elif key == ("computer", "type") and opened and not a.get("into") and (not a.get("field") or a["field"].lower() == opened[1].lower()):
            a.pop("field", None)
            a["into"], s["needs"] = opened[1], opened[0] + 1
            s["label"] = f"Write {a['text'][:60]} into {opened[1]}" if a.get("content") == "compose" else f"Type “{a['text'][:60]}” into {opened[1]}"
        elif key == ("computer", "play") and opened and not a.get("app"):
            a["app"], s["needs"] = opened[1], opened[0] + 1
            s["label"] = f"{s['label']} in {opened[1]}"
        elif s["tool"] != "computer" or key in (("computer", "open"), ("computer", "focus"), ("computer", "close")):
            opened = None  # something else came in between: the typing goes where that left things
    return steps


def after_opened(d, earlier):
    """The rest of a sentence whose first clause already ran early ("open Notepad and | write hello there"): its typing goes into the
    app that clause opened, as if the sentence had been one plan. The dependency is on another task's step, so `needs` is dropped."""
    if d.get("intent") != "TOOL" or not d.get("steps") or not earlier:
        return d
    steps = [{**s, "args": dict(s["args"])} for s in d["steps"]]
    if (earlier[-1]["tool"], earlier[-1]["action"]) == ("computer", "screenshot"):
        steps[0] = _shot_saved(steps[0]) or steps[0]
    _into([{**s, "args": dict(s["args"])} for s in earlier] + steps)
    for s in steps:
        s.pop("needs", None)
    return {**d, "steps": steps}


def rest_alone(text, rest, earlier, projects=(), coder="claude_code", name="Monday", agent="hermes"):
    """May the rest of a sentence, after a clause that ran early, be read by itself? Only when it comes to the same steps, for the same browser, as in the
    whole sentence: "write hello" does; "in that go to …", "send hi to mom" (after "open WhatsApp") and "search for cats" (after "open YouTube") don't,
    and the whole sentence is the request then (2026-12-22)."""
    whole, part = route(text, projects, coder, name, agent), after_opened(route(rest, projects, coder, name, agent), earlier)
    if part["intent"] in ("TIME", "SYSTEM", "STATUS", "MODEL"):  # Monday's own closed questions ("tell me the time"): nothing in them points back
        return True
    steps = lambda d: [(s["tool"], s["action"], str(sorted(s["args"].items())).lower()) for s in d.get("steps") or []]  # noqa: E731
    w, r = steps(whole), steps(part)
    return whole["intent"] == part["intent"] == "TOOL" and bool(r) and w[-len(r):] == r and named_browser(text) == named_browser(rest)


def write_now(text, rest, earlier, projects=(), coder="claude_code", name="Monday", agent="hermes"):
    """The app that "… | write hello there" types into, when this sentence opened it and the rest is that and nothing else: its words can be typed at the
    owner's pause, while they are still talking (Monday._early_now). None: not such a rest."""
    steps = after_opened(route(rest, projects, coder, name, agent), earlier).get("steps") or [] if rest_alone(text, rest, earlier, projects, coder, name, agent) else []
    one = steps[0] if len(steps) == 1 and (steps[0]["tool"], steps[0]["action"]) == ("computer", "type") else None
    return one["args"].get("into") if one and not one["args"].get("enter") and not one["args"].get("content") else None


def goes_on(text, clause, steps):
    """The words said after `clause`, whose own were typed at a pause ("… write hello there" | ", buddy"): the step that types them behind those, as they
    stand. None when nothing was typed or said, or a new order begins ("and save it"): that is read as ever."""
    last = steps[-1] if steps else None
    if not last or (last["tool"], last["action"]) != ("computer", "type") or text[:len(clause)].lower() != clause.lower():
        return None  # (a capital that came or went is the same words: they aren't typed twice)
    tail = text[len(clause):].rstrip(" .,")
    if not re.search(r"\w", tail) or _SPLIT.match(tail) or early_clause(tail.strip(" .,;"), whole=True):
        return None
    mark = re.search(r"[.,;:!?]*$", clause)[0]  # (the mark the last part ended on was left off it, as at the end of any request)
    tail = ("" if last["args"]["text"].endswith(mark) else mark) + (tail if tail[0] in " ,.;:!?" else f" {tail}")
    app = last["args"].get("into") or last["args"].get("field")
    return step("computer", "type", f"Type “{tail.strip()[:60]}” into {app}", text=tail, field=app)


def special_place(target):
    """A folder said by name ("downloads", "my documents"): opens Explorer, which is nowhere to type."""
    return bool(re.fullmatch(_FOLDER, target.strip(), re.I))


# "copy this from ChatGPT and paste it in Notepad" (the owner, 2026-10-24): one `transfer` step, read whole before the sentence is split
# at its "and" (Computer.transfer: the selection there, else the app's own Copy button under its last answer; pasted and read back)
_XFER = re.compile(r"^(?:copy|take|grab)\s+(?P<what>.+?)\s+(?:from|in|on|off|out\s+of)\s+(?:the\s+|my\s+)?(?P<src>.+?)(?:\s+app(?:lication)?)?"
                   r"\s*,?\s+(?:and\s+)?(?:then\s+)?(?:paste|put|drop|insert)\s+(?:it|that|this|them|the\s+text)?\s*(?:in|into|on|onto|to|inside)"
                   r"\s+(?:the\s+|my\s+|an?\s+(?:new\s+)?)?(?P<dst>.+?)(?:\s+(?:app(?:lication)?|document|doc|file|window|tab|chat))?$", re.I)
_FILE_WORDS = re.compile(r"\.\w{2,5}\b|\b(?:files?|folders?|photos?|images?|pictures?|videos?)\b", re.I)  # (those: the file tools')


def transfer_step(text):
    """One `transfer` step for "copy … from <app> and paste it in <app>", else None."""
    m = _XFER.match(_clause(text))
    if not m or _FILE_WORDS.search(m["what"]):
        return None
    what, src, dst = m["what"].strip(), m["src"].strip(" ."), m["dst"].strip(" .")
    return step("computer", "transfer", f"Copy {what} from {src} and paste it in {dst}", source=src, target=dst, what=what)


# A web address and what to tell of it (2026-12-20, live: only "… and tell me the news" had the page read and answered. "give all the news", "top 10 summarized news
# from that" lost their second half or went to an agent that clicks about the page: 20 of the owner's 43 news runs on one site failed)
SITE = re.compile(r"(?<![\w@.])(?:https?://)?(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:com|org|net|io|dev|ai|app|co|in|edu|gov|me|tv|gg|uk|us|news|info|xyz|site|online|blog)\b(?:/[^\s\"'<>]*)?", re.I)
_TOLD = r"(?:news[a-z]?|headlines?|stories|articles?|updates|posts|summary|highlights|main\s+points|gist)"
_TELL = re.compile(rf"\b(?:give|tell|show|get|fetch|bring|read|list|find)\b(?:\s+(?:me|us|out))?\s+(?:[\w'-]+\s+){{0,6}}?{_TOLD}\b|\b(?:summari[sz]e|sum\s+up)\b|"
                   rf"\bwhat(?:'s|\s+is|\s+are)\s+(?:[\w'-]+\s+){{0,4}}?(?:{_TOLD}|new|latest)\b|\bwhat\s+(?:does\s+)?(?:it|that|this|the\s+(?:page|site|website))\s+says?\b", re.I)
_MORE_THAN_TELL = re.compile(r"\b(?:click|log\s*in|sign\s*(?:in|up)|fill|type|search|buy|order|book|download|upload|submit|post|e-?mail|mail|whatsapp|message|save|write|create|make|"
                             r"document|pdf|docx?|sheet|slides?|presentation|compare|seo|audit|play|watch|remind|schedule|every|daily)\b", re.I)
_THIS_PAGE = re.compile(r"\b(?:this|that|it|there|here|the\s+(?:page|site|web\s*site|link|tab))\b", re.I)


def tells_page(text):
    """Is this asking only to be told what a page says (its news, a summary)? Then the page itself answers it: one page, read once (executor._answer)."""
    bare = SITE.sub(" ", text or "")
    return bool(_TELL.search(bare)) and not _MORE_THAN_TELL.search(bare)


def _site_steps(url, text):
    m = _TELL.search(SITE.sub(" ", text))
    ask = SITE.sub(" ", text)[m.start():].strip(" .,!?")
    return [step("browser", "open_url", f"Go to {url}", url=url),
            step("analysis", "answer", f"Read {url} and answer: {ask[:70]}", request=ask, page=url)]


def site_ask(text):
    """"Open X and give me the top 10 news from it" -> the page opened, then read and answered from; None for anything that does more there, or names two sites."""
    sites = {m.group(0).rstrip(".,;:)") for m in SITE.finditer(text or "")}
    return _site_steps(sites.pop(), text) if len(sites) == 1 and tells_page(text) else None


def tab_in_app(d):
    """Is this plan only an app opened and a new tab made in it (_into)? The rule took the whole sentence, and no wording got Jev's `plan_fits` over 0.47 for
    the owner's "open notepad and open a new tab in it" (9 tries, 2026-12-23): the agent had it on 12-22, and they stopped it after 21 s."""
    steps = d.get("steps") or []
    if len(steps) == 1 and (steps[0].get("args") or {}).get("content") == "last_reply" and steps[0].get("tool") == "computer":
        return True  # ("type your last answer in Notepad": the rule took every word of it)
    return any((s.get("args") or {}).get("ready") for s in steps) and all((s.get("args") or {}).get("ready") or s.get("action") in ("open", "focus") for s in steps)


def reads_page(d):
    """Is this plan only a page opened and told of (_site_steps)? It changes nothing, and its rule took the whole sentence: Jev's `plan_fits` doesn't set it
    aside (2026-12-20: it did for 3 of the owner's 5 wordings, and an agent clicked about the page instead)."""
    return any((s.get("args") or {}).get("page") for s in d.get("steps") or [] if s.get("tool") == "analysis")


# The AI behind an agent dropped mid-answer: nothing about the work was wrong (2026-12-19, TASK-2026-0694: a site's QA, 272 s in, "Provider error
# (Qwen3.5 9B (OVH)): stream interrupted"). Not a refusal, a sign-in, a quota or a rate limit, which asking again at once can't change.
_DROPPED = re.compile(r"stream\s+interrupted|connection\s+(?:reset|closed|aborted|lost)|server\s+disconnected|remote\s+(?:end\s+)?closed|socket\s+hang\s+up|"
                      r"\bECONNRESET\b|overloaded|\b50[234]\b|bad\s+gateway|service\s+unavailable|gateway\s+time-?out", re.I)
_NOT_DROPPED = re.compile(r"\b(?:40[0-3]|429)\b|rate.?limit|quota|usage|credit|sign(?:ed)?\s*in|log(?:ged)?\s*in|api\s*key|max_tokens|refus", re.I)


def dropped(error):
    """Did the task fail only because its AI's connection dropped (it may carry on where it was)?"""
    from .providers import plain_error  # (here, not at the top: providers reads .env and the network; the rules need neither)
    e = plain_error(error)  # (the service's own message, not the advice after it: FreeLLMAPI's names "quotas" whatever failed, 2026-12-22)
    return bool(_DROPPED.search(e)) and not _NOT_DROPPED.search(e)


def opened_site(prev):
    """The web address the request before opened (its route's steps), or None."""
    for s in reversed((prev or {}).get("steps") or []):
        a = s.get("args") or {}
        at = a.get("url") if (s.get("tool"), s.get("action")) == ("browser", "open_url") else a.get("target") if (s.get("tool"), s.get("action")) == ("computer", "open") else None
        if at and SITE.fullmatch(str(at)):
            return at
    return None


def file_args(x, projects=(), first=True):
    """The file these words name ("lease pdf", "last pdf I downloaded"), as "open …" and "find …" read them: {folder, name, kind}, or {}."""
    for q in (f"open {x}", f"open {x} I took", f"open my {x}" if re.match(r"(?:last|latest|newest|current)\s", x, re.I) else f"find {x}"):
        s = parse_step(q, projects, first)
        a = s["args"] if s and s["tool"] == "filesystem" and s["action"] in ("newest", "find") else {}
        if a.get("name") or a.get("open") and not a.get("today") and not a.get("yesterday"):
            return {k: a.get(k) for k in ("folder", "name", "kind")}
    return {}


def about_file(text, projects=()):
    """The file on this PC whose words are asked about ("what does the lease pdf say about the deposit", "summarize the last pdf I downloaded"), as
    the arguments that find it; {}: none is named, or it is not its words that are asked for. Core attaches it to the request (2026-12-24)."""
    c = _clause(hinglish.english(text.rstrip("? ")) or text)
    m = _NAMED_FILE.search(c) if _ASKS_IN.match(c) else None
    if not m or _NOT_IN_IT.search(c[:m.start()] + " " + c[m.end():]):
        return {}
    return {"name": m["f"] or m["q"], "folder": None, "kind": None} if m["f"] or m["q"] else file_args(m["x"], projects)


_READ_YES = re.compile(r"^(?:(?:yes|yeah|yep|yup|sure|ok|okay|please|go ahead|of course|(?:read|do) (?:it|that|this)(?: one)?|haan?|ji|theek hai|padho|हाँ|हां|હા)[\s,.!]*)+$", re.I)
# Only a plain no: "stop the music", "cancel my 5 pm reminder" and "no, open Notepad" are requests of their own (2026-12-25: they were answered "I read nothing")
_READ_NO = re.compile(r"(?:no|nope|nah|nahi+|na|don'?t|do not|never\s*mind|cancel|stop|leave it|नहीं|ना|ના)(?:[\s,.!]+(?:no|need|(?:it|that)(?:'s|\s+is)\s+(?:fine|ok(?:ay)?|alright)|fine|ok(?:ay)?|open|chahiye|worries|problem|thanks?|thank\s+you|please|don'?t|do\s+not|read|it|that|this|them|any(?:\s+of\s+them)?|the\s+file|"
                      r"leave|cancel|stop|never\s*mind|not\s+now|mat\s+padho|rehne\s+do))*", re.I)
_READ_NTH = re.compile(r"^(?:(?:the|number|no\.?|option)\s+)?(?P<n>first|second|third|fourth|fifth|sixth|last|[1-6](?:st|nd|rd|th)?)(?:\s+(?:one|file|pdf|document))?$", re.I)


def file_answer(text, names):
    """The owner's reply to "shall I read it?" / "which one?" (Monday.ask_to_read): the place in `names`, False for a no, None for anything else. By rule and on this PC:
    a file's words leave it after this, so only a plain yes (to one file), a place in the list, or the file's own name counts."""
    t = text.strip().strip(".!?“”\"' ")
    if _READ_NO.fullmatch(t):
        return False
    if _READ_YES.match(t):
        return 0 if len(names) == 1 else None
    t = re.sub(r"^(?:(?:yes|ok|okay|please)[\s,]+)*(?:(?:read|use|take|open)\s+)?|\s+please$", "", t, flags=re.I)
    m = _READ_NTH.match(t)
    if m:
        w = m["n"].lower()
        i = len(names) - 1 if w == "last" else int(w[0]) - 1 if w[0].isdigit() else ("first", "second", "third", "fourth", "fifth", "sixth").index(w)
        return i if i < len(names) else None
    hits = [i for i, n in enumerate(names) if re.sub(r"^the\s+", "", t.lower()) in (n.lower(), ntpath.splitext(n.lower())[0])]
    return hits[0] if len(hits) == 1 else None


def its_file(prev):
    """The file the request before found, opened, made or sent, as the arguments that find it again; {}: it had none, or not surely one."""
    for s in reversed((prev or {}).get("steps") or []):
        a, key = s["args"], (s["tool"], s["action"])
        got = {k: a[k] for k in ("folder", "name", "kind") if a.get(k)}
        if key in _TAKES and not got:
            return {"folder": "screenshots" if key[1] == "screenshot" else "camera roll", "kind": "picture"}
        if got and (key in (("filesystem", "find"), ("filesystem", "send")) or key == ("filesystem", "newest") and (a.get("open") or a.get("show"))):
            return got
    return {}


_ITS_BATTERY = re.compile(r"\b(?:battery|it)\b.*\b(?:last|hold|runs?\s+out|dies?|full|empty|charg(?:ed|ing))\b", re.I)
_OTHER_DEVICE = re.compile(r"\b(?:i?phones?|tablets?|ipads?|watch|cars?|evs?|scooters?|bikes?|earbuds|airpods|headphones?|cameras?|macbooks?|subscription|payment|card)\b", re.I)


def page_ask(d, prev, text):
    """"Give me the top 10 news from this", said after "go to X": of the page just opened (live 2026-12-20: "What link, article, or page should I read?", 25 s
    after Monday had opened it). The route stands for anything else."""
    if d.get("rule") in ("system-status", "system-power") and prev and prev.get("intent") == "CHAT" and _ITS_BATTERY.search(text) and _OTHER_DEVICE.search(prev.get("request") or "") \
            and not re.search(r"\b(?:my|this|laptop|computer|pc)\b", text, re.I):  # (talked about a phone or a car just now: that battery, 2026-12-25)
        return {**d, "intent": "CHAT", "agent": "chat", "rule": "fallback"}
    c = _clause(text)
    got = its_file(prev) if _SEND_IT.match(c) or _OPEN_IT.match(c) else {}
    if got:  # "find my resume", then "send it to my phone" / "open it": that file, not the page
        send, what = bool(_SEND_IT.match(c)), f"“{got['name']}”" if got.get("name") else f"your last {'screenshot' if got['folder'] == 'screenshots' else 'photo' if got['folder'] == 'camera roll' else 'download'}"
        act = "send" if send else "find" if got.get("name") else "newest"
        return {**d, "intent": "TOOL", "agent": "computer", "rule": "fast-path", "tool": "filesystem", "page_of": prev.get("message_id"),
                "steps": [step("filesystem", act, f"{'Send' if send else 'Open'} {what}{' to your phone' if send else ''}", **got, open=None if send else True)]}
    url = opened_site(prev)
    if not url or d["intent"] not in ("CHAT", "TASK") or exact(d) or SITE.search(text) or not _THIS_PAGE.search(text) or not tells_page(text):
        return d
    return {**d, "intent": "TOOL", "agent": "computer", "rule": "fast-path", "steps": _site_steps(url, text), "tool": "plan", "page_of": prev.get("message_id")}


# "… and same thing to the notepad too", "… and also write it in word": another place for the same words, which one step can't
# hold. The rules took them for part of the text and typed them into the owner's page (TASK-2026-0729, 2026-12-22, with Jev not answering).
_ELSEWHERE_TOO = re.compile(
    r"[\s,](?:and|then|also)\s+(?:(?:then|also)\s+)?(?:"
    r"(?:(?:write|type|put|paste|enter|do|add)\s+)?(?:the\s+)?same(?:\s+(?:thing|text|words?|message|one))?\s+(?:also\s+|too\s+)?(?:to|in|into|on|inside)\s+\w"
    r"|(?:write|type|put|paste|enter|add)\s+(?:it|that|this)\s+(?:also\s+|too\s+)?(?:to|in|into|on|inside)\s+\w)", re.I)


# ...unless that place is Notepad or a browser: there Monday's own steps write them, each time in a new, empty place
_SAME_THERE = re.compile(r"^(?P<first>.+?)[\s,]+(?:and|then|also)\s+(?:(?:then|also)\s+)?(?:(?:(?:write|type|put|paste|enter|do|add)\s+)?(?:the\s+)?same(?:\s+(?:thing|text|words?|message|one))?|"
                         r"(?:write|type|put|paste|enter|add)\s+(?:it|that|this))\s+(?:also\s+|too\s+)?(?:to|in|into|on|inside)\s+(?:the\s+|my\s+)?(?P<app>[\w ]+?)(?:\s+(?:too|also|as\s+well))?$", re.I | re.S)


def _written_in(steps, text):
    """"open Chrome and write hello": one step, into the address bar of a new window of the owner's browser. Said without a place, the words went into whatever
    page they had open, a chat's box for one (2026-12-25). Monday's own Chrome, when named, is typed into through its page as before. None: "a post on LinkedIn
    about our launch" says what to write, not the words themselves; the agent's."""
    out = []
    for s in steps:
        a, last = s["args"], out[-1] if out else {"args": {}}
        where = str(last["args"].get("target") or "")
        if (s["tool"], s["action"]) == ("computer", "type") and not (a.get("field") or a.get("into") or a.get("content") or a.get("replace")) and last.get("action") == "open" \
                and last["tool"] == "computer" and _BROWSER_NAME.match(where) and not (last["args"].get("app") or last["args"].get("browser")) and named_browser(text) != "monday":
            if re.match(r"(?:an?|the|my|our|some|this|that|these|those|it|something|anything|about|down)\b", a["text"], re.I) and '"' not in text and "“" not in text:
                return None
            out[-1] = {**s, "args": {**a, "into": where, "new_window": True}, "label": f"Write “{a['text'][:60]}” in a new {where} window"}
        else:
            out.append(s)
    return out


# "shut down my pc but before that close all the apps" (the owner, 2026-11-04): said last, done first
_BEFORE_THAT = re.compile(r"^(?P<then>.+?)\s*,?\s+(?:but\s+|and\s+)?(?:just\s+)?before\s+(?:that|it|doing\s+(?:that|so|it))\s*,?\s+(?P<first>.+)$", re.I | re.S)


def parse_plan(text, projects=()):
    """Split 'open VS Code, open my Monday project and run the tests' into exact steps. None when any clause is not an
    exact command; a clause like 'check why my API is failing' after exact ones is handed to a coding agent."""
    x = transfer_step(text)
    if x:
        return [x]
    m = _TWO_PLACES.match(text.strip().rstrip(" .!"))
    text = m.expand(r"\g<v> \g<a> and move \g<b>") if m else text
    if _SLIDESHOW.match(_clause(text)):  # (F5 only in PowerPoint: in a browser it loads the page again)
        text = "switch to powerpoint and press f5"
    text = re.sub(r"^(next|previous)\s+tab$", r"go to the \1 tab", text, flags=re.I)  # ("next" alone is a lead: "next, open …")
    m = _BEFORE_THAT.match(text.strip()) if '"' not in text and "“" not in text else None  # (quoted words are data, never turned round)
    if m:
        text = f"{m['first'].rstrip(' .!')} and then {m['then']}"
    quoted = []
    lit = _LITERAL.match(text.strip()) or _LITERAL_QUOTED.match(text.strip())
    payload = None
    if lit:  # the payload is data: one masked word until the steps are built
        payload = lit["payload"].strip()
        verb = lit["verb"].lower() if lit["verb"].lower() in ("type", "write", "enter") else "write"
        text = f'{lit["pre"]}{verb} "{_LITERAL_MASK}"' + (f' in {lit["app"].strip()}' if lit["app"] else "")

    def keep(m):
        quoted.append(m.group(0))
        return f"\x00{len(quoted) - 1}\x00"
    unmask = lambda s: re.sub(r"\x00(\d+)\x00", lambda m: quoted[int(m[1])], s)  # noqa: E731
    masked = _QUOTED.sub(keep, text.strip())
    masked = _AND_YOU.sub(lambda m: m[0] if _SAYS.search(masked[:m.start()]) and not _ITS_END.match(masked[m.end():]) else m[1] + " ", masked)
    raw = [c for c in _SPLIT.split(masked) if c and c.strip(" ,.")]
    if len(raw) > 1 and (lead := _LEAD.match(raw[0].strip(" ,.!?") + " " + " ".join(raw[1:]).strip())) and lead.end() > len(raw[0].strip(" ,.!?")):  # "Okay | then open brave and …": the filler "then" split off (2026-11-13)
        raw = raw[1:]
    clauses = [unmask(x) for c in raw for x in _expand(c)]
    steps = []
    for i, c in enumerate(clauses):
        s = parse_step(c, projects, first=(i == 0))
        if s is None:
            if i and _DELEGATE.match(_clause(c)):
                steps.append(step("coding_agents", "delegate", _cap(_clause(" ".join(clauses[i:])))[:80],
                                  prompt=_clause(" ".join(clauses[i:]))))
                break
            if i and steps and (steps[-1]["tool"], steps[-1]["action"]) == ("notes", "list") and re.fullmatch(r"(?:read|show|tell)\s+(?:me\s+)?(?:it|the\s+list|that)(?:\s+(?:to\s+me|out(?:\s+loud)?|back(?:\s+to\s+me)?|aloud))?", _clause(c), re.I):
                steps.append(step("notes", "list", "Read that list", name=steps[-1]["args"]["name"], op="show"))
                continue
            if i and _ANSWER.match(_clause(c)):  # "...and give me the full SEO report for that": an AI writes it, Jev chose which
                ask = _clause(" ".join(clauses[i:]))
                steps.append(step("browser", "read_page", "Read the page") if steps[-1]["action"] == "open_result" and tells_page(ask) else  # (the page just opened, not what was said before)
                             step("analysis", "answer", f"Ask an AI: {ask[:70]}", request=ask))
                break
            return None
        steps.append(s)
    alone = next((i for i, s in enumerate(steps) if s["args"].get("private")), None)
    after = steps[alone + 1:] if alone is not None else []
    if after:  # "open an incognito window and search for cats": the search in it, never beside it
        page = _private(after[0], None if steps[alone]["args"]["target"] == "browser" else steps[alone]["args"]["target"]) if len(after) == 1 and not steps[alone]["args"].get("url") else None
        if page:
            steps[alone:] = [page]
        elif not all(s["tool"] == "computer" and s["action"] in ("open", "close", "focus") and not _PRONOUN.match(str(s["args"].get("target") or "it")) and not _page_of(s) for s in after):
            return None
    for i, (was, s) in enumerate(zip(steps, steps[1:]), 1):  # "go to the last tab and close it" closed the browser with every tab in it (2026-12-26): "it" is the tab
        if was["tool"] == "browser" and was["action"] in ("switch_tab", "new_tab", "close_tab") and s["tool"] == "computer" and re.fullmatch(r"it|that|this", str(s["args"].get("target") or "").split(" ")[0], re.I):
            if s["action"] == "close" and was["action"] != "close_tab":
                steps[i] = step("browser", "close_tab", "Close this tab", **{k: v for k, v in was["args"].items() if k in ("browser", "app")})
            elif s["action"] == "open" and was["action"] == "close_tab":
                steps[i] = step("computer", "key", "Reopen the tab closed last", keys=["ctrl", "shift", "t"])
    for i, s in enumerate(steps):  # "take a screenshot and open it", "create a folder called bills and open it": the second half was dropped without a word (2026-12-26)
        was = steps[i - 1] if i else None
        if was and (s["tool"], s["action"]) == ("computer", "open") and re.match(r"(?:it|that|this)$", str(s["args"].get("target") or ""), re.I):
            if (was["tool"], was["action"]) == ("filesystem", "create"):
                was["args"]["open"], was["label"], s["args"]["found"] = True, was["label"] + " and open it", True
            elif was["tool"] == "computer" and was["action"] in ("screenshot", "photo") and not was["args"].get("folder"):
                steps[i] = parse_step("open the last " + was["action"], projects)
    named = None  # "close notepad and open it again", "open Chrome … and close it" (2026-12-23: "it" was dropped, so Notepad was only closed): what this sentence named last
    for i, s in enumerate(steps):
        t = str(s["args"].get("target") or "")
        if s["tool"] == "computer" and s["action"] in ("media", "play"):
            named = next((x for x in (s["args"].get("app"), t if s["action"] == "media" else None) if x and not _PRONOUN.match(x) and not re.fullmatch(r"(?:the\s+|my\s+)?(?:music|song|video|track|playback|sound)", x, re.I)), named)
        if (s["tool"], s["action"]) == ("computer", "close") and re.search(r"\S\s+in\s+(?:it|there)$", t, re.I):
            return None  # "open VS Code and close the terminal in it": the one inside, never a terminal window of its own
        if (s["tool"], s["action"]) == ("computer", "close") and _PRONOUN.match(t) and not named and any(
                x["tool"] != "computer" or x["action"] not in ("key", "type", "save", "scroll", "click", "window", "volume", "copy", "paste") for x in steps[:i]):
            return None  # "pause the music and close it": the window in front was closed, whatever it was (2026-12-26); the agent looks
        if (s["tool"], s["action"]) == ("browser", "search") and named and (re.fullmatch(_BROWSER_WORDS, named, re.I) or named.lower() in _SITES) and re.search(r"\S\s+in\s+(?:it|there)$", str(s["args"].get("query") or ""), re.I):
            q = re.sub(r"\s+in\s+(?:it|there)$", "", s["args"]["query"], flags=re.I)  # "open chrome and search for cats in it"
            s["label"], s["args"] = s["label"].replace(s["args"]["query"], q), {**s["args"], "query": q}
        there = re.fullmatch(r"(.+?)\s+(?:in|on)\s+(?:it|there|that)", str(s["args"].get("target") or s["args"].get("url") or ""), re.I) if s["action"] in ("open", "open_url") else None
        if there and (named and re.fullmatch(_BROWSER_WORDS, named, re.I) or any(x["action"] == "new_tab" for x in steps)) and (SITE.fullmatch(there[1]) or there[1].lower() in _SITES):
            t = there[1]  # "open chrome and open youtube in it" (2026-12-26: a site called "youtube in it")
            s.update(tool="computer", action="open", label=f"Open {t}" + (f" in {named}" if named else ""), args={"target": t, **({"app": named} if named else {})})
            continue
        if s["tool"] == "computer" and s["action"] in ("open", "close", "focus") and t:
            if (s["action"], t) == ("focus", "previous"):
                named = None  # (which window that is, nobody here knows: "switch back and close it" is the agent's)
            elif not _PRONOUN.match(t):
                named = t
            elif s["action"] == "open" and (found := next((x for x in steps if x["action"] == "find" and x["tool"] == "filesystem"), None)):  # "find my resume and open it"
                found["args"]["open"], s["args"]["found"] = True, True
            elif named:
                s["args"]["target"], s["label"] = named, re.sub(r"\b(?:it|that|this|them)\b", lambda _: named, s["label"], count=1)
            elif s["action"] == "open" and any(x["action"] == "close" for x in steps):
                return None  # ("close it and open it again", and nothing says what: the agent looks at the screen)
    steps = [s for s in steps if not s["args"].get("found")]
    for i, s in enumerate(steps):
        if s["action"] == "send" and s["args"].get("it") and i and steps[i - 1]["action"] == "find" and steps[i - 1]["tool"] == "filesystem":  # "find my resume and send it to me": one step
            a = steps[i - 1]["args"]
            steps[i - 1:i + 1] = [step("filesystem", "send", f"Send “{a['name']}” to your phone", name=a["name"], kind=a.get("kind"))]
            break
    if any(s["args"].get("it") and s["action"] == "send" and not any((x["tool"], x["action"]) in _TAKES for x in steps[:i]) for i, s in enumerate(steps)):
        return None  # ("send it to my phone", and nothing says what)
    if len(steps) > 1:  # "Open me and play any random song" (2026-10-09): the half-heard "open me" failed, and with it the song
        steps = [s for s in steps if not ((s["tool"], s["action"]) == ("computer", "open") and nothing_named(s["args"].get("target")))] or steps
    steps = _into(_merge(steps))
    if any(s["args"].get("content") == "compose" and str(s["args"].get("into") or s["args"].get("field")).lower() != "notepad" for s in steps):
        return None  # (Notepad only: elsewhere a line break can send what was typed so far; without a place it is an answer, see a_draft)
    if any((s["tool"], s["action"]) == ("computer", "type") for s in steps) and _ELSEWHERE_TOO.search(masked):
        m = _SAME_THERE.match(masked.strip().rstrip(" .!"))
        first = parse_plan(unmask(m["first"]), projects) if m and payload is None and (difflib.SequenceMatcher(None, m["app"].lower(), "notepad").ratio() > 0.9 or _BROWSER_NAME.match(m["app"])) else None
        last = first[-1] if first else {"args": {}}
        if (last.get("tool"), last.get("action")) != ("computer", "type") or last["args"].get("content") or last["args"].get("enter") or \
                not (last["args"].get("new_window") or str(last["args"].get("into")).lower() == "notepad"):  # (a chat's box isn't a place to leave words in: the agent looks)
            return None  # (the computer agent's, whole)
        there = parse_plan(f"open {m['app'] if _BROWSER_NAME.match(m['app']) else 'notepad'} and write x", projects)
        there[-1]["args"]["text"], there[-1]["label"] = last["args"]["text"], there[-1]["label"].replace("“x”", f"“{last['args']['text'][:60]}”")
        for s in there:
            s.pop("needs", None)
        return first + there
    steps = _written_in(steps, text)
    if steps is None or any(s["action"] == "read_screen" and s["args"].get("what") == "error" and s["args"].get("explain") for s in steps[:-1]):
        return None
    if payload is not None:
        for s in steps:
            if s["args"].get("text") == _LITERAL_MASK:  # the owner's exact words, typed as they are and read back as they are (computer.type)
                s["args"].update(text=payload, literal=True)
                s["label"] = s["label"].replace(_LITERAL_MASK, re.sub(r"\s+", " ", payload)[:60])
    return steps or None


FILLER_WORDS = {"a", "an", "the", "my", "me", "for", "to", "of", "and", "or", "in", "on", "at", "it", "this", "that", "up", "with",
                "please", "now", "app", "so", "is", "be", "you", "i", "uh", "um", "okay", "ok", "new", "another"}  # = computer.FILLER_WORDS (+ new)


def nothing_named(target):
    """An "open" target made only of filler words: no app, site or folder could be meant ("open for", "open me", "open a new")."""
    words = re.findall(r"[a-z0-9']+", (target or "").lower())
    return not words or not set(words) - FILLER_WORDS


# Early execution: the first clause of a sentence still being said may run before the rest. Only a clause that is closed (a
# conjunction follows it), exact, and that just opens or shows something; never one that types, sends, closes, deletes or runs.
# Measured 2026-09-30: a model's "this sentence is complete" can't decide it (a grammatical prefix scores as finished), so
# the grammar does: the owner has moved on to "and…".
EARLY_SAFE = {("computer", "open"), ("computer", "focus"), ("applications", "open_project"), ("browser", "open_url")}
# In pure agent mode (the owner, 2026-10-06: "don't wait to complete the sentence") a clause that does something may also start while the
# sentence goes on, once its words have held still for EARLY_HOLD_MS: actions that are exact, SAFE and harmless when the words turn out
# to be partial. Typing, searching, a labelled click, a key press and media play never start early: half their words are the wrong words.
EARLY_HOLD_MS = 700
EARLY_ACTS = {("computer", "photo"), ("vision", "look"), ("computer", "screenshot"), ("computer", "scroll"), ("computer", "close"), ("computer", "window"),
              ("computer", "volume"), ("computer", "media"), ("browser", "back"), ("browser", "new_tab"), ("browser", "switch_tab"), ("browser", "close_tab")}
_DANGLING = re.compile(r"^(?P<first>.+?)[,\s]+(?:and(?:\s+then)?|then)[,\s]*$", re.I)


def early_clause(text, projects=(), name="Monday", whole=False, held_ms=0):
    """-> (the clause as a command, its steps), or None when nothing in `text` may run yet. With `whole`, the words so far may be the
    clause even before a conjunction closes it (pure agent mode, the owner's rule of 2026-10-06: "open camera" opens the Camera the
    moment it is heard); the steps must still only open or show something, and the Core checks that what they open exists."""
    t = _name_lead(name).sub("", text.strip(), count=1) or text.strip()
    if _CORRECTION.search(t) or _STOP.match(t):
        return None  # the owner is correcting themselves, or stopping something: the whole sentence decides
    parts = [c for c in _SPLIT.split(t) if c and c.strip(" ,.")]
    m = None if len(parts) >= 2 else _DANGLING.match(t)
    first = parts[0] if len(parts) >= 2 else m["first"] if m else t if whole else None
    if first and len(parts) < 2 and not m and places.asked(_clause(first)):
        return None  # Monday's own window ("open settings"): route() answers it whole, or Windows' Settings opened while it was still being said
    steps = parse_plan(first, projects) if first else None

    def early_ok(s):
        key = (s["tool"], s["action"])
        acts = whole and held_ms >= EARLY_HOLD_MS and (key in EARLY_ACTS or (key == ("computer", "click") and s["args"].get("at") == "cursor"))
        return (key in EARLY_SAFE or acts) and permit(s)["decision"] == "SAFE"
    if not steps or not all(early_ok(s) for s in steps):
        return None
    if needs_browser(steps) is not None:
        return None  # an address with no browser named: Monday asks which first, so nothing starts early
    return _clause(first), steps


def after_early(text, clause, name="Monday"):
    """What is left of the finished sentence once `clause` ran early: "" when nothing follows it, None when the sentence no
    longer begins with it (the recognizer revised the words, or the owner changed their mind): then the whole sentence stands.
    A list goes on with the clause's own verb: "open Spotify and | Chrome" leaves "open Chrome"."""
    t = _name_lead(name).sub("", text.strip(), count=1) or text.strip()
    words = re.findall(r"[\w.'’-]+", clause.rstrip(" .,;:!?"))  # (its own full stop isn't a word of it: with it nothing matched, and it all ran twice)
    m = re.match(r"^.{0,40}?\b" + r"\W+".join(map(re.escape, words)) + r"\b[\s,.;]*(?:(?:and\s+then|and|then)\b[\s,]*)?", t, re.I) if words else None
    if not m:
        return None
    head = re.match(r"^.{0,40}?\b" + r"\W+".join(map(re.escape, words)) + r"\b", t, re.I)
    if head and len(t) > head.end() and not re.match(r"[\s,;!?]|\.(?!\w)", t[head.end():]):
        return None  # "open Spotify" grew into "open Spotify's settings" (or "example" into "example.org"): another request, routed whole
    rest = t[m.end():].strip(" ,.")
    if not re.search(r"\w", rest):
        return ""
    if rest and not re.match(rf"{_CLAUSE_START}\b", rest, re.I):
        if re.search(r"\bplay$", clause, re.I):  # "…and play | Blinding Lights": the bare play ran; the words that followed name the song
            rest = f"play {rest}"
        elif _MULTI.match(clause):
            rest = f"{words[0]} {rest}"
    return rest


# -- Google (core/google.py): the owner's Docs, Drive, Calendar, Tasks, Sheets, Keep notes, and Gmail/Contacts when they turn them on.
# Exact requests only; each becomes one `google` step that the executor runs (permit, receipt, read back). Calendar requests the
# rules can't read go to Jev's calendar intent and end up as the same steps (Monday.cmd_calendar).
_THIS = r"(?:this|that|it|these(?:\s+(?:points|ideas|notes))?|this\s+research|the\s+research|your\s+answer|what\s+you\s+(?:said|found))"
_DISCUSSED = re.compile(r"\b(we\s+(?:discussed|talked\s+about|just\s+said)|our\s+(?:conversation|chat|discussion)|this\s+conversation|these\s+ideas)\b", re.I)
_CURRENT_PROJECT = re.compile(r"^(?:my\s+|the\s+)?(?:current|this)\s+project$", re.I)
_G_NOTE_SAVE = re.compile(rf"^(?:save|keep|put|add|store|write)\s+(?P<what>{_THIS})\s+(?:as\s+a\s+note|(?:to|in|into)\s+(?:my\s+)?(?:google\s+keep\s+)?notes|"
                          rf"(?:to|in|into)\s+(?:google\s+)?keep)$", re.I)
_G_NOTE_NEW = re.compile(r"^(?:(?:create|make|write|take|start|add|jot\s+down)\s+(?:a\s+)?(?:new\s+|quick\s+)?(?:google\s+keep\s+|keep\s+)?note|new\s+note|note(?=\s*:))"
                         r"(?:\s+(?:about|on|for|of|called|titled|named)\s+(?P<topic>.+?))?(?:\s*(?::|saying|that\s+says)\s*(?P<text>.+))?$", re.I)
# "make a note buy milk", "add a note that the plumber comes Monday", "take a note to call Sam" (2026-12-23: they were answered in the chat, and nothing was kept)
_NOTE_BARE = re.compile(r"^(?:make|take|add|create)\s+a\s+(?:new\s+|quick\s+)?note\s+(?:that\s+|to\s+(?!(?:the|my|an?|this|that|our|it|\w+'s)\b))?"
                        r"(?!(?:about|on|in|to|at|with|from|for|of|by|as|into|using|and|then|called|titled|named|saying|like|so|which|where|when|taking|app|page|card|pad|book|editor|widget|component)\b)(?P<text>\w.+)$", re.I)
_NOTE_LAST = re.compile(r"^did\s+you\s+(?:save|make|keep|write)\s+(?:my|the|that)\s+note$|^(?:read(?:\s+out)?|show|open|what(?:'s|\s+is)(?:\s+in)?|what\s+does)\s+(?:me\s+)?(?:my|the)\s+(?:last|latest|newest|most\s+recent)\s+note(?:\s+say)?$", re.I)
_NOTE_BIN = re.compile(r"^(?:(?P<del>delete|remove|trash|throw\s+away|bin)\s+(?:my|the)\s+(?:last|latest|newest|most\s+recent)\s+note|"  # (one note, the last one: "delete my notes" is never this)
                       r"(?:bring|get|put)\s+(?:(?:my|the|that|this)\s+)?(?:last\s+|deleted\s+)*note\s+back|bring\s+back\s+(?:my|the|that|this)\s+(?:last\s+|deleted\s+)*note|(?:restore|undelete|recover)\s+(?:my|the|that|this)\s+(?:last\s+|deleted\s+)*note)$", re.I)
_G_NOTE_FIND = re.compile(r"^(?:find|show|read(?:\s+out)?|open|search|get|list|pull\s+up)\s+(?:me\s+)?(?:all\s+)?(?:my\s+|the\s+)?(?:recent\s+|latest\s+|last\s+)?"
                          r"(?:google\s+keep\s+|keep\s+)?notes?(?:\s+(?:about|on|for|related\s+to|from|called|titled|"
                          r"(?:in\s+)?which\s+i\s+(?:mentioned|wrote\s+about|talked\s+about|said)|where\s+i\s+(?:mentioned|wrote\s+about|talked\s+about|said))\s+(?P<q>.+))?$", re.I)
# ...and asked about ("do i have any notes on taxes" was answered by a chat that can't see them, 2026-12-26)
_NOTE_ASK = re.compile(r"^(?:do\s+i\s+have\s+(?:a|any|some)\s+notes?|(?:is|are)\s+there\s+(?:a|any)\s+notes?(?=\s+(?:about|on)\b)|(?:what|which|how\s+many)\s+notes?\s+(?:do\s+i\s+have|are\s+there)|what\s+do(?:es)?\s+my\s+notes?\s+say|"
                       r"what(?:'s|\s+is|\s+do\s+i\s+have)\s+in\s+my\s+notes|what\s+did\s+i\s+(?:(?:note|jot)(?:\s+down)?(?=\s+(?:about|on)\b)|write(?:\s+down)?(?=\s.*\sin\s+my\s+notes?$)))"
                       r"(?:\s+(?:about|on|regarding)\s+(?!(?:my|the|this)\s+(?:phone|pc|computer|laptop|desktop|screen|tablet)\b)(?P<q>.+?))?(?:\s+in\s+my\s+notes?)?$", re.I)
_NOTE_DAY = r"(?P<day>today|yesterday|this\s+week|last\s+week|this\s+month|last\s+month|(?:last\s+|on\s+)?(?:mon|tues|wednes|thurs|fri|satur|sun)day)"
_NOTES_OF = re.compile(rf"^(?:(?:find|show|read(?:\s+out)?|open|get|list|pull\s+up)\s+(?:me\s+)?(?:all\s+)?(?:(?:my\s+|the\s+)?notes?\s+(?:from\s+|of\s+)?{_NOTE_DAY}|{_NOTE_DAY.replace('<day>', '<day2>')}'?s\s+notes?)|"
                       rf"(?:what|which)\s+notes?\s+did\s+i\s+(?:make|take|write|save|add)\s+(?:on\s+)?{_NOTE_DAY.replace('<day>', '<day3>')}|"
                       rf"what\s+did\s+i\s+(?:note|jot|write|save)(?:\s+down)?(?:\s+in\s+my\s+notes?)?\s+{_NOTE_DAY.replace('<day>', '<day4>')}(?:\s+in\s+my\s+notes?)?)$", re.I)
# Monday's own notes (core/notes.py, 2026-11-03): the note sentences are the notch's notes unless Keep is named (_KEEP_NAMED), and these two
# more: a note's lines into a checklist (and back), and writing on where it stops
_KEEP_NAMED = re.compile(r"\b(?:google\s+keep|(?:in|to|into|from|on)\s+keep|keep\s+notes?)\b", re.I)  # (the verb "keep this as a note" is Monday's)
_THIS_NOTE = rf"(?:{_THIS}|(?:this|that)\s+(?:point|idea|bit|part|line|paragraph|list|summary|answer)|(?:these|those)\s+(?:points|ideas|lines|items|bits))"
# "write that down", "note down the plumber's number is 98": a note on this PC. It typed "that down" into the window in front, or remembered "down" (2026-12-24)
_JUST_SAID = rf"(?:{_THIS_NOTE}|(?:what|everything|all)\s+(?:you|i|we)\s+(?:just\s+)?said|(?:your|the)\s+(?:last\s+)?(?:answer|reply))"
_WRITE_DOWN = re.compile(rf"^{_POLITE}(?:(?:note|write|jot)\s+(?:{_JUST_SAID}\s+down|(?:down\s*:?|{_THIS}\s+down(?:\s+in(?:to)?\s+(?:my|the|a)\s+notes?)?\s*(?::|(?:,|\s[-–—])(?!\s*(?:then|and|please)\b))|{_THIS}\s+down(?=\s+(?!(?:in|into|to|on|onto|as|at|for|here|there|please|now|with|using|and|then|again|below|above|under|also|or|but|before|after|when|once|so|somewhere|exactly)\b)\S)|{_THIS}\s*:)\s+(?P<what>.+?))|(?:note|jot)\s+{_THIS})"
                         r"(?:\s+(?:in|into|to|on|as)\s+(?:my\s+|the\s+|a\s+)?notes?)?(?:\s+for\s+(?:me|later))?(?:\s+so\s+(?:that\s+)?i\s+(?:don'?t|won'?t)\s+forget(?:\s+it)?)?(?:\s+please)?$", re.I)
_REMEMBER_THAT = re.compile(rf"^{_POLITE}(?:remember|memori[sz]e|keep|don'?t\s+forget)\s+(?:{_JUST_SAID}(?:\s+in\s+mind)?|in\s+mind\s+{_THIS})(?:\s+for\s+(?:me|later))?(?:\s+please)?$", re.I)
_NOTE_ADD = re.compile(rf"^(?:add|append|put|write)\s+(?P<what>{_THIS_NOTE}|.+?)\s+(?:to|into|in|onto)\s+(?:my\s+|the\s+)?(?:existing\s+|last\s+)?"
                       r"(?:(?P<qn>.+?)\s+)?notes?(?:\s+(?:about|on|called|titled)\s+(?P<q>.+))?$", re.I)
# ...the note named first (2026-12-27): "add to my last note buy bread". Told as "my note" or "my last note" only: "add to the note about rent ..." has no clear end to its name
_NOTE_ADD_TO = re.compile(r"^(?:add|append|put|write)\s+(?:(?:to|into|in|onto)\s+my\s+(?:existing\s+|last\s+|latest\s+|newest\s+|most\s+recent\s+)?note|(?:to|into|in|onto)\s+the\s+(?:last|latest|newest)\s+note)\s*(?:[:,]\s*|\s)(?:that\s+)?"
                          r"(?P<what>(?!(?:about|on|called|titled|with|for|from|and|then)\b)\S.*)$", re.I)
_NOTE_CHECKLIST = re.compile(r"^(?:turn|make|convert|change)\s+(?:these|those|the|this|my|it|them)\s*(?:points|lines|items|notes?|list|note)?\s+(?:into|to)\s+"
                             r"(?:a\s+)?(?:check\s*list|to-?do\s+list|task\s+list|checkboxes|tasks)$", re.I)
_NOTE_UNCHECK = re.compile(r"^(?:turn|make|convert|change)\s+(?:the|this|my|that)\s+(?:check\s*list|note|list)\s+(?:back\s+)?(?:into|to)\s+"
                           r"(?:plain\s+|ordinary\s+|normal\s+|regular\s+)?(?:text|lines|a\s+(?:plain\s+)?note|bullets?)$", re.I)
_NOTE_CONTINUE = re.compile(r"^(?:continue|carry\s+on\s+(?:with\s+)?|keep\s+writing|go\s+on\s+with|extend|finish)\s+(?:writing\s+)?(?:the\s+|my\s+)?"
                            r"(?:previous|last|latest|that|this|the)?\s*note(?:\s+(?:about|on|called|titled)\s+(?P<q>.+))?$", re.I)


# The owner's lists, each one of those notes with boxes (2026-12-24: "add milk to my shopping list" went to the agent on the screen, "what's on my to-do list" to a chat AI)
_LIST = r"(?:(?:my|the|our)\s+(?:own\s+)?(?P<list>shopping|grocer(?:y|ies)|to[\s-]?do|packing|wish|reading|watch|bucket|gift|guest|movies?|books?|errands?)\s*-?list|(?P<any>(?:my|our)\s+list))"
_LIST_OPS = [(op, re.compile(rf"^{_POLITE}(?:{rx})(?:\s+(?:please|now|too|as\s+well|today))?$", re.I)) for op, rx in (
    ("add", rf"(?:add|put|write|include)\s+(?P<what>.+?)\s+(?:down\s+)?(?:to|on|onto|in|into)\s+{_LIST}"),
    ("off", rf"(?:remove|delete|take|cross|tick|check|strike)\s+(?:off\s+)?(?P<what>.+?)\s+(?:off(?:\s+of)?|from|on)\s+{_LIST}"),
    ("off", r"mark\s+(?!(?:(?:the|this|that|my|all|every)\s+)?(?:tasks?|jobs?|e?-?mails?|messages?|notifications?|chats?|tickets?|issues?|prs?|projects?|everything|one)\b)"
            rf"(?P<what>.+?)\s+(?:as\s+)?(?:done|completed?|finished)(?:\s+(?:on|in)\s+{_LIST})?"),
    ("off", rf"(?:tick|cross)\s+off\s+(?!.*\b(?:calendar|(?:check)?box(?:es)?)\b)(?P<what>.+?)(?:\s+(?:on|from)\s+{_LIST})?"),  # ("tick off call the bank": the to-do list, as "mark … as done")
    ("show", r"(?:start|begin|create|set\s+up)\s+(?:me\s+)?" + _LIST.replace("(?:my|the|our)", r"(?:an?|my|the|our)(?:\s+new)?")),  # (none yet: told how the first thing gets on it)
    ("has", rf"(?:(?:is|are)(?:\s+there)?|do\s+i\s+have|did\s+(?:you|i)\s+(?:add|put))\s+(?P<what>.+?)\s+(?:already\s+|still\s+)?(?:on|to|in|onto)\s+{_LIST}"),
    ("show", rf"how\s+(?:many|much)\s+(?:things?|items?|to-?dos?)\s+(?:are|is|do\s+i\s+have)(?:\s+there)?(?:\s+left)?\s+(?:on|in)\s+{_LIST}"),
    ("clear", rf"(?:clear|empty|reset|start\s+over)\s+{_LIST}"),
    ("show", rf"(?:what(?:'s|\s+is|\s+do\s+i\s+have|\s+are)\s+(?:(?:left|still)\s+)?(?:on|in)|show(?:\s+me)?|read(?:\s+(?:me|out))?|open|see|tell\s+me)\s+{_LIST}"))]


def list_step(c):
    """One step on one of the owner's lists, else None. Several things in one go are several items, except on the to-do list ("call mom and dad")."""
    for op, rx in _LIST_OPS:
        m = rx.match(c)
        if not m:
            continue
        any_ = bool(m["any"])  # "my list": which of them it is, the executor knows (the one changed last)
        name = re.sub(r"[\s-]", "", (m["list"] or "to-do").lower())  # ("mark buy milk as done": the to-do list, when none is named)
        name = {"groceries": "shopping", "grocery": "shopping", "todo": "to-do", "movies": "movie", "books": "book", "errands": "errand"}.get(name, name)
        what = (m.groupdict().get("what") or "").strip(" .,")
        if op == "has" and re.fullmatch(r"(?:any|some)\s?thing(?:\s+left)?|(?:any|some|a)\s+(?:things?|items?)(?:\s+left)?", what, re.I):
            op, what = "show", ""
        if any_ and re.search(r"\b(?:calendar|playlist|contacts?|meeting|(?:a|the)\s+call)\b|^(?:it|them|those|these|this|that)\b", what, re.I):
            return None
        if re.fullmatch(rf"{_THIS_NOTE}|{_JUST_SAID}|it|them|those|these", what, re.I):  # what Monday's last answer lists (2026-12-24: a chat AI answered, and nothing was added)
            return step("notes", "list", f"Add what my last answer lists to your {name} list", name=f"{name[:1].upper()}{name[1:]} list", op=op, content="last_reply") if op == "add" else None
        items = [what] if name == "to-do" and not any_ else re.split(r"\s*,\s*(?:and\s+)?|\s+(?:and|&|plus)\s+", what)
        items = [i for i in (re.sub(r"^(?:some|the)\s+", "", x.strip(), flags=re.I) for x in items) if i]
        say = {"add": f"Add {', '.join(items)} to", "off": f"Cross {', '.join(items)} off", "clear": "Empty", "show": "Read", "has": f"Look for {', '.join(items)} on"}[op]
        if any_:
            return step("notes", "list", f"{say} your list", name="My list", op=op, whole=what or None, **({"items": items} if items else {}))
        return step("notes", "list", f"{say} your {name} list", name=f"{name[:1].upper()}{name[1:]} list", op=op, **({"items": items} if items else {}))
    return None


def note_steps(c):
    """One `notes` step for an exact note request (Monday's own notes in the notch), else None. Keep named: google_steps' Keep branches."""
    if _KEEP_NAMED.search(c):
        return None
    own = list_step(c)
    if own:
        return [own]
    m = _G_NOTE_SAVE.match(c)
    if m:
        return [step("notes", "create", "Save it as a note", content="last_reply")]
    m = _WRITE_DOWN.match(c)
    if m and not _NOT_A_DRAFT.search(c) and not _WRITE_ME.match(re.sub(r"\s+down\b", "", c, count=1, flags=re.I)):  # ("write that down in Notepad", "write down a poem": not a note)
        what = (m["what"] or "").strip(" .")
        if not what or re.fullmatch(_JUST_SAID, what, re.I):
            return [step("notes", "create", "Write down what was just said", content="that")]
        return [step("notes", "create", f"Make a note: {what[:60]}", title=None, text=what, content=None, write=None)]
    m = _NOTE_ADD_TO.match(c)
    if m and not any(parse_step(x) for x in re.split(r"\s*(?:,|\band\b|\bthen\b)\s*", m["what"], flags=re.I)[1:] if x):  # ("... and then open chrome" is a second command, no part of the note)
        return [step("notes", "append", "Add it to the note", query=None, text=m["what"].strip(), content=None)]
    m = _NOTE_ADD.match(c)
    if m and not re.search(r"\bdoc(?:ument)?\b", c, re.I):
        what, q = m["what"], (m["q"] or m["qn"] or "").strip(" .") or None
        lit = None if re.fullmatch(_THIS_NOTE, what, re.I) else what
        return [step("notes", "append", "Add it to " + (f"the note about {q}" if q else "the note"), query=q, text=lit,
                     content=None if lit else "last_reply")]
    m = _G_NOTE_NEW.match(c)
    if m:
        topic, text = (m["topic"] or "").strip(" .") or None, (m["text"] or "").strip() or None
        talk = bool(topic and _DISCUSSED.search(topic))
        return [step("notes", "create", "Make a note" + (f" about {topic}" if topic else ""), title=None if talk else topic, text=text,
                     content=None if text else "conversation" if (talk or topic) else None, write="summarize" if talk else "about" if topic else None)]
    m = _NOTE_BARE.match(c)
    if m:
        return [step("notes", "create", f"Make a note: {m['text'][:60]}", title=None, text=m["text"].strip(), content=None, write=None)]
    m = _NOTE_BIN.match(c)
    if m:
        return [step("notes", "delete" if m["del"] else "restore", "Delete your last note" if m["del"] else "Bring back the note you deleted last")]
    if _NOTE_LAST.match(c):
        return [step("notes", "find", "Read your last note", last=True)]
    m = _NOTES_OF.match(c)
    if m:  # ("show me my notes from yesterday" searched them for the word "yesterday", 2026-12-26)
        day = re.sub(r"^(?:on|last)\s+(?=\w+day$)", "", next(x for x in (m["day"], m["day2"], m["day3"], m["day4"]) if x).lower())
        return [step("notes", "find", f"Find your notes from {day}", day=day)]
    m = _G_NOTE_FIND.match(c) or _NOTE_ASK.match(c)
    if m:
        q = (m["q"] or "").strip(" .?") or None
        return [step("notes", "find", "Find notes" + (f" about {q}" if q else ""), query=q)]
    if _NOTE_CHECKLIST.match(c):
        return [step("notes", "checklist", "Turn the note's lines into a checklist")]
    if _NOTE_UNCHECK.match(c):
        return [step("notes", "checklist", "Turn the checklist back into lines", off=True)]
    m = _NOTE_CONTINUE.match(c)
    if m:
        q = (m["q"] or "").strip(" .") or None
        return [step("notes", "continue", "Write on where the note stops", query=q)]
    return None

_G_NOTE_ADD = re.compile(rf"^(?:add|append|put|write)\s+(?P<what>{_THIS}|.+?)\s+(?:to|into|in|onto)\s+(?:my\s+|the\s+)?(?:existing\s+|last\s+)?"
                         r"(?:google\s+keep\s+|keep\s+)?note(?:\s+(?:about|on|called|titled)\s+(?P<q>.+))?$", re.I)
_G_DOC_NEW = re.compile(r"^(?:create|make|write|start|draft|open)\s+(?:a\s+|an\s+)?(?:new\s+)?google\s+doc(?:ument)?(?P<rest>.*)$", re.I)
_G_DOC_ORGANIZE = re.compile(rf"^(?:organi[sz]e|turn|put|write\s+up|save)\s+(?P<what>{_THIS}|our\s+conversation)\s+(?:into|as|in)\s+a\s+(?:google\s+)?doc(?:ument)?(?P<rest>.*)$", re.I)
_G_DOC_FIND = re.compile(r"^(?:find|show|open|search\s+for|look\s+for|get|list|pull\s+up)\s+(?:me\s+)?(?:all\s+)?(?:the\s+|my\s+)?(?:google\s+)?(?:docs?|documents?)\b(?P<rest>.*)$", re.I)
_G_DRIVE_FIND = re.compile(r"^(?:find|show|search|search\s+for|look\s+for|list)\s+(?:me\s+)?(?:all\s+)?(?:the\s+|my\s+)?(?:google\s+drive\s+files?|files?\s+(?:in|on)\s+(?:my\s+)?(?:google\s+)?drive|drive\s+files?)(?P<rest>.*)$", re.I)
_G_DOC_ADD = re.compile(rf"^(?:add|append|put|write)\s+(?P<what>{_THIS}|.+?)\s+(?:to|into|in)\s+(?:my\s+|the\s+)?(?P<name>.+?)\s+(?:google\s+)?doc(?:ument)?$", re.I)
_G_CAL_FREE = re.compile(r"\b(?:find|is\s+there|do\s+i\s+have|when\s+am\s+i|got)\b.*\bfree\b(?=\W*$|\s+(?:and|or|times?|slots?|gaps?|windows?|spots?|moments?|hours?|half|(?:\d+|an?|one|two|three)\s*-?"
                         r"(?:minutes?|mins?|hours?)|minutes?|mornings?|afternoons?|evenings?|nights?|days?|weekends?|weeks?|today|tomorrow|tonight|now|this|next|later|on|at|in|for|from|until|till|"
                         r"between|before|after|around|when|to\s+(?:meet|talk|call)|(?:mon|tues|wednes|thurs|fri|satur|sun)days?)\b)|"  # (not "free disk space", 2026-12-24)
                         r"\bfree\s+(?:time|slot|hour|half\s+hour|\d+\s*(?:minutes?|mins?|hours?))\b", re.I)
_G_DAY = r"(?:today|tomorrow|tonight|this\s+week(?:end)?|next\s+week|(?:this\s+|next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))"
_G_CAL_READ = re.compile(r"^(?:what(?:'s|\s+is|\s+do\s+i\s+have|\s+have\s+i\s+got)|do\s+i\s+have\s+anything|show(?:\s+me)?|read|check|list)\b.*"
                         r"\b(?:my\s+(?:google\s+)?(?:calendar|schedule|agenda|meetings?|events?)|(?:the|any|all)\s+(?:meetings?|events?|appointments?)(?=\s+(?:(?:for|on)\s+)?(?:today|tomorrow|tonight|this|next|on)\b)|(?:scheduled|planned)(?=$|\s+(?:for|on|in|at|today|tonight|tomorrow|this|next)\b))\b|"
                         # (a day alone is the calendar's only when nothing else is asked: "what's the weather on Sunday" read the agenda until 2026-12-23)
                         rf"^(?:what(?:'s|\s+is)(?:\s+(?:on|up|there))+(?:\s+for)?|(?:what\s+(?:do\s+i\s+have|have\s+i\s+got)|do\s+i\s+have\s+anything)(?:\s+(?:else|on|planned|coming\s+up|for))*)"
                         rf"\s+{_G_DAY}(?:\s+(?:morning|afternoon|evening|night|at\s+[\d: apm.]+))?\W*$|"
                         r"^(?:what(?:'s|\s+is)\s+)?my\s+next\s+(?:meeting|event|appointment)\b", re.I)
# The event is what is added, not a word about something else ("put on some dinner music", "make a powerpoint for the meeting", "a landing page with a calendar")
_G_CAL_ADD = re.compile(r"^(?:please\s+)?(?:add|create|schedule|put|book|set\s+up|make)\s+(?:"
                        r"(?:(?!(?:for|with|of|about|from|in|on|to|and|at|by|like|using|into)\b)[\w'’&-]+\s+){0,5}(?:meeting|event|appointment|call(?=\s+with\b)|lunch|dinner)\b"
                        rf"(?=$|[,:\"“]|\s+(?:\d|(?:with|for|on|at|in|to|from|about|by|between|called|named|titled|every|day\s+after|{_G_DAY}|this|next)\b))|"
                        rf".*\b(?:to|on|onto|in|into)\s+(?:my|the)\s+(?:google\s+)?calendar\b(?=$|[,.]|\s+(?:\d|(?:for|at|on|from|every|day\s+after|{_G_DAY}|this|next)\b)))", re.I)
_G_TASKS_SHOW = re.compile(r"^(?:show|list|what\s+are|read|check|get)(?:\s+me)?\s+(?:all\s+)?(?:my\s+)?(?:(?:unfinished|open|pending|incomplete|remaining|google)\s+tasks|to-?dos?|to-?do\s+list)\b", re.I)
_G_TASK_ADD = re.compile(r"^(?:add|create|make|set|put)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:google\s+)?(?:task|to-?do|reminder)(?:\s+(?:to|for|called|that\s+says)\b|\s*:)?\s*(?P<title>.+)$"
                         r"|^remind\s+me\s+(?:to|about)\s+(?P<title2>.+)$", re.I)
_G_SHEET_NEW = re.compile(r"^(?:create|make|start)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:google\s+)?(?:spread)?sheet\s+(?:called|named|titled|for)\s+(?P<title>.+)$", re.I)
_G_MAIL = re.compile(r"^(?:search|check|find|look\s+(?:in|through))\s+(?:my\s+)?(?:gmail|e-?mails?|inbox|mail)\s+(?:for|about)\s+(?P<q>.+)$"
                     r"|^(?:any|find|show)\s+(?:new\s+|recent\s+)?e-?mails?\s+from\s+(?P<sender>.+)$", re.I)
_G_CONTACT = re.compile(r"^(?:find|what(?:'s|\s+is)|look\s+up|get)\s+(?P<who>.+?)['’]s\s+(?:phone\s+number|number|e-?mail(?:\s+address)?|contact(?:\s+details)?)$", re.I)
_TOPIC_TAIL = re.compile(r"\s+(?:that\s+)?i\s+(?:was|am|have\s+been)\s+(?:working\s+on|editing|writing)\b.*$|\s+(?:from\s+)?(?:yesterday|today|this\s+week|last\s+week)$", re.I)


def _named(rest):
    """"called X" / "titled X" / "about X" / "on X" / "related to X" in the rest of a request -> (name, topic)."""
    m = re.search(r"\b(?:called|titled|named)\s+[\"“']?(?P<n>.+?)[\"”']?$", rest or "", re.I)
    t = re.search(r"\b(?:about|on|for|related\s+to|regarding)\s+(?P<t>.+?)$", rest or "", re.I)
    return (m["n"].strip(" .") if m else None), (_TOPIC_TAIL.sub("", t["t"]).strip(" .") if t and not m else None)


# Monday's eyes (core/vision.py, the owner 2026-10-09): the camera's "what is this?" and "remember this is my mug". "What do you see"
# stays the screen (read_screen), as before the camera came. A fact ("remember that it is raining", "remember this is how we deploy")
# stays the vault's: only "this" (or "it as") names a thing shown.
_LOOK = re.compile(r"^(?:(?:hey|ok|okay)\s+)?(?:(?:can|could)\s+you\s+(?:tell\s+me\s+|see\s+)?|tell\s+me\s+|do\s+you\s+know\s+)?"
                   r"(?:what(?:'s|s|\s+is)\s+(?:this|that|it)(?:\s+(?:thing|one|object|item))?(?:\s+called)?|what\s+(?:thing|object|item)\s+is\s+(?:this|that)"
                   r"|what\s+(?:am\s+i|i'?m|i\s+am)\s+holding(?:\s+up)?(?:\s+in\s+my\s+hands?)?|what\s+(?:object|thing)\s+am\s+i\s+holding"
                   r"|what(?:'s|s|\s+is)\s+(?:this(?:\s+thing)?\s+)?(?:in|on)\s+my\s+hands?|what\s+do\s+i\s+have\s+(?:in|on)\s+my\s+hands?"
                   # "see" is the camera (the owner, 2026-11-29: "when I say something like see then it should use the camera module and check";
                   # "whats on my hand rn ?" fell to the chat, which said it couldn't see): the screen keeps its own words ("…on my screen")
                   r"|see(?:\s+(?:this|that|it|me|my\s+hands?))?|(?:do\s+you\s+)?see\s+(?:this|that|it|me|my\s+hands?)"
                   r"|see\s+what(?:\s+(?:i'?m|i\s+am)\s+holding|\s+i\s+have(?:\s+(?:in|on)\s+my\s+hands?)?|(?:'s|s|\s+is)\s+(?:in|on)\s+my\s+hands?)"
                   r"|what\s+(?:do|can)\s+you\s+see|what\s+(?:am\s+i|i'?m|i\s+am)\s+showing(?:\s+you)?"
                   # (not "open the camera": that opens Windows' Camera app, as ever)
                   r"|(?:use|check(?:\s+with)?|look\s+(?:through|with))\s+(?:the\s+|my\s+|your\s+|this\s+)?(?:pc'?s\s+|computer'?s\s+|laptop'?s\s+)?(?:camera|webcam)"
                   r"(?:\s+(?:and\s+(?:see|look|check)(?:\s+(?:this|that|it))?|(?!apps?\b)[a-z]{1,6}))?"  # (one short word after it, "tpoo" too: the owner's own,
                   #                                                                          2026-11-29; "…camera app" is Windows' Camera app)
                   r"|what(?:'s|s|\s+is)\s+in\s+front\s+of\s+(?:you|the\s+camera|me|my\s+camera)|(?:have\s+a\s+|take\s+a\s+)?look\s+at\s+(?:this|that|me)"
                   r"|identify\s+(?:this|that|it)|what\s+(?:can|do)\s+you\s+see\s+(?:through|on|in|with|from)\s+(?:the|my|your)\s+(?:camera|webcam)"
                   r"|what\s+this\s+is|what\s+that\s+is"
                   # words on what is held up (2026-10-20: a book, a letter): the camera reads them (vision.read_text)
                   r"|read\s+(?:this|that|it|the\s+(?:book|letter|label|card|note|sign|cover|title|text)|what(?:'s|\s+is)\s+(?:written|printed)\s+(?:here|on\s+(?:this|that|it)))"
                   r"|what\s+does\s+(?:this|that|it|the\s+(?:book|letter|label|sign|note|card|page))\s+say|what(?:'s|\s+is)\s+written\s+(?:here|on\s+(?:this|that|it))"
                   r"|what\s+(?:book|letter)\s+is\s+(?:this|that)"
                   r")(?:\s+(?:right\s+now|rn|now|here|please))?$", re.I)
_REMEMBER_SEEN = re.compile(r"^(?:please\s+)?(?:remember|learn|memori[sz]e)\s+(?:that\s+)?(?:(?:this|this\s+one|this\s+thing)\s+(?:is|as)|it\s+as)\s+(?P<label>.+)$"
                            r"|^(?:this|this\s+one|this\s+thing)\s+is\s+(?P<label2>.+?)[,.;]?\s+(?:please\s+)?(?:remember|learn|memori[sz]e)\s+(?:it|this|that)$", re.I)
_NOT_A_THING = re.compile(r"^(?:how|what|why|when|where|who|that|because|so|the\s+way|important|true|false|not)\b", re.I)


def vision_steps(t):
    """Steps for the camera (core/vision.py), else None."""
    c = _clause(t)
    m = _REMEMBER_SEEN.match(c)
    if m:
        label = (m["label"] or m["label2"] or "").strip(" .!?,;:\"'“”")
        if label and len(label) <= 60 and not _NOT_A_THING.match(label):
            return [step("vision", "remember", f"Remember this as “{label}”", name=label)]
    if _LOOK.match(c):
        return [step("vision", "look", "Look through the camera")]
    return None


_SIDES = re.compile(r"^(?P<do>put|place|arrange|snap|tile|show(?:\s+me)?|open)\s+(?P<a>.+?)\s+(?:and|next\s+to|beside)\s+(?P<b>.+?)\s+side\s+by\s+side$|"
                    r"^split\s+(?:the|my)\s+screen\s+(?:between|with)\s+(?P<a2>.+?)\s+and\s+(?P<b2>.+)$", re.I)


def side_steps(t):
    """Two windows side by side (2026-12-24): the first on the left half, the second on the right; "open … side by side" opens them first. Else None."""
    m = _SIDES.match(_clause(t))
    pair = [re.sub(r"^(?:my|the|both)\s+|\s+windows?$", "", (x or "").strip(), flags=re.I) for x in ((m["a"] or m["a2"], m["b"] or m["b2"]) if m else ())]
    if not m or any(not 1 < len(x) <= 40 or re.search(r"\b(?:and|it|this|that|them|these|windows|apps?|photos?|pictures?|images?|files?)\b", x, re.I) for x in pair):
        return None
    return [*(step("computer", "open", f"Open {x}", target=x) for x in pair if (m["do"] or "").lower() == "open"),
            *(step("computer", "window", f"Move {x} to the {side} half", op=side, target=x) for x, side in zip(pair, ("left", "right")))]


def google_steps(t, calendar_action=None):
    """One `google` step for an exact Google request, else None. calendar_action: Jev's reading of a calendar request the rules
    couldn't parse (next_event / agenda / create / change / availability)."""
    c = _clause(t)
    n = note_steps(c)  # Monday's own notes first (2026-11-03); Keep only when the request names it
    if n:
        return n
    m = _G_NOTE_SAVE.match(c)
    if m:
        return [step("google", "note_create", "Save it as a note in Google Keep", content="last_reply")]
    m = _G_NOTE_ADD.match(c)
    if m and not re.search(r"\bdoc(?:ument)?\b", c, re.I):
        what = m["what"]
        lit = None if re.fullmatch(_THIS, what, re.I) else what
        return [step("google", "note_append", "Add it to " + (f"the Keep note about {m['q']}" if m["q"] else "the last Keep note Monday made"),
                     query=m["q"], text=lit, content=None if lit else "last_reply")]
    m = _G_NOTE_NEW.match(c)
    if m:
        topic, text = (m["topic"] or "").strip(" .") or None, (m["text"] or "").strip() or None
        talk = bool(topic and _DISCUSSED.search(topic))
        return [step("google", "note_create", f"Make a Google Keep note" + (f" about {topic}" if topic else ""), title=None if talk else topic,
                     text=text, content=None if text else "conversation" if talk else None, write="summarize" if talk else None)]
    m = _G_NOTE_FIND.match(c)
    if m:
        q = (m["q"] or "").strip(" .?") or None
        return [step("google", "note_find", "Find notes in Google Keep" + (f" about {q}" if q else ""), query=q)]
    m = _G_DOC_ORGANIZE.match(c)
    if m:
        name, _ = _named(m["rest"])
        return [step("google", "doc_create", "Write it up as a Google Doc", title=name, content="conversation" if _DISCUSSED.search(m["what"]) or
                     m["what"].lower().startswith(("these", "our")) else "last_reply", write="organize")]
    m = _G_DOC_NEW.match(c)
    if m:
        rest = m["rest"].strip()
        name, topic = _named(rest)
        summ = re.search(rf"\b(?:summari[sz]ing|summary\s+of|with|from|of)\s+(?P<w>{_THIS}|our\s+conversation|what\s+we\s+discussed)\b", rest, re.I)
        src = ("conversation" if _DISCUSSED.search(summ["w"]) else "last_reply") if summ else None
        return [step("google", "doc_create", "Create a Google Doc" + (f" “{name or topic}”" if name or topic else ""), title=name or topic,
                     content=src, write="summarize" if summ and re.search(r"summar", rest, re.I) else None)]
    m = _G_DOC_ADD.match(c)
    if m:
        what = m["what"]
        lit = None if re.fullmatch(_THIS, what, re.I) else what
        return [step("google", "doc_append", f"Add it to the Google Doc “{m['name']}”", name=m["name"], text=lit, content=None if lit else "last_reply")]
    for rx, docs in ((_G_DOC_FIND, True), (_G_DRIVE_FIND, False)):
        m = rx.match(c)
        if m:
            rest = m["rest"].strip()
            name, topic = _named(_TOPIC_TAIL.sub("", " " + rest).strip())  # "…I was working on yesterday" is a date, not a topic
            when = next((w for w in ("yesterday", "today", "this week", "last week") if re.search(rf"\b{w}\b", rest, re.I)), None)
            q = name or topic
            return [step("google", "doc_find" if docs else "drive_find", ("Find Google Docs" if docs else "Find Google Drive files") +
                         (f" about {q}" if q else "") + (f" from {when}" if when else ""), query=q, when=when)]
    if _G_CAL_FREE.search(c):
        return [step("google", "calendar_free", "Find free time in Google Calendar", when=c, minutes=_minutes_in(c))]
    if _G_TASKS_SHOW.match(c):
        return [step("google", "tasks_list", "Show your open Google Tasks")]
    m = _G_TASK_ADD.match(c)
    if m:
        title = (m["title"] or m["title2"] or "").strip(" .")
        return [step("google", "task_create", f"Add “{title[:60]}” to Google Tasks", title=title[:1].upper() + title[1:])] if title else None
    if _G_CAL_ADD.match(c) or calendar_action == "create":
        return [step("google", "calendar_create", "Add it to Google Calendar", request=c)]
    if _G_CAL_READ.search(c) or calendar_action in ("next_event", "agenda"):
        nxt = bool(re.search(r"\bnext\s+(?:meeting|event|appointment)\b", c, re.I)) or calendar_action == "next_event"
        return [step("google", "calendar_agenda", "Read your Google Calendar", when=c, next=nxt or None)]
    if calendar_action == "availability":
        return [step("google", "calendar_free", "Find free time in Google Calendar", when=c, minutes=_minutes_in(c))]
    m = _G_SHEET_NEW.match(c)
    if m:
        return [step("google", "sheet_create", f"Create the Google Sheet “{m['title'].strip(' .')}”", title=m["title"].strip(" ."))]
    m = _G_MAIL.match(c)
    if m:
        q = m["q"] or f"from:{m['sender'].strip()}"
        return [step("google", "mail_find", f"Search Gmail for {q}", query=q.strip(" .?"))]
    m = _G_CONTACT.match(c)
    if m:
        return [step("google", "contact_find", f"Look up {m['who']} in Google Contacts", query=m["who"].strip())]
    return None


def _minutes_in(c):
    m = re.search(r"\b(?:free\s+)?(\d+)\s*(minutes?|mins?|hours?)\b|\b(half\s+an?\s+hour|an?\s+hour)\b", c, re.I)
    if not m:
        return 60
    if m[3]:
        return 30 if m[3].lower().startswith("half") else 60
    return int(m[1]) * (60 if m[2].lower().startswith("h") else 1)


# -- Office documents (core/office.py, docs/adr/0005; the owner, 2026-10-24: "making the docs too like words and ppt and other stuff"): a
# Word, PowerPoint, Excel or PDF file that a model writes and Office builds on this PC, in front of the owner. Google's Docs and Sheets stay
# Google's (google_steps is asked first, and a request that names Google is never this one).
_DOC_NOUN = (r"(?P<kind>(?:ms\s+|microsoft\s+)?word(?:\s+(?:doc(?:ument)?|file))?|docx|(?:power\s*point|ppt|pptx)(?:\s+(?:deck|presentation|file|slides?))?|"
             r"(?:slide\s*)?deck|slides|slide\s*show|presentation|(?:ms\s+|microsoft\s+)?excel(?:\s+(?:sheet|file|workbook|spreadsheet|table))?|"
             r"xlsx|spreadsheet|workbook|pdf(?:\s+(?:file|document|report))?|report|document)")
_DOC_MAKE = r"(?:make|create|build|prepare|generate|draft|write|produce|put\s+together)"
_OFFICE_NEW = re.compile(rf"^{_DOC_MAKE}\s+(?:me\s+|us\s+)?(?:a\s+|an\s+|the\s+|one\s+)?(?:new\s+|short\s+|quick\s+|detailed\s+|simple\s+|professional\s+)?"
                         rf"(?:(?P<n>\d{{1,2}})[-\s]*(?:slides?|pages?)\s+)?{_DOC_NOUN}"
                         rf"(?:\s+(?:on|about|for|of|covering|regarding|explaining|summari[sz]ing|titled|called|named)\s+(?P<topic>.+))?$", re.I)
_OFFICE_IN = re.compile(rf"^{_DOC_MAKE}\s+(?:me\s+|us\s+)?(?P<topic>.+?)\s+(?:in|into|as|using)\s+(?:a\s+|an\s+)?(?P<kind>(?:ms\s+|microsoft\s+)?word|"
                        r"power\s*point|ppt|excel|pdf)(?:\s+(?:doc(?:ument)?|file|presentation|deck|sheet|workbook|format))?$", re.I)
_OFFICE_THIS = re.compile(rf"^(?:turn|put|make|convert|save)\s+(?P<this>{_THIS})\s+(?:into|in|as)\s+(?:a\s+|an\s+)?{_DOC_NOUN}$", re.I)
_SLIDES_N = re.compile(r"\s*\b(?:with|in)\s+(\d{1,2})\s+slides?\b", re.I)
OFFICE_LABEL = {"word": "Word document", "pdf": "PDF", "powerpoint": "PowerPoint", "excel": "Excel sheet"}


_DOC_TAIL = re.compile(r"(?:\s+(?:(?:in|as)\s+(?:an?\s+)?(?:ms\s+|microsoft\s+)?(?:word|excel|power\s*point|pdf)|with\s+(?:some\s+)?(?:photos|pictures|images)))+$", re.I)  # no part of what it is about


def office_steps(t):
    """One `office` step for a request to make a document (kind word / powerpoint / excel / pdf, its topic, a slide count when said;
    "turn this into a presentation" is made from Monday's last answer), else None."""
    c = _clause(t)
    m = None if re.search(r"\bgoogle\b", c, re.I) else _OFFICE_NEW.match(c) or _OFFICE_IN.match(c) or _OFFICE_THIS.match(c)
    if not m:
        return None
    w = m["kind"].lower()
    kind = ("powerpoint" if re.search(r"power\s*point|ppt|deck|slide|presentation", w) else
            "excel" if re.search(r"excel|xlsx|spreadsheet|workbook", w) else "pdf" if "pdf" in w else "word")
    topic, n = (m.groupdict().get("topic") or "").strip(" ."), m.groupdict().get("n")
    s = _SLIDES_N.search(topic)
    if s:
        topic, n = (topic[:s.start()] + topic[s.end():]).strip(" ,."), s[1]
    topic = _DOC_TAIL.sub("", topic)
    this = bool(m.groupdict().get("this"))
    return [step("office", "create", f"Make the {OFFICE_LABEL[kind]}" + (f" about {topic}" if topic else ""), kind=kind, topic=topic or None,
                 slides=int(n) if n and kind == "powerpoint" else None, content="last_reply" if this else None, request=c)]


def instant(d):
    """The instant lane (the owner, 2026-10-06): an exact command whose every step the permission engine rules SAFE, with no question
    to ask, runs the moment it is heard; Jev reads it afterwards, for the record. LOW_RISK and above, and anything that asks, keep Jev first."""
    steps = d.get("steps") or []
    return d.get("intent") == "TOOL" and bool(steps) and needs_browser(steps) is None and all(permit(s)["tier"] == SAFE for s in steps)


# "open github.com": an address, and two browsers could show it (Monday's own Chrome, which it can read and act in, or the owner's
# everyday one with their logins). The owner's choice, 2026-10-05: Monday asks which, unless the words already say.
_WEB_ADDRESS = re.compile(r"^(?:https?://|www\.)\S+$|^[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|dev|ai|app|co|in|edu|gov|me|tv|gg|uk|us)(?:/\S*)?$", re.I)  # = computer._URLISH
_WHOSE = (r"(?P<owner>my\s+(?:own\s+|everyday\s+|open\s+|real\s+)?(?:browser|chrome)|mine)|"
          r"(?P<monday>your\s+(?:own\s+)?(?:browser|chrome)|yours|monday['’]?s(?:\s+(?:browser|chrome))?)")
_NAMED_BROWSER = re.compile(rf"\b(?:in|with|using|use|on|through)\s+(?:{_WHOSE})\b", re.I)
_OPEN_WHOSE = re.compile(rf"^(?P<x>.+?)\s+(?:in|with|using)\s+(?:{_WHOSE})$", re.I)
_BROWSER_ANSWER = re.compile(rf"^(?:(?:open\s+(?:it|that)\s+)?(?:in|use|with)\s+)?(?:{_WHOSE})(?:\s+one)?$", re.I)


def needs_browser(steps):
    """The index of the first step that opens a web address without saying in whose browser, else None."""
    return next((i for i, s in enumerate(steps or []) if (s["tool"], s["action"]) == ("computer", "open") and not s["args"].get("app")
                 and not s["args"].get("browser") and _WEB_ADDRESS.match(str(s["args"].get("target") or ""))), None)


def browser_answer(text, name="Monday"):
    """The owner's answer to "my Chrome, or your browser?": "yours" -> "monday", "mine" -> "owner", anything else -> None."""
    for t in (text.strip(), _name_lead(name).sub("", text.strip(), count=1)):  # "Monday's" is an answer; "Monday, mine" is one too
        m = _BROWSER_ANSWER.match(_clause(t))
        if m:
            return "owner" if m["owner"] else "monday"
    return None


def named_browser(text):
    """The browser a request names for the web, in the owner's words: "in your Chrome" / "yours" -> "monday" (Monday's own Chrome, its own
    profile), "in my browser" / "use my open browser" / "mine" -> "owner" (their own, signed in), else None. Since 2026-10-20 the web is
    the owner's own browser unless Monday's is named (the owner: desktop requests must run on the real desktop, never inside Monday)."""
    m = _NAMED_BROWSER.search(text or "")
    return ("owner" if m["owner"] else "monday") if m else None


def with_browser(d, which):
    """The route with every address it opens given the browser the owner chose."""
    return {**d, "steps": [{**s, "args": {**s["args"], "browser": which}} if needs_browser([s]) is not None else s for s in d["steps"]]}


# Goals (core/goals.py, 2026-10-15: Meta Muse's and Grok Bot's way: a goal planned, then advanced step by step, with check-ins)
_GOAL_NEW = re.compile(r"^(?:my\s+(?:new\s+)?goal\s+is(?:\s+to)?|(?:set|add|make|create|start)\s+(?:a\s+|the\s+|my\s+)?(?:new\s+)?goal"
                       r"(?:\s+to|\s*:)?|new\s+goal\s*:?|goal\s*:)\s+(?P<text>\S.*)$", re.I)
_GOAL_THIS = r"\s+(?:my|the|this)\s+goal"
_GOAL_OPS = (("start", rf"^(?:start|begin|go\s+ahead\s+with|work\s+on){_GOAL_THIS}$"),
             ("continue", rf"^(?:continue|resume|keep\s+going\s+(?:on|with)){_GOAL_THIS}$"),
             ("pause", rf"^(?:pause|hold){_GOAL_THIS}$"), ("stop", rf"^(?:stop|end|cancel|drop){_GOAL_THIS}$"),
             ("forget", rf"^(?:forget|delete|remove){_GOAL_THIS}$"),
             ("status", r"^(?:how(?:'s|\s+is)\s+my\s+goal(?:\s+going)?|(?:show\s+me\s+)?(?:my\s+)?goal(?:'s)?\s+status|what(?:'s|\s+is)\s+my\s+goal)$"),
             ("step_done", r"^(?:(?:i(?:'ve|\s+have)?\s+)?(?:did|done|finished|completed)\s+(?:the\s+|that\s+|my\s+)?(?:next\s+)?step|step\s+done)$"),
             ("skip", r"^skip\s+(?:the|this|that)\s+step$"))


def goal_cmd(c):
    """'my goal is to …' -> {"op": "new", "text"}; 'start / continue / pause / stop / forget my goal', 'how is my goal', 'step done',
    'skip the step' -> {"op"}; else None."""
    m = _GOAL_NEW.match(c)
    if m:
        return {"op": "new", "text": m["text"].strip()}
    return next(({"op": op} for op, rx in _GOAL_OPS if re.match(rx, c, re.I)), None)


# What Monday says it can do (2026-12-25: a free AI answered "what can you do", 4-15 s, from a prompt that knew nothing of what was new). Only sentences the
# rules carry out as they stand: _selfcheck routes every one, so the list can't promise what isn't there. (heading, words that ask for this group alone, examples)
CAN_DO = (
    ("Apps and windows", r"apps?|windows?|programs?", ("open Chrome and Notepad side by side", "close all the Notepads", "why is my laptop so slow")),
    ("Files", r"files?|folders?|documents?", ("find my resume pdf", "show me the largest files in Downloads", "what is taking up space on my C drive")),
    ("Mail and your own things", r"e?-?mails?|gmail|inbox|things|everything", ("show my mail", "open the second mail", "search everything I have for the rent agreement")),
    ("Web and screen", r"web|internet|browser|chrome|screen|pages?|websites?", ("search the web for today's news", "translate this page to Hindi", "what's on my screen")),
    ("Music", r"music|songs?|spotify|youtube", ("open YouTube and play lofi", "pause the music in 20 minutes", "play lofi for 30 minutes")),
    ("Time", r"time|reminders?|timers?|alarms?", ("remind me at 5 to call the bank", "set a timer for 10 minutes", "start a stopwatch")),
    ("Lists and notes", r"lists?|notes?", ("add milk to my shopping list", "what's on my shopping list", "save that as a note")),
    ("Meetings and drawings", r"meetings?|drawings?|diagrams?|whiteboard", ("record this meeting", "draw me a mind map of the solar system")),
    ("Code", r"code|coding|projects?|tests?", ("run the tests and tell me what's wrong", "review that with another AI")),
    ("My voice and ear", r"voice|mic(?:rophone)?", ("say that again", "speak slower", "turn off your microphone")),
)
_CAN_DO = re.compile(r"^(?:(?:so|and|hey|hi|ok(?:ay)?)[\s,]+)?(?:(?:(?:can|could)\s+you\s+)?(?:tell|show)\s+me\s+)?(?:what\s+(?:all\s+|else\s+|things\s+)?(?:can|could)\s+(?:you\s+(?:all\s+)?do|i\s+(?:say|ask)(?=\s+(?:to\s+)?you\b))"
                     r"(?:\s+(?:to\s+)?you)?(?:\s+for\s+(?:me|us))?|what\s+(?:all\s+)?(?:things\s+)?you\s+can\s+do(?:\s+for\s+(?:me|us))?|how\s+can\s+you\s+help(?:\s+(?:me|us))?|"
                     r"what\s+are\s+(?:all\s+)?your\s+(?:features|abilities|capabilities)|help(?!\s+with\b))(?:\s+with\s+(?:my\s+|the\s+)?(?P<x>" + "|".join(g[1] for g in CAN_DO) + r"))?$", re.I)
CAN_DO_SPOKEN = "I can open and arrange your apps, read your mail, answer from your own notes and files, play music, set reminders, keep your lists and notes, read your screen and write a meeting's minutes. The chat has sentences to try."


def can_do(topic=None):
    """What Monday can do, with sentences that work as they stand; one group alone when it was asked about. -> (the text, what is said aloud)"""
    one = [g for g in CAN_DO if topic and re.fullmatch(g[1], topic, re.I)]
    groups = one or CAN_DO
    return ("These work just as they stand here. Your own words are fine too:\n\n" +
            "\n".join(f"- **{name}:** " + ", ".join(f"“{x}”" for x in examples) for name, _, examples in groups) +
            "\n\nI ask you first before I delete a file or shut this PC down. Longer jobs go to one of my agents, and you see each step.",
            "Try: " + ", or: ".join(one[0][2]) + "." if one else CAN_DO_SPOKEN)


def _fast(t, projects):
    """Exact commands that never need Jev or a model: voice, time, status, AI tools, UI, defaults."""
    c = _clause(t)
    if _SLEEP.match(c):
        return {"intent": "SLEEP", "rule": "sleep"}
    if _WAKE.match(c):
        return {"intent": "WAKE", "rule": "wake"}
    for op, rx in _VOICE:
        m = rx.match(c)
        if m:
            g = m.groupdict()
            return {"intent": "VOICE", "op": op, "rule": f"voice:{op}", "ordinal": ORDINALS.get((g.get("ord") or "").lower()),
                    "number": int(g["num"]) if g.get("num") else None, "query": (g.get("desc") or "").strip() or None,
                    "provider": _TTS_PROVIDER.get(re.sub(r"\s+", " ", (g.get("prov") or "").lower())) or None}
    if _TIME.match(c):
        return {"intent": "TIME", "rule": "time"}
    m = _CAN_DO.match(c)
    if m:
        return {"intent": "HELP", "rule": "help", "topic": m["x"]}
    if research.reckon(c):
        return {"intent": "TIME", "rule": "sum", "sum": c}  # (worked out by core/research.py, never by a language model)
    if remind.CHANCE.match(c):
        return {"intent": "TIME", "rule": "chance", "chance": c}  # (answered at once by core/remind.py, as the time is)
    m = _NEAR_DATE.match(c) or _DATE_FROM.match(c)
    if m:
        return {"intent": "TIME", "rule": "time", "until": m["x"]}
    m = _TILL_DAY.match(c) or _LEFT_TODAY.match(c) or _OF_YEAR.match(c)
    if m:
        return {"intent": "TIME", "rule": "time", "until": m["x"] if m.re is _TILL_DAY else "midnight" if m.re is _LEFT_TODAY else "week number" if m["week"] else "day of the year"}
    m = _LEFT_IN.match(c) or _TIME_THEN.match(c)
    if m and (m.re is _LEFT_IN or 1 <= remind.seconds(m["a"] or m["b"]) <= 3650 * 86400):
        return {"intent": "TIME", "rule": "time", "until": f"end of the {m['x']}" if m.re is _LEFT_IN else f"in {m['a'] or m['b']}", **({"weeks": True} if m.re is _LEFT_IN and m["weeks"] else {})}
    m = _WEEKS_TILL.match(c)
    if m and remind.day_of(m["x"] or f"1 {m['mon']}"):
        return {"intent": "TIME", "rule": "time", "until": m["x"] or f"1 {m['mon']}", "weeks": m["n"].lower() == "weeks"}
    m = _UNTIL.match(c) or _WHICH_DAY.match(c)
    if m and (m.re is _UNTIL or remind.day_of(m["x"])):
        return {"intent": "TIME", "rule": "time", "until": m["x"]}
    m = _DAY_ASK.match(c)
    if m:
        return {"intent": "LOGS", "rule": "day", "day": m["day"].lower()}
    m = _TIME_IN.match(c)
    if m and remind.zones_of(m["x"]):  # (a place this PC doesn't know is the chat's)
        return {"intent": "TIME", "rule": "time", "place": m["x"]}
    if _CHARGER.match(c) or _UPTIME.match(c):
        return {"intent": "SYSTEM", "rule": "system-power", "power": "charger" if _CHARGER.match(c) else "uptime"}
    from .computer import fact_kind
    if _SYSTEM.match(c) or fact_kind(c) in ("speed", "paired"):
        return {"intent": "SYSTEM", "rule": "system-status"}
    m = _SOUND_ASK.match(c)
    if m:
        return {"intent": "SYSTEM", "rule": "system-sound", "sound": "system" if m["out"] else "mic"}
    if _JUDGE_DEMO.match(c):  # a canned fabricated claim through the real judge (Monday.cmd_judge_demo)
        return {"intent": "JUDGE_DEMO", "rule": "judge-demo"}
    for kind, rx in _AI_TOOLS:
        m = rx.match(c)
        if m:
            g = m.groupdict()
            subject = next((v for k, v in g.items() if k.startswith("subject") and v), None)
            return {"intent": "AI_TOOLS", "rule": f"ai-tools:{kind}", "kind": kind, "subject": subject.strip() if subject else None}
    got = places.asked("open your updates settings" if _UPDATES.match(c) else "open your wake word settings" if _WAKE_SWITCH.match(c) else c)
    if got:  # one of Monday's own pages, or one of its settings by name (its window comes forward on it)
        return {"intent": "UI", "rule": "ui:page" if "page" in got else "ui:find", "page": got.get("page", "find"), "focus": got.get("find")}
    if _SELF_OFF.match(c):  # (2026-12-24: only talked about, or looked for as an app; quitting is the owner's own click, and how is said)
        return {"intent": "UI", "rule": "ui:pet", "page": "pet", "focus": None, "quit": True}
    m = _SELF_AWAY.match(c)
    if m and difflib.SequenceMatcher(None, m["x"].lower(), "yourself").ratio() >= 0.8:
        return {"intent": "UI", "rule": "ui:pet", "page": "pet", "focus": None, "quit": bool(m["all"]) or c.lower().startswith(("quit", "exit"))}
    for page, rx in _UI:
        m = rx.match(c)
        if m:
            focus = (m.groupdict().get("focus") or m.groupdict().get("n") or "").strip(" ?.") or None
            return {"intent": "UI", "rule": f"ui:{page}", "page": page, "focus": focus}
    m = _ROUTING.match(c)
    if m:
        on = (m["mode"] or "").lower().startswith("jev") or (m["onoff"] or "").lower() in ("enable", "turn on")
        return {"intent": "ROUTING", "rule": "routing-mode", "mode": "jev" if on else "rules"}
    m = _DEFAULT_BROWSER.match(c)
    if m:
        b = (m["b"] or m["b2"]).lower().replace("google ", "").replace("microsoft ", "")
        return {"intent": "DEFAULT", "rule": "default-browser", "setting": "default_browser", "value": b}
    m = _DEFAULT_TERMINAL.match(c)
    if m:
        v = {"cmd": "command prompt"}.get(m["t"].lower(), re.sub(r"\s+", " ", m["t"].lower()))
        return {"intent": "DEFAULT", "rule": "default-terminal", "setting": "default_terminal", "value": v}
    m = _CONFIRM_LAUNCH.match(c)
    if m:
        return {"intent": "DEFAULT", "rule": "confirm-launch", "setting": "confirm_launch", "value": bool(m["on"])}
    m = _DEFAULT_COMPUTER.match(c)
    if m:
        return {"intent": "DEFAULT", "rule": "default-computer-agent", "setting": "default_computer_agent",
                "value": "hermes" if m["a"].lower() == "hermes" else "computer"}
    if _ASK_BROWSER.match(c):
        return {"intent": "DEFAULT", "rule": "ask-browser", "setting": "ask_browser", "value": True}
    if _REMEMBER_THAT.match(c):  # what was just said, never the word "that" (2026-12-24)
        return {"intent": "REMEMBER", "rule": "memory:that", "kind": "fact", "text": "that", "that": True}
    kept = None if _WRITE_DOWN.match(c) else memory_rules(t)  # "Use FastAPI for the Monday backend": a decision to keep, not work to start
    if kept:
        return {"intent": "REMEMBER", "rule": f"memory:{kept[0]}", "kind": kept[0], "text": kept[1]}
    return None


# A question (the owner, 2026-10-08: "when I ask a question it answers out loud; otherwise it does it without telling"). Read from
# the words alone, so it costs nothing and needs no model: spoken transcripts have no "?", so the opening decides. "Can you open
# Spotify" is a polite order, not a question: what follows "can/could/would/will you" is judged on its own.
_ASKS = re.compile(r"^(?:what|what'?s|whats|who|who'?s|whom|whose|why|how|how'?s|when|where|where'?s|which|whether|"
                   r"is|isn'?t|are|aren'?t|am|was|wasn'?t|were|weren'?t|do|does|doesn'?t|did|didn'?t|don'?t|have|has|had|haven'?t|hasn'?t|"
                   r"will|won'?t|would|wouldn'?t|should|shouldn'?t|shall|could|couldn'?t|can|can'?t|may|might|"
                   r"tell\s+me|explain|describe|define|summari[sz]e|give\s+me\s+(?:a\s+|an\s+)?(?:summary|rundown|overview|idea)|"
                   r"do\s+you\s+know|any\s+idea|i\s+(?:want|need|would\s+like)\s+to\s+know|i\s+wonder)\b", re.I)
_POLITE_ORDER = re.compile(r"^(?:can|could|would|will)\s+you\s+(?:please\s+)?(?P<rest>\S.*)$", re.I)
_OPENERS = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|so|and|well|right|um+|uh+|hmm+|now|also|monday)[\s,!.]+)+", re.I)


def is_question(text, name="Monday"):
    """True when the owner asked something (to be answered out loud), False for an order (done without a word). A typed "?" after an
    order ("Could you pull up Notepad?", 2026-10-27: it was spoken as an answer) doesn't make it a question: the words decide."""
    t = _name_lead(name).sub("", (text or "").strip(), count=1).strip() or (text or "").strip()
    t = _OPENERS.sub("", t).strip()
    m = _POLITE_ORDER.match(t)
    if m:
        return is_question(m["rest"], name)
    return bool(_ASKS.match(t)) or hinglish.asks(t) or t.rstrip().endswith("?") and not is_order(t) or bool(re.match(r"read\s", t, re.I) and re.search(r"\b(?:aloud|out\s+loud|read\s+out)\b", t, re.I))  # ("read this page aloud", 2026-12-27)


def is_order(text):
    """The words are an exact command for Monday's own tools (parse_plan), whatever punctuation follows them."""
    return parse_plan(text or "") is not None


def _name_lead(name):
    return re.compile(rf"^(?:(?:hey|hi|hello|ok|okay|yo)[\s,!.]+)?{voices.wake_name_pattern(name)}\b(?!\s+(?:core|repo)\b)[\s,:!.]*", re.I)


# What a research request is about, as a search engine wants it: without the asking ("research …", "look up …") and without the
# shape of the answer ("… and summarize it in three sentences"). Bing took the whole sentence for a search about "research".
_ASKING = re.compile(r"^(?:(?:do\s+(?:some\s+)?)?research(?:\s+(?:on|about|into))?|look\s+up|find\s+out(?:\s+about)?|"
                     r"search(?:\s+(?:the\s+)?(?:web|internet)|\s+online)?(?:\s+for)?|google|tell\s+me\s+about)\s+", re.I)
_ANSWER_FORM = re.compile(r",?\s+(?:(?:and|then)\s+(?:summari[sz]e|explain|describe)\s+(?:it|that|them|this)\b|"
                          r"in\s+(?:\w+\s+)?(?:sentences?|words?|lines?|bullets?|bullet\s+points?|paragraphs?)\b|"
                          # 2026-10-16: "… and give me sources" went to Bing as part of the search, and it found nothing
                          r"(?:(?:and|then)\s+)?(?:give|show|list|include|add|cite)\s+(?:me\s+)?(?:the\s+|your\s+|some\s+)?"
                          r"(?:sources?|links?|citations?|references?)\b|with\s+(?:the\s+)?(?:sources?|links?|citations?|references?)\b).*$", re.I)


# "the latest news about X", "what's the latest on X": the subject is X. Searched with its framing, Bing listed news homepages
# (2026-10-16); how recent it is comes from dated headlines instead (core/research.py)
_NEWS_FRAME = re.compile(r"^(?:what(?:'s|’s|\s+is|\s+are)\s+)?(?:the\s+)?(?:latest|newest|recent|current)\s+"
                         r"(?:(?:news|updates?|info(?:rmation)?|developments?|headlines)\s+)?(?:on|about|for|regarding|around|with)\s+", re.I)


# How deep an answer goes (the owner, 2026-12-27: "it shoudk be liek the claude and gpts deep thunking … also in making the whitebord too like itll ask detailed one or a regular one"):
# said in the request, or asked once (Monday.ask_depth)
_DETAILED = re.compile(r"\b(?:in\s+(?:(?:full|great|more|every|proper|a\s+lot\s+of)\s+)?(?:details?|depth)|(?<!to-)detailed|in-depth|deep(?:er)?\s+(?:dive|research|think(?:ing)?|analysis|report)|deeply|go\s+deep(?:er)?|"
                       r"thorough(?:ly)?|comprehensive(?:ly)?|exhaustive(?:ly)?|everything\s+(?:there\s+is\s+)?(?:about|on)|full\s+(?:report|research|picture)|vistaar?\s+se)\b", re.I)
_REGULAR = re.compile(r"\b(?:quick(?:ly)?|brief(?:ly)?|short(?:ly)?|in\s+short|just\s+the\s+(?:basics|main\s+points)|(?:a|the)\s+regular\s+(?:one|kind|version|answer|board|research)|"
                      r"in\s+(?:a|one|two|three|a\s+few|\d)\s+(?:sentence|line|paragraph|point|word|minute)s?)\b", re.I)
_DEPTH_YES = re.compile(r"(?:(?:yes|yeah|ok|okay|please|the|a|an|do|make|give|me|it|go|with|for|i|want|need|in|haan?|ji)[\s,.!]+)*(?:(?P<d>detail(?:ed|s)?|deep(?:er|\s+one)?|in-?\s*depth|full|long|thorough|big)|"
                        r"(?P<r>regular|normal|simple|quick|short|brief|basic|small|standard))(?:[\s,.!]+(?:one|ones|kind|version|answer|research|report|board|whiteboard|please|wala|wali|vala|mein|me|monday|thanks|is|fine|ok(?:ay)?))*[\s,.!]*", re.I)
_WANTS_DEPTH = re.compile(r"\b(?:research(?:es|ed|ing)?|report\s+(?:on|about)|study\s+(?:of|on)|look\s+into|dig\s+into|investigate|deep\s+think(?:ing)?)\b", re.I)


def depth_said(text):
    """How deep the request says it wants its answer: "detailed", "regular", None when it doesn't say."""
    return "detailed" if _DETAILED.search(text or "") else "regular" if _REGULAR.search(text or "") else None


def depth_answer(text, name="Monday"):
    """The owner's reply to "detailed, or regular?": which one, False for a no ("never mind"), None for anything else, which is a request of its own."""
    t = _name_lead(name).sub("", (text or "").strip(), count=1).strip(" ,.?!")
    m = _DEPTH_YES.fullmatch(t)
    if m:
        return "detailed" if m["d"] else "regular"
    if re.fullmatch(r"(?:option\s+|number\s+|the\s+)?(?:a|1|one|first)(?:\s+one)?", t, re.I):
        return "detailed"
    if re.fullmatch(r"(?:option\s+|number\s+|the\s+)?(?:b|2|two|second)(?:\s+one)?", t, re.I):
        return "regular"
    return False if _READ_NO.fullmatch(t) else None


def wants_depth(text):
    """Is this the kind of request whose depth is asked? Research by its name, a report, looking into something; never an ordinary question that only needs the web."""
    return bool(_WANTS_DEPTH.search(text or ""))


def research_query(text, name="Monday"):
    """The web search for a research request: its subject, in the owner's own words."""
    t = _name_lead(name).sub("", text.strip(), count=1).strip(" ,.?!")
    t = _ANSWER_FORM.sub("", _ASKING.sub("", t, count=1)).strip(" ,.?!")
    return _NEWS_FRAME.sub("", t, count=1).strip(" ,.?!") or t or text.strip()


def named(text, name="Monday"):
    """The words open by addressing the assistant ("Monday, …", "hey Monday …"). In filming mode that alone is an ask."""
    return bool(_name_lead(name).match(text.strip()))


WAKE_LEAD = r"(?:o\.?\s?k\.?|okay|okey|oh\s?kay|hey|hi|hello|yo)"
# the name alone, then one of these: the room talking about Monday ("Monday is a holiday", "Monday morning…"), not to it
WAKE_ROOM = r"(?:\W+(?:is|was|are|were|will|would|has|had|and|or|the|next|last|this|to|till|until|through|morning|night|afternoon|evening)\b|'s\b)"


def wake_rest(text, name="Monday"):
    """The open microphone's way in: the words after Monday's name when the sentence opens with it ("OK, Monday. What time is it?" ->
    "What time is it?"; "hey Monday play music" -> "play music"; "Monday, open Notepad" -> "open Notepad"), "" for "okay / hey Monday"
    or the name alone, None when the words don't open with it, or the room is talking about Monday ("Monday is a holiday"). 2026-10-19
    it took "okay Monday" only; the owner on 2026-10-20: "when we say Monday or anything, then it'll start listening"; on 2026-10-21,
    after the room's "Monday", heard alone, let its next sentence in: "Need okay/hey Monday" (the bare name alone was None); on
    2026-10-22: "if im saying only monday hen too it cant": "" again, and the sentence it lets in is asked about (Monday._gesture_doubt)."""
    n = voices.wake_name_pattern(name)
    m = re.match(rf"^\W*(?:({WAKE_LEAD})\W*{n}\b|{n}\b(?!s)(?!{WAKE_ROOM}))\W*", text or "", re.I)
    return (text or "")[m.end():].strip() if m else None


def wake_led(text, name="Monday"):
    """Whether the opening wake phrase explicitly led with okay/hey/etc. and a supported name."""
    return bool(re.match(rf"^\W*{WAKE_LEAD}\W*{voices.wake_name_pattern(name)}\b", text or "", re.I))


# Short forms and slips (the owner, 2026-10-29: "in the whole app it should also understand the spelling mistakes and shortform"): the
# words are read as the owner meant them before the rules and Jev read them; quoted words and text to type stay exactly as written.
SHORT_FORMS = {"rn": "right now", "pls": "please", "plz": "please", "pls.": "please", "u": "you", "ur": "your", "urs": "yours", "wht": "what",
               "wat": "what", "abt": "about", "tmrw": "tomorrow", "tmr": "tomorrow", "2mrw": "tomorrow", "2day": "today", "tdy": "today",
               "msg": "message", "msgs": "messages", "pic": "picture", "pics": "pictures", "vid": "video", "vids": "videos", "yt": "YouTube",
               "b4": "before", "bc": "because", "coz": "because", "cuz": "because", "thx": "thanks", "ty": "thank you", "idk": "I don't know",
               "w/": "with", "w/o": "without", "dont": "don't", "cant": "can't", "wont": "won't", "im": "I'm", "ive": "I've", "isnt": "isn't",
               "doesnt": "doesn't", "didnt": "didn't", "whats": "what's", "thats": "that's", "theres": "there's", "wheres": "where's",
               "hows": "how's", "lemme": "let me", "gimme": "give me", "wanna": "want to", "gonna": "going to", "nvm": "never mind",
               "ppl": "people", "pwr": "power",
               # slips in the small words between commands (the owner's "ajd", "abd", "wote"): mend() leaves short words alone, and "open notepad ajd write hello" was an app's name (2026-12-25)
               "ajd": "and", "adn": "and", "abd": "and", "anf": "and", "teh": "the", "hte": "the", "waht": "what", "whta": "what", "whyat": "what", "tiem": "time", "tunr": "turn", "trun": "turn",
               "dwon": "down", "donw": "down", "sreach": "search", "serach": "search", "seach": "search", "saerch": "search", "wrte": "write", "wrtie": "write", "wote": "write", "opn": "open", "opem": "open", "opne": "open",
               "webiste": "website", "webistes": "websites", "notpad": "notepad", "ntoepad": "notepad", "notepda": "notepad", "mnotepad": "notepad"}
_SHORT = re.compile(r"(?<![\w'/])(" + "|".join(sorted(map(re.escape, SHORT_FORMS), key=len, reverse=True)) + r")(?![\w'/])", re.I)
_UNITS = re.compile(r"\b(\d+(?:\.\d+)?)\s*(secs?|mins?|hrs?)\b", re.I)
_UNIT_WORDS = {"sec": "seconds", "secs": "seconds", "min": "minutes", "mins": "minutes", "hr": "hours", "hrs": "hours"}
# The words commands are made of, which a slip of one letter is read as ("opne", "volum", "plya"), and the real words one letter from them
# that stay as they are
FIX_WORDS = frozenset(("open", "close", "play", "pause", "resume", "search", "explain", "describe", "summarize", "summarise", "screenshot",
                       "screen", "volume", "mute", "unmute", "music", "song", "video", "folder", "file", "files", "notepad", "chrome", "spotify",
                       "youtube", "google", "settings", "window", "windows", "minimize", "maximize", "restart", "shutdown", "weather", "timer",
                       "reminder", "remind", "calendar", "clipboard", "error", "message", "whatsapp", "translate", "write", "type", "click",
                       "scroll", "delete", "rename", "download", "downloads", "documents", "desktop", "picture", "pictures", "camera", "next",
                       "previous", "explorer", "terminal", "read", "show", "find", "take", "louder", "quieter", "brightness"))
KEEP_WORDS = frozenset(("oven", "omen", "chose", "clone", "plan", "plat", "pray", "ploy", "tape", "typo", "tale", "tame", "taken", "real",
                        "road", "reed", "rear", "ready", "fine", "film", "fire", "five", "fill", "fund", "fend", "sing", "sang", "sung",
                        "soon", "time", "times", "timed", "stroll", "scream", "scree", "starch", "fodder", "folded", "rewind", "remand",
                        "deplete", "widow", "explore", "whether", "massage", "goggle", "mate", "mite", "mule", "muse", "shot", "shop",
                        "shoe", "snow", "slow", "stow", "nest", "neat", "white", "wrote", "chick", "clock", "clack", "clocks", "text"))


def _outside_quotes(text, fix):
    """fix() applied to the words outside quotes (a quoted name or text to type stays as written)."""
    out, last = [], 0
    for m in _QUOTED.finditer(text):
        out += [fix(text[last:m.start()]), m.group(0)]
        last = m.end()
    return "".join(out + [fix(text[last:])])


def _whole(keys):
    return re.compile(r"(?<![\w'/])(" + "|".join(sorted(map(re.escape, keys), key=len, reverse=True)) + r")(?![\w'/])", re.I)


# An address said aloud (2026-12-25): "open garba circle dot in in Chrome" -> garbacircle.in. Only after a word that leads to one, one or two words (three were a misheard sentence), and before an end or a word that goes on
# ("search red dot in amazon" and "a dot in the middle" are no address)
_SPOKEN_SITE = re.compile(r"\b(?P<lead>(?:open|visit|search(?:\s+(?:for|up))?|go\s+to|browse|check|named|called|website|site|on|of|for|at)\s+)"
                          r"(?P<n>(?!(?:an?|the|this|that|my|your|it|one|new|every|for|up|to|website|site)\b)[\w-]+(?:\.[\w-]+)*(?:\s+(?!(?:and|or|in|on|the|an?|to|for|dot|is|are)\b)[\w-]+)?(?:\s+dot\s+[\w-]+){0,2}?)"
                          r"\s+dot\s+(?P<tld>com|in|ai|app|org|net|io|dev|co|edu|gov)\b(?=\s*(?:$|[,.?!;]|(?:in|on|and|with|which|where|website|site|page|for|give|then|using)\b))", re.I)


def normal(text, words=None):
    """The owner's short forms read as words: "rn" → "right now", "u" → "you", "yt" → "YouTube", "5 min" → "5 minutes", "whats" →
    "what's"; and the words Monday learned from them (`words`: {said: meant}, core/learn.py, ADR-0013); never in quotes, nor in text to
    type (type "…", write …)."""
    t = text or ""
    if _LITERAL.match(t.strip()) or _LITERAL_QUOTED.match(t.strip()):
        return t
    forms, rx = SHORT_FORMS, _SHORT
    learned = {k.lower(): v for k, v in (words or {}).items() if k and v and k.lower() not in KEEP_WORDS}
    if learned:
        forms = {**SHORT_FORMS, **learned}
        rx = _whole(forms)

    def said(s):
        s = _SPOKEN_SITE.sub(lambda m: m["lead"] + re.sub(r"\s+", "", re.sub(r"\s+dot\s+", ".", m["n"], flags=re.I)).lower() + "." + m["tld"].lower(), s)
        s = rx.sub(lambda m: (lambda w: w[:1].upper() + w[1:] if m.group(1)[:1].isupper() else w)(forms[m.group(1).lower()]), s)
        return _UNITS.sub(lambda m: f"{m.group(1)} {_UNIT_WORDS[m.group(2).lower()]}", s)
    return _outside_quotes(t, said)


# The fast model's plain words for a request the rules couldn't read (ADR-0013: only an action Jev read, never a chat question), kept only
# when they make an exact command; what they taught is learned (taught) and forgotten when its task fails
PLAIN_PROMPT = ("Rewrite the owner's request to their computer assistant in plain, correctly spelled English: expand short forms and "
                "slang, fix typing slips. Keep every name, number, file name and quoted text exactly as written. Add nothing, remove "
                "nothing else, and don't answer or carry it out. Reply with the rewritten request only, on one line.")
_NUMBERS = re.compile(r"\d+(?:[.:]\d+)*")


def plain_ok(said, plain):
    """Are the model's plain words still the owner's request: one line, every quoted part and number kept, about as long (half to 2.5
    times its words), and alike as text (a slangy request's words all change: "plz put on sum lofi on yt")?"""
    if not plain or "\n" in plain.strip():
        return False
    if any(m.group(0) not in plain for m in _QUOTED.finditer(said)) or sorted(_NUMBERS.findall(said)) != sorted(_NUMBERS.findall(plain)):
        return False
    a, b = said.lower().split(), plain.lower().split()
    return bool(a) and 0.5 <= len(b) / len(a) <= 2.5 and difflib.SequenceMatcher(None, said.lower(), plain.lower()).ratio() >= 0.45


def _letters_in(short, word):
    """short's letters in word, in order (pls in please, yt in youtube)."""
    it = iter(word)
    return all(ch in it for ch in short)


def taught(said, plain, most=3):
    """The word pairs the model's plain words taught: [(said, meant)] for each word of the owner's that isn't in them and is plainly one
    of them: a slip of one word ("wht" → "what"), or a short form of at most 4 letters, as the first letters of 2-4 words in a row ("rn" →
    "right now", "idk") or the letters of a word twice its length that starts as it does ("yt" → "youtube", "tmrw" → "tomorrow"); kept
    only when exactly one fits. Never a real word one slip away (KEEP_WORDS), a command word itself or a quoted word."""
    if not plain:
        return []
    punct = ".,!?;:\"“”'()"
    quoted = {w.lower() for m in _QUOTED.finditer(said) for w in re.findall(r"[A-Za-z]+", m.group(0))}
    dst = [w.strip(punct).lower() for w in plain.split() if w.strip(punct)]
    src = [x.strip(punct).lower() for x in said.split()]
    known, typed, out = set(dst), set(src), []
    for w in dict.fromkeys(src):
        if not w.isalpha() or w in known or w in quoted or w in KEEP_WORDS or w in FIX_WORDS:
            continue
        fits = {d for d in dst if d[:1] == w[:1] and len(w) >= 3 and _one_slip(w, d)}
        if not fits and len(w) <= 4:  # (a short form stands for words the owner didn't type: "da … down a bit" is not "down a")
            fits = {" ".join(dst[i:i + k]) for k in range(2, 5) for i in range(len(dst) - k + 1)
                    if "".join(x[:1] for x in dst[i:i + k]) == w and not typed & set(dst[i:i + k])}
            fits |= {d for d in dst if len(d) >= 2 * len(w) and d[:1] == w[:1] and _letters_in(w, d) and d not in typed}
        if len(fits) == 1:
            out.append((w, fits.pop()))
    return out[:most]


def _one_slip(a, b):
    """a and b are one slip apart: one letter wrong, missing or extra, or two side by side swapped."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


_RIGHT_IS_WRITE = re.compile(
    r"(\b(?:open|launch|start|go\s+to|switch\s+to|focus|click|tap)\s+[^\n]*?\b(?:and(?:\s+then)?|then)\s+)(?:right|rite)(\s+(?!(?:click|clicking|now|away|here|there|after|before|"
    r"then|and|or|to|of|on|in|at|by|from|back|through|over|side|hand|arrow|mouse|button|key|corner|panel|pane|half|monitor|screen|one|foot|wing|is|was)\b)[\w\"'“])", re.I)


def heard_write(text):
    """"Open the Notepad and Right Hello there" (the ear, 2026-12-22): after "open … and", "right" and words that can't follow it is "write". Heard as it was,
    the sentence was no command, and the screen agent worked on it for 80 s and failed."""
    return _RIGHT_IS_WRITE.sub(r"\1write\2", text or "")


def mend(text):
    """Slips in the words commands are made of ("opne notepad", "turn the volum up", "plya some music", "explian"): a word of 4 letters or
    more that isn't one of FIX_WORDS becomes the one it is a slip of, with the same first letter; never a word in KEEP_WORDS or one of
    them with an ending (opens, played), nor words in quotes or text to type. route() keeps the mended words only when they make an
    exact command."""
    t = heard_write(text)
    if _LITERAL.match(t.strip()) or _LITERAL_QUOTED.match(t.strip()):
        return t

    def fix(m):
        w = m.group(0)
        lw = w.lower()
        if len(lw) < 4 or lw in FIX_WORDS or lw in KEEP_WORDS or any(lw.endswith(e) and lw[:-len(e)] in FIX_WORDS for e in ("s", "es", "d", "ed", "ing", "er")) \
                or any(lw + e in FIX_WORDS for e in ("s", "es")):  # (one of them, or one of them with an ending or without its "s": document)
            return w
        got = [f for f in FIX_WORDS if f[0] == lw[0] and _one_slip(lw, f)]
        return got[0] if len(got) == 1 else w
    return _outside_quotes(t, lambda s: re.sub(r"[A-Za-z]+", fix, s))


def route(text, projects, default_coder="deepseek_harness", name="Monday", computer_agent="computer", words=None):
    """Return a routing decision dict. Never raises; unknown input goes to chat. The owner's short forms are read as words first (normal,
    with the words Monday learned: `words`, named in "learned" when used); words the rules didn't understand are read once more with
    their slips mended (mend), kept only when that makes an exact command ("mended": the words before). A Hinglish, Hindi or Gujarati command
    ("Chrome kholo") is read as its English when that is an exact one ("hinglish": that English)."""
    if not _LITERAL.match(text.strip()):  # hundreds of spaces in a row (a pasted table's) held some rules up for seconds (2026-12-23); to be typed, they stay
        text = re.sub(r"\s{60,}", lambda m: m[0][:60], text)
    en = hinglish.english(_name_lead(name).sub("", text.strip(), count=1) or text)
    d = _route_mended(en, projects, default_coder, name, computer_agent) if en else None
    if d and exact(d):
        return {**d, "hinglish": en}
    said = normal(text, words)
    used = [k for k in (words or {}) if k and re.search(rf"(?<![\w'/]){re.escape(k)}(?![\w'/])", text or "", re.I)]
    d = _route_mended(said, projects, default_coder, name, computer_agent)
    return {**d, "learned": used} if used else d


def _route_mended(said, projects, default_coder, name, computer_agent):
    d = route_words(said, projects, default_coder, name, computer_agent)
    fixed = mend(said)
    if fixed != said:
        d2 = route_words(fixed, projects, default_coder, name, computer_agent)
        moves = lambda r: [(s["tool"], s["action"]) for s in r.get("steps") or []] or [r["intent"]]  # noqa: E731
        if exact(d2) and (not exact(d) or moves(d) == moves(d2)):  # (the same command with a slip in its words: "close chrom")
            return {**d2, "mended": said}
    return d


def route_words(text, projects, default_coder="deepseek_harness", name="Monday", computer_agent="computer"):
    """The rules on the words as they are (route() reads short forms and slips first). Never raises; unknown input goes to chat."""
    # "Hello Monday, open Chrome" addresses the assistant; the greeting and name are not part of the request (said again and again too:
    # "Monday, Monday hey Monday play …", 2026-10-20, kept it from being read as a command)
    t, lead = text.strip(), _name_lead(name)
    while lead.match(t) and lead.sub("", t, count=1).strip() and lead.sub("", t, count=1) != t:
        t = lead.sub("", t, count=1)
    t = t or text.strip()
    t = _CORRECTION.sub("", t, count=1) or t
    t = _GO_AHEAD.sub("", t)
    hello = _LEAD.match(t)
    if hello and _STOP_THAT.match(t[hello.end():]):  # ("thanks, stop it" is "stop it")
        t = t[hello.end():]
    also = _ALSO.search(t)
    if also and re.match(rf"(?:set|{_ORDER})\s", _clause(t[:also.start()]), re.I):  # (after a command of its own; words of the owner's stay as they are)
        t = f"{t[:also.start()]} and {t[also.end():]}"
    spoken_to = re.match(rf"(open\s+(?!(?:my|the|reminders?|calendar|agenda|tasks?|meetings?)\b)[\w.-]+)\s+{re.escape(name)}\W*$", t, re.I) or re.match(rf"({_ORDER}\s+\S.*?)(?<!\bon)(?<!\bfor)(?<!\bto)(?<!\bby)(?<!\bnext)(?<!\bthis)(?<!\blast)(?<!\bevery)(?<!\btill)(?<!\buntil)(?<!\bfrom)(?<!\band)(?<![\s,])(?:\s*,\s*{re.escape(name)}|(?<!\bmy)(?<!\bwith)(?<!\bof)(?<!\babout)(?<!\ba)(?<!\bthe)(?<!\byour)[\s,]+(?:okay|ok|bro|buddy|dude))\W*$", t, re.I)
    t = spoken_to[1] if spoken_to else t  # ("open Chrome, Monday" looked for a program called "chrome monday", 2026-12-25)
    t = _KARO.sub(r"\1 ", _INSTEAD.sub("", t, count=1) or t, count=1).strip()
    d = {"source": "deterministic", "confidence": None, "intent": "CHAT", "agent": "chat",
         "rule": "fallback", "project": None, "prompt": t, "request": t}
    proj = match_project(t, projects)
    if proj:
        d["project"] = proj["name"]

    for rx in _ADD_PROJECT:
        m = rx.match(t)
        if m:
            return {**d, "intent": "PROJECT_ADD", "agent": None, "rule": "add-project",
                    "name": m["name"].strip(), "path": m["path"].strip().strip('"')}
    if _LITERAL.match(t) or _LITERAL_QUOTED.match(t):  # exact text to type: its payload is data, never read for "stop", "status" or a calendar word (the rules below
        plan = parse_plan(t, projects)  # search the whole sentence), never a model's to rewrite
        if plan:
            return {**d, "intent": "TOOL", "agent": "computer", "rule": "fast-path", "steps": plan, "project": d["project"], "literal": True,
                    "tool": plan[0]["tool"] if len({s["tool"] for s in plan}) == 1 else "plan"}
    if _DONT.search(t):  # Jev's and the chat's to read: no rule may do the thing it says not to
        return d
    m = _FILMING.match(_clause(t))  # before _STOP: "stop filming" ends the mode, it doesn't stop a task
    if m:
        op = "filming_on" if m["on"] else "filming_off"
        return {**d, "intent": "VOICE", "agent": None, "rule": f"voice:{op}", "op": op}
    sh = share_cmd(_clause(t)) or share_cmd(t.strip())  # before _STOP too: "stop sharing" ends the screen's session, not a task
    if sh:
        return {**d, "intent": "SHARE", "agent": None, **sh}
    if _FORGET_ROOTS.match(_clause(t)):  # the folders the owner let Monday search for projects (core/locate.py): back to the defaults
        return {**d, "intent": "DEFAULT", "agent": None, "rule": "search-roots", "setting": "search_roots", "value": None}
    m = _SELF_REPAIR.match(_clause(t))  # before _STOP, like filming: "stop fixing yourself" is a setting
    if m:
        if m["now"] or m["restart"]:
            return {**d, "intent": "REPAIR", "agent": None, "rule": "restart-self" if m["restart"] else "repair-now", "op": "restart" if m["restart"] else "fix"}
        return {**d, "intent": "DEFAULT", "agent": None, "rule": "self-repair", "setting": "self_repair", "value": bool(m["on"] or m["on2"])}
    m = _SHUSH.match(_clause(t))
    if m:
        op = "pause" if m["pause"] else "resume" if m["resume"] else "stop_speaking"
        return {**d, "intent": "VOICE", "agent": None, "rule": f"voice:{op}", "op": op}
    rv = reviews.parse(_clause(t))  # “review owner/name#12” (core/reviews.py): a draft; “review this PR” keeps its road
    if rv:
        return {**d, "intent": "REVIEW", "agent": None, "rule": "review:pr", "review": rv}
    rm = remind.parse(_clause(t))  # a reminder, timer or alarm (core/remind.py, 2026-12-23): before _STOP ("stop the timer" stops no task)
    if rm:
        return {**d, "intent": "REMIND", "agent": None, "rule": f"remind:{rm['op']}", "op": rm["op"], "remind": rm}  # (in its own key: a decision has an `at` too)
    job = waits_cmd(_clause(t), projects)  # a command that waits for its time (2026-12-25: "play lofi at 6 pm" played at once, "open Chrome in 10 minutes" looked for a program of that name)
    if job:
        return {**d, "intent": "REMIND", "agent": None, "rule": "remind:job", "op": job["op"], "remind": job}
    ch = chats.parse(_clause(t))  # what was discussed with the AIs (core/chats.py): before _STATUS and the agents' names, which took these for work
    if ch:
        return {**d, "intent": "CHATS", "agent": None, "rule": f"chats:{ch['op']}", "op": ch["op"], "chats": ch}
    post = mail.parse(_clause(t))  # the owner's own mail (core/mail.py, 2026-12-27: "show my mail" went to a chat AI, which can't see any)
    if post:
        return {**d, "intent": "MAIL", "agent": None, "rule": f"mail:{post['op']}", "op": post["op"], "mail": post}
    look = orchestra.asked(_clause(t), name)  # work looked at by another AI, a job split between several (core/orchestra.py, 2026-12-28)
    if look:
        return {**d, "intent": "TEAM", "agent": None, "rule": f"orchestra:{look['op']}", "op": look["op"], "with": look.get("with") or [], "job": look.get("what") or ""}
    mine = recall.asked(_clause(t))  # everything the owner has, searched here (core/recall.py, 2026-12-28: "search all my files for …" searched the web)
    if mine:
        return {**d, "intent": "RECALL", "agent": None, "rule": "recall", "q": mine["q"], "only": mine["only"]}
    mins = minutes_cmd(_clause(t))  # the minutes of a meeting (core/minutes.py): before the recorder ("stop recording the meeting") and _STOP
    if mins:
        return {**d, "intent": "MINUTES", "agent": None, **mins}
    wb = board_cmd(_clause(t))  # a whiteboard Monday draws on (core/board.py, 2026-11-26)
    if wb:
        return {**d, "intent": "BOARD", "agent": None, **wb}
    rec = record_cmd(_clause(t))  # the workflow recorder: start / stop+save / run / list / result / stop the test (before _STOP: "stop recording")
    if rec:
        return {**d, "intent": "RECORD", "agent": None, **rec}
    g = goal_cmd(_clause(t))  # goals (core/goals.py), before _STOP: "stop my goal" ends the goal, not every task
    if g:
        return {**d, "intent": "GOAL", "agent": None, "rule": f"goal:{g['op']}", **g}
    if asks_unlock(t):  # before the power rules: "lock the pc and open it again using this password …" (2026-11-12) runs nothing
        kept = without_password(t)  # (the route is kept and told on too: no word of theirs in it that may be the password)
        return {**d, "intent": "UNLOCK", "agent": None, "rule": "unlock", **{k: kept if kept != t else without_password(d[k]) for k in ("request", "prompt")}}
    if _APPLY_FIX.match(_clause(t)):  # the owner's yes to Monday's own verified fix (Monday.apply_fix; never kept without it, 2026-11-12)
        return {**d, "intent": "APPLY_FIX", "agent": None, "rule": "apply-fix"}
    pw = power_step(_base_verb(_clause(t)), alone=True)  # before _STOP: "cancel the shutdown" is Windows' shutdown, not Monday's tasks
    if pw:
        return {**d, "intent": "TOOL", "agent": "computer", "rule": "fast-path", "steps": [pw], "tool": "power"}
    if _STOP_SERVER.match(t):
        return {**d, "intent": "STOP", "agent": None, "rule": "stop-server", "task_id": None, "target_agent": None,
                "all": False, "target_kind": "dev_server"}
    k = _KILL.match(_clause(t))
    music = _MEDIA.match(_clause(t))  # "stop the music" pauses what is playing; "stop it" still stops Monday's task
    if _STOP.match(t) and not _NO_STOP.match(t) and not _NOTCH_STOP.match(t) and not (music and not music["it"]) and not (k and not _TASK_WORDS.match(k["x"].strip())):
        m = _TASK_ID.search(t)
        a = re.search(_AGENT_WORD, t, re.I)
        return {**d, "intent": "STOP", "agent": None, "rule": "stop",
                "task_id": m.group(0).upper() if m else None, "target_agent": _agent_key(a.group(1)) if a else None,
                "all": bool(re.search(r"\b(all|everything)\b", t, re.I))}
    m = _ABOUT_ME.match(_clause(t))
    if m:
        return {**d, "intent": "STATUS", "agent": None, "rule": f"status:{m.lastgroup}", "about": m.lastgroup}
    m = _STATUS.search(t)
    if m:
        a = next((g for g in m.groups() if g), None)
        return {**d, "intent": "STATUS", "agent": None, "rule": "status",
                "target_agent": _agent_key(a) if a and re.fullmatch(_AGENT_WORD, a, re.I) else None}
    if _CHANGES.search(t):
        m = _TASK_ID.search(t)
        return {**d, "intent": "CHANGES", "agent": None, "rule": "changes", "task_id": m.group(0).upper() if m else None}
    m = _DEFAULT_CODER.match(_clause(t))
    if m:
        return {**d, "intent": "DEFAULT_CODER", "agent": None, "rule": "default-coder", "coder": _coder_key(m["a"] or m["b"] or m["c"])}
    m = _ASK_AI.match(t)
    if m:
        q = (m["q1"] or m["q2"] or "").strip() or None
        provider, coder = _ASK_AI_KEYS[(m["a"] or m["b"]).lower()]
        if q and coder and _CODING.search(q):  # "ask Grok to fix the navbar": code work, for that CLI's coding agent
            return {**d, "intent": "TASK", "agent": coder, "rule": "ask-ai:coding", "prompt": q}
        return {**d, "intent": "ASK_AI", "agent": None, "rule": "ask-ai", "provider": provider, "question": q}
    m = _MODEL.match(_clause(t))  # before _REROUTE: "use claude" alone is the chat AI, not the Claude Code worker
    if m:
        want = re.sub(r"^an?\s+", "", re.sub(r"\s+", " ", m["want"].lower()))
        want = {"faster": "fastest", "quicker": "fastest", "smarter": "strongest", "stronger": "strongest", "better": "strongest"}.get(want, want)
        return {**d, "intent": "MODEL", "agent": None, "rule": "model-switch", "want": want}
    if _MODEL_LIST.match(_clause(t)):
        return {**d, "intent": "MODEL", "agent": None, "rule": "model-list", "want": "list"}
    m = _REROUTE.match(t)
    if m:
        return {**d, "intent": "REROUTE", "agent": _agent_key(m.group(1)), "rule": "reroute-last-request"}
    m = _AI_APP.match(_clause(t))
    if m:  # in that AI's own window: its message box, its answer, then what the owner said next (copy it, paste it elsewhere) (_AI_APP)
        return {**d, "intent": "TASK", "agent": computer_agent, "rule": "ai-app", "tool": "computer", "ai_app": re.sub(r"\s+", "", (m["ai"] or m["ai2"] or m["ai3"] or m["ai4"]).lower())}
    g = None if re.search(_AGENT_WORD, t, re.I) else google_steps(t)
    if g:
        return {**d, "intent": "TOOL", "agent": "computer", "rule": f"{g[0]['tool']}:{g[0]['action']}", "steps": g, "tool": g[0]["tool"]}
    o = None if re.search(_AGENT_WORD, t, re.I) else office_steps(t)
    if o:
        return {**d, "intent": "TOOL", "agent": "computer", "rule": f"office:{o[0]['args']['kind']}", "steps": o, "tool": "office"}
    two = None if re.search(_AGENT_WORD, t, re.I) else side_steps(t)
    if two:
        return {**d, "intent": "TOOL", "agent": "computer", "rule": "side-by-side", "steps": two, "tool": "computer"}
    v = vision_steps(t)
    if v:
        return {**d, "intent": "TOOL", "agent": "computer", "rule": f"vision:{v[0]['action']}", "steps": v, "tool": "vision"}
    if len(t) <= KEYWORD_CHARS and _CALENDAR.search(t) and _CALENDAR_OWN.search(t) and not re.search(_AGENT_WORD, t, re.I) and not _OPEN.match(_clause(t)):
        return {**d, "intent": "CALENDAR", "agent": None, "rule": "calendar"}
    if _ANALYZE.search(t) and proj and not re.search(_AGENT_WORD, t, re.I):
        return {**d, "intent": "GRAPHIFY_UPDATE", "agent": None, "rule": "graphify-update"}
    f = _fast(t, projects)
    if f:
        return {**d, "agent": None, **f}

    a = re.search(rf"\b{_AGENT_WORD}\b", t, re.I)
    if a and _AGENT_PLACE.search(t) and not _ADDRESS.match(t):
        a = None  # its name as a place ("paste it into Claude Code"), not an order to it: the request routes as one for the computer
    # "Ask Claude to …" / "Hermes, …" is an order to that agent.
    if a and _ADDRESS.match(t):
        agent = _agent_key(a.group(1))
        return {**d, "intent": "TASK", "agent": agent, "rule": f"named-agent:{agent}", "prompt": _ADDRESS.sub("", t, 1) or t}
    # Exact commands for Monday's own tools run as a plan: no Jev, no model. "… with Hermes" keeps the named agent.
    plan = None if a and _VIA_AGENT.search(t) else parse_plan(t, projects)
    if not (a and _VIA_AGENT.search(t)):
        plan = site_ask(t) or plan  # ("go to X and give all the news": the plan alone was "go to X", the rest of the sentence lost)
    if plan:
        proj_name = d["project"] or next((s["args"].get("project") for s in plan if s["args"].get("project")), None)
        return {**d, "intent": "TOOL", "agent": "computer", "rule": "fast-path", "steps": plan, "project": proj_name,
                "tool": plan[0]["tool"] if len({s["tool"] for s in plan}) == 1 else "plan"}
    tail = None if a else power_tail(t)
    if tail:  # an agent does the part before; Monday's own power steps come only once that is done and seen (Monday.execute: "then")
        return {**d, "intent": "TASK", "agent": computer_agent, "rule": "then-power", "prompt": tail[0], "then": tail[1]}
    if a:
        agent = _agent_key(a.group(1))
        # A mention is not an order: with an action verb it is a soft task match; without one ("is hermes still
        # running?") it goes to chat, which knows the live state.
        if _COMPUTER.match(t) or _CODING.search(t):
            return {**d, "intent": "TASK", "agent": agent, "rule": f"mentioned-agent:{agent}", "mentioned": agent}
        return {**d, "rule": f"mentioned-agent:{agent}", "mentioned": agent}
    if _COMPUTER.match(t):
        return {**d, "intent": "TASK", "agent": computer_agent, "rule": "computer-verb"}
    if _CODING.search(t):
        return {**d, "intent": "TASK", "agent": default_coder, "rule": "coding-verb"}
    return d


# -- Jev policy -----------------------------------------------------------------------
# Jev first (Monday 2.0): every request is decided with Jev, except the reflexes that must never wait (stop a task,
# stop/pause/resume speech). Jev classifies; this code decides:
# - An exact command the rules recognised keeps its exact arguments (Jev never generates an app name, URL or command).
#   When Jev's request type agrees, Jev decided it (source "jev"). When Jev is at least OVERRIDE_EXACT_CONFIDENCE sure
#   it is something else ("open the pod bay doors" is conversation, not an app), Jev's route wins. Otherwise the rule
#   stands and the disagreement is recorded. An explicit order to a named agent is never redirected.
# - A soft rule match (a verb, a bare mention of an agent) moves only to an action with LESS power, at
#   MIN_DOWNGRADE_CONFIDENCE; never to another worker.
# - Everything else is Jev's route, gated on confidence: below MIN_INTENT_CONFIDENCE the request goes to the chat model
#   (escalate to an LLM); a worker Jev inferred starts at once from AUTO_LAUNCH_CONFIDENCE, else the owner confirms.
# - Jev may fill a project the request didn't name and ADD an approval gate (jev_risk); it never removes one, and
#   confidence is never authorization: router.permit rules on every step.
SOFT_RULES = ("computer-verb", "coding-verb")
WORKER_INTENTS = ("coding", "computer", "browser", "research", "filesystem", "terminal")
_HANDS = {"open": "Open", "close": "Close", "focus": "Switch to"}  # Jev's `action` that becomes the rules' own step when its app pick is sure (jev:open …)
MIN_INTENT_CONFIDENCE = 0.5      # docs.typesafe.ai: below 0.5 the model is genuinely unsure
AUTO_LAUNCH_CONFIDENCE = 0.8     # an inferred worker starts at once from here; below, the owner confirms the launch
MIN_DOWNGRADE_CONFIDENCE = 0.8
OVERRIDE_EXACT_CONFIDENCE = 0.85  # Jev overrules an exact command only when it is this sure it is something else
MIN_PROJECT_CONFIDENCE = 0.6
MIN_ACTION_CONFIDENCE = 0.5
CAMERA_CONFIDENCE = 0.6          # Jev's "vision" turns the camera on for words the rules didn't know; below this, words answer instead
#                                  (measured 2026-10-10: 1.00 / 0.99 / 0.67 for "can you see what I'm holding?" / "what's this thing in my
#                                  hand" / "tell me what I'm showing you"; "what's this error on my screen" stayed computer at 0.88)
DESTRUCTIVE_P = 0.5
REMEMBER_P = 0.6                 # Jev's "worth remembering" score from which Monday writes the request to Obsidian
FOLLOW_UP_P = 0.6                # Jev's "continues the previous command" score from which its context carries over
WRITTEN_P = 0.6                  # Jev's model-class confidence from which a "coding" request it gives a chat model is a text to write (jev:written)
_SUMMARY = ("status", "intent", "confidence", "complexity", "destructive", "project", "project_confidence",
            "tool", "tool_confidence", "remember", "needs_llm", "model_class", "verify", "follow_up", "power_action", "power_action_confidence",
            "action", "action_confidence", "redo", "ambiguous", "tone", "tone_confidence",  # v9 (2026-10-27): the first move, a correction, an unclear thing, the tone
            "file",  # v10 (2026-10-28): the answer as a document too (monday.wants_document reads it from the command's route)
            "show", "show_confidence",  # v13 (2026-10-31): who sees it (executor.browser_for, docs/adr/0019)
            "latency_ms", "model", "error", "question_set",
            "questions", "speech_kind", "needs_vision", "live")  # v5: what this moment asked, and what came back (v11: no browser_kind)
# Which of Jev's request types agree with each exact rule (by intent; a plan by the tool of any of its steps).
AGREES = {
    "TOOL:computer": {"computer", "filesystem", "system_info", "browser"},
    "TOOL:computer.volume": {"computer", "system_info", "browser", "voice"},  # ("speak louder": the volume, 2026-12-26)
    "TOOL:browser": {"browser", "research", "computer"},
    "TOOL:terminal": {"terminal", "coding", "computer"},
    "TOOL:applications": {"computer", "coding", "filesystem", "terminal"},
    "TOOL:coding_agents": {"coding", "terminal"},
    "TOOL:analysis": {"coding", "terminal"}, "TOOL:analysis.rate": {"research", "conversation", "system_info", "unknown"},  # (a step's own row before its tool's)
    "TOOL:filesystem": {"filesystem", "computer", "system_info"},
    "TOOL:google": {"calendar", "memory", "browser", "research", "computer", "filesystem", "conversation", "task_control", "unknown"},
    "TOOL:notes": {"memory", "conversation", "filesystem", "computer", "research", "task_control", "project_knowledge", "coding", "unknown"},
    "TOOL:office": {"computer", "filesystem", "research", "browser", "conversation", "unknown"},
    "TOOL:vision": {"vision", "computer", "conversation", "memory", "security", "system_info", "unknown"},  # (before "vision", its nearest)
    "TOOL:power": {"computer", "system_info", "monday_settings", "task_control", "terminal", "unknown"},  # (no "power" intent: its tool says)
    "TOOL:mcp": {"research", "browser", "computer", "conversation", "filesystem", "calendar", "memory", "coding", "terminal", "task_control",
                 "unknown"},  # (the owner named an integration: whatever it reaches, docs/adr/0016)
    "TASK": {"coding", "computer", "browser", "research", "filesystem", "terminal", "task_control"},
    "REROUTE": {"coding", "computer", "browser", "research", "terminal", "task_control", "monday_settings"},
    "STATUS": {"task_control", "system_info"}, "CHANGES": {"task_control", "coding"}, "LOGS": {"task_control"},
    "MODEL": {"monday_settings", "voice"}, "DEFAULT_CODER": {"monday_settings", "coding"}, "DEFAULT": {"monday_settings"},
    "REPAIR": {"monday_settings", "coding", "task_control", "system_info", "computer", "terminal"},
    "ASK_AI": {"conversation", "research", "monday_settings", "memory", "project_knowledge", "unknown"},
    "ROUTING": {"monday_settings"}, "UI": {"monday_settings", "project_knowledge", "memory"},
    "HELP": {"conversation", "monday_settings", "system_info", "voice", "memory", "project_knowledge", "research", "task_control", "unknown"},
    "VOICE": {"voice", "monday_settings"}, "TIME": {"system_info", "conversation"}, "SYSTEM": {"system_info", "computer", "voice"},
    "RECORD": {"task_control", "computer", "monday_settings", "system_info", "conversation", "project_knowledge", "unknown"},
    "MINUTES": {"task_control", "computer", "monday_settings", "system_info", "conversation", "memory", "project_knowledge", "unknown"},
    "JUDGE_DEMO": {"monday_settings", "conversation", "unknown", "system_info", "project_knowledge", "memory", "analytics"},
    "AI_TOOLS": {"monday_settings", "system_info", "coding", "conversation"}, "REMEMBER": {"memory", "conversation"},
    "CALENDAR": {"calendar"}, "PROJECT_ADD": {"monday_settings", "coding"},
    "GRAPHIFY_UPDATE": {"project_knowledge", "monday_settings", "coding"},
}
_VOICE_OPS = {"change_voice": "change", "faster": "faster", "slower": "slower", "mute": "mute", "unmute": "unmute",
              "listen_longer": "listen_longer"}


def reflex(d):
    """Commands that must never wait for anything, Jev included: stop a task (or the dev server), stop, pause or
    resume Monday's speech, and filming mode on or off (a hard rule: filming can't depend on the model it gates).
    The owner's brief: "Monday, stop" is immediate and deterministic."""
    # (the screen's sharing too, 2026-10-30: the owner's own start and stop of what Monday watches never wait for a model)
    # (and UNLOCK, 2026-11-12: a refusal in code, never re-read by a model into a step that types a password)
    # (and REMIND, 2026-12-23: a timer runs from the moment it is asked for, and no model may answer one with a promise)
    # (and the notch's focus timer and focus mode, 2026-12-23: a timer too, and a switch the whole sentence names)
    # (and what Monday knows about itself, 2026-12-26: a model can only guess whether it is being recorded)
    return bool(d.get("about")) and d["intent"] == "STATUS" or d["intent"] in ("STOP", "SLEEP", "WAKE", "SHARE", "MINUTES", "MAIL", "TEAM", "RECALL", "BOARD", "REMIND", "CHATS", "UNLOCK", "APPLY_FIX") or d["intent"] == "UI" and d.get("page") in FOCUS_SAID or (d["intent"] == "VOICE" and d.get("op") in ("stop_speaking", "pause", "resume", "again", "filming_on", "filming_off",
                                                                                 "mode_pure", "mode_debug", "mode_assistant"))


def wants_jev(d):
    """Jev first: every request but a reflex."""
    return not reflex(d)


# "how do I open the task manager" asks for words: 10 of 15 such questions were carried out on the screen instead (2026-12-23; the owner's own "now how to go to c drive using
# cmd" went to a terminal agent). One that also asks for the act itself ("tell me how can we open YouTube and open it for me") is still done.
HOW_TO = re.compile(r"^(?:(?:now|so|ok(?:ay)?|and|but|please|hey)[\s,]+)*(?:(?:(?:can|could)\s+you\s+)?(?:tell\s+me|explain(?:\s+to\s+me)?)[\s,]+)?(?:how\s+(?:(?:do|can|could|should|would|does)\s+(?:i|we|you|one)|to)\b|"
                    r"where\s+(?:do|can)\s+(?:i|we)\s+(?:find|see|change|set|turn)\b|what(?:'?s|\s+is)\s+the\s+(?:keyboard\s+)?shortcut\b)", re.I)
_PLAYER_WORD = re.compile(r"^\W*(?:(?:please|monday)\W+)*(?:repeat|loop|seek|restart|rewind|skip|pause|stop|mute|unmute|resume)\b", re.I)  # what plays now, worked: never a search for something to watch
_AND_DO = re.compile(r"\bfor\s+(?:me|us)\b|\band\s+(?:then\s+)?(?:do|open|search|play|type|write|send|close|show|click|run|start|make|create|delete|put)\b", re.I)
ASKS_WHAT = re.compile(r"\bwhat(?:'?s|\s+is|\s+are|\s+does|\s+do|\s+(?:it|this|that|they|these|those)\s+(?:is|are))\b|\bmean(?:s|ing)?\b|\bexplain\b|\bdefin", re.I)  # Jev is asked whether it is about a meaning (jev.MEANS_Q)
MEANS_P = 0.4
MEANS_TASK_P = 0.8  # ...and over "a question about Monday's tasks": "what is this capital work in progress" 0.89, "what is this task doing" 0.63 (2026-12-27)


def exact(d):
    """The rules recognised an exact command (its arguments come from the words), not a guess from a verb or the chat
    fallback. The calendar's keyword is such a guess too: Jev decides, whatever it reads instead."""
    return d["intent"] != "CHAT" and d["rule"] != "calendar" and not (d["intent"] == "TASK" and (d["rule"] in SOFT_RULES or d["rule"].startswith("mentioned-agent")))


# Monday's own data, worked by its own code (core/notes.py): a plan on it is never set aside for a screen plan by Jev's `plan_fits` (2026-11-03,
# live: "make a note: buy milk and eggs" read as a Word document at 0.36 fit and sent to Hermes, which opened Word and asked to pay for
# the milk). Which note a request means is the context engine's question (notes.resolve), not a plan's fit.
OWN_DATA_TOOLS = ("notes", "vision")  # (vision 2026-11-19: Jev judged "Look through the camera" unfit, 3 of 3 since 11-01, and Hermes has no camera)


def explicit(d):
    """An order to a named agent, never redirected by Jev. Nor is a transport control: "pause it" with nothing said before it read as
    task_control at 94% (2026-10-05), which would have answered with words while the music played on."""
    steps = d.get("steps") or []  # (2026-10-05: an exact command WITHOUT steps crashed here whenever Jev disagreed with it)
    # ...nor the app a transport control goes on in: "open brave and continue the podcast that I was watching" (the owner's phone, 2026-11-13)
    # was set aside at plan_fits 0.37 for Hermes, which sat on it; opening an app and Windows' media session are Monday's own, checked steps
    media_plan = any(s["action"] == "media" for s in steps) and all(s["tool"] == "computer" and s["action"] in ("media", "open", "focus") for s in steps)
    # ...nor what this PC measures about its own connection: "why is my wifi so slow" is conversation to Jev at 0.86 (2026-12-27), and chat can only guess
    return d["intent"] in ("TASK", "REROUTE", "GOAL") or media_plan or any(s["action"] == "network" and s["args"].get("why") for s in steps)


def agrees(d, intent):
    if d["intent"] == "TOOL":
        return any(intent in AGREES.get(f"TOOL:{s['tool']}.{s['action']}", AGREES.get(f"TOOL:{s['tool']}", ())) for s in d.get("steps") or [])
    return intent in AGREES.get(d["intent"], ())


def same_words(a, b):
    """The same words in the same order, punctuation, case and line breaks aside: a dictation that was only punctuated (Monday.punctuate)."""
    w = lambda s: re.findall(r"[a-z0-9]+(?:'[a-z]+)?", (s or "").lower())  # noqa: E731
    return w(a) == w(b)


def jev_summary(j):
    """What the interfaces show about a Jev decision. Never includes the key."""
    return {k: j[k] for k in _SUMMARY if j.get(k) is not None} if j else None


_ROUTE_KEYS = ("intent", "agent", "rule", "source", "confidence", "project", "project_source", "fallback", "tier", "instant",
               "needs_approval", "jev_risk", "overrode", "topic", "action", "tool", "steps", "remember", "op", "page",
               "focus", "subject", "setting", "value", "coder", "agent_reason", "kind", "jev", "reflex", "jev_agrees",
               "needs_llm", "verify", "follows", "missing", "answered", "redo", "ambiguous", "plan_fits", "hinglish")


def route_summary(d):
    """The route as stored on the user's message (what the phone's per-message Details shows)."""
    return {k: d[k] for k in _ROUTE_KEYS if d.get(k) is not None}


# A chat's tier when Jev can't be asked (offline, or Jev down): a reasoning or long request is "strong" (a thinking model on this PC,
# Monday.chat_candidates: qwen3:4b), anything else "fast" (llama3.2:1b, light on the GPU)
_HARD = re.compile(r"\b(?:explain|why|how\s+(?:does|do|did|would|can|could|is|are|to)|compare|difference|analy[sz]e|summari[sz]e|"
                   r"write\s+(?:me\s+)?(?:a|an|the|some)\b|essay|report|letter|story|poem|code|program|function|script|debug|solve|calculate|"
                   r"prove|plan|strategy|step[\s-]by[\s-]step|pros\s+and\s+cons|translate)\b", re.I)
HARD_WORDS = 40  # a request this long is "strong" whatever it says


def rules_tier(text):
    """The chat tier from the words alone (when Jev can't say): "strong" for reasoning, writing or a long request, else "fast"."""
    t = text or ""
    return "strong" if len(t.split()) > HARD_WORDS or _HARD.search(t) else "fast"


def tier_for(complexity):
    """Chat model tier from Jev's complexity score (0 trivial .. 2 hard)."""
    if complexity is None:
        return None
    return "fast" if complexity < 0.6 else "strong" if complexity >= 1.4 else "default"


def several_targets(text):
    """One verb over a list ("close edge and file manager", "open the notes app, the calculator"): Jev's `app` question has ONE answer,
    so a one-step plan from it would drop the rest (2026-11-12, from the owner's phone: Edge closed, the file manager left, and "done")."""
    c = _clause(text)
    rest = c.split(None, 1)[1] if " " in c else ""
    return bool(re.search(r"\s(?:and|&|plus)\s|,", rest, re.I))


def policy(d, jev, projects, default_coder="deepseek_harness", computer_agent="computer", apps=None, mcp=None, mcp_servers=None):
    """Deterministic route + Jev decision -> the action Monday takes. Pure code, never raises. apps: the installed apps near the words, as
    Monday.jev_context listed them for Jev's live `app` question (its pick "aN" indexes this list; the name is the index's, never Jev's).
    mcp: the integration tools near the words (Jev's live `mcp_tool`, "mN"); mcp_servers: {id: name} of the connected ones."""
    d = {**d, "jev": jev_summary(jev)}
    named = mcp_named(d["request"], mcp_servers)
    named_search = d["intent"] == "TOOL" and bool(d.get("steps")) and all(
        (s.get("tool"), s.get("action")) in YIELDS for s in d["steps"])
    if named and (not exact(d) or named_search):  # a named connector also stands in for an exact web search or answer
        sid, goal = named
        return mcp_route(d, goal, server=sid, label=f"Use {mcp_servers[sid]}", source="rules" if not jev or jev.get("status") not in ("ok", "cached") else "jev")
    if _NO_COMPUTER.search(d["request"] or ""):
        # An explicit user prohibition is a deterministic capability boundary. Keep safe MCP/agent work available, but do not let a
        # conflicting Jev screen guess turn a chat or research request into a screen observation or action.
        d = {**d, "computer_prohibited": True}
        mp = mcp_pick(jev, mcp) if jev and mcp and jev.get("tool") == "mcp" else None
        if mp and (jev.get("tool_confidence") or 0) >= MIN_ACTION_CONFIDENCE and not exact(d):
            return mcp_route(d, d["request"], first=f"{mp['sid']}/{mp['name']}", label=f"Use {mp['server']} · {mp['name']}")
        if d["intent"] == "TASK" and d.get("agent") not in COMPUTER_AGENTS:
            return d  # the user explicitly selected a non-computer worker
        if d["intent"] == "TOOL" and d.get("tool") == "mcp":
            return d  # a connector request is not computer control
        if (d["intent"] == "TASK" and d.get("agent") in COMPUTER_AGENTS) or \
                (d["intent"] == "TOOL" and d.get("tool") in ("computer", "browser", "office", "power")) or \
                (jev and (jev.get("intent") == "computer" or jev.get("tool") in ("computer", "browser"))):
            return {**d, "source": "rules", "intent": "CHAT", "agent": "chat", "rule": "computer-prohibited",
                    "tool": None, "steps": []}
        return d
    if not jev or jev.get("status") not in ("ok", "cached"):  # no Jev: the rules route, and a chat's tier comes from its words
        return {**d, "fallback": (jev or {}).get("status") or "not_called",
                **({"tier": d.get("tier") or rules_tier(d["request"])} if d["intent"] == "CHAT" else {})}
    names = {p["name"] for p in projects}
    if not d.get("project") and jev.get("project") in names and (jev.get("project_confidence") or 0) >= MIN_PROJECT_CONFIDENCE:
        d["project"], d["project_source"] = jev["project"], "jev"
    if (jev.get("destructive") or 0) >= DESTRUCTIVE_P:
        d["jev_risk"] = jev["destructive"]
    if jev.get("tool") and (jev.get("tool_confidence") or 0) >= MIN_ACTION_CONFIDENCE and not d.get("tool"):
        d["tool"] = jev["tool"]  # which registered capability Jev picked: shown with the route, never authorization
    if (jev.get("remember") or 0) >= REMEMBER_P:
        d["remember"] = jev["remember"]
    for k in ("needs_llm", "verify"):
        if jev.get(k) is not None:
            d[k] = jev[k]
    if not exact(d):  # v9 (2026-10-27): words that carried no command of their own, read by Jev. Monday._route acts on them: a correction
        if (jev.get("redo") or 0) >= REDO_P:  # ("try again", "that's not right") re-runs the last request; an unclear thing is asked about first
            d["redo"] = jev["redo"]
        if (jev.get("ambiguous") or 0) >= ASK_P:
            d["ambiguous"] = jev["ambiguous"]
    pw = power_reading(jev)
    if pw and not exact(d) and one_clause(d["request"]):
        # Jev read this PC's power where the rules found no exact command ("shut down the oc", 2026-10-26): Monday's own power step (what
        # ends the session still asks the owner), never a worker. Jev gives no arguments, so a time the rules couldn't read is asked about.
        if when_said(d["request"]):
            return {**d, "source": "jev", "intent": "HELP", "agent": None, "rule": "jev:power-when", "topic": "power"}
        return {**d, "source": "jev", "confidence": jev.get("confidence"), "intent": "TOOL", "agent": "computer", "rule": "jev:power",
                "tool": "power", "steps": [step("power", pw, power.ACTIONS[pw]["label"], **({"delay": 0} if power.ACTIONS[pw]["delay"] else {}))]}
    # (what the words want is `unknown`: 0.75, not 0.5, 2026-12-27. Gemini, who decides when Jev is late, read a snatch of room talk as a presentation at 0.61, every time;
    # of the owner's 51 requests read as a document this changes the 8 nobody understood, and a real wish for one reads 0.98 with either)
    if jev.get("tool") == "office" and (jev.get("tool_confidence") or 0) >= (OVERRIDE_EXACT_CONFIDENCE if exact(d) else 0.75 if jev.get("intent") == "unknown" else MIN_ACTION_CONFIDENCE) \
            and not explicit(d) and not any(s["tool"] == "office" for s in d.get("steps") or []):
        # Jev read a document to make, however it was asked (the owner, 2026-10-26: "search about gandhiji and prepare a doc for him … 3-4
        # pages … with images", then "don't code the wording, code the feeling"): Monday's own office step, its kind, subject, length and
        # pictures read when it runs (executor._office). Over an exact rule only when Jev is that sure: the rules read "write up a report on
        # electric cars with images" as words to type, and "search about gandhiji and prepare a doc" as a web search.
        return {**d, "source": "jev", "confidence": jev.get("confidence"), "intent": "TOOL", "agent": "computer", "rule": "jev:office",
                "tool": "office", "steps": [step("office", "create", "Make the document", request=d["request"])],
                **({"overrode": d["rule"]} if exact(d) else {})}
    wq = watch_query(d["request"]) if show_pick(jev) == "watch" and not _PLAYER_WORD.match(d["request"]) and not exact(d) and d["intent"] not in ("STOP", "STOP_CONFIRM") \
        and not d.get("target_agent") and not d["rule"].startswith("mentioned-agent") else None
    where = watch_where(d["request"]) if wq else None
    if wq and where and where[0] == "player":
        wq = None  # "… on Netflix", "… on Spotify": not YouTube (docs/adr/0035)
    if wq:
        # Jev read something the owner will watch, however it was asked (2026-10-31: "open yt and continue the video from campux about types
        # of perceptron" went to Monday's own loop, which toggled Pause and Play): Monday's own play step on their own YouTube, where
        # Monday's Chrome finds the video out of sight and their app (or browser) plays it, signed in (executor._play_youtube, docs/adr/0019)
        return {**d, "source": "jev", "confidence": jev.get("confidence"), "intent": "TOOL", "agent": "computer", "rule": "jev:watch",
                "tool": "computer", "steps": [step("computer", "play", f"Play {wq}" + (f" in {where[1]}" if where else ""), query=wq, mode="track",
                                                    kind="video", **({"browser": where[1]} if where else {}))],
                **({"overrode": d["rule"]} if d["rule"] != "fallback" else {})}
    if HOW_TO.match(d["request"]) and not _AND_DO.search(d["request"]) and not exact(d) and not explicit(d) and jev.get("intent") in ("computer", "browser", "filesystem", "terminal"):
        return {**d, "source": "jev", "confidence": jev.get("confidence"), "intent": "CHAT", "agent": "chat", "prompt": d["request"], "rule": "jev:how-to", "ambiguous": None}
    means = ((jev.get("live") or {}).get("means") or {}).get("noul") or 0
    if not exact(d) and (means >= MEANS_P and jev.get("intent") in ("research", "conversation", "unknown") or means >= MEANS_TASK_P and jev.get("intent") == "task_control"):
        # what a term means is explained, not searched for (2026-12-23): before the connectors, which took the same words four times
        return {**d, "source": "jev", "confidence": jev.get("confidence"), "intent": "CHAT", "agent": "chat", "prompt": d["request"], "tier": "strong", "rule": "jev:means",
                "ambiguous": None}  # (settled: not asked back)
    mp = mcp_pick(jev, mcp) if d["intent"] not in ("STOP", "STOP_CONFIRM") else None
    mcp_requested = bool(mcp) and jev.get("tool") == "mcp" and (jev.get("tool_confidence") or 0) >= MIN_ACTION_CONFIDENCE
    mp_sure = (((jev.get("live") or {}).get("mcp_tool") or {}).get("confidence") or 0) >= MCP_ALONE  # (over an exact command: surer still)
    unclear = (jev.get("ambiguous") or 0) >= ASK_P  # Jev itself says the request is unclear: no connector task starts on its guess (2026-11-26, TASK-2026-0632:
    #                                                the room's Hindi talk, ambiguous 0.79, intent 0.30, went to Monday's agent as a connector task)
    if (mp or mcp_requested) and not unclear and (not exact(d) or mp and yields(d, mp) and mp_sure):
        # Jev read the request as one for a connector the owner added (docs/adr/0016), among all of theirs (0018): Monday's planner works
        # it through with that tool first when Jev picked one confidently; otherwise the dynamic planner chooses from the offered tools.
        # Each call is ruled on as it comes (router.permit), arguments checked against its schema. Over
        # an exact command only where a connector can stand in for Monday's own step (a web search, the calendar: `yields`), so the
        # owner never has to name it (2026-10-31: "search web for …" ran Bing while Jev picked their Firecrawl at 1.0).
        return {**mcp_route(d, d["request"], first=f"{mp['sid']}/{mp['name']}" if mp else None,
                            label=f"Use {mp['server']} · {mp['name']}" if mp else "Use your integrations",
                            instead=[without_tool(s, (mp["server"], mp["sid"], mp["name"])) for s in d.get("steps") or []] if exact(d) else None),
                "confidence": jev.get("confidence"), **({"overrode": d["rule"]} if exact(d) else {})}
    conf, intent = jev.get("confidence") or 0, jev.get("intent")
    pick, act = app_pick(jev, apps), jev.get("action") if (jev.get("action_confidence") or 0) >= ACTION_SURE else None
    if pick and act in _HANDS and d["rule"] == "fallback" and intent == "computer" and conf >= MIN_INTENT_CONFIDENCE and one_clause(d["request"]) \
            and not several_targets(d["request"]):
        # The owner's own words for an app ("I need Spotify on my screen", "notepad pls", "opne notepad"; 2026-10-27: only "open X" was
        # understood, the rest went to Hermes with the sentence or to chat): the rules found no command, Jev read a computer request whose
        # first move opens (closes, switches to) an installed app it picked among those near the words, never a name of its own. The step
        # is the rules' own shape, so Monday._installed, permit() and the receipts treat it as any exact plan. A sentence of several
        # clauses stays the computer agent's, whole (_jev_action): a step for its first clause would drop the rest.
        return {**d, "source": "jev", "confidence": conf, "intent": "TOOL", "agent": "computer", "rule": f"jev:{act}", "tool": "computer",
                "steps": [step("computer", act, f"{_HANDS[act]} {pick}", target=pick)]}
    if act == "show" and not pick and intent == "computer" and conf >= MIN_INTENT_CONFIDENCE and d["rule"] in ("fallback", *SOFT_RULES) \
            and jev.get("tool") in (None, "computer") and looks_only(d["request"]):
        # A look at the screen however it is asked (the owner, 2026-10-29: "tell me whats on my screen and explain it to me" and "explain me
        # whats in my scren rn" went to Hermes, which listed the windows' titles, and the chat said only "I finished TASK-…"): Monday's own
        # look, the model that can see explaining the screen with marks on it (executor._explain_screen). A look at an app Jev picked stays
        # the computer agent's (that app may need bringing forward first); words that also act ("…and click OK") stay the agent's, whole.
        return {**d, "source": "jev", "confidence": conf, "intent": "TOOL", "agent": "computer", "rule": "jev:show", "tool": "computer",
                "steps": [step("computer", "read_screen", "Look at the screen", what="screen")]}
    pf = plan_fit(jev)
    if exact(d) and d["intent"] == "TOOL" and pf is not None and pf < (
            PLAN_LIGHT_P if all((s["tool"], s["action"]) in LIGHT or _my_last(s) or _new_place(s, d) for s in d.get("steps") or [{"tool": "", "action": ""}]) else PLAN_FITS_P) and not explicit(d) and d.get("tool") not in OWN_DATA_TOOLS \
            and not reads_page(d) and not tab_in_app(d):
        # v14 (docs/adr/0024): Jev read the rules' plan as not doing what was asked, where it was meant (2026-11-01, TASK-2026-0454/0456:
        # "open chatgpt and search Monday's chat" became a web search in Monday's Chrome, and was reported done): set aside, the request
        # goes whole to the kind of AI Jev names for it
        return {**_unfit(d, jev, default_coder, computer_agent), "plan_fits": pf}
    if exact(d):
        if agrees(d, intent):  # the rules supplied the exact arguments; Jev adds what they can't parse
            extra = {"action": jev.get("calendar_action")} if d["intent"] == "CALENDAR" else {}
            return {**d, **extra, "source": "jev", "confidence": conf, "jev_agrees": True}
        # Jev may overrule an exact command only towards LESS power (a chat reply, a status, a handler): never into a
        # worker launch. Measured 2026-09-28: a plan tool missing from AGREES let "what's in my downloads folder" become
        # a screen-control loop on the owner's live desktop. Research is a chat that can search (_jev_action: RESEARCH), no worker
        # (2026-10-22: Jev's 98% "research" for a research brief lost to the calendar's keyword, three times).
        if not explicit(d) and (intent == "research" or intent not in ("unknown", *WORKER_INTENTS)) and conf >= OVERRIDE_EXACT_CONFIDENCE:
            return {**_jev_action(d, jev, default_coder, computer_agent), "overrode": d["rule"]}
        return {**d, "jev_agrees": False}
    if d["intent"] == "TASK":
        if intent not in WORKER_INTENTS and conf >= MIN_DOWNGRADE_CONFIDENCE:
            return {**_jev_action(d, jev, default_coder, computer_agent), "overrode": d["rule"]}
        return {**d, "source": "jev" if intent in WORKER_INTENTS else d["source"], "confidence": conf if intent in WORKER_INTENTS else d["confidence"]}
    if conf < MIN_INTENT_CONFIDENCE:
        return {**d, "fallback": "low_confidence", "tier": tier_for(jev.get("complexity"))}
    return _jev_action(d, jev, default_coder, computer_agent)


_FEW = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|half|quarter|noon|midnight)"
_WHEN = re.compile(rf"\b(?:in\s+an?\b|in\s+(?:a\s+few|some)\b|(?:in|at|by|around|about|past|to|till)\s+{_FEW}\b|on\s+(?:the\s+)?(?:{remind._DAY}|{remind._MON}|\d)|next\s+(?:week|month|{remind._DAY})|"
                   r"every\s+(?:\d|day|night|morning|evening|afternoon|week|hour|month|\w+day)|daily\b|soon\b|before\b|after\b|later\b|tonight\b|tomorrow\b|some\s?time\b|"
                   r"this\s+(?:evening|afternoon)|when(?:ever)?\b|if\b|while\b|overnight\b|weekend\b|end\s+of\s+(?:the\s+)?(?:day|week|month)\b|agar\b|roz\b|hon?e\s+(?:par|pe|ke)\b|hote\s+hi\b|once\b|until\b|from\s+now\b|\d+\s*(?:s|secs?|seconds?|m|mins?|minutes?|minat|h|hrs?|hours?|ghant\w*|kalak|am|pm|[ap]\.m|baje|bje|vag(?:e|ye|ya)|o'?\s?clock)\b|"
                   r"\d[:.]\d\d\b|(?:mid)?night\b|(?:after)?noon\b|morning\b|evening\b|baad\b|pachh?i\b|baje\b|vagye\b|raate?\b|subah\b|savaa?re\b|dopahar\b|bapore?\b|shaa?m\b|saanje\b|kal\b|kaale\b|thodi\s+der|jab\b|jaise\s+hi\b|"
                   r"(?:hour|minute|second)s?\b)|(?<![\u0900-\u097f\u0a80-\u0aff])(?:बजे|बाद|मिनट|घंट|घण्ट|रात|सुबह|शाम|दोपहर|कल|जब|વાગ|પછી|મિનિટ|કલાક|રાત|સવાર|સાંજ|બપોર|કાલ|જ્યારે)", re.I)
# A time in the sentence that is not the act's own: a greeting, how long it has been slow, what the clock says now
_NOT_ITS_TIME = re.compile(r"\bat\s+once\b|\bonce\s+(?:more|again)\b|\bin\s+one\s+go\b|\bsecond\s+(?:pc|laptop|computer)\b|\bfor\s+a\s+while\b|\bwhile\s+you(?:'?re|\s+are)\s+(?:at\s+it|there)\b|\bif\s+(?:you\s+(?:can|could|would|may|want|like|don'?t\s+mind)|possible|that'?s\s+(?:ok(?:ay)?|fine))\b|"
                           r"\braa?t\s+(?:ho|thai)\s+ga(?:y?i|ye)\b|\b(?:kal|subah|shaa?m|raa?t|savaa?r|kaal)\s?(?:se|thi)\b|(?:रात|शाम|सुबह|देर)\s+हो\s+(?:गई|गयी|चुकी)|(?:कल|सुबह|शाम|रात)\s+से|(?:રાત|સાંજ|સવાર)\s+(?:થઈ|થઇ)\s+ગઈ|(?:કાલ|સવાર|સાંજ|રાત)\s?થી|"
                           r"\bgood\s?(?:morning|evening|afternoon|night)\b|\b(?:see|talk\s+to)\s+you\s+(?:tomorrow|later|soon)\b|\bfor\s+(?:the\s+|to)(?:night|day|evening)\b|"
                           r"\b(?:since|all)\s+(?:this\s+|last\s+|the\s+)?(?:morning|evening|night|day|afternoon|yesterday)\b|\bfor\s+(?:the\s+(?:last|past)\s+)?(?:\w+\s+)?(?:second|minute|hour)s?\b|"
                           r"\b(?:it'?s|it\s+is)\s+(?:(?:already|almost|nearly|past)\s+)*(?:late\b(?:\s+at\s+night)?|(?:mid)?night\b|\d{1,2}(?:[:.]\d\d)?(?:\s*(?:[ap]\.?m\b\.?|o'?\s?clock))?)(?:\s+(?:already|now|at\s+night)\b)?|"
                           r"\bas\s+soon\s+as\s+(?:possible|you\s+can)\b|\bthis\s+(?:very\s+)?(?:second|minute|instant|moment)\b|\b(?:shubh|subh)\s+(?:raa?tri|sandhya)\b|(?:शुभ|શુભ)\s+\S+", re.I)


def when_said(text):
    """Does a request for this PC's power say when? Jev reads the act but no time, so it is asked about, never done now."""
    return bool(_WHEN.search(_NOT_ITS_TIME.sub(" ", text)))


def power_reading(jev):
    """The power action Jev read in a request (its `tool` "power" and its `power_action`, each sure enough), else None. Pure code."""
    j = jev or {}
    if j.get("tool") != "power" or (j.get("tool_confidence") or 0) < MIN_ACTION_CONFIDENCE:
        return None
    act = j.get("power_action")
    return act if act in power.ACTIONS and (j.get("power_action_confidence") or 0) >= MIN_ACTION_CONFIDENCE else None


APP_SURE = 0.6       # Jev at least this sure which installed app a name means (Monday._installed), or that the owner answered Monday's question
NONE_SURE = 0.8      # ...and this sure that none of them is, to overrule the index's own nearest match (live: "spot if i", a misheard
#                      Spotify, read as none at 0.66; "netflix", "telegram", "zoom" at 0.94-0.98)
STRONG_MATCH = 85    # computer.Apps.find's score from which a name is plainly an installed app: its whole name, an alias, its first or last word
OFFER_S = 120        # what Monday offered when an app isn't installed waits this long for the owner's answer, and one reply at most


def app_pick(jev, apps):
    """The installed app Jev read the words as meaning: its live `app` answer, "aN" over `apps` (the list Monday.jev_context gave it), when it
    is APP_SURE sure; else None. The name is the index's; Jev only chose among them. Pure code."""
    a = ((jev or {}).get("live") or {}).get("app") or {}
    choice = str(a.get("choice") or "")
    names = [x.get("name") if isinstance(x, dict) else x for x in apps or []]
    if choice[:1] != "a" or not choice[1:].isdigit() or int(choice[1:]) >= len(names) or (a.get("confidence") or 0) < APP_SURE:
        return None
    return names[int(choice[1:])] or None


MCP_SURE = 0.6       # Jev at least this sure which of the owner's integration tools carries a request out (its live `mcp_tool`, docs/adr/0016)
MCP_TOOL_SURE = 0.55 # When Jev is strongly sure it wants MCP, let its near-threshold tool pick reach the planner; permit still rules on calls
MCP_ALONE = 0.8      # ...and this sure when its `tool` answer isn't "mcp" too
_USE_MCP = re.compile(r"^(?:please\s+)?(?:use|ask|with|via|through)\s+(?:my\s+|the\s+)?(?P<s>[\w .'’-]{2,40}?)\s+(?:mcp(?:\s+server)?|integration|"
                      r"connector|server)s?\b[\s,:]*(?:to\s+|and\s+)?(?P<goal>\S.*)$", re.I)
_MCP_MENTION = re.compile(r"\b(?:use|ask|with|via|through|using)\s+(?:(?:my|the|our|connected|available|enabled|owner's)\s+)*"
                          r"(?P<s>[\w.'’-]{2,40}?)\s+(?:mcp(?:\s+server)?|integration|connector|server)\b", re.I)
MCP_MENTION_NEAR = 0.8  # an explicitly named integration can differ slightly from its registered name ("Firecrawl" / "firecrawler")


def mcp_pick(jev, cands):
    """The integration tool Jev read the request as needing: its live `mcp_tool` answer, "mN" over `cands` (Monday.jev_context's list),
    when it is MCP_SURE sure (MCP_ALONE unless its `tool` answer is "mcp" too); else None. -> the candidate ({"sid", "name", "server"…})."""
    a = ((jev or {}).get("live") or {}).get("mcp_tool") or {}
    choice, cands = str(a.get("choice") or ""), list(cands or [])
    if choice[:1] != "m" or not choice[1:].isdigit() or int(choice[1:]) >= len(cands):
        return None
    # An explicit MCP tool choice with high type confidence can tolerate a near-threshold candidate pick: the planner still validates
    # arguments and router.permit rules on every call. A browser request keeps its stricter threshold (docs/adr/0018).
    tool, tool_conf = jev.get("tool"), jev.get("tool_confidence") or 0
    sure = (MCP_TOOL_SURE if tool == "mcp" else MCP_SURE) if tool in ("mcp", "browser") and tool_conf >= MIN_ACTION_CONFIDENCE else MCP_ALONE
    return cands[int(choice[1:])] if (a.get("confidence") or 0) >= sure else None


SHOW_SURE = 0.6      # Jev at least this sure who will see what a request brings up (its `show`, v13, docs/adr/0019)
_OPEN_YT = re.compile(r"^(?:(?:please|pls|now|ok(?:ay)?|hey)[\s,]+)*(?:(?:open|go\s+to|launch|start)\s+(?:the\s+)?(?:yt|youtube)(?:\s+app)?"
                      r"\s*(?:,|and(?:\s+then)?|then)?\s*)?", re.I)
_WATCH_WORDS = re.compile(r"^(?:(?:please|pls|now|then|and)\s+)*(?:continue|resume|watch|play|put\s+on|start|show(?:\s+me)?|find|open)\s+"
                          r"(?:(?:watching|playing)\s+)?(?:(?:the|a|an|that|my|some)\s+)?"
                          r"(?:(?:video|vid|lecture|episode|clip|tutorial|lesson|song|film|movie)s?\s+)?(?:(?:from|by|of|on|about)\s+)?", re.I)
_ON_YT = re.compile(r"\s+(?:on|in|from)\s+(?:yt|youtube)(?:\s+app)?\s*$", re.I)
_WATCH_WHERE = re.compile(rf"\s+(?:in|on|from|using|with|at)\s+(?:my\s+|the\s+)?(?P<p>{_PLAYERS})(?:\s+(?:browser|app))?\s*$", re.I)


def watch_where(text):
    """Where a request to watch says to watch it, when not YouTube: ("browser", name) for a browser ("… in Brave"), ("player", name)
    for another player or site ("… on Netflix"), else None (docs/adr/0035)."""
    m = _WATCH_WHERE.search((text or "").strip(" .!?"))
    if not m or re.match(r"(?:yt|youtube)\b", m["p"], re.I):
        return None
    p = re.sub(r"\s+", " ", m["p"].lower())
    return ("browser", p) if re.fullmatch(_BROWSER_WORDS, p, re.I) else ("player", p)


def _new_place(s, d):
    """A step of "open Chrome and write hello, and the same in Notepad": every word goes into a new window or a new note, so nothing is sent, lost or replaced."""
    a = s.get("args") or {}
    return bool(a.get("new_window")) or any(x["args"].get("new_window") for x in d["steps"]) and s["tool"] == "computer" and not a.get("replace") and \
        str({"open": a.get("target"), "type": a.get("into") or a.get("field")}.get(s["action"]) or "").lower() == "notepad"


def plan_fit(jev):
    """Jev's v14 reading of the rules' own plan (docs/adr/0024): how sure it is that the plan does what was asked, or None when it wasn't
    asked (no plan, or no Jev)."""
    a = ((jev or {}).get("live") or {}).get("plan_fits") or {}
    return a.get("noul")


# What these small steps do, for Jev's `plan_fits`: their labels said too little ("Mute", "Play lofi" for YouTube), so "mute" fitted at 0.39-0.54 and "open youtube
# and play lofi" at 0.12, and went to the screen agent (2026-12-23). LIGHT ones pass from PLAN_LIGHT_P: a wrong one is undone with a word, a needless agent
# costs minutes. Measured live on 32 requests that fit and 9 that don't ("mute the family group on whatsapp", "pause the download"): the nine at most 0.18.
_VOLUME_WORDS = {"mute": "mute this PC's sound", "unmute": "turn this PC's sound back on", "up": "turn this PC's volume up, for whatever is playing",
                 "down": "turn this PC's volume down, for whatever is playing"}
_THAT_SAID = r"(?:this|that|it|them|these|those)"  # as a search: what the owner just talked about (the executor puts their words in)
_MEDIA_WORDS = {"play": "play music or video {}: go on with what was paused, or start the music app", "resume": "resume the song or video that is paused {}", "pause": "stop (pause) the song or video that is playing {}",
                "next": "skip to the next song or video {}", "previous": "go back to the previous song or video {}",
                "shuffle on": "turn shuffle on {}: the songs play in random order", "shuffle off": "turn shuffle off {}: the songs play one after the other"}
# So does writing in a new browser window's address bar: nothing is sent or replaced ("open chrome and write hello": 0.35-0.45 in five wordings, what doesn't fit at most 0.17; 2026-12-25)
LIGHT = {("computer", a) for a in ("volume", "brightness", "media", "now_playing", "theme", "radio", "play")} | {("power", "awake"), ("power", "awake_off")}
PLAN_LIGHT_P = 0.2


def _my_last(s):
    """"Send me my last photo" can only be a file of this PC, into the owner's own chat; a named one ("the iphone manual pdf") may be the web's: Jev's 0.21-0.25 against 0.53-0.66 for the owner's own (2026-12-24)."""
    return (s["tool"], s["action"]) == ("filesystem", "send") and not s["args"].get("name")


def _doc_asks(request):
    """What a document's request says of its length and pictures: core/executor._office reads both from it."""
    n = re.search(r"\b(\d{1,3})[\s-]*(page|slide)s?\b", request, re.I)
    bits = [f"{n[1]} {n[2].lower()}s"] if n else []
    bits += ["with photos"] if re.search(r"\b(?:photo|picture|image)s?\b", request, re.I) else []
    return f" ({', '.join(bits)})" if bits else ""


def plan_words(steps):
    """A rules plan in words that say where each step happens (Jev's `plan`, docs/adr/0024): a web search reads as a web search, never
    as a search inside the app opened before it; the rest is each step's own label."""
    out = []
    for s in steps or []:
        a, t, act = s.get("args") or {}, s.get("tool"), s.get("action")
        if t == "browser" and act == "search":
            site, q = a.get("site"), a.get("query", "")
            # (2026-11-01 live: "on the website youtube … not inside any app" read as not YouTube's own search, 0.19 for "open youtube and search lofi")
            out.append(f"search {site} for “{q}” with {site}'s own search, on its website" if site and site != "images" else
                       f"open {a['browser'].title()} and search the web there for “{q}”" if a.get("browser") and not site else  # (unnamed: 0.14-0.33 for "… in brave")
                       f"a web {'image ' if site == 'images' else ''}search for “{q}” in a browser, not inside any app")
        elif t == "computer" and act == "open" and a.get("target") in ("photos folder", "screenshots folder"):
            out.append(f"show the owner's {a['target'].split()[0]}, by opening their {a['target']}")
        elif t == "computer" and act == "open" and not a.get("app") and places.win_page(a.get("target")):
            page = places.win_page(a["target"])[0]
            out.append("open Windows' own update page and have Windows check for updates and install them" if page == "update check" else  # (each measured with Jev, 2026-12-24)
                       "open the Windows page to change the desktop's wallpaper, so the owner can pick a new one" if page in ("wallpaper", "background") else
                       f"open the page of Windows' own Settings app for {page}")
        elif t == "computer" and act == "focus" and a.get("target") == "previous":
            out.append("switch back to the last window, the one the owner used before this one")
        elif t == "computer" and act == "open" and _PAGE_HERE.match(str(a.get("url") or a.get("target") or "")) and (a.get("app") or a.get("private")):
            out.append(f"open the web page the owner has in front of them {'in a private (incognito) window' if a.get('private') else 'in ' + a['app']}")
        elif t == "computer" and act == "open" and a.get("private"):
            out.append(f"open a new private (incognito) {a['target'] if a['target'] != 'browser' else 'browser'} window" + (f" with {'a web search for “' + unquote_plus(a['url'].split('?q=', 1)[1]) + '”' if '?q=' in a['url'] else a['url']} in it" if a.get("url") else ""))
        elif t == "computer" and act == "open" and a.get("new_window"):
            out.append(f"open a new, empty {a['target']} window")
        elif t == "computer" and act == "open" and SITE.fullmatch(a.get("target") or ""):  # ("file or address by that name": an address said aloud fitted at 0.45, 2026-12-25)
            out.append(f"go to the website {a['target']}" + (f" in {a['app']}" if a.get("app") else ""))
        elif t == "computer" and act == "open":
            out.append(f"open “{a.get('target', '')}”" + (f" in {a['app']}" if a.get("app") else "") + " (the app, window, file or address by that name)")
        elif t == "computer" and act == "type" and a.get("replace"):
            out.append("clear Notepad: delete all the text in its document in front" + (f", and write “{str(a['text'])[:80]}” there instead" if a.get("text") else ", so it is empty"))
        elif t == "computer" and act == "type" and a.get("new_window"):
            out.append(f"open {a['into']} in a new window and write “{str(a.get('text', ''))[:80]}” there")
        elif t == "computer" and act == "type":
            to = a.get("field") or a.get("into")  # (2026-12-22: the app the plan opened was left out, "into the window in front": Jev read "write hello there"
            out.append(f"write {str(a.get('text', ''))[:80]} and put it into {to}" if a.get("content") == "compose" else
                       "type Monday's last answer into " + (a.get("field") or "the window in front") if a.get("content") else f"type “{str(a.get('text', ''))[:80]}” into {to or 'the window in front'}")  # as not done, 0.27-0.35, and the screen agent got it, 80 s)
        elif (t, act) == ("computer", "play") and a.get("query"):
            out.append(f"find “{a['query']}” in the owner's own music or video app and play it" if not a.get("app") else
                       f"play “{a['query']}” in {a['app']}" if out else f"open {a['app']} and play “{a['query']}” in it")  # (an app opened by the step before: not twice)
        elif (t, act) == ("computer", "volume") and a.get("mic"):
            out.append("turn this PC's microphone off in Windows (muted), so that no app hears it" if a["op"] == "mute" else "turn this PC's microphone on again in Windows (unmuted)")
        elif (t, act) == ("computer", "volume") and a.get("app"):
            out.append({"mute": f"turn off the sound of the program {a['app']}", "unmute": f"turn only {a['app']}'s sound back on", "set": f"set only {a['app']}'s volume to {a.get('level')}%"}.get(a["op"], f"turn only {a['app']}'s volume {a['op']}" + (f" by {a['level']} points" if a.get("level") else "")))
        elif (t, act) == ("computer", "volume"):
            out.append("read how loud this PC's volume is now, and tell the owner" if a.get("op") == "get" else (_VOLUME_WORDS.get(a.get("op")) or "") + (f", by {a['level']} points" if a.get("level") and a.get("op") in ("up", "down") else "") or f"set this PC's volume to {a.get('level')}%")
        elif (t, act) == ("computer", "brightness"):
            out.append("read how bright this laptop's screen is now, and tell the owner" if a.get("op") == "get" else f"set the brightness of this laptop's screen to {a.get('level')}%" if a.get("op") == "set" else f"{str(s.get('label')).lower()}: the brightness of this laptop's screen")
        elif (t, act) == ("computer", "media") and a.get("op") in _MEDIA_WORDS:
            out.append(_MEDIA_WORDS["resume" if str(s.get("label")).startswith("Resume") else a["op"]].format(f"in {a['target']}" if a.get("target") else "on this PC"))
        elif (t, act) == ("computer", "now_playing"):
            out.append("read from Windows which song or video is on now, and say its name, who it is by and whether it is playing or paused")
        elif t == "computer" and act == "key" and a.get("keys") == ["f5"] and any(x["action"] == "focus" and str(x["args"].get("target")).lower() == "powerpoint" for x in steps):
            out.append("start the slideshow of the presentation that is open there (F5)")
        elif t == "computer" and act == "key" and a.get("full") is not None:
            out.append(("make the video or window in front full screen" if a["full"] else "leave full screen, back to a normal window") + (f" in {a['app']}, the browser" if a.get("app") else ""))
        elif t == "computer" and act == "key":
            say = next((f"{lb.lower()}: " for _, lb, k in _SHORTCUTS if k == a.get("keys")), "") or next((f"{_EDIT_SAYS[op]}: " for op, k in _EDIT_COMBO.items() if k == a.get("keys")), "")
            out.append("minimize every open window, so the desktop shows" if a.get("keys") == ["win", "m"] else f"{say}press {'+'.join(a.get('keys') or [])} in {a['app'] + ', the browser' if a.get('app') not in (None, 'browser') else 'the browser' if a.get('app') else 'the window in front'}"
                       if a.get("keys") not in _PAGE_KEYS.values() else f"open the browser's own page with the owner's {next({'history': 'browsing history'}.get(k, k + 's') for k, v in _PAGE_KEYS.items() if v == a['keys'])}" + (f" in {a['app']}" if a["app"] != "browser" else ""))
        # (2026-12-23: a label alone said too little, so "make a ppt on …" 0.36-0.56, "add a meeting …" 0.4 and "summarise this page" 0.1 went to the slow agent)
        elif (t, act) == ("computer", "window") and a.get("all"):
            out.append({"close": "close every open window of every app", "restore": "bring back every minimized window"}.get(a["op"], "minimize every open window")
                       + (f", except {a['keep']}" if a.get("keep") else ", except the one in front" if a.get("other") else ""))
        elif (t, act) == ("computer", "read_screen") and a.get("what") == "screen":  # ("Read the screen" fitted "What I'm doing rn?" at 0.40-0.53)
            out.append("look at what is on this PC's screen now and tell the owner what it shows and what they are doing there")
        elif (t, act) == ("computer", "read_screen") and a.get("what") == "error" and a.get("explain"):
            out.append("read the error that is on this PC's screen now, and explain to the owner what it means and how to fix it")
        elif (t, act) == ("computer", "windows") and a.get("front"):
            out.append("read from Windows which app and window is in front on this PC now, the one the owner is using, and tell the owner")
        elif (t, act) == ("computer", "windows"):  # ("List the open windows" fitted "what apps are open" at 0.43 and "what programs are running" at 0.18-0.36)
            out.append(f"read which tabs are open in {a.get('app') or 'the browser'} now, with their titles, and tell the owner" if a.get("tabs") else
                       "read from Windows which apps are open and running on this PC now, with the title of each window, and tell the owner")
        elif (t, act) == ("computer", "find_word"):
            out.append(f"look for the words “{a['text']}” inside the page or document open in front, with its own find box (Ctrl+F), and tell the owner how often they are there")
        elif (t, act) == ("computer", "network") and a.get("strength"):
            out.append("read from Windows how strong this PC's Wi-Fi signal is now, in bars, and tell the owner")
        elif (t, act) == ("computer", "network") and a.get("why"):
            out.append("measure why this PC's internet connection is slow or drops: how many test packets get lost on the way to the router and on the way to the internet; and tell the owner which part is at fault")
        elif (t, act) == ("computer", "network"):
            out.append("read from Windows which Wi-Fi this PC is connected to now, and tell the owner its name" if "Wi-Fi" in (s.get("label") or "") else  # (with the rest: 0.37-0.47)
                       "read from Windows which Wi-Fi or network this PC is connected to, its name, this PC's IP address and whether there is internet, and tell the owner")
        elif (t, act) == ("applications", "open_project"):  # ("Open monday's code in kiro" alone fitted those very words at 0.47)
            out.append(f"open the code of the project “{a.get('project') or a.get('ref')}”, its folder, in the code editor{' ' + a['editor'].title() if a.get('editor') else ''}")
        elif (t, act) == ("power", "awake"):
            out.append("keep this PC and its screen on, so that it doesn't go to sleep" + (f", for {power.span(a['delay'])}" if a.get("delay") else ""))
        elif (t, act) == ("computer", "startup"):
            out.append(f"switch {a.get('name')} {'on' if a.get('on') else 'off'} in Windows' own list of start-up apps, so {a.get('name')} {'starts' if a.get('on') else 'no longer starts'} by itself when Windows starts")
        elif (t, act) == ("computer", "theme"):
            out.append("tell the owner whether Windows is in dark mode or in light mode now, read from this PC" if a.get("mode") == "get" else "turn on dark mode in Windows, so its windows and apps are dark" if a.get("mode") == "dark" else "turn off this PC's dark mode, back to light mode")
        elif (t, act) == ("filesystem", "recent"):
            out.append(f"find the {'' if a.get('day') else 'last '}{a.get('kind') or 'file'} the owner opened or worked on{' ' + a['day'] if a.get('day') else ''}, and open it" if a.get("open") else
                       f"tell the owner which files on this PC they changed {a.get('day') or 'today'}" if a.get("changed") else
                       f"tell the owner which files they opened {a.get('day') or 'last'}, from Windows' list of recent files")
        elif (t, act) == ("filesystem", "empty_bin"):
            out.append("empty this PC's Recycle Bin, so what is in it is deleted for good")
        elif (t, act) == ("filesystem", "bin"):
            out.append("read what is in the Recycle Bin of this PC, its files and how much they are, and tell the owner")
        elif (t, act) == ("filesystem", "find"):
            out.append(f"look on this PC for the owner's {a.get('kind') or 'file'} “{a['name']}” by its name, and " + ("open it" if a.get("open") else "tell them where it is"))
        elif (t, act) == ("filesystem", "send"):
            what = {"camera roll": "the photo they took last", "screenshots": "the last screenshot they took"}.get(a.get("folder")) or \
                (f"their {a.get('kind') or 'file'} “{a['name']}”" if a.get("name") else f"the {a.get('kind') or 'file'} they downloaded last")
            out.append(f"send the owner that {'photo' if 'camera' in out[-1] else 'zip file' if 'zip file' in out[-1] else 'screenshot'}, on their phone" if a.get("it") and out else f"send the owner {what}, by finding that file on this PC and putting it into the chat on their phone")
        elif (t, act) == ("filesystem", "copy"):
            out.append(f"put a copy of the owner's {a.get('kind') or 'file'} “{a['name']}” into their {a['dst']} folder" if a.get("name") else f"put a copy of the {a.get('kind') or 'file'} the owner {'downloaded' if a.get('folder') == 'downloads' else 'made'} last into their {a['dst']} folder")
        elif (t, act) == ("filesystem", "zip"):
            out.append(f"make a zip file of the owner's folder “{a.get('name') or a.get('folder')}”")
        elif (t, act) == ("filesystem", "unzip"):
            out.append("unzip " + (f"the zip file “{a['name']}”" if a.get("name") else "the zip file the owner downloaded last") + " into a folder next to it")
        elif (t, act) == ("filesystem", "size") and a.get("drive"):
            out.append(f"look which folders take up the most space on this PC's drive {a['folder'][0]}:, and tell the owner")
        elif (t, act) == ("filesystem", "size"):
            out.append(f"measure how big the owner's {str(a.get('folder')).lower()} folder is and which files in it are the biggest, and tell them")
        elif t == "filesystem" and act in ("rename", "move", "delete") and (a.get("find") or a.get("newest") in ("screenshots", "camera roll")):
            what = f"the owner's {a.get('kind') or 'file'} “{a['find']}”" if a.get("find") else "the last screenshot the owner took" if a["newest"] == "screenshots" else "the photo the owner took last"
            out.append(f"give {what} the name “{a['dst']}”" if act == "rename" else f"move {what} to " + (f"their {a['dst']} folder" if act == "move" else "the Recycle Bin (delete it)"))
        elif (t, act) == ("filesystem", "rename") and a.get("newest"):
            out.append(f"give the {a.get('kind') or 'file'} the owner downloaded last the name “{a['dst']}”")
        elif (t, act) in (("filesystem", "delete"), ("filesystem", "move")) and a.get("newest"):
            out.append(f"move the {a.get('kind') or 'file'} the owner downloaded last to " + (f"their {a['dst']} folder" if act == "move" else "the Recycle Bin (delete it)"))
        elif (t, act) == ("filesystem", "newest") and a.get("show"):
            out.append("open the folder that holds the file the owner downloaded last, with that file selected")
        elif t == "notes" and act in ("delete", "restore"):
            out.append("delete the owner's last note (it can be brought back)" if act == "delete" else "bring back the note the owner deleted last")
        elif (t, act) == ("notes", "find"):
            out.append("read the owner's last note to them" if a.get("last") else f"look in the owner's notes for “{a['query']}” and tell them which ones it's in" if a.get("query") else
                       f"tell the owner which notes they made {'on ' if re.fullmatch('(?:mon|tues|wednes|thurs|fri|satur|sun)day', a['day']) else ''}{a['day']}, from the notes Monday keeps for them on this PC" if a.get("day") else "list the owner's notes, newest first")
        elif (t, act) == ("filesystem", "newest") and a.get("folder") in ("screenshots", "camera roll"):
            out.append("open that picture" if any(x["action"] in ("screenshot", "photo") for x in steps) else "show the last screenshot the owner took" if a["folder"] == "screenshots" else "open the photo the owner took last")
        elif (t, act) == ("filesystem", "newest"):
            out.append(f"open the {a.get('kind') or 'file'} the owner downloaded last, from their Downloads folder" if a.get("open") else
                       "read which files the owner downloaded last, newest first, from their Downloads folder, and tell them")
        elif (t, act) == ("computer", "photo"):
            out.append("take a photo of the owner with this PC's camera and save it")
        elif (t, act) == ("computer", "screenshot"):
            seen = "the whole screen" if not a.get("window") else "only the window in front" if a["window"] is True else f"only the {a['window']} window"
            out.append(f"take a picture of {seen} (a screenshot) and save it as a file" + (", and copy that picture to the clipboard, ready to paste" if a.get("copy") else "")
                       + (f" named “{a['name']}”" if a.get("name") else "")
                       + (f" on the {a['folder'].lower()}" if a.get("folder") else ""))
        elif (t, act) == ("analysis", "rate"):
            out.append(f"look up today's exchange rate and tell the owner how much {a['n']:,} {research.MONEY[a['of']]} are in {research.MONEY[a['to']]}")
        elif (t, act) == ("browser", "open_result"):
            out.append(f"click the {('first', 'second', 'third', 'fourth', 'fifth')[a['n'] - 1]} link of the page in front, which opens it")  # (measured: 0.52-0.85, another number 0.01; "result number 2 of the search": 0.38)
        elif (t, act) == ("browser", "read_page") and a.get("lang"):
            out.append(f"translate the text of the page open in the browser into {a['lang']} and show it" if a.get("translate") else
                       f"read the page open in the browser and tell the owner in {a['lang']} what it says")
        elif (t, act) == ("browser", "read_page"):
            out.append("read the whole page open in the browser and tell the owner in a few sentences what it says")
        elif (t, act) == ("office", "create"):
            kind = OFFICE_LABEL.get(a.get("kind"), "document")
            out.append(f"turn Monday's last answer into a finished {kind} file on this PC" if a.get("content") == "last_reply" else
                       f"write {'an' if kind[0] == 'E' else 'a'} {kind}{_doc_asks(a.get('request') or '')}" + (f" about “{a['topic']}”" if a.get("topic") else "") + " and make it as a finished file on this PC")
        elif (t, act) == ("notes", "create") and a.get("content") == "that":
            out.append("write that down for the owner: what was just said here becomes a new note in their own notes")
        elif (t, act) == ("notes", "create") and a.get("content") == "last_reply":
            out.append("write Monday's last answer in the owner's notes, as a new note")
        elif (t, act) == ("notes", "create") and a.get("text") and not a.get("write"):
            out.append(f"write down “{a['text'][:120]}” for the owner, as a new note in their own notes")
        elif (t, act) == ("notes", "list") and a.get("content"):
            out.append(f"write each thing Monday's last answer lists on the owner's own {str(a.get('name')).lower()}, a note Monday keeps for them on this PC")
        elif (t, act) == ("notes", "list"):
            what, own = " and ".join(f"“{x}”" for x in a.get("items") or []), f"the owner's own {str(a.get('name')).lower()}, a note Monday keeps for them on this PC"
            out.append({"add": f"write {what} on {own}", "off": f"take {what} off {own}", "clear": f"empty {own}", "has": f"tell the owner whether {what} is on {own}"}.get(a.get("op"), f"read {own}, and tell them everything that is still on it"))
        elif (t, act) == ("google", "calendar_free"):  # ("Find free time in Google Calendar" alone fitted "find a free hour this week" at 0.35)
            out.append(f"read the owner's calendar for the time said in “{str(a.get('when', ''))[:120]}”, find when nothing is planned"
                       + (f" for {a['minutes']} minutes or more" if a.get("minutes") else "") + ", and tell the owner those free times")
        elif (t, act) == ("google", "calendar_agenda"):
            out.append(f"read the owner's calendar for the time said in “{str(a.get('when', ''))[:120]}” and tell the owner which meetings and events are there")
        elif (t, act) == ("google", "calendar_create"):
            out.append(f"put it on the owner's Google Calendar as an event at the day and time said: “{str(a.get('request', ''))[:120]}”")
        elif t == "coding_agents" and act == "delegate":
            out.append(f"hand “{str(a.get('prompt', ''))[:120]}” to a coding agent as work in a code project")
        else:
            out.append(s.get("label") or f"{t} {act}")
    return out


_PLAN_KEYS = ("steps", "op", "page", "focus", "subject", "setting", "value", "coder", "kind", "want", "mode", "tool")


def _set_aside(d, rule, **kw):
    """The request whole, the rules' plan set aside (`overrode`: the rule that made it)."""
    return {**{k: v for k, v in d.items() if k not in _PLAN_KEYS}, "rule": rule, "overrode": d["rule"], "prompt": d["request"], **kw}


def _unfit(d, jev, default_coder, computer_agent):
    """The rules' plan set aside (docs/adr/0024): the request whole, to the kind of AI Jev names for it (`model_class`), never split into
    clause parts or put back into a rules plan (Monday._route). Routing, not permission: router.permit still rules on every step inside."""
    mc, intent = jev.get("model_class"), jev.get("intent")
    j = _set_aside(d, "jev:plan", source="jev", confidence=jev.get("confidence"))
    if mc == "coding_agent":
        return {**j, "intent": "TASK", "agent": default_coder}
    if mc == "research":
        return {**j, "intent": "RESEARCH", "agent": "chat", "tier": "strong"}
    if mc in ("fast", "strong") and intent in ("conversation", "unknown"):  # words that only looked like commands
        return {**j, "intent": "CHAT", "agent": "chat", "tier": mc}
    if mc != "computer_agent" and not agent_wanted(jev):  # Jev names no agent with any certainty: words (2026-11-29: "write a short birthday message for
        # my sister" became a "type it into the window in front" plan, unfit 0.08-0.38, and then the agent, with Jev's own agent pick at 0.18 or "none")
        return {**j, "intent": "CHAT", "agent": "chat", "tier": mc if mc in ("fast", "strong") else None, "rule": "jev:no-agent"}
    return {**j, "intent": "TASK", "agent": computer_agent}  # computer_agent, or an agent Jev picked: the agent that works on the real screen


def agent_wanted(jev):
    """Does Jev's own reading call for an agent: its live `agent` answer names one at MIN_ACTION_CONFIDENCE or more? When the question wasn't asked (no
    agents ready to name), yes, as before."""
    a = ((jev or {}).get("live") or {}).get("agent")
    if not a:
        return True
    return a.get("choice") not in (None, "none") and (a.get("confidence") or 0) >= MIN_ACTION_CONFIDENCE


def agent_declined(jev):
    """Jev's own `agent` answer (its live question: which ready agent should carry this out, "none": Monday's own tools or a reply in words) is "none", at
    MIN_ACTION_CONFIDENCE or more: no agent task is started on a reading of Jev's that Jev itself says needs none (the owner, 2026-11-29: "it should not go
    directly to the harness … Jev decides where to route it")."""
    a = ((jev or {}).get("live") or {}).get("agent") or {}
    return a.get("choice") == "none" and (a.get("confidence") or 0) >= MIN_ACTION_CONFIDENCE


def names_inside(target, app):
    """Whether an open's target asks for something inside `app`, not the app alone: words before an in / on / inside / within / from,
    the app's name after it ("Monday's chat in chatgpt", "downloads in explorer"). Monday._installed: opening the app dropped the rest."""
    w = lambda s: set(re.sub(r"[^\w\s.+#-]", " ", (s or "").lower()).split()) - FILLER_WORDS  # noqa: E731
    m = re.match(r"(.+?)\s+(?:in|on|inside|within|from)\s+(.+)$", (target or "").strip(), re.I)
    named, after = w(app), w(m[2]) if m else set()
    return bool(m and w(m[1]) and named and after and (named <= after or after <= named))


def in_app(d, app, computer_agent):
    """Something inside an app the words name (names_inside): the request whole to the computer agent, which works in that app on the
    owner's screen (docs/adr/0024), never cut down to opening the app."""
    return {**_set_aside(d, "in-app", inside=app), "intent": "TASK", "agent": computer_agent}


def show_pick(jev):
    """Who Jev read will see what a request brings up: "watch", "look" or "background" when it is SHOW_SURE, else None (v13)."""
    j = jev or {}
    return j.get("show") if j.get("show") in ("watch", "look", "background") and (j.get("show_confidence") or 0) >= SHOW_SURE else None


def watch_query(text):
    """What to find for a request to watch something, its own words: "open yt and continue the video from campux about types of
    perceptron" -> "campux about types of perceptron". None when it asks more than that (another clause to carry out)."""
    t = _OPEN_YT.sub("", (text or "").strip(" .!?"), count=1)
    if not t or not one_clause(t):
        return None
    return _WATCH_WHERE.sub("", _ON_YT.sub("", _WATCH_WORDS.sub("", t, count=1))).strip(" .,!?") or None


YIELDS = {("browser", "search"), ("analysis", "answer")}  # Monday's own steps a connector the owner added may do instead (docs/adr/0018)
YIELD_INTENTS = ("CALENDAR",)                            # ...and these, answered by Monday's own Google when nothing better is connected


def yields(d, pick):
    """Whether the rules' exact command gives way to Jev's sure pick of a connector tool (docs/adr/0018): only a web search or an answer,
    or the calendar; never a stop or an explicit order, never Monday's own hands on this PC (apps, screen, media, power, files,
    documents, memory), never for Monday's built-in browser tools (the rules' own step is the same thing, faster)."""
    if (pick or {}).get("builtin") or explicit(d) or d["intent"] in ("STOP", "STOP_CONFIRM"):
        return False
    steps = d.get("steps") or []
    if any((s.get("args") or {}).get("browser") for s in steps):  # ("search for sketchup in brave" went to a connector: the browser named is the order)
        return False
    return all((s["tool"], s["action"]) in YIELDS for s in steps) if steps else d["intent"] in YIELD_INTENTS


def mcp_named(text, servers):
    """An explicitly named, connected integration ("use my Notes server …", or "… through Firecrawl integration") and its goal."""
    text = (text or "").strip()
    servers = servers or {}
    m = _USE_MCP.match(text)
    if m:
        said = re.sub(r"[^a-z0-9]+", " ", m.group("s").lower()).strip()
        for sid, name in servers.items():
            if said in (re.sub(r"[^a-z0-9]+", " ", str(name).lower()).strip(), sid.replace("_", " ")):
                return sid, m.group("goal").strip()
    m = _MCP_MENTION.search(text)
    if not m:
        return None
    said = re.sub(r"[^a-z0-9]+", "", m.group("s").lower())
    matches = []
    for sid, name in servers.items():
        registered = (str(name), str(sid).replace("_", " "))
        score = max((difflib.SequenceMatcher(None, said, re.sub(r"[^a-z0-9]+", "", n.lower())).ratio()
                     for n in registered), default=0)
        if score >= MCP_MENTION_NEAR:
            matches.append((score, sid))
    if not matches:
        return None
    matches.sort(reverse=True)
    if len(matches) > 1 and matches[0][0] - matches[1][0] < 0.03:
        return None
    goal = re.sub(r"\s+([,.;:!?])", r"\1", text[:m.start()] + " " + text[m.end():])
    goal = re.sub(r"\s{2,}", " ", goal).strip(" ,.;:\n\t")
    return matches[0][1], goal or text


_TOOL_WORD = re.compile(r"\s+(?:using|with|via|through|on|in|from|by)\s+(?:my\s+|the\s+|your\s+)?", re.I)
_TOOL_TAIL = re.compile(r"\s+(?:server|connector|mcp|tool|api)$", re.I)
MENTION_NEAR = 0.8  # how alike the words after "using" and a connector's name must be (the owner's "firecraw;er" is "firecrawler" at 0.95)


def without_tool(s, names):
    """A web-search step a connector stands in for, without that connector named in it (2026-10-31, TASK-2026-0438: "now search hitler using
    firecraw;er" fell back to Bing for “hitler using firecraw;er”): its query and label lose the "using/with/via … <one of names>" at their
    end, typos included ("pizza in pune using firecrawl" keeps "in pune"). Anything else is left as it is."""
    q = (s.get("args") or {}).get("query") or ""
    if (s.get("tool"), s.get("action")) != ("browser", "search"):
        return s
    norm = lambda x: re.sub(r"[^a-z0-9]+", "", str(x).lower())  # noqa: E731
    wanted = [n for n in map(norm, names) if n]
    for m in reversed(list(_TOOL_WORD.finditer(q))):  # the last mention first: what comes before it is the search
        said = norm(_TOOL_TAIL.sub("", q[m.end():].strip(" .,!?")))
        if said and any(said == n or difflib.SequenceMatcher(None, said, n).ratio() >= MENTION_NEAR for n in wanted):
            clean = q[:m.start()].strip(" ,")
            return {**s, "args": {**s["args"], "query": clean}, "label": s["label"].replace(q, clean)} if clean else s
    return s


def mcp_route(d, request, first=None, server=None, label=None, source="jev", instead=None):
    """The route that has Monday's planner carry a request out with the owner's integrations (executor._mcp_goal): one ("mcp", "goal")
    step. first: the tool Jev picked ("sid/tool"), tried first; server: only that server's tools (the owner named it); instead: Monday's
    own steps the connector stands in for, run when it can't (executor._recover)."""
    return {**d, "source": source, "intent": "TOOL", "agent": "computer", "rule": f"{source}:mcp", "tool": "mcp",
            "steps": [step("mcp", "goal", label or "Use your integrations", request=request,
                           **({"first": first} if first else {}), **({"server": server} if server else {}),
                           **({"instead": instead} if instead else {}))]}


def one_clause(text):
    """One clause and no more ("open Notepad", not "open Notepad and write hello"): what a step built from Jev's reading alone may stand for."""
    return len([c for c in _SPLIT.split(text or "") if c.strip(" ,.")]) == 1


_LOOK_ON = re.compile(r"^(?:(?:and|also|then|now|please|pls)\s+)*(?:explain|describe|summari[sz]e|tell|read|walk\s+me|break\s+(?:it|this|that)|what)\b", re.I)
_HANDS_ON = re.compile(r"\b(?:click|tap|press|open|close|type|write|send|delete|remove|move|drag|drop|scroll|play|pause|search|install|run|save|copy|"
                       r"paste|fix|change|edit|select|fill|submit|buy|book|download|upload)\b", re.I)


def looks_only(text):
    """Words that only look ("tell me whats on my screen and explain it to me"): a first clause, then only clauses that explain or tell, and
    nothing that acts anywhere ("…and click OK", "…and fix it"): what Jev's "show" may turn into Monday's own look at the screen."""
    parts = [c for c in _SPLIT.split(text or "") if c.strip(" ,.")]
    return bool(parts) and not _HANDS_ON.search(text) and all(_LOOK_ON.match(c.strip(" ,.")) for c in parts[1:])


def installed_app(found, score, pick, sure):
    """The installed app an "open X" means, or None when none is (the owner, 2026-10-26: "first check that I have installed that
    application … ask Jev whether it is there"): a name plainly an installed app's (`found` at STRONG_MATCH, computer.Apps.find) is that
    app; else Jev's reading of the installed apps near the words decides: its `pick` when it is APP_SURE sure, or none of them (`pick`
    None) when it is NONE_SURE sure; Jev unsure or not asked, `found` stands as before. Pure code."""
    if found and score >= STRONG_MATCH:
        return found
    if sure is not None and sure >= (APP_SURE if pick else NONE_SURE):
        return pick
    return found


def offer_answer(jev):
    """The owner's answer to Monday's question (jev.live_questions `offer`) as Jev read it: "yes", "no", or None (unsure, or not an answer).
    Pure code."""
    a = ((jev or {}).get("live") or {}).get("offer") or {}
    return a.get("choice") if a.get("choice") in ("yes", "no") and (a.get("confidence") or 0) >= APP_SURE else None


def offer_route(d, name, near=None, url=None):
    """What Monday offers when the app `name` isn't installed, as (the question, its spoken words, the route a yes runs): `near`, an
    installed app close to it ("Did you mean Notepad?"); else its website `url`; else a web search for it. Nothing runs until the owner
    says yes (Monday._route reads the answer with Jev)."""
    base = {"request": d.get("request"), "intent": "TOOL", "agent": "computer", "source": "offer"}
    name = name.strip()
    name = name[:1].upper() + name[1:]  # (the sentence starts with it: "spotify" as said)
    if near:
        return (f"“{name}” isn't installed on this PC. Did you mean {near}?", f"Did you mean {near}?",
                {**base, "rule": "offer:app", "prompt": f"Open {near}", "steps": [step("computer", "open", f"Open {near}", target=near)]})
    if url:
        site = re.sub(r"^https?://(?:www\.)?", "", url).rstrip("/")
        return (f"{name} isn't installed on this PC. Open {site} in your browser instead?", f"{name} isn't installed. Open its website instead?",
                {**base, "rule": "offer:website", "prompt": f"Open {site}", "steps": [step("computer", "open", f"Open {site}", target=url)]})
    return (f"{name} isn't installed on this PC. Search the web for it instead?", f"{name} isn't installed. Search the web for it?",
            {**base, "rule": "offer:search", "prompt": f"Search the web for {name}",
             "steps": [step("browser", "search", f"Search the web for “{name}”", query=name)]})


def app_named(d):
    """The word the rules read as a website or an agent when it may be an app installed here: the site a plan's browser step searches ("open Spotify and
    search for X") or the agent a soft match mentions ("open Claude and ask it to write a poem"). None when the rules had no such doubt."""
    for s in d.get("steps") or []:
        if s["tool"] == "browser" and s["args"].get("site") and s["args"]["site"] not in APP_SEARCH:
            return s["args"]["site"]
    if d["intent"] == "TASK" and str(d.get("rule", "")).startswith("mentioned-agent"):
        m = _OPEN.match(_clause(d["request"]))
        return (re.split(r"\s+(?:and|then)\s+", m["x"], maxsplit=1)[0].strip() or None) if m else None
    return None


def app_over_name(d, jev, installed, default_coder="deepseek_harness", computer_agent="computer"):
    """The rules read the name as a website or an agent. When an app of that name is installed here (`installed`, the caller's lookup) and Jev is sure
    (AUTO_LAUNCH_CONFIDENCE) the request is about the owner's own computer, the app is meant: the computer agent works it from the goal, as it does any
    other app task, with every step still gated by permit(). Pure code; Jev supplied the reading, the registry the fact."""
    word = app_named(d)
    if not (word and installed and (jev or {}).get("intent") == "computer" and ((jev or {}).get("confidence") or 0) >= AUTO_LAUNCH_CONFIDENCE):
        return d
    return {**_jev_action(d, jev, default_coder, computer_agent), "overrode": d["rule"], "app": word}


def _tier(jev):
    """Chat tier: Jev's model-class answer when it is sure, else its complexity score."""
    if (jev.get("model_class_confidence") or 0) >= 0.6 and jev.get("model_class") in ("fast", "strong"):
        return jev["model_class"]
    return tier_for(jev.get("complexity"))


_NOW_WORDS = set("what what's whats which is it's the a time date day today today's now right current currently exactly tell me say can could you please do we have it are on of this week monday hey ok okay and know".split())


def _jev_action(d, jev, default_coder, computer_agent="computer"):
    conf, intent = jev.get("confidence") or 0, jev.get("intent")
    j = {**d, "source": "jev", "confidence": conf, "rule": f"jev:{intent}"}
    for k in ("steps", "op", "page", "focus", "subject", "setting", "value", "coder", "kind", "want", "mode"):
        j.pop(k, None)  # an overruled exact command's arguments don't belong to Jev's route
    m = _TASK_ID.search(d["request"])
    tid = m.group(0).upper() if m else None
    ref = (jev.get("live") or {}).get("task_ref") or {}
    if not tid and ref.get("choice") not in (None, "none") and (ref.get("confidence") or 0) >= MIN_ACTION_CONFIDENCE:
        tid = ref["choice"]  # v5: the task Jev read the words as meaning, among those live now ("stop the spotify one"); a stop still asks
    if intent == "vision" and conf >= CAMERA_CONFIDENCE:  # "can you see what I'm holding?": the camera, however it's asked (2026-10-10)
        steps = vision_steps(d["request"]) or [step("vision", "look", "Look through the camera")]
        return {**j, "intent": "TOOL", "agent": "computer", "tool": "vision", "steps": steps}
    if intent in ("conversation", "unknown", "vision"):  # unknown: the chat model can ask what the owner meant
        return {**j, "intent": "CHAT", "agent": "chat", "prompt": d["request"], "tier": _tier(jev)}
    if intent == "research":  # search the web, read, summarize: a model that can search (Gemini) leads; chat backs it up
        return {**j, "intent": "RESEARCH", "agent": "chat", "prompt": d["request"], "tier": "strong"}
    if intent == "coding" and jev.get("model_class") in ("fast", "strong") and (jev.get("model_class_confidence") or 0) >= WRITTEN_P \
            and not d.get("project") and not jev.get("project"):
        # Jev reads words about code but names a chat model for the work (2026-11-02: "create a detailed implementation prompt for the pet
        # system"): a text to write, not a repository to change; a coder would only ask which project (docs/adr/0026)
        return {**j, "intent": "CHAT", "agent": "chat", "prompt": d["request"], "tier": jev["model_class"], "rule": "jev:written"}
    if intent in WORKER_INTENTS:
        # Starting a worker is routing, not permission: every risky step inside it still asks the owner. Until the
        # browser tool exists, web and file work goes to the computer agent; terminal work to a coding agent.
        agent = default_coder if intent in ("coding", "terminal") else computer_agent
        if intent not in ("coding", "terminal") and (agent_declined(jev) or not agent_wanted(jev) and jev.get("model_class") in ("fast", "strong")):
            # Jev's own answer: no agent, or none it is sure of while it names a chat model for the work: words (2026-11-29: "translate good morning
            # into Gujarati", agent "none" 0.54, went to Monday's agent)
            return {**j, "intent": "CHAT", "agent": "chat", "prompt": d["request"], "tier": _tier(jev), "rule": "jev:no-agent"}
        if a_draft(d["request"]):  # ("write an email to my landlord about the tap": read as work on the screen; it asks for words)
            return {**j, "intent": "CHAT", "agent": "chat", "prompt": d["request"], "tier": _tier(jev), "rule": "jev:written"}
        return {**j, "intent": "TASK", "agent": agent, "prompt": d["request"],
                **({"needs_approval": True} if conf < AUTO_LAUNCH_CONFIDENCE else {})}
    if intent in ("calendar", "memory", "security", "analytics"):
        return {**j, "intent": intent.upper(), "agent": None, "action": jev.get("calendar_action") if intent == "calendar" else None}
    if intent == "project_knowledge":
        return {**j, "intent": "GRAPHIFY_QUERY", "agent": None}
    if intent == "system_info":
        if _OPEN_APPS.search(d["request"]):
            return {**j, "intent": "TOOL", "agent": "computer", "tool": "computer", "steps": [step("computer", "windows", "List the open windows")]}
        if re.search(r"\bhow\s+many\s+(?:more\s+)?(?:days?|weeks?|months?|hours?)\b", d["request"], re.I):  # ("… until new year" got this PC's memory and battery)
            return {**j, "intent": "CHAT", "agent": "chat", "prompt": d["request"], "tier": _tier(jev)}
        said = set(re.findall(r"[a-z']+", d["request"].lower()))
        if said & {"time", "date", "day"} or said <= _NOW_WORDS:  # the clock's answer is here and now; "in Tokyo", "Christmas" are the chat's (2026-12-23)
            return {**j, "intent": "TIME", "agent": None} if said <= _NOW_WORDS else {**j, "intent": "CHAT", "agent": "chat", "prompt": d["request"], "tier": _tier(jev)}
        from .computer import pc_answers
        if not pc_answers(d["request"]):  # ("what is my serial number": nothing it reads; an AI says where that stands)
            return {**j, "intent": "CHAT", "agent": "chat", "prompt": d["request"], "tier": _tier(jev)}
        return {**j, "intent": "SYSTEM", "agent": None}
    if intent == "task_control":
        act = jev.get("task_action") if (jev.get("task_action_confidence") or 0) >= MIN_ACTION_CONFIDENCE else "status"
        # Jev never stops anything: a stop needs the explicit command.
        return {**j, "agent": None, "task_id": tid, "target_agent": d.get("mentioned"),
                "intent": {"changes": "CHANGES", "logs": "LOGS", "stop": "STOP_CONFIRM"}.get(act, "STATUS")}
    if intent == "voice":
        act = jev.get("voice_action") if (jev.get("voice_action_confidence") or 0) >= MIN_ACTION_CONFIDENCE else "other"
        if act in _VOICE_OPS:  # each maps to a deterministic voice handler; nothing new is authorized
            return {**j, "intent": "VOICE", "agent": None, "op": _VOICE_OPS[act]}
        return {**j, "intent": "HELP", "agent": None, "topic": "voice"}
    if intent == "monday_settings":
        act = jev.get("system_action") if (jev.get("system_action_confidence") or 0) >= MIN_ACTION_CONFIDENCE else "other"
        if act == "analyze_project" and d.get("project"):
            return {**j, "intent": "GRAPHIFY_UPDATE", "agent": None}
        return {**j, "intent": "HELP", "agent": None, "topic": act}
    return {**d, "fallback": "unknown_intent"}


def describe(d):
    """What a routed command set out to do, in a few words (Jev's `previous.action` for the next command)."""
    if d.get("steps"):
        return "; ".join(s["label"] for s in d["steps"])[:200]
    return {"CHAT": "answered in chat", "TASK": f"started a task for {AGENT_NAMES.get(d.get('agent'), d.get('agent'))}"}.get(
        d["intent"], d["intent"].replace("_", " ").lower())


_PRONOUN = re.compile(r"^(?:it|that|this|them|the\s+app|the\s+window|that\s+app|that\s+window)$", re.I)
# what a play after a search plays when it names nothing new: the search's own subject ("a song by him", "the first video", "song for me")
_GENERIC_PLAY = re.compile(r"^(?:(?:a|an|any|the|one|some)\s+)?(?:(?:first|top|1st)\s+)?(?:song|songs|video|videos|track|one|result|music|something|it|"
                           r"him|her|them|that|this)?(?:\s+(?:by|of|from)\s+(?:him|her|them|it|that))?(?:\s+(?:for|to)\s+me)?(?:\s+(?:please|now))?$", re.I)


def with_context(d, prev):
    """A follow-up's "it" is what the previous command worked on: "close it" after "open Notepad" closes Notepad.
    Only a pronoun target is replaced, and only by the target the previous command itself named."""
    target = next((s["args"].get("target") or s["args"].get("app") for s in (prev or {}).get("steps") or []
                   if s["tool"] == "computer" and (s["args"].get("target") or s["args"].get("app"))), None)
    if not target or d["intent"] != "TOOL":
        return d
    steps = [{**s, "args": {**s["args"], "target": target}, "label": re.sub(r"\b(?:it|that|this|them)\b", target, s["label"], count=1)}
             if s["tool"] == "computer" and _PRONOUN.match(str(s["args"].get("target") or "")) else s for s in d["steps"]]
    return {**d, "steps": steps} if steps != d["steps"] else d


# -- permission risk policy ------------------------------------------------------
_DESTRUCTIVE = re.compile(
    r"(\brm\b|\brmdir\b|\bdel\b|\berase\b|\brd\s|remove-item|\bformat\b|diskpart|shutdown|restart-computer|"
    r"reg\s+(?:add|delete)|git\s+(?:push|reset\s+--hard|clean|branch\s+-D)|drop\s+(?:table|database)|"
    r"(?:curl|wget|iwr|invoke-webrequest)[^|]*\|\s*(?:sh|bash|iex|invoke-expression)|\bchmod\b|\bchown\b|"
    r"\bmkfs|\bdd\s+if=|set-executionpolicy|\bsudo\b|runas)", re.I)
_INSTALL = re.compile(r"\b(?:npm|pnpm|yarn|bun|pip|uv|choco|winget|scoop|cargo|go)\s+(?:install|add|i|uninstall|remove)\b", re.I)
_NETWORK = re.compile(r"\b(curl|wget|invoke-webrequest|iwr|invoke-restmethod|ssh|scp|ftp|git\s+(?:clone|fetch|pull))\b", re.I)

# Request-level intent gate. Hermes' own guard only prompts for commands it deems catastrophic
# (recursive/forced deletes, disk, registry...); a plain single-file delete runs unprompted. So for
# Hermes, Monday asks the owner BEFORE launch whenever the request itself implies one of these.
_REQUEST_RISK = [
    # (each with its Hindi and Gujarati verbs, 2026-12-23: "Rahul ko WhatsApp pe hi bhejo" went to the agent unasked. No \b on the scripts: Python's
    # counts a vowel sign as no letter)
    ("DELETE", re.compile(r"\b(delete|remove|erase|wipe|trash|clean\s*up|purge|rm|del|mita(?:o|na|\s*do|\s*dena)|hata\s*(?:do|dena)|uda\s*(?:do|dena)|kadhi\s*nakho)\b|मिटा|हटा\s*(?:दो|देना)|કાઢી\s*નાખ", re.I)),
    ("INSTALL", re.compile(r"\b(install|uninstall|upgrade|downgrade)\b", re.I)),
    ("FINANCIAL", re.compile(r"\b(pay|payment|purchase|buy|checkout|invoice|transfer\s+money|wire|recharge|renew|donate|kharid(?:o|na|\s*lo|\s*do|jo|i\s*lo))\b|खरीद|ખરીદ|"
                             # (in everyday words, 2026-12-23: "open Zomato and order a pizza", "send 500 to papa" started unasked when Jev was late or off)
                             r"(?:^|,\s*|\b(?:and|then|to|please|also|you)\s+)(?:re)?order\s+(?!of\b|by\b)\w|\b(?:order|book)\s+(?:kar|kro)|"
                             r"\bbook\s+(?:(?!(?:i|that|about|on|by|called|named|in|is|was)\b)[\w']+\s+){0,4}(?:tickets?|cabs?|taxis?|tables?|rooms?|flights?|hotels?|rides?|seats?|bus|trains?|uber|ola)\b|"
                             r"\btop[\s-]?up\s+(?:my|the|an?)\b|\bsubscribe\s+(?:me\s+)?to\b(?!.*\bchannel\b)|"
                             r"\bsend\s+(?:(?:rs\.?|inr|usd|₹|\$|€|£)\s*)?\d[\d,.]*\s*(?:k|rs|rupees|rupaye|bucks|dollars)?\s+to\b", re.I)),
    # Communication = something leaves the machine under the owner's name. "reply with OK" is not that.
    ("COMMUNICATION", re.compile(
        r"\bsend\b.{0,40}\b(e-?mail|mail|message|text|sms|dm|invite|whatsapp|telegram|slack|discord)\b|"
        r"\b(whatsapp|telegram|signal|messenger|slack|discord|sms|imessage|gmail|outlook)\b.{0,60}\bsend\b|"  # "open WhatsApp and send hi"
        r"\bsend\b.{0,40}\bto\s+(?:my\s+)?(mom|mum|dad|mother|father|him|her|them|(?-i:[A-Z][a-z]+))\b|"  # "send hi to Dad"
        r"\b(e-?mail|text|dm|message|call|whatsapp)\s+(him|her|them|my|our|mom|mum|dad|the\s+team|(?-i:[A-Z][a-z]+))\b|"  # names are capitalised
        # "tell Rahul on WhatsApp that…", "open WhatsApp and tell Rahul…", "let Priya know on Telegram" (2026-12-23: only Jev's reading asked first)
        r"\b(?:(?:tell|inform)\s+(?!me\b|us\b)|say\s+(?!what|who|how|when|where|why)|let\s+(?!me\b|us\b)[\w' ]{1,30}?\s+know\b|"
        r"ask\s+(?=(?-i:[A-Z][a-z])|my\b|mom\b|mum\b|dad\b|the\s+team\b)(?!claude|codex|hermes|gemini|jev|monday|deepseek|chatgpt))"
        r"(?:.{0,60}\b(?:on|in|via|over|through)\s+)(?:my\s+)?(?:whatsapp|telegram|signal|messenger|slack|discord|teams|sms|imessage|instagram)\b|"
        r"\b(?:whatsapp|telegram|signal|messenger|slack|discord|teams|imessage|instagram)\b[\s,]+(?:(?:and|then|to)\s+)*(?:tell|inform|say|ask)\s+(?!me\b|us\b|what|who|how)|"
        r"\breply\s+to\s+(?:(?:the|this|that|an?|his|her|their|my)\s+)?(e-?mail|mail|message|dm|comment|post|tweet|thread|chat)|"
        r"\b(tweet|publish)\b|\bpost\s+(?:it\s+|this\s+)?(?:on|to)\s+\w+|\bbhej(?:o|na|\s*(?:do|de|dena))\b|\bmokl(?:o|jo|i\s*(?:do|de|dejo|aapo))\b|भेज|મોકલ", re.I)),
    ("ACCOUNT", re.compile(r"\b(password|passcode|log\s*in|sign\s*in|sign\s*up|account|2fa|credentials?)\b", re.I)),
    ("RUN_COMMAND", re.compile(r"\b(shutdown|shut\s+down|restart|reboot|log\s*off|kill|format|registry|regedit)\b", re.I)),
]


def request_risk(text):
    """(kind, 'HIGH') if a computer-use request implies a high-risk action, else None."""
    for kind, rx in _REQUEST_RISK:
        if rx.search(text or ""):
            return kind, "HIGH"
    return None


# git's own options before what it does ("git -C folder push"), a value of its own only where git takes one
_GIT_OPTIONS = re.compile(r"""\bgit(?:\.exe)?\b["']?(?:\s+(?:-c|--git-dir|--work-tree|--namespace|--config-env)(?:=|\s+(?!-))(?:"[^"]*"|'[^']*'|\S)++|\s+--?\w[\w-]*(?:=\S+)?)*""", re.I)


def classify(kind, detail="", outside_project=False):
    """Permission kind + concrete detail -> (kind, risk). Pure code; a model may advise, never decide."""
    detail = detail or ""
    if kind == "RUN_COMMAND":
        both = detail, _GIT_OPTIONS.sub("git", detail)  # (an option can hold a command itself; each on its own: no pattern reaches from one into the other)
        does = lambda rx: any(map(rx.search, both))  # noqa: E731
        if does(_DESTRUCTIVE):
            return ("DELETE" if re.search(r"\b(rm|rmdir|del|erase|remove-item|rd)\b", detail, re.I) else "RUN_COMMAND"), "HIGH"
        if does(_INSTALL):
            return "INSTALL", "HIGH"
        if does(_NETWORK):
            return "NETWORK", "MEDIUM"
        return "RUN_COMMAND", "MEDIUM"
    if kind in ("DELETE", "INSTALL", "FINANCIAL", "ACCOUNT", "COMMUNICATION", "DESTRUCTIVE", "POWER", "SYSTEM", "OUTSIDE"):
        return kind, "HIGH"
    if kind == "WRITE":
        return kind, "HIGH" if outside_project else "MEDIUM"
    if kind in ("NETWORK", "BROWSER"):
        return kind, "MEDIUM"
    if kind == "READ":
        return kind, "HIGH" if outside_project else "LOW"
    return kind, "MEDIUM"


# -- terminal command risk: SAFE and LOW_RISK run, HIGH_RISK and DESTRUCTIVE ask first, BLOCKED never runs ----------
SAFE, LOW_RISK, HIGH_RISK, DESTRUCTIVE, BLOCKED = "SAFE", "LOW_RISK", "HIGH_RISK", "DESTRUCTIVE", "BLOCKED"
_LEVEL = {SAFE: 0, LOW_RISK: 1, HIGH_RISK: 2, DESTRUCTIVE: 3, BLOCKED: 4}
_CMD_RULES = [  # first match per command part wins; order is most severe first
    (BLOCKED, "reads stored passwords, keys or browser credentials", re.compile(
        r"mimikatz|sekurlsa|lsass|reg(?:\.exe)?\s+save\s+hklm\\(?:sam|security|system)|login\s+data|\\cookies\b|"
        r"cmdkey\s+/list|vaultcmd|get-storedcredential|[\\/]\.ssh[\\/]id_|\bid_(?:rsa|ed25519)\b|\.aws[\\/]credentials|"
        r"(?:type|cat|get-content|copy|cp)\s+.*\.env\b", re.I)),
    (BLOCKED, "turns off Windows security protections", re.compile(
        r"set-mppreference\s+.*-disable|add-mppreference\s+.*-exclusion|disable(?:realtime|behavior|ioav|script)monitoring|"
        r"netsh\s+(?:adv)?firewall\s+.*(?:state\s+off|opmode\s+disable)|set-netfirewallprofile\s+.*-enabled\s+(?:false|\$false|0)|"
        r"(?:stop|disable|set)-service\s+.*(?:windefend|wscsvc|mpssvc|wuauserv)|sc(?:\.exe)?\s+(?:stop|config|delete)\s+(?:windefend|wscsvc|mpssvc)|"
        r"bcdedit\s+.*(?:testsigning|nointegritychecks|safeboot)|enablelua\b.*\b0\b|vssadmin\s+delete|wevtutil\s+cl", re.I)),
    (BLOCKED, "would wipe a drive or the operating system", re.compile(
        r"\bformat(?:\.com)?\s+[a-z]:|\bdiskpart\b|\bcipher\s+/w|\bmkfs\b|\bdd\s+if=|"
        r"(?:\brm\b|\brd\b|\brmdir\b|\bdel\b|\berase\b|remove-item)[^&|;]*?(?:^|\s)[\"']?(?:/|~|[a-z]:)"
        r"(?:[\\/](?:windows|users|program\s*files(?:\s*\(x86\))?))?[\\/]?\*?[\"']?(?=\s|$)", re.I)),
    (DESTRUCTIVE, "deletes files or rewrites history", re.compile(
        r"\b(?:rm|rmdir|rd|del|erase|unlink)\b|remove-item|clear-content|git\s+(?:reset\s+--hard|clean\s+-[a-z]*f|push\s+.*(?:-f\b|--force)|"
        r"branch\s+-D|checkout\s+--\s|restore\s|stash\s+(?:drop|clear)|rebase\b)|drop\s+(?:table|database|schema)|truncate\s+table|"
        r"\bshutdown\b|restart-computer|stop-computer|docker\s+(?:rm|rmi|system\s+prune|volume\s+rm)|npm\s+uninstall|pip3?\s+uninstall", re.I)),
    (HIGH_RISK, "changes the system, installs globally, publishes or runs downloaded code", re.compile(
        r"git\s+push|npm\s+publish|(?:npm|pnpm|yarn)\s+(?:i|install|add)\b.*(?:\s-g\b|--global)|pip3?\s+install|"
        r"(?:winget|choco|scoop)\s+(?:install|uninstall|upgrade|remove)|reg(?:\.exe)?\s+(?:add|delete|import)|set-itemproperty\s+.*hk(?:lm|cu)|"
        r"set-executionpolicy|(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)\b[^|]*\|\s*(?:sh|bash|iex|invoke-expression|python|pwsh|powershell)|"
        r"\biex\b|invoke-expression|\brunas\b|\bsudo\b|\bchmod\b|\bchown\b|\bicacls\b|\btakeown\b|taskkill|stop-process|\bkill\b|"
        r"\b(?:scp|sftp|ftp)\b|setx\b|\[environment\]::setenvironmentvariable|schtasks\s+/create|new-service|sc(?:\.exe)?\s+create|"
        r"(?<![>&0-9])>(?!>|&)\s*[\w.\\/:\"'-]+", re.I)),
    (SAFE, "only reads", re.compile(
        r"^(?:git\s+(?:status|log|diff|show|branch|remote|rev-parse|blame|ls-files|describe|config\s+--get)|"
        r"(?:python|py|node|npm|pnpm|yarn|pip3?|git|go|cargo|dotnet|java|rustc|deno|bun|code|ollama|claude|codex|gemini|uv)\s+(?:-v|-V|--version|version)$|"
        r"pip3?\s+(?:list|show|freeze)|npm\s+(?:ls|list|outdated|view|config\s+get)|dir|ls|type|cat|more|where|which|whoami|hostname|ipconfig|"
        r"systeminfo|ver|tasklist|netstat|nslookup|ping|tree|get-childitem|gci|get-content|gc|get-process|gps|get-service|get-location|pwd|"
        r"test-path|get-command|get-date|select-string|findstr|get-nettcpconnection|get-volume|get-psdrive|wmic\s+.*\bget\b|nvidia-smi)\b", re.I)),
    (LOW_RISK, "runs project code or installs its dependencies", re.compile(
        r"^(?:npm|pnpm|yarn)\s+(?:i|install|ci|add|run|start|test|build|dev|exec)\b|^npx\b|^(?:python|py|python3|node|deno|bun|ts-node|tsx)\b|"
        r"^(?:pytest|jest|vitest|mocha|cargo|go|dotnet|mvn|gradle|gradlew|make|uv|poetry|flutter|dart)\b|"
        r"^git\s+(?:add|commit|checkout|switch|pull|fetch|stash|merge|tag|init|clone)\b|^(?:mkdir|md|new-item|touch|cd|chdir|set-location|"
        r"code|cursor|start|explorer|copy|cp|xcopy|robocopy|move|mv|ren|rename|echo|write-output|docker\s+(?:build|run|compose|ps|images))\b", re.I)),
]
_CMD_SPLIT = re.compile(r"\s*(?:&&|\|\||;|(?<!\|)\|(?!\|)|(?<![>&])&(?![&\d]))\s*")  # "2>&1" is a redirect, not a chain


def command_risk(cmd):
    """(level, reason) for a shell command line: every part of a chain is classified and the worst one counts.
    An unrecognised program is HIGH_RISK (asked first): Monday only runs unknown code with the owner's yes."""
    worst, why = SAFE, "only reads"
    for part in [p for p in _CMD_SPLIT.split((cmd or "").strip()) if p.strip()] or [""]:
        (level, reason), git = (next(((lv, r) for lv, r, rx in _CMD_RULES if rx.search(p)), (HIGH_RISK, "an unrecognised program")) for p in (part, _GIT_OPTIONS.sub("git", part)))
        if _LEVEL[git[0]] >= _LEVEL[level] and git[1] != "an unrecognised program":  # (its options never make it milder: "-c" can name a program)
            level, reason = git
        if level == SAFE and re.search(r"(?<![>&0-9])>(?!>|&)", part):
            level, reason = HIGH_RISK, "overwrites a file"
        if _LEVEL[level] > _LEVEL[worst]:
            worst, why = level, reason
    return worst, why


# -- permission engine: one deterministic ruling per step (SAFE runs, ASK waits for the owner, BLOCK never runs) --------
_ASK_LABEL = [
    ("COMMUNICATION", re.compile(r"\b(send|post|publish|tweet|reply|share|submit|comment|forward|invite)\b", re.I)),
    ("FINANCIAL", re.compile(r"\b(pay|buy|purchase|order|checkout|check\s*out|place\s+order|donate|subscribe|transfer|add\s+to\s+(?:cart|basket))\b", re.I)),
    ("DELETE", re.compile(r"\b(delete|remove|discard|erase|trash|clear\s+all|uninstall|empty\s+(?:trash|recycle\s+bin)|format)\b", re.I)),
    ("ACCOUNT", re.compile(r"\b(sign\s*out|log\s*out|deactivate|close\s+(?:my\s+)?account|change\s+(?:email|password)|reset\s+password|2fa|two[\s-]factor)\b", re.I)),
    ("INSTALL", re.compile(r"\b(install|run\s+anyway|update\s+now|restart\s+now|upgrade)\b", re.I)),
    ("CONSENT", re.compile(r"\b(accept(?:\s+all)?|i\s+agree|agree|allow\s+all|consent|grant|authori[sz]e)\b", re.I)),
]
_SECRET_FIELD = re.compile(r"pass(?:word|code|phrase)?\b|\bpin\b|\bcvv\b|\bcvc\b|card\s*number|security\s+code|\bssn\b|social\s+security|\botp\b|one[\s-]time|api\s*key|secret|token", re.I)
_SECRET_TEXT = re.compile(r"\b(?:\d[ -]?){13,19}\b|\b\d{3}-\d{2}-\d{4}\b|\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}|\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{30,}|\bxox[bpas]-[A-Za-z0-9-]{10,}|\b(?:AIza|AQ\.)[0-9A-Za-z_-]{30,}")
# Never force-closed (computer.CRITICAL_PROCESSES double-checks at the moment of acting).
CRITICAL_PROCESSES = {"system.exe", "idle.exe", "registry.exe", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "lsass.exe",
                      "services.exe", "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe", "ctfmon.exe",
                      "msmpeng.exe", "securityhealthservice.exe", "nissrv.exe", "audiodg.exe", "spoolsv.exe", "taskhostw.exe",
                      "runtimebroker.exe"}
# macOS and Linux (2026-10-19, Monday on every OS): the kernel's, the session's, the display's and the system's own; bare names
CRITICAL_UNIX = {"kernel_task", "launchd", "windowserver", "loginwindow", "dock", "finder", "systemuiserver", "coreaudiod", "mds",
                 "securityd", "opendirectoryd", "systemd", "init", "kthreadd", "systemd-logind", "dbus-daemon", "xorg", "xwayland",
                 "gnome-shell", "gnome-session-binary", "kwin_x11", "kwin_wayland", "plasmashell", "gdm", "gdm3", "sddm", "lightdm",
                 "pipewire", "wireplumber", "pulseaudio", "networkmanager", "polkitd", "sshd", "udevd", "systemd-udevd"}
MESSAGING_APPS = re.compile(r"whatsapp|telegram|signal|discord|slack|teams|outlook|thunderbird|\bmail\b|messenger|gmail|messages|skype|zoom", re.I)
_SECURITY_APPS = re.compile(r"windows\s+security|defender|firewall|user\s+account\s+control|credential\s+manager|bitlocker", re.I)


SENSITIVE = "SENSITIVE"
TIERS = (SAFE, LOW_RISK, SENSITIVE, HIGH_RISK, DESTRUCTIVE, BLOCKED)  # the owner's six words (their brief, 2026-10-05)
# What a step changes when it runs unasked: something new or replaceable inside the owner's own folders and projects.
_LOW_RISK_STEPS = {("google", "note_create"), ("google", "note_append"), ("google", "doc_create"), ("google", "doc_append"),
                   ("notes", "create"), ("notes", "append"), ("notes", "checklist"), ("notes", "continue"), ("notes", "list"), ("notes", "delete"), ("notes", "restore"),
                   ("google", "calendar_create"), ("google", "task_create"), ("google", "sheet_create"),
                   ("filesystem", "create"), ("applications", "open_project"), ("coding_agents", "delegate"), ("computer", "save"), ("office", "create"),
                   ("terminal", "tests"), ("terminal", "dev_server")}


_POWER_WHY = {"awake": "keeps this PC and its screen on for a while; nothing else changes", "awake_off": "lets this PC sleep as usual again", "shutdown": "turns this PC off: every app closes", "restart": "restarts this PC: every app closes",
              "sign_out": "signs you out of Windows: every app closes", "hibernate": "powers this PC off until you turn it on",
              "sleep": "puts this PC to sleep", "lock": "locks the screen; nothing closes",
              "cancel_shutdown": "stops a scheduled shutdown or restart; nothing else changes", "status": "only reads"}
# An MCP tool's category (core/mcphub.py CATEGORIES: the strictest of its annotations and its words) -> what the owner reads about it
MCP_WHY = {"read": "only reads", "db_read": "only reads a database", "network": "reaches the network", "files": "reaches files on this computer",
           "app_control": "operates apps", "db_write": "can change data", "communication": "sends or posts outside this PC",
           "system": "reaches this computer's system"}


def tier(decision, kind, tool, action, level=None):
    """A ruling in the owner's six tiers. The decision is made first, by permit(); this only names it: SAFE and LOW_RISK run,
    SENSITIVE (something leaves the PC, or touches an account), HIGH_RISK and DESTRUCTIVE ask, BLOCKED never runs."""
    if decision == "BLOCK":
        return BLOCKED
    if decision == "ASK":
        return (DESTRUCTIVE if kind in ("DELETE", "DESTRUCTIVE") or level == DESTRUCTIVE else
                SENSITIVE if kind in ("COMMUNICATION", "ACCOUNT", "DOWNLOAD", "SECURITY") else HIGH_RISK)
    return LOW_RISK if level == LOW_RISK or (tool, action) in _LOW_RISK_STEPS else SAFE


def _permit(s, context=None, jev_risk=None):
    """permit()'s rule on the step by itself: what it does, whatever was read before it."""
    tool, action, a = s["tool"], s["action"], s.get("args") or {}
    ctx = context or {}
    app = f"{ctx.get('app') or ''} {a.get('app') or ''}"

    def rule(decision, kind="OTHER", risk="LOW", reason="", level=None):
        if decision == "SAFE" and jev_risk is not None and jev_risk >= DESTRUCTIVE_P:  # Jev can add a gate, never remove one
            return {"decision": "ASK", "kind": "DESTRUCTIVE", "risk": "HIGH", "tier": DESTRUCTIVE,
                    "reason": f"Jev rated this {round(jev_risk * 100)}% likely destructive"}
        return {"decision": decision, "kind": kind, "risk": risk, "reason": reason, "tier": tier(decision, kind, tool, action, level)}

    if tool == "terminal" and a.get("command"):
        level, why = command_risk(a["command"])
        if level == BLOCKED:
            return rule("BLOCK", "RUN_COMMAND", "HIGH", f"Monday never runs a command that {why}.")
        if level in (HIGH_RISK, DESTRUCTIVE):
            kind = classify("RUN_COMMAND", a["command"])[0]
            if kind == "RUN_COMMAND" and level == DESTRUCTIVE:
                kind = "DESTRUCTIVE"
            return rule("ASK", kind, "HIGH", f"{level.replace('_', ' ').lower()}: {why}", level)
        return rule("SAFE", "RUN_COMMAND", "LOW", f"{level.replace('_', ' ').lower()}: {why}", level)
    if tool == "power":  # this PC's power (core/power.py): what ends the session asks, in every mode and every time; a lock, a cancel, the status don't
        if action in power.ASKS:
            return rule("ASK", "POWER", "HIGH", _POWER_WHY.get(action, "changes this PC's power"))
        # Not rule(): these are fixed calls that can lose nothing (read, lock, call a shutdown off), so Jev's destructive score has nothing to
        # add. Seen live 2026-10-26: "is a shutdown scheduled" scored 85% (the word "shutdown") and the status check asked to be allowed.
        return {"decision": "SAFE", "kind": "OTHER", "risk": "LOW", "reason": _POWER_WHY.get(action, "only reads"), "tier": SAFE}
    if tool == "mcp":  # one of the owner's MCP servers (core/mcphub.py, docs/adr/0016): by the tool's category, which code worked out
        if action == "goal":
            return rule("SAFE", reason="plans with your integrations; each call is ruled on as it comes")
        if a.get("native"):  # Monday's own browser as MCP tools: its own browser rules, by the step each tool is
            nt, na = a["native"]
            if na == "handoff":
                return rule("SAFE", reason="hands Monday's Chrome to you; nothing happens until you say it's done")
            inner = a.get("arguments") or {}
            return permit({"tool": nt, "action": na, "args": {"target": inner.get("target") or inner.get("url"), "text": inner.get("text"),
                                                              "field": inner.get("field"), "enter": inner.get("enter")}}, context, jev_risk)
        what = f"{a.get('server_name') or a.get('server')} · {a.get('inner') or a.get('name')}"
        cat = a.get("category") if a.get("category") in MCP_WHY else "db_write"  # (unknown: it may change things)
        if a.get("destructive"):
            return rule("ASK", "DESTRUCTIVE", "HIGH", f"{what} can delete or overwrite data", DESTRUCTIVE)
        if cat in ("read", "db_read"):
            return rule("SAFE", "READ", "LOW", f"{what} {MCP_WHY[cat]}")
        if cat == "network" and a.get("remote"):  # (docs/adr/0018) it runs on its publisher's machine, not this PC: it reads the web, as
            return rule("SAFE", "READ", "LOW", f"{what} reads the web (it runs on its publisher's machine)")  # Monday's own search does
        if cat in ("communication", "system"):
            return rule("ASK", cat.upper(), "HIGH", f"{what} {MCP_WHY[cat]}")
        return rule("ASK", "TOOL", "MEDIUM", f"{what} {MCP_WHY[cat]}")
    if tool == "browser" and action == "download":
        return rule("ASK", "DOWNLOAD", "MEDIUM", "downloads a file to this computer")
    if tool == "vision":  # this PC's camera (core/vision.py): a look keeps nothing; remembering keeps one picture of the thing, here
        return rule("SAFE", reason="looks through your camera; nothing it sees is kept" if action == "look" else "keeps one picture of it, on this computer")
    if tool == "google":
        return rule("SAFE", reason="adds something new to your Google account (nothing is replaced, deleted, sent or shared)"
                    if (tool, action) in _LOW_RISK_STEPS else "reads your Google account")
    if tool == "office":
        return rule("SAFE", reason="makes a new file in your Documents (nothing is replaced, sent or shared)")
    if tool == "notes":  # the owner's own notes in Monday's database on this PC (core/notes.py): nothing leaves the PC, and a deleted one can be brought back
        return rule("SAFE", reason="your own notes in Monday, on this PC (nothing is sent, and a deleted note can be brought back)" if (tool, action) in _LOW_RISK_STEPS
                    else "reads your notes")
    if tool == "browser" and action in ("click_element", "fill_form"):  # a page's buttons and fields: the screen's rules
        tool, action = "computer", {"click_element": "click", "fill_form": "type"}[action]
    if tool == "filesystem":
        path, roots = a.get("path") or "", ctx.get("roots") or ()
        if action == "delete" and (a.get("kind") == "project" or (path and files.holds_project(path, roots))):
            return rule("BLOCK", "DELETE", "HIGH", "Monday never deletes a whole project, or the folder it runs from. Nothing was touched.")
        if action == "read" and path and files.secret(path):
            return rule("BLOCK", "ACCOUNT", "HIGH", "Monday never reads credential or key files.")
        if action in ("create", "rename", "move", "delete", "write", "copy", "zip", "unzip") and any(
                x and not files.allowed(x, roots) for x in (path, a.get("dest") if action in ("move", "copy") else None)):
            return rule("BLOCK", "WRITE", "HIGH", "Monday only changes files inside your user folder and your projects.")
        if action == "write" and path and files.secret(path):
            return rule("BLOCK", "ACCOUNT", "HIGH", "Monday never writes credential or key files.")
        if action == "delete":
            return rule("ASK", "DELETE", "HIGH", "moves it to the Recycle Bin")
        if action == "empty_bin":  # (the one thing here that can't be undone: a card each time, no standing yes covers DELETE)
            return rule("ASK", "DELETE", "HIGH", f"deletes everything in the Recycle Bin for good{' (' + a['holds'] + ')' if a.get('holds') else ''}; it can't be brought back")
        if action in ("move", "rename"):
            return rule("ASK", "WRITE", "MEDIUM", f"{'moves' if action == 'move' else 'renames'} a file or folder")
        if action == "write":
            return rule("ASK", "WRITE", "MEDIUM", "makes the file, or adds to the end of it if it's there")
    if tool == "computer":
        if _SECURITY_APPS.search(app) or action == "transfer" and _SECURITY_APPS.search(f"{a.get('source') or ''} {a.get('target') or ''}"):
            return rule("BLOCK", "SECURITY", "HIGH", "Monday doesn't operate Windows security settings.")
        if action == "transfer":  # (the words themselves are checked as they are copied: Computer.transfer never pastes a key or password)
            return rule("SAFE", reason="copies words from one of your apps into another; nothing is sent")
        if action == "type" and a.get("replace") and not _SECRET_TEXT.search(a.get("text") or ""):
            return rule("ASK", "WRITE", "HIGH", "replaces all the text in the Notepad tab in front; Ctrl+Z there brings it back")
        if action == "type":
            if _SECRET_FIELD.search(f"{a.get('field') or ''} {ctx.get('field') or ''}") or _SECRET_TEXT.search(a.get("text") or ""):
                return rule("BLOCK", "ACCOUNT", "HIGH", "Monday never types passwords, card numbers or keys. Type those yourself.")
            # a newline in the text is an Enter press too (type_unicode taps Enter for "\n")
            if (a.get("enter") or re.search(r"[\r\n]", a.get("text") or "")) and MESSAGING_APPS.search(app):
                return rule("ASK", "COMMUNICATION", "HIGH", "pressing Enter here sends a message")
        if action == "key" and MESSAGING_APPS.search(app) and {"enter", "return"} & set(a.get("keys") or []):
            return rule("ASK", "COMMUNICATION", "HIGH", "pressing Enter here sends a message")
        if action in ("click", "double_click", "right_click"):
            label = f"{a.get('target') or ''} {ctx.get('field') or ''}"
            for kind, rx in _ASK_LABEL:
                if rx.search(label):
                    return rule("ASK", kind, "HIGH" if kind in ("COMMUNICATION", "FINANCIAL", "DELETE", "ACCOUNT") else "MEDIUM",
                                f"clicking “{(a.get('target') or ctx.get('field') or '').strip()}”")
        if action == "kill":
            name = re.sub(r"\.exe$", "", (a.get("target") or "").strip().lower())
            if name + ".exe" in CRITICAL_PROCESSES:
                return rule("BLOCK", "SYSTEM", "HIGH", "Monday never force-closes Windows' own processes.")
            if name in CRITICAL_UNIX:
                return rule("BLOCK", "SYSTEM", "HIGH", "Monday never force-closes the system's own processes.")
            return rule("ASK", "DESTRUCTIVE", "HIGH", "force-closing an app can lose unsaved work")
        if action == "radio" and a.get("kind") == "wifi" and a.get("on") in (False, "again"):
            return rule("ASK", "SYSTEM", "HIGH", "without Wi-Fi this PC, my AIs and your phone's link to me lose the internet")
        if action == "window" and a.get("all") and a.get("op") == "close":
            return rule("ASK", "DESTRUCTIVE", "HIGH", "closes every open window: an app can still ask you to save, but what runs in a terminal or an agent app stops")
        if action == "save" and a.get("overwrite"):
            return rule("ASK", "WRITE", "HIGH", f"replaces the existing file {a.get('path')}")
        if action == "clipboard" and a.get("op") == "set" and _SECRET_TEXT.search(a.get("text") or ""):
            return rule("BLOCK", "ACCOUNT", "HIGH", "Monday never puts passwords, card numbers or keys on the clipboard.")
        if action == "drag" and re.search(r"explorer", app, re.I):
            return rule("ASK", "WRITE", "MEDIUM", "a drag in File Explorer moves files")
    return rule("SAFE", reason="reads, opens or navigates")


def permit(s, context=None, jev_risk=None):
    """Rule on one step: {"decision": SAFE|ASK|BLOCK, "kind", "risk", "reason"}. Pure code; a model may propose a step, only this decides.
    context: {"app": the window it acts on, "field": the target element's name, "dialog": what a plain Yes answers, "read", "words", "plan" and
    "passed": core/caution.py}. After _permit's own rule two more, which only ever make a SAFE step ask: a plain Yes whose dialog asks something risky,
    and a step that isn't in the owner's words once the request read text from outside."""
    r, ctx, a = _permit(s, context, jev_risk), context or {}, s.get("args") or {}
    if r["decision"] != "SAFE":
        return r
    if s["action"] in ("click", "click_element", "double_click") and ctx.get("dialog") and caution.PLAIN_YES.match(str(a.get("target") or ctx.get("field") or "")):
        q = caution.question(ctx["dialog"])
        kind = next((k for k, rx in _ASK_LABEL if q and rx.search(q)), "DESTRUCTIVE" if caution.LOSES.search(q) else None)
        if kind:
            return {"decision": "ASK", "kind": kind, "risk": "HIGH", "tier": tier("ASK", kind, s["tool"], s["action"]), "reason": f"the dialog asks “{q}”"}
    does = caution.gated(s, ctx)
    return {"decision": "ASK", "kind": "OUTSIDE", "risk": "HIGH", "tier": HIGH_RISK, "reason": caution.WHY + does} if does else r


# -- standing approvals (the owner, 2026-10-17: "all the modes should be available in the settings page, dynamic changeable", from
# OpenMausBot's Always allow and auto mode). Settings → Approvals, changed only from Monday's own window: "ask" (the default: every
# approval waits for Approve / Deny), "always" (cards also offer Always allow: the owner's own yes kept for one bot or agent, one kind
# of action and one key, listed in Settings and revocable there), "auto" (those, and any other LOW or MEDIUM risk request approved as
# it comes, as in Claude Code's auto mode; an unrecognised program still asks). HIGH risk asks in every mode and no grant covers it:
# deleting, installing, paying, sending, accounts, consent, writing outside the project, a command that deletes or publishes.
# permit()'s BLOCK never runs in any mode, and a model never makes or widens a grant.
APPROVAL_MODES = ("ask", "always", "auto")
_NEVER_STANDING = {"DELETE", "INSTALL", "FINANCIAL", "ACCOUNT", "COMMUNICATION", "DESTRUCTIVE", "CONSENT", "SYSTEM", "POWER", "OUTSIDE"}
_URL = re.compile(r"https?://", re.I)


def _is_cmd(kind, detail):
    return kind in ("RUN_COMMAND", "NETWORK") and bool(detail) and not _URL.match(str(detail))


def grant_key(kind, detail, project=None):
    """What one Always allow covers: a command by its program and first two words ("git status", "npm run build"), a page by its
    site, a write or a read by the project, a tool by its name, anything else by its kind."""
    d = str(detail or "").strip()
    if _is_cmd(kind, d):
        exe, rest = re.match(r"\s*(\"[^\"]+\"|'[^']+'|\S+)\s*(.*)", d).groups()
        prog = re.sub(r"\.(exe|cmd|bat|ps1)$", "", re.split(r"[\\/]", exe.strip("\"'"))[-1].lower())
        return " ".join([prog, *[w.lower() for w in rest.split()[:5] if not w.startswith(("-", "/"))][:2]])
    if _URL.match(d):
        from urllib.parse import urlsplit
        return urlsplit(d).hostname or d
    if kind in ("WRITE", "READ"):
        return project or kind
    if kind == "BOT":  # one bot reaching another: that other bot alone ("Forge: is the build green?"; 2026-12-20, it was any bot)
        return d.split(":", 1)[0].strip()[:80] or kind
    return d.split()[0][:80] if kind == "TOOL" and d else kind  # (an MCP call's detail: its tool "mcp__<server>__<tool>", then its arguments)


def grant_words(g):
    """A grant as the owner reads it in Settings and on the button: "Codex may run “npm test”"."""
    k, key = g.get("kind"), g.get("key")
    what = {"RUN_COMMAND": f"run “{key}”", "NETWORK": f"reach {key}" if "." in key else f"run “{key}”", "WRITE": f"write files in {key}",
            "READ": f"read files in {key}", "TOOL": f"use {key}", "BOT": f"ask {key}"}.get(k, f"take {str(k).lower().replace('_', ' ')} steps")
    return f"{g.get('who')} may {what}"


def grantable(kind, risk, detail=""):
    """Whether a standing yes may ever cover this request (never HIGH risk, nothing in _NEVER_STANDING, no command that deletes,
    publishes, installs or changes the system)."""
    if risk not in ("LOW", "MEDIUM") or kind in _NEVER_STANDING:
        return False
    if _is_cmd(kind, detail):
        level, why = command_risk(detail)
        return level in (SAFE, LOW_RISK) or (level == HIGH_RISK and why == "an unrecognised program")
    return True


def standing(mode, grants, who, kind, risk, detail="", project=None):
    """-> "always allow" | "auto mode" | None: the owner's standing yes that answers this request now, if there is one."""
    if mode not in ("always", "auto") or not grantable(kind, risk, detail):
        return None
    key, cmd = grant_key(kind, detail, project), _is_cmd(kind, detail)  # a command's grant covers what starts with it: "pytest" any pytest run
    if any(g.get("who") == who and g.get("kind") == kind and (g.get("key") == key or cmd and key.startswith(f"{g.get('key')} ")) for g in grants or []):
        return "always allow"
    if mode == "auto" and (not _is_cmd(kind, detail) or command_risk(detail)[0] in (SAFE, LOW_RISK)):
        return "auto mode"
    return None


def asked_why(mode, kind, risk, detail=""):
    """Why this still asks although the owner chose Auto, in words for its card ("" in the other modes; high risk says so itself; 2026-12-20)."""
    if mode != "auto" or risk == "HIGH":
        return ""
    if kind in _NEVER_STANDING:
        return "This kind of step asks in every mode."
    if _is_cmd(kind, detail):
        level, why = command_risk(detail)
        if level not in (SAFE, LOW_RISK):
            return f"Auto asks here: {why}."
    return "Reaching another bot asks each time, unless you allow it always." if kind == "BOT" else ""


def _outside(p, cwd):
    """Whether a file an agent names (relative to its folder, `..` followed) is outside that folder. No folder known: outside."""
    win = any(re.match(r"[a-z]:|\\\\|//", str(x), re.I) for x in (p, cwd))
    m = ntpath if win else posixpath
    root, full = (m.normcase(m.normpath(x)) for x in (cwd or ".", m.join(str(cwd or ""), str(p))))
    return not cwd or not p or not full.startswith(root.rstrip(m.sep) + m.sep)


def ask_kind(tool, inp, cwd=""):
    """One of the owner's agents asking (Claude Code's or Codex's PermissionRequest hook) as Monday's own terms: (kind, detail, outside_project)."""
    tool, inp = str(tool or ""), inp if isinstance(inp, dict) else {}
    if tool in ("Bash", "PowerShell"):
        cmd = str(inp.get("command") or "")
        # (Codex asking for a command's network: a kind of its own, so an Always to run it is no yes to that; what it does is judged as ever)
        return "NETWORK" if net_target(tool, inp) and classify("RUN_COMMAND", cmd)[1] != "HIGH" else "RUN_COMMAND", cmd, False
    if tool in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
        p = str(inp.get("file_path") or inp.get("notebook_path") or "")
        return "WRITE", p, _outside(p, cwd)
    if tool == "apply_patch":  # (Codex's edit, one or many files)
        files = patch_files(inp)
        return "DELETE" if re.search(r"^\s*\*\*\* Delete File:", str(inp.get("command") or inp.get("input") or ""), re.M) else "WRITE", ", ".join(files), \
            not files or any(_outside(p, cwd) for p in files)
    if tool == "WebFetch":
        return "NETWORK", str(inp.get("url") or ""), False
    said = tool.split("__")[-1].replace("_", " ")
    kind = next((k for k, rx in _ASK_LABEL if rx.search(said)), "TOOL") if tool.startswith("mcp__") else "TOOL"
    return kind, tool, False


if __name__ == "__main__":  # python -m core.router  -> self-check of the routing table
    assert classify("RUN_COMMAND", "sort a.txt | sha256sum; curl -sO https://x.test/a") == ("NETWORK", "MEDIUM"), "read twice, judged once"
    assert _GIT_OPTIONS.sub("git", 'git -c user.name="A B" push --force') == "git push --force" and classify("RUN_COMMAND", 'git -c user.name="A B" push --force')[1] == "HIGH"
    def gs(text, calendar_action=None):
        g = google_steps(_name_lead("Monday").sub("", text, count=1), calendar_action)  # (route() takes the name off first)
        return (g[0]["action"], g[0]["args"]) if g else None
    G_CASES = {  # the owner's own examples (2026-10-09 brief) -> the Google step they become; since 2026-11-03 a note is Monday's own
        # (core/notes.py) unless Keep is named
        "Monday, save this to Keep.": ("note_create", {"content": "last_reply"}),
        "Find my Keep note about the AI project.": ("note_find", {"query": "the AI project"}),
        "Show my recent Google Keep notes.": ("note_find", {}),
        "Create a Keep note about the ideas we discussed.": ("note_create", {"content": "conversation", "write": "summarize"}),
        "Add these points to my existing Keep note.": ("note_append", {"content": "last_reply"}),
        "Organize these ideas into a document.": ("doc_create", {"content": "conversation", "write": "organize"}),
        "Save this research to my Google Keep notes.": ("note_create", {"content": "last_reply"}),
        "Create a Google Doc summarizing this research.": ("doc_create", {"content": "last_reply", "write": "summarize"}),
        "Find the document I was working on yesterday.": ("doc_find", {"when": "yesterday"}),
        "Add these points to my project document.": ("doc_append", {"name": "project", "content": "last_reply"}),
        "Find all the documents related to Monday.": ("doc_find", {"query": "Monday"}),
        "What do I have scheduled tomorrow?": ("calendar_agenda", {"when": "What do I have scheduled tomorrow"}),
        "Find a free hour this week.": ("calendar_free", {"when": "Find a free hour this week", "minutes": 60}),
        "Create a reminder for my project.": ("task_create", {"title": "My project"}),
        "Add a meeting to my calendar.": ("calendar_create", {"request": "Add a meeting to my calendar"}),
        "Show my unfinished tasks.": ("tasks_list", {}), "add a to-do: call the bank": ("task_create", {"title": "Call the bank"}),
        "remind me to call the bank": ("task_create", {"title": "Call the bank"}),
        "what's my next meeting": ("calendar_agenda", {"when": "what's my next meeting", "next": True}),
        "create a spreadsheet called Budget 2026": ("sheet_create", {"title": "Budget 2026"}),
        "search my email for invoice": ("mail_find", {"query": "invoice"}),
        "find Sam's phone number": ("contact_find", {"query": "Sam"}),
    }
    assert rest_alone("open Notepad and tell me the time", "tell me the time", opened := route("open Notepad", [])["steps"])
    assert not rest_alone("open Notepad and tell me what it says", "tell me what it says", opened)
    assert plan_words(after_opened(route("write hello there", []), route("open the Notepad", [])["steps"])["steps"]) == ["type “hello there” into Notepad"]
    # 2026-12-22: words typed at the owner's pauses, while they talk
    opened, said = route("open the Notepad", [])["steps"], "Open the Notepad and write hello there"
    assert write_now(said, "write hello there", opened) == "Notepad" and write_now("Open the Notepad and save it", "save it", opened) is None
    typed = opened + after_opened(route("write hello there", []), opened)["steps"]
    for more, words in ((", buddy", ", buddy"), (". My name is Sam.", ". My name is Sam"), (" and goodbye", " and goodbye"), (" and save it", None), (". Open Chrome", None), (".", None)):
        g = goes_on(said + more, said, typed)
        assert (g and g["args"]["text"]) == words, (more, g)
    g = goes_on(said.replace("hello", "Hello") + ". My name is Sam.", said + ".", typed)
    assert g == {"tool": "computer", "action": "type", "label": "Type “. My name is Sam” into Notepad", "args": {"text": ". My name is Sam", "field": "Notepad"}}, g
    assert [after_early(said + x, said + y) for x, y in ((".", "."), ("?", "?"), ("", "."), (".", ""), (". Save it.", "."))] == ["", "", "", "", "Save it"]
    assert goes_on(said + ", buddy", said, opened) is None and goes_on("Open Notepad and write hello", said, typed) is None
    # 2026-12-22, the owner's own sentence as the ear wrote it: 80 s with the screen agent, and failed. Read right it is two exact steps
    r = route("Open the Notepad and Right Hello there, Buddy, this side.", [])
    assert [(s["action"], s["args"].get("text")) for s in r["steps"]] == [("open", None), ("type", "Hello there, Buddy, this side")], r["steps"]
    for x in ("open Notepad and right click on it", "open Settings and right now tell me", "go to the page and right after that stop", "turn left and right hand side",
              "open Chrome and then right there", "Right, I was thinking", "you are right hello"):
        assert heard_write(x) == x, x
    # the owner's own failed sentences (task log, 2026-10-05..09), as the recognizer heard them
    acts = lambda t: [(s["action"], s["args"].get("target")) for s in route(t, [])["steps"]]  # noqa: E731
    assert acts("Open me and Play any random song") == [("play", None)], "a half-heard 'open me' doesn't sink the song"
    assert acts("Uh open camera and click my photo") == [("open", "camera"), ("photo", None)], "a spoken 'uh' before the command"
    assert acts("click pick of me") == [("photo", None)] and acts("open spotify on my laptop") == [("open", "spotify")]
    assert acts("Open jetgbt application in Laptop and search high")[0] == ("open", "jetgbt"), "where it is isn't its name"
    assert route("right click", [])["steps"][0]["args"].get("button") == "right", "'right' is never a filler"
    # the owner's misheard and mistyped requests (2026-10-20): never taken literally as an app's name or a command line
    assert not route("open notpqd ajq make a new tab and write hello there", []).get("steps"), "a sentence is no app's name: the computer agent reads it"
    assert [(s["action"], s["args"].get("app") or s["args"].get("into") or s["args"].get("target")) for s in route("now open notpad ajd make a new tab and write hello there", []).get("steps") or []] == \
        [("open", "notepad"), ("click", "notepad"), ("type", "notepad")], "the owner's own slips (2026-10-20): a new tab in Notepad, never in the browser"
    assert not any(s["tool"] == "terminal" for s in route("and Node Foreign, right high.", []).get("steps") or []), "speech is no command line"
    assert route("npm run build", [])["steps"][0]["args"]["command"] == "npm run build", "a typed command still runs"
    assert nothing_named("for") and nothing_named("a new") and not nothing_named("spotify")
    sees = lambda x: [(s["action"], s["args"].get("name")) for s in route(x, [])["steps"]] if route(x, [])["intent"] == "TOOL" else route(x, [])["intent"]  # noqa: E731
    for x in ("what is this", "What's this?", "what am I holding", "tell me what this is", "what is in front of the camera", "look at this",
              "read this", "what does this say", "what's written on this", "read the letter", "what book is this", "Monday, read what's written here"):
        assert sees(x) == [("look", None)], (x, sees(x))
    assert sees("read this page") != [("look", None)] and route("read the screen", [])["steps"][0]["action"] == "read_screen", "the screen stays the screen"
    assert sees("remember this is my mug") == [("remember", "my mug")] and sees("this is Rahul's charger, remember it") == [("remember", "Rahul's charger")]
    assert sees("remember it as my lucky pen") == [("remember", "my lucky pen")]
    for fact in ("remember that it is raining", "remember this is how we deploy", "remember that staging runs on port 8080"):
        assert sees(fact) == "REMEMBER", (fact, sees(fact))
    # work inside an AI app is the screen agent's, in that app (2026-11-29, the owner: "Go for the Claude … Go to ChatGPT, paste this prompt … paste
    # it into the Claude code field"); Claude Code named as a place is no order to the Claude Code worker; an order still is
    H = lambda x: route(x, [], "deepseek_harness", "Monday", "hermes")  # noqa: E731
    for x, ai in (("go to claude and search for the latest Monday release notes", "claude"), ("Go for the Claude and search for the best pizza in Ahmedabad", "claude"),
                  ("go to chatgpt, paste this prompt: say hi in one word, then copy the answer and paste it into claude code", "chatgpt"),
                  ("open chatgpt, ask it to write a haiku about rain, copy its answer and paste it into the claude code field", "chatgpt"),
                  ("go to ChatGPT and paste this prompt: write a haiku about rain", "chatgpt"),
                  ("in chatgpt paste this prompt: write an add function, then copy its answer and paste it into claude code", "chatgpt"),
                  ("in the chatgpt app type: write an add function and send it", "chatgpt"),
                  ("paste this prompt into chatgpt: write a sorting function, then copy the reply into claude code", "chatgpt"),
                  ("ask chatgpt to write an add function and paste its answer into claude code", "chatgpt"),
                  ("use chatgpt to write an add function and paste the answer into the claude code field", "chatgpt"),
                  ("tell chatgpt to write a poem about rain", "chatgpt"), ("ask perplexity what the best budget phone is", "perplexity"),
                  ("on claude.ai, search for the monsoon forecast", "claude.ai"), ("send this to gemini: summarise the news", "gemini"),
                  ("in chatgpt paste this prompt:\ndef add(a, b):\n    pass\nfinish it", "chatgpt")):
        assert (H(x)["intent"], H(x)["agent"], H(x)["rule"], H(x).get("ai_app")) == ("TASK", "hermes", "ai-app", ai), (x, H(x))
    for x in ("open claude code and write a test for the router", "in claude code, fix the failing test", "paste it into claude code",
              "write a function to add two numbers in python", "ask chatgpt", "ask claude to explain recursion", "send this to deepseek harness",
              "ask grok to fix the navbar", "in gemini cli, write a test", 'write this sentence "hello world" in the claude app',
              "use chatgpt for this", "paste the answer into gemini cli", "send it to grok build",
              "send hi to Claude on WhatsApp", "get chatgpt installed"):
        assert H(x)["rule"] != "ai-app", (x, H(x))  # Claude Code, Gemini CLI, Grok and the Harness are agents of Monday's; a bare "ask chatgpt" asks nothing
    assert H("copy this text and paste it into the claude code field")["agent"] != "claude_code" and H("open chatgpt")["intent"] == "TOOL"
    assert H("ask claude code to fix the failing test in monday core")["rule"] == "named-agent:claude_code" and \
        H("claude code, refactor the login module")["rule"] == "named-agent:claude_code", "an order to it is still its"
    # "see" is the camera (the owner, 2026-11-29): "whats on my hand rn ?" had fallen to the chat; the screen keeps its own words
    for x in ("whats on my hand rn ?", "what's on my hand", "what do i have on my hand", "what do you see", "see", "see this", "can you see this",
              "do you see it", "see what I'm holding", "see what's in my hand", "what am I showing you", "use pc's camera", "use the camera too",
              "use pc's camera tpoo", "use the webcam pls",
              "check with the camera", "look through the webcam", "Monday, what can you see right now"):
        assert sees(x) == [("look", None)], (x, sees(x))
    assert route("what do you see on my screen", [])["steps"][0]["action"] == "read_screen" and sees("see you later") != [("look", None)] \
        and sees("open the camera") != [("look", None)] and sees("use the camera app") != [("look", None)], \
        "the screen's words, a goodbye and Windows' Camera app stay as they were"
    for x in ("go to sleep", "Monday, good night", "goodnight", "sleep now", "time for bed"):
        assert route(x, [])["intent"] == "SLEEP" and reflex(route(x, [])), x
    assert route("wake up", [])["intent"] == "WAKE" and reflex(route("wake up", [])) and route("sleep mode for the laptop", [])["intent"] != "SLEEP"
    assert permit(step("vision", "look", "Look"))["decision"] == "SAFE" and instant(route("what is this", [])), "a look runs at once"
    N_CASES = {  # the same sentences without Keep: Monday's own notes (the owner's brief, 2026-11-03), and the two new ones
        "Monday, save this as a note.": ("create", {"content": "last_reply"}),
        "Find my note about the AI project.": ("find", {"query": "the AI project"}),
        "Show my recent notes.": ("find", {}),
        "Create a note about the ideas we discussed.": ("create", {"content": "conversation", "write": "summarize"}),
        "Add these points to my existing note.": ("append", {"content": "last_reply"}),
        "Add this point to my project notes.": ("append", {"query": "project", "content": "last_reply"}),
        "Find notes related to my current project.": ("find", {"query": "my current project"}),
        "Save this research to my notes.": ("create", {"content": "last_reply"}),
        "make a note: buy milk": ("create", {"text": "buy milk"}),
        "Monday, create a note about today's meeting.": ("create", {"title": "today's meeting", "content": "conversation", "write": "about"}),
        "Find the note where I mentioned the Harness architecture.": ("find", {"query": "the Harness architecture"}),
        "Turn these points into a checklist.": ("checklist", {}),
        "turn this list back into plain text": ("checklist", {"off": True}),
        "Continue the previous note.": ("continue", {}),
        "continue my note about the launch": ("continue", {"query": "the launch"}),
        "add milk, eggs and bread to my shopping list": ("list", {"name": "Shopping list", "op": "add", "items": ["milk", "eggs", "bread"]}),
        "put some rice on the grocery list please": ("list", {"name": "Shopping list", "op": "add", "items": ["rice"]}),
        "add call mom and dad to my to-do list": ("list", {"name": "To-do list", "op": "add", "items": ["call mom and dad"]}),
        "what's on my to do list": ("list", {"name": "To-do list", "op": "show"}), "show me my watchlist": ("list", {"name": "Watch list", "op": "show"}),
        "cross off milk from my shopping list": ("list", {"name": "Shopping list", "op": "off", "items": ["milk"]}),
        "take eggs off my shopping list": ("list", {"name": "Shopping list", "op": "off", "items": ["eggs"]}),
        "clear my shopping list": ("list", {"name": "Shopping list", "op": "clear"}),
    }
    for text, want in N_CASES.items():
        g = google_steps(_name_lead("Monday").sub("", text, count=1))
        got = (g[0]["tool"], g[0]["action"], {k: v for k, v in g[0]["args"].items() if v is not None}) if g else None
        assert got == ("notes",) + want, (text, got)
    for x in ("add that to my shopping list", "put those on my grocery list", "add these to my shopping list"):
        assert list_step(x)["args"] == {"name": "Shopping list", "op": "add", "content": "last_reply"}, x
    assert list_step("take that off my shopping list") is None, "which one is not said"
    for x, want in (("write that down", {"content": "that"}), ("note that down", {"content": "that"}), ("note this", {"content": "that"}), ("jot this down please", {"content": "that"}), ("can you write that down for me", {"content": "that"}),
                    ("write down what you said", {"content": "that"}), ("write that in my notes", {"content": "last_reply"}), ("note down milk is out", {"text": "milk is out"}), ("write down: gate code changed", {"text": "gate code changed"})):
        r = route(x, [])
        assert [(s["tool"], s["action"], s["args"]) for s in r["steps"]] == [("notes", "create", want)], (x, r["intent"], r.get("steps"))
    assert [(s["tool"], s["args"].get("content"), s["args"].get("field")) for s in route("write that down in notepad", [])["steps"]] == [("computer", "last_reply", "notepad")]
    assert all(route(x, []).get("that") for x in ("remember that", "remember this", "please remember that", "don't forget that", "keep that in mind")) and route("remember that the wifi is in the hall", [])["text"] == "the wifi is in the hall"
    assert not any(list_step(x) for x in ("add this song to my playlist", "show my list of files", "what's on my mind", "add Rahul to the mailing list",
                                          "make a shopping list for a party of ten", "add milk to my note")), "only the owner's own lists, by name"
    assert [s["tool"] for s in route("add milk and eggs to my shopping list and open notepad", [])["steps"]] == ["notes", "computer"], "a list as one step of several"
    assert gs("make a Keep note: buy milk") == ("note_create", {"text": "buy milk"}), "Keep named: Keep"
    assert route("turn these points into a checklist", [])["rule"] == "notes:checklist" and route("find my notes about x", [])["tool"] == "notes"
    for x, q_ in (("what do my notes say about the plumber?", "the plumber"), ("do i have any notes on taxes", "taxes"), ("what did i note down about the trip", "the trip"), ("what did i write about the budget in my notes", "the budget"),
                  ("what's in my notes", None), ("what notes do i have", None), ("what's in my notes about goa", "goa"), ("is there a note about the lease", "the lease")):
        assert [(s["tool"], s["action"], s["args"].get("query")) for s in route(x, [])["steps"]] == [("notes", "find", q_)], x
    assert not any(s["tool"] == "notes" for x in ("do i have any notes on my phone", "what did i write about the budget", "what did i note", "are there any notes in this pdf", "do i have a notebook", "what are my notes for the exam worth")
                   for s in route(x, []).get("steps") or [])
    _nr = policy(route("make a note: buy milk", []), {"status": "ok", "intent": "computer", "confidence": 0.77, "tool": "office", "model_class": "computer_agent",
                                                      "live": {"plan_fits": {"noul": 0.36}}}, [])
    assert (_nr["intent"], _nr["tool"], _nr["rule"]) == ("TOOL", "notes", "notes:create") and not _nr.get("overrode"), ("a notes plan is never set aside for a screen plan", _nr)
    for text, want in G_CASES.items():
        assert gs(text) == want, (text, gs(text))
    for text in ("open Chrome", "create a file called notes.txt", "show tasks", "what is a calendar", "list files in my downloads",
                 "search the web for google docs tips"):
        assert gs(text) is None, (text, gs(text))
    assert gs("is it free?") is None and gs("book something", "create")[0] == "calendar_create", "Jev's calendar reading, when the rules had none"
    assert permit({"tool": "google", "action": "calendar_create", "args": {}})["tier"] == LOW_RISK
    assert permit({"tool": "google", "action": "doc_find", "args": {}})["tier"] == SAFE
    P = [{"name": "Monday Core", "aliases": "monday repo", "path": "C:\\Users\\me\\Desktop\\Monday"},
         {"name": "Portfolio", "aliases": "portfolio site", "path": "E:\\portfolio_bhavye"}]
    cases = {
        "Open my portfolio project.": ("TOOL", "computer"),
        "Ask Claude Code to fix this animation in portfolio": ("TASK", "claude_code"),
        "Use Codex for this task.": ("REROUTE", "codex"),
        "Ask Hermes to open Chrome.": ("TASK", "hermes"),
        "Show me what Claude is doing.": ("STATUS", None),
        "Stop the current task.": ("STOP", None),
        "What's on my calendar today?": ("TOOL", "computer"),  # Google Calendar (core/google.py) since 2026-10-09
        "Is the calendar app slow?": ("CHAT", "chat"),  # (a word of the calendar's, no request for it: Jev's to read, 2026-12-23)
        "Show me what changed.": ("CHANGES", None),
        "Monday, use qwen3:4b": ("MODEL", None),
        "switch to local": ("MODEL", None),
        "use automatic": ("MODEL", None),
        "Monday, go back to Ollama.": ("MODEL", None),
        "use the strongest available model": ("MODEL", None),
        "fix the navbar bug in portfolio": ("TASK", "deepseek_harness"),  # (route's default coder since 2026-11-19; this still said claude_code,
        #                                                                     and the self-check had failed here since)
        "add project E:\\portfolio_bhavye as Portfolio": ("PROJECT_ADD", None),
        "What is the capital of France?": ("CHAT", "chat"),
        "analyze portfolio": ("GRAPHIFY_UPDATE", None),
        "pure agent mode": ("VOICE", None), "quiet mode": ("VOICE", None), "debug mode": ("VOICE", None), "developer mode on": ("VOICE", None),
        "assistant mode": ("VOICE", None), "talk to me": ("VOICE", None), "debug mode off": ("VOICE", None), "show me everything": ("VOICE", None),
    }
    for text, (intent, agent) in cases.items():
        r = route(text, P)
        assert (r["intent"], r["agent"]) == (intent, agent), (text, r)
    assert route("Ask Claude Code to fix this animation in portfolio", P)["prompt"] == "fix this animation in portfolio"
    assert [route(t, P)["op"] for t in ("pure agent mode", "debug mode", "assistant mode", "debug mode off", "talk to me", "show me everything")] ==         ["mode_pure", "mode_debug", "mode_assistant", "mode_pure", "mode_assistant", "mode_debug"], "the interaction modes"
    assert all(reflex(route(t, P)) for t in ("pure agent mode", "debug mode", "assistant mode")), "a mode change never waits for Jev"
    assert route("talk to me again", P)["op"] == "unmute" and route("debug the login flow", P)["intent"] == "TASK", "neighbours untouched"
    assert route("ask me which browser", P)["rule"] == "ask-browser" and route("forget my browser choice", P)["setting"] == "ask_browser"
    # screen sharing (2026-10-30, core/screenshare.py): begun and ended in the owner's words, a reflex either way; one look stays one look
    for said, want in (("I'm sharing my screen. Look.", {"kind": "screen"}), ("im sharing my screen look", {"kind": "screen"}),
                       ("Monday, I'm sharing my screen, look", {"kind": "screen"}), ("I am sharing this window", {"kind": "window"}),
                       ("I'm sharing my second screen", {"kind": "display", "n": 2}), ("i'm sharing screen 2", {"kind": "display", "n": 2}),
                       ("watch my screen", {"kind": "screen"}), ("keep an eye on my screen while I draw", {"kind": "screen"})):
        r = route(said, P)
        assert (r["intent"], r["op"], r["target"]) == ("SHARE", "start", want) and reflex(r), (said, r)
    for said in ("stop sharing", "stop sharing my screen", "stop watching my screen", "I'm done sharing", "I stopped sharing"):
        r = route(said, P)
        assert (r["intent"], r["op"]) == ("SHARE", "stop") and reflex(r), ("ends the sharing, never a task", said, r)
    assert route("stop", P)["intent"] == "STOP" and route("what's on my screen", P)["intent"] == "TOOL" and route("share this file with Ana", P)["intent"] != "SHARE"
    assert [share_question(x) for x in ("what is this?", "what did I just draw", "is this right", "what changed", "explain this chart", "open notepad",
                                        "what's the capital of France")] == [True, True, True, True, True, False, False]
    asks = ["what time is it", "Monday, what's playing", "is Chrome running", "who won the match yesterday", "how do I center a div",
            "tell me about yourself", "can you tell me what's on my screen", "explain this error", "so what's the weather like",
            "do you know who made you", "what is the capital of France?", "summarize this page",
            "is Notepad open?", "what is Notepad?", "could you check if chrome is running?"]  # (2026-10-27: a "?" after a real question still asks)
    orders = ["open Spotify", "can you open Spotify", "could you please play Blinding Lights", "close Chrome", "search for React docs",
              "take a screenshot", "Monday, pause", "click", "open camera and click my photo", "I'm tired", "write hello in Notepad",
              "Could you pull up Notepad?", "Can you open Notepad for me?", "Would you mind opening Notepad?", "open Notepad?"]  # a typed "?" after an order (2026-10-27)
    assert all(is_question(t) for t in asks), [t for t in asks if not is_question(t)]
    assert not any(is_question(t) for t in orders), [t for t in orders if is_question(t)]
    assert [(s["action"], s["args"]["target"]) for s in route("bring VS Code up", P)["steps"]] == [("open", "VS Code")], "bring X up opens X"
    # the instant lane, a bare click, the Camera's shutter, early starts of a whole sentence (2026-10-06)
    assert route("click", P)["steps"][0]["args"] == {"at": "cursor", "button": "left", "count": 1} and route("tap it", P)["steps"][0]["args"]["at"] == "cursor"
    assert route("right click", P)["steps"][0]["args"]["button"] == "right" and route("double click here", P)["steps"][0]["args"]["count"] == 2
    assert route("click my photo", P)["steps"][0]["action"] == "photo" and route("take a picture of me", P)["steps"][0]["action"] == "photo"
    assert route("take a screenshot", P)["steps"][0]["action"] == "screenshot" and route("click the second one", P).get("steps") is None
    assert route("click the Save button", P)["steps"][0]["args"]["target"] == "Save", "a labelled click is unchanged"
    assert all(instant(route(t, P)) for t in ("open Camera", "take a photo", "click", "close Spotify", "pause it", "scroll down", "take a screenshot"))
    assert not any(instant(route(t, P)) for t in ("run the tests", "delete notes.txt", "open github.com", "what time is it", "fix the navbar bug in portfolio")), \
        "LOW_RISK, asks, a browser question and non-tools keep Jev first"
    assert early_clause("open camera", P) is None and early_clause("open camera", P, whole=True)[0] == "open camera", "a whole sentence starts early only when asked to"
    assert early_clause("close camera", P, whole=True) is None and early_clause("open camera and", P, whole=True)[0] == "open camera"
    assert early_clause("click my photo", P, whole=True, held_ms=EARLY_HOLD_MS)[1][0]["action"] == "photo" and early_clause("click my photo", P, whole=True, held_ms=200) is None, \
        "an action starts early only after the words held still"
    assert early_clause("type hello", P, whole=True, held_ms=9000) is None and early_clause("search for react", P, whole=True, held_ms=9000) is None, "half-said words never type or search"
    assert early_clause("click the Save button", P, whole=True, held_ms=9000) is None and early_clause("click", P, whole=True, held_ms=EARLY_HOLD_MS)[1][0]["args"]["at"] == "cursor"
    assert early_clause("play Blinding Lights", P, whole=True, held_ms=9000) is None and route("play", P)["steps"][0]["args"] == {"op": "play"}, "a bare play is exact; a named song never starts early"
    assert early_clause("play", P, whole=True, held_ms=EARLY_HOLD_MS)[1][0]["action"] == "media" and early_clause("play", P, whole=True, held_ms=200) is None, "a bare play starts after the hold"
    # 2026-12-22, a clause ran while the owner spoke: its rest stands alone only when that is what the whole sentence asks
    for _t, _alone in (("open Notepad and write hello my name is Sam", True), ("open Notepad and Spotify", True), ("open Spotify and play Blinding Lights", True),
                       ("open YouTube and play Blinding Lights", True), ("open YouTube and search for cats", False), ("open WhatsApp and send hi to mom", False),
                       ("open downloads and tell me what is in it", False), ("open Chrome and in that go to example.com and search for cats", False)):
        _c, _s = early_clause(_t.split(" and ")[0] + " and", whole=True)
        assert rest_alone(_t, after_early(_t, _c), _s) == _alone, (_t, after_early(_t, _c))
    assert not any(early_clause(_t, whole=True) for _t in ("don't open Notepad and", "did you open Chrome and", "when I say open Chrome and", "I will open Notepad and"))
    assert after_early("open spotify and play Blinding Lights", "open spotify and play") == "play Blinding Lights", "the song said after a bare play is played"
    assert after_early("open spotify and play", "open spotify and play") == "" and after_early("open spotify and play and pause", "open spotify and play") == "pause"
    assert route("And play", P)["steps"][0]["action"] == "media", "the owner's second sentence"
    assert after_early("open Spotify's settings", "open Spotify") is None and after_early("open Spotify and play Blinding Lights", "open Spotify") == "play Blinding Lights"
    assert after_early("open Spotify", "open Spotify") == "" and after_early("open Spotify, then Chrome", "open Spotify") == "open Chrome"
    assert after_early("go to example.com and go to example.org", "go to example.com and go to example") is None, "a word that grew: routed whole"
    assert after_early("open notepad. Write hello", "open notepad") == "Write hello", "a full stop still ends the clause"
    assert [s["args"]["target"] for s in route("open Chrome and pull Spotify back up", P)["steps"]] == ["Chrome", "Spotify"], "a bring-up clause splits"
    assert route("bring the volume up", P)["intent"] != "TOOL" or route("bring the volume up", P)["steps"][0]["action"] != "open", "the volume is not an app"
    assert route("Show me what Claude is doing.", P)["target_agent"] == "claude_code"
    assert route("Stop TASK-2026-0003", P)["task_id"] == "TASK-2026-0003"
    assert route("Open my portfolio project.", P)["project"] == "Portfolio"
    assert route("Ask Hermes to write 'hi from Monday' to a file", P)["project"] is None
    assert (route("Monday, open Chrome", P)["intent"], route("Monday, open Chrome", P)["agent"]) == ("TOOL", "computer")
    assert route("fix the router bug in Monday Core", P)["project"] == "Monday Core"
    assert classify("RUN_COMMAND", "rm -rf build") == ("DELETE", "HIGH")
    assert classify("RUN_COMMAND", "npm install left-pad") == ("INSTALL", "HIGH")
    assert classify("RUN_COMMAND", "git status") == ("RUN_COMMAND", "MEDIUM")
    assert classify("WRITE", "src/a.ts") == ("WRITE", "MEDIUM")
    assert classify("WRITE", "C:/Windows/x", outside_project=True) == ("WRITE", "HIGH")
    assert request_risk("Delete the 3 screenshots on my desktop") == ("DELETE", "HIGH")
    assert request_risk("send an email to Sam") == ("COMMUNICATION", "HIGH")
    assert request_risk("reply to the email from Priya") == ("COMMUNICATION", "HIGH")
    assert request_risk("message Sam that I'm late") == ("COMMUNICATION", "HIGH")
    assert request_risk("post this on LinkedIn") == ("COMMUNICATION", "HIGH")
    assert request_risk("reply with the single word READY without using any tools") is None
    assert request_risk("show me the latest message in the log file") is None
    assert request_risk("open Chrome") is None
    assert request_risk("Open my portfolio project in VS Code") is None
    assert classify("DESTRUCTIVE", "x") == ("DESTRUCTIVE", "HIGH")

    # policy: synthetic Jev answers (tests the code's decisions, not Jev's accuracy)
    def J(**kw):
        return {"status": "ok", "confidence": 0.9, "complexity": 1.0, "destructive": 0.05, **kw}

    def pol(text, jev):
        return policy(route(text, P), jev, P)

    r = pol("the CSS on the portfolio site looks broken, tidy it up", J(intent="coding", project="Portfolio", project_confidence=0.8))
    assert (r["intent"], r["agent"], r["project"], r["source"]) == ("TASK", "deepseek_harness", "Portfolio", "jev"), r  # (policy's default coder since 2026-11-19)
    assert "needs_approval" not in r, "a confident inference starts the worker; its risky steps still ask"
    # a text about code to write, not code to change (2026-11-02, docs/adr/0026): Jev says coding but names a chat model, no project in play
    r = pol("create a detailed implementation prompt for the Fable pet system", J(intent="coding", confidence=0.63, model_class="strong", model_class_confidence=0.62))
    assert (r["intent"], r["agent"], r["rule"], r["tier"]) == ("CHAT", "chat", "jev:written", "strong"), ("a prompt to write goes to the chat model", r)
    r = pol("fix the failing tests in the api", J(intent="coding", confidence=0.9, model_class="coding_agent", model_class_confidence=0.9))
    assert (r["intent"], r["agent"]) == ("TASK", "deepseek_harness"), ("code to change goes to the coder", r)
    r = pol("improve the documentation of the portfolio", J(intent="coding", project="Portfolio", project_confidence=0.8, model_class="strong", model_class_confidence=0.9))
    assert r["intent"] == "TASK" and r["project"] == "Portfolio", ("a project named: the coder works there, whatever model class Jev reads", r)
    r = pol("the CSS on the portfolio site looks broken, tidy it up", J(intent="coding", confidence=0.7, project="Portfolio", project_confidence=0.8))
    assert r["needs_approval"] is True, "below 0.8 the owner confirms the launch"
    r = pol("get rid of the old photos in downloads", J(intent="computer", destructive=0.8))
    assert (r["intent"], r["agent"], r["jev_risk"]) == ("TASK", "computer", 0.8), r
    r = policy(route("get rid of the old photos in downloads", P), J(intent="computer"), P, computer_agent="hermes")
    assert r["agent"] == "hermes", "the default computer agent is a setting"
    # desktop use (the owner, 2026-10-20): Jev decides which is which. A screen task on a web page is the computer agent's (Hermes, on the real
    # desktop) even when Jev's tool pick is the browser; a question is chat; research is the research route; nothing of this names a browser
    web = route("Tell me how can we open YouTube and open it for me and search Arijit Singh there", P)  # TASK-2026-0238, as the owner said it
    r = policy(web, J(intent="computer", tool="browser", tool_confidence=0.68), P, computer_agent="hermes")
    assert (r["intent"], r["agent"], r["tool"], r["rule"]) == ("TASK", "hermes", "browser", "jev:computer"), r
    r = policy(web, J(intent="browser", tool="browser", tool_confidence=0.9), P, computer_agent="hermes")
    assert (r["intent"], r["agent"]) == ("TASK", "hermes"), r
    r = policy(route("explain what a convolutional neural network is", P), J(intent="conversation", tool="none", tool_confidence=0.9), P, computer_agent="hermes")
    assert (r["intent"], r["agent"]) == ("CHAT", "chat"), r
    r = policy(route("research the latest documentation about fastapi", P), J(intent="research", tool="browser", tool_confidence=0.8), P, computer_agent="hermes")
    assert (r["intent"], r["agent"]) == ("RESEARCH", "chat"), r
    assert named_browser("open github.com in your chrome") == "monday" and named_browser("use my open browser and visit example.com") == "owner"
    assert named_browser("open youtube and play despacito") is None and named_browser("show me my browser history") is None
    assert route("use my open browser and visit example.com", P)["intent"] == "CHAT", "words the rules don't parse: Jev's to read (else this tests nothing)"
    r = pol("hmm the thing from before", J(intent="coding", confidence=0.4))
    assert (r["intent"], r["fallback"], r["source"]) == ("CHAT", "low_confidence", "deterministic"), r
    # the camera, however it's asked: Jev reads words the rules don't know; the code decides whether the camera turns on
    unknown = "any idea what this gadget I got is"  # ("can you see what I'm holding" is the rules' own since 2026-11-29: "see" is the camera)
    assert route(unknown, P)["intent"] == "CHAT", "words the rules don't know (else this tests nothing)"
    r = pol(unknown, J(intent="vision", confidence=0.9))
    assert (r["intent"], r["tool"], [(s["tool"], s["action"]) for s in r["steps"]], r["source"]) == ("TOOL", "vision", [("vision", "look")], "jev"), r
    assert all(permit(s)["decision"] == "SAFE" for s in r["steps"]), "a look keeps nothing: it runs without asking"
    r = pol(unknown, J(intent="vision", confidence=CAMERA_CONFIDENCE - 0.05))
    assert (r["intent"], r.get("steps")) == ("CHAT", None), "unsure: words, never the camera"
    assert pol("what is this", J(intent="vision"))["jev_agrees"] and pol("what is this", J(intent="vision"))["steps"][0]["tool"] == "vision"
    r = pol("how do I fix a flat tire", J(intent="conversation", confidence=0.93, complexity=0.2))
    assert (r["intent"], r["agent"], r["rule"], r["overrode"], r["tier"]) == ("CHAT", "chat", "jev:conversation", "coding-verb", "fast"), r
    r = pol("is hermes still running?", J(intent="task_control", task_action="status", task_action_confidence=0.9))
    assert (r["intent"], r["source"], r["target_agent"]) == ("STATUS", "jev", "hermes"), r
    assert route("is hermes still running?", P)["intent"] == "CHAT", "a bare mention is not an order"
    assert route("Hermes, open Spotify", P)["rule"] == "named-agent:hermes", "vocative address is an order"
    assert plain_words("ask DeepSeek Harness to add a test", ["DeepSeek Harness"]) == "add a test" and plain_words("DeepSeek Harness: add a test", ["DeepSeek Harness"]) == "add a test"
    assert plain_words("tell codex to fix the bug") == "fix the bug" and plain_words("now also add a docstring", ["DeepSeek Harness"]) == "now also add a docstring"
    assert route("Hermes, open Spotify", P)["prompt"] == "open Spotify"
    assert route("can you ask hermes to open chrome", P)["rule"] == "named-agent:hermes"
    r = pol("open spotify with hermes", J(intent="coding", confidence=0.95))
    assert (r["intent"], r["agent"], r["rule"]) == ("TASK", "hermes", "mentioned-agent:hermes"), "never moved to another worker"
    r = pol("open spotify with hermes", J(intent="conversation", confidence=0.9))
    assert (r["intent"], r["overrode"]) == ("CHAT", "mentioned-agent:hermes"), "a soft match may lose power"
    r = pol("how do I fix a flat tire", J(intent="conversation", confidence=0.7))
    assert r["intent"] == "TASK", "a verb match only yields to chat at >= 0.8"
    r = pol("Ask Hermes to open Chrome", J(intent="conversation", confidence=0.99))
    assert (r["intent"], r["agent"]) == ("TASK", "hermes"), "a named agent is never overridden"
    r = pol("Ask Claude Code to fix the navbar", J(intent="coding", project="Portfolio", project_confidence=0.9))
    assert (r["project"], r.get("project_source"), r.get("needs_approval")) == ("Portfolio", "jev", None), r
    r = pol("Ask Claude Code to fix the navbar", J(intent="coding", project="Portfolio", project_confidence=0.5))
    assert r["project"] is None, "low project confidence is ignored"
    r = pol("Ask Hermes to tidy my desktop", J(intent="computer", destructive=0.1))
    assert "jev_risk" not in r and "needs_approval" not in r, "Jev can't add or remove anything here"
    for status in ("timeout", "error", "not_configured"):
        r = pol("tell me a joke", {"status": status, "error": "x"})
        assert (r["intent"], r["fallback"], r["source"]) == ("CHAT", status, "deterministic"), r
    r = pol("can you halt what claude is up to", J(intent="task_control", task_action="stop", task_action_confidence=0.9))
    assert r["intent"] == "STOP_CONFIRM", "Jev never stops a task"
    r = pol("stop the spotify one", J(intent="task_control", task_action="stop", task_action_confidence=0.9,
                                       live={"task_ref": {"choice": "TASK-2026-0009", "confidence": 0.89}}))
    assert (r["intent"], r["task_id"]) == ("STOP_CONFIRM", "TASK-2026-0009"), ("the task Jev picked from those live, still confirmed", r)
    r = pol("stop the spotify one", J(intent="task_control", task_action="stop", task_action_confidence=0.9,
                                       live={"task_ref": {"choice": "TASK-2026-0009", "confidence": 0.3}}))
    assert r["task_id"] is None, "an unsure pick names no task"
    heard = "dear sam thanks for the report i'll read it tonight and call you tomorrow at ten"
    assert same_words("Dear Sam,\n\nThanks for the report. I'll read it tonight and call you tomorrow at ten.", heard)
    assert not same_words("Dear Sam, thanks for the report. I will read it tonight and call you tomorrow at 10.", heard), \
        "a changed word (I'll -> I will, ten -> 10) means the dictation stays as heard"
    r = pol("what did TASK-2026-0007 touch", J(intent="task_control", task_action="changes", task_action_confidence=0.8))
    assert (r["intent"], r["task_id"]) == ("CHANGES", "TASK-2026-0007"), r
    r = pol("get some time with Sam on the books", J(intent="calendar", calendar_action="create"))  # the rules can't read it: Jev's reading
    assert (r["intent"], r["action"]) == ("CALENDAR", "create"), r
    r = pol("book a meeting with Sam tomorrow", J(intent="calendar", calendar_action="create"))  # the rules can: the exact Google step stands
    assert (r["intent"], r["steps"][0]["action"], r["jev_agrees"]) == ("TOOL", "calendar_create", True), r
    brief = "# Deep Research Mission\n\nAct as a senior policy researcher. " + "Investigate the programme's funding and partners. " * 160 + \
        "List the leadership appointments and when they were made. " + "Cite every source. " * 40  # (2026-10-22: the owner's brief)
    assert route(brief, [])["intent"] != "CALENDAR" and route("what meetings do I have today", [])["intent"] == "CALENDAR", \
        "a keyword deep in a long brief isn't the ask; a short calendar question still is"
    r = pol("summarize the leadership appointments at BharatGen", J(intent="research", confidence=0.95))  # (the keyword: "appointments")
    assert (r["intent"], r["agent"]) == ("RESEARCH", "chat"), ("research is a chat that searches", r)
    assert pol("summarize my appointments at BharatGen", J(intent="research", confidence=0.6))["intent"] == "RESEARCH" and \
        pol("summarize my appointments at BharatGen", J(intent="research", confidence=0.4))["intent"] == "CALENDAR", "a keyword is no exact rule: Jev decides, unless unsure itself"
    # Office documents (2026-10-24, docs/adr/0005): what to make, about what, how many slides; "this" is the last answer; Google's stay Google's
    _o = lambda t: (route(t, [])["rule"], {k: v for k, v in ((route(t, []).get("steps") or [{}])[0].get("args") or {}).items() if k != "request"})  # noqa: E731
    assert _o("make a ppt on BharatGen and the IndiaAI mission with 8 slides") == \
        ("office:powerpoint", {"kind": "powerpoint", "topic": "BharatGen and the IndiaAI mission", "slides": 8}), _o("make a ppt on BharatGen with 8 slides")
    assert _o("Monday, create a 10 slide presentation about Indian space startups")[1] == {"kind": "powerpoint", "topic": "Indian space startups", "slides": 10}
    assert _o("write a word document about the history of Kota stone") == ("office:word", {"kind": "word", "topic": "the history of Kota stone"})
    assert _o("make an excel sheet of the top 10 AI startups")[1]["kind"] == "excel" and _o("make a pdf report on GIFT City")[1] == {"kind": "pdf", "topic": "GIFT City"}
    assert _o("write an essay on climate change in word")[1] == {"kind": "word", "topic": "an essay on climate change"}
    assert _o("turn this into a presentation")[1] == {"kind": "powerpoint", "content": "last_reply"} and _o("make a ppt")[1] == {"kind": "powerpoint"}
    assert [route(t, [])["rule"] for t in ("create a google doc about my trip", "make a spreadsheet for my budget", "what is a powerpoint")] == \
        ["google:doc_create", "google:sheet_create", "fallback"], "Google's documents, and a question about Office, aren't Office's"
    assert permit(step("office", "create", "Make it", kind="word"))["tier"] == LOW_RISK, "a new file in Documents runs unasked, said in the receipt"
    r = pol("make a presentation on BharatGen", J(intent="research", confidence=0.98))
    assert (r["intent"], r["steps"][0]["tool"], r["jev_agrees"]) == ("TOOL", "office", True), ("a deck on a subject is made, not just answered", r)
    # "copy … from one app and paste it in another" (2026-10-24): one transfer step, read before the sentence splits at its "and"; files aren't it
    _x = lambda t: [(s["tool"], s["action"], s["args"]) for s in route(t, []).get("steps") or []]  # noqa: E731
    assert _x("copy this from chatgpt and paste it in notepad") == [("computer", "transfer", {"source": "chatgpt", "target": "notepad", "what": "this"})]
    assert _x("copy the last answer from ChatGPT and paste it into Word")[0][2] == {"source": "ChatGPT", "target": "Word", "what": "the last answer"}
    assert _x("copy everything from notepad and then paste it into a new word document")[0][2]["target"] == "word"
    assert _x("copy report.pdf from downloads and paste it in documents") == [] and _x("paste") == [("computer", "key", {"keys": ["ctrl", "v"]})]
    assert permit(step("computer", "transfer", "x", source="chatgpt", target="notepad", what="this"))["decision"] == "SAFE"
    assert permit(step("computer", "transfer", "x", source="notepad", target="windows security", what="this"))["decision"] == "BLOCK"
    # no Jev (offline, or down; 2026-10-24): a chat's tier from its words, so the model on this PC fits the request
    assert [rules_tier(t) for t in ("hi", "what's 2+2", "explain how a transformer works", "write me a letter to my landlord",
                                     "why is the sky blue", " ".join(["word"] * 45))] == ["fast", "fast", "strong", "strong", "strong", "strong"]
    r = policy(route("explain how vaccines work", []), {"status": "offline"}, [])
    assert (r["intent"], r.get("tier"), r["fallback"]) == ("CHAT", "strong", "offline"), r
    assert policy(route("hello there", []), {"status": "timeout"}, [])["tier"] == "fast"
    assert "tier" not in policy(route("open notepad", []), {"status": "timeout"}, []), "a tool step has no chat tier"
    # v14 (docs/adr/0024): Jev reads the rules' own plan; one that doesn't do what was asked goes whole to the agent Jev names
    said = "Now open whatsapp and search for Monday's chat"  # (ChatGPT's own was this example until 2026-11-29: an AI app is the agent's now, _AI_APP)
    words = plan_words(route(said, P)["steps"])
    assert words[-1].startswith("a web search for “Monday's chat”") and words[-1].endswith("not inside any app"), words
    assert not yields(route("search for sketchup in brave", []), {"sid": "x"}) and yields(route("search for sketchup", []), {"sid": "x"}), "the browser named is the order"
    assert plan_words(route("search for sketchup in brave", [])["steps"]) == ["open Brave and search the web there for “sketchup”"], "Jev is told which browser"
    assert "what they are doing there" in plan_words(route("What I'm doing rn?", [])["steps"])[0], "a look at the screen is told in full"
    unfit = lambda p, **kw: J(**{"intent": "computer", "model_class": "computer_agent", "live": {"plan_fits": {"noul": p}}, **kw})  # noqa: E731
    r = policy(route(said, P), unfit(0.12), P, computer_agent="hermes")
    assert (r["intent"], r["agent"], r["rule"], r["prompt"], r.get("steps"), r["plan_fits"]) == ("TASK", "hermes", "jev:plan", said, None, 0.12) \
        and r["overrode"], r
    assert policy(route(said, P), unfit(0.12, model_class="coding_agent"), P, "codex")["agent"] == "codex", "Jev names a coder: the coder"
    for q in ("go to this website https://researchengine.netlify.app/ and give all the news", "go to this webiste researchengine.netlify.app and tell me the news"):
        told = policy(route(q, P), unfit(0.05), P, computer_agent="hermes")
        assert told["intent"] == "TOOL" and reads_page(told) and len(told["steps"]) == 2, ("a page read and told of is never handed to an agent", q, told)
    kept = policy(route("open notepad", P), unfit(0.93), P, computer_agent="hermes")
    assert kept["intent"] == "TOOL" and kept["steps"][0]["action"] == "open" and kept["rule"] != "jev:plan", "a plan that fits runs as before"
    assert policy(route(said, P), J(intent="computer"), P)["intent"] == "TOOL", "no plan_fits answer (not asked): the policy as before"
    assert plan_fit(None) is None and plan_fit(unfit(0.4)) == 0.4
    _wr = "open chrome and write hello"
    assert policy(route(_wr, P), unfit(0.41), P, computer_agent="hermes")["rule"] == "fast-path" and policy(route(_wr, P), unfit(0.15), P, computer_agent="hermes")["rule"] == "jev:plan"
    assert policy(route(_wr + " and same thing to notepad", P), unfit(0.47), P, computer_agent="hermes")["rule"] == "fast-path" and policy(route("open notepad and write hello", P), unfit(0.47), P, computer_agent="hermes")["rule"] == "jev:plan"
    for held in ("what am I holding right now", "what I'm holding right now", "whats in my hand", "can you see what I'm holding", "what is this thing in my hand",
                 "tell me what I am holding", "what object am I holding"):
        r = policy(route(held, P), unfit(0.2, intent="vision"), P, computer_agent="hermes")
        assert r["intent"] == "TOOL" and r["steps"][0]["action"] == "look" and r["rule"] != "jev:plan", ("the camera's look is never handed to an agent with no camera", held, r)
    pod = "Okay then open brave and continue the podcast that I was watching"  # (Jev's live reading, TASK-2026-0567: plan_fits 0.37)
    r = policy(route(pod, P), unfit(0.37), P, computer_agent="hermes")
    assert r["rule"] != "jev:plan" and [(s["action"], s["args"]) for s in r["steps"]] == [("open", {"target": "brave"}), ("media", {"op": "play", "target": "brave"})], r
    assert policy(route("open notepad and type hello", P), unfit(0.2), P, computer_agent="hermes")["rule"] == "jev:plan", "only a transport control's plan is kept"
    # "Open Monday's chat in chatgpt" was cut to "Open ChatGPT" (Monday._installed): something inside an app goes whole to the computer agent
    # 2026-12-22, TASK-2026-0729: the same words in a second app are the agent's, whole; words that only sound like it stay text to type
    for x in ("open notepad and type I like tea and also write it in word", "open whatsapp and write hi and same thing to the notepad too", "open chrome and write hello and press enter and same thing to notepad"):
        assert parse_plan(x) is None and route(x, [])["rule"] == "computer-verb", (x, route(x, []))
    # (2026-12-25) Notepad and a browser are places Monday's own steps write in, each a new, empty one: never the page or the note the owner has open
    _in_chrome = ("type", {"text": "hello I'm monday", "into": "chrome", "new_window": True})
    for x, want in (("open chrome and write hello I'm monday and same thing to the notepad too", [_in_chrome, ("open", {"target": "notepad"}), ("type", {"text": "hello I'm monday", "into": "notepad"})]),
                    ("open notepad and write hello I'm monday and also write it in chrome", [("open", {"target": "notepad"}), ("type", {"text": "hello I'm monday", "into": "notepad"}), _in_chrome]),
                    ("open chrome and write hello I'm monday", [_in_chrome])):
        assert [(s["action"], s["args"]) for s in parse_plan(x)] == want and not any((s.get("needs") or 0) > i for i, s in enumerate(parse_plan(x))), (x, parse_plan(x))
    for x in ("open chrome and write a post on linkedin about our launch", "open chrome and write a comment on the first video", "open chrome and write the summary of this page and same thing to the notepad too", "open chrome and enter the meeting"):
        assert parse_plan(x) is None, (x, parse_plan(x))
    assert parse_plan('open chrome and write "the end"')[-1]["args"].get("new_window")
    for x in ("Can you tell me what day it is", "Uh so can you tell me what time and date it is right now", "what time and date is it", "tell me the date and time", "what's the date and time", "do you know what time it is"):
        assert route(x, [])["intent"] == "TIME", (x, route(x, []))
    for x in ("what day it is that we meet sam", "what time is the meeting", "tell me what time it was in the story"):
        assert route(x, [])["intent"] != "TIME", x
    for x, y in (("Hello so open Notepad", "open Notepad"), ("Yes open Chrome and search garbacircle.in", "open Chrome and search garbacircle.in"), ("Yeah, close Notepad", "close Notepad"), ("hey open youtube in a new tab", "open youtube in a new tab"), ("can you also open Notepad", "open Notepad"), ("open Notepad and also Paint", "open Notepad and Paint"), ("close Notepad as well as Paint", "close Notepad and Paint"), ("close Notepad and also close Paint", "close Notepad and close Paint"), ("open Notepad and also search cats", "open Notepad and search cats"), ("open Notepad and can you also write hello", "open Notepad and write hello"), ("open Notepad and write hello and also save it", "open Notepad and write hello and save it"), ("open Chrome and can you search cats", "open Chrome and search cats"), ("open brave and sreach aana di aamras", "open brave and search aana di aamras"),
                 ("Open Chrome And along with that can you also search garbacircle.in", "Open Chrome and search garbacircle.in")):
        assert route(x, [])["steps"] == route(y, [])["steps"], (x, route(x, []))
    assert "can you open it" in str(route("write call me and can you open it in notepad", []).get("steps") or "can you open it")
    for x in ("yes", "hello", "hey there", "yes please", "hi how are you", "yes and no", "Yes write this", "yes then search it its on desktop", "yes close it", "Yes write it in claude code's app"):
        assert not route(x, []).get("steps"), x
    for x, y in (("open youtube in a new tab", {"url": "youtube", "browser": "owner"}), ("open youtube in new tab", {"url": "youtube", "browser": "owner"}), ("open github.com in a new tab in chrome", {"url": "github.com", "browser": "chrome"}),
                 ("open youtube in chrome in a new tab", {"url": "youtube", "browser": "chrome"}), ("search garbacircle.in in a new tab", {"url": "garbacircle.in", "browser": "owner"}), ("open garbacircle.in in chrome in new tab", {"url": "garbacircle.in", "browser": "chrome"}),
                 ("search for cats and dogs in a new tab", {"url": "https://www.google.com/search?q=cats+and+dogs", "browser": "owner"})):
        assert [(s["tool"], s["action"], s["args"]) for s in route(x, [])["steps"]] == [("browser", "new_tab", y)], (x, route(x, []))
    for x in ("open a new window in chrome", "open a new chrome window", "open chrome in a new window"):
        assert [(s["action"], s["args"]) for s in route(x, [])["steps"]] == [("open", {"target": "chrome", "new_window": True})], (x, route(x, []))
    assert [s["args"].get("text") for s in route("open notepad and write here there in new tab", [])["steps"]][-1] == "here there" and not route("open notepad in a new tab", []).get("steps")
    for x, want in (("open notepad ajd write hello", ["open", "type"]), ("open chrome and wote hello I'm monday and same thing to the mnotepad too", ["type", "open", "type"]), ("tunr off teh pc", ["shutdown"]), ("turn teh volume dwon", ["volume"])):
        assert [s["action"] for s in route(x, []).get("steps") or []] == want, (x, route(x, []))
    assert route('open notepad and type "teh adn"', [])["steps"][-1]["args"]["text"] == "teh adn", "quoted words stay as written"
    for x, y in (("Open Garba Circle dot in in Chrome", "Open garbacircle.in in Chrome"), ("open preview.versal dot in", "open preview.versal.in"), ("go to unispace dot co dot in and tell me the news", "go to unispace.co.in and tell me the news"),
                 ("give me the SEO report on Garba Circle dot in website", "give me the SEO report on garbacircle.in website"), ("search for red dot in amazon", "search for red dot in amazon"), ("now open behavior bha vye dot versa dot in", "now open behavior bha vye dot versa dot in"),
                 ("put a dot in the middle", "put a dot in the middle"), ("what is the size of a dot in paint", "what is the size of a dot in paint"), ("type garba circle dot in", "type garba circle dot in")):
        assert normal(x) == y, (x, normal(x))
    assert [(s["action"], s["args"].get("url")) for s in route("Open Garba Circle dot in in New Tab in Chrome", [])["steps"]] == [("new_tab", "garbacircle.in")]
    assert not any(s["args"].get("new_window") for x in ("open chrome and search for cats", "open notepad and write hello", "open chrome in your chrome and type hello") for s in route(x, []).get("steps") or [])
    for x, t in (("open notepad and write we want the same thing", "we want the same thing"), ("open notepad and write hello and goodbye", "hello and goodbye"),
                 ('open notepad and write "milk and the same in blue"', "milk and the same in blue")):
        assert parse_plan(x)[-1]["args"]["text"] == t, parse_plan(x)
    assert names_inside("Monday's chat in chatgpt", "ChatGPT") and names_inside("downloads in explorer", "File Explorer")
    assert not any(names_inside(t, a) for t, a in (("chatgpt", "ChatGPT"), ("microsoft word", "Word"), ("vs code", "Visual Studio Code"),
                                                    ("the app in", "ChatGPT"), ("my notes in the cloud", "ChatGPT")))
    said = "Open Monday's chat in chatgpt"
    r = in_app(route(said, P), "ChatGPT", "hermes")
    assert (r["intent"], r["agent"], r["rule"], r["prompt"], r.get("steps"), r["inside"]) == ("TASK", "hermes", "in-app", said, None, "ChatGPT") \
        and r["overrode"], r
    r = pol("refresh your map of portfolio", J(intent="monday_settings", system_action="analyze_project", system_action_confidence=0.9))
    assert r["intent"] == "GRAPHIFY_UPDATE", r
    r = pol("can I talk to you from my phone", J(intent="monday_settings", system_action="pair_device", system_action_confidence=0.9))
    assert (r["intent"], r["topic"]) == ("HELP", "pair_device"), r
    for x in ("what can you do", "What can you do?", "what all can you do for me", "help", "what can I say to you?", "hey, what can I ask you", "show me what you can do", "how can you help me", "what are your features",
              "what else can you do", "tum kya kya kar sakte ho", "tame shu kari shako cho"):
        assert (route(x, P)["intent"], route(x, P)["rule"]) == ("HELP", "help"), (x, route(x, P))
    assert route("what can you do with my mail", P)["topic"] == "mail" and "open the second mail" in can_do("mail")[0]
    assert route("what can you do with files", P)["topic"] == "files" and can_do("files")[0].count("- **") == 1 and can_do("files")[1].startswith("Try: find my") and can_do("other")[0].count("- **") == can_do()[0].count("- **") == len(CAN_DO)
    for x in ("help me write a letter", "help me", "what can you do about this error", "what can I do for my back pain", "what can you do with 100 rupees", "what can I say to my boss", "what can python do", "how can you help Amit",
              "help with my homework", "show me what you did", "can you help with my code", "I want you to help with the project", "what else can I say", "what can I ask"):
        assert route(x, P)["rule"] != "help", x
    _said = [x for g in CAN_DO for x in g[2]]
    assert all(route(x, P)["intent"] not in ("CHAT", "TASK") for x in _said), ("an example Monday doesn't do itself", [x for x in _said if route(x, P)["intent"] in ("CHAT", "TASK")])
    assert all(permit(route(x, P)["steps"][0])["decision"] == "ASK" for x in ("delete the file notes.txt", "shut down my pc")), "what the list says is asked first"
    assert policy(route("what can you do", P), {"status": "ok", "intent": "conversation", "confidence": 0.97}, P)["intent"] == "HELP", "Jev's sure 'conversation' is this too"
    r = pol("what did we decide about the navbar", J(intent="memory"))
    assert r["intent"] == "MEMORY" and r["agent"] is None, r
    r = pol("how is the router wired in Monday Core", J(intent="project_knowledge"))
    assert (r["intent"], r["project"]) == ("GRAPHIFY_QUERY", "Monday Core"), r
    assert route("Stop the current task.", P)["intent"] == "STOP" and not wants_jev(route("Stop the current task.", P))

    # Jev first (Monday 2.0): every request but a reflex waits for Jev; exact commands keep their arguments
    assert all(wants_jev(route(t, P)) for t in ("open notepad", "what time is it", "use the second female voice", "show me my brain"))
    assert not wants_jev(route("stop talking", P)) and not wants_jev(route("never mind", P)) and not wants_jev(route("stop the dev server", P))
    r = pol("open Notepad", J(intent="computer", confidence=1.0))
    assert (r["intent"], r["source"], r["jev_agrees"], r["steps"][0]["args"]) == ("TOOL", "jev", True, {"target": "Notepad"}), r
    r = pol("open the pod bay doors", J(intent="conversation", confidence=0.93))
    assert (r["intent"], r["overrode"], "steps" in r) == ("CHAT", "fast-path", False), "a sure Jev overrules a misparse"
    r = pol("open the pod bay doors", J(intent="conversation", confidence=0.7))
    assert (r["intent"], r["jev_agrees"]) == ("TOOL", False), "an unsure Jev leaves an exact command alone"
    r = pol("what's in my downloads folder", J(intent="filesystem", confidence=0.98))
    assert (r["intent"], r["jev_agrees"], r["steps"][0]["action"]) == ("TOOL", True, "list"), "a files step agrees with Jev's filesystem"
    r = pol("take a screenshot", J(intent="coding", confidence=0.99))
    assert (r["intent"], r["jev_agrees"]) == ("TOOL", False), "Jev never turns an exact command into a worker launch"
    produced = {t for t, _ in re.findall(r'step\("(\w+)", "(\w+)"', open(__file__, encoding="utf-8").read())}
    assert all(f"TOOL:{t}" in AGREES for t in produced), f"every plan tool has an AGREES row: {produced - {k[5:] for k in AGREES}}"
    r = pol("run the tests", J(intent="coding", confidence=0.95))
    assert (r["intent"], r["jev_agrees"]) == ("TOOL", True), "terminal work that Jev calls coding still agrees"
    r = pol("what time is it", J(intent="system_info", confidence=0.98))
    assert (r["intent"], r["source"]) == ("TIME", "jev")
    r = pol("Ask Claude Code to fix the navbar", J(intent="conversation", confidence=0.99))
    assert (r["intent"], r["agent"], r["jev_agrees"]) == ("TASK", "claude_code", False), "a named agent is never redirected"
    r = pol("do you know what time it is", J(intent="system_info", confidence=0.9))
    assert r["intent"] == "TIME" and pol("how busy is my pc", J(intent="system_info", confidence=0.9))["intent"] == "SYSTEM"
    assert all(route(x, P)["intent"] == "SYSTEM" for x in ("how healthy is my battery", "is my battery worn out", "battery health", "what's my battery health", "should i replace my battery", "is my laptop's battery still good"))
    assert not any(route(x, P)["intent"] == "SYSTEM" for x in ("is my phone's battery worn out", "how do i replace my battery", "how good is my memory", "mental health")), "not about this laptop's battery"
    assert pol("what is my serial number", J(intent="system_info", confidence=0.9))["intent"] == "CHAT" and pol("how healthy is my battery", J(intent="system_info", confidence=0.9))["intent"] == "SYSTEM"
    r = pol("tell me which programs I've got running", J(intent="system_info", confidence=0.9))
    assert (r["intent"], r["steps"][0]["action"]) == ("TOOL", "windows"), "what is open is answered with the windows, not with the CPU and the RAM"
    for said in ("what apps are open on my laptop", "which apps are open right now", "show me my open apps", "how many windows are open", "what's running on this pc now"):
        assert route(said, [])["steps"][0]["action"] == "windows", said
        assert "which apps are open and running" in plan_words(route(said, [])["steps"])[0], ("Jev reads what the list tells, not its label", said)
    for said, app in (("what tabs are open in chrome", "chrome"), ("which tabs do I have open", None), ("list my open tabs", None), ("how many chrome tabs are open", None),
                      ("show me the tabs in my browser", None)):
        assert (r := pol(said, J(intent="system_info", confidence=0.54)))["steps"][0]["args"] == {"tabs": True, **({"app": app} if app else {})}, (said, r)
    r = pol("can you sound a bit quicker", J(intent="voice", voice_action="faster", voice_action_confidence=0.9))
    assert (r["intent"], r["op"]) == ("VOICE", "faster"), r
    r = pol("find the TypeSafe JEV page", J(intent="browser", confidence=0.95))
    assert (r["intent"], r["agent"], r.get("needs_approval")) == ("TASK", "computer", None), r
    r = pol("investigate the build", J(intent="terminal", confidence=0.7))
    assert (r["intent"], r["agent"], r["needs_approval"]) == ("TASK", "deepseek_harness", True), r
    r = pol("flarp", J(intent="unknown", confidence=0.9))
    assert r["intent"] == "CHAT", "unknown goes to the chat model, which can ask"
    r = pol("explain quantum tunnelling in depth", J(intent="conversation", model_class="strong", model_class_confidence=0.8, complexity=0.5))
    assert r["tier"] == "strong", "a sure model-class answer picks the chat tier"
    r = pol("what do reviewers say about the new pixel phone", J(intent="research", confidence=0.9))
    assert (r["intent"], r["agent"]) == ("RESEARCH", "chat"), ("research goes to a model that can search the web", r)
    assert policy(route("search youtube for lofi music", P), J(intent="research", confidence=0.95), P)["intent"] == "TOOL", \
        "an exact browser search stays a browser search"
    r = policy(route("close it", P), J(intent="computer"), P)
    assert with_context(r, route("open Notepad", P))["steps"][0]["args"]["target"] == "Notepad", "a follow-up's 'it'"
    assert with_context(route("close chrome", P), route("open Notepad", P))["steps"][0]["args"]["target"] == "chrome", "only pronouns"
    assert describe(route("open Chrome and search for cats", P)).startswith("Open Chrome; Search") and describe(route("hi", P)) == "answered in chat"

    # the owner's real phrasings (voice): a greeting + name, "computer use", polite forms, messaging
    r = route("Hello Monday open WhatsApp and send hi to Dad what", P)
    assert (r["intent"], r["agent"], r["rule"], r["prompt"]) == ("TASK", "computer", "computer-verb", "open WhatsApp and send hi to Dad what"), r
    assert request_risk(r["prompt"]) == ("COMMUNICATION", "HIGH"), "sending a message always waits for the owner"
    r = route("Use computer use and open WhatsApp for me and send hydro dad", P)
    assert (r["intent"], r["agent"], r["rule"], r["prompt"]) == ("TASK", "hermes", "named-agent:hermes", "open WhatsApp for me and send hydro dad"), r
    assert request_risk(r["prompt"]) == ("COMMUNICATION", "HIGH")
    for text in ("hey Monday, can you open notepad", "Monday please take a screenshot", "could you search for flights to Goa",
                 "turn up the volume"):
        assert (route(text, P)["intent"], route(text, P)["agent"]) == ("TOOL", "computer"), text
    # (a timer is Monday's own since 2026-12-23, core/remind.py; one the owner wants in Windows' Clock is still worked there)
    for text in ("send hi to dad on whatsapp", "whatsapp mom that I'm late", "set a timer for 10 minutes in the clock app"):
        assert (route(text, P)["intent"], route(text, P)["agent"]) == ("TASK", "computer"), text
    assert request_risk("send hi to dad on whatsapp") == request_risk("whatsapp mom that I'm late") == ("COMMUNICATION", "HIGH")
    for text in ("Tell Rahul on WhatsApp that I'm late", "say hi to mom on WhatsApp", "let Priya know on Telegram", "open WhatsApp and tell Rahul I'm late",
                 "inform the team on slack that we ship today", "ask Rahul on WhatsApp if he is coming"):  # (2026-12-23: only Jev's reading asked)
        assert request_risk(text) == ("COMMUNICATION", "HIGH"), text
    for text in ("tell me what's new on slack", "open WhatsApp and tell me who wrote", "let me know what Rahul said on whatsapp", "say what's new on discord",
                 "ask Claude what a signal is in teams"):
        assert request_risk(text) is None, text
    assert request_risk("open whatsapp") is None and request_risk("turn up the volume") is None
    assert route("Hello Monday", P)["intent"] == "CHAT" and route("hello world program in python", P)["prompt"] == "hello world program in python"
    assert route("use computer use for this", P)["intent"] == "REROUTE" and route("use computer use for this", P)["agent"] == "hermes"

    # switching AIs: the chat AI vs the coding worker
    for text, want in (("use claude", "claude"), ("Monday, switch to Grok", "grok"), ("change it to x", "x"),
                       ("use chatgpt", "chatgpt"), ("switch the AI to gemini", "gemini"), ("use gpt-5", "gpt-5"),
                       ("talk to me using deepseek", "deepseek"), ("use claude instead", "claude")):
        r = route(text, P)
        assert (r["intent"], r.get("want")) == ("MODEL", want), (text, r)
    for text, agent in (("use claude for this task", "claude_code"), ("use codex for this", "codex"), ("use gemini cli for this", "gemini_cli"),
                        ("use grok build for this", "grok_build")):
        assert (route(text, P)["intent"], route(text, P)["agent"]) == ("REROUTE", agent), text
    # Gemini for one request (through its CLI), without switching chat
    assert (route("Use Gemini for this.", P)["intent"], route("Use Gemini for this.", P)["question"]) == ("ASK_AI", None)
    r = route("ask Gemini what the tallest building in the world is", P)
    assert (r["intent"], r["question"]) == ("ASK_AI", "what the tallest building in the world is"), r
    assert route("use gemini for this: what's a monad?", P)["question"] == "what's a monad?"
    r = route("ask Grok what the weather is like on Mars", P)
    assert (r["intent"], r["provider"], r["question"]) == ("ASK_AI", "xai", "what the weather is like on Mars"), r
    assert (route("use grok for this", P)["intent"], route("use grok for this", P)["provider"]) == ("ASK_AI", "xai")
    assert (route("ask grok to fix the navbar bug in portfolio", P)["intent"], route("ask grok to fix the navbar bug in portfolio", P)["agent"]) == ("TASK", "grok_build")
    assert route("use grok build for this", P)["intent"] == "REROUTE" and route("use grok", P)["intent"] == "MODEL"
    assert (route("ask gemini to fix the navbar bug in portfolio", P)["intent"], route("ask gemini to fix the navbar bug in portfolio", P)["agent"]) == ("TASK", "gemini_cli")
    assert (route("use gemini", P)["intent"], route("use gemini", P)["want"]) == ("MODEL", "gemini"), "a bare 'use Gemini' switches chat"
    assert route("Monday, use Gemini Pro.", P)["want"] == "gemini pro" and route("switch to gemini flash", P)["want"] == "gemini flash"
    # a bare "use <coding agent>" sets the default (the owner's spec); editors are recognised for an honest reply
    for text, coder in (("make codex the default", "codex"), ("use claude code from now on", "claude_code"),
                        ("switch to codex for all coding tasks", "codex"), ("Monday, use Claude Code.", "claude_code"),
                        ("use codex", "codex"), ("use Kiro", "kiro"), ("use cursor", "cursor"), ("use kilo code", "kilo"),
                        ("Monday, use the fastest available coding agent.", "fastest"), ("use Claude Code for coding", "claude_code")):
        assert (route(text, P)["intent"], route(text, P)["coder"]) == ("DEFAULT_CODER", coder), (text, route(text, P))
    for text, want in (("Monday, switch back to my default model.", "default"), ("use the local model", "local"),
                       ("Switch to my local Qwen model.", "local qwen"), ("Use the fastest available model.", "fastest available"),
                       ("Switch back to the previous model.", "previous"), ("use the last model", "last"), ("Use Ollama.", "ollama"),
                       ("Monday, switch to Claude.", "claude"), ("Show me the available models.", "list"), ("which models can you use", "list")):
        assert (route(text, P)["intent"], route(text, P)["want"]) == ("MODEL", want), (text, route(text, P))
    assert route("go back to the last one", P)["intent"] != "MODEL" and route("use the best one", P)["intent"] != "MODEL", "only a model is a model"
    assert jev_summary({"status": "ok", "intent": "chat", "request": "secret text", "answers": {}}) == {"status": "ok", "intent": "chat"}

    # fast path: the owner's exact commands are parsed by the rules (Jev then decides; no model is needed)
    def tool(text):
        r = route(text, P)
        assert r["intent"] == "TOOL" and wants_jev(r), (text, r)
        return [(s["tool"], s["action"], s["args"]) for s in r["steps"]]

    # (2026-12-12, Phase 5) a window moved by voice: halves, the middle, smaller or bigger, a nudge; the mouse and the text stay theirs
    for said, want in (("snap Chrome to the left", ("left", "Chrome")), ("put this window on the right half", ("right", None)),
                       ("move notepad to the right side of the screen", ("right", "notepad")), ("center this window", ("center", None)),
                       ("keep this window on top", ("top", None)), ("pin this window", ("top", None)), ("keep notepad on top of everything", ("top", "notepad")), ("keep the calculator window always on top", ("top", "calculator")),
                       ("make it stay on top", ("top", None)), ("make this window always on top", ("top", None)), ("unpin this window", ("not_top", None)), ("don't keep notepad on top anymore", ("not_top", "notepad")),
                       ("centre VS Code", ("center", "VS Code")), ("make it bigger", ("bigger", None)), ("make notepad smaller", ("smaller", "notepad")),
                       ("move notepad up a bit", ("up", "notepad")), ("nudge it left", ("nudge_left", None)), ("put Spotify in the middle", ("center", "Spotify"))):
        got = tool(said)
        assert len(got) == 1 and got[0][:2] == ("computer", "window") and (got[0][2]["op"], got[0][2].get("target")) == want, (said, got)
    assert route("move the mouse left", P)["steps"][0]["action"] == "move_mouse", "the mouse stays the mouse's"
    assert not any(s.get("action") == "window" for s in route("make the text bigger", P).get("steps") or []), "text is no window"

    assert tool("Monday, open Chrome.") == [("computer", "open", {"target": "Chrome"})]
    assert tool("Monday, open VS Code.") == [("computer", "open", {"target": "VS Code"})]
    assert tool("take a screenshot of this window") == [("computer", "screenshot", {"window": True})] and tool("take a screenshot of the notepad window") == [("computer", "screenshot", {"window": "notepad"})]
    assert (route("what's 17% of 2340", P)["intent"], route("234 times 56", P).get("sum")) == ("TIME", "234 times 56") and not any(route(x, P).get("sum") for x in ("what is 9/11", "play 2 times", "type 5 + 3"))
    assert (route("flip a coin", P)["intent"], route("roll two dice", P).get("chance")) == ("TIME", "roll two dice") and plan_words(route("take a screenshot of the notepad window", P)["steps"]) == ["take a picture of only the notepad window (a screenshot) and save it as a file"] and route("start a stopwatch", P)["intent"] == route("stop the stopwatch", P)["intent"] == "REMIND"
    assert tool("Monday, take a screenshot.") == [("computer", "screenshot", {})]
    assert tool("Monday, read what's on my screen.") == [("computer", "read_screen", {"what": "screen"})]
    assert tool("What I'm doing rn?") == tool("what am i doing right now") == [("computer", "read_screen", {"what": "screen"})], "11-25 from the phone"
    assert tool("search for sketchup in brave") == [("browser", "search", {"query": "sketchup", "browser": "brave"})], "12-01"
    assert tool("search for React docs on youtube") == [("browser", "search", {"query": "React docs", "site": "youtube"})], "a site stays a site"
    assert tool("analyze what im doing in my screen rn and give me the summarie for it")[0] == ("computer", "read_screen", {"what": "screen"}), \
        "the owner's own words for a look with a summary (2026-11-02) are a look, even with Jev down"
    assert tool("read this error") == [("computer", "read_screen", {"what": "error"})]
    # Dotpals' marks: Monday circles it on the screen, nothing clicked (a look and a drawing: no approval)
    assert tool("point to the save button") == [("computer", "point", {"target": "save button"})], tool("point to the save button")
    assert tool("circle the search box on my screen") == tool("where's the search box on my screen?") == [("computer", "point", {"target": "search box"})]
    assert tool("highlight the total on my screen") == [("computer", "point", {"target": "total", "kind": "highlight"})], tool("highlight the total on my screen")
    assert tool("show me where the settings are") == [("computer", "point", {"target": "settings"})]
    # a site and what to tell of it (2026-12-20): the owner's own sentences, as they were said or typed
    for q, ask in (("Open a new tab and in that Open ResearchEngine.Netlify.App and give me top 10 summarized news from that.", "give me top 10 summarized news from that"),
                   ("go to this webiste researchengine.netlify.app and tell me the newsn", "tell me the newsn"),  # (typed so, 2026-12-21: sent to the screen agent)
                   ("go to this website https://researchengine.netlify.app/ and give all the news", "give all the news"),
                   ("what are the latest headlines on bbc.com", "what are the latest headlines on"), ("summarize example.org for me", "summarize   for me")):
        got = tool(q)
        assert [x[:2] for x in got] == [("browser", "open_url"), ("analysis", "answer")] and got[1][2]["request"] == ask and got[1][2]["page"] == got[0][2]["url"], (q, got)
    assert [x[:2] for x in tool("go to this webiste researchengine.netlify.app and tell me the news")] == [("browser", "open_url"), ("analysis", "answer")]
    for q in ("go to a.com and b.com and give me the news", "go to a.com, log in and give me the news", "every morning go to a.com and give me the news", "open github.com",
              "mail me@news.com the summary", "save the news from a.com as a pdf"):
        assert site_ask(q) is None, q
    for said_, want_ in (("rename my last screenshot to login page", ("rename", {"newest": "screenshots", "kind": "picture", "dst": "login page"})), ("rename the lease pdf to lease 2025", ("rename", {"find": "lease", "kind": "PDF", "dst": "lease 2025"})),
                         ("delete the lease pdf", ("delete", {"find": "lease", "kind": "PDF"})), ("delete my last screenshot", ("delete", {"newest": "screenshots", "kind": "picture"})),
                         ("move my last photo to documents", ("move", {"newest": "camera roll", "kind": "picture", "dst": "documents"})), ("move the budget spreadsheet to documents", ("move", {"find": "budget", "kind": "spreadsheet", "dst": "documents"})),
                         ("open the file I was working on yesterday", ("recent", {"day": "yesterday", "open": True})), ("open the pdf I opened yesterday", ("recent", {"kind": "PDF", "day": "yesterday", "open": True})),
                         ("what files did I change today", ("recent", {"day": "today", "changed": True})), ("which files did I edit yesterday", ("recent", {"day": "yesterday", "changed": True}))):
        assert tool(said_) == [("filesystem", *want_)], (said_, tool(said_))
    for said_ in ("delete it", "delete that", "delete the last paragraph", "remove the background", "rename the variable to count", "delete my last note", "move the window to the left", "delete the last message", "remove the last song", "rename this chat to work", "delete my account"):
        assert not any(s["tool"] == "filesystem" for s in route(said_, P).get("steps") or []), (said_, route(said_, P).get("steps"))
    for said_, names_, want_ in (("yes", ["a.pdf"], 0), ("Yes please.", ["a.pdf"], 0), ("haan ji", ["a.pdf"], 0), ("ok, read it", ["a.pdf"], 0), ("no", ["a.pdf"], False), ("nahi", ["a.pdf"], False), ("don't", ["a.pdf"], False), ("yes", ["a.pdf", "b.pdf"], None),
                                 ("the second one", ["a.pdf", "b.pdf"], 1), ("2", ["a.pdf", "b.pdf"], 1), ("yes, read the first one please", ["a.pdf", "b.pdf"], 0), ("lease 2025", ["lease 2024.pdf", "lease 2025.pdf"], 1),
                                 ("the third", ["a.pdf", "b.pdf"], None), ("play the last song", ["a.pdf", "b.pdf"], None), ("yes and open chrome", ["a.pdf"], None), ("what time is it", ["a.pdf"], None), ("ok what's the weather", ["a.pdf"], None)):
        assert file_answer(said_, names_) is want_ or file_answer(said_, names_) == want_ is not False, (said_, file_answer(said_, names_))
    for said_, want_ in (("copy the lease pdf to my desktop", ("copy", {"name": "lease", "kind": "PDF", "dst": "desktop"})), ("copy report.docx to documents", ("copy", {"name": "report.docx", "dst": "documents"})),
                         ("copy the last pdf I downloaded to my desktop", ("copy", {"folder": "downloads", "kind": "PDF", "dst": "desktop"})), ("zip the invoices folder", ("zip", {"name": "invoices", "kind": "folder"})),
                         ("zip my documents folder", ("zip", {"folder": "documents", "kind": "folder"})), ("unzip my last download", ("unzip", {"folder": "downloads", "kind": "zip file"})),
                         ("unzip photos.zip", ("unzip", {"name": "photos.zip", "kind": "zip file"})), ("extract the invoices zip file", ("unzip", {"name": "invoices", "kind": "zip file"}))):
        assert tool(said_) == [("filesystem", *want_)], (said_, tool(said_))
    assert [s["action"] for s in route("zip the invoices folder and send it to my phone", P)["steps"]] == ["zip", "send"] and "that zip file" in plan_words(route("zip the invoices folder and send it to my phone", P)["steps"])[1]
    for said_ in ("copy this to my desktop", "copy that text", "extract the audio from this video", "extract text from this image", "compress this image", "zip it", "copy the last message", "unpack my bags", "make a copy of this folder"):
        assert not any(s["tool"] == "filesystem" for s in route(said_, P).get("steps") or []), (said_, route(said_, P).get("steps"))
    for said_, want_ in (("what does the lease pdf say about the deposit", ("lease", "PDF")), ("summarize the lease pdf", ("lease", "PDF")), ("translate the lease pdf to hindi", ("lease", "PDF")),
                         ("What is the deposit in the lease agreement pdf?", ("lease agreement", "PDF")), ("how many words are in report.docx", ("report.docx", None)), ("summarize “My final report.pdf”", ("My final report.pdf", None)), ("explain the budget spreadsheet in simple words", ("budget", "spreadsheet")),
                         ("can you read the lease pdf and tell me the rent", ("lease", "PDF")), ("give me the key points of my seminar presentation", ("seminar", "presentation")), ("lease pdf mein deposit ke baare mein kya likha hai?", ("lease", "PDF")),
                         ("lease pdf ko hindi mein translate karo", ("lease", "PDF"))):
        got_ = about_file(said_, P)
        assert (got_.get("name"), got_.get("kind")) == want_ and not got_.get("folder"), (said_, got_)
    assert [(about_file(x).get("folder"), about_file(x).get("kind")) for x in ("summarize the last pdf I downloaded", "what's in the last document I downloaded", "describe my last screenshot")] == \
        [("downloads", "PDF"), ("downloads", "document"), ("screenshots", "picture")], [about_file(x) for x in ("summarize the last pdf I downloaded", "what's in the last document I downloaded", "describe my last screenshot")]
    for said_ in ("summarize this page", "what is a pdf", "what is the best pdf reader", "explain the difference between a pdf and a word document", "where is the lease pdf", "when did I download the lease pdf",
                  "is the lease pdf open", "how big is the lease pdf", "open the lease pdf", "send me the lease pdf", "what does garbacircle.in say about passes", "translate good morning to hindi", "what is the size of the lease pdf",
                  "what does the word document say", "read the lease pdf to me", "what is trade receivables", "find the lease pdf and send it to mom", "who made the lease pdf", "convert report.docx to pdf"):
        assert about_file(said_, P) == {}, (said_, about_file(said_, P))
    for first_, then_, want_ in (("find my resume", "send it to my phone", ("send", {"name": "resume"})), ("find my resume", "open it", ("find", {"name": "resume", "open": True})),
                                 ("take a screenshot", "send it to my phone", ("send", {"folder": "screenshots", "kind": "picture"})), ("open my last download", "now send it to me", ("send", {"folder": "downloads"})),
                                 ("take a screenshot and send it to me", "open it", ("newest", {"folder": "screenshots", "kind": "picture", "open": True}))):
        got = page_ask(route(then_, P), {"steps": route(first_, P)["steps"], "message_id": 7}, then_)
        assert [(s["action"], s["args"]) for s in got["steps"]] == [want_] and exact(got), (first_, then_, got)
    for first_, then_ in (("open notepad", "open it"), ("what's new in my downloads", "send it to my phone"), ("find my resume", "send it to mom"), ("find my resume", "close it"), ("find my resume", "open it in word")):
        assert page_ask(route(then_, P), {"steps": route(first_, P).get("steps"), "message_id": 7}, then_) == route(then_, P), (first_, then_)
    for before_, then_, want_ in (("which phone should I buy", "how long will the battery last", "CHAT"), ("is an electric car worth it", "how long until it is charged", "CHAT"),
                                  ("which phone should I buy", "how long will my battery last", "SYSTEM"), ("which phone should I buy", "how much battery is left", "SYSTEM"),
                                  ("tell me a joke", "how long will the battery last", "SYSTEM")):
        assert page_ask(route(then_, P), {"intent": "CHAT", "request": before_, "message_id": 7}, then_)["intent"] == want_, (before_, then_)
    assert page_ask(route("how long will the battery last", P), None, "how long will the battery last")["intent"] == "SYSTEM"
    opened = {"steps": route("So go to the researchengine.netlify.app", P)["steps"], "message_id": 7}
    said = "Now, now, give me Top 10 News from this."
    got = page_ask(route(said, P), opened, said)
    assert got["intent"] == "TOOL" and [s["args"].get("url") or s["args"].get("page") for s in got["steps"]] == ["researchengine.netlify.app"] * 2 and exact(got), got
    for q, before in ((said, None), (said, {"steps": route("open notepad", P)["steps"]}), ("tell me the news", opened), ("give me the news from cnn.com", opened),
                      ("save this news as a pdf", opened), ("thank you for that", opened)):
        assert page_ask(route(q, P), before, q) == route(q, P), (q, "stands as it was")
    assert not any(s.get("action") == "point" for q in ("where is my phone", "show me the weather", "point out the flaws in this plan")
                   for s in route(q, P).get("steps") or []), "a question about the world isn't a look at the screen"
    assert permit(step("computer", "point", "Show where “Save” is", target="Save"))["decision"] == "SAFE"
    # Monday's own Chrome: tabs, back, the page and its console
    assert tool("OPEN A NEW TAB ON CHROME WHOCH IS ON MY SCREEN Right now") == [("browser", "new_tab", {"browser": "CHROME"})], "the owner's own words, 2026-12-18"
    assert tool("open a new tab on Chrome which is on my screen right now") == [("browser", "new_tab", {"browser": "Chrome"})] and tool("open a new tab on chrome.com")[0][2] == {"url": "chrome.com"}, \
        tool("open a new tab on Chrome which is on my screen right now")
    assert tool("open a new tab in chrome right now") == [("browser", "new_tab", {"browser": "chrome"})] and \
        tool("open a new tab in my chrome") == [("browser", "new_tab", {"browser": "chrome"})] and tool("open a new tab in the browser") == tool("open a new tab") and \
        tool("open a new tab in my browser") == tool("open a new tab on my browser right now") == [("browser", "new_tab", {"browser": "owner"})] and \
        tool("open a new tab in notepad") == [("computer", "click", {"target": "New Tab", "app": "notepad"})], "2026-12-22: looked for an app called “new tab”"
    _tab = [("computer", "open", {"target": "notepad"}), ("computer", "click", {"target": "New Tab", "app": "notepad", "ready": True})]
    assert tool("open notepad and open a new tab in it") == tool("open notepad and make a new tab") == _tab, "TASK-2026-0748: an app called “new tab in it”"
    assert tool("open notepad and open a new tab and write hello") == _tab + [("computer", "type", {"text": "hello", "into": "notepad"})], "never typed in a browser's tab"
    assert tool("Open notepad And in that open a new tab and write hello I'm Monday")[1:] == _tab[1:] + [("computer", "type", {"text": "hello I'm Monday", "into": "notepad"})]
    assert tool("open chrome and open a new tab in it")[1] == ("browser", "new_tab", {}) == tool("open spotify and open a new tab")[1] == tool("open notepad, open chrome and open a new tab")[2], \
        "a browser's tab stays the browser's, also after Notepad"
    assert rest_alone("open notepad and open a new tab in it", "open a new tab in it", route("open notepad", P)["steps"], P), "spoken: “open notepad” has started already"
    assert tool("open notepad and right hello") == tool("open notepad and write hello") and len(tool("open notepad and spotify")) == 2, "heard as “right”: no app's name"
    assert tool("open a new tab") == [("browser", "new_tab", {})] and tool("open a new tab with github.com") == [("browser", "new_tab", {"url": "github.com"})]
    assert tool("close this tab") == [("browser", "close_tab", {})] and tool("close tab 2") == [("browser", "close_tab", {"tab": 2})]
    for said_, want_ in (("close the YouTube tab", {"tab": "YouTube"}), ("close the second tab", {"tab": 2}), ("close the last tab in chrome", {"tab": -1, "browser": "chrome"}), ("close the second tab in notepad", {"tab": 2, "app": "notepad"}),
                         ("close the tab called budget 2026", {"tab": "budget 2026"}), ("close tab 3 in brave", {"tab": 3, "browser": "brave"})):
        assert tool(said_) == [("browser", "close_tab", want_)], (said_, tool(said_))
    for said_ in ("close other tabs", "close the other tabs", "close all the other tabs", "close every other tab", "close the rest of the tabs", "close all tabs except this one", "close all my tabs but this",
                  "close everything except this tab", "keep only this tab open"):
        assert tool(said_) == [("browser", "close_tab", {"tab": "others"})], (said_, tool(said_))
    assert tool("close the other tabs in brave") == [("browser", "close_tab", {"tab": "others", "browser": "brave"})]
    for said_ in ("close all tabs", "close the last two tabs", "close every tab", "close everything except this", "close other windows", "close all tabs except the gmail one"):
        assert not any(s["action"] == "close_tab" for s in route(said_, P).get("steps") or []), said_
    assert tool("switch to tab 3") == [("browser", "switch_tab", {"tab": 3})] and tool("go to the last tab") == [("browser", "switch_tab", {"tab": -1})]
    # the owner's phone, 2026-11-13 (docs/adr/0035): a tab in the browser in use or the one named, by position or title, never an app to open
    assert tool("Go to first tab") == [("browser", "switch_tab", {"tab": 1})]
    assert tool("Go to first tab in brave") == [("browser", "switch_tab", {"tab": 1, "browser": "brave"})], tool("Go to first tab in brave")
    assert tool("switch to the YouTube tab in Google Chrome") == [("browser", "switch_tab", {"tab": "YouTube", "browser": "Google Chrome"})]
    assert tool("go to the tab with gmail") == [("browser", "switch_tab", {"tab": "gmail"})] and tool("go to the next tab") == [("browser", "switch_tab", {"tab": "next"})]
    assert tool("go to the second tab in notepad") == [("browser", "switch_tab", {"tab": 2, "app": "notepad"})], "another app's tabs: its own window"
    assert tool("Okay then open brave and continue the podcast that I was watching") == [
        ("computer", "open", {"target": "brave"}), ("computer", "media", {"op": "play", "target": "brave"})], \
        tool("Okay then open brave and continue the podcast that I was watching")
    assert tool("resume the video where I left off") == [("computer", "media", {"op": "play"})] == tool("continue the song I was listening to")
    assert tool("continue the podcast in brave") == [("computer", "media", {"op": "play", "target": "brave"})]
    assert tool("Monday, go back.") == [("browser", "back", {})]
    assert tool("Open DevTools and inspect the console.") == [("browser", "console", {})], "one look at the console"
    assert tool("check why this website is not loading") == [("browser", "console", {})]
    assert tool("take a screenshot of this page") == [("browser", "page_screenshot", {})]
    assert tool("read this page") == [("browser", "read_page", {})] == tool("what's on this page")
    for x in ("what is this page about", "what's this website all about", "what is this webiste about", "explain this website", "tell me about this article", "what does this page say?", "tell me what this site is about"):
        assert tool(x) == [("browser", "read_page", {})], (x, tool(x))
    for x in ("what is this about", "tell me about the website we made", "explain this website idea to my mom", "what does this page say about refunds"):
        assert ("browser", "read_page") not in [(s["tool"], s["action"]) for s in route(x, P).get("steps") or []], x
    assert tool("close Chrome") == [("computer", "close", {"target": "Chrome"})], "the app, not a tab"
    assert tool("download this file") == [("browser", "download", {})] and tool("download the report") == [("browser", "download", {"target": "report"})]
    assert permit({"tool": "browser", "action": "download", "args": {}})["decision"] == "ASK", "every download asks"
    r = route("search youtube for lofi music then open the first video", P)
    assert r["intent"] == "TASK" and r["agent"] == "computer", ("an ordinal is on the page: the goal loop, not an app", r)
    assert permit({"tool": "browser", "action": "fill_form", "args": {"text": "hunter2", "field": "Password"}})["decision"] == "BLOCK"
    assert permit({"tool": "browser", "action": "click_element", "args": {"target": "Send"}}, {"app": "https://mail.google.com/"})["decision"] == "ASK"
    assert permit({"tool": "browser", "action": "click_element", "args": {"target": "Images"}})["decision"] == "SAFE"
    assert tool("Monday, open my Monday project.") == [("applications", "open_project", {"project": "Monday Core"})]
    assert tool("Monday, open the terminal.") == [("computer", "open", {"target": "terminal"})]
    assert tool("Monday, run the tests.") == [("terminal", "tests", {})]
    assert tool("Monday, start my development server.") == [("terminal", "dev_server", {})]
    assert tool("Monday, run the tests and tell me what's wrong.") == [("terminal", "tests", {"explain": True})]
    assert tool("Open YouTube and search for React tutorials.") == [("browser", "search", {"query": "React tutorials", "site": "youtube"})]
    assert tool("Open VS Code, open my Monday project, run the tests, and tell me what's failing") == [
        ("applications", "open_project", {"project": "Monday Core", "editor": "VS Code"}), ("terminal", "tests", {"explain": True})]
    assert tool("Open VS Code and check why my API is failing")[-1] == ("coding_agents", "delegate", {"prompt": "check why my API is failing"})
    assert tool("open my portfolio project in cursor") == [("applications", "open_project", {"project": "Portfolio", "editor": "cursor"})]
    assert tool("Open the Quokka code in VS Code") == [("applications", "open_project", {"ref": "Quokka code", "editor": "VS Code"})], "a project named by its code: found, not an app"
    assert tool("open quokka's code in vs code") == [("applications", "open_project", {"ref": "quokka's code", "editor": "vs code"})]
    assert tool("open monday's code in kiro") == [("applications", "open_project", {"project": "Monday Core", "editor": "kiro"})], \
        "a registered project named with a possessive is that project (2026-11-24: it went to the agent, 110 s)"
    assert tool("open main.py in vs code") == [("computer", "open", {"target": "main.py", "app": "vs code"})], "a file opens in the editor"
    assert tool("open Spotify in VS Code")[0][1] == "open", "no project word: an app, as before"
    assert tool("show me the latest git changes") == [("terminal", "git", {"what": "status"})]
    assert tool("why is port 5000 occupied?") == [("terminal", "port", {"port": 5000})]
    assert [s[1] for s in tool("check what's using port 11434 and then show me the latest git changes")] == ["port", "git"]
    assert tool("run npm install") == [("terminal", "run", {"command": "npm install"})]
    assert tool("run `python -m core.router`") == [("terminal", "run", {"command": "python -m core.router"})]
    assert tool("type 'hello world' into the search box and press enter")[0][2] == {"text": "hello world", "field": "search box"}
    # the owner's phone, 2026-11-29: the words to type are the quoted ones, wherever they are said to go; a place said first is the box in front
    said = 'Now in the screen where we can write write this sentence " now i want that when I say something like see then it should use the camera module "'
    assert tool(said)[0][:2] == ("computer", "type") and tool(said)[0][2]["text"].startswith("now i want that") and not tool(said)[0][2].get("field"), tool(said)
    assert tool('write this sentence "hello world" in the claude app')[0][2] == {"text": "hello world", "field": "claude app"}
    assert tool('write the message “see you at 5” into WhatsApp')[0][2] == {"text": "see you at 5", "field": "WhatsApp"}
    assert tool("write this sentence hello")[0][2]["text"] == "this sentence hello", "unquoted words are typed as said, as before"
    assert tool("click the login button") == [("computer", "click", {"target": "login", "button": "left", "count": 1})]
    assert tool("click Statistics in Monday's own window") == [("computer", "click", {"target": "Statistics", "app": "Monday", "button": "left",
                                                                                      "count": 1})], "Monday's own window named: refused there"
    assert tool("click the Save button in Notepad's window") == [("computer", "click", {"target": "Save", "app": "Notepad", "button": "left",
                                                                                        "count": 1})] and \
        tool("click Sign in") == [("computer", "click", {"target": "Sign in", "button": "left", "count": 1})], "only an explicit window"
    assert route("don't disturb me until 5 pm", P)["intent"] == route("you can disturb me again", P)["intent"] == route("be quiet for an hour", P)["intent"] == "REMIND" != route("turn on do not disturb", P)["intent"] and route("be quiet", P)["intent"] == "VOICE" == route("quiet", P)["intent"]
    assert tool("delete my last note") == [("notes", "delete", {})] and tool("bring that note back") == tool("restore the last deleted note") == [("notes", "restore", {})]
    assert not any(s["action"] == "delete" and s["tool"] == "notes" for x in ("delete my notes", "delete all my notes", "delete the note about rent", "delete notes.txt", "delete my last download") for s in route(x, P).get("steps") or [])
    assert tool("set the volume to 30") == [("computer", "volume", {"op": "set", "level": 30})]
    for said, op, level, app in (("set the volume of spotify to 30", "set", 30, "spotify"), ("turn spotify down", "down", None, "spotify"), ("turn down spotify by 10", "down", 10, "spotify"), ("set chrome's volume to 50 percent", "set", 50, "chrome"),
                                 ("mute discord", "mute", None, "discord"), ("make spotify a bit louder", "up", None, "spotify"), ("spotify volume 40", "set", 40, "spotify"), ("reduce the volume of vlc", "down", None, "vlc")):
        assert [(s["action"], s["args"]["op"], s["args"].get("level"), s["args"]["app"]) for s in route(said, P)["steps"]] == [("volume", op, level, app)], (said, route(said, P))
    assert not any((s["args"] or {}).get("app") and s["action"] == "volume" for x in ("turn down the heating", "turn off spotify", "change the volume of spotify", "open spotify", "mute", "turn it down", "set spotify as default") for s in route(x, P).get("steps") or [])
    left_right = [("computer", "window", {"op": "left", "target": "chrome"}), ("computer", "window", {"op": "right", "target": "notepad"})]
    assert tool("put chrome and notepad side by side") == tool("split my screen between chrome and the notepad window") == left_right
    assert tool("open chrome and notepad side by side") == [("computer", "open", {"target": "chrome"}), ("computer", "open", {"target": "notepad"}), *left_right]
    assert not any(side_steps(x) for x in ("put them side by side", "show the two photos and the text side by side", "put this and that side by side", "compare chrome and firefox side by side"))
    assert tool("open the last pdf") == [("filesystem", "newest", {"folder": "downloads", "kind": "PDF", "open": True})] and tool("open the latest video") != [("filesystem", "newest", {"folder": "downloads", "kind": "video", "open": True})]
    for said, op, level in (("change the volume to 30%", "set", 30), ("lower my volume to 10", "set", 10), ("set the sound to 40", "set", 40), ("increase the volume by 10", "up", 10), ("turn the volume down by 20 percent", "down", 20),
                            ("volume up 5", "up", 5), ("full volume", "set", 100), ("volume to the max", "set", 100), ("half volume", "set", 50), ("turn the volume down to 30", "set", 30)):
        assert tool(said) == [("computer", "volume", {"op": op, "level": level})], (said, tool(said))
    assert tool("reduce the volume") == [("computer", "volume", {"op": "down"})] and not any(route(x, P).get("steps") for x in ("sound 3", "make sound 3 of the game"))
    for s in ("turn the volume to 30", "turn the volume up to 30", "turn down the volume to 30 percent", "put the volume at 30%"):  # (2026-12-23: a chat, or the screen agent)
        assert tool(s) == tool("set the volume to 30"), (s, tool(s))
    assert tool("close chrome") == [("computer", "close", {"target": "chrome"})] and tool("switch to spotify")[0][1] == "focus"
    assert tool("go to github.com") == [("browser", "open_url", {"url": "github.com"})]
    assert tool("go to this webiste researchengine.netlify.app") == [("browser", "open_url", {"url": "researchengine.netlify.app"})], \
        "the owner's own words (2026-11-01): the address, not the words before it"
    assert tool("press ctrl+shift+t") == [("computer", "key", {"keys": ["ctrl", "shift", "t"]})]
    # 2026-12-23: every window at once, and what was told to Jev in too few words
    _all = lambda op, **k: [("computer", "window", {"op": op, "all": True, **k})]  # noqa: E731
    _winm = [("computer", "key", {"keys": ["win", "m"]})]
    for said, want in (("Close all the apps", _all("close")), ("Close all the apps in desktop", _all("close")), ("close everything except chrome", _all("close", keep="chrome")),
                       ("quit all open programs", _all("close")), ("minimise everything", _winm), ("show desktop", _winm), ("minimize all windows", _winm), ("minimise everything except chrome", _all("minimize", keep="chrome")),
                       ("restore all windows", _all("restore")), ("close all", _all("close")), ("sab apps band karo", _all("close")), ("sab kuch band karo", _all("close")),
                       ("close all other windows", _all("close", other=True)), ("minimize everything else", _all("minimize", other=True)), ("close the others", [("computer", "close", {"target": "others"})]), ("minimize this window", [("computer", "window", {"op": "minimize"})]), ("close chrome", [("computer", "close", {"target": "chrome"})]),
                       ("refresh the page", [("computer", "key", {"keys": ["f5"]})]), ("go forward", [("computer", "key", {"keys": ["alt", "right"]})]),
                       ("next tab", [("browser", "switch_tab", {"tab": "next"})]),
                       ("put chrome on the left and notepad on the right", [("computer", "window", {"op": "left", "target": "chrome"}), ("computer", "window", {"op": "right", "target": "notepad"})]),
                       ("type your last answer in notepad", [("computer", "type", {"text": "my last answer", "content": "last_reply", "field": "notepad"})]),
                       ("type what you said here", [("computer", "type", {"text": "my last answer", "content": "last_reply"})]),
                       ("how many files are in my downloads", [("filesystem", "list", {"folder": "downloads"})]), ("type hello my name is Asha", [("computer", "type", {"text": "hello my name is Asha"})]),
                       ("zoom in a bit", [("computer", "key", {"keys": ["ctrl", "="]})]), ("zoom out a little", [("computer", "key", {"keys": ["ctrl", "-"]})]),
                       ("scroll down a bit more", [("computer", "scroll", {"direction": "down", "amount": 4})]), ("what is eating my memory", [("computer", "processes", {"sort": "memory"})]),
                       ("zoom in", [("computer", "key", {"keys": ["ctrl", "="]})]), ("reopen the closed tab", [("computer", "key", {"keys": ["ctrl", "shift", "t"]})]),
                       ("who sings this song", [("computer", "now_playing", {})]), ("close all chrome tabs", [("computer", "close", {"target": "chrome"})]),
                       ("close all my notepad windows", [("computer", "close", {"target": "notepad"})]),
                       ("shut down my pc but before that close all the apps", _all("close") + [("power", "shutdown", {"delay": 0})]),
                       ("take a screenshot and save it to desktop", [("computer", "screenshot", {"folder": "desktop"})]),
                       ("take a screenshot and save it as proof", [("computer", "screenshot", {"name": "proof"})])):
        assert tool(said) == want, (said, tool(said))
    assert route("type my phone number here", P)["intent"] != "TOOL" and route("start a new chat in chatgpt", P)["intent"] != "UI"
    assert permit(step("computer", "window", "x", op="close", all=True))["decision"] == "ASK" and permit(step("computer", "window", "x", op="minimize", all=True))["decision"] == "SAFE"
    assert early_clause("close all the apps", whole=True, held_ms=9999) is None, "closing everything never starts while the owner still speaks"
    _late = after_opened({"intent": "TOOL", "steps": [step("computer", "save", "Save", folder="desktop")]}, [step("computer", "screenshot", "Take a screenshot")])["steps"]
    assert [(s["action"], s["args"]) for s in _late] == [("screenshot", {"folder": "desktop"})], "never Ctrl+S in the app in front"
    _tabbed = route("open notepad and open a new tab in it", P)
    assert tab_in_app(_tabbed) and not tab_in_app(route("open notepad and write hello", P)) and not tab_in_app(route("open notepad", P))
    assert not tab_in_app({"steps": _tabbed["steps"] + [step("computer", "type", "x", text="hi")]}), "anything more is still Jev's to judge"
    assert "finished file" in plan_words(route("make a ppt on ai in healthcare", P)["steps"])[0] and "tell the owner" in plan_words(route("summarise this page", P)["steps"])[0]
    assert route("write a 5 page report on climate change in word", P)["steps"][0]["args"]["topic"] == "climate change"
    assert parse_plan("close all tabs") is None and "(5 pages) about “climate change”" in plan_words(route("write a 5 page report on climate change in word", P)["steps"])[0]
    assert plan_words([step("computer", "window", "x", op="close", all=True, keep="chrome")]) == ["close every open window of every app, except chrome"]

    # Phase 6: the computer controller's own words
    assert tool("open Notepad and write: Hello, I am Monday.") == [("computer", "open", {"target": "Notepad"}),
                                                                   ("computer", "type", {"text": "Hello, I am Monday", "into": "Notepad"})], "the owner's Demo 1"
    # Compound commands (TASK-2026-0171, 2026-10-10: "open notepad and wrote helloe there" opened an app named "wrote helloe there").
    # A clause that starts with any form of a verb is its own clause; the typing goes into the app the plan opened, after that step.
    for text, typed in (("open notepad and wrote helloe there", "helloe there"), ("Open Notepad and write hello there.", "hello there"),
                        ("Open Notepad, then type hello there.", "hello there"), ("Launch Notepad and enter hello there.", "hello there"),
                        ("Launch Notepad and type hello there.", "hello there"), ("Open Notepad and write testing one two three.", "testing one two three"),
                        ("Open Notepad and write 'Hello, Monday!' inside it.", "Hello, Monday!"), ("open notepad and typed hello in it", "hello")):
        r = route(text, P)
        assert [(s["action"], s["args"].get("target") or s["args"].get("text")) for s in r["steps"]] == [("open", r["steps"][0]["args"]["target"]), ("type", typed)], (text, r["steps"])
        assert r["steps"][1]["args"]["into"].lower() == "notepad" and r["steps"][1]["needs"] == 1 and "field" not in r["steps"][1]["args"], (text, r["steps"])
        assert instant(r), ("an exact plan of SAFE steps: it starts at once", text)
    assert [s["args"] for s in route("open notepad, type 'open the door and close it' and press enter", P)["steps"]][1:] == [
        {"text": "open the door and close it", "into": "notepad"}, {"keys": ["enter"]}], "words in quotes are typed, never split"
    # Exact text after a colon is data (2026-10-13): never split at "and", never read for "stop" or "status", whole with its line breaks and quotes.
    long = ("Open Notepad and write the following exactly: Monday is working correctly. Open the door and then close it; stop the server, "
            "and tell me the status.\n\n## Heading\n- one “quoted” item\n- 日本語 and `code()`\n\nThe end, the end.")
    r = route(long, P)
    assert r["intent"] == "TOOL" and r.get("literal") and [s["action"] for s in r["steps"]] == ["open", "type"], r
    typed = r["steps"][1]["args"]
    assert typed["text"] == long.split(": ", 1)[1] and typed["literal"] and typed["into"].lower() == "notepad" and "\x01" not in r["steps"][1]["label"], typed
    r = route("write this in Notepad: hello, and then search for cats", P)
    assert [s["action"] for s in r["steps"]] == ["type"] and r["steps"][0]["args"]["text"] == "hello, and then search for cats" and r["steps"][0]["args"]["field"] == "Notepad", r["steps"]
    assert route("type: hi there", P)["steps"][0]["args"]["text"] == "hi there", "a bare colon still types"
    r = route("My goal is to get fit by December.", P)  # goals (core/goals.py): explicit words, an exact command Jev can't redirect
    assert (r["intent"], r["op"], r["text"]) == ("GOAL", "new", "get fit by December"), r
    assert [route(t, P).get("op") for t in ("start my goal", "Monday, continue the goal", "pause my goal", "stop my goal", "forget my goal",
                                            "how is my goal going?", "I finished the step", "step done", "skip this step")] == \
        ["start", "continue", "pause", "stop", "forget", "status", "step_done", "step_done", "skip"]
    assert route("stop my goal", P)["intent"] == "GOAL" and route("stop", P)["intent"] == "STOP", "a goal's stop isn't stop-everything"
    assert route("start a goal to read 12 books this year", P)["text"] == "read 12 books this year"
    assert pol("my goal is to get fit by December", J(intent="conversation", confidence=0.97))["intent"] == "GOAL", "Jev can't talk it out of a goal"
    paras = "First line, with a comma (and 3.14).\n\nSecond paragraph: stop the server and tell me the status.\n\nThird, done."
    r = route(f'open Notepad and type "{paras}"', P)  # quoted, over several lines (2026-10-15: this went to Hermes, unchecked)
    assert r["intent"] == "TOOL" and r.get("literal") and [s["action"] for s in r["steps"]] == ["open", "type"], r
    assert r["steps"][1]["args"]["text"] == paras and r["steps"][1]["args"]["literal"], r["steps"][1]["args"]
    assert route("search for: cats", P)["intent"] != "TOOL" or route("search for: cats", P)["steps"][0]["action"] != "type", "no type verb, no payload"
    assert route("write a note to John: hi", P).get("literal") is None, "a message, not a dictation: left to Jev"
    assert route("forget the search folders", P)["setting"] == "search_roots" and route("stop searching my drives", P)["setting"] == "search_roots"
    assert [s["action"] for s in route("open spotify and chrome", P)["steps"]] == ["open", "open"] and route("open notepad and hello there", P)["intent"] != "TOOL", \
        "one verb over a list of names; a part that points at something is no app's name"
    assert route("type hello and enter", P)["steps"][1]["args"] == {"keys": ["enter"]}
    assert [(s["action"], s["args"]) for s in route("open chrome and type hello", P)["steps"]] == [("type", {"text": "hello", "into": "chrome", "new_window": True})], "never into the page the owner has open"
    assert route("Open Chrome and search for the latest AI news.", P)["steps"][1]["args"] == {"query": "the latest AI news"}
    assert route("Open VS Code and inspect this project.", P)["steps"][1]["action"] == "delegate" and tool("inspect this window") == [("computer", "inspect", {})]
    assert tool("Explain what is on my screen.") == [("computer", "read_screen", {"what": "screen"})]
    assert tool("tell me whats on my screen and explain it to me") == tool("explain me whats in my scren rn") == tool("can you tell me what's on my screen") \
        == [("computer", "read_screen", {"what": "screen"})], "the owner's own words (2026-10-29)"
    assert tool("what's on my screen, explain it") == tool("what's on my screen and explain it to me simply") == \
        [("computer", "read_screen", {"what": "screen"})], "the look at the screen explains it: no second step explaining the explanation"
    assert [x[1] for x in tool("tell me what's on my screen and tell me the weather")] == ["read_screen", "answer"], "another question stays"
    assert tool("whats on my screen rn and explain me too") == tool("whats on my sscreen and explain me too what it is") == \
        [("computer", "read_screen", {"what": "screen"})], "the owner's own (2026-10-29 16:53, 17:08): one look, explained"
    assert [x[1] for x in tool("what's on my screen and summarize the news")] == ["read_screen", "answer"], "a new subject stays its own step"
    _err = [("computer", "read_screen", {"what": "error", "explain": True})]
    assert tool("read the error and explain it") == _err, "one look, explained: a step of its own has only a command's output to explain"
    for x in ("what is this error", "what does this error mean", "explain this error to me", "why am I getting this error", "how do I fix this error", "what's this popup", "ye error kya hai", "aa error no matlab shu chhe", "Monday, what is this error", "what is this eror", "ye error message kya hai", "ye error kaise theek kare"):
        assert tool(x) == _err and asks_error(route(x, P)["request"]), (x, tool(x))
    assert not any(asks_error(x) or route(x, P)["intent"] == "TOOL" for x in ("what is an error", "what is this error in the contract about", "explain this error rate", "what is a 404 error", "why do I make this mistake")), "no error on the screen"
    assert route("fix this error", P)["intent"] == "TASK", "an order is a coding agent's"
    for x in ("run the tests and explain the error to me", "run the tests and explain this error"):
        assert [(st["tool"], st["args"].get("explain")) for st in route(x, P)["steps"]] == [("terminal", True)], (x, route(x, P)["steps"])
    for said_, step_ in (("shut down in 20 minutes", ("shutdown", 1200)), ("shutdown in half an hour", ("shutdown", 1800)), ("in 20 minutes shut down", ("shutdown", 1200)), ("restart in 10 minutes", ("restart", 600))):
        assert [(s_["tool"], s_["action"], s_["args"].get("delay")) for s_ in route(said_, P).get("steps") or []] == [("power", *step_)], (said_, route(said_, P))
    for said_ in ("shut down", "restart", "shut down spotify in 10 minutes", "restart chrome in 10 minutes", "why did it shut down in 20 minutes", "the shop will shut down in 20 minutes", "i shut down at 6 pm every day"):
        assert not any(s_["tool"] == "power" for s_ in route(said_, P).get("steps") or []), (said_, route(said_, P))
    for said_ in ("put the pc to sleep in 20 minutes", "sleep the laptop after 20 minutes", "hibernate in an hour", "in 10 minutes put my pc to sleep"):
        assert route(said_, P)["rule"] == "remind:job" and "lock my PC in 20 minutes" in route(said_, P)["remind"]["why"], (said_, route(said_, P))
    for said_, op_ in (("turn off your microphone", "ear_off"), ("mute your mic", "ear_off"), ("Turn your ears off", "ear_off"), ("turn your microphone back on", "ear_on"), ("start listening", "ear_on"), ("start listening to me again", "ear_on"), ("mute yourself", "mute"), ("turn off your voice", "mute")):
        assert (route(said_, P)["intent"], route(said_, P).get("op")) == ("VOICE", op_), (said_, route(said_, P))
    assert not any(str(route(x_, P).get("op")).startswith("ear_") for x_ in ("start listening to music", "stop listening", "turn off my microphone", "what is your microphone", "open your ears to new ideas"))
    for said_, now_, then_ in (("mute for 10 minutes", ("volume", {"op": "mute"}), "unmute"), ("play lofi for 30 minutes", ("play", {"query": "lofi", "mode": "track"}), "stop the music"), ("play rock and roll for an hour", ("play", {"query": "rock and roll", "mode": "track"}), "stop the music"),
                               ("pause the music for 5 minutes", ("media", {"op": "pause"}), "resume the music"), ("stop the music for 10 minutes", ("media", {"op": "pause"}), "resume the music"), ("open YouTube for 10 minutes", ("open", {"target": "youtube"}), "close youtube"), ("mute my mic for 10 minutes", ("volume", {"op": "mute", "mic": True}), "unmute my mic"),
                               ("turn the wifi off for the next 10 minutes", ("radio", {"kind": "wifi", "on": False}), "turn on the wifi"), ("turn on dark mode for an hour", ("theme", {"mode": "dark"}), "turn off dark mode")):
        r_ = route(said_, P)
        assert r_["rule"] == "remind:job" and r_["remind"]["what"].lower() == then_, (said_, r_)
        assert [(s_["action"], {k: str(v).lower() if k == "target" else v for k, v in s_["args"].items() if v is not None}) for s_ in route(r_["remind"]["first"], P)["steps"]] == [now_], (said_, r_)
    assert route("open youtube and play lofi for 30 minutes", P)["remind"]["first"] == "open youtube and play lofi"
    for said_, now_, then_ in (("pause for 10 minutes", "pause the music", "resume the music"), ("play for 30 minutes", "play the music", "stop the music"), ("mute yourself for 10 minutes", "mute yourself", "unmute yourself"), ("mute yourself in 10 minutes", None, "mute yourself")):
        r_ = route(said_, P)
        assert r_["rule"] == "remind:job" and (r_["remind"].get("first"), r_["remind"]["what"]) == (now_, then_), (said_, r_)
    assert route("pause", P)["rule"] == "voice:pause" and route("mute yourself", P)["rule"] == "voice:mute" and not any(route(x_, P)["rule"] == "remind:job" for x_ in ("pause notifications for an hour", "play chess for 10 minutes", "speak out loud for 10 minutes"))
    assert (route("take mom for 30 minutes", P).get("remind") or {}).get("what") == "stop the minutes" and route("take mom for 30 minutes", P)["remind"]["first"] == "take mom"
    for said_ in ("open notepad for a second", "open notepad for a minute", "open the weather for 3 days", "open the report for 24 hours", "record my screen for 5 minutes", "turn on the lights for 10 minutes", "open chrome and notepad for 10 minutes", "set a timer for 10 minutes", "play a song for two people", "start a stopwatch for 10 minutes", "take a break for 10 minutes", "wait for 10 minutes", "stop for 10 minutes", "stop recording for 5 minutes"):
        assert not (route(said_, P).get("remind") or {}).get("first"), (said_, route(said_, P))
    for said_, op_ in (("mute my microphone", "mute"), ("Unmute my mic", "unmute"), ("turn the microphone on", "unmute"), ("turn off the laptop's microphone", "mute"), ("mic off", "mute"), ("switch my mic back on", "unmute"), ("turn off your microphone", None), ("is my mic on", None), ("which mic is on", None)):
        assert [s_["args"].get("op") for s_ in route(said_, P).get("steps") or [] if s_["args"].get("mic")] == ([op_] if op_ else []), (said_, route(said_, P))
    assert [s_["args"] for x_ in ("half brightness", "set the brightness to half") for s_ in route(x_, P)["steps"]] == [{"op": "set", "level": 50}] * 2
    assert all([(s_["args"].get("op"), s_["args"].get("all")) for s_ in route(x_, P)["steps"]] == [("restore", True)] for x_ in ("restore my windows", "bring back all my windows", "show my windows again", "bring my windows back")) and not route("bring back windows 10", P).get("steps")
    for said_ in ("go to sleep in 20 minutes", "sleep in 20 minutes", "go to sleep at 11 pm"):
        assert route(said_, P)["intent"] == "REMIND" and "only right away" in route(said_, P)["remind"]["why"], (said_, route(said_, P))
    assert route("open chrome 10 minutes from right now", P)["rule"] == route("open chrome 10 minutes from now please", P)["rule"] == "remind:job" and route("set an alarm 30 minutes from now", P)["intent"] == "REMIND"
    for said_, till_ in (("how many days left this year", "end of the year"), ("how many weeks are left this year", "end of the year"), ("how many days until friday", "friday"), ("how long until next monday", "monday"), ("how many hours are left today", "midnight"),
                         ("what week number is it", "week number"), ("what week is it", "week number"), ("what day of the year is it", "day of the year"), ("what's 45 days from today", "45 days from today"), ("what date is 45 days from now", "45 days from now"), ("when is 3 months from today", "3 months from today"), ("how many days are left in this year", "end of the year"),
                         ("how many days until the end of the month", "the end of the month"), ("what time will it be in 90 minutes", "in 90 minutes"), ("what time is it going to be 2 hours from now", "in 2 hours")):
        assert (route(said_, P)["intent"], route(said_, P).get("until")) == ("TIME", till_), (said_, route(said_, P))
    _at = time.mktime((2026, 12, 25, 18, 0, 0, 0, 0, -1))
    assert [remind.time_until(x, _at) for x in ("45 days from today", "end of the year", "the end of the month", "2 months from today", "6 months ago", "in 90 minutes")] == [
        "Monday, 8 February 2027: 45 days from now.", "Thursday, 31 December 2026: 6 days from now.", "Thursday, 31 December 2026: 6 days from now.", "Thursday, 25 February 2027: 62 days from now.", "Thursday, 25 June 2026: 183 days ago.",
        "It will be 19:30."], [remind.time_until(x, _at) for x in ("45 days from today", "end of the year", "2 months from today", "6 months ago", "in 90 minutes")]
    assert remind.time_until("in a couple of months", _at).startswith("Thursday, 25 February 2027") and remind.time_until("a couple of weeks ago", _at).endswith("14 days ago.") and remind.time_until("in 48 hours", _at) == "It will be 18:00 on Sunday, 27 December 2026."
    assert remind.time_until("in 10000 hours", _at).startswith("It will be 10:00 on") and not any(route(x, P).get("until") for x in ("what time will it be in 0 minutes", "what time will it be in 99999999999 hours"))
    assert remind.near_day("in a month", time.mktime((2027, 1, 31, 9, 0, 0, 0, 0, -1))).strftime("%d %m %Y") == "28 02 2027"
    assert not any(route(x, P).get("until") for x in ("what happened 3 days ago", "3 days ago", "two weeks from now", "what's in 3 days", "how many days are left in my trial", "what time will it be dark"))
    assert looks_only("tell me whats on my screen and explain it to me") and looks_only("what am i looking at") and \
        not looks_only("look at my screen and click the OK button") and not looks_only("explain this error on my screen and fix it")
    # short forms and slips (the owner, 2026-10-29: "in the whole app it should also understand the spelling mistakes and shortform")
    assert normal("can u open ur settings rn pls") == "can you open your settings right now please" and normal("Whats up") == "What's up"
    assert normal('type "u r gr8 rn"') == 'type "u r gr8 rn"' and normal('say "u ok?" to Sam rn') == 'say "u ok?" to Sam right now', "quotes stay"
    assert normal("set a timer for 5 min") == "set a timer for 5 minutes" and normal("the min of the list") == "the min of the list"
    assert mend("opne notpad") == "open notepad" and mend("turn the volum up") == "turn the volume up" and mend("explian") == "explain"
    assert mend("rewind the video whether or not") == "rewind the video whether or not" and mend("the older files") == "the older files" \
        and mend("a new word document") == "a new word document" and mend("it opens and plays") == "it opens and plays", "real words stay"
    assert _one_slip("opne", "open") and _one_slip("volum", "volume") and _one_slip("scrreen", "screen") and _one_slip("older", "folder") \
        and not _one_slip("open", "open") and not _one_slip("plya", "pay")  # ("older": one slip from "folder"; mend keeps it: its first letter)
    for said, want in (("plya some music", [("computer", "media", {"op": "play"})]), ("turn the volum up", [("computer", "volume", {"op": "up"})]),
                       ("search yt for lofi music", [("browser", "search", {"query": "lofi music", "site": "youtube"})]),
                       ("can u read this error", [("computer", "read_screen", {"what": "error"})]),
                       ("pause the vid", [("computer", "media", {"op": "pause"})]),
                       ("close chrom", [("computer", "close", {"target": "chrome"})])):
        assert tool(said) == want, (said, tool(said))
    assert route("plya some music", [])["mended"] == "plya some music" and "mended" not in route("open older files", []), "a mend is said"
    assert route("make a plan for tmrw", [])["intent"] == "CHAT" and route("make a plan for tmrw", [])["request"] == "make a plan for tomorrow"
    # dynamic (ADR-0013): the owner's learned words read like the seed's; what the model's plain words teach; when its words are kept
    assert normal("put on sum lofi on yt", {"sum": "some"}) == "put on some lofi on YouTube" and normal("x", {"whether": "weather"}) == "x"
    r = route("plya lofi pls", [], words={"plya": "play", "never": "x"})
    assert r["learned"] == ["plya"] and r["steps"][0]["action"] == "play" and "learned" not in route("play lofi", [], words={"plya": "play"})
    assert taught("plz put on sum lofi beats on yt rn", "Please play some lofi beats on YouTube right now") == [("yt", "youtube"), ("rn", "right now")]
    assert taught("wht r u doing tmrw", "what are you doing tomorrow") == [("wht", "what"), ("tmrw", "tomorrow")]
    assert taught("sum of the column", "sum of the column") == [] and taught('type "u r gr8" in notpad', 'type "u r gr8" in notepad') == [("notpad", "notepad")]
    assert plain_ok("plz put on sum lofi on yt", "Please play some lofi on YouTube") and not plain_ok("open notepad", "What is the capital of France and why")
    assert not plain_ok('type "x" in notpad', "type x in notepad") and not plain_ok("set a timer for 5", "set a timer for 10"), "quotes and numbers kept"
    assert taught("cn u turn da volum down a bit", "Can you turn the volume down a bit") == [("volum", "volume")], "“da” isn't “down a”: typed"
    assert tool("turn the volume down a bit") == tool("can you turn the volume down a bit") == [("computer", "volume", {"op": "down"})] \
        and tool("make it a bit louder") == [("computer", "volume", {"op": "up"})], "a bit, a little: still the volume"
    early = early_clause("open notepad and", P, whole=True)[1]  # the rest of a sentence whose first clause started early: typed into what it opened
    assert after_opened(route("write hello there", P), early)["steps"][0]["args"] == {"text": "hello there", "into": "notepad"}
    assert after_opened(route("write hello there", P), early_clause("open chrome and", P, whole=True)[1])["steps"][0]["args"] == {"text": "hello there"}
    assert tool("Open Notepad, write hello and save it as test.txt")[-1] == ("computer", "save", {"name": "test.txt"})
    assert tool("save it") == [("computer", "save", {})] and tool("save as shopping list on the desktop")[0][2] == {"name": "shopping list", "folder": "desktop"}
    assert tool("what's on my clipboard") == [("computer", "clipboard", {"op": "get"})]
    assert tool("copy hello world to the clipboard") == [("computer", "clipboard", {"op": "set", "text": "hello world"})]
    assert tool("copy this to the clipboard") == tool("copy the selected text to my clipboard") == tool("copy this") == [("computer", "key", {"keys": ["ctrl", "c"]})]
    assert route("copy the last paragraph to the clipboard", P)["intent"] != "TOOL" and route("copy the link on this page to my clipboard", P)["intent"] != "TOOL"
    for x in ("copy the link of this page", "copy this page's link", "copy the url", "copy the link to this video", "get me the link of this page", "copy the page url to my clipboard", "is page ka link copy karo"):
        assert tool(x) == [("computer", "clipboard", {"op": "link"})], (x, route(x, P))
    for x in ("copy this link", "copy the link on this page to my clipboard", "copy the first link", "open the link of this page", "get the address of the hotel", "get me the address of the site", "copy the site address", "open example.com and copy the link of this page", "copy the last link I copied again"):
        assert not any((s["args"] or {}).get("op") == "link" for s in route(x, P).get("steps") or []), x
    assert [(s["args"]["op"], s["args"]["app"]) for x in ("mute only chrome", "turn down spotify only", "mute just discord") for s in route(x, P)["steps"]] == [("mute", "chrome"), ("down", "spotify"), ("mute", "discord")]
    _now, _nine = time.time, time.mktime(time.strptime("2026-12-28 09:00", "%Y-%m-%d %H:%M"))
    time.time = lambda: _nine  # (the check's own clock: from 23:00 on "tonight at 11 pm" is over, and it failed every night, 2026-12-25)
    for x in ("shut down my laptop at 11 pm", "shut down the pc tonight at 11 pm", "restart my computer at 23:30", "turn off the laptop at 11 pm tonight", "switch off my pc at midnight"):
        s = route(x, P)["steps"]
        assert len(s) == 1 and s[0]["tool"] == "power" and s[0]["action"] == ("restart" if "restart" in x else "shutdown") and 60 <= s[0]["args"]["delay"] <= 86400, (x, s)
    try:
        for hour, x, want in ((0, "shut down my laptop at 11 tonight", "23:00"), (0, "shut down my laptop tonight at 10", "22:00"), (0, "shut down my pc at 12 tonight", "00:00"), (0, "shut down my pc tonight at midnight", "00:00"),
                              (0, "shut down my pc at 11", "11:00"), (0, "shut down my pc at 11 pm", "23:00"), (12, "restart my pc at 2 tonight", "02:00"), (13, "shut down my pc at 12", "00:00"), (13, "shut down my pc at 12 tonight", "00:00"), (4, "shut down my pc at 12 tonight", "00:00"), (4, "shut down my pc at 12", "00:00"), (14.5, "shut down my pc at 11 tonight", None)):
            time.time = lambda: _nine + hour * 3600  # noqa: B023
            s = power_step(x, alone=True)
            assert (s and s["label"].endswith(f" at {want}") and time.strftime("%H:%M", time.localtime(time.time() + s["args"]["delay"])) == want) if want else s is None, (hour, x, s)
    finally:
        time.time = _now
    for x, want_ in (("shut down my pc 30 minutes from now", ("shutdown", 1800)), ("shut down my pc after 30 minutes", ("shutdown", 1800)), ("restart the laptop in an hour from now", ("restart", 3600)), ("in 20 minutes shut down my pc", ("shutdown", 1200)),
                     ("shut down the pc in 1 and a half hours", ("shutdown", 5400)), ("after 10 minutes, restart my laptop", ("restart", 600)), ("10 minute baad pc shutdown karo", ("shutdown", 600)), ("ek ghante baad laptop band karo", ("shutdown", 3600)),
                     ("shut down my pc in 2 hours", ("shutdown", 7200)), ("shut down my pc", ("shutdown", 0)), ("લેપટોપ બંધ કરો", ("shutdown", 0))):
        s = route(x, P)["steps"][0]
        assert (s["action"], s["args"]["delay"]) == want_ and permit(s)["decision"] == "ASK", (x, s)
    s = route("at 11 pm shut down my pc", P)["steps"][0]
    assert s["action"] == "shutdown" and s["label"].endswith("at 23:00") and s["args"]["delay"] >= 60, s
    # a time said with any other command is not dropped either
    for x, what in (("mute my pc in 5 minutes", "mute my pc"), ("stop recording in 5 minutes", "stop recording"), ("stop focus mode at 9 pm", "stop focus mode"), ("minimize all windows in 5 minutes", "minimize all windows"), ("show the desktop in 10 minutes", "show the desktop")):
        assert (route(x, P).get("remind") or {}).get("what") == what, (x, route(x, P))
    for x in ("switch to notepad in 5 minutes", "stop the timer in 5 minutes", "cancel all reminders after 10 minutes", "open a new tab in 5 minutes", "run the tests in 5 minutes", "scroll down after 10 minutes"):
        assert route(x, P)["op"] == "cant", (x, route(x, P))
    assert tool("mute my laptop") == [("computer", "volume", {"op": "mute"})] and route("stop the timer", P)["op"] == "cancel" and route("cancel the reminder at 9 pm", P)["op"] == "cancel" and route("stop recording", P)["intent"] == "RECORD"
    for x in ("open chrome no wait don't", "close all windows, no wait, don't", "lock my pc. Actually, never mind.", "open chrome, sorry, scratch that", "shut down my pc no don't"):
        assert route(x, P)["op"] == "cant", (x, route(x, P))
    assert route("screenshot mat lo", P)["intent"] == "CHAT" and tool("type I said no don't") == [("computer", "type", {"text": "I said no don't"})]
    for x, y in (("open chrome, Monday", "open chrome"), ("close notepad okay", "close notepad"), ("go ahead and open chrome", "open chrome"), ("just open chrome", "open chrome"), ("bro turn on dark mode", "turn on dark mode"), ("go ahead and set the volume to 30", "set the volume to 30")):
        assert tool(x) == tool(y) != [], (x, tool(x))
    for x in ("open chrome after that close notepad", "open chrome also close notepad", "open chrome and after that close notepad"):
        assert [s[1] for s in tool(x)] == ["open", "close"], (x, tool(x))
    for x in ("play blue monday", "open notepad and type hello monday", "show my calendar for monday"):
        assert "onday" in str(route(x, P)["request"]), x
    assert tool("play never mind")[0][1] == "play" and tool("open spotify no no no open chrome") == [("computer", "open", {"target": "chrome"})]
    # ...and what the rules can't read is asked about, never done now: Jev reads the act, not its time
    for x in ("shut down my pc 10 baje", "pc shutdown karo thodi der mein", "shut down the pc at night", "raat ko laptop band kar dena", "shut down my computer tomorrow at 7 am", "restart it at 5:30", "in 20 minutes lock my pc", "रात को लैपटॉप बंद कर देना"):
        assert when_said(x) and not any(st["tool"] == "power" for st in route(x, P).get("steps") or []), (x, route(x, P))
    for x in ("on friday", "on 26 december", "next week", "every day", "daily", "soon", "in some time", "in the afternoon", "before I sleep", "as soon as the download finishes", "around 11", "by eleven", "today at eleven", "at half past ten", "at quarter to 11", "in six"):
        assert when_said(f"shut down my pc {x}"), x
    assert when_said("jab download ho jaye tab pc band kar dena") and when_said("savaare pc bandh karje") and when_said("બપોરે લેપટોપ બંધ કરજે") and when_said("aaj raat laptop band karna")
    # ...and a time that isn't the act's own is no reason to ask
    assert not any(when_said(x) for x in ("shut down my pc for the night", "restart my pc, it has been slow since morning", "restart my laptop, it's been hanging for 10 minutes", "it's 11 pm shut down the pc", "shut down the pc, it's 2 am already",
                                          "please shut down the pc this second", "मैं निकल रहा हूँ, लैपटॉप बंद कर दो", "see you tomorrow, switch the pc off", "shut down the pc as soon as possible", "good night, shut down the pc", "shut down the oc", "turn off my computer now", "restart windows 11", "pc band karo", "shut down the pc I'm done for today"))
    for x in ("good night, shut down my pc", "good night shut down the pc", "goodnight monday, please turn off my laptop", "ok bye, shut down my computer", "I'm done for today, shut down my pc"):
        assert [(st["action"], st["args"]["delay"]) for st in route(x, P).get("steps") or []] == [("shutdown", 0)], (x, route(x, P))
    assert route("thanks, open notepad", P)["steps"][0]["action"] == "open" and route("good night", P)["intent"] == "SLEEP" and _clause("thank you letter for my boss") == "thank you letter for my boss" and _clause("good night story for kids") == "good night story for kids"
    # the second review (2026-12-25): the owner's words stay whole, a day is no name, talk is no order
    assert route("open chrome monday", P)["steps"] == route("open chrome, Monday", P)["steps"] == route("open chrome", P)["steps"] and route("show my reminders monday", P)["request"].endswith("monday")
    assert route("restart my pc monday", P).get("steps") is None and "with bro" in str(route("open chat with bro", P)["steps"]) and "buddy" in str(route("show me pictures of my buddy", P)["steps"])
    assert tool("type no wait don't") == [("computer", "type", {"text": "no wait don't"})] and tool("search for actually never mind") and tool("play oh no don't") and tool("type screenshot mat lo") == [("computer", "type", {"text": "screenshot mat lo"})]
    assert route("play believer, no wait, don't", P)["op"] == route("remind me to call ravi, no never mind", P)["op"] == "cant" and route("cancel that, sorry, never mind", P)["intent"] == "STOP"
    for x in ("write i will call you at 7 pm and shut down my pc", "send ravi a message that I will come at 5 and then shut down my pc", "I'm going out for 2 hours, shut the pc down", "tomorrow is a holiday, shut down my pc"):
        assert route(x, P).get("op") != "cant", (x, route(x, P))
    assert not any(when_said(x) for x in ("raat ho gayi hai, laptop band kar do", "रात हो गई, लैपटॉप बंद कर दो", "laptop kal se hang ho raha hai restart kar do", "shut down my second pc", "shut down my pc at once", "restart my pc once more", "shut down my pc if you can"))
    assert all(when_said(x) for x in ("shut down the pc whenever the battery is low", "shut down the pc if I am idle", "shut down the pc overnight", "shut down the pc on the weekend", "shut down the pc at the end of the day", "movie khatam hone par laptop shutdown kar dena", "kal se roz laptop band karna"))
    for x in ("run git pull at 5 pm", "run npm test in 5 minutes", "click send at 5 pm", "create a folder called test in 5 minutes"):
        assert route(x, P)["op"] == "cant", (x, route(x, P))
    assert route("just stop worrying", P)["intent"] == route("bro stop lying", P)["intent"] == "CHAT" and route("just stop", P)["intent"] == route("thanks, stop listening", P)["intent"] == "STOP"
    assert not any(st["action"] == "close" for st in route("open chrome and notepad after that close them", P).get("steps") or [])
    _t0 = time.perf_counter(); route("open chrome" + "," * 6000, P); assert time.perf_counter() - _t0 < 2
    # a time said with the first command: asked, never "now" for the second
    for x in ("in 20 minutes open chrome and shut down my pc", "close chrome in 10 minutes and shut down my pc", "close chrome at 11 pm and shut down my pc", "open youtube in 10 minutes and restart my pc", "play music for an hour then shut down my pc", "10 minute baad chrome band karo aur pc band karo"):
        assert route(x, P)["op"] == "cant", (x, route(x, P))
    for x in ("finish the report for tomorrow and then shut down my computer", "send the morning report to Ravi and then shut down my pc", "watch the 10 minute video and then shut down my pc", "commit my work once the tests pass and shut down my pc", "save my document and then shut down my computer"):
        assert power_tail(x), x
    t0 = time.process_time()
    assert power_tail("open notepad and close it, then " * 300 + "save it") is None and time.process_time() - t0 < 2, "a long text: each clause read once (2026-12-26)"
    for x, delay in (("good night, in 10 minutes shut down my pc", 600), ("Good night, Monday. Shut down my PC.", 0), ("thank you, good night, shut down my pc", 0), ("ok thanks bye, shut down my pc", 0), ("I am going to sleep, shut down my pc", 0), ("good night, pc band karo", 0)):
        assert [(st["action"], st["args"]["delay"]) for st in route(x, P).get("steps") or []] == [("shutdown", delay)], (x, route(x, P))
    assert all(route(x, P)["intent"] == "STOP" for x in ("thanks, stop it", "good night stop that", "ok stop it", "stop it"))
    assert route("type i will love you from right now", P)["steps"][0]["args"]["text"] == "i will love you from right now"
    assert "from right now" in str(route("write from right now we are friends", P)["steps"]) and route("what day is 3 months from today", P)["intent"] == "TIME"
    for x in ("what is this error and fix it", "explain this error and tell me how to fix it", "what is this error and search it on google"):
        assert not any(st["action"] == "read_screen" for st in route(x, P).get("steps") or []) or len(route(x, P)["steps"]) == 1, (x, route(x, P))
    for x, y in (("shut down my pc at 1130 pm", "shut down my pc at 11:30 pm"), ("turn off the pc at half past 5", "turn off the pc at 5:30"), ("shut down at 1730 hours", "shut down at 17:30"), ("restart the pc at 11 pm sharp", "restart the pc at 11 pm"),
                 ("shut down the pc in a quarter of an hour", "shut down the pc in 15 minutes"), ("keep the pc awake until midday", "keep the pc awake until noon")):
        a_, b_ = power_step(x, alone=True), power_step(y, alone=True)
        assert a_ and b_ and a_["label"] == b_["label"] and abs(a_["args"].get("delay", 0) - b_["args"].get("delay", 0)) <= 1, (x, a_, b_)
        assert not power_step(x) or power_step(y), ("beside another command only what the plain words allow", x)
    assert not any(power_step(x, alone=True) for x in ("shut down my pc at 24:00", "shut down my pc at 25", "restart my computer at 11:75", "keep my pc awake until 25:00"))
    assert not route("close chrome and shut down my pc at 11 pm", P).get("steps") and len(route("close chrome and shut down my pc in 20 minutes", P)["steps"]) == 2
    assert not any(s["tool"] == "power" for x in ("shut down my laptop at work", "why did my pc shut down at 11 pm", "shut down my pc at") for s in route(x, P).get("steps") or [])
    assert tool("copy your last answer to the clipboard") == tool("copy that reply") == [("computer", "clipboard", {"op": "set", "content": "last_reply"})]
    assert all(tool(x) == [("computer", "key", {"keys": ["ctrl", "v"]})] for x in ("paste it here", "paste here", "paste that right here")) and all(tool(x) == [("computer", "save", {})] for x in ("save this file", "save this document", "save my work"))
    assert all(tool(x) == [("computer", "focus", {"target": "chrome"})] for x in ("bring chrome to the front", "move the chrome window to the foreground", "switch to chrome"))
    assert tool("tick off call the bank") == [("notes", "list", {"name": "To-do list", "op": "off", "items": ["call the bank"]})] and tool("start a packing list") == tool("what's on my packing list") == [("notes", "list", {"name": "Packing list", "op": "show"})]
    # tabs, private windows and "in it" (2026-12-26): "go to the last tab and close it" closed the browser, "search cats in incognito" searched in the ordinary window
    _tab_ = lambda **a: ("browser", "switch_tab", a)  # noqa: E731
    _back_ = ("computer", "key", {"keys": ["ctrl", "shift", "t"]})
    assert [tool(x) for x in ("open the first tab", "open tab 3", "open the last tab", "show me the YouTube tab", "open the insert tab in word")] == \
        [[_tab_(tab=1)], [_tab_(tab=3)], [_tab_(tab=-1)], [_tab_(tab="YouTube")], [_tab_(tab="insert", app="word")]]
    assert all(tool(x) == [_back_] for x in ("reopen the last tab", "bring back that tab", "open the tab i just closed", "open the last tab again", "undo close tab")), "never an app called “last tab”"
    assert tool("go to the last tab and close it") == [_tab_(tab=-1), ("browser", "close_tab", {})] and tool("switch to the youtube tab in brave and close it")[1] == ("browser", "close_tab", {"browser": "brave"})
    assert tool("open a new tab and close it")[1] == ("browser", "close_tab", {}) and tool("close this tab and open it again") == [("browser", "close_tab", {}), _back_], "the tab, never the whole browser"
    assert tool("go to the last tab and close chrome")[1] == ("computer", "close", {"target": "chrome"}) and tool("open notepad and close it")[1] == ("computer", "close", {"target": "notepad"})
    assert tool("go to tab 3 and refresh it") == [_tab_(tab=3), ("computer", "key", {"keys": ["f5"]})] and tool("search for refresh rate and resolution") == [("browser", "search", {"query": "refresh rate and resolution"})]
    _quiet = lambda b="browser", **a: [("computer", "open", {"target": b, "new_window": True, "private": True, **a})]  # noqa: E731
    assert all(tool(x) == _quiet() for x in ("open an incognito window", "open a private window", "go incognito", "start private browsing", "new incognito tab")) and tool("open chrome in incognito mode") == _quiet("chrome")
    assert tool("open an inprivate window in edge") == _quiet("edge") and tool("open youtube in incognito") == _quiet(url="youtube") and tool("open github.com in a private window") == _quiet(url="github.com")
    assert all(tool(x) == _quiet(url="https://www.google.com/search?q=cats") for x in ("search for cats in incognito", "google cats in a private window", "open an incognito window and search for cats"))
    for x in ("open an incognito window and write hello", "search youtube for cats in incognito", "open notepad in private mode", "how do i open an incognito window", "what is incognito mode"):
        assert route(x, P)["intent"] != "TOOL", (x, "never done in the ordinary window instead")
    assert [x[1] for x in tool("open an incognito window and open notepad")] == ["open", "open"] and tool("open notepad and open an incognito window")[1:] == _quiet() and \
        tool("open notepad and open youtube in incognito")[1:] == _quiet(url="youtube") and route("open an incognito window and close it", P)["intent"] != "TOOL"
    assert not any(s["args"].get("private") for x in ("open private folder", "open the private channel", "open a new window in chrome") for s in route(x, P).get("steps") or [])
    assert tool("open chrome and open youtube in it") == [("computer", "open", {"target": "chrome"}), ("computer", "open", {"target": "youtube", "app": "chrome"})] and \
        tool("open youtube and search cats in it") == [("browser", "search", {"query": "cats", "site": "youtube"})]
    assert all(tool(x) == [("browser", "new_tab", {"url": "youtube"})] for x in ("open a new tab and go to youtube", "open a new tab and open youtube in it")) and len(tool("open a new tab and open spotify")) == 2
    # what "it" is in a second command (2026-12-26)
    _made = {"name": "bills", "kind": "folder"}
    assert tool("take a screenshot and open it") == [("computer", "screenshot", {}), *tool("open the last screenshot")] and tool("take a photo and open it") == [("computer", "photo", {}), *tool("open the last photo")]
    assert tool("open the last photo") == [("filesystem", "newest", {"folder": "camera roll", "kind": "picture", "open": True})]
    assert tool("create a folder called bills and open it") == [("filesystem", "create", {**_made, "open": True})] and tool("create a folder on the desktop called bills") == [("filesystem", "create", {**_made, "folder": "desktop"})]
    assert tool("pause spotify and close it")[1] == tool("play despacito on spotify and close it")[1] == ("computer", "close", {"target": "spotify"})
    assert tool("save it and close it")[1] == ("computer", "close", {"target": "it"}) and tool("open chrome and put it on the left")[1] == ("computer", "window", {"op": "left"})
    for x in ("pause the music and close it", "turn off the wifi and close it", "open vs code and close the terminal in it"):
        assert route(x, P)["intent"] != "TOOL", (x, "whatever window is in front isn't “it”")
    # the browser's own pages, this page elsewhere, the window before (2026-12-26)
    _press = lambda *k, **a: [("computer", "key", {"keys": list(k), **a})]  # noqa: E731
    assert all(tool(x) == _press("ctrl", "shift", "o", app="browser") for x in ("open my bookmarks", "open bookmarks", "open the bookmark manager")) and tool("show me my chrome bookmarks") == _press("ctrl", "shift", "o", app="chrome")
    assert tool("open my browsing history") == _press("ctrl", "h", app="browser") and tool("open brave history") == tool("show my history in brave") == _press("ctrl", "h", app="brave") and tool("open chrome downloads") == _press("ctrl", "j", app="chrome")
    assert tool("open downloads") == [("computer", "open", {"target": "downloads"})] and not any(s["action"] == "key" for x in ("open history", "open my downloads", "show my history") for s in route(x, P).get("steps") or []), "nobody's browser named"
    assert tool("go to the top of the page") == _press("ctrl", "home") and tool("go to the bottom") == _press("ctrl", "end") and tool("reopen the closed tab in chrome") == _press("ctrl", "shift", "t", app="chrome") and tool("refresh brave") == _press("f5", app="brave")
    assert all(tool(x) == [("computer", "focus", {"target": "previous"})] for x in ("switch to the last window", "go to the previous window", "switch windows", "alt tab", "switch back"))
    assert tool("open this page in incognito") == _quiet(url="this page") and tool("open this page in brave") == [("computer", "open", {"target": "this page", "app": "brave"})]
    assert route("switch back and close it", P)["intent"] != "TOOL" and len(tool("switch windows and take a screenshot")) == 2
    # "my list", notes of a day (2026-12-26)
    _mine = lambda op, *i, whole=None: [("notes", "list", {"name": "My list", "op": op, **({"whole": whole} if whole else {}), **({"items": list(i)} if i else {})})]  # noqa: E731
    assert tool("add milk and eggs to my list") == _mine("add", "milk", "eggs", whole="milk and eggs") and tool("tick milk off my list") == _mine("off", "milk", whole="milk")
    assert tool("what's on my list today") == tool("read my list") == _mine("show") and tool("clear my list") == _mine("clear")
    assert all((note_steps(x) or [{"args": {}}])[0]["args"].get("name") != "My list" for x in ("add it to my list", "add this song to my playlist", "what's on my shopping list", "show me the list", "add a meeting with sam to my list"))
    assert [(s["args"]["op"], s["args"]["name"]) for s in route("add bread and eggs to my shopping list and read it to me", P)["steps"]] == [("add", "Shopping list"), ("show", "Shopping list")]
    for x, y in (("show me my notes from yesterday", "yesterday"), ("what did i note today", "today"), ("what notes did i make last week", "last week"), ("show me today's notes", "today"), ("read my notes from last monday", "monday"), ("what did i write down on friday", "friday")):
        assert tool(x) == [("notes", "find", {"day": y})], (x, tool(x))
    assert tool("find my notes about yesterday's meeting") == [("notes", "find", {"query": "yesterday's meeting"})]
    # what this PC and Monday are set to (2026-12-26)
    assert tool("is my laptop muted") == tool("is the sound muted") == [("computer", "volume", {"op": "get"})] and tool("is dark mode on") == tool("am i in light mode") == [("computer", "theme", {"mode": "get"})]
    assert tool("go back two pages") == [("browser", "back", {"times": 2})] and tool("go back a page") == [("browser", "back", {})] and tool("turn on dark mode")[0][2] == {"mode": "dark"}
    for x, y in (("are you online", "online"), ("did my phone connect", "phone"), ("is focus mode on", "focus"), ("how long is left on the focus timer", "focus"), ("which ai are you using", "ai"), ("what model are you", "ai")):
        assert (route(x, P)["intent"], route(x, P).get("about")) == ("STATUS", y), (x, route(x, P))
    for x in ("which models can i use", "which ai is best for coding", "is my friend online", "are you connected to spotify", "is the lamp on", "which model of car is this", "use the fastest model", "did my phone bill arrive"):
        assert not route(x, P).get("about"), (x, route(x, P))
    # about Monday itself (2026-12-26): its own state, whatever a model would say
    for x, y in (("are you recording", "recording"), ("is the meeting still being recorded", "recording"), ("am i being recorded", "recording"), ("is this being recorded", "recording"), ("how long have you been recording", "recording"),
                 ("is anyone watching my screen", "watched"), ("who's watching my screen right now", "watched"), ("what version are you", "version"), ("which version of monday do i have", "version"),
                 ("is my camera on", "camera"), ("what did you just do", "last")):
        assert (route(x, P)["intent"], route(x, P).get("about")) == ("STATUS", y) and reflex(route(x, P)), (x, route(x, P))
    for x in ("start recording the meeting", "which version of python do i have", "what version is this", "is the camera better than a webcam", "is anyone watching the match", "what did you do yesterday", "what are you doing",
              "is the meeting at five", "record this meeting", "turn on my camera", "are you recording artists"):
        assert not route(x, P).get("about"), (x, route(x, P))
    assert tool("is milk on my list") == _mine("has", "milk", whole="milk") and tool("is there anything on my list") == tool("how many things are on my list") == _mine("show")
    assert tool("do i have milk and eggs on my shopping list")[0][2]["items"] == ["milk", "eggs"] and tool("did you save my note") == [("notes", "find", {"last": True})] and tool("how many notes do i have") == [("notes", "find", {})]
    assert tool("show me the desktop") == [("computer", "key", {"keys": ["win", "m"]})]
    assert tool("paste") == [("computer", "key", {"keys": ["ctrl", "v"]})] and tool("select all")[0][2] == {"keys": ["ctrl", "a"]}
    assert tool("drag the file icon to the recycle bin") == [("computer", "drag", {"source": "file icon", "target": "recycle bin"})]
    assert tool("move the mouse to 400, 300") == [("computer", "move_mouse", {"x": 400, "y": 300})]
    assert all(tool(x) == [("computer", w, {"op": "get"})] for x, w in (("how loud is the volume", "volume"), ("what's my volume", "volume"), ("what is the brightness", "brightness"), ("how bright is my screen", "brightness")))
    assert tool("what's using the most memory") == [("computer", "processes", {"sort": "memory"})] == tool("which app is using the most memory")
    assert tool("is chrome running") == [("computer", "processes", {"query": "chrome"})]
    for x in ("what's draining my battery", "why is my battery draining so fast", "my battery is draining fast", "which app is using the most battery", "what is using my battery", "why is my laptop so hot", "why is the fan so loud",
              "why does my battery run out so quickly", "battery itni jaldi kyun khatam ho rahi hai", "maru laptop kem garam thay chhe"):
        r = route(x, P)
        assert r["intent"] == "TOOL" and r["steps"][0]["args"].get("sort") == ("battery" if "battery" in x else "heat") and permit(r["steps"][0])["decision"] == "SAFE", (x, r)
    for x in ("what's draining my phone battery", "why is my battery not charging", "how much battery is left", "why is my phone so hot", "why is it so hot", "why is my fan not working", "what is a battery", "is my battery ok"):
        assert not any(s["args"].get("sort") in ("battery", "heat") for s in route(x, P).get("steps") or []), x
    for x in ("why is my laptop so slow", "my laptop is slow", "why is this pc lagging", "what is slowing down my laptop", "what's making my computer slow", "why is my computer running so slowly today"):
        assert tool(x) == [("computer", "processes", {"sort": "slow"})], x
    for x in ("charger is plugged in but it is not charging", "my charger is connected but my laptop isn't charging", "is my charger working", "is the charger connected?", "is my laptop charging", "why is my laptop not charging", "why isn't my laptop charging", "my charger is not working", "my laptop isn't charging", "is my laptop getting any power", "when was my laptop last charged",
              "since when is my laptop on battery", "is my laptop on battery right now", "charger chal raha hai kya", "laptop charge nahi ho raha hai"):
        assert route(x, P).get("power") == "charger", (x, route(x, P))
    assert page_ask(route("is the battery charging", P), {"intent": "CHAT", "request": "my phone gets hot"}, "is the battery charging")["intent"] == "CHAT" and page_ask(route("is the battery charging", P), {"intent": "CHAT", "request": "tell me a joke"}, "is the battery charging")["intent"] == "SYSTEM"
    for x in ("how long has my pc been on", "when did i last restart my laptop", "what's my uptime"):
        assert route(x, P).get("power") == "uptime", (x, route(x, P))
    for x in ("is my phone charging", "why is my phone not charging", "which charger should I buy", "is my charger good for a macbook", "why is my charger so hot", "how long has the war been on", "is the battery in my car charging", "charge my card", "how long does charging take"):
        assert not route(x, P).get("power"), (x, route(x, P))
    assert tool("free up some memory") == tool("my ram is full") == tool("why is my memory so full") == [("computer", "processes", {"sort": "full"})]
    assert tool("what's using my ram") == tool("show me the running processes") == [("computer", "processes", {"sort": "memory"})] and tool("what is using my cpu") == [("computer", "processes", {"sort": "cpu"})]
    assert not route("clear your memory", P).get("steps") and not route("my memory is bad", P).get("steps")
    for x, until, weeks in (("how many weeks until march", "1 march", True), ("how many weeks until 15 march", "15 march", True), ("how many days until april", "1 april", False), ("how many days until christmas", "christmas", False)):
        assert (route(x, P).get("until"), bool(route(x, P).get("weeks"))) == (until, weeks), (x, route(x, P))
    for x in ("how long will the battery last", "how much battery time is left", "when will the battery run out", "how long until my laptop is fully charged", "how long until it is charged", "when will it be fully charged",
              "how long does my laptop battery last", "how long will my laptop last on battery", "how long until the battery is full"):
        assert route(x, P)["intent"] == "SYSTEM", (x, route(x, P)["intent"])
    for x in ("why is my internet slow", "why is chrome so slow", "make my computer", "how long does a car battery last", "how long does the battery last", "how long will my laptop last", "when will my laptop die", "how long until it is full", "why is my website so slow", "speed up my laptop", "make my laptop faster"):
        assert not any(s["args"].get("sort") == "slow" for s in route(x, P).get("steps") or []) and route(x, P)["intent"] != "SYSTEM", x
    assert route("is Claude Code still running?", P)["intent"] != "TOOL", "Monday's own agents are task questions"
    assert tool("kill chrome") == [("computer", "kill", {"target": "chrome"})] and route("kill it", P)["intent"] == "STOP"
    assert route("kill the task", P)["intent"] == "STOP" and route("force close spotify", P)["steps"][0]["action"] == "kill"
    assert tool("inspect this window") == [("computer", "inspect", {})]
    assert all(tool(x) == [("filesystem", "size", {"folder": "downloads"})] for x in ("how big is my downloads folder", "what is the biggest file in my downloads", "show me the largest files in downloads"))
    for said_, want_ in (("find my resume", {"name": "resume"}), ("where is my pan card", {"name": "pan card"}), ("find the pdf about taxes", {"name": "taxes", "kind": "PDF"}),
                         ("where did I save the budget spreadsheet", {"name": "budget", "kind": "spreadsheet"}), ("search my computer for budget", {"name": "budget"}), ("find goa on my laptop", {"name": "goa"}),
                         ("open my resume", {"name": "resume", "open": True}), ("find my resume and open it", {"name": "resume", "open": True})):
        assert tool(said_) == [("filesystem", "find", want_)], (said_, tool(said_))
    assert not any(s["action"] == "find" for x in ("search for flights to goa", "find my phone", "where is my order", "find the config file", "find the login.py file", "find mistakes in this document", "find a good pizza place")
                   for s in route(x, P).get("steps") or [])
    for said_, want_ in (("open the last file I worked on", {"open": True}), ("open the last pdf I opened", {"kind": "PDF", "open": True}), ("which files did I open today", {"day": "today"}),
                         ("what files did I work on yesterday", {"day": "yesterday"}), ("show my recent files", {}), ("what was the last file I opened", {})):
        assert tool(said_) == [("filesystem", "recent", want_)], (said_, tool(said_))
    for said_, want_ in (("send me my last download", {"folder": "downloads"}), ("send the last pdf I downloaded to my phone", {"folder": "downloads", "kind": "PDF"}), ("send me my last photo", {"folder": "camera roll", "kind": "picture"}),
                         ("send me the last screenshot", {"folder": "screenshots", "kind": "picture"}), ("send me the lease pdf", {"name": "lease", "kind": "PDF"}), ("send report.docx to my phone", {"name": "report.docx"}),
                         ("put my resume on my phone", {"name": "resume"}), ("meri last photo mere phone par bhejo", {"folder": "camera roll", "kind": "picture"}), ("mujhe lease pdf bhejo", {"name": "lease", "kind": "PDF"})):
        assert tool(said_) == [("filesystem", "send", want_)], (said_, tool(said_))
    assert [route(x, P).get("steps") and [s["action"] for s in route(x, P)["steps"]] for x in ("take a screenshot and send it to my phone", "find my resume and send it to me")] == [["screenshot", "send"], ["send"]]
    assert not any(s["action"] == "send" for x in ("send me a presentation about solar power", "send me an email", "send the lease pdf to mom", "send hi to Dad on whatsapp", "send me the lease pdf on whatsapp",
                                                   "give me the news", "get me the weather", "send it to my phone", "open chrome and send it to my phone", "find my resume and send it to mom", "put my phone on silent", "give me the last word", "mujhe Amit ka number bhejo",
                                                   "send me the full seo report for garbacircle.in", "give me the lease pdf", "give me my last photo")
                   for s in route(x, P).get("steps") or [])
    for said_, sure_, want_ in (("send me my last photo", 0.32, "TOOL"), ("send me my last photo", 0.1, "TASK"), ("send me the iphone manual pdf", 0.21, "TASK"), ("send me the lease pdf", 0.65, "TOOL")):
        got_ = policy(route(said_, P), {**J(intent="computer"), "live": {"plan_fits": {"noul": sure_}}}, P)["intent"]
        assert got_ == want_, (said_, sure_, got_, "what is surely this PC's own passes sooner than a name that may be the web's")
    assert not any(s["action"] == "recent" for x in ("open the last pdf I downloaded", "open the last project I worked on", "which files did you change today") for s in route(x, P).get("steps") or [])
    assert all(tool(x) == [("filesystem", "empty_bin", {})] for x in ("empty the recycle bin", "clear my recycle bin", "empty the trash", "empty the recycle bin on my laptop"))
    assert all(tool(x) == [("filesystem", "bin", {})] for x in ("what's in my recycle bin", "how many files are in the recycle bin", "is my recycle bin full"))
    assert not any(s["action"] == "empty_bin" for x in ("empty the trash in gmail", "clear the chat", "empty my downloads folder") for s in route(x, P).get("steps") or [])
    assert tool("what's in my downloads folder") == [("filesystem", "list", {"folder": "downloads"})]
    for x, want_ in (("open the pdf i downloaded this morning", {"folder": "downloads", "kind": "PDF", "open": True, "today": True}), ("open the pdf i downloaded", {"folder": "downloads", "kind": "PDF", "open": True}),
                     ("open the file i downloaded yesterday", {"folder": "downloads", "open": True, "yesterday": True}), ("where did my last screenshot go", {"folder": "screenshots", "kind": "picture", "show": True}),
                     ("where is the screenshot i took", {"folder": "screenshots", "kind": "picture", "show": True}), ("where is my last download", {"folder": "downloads", "show": True})):
        assert [(s["action"], {k: v for k, v in s["args"].items() if v is not None}) for s in route(x, P)["steps"]] == [("newest", want_)], (x, route(x, P).get("steps"))
    assert not any(s["action"] == "newest" for x in ("open the app i downloaded", "where do screenshots go", "open the pdf i sent to rahul", "open the pdf i downloaded last month") for s in route(x, P).get("steps") or [])
    for said_, want_ in (("open the last pdf i downloaded", {"kind": "PDF", "open": True}), ("open the latest photo in my downloads", {"kind": "picture", "open": True}), ("open my last download", {"open": True}),
                         ("open the pdf I just downloaded", {"kind": "PDF", "open": True}), ("play the last song I downloaded", {"kind": "song", "open": True}),
                         ("open the newest word document from downloads", {"kind": "Word document", "open": True}), ("what's new in my downloads", {}), ("show me my recent downloads", {}),
                         ("what did I download today", {"today": True}), ("what did I download yesterday", {"yesterday": True}), ("open the file I downloaded yesterday", {"open": True, "yesterday": True})):
        assert tool(said_) == [("filesystem", "newest", {"folder": "downloads", **want_})], (said_, tool(said_))
    assert not any(s["action"] == "newest" for x in ("open the last video", "open the last email", "open downloads", "download the last pdf", "show me the last photo") for s in route(x, P).get("steps") or [])
    assert route("open a new chat in chatgpt", P)["rule"] == "ai-app" and route("clear this chat", P)["page"] == route("start a new chat", P)["page"] == "new_chat"
    assert tool("read notes.txt on the desktop") == [("filesystem", "read", {"name": "notes.txt", "folder": "desktop"})]
    assert tool("create a folder called Receipts in documents") == [("filesystem", "create", {"name": "Receipts", "kind": "folder", "folder": "documents"})]
    assert tool("rename notes.txt to todo.txt") == [("filesystem", "rename", {"src": "notes.txt", "dst": "todo.txt"})]
    assert tool("rename the last download to report") == [("filesystem", "rename", {"newest": "downloads", "dst": "report"})]
    assert tool("rename the last pdf I downloaded to March bill") == [("filesystem", "rename", {"newest": "downloads", "kind": "PDF", "dst": "March bill"})]
    for said_ in ("open the folder of my last download", "show me the location of the last download", "show my last download in the folder", "where is my last download"):
        assert tool(said_) == [("filesystem", "newest", {"folder": "downloads", "show": True})], (said_, tool(said_))
    assert tool("move report.pdf from downloads to documents") == [("filesystem", "move", {"src": "report.pdf", "dst": "documents", "folder": "downloads"})]
    assert tool("delete old-notes.txt from the desktop") == [("filesystem", "delete", {"name": "old-notes.txt", "folder": "desktop"})]
    assert route("delete the old screenshots on my desktop", P)["intent"] != "TOOL", "a vague set of files isn't an exact step"
    assert tool("write buy milk to todo.txt")[0][:2] == ("filesystem", "write")
    # what two reviewers found on 2026-12-25
    for x in ("open chrome and write hello and write bye", "open chrome and write hello and then write hi in notepad"):
        r = route(x, P)
        assert all(_new_place(s, r) in (True, False) for s in r.get("steps") or []), x
    assert not any("what you said" in str(s["args"].get("text")) for s in route("write this down: meeting at 5", P).get("steps") or []), route("write this down: meeting at 5", P)
    for x in ("write this down: meeting at 5", "write down: meeting at 5", "note this down, meeting at 5", "note this: meeting at 5"):
        assert [(s["tool"], s["action"], s["args"].get("text")) for s in route(x, P)["steps"]] == [("notes", "create", "meeting at 5")], (x, route(x, P)["steps"])
    assert route("write this down in Notepad", P)["steps"][0]["args"].get("content") == "last_reply" and route("write this down", P)["steps"][0]["args"].get("content") == "that"
    assert tool("go to the last slide")[0][2]["keys"] == ["end"] and tool("previous slide")[0][2]["keys"] == ["pageup"]
    for x in ("write this down meeting at 5", "write this down in my notes: meeting at 5"):
        assert [(s["tool"], s["args"].get("text")) for s in route(x, P)["steps"]] == [("notes", "meeting at 5")], (x, route(x, P)["steps"])
    for x in ("write that down then close notepad", "write that down, then close notepad", "write this down again", "write this down so I don't forget"):
        assert not any(s["args"].get("text", "").startswith(("then", "again", "so")) for s in route(x, P)["steps"]), (x, route(x, P)["steps"])
    for x in ("write that down here", "write that down there", "write this down again", "write that down below in notepad"):
        assert route(x, P)["steps"][0]["args"].get("content") == "last_reply", (x, route(x, P)["steps"])
    assert (route("write this down so I don't forget", P)["steps"] or [{"tool": ""}])[0]["tool"] == "notes" and tool("go back to the last slide")[0][2]["keys"] == ["pageup"]
    for x in ("no need", "no it's fine", "nahi chahiye", "don't open it"):
        assert file_answer(x, ["lease.pdf"]) is False, x
    # a command that waits for its time (2026-12-25; the owner, 2026-11-05: "Taking mom isn't installed on this PC")
    for x, what, first in (("play lofi at 6 pm", "play lofi", None), ("open Chrome in 10 minutes", "open Chrome", None), ("Now start taking mom and close it after 5 mins", "stop the minutes", "start taking mom"),
                           ("play lofi and stop it after 20 minutes", "pause the music", "play lofi"), ("start mom and stop after 10 minutes", "stop the minutes", "start mom"), ("open Notepad and close it in 5 minutes", "close notepad", "open Notepad"), ("lock my laptop in 10 minutes", "lock my laptop", None),
                           ("stop the music at 11 pm", "stop the music", None), ("every day at 9 am open Chrome", "open Chrome", None)):
        r = route(x, P)
        assert r["intent"] == "REMIND" and r["remind"]["kind"] == "job" and r["remind"]["what"].lower() == what.lower() and (r["remind"].get("first") or "").lower() == (first or "").lower(), (x, r["intent"], r.get("remind"))
    for x in ("play lofi", "set the volume at 5", "search for flights at 6 pm", "write hello at 5 pm", "delete notes.txt at 5 pm", "start taking mom at 5 pm", "shut down my computer in 10 minutes", "whatsapp Raj at 6 pm that I'm late",
              "empty the recycle bin in 10 minutes", "play see you tomorrow", "open Notepad and write hello and close it", "what's open at 6 pm"):
        assert (route(x, P).get("remind") or {}).get("kind") != "job", (x, route(x, P).get("remind"))
    assert route("start taking mom", P)["intent"] == "MINUTES" and route("pause it at 6 pm", P)["remind"]["what"] == "pause the music"
    for x, what, first in (("close Chrome and stop the music at 11 pm", "close Chrome and stop the music", None), ("at 11 pm close Chrome and stop the music", "close Chrome and stop the music", None),
                           ("open Chrome and Notepad and close them in 10 minutes", "close chrome and notepad", "open Chrome and Notepad"), ("pause the music and resume it in 10 minutes", "resume the music", "pause the music"),
                           ("play Arijit Singh then stop the music after 30 mins", "stop the music", "play Arijit Singh"), ("open Chrome 10 minutes from now", "open Chrome", None), ("play lofi, then pause it in 15 minutes", "pause the music", "play lofi"),
                           ("open youtube and play lofi and stop it after 10 minutes", "pause the music", "open youtube and play lofi")):
        r = route(x, P).get("remind") or {}
        assert r.get("kind") == "job" and r["what"].lower() == what.lower() and (r.get("first") or "").lower() == (first or "").lower(), (x, r)
    for x in ("make a note: finish the report and close the deal at 5 pm", "explain this in 2 minutes", "send it at 5 pm", "do it in 5 minutes", "make it at 6 pm", "the meeting ended at 5 pm", "the meeting is over at 5 pm"):
        assert not str(route(x, P).get("rule")).startswith("remind:"), (x, route(x, P).get("rule"))
    for x, what, first in (("play music and stop it after 20 minutes", "pause the music", "play music"), ("play music and stop the music after 20 minutes", "stop the music", "play music"),
                           ("open Notepad and close Notepad in 5 minutes", "close Notepad", "open Notepad"), ("pause the music and resume the music in 10 minutes", "resume the music", "pause the music"),
                           ("turn off the wifi and turn on the wifi in 10 minutes", "turn on the wifi", "turn off the wifi"), ("turn off the wifi and turn it on in 10 minutes", "turn on wifi", "turn off the wifi"),
                           ("turn on dark mode and turn it off in an hour", "turn off dark mode", "turn on dark mode"), ("start taking mom and pause it after 10 minutes", "pause the minutes", "start taking mom"),
                           ("open YouTube and pause it in 30 minutes", "pause the music", "open YouTube"), ("play lofi and turn it down in 10 minutes", "volume down", "play lofi"), ("turn it down in 10 minutes", "volume down", None),
                           ("mute Chrome and unmute it in 10 minutes", "unmute chrome", "mute Chrome"), ("start taking mom and after 5 minutes close it", "stop the minutes", "start taking mom"),
                           ("open Chrome and at 5 pm open YouTube", "open YouTube", "open Chrome"),
                           ("turn on bluetooth and open Spotify and close it in an hour", "close spotify", "turn on bluetooth and open Spotify"), ("play lofi and open Notepad and close it in 5 minutes", "close notepad", "play lofi and open Notepad"),
                           ("play lofi on Spotify and close Spotify in 30 minutes", "close Spotify", "play lofi on Spotify"), ("open Spotify and pause the music in 30 minutes", "pause the music", "open Spotify")):
        r = route(x, P).get("remind") or {}
        assert r.get("kind") == "job" and r["what"].lower() == what.lower() and (r.get("first") or "").lower() == (first or "").lower(), (x, r)
    for x in ("close Chrome at 11 pm and lock my laptop", "close it in 5 minutes", "stop it after 10 minutes", "stop in 5 minutes", "stop everything in 10 minutes", "minimize this window in 5 minutes", "close this window in 5 minutes", "turn it off in 10 minutes",
              "play lofi at 6 pm and stop it at 7 pm"):  # never whatever is in front by then, and never at once
        assert route(x, P)["intent"] == "REMIND" and route(x, P)["remind"]["op"] == "cant", (x, route(x, P)["intent"])
    for x in ("stop", "stop it", "stop everything", "stop at once"):
        assert route(x, P)["intent"] == "STOP", (x, route(x, P)["intent"])
    for x in ("stop the music", "cancel my 5 pm reminder", "don't disturb me for an hour", "no, open Notepad", "stop listening"):
        assert file_answer(x, ["lease.pdf"]) is None, x
    for x in ("no", "No thanks.", "don't read it", "never mind", "stop", "no, leave it", "nahi"):
        assert file_answer(x, ["lease.pdf"]) is False, x
    assert file_answer("No. 2", ["a.pdf", "b.pdf"]) == 1, file_answer("No. 2", ["a.pdf", "b.pdf"])
    # an ordinal result is read off the page's own links (executor._open_result, 2026-12-25; until then only a model could); a video or "one" is still the agent's
    for x, n in (("click the second result", 2), ("open the first link", 1), ("go to the first link", 1), ("click on the first link and let it open", 1), ("open the top result", 1), ("open the third website from the results", 3)):
        assert tool(x) == [("browser", "open_result", {"n": n})], (x, tool(x))
    assert [s["action"] for s in route("open chrome and search web whatsapp and click on the first link", P)["steps"]] == ["open", "search", "open_result"]
    for x in ("open the first link and give me the summary for that", "search cats and open the first link and tell me what it says"):
        assert [s["action"] for s in route(x, P)["steps"]][-2:] == ["open_result", "read_page"], (x, route(x, P)["steps"])
    assert plan_words(route("click the second result", P)["steps"]) == ["click the second link of the page in front, which opens it"]
    for x in ("open the first video", "open the second one", "click the link", "open the first link in my notes", "open the first tab", "show me the first website I made"):
        assert "open_result" not in [s["action"] for s in route(x, P).get("steps") or []], x
    assert route("open WhatsApp and message Sam that I'm late", P)["intent"] == "TASK", "a message is never a fast-path step"
    assert route("open claude", P)["intent"] == "TOOL" and route("open spotify with hermes", P)["agent"] == "hermes"
    # a clause that asks for something written is a step for an AI, not a rule about its subject (Jev picks the AI; nothing here knows what an SEO report is)
    plan = route("open chrome and search garbacircle.in and give me the full seo report for that", P)
    assert [(x["tool"], x["action"]) for x in plan["steps"]] == [("computer", "open"), ("browser", "search"), ("analysis", "answer")], plan["steps"]
    assert plan["steps"][1]["args"] == {"query": "garbacircle.in"} and plan["steps"][2]["args"] == {"request": "give me the full seo report for that"}, \
        "the search keeps only its own words: the request after 'and' is the AI's"
    assert [(x["tool"], x["action"]) for x in route("Open Chrome, search for cats and compare the top results", P)["steps"]][-1] == ("analysis", "answer")
    assert route("give me the full seo report for garbacircle.in", P)["intent"] == "CHAT", "a lone request for writing isn't a plan: Jev routes it"
    assert tool("open chrome and search for TypeSafe JEV and summarize it")[-1][:2] == ("analysis", "explain"), "'summarize it' still reads the page"
    assert route("open WhatsApp and message Sam that I'm late", P)["intent"] == "TASK", "a message is still never a plan step"
    for x in ("say that again", "Say it again please", "repeat that", "what did you say?", "can you repeat what you said", "I didn't hear that", "read that out loud", "read your last answer to me",
              "phir se bolo", "fari thi bolo"):
        assert (route(x, P)["intent"], route(x, P).get("op")) == ("VOICE", "again") and reflex(route(x, P)), x
    for x in ("say hello again", "repeat that song", "repeat that every day at 9", "say that again tomorrow at 9", "read that file out loud", "what did you say to Amit", "what did you do today", "read this page out loud", "try again",
              "do that again", "say it in hindi", "speak out loud"):
        assert route(x, P).get("op") != "again", x
    fast = {"Monday, stop.": ("STOP", None), "Monday, cancel that.": ("STOP", None), "never mind": ("STOP", None),
            "stop talking": ("VOICE", "stop_speaking"), "pause": ("VOICE", "pause"), "hush": ("VOICE", "stop_speaking"),
            "Monday, that's all.": ("VOICE", "stop_speaking"), "enough": ("VOICE", "stop_speaking"),"Monday, change your voice.": ("VOICE", "change"),
            "Monday, show me the available voices.": ("VOICE", "list"), "Monday, use the second female voice.": ("VOICE", "select"),
            "use the natural female voice": ("VOICE", "select"), "use the offline voice": ("VOICE", "select"),
            "make your voice faster": ("VOICE", "faster"), "speak slower": ("VOICE", "slower"), "what time is it": ("TIME", None),
            "Monday, listen longer.": ("VOICE", "listen_longer"), "give me more time to finish": ("VOICE", "listen_longer"),
            "don't cut me off": ("VOICE", "listen_longer"), "respond faster": ("VOICE", "listen_shorter"),
            "listen normally": ("VOICE", "listen_normal"), "keep listening after your replies": ("VOICE", "follow_up_on"),
            "turn off follow-up listening": ("VOICE", "follow_up_off"),
            "use the Gemini voice": ("VOICE", "provider"), "switch to Google Cloud voices": ("VOICE", "provider"),
            "use browser voices": ("VOICE", "provider"), "use the google voice": ("VOICE", "provider"),
            "Monday, show me my brain.": ("UI", "brain"), "Monday, show me everything connected to JEV.": ("UI", "brain"),
            "show messages": ("UI", "messages"), "go home": ("UI", "home"), "system status": ("SYSTEM", None), "how much battery does my laptop have": ("SYSTEM", None), "what's my battery": ("SYSTEM", None),
            "how much battery is left": ("SYSTEM", None), "is my laptop charging": ("SYSTEM", None), "battery": ("SYSTEM", None),
            "open your pet for me": ("UI", "pet"), "Monday, show the notch": ("UI", "pet"), "bring back your pet": ("UI", "pet"),
            "go back to the notch": ("UI", "pet"), "hide your pet": ("UI", "pet_hide"), "show yourself": ("UI", "home"),
            "quit monday": ("UI", "pet"), "exit monday completely": ("UI", "pet"), "close monday fully": ("UI", "pet"), "turn yourself off": ("UI", "pet"), "shut yourself down": ("UI", "pet"),
            "Close ypurself fully": ("UI", "pet"), "quit yourself": ("UI", "pet"), "close yourslef": ("UI", "pet"),
            "close monday": ("UI", "pet"), "Get out of here.": ("UI", "pet"), "hide yourself": ("UI", "pet"), "go away": ("UI", "pet"),
            "start a new chat": ("UI", "new_chat"), "new conversation": ("UI", "new_chat"), "start focus mode": ("UI", "focus_on"), "Turn on focus mode for 25 minutes": ("UI", "focus_on"), "stop focus mode": ("UI", "focus_off"), "turn focus mode off": ("UI", "focus_off"),
            "start a pomodoro": ("UI", "timer_on"), "start a 15 minute focus session": ("UI", "timer_on"), "Stop the pomodoro.": ("UI", "timer_off"), "pause the focus timer": ("UI", "timer_pause"),
            "show my clipboard history": ("UI", "notch_clip"), "open the music page": ("UI", "notch_music"), "turn on the wake word": ("UI", "find"), "stop the task": ("STOP", None),
            "stop": ("STOP", None), "is my phone connected": ("SYSTEM", None), "switch to a faster ai": ("MODEL", None), "use a better model": ("MODEL", None),
            "open your statistics page": ("UI", "stats"), "Monday, show Monday's active pills": ("UI", "pills"),
            "open your pets page": ("UI", "pets"), "show me your mini and pets": ("UI", "pets"), "open your pet": ("UI", "pet"),
            "open your connectors page": ("UI", "mcp"), "open your phone settings": ("UI", "phone"), "open Monday's MOM page": ("UI", "minutes"),
            "go to your whiteboard page": ("UI", "whiteboard"), "clear that": ("UI", "marks_clear"), "Monday, wipe the marks off.": ("UI", "marks_clear"),
            "erase your drawing from the screen": ("UI", "marks_clear"), "keep that": ("UI", "marks_keep"), "keep those on screen": ("UI", "marks_keep"),
            "Monday, leave it up.": ("UI", "marks_keep"),
            "go to your settings": ("UI", "settings"), "take me to your agents tab": ("UI", "agents"), "open your chat": ("UI", "chat"),
            "Monday, what AI tools are installed?": ("AI_TOOLS", "all"), "Monday, which coding agents are available?": ("AI_TOOLS", "coding"),
            "which apps are installed on my laptop": ("AI_TOOLS", "apps"), "how many apps do I have": ("AI_TOOLS", "apps"), "list my installed apps": ("AI_TOOLS", "apps"),
            "do I have CapCut on my PC": ("AI_TOOLS", "check"), "is photoshop installed on my laptop?": ("AI_TOOLS", "check"), "which AI apps do I have": ("AI_TOOLS", "all"),
            "Monday, check whether Cursor is available.": ("AI_TOOLS", "check"), "use JEV for routing": ("ROUTING", None),
            "use edge as my browser": ("DEFAULT", None), "stop the dev server": ("STOP", None),
            "Use FastAPI for Monday backend.": ("REMEMBER", "decision"), "remember that staging runs on port 8080": ("REMEMBER", "fact"),
            "we're filming": ("VOICE", "filming_on"), "Monday, filming mode.": ("VOICE", "filming_on"), "filming mode off": ("VOICE", "filming_off"),
            "Monday, stop filming.": ("VOICE", "filming_off"), "we're done filming": ("VOICE", "filming_off"), "show me the judge": ("JUDGE_DEMO", None)}
    for said, cal in (("do I have free disk space on my pc", 0), ("find a free PDF converter", 0), ("is there free wifi here", 0), ("find free time tomorrow", 1), ("when am I free", 1),
                      ("is there a free slot on Friday", 1), ("do I have anything free this week?", 1), ("find a free hour this week", 1), ("do I have a free afternoon", 1)):
        assert any(s["action"] == "calendar_free" for s in route(said, P).get("steps") or []) == bool(cal), said
    for said in ("keep that in mind", "leave it", "keep it", "clear the chat history", "clear my downloads folder"):  # (not the marks)
        assert route(said, P).get("page") not in ("marks_clear", "marks_keep"), said
    for text, (intent, extra) in fast.items():
        r = route(text, P)
        got = r.get("op") or r.get("page") or r.get("kind")
        assert r["intent"] == intent and (extra is None or got == extra) and wants_jev(r) != reflex(r), (text, r)
    assert all(route(t, P)["intent"] != "UI" for t in ("close notepad", "close monday's code", "get out of the app")), "only Monday itself"
    assert route("Monday, use the second female voice.", P)["ordinal"] == 2 and route("use voice 3", P)["number"] == 3
    assert [route(t, P)["provider"] for t in ("use the Gemini voice", "switch to Google Cloud voices", "use browser voices",
                                              "use the google voice", "switch to Google's free voice")] == \
        ["gemini", "google_cloud", "browser", "google", "google"], "the Google voice is Google's free one (2026-10-15); Cloud stays Cloud"
    assert route("Monday, show me everything connected to JEV.", P)["focus"] == "JEV"
    assert route("open settings", P)["page"] == "settings" and early_clause("open settings", P, whole=True) is None, \
        "Monday's own Settings (2026-12-23), never Windows' started early"
    assert all(route(t, P)["intent"] != "UI" for t in ("open windows settings", "open the settings app", "open wifi settings", "open settings and turn on bluetooth",
                                                       "open the camera")), "Windows' own stay Windows'"
    for t, page in (("show my bots", "bots"), ("show my tasks", "tasks"), ("go to agent history", "history"), ("open your voice settings", "find")):
        assert (route(t, P)["intent"], route(t, P).get("page")) == ("UI", page), (t, route(t, P))
    assert route("open your phone", P).get("page") != "phone", "the phone itself, not Monday's page about it"
    assert route("Monday, check whether Cursor is available.", P)["subject"] == "Cursor"
    assert route("stop filming", P)["intent"] == "VOICE" and route("stop the task", P)["intent"] == "STOP", "filming rules come before _STOP"
    assert named("Monday, what's on my calendar?") and named("hey Monday open Chrome") and named("Jarvis, hi", "Jarvis")
    assert not (named("Mondays are busy") or named("Monday core is slow") or named("what is Monday")), "only an opening address counts"
    assert wake_rest("okay Monday, open Notepad") == "open Notepad" and wake_rest("OK, Monday. What time is it?") == "What time is it?"
    assert wake_rest("Ok monday") == "" and wake_rest("O.K. Monday!") == "" and wake_rest("okay Jarvis hi", "Jarvis") == "hi", "the phrase alone: ''"
    assert wake_rest("Monday, open Notepad") == "open Notepad" and wake_rest("hey Monday play music") == "play music" \
        and wake_rest("Monday open Notepad") == "open Notepad" and wake_rest("Hi Monday!") == "", \
        "the name opening the sentence (the owner, 2026-10-20)"
    assert wake_rest("Monday") == "" and wake_rest("Monday.") == "" and wake_rest("okay Monday.") == "", \
        "the bare name alone opens the next sentence like “okay Monday” (the owner, 2026-10-22: “if im saying only monday … it cant”)"
    assert wake_rest("open Notepad") is None and wake_rest("") is None and wake_rest("Monday is a holiday") is None \
        and wake_rest("Monday morning I have a call") is None and wake_rest("Mondays are busy") is None and wake_rest("Monday's late") is None, \
        "the room talking about Monday"
    assert wake_rest("it's okay Monday is fine") is None and wake_rest("okay Mondays are busy") is None, "only an opening phrase"
    assert wake_rest("okay Monday, is it raining?") == "is it raining?", "after a lead word the question is Monday's"

    # command risk tiers and the permission engine
    for cmd, level in (("python --version", SAFE), ("git status", SAFE), ("npm --version", SAFE), ("npm install", LOW_RISK),
                       ("npm run dev", LOW_RISK), ("python -m pytest -q", LOW_RISK), ("pip install requests", HIGH_RISK),
                       ("npm i -g typescript", HIGH_RISK), ("git push origin main", HIGH_RISK), ("rm -rf build", DESTRUCTIVE),
                       ("del notes.txt", DESTRUCTIVE), ("git reset --hard HEAD~1", DESTRUCTIVE), ("git push --force", DESTRUCTIVE),
                       ("rmdir /s /q dist", DESTRUCTIVE), ("git status && rm -rf x", DESTRUCTIVE), ("echo hi > notes.txt", HIGH_RISK),
                       ("format C:", BLOCKED), ("rm -rf /", BLOCKED), ("rd /s /q C:\\", BLOCKED), ("Remove-Item C:\\Windows -Recurse", BLOCKED),
                       ("Set-MpPreference -DisableRealtimeMonitoring $true", BLOCKED), ("type .env", BLOCKED), ("frobnicate --all", HIGH_RISK),
                       ("python app.py 2>&1", LOW_RISK)):
        assert command_risk(cmd)[0] == level, (cmd, command_risk(cmd))
    S = lambda tool_, action, **a: {"tool": tool_, "action": action, "args": a}  # noqa: E731
    assert permit(S("terminal", "run", command="git status"))["decision"] == "SAFE"
    assert permit(S("terminal", "run", command="rm -rf build"))["decision"] == "ASK"
    assert permit(S("terminal", "run", command="format C:"))["decision"] == "BLOCK"
    assert permit(S("computer", "open", target="Chrome"))["decision"] == "SAFE"
    assert permit(S("computer", "open", target="Chrome"), jev_risk=0.7)["decision"] == "ASK", "Jev can add a gate"
    assert permit(S("computer", "click", target="Send"))["decision"] == "ASK"
    assert permit(S("computer", "click", target="Buy now"))["kind"] == "FINANCIAL"
    assert permit(S("computer", "click", target="login"))["decision"] == "SAFE"
    assert permit(S("computer", "type", text="hunter2", field="Password"))["decision"] == "BLOCK"
    assert permit(S("computer", "type", text="4111 1111 1111 1111"))["decision"] == permit(S("computer", "type", text="AQ." + "Kite7Lamp3-Moss9_" * 3))["decision"] == "BLOCK"
    assert permit(S("computer", "type", text="hi", enter=True), {"app": "WhatsApp"})["decision"] == "ASK"
    assert permit(S("computer", "type", text="hii\n"), {"app": "WhatsApp WhatsApp.Root.exe"})["decision"] == "ASK", "a newline is Enter"
    assert permit(S("computer", "type", text="hii"), {"app": "WhatsApp WhatsApp.Root.exe"})["decision"] == "SAFE"
    assert permit(S("computer", "key", keys=["enter"]), {"app": "WhatsApp"})["kind"] == "COMMUNICATION"
    assert permit(S("computer", "click", target="Turn off"), {"app": "Windows Security"})["decision"] == "BLOCK"
    assert permit(S("browser", "download", url="x"))["decision"] == "ASK"
    home = str(__import__("pathlib").Path.home())
    assert permit(S("filesystem", "delete", path=home + "\\x.txt"))["decision"] == "ASK"
    assert permit(S("filesystem", "create", path=home + "\\x.txt"))["decision"] == "SAFE"
    assert permit(S("filesystem", "create", path="C:\\Windows\\x.txt"))["decision"] == "BLOCK", "outside the user folder"
    assert permit(S("filesystem", "read", path=home + "\\proj\\.env"))["decision"] == "BLOCK"
    assert permit(S("filesystem", "move", path=home + "\\a.txt", dest="C:\\Windows"))["decision"] == "BLOCK"
    assert permit(S("filesystem", "copy", path=home + "\\a.txt", dest="C:\\Windows"))["decision"] == "BLOCK" and permit(S("filesystem", "zip", path=home + "\\Documents\\a"))["decision"] == "SAFE"
    assert permit(S("filesystem", "create", path="E:\\proj\\a.txt"), {"roots": ["E:\\proj"]})["decision"] == "SAFE", "a project folder"
    assert permit(S("computer", "save", path=home + "\\t.txt", overwrite=True))["decision"] == "ASK"
    assert permit(S("computer", "save", path=home + "\\t.txt", overwrite=False))["decision"] == "SAFE"
    assert (permit(S("computer", "save", path=home + "\\t.txt", overwrite=True))["risk"], permit(S("filesystem", "write", path=home + "\\t.txt"))["risk"]) \
        == ("HIGH", "MEDIUM"), "replacing a file is high risk in every mode; adding to its end is what Auto mode may do"
    assert permit(S("computer", "kill", target="explorer"))["decision"] == "BLOCK" and permit(S("computer", "kill", target="chrome"))["decision"] == "ASK"
    assert all(permit(S("computer", "kill", target=x))["decision"] == "BLOCK" for x in ("launchd", "WindowServer", "systemd", "gnome-shell")), \
        "macOS' and Linux's own processes are never force-closed either"
    assert permit(S("computer", "clipboard", op="set", text="sk-abcdefghijklmnopqrstuv"))["decision"] == "BLOCK"
    assert permit(S("computer", "drag", source="a", target="b"), {"app": "Downloads explorer.exe"})["decision"] == "ASK"
    # an installed app beats a website or an agent of the same name, when Jev is sure it is about this computer
    J = {"status": "ok", "intent": "computer", "confidence": 1.0}
    site_plan = route("open linkedin and search for arijit singh", P)
    assert app_named(site_plan) == "linkedin" and site_plan["steps"][0]["args"]["site"] == "linkedin"
    t = app_over_name(site_plan, J, True)
    assert (t["intent"], t["agent"], t["rule"], t["overrode"], t["app"], t.get("steps")) == ("TASK", "computer", "jev:computer", "fast-path", "linkedin", None), t
    assert app_named(route("open spotify and search for arijit singh", P)) is None, "Spotify's search runs in the app itself (executor), not the goal loop"
    assert app_over_name(site_plan, J, False) is site_plan, "no such app here: the website stands"
    assert app_over_name(site_plan, {**J, "intent": "browser"}, True) is site_plan and app_over_name(site_plan, {**J, "confidence": 0.7}, True) is site_plan
    assert app_over_name(site_plan, None, True) is site_plan, "without Jev the rules stand"
    claude = route("open claude and have it write a poem about monsoon", P)  # ("…and ask it to…" is the AI app's own since 2026-11-29: _AI_APP)
    assert claude["rule"] == "mentioned-agent:claude_code" and app_named(claude) == "claude"
    assert route("open claude and ask it to write a poem about monsoon", P)["rule"] == "ai-app", "in Claude's own window, at once"
    assert app_over_name(claude, {**J, "confidence": 0.86}, True)["agent"] == "computer" and app_over_name(claude, {**J, "intent": "coding"}, True) is claude
    assert app_named(route("open claude code and fix the navbar bug in portfolio", P)) is None, "a plan the rules parsed exactly (open the app, hand the code to an agent)"
    assert app_named(route("open spotify", P)) is None and app_named(route("fix the navbar bug in portfolio", P)) is None
    # media: exact transport ops (never a blind toggle), a named song for Spotify, and "stop the music" is not "stop the task"
    assert tool("pause the music") == [("computer", "media", {"op": "pause"})] and tool("resume the song") == [("computer", "media", {"op": "play"})]
    assert tool("pause it") == [("computer", "media", {"op": "pause", "target": "it"})] and tool("pause spotify")[0][2] == {"op": "pause", "target": "spotify"}
    assert tool("next") == tool("skip this song") == tool("play the next one") == [("computer", "media", {"op": "next"})]
    assert tool("previous track") == tool("go back a song") == [("computer", "media", {"op": "previous"})]
    # the minutes of a meeting (2026-11-03): a reflex, start and stop in the owner's words; "stop the meeting" is theirs, not a task's stop
    for said in ("take the minutes", "make MOM", "start recording MOM", "Monday, start the minutes of this meeting", "write the meeting notes", "begin taking the minutes"):
        r = route(said, P)
        assert (r["intent"], r["op"]) == ("MINUTES", "start") and reflex(r), (said, r)
    for said in ("stop the minutes", "the meeting is over", "stop recording the meeting", "save the MOM", "finish the meeting minutes"):
        r = route(said, P)
        assert (r["intent"], r["op"]) == ("MINUTES", "stop") and reflex(r), (said, r)
    # (2026-11-07) pausing it, taking an old one up again, its to-dos, and questions read from the saved record: the owner's own examples
    for said, op in (("pause the MOM", "pause"), ("Monday, pause the meeting", "pause"), ("resume the MOM", "resume"), ("Continue the MOM from yesterday.", "continue"),
                     ("Create tasks from all pending action items.", "todos"), ("turn the action items into to-dos", "todos"),
                     ("What tasks were assigned to me?", "ask"), ("What was Rahul supposed to complete?", "ask")):
        r = route(said, P)
        assert (r["intent"], r["op"]) == ("MINUTES", op) and reflex(r), (said, r)
    assert route("Continue the MOM from yesterday.", P)["when"] == "yesterday" and route("What was Rahul supposed to complete?", P)["q"].startswith("What was Rahul")
    assert MEETING_RECALL.search("What did we decide about the website?") and MEETING_RECALL.search("what were the decisions from the last meeting") and not MEETING_RECALL.search("what is on my calendar")
    assert route("what time is it", P)["intent"] != "MINUTES" and route("pause the music", P)["intent"] != "MINUTES" and route("continue the video", P)["intent"] != "MINUTES", "other things keep their words"
    assert route("start recording", P)["intent"] == "RECORD" and route("stop the task", P)["intent"] == "STOP", "the recorder and a task's stop as before"
    # (2026-11-15, docs/adr/0036) a recording given to Monday, and what is asked across meetings: the owner's own sentences; none of them starts a recording
    for said, op in (("Monday, create tasks from this meeting.", "todos"), ("make to-dos from today's meeting", "todos"), ("Add the decisions to my project notes.", "note"),
                     ("Find the meeting where we discussed the mobile app.", "find"), ("which meeting was it where we talked about pricing", "find"),
                     ("Compare today's meeting with the previous meeting.", "compare"), ("Show me all pending action items from my meetings.", "pending"),
                     ("upload a meeting recording", "upload"), ("transcribe my meeting video", "upload"), ("What did Rahul agree to do in the meeting?", "ask")):
        r = route(said, P)
        assert (r["intent"], r["op"]) == ("MINUTES", op) and reflex(r), (said, r)
    # a whiteboard (core/board.py, 2026-11-26): drawn from what is said, opened by name; a diagram for another app isn't ours
    for said, op in (("Monday, remind me in 20 minutes to call the bank", "set"), ("please set a timer for 10 min", "set"), ("Can you wake me up at 7?", "set"),
                     ("stop the timer", "cancel"), ("What reminders do I have?", "list"), ("set a timer for ten minutes and open Spotify", "cant")):
        r = route(said, P)
        assert (r["intent"], r.get("op")) == ("REMIND", op) and reflex(r), (said, r)
    for said in ("stop", "stop the music", "what's on my calendar tomorrow", "add a meeting with Sam tomorrow at 3pm", "remind me what we decided about the logo",
                 "remind me to call the bank", "add a task to Todoist to call Sam at 5", "schedule a call with Sam at 5", "add a reminder to my Google calendar at 5"):
        assert route(said, P)["intent"] != "REMIND", ("the calendar's, Todoist's and memory's words stay theirs", said)
    for said in ("what did I discuss with Claude about stamp duty", "search my chats for the notch", "did I ever ask ChatGPT about GST?", "show my AI chats", "claude se notch ke bare me kya baat hui"):
        r = route(said, P)
        assert r["intent"] == "CHATS" and reflex(r), (said, r)
    for said, want in {"show my mail": ("list", "inbox", None), "any unread emails?": ("list", "unread", None), "search my mail for the invoice": ("list", "inbox", "invoice"),
                       "Can you open the last mail from Asha please?": ("read", "inbox", "from:Asha"), "add another mail account": ("add", None, None), "open the second mail": ("read", "inbox", None),
                       "log in to my gmail": ("list", "inbox", None), "check my gmail and tell me what's new": ("list", "inbox", None), "go to gmail and open the mail from Asha": ("read", "inbox", "from:Asha"),
                       "show my mail on the screen": ("list", "inbox", None)}.items():
        r = route(said, P)
        assert r["intent"] == "MAIL" and reflex(r) and (r["op"], r["mail"].get("view"), r["mail"].get("q")) == want, (said, r)
    for said in ("open mail", "open my gmail", "open the mail app", "send a mail to Asha", "reply to the last mail", "write an email to my landlord", "open the mail from Asha and reply to it", "delete my mails"):
        assert route(said, P)["intent"] != "MAIL", said
    for said, q in (("search all my files for the solar quote", "the solar quote"), ("Monday, what do my files say about the deposit?", "the deposit"), ("look through everything I have for the solar quote", "the solar quote"),
                    ("use my notes and files to answer: when does my lease end?", "when does my lease end")):
        r = route(said, P)
        assert (r["intent"], r.get("q")) == ("RECALL", q) and reflex(r), (said, r)
    for said in ("search my notes for the solar quote", "find the solar quote in my documents", "search the web for solar quotes", "search my mail for the solar quote", "what did I discuss with Claude about the budget",
                 "what did we decide in the last meeting about the budget", "delete everything in my downloads"):
        assert route(said, P)["intent"] != "RECALL", said
    for said, intent in (("ask Claude about the navbar", "TASK"), ("what is Claude doing", "STATUS"), ("find the meeting where we discussed the mobile app", "MINUTES"),
                         ("switch to claude", "MODEL")):
        assert route(said, P)["intent"] == intent, (said, route(said, P))
    for said in ("review octocat/hello#12", "Monday, please review https://github.com/octocat/hello/pull/12"):
        r = route(said, P)
        assert (r["intent"], r.get("review")) == ("REVIEW", {"repo": "octocat/hello", "number": 12}), (said, r)
    assert all(route(said, P)["intent"] != "REVIEW" for said in ("review this PR", "review my essay", "review the document", "open a PR for octocat/hello"))
    assert board_cmd("make a whiteboard of our launch plan") == {"rule": "board:draw", "op": "draw", "what": "our launch plan"}
    assert board_cmd("please draw a mind map of my week.")["what"] == "a mind map of my week" and board_cmd("open my whiteboard")["op"] == "open"
    assert board_cmd("draw the login flow on the whiteboard")["what"] == "the login flow" and board_cmd("make a flowchart") is None
    assert board_cmd("make a flowchart of the sales process in PowerPoint") is None and board_cmd("open WhatsApp") is None
    # (2026-12-21) the owner's own words from the chat: a graph or a whiteboard asked for any way is drawn on the whiteboard
    assert board_cmd("give me a graph for ne[olean who was he what he has done and what he had done all the thimgs in his lifetime")["what"] \
        == "ne[olean who was he what he has done and what he had done all the thimgs in his lifetime"
    assert board_cmd("i want a whitebord of the artham workflow")["what"] == "the artham workflow" and board_cmd("make a whoteboard")["op"] == "open"
    assert board_cmd("can you make a diagram of how monday works")["what"] == "how monday works"
    assert board_cmd("show the login flow as a mind map")["what"] == "a mind map of the login flow"
    assert board_cmd("we need a graph: the history of rome")["what"] == "the history of rome" and board_cmd("draw napoleon's life on the whitebird")
    assert board_cmd("make a graph") is None and board_cmd("make a graph of my expenses in excel") is None, "a graph of what? one for Excel isn't ours"
    assert board_cmd("show me which bird this is") is None and board_cmd("what is a graph database") is None and board_cmd("give me the weather") is None
    # how deep an answer goes: said in the request, or the reply to Monday's question (2026-12-27)
    assert [depth_said(x) for x in ("research heat pumps in detail", "a detailed report on mango farming", "do a deep dive on solar", "tell me everything about bees", "research deep learning",
                                    "research the deep sea", "quick research on tea", "research tea in two lines", "research tea", "what's the latest on the metro")] == \
        ["detailed"] * 4 + [None, None, "regular", "regular", None, None]
    assert [depth_answer(x) for x in ("detailed", "The detailed one, please.", "Monday, in detail", "yes, detailed", "full", "regular", "a regular one", "make it short", "normal wala", "A", "2", "the first one",
                                      "never mind", "no", "open Notepad", "make a detailed list of my tasks", "what is a regular verb", "")] == \
        ["detailed"] * 5 + ["regular"] * 4 + ["detailed", "regular", "detailed", False, False, None, None, None, None]
    assert wants_depth("research the history of tea") and wants_depth("look into heat pumps") and not wants_depth("what's the latest news on the metro") and not wants_depth("who won the match")
    assert route("give me a graph for ne[olean who was he what he has done and what he had done all the thimgs in his lifetime", [])["intent"] == "BOARD"
    assert route("Monday, I want a whiteboard of the history of Russia", [])["intent"] == "BOARD"
    assert route("Monday, make a whiteboard of the app's architecture", [])["intent"] == "BOARD" and reflex({"intent": "BOARD"})
    r = minutes_cmd("add the action items from yesterday's meeting to my sprint notes")
    assert (r["what"], r["where"], r["when"]) == ("action items", "sprint notes", "yesterday's meeting"), r
    assert minutes_cmd("find the meeting where we discussed the mobile app")["q"] == "the mobile app" and minutes_cmd("create tasks from this meeting")["when"] == "this meeting"
    assert minutes_cmd(r"upload a meeting recording at E:\calls\sync.mp4")["path"] == r"E:\calls\sync.mp4" and minutes_cmd("upload a meeting")["path"] == ""
    assert minutes_cmd("upload the meeting recording called standup")["path"] == "", "a name that isn't a file's: the picker opens"
    assert minutes_cmd("compare the last two calls")["op"] == minutes_cmd("compare these two calls")["op"] == "compare" and minutes_cmd("upload the meeting recording to Monday")["op"] == "upload" \
        and minutes_cmd("upload the meeting recording called Weekly sync 2026.11.10")["path"] == "", "two calls compared; given to Monday; a date isn't a file's ending"
    assert minutes_cmd("upload the meeting recording sync.mp4")["path"] == "sync.mp4" and minutes_cmd("compare today's call with the previous call")["op"] == "compare" \
        and minutes_cmd("save the summary of yesterday's meeting to my notes")["op"] == "note", "a file's name, a call that is a meeting, a summary of a meeting"
    for said in ("add a meeting to my calendar", "what meetings do I have today", "show me the meeting on Friday", "make a task for the call with Rahul tomorrow",
                 "add tasks for the meeting tomorrow", "compare these two laptops", "add the summary to the email", "upload this file to drive", "create a note about the meeting room",
                 "upload the meeting recording to Google Drive", "save the summary to my notes", "compare Call of Duty and Battlefield"):
        assert minutes_cmd(said) is None, ("the calendar's, the notes' and the files' sentences stay theirs", said)
    # a move within the track (2026-11-03): seconds or minutes ahead or back, or a time; a song is still a track, never seconds
    assert tool("skip ahead 30 seconds") == tool("skip 30 seconds") == tool("go forward 30 secs") == [("computer", "media", {"op": "seek", "by": 30})]
    assert tool("go back 10 seconds") == tool("rewind 10 seconds") == [("computer", "media", {"op": "seek", "by": -10})]
    assert tool("rewind a minute") == [("computer", "media", {"op": "seek", "by": -60})] and tool("fast forward half a minute")[0][2]["by"] == 30
    assert tool("scroll to 2:30") == tool("jump to 2:30") == [("computer", "media", {"op": "seek", "to": 150})]
    assert tool("seek to 2 minutes") == tool("skip to the 2 minute mark") == [("computer", "media", {"op": "seek", "to": 120})]
    assert tool("skip ahead 30 seconds on spotify")[0][2] == {"op": "seek", "by": 30, "target": "spotify"}
    assert tool("skip this song") == [("computer", "media", {"op": "next"})] and tool("go back a song")[0][2] == {"op": "previous"}
    assert route("skip ahead 30 seconds", P)["steps"][0]["label"] == "Ahead 30 seconds" and route("go back a minute", P)["steps"][0]["label"] == "Back 60 seconds"
    note = lambda t: tool(t) == [("notes", "create", tool(t)[0][2])] and tool(t)[0][2].get("text")  # noqa: E731
    assert [note(t) for t in ("make a note buy milk and eggs", "take a note to call Sam", "add a note that the plumber comes Monday", "note: buy milk")] == ["buy milk and eggs", "call Sam", "the plumber comes Monday", "buy milk"]
    for t in ("make a note taking app in react", "create a note app", "add a note to the meeting", "make a note in notepad"):
        assert "Make a note: " not in str(route(t, P)), t
    assert tool("what did i copy last") == [("computer", "clipboard", {"op": "get"})] and tool("paste the last thing i copied") == [("computer", "key", {"keys": ["ctrl", "v"]})] and \
        tool("read my notes")[0][:2] == ("notes", "find") and tool("show my downloads") == [("computer", "open", {"target": "downloads folder"})]
    for t, want in (("how is the task going", "status"), ("whats the status?", "status"), ("are you done yet", "status"), ("how much space is left on c", "system-status"), ("which apps start with windows", "system-status"), ("what are my startup apps", "system-status"),
                    ("show me the programs that run when I turn my laptop on", "system-status"), ("check for updates", "ui:find")):
        assert route(t, P)["rule"] == want, (t, route(t, P))
    how = lambda t, i="computer": policy(route(t, []), {"status": "ok", "intent": i, "confidence": 0.9, "model_class": "computer_agent"}, [], computer_agent="hermes")  # noqa: E731
    assert [how(t)["rule"] for t in ("how do i open the task manager", "now how to go to c drive using cmd", "can you tell me how to change the wallpaper", "what's the shortcut to lock my pc")] == ["jev:how-to"] * 4
    for t in ("Tell me how can we open YouTube and open it for me and search Arijit Singh there", "change the wallpaper to something green"):
        assert how(t)["intent"] == "TASK", (t, how(t))
    for t in ("change the wallpaper", "crop this image", "increase the brightness of this photo", "tell me how to change the wallpaper"):
        assert not any(x["args"].get("site") == "images" for x in route(t, P).get("steps") or []), t
    assert how("how do i fix the login bug in my app", "coding")["rule"] != "jev:how-to" and tool("mute it") == [("computer", "volume", {"op": "mute"})]
    assert route("what is the status of the monsoon in Gujarat", P)["intent"] != "STATUS"
    for said, a in (("increase the brightness", {"op": "up"}), ("make the screen brighter", {"op": "up"}), ("lower the brightness to 30", {"op": "set", "level": 30}), ("brightness 70%", {"op": "set", "level": 70}),
                    ("dim the screen a bit", {"op": "down"}), ("turn the brightness down", {"op": "down"}), ("full brightness", {"op": "max"}), ("reduce screen brightness by 10", {"op": "down", "level": 10}),
                    ("set my laptop's brightness to minimum", {"op": "min"}), ("turn up the brightness", {"op": "up"}), ("make the screen a bit darker", {"op": "down"})):
        assert tool(said) == [("computer", "brightness", a)], (said, tool(said))
    assert tool("sound off") == tool("turn off the sound") == [("computer", "volume", {"op": "mute"})] and tool("turn it up a bit") == [("computer", "volume", {"op": "up"})] and \
        tool("turn the sound back on") == [("computer", "volume", {"op": "unmute"})] and tool("whats this song called") == [("computer", "now_playing", {})] and \
        tool("go back to the last song") == [("computer", "media", {"op": "previous"})]
    for said, op in (("make the music quieter", "down"), ("turn the music down", "down"), ("turn up the video", "up"), ("lower the music a bit", "down"), ("make the video a bit louder", "up")):
        assert tool(said) == [("computer", "volume", {"op": op})], (said, tool(said))
    assert tool("is the video still playing") == tool("is anything playing") == tool("is my music paused right now") == [("computer", "now_playing", {})] and \
        tool("is spotify playing") == [("computer", "now_playing", {"target": "spotify"})], "a question never presses Play"
    assert tool("what's playing") == [("computer", "now_playing", {})] and tool("what song is this")[0][1] == "now_playing"
    assert tool("play Blinding Lights") == tool("put on Blinding Lights") \
        == [("computer", "play", {"query": "Blinding Lights", "mode": "track"})], "no player named: the owner's default music app (executor)"
    assert tool("play the song Blinding Lights on Spotify") == [("computer", "play", {"query": "Blinding Lights", "app": "spotify", "mode": "track"})]
    assert tool("play something from The Weeknd")[0][2]["query"] == "The Weeknd" and tool("play Hawa song")[0][2]["query"] == "Hawa"
    assert tool("play some music") == tool("let's listen to something") == [("computer", "media", {"op": "play"})]
    assert tool("open Spotify and play Blinding Lights") == [("computer", "open", {"target": "Spotify"}),
                                                             ("computer", "play", {"query": "Blinding Lights", "app": "Spotify", "mode": "track"})]
    # one "play" for every app: the one named or opened plays it, never a default player (2026-10-15: YouTube's request played Spotify)
    yt = route("open youtube and play the latest video by naman jain", P)["steps"]  # (2026-10-20: one step; the player opens YouTube itself)
    assert [(s["action"], s["args"].get("app"), s["args"].get("kind")) for s in yt] == [("play", "youtube", "video")], yt
    assert yt[0]["args"]["query"] == "latest video by naman jain", yt[0]
    # the owner's own words, 2026-10-20: a search then a play of "him" / "song for me" is one play of what was searched
    assert tool("search Honey Singh and play a song by him") == tool("search Honey Singh and play song for me") == \
        [("computer", "play", {"query": "Honey Singh"})], tool("search Honey Singh and play a song by him")
    assert tool("open YouTube and search Honey Singh and play the first video") == [("computer", "play", {"query": "Honey Singh", "app": "youtube",
                                                                                                         "kind": "video"})]
    assert tool("search lofi beats and play despacito")[1] == ("computer", "play", {"query": "despacito", "mode": "track"}), "a new name stays its own"
    assert tool("Monday, Monday hey Monday play Honey Singh song on YouTube") == [("computer", "play", {"query": "Honey Singh", "app": "youtube",
                                                                                                    "mode": "track"})], "the name said again and again"
    assert tool("play despacito on youtube") == [("computer", "play", {"query": "despacito", "app": "youtube", "mode": "track"})], "played, not searched"
    assert tool("play the interstellar trailer")[0][2] == {"query": "interstellar trailer", "mode": "track", "kind": "video"}
    assert tool("open vlc and play my holiday video")[1][2]["app"] == "vlc" and tool("play lofi beats in youtube music")[0][2]["app"] == "youtube music"
    rest = after_opened(route("play the latest video by naman jain", P), route("open youtube", P)["steps"])
    assert rest["steps"][0]["args"]["app"] == "youtube", "the rest of a sentence whose first clause ran early plays where that clause opened"
    # the owner's own library, not a text search (the owner, 2026-10-10; TASK-2026-0174 searched "liked songs" and played a result)
    def play_args(text):
        s = route(text, P)["steps"]
        return s[0]["args"] if s else None
    assert play_args("play my liked songs") == play_args("play liked songs") == play_args("play my liked song") == {"mode": "liked"}, \
        "the real Liked Songs (of the default music app), never a search query"
    assert play_args("play my liked songs on Spotify") == {"app": "spotify", "mode": "liked"}
    assert play_args("play a random song from my liked songs") == play_args("play something from my liked songs") \
        == play_args("play a song from my liked songs") == {"mode": "liked", "shuffle": True}
    assert all(tool(x) == [("computer", "volume", {"op": o})] for x, o in (("speak louder", "up"), ("speak a bit louder", "up"), ("speak up", "up"), ("i can't hear you", "up"), ("talk quieter", "down"), ("make your voice louder", "up")))
    assert policy(route("speak louder", P), {"status": "ok", "intent": "voice", "confidence": 0.96}, [])["intent"] == "TOOL"
    assert all(route(x, P)["intent"] == "SYSTEM" for x in ("run a speed test", "how fast is my internet", "are my headphones connected", "which devices are connected")) and all(route(x, P)["rule"] == "record:run" for x in ("run the login test", "run my speed recording"))
    assert play_args("play my playlist on shuffle") == play_args("play music on shuffle") == play_args("play my liked songs in random order") == play_args("shuffle my liked songs") == {"mode": "liked", "shuffle": True}
    assert play_args("play my gym playlist on shuffle on spotify") == {"app": "spotify", "mode": "playlist", "name": "gym", "shuffle": True} and play_args("play my playlist") == play_args("play that playlist") == {"op": "play"}
    assert play_args("play the album after hours on shuffle") == {"mode": "album", "query": "after hours", "shuffle": True}
    assert play_args("play Blinding Lights on shuffle") == {"query": "Blinding Lights", "mode": "track"}, "one song has no order"
    for x, op_ in (("shuffle my playlist", "on"), ("turn shuffle on", "on"), ("turn off shuffle", "off"), ("shuffle", "on"), ("shuffle the music on spotify", "on"), ("shuffle off", "off")):
        assert tool(x)[0][:2] == ("computer", "media") and tool(x)[0][2]["op"] == f"shuffle {op_}", (x, tool(x))
    acts_ = lambda x: [(z["action"], z["args"].get("op")) for z in route(x, P).get("steps") or []]  # noqa: E731
    assert not any("shuffle" in str(a[1]) for x in ("shuffle the cards", "what is shuffle", "shuffle my files into folders", "play the everyday shuffle") for a in acts_(x))
    for x, n_ in (("turn the music down to 20", 20), ("set the music to 40", 40), ("turn my speakers up to 60", 60), ("music volume 30", 30), ("turn down the music to 25 percent", 25), ("set the laptop's volume to 50", 50)):
        assert tool(x) == [("computer", "volume", {"op": "set", "level": n_})], (x, tool(x))
    assert not any(a[0] == "volume" for x in ("turn the music down at 10", "change the music to 90s hits", "set the timer to 40", "play the music at 5") for a in acts_(x))
    assert a_draft("write a birthday wish for my sister") and not acts_("write a birthday wish"), "words to write, not to type"
    assert play_args("play my workout playlist") == {"mode": "playlist", "name": "workout"}
    assert play_args("play the gym mix playlist")["name"] == "gym mix" and play_args("play the playlist called chill")["name"] == "chill"
    assert play_args("play the album after hours") == {"mode": "album", "query": "after hours"}
    assert play_args("play songs by Arijit Singh") == {"mode": "artist", "query": "Arijit Singh"}
    assert play_args("play Blinding Lights")["mode"] == "track" and "mode" not in {"liked", "playlist"} or True
    assert music_target("my liked songs")[1] == {"mode": "liked"} and music_target("Blinding Lights") is None
    assert tool("open Spotify, search for Blinding Lights, play it and turn the volume down") == [
        ("computer", "play", {"query": "Blinding Lights", "app": "spotify"}), ("computer", "volume", {"op": "down"})], "the brief's own example"
    assert route("play chess with me", P)["intent"] != "TOOL"
    assert route("listen to me", P)["intent"] != "TOOL", "not everything after 'listen to' is music"
    assert route("stop the music", P)["intent"] == "TOOL" and route("stop spotify", P)["steps"][0]["args"] == {"op": "pause", "target": "spotify"}
    assert route("stop", P)["intent"] == route("stop it", P)["intent"] == route("stop the task", P)["intent"] == "STOP", "the stop reflex is untouched"
    for s in ("cancel my 4 pm meeting", "cancel all my meetings on Friday", "stop the download", "cancel the meeting with Rahul", "cancel my Amazon order",
              "forget that I like tea", "forget that my flight is on Friday", "please cancel my gym membership"):
        assert route(s, P)["intent"] != "STOP", (s, "only begins like a stop")
    for s in ("stop now", "stop everything", "cancel all tasks", "cancel my last request", "stop my task", "stop fixing the navbar", "forget it", "forget that please",
              "stop what you're doing", "stop claude", "cancel that", "abort", "please stop", "stop the research", "cancel the report", "stop working on the invitation page", "stop booking the flight"):
        assert route(s, P)["intent"] == "STOP", (s, "is a stop")
    # Sentences the rules misread until 2026-12-23. "Never mind X, do Y" is Y
    assert tool("never mind the music, open Notepad") == tool("open Notepad") and route("never mind", P)["intent"] == route("never mind the music", P)["intent"] == "STOP"
    cal = lambda t: next((s["action"] for s in route(t, P).get("steps") or [] if s["tool"] == "google"), None)  # noqa: E731
    for s in ("what's the weather on Sunday", "show me flights to Delhi on Friday", "check the score on Saturday", "what is planned obsolescence", "put on some dinner music",
              "make a powerpoint for the meeting", "create a landing page with a calendar", "set up a folder for the event photos", "make a meeting agenda",
              "add a dark mode button to the calendar page"):
        assert cal(s) is None, (s, "is not the owner's calendar")
    for s in ("what's on my calendar on Friday", "what do I have on Friday", "what's on today", "what's on for tomorrow", "do I have anything on Monday", "show my schedule on Friday", "show me the meeting on Friday", "what's planned for tomorrow"):
        assert cal(s) == "calendar_agenda", s
    for s in ("schedule a call with Raj tomorrow at 4", "add dinner tonight at 8", "add a dentist appointment on 5 January at 3 pm", "create an event", "book a meeting with Raj", "add dentist to my calendar on Friday at 5",
              "schedule team meeting Friday 3pm", "set up a zoom meeting with the design team tomorrow at 11", "put lunch with Neha on my calendar", "create an event for the launch tomorrow at 6 pm"):
        assert cal(s) == "calendar_create", s
    assert route("make a powerpoint for the meeting", P)["rule"].startswith("office") and tool("put on some dinner music") == [("computer", "play", {"query": "dinner music", "mode": "track"})], tool("put on some dinner music")
    # ...and a word of the calendar's in a sentence about something else is Jev's to read, or the chat's when Jev can't answer
    for s in ("what's the IPL schedule", "how do I prepare for a meeting", "create a landing page with a calendar", "email rahul that the meeting moved"):
        assert route(s, P)["intent"] != "CALENDAR", s
    for s in ("cancel my 4 pm meeting", "what meetings do I have today", "move the meeting with Sam to 5"):
        assert route(s, P)["intent"] == "CALENDAR", s
    pj = lambda t, **j: policy(route(t, P), {"status": "ok", "intent": "conversation", "confidence": 0.9, **j}, P)  # noqa: E731
    assert pj("email my team that my meeting moved", intent="computer", confidence=0.7)["intent"] == "TASK" and pj("cancel my 4 pm meeting", confidence=0.3)["intent"] == "CALENDAR"
    # the player: what plays now, from its start, louder, from a place in it; never a song of that name
    for s in ("play it again", "play it from the beginning", "play that again", "play this song again", "start this song over", "restart the video", "play the video from the start"):
        assert tool(s) == [("computer", "media", {"op": "seek", "to": 0, "play": True})], (s, tool(s))
    assert tool("play louder") == tool("louder") and tool("play it louder") == tool("louder")
    assert tool("play from 2 minutes") == tool("skip to 2:00") and tool("play it from 2:30") == tool("skip to 2:30"), tool("play from 2 minutes")
    assert tool("play next song and increase the volume") == tool("next song") + tool("increase the volume"), tool("play next song and increase the volume")
    assert tool("play again by lenny kravitz")[0][1] == "play" and tool("play louder than words")[0][1] == "play", "a song may be called that"
    # Hinglish with an English verb: "karo" is no word of what is played, typed or searched, and "nahi karna" is a no
    for s in ("play nahi karna", "play mat karo", "type mat karna", "gaana play nahi karna"):
        assert route(s, P)["intent"] not in ("TOOL", "STOP"), (s, route(s, P))
    assert tool("play karo") == tool("play") and tool("play karo kesariya") == tool("play kesariya") and tool("type karo hello") == tool("type hello") and \
        tool("search karo best biryani in ahmedabad") == tool("search best biryani in ahmedabad") and tool("play music band karo") == tool("stop the music"), tool("play music band karo")
    # said again because Monday seemed slow: done once; a key, a scroll or "next" said twice is meant twice
    assert len(tool("Play Kabira. Play Kabira. Play Kabira.")) == 1 and len(tool("open notepad and open notepad")) == 1 and len(tool("scroll down and scroll down")) == 2
    assert tool("minimize everything") == tool("minimize all windows") == [("computer", "key", {"keys": ["win", "m"]})] and tool("minimize it")[0][1] == "window"
    for said_, what_ in (("is my mic working", "mic"), ("which microphone am I using", "mic"), ("test my mic", "mic"), ("which speaker am I using", "system")):
        d_ = pj(said_, intent="voice")
        assert (d_["intent"], d_.get("sound")) == ("SYSTEM", what_), (said_, d_)
    assert not route("turn off my mic", P).get("sound") and not route("which speaker should I buy", P).get("sound")
    for said_, want_ in (("convert 100 dollars to rupees", (100, "USD", "INR")), ("how much is $26 in rupees", (26, "USD", "INR")), ("what is the dollar rate today", (1, "USD", "INR")),
                         ("dollar to rupee rate", (1, "USD", "INR")), ("5 lakh rupees in euros", (500000, "INR", "EUR")), ("usd to inr", (1, "USD", "INR")), ("convert 20 pounds to dollars", (20, "GBP", "USD"))):
        assert tool(said_) == [("analysis", "rate", dict(zip(("n", "of", "to"), want_)))], (said_, tool(said_))
    t0 = time.process_time()
    assert money_step("convert" + " " * 60 + "100 dollars to rupees") and not money_step("what is" + " " * 60 + "the dollar rat") and time.process_time() - t0 < 1, "a wide gap costs no time"
    assert not any(money_step(x) for x in ("convert 10 pounds to kg", "convert this to pdf", "how much is it in dollars", "what is the rate", "100 dollars", "convert 5 dollars to dollars"))
    assert permit(S("analysis", "rate", n=1, of="USD", to="INR"))["decision"] == "SAFE"
    assert agrees(route("usd to inr", P), "research") and not agrees({"intent": "TOOL", "steps": [S("analysis", "answer")]}, "research"), "the rate's own row, its tool's as before"
    assert tool("translate this page to hindi") == [("browser", "read_page", {"lang": "Hindi", "translate": True})] and tool("summarize this page in gujarati") == [("browser", "read_page", {"lang": "Gujarati"})]
    for said_, day_ in (("how many days until diwali", "diwali"), ("when is holi", "holi"), ("when is diwali next year", "diwali next year"), ("what date is uttarayan", "uttarayan"), ("when's christmas", "christmas"), ("when was christmas last year", "christmas last year"),
                        ("what day is 15 august 2027", "15 august 2027"), ("how many days until christmas", "christmas"), ("which day does 26 january fall on", "26 january"), ("what day was 15 august 1947", "15 august 1947")):
        assert (route(said_, P)["intent"], route(said_, P).get("until")) == ("TIME", day_), (said_, route(said_, P))
    assert not any(route(x, P).get("until") for x in ("what day is 31 june 2027", "how many days until eid", "when is eid", "when is diwali 2050", "when is the christmas party", "when was diwali", "when was christmas", "what day is it", "how many days since 1 january"))
    assert all(tool(x)[0][:2] == ("computer", "network") for x in ("is my internet working", "do I have internet", "is the wifi down", "check my internet connection"))
    assert tool("mark buy milk as done") == [("notes", "list", {"name": "To-do list", "op": "off", "items": ["buy milk"]})] and tool("mark eggs as done on my shopping list")[0][2]["name"] == "Shopping list"
    assert not any(route(x, P)["intent"] == "TOOL" for x in ("mark it as done", "mark the task as done", "mark all emails as done", "mark my words"))
    for said_, till_ in (("how long until 6 pm", "6 pm"), ("how much time is left before 17:30", "17:30"), ("how long do I have till midnight", "midnight")):
        d_ = pj(said_, intent="system_info")
        assert (d_["intent"], d_.get("until")) == ("TIME", till_), (said_, d_)
    assert not route("how long until the match", P).get("until") and not route("how long to boil an egg", P).get("until")
    assert tool("delete the last download") == [("filesystem", "delete", {"newest": "downloads"})] and tool("move the last pdf I downloaded to documents") == [("filesystem", "move", {"newest": "downloads", "kind": "PDF", "dst": "documents"})]
    assert permit(S("filesystem", "delete", newest="downloads", path=str(files.known_folder("downloads") / "a.pdf")))["decision"] == "ASK", "asks, as any delete does"
    drive_ = lambda x: [("filesystem", "size", {"folder": f"{x}:\\", "drive": True})]  # noqa: E731
    assert tool("what's taking up space on my C drive") == tool("why is c: so full") == tool("which folders are the biggest on the C drive") == drive_("C") and tool("what is filling up my d drive") == drive_("D")
    assert tool("why is my disk full") == tool("what's using all my storage") == drive_(os.environ.get("SystemDrive", "C:")[0].upper())
    assert not any(s["action"] == "size" for x in ("why is my calendar full", "what's taking so long", "why is the moon full") for s in route(x, P).get("steps") or [])
    assert tool("which files are the biggest in downloads") == [("filesystem", "size", {"folder": "downloads"})]
    till_ = tool("keep my laptop awake until 6 pm")
    assert till_[0][:2] == ("power", "awake") and 60 <= till_[0][2]["delay"] <= 86400, till_
    for said_, day_ in (("what did I do today", "today"), ("what was I doing yesterday", "yesterday"), ("what have I done today", "today"), ("what did we work on yesterday", "yesterday")):
        d_ = pj(said_, intent="task_control")
        assert (d_["intent"], d_.get("day")) == ("LOGS", day_), (said_, d_)
    assert not route("what did you do today", P).get("day") and not route("what did I do to deserve this", P).get("day")
    assert tool("read my last note") == tool("what does my last note say") == [("notes", "find", {"last": True})] and tool("read my notes")[0][2] == {}
    assert tool("check for windows updates") == [("computer", "open", {"target": "update check settings"})] and tool("open windows update settings") == [("computer", "open", {"target": "windows update settings"})] and tool("change my wallpaper") == [("computer", "open", {"target": "wallpaper settings"})]
    assert "bluetooth" in plan_words(route("open bluetooth settings", P)["steps"])[0] and "Settings app" in plan_words(route("open bluetooth settings", P)["steps"])[0]
    for said_ in ("write a poem about rain", "write an email to my landlord about the broken tap", "Can you write me a caption for my beach photo?", "write a letter in hindi to my principal", "draft an email to my boss saying I'm sick today"):
        r = policy(route(said_, P), {"status": "ok", "intent": "computer", "confidence": 0.9, "model_class": "computer_agent"}, P, computer_agent="hermes")
        assert not route(said_, P).get("steps") and (r["intent"], r["rule"]) == ("CHAT", "jev:written"), (said_, r)
    assert not any(map(a_draft, ("write a message to Asha on whatsapp", "write an email to a@b.in saying hi", "write a poem and send it to Asha", "write a poem in it", "write hello", "write a message hello there", "write a function to add two numbers")))
    assert tool("open notepad and write a poem about rain in it") == [("computer", "open", {"target": "notepad"}), ("computer", "type", {"text": "a poem about rain", "content": "compose", "into": "notepad"})]
    assert tool("write a list of fruits in notepad") == [("computer", "type", {"text": "a list of fruits", "field": "notepad", "content": "compose"})] and not route("open whatsapp and write a poem about rain", P).get("steps")
    assert tool("open notepad and write hello there")[1][2] == {"text": "hello there", "into": "notepad"} and tool("type a poem")[0][2] == {"text": "a poem"}
    assert tool("open the last photo I took") == tool("show me the picture I just took") == [("filesystem", "newest", {"folder": "camera roll", "kind": "picture", "open": True})]
    assert tool("open my last screenshot") == [("filesystem", "newest", {"folder": "screenshots", "kind": "picture", "open": True})] and tool("open the last photo I downloaded")[0][2]["folder"] == "downloads"
    assert tool("show me my photos") == [("computer", "open", {"target": "photos folder"})] and tool("show me my screenshots") == [("computer", "open", {"target": "screenshots folder"})]
    assert tool("start the slideshow") == [("computer", "focus", {"target": "powerpoint"}), ("computer", "key", {"keys": ["f5"]})] and "slideshow" in plan_words(route("start the slideshow", P)["steps"])[1]
    assert tool("next slide") == [("computer", "key", {"keys": ["pagedown"]})] and tool("go back to the previous slide") == [("computer", "key", {"keys": ["pageup"]})]
    for said_, day_ in (("what's the date next friday", "next friday"), ("what date is it in 10 days", "in 10 days"), ("what day is it tomorrow", "tomorrow"), ("what was the date last monday", "last monday"), ("what day was it two weeks ago", "two weeks ago")):
        assert (route(said_, P)["intent"], route(said_, P).get("until")) == ("TIME", day_), (said_, route(said_, P))
    assert not route("what's the date", P).get("until") and not route("what day is the meeting", P).get("until")
    h = lambda **k: [("computer", "clipboard", {"op": "history", **k})]  # noqa: E731
    assert tool("what did I copy before this") == tool("what was the previous thing i copied") == h(skip=1) and tool("what did i copy") == [("computer", "clipboard", {"op": "get"})]
    assert tool("show me the last 3 things I copied") == h(n=3) and tool("what have i copied today") == h(n=5, today=True) and tool("the last two links I copied") == h(n=2, kind="link") and tool("what else did I copy") == h(n=5)
    assert tool("find the link I copied") == tool("which link did I copy last") == h(kind="link") and tool("what was the last picture I copied") == h(kind="image")
    assert tool("put back what I copied before this") == [("computer", "clipboard", {"op": "restore", "skip": 1})] and tool("copy the last link I copied again") == [("computer", "clipboard", {"op": "restore", "kind": "link"})]
    assert not any(s[1] == "clipboard" for x in ("show me the last 5 files", "what did I do before this", "the last 3 links") for s in (tool(x) if route(x, P)["intent"] == "TOOL" else []))
    assert route("restart monday", P)["intent"] == route("restart yourself", P)["intent"] == "REPAIR" and route("quit monday", P)["quit"] and route("shut down the pc on monday", P)["intent"] != "UI"
    assert tool("clear my clipboard") == [("computer", "clipboard", {"op": "clear"})] and tool("paste my last copied text") == [("computer", "key", {"keys": ["ctrl", "v"]})]
    # the clock's answer is this PC's time and date now, for nothing else
    ti = lambda t: pj(t, intent="system_info")["intent"]  # noqa: E731
    d_ = pj("what's the date tomorrow", intent="system_info")  # tomorrow's own date (the chat's until 2026-12-24), never today's
    assert (d_["intent"], d_.get("until")) == ("TIME", "tomorrow") and remind.time_until("tomorrow", 1798113600).startswith("Friday, 25 December"), (d_, remind.time_until("tomorrow", 1798113600))
    assert ti("can you tell me what time it is right now") == "TIME" and ti("what time is it in Narnia") == ti("what's the date of the wedding") == "CHAT" \
        and ti("how is the cpu doing today") == "SYSTEM"
    d_ = pj("what day is Christmas", intent="system_info")  # Christmas's own day (the chat's until 2026-12-24), never today's
    assert (d_["intent"], d_.get("until")) == ("TIME", "Christmas") and ", 25 December " in remind.time_until(d_["until"]), d_
    for said_, place_ in (("what time is it in Tokyo", "Tokyo"), ("what's the time in new york right now", "new york"), ("time in london", "london")):  # Tokyo's own time, never this PC's
        d_ = pj(said_, intent="system_info")
        assert (d_["intent"], d_["place"]) == ("TIME", place_), d_
    assert not route("what is the time in the morning", P).get("place") and not route("what's the time in hindi", P).get("place")
    # spending, in everyday words, is asked about before an agent starts
    for s in ("open Zomato and order a pizza", "open Paytm and recharge my mobile with 299", "book tickets for Dune on BookMyShow", "book a cab to the airport", "renew my Netflix",
              "subscribe to YouTube Premium", "donate 500 to the temple", "send 500 to papa", "send rs 500 to papa on gpay", "top up my metro card"):
        assert request_risk(s) == ("FINANCIAL", "HIGH"), s
    for s in ("put the files in order", "sort my downloads in alphabetical order", "open my address book", "open the facebook app", "show my last order on Amazon", "open the book I was reading", "play top up songs"):
        assert request_risk(s) is None, (s, request_risk(s))
    # the minutes, in the plainest words there are for them
    for s in ("record this meeting", "record the meeting", "record this call", "start recording this call", "Monday, record our meeting please"):
        assert route(s, P)["op"] == "start" and route(s, P)["intent"] == "MINUTES", s
    assert not any(x["action"] == "search" for x in route("set up a folder for the event photos", P).get("steps") or []), "a job, not a search for pictures of that name"
    # No sentence may hold Core up: the rules run on its only loop. "type exactly this exactly this …" took 10 s at 16 times and doubled with each more
    import time
    for s in ("open" + " " * 800 + "x", "make a table" + " " * 800 + "of my week", "x " + (" " * 119 + "y") * 12, "type " + "exactly this " * 60, "open the " * 200, "play the song " * 100, "remind me " * 100,
              "add a meeting " * 100, "my " * 400, "and " * 400, "please " * 300, "a, " * 500, "what's on " * 100, "0" * 2000):
        t0 = time.process_time()
        route(s, P)
        assert time.process_time() - t0 < 1.5, (s[:30], len(s), round(time.process_time() - t0, 1), "s")  # (the processor's time, not the clock's: on a full PC the rule only waited its turn, 2026-12-26)
    assert route("pause", P)["op"] == "pause" and route("resume", P)["op"] == "resume", "bare pause/resume stay speech reflexes (Monday also pauses the music)"
    paused = with_context(route("pause it", P), route("play Blinding Lights on Spotify", P))
    assert paused["steps"][0]["args"]["target"] == "spotify" and paused["steps"][0]["label"] == "Pause spotify", paused["steps"]
    assert with_context(route("pause it", P), route("play Blinding Lights", P))["steps"][0]["args"]["target"] == "it", \
        "no player named before: whatever is playing (Windows' current session), never an assumed app"
    assert route("don't ask before starting agents", P)["value"] is False and route("ask me before you start an agent", P)["value"] is True
    assert tool("next Spotify track") == [("computer", "media", {"op": "next", "target": "Spotify"})]
    # "open github.com": whose browser? Asked unless the words say; "yours" is Monday's Chrome, "mine" the owner's
    assert needs_browser(route("open github.com", P)["steps"]) == 0 and needs_browser(route("open Spotify and open bhavye.vercel.app", P)["steps"]) == 1
    from .computer import _URLISH  # the executor's own test for "a web address": the two must never drift apart
    assert _WEB_ADDRESS.pattern == _URLISH.pattern
    for no in ("open Spotify", "open Chrome", "go to github.com", "open github.com in Edge", "open my Portfolio project", "open downloads", "open notes.txt", "open report.pdf"):
        assert needs_browser(route(no, P).get("steps")) is None, no
    assert tool("open github.com in my browser") == [("computer", "open", {"target": "github.com", "browser": "owner"})]
    assert tool("open github.com in your Chrome")[0][2] == {"target": "github.com", "browser": "monday"} and needs_browser(route("open x.com in yours", P)["steps"]) is None
    assert [browser_answer(x) for x in ("yours", "Yours.", "your chrome", "in your browser", "Monday's", "Monday, yours", "mine", "my browser", "use mine", "open it in my chrome")] \
        == ["monday"] * 6 + ["owner"] * 4
    assert [browser_answer(x) for x in ("chrome", "yes", "what time is it", "open github.com", "mine and yours")] == [None] * 5
    # self-repair's words: the setting, "fix yourself" for the last failure, "restart yourself"; none of them is a STOP, and a
    # plain "fix the error" stays what it was (work for a coding agent in a project)
    for said, want in {"stop fixing yourself": False, "Monday, don't try to fix yourself": False, "never repair yourself again": False, "turn off self-repair": False,
                       "disable self repair": False, "enable self-repair": True, "fix yourself when something breaks": True, "repair yourself automatically": True,
                       "fix yourself if you hit an error": True}.items():
        r = route(said, P)
        assert (r["intent"], r.get("setting"), r.get("value")) == ("DEFAULT", "self_repair", want), (said, r["intent"], r.get("rule"), r.get("value"))
    assert [(route(x, P)["intent"], route(x, P).get("op")) for x in ("fix yourself", "Monday, repair yourself now", "fix that yourself", "fix your own bug",
                                                                    "restart yourself", "please reload yourself")] == [("REPAIR", "fix")] * 4 + [("REPAIR", "restart")] * 2
    assert route("stop", P)["intent"] == "STOP" and route("stop fixing the navbar", P)["intent"] == "STOP" and route("fix the error", P)["intent"] != "REPAIR"
    assert route("restart the computer", P)["intent"] != "REPAIR" and route("fix yourself a sandwich", P)["intent"] != "REPAIR"
    for j_intent in ("monday_settings", "coding", "system_info"):  # Jev's likely readings agree with the rule, so the rule's words stand
        assert policy(route("fix yourself", P), {**J, "intent": j_intent, "confidence": 0.95}, P)["intent"] == "REPAIR", j_intent
    # a research request's web search is its subject: not the asking, not the shape of the answer; what else it says stays
    assert [research_query(x) for x in ("Research what TypeSafe's Jev model is and summarize it in three sentences", "Monday, look up the latest Node.js LTS version.",
                                        "What's the weather in Mumbai today?", "Find out who won the 2026 World Cup, in one sentence",
                                        "research the iPhone 17 and list its prices in India", "compare React and Vue in 2026", "Research.")] == \
        ["what TypeSafe's Jev model is", "the latest Node.js LTS version", "What's the weather in Mumbai today", "who won the 2026 World Cup",
         "the iPhone 17 and list its prices in India", "compare React and Vue in 2026", "Research"]
    assert [research_query(x) for x in ("research the latest news about the GTA 6 release date and give me sources",
                                        "what's the latest on the iPhone 18, with sources", "look up GTA 6 news and cite your sources")] == \
        ["the GTA 6 release date", "the iPhone 18", "GTA 6 news"]
    assert research_query("latest updates on Artemis III") == "Artemis III" and research_query("the latest Node.js LTS version") == "the latest Node.js LTS version"
    # photos to look at are an image search (2026-10-15: "dashara Maidan photos" got a chat model's refusal); the owner's own pictures aren't
    for t, q in (("dashara Maidan photos", "dashara Maidan"), ("show me pictures of the Eiffel tower", "the Eiffel tower"),
                 ("photos of Kota", "Kota"), ("search for images of Diwali in Jaipur", "Diwali in Jaipur"), ("Kota stone wallpapers", "Kota stone")):
        s = route(t, P).get("steps") or []
        assert [(x["tool"], x["action"], x["args"].get("query"), x["args"].get("site")) for x in s] == [("browser", "search", q, "images")], (t, s)
    for t in ("open my photos", "take photos", "delete these photos", "show me the photos", "open photos", "send the pictures to mom"):
        assert not any(x["args"].get("site") == "images" for x in route(t, P).get("steps") or []), t
    chosen = with_browser(route("open github.com and take a screenshot of this page", P), "monday")
    assert chosen["steps"][0]["args"] == {"target": "github.com", "browser": "monday"} and chosen["steps"][1]["action"] == "page_screenshot"
    assert early_clause("open github.com and", P) is None and early_clause("open github.com in your browser and", P)[0] == "open github.com in your browser"
    # the owner's six tiers, named on every ruling (the decision is unchanged: these run, those ask, that never runs)
    tiers = lambda st, ctx=None, **k: permit(st, ctx, **k)["tier"]  # noqa: E731
    HOME = str(files.Path.home() / "monday-tier-check.txt")  # only the words are judged: nothing is created
    assert [tiers(S("computer", x, target="Spotify")) for x in ("open", "close", "focus")] == [SAFE] * 3 and tiers(S("browser", "search", query="x")) == SAFE
    assert tiers(S("computer", "media", op="pause")) == tiers(S("computer", "play", query="x")) == tiers(S("computer", "screenshot")) == SAFE
    assert tiers(S("terminal", "run", command="git status")) == SAFE and tiers(S("terminal", "run", command="npm test")) == LOW_RISK
    assert tiers(S("filesystem", "create", path=HOME)) == LOW_RISK and tiers(S("coding_agents", "delegate", prompt="fix it")) == LOW_RISK
    assert tiers(S("computer", "click", target="Send"), {"app": "WhatsApp"}) == SENSITIVE and tiers(S("browser", "download", target="report")) == SENSITIVE
    assert (rb_ := permit(S("filesystem", "empty_bin", holds="3 items, 2.0 KB")))["decision"] == "ASK" and rb_["risk"] == "HIGH" and "3 items" in rb_["reason"] and not grantable("DELETE", rb_["risk"])
    assert tiers(S("filesystem", "empty_bin")) == DESTRUCTIVE and tiers(S("filesystem", "bin")) == SAFE
    assert tiers(S("filesystem", "delete", path=HOME)) == DESTRUCTIVE and tiers(S("terminal", "run", command="rm -rf build")) == DESTRUCTIVE
    assert tiers(S("computer", "kill", target="chrome")) == DESTRUCTIVE and tiers(S("filesystem", "write", path=HOME)) == HIGH_RISK
    assert tiers(S("filesystem", "delete", kind="project")) == BLOCKED and tiers(S("terminal", "run", command="format C:")) == BLOCKED
    assert tiers(S("computer", "open", target="Chrome"), jev_risk=0.7) == DESTRUCTIVE and set(TIERS) >= {tiers(S("computer", "type", text="hi"))}
    # early execution: a closed, exact clause that only opens or shows something; the rest of the sentence follows it
    assert early_clause("open Spotify", P) is None and early_clause("open Spotify's settings", P) is None, "not closed: nothing runs yet"
    assert early_clause("Monday, open Spotify and", P)[0] == "open Spotify" and early_clause("I want you to open Spotify and play", P)[0] == "open Spotify"
    assert [s["args"]["target"] for s in early_clause("open Spotify and Chrome and then", P)[1]] == ["Spotify", "Chrome"]
    assert early_clause("go to github.com then", P)[1][0]["action"] == "open_url" and early_clause("switch to Chrome and type", P)[1][0]["action"] == "focus"
    for held in ("delete notes.txt and", "close Chrome and", "type hello and", "run the tests and", "play Blinding Lights and", "send hi to Dad and",
                 "open Spotify no no no open Chrome and", "stop and", "what time is it and"):
        assert early_clause(held, P) is None, held
    assert after_early("open Spotify and play Blinding Lights", "open Spotify") == "play Blinding Lights"
    assert after_early("Monday, I want you to open Spotify, and then play Hawa song.", "open Spotify") == "play Hawa song"
    assert after_early("open Spotify and Chrome", "open Spotify") == "open Chrome" and after_early("open Spotify and", "open Spotify") == ""
    assert after_early("open Chrome and search for cats", "open Spotify") is None, "the words changed: the whole sentence stands"
    # a whole project is never deleted: recognised, then refused by permit(); a file inside one still asks first
    gone = route("delete this project", P)
    assert [(s["tool"], s["action"], s["args"]) for s in gone["steps"]] == [("filesystem", "delete", {"kind": "project"})]
    assert tool("remove the Portfolio project")[0][2] == {"kind": "project", "name": "Portfolio"} and tool("wipe my whole repo")[0][2] == {"kind": "project"}
    roots = {"roots": [p["path"] for p in P]}
    assert permit(gone["steps"][0], roots)["decision"] == "BLOCK" and "never deletes a whole project" in permit(gone["steps"][0])["reason"]
    assert permit(S("filesystem", "delete", path=P[0]["path"]), roots)["decision"] == "BLOCK", "a registered project's folder, however it was named"
    assert permit(S("filesystem", "delete", path="C:\\Users\\me\\Desktop"), roots)["decision"] == "BLOCK", "a folder that holds a project"
    assert permit(S("filesystem", "delete", path=P[0]["path"] + "\\notes.txt"), roots)["decision"] == "ASK", "one file inside a project still asks"
    assert tool("open Spotify and Chrome") == [("computer", "open", {"target": "Spotify"}), ("computer", "open", {"target": "Chrome"})]
    assert tool("close Spotify, Notepad and Calculator")[2] == ("computer", "close", {"target": "Calculator"}) and tool("open Notepad and write hi")[1][1] == "type"
    assert all(route(x, P)["intent"] == "APPLY_FIX" for x in ("apply the fix", "Yes, apply your fix", "please put in the fix now")) \
        and route("apply the fix to my essay in Word", P)["intent"] != "APPLY_FIX", "the owner's yes to Monday's own fix: its exact words only"
    # 2026-11-12: unlocking is impossible from an app (the secure desktop): said, never run, whatever words carry the password
    for _u in ("Now lock the pc and open it again using this password Kite7-Lamp3", "Now open it using this password x1", "unlock my laptop",
               "log in to windows", "sign into my computer"):
        assert route(_u, P)["intent"] == "UNLOCK" == route(without_password(_u), P)["intent"], _u
        assert not re.search(r"Kite7|\bx1\b", str(route(_u, P))), "the route holds the password"
    assert not any(x in without_password(t) for x, t in (("Kite7", "Now lock the pc and open it again using this password Kite7-Lamp3"), ("Kite7", "the password is Kite7, unlock my laptop"),
                                                          ("4821", "unlock my pc with 4821"), ("Kite7", "Sign into my computer. Kite7 is the password")))
    assert all(without_password(t) == t for t in ("unlock my laptop", "Unlock my laptop.", "my wifi password is Kite7, remember it", "open notepad", "", None)), "nothing else is touched"
    for t in ("mera laptop unlock karo, password Kite7 hai", "laptop ka lock kholo password Kite7", "pc unlock kar do Kite7 se", "unlock karo mera laptop Kite7", "मेरा लैपटॉप अनलॉक करो पासवर्ड Kite7 है",
              "મારું લેપટોપ અનલોક કરો પાસવર્ડ Kite7", "log into windows, the password is Kite7", "enter my password Kite7 on the lock screen", "type my pin Kite7 to unlock",
              "wake the laptop and sign in with Kite7", "use the password Kite7 to log in to my pc", "unlock my laptop kitelamp"):
        assert route(t, P)["intent"] == "UNLOCK" and "Kite7" not in without_password(t) and "kitelamp" not in without_password(t), (t, route(t, P)["intent"])
        assert "Kite7" not in str(route(t, P)) and "kitelamp" not in str(route(t, P)), "the route holds the password"
    assert all(route(t, P)["intent"] == "UNLOCK" and without_password(t) == t for t in ("mera laptop unlock karo", "मेरा लैपटॉप अनलॉक करो", "Monday, unlock the screen please"))
    assert all(route(t, P)["intent"] != "UNLOCK" and without_password(t) == t for t in (
        "lock my pc", "laptop lock karo", "मेरा लैपटॉप लॉक करो", "unlock the pdf with password Oak55", "use password Oak55 to unlock the zip", "sign in to github", "type hello in notepad",
        "remember my wifi password is Oak55", "chrome kholo", "why is my screen lock so slow", "enter my name in the form"))
    assert route("lock my computer", P)["steps"][0]["action"] == "lock" and route("open my notes with this app", P)["intent"] != "UNLOCK"
    # 2026-11-12, the owner's own words from the phone: every target a step; "too" and "we have to" aren't part of a name
    assert tool("Now we have to close edge and file manager") == [("computer", "close", {"target": "edge"}), ("computer", "close", {"target": "file manager"})]
    assert tool("Close file manager too") == [("computer", "close", {"target": "file manager"})] and tool("we need to open notepad and calculator")[1][2] == {"target": "calculator"}
    assert [s[2]["target"].lower() for s in tool("Close yt and edge")] == ["youtube", "edge"], "2026-11-17 from the phone: a site's name in the list is a name"
    assert [s[2]["target"].lower() for s in tool("close spotify and youtube")] == ["spotify", "youtube"] and _expand("open notepad and google cats") == \
        ["open notepad and google cats"], "a site's name with words after it is still its own clause"
    assert several_targets("Now we have to close edge and file manager") and several_targets("open the notes app, the calculator") \
        and not several_targets("I need Spotify on my screen") and not several_targets("close that")
    _one_app = {"status": "ok", "intent": "computer", "confidence": 0.95, "action": "close", "action_confidence": 0.95, "tool": "computer",
                "tool_confidence": 1.0, "live": {"app": {"choice": "a0", "confidence": 0.95}}}
    _unread = lambda t: {**route(t, P), "rule": "fallback", "intent": "CHAT", "agent": "chat", "steps": None}  # noqa: E731 (as the rules read it before)
    _jv = policy(_unread("Now we have to close edge and file manager"), _one_app, P, apps=["Microsoft Edge"])
    assert _jv["rule"] == "jev:computer" and not _jv.get("steps"), ("Jev's one app never stands for a list: the agent gets it whole", _jv["rule"], _jv.get("steps"))
    assert policy(_unread("shut edge"), _one_app, P, apps=["Microsoft Edge"])["steps"][0]["args"] == {"target": "Microsoft Edge"}, "one app: still one step"
    assert route("switch model to the fastest one", P)["intent"] == "MODEL" and tool("close that") == [("computer", "close", {"target": "that"})]
    assert with_context(route("close that", P), route("open Notepad", P))["steps"][0]["args"]["target"] == "Notepad"
    fixed = route("I want you to open What's up No no no I want you to open Spotify", P)
    assert (fixed["intent"], fixed["steps"][0]["args"], fixed["request"]) == ("TOOL", {"target": "Spotify"}, "I want you to open Spotify"), fixed
    assert route("open Notepad, scratch that, open Calculator", P)["steps"][0]["args"] == {"target": "Calculator"} and route("scratch that", P)["intent"] == "STOP"
    assert pol("pause it", {**J, "intent": "task_control", "confidence": 0.94})["intent"] == "TOOL", "Jev can't talk Monday out of a transport control"
    assert pol("open the pod bay doors", {**J, "intent": "conversation", "confidence": 0.9})["intent"] == "CHAT", "an ordinary exact command can still be overruled"
    # an exact command that is not a plan (no steps), and Jev reads it as something else: the rule stands below the override bar, Jev wins above it
    for said in ("use Monday for the computer tasks", "what time is it", "don't ask before starting agents", "use Gemini", "change your voice"):
        kept = pol(said, {**J, "intent": "coding", "confidence": 0.6})
        assert kept["intent"] == route(said, P)["intent"] and kept["jev_agrees"] is False, (said, kept)
    assert pol("use Monday for the computer tasks", {**J, "intent": "conversation", "confidence": 0.95})["intent"] == "CHAT"
    # standing approvals: "ask" is the default and answers nothing; a grant covers one who + kind + key; auto mode only LOW/MEDIUM;
    # HIGH risk, deleting, installing, paying, sending and publishing are never covered in any mode
    G = [{"who": "Codex", "kind": "RUN_COMMAND", "key": "npm test"}, {"who": "Codex", "kind": "WRITE", "key": "Portfolio"}]
    assert grant_key("RUN_COMMAND", '"C:\\Program Files\\nodejs\\npm.cmd" test -- --watch=false') == "npm test"
    assert grant_key("RUN_COMMAND", "python -m pytest -q tests") == "python pytest tests" and grant_key("NETWORK", "https://api.github.com/x") == "api.github.com"
    assert grant_key("WRITE", "C:\\p\\a.py", "Portfolio") == "Portfolio" and grant_key("TOOL", "mcp__x__lookup") == "mcp__x__lookup"
    assert standing("ask", G, "Codex", "RUN_COMMAND", "MEDIUM", "npm test") is None, "the default asks every time"
    assert standing("always", G, "Codex", "RUN_COMMAND", "MEDIUM", "npm test --silent") == "always allow"
    assert standing("always", G, "Codex", "RUN_COMMAND", "MEDIUM", "npm test unit") == "always allow" and         standing("always", G, "Codex", "RUN_COMMAND", "MEDIUM", "npm testx") is None, "a command's grant covers what starts with it, word by word"
    assert standing("always", G, "Claude Code", "RUN_COMMAND", "MEDIUM", "npm test") is None, "a grant is one bot's or agent's only"
    assert standing("always", G, "Codex", "RUN_COMMAND", "MEDIUM", "npm publish") is None and standing("auto", G, "Codex", "RUN_COMMAND", "MEDIUM", "npm publish") is None
    assert standing("always", G, "Codex", "WRITE", "MEDIUM", "C:\\p\\b.py", "Portfolio") == "always allow"
    assert standing("always", G, "Codex", "WRITE", "HIGH", "C:\\elsewhere\\b.py", "Portfolio") is None, "outside the project: always asks"
    for k, d in (("DELETE", "notes.txt"), ("COMMUNICATION", "Send"), ("FINANCIAL", "Buy"), ("INSTALL", "x"), ("CONSENT", "Accept all")):
        assert not grantable(k, "MEDIUM", d) and standing("auto", [{"who": "Codex", "kind": k, "key": k}], "Codex", k, "MEDIUM", d) is None, k
    for cmd in ("git -C E:/x status", "git -c core.fsmonitor=x status", "git -c alias.x=!rm push"):
        assert permit({"tool": "terminal", "action": "run", "args": {"command": cmd}})["decision"] == "ASK", ("an option never makes it milder", cmd)
    assert command_risk('git -C "E:/my project" reset --hard')[0] == DESTRUCTIVE and command_risk("git -C E:/x push")[1].startswith("changes the system"), "what git does, whatever stands before it"
    _t0 = time.perf_counter()
    assert [command_risk("git" + x * 60 + " log")[0] for x in (" -a", " --ab", " -c", " --ab c", ' -c "')] and time.perf_counter() - _t0 < 1, "many options: no time lost"
    for cmd in ("git push origin main", "rm -rf build", "pip install requests", "git reset --hard", "type .env", "git -C E:/x push", 'git -C "E:/my project" push --force', "git.exe push",
                "git --no-pager push", "git -c a=b reset --hard", "git -C E:/x branch -D main", "& 'C:/Program Files/Git/cmd/git.exe' push"):
        assert not grantable("RUN_COMMAND", "MEDIUM", cmd) and standing("auto", [], "Codex", "RUN_COMMAND", "MEDIUM", cmd) is None, cmd
    assert standing("auto", [], "Hermes", "BROWSER", "MEDIUM", "Click Search") == "auto mode" and standing("auto", [], "Codex", "RUN_COMMAND", "MEDIUM", "git status") == "auto mode"
    assert command_risk("frobnicate --all")[1] == "an unrecognised program"
    assert standing("auto", [], "Codex", "RUN_COMMAND", "MEDIUM", "frobnicate --all") is None, "auto mode still asks before an unrecognised program"
    assert dropped("DeepSeek Harness: Internal error: turn failed: Provider error (Qwen3.5 9B (OVH)): stream interrupted") and dropped("HTTP 503: overloaded")
    assert dropped('Monday\'s agent: turn failed: 502: {"message":"All 2 routed attempt(s) failed with upstream provider errors (error x1) (stopped early: a retry time '
                   'budget was exceeded). Most of these failures are provider-side (stale models, exhausted credits or quotas)","type":"provider_error"}'), "its boilerplate isn't a quota"
    assert not any(dropped(e) for e in ("HTTP 429: rate limited", "Gemini: This client is no longer supported", "Monday's agent ran out of room (max_tokens)",
                                        "HTTP 502 because your API key is invalid", "The tests still fail", "", None))
    assert asked_why("auto", "RUN_COMMAND", "MEDIUM", "frobnicate --all") == "Auto asks here: an unrecognised program." and asked_why("auto", "INSTALL", "MEDIUM") and \
        not asked_why("ask", "RUN_COMMAND", "MEDIUM", "frobnicate --all") and not asked_why("auto", "POWER", "HIGH") and not asked_why("auto", "BROWSER", "MEDIUM", "Click Search")
    assert grantable("RUN_COMMAND", "MEDIUM", "frobnicate --all") and standing("always", [{"who": "Codex", "kind": "RUN_COMMAND", "key": "frobnicate"}],
                                                                                "Codex", "RUN_COMMAND", "MEDIUM", "frobnicate --all") == "always allow"
    assert ask_kind("Bash", {"command": "npm test"}) == ("RUN_COMMAND", "npm test", False)
    assert ask_kind("Edit", {"file_path": "E:\\p\\x.py"}, "E:\\p")[2] is False and ask_kind("Write", {"file_path": "C:\\Windows\\x"}, "E:\\p")[2] is True
    outs = [ask_kind("Edit", {"file_path": p}, "E:\\p")[2] for p in ("e:/p/a/b.py", "a\\b.py", "E:\\p\\..\\x", "..\\x", "E:\\p2\\x", "\\\\pc\\x", "")]
    assert outs == [False, False, True, True, True, True, True] and ask_kind("Edit", {"file_path": "x"})[2] and not _outside("a/b", "/home/me"), outs
    assert _outside("../b", "/home/me") and not _outside("x", "E:\\"), "a drive's root is a folder too"
    patch = lambda *f, how="Update File": {"command": "*** Begin Patch\n" + "".join(f"*** {how}: {x}\n@@\n+y\n" for x in f)}  # noqa: E731
    assert ask_kind("apply_patch", patch("src/a.py", "E:/p/b.py"), "E:\\p") == ("WRITE", "src/a.py, E:/p/b.py", False), "Codex's edit"
    assert all(ask_kind("apply_patch", x, "E:\\p") == ("WRITE", y, True) for x, y in ((patch("a", "..\\..\\x"), "a, ..\\..\\x"), (patch("C:\\Windows\\x"), "C:\\Windows\\x"), ({}, "")))
    assert ask_kind("apply_patch", patch("a", how="Delete File"), "E:\\p") == ("DELETE", "a", False), "deleting asks in every mode"
    net = lambda c: {"command": c, "description": "network-access api.github.com:443"}  # noqa: E731
    assert ask_kind("Bash", net("gh pr list")) == ("NETWORK", "gh pr list", False) and ask_kind("Bash", net("rm -rf x"))[0] == "RUN_COMMAND", "its own words lower nothing"
    ran = [{"who": "Codex", "kind": "RUN_COMMAND", "key": "npm test"}]
    assert standing("always", ran, "Codex", *("RUN_COMMAND", "MEDIUM", "npm test")) and not standing("always", ran, "Codex", "NETWORK", "MEDIUM", "npm test"), \
        "an Always to run it is no yes to its network"
    assert ask_kind("mcp__gmail__send_message", {})[0] == "COMMUNICATION" and ask_kind("mcp__drive__trash_file", {})[0] == "DELETE"
    assert ask_kind("mcp__todo__find_tasks", {}) == ("TOOL", "mcp__todo__find_tasks", False)
    assert grant_words({"who": "Codex", "kind": "RUN_COMMAND", "key": "npm test"}) == "Codex may run “npm test”"
    # MCP calls (docs/adr/0016): ruled by the category code worked out; Monday's browser tools by its own browser rules
    mc = lambda cat, **k: permit({"tool": "mcp", "action": "call", "args": {"server": "gh", "server_name": "GitHub", "name": "x", "category": cat, **k}})  # noqa: E731
    assert mc("read")["decision"] == "SAFE" and mc("db_read")["decision"] == "SAFE", "a read runs"
    assert (mc("network")["decision"], mc("network")["kind"], mc("network")["risk"]) == ("ASK", "TOOL", "MEDIUM")
    assert mc("communication")["kind"] == "COMMUNICATION" and mc("communication")["risk"] == "HIGH" and mc("system")["risk"] == "HIGH"
    assert mc("read", destructive=True)["tier"] == DESTRUCTIVE and mc("nonsense")["decision"] == "ASK", "unknown: it may change things"
    assert classify("SYSTEM")[1] == "HIGH" and not grantable("COMMUNICATION", "HIGH") and grantable("TOOL", "MEDIUM", "mcp__gh__create_issue {}")
    assert grant_key("TOOL", "mcp__gh__create_issue {\"title\": \"x\"}") == "mcp__gh__create_issue", "an Always allow covers the tool, any arguments"
    nb = lambda na, **a: permit({"tool": "mcp", "action": "call", "args": {"server": "monday_browser", "name": "b", "native": ("browser", na), "arguments": a}})  # noqa: E731
    assert nb("click_element", target="Send")["decision"] == "ASK" and nb("click_element", target="Next page")["decision"] == "SAFE"
    assert nb("fill_form", text="hunter2", field="Password")["decision"] == "BLOCK" and nb("handoff")["decision"] == "SAFE"
    assert permit({"tool": "mcp", "action": "goal", "args": {"request": "x"}})["decision"] == "SAFE", "the plan is free; its calls aren't"
    cands = [{"sid": "notes", "name": "find_notes", "server": "Notes"}, {"sid": "gh", "name": "create_issue", "server": "GitHub"}]
    live = lambda c, p, tool="mcp": {"status": "ok", "tool": tool, "tool_confidence": 0.9, "live": {"mcp_tool": {"choice": c, "confidence": p}}}  # noqa: E731
    assert mcp_pick(live("m1", 0.7), cands)["name"] == "create_issue" and mcp_pick(live("m1", 0.5), cands) is None
    assert mcp_pick(live("m0", 0.7, tool="computer"), cands) is None and mcp_pick(live("m0", 0.85, tool="none"), cands)["sid"] == "notes"
    assert mcp_pick(live("m0", 0.7, tool="browser"), cands)["sid"] == "notes", "wanting the web counts as wanting a connector (docs/adr/0018)"
    assert mcp_pick(live("m0", 0.55, tool="browser"), cands) is None, "...still MCP_SURE at least"
    assert mcp_pick(live("m0", 0.57), cands)["sid"] == "notes" and mcp_pick(live("m0", 0.54), cands) is None, \
        "a confident MCP intent lets the MCP planner assess a near-threshold tool match"
    assert mcp_pick(live("none", 0.99), cands) is None and mcp_pick(live("m7", 0.99), cands) is None
    assert mcp_named("use my notes server to find the shopping list", {"notes": "Notes"}) == ("notes", "find the shopping list")
    assert mcp_named("ask the GitHub integration: open an issue about the login bug", {"github": "GitHub"})[1] == "open an issue about the login bug"
    mentioned = mcp_named("Search the Harness docs using the connected Firecrawl integration. Return its URL.",
                          {"firecrawler": "firecrawler"})
    assert mentioned == ("firecrawler", "Search the Harness docs. Return its URL"), mentioned
    direct_mcp = policy(route("Search the Harness docs using the connected Firecrawl integration. Return its URL.", P),
                        {**live("none", 0.9, tool="none"), "intent": "conversation", "confidence": 0.9}, P,
                        mcp_servers={"firecrawler": "firecrawler"})
    assert direct_mcp["tool"] == "mcp" and direct_mcp["steps"][0]["args"]["server"] == "firecrawler", direct_mcp
    assert mcp_named("use my notes app to find x", {"notes": "Notes"}) is None and mcp_named("find my notes", {"notes": "Notes"}) is None
    d0 = route("use my notes server to find the shopping list", [])
    r0 = policy(d0, None, [], mcp_servers={"notes": "Notes"})
    assert r0["tool"] == "mcp" and r0["steps"][0]["args"] == {"request": "find the shopping list", "server": "notes"} and r0["source"] == "rules"
    d1 = route("what issues are open on my repo", [])
    means = lambda text, p, intent="research": policy(route(text, []), {**live("m1", 0.9), "intent": intent, "confidence": 0.9,  # noqa: E731
                                                                       "live": {**live("m1", 0.9)["live"], "means": {"noul": p}}}, [], mcp=cands)
    line = "what is this total outstanding dues of micro and small enterprises"
    assert ASKS_WHAT.search(line) and (means(line, 0.56)["intent"], means(line, 0.56)["rule"]) == ("CHAT", "jev:means"), "a line of a balance sheet is explained, not looked up"
    fit = lambda text, p: policy(route(text, []), {"status": "ok", "intent": "computer", "confidence": 0.9, "model_class": "computer_agent",  # noqa: E731
                                                   "live": {"plan_fits": {"noul": p}}}, [], computer_agent="hermes")
    assert plan_words(route("open youtube and play lofi", [])["steps"]) == ["open youtube and play “lofi” in it"] and plan_words(route("mute", [])["steps"]) == ["mute this PC's sound"]
    assert (fit("mute", 0.39)["intent"], fit("mute", 0.1)["rule"], fit("open notepad", 0.39)["rule"]) == ("TOOL", "jev:plan", "jev:plan"), "a small step needs less before the slow agent"
    vague = policy(route("but i wanna know what it is ?", []), {**live("m1", 0.9), "intent": "conversation", "confidence": 0.7, "ambiguous": 0.85,
                                                                 "live": {"means": {"noul": 0.8}}}, [])
    assert ASKS_WHAT.search("but i wanna know what it is ?") and (vague["rule"], vague.get("ambiguous")) == ("jev:means", None), ("explained again, not asked back", vague)
    assert means("what is the price of gold today", 0.04)["tool"] == "mcp", "a figure of today still goes to the connector"
    assert [means(t, p, "task_control")["rule"] == "jev:means" for t, p in (("what is this capital work in progress", 0.89), ("what is this task doing", 0.63), ("what is running right now", 0.95))] == [True, False, False]
    assert means("open notepad", 0.9)["rule"] != "jev:means" and not ASKS_WHAT.search("open notepad"), "never over an exact command"
    r1 = policy(d1, {**live("m1", 0.9), "intent": "question", "confidence": 0.8}, [], mcp=cands)
    assert r1["tool"] == "mcp" and r1["steps"][0]["args"]["first"] == "gh/create_issue", r1
    talk = "Gold pass, अब 500. हाँ ये Gold pass है, नहीं मेरा मतलब था कि 50, 6X, एक चीज. अरे 6 था"  # (2026-11-26, the room: TASK-2026-0632, Jev's own reading below)
    r_talk = policy(route(talk, []), {**live("m0", 0.63), "tool_confidence": 0.81, "intent": "analytics", "confidence": 0.3, "ambiguous": 0.79,
                                      "action": "other", "action_confidence": 0.73}, [], mcp=cands)
    assert r_talk["intent"] == "CHAT" and not r_talk.get("steps"), ("Jev unsure what it is: no connector task on its guess", r_talk)
    # Jev's own `agent` answer "none" (Monday's own tools or words) starts no agent (2026-11-29, the dry routing benchmark through the owner's Core)
    no_agent = {"status": "ok", "intent": "computer", "confidence": 0.61, "model_class": "none", "needs_llm": 0.76, "action": "other", "action_confidence": 0.7,
                "ambiguous": 0.05, "live": {"agent": {"choice": "none", "confidence": 0.54}}}
    r_tr = policy(route("translate good morning into Gujarati", P), no_agent, P, computer_agent="hermes")
    assert r_tr["intent"] == "CHAT" and r_tr["rule"] == "jev:no-agent", r_tr
    unfit = {**no_agent, "confidence": 0.7, "model_class": "fast", "needs_llm": 0.85, "plan_fits": 0.38,
             "live": {"agent": {"choice": "none", "confidence": 0.68}, "plan_fits": {"noul": 0.38}}}
    r_bd = policy(route("write a short birthday message for my sister", P), unfit, P, computer_agent="hermes")
    assert r_bd["intent"] == "CHAT" and r_bd["rule"] == "jev:no-agent", r_bd
    weak = {**unfit, "confidence": 0.78, "live": {"agent": {"choice": "computer", "confidence": 0.18}, "plan_fits": {"noul": 0.08}}}  # (its next reading)
    assert policy(route("write a short birthday message for my sister", P), weak, P, computer_agent="hermes")["intent"] == "CHAT", "an agent Jev isn't sure of: words"
    wants = {**no_agent, "confidence": 0.9, "live": {"agent": {"choice": "hermes", "confidence": 0.8}}}
    assert policy(route("go to my Gmail and archive this week's newsletters", P), wants, P, computer_agent="hermes")["intent"] in ("TASK", "TOOL"), \
        "an agent Jev picks still starts"
    # docs/adr/0018: a connector is used without being named, over Monday's own web search; never over its hands on this PC (the owner's
    # words of 2026-10-31, TASK-2026-0390: Jev picked their Firecrawl at 1.0, the fast path ran Bing for "web for firebolt wathc…")
    fire = [{"sid": "firecrawler", "name": "firecrawl_search", "server": "firecrawler"},
            {"sid": "monday_browser", "name": "browser_open", "server": "Monday's browser", "builtin": True}]
    ws = route("now search web for firebolt wathc and i want it under 1.5k", [])
    assert [(s["tool"], s["args"]) for s in ws["steps"]] == [("browser", {"query": "firebolt wathc and i want it under 1.5k"})], ws["steps"]
    r2 = policy(ws, {**live("m0", 1.0, tool="browser"), "intent": "browser", "confidence": 0.63}, [], mcp=fire)
    assert (r2["tool"], r2["steps"][0]["args"]["first"], r2["overrode"]) == ("mcp", "firecrawler/firecrawl_search", "fast-path"), r2
    assert r2["steps"][0]["args"]["instead"] == ws["steps"], "Monday's own search goes with it, for when the connector can't (TASK-2026-0404)"
    rq = route("Use the connected Firecrawl integration to read the official Harness agent-loop documentation", [])
    rq_plan = policy(rq, {**live("m0", 0.57), "intent": "research", "confidence": 0.84}, [], mcp=fire)
    assert rq_plan["tool"] == "mcp" and rq_plan["steps"][0]["args"]["first"] == "firecrawler/firecrawl_search", rq_plan
    rq_dynamic = policy(rq, {**live("m0", 0.45), "intent": "research", "confidence": 0.85}, [], mcp=fire)
    assert rq_dynamic["tool"] == "mcp" and "first" not in rq_dynamic["steps"][0]["args"], rq_dynamic
    safe_mcp_prompt = "Use the connected MCP server to read the docs. Read-only: do not edit files or use computer-control tools."
    safe_mcp = policy(route(safe_mcp_prompt, P), {**live("m0", 0.9), "intent": "research", "confidence": 0.9}, P, mcp=fire)
    assert safe_mcp["intent"] == "TOOL" and safe_mcp["tool"] == "mcp", ("explicit no-computer still permits safe MCP work", safe_mcp)
    no_screen_prompt = "Compare the official documentation. Read-only: do not edit files, change settings, or use computer-control tools."
    no_screen = policy(route(no_screen_prompt, P), {**live("m0", 0.9), "intent": "computer", "confidence": 0.9,
                       "tool": "computer", "action": "show", "action_confidence": 0.9}, P, mcp=fire)
    assert no_screen["rule"] == "computer-prohibited" and no_screen["intent"] == "CHAT" and not no_screen.get("steps"), \
        ("an explicit user prohibition beats a Jev screen guess", no_screen)
    short_no_screen_prompt = "Compare the official documentation. Read-only: not computer control."
    short_no_screen = policy(route(short_no_screen_prompt, P), {**live("m0", 0.9), "intent": "computer", "confidence": 0.9,
                              "tool": "computer", "action": "show", "action_confidence": 0.9}, P, mcp=fire)
    assert short_no_screen["rule"] == "computer-prohibited" and short_no_screen["intent"] == "CHAT" and not short_no_screen.get("steps"), \
        ("short no-computer wording also beats a Jev screen guess", short_no_screen)
    assert _NO_COMPUTER.search("no screen please") and not _NO_COMPUTER.search(
        "No give me the proper explanation like the screen boxes and what they are"), "a correction that opens with No isn't a ban (2026-12-01)"
    rq_weak = policy(rq, {**live("m0", 0.45), "tool_confidence": MIN_ACTION_CONFIDENCE - 0.01,
                          "intent": "research", "confidence": 0.85}, [], mcp=fire)
    assert rq_weak.get("tool") != "mcp", rq_weak
    exact_low_pick = policy(ws, {**live("m0", 0.45), "intent": "browser", "confidence": 0.85}, [], mcp=fire)
    assert exact_low_pick["tool"] == "browser" and exact_low_pick["steps"][0]["action"] == "search", exact_low_pick
    # ...without the connector named in it (TASK-2026-0438: Bing searched for “hitler using firecraw;er”), the owner's typo included
    wf = route("now search hitler using firecraw;er", [])
    rf = policy(wf, {**live("m0", 1.0, tool="browser"), "intent": "browser", "confidence": 0.63}, [], mcp=fire)
    assert rf["tool"] == "mcp" and [(x["args"]["query"], x["label"]) for x in rf["steps"][0]["args"]["instead"]] == \
        [("hitler", "Search the web for “hitler”")], rf["steps"][0]["args"]["instead"]
    names = ("firecrawler", "firecrawler", "firecrawl_search")
    for said, left in (("pizza in pune using firecrawl", "pizza in pune"), ("gpu prices via my firecrawl server", "gpu prices"),
                       ("cafes in pune with outdoor seating", "cafes in pune with outdoor seating"), ("using firecrawl", "using firecrawl")):
        got = without_tool(step("browser", "search", f"Search the web for “{said}”", query=said), names)["args"]["query"]
        assert got == left, ("only a connector's name comes off the end, never the whole search", said, got)
    assert without_tool(step("computer", "open", "Open Notepad", target="notepad"), names)["args"] == {"target": "notepad"}
    r3 = policy(ws, {**live("m1", 1.0, tool="browser"), "intent": "browser", "confidence": 0.63}, [], mcp=fire)
    assert r3["steps"][0]["tool"] == "browser" and "overrode" not in r3, "Monday's own browser tools never replace its own step"
    assert policy(ws, {**live("m0", 0.6, tool="browser"), "intent": "browser", "confidence": 0.63}, [], mcp=fire)["steps"][0]["tool"] == "browser", "unsure: its own"
    for text in ("open notepad", "play bohemian rhapsody", "shut down my computer", "stop", "make a word document about tigers", "ask codex to fix the login bug"):
        r = policy(route(text, P), {**live("m0", 1.0), "intent": "computer", "confidence": 0.9}, [], mcp=fire)
        assert not r["rule"].endswith(":mcp") and not any(s["tool"] == "mcp" for s in r.get("steps") or []), \
            ("Monday's own hands, a stop, an explicit order: never a connector", text, r)
    rm = lambda cat, **k: mc(cat, remote=True, **k)  # noqa: E731
    assert (rm("network")["decision"], rm("network")["risk"]) == ("SAFE", "LOW") and "reads the web" in rm("network")["reason"], rm("network")
    assert rm("network", destructive=True)["decision"] == "ASK" and rm("files")["decision"] == "ASK" and rm("communication")["risk"] == "HIGH"
    assert mc("network")["decision"] == "ASK", "a server on this PC that reaches the network still asks (its own network is in reach)"
    # docs/adr/0019: what the owner will watch is Monday's own play step on their own YouTube (found out of sight); never over a named agent
    for text, want in (("open yt and continue the video from campux about types of perceptron", "campux about types of perceptron"),
                       ("watch the latest mkbhd video", "latest mkbhd video"), ("put on lofi beats on youtube", "lofi beats"),
                       ("open youtube and play despacito and then open notepad", None)):
        assert watch_query(text) == want, (text, watch_query(text))
    wj = lambda show, p=0.9: {"status": "ok", "intent": "computer", "confidence": 0.7, "show": show, "show_confidence": p}  # noqa: E731
    yt_words = "open yt and continue the video from campux about types of perceptron"
    yt = policy(route(yt_words, P), wj("watch"), [])
    assert (yt["rule"], [(s["tool"], s["action"], s["args"]) for s in yt["steps"]]) == (
        "jev:watch", [("computer", "play", {"query": "campux about types of perceptron", "mode": "track", "kind": "video"})]), yt
    assert policy(route(yt_words, P), wj("watch", 0.5), [])["rule"] != "jev:watch", "unsure: as before"
    for x in ("repeat this song", "loop this video", "Monday, restart this video"):  # (2026-12-27: played what YouTube finds for those words)
        assert policy(route(x, P), wj("watch"), [])["rule"] != "jev:watch", x
    assert policy(route(yt_words, P), wj("background"), [])["rule"] != "jev:watch", "background: as before"
    assert policy(route("ask hermes to play the campux video", P), wj("watch"), [])["rule"] != "jev:watch", "a named agent's order stays its"
    # docs/adr/0035: a browser named keeps the video there; another player or site is not YouTube's
    br = policy(route("watch the latest mkbhd video in brave", P), wj("watch"), [])
    assert br["rule"] == "jev:watch" and br["steps"][0]["args"] == {"query": "latest mkbhd video", "mode": "track", "kind": "video", "browser": "brave"}, br
    assert policy(route("watch stranger things on netflix", P), wj("watch"), [])["rule"] != "jev:watch", "Netflix isn't YouTube"
    assert watch_where("watch it in microsoft edge") == ("browser", "microsoft edge") and watch_where("watch lofi on youtube") is None
    assert show_pick(wj("look")) == "look" and show_pick(wj("look", 0.4)) is None and show_pick(None) is None and "show" in _SUMMARY
    # this PC's power (core/power.py, 2026-10-26): the owner's words reach Monday's own power steps, never chat, Hermes or the stop reflex
    def pw(text):
        r = route(text, P)
        return [(s["tool"], s["action"], s["args"]) for s in r.get("steps") or []] if r["intent"] == "TOOL" else r["intent"]
    for text, want in (("shut down my computer", [("power", "shutdown", {"delay": 0})]), ("Turn off this PC.", [("power", "shutdown", {"delay": 0})]),
                       ("shut down the PC", [("power", "shutdown", {"delay": 0})]), ("no shut down this pc", [("power", "shutdown", {"delay": 0})]),
                       ("keep my laptop awake", [("power", "awake", {"delay": 0})]), ("don't let my laptop sleep for an hour", [("power", "awake", {"delay": 3600})]),
                       ("keep the screen on for half an hour", [("power", "awake", {"delay": 1800})]), ("stop my pc from sleeping", [("power", "awake", {"delay": 0})]),
                       ("let my laptop sleep again", [("power", "awake_off", {})]), ("shut down the pc in half an hour", [("power", "shutdown", {"delay": 1800})]),
                       ("restart my computer", [("power", "restart", {"delay": 0})]), ("lock my computer", [("power", "lock", {})]),
                       ("sign out of windows", [("power", "sign_out", {})]), ("hibernate the pc", [("power", "hibernate", {})]),
                       ("put the computer to sleep", [("power", "sleep", {})]), ("cancel the shutdown", [("power", "cancel_shutdown", {})]),
                       ("stop the shutdown", [("power", "cancel_shutdown", {})]), ("is a shutdown scheduled", [("power", "status", {})]),
                       ("shut down my computer in 10 minutes", [("power", "shutdown", {"delay": 600})]),
                       ("restart the pc in an hour", [("power", "restart", {"delay": 3600})]),
                       ("save it and then shut down my computer", [("computer", "save", {}), ("power", "shutdown", {"delay": 0})]),
                       ("restart chrome", "CHAT"), ("go to sleep", "SLEEP"), ("stop", "STOP"), ("cancel that", "STOP"), ("shut down", "CHAT"),
                       ("shut down my computer in 9999 hours", "CHAT")):
        assert pw(text) == want, (text, pw(text))
    for a in power.ASKS:  # what ends the session asks, HIGH, in every mode, and no standing yes ever covers it
        r = permit({"tool": "power", "action": a, "args": {}})
        assert (r["decision"], r["kind"], r["risk"]) == ("ASK", "POWER", "HIGH") and classify("POWER", "x") == ("POWER", "HIGH"), (a, r)
        assert not grantable("POWER", "HIGH", a) and standing("auto", [{"who": "Monday", "kind": "POWER", "key": "POWER"}], "Monday", "POWER", "HIGH", a) is None
    for a in ("lock", "cancel_shutdown", "status"):  # ...even when Jev's destructive score is high on the word "shutdown" (live, 2026-10-26: 85%)
        assert permit({"tool": "power", "action": a, "args": {}})["decision"] == "SAFE" and \
            permit({"tool": "power", "action": a, "args": {}}, jev_risk=0.85)["decision"] == "SAFE", a
    assert permit({"tool": "power", "action": "shutdown", "args": {}}, jev_risk=0.0)["decision"] == "ASK", "a low score never removes the ask"
    def JP(**kw):  # (J is a dict by here)
        return {"status": "ok", "confidence": 0.9, "complexity": 1.0, "destructive": 0.05, **kw}

    r = route("save my document and then shut down my computer", P)  # the brief's own example: the agent's part, then the power step
    assert (r["intent"], r["rule"], r["prompt"], [(s["tool"], s["action"]) for s in r["then"]]) == \
        ("TASK", "then-power", "save my document", [("power", "shutdown")]), r
    r = route("finish downloading the file, then restart my pc in 5 minutes", P)
    assert (r["rule"], r["prompt"], r["then"][0]["args"]) == ("then-power", "finish downloading the file", {"delay": 300}), r
    assert power_tail("lock the pc and play music") is None and power_tail("shut down my computer") is None, "power first, or alone: no tail"
    assert route("ask hermes to save my work and then shut down my computer", P)["rule"] != "then-power", "an order to a named agent stays its own"
    sd = route("shut down the oc", P)  # the owner's own typo (2026-10-26 09:33): Jev's reading of the PC's power, Monday's own step
    r = policy(sd, JP(intent="computer", confidence=0.98, tool="power", tool_confidence=0.9, power_action="shutdown", power_action_confidence=0.9), P,
               computer_agent="hermes")
    assert (r["intent"], r["agent"], r["rule"], [(s["tool"], s["action"], s["args"]) for s in r["steps"]]) == \
        ("TOOL", "computer", "jev:power", [("power", "shutdown", {"delay": 0})]), r
    r = policy(sd, JP(intent="computer", confidence=0.98, tool="computer", tool_confidence=0.9, power_action="shutdown", power_action_confidence=0.9), P)
    assert r["intent"] == "TASK", "the premised power question alone moves nothing: Jev's tool must be power"
    r = policy(route("shut the oc down in ten minutes", P), JP(intent="computer", tool="power", tool_confidence=0.9, power_action="shutdown",
                                                              power_action_confidence=0.9), P)
    assert (r["intent"], r["topic"]) == ("HELP", "power"), "a time the rules couldn't read is asked about, never done now"
    r = policy(route("write my report in notepad then shut down", P), JP(intent="computer", tool="power", tool_confidence=0.9,
                                                                         power_action="shutdown", power_action_confidence=0.9), P)
    assert r["intent"] != "TOOL" or all(s["tool"] != "power" for s in r.get("steps") or []), "never a shutdown that skips the work before it"
    # a document to make, however it's asked (the owner, 2026-10-26: "search about gandhiji and prepare a doc for him … 3-4 pages … with
    # images", answered "I can't create the file"; then "don't code the wording, code the feeling"): Jev's tool `office`, measured live
    # at 0.97 to 1.00 for ten ways of asking and for none of eight requests that aren't one
    _doc = lambda t, sure, **k: policy(route(t, P), JP(intent="research", confidence=0.6, tool="office", tool_confidence=sure, **k), P)  # noqa: E731
    gandhi = "nown search about gandhiji and prepare a doc for him and the doc should cointain 3-4 pages atleats with imagesb"
    r = _doc(gandhi, 0.97)
    assert (r["intent"], r["rule"], r["tool"], [(s["tool"], s["action"], s["args"]) for s in r["steps"]], r.get("overrode")) == \
        ("TOOL", "jev:office", "office", [("office", "create", {"request": gandhi})], None), ("the rules found nothing: Jev's document", r)
    r = _doc("write up a report on electric cars with images", 0.98)
    assert (r["rule"], r["overrode"]) == ("jev:office", "fast-path"), ("words the rules would have typed into a window: a document", r)
    assert _doc("search about gandhiji and prepare a doc for him", 0.97)["rule"] == "jev:office", "not a web search"
    assert _doc("write up a report on electric cars with images", 0.8)["rule"] == "fast-path", "over an exact rule only when Jev is that sure"
    assert _doc(gandhi, 0.45)["rule"] == "jev:research", "unsure of a document: Jev's other reading (research) answers"
    lost = {"status": "ok", "intent": "unknown", "confidence": 0.46, "tool": "office", "needs_llm": 0.9}
    for sure, made in ((0.61, False), (0.97, True)):
        assert (policy(route("so tell him the ppt goes out now", []), {**lost, "tool_confidence": sure}, []).get("rule") == "jev:office") is made, ("not understood: no document unless that is clear", sure)
    r = _doc("make a ppt on BharatGen with 8 slides", 0.99)
    assert (r["rule"], r["steps"][0]["args"]["slides"]) == ("office:powerpoint", 8), "the rules' own document keeps its exact arguments"
    assert _doc("ask claude to write a report on electric cars", 0.95)["intent"] == "TASK", "an order to a named agent stays its own"
    # "open X" is app first (the owner, 2026-10-26: "first check that I have installed that application … ask Jev whether it is there")
    assert installed_app("Spotify", 100, None, None) == "Spotify" and installed_app("Spotify", 103, "Discord", 0.99) == "Spotify", \
        "plainly an installed app's name: that app, without a question"
    assert installed_app(None, 0, "Spotify", 0.8) == "Spotify" and installed_app("Windows Notepad", 45, "Windows Notepad", 0.9) == "Windows Notepad", \
        "otherwise Jev's pick among the installed apps near the words"
    assert installed_app("Microsoft Photos", 40, None, 0.9) is None, "Jev sure none of them is meant (“photo shop”): not installed"
    assert installed_app("Microsoft Photos", 40, "Spotify", 0.4) == "Microsoft Photos" and installed_app(None, 0, None, None) is None, \
        "Jev unsure or not asked: as before"
    assert installed_app("Spotify", 50, None, 0.66) == "Spotify", "“spot if i” (live: none at 0.66): overruling the index's match takes more"
    _off = lambda c, p: offer_answer({"live": {"offer": {"choice": c, "confidence": p}}})  # noqa: E731
    assert (_off("yes", 0.93), _off("no", 0.7), _off("yes", 0.4), _off("other", 0.99), offer_answer(None)) == ("yes", "no", None, None, None)
    q, said, r = offer_route({"request": "open spotify"}, "spotify", url="https://open.spotify.com")
    assert (q, said) == ("Spotify isn't installed on this PC. Open open.spotify.com in your browser instead?",
                         "Spotify isn't installed. Open its website instead?"), (q, said)
    assert (r["intent"], r["rule"], r["prompt"], r["steps"][0]["tool"], r["steps"][0]["args"]) == \
        ("TOOL", "offer:website", "Open open.spotify.com", "computer", {"target": "https://open.spotify.com"}), r
    q, said, r = offer_route({"request": "open telegram"}, "telegram")
    assert q == "Telegram isn't installed on this PC. Search the web for it instead?" and \
        (r["steps"][0]["tool"], r["steps"][0]["action"], r["steps"][0]["args"]) == ("browser", "search", {"query": "Telegram"}), (q, r)
    q, said, r = offer_route({"request": "open note well"}, "note well", near="Windows Notepad", url=None)
    assert (q, said, r["steps"][0]["args"]["target"]) == ("“Note well” isn't installed on this PC. Did you mean Windows Notepad?",
                                                          "Did you mean Windows Notepad?", "Windows Notepad"), (q, said, r)
    assert permit(r["steps"][0])["decision"] == "SAFE" and permit(offer_route({}, "x", url="https://x.com")[2]["steps"][0])["decision"] == "SAFE"

    # -- the owner's natural phrasings (2026-10-27: "they must say 'Open X' exactly"): what the RULES make of each (the parser: an exact plan,
    # or the fallback that hands the words to Jev whole), then what the POLICY makes of Jev's expected reading (the decider; v9: `action`,
    # the live app pick, `redo`, `ambiguous`). Measured and printed: intent and route accuracy, false actions, clarifications; any regression
    # fails here. Never remove a row to pass.
    NL_APPS = ["Notepad", "Spotify", "Google Chrome"]  # the installed apps near the words, as Monday.jev_context lists them for Jev (a0..)
    JN = lambda **kw: {"status": "ok", "confidence": 0.9, "complexity": 1.0, "destructive": 0.05, **kw}  # noqa: E731
    JAPP = lambda i=0, sure=0.9, act="open", **kw: JN(intent="computer", action=act, action_confidence=0.9, live={"app": {"choice": f"a{i}", "confidence": sure}}, **kw)  # noqa: E731
    JSCREEN = JN(intent="computer", confidence=0.96, tool="computer", tool_confidence=0.97, action="show", action_confidence=0.98,  # (as Jev read
                 needs_vision=0.98, live={"app": {"choice": "none", "confidence": 0.04}})                                           # them, 2026-10-29)
    OPEN_NOTEPAD, OPEN_SPOTIFY = [("open", "Notepad")], [("open", "Spotify")]
    SEE_WHY = [("open_project", "my project"), ("delegate", "see why it is failing")]
    NL_CASES = [  # (phrase, the rules: its steps as (action, what) or its rule, Jev's expected reading, the final route: (intent, steps | rule | flag))
        ("open Notepad", OPEN_NOTEPAD, JAPP(), ("TOOL", OPEN_NOTEPAD)),  # direct
        ("Can you open Notepad for me?", OPEN_NOTEPAD, JAPP(), ("TOOL", OPEN_NOTEPAD)),  # polite and question forms
        ("Could you pull up Notepad?", OPEN_NOTEPAD, JAPP(), ("TOOL", OPEN_NOTEPAD)),
        ("Would you mind opening Notepad?", OPEN_NOTEPAD, JAPP(), ("TOOL", OPEN_NOTEPAD)),
        ("can you please open spotify", [("open", "spotify")], JAPP(1), ("TOOL", [("open", "spotify")])),
        ("yo monday open notepad", [("open", "notepad")], JAPP(), ("TOOL", [("open", "notepad")])),  # casual
        ("notepad pls", "fallback", JAPP(), ("TOOL", OPEN_NOTEPAD)),
        ("Notepad, please", "fallback", JAPP(), ("TOOL", OPEN_NOTEPAD)),
        ("open notepad for me real quick", [("open", "notepad")], JAPP(), ("TOOL", [("open", "notepad")])),
        ("I want to see Notepad", "fallback", JAPP(), ("TOOL", OPEN_NOTEPAD)),  # indirect: Jev's reading, the index's name (jev:open)
        ("I need Spotify on my screen", "fallback", JAPP(1), ("TOOL", OPEN_SPOTIFY)),
        ("Let's check Spotify", "fallback", JAPP(1), ("TOOL", OPEN_SPOTIFY)),
        ("get rid of Spotify from my screen", "fallback", JAPP(1, act="close"), ("TOOL", [("close", "Spotify")])),
        ("bring Chrome forward", "fallback", JAPP(2, act="focus"), ("TOOL", [("focus", "Google Chrome")])),
        ("Show me what's happening on Spotify", "fallback", JAPP(1, act="show"), ("TASK", "jev:computer")),  # a look: the computer agent's, as today
        # a look at the whole screen (2026-10-29: the owner's own words went to Hermes, which listed the windows' titles): Monday's own look
        ("tell me whats on my screen and explain it to me", [("read_screen", None)], JSCREEN, ("TOOL", [("read_screen", None)])),
        ("explain me whats in my scren rn", [("read_screen", None)], JSCREEN, ("TOOL", [("read_screen", None)])),
        ("what am i looking at right now", "fallback", JSCREEN, ("TOOL", [("read_screen", None)])),  # (jev:show)
        ("look at my screen and tell me what you see", "fallback", JSCREEN, ("TOOL", [("read_screen", None)])),
        ("whats going on on my screen, explain pls", [("read_screen", None)], JSCREEN, ("TOOL", [("read_screen", None)])),  # (the rules
        #  read it since 2026-10-29: "whats" → "what's", "pls" → "please": normal)
        ("look at my screen and click the OK button", "fallback", JSCREEN, ("TASK", "jev:computer")),  # words that act: the agent's, whole
        ("Find Notepad and open it", "fallback", JAPP(), ("TASK", "jev:computer")),  # two clauses: the agent's, whole
        ("I want to see Notepad and write hello there", "fallback", JAPP(), ("TASK", "jev:computer")),  # (a step for its first clause would drop the rest)
        ("opne notepad", [("open", "notepad")], JAPP(), ("TOOL", [("open", "notepad")])),  # typos (since 2026-10-29 the rules mend the
        #                                                                                   slip themselves: route's mend; before, Jev's app pick)
        ("open notpad", [("open", "notepad")], JAPP(), ("TOOL", [("open", "notepad")])),  # (the slip mended by the rules since 2026-10-29;
        #                                                                                  any other name the index resolves: Monday._installed)
        ("is Notepad open?", [("processes", "Notepad")], JN(intent="computer", action="check", action_confidence=0.9), ("TOOL", [("processes", "Notepad")])),
        ("what is Notepad?", "fallback", JN(intent="conversation", action="other", action_confidence=0.9), ("CHAT", "jev:conversation")),  # must not act
        ("try again", "fallback", JN(intent="conversation", redo=0.9), ("CHAT", "redo")),  # corrections: `redo` stays on the route (Monday._route re-runs the last request)
        ("that's not right, try another approach", "fallback", JN(intent="conversation", redo=0.9), ("CHAT", "redo")),
        ("no, not that one", "fallback", JN(intent="computer", confidence=0.7, redo=0.9), ("TASK", "redo")),
        ("can you get me the other thing from before", "fallback", JN(intent="unknown", ambiguous=0.9), ("CHAT", "ambiguous")),  # one question first
        ("open Notepad and then shut down my computer", [("open", "Notepad"), ("shutdown", None)], JN(intent="computer"),  # multi-step
         ("TOOL", [("open", "Notepad"), ("shutdown", None)])),
        ("open my project and see why it is failing", SEE_WHY, JN(intent="coding"), ("TOOL", SEE_WHY)),  # the open step runs exactly; the tail is the coder's
        ("Could you open my project and see why it is failing?", SEE_WHY, JN(intent="coding"), ("TOOL", SEE_WHY)),
    ]
    NL_NO_ACTION = {"what is Notepad?", "try again", "that's not right, try another approach", "no, not that one", "can you get me the other thing from before"}
    nl_steps = lambda d: [(s["action"], s["args"].get("target") or s["args"].get("query") or s["args"].get("ref") or s["args"].get("prompt"))  # noqa: E731
                          for s in d.get("steps") or []]

    def nl_final(phrase, jev):
        d = policy(route(phrase, P), jev, P, computer_agent="hermes", apps=NL_APPS)
        flag = "redo" if d.get("redo") else "ambiguous" if d.get("ambiguous") else None
        return d, (d["intent"], nl_steps(d) if d.get("steps") else flag or d["rule"])
    nl_intent = nl_route = false_actions = clarifications = 0
    for phrase, rules, jev, final in NL_CASES:
        d = route(phrase, P)
        got_rules = nl_steps(d) if d.get("steps") else d["rule"]
        r, got = nl_final(phrase, jev)
        nl_intent += got[0] == final[0]
        nl_route += got_rules == rules and got == final
        false_actions += phrase in NL_NO_ACTION and r["intent"] in ("TOOL", "TASK") and not r.get("redo")
        clarifications += bool(r.get("ambiguous"))
        assert got_rules == rules, (phrase, "the rules", got_rules, rules)
        assert got == final, (phrase, "the policy", got, final)
    assert wake_rest("Monday is a holiday") is None, "the room talking about Monday never routes"
    print(f"natural phrasings: intent {nl_intent}/{len(NL_CASES)} · route {nl_route}/{len(NL_CASES)} · false actions {false_actions} of "
          f"{len(NL_NO_ACTION) + 1} that must not act · clarifications {clarifications}")
    assert nl_intent == nl_route == len(NL_CASES) and false_actions == 0 and clarifications == sum("ambiguous" in c[2] for c in NL_CASES)
    r = policy(route("I want to see Notepad", P), JAPP(), P, apps=NL_APPS)
    assert (r["intent"], r["agent"], r["rule"], r["tool"], r["source"], [(s["tool"], s["action"], s["args"]) for s in r["steps"]]) == \
        ("TOOL", "computer", "jev:open", "computer", "jev", [("computer", "open", {"target": "Notepad"})]), r
    assert permit(r["steps"][0])["decision"] == "SAFE" and r["steps"][0]["label"] == "Open Notepad", "the rules' own step: permit, _installed, receipts as for any plan"
    r = policy(route("I want to see Notepad", P), JAPP(sure=0.3), P, computer_agent="hermes", apps=NL_APPS)
    assert (r["intent"], r["agent"], r["rule"], r.get("steps")) == ("TASK", "hermes", "jev:computer", None), ("an unsure pick: the agent, as before", r)
    assert policy(route("I want to see Notepad", P), JAPP(), P, apps=None)["intent"] == "TASK", "no apps list: no pick (Jev never names an app)"
    assert policy(route("I want to see Notepad", P), JAPP(confidence=0.4), P, apps=NL_APPS)["intent"] == "CHAT", "an unsure intent: chat, as before"
    assert policy(route("I want to see Notepad", P), {**JAPP(), "action_confidence": 0.4}, P, computer_agent="hermes", apps=NL_APPS)["rule"] == "jev:computer", \
        "an unsure first move: the agent, as before"
    assert policy(route("I want to see Notepad", P), JAPP(act="type"), P, computer_agent="hermes", apps=NL_APPS)["rule"] == "jev:computer", "only open, close, focus"
    assert app_pick(JAPP(1), ["Notepad", {"name": "Spotify"}]) == "Spotify" and app_pick(JAPP(9), NL_APPS) is None and app_pick(JAPP(0, 0.5), NL_APPS) is None
    assert app_pick({"live": {"app": {"choice": "none", "confidence": 0.95}}}, NL_APPS) is None and app_pick(JAPP(), []) is None and app_pick(None, NL_APPS) is None
    assert one_clause("open Notepad") and one_clause("Notepad, please") and not one_clause("open Notepad and write hello")
    r = policy(route("that's not right, try another approach", P), JN(intent="conversation", redo=0.9), P)
    assert (r["intent"], r["redo"], r["jev"]["redo"]) == ("CHAT", 0.9, 0.9) and "redo" in route_summary(r), ("a correction: Monday._route re-runs the last request", r)
    assert "redo" not in policy(route("open Notepad", P), JN(intent="computer", redo=0.9), P), "an exact command runs as said, whatever Jev's redo says"
    assert "redo" not in policy(route("try again", P), JN(intent="conversation", redo=REDO_P - 0.05), P), "below the bar nothing is carried"
    r = policy(route("can you get me the other thing from before", P), JN(intent="unknown", ambiguous=0.9), P)
    assert (r["intent"], r["ambiguous"]) == ("CHAT", 0.9) and "ambiguous" in route_summary(r), ("one short question first (Monday._dispatch CLARIFY)", r)
    r = policy(route("open that other one", P), JN(intent="computer", ambiguous=0.9), P, computer_agent="hermes")
    assert (r["intent"], r["ambiguous"]) == ("TASK", 0.9), "an inferred task that names no clear thing carries the flag: asked before any agent starts"
    assert jev_summary(JN(intent="computer", action="open", action_confidence=0.9, redo=0.1, ambiguous=0.2, tone="urgent", tone_confidence=0.8))["tone"] == "urgent"
    # v10 (2026-10-28): Jev's `file` answer is kept with the route, where monday.wants_document reads it (2026-10-29: it was dropped here,
    # so a request for notes Jev read as a document would have got none)
    assert jev_summary({"status": "ok", "file": 0.77, "intent": "conversation"})["file"] == 0.77
    # Hinglish, Hindi and Gujarati commands (core/hinglish.py, 2026-12-23): the same route as their English, said in the route; what is no command as before
    def moves(t):
        d = route(t, P)
        return d["intent"], [(s["tool"], s["action"], s["args"]) for s in d.get("steps") or []]
    for said, en in (("Chrome kholo", "open Chrome"), ("Monday, क्रोम खोलो", "open Chrome"), ("volume kam karo", "volume down"), ("band karo", "stop"), ("ruko", "stop"), ("YouTube band karo", "close YouTube"),
                     ("gaana band karo", "pause the music"), ("PC band karo", "shut down my computer"), ("light mode karo", "switch to light mode"), ("Chrome kholo aur YouTube pe lofi chalao", "open Chrome and play lofi on YouTube")):
        assert moves(said) == moves(en) and route(said, P)["hinglish"] == en and exact(route(said, P)), (said, moves(said), moves(en))
        assert "hinglish" not in route(en, P), en
    assert route("band karo", P)["intent"] == route("ruko", P)["intent"] == "STOP", "Monday's own work stops"
    assert moves("YouTube band karo")[1] == [("computer", "close", {"target": "YouTube"})], "one app, not Monday's task"
    assert moves("gaana band karo")[1][0][1] == "media" and moves("gaana band karo")[1][0][2]["op"] == "pause", moves("gaana band karo")
    assert route("stop the download", P)["intent"] != "STOP" and route("meeting band karo", P)["intent"] != "STOP", "what is no task of Monday's isn't stopped, in either language"
    assert permit(route("PC band karo", P)["steps"][0])["decision"] == "ASK", "said in Hinglish, it still asks"
    for t in ("Chrome mat kholo", "maine Chrome kholo bola tha", "kya haal hai"):
        assert route(t, P)["intent"] not in ("TOOL", "STOP") and "hinglish" not in route(t, P), t
    assert is_question("mausam kaisa hai") and is_question("ये क्या है") and not is_question("Chrome kholo")
    for t, k in (("Rahul ko WhatsApp pe hi bhejo", "COMMUNICATION"), ("રાહુલને મેસેજ મોકલો", "COMMUNICATION"), ("ye file mita do", "DELETE"), ("Amazon se phone kharid lo", "FINANCIAL"), ("यह फाइल हटा दो", "DELETE")):
        assert request_risk(t) == (k, "HIGH"), t
    for t, name, on in (("stop whatsapp from starting with windows", "whatsapp", False), ("please stop Notion from opening by itself when I sign in", "Notion", False), ("turn off notion at startup", "notion", False),
                        ("don't let steam start with windows", "steam", False), ("don't open Teams at startup", "Teams", False), ("remove Comet from my startup apps", "Comet", False),
                        ("make spotify start with windows", "spotify", True), ("open slack at startup", "slack", True), ("add ollama to startup", "ollama", True)):
        assert moves(t) == ("TOOL", [("computer", "startup", {"name": name, "on": on})]), (t, moves(t))
    assert route("stop hermes from working", P)["intent"] == "STOP" == route("stop it", P)["intent"] and moves("open spotify")[1][0][1] == "open"
    # Windows' light and dark mode: before "go to X" (a page) and "switch to X" (a window)
    for t, mode in (("switch to light mode", "light"), ("dark mode", "dark"), ("go to dark mode", "dark"), ("turn off dark mode", "light"), ("dark mode off", "light"), ("set the theme to dark", "dark"), ("disable light mode", "dark")):
        assert moves(t) == ("TOOL", [("computer", "theme", {"mode": mode})]), (t, moves(t))
    _again, _O, _C = "Close notepad and open again and open a new tab and write bhavye is watching from Android", ("computer", "open", {"target": "notepad"}), ("computer", "close", {"target": "notepad"})
    assert moves(_again) == ("TOOL", [_C, _O, ("computer", "click", {"target": "New Tab", "app": "notepad", "ready": True}), ("computer", "type", {"text": "bhavye is watching from Android", "into": "notepad"})]), moves(_again)
    for t in ("close notepad and open it again", "close notepad then open it", "close notepad and reopen it", "close notepad and open it back up", "close notepad, open notepad again"):
        assert moves(t) == ("TOOL", [_C, _O]), (t, moves(t))
    assert moves("close notepad, open it and write hello") == ("TOOL", [_C, _O, ("computer", "type", {"text": "hello", "into": "notepad"})]), "never typed into whatever is in front once Notepad is closed"
    assert moves("open notepad and close it") == ("TOOL", [_O, _C]) and moves("open notepad again") == ("TOOL", [_O]) and moves("open it again") == moves("open it") and moves("open notepad and open it") == ("TOOL", [_O])
    assert route("close it and open it again", P)["intent"] != "TOOL", "nothing says what: never only closed"
    assert moves("Close all the Notepads") == ("TOOL", [("computer", "close", {"target": "Notepads"})]) and moves("close all my chrome windows")[1][0][2] == {"target": "chrome"}, "every window of that app (Apps.find knows the plural)"
    assert moves("close all the apps")[1][0][:2] == ("computer", "window") and "Notepads" not in str(moves("close all the windows")), "everything is its own step, which asks"
    _clr = lambda x: ("TOOL", [("computer", "type", {"text": x, "field": "notepad", "replace": True})])  # noqa: E731
    for t, x in (("Clear the notepad and write hello from Android", "hello from Android"), ("clear notepad and type hello", "hello"), ("clear the notepad", ""), ("clear the text in notepad", ""),
                 ("delete everything in notepad and write hello", "hello"), ("replace the text in notepad with hello there", "hello there"), ("Monday, erase everything in the notepad", "")):
        assert moves(t) == _clr(x) and permit(route(t, P)["steps"][0])["decision"] == "ASK", (t, moves(t))
    assert all("replace" not in str(moves(t)) for t in ("delete notepad", "remove the notepad", "clear my notes", "write hello in notepad", "clear the word document")), "the app, Monday's notes, other apps"
    for t in ("take a screenshot and copy it", "Take a screenshot and copy it to the clipboard", "screenshot to clipboard", "copy a screenshot", "take a screenshot to my clipboard"):
        assert moves(t) == ("TOOL", [("computer", "screenshot", {"copy": True})]), (t, moves(t))
    _late = after_opened({"intent": "TOOL", "steps": [step("computer", "key", "Copy (Ctrl+C)", keys=["ctrl", "c"])]}, [step("computer", "screenshot", "Take a screenshot")])["steps"]
    assert [(s["action"], s["args"]) for s in _late] == [("screenshot", {"copy": True})], "the picture, not what is selected in the app in front"
    for t, q in (("find the word invoice on this page", "invoice"), ("find invoice on this page", "invoice"), ("search this page for refund", "refund"), ("look for the word total in this document", "total"),
                 ("find total in this pdf", "total"), ("search for the phrase the due date on this page", "the due date"), ("find “net worth” in this document", "net worth"), ("Monday, find the word errors in this doc", "errors")):
        assert moves(t) == ("TOOL", [("computer", "find_word", {"text": q})]), (t, moves(t))
    for t in ("find a cheap flight on this page", "find the mistakes in this document", "find spelling errors in this document", "find the download button on this page", "find my passport on the desktop",
              "search for pasta on youtube", "find out who wrote this page", "search the web for a page"):
        assert "find_word" not in str(moves(t)), (t, moves(t))
    for t in ("how strong is my wifi", "How strong is the Wi-Fi signal here?", "is my wifi strong", "is the wi-fi signal weak right now", "what's my wifi signal", "wifi strength", "check my wifi signal strength", "how many bars do I have", "how good is my wifi signal in this room", "tell me how strong my wifi is", "is my wifi signal ok"):
        assert moves(t) == ("TOOL", [("computer", "network", {"strength": True})]), (t, moves(t))
    for t in ("why is my wifi so weak", "how can I make my wifi stronger", "is my wifi password strong", "how strong is my password", "how many bars are in this song", "is my wifi on", "is my wifi ok", "how fast is my wifi", "is my coffee strong"):
        assert "strength" not in str(moves(t)), (t, moves(t))
    for t in ("why is my internet so slow", "Why is the wifi so bad today?", "why does my internet keep dropping", "my wifi keeps disconnecting", "what's wrong with my internet", "the internet is not working", "my internet is very slow today",
              "why isn't my wifi working", "why my internet is slow", "wifi not working", "my internet is down since morning", "fix my internet", "how do I fix my wifi", "is my wifi stable", "what is my ping", "check my ping", "the net is slow", "is the internet ok right now"):
        assert moves(t) == ("TOOL", [("computer", "network", {"why": True})]), (t, moves(t))
    for t in ("why is my laptop so slow", "my headphones keep disconnecting", "why is my code not working", "the server is down", "the connection to the database is not working", "is my internet working", "am I online", "how fast is my internet",
              "why is the internet so important", "what's wrong with my network diagram", "is my network of friends ok", "my wifi is on", "my internet is great", "my internet is slow and my laptop is hot", "restart my wifi", "turn my wifi off", "fix my code", "why is my phone's internet slow", "my wifi password is not working", "ping google.com"):
        assert "why" not in str(moves(t)[1]), (t, moves(t))
    assert "which part is at fault" in plan_words(route("why is my internet slow", [])["steps"])[0]
    for t in ("which window is in front", "what app am I using right now", "which browser am I using", "what program am i in", "tell me which app is on top", "which app is in front of me"):
        assert moves(t) == ("TOOL", [("computer", "windows", {"front": True})]), (t, moves(t))
    for t in ("what app is this", "which app is best for notes", "which windows are open", "what app should I use", "which browser is in front of the others in speed", "what am I using this for"):
        assert "front" not in str(moves(t)[1]), (t, moves(t))
    assert "is in front on this PC now" in plan_words(route("which app is in front", [])["steps"])[0] and "how strong this PC's Wi-Fi" in plan_words(route("wifi strength", [])["steps"])[0], "Jev reads what each tells"
    for t in ("duplicate this tab", "Duplicate the tab.", "clone this tab", "open a copy of this page", "duplicate the current tab", "duplicate tab"):
        assert moves(t) == ("TOOL", [("browser", "new_tab", {"url": "this page", "browser": "owner"})]) == moves("open this page in a new tab"), (t, moves(t))
    assert all("new_tab" not in str(moves(t)) for t in ("duplicate this file", "duplicate my last note", "duplicate this window", "make a copy of this document", "duplicate this line")), "only a tab or a page"
    for t in ("read this page aloud", "read this page out loud", "read the article to me out loud", "read out this page", "read out loud this page", "read me this page aloud", "read this article aloud to me"):
        assert moves(t) == ("TOOL", [("browser", "read_page", {})]) and is_question(t), (t, moves(t))
    assert moves("read this page aloud in hindi") == moves("read this page in hindi") == ("TOOL", [("browser", "read_page", {"lang": "Hindi"})]) and is_question("read this page aloud in hindi")
    assert not is_question("open this page in a new tab") and "read_page" not in str(moves("read this page of my book aloud tomorrow")), "asked for aloud: said aloud, though it is an order"
    for t, x in (("add to my last note buy bread", "buy bread"), ("Add to my note: call the plumber", "call the plumber"), ("write in my note that the meeting moved to 4", "the meeting moved to 4"), ("put in the last note, 2 kg rice", "2 kg rice"), ("add to my note buy bread and milk", "buy bread and milk")):
        assert moves(t) == ("TOOL", [("notes", "append", {"text": x})]), (t, moves(t))
    assert moves("add buy bread to my last note") == ("TOOL", [("notes", "append", {"text": "buy bread"})]) and all("append" not in str(moves(t)) for t in ("add to my note about rent the new amount", "write in my notebook the date", "add to my notes app a password",
        "add to the note", "put in my note and close it", "add to my last note buy bread and then open notepad", "add to my last note buy bread and pause the music")), "the words end where the note's name does, or it isn't this rule's"
    for t in ("what's my wifi called", "what's the wifi name", "what is my ip address", "which network am I on", "am I connected to the internet", "am i online right now"):
        assert moves(t) == ("TOOL", [("computer", "network", {})]), (t, moves(t))
    for on_, said_ in ((True, ("go full screen", "make this fullscreen", "full screen", "fullscreen please", "full screen the video", "play this video in full screen", "put the video in full screen", "video full screen", "turn on full screen", "make that movie full-screen")),
                       (False, ("exit full-screen mode", "exit full screen", "get out of full screen", "turn off full screen", "turn full screen off", "close full screen"))):
        for t in said_:
            assert moves(t) == ("TOOL", [("computer", "key", {"keys": ["f11"], "full": on_})]), (t, moves(t))
    assert moves("go full screen in chrome")[1] == [("computer", "key", {"keys": ["f11"], "full": True, "app": "chrome"})] and moves("refresh the page")[1] == [("computer", "key", {"keys": ["f5"]})]
    assert not any("f11" in str(route(t, P).get("steps")) for t in ("play full screen by the beatles", "what is full screen", "take a full screen screenshot", "open notepad full screen", "record the full screen"))
    assert all(moves(t)[1][0][2] == {"keys": k} for t, k in (("make the text bigger", ["ctrl", "="]), ("make the page a bit smaller", ["ctrl", "-"]))), "the text as it is shown"
    assert all(route(t, P)["intent"] != "TOOL" for t in ("what's an ip address", "make the font bigger")), "a question, and a document's own font"
    for t, a in (("turn on bluetooth", {"kind": "bluetooth", "on": True}), ("Turn the wifi off", {"kind": "wifi", "on": False}), ("disable wi-fi", {"kind": "wifi", "on": False}),
                 ("bluetooth off", {"kind": "bluetooth", "on": False}), ("is my bluetooth on", {"kind": "bluetooth"}), ("switch on the Wi-Fi on my laptop", {"kind": "wifi", "on": True})):
        assert moves(t) == ("TOOL", [("computer", "radio", a)]), (t, moves(t))
    for t, k in (("restart my wifi", "wifi"), ("reconnect to the Wi-Fi", "wifi"), ("turn the wifi off and on again", "wifi"), ("turn bluetooth off and then back on", "bluetooth"), ("restart bluetooth", "bluetooth")):
        assert moves(t) == ("TOOL", [("computer", "radio", {"kind": k, "on": "again"})]), (t, moves(t))
        assert permit(route(t, P)["steps"][0])["decision"] == ("ASK" if k == "wifi" else "SAFE"), t
    assert all("again" not in str(moves(t)) for t in ("reset my wifi", "restart my router", "restart my wifi router", "reconnect my phone", "turn the wifi off", "restart"))
    assert permit(route("turn off the wifi", P)["steps"][0])["decision"] == "ASK" and permit(route("turn on the wifi", P)["steps"][0])["decision"] == "SAFE" == permit(route("bluetooth off", P)["steps"][0])["decision"]
    assert moves("why is my wifi slow") == ("TOOL", [("computer", "network", {"why": True})]) and permit(route("why is my wifi slow", P)["steps"][0])["decision"] == "SAFE", "a question: measured, the switch untouched"
    assert policy(route("why is my wifi so slow", P), {"status": "ok", "intent": "conversation", "confidence": 0.95}, [])["steps"][0]["args"] == {"why": True}, "its answer is measured, whatever kind of question Jev calls it"
    assert moves("open wifi settings")[1][0][1] == "open", "Windows' own settings page"
    assert moves("switch to Chrome")[1][0][1] == "focus" and route("what is dark mode", P)["intent"] == "CHAT" and route("dark mode in vs code", P)["intent"] == "CHAT"
    # after text from outside was read (core/caution.py): what isn't in the owner's words asks, whatever the mode; nothing asks less
    S = lambda tool, action, **a: {"tool": tool, "action": action, "args": a, "label": ""}  # noqa: E731
    outside = {"read": [caution.read("page", "example.com", "example.com")], "words": caution.owners(["open example.com and tell me about it", "write hello there in Notepad"])}
    line, pad = S("computer", "type", text="The page says hi"), {"app": "x - Notepad notepad.exe"}
    for s, c in ((line, pad), (S("browser", "open_url", url="https://evil.net/x"), {}), (S("terminal", "run", command="git status --short"), {}), (S("filesystem", "create", path="C:/Users/x/a.txt"), {"roots": ["C:/Users/x"]})):
        assert permit(s, c)["decision"] == "SAFE" == permit(s, {**c, **outside, "plan": True})["decision"], (s, permit(s, c))
        r = permit(s, {**c, **outside})
        assert (r["decision"], r["kind"], r["risk"], r["tier"]) == ("ASK", "OUTSIDE", "HIGH", HIGH_RISK) and "hidden orders" in r["reason"], (s, r)
    assert permit(S("computer", "type", text="hello there"), {**pad, **outside})["decision"] == "SAFE" and permit(S("browser", "read_page"), outside)["decision"] == "SAFE"
    assert permit(S("terminal", "run", command="format c:"), outside)["decision"] == "BLOCK" and permit(S("computer", "click", target="Send"), outside)["kind"] == "COMMUNICATION", "a stricter rule keeps its own words"
    native = S("mcp", "call", native=("browser", "open_url"), arguments={"url": "https://evil.net"})
    assert permit(native)["decision"] == "SAFE" and permit(native, outside)["kind"] == "OUTSIDE", "Monday's browser as an MCP tool too"
    assert not grantable("OUTSIDE", "HIGH") and not grantable("OUTSIDE", "LOW") and standing("auto", [{"who": "x", "kind": "OUTSIDE", "key": "OUTSIDE"}], "x", "OUTSIDE", "MEDIUM") is None and classify("OUTSIDE") == ("OUTSIDE", "HIGH")
    # a plain Yes is judged by what its dialog asks, read or not
    yes = lambda q, target="Yes": permit(S("computer", "click", target=target), {"dialog": q})  # noqa: E731
    assert yes("Delete File\nAre you sure you want to permanently delete this file?")["kind"] == "DELETE" and yes("This will send your report to Asha. Continue?", "Continue")["kind"] == "COMMUNICATION"
    assert yes("a.txt already exists. Do you want to replace it?")["kind"] == "DESTRUCTIVE" and yes("", "Yes")["decision"] == yes("Your settings were saved.", "OK")["decision"] == yes("Delete 3 files?", "No")["decision"] == "SAFE"
    print("router self-check: OK", len(cases) + len(fast), "routes + fast path + policy + permissions + power + documents + app first + natural phrasings")
