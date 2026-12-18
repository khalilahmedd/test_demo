"""Bounded source capture and local structural analysis without executing code.

ZIP members are inspected in memory and never extracted. Python declarations and
imports use its AST; other supported declarations are explicitly lexical, with
no type resolution or claim of runtime reachability. Captured UTF-8 source keeps
its exact bytes and newlines. Retrieval returns traceable, bounded source ranges.
"""
import ast
import bisect
import hashlib
import io
import json
import posixpath
import re
import stat
import zipfile

from .provider import MAX_ARCHIVE_BYTES, SourceError, safe_subpath

MAX_EXPANDED_BYTES = 32 * 1024 * 1024
MAX_ENTRIES = 2000
MAX_FILES = 500
MAX_FILE_BYTES = 512 * 1024
MAX_CAPTURE_BYTES = 20 * 1024 * 1024
MAX_NODES = 1000
MAX_EDGES = 2500
MAX_SYMBOLS = 100
MAX_EXCLUDED_PATHS = 1000
MAX_RANGE_BYTES = 6000
EXTENSIONS = {
    ".py": "python", ".pyi": "python", ".java": "java",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".php": "php", ".cs": "csharp",
    ".go": "go", ".rb": "ruby", ".rs": "rust", ".c": "c", ".h": "c",
    ".cc": "cpp", ".cpp": "cpp", ".hpp": "cpp", ".kt": "kotlin", ".kts": "kotlin",
    ".scala": "scala", ".swift": "swift", ".sql": "sql", ".graphql": "graphql", ".gql": "graphql",
    ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".xml": "xml", ".toml": "toml",
    ".ini": "config", ".cfg": "config", ".conf": "config", ".properties": "config",
    ".md": "markdown", ".rst": "text", ".txt": "text", ".html": "html", ".htm": "html",
    ".css": "css", ".scss": "css", ".vue": "vue", ".svelte": "svelte",
    ".sh": "shell", ".bash": "shell", ".ps1": "powershell", ".bat": "batch", ".cmd": "batch",
}
SPECIAL_NAMES = {"dockerfile": "dockerfile", "makefile": "makefile", "cmakelists.txt": "cmake",
                 "gemfile": "ruby", "rakefile": "ruby", "jenkinsfile": "groovy"}
EXCLUDED_DIRS = {".git", ".hg", ".svn", "node_modules", "vendor", ".venv", "venv", "env",
                 "__pycache__", ".gradle", ".m2", ".idea", ".vscode", "dist", "build", "target",
                 "coverage", ".next", ".nuxt", ".cache", ".terraform", "bin", "obj"}
SECRET_NAMES = {".npmrc", ".pypirc", ".netrc", ".git-credentials", "credentials", "credentials.json",
                "secrets.json", "secrets.yaml", "secrets.yml", "id_rsa", "id_ed25519", "id_dsa",
                "kubeconfig", "config.json"}  # config.json is only excluded under .docker below.
SECRET_EXTENSIONS = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx"}
LEXICAL_LANGUAGES = {"java", "javascript", "typescript", "php", "csharp"}
SOURCE_LIMITS = [
    "Static source capture only; repository files, build scripts, hooks and tests were not executed.",
    "Python declarations/imports use the standard-library AST. Java, JavaScript, TypeScript, PHP and C# declarations are lexical approximations, without type resolution.",
    "No call graph, runtime reachability, authorization behavior, vulnerability confirmation or SAST/SCA scan is established by this index.",
    "Submodule content and Git LFS objects are not fetched. Dependency, build, binary and common secret-file paths are excluded; embedded secrets may remain in source text.",
]


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _file_id(path):
    return "file:" + _sha(path.encode("utf-8"))[:24]


def _symbol_id(path, symbol):
    value = path + "\0" + symbol["kind"] + "\0" + symbol["name"] + "\0" + str(symbol["line"])
    return "symbol:" + _sha(value.encode("utf-8"))[:24]


def _path(value, directory=False):
    if directory:
        value = value[:-1] if value.endswith("/") else value
    if (not isinstance(value, str) or not value or len(value) > 512 or value != value.strip()
            or value.startswith("/") or "\\" in value or ":" in value
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
            or any(part in {"", ".", ".."} for part in value.split("/"))):
        raise SourceError("SOURCE_ARCHIVE_PATH_INVALID")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise SourceError("SOURCE_ARCHIVE_PATH_INVALID") from None
    return value


