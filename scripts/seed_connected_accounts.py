"""Create approved test Auth accounts; prepare business SQL for the connected admin.

The existing server key arrives through hidden interactive input or a private
stdin handoff and is never saved. This helper cannot run business SQL or mark
the database seed complete. The normal full seed command remains available.
"""
from __future__ import annotations

from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
from uuid import UUID, uuid4

import httpx

from seed_development import (
    ADMIN_KEY_ERRORS, PROJECT, ROOT, SEED_ID, STATE_FILE, dataset, guard_target, migration_body,
    provision_accounts, request_json, save_private, sql_manifest, validate_admin_key,
)
from supabase_setup import secret

SQL_FILE = ROOT / ".runtime" / "connected-development-seed.sql"
STATUS_FILE = ROOT / ".runtime" / "account-setup-status.json"
RUN_ID = str(UUID(os.environ["EVENTRA_ACCOUNT_SETUP_RUN_ID"])) if os.environ.get("EVENTRA_ACCOUNT_SETUP_RUN_ID") else str(uuid4())
STAGE = "starting"


def write_status(status: str, message: str, http_status: int | None = None) -> None:
    """Only fixed messages and a three-digit HTTP code may enter diagnostics."""
    document = dict(run_id=RUN_ID, status=status, stage=STAGE, message=message,
                    updated_at=datetime.now(timezone.utc).isoformat())
    if http_status is not None:
        document["http_status"] = http_status
    save_private(STATUS_FILE, document)


def set_stage(stage: str, message: str) -> None:
    global STAGE
    STAGE = stage
    write_status(stage, message)


def safe_failure(error: BaseException) -> tuple[str, int | None]:
    # Never echo provider bodies, exception reprs, URLs, headers or supplied text.
    if isinstance(error, KeyboardInterrupt):
        return "Setup was cancelled. Rerun the helper and keep any existing test-account credential file.", None
    if isinstance(error, EOFError):
        return "The input window closed before receiving a key. Reopen --interactive, paste the key at the hidden prompt, then press Enter.", None
    if isinstance(error, getpass.GetPassWarning):
        return "Hidden entry is unavailable in this terminal. Run --interactive in a normal PowerShell or Windows Terminal window.", None
    if isinstance(error, httpx.TimeoutException):
        return "Supabase did not respond in time. Check the network and retry with the existing credential file.", None
    if isinstance(error, httpx.ConnectError):
        # This classification never includes exception text in the diagnostic.
        certificate_failure = "CERTIFICATE_VERIFY_FAILED" in str(error) or "certificate verify failed" in str(error).lower()
        if certificate_failure:
            return "The Supabase TLS certificate could not be verified. Check the local certificate/network configuration before retrying; do not disable certificate verification.", None
        return "A secure connection to Supabase could not be opened. Check internet access, DNS and proxy settings before retrying.", None
    if isinstance(error, httpx.RequestError):
        return "The Supabase connection failed. Check internet access and retry; keep any existing test-account credential file.", None
    if type(error) is ValueError:
        known = {
            "Run setup in your own interactive terminal. Secrets cannot be piped or passed as arguments.": "This window cannot accept hidden key entry. Run the helper with --interactive in a normal PowerShell or Windows Terminal window.",
            "Use --interactive for hidden key entry in your terminal.": "Run the helper with --interactive to enter the key privately.",
            "Use --interactive or the no-argument private stdin handoff.": "Use --interactive for hidden input. Do not place credentials in command arguments.",
            "A single server-only administrative key is required.": "The key was empty or was not a single server-only key. Paste the project's secret or service_role key at the hidden prompt, then press Enter. Do not use the publishable key.",
            "Configure the existing project connection first.": "The saved Supabase publishable connection is missing. Restore the approved project's local configuration before retrying.",
            "Seeding is limited to APP_ENV=local and the approved EventraHQ development project.": "The saved connection is not the approved local development target. Check APP_ENV and the Supabase project setting.",
            "A seed email belongs to an unrelated account. No existing account was modified.": "A planned test email already belongs to another account. Review the collision; no existing account will be reset.",
            "Saved account identity differs from the provider.": "A saved test identity differs from Supabase. Preserve the credential file and review the mismatch before retrying.",
            "Seed account identity does not match; existing users will not be changed.": "A test login returned an unexpected identity. Preserve the credential file and review the account before retrying.",
        }
        message = str(error)
        if message in ADMIN_KEY_ERRORS.values():
            return message, None
        if message in known:
            return known[message], None
        match = re.fullmatch(r"Supabase account request failed \(HTTP ([1-5][0-9]{2})\); no provider payload logged\. Check the key, target and account status privately\.", message)
        if match:
            code = int(match[1])
            if code in (401, 403):
                return "Supabase rejected this key. In EventraHQ's Settings > API Keys, use the Copy button for the full existing secret or legacy service_role key. The key may be incomplete, revoked or from another project; do not use a masked value or JWT signing secret.", code
            if code == 429:
                return "Supabase temporarily limited account requests. Wait before retrying with the same local credential file.", code
            return "Supabase rejected an account request. Review the reported HTTP status and preserve the local credential file before retrying.", code
    if STAGE == "checking_key":
        return "The key could not be checked. Confirm it is the existing server-only key for this project and retry privately.", None
    if STAGE == "provisioning_accounts":
        return "Test-account setup stopped. Preserve the local credential file; review saved account state and Supabase account settings before retrying.", None
    if STAGE == "preparing_sql":
        return "Accounts may be ready, but the business-data SQL could not be saved. Check access to .runtime and retain the account credential file.", None
    return "Setup stopped before completion. Check the recorded stage and local configuration; no credential details were logged.", None


