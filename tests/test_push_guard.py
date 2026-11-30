"""The pre-push hook must stop deletions and force pushes; ALLOW_DESTRUCTIVE=1 opts out.

Run: .venv/bin/pytest tests/test_push_guard.py
"""
import os
import shutil
import subprocess
import tempfile
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(TESTS_DIR, os.pardir, '.githooks', 'pre-push')
ZERO = '0' * 40
IDENTITY = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
            'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


def hook_env(allow=False):
    env = dict(os.environ, **IDENTITY)
    env.pop('ALLOW_DESTRUCTIVE', None)
    if allow:
        env['ALLOW_DESTRUCTIVE'] = '1'
    return env


def run_hook(stdin, cwd, allow=False):
    return subprocess.run(
        ['sh', HOOK, 'origin', 'https://example.invalid/repo.git'],
        input=stdin, capture_output=True, text=True, env=hook_env(allow), cwd=cwd)


def git(*args, cwd):
    return subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, check=True,
                          env=hook_env()).stdout.strip()


class PushGuardTests(unittest.TestCase):

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git('init', '-q', cwd=self.repo)
        git('commit', '-q', '--allow-empty', '-m', 'a', cwd=self.repo)
        self.first = git('rev-parse', 'HEAD', cwd=self.repo)
        git('commit', '-q', '--allow-empty', '-m', 'b', cwd=self.repo)
        self.second = git('rev-parse', 'HEAD', cwd=self.repo)
        self.tag_delete = f'(delete) {ZERO} refs/tags/test {self.first}\n'

    def test_refuses_tag_deletion_and_names_refspec(self):
        r = run_hook(self.tag_delete, self.repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn('refs/tags/test', r.stderr)
        self.assertIn('ALLOW_DESTRUCTIVE=1', r.stderr)

    def test_refuses_branch_deletion(self):
        r = run_hook(f'(delete) {ZERO} refs/heads/main {self.first}\n', self.repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn('refs/heads/main', r.stderr)

    def test_allow_destructive_opt_out(self):
        r = run_hook(self.tag_delete, self.repo, allow=True)
        self.assertEqual(r.returncode, 0)

    def test_refuses_force_update(self):
        r = run_hook(f'refs/heads/main {self.first} refs/heads/main {self.second}\n', self.repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn('force update refs/heads/main', r.stderr)

    def test_refuses_tag_overwrite(self):
        r = run_hook(f'refs/tags/v1 {self.second} refs/tags/v1 {self.first}\n', self.repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn('refs/tags/v1', r.stderr)

    def test_allows_fast_forward_and_new_branch(self):
        stdin = (f'refs/heads/main {self.second} refs/heads/main {self.first}\n'
                 f'refs/heads/new {self.second} refs/heads/new {ZERO}\n')
        r = run_hook(stdin, self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)

    def push(self, *args, allow=False):
        return subprocess.run(['git', 'push', *args], cwd=self.repo,
                              capture_output=True, text=True, env=hook_env(allow))

    def test_real_git_push_is_refused(self):
        """The hook is wired in and executable: git itself must stop the deletion."""
        remote = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, remote, ignore_errors=True)
        git('init', '-q', '--bare', remote, cwd=self.repo)
        git('remote', 'add', 'origin', remote, cwd=self.repo)
        git('config', 'core.hooksPath', os.path.abspath(os.path.dirname(HOOK)), cwd=self.repo)
        git('push', '-q', 'origin', 'HEAD:refs/heads/main', cwd=self.repo)
        git('tag', 'test', cwd=self.repo)
        git('push', '-q', 'origin', 'test', cwd=self.repo)

        r = self.push('origin', ':refs/tags/test')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('refusing destructive push: delete refs/tags/test', r.stderr)
        self.assertIn('error: failed to push some refs', r.stderr)
        self.assertIn('refs/tags/test', git('ls-remote', '--tags', 'origin', cwd=self.repo))

        r = self.push('origin', ':refs/tags/test', allow=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('refs/tags/test', git('ls-remote', '--tags', 'origin', cwd=self.repo))


if __name__ == '__main__':
    unittest.main()
