import assert from 'node:assert/strict';
import { test } from 'node:test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { checkpoint, collectPages } from '../gitops/software-inventory/checkpoint.mjs';

test('a symlinked ConfigMap entrypoint runs rather than exiting successfully without observing', t => {
    const dir=fs.mkdtempSync(path.join(os.tmpdir(),'owl-checkpoint-test-'));
    const file=path.join(dir,'checkpoint.mjs');
    t.after(()=>{fs.unlinkSync(file);fs.rmdirSync(dir);});
    fs.symlinkSync(fileURLToPath(new URL('../gitops/software-inventory/checkpoint.mjs',import.meta.url)),file);
    const p=spawnSync(process.execPath,[file],{encoding:'utf8',timeout:4000});
    assert.equal(p.status,1);
    assert.match(p.stderr,/checkpoint failed/);
});

test('checkpoint detects immutable-image/workload and platform changes without storing identities', () => {
    const ref='example/secret-name@sha256:'+'1'.repeat(64);
    const d={assetId:'private-pod',node:'private-host',runtimeImageId:ref,scanReference:ref};
    const n={name:'private-host',os:'test',kernel:'1'};
    const a=checkpoint([d],[n],null,'2026-01-01T00:00:00Z');
    assert.ok(a.initial && a.changed);
    const b=checkpoint([d],[n],a,'2026-01-01T00:15:00Z');
    assert.equal(b.changed,false);
    assert.equal(b.added,0);
    assert.doesNotMatch(JSON.stringify(b),/private-pod|private-host|secret-name/);
    assert.equal(checkpoint([d],[{...n,kernel:'2'}],b,'2026-01-01T00:30:00Z').changed,true);
    const unresolved=checkpoint([{...d,scanReference:null}],[n],a,'2026-01-01T00:15:00Z');
    assert.deepEqual([unresolved.unresolved,unresolved.removed],[1,1]);
    assert.throws(()=>checkpoint([d],[n],{version:1},'2026-01-01T00:15:00Z'));
});

test('rejects repeated pagination tokens, mixed revisions and unexpected resource kinds', async () => {
    const page=(token, rev, kind='PodList')=>({kind,metadata:{resourceVersion:rev,continue:token},items:[]});
    for (const pages of [[page('a','1'),page('a','1')],[page('a','1'),page('','2')],[page('','1','SecretList')]]) {
        await assert.rejects(collectPages('pods',async()=>pages.shift(),()=>{}));
    }
    const pages=[page('token /','1'),page('','1')], paths=[];
    await collectPages('pods', async path=>{paths.push(path);return pages.shift();},()=>{});
    assert.deepEqual(paths,['/api/v1/pods?limit=100','/api/v1/pods?limit=100&continue=token%20%2F']);
});
