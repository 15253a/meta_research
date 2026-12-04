from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import stat

from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.semantic_mcp import TOOL_DISCOVERY_OPERATION_IDS
from meta_research.work_material_contract import CREATION_MATERIAL_OPERATION_IDS


@contextmanager
def owned_directory(path):
    descriptors = []
    try:
        descriptor = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
        descriptors.append(descriptor)
        for part in path.parts[1:]:
            descriptor = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                 dir_fd=descriptor)
            descriptors.append(descriptor)
        yield descriptor
    except OSError as error:
        raise OwnerConflict("creation_work_unsafe") from error
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def _remove_owned_contents(directory):
    for name in os.listdir(directory):
        details = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if stat.S_ISDIR(details.st_mode):
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            try:
                _remove_owned_contents(child)
            finally:
                os.close(child)
            os.rmdir(name, dir_fd=directory)
        else:
            os.unlink(name, dir_fd=directory)


class ProtectedCreation:
    def __init__(self, owner, binding, inputs, operation_ref):
        identity = canonical_hash({"workspace_ref": binding.location.workspace_ref,
                                   "root_session_ref": binding.location.root_session_ref})
        self.runtime = None
        self.work_root = (owner._bases["companion"] / "creation-work" / identity).absolute()
        resolved_work_root = self.work_root.resolve()
        for item in inputs.references:
            raw_original = Path(item["source"]["absolute_path"])
            if (
                raw_original.absolute().is_relative_to(self.work_root)
                or raw_original.resolve().is_relative_to(resolved_work_root)
            ):
                raise OwnerConflict("creation_original_in_work")
        self.owner = owner
        self.operation = owner._hc.begin_creation_material_operation(inputs, binding, operation_ref)
        self.operation.work = self
        self.binding = replace(binding, location=replace(binding.location, directory=self.work_root))
        self.work_ref = "creation_work:" + canonical_hash({"operation_ref": operation_ref})
        self.relative_directory = "operations/" + canonical_hash({"operation_ref": operation_ref})
        owner._ensure_directory(self.work_root)
        owner._ensure_directory(self.work_directory)
        self._token = None
        self._terminal = False
        self._executed = False
        self.sealed_identity = None
        self.read_basis = None
        self.read_literature = None
        self.read_basis_historical = False
        self.read_inherited_literature = ()
        self.execution_binding = {"operation_ref": operation_ref, "fence_ref": self.operation.fence_ref,
            "binding_hash": self.operation.binding_hash, "work_ref": self.work_ref,
            "work_directory": str(self.work_directory),
            "runtime_contract": "host-direct-v1"}

    @property
    def work_directory(self):
        return self.work_root / self.relative_directory

    def channel(self, extra_operations=()):
        from meta_research.root_resident_mcp import RootResidentMcpAccess
        if self._terminal or self.owner._creation_gateway is None or self.owner._creation_endpoint is None:
            raise OwnerConflict("creation_material_channel_unavailable")
        operations = (*TOOL_DISCOVERY_OPERATION_IDS, *CREATION_MATERIAL_OPERATION_IDS, "effects.reconcile", *extra_operations)
        connection, _ = self.owner._creation_gateway.issue_channel(
            run_ref=self.operation.operation_ref, attempt_ref=self.operation.operation_ref,
            root_session_ref=self.operation.binding.location.root_session_ref,
            fence_ref=self.operation.fence_ref, capability_binding_hash=self.operation.binding_hash,
            operation_ids=operations, root_kind="companion", phase="creation_materials")
        self._revoke()
        self._token = connection.token
        self.owner._creation_channels[hashlib.sha256(connection.token.encode()).hexdigest()] = self.operation
        return RootResidentMcpAccess(self.owner._creation_endpoint + "/mcp", connection.token,
                                    self.operation.binding_hash, operations, self.binding)

    def bind_context_readers(self, basis, literature):
        memory = self.owner._hc._research_memory.creation_bases
        exact = memory.query(basis["basis_ref"], basis["basis_hash"])
        memory.require_current(exact)
        identity = exact.get("input_identity")
        if (identity is None or identity["anchor"] != self.operation.inputs.anchor.as_dict()
            or identity["material_set_hash"] != self.operation.inputs.set_hash):
            raise OwnerConflict("creation_basis_unbound")
        self.read_basis = memory.reference(exact)
        self.read_inherited_literature = tuple(item["snapshot"] for item in exact.get("inherited_literature", []))
        self.read_literature = None if literature is None else dict(literature["source_snapshot"])
        if self.read_literature is not None:
            metadata = memory._owner.read_literature_snapshot_metadata(self.read_literature["snapshot_ref"])
            anchor = self.operation.inputs.anchor
            generation = metadata.get("context_generation")
            if anchor.kind == "manual_question_creation":
                request = self.owner._hc.query_deepfetch_request(metadata["request_ref"])
                if (request is None or request.creation_context_kind != anchor.kind
                    or request.creation_context_ref != anchor.ref or request.quest_ref != metadata["quest_ref"]):
                    raise OwnerConflict("creation_literature_unbound")
                generation = request.context_generation
            if (metadata["snapshot_hash"] != self.read_literature["snapshot_hash"]
                or metadata.get("creation_context_kind", "quest_initialization") != anchor.kind
                or (metadata.get("creation_context_ref") or metadata["initialization_id"]) != anchor.ref
                or generation != anchor.generation):
                raise OwnerConflict("creation_literature_unbound")
        self.execution_binding["context_readers"] = {"basis": self.read_basis, "literature": self.read_literature}

    def bind_reassessment_readers(self, reassessment):
        memory = self.owner._hc._research_memory.creation_bases
        predecessor = memory.query(reassessment["predecessor"]["basis_ref"], reassessment["predecessor"]["basis_hash"])
        anchor = predecessor["input_identity"]["anchor"]
        if (anchor["kind"], anchor["ref"]) != (self.operation.inputs.anchor.kind, self.operation.inputs.anchor.ref):
            raise OwnerConflict("creation_basis_unbound")
        self.read_basis = memory.reference(predecessor)
        self.read_basis_historical = True
        self.read_inherited_literature = tuple(item["snapshot"] for item in memory._literature_relations(predecessor).values())
        self.execution_binding["context_readers"] = {"basis": self.read_basis,
            "historical": True, "inherited_literature": self.read_inherited_literature}

    def completed_handoff(self):
        if self.runtime is not None:
            outcome = self.runtime.request_stop()
            if not outcome["descendants_ended"] or outcome["status"] not in {"completed", "stopped"}:
                raise OwnerConflict("protected_creation_unknown_outcome")
        self._executed = True

    def run(self, call):
        if self._terminal:
            raise OwnerConflict("creation_work_closed")
        if self.runtime is None:
            raise OwnerConflict("protected_creation_runtime_unavailable")
        completed = self.runtime.run(call)
        self._executed = True
        return completed

    def request_stop(self):
        if self.runtime is not None:
            return self.runtime.request_stop()
        return {"status": "completed" if self._executed else "stopped", "descendants_ended": True}

    @contextmanager
    def new_copy(self, effect_key, suffix):
        with owned_directory(self.work_root) as root:
            parent = root
            opened = []
            try:
                for part in self.relative_directory.split("/"):
                    try:
                        os.mkdir(part, 0o700, dir_fd=parent)
                    except FileExistsError:
                        pass
                    parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                    opened.append(parent)
                name = canonical_hash({"effect_key": effect_key}) + suffix
                descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                     0o600, dir_fd=parent)
                try:
                    with os.fdopen(descriptor, "wb") as stream:
                        yield stream, name
                        stream.flush()
                        os.fsync(stream.fileno())
                        details = os.fstat(stream.fileno())
                        if details.st_nlink != 1:
                            raise OwnerConflict("creation_work_unsafe")
                except BaseException:
                    os.unlink(name, dir_fd=parent)
                    raise
            except OSError as error:
                raise OwnerConflict("creation_work_unsafe") from error
            finally:
                for descriptor in reversed(opened):
                    os.close(descriptor)

    @contextmanager
    def read_file(self, path):
        from meta_research.server_materials import relative_parts
        parts = relative_parts(path)
        if not parts:
            raise OwnerConflict("creation_work_path_invalid")
        with owned_directory(self.work_directory) as root:
            opened = []
            try:
                parent = root
                for part in parts[:-1]:
                    parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                    opened.append(parent)
                descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
                opened.append(descriptor)
                details = os.fstat(descriptor)
                if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1:
                    raise OwnerConflict("creation_work_unsafe")
                yield descriptor, details
            except OSError as error:
                raise OwnerConflict("creation_work_unsafe") from error
            finally:
                for descriptor in reversed(opened):
                    os.close(descriptor)

    def copy_receipt_available(self, receipt):
        with self.read_file(receipt["work_file"]["path"]) as (_, details):
            if (details.st_dev, details.st_ino) != (receipt["device"], receipt["inode"]):
                raise OwnerConflict("creation_work_changed")

    def retain_source(self, source):
        from sqlalchemy import text
        from meta_research.creation_inputs import require_identity
        from meta_research.server_materials import observation

        if self.sealed_identity is None or not self._terminal:
            raise OwnerConflict("creation_work_not_sealed")
        require_identity(self.owner._hc, self.sealed_identity)
        key = "creation_custody:" + canonical_hash({"operation": self.operation.operation_ref,
            "identity": self.sealed_identity.digest, "source": source})
        database = self.owner._hc._database
        with database.read() as connection:
            row = connection.execute(text("SELECT receipt_json FROM root_creation_custody WHERE custody_ref=:ref"),
                                     {"ref": key}).first()
        if row is not None:
            receipt = json.loads(row.receipt_json)
            with self.owner.server_files._open(receipt["locator"]) as (descriptor, details):
                if details["kind"] != "file" or int(details["size"]) != receipt["bytes"]:
                    raise OwnerConflict("creation_custody_changed")
                with os.fdopen(os.dup(descriptor), "rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != receipt["sha256"]:
                    raise OwnerConflict("creation_custody_changed")
            return receipt

        @contextmanager
        def selected_file():
            if source["kind"] == "work_file":
                if source["work_ref"] != self.work_ref:
                    raise OwnerConflict("creation_work_unbound")
                if source["trial_ref"] is not None:
                    with database.read() as connection:
                        trial = connection.execute(text("SELECT receipt_json FROM hc_creation_material_copies "
                            "WHERE effect_key=:ref AND operation_ref=:operation AND fence_ref=:fence AND state='ready'"),
                            {"ref": source["trial_ref"], "operation": self.operation.operation_ref,
                             "fence": self.operation.fence_ref}).first()
                    if trial is None or json.loads(trial.receipt_json)["work_file"] != source:
                        raise OwnerConflict("creation_trial_unbound")
                with self.read_file(source["path"]) as (descriptor, details):
                    yield descriptor, observation(details), None
            else:
                reference = next((item for item in self.operation.inputs.references
                                  if item["reference_ref"] == source["reference_ref"]), None)
                if reference is None:
                    raise OwnerConflict("material_not_visible")
                with self.owner.server_files._open_reference(reference["source"], source["path"]) as (descriptor, details):
                    if details["kind"] != "file" or details["observation_ref"] != source["observation_ref"]:
                        raise OwnerConflict("material_source_changed")
                    locator = reference["source"]["absolute_path"].rstrip("/")
                    if source["path"]:
                        locator += "/" + source["path"]
                    yield descriptor, details, locator

        destination = self.owner._bases["companion"] / ".creation-custody"
        self.owner._ensure_directory(destination)
        name = key.split(":", 1)[1]
        with selected_file() as (descriptor, before, original_locator), owned_directory(destination) as directory:
            digest = hashlib.sha256()
            count = 0
            output = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o400, dir_fd=directory)
            try:
                with os.fdopen(output, "wb") as stream:
                    while True:
                        chunk = os.pread(descriptor, 1024 * 1024, count)
                        if not chunk:
                            break
                        stream.write(chunk)
                        digest.update(chunk)
                        count += len(chunk)
                    stream.flush()
                    os.fsync(stream.fileno())
                    if os.fstat(stream.fileno()).st_nlink != 1:
                        raise OwnerConflict("creation_work_unsafe")
                if observation(os.fstat(descriptor)) != before or count != int(before["size"]):
                    raise OwnerConflict("creation_source_changed")
                receipt = {"custody_ref": key, "source": source, "locator": str(destination / name),
                    "original_locator": original_locator, "sha256": digest.hexdigest(), "bytes": count}
                require_identity(self.owner._hc, self.sealed_identity)
                with database.fenced_write() as connection:
                    connection.execute(text("INSERT INTO root_creation_custody(custody_ref,operation_ref,source_json,receipt_json) "
                        "VALUES(:ref,:operation,:source,:receipt)"), {"ref": key, "operation": self.operation.operation_ref,
                        "source": canonical_json(source), "receipt": canonical_json(receipt)})
                return receipt
            except BaseException:
                os.unlink(name, dir_fd=directory)
                raise

    def seal(self):
        try:
            if not self._executed:
                raise OwnerConflict("protected_creation_unknown_outcome")
            outcome = self.request_stop()
            if not outcome["descendants_ended"] or outcome["status"] not in {"completed", "stopped"}:
                raise OwnerConflict("protected_creation_unknown_outcome")
            identity = self.operation.seal()
            self.sealed_identity = identity
            self._terminal = True
            return identity
        finally:
            self._revoke()

    def cleanup_after_acceptance(self, basis):
        from sqlalchemy import text

        if self.sealed_identity is None or not self._terminal:
            return {"status": "retained", "reason": "creation_work_not_sealed"}
        try:
            memory = self.owner._hc._research_memory.creation_bases
            exact = memory.query(basis["basis_ref"], basis["basis_hash"])
            memory.require_current(exact)
            identity = exact["input_identity"]
            if (identity["anchor"] != self.sealed_identity.anchor.as_dict()
                or identity["material_set_hash"] != self.sealed_identity.material_set_hash):
                raise OwnerConflict("creation_input_stale")
            with self.owner._hc._database.read() as connection:
                row = connection.execute(text("SELECT state FROM hc_creation_material_operations WHERE operation_ref=:ref"),
                    {"ref": self.operation.operation_ref}).one()
                pending = connection.execute(text("SELECT 1 FROM hc_creation_material_copies WHERE operation_ref=:ref AND state='pending' LIMIT 1"),
                    {"ref": self.operation.operation_ref}).first()
            if row.state != "sealed":
                raise OwnerConflict("creation_work_not_sealed")
            if pending is not None:
                raise OwnerConflict("creation_copy_pending")
            for source in exact["sources"]:
                if source["selection_reason"] is None:
                    continue
                if source["intake_state"] != "accepted" or source["binding"] is None:
                    raise OwnerConflict("creation_source_not_accepted")
                binding = source["binding"]
                memory._owner.verify_asset_binding(asset_ref=binding["asset_ref"], version_ref=binding["version_ref"],
                    content_hash=binding["content_hash"], manifest_hash=binding["manifest_hash"],
                    receipt=memory._owner.query_asset_version(binding["version_ref"]).receipt)
            with owned_directory(self.work_root) as directory:
                try:
                    operations = os.open("operations", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                except FileNotFoundError:
                    return {"status": "cleaned"}
                try:
                    name = self.relative_directory.split("/")[1]
                    try:
                        child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=operations)
                    except FileNotFoundError:
                        return {"status": "cleaned"}
                    try:
                        _remove_owned_contents(child)
                    finally:
                        os.close(child)
                    os.rmdir(name, dir_fd=operations)
                finally:
                    os.close(operations)
            return {"status": "cleaned"}
        except (OwnerConflict, OSError) as error:
            return {"status": "retained", "reason": getattr(error, "code", "creation_work_unsafe")}

    def fail(self, *, unknown_outcome=False):
        try:
            self.operation.fail(unknown_outcome=unknown_outcome)
            self._terminal = True
        finally:
            self._revoke()

    def _revoke(self):
        if self._token is not None:
            self.owner._creation_channels.pop(hashlib.sha256(self._token.encode()).hexdigest(), None)
            self.owner._creation_gateway.revoke_channel(self._token)
            self._token = None


