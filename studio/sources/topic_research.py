"""Conversation-scoped fact provenance and the task-local PPT Master source pair."""

import hashlib
import json
import os
import re
import shutil
import stat
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from secrets import token_hex
from urllib.parse import urlsplit


SCHEMA = "ppt-master.fact-provenance.v1"
TOOL = "studio_record_research"
RECEIPT_EVENT = "studio_research_receipt"
RECEIPT_DIRECTORY = Path(".studio-inputs/research")
_SEARCH_BUDGET = (4, 8)
# An explicit prohibition includes URL conversion and image search. Historical
# "闭卷" jobs could still include URLs supplied as part of the source corpus.
_LOCAL_ONLY = re.compile(
    r"(?:仅|只)(?:限|能|可|允许)?(?:基于|根据|依据|使用|用|参考|来自)?\s*"
    r"(?:(?:我|用户|已|所|本次|提供的?|上传的?|所附的?){0,4}(?:附件|上传材料|本地文件|所给资料|素材包)"
    r"|(?:我|用户|已|刚|本次){0,4}(?:提供的?|上传的?|所附的?|随附的?|所给的?)(?:材料|资料|文件|文档|内容|文本|原文))"
    r"|(?:不(?:允许|需要|可|能|要|得|许|准|必|用)?|禁止|请勿|无需|无须|切勿)\s*"
    r"(?:再|自动|主动|自行|自主|进行|任何){0,3}\s*(?:联网|上网|外查|网络搜[索图]|使用外部资料)"
    r"|\b(?:no (?:internet|web|external research|outside sources)|"
    r"(?:do not|don't) (?:browse|search the web|use outside sources)|use only (?:the |my )?(?:provided|attached|uploaded) (?:sources|materials|files))\b",
    re.IGNORECASE,
)
_CLOSED = re.compile(
    r"闭卷|(?:仅|只)(?:能|可|允许)?(?:基于|根据|依据|使用|用|参考|来自)(?:我|用户|所提|给定|这份|该|原|以上|下列|上传|所附|随附|提供|所给)[^，。\n]{0,12}(?:材料|资料|文件|文档|内容|文本|原文)"
    r"|(?:不要|不得|不许|禁止|无需|无需再|不需要|不用|请勿)\s*(?:再)?(?:联网|上网|网搜|外查|搜索|外部补充|补充外部|外部资料)"
    r"|\b(?:closed[- ](?:book|corpus)|no (?:internet|web|external research|outside sources)|"
    r"(?:do not|don't) (?:browse|search the web|use outside sources)|use only (?:the |my )?(?:provided|attached|uploaded) (?:sources|materials|files))\b",
    re.IGNORECASE,
)
_CONFIRMATION_MESSAGES = (
    "我确认了制作目标和模板选择，请提出完整的制作方案。",
    "我确认了这份修订方案，请修改。",
    "我确认了这份制作方案，请开始制作。",
    "请按闭卷要求重新制定逐页方案，只使用我已提交的材料。",
)


def version(job):
    """Persisted on the conversation. A runtime flag must never re-route old turns."""
    value = job.get("researchVersion")
    return value if type(value) is int and value in (1, 2) else 0


def local_only(job):
    return (job.get("localOnlyResearch") is True or (job.get("options") or {}).get("researchBoundary") == "closed"
            or any(_LOCAL_ONLY.search(job.get(key) or "") for key in ("prompt", "titlePrompt")))


def closed(job):
    return (job.get("researchBoundary") == "closed" or local_only(job)
            or (bool(_CLOSED.search(job.get("titlePrompt") or job.get("prompt") or ""))
                and not requests_public_evidence(job)))


def stage(job):
    if closed(job) or job.get("mode") not in {"dialog", "doc"} or job.get("postprocess") or job.get("exportSource"):
        return None
    return "identify" if job.get("agentPhase") == "goal" else "research"


def inherited(job):
    if closed(job):
        return None
    data = job.get("research")
    if isinstance(data, dict) and data.get("schema") == SCHEMA and isinstance(data.get("facts"), list):
        return data
    return None


