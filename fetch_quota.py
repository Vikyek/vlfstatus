import json
import urllib.request
import urllib.parse
import urllib.error
import time
import os
import sys
import glob
import tempfile
import hashlib
import subprocess
import shutil
from datetime import datetime

# Styling setup respecting NO_COLOR
if not os.environ.get("NO_COLOR") and sys.stdout.isatty():
    C_INFO = '\033[1;34m'
    C_SUCCESS = '\033[1;32m'
    C_ERROR = '\033[1;31m'
    C_BOLD = '\033[1m'
    C_DIM = '\033[2m'
    C_RESET = '\033[0m'
    C_CLEAR = '\033[K'
else:
    C_INFO = ''
    C_SUCCESS = ''
    C_ERROR = ''
    C_BOLD = ''
    C_DIM = ''
    C_RESET = ''
    C_CLEAR = ''

if not os.environ.get("NO_COLOR") and sys.stderr.isatty():
    C_ERROR_ERR = '\033[1;31m'
    C_SUCCESS_ERR = '\033[1;32m'
    C_BOLD_ERR = '\033[1m'
    C_DIM_ERR = '\033[2m'
    C_RESET_ERR = '\033[0m'
    C_CLEAR_ERR = '\033[K'
else:
    C_ERROR_ERR = ''
    C_SUCCESS_ERR = ''
    C_BOLD_ERR = ''
    C_DIM_ERR = ''
    C_RESET_ERR = ''
    C_CLEAR_ERR = ''

# SECURITY: Prevent leaking stack traces when dependencies are missing.
try:
    import secretstorage
except ImportError:
    secretstorage = None

# Fallback official Antigravity OAuth client credentials
DEFAULT_GOOGLE_CLIENT_ID = "1071006060591-tmhssin2h21lcre235vtolojh4g403ep.apps.googleusercontent.com"
DEFAULT_GOOGLE_CLIENT_SECRET = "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"

def get_credential(key_name):
    val = os.environ.get(key_name)
    if val:
        return val
    
    env_paths = [
        os.path.expanduser("~/.gemini/config/.vault_credentials.env"),
        os.path.expanduser("~/.config/vlfstatus/credentials.env")
    ]
    for env_path in env_paths:
        if os.path.exists(env_path):
            # SECURITY: Enforce strict file permissions on credential files
            try:
                st = os.stat(env_path)
                if st.st_mode & 0o077:
                    print(file=sys.stderr)
                    print(f"  {C_ERROR_ERR}✖ ERROR:{C_RESET_ERR} Insecure permissions on {C_BOLD_ERR}{env_path}{C_RESET_ERR}", file=sys.stderr)
                    print(f"    {C_DIM_ERR}↳ File must not be readable by group/others. Run 'chmod 600 {env_path}'{C_RESET_ERR}", file=sys.stderr)
                    print(file=sys.stderr)
                    continue
            except Exception:
                pass

            try:
                with open(env_path, "r") as f:
                    for line in f:
                        line = line.strip()
                        if line.startswith(f"{key_name}="):
                            found_val = line.split("=", 1)[1].strip("\"'")
                            if found_val:
                                return found_val
            except Exception:
                pass
    return None

def get_client_secret():
    return get_credential("GOOGLE_CLIENT_SECRET") or DEFAULT_GOOGLE_CLIENT_SECRET

def get_client_id():
    return get_credential("GOOGLE_CLIENT_ID") or DEFAULT_GOOGLE_CLIENT_ID

def refresh_token(ref_token):
    url = "https://oauth2.googleapis.com/token"
    client_id = get_client_id()
    if not client_id:
        raise ValueError("Missing GOOGLE_CLIENT_ID in environment or vault credentials")

    client_secret = get_client_secret()
    if not client_secret:
        raise ValueError("Missing GOOGLE_CLIENT_SECRET in environment or vault credentials")

    data = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": ref_token,
        "grant_type": "refresh_token"
    }).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        res = json.loads(resp.read().decode("utf-8"))
        return res["access_token"], int(res.get("expires_in", 3600))

