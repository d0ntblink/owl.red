import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { reportStatus } from './software-inventory-status.mjs';
import { groupImages } from './software-inventory.mjs';

const now = Date.parse('2026-11-30T12:00:00.000Z');
const iso = (offset = 0) => new Date(now + offset).toISOString();
const privateValue = 'private-fixture-do-not-print';

function reports(offset = -60000) {
    const observedAt = iso(offset);
    const deployments = ['kubernetes', 'docker'].map(runtime => ({
        assetId: `${runtime}:${privateValue}`, runtime, scanReference: `example/app@sha256:${'a'.repeat(64)}`,
    }));
    const images = groupImages(deployments);
    const platforms = ['kubernetes-node-status', 'native-pveversion', 'native-version-and-docker-api']
        .map(evidence => ({ assetId: `${evidence}:${privateValue}`, evidence }));
    return {
        'inventory.json': { schemaVersion: 1, observedAt, deployments, images, platforms },
        'feed-input.json': { schemaVersion: 1, inventoryObservedAt: observedAt, generatedAt: iso(),
            platforms, images: images.map(image => ({ ...structuredClone(image), status: 'cached',
                sbomGeneratedAt: iso(-30 * 86400000), components: [{ name: privateValue }] })) },
        'last-attempt.json': { status: 'complete', observedAt },
    };
}

function check(files) {
    const result = reportStatus(name => {
        if (!(name in files)) throw Object.assign(new Error(privateValue), { code: 'ENOENT' });
        return typeof files[name] === 'string' ? files[name] : JSON.stringify(files[name]);
    }, () => now);
    assert.ok(!JSON.stringify(result).includes(privateValue));
    return result;
}

test('one cached digest covers two observed containers; old immutable SBOM is not stale deployment data', () => {
    const { status, ageSeconds, coverage } = check(reports());
    assert.equal(status, 'fresh');
    assert.equal(ageSeconds, 60);
    assert.deepEqual(coverage, { containers: 2, unresolvedContainers: 0, uniqueImages: 1,
        cached: 1, scanned: 0, pending: 0, failed: 0, emptyCatalogs: 0, componentRecords: 1, platforms: 3,
        missingPlatformSources: 0 });
});

test('freshness uses observation time, not a recently generated feed, and includes exactly two hours', () => {
    assert.equal(check(reports(-7200000)).status, 'fresh');
    const result = check(reports(-7200001));
    assert.equal(result.status, 'stale');
    assert.equal(result.ageSeconds, 7200);
    assert.equal(result.coverage, undefined);
});

test('failed attempt, metadata-only collection and interrupted refresh cannot bless a retained feed', () => {
    const files = reports();
    files['last-attempt.json'] = { status: 'failed', attemptedAt: iso() };
    assert.equal(check(files).reason, 'last-attempt-failed');
    files['inventory.json'].observedAt = iso();
    files['last-attempt.json'] = { status: 'complete', observedAt: iso() };
    assert.equal(check(files).reason, 'observation-mismatch');
    files['feed-input.json'].inventoryObservedAt = iso();
    files['last-attempt.json'].observedAt = iso(-60000);
    assert.equal(check(files).reason, 'observation-mismatch');
});

test('missing, corrupt and unreadable reports fail closed without leaking parser or filesystem errors', () => {
    for (const name of Object.keys(reports())) {
        const files = reports();
        delete files[name];
        assert.deepEqual(check(files), { status: 'unavailable', reason: 'missing-report', report: name });
        files[name] = `{${privateValue}`;
        assert.deepEqual(check(files), { status: 'unavailable', reason: 'invalid-json', report: name });
    }
    const result = reportStatus(() => { throw new Error(privateValue); });
    assert.equal(result.reason, 'unreadable-report');
    assert.ok(!JSON.stringify(result).includes(privateValue));
});

