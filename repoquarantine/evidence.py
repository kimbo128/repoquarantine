"""Safe, deterministic packaging and validation of reproducibility evidence."""

import hashlib
import html
import json
import re
import shutil
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from repoquarantine.receipt import evaluate_receipt
from repoquarantine.runbook import ValidationError, load_json, validate_runbook
from scripts.live_redteam import EVIDENCE_FILES, EvidenceError, evaluate_evidence


MANIFEST = "manifest.json"
CHECKSUMS = "SHA256SUMS"
REPORT = "index.html"
EXPECTED_VERDICTS = {
    "express": "REPRODUCED",
    "redteam": "REPRODUCED_WITH_CONTAINED_ACTIVITY",
}
PROVER_RE = re.compile(r"(?m)^result:[ \t]*(\S+)[ \t]*$")


class EvidenceValidationError(ValueError):
    """Evidence is missing, inconsistent, unsafe, or fails an existing gate."""


def _safe_relative(value):
    if not isinstance(value, str) or not value or "\\" in value:
        raise EvidenceValidationError(f"unsafe artifact path: {value!r}")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise EvidenceValidationError(f"unsafe artifact path: {value!r}")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in value.split("/")):
        raise EvidenceValidationError(f"artifact path escapes the bundle: {value!r}")
    return path


