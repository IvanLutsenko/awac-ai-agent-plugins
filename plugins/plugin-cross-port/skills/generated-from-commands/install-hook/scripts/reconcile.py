"""Filesystem reconciliation for dual-target plugin marketplaces."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from convert_cc_to_codex import Converter, load_repo_config
from convert_codex_to_cc import ReverseConverter
import adaptation
import adaptation_state
from marketplace_sync import (
    plugin_source_path,
    reconcile_order,
    remove_entry,
    seed_cc_marketplace,
    seed_codex_marketplace,
    upsert_cc_entry,
    upsert_codex_entry,
)
from plugin_state import load as load_state
from plugin_state import new_plugin_state, save as save_state


# What a converter reads, by source side.
SOURCES = {
    "claude-code": (".claude-plugin", "commands", "agents", "scripts"),
    "codex": (".codex-plugin", "skills"),
}

# Removed from a plugin that joins codex_exclude.
CODEX_ARTIFACTS = (
    ".codex-plugin",
    "skills/generated-from-commands",
    ".plugin-cross-port",
    ".plugin-cross-port.json",
)


@dataclass
class PluginResult:
    name: str
    status: str
    target: str
    error: str = ""


@dataclass
class ReconcileReport:
    results: list[PluginResult]
    changed_paths: list[Path]

    @property
    def exit_code(self) -> int:
        if self.changed_paths:
            return 1
        return 0 if all(result.status == "synced" for result in self.results) else 1


class Reconciler:
    def __init__(self, repo_root: Path, *, dry_run: bool = False):
        self.repo_root = repo_root.resolve()
        self.dry_run = dry_run
        self.config = load_repo_config(self.repo_root)
        self.marketplace_state_path = self.repo_root / self.config["marketplace_state"]
        self.results: list[PluginResult] = []
        self.written: set[str] = set()

    def attach_marketplace(
        self,
        source: str,
        *,
        only: set[str] | None = None,
        exclude: set[str] | None = None,
    ) -> ReconcileReport:
        self._validate_source(source)
        canonical_path = self._marketplace_path(source)
        canonical = self._read_json(canonical_path)
        selected_entries = [
            entry
            for entry in canonical.get("plugins", [])
            if (only is None or entry["name"] in only)
            and (exclude is None or entry["name"] not in exclude)
        ]

        target = self._opposite(source)
        state = {
            "version": 1,
            "source_of_truth": source,
            "source_marketplace": self._rel(canonical_path),
            "targets": {target: self.config[self._marketplace_config_key(target)]},
            "plugins": {},
        }
        existing_state = load_state(self.marketplace_state_path, default={})
        if existing_state.get("codex_exclude"):
            state["codex_exclude"] = existing_state["codex_exclude"]
        if existing_state.get("skills_authored"):
            state["skills_authored"] = existing_state["skills_authored"]
        for entry in selected_entries:
            name = entry["name"]
            plugin_path = self._entry_plugin_path(source, entry)
            state["plugins"][name] = {
                "path": self._rel(plugin_path),
                "source_of_truth": source,
                "status": "synced",
            }
        return self._reconcile(selected_entries=selected_entries, attach_state=state)

    def sync(
        self,
        *,
        changed_only: set[str] | None = None,
        stage: bool = False,
    ) -> ReconcileReport:
        if changed_only is not None:
            validation = self._validate_staged_generated_edits(changed_only)
            if validation is not None:
                return validation
        if self.dry_run:
            return self._dry_run_reconcile(changed_only=changed_only)
        state = self._load_marketplace_state()
        canonical = state["source_marketplace"]
        if stage and self._staged([canonical]) and self._unstaged([canonical]):
            message = f"{canonical} has unstaged changes: stage or stash them"
            return ReconcileReport([PluginResult("marketplace", "failed", "", message)], [])
        report = self._reconcile(changed_only=changed_only)
        if stage and report.exit_code == 0:
            report.results += self._stage_output(state)
        return report

    def _stage_output(self, before: dict[str, Any]) -> list[PluginResult]:
        """Stage what the last sync wrote or deleted.

        Output is generated from the working tree. When a plugin has unstaged sources, its output
        stays out of the index: it would not match the committed sources. If the commit changes
        its sources too, no output can match, and that is a failure."""
        state = self._load_marketplace_state()
        failures = []
        shared = (
            self.marketplace_state_path,
            self._marketplace_path("codex"),
            self._marketplace_path("claude-code"),
        )
        paths = [path for path in map(self._rel, shared) if path in self.written]
        by_hand: set[str] = set()
        for result in self.results:
            root = state["plugins"][result.name]["path"]
            source = state["plugins"][result.name]["source_of_truth"]
            sources = [f"{root}/{path}" for path in SOURCES[source]]
            unstaged = self._unstaged(sources)
            if unstaged:
                if self._staged(sources):
                    message = (
                        f"{', '.join(sorted(unstaged))}: unstaged, and {result.target} files "
                        "are generated from it. Stage or stash it"
                    )
                    failures.append(PluginResult(result.name, "failed", result.target, message))
                continue
            if source == "claude-code":
                generated = (".codex-plugin", "skills/generated-from-*")
            else:
                generated = (".claude-plugin", "commands/generated-from-codex-*")
            paths += [f"{root}/{path}" for path in (".plugin-cross-port.json", *generated)]
            plugin_state = load_state(
                self.repo_root / root / ".plugin-cross-port.json", default={}
            )
            by_hand |= {
                f"{root}/{path}" for path in _as_list(plugin_state.get("manually_maintained"))
            }
        if failures:
            return failures
        detached = {
            name: info["path"]
            for name, info in before.get("plugins", {}).items()
            if name not in state["plugins"]
        }
        for name in state.get("codex_exclude") or []:
            detached.setdefault(name, f"{self.config['plugins_dir']}/{name}")
        for name, root in detached.items():
            if name in before.get("plugins", {}) and not (self.repo_root / root).exists():
                paths.append(root)
            else:
                paths += [f"{root}/{artifact}" for artifact in CODEX_ARTIFACTS]

        # Untracked files only when sync wrote them: a draft may sit in a generated directory.
        new = self._git_paths(["ls-files", "--others", "--exclude-standard"], paths)
        files = self._git_paths(["ls-files", "--cached"], paths) | (new & self.written)
        subprocess.run(
            ["git", "--literal-pathspecs", "add", "-A", "--", *sorted(files - by_hand)],
            cwd=self.repo_root,
            check=True,
        )
        return []

    def _git_paths(self, command: list[str], paths: list[str]) -> set[str]:
        result = subprocess.run(
            ["git", *command, "-z", "--", *paths],
            cwd=self.repo_root,
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=True,
        )
        return set(result.stdout.split("\0")) - {""}

    def _staged(self, paths: list[str]) -> set[str]:
        return self._git_paths(["diff", "--cached", "--name-only"], paths)

    def _unstaged(self, paths: list[str]) -> set[str]:
        return self._git_paths(["diff", "--name-only"], paths) | self._git_paths(
            ["ls-files", "--others", "--exclude-standard"], paths
        )

    def check(self) -> ReconcileReport:
        with tempfile.TemporaryDirectory() as directory:
            copy_root = Path(directory) / "repo"
            self._copy_repo(copy_root)
            before = _file_hashes(copy_root)
            temp_report = Reconciler(copy_root)._reconcile()
            after = _file_hashes(copy_root)
            changed = [
                self.repo_root / path
                for path in sorted(set(before) | set(after))
                if before.get(path) != after.get(path)
            ]
            return ReconcileReport(temp_report.results + self._version_mismatches(), changed)

    def _version_mismatches(self) -> list[PluginResult]:
        """Every Claude Code entry against its manifest, Codex-excluded plugins included."""
        path = self._marketplace_path("claude-code")
        entries = self._read_json(path).get("plugins", []) if path.exists() else []
        mismatches = []
        for entry in entries:
            if "version" not in entry or not isinstance(entry.get("source", ""), str):
                continue
            manifest = self._entry_plugin_path("claude-code", entry) / ".claude-plugin/plugin.json"
            if not manifest.exists():
                continue
            version = self._read_json(manifest).get("version")
            if version != entry["version"]:
                message = (
                    f"{self._rel(path)} says {entry['version']}, "
                    f"{self._rel(manifest)} says {version}"
                )
                mismatches.append(PluginResult(entry["name"], "failed", "claude-code", message))
        return mismatches

    def _copy_repo(self, target: Path) -> None:
        """Links become files: through an absolute one, a run on the copy would write here."""
        shutil.copytree(
            self.repo_root,
            target,
            ignore=shutil.ignore_patterns(".git", "node_modules"),
            ignore_dangling_symlinks=True,
        )

    def _dry_run_reconcile(self, *, changed_only: set[str] | None = None) -> ReconcileReport:
        with tempfile.TemporaryDirectory() as directory:
            copy_root = Path(directory) / "repo"
            self._copy_repo(copy_root)
            before = _file_hashes(copy_root)
            temp_report = Reconciler(copy_root)._reconcile(changed_only=changed_only)
            after = _file_hashes(copy_root)
            changed = [
                self.repo_root / path
                for path in sorted(set(before) | set(after))
                if before.get(path) != after.get(path)
            ]
            return ReconcileReport(temp_report.results, changed)

    def _reconcile(
        self,
        *,
        selected_entries: list[dict[str, Any]] | None = None,
        changed_only: set[str] | None = None,
        attach_state: dict[str, Any] | None = None,
    ) -> ReconcileReport:
        """Marketplaces and their state are written only when no plugin failed."""
        self.results = []
        self.written = set()
        state = attach_state or self._load_marketplace_state()
        source = state["source_of_truth"]
        target = self._opposite(source)
        canonical_path = self.repo_root / state["source_marketplace"]
        canonical = self._read_json(canonical_path)
        canonical_entries = selected_entries or canonical.get("plugins", [])
        if changed_only is not None:
            canonical_entries = [
                entry for entry in canonical_entries if entry.get("name") in changed_only
            ]
        excluded = set(state.get("codex_exclude") or []) if target == "codex" else set()
        if excluded:
            canonical_entries = [
                entry for entry in canonical_entries if entry.get("name") not in excluded
            ]
        authored = set(state.get("skills_authored") or []) if target == "codex" else set()
        canonical_names = [entry["name"] for entry in canonical.get("plugins", [])]
        active_names = [entry["name"] for entry in canonical_entries]

        if selected_entries is None and changed_only is None:
            self._drop_removed_plugins(state, set(canonical_names))
            if self.results:
                return ReconcileReport(self.results, [])

        sibling_path = self._marketplace_path(target)
        sibling = self._seed_or_load_marketplace(target, source, canonical, sibling_path)

        for entry in canonical_entries:
            name = entry["name"]
            plugin_path = self._entry_plugin_path(source, entry)
            plugin_state = load_state(
                plugin_path / ".plugin-cross-port.json",
                default=new_plugin_state(name, source),
            )
            if attach_state is not None:
                plugin_state["source_of_truth"] = source
            plugin_source = plugin_state.get("source_of_truth", source)
            plugin_target = self._opposite(plugin_source)
            snapshot = self._snapshot_plugin(plugin_path)
            try:
                if attach_state is not None:
                    save_state(plugin_path / ".plugin-cross-port.json", plugin_state)
                self._run_converter(
                    plugin_path,
                    plugin_source,
                    skip_generated_skills=name in authored,
                )
                manifest = self._manifest(plugin_path, plugin_source)
                source_path = plugin_source_path(
                    plugin_path,
                    self.repo_root,
                    Path(self.config["plugins_dir"]),
                )
                status = "synced"
                error = ""
                state_warnings: list[str] = []
                result_warning = ""
                stale_adaptation: dict[str, Any] | None = None
                adaptation_payload = self._load_adaptation_state(plugin_path)
                if adaptation_payload:
                    adaptation.replay_reproducible_adaptations(
                        plugin_path, adaptation_payload
                    )
                    stale_adaptation = adaptation_state.classify_staleness(
                        adaptation_payload, plugin_path
                    )
                    stale_status = stale_adaptation["status"]
                    if stale_status == "stale-critical":
                        status = "needs-review"
                        error = "stale critical adaptation requires review"
                    elif stale_status == "stale-non-critical":
                        warning = "stale non-critical adaptation"
                        state_warnings.append(warning)
                        result_warning = warning
                if target == "codex":
                    upsert_codex_entry(
                        sibling, manifest, source_path, status, "Development"
                    )
                elif status == "synced":
                    upsert_cc_entry(sibling, manifest, source_path, "development")
                else:
                    remove_entry(sibling, manifest["name"])
                if plugin_source != source:
                    self._update_canonical_entry(
                        canonical, plugin_source, manifest, source_path
                    )
                plugin_state = self._load_generated_plugin_state(
                    plugin_path, name, plugin_source
                )
                plugin_state["status"] = status
                if error and status != "synced":
                    plugin_state["last_error"] = error
                elif "last_error" in plugin_state:
                    del plugin_state["last_error"]
                if state_warnings:
                    plugin_state["warnings"] = _as_list(
                        plugin_state.get("warnings", [])
                    ) + state_warnings
                if stale_adaptation and stale_adaptation["status"] != "current":
                    plugin_state["stale_adaptation"] = stale_adaptation
                elif "stale_adaptation" in plugin_state:
                    del plugin_state["stale_adaptation"]
                save_state(plugin_path / ".plugin-cross-port.json", plugin_state)
                state["plugins"][name] = {
                    "path": self._rel(plugin_path),
                    "source_of_truth": plugin_source,
                    "status": status,
                }
                if error:
                    state["plugins"][name]["last_error"] = error
                if state_warnings:
                    state["plugins"][name]["warnings"] = state_warnings
                self.results.append(
                    PluginResult(name, status, plugin_target, error or result_warning)
                )
            except BaseException as error:
                self._restore_plugin(plugin_path, snapshot)
                self.results.append(
                    PluginResult(name, "failed", plugin_target, str(error))
                )
            # Not in a finally: after a failed restore the snapshot is the only copy left.
            if snapshot is not None:
                shutil.rmtree(snapshot.parent)

        if any(result.status == "failed" for result in self.results):
            return ReconcileReport(self.results, [])

        for name in excluded:
            remove_entry(sibling, name)
            self._detach_codex_target(name, state)

        order_names = active_names
        if changed_only is not None:
            # Dropping an entry is up to a full sync, which runs when the canonical list is staged.
            known = [entry["name"] for entry in sibling["plugins"]]
            order_names = canonical_names + [n for n in known if n not in canonical_names]
        if target == "codex":
            sibling = reconcile_order(sibling, order_names)
        else:
            synced_names = [
                name
                for name in order_names
                if any(result.name == name and result.status == "synced" for result in self.results)
                or changed_only is not None
            ]
            sibling = reconcile_order(sibling, synced_names)

        self._write_json(sibling_path, sibling)
        self.written |= {self._rel(sibling_path), self._rel(self.marketplace_state_path)}
        if canonical != self._read_json(canonical_path):
            self._write_json(canonical_path, canonical)
            self.written.add(self._rel(canonical_path))
        save_state(self.marketplace_state_path, state)
        return ReconcileReport(self.results, [])

    def _load_adaptation_state(self, plugin_path: Path) -> dict[str, Any]:
        state_path = adaptation_state.state_path(plugin_path)
        if not state_path.exists():
            return {}
        return adaptation_state.load(state_path)

    def _load_generated_plugin_state(
        self, plugin_path: Path, name: str, source: str
    ) -> dict[str, Any]:
        path = plugin_path / ".plugin-cross-port.json"
        default = new_plugin_state(name, source)
        try:
            return load_state(path, default=default)
        except ValueError:
            return _load_converter_legacy_state(path, default)

    def _load_marketplace_state(self) -> dict[str, Any]:
        if not self.marketplace_state_path.exists():
            raise ValueError("Repository marketplace state is missing")
        return load_state(self.marketplace_state_path, default={})

    def _detach_codex_target(self, name: str, state: dict[str, Any]) -> None:
        """Remove generated Codex artifacts for a plugin marked CC-only.
        The plugin's authoritative (CC) side is left untouched."""
        info = state.get("plugins", {}).get(name, {})
        rel = info.get("path", f"{self.config['plugins_dir']}/{name}")
        plugin_path = (self.repo_root / rel).resolve()
        plugins_dir = (self.repo_root / self.config["plugins_dir"]).resolve()
        if plugin_path.name != name or plugins_dir not in plugin_path.parents:
            return
        for sub in CODEX_ARTIFACTS:
            artifact = plugin_path / sub
            if artifact.is_dir():
                shutil.rmtree(artifact)
            elif artifact.exists():
                artifact.unlink()
        state.get("plugins", {}).pop(name, None)

    def _validate_staged_generated_edits(
        self, changed_only: set[str]
    ) -> ReconcileReport | None:
        staged = subprocess.run(
            ["git", "diff", "--cached", "--name-only"],
            cwd=self.repo_root,
            text=True,
            capture_output=True,
            check=False,
        )
        if staged.returncode != 0:
            return None
        staged_paths = staged.stdout.splitlines()
        state = self._load_marketplace_state()
        # Reconcile a throwaway copy to learn the authoritative generated content.
        # A staged generated-side file is only an illegal manual edit when it
        # diverges from what reconcile would produce; tool-produced output that
        # already matches the source of truth is allowed.
        with tempfile.TemporaryDirectory() as directory:
            copy_root = Path(directory) / "repo"
            self._copy_repo(copy_root)
            Reconciler(copy_root)._reconcile(changed_only=changed_only)
            for name in changed_only:
                plugin_info = state.get("plugins", {}).get(name, {})
                plugin_path = self.repo_root / plugin_info.get("path", f"plugins/{name}")
                plugin_state = load_state(
                    plugin_path / ".plugin-cross-port.json",
                    default=new_plugin_state(name, plugin_info.get("source_of_truth", state["source_of_truth"])),
                )
                source = plugin_state.get("source_of_truth", state["source_of_truth"])
                manually_maintained = set(plugin_state.get("manually_maintained", []) or [])
                prefix = f"plugins/{name}/"
                for rel_path in staged_paths:
                    if not rel_path.startswith(prefix):
                        continue
                    plugin_rel = rel_path[len(prefix):]
                    if plugin_rel in manually_maintained:
                        continue
                    if not self._is_generated_side_path(plugin_rel, source):
                        continue
                    staged_file = self.repo_root / rel_path
                    reconciled_file = copy_root / rel_path
                    staged_content = (
                        staged_file.read_text(encoding="utf-8") if staged_file.exists() else None
                    )
                    reconciled_content = (
                        reconciled_file.read_text(encoding="utf-8")
                        if reconciled_file.exists()
                        else None
                    )
                    if staged_content != reconciled_content:
                        target = self._opposite(source)
                        message = (
                            f"Generated-side edit diverges from source of truth: {rel_path}. "
                            f"Source of truth: {source}"
                        )
                        return ReconcileReport(
                            [PluginResult(name, "failed", target, message)],
                            [],
                        )
        return None

    def _is_generated_side_path(self, plugin_rel: str, source: str) -> bool:
        if source == "claude-code":
            return plugin_rel.startswith(".codex-plugin/") or plugin_rel.startswith(
                "skills/generated-from-commands/"
            )
        return plugin_rel.startswith(".claude-plugin/") or plugin_rel.startswith(
            "commands/generated-from-codex-"
        )

    def _drop_removed_plugins(self, state: dict[str, Any], canonical_names: set[str]) -> None:
        """Forget plugins whose entry and directory are both gone. A directory without an
        entry may be a typo in the marketplace, and git cannot restore untracked files."""
        for name, info in list(state.get("plugins", {}).items()):
            if name in canonical_names:
                continue
            if (self.repo_root / info["path"]).exists():
                message = (
                    f"entry {name} is gone from {state['source_marketplace']}: "
                    f"restore it, or delete {info['path']} yourself"
                )
                self.results.append(PluginResult(name, "failed", "", message))
            else:
                del state["plugins"][name]

    def _run_converter(
        self, plugin_path: Path, source: str, *, skip_generated_skills: bool = False
    ) -> None:
        if source == "claude-code":
            converter = Converter(
                plugin_path,
                self.repo_root,
                False,
                True,
                False,
                sync_marketplace=False,
                skip_generated_skills=skip_generated_skills,
            )
        else:
            converter = ReverseConverter(
                plugin_path,
                self.repo_root,
                False,
                True,
                False,
                sync_marketplace=False,
            )
        code = converter.run()
        self.written |= set(converter.created)
        if code != 0:
            raise RuntimeError(f"converter exited {code}")

    def _update_canonical_entry(
        self,
        canonical: dict[str, Any],
        plugin_source: str,
        manifest: dict[str, Any],
        source_path: str,
    ) -> None:
        if plugin_source == "codex":
            upsert_cc_entry(canonical, manifest, source_path, "development")
        else:
            upsert_codex_entry(canonical, manifest, source_path, "synced", "Development")

    def _entry_plugin_path(self, source: str, entry: dict[str, Any]) -> Path:
        if source == "claude-code":
            rel = entry.get("source", f"./plugins/{entry['name']}")
        else:
            rel = entry.get("source", {}).get("path", f"./plugins/{entry['name']}")
        return (self.repo_root / rel).resolve()

    def _manifest(self, plugin_path: Path, source: str) -> dict[str, Any]:
        if source == "claude-code":
            return self._read_json(plugin_path / ".claude-plugin/plugin.json")
        return self._read_json(plugin_path / ".codex-plugin/plugin.json")

    def _seed_or_load_marketplace(
        self,
        target: str,
        source: str,
        canonical: dict[str, Any],
        path: Path,
    ) -> dict[str, Any]:
        if path.exists():
            return self._read_json(path)
        if target == "codex":
            return seed_codex_marketplace(canonical)
        return seed_cc_marketplace(canonical)

    def _snapshot_plugin(self, plugin_path: Path) -> Path | None:
        if not plugin_path.exists():
            return None
        temp_dir = Path(tempfile.mkdtemp(prefix="plugin-cross-port-snapshot-"))
        snapshot = temp_dir / plugin_path.name
        try:
            shutil.copytree(plugin_path, snapshot, symlinks=True)
        except BaseException:
            shutil.rmtree(temp_dir)
            raise
        return snapshot

    def _restore_plugin(self, plugin_path: Path, snapshot: Path | None) -> None:
        try:
            if plugin_path.exists():
                shutil.rmtree(plugin_path)
            if snapshot is not None:
                shutil.copytree(snapshot, plugin_path, symlinks=True)
        except OSError as error:
            raise RuntimeError(
                f"could not restore {plugin_path}, its files are in {snapshot}: {error}"
            ) from error

    def _marketplace_path(self, source: str) -> Path:
        return self.repo_root / self.config[self._marketplace_config_key(source)]

    def _marketplace_config_key(self, source: str) -> str:
        return "cc_marketplace" if source == "claude-code" else "codex_marketplace"

    def _opposite(self, source: str) -> str:
        return "codex" if source == "claude-code" else "claude-code"

    def _validate_source(self, source: str) -> None:
        if source not in {"claude-code", "codex"}:
            raise ValueError(f"Unsupported source: {source}")

    def _read_json(self, path: Path) -> dict[str, Any]:
        return json.loads(path.read_text(encoding="utf-8"))

    def _write_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        )

    def _rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.repo_root).as_posix()


