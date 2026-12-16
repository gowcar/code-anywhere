import json
import multiprocessing
from pathlib import Path
import tempfile
import unittest

from src.project_memory import MemoryConflict, MemoryStore, RELATIVE_PATH


def add_parallel(root, number):
    MemoryStore(root).add(title=f'lesson {number}', kind='lesson', trigger='device maintenance',
        action=f'validate scenario {number}', verification='independent acceptance', evidence=['test fixture'])


class ProjectMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = MemoryStore(self.root)
        self.entry = dict(title='先明确用户流程', kind='lesson', trigger='节点管理和新建项目向导',
            action='先说明列表、详情、操作、返回和新设备前提，再按真实用户任务实现。',
            verification='按新增、维护、移除、失败恢复独立验收。', evidence=['node retrospective 2026-12-16'],
            tags=['节点', '产品交互'])

    def test_candidates_do_not_become_rules_and_restart_keeps_evidence_and_revision_history(self):
        candidate = self.store.add(**self.entry)
        self.assertEqual(self.store.search('节点'), [])
        self.assertEqual(self.store.summary('节点'), '')
        self.assertEqual(self.store.add(**self.entry)['id'], candidate['id'])
        active = self.store.revise(candidate['id'], version=1, reason='真实节点改造和SSH验收已验证', state='active')
        reopened = MemoryStore(self.root)
        self.assertEqual(reopened.search('节点连接')[0]['id'], active['id'])
        self.assertEqual(reopened.get(active['id'])['history'][0]['previous']['state'], 'candidate')
        self.assertIn('列表、详情', reopened.summary('节点'))
        corrected = reopened.revise(active['id'], version=2, reason='用户纠正入口层级', action='节点详情允许新建项目。')
        self.assertEqual(corrected['history'][-1]['previous']['action'], self.entry['action'])
        self.assertIn('节点详情允许新建项目', reopened.summary('节点'))
        reopened.revise(active['id'], version=3, reason='该做法不再适用', state='retired')
        self.assertEqual(reopened.search('节点'), [])
        self.assertEqual(reopened.summary('节点'), '')
        self.assertEqual(len(reopened.search('节点', states=['retired'])), 1)
        self.assertEqual(self.store.path.stat().st_mode & 0o077, 0)

    def test_old_buttons_cannot_overwrite_a_correction_or_reactivate_a_retired_memory(self):
        entry = self.store.add(**self.entry, state='active')
        self.store.revise(entry['id'], version=1, reason='用户新指示', state='retired')
        before = self.store.path.read_bytes()
        with self.assertRaises(MemoryConflict):
            self.store.revise(entry['id'], version=1, reason='过期按钮', state='active')
        self.assertEqual(self.store.path.read_bytes(), before)
        duplicate = self.store.add(**self.entry, state='active')
        self.assertEqual(duplicate['state'], 'retired')

    def test_no_cross_project_recall_and_symlink_memory_cannot_escape(self):
        one, two = self.root/'one', self.root/'two'
        one.mkdir(); two.mkdir()
        MemoryStore(one).add(**self.entry, state='active')
        self.assertEqual(MemoryStore(two).search('节点'), [])
        (two/'recon').symlink_to(one/'recon', target_is_directory=True)
        before = (one/RELATIVE_PATH).read_bytes()
        with self.assertRaises(ValueError):
            MemoryStore(two).add(**{**self.entry, 'title': 'wrong project'})
        self.assertEqual((one/RELATIVE_PATH).read_bytes(), before)

    def test_parallel_sessions_preserve_every_entry(self):
        ctx = multiprocessing.get_context('fork')
        processes = [ctx.Process(target=add_parallel, args=(str(self.root), i)) for i in range(6)]
        for process in processes: process.start()
        for process in processes:
            process.join(10)
            if process.is_alive(): process.kill(); process.join()
            self.assertEqual(process.exitcode, 0)
        self.assertEqual(len(self.store.document()['entries']), 6)

    def test_missing_evidence_or_invalid_schema_never_replaces_original(self):
        with self.assertRaises(ValueError):
            self.store.add(**{**self.entry, 'evidence': []})
        self.assertFalse(self.store.path.exists())
        self.store.add(**self.entry)
        self.store.path.write_text('{"schema":99,"entries":{}}')
        with self.assertRaises(ValueError):
            self.store.add(**{**self.entry, 'title': 'another lesson'})
        self.assertEqual(json.loads(self.store.path.read_text())['schema'], 99)

    def test_constraint_is_recalled_with_scenario_lessons_and_stays_inside_byte_budget(self):
        self.store.add(**self.entry, state='active')
        self.store.add(**{**self.entry, 'title':'对话偏好', 'kind':'constraint', 'trigger':'所有交付',
            'action':'区分已上线、缺失、待真人验证。'}, state='active')
        result = self.store.summary('节点', max_bytes=1000)
        self.assertIn('对话偏好', result)
        self.assertIn('先明确用户流程', result)
        self.assertLessEqual(len(result.encode()), 1000)


if __name__ == '__main__': unittest.main()
