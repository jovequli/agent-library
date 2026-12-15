"""Offline rules that read one session: tasks, recurring requests, request matching and reusable procedures.

Inputs are message dicts as returned by ``reader.show``, in record order. The rules are deterministic
and make one pass (or a few) over the records, so sessions with ~150k records stay fast.

Task dicts from ``segment_tasks`` have the keys ``index, start, end, request, request_ordinal,
user_ordinals, outcome, outcome_ordinal, started_at, ended_at, recurring_of`` plus ``commands``: the
task's tool-call commands in record order (JSON arguments decoded, each cut to ``COMMAND_CHARS``).
``match_request`` and recurrence linking read ``commands``; callers that serialise tasks may drop it.

Topic tokens (``topic_tokens``) are tokens outside ``COMMON_BIGRAMS`` that are not a single CJK character and not a
CJK bigram ending in 一, which only joins a verb to 一下/一次 (上传一下 → 上传, not 传一).
``COMMON_BIGRAMS`` are function words and habitual phrasing that say nothing about a topic (一下, 帮我, 我把,
告诉我一声, 看一/查一 and other verbs joined to 一下/一次, 继续, 确认, 完成, 这个/个项, the recurrence words
上次/再帮 and their neighbours, and common English function words such as me/my/that/can/please). Task
splitting, recurrence linking and request matching count only topic tokens; words such as 处理, 签名, 项目 or
demoapp stay topic tokens. Task splitting and recurrence linking also leave out device words such as iPhone, 手机
or 电脑 and numbers (``GENERIC_WORDS``): they name a machine, not a task.

Recurrence: a request marks "again" when it starts with 再/重新/again or contains 再帮/再来/再次/再给/
再做/once more, or 帮我再 (added so that "可以帮我再自签一下…" counts). Its first reply must also say
上次/last time/same as before. The shared topic tokens are counted over the request and the reply
together, because a bare reply such as "我按上次的 Demoapp 来处理" may name only one thing.
"""
from __future__ import annotations

import bisect
import json
import re
import shlex
from collections import deque
from datetime import datetime, timezone

from .importers import _codex_injected

GAP_SECONDS = 6 * 3600   # any user text after a longer pause starts a new task …
FOLLOWUP_SHARED = 2      # … and so does a long one sharing fewer topic tokens than this with each text it may answer
FOLLOWUP_CHARS = 40      # a text this short that opens like 好/继续/可以/ok/yes never starts a task
CONTEXT_CHARS = 4000     # a long user text is compared with the assistant's latest ~4,000 characters of texts since the
                         # owner last moved on (not tool commands), one text at a time
COMMAND_CHARS = 4000     # longer commands are cut, ending in "…"
COMMAND_WINDOW = 20      # a long user text naming a path or --flag of the task's latest this-many commands follows them up
RECURRING_SHARED = 1     # topic tokens a recurring link needs in common with the earlier task
# Words that name a machine say which device, not which task ("在 iPhone 上新建快捷指令" after "装到 iPhone 上"). Task
# splitting and recurrence linking do not count them, nor the CJK bigrams they form with their neighbours (手机上 → 机上),
# nor numbers; task splitting still counts them while the task's latest tool call has failed (the device is the topic then).
# A judgement list of device and system names, in English and Chinese.
GENERIC_WORDS = ("iphone", "ipad", "ios", "mac", "macbook", "imac", "macos", "windows", "linux", "pc", "android", "安卓",
                 "computer", "电脑", "laptop", "笔记本", "phone", "手机", "tablet", "平板", "device", "设备")