def _excluded(path):
    parts = path.lower().split("/")
    name = parts[-1]
    if any(part in EXCLUDED_DIRS for part in parts[:-1]):
        return True
    if name == ".env" or name.startswith(".env.") or name.endswith((".min.js", ".min.css", ".map")):
        return True
    if name in SECRET_NAMES - {"config.json"} or (name == "config.json" and ".docker" in parts):
        return True
    if posixpath.splitext(name)[1] in SECRET_EXTENSIONS or any(part in {".ssh", ".aws", ".gnupg"} for part in parts[:-1]):
        return True
    return False


def _language(path):
    name = posixpath.basename(path).lower()
    return SPECIAL_NAMES.get(name) or EXTENSIONS.get(posixpath.splitext(name)[1])


def _lines(text):
    # Only source newline forms count; Unicode separators within a literal are
    # not source line breaks. CRLF and CR are retained rather than normalized.
    values = re.findall(r"[^\r\n]*(?:\r\n|\r|\n|$)", text)
    return [value for value in values if value] or [""]


def _python_symbols(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, MemoryError, RecursionError):
        return [], [], "Python syntax could not be parsed; this file is indexed as text only."
    found, imports = [], []
    pending = [(tree, "")]
    while pending:
        node, prefix = pending.pop()
        child_prefix = prefix
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = (prefix + "." if prefix else "") + node.name
            child_prefix = name
            start = min([node.lineno] + [item.lineno for item in getattr(node, "decorator_list", [])])
            if len(found) <= MAX_SYMBOLS:
                found.append({"name": name[:160], "kind": "class" if isinstance(node, ast.ClassDef) else "function",
                              "line": start, "end_line": node.end_lineno or node.lineno, "evidence": "static"})
        elif isinstance(node, ast.Import) and len(imports) < 500:
            imports.extend((alias.name, 0, node.lineno) for alias in node.names[:500 - len(imports)])
        elif isinstance(node, ast.ImportFrom) and len(imports) < 500:
            if node.module:
                imports.append((node.module, node.level, node.lineno))
            else:
                imports.extend((alias.name, node.level, node.lineno)
                               for alias in node.names[:500 - len(imports)] if alias.name != "*")
        pending.extend((child, child_prefix) for child in reversed(list(ast.iter_child_nodes(node))))
    found.sort(key=lambda item: (item["line"], item["end_line"], item["name"]))
    limitation = "Symbol index truncated to the first 100 declarations in a file." if len(found) > MAX_SYMBOLS else None
    return found[:MAX_SYMBOLS], imports, limitation


def _masked(text, keep_strings=False):
    """Replace comments/string interiors with spaces, retaining source offsets.

    This is a lexical aid, not a parser. Regex literals, interpolation and complex
    heredoc/template syntax can reduce declaration accuracy; results are inferred.
    """
    result = list(text)
    index, length = 0, len(text)
    while index < length:
        start = index
        if text.startswith("//", index):
            end = text.find("\n", index + 2)
            index = length if end < 0 else end
        elif text.startswith("/*", index):
            end = text.find("*/", index + 2)
            index = length if end < 0 else end + 2
        elif text[index] in "\"'`":
            quote = text[index]
            triple = text.startswith(quote * 3, index) and quote != "`"
            delim = quote * 3 if triple else quote
            index += len(delim)
            while index < length:
                if text[index] == "\\":
                    index += 2
                    continue
                if text.startswith(delim, index):
                    index += len(delim)
                    break
                index += 1
            if keep_strings:
                continue
        else:
            index += 1
            continue
        for offset in range(start, min(index, length)):
            if text[offset] not in "\r\n":
                result[offset] = " "
    return "".join(result)


