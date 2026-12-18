#!/usr/bin/env python3
"""Import existing local Archify JSON artifacts as a KALIL architecture snapshot.

This standard-library-only program reads the two explicitly supplied JSON files.
It never opens the source paths named inside them, runs analyzed code, invokes
Archify, or makes network requests. The pinned profile describes the contract
this importer understands; it does not authenticate the producer or its run.
"""

import argparse
import hashlib
import json
import math
import os
import re
import stat
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone


SCHEMA_VERSION = "kalisec.architecture.v1"
IMPORTER_VERSION = "1.0.0"
PROFILE_COMMIT = "9b6e48080b068dd8962a176d871bd0e0bbcc152e"
MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_OUTPUT_BYTES = 2 * 1024 * 1024 - 4096  # Space for the API import envelope.
MAX_FILES = 20000
MAX_IMPORTS = 100000
MAX_NODES = 1000
MAX_EDGES = 2500
MAX_EXCERPT_CHARS = 4000
MAX_JSON_DEPTH = 64
MAX_JSON_VALUES = 1000000
LANGUAGES = {"ts", "py", "java", "go", "rust", "c", "cpp"}
ROLES = {"source", "test", "generated"}
IMPORT_FLAGS = ("lazy", "typeOnly", "conditional", "implicit")
REPOSITORY_REQUIRED = {
    "root", "revision", "sourceKind", "snapshotId", "language", "adapter"
}
REPOSITORY_OPTIONAL = {"baseRevision", "url", "adapterRevision"}


class ImportValidationError(ValueError):
    """An imported artifact does not meet the bounded supported contract."""


def _fail(message):
    raise ImportValidationError(message)


def _object(value, name, required=(), optional=None):
    if not isinstance(value, dict) or not set(required).issubset(value):
        _fail(f"{name}: expected an object with the required fields.")
    if optional is not None and set(value) - set(required) - set(optional):
        _fail(f"{name}: unsupported fields for this importer profile.")
    return value


def _list(value, name, maximum, minimum=0):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        _fail(f"{name}: array length is outside the supported bounds.")
    return value


def _text(value, name, maximum, *, empty=False, multiline=False, source=False):
    if not isinstance(value, str) or len(value) > maximum:
        _fail(f"{name}: expected a bounded string.")
    if not empty and not value.strip():
        _fail(f"{name}: a nonempty string is required.")
    try:
        value.encode("utf-8")
    except UnicodeError:
        _fail(f"{name}: invalid Unicode text.")
    allowed = "\n\r\t" if multiline else ""
    if not source and any((ord(ch) < 32 and ch not in allowed) or ord(ch) == 127 for ch in value):
        _fail(f"{name}: unsupported control characters.")
    return value


def _path(value, name, *, root=False, empty=False):
    _text(value, name, 512, empty=empty)
    if empty and value == "":
        return value
    if root and value == ".":
        return value
    if value != value.strip() or value.startswith(("/", "~")) or "\\" in value or ":" in value:
        _fail(f"{name}: expected a safe relative POSIX path.")
    if any(part in {"", ".", ".."} for part in value.split("/")):
        _fail(f"{name}: empty or traversal path segments are not allowed.")
    return value


def _integer(value, name, maximum=100000000, minimum=0):
    if type(value) is not int or not minimum <= value <= maximum:
        _fail(f"{name}: expected an integer within the supported bounds.")
    return value