def load_cached_token(cache_path):
    if not os.path.exists(cache_path):
        return None, 0
    try:
        with open(cache_path, "r") as f:
            data = json.load(f)
            expiry = data.get("expiry_seconds", 0)
            if expiry > time.time() + 60:
                return data.get("access_token"), expiry
    except Exception:
        pass
    return None, 0

def save_cached_token(cache_path, token, expires_in):
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        data = {
            "access_token": token,
            "expiry_seconds": int(time.time() + expires_in)
        }
        with open(os.open(cache_path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600), "w") as f:
            json.dump(data, f)
    except Exception:
        pass

def fetch_quota_summary(token, project_id=None):
    url = "https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary"
    data = json.dumps({"project": project_id}).encode("utf-8") if project_id else b"{}"
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "antigravity"
        },
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 403 and not project_id:
            return fetch_quota_summary(token, project_id="aicode-consumers")
        raise

def is_ecpa_running():
    """Return True if EasyCLIProxyAPI (ecpa) or cli-proxy-api is currently running."""
    target_comms = {"EasyCLIProxyAPI", "cli-proxy-api", "ecpa"}
    try:
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            comm_path = os.path.join(entry.path, "comm")
            try:
                with open(comm_path, "r", encoding="utf-8", errors="ignore") as f:
                    if f.read().strip() in target_comms:
                        return True
            except OSError:
                continue
    except OSError:
        pass
    return False

def get_cpa_pool_accounts():
    """
    Discovers all CPA pool accounts from:
    1. Local EasyCLIProxyAPI oauth store (~/.local/share/easycliproxyapi/oauth/antigravity-*.json)
    2. Linux Secret Service (freedesktop keyring service=gemini, username=antigravity)
    3. OpenCode antigravity-accounts.json (~/.config/opencode/antigravity-accounts.json)
    """
    items = []
    seen_tokens = set()
    seen_emails = set()

    # 1. EasyCLIProxyAPI OAuth store
    cpa_oauth_dirs = [
        os.path.expanduser("~/.local/share/easycliproxyapi/oauth"),
        os.path.expanduser("~/.local/share/easycliproxyapi/oauth/oauth")
    ]
    for oauth_dir in cpa_oauth_dirs:
        if not os.path.exists(oauth_dir):
            continue
        for fpath in glob.glob(os.path.join(oauth_dir, "antigravity-*.json")):
            try:
                with open(fpath, "r") as f:
                    data = json.load(f)
                if data.get("disabled") is True:
                    continue
                ref_token = data.get("refresh_token")
                email = data.get("email")
                pid = data.get("project_id", "aicode-consumers")
                if ref_token and ref_token not in seen_tokens:
                    seen_tokens.add(ref_token)
                    if email:
                        seen_emails.add(email)
                    items.append({
                        "refreshToken": ref_token,
                        "email": email,
                        "projectId": pid,
                        "source": "cpa_oauth"
                    })
            except Exception:
                pass

    # 2. Linux Secret Service
    if secretstorage:
        try:
            connection = secretstorage.dbus_init()
            for collection in secretstorage.get_all_collections(connection):
                for item in collection.get_all_items():
                    attrs = item.get_attributes()
                    if attrs.get('service') == 'gemini' and attrs.get('username') == 'antigravity':
                        try:
                            secret_data = json.loads(item.get_secret().decode('utf-8', errors='ignore'))
                            rf = secret_data.get("token", {}).get("refresh_token") or secret_data.get("refresh_token")
                            em = secret_data.get("id_token_email") or secret_data.get("email")
                            pid = secret_data.get("projectId") or secret_data.get("project_id") or "aicode-consumers"
                            if rf and rf not in seen_tokens:
                                if em and em in seen_emails:
                                    continue
                                seen_tokens.add(rf)
                                if em:
                                    seen_emails.add(em)
                                items.append({
                                    "refreshToken": rf,
                                    "email": em,
                                    "projectId": pid,
                                    "source": "secret_service"
                                })
                        except Exception:
                            pass
        except Exception:
            pass

    # 3. OpenCode antigravity-accounts.json
    opencode_path = os.path.expanduser("~/.config/opencode/antigravity-accounts.json")
    if os.path.exists(opencode_path):
        try:
            with open(opencode_path, "r") as f:
                data = json.load(f)
            for acc in data.get("accounts", []):
                rf = acc.get("refreshToken")
                em = acc.get("email")
                pid = acc.get("projectId", "aicode-consumers")
                if rf and rf not in seen_tokens:
                    if em and em in seen_emails:
                        continue
                    seen_tokens.add(rf)
                    if em:
                        seen_emails.add(em)
                    items.append({
                        "refreshToken": rf,
                        "email": em,
                        "projectId": pid,
                        "source": "opencode"
                    })
        except Exception:
            pass

    return items

