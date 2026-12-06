import base64
from pathlib import Path
from contextlib import closing
import pytest

from fastapi.testclient import TestClient

from meta_research.web import create_app
from guidance_confirmation_helpers import prepare_guidance_submission
from test_public_human_reply_delivery import _login
from test_public_idea_stage import _DeterministicIdeaSkill, _runtime, _confirm_direct_quest


@pytest.mark.parametrize('failed_commit', [False, True])
def test_guidance_binary_upload_keeps_receiving_work_and_exact_replay(tmp_path, monkeypatch, failed_commit):
    observed = {}
    literal = b'\xff\x00human measurement\x80'

    class Submit(_DeterministicIdeaSkill):
        def generate_draft(self, request):
            human = self.runtime.owners.human_collaboration
            with closing(TestClient(create_app(self.runtime, base_url='http://testserver', control_key='control'))) as client:
                headers = _login(client, self.runtime)
                receiver = {'kind': 'quest', 'quest_ref': self.quest}
                command = {
                    'receiver': receiver,
                    'selections': [],
                    'description': 'Supplied measurement',
                    'uploads': [{'relative_path': 'measurement.bin', 'media_type': 'application/octet-stream',
                                 'content_base64': base64.b64encode(literal).decode()}],
                }
                body = prepare_guidance_submission(human, self.quest, 'Use this measurement as a reference.',
                    key='binary-guidance', work_materials=command)
                if failed_commit:
                    record = human._feed.record
                    def fail_acceptance(connection, kind, payload):
                        if kind == 'human_collaboration.work_materials_submitted':
                            raise OSError('injected acceptance transaction failure')
                        return record(connection, kind, payload)
                    with monkeypatch.context() as patch:
                        patch.setattr(human._feed, 'record', fail_acceptance)
                        with pytest.raises(OSError, match='injected acceptance'):
                            client.post('/api/v1/human-collaboration/guidance', json=body,
                                headers={**headers, 'Idempotency-Key': 'confirm-binary-guidance'})
                    assert human.query_work_materials('guidance', self.quest) == []
                    assert human.query_collaboration_projection(('quest:' + self.quest,))['soft_constraints'] == []
                response = client.post('/api/v1/human-collaboration/guidance', json=body,
                    headers={**headers, 'Idempotency-Key': 'confirm-binary-guidance'})
                assert response.status_code == 201, response.text
                material = response.json()['work_materials'][0]
                assert material['receiver'] == receiver
                ref = material['references'][0]
                assert ref['source']['kind'] == 'file'
                uploaded_path = Path(ref['source']['absolute_path'])
                assert f'/quests/{self.quest}/uploaded-materials/' in uploaded_path.as_posix()
                assert uploaded_path.read_bytes() == literal
                assert response.json()['guidance']['work_materials'].get('uploads') is None
                again = client.post('/api/v1/human-collaboration/guidance', json=body,
                    headers={**headers, 'Idempotency-Key': 'confirm-binary-guidance'})
                assert again.json() == response.json()
                observed.update(material)
            return super().generate_draft(request)

    provider = Submit()
    runtime = _runtime(tmp_path / 'runtime', provider)
    provider.runtime = runtime
    try:
        provider.quest = _confirm_direct_quest(runtime)['quest_ref']
        before = {item.version_ref for item in runtime.owners.research_memory.query_asset_inventory()}
        for _ in range(6):
            runtime.idea_stage.process_once()
            if observed:
                break
        assert observed
        assert {item.version_ref for item in runtime.owners.research_memory.query_asset_inventory()} == before
    finally:
        runtime.close()


def test_guidance_upload_rejects_same_root_and_idempotency_content_change(tmp_path):
    from meta_research.owners.common import OwnerConflict
    from test_public_human_collaboration_ladder import _DeterministicDraftingProvider, _confirm_direct_quest as _confirm_hc, _runtime as _hc_runtime
    runtime = _hc_runtime(tmp_path / 'runtime', _DeterministicDraftingProvider())
    try:
        human = runtime.owners.human_collaboration
        init_id = _confirm_hc(runtime)['initialization_id']
        for _ in range(8):
            if not human.reconcile_once():
                break
        quest = human.query_quest_creation(init_id)['quest_ref']
        receiver = {'kind': 'quest', 'quest_ref': quest}
        original_file = [{'relative_path': 'note.bin', 'media_type': 'application/octet-stream', 'content_base64': base64.b64encode(b'\x00one').decode()}]
        changed_file = [{'relative_path': 'note.bin', 'media_type': 'application/octet-stream', 'content_base64': base64.b64encode(b'\x00two').decode()}]
        human.submit_human_guidance(quest_ref=quest, original_text='Keep original.',
            work_materials={'receiver': receiver, 'selections': [], 'description': 'First upload.', 'uploads': original_file}, idempotency_key='same-key')
        with pytest.raises(OwnerConflict, match='material_idempotency_conflict'):
            human.submit_human_guidance(quest_ref=quest, original_text='Keep original.',
                work_materials={'receiver': receiver, 'selections': [], 'description': 'First upload.', 'uploads': changed_file}, idempotency_key='same-key')
    finally:
        runtime.close()