def _lexical_symbols(text, language):
    masked = _masked(text)
    brace_ends, stack = {}, []
    for index, char in enumerate(masked):
        if char == "{":
            stack.append(index)
        elif char == "}" and stack:
            brace_ends[stack.pop()] = index
    line_starts = [0] + [match.end() for match in re.finditer(r"\r\n|\r|\n", text)]
    class_pattern = re.compile(r"\b(?:class|interface|enum|record|trait)[ \t]{1,20}([A-Za-z_$][\w$]{0,159})[^;{}]{0,1000}\{")
    patterns = [(class_pattern, "class")]
    if language in {"javascript", "typescript", "php"}:
        patterns.append((re.compile(r"\b(?:async[ \t]{1,20})?function[ \t]{0,20}\*?[ \t]{0,20}&?[ \t]{0,20}([A-Za-z_$][\w$]{0,159})[ \t]{0,20}\([^;{}]{0,2000}\)[ \t\r\n]{0,100}(?::[^;{}]{1,300})?\{"), "function"))
    if language in {"javascript", "typescript"}:
        patterns.extend([
            (re.compile(r"\b(?:const|let|var)[ \t]{1,20}([A-Za-z_$][\w$]{0,159})[ \t]{0,20}=[ \t]{0,20}(?:async[ \t]{1,20})?(?:\([^;{}]{0,2000}\)|[A-Za-z_$][\w$]{0,159})[ \t]{0,20}(?::[^={};]{1,300})?=>[ \t\r\n]{0,100}\{"), "function"),
            (re.compile(r"(?m)^[ \t]{0,120}(?:(?:async|static|public|private|protected)[ \t]{1,20}){0,10}([A-Za-z_$][\w$]{0,159})[ \t]{0,20}\([^;{}]{0,2000}\)[ \t\r\n]{0,100}(?::[^;{}]{1,300})?\{"), "function"),
        ])
    if language in {"java", "csharp"}:
        patterns.append((re.compile(r"(?m)^[ \t]{0,120}(?:(?:public|protected|private|static|final|abstract|synchronized|native|default|strictfp|virtual|override|async|sealed|internal|extern|new)[ \t]{1,20}){0,10}[A-Za-z_$][\w$<>,?.\[\] ]{0,200}[ \t]{1,20}([A-Za-z_$][\w$]{0,159})[ \t]{0,20}\([^;{}]{0,2000}\)[ \t\r\n]{0,100}(?:throws[ \t]{1,20}[\w$.,\s]{1,300})?\{"), "function"))
    found, seen = [], set()
    for pattern, kind in patterns:
        for match in pattern.finditer(masked):
            if match.group(1) in {"if", "for", "while", "switch", "catch", "with", "function"}:
                continue
            opening = match.end() - 1
            if opening not in brace_ends:
                continue
            start_line = bisect.bisect_right(line_starts, match.start())
            end_line = bisect.bisect_right(line_starts, brace_ends[opening])
            key = (match.group(1), kind, start_line, end_line)
            if key in seen:
                continue
            seen.add(key)
            found.append({"name": match.group(1)[:160], "kind": kind, "line": start_line,
                          "end_line": end_line, "evidence": "inferred"})
            if len(found) > MAX_SYMBOLS:
                break
        if len(found) > MAX_SYMBOLS:
            break
    found.sort(key=lambda item: (item["line"], item["end_line"], item["name"]))
    imports = []
    if language in {"javascript", "typescript"}:
        comments_removed = _masked(text, keep_strings=True)
        pattern = re.compile(r"\b(?:from\s*|import\s*|require\s*\(\s*)[\"'](\.[^\"'\r\n]+)[\"']")
        for match in pattern.finditer(comments_removed):
            imports.append((match.group(1), 0, comments_removed[:match.start()].count("\n") + 1))
            if len(imports) >= 500:
                break
    limitation = "Symbol index truncated to the first 100 lexical declarations in a file." if len(found) > MAX_SYMBOLS else None
    return found[:MAX_SYMBOLS], imports, limitation