def policy_config(job, *, used=None):
    data = inherited(job) or {}
    return {"mode": stage(job), "facts": data.get("facts", []), "queries": data.get("queries", []),
            "limits": dict(zip(("searching", "fetching"), _SEARCH_BUDGET, strict=True)),
            "used": used or {}, "receiptDirectory": RECEIPT_DIRECTORY.as_posix()}


def fact_ids(job):
    return [fact["fact_id"] for fact in (inherited(job) or {}).get("facts", [])]


def _plain(value, length):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:length]


def _public_url(value):
    if not isinstance(value, str) or len(value) > 2000 or any(char.isspace() for char in value):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in {"http", "https"} and bool(parsed.hostname) and parsed.username is None and parsed.password is None
    except ValueError:
        return False


def conversation_input(job):
    """Return genuine user text, with compatibility for turns saved before action metadata."""
    action = job.get("agentAction")
    prompt = job.get("prompt") or ""
    if action == "message" or (action is None and not prompt.startswith(_CONFIRMATION_MESSAGES)):
        return prompt
    return ""


def _conversational_material(job):
    yield job.get("titlePrompt") or ""
    yield conversation_input(job)
    yield job.get("confirmedMaterial") or ""
    for turn in job.get("context") or ():
        if not isinstance(turn, dict) or turn.get("role") != "user":
            continue
        yield conversation_input({"agentAction": turn.get("agentAction"), "prompt": turn.get("text")})
        yield turn.get("confirmedMaterial") or ""


def _read_text_resilient(path):
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8-sig", errors="replace")


def _gap_key(gap):
    return unicodedata.normalize("NFKC", str(gap or "")).strip().casefold()


def _material_paths(job, work):
    prepared_sources = job.get("preparedSources") or {}
    names = set(job.get("sources") or ())
    names.update(prepared_sources.values())
    names.update((job.get("preparedWeb") or {}).values())
    root = work.resolve()
    files = {}
    workspace = job.get("workspace")
    for name in sorted(names):
        relative = Path(name)
        if (relative.is_absolute() or ".." in relative.parts
                or relative.suffix.lower() not in {".md", ".txt", ".csv", ".tsv"}):
            continue
        path = root / relative
        try:
            if path.resolve() == path and stat.S_ISREG(path.lstat().st_mode):
                files[name] = path
                if workspace:
                    files.setdefault(f"projects/{workspace}/sources/{relative.name}", path)
        except OSError:
            continue
    for orig, converted in prepared_sources.items():
        if converted in files:
            files.setdefault(orig, files[converted])
    return files


def material_snapshot(job, work):
    """Freeze submitted texts in the task's read-only directory before the author starts."""
    files = _material_paths(job, work)
    if not files:
        return {}
    directory = work / RECEIPT_DIRECTORY / "materials"
    directory.mkdir(parents=True, exist_ok=True)
    snapshot = {}
    seen = {}
    for name, path in files.items():
        key = str(path)
        if key not in seen:
            dest = directory / f"{len(seen)}.txt"
            shutil.copyfile(path, dest)
            seen[key] = dest
        snapshot[name] = seen[key]
    return snapshot


# These expressions interpret source instructions and scope assertions, not subject matter.
_PUBLIC_OBJECT = r"(?:公开|外部|权威|第三方|原始)[\w ]{0,14}?(?:材料|来源|数据|证据|报告|资料|链接)"
_PUBLIC_ACTION = r"(?:网搜|联网查证|网上查证)"
_CITATION_ACTION = r"(?:引用|援引|查找|检索|使用|参考|列出|给出|注明|补充|提供)"
_NO_CITATION = (rf"(?:不(?:必|用|要|须|应当?|得|许|需(?:要)?|要求)|非(?:要|必须)|无需|无须|"
                rf"请勿|切勿|禁止|避免|不(?={_CITATION_ACTION}|联网|网搜))")