def write_private_sql(path: Path, source: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Refusing a symlinked SQL handoff file.")
    descriptor, temporary = tempfile.mkstemp(prefix="connected-seed-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            output.write(source)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def account_state() -> dict:
    if STATE_FILE.is_symlink():
        raise ValueError("Refusing a symlinked credential file.")
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or state.get("seed_id") != SEED_ID or state.get("project_ref") != PROJECT:
            raise ValueError("Existing state belongs to a different development dataset.")
        expected = {a["email"]: a for a in dataset()["accounts"]}
        accounts = state.get("accounts", [])
        if not isinstance(accounts, list) or len(accounts) != 13 or any(not isinstance(a, dict) for a in accounts):
            raise ValueError("Existing state has an unexpected account manifest.")
        if {a.get("email") for a in accounts} != set(expected):
            raise ValueError("Existing state contains missing, duplicate or unknown test accounts.")
        for account in accounts:
            template = expected[account["email"]]
            if any(account.get(key) != template[key] for key in ("kind", "display_name")):
                raise ValueError("Existing account labels or roles differ from the approved dataset.")
            if set(account) - {"email", "kind", "display_name", "password", "login_verified", "id"}:
                raise ValueError("Existing account state contains unexpected fields.")
            if not isinstance(account.get("password"), str) or not 1 <= len(account["password"]) <= 512:
                raise ValueError("Existing account passwords are missing; refusing to replace them.")
            if type(account.get("login_verified")) is not bool:
                raise ValueError("Existing account verification state is invalid.")
            if "id" in account:
                if not isinstance(account["id"], str):
                    raise ValueError("Existing account identity is invalid.")
                UUID(account["id"])
        if type(state.get("database_seeded")) is not bool:
            raise ValueError("Existing database completion state is invalid.")
    else:
        state = dataset()
        state.pop("fixtures")
        state["database_seeded"] = False
        for account in state["accounts"]:
            account.update(password=secrets.token_urlsafe(24), login_verified=False)
        save_private(STATE_FILE, state)
    base_date = datetime.fromisoformat(state["base_date"])
    if base_date.tzinfo is None:
        raise ValueError("The seed date must include its timezone.")
    if not state.get("database_seeded") and base_date <= datetime.now(timezone.utc):
        state["base_date"] = dataset()["base_date"]
        save_private(STATE_FILE, state)
    return state


def prepare_sql(state: dict) -> str:
    # Only Auth IDs/emails/kinds and fictional dataset values enter this manifest.
    # standard_conforming_strings prevents JSON backslashes acquiring SQL meaning.
    manifest_literal = json.dumps(sql_manifest(state), ensure_ascii=True).replace("'", "''")
    body = migration_body((ROOT / "scripts" / "seed-development.sql").read_text(encoding="utf-8"))
    return (
        "-- Approved development dataset; no credentials or password values.\n"
        "BEGIN;\nSET LOCAL statement_timeout = '120s';\n"
        "SET LOCAL standard_conforming_strings = on;\n"
        "DO $eventra_manifest$ BEGIN\n"
        f"  PERFORM set_config('eventra.seed_manifest', '{manifest_literal}', true);\n"
        "END; $eventra_manifest$;\n"
        + body + "\n"
        "SELECT metadata FROM app.audit_log "
        "WHERE action = 'development.seed.completed' "
        f"AND entity_id = '{SEED_ID}'::uuid;\nCOMMIT;\n"
    )


def main() -> None:
    set_stage("starting", "Checking the approved local setup configuration.")
    arguments = sys.argv[1:]
    if arguments not in ([], ["--interactive"]):
        raise ValueError("Use --interactive or the no-argument private stdin handoff.")
    interactive = arguments == ["--interactive"]
    if not interactive and sys.stdin.isatty():
        raise ValueError("Use --interactive for hidden key entry in your terminal.")
    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    guard_target(url, os.environ.get("APP_ENV", "local"))
    publishable = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
    if not publishable:
        raise ValueError("Configure the existing project connection first.")
    if interactive:
        print(f"Target: {url}. Creates 13 labelled test accounts; sends no email.")
        print("Use the Copy button for the full existing secret or legacy service_role key in EventraHQ's Settings > API Keys. No database password is needed for this step.")
        print("Paste the key when the hidden prompt appears, then press Enter. No characters will appear while typing or pasting.", flush=True)
        set_stage("waiting_for_key", "Waiting for private key entry. Paste the existing server-only API key at the hidden terminal prompt, then press Enter.")
        supplied = secret("Supabase secret (or legacy service_role) key [hidden]: ")
    else:
        set_stage("waiting_for_key", "Waiting for the approved private stdin key handoff and end of input.")
        supplied = sys.stdin.read(8193)
    admin_key = validate_admin_key(supplied, publishable)
    set_stage("checking_key", "Checking the existing server key with the approved Supabase project.")
    headers = {"apikey": admin_key}
    if not admin_key.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {admin_key}"
    with httpx.Client(base_url=url, headers=headers, timeout=20, trust_env=False, follow_redirects=False) as admin, \
         httpx.Client(base_url=url, headers={"apikey": publishable}, timeout=20, trust_env=False, follow_redirects=False) as public:
        # The administrative key must be accepted before passwords/state are made.
        request_json(admin, "GET", "/auth/v1/admin/users", params={"page": 1, "per_page": 1})
        set_stage("provisioning_accounts", "Creating or resuming the 13 approved test accounts and verifying their logins.")
        state = account_state()
        provision_accounts(admin, public, state, STATE_FILE)
    if not all(a.get("login_verified") is True for a in state["accounts"]):
        raise ValueError("All test account logins must be verified before preparing SQL.")
    set_stage("preparing_sql", "Verified account logins; preparing the business-data SQL handoff.")
    write_private_sql(SQL_FILE, prepare_sql(state))
    set_stage("sql_ready", "All 13 test logins are verified. Business SQL is prepared but has not been executed by this helper.")
    print("13 test Auth accounts have verified password logins. No existing passwords were reset.")
    print(f"Business SQL prepared at {SQL_FILE}. It has not been executed by this helper.")
    print("Credentials remain in ignored .runtime/mock-logins.json. Database completion must be verified separately.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, EOFError, KeyboardInterrupt, getpass.GetPassWarning, httpx.HTTPError) as error:
        message, http_status = safe_failure(error)
        try:
            write_status("failed", message, http_status)
        except (OSError, ValueError):
            print("The private setup status file could not be written. Check access to .runtime.", file=sys.stderr)
        print(message, file=sys.stderr)
        if http_status is not None:
            print(f"Provider HTTP status: {http_status}.", file=sys.stderr)
        print("Keep .runtime/mock-logins.json to resume any verified accounts. This helper does not run business SQL or reset passwords.", file=sys.stderr)
        sys.exit(1)