def fetch_quota_from_cpa_pool():
    cache_dir = os.path.expanduser("~/.cache/token-conso")
    accounts = get_cpa_pool_accounts()
    if not accounts:
        return None

    results = []
    for acc in accounts:
        ref_token = acc["refreshToken"]
        pid = acc.get("projectId")
        email = acc.get("email")

        token_hash = hashlib.sha256(ref_token.encode("utf-8")).hexdigest()[:16]
        cache_path = os.path.join(cache_dir, f"antigravity-auth-{token_hash}.json")

        token = None
        try:
            token, expiry = load_cached_token(cache_path)
            if not token:
                token, expires_in = refresh_token(ref_token)
                save_cached_token(cache_path, token, expires_in)

            summary = fetch_quota_summary(token, project_id=pid)
            acc_output = {"email": email} if email else {}

            for group in summary.get("groups", []):
                disp_name = group.get("name") or group.get("displayName") or ""
                prefix = "gemini" if "Gemini" in disp_name else "claude"
                for bucket in group.get("buckets", []):
                    window = bucket.get("window", "")
                    suffix = "5h" if window == "5h" else "weekly"
                    rem_frac = bucket.get("remainingFraction", bucket.get("remaining_fraction", 0.0))
                    rem_pct = round(rem_frac * 100, 1)

                    reset_time = bucket.get("resetTime", bucket.get("reset_time", ""))
                    reset_epoch = 0
                    if reset_time:
                        try:
                            rt = datetime.fromisoformat(reset_time.replace("Z", "+00:00"))
                            reset_epoch = int(rt.timestamp())
                        except Exception:
                            pass

                    acc_output[f"{prefix}_{suffix}"] = f"{rem_pct}%"
                    acc_output[f"{prefix}_{suffix}_reset_epoch"] = reset_epoch

            for prefix in ("gemini", "claude"):
                if f"{prefix}_5h" not in acc_output and f"{prefix}_weekly" in acc_output:
                    acc_output[f"{prefix}_5h"] = acc_output[f"{prefix}_weekly"]
                    acc_output[f"{prefix}_5h_reset_epoch"] = acc_output.get(f"{prefix}_weekly_reset_epoch", 0)
                if f"{prefix}_weekly" not in acc_output and f"{prefix}_5h" in acc_output:
                    acc_output[f"{prefix}_weekly"] = acc_output[f"{prefix}_5h"]
                    acc_output[f"{prefix}_weekly_reset_epoch"] = acc_output.get(f"{prefix}_5h_reset_epoch", 0)
                if f"{prefix}_5h" not in acc_output:
                    acc_output[f"{prefix}_5h"] = "0%"
                    acc_output[f"{prefix}_5h_reset_epoch"] = 0
                if f"{prefix}_weekly" not in acc_output:
                    acc_output[f"{prefix}_weekly"] = "0%"
                    acc_output[f"{prefix}_weekly_reset_epoch"] = 0

            results.append(acc_output)
        except Exception:
            # Continue processing remaining accounts if one fails
            pass

    if not results:
        return None

    return compute_pool_summary(results)

def format_tokens(n):
    if n >= 1_000_000:
        val = n / 1_000_000
        return f"{val:.1f}M".replace(".0", "")
    elif n >= 1_000:
        val = n / 1_000
        return f"{val:.1f}k".replace(".0", "")
    else:
        return str(int(n))

