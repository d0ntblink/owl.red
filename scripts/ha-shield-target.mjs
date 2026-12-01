import assert from 'node:assert/strict';
import { isIPv4 } from 'node:net';

const mac = value => String(value).toLowerCase().replaceAll('-', ':');

export function checkShieldTarget(device, registry) {
    assert(device?.integration === 'androidtv_remote' && isIPv4(device.host)
        && /^([a-f0-9]{2}:){5}[a-f0-9]{2}$/.test(mac(device.mac)), 'Invalid Shield setup identity.');
    const matches = [];
    for (const [scope, entry] of Object.entries(registry.scopes)) {
        for (const lease of entry.reservations) {
            if (lease.status === 'confirmed' && (lease.hostName === 'shield.owl.red'
                || mac(lease.hardwareAddress) === mac(device.mac) || lease.ipAddress === device.host)) {
                matches.push({ scope, lease });
            }
        }
    }
    assert(matches.length === 1 && matches[0].scope === 'vlan20_private_net'
        && matches[0].lease.hostName === 'shield.owl.red'
        && matches[0].lease.ipAddress === device.host
        && mac(matches[0].lease.hardwareAddress) === mac(device.mac),
    'Shield setup target does not match one confirmed private reservation; no pairing attempted.');
}