test('invalid timestamps, future observations, reversed feed time and incompatible schema are unusable', () => {
    for (const mutate of [
        f => { f['last-attempt.json'] = {}; },
        f => { f['inventory.json'].schemaVersion = 2; },
        f => { f['feed-input.json'].schemaVersion = 2; },
        f => { f['inventory.json'].deployments = null; },
        f => { f['inventory.json'].observedAt = f['last-attempt.json'].observedAt =
            f['feed-input.json'].inventoryObservedAt = privateValue; },
        f => { f['feed-input.json'].generatedAt = iso(-60001); },
        f => { f['feed-input.json'].generatedAt = iso(1); },
        f => { f['feed-input.json'].images[0].sbomGeneratedAt = iso(1); },
        f => { f['feed-input.json'].images[0].components = null; },
    ]) {
        const files = reports();
        mutate(files);
        assert.equal(check(files).status, 'unavailable');
    }
    assert.equal(check(reports(1)).status, 'unavailable');
});

test('missing/extra/duplicate identities and wrong asset associations do not pass merely by count', () => {
    for (const mutate of [
        f => f['inventory.json'].images.pop(),
        f => f['feed-input.json'].images.pop(),
        f => f['feed-input.json'].images.push(f['feed-input.json'].images[0]),
        f => { f['feed-input.json'].images[0].digest = `sha256:${'b'.repeat(64)}`; },
        f => { f['feed-input.json'].images[0].assetIds[0] = privateValue; },
        f => { f['inventory.json'].images[0].assetIds.fill(privateValue); },
        f => f['inventory.json'].deployments.push(f['inventory.json'].deployments[0]),
        f => { f['inventory.json'].deployments[0].scanReference = 'example:latest'; },
        f => { f['feed-input.json'].images[0].status = privateValue; },
    ]) {
        const files = reports();
        mutate(files);
        assert.equal(check(files).status, 'unavailable');
    }
});

test('a missing platform source is partial; inconsistent or duplicated platform identities are unusable', () => {
    const files = reports();
    files['inventory.json'].platforms = files['inventory.json'].platforms.slice(1);
    assert.equal(check(files).reason, 'platform-mismatch');
    files['feed-input.json'].platforms = structuredClone(files['inventory.json'].platforms).reverse();
    const result = check(files);
    assert.equal(result.status, 'partial');
    assert.equal(result.coverage.missingPlatformSources, 1);
    files['feed-input.json'].platforms.fill(files['feed-input.json'].platforms[0]);
    assert.equal(check(files).reason, 'platform-mismatch');
});

test('pending, failed, empty catalogs and unresolved containers are counted, not presented as full coverage', () => {
    for (const [status, counter] of [['pending', 'pending'], ['scan-failed', 'failed'], ['scanned', 'emptyCatalogs']]) {
        const files = reports();
        Object.assign(files['feed-input.json'].images[0], { status, components: [] });
        const result = check(files);
        assert.equal(result.status, 'partial');
        assert.equal(result.coverage[counter], 1);
    }
    const files = reports();
    files['inventory.json'].deployments.push({ assetId: 'nas:local', scanReference: null });
    const result = check(files);
    assert.equal(result.status, 'partial');
    assert.equal(result.coverage.unresolvedContainers, 1);
    assert.equal(result.coverage.uniqueImages, 1);
    files['inventory.json'].deployments = files['inventory.json'].images = files['feed-input.json'].images = [];
    assert.equal(check(files).status, 'partial');
});

test('CLI reports missing state without creating it or invoking collection tools', () => {
    const cli = fileURLToPath(new URL('./software-inventory-status.mjs', import.meta.url));
    const home = `${cli}/nonexistent-home`;
    const run = spawnSync(process.execPath, [cli], { env: { HOME: home, PATH: '' }, encoding: 'utf8' });
    assert.equal(run.status, 1);
    assert.equal(run.stderr, '');
    assert.deepEqual(JSON.parse(run.stdout), { status: 'unavailable', reason: 'unreadable-report', report: 'inventory.json' });
    assert.equal(existsSync(home), false);
});