_ENGLISH_PUBLIC = r"\b(?:public|external|outside|independent|third.party)\s+(?:data|sources?|reports?|evidence)\b"
_ENGLISH_NO_CITATION = (
    r"\b(?:no need to|do not|don't|does not|doesn't|not required to|must not|should not|need not|without)\b"
)
_PUBLIC_INSTRUCTION = re.compile(
    # Consume affirmative and negative instructions independently, including when both occur in one clause.
    rf"{_NO_CITATION}.{{0,28}}?(?:{_PUBLIC_ACTION}|{_PUBLIC_OBJECT})"
    rf"|{_ENGLISH_NO_CITATION}.{{0,60}}?{_ENGLISH_PUBLIC}"
    rf"|(?P<required>(?:须|需(?:要)?|必须|请|要求|务必|应当)(?:(?!{_NO_CITATION}).){{0,28}}?{_PUBLIC_OBJECT}"
    rf"|(?:^\s*|(?:并|再|然后|另外|同时|还要|至少|但)\s*)"
    rf"(?:(?:为|对|按|从|针对|就)(?:(?!{_NO_CITATION}).){{0,16}}?)?{_CITATION_ACTION}"
    rf"(?:(?!{_NO_CITATION}).){{0,14}}?{_PUBLIC_OBJECT}"
    rf"|{_PUBLIC_ACTION}"
    rf"|\b(?:must|please|require[sd]?|need to|use|find|cite|reference)\b"
    rf"(?:(?!{_ENGLISH_NO_CITATION}).){{0,60}}?{_ENGLISH_PUBLIC})",
    re.IGNORECASE,
)
_INTERNAL_ONLY = re.compile(
    r"仅(?:限)?[^，。]{0,12}(?:内部|院内|本院|店内|厂内|校内|台账)"
    r"|(?:公司|团队|组织)(?:内部)?(?:放假|假期|排班|日程|日历|安排)"
    r"|\b(?:internal[ -]only|internal (?:schedule|notice|planning)|private agenda)\b",
    re.IGNORECASE,
)
_REQUEST_OPEN = re.compile(
    r"^(?:请|帮我|能否|可否|我想|(?:分析|比较|评估)(?!显示|表明|结果|得出|发现)"
    r"|(?:please|can you|could you|i want you to|create|compare|analyse|analyze|prepare)\b)",
    re.IGNORECASE,
)
_FICTIONAL = re.compile(r"纯?虚构|架空|\b(?:fictional|made[ -]up|imaginary)\b", re.IGNORECASE)
_PUNCTUATION = str.maketrans({
    "“": '"', "”": '"', "「": '"', "」": '"', "‘": "'", "’": "'", "『": "'", "』": "'", "−": "-",
})


def _normalized_excerpt(value):
    # Width/typographic variants are equivalent. Compatibility decomposition
    # of superscripts and subscripts would alter units and formulas.
    def normalize_run(match):
        return "".join(char if unicodedata.decomposition(char).startswith(("<super>", "<sub>"))
                       else unicodedata.normalize("NFKC", char) for char in match[0])

    text = re.sub(r"[^\x00-\x7F]+", normalize_run, value)
    text = " ".join(unicodedata.normalize("NFC", text).translate(_PUNCTUATION).split())
    return re.sub(r"""\s*([:"',;!?。])\s*""", r"\1", text)


def _contains_excerpt(document, excerpt):
    text = _normalized_excerpt(document)
    candidates = [excerpt]
    if len(excerpt) > 2 and excerpt[0] == excerpt[-1] and excerpt[0] in ('"', "'"):
        candidates.append(excerpt[1:-1])
    for candidate in candidates:
        if sum(char.isalnum() for char in candidate) < 4:
            continue
        # A substring must not drop a sign or split the leading/trailing
        # number. In particular 4.5 cannot cite -4.5 or 14.5.
        start = r"(?<![\d.+-])" if candidate[0].isdigit() else ""
        end = r"(?!\d|\.\d|[%‰])" if candidate[-1].isdigit() else ""
        if re.search(start + re.escape(candidate) + end, text):
            return True
    return False