def get_quota_format():
    val = os.environ.get("VLFSTATUS_QUOTA_FORMAT") or os.environ.get("QUOTA_FORMAT")
    if val:
        return val.strip("\"' ")
    config_path = os.path.expanduser("~/.config/vlfstatus/config")
    if os.path.exists(config_path):
        try:
            with open(config_path, "r") as f:
                for line in f:
                    if line.startswith("QUOTA_FORMAT="):
                        return line.split("=", 1)[1].strip("\"' \n\r")
        except Exception:
            pass
    return "both"

def compute_pool_summary(results):
    if not results:
        return None

    quota_fmt = get_quota_format()
    # Compute summarical pool metrics
    count = len(results)
    
    # Standard limits for estimation if API doesn't provide them
    # Note: 5h limit is approx 100k, weekly limit is approx 1M
    STD_LIMITS = {"5h": 100_000, "weekly": 1_000_000}

    for a in results:
        for prefix in ("gemini", "claude"):
            for window in ("5h", "weekly"):
                key = f"{prefix}_{window}"
                if key in a:
                    rem_pct = float(a.get(key, "0%").rstrip("%"))
                    # If QUOTA_FORMAT is tokens, estimate tokens
                    if quota_fmt == "tokens":
                        limit = STD_LIMITS.get(window, 100_000)
                        a[f"{key}_tokens"] = format_tokens(int(rem_pct / 100 * limit))

    tot_g_5h = sum(float(a.get("gemini_5h", "0%").rstrip("%")) for a in results)
    tot_g_wk = sum(float(a.get("gemini_weekly", "0%").rstrip("%")) for a in results)
    tot_c_5h = sum(float(a.get("claude_5h", "0%").rstrip("%")) for a in results)
    tot_c_wk = sum(float(a.get("claude_weekly", "0%").rstrip("%")) for a in results)

    # Precise Token-Based Pool Aggregation
    CAPACITIES = {
        "gemini_5h": 100_000,
        "gemini_weekly": 1_000_000,
        "claude_5h": 100_000,
        "claude_weekly": 1_000_000
    }
    
    total_capacity = 0
    total_remaining = 0
    
    for a in results:
        keys_present = [k for k in CAPACITIES if k in a]
        if not keys_present:
            keys_present = [k for k in a if not k.endswith("_reset_epoch") and k != "email"]
        for key in keys_present:
            cap = CAPACITIES.get(key, 100_000)
            total_capacity += cap
            try:
                rem_pct = float(str(a.get(key, "0%")).rstrip("%"))
            except Exception:
                rem_pct = 0.0
            rem_tokens = int(rem_pct / 100 * cap)
            total_remaining += rem_tokens
            if quota_fmt == "tokens":
                a[f"{key}_tokens"] = format_tokens(rem_tokens)

    if total_capacity > 0:
        pool_avg_pct = round(max(0.0, min(100.0, (total_remaining / total_capacity) * 100.0)), 1)
    else:
        acc_pcts = []
        for a in results:
            vals = [float(str(v).rstrip("%")) for k, v in a.items() if not k.endswith("_reset_epoch") and k != "email"]
            if vals:
                acc_pcts.append(sum(vals) / len(vals))
        pool_avg_pct = round(max(0.0, min(100.0, sum(acc_pcts) / len(acc_pcts))), 1) if acc_pcts else 0.0
        total_remaining = int(pool_avg_pct / 100 * count * 100_000)

    pool_avg_tokens = format_tokens(total_remaining)
    pool_display_str = f"{pool_avg_pct}% ({pool_avg_tokens})"

    if quota_fmt == "tokens":
        pool_avg_str = pool_avg_tokens
    elif quota_fmt in ("both", "combined"):
        pool_avg_str = pool_display_str
    else:
        pool_avg_str = f"{pool_avg_pct}%"

    pool_display_str = pool_avg_str

    # Track recent token spend delta
    prev_tokens_path = os.path.expanduser("~/.cache/agy_quota_prev_tokens.txt")
    recent_spend = None
    try:
        prev_rem = None
        if os.path.exists(prev_tokens_path):
            with open(prev_tokens_path, "r") as pf:
                prev_rem = int(pf.read().strip())
        with open(prev_tokens_path, "w") as pf:
            pf.write(str(total_remaining))

        if prev_rem is not None and total_remaining < prev_rem:
            spent = prev_rem - total_remaining
            recent_spend = {
                "amount": f"-{format_tokens(spent)}",
                "model": "Hydrogen",
                "timestamp": int(time.time())
            }
        elif os.path.exists(os.path.expanduser("~/.cache/agy_quota.json")):
            with open(os.path.expanduser("~/.cache/agy_quota.json"), "r") as jf:
                old_j = json.load(jf)
                old_spend = old_j.get("summary", {}).get("recent_spend")
                if old_spend and int(time.time()) - old_spend.get("timestamp", 0) <= 5:
                    recent_spend = old_spend
    except Exception:
        pass

    now = int(time.time())
    min_pool_epoch = 99999999999
    all_buckets = []
    for a in results:
        for k in a:
            if k.endswith("_reset_epoch"):
                ep = a.get(k, 0)
                prefix_window = k[:-len("_reset_epoch")]
                pct_str = a.get(prefix_window, "0%")
                try:
                    pct = float(str(pct_str).rstrip("%"))
                except Exception:
                    pct = 0.0
                gain = max(0.0, 100.0 - pct)
                all_buckets.append({
                    "pct": pct,
                    "gain": gain,
                    "reset_epoch": ep
                })
                if ep and ep > now and ep < min_pool_epoch:
                    min_pool_epoch = ep
    if min_pool_epoch == 99999999999:
        min_pool_epoch = 0

    total_buckets = len(all_buckets)
    pool_gain_pct = 0.0
    if total_buckets > 0 and min_pool_epoch > 0:
        matching_gains = sum(
            b["gain"] for b in all_buckets 
            if b["reset_epoch"] > now and abs(b["reset_epoch"] - min_pool_epoch) <= 60
        )
        pool_gain_pct = round(matching_gains / total_buckets, 1)

    pool_gain_display = f"+{pool_gain_pct}%"

    summary_data = {
        "total_accounts": count,
        "active_gemini_accounts": sum(1 for a in results if float(a.get("gemini_5h", "0%").rstrip("%")) > 0 or float(a.get("gemini_weekly", "0%").rstrip("%")) > 0),
        "active_claude_accounts": sum(1 for a in results if float(a.get("claude_5h", "0%").rstrip("%")) > 0 or float(a.get("claude_weekly", "0%").rstrip("%")) > 0),
        "total_gemini_5h_pct": round(tot_g_5h, 1),
        "total_gemini_weekly_pct": round(tot_g_wk, 1),
        "total_claude_5h_pct": round(tot_c_5h, 1),
        "total_claude_weekly_pct": round(tot_c_wk, 1),
        "avg_gemini_5h_pct": round(tot_g_5h / count, 1) if count else 0.0,
        "avg_claude_5h_pct": round(tot_c_5h / count, 1) if count else 0.0,
        "pool_pct": pool_avg_pct,
        "pool_display": pool_display_str,
        "pool_reset_epoch": min_pool_epoch,
        "pool_gain_pct": pool_gain_pct,
        "pool_gain_display": pool_gain_display,
        "recent_spend": recent_spend,
    }

    return {
        "source": "cpa_pool",
        "accounts": results,
        "summary": summary_data,
        "last_updated_epoch": int(time.time())
    }