STEP_LIMIT = 12          # a procedure keeps its task's newest relevant steps; the earlier ones are only counted
# Calls that only read are not steps: these Claude Code tools, and shell commands made only of these programs
# (plus cd), without a redirect into a file, a heredoc or command substitution, sed only with -n and not -i,
# find without -delete/-exec. Script recovery still reads the output of cat.
# The agent's own task list in each tool family (Claude, Kimi, Gemini, Qwen): read-only, but the model map keeps it (Ruling G-5).
TODO_TOOLS = frozenset({"TodoWrite", "SetTodoList", "write_todos", "todo_write", "TodoList"})
READ_ONLY_TOOLS = frozenset({
    "Read", "Grep", "Glob", "LS", "WebFetch", "WebSearch", "NotebookRead",  # Claude
    "read_file", "list_dir",  # DeepSeek
    "ReadFile", "ReadMediaFile",  # Kimi (also Glob, Grep)
    "list_directory", "glob", "search_file_content",  # Gemini CLI, Qwen Code (also read_file)
    "read", "grep", "web_search", "web_fetch", "read_image",  # DeepSeek Harness (also glob)
    "FetchURL",  # Kimi Desktop
}) | TODO_TOOLS
READ_ONLY_PROGRAMS = frozenset({"ls", "cat", "head", "tail", "grep", "rg", "find", "sed", "wc", "pwd", "echo"})
USER_KINDS = ("text", "history")
CLOCK_SKIP_KINDS = ("context", "metadata")  # with role "system": written at session start/resume, not by the owner
# Function words and the owner's habitual phrasing (帮我把…之后告诉我一声, 帮我看一下, "can you … me that"):
# they say nothing about a task's topic, so both task splitting and recurrence linking ignore them.
COMMON_BIGRAMS = frozenset({
    # pronouns, particles, politeness
    "一下", "帮我", "我们", "你们", "可以", "一个", "这个", "那个", "看看", "现在", "之前", "一样", "还是", "就行",
    "已经", "然后", "什么", "怎么", "需要", "我的", "你的", "的话", "好的", "谢谢", "我先", "我来", "我把", "我看",
    "我一", "我想", "我要", "给我", "你帮", "帮忙", "麻烦", "请你", "告诉", "诉我", "之后", "后告", "一声", "个项",
    "一些", "这些", "那些", "顺便", "一起", "以及", "还有", "或者", "但是", "因为", "所以", "如果", "可能", "好了",
    "了吗", "好吗", "一次", "时候", "里的", "上的",
    # verb + 一 (查一下, 看一看, 试一试, 改一改, 弄一下, 备份一下, …) and 一下 + the next word (一下我, 一下手机)
    "查一", "看一", "试一", "改一", "弄一", "装一", "新一", "认一", "份一", "成一", "签一", "理一", "做一", "来一", "跑一",
    "修一", "一遍", "下我", "下手",
    # habitual wording: continue, confirm, finish, get it done (继续, 续上, 确认, 完成, 我弄, 弄好)
    "继续", "续上", "续完", "确认", "完成", "我弄", "弄好",
    # the recurrence markers and their neighbours (按上次, 和上次一样, 再帮我…)
    "上次", "次的", "次一", "按上", "和上", "跟上", "照上", "再帮", "再来", "再次", "再给", "再做",
    # English
    "the", "a", "an", "to", "of", "and", "or", "but", "not", "as", "in", "on", "at", "by", "for", "from", "with", "into",
    "about", "up", "out", "than", "if", "so", "it", "its", "is", "are", "was", "were", "be", "will", "would", "can",
    "could", "should", "do", "does", "did", "have", "has", "had", "i", "me", "my", "you", "your", "we", "our", "us",
    "they", "them", "their", "this", "that", "these", "those", "there", "here", "what", "which", "who", "how", "why",
    "when", "where", "all", "any", "some", "now", "then", "also", "just", "again", "please", "thanks", "thank", "want",
    "need", "let", "know", "help", "sure", "get", "like", "one", "more", "very", "same", "last", "time", "before",
})
INJECTED_HEADINGS = ("## Referenced ChatGPT conversation", "# Context from my IDE setup", "# AGENTS.md")
FAILURE_TEXT = ("Traceback", "Error:", "error:", "failed")

_CJK = "぀-ヿ㐀-䶿一-鿿豈-﫿가-힯"
_TOKEN = re.compile(f"[{_CJK}]+|[a-z0-9]+")
_TAG = re.compile(r"<([A-Za-z_][\w.:-]*)(?:\s[^<>]*)?>")
_FOLLOWUP = re.compile(r"好(?!久|像|多)|继续|可以|(?:ok|okay|yes)\b", re.IGNORECASE)  # 好久/好像/好多 are not "OK"
_GENERIC = re.compile(r"(?<![a-z0-9])(?:%s)s?(?![a-z0-9])|%s" % ("|".join(word for word in GENERIC_WORDS if word.isascii()),
                                                                 "|".join(word for word in GENERIC_WORDS if not word.isascii())),
                      re.IGNORECASE)
