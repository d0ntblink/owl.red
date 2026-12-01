import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import https from 'node:https';
import { fileURLToPath } from 'node:url';
import { groupImages, kubernetesInventory } from './kube-projection.mjs';

const hash = data => crypto.createHash('sha256').update(JSON.stringify(data)).digest('hex');
const hex = /^[a-f0-9]{64}$/;

export async function collectPages(kind, api, consume) {
    assert.ok(['pods','nodes'].includes(kind));
    const tokens = new Set();
    let token = '', revision;
    do {
        const path = `/api/v1/${kind}?limit=100` + (token ? '&continue='+encodeURIComponent(token) : '');
        const page = await api(path);
        assert.ok(page.kind === (kind === 'pods' ? 'PodList' : 'NodeList') && Array.isArray(page.items));
        assert.ok(page.metadata?.resourceVersion && (!revision || revision === page.metadata.resourceVersion));
        revision = page.metadata.resourceVersion;
        consume(page.items);
        token = page.metadata.continue || '';
        assert.ok(typeof token === 'string' && !tokens.has(token) && tokens.size < 100);
        tokens.add(token);
    } while (token);
}

export function checkpoint(deployments, platforms, previous, observedAt) {
    assert.ok(deployments.length && platforms.length);
    const digests = groupImages(deployments).map(i => i.digest.slice(7)).sort();
    const fingerprint = hash([
        deployments.map(d => JSON.stringify([d.assetId,d.node,d.runtimeImageId])).sort(),
        platforms.map(n => JSON.stringify([n.name,n.os,n.kernel,n.kubernetes,n.containerRuntime,n.architecture])).sort(),
    ]);
    if (previous !== null) {
        assert.ok(previous.version === 1 && hex.test(previous.fingerprint) &&
            Array.isArray(previous.digests) && previous.digests.every(d => typeof d === 'string' && hex.test(d)));
        assert.ok(Number.isFinite(Date.parse(previous.observedAt)) && Date.parse(previous.observedAt) < Date.parse(observedAt));
    }
    const prior = new Set(previous?.digests ?? []), current = new Set(digests);
    return {version:1,scope:'kubernetes-only',observedAt,fingerprint,digests,containers:deployments.length,
        nodes:platforms.length,unresolved:deployments.filter(d => !d.scanReference).length,initial:previous === null,
        changed:previous?.fingerprint !== fingerprint, added:digests.filter(d => !prior.has(d)).length,
        removed:[...prior].filter(d => !current.has(d)).length};
}

async function main() {
    const dir = '/var/run/collector';
    const ns = fs.readFileSync(`${dir}/namespace`,'utf8').trim();
    assert.ok(/^software-inventory(?:-trial-[a-f0-9]{8})?$/.test(ns));
    const ca = fs.readFileSync(`${dir}/ca.crt`);
    const token = fs.readFileSync(`${dir}/token`,'utf8').trim();
    const api = (path, body) => new Promise((resolve,reject) => {
        const req = https.request({hostname:'kubernetes.default.svc',port:443,path,ca,method:body?'PATCH':'GET',
            headers:{Authorization:`Bearer ${token}`,...(body?{'Content-Type':'application/merge-patch+json'}:{})},
            signal:AbortSignal.timeout(8000)}, res => {
            const chunks = []; let bytes = 0;
            res.on('error',reject);
            res.on('data',chunk => {
                bytes += chunk.length;
                if (bytes > 16*1024**2) req.destroy(new Error('API page exceeds limit'));
                else chunks.push(chunk);
            });
            res.on('end',() => {
                if (res.statusCode!==200) { reject(new Error(`API status ${res.statusCode}`)); return; }
                try { resolve(JSON.parse(Buffer.concat(chunks).toString())); }
                catch { reject(new Error('invalid API response')); }
            });
        });
        req.on('error',reject);
        req.end(body ? JSON.stringify(body) : undefined);
    });
    const path = `/api/v1/namespaces/${ns}/configmaps/inventory-checkpoint`;
    const before = await api(path);
    assert.ok(before.metadata.uid && before.metadata.resourceVersion);
    const when = new Date().toISOString();
    const self = fs.readFileSync(`${dir}/pod-uid`,'utf8').trim();
    assert.ok(self.length>0);
    const deployments = [], nodes = [];
    await collectPages('pods',api,items => {
        for (const pod of items) {
            const projected = kubernetesInventory({items:[pod]},{}).deployments;
            // A new scheduled Job name alone must not change its own identity.
            if (pod.metadata.uid===self) {
                for (const d of projected) d.assetId=`kubernetes:${ns}:inventory-observer:${d.container}`;
            }
            deployments.push(...projected);
        }
    });
    await collectPages('nodes',api,items => nodes.push(...kubernetesInventory({},{items}).platforms));
    const old = before.data?.checkpoint;
    assert.ok(old !== undefined || !Object.keys(before.data ?? {}).length);
    const next = checkpoint(deployments,nodes,old === undefined ? null : JSON.parse(old),when);
    const value = JSON.stringify(next);
    assert.ok(Buffer.byteLength(value) < 256*1024);
    const response = await api(path,{metadata:{uid:before.metadata.uid,resourceVersion:before.metadata.resourceVersion},
        data:{checkpoint:value}});
    assert.equal(response.data.checkpoint,value);
    const {digests,fingerprint,...summary} = next;
    console.log(JSON.stringify({...summary,images:digests.length}));
    if (next.unresolved) process.exitCode = 1;
}

// Kubernetes mounts ConfigMap keys as symlinks; Node resolves the module URL.
if (process.argv[1] && fs.existsSync(process.argv[1]) && fs.realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
    main().catch(() => { console.error('Kubernetes identity checkpoint failed; do not report retained data as current.'); process.exitCode=1; });
}
