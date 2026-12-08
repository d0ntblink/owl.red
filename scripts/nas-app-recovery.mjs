import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { pathToFileURL } from 'node:url';

const context = 'admin@owl-k8s';
const apps = new Map([
  ['seerr', { services: ['seerr'] }],
  ['qbittorrent', { services: ['qbittorrent', 'gluetun-proxy', 'slskd', 'soularr'] }],
]);
const nasCheck = String.raw`set -eu
  read_var() { sed -n 's/^'"$1"'="\([^"]*\)"$/\1/p' /var/local/emhttp/var.ini; }
  test "$(read_var mdState)" = STARTED
  test "$(read_var mdNumMissing)" = 0
  disabled=$(read_var mdNumDisabled)
  case "$disabled" in
    0) ;;
    1|2)
      awk -F= -v expected="$disabled" '
        $1=="name" {name=$2}
        $1=="status" && $2 ~ /DSBL/ {
          disabled++
          if (name!="\"parity\"" && name!="\"parity2\"") bad=1
        }
        END {exit (bad || disabled!=expected)}
      ' /var/local/emhttp/disks.ini
      ;;
    *) exit 1 ;;
  esac
  for share in appdata media; do
    test "$(testparm -s --section-name="$share" --parameter-name=path 2>/dev/null)" = "/mnt/user/$share"
    timeout 6 ls -A "/mnt/user/$share" >/dev/null
  done
  ss -lntH 'sport = :445' | grep -q '10\.0\.10\.5:445'
  printf 'array=STARTED disabled-parity=%s SMB=appdata,media\n' "$disabled"
`;

function invoke(bin, args, { timeout = 20_000 } = {}) {
  const result = spawnSync(bin, args, { encoding: 'utf8', timeout, maxBuffer: 8 * 1024 * 1024 });
  if (result.status !== 0) {
    const detail = result.stderr?.trim() || result.error?.message || result.signal || result.status;
    throw new Error(`${bin} ${args.join(' ')}: ${detail}`);
  }
  return result.stdout.trim();
}

export function runtimeEntries(output, namespace, pod) {
  const lines = output.split('\n');
  assert.match(lines[0], /\bNAMESPACE\s+ID\s+IMAGE\s+PID\s+STATUS\b/, 'Unexpected Talos container listing');
  return lines.slice(1).flatMap(line => {
    const parts = line.trim().split(/\s+/);
    if (!parts.some(part => {
      if (!part.startsWith(`${namespace}/`)) return false;
      const name = part.slice(namespace.length + 1).split(':', 1)[0];
      return typeof pod === 'function' ? pod(name) : name === pod;
    })) return [];
    const [pid, status] = parts.slice(-2);
    assert.match(pid, /^\d+$/, 'Unexpected Talos container PID');
    assert.match(status, /^(CONTAINER|SANDBOX)_[A-Z_]+$/, 'Unexpected Talos container status');
    return [{ pid, status }];
  });
}

export function blockedTask(rootPids, { read, list, deadline = Date.now() + 30_000 }) {
  const pending = [...rootPids];
  const visited = new Set();
  const check = () => assert.ok(Date.now() < deadline, 'Timed out verifying the old container process tree');
  const state = file => {
    check();
    const value = read(file).match(/^\d+ \(.*\) ([A-Z]) /)?.[1];
    assert.ok(value, 'Could not verify old process state');
    return value;
  };
  while (pending.length) {
    const pid = pending.pop();
    assert.match(pid, /^[1-9]\d*$/, 'Unexpected old process PID');
    if (visited.has(pid)) continue;
    visited.add(pid);
    if (state(`/proc/${pid}/stat`) === 'D') return pid;
    check();
    const threads = list(`/proc/${pid}/task`).split('\n');
    assert.match(threads.shift() ?? '', /^NODE\s+NAME$/, 'Unexpected Talos thread listing');
    const tids = threads.map(row => {
      const name = row.trim().split(/\s+/).at(-1);
      assert.match(name, /^(\.|[1-9]\d*)$/, 'Unexpected Talos thread ID');
      return name;
    }).filter(tid => tid !== '.');
    assert.ok(tids.includes(pid), 'Old process changed during inspection');
    for (const tid of tids) {
      const task = `/proc/${pid}/task/${tid}`;
      if (tid !== pid && state(`${task}/stat`) === 'D') return tid;
      check();
      const children = read(`${task}/children`);
      if (children) pending.push(...children.split(/\s+/));
    }
  }
  return null;
}

export function snapshot(deployment, sets, pods, app, replicas = 1) {
  assert.equal(deployment.spec.strategy.type, 'Recreate', `${app}: only Recreate deployments are supported`);
  assert.equal(deployment.spec.replicas, replicas, `${app}: expected ${replicas} replicas; refusing to change it`);
  const owned = new Set(sets.filter(rs => rs.metadata.ownerReferences?.some(m =>
    m.controller && m.kind === 'Deployment' && m.uid === deployment.metadata.uid)).map(rs => rs.metadata.uid));
  for (const pod of pods) {
    assert.ok(pod.metadata.ownerReferences?.some(m => m.controller && m.kind === 'ReplicaSet' && owned.has(m.uid)),
      `${app}: selector matched an unowned pod`);
  }
  const active = pods.filter(p => !['Succeeded', 'Failed'].includes(p.status.phase));
  assert.ok(active.length <= 1 && active.every(p => p.spec.nodeName && !p.metadata.deletionTimestamp),
    `${app}: already transitioning or multiple possible writers`);
  return active;
}

