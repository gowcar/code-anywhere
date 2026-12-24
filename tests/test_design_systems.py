import asyncio
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from src.design_systems import DesignSystems, build_mcp, install_opencode


class DesignSystemTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.buddy = self.root / 'buddy'
        self.web = self.buddy / 'design/web'
        self.web.mkdir(parents=True)
        (self.web / 'DESIGNER.md').write_text('Source handoff is read-only. Full component guide is not exported.')
        (self.web / 'DESIGN.md').write_text('Use the original tokens; this is a reference, not execution authorization.')
        (self.web / 'tokens.json').write_text('{"name":"DigitalBuddy","color":{"brand":"#4d94eb"}}')
        (self.web / 'tokens.css').write_text(':root {--brand: #4d94eb}')
        (self.buddy / 'private-token').write_text('must-never-be-readable')
        self.archive = self.buddy / 'resources/DigitalBuddy-VI-Kit.zip'
        self.archive.parent.mkdir()
        self.image = b'\x89PNG\r\n\x1a\noriginal-asset'
        with zipfile.ZipFile(self.archive, 'w') as archive:
            archive.writestr('DigitalBuddy-VI-Kit/README-zh-CN.md', 'Original VI Kit')
            archive.writestr('DigitalBuddy-VI-Kit/avatars/circle/avatar.png', self.image)
            archive.writestr('DigitalBuddy-VI-Kit/../../private-token', 'must-not-export')
            archive.writestr('/DigitalBuddy-VI-Kit/absolute.png', self.image)
            archive.writestr('other/unregistered.txt', 'not-part-of-kit')
        self.kb = self.root / 'ei-kb'
        self.kb.mkdir()
        (self.kb / 'design-system.md').write_text('Private EI shared design knowledge body')
        self.catalog = DesignSystems(self.root / 'owner/design.json', self.root / 'cache')

    def register(self):
        return self.catalog.register_ei(self.kb, self.buddy)

    def test_empty_registration_and_resource_gaps_are_honest(self):
        self.assertEqual(self.catalog.list()['systems'], [])
        self.assertFalse(self.catalog.path.exists())
        self.register()
        system = self.catalog.list()['systems'][0]
        self.assertEqual(system['name'], 'EI 设计系统')
        self.assertIn('not been exported', system['missing'][0])
        self.assertEqual(system['available_resources'], 7)
        self.assertEqual(self.catalog.path.stat().st_mode & 0o777, 0o600)
        self.buddy.rename(self.root / 'removed-source')
        system = self.catalog.list()['systems'][0]
        self.assertFalse(system['source_roots_available'])
        self.assertEqual(system['available_resources'], 1)

    def test_registration_is_idempotent_and_does_not_edit_sources(self):
        before = (self.web / 'tokens.json').read_bytes()
        first = self.register()
        saved = self.catalog.path.read_bytes()
        self.assertEqual(self.register(), first)
        self.assertEqual(self.catalog.path.read_bytes(), saved)
        self.assertEqual((self.web / 'tokens.json').read_bytes(), before)

    def test_only_curated_files_are_read_and_text_reads_are_paginated(self):
        self.register()
        outside = self.web / 'pages'
        outside.mkdir()
        (outside / 'escape.md').symlink_to(self.buddy / 'private-token')
        self.assertEqual(self.catalog.list_resources('ei', prefix='applications/digital-buddy/web/pages/')['total'], 0)
        for resource in ['../../private-token', 'applications/digital-buddy/web/../../private-token', 'applications/digital-buddy/web/pages/escape.md',
                         'applications/digital-buddy/vi/../../private-token', 'private-token']:
            with self.subTest(resource=resource), self.assertRaises(ValueError):
                self.catalog.read('ei', resource)
        one = self.catalog.read('ei', 'applications/digital-buddy/web/tokens.json', limit=10)
        two = self.catalog.read('ei', 'applications/digital-buddy/web/tokens.json', offset=one['next_offset'])
        self.assertEqual(one['content'] + two['content'], (self.web / 'tokens.json').read_text())
        for options in [{'offset': -1}, {'limit': 32001}]:
            with self.assertRaises(ValueError):
                self.catalog.read('ei', 'applications/digital-buddy/web/tokens.json', **options)

    def test_zip_assets_export_original_bytes_without_zip_slip_or_source_changes(self):
        self.register()
        before = self.archive.read_bytes()
        page = self.catalog.list_resources('ei', prefix='applications/digital-buddy/vi/', limit=1)
        self.assertEqual(page['total'], 2)
        self.assertEqual(page['next_offset'], 1)
        result = self.catalog.read('ei', 'applications/digital-buddy/vi/avatars/circle/avatar.png')
        asset = Path(result['asset_path'])
        self.assertEqual(asset.read_bytes(), self.image)
        self.assertEqual(asset.stat().st_mode & 0o777, 0o600)
        self.assertEqual(result['sha256'], hashlib.sha256(self.image).hexdigest())
        self.assertEqual(self.archive.read_bytes(), before)
        self.assertTrue(asset.is_relative_to(self.catalog.cache))
        self.assertEqual(self.catalog.read('ei', 'applications/digital-buddy/vi/README-zh-CN.md')['content'], 'Original VI Kit')

    def test_binary_cache_refuses_a_symlink_destination(self):
        self.register()
        self.catalog.cache.mkdir()
        digest = hashlib.sha256(self.image).hexdigest()
        (self.catalog.cache / digest).symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.catalog.read('ei', 'applications/digital-buddy/vi/avatars/circle/avatar.png')
        self.assertFalse((self.root / 'avatar.png').exists())

    def test_native_install_preserves_config_and_advertises_registered_system_to_all_channels(self):
        self.register()
        config = self.root / 'opencode/opencode.json'
        config.parent.mkdir()
        original = {'providers': {'existing': {'keep': True}}, 'model': 'existing/model',
                    'permissions': [{'action': 'some_tool', 'resource': '*', 'effect': 'deny'}],
                    'instructions': ['/existing.md'],
                    'mcp': {'servers': {'other': {'type': 'remote', 'url': 'https://example.invalid'}}}}
        config.write_text(json.dumps(original))
        result = install_opencode(config, self.catalog)
        installed = json.loads(config.read_text())
        for key in ('providers', 'model', 'permissions'):
            self.assertEqual(installed[key], original[key])
        self.assertEqual(installed['mcp']['servers']['other'], original['mcp']['servers']['other'])
        self.assertEqual(installed['instructions'][0], '/existing.md')
        guide = Path(result['instructions']).read_text()
        self.assertIn('EI 设计系统 (ei)', guide)
        for channel in ('Web', 'TUI', 'Telegram'):
            self.assertIn(channel, guide)
        self.assertFalse(installed['mcp']['servers']['ca_design']['codemode'])
        before = config.read_bytes()
        install_opencode(config, self.catalog)
        self.assertEqual(config.read_bytes(), before)

    def test_native_install_does_not_replace_an_unrelated_server(self):
        config = self.root / 'opencode.json'
        before = json.dumps({'mcp': {'servers': {'ca_design': {'command': ['some-other-tool']}}}})
        config.write_text(before)
        with self.assertRaises(ValueError):
            install_opencode(config, self.catalog)
        self.assertEqual(config.read_text(), before)
        self.assertFalse((self.root / 'instructions').exists())

    def test_tools_are_read_only_and_do_not_register_arbitrary_sources(self):
        self.register()
        mcp = build_mcp(self.catalog)
        result = asyncio.run(mcp.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}))
        tools = result['result']['tools']
        self.assertEqual(len(tools), 3)
        for tool in tools:
            self.assertTrue(tool['annotations']['readOnlyHint'])
            self.assertFalse(tool['annotations']['destructiveHint'])
        response = asyncio.run(mcp.handle({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
            'params': {'name': 'read_design_resource', 'arguments': {
                'system_id': 'ei', 'resource_id': 'applications/digital-buddy/web/tokens.json'}}}))
        self.assertFalse(response['result']['isError'])
        self.assertIn('DigitalBuddy', response['result']['structuredContent']['content'])

    def test_system_owner_is_ei_while_original_product_labels_remain_application_examples(self):
        self.register()
        system = self.catalog.list()['systems'][0]
        self.assertEqual((system['id'], system['name'], system['owner']), ('ei', 'EI 设计系统', 'EI'))
        self.assertEqual(system['applications'][0]['role'], 'consumer example')
        resource = self.catalog.read('ei', 'applications/digital-buddy/web/tokens.json')
        self.assertEqual(resource['owner'], 'EI')
        self.assertEqual(resource['role'], 'application_example')
        self.assertEqual(json.loads(resource['content'])['name'], 'DigitalBuddy')
        self.assertIn('do not define universal EI defaults', resource['interpretation'])

    def test_knowledge_authority_is_a_reference_without_reading_or_copying_its_body(self):
        self.register()
        original = Path.read_text

        def guarded(path, *args, **kwargs):
            if path == self.kb / 'design-system.md':
                raise AssertionError('Catalog must not bypass project KB opt-in')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'read_text', guarded), patch.object(Path, 'read_bytes', side_effect=AssertionError):
            reference = self.catalog.read('ei', 'knowledge/design-system.md')
        self.assertFalse(reference['kb_body_loaded'])
        self.assertNotIn('content', reference)
        self.assertEqual(reference['status'], 'authoritative_knowledge_reference')

    def test_old_product_named_registration_is_corrected_without_creating_another_system(self):
        self.catalog.path.parent.mkdir()
        self.catalog.path.write_text(json.dumps({'version': 1, 'systems': [{
            'id': 'digitalbuddy', 'name': 'DigitalBuddy', 'root': str(self.buddy),
            'scope': 'old mistaken product ownership', 'missing': ['full guide not exported']}]}))
        self.assertEqual(self.catalog.list()['systems'][0]['name'], 'EI 设计系统')
        self.register()
        self.assertEqual([s['id'] for s in self.catalog.entries()], ['ei'])
        legacy = self.catalog.read('digitalbuddy', 'web/tokens.json')
        self.assertEqual(legacy['system_id'], 'ei')
        self.assertEqual(legacy['role'], 'application_example')

    def test_ei_authority_can_exist_without_a_buddy_application(self):
        self.catalog.register_ei(self.kb)
        resources = self.catalog.list_resources('ei')['resources']
        self.assertEqual([r['id'] for r in resources], ['knowledge/design-system.md'])
        self.assertEqual(self.catalog.list()['systems'][0]['applications'], [])


if __name__ == '__main__':
    unittest.main()