def _material_excerpt(job, raw, materials):
    source = raw.get("source")
    excerpt = _plain(raw.get("excerpt"), 400)
    source = source.strip() if isinstance(source, str) else ""
    if not source or not excerpt:
        return None
    if source.casefold() == "conversation":
        source = "conversation"
        documents = _conversational_material(job)
    else:
        normalized_source = source.removeprefix("./")
        path = (materials.get(source) or materials.get(normalized_source)
                or next((p for k, p in materials.items() if k.endswith("/" + Path(normalized_source).name)
                         or Path(k).name == normalized_source), None))
        try:
            documents = (_read_text_resilient(path),) if path else ()
        except OSError:
            return None
    needle = _normalized_excerpt(excerpt)
    for document in documents:
        if not isinstance(document, str) or not _contains_excerpt(document, needle):
            continue
        if source != "conversation" or _supports_conversation_basis(job, raw, needle, document):
            return source, excerpt
    return None


def _supports_conversation_basis(job, raw, excerpt, document):
    # A supplied statement can be qualitative or written in any language.
    # Inspect its enclosing clause so a fragment of a bare request cannot
    # become supporting material just by dropping the request verb.
    if job.get("confirmedMaterial") and _contains_excerpt(job["confirmedMaterial"], excerpt):
        return True
    if raw.get("kind") == "no_external_facts":
        scope = raw.get("scope")
        if job.get("confirmedKnowledgeScope") == scope and scope in ("internal", "fictional"):
            return True
        if (scope == "internal" and _INTERNAL_ONLY.search(excerpt)
                or scope == "fictional" and _FICTIONAL.search(excerpt)):
            return True
    clauses = re.split(r"[\r\n]+|(?<=[。！？；!?])|(?<=\.)(?=\s|$)", document)
    for clause in clauses:
        text = _normalized_excerpt(clause).strip("\"' ")
        if sum(char.isalnum() for char in text) >= 8 and not _REQUEST_OPEN.match(text):
            if _contains_excerpt(clause, excerpt) or _contains_excerpt(excerpt, text):
                return True
    return False


def requests_public_evidence(job):
    for value in _conversational_material(job):
        if not isinstance(value, str):
            continue
        for clause in re.split(r"[,，。；;！？!?\r\n]+|(?<=\.)(?=\s|$)", value):
            if any(match.group("required") for match in _PUBLIC_INSTRUCTION.finditer(clause)):
                return True
    return False


def _sufficiency_basis(job, raw, materials):
    if requests_public_evidence(job):
        raise ValueError("用户要求公开证据。请登记已查证的公开来源，或报告尚未解决的缺口。")
    if not isinstance(raw, dict) or not (reason := _plain(raw.get("reason"), 800)):
        raise ValueError("材料充分回执缺少依据说明。")
    if not (support := _material_excerpt(job, raw, materials)):
        raise ValueError("摘录未在实际用户材料中找到可核对的支撑。请引用完整的材料内容，并核对来源、原文、数值和单位。")
    source, excerpt = support
    kind = raw.get("kind")
    basis = {"kind": kind, "source": source, "excerpt": excerpt, "reason": reason}
    if kind == "provided":
        return basis
    scope = raw.get("scope")
    if kind == "no_external_facts" and (scope == "internal" or scope == "fictional" and (
            _FICTIONAL.search(excerpt) or job.get("confirmedKnowledgeScope") == scope)):
        return {**basis, "scope": scope}
    raise ValueError("免查回执须对应内部材料或用户明确限定的虚构范围。")