def _import_targets(file, imports, paths):
    for name, level, line in imports:
        candidates = []
        if file["language"] == "python":
            parts = name.split(".")
            if level:
                directory = posixpath.dirname(file["path"]).split("/")
                directory = [part for part in directory if part]
                if level - 1 > len(directory):
                    continue
                base = directory[:len(directory) - level + 1]
                stem = "/".join(base + parts)
            else:
                stem = "/".join(parts)
            candidates = [stem + ".py", stem + "/__init__.py"]
        elif file["language"] in {"javascript", "typescript"}:
            stem = posixpath.normpath(posixpath.join(posixpath.dirname(file["path"]), name))
            if stem.startswith("../") or stem in {"..", "."} or stem.startswith("/"):
                continue
            candidates = [stem] + [stem + ext for ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")]
            candidates += [stem + "/index" + ext for ext in (".ts", ".tsx", ".js", ".jsx")]
        matches = [candidate for candidate in candidates if candidate in paths]
        # Ambiguous resolution is omitted; no runtime/module resolver is run.
        if len(matches) == 1 and matches[0] != file["path"]:
            yield matches[0], line


def _read_archive(raw, strip_root, subpath):
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_ARCHIVE_BYTES:
        raise SourceError("SOURCE_ARCHIVE_LIMIT", 413)
    subpath = safe_subpath(subpath)
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
        entries = archive.infolist()
        if not entries or len(entries) > MAX_ENTRIES:
            raise SourceError("SOURCE_ENTRY_LIMIT", 413)
        expanded, seen, inspected = 0, set(), []
        for item in entries:
            directory = item.is_dir()
            path = _path(item.filename, directory)
            # zipfile truncates embedded-NUL names; reject based on the original.
            if item.orig_filename != item.filename:
                raise SourceError("SOURCE_ARCHIVE_PATH_INVALID")
            if path in seen:
                raise SourceError("SOURCE_ARCHIVE_DUPLICATE")
            seen.add(path)
            if item.flag_bits & 1 or item.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                raise SourceError("SOURCE_ARCHIVE_UNSUPPORTED")
            mode = (item.external_attr >> 16) & 0xFFFF
            kind = stat.S_IFMT(mode)
            if kind not in {0, stat.S_IFREG, stat.S_IFDIR} or kind == stat.S_IFDIR and not directory:
                raise SourceError("SOURCE_ARCHIVE_LINK_REJECTED")
            expanded += item.file_size
            if item.file_size < 0 or expanded > MAX_EXPANDED_BYTES:
                raise SourceError("SOURCE_EXPANDED_LIMIT", 413)
            inspected.append((item, path, directory))
        root = None
        if strip_root:
            roots = {path.split("/")[0] for _, path, _ in inspected}
            if len(roots) != 1 or any("/" not in path and not directory for _, path, directory in inspected):
                raise SourceError("SOURCE_ARCHIVE_ROOT_INVALID")
            root = next(iter(roots))
        files, excluded, total, captured_bytes = [], [], 0, 0
        for item, path, directory in sorted(inspected, key=lambda entry: entry[1]):
            if directory:
                continue
            if root is not None:
                path = path[len(root) + 1:]
            if subpath and not (path == subpath or path.startswith(subpath + "/")):
                continue
            total += 1
            language = _language(path)
            if _excluded(path) or language is None:
                excluded.append(path)
                continue
            if item.file_size > MAX_FILE_BYTES:
                raise SourceError("SOURCE_FILE_LIMIT", 413)
            with archive.open(item, "r") as member:
                content = member.read(MAX_FILE_BYTES + 1)
            if len(content) > MAX_FILE_BYTES or len(content) != item.file_size:
                raise SourceError("SOURCE_FILE_LIMIT", 413)
            try:
                text = content.decode("utf-8")
            except UnicodeError:
                excluded.append(path)
                continue
            if "\x00" in text or text.startswith("version https://git-lfs.github.com/spec/v1\n"):
                excluded.append(path)
                continue
            captured_bytes += len(content)
            if captured_bytes > MAX_CAPTURE_BYTES or len(files) >= MAX_FILES:
                raise SourceError("SOURCE_CAPTURE_LIMIT", 413)
            files.append({"id": _file_id(path), "path": path, "text": text, "sha256": _sha(content),
                          "language": language, "line_count": len(_lines(text)), "size_bytes": len(content),
                          "symbols": []})
        archive.close()
    except SourceError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, OSError, ValueError, EOFError, NotImplementedError):
        raise SourceError("SOURCE_ARCHIVE_INVALID") from None
    if not files:
        raise SourceError("SOURCE_NO_TEXT_FILES")
    return files, excluded, total