_AGAIN_START = re.compile(r"再|重新|again\b", re.IGNORECASE)  # at the start of the request
_AGAIN_INSIDE = re.compile(r"再帮|帮我再|再来|再次|再给|再做|\bonce more\b", re.IGNORECASE)
_LAST_TIME = re.compile(r"上次|\blast time\b|\bsame as before\b", re.IGNORECASE)
# Values an owner message may take from the task's commands: a path (as brief.py finds them) or a --flag; and the
# words that shape a message as a correction of such a value.
_OWNER_PATH = re.compile(r"(?<![\w.~/\\:-])~?/[\w.@%+=~-][\w.@%+=~/-]*|(?<!\w)[A-Za-z]:[\\/][^\s\"'<>|*?;`，。；、（）“”‘’]*")
_OWNER_FLAG = re.compile(r"(?<![\w-])--[A-Za-z][\w-]*")
_CORRECTION_SHAPE = re.compile(r"不要|改成|换成|改用|换用|改到|改为|换为|\b(?:instead of|rather than)\b", re.IGNORECASE)
_EXIT = re.compile(r'exit_code"?\s*[:=]\s*(-?\d+)|exited with code (-?\d+)|[Ee]xit code:?\s*(-?\d+)')
_PATH = r"([\"']?)([^\s;&|<>\"'-][^\s;&|<>\"']*)\1"  # group 2: one shell word, optionally quoted
_RUN = re.compile(r"(?:^|[\s;&|(`])(?:[^\s;&|(`]*/)?(?:python3?|bash|sh)\s+" + _PATH)
_HEREDOC = re.compile(r"<<(-?)\s*([\"']?)([A-Za-z_][\w.-]*)\2")
_CAT_WRITE = re.compile(r"\bcat\b[^|;&]*?(?<![<>&\d])>(?!>)\s*" + _PATH)
_TEE = re.compile(r"\btee\s+" + _PATH)
_CAT_READ = re.compile(r"\s*(?:cd\s+[^\s;&|]+\s*&&\s*)?cat\s+" + _PATH + r"\s*")
_APPEND = re.compile(r">>\s*" + _PATH)
_TEE_APPEND = re.compile(r"\btee\s+(?:-a|--append)\s+" + _PATH)
_SED = re.compile(r"\bsed\s+([^;&|\n]+)")
_OUTPUT_HEADER = re.compile(r"(?:[^\n]*\n){0,9}?Output:\n")
_ADD_FILE = "*** Add File: "
_UPDATE_FILE = "*** Update File: "
_SHELLS = ("sh", "bash", "zsh")
_HARMLESS_REDIRECT = re.compile(r"[0-9]?>&[0-9]|[0-9&]?>[ \t]*/dev/null")
_SEGMENT = re.compile(r"&&|\|\||[;|\n]")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_FIND_ACTIONS = frozenset({"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"})


def is_injected(text: str) -> bool:
    """Context an agent or IDE injected into a user turn, not something the owner typed."""
    text = (text or "").strip()
    if _codex_injected(text) or text.startswith(INJECTED_HEADINGS):
        return True
    tag = _TAG.match(text)
    return bool(tag) and f"</{tag.group(1)}>" in text


