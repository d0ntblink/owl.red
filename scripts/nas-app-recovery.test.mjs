import assert from 'node:assert/strict';
import { test } from 'node:test';
import { blockedTask, recover, runtimeEntries } from './nas-app-recovery.mjs';

const header = 'NODE NAMESPACE ID IMAGE PID STATUS';
const sandbox = '10.0.10.21 k8s.io seerr/seerr-old registry.k8s.io/pause:3.10 12 SANDBOX_READY';
const container = '10.0.10.21 k8s.io └─ seerr/seerr-old:seerr:abc sha256:abc 72 CONTAINER_RUNNING';
const exited = '10.0.10.21 k8s.io └─ seerr/seerr-old:seerr:abc sha256:abc 0 CONTAINER_EXITED';
const pausedSandbox = sandbox.replace('seerr-old', 'seerr-abc-12345');

test('Talos inventory matches the exact pod, including its sandbox', () => {
  const other = '10.0.10.21 k8s.io seerr/seerr-old-copy registry.k8s.io/pause:3.10 66 SANDBOX_READY';
  assert.deepEqual(runtimeEntries([header, sandbox, container, other].join('\n'), 'seerr', 'seerr-old'),
    [{ pid: '12', status: 'SANDBOX_READY' }, { pid: '72', status: 'CONTAINER_RUNNING' }]);
  assert.throws(() => runtimeEntries('empty', 'seerr', 'seerr-old'), /Unexpected Talos/);
});

test('an exiting leader cannot hide a blocked child owned by another thread', () => {
  const files = new Map([
    ['/proc/72/stat', '72 (leader) Z 0'],
    ['/proc/72/task/72/children', ''],
    ['/proc/72/task/73/stat', '73 (other thread) S 0'],
    ['/proc/72/task/73/children', '75'],
    ['/proc/75/stat', '75 (child) D 72'],
  ]);
  assert.equal(blockedTask(['72'], {
    read: path => { assert.ok(files.has(path)); return files.get(path); },
    list: path => {
      assert.equal(path, '/proc/72/task');
      return 'NODE NAME\n10.0.10.21 .\n10.0.10.21 72\n10.0.10.21 73';
    },
  }), '75');
});

function fixture({ state = 'S', keepRuntime = false, healthy = false, replacementReady = true, paused = false } = {}) {
  const owner = (kind, uid) => [{ kind, uid, controller: true }];
  const pod = ready => ({
    metadata: { name: ready ? 'seerr-new' : 'seerr-old', uid: ready ? 'new' : 'old',
      ownerReferences: owner('ReplicaSet', 'rs') },
    spec: { nodeName: 'cp1-talos' },
    status: { phase: 'Running', conditions: [{ type: 'Ready', status: ready ? 'True' : 'False' }] },
  });
  const result = { scaleCalls: [], logs: [], waits: 0 };
  let replicas = paused ? 0 : 1;
  let restored = false;
  let rollout = false;
  const toJson = value => JSON.stringify(value);
  const run = (bin, args) => {
    if (bin === 'talosctl') {
      assert.equal(args[0], '--nodes');
      if (paused) {
        assert.match(args[1], /^10\.0\.10\.2[1-4]$/);
        assert.deepEqual(args.slice(2), ['containers', '-k']);
        return [header, ...(keepRuntime && args[1] === '10.0.10.23' ? [pausedSandbox] : [])].join('\n');
      }
      assert.equal(args[1], '10.0.10.21');
      if (args[2] === 'containers') {
        return [header, ...(replicas || keepRuntime ? [sandbox, container] : [exited])].join('\n');
      }
      if (args[2] === 'list') {
        const pid = args.at(-1).split('/')[2];
        return `NODE NAME\n10.0.10.21 .\n10.0.10.21 ${pid}`;
      }
      assert.equal(args[2], 'read');
      if (args[3].endsWith('/children')) return '';
      return `${args[3].split('/')[2]} (process with spaces) ${args[3] === '/proc/72/stat' ? state : 'S'} 0`;
    }
    assert.equal(bin, 'kubectl');
    assert.deepEqual(args.slice(0, 4), ['--context', 'admin@owl-k8s', '-n', 'seerr']);
    const [, , , , verb, kind] = args;
    if (verb === 'scale') {
      result.scaleCalls.push(args.slice(5));
      replicas = Number(args[7].split('=')[1]);
      restored ||= replicas === 1;
      return '';
    }
    if (verb === 'rollout') {
      assert.ok(restored);
      rollout = true;
      return '';
    }
    assert.equal(verb, 'get');
    switch (kind) {
      case 'deployment': return toJson({
        metadata: { uid: 'deployment', generation: 2, resourceVersion: replicas ? '11' : '12' },
        spec: { replicas, strategy: { type: 'Recreate' }, selector: { matchLabels: { 'app.kubernetes.io/name': 'seerr' } },
          template: { spec: { volumes: [{ persistentVolumeClaim: { claimName: 'config' } }] } } },
        status: { observedGeneration: 2, readyReplicas: healthy || restored ? 1 : 0 },
      });
      case 'rs': return toJson({ items: [{ metadata: { name: 'seerr-abc', uid: 'rs', ownerReferences: owner('Deployment', 'deployment') } }] });
      case 'pods': return toJson({ items: replicas ? [pod(healthy || restored)] : [] });
      case 'node': return toJson({ status: { conditions: [{ type: 'Ready', status: 'True' }],
        addresses: [{ type: 'InternalIP', address: '10.0.10.21' }] } });
      case 'nodes': return toJson({ items: [21, 22, 23, 24].map(n => ({
        status: { conditions: [{ type: 'Ready', status: 'True' }],
          addresses: [{ type: 'InternalIP', address: `10.0.10.${n}` }] },
      })) });
      case 'pvc': return toJson({ metadata: { uid: 'claim' }, status: { phase: 'Bound' }, spec: { volumeName: 'volume' } });
      case 'pv': return toJson({ spec: { claimRef: { uid: 'claim' },
        csi: { driver: 'smb.csi.k8s.io', volumeAttributes: { source: '//nas.owl.red/appdata' } } } });
      case 'endpointslices':
        assert.ok(rollout);
        return toJson({ items: [{ endpoints: [{ conditions: { ready: replacementReady }, targetRef: { uid: 'new' } }] }] });
      default: throw new Error(`Unexpected fixture call: ${args.join(' ')}`);
    }
  };
  return { ...result, options: { run, wait: async () => { result.waits++; }, drainAttempts: 2, log: message => result.logs.push(message) } };
}