def analyze_archive(raw, application, revision, label, captured_at, strip_root=False, subpath=""):
    files, excluded, total = _read_archive(raw, strip_root, subpath)
    nodes, edges, pending_imports, limitations = [], [], [], list(SOURCE_LIMITS)
    # Reserve all captured file nodes before adding declarations.
    for file in files:
        nodes.append({"id": file["id"], "label": posixpath.basename(file["path"])[:200],
                      "kind": "file", "path": file["path"], "line": 1, "end_line": file["line_count"],
                      "language": file["language"], "evidence": "static"})
    parsed, text_only, omitted_symbols = 0, 0, 0
    for file in files:
        if file["language"] == "python":
            symbols, imports, warning = _python_symbols(file["text"])
            if warning and warning.startswith("Python syntax"):
                text_only += 1
            else:
                parsed += 1
        elif file["language"] in LEXICAL_LANGUAGES:
            symbols, imports, warning = _lexical_symbols(file["text"], file["language"])
            parsed += 1
        else:
            symbols, imports, warning = [], [], None
            text_only += 1
        if warning:
            item = file["path"][:300] + ": " + warning
            if len(limitations) < 42:
                limitations.append(item[:500])
        for symbol in symbols:
            identifier = _symbol_id(file["path"], symbol)
            if len(nodes) >= MAX_NODES:
                omitted_symbols += 1
                continue
            symbol["node_id"] = identifier
            nodes.append({"id": identifier, "label": symbol["name"], "kind": symbol["kind"],
                          "path": file["path"], "line": symbol["line"], "end_line": symbol["end_line"],
                          "language": file["language"], "evidence": symbol["evidence"]})
            edges.append({"id": "contains:" + identifier.split(":", 1)[1], "source": file["id"],
                          "target": identifier, "kind": "contains", "path": file["path"],
                          "line": symbol["line"], "evidence": symbol["evidence"]})
        file["symbols"] = symbols
        pending_imports.append((file, imports))
    paths = {file["path"]: file for file in files}
    seen_edges, omitted_edges = set(), 0
    for file, imports in pending_imports:
        for target, line in _import_targets(file, imports, paths):
            key = (file["id"], paths[target]["id"], line)
            if key in seen_edges:
                continue
            seen_edges.add(key)
            if len(edges) >= MAX_EDGES:
                omitted_edges += 1
                continue
            digest = _sha(json.dumps(key).encode())[:24]
            edges.append({"id": "imports:" + digest, "source": file["id"], "target": paths[target]["id"],
                          "kind": "imports", "path": file["path"], "line": line,
                          "evidence": "static" if file["language"] == "python" else "inferred"})
    if text_only:
        limitations.append(f"{text_only} captured files have file-level metadata only; their syntax was not structurally analyzed.")
    if omitted_symbols:
        limitations.append(f"{omitted_symbols} indexed declarations are omitted from the graph because of its 1000-node limit.")
    if omitted_edges:
        limitations.append(f"{omitted_edges} resolved import relationships are omitted because of the 2500-edge limit.")
    if len(excluded) > MAX_EXCLUDED_PATHS:
        limitations.append(f"{len(excluded) - MAX_EXCLUDED_PATHS} additional excluded paths are omitted from this list.")
    coverage = {"languages": sorted({file["language"] for file in files})[:20],
                "files_analyzed": parsed, "files_total": total,
                "limitations": limitations, "excluded": excluded[:MAX_EXCLUDED_PATHS]}
    if len({file["language"] for file in files}) > 20:
        coverage["limitations"].append("Only the first 20 distinct language labels are listed.")
    snapshot = {"schema_version": "kalisec.architecture.v1", "application": application,
                "source": {"kind": "local_snapshot", "revision": revision,
                           "label": label, "captured_at": captured_at},
                "generator": {"name": "kalisec-source-index", "version": "1.0"},
                "coverage": coverage, "nodes": nodes, "edges": edges}
    return {"snapshot": snapshot, "files": files, "coverage": coverage}