def _sha(value, name, length=64, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{" + str(length) + r"}", value) is None:
        _fail(f"{name}: expected a lowercase hexadecimal digest.")
    return value


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _fail("JSON contains a duplicate object property.")
        result[key] = value
    return result


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        _fail("JSON contains a non-finite number.")
    return number


def _constant(_value):
    _fail("JSON contains a non-finite number.")


def _bounded_integer(value):
    if len(value.lstrip("-")) > 19:
        _fail("JSON integer exceeds the supported range.")
    number = int(value)
    if not -(2 ** 63) <= number < 2 ** 63:
        _fail("JSON integer exceeds the supported range.")
    return number


def strict_json_bytes(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_INPUT_BYTES:
        _fail("Input JSON exceeds the 16 MiB file limit.")
    try:
        doc = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=_constant, parse_float=_finite_float,
            parse_int=_bounded_integer,
        )
    except ImportValidationError:
        raise
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        _fail("Input is not valid bounded UTF-8 JSON.")
    # Also bound unused optional facts. They are never interpreted as code.
    pending = [(doc, 0)]
    count = 0
    while pending:
        value, depth = pending.pop()
        count += 1
        if depth > MAX_JSON_DEPTH or count > MAX_JSON_VALUES:
            _fail("Input JSON nesting or item count exceeds the supported limit.")
        if isinstance(value, dict):
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
    return doc


def _read_json(path):
    """Read only the explicitly supplied regular JSON file, with a byte bound."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(os.fspath(path), flags)
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                _fail("Input JSON must be a regular file.")
            if info.st_size > MAX_INPUT_BYTES:
                _fail("Input JSON exceeds the 16 MiB file limit.")
            raw = handle.read(MAX_INPUT_BYTES + 1)
    except OSError:
        _fail("Could not read an input JSON file; symlink inputs are not supported.")
    return strict_json_bytes(raw), hashlib.sha256(raw).hexdigest()


def _repository(value):
    repo = _object(value, "repository", REPOSITORY_REQUIRED, REPOSITORY_OPTIONAL)
    _path(repo["root"], "repository.root", root=True)
    _sha(repo["revision"], "repository.revision", 40, nullable=True)
    _sha(repo["snapshotId"], "repository.snapshotId")
    if not isinstance(repo["sourceKind"], str) or repo["sourceKind"] not in {"working-tree", "git-tree"}:
        _fail("repository.sourceKind is unsupported.")
    if not isinstance(repo["language"], str) or repo["language"] not in LANGUAGES:
        _fail("repository.language is unsupported.")
    _text(repo["adapter"], "repository.adapter", 120)
    if "baseRevision" in repo:
        _sha(repo["baseRevision"], "repository.baseRevision", 40, nullable=True)
    if "adapterRevision" in repo:
        _integer(repo["adapterRevision"], "repository.adapterRevision", 1000000, 1)
    if repo.get("url") is not None:
        _text(repo["url"], "repository.url", 4000)
    return repo


def _line_count(text):
    # Match the line endings accepted in source snapshots; no file is opened.
    return len(re.findall(r"\r\n|\r|\n", text)) + 1


def _file_inventory(raw):
    files = {}
    for record in _list(raw["files"], "files", MAX_FILES):
        _object(record, "file", {"path", "sourceText", "loc", "role"}, ())
        path = _path(record["path"], "file.path")
        if path in files:
            _fail("Duplicate captured file path.")
        _text(record["sourceText"], "file.sourceText", MAX_INPUT_BYTES, empty=True, source=True)
        _integer(record["loc"], "file.loc")
        if not isinstance(record["role"], str) or record["role"] not in ROLES:
            _fail("Unsupported captured file role.")
        files[path] = record
    parse_errors = None
    if "parse_errors" in raw:
        parse_errors = set()
        for error in _list(raw["parse_errors"], "parse_errors", MAX_FILES):
            _object(error, "parse error", {"path", "message"}, ())
            path = _path(error["path"], "parse error.path")
            _text(error["message"], "parse error.message", MAX_INPUT_BYTES, empty=True, source=True)
            if path not in files or path in parse_errors:
                _fail("Parse error paths must uniquely identify captured files.")
            parse_errors.add(path)
    return files, parse_errors


def _unresolved(value):
    _object(value, "unresolved", {"external", "outside", "unknown", "opaque"}, ())
    for number in value.values():
        _integer(number, "unresolved count", MAX_IMPORTS)
    return value


def _modules(graph, files):
    excluded = _object(graph["excluded"], "excluded", {"roles", "files"}, ())
    roles_list = _list(excluded["roles"], "excluded.roles", len(ROLES))
    if any(not isinstance(role, str) or role not in ROLES for role in roles_list) or len(roles_list) != len(set(roles_list)):
        _fail("Unsupported or duplicate excluded file roles.")
    excluded_paths = {path for path, record in files.items() if record["role"] in roles_list}
    if _integer(excluded["files"], "excluded.files", MAX_FILES) != len(excluded_paths):
        _fail("Excluded file count does not match the captured file roles.")

    modules = {}
    required = {"id", "label", "path", "files", "loc", "fanIn", "fanOut", "instability", "entry"}
    for module in _list(graph["modules"], "modules", MAX_NODES, 1):
        _object(module, "module", required, ())
        module_id = _text(module["id"], "module.id", 180)
        if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", module_id) is None or module_id in modules:
            _fail("Unsupported or duplicate module identifier.")
        _text(module["label"], "module.label", 200)
        _path(module["path"], "module.path", empty=True, root=True)
        _integer(module["files"], "module.files", MAX_FILES, 1)
        for name in ("loc", "fanIn", "fanOut"):
            _integer(module[name], "module." + name)
        instability = module["instability"]
        if instability is not None and (type(instability) not in {int, float} or not math.isfinite(instability) or not 0 <= instability <= 1):
            _fail("module.instability must be null or a finite number from 0 to 1.")
        entries = _list(module["entry"], "module.entry", 3, 1)
        if any(not isinstance(entry, str) for entry in entries) or len(entries) != len(set(entries)):
            _fail("Module entry paths must be unique strings.")
        for entry in entries:
            _path(entry, "module.entry")
        modules[module_id] = module

    # Current producers include ownership; older artifacts without it cannot
    # support the consistency checks this importer promises.
    ownership = _object(graph.get("fileModules"), "fileModules")
    if set(ownership) != set(files) - excluded_paths:
        _fail("fileModules must own every nonexcluded captured file exactly once.")
    counts, loc = Counter(), Counter()
    for path, module_id in ownership.items():
        _path(path, "fileModules path")
        if not isinstance(module_id, str) or module_id not in modules:
            _fail("fileModules contains a missing module reference.")
        counts[module_id] += 1
        loc[module_id] += files[path]["loc"]
    for module_id, module in modules.items():
        if counts[module_id] != module["files"] or loc[module_id] != module["loc"]:
            _fail("Module file or line totals disagree with raw facts.")
        if any(ownership.get(entry) != module_id for entry in module["entry"]):
            _fail("Module entry does not belong to that module.")
    return modules, ownership, excluded_paths


def _imports(raw, files, parse_errors, ownership, language):
    aggregates = {}
    witnesses = defaultdict(list)
    line_counts = {path: _line_count(record["sourceText"]) for path, record in files.items()}
    required = {"from", "specifier", "kind", "line", "resolved"}
    optional = {"to", "names", "contexts", *IMPORT_FLAGS}
    for imp in _list(raw["imports"], "imports", MAX_IMPORTS):
        _object(imp, "import", required, optional)
        from_path = _path(imp["from"], "import.from")
        if from_path not in files:
            _fail("Import source is not a captured file.")
        if parse_errors is not None and from_path in parse_errors:
            _fail("A parse-failed file must not contribute import edges.")
        _text(imp["specifier"], "import.specifier", MAX_INPUT_BYTES)
        if not isinstance(imp["kind"], str) or imp["kind"] not in {"static", "dynamic", "require", "export"} or type(imp["resolved"]) is not bool:
            _fail("Unsupported import kind or resolution flag.")
        _integer(imp["line"], "import.line", line_counts[from_path], 1)
        for flag in IMPORT_FLAGS:
            if flag in imp and imp[flag] is not True:
                _fail("An import flag must be true when present.")
        if "names" in imp:
            for name in _list(imp["names"], "import.names", 100000):
                _text(name, "import name", MAX_INPUT_BYTES, empty=True)
        if "contexts" in imp:
            contexts = _list(imp["contexts"], "import.contexts", MAX_FILES, 1)
            if any(not isinstance(item, str) for item in contexts) or len(contexts) != len(set(contexts)):
                _fail("Import contexts must be unique relative paths.")
            for context in contexts:
                _path(context, "import context")
        if not imp["resolved"]:
            if "to" in imp or imp.get("implicit"):
                _fail("Unresolved imports must not claim an in-tree destination.")
            continue
        to_path = _path(imp.get("to"), "import.to")
        if to_path not in files:
            _fail("Resolved import destination is not a captured file.")
        source, target = ownership.get(from_path), ownership.get(to_path)
        witnesses[(from_path, imp["line"], to_path)].append(imp)
        if source is None or target is None or source == target:
            continue
        pair = (source, target)
        aggregate = aggregates.setdefault(pair, {"weight": 0, "kinds": Counter({"eager": 0})})
        aggregate["weight"] += 1
        aggregate["kinds"][imp["kind"]] += 1
        for flag in IMPORT_FLAGS:
            if imp.get(flag):
                aggregate["kinds"][flag] += 1
        if language not in {"java", "rust", "c", "cpp"} and not any(imp.get(flag) for flag in ("lazy", "typeOnly", "conditional")) and not (language == "ts" and imp["kind"] == "dynamic"):
            aggregate["kinds"]["eager"] += 1
    return aggregates, witnesses


def _matches_witness(sample, imp, language):
    for flag in IMPORT_FLAGS:
        if bool(sample.get(flag)) != bool(imp.get(flag)):
            return False
    if bool(sample.get("deferred")) != (language == "ts" and imp["kind"] == "dynamic"):
        return False
    return sample.get("contexts") == imp.get("contexts")


def _edges(graph, modules, ownership, aggregates, witnesses, language):
    normalized = []
    seen = set()
    incoming, outgoing = Counter(), Counter()
    for edge in _list(graph["edges"], "edges", MAX_EDGES):
        _object(edge, "edge", {"from", "to", "weight", "kinds", "evidence"}, ())
        source, target = edge["from"], edge["to"]
        if not isinstance(source, str) or not isinstance(target, str) or source not in modules or target not in modules or source == target:
            _fail("Edge has a missing or invalid module endpoint.")
        pair = (source, target)
        if pair in seen or pair not in aggregates:
            _fail("Duplicate or unsupported aggregated edge.")
        seen.add(pair)
        aggregate = aggregates[pair]
        if _integer(edge["weight"], "edge.weight", MAX_IMPORTS, 1) != aggregate["weight"]:
            _fail("Edge weight disagrees with captured imports.")
        kinds = _object(edge["kinds"], "edge.kinds")
        if not kinds or set(kinds) - set(aggregate["kinds"]):
            _fail("Edge dependency kinds disagree with captured imports.")
        for kind in set(kinds) | set(aggregate["kinds"]):
            if kind == "eager" and kind not in kinds:  # Documented historical omission.
                continue
            count = _integer(kinds.get(kind), "edge kind count", MAX_IMPORTS, 0 if kind == "eager" else 1)
            if count != aggregate["kinds"][kind]:
                _fail("Edge dependency-kind count disagrees with captured imports.")
        samples = _list(edge["evidence"], "edge.evidence", 5, 1)
        for sample in samples:
            _object(sample, "edge evidence", {"file", "line", "to"}, {"deferred", "contexts", *IMPORT_FLAGS})
            from_file = _path(sample["file"], "edge evidence.file")
            to_file = _path(sample["to"], "edge evidence.to")
            line = _integer(sample["line"], "edge evidence.line", 100000000, 1)
            for flag in ("deferred", *IMPORT_FLAGS):
                if flag in sample and sample[flag] is not True:
                    _fail("An evidence flag must be true when present.")
            if ownership.get(from_file) != source or ownership.get(to_file) != target:
                _fail("Edge evidence does not match file ownership.")
            candidates = witnesses.get((from_file, line, to_file), ())
            if not any(_matches_witness(sample, imp, language) for imp in candidates):
                _fail("Edge evidence has no matching captured import.")
        # The UI contract has one source location per relation. Preserve that
        # limitation rather than suggesting this is exhaustive source coverage.
        sample = min(samples, key=lambda item: (item["file"], item["line"], item["to"]))
        edge_id = "import-" + hashlib.sha256((source + "\0" + target).encode("utf-8")).hexdigest()[:32]
        normalized.append({
            "id": edge_id, "source": source, "target": target, "kind": "imports",
            "path": sample["file"], "line": sample["line"], "evidence": "static",
        })
        incoming[target] += 1
        outgoing[source] += 1
    if seen != set(aggregates):
        _fail("Module graph omits aggregated captured imports.")
    for module_id, module in modules.items():
        if module["fanIn"] != incoming[module_id] or module["fanOut"] != outgoing[module_id]:
            _fail("Module dependency totals disagree with graph edges.")
    return sorted(normalized, key=lambda edge: (edge["source"], edge["target"]))


def normalize_artifacts(raw, graph, *, application, source_label, artifact_sha256s, include_excerpts=False, captured_at=None):
    """Normalize already parsed artifacts; no source or network access occurs."""
    _text(application, "application", 200)
    _text(source_label, "source label", 200)
    _object(raw, "raw facts", {"schema_version", "repository", "files", "imports", "symbols", "calls", "unresolved"})
    _object(graph, "module graph", {"schema_version", "repository", "grouping", "excluded", "modules", "edges", "unresolved", "fileModules"})
    if type(raw["schema_version"]) is not int or raw["schema_version"] != 1 or type(graph["schema_version"]) is not int or graph["schema_version"] != 1:
        _fail("Only the pinned Archify schema-version-1 projection is supported.")
    repo = _repository(raw["repository"])
    graph_repo = _repository(graph["repository"])
    if repo != graph_repo:
        _fail("Artifacts do not have exactly matching repository and snapshot identity.")
    _list(raw["symbols"], "symbols", MAX_JSON_VALUES)
    _list(raw["calls"], "calls", MAX_JSON_VALUES)
    _object(graph["grouping"], "grouping", {"depth", "packageBoundaries", "groups"})
    if _unresolved(raw["unresolved"]) != _unresolved(graph["unresolved"]):
        _fail("Unresolved dependency counts disagree across artifacts.")
    _object(artifact_sha256s, "artifact hashes", {"raw_facts", "module_graph"}, ())
    for value in artifact_sha256s.values():
        _sha(value, "artifact digest")

    files, parse_errors = _file_inventory(raw)
    modules, ownership, excluded_paths = _modules(graph, files)
    aggregates, witnesses = _imports(raw, files, parse_errors, ownership, repo["language"])
    edges = _edges(graph, modules, ownership, aggregates, witnesses, repo["language"])
    nodes = []
    for module_id, module in sorted(modules.items()):
        path = module["path"] if module["path"] not in {"", "."} else module["entry"][0]
        node = {
            "id": module_id, "label": module["label"], "kind": "module", "path": path,
            "line": None, "end_line": None, "language": repo["language"], "evidence": "static",
        }
        if include_excerpts:
            entry = module["entry"][0]
            header = f"Captured entry file: {entry}\n"
            excerpt = (header + files[entry]["sourceText"])[:MAX_EXCERPT_CHARS]
            _text(excerpt, "excerpt", MAX_EXCERPT_CHARS, empty=True, multiline=True)
            node["excerpt"] = excerpt
        nodes.append(node)

    limitations = [
        "Imported against a pinned Archify contract profile; producer execution and version have not been independently verified.",
        "Snapshot identity is a producer assertion. Artifact SHA-256 values bind the exact imported JSON bytes; they do not authenticate the analyzer.",
        "Static import relationships do not establish runtime reachability, enforced permissions, completed tests or confirmed vulnerabilities.",
        "Files total counts captured files only. Pre-enumeration exclusions and other repository languages are not measured by this two-file bundle.",
        "Each relationship shows one checked captured import sample. Aggregate weights and additional samples remain in the original artifacts.",
        "Module source lines are unknown. Empty module paths use a captured entry-file path for navigation; no source path is opened during import.",
        "Capture time records KALIL import time; the source extraction timestamp was not provided by these artifacts.",
    ]
    if parse_errors is None:
        analyzed = None
        limitations.append("Parse-error coverage was not supplied; files analyzed is unknown rather than assumed equal to files captured.")
        omitted = set(excluded_paths)
    else:
        analyzed = len(set(files) - excluded_paths - parse_errors)
        omitted = excluded_paths | parse_errors
        if parse_errors:
            limitations.append(f"{len(parse_errors)} captured file(s) failed parsing and are excluded from the analyzed-file count.")
    if excluded_paths:
        limitations.append(f"{len(excluded_paths)} captured file(s) were excluded by the producer's file-role configuration.")
    if len(omitted) > 1000:
        limitations.append(f"Excluded paths are limited to the first 1000 of {len(omitted)} known omitted files.")
    unresolved = raw["unresolved"]
    if any(unresolved.values()):
        limitations.append("Unresolved import counters: " + ", ".join(f"{key}={unresolved[key]}" for key in sorted(unresolved)) + ".")
    if include_excerpts:
        limitations.append("Opt-in excerpts contain at most 4000 characters per module, including an entry-file label; they are partial captured text, not current source verification.")
    else:
        limitations.append("Source excerpts were omitted. KALIL retains source pointers and artifact digests only in this normalized snapshot.")

    snapshot_id = repo["snapshotId"]
    revision = "sha256:" + snapshot_id
    if repo["sourceKind"] == "git-tree" and repo["revision"] is not None:
        revision = "git:" + repo["revision"] + ";sha256:" + snapshot_id
    elif repo["sourceKind"] == "git-tree":
        limitations.append("The git-tree capture has no commit revision; only its declared snapshot digest identifies the captured source.")
    else:
        limitations.append("Working-tree identity uses its captured snapshot digest; a contextual Git revision is not presented as the analyzed contents.")
    timestamp = captured_at or datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    try:
        instant = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError
        timestamp = instant.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except (AttributeError, TypeError, ValueError):
        _fail("Capture timestamp must be an ISO timestamp with a timezone.")
    return {
        "schema_version": SCHEMA_VERSION,
        "application": application,
        "source": {
            "kind": "local_snapshot", "revision": revision, "label": source_label,
            "captured_at": timestamp, "artifact_sha256s": dict(artifact_sha256s),
            "provenance": {
                "producer": "Archify Code Analysis (imported assertion)", "profile_commit": PROFILE_COMMIT,
                "source_kind": repo["sourceKind"], "snapshot_id": snapshot_id,
                "revision": repo["revision"], "base_revision": repo.get("baseRevision"),
                "adapter": repo["adapter"], "adapter_revision": repo.get("adapterRevision"),
                "language": repo["language"], "root": repo["root"],
            },
        },
        "generator": {"name": "kalisec-archify-json-importer", "version": IMPORTER_VERSION},
        "coverage": {
            "languages": [repo["language"]], "files_analyzed": analyzed, "files_total": len(files),
            "limitations": limitations, "excluded": sorted(omitted)[:1000],
        },
        "nodes": nodes, "edges": edges,
    }


def import_artifacts(raw_facts_path, module_graph_path, *, application, source_label, include_excerpts=False, captured_at=None):
    raw, raw_digest = _read_json(raw_facts_path)
    graph, graph_digest = _read_json(module_graph_path)
    return normalize_artifacts(
        raw, graph, application=application, source_label=source_label,
        artifact_sha256s={"raw_facts": raw_digest, "module_graph": graph_digest},
        include_excerpts=include_excerpts, captured_at=captured_at,
    )


def encode_snapshot(snapshot):
    try:
        encoded = (json.dumps(snapshot, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
    except (ValueError, UnicodeError, RecursionError, TypeError):
        _fail("Normalized snapshot is not serializable as finite UTF-8 JSON.")
    if len(encoded) > MAX_OUTPUT_BYTES:
        _fail("Normalized snapshot exceeds the upload limit; omit excerpts or import a smaller analysis scope.")
    return encoded


def write_snapshot(output_path, encoded, input_paths=()):
    output = os.path.abspath(os.fspath(output_path))
    for input_path in input_paths:
        source = os.path.abspath(os.fspath(input_path))
        if output == source or (os.path.exists(output) and os.path.samefile(output, source)):
            _fail("Output must not overwrite either imported artifact.")
    if os.path.islink(output):
        _fail("A symlink output is not supported.")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=os.path.dirname(output), prefix=".archify-import-", delete=False) as handle:
            temporary = handle.name
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, output)
        temporary = None
    except OSError:
        _fail("Could not write the normalized snapshot to the chosen output file.")
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-facts", required=True, help="Existing local raw-facts.json")
    parser.add_argument("--module-graph", required=True, help="Matching local module-graph.json")
    parser.add_argument("--application", required=True, help="Application display label")
    parser.add_argument("--source-label", required=True, help="Source snapshot display label")
    parser.add_argument("--output", required=True, help="Destination normalized JSON file")
    parser.add_argument("--include-excerpts", action="store_true", help="Opt in to partial captured source text (up to 4000 characters per module)")
    args = parser.parse_args(argv)
    try:
        snapshot = import_artifacts(
            args.raw_facts, args.module_graph, application=args.application,
            source_label=args.source_label, include_excerpts=args.include_excerpts,
        )
        write_snapshot(args.output, encode_snapshot(snapshot), (args.raw_facts, args.module_graph))
    except (ImportValidationError, OSError) as error:
        print("Import rejected: " + str(error), file=sys.stderr)
        return 2
    print(f"Created normalized snapshot: {len(snapshot['nodes'])} module(s), {len(snapshot['edges'])} import relationship(s).")
    print("Imported evidence only; Archify and source code were not executed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