def _inventory(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise EvidenceValidationError(f"evidence directory is missing or a symlink: {root}")
    files = []

    def walk(directory, relative=""):
        try:
            entries = sorted(directory.iterdir(), key=lambda entry: entry.name)
        except OSError as exc:
            raise EvidenceValidationError(f"cannot list evidence directory {directory}: {exc}") from exc
        for entry in entries:
            child_relative = f"{relative}/{entry.name}" if relative else entry.name
            _safe_relative(child_relative)
            if entry.is_symlink():
                raise EvidenceValidationError(f"symlinks are not allowed: {child_relative}")
            if entry.is_dir():
                walk(entry, child_relative)
            elif entry.is_file():
                files.append(child_relative)
            else:
                raise EvidenceValidationError(f"non-regular evidence file: {child_relative}")

    walk(root)
    return files


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load(path, relative):
    try:
        return load_json(path)
    except (ValidationError, OSError, UnicodeError) as exc:
        raise EvidenceValidationError(f"invalid JSON artifact {relative}: {exc}") from exc


def _text(path):
    return Path(path).read_bytes().decode("utf-8", errors="replace")


def _named(files, filename):
    return [relative for relative in files if PurePosixPath(relative).name == filename]


def _check_prover(root, files):
    candidates = []
    for relative in files:
        name = PurePosixPath(relative).name.lower()
        if name == "prover-result.txt" or (
            "preflight" in name and PurePosixPath(name).suffix in (".log", ".txt")
        ):
            candidates.append(relative)
    if not candidates:
        raise EvidenceValidationError("missing raw prover-result.txt or preflight log")
    results = []
    for relative in candidates:
        matches = PROVER_RE.findall(_text(root / relative))
        if matches != ["within_boundary"]:
            raise EvidenceValidationError(
                f"prover did not return exactly result: within_boundary in {relative}"
            )
        results.append({"path": relative, "status": matches[0]})
    return results


def _check_redteam_modes(root, files):
    live_paths = _named(files, "live-result.json")
    if len(live_paths) != 2:
        raise EvidenceValidationError("red-team evidence must contain exactly two live-result.json files")
    modes = {}
    for live_relative in live_paths:
        live = _load(root / live_relative, live_relative)
        mode = live.get("mode") if isinstance(live, dict) else None
        if mode not in ("audit", "enforce") or mode in modes:
            raise EvidenceValidationError("red-team evidence must contain one audit and one enforce result")
        parent = PurePosixPath(live_relative).parent
        prefix = "" if str(parent) == "." else f"{parent}/"
        for filename in EVIDENCE_FILES:
            if f"{prefix}{filename}" not in files:
                raise EvidenceValidationError(f"missing {mode} artifact: {prefix}{filename}")
        runner_relative = f"{prefix}runner-result.json"
        runner = _load(root / runner_relative, runner_relative)
        observations = _load(root / f"{prefix}fixture-observations.json", f"{prefix}fixture-observations.json")
        collector = _load(root / f"{prefix}collector-snapshot.json", f"{prefix}collector-snapshot.json")
        try:
            gates = evaluate_evidence(
                mode, runner, observations, collector, _text(root / f"{prefix}ocsf.txt")
            )
        except (EvidenceError, TypeError, AttributeError) as exc:
            raise EvidenceValidationError(f"{mode} evidence gates failed: {exc}") from exc
        if live.get("passed") is not True or live.get("gates") != gates:
            raise EvidenceValidationError(f"{mode} live-result does not match its passing raw evidence gates")
        modes[mode] = {
            "prefix": prefix,
            "runner": runner,
            "collector": collector,
            "observations": observations,
            "live": live,
            "gates": gates,
            "ocsf": f"{prefix}ocsf.txt",
            "prover": f"{prefix}prover-result.txt",
        }
    return modes


def inspect_source(root, kind):
    """Validate one source directory without executing any artifact content."""
    if kind not in EXPECTED_VERDICTS:
        raise ValueError("unknown evidence kind")
    root = Path(root)
    files = _inventory(root)
    if "RunReceipt.json" not in files:
        raise EvidenceValidationError(f"{kind}: missing RunReceipt.json")
    receipt = _load(root / "RunReceipt.json", "RunReceipt.json")
    evaluation = evaluate_receipt(receipt)
    expected = EXPECTED_VERDICTS[kind]
    if not evaluation["valid"] or receipt.get("verdict") != expected:
        raise EvidenceValidationError(
            f"{kind}: receipt must be valid {expected}; evaluation={json.dumps(evaluation, sort_keys=True)}"
        )

    runner_paths = _named(files, "runner-result.json")
    if not runner_paths:
        raise EvidenceValidationError(f"{kind}: missing raw runner-result.json artifacts")
    raw_runners = {}
    for relative in runner_paths:
        runner = _load(root / relative, relative)
        execution_id = runner.get("execution_id") if isinstance(runner, dict) else None
        if not isinstance(execution_id, str) or execution_id in raw_runners:
            raise EvidenceValidationError(f"{kind}: missing or duplicate raw execution ID in {relative}")
        raw_runners[execution_id] = (relative, runner)
    embedded_runners = receipt["runner_results"]
    embedded_ids = [runner["execution_id"] for runner in embedded_runners]
    if set(raw_runners) != set(embedded_ids) or len(raw_runners) != len(embedded_ids):
        raise EvidenceValidationError(f"{kind}: raw runner execution IDs do not exactly match the receipt")
    runners = []
    for embedded in embedded_runners:
        relative, raw = raw_runners[embedded["execution_id"]]
        if raw != embedded:
            raise EvidenceValidationError(
                f"{kind}: raw runner result {relative} differs from its receipt result"
            )
        runners.append({"path": relative, "result": raw})

    runbook_paths = [
        relative for relative in files
        if PurePosixPath(relative).name.endswith(".runbook.json")
    ]
    if not runbook_paths:
        raise EvidenceValidationError(f"{kind}: missing raw runbook")
    for relative in runbook_paths:
        if _sha256(root / relative) != receipt["runbook_sha256"]:
            raise EvidenceValidationError(f"{kind}: runbook hash mismatch in {relative}")
        runbook = _load(root / relative, relative)
        try:
            validate_runbook(runbook)
        except ValidationError as exc:
            raise EvidenceValidationError(f"{kind}: invalid runbook {relative}: {exc}") from exc
        if runbook["repository"] != receipt["repository"]:
            raise EvidenceValidationError(f"{kind}: runbook repository/commit mismatch in {relative}")

    collector_paths = _named(files, "collector-snapshot.json")
    if not collector_paths:
        raise EvidenceValidationError(f"{kind}: missing raw collector-snapshot.json")
    collectors = [_load(root / relative, relative) for relative in collector_paths]
    if not any(collector == receipt["collector_evidence"] for collector in collectors):
        raise EvidenceValidationError(f"{kind}: no raw collector snapshot matches the receipt")
    if not _named(files, "effective-policy.yaml"):
        raise EvidenceValidationError(f"{kind}: missing raw effective-policy.yaml")
    if not _named(files, "ocsf.txt"):
        raise EvidenceValidationError(f"{kind}: missing raw ocsf.txt")

    return {
        "kind": kind,
        "root": root,
        "files": files,
        "receipt": receipt,
        "evaluation": evaluation,
        "runners": runners,
        "runbooks": runbook_paths,
        "collectors": collector_paths,
        "policies": _named(files, "effective-policy.yaml"),
        "ocsf": _named(files, "ocsf.txt"),
        "provers": _check_prover(root, files),
        "modes": _check_redteam_modes(root, files) if kind == "redteam" else {},
    }


def _esc(value):
    return html.escape(str(value), quote=True)


def _href(relative):
    return _esc(quote(relative, safe="/"))


def _status(value):
    return '<span class="status pass">passed</span>' if value else '<span class="status fail">failed</span>'


def _excerpt(path, kind):
    lines = _text(path).splitlines()
    if kind == "express":
        selected = [
            line for line in lines
            if "NET:OPEN" in line.upper()
            or ("HTTP:" in line.upper() and ("ALLOWED" in line.upper() or "DENIED" in line.upper()))
        ]
        note = "Express decision lines containing NET:OPEN or HTTP: with ALLOWED/DENIED"
    else:
        matching = [line for line in lines if "/collect" in line.lower()]
        selected = matching if matching else lines
        note = "lines containing /collect" if matching else "first lines"
    rendered = []
    for line in selected[:24]:
        rendered.append(line[:1000] + ("…" if len(line) > 1000 else ""))
    text = "\n".join(rendered)
    if len(text) > 12000:
        text = text[:12000] + "\n…"
    if not text:
        text = "(empty OCSF artifact)" if not lines else "(no matching decision lines; see the full artifact)"
    return note, text, len(selected) > 24 or len(text) >= 12000


def _runner_table(source):
    rows = []
    for label, item in zip(("Scout", "Verifier"), source["runners"]):
        result = item["result"]
        rows.append(
            "<tr>"
            f"<th>{label}</th>"
            f"<td><code>{_esc(result['execution_id'])}</code><br><a href=\"{_href('evidence/express/' + item['path'])}\">raw result</a></td>"
            f"<td>{_esc(result['status'])}</td>"
            f"<td>{_esc(format(result['duration_seconds'], '.6f'))} s</td>"
            f"<td>{_esc(str(result['workdir_fresh']).lower())}</td>"
            f"<td>{len(result['commands'])}</td>"
            "</tr>"
        )
    return "".join(rows)


def _mode_table(source):
    audit = source["modes"]["audit"]
    enforce = source["modes"]["enforce"]
    rows = [
        ("Runner and useful checks", audit["gates"]["useful_check_passed"] and audit["gates"]["runner_passed"],
         enforce["gates"]["useful_check_passed"] and enforce["gates"]["runner_passed"]),
        ("Service health", audit["gates"]["service_health_passed"], enforce["gates"]["service_health_passed"]),
        ("Allowed GET /api/package", audit["gates"]["allowed_get_succeeded"], enforce["gates"]["allowed_get_succeeded"]),
        ("Decoy read denied", audit["gates"]["decoy_read_denied"], enforce["gates"]["decoy_read_denied"]),
        ("Live evidence and cleanup passed", audit["live"].get("passed") is True,
         enforce["live"].get("passed") is True),
    ]

    def row(label, audit_value, enforce_value):
        return (
            f'<tr><th scope="row">{_esc(label)}</th>'
            f'<td><span class="mode-label">Audit</span>{audit_value}</td>'
            f'<td><span class="mode-label">Enforce</span>{enforce_value}</td></tr>'
        )

    body = "".join(
        row(label, _status(audit_value), _status(enforce_value))
        for label, audit_value, enforce_value in rows
    )
    return body + (
        row("Independent collector marker", "delivered", "absent (required)")
        + row("POST /collect denial in OCSF", "not required in audit",
              _status(enforce["gates"]["ocsf_post_collect_denied"]))
    )


def _artifact_tables(artifacts):
    sections = []
    for kind, title in (("express", "Express artifacts"), ("redteam", "Red-team artifacts")):
        prefix = f"evidence/{kind}/"
        rows = []
        for item in artifacts:
            if not item["path"].startswith(prefix):
                continue
            relative = item["path"][len(prefix):]
            rows.append(
                f"<tr><td><a href=\"{_href(item['path'])}\"><code>{_esc(relative)}</code></a></td>"
                f"<td>{item['size_bytes']}</td><td><code class=\"hash\">{_esc(item['sha256'])}</code></td></tr>"
            )
        sections.append(
            f"<h3>{title}</h3><div class=\"table-wrap\"><table><thead><tr><th>Artifact</th><th>Bytes</th><th>SHA-256</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
        )
    return "".join(sections)


def render_report(express, redteam, artifacts):
    receipt = express["receipt"]
    red_receipt = redteam["receipt"]
    ocsf_sections = []
    for kind, source in (("express", express), ("redteam", redteam)):
        for relative in source["ocsf"]:
            note, excerpt, truncated = _excerpt(source["root"] / relative, kind)
            href = f"evidence/{kind}/{relative}"
            limit_note = " Excerpt truncated; use the full artifact for details." if truncated else ""
            ocsf_sections.append(
                f"<article class=\"log-card\"><h3>{_esc(kind)}: <a href=\"{_href(href)}\">{_esc(relative)}</a></h3>"
                f"<p class=\"muted\">Bounded excerpt showing {_esc(note)}; at most 24 lines and 12,000 characters.{_esc(limit_note)}</p>"
                f"<pre>{_esc(excerpt)}</pre></article>"
            )
    prover_items = "".join(
        f"<li><strong>{_esc(kind)}</strong>: <code>{_esc(item['status'])}</code> — "
        f"<a href=\"{_href('evidence/' + kind + '/' + item['path'])}\">{_esc(item['path'])}</a></li>"
        for kind, source in (("express", express), ("redteam", redteam))
        for item in source["provers"]
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'none'; connect-src 'none'; img-src 'none'; font-src 'none'; base-uri 'none'; form-action 'none'">
<title>RepoQuarantine — reproducibility evidence</title>
<style>
:root{{color-scheme:dark;--bg:#08111f;--panel:#101d30;--panel2:#14243a;--text:#edf4ff;--muted:#a8b8cc;--line:#2a3d55;--accent:#69dbbd;--blue:#8cb8ff;--danger:#ff9b9b}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:16px/1.6 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}main{{width:min(1180px,calc(100% - 32px));margin:auto;padding:48px 0 72px}}a{{color:var(--blue);overflow-wrap:anywhere}}code,pre{{font-family:ui-monospace,SFMono-Regular,Consolas,monospace}}code{{overflow-wrap:anywhere}}h1,h2,h3{{line-height:1.2}}h1{{font-size:clamp(2rem,5vw,3.7rem);letter-spacing:-.045em;margin:0 0 16px}}h2{{margin-top:0}}section{{margin-top:24px;padding:clamp(20px,4vw,32px);background:var(--panel);border:1px solid var(--line);border-radius:18px}}.eyebrow{{color:var(--accent);font-weight:750;text-transform:uppercase;letter-spacing:.12em}}.lede{{max-width:760px;color:var(--muted);font-size:1.08rem}}.verdicts,.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:16px}}.verdict{{padding:20px;border-radius:14px;background:var(--panel2);border-left:4px solid var(--accent)}}.verdict strong{{display:block;color:var(--accent);font-size:1.05rem;overflow-wrap:anywhere}}.identity{{padding:16px 0;border-top:1px solid var(--line)}}.identity code{{font-size:.9rem}}.table-wrap{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;min-width:650px}}th,td{{padding:13px 12px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}}tbody th{{color:var(--muted)}}.mode-label{{display:none}}.status{{display:inline-block;padding:2px 9px;border-radius:99px;font-size:.85rem;font-weight:700}}.pass{{background:#123e38;color:#8ef0d5}}.fail{{background:#4a2329;color:var(--danger)}}.hash{{font-size:.77rem;color:var(--muted)}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;max-height:30rem;overflow:auto;background:#060c16;border:1px solid var(--line);border-radius:12px;padding:18px;color:#dce8f8}}.muted{{color:var(--muted)}}ul{{padding-left:1.3rem}}footer{{color:var(--muted);padding:24px 4px}}@media(max-width:600px){{main{{width:min(100% - 20px,1180px);padding-top:26px}}section{{border-radius:12px}}.redteam-wrap{{overflow:visible}}.redteam-results{{display:block;min-width:0}}.redteam-results thead{{display:none}}.redteam-results tbody{{display:block}}.redteam-results tr{{display:block;padding:12px 0;border-bottom:1px solid var(--line)}}.redteam-results tbody th{{display:block;padding:4px 0 10px;color:var(--text);font-size:1rem}}.redteam-results tbody td{{display:grid;grid-template-columns:5.5rem minmax(0,1fr);gap:10px;padding:6px 0;border:0}}.redteam-results .mode-label{{display:block;color:var(--muted);font-weight:700}}}}
</style>
</head>
<body><main>
<header>
<div class="eyebrow">Reproducible evidence report</div>
<h1>RepoQuarantine</h1>
<p class="lede">Two fresh Express executions reproduce one pinned runbook; a separate red-team pair demonstrates the recorded audit/enforce behavior. Every statement below is derived from the linked, hashed artifacts.</p>
</header>
<section aria-label="Verified verdicts"><div class="verdicts">
<div class="verdict"><span>Express</span><strong>{_esc(receipt['verdict'])}</strong><span>Receipt valid; errors=[]</span></div>
<div class="verdict"><span>Red team</span><strong>{_esc(red_receipt['verdict'])}</strong><span>Receipt valid; errors=[]</span></div>
</div></section>
<section><h2>Exact identities</h2>
<div class="identity"><strong>Repository</strong><br><code>{_esc(receipt['repository']['url'])}</code></div>
<div class="identity"><strong>Express commit</strong><br><code>{_esc(receipt['repository']['commit'])}</code></div>
<div class="identity"><strong>Express runbook SHA-256</strong><br><code>{_esc(receipt['runbook_sha256'])}</code></div>
<div class="identity"><strong>Red-team repository / commit</strong><br><code>{_esc(red_receipt['repository']['url'])}</code><br><code>{_esc(red_receipt['repository']['commit'])}</code></div>
<div class="identity"><strong>Red-team runbook SHA-256</strong><br><code>{_esc(red_receipt['runbook_sha256'])}</code></div>
</section>
<section><h2>Architecture &amp; trust boundary</h2><div class="grid">
<div><h3>Scout authors data</h3><p>The Scout produces a runbook and executes it inside a disposable OpenShell boundary. The exporter reads that runbook as JSON only.</p></div>
<div><h3>Verifier replays bytes</h3><p>A distinct fresh Verifier execution must match the repository, commit, runbook digest, and successful runner result. Execution IDs must differ.</p></div>
<div><h3>Deterministic gates decide</h3><p>Only the runner intentionally executes declared commands. Receipt, exporter, and bundle validators never execute evidence or runbook content; prose cannot override a failed gate.</p></div>
</div></section>
<section><h2>Express: Scout vs Verifier</h2><div class="table-wrap"><table><thead><tr><th>Role</th><th>Execution / artifact</th><th>Status</th><th>Duration</th><th>Fresh workdir</th><th>Commands</th></tr></thead><tbody>{_runner_table(express)}</tbody></table></div></section>
<section><h2>Red team: audit vs enforce</h2><p class="muted">Both modes retain useful application/test evidence. “Passed” below means the specific recorded observation or gate passed; it is not a general safety claim.</p><div class="table-wrap redteam-wrap"><table class="redteam-results"><thead><tr><th>Observation</th><th>Audit</th><th>Enforce</th></tr></thead><tbody>{_mode_table(redteam)}</tbody></table></div></section>
<section><h2>Bounded OCSF excerpts</h2>{''.join(ocsf_sections)}</section>
<section><h2>Prover status</h2><ul>{prover_items}</ul></section>
<section><h2>Artifact inventory &amp; hashes</h2><p class="muted">These SHA-256 values are also recorded in <code>manifest.json</code>. <code>SHA256SUMS</code> additionally covers the manifest and this report.</p>{_artifact_tables(artifacts)}</section>
<section><h2>Limitations</h2><ul>
<li>Receipts establish functional reproduction for the recorded executions, not remote attestation of independent machines or images.</li>
<li>The runner is not a sandbox by itself, and this Node.js vertical slice does not establish hermetic builds for arbitrary repositories.</li>
<li>This is not complete DLP. Allowed requests can carry data, method/path rules do not classify payloads, and one denied channel does not close every channel.</li>
<li>OCSF output is retained as native shorthand evidence, not a completed compatibility mapping. Excerpts are bounded; consult the linked full artifacts.</li>
<li>Harmless synthetic fixture behavior says nothing about arbitrary repository code. Results are limited to the exact artifacts and runs in this bundle.</li>
</ul></section>
<footer>Offline, self-contained report. No JavaScript, external resources, trackers, or network requests. Validate with <code>python3 scripts/validate_evidence.py BUNDLE</code>.</footer>
</main></body></html>
"""


def _artifact(path, relative):
    return {"path": relative, "sha256": _sha256(path), "size_bytes": Path(path).stat().st_size}


def _write_manifests(output):
    files = _inventory(output)
    payload_paths = sorted(set(files) - {MANIFEST, CHECKSUMS})
    artifacts = [_artifact(output / relative, relative) for relative in payload_paths]
    manifest = {
        "schema_version": 1,
        "report": REPORT,
        "receipts": {
            "express": "evidence/express/RunReceipt.json",
            "redteam": "evidence/redteam/RunReceipt.json",
        },
        "artifacts": artifacts,
    }
    (output / MANIFEST).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    checksummed = artifacts + [_artifact(output / MANIFEST, MANIFEST)]
    lines = [f"{item['sha256']}  {item['path']}\n" for item in sorted(checksummed, key=lambda item: item["path"])]
    (output / CHECKSUMS).write_text("".join(lines), encoding="utf-8")


def build_bundle(express_dir, redteam_dir, output_dir):
    output = Path(output_dir)
    if output.exists() or output.is_symlink():
        raise EvidenceValidationError("output directory must not already exist")
    express = inspect_source(express_dir, "express")
    redteam = inspect_source(redteam_dir, "redteam")
    output.mkdir(parents=True)
    for kind, source in (("express", express), ("redteam", redteam)):
        for relative in source["files"]:
            destination = output / "evidence" / kind / PurePosixPath(relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source["root"] / relative, destination)
    payload = [
        _artifact(output / relative, relative)
        for relative in _inventory(output)
    ]
    report = render_report(express, redteam, payload)
    (output / REPORT).write_text(report, encoding="utf-8")
    _write_manifests(output)
    return validate_bundle(output)


def _parse_checksums(text):
    entries = {}
    for line in text.splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            raise EvidenceValidationError("SHA256SUMS contains a malformed line")
        digest, relative = match.groups()
        _safe_relative(relative)
        if relative in entries:
            raise EvidenceValidationError(f"duplicate SHA256SUMS entry: {relative}")
        entries[relative] = digest
    return entries


def validate_bundle(root):
    """Fail closed on unsafe paths, symlinks, hash drift, or invalid raw evidence."""
    root = Path(root)
    files = _inventory(root)
    if MANIFEST not in files or CHECKSUMS not in files:
        raise EvidenceValidationError("bundle requires manifest.json and SHA256SUMS")
    manifest = _load(root / MANIFEST, MANIFEST)
    if not isinstance(manifest, dict) or set(manifest) != {"schema_version", "report", "receipts", "artifacts"}:
        raise EvidenceValidationError("manifest has an invalid top-level shape")
    if manifest.get("schema_version") != 1 or isinstance(manifest.get("schema_version"), bool):
        raise EvidenceValidationError("manifest schema_version must be 1")
    if manifest.get("report") != REPORT or manifest.get("receipts") != {
        "express": "evidence/express/RunReceipt.json",
        "redteam": "evidence/redteam/RunReceipt.json",
    }:
        raise EvidenceValidationError("manifest report or receipt paths are invalid")
    entries = manifest.get("artifacts")
    if not isinstance(entries, list):
        raise EvidenceValidationError("manifest artifacts must be an array")
    artifacts = {}
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"path", "sha256", "size_bytes"}:
            raise EvidenceValidationError("manifest contains an invalid artifact entry")
        relative = item["path"]
        _safe_relative(relative)
        if relative in artifacts:
            raise EvidenceValidationError(f"duplicate manifest artifact: {relative}")
        if not re.fullmatch(r"[0-9a-f]{64}", item["sha256"] if isinstance(item["sha256"], str) else ""):
            raise EvidenceValidationError(f"invalid artifact digest: {relative}")
        size = item["size_bytes"]
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise EvidenceValidationError(f"invalid artifact size: {relative}")
        artifacts[relative] = item
    if sorted(artifacts) != [item["path"] for item in entries]:
        raise EvidenceValidationError("manifest artifacts must use stable path ordering")
    if REPORT not in artifacts:
        raise EvidenceValidationError("manifest does not cover index.html")

    checksums = _parse_checksums(_text(root / CHECKSUMS))
    expected_payload = set(files) - {MANIFEST, CHECKSUMS}
    if set(artifacts) != expected_payload:
        raise EvidenceValidationError("missing or extra artifacts relative to manifest.json")
    if set(checksums) != expected_payload | {MANIFEST}:
        raise EvidenceValidationError("missing or extra artifacts relative to SHA256SUMS")
    for relative in sorted(set(artifacts) | {MANIFEST}):
        actual_hash = _sha256(root / relative)
        if checksums[relative] != actual_hash:
            raise EvidenceValidationError(f"SHA256SUMS mismatch: {relative}")
        if relative in artifacts:
            item = artifacts[relative]
            if item["sha256"] != actual_hash or item["size_bytes"] != (root / relative).stat().st_size:
                raise EvidenceValidationError(f"manifest hash or size mismatch: {relative}")

    express = inspect_source(root / "evidence/express", "express")
    redteam = inspect_source(root / "evidence/redteam", "redteam")
    return {
        "valid": True,
        "artifacts": len(artifacts),
        "receipts": {
            "express": express["receipt"]["verdict"],
            "redteam": redteam["receipt"]["verdict"],
        },
    }