def fetch_quota_from_agy_cli():
    try:
        safe_env = os.environ.copy()
        trusted_paths = [os.path.expanduser("~/.local/bin"), "/usr/local/bin", "/usr/bin", "/bin"]
        safe_env["PATH"] = os.pathsep.join(trusted_paths)
        agy_path = shutil.which("agy", path=safe_env["PATH"])
        if not agy_path:
            return None
        res = subprocess.run(
            ["agy", "-p", "/quota", "--output-format", "json"],
            executable=agy_path,
            capture_output=True,
            text=True,
            timeout=45,
            env=safe_env
        )
        if res.returncode != 0 or not res.stdout.strip():
            return None

        data = json.loads(res.stdout)
        usage_data = data.get("command", {}).get("data", {})
        groups = usage_data.get("groups", [])
        if not groups:
            return None

        acc_output = {}
        for group in groups:
            disp_name = group.get("name", "")
            prefix = "gemini" if "Gemini" in disp_name else "claude"
            for bucket in group.get("buckets", []):
                window = bucket.get("window", "")
                suffix = "5h" if window == "5h" else "weekly"
                rem_frac = bucket.get("remaining_fraction", 0.0)
                rem_pct = round(rem_frac * 100, 1)

                reset_time = bucket.get("reset_time", "")
                reset_epoch = 0
                if reset_time:
                    try:
                        rt = datetime.fromisoformat(reset_time.replace("Z", "+00:00"))
                        reset_epoch = int(rt.timestamp())
                    except Exception:
                        pass

                acc_output[f"{prefix}_{suffix}"] = f"{rem_pct}%"
                acc_output[f"{prefix}_{suffix}_reset_epoch"] = reset_epoch

        for prefix in ("gemini", "claude"):
            if f"{prefix}_5h" not in acc_output and f"{prefix}_weekly" in acc_output:
                acc_output[f"{prefix}_5h"] = acc_output[f"{prefix}_weekly"]
                acc_output[f"{prefix}_5h_reset_epoch"] = acc_output.get(f"{prefix}_weekly_reset_epoch", 0)
            if f"{prefix}_weekly" not in acc_output and f"{prefix}_5h" in acc_output:
                acc_output[f"{prefix}_weekly"] = acc_output[f"{prefix}_5h"]
                acc_output[f"{prefix}_weekly_reset_epoch"] = acc_output.get(f"{prefix}_5h_reset_epoch", 0)
            if f"{prefix}_5h" not in acc_output:
                acc_output[f"{prefix}_5h"] = "0%"
                acc_output[f"{prefix}_5h_reset_epoch"] = 0
            if f"{prefix}_weekly" not in acc_output:
                acc_output[f"{prefix}_weekly"] = "0%"
                acc_output[f"{prefix}_weekly_reset_epoch"] = 0

        return acc_output
    except Exception:
        return None