def merge(job, result, *, work=None, materials=None, today=None):
    """Accept a typed receipt emitted by the Research tool after validating fetched excerpts."""
    if stage(job) != "research" or not isinstance(result, str):
        raise ValueError("本轮未启用外部事实取证。")
    receipt = json.loads(result)
    if not isinstance(receipt, dict) or receipt.get("schema") != "ppt-studio.research-receipt.v1":
        raise ValueError("事实取证回执无效。")
    outcome = receipt.get("outcome")
    if outcome not in {"verified", "sufficient", "unavailable"}:
        raise ValueError("事实取证的覆盖状态无效。")
    if not isinstance(receipt.get("facts"), list) or not isinstance(receipt.get("gaps"), list):
        raise ValueError("事实取证回执缺少事实或缺口清单。")
    previous = inherited(job) or {}
    basis = None
    if outcome == "sufficient":
        if receipt["facts"]:
            raise ValueError("材料充分回执须保留空的外部事实表。")
        if materials is None:
            materials = _material_paths(job, work) if work is not None else {}
        basis = _sufficiency_basis(job, receipt.get("basis"), materials)
        if basis["kind"] == "no_external_facts" and receipt["gaps"]:
            raise ValueError("本轮仍有待查证缺口。请登记已核实事实，或报告尚未解决的缺口。")
    facts = [dict(row) for row in previous.get("facts", []) if isinstance(row, dict) and row.get("fact_id")]
    gaps = {_gap_key(row["gap"]): dict(row) for row in previous.get("gaps", []) if isinstance(row, dict) and row.get("gap")}
    current_gaps = set()
    date = today or datetime.now(timezone.utc).date().isoformat()
    for row in receipt["gaps"]:
        if not isinstance(row, dict):
            raise ValueError("事实缺口格式无效。")
        gap = _plain(row.get("gap"), 240)
        status = row.get("status")
        if not gap or status not in {"covered", "unresolved"}:
            raise ValueError("事实缺口格式无效。")
        key = _gap_key(gap)
        current_gaps.add(key)
        # Keep the original heading used by previously registered facts.
        gaps[key] = {"gap": gaps.get(key, {}).get("gap", gap), "status": status}
    for row in receipt["facts"]:
        if not isinstance(row, dict):
            raise ValueError("已查证事实格式无效。")
        url = row.get("source_url")
        claim, title, excerpt, gap = (_plain(row.get(key), limit) for key, limit in (
            ("claim", 420), ("source_title", 200), ("excerpt", 400), ("gap", 240),
        ))
        gap_id = _gap_key(gap)
        if not all((claim, title, excerpt, gap)) or not _public_url(url) or gap_id not in gaps:
            raise ValueError("已查证事实须对应已登记缺口和已抓取来源。")
        fact = {"claim": claim, "source_title": title, "source_url": url, "classification": "external",
                "retrieved_at": date, "excerpt": excerpt, "gap": gaps[gap_id]["gap"]}
        if row.get("dimension") in ("benchmark", "case", "economics", "insight"):
            fact["dimension"] = row["dimension"]
        if conflict := _plain(row.get("conflict"), 400):
            fact["conflict"] = conflict
        if correction := row.get("corrects"):
            index = next((i for i, old in enumerate(facts) if old["fact_id"] == correction), None)
            if index is None:
                raise ValueError("更正的事实编号不存在。")
            facts[index] = {"fact_id": correction, **fact}
        elif not any(old["claim"].casefold() == claim.casefold() and old["source_url"] == url for old in facts):
            number = len(facts) + 1
            if version(job):
                reserved = (job.get("researchPlan") or {}).get("evidence", {})
                number = max((int(ref[1:]) + 1 for ref in reserved if re.fullmatch(r"F\d+", ref)), default=number)
            facts.append({"fact_id": f"F{number:03d}", **fact})
    evidenced = {_gap_key(fact["gap"]) for fact in facts}
    for key, gap in gaps.items():
        if gap["status"] != "covered" or key in evidenced or gap.get("coveredBy") == "provided":
            continue
        if basis and basis["kind"] == "provided" and key in current_gaps:
            gap["coveredBy"] = "provided"
        else:
            gap["status"] = "unresolved"
    if len(facts) > 120 or len(gaps) > 120:
        raise ValueError("已达到本会话的事实清单上限。")
    queries = receipt.get("queries")
    if not isinstance(queries, list) or any(not isinstance(query, str) for query in queries):
        raise ValueError("检索回执格式无效。")
    return {"schema": SCHEMA, "topic": _plain(receipt.get("topic"), 240) or previous.get("topic") or "主题事实",
            "baseline": _plain(receipt.get("baseline"), 800) or previous.get("baseline") or "未提供事实基线。",
            "outcome": outcome, "gaps": list(gaps.values()), "facts": facts,
            "basis": basis, "evidenceUsed": bool(current_gaps & evidenced),
            "queries": list(dict.fromkeys([*previous.get("queries", []), *queries]))[-60:]}


