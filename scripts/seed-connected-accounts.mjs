// The administrative key arrives through hidden input or private stdin, never argv.
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';

const root = resolve(import.meta.dirname, '..');
const runtime = resolve(root, '.runtime');
const statusFile = resolve(runtime, 'account-setup-status.json');
const runId = randomUUID();
function status(status, stage, message, exitCode) {
  mkdirSync(runtime, { recursive: true });
  const temporary = resolve(runtime, `account-setup-status-${runId}.tmp`);
  const document = { run_id: runId, status, stage, message, updated_at: new Date().toISOString() };
  if (Number.isInteger(exitCode)) document.exit_code = exitCode;
  try {
    writeFileSync(temporary, JSON.stringify(document, null, 2), { mode: 0o600 });
    renameSync(temporary, statusFile);
  } finally {
    rmSync(temporary, { force: true });
  }
}
function record(statusValue, stage, message, exitCode) {
  try { status(statusValue, stage, message, exitCode); }
  catch { console.error('The private setup status file could not be written. Check access to the project .runtime folder.'); }
}
record('starting', 'starting', 'Starting the private test-account setup.');
const args = process.argv.slice(2);
if (args.length > 1 || (args.length === 1 && args[0] !== '--interactive')) {
  record('failed', 'starting', 'Use --interactive for hidden key entry, or no arguments for the private stdin handoff.', 1);
  console.error('Use --interactive for hidden key entry, or no arguments for the approved private stdin handoff.');
  process.exit(1);
}
try {
  if (existsSync(resolve(root, '.env'))) process.loadEnvFile(resolve(root, '.env'));
} catch {
  record('failed', 'starting', 'The saved project configuration could not be loaded. Check the local .env file without sharing its values.', 1);
  console.error('The saved project configuration could not be loaded; details were suppressed.');
  process.exit(1);
}
const python = process.env.EVENTRA_PYTHON || resolve(root, 'services/api/.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const child = spawn(python, [resolve(root, 'scripts/seed_connected_accounts.py'), ...args], {
  cwd: root, stdio: 'inherit', windowsHide: true,
  env: { ...process.env, EVENTRA_ACCOUNT_SETUP_RUN_ID: runId },
});
child.on('error', () => {
  record('failed', 'launching', 'The account setup could not start Python. Check the project API virtual environment.', 1);
  console.error('Install the API virtual environment before running the connected account setup.');
  process.exitCode = 1;
});
child.on('exit', code => {
  const exitCode = code ?? 1;
  let last;
  try { last = JSON.parse(readFileSync(statusFile, 'utf8')); } catch { /* Record only a fixed diagnostic below. */ }
  if (!last || last.run_id === runId) {
    if (!last || !['failed', 'sql_ready'].includes(last.status)) {
      const stages = ['starting', 'waiting_for_key', 'checking_key', 'provisioning_accounts', 'preparing_sql'];
      const stage = stages.includes(last?.stage) ? last.stage : 'starting';
      record('failed', stage, stage === 'starting'
        ? 'Python exited before account setup began. Check the API virtual environment and setup script.'
        : 'The setup process ended before completion. Use the recorded stage to resume; keep the existing credential file.', exitCode);
    }
  }
  process.exitCode = exitCode;
});
