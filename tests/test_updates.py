"""Offline tests for the public, user-initiated GitHub update path."""
import hashlib
import io
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
import sys
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import updates as u


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.payload = b"example update"
        self.release = u.Release("10.0.0", len(self.payload), hashlib.sha256(self.payload).hexdigest())
        self.asset = dict(name=u.ASSET, state="uploaded", browser_download_url=self.release.url,
                          digest="sha256:" + self.release.sha256, size=self.release.size)
        self.data = dict(tag_name="v10.0.0", draft=False, prerelease=False, assets=[self.asset])
        version = patch.object(u, "VERSION", "2.0.0")
        version.start()
        self.addCleanup(version.stop)

    def test_install_preflight_needs_tls_but_not_network(self):
        with patch.object(u, "_open", side_effect=OSError("offline")):
            self.assertEqual(u.preflight(["2.0.0"]), 0)
            self.assertEqual(u.preflight(["2.0.0", "--github"]), 2)
            self.assertEqual(u.preflight(["2.0.1"]), 1)
        with patch.object(u.ssl, "create_default_context", side_effect=FileNotFoundError()):
            self.assertEqual(u.preflight(["2.0.0"]), 2)

    def test_stable_updates_only(self):
        self.assertEqual(u.parse_release(self.data), self.release)
        for tag in ("v1.9.99", "v2.0.0"):
            self.assertIsNone(u.parse_release(dict(self.data, tag_name=tag)))
        for tag in ("v2.0", "v02.0.1", "v3.0.0-beta", "v3.0.0/path", "3.0.0", "v3.0.0\n"):
            with self.assertRaises(u.UpdateError):
                u.parse_release(dict(self.data, tag_name=tag))
        for key in ("draft", "prerelease"):
            with self.assertRaises(u.UpdateError):
                u.parse_release(dict(self.data, **{key: True}))

    def test_reject_spoofed_or_incomplete_assets(self):
        for change in (dict(digest=None), dict(size=True), dict(size=u.MAX_SIZE + 1),
                       dict(name="other.exe"), dict(state="open"), dict(digest="sha256:bad"),
                       dict(browser_download_url=self.release.url + "?other=1")):
            with self.assertRaises(u.UpdateError):
                u.parse_release(dict(self.data, assets=[dict(self.asset, **change)]))
        with self.assertRaises(u.UpdateError):
            u.parse_release(dict(self.data, assets=[self.asset] * 2))

    def test_redirects(self):
        u._validate_url("https://release-assets.githubusercontent.com/a?q=value")
        for url in ("http://github.com/r", "https://github.com.invalid/a", "file:///local",
                    "https://user@github.com/r", "https://github.com:443/r"):
            with self.assertRaises(u.UpdateError):
                u._validate_url(url)
        with self.assertRaises(u.UpdateError):
            u._validate_url(self.release.url, metadata=True)

    def test_reject_partial_large_or_modified_download(self):
        for data in (self.payload[:-1], self.payload + b"!", b"A" * self.release.size):
            with patch.object(u, "_open", return_value=io.BytesIO(data)), self.assertRaises(u.UpdateError):
                u.download(self.release, self.root)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_expired_download(self):
        with patch.object(u, "_open", return_value=io.BytesIO(self.payload)), \
                patch.object(u.time, "monotonic", side_effect=[0, 181]), self.assertRaises(u.UpdateError):
            u.download(self.release, self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_verify_twice(self):
        with patch.object(u, "_open", return_value=io.BytesIO(self.payload)):
            staged = u.download(self.release, self.root)
        self.assertTrue(u._verified(staged, self.release))
        staged.write_bytes(b"X" * self.release.size)
        self.assertFalse(u._verified(staged, self.release))

    def pair(self, filename="小工具.exe"):
        current, staged = self.root / filename, self.root / ".cw-sample.exe"
        current.write_bytes(b"previous")
        staged.write_bytes(self.payload)
        return current, staged

    def test_install_and_keep_old_file(self):
        current, staged = self.pair()
        launch = Mock()
        launch.return_value.wait.side_effect = subprocess.TimeoutExpired("new app", 5)
        launch.return_value.poll.return_value = None
        backup = u._swap(current, staged, launch)
        launch.return_value.wait.assert_called_once_with(timeout=u.STARTUP_GRACE_SECONDS)
        self.assertEqual(current.read_bytes(), self.payload)
        self.assertEqual(backup.read_bytes(), b"previous")
        launch.assert_called_once_with(current)

    def test_rollback_when_launch_fails(self):
        current, staged = self.pair()
        with self.assertRaises(OSError):
            u._swap(current, staged, Mock(side_effect=OSError()))
        self.assertEqual(current.read_bytes(), b"previous")

    def test_rollback_when_process_exits_during_startup(self):
        # A clean exit is still a failed launch of this long-running GUI.
        def launch(path):
            process = subprocess.Popen([sys.executable, "-I", "-S", str(path)],
                                       stdin=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.addCleanup(process.wait, timeout=10)
            return process

        for code in (0, 7):
            with self.subTest(code=code):
                current, staged = self.pair(f"小工具-{code}.exe")
                staged.write_text(f"raise SystemExit({code})\n", encoding="utf-8")
                with self.assertRaisesRegex(u.UpdateError, f"exit code {code}"):
                    u._swap(current, staged, launch)
                self.assertEqual(current.read_bytes(), b"previous")
                self.assertFalse(current.with_suffix(".v2.0.0.bak").exists())

    def test_exit_at_observation_boundary_is_failure(self):
        current, staged = self.pair()
        launch = Mock()
        launch.return_value.wait.side_effect = subprocess.TimeoutExpired("new app", 5)
        launch.return_value.poll.return_value = 0
        with self.assertRaises(u.UpdateError):
            u._swap(current, staged, launch)
        self.assertEqual(current.read_bytes(), b"previous")

    def test_rollback_retries_transient_windows_lock(self):
        current, staged = self.pair()
        launch = Mock()
        launch.return_value.wait.return_value = 1
        replace = u.os.replace
        attempts = []

        def briefly_locked(source, target):
            attempts.append(target)
            if len(attempts) == 1:
                raise PermissionError("busy")
            replace(source, target)

        with patch.object(u.os, "replace", briefly_locked), patch.object(u.time, "sleep"), \
                self.assertRaises(u.UpdateError):
            u._swap(current, staged, launch)
        self.assertEqual(attempts, [current, current])
        self.assertEqual(current.read_bytes(), b"previous")
        launch.assert_called_once_with(current)

    def test_persistent_lock_preserves_backup(self):
        current, staged = self.pair()
        with patch.object(u.os, "replace", side_effect=PermissionError("busy")), \
                patch.object(u.time, "sleep"), self.assertRaises(PermissionError):
            u._swap(current, staged, Mock(side_effect=OSError("cannot launch")))
        self.assertEqual(current.with_suffix(".v2.0.0.bak").read_bytes(), b"previous")

    def test_rollback_does_not_overwrite_a_different_file(self):
        current, staged = self.pair()

        def conflicting_launch(path):
            path.rename(staged)
            path.write_bytes(b"other")
            raise OSError("external replacement")

        with self.assertRaises(u.UpdateError):
            u._swap(current, staged, conflicting_launch)
        self.assertEqual(current.read_bytes(), b"other")
        self.assertEqual(current.with_suffix(".v2.0.0.bak").read_bytes(), b"previous")

    def test_target_collision_during_rename_leaves_both_files_intact(self):
        current, staged = self.pair()
        rename = Path.rename
        launch = Mock()

        def competing_rename(source, target):
            if source == staged:
                current.write_bytes(b"other")
                raise FileExistsError("occupied")
            return rename(source, target)

        with patch.object(Path, "rename", competing_rename), self.assertRaises(u.UpdateError):
            u._swap(current, staged, launch)
        self.assertEqual(current.read_bytes(), b"other")
        self.assertEqual(current.with_suffix(".v2.0.0.bak").read_bytes(), b"previous")
        launch.assert_not_called()

    def test_preserve_user_backup(self):
        current, staged = self.pair()
        backup = current.with_suffix(".v2.0.0.bak")
        backup.write_bytes(b"other")
        with self.assertRaises(u.UpdateError):
            u._swap(current, staged, Mock())
        self.assertEqual(current.read_bytes(), b"previous")
        self.assertEqual(backup.read_bytes(), b"other")

    @unittest.skipUnless(sys.platform == "win32", "Windows preflight")
    def test_change_after_preflight_blocks_install(self):
        current, staged = self.pair()
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(current)), \
                patch.object(u.subprocess, "run", side_effect=lambda *a, **k: staged.write_bytes(b"changed")), \
                patch.object(u.subprocess, "Popen") as launch, self.assertRaises(u.UpdateError):
            u.install(self.release, staged)
        launch.assert_not_called()
        self.assertEqual(current.read_bytes(), b"previous")


if __name__ == "__main__":
    unittest.main()