def segment_tasks(messages: list[dict]) -> list[dict]:
    """Split a session into tasks at real user requests (see the module constants for the thresholds).

    A real user text starts a task when it is the first one, or when
    - it follows a pause over ``GAP_SECONDS`` since the last record that is not a system
      context/metadata record, unless it is at most ``FOLLOWUP_CHARS`` long and opens with
      好/继续/可以/ok/yes; or
    - it is longer than ``FOLLOWUP_CHARS`` and shares fewer than ``FOLLOWUP_SHARED`` topic tokens with each
      thing it may answer: the task's request, the owner's previous message in the task, and each of the
      assistant's texts since the owner last moved on (the latest ``CONTEXT_CHARS``). A short reply that opens
      like 好/继续/可以/ok/yes or ends with a question mark ("好的", "ok thanks", "为什么证书没配置？") does not
      move the owner on: the texts before it stay. A follow-up takes up the words of one of them; a few words
      scattered over many texts are chance. Tool commands are not compared word by word: the owner answers what was
      said, and the paths, flags and numbers of commands tie unrelated requests together. Device words and numbers
      (``GENERIC_WORDS``) are not counted, unless the task's latest tool call failed.

    Such a long text still stays in its task when it names a whole path or a ``--flag`` exactly as one of the task's
    latest ``COMMAND_WINDOW`` commands has it ("rerun it with --params …"), or when it is shaped like a correction
    (不要/改成/换成/改用/改到/instead of/rather than …) and names any path or ``--flag`` ("不要用 …/v1/…，改成 …/v2/…"):
    corrections and follow-ups often name only values the commands used. A folder that is only part of a command's
    path, or another file in it, does not count.
    """
    tasks, replies = [], {}
    current, request_tokens, previous, output, owner_before = None, set(), "", None, ""
    turn, turn_chars = deque(), 0  # the assistant's latest texts since the owner last moved on
    for message in messages:
        text, when, ordinal = message.get("text") or "", message.get("created_at") or "", message["ordinal"]
        role, kind = message["role"], message["kind"]
        if role == "user" and kind in USER_KINDS and not is_injected(text):
            # The first real request starts a task even when short: there is nothing to follow up on.
            if current is None or _starts_task(text, request_tokens, owner_before, turn, previous, when, output,
                                               current["commands"]):
                current = {"index": len(tasks), "start": ordinal, "end": ordinal, "request": text, "request_ordinal": ordinal,
                           "user_ordinals": [], "outcome": "", "outcome_ordinal": None, "started_at": when, "ended_at": when,
                           "recurring_of": None, "commands": []}
                tasks.append(current)
                request_tokens, output, owner_before = _tokens(text), None, ""
                turn.clear()
                turn_chars = 0
            else:
                owner_before = text
                if not _keeps_turn(text):
                    turn.clear()
                    turn_chars = 0
            current["user_ordinals"].append(ordinal)
        elif current is not None and role == "assistant":
            if kind == "text":
                current["outcome"], current["outcome_ordinal"] = text, ordinal
                replies.setdefault(current["index"], text)
                turn.append(text)
                turn_chars += len(text)
                while turn_chars - len(turn[0]) >= CONTEXT_CHARS:
                    turn_chars -= len(turn.popleft())
            elif kind == "tool":
                current["commands"].append(_cap(_command(text)))
        elif current is not None and role == "tool" and kind == "tool":
            output = message  # the task's latest tool output
        if current is not None:
            current["end"] = ordinal
            current["ended_at"] = when or current["ended_at"]
        if role != "system" and kind not in CLOCK_SKIP_KINDS:
            previous = when or previous
    _link_recurring(tasks, replies)
    return tasks


def match_request(tasks: list[dict], request: str) -> list[tuple[int, float]]:
    """(task index, score) for every task, best first; ties go to the most recent task.

    Score: request coverage ``|R∩T| / |R|``, where R are the request's tokens (CJK character bigrams +
    lowercased latin words) and T the tokens of the task's text (request, outcome, tool commands)
    joined with its recurring chain. A request without tokens gives an empty list.
    """
    wanted, root, chains = _tokens(request), _roots(tasks), {}
    if not wanted:
        return []
    for task in tasks:
        text = "\n".join([task["request"], task["outcome"] or "", *task.get("commands", ())])
        chains.setdefault(root[task["index"]], set()).update(_tokens(text))
    scores = [(task["index"], len(wanted & chains[root[task["index"]]]) / len(wanted)) for task in tasks]
    return sorted(scores, key=lambda item: (-item[1], -item[0]))


