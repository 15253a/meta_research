"""Receiving roots declare material use; RM and RG retain their authorities."""
import json
import time
import hashlib
import mimetypes
import os
from pathlib import Path
import stat
from contextlib import contextmanager

from sqlalchemy import text

from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation


def material_treatments(database, *, reference_ref=None, quest_ref=None, offset=0, limit=50, selected_only=False):
    return []


class MaterialProcessingMixin:
    def _material_scope(self, context, *, reconcile=False):
        verifier = (self._agent_runtime.verify_root_agent_human_request_reconcile_scope
            if reconcile else self._agent_runtime.verify_root_agent_runtime_scope)
        return verifier(root_kind=context.root_kind, run_ref=context.run_ref,
            attempt_ref=context.attempt_ref, root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref, runtime_binding_hash=context.capability_binding_hash)

    def _material_effect_key(self, context, effect_id, action):
        if not isinstance(effect_id, str) or not 1 <= len(effect_id) <= 128:
            raise OwnerConflict("material_effect_id_invalid")
        return "material_effect:" + canonical_hash({"root_kind": context.root_kind,
            "run_ref": context.run_ref, "root_session_ref": context.root_session_ref,
            "action": action, "effect_id": effect_id})

    def feedback_work_material(self, *, context, effect_id, **arguments):
        raise OwnerConflict("material_processing_operation_removed")

    def acquire_work_material(self, *, context, effect_id, **arguments):
        raise OwnerConflict("material_processing_operation_removed")


class RuntimeMaterialOperation:
    """Adapt the common observed-file copy to an authenticated research work."""
    def __init__(self, human, context, *, read_only: bool = False):
        self.human, self.context = human, context
        self.operation_ref = context.run_ref
        self.fence_ref = canonical_hash({"run_ref": context.run_ref, "root_session_ref": context.root_session_ref})
        self.work = RuntimeMaterialWork(
            human._root_workspaces.bind_runtime(
                context, create_directory=not read_only
            ).location
        )

    def authorize(self, context, reference_ref):
        self.human._material_scope(context)
        self.human._authorize_material(self.human.query_work_material(reference_ref), context)


class RuntimeMaterialWork:
    def __init__(self, location):
        self.location = location
        self.work_ref = location.work_ref
        self.relative_directory = ".work-materials"

    @contextmanager
    def new_copy(self, effect_key, suffix):
        from meta_research.creation_work import owned_directory
        with owned_directory(self.location.directory) as root:
            try:
                os.mkdir(self.relative_directory, 0o700, dir_fd=root)
            except FileExistsError:
                pass
            directory = os.open(self.relative_directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
            name = canonical_hash({"effect_key": effect_key}) + suffix
            try:
                descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
                try:
                    with os.fdopen(descriptor, "wb") as stream:
                        yield stream, self.relative_directory + "/" + name
                        stream.flush()
                        os.fsync(stream.fileno())
                        if os.fstat(stream.fileno()).st_nlink != 1:
                            raise OwnerConflict("workspace_file_unsafe")
                except BaseException:
                    os.unlink(name, dir_fd=directory)
                    raise
            except OSError as error:
                raise OwnerConflict("workspace_file_unsafe") from error
            finally:
                os.close(directory)

    def copy_receipt_available(self, receipt):
        from meta_research.server_materials import ServerFiles
        path = self.location.directory / receipt["work_file"]["path"]
        with ServerFiles()._open(str(path)) as (_, details):
            if (int(details["device"]), int(details["inode"])) != (receipt["device"], receipt["inode"]):
                raise OwnerConflict("workspace_content_changed")


def _locally_readable_source(reference: dict[str, object]) -> bool:
    return False
