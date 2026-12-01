import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from subprocess import CompletedProcess

SOURCE = Path(__file__).parents[1] / 'scripts' / 'garcar_fleet_sync.py'
spec = importlib.util.spec_from_file_location('fleet_sync', SOURCE)
fs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fs)

class MirrorTests(unittest.TestCase):
    def test_urls_exact(self):
        self.assertTrue(fs.origin_matches('git@github.com:Garrettc123/rhns-agent-core.git', 'Garrettc123', 'rhns-agent-core'))
        self.assertTrue(fs.origin_matches('https://github.com/Garrettc123/rhns-agent-core.git', 'Garrettc123', 'rhns-agent-core'))
        self.assertFalse(fs.origin_matches('https://TOKEN@github.com/Garrettc123/rhns-agent-core.git', 'Garrettc123', 'rhns-agent-core'))
        self.assertFalse(fs.origin_matches('https://github.com/attacker/rhns-agent-core.git', 'Garrettc123', 'rhns-agent-core'))

    def test_name_and_protocol_validation(self):
        for name in ['..', '../../private', 'bad/name', '']:
            with self.assertRaises(ValueError):
                fs.validate_name(name)
        with self.assertRaises(ValueError):
            fs.clone_url('Garrettc123', 'safe', 'ftp')

    def test_wrong_account_refuses_to_sync(self):
        def fake(argv, **kwargs):
            out = 'different-user\n' if argv[:3] == ['gh','api','user'] else ''
            return CompletedProcess(argv, 0, out, '')
        with patch.object(fs, 'command', fake):
            with self.assertRaisesRegex(RuntimeError, 'different user'):
                fs.list_repos('Garrettc123')

    def test_full_owner_inventory_multi_page(self):
        pages = [[{'name':'repo-1','default_branch':'main','owner':{'login':'Garrettc123'},'archived':False}],
                 [{'name':'repo-2','default_branch':'dev','owner':{'login':'Garrettc123'},'archived':False}]]
        def fake(argv, **kwargs):
            return CompletedProcess(argv, 0, 'Garrettc123\n' if argv[:3] == ['gh','api','user'] else __import__('json').dumps(pages) if '--slurp' in argv else '', '')
        with patch.object(fs, 'command', fake):
            self.assertEqual(len(fs.list_repos('Garrettc123')), 2)

    def test_duplicate_inventory_rejected(self):
        pages = [[{'name':'APP','default_branch':'main','owner':{'login':'Garrettc123'}},
                  {'name':'app','default_branch':'main','owner':{'login':'Garrettc123'}}]]
        def fake(argv, **kwargs):
            return CompletedProcess(argv, 0, 'Garrettc123\n' if argv[:3] == ['gh','api','user'] else __import__('json').dumps(pages) if '--slurp' in argv else '', '')
        with patch.object(fs, 'command', fake):
            with self.assertRaisesRegex(RuntimeError, 'Duplicate'):
                fs.list_repos('Garrettc123')

    def test_skips_dirty_without_fetch(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / 'app' / '.git').mkdir(parents=True)
            calls = []
            def fake(argv, **kwargs):
                calls.append(' '.join(argv))
                if argv[1:4] == ['remote', 'get-url', 'origin']:
                    return CompletedProcess(argv,0,'https://github.com/Garrettc123/app.git\n','')
                if argv[1:3] == ['rev-parse','HEAD']:
                    return CompletedProcess(argv,0,'a'*40+'\n','')
                if argv[1:3] == ['symbolic-ref','--quiet']:
                    return CompletedProcess(argv,0,'main\n','')
                if 'status' in argv:
                    return CompletedProcess(argv,0,'?? draft.txt\n','')
                return CompletedProcess(argv,0,'','')
            with patch.object(fs, 'command', fake):
                result = fs.sync_one({'name':'app','default_branch':'main'},root,owner='Garrettc123',protocol='https')
            self.assertEqual(result['status'],'DIRTY_SKIPPED')
            self.assertFalse(any('fetch' in v or 'merge' in v for v in calls))

    def test_mismatched_remote_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/'app'/'.git').mkdir(parents=True)
            with patch.object(fs,'command',return_value=CompletedProcess([],0,'git@github.com:other/app.git\n','')):
                result=fs.sync_one({'name':'app','default_branch':'main'},root,owner='Garrettc123',protocol='ssh')
            self.assertEqual(result['status'],'REMOTE_MISMATCH_SKIPPED')

    def test_rejects_feature_branch(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'app'/'.git').mkdir(parents=True)
            def fake(argv, **kwargs):
                if 'remote' in argv:
                    return CompletedProcess(argv,0,'https://github.com/Garrettc123/app.git\n','')
                return CompletedProcess(argv,0,'feature/experiment\n','')
            with patch.object(fs,'command',fake):
                self.assertEqual(fs.sync_one({'name':'app','default_branch':'main'},root,owner='Garrettc123',protocol='https')['status'],'NON_DEFAULT_BRANCH_SKIPPED')

    def test_real_git_clone_fast_forward_dirty_preservation(self):
        """Exercise actual Git operations against a disposable local bare remote."""
        import subprocess
        def git(*args, cwd=None):
            proc = subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True)
            if proc.returncode:
                raise AssertionError(f"git failure: {args}: {proc.stderr}")
            return proc.stdout.strip()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bare, seed, mirror = root/'origin.git', root/'seed', root/'mirror'
            git('init','--bare','--initial-branch=main',str(bare))
            git('clone','--quiet',str(bare),str(seed))
            git('config','user.email','test@example.invalid',cwd=seed)
            git('config','user.name','Fleet Test',cwd=seed)
            (seed/'README.md').write_text('original\n')
            git('add','README.md',cwd=seed)
            git('commit','--quiet','-m','base',cwd=seed)
            git('push','-u','origin','main',cwd=seed)
            repo={'name':'app','default_branch':'main'}
            with patch.object(fs,'clone_url',return_value=str(bare)), patch.object(fs,'origin_matches',return_value=True):
                first=fs.sync_one(repo,mirror,owner='Garrettc123',protocol='https')
                self.assertEqual(first['status'],'CLONED')
                (seed/'README.md').write_text('advanced\n')
                git('commit','--all','--quiet','-m','update',cwd=seed)
                git('push','origin','main',cwd=seed)
                git('checkout','-b','unrelated-branch',cwd=seed)
                git('push','origin','unrelated-branch',cwd=seed)
                git('checkout','main',cwd=seed)
                advanced=fs.sync_one(repo,mirror,owner='Garrettc123',protocol='https')
                self.assertEqual(advanced['status'],'UPDATED')
                self.assertEqual((mirror/'app'/'README.md').read_text(),'advanced\n')
                self.assertNotEqual(subprocess.run(['git', 'show-ref', '--verify', '--quiet', 'refs/remotes/origin/unrelated-branch'], cwd=mirror/'app').returncode, 0)
                (mirror/'app'/'draft.txt').write_text('do not overwrite')
                ignored=fs.sync_one(repo,mirror,owner='Garrettc123',protocol='https')
                self.assertEqual(ignored['status'],'DIRTY_SKIPPED')
                self.assertEqual((mirror/'app'/'draft.txt').read_text(),'do not overwrite')

    def test_digested_report_without_secret(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            path,r=fs.write_report(root,'Garrettc123',[{'repo':'app','status':'UP_TO_DATE','head_sha':'a'*40}],scope='authenticated')
            import hashlib,json
            saved=json.loads(path.read_text())
            digest=saved.pop('report_sha256')
            self.assertEqual(hashlib.sha256(json.dumps(saved,sort_keys=True,separators=(',',':')).encode()).hexdigest(),digest)
            self.assertEqual(path.stat().st_mode & 0o777,0o600)

    def test_path_symlink_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'link';p.symlink_to(Path(d))
            with self.assertRaisesRegex(RuntimeError,'symlink'):
                fs.safe_root(p)

    def test_symlinked_parent_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'actual').mkdir()
            (root / 'alias').symlink_to(root / 'actual', target_is_directory=True)
            with self.assertRaisesRegex(RuntimeError, 'symlink'):
                fs.safe_root(root / 'alias' / 'repos')
            self.assertFalse((root / 'actual' / 'repos').exists())

    def test_git_branch_ref_validation(self):
        import subprocess
        for name in ['main:other', 'main..bad', 'invalid name']:
            self.assertNotEqual(subprocess.run(['git', 'check-ref-format', '--branch', name], capture_output=True).returncode, 0)

if __name__ == '__main__': unittest.main()