def extract_procedure(messages: list[dict], task: dict, tasks: list[dict]) -> list[dict]:
    """Steps that worked: ``{"ordinal", "command"}`` items, then ``{"ordinal", "script_path", "content"}`` items.

    Steps are the successful tool calls that do more than read (``is_read_only``). Only the newest
    ``STEP_LIMIT`` are listed; when there were more, the list starts with ``{"ordinal", "earlier", "last"}``:
    how many earlier steps were left out and the first and last of them. Scripts are recovered for every
    step, listed or not.

    A recurring task uses the most recent occurrence in its chain that succeeded: its last paired tool
    call that is a step succeeded, or it ran a script successfully. If none did, the most recent occurrence
    with any successful step is used.

    Scripts the steps run are recovered from anywhere before the last successful run of each script,
    even if the file is gone: a heredoc, an apply_patch added file, a Claude Code ``Write`` call, or
    the output of ``cat <path>``. When the file was changed between that copy and the run (Claude
    ``Edit``/``MultiEdit``, apply_patch ``*** Update File:``, ``>>``, ``sed -i``, ``tee -a``), the item
    also carries ``"possibly_stale": True``.
    """
    paired = _pair_outputs(messages)
    calls = sorted((messages[call]["ordinal"], call) for call in paired)
    call_ordinals = [ordinal for ordinal, _ in calls]
    ok, step = {}, {}  # call position → success / more than a read; only calls of the tasks looked at are checked

    def calls_in(member):
        window = calls[bisect.bisect_left(call_ordinals, member["start"]):bisect.bisect_right(call_ordinals, member["end"])]
        return [(ordinal, call) for ordinal, call in window if is_step(call)]

    def is_step(call):
        if call not in step:
            step[call] = not is_read_only(messages[call]["text"] or "")
        return step[call]

    def succeeded(call):
        if call not in ok:
            ok[call] = not _failed(messages[paired[call]])
        return ok[call]

    def steps_in(member):
        return [(ordinal, call) for ordinal, call in calls_in(member) if succeeded(call)]

    def finished(member):
        window = calls_in(member)
        return bool(window) and (succeeded(window[-1][1]) or any(
            _script_paths(_command(messages[call]["text"])) for _, call in window if succeeded(call)))

    root = _roots(tasks)
    chain = [member for member in tasks if root[member["index"]] == root[task["index"]]]
    if len(chain) > 1:
        newest_first = chain[::-1]
        chosen = next((member for member in newest_first if finished(member)), None)
        steps = steps_in(chosen) if chosen else next((found for found in map(steps_in, newest_first) if found), [])
    else:
        steps = steps_in(task)
    wanted = {}  # scripts any step ran, listed or not: the last successful run of each; first-use order is kept
    for ordinal, call in steps:
        for path in _script_paths(_command(messages[call]["text"])):
            wanted[path] = ordinal
    earlier, steps = steps[:-STEP_LIMIT], steps[-STEP_LIMIT:]
    procedure = [{"ordinal": earlier[0][0], "earlier": len(earlier), "last": earlier[-1][0]}] if earlier else []
    for ordinal, call in steps:
        procedure.append({"ordinal": ordinal, "command": _cap(_command(messages[call]["text"]))})
    sources = _script_sources(messages, paired, wanted) if wanted else {}
    for path in wanted:
        if path in sources:
            ordinal, content, stale = sources[path]
            procedure.append({"ordinal": ordinal, "script_path": path, "content": content, **({"possibly_stale": True} if stale else {})})
    return procedure


def is_read_only(text: str) -> bool:
    """Whether a tool-call record only reads (see ``READ_ONLY_TOOLS`` and ``READ_ONLY_PROGRAMS``)."""
    name, value = _decode(text)
    if name in READ_ONLY_TOOLS:
        return True
    command = _command(text, value)
    if command == text:  # not a shell command
        return False
    command = _HARMLESS_REDIRECT.sub(" ", command)
    if any(mark in command for mark in (">", "<<", "$(", "`")):
        return False
    reads = False
    for segment in _SEGMENT.split(command):
        words = segment.split()
        while words and _ASSIGNMENT.match(words[0]):
            words.pop(0)
        if not words or words[0] == "cd":
            continue
        program, arguments = words[0].rsplit("/", 1)[-1], words[1:]
        if program not in READ_ONLY_PROGRAMS:
            return False
        if program == "sed" and ("-n" not in arguments or any(word.startswith(("-i", "--in-place")) for word in arguments)):
            return False
        if program == "find" and _FIND_ACTIONS.intersection(arguments):
            return False
        reads = True
    return reads


def topic_tokens(text: str) -> set[str]:
    """The tokens of a text that can say something about its topic (see the module docstring)."""
    return {token for token in _tokens(text) - COMMON_BIGRAMS if token.isascii() or (len(token) > 1 and not token.endswith("一"))}