class ProtectedCreationRunner:
    runtime_conditions = (
        "This actual creation runtime is Linux x86_64 in a private filesystem. "
        "Native parent and delegated children, shell, HOME, caches and outputs share that boundary. "
        "External originals are unreadable as host paths; use the granted bounded material discover/read/copy tools. "
        "Only explicit /bin/node and Python3.12 standard-library light programs are supplied. "
        "Tk GUI, third-party Python scientific packages and implicit Node process.execPath self-spawn are unsupported. "
        "An unsupported command fails here; there is no host execution fallback. "
        "Keep edits and output in this operation's declared work directory."
    )

    def __init__(self, work, *, read_only_inputs=(), environment=None, input_layout_root=None):
        self.work = work
        self.read_only_inputs = tuple(read_only_inputs)
        self.input_layout_root = input_layout_root
        self.environment = dict(environment or {})
        self._stop_requested = False

    def run_job(self, job_ref, argv, prompt, timeout_seconds, environment=None):
        return self._run_job(job_ref, argv, prompt, timeout_seconds, environment)

    def run_streaming_job(self, job_ref, argv, prompt, timeout_seconds, stdout_path,
                          environment=None, *, stdout_max_bytes=64 * 1024 * 1024):
        return self._run_job(job_ref, argv, prompt, timeout_seconds, environment,
                             stdout_path=stdout_path, stdout_max_bytes=stdout_max_bytes)

    def _run_job(self, job_ref, argv, prompt, timeout_seconds, environment=None, *,
                 stdout_path=None, stdout_max_bytes=64 * 1024 * 1024):
        from meta_research.idea_skill import IdeaSkillUnavailable
        from meta_research.protected_creation_runtime import NativeCreationCall, ProtectedCreationError
        if job_ref != self.work.operation.operation_ref:
            raise IdeaSkillUnavailable("creation_operation_identity_invalid")
        slots = {}
        for option in ("--output-schema", "--output-last-message"):
            if argv.count(option) != 1:
                raise IdeaSkillUnavailable("creation_native_handoff_invalid")
            index = argv.index(option)
            if index + 1 == len(argv):
                raise IdeaSkillUnavailable("creation_native_handoff_invalid")
            slots[option] = Path(argv[index + 1])
        if stdout_path is not None and (
            Path(stdout_path) != slots["--output-schema"].with_name("stdout.jsonl")
            or slots["--output-schema"].parent != slots["--output-last-message"].parent
        ):
            raise IdeaSkillUnavailable("creation_native_handoff_invalid")
        try:
            with (_private_stdout(Path(stdout_path)) if stdout_path is not None else nullcontext(None)) as stream:
                def write_stdout(chunk):
                    pending = memoryview(chunk)
                    while pending:
                        written = stream.write(pending)
                        if not written:
                            raise OSError("creation stdout write failed")
                        pending = pending[written:]
                completed = self.work.run(NativeCreationCall(tuple(argv), prompt, timeout_seconds,
                    {**self.environment, **(environment or {})},
                    (*self.read_only_inputs, slots["--output-schema"]), (slots["--output-last-message"],),
                    None if stream is None else write_stdout, stdout_max_bytes,
                    input_layout_root=self.input_layout_root))
                if stream is not None:
                    os.fsync(stream.fileno())
            if self._stop_requested and completed.returncode != 0:
                raise IdeaSkillUnavailable("codex_cli_stopped")
            return completed
        except ProtectedCreationError as error:
            raise IdeaSkillUnavailable(error.code) from error

        except OSError as error:
            raise IdeaSkillUnavailable("codex_cli_io_unavailable") from error

    def cancel_job(self, job_ref):
        if job_ref != self.work.operation.operation_ref:
            return {"status": "not_running", "descendants_ended": False}
        self._stop_requested = True
        return self.work.request_stop()


@contextmanager
def _private_stdout(path):
    from meta_research.idea_skill import IdeaSkillUnavailable

    with owned_directory(path.parent) as parent:
        try:
            details = os.fstat(parent)
            if details.st_uid != 0 or details.st_mode & 0o022:
                raise IdeaSkillUnavailable("codex_operation_spool_invalid")
            descriptor = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=parent)
            with os.fdopen(descriptor, "wb", buffering=0) as stream:
                os.fchmod(stream.fileno(), 0o600)
                details = os.fstat(stream.fileno())
                if not stat.S_ISREG(details.st_mode) or details.st_uid != 0 or details.st_nlink != 1:
                    raise IdeaSkillUnavailable("codex_operation_spool_invalid")
                yield stream
        except FileExistsError as error:
            raise IdeaSkillUnavailable("codex_operation_spool_invalid") from error
        except OSError as error:
            raise IdeaSkillUnavailable("codex_cli_io_unavailable") from error