def write_output_json(out_path, data):
    dir_name = os.path.dirname(out_path)
    os.makedirs(dir_name, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(dir=dir_name, text=True)
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f, indent=2)
        os.replace(temp_path, out_path)
    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)

def run_fetch_cycle(out_path):
    current_data = {}
    if os.path.exists(out_path):
        try:
            with open(out_path, "r") as f:
                current_data = json.load(f)
        except Exception:
            pass

    ecpa_running = is_ecpa_running()

    # 1. Primary: fetch multi-account quota from CPA pool (only when ecpa is running)
    if ecpa_running:
        pool_output = fetch_quota_from_cpa_pool()
        if pool_output and pool_output.get("accounts"):
            pool_output.setdefault("source", "cpa_pool")
            write_output_json(out_path, pool_output)
            return pool_output

    # 2. Fallback: fetch via native agy CLI
    acc_output = fetch_quota_from_agy_cli()
    if acc_output:
        g_val = float(acc_output.get("gemini_5h", "0%").rstrip("%"))
        c_val = float(acc_output.get("claude_5h", "0%").rstrip("%"))
        output = {
            "source": "agy_cli",
            "accounts": [acc_output],
            "summary": {
                "total_accounts": 1,
                "active_gemini_accounts": 1 if g_val > 0 else 0,
                "active_claude_accounts": 1 if c_val > 0 else 0,
                "total_gemini_5h_pct": g_val,
                "total_claude_5h_pct": c_val,
            },
            "last_updated_epoch": int(time.time())
        }
        if ecpa_running:
            pool_val = round((g_val + c_val) / 2, 1)
            pool_rst = max(acc_output.get("gemini_5h_reset_epoch", 0), acc_output.get("claude_5h_reset_epoch", 0))
            quota_fmt = get_quota_format()
            pool_tokens = format_tokens(int(pool_val / 100 * 100_000))
            if quota_fmt == "tokens":
                pool_display_str = pool_tokens
            elif quota_fmt in ("both", "combined"):
                pool_display_str = f"{pool_val}% ({pool_tokens})"
            else:
                pool_display_str = f"{pool_val}%"
            acc_output["pool_pct"] = pool_val
            acc_output["pool_reset_epoch"] = pool_rst
            acc_output["pool_display"] = pool_display_str
            output["summary"]["pool_pct"] = pool_val
            output["summary"]["pool_display"] = pool_display_str
            output["summary"]["pool_reset_epoch"] = pool_rst
        write_output_json(out_path, output)
        return output

    # 3. Fallback: preserve existing data alive if fetch temporarily failed,
    #    but clear stale CPA pool data when ecpa is not running.
    if current_data:
        is_pool_cache = (
            current_data.get("source") == "cpa_pool"
            or "pool_pct" in current_data.get("summary", {})
            or len(current_data.get("accounts", [])) > 1
        )
        if not ecpa_running and is_pool_cache:
            try:
                os.remove(out_path)
            except OSError:
                pass
            return None
        current_data["last_updated_epoch"] = int(time.time())
        write_output_json(out_path, current_data)
        return current_data

    return None

