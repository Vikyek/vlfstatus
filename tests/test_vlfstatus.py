import unittest
import subprocess
import os
import sys
import json
import tempfile
from unittest import mock

# Ensure the parent directory is in python path so we can import fetch_quota
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import fetch_quota

class TestVlfstatus(unittest.TestCase):
    
    def test_bash_syntax(self):
        """Verify that vlfstatus script has valid bash syntax."""
        script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../vlfstatus'))
        result = subprocess.run(['bash', '-n', script_path], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, f"Bash syntax check failed: {result.stderr}")
        
    def test_install_script_syntax(self):
        """Verify that install.sh script has valid bash syntax."""
        script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../install.sh'))
        if os.path.exists(script_path):
            result = subprocess.run(['bash', '-n', script_path], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, f"Install script syntax check failed: {result.stderr}")

    def test_help_flags(self):
        """Verify -h and --help print usage and exit cleanly without starting the bar loop."""
        script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../vlfstatus'))
        outputs = []
        for flag in ('-h', '--help'):
            result = subprocess.run(
                [script_path, flag],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(result.returncode, 0, f"{flag} exited with {result.returncode}: {result.stderr}")
            self.assertIn('Usage: vlfstatus [OPTIONS]', result.stdout)
            self.assertIn('-h, --help', result.stdout)
            self.assertNotIn('"version": 1', result.stdout)
            self.assertEqual(result.stderr, '')
            outputs.append(result.stdout)
        self.assertEqual(outputs[0], outputs[1])

    def test_unknown_option(self):
        """Verify unknown options exit non-zero with an error instead of starting the bar loop."""
        script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../vlfstatus'))
        result = subprocess.run(
            [script_path, '--invalid-option'],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn('Unknown option: --invalid-option', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_cluster_indicators_configured(self):
        """Verify cluster and pause indicators are properly defined with expected colors and glyphs."""
        script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../vlfstatus'))
        with open(script_path, 'r', encoding='utf-8') as f:
            content = f.read()
        self.assertIn('/run/icecc-thermal-paused', content)
        self.assertIn("<span color='#FF5555'>󰈸</span>", content)
        self.assertIn('/run/mkvpkg-manual-paused', content)
        self.assertIn("<span color='#FFAA00'>󰏤</span>", content)
        self.assertIn('mkvpkg-tray.lock', content)
        self.assertIn("<span color='#50FA7B'>󰑮</span>", content)

    def test_fetch_quota_definitions(self):
        """Verify core functions are defined in fetch_quota."""
        self.assertTrue(hasattr(fetch_quota, 'get_client_secret'))
        self.assertTrue(hasattr(fetch_quota, 'get_client_id'))
        self.assertTrue(hasattr(fetch_quota, 'fetch_quota_from_agy_cli'))
        self.assertTrue(hasattr(fetch_quota, 'fetch_quota_from_cpa_pool'))
        self.assertTrue(hasattr(fetch_quota, 'get_cpa_pool_accounts'))
        self.assertTrue(hasattr(fetch_quota, 'refresh_token'))

    def test_fetch_quota_once_flag(self):
        """Verify fetch_quota.py --help and --once flags work cleanly."""
        script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../fetch_quota.py'))
        res = subprocess.run([sys.executable, script_path, '--help'], capture_output=True, text=True, timeout=5)
        self.assertEqual(res.returncode, 0)
        self.assertIn('--once', res.stdout)

    def test_pooled_quota_display_mode(self):
        """Verify vlfstatus script uses single unified quota summary icon (󱚝) in pooled mode."""
        script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../vlfstatus'))
        with open(script_path, 'r', encoding='utf-8') as f:
            content = f.read()
        self.assertIn('󱚝', content)
        self.assertIn('POOL_RESET', content)

    def test_compute_pool_summary_bounding(self):
        """Verify compute_pool_summary calculates average correctly and bounds to [0, 100]."""
        mock_results = [
            {"gemini_5h": "152%", "claude_5h": "152%"},
            {"gemini_5h": "152%", "claude_5h": "152%"},
            {"gemini_5h": "152%", "claude_5h": "152%"},
            {"gemini_5h": "152%", "claude_5h": "152%"},
            {"gemini_5h": "152%", "claude_5h": "152%"}
        ]
        summary = fetch_quota.compute_pool_summary(mock_results)
        self.assertEqual(summary['summary']['pool_pct'], 100.0)

    def test_compute_pool_summary_gain(self):
        """Verify compute_pool_summary calculates pool_gain_pct correctly."""
        now = int(sys.modules['time'].time()) if 'time' in sys.modules else 1000000
        mock_results = [
            {"gemini_5h": "50%", "gemini_5h_reset_epoch": now + 3600, "claude_5h": "80%", "claude_5h_reset_epoch": now + 3600},
            {"gemini_5h": "70%", "gemini_5h_reset_epoch": now + 7200, "claude_5h": "90%", "claude_5h_reset_epoch": now + 7200}
        ]
        summary = fetch_quota.compute_pool_summary(mock_results)
        self.assertIn('pool_gain_pct', summary['summary'])
        self.assertIn('pool_gain_display', summary['summary'])
        self.assertEqual(summary['summary']['pool_reset_epoch'], now + 3600)
        # Earliest reset epoch is now + 3600. Buckets resetting at now + 3600 are:
        # bucket 1 gemini: gain = 50 (reset now+3600)
        # bucket 1 claude: gain = 20 (reset now+3600)
        # total gain = 70 across 4 total buckets -> 70 / 4 = 17.5%
        self.assertEqual(summary['summary']['pool_gain_pct'], 17.5)

    def test_run_fetch_cycle_skips_cpa_pool_when_ecpa_stopped(self):
        """Verify run_fetch_cycle skips CPA pool and avoids pooled metrics when ecpa is not running."""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "agy_quota.json")
            with open(out_path, "w") as f:
                json.dump({
                    "source": "cpa_pool",
                    "accounts": [{"email": "a@example.com"}, {"email": "b@example.com"}],
                    "summary": {"pool_pct": 50.0, "pool_display": "50.0% (50k)"},
                    "last_updated_epoch": 1000,
                }, f)

            with mock.patch.object(fetch_quota, "is_ecpa_running", return_value=False), \
                 mock.patch.object(fetch_quota, "fetch_quota_from_cpa_pool") as mock_cpa, \
                 mock.patch.object(fetch_quota, "fetch_quota_from_agy_cli", return_value={
                     "gemini_5h": "40%",
                     "gemini_5h_reset_epoch": 0,
                     "gemini_weekly": "40%",
                     "gemini_weekly_reset_epoch": 0,
                     "claude_5h": "0%",
                     "claude_5h_reset_epoch": 0,
                     "claude_weekly": "0%",
                     "claude_weekly_reset_epoch": 0,
                 }):
                res = fetch_quota.run_fetch_cycle(out_path)

            mock_cpa.assert_not_called()
            self.assertEqual(res["source"], "agy_cli")
            self.assertNotIn("pool_pct", res["summary"])
            self.assertNotIn("pool_display", res["summary"])

    def test_run_fetch_cycle_clears_stale_pool_cache_when_ecpa_stopped(self):
        """Verify stale CPA pool cache is removed instead of refreshed when ecpa is stopped and agy CLI fails."""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "agy_quota.json")
            with open(out_path, "w") as f:
                json.dump({
                    "source": "cpa_pool",
                    "accounts": [{"email": "a@example.com"}],
                    "summary": {"pool_pct": 75.0, "pool_display": "75.0% (75k)"},
                    "last_updated_epoch": 1000,
                }, f)

            with mock.patch.object(fetch_quota, "is_ecpa_running", return_value=False), \
                 mock.patch.object(fetch_quota, "fetch_quota_from_cpa_pool") as mock_cpa, \
                 mock.patch.object(fetch_quota, "fetch_quota_from_agy_cli", return_value=None):
                res = fetch_quota.run_fetch_cycle(out_path)

            mock_cpa.assert_not_called()
            self.assertIsNone(res)
            self.assertFalse(os.path.exists(out_path))

    def test_run_fetch_cycle_uses_cpa_pool_when_ecpa_running(self):
        """Verify run_fetch_cycle fetches CPA pool when ecpa is running."""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "agy_quota.json")
            cpa_payload = {
                "source": "cpa_pool",
                "accounts": [{"email": "a@example.com", "gemini_5h": "80%", "claude_5h": "80%"}],
                "summary": {"pool_pct": 80.0, "pool_display": "80.0% (80k)", "pool_reset_epoch": 0},
                "last_updated_epoch": 1000,
            }
            with mock.patch.object(fetch_quota, "is_ecpa_running", return_value=True), \
                 mock.patch.object(fetch_quota, "fetch_quota_from_cpa_pool", return_value=cpa_payload) as mock_cpa:
                res = fetch_quota.run_fetch_cycle(out_path)

            mock_cpa.assert_called_once()
            self.assertEqual(res["source"], "cpa_pool")
            self.assertEqual(res["summary"]["pool_pct"], 80.0)

    def test_vlfstatus_hides_pooled_quota_when_ecpa_not_running(self):
        """Verify vlfstatus omits pooled quota from bar output when ecpa is not running and shows it when running."""
        script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../vlfstatus'))
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_home = os.path.join(tmpdir, "home")
            fake_bin = os.path.join(tmpdir, "bin")
            os.makedirs(os.path.join(fake_home, ".cache"), exist_ok=True)
            os.makedirs(fake_bin, exist_ok=True)

            # Stub agy, python3 (no-op for fetch_quota background launch), pactl, and controllable pgrep
            for name, body in {
                "agy": "#!/bin/sh\nexit 0\n",
                "python3": "#!/bin/sh\nexit 0\n",
                "pactl": "#!/bin/sh\nexit 1\n",
                "pgrep": (
                    "#!/bin/sh\n"
                    "if [ \"${FAKE_ECPA_RUNNING:-0}\" = \"1\" ] && "
                    "{ [ \"$2\" = \"EasyCLIProxyAPI\" ] || [ \"$2\" = \"cli-proxy-api\" ]; }; then\n"
                    "  exit 0\n"
                    "fi\n"
                    "exit 1\n"
                ),
            }.items():
                p = os.path.join(fake_bin, name)
                with open(p, "w") as f:
                    f.write(body)
                os.chmod(p, 0o755)

            with open(os.path.join(fake_home, ".cache", "agy_quota.json"), "w") as f:
                json.dump({
                    "source": "cpa_pool",
                    "accounts": [{"gemini_5h": "80%", "gemini_weekly": "80%", "claude_5h": "80%", "claude_weekly": "80%"}],
                    "summary": {
                        "pool_pct": 80.0,
                        "pool_display": "80.0% (80k)",
                        "pool_reset_epoch": 0,
                        "pool_gain_display": "+0.0%",
                    },
                    "last_updated_epoch": 9999999999,
                }, f)

            base_env = os.environ.copy()
            base_env["HOME"] = fake_home
            base_env["PATH"] = f"{fake_bin}:/usr/bin:/bin"

            def run_one_tick(ecpa_val):
                env = base_env.copy()
                env["FAKE_ECPA_RUNNING"] = ecpa_val
                with subprocess.Popen(
                    [script_path],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                ) as proc:
                    try:
                        lines = []
                        for _ in range(4):
                            line = proc.stdout.readline()
                            if not line:
                                break
                            lines.append(line)
                        return "".join(lines)
                    finally:
                        proc.terminate()
                        proc.wait(timeout=3)

            out_stopped = run_one_tick("0")
            self.assertIn("full_text", out_stopped)
            self.assertNotIn("󱚝", out_stopped)
            self.assertNotIn("80.0% (80k)", out_stopped)

            out_running = run_one_tick("1")
            self.assertIn("󱚝", out_running)
            self.assertIn("80.0% (80k)", out_running)

    def test_is_ecpa_running_checks_proc_comm(self):
        """Verify is_ecpa_running inspects /proc/<pid>/comm for ecpa process names."""
        with tempfile.TemporaryDirectory() as fake_proc:
            pid_dir = os.path.join(fake_proc, "12345")
            os.makedirs(pid_dir)
            with open(os.path.join(pid_dir, "comm"), "w") as f:
                f.write("bash\n")

            orig_scandir = os.scandir
            with mock.patch("fetch_quota.os.scandir", side_effect=lambda p: orig_scandir(fake_proc) if p == "/proc" else orig_scandir(p)):
                self.assertFalse(fetch_quota.is_ecpa_running())

            with open(os.path.join(pid_dir, "comm"), "w") as f:
                f.write("EasyCLIProxyAPI\n")
            with mock.patch("fetch_quota.os.scandir", side_effect=lambda p: orig_scandir(fake_proc) if p == "/proc" else orig_scandir(p)):
                self.assertTrue(fetch_quota.is_ecpa_running())

if __name__ == '__main__':
    unittest.main()