test('dry run proposes recovery without scaling', async () => {
  const mock = fixture();
  assert.equal(await recover('seerr', false, mock.options), true);
  assert.match(mock.logs[0], /would recover/);
  assert.deepEqual(mock.scaleCalls, []);
});

test('healthy and kernel-blocked workloads are not restarted', async () => {
  const healthy = fixture({ healthy: true });
  assert.equal(await recover('seerr', true, healthy.options), true);
  assert.match(healthy.logs[0], /healthy/);
  assert.deepEqual(healthy.scaleCalls, []);
  const blocked = fixture({ state: 'D' });
  assert.equal(await recover('seerr', true, blocked.options), false);
  assert.match(blocked.logs[0], /uninterruptible/);
  assert.deepEqual(blocked.scaleCalls, []);
});

test('recovery only restores replicas after old runtime is gone', async () => {
  const mock = fixture();
  assert.equal(await recover('seerr', true, mock.options), true);
  assert.deepEqual(mock.scaleCalls, [
    ['deployment/seerr', '--current-replicas=1', '--replicas=0', '--resource-version=11'],
    ['deployment/seerr', '--current-replicas=0', '--replicas=1', '--resource-version=12'],
  ]);
  assert.match(mock.logs.at(-1), /service endpoints verified/);
});

test('API pod removal is not enough if the runtime still exists', async () => {
  const mock = fixture({ keepRuntime: true });
  await assert.rejects(recover('seerr', true, mock.options), /left at 0 replicas/);
  assert.equal(mock.scaleCalls.length, 1);
});

test('replacement without a Ready service endpoint is not reported recovered', async () => {
  const mock = fixture({ replacementReady: false });
  await assert.rejects(recover('seerr', true, mock.options), /no Ready endpoint/);
});

test('resume checks all four nodes and refuses to start beside an old runtime', async () => {
  const blocked = fixture({ paused: true, keepRuntime: true });
  await assert.rejects(recover('seerr', true, { ...blocked.options, resume: true }), /runtime is still present/);
  assert.deepEqual(blocked.scaleCalls, []);
  const mock = fixture({ paused: true });
  assert.equal(await recover('seerr', true, { ...mock.options, resume: true }), true);
  assert.deepEqual(mock.scaleCalls, [
    ['deployment/seerr', '--current-replicas=0', '--replicas=1', '--resource-version=12'],
  ]);
});