def plan_status(job, *, replied, reset_goal):
    """Prevent a fact-dependent outline from being confirmed before its research decision."""
    if job.get("agentPhase") not in {"design", "revise"} or reset_goal or not replied or stage(job) != "research":
        return None
    return decision_status(job)


def decision_status(job):
    if stage(job) != "research":
        return None
    data = inherited(job) or {}
    if not job.get("researchRecorded"):
        return job.get("researchRejected") or "本轮尚未完成事实核对。请重试，或补充可用于本轮的原始材料。"
    if data.get("outcome") == "unavailable" or any(row["status"] == "unresolved" for row in data.get("gaps", ())):
        return "有影响方案的事实缺口未能查证。请补充权威链接或原始材料，再继续生成逐页方案。"
    if data.get("outcome") == "verified" and data.get("evidenceUsed") is True:
        return None
    if data.get("outcome") == "sufficient" and data.get("basis") and not requests_public_evidence(job):
        return None
    return "本轮方案缺少可核对的事实依据。请补充原始材料，或说明本次方案为何无需外部事实。"


def reusable_proposal(job):
    if job.get("agentPhase") != "design":
        return None
    for turn in reversed(job.get("context") or ()):
        if turn.get("role") == "agent":
            proposal = turn.get("proposal")
            if (turn.get("phase") == "design" and turn.get("ready") and isinstance(proposal, dict)
                    and proposal.get("kind") == "design" and turn.get("closedResearch", False) == closed(job)):
                return turn
            break
    return None


def source_paths(job, folder):
    scope = job.get("conversationRoot") or job.get("researchScope") or job["id"]
    token = hashlib.sha256(scope.encode()).hexdigest()[:16]
    return tuple(folder / f"studio_{token}_research{suffix}" for suffix in (".md", ".facts.json"))


def _markdown_value(text):
    return re.sub(r"(?i)(?:https?://|www\.)\S+", "[链接见事实清单]", text)


def _write(directory, name, payload):
    try:
        mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(mode):
            raise ValueError("研究资料路径不是常规文件。")
    temporary = f".evidence-{token_hex(8)}"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
    except BaseException:
        os.unlink(temporary, dir_fd=directory)
        raise


def materialize(job, folder, root):
    """Write the provenance pair as ordinary source files, never fetching `source_url` values."""
    data = inherited(job)
    if not data or not data["facts"]:
        return {}
    if not folder.is_relative_to(root) or ".." in folder.relative_to(root).parts:
        raise ValueError("研究资料目录不在本次任务工作区。")
    markdown, provenance = source_paths(job, folder)
    brief = ["## Research Brief", "", f"主题：{data['topic']}", f"已有材料：{data['baseline']}", ""]
    for row in data["gaps"]:
        brief.extend((f"### {_markdown_value(row['gap'])}", ""))
        for fact in (fact for fact in data["facts"] if fact["gap"] == row["gap"]):
            brief.append(f"- [{fact['fact_id']}] {_markdown_value(fact['claim'])}")
            if fact.get("conflict"):
                brief.append(f"  - 材料差异：{_markdown_value(fact['conflict'])}")
        if row["status"] == "unresolved":
            brief.append("- 尚无足够的可靠证据支持本缺口。")
        elif row.get("coveredBy") == "provided":
            brief.append("- 本缺口由用户材料覆盖，沿用相应原始资料。")
        brief.append("")
    payloads = {
        markdown: "\n".join(_markdown_value(line) for line in brief).encode(),
        provenance: (json.dumps({key: data[key] for key in ("schema", "topic", "facts")}, ensure_ascii=False, indent=2) + "\n").encode(),
    }
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root.resolve(), flags)
    try:
        for component in folder.relative_to(root).parts:
            try:
                os.mkdir(component, mode=0o700, dir_fd=directory)
            except FileExistsError:
                pass
            child = os.open(component, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        for path, payload in payloads.items():
            _write(directory, path.name, payload)
    finally:
        os.close(directory)
    return {path: hashlib.sha256(payload).hexdigest() for path, payload in payloads.items()}