def _tokens(text: str) -> set[str]:
    found = set()
    for run in _TOKEN.findall(text.lower()):
        if run.isascii() or len(run) == 1:
            found.add(run)
        else:
            found.update(run[i:i + 2] for i in range(len(run) - 1))
    return found


def _time(value: str):
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _telling_tokens(text: str) -> set[str]:
    """Topic tokens that can tell one task from another: ``topic_tokens`` without device words (``GENERIC_WORDS``,
    with their CJK neighbours) and numbers."""
    return {token for token in topic_tokens(_GENERIC.sub(" ", text)) if not token.isdigit()}


# Plain acknowledgements and praise: like a follow-up for ``_keeps_turn`` and ``brief._bare_followup`` only (``_FOLLOWUP``
# also gates the pause rule).
_ACK = re.compile(r"谢谢|多谢|收到|明白|知道了|嗯|太好了|完美|\b(?:thank you|thanks?|got it|understood|sure|cool|great|perfect)\b",
                  re.IGNORECASE)


def _keeps_turn(text: str) -> bool:
    """A short reply that only acknowledges (好的, ok thanks) or asks about what was said (为什么证书没配置？): the owner
    has not moved on, so the assistant's texts before it are still what the next message may answer."""
    text = text.strip()
    return len(text) <= FOLLOWUP_CHARS and bool(_FOLLOWUP.match(text) or _ACK.match(text) or text.endswith(("?", "？")))


def _starts_task(text: str, request_tokens: set, owner_before: str, turn: deque, previous: str, when: str,
                 output: dict | None, commands: list[str]) -> bool:
    """``owner_before``: the owner's previous message in the task ("" when it is the request); ``turn``: the
    assistant's texts since the owner last moved on (``_keeps_turn``); ``output``: the task's latest tool output
    (None when it has none); ``commands``: the task's commands so far."""
    text = text.strip()
    short = len(text) <= FOLLOWUP_CHARS
    if short and _FOLLOWUP.match(text):
        return False
    before, after = _time(previous), _time(when)
    if before and after and (after - before).total_seconds() > GAP_SECONDS:
        return True
    if short:
        return False
    # After the cheap pause test: tokenising the texts (one at a time until one matches, each cut to its last
    # CONTEXT_CHARS) costs a few times CONTEXT_CHARS at most.
    new = topic_tokens(text) if output is not None and _failed(output) else _telling_tokens(text)
    if len(new & request_tokens) >= FOLLOWUP_SHARED:
        return False
    if any(len(new & _tokens(said[-CONTEXT_CHARS:])) >= FOLLOWUP_SHARED for said in (owner_before, *turn)):
        return False
    return not _names_command_values(text, commands)


def _names_command_values(text: str, commands: list[str]) -> bool:
    """Whether a user text follows up the task's commands (see ``segment_tasks``): it names a path or ``--flag`` and is
    shaped like a correction, or one of them appears whole in one of the latest ``COMMAND_WINDOW`` commands."""
    paths = [path.rstrip(".,:;!?") for path in _OWNER_PATH.findall(text)]
    values = [(path, r"(?<![\w.~/\\:-])", r"(?![\w.@%+=~/\\-])") for path in paths if len(path) > 1]
    values += [(flag, r"(?<![\w-])", r"(?![\w-])") for flag in _OWNER_FLAG.findall(text)]
    if not values:
        return False
    if _CORRECTION_SHAPE.search(text):
        return True
    whole = re.compile("|".join(before + re.escape(value) + after for value, before, after in values))
    return any(any(value in command for value, _, _ in values) and whole.search(command)
               for command in reversed(commands[-COMMAND_WINDOW:]))


