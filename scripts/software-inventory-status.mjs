import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { groupImages, imageReference } from './software-inventory.mjs';

const maxAgeMs = 2 * 60 * 60 * 1000;
const unavailable = reason => ({ status: 'unavailable', reason });
const text = value => typeof value === 'string' && value.length > 0;
const platformSources = ['kubernetes-node-status', 'native-pveversion', 'native-version-and-docker-api'];

function timestamp(value) {
    const time = typeof value === 'string' ? Date.parse(value) : NaN;
    return Number.isFinite(time) && new Date(time).toISOString() === value ? time : NaN;
}

function imagesMatch(rows, expected) {
    if (rows.length !== expected.length) return false;
    const byDigest = new Map(expected.map(image => [image.digest, image]));
    for (const row of rows) {
        const image = byDigest.get(row?.digest);
        if (!image || row.reference !== image.reference || !Array.isArray(row.assetIds)) return false;
        const assets = new Set(row.assetIds);
        if (row.assetIds.length !== image.assetIds.length || !image.assetIds.every(id => assets.has(id))) return false;
        byDigest.delete(row.digest);
    }
    return true;
}

function assess(inventory, feed, attempt, now) {
    if (attempt?.status === 'failed') return unavailable('last-attempt-failed');
    if (attempt?.status !== 'complete') return unavailable('invalid-attempt');
    if (inventory?.schemaVersion !== 1 || feed?.schemaVersion !== 1) return unavailable('unsupported-schema');
    if (inventory.observedAt !== feed.inventoryObservedAt || inventory.observedAt !== attempt.observedAt)
        return unavailable('observation-mismatch');
    const observed = timestamp(inventory.observedAt);
    const generated = timestamp(feed.generatedAt);
    if (!(observed <= generated && generated <= now)) return unavailable('invalid-timestamp');
    const ageSeconds = Math.floor((now - observed) / 1000);
    if (now - observed > maxAgeMs) return { status: 'stale', ageSeconds };

    const { deployments, platforms } = inventory;
    if (![deployments, platforms, inventory.images, feed.images, feed.platforms].every(Array.isArray))
        return unavailable('invalid-coverage');
    if (!deployments.every(d => text(d?.assetId) && (d.scanReference === null ||
        (text(d.scanReference) && imageReference(d.scanReference) === d.scanReference))) ||
        new Set(deployments.map(d => d.assetId)).size !== deployments.length)
        return unavailable('invalid-deployment');
    const expected = groupImages(deployments);
    if (!imagesMatch(inventory.images, expected) || !imagesMatch(feed.images, expected))
        return unavailable('image-association-mismatch');

    if (!platforms.every(p => text(p?.assetId) && platformSources.includes(p.evidence)))
        return unavailable('invalid-platform');
    const byPlatform = new Map(platforms.map(p => [p.assetId, p.evidence]));
    if (byPlatform.size !== platforms.length || feed.platforms.length !== platforms.length)
        return unavailable('platform-mismatch');
    for (const p of feed.platforms) {
        if (!p || !byPlatform.has(p.assetId) || byPlatform.get(p.assetId) !== p.evidence)
            return unavailable('platform-mismatch');
        byPlatform.delete(p.assetId);
    }

    const coverage = { containers: deployments.length, unresolvedContainers: deployments.filter(d => d.scanReference === null).length,
        uniqueImages: expected.length, cached: 0, scanned: 0, pending: 0, failed: 0, emptyCatalogs: 0,
        componentRecords: 0, platforms: platforms.length,
        missingPlatformSources: platformSources.filter(source => !platforms.some(p => p.evidence === source)).length };
    for (const image of feed.images) {
        if (!Array.isArray(image.components)) return unavailable('invalid-catalog');
        switch (image.status) {
        case 'cached':
        case 'scanned':
            if (!(timestamp(image.sbomGeneratedAt) <= generated) || !image.components.every(c => text(c?.name)))
                return unavailable('invalid-catalog');
            coverage[image.status]++;
            coverage.componentRecords += image.components.length;
            if (!image.components.length) coverage.emptyCatalogs++;
            break;
        case 'pending':
        case 'scan-failed':
            if (image.components.length) return unavailable('invalid-catalog');
            coverage[image.status === 'pending' ? 'pending' : 'failed']++;
            break;
        default:
            return unavailable('unknown-scan-status');
        }
    }
    const partial = !coverage.uniqueImages || coverage.unresolvedContainers || coverage.pending ||
        coverage.failed || coverage.emptyCatalogs || coverage.missingPlatformSources;
    return { status: partial ? 'partial' : 'fresh', observedAt: inventory.observedAt, ageSeconds, coverage };
}

export function reportStatus(readText, clock = Date.now) {
    const reports = {};
    // Files are renamed independently; read the writer's completion marker last.
    for (const name of ['inventory.json', 'feed-input.json', 'last-attempt.json']) {
        let contents;
        try { contents = readText(name); } catch (error) {
            return { ...unavailable(error?.code === 'ENOENT' ? 'missing-report' : 'unreadable-report'), report: name };
        }
        try { reports[name] = JSON.parse(contents); } catch {
            return { ...unavailable('invalid-json'), report: name };
        }
    }
    return assess(reports['inventory.json'], reports['feed-input.json'], reports['last-attempt.json'], clock());
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
    if (process.argv.length !== 2) {
        console.error('Usage: node scripts/software-inventory-status.mjs');
        process.exitCode = 2;
    } else {
        const directory = path.join(homedir(), '.local/state/owl-red/software-inventory');
        const result = reportStatus(name => readFileSync(path.join(directory, name), 'utf8'));
        console.log(JSON.stringify(result));
        process.exitCode = result.status === 'fresh' ? 0 : 1;
    }
}
