import unittest
import subprocess
import os
import sys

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

if __name__ == '__main__':
    unittest.main()