def _link_recurring(tasks: list[dict], replies: dict) -> None:
    """Link "again" requests answered with "上次/last time" to the earlier task they repeat.

    The request must start with 再/重新/again or contain 再帮/帮我再/再来/再次/再给/再做/once more.
    The earlier task (request + tool commands) must share at least ``RECURRING_SHARED`` topic tokens
    with the request and reply together; device words and numbers (``GENERIC_WORDS``) do not count. Among
    those, the one sharing the most reply tokens wins, then the most request + reply tokens, then the most
    recent.
    """
    own = {}
    for task in tasks:
        reply = replies.get(task["index"], "")
        request = task["request"].strip()
        if not ((_AGAIN_START.match(request) or _AGAIN_INSIDE.search(request)) and _LAST_TIME.search(reply)):
            continue
        said = _telling_tokens(reply)
        asked = _telling_tokens(request) - said
        by_reply = {}  # reply tokens shared → earlier tasks; the request part is counted only where it can decide
        for earlier in range(task["index"]):
            if earlier not in own:
                own[earlier] = _tokens("\n".join([tasks[earlier]["request"], *tasks[earlier]["commands"]]))
            by_reply.setdefault(len(said & own[earlier]), []).append(earlier)
        for from_reply in sorted(by_reply, reverse=True):
            valid = [(shared, earlier) for earlier in by_reply[from_reply]
                     if (shared := from_reply + len(asked & own[earlier])) >= RECURRING_SHARED]
            if valid:
                task["recurring_of"] = max(valid)[1]  # most shared, then the most recent
                break


def _roots(tasks: list[dict]) -> dict[int, int]:
    """Task index → index of the first task in its recurring chain (links always point back)."""
    root = {}
    for task in tasks:
        link = task["recurring_of"]
        root[task["index"]] = task["index"] if link is None else root.get(link, link)
    return root


def _decode(text: str) -> tuple[str, object]:
    """(tool name, JSON-decoded arguments or None) of a ``"<tool name>\\n<arguments>"`` record."""
    name, _, arguments = text.partition("\n")
    try:
        return name, json.loads(arguments)
    except ValueError:
        return name, None


def _command(text: str, value: object = None) -> str:
    """The command of a tool-call record: decoded ``cmd``/``command``/``input``, else the raw text.

    ``value`` is the record's decoded arguments when the caller already has them.
    """
    if value is None:
        value = _decode(text)[1]
    if isinstance(value, dict):
        for key in ("cmd", "command", "input"):
            command = value.get(key)
            if isinstance(command, str):
                return command
            if isinstance(command, list) and command and all(isinstance(part, str) for part in command):
                if len(command) >= 3 and command[0].rsplit("/", 1)[-1] in _SHELLS and command[1] in ("-c", "-lc"):
                    return command[2]  # ["bash", "-lc", script]: the script is the command
                return shlex.join(command)
    return text


def _cap(text: str) -> str:
    return text if len(text) <= COMMAND_CHARS else text[:COMMAND_CHARS - 1] + "…"


def _script_paths(command: str) -> list[str]:
    """Script paths a command runs with python/python3/bash/sh."""
    return [match.group(2) for match in _RUN.finditer(command) if "/" in match.group(2) or "." in match.group(2)]


def _pair_outputs(messages: list[dict]) -> dict[int, int]:
    """Call position → output position: the output with the same tool_id, or the next output when the call has none."""
    pending, waiting, paired = {}, [], {}
    for position, message in enumerate(messages):
        if message["kind"] != "tool":
            continue
        tool_id = (message.get("metadata") or {}).get("tool_id") or ""
        if message["role"] == "assistant":
            if tool_id:
                pending[tool_id] = position
            else:
                waiting.append(position)
        elif message["role"] == "tool":
            if tool_id in pending:
                paired[pending.pop(tool_id)] = position
            for call in waiting:
                paired[call] = position
            waiting.clear()
    return paired


def _exit_failed(text: str) -> bool:
    return any(int(next(code for code in match.groups() if code is not None)) != 0 for match in _EXIT.finditer(text))


def _failed(output: dict) -> bool:
    text = output.get("text") or ""
    return bool((output.get("metadata") or {}).get("is_error")) or any(marker in text for marker in FAILURE_TEXT) or _exit_failed(text)


def _output_body(text: str) -> str:
    """Strip Codex wrappers: JSON ``{"output": …}`` or a short header ending in an ``Output:`` line."""
    if text.startswith("{"):
        try:
            value = json.loads(text)
        except ValueError:
            value = None
        if isinstance(value, dict) and isinstance(value.get("output"), str):
            return value["output"]
    header = _OUTPUT_HEADER.match(text)
    return text[header.end():] if header else text