export async function recover(app, apply, { run = invoke, wait = sleep, log = console.log, drainAttempts = 45, resume } = {}) {
  const target = apps.get(app);
  assert.ok(target, `Unsupported workload: ${app}`);
  const k = (args, options) => run('kubectl', ['--context', context, '-n', app, ...args], options);
  const get = (...args) => JSON.parse(k(['get', ...args, '-o', 'json']));
  const deployment = get('deployment', app);
  const selector = deployment.spec.selector.matchLabels;
  assert.deepEqual(selector, { 'app.kubernetes.io/name': app });
  assert.ok(!deployment.spec.selector.matchExpressions?.length);
  const labels = `app.kubernetes.io/name=${app}`;
  const getPods = () => get('pods', '-l', labels).items;
  const sets = get('rs', '-l', labels).items;
  const pods = snapshot(deployment, sets, getPods(), app, resume ? 0 : 1);
  if (deployment.status.observedGeneration !== deployment.metadata.generation) {
    throw new Error(`${app}: cluster has not observed the current deployment`);
  }
  if (deployment.status.readyReplicas === 1 && pods.some(pod =>
    pod.status.conditions?.some(c => c.type === 'Ready' && c.status === 'True'))) {
    log(`${app}: healthy; no restart needed`);
    return true;
  }
  assert.equal(pods.length, resume ? 0 : 1, resume
    ? `${app}: an old pod still exists; refusing to resume`
    : `${app}: no scheduled app pod; inspect scheduling/storage events`);
  const [pod] = pods;
  const podName = pod?.metadata.name;
  const nodeName = pod?.spec.nodeName;
  const nodes = resume ? get('nodes').items : [get('node', nodeName)];
  assert.ok(nodes.length > 0, `${app}: no nodes available for runtime verification`);
  const addresses = nodes.map(node => {
    assert.ok(node.status.conditions?.some(c => c.type === 'Ready' && c.status === 'True'), `${app}: node not Ready`);
    const ip = node.status.addresses.find(address => address.type === 'InternalIP')?.address;
    assert.match(ip ?? '', /^10\.0\.10\.2[1-4]$/, `${app}: unrecognized Talos node`);
    return ip;
  });
  if (resume) assert.deepEqual([...addresses].sort(), ['10.0.10.21', '10.0.10.22', '10.0.10.23', '10.0.10.24'],
    `${app}: resume requires runtime verification on all four Talos nodes`);
  const ownedSetNames = new Set(sets.filter(rs => rs.metadata.ownerReferences?.some(owner => owner.controller &&
    owner.kind === 'Deployment' && owner.uid === deployment.metadata.uid)).map(rs => rs.metadata.name));
  if (resume) assert.ok(ownedSetNames.size, `${app}: cannot identify the previous ReplicaSets`);
  const matchPod = resume
    ? name => /-[a-z0-9]{5}$/.test(name) && ownedSetNames.has(name.slice(0, -6))
    : podName;

  const claims = deployment.spec.template.spec.volumes.flatMap(v => v.persistentVolumeClaim ? [v.persistentVolumeClaim.claimName] : []);
  const shares = [];
  for (const claimName of claims) {
    const claim = get('pvc', claimName);
    assert.equal(claim.status.phase, 'Bound', `${app}/${claimName}: claim is not Bound`);
    const pv = get('pv', claim.spec.volumeName);
    assert.equal(pv.spec.claimRef.uid, claim.metadata.uid, `${app}/${claimName}: claim ownership changed`);
    if (pv.spec.csi?.driver === 'smb.csi.k8s.io') {
      const source = pv.spec.csi.volumeAttributes.source;
      assert.match(source, /^\/\/nas\.owl\.red\/(appdata|media)$/, `${app}/${claimName}: unexpected share`);
      shares.push(source);
    }
  }
  assert.ok(shares.length, `${app}: no managed NAS SMB claims`);

  const talos = (ip, args) => run('talosctl', ['--nodes', ip, ...args]);
  const runtime = () => addresses.flatMap(ip => runtimeEntries(talos(ip, ['containers', '-k']), app, matchPod));
  const before = runtime();
  if (resume) assert.ok(runtimeStopped(before), `${app}: previous runtime is still present; refusing to resume`);
  else assert.ok(before.length, `${app}: old pod was not found in the Talos runtime`);
  if (!resume) {
    const blocked = blockedTask(before.map(entry => entry.pid).filter(pid => pid !== '0').reverse(), {
      read: file => talos(addresses[0], ['read', file]),
      list: path => talos(addresses[0], ['list', '--depth', '1', path]),
    });
    if (blocked) {
      log(`${app}: BLOCKED; pod ${podName} on ${nodeName} has an uninterruptible task (D), PID ${blocked}.`);
      return false;
    }
  }
  const action = resume ? (apply ? 'resuming after' : 'would resume after') : (apply ? 'recovering' : 'would recover');
  const location = resume ? 'confirmed storage and all four Talos runtimes' : `${podName} on ${nodeName}`;
  log(`${app}: ${action} ${location} (${new Set(shares).size} SMB share(s))`);
  if (!apply) return true;

  const scale = (current, replicas, version) => k(['scale', `deployment/${app}`, `--current-replicas=${current}`,
    `--replicas=${replicas}`, `--resource-version=${version}`]);
  const verifyPaused = () => {
    const paused = get('deployment', app);
    assert.equal(paused.metadata.uid, deployment.metadata.uid, `${app}: controller changed while paused`);
    assert.equal(paused.spec.replicas, 0, `${app}: another owner changed replicas during recovery`);
    assert.deepEqual(paused.spec.template, deployment.spec.template, `${app}: pod template changed during recovery`);
    return paused;
  };
  const remainingPods = () => getPods().filter(p => p.metadata.name === podName ||
    !['Succeeded', 'Failed'].includes(p.status.phase));
  if (!resume) {
    log(`${app}: if drain fails, retry verification with --resume ${app}`);
    scale(1, 0, deployment.metadata.resourceVersion);
    let drained = false;
    for (let attempt = 0; attempt < drainAttempts; attempt++) {
      verifyPaused();
      if (!remainingPods().length && runtimeStopped(runtime())) {
        drained = true;
        break;
      }
      await wait(4000);
    }
    assert.ok(drained, `${app}: old writer or sandbox not confirmed stopped; left at 0 replicas deliberately`);
  }
  assert.ok(!remainingPods().length && runtimeStopped(runtime()), `${app}: old pod or runtime found before restoring`);
  const paused = verifyPaused();
  scale(0, 1, paused.metadata.resourceVersion);
  k(['rollout', 'status', `deployment/${app}`, '--timeout=360s'], { timeout: 370_000 });
  const replacement = getPods().find(p => !p.metadata.deletionTimestamp &&
    p.status.conditions?.some(c => c.type === 'Ready' && c.status === 'True'));
  assert.ok(replacement && replacement.metadata.name !== podName, `${app}: no Ready replacement pod`);
  for (const service of target.services) {
    const selector = `kubernetes.io/service-name=${service}`;
    const endpoints = get('endpointslices', '-l', selector).items.flatMap(item => item.endpoints);
    assert.ok(endpoints.some(e => e.conditions?.ready && e.targetRef?.uid === replacement.metadata.uid),
      `${app}: ${service} has no Ready endpoint on the replacement pod`);
  }
  log(`${app}: replacement Ready; service endpoints verified`);
  return true;
}