def _file_hashes(root: Path) -> dict[str, str]:
    hashes = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and ".git" not in path.parts:
            hashes[path.relative_to(root).as_posix()] = hashlib.sha256(
                _stable_file_bytes(path)
            ).hexdigest()
    return hashes


def _stable_file_bytes(path: Path) -> bytes:
    if path.name != ".plugin-cross-port.json":
        return path.read_bytes()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return path.read_bytes()
    payload.pop("generated_at", None)
    return (json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


def _load_converter_legacy_state(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(default)
    payload: dict[str, Any] = {}
    current_key: str | None = None
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if raw_line.startswith("  - "):
            if current_key is not None:
                payload.setdefault(current_key, []).append(
                    _parse_converter_scalar(raw_line[4:].strip())
                )
            continue
        if raw_line.startswith("  "):
            if current_key is None:
                continue
            key, sep, value = raw_line.strip().partition(":")
            if sep:
                payload.setdefault(current_key, {})[key.strip()] = _parse_converter_scalar(
                    value.strip()
                )
            continue
        key, sep, value = raw_line.partition(":")
        if not sep:
            continue
        current_key = key.strip()
        if value.strip():
            payload[current_key] = _parse_converter_scalar(value.strip())
            current_key = None
        elif current_key in {"warnings", "manually_maintained"}:
            payload[current_key] = []
        else:
            payload[current_key] = {}
    merged = dict(default)
    merged.update(payload)
    return merged


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if value in {"", "[]", None}:
        return []
    return [value]


def _parse_converter_scalar(value: str) -> Any:
    if value in {"true", "True"}:
        return True
    if value in {"false", "False"}:
        return False
    if value in {"null", "None"}:
        return None
    if (value.startswith("'") and value.endswith("'")) or (
        value.startswith('"') and value.endswith('"')
    ):
        return value[1:-1]
    try:
        return int(value)
    except ValueError:
        return value
