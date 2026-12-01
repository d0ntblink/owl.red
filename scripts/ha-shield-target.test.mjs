import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { checkShieldTarget } from './ha-shield-target.mjs';

const json = file => JSON.parse(readFileSync(new URL(file, import.meta.url), 'utf8'));
const shield = json('../gitops/home-assistant/devices.json').devices.shield;
const registry = json('../gitops/technitium/dhcp-reservations.json');

test('Shield setup target matches the unique confirmed private reservation', () => {
    checkShieldTarget(shield, registry);
});

test('retired address, mismatched MAC and ambiguous reservations stop the setup', () => {
    assert.throws(() => checkShieldTarget({ ...shield, host: '10.0.50.11' }, registry), /reservation/);
    assert.throws(() => checkShieldTarget({ ...shield, mac: '02:00:00:00:00:99' }, registry), /reservation/);
    const duplicate = structuredClone(registry);
    duplicate.scopes.vlan20_private_net.reservations.push({
        hostName: 'other.owl.red', status: 'confirmed', ipAddress: shield.host, hardwareAddress: '02:00:00:00:00:99',
    });
    assert.throws(() => checkShieldTarget(shield, duplicate), /reservation/);
});