def _terms(value):
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value)
    identifiers = re.findall(r"[A-Za-z_][A-Za-z_0-9]*", value)
    terms = identifiers + [part for identifier in identifiers for part in identifier.split("_")]
    return {term.lower() for term in terms
            if len(term) > 2 and term.lower() not in {"the", "this", "that", "explain", "does", "what", "how", "and", "with", "from", "selected", "code", "source", "function", "file"}}


def retrieve_ranges(files, node, question, max_bytes=MAX_RANGE_BYTES):
    """Select exact stored ranges, prioritizing the chosen node and question.

    The list, including its JSON framing, is bounded. Oversized declarations are
    sliced on line boundaries with `truncated: true`. A lexical declaration's
    boundaries remain an analyzer approximation as recorded in graph evidence.
    No source outside the supplied capture can be loaded or resolved.
    """
    if type(max_bytes) is not int or not 512 <= max_bytes <= MAX_RANGE_BYTES:
        raise SourceError("SOURCE_CONTEXT_LIMIT", 413)
    if not isinstance(node, dict) or not isinstance(node.get("path"), str):
        raise SourceError("SOURCE_NODE_INVALID")
    path = node["path"]
    selected = next((file for file in files if file["path"] == path), None)
    if selected is None:
        return []
    terms = _terms(question or "")
    candidates = []
    if node.get("kind") in {"function", "class"}:
        candidates.append((1000000, selected, int(node["line"]), int(node["end_line"])))
    else:
        ranked = []
        for symbol in selected.get("symbols", []):
            score = len(terms & _terms(symbol["name"]))
            if score:
                ranked.append((score, symbol))
        if ranked:
            for score, symbol in sorted(ranked, key=lambda entry: (-entry[0], entry[1]["line"]))[:2]:
                candidates.append((100000 + score, selected, symbol["line"], symbol["end_line"]))
        else:
            # For a file-level question, locate its first matching source line
            # rather than always sending the beginning of the file.
            lines = _lines(selected["text"])
            hits = [(len(terms & _terms(line)), index + 1) for index, line in enumerate(lines)]
            score, match_line = max(hits, default=(0, 1), key=lambda entry: (entry[0], -entry[1]))
            enclosing = [symbol for symbol in selected.get("symbols", [])
                         if score and symbol["line"] <= match_line <= symbol["end_line"]]
            if enclosing:
                symbol = min(enclosing, key=lambda value: value["end_line"] - value["line"])
                candidates.append((100000, selected, symbol["line"], symbol["end_line"]))
            else:
                start = max(1, match_line - 8) if score else 1
                candidates.append((100000, selected, start, min(len(lines), start + 79)))
    candidates.sort(key=lambda item: (-item[0], item[1]["path"], item[2], item[3]))
    result, seen = [], set()
    for _, file, start, end in candidates:
        if len(result) >= 3:
            break
        key = (file["path"], start, end)
        if key in seen:
            continue
        seen.add(key)
        lines = _lines(file["text"])
        if not 1 <= start <= end <= len(lines):
            continue
        source_lines = lines[start - 1:end]
        item = {"id": "range:" + _sha((file["sha256"] + ":" + str(start) + ":" + str(end)).encode())[:24],
                "path": file["path"], "start_line": start, "end_line": end,
                "text": "".join(source_lines), "file_sha256": file["sha256"], "truncated": False}
        # Find a bounded prefix with logarithmic work rather than repeatedly
        # joining huge source files one line at a time.
        size = len(json.dumps(result + [item], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if size > max_bytes:
            low, high, best = 1, len(source_lines), 0
            item["truncated"] = True
            while low <= high:
                count = (low + high) // 2
                item["text"] = "".join(source_lines[:count])
                item["end_line"] = start + count - 1
                size = len(json.dumps(result + [item], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                if size <= max_bytes:
                    best, low = count, count + 1
                else:
                    high = count - 1
            source_lines = source_lines[:best]
            item["text"] = "".join(source_lines)
            item["end_line"] = start + best - 1
        if not source_lines:
            continue
        if (start > 1 or end < len(lines)) and node.get("kind") == "file" and file is selected and not selected.get("symbols"):
            item["truncated"] = True
        item["id"] = "range:" + _sha((file["sha256"] + ":" + str(start) + ":" + str(item["end_line"])).encode())[:24]
        result.append(item)
    return result