def _heredocs(command: str) -> list[tuple[str, str]]:
    """(path, content) for each heredoc that writes a whole file: ``cat > path <<EOF`` or ``tee path <<EOF``."""
    lines, found, i = command.split("\n"), [], 0
    while i < len(lines):
        marker = _HEREDOC.search(lines[i])
        if not marker:
            i += 1
            continue
        strip = "\t" if marker.group(1) else ""
        end = i + 1
        while end < len(lines) and lines[end].lstrip(strip) != marker.group(3):
            end += 1
        target = _CAT_WRITE.search(lines[i]) or _TEE.search(lines[i])
        if target and end < len(lines):
            found.append((target.group(2), "".join(line.lstrip(strip) + "\n" for line in lines[i + 1:end])))
        i = end + 1
    return found


def _added_files(command: str) -> list[tuple[str, str]]:
    """(path, content) for each ``*** Add File:`` section of an apply_patch text."""
    found, path, body = [], None, []
    for line in command.split("\n"):
        if path is not None and line.startswith("+"):
            body.append(line[1:] + "\n")
            continue
        if path is not None:
            found.append((path, "".join(body)))
            path = None
        if line.startswith(_ADD_FILE):
            path, body = line[len(_ADD_FILE):].strip(), []
    if path is not None:
        found.append((path, "".join(body)))
    return found


def _modified_paths(name: str, value: object, command: str) -> list[str]:
    """Paths a tool call changes without rewriting them whole (edits, patches, appends, in-place sed)."""
    paths = []
    if name in ("Edit", "MultiEdit") and isinstance(value, dict) and isinstance(value.get("file_path"), str):
        paths.append(value["file_path"])
    if _UPDATE_FILE in command:
        paths += [line[len(_UPDATE_FILE):].strip() for line in command.split("\n") if line.startswith(_UPDATE_FILE)]
    if ">>" in command:
        paths += [match.group(2) for match in _APPEND.finditer(command)]
    if "tee" in command:
        paths += [match.group(2) for match in _TEE_APPEND.finditer(command)]
    if "sed" in command:
        for match in _SED.finditer(command):
            words = match.group(1).split()
            if len(words) > 1 and any(word.startswith("-i") or word.startswith("--in-place") for word in words):
                paths.append(words[-1].strip("'\""))
    return paths


def _same_path(a: str, b: str) -> bool:
    a, b = a.removeprefix("./"), b.removeprefix("./")
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def _script_sources(messages: list[dict], paired: dict[int, int], wanted: dict[str, int]) -> dict[str, tuple[int, str, bool]]:
    """Script path → (ordinal, full content, possibly stale) of its latest copy at or before its run in ``wanted``."""
    found, changes, last = {}, [], max(wanted.values())
    for position, message in enumerate(messages):
        if message["ordinal"] > last:
            break
        if message["role"] != "assistant" or message["kind"] != "tool":
            continue
        text, ordinal = message.get("text") or "", message["ordinal"]
        name, value = _decode(text)
        command, sources = _command(text, value), []
        if name == "Write" and isinstance(value, dict) and isinstance(value.get("file_path"), str) and isinstance(value.get("content"), str):
            sources.append((ordinal, value["file_path"], value["content"]))  # Claude Code's Write tool
        if "<<" in command:
            sources += [(ordinal, path, content) for path, content in _heredocs(command)]
        if _ADD_FILE in command:
            sources += [(ordinal, path, content) for path, content in _added_files(command)]
        changes += [(ordinal, path) for path in _modified_paths(name, value, command)]
        read = _CAT_READ.fullmatch(command)
        if read and position in paired:
            output = messages[paired[position]]
            body = _output_body(output.get("text") or "")
            if not ((output.get("metadata") or {}).get("is_error") or _exit_failed(output.get("text") or "") or body.startswith("cat: ")):
                sources.append((output["ordinal"], read.group(2), body))
        for source_ordinal, path, content in sources:
            for script, run in wanted.items():
                if source_ordinal <= run and _same_path(path, script) and source_ordinal >= found.get(script, (-1, ""))[0]:
                    found[script] = (source_ordinal, content)
    return {script: (ordinal, content, any(ordinal < changed < wanted[script] and _same_path(path, script) for changed, path in changes))
            for script, (ordinal, content) in found.items()}