def main():
    out_path = os.path.expanduser("~/.cache/agy_quota.json")

    # Handle command-line options
    if "--help" in sys.argv or "-h" in sys.argv:
        print(f"Usage: {sys.argv[0]} [OPTIONS]")
        print("\nFetches AI agent quotas from CPA account pool or agy CLI.")
        print("\nOptions:")
        print("  --once, -1    Fetch quota once, update cache, and exit")
        print("  -h, --help    Display this help message and exit")
        sys.exit(0)

    once_mode = "--once" in sys.argv or "-1" in sys.argv

    if once_mode:
        data = run_fetch_cycle(out_path)
        if data:
            num_acc = len(data.get("accounts", []))
            summary = data.get("summary", {})
            source = data.get("source", "cpa_pool")
            if source == "cpa_pool":
                pool_pct = summary.get("pool_pct", summary.get("total_gemini_5h_pct", 0))
                print(f"{C_SUCCESS}✔{C_RESET} Fetched quota for {C_BOLD}{num_acc}{C_RESET} account(s) from CPA pool")
                print(f"  {C_INFO}•{C_RESET} Unified Pool Quota: {C_BOLD}{pool_pct}%{C_RESET}")
            else:
                g_pct = summary.get("total_gemini_5h_pct", 0)
                c_pct = summary.get("total_claude_5h_pct", 0)
                print(f"{C_SUCCESS}✔{C_RESET} Fetched quota for {C_BOLD}{num_acc}{C_RESET} account(s) from agy CLI (ecpa not running)")
                print(f"  {C_INFO}•{C_RESET} Gemini: {C_BOLD}{g_pct}%{C_RESET} | Claude: {C_BOLD}{c_pct}%{C_RESET}")
            print(f"  {C_DIM}↳ Cache written to {out_path}{C_RESET}")
            sys.exit(0)
        else:
            print(f"{C_ERROR_ERR}✖ ERROR:{C_RESET_ERR} Failed to fetch quota from CPA pool or agy CLI", file=sys.stderr)
            sys.exit(1)

    cycle_count = 0
    try:
        while True:
            cycle_count += 1
            if sys.stdout.isatty():
                now = datetime.now().strftime("%H:%M:%S")
                sys.stdout.write(f"\r{C_DIM}  [{now}] CPA Quota daemon active | Cycles: {cycle_count}{C_RESET}{C_CLEAR}")
                sys.stdout.flush()

            try:
                run_fetch_cycle(out_path)
            except Exception:
                pass

            time.sleep(30)
    except KeyboardInterrupt:
        print(file=sys.stderr)
        print(f"  {C_DIM_ERR}↳ Quota daemon stopped cleanly by user.{C_RESET_ERR}", file=sys.stderr)
        sys.exit(0)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(file=sys.stderr)
        print(f"  {C_SUCCESS_ERR}✔{C_RESET_ERR} {C_DIM_ERR}Quota daemon gracefully terminated.{C_RESET_ERR}{C_CLEAR_ERR}", file=sys.stderr)
        sys.exit(0)