function runtimeStopped(entries) {
  return entries.every(e => e.pid === '0' && ['CONTAINER_EXITED', 'SANDBOX_NOTREADY'].includes(e.status));
}

async function main() {
  const args = process.argv.slice(2);
  const usage = 'Usage: node scripts/nas-app-recovery.mjs [--apply] [seerr|qbittorrent ...]\n' +
    '       node scripts/nas-app-recovery.mjs [--apply] --resume APP';
  if (args.length === 1 && args[0] === '--help') {
    console.log(usage);
    return;
  }
  const apply = args.includes('--apply');
  const chosen = args.filter(arg => arg !== '--apply');
  const resume = chosen[0] === '--resume';
  if (resume) {
    assert.equal(chosen.length, 2, usage);
    chosen.shift();
  }
  assert.ok(chosen.every(app => apps.has(app)) && new Set(args).size === args.length, usage);
  assert.equal(invoke('kubectl', ['config', 'current-context']), context, 'Wrong Kubernetes context');
  console.log(`${apply ? 'Apply' : 'Dry run'}: only Seerr and the shared qBittorrent stack are supported`);
  console.log(invoke('ssh', ['-T', '-i', join(homedir(), '.ssh/id_ed25519_owl_ansible'), '-o', 'BatchMode=yes',
    '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=5', 'root@10.0.10.5', nasCheck]));
  const status = JSON.parse(invoke('kubectl', ['--context', context, '-n', 'storage-system', 'get',
    'ds', 'csi-smb-node', '-o', 'json'])).status;
  assert.ok(status.desiredNumberScheduled > 0 && status.numberReady === status.desiredNumberScheduled,
    'The SMB CSI DaemonSet is not fully Ready');
  for (const app of chosen.length ? chosen : apps.keys()) {
    try {
      if (!await recover(app, apply, { resume })) process.exitCode = 1;
    } catch (error) {
      console.error(error.message);
      if (apply) console.error(`${app}: inspect current replicas and Talos runtime before retrying or scaling.`);
      process.exitCode = 1;
    }
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
